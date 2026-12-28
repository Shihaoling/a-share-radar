"""Per-security cash distributions and independently dated price references.

An ex-date assigns cash to the holder of the old units. Payment, record and
announcement dates stay separate. Nothing here uses holdings or index yields.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict, Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import fcntl
import json
import re
import sqlite3
from time import monotonic

from distribution_sources import LOCAL, day, read, save

FIRST = 2015
MARKETS = ('cn', 'hk', 'fund')
STOCK = re.compile(r'(?:[0-9]{6}\.(?:SH|SZ|BJ)|[0-9]{5}\.HK)')
FUND = re.compile(r'[0-9]{6}\.(?:SH|SZ|OF)')
CCYS = {'港币': 'HKD', '港元': 'HKD', '人民币': 'CNY', '美元': 'USD',
        '加元': 'CAD', '加拿大元': 'CAD', '澳元': 'AUD', '日元': 'JPY',
        '新加坡元': 'SGD', '欧元': 'EUR', '英镑': 'GBP', '瑞郎': 'CHF'}
HK_MONEY = re.compile(r'('+'|'.join(CCYS)+r')([0-9]+(?:\.[0-9]+)?)元')
SHORT = 'cash-distributions'
FIELDS = {'dividend': 'ts_code,end_date,ann_date,div_proc,imp_ann_date,record_date,ex_date,pay_date,cash_div_tax,stk_div',
          'fund_div': 'ts_code,ann_date,imp_anndate,base_date,div_proc,record_date,ex_date,pay_date,net_ex_date,div_cash'}


def read_object(path):
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def amount(value, scale=1):
    if isinstance(value, bool) or not isinstance(value, (str, float, int, Decimal)):
        return None
    try:
        money = Decimal(str(value)) / scale
        if money.is_finite() and 0 < money < 10**7:
            return float(money)
    except (ValueError, InvalidOperation, ArithmeticError):
        pass
    return None


def extract_hk(text):
    """Only use explicit cash amounts. Never infer FX from price or a scraped estimate."""
    if not isinstance(text, str):
        return {}
    text = re.sub(r'\s+', '', text).replace('（', '(').replace('）', ')')
    if text.startswith(('特殊说明:每股派','特殊说明：每股派')):
        text = text[5:].split(',')[0].split('，')[0]
    if not re.match(r'^每(?:股|份预托证券|份基金单位|单位)派', text):
        return {}
    result = {}
    for match in HK_MONEY.finditer(text):
        prefix = text[:match.start()]
        if not prefix.endswith(('派', '相当于', '折合', '约合')):
            continue
        if re.match(r'^\(计算值\)', text[match.end():]):
            continue
        ccy, value = CCYS[match[1]], amount(match[2])
        if ccy in result and result[ccy] != value:
            return {}
        if value:
            result[ccy] = value
    return result


def fund_currency(name):
    # A USD bond fund may issue CNY shares. Only interpret share-class suffixes.
    text = re.sub(r'[\s()（）]', '', name or '').upper()
    matches = re.findall(r'人民币|港元|港币|美元|欧元|英镑|日元|澳元|加元|瑞郎|(?<![A-Z])(?:USD|HKD|EUR|GBP|JPY|AUD|CAD|CHF|CNY)(?![A-Z])', text)
    if not matches:
        return 'CNY'
    last = matches[-1]
    if not re.fullmatch(r'(?:[-·]?(?:现汇|现钞|现金|份额|计价|对冲|钞|汇|[A-Z][类级]?))*', text.rsplit(last, 1)[1]):
        return 'CNY' if re.search(r'(?:美元|港元|港币|欧元)债', text) else ''
    return CCYS.get(last, last)


def reference(stamp, value, today, since=None):
    d, n = day(stamp), amount(value)
    return [d, n] if d and n and (not since or d >= since) and d <= today else None


def universe(state, today):
    """Use the full security identifier and the share-class/counter currency."""
    out, numbers = {}, defaultdict(list)
    quotes = state / 'quote-output' / 'equities'
    cat = read_object(quotes/'catalog.json')
    for market in ('cn', 'hk'):
        data = read_object(quotes/f'{market}.json')
        fields = data.get('fields', [])
        if 'price' in fields and 'quote_timestamp' in fields:
            price, stamp = fields.index('price'), fields.index('quote_timestamp')
        else:
            price, stamp = None, None
        for row in cat.get(market.upper(), []):
            code, _, currency, listing = row[:4]
            if not STOCK.fullmatch(code):
                continue
            entry = data.get('items', {}).get(code) or []
            since = day(listing)
            anchor = reference(entry[stamp], entry[price], today, since) if (
                price is not None and len(entry) > max(stamp, price)) else None
            out[code] = dict(market=market, currency=currency, since=since, anchor=anchor)
    for listed in (True, False):
        data = read_object(state/'request-usage'/('public-funds.json' if listed else 'public-otc-funds.json'))
        if not isinstance(data.get('funds'), list) or not data['funds']:
            raise ValueError('missing fund directory')
        for row in data['funds']:
            code = row.get('code') or ''
            if not FUND.fullmatch(code):
                continue
            field = 'price' if listed else 'nav'
            since = day(row.get('found_date'))
            anchor = reference(row.get(field+'_date'), row.get(field), today, since)
            out[code] = dict(market='fund', since=since, anchor=anchor,
                             currency='CNY' if listed else fund_currency(row.get('name')))
            numbers[code[:6]].append(code)
    return out, numbers


def close_fallback(code, info, old, stores, today):
    """Use a dated close only when the public board lacks the security's own quote."""
    since = max(info.get('since') or '', (date.fromisoformat(today)-timedelta(days=10)).isoformat())
    if info['anchor']:
        return
    if old.get('currency') == info['currency'] and old.get('anchor'):
        info['anchor'] = reference(*old['anchor'], today, since)
    last = None
    if code.endswith('.HK') and stores[1]:
        last = stores[1].execute('SELECT day,close FROM prices WHERE code=? AND day BETWEEN ? AND ? '
                                 'ORDER BY day DESC LIMIT 1', (code, since, today)).fetchone()
    elif info['market'] == 'cn' and stores[0]:
        tomorrow = (date.fromisoformat(today)+timedelta(days=1)).isoformat()
        last = previous_points(stores, code, {tomorrow}).get(tomorrow)
    pair = reference(*last, today, since) if last else None
    if pair and (not info['anchor'] or pair[0] > info['anchor'][0]):
        info['anchor'] = pair


