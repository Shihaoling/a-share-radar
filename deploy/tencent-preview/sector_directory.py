"""Publish sector heat, daily references and paginated constituent lists from primary provider."""
import hashlib
from contextlib import closing
from datetime import date, datetime, timedelta
import fcntl
from http.server import BaseHTTPRequestHandler
import json
import math
import mmap
import os
from pathlib import Path
import re
from socketserver import UnixStreamServer
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from pipeline.calendar import is_trading_day, market_session, next_trading_day, previous_trading_day, shanghai_now
from pipeline.data_service import primary_token, gate_state, _read as read_gate
from history_cadence import archive_interval, night_wait, flow_waiting, repair_turn, release_window_delay, slow_history_feeds
from pipeline.stock_api import FIELDS, _Client, _Failure
from intraday_chart import archive_heat
from closing_universe import MEMBERSHIP_FILE, roster as listings_for_day
from relay_common import Watchdog, STATE
from relay_quotes import publish

PUBLIC = Path("/srv/ashare-radar-preview/public/data")
SIZE = 2500
BATCH_CODES = 4
DATED_BATCH_CODES = 8
BATCH_MEMBER_BUDGET = 1200
PARTIAL_RETRY_SECONDS = 3600
BATCH_KEYS = {"ths_member": "ts_code", "index_weight": "index_code"}
CODE = re.compile(r"[0-9]{6}(?:\.(?:SH|SZ|SI)|R?\.TI)")
STOCK = re.compile(r"[0-9A-Z-]{1,12}\.[A-Z]{2,4}")
SPECIAL = {"@hot": "ths_hot", "@daily": "ths_daily", "@names": "stock_basic"}
DIRECTORY_FIELDS = dict(ths_hot="trade_date,data_type,ts_code,ts_name,rank,pct_change,current_price,hot,rank_time",
              ths_daily="ts_code,trade_date,close,pct_change", stock_basic="ts_code,name",
              ths_member="ts_code,con_code,con_name,trade_date", index_weight="index_code,con_code,trade_date,weight",
              index_member_all="l1_code,ts_code,name,in_date,out_date,is_new")
for api, fields in DIRECTORY_FIELDS.items():
    FIELDS[api] = ",".join(dict.fromkeys([*FIELDS.get(api, "").split(","), *fields.split(",")])).lstrip(",")


def mapping(path):
    if not path.exists():
        return {}
    return json.loads(path.read_bytes())


def _snapshot_sectors(raw):
    """Iterate the top-level sectors of the two generated workbench layouts."""
    pretty = raw[:2] == b'{\n'
    left = b'\n  "sectors": [' if pretty else b'"sectors":['
    right = b'\n  ],\n  "news":' if pretty else b'],"news":'
    start = raw.find(left, 0, 8*1024*1024)
    begin = start + len(left)
    stop = raw.find(right, begin)
    if start < 0 or stop < begin or not raw[-32:].rstrip().endswith(b'}'):
        raise ValueError("other snapshot layout")
    # A nested or quoted "sectors" must not shadow the root.
    if list(json.loads(raw[:begin] + b']}')) != ["market", "sectors"]:
        raise ValueError("other snapshot prefix")
    if not pretty:
        yield from json.loads(raw[begin-1:stop+1])
        return
    # The indent=2 serializer puts this separator only between top-level
    # sector objects. Nested records have deeper indentation.
    while begin < stop:
        comma = raw.find(b'\n    },\n    {', begin, stop)
        end = stop if comma < 0 else comma + len(b'\n    }')
        yield json.loads(raw[begin:end])
        begin = end + 1


def snapshot_members(path, field):
    """Keep only the three member fields used for seeding the directory."""
    def project(row):
        members = [{k: s.get(k) for k in ("ts_code", "name", "weight_pct")}
                   for s in row.get(field) or []]
        return (row.get("id"), members, row.get("membership_as_of"), row.get("membership_count"),
                field == "constituents" and row.get("membership_complete"))

    if not path.exists():
        return []
    # Decoding the complete dashboard and view together can exceed the
    # directory worker's memory limit. Finish reading before publishing,
    # and fall back to normal JSON parsing for other snapshot layouts.
    try:
        with path.open("rb") as src, mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            return [project(row) for row in _snapshot_sectors(raw)]
    except (ValueError, TypeError, AttributeError, OSError, OverflowError):
        pass
    try:
        return [project(row) for row in mapping(path).get("sectors", [])]
    except (ValueError, TypeError, AttributeError, OSError) as exc:
        # Historical seeds are optional. A damaged snapshot must not block
        # the live feed or publish just the first rows of a truncated file.
        print(json.dumps({"sector_seed_skipped": path.name, "reason": type(exc).__name__}), flush=True)
        return []


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def api_for(code):
    if code in SPECIAL:
        return SPECIAL[code]
    return {"TI": "ths_member", "SI": "index_member_all"}.get(code.rsplit(".", 1)[-1], "index_weight")


def day_text(value):
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None


def member_slot(code, session, tz):
    """Spread each trading day's roster reads across 03:15–06:15 Shanghai time."""
    bucket = int.from_bytes(hashlib.sha256(code.encode("ascii")).digest()[:4], "big") % (3 * 3600)
    return datetime.combine(session, datetime.min.time(), tzinfo=tz).timestamp() + 3 * 3600 + 900 + bucket


