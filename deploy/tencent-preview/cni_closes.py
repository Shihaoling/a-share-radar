"""Revisit unfilled exchange-sector closes after the last primary sweep.

Only request an official CNI publication for a known index, compare three
sessions and keep the original live observations separate from daily prices.
"""
from contextlib import closing
import fcntl
import json
import math
import sqlite3
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from closing_universe import CNI, CNI_SOURCE, insert_close, official_close
from cycle_history import read_series, sqlite_read
from cycle_index_repair import positive
from cycle_inputs import save_parts
from pipeline.calendar import previous_trading_day, is_trading_day
from relay_quotes import SOURCE, publish
from sector_quotes import catalog_codes, publish_sector_closes


def fetch(code, first, day):
    base = "https://hq.cnindex.com.cn/market/market/getIndexDailyDataWithDataFormat?"
    url = base + urlencode(dict(indexCode=code[:6], startDate=first, endDate=day, frequency="day"))
    req = Request(url, headers={"Referer":"https://www.cnindex.com.cn/",
                                "User-Agent":"Mozilla/5.0 (MarketResearch)", "Accept":"application/json"})
    with urlopen(req, timeout=4) as response:
        if response.geturl()!=url:
            raise ValueError("unexpected CNI endpoint")
        body = response.read(32769)
    if len(body)>32768:
        raise ValueError("oversized CNI response")
    return json.loads(body)


def dates_for(day):
    previous = previous_trading_day(day)
    before = previous_trading_day(previous) if previous else None
    if not (before and is_trading_day(day) is True):
        raise ValueError("unconfirmed calendar")
    return before.isoformat(), previous.isoformat(), day


def validate(code, day, doc, past, observed):
    """Require a verified preceding pair, a complete OHLC and a dated closing tick."""
    dates = dates_for(day)
    report = doc["data"]
    fields = report["item"]
    if (doc.get("code")!=200 or not CNI.fullmatch(code) or report["indexCode"]!=code[:6]
            or not isinstance(fields,list) or len(fields)!=len(set(fields))):
        raise ValueError("wrong publication")
    rows = [dict(zip(fields, raw, strict=True)) for raw in reversed(report["data"])]
    if tuple(row["timestamp"] for row in rows)!=dates:
        raise ValueError("unexpected or unfinished sessions")
    bar = rows[-1]
    opening, high, low, price = [positive(bar[k]) for k in ("open","high","low","close")]
    if not low<=min(opening,price)<=max(opening,price)<=high or abs(positive(bar["current"])-price)>.0001:
        raise ValueError("unconfirmed candle")
    for d, row in zip(dates[:2], rows[:2]):
        if (abs(positive(past[d]["close"])-positive(row["close"]))>.001
                or abs(positive(row["current"])-positive(row["close"]))>.0001):
            raise ValueError("neighbour mismatch")
    stamp = observed["quote_timestamp"]
    if (observed["id"]!=code or observed["quote_date"]!=day or not stamp.startswith(day+"T15:00:")
            or observed.get("timestamp_quality")!="source_reported"):
        raise ValueError("no closing observation")
    prior = positive(rows[1]["close"])
    if abs(positive(observed["previous_close"])-prior)>.001:
        raise ValueError("previous close mismatch")
    for field, expected in (("price",price),("open",opening),("high",high),("low",low)):
        if abs(positive(observed[field])-expected)>.001:
            raise ValueError("intraday mismatch")
    pct = 100*(price/prior-1)
    change = float(bar["chg"])
    reported = float(bar["percent"].removesuffix("%"))
    if not (abs(price-prior-change)<=.001 and abs(reported-pct)<=.011 and math.isfinite(pct)):
        raise ValueError("daily change mismatch")

    # The publication rounds to 0.01 of the display unit. A change of
    # unit must never produce a 100x spike. Leave unconfirmed fields empty.
    def amount(key, scale):
        try:
            for d, row in zip(dates,rows):
                value = positive(row[key])*scale
                original = observed if d==day else past[d]
                number = original[key]
                if (type(number) not in (int,float) or not math.isfinite(number) or number<=0
                        or abs(value-number)>.005*scale+1):
                    return None
            return round(value)
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
    return [day, price, round(pct,6), amount("volume",1e6), amount("amount",1e8),
            opening, high, low, prior]


