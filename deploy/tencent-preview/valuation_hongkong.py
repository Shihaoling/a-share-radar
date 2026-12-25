"""Hong Kong close disclosures with separate index and whole-market turnover columns."""
from calendar import month_abbr
import csv
from datetime import date
from html import unescape
import json
import math
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from relay_quotes import publish
from research_valuation import read_packet
from valuation_international import HS, fetch

BASE = HS+"/api/wsit-hsi-ddoc-ea-public-website-proxy/v1/"
REPORTS = BASE+"product-data/pub/series/metadata/v2?data=dailyReport&seriesCode=hsi"
INDEX_NAMES = {"Hang Seng Index":"HSI","Hang Seng TECH Index":"HKTECH","Hang Seng Stock Connect China AH (H) Index":"HKAH"}
QUOTE_ROW = re.compile(r"^\s*\*?\s*(\d{1,5})\s+(.+?)\s+(HKD|CNY|RMB|USD)\s+\S+\s+\S+\s+\S+\s+([\d,]+)\s*$")
QUOTE_END = re.compile(r"^\s+(?:[-\d.]+)\s+(?:[-\d.]+)\s+(?:[-\d.]+)\s+([\d,]+)\s*$")
CURRENCIES = {"HKD":"港元","RMB":"元","CNY":"元","USD":"美元"}


def index_turnover(data, day):
    import xlrd
    book = xlrd.open_workbook(file_contents=data)
    tab = book.sheet_by_name("data")
    headers = [str(v).strip("* ") for v in tab.row_values(1)]
    fields = {key:headers.index(key) for key in ("Trade Date","Index","Index Currency","Index Turnover (Mn)")}
    items = {}
    for row in range(2,tab.nrows):
        cells = tab.row_values(row)
        name = cells[fields["Index"]]
        if name not in INDEX_NAMES or cells[fields["Index Currency"]] != "HKD" or str(cells[fields["Trade Date"]]) != day.replace("-",""):
            continue
        value = float(cells[fields["Index Turnover (Mn)"]]) * 1e6
        if math.isfinite(value) and value > 0:
            items[INDEX_NAMES[name]] = value
    return items


def daily_pe(data, day, *, dividend=False):
    lines = list(csv.reader(data.decode("utf-16").splitlines(),delimiter="\t"))
    header = lines[1]
    for values in lines[2:]:
        row = dict(zip(header,values))
        if (row.get("Index") == "Hang Seng Index 恒生指數" and row.get("Index Currency") == "HKD"
            and row.get("Trade Date") == day.replace("-","")):
            value = float(row["Dividend Yield (%)" if dividend else "PE Ratio (times)"])
            return value if math.isfinite(value) and (value>0 or dividend and value==0) else None
    return None


def hkex_quotes(raw, day, wanted):
    text = raw.decode("latin1")
    d = date.fromisoformat(day)
    if not re.search(r"DATE:\s+"+rf"0?{d.day} {month_abbr[d.month].upper()} {d.year}\b",text):
        return {}
    text = text.partition('name = "quotations"')[2].partition('name = "sales_all"')[0]
    if "SHARES TRADED/" not in text or "TURNOVER ($)" not in text:
        return {}
    lines = re.sub(r"</?(?:font|pre)(?: [^>]*)?>", "", text, flags=re.I).splitlines()
    stocks = {}
    for idx,line in enumerate(lines[:-1]):
        match = QUOTE_ROW.fullmatch(line)
        if not match:
            continue
        code = match[1].zfill(5)+".HK"
        if code not in wanted:
            continue
        tail = QUOTE_END.fullmatch(lines[idx+1])
        if tail and code not in stocks:
            stocks[code] = {"volume":int(match[4].replace(",","")),"amount":int(tail[1].replace(",","")),
                            "currency":CURRENCIES[match[3]], "name":unescape(match[2]).strip()}
    return stocks


def exchange_quotations(url):
    # Only the first quotations table is needed. Individual sales follow afterwards.
    with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0 (MarketResearch)"}),timeout=20) as response:
        body = bytearray()
        marker = b'name = "sales_all"'
        while len(body)<6_000_000:
            chunk = response.read(64000)
            if not chunk:
                break
            prev = len(body)
            body.extend(chunk)
            if body.find(marker,max(0,prev-len(marker))) >= 0:
                break
        return body


def collect(cache, today, wanted):
    path = cache / "hk-disclosures.json"
    saved = read_packet(path)
    if saved.get("date") == today and saved.get("stock_date") == today and saved.get("index") and today in saved.get("hsi_yields",{}):
        return
    try:
        packet = json.loads(fetch(REPORTS))
        reports = {r["reportType"]:r["reportDate"] for entry in packet if entry.get("seriesCode")=="hsi"
                   for r in entry.get("reportList",[])}
        latest = max((r for r in reports["ips"] if r["date"] <= today),key=lambda r:r["date"])
        day = latest["date"]
        if day<saved.get("date",""):
            return
        url = lambda resource: BASE+"content/gcs/download?"+urlencode({"resource":resource})
        if saved.get("date")==day:
            result = dict(saved)
        else:
            result = {"date":day, **{k:saved[k] for k in ("stock","stock_date","stock_source","stock_parser_version","hsi_yields") if k in saved}}
        if not result.get("index"):
            data = index_turnover(fetch(url(latest["url"])),day)
            if len(data)==3:
                result.update(index=data,index_source=url(latest["url"]))
        if not result.get("hsi_pe") or day not in result.get("hsi_yields",{}):
            entry = next((r for r in reports.get("idx",[]) if r["date"]==day),None)
            if entry:
                raw = fetch(url(entry["url"]))
                if pe:=daily_pe(raw,day):
                    result.update(hsi_pe=pe,hsi_pe_source=url(entry["url"]))
                if (value:=daily_pe(raw,day,dividend=True)) is not None:
                    history = {**result.get("hsi_yields",{}),day:value}
                    result["hsi_yields"] = dict(sorted(history.items())[-550:])
        if result.get("index") or result.get("hsi_pe"):
            publish(path,result)
        for stock_day in sorted({r["date"] for r in reports["ips"] if r["date"]<=day},reverse=True)[:3]:
            if stock_day<=result.get("stock_date","") and result.get("stock_parser_version")==2:
                break
            stock_url="https://www.hkex.com.hk/eng/stat/smstat/dayquot/d"+stock_day[2:].replace("-","")+"e.htm"
            try:
                stocks = hkex_quotes(exchange_quotations(stock_url),stock_day,wanted)
            except HTTPError as err:
                if err.code == 404:
                    continue
                raise
            if stocks:
                result.update(stock=stocks,stock_date=stock_day,stock_source=stock_url,stock_parser_version=2)
                publish(path,result)
                break
        print("HK disclosures",day,len(result.get("stock",{})),len(result.get("index",{})),flush=True)
    except Exception as error:
        print("HK disclosures",type(error).__name__,flush=True)
