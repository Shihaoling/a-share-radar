"""Time-aligned market observations. No network requests from an assistant answer."""
import math
import re

from pipeline.calendar import previous_trading_day
from market_pulse import checked
from research_valuation import read_packet

# A-share indices only. Never add a component index to a total-market index.
CODES = ("000002.SH","399107.SZ")
LABELS = tuple(f"{m//60:02d}:{m%60:02d}" for m in (*range(571,691),*range(781,901)))
# SXData reports the opening auction separately. Use the 241 observations in order,
# leaving the lunch gap without a synthetic 13:00 tick.
TAPE=("09:30",*LABELS)
# One anchor and sixty earlier sessions. Large initial repairs share only
# idle night turns. A single request always fits below the provider row cap.
HORIZON=61
WINDOW=20
SESSION = frozenset((*TAPE,"13:00"))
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


def prefix(rows,code,days,now,*,auction=False):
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
        if "13:00" in row and row["13:00"]!=[0,0]:
            continue
        if auction:
            if not row.get("09:30") or min(row["09:30"])<=0:
                continue
        elif "09:30" in row and row["09:30"]!=[0,0]:
            continue
        a=v=0
        series=[]
        for hm in TAPE if auction else LABELS:
            if not row.get(hm):
                break
            x,y=row[hm]
            a+=x
            v+=y
            series.append([round(a,2),round(v,2)])
        if series and a>0 and v>0:
            result[day]=series
    return result


def available(coverage,now,db):
    """If all outstanding tasks are waiting for their own retry, use that free
    interval as well. The shared one-minute gate is still enforced by the caller."""
    if coverage.get("missing_symbol_minutes")==0:
        return True
    if now.hour<15 or now.minute%10 not in (6,9):
        return False
    return not db.execute("SELECT 1 FROM minute_recovery_tasks WHERE complete=0 AND retry_at<=? LIMIT 1",
                          (now.timestamp(),)).fetchone()


def usable(curve,day,exchange,base):
    """A complete prefix alone cannot establish the exchange universe or units.
    Check both totals against an independent publication for that exact date."""
    if not (isinstance(curve,list) and len(curve)==len(TAPE) and exchange in ("sh","sz")
            and isinstance(base,dict) and base.get("date")==day):
        return False
    a=v=0
    for pair in curve:
        if not (type(pair) is list and len(pair)==2 and all(valid_number(x) for x in pair)
                and pair[0]>=a and pair[1]>=v):
            return False
        a,v=pair
    # Daily equity tables can include fixed-price after-hours trades. They are
    # used for a scale/coverage check only, never substituted into an intraday curve.
    for value,field in ((a,"amount"),(v,"volume")):
        expected=base.get(exchange+"_"+field)
        if not valid_number(expected) or not expected or abs(value/expected-1)>.01:
            return False
    return True


def history_due(folder,now):
    """Use idle index recovery slots only. No extra timer, no repeat after a verified pair."""
    latest=previous_trading_day(now.date(),include_today=now.hour>=15)
    if not latest:
        return None
    end=latest.isoformat()
    days=list(sessions(latest,HORIZON))
    active=days if now.hour>=22 or now.hour<7 else days[:21]
    marker=read_packet(folder/"index-status.json")
    tasks=[]
    for code in CODES:
        check=marker.get(code,{})
        if (check.get("retry",0)>now.timestamp() and (check.get("error") or check.get("through")==end)):
            continue
        data=read_packet(folder/(code+".json"))
        missing=[d for d in active if not isinstance(data.get(d),list) or len(data[d])!=len(TAPE)]
        if not missing:
            continue
        if (check.get("through")==end and check.get("at",0)>now.timestamp()-3600
                and not check.get("advance")):
            continue
        # Bound calendar span, not just the number of missing dates. Scattered
        # gaps on either side of a complete month cannot fit in one response.
        start=active.index(missing[0])
        chunk=set(active[start:start+WINDOW])
        tasks.append((check.get("at",0),code,days,[d for d in missing if d in chunk]))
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
    received=prefix(rows,code,set(missing),now,auction=True) if len(rows)<limit else {}
    cache=folder/(code+".json")
    existing=read_packet(cache)
    data={d:existing[d] for d in days if isinstance(existing.get(d),list)}
    for day,curve in received.items():
        if len(curve)>=len(data.get(day,[])):
            data[day]=curve
    if data and data!=existing:
        publish(cache,data)
    def complete(series):
        return isinstance(series,list) and len(series)==len(TAPE)
    ready=sum(complete(curve) for curve in data.values())
    # Counts and field names are safe diagnostics. Keep raw source payloads private.
    note={"through":days[0],"at":now.timestamp(),"rows":len(rows),"days":ready,
          "latest":len(data.get(days[0],[])), "retry":now.timestamp()+(3600 if rows else 7200)}
    if (ready<len(days) and missing and all(complete(received.get(d)) for d in missing)):
        # A completed chunk of a larger repair can yield to the next one.
        # Any interrupted/partial/empty response keeps the normal backoff.
        note.update(advance=True,retry=now.timestamp()+180)
    if rows and isinstance(rows[0],dict):
        note["fields"]=sorted(set(rows[0]) & {"ts_code","trade_time","close","amount","vol"})
        note["legible"]=sum(1 for r in rows if isinstance(r,dict) and r.get("ts_code")==code
                 and valid_number(r.get("amount")) and valid_number(r.get("vol")))
    state[code]=note
    publish(path,state)
    print("market minute reference",code,note,flush=True)
    return ready
