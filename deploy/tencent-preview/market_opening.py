"""A tiny, public-only snapshot for the initial HTML. No credentials or raw feeds."""
from datetime import date,datetime,time
import sqlite3
from math import isfinite
import re

from pipeline.calendar import SHANGHAI, is_trading_day, previous_trading_day
from broad_etf_evidence import broad_evidence
from public_snapshot_db import snapshot_query
from index_turnover import IDENTS, unverified

INDICES = {"sh000001":"上证指数","sz399001":"深证成指","sz399006":"创业板指",
           "sh000300":"沪深300","sh000688":"科创50","sh000905":"中证500"}
FILES = ("live-quotes","daily-market","overview-index-intraday","minute-recovery","market-fundamentals","etf-share-moves")
SESSIONS = {"pre_open","opening_auction","auction_complete","morning","midday_break","afternoon","closing_auction","post_close","closed"}


def finite(value):
    return type(value) in (float,int) and isfinite(value)


def day_of(value, now):
    if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return value if date.fromisoformat(value)<=now.date() else None
    except ValueError:
        return None


def at(value, day, now):
    if not day or not isinstance(value,str):
        return None
    try:
        raw = datetime.fromisoformat(value)
    except ValueError:
        return None
    if raw.tzinfo is None or raw > now:
        return None
    local = raw.astimezone(SHANGHAI)
    return local.isoformat(timespec="seconds") if local.date().isoformat()==day else None


def selected_ticks(feed, now):
    day = day_of(feed.get("trade_date"), now)
    if not day:
        return None
    result = {"trade_date":day}
    # Only the default chart is needed on a cold start. Preserve actual prices,
    # exchange times and whether a minute was collected or recovered.
    for field in ("series","recovered"):
        points = (feed.get(field) or {}).get("sh000001") or []
        data = []
        for point in points[:480]:
            if (isinstance(point,(list,tuple)) and len(point)>=2 and finite(point[1])
                    and point[1]>0 and (stamp:=at(point[0],day,now))):
                data.append([stamp,point[1]])
        result[field] = {"sh000001":data} if data else {}
    # The embedded first chart must retain the same per-point provenance
    # as the regular minute feed, including while a slower read is pending.
    origins = feed.get("supplement_sources")
    marks = origins.get("sh000001") if isinstance(origins,dict) else None
    if isinstance(marks,dict):
        valid = {stamp[:16]:"tencent" for stamp,_ in result["series"].get("sh000001",())
                 if marks.get(stamp[:16]) == "tencent"}
        if valid:
            result["supplement_sources"] = {"sh000001":valid}
    return result


def market_opening(feeds, now):
    now = now.astimezone(SHANGHAI)
    today = now.date().isoformat()
    live = feeds.get("live-quotes",{})
    daily = feeds.get("daily-market",{})
    out = {"schema_version":1, "source":"market_opening","day":today,
           "issued_at":now.isoformat(timespec="seconds"),"market":[], "bars":{}}
    session = (live.get("collector") or {}).get("session")
    if live.get("trade_date")==today and session in SESSIONS:
        out["session"]=session
    samples={r["id"]:r for r in live.get("market",[]) if isinstance(r,dict) and r.get("id") in INDICES
             and r.get("provider")=="stock_api" and r.get("timestamp_quality") in ("source_reported","exchange_timestamp")}
    for code,name in INDICES.items():
        snap=samples.get(code,{})
        day=day_of(snap.get("quote_date"),now)
        stamp=at(snap.get("quote_timestamp"),day,now)
        row={"id":code,"name":name,"provider":"stock_api"}
        if stamp and finite(snap.get("price")) and snap["price"]>0:
            row.update(quote_timestamp=stamp, quote_date=day, timestamp_quality=snap["timestamp_quality"])
            row.update({k:snap[k] for k in ("price","change_pct","open","high","low","previous_close")
                        if finite(snap.get(k))})
            if code in IDENTS and not unverified(snap):
                label = snap["turnover_basis"]
                when = snap["turnover_at"]
                if ((when == day and label == "成分日线" and (day < today or now.hour >= 15)) or
                        (at(when,day,now) and isinstance(label,str)
                         and re.fullmatch(r"成分估算 · \d{1,3}/(?:100|500) 只",label))):
                    row.update(turnover_basis=label,turnover_at=when)
            if code not in IDENTS or row.get("turnover_basis"):
                row.update({k:snap[k] for k in ("amount","volume") if finite(snap.get(k)) and snap[k] >= 0})
                if snap.get("volume_unit") == "share":
                    row["volume_unit"]="share"
        bars={}
        for key,r in (daily.get("bars",{}).get(code) or {}).items():
            if (not day_of(key,now) or not isinstance(r,dict) or r.get("date")!=key
                    or r.get("complete") is not True or (r.get("provider") or r.get("source"))!="stock_api"
                    or not finite(r.get("close")) or r["close"]<=0 or (key==today and now.hour<15)):
                continue
            bars[key] = {"date":key,"as_of":key+"T15:00:00+08:00","complete":True,
                         "provider":"stock_api","source":"stock_api",
                         **{k:r[k] for k in ("open","high","low","close","change_pct","pre_close") if finite(r.get(k))}}
            for field,unit in (("amount","CNY_thousand"),("volume","lot")):
                if r.get(field+"_unit") == unit and finite(r.get(field)) and r[field] >= 0:
                    bars[key].update({field:r[field],field+"_unit":unit})
        if bars:
            out["bars"][code]={k:bars[k] for k in sorted(bars)[-2:]}
        if "price" in row or bars:
            out["market"].append(row)
    if not out["market"]:
        raise ValueError("no eligible market quotes")
    minutes = feeds.get("overview-index-intraday") or {}
    if minutes.get("source")=="sxdata_relay":
        out["intraday"]=selected_ticks(minutes,now)
    recovery = feeds.get("minute-recovery") or {}
    if recovery.get("source")=="sxdata_minute_recovery" and (current:=selected_ticks(recovery,now)):
        previous=selected_ticks(recovery.get("previous_session") or {},now)
        if previous and previous["trade_date"] < current["trade_date"]:
            current["previous_session"]=previous
        out["recovery"]=current
    for r in reversed(feeds.get("market-fundamentals",{}).get("history",[])):
        if not day_of(r.get("date"),now) or (r["date"]==today and now.hour<15):
            continue
        keys=("sh_volume","sz_volume","trading_volume")
        if all(finite(r.get(k)) and r[k]>0 for k in keys) and r["trading_volume"]==r["sh_volume"]+r["sz_volume"]:
            out["volume"]={"date":r["date"], **{k:r[k] for k in keys}}
            break
    return out

