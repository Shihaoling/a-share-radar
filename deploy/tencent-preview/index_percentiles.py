"""Small index percentile board. Read only the existing dated, raw archives.

The regular screening table retains its 13 completed month comparisons. This
separate publication provides longer horizons without loading hundreds of
detail charts or delaying a live quote request.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
import re
from statistics import median

from cycle_history import CSI_ALIASES, LAUNCH, finite, read_series, sqlite_read, unpack
from relay_common import STATE
from relay_quotes import publish

PERIODS = (1, 3, 5, 10, 0)
FIRST = '2015-01-01'
LOCAL = timezone(timedelta(hours=8))
MONTHLY = {'HSI', 'HKTECH', 'HKAH', 'IXIC'}
FOREIGN = MONTHLY | {'DJI', 'SPX'}
NATIVE = re.compile(r'[0-9]{6}\.(?:SH|SZ)')
ISSUER = re.compile(r'(?:[A-Z][0-9]{5}|[0-9]{6})\.(?:CNI|CSI)')
KEYS = ('pe_ttm', 'pe', 'pb')


@lru_cache(maxsize=16384)
def iso(value):
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def start_date(as_of, years):
    if not years:
        return FIRST
    end = date.fromisoformat(as_of)
    try:
        return end.replace(year=end.year-years).isoformat()
    except ValueError:  # Feb 29
        return end.replace(year=end.year-years, day=28).isoformat()


def describe(series, key, monthly=False):
    """Midrank among earlier positive observations. Never rank against peers."""
    if not series:
        return None
    latest = max(series)
    value = series[latest]
    # Official daily HSI reports only extend over part of the archive. Keep
    # equal month weights throughout, including years with just one report/month.
    prior = {stamp: series[stamp] for stamp in sorted(series) if stamp < latest}
    if monthly:
        ends = {d[:7]: d for d in prior if d[:7] < latest[:7]}
        prior = {d: prior[d] for d in ends.values()}
    positive = [(d, x) for d,x in prior.items() if finite(x) and x > 0]
    stats = {}
    for years in PERIODS:
        lower = start_date(latest, years)
        sample = [(d,x) for d,x in positive if d >= lower]
        values = [x for _,x in sample]
        n = len(values)
        pct = None
        if n >= 3 and finite(value) and value > 0:
            pct = round(100 * (sum(x < value for x in values) +
                               .5 * sum(x == value for x in values)) / n, 2)
        detail = dict(rank=pct, count=n)
        if sample:
            detail.update(first=sample[0][0], last=sample[-1][0],
                          low=min(values), high=max(values), median=round(median(values), 6))
        stats[str(years)] = detail
    return dict(field=key, value=value, date=latest, periods=stats)


def native_series(code, packet, cycle, until):
    """Same-field history only. The shorter, freshly corrected daily file wins."""
    if packet.get('code') != code or packet.get('kind') != 'index':
        raise ValueError('index history identity')
    lower = max(FIRST, LAUNCH.get(code, ''))
    data = defaultdict(dict)
    for day, fields in cycle.items():
        if iso(day) and lower <= day <= until:
            for key in KEYS:
                if finite(fields.get(key)):
                    data[key][day] = fields[key]
    for metric in packet['metrics']:
        key = metric.get('key')
        if key not in KEYS:
            continue
        seen = {}
        for row in metric['points']:
            day, value = row.get('date'), row.get('value')
            # Keep the official HSI observations. The separately published
            # price-based estimates are for its detail chart only.
            if row.get('estimated') or not finite(value) or not iso(day) or not lower <= day <= until:
                continue
            if seen.setdefault(day, value) != value:
                raise ValueError('conflicting index observations')
        data[key].update(seen)
    anchor = max((day for field in data.values() for day in field), default=None)
    if not anchor:
        return None, None
    # Prefer rolling PE when both measures are current. Where only the
    # provider PE applies, compare it solely with earlier values of that field.
    candidates = [k for k in ('pe_ttm', 'pe') if anchor in data[k]]
    pe_key = next((k for k in candidates if data[k][anchor] > 0), candidates[0] if candidates else None)
    pe = describe(data[pe_key], pe_key, code in MONTHLY) if pe_key else None
    pb = describe(data['pb'], 'pb', code in MONTHLY) if anchor in data['pb'] else None
    return pe, pb


def issuer_pe(code, record, until):
    """Issuer rows are [date, rolling PE, yield, PE anchor, yield method]."""
    if code != str(record['code'])+'.'+str(record['source']) or not ISSUER.fullmatch(code):
        raise ValueError('issuer identity')
    lower = record.get('launch') or FIRST
    if not iso(lower):
        raise ValueError('issuer launch')
    series = {}
    for day, pe, _, anchor, _ in record['rows']:
        if anchor or not finite(pe) or not iso(day) or not max(lower,FIRST) <= day <= until:
            continue
        if series.setdefault(day, pe) != pe:
            raise ValueError('conflicting issuer observations')
    return describe(series, 'pe_ttm')


def load(path):
    return json.loads(path.read_bytes())


def directory(state):
    data = load(state/'request-usage/public-index-directory.json')
    if data.get('schema') != 1:
        raise ValueError('index directory')
    names = {}
    for key in ('index','reference'):
        for code, name, *_ in data[key]:
            expected = (NATIVE.fullmatch(code) or code in FOREIGN) if key == 'index' else ISSUER.fullmatch(code)
            if (not expected or code in names or not isinstance(name, str)
                    or not 1 <= len(name.strip()) <= 120 or re.search(r'[\x00-\x1f<>]', name)):
                raise ValueError('invalid index entry')
            names[code] = name
    if not 6 <= len(data['index']) <= 2048 or not 1 <= len(data['reference']) <= 4096:
        raise ValueError('incomplete directory')
    return names


def build(state, until):
    names = directory(state)
    cycles = state/'asset-research/cycles/cycles.sqlite3'
    issuers = state/'asset-research/issuer-series/benchmarks.sqlite3'
    items = []
    with closing(sqlite_read(cycles)) as quotes, closing(sqlite_read(issuers)) as archive:
        for code, name in names.items():
            if CSI_ALIASES.get(code) in names:
                continue
            aliases = [k for k,v in CSI_ALIASES.items() if v == code and k in names]
            if ISSUER.fullmatch(code):
                group = 'reference'
                match = archive.execute('SELECT body FROM benchmarks WHERE ticker=?', (code[:6],)).fetchone()
                if not match:
                    raise ValueError('incomplete issuer series')
                pe, pb = issuer_pe(code, unpack(match[0]), until), None
            else:
                group = 'hk' if code.startswith('HK') or code == 'HSI' else 'us' if code in FOREIGN else 'cn'
                packet = load(state/'quote-output/valuation-history/index'/(code+'.json'))
                series = {} if group != 'cn' else read_series(quotes,'index',code,feeds={'index_dailybasic'})[0]
                pe,pb = native_series(code, packet, series, until)
            items.append(dict(code=code, name=name, group=group, aliases=aliases,
                              frequency='month' if code in MONTHLY else 'day', pe=pe, pb=pb))
    if not all(any(s[k] for s in items) for k in ('pe', 'pb')):
        raise ValueError('missing index measures')
    return dict(schema=1, start=FIRST, windows=list(PERIODS), items=items)


def refresh(state=STATE, *, out=None, until=None):
    today = until or datetime.now(LOCAL).date().isoformat()
    target = out or state/'quote-output/index-percentiles.json'
    packet = build(state, today)
    if target.exists():
        previous = load(target)
        check_coverage(previous['items'], packet['items'])
    publish(target, packet)
    if target.stat().st_mode & 0o777 != 0o644:
        target.chmod(0o644)
    return packet


def check_coverage(before, after):
    """Do not overwrite a full board when one input is temporarily truncated."""
    if len(after) < .95*len(before):
        raise ValueError('index coverage regression')
    by_code = {r['code']: r for r in after}
    for key in ('pe','pb'):
        if sum(bool(r[key]) for r in after) < .95*sum(bool(r[key]) for r in before):
            raise ValueError('valuation coverage regression')
    for row in before:
        other = by_code.get(row['code'])
        if not other:
            continue
        for key in ('pe','pb'):
            a,b = row[key],other[key]
            if a and b and a['field']==b['field'] and (b['date'] < a['date'] or
                    b['periods']['0']['count'] < .9*a['periods']['0']['count']):
                raise ValueError('older or truncated index archive')


if __name__ == '__main__':
    board = refresh()
    print('index history board', len(board['items']))
