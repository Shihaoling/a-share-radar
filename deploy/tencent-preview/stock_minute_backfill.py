"""Fill older intraday price books in spare night slots after all regular work.

Only the existing primary minute source is used. Same-day recovery owns its
entire live and repair horizon. A partial batch is never a public book.
"""
from collections import Counter
from contextlib import closing
from datetime import date,timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import time
import zlib

from pipeline.calendar import shanghai_now
from pipeline.stock_api import _Failure
from history_cadence import archive_interval,release_window_delay,history_turn
from relay_quotes import publish
from stock_minute_recovery import BATCH_SIZE,checked_minutes
import stock_minute_books as books

API="stk_mins"
FIELDS="ts_code,trade_time,close"
DB="catchup.sqlite3"
STATUS="catchup.json"
MAX_REQUESTS=6
SCHEMA="""
CREATE TABLE IF NOT EXISTS sessions(
    day TEXT PRIMARY KEY,signature TEXT,eligible INTEGER,after INTEGER,reason TEXT
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS jobs(
    day TEXT,code TEXT,settled REAL,prior REAL,attempt INTEGER,retry INTEGER,
    checksum TEXT,body BLOB,
    PRIMARY KEY(day,code)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS incomplete_minute_jobs ON jobs(day,retry,code) WHERE body IS NULL;
CREATE TABLE IF NOT EXISTS pauses(
    name TEXT PRIMARY KEY,until INTEGER,reason TEXT
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS starts(at REAL PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS close_issues(
    day TEXT,code TEXT,at INTEGER,previous REAL,reported REAL,
    PRIMARY KEY(day,code)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS close_rechecks(
    day TEXT,code TEXT,at INTEGER,PRIMARY KEY(day,code)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS verified_batches(
    at INTEGER PRIMARY KEY,added INTEGER NOT NULL
) WITHOUT ROWID;
"""


def slot(now):
    """Never compete with an open market, a fixed release or a closing repair."""
    if not (now.hour>=22 or now.hour<7) or not 2<=now.second<40:
        return False
    if release_window_delay(now) or archive_interval(now)!=3:
        return False
    if now.minute%10==9 and 6<=now.second<25:
        return False
    # Scheduled flow repair starts at :12. It owns the whole turn when active.
    cadence=10 if now.hour<7 else 3
    if now.minute%cadence==1 and now.second<21:
        return False
    return True


def after_reserved(now):
    """End of a fixed background reservation in this minute, never a permit."""
    if not (now.hour>=22 or now.hour<7) or not 2<=now.second<25:
        return
    end=0
    if now.minute%10==9 and 6<=now.second<25:
        end=25
    if now.minute%(10 if now.hour<7 else 3)==1 and now.second<21:
        end=max(end,21)
    if end:
        when=now.replace(second=end,microsecond=0)
        # Reservation windows can overlap (e.g. 23:19:05).
        if not slot(when) and when.minute%10==9:
            when=when.replace(second=25)
        if slot(when):
            return when


def candidates(state,now):
    horizon=books.horizon(now)
    sealed=books.books(state,now)
    if (not horizon or not sealed or horizon[0] not in sealed
            or sealed[horizon[0]].get("eligible")!=sealed[horizon[0]]["stocks"]):
        return []
    cutoff=(date.fromisoformat(horizon[0])-timedelta(days=7)).isoformat()
    return [d for d in horizon if d<cutoff and (
        d not in sealed or sealed[d]["stocks"]<sealed[d].get("eligible",0))]


