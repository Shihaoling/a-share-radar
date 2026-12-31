"""Publish identified institutional shareholders from quarterly A-share disclosures."""
from datetime import date, timedelta
import hashlib
import json
import math
import re
import time
import unicodedata
from urllib.parse import urlsplit

from pipeline.calendar import previous_trading_day, shanghai_now
from pipeline.stock_api import FIELDS, _Failure
from company_announcements import HOSTS, normalized
from relay_common import STATE, relay_client
from history_cadence import share_night_slot
from relay_quotes import publish

TABLES = {"top10_holders": "shareholders", "top10_floatholders": "tradable"}
FIELDS_USED = "ts_code,ann_date,end_date,holder_name,hold_amount,hold_ratio"
PAGE_SIZE = 4000
A_SHARE = re.compile(r"(?:[036]0\d{4}|68\d{4}|(?:43|83|87|88|92)\d{4})\.(?:SH|SZ|BJ)$")
OIL = {"中国石油天然气集团有限公司", "中国石油天然气集团公司", "中国石油天然气股份有限公司"}
HUIJIN = {"中央汇金投资有限责任公司", "中央汇金资产管理有限责任公司"}
PUBLIC = STATE / "quote-output/institutional-holdings.json"


def comparable(name):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name)).translate(str.maketrans("—–", "--"))


def category(name):
    name = comparable(name)
    if name in OIL:
        return "petrochina"
    if name in HUIJIN or ("-中央汇金资产管理有限责任公司-" in name and "汇金资管单一资产管理计划" in name):
        return "huijin"
    if name.startswith("全国社会保障基金理事会") or name.startswith("全国社保基金") or re.search(r"(?:^|-)社保基金(?:划转)?[零〇一二三四五六七八九十百千0-9]+组合", name):
        return "social"
    if re.search(r"(?:^|-)基本养老保险基金", name):
        return "pension"
    return None


def recent_periods(today):
    ends = sorted(date(year, month, day) for year in (today.year - 1, today.year)
                  for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)))
    return [value.strftime("%Y%m%d") for value in reversed(ends) if value < today][:3]


def valid_day(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"\d{8}", raw):
        return ""
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:])).isoformat()
    except ValueError:
        return ""


def numbered(value, maximum=None):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0 and (maximum is None or value <= maximum)


def read_pages(request, api, params):
    signatures = set()
    offset = 0
    for _ in range(200):
        batch = request(api, {**params, "limit": 2000 if api == "anns_d" else PAGE_SIZE, "offset": offset})
        if not batch:
            return
        signature = hashlib.sha256(json.dumps(batch, ensure_ascii=False, sort_keys=True).encode()).digest()
        if signature in signatures:
            raise RuntimeError(f"{api}: repeated page at {offset}")
        if "period" in params and any(row.get("end_date") != params["period"] for row in batch):
            raise RuntimeError(f"{api}: unexpected report period")
        signatures.add(signature)
        yield from batch
        # Providers can cap a page below the requested count.
        offset += len(batch)
    raise RuntimeError(f"{api}: no final page")