def latest_hot(rows, now, known):
    """Do not splice different ranking times or combine two separately ranked universes."""
    snapshots = {}
    for row in rows:
        code, rank = row.get("ts_code"), row.get("rank")
        if code not in known or row.get("data_type") != "概念板块" or type(rank) is not int or not 1 <= rank <= 10:
            continue
        try:
            stamp = datetime.fromisoformat(str(row["rank_time"]))
            stamp = stamp.astimezone(now.tzinfo) if stamp.tzinfo else stamp.replace(tzinfo=now.tzinfo)
        except (ValueError, KeyError):
            continue
        if stamp > now or day_text(row.get("trade_date")) != stamp.date().isoformat():
            continue
        hot = row.get("hot")
        if not number(hot) or hot < 0:
            continue
        record = dict(code=code, name=known[code]["name"], rank=rank, hot=hot)
        if number(row.get("pct_change")):
            record["change_pct"] = row["pct_change"]
        if number(row.get("current_price")) and row["current_price"] > 0:
            record["price"] = row["current_price"]
        table = snapshots.setdefault(stamp, {})
        if rank in table and table[rank] != record:
            table[rank] = None
        else:
            table[rank] = record
    for stamp, table in sorted(snapshots.items(), reverse=True):
        if len(table) == 10 and all(table.values()) and len({item["code"] for item in table.values()}) == 10:
            return dict(schema_version=1, source="sxdata_ths_hot", trade_date=stamp.date().isoformat(),
                        rank_time=stamp.isoformat(), items=[table[i] for i in range(1, 11)])
    return None


def reference(rows, day, now, known):
    quotes, conflicts = {}, set()
    for row in rows:
        if not isinstance(row,dict):
            continue
        code, price = row.get("ts_code"), row.get("close")
        if (not isinstance(code,str) or code not in known or not code.endswith(".TI")
                or day_text(row.get("trade_date")) != day or not number(price) or price <= 0):
            continue
        change = row.get("pct_change")
        change = change if number(change) else None
        prior = quotes.get(code)
        if prior and (prior["price"] != price or
                      change is not None and prior["change_pct"] not in (None,change)):
            conflicts.add(code)
        elif not prior or change is not None:
            quotes[code] = dict(price=price, change_pct=change, quote_date=day)
    # A later clean receipt can fill the hole. A conflicting one cannot
    # overwrite a known quote or suppress the current session's other codes.
    for code in conflicts:
        del quotes[code]
    return dict(schema_version=1, source="sxdata_sector_reference", trade_date=day,
                generated_at=now.isoformat(timespec="seconds"), quotes=quotes)


def publish_reference(path, data):
    if not data["quotes"]:
        return False
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        old = mapping(path)
        if data["trade_date"] < old.get("trade_date", ""):
            return False
        if data["trade_date"] == old.get("trade_date"):
            quotes = dict(old.get("quotes", {}))
            for code, quote in data["quotes"].items():
                prior = quotes.get(code)
                if (isinstance(prior,dict) and prior.get("quote_date")==data["trade_date"] and prior.get("price")==quote["price"]
                        and number(prior.get("change_pct")) and quote.get("change_pct") is None):
                    continue
                quotes[code] = quote
            if quotes == old.get("quotes"):
                return True
            data = {**data, "quotes": quotes}
        publish(path, data)
    return True


def local_request(token, api, params, active, *, priority=False):
    gate = Path(os.environ["RADAR_SERVICE_GATE_FILE"])
    with gate.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _Failure("relay_busy", deferred=True) from None
        cool, gap, reason = gate_state(api)
        if cool:
            raise _Failure(reason, math.ceil(cool), deferred=True)
        if gap > (1.4 if active else 6):
            raise _Failure("relay_busy", deferred=True)
        if not active and not priority:
            now=shanghai_now()
            if flow_waiting(now,gate) or (repair_turn(now,gate,gap) and is_trading_day(now.date()) is True):
                raise _Failure("relay_busy", deferred=True)
        timeout = 5 if active else 10
        client = _Client(token, {"max_requests": 1, "min_interval_seconds": 6,
                        "timeout_seconds": timeout, "budget_seconds": timeout+2 if active else 17}, shanghai_now())
        return client.request(api, params)


