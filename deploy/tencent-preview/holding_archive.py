"""Bounded, resumable backfill of earlier quarters, separate from current inputs.

Use only the existing primary client, request gate, immutable fund partitions,
date/ticker checks and completed pages. No historical reconstruction from a
fund's current holdings. Preserve verified raw reports for subsequent audits.
"""
from datetime import date, timedelta
import gc
from pathlib import Path
import shutil
import sqlite3
import time

from daily_valuations import available, exclusive
from fund_valuation_sources import portfolio_plan, pages, quarter
from holding_series import build, facts
from issuer_series import ROOT
from pipeline.calendar import shanghai_now
from pipeline.funds import _Failure
from relay_common import STATE
from relay_quotes import publish

FIRST="20140930"  # the last filing already observable at the beginning of 2015
MIN_FREE=8*1024**3


def quarters(today):
    p=quarter(today)
    while p>=FIRST:
        yield p
        d=date(int(p[:4]),int(p[4:6])-2,1)-timedelta(days=1)
        p=d.strftime("%Y%m%d")


def ingest(period,root,state,until):
    work=root/"reports"
    plan=portfolio_plan(period,work,state,historical=True)
    path=work/("batches-"+period)
    def pending():
        return [i for i in range(len(plan)) if not (path/f"{i:05d}"/"complete.json").exists()]
    def progress(phase="collecting",**detail):
        remaining=len(pending())
        result=dict(period=period,groups=len(plan),complete=len(plan)-remaining,remaining=remaining,
                    phase=phase,checked_at=shanghai_now().isoformat(timespec="seconds"),**detail)
        publish(work/("coverage-"+period+".json"),result)
        print("archive",period,result["complete"],"/",len(plan),flush=True)
    waiting=pending()
    progress()
    last_update = time.monotonic()
    try:
        for pos,i in enumerate(waiting):
            # Checkpoint the pagination itself, even for large annual filings.
            while not (path/f"{i:05d}"/"complete.json").exists():
                if time.monotonic()>=until or shutil.disk_usage(root).free<MIN_FREE:
                    return False
                pages("fund_portfolio",{"period":period,"ts_code":",".join(plan[i])},
                      path/f"{i:05d}",4,1800)
                time.sleep(2)
                # Annual filings can span many pages per group. Report real
                # progress during that group without changing the fetch rate.
                if time.monotonic()-last_update >= 120:
                    progress(group=i, pages=len(list((path/f"{i:05d}").glob("[0-9]*.json"))))
                    last_update = time.monotonic()
            if pos%20==19:
                progress()
                last_update = time.monotonic()
    finally:
        progress()
    if pending() or time.monotonic()>=until:
        return False
    # Download receipts alone do not prove the curves were published. Retry
    # the local build next time without downloading complete partitions again.
    progress("building")
    try:
        stats=build(period,state=state,cache=work,output=root)
    except (sqlite3.Error,ValueError,OSError) as exc:
        progress("deferred",reason=getattr(exc,"sqlite_errorname",type(exc).__name__))
        raise
    if not stats:
        progress("deferred",reason="missing_sessions")
        return False
    progress("published",archive=stats)
    return True


def backfill(root=ROOT,state=STATE):
    now=shanghai_now()
    budget=min(4200,available(now)-900)
    if budget<300:
        print("historical reports outside quiet window",flush=True)
        return
    until=time.monotonic()+budget
    with exclusive(root,"archive") as acquired:
        if not acquired:
            return
        completed=0
        for period in quarters(now.date()):
            if completed>=3 or time.monotonic()>=until or shutil.disk_usage(root).free<MIN_FREE:
                break
            # The newest two quarters always belong to the regular job.
            end=date(int(period[:4]),int(period[4:6]),int(period[-2:]))
            if (now.date()-end).days<=140:
                continue
            try:
                if facts(root/"holdings"/(period+".sqlite3")):
                    continue
                with exclusive(root,"daily") as idle:
                    if not idle:
                        return
                    if not ingest(period,root,state,until):
                        return
                completed+=1
            except _Failure as exc:
                print("historical reports deferred",period,exc.code,flush=True)
                return
            except (ValueError,OSError,sqlite3.Error) as exc:
                print("historical input unavailable",period,getattr(exc,"sqlite_errorname",type(exc).__name__),flush=True)
                # Surface persistent database failures to the service monitor.
                if isinstance(exc,sqlite3.Error):
                    raise
                return
            gc.collect()


if __name__=="__main__":
    backfill()
