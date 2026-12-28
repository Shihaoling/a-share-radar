"""Private, bounded observations of the news pipeline.

The clock starts when a valid provider response is received. A candidate
rejected for duplication is not a stalled publication. Receipt time includes
upstream visibility lag and time until the next poll, not just HTTP time.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import math
from pathlib import Path
import sqlite3
from statistics import median

from pipeline.calendar import SHANGHAI, is_trading_day
from public_snapshot_db import file_version, snapshot_query

SOURCES = {"stock_api:cls": "财联社", "stock_api:10jqka": "同花顺",
           "stock_api:wallstreetcn": "华尔街见闻", "stock_api:sina": "新浪",
           "stock_api:major_news": "要闻"}
SESSIONS = ("trading", "weekend", "off_hours")
OBSERVATION_DAYS = 4


def observation_window(day):
    """Receipt time in Beijing. Publication dates can be several days earlier."""
    end = datetime.combine(day + timedelta(days=1), time(), SHANGHAI)
    return (end - timedelta(days=OBSERVATION_DAYS)).timestamp(), end.timestamp()


SCHEMA = """
    CREATE TABLE IF NOT EXISTS news_rounds(
        source TEXT NOT NULL, checked INTEGER NOT NULL, returned REAL NOT NULL,
        valid INTEGER NOT NULL, added INTEGER NOT NULL,
        PRIMARY KEY(source,checked)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS news_waiting_delivery(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, first REAL NOT NULL,
        touched REAL NOT NULL, rounds INTEGER NOT NULL) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS news_digest_cost(
        day TEXT NOT NULL, stamp TEXT NOT NULL, fresh INTEGER NOT NULL,
        original_chars INTEGER NOT NULL, sent_chars INTEGER NOT NULL,
        news_refs INTEGER NOT NULL, policy_refs INTEGER NOT NULL,
        major INTEGER NOT NULL, PRIMARY KEY(day,stamp)) WITHOUT ROWID;
"""


def _timestamp(t):
    return type(t) in (int,float) and 0<t<4102444800


def round_completed(db, channel, now, returned, valid, added, waiting=()):
    """Count one successful, current poll. A failed/backfill poll cannot raise an alert.

    Only unique candidates that cleared relevance and duplicate screening,
    but ran out of editorial places, are tracked before admission. A matched
    story entering the library is then measured against file publication.
    """
    source="stock_api:"+channel
    start=int(now.timestamp())
    if source not in SOURCES or not _timestamp(returned) or not 0<=returned-start<=600:
        return
    if not db.execute("INSERT OR IGNORE INTO news_rounds VALUES(?,?,?,?,?)",
                      (source,start,returned,valid,added)).rowcount:
        return
    limit=start-8*86400
    db.execute("DELETE FROM news_rounds WHERE checked<?",(limit,))
    db.execute("DELETE FROM news_waiting_delivery WHERE touched<?",(limit,))
    latest=db.execute("SELECT max(checked) FROM news_rounds WHERE source=?",(source,)).fetchone()[0]
    if latest!=start:
        return
    prior={ident:(first,n) for ident,first,n in db.execute(
        "SELECT id,first,rounds FROM news_waiting_delivery WHERE source=?",(source,))}
    db.execute("DELETE FROM news_waiting_delivery WHERE source=?",(source,))
    for item in waiting:
        ident=item.get("id")
        if item.get("source_id")!=source or not ident:
            continue
        first,n=prior.get(ident,(returned,0))
        db.execute("""INSERT OR IGNORE INTO news_waiting_delivery(id,source,first,touched,rounds)
            SELECT ?,?,?,?,? FROM news_delivery WHERE id=? AND source=? AND admitted IS NULL AND lane='live'""",
            (ident,source,first,returned,n+1,ident,source))


def note_digest(db, day, stamp, fresh, before, after, news_refs, policy_refs, major):
    """Store packet lengths and counts, never prompts, model text or credentials."""
    oldest=(date.fromisoformat(stamp[:10])-timedelta(days=8)).isoformat()
    db.execute("DELETE FROM news_digest_cost WHERE stamp<?",(oldest,))
    db.execute("INSERT OR IGNORE INTO news_digest_cost VALUES(?,?,?,?,?,?,?,?)",
               (day,stamp,fresh,before,after,news_refs,policy_refs,major))


def _session(epoch):
    at=datetime.fromtimestamp(epoch,SHANGHAI)
    if at.weekday()>=5:
        return "weekend"
    if ((time(9,30)<=at.time()<time(11,30) or time(13)<=at.time()<time(15)) and
            is_trading_day(at.date()) is True):
        return "trading"
    return "off_hours"


def _distribution(values):
    if not values:
        return dict(n=0,median=None,p90=None)
    ordered=sorted(values)
    return dict(n=len(values),median=round(median(ordered),3),p90=round(ordered[math.ceil(.9*len(ordered))-1],3))


def _empty():
    return dict(polls=0,candidates=0,admitted=0,projected=0,included=0,arrival=[],admission=[],file=[],digest=[])


def _read(path, sql, params):
    try:
        return snapshot_query(path,sql,params,many=True)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise


@lru_cache(maxsize=4)
def _snapshot(path, day, main, wal):
    period=observation_window(date.fromisoformat(day))
    buckets=defaultdict(_empty)
    polls=defaultdict(list)
    for source,checked,returned in _read(path,"""SELECT source,checked,returned FROM news_rounds
             WHERE returned>=? AND returned<? ORDER BY checked""",period):
        if source in SOURCES and _timestamp(checked) and _timestamp(returned) and 0<=returned-checked<=600:
            buckets[source,_session(returned)]["polls"]+=1
            polls[source].append(checked)
    alert=defaultdict(list)
    for source,first,cycles in _read(path,"""SELECT w.source,w.first,w.rounds FROM news_waiting_delivery w
        JOIN news_delivery d ON d.id=w.id AND d.source=w.source WHERE w.touched>=? AND w.touched<?
        AND w.rounds>=2 AND d.admitted IS NULL AND d.lane='live'""",period):
        if source in SOURCES and _timestamp(first) and type(cycles) is int and cycles>=2:
            alert[source,"queue"].append((first,cycles))
    rows=_read(path,"""SELECT source,released,returned,admitted,projected,included FROM news_delivery
                          WHERE lane='live' AND returned>=? AND returned<?""",period)
    for source,origin,returned,admitted,projected,included in rows:
        if source not in SOURCES or not _timestamp(returned) or not _timestamp(origin) or origin>returned:
            continue
        bucket=buckets[source,_session(returned)]
        bucket["candidates"]+=1
        if not _timestamp(admitted) or admitted<returned or admitted>=period[1]:
            continue
        bucket["admitted"]+=1
        bucket["arrival"].append(returned-origin)
        bucket["admission"].append(admitted-returned)
        if _timestamp(projected) and admitted<=projected<period[1]:
            bucket["file"].append(projected-admitted)
            bucket["projected"]+=1
        elif projected is None:
            # The poll that just admitted the item cannot count against it.
            attempts=len(polls[source])-bisect_right(polls[source],admitted)
            if attempts>=2:
                alert[source,"file"].append((returned,attempts))
        if _timestamp(included) and admitted<=included<period[1]:
            bucket["digest"].append(included-admitted)
            bucket["included"]+=1
    result=[]
    for source in SOURCES:
        for session in SESSIONS:
            stats=buckets.get((source,session))
            if stats:
                result.append(dict(source=SOURCES[source],session=session,
                    **{k:_distribution(v) if isinstance(v,list) else (v or None) if k=="polls" else v
                       for k,v in stats.items()}))
    alarms=[dict(source=SOURCES[source],kind=kind,pending=len(observations),
                 oldest=datetime.fromtimestamp(min(t for t,_ in observations),SHANGHAI).isoformat(timespec="seconds"),
                 rounds=max(n for _,n in observations)) for (source,kind),observations in sorted(alert.items())]
    data=dict(days=OBSERVATION_DAYS,through=day,by_session=result,alerts=alarms)
    stats=_read(path,"""SELECT count(*),sum(fresh),sum(original_chars),sum(sent_chars),
                  sum(news_refs),sum(policy_refs),sum(major) FROM news_digest_cost WHERE day=?""",(day,))
    if stats and stats[0][0] and all(type(v) is int and 0<=v<=1000000000 for v in stats[0]):
        data["brief"]=dict(zip(("updates","fresh","before_chars","sent_chars","news_refs",
                               "policy_refs","major"),stats[0]))
    return data if result or alarms or data.get("brief") else {}


def delivery_summary(state, day):
    """Read-only, admin-only. Missing files and pre-upgrade DBs have no synthetic zeroes."""
    path=Path(state)/"news/news.sqlite3"
    try:
        try:
            wal=file_version(Path(str(path)+"-wal"))
        except FileNotFoundError:
            wal=None
        return _snapshot(path,date.fromisoformat(day).isoformat(),file_version(path),wal)
    except (OSError,sqlite3.Error,ValueError,TypeError,OverflowError):
        return {}
