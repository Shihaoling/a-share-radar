"""Keep subscription limits separate from token receipts and execution failures.

The private sampler holds a systemd credential. Workers and the admin dashboard
consume only its validated percentages and timestamps. No content or key travels
through the usage cache. Never spend a completion to test availability.
"""
from contextlib import closing
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import local
import time
import urllib.error
import urllib.request

from .usage_meter import db_path

ENDPOINT = "https://www.minimax.cn/v1/token_plan/remains"
FRESH_SECONDS = 150
LATE_INTERVAL = 45  # Sampler is scheduled at :04 and :34. This is not a spending limit.
IN_FLIGHT_SECONDS = 260  # Covers the worker's 240 s response timeout.
WINDOW = 5 * 3600
BURST_SECONDS = 600
# Stop lower-priority jobs first on a rapid drop in the account-wide reading.
# An observed percentage-point change is never assigned to any one request.
BURST_LIMIT = {"archive":6,"batch":9,"stream":12,"briefs":6,"digest":16}
# Close the expensive one-at-a-time queue first. In the intermediate band
# only a group of 3-4 short live items may spend one slot every 15 minutes.
GROUP_GAP=900
# Reserve floors are denominated in account percentage points. The second
# number scales with the time still left in the actual provider interval.
RESERVES = {"chat":(0,0),"digest":(15,23),"briefs":(16,36),"stream":(16,57),"batch":(18,68),"archive":(24,70)}
CACHE = "model-plan.json"
POLL = "model-plan-poll.json"
DIGEST_WAIT = "current-digest.pending"
DIGEST_READY = "current-digest.trigger"
POLL_ERRORS = ("network","provider","response","window","auth","storage")
LANES = {"reports":"research_report_summary", "announcements":"announcement_analysis"}
BULK = frozenset(LANES.values())
# Conditional, paced slots for queues that have actually reported work.
# Both still stand behind interactive users, material news and current digests.
PACED_FLOOR = (20,32)
PACED_GAP = 1200
PACED_PEER_GAP = 540
PACED_BURST = 6
_batch_claim=local()
_log=logging.getLogger(__name__)
ARCHIVE = frozenset({"training_single","training_labels","archive_news_digest","archive_news_analysis","archive_news_batch"})
DAILY = frozenset({"news_digest","announcement_digest","market_reading","market_weekend_brief","economic_release","trend_brief"})
DEFERRED = "model_budget_deferred"


