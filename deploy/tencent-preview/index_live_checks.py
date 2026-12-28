"""Short-lived display overlays for completed index minutes, never training input.

The primary calendar, minute tasks and original clock labels are authoritative.
A wire snapshot is eligible only after multiple empty, same-day primary replies.
Keep it outside samples and minute_recovery so the normal retries never stop.
"""
from datetime import datetime, timedelta
import http.client
import re
import time

from pipeline.calendar import is_trading_day, previous_trading_day
from index_minute_checks import exchange_symbol, price, primary_close

SCHEMA = """
CREATE TABLE IF NOT EXISTS index_display_minutes (
 id TEXT NOT NULL, minute TEXT NOT NULL, price REAL NOT NULL, code TEXT NOT NULL,
 observed TEXT NOT NULL, received TEXT NOT NULL,
 PRIMARY KEY(id,minute)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS index_display_checks (
 day TEXT NOT NULL, id TEXT NOT NULL, checked REAL NOT NULL, outcome TEXT NOT NULL,
 added INTEGER NOT NULL, PRIMARY KEY(day,id)
) WITHOUT ROWID;
"""
MAX_BATCH = 4


def verify_snapshot(response, code, now, raw, previous):
    """Return only completed labels also supported by the same session's own ticks.

    The active last point often carries the *next* clock label. It can validate
    the snapshot header, but must never be published as a completed observation.
    """
    symbol = exchange_symbol(code)
    key = now.strftime("%Y%m%d")
    day = now.date().isoformat()
    row = response["data"][symbol]
    quote, bars = row["qt"][symbol], row["data"]
    if (response["code"] != 0 or bars["date"] != key or quote[2] != code[:6]
            or quote[0] != ("1" if code.endswith(".SH") else "51")
            or not re.fullmatch(key+r"\d{6}", quote[30])
            or abs(price(quote[4]) - price(previous)) > .006
            or not isinstance(bars["data"], list) or not 40 <= len(bars["data"]) <= 242):
        raise ValueError("identity, previous close or session mismatch")
    timestamp = datetime.strptime(quote[30],"%Y%m%d%H%M%S").replace(tzinfo=now.tzinfo)
    hm = (now.hour, now.minute)
    lunch = (11,30) <= hm < (13,0)
    if (timestamp > now+timedelta(seconds=2)
            or (lunch and not "112900" <= quote[30][8:] < "130000")
            or (not lunch and (now-timestamp).total_seconds() > 180)):
        raise ValueError("stale or future snapshot")
    # During the break the quote header can keep ticking even though trading
    # stopped. Only accept a completed morning curve ending at 11:30. Its
    # header must never advance the bar clock or validate afternoon prices.
    if lunch:
        timestamp = min(timestamp, now.replace(hour=11,minute=30,second=0,microsecond=0))
    last_label = (timestamp + timedelta(minutes=1)).strftime("%H%M")
    high, low = price(quote[33]), price(quote[34])
    if low > high:
        raise ValueError("bad range")
    last = ""
    points = {}
    for record in bars["data"]:
        stamp, value, *_ = record.split()
        if (not re.fullmatch(r"[0-2][0-9][0-5][0-9]", stamp) or stamp <= last or stamp > last_label
                or not ("0930" <= stamp <= "1130" or "1300" <= stamp <= "1500")):
            raise ValueError("bad clock sequence")
        val = price(value)
        if not low-.011 <= val <= high+.011:
            raise ValueError("outside range")
        last = stamp
        points[day+"T"+stamp[:2]+":"+stamp[2:]] = val
    last_key = next(reversed(points))
    if (abs(points[last_key]-price(quote[3])) > .006
            or (lunch and last != "1130") or (not lunch and last < quote[30][8:12])):
        raise ValueError("delayed curve or mismatched quote")
    cutoff = (min(now,timestamp) - timedelta(minutes=2)).isoformat()[:16]
    closed = {label: val for label,val in points.items() if label <= cutoff}
    overlap = raw.keys() & closed.keys()
    if (len(overlap) < 40
            or sum(abs(closed[t]/price(raw[t])-1) <= .0025 for t in overlap) < .90*len(overlap)):
        raise ValueError("insufficient agreement")
    return closed, timestamp.isoformat()


