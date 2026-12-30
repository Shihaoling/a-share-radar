"""Time-aligned market observations. No network requests from an assistant answer."""
import math
import re

from pipeline.calendar import previous_trading_day
from market_pulse import checked
from research_valuation import read_packet

# A-share indices only. Never add a component index to a total-market index.
CODES = ("000002.SH","399107.SZ")
LABELS = tuple(f"{m//60:02d}:{m%60:02d}" for m in (*range(571,691),*range(781,901)))
SESSION = frozenset((*LABELS,"09:30","13:00"))
FIELDS = ("date","as_of","settled","advancing","flat","declining","advancing_pct",
          "sh_amount","sz_amount","sh_volume","sz_volume","trading_volume","trading_amount")
STAMP = re.compile(r"^\d{4}-\d\d-\d\d[ T]\d\d:\d\d:00(?:\+08:00)?$")


def sessions(day,count):
    for _ in range(count):
        if not day:
            return
        yield day.isoformat()
        day=previous_trading_day(day)


def cash_time(row):
    return "15:00" if row.get("settled") else row["as_of"][11:16]


def record(folder,summary,now,publish):
    """Keep the most recent genuine reading in each minute. Preserve the original timestamp."""
    day=now.date().isoformat()
    row=checked(summary,day,now)
    if not row or not row.get("trading_amount"):
        return
    hm=cash_time(row)
    if hm not in SESSION or hm=="15:00" and not row.get("settled"):
        return
    path=folder/(day+".json")
    values=read_packet(path)
    if path.exists() and not values:
        return
    current=values.get(hm)
    if current and current["as_of"]>=row["as_of"] and (not row.get("settled") or current.get("settled")):
        return
    values[hm]={k:row[k] for k in FIELDS if k in row}
    publish(path,values)


def valid_number(n):
    return type(n) in (int,float) and math.isfinite(n) and 0<=n<1e14


def prefix(rows,code,days,now):
    """Sum end-labelled one-minute increments once, stopping at the first missing bar."""
    raw={}
    for r in rows:
        if not isinstance(r,dict) or r.get("ts_code")!=code:
            continue
        stamp=r.get("trade_time")
        if not isinstance(stamp,str) or not STAMP.fullmatch(stamp):
            continue
        day,hm=stamp[:10],stamp[11:16]
        if day not in days or hm not in SESSION or day+"T"+hm>now.isoformat()[:16]:
            continue
        a,v,price=r.get("amount"),r.get("vol"),r.get("close")
        if not valid_number(a) or not valid_number(v) or not valid_number(price) or price<=0:
            continue
        daymap=raw.setdefault(day,{})
        pair=[a,v]
        if daymap.setdefault(hm,pair)!=pair:
            daymap[hm]=None
    result={}
    for day,row in raw.items():
        # Do not silently omit a separately labelled auction.
        if any(row.get(hm) not in (None,[0,0]) for hm in ("09:30","13:00")):
            continue
        a=v=0
        series=[]
        for hm in LABELS:
            if not row.get(hm):
                break
            x,y=row[hm]
            a+=x
            v+=y
            series.append([round(a,2),round(v,2)])
        if series and a>0 and v>0:
            result[day]=series
    return result


def history_due(folder,now):
    """Use idle index recovery slots only. No extra timer, no repeat after a verified pair."""
    latest=previous_trading_day(now.date(),include_today=now.hour>=15)
    if not latest:
        return None
    end=latest.isoformat()
    days=list(sessions(latest,21))
    marker=read_packet(folder/"index-status.json")
    tasks=[]
    for code in CODES:
        check=marker.get(code,{})
        if (check.get("retry",0)>now.timestamp() and (check.get("error") or check.get("through")==end)):
            continue
        data=read_packet(folder/(code+".json"))
        missing=[d for d in days if len(data.get(d,[]))!=240]
        if not missing:
            continue
        if check.get("through")==end and check.get("at",0)>now.timestamp()-3600:
            continue
        tasks.append((check.get("at",0),code,days,missing))
    return min(tasks)[1:] if tasks else None


def collect(folder,task,now,request,publish):
    from pipeline.stock_api import _Failure
    code,days,missing=task
    limit=6000
    params={"ts_code":code,"freq":"1min","start_date":min(missing)+" 09:30:00",
            "end_date":max(missing)+" 15:00:00","limit":limit}
    path=folder/"index-status.json"
    state=read_packet(path)
    try:
        rows=request(params)
    except _Failure as exc:
        if not exc.deferred:
            state[code]={"at":now.timestamp(),"error":exc.code,
                         "retry":now.timestamp()+max(300,exc.retry_seconds or 0)}
            publish(path,state)
        raise
    received=prefix(rows,code,set(days),now) if len(rows)<limit else {}
    cache=folder/(code+".json")
    existing=read_packet(cache)
    data={d:existing[d] for d in days if d in existing}
    for day,curve in received.items():
        if len(curve)>=len(data.get(day,[])):
            data[day]=curve
    if data and data!=existing:
        publish(cache,data)
    ready=sum(len(curve)==240 for curve in data.values())
    # Counts and field names are safe diagnostics. Keep raw source payloads private.
    note={"through":days[0],"at":now.timestamp(),"rows":len(rows),"days":ready,
          "latest":len(data.get(days[0],[])), "retry":now.timestamp()+(3600 if rows else 7200)}
    if rows and isinstance(rows[0],dict):
        note["fields"]=sorted(set(rows[0]) & {"ts_code","trade_time","close","amount","vol"})
        note["legible"]=sum(1 for r in rows if isinstance(r,dict) and r.get("ts_code")==code
                 and valid_number(r.get("amount")) and valid_number(r.get("vol")))
    state[code]=note
    publish(path,state)
    print("market minute reference",code,note,flush=True)
    return ready