# Assemble frequently requested facts from the same dated publications as the
# full tools. There is no per-user data in either the query or its projection.
def settled_session(now):
    today = now.date()
    trading = is_trading_day(today)
    if trading is None:
        return None
    wall = now.time().replace(tzinfo=None)
    if trading and time(9,15)<=wall<time(16):
        return None
    target = previous_trading_day(today,include_today=trading and wall>=time(16))
    return target.isoformat() if target else None


def official_closes(database, day):
    """One index lookup per exchange benchmark. No subscriptions, estimates or ticks."""
    if not day or not database.is_file():
        return []
    try:
        rows=snapshot_query(database,"""SELECT a.code,a.name,b.close,b.pct_chg,b.pre_close
                 FROM assets a CROSS JOIN bars b
                 WHERE a.kind='sector' AND (a.code LIKE '%.SH' OR a.code LIKE '%.SZ')
                   AND b.kind=a.kind AND b.code=a.code AND b.day=? AND b.source='index_daily'
                 ORDER BY a.code LIMIT 501""",(day,),many=True)
    except (OSError,sqlite3.Error):
        return []
    if len(rows)>500:
        return []
    out=[]
    for code,name,price,pct,prior in rows:
        if not (isinstance(code,str) and re.fullmatch(r"[0-9]{6}\.(SH|SZ)",code)
                and isinstance(name,str) and re.fullmatch(r"[\w·.（）()\- ]{2,32}",name)
                and finite(price) and price>0 and finite(pct) and -100<pct<1000):
            continue
        if finite(prior) and prior>0 and abs((price/prior-1)*100-pct)>.05:
            continue
        out.append([code,name,round(price,4),round(pct,4)])
    return out


def published_facts(feeds, now, database):
    now = now.astimezone(SHANGHAI)
    cutoff = settled_session(now)
    result = {}
    if cutoff:
        result.update(date=cutoff,closes=official_closes(database,cutoff))
        if cutoff != now.date().isoformat() and is_trading_day(now.date()):
            result["valid_before"] = now.replace(hour=9,minute=15,second=0,microsecond=0).isoformat()
    etf = feeds.get("etf-share-moves") or {}
    if day_of(etf.get("as_of"),now) and (broad:=broad_evidence(etf)):
        result["broad"] = {name:{k:v for k,v in block.items() if k not in ("reference_products","indices")}
                           for name,block in broad.items()}
    metrics = {}
    context = {}
    extras = {"trading_volume":("sh_volume","sz_volume"), "advancing_pct":("up_count","down_count","flat_count"),
              "pb":("pb_count",),"below_book_pct":("pb_count",),"pe_ttm":("pe_count",)}
    keys = ("trading_amount","trading_volume","financing_balance","financing_pct","financing_float_pct",
            "advancing_pct","below_book_pct","dividend_yield","pe_ttm","pb","float_market_cap","market_cap")
    for item in reversed(feeds.get("market-fundamentals",{}).get("history",[])):
        if not isinstance(item,dict) or not (day:=day_of(item.get("date"),now)):
            continue
        if day==now.date().isoformat() and now.hour<15:
            continue
        for key in keys:
            value=item.get(key)
            if not finite(value) or value<0 or (value==0 and key not in {"dividend_yield","advancing_pct","below_book_pct"}):
                continue
            if key in ("advancing_pct","below_book_pct") and value>100:
                continue
            if key=="trading_volume" and (not all(finite(item.get(k)) and item[k]>0 for k in ("sh_volume","sz_volume"))
                                           or value!=item["sh_volume"]+item["sz_volume"]):
                continue
            if key not in metrics or day>metrics[key][0]:
                metrics[key]=[day,value]
                context.pop(key,None)
                if key in extras:
                    fields=[item.get(k) for k in extras[key]]
                    if all(type(v) is int and v>=0 for v in fields) and sum(fields)>0:
                        if key!="advancing_pct" or abs(fields[0]/sum(fields)*100-value)<.001:
                            context[key]=fields
    if context:
        result["details"]=context
    if metrics:
        result["metrics"]=metrics
    return result