def clean_event(code, today, info, source, cash, ex, *, record=None, pay=None, ann=None,
                period=None, shift=False, supplied_currency=None, other=None):
    ex, record, pay, ann = map(day, (ex, record, pay, ann))
    if (not ex or not cash or (ann and ann > today) or ex < (info.get('since') or '')
            or ex[:4] < str(FIRST) or int(ex[:4]) > int(today[:4])+1):
        return None
    if (record and record > ex and info['market'] != 'fund') or (pay and pay < ex) or (ann and ann > ex):
        return None
    if source == 'hk' and ex > today and not ann:
        return None
    entry = {'ex': ex, 'cash': cash, 'source': source}
    for k, v in [('ann', ann), ('record', record), ('pay', pay), ('period', period),
                 ('ccy', supplied_currency), ('original', other), ('shift', shift)]:
        if v:
            entry[k] = v
    return entry


def decode(row, market, source, universe, numbers, today):
    """Normalize to one share or unit. Disregard proposals and stock-only awards."""
    if source == 'primary':
        code = row.get('ts_code') or ''
        info = universe.get(code)
        if not info or info['market'] != market or row.get('div_proc') != '实施':
            return None
        stock = market == 'cn'
        value = row.get('cash_div_tax' if stock else 'div_cash')
        details = dict(record=row.get('record_date'), pay=row.get('pay_date'),
                       ann=row.get('imp_ann_date' if stock else 'imp_anndate') or row.get('ann_date'),
                       period=day(row.get('end_date')) if stock else None, shift=bool(amount(row.get('stk_div'))))
        ex = row.get('ex_date') or (row.get('net_ex_date') if not stock else None)
        result = clean_event(code, today, info, source, amount(value), ex, **details)
    elif market == 'cn':
        code = row.get('SECUCODE')
        if code not in universe or universe[code]['market'] != market or row.get('ASSIGN_PROGRESS') != '实施分配':
            return None
        result = clean_event(code, today, universe[code], source, amount(row.get('PRETAX_BONUS_RMB'), 10),
                             row.get('EX_DIVIDEND_DATE'), record=row.get('EQUITY_RECORD_DATE'),
                             ann=row.get('NOTICE_DATE'), period=day(row.get('REPORT_DATE')),
                             shift=bool(amount(row.get('BONUS_IT_RATIO'))))
    elif market == 'hk':
        code = str(row.get('SECURITY_CODE')) + '.HK'
        if code not in universe or str(row.get('IS_BFP')) != '0':
            return None
        money = extract_hk(row.get('PLAN_EXPLAIN'))
        if not money:
            return None
        first = next(iter(money))
        ccy = universe[code]['currency']
        if ccy not in money:
            ccy = first
        note = row.get('REPORT_TYPE') if re.fullmatch(r'[\u4e00-\u9fa5]{1,10}分配', row.get('REPORT_TYPE') or '') else None
        result = clean_event(code, today, universe[code], source, money[ccy], row.get('EX_DIVIDEND_DATE'),
                             ann=row.get('NOTICE_DATE'), pay=row.get('DIVIDEND_DATE'), period=note,
                             shift=bool(re.search('转[0-9]|送[0-9]', row['PLAN_EXPLAIN'])),
                             supplied_currency=ccy, other=[first, money[first]] if ccy != first else None)
        if result and re.fullmatch(r'20[0-9]{2}', str(row.get('YEAR'))):
            result['fiscal_year'] = str(row['YEAR'])
    else:
        if not isinstance(row, list) or len(row) < 6:
            return None
        possible = numbers.get(row[0]) or []
        if len(possible) != 1:
            return None
        code = possible[0]
        result = clean_event(code, today, universe[code], source, amount(row[4]), row[3],
                             record=row[2], pay=row[5])
    if not result:
        return None
    return code, result