def reference(src,day):
    """Rosters and prices must belong to the same independently complete daily source."""
    with closing(books.read_only(src)) as db:
        db.execute("BEGIN")
        found=db.execute("""SELECT rows FROM coverage WHERE day=? AND kind='stock'
                            AND complete=1 AND source='equity_cache'""",(day,)).fetchone()
        if not found or type(found[0]) is not int or not 0<found[0]<=100000:
            raise ValueError("missing_reference")
        prices={}
        fingerprint=hashlib.sha256((day+"/equity_cache/"+str(found[0])).encode())
        for c,close,pre in db.execute("""SELECT code,close,pre_close FROM bars
                WHERE kind='stock' AND day=? AND source='equity_cache' ORDER BY code""",(day,)):
            if not isinstance(c,str) or not books.CODE.fullmatch(c) or c in prices or not books.positive(close):
                raise ValueError("invalid_reference")
            pre=pre if books.positive(pre) else None
            prices[c]=(close,pre)
            fingerprint.update(repr((c,close,pre)).encode("ascii"))
        if len(prices)!=found[0]:
            raise ValueError("inconsistent_size")
        return fingerprint.hexdigest(),prices


def drop(db,day):
    db.execute("DELETE FROM close_rechecks WHERE day=?",(day,))
    db.execute("DELETE FROM close_issues WHERE day=?",(day,))
    db.execute("DELETE FROM jobs WHERE day=?",(day,))
    db.execute("DELETE FROM sessions WHERE day=?",(day,))


def seed(db,src,folder,day,stamp):
    """Resume only prices which still agree with the independent daily snapshot."""
    try:
        signature,roster=reference(src,day)
    except ValueError as exc:
        with db:
            db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?)",
                       (day,"",0,stamp+21600,str(exc)))
        return False
    old=books.receipt(folder/(day+".sqlite3"),day)
    if old and old["stocks"]>=len(roster):
        return False
    with db:
        # Keep verified observations whose independent close and prior still match.
        saved=[]
        for code,blob,checksum in db.execute("SELECT code,body,checksum FROM jobs WHERE day=? AND body IS NOT NULL",(day,)):
            try:
                obj=books.decode(code,day,blob,checksum)
            except (ValueError,TypeError,zlib.error):
                continue
            if roster.get(code)==(obj["close"],obj["previous_close"]):
                saved.append((blob,checksum,day,code))
        drop(db,day)
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)",(day,signature,len(roster),0,"reading"))
        db.executemany("INSERT INTO jobs VALUES(?,?,?,?,0,0,NULL,NULL)",
                       ((day,code,close,prior) for code,(close,prior) in roster.items()))
        db.executemany("UPDATE jobs SET body=?,checksum=? WHERE day=? AND code=?",saved)
        if old:
            with closing(books.read_only(folder/(day+".sqlite3"),sealed=True)) as prior_db:
                for code,blob,checksum in prior_db.execute("SELECT code,body,checksum FROM instrument"):
                    try:
                        obj=books.decode(code,day,blob,checksum)
                    except (ValueError,TypeError,zlib.error):
                        continue
                    if roster.get(code)==(obj["close"],obj["previous_close"]):
                        db.execute("UPDATE jobs SET body=?,checksum=? WHERE day=? AND code=?",
                                   (blob,checksum,day,code))
    return True


def plan(db,src,folder,days,stamp):
    # Once two exchanges are fully reconciled, a separately retained closing
    # review need not occupy one of the three fresh extraction slots.
    active=db.execute("SELECT count(*) FROM sessions WHERE eligible>0 AND reason!='paired'").fetchone()[0]
    existing=dict((d,(until,n)) for d,until,n in db.execute("SELECT day,after,eligible FROM sessions"))
    for day in days:
        until,n=existing.get(day,(0,0))
        if stamp<until:
            continue
        if not n:
            if active>=3:
                continue
            if not seed(db,src,folder,day,stamp):
                return
        codes=db.execute("""SELECT code,settled,prior,attempt FROM jobs
            WHERE day=? AND body IS NULL AND retry<=? ORDER BY retry,code LIMIT ?""",
            (day,stamp,BATCH_SIZE)).fetchall()
        if codes:
            return day,codes
        if not db.execute("SELECT 1 FROM jobs WHERE day=? AND body IS NULL LIMIT 1",(day,)).fetchone():
            return day,[]



