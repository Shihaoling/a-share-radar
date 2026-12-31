"""Finite, resumable historical work. Live quotes, reporting and repairs have priority.

All jobs use the same primary-only API gate as the scheduled site. We keep
native valuations, net asset values and traded prices as independent series.
"""
from calendar import monthrange
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from itertools import islice
import os
from pathlib import Path
import shutil
import sqlite3
from time import monotonic, sleep

from cycle_history import START, ARCHIVE, DATABASE, SCHEMA, pack, unpack, share_boundaries
from cycle_inputs import (REQUEST_FIELDS, CODE, EXCHANGES, crossed, normalize, sheets, flush,
                          save_market, save_parts, pending)
from global_indices import INDICES, last_completed
from market_fundamentals_history import protected_session, urgent_gaps, idle_lock
from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from pipeline.data_service import _read, _window, gate_state, reserve_request
from pipeline.request_policy import read_policy
from pipeline.stock_api import _Client, _Failure
from relay_common import STATE
from relay_quotes import publish
from research_valuation import read_packet
import market_directory
from cycle_priorities import cache_stock_values, focused_funds, dispersed, representative_stocks
import etf_minutes
from history_cadence import history_turn, flow_waiting, repair_turn, SECTOR_RELEASES, SECTOR_RECHECKS, archive_interval, slow_history_feeds

PUBLIC = STATE / "quote-output"
NAV_PAGE = 3900
CORE = ("000001.SH","399001.SZ","399006.SZ","000300.SH","000688.SH","000905.SH",
        "000510.SH","000016.SH","000852.SH","399986.SZ")
ETF = ("513050.SH","510300.SH","510050.SH","159915.SZ","588000.SH","513130.SH",
       "513180.SH","510500.SH","159920.SZ","159941.SZ","159601.SZ","512800.SH")
TECH = ("半导体","算力","云计算","人工智能","人形机器人","CPO","PCB","光模块","具身智能","通信设备","银行","电池","互联网")
PAGES = {"fund_nav":NAV_PAGE,"daily":6000,"daily_basic":6000,"fund_daily":5000}
DONE = 10*365*86400
TRANSIENT = frozenset(("transport_error","network_error","timeout"))


@dataclass(frozen=True)
class Job:
    feed: str
    first: str
    last: str
    symbol: str = ""
    tag: str = ""
    offset: int = 0
    retry: int = DONE

    def key(self):
        return self.tag or "/".join((self.feed, self.symbol, self.first, self.last))

    def params(self):
        if self.feed==etf_minutes.API:
            return {"ts_code":self.symbol,"freq":"1min","start_date":self.first+" 09:30:00",
                    "end_date":self.last+" 15:00:00"}
        if self.symbol or self.feed in EXCHANGES:
            result = {"start_date":self.first.replace("-",""), "end_date":self.last.replace("-","")}
            if self.symbol:
                result["ts_code"] = self.symbol
            return result
        if self.feed=="fund_nav":
            return {"nav_date":self.first.replace("-",""), "market":"O", "offset":self.offset, "limit":NAV_PAGE}
        result = {"trade_date":self.first.replace("-","")}
        if self.feed in PAGES:
            result.update(offset=self.offset,limit=PAGES[self.feed])
        return result


@lru_cache(maxsize=4)
def days_until(end):
    latest=date.fromisoformat(end)
    start=date.fromisoformat(START)
    values=[]
    for i in range((latest-start).days+1):
        day=start+timedelta(days=i)
        if is_trading_day(day):
            values.append(day.isoformat())
    return values


def month_ends(days):
    values={d[:7]:d for d in days}
    if days:
        d=date.fromisoformat(days[-1])
        if d!=previous_trading_day(d.replace(day=monthrange(d.year,d.month)[1]),include_today=True):
            values.pop(days[-1][:7])
    return list(values.values())


def ranks(days):
    """Cover all market cycles first, then fill between sampled dates."""
    ends=set(month_ends(days))
    year_end=sorted(d for d in ends if d[5:7]=="12")
    quarter=sorted(d for d in ends if d[5:7] in ("03","06","09"))
    anchors=list(dict.fromkeys([days[0],*year_end,*quarter,*sorted(ends)]))
    weeks={date.fromisoformat(d).isocalendar()[:2]:d for d in days}
    covered=set(anchors)
    rest=[d for d in weeks.values() if d not in covered]
    skip=set(anchors+rest)
    daily=[d for d in days if d not in skip]
    return anchors, rest, daily


def slices(feed,days,width):
    for i in range(0,len(days),width):
        period=days[i:i+width]
        yield Job(feed,period[0],period[-1])


def fanout(groups):
    groups=[iter(g) for g in groups]
    while groups:
        for g in list(groups):
            try:
                yield next(g)
            except StopIteration:
                groups.remove(g)


def inputs():
    # Only identifiers present in validated public directories are used.
    catalog=read_packet(PUBLIC/"valuation-history/catalog.json").get("items",[])
    by_kind=defaultdict(dict)
    for r in catalog:
        code=r.get("code")
        if isinstance(code,str) and CODE.fullmatch(code):
            by_kind[r.get("kind")][code]=r.get("name","")
    return by_kind


def recent_assets(now, catalog, folder=ARCHIVE.parent):
    """Prioritise already viewed, validated symbols, without a visitor ID.
    Only the background worker reads this registry to select archive jobs.
    """
    path=folder/"research.sqlite3"
    if not path.is_file():
        return ()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.1)) as db:
            entries=db.execute("""SELECT kind,code FROM watched WHERE kind IN ('stock','sector') AND stamp>=?
                               ORDER BY stamp DESC LIMIT 36""",(now.timestamp()-86400,)).fetchall()
    except sqlite3.Error:
        return ()
    choices=[]
    for kind,code in entries:
        if not isinstance(code,str) or not CODE.fullmatch(code) or code not in catalog.get(kind,{}):
            continue
        if kind=="stock" and code.endswith((".SH",".SZ",".BJ")):
            choices.extend([("daily_basic",code),("daily",code)])
        elif kind=="sector":
            choices.append(("sw_daily" if code.endswith(".SI") else
                            "ths_daily" if code.endswith(".TI") else "index_daily",code))
    return choices[:22]


