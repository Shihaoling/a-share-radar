"""Quarterly gross subscriptions/redemptions from published fund disclosure tables."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import argparse
import json
import math
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fund_history import STATE, publish, read
from pipeline.calendar import shanghai_now

CACHE = STATE / "fund-valuations/quarter-flows"
SOURCE = "https://fund.eastmoney.com/data/gmbddetail.html"
ENDPOINT = "https://fund.eastmoney.com/data/FundDataPortfolio_Interface.aspx"
PAGE_SIZE = 1000
PACKET = re.compile(r'^\s*var returnJson=\{data:(\[.*\]),record:"(\d+)",pages:"(\d+)",curpage:"(\d+)"\};?\s*$', re.S)


def request(params):
    url = ENDPOINT + "?" + urlencode({"mc":"returnJson", **params})
    req = Request(url, headers={"User-Agent":"Mozilla/5.0", "Referer":SOURCE})
    with urlopen(req, timeout=20) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("规模披露分页超过限制")
    match = PACKET.fullmatch(raw.decode("utf-8-sig"))
    if not match:
        raise ValueError("规模披露响应格式变化")
    return json.loads(match[1]), *(int(n) for n in match.groups()[1:])


def shares(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?', value):
        return None
    try:
        return int(Decimal(value.replace(",", "")) * 100_000_000)
    except InvalidOperation:
        return None


def collect(now=None, cache=CACHE):
    now = shanghai_now(now)
    last = read(cache / "latest.json")
    if last.get("checked_on") == now.date().isoformat():
        return
    data, _, _, _ = request({"dt":9,"pi":1,"pn":4,"sc":"reportdate","st":"desc"})
    for rec in data:
        period_end = date.fromisoformat(rec[0])
        # Only complete quarterly reporting windows, allowing amended disclosures.
        if (now.date()-period_end).days >= 31:
            break
    else:
        return
    quarter = (period_end.month + 2)//3
    if period_end.month not in (3,6,9,12) or (period_end+timedelta(days=1)).day != 1:
        raise ValueError("非季末披露日期")
    key = f"{period_end.year}_{quarter}"
    expected = int(rec[1].replace(",", ""))
    period = period_end.isoformat()
    # Revalidate values once a week even when the number of funds does not change.
    cycle = now.date().isocalendar()
    version = f"{key}-{expected}-{cycle.year}-{cycle.week:02}"
    target = cache / version
    total_pages = math.ceil(expected/PAGE_SIZE)
    if not (0 < total_pages <= 120):
        raise ValueError("超出披露表预期页数")
    all_funds = {}
    for page in range(1,total_pages+1):
        file = target / f"{page:03}.json"
        stored = read(file).get("rows")
        if stored is None:
            time.sleep(2)
            stored, total, pages, current = request({"dt":8,"t":key,"pi":page,"pn":PAGE_SIZE,"sc":"bzdm","st":"asc"})
            if (total,pages,current) != (expected,total_pages,page):
                raise ValueError("披露期间或分页数量变化")
            publish(file, {"rows":stored})
        if len(stored) != min(PAGE_SIZE,expected-(page-1)*PAGE_SIZE):
            raise ValueError("披露缺页")
        prev = next(reversed(all_funds), "")
        for record in stored:
            code = record[0]
            if not re.fullmatch(r"\d{6}",code) or code <= prev:
                raise ValueError("披露分页重复或顺序错误")
            prev = code
            all_funds[code] = [shares(record[2]), shares(record[3])]
    prior_quarter_end = date(period_end.year,period_end.month-2,1) - timedelta(days=1)
    if len(all_funds) != expected:
        raise ValueError("披露数量不完整")
    # A quarter is published as one snapshot, after validation of all pages.
    publish(cache / "latest.json", {"as_of":period,"period_start":(prior_quarter_end+timedelta(days=1)).isoformat(),
                                   "checked_on":now.date().isoformat(),"items":all_funds})
    print("季报申购赎回",period,len(all_funds),flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.parse_args()
    collect()
