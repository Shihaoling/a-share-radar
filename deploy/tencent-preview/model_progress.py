"""Admin-only, read-only counts. Never include documents, IDs or model text."""
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
from statistics import median

from public_snapshot_db import file_version, snapshot_query


def _day(value):
    return date.fromisoformat(value).isoformat()


def _number(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        return None
    return value


_SHANGHAI = timezone(timedelta(hours=8))
_CHANNELS = {"stock_api:cls": "财联社", "stock_api:10jqka": "同花顺",
             "stock_api:wallstreetcn": "华尔街见闻", "stock_api:sina": "新浪"}


@lru_cache(maxsize=4)
def _delays(path, day, version, wal_version):
    """Measure observed first receipt, not HTTP latency or model completion.

    A WAL update can precede a main-file checkpoint. Cache by both identities,
    and discard individual rows without an original timestamp or timezone.
    """
    rows = snapshot_query(path, """
        SELECT json_extract(payload,'$.source_id'),json_extract(payload,'$.published_at'),
               json_extract(payload,'$.first_seen_at')
        FROM articles WHERE day=? AND json_valid(payload)""", (day,), many=True)
    by_channel = {}
    for source, published, seen in rows:
        if source not in _CHANNELS:
            continue
        samples = by_channel.setdefault(source, [])
        try:
            origin, arrival = datetime.fromisoformat(published), datetime.fromisoformat(seen)
            if not origin.tzinfo or not arrival.tzinfo or arrival < origin:
                continue
            origin, arrival = origin.astimezone(_SHANGHAI), arrival.astimezone(_SHANGHAI)
            if origin.date().isoformat() != day:
                continue
            samples.append((origin, arrival, (arrival-origin).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            continue
    result = []
    for source, name in _CHANNELS.items():
        if not (samples := by_channel.get(source)):
            continue
        # Keep a matched pair for the most recently published item. A late
        # backfill of an older item must not distort this pair.
        origin, arrival, latest = max(samples)
        delays = sorted(row[2] for row in samples)
        result.append(dict(source=name, samples=len(delays),
                           published=origin.isoformat(timespec="seconds"),
                           received=arrival.isoformat(timespec="seconds"), latest=round(latest),
                           median=round(median(delays)), p90=round(delays[(9*len(delays)-1)//10])))
    return result


def _news_delays(state, day):
    path = state/"news/news.sqlite3"
    try:
        wal = file_version(Path(str(path)+"-wal"))
    except FileNotFoundError:
        wal = None
    return _delays(path, day, file_version(path), wal)


def _news_polls(state, day):
    """Last actual provider check, separate from the latest admitted story."""
    rows = dict(snapshot_query(state/"news/news.sqlite3",
        "SELECT key,value FROM checkpoints WHERE key IN (?,?,?,?)",
        tuple("poll_receipt:"+source.split(":")[1] for source in _CHANNELS),many=True))
    result = []
    for channel, name in _CHANNELS.items():
        try:
            value = json.loads(rows["poll_receipt:"+channel.split(":")[1]])
            stamp = datetime.fromisoformat(value["checked"])
            if not stamp.tzinfo or stamp.astimezone(_SHANGHAI).date().isoformat()!=day:
                continue
            status = value["state"]
            valid = _number(value["valid"], 100000)
            if status not in ("ok", "partial", "error") or valid is None:
                continue
            added = _number(value["added"],valid)
            if added is None:
                continue
            latest = datetime.fromisoformat(value["latest"]) if valid else None
            if latest and (not latest.tzinfo or latest > stamp):
                continue
            result.append(dict(source=name, checked=stamp.astimezone(_SHANGHAI).isoformat(timespec="seconds"),
                               valid=valid, added=added, state=status,
                               latest=latest.astimezone(_SHANGHAI).isoformat(timespec="seconds") if latest else None))
        except (KeyError, ValueError, OverflowError, TypeError, RecursionError):
            continue
    return result


def _delivery(state, day):
    """Only real, paired timestamps. Do not expose story identifiers or text."""
    rows=snapshot_query(state/"news/news.sqlite3","""SELECT source,lane,released,returned,admitted,projected,included
          FROM news_delivery WHERE day=? AND admitted IS NOT NULL""",(day,),many=True)
    samples={}
    def valid(value):
        return type(value) in (int,float) and 0<value<4102444800
    for src,lane,origin,seen,added,written,digest in rows:
        if src not in _CHANNELS or lane not in ("live","repair") or not all(map(valid,(origin,seen,added))):
            continue
        if not origin<=seen<=added or datetime.fromtimestamp(origin,_SHANGHAI).date().isoformat()!=day:
            continue
        sample=samples.setdefault((src,lane),{key:[] for key in ("arrival","admission","file","digest")})
        sample["arrival"].append(seen-origin)
        sample["admission"].append(added-seen)
        if valid(written) and written>=added:
            sample["file"].append(written-added)
        if valid(digest) and digest>=added:
            sample["digest"].append(digest-added)
    return [dict(source=_CHANNELS[src],lane=lane,samples=len(bucket["arrival"]),
               **{key:dict(n=len(vals),median=round(median(vals),2) if vals else None)
                  for key,vals in bucket.items()}) for (src,lane),bucket in sorted(samples.items())]


def _news(state, today):
    path = state/"news/news.sqlite3"
    # One snapshot for delivered, individually analyzed and included in digest.
    row, = snapshot_query(path, """
        SELECT count(*), coalesce(sum(analyzed=1),0),
               coalesce(sum(analyzed=0 AND EXISTS(SELECT 1 FROM news_singles s WHERE s.id=a.id)),0),
               (SELECT payload FROM digests WHERE day=?)
        FROM articles a WHERE day=?""", (today,today), many=True)
    total, ready, singles, raw = row
    result = dict(day=today, total=total, ready=ready, singles=singles)
    if not raw:
        return dict(result, included=0, originals=0)
    try:
        digest = json.loads(raw)
        included = _number(digest.get("article_count"), total)
        if included is not None:
            result.update(included=included, originals=_number(digest.get("fulltext_source_count"), included))
        result["updated"] = datetime.fromisoformat(digest["generated_at"]).isoformat(timespec="seconds")
    except (KeyError, AttributeError, ValueError, TypeError):
        pass
    return result


def _reports(state, today):
    # One grouped read for all ranges. The date is the report publication day,
    # not the day on which a worker submitted a batch or finished its summary.
    path = state/"research-reports/reports.sqlite3"
    rows = snapshot_query(path, """
        SELECT day,count(*),count(NULLIF(trim(summary),'')),
               sum(CASE WHEN json_valid(summary) THEN json_extract(summary,'$.basis') IS 'pdf_excerpt' ELSE 0 END),
               sum(CASE WHEN json_valid(summary) THEN json_extract(summary,'$.basis') IS 'source_abstract' ELSE 0 END)
        FROM reports GROUP BY day ORDER BY day""", many=True)
    rows = [(_day(d),n,ready,pdf,abstract) for d,n,ready,pdf,abstract in rows]
    first = rows[0][0] if rows else None
    last = rows[-1][0] if rows else None
    def stats(start, end):
        group=[row for row in rows if start <= row[0] <= end]
        return dict(start=start,through=end,total=sum(r[1] for r in group),ready=sum(r[2] for r in group),
                    pdf=sum(r[3] for r in group),abstract=sum(r[4] for r in group),
                    oldest=next((r[0] for r in group if r[1]>r[2]),None))
    all_time=stats(first,last)
    day=today.isoformat()
    yesterday=(today-timedelta(days=1)).isoformat()
    spans=dict(today=stats(day,day),yesterday=stats(yesterday,yesterday),
               week=stats((today-timedelta(days=today.weekday())).isoformat(),day),
               month=stats(today.replace(day=1).isoformat(),day),
               latest=stats(last,last),all=all_time)
    return {k:all_time[k] for k in ("total","ready","start","through")},spans


def _document(path, source):
    data = json.loads(path.read_bytes())
    if data.get("source") != source:
        raise ValueError("unknown projection")
    return data


@lru_cache(maxsize=12)
def _roster(path, weekly, version):
    """Keep just the identifiers from each atomic publication between refreshes."""
    data = _document(path, "tencent_announcements_week" if weekly else "tencent_announcements")
    start = _day(data["week_start"] if weekly else data["trade_date"])
    end = _day(data["through"]) if weekly else start
    if not 0 <= (date.fromisoformat(end)-date.fromisoformat(start)).days <= 6:
        raise ValueError("unexpected announcement period")
    groups,observed = {},{}
    for entry in data["announcements"]:
        day = _day(entry["date"])
        if not start <= day <= end or not isinstance(entry["id"], str) or not entry["id"]:
            raise ValueError("invalid announcement day or id")
        groups.setdefault(day,set()).add(entry["id"])
        if entry.get("in_digest") is True:
            observed.setdefault(day,set()).add(entry["id"])
    meta = dict(start=start, through=end, complete=data.get("complete" if weekly else "collection_complete") is True)
    digest = data.get("digest")
    if not weekly and isinstance(digest, dict) and digest.get("date") == start:
        meta["sample"] = _number(digest.get("input_count"), len(groups.get(start, ())))
        covered=_number(digest.get("covered_count"),len(groups.get(start,())))
        # Input count is only the latest sample. Historical coverage is the
        # union of verified IDs, discounting a correction to an earlier title.
        if covered is not None and covered==len(observed.get(start,())):
            meta["covered"]=covered
    return meta, {day:frozenset(ids) for day,ids in groups.items()},observed


@lru_cache(maxsize=22)
def _analyzed(path, day, version, ids):
    data = _document(path,"announcement_analysis")
    if data.get("date") != day:
        raise ValueError("mismatched day")
    results = data["items"]
    if not isinstance(results,dict):
        raise ValueError("invalid analysis")
    counts = {"original":0,"title":0}
    for key in ids:
        item = results.get(key)
        if (isinstance(item,dict) and item.get("basis") in counts
                and isinstance(item.get("summary"),str) and item["summary"].strip()):
            counts[item["basis"]] += 1
    return counts["original"],counts["title"]


def _announcements(state, weekly, today):
    out = state/"quote-output"
    path = out/("company-announcements-week.json" if weekly else "company-announcements.json")
    cached, groups, covered = _roster(path,weekly,file_version(path))
    meta=dict(cached)
    if weekly and meta["start"] != (today-timedelta(days=today.weekday())).isoformat():
        raise ValueError("old weekly projection")
    original = title = 0
    pending_days=[]
    verified=[]
    for day,ids in groups.items():
        if weekly:
            daily=out/"company-announcements"/(day+".json")
            try:
                info,roster,confirmed=_roster(daily,False,file_version(daily))
                if roster.get(day)==ids and "covered" in info and covered.get(day)==confirmed.get(day):
                    verified.append(info["covered"])
            except (OSError,TypeError,ValueError,KeyError,AttributeError,RecursionError):
                pass
        path = out/"announcement-analysis"/(day+".json")
        try:
            version = file_version(path)
        except FileNotFoundError:
            pending_days.append(day)
            continue  # no individual analyses have been published for that day
        a,b = _analyzed(path,day,version,ids)
        if a+b<len(ids):
            pending_days.append(day)
        original += a
        title += b
    if weekly and pending_days:
        meta["oldest"]=min(pending_days)
    if weekly and verified:
        meta.update(covered_days=len(verified),coverage_days=len(groups))
        if len(verified)==len(groups):
            meta["covered"]=sum(verified)
    return dict(meta, total=sum(map(len,groups.values())),ready=original+title,originals=original,title=title)


@lru_cache(maxsize=6)
def _queue_read(path,version,wal_version,today):
    """All queue counts and their day ledger come from a single SQLite snapshot."""
    from document_queue import COUNTERS
    start=(today-timedelta(days=6)).isoformat()
    rows=snapshot_query(path,"""WITH totals AS (
          SELECT s.first_at,s.as_of,count(*) FILTER (WHERE pending=1),
                 count(*) FILTER (WHERE pending=1 AND blocked=0 AND due<=s.as_of),
                 min(day) FILTER (WHERE pending=1),
                 CASE WHEN count(*) FILTER (WHERE pending=1 AND entered IS NULL)=0
                      THEN min(entered) FILTER (WHERE pending=1) END,
                 count(*) FILTER (WHERE important=1),
                 count(*) FILTER (WHERE pending=1 AND important=1),
                 count(*) FILTER (WHERE pending=1 AND blocked=1),
                 count(*) FILTER (WHERE pending=1 AND attempts>0),
                 count(*) FILTER (WHERE pending=1 AND attempts>0 AND blocked=0 AND due<=s.as_of)
          FROM document_state s LEFT JOIN document_tasks ON 1=1 WHERE s.id=1 GROUP BY s.id
        ) SELECT totals.*,d.day,"""+",".join("d."+k for k in COUNTERS)+"""
          FROM totals LEFT JOIN document_daily d ON d.day BETWEEN ? AND ? ORDER BY d.day DESC""",
          (start,today.isoformat()),many=True)
    if not rows:
        return None
    first,at,pending,due,oldest,when,important,waiting,blocked,attempted,retry_due=rows[0][:11]
    def stamp(value):
        if type(value) not in (int,float) or not 0<value<=at<4102444800:
            raise ValueError
        return datetime.fromtimestamp(value,_SHANGHAI).isoformat(timespec="seconds")
    first_at,as_of=stamp(first),stamp(at)
    start=max(start,first_at[:10])
    end=min(today.isoformat(),as_of[:10])
    if start>end:
        return None
    by_day={_day(row[11]):row[12:] for row in rows if row[11]}
    daily=[]
    for i in range(7):
        day=(date.fromisoformat(end)-timedelta(days=i)).isoformat()
        if day<start:
            break
        counts=dict(zip(COUNTERS,by_day.get(day,[0]*len(COUNTERS))))
        if any(_number(value,10**15) is None for value in counts.values()):
            raise ValueError
        for group in ("retry","failed"):
            if counts[group+"_batches"] and not counts[group+"_receipts"]:
                counts[group+"_tokens"]=None
        # Aging out of the disclosure window is not a completed analysis.
        # Keep the balance before removals alongside the observed stock change.
        work_net=counts["added"]+counts["reopened"]-counts["completed"]
        daily.append(dict(day=day,work_net=work_net,net=work_net-counts["expired"],**counts))
    return dict(as_of=as_of,first_at=first_at,pending=pending,due=due,
                untried=pending-attempted,attempted_pending=attempted,retry_due=retry_due,
                oldest=_day(oldest) if oldest else None,oldest_at=stamp(when) if when else None,
                important=important,important_pending=waiting,blocked=blocked,days=daily)


def _queues(state,today):
    result={}
    for key,relative in (("announcements","news/announcement-analysis.sqlite3"),
                         ("reports","research-reports/reports.sqlite3")):
        path=state/relative
        try:
            try:
                wal=file_version(Path(str(path)+"-wal"))
            except FileNotFoundError:
                wal=None
            if queue:=_queue_read(path,file_version(path),wal,today):
                result[key]=queue
        except (ImportError,OSError,sqlite3.Error,ValueError,TypeError,OverflowError):
            continue
    return result


def model_progress(state, day):
    state = Path(state)
    now = date.fromisoformat(day)
    data = {}
    for key,reader,args in (("news",_news,(day,)),("announcements",_announcements,(False,now)),
                            ("week",_announcements,(True,now)),("reports",_reports,(now,)),("queues",_queues,(now,)),
                            ("news_delays",_news_delays,(day,)),("news_polls",_news_polls,(day,)),("delivery",_delivery,(day,))):
        try:
            found = reader(state,*args)
            if key=="reports":
                data[key],data["report_dates"]=found
            elif found:
                data[key] = found
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError):
            # Unavailable is distinct from zero. Leave other channels operational.
            continue
    try:
        from news_health import delivery_summary
        health=delivery_summary(state,day)
        if isinstance(health,dict) and health:
            data["news_health"]=health
    except (ImportError,OSError,sqlite3.Error,ValueError,TypeError,AttributeError,KeyError,RecursionError,OverflowError):
        pass
    return data
