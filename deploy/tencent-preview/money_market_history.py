"""Manual, bounded backfill of dated money fund observations. No timer or credentials."""
from calendar import monthrange
from contextlib import closing
from datetime import date, timedelta
import fcntl
import sqlite3
import time

from fund_history import STATE
import money_market_disclosures as cash
from pipeline.calendar import previous_trading_day, shanghai_now


def dates(today):
    """Prefer a point in each year, then close the half- and quarter-year gaps."""
    end=today-timedelta(days=14)
    if end>=date(2015,1,5):
        yield "2015-01-05"
    for months in ((12,),(6,),(3,9)):
        for year in range(2015,end.year+1):
            for month in months:
                last=date(year,month,monthrange(year,month)[1])
                if last>end:
                    continue
                trading=previous_trading_day(last,include_today=True)
                if trading and trading.month==month:
                    yield trading.isoformat()


def window(now):
    # Leave daily releases and the morning ingest alone, including on holidays.
    until=now.replace(hour=7,minute=25,second=0,microsecond=0)
    if now.hour>=23:
        until+=timedelta(days=1)
    return max(0,(until-now).total_seconds())


def sample(db, funds, day, rows, stable, checked):
    if not rows or any(not isinstance(r,dict) or r.get("valuationDate")!=day for r in rows):
        raise ValueError("unexpected disclosure dates")
    if (date.fromisoformat(checked[:10])-date.fromisoformat(day)).days<14:
        raise ValueError("only historical disclosures")
    # A retired class may have been suppressed even though it is included in
    # the total page count. Keep real observations, never mark a short run full.
    if not cash.clean(day,rows,funds):
        raise ValueError("no eligible shares")
    return cash.ingest(db,funds,day,rows,checked,stable)


def main(state=STATE):
    start=shanghai_now()
    budget=window(start)
    if budget<900:
        print("Outside the history window",flush=True)
        return
    limit=time.monotonic()+budget
    funds=cash.eligible(state)
    path=state/cash.DB
    path.parent.mkdir(exist_ok=True,parents=True)
    with path.with_suffix(".lock").open("a") as lock, closing(sqlite3.connect(path,timeout=4)) as db:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cash.init(db)
        for day in dates(start.date()):
            if db.execute("SELECT 1 FROM snapshots WHERE day=? AND records>0",(day,)).fetchone():
                continue
            if limit-time.monotonic()<910 or window(shanghai_now())<910:
                break
            # No new request after an upstream denial or an unexpected payload.
            time.sleep(10)
            rows,stable=cash.pages(day,limit,spacing=10)
            if not rows:
                print(day,"empty",flush=True)
                continue
            if not stable:
                # The public daily table occasionally omits active classes.
                # Use its exact six-digit filter for selected early listings only.
                known={r.get("code") for r in rows if r.get("gainPer")}
                for number in ("000198","159001","511990"):
                    if number in known or number not in funds or limit-time.monotonic()<30:
                        continue
                    time.sleep(10)
                    reply=cash.fetch(day,0,number)
                    block=reply.get("aaData")
                    if not isinstance(block,list) or len(block)>cash.PAGE_SIZE:
                        raise ValueError("unexpected class page")
                    rows.extend(r for r in block if r.get("code")==number and r.get("valuationDate")==day)
            checked=shanghai_now().isoformat()
            count=sample(db,funds,day,rows,stable,checked)
            print(day,"reports",len(rows),"matched",count,"stable",stable,flush=True)


if __name__=="__main__":
    main()
