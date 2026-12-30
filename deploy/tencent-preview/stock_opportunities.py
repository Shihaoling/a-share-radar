"""One optional read in a released slot. Never enqueue work behind the live relay."""
from contextlib import closing
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import time

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from pipeline.data_service import gate_state, reserve_request, primary_token
from pipeline.stock_api import _Client, _Failure
from history_cadence import closing_probe
from market_fundamentals_history import idle_lock
from relay_quotes import publish
from research_valuation import read_packet
import stock_minute_recovery as stock

LIVE = "rt_min_daily"
MINUTE_FIELDS = "ts_code,freq,time,open,close,high,low,vol,amount"
GUARD_SECONDS = 1.3


def slot(now):
    m = now.hour*60 + now.minute
    # Until the end-of-day batch is released, fill only in gaps between
    # existing workers. Fewer attempts once long archive work can start.
    if 902<=m<1125:
        if now.minute==27 or (now.hour==16 and now.minute==18):
            return None
        for second in ((4,44) if m<1000 else (44,)):
            if 0<=now.second+now.microsecond/1e6-second<GUARD_SECONDS:
                return (now.date(),m,second)
        return None
    if not (570 <= m < 690 or 780 <= m < 900) or now.minute==17:
        return None
    if now.minute % 2 == 1:
        second = 52
    elif now.minute % 10 == 6:
        second = 22
    else:
        return None
    if 0 <= now.second + now.microsecond/1e6 - second < GUARD_SECONDS:
        return (now.date(), m, second)
    return None


class SpareClient(_Client):
    def __init__(self, now):
        super().__init__("", {"max_requests":1, "timeout_seconds":7, "budget_seconds":9}, now)
        self.request_fields = {LIVE:MINUTE_FIELDS, "stk_mins":"ts_code,trade_time,close"}

    def decode_rows(self, payload, api, *, primary=False):
        if api!=LIVE or not isinstance(payload,dict) or payload.get("code")!=0:
            return super().decode_rows(payload,api,primary=primary)
        data=payload.get("data")
        keys=data.get("fields") if isinstance(data,dict) else None
        # Some forwards always return the whole minute row, irrespective of
        # projection. Accept only a complete, known schema with a dated clock.
        if isinstance(keys,list) and all(isinstance(k,str) for k in keys):
            allowed=set(MINUTE_FIELDS.split(","))|{"trade_time","trade_date","volume","pre_close","change","pct_chg"}
            print("minute schema",sorted(allowed.intersection(keys)),len(keys),flush=True)
            if (len(keys)==len(set(keys)) and set(keys)<=allowed and {"ts_code","close"}<=set(keys)
                    and len({"time","trade_time"}.intersection(keys))==1):
                self.request_fields[LIVE]=",".join(keys)
        rows=super().decode_rows(payload,api,primary=primary)
        output=[]
        for row in rows:
            stamp=row.get("time",row.get("trade_time"))
            if not isinstance(stamp,str):
                continue
            day=row.get("trade_date")
            if day:
                if str(day).replace("-","")!=self.now.strftime("%Y%m%d"):
                    continue
                if len(stamp)==8:
                    stamp=self.now.date().isoformat()+" "+stamp
            # The request fixes 1MIN. Reject a reported different frequency.
            if not output:
                print("minute response",len(rows),"clock length",len(stamp),
                      "dated",stamp.startswith(self.now.date().isoformat()),"frequency",row.get("freq") in (None,"1MIN","1min"),flush=True)
            output.append(dict(row,time=stamp,freq=row.get("freq","1MIN")))
        return output

    def reserve(self, api, options):
        gate = Path(os.environ["RADAR_SERVICE_GATE_FILE"])
        # A slightly late ETF publication can leave a fractional spacing
        # delay. Sleep outside both locks, never beyond our own admission.
        remaining=GUARD_SECONDS-(shanghai_now()-self.now).total_seconds() if slot(self.now) else 2.5
        cooldown,gap,_=gate_state(api,6,bulk=options.get("bulk",False))
        if not cooldown and 0<gap<remaining-.03:
            time.sleep(gap+.02)
        with idle_lock(gate.with_suffix(".lock")), idle_lock(gate.with_suffix(".quotes.lock")):
            current = shanghai_now()
            if slot(self.now):
                if slot(current) != slot(self.now):
                    raise _Failure("slot_expired", deferred=True)
            elif api != "stk_mins" or not publication_slot(self.now) or (current-self.now).total_seconds() > 3:
                raise _Failure("slot_expired", deferred=True)
            cool,gap,reason,event = reserve_request(api,6,.000001,**options)
            if cool or gap or reason or event is None:
                raise _Failure(reason or "relay_busy",deferred=True)
            return event


