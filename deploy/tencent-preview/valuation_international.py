"""Index-provider/benchmark-publisher disclosures when index_global supplies no P/E."""
from calendar import month_abbr
from datetime import date, datetime, timedelta
from html import unescape
from io import BytesIO
import json
import math
import re
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from global_indices import last_completed, session
import valuation_hk_monthly as hk_monthly
from relay_quotes import publish
from research_valuation import read_packet

HS = "https://www.hsi.com.hk"
SSGA = "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-"
URLS = {"HSI":HS+"/content/dam/wpb/hsil/index_operation/historical_pe/en_hk/hsi/hsi.xlsx",
        "HKTECH":HS+"/api/wsit-hsi-ddoc-ea-public-website-proxy/v1/content/gcs/download?resource=%2Fpublic-website%2Fwebapp%2Ffactsheets%2Fen-hk%2Fhstech.pdf",
        "HKAH":HS+"/api/wsit-hsi-ddoc-ea-public-website-proxy/v1/content/gcs/download?resource=%2Fpublic-website%2Fwebapp%2Ffactsheets%2Fen-hk%2Fchinaah.pdf",
        "SPX":SSGA+"sp-500-etf-trust-spy", "DJI":SSGA+"dow-jones-industrial-average-etf-trust-dia",
        "IXIC":"https://fundresearch.fidelity.com/mutual-funds/attribution-characteristics/315912709"}
FIDELITY_DATA = ("https://fundresearch.fidelity.com/mutual-funds/api/v1/investments/315912709/"
                 "attribution-characteristics?funduniverse=RETAIL&period=10YR&documentId=315912709")
BASIS = {"HSI":"恒生指数公司月末加权平均市盈率", "HKTECH":"恒生指数公司月报的 HSTECH 市盈率",
         "HKAH":"恒生指数公司月报的 HSCAHHI（H股子指数）市盈率",
         "SPX":"道富公布的标普500指数特征 · Price/Earnings", "DJI":"道富公布的道琼斯工业平均指数特征 · Price/Earnings",
         "IXIC":"富达估值特征表的 NASDAQ Composite 基准 · Price/Earnings Trailing"}
NUMBER = r"([0-9]+(?:\.[0-9]+)?)"
DAILY = {"SPX":"SPY", "DJI":"DIA"}


def hsi_workbook(data):
    with ZipFile(BytesIO(data)) as book:
        strings = ["".join(si.itertext()) for si in ElementTree.fromstring(book.read("xl/sharedStrings.xml"))]
        rows = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//{*}sheetData/{*}row")
    result, title, correct_column = {}, False, False
    for row in rows:
        cells = {}
        for c in row:
            value = c.findtext("{*}v")
            if value is not None:
                cells[re.sub(r"\d+", "", c.get("r",""))] = strings[int(value)] if c.get("t") == "s" else value
        if "WEIGHTED AVERAGE P/E RATIO" in cells.get("A","").upper():
            title = True
        if cells.get("B") == "Hang Seng Index":
            correct_column = True
        elif title and correct_column and cells.get("A","").isdigit() and cells.get("B"):
            day = date(1899,12,30) + timedelta(days=int(cells["A"]))
            result[day.isoformat()] = float(cells["B"])
    return result


def report_text(code, text, *, dividend=False):
    number = {"HKTECH":"HSTECH","HKAH":"HSCAHHI"}[code]
    block = text.partition("INDEX FUNDAMENTALS")[2].partition("CORRELATION")[0]
    if not all(token in block for token in ("Dividend Yield", "PE Ratio")):
        return {}
    value = re.search(r"\b"+number+r"\s+"+NUMBER+r"\s+"+NUMBER+r"\b",block)
    stamp = re.search(r"All data as at\s+(\d{1,2})\s+([A-Z][a-z]{2})\s+(\d{4})",text)
    if not value or not stamp:
        return {}
    day = date(int(stamp[3]),list(month_abbr).index(stamp[2]),int(stamp[1]))
    return {day.isoformat():float(value[1 if dividend else 2])}