def close_observations(src,day,batch):
    """Read only the three exact, dated observations kept by the on-day collector."""
    codes=[code for code,*_ in batch if code.endswith(".BJ")]
    if not codes or not src.is_file():
        return {}
    try:
        with closing(books.read_only(src)) as series:
            series.execute("BEGIN")
            return {code:[list(r) for r in series.execute(
                """SELECT code,minute,stamp,price FROM chart_points WHERE kind='stock'
                   AND code=? AND day=? AND minute BETWEEN ? AND ? ORDER BY minute""",
                (code,day,day+"T14:58",day+"T15:00"))] for code in codes}
    except sqlite3.Error:
        return {}


def accept(db,day,batch,rows,stamp,*,completed=None,observations=None):
    codes={r[0] for r in batch}
    if not isinstance(rows,list) or len(rows)>len(codes)*245:
        raise ValueError("invalid_packet_size")
    bars=checked_minutes(rows,codes,day)
    totals=Counter()
    with db:
        for code,settled,prior,attempt in batch:
            prices=[bars.get((code,hm)) for hm in books.EXPECTED]
            opening=bars.get((code,"09:30"))
            ticks=(observations or {}).get(code)
            reported=prices[-1]
            if not all(map(books.positive,prices)):
                reason="incomplete"
            elif abs(reported-settled)>=.0001 and not books.close_witness(code,day,prices,settled,ticks,reported):
                reason="close_mismatch"
                db.execute("""INSERT OR REPLACE INTO close_rechecks
                    SELECT day,code,? FROM close_issues WHERE day=? AND code=?
                    AND previous=? AND reported=? AND at<=?""",
                    (stamp,day,code,prices[-2],reported,stamp-2100))
                db.execute("""INSERT OR REPLACE INTO close_issues SELECT day,code,?,?,? FROM jobs
                    WHERE day=? AND code=? AND body IS NULL""",(stamp,prices[-2],reported,day,code))
            else:
                if not books.positive(opening):
                    opening=None
                reviewed=abs(reported-settled)>=.0001
                if reviewed:
                    prices[-1]=ticks[-1][3]
                payload=[prior,opening,settled,*prices]
                if reviewed:
                    payload=dict(values=payload,ticks=ticks,source=books.OBSERVED,reported=reported)
                blob=zlib.compress(json.dumps(payload,separators=(",",":"),allow_nan=False).encode(),2)
                changed=db.execute("""UPDATE jobs SET attempt=attempt+1,retry=0,body=?,checksum=?
                                      WHERE day=? AND code=? AND body IS NULL""",
                                   (blob,books.digest(code,day,blob),day,code))
                totals["verified"]+=changed.rowcount
                if changed.rowcount:
                    if reviewed:
                        totals["observed_close"]+=1
                    if attempt:
                        db.execute("DELETE FROM close_issues WHERE day=? AND code=?",(day,code))
                        db.execute("DELETE FROM close_rechecks WHERE day=? AND code=?",(day,code))
                continue
            if reason=="incomplete" and attempt:
                db.execute("DELETE FROM close_rechecks WHERE day=? AND code=?",(day,code))
            totals[reason]+=1
            delay=(2100,21600,86400,259200)[min(attempt,3)]
            db.execute("UPDATE jobs SET attempt=attempt+1,retry=? WHERE day=? AND code=? AND body IS NULL",
                       (stamp+delay,day,code))
        # Commit the receipt with the verified bodies. No starts, scans or failed retries.
        if totals["verified"]:
            at=int(completed().timestamp()) if completed else int(stamp)
            db.execute("""INSERT INTO verified_batches VALUES(?,?)
                         ON CONFLICT(at) DO UPDATE SET added=added+excluded.added""",
                       (at,totals["verified"]))
            db.execute("DELETE FROM verified_batches WHERE at<?",(at-7200,))
    return totals


def counts(db,day):
    n,done=db.execute("SELECT count(*),count(body) FROM jobs WHERE day=?",(day,)).fetchone()
    return n,done


