"""Recover exact stock minute closes and project equal-weight sector gaps."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from contextlib import closing, nullcontext
from datetime import datetime, timedelta
import fcntl
from itertools import groupby
import json
import math
from operator import itemgetter
import os
from pathlib import Path
import re
import sqlite3
import time

from pipeline.calendar import is_trading_day, shanghai_now
from pipeline.data_service import primary_token
from pipeline.stock_api import FIELDS, _Client, _Failure
from constituent_live import A_SHARE
from market_gap_recovery import session
from relay_common import STATE, relay_guard
from relay_quotes import publish
from collector_db import connect as collector_connect, locked, retry_locked
from recovery_priority import GapLedger, bounded_writes, due_stamp
from sector_directory import mapping
from history_cadence import release_window_delay
from cross_market_members import member_changes

PCB = "885959.TI"
SECTOR = re.compile(r"[0-9]{6}(?:R?\.TI|\.(?:SI|SH|SZ))")
BATCH_SIZE = 24
MINUTES = tuple(f"{hour:02}:{minute:02}" for hour, minute in
                ((m//60,m%60) for m in (*range(571,691), *range(781,901))))
VALID_MINUTES = frozenset((*MINUTES, "09:30","13:00"))
SCHEMA = """
CREATE TABLE IF NOT EXISTS stock_history_minutes(day TEXT, code TEXT, minute TEXT, close REAL,
    PRIMARY KEY(day,code,minute)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS stock_history_jobs(day TEXT, code TEXT, attempted REAL, retry_at REAL,
    coverage INTEGER, outcome TEXT, PRIMARY KEY(day,code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS board_history_recovered(day TEXT,code TEXT,minute TEXT,
    PRIMARY KEY(day,code,minute)) WITHOUT ROWID;
"""
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:00(?:\+08:00)?$")


def read_rosters(output):
    rosters = {}
    for path in (output/"sector-members").glob("*.json"):
        if not SECTOR.fullmatch(path.stem):
            continue
        try:
            row = mapping(path)
        except (OSError,ValueError):
            continue
        if row.get("status") == "ready" and row.get("code") == path.stem:
            codes = {r["code"] for r in row.get("members",[])
                     if isinstance(r,dict) and isinstance(r.get("code"),str)}
            if any(A_SHARE.fullmatch(code) for code in codes):
                rosters[path.stem] = codes
    return rosters


def checked_minutes(rows, requested, day):
    bars, conflicts = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        code, stamp, close = row.get("ts_code"),row.get("trade_time"),row.get("close")
        if (not isinstance(code, str) or code not in requested or not isinstance(stamp,str) or not STAMP.fullmatch(stamp)
                or stamp[:10]!=day or stamp[11:16] not in VALID_MINUTES
                or type(close) not in (int,float) or not math.isfinite(close) or close<=0):
            continue
        key = code,stamp[11:16]
        if key in bars and bars[key] != close:
            conflicts.add(key)
        bars[key] = close
    return {key:close for key,close in bars.items() if key not in conflicts}


def store_minutes(db, day, requested, rows, now, *, completed=None):
    bars = checked_minutes(rows,requested,day)

    def write():
        ready = []
        with db:
            db.executemany("INSERT OR IGNORE INTO stock_history_minutes VALUES(?,?,?,?)",
                           ((day,code,minute,close) for (code,minute),close in bars.items()))
            # A dated minute-end bar fills the missing position. Existing observed quotations retain their timestamps.
            db.executemany("INSERT OR IGNORE INTO chart_points VALUES('stock',?,?,?,?,?)", (
                (code,day,day+"T"+minute,day+"T"+minute+":00+08:00",close) for (code,minute),close in bars.items()))
            for code in requested:
                minutes={r[0] for r in db.execute(
                    """SELECT minute FROM stock_history_minutes WHERE day=? AND code=?
                       AND typeof(close) IN ('real','integer') AND close>0 AND close<1e12""",(day,code))}
                count=sum(minute in minutes for minute in MINUTES)
                if count == len(MINUTES):
                    ready.append(code)
                db.execute("INSERT OR REPLACE INTO stock_history_jobs VALUES(?,?,?,?,?,?)",
                           (day,code,now, now+2100,count,
                            "complete" if count==240 else "partial" if count else "empty"))
        if completed is not None:
            completed.extend(ready)
        return len(bars)

    return retry_locked(write, attempts=5, base=0.5)


def minute_cross_sections(db, day):
    # A streaming cursor holds its WAL read snapshot across minutes. A separate
    # writer can commit new rows without upgrading that snapshot (SQLITE_BUSY_SNAPSHOT).
    path = db.execute("PRAGMA database_list").fetchone()[2]
    if path and not db.in_transaction:
        reader = closing(sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=30))
    else:
        # Preserve visibility of uncommitted rows and private in-memory fixtures.
        reader = nullcontext(db)
    with reader as connection:
        if connection is not db:
            connection.execute("PRAGMA temp_store=FILE")
        rows = connection.execute(
            "SELECT code,minute,close FROM stock_history_minutes WHERE day=? ORDER BY minute,code", (day,))
        yield from groupby(rows, key=itemgetter(1))


def reproject(db, day, rosters, *, state=None, outcomes=None):
    if not rosters:
        return {}
    bases = {code: prior for code,prior in db.execute(
        "SELECT code,pre_close FROM bars WHERE kind='stock' AND day=? AND pre_close>0",(day,))}
    for code,prior in db.execute("SELECT code,previous_close FROM board_stock_bases WHERE day=? AND previous_close>0",(day,)):
        bases.setdefault(code,prior)
    universe = set().union(*rosters.values())
    tracked = universe & bases.keys()
    hk = member_changes(state,day,universe) if state is not None else {}
    existing = defaultdict(set)
    prior_counts = defaultdict(dict)
    for code,minute,rebuilt,quoted,total,stamp in db.execute(
            "SELECT code,minute,rebuilt,quoted,total,stamp FROM constituent_minutes WHERE day=?",(day,)):
        if code not in rosters:
            continue
        label=minute[11:16]
        # Never replace real-time observations, change member denominators
        # on a stored point, or displace a later timestamp inside the minute.
        if (rebuilt==1 and total==len(rosters[code]) and quoted<total and
                stamp==minute+":00+08:00"):
            prior_counts[code][label]=quoted
        else:
            existing[code].add(label)
    rosters = {code: members for code, members in rosters.items()
               if members and not existing[code].issuperset(VALID_MINUTES)}
    if not rosters:
        return {}
    inserted = Counter()
    # Stream one cross-section at a time so a market-wide repair stays inside the worker memory limit.
    for minute, group in minute_cross_sections(db, day):
        changes = {code:(close/bases[code]-1)*100 for code,_,close in group if code in tracked}
        changes.update(hk.get(minute,{}))
        hits = set(changes)
        stamps = day+"T"+minute+":00+08:00"
        clock_key = day+"T"+minute
        rows = []
        for board, codes in rosters.items():
            if minute in existing[board]:
                continue
            matched = codes & hits
            if len(matched)*5 >= len(codes)*4 and len(matched)>prior_counts[board].get(minute,0):
                value = math.fsum(changes[code] for code in matched)/len(matched)
                rows.append((board,day,clock_key,stamps,stamps,value,len(matched),len(codes),1))
        if rows:
            def write_cross_section():
                added = Counter()
                with db:
                    for row in rows:
                        cursor = db.execute("""INSERT INTO constituent_minutes VALUES(?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(code,day,minute) DO UPDATE SET
                            oldest=excluded.oldest,change=excluded.change,quoted=excluded.quoted
                          WHERE constituent_minutes.rebuilt=1
                            AND excluded.stamp=constituent_minutes.stamp
                            AND excluded.total=constituent_minutes.total
                            AND excluded.quoted>constituent_minutes.quoted""",row)
                        if cursor.rowcount:
                            db.execute("INSERT OR IGNORE INTO board_history_recovered VALUES(?,?,?)",(day,row[0],clock_key))
                            added[row[0]] += 1
                return added
            done=retry_locked(write_cross_section, attempts=5, base=0.5)
            if outcomes is not None:
                outcomes["improved_minutes"] += sum(n for c,n in done.items() if minute in prior_counts[c])
            inserted.update(done)
    return dict(inserted)


def recovery_report(db, day, rosters, output, outcomes):
    def count(code):
        state = db.execute("""SELECT count(*),max(stamp) FROM constituent_minutes WHERE day=? AND code=?""",
                           (day,code)).fetchone()
        recovered = db.execute("SELECT count(*) FROM board_history_recovered WHERE day=? AND code=?",(day,code)).fetchone()[0]
        return {"points":state[0],"latest":state[1],"recovered":recovered}
    stats = db.execute("""SELECT count(*),sum(CASE WHEN outcome='complete' THEN 1 ELSE 0 END)
                       FROM stock_history_jobs WHERE day=?""",(day,)).fetchone()
    sector_total = db.execute("SELECT count(DISTINCT code),count(*) FROM board_history_recovered WHERE day=?",(day,)).fetchone()
    packet = {"trade_date":day,"checked_at":shanghai_now().isoformat(),"pcb":count(PCB),
              "complete_rosters":len(rosters),"stock_codes_attempted":stats[0],"complete_stock_minutes":stats[1] or 0,
              "boards_recovered":sector_total[0],"board_minutes_added":sector_total[1],"last_run":dict(outcomes)}
    publish(output,packet)
    print(json.dumps(packet,ensure_ascii=False),flush=True)


def reconcile_committed(db, day, ledger):
    """A killed worker may leave durable, complete rows with an open ledger key.

    Look only at outstanding keys. Do not infer completeness from a job flag
    or a board estimate, and never settle future sessions.
    """
    confirmed, inconsistent = [], set()
    for key in ledger.open_keys("quote", "stock_minute|"):
        _, _, tail = key.partition("|")
        stamp, _, code = tail.partition("|")
        if not A_SHARE.fullmatch(code) or stamp > day:
            continue
        try:
            if len(stamp) != 10 or is_trading_day(stamp) is not True:
                continue
        except ValueError:
            continue
        job = db.execute("SELECT coverage FROM stock_history_jobs WHERE day=? AND code=?",
                         (stamp, code)).fetchone()
        if not job or job[0] != len(MINUTES):
            continue
        valid = {r[0] for r in db.execute("""SELECT minute FROM stock_history_minutes
                  WHERE day=? AND code=? AND typeof(close) IN ('real','integer') AND close>0 AND close<1e12""",
                  (stamp, code))}
        if valid.issuperset(MINUTES):
            confirmed.append(key)
        elif stamp == day:
            inconsistent.add(code)
    if confirmed:
        ledger.resolve("quote", confirmed, now=time.time())
    return len(confirmed), inconsistent


def prune_history(db, day, deadline):
    """Short independent transactions. A clean database needs no writer."""
    cutoff = (datetime.fromisoformat(day).date()-timedelta(days=7)).isoformat()
    for table, key in (("stock_history_minutes","day,code,minute"),
                       ("board_history_recovered","day,code,minute"), ("stock_history_jobs","day,code")):
        while time.monotonic()+25 < deadline and db.execute(
                f"SELECT 1 FROM {table} WHERE day<? LIMIT 1", (cutoff,)).fetchone():
            with db:
                db.execute(f"""DELETE FROM {table} WHERE ({key}) IN
                               (SELECT {key} FROM {table} WHERE day<? LIMIT 6000)""", (cutoff,))


def resume_boards(db, private, day, outcomes, deadline):
    """A committed stock and a projected board have independent lifetimes."""
    for path in sorted((private/"pending-boards").glob("????-??-??.json")):
        prior = path.stem
        if prior > day or path.is_symlink():
            continue
        try:
            if is_trading_day(prior) is not True:
                continue
            if (datetime.fromisoformat(day)-datetime.fromisoformat(prior)).days > 7:
                outcomes["expired_board_jobs"] += 1
                path.unlink(missing_ok=True)
                continue
            if time.monotonic()+45 >= deadline:
                outcomes["boards_deferred"] += 1
                return
            saved = mapping(path)
            if saved.get("trade_date") != prior or not isinstance(saved.get("rosters"), dict):
                raise ValueError("invalid saved board roster")
            # Do not substitute today's constituents or shrink the 80% denominator.
            old = {}
            for code, members in saved["rosters"].items():
                if not SECTOR.fullmatch(code) or not isinstance(members,list) or not members:
                    raise ValueError("invalid saved members")
                if any(not isinstance(c,str) for c in members) or len(set(members)) != len(members):
                    raise ValueError("inconsistent saved members")
                old[code] = set(members)
            inserted = reproject(db, prior, old, state=private.parent, outcomes=outcomes)
            outcomes["resumed_board_minutes"] += sum(inserted.values())
            outcomes["resumed_board_jobs"] += 1
            path.unlink(missing_ok=True)
        except (OSError, sqlite3.Error, ValueError, TypeError):
            outcomes["boards_deferred"] += 1


@bounded_writes()
def recover(state, day, request, *, budget=1250, morning_only=False, published_early=False, ledger=None):
    output = state/"quote-output"
    private = state/"asset-research"
    outcomes = Counter()
    deadline = time.monotonic()+budget
    with closing(collector_connect(private/"research.sqlite3", timeout=.65)) as db:
        db.execute("PRAGMA temp_store=FILE")
        retry_locked(lambda: db.executescript(SCHEMA), attempts=3, base=0.5)
        resume_boards(db, private, day, outcomes, deadline)

        inconsistent = set()
        if ledger is not None:
            try:
                count, inconsistent = reconcile_committed(db, day, ledger)
                if count:
                    outcomes["previously_committed"] = count
            except (OSError, sqlite3.Error):
                outcomes["ledger_deferred"] += 1
                ledger = None
        if not outcomes["ledger_deferred"]:
            try:
                # Keep one bounded maintenance slice for all three tables.
                prune_history(db, day, min(deadline, time.monotonic()+40))
            except sqlite3.OperationalError as exc:
                if not locked(exc):
                    raise
                outcomes["prune_deferred"] += 1
        rosters = read_rosters(output)
        targets = set().union(*rosters.values()) if rosters else set()
        daily = {r[0] for r in db.execute("SELECT code FROM bars WHERE kind='stock' AND day=? AND pre_close>0",(day,))}
        if morning_only or published_early:
            daily.update(r[0] for r in db.execute(
                "SELECT code FROM board_stock_bases WHERE day=? AND previous_close>0",(day,)))
        if morning_only:
            # Use primary-key ranges by instrument. A day-only filter scans
            # every retained session and counts 09:30 as a completed bar.
            completed = {code for code in daily if db.execute("""SELECT count(*) FROM chart_points
                 WHERE kind='stock' AND code=? AND day=? AND minute BETWEEN ? AND ?""",
                 (code,day,day+"T09:31",day+"T11:30")).fetchone()[0]>=120}
            daily.difference_update(completed)
        dates = mapping(private/"evening-stock-suspensions.json")
        halted = set(dates.get("codes",[])) if dates.get("trade_date")==day else set()
        known = {code:(attempted,retry_at,coverage) for code,attempted,retry_at,coverage in db.execute(
            "SELECT code,attempted,retry_at,coverage FROM stock_history_jobs WHERE day=?",(day,))}
        for code in inconsistent:
            known.pop(code, None)
        pcb = rosters.get(PCB,set())
        marker = private/"pending-boards"/(day+".json")
        registered = False

        def project(members):
            return retry_locked(lambda: reproject(db,day,members,state=state,outcomes=outcomes), attempts=4, base=0.6)

        for selection in (pcb, (targets | daily)-pcb):
            now=time.time()
            todo=sorted((c for c in (selection & daily)-halted
                   if A_SHARE.fullmatch(c) and known.get(c,(0,0,0))[1]<=now and known.get(c,(0,0,0))[2]<240),
                   key=lambda c:(known.get(c,(0,0,0))[0],c))
            if ledger is not None and todo:
                # Older sessions and longer-standing gaps take the next batch.
                keys = ["stock_minute|%s|%s" % (day, code) for code in todo]
                try:
                    ledger.observe("quote", [(key, due_stamp(day)) for key in keys], now=now)
                    todo = [key.rsplit("|", 1)[1]
                            for key in ledger.rank("quote", keys, now=now, preserve_ties=True)]
                except (OSError, sqlite3.Error):
                    outcomes["ledger_deferred"] += 1
                    ledger = None
            blocks = [todo[i:i+BATCH_SIZE] for i in range(0,len(todo),BATCH_SIZE)]
            for j,codes in enumerate(blocks):
                if time.monotonic()+25>=deadline:
                    break
                result = fetch_batch(codes,day,request,outcomes,deadline,end="11:30:00" if morning_only else "15:00:59")
                if result is None:
                    break
                if result is False:
                    outcomes["deferred_batches"] += 1
                    if outcomes["deferred_batches"] >= 5:
                        break
                    continue
                if not isinstance(result, list):
                    outcomes["invalid_reply"] += 1
                    continue
                if morning_only:
                    result = [r for r in result if isinstance(r, dict) and isinstance(r.get("trade_time"), str)
                              and r["trade_time"][11:16] <= "11:30"]
                represented = {c for c, _ in checked_minutes(result, set(codes), day)}
                if ledger is not None:
                    try:
                        ledger.attempted("quote", [f"stock_minute|{day}|{code}" for code in codes])
                    except (OSError, sqlite3.Error):
                        outcomes["ledger_deferred"] += 1
                        ledger = None
                if result and not represented:
                    outcomes["unmatched_reply"] += 1
                    continue
                if 0 < len(represented) < len(codes):
                    # A truncated response may omit whole symbols. Only split
                    # a strict subset, never requeue the same batch forever.
                    unparsed = [code for code in codes if code not in represented]
                    size = min(len(represented), BATCH_SIZE//2)
                    blocks.extend(unparsed[i:i+size] for i in range(0,len(unparsed),size))
                    codes = [code for code in codes if code in represented]
                before = time.time()
                if represented and rosters and not registered and not marker.exists():
                    publish(marker, {"trade_date": day,
                                     "rosters": {k:sorted(v) for k,v in rosters.items()}})
                    registered = True
                ready = []
                count = store_minutes(db,day,set(codes),result,before,completed=ready)
                if ledger is not None and ready:
                    try:
                        ledger.resolve("quote", [f"stock_minute|{day}|{code}" for code in ready],
                                       now=time.time())
                    except (OSError, sqlite3.Error):
                        outcomes["ledger_deferred"] += 1
                        ledger = None
                outcomes["minute_rows_observed"] += count
                outcomes["batches"] += 1
                if j and j%30==0:
                    print(json.dumps({"date":day,"batches":outcomes["batches"],
                                      "minute_rows_observed":outcomes["minute_rows_observed"]}),flush=True)
                if selection is not pcb and outcomes["batches"]%60==0:
                    project(rosters)
                    recovery_report(db,day,rosters,private/"stock-minute-recovery-report.json",outcomes)
            if selection is pcb:
                project({PCB:pcb} if pcb else {})
                recovery_report(db,day,rosters,private/"stock-minute-recovery-report.json",outcomes)
        project(rosters)
        if registered:
            marker.unlink(missing_ok=True)
        recovery_report(db,day,rosters,private/"stock-minute-recovery-report.json",outcomes)


def fetch_batch(codes, day, request, outcomes, deadline, *, end="15:00:59"):
    params={"ts_code":",".join(codes),"freq":"1min","start_date":day+" 09:30:00","end_date":day+" "+end}
    temporary = {"transport_error","http_error"}
    for attempt in range(3):
        try:
            return request(params)
        except _Failure as error:
            outcomes[error.code]+=1
            recoverable = error.code in temporary
            retry = max(2,error.retry_seconds)+1
            if error.code not in temporary | {"rate_limited","shared_spacing","relay_busy","local_rate_limit","budget_exhausted"} or retry>75 or time.monotonic()+retry+25>=deadline:
                return None
            if attempt<2:
                time.sleep(retry)
    return False if recoverable else None


def archive_pause(now):
    # A bulk worker otherwise reacquires the shared lock every three seconds.
    # Leave the existing :x9:22 feature window clear, outside of its lock.
    seconds = now.second + now.microsecond / 1e6
    wait = 24 - seconds if now.minute % 10 == 9 and 13 <= seconds < 24 else 0
    return max(release_window_delay(now), wait)


def main():
    parser=ArgumentParser()
    parser.add_argument("mode",choices=("latest","session","midday"))
    mode = parser.parse_args().mode
    now = shanghai_now()
    published_early = mode=="midday" and now.hour>=15
    morning_only = mode=="midday" and not published_early
    if mode=="midday":
        from stock_opportunities import dispatch
        if dispatch(STATE, now):
            return
        date=now.date()   # Same-day bars confirmed independently by dispatch.
    else:
        date=session(now, mode)
    if date is None:
        return
    private=STATE/"asset-research"
    with (private/"stock-minute-recovery.lock").open("a") as lock:
        try:
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        token = primary_token()
        if not token:
            raise SystemExit("Primary data credential unavailable")
        FIELDS["stk_mins"]="ts_code,trade_time,close"
        def request(params):
            pause=archive_pause(shanghai_now())
            if pause:
                time.sleep(pause)
            with relay_guard():
                client=_Client(token,{"max_requests":1,"timeout_seconds":14,"budget_seconds":24},shanghai_now())
                return client.request_primary("stk_mins",params,bulk=True)
        recover(STATE,date.isoformat(),request,morning_only=morning_only,published_early=published_early,
                ledger=GapLedger(state=STATE))


if __name__=="__main__":
    main()
