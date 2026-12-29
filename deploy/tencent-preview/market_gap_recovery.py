"""Audit the last completed market session and repair gaps with dated primary provider data."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
import fcntl
import json
from itertools import chain, zip_longest
import os
from pathlib import Path
import re
import sqlite3
import time

from pipeline.data_service import primary_token
from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from pipeline.stock_api import FIELDS, _Failure, _index_code
from factor_history_jobs import Job, save_rows
from minute_recovery import (SCHEMA as MINUTE_SCHEMA, elapsed_minutes, gap_key,
                             index_symbols, seen_minutes, set_meta)
from relay_common import STATE, relay_client
from collector_db import connect as collector_connect, locked, retry_locked
from closing_universe import (CSI, MEMBERSHIP_FILE, STOCK_FIELDS, daily_group, day_text, insert_close,
                              membership, official_close, roster, valid_number, verified_index_history)
from recovery_priority import GapLedger, bounded_writes, due_stamp
from recovery_receipts import HourReplies, next_window, save_slot
from relay_quotes import SOURCE, publish
from research_valuation import APIS, normalized_rows, save_snapshot, snapshot_name
from sector_directory import mapping, publish_reference, reference

EXCHANGE_STOCK = re.compile(r"[0-9]{6}\.(?:SH|SZ|BJ)")
EXACT_LIMIT = 18
THS_SAMPLE_LIMIT = 3
VALUATION_EXACT_LIMIT = 3
LONG_UNPUBLISHED_DAYS = 30


def session(now, mode):
    now = shanghai_now(now)
    if mode == "session":
        return now.date() if now.hour >= 19 and is_trading_day(now.date()) is True else None
    return previous_trading_day(now.date(), include_today=now.hour >= 19)


def recent_checks(rows, day):
    """Retain the three scheduled receipts even after several manual replays."""
    if len(rows)<=8:
        return rows
    scheduled = {}
    for i,row in enumerate(rows):
        at = str(row.get("at",""))
        if not row.get("local") and at.startswith(day+"T") and at[11:13] in ("19","20","21"):
            scheduled.setdefault(at[11:13],i)
    keep = set(scheduled.values())
    for i in reversed(range(len(rows))):
        keep.add(i)
        if len(keep)==8:
            break
    return [rows[i] for i in sorted(keep)]


def estimate_coverage(db, day, codes):
    """Report valid constituent estimates without settling an official daily gap."""
    points = {}
    for code in sorted(codes):
        points[code] = db.execute("""SELECT count(*) FROM constituent_minutes
               WHERE code=? AND day=? AND total>0 AND quoted BETWEEN 1 AND total
               AND quoted*5>=total*4 AND change IS NOT NULL""",(code,day)).fetchone()[0]
    return points, dict(full=sum(n>=240 for n in points.values()),
                        partial=sum(0<n<240 for n in points.values()),
                        unavailable=sum(not n for n in points.values()))


def last_official(db,kind,group,code,day):
    rows=db.execute("""SELECT day,close,source FROM bars WHERE kind=? AND code=? AND day<?
                       ORDER BY day DESC""",(kind,code,day))
    return next((d for d,price,source in rows if official_close(group,code,price,source)
                 and day_text(d)==d and is_trading_day(d) is not False),None)


def inspect(db, state, day, listed=()):
    directory = mapping(state/"sector-directory/stock-names.json")
    equity_codes = {code for code in directory if EXCHANGE_STOCK.fullmatch(code)}
    equity_codes.update(listed)
    assets = defaultdict(set)
    catalog_sectors = set()
    for kind, code in db.execute("SELECT kind,code FROM assets WHERE kind IN ('index','sector')"):
        if kind == "index":
            assets["index"].add(code)
        elif code.endswith((".SH",".SZ")):
            assets["exchange_sector"].add(code)
        elif code.endswith(".SI"):
            assets["sw"].add(code)
        elif code.endswith(".TI"):
            catalog_sectors.add(code)
    assets["ths"] = catalog_sectors
    assets["stock"] = equity_codes
    present = defaultdict(set)
    # The bar key is (kind, code, day). Seek the watch universe directly
    # rather than scanning every historical date on all three passes.
    for group, codes in assets.items():
        kind = group if group in ("stock","index") else "sector"
        present[group].update(code for code,price,source in db.execute(
            """SELECT b.code,b.close,b.source FROM json_each(?) c CROSS JOIN bars b
               WHERE b.kind=? AND b.code=c.value AND b.day=? AND b.close>0""",
            (json.dumps(sorted(codes)),kind,day)) if official_close(group,code,price,source))
    absence = {key: assets[key] - present[key] for key in ("index","exchange_sector","sw","ths","stock")}
    cutoff = (date.fromisoformat(day)-timedelta(days=LONG_UNPUBLISHED_DAYS)).isoformat()
    dormant = {code for code in absence["ths"]
               if (last_official(db,"sector","ths",code,day) or day)<cutoff}
    return assets, present, absence, dormant


STOCK_COVERAGE = """
    WITH RECURSIVE symbols(code) AS (
      SELECT min(code) FROM chart_points WHERE kind='stock'
      UNION ALL
      SELECT (SELECT min(p.code) FROM chart_points p WHERE p.kind='stock' AND p.code>s.code)
      FROM symbols s WHERE s.code IS NOT NULL
    )
    SELECT count(*) FROM symbols s WHERE s.code IS NOT NULL AND EXISTS (
      SELECT 1 FROM chart_points p WHERE p.kind='stock' AND p.code=s.code AND p.day=?
    )"""


def observed_stocks(db, day):
    """One key seek per series, even for delisted symbols no longer in assets."""
    return db.execute(STOCK_COVERAGE, (day,)).fetchone()[0]


def missing_valuation(output, assets, present, day):
    expected = {"stock": assets["stock"] & present["stock"], "index": assets["index"], "sector": assets["sw"]}
    missing = {}
    for kind, codes in expected.items():
        snapshot = mapping(output/snapshot_name(kind))
        day_items = snapshot.get("items", {}) if snapshot.get("trade_date") == day else {}
        missing[kind] = codes - day_items.keys()
    return missing


def confirmed_suspensions(rows, day):
    compact = day.replace("-", "")
    suspended,other = set(),set()
    for row in rows or ():
        if (not isinstance(row,dict) or row.get("trade_date")!=compact or
                not EXCHANGE_STOCK.fullmatch(str(row.get("ts_code","")))):
            continue
        if row.get("suspend_type")=="S" and row.get("suspend_timing") in (None,""):
            suspended.add(row["ts_code"])
        else:
            other.add(row["ts_code"])
    return suspended-other


class EveningBars:
    """Use the shared row validator but never overwrite a concurrently filled bar."""
    @staticmethod
    def put_bars(db,kind,code,rows,source):
        for bar in rows:
            insert_close(db,kind,code,bar["date"],bar["close"],bar.get("pre_close"),bar.get("pct_chg"),source)


def save_daily(db, kind, api, codes, day, rows):
    if not day or day_text(day)!=day or is_trading_day(day) is not True:
        return
    matched = [row for row in (rows or ()) if isinstance(row,dict)
               and day_text(row.get("trade_date"))==day and valid_number(row.get("close"))
               and isinstance(row.get("ts_code"),str) and row["ts_code"] in codes]
    if matched:
        with db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            save_rows(EveningBars, db, Job(api, kind+"/evening", kind, codes, {day}, ()), matched)


def publish_closes(db, state, source, day, now):
    output = state/"quote-output"
    path = output/"daily-market.json"
    aliases = {_index_code(row):row["id"] for row in source["market"] if _index_code(row)}
    rows = db.execute("""SELECT kind,code,close,pct_chg,pre_close,source FROM bars WHERE day=? AND
                    (kind='index' OR (kind='sector' AND code LIKE '%.SI'))""", (day,)).fetchall()
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        old = mapping(path)
        if old.get("trade_date", "") <= day:
            all_bars = old.setdefault("bars", {})
            additions = 0
            for kind, code, price, change, previous, origin in rows:
                if (not official_close(daily_group(kind,code),code,price,origin)
                        or not valid_number(change) or (kind=="index" and code not in aliases)):
                    continue
                ident = aliases.get(code, code) if kind == "index" else code
                by_day = all_bars.setdefault(ident, {})
                if day in by_day:
                    continue
                if not valid_number(previous) or previous<=0:
                    previous=None
                by_day[day] = {"date":day, "close":price, "pre_close":previous, "change_pct":change,
                               "as_of":day+"T15:00:00+08:00", "source":"stock_api",
                               "provider":"stock_api", "available_at":now.isoformat(),
                               "timestamp_quality":"daily_close"}
                for old_day in sorted(by_day)[:-250]:
                    del by_day[old_day]
                additions += 1
            if additions:
                old.update(schema_version=1, source="sxdata_daily", trade_date=day)
                old.setdefault("stocks", {})
                old.setdefault("market_caps", {})
                from market_daily import publish_daily
                publish_daily(path, old)
    path = output/"sector-reference.json"
    old = mapping(path)
    published = old.get("quotes", {}) if old.get("trade_date") == day else {}
    ths = db.execute("""SELECT code,close,pct_chg FROM bars WHERE day=? AND kind='sector'
                      AND code LIKE '%.TI' AND source='ths_daily'""", (day,))
    official = [{"ts_code": code, "trade_date": day.replace("-", ""), "close": price, "pct_change": change}
                for code, price, change in ths if code not in published and official_close("ths",code,price,"ths_daily")]
    if official:
        publish_reference(path, reference(official, day, now, {r["ts_code"] for r in official}))
    from sector_quotes import catalog_codes, publish_sector_closes
    publish_sector_closes(db, state, day, now, catalog_codes(SOURCE.with_name("sector-catalog.json")), publish)


def minute_status(state, source, day, now, ledger=None, *, refresh=True):
    path = state/"relay/minute-observations.sqlite3"
    if not path.is_file():
        return {"status":"not_ready"}
    symbols = index_symbols(source["market"])
    # The minute worker already seeds each session. Read coverage before taking
    # a writer lock, and leave time for an independent daily receipt on failure.
    with closing(collector_connect(path, timeout=.65, wal=False)) as db:
        db.executescript(MINUTE_SCHEMA)
        slots = elapsed_minutes(day, now)
        gaps = {symbol:len(slots.expected-seen_minutes(db,symbol,day)) for symbol in symbols.values()}
        missing = {code:count for code,count in gaps.items() if count}
        result = {"symbols":len(symbols), "remaining_clock_minutes":sum(missing.values()),
                  "remaining_by_symbol":missing, "status":"ready" if not missing else "pending"}
        if missing:
            existing = {r[0] for r in db.execute(
                "SELECT id FROM minute_recovery_tasks WHERE day=?", (day,))}
            absent = [(day,symbol,code) for code,symbol in symbols.items()
                      if symbol in missing and symbol not in existing]
            priority = db.execute("SELECT value FROM minute_recovery_meta WHERE key='evening_priority_day'").fetchone()
            def queue():
                with db:
                    if absent:
                        db.executemany("INSERT OR IGNORE INTO minute_recovery_tasks(day,id,code) VALUES(?,?,?)", absent)
                    if not priority or priority[0] != day:
                        set_meta(db, "evening_priority_day", day)
            try:
                retry_locked(queue, attempts=3, base=.15)
            except sqlite3.OperationalError as exc:
                if not locked(exc):
                    raise
                # The next minute worker discovers absent tasks via seed_tasks.
                # Report the real clock gaps even if prioritization had to wait.
                result.update(status="queue_busy", pending_registration=len(absent))
        if ledger is not None:
            seen = now.timestamp()
            try:
                ledger.observe("quote", [(gap_key(day, symbol), due_stamp(day))
                                         for symbol, count in gaps.items() if count], now=seen, refresh=refresh)
                ledger.resolve("quote", [gap_key(day, symbol)
                                         for symbol, count in gaps.items() if not count], now=seen)
            except (OSError,sqlite3.Error) as exc:
                result["ledger_error"] = failure_code(exc)
    return result


def publication_history(db, day, missing, suspended=(), *, last_dates=None):
    """Compare only prior, sourced daily observations. No history in this
    installation is not proof of suspension or supplier non-coverage.
    """
    history={}
    cutoff=(date.fromisoformat(day)-timedelta(days=LONG_UNPUBLISHED_DAYS)).isoformat()
    for group,codes in missing.items():
        kind=group if group in ("stock","index") else "sector"
        for code in codes:
            if group=="stock" and code in suspended:
                continue
            latest=last_official(db,kind,group,code,day)
            history[code]="no_history" if not latest else "older" if latest<cutoff else "recent"
            if last_dates is not None:
                last_dates[code] = latest
    return history


def reconcile_daily(db, ledger, now, *, day=None, suspended=(), retired=None, apply=True, before=None):
    """Settle independently verified daily bars, including later bulk and overnight receipts.

    The legacy key lacks the asset kind. Require a unique catalogue match plus
    an exact, positive, sourced daily close. Never infer a close from an
    intraday quote or absence from today's catalogue.
    """
    now = shanghai_now(now)
    prefix = "daily|" + (day + "|" if day else "")
    keys = ledger.open_keys("quote", prefix)
    if before:
        keys = [k for k in keys if k[6:16]<before and k[16:17]=="|"]
    by_code = defaultdict(set)
    if keys:
        for kind, code in db.execute("SELECT kind,code FROM assets WHERE kind IN ('stock','sector','index')"):
            by_code[code].add(kind)
    verified, halted, inactive = [], [], []
    sources = Counter()
    for key in keys:
        tag, sep, code = key[6:].partition("|")
        if not sep or len(tag)!=10 or len(by_code[code])!=1:
            continue
        try:
            session_day=date.fromisoformat(tag)
            if (session_day.isoformat()!=tag or is_trading_day(session_day) is not True
                    or session_day>now.date() or session_day==now.date() and now.hour<15):
                continue
        except ValueError:
            continue
        kind = next(iter(by_code[code]))
        row = db.execute("SELECT close,source FROM bars WHERE kind=? AND code=? AND day=?",
                         (kind,code,tag)).fetchone()
        if row and official_close(daily_group(kind,code),code,*row):
            verified.append(key)
            sources[row[1]] += 1
        elif kind=="stock":
            end=day_text((retired or {}).get(code))
            if end and end<tag:
                inactive.append(key)
            elif tag==day and code in suspended:
                halted.append(key)
    resolved = ledger.resolve("quote",verified+halted+inactive,now=now.timestamp()) if apply else 0
    return {"checked":len(keys), "confirmed":len(verified), "sources":dict(sources),
            "suspended":len(halted), "delisted":len(inactive), "resolved":resolved, "remaining":len(keys)-resolved}


class RelayRequest:
    """Keep preflight deferrals separate from attempts that reached the primary service."""
    def __init__(self,token):
        self.token = token

    def __call__(self,api,params):
        self.sent_at = None
        with relay_client(self.token, timeout=18) as client:
            try:
                return client.request(api,params)
            finally:
                # The client records the monotonic instant immediately after reservation.
                self.sent_at = client.last


class SweepRequests:
    """Share the per-hour exact-code budget across repeated invocations.

    A successful (possibly empty) reply counts as a check. A failed request
    consumes its slot but cannot certify coverage. A local gate refusal uses
    neither. Only the low-priority sample order survives a trading-day change.
    """
    def __init__(self, request, day, now, report, issues, *, private=None):
        self.request = request
        self.issues = issues
        self.tries = Counter()
        self.backoff = {}
        self.now = shanghai_now(now)
        self.hour = self.now.isoformat()[:13]
        self.receipts = HourReplies(private, day, self.now, publish) if request is not None and private else None
        self.reused = 0
        self.started = time.monotonic()
        self.deadline = self.started+475
        current = report if report.get("trade_date")==day else {}
        self.checked = self.times(current.get("last_exact"),day)
        self.attempts = self.times(current.get("last_attempt"),day)
        for key,stamp in self.checked.items():
            self.attempts[key] = max(self.attempts.get(key,""),stamp)
        self.bulk = self.times(current.get("last_bulk"),day)
        # Older reports recorded only successful exact checks.
        rotation = report.get("ths_rotation",report.get("last_exact"))
        self.rotation = {k:v for k,v in self.times(rotation).items()
                         if k.endswith(".TI") and "/" not in k}

    def times(self, stored, since=None):
        result = {}
        if isinstance(stored,dict):
            for key, stamp in stored.items():
                if not isinstance(stamp,str) or "T" not in stamp or not isinstance(key,str):
                    continue
                try:
                    local = shanghai_now(datetime.fromisoformat(stamp))
                except (ValueError,OverflowError):
                    continue
                if local<=self.now+timedelta(minutes=8) and (not since or local.date().isoformat()>=since):
                    result[key] = local.isoformat(timespec="seconds")
        return result

    def this_hour(self, records):
        return {key for key,stamp in records.items() if stamp[:13]==self.hour}

    def stamp(self, fallback):
        at = self.request.sent_at if isinstance(self.request,RelayRequest) else fallback
        if at is not None:
            return (self.now+timedelta(seconds=at-self.started)).isoformat(timespec="seconds")

    def tried(self, candidates, stage):
        keys = self.this_hour(self.attempts)
        if self.request is not None and any(key in keys and self.attempts[key]!=self.checked.get(key)
                                            for key in candidates):
            # Retrying the same hour must not make a failed check look successful.
            self.issues.setdefault(stage,"deferred")
        return keys

    def cached(self, api, params):
        if self.receipts:
            path = self.receipts.path(api, params, FIELDS.get(api))
            return self.receipts.read(path)
        return None

    def record(self, stamp, batch, exact, sample):
        if batch:
            self.bulk[batch] = stamp
        if exact:
            self.attempts[exact] = self.checked[exact] = stamp
            if sample:
                self.rotation[exact] = stamp

    def fetch(self, api, params, *, stage="daily", exact=None, sample=False):
        if self.request is None:
            return None
        batch = stage+"/"+api if "trade_date" in params and "ts_code" not in params else None
        if batch and batch in self.this_hour(self.bulk):
            return None
        saved = self.cached(api, params)
        if saved:
            self.reused += 1
            self.record(saved[0], batch, exact, sample)
            return saved[1]
        clock = time.monotonic()
        if clock+26>=self.deadline or clock<max(self.backoff.get(api,0),self.backoff.get("*",0)):
            self.tries[api+":deferred_to_next_check"] += 1
            self.issues.setdefault(stage,"deferred")
            return None
        for retry in range(2):
            started = time.monotonic()
            try:
                rows = self.request(api,params)
                if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
                    raise _Failure("invalid_payload")
            except _Failure as error:
                self.tries[api+":"+error.code] += 1
                stamp = self.stamp(None if error.deferred else started)
                if exact and stamp:
                    self.attempts[exact] = stamp
                    if sample:
                        self.rotation[exact] = stamp
                temporary = error.code in ("rate_limited","relay_busy","shared_spacing","budget_exhausted")
                if not temporary:
                    if error.retry_seconds>0:
                        self.backoff["*" if error.host else api] = time.monotonic()+error.retry_seconds
                    if error.deferred:
                        self.issues.setdefault(stage,"deferred")
                    else:
                        self.issues[stage] = "unavailable"
                    return None
                delay = max(2,error.retry_seconds)+1
                until = time.monotonic()+delay
                if retry or delay>75 or until+26>=self.deadline:
                    self.backoff["*" if error.host else api] = until
                    self.issues.setdefault(stage,"deferred")
                    return None
                time.sleep(delay)
                continue
            stamp = self.stamp(started)
            self.tries[api+(":rows" if rows else ":empty")] += 1
            if self.receipts:
                self.receipts.store(self.receipts.path(api, params, FIELDS.get(api)), stamp, rows)
            self.record(stamp, batch, exact, sample)
            return rows


def _daily(state, source, day, now, request, ledger, issues):
    private = state/"asset-research"
    output = state/"quote-output"
    compact = day.replace("-", "")
    report = mapping(private/"evening-gap-report.json")
    sweep = SweepRequests(request, day, now, report, issues, private=private)
    fetch = sweep.fetch
    with closing(collector_connect(private/"research.sqlite3", timeout=.8)) as db:
        db.row_factory = sqlite3.Row
        writable = True
        def store_rows(kind,api,codes,rows):
            nonlocal writable
            try:
                retry_locked(lambda:save_daily(db,kind,api,codes,day,rows),attempts=3,base=.15)
            except (OSError,sqlite3.Error) as exc:
                # Do not spend the rest of the sweep re-requesting rows while
                # this writer is blocked. The ledger and minute store are separate.
                writable = False
                issues["daily"] = failure_code(exc)
        roster_path = state/"sector-directory"/MEMBERSHIP_FILE
        listed, exclusions = roster(roster_path,day)
        assets, present, missing, dormant = inspect(db, state, day, listed)
        missing_before = {key:set(codes) for key,codes in missing.items()}
        suspended = set()
        suspension_path = private/"evening-stock-suspensions.json"
        stored_suspensions = mapping(suspension_path)
        if stored_suspensions.get("trade_date") == day:
            suspended = set(stored_suspensions.get("codes", []))-present["stock"]
        if missing["stock"]-suspended-exclusions.keys() or missing_valuation(output,assets,present,day)["stock"]-suspended:
            FIELDS["suspend_d"] = "ts_code,trade_date,suspend_timing,suspend_type"
            rows = fetch("suspend_d", {"trade_date":compact,"suspend_type":"S"})
            found = confirmed_suspensions(rows,day)-present["stock"]
            if found:
                suspended.update(found)
                publish(suspension_path, {"trade_date":day,"codes":sorted(suspended)})
        sw_rows = None
        for group, kind, api in (("stock","stock","daily"), ("sw","sector","sw_daily"), ("ths","sector","ths_daily")):
            gaps = missing[group]-suspended-exclusions.keys() if group == "stock" else missing[group]
            if gaps and writable:
                rows = fetch(api, {"trade_date": compact})
                # The full Shenwan close request already includes PE, PB and market cap.
                if api=="sw_daily" and rows is not None:
                    sw_rows = rows
                    sweep.bulk["valuation/sw_daily"] = sweep.bulk["daily/sw_daily"]
                store_rows(kind,api,gaps,rows)
                if not writable:
                    sweep.bulk.pop("daily/"+api,None)
        if request is not None:
            assets, present, missing, dormant = inspect(db, state, day, listed)
            if (writable and missing["stock"]-suspended and mapping(roster_path).get("as_of")!=now.date().isoformat()
                    and "daily/stock_basic" not in sweep.this_hour(sweep.bulk)):
                previous_fields = FIELDS.get("stock_basic")
                FIELDS["stock_basic"] = STOCK_FIELDS
                try:
                    active = fetch("stock_basic",{"list_status":"L","limit":6000})
                    inactive = fetch("stock_basic",{"list_status":"D","limit":6000})
                    if active is not None and inactive is not None:
                        sweep.bulk["daily/stock_basic"] = sweep.stamp(time.monotonic())
                    profile = membership(active,inactive,now)
                finally:
                    if previous_fields is None:
                        FIELDS.pop("stock_basic",None)
                    else:
                        FIELDS["stock_basic"] = previous_fields
                if profile:
                    publish(roster_path,profile)
                    listed, exclusions = roster(roster_path,day)
                    assets, present, missing, dormant = inspect(db, state, day, listed)
        retired = {code:exclusions[code] for code in missing["stock"] & exclusions.keys()}
        suspended.difference_update(retired)
        excluded = suspended | retired.keys()
        last_dates = {}
        history=publication_history(db,day,missing,excluded,last_dates=last_dates)
        choices = [("daily", "stock", code) for code in missing["stock"]-excluded]
        choices.extend(("index_daily","index",code) for code in missing["index"])
        choices.extend(("index_daily","sector",code) for code in missing["exchange_sector"])
        inactive = {code for code in missing["ths"] if history.get(code) != "recent"}
        choices.extend(("ths_daily","sector",code) for code in missing["ths"]-inactive)
        # Long-unpublished catalogue rows are checked by the date-wide request.
        # Sample three exact codes as well, rotating across scheduled windows.
        tried = {key for key in sweep.tried(history,"daily") if "/" not in key}
        # A positive exact reply can precede a database lock. Re-run validation
        # only on that code, without spending another upstream slot.
        for group, kind, api in (("stock","stock","daily"), ("index","index","index_daily"),
                                 ("exchange_sector","sector","index_daily"), ("ths","sector","ths_daily")):
            for code in sorted(tried & missing[group]):
                if not writable:
                    break
                saved = sweep.cached(api, dict(ts_code=code, start_date=compact, end_date=compact))
                if saved and saved[1]:
                    store_rows(kind, api, {code}, saved[1])
                    sweep.reused += 1
        sweep.rotation = {k:v for k,v in sweep.rotation.items() if k in assets["ths"]}
        older = sorted(inactive-tried, key=lambda code: (sweep.rotation.get(code, ""), code))
        slots = max(0,THS_SAMPLE_LIMIT-len(sweep.this_hour(sweep.rotation)))
        choices.extend(("ths_daily", "sector", code) for code in older[:slots])
        choices = [item for item in choices if item[2] not in tried]
        # Exact-code requests go to the highest-priority quote gaps first.
        order = {}
        if ledger is not None:
            keys = ["daily|%s|%s" % (day, item[2]) for item in choices]
            # Track all actual gaps, including those sampled only by the bulk request.
            try:
                ledger.observe("quote", [("daily|%s|%s" % (day, code), due_stamp(day))
                                         for code in history], now=now.timestamp(), refresh=request is not None)
                order = {key.rsplit("|", 1)[1]: index for index, key in enumerate(
                    ledger.rank("quote", keys, now=now.timestamp()))}
            except (OSError,sqlite3.Error) as exc:
                issues["ledger"] = failure_code(exc)
        def exact_key(item):
            # These keys share one trading date. Rotate untried names to the
            # front. Recent THS gaps get the first pass, then up to three
            # catalogue checks before repeating an already attempted THS code.
            code = item[2]
            repeated = item[0]=="ths_daily" and code in sweep.attempts
            return (repeated,history.get(code)!="recent",sweep.attempts.get(code,""),
                    order.get(code,len(order)),code)
        lanes = defaultdict(list)
        for item in sorted(choices, key=exact_key):
            lanes[item[0]].append(item)
        # At 19:00 keep the scheduled bulk check. Until the 19:20 THS
        # publication, use the exact-code slots for outstanding liquid
        # exchanges first whenever the entire THS file is still absent.
        waiting=(day==now.date().isoformat() and (now.hour,now.minute)<(19,20)
                 and not present["ths"])
        order_of_feeds=("daily","index_daily") if waiting else ("daily","index_daily","ths_daily")
        turns = (item for batch in zip_longest(*(lanes[api] for api in order_of_feeds))
                 for item in batch if item is not None)
        if waiting:
            turns=chain(turns,lanes["ths_daily"])
        checked_codes, verified_aliases = [], {}
        for _, (api, kind, code) in zip(range(EXACT_LIMIT-len(tried)), turns):
            if not writable:
                break
            rows = fetch(api, {"ts_code": code, "start_date": compact, "end_date": compact},
                         exact=code, sample=code in inactive)
            if rows is not None:
                checked_codes.append("daily|%s|%s" % (day, code))
            store_rows(kind,api,{code},rows)
            if kind=="sector" and api=="index_daily" and code in CSI and rows==[]:
                try:
                    confirmed = verified_index_history(db,code,day,fetch)
                except (OSError,sqlite3.Error) as exc:
                    issues["daily"] = failure_code(exc)
                    writable = False
                    break
                if confirmed:
                    verified_aliases[code] = confirmed
        if ledger is not None:
            try:
                ledger.attempted("quote", checked_codes, window=sweep.hour)
            except (OSError,sqlite3.Error) as exc:
                issues["ledger"] = failure_code(exc)
        settlement = {}
        if ledger is not None:
            try:
                settlement["daily_ledger"] = reconcile_daily(db, ledger, now, day=day, suspended=suspended,retired=retired)
                if now.hour==19 or verified_aliases:
                    settlement["prior_ledger"] = reconcile_daily(db, ledger, now, before=day,retired=retired)
            except (OSError,sqlite3.Error) as exc:
                issues["ledger"] = failure_code(exc)
        if request is not None:
            assets, present, missing, dormant = inspect(db, state, day, listed)
        valuation_before = missing_valuation(output, assets, present, day) if request is not None else {}
        for kind, codes in valuation_before.items():
            if kind == "stock":
                codes = codes - suspended
            if not codes:
                continue
            api, fields = APIS[kind]
            saved_fields = FIELDS.get(api)
            FIELDS[api] = ",".join(("ts_code", "trade_date", *fields))
            try:
                rows = (sw_rows if kind=="sector" and sw_rows is not None else
                        fetch(api, {"trade_date":compact}, stage="valuation"))
                additions = normalized_rows(kind, rows or [], day)
                # A market-wide publication occasionally omits a valid symbol.
                # Retry the remaining small set by exact code within the same quota.
                pending = codes-additions.keys()
                attempted = sweep.tried(("valuation/"+c for c in pending),"valuation")
                universe = assets["sw" if kind=="sector" else kind]
                used = {c for c in universe if "valuation/"+c in attempted}
                expected = sorted(pending-used, key=lambda c: (sweep.attempts.get("valuation/"+c,""),c))
                if mapping(output/snapshot_name(kind)).get("trade_date") == day:
                    for code in expected[:max(0,VALUATION_EXACT_LIMIT-len(used))]:
                        exact = fetch(api, {"ts_code":code,"start_date":compact,"end_date":compact},
                                      stage="valuation", exact="valuation/"+code)
                        if exact is not None:
                            valid = normalized_rows(kind, [row for row in exact if row.get("ts_code")==code], day)
                            additions.update(valid)
            finally:
                if saved_fields is None:
                    FIELDS.pop(api, None)
                else:
                    FIELDS[api] = saved_fields
            try:
                save_snapshot(output/snapshot_name(kind), kind, day, additions)
            except (OSError,sqlite3.Error) as exc:
                issues["valuation"] = failure_code(exc)
                sweep.bulk.pop("valuation/"+api,None)
        if request is not None:
            try:
                publish_closes(db, state, source, day, now)
            except (OSError,sqlite3.Error) as exc:
                issues["daily"] = failure_code(exc)
        minute_recovery = mapping(private/"stock-minute-recovery-report.json")
        if minute_recovery.get("trade_date") != day:
            minute_recovery = {}
        remaining=Counter(history[code] for codes in missing.values() for code in codes if code in history)
        points, ths_estimates = estimate_coverage(db,day,missing.get("ths",()))
        next_check = next_window(now)
        out = {"trade_date":day, "checked_at":now.isoformat(), "next_check":next_check,
               "daily":{key:{"expected":len(codes)-int(key=="stock")*len(retired),
                             "missing":sorted(missing[key]-excluded if key=="stock" else missing[key]),
                             "new":len(missing_before[key] & present[key])}
                        for key,codes in assets.items()},
               "stock_full_session_suspensions": sorted(suspended & assets["stock"]),
               "delisted_before_session": retired,
               "verified_aliases":{**(report.get("verified_aliases",{}) if report.get("trade_date")==day else {}),
                                    **verified_aliases},
               "undated_stock_universe": not bool(assets["stock"]),
               "ths_unpublished_over_30_days":sorted(dormant),
               "valuation_missing":{key:sorted(codes-suspended if key=="stock" else codes)
                                    for key,codes in missing_valuation(output,assets,present,day).items()},
               "stock_archives":{"files":len(list((private/"stock-batches"/day).glob("*.json.gz"))),
                                 "prices_imported":db.execute("SELECT count(*) FROM board_source_files WHERE day=? AND prices_saved=1",(day,)).fetchone()[0]},
               "stock_intraday":{"observed_symbols":observed_stocks(db,day),
                                 "primary_minute_series_complete":minute_recovery.get("complete_stock_minutes")},
               "board_intraday":{"observed_symbols":db.execute("SELECT count(DISTINCT code) FROM constituent_minutes WHERE day=?",(day,)).fetchone()[0],
                                 "estimates_from_primary_minutes":minute_recovery.get("boards_recovered")},
               "gap_details":{code:dict(history=history[code], last_daily=last_dates[code],
                                         last_exact=sweep.checked.get(code), next_check=next_check,
                                         estimate_points=points.get(code))
                              for group in missing.values() for code in sorted(group) if code in history},
               "requests":dict(sweep.tries), "reused_replies":sweep.reused,
               "last_exact":sweep.checked, "last_attempt":sweep.attempts,
               "last_bulk":sweep.bulk, "ths_rotation":sweep.rotation, **settlement}
        try:
            out["index_minutes"] = minute_status(state, source, day, now, ledger, refresh=request is not None)
            if "ledger_error" in out["index_minutes"]:
                issues["ledger"] = out["index_minutes"].pop("ledger_error")
            status = out["index_minutes"].get("status")
            if status in ("queue_busy", "not_ready"):
                issues["minutes"] = status
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
            issues["minutes"] = failure_code(exc)
            out["index_minutes"] = {"status":issues["minutes"]}
        checks = list(report.get("checks", [])) if report.get("trade_date")==day else []
        checks.append(dict(at=now.isoformat(), local=request is None, issues=issues, daily={kind:dict(new=v["new"],missing=len(v["missing"]))
                    for kind,v in out["daily"].items()}, exact=len(checked_codes),
                    prior_daily={k:remaining[k] for k in ("no_history","older","recent")},
                    minute_gaps=out["index_minutes"].get("remaining_clock_minutes"),
                    ths_estimates=ths_estimates,
                    delisted=len(retired), suspensions=len(out["stock_full_session_suspensions"])))
        out["checks"] = recent_checks(checks,day)
        publish(private/"evening-gap-report.json", out)
        private_fields = {"daily","last_exact","last_attempt","last_bulk","ths_rotation","gap_details",
                          "ths_unpublished_over_30_days","valuation_missing"}
        print(json.dumps({key:value for key,value in out.items() if key not in private_fields},ensure_ascii=False),flush=True)
        print(json.dumps({key:{**data,"missing":len(data["missing"])} for key,data in out["daily"].items()}),flush=True)
    return out


def failure_code(exc):
    return "database_busy" if locked(exc) else "database_error" if isinstance(exc, sqlite3.Error) else "unavailable"


@bounded_writes()
def run(state, source, day, now, request, ledger=None, *, scheduled=False):
    """A short, independent attempt journal survives a worker timeout or a failed sweep."""
    now = shanghai_now(now)
    path = state/"asset-research/evening-gap-health.json"
    try:
        old = mapping(path)
    except (OSError, ValueError):
        old = {}
    prior_runs = old.get("runs", [])
    checks = prior_runs if old.get("trade_date")==day else []
    issues = {}
    for prior in checks:
        if prior.get("status") == "running":
            # Only one sweep can own evening-gap.lock.
            prior["status"] = "interrupted"
    entry = dict(at=now.isoformat(), status="running", issues=issues, local=request is None)
    success = old.get("last_success")
    local_success = old.get("last_local_success")
    if "last_local_success" not in old:
        # Legacy local replays used to replace the upstream success timestamp.
        finished = [r for r in prior_runs if r.get("status")=="ready"]
        local_success = next((r["at"] for r in reversed(finished) if r.get("local") and r.get("at")),None)
        if success and success==local_success:
            success = next((r["at"] for r in reversed(finished) if r.get("local") is False and r.get("at")),None)
    health = dict(trade_date=day, last_success=success, last_local_success=local_success,
                  runs=recent_checks(checks+[entry],day))
    started = time.monotonic() if scheduled else None

    def record(report=None):
        publish(path, health)
        if scheduled and request is not None:
            slot = dict(entry)
            if slot["status"] != "running":
                slot["finished_at"] = (now + timedelta(seconds=time.monotonic()-started)).isoformat()
            if report and "daily" in report:
                slot["missing"] = sum(len(r["missing"]) for r in report["daily"].values())
            try:
                save_slot(path.parent, day, slot, publish)
            except (OSError, ValueError, TypeError, RecursionError) as exc:
                # Keep the primary report and the independent attempt health usable.
                print("Evening history unavailable:", type(exc).__name__, flush=True)

    record()
    try:
        out = _daily(state, source, day, now, request, ledger, issues)
    except Exception as exc:
        entry["status"] = "failed"
        issues["sweep"] = failure_code(exc)
        record()
        raise
    entry["status"] = "partial" if issues else "ready"
    if not issues:
        health["last_local_success" if request is None else "last_success"] = now.isoformat()
    record(out)
    return out


def main():
    parser = ArgumentParser()
    parser.add_argument("mode", choices=("session", "latest"))
    parser.add_argument("--local", action="store_true", help="Reconcile and report from local records only")
    args = parser.parse_args()
    now = shanghai_now()
    day = session(now, args.mode)
    if not day:
        return
    with (STATE/"asset-research/evening-gap.lock").open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("An evening recovery is already running", flush=True)
            return
        if args.local:
            run(STATE,mapping(SOURCE),day.isoformat(),now,None,ledger=GapLedger(state=STATE))
            return
        token = primary_token()
        FIELDS["daily"] = "ts_code,trade_date,close,pre_close,pct_chg"
        run(STATE,mapping(SOURCE),day.isoformat(),now,RelayRequest(token),ledger=GapLedger(state=STATE),
            scheduled=args.mode=="session")


if __name__ == "__main__":
    main()
