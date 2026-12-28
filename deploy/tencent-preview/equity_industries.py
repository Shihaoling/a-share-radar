"""One dated, exclusive SW level-one membership per current A-share listing.

No name joins, quote requests or conversions from thematic membership. The
check date describes the published roster, not a historical reconstitution.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re

from relay_common import STATE
from relay_quotes import publish

DATA = Path('/srv/ashare-radar-preview/public/data')
LEVEL_ONE = 31
SW = re.compile(r'80[0-9]{4}\.SI')
STOCK = re.compile(r'[0-9]{6}\.(?:SH|SZ|BJ)')


def load(path):
    packet = json.loads(path.read_bytes())
    if not isinstance(packet, dict):
        raise ValueError('invalid industry source')
    return packet


def build(out, catalog, *, levels=LEVEL_ONE):
    meta = load(catalog/'ths-sector-catalog.json')['sw_items']
    names = {r['code']: r['name'] for r in meta if r.get('kind') == 'L1'
             and SW.fullmatch(r['code']) and isinstance(r.get('name'), str) and r['name'].strip()}
    if len(names) != levels or len(meta) != levels or len(set(names.values())) != levels:
        raise ValueError('incomplete SW directory')
    stocks = {row[0] for row in load(out/'equities/catalog.json')['CN'] if STOCK.fullmatch(row[0])}
    if not stocks:
        raise ValueError('missing equity directory')
    assigned = defaultdict(set)
    dates = {}
    for code in names:
        data = load(out/'sector-members'/(code+'.json'))
        if (data.get('code') != code or data.get('status') != 'ready'
                or data.get('method') != 'index_member_all' or not data.get('members')):
            raise ValueError('incomplete membership')
        checked = date.fromisoformat(data['checked_at'][:10])
        dates[code] = checked.isoformat()
        for member in data['members']:
            if member.get('code') in stocks:
                assigned[member['code']].add(code)
    groups = {key: [] for key in names}
    for symbol, found in assigned.items():
        if len(found) == 1:
            groups[next(iter(found))].append(symbol)
    covered = sum(map(len, groups.values()))
    if covered < len(stocks)*.9 or not all(groups.values()):
        raise ValueError('partial membership')
    return dict(schema=1, source='SW2021', level=1, first_checked=min(dates.values()),
                last_checked=max(dates.values()), total=len(stocks), covered=covered,
                ambiguous=sum(len(x) > 1 for x in assigned.values()),
                groups=[[k,names[k],dates[k],sorted(groups[k])] for k in sorted(groups)])


def refresh(state=STATE, catalog=DATA):
    out = state/'quote-output'
    result = build(out, catalog)
    dest = out/'equities/industries.json'
    if dest.exists():
        previous = load(dest)
        prior = {row[0]: row[2] for row in previous.get('groups', [])}
        if any(stamp < prior.get(code, '') for code, _, stamp, _ in result['groups']):
            raise ValueError('older membership')
    publish(dest, result)
    return result


if __name__ == '__main__':
    receipt = refresh()
    print({k: v for k, v in receipt.items() if k != 'groups'})
