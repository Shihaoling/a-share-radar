"""Publish the official ChinaBond government yield observations by calendar year."""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from html.parser import HTMLParser
import json
import math
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from pipeline.calendar import shanghai_now
from relay_common import STATE
from valuation_history import export_public

SOURCE = "https://yield.chinabond.com.cn/cbweb-cbrc-web/cbrc/showCbrc"
HISTORY_URL = "https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery"
OUTPUT = STATE / "quote-output/china-bond-yields.json"
TENORS = ("1年", "3年", "5年", "7年", "10年", "30年")
COLUMNS = ("曲线名称", "日期", "3月", "6月", *TENORS)
CURVE = "中债国债收益率曲线"


class CurveTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
            self.cell = None


def parse_observations(html, start, end):
    table = CurveTable()
    table.feed(html)
    if list(COLUMNS) not in table.rows:
        raise ValueError("unexpected ChinaBond table columns")
    observations = {}
    for row in table.rows:
        if not row or row[0] != CURVE:
            continue
        if len(row) != len(COLUMNS):
            raise ValueError("unexpected ChinaBond row length")
        day = date.fromisoformat(row[1])
        values = [None if cell in ("", "--", "—") else float(cell) for cell in row[4:]]
        if (not start <= day <= end or not any(value is not None for value in values)
                or any(value is not None and (not math.isfinite(value) or not -10 < value < 30) for value in values)):
            raise ValueError("invalid ChinaBond observation")
        key = day.isoformat()
        if key in observations and observations[key] != values:
            raise ValueError("conflicting ChinaBond observations")
        observations[key] = values
    return observations


def fetch_range(start, end):
    params = {"startDate": start, "endDate": end, "gjqx": "0", "qxId": "hzsylqx", "locale": "cn_ZH"}
    with urlopen(HISTORY_URL + "?" + urlencode(params), timeout=15) as response:
        raw = response.read(4_000_001)
        if len(raw) > 4_000_000:
            raise ValueError("ChinaBond history page exceeds size limit")
        return parse_observations(raw.decode(response.headers.get_content_charset() or "utf-8"), start, end)


def refresh(output, now, *, fetch=fetch_range):
    old = json.loads(output.read_bytes()) if output.exists() else {}
    today = now.date()
    years = {}
    failures = []
    last_request = 0
    # A fixed archive start prevents losing a year at every January rollover.
    # Refresh this year first, reuse previously validated complete years.
    for year in range(today.year, 2014, -1):
        key = str(year)
        start = date(year, 1, 1)
        end = min(today, date(year, 12, 31))
        saved = old.get("years", {}).get(key, [])
        items = {row["date"]: row["rates"] for row in saved}
        # Finish a year used in a previous snapshot once after the rollover, then reuse it.
        if (year == today.year or len(saved)<190 or not saved or
                key == str(old.get("as_of", ""))[:4] or saved[-1].get("date","")<f"{key}-12-01"):
            if year == today.year and saved:
                start = max(start, date.fromisoformat(saved[-1]["date"]) - timedelta(days=7))
            try:
                if fetch is fetch_range and last_request:
                    time.sleep(max(0, 1.1 - (time.monotonic() - last_request)))
                last_request = time.monotonic()
                received = fetch(start, end)
                if year < today.year and (len(received)<190 or
                        min(received,default="9999")>f"{key}-02-01" or
                        max(received,default="")<f"{key}-12-01"):
                    raise ValueError("partial ChinaBond history")
                if not received and (saved or (end - start).days > 10):
                    raise ValueError("empty ChinaBond history")
                for day, values in received.items():
                    prior = items.get(day, [None] * len(TENORS))
                    items[day] = [old_value if value is None else value for old_value, value in zip(prior, values)]
            except (OSError, ValueError) as error:
                failures.append(f"{key}: {error}")
        if items:
            years[key] = [{"date": day, "rates": items[day]} for day in sorted(items)]
    if not years:
        raise RuntimeError("no ChinaBond history received: " + "; ".join(failures))
    years = dict(sorted(years.items()))
    as_of = years[max(years)][-1]["date"]
    packet = {"schema_version": 1, "source": "chinabond", "as_of": as_of,
              "tenors": list(TENORS), "years": years}
    if any(old.get(key) != value for key, value in packet.items()):
        export_public(output, {**packet, "generated_at": now.isoformat(timespec="seconds")})
    print(f"ChinaBond {as_of}: " + ", ".join(f"{year}={len(rows)}" for year, rows in years.items()), flush=True)
    if failures:
        raise RuntimeError("ChinaBond refresh incomplete: " + "; ".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    refresh(parser.parse_args().output, shanghai_now())
