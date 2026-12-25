"""Private, bounded summaries of the evening sweep. Never copy exception text."""
from datetime import date, datetime, timedelta
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import time

from pipeline.calendar import SHANGHAI, is_trading_day, next_trading_day, shanghai_now
from public_snapshot_db import snapshot_query


SLOTS = "evening-gap-slots.json"
HOURS = (19, 20, 21)
STAGES = ("minutes", "ledger", "sweep", "daily", "valuation")
REASONS = ("database_busy", "database_error", "deferred", "queue_busy", "not_ready", "unavailable")


class HourReplies:
    """Keep only this sweep window's public data replies, never client headers.

    The next run may need to finish a database write after an interruption.
    A receipt means the query returned, not that its rows passed validation.
    """
    def __init__(self, private, day, now, publish):
        self.folder = private / "evening-replies"
        self.window = day.replace("-", "") + "-" + now.strftime("%Y%m%d%H")
        self.publish = publish
        try:
            for path in self.folder.glob("*.json"):
                if (re.fullmatch(r"[0-9]{8}-[0-9]{10}-[0-9a-f]{32}\.json", path.name)
                        and not path.name.startswith(self.window + "-")):
                    path.unlink(missing_ok=True)
        except OSError:
            pass

    def path(self, api, params, fields):
        # The original request, environment, and authentication never reach disk.
        text = json.dumps([api, params, fields], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return self.folder / (self.window + "-" + sha256(text.encode()).hexdigest()[:32] + ".json")

    def read(self, path):
        try:
            if not 0 < path.stat().st_size < 16_000_000 or path.is_symlink():
                return None
            data = json.loads(path.read_bytes())
            rows, stamp = data["rows"], _stamp(data["at"])
            if (data["key"] == path.stem and stamp.strftime("%Y%m%d%H") == self.window[-10:]
                    and isinstance(rows, list) and all(isinstance(row, dict) for row in rows)):
                return stamp.isoformat(timespec="seconds"), rows
        except (OSError, KeyError, ValueError, TypeError, OverflowError, RecursionError):
            pass
        return None

    def store(self, path, at, rows):
        try:
            if at and len(rows) <= 12_000:
                self.publish(path, {"key": path.stem, "at": at, "rows": rows})
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            # A missing optional receipt must not prevent committing the rows.
            print("Evening reply cache unavailable:", type(exc).__name__, flush=True)


def next_window(now):
    """Earliest scheduled start. The timer adds up to six seconds of jitter."""
    now = shanghai_now(now)
    if is_trading_day(now.date()) is True:
        for hour in HOURS:
            candidate = now.replace(hour=hour, minute=0, second=23, microsecond=0)
            if candidate > now:
                return candidate.isoformat()
    day = next_trading_day(now.date(), include_today=False)
    return datetime.combine(day, datetime.min.time(), SHANGHAI).replace(hour=19, second=23).isoformat() if day else None


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if not stamp.tzinfo:
        raise ValueError("undated")
    return stamp.astimezone(SHANGHAI)


def _rows(folder):
    path = Path(folder) / SLOTS
    if not path.exists() or not 0 < path.stat().st_size < 64_000:
        return []
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list):
        return []
    return [r for r in rows[-48:] if isinstance(r, dict) and isinstance(r.get("at"), str)]


def save_slot(folder, day, entry, publish):
    """Caller holds the evening lock. A later manual retry never replaces a first run."""
    start = _stamp(entry["at"])
    if start.date().isoformat() != day or start.hour not in HOURS or entry.get("local"):
        return
    rows = _rows(folder)
    for i, row in enumerate(rows):
        if row["at"][:13] == entry["at"][:13]:
            if row["at"] != entry["at"] or row.get("status") != "running":
                return
            rows[i] = entry
            break
    else:
        rows.append(entry)
    publish(Path(folder) / SLOTS, rows[-48:])


