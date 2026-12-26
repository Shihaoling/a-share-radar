"""Slow, bounded reads of public disclosure tables. No cookies or user-provided URLs."""
from datetime import date, timedelta
import json
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from relay_quotes import publish

EM = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HK = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
SZ = "https://www.szse.cn/api/report/ShowReport/data"
SH = "https://query.sse.com.cn/commonQuery.do"
SH_SITE = "https://www.sse.com.cn/regulation/supervision/change/"
EM_SITE = "https://data.eastmoney.com/executive/gdzjc.html"
HK_SITE = "https://emweb.securities.eastmoney.com/PC_HKF10/pages/home/index.html"
SZ_SITE = "https://www.szse.cn/disclosure/supervision/change/index.html"
# Keep the original field names in private data to make unit and date checks auditable.
FEEDS = {
    "em": ("RPT_SHARE_HOLDER_INCREASE", "NOTICE_DATE", "SECURITY_CODE,HOLDER_NAME,START_DATE,END_DATE,NOTICE_DATE,CHANGE_NUM_SYMBOL,DIRECTION,MARKET,TRADE_AVERAGE_PRICE"),
    "hk": ("RPT_HKF10_EQUITYCHG_HOLDER", "REPORT_DATE", "SECUCODE,REPORT_DATE,NOTICE_DATE,HOLDER_CODE,HOLDER_NAME,TOTAL_SHARES,TOTAL_SHARES_RATIO,DIRECT_SHARES,SHARES_TYPE,EQUITY_TYPE,HOLD_IDENTITY"),
    "di": ("RPT_HKF10_SH_EQUITYCHG", "EVENT_DATE", "SECUCODE,POSITION_TYPE,EVENT_DATE,HOLDER_NAME,CHANGE_SHARES,ACT,HOLDER_TYPE,EXCHANGE_AVERAGE_PRICE,AFTER_HOLD_SHARES,AFTER_HOLD_RATIO"),
}


def read(path):
    try:
        packet = json.loads(path.read_bytes())
        return packet if isinstance(packet, dict) else {}
    except (OSError, ValueError):
        return {}


def fetch(url, params, referer):
    with urlopen(Request(url + "?" + urlencode(params), headers={
            "Referer": referer, "Accept": "application/json", "User-Agent": "Mozilla/5.0 (compatible; Guanlan/1.0)"}),
            timeout=16) as response:
        body = response.read(2_500_001)
        if len(body) > 2_500_000:
            raise ValueError("oversized disclosures")
        return json.loads(body)


def public_rows(key, start, end, get=fetch, pause=time.sleep, *, notice=False):
    report, field, columns = FEEDS[key]
    if notice:
        field = "NOTICE_DATE"
    fields = columns.split(",")
    where = f"({field}>='{start}')({field}<='{end}')"
    if key == "di":
        where += '(POSITION_TYPE="L")'
    order = {"hk": "SECUCODE,HOLDER_CODE", "di": "SECUCODE,AFTER_HOLD_SHARES", "em": "SECURITY_CODE,END_DATE"}[key]
    params = {"reportName": report, "columns": columns, "client": "WEB" if key == "em" else "PC",
              "source": "WEB" if key == "em" else "F10", "pageSize": 500, "filter": where,
              "sortColumns": field + "," + order, "sortTypes": "-1,1,1"}
    signatures, results, count = set(), [], None
    for i in range(1, 181):
        if i > 1:
            pause(1.5)
        payload = get(EM if key == "em" else HK, dict(params, pageNumber=i), EM_SITE if key == "em" else HK_SITE)
        page = payload.get("result") if isinstance(payload, dict) else None
        if not page or not isinstance(page.get("data"), list):
            if payload and isinstance(payload, dict) and payload.get("code") == 9201 and not results:
                return []
            raise ValueError("missing public page")
        if count is None:
            count = page.get("count")
        rows = page["data"]
        if (type(count) is not int or count != page.get("count") or len(results) + len(rows) > count
                or (count and not rows)):
            raise ValueError("unstable public result")
        signature = hash(json.dumps(rows, sort_keys=True))
        if signature in signatures:
            raise ValueError("repeated public page")
        signatures.add(signature)
        for item in rows:
            if not isinstance(item, dict) or not start <= str(item.get(field))[:10] <= end or not item.get("HOLDER_NAME"):
                raise ValueError("invalid disclosure range or columns")
            results.append({k:item.get(k) for k in fields})
        if len(results) == count:
            return results
    raise ValueError("public disclosure page limit")


