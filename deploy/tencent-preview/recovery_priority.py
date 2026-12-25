"""Rank outstanding collection gaps by data importance and time lost.

Market quotes always outrank news, announcements and research reports. Within a
kind, a gap that has been missing longer is more urgent. Collectors register the
gaps they still see, resolve the ones they repaired, and take the highest scoring
work in the next scheduled window. Lower-priority backfill windows step aside
while a recently observed quote gap remains open.
"""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time as day_time
import json
from pathlib import Path
import time as clock

from pipeline.calendar import SHANGHAI
from relay_common import STATE
from collector_db import connect as collector_connect, retry_locked

# The smallest possible quote score must stay above the largest possible score of
# any other kind, so a stale article can never displace a fresh quote gap.
WEIGHTS = {
    "quote": 100.0,
    "announcement": 24.0,
    "research": 22.0,
    "news": 20.0,
    "other": 8.0,
}
AGE_BOOST = 3.0
AGE_CAP_SECONDS = 7 * 24 * 3600
QUOTE_FLOOR = WEIGHTS["quote"]
OTHER_CEILING = max(value for kind, value in WEIGHTS.items() if kind != "quote") * (1 + AGE_BOOST)
assert QUOTE_FLOOR > OTHER_CEILING, "quote priority must dominate every other kind"

