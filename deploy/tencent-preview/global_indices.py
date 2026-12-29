"""Publish completed Hong Kong and U.S. index sessions from the primary feed."""

from datetime import date, datetime, time, timedelta
import math
from zoneinfo import ZoneInfo

from pipeline.stock_api import _Failure

INDICES = {
    "HSI": ("恒生指数", "HK"),
    "HKTECH": ("恒生科技指数", "HK"),
    "HKAH": ("恒生 AH 股 H 指数", "HK"),
    "DJI": ("道琼斯工业指数", "US"),
    "SPX": ("标普500指数", "US"),
    "IXIC": ("纳斯达克综合指数", "US"),
}
SESSIONS = {"HK": ZoneInfo("Asia/Hong_Kong"), "US": ZoneInfo("America/New_York")}
HISTORY_DAYS = 395
MAX_BARS = 270


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


# Historical weekdays closed to cash trading. Cross-checked us_tradecal
# and hk_tradecal (2015-01-01 through 2025-12-31) against all six daily
# series. HKEX cancelled both 2023-09-01 and 2023-09-08 after publication
# of its calendar. See notices 2309012news and 2309083news.
# US closures include 2018-12-05 and 2025-01-09 (national mourning).
# HKEX CT/075/25 + CT/077/26 and NYSE published annual trading calendars.
# On an uncovered weekday the quote date still has to be confirmed by the source.
HOLIDAYS = {
    "HK": frozenset("""
        2015-01-01 2015-02-19 2015-02-20 2015-04-03 2015-04-06 2015-04-07 2015-05-01 2015-05-25 2015-07-01 2015-09-03 2015-09-28 2015-10-01 2015-10-21 2015-12-25
        2016-01-01 2016-02-08 2016-02-09 2016-02-10 2016-03-25 2016-03-28 2016-04-04 2016-05-02 2016-06-09 2016-07-01 2016-08-02 2016-09-16 2016-10-10 2016-10-21 2016-12-26 2016-12-27
        2017-01-02 2017-01-30 2017-01-31 2017-04-04 2017-04-14 2017-04-17 2017-05-01 2017-05-03 2017-05-30 2017-08-23 2017-10-02 2017-10-05 2017-12-25 2017-12-26
        2018-01-01 2018-02-16 2018-02-19 2018-03-30 2018-04-02 2018-04-05 2018-05-01 2018-05-22 2018-06-18 2018-07-02 2018-09-25 2018-10-01 2018-10-17 2018-12-25 2018-12-26
        2019-01-01 2019-02-05 2019-02-06 2019-02-07 2019-04-05 2019-04-19 2019-04-22 2019-05-01 2019-05-13 2019-06-07 2019-07-01 2019-10-01 2019-10-07 2019-12-25 2019-12-26
        2020-01-01 2020-01-27 2020-01-28 2020-04-10 2020-04-13 2020-04-30 2020-05-01 2020-06-25 2020-07-01 2020-10-01 2020-10-02 2020-10-13 2020-10-26 2020-12-25
        2021-01-01 2021-02-12 2021-02-15 2021-04-02 2021-04-05 2021-04-06 2021-05-19 2021-06-14 2021-07-01 2021-09-22 2021-10-01 2021-10-13 2021-10-14 2021-12-27
        2022-02-01 2022-02-02 2022-02-03 2022-04-05 2022-04-15 2022-04-18 2022-05-02 2022-05-09 2022-06-03 2022-07-01 2022-09-12 2022-10-04 2022-12-26 2022-12-27
        2023-01-02 2023-01-23 2023-01-24 2023-01-25 2023-04-05 2023-04-07 2023-04-10 2023-05-01 2023-05-26 2023-06-22 2023-07-17 2023-09-01 2023-09-08 2023-10-02 2023-10-23 2023-12-25 2023-12-26
        2024-01-01 2024-02-12 2024-02-13 2024-03-29 2024-04-01 2024-04-04 2024-05-01 2024-05-15 2024-06-10 2024-07-01 2024-09-06 2024-09-18 2024-10-01 2024-10-11 2024-12-25 2024-12-26
        2025-01-01 2025-01-29 2025-01-30 2025-01-31 2025-04-04 2025-04-18 2025-04-21 2025-05-01 2025-05-05 2025-07-01 2025-10-01 2025-10-07 2025-10-29 2025-12-25 2025-12-26
        """.split()) | frozenset(("2026-01-01", "2026-02-17", "2026-02-18", "2026-02-19", "2026-04-03",
                     "2026-04-06", "2026-04-07", "2026-05-01", "2026-05-25", "2026-06-19",
                     "2026-07-01", "2026-10-01", "2026-10-19", "2026-12-25",
                     "2027-01-01", "2027-02-08", "2027-02-09", "2027-03-26", "2027-03-29",
                     "2027-04-05", "2027-05-13", "2027-06-09", "2027-07-01", "2027-09-16",
                     "2027-10-01", "2027-10-08", "2027-12-27")),
    "US": frozenset("""
        2015-01-01 2015-01-19 2015-02-16 2015-04-03 2015-05-25 2015-07-03 2015-09-07 2015-11-26 2015-12-25
        2016-01-01 2016-01-18 2016-02-15 2016-03-25 2016-05-30 2016-07-04 2016-09-05 2016-11-24 2016-12-26
        2017-01-02 2017-01-16 2017-02-20 2017-04-14 2017-05-29 2017-07-04 2017-09-04 2017-11-23 2017-12-25
        2018-01-01 2018-01-15 2018-02-19 2018-03-30 2018-05-28 2018-07-04 2018-09-03 2018-11-22 2018-12-05 2018-12-25
        2019-01-01 2019-01-21 2019-02-18 2019-04-19 2019-05-27 2019-07-04 2019-09-02 2019-11-28 2019-12-25
        2020-01-01 2020-01-20 2020-02-17 2020-04-10 2020-05-25 2020-07-03 2020-09-07 2020-11-26 2020-12-25
        2021-01-01 2021-01-18 2021-02-15 2021-04-02 2021-05-31 2021-07-05 2021-09-06 2021-11-25 2021-12-24
        2022-01-17 2022-02-21 2022-04-15 2022-05-30 2022-06-20 2022-07-04 2022-09-05 2022-11-24 2022-12-26
        2023-01-02 2023-01-16 2023-02-20 2023-04-07 2023-05-29 2023-06-19 2023-07-04 2023-09-04 2023-11-23 2023-12-25
        2024-01-01 2024-01-15 2024-02-19 2024-03-29 2024-05-27 2024-06-19 2024-07-04 2024-09-02 2024-11-28 2024-12-25
        2025-01-01 2025-01-09 2025-01-20 2025-02-17 2025-04-18 2025-05-26 2025-06-19 2025-07-04 2025-09-01 2025-11-27 2025-12-25
        """.split()) | frozenset(("2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
                     "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
                     "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
                     "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24")),
}
SHORT_DAYS = {
    "HK": frozenset(("2026-02-16", "2026-12-24", "2026-12-31", "2027-02-05",
                     "2027-12-24", "2027-12-31")),
    "US": frozenset(("2026-11-27", "2026-12-24", "2027-11-26")),
}


