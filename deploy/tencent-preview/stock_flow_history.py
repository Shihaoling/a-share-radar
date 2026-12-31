"""Audited individual stock order flows for the market overview's 60 sessions.

Only use a terminally paginated SXData cross-section already reconciled to
the same session's published SH/SZ totals. No on-demand upstream reads.
"""
from datetime import date, timedelta
import hashlib
import json
import re
from time import monotonic

import daily_flows
import flow_history
from market_fundamentals_history import idle_lock
from pipeline.calendar import shanghai_now, is_trading_day
from pipeline.stock_api import _Failure
from relay_quotes import publish
from research_valuation import read_packet

CODE = re.compile(r"[0-9]{6}\.(?:SH|SZ|BJ)")
COLUMNS = ["large_buy", "large_sell", "active_net"]
LIMIT = 60


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def amount(n):
    return type(n) is int and abs(n) <= 2**53-1


def extract(packet, expected):
    """Rows of [large buy, large sell, active net], [] for reported no turnover.

    Matched trading legs need not partition in Beijing. Never infer its
    active-side amount from two large-order figures. A missing field stays null.
    """
    day = expected["date"]
    if (packet.get("day") != day or packet.get("summary") != expected
            or expected.get("currency") != "CNY" or not expected.get("matched")):
        raise ValueError("day or summary mismatch")
    items = {}
    counts = {"SH": 0, "SZ": 0}
    buy = sell = 0
    for code, series in packet["items"].items():
        if not CODE.fullmatch(code):
            continue
        if any(s.get("as_of") != day or s.get("currency") != "CNY"
               or s.get("source_api") != "moneyflow" for s in series):
            raise ValueError("mixed stock row")
        fields = {s["key"]: s for s in series}
        if len(fields) != len(series):
            raise ValueError("duplicate metric")
        trade = fields.get("trade", {})
        large = fields.get("large_trade", {})
        a, b = trade.get("inflow"), trade.get("outflow")
        x, y = large.get("inflow"), large.get("outflow")
        if not all(amount(n) and n >= 0 for n in (a,b,x,y)) or x>a or y>b:
            continue
        if code[-2:] in counts:
            if abs(a-b) > 400:
                continue
            counts[code[-2:]] += 1
            buy += x
            sell += y
        active = fields.get("active_net", {}).get("net")
        if not amount(active):
            active = None
        items[code] = [x, y, active] if a or b else []
    if (counts != expected["exchanges"] or sum(counts.values()) != expected["matched"]
            or (buy, sell, buy-sell) != tuple(expected["main"][k] for k in ("buy","sell","net"))):
        raise ValueError("unreconciled large orders")
    return {"date": day, "basis": digest(expected), "items": items}


def schedule(overview, now):
    target = overview.get("target_session")
    if not target or target > now.date().isoformat() or is_trading_day(target) is not True:
        return [], {}
    dates = list(reversed(list(daily_flows.sessions(target, LIMIT))))
    rows = {}
    for entry in overview.get("history", []):
        day = entry.get("date")
        a = entry.get("a")
        if not a or day not in dates or a.get("date") != day:
            continue
        if day in rows:
            raise ValueError("duplicate reference")
        rows[day] = a
    return dates, rows


def keep(folder, packet, reference):
    record = extract(packet, reference)
    path = folder / (reference["date"] + ".json")
    publish(path, record)
    info = path.stat()
    return {"basis": record["basis"], "total": len(record["items"]),
            "bytes": info.st_size, "mtime": info.st_mtime_ns, "sha256": digest(record)}


def fetch_day(day, cache, fields, now, deadline):
    """Use the existing idle gate, pagination, cooldown and resumable first page."""
    from capital_flows import source_packet

    def spare(query, expires, columns):
        return flow_history.fetch(query, min(deadline, expires), columns)

    confirmed = flow_history.domestic(day, cache, now, fields, reader=spare)
    if not confirmed or confirmed.get("date") != day:
        raise ValueError("unconfirmed")
    page = cache / "partial" / (day+".json")
    receipt = read_packet(page)
    if receipt.get("day") != day or not receipt.get("rows"):
        raise ValueError("missing terminal rows")
    packet = source_packet("moneyflow", receipt["rows"], day)
    if packet.get("summary") != confirmed:
        raise ValueError("cross-section changed")
    return packet


