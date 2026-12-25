"""Supplement the primary HK closes with dated HSIL reports.

A daily XLS has no tick time. Only a matching official quote with its own
timestamp can extend a minute series beyond the last feed observation.
"""
from calendar import month_abbr
from datetime import date, datetime, timedelta
import json
import sys
import time
from urllib.parse import urlencode

from global_indices import INDICES, MAX_BARS, SESSIONS, finite, last_completed, session
from relay_common import STATE
from relay_quotes import publish
from research_valuation import read_packet
from valuation_hongkong import BASE, INDEX_NAMES, REPORTS, fetch

CACHE = "asset-research/valuation-history/hk-index-closes.json"
CODES = frozenset(INDEX_NAMES.values())
QUOTE = BASE+"product-data/pub/series/metadata/v2?data=values&seriesCode=chinaah&language=en-hk"
COLUMNS = ("Trade Date","Index","Index Currency","Previous Close","Index Close",
           "Point Change","% Change","Daily High","Daily Low","Index Turnover (Mn)")


def report_url(day):
    d = date.fromisoformat(day)
    stamp = f"{d.day}{month_abbr[d.month]}{d.year%100:02}"
    path = f"/public-website/webapp/contents/en/indexes/Index_Performance_Summary_{stamp}.xls"
    return BASE+"content/gcs/download?"+urlencode({"resource":path})


def listing(rows, through):
    reports = {}
    for entry in rows:
        if entry.get("seriesCode") != "hsi":
            continue
        for report in entry.get("reportList", []):
            if report.get("reportType") != "ips":
                continue
            for item in report.get("reportDate", []):
                day = item.get("date", "")
                try:
                    d = date.fromisoformat(day)
                except (ValueError,TypeError):
                    continue
                if (d.isoformat() == day and day <= through and session("HK",d)
                        and BASE+"content/gcs/download?"+urlencode({"resource":item.get("url")}) == report_url(day)):
                    reports[day] = report_url(day)
    return reports


def parse_sheet(tab, day):
    headers = [str(v).strip("* ") for v in tab.row_values(1)]
    cols = [headers.index(k) for k in COLUMNS]
    result, duplicate = {}, set()
    for n in range(2,tab.nrows):
        row = tab.row_values(n)
        stamp, name, currency, *values = (row[i] for i in cols)
        code = INDEX_NAMES.get(name)
        if not code or currency != "HKD" or str(stamp) != day.replace("-",""):
            continue
        try:
            prev, close, delta, pct, high, low, amount = map(float,values)
        except (ValueError,TypeError):
            continue
        if (not all(finite(x) for x in (prev, close, delta, pct, high, low, amount))
                or not (0 < low <= close <= high and prev > 0 and 0 < amount < 10**8)
                or abs(close-prev-delta) > .011 or abs(100*(close/prev-1)-pct) > .011):
            continue
        bar = dict(close=close,previous_close=prev,change_pct=round(100*(close/prev-1),4),
                   high=high,low=low,amount=amount*1e6)
        if result.setdefault(code, bar) != bar:
            duplicate.add(code)
    return {code:bar for code,bar in result.items() if code not in duplicate}


def matches(a,b):
    return finite(a) and finite(b) and abs(a-b) <= .011


def quote_time(payload, day, bar):
    if str(payload.get("code")) != "0":
        return None
    end = datetime.combine(date.fromisoformat(day),session("HK",date.fromisoformat(day))[-1][1],SESSIONS["HK"])
    for group in payload.get("data",[]):
        for q in group.get("subIndexes") or []:
            if (q.get("indexCode")!="01043.00" or INDEX_NAMES.get(q.get("indexName"))!="HKAH"
                    or q.get("indexType")!="PI" or q.get("valueSource")!="DDOC"):
                continue
            try:
                stamp = datetime.strptime(q["indexTime"],"%Y-%m-%d %H:%M:%S").replace(tzinfo=SESSIONS["HK"])
                if (end-timedelta(minutes=10) <= stamp <= end
                        and matches(float(q["indexValue"]),bar["close"])
                        and matches(float(q["previousClose"]),bar["previous_close"])):
                    return stamp.isoformat()
            except (KeyError,TypeError,ValueError):
                continue
    return None