# A quote gap only presses lower-priority backfill after it survived one full
# recovery window. Very old, permanently unrecoverable history is excluded so it
# cannot starve news, announcement and report work indefinitely.
DEFER_AFTER_SECONDS = 15 * 60
DEFER_UNTIL_SECONDS = 24 * 3600
RECENT_OBSERVATION_SECONDS = 10 * 60
MAX_CONSECUTIVE_DEFERRALS = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_gaps (
    kind TEXT NOT NULL, gap_key TEXT NOT NULL,
    missing_since REAL NOT NULL, last_seen REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, resolved_at REAL,
    PRIMARY KEY(kind,gap_key)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS recovery_gaps_open
    ON recovery_gaps(resolved_at,kind,missing_since);
CREATE TABLE IF NOT EXISTS recovery_meta (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
) WITHOUT ROWID;
"""


def epoch(value=None):
    """Accept epoch seconds, dates, datetimes or ISO stamps; return epoch seconds."""
    if value is None:
        return clock.time()
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=SHANGHAI)).timestamp()
    text = str(value)
    if len(text) >= 16 and text[10] in "T ":
        try:
            return datetime.fromisoformat(text[:16]).replace(tzinfo=SHANGHAI).timestamp()
        except ValueError:
            pass
    try:
        day = date.fromisoformat(text[:10])
    except ValueError:
        return clock.time()
    return datetime.combine(day, day_time(15, 0)).replace(tzinfo=SHANGHAI).timestamp()


def due_stamp(value, *, hour=15, minute=0):
    """When a dated observation should have been available (Shanghai time)."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=SHANGHAI)).timestamp()
    text = str(value)
    if len(text) >= 16 and text[10] in "T ":
        try:
            return datetime.fromisoformat(text[:16]).replace(tzinfo=SHANGHAI).timestamp()
        except ValueError:
            pass
    try:
        day = date.fromisoformat(text[:10])
    except ValueError:
        return clock.time()
    return datetime.combine(day, day_time(hour, minute)).replace(tzinfo=SHANGHAI).timestamp()


def score(kind, missing_since, now=None):
    """Importance weight scaled by how long the data has been missing."""
    now = epoch(now)
    age = max(0.0, now - epoch(missing_since))
    freshness = 1.0 + AGE_BOOST * min(age, AGE_CAP_SECONDS) / AGE_CAP_SECONDS
    return WEIGHTS.get(kind, WEIGHTS["other"]) * freshness


def chunks(items, size=400):
    for start in range(0, len(items), size):
        yield items[start:start + size]


_bounded_writes = ContextVar("bounded_recovery_writes", default=False)


@contextmanager
def bounded_writes():
    """Don't spend a scheduled market sweep waiting on the independent ledger."""
    token = _bounded_writes.set(True)
    try:
        yield
    finally:
        _bounded_writes.reset(token)


def _write(path, task):
    short = _bounded_writes.get()
    with closing(collector_connect(path, **({"timeout": .35} if short else {}))) as db:
        def run():
            with db:
                return task(db)
        return retry_locked(run, attempts=3 if short else 4, base=.12 if short else .4)


def _read(path, task):
    with closing(collector_connect(path)) as db:
        return task(db)


class GapLedger:
    """Small, separate SQLite ledger so recovery scheduling never contends with
    the quote and research databases."""

    def __init__(self, path=None, *, state=STATE):
        self.path = Path(path) if path is not None else Path(state) / "recovery" / "gaps.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write(self.path, lambda db: db.executescript(SCHEMA))

    def observe(self, kind, gaps, now=None, *, refresh=True):
        """Register gaps still missing; the first sighting fixes their age.

        ``gaps`` accepts plain keys (first seen now) or ``(key, missing_since)``
        pairs. A previously resolved gap that reappears starts a new lifetime.
        A read from the local cache may discover a new or reopened gap, but
        it cannot confirm that an existing gap is still missing upstream.
        Pass refresh=False for such replays to preserve the priority clock.
        """
        seen = epoch(now)
        rows = []
        for item in gaps:
            key, since = item if isinstance(item, (tuple, list)) and len(item) == 2 else (item, seen)
            rows.append((kind, str(key), epoch(since), seen))
        if not rows:
            return 0

        def task(db):
            db.executemany("""UPDATE recovery_gaps SET missing_since=?,last_seen=?,resolved_at=NULL,attempts=0
                              WHERE kind=? AND gap_key=? AND resolved_at IS NOT NULL""",
                           ((since, seen, kind, key) for kind, key, since, seen in rows))
            db.executemany("""INSERT OR IGNORE INTO recovery_gaps
                              (kind,gap_key,missing_since,last_seen) VALUES(?,?,?,?)""", rows)
            if refresh:
                db.executemany("""UPDATE recovery_gaps SET last_seen=?
                                  WHERE kind=? AND gap_key=? AND resolved_at IS NULL""",
                               ((seen, kind, key) for kind, key, _since, seen in rows))
            return len(rows)

        return _write(self.path, task)

    def resolve(self, kind, keys, now=None):
        seen = epoch(now)
        rows = [(seen, kind, str(key)) for key in keys]
        if not rows:
            return 0

        def task(db):
            return db.executemany("""UPDATE recovery_gaps SET resolved_at=?,last_seen=?
                                    WHERE kind=? AND gap_key=? AND resolved_at IS NULL""",
                                  ((seen, seen, kind, key) for seen, kind, key in rows)).rowcount

        return _write(self.path, task)

    def resolve_observed(self, kind, read_receipts):
        """Acknowledge only the observation that produced each durable receipt.

        Read the committed receipts after taking the ledger writer lock. Even
        another observation in the same second must either be visible to this
        local read or acquire the ledger writer afterwards and reopen the key.
        The caller retains the receipts on contention.
        """
        with closing(collector_connect(self.path, timeout=0.2, wal=False)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = ((done, done, kind, str(key), seen) for key, seen, done in read_receipts() if done >= seen)
            return db.executemany("""UPDATE recovery_gaps SET resolved_at=?,last_seen=?
                                  WHERE kind=? AND gap_key=? AND last_seen=? AND resolved_at IS NULL""",
                                  rows).rowcount

    def open_keys(self, kind, prefix):
        """Return only the requested queue, without scoring unrelated history."""
        return _read(self.path, lambda db: [r[0] for r in db.execute(
            """SELECT gap_key FROM recovery_gaps WHERE kind=? AND resolved_at IS NULL
               AND substr(gap_key,1,?)=? ORDER BY gap_key""", (kind, len(prefix), prefix))])

    def attempted(self, kind, keys, *, window=None):
        """Count completed exact-code checks, including confirmed empty replies."""
        rows = [(kind, key) for key in set(keys)]
        if not rows:
            return 0

        def task(db):
            selected = rows
            if window is not None:
                # The same public reply may be replayed after the DB commit but
                # before the report is published. Count it once, atomically.
                db.execute("BEGIN IMMEDIATE")
                key = "attempted/" + kind
                record = db.execute("SELECT value FROM recovery_meta WHERE key=?", (key,)).fetchone()
                current = json.loads(record[0]) if record else {}
                seen = set(current.get("keys", ())) if current.get("window") == window else set()
                selected = [pair for pair in rows if pair[1] not in seen]
                seen.update(pair[1] for pair in selected)
                db.execute("INSERT OR REPLACE INTO recovery_meta VALUES(?,?)",
                           (key, json.dumps({"window": window, "keys": sorted(seen)})))
            return db.executemany("""UPDATE recovery_gaps SET attempts=attempts+1
                                   WHERE kind=? AND gap_key=? AND resolved_at IS NULL""", selected).rowcount

        return _write(self.path, task)

    def rank(self, kind, keys, now=None, *, preserve_ties=False):
        """Return keys ordered by priority; unregistered keys count as brand new."""
        seen = epoch(now)
        keys = [str(key) for key in keys]
        if not keys:
            return []
        first = {}
        for group in chunks(keys):
            sql = ("SELECT gap_key,missing_since FROM recovery_gaps WHERE kind=? "
                   "AND resolved_at IS NULL AND gap_key IN (%s)" % ",".join("?" * len(group)))
            rows = _read(self.path, lambda db, group=group, sql=sql:
                         db.execute(sql, [kind, *group]).fetchall())
            first.update(dict(rows))
        # A caller may already have sorted same-day symbols by the time they
        # were last tried. Preserve that order on equal scores.
        return sorted(keys, key=lambda key: (-score(kind, first.get(key, seen), seen),
                                             "" if preserve_ties else key))

    def pending(self, kind=None, now=None):
        seen = epoch(now)
        sql = ("SELECT kind,gap_key,missing_since,last_seen,attempts FROM recovery_gaps "
               "WHERE resolved_at IS NULL" + (" AND kind=?" if kind else ""))
        args = (kind,) if kind else ()
        rows = _read(self.path, lambda db: db.execute(sql, args).fetchall())
        items = []
        for kind_name, key, since, last_seen, attempts in rows:
            age = max(0.0, seen - since)
            items.append({"kind": kind_name, "gap_key": key, "score": round(score(kind_name, since, seen), 2),
                          "age_seconds": round(age), "missing_since": since, "last_seen": last_seen,
                          "attempts": attempts})
        items.sort(key=lambda row: (-row["score"], row["gap_key"]))
        return items

    def _meta(self, key, default=""):
        row = _read(self.path, lambda db:
                    db.execute("SELECT value FROM recovery_meta WHERE key=?", (key,)).fetchone())
        return row[0] if row else default

    def _set_meta(self, key, value):
        _write(self.path, lambda db:
               db.execute("INSERT OR REPLACE INTO recovery_meta VALUES(?,?)", (key, str(value))))

    def reset_deferral(self, kind):
        self._set_meta("deferrals:" + kind, 0)

    def should_defer(self, kind, now=None):
        """True when a low-priority backfill window should yield its turn.

        Only recently observed, still-unrepaired quote gaps that survived at
        least one recovery window create pressure. After two consecutive yields
        the window runs anyway, so news/announcement/report work cannot starve.
        """
        if kind == "quote":
            return False
        seen = epoch(now)
        urgent = _read(self.path, lambda db: db.execute(
            """SELECT 1 FROM recovery_gaps WHERE resolved_at IS NULL AND kind='quote'
               AND missing_since BETWEEN ? AND ? AND last_seen>=? LIMIT 1""",
            (seen-DEFER_UNTIL_SECONDS, seen-DEFER_AFTER_SECONDS,
             seen-RECENT_OBSERVATION_SECONDS)).fetchone())
        if not urgent:
            self.reset_deferral(kind)
            return False
        key = "deferrals:" + kind
        try:
            count = int(self._meta(key, "0")) + 1
        except ValueError:
            count = 1
        if count > MAX_CONSECUTIVE_DEFERRALS:
            self.reset_deferral(kind)
            return False
        self._set_meta(key, count)
        return True

    def summary(self, now=None, limit=12):
        seen = epoch(now)
        items = self.pending(now=seen)
        by_kind = {}
        for row in items:
            by_kind[row["kind"]] = by_kind.get(row["kind"], 0) + 1
        return {
            "schema_version": 1,
            "generated_at": datetime.fromtimestamp(seen, SHANGHAI).isoformat(timespec="seconds"),
            "policy": {
                "quote_always_first": True,
                "weights": WEIGHTS,
                "age_boost": AGE_BOOST,
                "age_cap_days": AGE_CAP_SECONDS / 86400,
                "defer_after_minutes": DEFER_AFTER_SECONDS / 60,
                "max_consecutive_deferrals": MAX_CONSECUTIVE_DEFERRALS,
            },
            "open_gaps": len(items),
            "by_kind": by_kind,
            "queue": [{key: row[key] for key in ("kind", "gap_key", "score", "age_seconds")}
                      for row in items[:limit]],
        }


def ledger(state=STATE):
    """Shared accessor used by collectors and the health publisher."""
    return GapLedger(state=state)