def viewed_funds(now,folder=ARCHIVE.parent):
    """Use only a short list of public chart codes. No visitor identifiers."""
    path=folder/"research.sqlite3"
    if not path.is_file():
        return ()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.1)) as db:
            rows=db.execute("""SELECT code FROM watched WHERE kind='fund' AND stamp BETWEEN ? AND ?
                            ORDER BY stamp DESC,code LIMIT 12""",
                            (now.timestamp()-86400,now.timestamp())).fetchall()
    except sqlite3.Error:
        return ()
    if not rows:
        return ()
    result=[]
    today=now.date().isoformat()
    for (code,) in rows:
        if not isinstance(code,str) or not CODE.fullmatch(code) or not code.endswith((".OF",".SH",".SZ")):
            continue
        found,listed=share_boundaries(folder.parent,code)
        if not (found or listed) or (found or listed)>today:
            continue
        if code.endswith(".OF"):
            result.append(("fund_nav",code))
        elif listed and listed<=today:
            result.extend([("fund_daily",code),("fund_nav",code)])
    return result[:12]


def etf_jobs(now, reference, viewed=()):
    """Current minutes are captured locally. Spend idle requests on missing
    minutes of benchmark ETFs and up to four viewed listings after the close."""
    day=etf_minutes.session_day(now)
    if not day or reference.get("trade_date")!=day:
        return
    if day==now.date().isoformat() and now.time()<time(15,10):
        return
    additional = [code for feed,code in viewed if feed=="fund_daily" and code not in ETF
                  and etf_minutes.CODE.fullmatch(code)]
    for code in (*ETF,*additional[:4]):
        q=(reference.get("items",{}).get(code) or {}).get("quote") or {}
        if q.get("as_of","")[:16]>=day+"T15:00" and etf_minutes.positive(q.get("price")):
            yield Job(etf_minutes.API,day,day,code)


def overseas_jobs(now, tails):
    """Download long segments once. Re-read a short overlap after each
    exchange close for delayed data, including across long weekends.
    """
    for code in ("HKTECH","HSI","HKAH","SPX","DJI","IXIC"):
        market=INDICES[code][1]
        closed=last_completed(market,now-timedelta(hours=1)).date()
        yield Job("index_global",START,"2021-12-31",code)
        prior=tails.get(code)
        if not prior or prior < "2022-01-01":
            yield Job("index_global","2022-01-01",closed.isoformat(),code)
        elif prior < closed.isoformat():
            start=max("2022-01-01",(date.fromisoformat(prior)-timedelta(days=8)).isoformat())
            yield Job("index_global",start,closed.isoformat(),code)


def overseas_receipts(db):
    tails={}
    for (tag,) in db.execute("""SELECT tag FROM receipts WHERE tag GLOB 'index_global/*'
                                AND status='ok' AND count>0"""):
        cells=tag.split("/")
        if len(cells)==4 and cells[1] in INDICES:
            tails[cells[1]]=max(cells[3],tails.get(cells[1],""))
    return tails


def overview_gaps(days, path):
    """Request both full-market cross sections only where the aggregate needs them.

    After Beijing opened, SH+SZ alone cannot supply the denominator of financing_pct.
    The same daily_basic scan also gives every eligible listing its dated valuation.
    Daily volume is a separate population. Fetch its companion day without substituting
    an exchange volume, and leave completeness checks to read_market.
    """
    from cycle_history import append_overview
    published={}
    append_overview(path,published,{})
    if not published:
        return [],[]
    caps=[]
    activity=[]
    for day in days:
        if day < "2021-11-15":
            continue
        row=published.get(day,{})
        if not row.get("market_cap"):
            caps.append(day)
        if not row.get("individual_volume"):
            activity.append(day)
    return caps,activity


def market_probes(caps,activity):
    # Check both edges before spending requests across the full gap.
    for feed,dates in (("daily_basic",caps),("daily",activity)):
        for d in dict.fromkeys(dates[:1]+dates[-1:]):
            for name in (feed,"daily" if feed=="daily_basic" else "daily_basic"):
                yield Job(name,d,d)


def domestic_windows(end):
    """Fixed twelve-year chunks retain the 2015 receipt and stay below 3,000 sessions."""
    for y in range(int(START[:4]),int(end[:4])+1,12):
        first=max(START,f"{y:04}-01-01")
        last=min(f"{y+11:04}-12-31",end)
        if first<=last:
            yield first,last