CALENDAR_YEARS={market:frozenset(int(d[:4]) for d in dates) for market,dates in HOLIDAYS.items()}


def session(market, day):
    if day.year not in CALENDAR_YEARS[market] or day.weekday() >= 5 or day.isoformat() in HOLIDAYS[market]:
        return ()
    short = day.isoformat() in SHORT_DAYS[market]
    if market == "US":
        return ((time(9, 30), time(13 if short else 16)),)
    if short:
        return ((time(9, 30), time(12, 10)),)
    return ((time(9, 30), time(12)), (time(13), time(16, 10)))


def last_completed(market, now):
    """Last scheduled local session whose final auction has ended."""
    local = now.astimezone(SESSIONS[market])
    years=CALENDAR_YEARS[market]
    day = min(local.date(),date(max(years),12,31))
    while day.year in years:
        windows = session(market, day)
        if windows:
            end = datetime.combine(day, windows[-1][1], tzinfo=SESSIONS[market])
            if end <= local:
                return end
        day -= timedelta(days=1)
    raise ValueError("no verified prior market session")


def needs_refresh(code, now, saved):
    # Allow corrections immediately after a close. Later probes only fill gaps.
    market = INDICES[code][1]
    end = last_completed(market, now)
    if now.timestamp()-end.timestamp() < 3*3600:
        return True
    if market=="HK" and any(row.get("date")==end.date().isoformat() and
                               "hsi_report" in (row.get("provider"),row.get("change_source"))
                               for row in saved.get("history", [])):
        return True
    return not has_close(saved,end)


def valid_close(bar):
    return (isinstance(bar, dict) and bar.get("complete") is True
            and finite(bar.get("close")) and bar["close"] > 0 and finite(bar.get("change_pct")))


def has_close(saved, end):
    day = end.date().isoformat()
    return any(valid_close(r) and r.get("date") == day for r in saved.get("history", []))


def with_previous_close(entry, market, history):
    """Daily and intraday publishers can finish in either order."""
    if not isinstance(entry, dict) or (finite(entry.get("previous_close")) and entry["previous_close"] > 0):
        return entry
    try:
        day = date.fromisoformat(str(entry.get("date")))
    except ValueError:
        return entry
    if day == date.min or not session(market, day):
        return entry
    previous = day - timedelta(days=1)
    while not session(market, previous):
        if previous.year not in CALENDAR_YEARS[market]:
            return entry
        previous -= timedelta(days=1)
    stamp = previous.isoformat()
    for bar in reversed(history):
        close = bar.get("close")
        if bar.get("date") == stamp and bar.get("complete") is True and finite(close) and close > 0:
            return {**entry, "previous_close": close}
    return entry


