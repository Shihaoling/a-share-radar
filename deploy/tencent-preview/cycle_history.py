"""Capped reads of locally collected long series. No API or collection on GET."""
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3
import zlib

from closing_universe import daily_group, official_close
from global_indices import CALENDAR_YEARS, INDICES, session
from pipeline.calendar import is_trading_day
from relay_common import STATE

START = "2015-01-01"
ARCHIVE = STATE / "asset-research" / "cycles"
DATABASE = ARCHIVE / "cycles.sqlite3"
ROUTE = re.compile(r"/data/cycles/(stock|sector|index|fund|market)/([A-Z]{2,8}|\d{5,6}R?\.(?:SH|SZ|BJ|OF|TI|SI|HK|NQ))\.json")
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS parts (
    symbol TEXT, feed TEXT, batch INTEGER, body BLOB NOT NULL,
    PRIMARY KEY(symbol,feed,batch)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pending (
    feed TEXT, tag TEXT, created INTEGER NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY(feed,tag)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS receipts (
    tag TEXT PRIMARY KEY, updated INTEGER, retry INTEGER, count INTEGER, status TEXT
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS market (
    day TEXT, feed TEXT, body TEXT NOT NULL, PRIMARY KEY(day,feed)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS metadata (
    name TEXT PRIMARY KEY, value INTEGER NOT NULL
) WITHOUT ROWID;
"""
# A share or index has a currency-denominated close or points. Volume uses
# shares (ETF units for funds), turnover uses whole currency units. Market cap
# uses 100 million, matching the public valuation charts. No adjusted prices.
COLUMNS = ("close", "change_pct", "volume", "amount", "pe_ttm", "pe", "pb", "ps_ttm",
           "dv_ttm", "market_cap", "turnover_rate", "float_mv", "unit_nav", "accum_nav",
           "open", "high", "low", "previous_close", "net_asset", "premium_pct")
CHANNELS = {
    "stock": ("daily_basic", "stock_valuation", "daily"),
    "index": ("index_dailybasic", "index_tencent_gap", "index_csi_gap", "index_cni_gap", "index_daily", "index_global"),
    "sector": ("index_dailybasic", "index_csi_gap", "index_cni_gap", "index_csi_alias", "index_daily", "sw_daily", "ths_daily"),
    "fund": ("fund_nav", "fund_daily"),
}
FIELDS = {
    "stock_valuation": ("pe_ttm","pb","ps_ttm","dv_ttm","market_cap","turnover_rate"),
    "daily_basic": ("close","pe_ttm","pb","ps_ttm","dv_ttm","market_cap","turnover_rate","float_mv"),
    "daily": ("close","change_pct","volume","amount","open","high","low","previous_close"),
    "index_dailybasic": ("pe_ttm","pe","pb","market_cap","turnover_rate","float_mv"),
    "index_cni_gap": ("close","change_pct","volume","amount","open","high","low","previous_close"),
    "index_csi_gap": ("close","change_pct","volume","amount","open","high","low","previous_close"),
    "index_csi_alias": ("close","change_pct","volume","amount","open","high","low","previous_close"),
    "index_tencent_gap": ("close","change_pct","volume","amount","open","high","low","previous_close"),
    "index_daily": ("close","change_pct","volume","amount","open","high","low","previous_close"),
    "index_global": ("close","change_pct","amount","open","high","low","previous_close"),
    "sw_daily": ("close","change_pct","volume","amount","pe","pb","market_cap","float_mv","open","high","low"),
    "ths_daily": ("close","change_pct","volume","turnover_rate","market_cap","float_mv","open","high","low","previous_close"),
    "fund_nav": ("unit_nav","accum_nav","net_asset"),
    "fund_daily": ("close","change_pct","volume","amount","open","high","low","previous_close"),
}
HK_FIELDS = ("close","previous_close","open","high","low","volume","amount")
# Aggregate market levels are denominated in yuan as in market-fundamentals.
MARKET_FIELDS = ("trading_amount", "trading_volume", "financing_balance", "financing_pct",
                 "market_cap", "pe_ttm", "dividend_yield", "float_market_cap",
                 "financing_float_pct", "pb", "below_book_pct", "advancing_pct",
                 "individual_amount", "individual_volume")


def compact(data):
    return json.dumps(data,separators=(",",":"),allow_nan=False,ensure_ascii=False)


def pack(data):
    return zlib.compress(compact(data).encode(), 2)


def unpack(blob):
    return json.loads(zlib.decompress(blob))


@lru_cache(maxsize=24000)
def valid_date(value, market="CN"):
    if not isinstance(value, str):
        return False
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return False
    if day.isoformat() != value or value < START:
        return False
    if market == "NAV":
        return True
    return bool(session(market, day)) if market != "CN" else is_trading_day(day) is True


@lru_cache(maxsize=72)
def known_sessions(market, year):
    # Overseas sessions are known only in years verified against the
    # exchange calendar. Weekdays outside that interval are not evidence.
    if market in CALENDAR_YEARS and year not in CALENDAR_YEARS[market]:
        return ()
    start=date(year,1,1)
    return tuple(d for d in ((start+timedelta(days=i)).isoformat()
                             for i in range((date(year+1,1,1)-start).days))
                 if valid_date(d,market))


def missing_sessions(code, rows):
    if len(rows)<2 or code.endswith(".OF"):
        return []
    market="HK" if code.endswith(".HK") else INDICES.get(code,("","CN"))[1]
    first,end=rows[0][0],rows[-1][0]
    covered={r[0] for r in rows}
    return [d for year in range(int(first[:4]),int(end[:4])+1)
            for d in known_sessions(market,year) if first<d<end and d not in covered]


def read_series(db, kind, code, *, feeds=None):
    days = defaultdict(dict)
    sources = {}
    market = INDICES[code][1] if code in INDICES else None
    raw_basic=set()
    for feed in CHANNELS.get(kind, ()):
        if feeds is not None and feed not in feeds:
            continue
        cols = FIELDS[feed]
        last = None
        for (blob,) in db.execute("SELECT body FROM parts WHERE symbol=? AND feed=? ORDER BY batch", (code,feed)):
            for row in unpack(blob):
                d = row[0]
                # Older snapshots may contain a repetition of the previous
                # close on a holiday. Retain the receipt but exclude the row.
                if market and not valid_date(d, market):
                    continue
                if feed=="daily_basic":
                    raw_basic.add(d)
                elif feed=="stock_valuation":
                    if d in raw_basic:
                        continue
                    # A corrected local snapshot replaces all its earlier fields.
                    days[d].clear()
                days[d].update({k:v for k,v in zip(cols,row[1:]) if v is not None})
                if not last or d > last:
                    last = d
        if last:
            sources[feed] = last
    return days, sources


# The CSI 300 and CSI 500 methodologies explicitly list both SSE / SZSE
# publication codes for each benchmark. Never infer another symbol by suffix.
CSI_ALIASES = {"399300.SZ":"000300.SH","399905.SZ":"000905.SH"}


def supplement_dual(code, days, peer):
    """Only fill a missing record. Verify each field (including scale)
    on both sides, since past market-cap and ratio publications can differ.
    """
    if code not in CSI_ALIASES:
        return {}
    shared = sorted(days.keys() & peer.keys())
    extra = defaultdict(list)
    if len(shared)<61:
        return {}
    fields = FIELDS["index_dailybasic"]
    for pos,day in enumerate(shared):
        own,other = days[day],peer[day]
        if (any(k in own for k in fields) or not any(k in other for k in fields)
                or not all(finite(own.get(k)) and own[k]==other.get(k) for k in
                           ("close","previous_close","volume","amount"))):
            continue
        before = shared[max(0,pos-60):pos]
        after = shared[pos+1:pos+61]
        for k in fields:
            if not finite(other.get(k)):
                continue
            left = [d for d in before if k in days[d] and k in peer[d]][-30:]
            right = [d for d in after if k in days[d] and k in peer[d]][:30]
            if len(left)<30 or len(right)<30 or any(days[d][k]!=peer[d][k] for d in left+right):
                continue
            own[k] = other[k]
            extra[k].append(day)
    return dict(extra)


def hongkong(db, code, *, limit=6000):
    days = {}
    sources = {}
    for day, close, prior, opening, high, low, volume, amount, feed in db.execute(
            """SELECT day,close,previous,opening,high,low,volume,amount,source FROM prices
               WHERE code=? ORDER BY day DESC LIMIT ?""", (code,limit)):
        if not valid_date(day, "HK"):
            continue
        fields = dict(zip(HK_FIELDS,(close,prior,opening,high,low,volume,amount)))
        if prior and close:
            fields["change_pct"] = round((close/prior-1)*100,6)
        days[day] = {k:v for k,v in fields.items() if v is not None}
        sources.setdefault(feed, day)
    return days, sources


def read_market(db):
    days = defaultdict(dict)
    sources = {}
    for day, feed, body in db.execute("SELECT day,feed,body FROM market ORDER BY day,feed"):
        if feed=="szse_overview":
            # Never let the rounded exchange copy overwrite the primary.
            # The SQL ordering puts sz_daily_info first.
            if "sz_amount" in days[day] or "sz_market_cap" in days[day]:
                continue
        days[day].update(json.loads(body))
        sources[feed] = day
    for day,row in days.items():
        # The two markets' exchange sheets cover trading including special
        # transactions. Reject incomplete sections rather than treating them as 0.
        if row.get("sh_market_cap") and row.get("sz_market_cap"):
            bj = 0 if day < "2021-11-15" else row.get("bj_market_cap")
            if bj:
                row["market_cap"] = row["sh_market_cap"] + row["sz_market_cap"] + bj
            elif day < "2021-11-15":
                row["market_cap"] = row["sh_market_cap"] + row["sz_market_cap"]
        for suffix in ("amount", "volume"):
            if row.get("sh_"+suffix) and row.get("sz_"+suffix):
                row["trading_"+suffix] = row["sh_"+suffix]+row["sz_"+suffix]
        if row.get("financing_balance"):
            for cap, pct in (("market_cap","financing_pct"), ("float_market_cap","financing_float_pct")):
                if row.get(cap):
                    row[pct] = round(row["financing_balance"]/row[cap]*100, 8)
        # Require a common population for the breadth series.
        if row.get("sh_count") == row.get("daily_sh") and row.get("sz_count") == row.get("daily_sz"):
            if row.get("advances") is not None and row.get("daily_sh") and row.get("daily_sz"):
                row["advancing_pct"] = round(row["advances"]*100/(row["daily_sh"]+row["daily_sz"]),6)
            # An exchange total and the sum of individual trades differ
            # (e.g. block trades). Never splice one series into the other.
            for suffix in ("amount","volume"):
                if row.get("daily_"+suffix):
                    row["individual_"+suffix] = row["daily_"+suffix]
    return days, sources


def sqlite_read(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True, timeout=.6)


def finite(x):
    return type(x) in (int,float) and math.isfinite(x)


def append_research(path,kind,code,days,sources):
    """Reuse raw local closes without copying other estimates or references.
    An archive close always wins if a more recent cache would contradict it.
    """
    if not path.is_file():
        return
    group=daily_group(kind,code)
    if not group:
        return
    newest=None
    try:
        with closing(sqlite_read(path)) as db:
            for day,close,prior,pct,origin in db.execute("""
                SELECT day,close,pre_close,pct_chg,source FROM bars
                WHERE kind=? AND code=? AND day>=? ORDER BY day DESC LIMIT 6000""",(kind,code,START)):
                if not official_close(group,code,close,origin):
                    continue
                if not valid_date(day):
                    continue
                row=days.setdefault(day,{})
                if "close" in row and abs(row["close"]-close)>.000001:
                    continue
                old=len(row)
                row.setdefault("close",close)
                if finite(prior) and prior>0:
                    row.setdefault("previous_close",prior)
                if finite(pct) and (not row.get("previous_close") or
                                    abs((close/row["previous_close"]-1)*100-pct)<.12):
                    row.setdefault("change_pct",pct)
                if len(row)>old and newest is None:
                    newest=day
    except sqlite3.Error:
        # An unrelated research refresh cannot take down the archive.
        pass
    if newest:
        sources["local_closes"]=newest


def append_sector_history(path,code,days,sources):
    """Keep the primary archive and local closes ahead of the separate issuer file."""
    if not code.endswith((".SZ",".SH")) or not path.is_file():
        return
    feed="index_cni_history" if code.endswith(".SZ") else "index_csi_history"
    with closing(sqlite_read(path)) as db:
        blob=db.execute("SELECT body FROM parts WHERE symbol=? AND feed=? ORDER BY batch DESC LIMIT 1",
                        (code,feed)).fetchone()
    if not blob:
        return
    included={}
    tolerance=.0011 if feed=="index_cni_history" else .0051
    for d,*point in unpack(blob[0]):
        current=days.setdefault(d,{})
        price=current.get("close")
        if price is not None and abs(price-point[0])>tolerance:
            continue
        for key,value in zip(FIELDS["index_daily"],point):
            if value is None or key in current:
                continue
            if price and ((key=="high" and price>value) or (key=="low" and price<value)):
                continue
            current[key]=value
            included.setdefault(key,[]).append(d)
    if not included:
        return
    sources[feed]=max(ds[-1] for ds in included.values())
    return {key:[ds[0],ds[-1]] for key,ds in included.items()}


def append_overview(path, days, sources):
    """Merge day-aligned final observations only. Never use today's flash
    estimate or combine a per-stock sum with exchange trading totals.
    """
    try:
        raw=json.loads(path.read_bytes())
    except (OSError,ValueError):
        return
    if not isinstance(raw,dict) or not isinstance(raw.get("history"),list):
        return
    through=raw.get("as_of")
    if not valid_date(through):
        return
    keys=tuple(k for k in MARKET_FIELDS if not k.startswith(("trading_","individual_")))
    for bar in raw["history"]:
        if not isinstance(bar,dict) or not valid_date(bar.get("date")) or bar["date"]>through:
            continue
        d=bar["date"]
        values={k:bar[k] for k in keys if finite(bar.get(k))}
        if bar.get("amount_source")=="daily.amount+ah_amount.v1" and finite(bar.get("trading_amount")):
            values["individual_amount"]=bar["trading_amount"]
        if str(bar.get("volume_basis","")).startswith("逐股") and finite(bar.get("trading_volume")):
            values["individual_volume"]=bar["trading_volume"]
        if values:
            # Keep the audited recent values together as a group.
            days.setdefault(d,{}).update(values)
            sources["market_fundamentals"]=max(d,sources.get("market_fundamentals",""))


@lru_cache(maxsize=1)
def fund_closes(path, version):
    """Parse a published 40-day snapshot at most once per file version."""
    raw = json.loads(path.read_bytes())
    if (not isinstance(raw,dict) or raw.get("schema_version")!=1 or raw.get("provider")!="stock_api"
            or not isinstance(raw.get("days"),list)):
        return ()
    through = str(raw.get("generated_at") or "")[:10]
    return tuple((r["date"],r["close"]) for r in raw["days"][-40:] if isinstance(r,dict) and
                 isinstance(r.get("date"),str) and valid_date(r["date"]) and r["date"]<=through
                 and isinstance(r.get("close"),dict))


def append_fund_closes(state,code,days,sources):
    path = state/"request-usage/public-fund-history.json"
    try:
        stat = path.stat()
        if stat.st_size>6_000_000:
            return
        rows = fund_closes(path,(stat.st_mtime_ns,stat.st_size,stat.st_ino))
    except (OSError,ValueError):
        return
    for day,closes in rows:
        value = closes.get(code)
        if not finite(value) or not 0<value<1e7:
            continue
        item = days.setdefault(day,{})
        if item.get("close") is None:
            item["close"] = value
            sources["published_fund_daily"] = max(day,sources.get("published_fund_daily",""))


def disclosed_metrics(state, code, *, chart=False):
    """Join sparse international disclosures separately from daily closes.

    Do not fill a whole month with a month-end P/E or mark intervening
    sessions as missing. A gap between two monthly reports is explicit.
    """
    if code not in INDICES:
        return []
    try:
        path = state/"quote-output/valuation-history/index"/(code+".json")
        if path.stat().st_size>1_000_000:
            return []
        data = json.loads(path.read_bytes())
    except (OSError,ValueError):
        return []
    if (not isinstance(data,dict) or data.get("kind")!="index" or data.get("code")!=code
            or not isinstance(data.get("metrics"),list)):
        return []
    hk = INDICES[code][1]=="HK"
    result = []
    for metric in data["metrics"][:16]:
        if not isinstance(metric,dict):
            continue
        key = metric.get("key")
        if key not in ("pe","disclosed_yield") or not isinstance(metric.get("points"),list):
            continue
        unit = "倍" if key=="pe" else "%"
        if metric.get("unit")!=unit:
            continue
        series = {}
        daily = code == "HSI" and key in ("pe","disclosed_yield")
        for item in metric["points"][-5000 if daily else -1200:]:
            if not isinstance(item,dict) or not finite(item.get("value")):
                continue
            day = item.get("date")
            if not isinstance(day,str) or not valid_date(day,"HK" if hk else "NAV"):
                continue
            row = dict(date=day,value=item["value"])
            url = item.get("source_url")
            if hk and isinstance(url,str) and re.fullmatch(
                    r"https://www\.hsi\.com\.hk/content/dam/wpb/hsil/en_hk/monthly_roundup/content/"
                    r"[0-9]{8}T[0-9]{6}\.pdf#page=[1-9][0-9]?",url):
                row["source_url"] = url
            elif code=="HSI" and isinstance(url,str):
                from valuation_hk_monthly import book_link
                from hsi_daily_pe import report_url
                if url==book_link(int(day[:4])) or (daily and url==report_url(day)):
                    row["source_url"]=url
            series[day] = row
        if not series:
            continue
        if hk:
            start, stop = min(series),max(series)
            present = {d[:7] for d in series}
            for year in range(int(start[:4]),int(stop[:4])+1):
                ends = {d[:7]:d for d in known_sessions("HK",year)}
                for month,d in ends.items():
                    if start<d<stop and month not in present:
                        series[d] = dict(date=d,value=None,missing=True)
        label = "市盈率" if key=="pe" else "股息率"
        note = str(metric.get("basis") or "")[:220]
        if hk and not daily:
            note = "按月取最后一笔已披露值。"+note
        if code=="HSI" and any(r.get("source_url","").startswith("https://www.hkex.com.hk/") for r in series.values()):
            note=note.rstrip("。")+"。2015 年至 2019 年 3 月的月末值来自港交所统计年鉴。"
        item = dict(key=key,label=label,unit=unit,basis=note,points=[series[d] for d in sorted(series)])
        if daily and chart and isinstance(metric.get("estimates"),list):
            # Keep chart-only numbers away from benchmark and ranking consumers.
            item["estimates"] = [r for r in metric["estimates"][-5000:] if isinstance(r,list) and len(r)==3
                and valid_date(r[0],"HK") and finite(r[1]) and r[1]>0 and isinstance(r[2],str)
                and r[2]<r[0] and (r[2]=="2014-12-31" or finite(series.get(r[2],{}).get("value")))
                and not finite(series.get(r[0],{}).get("value"))]
        result.append(item)
    return result


@lru_cache(maxsize=1)
def boundaries(path,version):
    # Listing dates and current benchmarks use the same security master.
    data=json.loads(path.read_bytes())
    if isinstance(data,dict) and data.get("schema")==1 and isinstance(data.get("dates"),dict):
        return data
    return {}


def fund_master(state):
    path=state/"request-usage/market-fund-dates.json"
    try:
        stat=path.stat()
        if stat.st_size<=6_000_000:
            return boundaries(path,(stat.st_mtime_ns,stat.st_ino,stat.st_size))
    except (OSError,ValueError,UnicodeError):
        pass
    return {}


def share_boundaries(state,code):
    pair=fund_master(state).get("dates",{}).get(code)
    if not (isinstance(pair,list) and len(pair)==2 and all(isinstance(s,str) for s in pair)):
        return "", ""
    return tuple(pair)


def restrict_share_dates(state,code,days,sources):
    found,listed=share_boundaries(state,code)
    for d in tuple(days):
        if found and d<found:
            del days[d]
        elif listed and d<listed:
            # An exchange fund can publish a real NAV while it is awaiting listing.
            days[d]={k:v for k,v in days[d].items() if k in FIELDS["fund_nav"]}
            if not days[d]:
                del days[d]
    for k,d in tuple(sources.items()):
        if d<found or (k!="fund_nav" and d<listed):
            del sources[k]


# Some published dates precede live launch. Keep the start of the reference
# series independent of fund inception and of the fund's holding period.
LAUNCH = {"HKTECH":"2020-07-27","000510.SH":"2024-09-23","000688.SH":"2020-07-22",
          "399016.SZ":"2016-12-01","399998.SZ":"2015-02-13"}


def fund_benchmark(state, code):
    """Read one exact, published tracking-index link. No name matching."""
    from pipeline.funds import FUND_BENCHMARKS
    master = fund_master(state)
    links = master.get("benchmarks")
    link = links.get(code) if isinstance(links,dict) else None
    if not (isinstance(link,list) and len(link)==2
            and all(isinstance(item,str) and len(item)<=120 for item in link)):
        return None
    symbol, name = link
    key = FUND_BENCHMARKS.get(symbol,symbol)
    if key not in INDICES and not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ)", key):
        return None
    result = dict(schema=1,kind="index",code=key,name=name or symbol,reference=symbol,
                  fields=["date","pe_ttm","pe","pb"],rows=[])
    if key in LAUNCH:
        result["launch"]=LAUNCH[key]
    if key in INDICES:
        metrics = disclosed_metrics(state,key)
        if not metrics:
            return None
        result["metrics"]=metrics
        return result
    path = state/"asset-research/cycles/cycles.sqlite3"
    if not path.is_file():
        return None
    try:
        with closing(sqlite_read(path)) as db:
            days,_ = read_series(db,"index",key,feeds=None if key in CSI_ALIASES else {"index_dailybasic"})
            if key in CSI_ALIASES:
                peer,_ = read_series(db,"index",CSI_ALIASES[key])
                # A cross-listed index has two official codes. Keep both
                # as explicit identifiers if one supplied missing fields.
                cross = supplement_dual(key,days,peer)
                if cross:
                    result["dual"]={"code":CSI_ALIASES[key],"dates":cross}
    except (OSError,sqlite3.Error,ValueError,zlib.error):
        return None
    fields=result["fields"][1:]
    rows=[[d,*(days[d].get(k) for k in fields)] for d in sorted(days)
          if valid_date(d) and any(finite(days[d].get(k)) for k in fields)]
    if not rows:
        return None
    result["rows"]=rows
    if missing := missing_sessions(key,rows):
        result["missing"]=missing
    return result


def append_premiums(days):
    from pipeline.funds import comparable_premiums
    prices = {d:r["close"] for d,r in days.items() if r.get("close",0)>0}
    navs = {d:r["unit_nav"] for d,r in days.items() if r.get("unit_nav",0)>0}
    if not prices or not navs:
        return []
    # Use the exchange reference only to test matching share units. Never
    # substitute it for a close or infer an unreported conversion factor.
    trading = sorted(prices)
    reference = {d:days[n].get("previous_close") for d,n in zip(trading,trading[1:])
                 if (date.fromisoformat(n)-date.fromisoformat(d)).days<=10}
    cumulative={d:r["accum_nav"] for d,r in days.items() if r.get("accum_nav",0)>0}
    values,omitted=comparable_premiums(prices,navs,reference,cumulative)
    for d,value in values.items():
        days[d]["premium_pct"]=value
    return omitted


def packet(kind, code, *, state=STATE):
    if kind not in CHANNELS and (kind,code) != ("market","CN"):
        return None
    if kind != "market" and (code.isalpha() and (kind != "index" or code not in INDICES)):
        return None
    if code.endswith(".HK") and kind != "stock":
        return None
    hk = kind == "stock" and code.endswith(".HK")
    root = state / "asset-research" / "cycles"
    path = state / "equities/history.sqlite3" if hk else root / "cycles.sqlite3"
    days, sources, cross = {}, {}, {}
    if path.is_file():
        with closing(sqlite_read(path)) as db:
            if kind == "market":
                days,sources = read_market(db)
            elif hk:
                days,sources = hongkong(db, code)
            else:
                days,sources = read_series(db,kind,code)
                if kind=="index" and code in CSI_ALIASES:
                    peer,_ = read_series(db,"index",CSI_ALIASES[code])
                    cross = supplement_dual(code,days,peer)
    if kind=="market":
        append_overview(state/"quote-output/market-fundamentals.json",days,sources)
    elif kind=="fund":
        if code.endswith((".SH",".SZ")):
            append_fund_closes(state,code,days,sources)
        from filing_nav import append_verified
        append_verified(state,code,days,sources)
    elif kind=="index" and code in INDICES and INDICES[code][1]=="HK":
        from hk_index_reports import append_history
        append_history(state,code,days,sources)
    elif not hk and kind!="fund" and code not in INDICES:
        append_research(root.parent/"research.sqlite3",kind,code,days,sources)
    coverage=append_sector_history(path,code,days,sources) if kind=="sector" else None
    omissions = []
    if kind=="fund":
        restrict_share_dates(state,code,days,sources)
        if code.endswith((".SH",".SZ")):
            omissions=append_premiums(days)
    available = set().union(*(r.keys() for r in days.values()))
    columns = [c for c in (MARKET_FIELDS if kind=="market" else COLUMNS) if c in available]
    rows = [[day,*(days[day].get(k) for k in columns)] for day in sorted(days)
            if any(days[day].get(k) is not None for k in columns)]
    result = dict(schema=1, kind=kind, code=code, fields=["date", *columns], rows=rows,
                  sources=sources, start=rows[0][0] if rows else None,
                  end=rows[-1][0] if rows else None)
    if coverage:
        result["issuer_coverage"]=coverage
    if kind=="fund":
        from money_market_disclosures import history
        if returns := history(state,code,share_boundaries(state,code)[0]):
            result["metrics"] = returns
            sources["csrc_eid"] = max(m["points"][-1]["date"] for m in returns)
    if hk:
        from research_valuation import read_packet
        unit=read_packet(state/"equities/currencies.json").get("items",{}).get(code)
        result["currency"]=unit if unit in ("CNY","USD") else "HKD"
    if cross:
        result["dual"] = {"code":CSI_ALIASES[code],"dates":cross}
    if kind=="fund" and code.endswith((".SH",".SZ")):
        if omissions:
            result["premium_omissions"]=omissions
        if benchmark := fund_benchmark(state,code):
            result["benchmark"]=benchmark
        # A quarter-end NAV can fall outside the trading calendar. Preserve
        # it for NAV charts, without inserting a break in the price series.
        # Unknown calendars and session dates without prices are still gaps.
        off=[d for d,*_ in rows if "close" not in days[d] and
             days[d].get("unit_nav") and is_trading_day(date.fromisoformat(d)) is False]
        if off:
            result["nav_non_sessions"]=off
    if missing := missing_sessions(code,rows):
        result["missing"]=missing
    if kind=="index" and code in INDICES:
        if extra := disclosed_metrics(state,code,chart=True):
            result["metrics"] = extra
    if kind in ("fund","index","sector"):
        from benchmark_yields import daily
        if curves := daily(state,kind,code):
            result["daily_valuations"]=curves
    # Earlier published history may be a retrospective series. Issuer dates
    # from HSIL's catalogue, SSE 20200619, CSI and CNI factsheets.
    if kind=="index" and code in LAUNCH:
        result["launch"] = LAUNCH[code]
    return result
