"""Hong Kong research from published market snapshots and validated local history.

All user-visible timestamps belong to the underlying observations. The only
hint stored for faster market sampling is an instrument ID with a short expiry.
"""
from contextlib import closing
from datetime import datetime
from statistics import fmean, stdev
import json
import math

from cycle_history import hongkong, sqlite_read
from equity_board import HK, HK_CODE, HK_UNITS, decode, recent_hk_day, session, last_completed, COUNTERS, counter_code
from relay_quotes import publish
from research_factors import _entry
from research_valuation import read_packet

BASIS = "港股不复权收盘价，拆股及分红会影响比较"


def interest(state, code, now):
    target = state / "equities/interest.json"
    unix = int(now.timestamp())
    codes = {k:v for k,v in read_packet(target).items()
             if HK_CODE.fullmatch(k) and type(v) in (float,int) and unix-300 < v <= unix}
    if unix - codes.get(code,0) < 25:
        return
    codes[code] = unix
    publish(target, dict(sorted(codes.items(),key=lambda pair:pair[1],reverse=True)[:32]))


def roll(prices):
    fields = {}
    if len(prices) >= 20:
        fields["ma20"] = fmean(prices[-20:])
    if len(prices) >= 21:
        fields["momentum20"] = (prices[-1]/prices[-21]-1)*100
        fields["volatility20"] = stdev(b/a-1 for a,b in zip(prices[-21:],prices[-20:]))*math.sqrt(252)*100
    if len(prices) >= 60:
        peak = best = 0
        for v in prices[-60:]:
            peak = max(peak,v)
            best = max(best, 1-v/peak)
        fields["drawdown60"] = best*100
    return fields


def daily_chart(days, reference):
    # Require contiguous exchange sessions, including before the first visible date.
    unique = sorted(set(days) | set(reference))
    rows,levels=[],[]
    for d in unique[-125:]:
        point=days.get(d)
        if not point:
            levels=[]
            continue
        close=point["close"]
        levels.append(close)
        rows.append(dict(day=d, close=close, raw_close=close, gap=len(levels)==1,
                         change_pct=point.get("change_pct"), **roll(levels)))
    end=rows[-1]["day"] if rows else None
    return {"rows":rows[-60:],"as_of":end,"through":end,"basis":"raw_hk","basis_label":BASIS}


def metrics(q,daily):
    values=[]
    prior = q.get("previous_close")
    day, stamp = q.get("quote_date"), q.get("quote_timestamp")
    if prior:
        if q.get("high") and q.get("low"):
            values.append(_entry("amplitude_pct",(q["high"]-q["low"])/prior*100,1,day,
                                 "港股当日行情",quote_timestamp=stamp))
        if q.get("open"):
            values.append(_entry("opening_gap_pct",(q["open"]/prior-1)*100,1,day,
                                 "港股当日行情",quote_timestamp=stamp))
    if daily["rows"]:
        row=daily["rows"][-1]
        for key,col,n in (("ma20_bias_pct","ma20",20),("momentum20_pct","momentum20",20),
                          ("volatility20_pct","volatility20",20),("drawdown60_pct","drawdown60",60)):
            if row.get(col) is not None:
                v=(row["close"]/row[col]-1)*100 if col=="ma20" else row[col]
                values.append(_entry(key,v,n,row["day"],BASIS))
    return values


def intraday(state, code, now, q, rows, money="港元"):
    day = recent_hk_day(now)
    windows = session("HK",day)
    stamp = day.isoformat()
    ticks = state / "equities/ticks.sqlite3"
    if ticks.is_file():
        with closing(sqlite_read(ticks)) as db:
            rows.extend(db.execute("SELECT stamp,price FROM ticks WHERE code=? AND minute BETWEEN ? AND ? ORDER BY minute",
                                   (code,stamp+"T09:30",stamp+"T16:10")).fetchall())
    if q.get("quote_timestamp") and q.get("price"):
        rows.append([q["quote_timestamp"],q["price"]])
    observed = {}
    for ts,price in rows:
        at = datetime.fromisoformat(ts)
        if (at.tzinfo is None or at>now or at.astimezone(HK).date()!=day or
                not any(a<=at.astimezone(HK).time()<=b for a,b in windows)):
            continue
        key=ts[:16]
        if key not in observed or ts>=observed[key][0]:
            observed[key]=[ts,price]
    return {"day":stamp, "points":[observed[k] for k in sorted(observed)], "measure":"price",
            "basis":"港股分时 · "+money, "max_gap_minutes":3, "relative":[],
            "windows":[[a.strftime("%H:%M"),b.strftime("%H:%M")] for a,b in windows],
            **{k:q.get(k) for k in ("open","high","low","previous_close")}}