def job_plan(now, catalog, *, tails=None, recorded=frozenset()):
    end=previous_trading_day(now.date(),include_today=now.time() >= time(18,45))
    if not end:
        return
    end=end.isoformat()
    days=days_until(end)
    if not days:
        return
    anchors,weeks,rest=ranks(days)
    indices=list(dict.fromkeys((*CORE,*(c for c in catalog["index"] if c.endswith((".SH",".SZ"))))))
    sectors=catalog["sector"]
    sw=sorted(c for c in sectors if c.endswith(".SI"))
    tech=sorted((c for c,v in sectors.items() if c.endswith(".TI") and
                 any(t.casefold() in v.casefold() for t in (*TECH, "印制电路板","高速铜连接"))),
                key=lambda c:(not any(x in sectors[c].upper() for x in
                    ("PCB","印制电路板","CPO","光模块","半导体设备","算力","云计算","具身智能")),c))
    exchange=sorted(c for c in sectors if c.endswith((".SH",".SZ")) and c not in indices)
    # Reuse short daily work between refreshes. Never overwrite a known
    # history with a partly reported current session.
    for feed in ("daily_basic","daily","ths_daily","sw_daily","fund_daily","index_dailybasic"):
        yield Job(feed,end,end,retry=21600)
    yield from overseas_jobs(now,tails or {})
    viewed = viewed_funds(now)
    yield from etf_jobs(now,read_packet(PUBLIC/"etf-liquidity.json"),viewed)
    def asset(feed,code):
        # Source ceiling for the domestic endpoints is 3,000 rows or more.
        # The first segment is fixed when it reaches its end, never rolls.
        for first,last in domestic_windows(end):
            tag="/".join((feed,code,first))
            yield Job(feed,first,last,code,tag=tag,retry=(60*86400 if last>=end else DONE))
    for code in indices[:10]:
        for feed in ("index_daily","index_dailybasic"):
            yield from asset(feed,code)
    for code in ("600519.SH","000001.SZ","300750.SZ","601318.SH","600036.SH"):
        for feed in ("daily_basic","daily"):
            yield from asset(feed,code)
    for code in ETF:
        yield from asset("fund_daily",code)
    for code in ("006327.OF","006328.OF","006329.OF","006330.OF"):
        yield from asset("fund_nav",code)
    for feed,code in recent_assets(now,catalog):
        yield from asset(feed,code)
    for feed,code in viewed:
        yield from asset(feed,code)
    for c in sw:
        yield from asset("sw_daily",c)
    # Only a same-session, catalogued theme is eligible for early service.
    # The ranking selects symbols, never supplies the chart's close.
    hot=read_packet(PUBLIC/"sector-hot.json")
    featured={}
    if hot.get("trade_date")==end and isinstance(hot.get("items"),list):
        for entry in hot["items"][:10]:
            code=entry.get("code") if isinstance(entry,dict) else None
            if isinstance(code,str) and code.endswith(".TI") and code in sectors:
                featured[code]=True
    for c in dict.fromkeys([*tech[:36],*featured]):
        yield from asset("ths_daily",c)
    # Country-wide aggregates: 45 sessions fit both exchange paging limits.
    # The most recent three years already have audited native details, also
    # collected here so that the long series has no moving boundary.
    yield from fanout([slices("margin",days,340),slices("daily_info",days,45),slices("sz_daily_info",days,45)])
    for code in indices[10:]:
        for feed in ("index_daily","index_dailybasic"):
            yield from asset(feed,code)
    # A daily exchange price and the issuer's NAV are independent series.
    # Ask for both under the exact listed share class, including QDII.
    # A listing can have a NAV from inception but prices only from listing.
    for code in ETF:
        yield from asset("fund_nav",code)
    focus=tuple(focused_funds(STATE/"request-usage",end))
    for feed,code in focus:
        yield from asset(feed,code)
    # Finish the wider range once the core listings, linked funds and
    # actively traded trackers are covered. Never convert suffixes.
    for feed,code in focus:
        if feed=="fund_daily" and code not in ETF:
            yield from asset("fund_nav",code)
    caps,activity=overview_gaps(days,PUBLIC/"market-fundamentals.json")
    yield from market_probes(caps,activity)
    def month_jobs():
        for day in anchors:
            for feed in ("daily_basic","daily","fund_daily","ths_daily","fund_nav"):
                yield Job(feed,day,day)
    # From the first BJ session onward a full daily_basic cross-section
    # is needed for the financing denominator. Give this a separate turn
    # so receipt counts for unrelated, paginated fund snapshots cannot
    # hold up the aggregate or all the same-day stock valuations.
    def cap_jobs():
        for day in dispersed(caps):
            yield Job("daily_basic",day,day)
    def leader_jobs():
        # Daily continuity is required for the 5/10/20-session observations.
        # A verified directory, not a search query, supplies each code.
        names=representative_stocks(PUBLIC/"trends.json",catalog,end,TECH)
        for feed in ("daily","daily_basic"):
            for code in names:
                yield from asset(feed,code)
    def index_jobs():
        for code in exchange:
            yield from asset("index_daily",code)
        if not warmed:
            yield from more_technology()
    def more_technology():
        for code in tech[36:]:
            if code not in featured:
                yield from asset("ths_daily",code)
    def remaining_sectors():
        if warmed:
            yield from more_technology()
        # Use the provider's industry, theme and style families round-robin.
        # Put a price series ahead of its total-return counterpart.
        names=set(c for c in sectors if c.endswith(".TI"))-set(tech)-set(featured)
        grouped=defaultdict(list)
        for code in sorted(names,key=lambda s:(s.endswith("R.TI"),s)):
            grouped[code[:3]].append(code)
        order=dict.fromkeys(("881","885","886","884","700","703",*grouped))
        for code in fanout([grouped[k] for k in order]):
            yield from asset("ths_daily",code)
    def outstanding(jobs):
        for job in jobs:
            if job.key() not in recorded:
                yield job
    # Long, paged snapshots used to keep every non-featured theme behind
    # thousands of unrelated requests. Once the featured series are warm,
    # allow one theme and one capitalization snapshot before the two long
    # feeds. Alternate those two to preserve progress after a timeout.
    warmed=archive_interval(now)==3 and any(
        key.startswith("ths_daily/") and ".TI/" in key for key in recorded)
    if warmed:
        long=(month_jobs(),index_jobs()) if now.minute%2 else (index_jobs(),month_jobs())
        lanes=(leader_jobs(),remaining_sectors(),cap_jobs(),*long)
    else:
        lanes=(leader_jobs(),index_jobs(),month_jobs(),cap_jobs())
    yield from fanout([outstanding(jobs) for jobs in lanes])
    # A complete quarter of daily changes makes the 20/60-session
    # windows usable for infrequently viewed stocks and funds too.
    for day in reversed(days[-66:]):
        for feed in ("daily","fund_daily","daily_basic","ths_daily"):
            yield Job(feed,day,day)
    # Obtain both sides of each remaining breadth snapshot.
    def volume_jobs():
        for day in dispersed(activity):
            yield Job("daily",day,day)
            yield Job("daily_basic",day,day)
    yield from volume_jobs()
    # Fill observations across all years, not one complete year at a time.
    for day in dispersed(weeks):
        for feed in ("daily_basic","daily","fund_daily"):
            yield Job(feed,day,day)
    # The old queue stopped at month-end for most off-exchange funds.
    # Continue the full-market history, interleaving more expensive NAV days
    # with the OHLC and valuation work. Each completed day is resumed once.
    def dates(feed,selected):
        for d in dispersed(selected):
            yield Job(feed,d,d)
    groups=[dates("daily_basic",rest),dates("daily",rest),dates("fund_daily",rest),
            dates("fund_nav",weeks)]
    if not warmed:
        groups.insert(3,remaining_sectors())
    yield from fanout(groups)
    yield from dates("fund_nav",rest)


