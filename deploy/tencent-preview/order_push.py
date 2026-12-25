"""Hold the two public index quote streams during continuous trading.

One connection per leg. Only the validated latest exchange observations are
written to private /run. order_flows is still the sole public writer.
"""
from datetime import datetime, time as clock
from pathlib import Path
from http.client import HTTPException
from threading import Thread, Event
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json
import time

from order_flows import BASE, LEGS, check_total, amount, snapshot, SHANGHAI, is_trading_day, shanghai_now, read_packet, STATE
from relay_quotes import publish

LIVE = Path("/run/ashare-order-push")
ARCHIVE = STATE/"relay/order-minutes"
CODES = ((1,"000001"),(0,"399001"))
FIELDS = "f57,f58,f86,f107,"+",".join("f"+str(i) for i in range(135,150))
QUIET = (25,45,75,120,180)


def remaining(now):
    if is_trading_day(now.date()):
        for start,end in ((clock(9,30),clock(11,31)),(clock(13),clock(15,1))):
            if start <= now.time() < end:
                return (datetime.combine(now.date(),end,SHANGHAI)-now).total_seconds()
    return 0


def parse(packet, market, code, saved):
    """Apply only ticker-bound cash deltas. A price tick alone isn't a flow."""
    if not isinstance(packet,dict) or packet.get("rc")!=0 or packet.get("full") not in (1,0):
        raise ValueError("invalid stream packet")
    data=packet.get("data")
    if not isinstance(data,dict):
        raise ValueError("empty stream")
    previous=saved.get("f86",0)
    if packet["full"]==1:
        saved={}
    merged={**saved,**data}
    if (merged.get("f57"),merged.get("f107"))!=(code,market):
        raise ValueError("wrong exchange")
    if not any("f"+str(i) in data for i in range(135,150)) or "f86" not in data:
        return saved,None
    stamp=data["f86"]
    if type(stamp) is not int or stamp<previous:
        raise ValueError("invalid time")
    row=dict(f12=code,f13=market,f124=stamp,f62=amount(merged["f137"]))
    for i,key in enumerate(LEGS.values()):
        buy,sell,net=(amount(merged["f"+str(x)]) for x in range(138+3*i,141+3*i))
        if min(buy,sell)<0:
            raise ValueError("negative flow")
        check_total(buy-sell,net)
        for j,v in enumerate((buy,sell,net)):
            row["f"+str(key+j)]=v
    check_total(amount(merged["f135"]),row["f64"]+row["f70"])
    check_total(amount(merged["f136"]),row["f65"]+row["f71"])
    check_total(row["f62"],row["f66"]+row["f72"])
    return merged,row


def fresh(row,now):
    return -6 <= now.timestamp()-row["f124"] <= 32


def remember(row,now,archive=ARCHIVE):
    """Retain the closest real exchange observation to each minute boundary.

    Each leg has its own file and writer. A timer restart or midday /run
    cleanup does not remove the morning observations.
    """
    if (row["f13"],row["f12"]) not in CODES or not fresh(row,now):
        return
    stamp=datetime.fromtimestamp(row["f124"],SHANGHAI)
    if (stamp.date()!=now.date() or not remaining(stamp)
            or not (clock(9,30)<=stamp.time()<=clock(11,30) or clock(13)<=stamp.time()<=clock(15))):
        return
    minute=(row["f124"]+30)//60
    distance=abs(row["f124"]-minute*60)
    if distance>14:
        return
    day=stamp.date().isoformat()
    path=archive/day/("push-"+row["f12"]+".json")
    book=read_packet(path)
    if not book:
        if path.exists():
            raise ValueError("unreadable push archive")
        book={"date":day,"code":row["f12"],"rows":{}}
    if book["date"]!=day or book["code"]!=row["f12"]:
        raise ValueError("wrong observation archive")
    old=book["rows"].get(str(minute))
    if old and abs(old["f124"]-minute*60)<=distance:
        return
    book["rows"][str(minute)]=row
    publish(path,book)