def schedule(folder, *, now=None):
    """Include a real process exit as such, even when the old report is missing."""
    stamp = time.time() if now is None else now
    try:
        source = _rows(folder)
    except (OSError, RecursionError, ValueError):
        return []
    windows = {}
    for row in source:
        try:
            start = _stamp(row["at"])
            journal = row.get("origin") == "journal"
            status = row.get("status")
            if (start.timestamp() > stamp or start.hour not in HOURS or row.get("local")
                    or is_trading_day(start.date()) is False
                    or status not in (("exited", "failed") if journal else
                                      ("running", "partial", "ready", "failed", "interrupted"))):
                continue
            if status == "running" and stamp - start.timestamp() > 660:
                status = "interrupted"
            result = dict(at=start.isoformat(timespec="seconds"), status=status,
                          origin="journal" if journal else "sweep")
            if row.get("finished_at"):
                end = _stamp(row["finished_at"])
                if not start <= end <= start + timedelta(hours=1) or end.timestamp() > stamp + 1:
                    continue
                result.update(finished_at=end.isoformat(timespec="seconds"),
                              seconds=round((end-start).total_seconds()))
            if journal and "finished_at" not in result:
                continue
            result["issues"] = {k: v for k, v in row.get("issues", {}).items()
                                if k in STAGES and v in REASONS}
            if not journal and type(row.get("missing")) is int and 0 <= row["missing"] <= 100_000:
                result["missing"] = row["missing"]
            windows.setdefault(start.date().isoformat(), {}).setdefault(str(start.hour), result)
        except (AttributeError, ValueError, TypeError, OverflowError):
            continue
    return [dict(day=day, slots=windows[day]) for day in sorted(windows, reverse=True)[:5]]


@lru_cache(maxsize=4)
def _public_names(folder, day, codes):
    # One indexed batch per changed set of public symbols. No visits or watchlists.
    rows = snapshot_query(Path(folder) / "research.sqlite3",
        """SELECT a.code,a.name FROM json_each(?) c CROSS JOIN assets a
           WHERE a.kind=? AND a.code=c.value""", (json.dumps(codes), "sector"), many=True)
    return {code: name for code, name in rows if isinstance(name, str) and
            re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9· ％%+&./()（）、Ⅰ-Ⅹ-]{1,40}", name)}


def outstanding_days(folder, day, codes):
    """Use only pending, syntactically valid dates for the listed board codes."""
    pending = snapshot_query(Path(folder).parent / "recovery/gaps.sqlite3",
        """SELECT gap_key FROM recovery_gaps WHERE resolved_at IS NULL AND kind='quote'
           AND gap_key >= 'daily|' AND gap_key < 'daily}' AND length(gap_key)=26
           AND substr(gap_key,18) IN (SELECT value FROM json_each(?))""",
        (json.dumps(codes),), many=True)
    grouped = {}
    for (key,) in pending:
        try:
            _, value, code = key.split("|")
            stamp = date.fromisoformat(value)
            if stamp.isoformat() == value and stamp <= day and is_trading_day(stamp) is True:
                grouped.setdefault(code, set()).add(value)
        except (TypeError, ValueError, AttributeError):
            continue
    return {code: len(dates) for code, dates in grouped.items() if day.isoformat() in dates}


def board_gaps(folder, report, missing, resolved):
    """Read only explicitly missing public THS series, never the raw ledger."""
    source = report.get("gap_details")
    if not isinstance(source, dict):
        return []
    day = date.fromisoformat(report["trade_date"])
    rows = []
    for code in sorted(missing - resolved):
        item = source.get(code)
        if not re.fullmatch(r"[0-9]{6}\.TI", code) or not isinstance(item, dict):
            continue
        try:
            last = date.fromisoformat(item["last_daily"]) if item.get("last_daily") else None
            if last and last >= day:
                continue
            history = "no_history" if not last else "older" if (day-last).days > 30 else "recent"
            if item.get("history") != history:
                continue
            result = dict(code=code, history=history, last_daily=last.isoformat() if last else None)
            points = item.get("estimate_points")
            if type(points) is int and 0 <= points <= 242:
                result["points"] = points
            if item.get("last_exact"):
                at = _stamp(item["last_exact"])
                if day <= at.date() and at.timestamp() <= time.time():
                    result["last_exact"] = at.isoformat(timespec="seconds")
            rows.append(result)
        except (ValueError, OverflowError, TypeError):
            continue
    rows.sort(key=lambda r: (r["history"] != "recent", bool(r.get("points")),
                             r["history"] == "no_history", r["code"]))
    if rows:
        codes = tuple(r["code"] for r in rows[:500])
        try:
            names = _public_names(folder, day, codes)
            for row in rows[:500]:
                if row["code"] in names:
                    row["name"] = names[row["code"]]
        except (OSError, sqlite3.Error):
            pass
        try:
            pending = outstanding_days(folder, day, codes)
            for row in rows[:500]:
                if row["code"] in pending:
                    row["open_days"] = pending[row["code"]]
        except (OSError, sqlite3.Error):
            pass
    return rows[:500]