def reference_at_close(daily, code, now):
    """An exact final tick may illustrate a delayed feed, never become an official daily bar."""
    market = INDICES[code][1]
    end = last_completed(market, now)
    day = end.date().isoformat()
    entry = daily.get("global_intraday", {}).get(code) or {}
    if (entry.get("date") != day or entry.get("provider") not in {"sina","tencent"}
            or not isinstance(entry.get("points"),list) or not entry["points"]):
        return None
    try:
        stamp, price = entry["points"][-1]
        observed = datetime.fromisoformat(stamp)
    except (TypeError,ValueError,OverflowError):
        return None
    if not (observed.tzinfo and observed == end and finite(price) and price > 0):
        return None
    # Prefer the previous session's official close, allowing for vendor rounding.
    prior = last_completed(market, end-timedelta(minutes=1)).date().isoformat()
    history = (daily.get("global_indices", {}).get(code) or {}).get("history", [])
    close = next((r.get("close") for r in reversed(history)
                  if r.get("date")==prior and r.get("complete") is True and finite(r.get("close"))
                  and r["close"]>0), None)
    previous = entry.get("previous_close")
    if finite(previous) and previous > 0:
        if close and abs(close-previous) > max(.01,.0001*close):
            return None
        close = close or previous
    if not close:
        return None
    return {"date":day, "change_pct":round(100*(price/close-1),4), "quote_at":end.isoformat(),
            "basis":"盘末分时参考"}


def completed_bars(rows, code, now):
    _, market = INDICES[code]
    closed = last_completed(market, now)
    end = closed.date()
    start = end - timedelta(days=HISTORY_DAYS)
    by_day, conflicts = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw, close = row.get("trade_date"), row.get("close")
        if row.get("ts_code") != code or not finite(close) or close <= 0:
            continue
        try:
            day = date.fromisoformat(str(raw))
        except ValueError:
            continue
        if not start <= day <= end or not session(market,day):
            continue
        # Compare only like fields from this one feed, before deriving or
        # rounding any percentages. A later, clean batch can correct a date.
        iso = day.isoformat()
        values = by_day.setdefault(iso, {})
        for key in ("close", "pct_chg", "pre_close"):
            value = row.get(key)
            if not finite(value) or (key == "pre_close" and value <= 0):
                continue
            if values.setdefault(key, value) != value:
                conflicts.add(iso)
    bars = {}
    for iso, values in by_day.items():
        if iso in conflicts:
            continue
        close = values["close"]
        change = values.get("pct_chg")
        previous = values.get("pre_close")
        if not finite(change):
            change = (close / previous - 1) * 100 if finite(previous) and previous > 0 else None
        bars[iso] = {"date": iso, "close": close, "change_pct": change, "complete": True}
    # Date-only bars would default to 15:00 in Shanghai in the overview.
    # Keep the local trading date even if New York closes tomorrow in China.
    if latest := bars.get(end.isoformat()):
        latest.update(quote_date=end.isoformat(), as_of=closed.isoformat())
    return bars


def collect(now, request, existing, *, on_error=print, scheduled=False):
    updates = {}
    for code, (_, market) in INDICES.items():
        if scheduled and not needs_refresh(code,now,existing.get(code,{})):
            continue
        end = last_completed(market,now).date()
        cached = existing.get(code, {}).get("history", [])
        if cached and len(cached) >= 200:
            start = date.fromisoformat(cached[-1]["date"]) - timedelta(days=7)
        else:
            start = end - timedelta(days=HISTORY_DAYS)
        try:
            rows = request("index_global", {"ts_code": code, "start_date": start.strftime("%Y%m%d"),
                                            "end_date": end.strftime("%Y%m%d")})
        except _Failure as error:
            on_error(f"index_global {code}: {error.code}")
            continue
        if bars := completed_bars(rows, code, now):
            updates[code] = bars
    return updates


def merge(existing, updates):
    result = dict(existing)
    for code, bars in updates.items():
        name, market = INDICES[code]
        saved = existing.get(code, {})
        history = {row["date"]: row for row in saved.get("history", [])}
        for day, bar in bars.items():
            old = history.get(day, {})
            if (saved.get("provider") == "stock_api" and old.get("complete") is True
                    and old.get("close") == bar.get("close") and finite(old.get("change_pct"))
                    and not finite(bar.get("change_pct"))):
                continue
            history[day] = bar
        result[code] = {"id": code, "name": name, "market": market, "provider": "stock_api",
                        "history": [history[day] for day in sorted(history)[-MAX_BARS:]]}
    return result
