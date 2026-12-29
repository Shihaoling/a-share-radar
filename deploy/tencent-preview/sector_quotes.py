"""Collect searchable exchange sectors in existing index slots and publish their real observations."""
from contextlib import closing
import fcntl
import json
import re
import sqlite3


def catalog_codes(path):
    try:
        doc = json.loads(path.read_bytes())
        if doc["schema_version"] != 1 or not 1 <= len(doc["items"]) <= 750:
            raise ValueError("invalid sector catalog size or version")
        codes = [row["code"] for row in doc["items"]]
        if (not all(isinstance(code, str) and re.fullmatch(r"[0-9]{6}\.(?:SH|SZ)", code) for code in codes)
                or len(set(codes)) != len(codes)):
            raise ValueError("invalid or duplicate sector code")
        return {code: code for code in codes}
    except (OSError, KeyError, TypeError, ValueError):
        return {}


class IndexBatches:
    """Use the combined universe when supported and protect core quotes on fallback."""
    def __init__(self, core, codes, *, prefer_combined=False):
        self.core = core
        self.all = {**codes, **core}  # Keep existing market entity IDs on shared codes.
        self.prefer_combined = prefer_combined
        self.directory_turn = False
        self.exchange = "SH"
        self.split_until = 0

    def choose(self, stamp):
        if not self.directory_turn:
            return self.core, None
        if stamp >= self.split_until:
            return self.all, None
        suffix = "." + self.exchange
        return {code: ident for code, ident in self.all.items() if code.endswith(suffix)}, "*" + suffix

    def finish(self, stamp, fetched_count, expected):
        # A provider may truncate a long code list. Use the two verified venue
        # wildcards for the next ten minutes, then try the combined list again.
        if self.directory_turn:
            if stamp < self.split_until:
                self.exchange = "SZ" if self.exchange == "SH" else "SH"
            elif fetched_count < expected * .9:
                self.split_until = stamp + 600
        self.directory_turn = (self.prefer_combined and stamp >= self.split_until) or not self.directory_turn


SCHEMA = """
CREATE TABLE IF NOT EXISTS latest (
    id TEXT PRIMARY KEY, source_stamp TEXT NOT NULL, body TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS samples (
    id TEXT, minute TEXT, source_stamp TEXT NOT NULL, price REAL NOT NULL,
    PRIMARY KEY(id,minute)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS dirty_charts (id TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS mark_chart AFTER INSERT ON samples
BEGIN INSERT OR IGNORE INTO dirty_charts VALUES (new.id); END;
CREATE TABLE IF NOT EXISTS publication (day TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sector_close (
    id TEXT NOT NULL, day TEXT NOT NULL, price REAL NOT NULL, previous REAL NOT NULL,
    change REAL NOT NULL, provider TEXT NOT NULL, PRIMARY KEY(id,day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sector_recovery (
    id TEXT NOT NULL, minute TEXT NOT NULL, source_stamp TEXT NOT NULL,
    price REAL NOT NULL, available_at TEXT NOT NULL, PRIMARY KEY(id,minute)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS mark_recovered_chart AFTER INSERT ON sector_recovery
BEGIN INSERT OR IGNORE INTO dirty_charts VALUES (new.id); END;
CREATE TABLE IF NOT EXISTS sector_checks (
    day TEXT NOT NULL, id TEXT NOT NULL, checked REAL NOT NULL, attempts INTEGER NOT NULL,
    outcome TEXT NOT NULL, received INTEGER NOT NULL, missing INTEGER NOT NULL,
    PRIMARY KEY(day,id)
) WITHOUT ROWID;
"""


def chart_packet(db, code, day):
    points = db.execute("""SELECT source_stamp,price FROM samples
        WHERE id=? AND minute BETWEEN ? AND ? ORDER BY minute""",
        (code, day + "T09:30", day + "T15:00")).fetchall()
    additions = db.execute("""SELECT r.source_stamp,r.price FROM sector_recovery r
        WHERE r.id=? AND r.minute BETWEEN ? AND ? AND NOT EXISTS (
        SELECT 1 FROM samples s WHERE s.id=r.id AND s.minute=r.minute)
        ORDER BY r.minute""", (code,day+"T09:30",day+"T15:00")).fetchall()
    packet = {"schema_version": 1, "source": "sxdata_relay", "trade_date": day,
              "id": code, "points": sorted(points+additions) if additions else points}
    if additions:
        packet["recovered_minutes"] = [stamp[:16] for stamp,_ in additions]
        packet["recovery_source"] = "idx_mins"
    return packet