def eligible(db, now):
    if not (10 <= now.hour < 15 and is_trading_day(now.date()) is True):
        return False
    day = now.date().isoformat()
    if db.execute("""SELECT 1 FROM index_display_checks WHERE outcome='limited' AND checked>?
            UNION ALL SELECT 1 FROM index_minute_checks WHERE outcome='limited' AND checked>? LIMIT 1""",
            (now.timestamp()-21600, now.timestamp()-21600)).fetchone():
        return False
    # An empty response for a single index may be instrument-specific.
    # Any useful recent reply gives the primary collector the entire turn.
    rows = db.execute("""SELECT response_rows FROM minute_recovery_last_response
        WHERE day=? AND received_at BETWEEN ? AND ? ORDER BY received_at DESC LIMIT 3""",
        (day, (now-timedelta(minutes=45)).isoformat(), now.isoformat())).fetchall()
    return len(rows) == 3 and all(row[0] == 0 for row in rows)


def overlays(db, ident, day):
    # A real observation or verified primary minute always takes precedence,
    # including a row arriving between the HTTP call and the next projection.
    return db.execute("""SELECT x.minute,x.price FROM index_display_minutes x
        WHERE x.id=? AND x.minute BETWEEN ? AND ?
          AND NOT EXISTS(SELECT 1 FROM samples s WHERE s.id=x.id AND s.minute=x.minute)
          AND NOT EXISTS(SELECT 1 FROM minute_recovery r WHERE r.id=x.id AND r.minute=x.minute)
        ORDER BY x.minute""", (ident, day+"T09:30", day+"T15:00")).fetchall()


def fill(db, now, symbols, slots, clock, *, read, deadline, pause=time.sleep):
    if not slots.expected or not eligible(db, now):
        return 0
    prior = previous_trading_day(now.date())
    if not prior:
        return 0
    day = now.date().isoformat()
    with db:
        cutoff = (now.date()-timedelta(days=7)).isoformat()
        db.execute("DELETE FROM index_display_minutes WHERE minute<?", (cutoff,))
        db.execute("DELETE FROM index_display_checks WHERE day<?", (cutoff,))
    checks = dict(db.execute("SELECT id,checked FROM index_display_checks WHERE day=?", (day,)))
    order = sorted(symbols.items(), key=lambda pair: (checks.get(pair[1],0),pair[1]!="sh000001",pair[1]==pair[0],pair[1]))
    finished = {t for t in slots.expected if t <= (now-timedelta(minutes=2)).isoformat()[:16]}
    calls = total = 0
    for code, ident in order:
        if calls >= MAX_BATCH or time.monotonic() >= deadline:
            break
        if checks.get(ident,0) > now.timestamp()-300:
            continue
        try:
            symbol = exchange_symbol(code)
        except ValueError:
            continue
        raw = dict(db.execute("SELECT minute,price FROM samples WHERE id=? AND minute BETWEEN ? AND ?",
                              (ident, day+"T09:30", day+"T15:00")))
        if len(raw) < 40 or not finished.difference(raw):
            continue
        seen = set(raw)
        for table in ("minute_recovery", "index_display_minutes"):
            seen.update(row[0] for row in db.execute(
                f"SELECT minute FROM {table} WHERE id=? AND minute BETWEEN ? AND ?",
                (ident,day+"T09:30",day+"T15:00")))
        missing = finished - seen
        if not missing:
            continue
        previous = primary_close(db,ident,code,prior.isoformat())
        if not previous:
            continue
        if calls:
            pause(.65)
        if time.monotonic() >= deadline:
            break
        calls += 1
        outcome, values, observed = "unconfirmed", {}, None
        try:
            response = read(symbol)
            received = clock()
            if received.date() != now.date() or received < now:
                break
            values, observed = verify_snapshot(response,code,received,raw,previous)
            outcome = "checked"
        except (OSError,http.client.HTTPException,ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError) as exc:
            received = clock()
            if getattr(exc,"code",None) in (403,429):
                outcome = "limited"
        added = 0
        with db:
            for label in sorted(missing & values.keys()):
                added += db.execute("""INSERT OR IGNORE INTO index_display_minutes
                    SELECT ?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM samples WHERE id=? AND minute=?)
                    AND NOT EXISTS (SELECT 1 FROM minute_recovery WHERE id=? AND minute=?)""",
                    (ident,label,values[label],code,observed,received.isoformat(),ident,label,ident,label)).rowcount
            db.execute("INSERT OR REPLACE INTO index_display_checks VALUES(?,?,?,?,?)",
                       (day,ident,received.timestamp(),outcome,added))
        total += added
        if outcome == "limited":
            break
    return total
