"""Sealed, read-only intraday price books for completed mainland stock sessions.

The short-lived recovery tables remain the source of truth. This separate
cache retains up to 60 trading dates and never initiates a network request.
Each file is created privately and only swapped in after verification.
"""
from collections import Counter
from contextlib import closing
from datetime import date,datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import time
import zlib

from pipeline.calendar import shanghai_now,previous_trading_day,is_trading_day
from market_clock import LABELS
from relay_quotes import publish

N=60
FOLDER="minute-books"
INDEX="sessions.json"
CODE=re.compile(r"\d{6}\.(?:SH|SZ|BJ)")
DAY=re.compile(r"20\d\d-\d\d-\d\d")
MIN_FREE=8*1024**3
SCHEMA=1
MARKER="stock_minute_close"
EXPECTED=tuple(LABELS)
BUCKETS=frozenset(EXPECTED)
FORMAT="""
CREATE TABLE instrument(
    code TEXT PRIMARY KEY,
    body BLOB NOT NULL,
    checksum TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE receipt(body TEXT NOT NULL);
"""


def valid_day(d):
    try:
        return (isinstance(d,str) and DAY.fullmatch(d) is not None
                and is_trading_day(date.fromisoformat(d)) is True)
    except ValueError:
        return False


def positive(n):
    return type(n) in (int,float) and math.isfinite(n) and 0<n<1e12


def latest(now):
    now=shanghai_now(now)
    return previous_trading_day(now.date(),include_today=now.hour>=15)


def horizon(now):
    end=latest(now)
    dates=[]
    while end and len(dates)<N:
        dates.append(end.isoformat())
        end=previous_trading_day(end)
    return dates


def read_only(path,*,sealed=False):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro"+("&immutable=1" if sealed else ""),
                       uri=True,timeout=.15)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA cache_size=-4096")
    return db


def digest(code,day,blob):
    return hashlib.sha256((day+"/"+code).encode("ascii")+blob).hexdigest()


CLOSE_ANCHORS=("14:58","14:59","15:00")
OBSERVED="session_observation"


def close_witness(code,day,prices,settled,ticks,reported):
    """A carried-forward BJ minute may omit the closing print. Never infer it.

    Require three separately retained exact-time records, two matched preceding
    minute bars, and the actual 15:00 observation matching the daily close.
    Retain the conflicting print with its evidence inside the checksummed book.
    """
    if (not code.endswith(".BJ") or not positive(reported) or reported!=prices[-2]
            or abs(reported-settled)<.0001 or not isinstance(ticks,list) or len(ticks)!=3):
        return False
    for point,hm,value in zip(ticks,CLOSE_ANCHORS,(*prices[-3:-1],settled)):
        if (not isinstance(point,list) or len(point)!=4 or point[0]!=code
                or point[1]!=day+"T"+hm or point[2]!=day+"T"+hm+":00+08:00"
                or not positive(point[3]) or point[3]!=value):
            return False
    return True


def decode(code,day,blob,stamp):
    if not isinstance(blob,bytes) or len(blob)>16384 or digest(code,day,blob)!=stamp:
        raise ValueError("price checksum mismatch")
    inflater=zlib.decompressobj()
    plain=inflater.decompress(blob,16385)
    if len(plain)>16384 or not inflater.eof or inflater.unused_data:
        raise ValueError("unexpected compressed size")
    values=json.loads(plain)
    proof=None
    if isinstance(values,dict):
        if set(values)!={"source","ticks","reported","values"} or values["source"]!=OBSERVED:
            raise ValueError("bad minute evidence")
        proof=values
        values=proof["values"]
    if not isinstance(values,list) or len(values)!=len(EXPECTED)+3:
        raise ValueError("bad slot count")
    previous,opening,settled,*prices=values
    if (previous is not None and not positive(previous)
            or opening is not None and not positive(opening)
            or not positive(settled) or not all(map(positive,prices))
            or abs(settled-prices[-1])>=.0001):
        raise ValueError("invalid minute prices")
    result=dict(previous_close=previous,opening=opening,close=settled,prices=prices)
    if proof is not None:
        if (prices[-1]!=settled or not close_witness(code,day,prices,settled,proof["ticks"],proof["reported"])):
            raise ValueError("unverified closing observation")
        result.update(close_source=OBSERVED,close_at=proof["ticks"][-1][2])
    return result


def sound_scope(item):
    if "venues" not in item:
        return True
    return (item.get("venues")==["SH","SZ"] and type(item.get("eligible")) is int
            and 0<item["stocks"]<item["eligible"]<=100000)


