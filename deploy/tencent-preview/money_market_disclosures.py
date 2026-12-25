"""Dated, publicly disclosed return figures for money-market fund classes.

The primary NAV product covers variable NAVs but not amortised-cost returns.
Use the money-market (6020-6020) tab and its own columns. A rate or a per-10,000
income must never be written as a fund NAV or as a realized investor return.
"""
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
import re
import sqlite3
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fund_history import publish, read
from pipeline.calendar import shanghai_now

ORIGIN = "https://eid.csrc.gov.cn/fund/disclose/"
PAGE_SIZE = 20
MAX_RECORDS = 3000
CODE = re.compile(r"[0-9]{6}")


def fetch(day, offset, code="", *, through=None):
    """Use the publication's own daily filter and standard page size."""
    if code and not CODE.fullmatch(code):
        raise ValueError("invalid disclosure filter")
    # The all-funds view only permits a date range for an exact code.
    columns = 7 if through is None else 5
    if through is not None and (not code or offset or
            not 0 <= (date.fromisoformat(through)-date.fromisoformat(day)).days <= 7):
        raise ValueError("unbounded disclosure lookup")
    params = {"sEcho":1, "iColumns":columns, "sColumns":","*(columns-1),
              "iDisplayStart":offset, "iDisplayLength":PAGE_SIZE,
              **{"mDataProp_"+str(i):"fund" if i<columns-1 else "valuationDate" for i in range(columns)},
              "fundType":"6020-6020" if through is None else "all",
              "fundCompanyShortName":"", "fundCode":code,
              "fundName":"", "startDate":day, "endDate":through or day}
    items = [{"name":k,"value":v} for k,v in params.items()]
    query = urlencode({"aoData":json.dumps(items,separators=(",",":"))})
    url = ORIGIN+"getPublicFundJZInfoMore.do?"+query
    request = Request(url, headers={"Referer":ORIGIN+"index.html","Accept":"application/json",
                                    "User-Agent":"Mozilla/5.0 (MarketResearch)"})
    with urlopen(request, timeout=12) as response:
        raw = response.read(160001)
        if len(raw)>160000 or response.geturl()!=url:
            raise ValueError("unexpected disclosure response")
        return json.loads(raw)


SHARES = {"":10000, "每百份":100, "每万份":10000, "每百万份":1000000}
LABELS = {100:"每百份", 10000:"每万份", 1000000:"每百万份"}
DB = "fund-valuations/money-returns.sqlite3"
PUBLIC = "quote-output/money-fund-yields.json"
NUMBER = r"([+-]?[0-9]{1,8}(?:\.[0-9]{1,12})?)"
RETURN = re.compile(NUMBER + r"(?:\s*[（(](每(?:百|万|百万)份)[）)])?")
RATE = re.compile(NUMBER + "%")
CLASS = re.compile(r"(?<![A-Za-z])([A-Z])(?:类|级)?$")


def eligible(state):
    """Map a bare identifier only if it names a single eligible share class."""
    by_code = {}
    for file in ("public-funds", "public-otc-funds"):
        funds = read(state / f"request-usage/{file}.json").get("funds", [])
        if not funds:
            raise ValueError("missing fund directory")
        for f in funds:
            code = f.get("code") or ""
            if not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|OF)",code):
                continue
            cash = (f.get("category") == "货币型" if code.endswith(".OF") else
                    any(t.get("type")=="cash" for t in f.get("tags") or ()))
            key = code[:6]
            by_code[key] = f if cash and key not in by_code else None
    return {k:v for k,v in by_code.items() if v}


def measure(row):
    """Keep the publisher's share basis and check the percent against its decimal."""
    gain = str(row.get("gainPer") if row.get("gainPer") is not None else "").strip()
    rate = str(row.get("yearSevenDayYieldRatePercent") or "").strip()
    reports = {}
    if gain:
        m = RETURN.fullmatch(gain)
        if not m:
            return None
        reports.update(shares=SHARES[m[2] or ""], income=float(m[1]))
    if rate:
        m = RATE.fullmatch(rate)
        if not m:
            return None
        try:
            pct, raw = Decimal(m[1]), Decimal(str(row.get("yearSevenDayYieldRate")))
            if not raw.is_finite() or abs(pct-raw*100) > Decimal("0.00005"):
                return None
        except (InvalidOperation, ValueError):
            return None
        reports["annual_pct"] = float(pct)
    return reports or None