def liquidity(q,as_of,official,money="港元"):
    result={}
    for key,label,unit in (("volume","成交量","股"),("amount","成交额",money),
                           ("hk_market_cap","港股市值",money),("turnover_rate","港股换手率","%"),
                           ("issued_shares","总股本","股"),("hk_shares","港股股数","股")):
        if q.get(key) is not None and as_of:
            result[key] = {"label":label,"value":q[key],"as_of":as_of,"unit":unit,
                           "source":"港交所日行情" if official and key in ("volume","amount") else "港股行情"}
    return result


def detail(store,code,now,*,read_only=False,quote_only=False):
    if not HK_CODE.fullmatch(code):
        return None
    listing=next((r for r in store.feed("equities/catalog").get("HK",[]) if r[0]==code),None)
    if not listing:
        return None
    if not read_only and not quote_only:
        interest(store.state,code,now)
    quotes=store.feed("equities/hk")
    today=now.astimezone(HK).date()
    day=recent_hk_day(now).isoformat()
    quote={}
    idle=False
    if quotes.get("day")==day:
        if item:=quotes.get("items",{}).get(code):
            quote=decode(code,item)
            if quote.get("quote_date")!=day or datetime.fromisoformat(quote["quote_timestamp"])>now:
                quote={}
        idle=code in quotes.get("no_trades",{}) and not quote
    prices,sources={},{}
    path=store.state / "equities/history.sqlite3"
    rows=[]
    if path.is_file():
        with closing(sqlite_read(path)) as db:
            prices,sources=hongkong(db,code,limit=1 if quote_only else 140)
            if not read_only and not quote_only:
                result=db.execute("SELECT points FROM minutes WHERE code=? AND day=?",(code,day)).fetchone()
                rows=json.loads(result[0]) if result else []
    completed=last_completed("HK",now).date().isoformat()
    prices={d:r for d,r in prices.items() if d<=min(day,completed) and d>=(listing[3] or "")}
    close=prices.get(day)
    official=bool(close and sources.get("hkex")==day)
    checked=bool(close and sources.get("tencent_checked")==day and
                 (not quote or (quote.get("price")==close["close"] and quote.get("volume")==close.get("volume"))))
    q=dict(quote)
    if close and (not quote or official or checked):
        if q and q.get("price")!=close["close"]:
            for key in ("market_cap","hk_market_cap","pe","pb","annual_yield"):
                q.pop(key,None)
        q.update(close,price=close["close"],quote_date=day)
        if close.get("previous_close"):
            q["change_pct"]=(close["close"]/close["previous_close"]-1)*100
        q.pop("quote_timestamp",None)
        idle=False
    at=q.get("quote_timestamp") or q.get("quote_date")
    basis="live" if q.get("quote_timestamp") else "close"
    status="traded" if at else "no_trades" if idle else "pending"
    currency = listing[2] if listing[2] in HK_UNITS else "HKD"
    money = HK_UNITS[currency]
    packet={"type":"stock","code":code,"name":listing[1],"market":"HK","currency":currency,
            "listed":listing[3],"lot":listing[5],"trade_status":status,"quote_day":day,
            "as_of":at,"price":q.get("price"),"change_pct":q.get("change_pct"),
            "quote_source":("hkex" if official else "tencent_checked" if checked else "tencent") if at else None,
            "quote_at":at,"quote_basis":basis,"change_at":at,"change_basis":basis,
            "previous_close":q.get("previous_close"),"open":q.get("open"),"high":q.get("high"),"low":q.get("low"),
            "volume":q.get("volume"),"amount":q.get("amount")}
    counter=counter_code(code,day)
    if counter!=code and listing[3]==COUNTERS[code][0]:
        packet.update(temporary_counter=counter,lot=COUNTERS[code][5])
    if quote_only:
        return packet
    index=store.feed("daily-market").get("global_indices",{}).get("HSI",{})
    reference=[r["date"] for r in index.get("history",[]) if r.get("complete") and r.get("date","")<=day]
    chart=daily_chart(prices,reference)
    factors=metrics(q,chart)
    packet.update(schema_version=1, source="market_asset_research", generated_at=now.isoformat(timespec="seconds"),
                  market_session_day=today.isoformat(), is_trading_day=bool(session("HK",today)),
                  status="ready" if at else "partial",metrics=factors,liquidity=liquidity(q,at,official,money),
                  chart={"daily":chart,"intraday":{} if read_only else intraday(store.state,code,now,q,rows,money)})
    if not read_only:
        publish(store.out/"asset-research/stock"/(code+".json"),packet)
    return packet