def candidates(db, now, state):
    """Bound all work to keyed reads. Look first at recently opened instruments."""
    today=now.date().isoformat()
    since=now.timestamp()-86400*3
    # Keep the newest in view, but do not give the same first 30 symbols
    # every slot. Keyset rotation also survives changes in the watched set.
    watch=[c for c, in db.execute("""SELECT code FROM watched WHERE kind='stock' AND stamp>=?
              ORDER BY stamp DESC,code LIMIT 10""",(since,))]
    recent=[c for c, in db.execute("""SELECT code FROM watched WHERE kind='stock' AND stamp>=? AND code>?
              ORDER BY code LIMIT 24""",(since,state.get("watch_cursor","")))]
    state["watch_cursor"]=recent[-1] if len(recent)==24 else ""
    watch.extend(recent)
    pool=[c for c, in db.execute("""SELECT code FROM board_stock_bases WHERE day=? AND code>?
              AND previous_close>0 ORDER BY code LIMIT 32""",(today,state.get("cursor","")))]
    state["cursor"]=pool[-1] if len(pool)==32 else ""
    return [c for c in dict.fromkeys([*watch,*pool]) if isinstance(c,str) and stock.A_SHARE.fullmatch(c)],set(watch)


def choose(db, now, codes, watched, state):
    day=now.date().isoformat()
    # A quote timestamp is not proof of a finished minute in the future.
    until=(now-timedelta(seconds=65)).strftime("%H:%M")
    closed=now.hour>=15
    wanted={m for m in stock.MINUTES if m<=until}
    if not wanted or state.get("pause",0)>now.timestamp():
        return None
    prior=state.get("checked",{})
    order=[]
    for i,code in enumerate(codes):
        if prior.get(code,0)>now.timestamp()-(10*3600 if closed else 1800):
            continue
        rows={m[11:16] for m, in db.execute("""SELECT minute FROM chart_points
               WHERE kind='stock' AND code=? AND day=?""",(code,day))}
        holes=wanted-rows
        if rows and holes:
            order.append((code not in watched,-len(holes),i,code))
        # No need to scan non-watchlist instruments once a viewed one qualifies.
        if order and not order[0][0] and code not in watched:
            break
    return min(order)[-1] if order else None


def completed(rows, code, now, *, auction=False):
    """Strictly end-labelled, dated 1MIN bars only. Reject conflicts and other instruments."""
    day=now.date().isoformat()
    allowed=stock.MINUTES+("09:30",) if auction else stock.MINUTES
    sample=[]
    for row in rows:
        if (not isinstance(row,dict) or row.get("ts_code")!=code or str(row.get("freq","")).upper()!="1MIN"
                or not isinstance(row.get("time"),str) or row["time"][11:16] not in allowed
                or row["time"][11:16]>now.strftime("%H:%M")):
            continue
        sample.append({"ts_code":code,"trade_time":row["time"],"close":row.get("close")})
    return stock.checked_minutes(sample,{code},day)


def repair(db,code,now,rows):
    # Distinguish a live supplement from the independent after-hours reconciliation.
    day=now.date().isoformat()
    closed=now.hour*60+now.minute>=902
    bars=completed(rows,code,now,auction=closed)
    opening=bars.pop((code,"09:30"),None)
    before=db.total_changes
    with db:
        db.executemany("INSERT OR IGNORE INTO chart_points VALUES('stock',?,?,?,?,?)",(
            (c,day,day+'T'+m,day+'T'+m+':00+08:00',price) for (c,m),price in bars.items()))
        added=db.total_changes-before
        if closed and len(bars)==len(stock.MINUTES):
            # Separate from both live ticks and the independently reconciled
            # stk_mins archive. This must never mark a batch job as completed.
            db.execute("""CREATE TABLE IF NOT EXISTS stock_day_curves(
                day TEXT,code TEXT,body TEXT NOT NULL,PRIMARY KEY(day,code)) WITHOUT ROWID""")
            values=[opening]+[bars[code,m] for m in stock.MINUTES]
            db.execute("DELETE FROM stock_day_curves WHERE day<?",((now.date()-timedelta(days=10)).isoformat(),))
            db.execute("INSERT OR REPLACE INTO stock_day_curves VALUES(?,?,?)",
                       (day,code,json.dumps(values,separators=(",",":"),allow_nan=False)))
    return len(bars),added


