"""Incremental refresh at the end of an existing valuation publication.

Keep account access, quotes and user page loads out of this path. Public tables
only cover missing ranges and provide HK disclosures. A direct gateway record
wins at the same security / ex-date / reporting period.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
import json
from time import monotonic, sleep

from pipeline.calendar import shanghai_now
from pipeline.stock_api import _Client, _Failure
from relay_common import relay_guard
from distribution_sources import page, read, save, day
from cash_distributions import (cache_root, publish_directory, locked, FIELDS,
                                FUND, STOCK, MARKETS)

FEEDS = {'cn': 'dividend', 'fund': 'fund_div'}


class DistributionClient(_Client):
    request_fields = FIELDS

    def reserve(self, api, options):
        with relay_guard():
            return super().reserve(api, options)


def fetch_primary(api, params):
    now = shanghai_now()
    if not outside_market(now):
        raise _Failure('live_work_first', deferred=True)
    return DistributionClient(None, dict(max_requests=1, min_interval_seconds=6,
                                        timeout_seconds=13, budget_seconds=23), now).request(api, params)


def outside_market(now):
    return now.weekday() >= 5 or now.time() < time(8, 25) or now.time() >= time(16, 25)


def store_rows(base, market, rows, name, now, *, expect=None):
    if market not in FEEDS or not isinstance(rows, list) or not name.isascii() or not name.replace('-', '').isalnum():
        raise ValueError('invalid primary batch')
    if expect and len(rows) >= 2000:
        raise ValueError('unverified primary page')
    allowed = FIELDS[FEEDS[market]].split(',')
    pattern = FUND if market == 'fund' else STOCK
    checked = []
    for row in rows:
        if not isinstance(row, dict) or not pattern.fullmatch(row.get('ts_code') or ''):
            continue
        if expect:
            key, requested = expect
            actual = day(row.get(key)) if key != 'ts_code' else row.get(key)
            if actual != requested:
                raise ValueError('primary filter ignored')
        if row.get('div_proc') == '实施' and day(row.get('ex_date') or row.get('net_ex_date')):
            checked.append({k: row.get(k) for k in allowed})
    path = base/'primary'/market/f'{name}.gz'
    if not checked and path.is_file() and read(path)['rows']:
        return 0
    save(path, dict(source=market, rows=checked, updated=now.isoformat(timespec='seconds')))
    return len(checked)


def primary_date(base, market, key, stamp, now, fetch=fetch_primary):
    raw = fetch(FEEDS[market], {key: stamp.replace('-', '')})
    return store_rows(base, market, raw, key.replace('_','')+'-'+stamp, now, expect=(key, stamp))


def update_dates(base, now, fetch=fetch_primary, budget=110):
    """Recheck late announcements and fill interrupted receipt days first."""
    start = monotonic()
    affected = set()
    requests = 0
    for back in range(8):
        stamp = (now.date()-timedelta(days=back)).isoformat()
        for key, market in (('ex_date', 'cn'), ('ex_date', 'fund'), ('imp_ann_date', 'cn'), ('ann_date', 'fund')):
            if requests >= 10 or monotonic() - start > budget:
                return requests
            if market in affected:
                continue
            path = base/'primary'/market/(key.replace('_', '')+'-'+stamp+'.gz')
            if path.is_file():
                last = datetime.fromtimestamp(path.stat().st_mtime, tz=now.tzinfo)
                if back >= 2 or last.date() == now.date() and last.hour >= (21 if now.hour >= 21 else 16 if now.hour >= 16 else 0):
                    continue
            try:
                requests += 1
                primary_date(base, market, key, stamp, now, fetch)
            except _Failure as exc:
                print('cash primary deferred', market, key, exc.code, flush=True)
                if exc.code in ('rate_limited', 'gate_unavailable', 'live_work_first'):
                    return requests
                affected.add(market)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                print('cash primary deferred', market, key, type(exc).__name__, flush=True)
                affected.add(market)
    return requests


def pending_dates(base, now, market='cn'):
    """New distributions first, then the most effective historical dates.

    Request only ex-dates found in real announcements. A confirmed empty
    response need not be polled every night. Recent releases are checked
    separately by update_dates, including after an empty response.
    """
    path = base/'unresolved-pay.gz'
    if not path.exists():
        return []
    candidates = read(path)[market]
    if not isinstance(candidates, dict):
        raise ValueError('cash backlog')
    recent = (now.date()-timedelta(days=45)).isoformat()
    previous = (now.date()-timedelta(days=375)).isoformat()
    ready = []
    for stamp, count in candidates.items():
        if day(stamp) != stamp or type(count) is not int or count <= 0:
            continue
        stored = base/'primary'/market/('exdate-'+stamp+'.gz')
        if stored.is_file():
            last = datetime.fromtimestamp(stored.stat().st_mtime, tz=now.tzinfo)
            if now-last < timedelta(days=7 if stamp >= recent else 60):
                continue
        ready.append((stamp >= recent, stamp >= previous, count, stamp))
    return [row[-1] for row in sorted(ready, reverse=True)]


def backfill_dates(base, now, fetch=fetch_primary, *, limit=16, budget=135, market='cn'):
    if not outside_market(now):
        return 0
    start = monotonic()
    requests = 0
    for stamp in pending_dates(base, now, market):
        if requests >= limit or monotonic()-start >= budget:
            break
        try:
            requests += 1
            primary_date(base, market, 'ex_date', stamp, now, fetch)
        except _Failure as exc:
            print('cash archive deferred', exc.code, flush=True)
            break
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print('cash archive deferred', type(exc).__name__, flush=True)
            break
    return requests


def _recent_key(market, row):
    if market == 'cn':
        return (row['SECUCODE'], row['REPORT_DATE'], row['EX_DIVIDEND_DATE'])
    if market == 'hk':
        return (row['SECURITY_CODE'], row['YEAR'], row['REPORT_TYPE'], row['EX_DIVIDEND_DATE'], row.get('NOTICE_DATE'))
    return row[0], row[3]


def update_disclosures(base, now, fetch=page, delay=4):
    """One recent, independently timestamped snapshot. Keep earlier successful dates."""
    touched = 0
    for market in ('hk', 'cn', 'fund'):
        path = base/'recent'/market/f'{now.year}.gz'
        previous = read(path) if path.exists() else {}
        if previous.get('updated', '')[:10] == now.date().isoformat():
            continue
        try:
            if touched:
                sleep(delay)
            touched += 1
            total, rows = fetch(market, now.year, 1, recent=True)
            if not rows:
                continue
            if market == 'fund':
                # Large clustered distributions can span more than one page.
                for n in range(2, min(total, 4)+1):
                    if (day(rows[-1][3]) or '') < (now.date()-timedelta(days=2)).isoformat():
                        break
                    sleep(delay)
                    count, more = fetch(market, now.year, n, recent=True)
                    if total != count or not more:
                        raise ValueError('unstable fund snapshot')
                    rows.extend(more)
            joined = {_recent_key(market, r): r for r in previous.get('rows', ())}
            joined.update((_recent_key(market, r), r) for r in rows)
            save(path, dict(source=market, rows=list(joined.values()), updated=now.isoformat(timespec='seconds')))
        except (ValueError, TypeError, OSError, KeyError, IndexError) as exc:
            print('cash recent deferred', market, type(exc).__name__, flush=True)
            if getattr(exc, 'code', 0) in (403, 429):
                break


def new_years(base, now):
    """An explicit empty first page starts the new year. Never fabricate coverage."""
    for market in MARKETS:
        path = base/'archive'/market/f'{now.year}.gz'
        if path.exists():
            continue
        total, rows = page(market, now.year, 1)
        if total <= 1:
            save(path, dict(source=market, year=now.year, rows=rows,
                            pages=total, updated=now.isoformat(timespec='seconds')))
        sleep(4)


def refresh(state, now):
    base = cache_root(state)
    if not (base/'archive').is_dir() or not outside_market(now):
        return
    with locked(base/'update.lock'):
        update_dates(base, now)
        if now.hour >= 21 or now.weekday() >= 5:
            update_disclosures(base, now)
        try:
            new_years(base, now)
        except (OSError, TypeError, ValueError, KeyError) as exc:
            print('cash new year deferred', type(exc).__name__, flush=True)
        if now.hour >= 21 or now.weekday() >= 5:
            try:
                backfill_dates(base, now)
                backfill_dates(base, now, market='fund', limit=4, budget=36)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                print('cash archive unavailable', type(exc).__name__, flush=True)
        stats = publish_directory(state, now.date().isoformat())
        print('cash distributions', json.dumps(stats, separators=(',', ':')), flush=True)