class SectorFeed:
    def __init__(self, private, directory, codes, publish):
        self.database = private / "sector-directory.sqlite3"
        self.lock = private / "sector-directory.lock"
        self.directory = directory
        self.codes = codes
        self.publish = publish
        self.day = None

    def update(self, history, core_ids, fetched, now):
        # Only directory publishers use this lock. It also serializes a manual
        # lunch/close bootstrap with startup and never spans an upstream call.
        day = now.date().isoformat()
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with closing(sqlite3.connect(self.database, timeout=2)) as db:
                if self.day != day:
                    db.executescript(SCHEMA)
                recorded = db.execute("SELECT day FROM publication").fetchone()
                if recorded and recorded[0] > day:
                    return
                initialize = self.day != day
                first_day = not recorded or recorded[0] != day
                with db:
                    if initialize and history is not None:
                        # Preserve this morning's actual core minutes when the
                        # directory is first enabled in the middle of the day.
                        for code in self.codes.keys() & core_ids:
                            rows = history.execute("""SELECT id,minute,source_stamp,price FROM samples
                                WHERE id=? AND minute BETWEEN ? AND ? ORDER BY minute""",
                                (code, day + "T09:30", day + "T15:00"))
                            db.executemany("INSERT OR IGNORE INTO samples VALUES (?,?,?,?)", rows)
                    changed = self._store(db, fetched, day)
                    if first_day:
                        db.execute("DELETE FROM publication")
                        db.execute("INSERT INTO publication VALUES (?)", (day,))
                    if initialize:
                        # Also repairs a chart lost after a service interruption.
                        db.executemany("INSERT OR IGNORE INTO dirty_charts VALUES (?)", ((c,) for c in self.codes))
                self._project(db, now, day, changed or initialize or first_day)
                self.day = day

    def _store(self, db, fetched, day):
        changed = False
        for quote in fetched:
            code = quote["id"]
            if code not in self.codes or quote["quote_date"] != day:
                continue
            stamp = quote["quote_timestamp"]
            body = json.dumps(quote, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            count = db.execute("""INSERT INTO latest VALUES (?,?,?) ON CONFLICT(id) DO UPDATE
                SET source_stamp=excluded.source_stamp,body=excluded.body
                WHERE excluded.source_stamp>latest.source_stamp OR
                    (excluded.source_stamp=latest.source_stamp AND latest.body!=excluded.body)""",
                (code, stamp, body)).rowcount
            changed |= bool(count)
            hhmm = stamp[11:16]
            if "09:30" <= hhmm <= "11:30" or "13:00" <= hhmm <= "15:00":
                db.execute("INSERT OR IGNORE INTO samples VALUES (?,?,?,?)",
                           (code, stamp[:16], stamp, quote["price"]))
        return changed

    def _project(self, db, now, day, write_quotes):
        path = self.directory / "sector-quotes.json"
        # Write the latest first so a slower chart/disk cannot hide new prices.
        if write_quotes or not path.is_file():
            quotes = []
            for code, body in db.execute("SELECT id,body FROM latest ORDER BY id"):
                if code in self.codes:
                    quote = json.loads(body)
                    close = db.execute("SELECT price,previous,change,provider FROM sector_close WHERE id=? AND day=?",
                                       (code,quote["quote_date"])).fetchone()
                    if close:
                        quote["daily_quote"] = dict(price=close[0],previous_close=close[1],change_pct=close[2],
                            provider=close[3],quote_date=quote["quote_date"],timestamp_quality="daily_close")
                    if quote["quote_date"] < day:
                        quote["stale"] = True
                    quotes.append(quote)
            self.publish(path, {"schema_version": 1, "source": "sxdata_relay", "trade_date": day,
                                "generated_at": now.isoformat(), "sectors": quotes})
        dirty = [row[0] for row in db.execute("SELECT id FROM dirty_charts")]
        prior = None
        if dirty:
            from pipeline.calendar import is_trading_day, previous_trading_day
            if day == now.date().isoformat() and ((now.hour,now.minute)<(9,30) or is_trading_day(day) is False):
                previous = previous_trading_day(day)
                prior = previous.isoformat() if previous else None
        for code in dirty:
            if code not in self.codes:
                continue
            packet = chart_packet(db,code,day)
            if prior and not packet["points"]:
                earlier = chart_packet(db,code,prior)
                if earlier["points"]:
                    packet["previous_session"] = earlier
            self.publish(self.directory / "sector-intraday" / (code + ".json"), packet)
        if dirty:
            with db:
                db.execute("DELETE FROM dirty_charts")


def publish_sector_closes(source, state, day, now, codes, publish):
    """Keep the authenticated daily close separate from the last intraday tick."""
    from closing_universe import official_close, valid_number
    feed = SectorFeed(state/"relay", state/"quote-output", codes, publish)
    if not codes or not feed.database.is_file() or day > now.date().isoformat():
        return 0
    saved = []
    for code, price, previous, change, provider in source.execute(
            """SELECT code,close,pre_close,pct_chg,source FROM bars WHERE kind='sector' AND day=?""", (day,)):
        if (code not in codes or not official_close("exchange_sector",code,price,provider)
                or not valid_number(previous) or previous <= 0):
            continue
        relative = 100*(price/previous-1)
        if not valid_number(change):
            change = relative
        if abs(relative-change) <= .02:
            saved.append((code,day,price,previous,change,provider))
    if not saved:
        return 0
    with feed.lock.open("a") as lock, closing(sqlite3.connect(feed.database,timeout=1)) as db:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db.executescript(SCHEMA)
        current = db.execute("SELECT day FROM publication").fetchone()
        if current != (day,):
            # The container date advances at midnight. A late official close
            # can only attach to a retained tick of the exact preceding day.
            from pipeline.calendar import previous_trading_day
            prior = previous_trading_day(now.date())
            if (current != (now.date().isoformat(),) or not prior or prior.isoformat()!=day
                    or (now.hour,now.minute)>=(9,30)):
                return 0
        with db:
            db.executemany("""INSERT INTO sector_close VALUES(?,?,?,?,?,?) ON CONFLICT(id,day) DO UPDATE
                SET price=excluded.price,previous=excluded.previous,change=excluded.change,provider=excluded.provider
                WHERE (price,previous,change,provider) !=
                      (excluded.price,excluded.previous,excluded.change,excluded.provider)""",saved)
        feed._project(db,now,current[0],True)
    return len(saved)