def identity(code, item):
    # Dividend instalments for two fiscal periods can share one ex-date.
    period = item.get('period') or ''
    if code.endswith('.HK'):
        # Two annual distributions or distinct special dividends may
        # have exactly the same ex-date and pay date (e.g. 01650, 08146).
        return item['ex'], item.get('fiscal_year'), period, item.get('ann') or str(item['cash'])
    return item['ex'], period


def merge(left, right):
    if not left:
        return right
    # Do not add two sources of the same event together. A corrected
    # implementation takes precedence over a preliminary schedule.
    rank = lambda r: (r['source'] == 'primary', r.get('ann', ''), bool(r.get('pay')))
    old, best = sorted([left, right], key=rank)
    if abs(old['cash'] - best['cash']) <= 1e-8 and old.get('ccy') == best.get('ccy'):
        return {**old, **best}
    return best


def record_share_change(row, source, inventory, today):
    # An A-share announcement can change the number of units even when it
    # pays no cash. The implementation table quotes shares per ten, the
    # primary source per one. Store this action independently of cash.
    primary = source == 'primary'
    code = row.get('ts_code' if primary else 'SECUCODE')
    info = inventory.get(code)
    if not info or info['market'] != 'cn':
        return
    if primary and row.get('div_proc') != '实施' or not primary and row.get('ASSIGN_PROGRESS') != '实施分配':
        return
    ex = day(row.get('ex_date' if primary else 'EX_DIVIDEND_DATE'))
    notice = day(row.get('imp_ann_date' if primary else 'NOTICE_DATE'))
    if not ex or ex > today or ex < (info.get('since') or '') or notice and notice > ex:
        return
    ratio = amount(row.get('stk_div')) if primary else amount(row.get('BONUS_IT_RATIO'), 10)
    if ratio:
        period = day(row.get('end_date' if primary else 'REPORT_DATE'))
        info.setdefault('share_changes', {})[ex, period] = ratio


def collapse_period_aliases(items):
    """Some A-share special distributions repeat under a meeting and a fiscal date.

    Require the same implementation, record, ex and pay dates and the same
    cash. Two real quarter ends may pay identical amounts on the same day.
    """
    by_schedule = defaultdict(list)
    for key, row in items.items():
        if (row.get('source') == 'primary' and not row.get('shift') and row.get('period')
                and all(row.get(k) for k in ('ann', 'record', 'ex', 'pay', 'cash'))):
            by_schedule[tuple(row[k] for k in ('ann','record','ex','pay','cash'))].append(key)
    ends = ('-03-31','-06-30','-09-30','-12-31')
    for keys in by_schedule.values():
        if len(keys) != 2:
            continue
        fiscal, other = sorted(keys, key=lambda k: items[k]['period'])
        a, b = items[fiscal], items[other]
        if (a['period'].endswith(ends) and not b['period'].endswith(ends)
                and b['period'] < a['ann']):
            # Keep one payment but do not present either disputed reporting period.
            del items[other]
            a.pop('period')