def refresh(now, *, state=STATE, archive=False, read=fetch):
    """One writer. Keep good receipts even if a later report is unavailable."""
    path = state/CACHE
    cache = read_packet(path)
    through = last_completed("HK",now).date().isoformat()
    current = cache.get(through,{})
    if not archive and CODES <= current.keys() and current["HKAH"].get("stamp"):
        return cache
    try:
        reports = listing(json.loads(read(REPORTS)),through)
        for day in sorted(reports,reverse=True)[:36 if archive else 1]:
            if not archive and day!=through:
                break
            rows = dict(cache.get(day,{}))
            if not CODES <= rows.keys():
                import xlrd
                if archive:
                    time.sleep(2)
                book = xlrd.open_workbook(file_contents=read(reports[day]))
                rows.update(parse_sheet(book.sheet_by_name("data"),day))
            if not rows:
                continue
            if day==through and "HKAH" in rows and not rows["HKAH"].get("stamp"):
                try:
                    if stamp := quote_time(json.loads(read(QUOTE)),day,rows["HKAH"]):
                        rows["HKAH"]["stamp"] = stamp
                except Exception as exc:
                    print("HSIL clock:",type(exc).__name__,flush=True)
            if rows!=cache.get(day):
                cache[day] = rows
                publish(path,cache)
                print("HSIL report",day,len(rows),flush=True)
    except Exception as exc:
        print("HSIL report:",type(exc).__name__,flush=True)
    return cache


def consistent(rows, day, bar):
    if (not isinstance(bar,dict) or not all(finite(bar.get(k)) and bar[k]>0 for k in
            ("close","previous_close","low","high","amount")) or not finite(bar.get("change_pct"))
            or not bar["low"]<=bar["close"]<=bar["high"]):
        return False
    current = rows.get(day,{})
    if any(current.get(k) is not None and not matches(current[k],bar[k]) for k in ("close","previous_close")):
        return False
    prior = last_completed("HK",datetime.fromisoformat(day).replace(tzinfo=SESSIONS["HK"])).date().isoformat()
    prev = rows.get(prior,{}).get("close")
    return prev is None or matches(prev,bar["previous_close"])


def with_report(merged, intraday, cache, now):
    end = last_completed("HK",now)
    day = end.date().isoformat()
    market, ticks = dict(merged), dict(intraday)
    for code in CODES & cache.get(day,{}).keys():
        bar = cache[day][code]
        item = merged.get(code,{})
        rows = {r["date"]:r for r in item.get("history",[])}
        primary = rows.get(day,{})
        entry = ticks.get(code,{})
        if not consistent(rows,day,bar):
            if primary.get("provider")=="hsi_report":
                rows.pop(day)
                market[code] = {**item,"history":[rows[d] for d in sorted(rows)]}
            if "official_quote" in entry:
                ticks[code] = {k:v for k,v in entry.items() if k!="official_quote"}
            continue
        # Keep the primary feed's precision, even when the XLS has rounded figures.
        name, zone = INDICES[code]
        fallback = primary.get("provider")=="hsi_report" or not primary.get("complete")
        closed = dict(date=day,close=bar["close"],change_pct=bar["change_pct"],complete=True,
                      provider="hsi_report",quote_date=day,as_of=end.isoformat()) if fallback else dict(primary)
        if not finite(closed.get("change_pct")):
            closed["change_pct"] = bar["change_pct"]
            closed["change_source"] = "hsi_report"
        closed.update(index_amount=bar["amount"],report_url=report_url(day))
        for key in ("high","low","previous_close"):
            closed.setdefault(key,bar[key])
        rows[day] = closed
        market[code] = dict(id=code,name=name,market=zone,provider="hsi_report" if fallback else "stock_api",
                            history=[rows[d] for d in sorted(rows)[-MAX_BARS:]])
        if (code!="HKAH" or entry.get("date")!=day or not entry.get("points") or
                entry.get("previous_close") and not matches(entry["previous_close"],bar["previous_close"])):
            continue
        stamp = bar.get("stamp")
        try:
            at = datetime.fromisoformat(stamp)
            last = datetime.fromisoformat(entry["points"][-1][0])
            if not end-timedelta(minutes=10)<=at<=end or at<last:
                continue
        except (TypeError,ValueError,IndexError):
            continue
        quote = {k:bar[k] for k in ("high","low","amount","previous_close","change_pct")}
        quote.update(price=bar["close"],quote_timestamp=stamp,quote_date=day,
                     provider="hsi_report",timestamp_quality="source_reported")
        ticks[code] = {**entry,"official_quote":quote}
    return market,ticks


def append_history(state, code, days, sources):
    if code not in CODES:
        return
    for day, rows in sorted(read_packet(state/CACHE).items()):
        if not isinstance(rows,dict) or code not in rows:
            continue
        try:
            if not session("HK",date.fromisoformat(day)) or not consistent(days,day,rows[code]):
                continue
        except (TypeError,ValueError):
            continue
        bar = days.setdefault(day,{})
        for k in ("close","change_pct","previous_close","high","low","amount"):
            if not finite(bar.get(k)):
                bar[k] = rows[code][k]
                sources["hsi_report"] = day


if __name__=="__main__":
    if sys.argv[1:] not in (["--archive"],["--latest"]):
        raise SystemExit("choose --latest or --archive")
    refresh(datetime.now(SESSIONS["HK"]),archive=sys.argv[1]=="--archive")
