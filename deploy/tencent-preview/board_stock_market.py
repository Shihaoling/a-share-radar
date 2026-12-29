"""Select one market-wide stock request inside an already scheduled rt_k slot."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
import gzip
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from pipeline.calendar import SHANGHAI, previous_trading_day
from board_quote_watch import STOCK
from closing_universe import MEMBERSHIP_FILE, roster


class StockUniverse:
    """Read the local stock directory and verified rosters, including newly published members."""

    def __init__(self, names, rosters):
        self.names = names
        self.rosters = rosters
        self.next_scan = 0
        self.files = {}
        self.codes = {}
        self.listing_version = None
        self.listed = set()

    def refresh(self, stamp):
        if stamp < self.next_scan:
            return
        self.next_scan = stamp + 90
        try:
            paths = {self.names, *self.rosters.glob('*.json')}
        except OSError:
            return
        changed = False
        for path in paths:
            try:
                stat = path.stat()
                version = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                old = self.files.get(path)
                if old and old[0] == version:
                    continue
                packet = json.loads(path.read_bytes())
                if not isinstance(packet, dict):
                    continue
                if path == self.names:
                    candidates = packet.keys()
                elif (packet.get('code') == path.stem and packet.get('source') == 'sxdata_sector_members'
                      and packet.get('status') in ('ready', 'partial') and isinstance(packet.get('members'), list)):
                    candidates = (r.get('code') for r in packet['members'] if isinstance(r, dict))
                else:
                    continue
                symbols = frozenset(c for c in candidates if isinstance(c, str) and STOCK.fullmatch(c))
                self.files[path] = (version, symbols)
                changed = True
            except (OSError, ValueError):
                continue
        for path in self.files.keys() - paths:
            del self.files[path]
            changed = True
        # Old constituent lists remain useful for history but must not keep
        # re-enrolling a stock after a confirmed delisting date.
        day = datetime.fromtimestamp(stamp, SHANGHAI).date().isoformat()
        path = self.names.with_name(MEMBERSHIP_FILE)
        try:
            info = path.stat()
            listing_version = (day, info.st_ino, info.st_mtime_ns)
        except OSError:
            listing_version = (day, None)
        if changed or listing_version!=self.listing_version:
            self.listing_version = listing_version
            self.listed, retired = roster(path, day)
            all_codes = set().union(*(entry[1] for entry in self.files.values()))
            self.codes = {c: c for c in sorted((all_codes | self.listed)-retired.keys())}


@dataclass
class StockPlan:
    kind: str
    symbols: dict
    selector: str | None = None
    group: str = ''


class StockMarketBatches:
    # The documented full-market selector was verified with the relay. Exact-code
    # sweeps also cover older Beijing identifiers absent from the four prefixes.
    standard = ('3*.SZ', '6*.SH', '0*.SZ', '9*.BJ')
    full_selector = ','.join(standard)
    page_size = 400
    fallback_seconds = 600

    def __init__(self):
        self.split_until = 0
        self.priority_next = False
        self.next_group = 0
        self.pages = {}
        self.page_limits = {}
        self.market_response_failures = 0
        self.recent_market = None
        self.missing = set()
        # A page only has room for 480 minus the priority set. Keep the
        # retry clock per code so residuals larger than a page can also back off.
        self.supplement_due = {}  # code -> (next eligible time, consecutive empty results)
        self.next_supplement = 0
        self.supplement_floor = 0

    def reopen(self, stamp):
        # The last trade before lunch or overnight does not establish a
        # gap for the new session. Keep retry clocks until a real quote.
        self.missing.clear()
        self.recent_market = None
        if stamp >= self.split_until:
            self.priority_next = False
            self.market_response_failures = 0

    @staticmethod
    def group_for(code):
        return code[0] + '*' + code[-3:]

    def choose(self, universe, base, watched, stamp, *, settling=False, listed=None):
        if not (universe.keys() - base.keys() - watched):
            return None
        if self.priority_next:
            # A single transport failure after a healthy whole-market response
            # need not give up the next broad slot. Keep exact priority service
            # for new demand, a stale receipt, settlement or a second failure.
            if (not self.recent_market or self.market_response_failures != 1
                    or settling or stamp < self.split_until):
                return None
            checked, covered = self.recent_market
            if (not 0 <= stamp-checked <= 75 or not base.keys() <= covered
                    or not (universe.keys() & watched) <= covered):
                return None
            return StockPlan('whole', {**base, **universe}, self.full_selector)
        pool = {**base, **universe}
        if stamp >= self.split_until:
            if not settling and stamp >= self.supplement_floor and len(base) <= 480:
                missing = self.missing & universe.keys()
                if listed is not None:
                    # Recheck the latest roster and active details at dispatch.
                    # The archive may still contain hundreds of old symbols.
                    missing = {c for c in missing if c in listed or c in base}
                if missing:
                    room = min(self.page_size, 480 - len(base))
                    ready = sorted((self.supplement_due.get(code, (0, 0))[0], code) for code in missing)
                    # A watched code in base still needs an exact request if
                    # the wildcard missed it. It takes no extra page capacity.
                    due_codes = [code for due, code in ready if due <= stamp]
                    extras = [code for code in due_codes if code not in base][:room]
                    # A newly viewed code has its own retry clock. It shares
                    # the 180s floor but not an unrelated suspension's backoff.
                    if (extras and stamp >= self.next_supplement) or any(c in base for c in due_codes):
                        return StockPlan('supplement', {**base, **{c: c for c in extras}},
                                         group=extras[-1] if extras else '')
            if len(pool) <= self.page_size:
                return StockPlan('whole', pool)
            return StockPlan('whole', pool, self.full_selector)

        groups = {self.group_for(c) for c in pool}
        ordered = [g for g in self.standard if g in groups] + sorted(groups - set(self.standard))
        group = ordered[self.next_group % len(ordered)]
        symbols = sorted(c for c in pool if self.group_for(c) == group)
        if group in self.pages:
            start = bisect_right(symbols, self.pages[group]) % len(symbols)
            size = self.page_limits.get(group, self.page_size)
            chosen = (symbols[start:] + symbols[:start])[:size]
            return StockPlan('page', {c: c for c in chosen}, group=group)
        return StockPlan('group', {c: c for c in symbols}, group, group)

    def finish(self, plan, observed, core, stamp, *, listed=(), watched=(), fresh_core=0):
        self.recent_market = None
        if plan is None:
            self.priority_next = False
            return
        self.market_response_failures = 0
        count = len(observed & plan.symbols.keys())
        if plan.kind == 'supplement':
            targets = plan.symbols.keys() & self.missing
            # A denied/truncated batch with no reliable core is not evidence
            # that a specific extra stock has no quote.
            reliable = bool(count) and len(core.keys() & observed) >= .9 * len(core)
            for code in targets:
                due, failures = self.supplement_due.get(code, (0, 0))
                # Details travel together in base. An early miss in a peer's
                # turn cannot lengthen this code's own retry deadline.
                if code not in observed and (not reliable or due > stamp):
                    continue
                missed = 0 if code in observed else min(3, failures + 1)
                self.supplement_due[code] = stamp + (180, 360, 900, 1800)[missed], missed
            first = min((self.supplement_due.get(c, (0, 0))[0] for c in self.missing), default=0)
            self.supplement_floor = stamp + 180
            self.next_supplement = max(self.supplement_floor, first)
            return
        if plan.kind == 'whole':
            self.priority_next = False
            # Require coverage of the whole priority set and timely trades
            # from a majority. Only a normal scheduled reply can qualify.
            if (plan.selector == self.full_selector and count >= .95 * len(plan.symbols)
                    and core and fresh_core >= .6 * len(core) and core.keys() <= observed):
                self.recent_market = (stamp, frozenset(observed))
            missing = plan.symbols.keys() - observed
            # Sector rosters retain historical and renamed codes. Do not
            # spend full-market turns probing all of them. Keep accepting
            # any valid wildcard quote and allow explicit detail requests.
            if listed:
                missing.intersection_update(set(listed).union(watched))
            # Ordinary core misses do not trigger separate market sweeps.
            missing.difference_update(core.keys() - set(watched))
            if missing - self.missing:
                self.next_supplement = min(self.next_supplement, stamp + 180)
            self.missing = missing
            self.supplement_due = {c: token for c, token in self.supplement_due.items()
                                   if c in missing or (c not in observed and token[0] > stamp)}
            if count < .85 * len(plan.symbols) or len(core.keys() & observed) < .9 * len(core):
                self.split_until = stamp + self.fallback_seconds
                self.priority_next = True
            return
        self.priority_next = True
        self.next_group += 1
        if plan.kind == 'group' and count < .85 * len(plan.symbols):
            self.pages[plan.group] = ''
        elif plan.kind == 'page':
            self.pages[plan.group] = next(reversed(plan.symbols))
            if count < .8 * len(plan.symbols):
                self.page_limits[plan.group] = max(1, count or len(plan.symbols)//2)

    def unavailable(self, plan, error, stamp):
        # A failed exact supplement says nothing about the wildcard. Resume
        # it after the service cooldown, without a second exact-only turn.
        if not (plan and plan.kind == 'whole' and plan.selector == self.full_selector
                and error == 'transport_error' and not self.market_response_failures):
            self.recent_market = None
        if plan is not None and error in ('transport_error', 'budget_exhausted'):
            self.priority_next = plan.kind != 'supplement'
            if plan.kind == 'supplement':
                self.missing.clear()
                self.next_supplement = self.supplement_floor = stamp + 180
            if plan.kind == 'whole':
                self.market_response_failures += 1
                if self.market_response_failures >= 2:
                    self.split_until = stamp + self.fallback_seconds
            if plan.kind == 'group' and len(plan.symbols) > self.page_size:
                self.pages.setdefault(plan.group, '')


class StockBatchArchive:
    """Record actual replies separately so a stopped projection can replay each market observation."""

    def __init__(self, directory):
        self.directory = directory
        self.cleaned_day = None

    def record(self, rows, received_at):
        day = received_at.date()
        directory = self.directory / day.isoformat()
        directory.mkdir(parents=True, exist_ok=True)
        fields = ('id', 'price', 'previous_close', 'change_pct', 'quote_date', 'quote_timestamp',
                  'provider', 'timestamp_quality')
        packet = dict(schema_version=1, source='sxdata_relay', trade_date=day.isoformat(),
                      received_at=received_at.isoformat(timespec='microseconds'),
                      stocks=[{k:r[k] for k in fields if k in r} for r in rows])
        raw = json.dumps(packet, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
        with NamedTemporaryFile(dir=directory, prefix='.batch-', delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(gzip.compress(raw, compresslevel=1, mtime=0))
                handle.close()
                # An atomic, no-clobber link avoids losing either batch if the
                # host clock steps back or two processes finish in the same microsecond.
                for offset in range(100):
                    stamp = received_at + timedelta(microseconds=offset)
                    try:
                        os.link(temporary, directory / (stamp.strftime('%H%M%S%f') + '.json.gz'))
                        break
                    except FileExistsError:
                        continue
                else:
                    raise OSError('stock batch filename collision')
            finally:
                temporary.unlink(missing_ok=True)
        if self.cleaned_day != day:
            self.clean(day)
            self.cleaned_day = day

    def clean(self, day):
        # Keep Friday's replayable input through the next Monday, including long weekends.
        prior = previous_trading_day(day)
        cutoff = min(day - timedelta(days=2), prior or day).isoformat()
        for entry in self.directory.iterdir():
            if entry.name >= cutoff or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', entry.name):
                continue
            if entry.is_symlink() or not entry.is_dir():
                continue
            for batch in entry.glob('*.json.gz'):
                if re.fullmatch(r'[0-9]{12}\.json\.gz', batch.name):
                    batch.unlink(missing_ok=True)
            if not any(entry.iterdir()):
                entry.rmdir()