def summarize(table_pages, period, names, today):
    """Use each issuer's latest disclosure in each table, then resolve overlaps."""
    period_date = valid_day(period)
    today_iso = today.isoformat()
    candidates = {}
    coverage = {}
    latest = {}
    issuers = set()
    for table, source_rows in table_pages:
        dates = {}
        by_code = {}
        for raw in source_rows:
            code = raw.get("ts_code")
            if not isinstance(code, str) or not A_SHARE.fullmatch(code) or code not in names:
                continue
            disclosed = valid_day(raw.get("ann_date"))
            if not disclosed or not period_date <= disclosed <= today_iso:
                continue
            if disclosed < dates.get(code, ""):
                continue
            if disclosed > dates.get(code, ""):
                dates[code] = disclosed
                by_code[code] = {}
            holder = raw.get("holder_name")
            if not isinstance(holder, str) or not (group := category(holder)):
                continue
            amount = raw.get("hold_amount")
            if not numbered(amount) or not amount or amount != int(amount):
                continue
            ratio = raw.get("hold_ratio")
            by_code[code][comparable(holder)] = {
                "code": code, "name": names.get(code) or "", "holder": holder, "group": group,
                "shares": int(amount), "total_percent": ratio if numbered(ratio, 100) else None,
                "disclosed_on": disclosed, "table": table,
            }
        coverage[table] = len(dates)
        issuers.update(dates)
        for code, disclosed in dates.items():
            latest[code] = max(disclosed, latest.get(code, ""))
            for holder, row in by_code[code].items():
                candidates.setdefault((code, holder), []).append(row)
    if not issuers:
        return None
    if not all(coverage.get(key) for key in TABLES.values()):
        raise RuntimeError("one shareholder table is missing")
    rows = []
    for (code, _holder), sightings in candidates.items():
        current = [r for r in sightings if r["disclosed_on"] == latest[code]]
        if not current:
            continue
        # A disclosed total holding takes priority over its tradable component.
        rows.append(next((r for r in current if r["table"] == "shareholders"), current[0]))
    rows.sort(key=lambda row: (row["group"], -(row["total_percent"] or 0), row["code"], row["holder"]))
    return {"period": valid_day(period), "companies_scanned": len(issuers),
            "coverage": coverage, "rows": rows}


def active_names(listings, period):
    return {row["ts_code"]: row["name"] for row in listings
            if isinstance(row.get("name"), str) and row["name"] and valid_day(row.get("list_date"))
            and row["list_date"] <= period and (not row.get("delist_date") or row["delist_date"] >= period)}


def full_report(title, period, disclosed):
    suffix = {"03": "年第?一季度报告", "06": "年?(?:半年度|中期)报告", "09": "年第?三季度报告", "12": "年(?:年)?度报告"}[period[4:6]]
    title = comparable(title)
    if title.startswith("《") and title.endswith("》"):
        title = title[1:-1]
    year_text = period[:4].translate(str.maketrans("0123456789", "零一二三四五六七八九"))
    year = "(?:" + period[:4] + "|" + year_text.replace("零", "[〇零]") + ")"
    if any(t in title for t in ("英文", "H股", "港股公告", "港股披露", "海外", "境外", "摘要", "关于", "意见")):
        return False
    # Some issuers title a timely filing with only their full legal name and quarter.
    # Infer the year only in that quarter's immediate disclosure month.
    period_day = date.fromisoformat(valid_day(period))
    if period[4:6] in ("03", "09") and timedelta(0) < disclosed - period_day <= timedelta(days=31):
        if re.fullmatch(r"[\u4e00-\u9fff]{2,45}股份有限公司" + suffix.removeprefix("年"), title):
            return True
    return bool(re.fullmatch(r".{0,65}" + year + suffix +
                             r"(?:全文)?(?:\((?:更新后|修订版|更新版|更正后|修订稿|更正版)\))?", title))


