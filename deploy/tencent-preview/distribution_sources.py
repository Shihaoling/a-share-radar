"""Bounded read-only disclosure tables for missing ranges, without a price feed.

The primary gateway supports a single code or date but no range. Keep complete
years locally. A single bad/inconsistent page must never replace a good year.
"""
from __future__ import annotations

from datetime import date, datetime
import gzip
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

CN_FIELDS = ('SECUCODE,PRETAX_BONUS_RMB,EQUITY_RECORD_DATE,EX_DIVIDEND_DATE,'
             'REPORT_DATE,ASSIGN_PROGRESS,NOTICE_DATE,BONUS_IT_RATIO')
HK_FIELDS = ('SECURITY_CODE,NOTICE_DATE,UPDATE_DATE,REPORT_TYPE,EX_DIVIDEND_DATE,'
             'DIVIDEND_DATE,YEAR,PLAN_EXPLAIN,IS_BFP')
MAX_BYTES = 2_500_000
MAX_PAGES = 250
LOCAL = ZoneInfo('Asia/Shanghai')


def day(value):
    raw = str(value or '').strip()[:10].replace('/', '-')
    try:
        if re.fullmatch(r'[0-9]{8}', raw):
            raw = raw[:4] + '-' + raw[4:6] + '-' + raw[6:]
        if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', raw):
            return date.fromisoformat(raw).isoformat()
    except ValueError:
        pass
    return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get_public(url, params, referer):
    req = Request(url + '?' + urlencode(params), headers={
        'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json,text/plain,*/*',
        'Referer': referer})
    with build_opener(_NoRedirect()).open(req, timeout=10) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('disclosure page limit')
    return data.decode('utf-8-sig')


def fund_page(raw, year, number):
    # The endpoint wraps two arrays in script. Decode the arrays only.
    match = re.match(r'\s*var\s+pageinfo\s*=\s*(\[[0-9, ]+\]);\s*var\s+jjfh_data\s*=\s*', raw)
    if not match:
        raise ValueError('no fund table')
    pages, width, current = json.loads(match[1])
    rows, end = json.JSONDecoder().raw_decode(raw, match.end())
    if (current != number or width != 100 or not raw[end:].startswith(';var jjfh_jjgs')
            or not isinstance(rows, list) or any(not isinstance(r, list) or len(r) < 6 for r in rows)):
        raise ValueError('fund page mismatch')
    if rows and not any((day(r[3]) or '')[:4] == str(year) for r in rows):
        raise ValueError('fund year mismatch')
    # Names can be used to verify a numeric code shared by two share classes.
    return pages, [r[:6] for r in rows]


