"""Off-session publisher for daily PE and yield **chart** supplements.

The normal quote and account services do not fetch or recompute any series.
A failed issuer request must not prevent publishing the other verified data.
"""
from contextlib import contextmanager
from datetime import time as clock, timedelta
import fcntl
import gc
from pathlib import Path
import time

from benchmark_yields import publish_benchmarks
import cni_yields
import holding_series
import issuer_series as csi
from issuer_series import ROOT
from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from relay_common import STATE


@contextmanager
def exclusive(root,task):
    root.mkdir(exist_ok=True,parents=True,mode=0o700)
    with (root/("."+task+".lock")).open("a") as fd:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def available(now):
    """Hours before the local 08:40 cut-off, or after close and reconciliation."""
    session=is_trading_day(now.date())
    if session is None or (session and clock(8,40)<=now.time()<clock(17,10)):
        return 0
    until=now.replace(hour=8,minute=40,second=0,microsecond=0)
    if until<=now:
        until+=timedelta(days=1)
    return int((until-now).total_seconds())


def update(root=ROOT,state=STATE):
    now=shanghai_now()
    budget=min(5400,available(now)-240)
    target=previous_trading_day(now.date(),include_today=now.time()>=clock(17,10))
    if budget<180 or not target:
        print("daily supplements outside collection window",flush=True)
        return
    end=time.monotonic()+budget
    with exclusive(root,'daily') as locked:
        if not locked:
            return
        def run(label,job):
            try:
                return job()
            except Exception as exc:
                # Some providers may be temporarily unavailable. Do not leak
                # a request or its query parameters to systemd.
                print("supplement deferred",label,type(exc).__name__,flush=True)
            finally:
                gc.collect()
        run("holdings",lambda:holding_series.recent(state=state,output=root))
        if end-time.monotonic()>180:
            run("CNI",lambda:cni_yields.collect(root,str(target)))
        # Publish the most frequently followed instruments without waiting
        # for the tail of the catalog. Never overlap with another batch.
        def issuers(keys,limit):
            if not keys or end-time.monotonic()<=60:
                return
            csi.collect(cache=root,state=state,keys=keys,interval=2.2,
                        deadline=min(limit,end-time.monotonic()))
        run("CSI priority",lambda:issuers(csi.PRIORITY,650))
        run("priority curves",lambda:publish_benchmarks(root,state))
        pending=[key for key in csi.candidates(state) if key not in csi.PRIORITY and key not in cni_yields.PAIRS]
        run("CSI",lambda:issuers(pending,budget))
        publish_benchmarks(root,state)


if __name__=="__main__":
    update()