def review_delay(db,day,batch,stamp):
    """One independent, previously cooled group per minute at most.

    A confirmed repeat of a carried BJ close should not renew a 35-minute
    wait on *other* stocks whose own first wait has elapsed. Only recognise
    a second, identical packet with complete evidence for every open name.
    A new discrepancy or any change keeps the full date-wide pause.
    """
    normal=2100
    if not batch or any(attempt!=1 or not code.endswith(".BJ") for code,_,_,attempt in batch):
        return normal
    group={c for c,*_ in batch}
    repeat=set()
    due=[]
    pending=db.execute("""SELECT j.code,j.attempt,j.retry,p.at,p.previous,p.reported,r.at
        FROM jobs j LEFT JOIN close_issues p ON p.day=j.day AND p.code=j.code
        LEFT JOIN close_rechecks r ON r.day=j.day AND r.code=j.code AND r.at=p.at
        WHERE j.day=? AND j.body IS NULL""",(day,))
    for code,n,retry,at,previous,reported,recheck in pending:
        if (not code.endswith(".BJ") or type(at) is not int or at<=0 or type(retry) is not int
                or not books.positive(previous) or previous!=reported or n not in (1,2)):
            return normal
        if n==1:
            if recheck or retry<at+normal:
                return normal
            due.append(retry)
        elif not recheck or retry<at+21600:
            return normal
        elif code in group and at==stamp:
            repeat.add(code)
    if not due or repeat!=group:
        return normal
    return min(normal,max(60,min(due)-stamp))


def ready_venues(db,day):
    """Allow only two ENTIRE venues, never a subset of a venue or a pending quote.

    At least two complete reads must disagree with the close for every
    remaining BJ code. Leave all BJ results private, including good ones,
    until the final, three-exchange pass succeeds.
    """
    missing=db.execute("""SELECT j.code,j.attempt,r.at FROM jobs j
        LEFT JOIN close_issues p ON p.day=j.day AND p.code=j.code
        LEFT JOIN close_rechecks r ON r.day=j.day AND r.code=j.code AND r.at=p.at
        WHERE j.day=? AND j.body IS NULL""",(day,)).fetchall()
    return bool(missing) and all(c.endswith(".BJ") and n>=2 and at for c,n,at in missing)


def seal(db,folder,src,day,now,*,venues=False):
    """Final pass compares every code, source digest and 15:00 close before public admission."""
    receipt=db.execute("SELECT signature,eligible FROM sessions WHERE day=?",(day,)).fetchone()
    n,done=counts(db,day)
    if (not receipt or not n or n!=receipt[1] or day not in books.horizon(now)
            or (not venues and n!=done)
            or (venues and (done*10<n*9 or not ready_venues(db,day)))):
        raise ValueError("missing_jobs")
    signature,roster=reference(src,day)
    if (signature,len(roster))!=receipt:
        raise ValueError("changed_roster")
    path=folder/(day+".sqlite3")
    old=books.receipt(path,day)
    if old and (old["stocks"]>=len(roster) or venues):
        raise ValueError("existing_full_book")
    if venues:
        roster={code:value for code,value in roster.items() if code.endswith((".SH",".SZ"))}
        if {code[-2:] for code in roster}!={"SH","SZ"} or len(roster)*10<n*9:
            raise ValueError("missing_jobs")
    meta=dict(schema=books.SCHEMA,day=day,source=books.MARKER,stocks=len(roster),minutes=240*len(roster),
              eligible=n,signature=signature,checked_at=now.isoformat(timespec="seconds"))
    if venues:
        meta["venues"]=["SH","SZ"]
    with TemporaryDirectory(prefix=".verify-",dir=folder) as td:
        out=Path(td)/path.name
        with closing(sqlite3.connect(out)) as writer:
            writer.executescript(books.FORMAT)
            with writer:
                for code,blob,checksum in db.execute("SELECT code,body,checksum FROM jobs WHERE day=? ORDER BY code",(day,)):
                    if venues and code.endswith(".BJ"):
                        continue
                    row=books.decode(code,day,blob,checksum)
                    if roster.pop(code,None)!=(row["close"],row["previous_close"]):
                        raise ValueError("settlement_disagrees")
                    writer.execute("INSERT INTO instrument VALUES(?,?,?)",(code,blob,checksum))
                if roster:
                    raise ValueError("unseen_symbols")
                writer.execute("INSERT INTO receipt VALUES (?)",(json.dumps(meta),))
            if writer.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
                raise ValueError("invalid_book")
        out.chmod(0o600)
        if books.receipt(out,day)!=meta:
            raise ValueError("missing_book_receipt")
        os.replace(out,path)
    books.reconcile(folder,now)
    with db:
        if venues:
            db.execute("UPDATE sessions SET reason='paired' WHERE day=?",(day,))
        else:
            drop(db,day)
    print("verified SH SZ only" if venues else "completed minute archive",day,meta["stocks"],flush=True)
    return meta

