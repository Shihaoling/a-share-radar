"""Collect issuer registers and index samples off the quote path, with the normal relay gate."""
from collections import Counter
from datetime import date, timedelta
import re
import time

from company_announcements import normalized
from institutional_holdings import FIELDS_USED, read_pages, recent_periods, valid_day
from ownership_feeds import read
from pipeline.stock_api import FIELDS, _Failure
from relay_common import STATE, relay_client
from pipeline.calendar import shanghai_now
from history_cadence import share_night_slot
from relay_quotes import publish
from valuation_index_members import ALIASES, complete_weights

TRADE_FIELDS = ("ts_code,ann_date,holder_name,holder_type,in_de,change_vol,change_ratio,after_share,"
                "after_ratio,avg_price,total_share,begin_date,close_date")
STOCK = re.compile(r"\d{6}\.(?:SH|SZ|BJ)$")
REPORT = re.compile(r"(?:季度|半年度|中期|年度)报告")
EVENT = re.compile(r"增持|减持|权益变动|权益变化|变动.*[1-9]|股东.*(?:变更|名称)|划转|转让.*股份|股份.*转让|变更.*股东|股东.*持股|持股比例|股份.*过户|要约收购")
FOCUS = {"930050.CSI":"中证A50", "000510.SH":"中证A500", "000300.SH":"沪深300",
         "399986.SZ":"中证银行", "000688.SH":"科创50", "399006.SZ":"创业板指",
         "000016.SH":"上证50", "000905.SH":"中证500", "000852.SH":"中证1000", "000001.SH":"上证指数",
         "399001.SZ":"深证成指", "HSI":"恒生指数", "HKTECH":"恒生科技", "SPX":"标普500",
         "DJI":"道琼斯工业平均指数", "IXIC":"纳斯达克综合指数", "HKAH":"恒生 AH 股 H 指数"}
# Only identical benchmarks. Nasdaq-100 does not track the Nasdaq Composite.
INDEX_ID = {**ALIASES, "HSI.HI":"HSI", "HSTECH.HI":"HKTECH", "SPX.OTH":"SPX", "DJIA.UN":"DJI"}


def request(api, params):
    FIELDS.update(top10_holders=FIELDS_USED, stk_holdertrade=TRADE_FIELDS,
                  index_weight="index_code,con_code,trade_date,weight",
                  anns_d="ann_date,ts_code,name,title,url,rec_time")
    for attempt in range(3):
        try:
            share_night_slot(STATE/"relay/rate-gate.json",shanghai_now,time.sleep)
            with relay_client("", timeout=25) as client:
                return client.request_primary(api, params, bulk=True)
        except _Failure as error:
            if attempt == 2 or error.code not in {"budget_exhausted", "shared_spacing", "adaptive_spacing", "timeout"}:
                raise
            time.sleep(7 * (attempt + 1))


def tracked(state):
    names = dict(FOCUS)
    for code, name, *_ in read(state/"quote-output/equities/search.json").get("index", ()):
        names.setdefault(INDEX_ID.get(code, code), name)
    return names


def registers(cache, today, get=request):
    """Keep one complete prior baseline even when a new quarter is just opening."""
    complete = 0
    for period in recent_periods(today):
        if complete >= 2:
            break
        path = cache / f"cn-{period}.json"
        old = read(path)
        age = (today-date.fromisoformat(period)).days
        # Annual reporting can take until April; other periods have shorter windows.
        final = 125 if period.endswith("1231") else 66 if period.endswith("0630") else 37
        if old.get("checked") == today.isoformat() or (old.get("complete") and age > final):
            complete += bool(old.get("complete"))
            continue
        if age < 3:
            continue
        rows = list(read_pages(get, "top10_holders", {"period": period}))
        # New quarterly disclosures can arrive one issuer at a time. Never overwrite a
        # completed period with an unexpectedly partial response.
        by_code = {r["ts_code"] for r in rows if STOCK.fullmatch(r.get("ts_code") or "")}
        if len(rows) < len(old.get("rows", ())) * 0.98 or (age > final and len(by_code) < 4500):
            raise ValueError("incomplete mainland register")
        publish(path, {"rows": rows, "period": period, "complete": age > final,
                       "checked": today.isoformat()})
        complete += age > final
        print("share register", period, len(by_code), flush=True)


def trades(cache, today, get=request, *, full=False):
    path = cache / "trades.json"
    old = read(path)
    first = today-timedelta(days=120)
    start = first if full or not old.get("rows") else max(first, date.fromisoformat(old["checked"])-timedelta(days=6))
    rows = list(read_pages(get, "stk_holdertrade", {"start_date": start.strftime("%Y%m%d"), "end_date": today.strftime("%Y%m%d")}))
    if (any(not start.isoformat() <= valid_day(x.get("ann_date")) <= today.isoformat() for x in rows)
            or (not rows and any(valid_day(r["ann_date"]) >= start.isoformat() for r in old.get("rows", ())))):
        raise ValueError("incomplete trade disclosures")
    rows.extend(r for r in old.get("rows", ()) if first.isoformat() <= valid_day(r["ann_date"]) < start.isoformat())
    publish(path, {"checked": today.isoformat(), "rows": rows})


def weights(cache, state, today, period, get=request):
    asof = valid_day(period)
    path = cache / f"weights-{period}.json"
    stored = read(path)
    if stored.get("checked") == today.isoformat() or stored.get("done"):
        return
    basket = dict(stored.get("members", {}))
    wanted = sorted(code for code in tracked(state) if re.fullmatch(r"\d{6}\.(?:SH|SZ|CSI)", code) and code not in basket)
    for place in range(0, len(wanted), 7):
        group = wanted[place:place+7]
        records = list(read_pages(get, "index_weight", {"index_code": ",".join(group),
                                  "start_date": period[:6]+"01", "end_date": period}))
        for code in group:
            complete = complete_weights(code, records, asof)
            if complete:
                stamp = max(complete)
                basket[code] = {"date": stamp, "codes": sorted(complete[stamp])}
        publish(path, {"members": basket})
    if not basket:
        raise ValueError("no verified index samples")
    publish(path, {"members": basket, "checked": today.isoformat(),
                   "done": len(basket) >= 10 and (today-date.fromisoformat(period)).days > 45})
    print("quarter constituents", period, len(basket), flush=True)


def eligible(title):
    return bool(isinstance(title, str) and (EVENT.search(title) or REPORT.search(title)))


def archive(cache, state, today, get=request, *, limit=2):
    """Backfill only missing filing days. Current announcements always come from the site."""
    dates = Counter()
    for period in recent_periods(today)[:2]:
        dates.update(valid_day(x.get("ann_date")) for x in read(cache/f"cn-{period}.json").get("rows", ()))
    dates.update(valid_day(x.get("ann_date")) for x in read(cache/"trades.json").get("rows", ()))
    used = 0
    for day, _ in dates.most_common():
        if not day or day >= (today-timedelta(days=2)).isoformat():
            continue
        path = cache/"archive"/(day+".json")
        if path.exists() or (state/"quote-output/company-announcements"/(day+".json")).exists():
            continue
        when = date.fromisoformat(day)
        filings = []
        count = 0
        for raw in read_pages(get, "anns_d", {"ann_date": when.strftime("%Y%m%d")}):
            count += 1
            if eligible(raw.get("title")) and (item := normalized(raw, when)):
                filings.append(item)
        if count:
            publish(path, {"announcements":filings})
        print("filings", day, len(filings), count, flush=True)
        used += 1
        if used >= limit:
            break