def clean(day, rows, funds):
    """Ignore umbrella rows and never transfer class B returns to a class A code."""
    result = {}
    conflicts = set()
    for row in rows:
        if not isinstance(row,dict) or row.get("valuationDate") != day:
            continue
        key = row.get("code")
        if not isinstance(key,str) or not CODE.fullmatch(key):
            continue
        fund = funds.get(key)
        if not fund or day < (fund.get("found_date") or ""):
            continue
        local = CLASS.search(fund.get("name") or "")
        reported = CLASS.search(row.get("shortName") or "")
        if local and reported and local[1] != reported[1]:
            continue
        info = measure(row)
        code = fund["code"]
        if not info or code in conflicts:
            continue
        if code in result and info != result[code]:
            del result[code]
            conflicts.add(code)
            continue
        result[code] = info
    return result


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS returns(
          code TEXT NOT NULL, day TEXT NOT NULL, shares INTEGER,
          income REAL, annual_pct REAL, PRIMARY KEY(code,day)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS snapshots(
          day TEXT PRIMARY KEY, checked TEXT NOT NULL, completed INTEGER NOT NULL,
          records INTEGER NOT NULL
        ) WITHOUT ROWID;
    """)


def ingest(db, funds, day, rows, checked, complete):
    if date.fromisoformat(day).isoformat()!=day or not "2015-01-01" <= day <= checked[:10]:
        raise ValueError("invalid money disclosure date")
    values = clean(day, rows, funds)
    with db:
        # Additional classes appear during the evening. Never discard an earlier
        # valid release because another page is empty or has moved in this run.
        db.executemany("""INSERT INTO returns VALUES(?,?,?,?,?)
            ON CONFLICT(code,day) DO UPDATE SET
              shares=coalesce(excluded.shares,returns.shares),
              income=coalesce(excluded.income,returns.income),
              annual_pct=coalesce(excluded.annual_pct,returns.annual_pct)""",
            [(code,day,r.get("shares"),r.get("income"),r.get("annual_pct")) for code,r in values.items()])
        db.execute("INSERT OR REPLACE INTO snapshots VALUES(?,?,?,?)",
                   (day, checked, int(complete), len(values)))
    return len(values)


def export(db, state, funds):
    active = {f["code"]:f.get("found_date") or "" for f in funds.values()}
    latest = {}
    # Historical samples must not surface in the current directory, even
    # when a dormant class has no recent return and its six digits still match.
    for code, day, shares, income, annual in db.execute("""
        SELECT r.* FROM returns r JOIN
          (SELECT code, max(day) AS day FROM returns JOIN snapshots USING(day)
           WHERE julianday(substr(checked,1,10))-julianday(day) BETWEEN 0 AND 13
           GROUP BY code) d
          ON d.code=r.code AND d.day=r.day ORDER BY r.code"""):
        if code in active and day >= active[code]:
            latest[code] = dict(day=day,shares=shares,income=income,annual_pct=annual)
    if latest:
        path = state / PUBLIC
        publish(path, dict(schema=1,source="csrc_eid",items=latest))
        path.chmod(0o644)
    return len(latest)


def history(state, code, found=""):
    """An independent series, including disclosed weekend income. No price bars."""
    path = state / DB
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=0.3)) as db:
            records = db.execute("""SELECT day,shares,income,annual_pct FROM returns
              WHERE code=? AND day>=? AND day<=? ORDER BY day LIMIT 10000""",
              (code,max("2015-01-01",found),shanghai_now().date().isoformat())).fetchall()
    except sqlite3.Error:
        return []
    fields = []
    def add(key, label, unit, basis, points):
        values = [dict(date=d,value=v) for d,v in points if v is not None]
        if values:
            if any((date.fromisoformat(b["date"])-date.fromisoformat(a["date"])).days>45
                   for a,b in zip(values,values[1:])):
                basis+=" 早期为抽样数据，连线不代表逐日披露。"
            fields.append(dict(key=key,label=label,unit=unit,basis=basis,points=values))
    add("cash_yield_7d","七日年化收益率","%",
        "按最近七日收益折算的年化比率，未来收益会随市场波动。来源为证监会基金电子披露网站。",
        ((d,y) for d,_,_,y in records))
    for n,label in LABELS.items():
        add(f"cash_income_{n}",label+"已实现收益","元",
            "按"+label+"基金份额与披露的归属日列示已实现收益。来源为证监会基金电子披露网站。",
            ((d,v) for d,shares,v,_ in records if shares==n))
    return fields


def plan(db,now):
    """Use the evening and following morning publications. Revisit late rows once."""
    minute = now.hour*60+now.minute
    if not (420 <= minute < 530 or minute >= 1200):
        return []
    today = now.date()
    queue = []
    # Wait for the late run before paging through today's moving publication.
    if minute >= 1350:
        queue.append(today.isoformat())
    for age in range(1, 6):
        day = (today-timedelta(days=age)).isoformat()
        checked = db.execute("SELECT checked,completed,records FROM snapshots WHERE day=?",(day,)).fetchone()
        if checked and checked[1] and checked[0][:10]>day:
            if checked[2] or checked[0][:10]==today.isoformat() or age>2:
                continue
        queue.append(day)
    cutoff = (now-timedelta(minutes=25)).isoformat()
    return [day for day in queue if not db.execute(
        "SELECT 1 FROM snapshots WHERE day=? AND checked>=?", (day,cutoff)).fetchone()][:2]


def pages(day, deadline, *, spacing=3):
    rows = []
    count = None
    stable = True
    for offset in range(0,MAX_RECORDS,PAGE_SIZE):
        if time.monotonic()+spacing+14>deadline:
            raise TimeoutError("disclosure window")
        if offset:
            time.sleep(spacing)
        page = fetch(day,offset)
        if (offset and isinstance(page,dict) and page.get("aaData")==[] and
                str(page.get("iTotalDisplayRecords"))=="0" and time.monotonic()+spacing*2+14<deadline):
            # The issuer sometimes reports zero inside an otherwise nonempty
            # day. Verify this page once, without abandoning all later offsets.
            time.sleep(spacing*2)
            page = fetch(day,offset)
        if not isinstance(page,dict):
            raise ValueError("invalid disclosure packet")
        block = page.get("aaData")
        size = int(page["iTotalDisplayRecords"])
        if not isinstance(block,list) or not 0<=size<=MAX_RECORDS or len(block)>PAGE_SIZE:
            raise ValueError("disclosure page")
        if any(not isinstance(r,dict) or r.get("valuationDate")!=day for r in block):
            raise ValueError("disclosure dates")
        if count is None:
            count = size
        stable = stable and size==count and len(block)==min(PAGE_SIZE,count-offset)
        rows.extend(block)
        # Some archived pages omit withdrawn records in the middle.
        # The published total still determines the following page offset.
        if offset+PAGE_SIZE>=count:
            break
    return rows,stable and len(rows)==count


def collect(state):
    """Best effort, after NAV collection. The ordinary next run can resume a late day."""
    now = shanghai_now()
    funds = eligible(state)
    path = state / DB
    path.parent.mkdir(parents=True,exist_ok=True)
    deadline = time.monotonic()+660
    with closing(sqlite3.connect(path,timeout=5)) as db:
        init(db)
        for i,day in enumerate(plan(db,now)):
            if i:
                time.sleep(3)
            rows,complete = pages(day,deadline)
            count = ingest(db,funds,day,rows,shanghai_now().isoformat(),complete)
            latest = export(db,state,funds)
            print("money_fund",day,"classes",count,"stable",complete,"published",latest,flush=True)