def trusted_report(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme == "https" and parsed.netloc.lower() in HOSTS and parsed.path.lower().endswith(".pdf")


def attach_reports(packet, old, request, period, today):
    previous_rows = {(r["code"], r["disclosed_on"]): r for r in (old or {}).get("rows", [])}
    checked = set((old or {}).get("report_dates_checked", ()))
    missing = {}
    for row in packet["rows"]:
        prior = previous_rows.get((row["code"], row["disclosed_on"]))
        if prior and trusted_report(prior.get("report_url")):
            row["report_url"] = prior["report_url"]
            continue
        day = row["disclosed_on"]
        if prior and day in checked and date.fromisoformat(day) < today - timedelta(days=7):
            continue
        missing.setdefault(day, {}).setdefault(row["code"], []).append(row)
    for day, targets in sorted(missing.items()):
        links = {}
        day_obj = date.fromisoformat(day)
        try:
            for raw in read_pages(request, "anns_d", {"ann_date": day.replace("-", "")}):
                if raw.get("ts_code") not in targets:
                    continue
                item = normalized(raw, day_obj)
                if item and trusted_report(item["url"]) and full_report(item["title"], period, day_obj):
                    links.setdefault(item["code"], set()).add(item["url"])
        except (_Failure, RuntimeError) as error:
            print(f"report links {day}: {error}", flush=True)
            checked.discard(day)
            continue
        for code, urls in links.items():
            if len(urls) == 1:
                for row in targets[code]:
                    row["report_url"] = next(iter(urls))
        checked.add(day)
    if checked:
        packet["report_dates_checked"] = sorted(checked)


def refresh(previous, request, listings, now):
    saved = {p["period"]: p for p in previous.get("periods", [])}
    populated = []
    for period in recent_periods(now.date()):
        names = active_names(listings, period)
        if not names:
            raise RuntimeError("stock listing directory unavailable")
        packet = summarize(((label, read_pages(request, api, {"period": period})) for api, label in TABLES.items()),
                           period, names, now.date())
        old = saved.get(valid_day(period))
        if old and (not packet or any(packet["coverage"][k] < n for k, n in old["coverage"].items())):
            raise RuntimeError(f"{period}: incomplete coverage relative to prior publication")
        if packet:
            if not packet["rows"] and old and old["rows"]:
                raise RuntimeError(f"{period}: no matching institutions in previously populated period")
            attach_reports(packet, old, request, period, now.date())
            saved[packet["period"]] = packet
            populated.append(period)
            if len(populated) == 2:
                break
    if not saved:
        raise RuntimeError("no published quarter available")
    periods = [saved[d] for d in sorted(saved, reverse=True)[:2]]
    if periods == previous.get("periods"):
        return previous
    return {"schema_version": 1, "updated_at": now.isoformat(timespec="seconds"), "periods": periods}


def sector_history(request):
    history = {}
    for newest in ("Y", "N"):
        for raw in read_pages(request, "index_member_all", {"is_new": newest}):
            code, sector = raw.get("ts_code"), raw.get("l1_name")
            if not (isinstance(code, str) and A_SHARE.fullmatch(code) and isinstance(sector, str) and sector.strip()):
                continue
            since = valid_day(raw.get("in_date"))
            until = valid_day(raw.get("out_date"))
            if since and (not raw.get("out_date") or until):
                history.setdefault(code, set()).add((since, until, sector.strip()))
    if not history:
        raise RuntimeError("no dated Shenwan industry memberships")
    return history


def quote_day(period, request):
    end = date.fromisoformat(period)
    known = previous_trading_day(end, include_today=True)
    if known:
        return known.strftime("%Y%m%d")
    # New calendar years may extend beyond the local exchange calendar.
    calendar_rows = read_pages(request, "trade_cal", {"exchange": "SSE", "start_date": (end - timedelta(days=20)).strftime("%Y%m%d"),
                                                       "end_date": end.strftime("%Y%m%d"), "is_open": "1"})
    open_dates = [row["cal_date"] for row in calendar_rows if str(row.get("is_open")) == "1"
                  and valid_day(row.get("cal_date")) and valid_day(row["cal_date"]) <= period]
    if not open_dates:
        raise RuntimeError("no verified trading session at quarter end")
    return max(open_dates)


def attach_market(packet, history, request):
    period = packet["period"]
    wanted = {r["code"] for r in packet["rows"]}
    stamp = quote_day(period, request)
    facts = {}
    for row in read_pages(request, "daily_basic", {"trade_date": stamp}):
        code = row.get("ts_code")
        if code not in wanted or row.get("trade_date") != stamp:
            continue
        close, capital = row.get("close"), row.get("total_share")
        facts[code] = {"close": close if numbered(close) and close > 0 else None,
                       "total_shares_10k": capital if numbered(capital) and capital > 0 else None}
    if wanted and not facts:
        raise RuntimeError(f"{period}: no quarter-end quotes for disclosed companies")
    next_date = (date.fromisoformat(period) + timedelta(days=1)).isoformat()
    for code in wanted:
        intervals = history.get(code, ())
        sectors = {industry for since, until, industry in intervals if since <= period and (not until or period < until)}
        following = {industry for since, _until, industry in intervals if since == next_date}
        if not sectors and len(following) == 1:
            # A member removed at quarter-end and reclassified the following day
            # belongs to the outgoing group at this close.
            sectors = {industry for since, until, industry in intervals if since <= period and until == period}
        facts.setdefault(code, {})["sector"] = next(iter(sectors)) if len(sectors) == 1 else None
    packet["quote_date"] = valid_day(stamp)
    packet["securities"] = facts


def compare_quarters(current, prior):
    end = date.fromisoformat(current["period"])
    first_day = end.replace(month=((end.month - 1) // 3) * 3 + 1, day=1)
    if first_day - timedelta(days=1) != date.fromisoformat(prior["period"]):
        return None
    def indices(packet):
        return {(r["code"], comparable(r["holder"])): i for i, r in enumerate(packet["rows"])}
    new, old = indices(current), indices(prior)
    matches = []
    for key in sorted(new.keys() | old.keys()):
        now_index, prior_index = new.get(key), old.get(key)
        code = key[0]
        a = current["rows"][now_index] if now_index is not None else None
        b = prior["rows"][prior_index] if prior_index is not None else None
        current_facts = current["securities"].get(code, {})
        prior_facts = prior["securities"].get(code, {})
        this_capital = current_facts.get("total_shares_10k")
        last_capital = prior_facts.get("total_shares_10k")
        if not a or not b:
            outcome = "only_prior" if not a else "only_current"
        elif a["table"] != b["table"]:
            outcome = "different_table"
        elif not this_capital or not last_capital:
            outcome = "unknown_capital"
        elif this_capital != last_capital:
            outcome = "changed_capital"
        else:
            difference = a["shares"] - b["shares"]
            outcome = "up" if difference > 0 else "down" if difference < 0 else "flat"
        matches.append({"current_index": now_index, "prior_index": prior_index, "status": outcome})
    return {"prior_period": prior["period"], "matches": matches}


def market_snapshot(previous, refreshed, request, now):
    history = sector_history(request)
    # refresh may return the previous object when unchanged; preserve the comparison baseline.
    periods = [dict(p) for p in refreshed["periods"]]
    previous_facts = {(p["period"], p.get("quote_date")): p.get("securities", {}) for p in previous.get("periods", [])}
    for period in periods:
        attach_market(period, history, request)
        # The dated closing price and capital of a previously priced security
        # survive temporary gaps in a bulk page for that same historical period.
        old = previous_facts.get((period["period"], period["quote_date"]), {})
        for code, fact in period["securities"].items():
            for field in ("close", "total_shares_10k"):
                if fact.get(field) is None and old.get(code, {}).get(field):
                    fact[field] = old[code][field]
    for period in periods:
        period.pop("comparison", None)
    if len(periods) > 1:
        comparison = compare_quarters(periods[0], periods[1])
        if comparison:
            periods[0]["comparison"] = comparison
    if periods == previous.get("periods"):
        return previous
    return {"schema_version": 1, "updated_at": now.isoformat(timespec="seconds"), "periods": periods}


def main():
    for api in TABLES:
        FIELDS[api] = FIELDS_USED
    FIELDS.update(stock_basic="ts_code,name,list_date,delist_date", index_member_all="l1_code,l1_name,ts_code,in_date,out_date,is_new",
                  daily_basic="ts_code,trade_date,close,total_share", trade_cal="cal_date,is_open")
    previous = json.loads(PUBLIC.read_bytes()) if PUBLIC.is_file() else {}
    def request(api, params):
        for attempt in range(3):
            try:
                share_night_slot(STATE/"relay/rate-gate.json",shanghai_now,time.sleep)
                with relay_client("", timeout=30) as client:
                    return client.request_primary(api, params, bulk=True)
            except _Failure as error:
                if attempt == 2 or error.code not in {"budget_exhausted", "shared_spacing", "adaptive_spacing", "timeout"}:
                    raise
                time.sleep(5 * (attempt + 1))
    listings = [row for status in ("L", "D", "P")
                for row in read_pages(request, "stock_basic", {"list_status": status})]
    now = shanghai_now()
    packet = market_snapshot(previous, refresh(previous, request, listings, now), request, now)
    publish(PUBLIC, packet)
    latest = packet["periods"][0]
    print(f"{latest['period']}: {latest['companies_scanned']} reporting companies, {len(latest['rows'])} matched disclosures")


if __name__ == "__main__":
    main()