def ssga_yield(raw):
    """Read the benchmark's indicated yield in the dated yields table, never the fund distribution."""
    html = unescape(raw.decode("utf-8"))
    block = re.search(r"<h2\b[^>]*>\s*Yields\b.*?</section>",html,re.I|re.S)
    if not block:
        return {}
    text = " ".join(re.sub("<[^>]+>"," ",block.group()).split())
    stamp = re.search(r"as of ([A-Z][a-z]{2}) (\d{1,2}) (\d{4})",text)
    value = re.search(r"Index Dividend Yield[^%]*?expressed as a percentage\.\s*"+NUMBER+r"\s*%",text,re.I)
    if not stamp or not value:
        return {}
    day = date(int(stamp[3]),list(month_abbr).index(stamp[1]),int(stamp[2]))
    return {day.isoformat():float(value[1])}


def ssga_index(code, data):
    body = unescape(data.decode("utf-8"))
    # Restrict search to the Index Characteristics table. Fund characteristics
    # and provisional FY1 earnings have distinct, non-comparable definitions.
    section = re.search(r"<h2\b[^>]*>\s*Index Characteristics\b.*?</section>",body,re.I|re.S)
    if not section:
        return {}
    section = " ".join(re.sub("<[^>]+>"," ",section.group()).split())
    stamp = re.search(r"as of ([A-Z][a-z]{2}) (\d{1,2}) (\d{4})",section)
    value = re.search(r"\bPrice/Earnings\s+"+NUMBER+r"\b",section)
    if not stamp or not value:
        return {}
    day = date(int(stamp[3]),list(month_abbr).index(stamp[1]),int(stamp[2]))
    return {day.isoformat():float(value[1])}


def _fidelity(raw):
    packet = json.loads(raw)
    if not isinstance(packet, dict):
        return None
    fund = packet.get("fundInformation")
    section = packet.get("valueCharacteristics")
    if not isinstance(fund, dict) or not isinstance(section, dict):
        return None
    identity = fund.get("subjectAreaData")
    if not isinstance(identity, dict) or identity.get("cusip") != "315912709":
        return None
    value = section.get("subjectAreaData")
    if str(section.get("showSection")).lower() == "false" or (
            "subjectAreaData" in section and value is None):
        # A disabled section is not an instruction to report the fund's own valuation.
        return {}
    if isinstance(value, dict) and value.get("equityCharBenchmarkName") == "NASDAQ Composite":
        return value
    return None


def parse(code, raw, *, dividend=False):
    if code == "IXIC":
        valuation = _fidelity(raw)
        if not valuation or not isinstance(valuation.get("equityCharacteristics"), list):
            return {}
        category = "Dividend Yield" if dividend else "Price/Earnings Trailing"
        values = [r.get("benchmarkValue") for r in valuation["equityCharacteristics"]
                  if isinstance(r, dict) and r.get("category") == category]
        if len(values) != 1 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",str(values[0])):
            return {}
        try:
            day = datetime.strptime(str(valuation.get("equityCharAsOf")), "%m/%d/%Y").date().isoformat()
        except ValueError:
            return {}
        return {day:float(values[0])}
    if code == "HSI":
        return {} if dividend else hsi_workbook(raw)
    if code in {"HKTECH","HKAH"}:
        from pypdf import PdfReader
        return report_text(code, PdfReader(BytesIO(raw)).pages[0].extract_text() or "", dividend=dividend)
    return ssga_yield(raw) if dividend else ssga_index(code,raw)


def fetch(url):
    headers = {"Accept":"application/json"} if url == FIDELITY_DATA else {"User-Agent":"Mozilla/5.0 (compatible; MarketResearch/1.0)"}
    with urlopen(Request(url, headers=headers),timeout=12) as response:
        data = response.read(4_000_001)
    if len(data)>4_000_000:
        raise ValueError("unexpected file size")
    return data


def _valid(code, rows, field, cutoff):
    if not isinstance(rows, dict):
        return {}
    verified = {}
    for day, value in rows.items():
        if (not isinstance(day,str) or not "2000-01-01" <= day <= cutoff
                or type(value) not in (float,int) or not math.isfinite(value)
                or value < 0 or (field == "points" and not value)):
            continue
        try:
            stamp = date.fromisoformat(day)
        except ValueError:
            continue
        if stamp.isoformat() == day and (code not in DAILY or session("US", stamp)):
            verified[day] = value
    return verified


