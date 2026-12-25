"""Eastmoney's SH + SZ public aggregate. Keep separate from the post-close book.

The quote snapshot has gross amounts and exchange timestamps. Minute rows and
completed sessions have cumulative net amounts only. Never infer gross legs
from a net value, or sum successive intraday cumulative observations.
"""
from datetime import datetime, time, timedelta
import json
import math
from urllib.request import Request, urlopen

from pipeline.calendar import SHANGHAI, is_trading_day, previous_trading_day, shanghai_now
from relay_common import STATE
from relay_quotes import publish
from research_valuation import read_packet

PAGE = "https://data.eastmoney.com/zjlx/dpzjlx.html"
BASE = "https://push2.eastmoney.com/api/qt/"
SNAPSHOT = (BASE+"ulist.np/get?fltt=2&secids=1.000001,0.399001&fields="
            "f12,f13,f62,f66,f72,f78,f84,f64,f65,f70,f71,f76,f77,f82,f83,f124")
QUERY = "&secid=1.000001&secid2=0.399001&fields1=f1,f2,f3,f7&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63"
MINUTES = BASE+"stock/fflow/kline/get?lmt=0&klt=1"+QUERY
DAILY = BASE.replace("push2.", "push2his.")+"stock/fflow/daykline/get?lmt=121&klt=101"+QUERY+",f64,f65"
LEGS = {"extra":64,"large":70,"medium":76,"small":82}
COLUMNS = ["main","extra","large","medium","small"]
CLOCK = tuple(f"{i//60:02d}:{i%60:02d}" for i in (*range(571,691),*range(781,901)))
OUT = STATE/"quote-output/capital-flows"


def request(url):
    req = Request(url,headers={"User-Agent":"Mozilla/5.0 (MarketResearch)", "Referer":PAGE})
    with urlopen(req,timeout=5) as response:
        if response.geturl()!=url:
            raise ValueError("unexpected provider redirect")
        raw = response.read(90001)
    if len(raw)>90000:
        raise ValueError("oversized response")
    packet = json.loads(raw)
    if packet.get("rc")!=0 or not isinstance(packet.get("data"),dict):
        raise ValueError("order flow unavailable")
    return packet["data"]


def amount(value):
    if isinstance(value,bool):
        raise ValueError("invalid amount")
    n = float(value)
    if not math.isfinite(n) or abs(n)>1e14:
        raise ValueError("invalid amount")
    return round(n)


def check_total(a,b):
    # Aggregate quote fields are individually rounded by the provider.
    if abs(a-b)>max(65536, .000001*max(abs(a),abs(b))):
        raise ValueError("inconsistent order amounts")


def order_legs(row):
    """Four pairs of cumulative buys and sells, in the provider's size order."""
    legs = {}
    for size, field in LEGS.items():
        buy,sell,net = (amount(row["f"+str(i)]) for i in range(field,field+3))
        if min(buy,sell)<0:
            raise ValueError("negative gross amount")
        check_total(buy-sell,net)
        legs[size] = (buy,sell)
    check_total(amount(row["f62"]),amount(row["f66"])+amount(row["f72"]))
    if not any(buy for buy,_ in legs.values()):
        raise ValueError("empty exchange")
    return legs


def snapshot(data, now):
    rows = data["diff"]
    if len(rows)!=2 or {(x["f13"],x["f12"]) for x in rows}!={(1,"000001"),(0,"399001")}:
        raise ValueError("expected both exchanges")
    stamps = [datetime.fromtimestamp(x["f124"],SHANGHAI) for x in rows]
    # The quote clocks may tick independently after both exchanges stop.
    # During trading do not fold an old leg into a current aggregate.
    idle=all(t.time()>=time(15) for t in stamps) or all(time(11,30)<=t.time()<time(13) for t in stamps)
    if (any(t.date()!=now.date() or t.time()<time(9,30) or t>now+timedelta(seconds=20) for t in stamps)
            or (max(stamps)-min(stamps)).total_seconds()>(180 if idle else 12)):
        raise ValueError("exchanges not aligned")
    totals = {key:{"buy":0,"sell":0} for key in LEGS}
    for row in rows:
        for key,(buy,sell) in order_legs(row).items():
            totals[key]["buy"] += buy
            totals[key]["sell"] += sell
    totals["main"] = {side:totals["extra"][side]+totals["large"][side] for side in ("buy","sell")}
    for block in totals.values():
        block["net"] = block["buy"]-block["sell"]
    stamp = min(stamps)
    hm = stamp.strftime("%H:%M:%S")
    return {"as_of":min(hm,"15:00:00") if hm>="13:00:00" else min(hm,"11:30:00"),
            "source_times":{x["f12"]:t.isoformat() for x,t in zip(rows,stamps)}, "orders":totals}