HK_METRICS = {
    "pe": ("市盈率 · 行情口径","倍","报价源提供的市盈率。亏损和无有效盈利的读数不作正倍数比较。"),
    "pb": ("市净率","倍","报价源发布的市净率，保留有效正值。"),
    "annual_yield": ("年度股息率","%","报价源每股年股息除以同一时点同币种股价，只展示能够交叉核对的非零派息。"),
    "hk_market_cap": ("港股市值","亿港元","港股价格乘港股股数，并与行情市值字段核对。"),
    "turnover_rate": ("港股换手率","%","当日累计成交股数除以港股股数。"),
}


def valuation(store, code, now):
    """Preserve prior published filings, separating quote-day metrics by basis."""
    base=read_packet(store.out/"valuation-history/stock"/(code+".json"))
    if base.get("code")!=code or base.get("kind")!="stock":
        base={}
    listed=next((r for r in store.feed("equities/catalog").get("HK",[]) if r[0]==code),None)
    if not listed:
        return base or None
    last=recent_hk_day(now).isoformat()
    snapshots={}
    path=store.state/"equities/ticks.sqlite3"
    if path.is_file():
        with closing(sqlite_read(path)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='valuation'").fetchone():
                for day,stamp,body in db.execute("""SELECT day,stamp,body FROM valuation
                        WHERE code=? AND day<=? ORDER BY day""",(code,last)):
                    if datetime.fromisoformat(stamp)<=now and day>=(listed[3] or ""):
                        snapshots[day]=(stamp,json.loads(body))
    packet=store.feed("equities/hk")
    current={}
    row=packet.get("items",{}).get(code)
    if row and packet.get("day")==last and row[2][:10]==last and datetime.fromisoformat(row[2])<=now:
        current=decode(code,row)
        snapshots[last]=(row[2],current)
    items=[]
    latest=max(snapshots,default=None)
    money = HK_UNITS.get(listed[2],"港元")
    for key,(label,unit,definition) in HK_METRICS.items():
        if key=="hk_market_cap":
            unit="亿"+money
        points=[]
        for day,(stamp,values) in sorted(snapshots.items()):
            value=values.get(key)
            if value is not None:
                points.append({"date":day,"value":round(value/1e8,6) if key=="hk_market_cap" else value})
        if not points:
            continue
        point=points[-1]
        stamp=snapshots[point["date"]][0]
        items.append(dict(key=key,label=label,unit=unit,as_of=point["date"],quote_at=stamp,value=point["value"],
                          points=points,basis=definition))
    existing=[m for m in base.get("metrics",[]) if m.get("key") not in {i["key"] for i in items}]
    flows=dict(base.get("liquidity") or {})
    if current:
        for key,value in liquidity(current,current["quote_timestamp"],False,money).items():
            if (flows.get(key) or {}).get("as_of","")[:10]<last:
                flows[key]=value
    return {**base,"code":code,"kind":"stock","name":listed[1],"schema_version":1,"taxonomy":"港股",
            "as_of":latest or base.get("as_of"),"sampling":"港股按实际报价日取最后一笔有效读数。",
            "metrics":[*items,*existing],"liquidity":flows,
            "missing_reason":None if items or existing else "暂无可核实的港股估值。"}