def records(base, inventory, numbers, today):
    events = defaultdict(dict)
    coverage = {market: set() for market in MARKETS}
    latest = {}
    errors = defaultdict(set)
    for group in ('archive', 'recent', 'primary'):
        for path in sorted((base/group).glob('*/*.gz')):
            market = path.parent.name
            if market not in MARKETS:
                continue
            packet = read(path)
            if packet['source'] != market or not isinstance(packet['rows'], list):
                raise ValueError('wrong disclosure source')
            if group == 'archive':
                coverage[market].add(packet['year'])
            if packet.get('updated'):
                latest[market] = max(latest.get(market, ''), packet['updated'][:10])
            for row in packet['rows']:
                raw = 'primary' if group == 'primary' else market
                if market == 'cn':
                    record_share_change(row, raw, inventory, today)
                event = decode(row, market, raw, inventory, numbers, today)
                if not event:
                    if market == 'hk' and row.get('PLAN_EXPLAIN') and '派' in row['PLAN_EXPLAIN']:
                        ex = day(row.get('EX_DIVIDEND_DATE'))
                        if ex:
                            errors[str(row.get('SECURITY_CODE'))+'.HK'].add(ex)
                    continue
                code, item = event
                key = identity(code, item)
                events[code][key] = merge(events[code].get(key), item)
    for code, items in events.items():
        if inventory[code]['market'] == 'cn' and len(items) > 1:
            collapse_period_aliases(items)
    return events, coverage, latest, errors


def past_year(d):
    d = date.fromisoformat(d)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:
        return d.replace(year=d.year - 1, day=28).isoformat()


def trailing(info, items, coverage, unknown):
    anchor = info.get('anchor')
    if not anchor:
        return None, 'price'
    stop, ref = anchor
    start = past_year(stop)
    sample = [r for r in items if start < r['ex'] <= stop]
    if not sample:
        return None, 'empty'
    if (info['market'] == 'fund' and info['currency'] != 'CNY' or
            any(r.get('ccy', info['currency']) != info['currency'] for r in sample)):
        return None, 'currency'
    years = set(range(int(start[:4]), int(stop[:4])+1))
    if start[:4] < str(FIRST) or not years.issubset(coverage) or any(start < d <= stop for d in unknown):
        return None, 'partial'
    changes = defaultdict(Decimal)
    for (ex, _), ratio in info.get('share_changes', {}).items():
        if start < ex <= stop:
            changes[ex] += Decimal(str(ratio))
    if any(r.get('shift') and r['ex'] not in changes for r in sample):
        return None, 'units'
    total = Decimal()
    for item in sample:
        numerator = Decimal(str(item['cash']))
        for when, ratio in changes.items():
            if when >= item['ex']:
                numerator /= 1 + ratio
        total += numerator
    result = {'cash': round(float(total), 10), 'rate': round(float(total) * 100 / ref, 6),
              'count': len(sample), 'start': start}
    applied = [[when, float(ratio)] for when, ratio in sorted(changes.items()) if when >= min(x['ex'] for x in sample)]
    if applied:
        result['adjustments'] = applied
    if any(r.get('period') == '特别分配' for r in sample):
        result['special'] = True
    return result, None


@contextmanager
def price_stores(state):
    def connect(path):
        if path.exists():
            return sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=1)
        return None
    con, hk = None, None
    try:
        con = connect(state/'asset-research'/'cycles'/'cycles.sqlite3')
        hk = connect(state/'equities'/'history.sqlite3')
        yield con, hk
    finally:
        for db in (con, hk):
            if db is not None:
                db.close()


def previous_points(dbs, code, dates, fund=False):
    """Use real unadjusted closes or OTC unit NAV. Never use the adjusted pre_close."""
    import zlib
    con, hk = dbs
    if not dates:
        return {}
    points = {}
    if code.endswith('.HK'):
        if not hk:
            return {}
        for ex in dates:
            prior = hk.execute('SELECT day,close FROM prices WHERE code=? AND day<? '
                               'ORDER BY day DESC LIMIT 1', (code, ex)).fetchone()
            if prior:
                points[prior[0]] = prior[1]
    elif con:
        feeds = (('fund_nav',) if code.endswith('.OF') else
                 ('fund_daily',) if fund else ('daily_basic', 'daily'))
        for feed in feeds:
            for (blob,) in con.execute('SELECT body FROM parts WHERE symbol=? AND feed=? ORDER BY batch',
                                       (code, feed)):
                for r in json.loads(zlib.decompress(blob)):
                    if len(r) > 1 and type(r[1]) in (int, float) and 0 < r[1] < 1e7:
                        points[r[0]] = r[1]
    available = sorted(points)
    prior_by_ex = {}
    for ex in dates:
        i = bisect_left(available, ex)
        if not i:
            continue
        d = available[i-1]
        if (date.fromisoformat(ex) - date.fromisoformat(d)).days <= 10 and amount(points[d]):
            prior_by_ex[ex] = [d, points[d]]
    return prior_by_ex


