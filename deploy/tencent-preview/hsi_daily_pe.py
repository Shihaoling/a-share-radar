"""Dated HSIL bulletins. Price-scaled estimates are for plotting only."""
from calendar import month_abbr
from contextlib import closing
import csv
from datetime import date
import json
import math
import sqlite3
import time
from urllib.parse import urlencode

from global_indices import session
from relay_quotes import publish
from research_valuation import read_packet
from valuation_hongkong import BASE, REPORTS, fetch

ARCHIVE = "hsi-daily-pe.json"
# HKEX Fact Book 2015, p.34 (PDF p.36), and 2014 Market Statistics, p.6.
# Only used before the first January 2015 observation. Never backfill with a later PE.
INITIAL = ("2014-12-31", 11.01, 23605.04)
# HKEX Fact Book 2014, "Average dividend yields ... of HSI", Dec: 3.60%.
INITIAL_YIELD = ("2014-12-31",3.60,23605.04)
YIELD_METHOD = "恒指官方股息率优先。缺报日假定股息不变，按最近官方股息率 × 披露日点位 ÷ 当日点位估算。"
METHOD = "恒指官方 PE 优先。缺报日按最近官方 PE × 当日收盘点位 ÷ 披露日收盘点位估算。"
SAMPLING = "估算仅用于走势图。分位只比较此前 13 个月各月最后一个官方值。"


def resource(day):
    d = date.fromisoformat(day)
    return f"/public-website/webapp/contents/en/indexes/report/hsi/idx_{d.day}{month_abbr[d.month]}{d.year%100:02}.csv"


def report_url(day):
    return BASE+"content/gcs/download?"+urlencode({"resource":resource(day)})


def valid_day(day):
    try:
        d = date.fromisoformat(day)
        return day == str(d) and d.year >= 2015 and bool(session("HK", d))
    except (ValueError, TypeError):
        return False


def positive(n):
    return type(n) in (int, float) and math.isfinite(n) and n > 0


def parse(data, day):
    rows = list(csv.reader(data.decode("utf-16").splitlines(), delimiter="\t"))
    header = rows[1]
    if len(header) != len(set(header)):
        raise ValueError("ambiguous HSIL fields")
    candidates = [dict(zip(header, row)) for row in rows[2:]]
    item, = [row for row in candidates if row.get("Index") == "Hang Seng Index 恒生指數"
             and row.get("Index Currency") == "HKD" and row.get("Trade Date") == day.replace("-", "")]
    price, pe = float(item["Index Close"]), float(item["PE Ratio (times)"])
    if not (valid_day(day) and positive(price) and positive(pe)):
        raise ValueError("invalid daily HSI observation")
    result={"close":price,"pe":pe}
    try:
        dividend=float(item["Dividend Yield (%)"])
        if math.isfinite(dividend) and 0<=dividend<=100:
            result["dividend"]=dividend
    except (KeyError,TypeError,ValueError):
        pass
    return result


def archive(cache):
    packet = read_packet(cache/ARCHIVE)
    days = packet.get("days")
    if packet.get("code") != "HSI" or not isinstance(days, dict):
        return {}
    return {d:r for d,r in days.items() if valid_day(d) and isinstance(r,dict)
            and positive(r.get("pe")) and positive(r.get("close"))}


def collect(cache, through, *, limit=4, read=fetch, pause=time.sleep, include_yields=False):
    """One writer (valuation-history). Retry holes, preserving every previous receipt."""
    days = archive(cache)
    path = cache/ARCHIVE
    if path.exists() and not days:
        raise ValueError("refusing to overwrite unreadable HSI archive")
    listing = json.loads(read(REPORTS))
    available = {row["date"] for group in listing if group.get("seriesCode") == "hsi"
                 for report in group.get("reportList",[]) if report.get("reportType") == "idx"
                 for row in report.get("reportDate",[]) if valid_day(row.get("date"))
                 and row["date"] <= through and row.get("url") == resource(row["date"])}
    if not available:
        raise ValueError("empty HSIL catalogue")
    # Only re-check the latest bulletin when it is new or was not saved.
    pending = sorted(available-days.keys(), reverse=True)
    if include_yields:
        pending+=sorted((d for d in available&days.keys() if "dividend" not in days[d]),reverse=True)
    for i,day in enumerate(pending[:limit]):
        if i:
            pause(.8)
        try:
            row = parse(read(report_url(day)), day)
        except Exception as error:
            print("HSI bulletin deferred",day,type(error).__name__,flush=True)
            continue
        if day in days and "dividend" not in row:
            continue
        days[day] = row
        publish(path, {"code":"HSI","days":dict(sorted(days.items()))})
    print("HSI PE",len(days),"stored,",len(available-days.keys()),"pending",flush=True)
    return days


def closes(state):
    from cycle_history import read_series, sqlite_read
    from hk_index_reports import append_history
    path = state/"asset-research/cycles/cycles.sqlite3"
    days, sources = {}, {}
    if path.is_file():
        try:
            with closing(sqlite_read(path)) as db:
                days, sources = read_series(db,"index","HSI")
        except (sqlite3.Error, OSError, ValueError) as error:
            print("HSI price history unavailable",type(error).__name__,flush=True)
    append_history(state,"HSI",days,sources)
    return {d:r["close"] for d,r in days.items() if positive(r.get("close"))}


def observations(cache, monthly, latest, prices, through):
    # Official rows alone enter the headline, comparisons, funds and research.
    by_date = {r["date"]:r for r in monthly if r["date"]<=through and valid_day(r["date"])}
    saved = archive(cache)
    day = latest.get("date")
    if (valid_day(day) and day<=through and positive(latest.get("hsi_pe"))
            and latest.get("hsi_pe_source")==report_url(day)):
        by_date[day] = dict(date=day,value=latest["hsi_pe"],source_url=report_url(day))
    for d,r in saved.items():
        if d>through:
            continue
        # For a conflicting close retain the issuer's PE but do not use that
        # market feed value as an estimate denominator.
        prices[d] = r["close"]
        by_date[d] = dict(date=d,value=r["pe"],source_url=report_url(d))
    return [by_date[d] for d in sorted(by_date)]


def dividends(cache,monthly,latest,prices,through):
    by_date={r["date"]:r for r in monthly if r["date"]<=through and valid_day(r["date"])}
    for d,v in latest.get("hsi_yields",{}).items():
        if valid_day(d) and d<=through and type(v) in (int,float) and 0<=v<=100:
            by_date[d]=dict(date=d,value=v,source_url=report_url(d))
    for d,r in archive(cache).items():
        v=r.get("dividend")
        if d<=through and type(v) in (int,float) and 0<=v<=100:
            prices[d]=r["close"]
            by_date[d]=dict(date=d,value=v,source_url=report_url(d))
    return [by_date[d] for d in sorted(by_date)]


def estimates(points, prices, through, *, dividend=False):
    """[session, estimate, anchor]. No chaining, interpolation or lookahead."""
    if not points:
        return []
    values = {r["date"]:r["value"] for r in points}
    anchor, ratio, price = INITIAL_YIELD if dividend else INITIAL
    result = []
    for d in sorted(values.keys() | prices.keys()):
        if d > through or not valid_day(d):
            continue
        if d in values:
            anchor, ratio, price = d, values[d], prices.get(d)
        elif (positive(prices.get(d)) and positive(ratio) and positive(price)
              and 0 < (date.fromisoformat(d)-date.fromisoformat(anchor)).days <= 62):
            # Covers one skipped monthly bulletin at most.
            value=ratio*price/prices[d] if dividend else ratio*prices[d]/price
            result.append([d, round(value, 4), anchor])
    return result
