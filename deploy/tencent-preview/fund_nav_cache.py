"""A complete, date-checked disclosure snapshot shared by the two fund jobs.

A single dated response can mix .OF, .SH and .SZ. Keep the suffix and never
join different share classes. Only publish after the terminal empty page.
"""
from datetime import date, datetime, time, timedelta
from pathlib import Path
import fcntl
import re

from fund_history import STATE, publish, read
from pipeline.calendar import previous_trading_day, shanghai_now, is_trading_day
from pipeline.funds import _Failure, _positive

CACHE = STATE / "fund-valuations/cache"
NAV_FIELDS = "ts_code,ann_date,nav_date,unit_nav,accum_nav,net_asset"
CODE = re.compile(r"[0-9]{6}\.(?:SH|SZ|OF)")
PART = "validated-nav.json"
LIMIT = 3900


def recent_disclosures(now):
    """T, T-1 and delayed T-2/T-3 disclosures. Revisit a weekly publication once."""
    now = shanghai_now(now)
    current = now.date()
    if is_trading_day(current) is not True or now.time().replace(tzinfo=None) < time(20, 30):
        current = previous_trading_day(current)
    days = []
    for i in range(9):
        if not current:
            break
        if i < 4:
            days.append(current.isoformat())
        elif current.weekday() == 4:
            days.append(current.isoformat())
            break
        current = previous_trading_day(current)
    return days


def _after(now, age):
    # Both tasks can reuse the same morning and evening releases. Older
    # publications have one final sweep when reaching their weekly check.
    if age >= 4:
        return (now - timedelta(days=5)).replace(hour=0, minute=0, second=0, microsecond=0)
    minute = now.hour * 60 + now.minute
    hour, minute = ((22, 30) if age == 0 and minute >= 1350 else
                    (20, 30) if minute >= 1230 else (7, 30) if minute >= 450 else (0, 0))
    return now.replace(hour=hour,minute=minute,second=0,microsecond=0)


def _date(raw):
    if not isinstance(raw,str) or not re.fullmatch(r"[0-9]{8}",raw):
        return None
    try:
        return date.fromisoformat(raw[:4]+"-"+raw[4:6]+"-"+raw[6:])
    except ValueError:
        return None


def normalize(records, day, through, *, ambiguous=None):
    wanted = date.fromisoformat(day)
    stamp = day.replace("-","")
    if wanted > through:
        raise _Failure("invalid_date")
    result = {}
    for r in records:
        if not isinstance(r,dict) or r.get("nav_date") != stamp:
            raise _Failure("invalid_snapshot")
        code = r.get("ts_code")
        if not isinstance(code,str) or not CODE.fullmatch(code):
            continue
        if ambiguous is not None and code in ambiguous:
            continue
        filed = _date(r.get("ann_date"))
        if r.get("ann_date") not in (None,"") and not (filed and wanted <= filed <= through):
            continue
        item = {"ts_code": code, "nav_date": stamp, "ann_date": r.get("ann_date") or None}
        item.update({field:_positive(r.get(field)) for field in ("unit_nav","accum_nav","net_asset")})
        if not (item["unit_nav"] or item["net_asset"]):
            continue
        old = result.get(code)
        if old and item != old:
            if item["ann_date"] == old["ann_date"]:
                if ambiguous is not None:
                    ambiguous.add(code)
                    result.pop(code)
                    continue
                raise _Failure("conflicting_snapshot")
            if (item["ann_date"] or "") < (old["ann_date"] or ""):
                continue
        result[code] = item
    return result


def verified(path, day, now):
    value = read(Path(path)/PART)
    if value.get("schema_version")!=1 or value.get("nav_date")!=day:
        return None
    rows = value.get("rows")
    try:
        stamp = datetime.fromisoformat(value["checked_at"])
        if (stamp.tzinfo is None or stamp > now or stamp.date().isoformat() < day or
                not isinstance(rows,list) or not rows or len(rows)!=value.get("count")):
            return None
    except (ValueError, TypeError, KeyError):
        return None
    return stamp,rows


def recheck(fetch, day, codes):
    # One bounded extra request per partition. Missing answers, a failed
    # lookup or a provider ignoring the code filter cannot confirm anything.
    if not codes:
        return []
    selected = sorted(codes)[:8]
    stamp = day.replace("-","")
    result = fetch("fund_nav", {"ts_code": ",".join(selected), "start_date": stamp,
                                "end_date": stamp, "limit": 16})
    if (not isinstance(result, list) or len(result) > len(selected)
            or any(not isinstance(r, dict) or r.get("ts_code") not in selected for r in result)):
        return []
    return result