def defer(db,now,reason,delay):
    with db:
        db.execute("INSERT OR REPLACE INTO pauses VALUES('archive',?,?)",
                   (int(now.timestamp())+delay,reason))
    print("minute archive deferred",reason,delay,flush=True)


def report(db,folder,now):
    items=[]
    for day,eligible,reason in db.execute("SELECT day,eligible,reason FROM sessions ORDER BY day DESC"):
        if not eligible or reason=="paired":
            continue
        n,done=counts(db,day)
        if n==eligible:
            item=dict(day=day,verified=done,eligible=n,reason=reason)
            # A day marked reading may have only pending Beijing close checks.
            # Count unresolved jobs, never an inferred missing-price total.
            if done<n:
                held=db.execute("""SELECT count(*) FROM close_issues i
                    JOIN jobs j ON i.day=j.day AND i.code=j.code
                    WHERE i.day=? AND i.code LIKE '%.BJ' AND j.body IS NULL""",(day,)).fetchone()[0]
                if 0<held<=n-done:
                    item["unmatched_closes"]=held
            items.append(item)
    changes=db.execute("SELECT at,added FROM verified_batches ORDER BY at DESC LIMIT 800").fetchall()
    publish(folder/STATUS,dict(version=1,checked_at=now.isoformat(timespec="seconds"),
                               in_progress=items,batches=changes[::-1]))