def single_leg(root,now):
    """Only count a live, ticker-bound exchange. A missing file is expected."""
    available=[]
    for market,code in CODES:
        try:
            with (root/(code+".json")).open("rb") as f:
                row=json.loads(f.read(4000))
            if (row["f12"],row["f13"])==(code,market) and fresh(row,now):
                available.append(code)
        except (OSError,KeyError,ValueError,TypeError,OverflowError):
            pass
    return available[0] if len(available)==1 else None


def paired(root,now):
    """Reject old legs, truncated files, clock skew and non-simultaneous data."""
    rows=[]
    try:
        for market,code in CODES:
            with (root/(code+".json")).open("rb") as f:
                row=json.loads(f.read(4000))
            if (row["f12"],row["f13"])!=(code,market) or not fresh(row,now):
                return None
            rows.append(row)
        if abs(rows[0]["f124"]-rows[1]["f124"])>12:
            return None
        return snapshot({"diff":rows},now)
    except (OSError,ValueError,KeyError,TypeError,OverflowError):
        return None


def receive(market,code):
    url=BASE+"stock/sse?secid="+str(market)+"."+code+"&fltt=2&fields="+FIELDS
    req=Request(url,headers={"User-Agent":"Mozilla/5.0 (MarketResearch)",
                            "Referer":"https://quote.eastmoney.com/zs"+code+".html",
                            "Accept":"text/event-stream"})
    with urlopen(req,timeout=24) as res:
        if res.geturl()!=url or res.headers.get_content_type()!="text/event-stream":
            raise ValueError("unexpected content type")
        while True:
            line=res.readline(12001)
            if not line:
                return
            if len(line)>12000:
                raise ValueError("oversized event")
            if line.startswith(b"data:"):
                yield json.loads(line[5:])


def follow(market,code,root,stop,until):
    failures=0
    n=0
    while not stop.is_set() and time.monotonic()<until:
        state={}
        try:
            for packet in receive(market,code):
                if stop.is_set() or time.monotonic()>=until:
                    return
                state,row=parse(packet,market,code,state)
                now=shanghai_now()
                if row is None:
                    continue
                if not fresh(row,now):
                    raise ValueError("stale quote")
                publish(root/(code+".json"),row)
                try:
                    remember(row,now)
                except (OSError,ValueError,KeyError,TypeError) as exc:
                    print("cash anchor deferred",code,type(exc).__name__,flush=True)
                failures=0
                n+=1
                if n<=2 or n%30==0:
                    print("cash push",code,n,datetime.fromtimestamp(row["f124"],SHANGHAI).strftime("%T"),flush=True)
        except HTTPError as exc:
            print("cash push http",code,exc.code,flush=True)
            if exc.code in (401,403,429):
                stop.set()
                return
        except (OSError,HTTPException,ValueError,KeyError,TypeError,OverflowError) as exc:
            print("cash push wait",code,type(exc).__name__,flush=True)
        # When one stream is live, order_flows gives up its second HTTP
        # snapshot slot each minute. Use that budget to restore its peer.
        delay=QUIET[min(failures,len(QUIET)-1)]
        peer=single_leg(root,shanghai_now())
        if peer and peer!=code:
            delay=min(delay,60)
        stop.wait(max(0,min(until-time.monotonic(),delay)))
        failures+=1


def collect(root=LIVE,seconds=7500):
    span=min(seconds,remaining(shanghai_now()))
    if span<=0:
        return
    stop=Event()
    until=time.monotonic()+span
    workers=[Thread(target=follow,args=(*leg,root,stop,until),daemon=True) for leg in CODES]
    for t in workers:
        t.start()
    for t in workers:
        t.join(max(0,until-time.monotonic())+1)
    stop.set()


if __name__=="__main__":
    collect()