def combine(previous, records, day, now, *, confirm=None):
    # Strict for individual reads. A daily job can quarantine a disputed
    # share without losing unrelated late disclosures on the same date.
    ambiguous = set() if confirm is not None else None
    incoming = normalize(records,day,now.date(),ambiguous=ambiguous)
    if not incoming:
        raise _Failure("empty_response",900)
    merged = normalize(previous,day,now.date()) if previous else {}
    if len(merged) >= 200 and len(merged.keys() & incoming.keys()) < .95 * len(merged):
        raise _Failure("incomplete_snapshot",900)
    disputed = {code for code, item in incoming.items()
                if code in merged and merged[code]["ann_date"] == item["ann_date"]
                and merged[code]["unit_nav"] and item["unit_nav"]
                and merged[code]["unit_nav"] != item["unit_nav"]}
    confirmed = set()
    if disputed:
        if confirm is None:
            raise _Failure("conflicting_snapshot",900)
        try:
            proof = normalize(confirm(day,disputed),day,now.date())
        except _Failure:
            proof = {}
        confirmed = {c for c in disputed if c in proof and
                     all(proof[c][k] == incoming[c][k] for k in ("ann_date","unit_nav"))}
    for code,item in incoming.items():
        if code in disputed and code not in confirmed:
            continue
        prior = merged.get(code)
        if prior:
            if (prior["ann_date"] or "") > (item["ann_date"] or ""):
                continue
            if prior.get("unit_nav") and not item.get("unit_nav"):
                continue
            if prior["ann_date"]==item["ann_date"]:
                item={key:value if value is not None else prior[key] for key,value in item.items()}
        merged[code] = item
    return {"schema_version":1,"nav_date":day,"checked_at":now.isoformat(timespec="seconds"),
            "count":len(merged),"rows":list(merged.values()),
            "reconfirmed":sorted(confirmed),
            "unresolved":sorted((ambiguous or set()) | (disputed - confirmed))}


def legacy(path):
    # Preserve the last verified terminal boundary even after a shortened page.
    end=read(path/"complete.json").get("rows")
    if type(end)!=int or end<=0:
        return []
    answer=[]
    for part in sorted(path.glob("[0-9]*.json")):
        if len(answer)>=end:
            break
        if not part.stem.isdigit() or int(part.stem)!=len(answer):
            return []
        rows=read(part).get("rows")
        if not isinstance(rows,list):
            return []
        answer.extend(rows[:end-len(answer)])
    return answer if len(answer)==end else []


def pages(fetch,day):
    result, seen = [], set()
    for _ in range(16):
        rows=fetch("fund_nav",{"market":"O","nav_date":day.replace("-",""),
                               "offset":len(result),"limit":LIMIT})
        if not isinstance(rows,list) or len(rows)>LIMIT:
            raise _Failure("invalid_payload")
        if not rows:
            return result
        if not isinstance(rows[0],dict) or not isinstance(rows[-1],dict):
            raise _Failure("invalid_payload")
        signature=(rows[0].get("ts_code"),rows[-1].get("ts_code"),len(rows))
        if signature in seen:
            raise _Failure("page_limit_reached")
        seen.add(signature)
        result.extend(rows)
    raise _Failure("page_limit_reached")


def refresh(fetch,day,now,age,cache=CACHE):
    """Publish atomically. A contending reader sees the previous complete release."""
    path=Path(cache)/("fund_nav-"+day)
    path.mkdir(parents=True,exist_ok=True)
    now=shanghai_now(now)
    with (path/".fetch.lock").open("a") as handle:
        try:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            old=verified(path,day,now)
            if old:
                return old[1]
            raise _Failure("shared_spacing",60)
        cached=verified(path,day,now)
        if cached and cached[0]>=_after(now,age):
            return cached[1]
        previous=cached[1] if cached else legacy(path)
        value=combine(previous,pages(fetch,day),day,now,
                      confirm=lambda d,codes: recheck(fetch,d,codes))
        publish(path/PART,value)
        if value["unresolved"]:
            print("fund_nav",day,"unresolved",len(value["unresolved"]),flush=True)
        return value["rows"]