class FixedOrigin(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def number(value):
    return type(value) is float and math.isfinite(value) or type(value) is int and abs(value)<10**16


def valid_span(start, end, weekly=False):
    """Accept the provider's regular window or its 20:00–00:00 China slot.

    Use identical validation for the API and the cache. An arbitrary short
    interval must not authorize a new round of background generation.
    """
    duration = end - start
    if abs(duration - (7*86400 if weekly else WINDOW)) <= 5:
        return True
    if weekly or abs(duration - 4*3600) > 5:
        return False
    local_end = (end + 8*3600) % 86400
    return min(local_end,86400-local_end) <= 5


def window(row, now, weekly=False):
    prefix, clock = ("current_weekly_", "weekly_") if weekly else ("current_interval_", "")
    value = row.get(prefix + "remaining_percent")
    start, end = (row.get(clock+k) for k in ("start_time","end_time"))
    status=row.get(prefix+"status")
    if (type(status) is not int or not (status==1 or status==2 and value==0) or
            not number(value) or not 0<=value<=100 or
            not number(start) or not number(end) or not start<=now*1000<end or
            not valid_span(start/1000, end/1000, weekly)):
        return None
    return dict(start=start/1000,end=end/1000,remaining=value,used=round(100-value,3))


def decode(packet, now):
    if not isinstance(packet,dict) or not isinstance(packet.get("base_resp"),dict):
        raise ValueError("response")
    if type(packet["base_resp"].get("status_code")) is not int or packet["base_resp"]["status_code"]!=0:
        raise ValueError("provider")
    # This key reports shared text allowance under general. Ignore video,
    # unknown products, and the two zero count fields on percentage plans.
    products=packet.get("model_remains")
    if not isinstance(products,list):
        raise ValueError("response")
    rows = [r for r in products if isinstance(r,dict) and r.get("model_name")=="general"]
    if len(rows)!=1:
        raise ValueError("response")
    if not (active := window(rows[0],now)):
        raise ValueError("window")
    weekly=window(rows[0],now,True)
    if not weekly and rows[0].get("current_weekly_status") in (1,2):
        raise ValueError("window")
    return dict(checked_at=now,interval=active,weekly=weekly)


def fetch(key):
    req=urllib.request.Request(ENDPOINT,headers={"Content-Type":"application/json","Authorization":"Bearer "+key})
    with urllib.request.build_opener(FixedOrigin).open(req,timeout=8) as response:
        if response.status!=200:
            raise ValueError("unavailable")
        raw=response.read(65537)
        if len(raw)>65536:
            raise ValueError("oversize")
    return decode(json.loads(raw),time.time())


def recent_samples(raw, interval, checked):
    """Only the current allowance window, after any mid-window top-up."""
    trend=[]
    previous=None
    rows=raw.get("trail")
    for row in (rows[-32:] if isinstance(rows,list) else []):
        if not isinstance(row,list) or len(row)!=2:
            continue
        stamp,remaining=row
        if (not number(stamp) or not number(remaining) or not 0<=remaining<=100 or
                not max(interval["start"],checked-BURST_SECONDS)<=stamp<checked):
            continue
        if previous and (stamp<=previous[0] or stamp-previous[0]>FRESH_SECONDS or remaining>previous[1]):
            trend.clear()
        trend.append([stamp,remaining])
        previous=stamp,remaining
    if previous and (checked-previous[0]>FRESH_SECONDS or interval["remaining"]>previous[1]):
        trend.clear()
    trend.append([checked,interval["remaining"]])
    return trend


def history_samples(raw,interval,checked):
    """Keep actual readings from exactly one provider window, including top-ups."""
    history=[]
    samples=raw.get("history")
    if not isinstance(samples,list):
        samples=raw.get("trail")
    for pair in samples[-719:] if isinstance(samples,list) else ():
        if not isinstance(pair,list) or len(pair)!=2:
            continue
        at,left=pair
        if (number(at) and number(left) and interval["start"]<=at<checked and 0<=left<=100
                and (not history or at>history[-1][0])):
            history.append([at,left])
    history.append([checked,interval["remaining"]])
    return history


def sample_summary(plan, through):
    """Summarize only observed percentages. A recharge can happen mid-window."""
    points = plan["history"]
    first, last = points[0], points[-1]
    start, end = (plan["interval"][key] for key in ("start","end"))
    timestamps = [start, *(p[0] for p in points), min(end,max(last[0],through))]
    gaps = [b-a for a,b in zip(timestamps,timestamps[1:]) if b-a>FRESH_SECONDS]
    intervals=[b[0]-a[0] for a,b in zip(points,points[1:])]
    return dict(start=start,end=end,first_at=first[0],last_at=last[0],samples=len(points),
                initial=first[1],remaining=last[1],minimum=min(p[1] for p in points),
                increases=sum(b[1]>a[1] for a,b in zip(points,points[1:])),
                max_interval=round(max(intervals),2) if intervals else None,
                late_intervals=sum(seconds>LATE_INTERVAL for seconds in intervals),
                gaps=len(gaps),longest_gap=math.ceil(max(gaps,default=0)))


def closed_windows(raw, start):
    """Bounded audit data for the admin console. Never used to permit spending."""
    result=[]
    entries=raw.get("closed_windows")
    for entry in entries[-8:] if isinstance(entries,list) else ():
        if not isinstance(entry,dict):
            continue
        keys=("start","end","first_at","last_at","initial","remaining","minimum")
        counters=("samples","increases","gaps","longest_gap")
        if not all(number(entry.get(k)) for k in keys) or not all(
                type(entry.get(k)) is int and 0<=entry[k]<=WINDOW+5 for k in counters):
            continue
        row={k:entry[k] for k in (*keys,*counters)}
        # Legacy closed-window summaries have no per-interval observation.
        late=entry.get("late_intervals")
        longest=entry.get("max_interval")
        if type(late) is int and 0<=late<row["samples"] and (
                row["samples"]==1 and longest is None or number(longest) and 0<=longest<=WINDOW+5):
            row.update(late_intervals=late,max_interval=longest)
        if (start-2*86400<=row["start"]<=row["first_at"]<=row["last_at"]<row["end"]<=start
                and valid_span(row["start"],row["end"])
                and 0<=row["minimum"]<=min(row["initial"],row["remaining"])<=max(row["initial"],row["remaining"])<=100
                and 0<=row["increases"]<row["samples"]<=720 and row["gaps"]<=row["samples"]+1
                and (not result or row["start"]>=result[-1]["end"])):
            result.append(row)
    return result


def read_plan(folder, now):
    """Return a strictly projected sample. Expired windows cannot stop a new one."""
    try:
        raw=json.loads((Path(folder)/CACHE).read_bytes())
        checked=raw["checked_at"]
        if not number(checked) or checked>now+2:
            return None
        def project(data,weekly=False):
            start,end,left=(data[k] for k in ("start","end","remaining"))
            if (not all(number(x) for x in (start,end,left)) or not 0<=left<=100 or
                    not start<=checked<end or not valid_span(start,end,weekly)):
                raise ValueError
            return dict(start=start,end=end,remaining=left,used=round(100-left,3))
        item=project(raw["interval"])
        week=project(raw["weekly"],weekly=True) if raw.get("weekly") is not None else None
        fresh = (now-checked<=FRESH_SECONDS and item["start"]<=now<item["end"] and
                 (not week or week["start"]<=now<week["end"]))
        trail=recent_samples(raw,item,checked)
        return dict(checked_at=checked,interval=item,weekly=week if week and week["end"]>now else None,fresh=fresh,
                    closed_windows=closed_windows(raw,item["start"]),
                    history=history_samples(raw,item,checked),trail=trail,recent=dict(seconds=int(checked-trail[0][0]),drop=round(trail[0][1]-item["remaining"],3)))
    except (OSError,ValueError,KeyError,TypeError,OverflowError,RecursionError):
        return None


def save(folder, snapshot):
    dest=Path(folder)/CACHE
    prior=read_plan(folder,max(time.time(),snapshot["checked_at"]))
    # Roll the receipt and its small history in one atomic write. Never let a
    # delayed response replace a newer sample or a more recent window.
    if prior and (snapshot["checked_at"]<prior["checked_at"] or
                  snapshot["interval"]["start"]<prior["interval"]["start"]):
        return
    if prior:
        windows=list(prior["closed_windows"])
        if prior["interval"]["end"]<=snapshot["interval"]["start"]:
            windows.append(sample_summary(prior,prior["interval"]["end"]))
        snapshot={**snapshot,"closed_windows":windows[-8:]}
    if prior and prior["interval"]["start"]==snapshot["interval"]["start"]:
        history=history_samples(prior,snapshot["interval"],snapshot["checked_at"])
        trail=recent_samples(prior,snapshot["interval"],snapshot["checked_at"])
        snapshot={**snapshot,"trail":trail[:-1],"history":history[:-1]}
    atomic_json(dest,snapshot)


def atomic_json(dest, snapshot):
    payload=json.dumps(snapshot,separators=(",",":"),allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=dest.parent,prefix=".model-plan-",delete=False) as temp:
        temp.write(payload)
    try:
        os.replace(temp.name,dest)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def poll_error(folder, now):
    try:
        raw=json.loads((Path(folder)/POLL).read_bytes())
        kind,at,count=raw["reason"],raw["at"],raw["failures"]
        if (kind in POLL_ERRORS and number(at) and 0<at<=now+2
                and type(count) is int and 0<count<=1000000):
            return {"reason":kind,"at":at,"failures":count}
    except (OSError,ValueError,KeyError,TypeError,OverflowError):
        pass
    return None


def record_failure(folder, reason, now):
    # Separate from last success. Never persist an error string or a body.
    previous=poll_error(folder,now)
    count=min(1000000,previous["failures"]+1) if previous else 1
    if reason not in POLL_ERRORS:
        reason="response"
    atomic_json(Path(folder)/POLL,dict(reason=reason,at=now,failures=count))


def tier(stage):
    if stage in ARCHIVE:
        return "archive"
    if stage=="news_batch":
        return "briefs"
    if stage in BULK:
        return "batch"
    if stage in DAILY:
        return "digest"
    if stage.startswith("research_assistant") and stage!="research_assistant_summary":
        return "chat"
    return "stream"


def pressure(plan, now):
    """Bounded response to an observed account trend.

    Aim to leave one fifth of the account for interactive use at the end of
    the interval. Allow an eight point lead for a new issue or a market open.
    Report a protection mode, never a made-up monetary/token conversion.
    """
    if not plan or not plan.get("fresh"):
        return "unknown"
    interval=plan["interval"]
    left=interval["remaining"]
    week=plan.get("weekly")
    if min(left,week["remaining"] if week else 100)<=30:
        return "reserve"
    elapsed=max(0,min(1,(now-interval["start"])/(interval["end"]-interval["start"])))
    if (100-left>8+80*elapsed or plan.get("recent",{}).get("drop",0)>=9):
        return "fast"
    return "normal"


def floor_at(interval,now,pair,left):
    base,slope=pair
    end=interval["end"]
    span=end-interval["start"]
    reserve=math.ceil(base+slope*max(0,min(1,(end-now)/span)))
    ceiling=math.ceil(left)-1
    if left<=reserve and slope and ceiling>base:
        return reserve,math.ceil(end-span*(ceiling-base)/slope)
    return reserve,None


def burst_release(plan,now,limit):
    """Earliest check if the balance stays flat and valid readings continue.

    The oldest point still in the ten-minute window determines the measured
    drop. A missing sample never authorizes new work or creates a guessed time.
    """
    interval=plan["interval"]
    blockers=[at for at,left in plan.get("trail",())
              if round(left-interval["remaining"],3)>=limit]
    if not blockers:
        return None
    # The boundary itself is included by recent_samples().
    release=math.floor(max(blockers)+BURST_SECONDS)+1
    return release if now<release<interval["end"] else None


def scheduling(plan,now,*,committed=0):
    """The controller and the dashboard use the exact same thresholds.

    An eligibility time is conditional on an unchanged balance. It never
    overrides worker schedules, active reservations or provider cooldowns.
    """
    if not plan or not plan["fresh"]:
        return {}
    interval=plan["interval"]
    left=interval["remaining"]
    if week:=plan.get("weekly"):
        left=min(left,week["remaining"])
    drop=plan.get("recent",{}).get("drop",0)
    result={}
    for group,pair in RESERVES.items():
        reserve,eligible=floor_at(interval,now,pair,left)
        budget=0 if group=="chat" else committed
        cap=BURST_LIMIT.get(group)
        if left<=0:
            reason="depleted"
        elif left<=reserve:
            reason="reserve"
        elif left<=reserve+budget:
            reason="pending"
        elif cap and drop>=cap:
            reason="burst"
        else:
            reason="ok"
        result[group]={"floor":reserve,"reason":reason,"eligible_at":eligible if reason=="reserve" else None,"burst_limit":cap}
    return result


def allowance(plan, now, *, committed=0):
    return {k:r["reason"]=="ok" for k,r in scheduling(plan,now,committed=committed).items()}


def pending_budget(db,plan,now,*,batches=None):
    # Estimate a *safety margin*, not a debit. No completion has a fixed
    # percentage price. Never subtract a reserve from the displayed balance.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='model_events'").fetchone():
        return 0,0
    # A call started just before reset may still be running. Its prior-window
    # charge is not carried over. Only a live request or an as-yet-unobserved
    # completion at/after the current window boundary needs a temporary hold.
    settled_after=max(plan["interval"]["start"],plan["checked_at"]-4)
    start=settled_after-IN_FLIGHT_SECONDS
    pending=list(db.execute("""SELECT scope,accepted FROM model_events e LEFT JOIN model_results r ON e.id=r.event_id
        WHERE e.started_at BETWEEN ? AND ? AND (
          (e.accepted IS NULL AND e.started_at>=?) OR
          (e.accepted IS NOT NULL AND (e.accepted=1 OR e.total_tokens>0 OR e.input_tokens>0 OR e.output_tokens>0)
           AND e.started_at+coalesce(r.duration_ms,0)/1000.0>=?))""",
        (start,now,now-IN_FLIGHT_SECONDS,settled_after)))
    if batches is not None:
        for scope,ok in pending:
            if scope in BULK:
                batches[scope]="running" if ok is None else batches.get(scope,"settling")
    holds={"market_weekend_brief":18,"market_reading":13,"announcement_analysis":9,
           "news_digest":10,"trend_brief":10,"research_report_summary":7,"news_analysis":7,"news_batch":9,"training_labels":10}
    return sum(ok is None for _,ok in pending),sum(holds.get(scope,2 if tier(scope)=="chat" else 7)
                                                  for scope,_ in pending)


def grouped_spacing(plan,limits,db,now):
    if (not db or not limits or limits["briefs"]["reason"]!="ok" or
            limits["stream"]["reason"]!="reserve"):
        return 0
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='model_slots'").fetchone():
        return 0
    row=db.execute("""SELECT started FROM model_slots WHERE scope='news_batch'
                      AND started BETWEEN ? AND ?""",(max(plan["interval"]["start"],now-GROUP_GAP),now)).fetchone()
    if not row:
        return 0
    # The faster regular cadence resumes once both queues can run again.
    until=min(row[0]+GROUP_GAP,limits["stream"]["eligible_at"] or plan["interval"]["end"])
    return max(0,math.ceil(until-now))


def previously_metered(db):
    return db is not None and bool(db.execute("""SELECT 1 FROM sqlite_master
        WHERE type='table' AND name IN ('model_slots','model_batch_work') LIMIT 1""").fetchone())


def needs_reading(path):
    """A removed receipt must not turn a metered service into an unlimited one."""
    path=Path(path)
    if any((path.parent/name).exists() for name in (CACHE,POLL)):
        return True
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.05)) as db:
            return previously_metered(db)
    except (OSError,sqlite3.Error):
        return True


