"""Historical month-end P/E and dividend yields from HSIL Monthly Roundup.

Only dated numeric observations are retained. A report can be labelled with
a Sunday; the observations belong to the last Hong Kong session of that
month. Verify each row against the same index's independently stored closes.
"""
from calendar import monthrange
from datetime import date, datetime, timedelta
from io import BytesIO
import math
import re

from global_indices import CALENDAR_YEARS, session
from relay_quotes import publish
from research_valuation import read_packet

HOST = "https://www.hsi.com.hk"
LISTING = HOST+"/en-hk/insights-and-reports/"
FILE = "hk-index-months.json"
PATH = r"/content/dam/wpb/hsil/en_hk/monthly_roundup/content/([0-9]{8})T[0-9]{6}\.pdf"
NAMES = {"HSI":"Hang Seng Index","HKTECH":"Hang Seng TECH Index",
         "HKAH":"Hang Seng Stock Connect China AH (H) Index"}
HEADER = ("Index Name 1-Month 3-Month 12-Month YTD","PE Ratio (Times)","Dividend Yield")
ROW = r" (-?\d+(?:\.\d+)?)% (?:-?\d+(?:\.\d+)?% ){3}(-?\d+(?:\.\d+)?) (\d+(?:\.\d+)?)%"
MONTHS = "January February March April May June July August September October November December".split()


def periods(month):
    begin = date.fromisoformat(month+"-01")
    if begin.isoformat()[:7]!=month or begin.year not in CALENDAR_YEARS["HK"]:
        raise ValueError("invalid report month")
    last = begin.replace(day=monthrange(begin.year,begin.month)[1])
    def trading(d):
        while d.year in CALENDAR_YEARS["HK"]:
            if session("HK",d):
                return d
            d -= timedelta(days=1)
        # The first archived month has a known month-end, but a prior
        # close outside the verified calendar cannot establish a return.
        return None
    return trading(begin-timedelta(days=1)),trading(last),last


def published(month, path):
    match = re.fullmatch(PATH,path or "")
    if not match:
        raise ValueError("unknown report location")
    day = datetime.strptime(match[1],"%Y%m%d").date()
    _,end,last = periods(month)
    if not end<=day<=last+timedelta(days=25):
        raise ValueError("month and publication differ")
    return day


def listing(raw):
    result, ambiguous = {},set()
    pattern = r'("'+PATH+r'")\},"title":\{[^}]{0,180}"value":"Monthly Roundup \(([A-Za-z]+) (20\d\d)\)"'
    for quoted,_,name,year in re.findall(pattern,raw.decode("utf-8")):
        if name not in MONTHS:
            continue
        month = f"{year}-{MONTHS.index(name)+1:02d}"
        path = quoted[1:-1]
        try:
            published(month,path)
        except ValueError:
            continue
        if result.setdefault(month,path)!=path:
            ambiguous.add(month)
    return {m:p for m,p in result.items() if m not in ambiguous}


def extract(month,path,pages):
    """Require the full English row and table header, including unit labels."""
    published(month,path)
    _,end,last = periods(month)
    texts = [" ".join(s.split()) for s in pages]
    dates = re.findall(r"\bAll information as at (\d{1,2}) ([A-Za-z]{3}) (20\d\d)\b"," ".join(texts))
    if len(dates)!=1:
        raise ValueError("missing or ambiguous as-of date")
    day,name,year = dates[0]
    as_at = date(int(year),[s[:3] for s in MONTHS].index(name)+1,int(day))
    if as_at not in (end,last):
        raise ValueError("not a month-end disclosure")
    rows = {}
    for code,name in NAMES.items():
        if code=="HKTECH" and month<"2020-07":
            continue
        matches = [(n,match) for n,text in enumerate(texts,1) if all(h in text for h in HEADER)
                   for match in re.finditer(r"\b"+re.escape(name)+ROW,text)]
        if len(matches)!=1:
            raise ValueError("invalid index row "+code)
        n,match = matches[0]
        change,pe,dy = map(float,match.groups())
        rows[code] = dict(page=n,month_pct=change,pe=pe,dividend_yield=dy)
    return dict(path=path,as_at=as_at.isoformat(),date=end.isoformat(),rows=rows)


def checked(month, entry, closes=None):
    """Rebuild a small bounded record, without arbitrary imported metadata."""
    prior,end,last = periods(month)
    path = entry["path"]
    published(month,path)
    if entry["date"]!=end.isoformat() or entry["as_at"] not in (end.isoformat(),last.isoformat()):
        raise ValueError("unexpected trading session")
    rows = {}
    for code in NAMES:
        if code=="HKTECH" and month<"2020-07":
            continue
        row = entry["rows"][code]
        page,move,pe,dy = (row[key] for key in ("page","month_pct","pe","dividend_yield"))
        if (type(page) is not int or not 1<=page<=40
                or not all(type(x) in (int,float) and math.isfinite(x) for x in (move,pe,dy))
                or not -100<move<500 or not 0<abs(pe)<1e5 or not 0<=dy<=100):
            raise ValueError("invalid numeric observation")
        if closes is not None:
            if prior is None:
                raise ValueError("unverified previous month-end")
            actual = 100*(closes[code][str(end)]/closes[code][str(prior)]-1)
            if not math.isfinite(actual) or abs(actual-move)>.02:
                raise ValueError("monthly return mismatch "+code+" "+month)
        rows[code] = dict(page=page,month_pct=move,pe=pe,dividend_yield=dy)
    return dict(path=path,as_at=entry["as_at"],date=entry["date"],rows=rows)


def benchmark_closes(state):
    from cycle_history import packet
    closes = {}
    for code in NAMES:
        data = packet("index",code,state=state)
        i = data["fields"].index("close")
        closes[code] = {r[0]:r[i] for r in data["rows"] if r[i]}
    return closes


