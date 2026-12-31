"""Aggregate the shared gate locally and expose privacy-filtered administrator totals."""
from contextlib import closing
from datetime import date, datetime, timedelta
from hashlib import sha256
from functools import lru_cache
import json
import math
import os
import re
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import zlib

from pipeline.calendar import SHANGHAI, market_session, shanghai_now
from pipeline.data_service import METERED_APIS, request_usage as gate_usage, gate_state
from pipeline.minimax_prompts import LEGACY_ASSISTANT_STAGE, STAGES as CONFIGURABLE_MODEL_STAGES
from pipeline.public_fields import remove_usage
from pipeline.request_policy import read_policy
from pipeline.model_plan import plan_status
from pipeline.usage_meter import COLUMNS, connect, counts, db_path, period_at
from relay_common import Watchdog, STATE
from feed_freshness import FeedFreshness
import fund_filters
from model_progress import model_progress
from disclosure_interest import publish as publish_interest
from public_snapshot_db import file_version, readonly, snapshot_query
from recovery_receipts import board_gaps, schedule
from quote_cadence import Cadence, period_keys, rows as quote_rows, window_key
from market_opening import FILES as OPENING_FILES, INDICES, market_opening, published_facts, settled_session

MINUTE_RETENTION = 8*86400
HOUR_RETENTION = 366*86400
MODEL_TRANSITION = 550  # allow already-running pre-deployment model jobs to finish
STAGES = ("trading","other")
MODEL_STAGES = {**CONFIGURABLE_MODEL_STAGES, LEGACY_ASSISTANT_STAGE: ("研究助手 · 历史合计", ""),
                "research_assistant_search": ("研究助手 · 联网检索", "")}
KEYS = ("requests","success","failed","usage_responses","input_tokens","output_tokens","total_tokens")


def path_for(state):
    return db_path() or Path(state)/"request-usage"/"metrics.sqlite3"


def iso(stamp):
    return datetime.fromtimestamp(stamp,SHANGHAI).isoformat(timespec="seconds") if stamp is not None else None


def state_value(db,key):
    row = db.execute("SELECT value FROM state WHERE key=?",(key,)).fetchone()
    return row[0] if row else None


def set_value(db,key,value):
    db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",(key,value))