def nets(data, now, daily=False):
    # f51 date/time, f52 main, f53 small, f54 medium, f55 large, f56 extra.
    lines = data["klines"]
    if data.get("code")!="000001" or data.get("market")!=1 or not 1<=len(lines)<=(250 if daily else 240):
        raise ValueError("invalid flow series")
    rows = []
    for text in lines:
        stamp,*fields = text.split(",")
        if daily:
            if (stamp>now.date().isoformat() or not is_trading_day(stamp)
                    or stamp!=datetime.fromisoformat(stamp).date().isoformat()):
                raise ValueError("unexpected day")
            if stamp==now.date().isoformat() and now.time()<time(15,0):
                continue
            key = stamp
        else:
            key = stamp[11:]
            if (stamp[:11]!=now.strftime("%Y-%m-%d ") or key not in CLOCK
                    or key>(now+timedelta(seconds=60)).strftime("%H:%M")):
                raise ValueError("unexpected market minute")
            # Some streams label a building bar with its *ending* minute.
            # Show the current cash observation instead until that minute ends.
            if key>now.strftime("%H:%M"):
                continue
        if rows and key<=rows[-1][0]:
            raise ValueError("unordered rows")
        main,small,medium,large,extra = map(amount,fields[:5])
        check_total(main,extra+large)
        rows.append([key,main,extra,large,medium,small])
    if not rows:
        raise ValueError("empty series")
    return rows


def merge(old,new,limit):
    return sorted({r[0]:r for r in old+new}.values())[-limit:]


def retain_history(output,rows,packet):
    """Accumulate settled net amounts; the overview transfers only its last 20.

    Corrections replace the same trading day. A new, unconfirmed auction bar
    never supplants a previously verified close in the research archive.
    """
    path=output/"order-history.json"
    saved=read_packet(path)
    identity=dict(schema_version=1,currency="CNY",columns=COLUMNS,source=PAGE)
    if path.exists() and (not all(saved.get(k)==v for k,v in identity.items())
                          or not isinstance(saved.get("history"),list)):
        raise ValueError("unexpected history archive")
    day=packet["date"]
    good=[r for r in rows if r[0]<day]
    if packet.get("closing") in ("confirmed","net") and packet.get("history") and packet["history"][-1][0]==day:
        good.append(packet["history"][-1])
    if not good:
        return
    full=merge(saved.get("history",[]),good,6000)
    if full!=saved.get("history"):
        publish(path,dict(identity,start=full[0][0],date=full[-1][0],history=full))


def advances(snap,previous):
    """Market time is clipped at 11:30 and 15:00, provider clocks are not."""
    if not previous:
        return True
    if snap["as_of"]!=previous["as_of"]:
        return snap["as_of"]>previous["as_of"]
    return all(t>=previous.get("source_times",{}).get(k,"")
               for k,t in snap["source_times"].items())


def closing_state(packet):
    """Confirm the auction using independent published totals. Never derive gross legs."""
    minutes,days=packet["points"],packet["history"]
    if (not minutes or minutes[-1][0]!="15:00" or not days or days[-1][0]!=packet["date"]):
        return "pending"
    try:
        for i in range(1,6):
            check_total(minutes[-1][i],days[-1][i])
    except ValueError:
        return "pending"
    snap=packet.get("snapshot",{})
    if snap.get("as_of")=="15:00:00":
        try:
            for i,k in enumerate(COLUMNS,1):
                check_total(snap["orders"][k]["net"],days[-1][i])
            return "confirmed"
        except ValueError:
            pass
    return "net"