def attach_prices(code, info, items, old, today, dbs, refresh=False):
    if info['market'] == 'fund' and info['currency'] != 'CNY':
        return
    due = {item['ex'] for item in items if item['ex'] <= today and
           item.get('ccy', info['currency']) == info['currency']}
    if not due:
        return
    prior = {}
    if not refresh and old.get('currency') == info['currency']:
        for item in old.get('events', []):
            if item['ex'] in due and item.get('prior'):
                prior[item['ex']] = item['prior']
    prior.update(previous_points(dbs, code, due - prior.keys(), info['market'] == 'fund'))
    for item in items:
        pair = prior.get(item['ex'])
        if pair and item.get('ccy', info['currency']) == info['currency']:
            item['prior'] = pair
            item['rate'] = round(item['cash'] * 100 / pair[1], 6)


def shard(code, kind):
    return f'{kind}/{code.split(".")[0][-3:]}.json'


def ensure_inventory(inventory, coverage, today):
    for market in MARKETS:
        if not any(v['market'] == market for v in inventory.values()):
            raise ValueError('directory unavailable')
        if not coverage[market] or int(today[:4])-1 > max(coverage[market]):
            raise ValueError('no recent archive')


def build(base, state, out, today, *, refresh=False, limit=None, reuse=None):
    from relay_quotes import publish
    inventory, numbers = universe(state, today)
    events, coverage, updated, errors = records(base, inventory, numbers, today)
    ensure_inventory(inventory, coverage, today)
    buckets = defaultdict(list)
    for code, values in inventory.items():
        kind = 'fund' if values['market'] == 'fund' else 'stock'
        buckets[shard(code, kind)].append(code)
    stats = {m: dict(securities=0, with_cash=0, events=0, priced=0, paid_dates=0,
                     primary=0, rolling=0, future=0) for m in MARKETS}
    missing_pay = {'cn': Counter(), 'fund': Counter()}
    windows = {m: {'years': sorted(y for y in coverage[m] if y >= FIRST), 'updated': updated.get(m)} for m in MARKETS}
    oldest_reference = (date.fromisoformat(today)-timedelta(days=10)).isoformat()
    with price_stores(state) as stores:
        for number, (file, codes) in enumerate(sorted(buckets.items())):
            if limit is not None and number >= limit:
                break
            path = out/file
            prior = read_object((reuse or out)/file)
            items = {}
            for code in sorted(codes):
                info = inventory[code]
                market = info['market']
                series = sorted(events[code].values(), key=lambda r: (r['ex'], r.get('period','')), reverse=True)
                old = prior.get('items', {}).get(code, {})
                # An old NAV still belongs to the ledger. It cannot anchor a
                # current twelve-month yield after a long suspension.
                if info.get('anchor') and info['anchor'][0] < oldest_reference:
                    info['anchor'] = None
                if series and not info['anchor']:
                    close_fallback(code, info, old, stores, today)
                attach_prices(code, info, series, old, today, stores, refresh)
                if market in missing_pay:
                    missing_pay[market].update(r['ex'] for r in series if not r.get('pay'))
                s = stats[market]
                s['securities'] += 1
                s['with_cash'] += bool(series)
                s['events'] += len(series)
                s['paid_dates'] += sum('pay' in r for r in series)
                s['primary'] += sum(r['source']=='primary' for r in series)
                s['priced'] += sum('rate' in r for r in series)
                s['future'] += sum(r['ex']>today for r in series)
                rolling, reason = trailing(info, series, coverage[market], errors[code])
                if rolling:
                    s['rolling'] += 1
                if not series:
                    if errors[code] or market == 'fund' and len(numbers[code[:6]]) > 1:
                        reason = 'uncertain'
                    else:
                        reason = 'empty'
                items[code] = dict(currency=info['currency'], events=series, anchor=info['anchor'],
                                   trailing=rolling, reason=reason)
            packet = dict(schema_version=1, as_of=today, kind=file.split('/')[0], windows=windows, items=items)
            publish(path, packet)
    if limit is None:
        # Build once with the ledger, rather than re-opening every shard
        # to work out which historical dates still lack payment details.
        save(base/'unresolved-pay.gz', dict(as_of=today, **missing_pay))
    return stats


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def cache_root(state):
    return state/'asset-research'/SHORT


def publish_directory(state, today=None, *, base=None, out=None, limit=None, refresh=False):
    base = base or cache_root(state)
    out = out or state/'quote-output'/'cash-dividends'
    started = monotonic()
    with locked(base/'publish.lock'):
        stats = build(base, state, out, today or datetime.now(LOCAL).date().isoformat(), limit=limit, refresh=refresh)
        save(base/'last-build.gz', dict(at=datetime.now(LOCAL).isoformat(timespec='seconds'),
                                        seconds=round(monotonic()-started, 2), stats=stats))
        return stats
