"""After-close exchange-sector minutes, separate from all observed relay ticks."""
from collections import defaultdict
from contextlib import closing
import fcntl
import json
import math
import sqlite3

from pipeline.calendar import previous_trading_day
from pipeline.primary_minutes import minute_points
from pipeline.stock_api import _Failure
from sector_quotes import SCHEMA, SectorFeed

# Under the endpoint's 8,000-row ceiling even if every possible label is sent.
BATCH = 16
RETRY = (30*60, 2*3600, 4*3600)


def target(now):
    hm = (now.hour,now.minute)
    # Keep the nightly sweeps and early live work ahead of directory history.
    if (8,25) <= hm < (20,3) or now.hour in (20,21) and now.minute in (0,1,2,17,18,19,59):
        return None
    day = previous_trading_day(now.date(), include_today=hm >= (20,3))
    return day.isoformat() if day else None


def confirmed(rows, code, day, slots, now, observed):
    """Require a full, correctly labelled report with price agreement on this session."""
    allowed = slots.expected | slots.bar_ends
    points = {p["timestamp"][:16]:(p["timestamp"],p["price"])
              for p in minute_points(rows,code,day,now,"1min")
              if p["timestamp"][16:]==":00+08:00" and p["timestamp"][:16] in allowed}
    if not slots.bar_ends <= points.keys() or len(slots.bar_ends)!=240:
        return {}
    common = points.keys() & observed.keys()
    if len(common)<120:
        return {}
    # The slot in a real-time feed is sampled at any second in this minute.
    # End-of-bar prices need not be equal. Reject wrong scale or different curves.
    if sum(abs(points[k][1]/observed[k]-1)<=.005 for k in common) < .90*len(common):
        return {}
    close = day+"T15:00"
    if close in observed and abs(points[close][1]/observed[close]-1)>.0025:
        return {}
    return points


def observed_ticks(db, code, day):
    return {k:v for k,v in db.execute("""SELECT minute,price FROM samples WHERE id=?
            AND minute BETWEEN ? AND ?""",(code,day+"T09:30",day+"T15:00"))
            if type(v) in (int,float) and 0<v and math.isfinite(v)}


def choose(db, day, codes, slots, now):
    checked = {c:(stamp,n,outcome) for c,stamp,n,outcome in db.execute(
        "SELECT id,checked,attempts,outcome FROM sector_checks WHERE day=?",(day,))}
    pending = []
    for code, last in db.execute("SELECT id,source_stamp FROM latest"):
        if code not in codes or last[:10]!=day:
            continue
        stamp,n,status = checked.get(code,(0,0,""))
        if status in ("complete","bar_ends"):
            continue
        if status=="transport_error":
            if now.timestamp()<stamp+min(3600,180*2**min(5,max(0,n-1))):
                continue
        elif n>len(RETRY) or n and now.timestamp()<stamp+RETRY[n-1]:
            continue
        # Earliest pass repairs unfinished closes first, then code order.
        pending.append((n,last[11:16]>="15:00",code))
    selected = []
    width = BATCH
    for n,_,code in sorted(pending):
        if checked.get(code,(0,0,""))[2]=="transport_error":
            # Isolate slow codes instead of letting one slow batch block the directory.
            if selected and width==BATCH:
                break
            width=max(1,BATCH >> min(4,n))
            if len(selected)>=width:
                break
        elif width!=BATCH:
            break
        known = observed_ticks(db,code,day)
        if len(known)>=120 and ((slots.bar_ends | slots.expected)-known.keys()):
            selected.append(code)
            if len(selected)>=width:
                break
    return selected


def record(db, codes, day, slots, rows, received):
    by_code = defaultdict(list)
    for row in rows:
        if isinstance(row,dict) and isinstance(row.get("ts_code"),str) and row["ts_code"] in codes:
            by_code[row["ts_code"]].append(row)
    added = ok = 0
    with db:
        for code in codes:
            observed = observed_ticks(db,code,day)
            ticks = confirmed(by_code[code],code,day,slots,received,observed)
            missing = (slots.expected | slots.bar_ends)-observed.keys()
            if ticks:
                for k in sorted(missing & ticks.keys()):
                    stamp,value = ticks[k]
                    added += db.execute("INSERT OR IGNORE INTO sector_recovery VALUES(?,?,?,?,?)",
                        (code,k,stamp,value,received.isoformat())).rowcount
                missing -= ticks.keys()
                outcome = "bar_ends" if missing else "complete"
                ok += 1
            else:
                outcome = "invalid" if by_code[code] else "empty"
            db.execute("""INSERT INTO sector_checks VALUES(?,?,?,1,?,?,?) ON CONFLICT(day,id)
                DO UPDATE SET checked=excluded.checked,attempts=attempts+1,outcome=excluded.outcome,
                received=excluded.received,missing=excluded.missing""",
                (day,code,received.timestamp(),outcome,len(by_code[code]),len(missing)))
    return {"session":day, "requested":len(codes), "verified":ok, "added":added}


def step(state, codes, publish, window, clock, request):
    """One batch per free index worker invocation. No writer lock during network IO."""
    now = clock()
    day = target(now)
    if not day or not codes:
        return None
    feed = SectorFeed(state/"relay", state/"quote-output", codes, publish)
    if not feed.database.is_file():
        return None
    slots = window(day,now)
    if len(slots.expected)!=240:
        return None
    with closing(sqlite3.connect(feed.database,timeout=1)) as db, feed.lock.open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        db.executescript(SCHEMA)
        publication = db.execute("SELECT day FROM publication").fetchone()
        if not publication or publication[0] not in (day,now.date().isoformat()):
            return None
        # Also retry atomic publication after an interrupted write.
        feed._project(db,now,publication[0],False)
        selected = choose(db,day,codes,slots,now)
        fcntl.flock(lock,fcntl.LOCK_UN)
        if not selected:
            return None
        try:
            rows = request({"ts_code":",".join(selected), "freq":"1min",
                            "start_date":day+" 09:30:00", "end_date":day+" 15:00:00",
                            "limit":len(selected)*242})
        except _Failure as exc:
            # Deferrals and permissions never consume attempts. The shared gate
            # still handles provider restrictions before a new request can start.
            if exc.code=="transport_error" and not exc.deferred:
                stamp=clock().timestamp()
                with db:
                    db.executemany("""INSERT INTO sector_checks VALUES(?,?,?,1,'transport_error',0,-1)
                        ON CONFLICT(day,id) DO UPDATE SET checked=excluded.checked,attempts=attempts+1,
                        outcome=excluded.outcome,received=0,missing=-1
                        WHERE outcome NOT IN ('complete','bar_ends')""",((day,c,stamp) for c in selected))
            raise
        if not isinstance(rows,list):
            return None
        received = clock()
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        if db.execute("SELECT day FROM publication").fetchone()!=publication:
            return None
        result = record(db,selected,day,slots,rows,received)
        feed._project(db,received,publication[0],False)
        print(json.dumps({"sector_minutes":result}),flush=True)
        return result
