"""Conservative Shanghai exchange calendar; unknown years are never guessed.

Sources:
2015–2022: SSE/SZSE trade_cal, 2,922 calendar days including all prior sessions
matched across exchanges on 2026-12-21. Ranges below can omit closed weekends.
https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20221227_5714459.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20231226_5733939.shtml
https://www.sse.com.cn/disclosure/announcement/general/c/c_20241223_10767108.shtml
https://www.sse.com.cn/disclosure/dealinstruc/closed/ (2026).
2027: SSE + SZSE trade_cal, all dates and previous sessions matched on 2026-12-19.
https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml
Cross-checked against State Council notice 国办发明电〔2026〕10号. See tests/test_calendar.py.
Naive datetimes are interpreted as Asia/Shanghai, never in the host timezone.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
KNOWN_YEARS = frozenset(range(2015, 2028))
_HOLIDAY_RANGES = (
    ("2015-01-01", "2015-01-02"), ("2015-02-18", "2015-02-24"),
    ("2015-04-06", "2015-04-06"), ("2015-05-01", "2015-05-01"),
    ("2015-06-22", "2015-06-22"), ("2015-09-03", "2015-09-04"),
    ("2015-10-01", "2015-10-07"), ("2016-01-01", "2016-01-01"),
    ("2016-02-08", "2016-02-12"), ("2016-04-04", "2016-04-04"),
    ("2016-05-02", "2016-05-02"), ("2016-06-09", "2016-06-10"),
    ("2016-09-15", "2016-09-16"), ("2016-10-03", "2016-10-07"),
    ("2017-01-02", "2017-01-02"), ("2017-01-27", "2017-02-02"),
    ("2017-04-03", "2017-04-04"), ("2017-05-01", "2017-05-01"),
    ("2017-05-29", "2017-05-30"), ("2017-10-02", "2017-10-06"),
    ("2018-01-01", "2018-01-01"), ("2018-02-15", "2018-02-21"),
    ("2018-04-05", "2018-04-06"), ("2018-04-30", "2018-05-01"),
    ("2018-06-18", "2018-06-18"), ("2018-09-24", "2018-09-24"),
    ("2018-10-01", "2018-10-05"), ("2018-12-31", "2019-01-01"),
    ("2019-02-04", "2019-02-08"), ("2019-04-05", "2019-04-05"),
    ("2019-05-01", "2019-05-03"), ("2019-06-07", "2019-06-07"),
    ("2019-09-13", "2019-09-13"), ("2019-10-01", "2019-10-07"),
    ("2020-01-01", "2020-01-01"), ("2020-01-24", "2020-01-31"),
    ("2020-04-06", "2020-04-06"), ("2020-05-01", "2020-05-05"),
    ("2020-06-25", "2020-06-26"), ("2020-10-01", "2020-10-08"),
    ("2021-01-01", "2021-01-01"), ("2021-02-11", "2021-02-17"),
    ("2021-04-05", "2021-04-05"), ("2021-05-03", "2021-05-05"),
    ("2021-06-14", "2021-06-14"), ("2021-09-20", "2021-09-21"),
    ("2021-10-01", "2021-10-07"), ("2022-01-03", "2022-01-03"),
    ("2022-01-31", "2022-02-04"), ("2022-04-04", "2022-04-05"),
    ("2022-05-02", "2022-05-04"), ("2022-06-03", "2022-06-03"),
    ("2022-09-12", "2022-09-12"), ("2022-10-03", "2022-10-07"),
    ("2023-01-01", "2023-01-02"), ("2023-01-21", "2023-01-27"),
    ("2023-04-05", "2023-04-05"), ("2023-04-29", "2023-05-03"),
    ("2023-06-22", "2023-06-24"), ("2023-09-29", "2023-10-06"),
    ("2024-01-01", "2024-01-01"), ("2024-02-09", "2024-02-17"),
    ("2024-04-04", "2024-04-06"), ("2024-05-01", "2024-05-05"),
    ("2024-06-10", "2024-06-10"), ("2024-09-15", "2024-09-17"),
    ("2024-10-01", "2024-10-07"),
    ("2025-01-01", "2025-01-01"), ("2025-01-28", "2025-02-04"),
    ("2025-04-04", "2025-04-06"), ("2025-05-01", "2025-05-05"),
    ("2025-05-31", "2025-06-02"), ("2025-10-01", "2025-10-08"),
    ("2026-01-01", "2026-01-03"), ("2026-02-15", "2026-02-23"),
    ("2026-04-04", "2026-04-06"), ("2026-05-01", "2026-05-05"),
    ("2026-06-19", "2026-06-21"), ("2026-09-25", "2026-09-27"),
    ("2026-10-01", "2026-10-07"),
    ("2027-01-01", "2027-01-03"), ("2027-02-05", "2027-02-13"),
    ("2027-04-03", "2027-04-05"), ("2027-05-01", "2027-05-05"),
    ("2027-06-09", "2027-06-09"), ("2027-09-15", "2027-09-15"),
    ("2027-10-01", "2027-10-07"),
)
HOLIDAYS = set()
for _start, _end in _HOLIDAY_RANGES:
    _day, _last = date.fromisoformat(_start), date.fromisoformat(_end)
    while _day <= _last:
        HOLIDAYS.add(_day)
        _day += timedelta(days=1)


def shanghai_now(now=None):
    now = now or datetime.now(SHANGHAI)
    return now.replace(tzinfo=SHANGHAI) if now.tzinfo is None else now.astimezone(SHANGHAI)


def is_trading_day(day):
    """Return None when the published calendar does not cover the year."""
    if isinstance(day, datetime):
        day = shanghai_now(day).date()
    if isinstance(day, str):
        day = date.fromisoformat(day)
    if day.year not in KNOWN_YEARS:
        return None
    return day.weekday() < 5 and day not in HOLIDAYS


def _adjacent(day, step, include_today=False):
    if isinstance(day, str):
        day = date.fromisoformat(day)
    if not include_today:
        day += timedelta(days=step)
    for _ in range(40):
        available = is_trading_day(day)
        if available is None:
            return None
        if available:
            return day
        day += timedelta(days=step)
    return None


def next_trading_day(day, include_today=False):
    return _adjacent(day, 1, include_today)


def previous_trading_day(day, include_today=False):
    return _adjacent(day, -1, include_today)


def market_session(now=None):
    now = shanghai_now(now)
    day, clock = now.date(), now.time().replace(tzinfo=None)
    opened = is_trading_day(day)
    if opened is None:
        return {"phase": "unknown", "label": "该年度交易日历尚未核实，暂停预测", "target_date": None, "target_kind": "next_open", "is_trading_day": None}
    if not opened:
        phase, label, target = "closed", "休市", next_trading_day(day)
        kind = "next_open"
    elif clock < time(9, 25):
        phase = "pre_open" if clock < time(9, 15) else "opening_auction"
        label = "盘前" if phase == "pre_open" else "开盘集合竞价"
        target, kind = day, "next_open"
    elif clock < time(15):
        target, kind = day, "today_close"
        if clock < time(9, 30):
            phase, label = "auction_complete", "开盘竞价结束，等待连续交易"
        elif clock < time(11, 30):
            phase, label = "morning", "上午交易中"
        elif clock < time(13):
            phase, label = "midday_break", "午间休市，仍预测今日收盘"
        elif clock < time(14, 57):
            phase, label = "afternoon", "下午交易中"
        else:
            phase, label = "closing_auction", "收盘集合竞价"
    else:
        phase, label, target, kind = "post_close", "已收盘", next_trading_day(day), "next_open"
    if target is None:
        label += "；下一交易日历未核实，暂停预测"
    return {"phase": phase, "label": label, "target_date": target.isoformat() if target else None, "target_kind": kind, "is_trading_day": opened}