def receipt(path,day):
    if path.is_symlink() or not path.is_file() or not valid_day(day):
        return
    try:
        with closing(read_only(path,sealed=True)) as db:
            (raw,)=db.execute("SELECT body FROM receipt").fetchone() or (None,)
            meta=json.loads(raw)
        if (meta["schema"]==SCHEMA and meta["day"]==day and meta["source"]==MARKER
                and type(meta["stocks"]) is int and 0<meta["stocks"]<=meta["eligible"]<=100000
                and meta["minutes"]==meta["stocks"]*240 and len(meta["signature"])==64 and sound_scope(meta)):
            return meta
    except (ValueError,KeyError,TypeError,sqlite3.Error,OSError):
        return


def references(db,day):
    """Each retained code needs both a complete job and its own official close."""
    totals=db.execute("""SELECT DISTINCT rows FROM coverage
         WHERE kind='stock' AND day=? AND complete=1 AND rows>0""",(day,)).fetchall()
    if len(totals)!=1:
        return
    eligible=totals[0][0]
    if type(eligible) is not int or not 0<eligible<=100000:
        return
    readings={}
    signature=hashlib.sha256((day+"/"+str(eligible)).encode())
    for code,attempted,close,prior in db.execute("""
         SELECT j.code,j.attempted,b.close,b.pre_close FROM stock_history_jobs j
         JOIN bars b ON b.kind='stock' AND b.code=j.code AND b.day=j.day
         WHERE j.day=? AND j.coverage=240 AND j.outcome='complete'
         ORDER BY j.code""",(day,)):
        if not CODE.fullmatch(code) or not positive(close):
            continue
        prior=prior if positive(prior) else None
        signature.update(repr((code,attempted,close,prior)).encode("ascii"))
        readings[code]=(close,prior)
    if not readings or len(readings)>eligible:
        return
    return eligible,readings,signature.hexdigest()


def sessions(db,day):
    """Stream one instrument at a time by the source primary key."""
    previous=None
    samples={}
    for code,clock,v in db.execute("""
        SELECT code,minute,close FROM stock_history_minutes WHERE day=? ORDER BY code,minute""",(day,)):
        if previous!=code:
            if previous is not None:
                yield previous,samples
            previous=code
            samples={}
        if clock in BUCKETS or clock=="09:30":
            samples[clock]=v
    if previous is not None:
        yield previous,samples


def build(source,folder,day,now,ref,*,deadline=None):
    """Caller holds a consistent read snapshot. A failed build leaves prior files alone."""
    if not valid_day(day) or day not in horizon(now):
        raise ValueError("outside verified archive range")
    eligible,quotes,signature=ref
    path=folder/(day+".sqlite3")
    old=receipt(path,day)
    counts=Counter()
    with TemporaryDirectory(prefix=".seal-",dir=folder) as temp:
        tmp=Path(temp)/path.name
        with closing(sqlite3.connect(tmp)) as writer:
            writer.executescript("PRAGMA cache_size=-4096;"+FORMAT)
            with writer:
                for i,(code,samples) in enumerate(sessions(source,day)):
                    if deadline and not i%64 and time.monotonic()>deadline:
                        raise TimeoutError("archive time budget")
                    if code not in quotes:
                        continue
                    prices=[samples.get(m) for m in EXPECTED]
                    if not all(map(positive,prices)):
                        counts["incomplete"]+=1
                        continue
                    settled,prior=quotes[code]
                    if abs(settled-prices[-1])>=.0001:
                        counts["close_mismatch"]+=1
                        continue
                    opening=samples.get("09:30")
                    if not positive(opening):
                        opening=None
                    blob=zlib.compress(json.dumps([prior,opening,settled,*prices],separators=(",",":"),
                                                  allow_nan=False).encode(),2)
                    writer.execute("INSERT INTO instrument VALUES (?,?,?)",(code,blob,digest(code,day,blob)))
                    counts["stocks"]+=1
                n=counts["stocks"]
                if not n or old and old["stocks"]>n:
                    raise ValueError("refuse reduced book")
                meta=dict(schema=SCHEMA,day=day,source=MARKER,stocks=n,minutes=n*240,
                          eligible=eligible,signature=signature,checked_at=shanghai_now(now).isoformat(timespec="seconds"))
                writer.execute("INSERT INTO receipt VALUES (?)",(json.dumps(meta),))
            if (writer.execute("PRAGMA quick_check").fetchall()!=[("ok",)]
                    or writer.execute("SELECT count(*) FROM instrument").fetchone()[0]!=n):
                raise ValueError("unfinished price book")
        tmp.chmod(0o600)
        if receipt(tmp,day)!=meta:
            raise ValueError("missing book receipt")
        os.replace(tmp,path)
    return meta