def collect(now=None, *, output=OUT, fetch=request, live_root=None):
    now = shanghai_now(now)
    if not is_trading_day(now.date()) or now.time()<time(9,30):
        return
    day = now.date().isoformat()
    path = output/"intraday.json"
    old = read_packet(path)
    if old.get("date","")>day:
        return
    current = old.get("date")==day
    packet = dict(old) if current else dict(schema_version=1,date=day,currency="CNY",columns=COLUMNS,
                                          source=PAGE,points=[],history=old.get("history",[]))
    def load(url,parse):
        try:
            return parse(fetch(url),now)
        except Exception as error:
            print("order flows deferred",url.split("?")[0].split("/qt/")[-1],type(error).__name__,flush=True)
            return None
    snap = None
    reserve_slot = False
    if (output == OUT and fetch is request) or live_root is not None:
        from order_push import LIVE,paired,single_leg
        directory=live_root or LIVE
        snap = paired(directory,now)
        if not snap and now.second>=30 and (time(9,30)<=now.time()<time(11,30) or time(13)<=now.time()<time(15)):
            reserve_slot=bool(single_leg(directory,now))
    if snap:
        print("order flows live",snap["as_of"],flush=True)
    elif not reserve_slot or getattr(fetch,"joint_quotes",False) is True:
        snap = load(SNAPSHOT,snapshot)
    if snap and advances(snap,packet.get("snapshot")):
        packet["snapshot"] = snap
    minute = now.strftime("%H:%M")
    after_close = now.time()>=time(15)
    # A complete response just after the auction may still be provisional.
    # Even a full 240th bar and today's daily row may still omit the auction.
    # Refresh both in existing slots. Do not declare the first reply final.
    reconcile = minute in {"15:01","15:02","15:04","15:12","15:32","16:21","18:21"} and now.second<30
    fresh_bar=fresh_day=False
    daily_rows=None
    # Once the latest complete minute is present only refresh the cash snapshot.
    complete_through = min(minute,"11:30" if minute<"13:01" else "15:00")
    incomplete = (not packet["points"] or packet["points"][-1][0]<complete_through
                  or (after_close and len(packet["points"])<240))
    if reconcile or (incomplete and minute>"09:30" and (not current or now.second<30 or after_close)):
        if rows:=load(MINUTES,nets):
            packet["points"] = merge(packet["points"],rows,240)
            fresh_bar=rows[-1][0]=="15:00"
    expected = day if after_close else str(previous_trading_day(day) or "")
    behind = not packet["history"] or packet["history"][-1][0]<expected
    if not current or reconcile or (behind and (after_close or now.minute%5==0 and now.second<30)):
        if rows:=load(DAILY,lambda d,t:nets(d,t,True)):
            daily_rows=rows
            packet["history"] = merge(packet["history"],rows,20)
            fresh_day=rows[-1][0]==day
    # When the minute endpoint is unavailable, preserve observations made by
    # the snapshot job at the actual quote time. Do not invent intervening prices.
    if snap and snap==packet.get("snapshot"):
        key = snap["as_of"]
        row = [key]+[snap["orders"][size]["net"] for size in COLUMNS]
        by_minute = {r[0][:5]:r for r in packet.get("samples",[])}
        by_minute[key[:5]] = row
        packet["samples"] = [by_minute[k] for k in sorted(by_minute)]
    if after_close:
        prior=packet.get("closing","pending")
        state=closing_state(packet)
        # A single delayed CDN reply must not displace a reconciled close.
        # Accept an actual correction when minute and daily totals agree again.
        if prior in ("net","confirmed") and state=="pending":
            packet=dict(old)
        elif prior=="confirmed" and state=="net" and packet["history"][-1]==old["history"][-1]:
            packet=dict(old)
        elif prior!="pending" or (minute>="15:01" and fresh_bar and fresh_day):
            packet["closing"]=state
        else:
            packet["closing"]="pending"
    if packet!=old:
        # A new session starts empty even if the provider is still sending yesterday.
        packet["collected_at"] = now.isoformat(timespec="seconds")
        publish(path,packet)
        path.chmod(0o644)
    if after_close and (packet["points"] or packet.get("snapshot")):
        # Idempotently repair an interrupted archive write even if the quotes
        # have not changed. Keep the original collection timestamp intact.
        publish(output/"intraday-archive"/(day+".json"),packet)
    if daily_rows:
        try:
            retain_history(output,daily_rows,packet)
        except (OSError,IndexError,ValueError,TypeError) as error:
            print("order history deferred",type(error).__name__,flush=True)
    print("SH+SZ",day,packet.get("snapshot",{}).get("as_of","pending"),len(packet["points"]),"minutes",flush=True)
    return packet


if __name__=="__main__":
    collect()