def recent_jobs(now, catalog):
    """Small incremental hands-off updates survive missed jobs and holidays."""
    end=previous_trading_day(now.date(),include_today=now.time()>=time(18,45))
    if not end:
        return
    days=days_until(end.isoformat())
    if len(days)<12:
        return
    for feed in EXCHANGES:
        yield Job(feed,days[-12],days[-1],retry=21600)
    for day in days[-4:]:
        for feed in ("daily_basic","daily","ths_daily","sw_daily","fund_daily","index_dailybasic"):
            yield Job(feed,day,day)
    for code in dict.fromkeys((*CORE,*catalog["index"])):
        if code.endswith((".SH",".SZ")):
            yield Job("index_daily",days[-12],days[-1],code)
    for day in days[-3:-1]:
        yield Job("fund_nav",day,day,retry=28800)


def alias_archive(db, catalog, now):
    """One previously verified alternate CSI code at most per idle run.

    The original .SH receipt remains untouched and eligible for a normal
    retry. Never infer an alias for another series by changing its suffix.
    """
    if archive_interval(now)!=3:
        return
    from closing_universe import CSI, MIN_DIRECT_OVERLAP
    from cycle_issuer_history import reference
    end=previous_trading_day(now.date(),include_today=now.hour>=21)
    if not end:
        return
    for code,alias in CSI.items():
        if code not in catalog.get("sector",{}):
            continue
        for segment,last in reversed(list(domestic_windows(end.isoformat()))):
            entry=db.execute("SELECT status FROM receipts WHERE tag=?",
                             ("index_daily/"+code+"/"+segment,)).fetchone()
            tag="csi_alias/"+code+"/"+segment
            if not entry or entry[0]!="empty" or db.execute(
                    "SELECT 1 FROM receipts WHERE tag=? AND retry>?",(tag,now.timestamp())).fetchone():
                continue
            first=segment
            if segment!=START:
                # Carry the original proof across the year boundary, even if
                # the old .SH code has not been published since November.
                known=reference(STATE/"asset-research/research.sqlite3",code)
                anchors=sorted(d for d,(_,direct) in known.items() if direct and d<=last)
                if len(anchors)<MIN_DIRECT_OVERLAP:
                    continue
                first=min(first,anchors[-MIN_DIRECT_OVERLAP])
            retry=DONE if last<end.isoformat() else 86400 if segment!=START else 60*86400
            yield Job("index_daily",first,last,alias,tag=tag,retry=retry)
            return


def alias_rows(job, rows, path):
    from closing_universe import CSI, MIN_DIRECT_OVERLAP, continuous_sessions
    from cycle_issuer_history import reference
    code=next((code for code,alias in CSI.items() if alias==job.symbol),None)
    windows=list(domestic_windows(job.last))
    segment=windows[-1][0] if windows else ""
    if (not code or not segment or not START<=job.first<=segment
            or job.key()!="csi_alias/"+code+"/"+segment):
        raise _Failure("unexpected_symbol")
    if not rows:
        return {}
    if any(not isinstance(row,dict) or row.get("ts_code")!=job.symbol for row in rows):
        raise _Failure("unexpected_symbol")
    known=reference(path,code)
    values=normalize("index_daily",[dict(row,ts_code=code) for row in rows],
                     job.first,job.last,symbol=code)
    points=values.get(code,[])
    prices={p[0]:p[1] for p in points}
    overlap=known.keys() & prices.keys()
    if (len(prices)!=len(rows) or sum(known[d][1] for d in overlap)<MIN_DIRECT_OVERLAP
            or any(abs(prices[d]-known[d][0])>.001 for d in overlap)):
        raise _Failure("unconfirmed_csi_code")
    if segment!=START and not continuous_sessions(job.first,job.last,prices):
        raise _Failure("unconfirmed_csi_change")
    for point in points:
        before=previous_trading_day(point[0])
        previous=prices.get(before.isoformat()) if before else None
        if (not point[-1] or point[2] is None or
                (previous and abs(previous-point[-1])>.001) or
                abs(100*(point[1]/point[-1]-1)-point[2])>.01):
            raise _Failure("unconfirmed_csi_change")
    return values


def options(db, now, catalog, disabled):
    recorded = {t for (t,) in db.execute("SELECT tag FROM receipts WHERE retry>?", (now.timestamp(),))}
    visited = set()
    plan=job_plan(now,catalog,tails=overseas_receipts(db),recorded=recorded)
    # Current snapshots always go first. On a cold start load core
    # benchmarks, representative ETFs and linked funds before older batches.
    for tasks in (islice(plan,78),recent_jobs(now,catalog),alias_archive(db,catalog,now),plan):
        for job in tasks:
            tag = job.key()
            if (job.feed=="ths_daily" and not job.symbol and job.last==now.date().isoformat()):
                # Today's publication has dedicated post-release slots.
                continue
            if job.feed in disabled or tag in visited or tag in recorded:
                continue
            visited.add(tag)
            yield job


def closing_publication(db,now):
    """One cross-section after each scheduled THS cut (19:20, 21:00).
    Retries after an empty earlier release are separate from transport
    backoff. An empty second check must never erase a valid first one.
    https://tushare.pro/document/2?doc_id=260
    """
    if now.time()<SECTOR_RELEASES[0] or not is_trading_day(now.date()):
        return
    day=now.date().isoformat()
    job=Job("ths_daily", day, day, retry=DONE)
    prior=db.execute("SELECT updated,retry,status,count FROM receipts WHERE tag=?",(job.key(),)).fetchone()
    if not prior:
        return job
    updated,retry,status,count=prior
    stamp=datetime.fromtimestamp(updated,now.tzinfo)
    if status not in ("ok","empty"):
        return job if now.timestamp()>=retry else None
    slots=list(SECTOR_RELEASES)
    if status!="ok" or not count:
        slots.extend(SECTOR_RECHECKS)
    if any(stamp.time()<slot<=now.time() for slot in slots):
        return job