def archive_job(db,now,codes):
    from cycle_collect import Job, domestic_windows, DONE
    day=previous_trading_day(now.date())
    if not day:
        return None
    end=day.isoformat()
    for code in codes:
        for first,last in reversed(list(domestic_windows(end))):
            for feed in ("daily","daily_basic"):
                tag="/".join((feed,code,first))
                receipt=db.execute("SELECT retry FROM receipts WHERE tag=?",(tag,)).fetchone()
                if not receipt or receipt[0]<=now.timestamp():
                    return Job(feed,first,last,code,tag=tag,retry=60*86400 if last>=end else DONE)
    return None


def historical(root,now,codes,client):
    from cycle_collect import REQUEST_FIELDS, store, retry_job
    folder=root/"cycles"
    if not (folder/"cycles.sqlite3").is_file():
        return "awaiting_archive"
    with idle_lock(folder/"collector.lock"), closing(sqlite3.connect(folder/"cycles.sqlite3",timeout=.2)) as db:
        job=archive_job(db,now,codes)
        if not job:
            return "no_history_gap"
        client.request_fields.update(REQUEST_FIELDS)
        try:
            rows=client.request_primary(job.feed,job.params(),bulk=True)
            with db:
                count=store(db,job,rows,shanghai_now())
        except _Failure as exc:
            if not exc.deferred:
                with db:
                    retry_job(db,job,now,exc)
            raise
        return job.feed+" "+job.symbol+" "+str(count)


def live(root,now,client,state):
    closed=now.hour>=15
    if closed and state.get("published"):
        return "history_available"
    with closing(sqlite3.connect(root/"research.sqlite3",timeout=.15)) as db:
        codes,watched=candidates(db,now,state)
        # Reserve one slot per ten minutes for long history, even on busy days.
        if (closed or now.second>=52) and state.get("pause",0)<=now.timestamp() and not gate_state(LIVE)[0]:
            code=choose(db,now,codes,watched,state)
            if code:
                try:
                    rows=client.request_primary(LIVE,{"ts_code":code,"freq":"1MIN"})
                except _Failure as exc:
                    if not exc.deferred:
                        delay=7*86400 if exc.code in ("api_denied","authorization_denied") else 600
                        state["pause"]=now.timestamp()+max(delay,exc.retry_seconds or 0)
                        state["reason"]=exc.code
                    raise
                n,added=repair(db,code,now,rows)
                state.setdefault("checked",{})[code]=now.timestamp()
                if not n:
                    state.update(pause=now.timestamp()+1800,reason="no_valid_live_bars")
                else:
                    state.pop("pause",None)
                    state.pop("reason",None)
                    state["filled"]=state.get("filled",0)+added
                return f"{LIVE} {code} valid={n} missing_filled={added}"
    if closed:
        return "awaiting_history"
    return historical(root,now,codes,client)


def publication_slot(now):
    h,m=now.hour,now.minute
    # Do not turn an overdelayed spare timer into another publication probe.
    return ((h,m) in ((11,36),(12,12)) or
            36<=now.second<=40 and closing_probe(now) is not None)