def sweep(state,now,db,folder,request,gate,*,clock=shanghai_now,pause=time.sleep,budget=34,announce=None):
    """No retries inside a turn. Only ordinary shared admission can authorize a start."""
    deadline=time.monotonic()+min(budget,34)
    if db.execute("SELECT 1 FROM pauses WHERE until>?",(now.timestamp(),)).fetchone():
        return
    days=candidates(state,now)
    if not days:
        return
    with db:
        for d, in list(db.execute("SELECT day FROM sessions")):
            if d not in days:
                drop(db,d)
        db.execute("DELETE FROM starts WHERE at<=?",(now.timestamp()-60,))
    src=folder.parent/"research.sqlite3"
    for attempt in range(MAX_REQUESTS):
        if time.monotonic()>deadline-2:
            break
        entry=plan(db,src,folder,days,int(now.timestamp()))
        if not entry:
            break
        day,batch=entry
        if batch:
            while True:
                stamp=clock()
                if (stamp.replace(second=0,microsecond=0)!=now.replace(second=0,microsecond=0)
                        or not slot(stamp) or time.monotonic()>deadline-2):
                    return
                # A full preceding minute may roll out a few seconds after
                # this timer fires. Sleep outside any transaction or relay lock.
                # Re-read every guard after waking, including the rolling window.
                recent=db.execute("SELECT at FROM starts WHERE at>? ORDER BY at DESC LIMIT 1 OFFSET ?",
                                  (stamp.timestamp()-60,MAX_REQUESTS-1)).fetchone()
                wait=recent[0]+60.25-stamp.timestamp() if recent else 0
                cool,gap=gate(stamp)
                if cool or not math.isfinite(gap) or gap>6.5:
                    return
                delay=max(wait,gap+.21 if gap>0 else 0)
                if delay and (time.monotonic()+delay>deadline-2 or not slot(stamp+timedelta(seconds=delay))):
                    return
                # Leave long waits available to other background readers.
                if delay>7:
                    delay-=6
                elif announce:
                    announce(stamp)
                if not delay:
                    break
                pause(delay)
                if clock()<=stamp:
                    return
            args=dict(ts_code=",".join(code for code,*_ in batch),freq="1min",
                      start_date=day+" 09:30:00",end_date=day+" 15:00:59")
            # Account conservatively even if another process wins the next reservation.
            with db:
                db.execute("INSERT OR IGNORE INTO starts VALUES(?)",(stamp.timestamp(),))
            try:
                rows=request(stamp,args)
            except _Failure as exc:
                if not exc.deferred:
                    base=240 if exc.code in ("transport_error","http_error","timeout") else 21600
                    defer(db,clock(),exc.code,max(base,int(exc.retry_seconds or 0)))
                return
            try:
                result=accept(db,day,batch,rows,int(stamp.timestamp()),completed=clock,
                              observations=close_observations(src,day,batch))
            except ValueError:
                defer(db,clock(),"malformed_batch",3600)
                return
            del rows
            n,done=counts(db,day)
            print("minute archive",day,done,n,dict(result),flush=True)
            if (done<n and done*10>=n*9
                    and any(c.endswith(".BJ") and tried>0 for c,_,_,tried in batch)
                    and ready_venues(db,day)
                    and db.execute("SELECT reason FROM sessions WHERE day=?",(day,)).fetchone()!=("paired",)):
                if not books.receipt(folder/(day+".sqlite3"),day):
                    try:
                        seal(db,folder,src,day,clock(),venues=True)
                    except (ValueError,TypeError,KeyError,zlib.error):
                        # The all-venue verifier remains authoritative.
                        print("venue verification deferred",day,flush=True)
            if not result["verified"] and len(batch)>=5:
                if (done*10>=n*9 and result["close_mismatch"]==len(batch)
                        and all(code.endswith(".BJ") for code,*_ in batch)):
                    # An intact packet with an isolated exchange discrepancy
                    # should not suspend checks for every other trading date.
                    cooldown=review_delay(db,day,batch,int(stamp.timestamp()))
                    with db:
                        db.execute("""UPDATE sessions SET after=?,
                            reason=CASE WHEN reason='paired' THEN reason ELSE 'close_review' END WHERE day=?""",
                                   (int(clock().timestamp())+cooldown,day))
                    print("minute archive closing review",day,len(batch),"delay",cooldown,flush=True)
                    return
                defer(db,clock(),"empty_or_inconsistent",2100)
                return
            if done<n:
                continue
        try:
            seal(db,folder,src,day,clock())
        except (ValueError,TypeError,KeyError,zlib.error) as exc:
            # Keep an existing public book untouched. A changed reference or a
            # damaged local cache must be re-read from the independent source.
            reason=str(exc) if str(exc) in ("changed_roster","missing_reference",
                "settlement_disagrees","missing_jobs","existing_full_book") else "invalid_cache"
            with db:
                db.execute("UPDATE sessions SET after=?,eligible=0,reason=? WHERE day=?",
                           (int(clock().timestamp())+21600,reason,day))
            print("minute archive seal deferred",day,reason,flush=True)
        return


def run(state,now,request,gate,*,clock=shanghai_now,pause=time.sleep):
    """Called under the existing low-priority history lock, never a new timer."""
    state=Path(state)
    folder=state/"asset-research"/books.FOLDER
    if not slot(now) or not folder.is_dir() or folder.is_symlink():
        return
    if not (folder.parent/"research.sqlite3").is_file() or shutil.disk_usage(folder).free<books.MIN_FREE:
        return
    if gate(now)[0] or (folder/DB).is_symlink() or not candidates(state,now):
        return
    with closing(sqlite3.connect(folder/DB,timeout=.25)) as db:
        (folder/DB).chmod(0o600)
        db.executescript(SCHEMA)
        before=db.total_changes
        try:
            with history_turn(state,publish) as announce:
                sweep(state,now,db,folder,request,gate,clock=clock,pause=pause,announce=announce)
        finally:
            if db.total_changes>before:
                report(db,folder,clock())