def listed_constituents(packet, retired, hk_names, day):
    """Apply confirmed departures to current lists, preserving dated weights.
    Missing quotes and suspensions remain in the coverage denominator.
    """
    rows=packet.get("members")
    if (packet.get("status")!="ready" or not isinstance(rows,list) or
            any(not isinstance(r,dict) or not isinstance(r.get("code"),str) for r in rows)):
        return packet
    current=packet.get("method") in ("ths_member","index_member_all")
    # An obsolete SH/SZ alias sometimes remains in the current constituent
    # list but has no six-digit entry in the listing master. Require BOTH
    # the non-trading alias and an explicit delisting label. Ordinary codes
    # (including stocks in a delisting period) still require dated evidence.
    def obsolete(row):
        return (re.fullmatch(r"T[0-9]{5}\.S[HZ]",row["code"]) and
                isinstance(row.get("name"),str) and
                row["name"].strip().endswith(("(退市)","（退市）")))
    valid=[r for r in rows if not current or r["code"] not in retired and not obsolete(r)]
    if not valid:
        return packet
    valid=[{**r,"name":hk_names[r["code"]]} if r["code"] in hk_names and
           (not r.get("name") or r["name"]==r["code"]) else r for r in valid]
    if valid==rows:
        return packet
    projection=dict(packet,members=valid)
    if len(rows)!=len(valid):
        # Keep the original supplier count, member archive and receipt time.
        projection.setdefault("source_member_count",len(rows))
        projection["listing_check_day"]=day
        if type(packet.get("expected_count")) is int:
            projection["expected_count"]=max(0,packet["expected_count"]-(len(rows)-len(valid)))
    return projection