def reconcile(folder,now):
    """Only this module's own sealed books outside the rolling window may expire."""
    through=horizon(now)
    if not through:
        return
    dates={}
    for day in through:
        p=folder/(day+".sqlite3")
        if info:=receipt(p,day):
            dates[day]={k:info[k] for k in ("stocks","minutes","eligible","signature","checked_at")}
            if "venues" in info:
                dates[day]["venues"]=info["venues"]
    if not dates:
        return
    index=folder/INDEX
    doc=dict(schema=SCHEMA,source=MARKER,sessions=dates)
    try:
        before=json.loads(index.read_bytes())
    except (ValueError,OSError):
        before={}
    if before!=doc:
        publish(index,doc)
    if len(through)==N:
        for path in folder.glob("????-??-??.sqlite3"):
            day=path.stem
            if DAY.fullmatch(day) and day<through[-1] and receipt(path,day):
                path.unlink()
    return len(dates)


def build_one(dbpath,folder,day,now,*,deadline=None):
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    if not valid_day(day) or day not in horizon(now):
        return
    with closing(read_only(dbpath)) as source:
        source.execute("BEGIN")
        ref=references(source,day)
        if not ref:
            return
        old=receipt(folder/(day+".sqlite3"),day)
        if old and old["signature"]==ref[-1] and old["stocks"]==len(ref[1]):
            return
        return build(source,folder,day,now,ref,deadline=deadline)


def maintain(state,now,*,budget=18):
    """One low-priority local pass after a cycle run, never on the live path."""
    if not (now.hour>=19 or now.hour<7) or now.minute%15!=7:
        return
    private=Path(state)/"asset-research"
    src=private/"research.sqlite3"
    if not src.is_file() or shutil.disk_usage(private).free<MIN_FREE:
        return
    deadline=time.monotonic()+budget
    folder=private/FOLDER
    folder.mkdir(mode=0o700,exist_ok=True)
    with closing(read_only(src)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='stock_history_jobs'").fetchone():
            return
        available={r[0] for r in db.execute("SELECT DISTINCT day FROM stock_history_jobs WHERE coverage=240")}
    # Give the day nearest eviction the first pass, then today's complete
    # reports, then any renormalized days still in the source window.
    candidates=[d for d in horizon(now) if d in available]
    absent=[d for d in candidates if not (folder/(d+".sqlite3")).is_file()]
    for day in dict.fromkeys([*reversed(absent),*candidates]):
        if time.monotonic()>deadline-2:
            break
        info=build_one(src,folder,day,now,deadline=deadline)
        if info:
            print("sealed stock minutes",day,info["stocks"],info["minutes"],flush=True)
            break
    return reconcile(folder,now)


def books(state,now):
    folder=Path(state)/"asset-research"/FOLDER
    try:
        data=json.loads((folder/INDEX).read_bytes())
        records=data.get("sessions")
        if (data.get("source")!=MARKER or data.get("schema")!=SCHEMA or not isinstance(records,dict)
                or len(records)>N):
            return {}
        return {day:records[day] for day in horizon(now) if day in records
                and isinstance(records[day],dict) and type(records[day].get("stocks")) is int
                and 0<records[day]["stocks"]<=100000 and records[day].get("minutes")==records[day]["stocks"]*240
                and isinstance(records[day].get("signature"),str) and sound_scope(records[day])}
    except (AttributeError,ValueError,KeyError,TypeError,OSError):
        return {}


def read(state,code,day,index):
    if not isinstance(code,str) or not CODE.fullmatch(code) or not valid_day(day) or day not in index:
        return
    if "venues" in index[day] and code[-2:] not in index[day]["venues"]:
        return
    path=Path(state)/"asset-research"/FOLDER/(day+".sqlite3")
    if not path.is_file() or path.is_symlink():
        return
    try:
        with closing(read_only(path,sealed=True)) as db:
            meta=json.loads(db.execute("SELECT body FROM receipt").fetchone()[0])
            if (meta.get("source")!=MARKER or meta.get("schema")!=SCHEMA or meta.get("day")!=day
                    or meta.get("venues")!=index[day].get("venues")
                    or meta.get("signature")!=index[day].get("signature") or meta.get("stocks")!=index[day].get("stocks")):
                return
            row=db.execute("SELECT body,checksum FROM instrument WHERE code=?",(code,)).fetchone()
            if row:
                return decode(code,day,*row)
    except (IndexError,TypeError,KeyError,AttributeError,OSError,ValueError,sqlite3.Error,zlib.error):
        return


def response(state,code,query,now):
    """Only a date index or one public instrument and date. No filesystem keys in the request."""
    if not isinstance(code,str) or not CODE.fullmatch(code):
        return
    match=re.fullmatch(r"view=minutes(?:&day=(20\d\d-\d\d-\d\d))?",query)
    if not match:
        return
    data=dict(schema_version=SCHEMA,code=code,source=MARKER)
    index=books(state,now)
    day=match[1]
    if day is None:
        return dict(data,sessions=[d for d,v in index.items() if "venues" not in v or code[-2:] in v["venues"]])
    if day not in index:
        return
    row=read(state,code,day,index)
    if not row:
        return dict(data,day=day,status="no_verified_series")
    return dict(data,day=day,status="verified",**row)