def _disclosures(code, raw, cutoff):
    if code in DAILY:
        title = re.search(r"<title\b[^>]*>\s*([A-Z]+)\s*:", raw.decode("utf-8"), re.I)
        if not title or title[1].upper() != DAILY[code]:
            return "unrecognized", {}, {}
    if code == "IXIC" and _fidelity(raw) == {}:
        return "not_disclosed", {}, {}
    values = {}
    for field in ("points", "yields"):
        try:
            values[field] = _valid(code, parse(code,raw,dividend=field=="yields"),field,cutoff)
        except (KeyError, ValueError, TypeError, OverflowError):
            values[field] = {}
    pe, dy = values["points"], values["yields"]
    if not pe and not dy:
        status = "unrecognized"
    elif not pe or (not dy and code != "HSI"):
        status = "partial"
    elif code in DAILY and min(max(pe),max(dy)) < cutoff:
        status = "pending_close"
    else:
        status = "reported"
    return status, pe, dy


def collect(cache, today, *, read=fetch, now=None, codes=None):
    # The 07:14 check can precede publication of the US close. Allow later
    # scheduled runs to look again only for fields still waiting on that close.
    if now is not None and (now.tzinfo is None or now.date().isoformat()!=today):
        raise ValueError("expected a dated local collection time")
    checked = now.isoformat(timespec="seconds") if now else None
    slot = today + ("-pm" if now and now.hour >= 18 else "-am")
    for code,url in URLS.items():
        if codes is not None and code not in codes:
            continue
        path = cache / f"disclosed-{code}.json"
        old = read_packet(path)
        if old.get("code") != code or old.get("source_url") != url:
            old = {}
        us = code in DAILY or code == "IXIC"
        cutoff = last_completed("US", now).date().isoformat() if now and code in DAILY else today
        points = _valid(code, old.get("points"), "points", cutoff)
        yields = _valid(code, old.get("yields"), "yields", cutoff)
        receipt = cache / f"check-{code}.json"
        prior = read_packet(receipt) if us else {}
        if us and prior.get("code")==code and prior.get("cutoff")==cutoff and (
                prior.get("slot")==slot or (code not in DAILY and prior.get("day")==today)):
            continue
        if old.get("checked_on")==today and old.get("yield_checked") and (
                not us or (code in DAILY and cutoff in points and cutoff in yields and prior.get("day")==today)):
            continue
        try:
            raw = read(FIDELITY_DATA if code == "IXIC" else url)
        except Exception:
            status = "fetch_failed"
        else:
            try:
                status, obs, income = _disclosures(code,raw,cutoff)
            except Exception:
                status, obs, income = "unrecognized", {}, {}
            if obs or income:
                limit = 800 if code in DAILY else 550
                pe = dict(sorted({**points, **obs}.items())[-limit:])
                dy = dict(sorted({**yields, **income}.items())[-limit:])
                try:
                    publish(path, {"code":code,"source_url":url,"checked_on":today,"points":pe,
                                   "yields":dy,"yield_checked":True})
                    points, yields = pe, dy
                except OSError:
                    status = "write_failed"
        print("external valuation",code,status,max(points,default="-"),max(yields,default="-"),flush=True)
        if us:
            try:
                publish(receipt, {"code":code, "slot":slot, "day":today, "checked_at":checked, "cutoff":cutoff,
                                  "status":status, "pe_date":max(points,default=None),
                                  "yield_date":max(yields,default=None)})
            except OSError:
                print("external valuation receipt unavailable",code,flush=True)


def monthly_last(points):
    months = {}
    for item in sorted(points,key=lambda p:p["date"]):
        months[item["date"][:7]] = item
    return list(months.values())


def series(cache, code, field="points"):
    packet = read_packet(cache / f"disclosed-{code}.json")
    if packet.get("code") != code or packet.get("source_url") != URLS.get(code):
        packet = {}
    rows = _valid(code, packet.get(field), field, str(packet.get("checked_on") or "9999-12-31"))
    if code in DAILY:
        return [{"date":day, "value":value} for day,value in sorted(rows.items())[-800:]]
    # Prefer the current dedicated factsheet on an overlap. Keep the
    # month-specific source when both files report the same rounded value.
    history = hk_monthly.observations(cache,code,field)
    for day,value in rows.items():
        item = {"date":day,"value":value}
        source = history.get(day)
        if source and abs(source["value"]-value)<=.0051:
            item["source_url"] = source["source_url"]
        history[day] = item
    months = monthly_last(history.values())
    return months if code in hk_monthly.NAMES else months[-36:]


def comparison_dates(points):
    """At most one observation per earlier month, even if the chart is daily."""
    if not points:
        return set()
    latest = points[-1]["date"][:7]
    months = {p["date"][:7]:p["date"] for p in points if p["date"][:7]<latest}
    return set(list(months.values())[-13:])