class Directory:
    def __init__(self, public=PUBLIC, state=STATE):
        self.out = state / "quote-output"
        self.members = self.out / "sector-members"
        self.members.mkdir(parents=True, exist_ok=True)
        self.history_status = state / 'relay/market-fundamentals/history/status.json'
        self.minute_window = state / 'relay/sector-minute-window.json'
        self.private = state / "sector-directory"
        self.private.mkdir(exist_ok=True)
        self.database = self.private / "work.sqlite3"
        index = mapping(public / "sector-catalog.json")
        other = mapping(public / "ths-sector-catalog.json")
        self.known = {x["code"]: x for x in index["items"] + other["items"] + other["sw_items"]
                      if CODE.fullmatch(x["code"])}
        self.names = mapping(self.private / "stock-names.json")
        with closing(self.connect()) as db, db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (code TEXT PRIMARY KEY, due REAL DEFAULT 0,
                    requested REAL DEFAULT 0, attempted REAL DEFAULT 0, failures INTEGER DEFAULT 0,
                    cursor INTEGER DEFAULT 0, day TEXT DEFAULT '', signature TEXT DEFAULT '', reason TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS partial_receipts (
                    code TEXT PRIMARY KEY, digest TEXT NOT NULL, repeats INTEGER NOT NULL,
                    observed REAL NOT NULL) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS parts (board TEXT, stamp TEXT, stock TEXT, name TEXT, weight REAL,
                    PRIMARY KEY(board,stamp,stock)) WITHOUT ROWID;
            """)
            if "single_only" not in {row[1] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN single_only INTEGER NOT NULL DEFAULT 0")
            db.executemany("INSERT OR IGNORE INTO jobs(code) VALUES(?)", ((c,) for c in [*SPECIAL, *self.known]))
        self.listing_version = None
        self.listing_check = 0
        self.legacy_scan = None
        self.retired, self.hk_names = {}, {}
        self.yield_since = None
        self.seed_partial(public, state)

    def connect(self):
        db = sqlite3.connect(self.database, timeout=4)
        db.row_factory = sqlite3.Row
        return db

    def refresh_listings(self, now):
        if self.listing_check > now.timestamp():
            return
        self.listing_check = now.timestamp()+300
        day=previous_trading_day(now.date(),include_today=True)
        if day is None:
            return
        day=day.isoformat()
        path=self.private/MEMBERSHIP_FILE
        catalog=self.out/"equities"/"catalog.json"
        version=(day,*(p.stat().st_mtime_ns if p.exists() else 0 for p in (path,catalog)))
        if version==self.listing_version:
            return
        _,retired=listings_for_day(path,day)
        index=mapping(catalog)
        listed={r[0] for r in index.get("CN",[]) if isinstance(r,list) and r and isinstance(r[0],str)}
        self.retired={k:v for k,v in retired.items() if k not in listed}
        self.hk_names={r[0]:r[1] for r in index.get("HK",[]) if isinstance(r,list) and len(r)>=2
                       and isinstance(r[0],str) and re.fullmatch(r"\d{5}\.HK",r[0])
                       and isinstance(r[1],str) and r[1].strip()}
        if self.retired or self.hk_names or self.listing_version is None:
            for file in self.members.glob("*.json"):
                if file.stem not in self.known:
                    continue
                try:
                    data=mapping(file)
                    if not isinstance(data,dict) or data.get("code")!=file.stem:
                        continue
                    current=listed_constituents(data,self.retired,self.hk_names,day)
                    if current is not data:
                        publish(file,current)
                except (ValueError,OSError):
                    continue
        self.listing_version=version

    def seed_partial(self, public, state):
        weights = mapping(state / "relay" / "industry-weights.json")
        saved = mapping(state / "research" / "inputs.json").get("memberships", {})
        runtime = Path("/opt/ashare-radar-preview/runtime/web/data/dashboard.json")
        sources = [(c, x.get("records", []), x.get("fetched_at"), len(x.get("records", [])), x.get("complete"))
                   for c, x in saved.items()]
        sources.extend(snapshot_members(runtime if state == STATE else public / "dashboard.json", "constituents"))
        sources.extend(snapshot_members(public / "view.json", "stocks"))
        sources.extend((c, x.get("stocks", []), x.get("date"), None, False) for c, x in weights.items())
        for code, stocks, as_of, expected, complete in sources:
            if code not in self.known or not stocks:
                continue
            checked = day_text(str(as_of)[:10])
            listed = {s["ts_code"]: dict(code=s["ts_code"], name=s.get("name") or self.names.get(s["ts_code"]),
                       weight_pct=s.get("weight_pct")) for s in stocks if STOCK.fullmatch(str(s.get("ts_code")))}
            ready = complete is True and len(listed) == expected and checked is not None
            path = self.members / (code + ".json")
            old = mapping(path)
            if (not listed or old.get("status") == "ready" and not ready
                    or code.endswith(".TI") and old.get("status") == "ready" and old.get("as_of") == checked
                    or (old.get("as_of") or str(old.get("checked_at") or "")[:10]) > (checked or "")
                    or old and not ready and len(old.get("members", [])) >= len(listed)):
                continue
            publish(path, dict(schema_version=1, source="sxdata_sector_members", code=code,
                    status="ready" if ready else "partial", method=api_for(code), as_of=checked,
                    checked_at=as_of if isinstance(as_of, str) and "T" in as_of else None,
                    expected_count=expected, members=list(listed.values())))

    def demand(self, code, now, *, interactive=True):
        if code not in self.known:
            return False
        with closing(self.connect()) as db, db:
            db.execute("UPDATE jobs SET requested=? WHERE code=? AND requested=0", (now.timestamp(), code))
            if interactive:
                # Undo only our own idle backoff, never a provider/transport cooldown.
                db.execute("""UPDATE jobs SET due=min(due,max(?,attempted+?))
                    WHERE code=? AND reason IN ('no_rows','missing_members') AND failures=0
                    AND EXISTS (SELECT 1 FROM partial_receipts p WHERE p.code=jobs.code
                                AND p.repeats>1 AND p.observed=jobs.attempted)""",
                    (now.timestamp(),PARTIAL_RETRY_SECONDS,code))
        return True

    def queue_undated(self, db, now):
        # Migrate only unverified, successful legacy 24h schedules. Leave
        # failures, requested jobs and endpoint cooldowns exactly as they are.
        if not 3 <= now.hour < 7 or self.legacy_scan == now.date():
            return
        if is_trading_day(now.date()) is not True:
            self.legacy_scan = now.date()
            return
        pending = []
        for row in db.execute("""SELECT code,attempted,due FROM jobs
                WHERE code LIKE '%.TI' AND reason='ready' AND requested=0 AND cursor=0
                AND failures=0 AND due>? AND due=attempted+86400""", (now.timestamp(),)):
            code = row["code"]
            if code not in self.known:
                continue
            slot = member_slot(code, now.date(), now.tzinfo)
            if slot >= row["due"]:
                continue
            try:
                packet = mapping(self.members / (code + ".json"))
                if packet.get("code") == code and packet.get("status") == "ready" and not packet.get("as_of"):
                    pending.append((slot, code, row["attempted"], row["due"]))
            except (ValueError, TypeError, AttributeError, OSError):
                continue
        with db:
            db.executemany("""UPDATE jobs SET due=? WHERE code=? AND attempted=? AND due=?
                              AND requested=0 AND reason='ready' AND failures=0 AND cursor=0""", pending)
        self.legacy_scan = now.date()

    def scheduling(self, db, stamp, paused=()):
        jobs = db.execute("""SELECT * FROM jobs WHERE due<=? ORDER BY
            CASE WHEN code LIKE '@%' THEN 0 WHEN requested>0 THEN 1 WHEN cursor>0 THEN 2 WHEN single_only=1 THEN 3 ELSE 4 END,
            requested, attempted, code""", (stamp,))
        for job in jobs:
            code = job["code"]
            if code in SPECIAL:
                return job
            if code in self.known and (api_for(code) not in paused or job["requested"] > stamp-60):
                return job

    def background_batch(self, db, first, stamp):
        code = first["code"]
        api = api_for(code)
        jobs = [first]
        if api not in BATCH_KEYS or first["requested"] or first["cursor"] or first["single_only"]:
            return jobs
        # Leave headroom below the provider's row limit. Weight responses can span
        # several effective dates even for a small index, so still check the actual response.
        # The dated response has one roster per code. Index weights can span
        # several months, so keep the smaller independent weight batch limit.
        limit = DATED_BATCH_CODES if api == "ths_member" else BATCH_CODES
        size = self.known[code].get("member_count") or 0
        venues = ("TI", "TI") if api == "ths_member" else ("SH", "SZ")
        candidates = db.execute("""SELECT * FROM jobs WHERE due<=? AND code!=? AND requested=0
            AND cursor=0 AND single_only=0 AND substr(code,-2) IN (?,?) ORDER BY attempted,code""",
            (stamp, code, *venues))
        for candidate in candidates:
            other = self.known.get(candidate["code"])
            if not other:
                continue
            count = other.get("member_count") or 0
            if size + count > BATCH_MEMBER_BUDGET:
                continue
            jobs.append(candidate)
            size += count
            if len(jobs) == limit:
                break
        return jobs

    def params(self, code, cursor, day, now):
        compact = day.replace("-", "")
        if code == "@hot":
            return {"trade_date": compact, "market": "概念板块", "is_new": "N"}
        if code == "@daily":
            return {"trade_date": compact}
        if code == "@names":
            return {"list_status": "L", "limit": 6000}
        page = {"limit": SIZE, "offset": cursor}
        if code.endswith(".TI"):
            return dict(ts_code=code, trade_date=compact, **page)
        if code.endswith(".SI"):
            return dict(l1_code=code, is_new="Y", **page)
        start = date.fromisoformat(day) - timedelta(days=72)
        return dict(index_code=code, start_date=start.strftime("%Y%m%d"), end_date=compact, **page)

    def finish_special(self, code, rows, day, now):
        if code == "@hot":
            path = self.out / "sector-hot.json"
            data = latest_hot(rows, now, self.known)
            if not data or data["rank_time"] < mapping(path).get("rank_time",""):
                return False
            publish(path, data)
            archive_heat(self.out / "sector-heat-samples.json", rows, self.known, now, publish)
            for item in data["items"]:
                self.demand(item["code"], now, interactive=False)
        elif code == "@daily":
            path = self.out / "sector-reference.json"
            data = reference(rows, day, now, self.known)
            return publish_reference(path, data)
        else:
            names = {x["ts_code"]: x["name"] for x in rows if STOCK.fullmatch(str(x.get("ts_code")))
                     and isinstance(x.get("name"), str) and x["name"]}
            if not names:
                return False
            self.names = {**self.names, **names}
            publish(self.private / "stock-names.json", self.names)
        return True

    def member_row(self, api, board, row, day):
        """Return one identified, eligible constituent or the reason this row was ignored."""
        if not isinstance(row, dict):
            return None, "invalid_rows"
        key = BATCH_KEYS.get(api, "l1_code")
        if row.get(key) != board:
            return None, "other_board"
        stock = row.get("ts_code" if api == "index_member_all" else "con_code")
        if not isinstance(stock, str) or not STOCK.fullmatch(stock):
            return None, "invalid_rows"
        weight, stamp = None, ""
        if api == "index_weight":
            stamp = day_text(row.get("trade_date"))
            if not stamp or stamp > day:
                return None, "invalid_rows"
            weight = row.get("weight")
            if not number(weight) or not 0 <= weight <= 100:
                return None, "invalid_rows"
            name = self.names.get(stock)
        elif api == "ths_member":
            # The undated endpoint now returns overlapping historical rosters.
            # Only a single requested session can prove current membership.
            stamp = day_text(row.get("trade_date"))
            if stamp != day:
                return None, "invalid_rows"
            name = row.get("con_name")
        else:
            if (row.get("is_new") == "N" or (day_text(row.get("in_date")) or "") > day
                    or (day_text(row.get("out_date")) or "9999") <= day):
                return None, "inactive_member"
            name = row.get("name")
        if name is not None and not isinstance(name, str):
            return None, "invalid_rows"
        return (board, stamp, stock, name or self.names.get(stock), weight), None

    @staticmethod
    def partial_delay(db, code, reason, expected, stocks, now):
        # Only repeat *identical* single-board responses less often. A changed
        # roster/expected count gets a fresh hour. Never promote a partial list.
        if not code.endswith(".TI") or reason not in ("missing_members", "no_rows"):
            db.execute("DELETE FROM partial_receipts WHERE code=?", (code,))
            return PARTIAL_RETRY_SECONDS
        digest = hashlib.sha256(repr((reason, expected, sorted(s["code"] for s in stocks))).encode()).hexdigest()
        old = db.execute("SELECT digest,repeats FROM partial_receipts WHERE code=?", (code,)).fetchone()
        repeats = min(old["repeats"] + 1, 5) if old and old["digest"]==digest else 1
        db.execute("INSERT OR REPLACE INTO partial_receipts VALUES(?,?,?,?)",
                   (code, digest, repeats, now.timestamp()))
        limit = 12 if is_trading_day(now.date()) is False else 4
        return PARTIAL_RETRY_SECONDS * min(limit, 2 ** (repeats - 1))

    def finish_page(self, db, job, rows, day, now, *, combined=False):
        code, cursor = job["code"], job["cursor"]
        api = api_for(code)
        seen, conflicts, issues = {}, set(), set()
        for row in rows:
            member, issue = self.member_row(api, code, row, day)
            if member is None:
                issues.add(issue)
                continue
            key = (member[1], member[2])
            if key in seen and seen[key] != member:
                conflicts.add(key)
                issues.add("invalid_rows")
            seen[key] = member
        batch = [member for key, member in seen.items() if key not in conflicts]
        signature = hashlib.sha256(repr(sorted((r[1], r[2]) for r in batch)).encode()).hexdigest()
        repeated = cursor and len(rows) >= SIZE and signature == job["signature"]
        if not cursor:
            db.execute("DELETE FROM parts WHERE board=?", (code,))
        db.executemany("INSERT OR REPLACE INTO parts VALUES(?,?,?,?,?)", batch)
        dirty = "invalid_rows" in issues or (cursor and job["reason"] == "invalid_rows")
        if len(rows) >= SIZE and not repeated and cursor < 100000:
            db.execute("""UPDATE jobs SET cursor=cursor+?,signature=?,day=?,due=?,attempted=?,reason=?
                WHERE code=?""", (SIZE, signature, day, now.timestamp()+6, now.timestamp(),
                                  "invalid_rows" if dirty else "paging", code))
            return
        stamp = db.execute("SELECT max(stamp) FROM parts WHERE board=?", (code,)).fetchone()[0]
        stocks = [dict(code=r["stock"],name=r["name"] or self.names.get(r["stock"]),weight_pct=r["weight"])
                  for r in db.execute("SELECT * FROM parts WHERE board=? AND stamp=? ORDER BY weight DESC,stock", (code,stamp))]
        expected = self.known[code].get("member_count")
        if dirty:
            reason = "invalid_rows"
        elif repeated or len(rows) >= SIZE:
            reason = "page_limit"
        elif not stocks:
            reason = "no_matching_rows" if issues or cursor else "no_rows"
        elif expected and len(stocks) < expected:
            reason = "missing_members"
        elif api == "index_weight" and not 97 <= sum(x["weight_pct"] or 0 for x in stocks) <= 103:
            reason = "partial_weights"
        else:
            reason = "ready"
        path = self.members / (code + ".json")
        old = mapping(path)
        newer = (stamp or day) >= (old.get("as_of") or "")
        if not newer:
            reason = "older_reference"
        if combined and reason != "ready":
            self.retry_singly(db, [job], now)
            return

        ready = reason == "ready"
        if newer and (ready or old.get("status") != "ready"):
            listed, as_of = stocks, stamp or None
            if not ready and len(old.get("members", [])) > len(listed):
                listed, as_of = old["members"], old.get("as_of")
            payload = dict(schema_version=1, source="sxdata_sector_members", code=code,
                           status="ready" if ready else "partial", method=api, as_of=as_of,
                           checked_at=now.isoformat(timespec="seconds"), expected_count=expected, members=listed)
            if not ready:
                payload["reason"] = "previous_members" if not stocks and listed else reason
            publish(path, listed_constituents(payload,self.retired,self.hk_names,now.date().isoformat()))
        interval = self.partial_delay(db, code, reason, expected, stocks, now)
        delay = (3*86400 if api == "index_weight" else 86400) if ready else interval
        if ready and api == "ths_member":
            # Avoid rolling a late check through the next trading session and
            # requesting the exact same Friday snapshot again over a weekend.
            session = next_trading_day(date.fromisoformat(day))
            if session:
                delay = max(60, member_slot(code, session, now.tzinfo) - now.timestamp())
        db.execute("DELETE FROM parts WHERE board=?", (code,))
        db.execute("""UPDATE jobs SET cursor=0,day='',signature='',attempted=?,due=?,requested=0,failures=0,
                      single_only=0,reason=? WHERE code=?""", (now.timestamp(),now.timestamp()+delay,reason,code))

    def retry_singly(self, db, jobs, now):
        db.executemany("DELETE FROM parts WHERE board=?", ((job["code"],) for job in jobs))
        db.executemany("""UPDATE jobs SET single_only=1,reason='single_check',attempted=?,due=? WHERE code=?""",
                       ((now.timestamp(), now.timestamp(), job["code"]) for job in jobs))

    def finish_batch(self, db, jobs, api, rows, day, now):
        key = BATCH_KEYS[api]
        groups = {job["code"]: [] for job in jobs}
        # A full page has no provable per-board end. Restart each code at offset zero.
        if len(rows) >= SIZE or any(not isinstance(row, dict) or not isinstance(row.get(key), str)
                                    or not CODE.fullmatch(row[key]) for row in rows):
            self.retry_singly(db, jobs, now)
            return
        for row in rows:
            if row[key] in groups:
                groups[row[key]].append(row)
        for job in jobs:
            self.finish_page(db, job, groups[job["code"]], day, now, combined=True)

    def apply(self, db, job, rows, day, now):
        code = job["code"]
        if code not in SPECIAL:
            self.finish_page(db, job, rows, day, now)
            return
        ok = self.finish_special(code, rows, day, now)
        interval = {"@hot":1800,"@daily":3600,"@names":7*86400}[code] if ok else 1800
        db.execute("UPDATE jobs SET due=?,attempted=?,reason=?,failures=0 WHERE code=?",
                   (now.timestamp()+interval, now.timestamp(),"ready" if ok else "no_rows",code))

    def history_delay(self, job, now):
        # The off-hours directory loop otherwise lands immediately before both reserved ticks.
        # Keep interactive, price and hot-list requests ahead of the historical cross section.
        seconds = now.second + now.microsecond / 1_000_000
        if job["requested"] or job["code"] in SPECIAL:
            return 0
        if delay := release_window_delay(now):
            return min(4,delay)
        if seconds<40 and (delay := night_wait(now,self.minute_window.parent)):
            return delay
        # A membership request can wait six seconds under the shared lock.
        # Reserve the index worker's :55 slot only while it has a real batch.
        if 42 <= seconds < 57:
            try:
                pending = mapping(self.minute_window).get("pending_at")
                if number(pending) and 0 <= now.timestamp()-pending < 128:
                    return min(3,57-seconds)
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        # Do not hold the shared relay while waiting for a membership slot.
        # A completed archive slice reserves the start of the next minute.
        # Extend only while the collector is actually processing another
        # batch. Its cutoff is :47. Interactive and hot jobs bypass this.
        if seconds < 47 and archive_interval(now) == 3:
            try:
                recent = read_gate().get("usage", {}).get("recent", [])
                for event in reversed(recent):
                    if event.get("worker") != "cycle_collect":
                        continue
                    if event.get("outcome") in ("ok", "in_flight"):
                        age = now.timestamp() - event.get("started_at", 0)
                        if 0 <= age <= 110:
                            until = 47 if age < 11 else 28
                            if seconds < until:
                                return min(3, until-seconds)
                    break
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        weekend = now.weekday() >= 5 and is_trading_day(now.date()) is False
        if not weekend and not 31 <= seconds < 47:
            return 0
        try:
            # An unattended membership sweep can occupy every 8-second gap.
            # Leave one quiet interval for a previously deferred weekend
            # benchmark. Recheck the queue frequently for user requests.
            if weekend and now.minute % 5 == 2 and 31 <= seconds < 44:
                marker = mapping(self.history_status.with_name("index-yield.json"))
                if isinstance(marker, dict) and marker.get("minute") == now.isoformat(timespec="minutes"):
                    return min(4, 44 - seconds)
            progress = mapping(self.history_status)
            if not progress.get("target"):
                return 0
            latest = datetime.fromisoformat(progress["updated_at"])
            if not 0 <= (now - latest).total_seconds() <= 150:
                return 0
        except (KeyError, ValueError, TypeError, OSError):
            return 0
        # During a verified weekend backlog, leave :58 for routine membership
        # refreshes. Wake frequently so user demand can still take precedence.
        if (weekend and progress["target"].get("api") in ("daily", "daily_basic")
                and progress.get("outcome") in ("received", "history_minute_budget",
                                                "priority_traffic", "scheduled_priority_job", "local_only")
                and any(progress.get("expected_sessions", 0) - progress.get("coverage", {}).get(key, 0) >= 8
                        for key in ("float_market_cap", "trading_amount"))):
            return min(4, 58 - seconds) if seconds < 58 else 0
        return 47 - seconds if 31 <= seconds < 47 else 0

    def work(self, token, now):
        try:
            self.refresh_listings(now)
        except (ValueError,TypeError,AttributeError,OSError):
            # A damaged local directory must not block the next quote.
            self.retired, self.hk_names = {}, {}
            self.listing_version = None
        phase = market_session(now)["phase"]
        trading = phase in {"morning","afternoon","closing_auction"}
        active = trading or phase == "opening_auction"
        with closing(self.connect()) as db:
            self.queue_undated(db, now)
            paused = set() if active else slow_history_feeds(now, read_gate, "sector_directory")
            job = self.scheduling(db, now.timestamp(), paused)
            if job is None:
                return 12
            if not active and (delay := self.history_delay(job, now)):
                return delay
            code = job["code"]
            day = job["day"] or now.date().isoformat()
            if code in {"@daily","@hot"} or code.endswith(".TI"):
                # Membership is published for the current trading session before
                # the open. Closing prices still require the evening settlement.
                target = previous_trading_day(now.date(), include_today=code!="@daily" or now.hour>=19)
                if target is None:
                    return 60
                day = target.isoformat()
                if code.endswith(".TI") and job["cursor"]:
                    # A previous build stored undated parts. A midnight rollover
                    # can also invalidate the offset. Restart only this job.
                    stamps = {r[0] for r in db.execute("SELECT DISTINCT stamp FROM parts WHERE board=?", (code,))}
                    if job["day"] != day or stamps != {day}:
                        with db:
                            db.execute("DELETE FROM parts WHERE board=?", (code,))
                            db.execute("""UPDATE jobs SET cursor=0,day='',signature='',single_only=1,
                                          reason='single_check' WHERE code=?""", (code,))
                        job = db.execute("SELECT * FROM jobs WHERE code=?", (code,)).fetchone()
            if code=="@hot" and (is_trading_day(now.date()) is not True or now.hour<8 or now.hour>22):
                with db:
                    db.execute("UPDATE jobs SET due=? WHERE code=?", (now.timestamp()+1800,code))
                return 1
            api = api_for(code)
            jobs = self.background_batch(db, job, now.timestamp())
            params = self.params(code, job["cursor"], day, now)
            if len(jobs) > 1:
                params[BATCH_KEYS[api]] = ",".join(item["code"] for item in jobs)
            try:
                yielding = trading or active and (self.yield_since is None or time.monotonic() - self.yield_since < 300)
                rows = local_request(token, api, params, yielding, priority=bool(job["requested"] or code in SPECIAL))
                self.yield_since = None
            except _Failure as e:
                if e.code == "relay_busy":
                    if self.yield_since is None:
                        self.yield_since = time.monotonic()
                    return 9 if active else 2
                retry = max(8, e.retry_seconds, 0 if e.deferred else min(21600,60*2**min(8,job["failures"])))
                with db:
                    db.executemany("""UPDATE jobs SET due=?,attempted=?,failures=failures+?,
                        reason=CASE WHEN cursor>0 AND reason='invalid_rows' THEN reason ELSE ? END,
                        single_only=max(single_only,?) WHERE code=?""",
                        ((now.timestamp()+retry, now.timestamp(), int(not e.deferred), e.code,
                          int(len(jobs)>1 and not e.deferred), item["code"]) for item in jobs))
                # A shared cooldown applies to all jobs using that API. Skip the queue as a group.
                if gate_state(api)[0] > 2:
                    pattern = {"index_weight":( "%.SH","%.SZ"),"index_member_all":("%.SI",),"ths_member":("%.TI",)}.get(api,())
                    with db:
                        for pat in pattern:
                            db.execute("UPDATE jobs SET due=max(due,?) WHERE code LIKE ?",(now.timestamp()+gate_state(api)[0],pat))
                return 4 if e.deferred else 18
            with db:
                observed = shanghai_now()
                if len(jobs) > 1:
                    self.finish_batch(db, jobs, api, rows, day, observed)
                else:
                    self.apply(db, job, rows, day, observed)
            print(json.dumps({"sector_job":code,"api":api,"codes":len(jobs),"rows":len(rows)}),flush=True)
        return 1 if trading else 60 if active else 8


def background_delay(now):
    if market_session(now)["phase"] not in {"morning","afternoon","closing_auction"}:
        return 0
    second = now.second + now.microsecond / 1_000_000
    return 0 if 56 <= second < 57.5 else (56 - second) % 60


class MemberLiquidity:
    """Subset the daily public catalog to the current board at response time.

    Keep one dated fact per code, matching the client preference order. The
    original roster files also serve research workers and remain untouched.
    """
    def __init__(self, directory):
        self.path = directory / "valuation-history/liquidity.json"
        self.version = None
        self.facts = {}

    def current(self):
        from public_snapshot_db import file_version, reusable_version
        version = file_version(self.path)
        if self.version == version:
            return self.facts
        if not 0 < version[2] < 12_000_000:
            raise ValueError("liquidity size")
        packet = json.loads(self.path.read_bytes())
        if packet.get("schema_version") != 1 or not isinstance(packet.get("items"), dict):
            raise ValueError("liquidity catalog")
        facts = {}
        for key, fields in packet["items"].items():
            if not re.fullmatch(r"stock:[0-9]{6}\.(?:SH|SZ|BJ|NQ)",key) or not isinstance(fields,dict):
                continue
            for metric, units in (("volume",("股","份")),("amount",("元",)),("float_shares",("股","份"))):
                fact = fields.get(metric)
                if not isinstance(fact, dict):
                    continue
                n, unit, as_of = fact.get("value"), fact.get("unit"), fact.get("as_of")
                if (type(n) not in (int,float) or not math.isfinite(n) or n < 0 or unit not in units
                        or not isinstance(as_of,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",as_of)):
                    continue
                try:
                    date.fromisoformat(as_of)
                except ValueError:
                    continue
                facts[key[6:]] = {metric:{"value":n,"unit":unit,"as_of":as_of}}
                break
        if not facts or file_version(self.path) != version:
            raise ValueError("inconsistent liquidity snapshot")
        self.facts = facts
        self.version = reusable_version(version)
        return facts

    def encode(self, packet, fallback):
        try:
            members = packet.get("members")
            if not members:
                return fallback
            facts = self.current()
            subset = {m["code"]:facts[m["code"]] for m in members if m.get("code") in facts}
            return json.dumps(dict(packet, member_liquidity=subset), ensure_ascii=False,
                              allow_nan=False, separators=(",", ":")).encode()
        except (ValueError, AttributeError, TypeError, OSError, OverflowError, RecursionError):
            return fallback


def serve(directory, token):
    liquidity = MemberLiquidity(directory.out)
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            m = re.fullmatch(r"/data/sector-members/(" + CODE.pattern + r")\.json", path)
            if not m or m[1] not in directory.known:
                self.send_error(404)
                return
            code = m[1]
            path = directory.members / (code + ".json")
            try:
                body = path.read_bytes()
                packet = json.loads(body)
                ready = packet.get("status") == "ready"
                body = liquidity.encode(packet,body)
                status = 200
            except FileNotFoundError:
                ready = False
                status = 202
                body = json.dumps(dict(schema_version=1, source="sxdata_sector_members", code=code,
                                  status="pending", method=api_for(code), members=[])).encode()
            if not ready:
                directory.demand(code, shanghai_now())
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    sock = Path(os.environ["RUNTIME_DIRECTORY"]) / "members.sock"
    sock.unlink(missing_ok=True)
    with UnixStreamServer(str(sock),Handler) as server:
        os.chmod(sock,0o660)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        watchdog = Watchdog()
        while True:
            try:
                now = shanghai_now()
                delay = background_delay(now) or directory.work(token,now)
            except (OSError,ValueError,sqlite3.Error) as e:
                print(json.dumps({"sector_job_error":type(e).__name__}),flush=True)
                delay=20
            watchdog.tick()
            time.sleep(delay)


if __name__=="__main__":
    token = primary_token()
    serve(Directory(),token)