def plan_status(folder, now, db=None):
    plan=read_plan(folder,now)
    issue=poll_error(folder,now)
    if not plan and (issue or (Path(folder)/CACHE).exists() or previously_metered(db)):
        status=dict(fresh=False,pace="unknown",available={},limits={},lanes=batch_lanes(None,now,db))
        if issue:
            status["poll_error"]=issue
        return status
    if plan:
        if issue and issue["at"]>=plan["checked_at"]:
            plan["poll_error"]=issue
        batches={}
        active,hold=pending_budget(db,plan,now,batches=batches) if db is not None and plan["fresh"] else (0,0)
        plan["in_flight"]=active
        plan["pace"]=pressure(plan,now)
        plan["limits"]=scheduling(plan,now,committed=hold)
        if spacing:=grouped_spacing(plan,plan["limits"],db,now):
            plan["limits"]["briefs"].update(reason="spacing",eligible_at=now+spacing)
        plan["available"]={k:r["reason"]=="ok" for k,r in plan["limits"].items()}
        plan["lanes"]=batch_lanes(plan,now,db,active,hold,limits=plan["limits"],batches=batches)
        plan.pop("trail",None)
        plan["sampling"]=sample_summary(plan,now)
        plan["curve"]=[[round(stamp,2),round(100-left,3)] for stamp,left in plan.pop("history",[])]
    return plan