def publish_current_rows(job, rows, catalog, now, folder):
    if job.feed!="ths_daily" or job.symbol or job.first!=job.last or job.last!=now.date().isoformat():
        return 0
    from sector_directory import reference, publish_reference
    values=reference(rows,job.last,now,catalog.get("sector",{}))
    if not values["quotes"]:
        return 0
    path=folder/"sector-reference.json"
    return len(values["quotes"]) if publish_reference(path,values) else 0


def archive_blocked(now, ledger, *, publishing=False):
    """Off-session index recovery owns :55. Some source bars never include
    the opening clock tick. A pending index retry should reserve its slot,
    not every other slot for 24 hours. Keep all other quote gaps protected.
    """
    if protected_session(now) or now.second >= 47 or now.second < 2:
        return True
    # Scheduled whole-market rechecks at 19:00, 20:00, 21:00 and their
    # catch-up pass at :18. They retain the shared gate for their requests.
    if now.hour in (19,20,21) and now.minute in (0,18):
        return True
    # A due, single-call same-day close is itself quote recovery. The
    # background archive must still yield to the same priority ledger.
    return not publishing and urgent_gaps(ledger,now,include_index_minutes=False)


class ArchiveClient(_Client):
    request_fields={**REQUEST_FIELDS, etf_minutes.API:etf_minutes.FIELDS}
    publishing=False

    def reserve(self,api,options):
        now=shanghai_now()
        path=os.environ.get("RADAR_SERVICE_GATE_FILE","")
        if not path or archive_blocked(now, STATE/"recovery/gaps.sqlite3",
                                       publishing=self.publishing and api=="ths_daily"):
            raise _Failure("live_work_first",deferred=True)
        gate=Path(path)
        if not self.publishing and (flow_waiting(now,gate) or
                repair_turn(now,gate) and is_trading_day(now.date()) is True):
            raise _Failure("live_work_first",deferred=True)
        # Do not wait for live jobs. Admission only locks out other work for
        # the atomic reservation. A slow archive response never holds the gate.
        with idle_lock(gate.with_suffix(".lock")),idle_lock(gate.with_suffix(".quotes.lock")):
            stamp=now.timestamp()
            state=_read()
            recent,_=_window(state,stamp)
            interval=max(self.interval,archive_interval(now,publishing=self.publishing))
            if (stamp-state.get("last",0)<interval+.18 or
                    len(recent)>=max(0,read_policy()["limit_60s"]-3)):
                raise _Failure("shared_spacing",deferred=True)
            cool,gap,reason,event=reserve_request(api,interval,.001,**options)
            if cool or reason or gap or event is None:
                raise _Failure("shared_spacing",deferred=True)
        return event


def enqueue_receipt(db,job,now,status,count,retry):
    stamp=int(now.timestamp())
    db.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
               (job.key(),stamp,stamp+retry,count,status))


def retry_job(db,job,now,exc):
    """Transport interruptions and unavailable data have separate schedules.
    The shared service cooldown and any provider Retry-After still win.
    """
    network = exc.code in TRANSIENT and not exc.provider_reason
    if network:
        prior=db.execute("SELECT status,retry-updated FROM receipts WHERE tag=?",(job.key(),)).fetchone()
        delay=prior[1] if prior and prior[0] in TRANSIENT else 0
        wait=180 if not delay else 600 if delay<600 else 1800 if delay<1800 else 7200
    else:
        wait=1200 if exc.code=="rate_limited" else 21600
    wait=max(wait,exc.retry_seconds or 0)
    # Keep only stable, older cross-section pages on a short interruption.
    # Recent NAV filings can shift their page boundaries as they arrive.
    stable=(now.date()-date.fromisoformat(job.last)).days>=30
    if not (network and stable and wait<=600):
        db.execute("DELETE FROM pages WHERE tag=?",(job.key(),))
    enqueue_receipt(db,job,now,exc.code,0,wait)
    return wait


def archive_timeout(db,job,now,interval):
    """Give a due, interrupted history job more time only in a quiet slot.
    After admission the archive holds neither network lock. Never change the
    release schedule, retry deadline, page cursor, or request count here.
    """
    if interval!=3 or now.second>=40:
        return 16
    previous=db.execute("SELECT status,retry FROM receipts WHERE tag=?",(job.key(),)).fetchone()
    if previous and previous[0] in TRANSIENT and previous[1]<=now.timestamp():
        # Leave time to save the page before the next minute's service.
        return min(28,56-now.second)
    return 16


def resume(db,job):
    partial=db.execute("SELECT at FROM pages WHERE tag=? ORDER BY at DESC LIMIT 1",(job.key(),)).fetchone()
    if partial:
        return Job(job.feed,job.first,job.last,job.symbol,job.tag,partial[0],job.retry)
    return job


def snapshots(db,job,rows):
    """End at the first short page. Never publish a partial or repeated batch."""
    size=PAGES.get(job.feed)
    if job.symbol or size is None:
        if len(rows)>=3000 and job.symbol and job.feed!="fund_nav":
            raise _Failure("truncated_series")
        return rows
    if len(rows)>size or job.offset>=size*16:
        raise _Failure("truncated_snapshot")
    tag=job.key()
    if len(rows)==size:
        first=rows[0].get("ts_code") or ""
        if db.execute("SELECT 1 FROM pages WHERE tag=? AND first_code=?",(tag,first)).fetchone():
            raise _Failure("repeated_page")
        db.execute("INSERT INTO pages VALUES (?,?,?,?)",(tag,job.offset+size,first,pack(rows)))
        return None
    if job.offset:
        whole=[]
        for (body,) in db.execute("SELECT body FROM pages WHERE tag=? ORDER BY at",(tag,)):
            whole.extend(unpack(body))
        if len(whole)!=job.offset:
            raise _Failure("incomplete_pages")
        whole.extend(rows)
        return whole
    return rows


