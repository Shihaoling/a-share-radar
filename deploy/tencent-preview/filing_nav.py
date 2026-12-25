"""Exact-class NAV reconciliation against the regulator's public disclosure table.

One bounded pass after the primary market snapshot. Only listed, public fund
codes already in the public catalog are used. Never issue a lookup from a GET.
"""
from contextlib import closing
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation
import fcntl
import re
import sqlite3
from time import monotonic, sleep

from fund_history import read
from money_market_disclosures import PAGE_SIZE, fetch
from pipeline.calendar import is_trading_day, shanghai_now

MAX_CODES = 12
MAX_LISTED = 16
LISTED = re.compile(r"[0-9]{6}\.(?:SH|SZ)")
DATABASE = "fund-valuations/filing-nav.sqlite3"
CODE = re.compile(r"[0-9]{6}\.OF")
SOURCE = "csrc_eid"


def _value(raw):
    # No percentages, units, thousands separators, infinities or missing
    # markers. Keep the exact scale in comparisons with the previous NAV.
    if type(raw) not in (str, int, float) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,10})?", str(raw)):
        return None
    value = Decimal(str(raw))
    return value if value > 0 else None


def before(fund, today, *, listed=False):
    try:
        previous = date.fromisoformat(fund["nav_date"])
        found = date.fromisoformat(fund["found_date"])
    except (TypeError, KeyError, ValueError):
        return False
    if listed:
        try:
            start = date.fromisoformat(fund["list_date"])
        except (TypeError,KeyError,ValueError):
            return False
        if (not found<=start<=previous or "ETF" not in (fund.get("name") or "").upper()
                or any(tag.get("type")=="cash" for tag in (fund.get("tags") or ()))
                or fund.get("price_kind")!="daily_close" or fund.get("price_date")!=today.isoformat()
                or _value(fund.get("price")) is None or _value(fund.get("accum_nav")) is None):
            return False
    identity = LISTED if listed else CODE
    return (isinstance(fund.get("code"), str) and identity.fullmatch(fund["code"]) is not None
            and fund.get("category") != "货币型" and not fund.get("nav_source")
            and found <= previous and 0 < (today-previous).days <= 7
            and _value(fund.get("nav")) is not None)


def certified(fund, result, today, *, listed=False):
    """A single non-truncated response must reproduce the last primary
    disclosure exactly and give an unambiguous later observation for
    the same named series. A blank umbrella record isn't a valuation.
    """
    if not before(fund, today, listed=listed) or not isinstance(result, dict) or result.get("success") is False:
        return None
    rows = result.get("aaData")
    size = result.get("iTotalDisplayRecords")
    if not isinstance(rows, list) or not 2 <= len(rows) <= PAGE_SIZE or str(size) != str(len(rows)):
        return None
    end = today.isoformat()
    start = fund["nav_date"]
    values = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("code") != fund["code"][:6]:
            return None
        day = row.get("valuationDate")
        if not isinstance(day, str) or not start <= day <= end:
            return None
        try:
            if date.fromisoformat(day).isoformat() != day:
                return None
        except ValueError:
            return None
        if row.get("shareNetValue") in ("", None):
            continue
        name = row.get("shortName")
        nav = _value(row.get("shareNetValue"))
        total = _value(row.get("totalNetValue"))
        if (not isinstance(name, str) or not name.strip() or not nav or row.get("gainPer")
                or (row.get("totalNetValue") not in ("", None) and not total)):
            return None
        value = (name, nav, total)
        if day in values and value != values[day]:
            return None
        values[day] = value
    prev = values.pop(start, None)
    if (not prev or prev[1] != _value(fund["nav"]) or not values or
            (fund.get("accum_nav") is not None and prev[2] != _value(fund["accum_nav"]))):
        return None
    if any(x[0] != prev[0] for x in values.values()):
        return None
    day = max(values)
    _, nav, total = values[day]
    if listed and (not total or day!=end):
        return None
    return dict(nav_date=day, nav=float(nav), accum_nav=float(total) if total else None,
                ann_date=None, nav_source=SOURCE)


def selection(state, now, funds):
    from cycle_collect import viewed_funds
    from cycle_priorities import focused_funds
    usage = state / "request-usage"
    viewed = viewed_funds(now, state/"asset-research")
    focus = focused_funds(usage, now.date().isoformat())
    codes = [code for feed,code in viewed if feed == "fund_nav"]
    codes.extend(("006327.OF", "006328.OF", "006329.OF", "006330.OF"))
    codes.extend(code for feed,code in focus if feed == "fund_nav")
    return [funds[code] for code in dict.fromkeys(codes)
            if code in funds and before(funds[code],now.date())][:MAX_CODES]