# The disclosure worker wakes every two minutes, reports every five. Remember
# actual eligible work so the faster timer cannot repeatedly win a narrow slot.
BATCH_GRACE=405


def batch_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS model_batch_work(
        scope TEXT PRIMARY KEY,seen REAL NOT NULL,first_yield REAL) WITHOUT ROWID""")


def paced_batch(*,path=None,now=None):
    """Conservative input sizing only. Every send still goes through delay()."""
    path=path or db_path()
    if not path:
        return False
    now=time.time() if now is None else now
    plan=read_plan(Path(path).parent,now)
    if not plan or not plan["fresh"]:
        return False
    left=min(plan["interval"]["remaining"],(plan.get("weekly") or {}).get("remaining",100))
    return left<=scheduling(plan,now)["batch"]["floor"]+4 or pressure(plan,now)!="normal"


def batch_work(stage, due, *, path=None, now=None):
    """Record current runnable work. A failed signal is not an empty queue."""
    path=path or db_path()
    if not path or stage not in BULK or not (Path(path).parent/CACHE).is_file():
        return
    stamp=time.time() if now is None else now
    try:
        with closing(sqlite3.connect(path,timeout=.2)) as db, db:
            batch_tables(db)
            if due:
                db.execute("""INSERT INTO model_batch_work VALUES(?,?,NULL)
                    ON CONFLICT(scope) DO UPDATE SET seen=excluded.seen,
                      first_yield=CASE WHEN seen>=? THEN first_yield END
                      WHERE seen<=excluded.seen""",(stage,stamp,stamp-BATCH_GRACE))
            else:
                db.execute("DELETE FROM model_batch_work WHERE scope=? AND seen<=?",(stage,stamp))
        return True
    except (OSError,sqlite3.Error) as error:
        _log.warning("Model queue signal unavailable for %s (%s)",stage,type(error).__name__)
        return False


def batch_lanes(plan,now,db=None,active=0,hold=0,*,limits=None,admitting=None,batches=None):
    """Project the two workers independently. Only an admission may record a yield.

    The ordinary batch gate is unchanged. If that gate is shut due to the time
    reserve, regularly polling workers may use occasional paced slots. The
    provider clock, pending calls, rate of depletion and the other worker's
    turn apply to both paths. Nothing here grants an extra model invocation.
    """
    result={label:dict(reason="unknown",mode="regular",queued=False,last_at=None,
                       floor=None,eligible_at=None) for label in LANES}
    if not plan or not plan.get("fresh"):
        return result
    interval=plan["interval"]
    start,end=interval["start"],interval["end"]
    if not start<=now<end:
        return result
    limits=limits or scheduling(plan,now,committed=hold)
    normal=limits["batch"]
    left=min(interval["remaining"],(plan.get("weekly") or {}).get("remaining",100))
    paced,release=floor_at(interval,now,PACED_FLOOR,left)
    drop=plan.get("recent",{}).get("drop",0)
    slots=[]
    work={}
    if db is not None:
        tables={t for t, in db.execute("SELECT name FROM sqlite_master WHERE name IN ('model_slots','model_batch_work')")}
        if "model_slots" in tables:
            slots=db.execute("SELECT scope,started,kind FROM model_slots WHERE started BETWEEN ? AND ?",
                             (start,now)).fetchall()
        if "model_batch_work" in tables:
            work={scope:(seen,since) for scope,seen,since in db.execute(
                "SELECT scope,seen,first_yield FROM model_batch_work WHERE seen BETWEEN ? AND ?",
                (max(start,now-BATCH_GRACE),now)) if scope in BULK}
    latest={scope:at for scope,at,kind in slots if kind=="batch" and scope in BULK}
    latest_scope=max(latest,key=latest.get,default=None)
    for label,stage in LANES.items():
        lane=result[label]
        queued=stage in work
        lane.update(queued=queued,last_at=latest.get(stage),floor=normal["floor"])
        if batches and batches.get(stage)=="running":
            lane.update(reason="pending",in_flight=True)
            continue
        if not queued and stage!=admitting:
            lane.update(reason="idle")
            continue
        reason=normal["reason"]
        reserved=queued and reason=="reserve" and paced<normal["floor"]
        if reserved:
            lane.update(mode="reserved",floor=paced)
            reason=("reserve" if left<=paced else "pending" if left<=paced+hold else
                    "burst" if drop>=PACED_BURST else "ok")
        if reason=="ok" and (active or batches):
            reason="pending"
        eligible=None
        if reason in ("ok","reserve","burst"):
            def next_check(floor,at_floor,limit,self_gap,peer_gap):
                if left<=floor and at_floor is None:
                    return None
                at_burst=burst_release(plan,plan.get("checked_at",now),limit) if drop>=limit else None
                if drop>=limit and at_burst is None:
                    return None
                at_gap=max((at+(self_gap if scope==stage else peer_gap if kind=="batch" else 30)
                            for scope,at,kind in slots),default=0)
                return max(at_gap,at_floor or 0,at_burst or 0)
            # Once the regular gate reopens its shorter spacing applies. Its
            # burst threshold may also expire earlier than the paced one.
            regular=next_check(normal["floor"],normal["eligible_at"],BURST_LIMIT["batch"],150,75)
            slower=next_check(paced,release,PACED_BURST,PACED_GAP,PACED_PEER_GAP) if reserved else None
            earliest=min((at for at in (regular,slower) if at is not None),default=None)
            if reason=="ok" and earliest is not None and earliest>now:
                reason="spacing"
            eligible=math.ceil(earliest) if earliest is not None and now<earliest<end else None
        if reason=="ok" and latest_scope==stage:
            for peer,(seen,since) in work.items():
                if peer==stage or seen<latest[stage]:
                    continue
                if since is None or since<latest[stage]:
                    since=now
                    if admitting==stage:
                        db.execute("UPDATE model_batch_work SET first_yield=? WHERE scope=?",(now,peer))
                # No indefinite hold if a worker stalls extracting a source.
                if 0<=now-since<BATCH_GRACE:
                    reason="peer"
                    eligible=None
        lane.update(reason=reason,eligible_at=eligible if reason in ("reserve","spacing","burst") else None)
    return result


def release_unsent_batch(stage,started,*,now=None):
    """Undo only this thread's reservation if the shared pre-send gate refused it.

    A transport error, HTTP rejection or an ambiguous timeout is never
    refundable. Keep any newer slot and never erase a prior actual start.
    """
    claim=getattr(_batch_claim,"value",None)
    if not claim or claim[1]!=stage:
        return False
    _batch_claim.value=None
    path,_,at,prior,work=claim
    now=time.time() if now is None else now
    if not started<=at<=now or now-started>30 or not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path,timeout=.2)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if (db.execute("SELECT 1 FROM sqlite_master WHERE name='model_events'").fetchone() and
                    db.execute("SELECT 1 FROM model_events WHERE started_at>=? AND scope=? LIMIT 1",
                               (at,stage)).fetchone()):
                return False
            if not db.execute("DELETE FROM model_slots WHERE scope=? AND started=? AND kind='batch'",
                              (stage,at)).rowcount:
                return False
            if prior:
                db.execute("INSERT INTO model_slots VALUES(?,?,?)",(stage,*prior))
            for scope,seen,since in work:
                if since is not None:
                    db.execute("""UPDATE model_batch_work SET first_yield=?
                                  WHERE scope=? AND seen=? AND first_yield IS NULL""",(since,scope,seen))
            return True
    except (OSError,sqlite3.Error) as error:
        _log.warning("Model queue release unavailable for %s (%s)",stage,type(error).__name__)
        return False


def delay(stage, *, path=None, now=None, reserve=False):
    """Make the background decision atomic across jobs; never queue an interactive
    request behind the sampler, a PDF fetch, or a background slot.
    """
    if reserve and stage in BULK:
        _batch_claim.value=None
    path=path or db_path()
    if not path:
        return 0
    now=time.time() if now is None else now
    group=tier(stage)
    plan=read_plan(Path(path).parent,now)
    if not plan:
        return 90 if group!="chat" and needs_reading(path) else 0
    if not plan["fresh"]:
        # Autonomous work waits for a usable receipt. A known zero remains
        # protected within its own interval, never across its reset.
        depleted=any(row and row["start"]<=now<row["end"] and row["remaining"]==0
                     for row in (plan["interval"],plan.get("weekly")))
        return 90 if group!="chat" or depleted else 0
    wait=max(1,math.ceil(plan["interval"]["end"]-now))
    if group!="batch" and not allowance(plan,now)[group]:
        return min(90,wait)
    if group=="chat":
        return 0
    try:
        with closing(sqlite3.connect(path,timeout=.3)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS model_slots(
                    scope TEXT PRIMARY KEY,started REAL NOT NULL,kind TEXT NOT NULL) WITHOUT ROWID""")
            # Balanced across services even if they fire in the same second.
            # A new provider window ignores starts from the preceding window.
            batches={}
            active,hold=pending_budget(db,plan,now,batches=batches)
            current=scheduling(plan,now,committed=hold)
            if group=="batch":
                batch_tables(db)
                lanes=batch_lanes(plan,now,db,active,hold,limits=current,admitting=stage,batches=batches)
                decision=next(lanes[k] for k,s in LANES.items() if stage==s)
                if decision["reason"]!="ok":
                    return min(wait,60,max(1,math.ceil((decision["eligible_at"] or now+60)-now)))
                if reserve:
                    prior=db.execute("SELECT started,kind FROM model_slots WHERE scope=?",(stage,)).fetchone()
                    work=db.execute("SELECT scope,seen,first_yield FROM model_batch_work").fetchall()
                    db.execute("UPDATE model_batch_work SET first_yield=NULL")
                    # Reserving one batch cannot certify that a queue is empty.
                    # Its owner refreshes the signal after saving the outcome.
                    db.execute("INSERT OR REPLACE INTO model_slots VALUES(?,?,?)",(stage,now,group))
                    _batch_claim.value=(Path(path),stage,now,prior,work)
                return 0
            if (current[group]["reason"]!="ok" or
                    active >= (2 if group=="digest" else 1)):
                return min(wait,60)
            if group=="briefs" and (gap_left:=grouped_spacing(plan,current,db,now)):
                return min(wait,90,gap_left)
            starts = db.execute("SELECT scope,started,kind FROM model_slots WHERE started>=? AND started<=?",
                                (max(now-600,plan["interval"]["start"]),now)).fetchall()
            gap={"digest":90,"briefs":45,"stream":45,"archive":420}[group]
            def spacing(ident,kind):
                if {kind,group}.issubset({"stream","briefs"}):
                    return gap
                if ident==stage:
                    return gap
                if group=="digest":
                    return 35 if kind=="digest" else 3
                return 30 if group not in ("stream","briefs") else 10
            remaining=max([0]+[at+spacing(ident,kind)-now for ident,at,kind in starts])
            if remaining>0:
                return min(wait,math.ceil(remaining))
            if reserve:
                db.execute("INSERT OR REPLACE INTO model_slots VALUES(?,?,?)",(stage,now,group))
            return 0
    except (OSError,sqlite3.Error) as error:
        if group=="batch":
            _log.warning("Model batch gate unavailable for %s (%s)",stage,type(error).__name__)
        return 60


