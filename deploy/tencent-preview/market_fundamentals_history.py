"""Fill the market overview's rolling three-year history using idle primary-source slots."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, closing
from datetime import date, time
import fcntl
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from history_cadence import IDLE, idle_until, scheduled_idle

# The combined timer also offers spare cross-section slots every weekend.
# Do not import the collectors or deserialize three years on an idle tick.
if __name__ == "__main__" and len(sys.argv)==1 and scheduled_idle(os.environ.get("RADAR_SERVICE_GATE_FILE")):
    raise SystemExit(0)

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from pipeline.data_service import _read, _window, reserve_request
from pipeline.request_policy import read_policy
from pipeline.stock_api import _Client, _Failure
import market_fundamentals as market
from recovery_priority import DEFER_AFTER_SECONDS, DEFER_UNTIL_SECONDS, RECENT_OBSERVATION_SECONDS
from research_valuation import read_packet
from relay_common import STATE
from relay_quotes import publish

EXCHANGE_APIS = ("margin", *market.SECTIONS)
RECEIPTS = (*EXCHANGE_APIS, *(api + suffix for api in market.SECTIONS for suffix in ("-vol","-amount")), "daily-volume", "daily-support", "stock-totals", "szse-market-cap")
BATCH_DAYS = 35  # Even the Shenzhen report with all categories stays below its 2,000-row cap.
PAGE_SIZE = 6000


def history_window(now):
    end = previous_trading_day(now.date(), include_today=now.time() >= time(17, 10))
    if end is None:
        raise ValueError("unverified trading calendar")
    today = now.date().isoformat()
    return [day for day in market.history_sessions(end) if day < today]


def protected_session(now):
    clock = now.time().replace(tzinfo=None)
    if time(12, 5) <= clock < time(12, 50):
        return False  # Shared Shanghai and Hong Kong lunch interval.
    return is_trading_day(now.date()) is not False and time(8, 50) <= clock < time(16, 40)


@contextmanager
def idle_lock(path, reason="collector_busy"):
    with path.open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _Failure(reason, deferred=True) from None
        yield


def urgent_gaps(path, now, *, include_index_minutes=True):
    if not path.exists():
        return False
    stamp = now.timestamp()
    # Read the priority ledger without advancing its counters or queuing behind writers.
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0)) as db:
            db.execute("PRAGMA query_only=ON")
            extra = "" if include_index_minutes else " AND gap_key NOT GLOB 'index_minute|*'"
            return bool(db.execute("""SELECT 1 FROM recovery_gaps WHERE resolved_at IS NULL AND kind='quote'
                AND missing_since BETWEEN ? AND ? AND last_seen >= ?""" + extra + " LIMIT 1",
                (stamp - DEFER_UNTIL_SECONDS, stamp - DEFER_AFTER_SECONDS,
                 stamp - RECENT_OBSERVATION_SECONDS)).fetchone())
    except sqlite3.Error as error:
        print("priority ledger", getattr(error, "sqlite_errorname", type(error).__name__), flush=True)
        raise _Failure("priority_ledger_unavailable", deferred=True) from None


FAST_SECONDS = (18, 28, 50)


def extra_slot(now):
    return any(start <= now.second <= start + 3 for start in FAST_SECONDS)


def weekend_backlog(now, status):
    """Use spare weekend capacity only for a material cross-section backlog."""
    if now.weekday() < 5 or is_trading_day(now.date()) is not False:
        return False
    coverage = status.get("coverage") or {}
    total = status.get("expected_sessions") or 0
    if not isinstance(coverage, dict) or type(total) is not int:
        return False
    return any(type(coverage.get(field)) is int and total - coverage[field] >= 8
               for field in ("float_market_cap", "trading_amount"))


def check_history_slot(now, *, accelerated=False):
    if protected_session(now):
        raise _Failure("protected_market_session", deferred=True)
    if accelerated and extra_slot(now):
        # Keep the feed collectors' next starts independent of history reads.
        if ((18 <= now.second <= 21 and now.minute % 10 in (0, 1, 3))
                or (28 <= now.second <= 31 and now.minute % 10 == 3)
                or (50 <= now.second <= 53 and (now.minute in (26, 56)
                    or (now.hour, now.minute) in ((8, 42), (12, 22), (15, 27), (18, 27), (21, 27))))):
            raise _Failure("scheduled_priority_job", deferred=True)
        return
    early = 8 <= now.second <= 10
    if not early and not 40 <= now.second <= 44:
        raise _Failure("missed_history_slot", deferred=True)
    if early:
        # News :19 and routine fund requests :13 remain ahead of history.
        if ((now.minute % 10 in (0, 1) and now.second >= 9)
                or (now.hour, now.minute) in ((19, 7), (21, 23), (6, 13))):
            raise _Failure("scheduled_priority_job", deferred=True)
        if now.hour not in range(9, 16):
            # Off-hours training collection is due at :07. Skip the early slot
            # if the regular collector is still starting or working on its batch.
            try:
                unit = subprocess.run(["systemctl", "is-active", "ashare-training-news@collect.service"],
                                      capture_output=True, text=True, timeout=0.5)
            except (OSError, subprocess.TimeoutExpired):
                raise _Failure("priority_service_unknown", deferred=True) from None
            if unit.stdout.strip() != "inactive":
                raise _Failure("scheduled_priority_job", deferred=True)
    elif ((now.minute == 17 and 7 <= now.hour <= 22)
            or (now.minute in (26, 56) and (6 <= now.hour <= 8 or 17 <= now.hour <= 23))
            or (now.hour, now.minute) in ((5, 19), (22, 51))):
        raise _Failure("scheduled_priority_job", deferred=True)


class HistoryClient(_Client):
    request_fields = market.COLUMNS

    def __init__(self, cache, gate, ledger, now):
        super().__init__("", {"max_requests": 1, "timeout_seconds": 15, "budget_seconds": 18}, now)
        self.cache, self.gate, self.ledger = cache, gate, ledger
        self.admission_at = None

    def reserve(self, api, options):
        now = shanghai_now()
        self.admission_at = now.isoformat(timespec="milliseconds")
        accelerated = (api in ("daily", "daily_basic", "index_daily") and weekend_backlog(
            now, read_packet(self.cache / "history/status.json")))
        check_history_slot(now, accelerated=accelerated)
        if urgent_gaps(self.ledger, now):
            raise _Failure("urgent_quote_gap", deferred=True)
        # Hold both probes only during admission. The ordinary queue can take its network
        # lock while the historical response is in flight. Never sleep on shared spacing.
        with idle_lock(self.cache / "collector.lock"), idle_lock(self.gate.with_suffix(".lock"), "source_queue_busy"):
            try:
                state = _read()
                stamp = now.timestamp()
                starts, _ = _window(state, stamp)
                mark = self.cache / "history/last-reservation.json"
                previous = read_packet(mark).get("started_at", 0)
                events = state.get("usage", {}).get("recent", [])
                latest = max((r["started_at"] for r in events if r.get("worker") == "market_fundamentals_history"),
                             default=0)
                last_window = [r for r in events if r.get("worker") == "market_fundamentals_history"
                               and r["started_at"] > stamp - 60]
                # Preserve the regular single-start budget on trading days, during
                # cooldowns and when a recent historical request failed.
                if any(r.get("outcome") not in ("ok", "success") for r in last_window):
                    accelerated = False
                if (stamp - max(previous, latest) < (8 if accelerated else 60)
                        or len(last_window) >= (5 if accelerated else 1)):
                    raise _Failure("history_minute_budget", deferred=True)
                if stamp - state.get("last", 0) < 8 or len(starts) >= max(0, read_policy()["limit_60s"] - 2):
                    raise _Failure("priority_traffic", deferred=True)
                cooldown, gap, reason, event = reserve_request(api, self.interval, 0.001, **options)
                if event is not None:
                    saved = _read().get("usage", {}).get("recent", [])
                    started = next(r["started_at"] for r in reversed(saved) if r["id"] == event)
                    publish(mark, {"started_at": started, "event": event})
            except (OSError, ValueError, KeyError, TypeError, StopIteration):
                raise _Failure("gate_unavailable", deferred=True) from None
        if reason or gap:
            raise _Failure("shared_spacing" if gap or reason == "budget_exhausted" else reason,
                           cooldown, deferred=True)
        return event


def merged_receipts(cache, stored, allowed):
    records = {}
    for key in RECEIPTS:
        records[key] = {day: values for day, values in stored.get(key, {}).items() if day in allowed}
        for day, values in read_packet(cache / f"{key}.json").items():
            if day in allowed:
                old = records[key].get(day, {})
                if key == "daily-volume":
                    # Earlier collectors only knew about share counts. Do not discard
                    # verified turnover amounts and breadth on every checkpoint load.
                    values = {ex: ({**old[ex], **value} if old.get(ex, {}).get("count") == value.get("count")
                                   and ex in old else value) for ex, value in values.items()}
                records[key][day] = {**old, **values}
    # Existing research archives sometimes provide documented regular share volume
    # but no separately reported after-hours field. They can seed the pre-field era
    # only; assemble still requires matching stock counts for both exchanges.
    imported = read_packet(cache / "history/imported-volume.json")
    for day, parts in imported.items():
        if day not in allowed or day >= "2026-07-06" or not isinstance(parts, dict):
            continue
        if all(isinstance(parts.get(ex), dict) and type(parts[ex].get("count")) is int
               and parts[ex]["count"] >= minimum and market.number(parts[ex].get("regular"))
               for ex, minimum in (("SH", 1800), ("SZ", 2300))):
            records["daily-volume"].setdefault(day, {ex: {"count": parts[ex]["count"], "regular": parts[ex]["regular"]}
                                                    for ex in ("SH", "SZ")})
    return records


def reuse_snapshots(snapshots, allowed, stocks, seen, limit=12):
    floats = read_packet(snapshots / "liquidity-daily_basic.json")
    for path in sorted(snapshots.glob("stock-????-??-??.json"), reverse=True):
        day = path.stem[6:]
        existing = stocks.get(day, {})
        if day not in allowed or (existing.get("pb") and (existing.get("float_market_cap") or floats.get("date") != day)):
            continue
        stat = path.stat()
        version = [stat.st_size, stat.st_mtime_ns, floats.get("date") == day]
        if seen.get(day) == version:
            continue
        if limit == 0:
            break
        limit -= 1
        snapshot = read_packet(path)
        if snapshot.get("trade_date") == day:
            candidate = market.snapshot_totals(snapshot, floats, day)
            if market.broad_snapshot(candidate) and candidate["pe_count"] and candidate["dividend_count"]:
                stocks[day] = {**existing, **candidate}
        seen[day] = version


def previous_rows(private, output, allowed):
    result = {}
    for path in (private / "rows.json", output):
        for row in read_packet(path).get("history", []):
            day = row.get("date")
            if day in allowed:
                stored = result.setdefault(day, {"date": day})
                if row.get("market_cap") is not None:
                    stored.pop("market_cap_basis", None)
                stored.update({k: v for k, v in row.items() if v is not None})
    return result


def next_task(days, records, previous, retry, now, range_only=()):
    def missing(api, day, section):
        row = previous.get(day, {})
        if api == "margin":
            return row.get("financing_balance") is None and not set(market.EXCHANGES) <= records[api].get(day, {}).keys()
        if api in market.SECTIONS:
            keys = {section} if section else set(market.SECTIONS[api])
            return ((row.get("market_cap") is None and not keys <= records[api].get(day, {}).keys()) or
                    (row.get("trading_volume") is None and not keys <= records[api + "-vol"].get(day, {}).keys()))
        stocks = records["stock-totals"].get(day, {})
        if api == "daily_basic":
            return not stocks and any(row.get(k) is None for k in ("market_cap", "pe_ttm", "dividend_yield"))
        if row.get("trading_volume") is not None or not stocks:
            return False
        if all(set(parts) <= records[name + "-vol"].get(day, {}).keys() for name, parts in market.SECTIONS.items()):
            return False
        return not market.matching_volume_coverage(records["daily-volume"].get(day, {}), stocks["stock_counts"])

    def eligible(api, day, section=None):
        until = retry.get(api, {}).get(day, 0)
        if section:
            until = max(until, retry.get(f"{api}:{section}", {}).get(day, 0))
        return until <= now.timestamp() and missing(api, day, section)

    for api in EXCHANGE_APIS:
        if api in market.SECTIONS and api not in range_only:
            for section in market.SECTIONS[api]:
                targets = [d for d in days if eligible(api, d, section)]
                if targets:
                    return api, targets, section
            continue
        for index, day in enumerate(days):
            if eligible(api, day):
                # Three exchange rows per session, below the 4,000-row margin limit.
                size = 1200 if api == "margin" else BATCH_DAYS
                return api, [d for d in days[index:index+size] if eligible(api, d)], None
    def supplement(day):
        # Previously completed dates have a generic seven-day success cooldown.
        # A distinct marker admits one upgrade without retrying a failed receipt at each tick.
        row = previous.get(day, {})
        stocks = records["stock-totals"].get(day, {})
        if not stocks.get("stock_counts") or not market.broad_snapshot(stocks):
            return None
        if (any(stocks.get(k) is None and row.get(k) is None for k in ("float_market_cap", "pb"))
                and retry.get("fields:daily_basic", {}).get(day, 0) <= now.timestamp()):
            return "daily_basic", [day], None
        if (any(row.get(k) is None for k in ("trading_amount", "advancing_pct"))
                and retry.get("fields:daily", {}).get(day, 0) <= now.timestamp()):
            daily = records["daily-volume"].get(day, {})
            if any(daily.get(ex, {}).get(k) is None for ex in ("SH", "SZ") for k in ("amount_source", "amount", "up")):
                return "daily", [day], None
        return None

    # One upgrade for completed old receipts whose missing volume caused a
    # complete breadth reading to be discarded. Never release an error retry.
    for day in reversed(days):
        prior = previous.get(day, {})
        if (day >= market.AFTER_HOURS_SINCE and prior.get("trading_volume") is None
                and prior.get("advancing_pct") is None and day in records.get("stock-totals", {})
                and day not in records.get("daily-support", {})
                and retry.get("daily", {}).get(day, 0) > now.timestamp() + 5*86400
                and retry.get("daily-support", {}).get(day, 0) <= now.timestamp()):
            return "daily", [day], None
    # Recent paired sessions unlock the current ratio and 20-session comparison first.
    for day in reversed(days[-23:]):
        if task := supplement(day):
            return task
    # Populate the left edge and month ends first so that readers can see the
    # whole span while the remaining real daily observations are still arriving.
    anchors = {days[0], days[-1]} | {d for d, following in zip(days, days[1:]) if d[:7] != following[:7]}
    for day in sorted(days, key=lambda d: (d not in anchors, d not in anchors and d not in records["daily-volume"])):
        for api in ("daily_basic", "daily"):
            if eligible(api, day):
                return api, [day], None
    for day in sorted(days[:-23], key=lambda d: (d in anchors, d), reverse=True):
        if task := supplement(day):
            return task
    # When ordinary and after-hours figures cannot be reconciled, provide
    # a clearly separate exchange reference. Reuse the normal receipts first.
    for day in reversed(days):
        row=previous.get(day,{})
        if row.get("trading_amount") is not None or not row.get("incomplete_amount") or row.get("board_amounts"):
            continue
        for api,labels in market.SECTIONS.items():
            key=api+"-amount"
            if (not set(labels)<=records.get(key,{}).get(day,{}).keys()
                    and retry.get(key,{}).get(day,0)<=now.timestamp()):
                return api,[day],None
    return None


def collect(api, days, records, private, fetch, section=None):
    start, end = days[0].replace("-", ""), days[-1].replace("-", "")
    if api in EXCHANGE_APIS:
        params = {"start_date": start, "end_date": end}
        if section:
            params["ts_code"] = section
        rows = fetch(api, params)
        capped = len(rows) >= (2000 if api == "sz_daily_info" else 4000)
        if capped and not section:
            raise _Failure("exchange_result_truncated")
        allowed = set(days)
        for is_volume in ([False, True] if api in market.SECTIONS else [False]):
            values = market.exchange_values(api, rows, allowed, volume=is_volume)
            target = records[api + "-vol" if is_volume else api]
            for day, parts in values.items():
                target.setdefault(day, {}).update(parts)
        if api in market.SECTIONS:
            for day,parts in market.exchange_values(api,rows,allowed,amount=True).items():
                records.setdefault(api+"-amount",{}).setdefault(day,{}).update(parts)
        if section and (capped or not rows or any(
                row.get("ts_code") != section or not isinstance(row.get("trade_date"), str)
                or not start <= row["trade_date"] <= end for row in rows)):
            # Keep dated and classified receipts already validated above. Retry the
            # remaining holes in bounded date windows, never sum a truncated list.
            raise _Failure("exchange_filter_unsupported")
        return True

    # Persist full pages between slots. A second page must never reserve another
    # start during the same tick, even as the number of listed stocks grows.
    day = days[0]
    path = private / f"page-{api}-{day}.json"
    pending = read_packet(path).get("rows", [])
    rows = fetch(api, {"trade_date": start, "limit": PAGE_SIZE, "offset": len(pending)})
    if {r.get("ts_code") for r in pending} & {r.get("ts_code") for r in rows} or len(rows) > PAGE_SIZE:
        raise _Failure("stock_result_truncated")
    pending.extend(rows)
    if len(rows) == PAGE_SIZE:
        publish(path, {"rows": pending})
        return False
    if api == "daily_basic":
        values = market.daily_totals(pending, day)
        if market.broad_snapshot(values) and values["pe_count"] and values["dividend_count"]:
            records["stock-totals"][day] = {**records["stock-totals"].get(day, {}), **values}
    else:
        volumes = market.stock_volume(pending, day)
        if market.matching_volume_coverage(volumes, records["stock-totals"][day]["stock_counts"]):
            records["daily-volume"][day] = volumes
        if not all(volumes.get(ex, {}).get("amount") is not None for ex in ("SH", "SZ")):
            support = market.daily_support(pending, day, records["stock-totals"][day]["stock_counts"])
            if support:
                records.setdefault("daily-support", {})[day] = support
    return True


def run(cache, output, snapshots, now, *, fetch=None, local_only=False, days=None):
    private = cache / "history"
    private.mkdir(parents=True, exist_ok=True)
    days = history_window(now) if days is None else days
    allowed = set(days)
    checkpoint = read_packet(private / "checkpoint.json")
    records = merged_receipts(cache, checkpoint.get("records", {}), allowed)
    retry = {api: {d: t for d, t in items.items() if d in allowed and t > now.timestamp()}
             for api, items in checkpoint.get("retry", {}).items()}
    margin_retry = retry.get("margin", {})
    for day in days[-4:]:
        # Upgrade older checkpoints that deferred a just-closed date for a full week.
        if (now.date() - date.fromisoformat(day)).days <= 4 and margin_retry.get(day, 0) > now.timestamp() + 3600:
            margin_retry.pop(day)
    seen = {d: v for d, v in checkpoint.get("snapshots", {}).items() if d in allowed}
    reuse_snapshots(snapshots, allowed, records["stock-totals"], seen)
    previous = previous_rows(private, output, allowed)
    range_only = set(checkpoint.get("range_only", [])) & market.SECTIONS.keys()
    task = next_task(days, records, previous, retry, now, range_only)
    if not task:
        gaps = any(any(row.get(key) is None for key in market.METHOD) for row in (previous.get(d, {}) for d in days))
        outcome = "waiting_for_missing_data" if gaps else "up_to_date"
    else:
        outcome = "local_only" if local_only else "protected_market_session"
    spool = None
    client = None
    if task and not local_only and not protected_session(now):
        api, target, section = task
        retry_key = f"{api}:{section}" if section else api
        record_retry = False
        try:
            if fetch is None:
                if not os.environ.get("RADAR_SERVICE_GATE_FILE"):
                    raise _Failure("gate_unavailable", deferred=True)
                gate = Path(os.environ["RADAR_SERVICE_GATE_FILE"])
                client = HistoryClient(cache, gate, STATE / "recovery/gaps.sqlite3", now)
                fetch = lambda name, params: client.request_primary(name, params, bulk=True)
            finished = collect(api, target, records, private, fetch, section)
            outcome = "received" if finished else "page_saved"
            if finished:
                record_retry = True
                # A valid but partial reply may omit fields/dates. Revisit gaps without
                # getting stuck on the first unavailable historical disclosure every minute.
                retry.setdefault(retry_key, {}).update({day: now.timestamp() + (
                    3600 if api == "margin" and (now.date() - date.fromisoformat(day)).days <= 4 else 7 * 86400
                ) for day in target})
                if api not in EXCHANGE_APIS:
                    spool = private / f"page-{api}-{target[0]}.json"
        except _Failure as error:
            outcome = error.code
            if error.code == "stock_result_truncated":
                spool = private / f"page-{api}-{target[0]}.json"
            if section and error.code in ("exchange_filter_unsupported", "response_too_large"):
                range_only.add(api)
            elif not error.deferred:
                record_retry = True
                retry.setdefault(retry_key, {}).update(dict.fromkeys(target, now.timestamp() + max(3600, error.retry_seconds)))
        if record_retry and api in market.SECTIONS and not section:
            retry.setdefault(api+"-amount",{}).update({day:retry[retry_key][day] for day in target})
        if record_retry and api in ("daily_basic", "daily"):
            retry.setdefault("fields:" + api, {})[target[0]] = retry[retry_key][target[0]]
            if api == "daily":
                retry.setdefault("daily-support", {})[target[0]] = retry[retry_key][target[0]]
    publish(private / "checkpoint.json", {"records": records, "retry": retry, "snapshots": seen,
                                          "range_only": sorted(range_only)})
    if spool is not None:
        spool.unlink(missing_ok=True)
    packet = market.assemble(days, records, records["stock-totals"], now, previous.values())
    history = [row for row in packet["history"] if any(row.get(k) is not None for k in market.METHOD)]
    rows = {"history": history, "window_start": days[0], "window_end": days[-1],
            "as_of": history[-1]["date"] if history else None}
    archive_version = read_packet(private / "status.json").get("public_archive_version")
    if history:
        path = private / "rows.json"
        publish(path, rows)
        version = path.stat().st_mtime_ns
        if not output.exists() or archive_version != version:
            market.publish_history(cache, output, now)
            archive_version = version
    status = {"updated_at": now.isoformat(timespec="seconds"), "outcome": outcome,
              "public_archive_version": archive_version, "admission_at": client.admission_at if client else None,
              "target": {"api": task[0], "start": task[1][0], "end": task[1][-1],
                         **({"ts_code": task[2]} if task[2] else {})} if task else None,
              "window_start": days[0], "window_end": days[-1], "expected_sessions": len(days),
              "coverage": {key: sum(row[key] is not None for row in history) for key in market.METHOD}}
    if history and not task and outcome in IDLE:
        status["idle_until"] = idle_until(now,retry)
    publish(private / "status.json", status)
    return status


def resume_index_slot(private, now):
    """One chance at :40 after a weekend :08 deferral, never a second send."""
    if not (now.weekday() >= 5 and now.minute % 5 == 2 and 40 <= now.second <= 44):
        return False
    marker = private / "index-yield.json"
    if read_packet(marker).get("minute") != now.isoformat(timespec="minutes"):
        return False
    # Consume under worker.lock before calling the normal client. Replaying
    # this service or running late cannot add a second follow-up.
    marker.unlink(missing_ok=True)
    previous = read_packet(private / "last-reservation.json").get("started_at", 0)
    return type(previous) in (int, float) and now.timestamp() - previous >= 60


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=market.DEFAULT_CACHE)
    parser.add_argument("--output", type=Path, default=market.OUTPUT)
    parser.add_argument("--snapshots", type=Path, default=market.STOCK_SNAPSHOTS)
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    private = args.cache / "history"
    private.mkdir(parents=True, exist_ok=True)
    try:
        with idle_lock(private / "worker.lock"):
            now = shanghai_now()
            gate = os.environ.get("RADAR_SERVICE_GATE_FILE")
            asset_slot = False
            additional = extra_slot(now)
            if not args.local_only and additional:
                last = read_packet(private / "status.json")
                if (not weekend_backlog(now, last)
                        or (last.get("target") or {}).get("api") not in ("daily", "daily_basic")):
                    return
            if not args.local_only and gate and not protected_session(now) and not additional:
                from valuation_archive import step
                from benchmark_history import step as archive_benchmarks
                from index_activity import step as archive_activity

                retry = read_packet(args.snapshots / "archive-retry.json")
                first = not (args.snapshots / "index-daily/000001.SH.json").exists()
                first = first and retry.get("index:000001.SH", 0) <= now.timestamp()
                resumed = not first and resume_index_slot(private, now)
                if first or resumed or (now.minute % 5 == 2 and (now.second < 20 or now.weekday() < 5)):
                    target = previous_trading_day(now.date(), include_today=now.time() >= time(17, 10))
                    client = HistoryClient(args.cache, Path(gate), STATE / "recovery/gaps.sqlite3", now)
                    if target and not first and (now.second < 20 or resumed):
                        asset_slot = archive_benchmarks(client, args.snapshots, args.output.parent, target, now)
                        if not asset_slot:
                            asset_slot = archive_activity(client, args.snapshots, args.output.parent, target, now)
                        if (asset_slot and not resumed and now.weekday() >= 5 and 8 <= now.second <= 10
                                and client.admission_at and not client.count):
                            publish(private / "index-yield.json", {"minute":now.isoformat(timespec="minutes")})
                    if not asset_slot and not resumed:
                        asset_slot = bool(target and step(client, args.snapshots, target.isoformat(), now))
            print(run(args.cache, args.output, args.snapshots, now, local_only=args.local_only or asset_slot), flush=True)
    except _Failure as error:
        if error.code != "collector_busy":
            raise


if __name__ == "__main__":
    main()
