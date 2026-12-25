"""Build supplemental PE and yield curves from *already disclosed* portfolios.

Keep each report period independently so new filings cannot revise earlier
knowledge. Only the private cache is written, not the original stock records.
The report-day weights and 70% rule match fund_valuation.holding_metrics.
"""
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, timedelta
import gc
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import time

from cycle_history import FIELDS, unpack, pack, finite, valid_date, sqlite_read
from fund_valuation import day, portfolios, FUND, MIN_WEIGHT
from issuer_series import ROOT
from pipeline.calendar import previous_trading_day, shanghai_now
from relay_common import STATE
from research_valuation import read_packet

STOCK = re.compile(r"\d{6}\.(?:SH|SZ|BJ)")
SCHEMA = """
CREATE TABLE curves(code TEXT PRIMARY KEY,ann TEXT NOT NULL,body BLOB NOT NULL) WITHOUT ROWID;
CREATE TABLE facts(name TEXT PRIMARY KEY,body TEXT NOT NULL) WITHOUT ROWID;
"""
MAX_AGE=140
STOCK_COLS={feed:(FIELDS[feed].index('pe_ttm')+1,FIELDS[feed].index('dv_ttm')+1)
            for feed in ("daily_basic","stock_valuation")}


def directory(state):
    result={}
    for file in ("public-funds.json","public-otc-funds.json"):
        rows=read_packet(state/"request-usage"/file).get("funds")
        if not rows:
            raise ValueError("incomplete fund directory")
        for r in rows:
            if FUND.fullmatch(r["code"]):
                result[r["code"]]=day(r.get("found_date")) or ""
    return result


def calendar(first,last):
    d=date.fromisoformat(first)
    days=[]
    while d.isoformat()<=last:
        if valid_date(d.isoformat()):
            days.append(d.isoformat())
        d+=timedelta(days=1)
    return days


def observations(db,stock,first,last):
    result={}
    # A dated valuation receipt is usable before the cycle archive catches
    # up. Never let a prior corrected/partial receipt overwrite daily_basic.
    primary=set()
    for feed,(p,y) in STOCK_COLS.items():
        for blob, in db.execute("SELECT body FROM parts WHERE symbol=? AND feed=? ORDER BY batch",(stock,feed)):
            for row in unpack(blob):
                d=row[0]
                if d<first or d>last or not valid_date(d):
                    continue
                if feed=="daily_basic":
                    primary.add(d)
                    pe,dv=result.get(d,(None,None))
                elif d in primary:
                    continue
                else:
                    pe=dv=None
                if len(row)>p and finite(row[p]):
                    pe=row[p] if row[p]>0 else None
                if len(row)>y and finite(row[y]):
                    dv=row[y] if 0<=row[y]<=100 else None
                result[d]=(pe,dv)
    return result


@contextmanager
def stock_snapshot(path):
    """Pin one read transaction for the quarter, including committed WAL rows."""
    for attempt in range(3):
        try:
            db=sqlite_read(path)  # mode=ro, never immutable on the live collector
            try:
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA cache_size=-12000")
                db.execute("BEGIN")
                db.execute("SELECT 1 FROM parts LIMIT 1").fetchone()
            except BaseException:
                db.close()
                raise
            break
        except sqlite3.OperationalError as exc:
            if attempt==2 or getattr(exc,"sqlite_errorcode",0) & 255 not in (
                    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_CANTOPEN):
                raise
            time.sleep(1+attempt)
    with closing(db):
        yield db


def build_matrix(state,stocks,days):
    import numpy as np
    times={v:k for k,v in enumerate(days)}
    column={s:i for i,s in enumerate(sorted(stocks))}
    grid=np.full((len(stocks),len(days),2),np.nan,dtype=np.float64)
    first,last=days[0],days[-1]
    known=0
    with stock_snapshot(state/"asset-research/cycles/cycles.sqlite3") as db:
        for code,i in column.items():
            raw=observations(db,code,first,last)
            for d,(pe,dv) in raw.items():
                grid[i,times[d]]=(pe,dv)
            if raw:
                known+=1
            if i%1200==1199:
                print("stock matrix",i+1,len(column),flush=True)
    totals=np.isfinite(grid).any(axis=2).sum(axis=0)
    if known<max(1,len(stocks)*.45) or not len(totals) or max(totals)<1:
        raise ValueError("insufficient dated stock data")
    active=[j for j,n in enumerate(totals) if n>=.7*max(totals)]
    if not active:
        raise ValueError("no full sessions")
    print("matrix",known,"of",len(stocks),"sessions",len(active),days[active[0]],days[active[-1]],flush=True)
    return column,[days[i] for i in active],grid[:,active,:]


def weighted(weights,bars):
    """Shape is [stock, day, metric]. Losses and unknown yields are not zeros."""
    import numpy as np
    weights=np.asarray(weights,dtype=np.float64)
    pe,dv=bars[:,:,0],bars[:,:,1]
    mask_pe=np.isfinite(pe)&(pe>0)
    mask_dv=np.isfinite(dv)&(dv>=0)&(dv<=100)
    valid_pe=weights@mask_pe
    valid_dv=weights@mask_dv
    profit=weights@np.divide(1.,pe,out=np.zeros_like(pe),where=mask_pe)
    dividend=weights@np.where(mask_dv,dv,0.)
    out_pe=np.divide(valid_pe,profit,out=np.full_like(profit,np.nan),where=(profit>0)&(valid_pe+1e-12>=MIN_WEIGHT))
    out_dv=np.divide(dividend,valid_dv,out=np.full_like(dividend,np.nan),where=valid_dv+1e-12>=MIN_WEIGHT)
    return out_pe,out_dv,valid_pe,valid_dv