def active_poll(db,current,now):
    """Use one normal :04/:34 balance poll when a batch needs a new reading.

    A worker may see a recent reading taken a fraction of a second before a
    large drop leaves the rolling window. A passed boundary is a reason to
    sample, never permission to use an old reading for another completion.
    """
    if db.execute("SELECT 1 FROM model_events WHERE started_at BETWEEN ? AND ? LIMIT 1",
                  (now-300,now)).fetchone():
        return True
    if current["recent"]["drop"]<PACED_BURST:
        return False
    for lane in batch_lanes(current,now,db).values():
        if not lane["queued"] or lane["reason"]!="burst" or lane["eligible_at"]:
            continue
        limit=PACED_BURST if lane["mode"]=="reserved" else BURST_LIMIT["batch"]
        release=burst_release(current,current["checked_at"],limit)
        if release is not None and release<=now:
            return True
    return False


def wake_digest(folder, plan, now):
    """Return a previously deferred event to the worker, never initiate a summary.

    The balance sampler only has access to its own directory. The news worker
    still checks the article set, cooldown, in-flight commitments and budget.
    A missing ticket is the normal case, including polls with no new articles.
    """
    pending=Path(folder)/DIGEST_WAIT
    try:
        if not pending.is_file() or not plan or not plan.get("fresh"):
            return False
        marker=json.loads(pending.read_bytes())
        after,until=marker["after"],marker["until"]
        if not all(type(t) in (float,int) and math.isfinite(t) for t in (after,until)):
            return False
        if not after<=now<until or until-after>86400 or not allowance(plan,now)["digest"]:
            return False
        pending.replace(Path(folder)/DIGEST_READY)
        return True
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        # The next collector independently checks outstanding work.
        return False