def merge(state, db, candidates, now):
    from otc_funds import directory_writer, disclosure_key, publish_bundle
    if not candidates:
        return 0
    path = state/"request-usage/public-otc-funds.json"
    with directory_writer(path):
        record = read(path)
        if (record.get("market") != "O" or record.get("schema_version") != 1 or
                (record.get("generated_at") or "") > now.isoformat(timespec="seconds")):
            return 0
        funds = {f["code"]: f for f in record.get("funds", [])}
        changes = []
        for old, update in candidates:
            fund = funds.get(old["code"])
            if (not fund or not before(fund,now.date()) or disclosure_key(fund) != disclosure_key(old)
                    or fund.get("name") != old.get("name") or fund.get("found_date") != old.get("found_date")
                    or not fund["nav_date"] < update["nav_date"] <= now.date().isoformat()):
                continue
            fund.update(update)
            changes.append((fund["code"],fund["nav_date"],fund["nav"],fund["accum_nav"]))
        if changes:
            with db:
                db.executemany("INSERT OR REPLACE INTO observations VALUES(?,?,?,?)", changes)
            record["generated_at"] = now.isoformat(timespec="seconds")
            publish_bundle(path,record)
        return len(changes)


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS observations(
           code TEXT, day TEXT, nav REAL NOT NULL, total REAL,
           PRIMARY KEY(code,day)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY) WITHOUT ROWID;
    """)


def listed_selection(state,now):
    """Only use the latest verified primary snapshots and known ETF classes.

    An exact, unique code and both previous NAVs must match the regulator's
    series. A look-alike name, a share from another market, an unpublished
    primary cross-section or an old close cannot trigger an update.
    """
    from collections import Counter
    from cycle_collect import ETF, viewed_funds
    from cycle_priorities import focused_funds
    import fund_nav_cache as cache
    usage = state/"request-usage"
    primary = state/"fund-valuations/cache"
    listed = read(usage/"public-funds.json")
    otc = read(usage/"public-otc-funds.json")
    today = now.date().isoformat()
    if (listed.get("schema_version")!=1 or not listed.get("funds") or not otc.get("funds")
            or not (listed.get("generated_at") or "").startswith(today)):
        return []
    counts = Counter(f["code"][:6] for master in (listed,otc) for f in master["funds"])
    directory = {f["code"]:f for f in listed["funds"]}
    viewed = viewed_funds(now,state/"asset-research")
    preferred = [c for feed,c in viewed if feed=="fund_daily"]
    preferred.extend(ETF)
    preferred.extend(c for feed,c in focused_funds(usage,today) if feed=="fund_daily")
    wanted = list(dict.fromkeys(c for c in preferred if c in directory and LISTED.fullmatch(c)
                                and counts[c[:6]]==1))
    if not wanted:
        return []
    anchors, excluded = {},set()
    for day in cache.recent_disclosures(now)[:4]:
        path=primary/("fund_nav-"+day)
        record=cache.verified(path,day,now)
        if not record:
            if day==today:
                return []
            continue
        excluded.update(read(path/cache.PART).get("unresolved",()))
        for r in record[1]:
            code=r.get("ts_code")
            if (code not in directory or r.get("nav_date")!=day.replace("-","") or
                    not _value(r.get("unit_nav")) or code in anchors):
                continue
            anchors[code]=(day,r)
    result=[]
    for code in wanted:
        f=directory[code]
        day,r=anchors.get(code,("",{}))
        if (code in excluded or not day or day < (f.get("nav_date") or "") or
                (day==f.get("nav_date") and _value(f.get("nav"))!=_value(r.get("unit_nav")))
                or not _value(r.get("accum_nav"))):
            continue
        row=dict(f,nav_date=day,nav=r["unit_nav"],accum_nav=r["accum_nav"])
        if before(row,now.date(),listed=True):
            result.append(row)
    return result[:MAX_LISTED]


def collect_listed(state):
    """One limited, low-priority evening pass, never from a web request."""
    now=shanghai_now()
    today=now.date()
    if not is_trading_day(today) or not time(22,30)<=now.time()<time(23,55):
        return
    path=state/DATABASE
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix(".lock").open("a") as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with closing(sqlite3.connect(path,timeout=3)) as db:
            init(db)
            key="listed/"+today.isoformat()
            if db.execute("SELECT 1 FROM runs WHERE day=?",(key,)).fetchone():
                return
            funds=listed_selection(state,now)
            if not funds:
                return
            with db:
                db.execute("INSERT INTO runs VALUES(?)",(key,))
            stop, attempts, count = monotonic()+215,0,0
            for fund in funds:
                if attempts:
                    sleep(10)
                if monotonic()+13>stop or shanghai_now().date()!=today:
                    break
                attempts+=1
                try:
                    response=fetch(fund["nav_date"],0,fund["code"][:6],through=today.isoformat())
                    if (not isinstance(response,dict) or response.get("success") is False or
                            not isinstance(response.get("aaData"),list)):
                        break
                    event=certified(fund,response,today,listed=True)
                except (OSError,ValueError,TypeError,InvalidOperation):
                    break
                if event and event["nav_date"]==today.isoformat():
                    with db:
                        db.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?,?)",
                                   (fund["code"],event["nav_date"],event["nav"],event["accum_nav"]))
                    count+=1
            print("ETF verified public filings",today,attempts,count,flush=True)


def apply_listed(state,catalog,navs,today):
    """Supplement the published projections only, never change the primary cache."""
    path=state/DATABASE
    if not path.is_file():
        return set()
    try:
        first=(date.fromisoformat(today)-timedelta(days=7)).isoformat()
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as db:
            rows=db.execute("""SELECT code, day, nav FROM observations
                               WHERE day BETWEEN ? AND ? ORDER BY day""",(first,today)).fetchall()
    except (sqlite3.Error,ValueError):
        return set()
    updated=set()
    for code,day,value in rows:
        fund=catalog.get(code)
        if (not fund or not LISTED.fullmatch(code) or not _value(value)
                or not (fund.get("list_date") or "") or day<max(fund["list_date"],fund.get("found_date") or "")
                or max(navs.get(code,{}),default="")>=day):
            continue
        navs.setdefault(code,{})[day]=value
        updated.add(code)
    return updated


def collect(state):
    """Share the existing evening job. No catch-up loop and no requests during trading."""
    now = shanghai_now()
    today = now.date()
    if not is_trading_day(today) or now.time() < time(22,30):
        return
    path = state/DATABASE
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix(".lock").open("a") as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with closing(sqlite3.connect(path,timeout=3)) as db:
            init(db)
            with db:
                if not db.execute("INSERT OR IGNORE INTO runs VALUES(?)",(today.isoformat(),)).rowcount:
                    return
            packet = read(state/"request-usage/public-otc-funds.json")
            funds = {r["code"]:r for r in packet.get("funds",())}
            matched = []
            healthy = True
            stop = monotonic()+105
            attempts = 0
            for fund in selection(state,now,funds):
                if attempts:
                    sleep(5)
                if monotonic()+13 > stop or shanghai_now().date()!=today:
                    break
                attempts += 1
                try:
                    result = fetch(fund["nav_date"],0,fund["code"][:6],through=today.isoformat())
                    if (not isinstance(result,dict) or result.get("success") is False
                            or not isinstance(result.get("aaData"),list)):
                        healthy=False
                        break
                    event = certified(fund,result,today)
                except (OSError,ValueError,TypeError,InvalidOperation):
                    healthy=False
                    break
                if event:
                    matched.append((fund,event))
            count = merge(state,db,matched,shanghai_now())
            print("NAV verified public filings",today,attempts,count,flush=True)
            return healthy


def append_verified(state,code,days,sources):
    path = state/DATABASE
    if not path.is_file() or not (CODE.fullmatch(code) or LISTED.fullmatch(code)):
        return
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as db:
            rows=db.execute("""SELECT day,nav,total FROM observations
                WHERE code=? AND day BETWEEN '2015-01-01' AND ? ORDER BY day""",
                (code,shanghai_now().date().isoformat())).fetchall()
    except sqlite3.Error:
        return
    for day,nav,total in rows:
        if days.get(day,{}).get("unit_nav") is not None or not _value(nav):
            continue
        current=days.setdefault(day,{})
        current["unit_nav"]=nav
        if _value(total) and current.get("accum_nav") is None:
            current["accum_nav"]=total
        sources["eid_nav"]=day
