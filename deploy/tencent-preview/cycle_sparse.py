"""Reconcile unusually sparse, historic mainland sessions without lowering normal floors.

Only consider a pair of terminal one-day reads when both have already failed
the exchange-count gate. Retain the original source data in quarantine until
identifiers, prices, capitalization, two neighboring sessions and the two
exchange sheets can corroborate the same population. No network activity.
"""
from collections import Counter
from datetime import date
import hashlib
import json
import math
import re
import zlib

from cycle_history import compact, pack, unpack, valid_date
from cycle_inputs import MIN_SAMPLES, normalize, num, stock_class, _market_totals
from pipeline.calendar import next_trading_day, previous_trading_day
from pipeline.stock_api import _Failure

SIDES=("daily","daily_basic")
TTL=3600


def inspect_rows(feed,day,rows):
    if feed not in SIDES or not isinstance(rows,list) or not 0<len(rows)<6000:
        raise ValueError("not_one_terminal_page")
    population={}
    seen=set()
    counts=Counter()
    for row in rows:
        code=row.get("ts_code") if isinstance(row,dict) else None
        if not isinstance(code,str) or code in seen or row.get("trade_date")!=day.replace("-",""):
            raise ValueError("invalid_code_or_date")
        seen.add(code)
        # The provider also maps some earlier OTC trades to current BJ codes.
        # These are not observations of either exchange in the historic pair.
        if feed=="daily" and day<"2021-11-15" and re.fullmatch(r"92[0-9]{4}\.BJ",code):
            continue
        if not code.endswith((".SH",".SZ")) or stock_class(code) not in ("A股","B股"):
            raise ValueError("invalid_code_or_date")
        if stock_class(code)!="A股":
            continue
        if not num(row.get("close"),positive=True):
            raise ValueError("invalid_close")
        if feed=="daily_basic":
            if not num(row.get("total_mv"),positive=True) or not num(row.get("circ_mv"),positive=True):
                raise ValueError("invalid_cap")
        elif any(num(row.get(k),positive=True) is None for k in ("vol","amount")):
            raise ValueError("invalid_activity")
        population[code]=row
        counts[code[-2:]]+=1
    sh,sz=next((a,b) for first,a,b in MIN_SAMPLES if day>=first)
    if counts["SH"]>=sh and counts["SZ"]>=sz:
        raise ValueError("normal_session")
    if counts["SH"]<sh*.8 or counts["SZ"]<sz*.8:
        raise ValueError("insufficient_sample")
    return population,counts


def sheet(db,day,feed):
    row=db.execute("SELECT body FROM market WHERE day=? AND feed=?",(day,feed)).fetchone()
    if not row:
        raise ValueError("missing_reference_"+feed)
    return json.loads(row[0])


def confirm(db,day,pair,report):
    quotes,counts=inspect_rows("daily",day,pair["daily"])
    valuation,other=inspect_rows("daily_basic",day,pair["daily_basic"])
    report.update(per_exchange=dict(counts),valuation_counts=dict(other),ratios={},
                  missing_daily=len(valuation.keys()-quotes.keys()),missing_basic=len(quotes.keys()-valuation.keys()))
    if counts!=other or quotes.keys()!=valuation.keys():
        raise ValueError("coverage_disagrees")
    if any(row["close"]!=valuation[c]["close"] for c,row in quotes.items()):
        raise ValueError("close_disagrees")
    for adjacent in (previous_trading_day(day),next_trading_day(day)):
        if not adjacent:
            raise ValueError("unknown_calendar")
        neighbor=sheet(db,adjacent.isoformat(),"daily")
        basic=sheet(db,adjacent.isoformat(),"daily_basic")
        for ex in ("sh","sz"):
            n=neighbor.get("daily_"+ex)
            if (type(n) is not int or n<=0 or basic.get(ex+"_count")!=n
                    or not .8*n<=counts[ex.upper()]<=1.2*n):
                raise ValueError("unconfirmed_neighbor")
    for ex,feed in (("sh","daily_info"),("sz","sz_daily_info")):
        official=sheet(db,day,feed)
        part=[v for c,v in quotes.items() if c.endswith("."+ex.upper())]
        for raw,unit,scale in (("vol","volume",100),("amount","amount",1000)):
            name=ex+"_"+unit
            observed=math.fsum(row[raw] for row in part)*scale
            total=num(official.get(name),positive=True)
            if not total:
                raise ValueError("missing_"+name)
            report["ratios"][name]=round(observed/total,8)
    # Published exchange totals may include block trades and rounding.
    # Keep this tolerance narrow and independent for all four quantities.
    if not all(.99<=v<=1.001 for v in report["ratios"].values()):
        raise ValueError("exchange_turnover_disagrees")
    result={}
    for feed,rows in pair.items():
        if feed=="daily":
            included=[r for r in rows if r["ts_code"].endswith((".SH",".SZ"))]
            report["excluded_bj"]=len(rows)-len(included)
            rows=included
        values=normalize(feed,rows,day,day)
        if not quotes.keys()<=values.keys():
            raise ValueError("unreadable_observation")
        market=_market_totals(feed,rows,day,list(quotes.values()) if feed=="daily" else list(valuation.values()),
                              counts,counts["SH"],counts["SZ"])
        result[feed]=(market,values)
    if not all(num(result["daily_basic"][0].get(k),positive=True)
               for k in ("pe_ttm","float_market_cap","pb")):
        raise ValueError("missing_valuation_fields")
    return result