def store(db,job,rows,now):
    stamp=int(now.timestamp())
    feed=job.feed
    rows=snapshots(db,job,rows)
    if rows is None:
        return "page"
    if feed==etf_minutes.API:
        count=etf_minutes.archive(job.symbol,job.first,rows,read_packet(PUBLIC/"etf-liquidity.json"),now)
        enqueue_receipt(db,job,now,"ok" if count else "empty",count,DONE if count else 21600)
        return count
    if feed in EXCHANGES:
        series=sheets(feed,rows,job.first,job.last)
        if len(rows)>=2000 or (len(series)<1 and rows):
            raise _Failure("invalid_exchange_range")
        save_market(db,feed,series)
        count=len(series)
    else:
        alias=feed=="index_daily" and job.symbol.endswith(".CSI")
        if alias:
            values=alias_rows(job,rows,STATE/"asset-research/research.sqlite3")
        else:
            values=normalize(feed,rows,job.first,job.last,symbol=job.symbol,today=now.date().isoformat())
        count=sum(map(len,values.values()))
        if feed in ("daily","daily_basic") and not job.symbol and rows:
            try:
                market=crossed(feed,rows,job.first)
            except _Failure as exc:
                if exc.code!="incomplete_cross_section":
                    raise
                from cycle_sparse import observe
                pair=observe(db,job,rows,now)
                if pair is None:
                    raise
                if not pair:
                    retry_job(db,job,now,exc)
                    return "awaiting_verified_pair"
                # Both samples and their receipts enter the same transaction.
                for source,(total,parts) in pair.items():
                    original=Job(source,job.first,job.last)
                    save_market(db,source,{job.first:total})
                    pending(db,source,original.key(),stamp,parts)
                    db.execute("DELETE FROM pages WHERE tag=?",(original.key(),))
                    enqueue_receipt(db,original,now,"ok",sum(map(len,parts.values())),original.retry)
                return sum(map(len,pair[feed][1].values()))
            save_market(db,feed,{job.first:market})
        if job.symbol or feed=="index_dailybasic":
            save_parts(db,"index_csi_alias" if alias else feed,stamp,values)
        elif values:
            pending(db,feed,job.key(),stamp,values)
    db.execute("DELETE FROM pages WHERE tag=?",(job.key(),))
    recent=(now.date()-date.fromisoformat(job.last)).days<10
    if feed=="index_global" and recent and max(
            (r[0] for r in values.get(job.symbol,())),default="") < job.last:
        # Do not turn a repeated last trading day into a permanent success.
        enqueue_receipt(db,job,now,"lagging",count,3600)
        return count
    if count:
        wait=job.retry
    elif job.symbol:
        wait=7*86400
    else:
        wait=7200 if recent else 14*86400
    enqueue_receipt(db,job,now,"ok" if count else "empty",count,wait)
    return count


def cached_nav(db, now, folder=None, *, limit=2):
    """Reuse terminal NAV receipts from the disclosure worker.

    Read a small number of days per pass. checked_at is newer after a late
    filing or correction, even if the number of rows hasn't changed.
    """
    import fund_nav_cache as nav
    from pipeline.funds import _Failure as NavFailure

    folder = folder or nav.CACHE
    today = now.date().isoformat()
    seen = dict(db.execute("SELECT name,value FROM metadata WHERE name LIKE 'nav/%'"))
    count = tried = 0
    sessions = set(days_until(today))
    # Back off an invalid snapshot for an hour so it cannot starve
    # older complete days. Any newly published version bypasses the delay.
    for path in sorted(folder.glob("fund_nav-????-??-??"),reverse=True):
        if tried>=limit:
            break
        day = path.name[9:]
        if not START<=day<=today or day not in sessions:
            continue
        marker = "nav/"+day
        verified = (path/nav.PART).is_file()
        receipt = path/(nav.PART if verified else "complete.json")
        if not receipt.is_file():
            continue
        def snapshot_version():
            # Multiple pages can be created during one filesystem clock tick.
            # Preserve chronological ordering but distinguish atomic replacements,
            # a new terminal page and a validated receipt with the same mtime.
            from hashlib import blake2b
            current = (path/nav.PART).is_file()
            files = ([path/nav.PART] if current else
                     [path/"complete.json", *sorted(path.glob("[0-9]*.json"))])
            stamps = []
            for f in files:
                info = f.stat()
                stamps.append((f.name,info.st_mtime_ns,info.st_ino,info.st_size,info.st_ctime_ns))
            tag = blake2b(repr(stamps).encode(),digest_size=8).digest()
            return max(s[1] for s in stamps), int.from_bytes(tag,"big",signed=True), current
        try:
            version, generation, current = snapshot_version()
        except OSError:
            continue
        if verified != current:
            continue
        previous = seen.get(marker,0)
        if previous>version or (previous==version and seen.get(marker+"/generation",generation)==generation):
            continue
        retry = marker+"/retry"
        if (seen.get(retry,0) > int(now.timestamp()) and seen.get(marker+"/failed")==version
                and seen.get(marker+"/failed-generation")==generation):
            continue
        with db:
            db.executemany("INSERT OR REPLACE INTO metadata VALUES(?,?)",
                           [(retry,int(now.timestamp()+3600)),(marker+"/failed",version),
                            (marker+"/failed-generation",generation)])
        tried += 1
        try:
            if verified:
                batch = nav.verified(path,day,now)
                if not batch:
                    continue
                raw = batch[1]
            else:
                raw = nav.legacy(path)
            if not raw or len(raw)>NAV_PAGE*16:
                continue
            # Reject a mismatched day and quarantine individual duplicate
            # disclosures. A fund's different share classes stay independent.
            rows = nav.normalize(raw,day,now.date(),ambiguous=set())
            values = normalize("fund_nav",rows.values(),day,day,today=today)
            if not values or snapshot_version()!=(version,generation,verified):
                continue
        except (OSError,ValueError,TypeError,KeyError,AttributeError,_Failure,NavFailure):
            continue
        j = Job("fund_nav",day,day)
        old = db.execute("SELECT count FROM receipts WHERE tag=?", (j.key(),)).fetchone()
        if old and old[0] and len(values)<.95*old[0]:
            continue
        with db:
            pending(db,j.feed,j.key(),int(now.timestamp()),values)
            db.execute("DELETE FROM pages WHERE tag=?",(j.key(),))
            db.executemany("INSERT OR REPLACE INTO metadata VALUES(?,?)",
                           [(marker,version),(marker+"/generation",generation)])
            db.execute("DELETE FROM metadata WHERE name IN (?,?,?)",
                       (retry,marker+"/failed",marker+"/failed-generation"))
            enqueue_receipt(db,j,now,"ok",len(values),DONE)
        count += len(values)
        del raw, rows, values
    if count:
        print("NAV local",count,flush=True)
    return count