def archive(cache):
    packet = read_packet(cache/FILE)
    months = packet.get("months")
    if packet.get("source")!=LISTING or not isinstance(months,dict):
        return {}
    result = {}
    for month,entry in months.items():
        try:
            result[month] = checked(month,entry)
        except (KeyError,TypeError,ValueError,OverflowError):
            continue
    return result


def update(cache, state, entries, today):
    closes = benchmark_closes(state)
    months = archive(cache)
    for month,entry in entries.items():
        valid = checked(month,entry,closes)
        if published(month,valid["path"]).isoformat()>today:
            raise ValueError("future issue")
        if month in months and months[month]!=valid:
            raise ValueError("conflicting monthly disclosure "+month)
        months[month] = valid
    publish(cache/FILE,dict(source=LISTING,months=dict(sorted(months.items()))))
    return len(months)


# HKEX Fact Books, Main Board statistics. January through December,
# each pair is (HSI P/E in times, HSI dividend yield in percent).
# Verified all five December rows against the annual totals and all
# nine overlapping 2019 months against HSIL's Monthly Roundup.
BOOK = ("https://www.hkex.com.hk/-/media/HKEX-Market/Market-Data/Statistics/"
        "Consolidated-Reports/HKEX-Fact-Book/HKEX-Fact-Book-")
BOOK_PAGES = {2015:36, 2016:35, 2017:36, 2018:39, 2019:37}
BOOK_HSI = {
    2015: (
        (11.42, 3.45), (10.80, 3.70), (10.61, 3.59), (11.99, 3.18),
        (11.53, 3.28), (10.83, 3.46), (10.15, 3.69), (8.94, 4.19),
        (8.51, 4.31), (9.26, 3.96), (9.01, 4.08), (8.87, 4.15),
    ),
    2016: (
        (8.01, 4.62), (7.90, 4.76), (10.15, 3.98), (10.30, 3.92),
        (10.28, 3.92), (10.32, 3.97), (10.86, 3.77), (11.42, 3.60),
        (11.57, 3.58), (11.39, 3.64), (11.32, 3.66), (10.86, 3.77),
    ),
    2017: (
        (11.52, 3.55), (12.75, 3.43), (13.81, 3.50), (14.22, 3.44),
        (14.75, 3.30), (14.46, 3.38), (15.01, 3.18), (15.36, 3.11),
        (14.90, 3.19), (15.27, 3.11), (15.67, 3.03), (16.01, 2.98),
    ),
    2018: (
        (17.57, 2.71), (15.37, 2.93), (13.39, 3.61), (13.30, 3.60),
        (13.22, 3.63), (12.21, 3.73), (12.05, 3.78), (11.76, 3.89),
        (11.59, 3.83), (10.42, 4.26), (11.06, 4.01), (10.81, 4.10),
    ),
    2019: (
        (11.64, 3.80), (11.66, 3.73), (11.56, 3.40), (11.47, 3.34),
        (10.39, 3.66), (11.33, 3.45), (11.02, 3.55), (10.21, 3.82),
        (10.29, 3.82), (10.61, 3.71), (10.39, 3.78), (11.25, 3.52),
    ),
}


def book_link(year):
    if year in BOOK_PAGES:
        prefix="fb" if year==2015 else "FB"
        return f"{BOOK}{year}/{prefix}_{year}.pdf#page={BOOK_PAGES[year]}"


def extend_hsi(observed, field):
    """Keep the latest issuer data authoritative. Require an actual overlap
    before extending the same series. Never use a 2019 value as current.
    """
    if not observed or field not in ("points","yields"):
        return observed
    first=min(observed)
    values={}
    common=0
    for year,months in BOOK_HSI.items():
        for i,pair in enumerate(months,1):
            _,end,_=periods(f"{year}-{i:02d}")
            day=end.isoformat()
            value=pair[0 if field=="points" else 1]
            if day in observed:
                if abs(observed[day]["value"]-value)>.0051:
                    return observed
                common+=1
            elif day < first:
                values[day]=dict(date=day,value=value,source_url=book_link(year))
    return {**values,**observed} if common else observed


def observations(cache,code,field):
    if code not in NAMES or field not in ("points","yields"):
        return {}
    key = "pe" if field=="points" else "dividend_yield"
    result = {}
    for entry in archive(cache).values():
        row = entry["rows"].get(code)
        if row:
            url = HOST+entry["path"]+"#page="+str(row["page"])
            day = entry["date"]
            result[day] = dict(date=day,value=row[key],source_url=url)
    return extend_hsi(result,field) if code=="HSI" else result


def report(raw,month,path):
    from pypdf import PdfReader
    if len(raw)>8_000_000 or not raw.startswith(b"%PDF-"):
        raise ValueError("unexpected report")
    pdf = PdfReader(BytesIO(raw))
    if not 1<=len(pdf.pages)<=40:
        raise ValueError("unexpected report length")
    return extract(month,path,[p.extract_text() or "" for p in pdf.pages])


def collect(cache,state,today,read):
    """At most one listing and one new PDF per day. Fail independently."""
    marker = cache/"check-hk-months.json"
    if read_packet(marker).get("day")==today:
        return
    try:
        months = archive(cache)
        links = listing(read(LISTING))
        if not links:
            raise ValueError("empty listing")
        pending = [m for m,p in links.items() if m not in months and published(m,p).isoformat()<=today]
        if pending:
            m = max(pending)
            result = report(read(HOST+links[m]),m,links[m])
            update(cache,state,{m:result},today)
        publish(marker,dict(day=today,latest=max(links),added=max(pending,default=None)))
    except Exception as exc:
        print("HK monthly disclosures deferred",type(exc).__name__,flush=True)