def main():
    folder=db_path().parent
    step="auth"
    try:
        key=(Path(os.environ["CREDENTIALS_DIRECTORY"])/"minimax-key").read_text().strip()
        if not key:
            raise ValueError
        now=time.time()
        current=read_plan(folder,now)
        if current and current["fresh"] and now-current["checked_at"]<85:
            try:
                with closing(sqlite3.connect(f"file:{db_path()}?mode=ro",uri=True,timeout=.15)) as db:
                    if not active_poll(db,current,now):
                        wake_digest(folder,current,now)
                        return
            except sqlite3.Error as error:
                # Do not drop the provider poll because its local usage journal
                # is busy or the very first worker has not created it yet.
                _log.warning("Model activity unavailable for sampling (%s)",type(error).__name__)
        step="network"
        sample=fetch(key)
        step="storage"
        save(folder,sample)
        (folder/POLL).unlink(missing_ok=True)
        now=time.time()
        wake_digest(folder,read_plan(folder,now),now)
        print("model plan updated")
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as error:
        reason=step
        if isinstance(error,urllib.error.HTTPError):
            reason="auth" if error.code in (401,403) else "provider"
        elif step=="network" and not isinstance(error,OSError):
            reason=str(error) if str(error) in POLL_ERRORS else "response"
        print("model plan unavailable",reason)
        try:
            record_failure(folder,reason,time.time())
        except OSError:
            print("model plan status storage unavailable")


if __name__=="__main__":
    main()