def curve(portfolio,period,found,columns,days,matrix):
    from bisect import bisect_left
    import numpy as np
    updates=sorted((ann,basket) for (p,ann),basket in portfolio.items() if p==period and p<=ann)
    running={}
    rows=[]
    for i,(ann,changes) in enumerate(updates):
        running.update(changes)
        start=bisect_left(days,max(ann,found))
        end=bisect_left(days,updates[i+1][0]) if i+1<len(updates) else len(days)
        if end<=start:
            continue
        total=sum(running.values())
        if not total:
            continue
        matches=[(columns[stock],value/total) for stock,value in running.items() if stock in columns]
        if not matches or sum(v for k,v in matches)+1e-12<MIN_WEIGHT:
            continue
        idx,weights=zip(*matches)
        pe,dv,pct_pe,pct_dv=weighted(weights,matrix[np.asarray(idx),start:end,:])
        for j,d in enumerate(days[start:end]):
            a=round(float(pe[j]),4) if np.isfinite(pe[j]) else None
            b=round(float(dv[j]),4) if np.isfinite(dv[j]) else None
            if a is not None or b is not None:
                rows.append([d,a,b,ann,round(float(pct_pe[j])*100,1),round(float(pct_dv[j])*100,1)])
    return rows

def facts(path):
    if not path.is_file():
        return {}
    with closing(sqlite_read(path)) as db:
        r=db.execute("SELECT body FROM facts WHERE name='period'").fetchone()
        return json.loads(r[0]) if r else {}


def build(period,*,state=STATE,output=ROOT,cache=None,through=None,force=False):
    started=time.monotonic()
    stamp=day(period)
    if not stamp or stamp[5:] not in ("03-31","06-30","09-30","12-31"):
        raise ValueError("invalid holdings quarter")
    suffix=stamp.replace("-","")
    cache=cache or state/"fund-valuations/cache"
    root=output/"holdings"
    root.mkdir(parents=True,exist_ok=True)
    path=root/(suffix+".sqlite3")
    now=shanghai_now()
    asof=through or str(previous_trading_day(now.date(),include_today=now.hour>=17))
    last=min(asof,str(date.fromisoformat(stamp)+timedelta(days=MAX_AGE)))
    if stamp>=last:
        return
    before=facts(path)
    expected=previous_trading_day(last,include_today=True)
    if (not force and expected and before.get("through","")>=last and
            before.get("last","")>=str(expected)):
        return before
    funds=directory(state)
    portfolio=portfolios(cache,funds,asof,only=suffix)
    if not portfolio:
        raise ValueError("no reported portfolios")
    stocks={s for entries in portfolio.values() for details in entries.values() for s in details if STOCK.fullmatch(s)}
    first=min(ann for entries in portfolio.values() for p,ann in entries if p==stamp)
    if first>last:
        return
    sessions=calendar(first,last)
    if not sessions:
        return
    print("portfolios",stamp,len(portfolio),len(stocks),first,last,flush=True)
    columns,days,matrix=build_matrix(state,stocks,sessions)
    counts=Counter()
    with TemporaryDirectory(dir=root,prefix=".build-") as work:
        temp=Path(work)/path.name
        with closing(sqlite3.connect(temp)) as db:
            db.executescript(SCHEMA)
            for code,data in sorted(portfolio.items()):
                ann=min(k[1] for k in data)
                rows=curve(data,stamp,funds[code],columns,days,matrix)
                counts["reports"]+=1
                counts["rows"]+=len(rows)
                for k,index in (("pe",1),("dv",2)):
                    n=sum(r[index] is not None for r in rows)
                    counts[k+"_funds"]+=int(n>0)
                    counts[k+"_days"]+=n
                # Also record empty curves. This marks the previous quarter's
                # weights as superseded even if current stock coverage is low.
                db.execute("INSERT INTO curves VALUES (?,?,?)",(code,ann,pack(rows)))
            info=dict(period=stamp,first=days[0],last=days[-1],through=last,sessions=len(days),**counts)
            if (info["rows"]<=0 or info["last"]<before.get("last","")
                    or any(info[k]<before.get(k,0)*.98 for k in ("reports","pe_days","dv_days"))):
                raise ValueError("holding input regression, keeping prior archive")
            db.execute("INSERT INTO facts VALUES ('period',?)",(json.dumps(info),))
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                raise ValueError("invalid holding archive")
        temp.replace(path)
    print("published holdings",info,round(time.monotonic()-started,1),flush=True)
    return info


def recent(*,state=STATE,output=ROOT,force=False):
    cache=state/"fund-valuations/cache"
    periods=sorted({p.name.split("-")[1] for pattern in ("portfolio-*","batches-*","disclosures-*","seed-*")
                   for p in cache.glob(pattern) if day(p.name.split("-")[1])},reverse=True)
    for stamp in periods[:3]:
        if day(stamp)>shanghai_now().date().isoformat():
            continue
        # Let the existing daily collector finish its outstanding partitions.
        receipt=read_packet(cache/("coverage-"+stamp+".json"))
        if receipt and receipt.get("state")!="ready":
            continue
        try:
            build(stamp,state=state,output=output,force=force)
        except (OSError,ValueError,sqlite3.Error) as exc:
            print("holdings deferred",stamp,type(exc).__name__,str(exc)[:70],flush=True)
        gc.collect()


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,default=ROOT)
    parser.add_argument("--period")
    parser.add_argument("--cache",type=Path)
    parser.add_argument("--force",action="store_true")
    args=parser.parse_args()
    if args.period:
        build(args.period,output=args.output,cache=args.cache,force=args.force)
    else:
        recent(output=args.output,force=args.force)
