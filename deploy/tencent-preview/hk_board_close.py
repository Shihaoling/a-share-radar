"""Official daily rows for stock-board consumers, separate from the tick archive."""
from datetime import date, datetime
from math import isfinite
import re


def positive(value):
    return type(value) in (float, int) and value > 0 and isfinite(value)


def close_fields(quote, bar):
    """Merge daily facts; a different price or volume invalidates dependent fields."""
    result = dict(quote)
    if result.get("price") != bar["close"]:
        for key in ("market_cap", "hk_market_cap", "pe", "pb", "annual_yield"):
            result.pop(key, None)
    if result.get("volume") != bar.get("volume"):
        result.pop("turnover_rate", None)
        result.pop("amount", None)
    for key in ("high", "low"):
        if key not in bar and ((key == "high" and (quote.get(key) or 0) < bar["close"]) or
                               (key == "low" and (quote.get(key) or 0) > bar["close"])):
            result.pop(key, None)
    result.update(bar, price=bar["close"], previous_close=bar.get("previous_close"))
    prior = bar.get("previous_close")
    result["change_pct"] = (bar["close"]/prior - 1)*100 if positive(prior) else None
    result.pop("quote_timestamp", None)
    return result


def published_close(packet, now=None):
    """Only the matching day's signed-off sheet may override the visible board."""
    sheet = packet.get("hkex_close")
    if not isinstance(sheet, dict) or sheet.get("source") != "hkex":
        return {}
    day = packet.get("day")
    if not day or sheet.get("day") != day or not isinstance(sheet.get("items"), dict):
        return {}
    try:
        end = datetime.fromisoformat(sheet.get("session_end"))
        if end.tzinfo is None or end.date() != date.fromisoformat(day) or (now is not None and now < end):
            return {}
    except (TypeError, ValueError):
        return {}
    return sheet


def close_row(code, values, fields, day):
    return (isinstance(code, str) and re.fullmatch(r"[0-9]{5}\.HK", code) is not None
            and isinstance(values, (list, tuple)) and len(values) == len(fields) and len(values) >= 3
            and values[2] == day and positive(values[0]))
