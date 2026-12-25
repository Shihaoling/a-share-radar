"""Session-local chart storage for listed ETFs.

Real-time data reuses the *existing* validated exchange snapshots. A minute
is a timestamp bucket, never a promise that an ETF traded at its start.
The idle archive may replace a sample with a confirmed minute close.
Chart requests never start a collection or fetch an external URL.
"""
from contextlib import closing
from datetime import date, datetime, time, timedelta
import math
from pathlib import Path
import re
import sqlite3

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from pipeline.stock_api import _Failure
from relay_common import STATE

FILE = "etf-minutes.sqlite3"
API = "etf_mins"
FIELDS = "ts_code,trade_time,close,open,high,low,vol,amount"
CODE = re.compile(r"(?:5[0-9]{5}\.SH|1[0-9]{5}\.SZ)")
# Index by minute first: a whole market tick touches only a few adjacent
# pages. A single read uses at most 242 indexed probes, never a table scan.
SLOTS = (*range(570,691), *range(780,901))
MARKS = ",".join(str(v) for v in SLOTS)
SOURCES = {1:"tencent",2:"rt_etf_k",3:API}
# Only issuer-confirmed exceptions, keyed by *trading date*. A late first
# tick alone is not evidence of a suspension. Keep the exchange's actual
# minute timestamps, including the first full minute after trading resumes.
OPENING_HALTS = {
    ("159941.SZ","2026-12-21"): ("10:30",
        "https://www.gffunds.com.cn/jjgg/zdsj/202612/P020261221313263045479.pdf"),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS points(
    day TEXT NOT NULL, slot INTEGER NOT NULL, code TEXT NOT NULL,
    second INTEGER NOT NULL, price REAL NOT NULL, prior REAL, origin INTEGER NOT NULL,
    PRIMARY KEY(day,slot,code)
) WITHOUT ROWID;
"""
UPSERT = """
INSERT INTO points VALUES(?,?,?,?,?,?,?)
ON CONFLICT(day,slot,code) DO UPDATE SET
 second=excluded.second,price=excluded.price,
 prior=coalesce(excluded.prior,points.prior),origin=excluded.origin
WHERE excluded.origin>points.origin OR
      (excluded.origin=points.origin AND excluded.second>=points.second
       AND (excluded.second<>points.second OR excluded.price<>points.price
            OR (points.prior IS NULL AND excluded.prior IS NOT NULL)))
"""


def positive(n):
    return type(n) in (float,int) and math.isfinite(n) and 0<n<1e7


def session_day(now):
    """Switch at 09:30 even before the first tick. No stale chart as live."""
    now=shanghai_now(now)
    today=now.date()
    if is_trading_day(today) is None:
        return None
    d=previous_trading_day(today,include_today=now.time()>=time(9,30))
    return d.isoformat() if d else None


def connect(path):
    db=sqlite3.connect(path,timeout=.24)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.executescript(SCHEMA)
        return db
    except BaseException:
        db.close()
        raise


def save(records, state):
    if not records:
        return 0
    with closing(connect(state/"relay"/FILE)) as db,db:
        db.executemany(UPSERT,sorted(records,key=lambda r:r[:3]))
        return db.total_changes


def sampled(packet, now):
    """One actual timestamp per minute, per symbol. No lunch/auction padding."""
    now=shanghai_now(now)
    day=now.date().isoformat()
    if (packet.get("source")!="rt_etf_k" or packet.get("trade_date")!=day
            or is_trading_day(now.date()) is not True):
        return
    for code,data in packet.get("items",{}).items():
        if not isinstance(code,str) or not CODE.fullmatch(code) or not isinstance(data,dict):
            continue
        q=data.get("quote")
        if not isinstance(q,dict) or not positive(q.get("price")):
            continue
        try:
            stamp=datetime.fromisoformat(q["as_of"])
            if not stamp.tzinfo or stamp.utcoffset()!=timedelta(hours=8) or stamp>now:
                continue
        except (KeyError,ValueError,TypeError):
            continue
        slot=stamp.hour*60+stamp.minute
        if stamp.date()!=now.date() or not (570<=slot<=690 or 780<=slot<=900):
            continue
        prior=q.get("pre_close")
        origin=1 if data.get("source")=="tencent" or q.get("source")=="tencent" else 2
        yield day,slot,code,stamp.second,q["price"],prior if positive(prior) else None,origin


def record(packet,now,*,state=STATE):
    """An archive failure cannot prevent publishing current ETF quotes."""
    try:
        return save(list(sampled(packet,now)),state)
    except (sqlite3.Error,OSError,TypeError,ValueError,AttributeError) as exc:
        print("ETF sampling deferred",type(exc).__name__,flush=True)
        return 0


def archive(code,day,rows,reference,now,*,state=STATE):
    """Backfill only the last completed day with same-symbol control prices."""
    now=shanghai_now(now)
    if not CODE.fullmatch(code) or not rows:
        return 0
    if (not is_trading_day(day) or day>now.date().isoformat() or
            (day==now.date().isoformat() and now.time()<time(15,5))):
        raise _Failure("unknown_etf_session")
    q=(reference.get("items",{}).get(code) or {}).get("quote") or {}
    stamp=q.get("as_of","")
    if (reference.get("trade_date")!=day or not stamp.startswith(day+"T")
            or stamp[11:16]<"15:00" or not positive(q.get("price"))):
        raise _Failure("etf_reference_pending")
    prior=q.get("pre_close")
    records={}
    for r in rows:
        if not isinstance(r,dict) or r.get("ts_code")!=code:
            raise _Failure("unexpected_etf_symbol")
        try:
            at=datetime.fromisoformat(r["trade_time"])
        except (ValueError,TypeError,KeyError):
            raise _Failure("invalid_etf_time") from None
        slot=at.hour*60+at.minute
        if (at.date().isoformat()!=day or slot not in SLOTS or at.second or at.microsecond
                or (at.tzinfo and at.utcoffset()!=timedelta(hours=8))):
            raise _Failure("unexpected_etf_time")
        p=r.get("close")
        low,high=r.get("low"),r.get("high")
        if not all(positive(v) for v in (p,low,high)) or not low<=p<=high:
            continue
        if slot in records and records[slot][4]!=p:
            raise _Failure("conflicting_etf_bar")
        records[slot]=(day,slot,code,0,p,prior if positive(prior) else None,3)
    if 900 not in records or abs(records[900][4]-q["price"])>.00051:
        raise _Failure("unverified_etf_close")
    save(list(records.values()),state)
    return len(records)


def trim(now,*,state=STATE):
    """Expire one small block outside trading; retain the last three sessions."""
    path=state/"relay"/FILE
    if not path.is_file():
        return
    day=session_day(now)
    if not day:
        return
    start=previous_trading_day(date.fromisoformat(day))
    keep=previous_trading_day(start) if start else None
    if not keep:
        return
    with closing(connect(path)) as db, db:
        row=db.execute("SELECT day,slot FROM points ORDER BY day,slot LIMIT 1").fetchone()
        if row and row[0]<keep.isoformat():
            db.execute("DELETE FROM points WHERE day=? AND slot<?",(row[0],row[1]+20))


def packet(code,now,*,state=STATE):
    if not CODE.fullmatch(code):
        return None
    now=shanghai_now(now)
    d=session_day(now)
    output=dict(schema=1,kind="etf-intraday",code=code,date=d,points=[],previous_close=None)
    path=state/"relay"/FILE
    if not d or not path.is_file():
        return output
    last=(now.hour*3600+now.minute*60+now.second) if d==now.date().isoformat() else 86400
    prior=None
    conflict=False
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=.3)) as db:
        for slot,sec,px,ref,origin in db.execute(
                f"""SELECT slot,second,price,prior,origin FROM points
                    WHERE day=? AND code=? AND slot IN ({MARKS}) ORDER BY slot""",(d,code)):
            if slot*60+sec>last or origin not in SOURCES or not positive(px):
                continue
            if positive(ref):
                if prior and abs(ref-prior)>.00051:
                    conflict=True
                prior=ref
            clock=f"{slot//60:02d}:{slot%60:02d}:{sec:02d}"
            output["points"].append([clock,px,SOURCES[origin]])
    if not conflict:
        output["previous_close"]=prior
    halt=OPENING_HALTS.get((code,d))
    if halt and output["points"] and output["points"][0][0][:5]>=halt[0]:
        output.update(resumed_at=halt[0],notice_url=halt[1])
    return output