def flush_due(db,now,*,force=False):
    sizes={"stock_valuation":12,"fund_nav":5,"daily":18,"daily_basic":18,"fund_daily":30,"sw_daily":25,"ths_daily":30}
    total=0
    for feed,n,first in db.execute("SELECT feed,count(*),min(created) FROM pending GROUP BY feed").fetchall():
        limit=sizes.get(feed,15)
        if force or n>=limit or now.timestamp()-first>600:
            with db:
                total+=flush(db,feed,limit=limit,all_rows=True)
    return total


def setup(db):
    db.executescript(SCHEMA+"""
    CREATE TABLE IF NOT EXISTS pages (
        tag TEXT, at INTEGER, first_code TEXT, body BLOB, PRIMARY KEY(tag,at)
    ) WITHOUT ROWID;
    PRAGMA synchronous=NORMAL;
    PRAGMA busy_timeout=1500;
    PRAGMA cache_size=-12288;
    """)
    if db.execute("PRAGMA user_version").fetchone()[0]==0:
        # Old workers classified network errors as six-hour data errors.
        # Adjust only those local waits once. API/host gates live separately.
        with db:
            db.execute("""UPDATE receipts SET retry=updated+180
                          WHERE status='transport_error' AND retry=updated+21600""")
            db.execute("PRAGMA user_version=1")
    if db.execute("PRAGMA user_version").fetchone()[0]==1:
        # Earlier archives discarded issuer-reported P/Es in loss periods.
        # Repeat only the affected original jobs on normal low-priority slots.
        with db:
            db.executemany("UPDATE receipts SET retry=0 WHERE tag=? AND status='ok'",
                [("index_dailybasic/"+c+"/"+START,) for c in ("000987.SH","000006.SH","399998.SZ")])
            db.execute("PRAGMA user_version=2")
    if db.execute("PRAGMA user_version").fetchone()[0]==2:
        # A previous parser rejected retrospective BJ labels outright.
        # Recheck only an unmatched local count failure while its independent
        # valuation page is still fresh. Never touch transport/provider waits.
        with db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sparse_checks'").fetchone():
                from cycle_sparse import TTL
                db.execute("""UPDATE receipts SET retry=updated WHERE tag IN (
                    SELECT q.tag FROM sparse_checks s
                    JOIN receipts q ON q.tag='daily//'||s.day||'/'||s.day
                    JOIN receipts v ON v.tag='daily_basic//'||s.day||'/'||s.day
                    WHERE s.feed='daily_basic' AND s.day<'2021-11-15' AND s.body IS NOT NULL
                      AND v.status='incomplete_cross_section' AND v.updated=s.checked
                      AND q.status='incomplete_cross_section' AND q.retry=q.updated+21600
                      AND abs(q.updated-s.checked)<=?
                      AND strftime('%s','now')-s.checked BETWEEN 0 AND ?
                      AND NOT EXISTS (SELECT 1 FROM sparse_checks x WHERE x.day=s.day AND x.feed='daily')
                      AND NOT EXISTS (SELECT 1 FROM market m WHERE m.day=s.day AND m.feed IN ('daily','daily_basic'))
                )""",(TTL,TTL))
            db.execute("PRAGMA user_version=3")


def identify(db,now):
    values=db.execute("""SELECT substr(tag,1,instr(tag,'/')-1) AS api,status,count(*),sum(count)
                          FROM receipts GROUP BY api,status""").fetchall()
    publish(ARCHIVE/"status.json", {"checked":now.isoformat(timespec="seconds"), "stats":values})


def collect(db,seconds=52,*,announce=None):
    deadline=monotonic()+seconds
    now=shanghai_now()
    flush_due(db,now)
    closing=closing_publication(db,now)
    if archive_blocked(now,STATE/"recovery/gaps.sqlite3",publishing=bool(closing)):
        return
    catalog=inputs()
    if not closing and now.second<=12:
        # Allow at most one auxiliary read. Historical turnover requires
        # exact board membership, and never uses an index's own turnover.
        try:
            settled=False
            if now.minute%5==4:
                import cni_closes
                settled=cni_closes.step(db,STATE,now)
            if not settled and now.minute%5!=4 and now.minute%4!=3:
                import cycle_issuer_history
                settled=cycle_issuer_history.step(db,STATE,catalog["sector"],now)
            if not settled:
                if now.minute%2==0:
                    import cycle_index_repair
                    codes=dict.fromkeys((*CORE,*catalog["index"]))
                    cycle_index_repair.step(db,codes,now)
                else:
                    import cycle_exchange_repair
                    cycle_exchange_repair.step(db,now)
        except (OSError,sqlite3.Error,ValueError,TypeError,KeyError,AttributeError) as exc:
            print("archive verification deferred",type(exc).__name__,flush=True)
    if now.minute%4==1:
        try:
            etf_minutes.trim(now)
        except (sqlite3.Error,OSError) as exc:
            print("ETF cleanup deferred",type(exc).__name__,flush=True)
    disabled={api for api in ArchiveClient.request_fields if gate_state(api)[0]>0}
    if not closing:
        disabled.update(slow_history_feeds(now,_read,"cycle_collect"))
    tasks=iter((closing,)) if closing else options(db,now,catalog,disabled)
    good=bad=0
    current=waiting=None
    while monotonic()<deadline:
        if current is not None and current.feed in disabled:
            current=None
        if current is None:
            current=next((j for j in tasks if j.feed not in disabled),None)
            # Give at most one intervening task a turn. If it was another
            # NAV, keep reading the first snapshot before opening the next.
            if waiting is not None and (current is None or current.feed==waiting.feed):
                current,waiting=waiting,current
        if current is None:
            flush_due(db,shanghai_now(),force=True)
            break
        now=shanghai_now()
        if protected_session(now) or now.second>=47:
            break
        job=resume(db,current)
        interval=archive_interval(now,publishing=bool(closing))
        cool,gap,reason=gate_state(job.feed,interval,bulk=True)
        if cool:
            if reason=="local_rate_limit":
                break
            disabled.add(job.feed)
            current,waiting=waiting,None
            continue
        # A due fund or industry page can otherwise lose the entire minute
        # to other sweeps, leaving no time for the older stock minutes either.
        # A request under cooldown never reaches this bounded advisory turn.
        if announce and interval==3 and gap<=6.5 and monotonic()+gap+.2<deadline:
            announce(now)
        if gap>0:
            if monotonic()+gap+.2>=deadline:
                break
            sleep(gap+.20)
            continue
        try:
            timeout=archive_timeout(db,job,now,interval)
            client=ArchiveClient("",{"max_requests":1,"timeout_seconds":timeout,"budget_seconds":timeout+4,
                                      "min_interval_seconds":interval},now)
            client.publishing=bool(closing)
            rows=client.request_primary(job.feed,job.params(),bulk=True)
            with db:
                result=store(db,job,rows,now)
            if closing and result:
                try:
                    count=publish_current_rows(job,rows,catalog,now,PUBLIC)
                    print("published THS closes",job.last,count,flush=True)
                except (OSError,ValueError) as exc:
                    print("current quotes waiting",type(exc).__name__,flush=True)
            print(job.key(),job.offset,result,flush=True)
            good+=1
            if result!="page":
                current,waiting=waiting,None
            elif (waiting is None and job.feed=="fund_nav" and not job.symbol and
                  (now.date()-date.fromisoformat(job.last)).days>=30):
                # Only an older, stable page can yield. Recent filings shift
                # as new disclosures arrive. Offsets stay durable in pages.
                current,waiting=None,current
            del rows
        except _Failure as exc:
            if exc.deferred:
                if exc.code=="live_work_first":
                    break
                sleep(.72)
                continue
            bad+=1
            with db:
                wait=retry_job(db,job,now,exc)
            print(job.key(),job.offset,"retry",exc.code,exc.provider_reason or "",wait,flush=True)
            if exc.host or exc.code=="rate_limited" or bad>=2:
                break
            disabled.add(job.feed)
            current,waiting=waiting,None
        flush_due(db,shanghai_now())
    if good or bad:
        identify(db,shanghai_now())