def collect(quotes, cache, fields, *, clock=shanghai_now, request=fetch_day, permit=True):
    """A maximum of two dates in one 56-second spare turn. Current data always wins."""
    now = clock()
    if not flow_history.allowed(now):
        return
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = cache / "stock-history"
    folder.mkdir(mode=0o700, exist_ok=True)
    with idle_lock(folder/"writer.lock"):
        dates, refs = schedule(read_packet(quotes/"capital-flows/overview.json"), now)
        if not refs:
            return
        path = folder/"progress.json"
        state = read_packet(path)
        saved = {}
        for day, record in state.get("verified", {}).items():
            if day not in refs or record.get("basis") != digest(refs[day]):
                continue
            try:
                info = (folder/(day+".json")).stat()
                if info.st_size == record["bytes"] and info.st_mtime_ns == record.get("mtime"):
                    saved[day] = record
            except FileNotFoundError:
                pass
        retry = {d:t for d,t in state.get("retry",{}).items()
                 if d in refs and d not in saved and t > now.timestamp()}
        missing = [d for d in reversed(dates) if d in refs and d not in saved and d not in retry]
        outcomes = {}
        # The current verified whole-market snapshot is free, even when the
        # primary history worker needs the entire remaining network window.
        if missing and dates[-1] in missing:
            latest = read_packet(cache / "moneyflow.json")
            if latest.get("summary") == refs[dates[-1]]:
                try:
                    saved[dates[-1]] = keep(folder, latest, refs[dates[-1]])
                    missing.remove(dates[-1])
                    outcomes[dates[-1]] = "cache"
                except (ValueError, TypeError, KeyError, AttributeError):
                    pass
        # Let closing prices, minute gaps and aggregate books go first.
        spare = now.hour >= 19 or now.hour < 8 or is_trading_day(now.date()) is False
        deadline = monotonic()+56
        if permit and spare:
            for day in missing[:2]:
                if monotonic() > deadline-21 or not flow_history.allowed(clock()):
                    break
                partial = cache/"partial"/(day+".json")
                try:
                    # Only the two other background archive readers yield.
                    # Realtime jobs and the global admission gate are unchanged.
                    hint = cache/"history-slot.json"
                    publish(hint,{"at":now.timestamp(),"day":day})
                    try:
                        packet = request(day, cache, fields, clock(), deadline)
                    finally:
                        hint.unlink(missing_ok=True)
                    saved[day] = keep(folder, packet, refs[day])
                    partial.unlink(missing_ok=True)
                    outcomes[day] = "verified"
                except _Failure as exc:
                    outcomes[day] = exc.code
                    if exc.retry_seconds or not exc.deferred:
                        retry[day] = now.timestamp() + max(1800, exc.retry_seconds or 0)
                    break
                except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                    # Never re-check a permanently bad first page forever.
                    partial.unlink(missing_ok=True)
                    outcomes[day] = "unconfirmed"
                    retry[day] = now.timestamp()+6*3600
                    break
                except OSError:
                    outcomes[day] = "unavailable"
                    break
        doc = {"verified":saved, "target_session":dates[-1], "retry":retry, "goal":LIMIT}
        if (outcomes or any(state.get(k) != v for k,v in doc.items())):
            doc.update(updated_at=clock().isoformat(timespec="seconds"), jobs=outcomes)
            publish(path, doc)
            print("stock flow history", dates[-1],len(saved),outcomes,flush=True)
        return len(saved)


def shard(code):
    if not isinstance(code,str) or not CODE.fullmatch(code):
        raise ValueError("invalid ticker")
    return "stock-history-" + code[3:6] + ".json"


def project(quotes, cache, *, clock=shanghai_now, force=False):
    """Publish coalesced three-digit shards, without reopening upstream data."""
    folder = cache/"stock-history"
    if not folder.exists():
        return
    now = clock()
    with idle_lock(folder/"writer.lock"):
        dates, refs = schedule(read_packet(quotes/"capital-flows/overview.json"), now)
        progress = read_packet(folder/"progress.json")
        if not refs or progress.get("target_session") != dates[-1]:
            return
        records = progress.get("verified", {})
        if not records or any(d not in refs or r["basis"] != digest(refs[d]) for d,r in records.items()):
            return
        old = read_packet(folder/"public.json")
        fingerprint = digest([dates, COLUMNS, records])
        if not force and old.get("id") == fingerprint:
            return
        # Coalesce the initial catch-up. A new latest day is always immediate.
        if (not force and old.get("target") == dates[-1] and len(records)<LIMIT and
                (dates[-1] in records) == old.get("latest") and
                0 < len(records) - old.get("count",0) < 5 and
                0 <= now.timestamp() - old.get("at",0) < 900):
            return
        by_code = {}
        for i, day in enumerate(dates):
            if day not in records:
                continue
            row = read_packet(folder/(day+".json"))
            if (row.get("date") != day or row.get("basis") != records[day]["basis"]
                    or digest(row) != records[day]["sha256"]):
                # A damaged file must go through the same checks on a future turn.
                records.pop(day)
                publish(folder/"progress.json", progress)
                raise ValueError("archive integrity")
            for code, values in row["items"].items():
                if code not in by_code:
                    by_code[code] = [None]*len(dates)
                by_code[code][i] = values
        packets = {}
        for code, values in by_code.items():
            packets.setdefault(shard(code),{})[code] = values
        # Missing days retain their positions. None means absent. [] is an
        # explicit no-turnover observation; neither represents a measured zero.
        header = {"schema_version":1,"currency":"CNY","columns":COLUMNS,
                  "source":"moneyflow","target_session":dates[-1],"sessions":dates,
                  "verified":[d in records for d in dates]}
        out = quotes/"capital-flows"
        for bucket in range(1000):
            name = f"stock-history-{bucket:03}.json"
            path = out/name
            if name in packets or path.exists():
                publish(path, dict(header,items=packets.get(name,{})))
                path.chmod(0o644)
        publish(folder/"public.json", {"id":fingerprint, "at":now.timestamp(),
               "target":dates[-1],"latest":dates[-1] in records,
               "published_sessions":[d for d in dates if d in records],
               "count":len(records),"codes":len(by_code),"shards":len(packets)})
        # Only prune this module's own sealed cache after a full replacement.
        if len(records) == LIMIT:
            cutoff = (date.fromisoformat(dates[0])-timedelta(days=14)).isoformat()
            for old_path in folder.glob("????-??-??.json"):
                if (re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",old_path.stem)
                        and old_path.stem < cutoff):
                    old_path.unlink(missing_ok=True)
        return len(records)


def maintain(quotes, cache, fields, *, permit):
    count = collect(quotes, cache, fields, permit=permit)
    if count:
        return project(quotes, cache)