def page(market, year, number, get=get_public, *, recent=False):
    if market == 'fund':
        raw = get('https://fund.eastmoney.com/Data/funddataIndex_Interface.aspx',
                  dict(dt=8, page=number, rank='FSRQ', sort='desc', gs='', ftype='', year=year),
                  'https://fund.eastmoney.com/data/fundfenhong.html')
        return fund_page(raw, year, number)
    if market == 'cn':
        url = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
        ref = 'https://data.eastmoney.com/yjfp/'
        params = dict(reportName='RPT_SHAREBONUS_DET', columns=CN_FIELDS,
                      filter=f"(EX_DIVIDEND_DATE>='{year}-01-01')(EX_DIVIDEND_DATE<='{year}-12-31')",
                      sortColumns='EX_DIVIDEND_DATE,SECURITY_CODE,REPORT_DATE',
                      sortTypes='-1,-1,-1', source='WEB', client='WEB')
    elif market == 'hk':
        url = 'https://datacenter.eastmoney.com/securities/api/data/v1/get'
        ref = 'https://emweb.securities.eastmoney.com/'
        params = dict(reportName='RPT_HKF10_MAIN_DIVBASIC', columns=HK_FIELDS,
                      filter=f'(IS_BFP="0")(YEAR="{year}")',
                      sortColumns='UPDATE_DATE,SECURITY_CODE,NOTICE_DATE',
                      sortTypes='-1,-1,-1', source='F10', client='PC')
    else:
        raise ValueError('unknown market')
    if recent and market == 'hk':
        params['filter'] = f'(IS_BFP="0")(YEAR>="{year-1}")'
    if recent and market == 'cn':
        params.update(filter=f"(EX_DIVIDEND_DATE>='{year-1}-01-01')",
                      sortColumns='NOTICE_DATE,SECURITY_CODE,REPORT_DATE')
    params.update(pageSize=500, pageNumber=number, quoteColumns='')
    response = json.loads(get(url, params, ref))
    packet = response.get('result') or {}
    if not response.get('success') or not isinstance(packet.get('data'), list):
        raise ValueError('disclosure list unavailable')
    fields = set(params['columns'].split(','))
    if any(not isinstance(r, dict) or not fields.issubset(r) for r in packet['data']):
        raise ValueError('disclosure fields missing')
    if packet['pages'] != (packet['count'] + 499) // 500 or len(packet['data']) != min(
            500, packet['count'] - (number-1) * 500):
        raise ValueError('disclosure page changed')
    return packet['pages'], packet['data']


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(gzip.compress(raw, compresslevel=3, mtime=0))
            handle.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def read(path):
    with gzip.open(path, 'rt', encoding='utf-8') as src:
        return json.load(src)


def fetch_year(base, market, year, *, resume=True, delay=4, fetch=page):
    """One-off archive import. Daily updates are independent of this import."""
    if market not in ('cn', 'hk', 'fund') or not 2014 <= year <= date.today().year + 2:
        raise ValueError('archive range')
    partial = base / 'incoming' / market / str(year)
    target = base / 'archive' / market / f'{year}.gz'
    if resume and target.exists():
        return len(read(target)['rows'])
    pages, number, records, fingerprints = None, 1, [], set()
    while pages is None or number <= pages:
        path = partial / f'{number}.gz'
        if resume and path.exists():
            total, rows = read(path)
        else:
            total, rows = fetch(market, year, number)
            save(path, [total, rows])
            sleep(delay)
        if (pages is not None and pages != total) or not 0 <= total <= MAX_PAGES:
            raise ValueError('unstable page count')
        if total and not rows or not total and (rows or year < date.today().year):
            raise ValueError('empty history')
        stamp = json.dumps(rows[:3], sort_keys=True)
        if stamp in fingerprints:
            raise ValueError('duplicate page')
        fingerprints.add(stamp)
        pages = total
        records.extend(rows)
        number += 1
    if not records and target.exists() and read(target)['rows']:
        raise ValueError('refusing to erase disclosures')
    save(target, dict(source=market, year=year, updated=datetime.now(LOCAL).isoformat(timespec='seconds'),
                      pages=pages, rows=records))
    return len(records)


def seed(base):
    today = datetime.now(LOCAL).date()
    years = [today.year, today.year+1, *range(today.year-1, 2014, -1)]
    failures = []
    for year in years:
        for market in ('cn', 'hk', 'fund'):
            if year > today.year and today.month < 11:
                continue
            try:
                n = fetch_year(base, market, year)
                print(market, year, n, flush=True)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                failures.append((market, year))
                print(market, year, 'defer', type(exc).__name__, getattr(exc, 'code', ''), flush=True)
                if getattr(exc, 'code', 0) in (403, 429):
                    print('deferred', failures, flush=True)
                    return
                if len(failures) >= 4:
                    break
                sleep(6)
        if len(failures) >= 4:
            break
    print('deferred', failures, flush=True)


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != 'seed':
        raise SystemExit('usage: distribution_sources.py seed PRIVATE_STAGING_DIRECTORY')
    os.umask(0o077)
    seed(Path(sys.argv[2]))