def publication(root,now,client):
    """Only launch full batches when the endpoint actually supplies a completed period."""
    day=now.date().isoformat()
    morning=now.hour<13
    end="11:30" if morning else "15:00"
    with closing(sqlite3.connect(root/"research.sqlite3",timeout=.2)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_history_jobs'").fetchone():
            complete=db.execute("SELECT count(*) FROM stock_history_jobs WHERE day=? AND coverage>=?",(day,120 if morning else 240)).fetchone()[0]
            expected=db.execute("SELECT count(*) FROM board_stock_bases WHERE day=?",(day,)).fetchone()[0]
            if expected and complete>=expected:
                return "current",False
        codes=[row[0] for row in db.execute("""SELECT code FROM board_stock_bases WHERE day=? AND previous_close>0
                   AND code IN ('600519.SH','601318.SH','000001.SZ','300750.SZ')""",(day,))]
        if not codes:
            return "no_session",False
    rows=client.request_primary("stk_mins",{"ts_code":",".join(codes),"freq":"1min",
             "start_date":day+" 09:30:00","end_date":day+" "+end+":00"},bulk=True)
    valid=stock.checked_minutes(rows,set(codes),day)
    ready=any((c,end) in valid and sum(k==c and m in stock.MINUTES for k,m in valid)>=(118 if morning else 238) for c in codes)
    return "publication "+end+" "+str(len(valid)),ready


def closing_backlog(root,now):
    """A successful release check stays valid for the day. A budget-limited
    sweep can resume on an existing check, without polling the provider again.
    """
    day=now.date().isoformat()
    receipt=read_packet(root/"evening-stock-suspensions.json")
    halted=set(receipt.get("codes",[])) if receipt.get("trade_date")==day else set()
    path=root/"research.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_history_jobs'").fetchone():
            return True
        rows=db.execute("""SELECT b.code FROM board_stock_bases b
            LEFT JOIN stock_history_jobs j ON b.day=j.day AND b.code=j.code
            WHERE b.day=? AND b.previous_close>0 AND (j.code IS NULL OR
            (j.coverage<240 AND j.retry_at<=?))""",(day,now.timestamp()))
        return any(code not in halted and stock.A_SHARE.fullmatch(code) for code, in rows)


def dispatch(state,now):
    """True consumes this wake. A successful release check continues into the ordinary sweep."""
    if is_trading_day(now.date()) is not True or not (slot(now) or publication_slot(now)):
        return True
    if not primary_token():
        return True
    root=state/"asset-research"
    path=root/"spare-repair.json"
    try:
        with idle_lock(root/"stock-minute-recovery.lock"):
            client=SpareClient(now)
            record=read_packet(path)
            if record.get("date")!=now.date().isoformat():
                record={k:record[k] for k in ("pause","reason","schema","cursor","watch_cursor") if k in record}
                record["date"]=now.date().isoformat()
            # Only a schema failure from the old projection is superseded.
            # Shared transport, permission and host holds are never touched.
            if not record.get("schema") and record.get("reason")=="invalid_payload":
                record.pop("pause",None)
            record["schema"]=2
            if now.hour>=15 and record.get("published"):
                if slot(now):
                    return True
                # Only a scheduled publication check reaches here. Preserve
                # the per-symbol retry dates and ordinary recovery limits.
                due=closing_backlog(root,now)
                record["last_backlog"]=[now.isoformat(timespec="seconds"),"resume" if due else "no_due_jobs"]
                publish(path,record)
                return not due
            pending=record.get("pending_check",0)
            # A rejected lock/spacing admission spent no provider call. Allow
            # one replacement in a later idle slot, not an immediate retry.
            retry=slot(now) and now.hour>=15 and pending and 0<=now.timestamp()-pending<130
            if slot(now) and not retry:
                try:
                    result=live(root,now,client,record)
                    record["result"]=result
                except _Failure as exc:
                    result=record["result"]=exc.code
                record["time"]=now.isoformat(timespec="seconds")
                publish(path,record)
                print("spare",result,flush=True)
                return True
            try:
                message,ready=publication(root,now,client)
            except _Failure as exc:
                if now.hour>=15:
                    record.pop("pending_check",None)
                    if not retry and exc.deferred and exc.code in (
                            "slot_expired","relay_busy","collector_busy","shared_spacing","budget_exhausted"):
                        record["pending_check"]=now.timestamp()
                    record["last_probe"]=[now.isoformat(timespec="seconds"),exc.code]
                    publish(path,record)
                raise
            if now.hour>=15:
                record.pop("pending_check",None)
                record["last_probe"]=[now.isoformat(timespec="seconds"),message]
                if ready or message=="current":
                    record["published"]=now.isoformat(timespec="seconds")
                publish(path,record)
            print(message,ready,flush=True)
            return not ready
    except (_Failure,OSError,sqlite3.Error,KeyError,ValueError) as exc:
        print("spare deferred",exc.code if isinstance(exc,_Failure) else type(exc).__name__,flush=True)
        return True
