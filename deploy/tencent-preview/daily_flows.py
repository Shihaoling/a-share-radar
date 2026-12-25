"""Daily order sizes (CNY) and Stock Connect southbound turnover (HKD).

The two books have independent publication times. A missing leg is never zero.
Store integer currency units. No user data, holdings or individual trades here.
"""
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
import json
import re
from urllib.request import Request, urlopen

from pipeline.calendar import previous_trading_day
from valuation_history import stock_class

HKEX = "https://www.hkex.com.hk/eng/csm/DailyStat/data_tab_daily_{}e.js"
SIZE = ("sm", "md", "lg", "elg")
SIDES = ("buy", "sell")


def currency(value, factor):
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        n = Decimal(str(value))
        if n.is_finite() and 0 <= n <= Decimal("1e15") / factor:
            return int((n * factor).to_integral_value())
    except (InvalidOperation, ValueError):
        pass
    return None


def legs(buy, sell):
    return {"buy": buy, "sell": sell, "net": buy - sell}


def combine(*rows):
    return legs(*(sum(row[key] for row in rows) for key in SIDES))


def domestic(rows, day):
    """One complete four-tier observation per security, all from one session."""
    seen, counts = set(), Counter()
    totals = {key: 0 for size in SIZE for key in (f"buy_{size}_amount", f"sell_{size}_amount")}
    for row in rows:
        code = row.get("ts_code")
        # Beijing's active-side figures do not partition two matched legs like SH/SZ.
        if not isinstance(code, str) or not code.endswith((".SH", ".SZ")) or stock_class(code) not in ("A股", "境内存托凭证"):
            continue
        if code in seen or row.get("trade_date") != day.replace("-", ""):
            return None
        seen.add(code)
        values = {key: currency(row.get(key), 10000) for key in totals}
        if None in values.values():
            continue
        # Eight fields rounded to 0.01 万元 permit at most 400 yuan residual.
        buys, sells = (sum(values[f"{side}_{size}_amount"] for size in SIZE) for side in SIDES)
        if abs(buys - sells) > 400:
            continue
        counts[code[-2:]] += 1
        for key, value in values.items():
            totals[key] += value
    matched = sum(counts.values())
    # An exchange or a large part of a paginated response can arrive late.
    if counts["SH"] < 2100 or counts["SZ"] < 2600 or matched < .98 * len(seen):
        return None
    amounts = {size: legs(*(totals[f"{side}_{size}_amount"] for side in SIDES)) for size in SIZE}
    if any(min(pair["buy"], pair["sell"]) <= 0 for pair in amounts.values()):
        return None
    total = combine(*amounts.values())
    if abs(total["net"]) > matched * 400:
        return None
    return {"date": day, "currency": "CNY", "matched": matched, "reported": len(seen),
            "exchanges": dict(counts), "main": combine(amounts["lg"], amounts["elg"]),
            "medium": amounts["md"], "small": amounts["sm"]}


def _millions(text):
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", str(text)):
        raise ValueError("invalid HKEX amount")
    value = currency(str(text).replace(",", ""), 1000000)
    if value is None:
        raise ValueError("invalid HKEX unit")
    return value


def parse_south(raw, day):
    # Parse only the fixed JSON assignment. Never evaluate downloaded JS.
    match = re.fullmatch(r"\s*tabData\s*=\s*(\[.*\])\s*;?\s*", raw.decode("utf-8-sig"), re.S)
    if not match:
        raise ValueError("invalid HKEX envelope")
    data = json.loads(match[1])
    channels = {}
    for key, market in (("sh", "SSE Southbound"), ("sz", "SZSE Southbound")):
        record, = [row for row in data if row["market"] == market]
        if record["date"] != day:
            raise ValueError("mismatched HKEX session")
        if record["tradingDay"] == 0:
            continue
        if record["tradingDay"] != 1:
            raise ValueError("unknown trading day status")
        table, = [part["table"] for part in record["content"]
                  if part.get("table", {}).get("classname") == "tradingTable"]
        names, = table["schema"]
        if len(names) != len(set(names)) or len(names) != len(table["tr"]):
            raise ValueError("invalid HKEX summary")
        def value(label):
            return _millions(table["tr"][names.index(label)]["td"][0][0])
        buy, sell = value("Buy Turnover"), value("Sell Turnover")
        if buy + sell <= 0 or abs(buy + sell - value("Total Turnover")) > 20000:
            raise ValueError("inconsistent HKEX turnover")
        channels[key] = legs(buy, sell)
    if not channels:
        return {"date": day, "closed": True}
    if len(channels) != 2:
        raise ValueError("missing southbound channel")
    return {"date": day, "currency": "HKD", **channels, **combine(*channels.values())}


def southbound(day):
    key = date.fromisoformat(day).strftime("%Y%m%d")
    # Both language editions carry the same named tables. A CDN copy can
    # occasionally be an empty or NUL-filled file despite an HTTP 200.
    try:
        return _hkex(HKEX.format(key), day)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return _hkex(HKEX.replace("/eng/", "/chi/").replace("e.js", "c.js").format(key), day)


def _hkex(url, day):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (MarketResearch)",
                               "Referer": "https://www.hkex.com.hk/Mutual-Market/Stock-Connect/Statistics/Historical-Daily"})
    with urlopen(req, timeout=8) as response:
        if response.geturl() != url:
            raise ValueError("unexpected HKEX destination")
        raw = response.read(200001)
    if len(raw) > 200000:
        raise ValueError("unexpected HKEX length")
    return parse_south(raw, day)


def sessions(end, count):
    current = date.fromisoformat(end)
    for _ in range(count):
        if not current:
            break
        yield current.isoformat()
        current = previous_trading_day(current)

def merge(end, existing, additions):
    """Newer sessions may still be missing either book. Never forward-fill."""
    end = max(end, existing.get("target_session", end))
    calendar = list(sessions(end, 60))
    by_day = {}
    for row in [*existing.get("history", []), *additions]:
        when = row["date"]
        if when not in calendar:
            continue
        target = by_day.setdefault(when, {"date": when})
        for key in ("a", "south"):
            block = row.get(key)
            if not block or block["date"] != when:
                continue
            prior = target.get(key)
            if prior:
                if key == "a" and prior["matched"] > block["matched"]:
                    continue
                if key == "south" and not prior.get("closed") and block.get("closed"):
                    continue
            target[key] = block
    if not by_day:
        return {}
    history = [by_day.get(day, {"date": day}) for day in reversed(calendar) if day >= min(by_day)]
    return {"schema_version": 1, "target_session": end, "history": history}


def advance(end, existing, stocks, fetch_a, fetch_south=southbound):
    """Normal collection reuses stock rows. Bound retries to one past gap per feed."""
    row = {"date": end}
    if stocks.get("day") == end and stocks.get("summary"):
        row["a"] = stocks["summary"]
    packet = merge(end, existing, [row])
    recent = list(reversed(packet["history"]))[:20]
    updates = []
    # HKEX sometimes publishes later than the mainland order-size data.
    targets = [end] + [r["date"] for r in recent if r["date"] < end and not r.get("south")][:1]
    for day in targets:
        try:
            updates.append({"date": day, "south": fetch_south(day)})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, HTTPException) as exc:
            print("southbound", day, type(exc).__name__, flush=True)
    missing = next((r["date"] for r in recent if r["date"] < end and not r.get("a")), None)
    if missing:
        result = fetch_a(missing)
        if result:
            updates.append({"date": missing, "a": result})
    return merge(end, packet, updates)