def targets(report, now):
    # No speculative requests before the 21:00 sweep. At most one official
    # issuer request per quiet slot, and only for the latest completed day.
    if 8<=now.hour<21 or (now.hour==21 and now.minute<5):
        return ()
    day = previous_trading_day(now.date(), include_today=now.hour>=21)
    if not day or report.get("trade_date")!=day.isoformat():
        return ()
    if not any(r.get("local") is False and not r.get("issues",{}).get("daily")
               and r.get("at","").startswith(day.isoformat()+"T21:") for r in report.get("checks",())):
        return ()
    missing = report["daily"]["exchange_sector"]["missing"]
    # A bulk response alone may have been cut off. Require the primary
    # code-specific check, too, before using a publication fallback.
    attempts = report.get("last_exact",{})
    return [(day.isoformat(),c) for c in sorted(set(missing)) if CNI.fullmatch(c)
            and attempts.get(c,"").startswith(day.isoformat()+"T21:")]


def step(archive, state, now, *, read=fetch, catalog=None):
    private = state/"asset-research"
    file = private/"evening-gap-report.json"
    if not file.is_file():
        return False
    pairs = targets(json.loads(file.read_bytes()),now)
    if not pairs:
        return False
    codes = catalog if catalog is not None else catalog_codes(SOURCE.with_name("sector-catalog.json"))
    path = private/"research.sqlite3"
    if not path.is_file() or not (state/"relay/sector-directory.sqlite3").is_file():
        return False
    ts = int(now.timestamp())
    for day,code in pairs:
        if code not in codes:
            continue
        tag = CNI_SOURCE+"/"+code+"/"+day
        with closing(sqlite_read(path)) as db:
            existing = db.execute("SELECT close,source FROM bars WHERE kind='sector' AND code=? AND day=?",
                                  (code,day)).fetchone()
            if existing and existing[1]!=CNI_SOURCE and official_close("exchange_sector",code,*existing):
                from market_gap_recovery import reconcile_daily
                from recovery_priority import GapLedger
                ledger = GapLedger(state=state)
                if ledger.open_keys("quote", "daily|"+day+"|"+code):
                    # Never rewind the public live file after midnight. The local
                    # receipt can still close an exact, independently verified gap.
                    publish_sector_closes(db,state,day,now,codes,publish)
                    result = reconcile_daily(db,ledger,now,day=day)
                    print("late primary close",day,code,result["resolved"],flush=True)
                continue
        if archive.execute("SELECT 1 FROM receipts WHERE tag=? AND retry>?",(tag,ts)).fetchone():
            continue
        data = json.loads((state/"quote-output/sector-quotes.json").read_bytes())
        if data.get("trade_date")!=day:
            return False
        observed = next((q for q in data["sectors"] if q["id"]==code),None)
        if not observed:
            continue
        # Last known *primary* candles only. Never use another fallback to
        # confirm identity, and never keep an SQLite writer open over HTTP.
        start, previous, _ = dates_for(day)
        past,_ = read_series(archive,"sector",code,feeds=("index_daily",))
        if not all(past.get(d,{}).get("close") for d in (start,previous)):
            continue
        try:
            raw = read(code,start,day)
            point = validate(code,day,raw,past,observed)
        except (ValueError,TypeError,IndexError,KeyError,OverflowError,AttributeError,OSError) as exc:
            delay = 21600 if getattr(exc,"code",None) in (403,429) else 3600
            with archive:
                archive.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
                                (tag,ts,ts+delay,0,"unconfirmed"))
            print("CNI close deferred",day,code,type(exc).__name__,flush=True)
            return True

        with (private/"evening-gap.lock").open("a") as lock, closing(sqlite3.connect(path,timeout=1)) as db:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with db:
                db.execute("BEGIN IMMEDIATE")
                insert_close(db,"sector",code,day,point[1],point[8],point[2],CNI_SOURCE)
                current = db.execute("SELECT close,source FROM bars WHERE kind='sector' AND code=? AND day=?",
                                     (code,day)).fetchone()
                if current!=(point[1],CNI_SOURCE):
                    return True
            with archive:
                save_parts(archive,CNI_SOURCE,int(day.replace("-","")),{code:[point]})
            if not publish_sector_closes(db,state,day,now,codes,publish):
                return True
            from market_gap_recovery import reconcile_daily
            from recovery_priority import GapLedger
            reconcile_daily(db,GapLedger(state=state),now,day=day)
        with archive:
            archive.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
                            (tag,ts,ts+365*86400,1,"ok"))
        print("CNI close confirmed",day,code,point[1],flush=True)
        return True
    return False