def shanghai_rows(start, end, get=fetch, pause=time.sleep):
    """Exchange-reported insider transactions. Unit is one share. Exclude incentives later."""
    records, signatures, total = [], set(), None
    for i in range(1,51):
        if i>1:
            pause(1.8)
        page = get(SH, {"isPagination":"true", "sqlId":"COMMON_SSE_XXPL_CXJL_SSGSGFBDQK_S",
                        "COMPANY_CODE":"", "NAME":"", "BEGIN_DATE":start, "END_DATE":end, "BOARDTYPE":"",
                        "pageHelp.pageSize":100, "pageHelp.pageNo":i, "pageHelp.beginPage":i,
                        "pageHelp.cacheSize":1, "pageHelp.endPage":i}, SH_SITE)
        meta = page.get("pageHelp") or {}
        if total is None:
            total = meta.get("total")
        if not isinstance(total,int) or total!=meta.get("total") or meta.get("pageNo")!=i:
            raise ValueError("unstable Shanghai disclosure set")
        rows = page.get("result") or []
        signature = hash(json.dumps(rows, sort_keys=True))
        if signature in signatures or any(not row.get("CHANGE_DATE") or not row.get("COMPANY_CODE") for row in rows):
            raise ValueError("invalid Shanghai disclosure page")
        signatures.add(signature)
        records.extend(rows)
        if len(records)==total:
            return records
        if not rows:
            break
    raise ValueError("incomplete Shanghai disclosure set")


def shenzhen_rows(start, get=fetch, pause=time.sleep, cap=12):
    """The exchange reports 10k shares, not shares, and only covered insiders."""
    records, pages = [], set()
    for number in range(1, cap + 1):
        if number > 1:
            pause(1.8)
        data = get(SZ, {"SHOWTYPE": "JSON", "CATALOGID": "1801_cxda", "TABKEY": "tab1", "PAGENO": number}, SZ_SITE)
        if (not isinstance(data, list) or not data or data[0]["metadata"]["pageno"] != number
                or not data[0]["data"]):
            raise ValueError("Shenzhen page mismatch")
        rows = data[0]["data"]
        if any(not r.get("jyrq") or not r.get("zqdm") for r in rows):
            raise ValueError("Shenzhen fields missing")
        sig = hash(json.dumps(rows, sort_keys=True))
        if sig in pages:
            raise ValueError("Shenzhen repeated page")
        pages.add(sig)
        records.extend(r for r in rows if r["jyrq"] >= start)
        if min(r["jyrq"] for r in rows) < start or number == data[0]["metadata"]["pagecount"]:
            break
    return records


def refresh_public(path, key, now, *, backfill=False):
    """A failure never changes the timestamp or empties the last completed snapshot."""
    old = read(path)
    today = now.date()
    checked = old.get("checked", "")
    end = today.isoformat()
    initial = not old.get("rows")
    if key == "hk":
        # Semiannual/annual reports, including issuers whose fiscal year doesn't end in December.
        # Refresh only new notices on normal days. Run a full, paginated reconciliation monthly.
        full = initial or old.get("month") != end[:7]
        if not full and checked == end:
            return old
        start = (today - timedelta(days=375)).isoformat()
        if full:
            records = public_rows(key, start, end)
            if len(records) < max(1000, len(old.get("rows", ())) * 0.65):
                raise ValueError("incomplete HK shareholder universe")
        else:
            since = (date.fromisoformat(checked) - timedelta(days=3)).isoformat()
            records = public_rows(key, since, end, notice=True)
            replaced = {(x["SECUCODE"], x["REPORT_DATE"]) for x in records}
            records.extend(x for x in old["rows"] if x["REPORT_DATE"][:10] >= start and
                           (x["SECUCODE"], x["REPORT_DATE"]) not in replaced)
        packet = {"checked": end, "month": end[:7], "rows": records}
    else:
        earliest = (today - timedelta(days=120)).isoformat()
        floor = min(checked or end, end)
        days = 14 if key == "di" else 5
        start = earliest if initial or backfill else max(earliest, (date.fromisoformat(floor)-timedelta(days=days)).isoformat())
        if key == "sh":
            current = shanghai_rows(start, end)
            if not current and any(x["FORM_DATE"]>=start for x in old.get("rows",())):
                raise ValueError("unexpected empty Shanghai page")
            # Different table releases may select by trade date or by filing date.
            ids = {(x["COMPANY_CODE"],x["NAME"],x["CHANGE_DATE"],x["CHANGE_REASON"]) for x in current}
            records = current + [x for x in old.get("rows",()) if x["CHANGE_DATE"]>=earliest and
                                 (x["COMPANY_CODE"],x["NAME"],x["CHANGE_DATE"],x["CHANGE_REASON"]) not in ids]
        elif key == "sz":
            # Overlap pages on each pass. Do not discard earlier exchange records beyond this bounded read.
            current = shenzhen_rows(start, cap=120 if initial or backfill else 12)
            ids = {(x["zqdm"], x.get("gdxm"), x["jyrq"], x.get("bdyy")) for x in current}
            records = current + [x for x in old.get("rows", ()) if x["jyrq"] >= earliest and
                                 (x["zqdm"], x.get("gdxm"), x["jyrq"], x.get("bdyy")) not in ids]
        else:
            records = public_rows(key, start, end)
            field = FEEDS[key][1]
            if not records and any(r[field][:10] >= start for r in old.get("rows", ())):
                raise ValueError("unexpected empty refresh")
            records.extend(x for x in old.get("rows", ()) if earliest <= x[field][:10] < start)
        packet = {"checked": end, "rows": records}
    publish(path, packet)
    return packet