def spare_stock_minutes(state,now,*,clock=shanghai_now,pause=sleep):
    """Share existing night worker, priority ledger, ordinary gate and admission locks."""
    if not (now.hour>=22 or now.hour<7):
        return
    import stock_minute_backfill as backfill
    path=os.environ.get("RADAR_SERVICE_GATE_FILE","")
    if not path:
        return
    def gate(instant):
        if archive_blocked(instant,state/"recovery/gaps.sqlite3") or flow_waiting(instant,Path(path)):
            return True,0
        cool,gap,_=gate_state(backfill.API,archive_interval(instant),bulk=True)
        return cool,gap
    def request(instant,args):
        class MinuteClient(ArchiveClient):
            request_fields={backfill.API:backfill.FIELDS}
        # Match a normal archive read when there is room. Preserve the
        # :55 reference slot even if the last permitted batch starts at :39.
        timeout=min(16,48-instant.second)
        client=MinuteClient("",{"max_requests":1,"timeout_seconds":timeout,"budget_seconds":timeout+3,
                             "min_interval_seconds":archive_interval(instant)},instant)
        return client.request_primary(backfill.API,args,bulk=True)
    if not backfill.slot(now):
        # Wait once, without reserving the relay or announcing a turn. An
        # active foreground repair keeps priority even after its fixed slot.
        target=backfill.after_reserved(now)
        if target is None or gate(now)[0] or not backfill.candidates(state,now):
            return
        pause((target-now).total_seconds())
        now=clock()
        if not target<=now<target.replace(second=40) or not backfill.slot(now) or gate(now)[0]:
            return
    backfill.run(state,now,request,gate)


def run():
    ARCHIVE.mkdir(parents=True,exist_ok=True)
    now=shanghai_now()
    # Nightly OTC and exchange directory publications arrive after the stock
    # board stops. Only rebuild the local lookup when the inputs have changed.
    if not protected_session(now) and now.minute%5==2:
        try:
            market_directory.refresh(STATE,PUBLIC/"equities")
        except (OSError,ValueError,TypeError) as exc:
            print("search refresh deferred",type(exc).__name__,flush=True)
    if shutil.disk_usage(ARCHIVE).free<4_000_000_000:
        print("low disk space")
        return
    try:
        with idle_lock(ARCHIVE/"collector.lock"),closing(sqlite3.connect(DATABASE,timeout=2)) as db:
            setup(db)
            if not protected_session(now):
                try:
                    cached_nav(db,now)
                except (OSError,ValueError,sqlite3.Error) as exc:
                    print("NAV merge deferred",type(exc).__name__,flush=True)
            if not protected_session(now):
                try:
                    count=cache_stock_values(db,now,ARCHIVE.parent/"valuation-history")
                    if count:
                        print("valuation local",count,flush=True)
                except (OSError,ValueError,sqlite3.Error) as exc:
                    print("valuation merge deferred",type(exc).__name__,flush=True)
            with history_turn(STATE,publish) as announce:
                collect(db,announce=announce)
            # A separate, bounded local cache after higher-priority collection.
            # No source writes, private request slots or new systemd services.
            if (now.hour>=19 or now.hour<7) and now.minute%15==7:
                try:
                    import stock_minute_books
                    stock_minute_books.maintain(STATE,now)
                except (OSError,sqlite3.Error,ValueError,TypeError) as exc:
                    print("minute book deferred",type(exc).__name__,flush=True)
            # Archive only older days, only after the regular queue has yielded.
            remaining=shanghai_now()
            if remaining.replace(second=0,microsecond=0)==now.replace(second=0,microsecond=0):
                try:
                    spare_stock_minutes(STATE,remaining)
                except (OSError,sqlite3.Error,ValueError,TypeError) as exc:
                    print("minute archive unavailable",type(exc).__name__,flush=True)
    except _Failure as exc:
        print("defer",exc.code)


if __name__=="__main__":
    run()