def intervals(db,provider,start,end,previous):
    # Only complete wall-clock minutes between two observations are comparable.
    left = max(math.ceil(start/60)*60, int(previous or 0)//60*60, int(end-HOUR_RETENTION)//60*60)
    for minute in range(left,int(end)//60*60,60):
        period = period_at(minute)
        inserted = db.execute("INSERT OR IGNORE INTO coverage VALUES(?,?,?)",(provider,minute,period))
        if inserted.rowcount:
            db.execute("""INSERT INTO coverage_hours VALUES(?,?,?,1)
                        ON CONFLICT DO UPDATE SET minutes=minutes+1""",(provider,minute//3600*3600,period))


QUOTE_APIS = ("rt_idx_k", "rt_k", "rt_etf_k")
QUOTE_RESULTS = ("ok", "empty", "timeout", "limited", "invalid", "other")


def quote_result(event):
    outcome = event.get("outcome")
    if outcome == "ok":
        return "empty" if event.get("row_count") == 0 else "ok"
    if event.get("transport") in ("open_timeout", "read_timeout"):
        return "timeout"
    if outcome in ("http_429", "provider_429", "provider_rate_limited", "rate_limited"):
        return "limited"
    if outcome in ("invalid_payload", "response_too_large"):
        return "invalid"
    return "other"


def intraday_quality(db, now):
    """Read the latest observed mainland trading session, with backup attempts separate."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='quote_attempts'").fetchone():
        return None
    stamp, = db.execute("SELECT max(started) FROM quote_attempts WHERE started BETWEEN ? AND ?",
                        (now-MINUTE_RETENTION,now)).fetchone()
    if stamp is None:
        return None
    start = datetime.fromtimestamp(stamp,SHANGHAI).replace(hour=0,minute=0,second=0,microsecond=0)
    buckets={"all":{}}
    for at,api,route,result,duration in db.execute("""SELECT started,api,route,result,duration FROM quote_attempts
            WHERE started BETWEEN ? AND ?""",(start.timestamp(),stamp)):
        local=datetime.fromtimestamp(at,SHANGHAI)
        views=("all",*period_keys(local))
        part=window_key(local)
        if part and part not in views:
            views+=("window_"+part,)
        for period in views:
            groups=buckets.setdefault(period,{})
            key=(api,route)
            if key not in groups:
                groups[key]=dict(api=api,route=route,duration=[],requests=0,**dict.fromkeys(QUOTE_RESULTS,0))
            item=groups[key]
            item["requests"]+=1
            item[result]+=1
            item["duration"].append(duration)
    def summary(groups):
        for item in groups.values():
            item.update(latency(item.pop("duration")))
        return [groups[api,route] for api in QUOTE_APIS for route in ("primary","backup") if (api,route) in groups]
    daily=summary(buckets.pop("all"))
    values={name:summary(groups) for name,groups in buckets.items()}
    return dict(day=start.date().isoformat(),through=iso(stamp),groups=daily,
                periods={name:rows for name,rows in values.items() if not name.startswith("window_")},
                windows={"opening":values.get("opening",[]),**{
                    key:values.get("window_"+key,[]) for key in ("late_morning","early_afternoon","closing")}})


def sample_relay(db, events, generation, now, *, primary=False):
    provider = "relay_primary" if primary else "relay"
    receipts = "primary_receipts" if primary else "receipts"
    first = events[0] if events else None
    visible = [row for row in events if row.get("route") == "primary"] if primary else events
    last = state_value(db,provider+"_seq") or 0
    previous = state_value(db,provider+"_through")
    segment = state_value(db,provider+"_segment")
    reset = state_value(db,provider+"_generation") != generation
    if reset or (first and first["id"]>last+1):
        db.execute("DELETE FROM "+receipts)
        segment = generation if not first or first["id"]==1 else first["started_at"]
        if primary and previous is None:
            segment = visible[0]["started_at"] if visible else None
        set_value(db,provider+"_generation",generation)
    if segment is None and visible:
        segment = visible[0]["started_at"]
    if segment is not None:
        set_value(db,provider+"_segment",segment)
    for row in visible:
        seq, stamp = row["id"],row["started_at"]
        scope = row["api"] if row["api"] in METERED_APIS else "other"
        outcome = row.get("outcome")
        done = outcome not in ("in_flight", "legacy_unobserved")
        old = db.execute("SELECT finished FROM "+receipts+" WHERE seq=?",(seq,)).fetchone()
        if old and (old[0] or not done):
            continue
        counts(db,stamp,provider,scope,start=old is None,success=outcome=="ok" if done else None,
               finished=row.get("finished_at"))
        db.execute("INSERT OR REPLACE INTO "+receipts+" VALUES(?,?)",(seq,int(done)))
        if (not primary and done and scope in QUOTE_APIS and row.get("route") in ("primary","backup")
                and period_at(stamp) == "trading"):
            db.execute("INSERT OR IGNORE INTO quote_attempts VALUES (?,?,?,?,?,?,?)",
                       (stamp, generation, seq, scope, row["route"], quote_result(row), row.get("duration_ms")))
        if primary and done:
            db.execute("""INSERT INTO primary_outcomes VALUES(?,?,1)
                        ON CONFLICT DO UPDATE SET requests=requests+1""",(scope,outcome))
    if first:
        db.execute("DELETE FROM "+receipts+" WHERE seq<?",(first["id"],))
        set_value(db,provider+"_seq",events[-1]["id"])
    if segment is not None and now>=segment:
        intervals(db,provider,segment,now,previous)
        if state_value(db,provider+"_since") is None:
            set_value(db,provider+"_since",segment)
        set_value(db,provider+"_through",now)


def sample(path, gate, now):
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS quote_attempts (
            started REAL, generation REAL, seq INTEGER, api TEXT, route TEXT, result TEXT, duration INTEGER,
            PRIMARY KEY(started, generation, seq)) WITHOUT ROWID""")
        if state_value(db,"model_window_since") is None:
            first, = db.execute("SELECT min(started_at) FROM model_events").fetchone()
            set_value(db,"model_window_since",now if first is None else min(now,first))
        model_since = state_value(db,"model_since")
        if model_since is None:
            model_since = now+MODEL_TRANSITION
            set_value(db,"model_since",model_since)
        intervals(db,"minimax",model_since,now,state_value(db,"model_through"))
        set_value(db,"model_through",now)

        if gate and isinstance(gate.get("since"),(float,int)):
            generation = gate["since"]
            events = sorted(gate.get("recent",()),key=lambda row:row["id"])
            sample_relay(db,events,generation,now)
            sample_relay(db,events,generation,now,primary=True)

        if (state_value(db,"pruned") or 0)<now-3600:
            db.execute("DELETE FROM meter WHERE grain='m' AND stamp<?",(now-MINUTE_RETENTION,))
            db.execute("DELETE FROM meter WHERE grain='h' AND stamp<?",(now-HOUR_RETENTION,))
            db.execute("DELETE FROM coverage WHERE minute<?",(now-MINUTE_RETENTION,))
            db.execute("DELETE FROM quote_attempts WHERE started<?",(now-MINUTE_RETENTION,))
            db.execute("DELETE FROM coverage_hours WHERE hour<?",(now-HOUR_RETENTION,))
            db.execute("DELETE FROM model_efforts WHERE event_id IN (SELECT id FROM model_events WHERE started_at<?)",(now-2*86400,))
            db.execute("DELETE FROM model_results WHERE event_id IN (SELECT id FROM model_events WHERE started_at<?)",(now-2*86400,))
            db.execute("DELETE FROM model_events WHERE started_at<?",(now-2*86400,))
            set_value(db,"pruned",now)


def aggregate_row(path,query):
    return snapshot_query(path,query,reader=readonly)


def historical(state):
    sources = (
        ("news_analysis",state/"news/news.sqlite3","model_usage","1","1"),
        ("training_labels",state/"training-news/dataset.sqlite3","usage",
         "outcome NOT IN ('shared_model_cooldown','input_over_budget')","outcome IN ('ok','partial')"))
    result = {"note":"历史新闻表只记录成功回执。训练表按调用批次统计。历史小计与分时统计时间可重叠，应分别阅读。"}
    for scope,path,table,where,accepted in sources:
        result[scope] = {k:None for k in (*KEYS,"since","through","last_success_at")}
        if not path.is_file():
            continue
        try:
            row = aggregate_row(path,f"""SELECT count(*),coalesce(sum({accepted}),0),sum(input_tokens),
                       sum(output_tokens),sum(total_tokens),count(CASE WHEN input_tokens IS NOT NULL
                       OR output_tokens IS NOT NULL OR total_tokens IS NOT NULL THEN 1 END),min(at),max(at),
                       max(CASE WHEN {accepted} THEN at END) FROM {table} WHERE {where}""")
            seen,ok,inp,out,total,measured,since,through,last_ok = row
            result[scope] = dict(requests=seen,success=ok,failed=seen-ok if scope=="training_labels" else None,
                                 input_tokens=inp,output_tokens=out,total_tokens=total,usage_responses=measured,
                                 since=since,through=through,last_success_at=last_ok)
        except (sqlite3.Error,OSError):
            pass
    return result


def live_gate():
    try:
        return gate_usage()
    except (OSError,ValueError,TypeError):
        return None


def metrics(values, minutes=None):
    n,ok,failed,measured,inp,out,total,has_in,has_out,has_total = values
    result = dict(requests=n,success=ok,failed=failed,usage_responses=measured,
                  input_tokens=inp if has_in else None,output_tokens=out if has_out else None,
                  total_tokens=total if has_total else None)
    if minutes is not None:
        if not minutes:
            result = dict.fromkeys(KEYS)
        result.update(minutes=minutes,avg_requests_per_minute=round(n/minutes,3) if minutes else None)
    return result


def statistics(db,provider,now,scope_ids):
    end = int(now)//60*60
    since = end-86400
    lengths = dict(db.execute("""SELECT period,count(*) FROM coverage WHERE provider=? AND
                  minute>=? AND minute<? GROUP BY period""",(provider,since,end)))
    cols = ",".join("sum(b."+c+")" for c in COLUMNS)
    minute_rows = db.execute("SELECT b.period,b.scope,"+cols+""" FROM meter b
         JOIN coverage c ON c.provider=b.provider AND c.minute=b.stamp AND c.period=b.period
         WHERE b.grain='m' AND b.provider=? AND b.stamp>=? AND b.stamp<?
         GROUP BY b.period,b.scope""",(provider,since,end))
    active = {(period,scope):vals for period,scope,*vals in minute_rows}
    lifetime = {scope:vals for scope,*vals in db.execute("SELECT b.scope,"+cols+""" FROM meter b
                WHERE b.grain='all' AND b.provider=? GROUP BY b.scope""",(provider,))}
    scope_ids = set(scope_ids)|set(lifetime)
    stages = (*STAGES,"unknown")
    zero = (0,)*len(COLUMNS)
    def combined(items):
        return tuple(map(sum,zip(zero,*items)))
    periods = {p: metrics(combined(v for (stage,_),v in active.items() if stage==p),lengths.get(p,0))
               for p in stages}
    scopes = {s: {**metrics(lifetime.get(s,zero)),
                  "periods":{p:metrics(active.get((p,s),zero),lengths.get(p,0)) for p in stages}}
              for s in sorted(scope_ids)}
    observed = {**metrics(combined(lifetime.values())),"since":iso(state_value(db,provider+"_first_event"))}
    return periods,scopes,observed


def latency(durations):
    samples = sorted(ms for ms in durations if type(ms) is int and ms>=0)
    n = len(samples)
    return dict(samples=n, median_ms=(samples[n//2]+samples[(n-1)//2])/2 if n else None,
                p90_ms=samples[(9*n-1)//10] if n else None, high_ms=samples[-1] if n else None)


def model_quality(rows):
    """Aggregate a single consistent set of request receipts, including rejected output."""
    accepted = failed = 0
    reasons = {}
    durations = []
    efforts = {}
    rejected_tokens, rejected_ms = [], []
    inputs, outputs, totals = [], [], []
    for _, _, ok, duration, kind, effort, inp, out, total in rows:
        if effort:
            efforts[effort] = efforts.get(effort, 0) + 1
        for values, item in ((inputs,inp), (outputs,out), (totals,total)):
            if item is not None:
                values.append(item)
        accepted += ok == 1
        failed += ok == 0
        if ok == 0:
            reasons[kind or "legacy"] = reasons.get(kind or "legacy", 0) + 1
            if total is not None:
                rejected_tokens.append(total)
            if duration is not None:
                rejected_ms.append(duration)
        if duration is not None:
            durations.append(duration)

    def measured(values, requests):
        return sum(values) if values or not requests else None

    n = len(rows)
    return dict(requests=n, accepted=accepted, failed=failed, pending=n-failed-accepted,
                input_tokens=measured(inputs,n), output_tokens=measured(outputs,n),
                total_tokens=measured(totals,n), token_receipts=len(totals),
                failed_tokens=measured(rejected_tokens,failed), failed_token_receipts=len(rejected_tokens),
                failed_ms=measured(rejected_ms,failed), failed_samples=len(rejected_ms),
                failures=reasons, efforts=efforts, **latency(durations))


def window_usage(db, now, plan):
    """Never attribute the account's percentage changes to individual API calls."""
    if not plan or not plan.get("closed_windows"):
        return
    since=state_value(db,"model_window_since")
    if since is None:
        return
    for row in plan["closed_windows"]:
        start,end=row["start"],row["end"]
        if start<max(since,now-2*86400) or end>now:
            continue
        count,receipts,tokens=db.execute("""SELECT COUNT(*),COUNT(total_tokens),SUM(total_tokens)
             FROM model_events WHERE started_at>=? AND started_at<?""",(start,end)).fetchone()
        row.update(requests=count,token_receipts=receipts,total_tokens=tokens if count else 0)


def rolling_model(db,now,plan=None):
    since = state_value(db,"model_window_since")
    if since is None:
        return {}
    result = {}
    # One snapshot for counts, durations and Token usage. A request completing
    # while the dashboard refreshes cannot be "pending" and billed simultaneously.
    details = list(db.execute("""SELECT e.started_at,e.scope,e.accepted,r.duration_ms,r.result,p.effort,
                              e.input_tokens,e.output_tokens,e.total_tokens FROM model_events e
                              LEFT JOIN model_results r ON e.id=r.event_id LEFT JOIN model_efforts p ON e.id=p.event_id
                              WHERE e.started_at>=? AND e.started_at<=?""",(max(now-86400,since),now)))
    windows=[(str(n),now-n) for n in (60,3600,86400)]
    if plan and plan["fresh"]:
        windows.append(("plan",plan["interval"]["start"]))
    for name,lower in windows:
        start = max(lower,since)
        scoped = {}
        window = [row for row in details if row[0]>=start]
        for detail in window:
            scoped.setdefault(detail[1],[]).append(detail)
        result[name] = {**model_quality(window), "observed_seconds":max(0,int(now-start)),
                        "scopes":{scope:model_quality(scoped.get(scope,())) for scope in MODEL_STAGES}}
    return result


def sources_for(state,gate,last,history,now):
    sources = []
    # Keep the published source ID for existing clients, but only primary receipts prove connectivity.
    if "relay_primary" in last:
        cooling = (gate or {}).get("primary_host_until",0)>now if gate else None
        sources.append(dict(id="sxdata",route="primary",name="行情与资讯主接口",label="行情与资讯主接口",
                            connected=True,status="cooling_down" if cooling else "connected",
                            cooling_down=cooling,last_success_at=iso(last["relay_primary"]),expires_at=None))
    known = [entry["last_success_at"] for entry in (history["news_analysis"],history["training_labels"])
             if entry.get("last_success_at")]
    if "minimax" in last:
        known.append(iso(last["minimax"]))
    if known:
        cooling = None
        path = state/"news/minimax-cooldown.sqlite3"
        if path.is_file():
            try:
                row = aggregate_row(path,"SELECT until FROM cooldown WHERE id=1")
                cooling = bool(row and row[0]>now)
            except (OSError,sqlite3.Error):
                pass
        sources.append(dict(id="minimax",name="专属模型",label="专属模型",connected=True,
                            status="cooling_down" if cooling else "connected",cooling_down=cooling,
                            last_success_at=max(known),expires_at=None))
    return sources


def model_recovery(state, now):
    """Administrative summary only; never expose keys, raw errors, or lease identifiers."""
    path = state/"news/minimax-cooldown.sqlite3"
    if not path.is_file():
        return None
    try:
        with closing(readonly(path)) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT until FROM cooldown WHERE id=1").fetchone()
            if not row:
                return {"state": "open"}
            info = None
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery'").fetchone():
                info = db.execute("SELECT kind,origin,attempts,lease_until FROM recovery WHERE id=1").fetchone()
            kinds = {"quota":"套餐或配额限制", "rate":"短期限流", "busy":"服务繁忙", "auth":"认证异常",
                     "redirect":"上游重定向", "balance":"余额不足"}
            origins = {"provider":"服务商指定", "local":"本站渐进重试", "fixed":"本站固定等待"}
            return {"state": "waiting" if row[0] > now else "checking" if info and info[3] > now else "eligible",
                    "retry_at":iso(row[0]), "reason":kinds.get(info[0] if info else "", "历史冷却记录"),
                    "origin":origins.get(info[1] if info else "", "来源未记录"), "attempts":info[2] if info else None}
    except (OSError, sqlite3.Error, ValueError, OverflowError):
        return None


def last_recovery_check(report):
    """Before per-run checks the evening collector kept only its latest receipt."""
    at=report["checked_at"]
    statuses=report["daily"]
    suspended=report["stock_full_session_suspensions"]
    attempts=report["last_exact"]
    if not isinstance(suspended,list) or not isinstance(attempts,dict):
        raise ValueError
    daily={}
    for name,item in statuses.items():
        missing=item["missing"]
        if not isinstance(missing,list):
            raise ValueError
        daily[name]={"new":item["new"],"missing":len(missing)}
    # last_exact is cumulative and also contains individual valuation attempts.
    exact=sum(stamp==at and not key.startswith("valuation/") for key,stamp in attempts.items())
    return dict(at=at,daily=daily,exact=exact,suspensions=len(suspended),
                minute_gaps=report.get("index_minutes",{}).get("remaining_clock_minutes"))


def recovery_attempts(state, *, now=None):
    """Report failed and interrupted attempts even if the daily snapshot is older."""
    path = Path(state)/"asset-research/evening-gap-health.json"
    try:
        if not 0 < path.stat().st_size <= 16000:
            return None
        raw = json.loads(path.read_bytes())
        day = date.fromisoformat(raw["trade_date"])
        stamp = time.time() if now is None else now
        runs = []
        for row in raw["runs"][-8:]:
            at = datetime.fromisoformat(row["at"])
            if not at.tzinfo or at.astimezone(SHANGHAI).date() < day:
                continue
            status = row["status"]
            if status not in ("running","partial","failed","ready","interrupted"):
                continue
            if status=="running" and stamp-at.timestamp()>660:
                status = "interrupted"
            issues = {k:v for k,v in row.get("issues",{}).items()
                      if k in ("minutes","ledger","sweep","daily","valuation")
                      and v in ("queue_busy","not_ready","database_busy","database_error","unavailable","deferred")}
            runs.append(dict(at=at.isoformat(timespec="seconds"),status=status,issues=issues,
                             local=row.get("local") is True))
        if not runs:
            return None
        result = dict(day=day.isoformat(), runs=runs)
        for key in ("last_success","last_local_success"):
            if raw.get(key):
                at = datetime.fromisoformat(raw[key])
                if at.tzinfo:
                    result[key] = at.isoformat(timespec="seconds")
        return result
    except (OSError, AttributeError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return None


def recovery_runs(state):
    attempts = recovery_attempts(state)
    snapshot = _recovery_snapshot(state)
    if attempts:
        snapshot = snapshot or {"day":attempts["day"],"checks":[]}
        snapshot["attempts"] = attempts
    history = schedule(Path(state)/"asset-research")
    if history:
        snapshot = snapshot or {"day":history[0]["day"],"checks":[]}
        snapshot["windows"] = history
    return snapshot


def _recovery_snapshot(state):
    """Sanitized, time-indexed receipts. A minute check may finish after a sweep."""
    def counter(value):
        if type(value)!=int or not 0<=value<=10_000_000:
            raise ValueError
        return value
    try:
        path=Path(state)/"asset-research/evening-gap-report.json"
        if not 0<path.stat().st_size<=1_500_000:
            return None
        report=json.loads(path.read_bytes())
        day=date.fromisoformat(report["trade_date"]).isoformat()
        checks=[]
        legacy="checks" not in report
        runs=[last_recovery_check(report)] if legacy else report["checks"]
        for row in runs[-8:]:
            at=datetime.fromisoformat(row["at"])
            if not at.tzinfo or at.astimezone(SHANGHAI).date().isoformat()<day:
                continue
            by_kind=row["daily"]
            if not by_kind or set(by_kind)-{"stock","index","exchange_sector","sw","ths"}:
                continue
            item=dict(at=at.isoformat(timespec="seconds"),suspensions=counter(row["suspensions"]),
                      new=sum(counter(g["new"]) for g in by_kind.values()),
                      missing=sum(counter(g["missing"]) for g in by_kind.values()),
                      missing_by_kind={k:counter(v["missing"]) for k,v in by_kind.items()},
                      exact=counter(row["exact"]))
            if row.get("minute_gaps") is not None:
                item["minute_gaps"]=counter(row["minute_gaps"])
            if row.get("delisted") is not None:
                item["delisted"]=counter(row["delisted"])
            if isinstance(row.get("ths_estimates"),dict):
                est={k:counter(row["ths_estimates"][k]) for k in ("full","partial","unavailable")}
                if sum(est.values())==item["missing_by_kind"].get("ths"):
                    item["ths_estimates"]=est
            if row.get("prior_daily"):
                prior={k:counter(row["prior_daily"][k]) for k in ("no_history","older","recent")}
                if sum(prior.values())==item["missing"]:
                    item.update(prior)
            checks.append(item)
        if not checks:
            return None
    except (OSError,KeyError,AttributeError,TypeError,ValueError,OverflowError,RecursionError):
        return None
    result=dict(day=day,checks=checks)
    if report.get("next_check"):
        try:
            next_at = datetime.fromisoformat(report["next_check"])
            if next_at.tzinfo:
                result["next_check"] = next_at.isoformat(timespec="seconds")
        except (ValueError,TypeError,OverflowError):
            pass
    if legacy:
        result["latest_only"]=True
    # Keep the original sweep immutable. Only display a later ledger count
    # if all the missing codes have a matching entry for the same day.
    resolved = set()
    try:
        missing={code for item in report["daily"].values() for code in item["missing"]}
        if missing and len(missing)==checks[-1]["missing"] and all(type(c) is str and c for c in missing):
            prefix="daily|"+day+"|"
            rows=snapshot_query(Path(state)/"recovery/gaps.sqlite3",
                "SELECT gap_key,resolved_at FROM recovery_gaps WHERE kind='quote' AND gap_key>=? AND gap_key<?",
                (prefix,prefix[:-1]+"}"),many=True)
            times={k[len(prefix):]:v for k,v in rows if k.startswith(prefix)}
            since=datetime.fromisoformat(checks[-1]["at"]).timestamp()
            if missing<=times.keys() and all(times[c] is None or since<=times[c]<=time.time() for c in missing):
                remaining=sum(times[c] is None for c in missing)
                if remaining<len(missing):
                    result["daily_pending"]=remaining
                    resolved = {c for c in missing if times[c] is not None}
    except (OSError,TypeError,KeyError,ValueError,AttributeError,OverflowError,sqlite3.Error):
        pass
    try:
        boards = report["daily"]["ths"]["missing"]
        if (isinstance(boards, list) and all(isinstance(c, str) for c in boards)
                and len(set(boards)) == checks[-1]["missing_by_kind"].get("ths")):
            details = board_gaps(path.parent, report, set(boards), resolved)
            if details:
                result.update(boards=details, boards_pending=len(set(boards)-resolved))
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    try:
        info=report.get("index_minutes",{})
        targets=set(info.get("remaining_by_symbol",{}))
        gaps=checks[-1].get("minute_gaps")
        if gaps==0:
            result["minutes_complete"]=True
        elif gaps and targets and sum(counter(n) for n in info["remaining_by_symbol"].values())==gaps:
            path = Path(state)/"relay/minute-observations.sqlite3"
            columns = snapshot_query(path, "PRAGMA table_info(minute_recovery_tasks)", (), many=True)
            # End-labelled bars can complete a source request while leaving a
            # missing 09:30 or 13:00 observation. Do not call those clock gaps filled.
            strict = " AND outcome='covered'" if any(c[1]=="outcome" for c in columns) else ""
            done=snapshot_query(path,
                   "SELECT id FROM minute_recovery_tasks WHERE day=? AND complete=1"+strict,(day,),many=True)
            result["minutes_complete"]=targets<={r[0] for r in done}
    except (OSError,TypeError,KeyError,ValueError,AttributeError,sqlite3.Error):
        pass
    return result


def collection_health(state):
    """Expose only counters, valid dates and known states to authenticated administrators."""
    rows = []
    errors = {"api_denied":"数据源拒绝请求","http_error":"上游 HTTP 错误","transport_error":"网络中断",
              "rate_limited":"上游限流","upstream_cooldown":"共享冷却","local_rate_limit":"本地限流",
              "budget_exhausted":"共享请求排队超时","shared_spacing":"调度间隔","adaptive_spacing":"调度间隔","relay_busy":"其他任务正在采集",
              "invalid_payload":"数据格式异常","invalid_parameters":"上游不接受查询参数",
              "authorization_denied":"上游鉴权失败","points_insufficient":"接口额度不足",
              "permission_denied":"接口权限不足","unsupported_api":"接口不可用"}
    def project(path, name):
        try:
            doc = json.loads(path.read_bytes())
            status = doc.get("state")
            if status not in ("waiting","partial","ready","invalid"):
                return
            row = {"name":name,"state":status}
            for key in ("checked_at","last_success","retry_at","from","through"):
                if doc.get(key):
                    row[key]=datetime.fromisoformat(doc[key]).isoformat() if key not in ("from","through") else date.fromisoformat(doc[key]).isoformat()
            for key in ("reports","changed","groups","complete","remaining","indexed","incomplete","deferred","eligible","pages"):
                if type(doc.get(key)) is int and doc[key]>=0:
                    row[key]=doc[key]
            if status=="waiting":
                row["reason"]=("原文暂不可读" if name=="研报正文" else
                               errors.get(doc.get("reason")) or errors.get(doc.get("error"),"等待后续采集"))
            rows.append(row)
        except (OSError,ValueError,AttributeError,TypeError):
            return
    project(Path(state)/"research-reports/collection.json","券商研报")
    project(Path(state)/"research-reports/index-status.json","研报正文")
    for path in sorted((Path(state)/"fund-valuations/cache").glob("coverage-????????.json"),reverse=True)[:2]:
        try:
            period=datetime.strptime(path.stem[9:],"%Y%m%d").date().isoformat()
        except ValueError:
            continue
        project(path,"基金持仓 · "+period)
    return rows


@lru_cache(maxsize=2)
def board_times(path, version):
    """Times of qualified THS readings only. Discard codes, names and values."""
    if not 0<version[2]<=2_000_000:
        return ()
    packet=json.loads(path.read_bytes())
    if packet.get("source")!="sxdata_board_summary" or packet.get("schema_version")!=1:
        return ()
    stamps=[]
    for _,_,raw in quote_rows("board-live-summary",packet):
        if not isinstance(raw,str) or raw[:10]!=packet.get("trade_date"):
            continue
        try:
            value=datetime.fromisoformat(raw)
            if value.tzinfo and value.astimezone(SHANGHAI).date().isoformat()==packet["trade_date"]:
                stamps.append(value.timestamp())
        except (OSError,ValueError,OverflowError):
            continue
    return tuple(sorted(stamps))


def benchmark_checks(state, now):
    """Keep internal fetch timestamps distinct from the issuer's field dates."""
    root = state/"asset-research/valuation-history"
    out = []
    for code in ("SPX","DJI","IXIC"):
        try:
            path = root/f"check-{code}.json"
            if not 0 < path.stat().st_size < 2048:
                continue
            sample = json.loads(path.read_bytes())
            if not isinstance(sample, dict) or sample.get("code") != code or sample.get("status") not in (
                    "pending_close","reported","partial","unrecognized","not_disclosed","fetch_failed","write_failed"):
                continue
            checked = datetime.fromisoformat(sample["checked_at"])
            if not checked.tzinfo or checked.timestamp() > now+2:
                continue
            day = checked.astimezone(SHANGHAI).date().isoformat()
            cutoff = date.fromisoformat(sample["cutoff"]).isoformat()
            if sample.get("day") != day or cutoff > day:
                continue
            row = dict(code=code, status=sample["status"], checked_at=checked.isoformat(timespec="seconds"),
                       close_date=cutoff if code!="IXIC" else None)
            for key in ("pe_date","yield_date"):
                value = sample.get(key)
                if value is not None and ("2000-01-01" <= value <= cutoff) and date.fromisoformat(value).isoformat()==value:
                    row[key] = value
            out.append(row)
        except (OSError, TypeError, ValueError, KeyError, OverflowError):
            continue
    return out


def capture_status(state,now):
    """An active asset HTTP process is not proof that its sampling loop is alive."""
    fields=("intraday","boards","cleanup","watches")
    info={"state":"unknown"}
    try:
        file=state/"asset-research/capture-health.json"
        if not 0<file.stat().st_size<=8192:
            raise ValueError
        sample=json.loads(file.read_bytes())
        at=sample.get("checked_at")
        errors=sample["errors"]
        ok=sample["last_ok"]
        if (sample["schema_version"]!=1 or not isinstance(errors,dict) or not isinstance(ok,dict)
                or type(at) not in (int,float) or not 0<at<=now+2):
            raise ValueError
        failed=[k for k in fields if k in errors or ok.get(k)!=at]
        info=dict(checked_at=iso(at),failed=failed,
                  state="stale" if now-at>=90 else "partial" if failed else "ok")
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        pass
    # The second check catches a healthy loop that receives no usable input.
    # Wait three minutes after each open. Do not alarm overnight or at lunch.
    local=datetime.fromtimestamp(now,SHANGHAI)
    time_of_day=local.hour*60+local.minute
    measuring=(market_session(local)["is_trading_day"] is True and
               (573<=time_of_day<690 or 783<=time_of_day<900))
    file=state/"quote-output/board-live-summary.json"
    try:
        times=board_times(file,file_version(file))
        eligible=[stamp for stamp in times if stamp<=now]
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        eligible=[]
    if eligible:
        info.update(board_at=iso(eligible[-1]),boards=len(eligible))
    if measuring:
        info["recent_boards"]=sum(t>=now-180 for t in eligible)
    return info


def dashboard(now=None,state=STATE):
    now = time.time() if now is None else now
    state = Path(state)
    path = path_for(state)
    gate = live_gate()
    history = historical(state)
    coverage = dict(since=None,through=None,relay_since=None,minimax_since=None,window_hours=24,
                    note="最近24小时仅统计完整覆盖分钟，含零请求。盘中为交易日09:30—11:30与13:00—15:00。旧记录只保留可核实小计。")
    empty = {k:dict.fromkeys((*KEYS,"avg_requests_per_minute"),None)|{"minutes":0} for k in (*STAGES,"unknown")}
    relay = dict(periods=empty,scopes={})
    primary = dict(periods=empty,scopes={},since=None,through=None,observed=None)
    minimax = dict(periods=empty,scopes={},historical=history,observed=None,rolling={},recovery=model_recovery(state,now),
                   plan=plan_status(path.parent,now), progress=model_progress(state,iso(now)[:10]),
                   scope_labels={stage:entry[0] for stage,entry in MODEL_STAGES.items()})
    api_primary = {key:value.get("routes",{}).get("primary",0) for key,value in (gate or {}).get("apis",{}).items()
                   if value.get("routes",{}).get("primary",0)}
    primary_outcomes = {}
    last = {}
    if path.is_file():
        try:
            with closing(readonly(path)) as db:
                db.execute("BEGIN")
                relay["periods"],relay["scopes"],relay["observed"] = statistics(db,"relay",now,
                    (gate or {}).get("apis",{}))
                primary["periods"],primary["scopes"],primary["observed"] = statistics(db,"relay_primary",now,api_primary)
                relay["intraday_quality"] = intraday_quality(db,now)
                primary.update(since=iso(state_value(db,"relay_primary_since")),
                               through=iso(state_value(db,"relay_primary_through")))
                for scope,outcome,requests in db.execute("SELECT scope,outcome,requests FROM primary_outcomes"):
                    primary_outcomes.setdefault(scope,{})[outcome] = requests
                minimax["periods"],minimax["scopes"],minimax["observed"] = statistics(db,"minimax",now,
                    MODEL_STAGES)
                minimax["plan"] = plan_status(path.parent,now,db)
                window_usage(db,now,minimax["plan"])
                minimax["rolling"] = rolling_model(db,now,minimax["plan"])
                for provider,prefix in (("relay","relay"),("minimax","model")):
                    since = state_value(db,prefix+"_since")
                    through = state_value(db,prefix+"_through")
                    coverage[provider+"_since"] = iso(since)
                    (relay if provider=="relay" else minimax).update(since=iso(since),through=iso(through))
                coverage["since"] = coverage["relay_since"] or coverage["minimax_since"]
                coverage["through"] = iso(state_value(db,"relay_through") or state_value(db,"model_through"))
                last = dict(db.execute("SELECT provider,max(at) FROM last_success GROUP BY provider"))
        except (OSError,sqlite3.Error):
            coverage["note"] += " 统计库暂不可读。"
    try:
        limit = read_policy()["limit_60s"]
    except (ValueError,OSError):
        limit = None
    apis = (gate or {}).get("apis",{})
    cum = None
    if gate and gate.get("since") is not None:
        all_ok = sum(api.get("outcomes",{}).get("ok",0) for api in apis.values())
        outcomes = sum(sum(api.get("outcomes",{}).values()) for api in apis.values())
        cum = dict(since=iso(gate["since"]),requests=sum(api.get("starts",0) for api in apis.values()),
                   success=all_ok,failed=outcomes-all_ok,peak_60s=gate["peak_60s"])
    relay.update(expires_at=None,rolling_60s=gate["starts_last_60s"] if gate and gate.get("since") is not None else None,
                 limit_per_minute=limit,cumulative=cum,
                 apis={key:{**{name:value[name] for name in ("starts","legacy","outcomes","deferred","transport","routes")
                                   if name in value},
                            "periods":relay["scopes"].get(key,{}).get("periods",empty)}
                       for key,value in apis.items() if key in METERED_APIS or key=="other"})
    metered = gate is not None and gate.get("since") is not None
    primary["latency"] = latency(row.get("duration_ms") for row in (gate or {}).get("recent",())
                                 if row.get("route")=="primary")
    primary.update(cumulative={"requests":sum(api_primary.values())} if metered else None,
                   rolling_60s=sum(row.get("route")=="primary" and now-60<row["started_at"]<=now
                                   for row in gate["recent"]) if metered else None,
                   limit_per_minute=limit,
                   apis={key:{"starts":api_primary.get(key) if metered else None,
                              "outcomes":primary_outcomes.get(key),
                              "periods":primary["scopes"].get(key,{}).get("periods",empty)}
                         for key in api_primary.keys()|primary_outcomes.keys()})
    relay["recovery_runs"]=recovery_runs(state)
    relay["capture"]=capture_status(state,now)
    relay["benchmark_checks"]=benchmark_checks(state,now)
    return dict(schema_version=1,as_of=iso(now),coverage=coverage,relay=relay,primary=primary,minimax=minimax,
                collections=collection_health(state),sources=sources_for(state,gate,last,history,now))


def write_snapshot(path,data,*,as_template=False):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as stream:
        try:
            if as_template:
                stream.write(template_json(data))
            else:
                json.dump(data,stream,ensure_ascii=False,allow_nan=False,separators=(",",":"))
            stream.flush()
            os.replace(stream.name,path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def publish_sources(state,data):
    public = dict(schema_version=1,as_of=data["as_of"],
                  sources=[{k:s[k] for k in ("id","name","last_success_at","cooling_down")} for s in data["sources"]])
    write_snapshot(Path(state)/"request-usage"/"connected-sources.json",public)


def progress_counts(row,fields):
    if not isinstance(row,dict):
        raise ValueError("invalid training progress row")
    return {k:row[k] for k in fields if type(row.get(k)) is int and row[k]>=0}


def progress_stamp(value):
    if not isinstance(value,str) or not value:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("missing training progress timezone")
    return stamp.isoformat(timespec="seconds")


def public_training_progress(raw):
    if not isinstance(raw,dict) or raw.get("schema_version")!=1 or not isinstance(raw.get("days"),list):
        raise ValueError("invalid training progress")
    top = progress_counts(raw,("total_days","queried_days","audited_days","days_with_news","pending_late_checks",
                               "collected","labelled","missing_body","exhausted"))
    required = {"total_days","audited_days","collected","labelled"}
    if not required.issubset(top) or not top["total_days"] or top["total_days"]!=len(raw["days"]):
        raise ValueError("invalid training progress totals")
    begin,end = (date.fromisoformat(raw[k]).isoformat() for k in ("start_day","end_day_exclusive"))
    days = []
    for item in raw["days"]:
        row = progress_counts(item,("windows","complete_windows","incomplete_windows","limited_windows",
              "verification_retry_windows","verified_windows","collection_retry_windows","returned","audited_windows",
              "valid_rows","same_time_copies","collected","labelled","label_first_pending","label_retry_pending",
              "label_missing_body","label_review_pending","occurrences"))
        day = date.fromisoformat(item["day"]).isoformat()
        if not row.get("windows") or not begin<=day<end:
            raise ValueError("invalid training progress day")
        days.append(dict(row,day=day,updated=progress_stamp(item.get("updated"))))
    if len({row["day"] for row in days})!=len(days):
        raise ValueError("duplicate training progress day")
    result = dict(top,schema_version=1,start_day=begin,end_day_exclusive=end,days=days,
                  source="财联社快讯" if raw.get("source") in ("财联社快讯", "SXData / 财联社快讯") else "历史快讯")
    for k in ("generated_at","collection_retry_at","collection_inflight_until","label_retry_at","export_at","final_archived_at"):
        result[k] = progress_stamp(raw.get(k))
    if not result["generated_at"]:
        raise ValueError("missing training progress time")
    if raw.get("collection_inflight_day"):
        result["collection_inflight_day"] = date.fromisoformat(raw["collection_inflight_day"]).isoformat()
    if raw.get("collection_pause_reason"):
        result["collection_pause_reason"] = "rate_limited" if raw["collection_pause_reason"]=="rate_limited" else "retry"
    if raw.get("label_error"):
        result["label_error"] = "retry"
    if isinstance(raw.get("latest_collection"),dict):
        result["latest_collection"] = {"checked_at":progress_stamp(raw["latest_collection"].get("checked_at"))}
    if isinstance(raw.get("label_rate"),dict):
        rate = progress_counts(raw["label_rate"],("articles","minutes"))
        if len(rate)==2:
            result["label_rate"] = rate
    return result


def project_file(source,target,transform,previous,dependency=None,*,decoded=None):
    try:
        version = file_version(source)
    except FileNotFoundError:
        return previous
    if dependency is not None:
        version = (version,dependency)
    if version!=previous or not target.is_file():
        # A changed quotation catalog feeds three subsets in a single pass.
        # Share that decode only within this publication, never across versions.
        if decoded is None:
            packet = json.loads(source.read_bytes())
        else:
            key = (source, version)
            if key not in decoded:
                decoded.clear()
                decoded[key] = json.loads(source.read_bytes())
            packet = decoded[key]
        write_snapshot(target,transform(packet))
    return version


def publish_training_progress(state,previous=None):
    return project_file(Path(state)/"training-status/progress.json",
                        Path(state)/"request-usage/public-training-progress.json",public_training_progress,previous)


SOURCE_NAMES = {"sxdata":"行情与资讯接口","minimax":"专属模型"}


def verified_source_ids(state,previous):
    try:
        directory = json.loads((state/"request-usage/connected-sources.json").read_bytes())
        if directory.get("schema_version")!=1 or not isinstance(directory.get("sources"),list):
            return previous
        found = {row["id"] for row in directory["sources"] if isinstance(row,dict)
                 and isinstance(row.get("id"),str)}
        return tuple(key for key in SOURCE_NAMES if key in found)
    except (OSError,ValueError,AttributeError):
        return previous


def public_feed(raw,required,source_ids=None):
    if not isinstance(raw,dict) or any(not isinstance(raw.get(k),kind) for k,kind in required):
        raise ValueError("invalid public feed")
    if source_ids is not None:
        raw["sources"] = [{"id":key,"name":SOURCE_NAMES[key]} for key in source_ids]
        raw["sources_url"] = "/data/connected-sources.json"
    return remove_usage(raw)


# Fields read by the overview's quotes, daily charts, board filters and constituent table.
# Its live intraday points, events and valuation details have separate publications.
OVERVIEW_QUOTE_FIELDS = (
    "price", "change_pct", "previous_close", "pre_close", "date", "as_of", "quote_date",
    "quote_timestamp", "timestamp_quality", "provider", "amount", "volume", "volume_unit", "open", "high", "low",
)
OVERVIEW_ENTITY_FIELDS = OVERVIEW_QUOTE_FIELDS + (
    "id", "code", "ts_code", "index_code", "name", "market", "taxonomy", "level", "kind",
    "intro", "keywords", "rank_basis", "weight_pct", "market_cap", "market_cap_date",
    "upstream", "downstream", "drivers", "vendor_pe", "vendor_pb", "vendor_valuation_date",
)
OVERVIEW_BAR_FIELDS = (
    "date", "close", "value", "change_pct", "pct_chg", "previous_close", "pre_close",
    "provider", "source", "as_of", "complete", "is_complete", "kind", "frequency",
)
OVERVIEW_CLOSE_FIELDS = ("open", "high", "low", "volume", "volume_unit", "amount", "amount_unit")


def overview_fields(row, fields):
    if not isinstance(row, dict):
        raise ValueError("invalid overview record")
    return {key: row[key] for key in fields if key in row}


def overview_entity(row):
    entity = overview_fields(row, OVERVIEW_ENTITY_FIELDS)
    for key in ("daily_quote", "live_quote"):
        if isinstance(row.get(key), dict):
            entity[key] = overview_fields(row[key], OVERVIEW_QUOTE_FIELDS)
    if "history" in row:
        # This is the same provider selection used by the production dashboard's trustedDaily.
        bars = [bar for bar in row["history"] or []
                if (bar.get("provider") or bar.get("source") or row.get("provider")) == "stock_api"]
        # OHLC and raw volume are used only for the latest day's fact strip.
        entity["history"] = [overview_fields(bar, OVERVIEW_BAR_FIELDS +
                             (OVERVIEW_CLOSE_FIELDS if index >= len(bars)-2 else ()))
                             for index, bar in enumerate(bars)]
    if "market_cap_history" in row:
        entity["market_cap_history"] = [overview_fields(point, ("date", "value")) for point in row["market_cap_history"] or []]
    return entity


def public_overview(base, research):
    if base.get("schema_version", 1) != 1 or not all(isinstance(base.get(k), list) for k in ("market", "sectors")):
        raise ValueError("invalid overview source")
    result = overview_fields(base, ("schema_version", "generated_at", "data_mode", "status", "market_session",
                                    "sources", "sources_url", "notices", "unavailable_sections"))
    result["schema_version"] = 1
    entities = research.get("entities") or {}
    moneyflow = research.get("moneyflow") or {}
    flows = moneyflow.get("stocks") or {}
    for key in ("market", "sectors"):
        items = []
        for row in base[key]:
            row = {**row, **(entities.get(row.get("id")) or {})}
            item = overview_entity(row)
            if "stocks" in row:
                stocks = []
                for member in row["stocks"] or []:
                    stock = overview_entity(member)
                    flow = flows.get(member.get("ts_code"))
                    if flow:
                        stock["moneyflow"] = {**overview_fields(flow, ("net_mf_amount",)), "date": moneyflow.get("trade_date")}
                    elif isinstance(member.get("moneyflow"), dict):
                        stock["moneyflow"] = overview_fields(member["moneyflow"], ("net_mf_amount", "date"))
                    stocks.append(stock)
                item["stocks"] = stocks
            items.append(item)
        result[key] = items
    checks = research.get("data_checks")
    if checks is None:
        checks = base.get("data_checks") or []
    result["data_checks"] = [overview_fields(check, ("entity_id", "status", "field", "target_date",
                                                     "actual_date", "checked_at")) for check in checks]
    if research.get("generated_at"):
        result["research_as_of"] = research["generated_at"]
    return result


def workspace_view(overview):
    """Index charts and board constituents for first paint, without 31 unrelated series."""
    if overview.get("schema_version") != 1 or not isinstance(overview.get("market"), list):
        raise ValueError("invalid overview projection")
    def recent(board):
        out = dict(board)
        for key in ("history", "market_cap_history"):
            if key in out:
                out[key] = sorted(out[key], key=lambda row: row.get("date") or "")[-2:]
        return out
    return {**overview, "sectors": [recent(board) for board in overview["sectors"]]}


@lru_cache(maxsize=1)
def daily_version(compact,version):
    """A foreign intraday tick must not re-project the domestic workspace."""
    packet=json.loads(compact.read_bytes())
    digest=packet.get("daily_revision")
    if (packet.get("source")=="sxdata_daily" and isinstance(digest,str)
            and re.fullmatch("[0-9a-f]{64}",digest)):
        return digest


def workspace_dependency(folder,site):
    compact=folder/"public-index-market.json"
    try:
        digest=daily_version(compact,file_version(compact))
        if digest:
            return digest,file_version(site/"ths-sector-catalog.json")
    except (OSError,TypeError,ValueError,AttributeError):
        pass


def workspace_boards(overview,source,catalog,dep):
    """Pair the 31 SW level-one entries with two verified closes and introductions.

    Work on copies. A changed input, partial coverage or an old projection
    retains the regular full daily and directory reads in the browser.
    """
    view=workspace_view(overview)
    if not dep:
        return view
    try:
        revision,version=dep
        packet=json.loads(source.read_bytes())
        day=packet["trade_date"]
        if (packet.get("schema_version")!=1 or packet.get("source")!="sxdata_daily"
                or revision!=packet.get("daily_revision") or date.fromisoformat(day).isoformat()!=day):
            return view
        items=json.loads(catalog.read_bytes())["sw_items"]
        if file_version(catalog)!=version or len(items)!=31:
            return view
        meta={s["code"]:s["intro"] for s in items if s.get("kind")=="L1"}
        sectors=[s for s in view["sectors"] if s.get("taxonomy")=="SW2021" and s.get("level")=="L1"]
        if len(sectors)!=31 or len(meta)!=31 or {s["id"] for s in sectors}!=set(meta):
            return view
        prepared=[]
        for sector in sectors:
            sym=sector["id"]
            intro=meta[sym]
            if (not re.fullmatch(r"\d{6}\.SI",sym) or not isinstance(intro,str)
                    or not 1<=len(intro.strip())<=160 or (sector.get("daily_quote") or {}).get("quote_date","")>day):
                return view
            rows=packet["bars"][sym]
            dates=sorted(rows)[-2:]
            if len(dates)!=2 or dates[-1]!=day:
                return view
            bars=[]
            caps=[]
            for d in dates:
                row=rows[d]
                if (date.fromisoformat(d).isoformat()!=d or row.get("date")!=d or row.get("ts_code")!=sym
                        or row.get("provider")!="stock_api" or row.get("api")!="sw_daily"
                        or row.get("as_of")!=d+"T15:00:00+08:00" or row.get("complete") is not True
                        or not all(type(row.get(k)) in (float,int) and math.isfinite(row[k])
                                   for k in ("close","change_pct","market_cap_cny"))
                        or row["close"]<=0 or row["market_cap_cny"]<=0):
                    return view
                bars.append(overview_fields(row,OVERVIEW_BAR_FIELDS+OVERVIEW_CLOSE_FIELDS))
                caps.append(dict(date=d,value=row["market_cap_cny"]))
            prepared.append(dict(intro=intro,history=bars,market_cap_history=caps,
                daily_quote=dict(price=bars[-1]["close"],change_pct=bars[-1]["change_pct"],quote_date=day,
                                 quote_timestamp=bars[-1]["as_of"],timestamp_quality="daily_close",provider="stock_api"),
                market_cap=caps[-1]["value"],market_cap_date=day))
        for sector,delta in zip(sectors,prepared):
            sector.update(delta)
        view["sw_revision"]=revision
        view["sw_date"]=day
    except (OSError,TypeError,ValueError,KeyError,AttributeError,IndexError,OverflowError):
        return view
    return view


def workspace_liquidity(packet, prefix=("index:", "sector:")):
    """An index/sector list should not load all Chinese stock histories."""
    if packet.get("schema_version") != 1 or not isinstance(packet.get("items"), dict):
        raise ValueError("invalid liquidity projection")
    items = {key: row for key, row in packet["items"].items()
             if key.startswith(prefix) and isinstance(row, dict)}
    if not items:
        raise ValueError("empty index and sector liquidity")
    return {"schema_version": 1, "generated_at": packet.get("generated_at"), "items": items}


@lru_cache(maxsize=1)
def index_names(path, version):
    """Reuse only the public index names until the security master changes."""
    if not version:
        return None
    try:
        master = json.loads(path.read_bytes())
        rows = master.get("index")
        if master.get("schema") != 1 or not isinstance(rows, list) or not 6 <= len(rows) <= 2048:
            return None
        seen = set()
        for row in rows:
            if (not isinstance(row, list) or len(row) not in (2, 3)
                    or not all(isinstance(v, str) and 0 < len(v) <= 120 and not re.search(r"[\x00-\x1f<>]", v)
                               for v in row)
                    or not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ)|HSI|HKTECH|HKAH|DJI|SPX|IXIC", row[0])
                    or row[0] in seen):
                return None
            seen.add(row[0])
        return rows
    except (OSError, ValueError, AttributeError):
        return None


@lru_cache(maxsize=1)
def reference_rows(path, version):
    from benchmark_yields import ISSUER_CODE, reference_directory
    rows = reference_directory(path)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4096:
        raise ValueError("empty reference directory")
    seen = set()
    for row in rows:
        if (not isinstance(row,list) or len(row)!=2 or not isinstance(row[0],str)
                or not ISSUER_CODE.fullmatch(row[0]) or row[0] in seen
                or not isinstance(row[1],str) or not 1 <= len(row[1].strip()) <= 90
                or re.search(r"[\x00-\x1f<>]",row[1])):
            raise ValueError("invalid reference")
        seen.add(row[0])
    return rows


def publish_index_directory(state, previous=None):
    """Keep the extra curve catalogue off the live quote and liquidity paths."""
    directory = state/"quote-output/equities/search.json"
    db = state/"asset-research/issuer-series/benchmarks.sqlite3"
    out = state/"request-usage/public-index-directory.json"
    if not directory.is_file() or not db.is_file():
        return None
    version = file_version(directory), file_version(db)
    if version == previous and out.is_file():
        return previous
    live = index_names(directory,version[0])
    if not live:
        raise ValueError("index names unavailable")
    native = {r[0].split(".")[0] for r in live}
    references = [row for row in reference_rows(db,version[1]) if row[0][:6] not in native]
    if version != (file_version(directory), file_version(db)):
        return None
    write_snapshot(out,{"schema":1,"index":live,"reference":references})
    return version


def index_liquidity(packet, directory, version):
    compact = workspace_liquidity(packet, "index:")
    names = index_names(directory, version)
    if names:
        compact["index"] = names
    return compact


# These projections read existing public files. They never call an upstream,
# substitute a tracker or change a timestamp. Do not project over a missing file.
GLOBAL_INDICES = frozenset(("HSI", "HKTECH", "HKAH", "DJI", "SPX", "IXIC"))


def index_market(packet):
    """Keep all intraday ticks, but only the two closes needed for tile changes."""
    if (packet.get("schema_version") != 1 or packet.get("source") != "sxdata_daily"
            or not isinstance(packet.get("bars"), dict)):
        raise ValueError("invalid daily market")
    result = {"schema_version": 1, "source": packet["source"], "trade_date": packet.get("trade_date"),
              "bars": {}, "stocks": {}}
    revision = packet.get("daily_revision")
    if isinstance(revision, str) and re.fullmatch("[0-9a-f]{64}", revision):
        result["daily_revision"] = revision
    for code, rows in packet["bars"].items():
        if code not in INDICES:
            continue
        if not isinstance(rows, dict) or any(not isinstance(r, dict) or r.get("date") != d for d, r in rows.items()):
            raise ValueError("invalid index closes")
        result["bars"][code] = {d: rows[d] for d in sorted(rows)[-2:]}
    for field in ("global_indices", "global_intraday"):
        rows = packet.get(field) or {}
        if not isinstance(rows, dict):
            raise ValueError("invalid global markets")
        result[field] = {code: row for code, row in rows.items() if code in GLOBAL_INDICES}
    for code, row in result["global_indices"].items():
        history = row.get("history") if isinstance(row, dict) else None
        if not isinstance(history, list):
            raise ValueError("missing global history")
        if len(history) > 2:
            dates = [bar.get("date") if isinstance(bar, dict) else None for bar in history]
            if any(not isinstance(d, str) for d in dates) or dates != sorted(set(dates)):
                raise ValueError("invalid global close sequence")
            result["global_indices"][code] = {**row, "history": history[-2:]}
            result["tile_history"] = True
    if not result["bars"] and not result["global_indices"]:
        raise ValueError("empty index market")
    return result


def index_recovery(packet):
    """Both sessions need the actual observations as well as recovered minutes."""
    if packet.get("schema_version") != 1 or packet.get("source") != "sxdata_minute_recovery":
        raise ValueError("invalid recovery")

    def session(body):
        day = body.get("trade_date")
        if not isinstance(day, str) or not isinstance(body.get("series"), dict):
            raise ValueError("missing recovery session")
        result = {"trade_date": day}
        for field in ("series", "recovered"):
            source = body.get(field, {})
            if not isinstance(source, dict):
                raise ValueError("invalid minute series")
            result[field] = {code: rows for code, rows in source.items() if code in INDICES}
        origins = body.get("supplement_sources")
        if isinstance(origins, dict):
            for code, rows in result["series"].items():
                if not isinstance(origins.get(code), dict) or not isinstance(rows, list):
                    continue
                labels = {r[0][:16] for r in rows if isinstance(r,list) and len(r)==2
                          and isinstance(r[0],str) and r[0].startswith(day+"T")}
                known = {k:"tencent" for k in sorted(labels) if origins[code].get(k)=="tencent"}
                if known:
                    result.setdefault("supplement_sources", {})[code] = known
        return result

    result = {k: packet[k] for k in ("schema_version", "source", "generated_at", "last_sample") if k in packet}
    result.update(session(packet))
    if packet.get("previous_session") is not None:
        result["previous_session"] = session(packet["previous_session"])
    return result


def index_valuations(packet):
    """Project the index rows from the exact catalog used by the valuation screen."""
    if packet.get("schema_version") != 1 or not isinstance(packet.get("items"), list):
        raise ValueError("invalid valuation catalog")
    items = []
    for row in packet["items"]:
        if row.get("kind") != "index":
            continue
        code = row.get("code")
        if not isinstance(code, str) or not isinstance(row.get("metrics"), dict):
            raise ValueError("invalid index valuation")
        items.append({k: row[k] for k in ("kind", "code", "name", "taxonomy", "as_of", "metrics") if k in row})
    if not items:
        raise ValueError("empty index valuations")
    return {"schema_version": 1, "generated_at": packet.get("generated_at"), "items": items}


def valuation_screen(packet, kind):
    """Only public filter inputs. Keep even empty instruments in the denominator."""
    if kind not in ("sector", "stock", "fund") or packet.get("schema_version") != 1 or not isinstance(packet.get("items"), list):
        raise ValueError("invalid valuation screen")
    rows = []
    for item in packet["items"]:
        if item.get("kind") != kind:
            continue
        if not isinstance(item.get("code"), str) or not isinstance(item.get("metrics"), dict):
            raise ValueError("invalid valuation row")
        metrics = {}
        for name, metric in item["metrics"].items():
            # Unit NAV isn't a cross-sectional filter. Preserve zero and
            # incomparable observations separately for the disclosure count.
            if name == "unit_nav" or metric.get("value") is None:
                continue
            cell = [metric["value"], metric.get("percentile")]
            different = metric.get("as_of") and metric["as_of"] != item.get("as_of")
            if different or metric.get("cross_section_comparable") is False:
                cell.append(metric.get("as_of"))
            if metric.get("cross_section_comparable") is False:
                cell.append(False)
            metrics[name] = cell
        rows.append([item["code"], item.get("name"), item.get("taxonomy"), item.get("as_of"), metrics])
    if not rows:
        raise ValueError("empty valuation screen")
    return {"schema_version": 1, "kind": kind, "generated_at": packet.get("generated_at"),
            "as_of": packet.get("as_of"), "rows": rows}


def primary_screen(screen, kind):
    """First metric over the full universe, with exact filter choices and denominators."""
    if kind not in ("fund","stock") or screen.get("schema_version") != 1 or screen.get("kind") != kind:
        raise ValueError("invalid screen subset")
    primary = "premium_pct" if kind == "fund" else "pe_ttm"
    choices = {}
    rows = []
    facts = []
    for position,(code,name,tax,day,metrics) in enumerate(screen["rows"]):
        group = tax or (("场外公募" if code.endswith(".OF") else "场内基金") if kind == "fund" else "股票")
        summary = choices.setdefault(group, {"total":0, "metrics":set()})
        summary["total"] += 1
        summary["metrics"].update(k for k,m in metrics.items() if len(m)<4 or m[3] is not False)
        if primary in metrics:
            rows.append([code,name,tax,day,{primary:metrics[primary]}])
            if "facts" in screen:
                facts.append(screen["facts"][position])
    if not rows:
        raise ValueError("missing primary valuation")
    groups = [[k,v["total"],sorted(v["metrics"])] for k,v in sorted(choices.items())]
    # Never transfer the full 28k-row reference table on first paint.
    result = {**screen, "primary":primary, "groups":groups, "rows":rows}
    if facts:
        result["facts"] = facts
    return result


def live_health(state):
    """Build the public health snapshot from current collector state, not a stale file."""
    now = shanghai_now()
    session = market_session(now) or {}
    gate = live_gate() or {}
    endpoints = {}
    for api, row in (gate.get("apis") or {}).items():
        if not isinstance(row, dict):
            continue
        cooldown, _gap, reason = gate_state(api)
        success = row.get("last_success_at")
        endpoints[api] = {
            "status": "cooldown" if cooldown else "ready",
            "error_code": reason if cooldown else None,
            "last_success": iso(success) if type(success) in (int, float) and 0 < success <= now.timestamp() else None,
            "starts": row.get("starts", 0),
            "outcomes": row.get("outcomes", {}),
            "deferred": row.get("deferred", {}),
        }
    try:
        directory = json.loads((state / "request-usage/connected-sources.json").read_bytes())
        sources = directory.get("sources", []) if directory.get("schema_version") == 1 else []
    except (OSError, ValueError, AttributeError):
        sources = []
    payload = {
        "schema_version": 1,
        "generated_at": now.isoformat(timespec="seconds"),
        "status": "ready" if gate else "pending",
        "market_session": session,
        "target_trade_date": session.get("target_date"),
        "cooldown_until": None,
        "endpoints": endpoints,
        "sources": sources,
        "classification": {"note": "由云端采集器实时汇总，非历史静态快照"},
        "shared_gate": {
            "limit_60s": gate.get("limit_60s"),
            "starts_last_60s": gate.get("starts_last_60s"),
            "peak_60s": gate.get("peak_60s"),
            "recent_rt_429": len(gate.get("recent_rt_429", [])),
        },
    }
    try:
        from recovery_priority import GapLedger
        payload["recovery_priority"] = GapLedger(state=state).summary()
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        payload["recovery_priority"] = None
        print("recovery priority unavailable:", type(error).__name__, str(error),
              file=sys.stderr, flush=True)
    return remove_usage(payload)


def template_json(data):
    # HTML parses character references and closing tags even inside a template.
    # JSON escapes preserve the original text after JSON.parse without markup.
    encoded=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return encoded.replace("&","\\u0026").replace("<","\\u003c").replace(">","\\u003e")


OPENING_CARDS = {
    "economic-calendar": ("economicCalendar","official_economic_calendar",23000),
    "market-reading": ("marketReading","minimax_market_reading",14000),
    "weekend-brief": ("weekendBrief","weekend_market_brief",8500),
}


def opening_card(name,raw,today):
    """Use the same dated public packets as the full dashboard. Drop worker metadata."""
    key,source,limit=OPENING_CARDS[name]
    if (not isinstance(raw,dict) or raw.get("schema_version")!=1 or raw.get("source")!=source):
        return None
    if key=="economicCalendar":
        data=current_calendar(raw,today[:7])
        if data["month"]!=today[:7] or data["schedule_day"]>today:
            return None
    elif key=="weekendBrief":
        fields=("week_start","week_end","market_through","next_trade_day","generated_at","sections")
        if not raw["market_through"]<=today<=raw["next_trade_day"]:
            return None
        data={field:raw[field] for field in fields}
        stamps=raw.get("section_times")
        if isinstance(stamps,dict):
            older={k:stamps[k] for k in ("week_news","market") if isinstance(stamps.get(k),str)
                   and 16<=len(stamps[k])<=40 and stamps[k]<raw["generated_at"]}
            if older:
                data["section_times"]=older
        if isinstance(raw.get("activity"),dict):
            data["activity"]=raw["activity"]
            if len(template_json(data).encode())+100>limit:
                data.pop("activity")
    else:
        if raw["trade_date"]!=today:
            return None
        fields=("trade_date","status","last_slot","last_trade_reading","recent_close","signals","close_facts","regime",
                "triggers","news","summary","announcements","as_of","generated_at","released_indicators")
        data={field:raw[field] for field in fields if field in raw}
    payload=remove_usage({**data,"source":source,"schema_version":1})
    if key=="marketReading" and "regime" in payload:
        # An optional, bounded comparison must not displace the signal card.
        # The original byte budget for the rest of the payload is unchanged.
        extra=len(template_json(payload["regime"]).encode())
        if extra<=4000:
            limit+=extra+10
        else:
            payload.pop("regime")
    if len(template_json(payload).encode())<=limit:
        return key,payload
    return None


def opening_parts(snapshot):
    """Streaming order matters. Quotes are usable before the heavier optional packets arrive."""
    revision = sha256(template_json(snapshot).encode()).hexdigest()[:24]
    core = {k:v for k,v in snapshot.items() if k not in ("quick", "cards")}
    core["revision"] = revision
    extra = {"source":"market_extra", "schema_version":1, "revision":revision,
             "day":snapshot["day"], "issued_at":snapshot["issued_at"]}
    facts = snapshot.get("quick") or {}
    if facts:
        core["quick"] = {k:v for k,v in facts.items() if k in ("date","metrics")}
        extra["quick"] = {k:v for k,v in facts.items() if k not in ("date","metrics")}
    if snapshot.get("cards"):
        extra["cards"] = snapshot["cards"]
    return core, extra


def publish_opening(state, previous=None):
    """Only serialize when an input changes. Nginx inserts this as inert, escaped JSON."""
    paths = {name:state/"quote-output"/(name+".json") for name in (*OPENING_FILES,*OPENING_CARDS)}
    current = shanghai_now()
    settled = settled_session(current)
    # Recheck exchange closes after hours only. A stale intraday publication
    # must not become fresh again when a non-quote feed or the clock changes.
    version = (current.date(),settled,int(current.timestamp()//600) if settled else None,
               *(file_version(p) if p.is_file() else None for p in paths.values()))
    destination = state/"request-usage"/"public-market-opening.json"
    primary = destination.with_name("public-market-core.json")
    appendix = destination.with_name("public-market-extra.json")
    if version==previous and all(p.is_file() for p in (primary, appendix, destination)):
        return version
    feeds = {}
    extras = {}
    for name,p in paths.items():
        if not p.is_file():
            continue
        try:
            packet=json.loads(p.read_bytes())
            if name in OPENING_CARDS:
                card=opening_card(name,packet,current.date().isoformat())
                if card:
                    extras[card[0]]=card[1]
            elif isinstance(packet,dict):
                feeds[name]=packet
        except (ValueError,OSError,TypeError,AttributeError,KeyError,OverflowError,RecursionError):
            if name not in OPENING_CARDS and name not in {"market-fundamentals","etf-share-moves"}:
                raise
    if not feeds.get("live-quotes") and not feeds.get("daily-market"):
        return previous
    data = market_opening(feeds,current)
    if not settled and data.get("session")!="closed":
        observed=max((q.get("quote_timestamp","") for q in data["market"]),default="")
        if observed and observed[:10]==data["day"]:
            data["issued_at"]=min(observed,data["issued_at"])
    try:
        facts=published_facts(feeds,current,state/"asset-research/research.sqlite3")
        size=len(json.dumps({**data,"quick":facts},ensure_ascii=False,allow_nan=False,separators=(",",":")).encode())
        if size>93000:
            facts.pop("closes",None)
        if facts and len(json.dumps(facts,ensure_ascii=False).encode())<38000:
            data["quick"]=facts
    except (AttributeError,KeyError,ValueError,TypeError,OSError):
        # Failure of an optional shortcut must not take the main chart down.
        pass
    # Only allow fragments that cannot end a template, cause entity expansion or become SSI.
    body = json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    if len(body.encode()) > 96000 or any(c in body for c in "<>&"):
        raise ValueError("invalid opening snapshot")
    # The chart is mandatory. Cards that do not fit use their normal endpoints.
    used=len(body.encode())+32
    for key,packet in extras.items():
        size=len(template_json({key:packet}).encode())
        if used+size<=96000:
            data.setdefault("cards",{})[key]=packet
            used+=size
    # Each replacement is atomic. If a read straddles an update, the client
    # rejects the mismatched appendix and reloads those optional feeds only.
    core, extra = opening_parts(data)
    write_snapshot(appendix,extra,as_template=True)
    write_snapshot(primary,core,as_template=True)
    # Retain the previous single-packet format for older deployments.
    write_snapshot(destination,data,as_template=True)
    return version



def current_calendar(raw,display_month=None):
    """Keep the active Shanghai month, including the original release values and references."""
    if not (isinstance(raw,dict) and raw.get("source")=="official_economic_calendar"
            and raw.get("schema_version")==1 and isinstance(raw.get("events"),list)
            and isinstance(raw.get("analysis"),dict) and isinstance(raw.get("indicators"),dict)):
        raise ValueError("invalid calendar source")
    # The calendar is already populated for the next month before midnight.
    # A rollover is a view change only. Do not redate the source, claim a
    # new release, or promote an arbitrary old schedule to a current one.
    issued = date.fromisoformat(raw["schedule_day"])
    month = issued.isoformat()[:7]
    if display_month and month!=display_month and issued<date.max and (
            issued+timedelta(days=1)).isoformat()[:7]==display_month:
        month = display_month
    events = []
    for row in raw["events"]:
        stamp = datetime.fromisoformat(row["at"].replace("Z","+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("ambiguous calendar release time")
        if stamp.astimezone(SHANGHAI).strftime("%Y-%m")==month:
            events.append({k:row[k] for k in ("at","indicator","period","source_url","release_url","release_data",
                                               "release_levels","release_analysis") if k in row})
    codes = {row["indicator"] for row in events}
    return dict(schema_version=1,source=raw["source"],schedule_day=raw["schedule_day"],updated_at=raw["updated_at"],
                month=month,events=events,indicators={k:v for k,v in raw["indicators"].items() if k in codes},
                analysis={k:v for k,v in raw["analysis"].items() if k in codes})


def publish_feeds(state,versions,site=Path("/srv/ashare-radar-preview/public/data"),strict=False):
    # Current provider status and timestamps live in the small source directory.
    # A new success timestamp must not invalidate the large market snapshot.
    verified = verified_source_ids(state,versions.get("verified_source_ids",()))
    versions["verified_source_ids"] = verified
    feeds = (("training-progress",state/"training-status/progress.json",public_training_progress),
             ("news",state/"news-output/news.json",(("articles",list),("news_digest",dict))),
             ("research",state/"research-output/research.json",(("entities",dict),)),
             ("view",site/"view.json",(("market",list),("sectors",list))))
    failed = []
    for name,source,transform in feeds:
        try:
            target = state/"request-usage"/("public-"+name+".json")
            source_ids = verified if name == "view" else None
            project = transform if callable(transform) else lambda raw: public_feed(raw,transform,source_ids)
            versions[name] = project_file(source,target,project,versions.get(name),source_ids)
            if strict and versions[name] is None:
                failed.append(name)
        except (OSError,ValueError,TypeError,KeyError):
            failed.append(name)
            print("public snapshot unavailable:",name,file=sys.stderr,flush=True)
    try:
        folder = state / "request-usage"
        research_path = folder / "public-research.json"
        research_version = file_version(research_path) if research_path.is_file() else None
        def overview(raw):
            research = json.loads(research_path.read_bytes()) if research_version else {}
            return public_overview(raw, research)
        versions["overview-view"] = project_file(folder / "public-view.json", folder / "public-overview-view.json",
                                                  overview, versions.get("overview-view"), research_version)
        if strict and versions["overview-view"] is None:
            failed.append("overview-view")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        failed.append("overview-view")
        print("public snapshot unavailable: overview-view", file=sys.stderr, flush=True)
    # Only re-read on file changes. Failure leaves the last atomic snapshot in
    # place and cannot prevent the other collectors or metering from publishing.
    directory = state / "quote-output/equities/search.json"
    try:
        revision = file_version(directory)
    except OSError:
        revision = None
    catalog = state / "quote-output/valuation-history/catalog.json"
    funds = state / "request-usage/public-fund-screen.json"
    decoded = {}
    calendar_month = shanghai_now().date().isoformat()[:7]
    for name, source, project in (
        ("index-market", state/"quote-output/daily-market.json", index_market),
        ("economic-calendar-current", state/"quote-output/economic-calendar.json",
         lambda raw: current_calendar(raw,calendar_month)),

        ("workspace-liquidity", state/"quote-output/valuation-history/liquidity.json", workspace_liquidity),
        ("index-recovery", state/"quote-output/minute-recovery.json", index_recovery),
        ("index-valuations", catalog, index_valuations),
        ("sector-valuations", catalog, lambda raw: valuation_screen(raw, "sector")),
        ("stock-valuations", catalog, lambda raw: valuation_screen(raw, "stock")),
        ("fund-screen", state/"quote-output/fund-valuations/catalog.json",
         lambda raw: fund_filters.attributes(state,valuation_screen(raw,"fund"),raw)),
        ("stock-primary", state/"request-usage/public-stock-valuations.json", lambda raw: primary_screen(raw, "stock")),
        ("fund-primary", funds, lambda raw: primary_screen(raw, "fund")),
        ("fund-presets", funds, fund_filters.presets),
        ("index-liquidity", state/"quote-output/valuation-history/liquidity.json",
         lambda raw: index_liquidity(raw, directory, revision)),
    ):
        try:
            if source not in (catalog,funds):
                decoded.clear()
            versions[name] = project_file(source, state/"request-usage"/("public-"+name+".json"),
                                          project, versions.get(name), revision if name=="index-liquidity" else
                                          calendar_month if name=="economic-calendar-current" else
                                          fund_filters.versions(state) if name=="fund-screen" else None,
                                          decoded=decoded if source in (catalog,funds) else None)
            if strict and source.exists() and versions[name] is None:
                failed.append(name)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            failed.append(name)
            print("public snapshot unavailable:", name, file=sys.stderr, flush=True)
    try:
        folder=state/"request-usage"
        dep=workspace_dependency(folder,site)
        versions["workspace-view"]=project_file(folder/"public-overview-view.json",folder/"public-workspace-view.json",
            lambda base: workspace_boards(base,state/"quote-output/daily-market.json",site/"ths-sector-catalog.json",dep),
            versions.get("workspace-view"),dep)
        if strict and (folder/"public-overview-view.json").exists() and versions["workspace-view"] is None:
            failed.append("workspace-view")
    except (OSError,TypeError,ValueError,KeyError,AttributeError):
        failed.append("workspace-view")
        print("public snapshot unavailable: workspace-view",file=sys.stderr,flush=True)
    try:
        versions["market-opening"] = publish_opening(state,versions.get("market-opening"))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
        # The browser can still use the normal independently refreshed feeds.
        print("public snapshot unavailable: market-opening",file=sys.stderr,flush=True)
    try:
        write_snapshot(state/"request-usage/public-health.json",live_health(state))
        versions["health"] = "live"
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        failed.append("health")
        print("public snapshot unavailable: health",file=sys.stderr,flush=True)
    try:
        versions["index-directory"] = publish_index_directory(state,versions.get("index-directory"))
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,AttributeError,zlib.error):
        print("public snapshot unavailable: index-directory", file=sys.stderr, flush=True)
    if strict and failed:
        raise RuntimeError("public snapshots unavailable: "+", ".join(failed))


def projection_delay(started_at, elapsed):
    """Keep one publisher on its ten-second cadence, clear of the minute handoff.

    The overseas collector starts at :30 with up to five seconds of timer
    slack. Overview readers begin at :40. Keep one existing pass between
    them, even after a restart or a clock adjustment. Only nudge a second
    per pass, tolerate normal jitter and never run a catch-up loop.
    """
    phase = started_at % 10
    correction = (6.6 - phase + 5) % 10 - 5
    if abs(correction) < .2:
        correction = 0
    return max(2., 10. + max(-1., min(1., correction)) - elapsed)


def update_coverage(state,now,prior=None):
    """Use the existing publisher tick. A changed receipt need not wait a full minute."""
    import collection_coverage
    paths=(state/"asset-research/minute-books/catchup.json",
           state/"asset-research/stock-minute-recovery-report.json",
           state/"relay/capital-flows/stock-history/public.json")
    fingerprint=tuple(file_version(p) if p.is_file() else None for p in paths)
    if prior and prior[0]==fingerprint and 0<=now-prior[1]<60:
        return prior
    collection_coverage.publish(state,write_snapshot,datetime.fromtimestamp(now,SHANGHAI))
    return fingerprint,now


def main():
    state = STATE
    coverage_version = None
    os.environ.setdefault("RADAR_SERVICE_GATE_FILE",str(state/"relay/rate-gate.json"))
    path = path_for(state)
    next_publish = 0
    versions = {}
    if sys.argv[1:]==["--publish-public"]:
        publish_feeds(state,versions,strict=True)
        return
    watchdog = Watchdog()
    freshness = FeedFreshness(state)
    cadence = Cadence(state/"request-usage/quote-histograms.json")
    while True:
        tick = time.monotonic()
        started_at = time.time()
        publish_feeds(state,versions)
        try:
            now = time.time()
            sample(path,live_gate(),now)
            data = dashboard(now,state)
            try:
                data["relay"]["freshness"] = freshness.scan(datetime.fromtimestamp(now,SHANGHAI))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                print("feed freshness scan unavailable",file=sys.stderr,flush=True)
            # Scan only published files, including qualified THS component samples.
            data["relay"]["publication_timing"] = cadence.scan(state/"quote-output",time.time())
            write_snapshot(state/"request-usage/admin-dashboard.json",data)
            if not cadence.save(write_snapshot):
                print("quote histogram save failed",file=sys.stderr,flush=True)
            if now >= next_publish:
                publish_sources(state,data)
                if not publish_interest(state,now,write_snapshot):
                    print("private document priorities unavailable",file=sys.stderr,flush=True)
                next_publish = now+60
            try:
                coverage_version = update_coverage(state,now,coverage_version)
            except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
                print("aggregate coverage deferred",file=sys.stderr,flush=True)
        except (OSError,ValueError,sqlite3.Error,TypeError,KeyError):
            print("request usage snapshot unavailable",file=sys.stderr,flush=True)
        watchdog.tick()
        time.sleep(projection_delay(started_at, time.monotonic()-tick))


if __name__=="__main__":
    main()