def diagnosis(feed,day,rows,reason):
    """Aggregate audit evidence only. Never use rejected rows as observations."""
    counts=Counter()
    issues=Counter()
    seen=set()
    for row in rows:
        if not isinstance(row,dict):
            issues["bad_shape"]+=1
            continue
        code=row.get("ts_code")
        if not isinstance(code,str) or not code.endswith((".SH",".SZ")):
            issues["other_venue"]+=1
            continue
        if code in seen:
            issues["duplicate"]+=1
        seen.add(code)
        if row.get("trade_date")!=day.replace("-",""):
            issues["date"]+=1
        kind=stock_class(code)
        if kind!="A股":
            issues["other_class"]+=1
            continue
        counts[code[-2:]]+=1
        required=("close","amount","vol") if feed=="daily" else ("close","circ_mv","total_mv")
        for field in required:
            if num(row.get(field),positive=True) is None:
                issues[field]+=1
    return dict(feed=feed,day=day,reason=reason,rows=len(rows),counts=dict(counts),issues=dict(issues))


def observe(db,job,rows,now):
    """Return None for ordinary rejections. An empty dict means quarantined."""
    day=job.first
    if (job.feed not in SIDES or job.first!=job.last or job.symbol or job.offset or job.tag
            or not valid_date(day) or day>="2021-11-15" or (now.date()-date.fromisoformat(day)).days<365):
        return
    try:
        inspect_rows(job.feed,day,rows)
    except ValueError as exc:
        if isinstance(rows,list) and 0<len(rows)<=6000:
            print("sparse rejection",compact(diagnosis(job.feed,day,rows,str(exc))),flush=True)
        return
    if db.execute("SELECT 1 FROM market WHERE day=? AND feed IN ('daily','daily_basic')",(day,)).fetchone():
        return
    tags=tuple(f+"//"+day+"/"+day for f in SIDES)
    if db.execute("SELECT 1 FROM receipts WHERE tag IN (?,?) AND status='ok'",tags).fetchone():
        return
    # Deliberately separate from pages, pending, parts and the public readers.
    db.execute("""CREATE TABLE IF NOT EXISTS sparse_checks(
        day TEXT,feed TEXT,checked INTEGER,digest TEXT,body BLOB,report TEXT,
        PRIMARY KEY(day,feed)) WITHOUT ROWID""")
    stamp=int(now.timestamp())
    db.execute("DELETE FROM sparse_checks WHERE body IS NOT NULL AND checked<?",(stamp-TTL,))
    body=pack(rows)
    fingerprint=hashlib.sha256(body).hexdigest()
    db.execute("INSERT OR REPLACE INTO sparse_checks VALUES (?,?,?,?,?,?)",
               (day,job.feed,stamp,fingerprint,body,compact({"result":"awaiting_pair"})))
    records=db.execute("SELECT feed,checked,digest,body FROM sparse_checks WHERE day=?",(day,)).fetchall()
    if len(records)!=2:
        return {}
    report={}
    result={}
    try:
        if any(not 0<=stamp-t<=TTL or not b or hashlib.sha256(b).hexdigest()!=h
               for _,t,h,b in records):
            raise ValueError("damaged_stage")
        pair={k:unpack(b) for k,_,_,b in records}
        result=confirm(db,day,pair,report)
    except (ValueError,TypeError,KeyError,zlib.error,_Failure) as exc:
        reason=exc.code if isinstance(exc,_Failure) else str(exc)
        report["result"]=reason if reason.isidentifier() and len(reason)<60 else "invalid_pair"
    else:
        report["result"]="paired_with_exchange_sheets"
    db.execute("UPDATE sparse_checks SET report=? WHERE day=?",(compact(report),day))
    if result:
        db.execute("UPDATE sparse_checks SET body=NULL WHERE day=?",(day,))
    return result
