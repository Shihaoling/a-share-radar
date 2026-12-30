"""Low-priority repair of the complete 60-session A-share and Connect overview."""
from datetime import date
from http.client import HTTPException
from time import monotonic, sleep
import os
from pathlib import Path

import daily_flows as flows
from history_cadence import repair_turn
from pipeline.calendar import is_trading_day, shanghai_now
from pipeline.data_service import gate_state
from pipeline.stock_api import _Client, _Failure
from relay_quotes import publish
from research_valuation import read_packet
from market_fundamentals_history import idle_lock


def plan(old,state,now):
    """Look behind the current publication edge, including days never present in the file."""
    end=old.get("target_session","")
    if not end or end>now.date().isoformat() or is_trading_day(date.fromisoformat(end)) is not True:
        return {}
    calendar=list(flows.sessions(end,60))
    rows={t["date"]:t for t in old.get("history",[])}
    work={}
    for side in ("a","south"):
        # HKEX can publish after the 16:18 collection. Check again in the
        # existing off-hours windows. Respect individual retry holds and
        # still fill earlier dates if today's file is pending.
        check_current=(side=="south" and end==now.date().isoformat()
                       and 1000<=now.hour*60+now.minute<1158)
        for day in (calendar if check_current else calendar[1:]):
            row=rows.get(day,{}).get(side)
            if row and row.get("date")==day:
                continue
            if state.get("retry",{}).get(side+day,0)>now.timestamp():
                continue
            work[side]=day
            break
    return work


def allowed(now):
    # Historical work stops before the early collection jobs. During the
    # first minutes of the close, let price and auction checks run first.
    hm=now.hour*60+now.minute
    return (hm>=15*60+10 or hm<8*60) and now.minute!=18


class Idle(_Client):
    def reserve(self,api,options):
        from pipeline.data_service import reserve_request
        gate=Path(os.environ["RADAR_SERVICE_GATE_FILE"])
        with idle_lock(gate.with_suffix(".lock")),idle_lock(gate.with_suffix(".quotes.lock")):
            now=shanghai_now()
            if not allowed(now) or (repair_turn(now,gate,flows=True) and is_trading_day(now.date()) is True):
                raise _Failure("protected",deferred=True)
            cooldown,gap,reason,event=reserve_request(api,6,.000001,**options)
            if cooldown or gap or reason or event is None:
                raise _Failure(reason or "collector_busy",cooldown,deferred=True)
            return event


def fetch(params,deadline,fields):
    """Wait outside both locks. Yield to price and time-critical disclosure turns."""
    while monotonic()<deadline-5:
        now=shanghai_now()
        cooldown,gap,_=gate_state("moneyflow",6,bulk=True)
        if cooldown or not allowed(now):
            raise _Failure("cooldown",cooldown,deferred=True)
        if gap:
            sleep(min(2,gap+.035))
            continue
        second=now.second+now.microsecond/1e6
        if (now.minute%10 in (0,1,3,4,5,8,9) and 16<=second<=23
                or now.minute%10 in (3,8) and 23<=second<=29 or second>49):
            sleep(.45)
            continue
        client=Idle("",{"max_requests":1,"timeout_seconds":9,"budget_seconds":12},now)
        client.request_fields={"moneyflow":fields}
        try:
            return client.request_primary("moneyflow",params,bulk=True)
        except _Failure as exc:
            if not exc.deferred or exc.retry_seconds>0:
                raise
            sleep(.4)
    raise _Failure("spare_window_expired",deferred=True)


def domestic(day,cache,now,fields,reader=fetch):
    """Persist a verified page between windows, never publish until a terminal page."""
    from capital_flows import MONEYFLOW_PAGE
    path=cache/"partial"/(day+".json")
    partial=read_packet(path)
    rows=partial.get("rows",[]) if (partial.get("day")==day and
           0<=now.timestamp()-partial.get("at",0)<12*3600) else []
    ids={r["ts_code"] for r in rows}
    if len(ids)!=len(rows) or len(rows)>10000:
        rows,ids=[],set()
    deadline=monotonic()+56
    for _ in range(4):
        query={"trade_date":day.replace("-",""),"limit":MONEYFLOW_PAGE,"offset":len(rows)}
        page=reader(query,deadline,fields)
        if not page:
            result=flows.domestic(rows,day)
            if not result:
                path.unlink(missing_ok=True)
            return result
        unique={r.get("ts_code") for r in page}
        if (len(page)>MONEYFLOW_PAGE or len(unique)!=len(page) or not all(isinstance(c,str) and c for c in unique)
                or ids.intersection(unique) or any(r.get("trade_date")!=query["trade_date"] for r in page)
                or len(rows)+len(page)>10000):
            path.unlink(missing_ok=True)
            raise _Failure("invalid_pagination")
        ids.update(unique)
        rows.extend(page)
        publish(path,{"day":day,"at":now.timestamp(),"rows":rows})
    raise _Failure("unfinished_page",deferred=True)


def run(quotes,cache,fields,*,clock=shanghai_now,read_a=domestic,read_south=flows.southbound):
    now=clock()
    if not allowed(now):
        return
    cache.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=quotes/"capital-flows/overview.json"
    status=cache/"history-progress.json"
    old=read_packet(path)
    history=read_packet(status)
    jobs=plan(old,history,now)
    if not jobs:
        return
    retry={k:v for k,v in history.get("retry",{}).items() if now.timestamp()<v}
    result={}
    updates=[]
    for side,day in jobs.items():
        key=side+day
        try:
            if side=="south":
                row=read_south(day)
            else:
                # Only the two background archive workers look at this hint.
                # Neither a realtime request nor a closing sweep waits on it.
                hint=cache/"history-slot.json"
                publish(hint,{"at":now.timestamp(),"day":day})
                try:
                    row=read_a(day,cache,now,fields)
                finally:
                    hint.unlink(missing_ok=True)
            if not row or row.get("date")!=day:
                raise ValueError("unconfirmed")
            updates.append(dict(date=day,**{side:row}))
            result[side]=[day,"closed" if row.get("closed") else "verified"]
            retry.pop(key,None)
        except _Failure as exc:
            result[side]=[day,exc.code]
            if not exc.deferred:
                retry[key]=now.timestamp()+max(1800,exc.retry_seconds or 0)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,HTTPException) as exc:
            result[side]=[day,type(exc).__name__]
            retry[key]=now.timestamp()+3600
    with idle_lock(cache/"collector.lock"):
        # Re-read after I/O. A current publication may have advanced the right edge.
        current=read_packet(path)
        if current.get("target_session","")<old["target_session"]:
            return
        packet=flows.merge(current["target_session"],current,updates)
        if packet and current!=packet:
            publish(path,packet)
            path.chmod(0o644)
        if "a" in jobs and any("a" in r for r in updates):
            (cache/"partial"/(jobs["a"]+".json")).unlink(missing_ok=True)
        totals={k:sum(bool(r.get(k)) for r in packet["history"]) for k in ("a","south")}
        doc={"updated_at":clock().isoformat(timespec="seconds"),"jobs":result,"retry":retry,
             "coverage":totals,"goal":60,"target_session":packet["target_session"]}
        publish(status,doc)
    print("daily flow history",result,totals,flush=True)
    return doc
