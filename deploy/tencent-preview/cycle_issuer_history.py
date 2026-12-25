"""Supplement exchange-sector history only after a primary gap or prolonged outage.

The quote collector remains authoritative. Reads are bounded, use fixed HTTPS
origins, take place in an existing overnight slot, and never change primary
retry markers. A sector's ticker alone is insufficient to establish its identity.
"""
from contextlib import closing
from datetime import date, timedelta
import http.client
import json
import math
import re
from urllib.parse import urlencode

from closing_universe import CSI, CSI_SOURCE, MIN_DIRECT_OVERLAP
from cycle_history import START, known_sessions, read_series, sqlite_read
from cycle_index_repair import candidates, positive, verified_cni, verified_csi
from cycle_inputs import save_parts
from history_cadence import archive_interval
from pipeline.calendar import previous_trading_day
from research_valuation import read_packet

CNI = re.compile(r"(?:399|970|980)[0-9]{3}\.SZ")
SSE = re.compile(r"000[0-9]{3}\.SH")
CAP = 3_500_000
DAY = 86400
BOOTSTRAP = "index_daily/"
TEMPORARY = {"transport_error","network_error","timeout"}


def endpoint(code, first, last):
    if CNI.fullmatch(code):
        query = urlencode(dict(indexCode=code[:6], startDate=first, endDate=last, frequency="day"))
        return ("hq.cnindex.com.cn", "/market/market/getIndexDailyDataWithDataFormat?"+query,
                "https://www.cnindex.com.cn/")
    if SSE.fullmatch(code):
        query = urlencode(dict(indexCode=code[:6], startDate=first.replace("-",""),
                               endDate=last.replace("-","")))
        return "www.csindex.com.cn", "/csindex-home/perf/index-perf?"+query, "https://www.csindex.com.cn/"
    raise ValueError("unsupported issuer")


class Pause(Exception):
    """Stop new requests to the origin after denial or throttling."""


def download(code, first, last):
    host, path, referer = endpoint(code,first,last)
    with closing(http.client.HTTPSConnection(host,timeout=7)) as client:
        client.request("GET",path,headers={"User-Agent":"Mozilla/5.0 (MarketResearch)",
                                            "Referer":referer,"Accept":"application/json"})
        response=client.getresponse()
        if response.status in (401,403,429):
            raise Pause
        if response.status!=200:
            raise OSError("issuer unavailable")
        data=response.read(CAP+1)
    if len(data)>CAP:
        raise ValueError("oversized response")
    body=json.loads(data)
    if isinstance(body,dict) and str(body.get("code")) in {"401","403","429"}:
        raise Pause
    return body


def disclosure(code, payload):
    if not isinstance(payload,dict) or str(payload.get("code"))!="200":
        raise ValueError("unexpected response")
    content=payload["data"]
    if CNI.fullmatch(code):
        if not isinstance(content,dict):
            raise ValueError("unexpected CNI content")
        fields=content.get("item")
        if (content.get("indexCode")!=code[:6] or not isinstance(fields,list)
                or len(fields)!=len(set(fields)) or not isinstance(content["data"],list)):
            raise ValueError("unexpected CNI series")
        for raw in reversed(content["data"]):
            row=dict(zip(fields,raw,strict=True))
            if abs(positive(row["current"])-positive(row["close"]))>.0001:
                raise ValueError("mismatched daily close")
            pct=row["percent"]
            if not isinstance(pct,str) or not pct.endswith("%"):
                raise ValueError("missing percentage unit")
            yield (row["timestamp"],row,row["chg"],pct[:-1],row.get("volume"),row.get("amount"))
    elif code in CSI and payload.get("success") is True and isinstance(content,list):
        for row in content:
            d=row["tradeDate"]
            if row.get("indexCode")!=code[:6] or not re.fullmatch(r"[0-9]{8}",d):
                raise ValueError("unexpected CSI series")
            yield (d[:4]+"-"+d[4:6]+"-"+d[6:],row,row["change"],row["changePct"],
                   row.get("tradingVol"),row.get("tradingValue"))
    else:
        raise ValueError("unsupported historical series")


def reference(path,code):
    """Only the original exchange series can establish the primary overlap."""
    if not path.is_file():
        return {}
    with closing(sqlite_read(path)) as db:
        return {d:(c,src=="index_daily") for d,c,src in db.execute(
            """SELECT day,close,source FROM bars WHERE kind='sector' AND code=? AND day>=?
               AND close>0 ORDER BY day DESC LIMIT 6000""",(code,START))
            if src=="index_daily" or (code in CSI and src==CSI_SOURCE)}


def units(rows, quote, code, scale):
    """Per-series volume/amount confirmation, independent of price validation."""
    d=quote.get("quote_date")
    if (quote.get("id")!=code or d not in rows or quote.get("timestamp_quality")!="source_reported"
            or not str(quote.get("quote_timestamp")).startswith(d+"T15:")):
        return False,False
    bar=rows[d]
    def near(a,b,tolerance):
        try:
            return abs(positive(a)-positive(b))<=tolerance
        except (ValueError,TypeError):
            return False
    if not near(quote.get("price"),bar[1],.0056):
        return False,False
    return (near(quote.get("volume"),bar[3],scale*.005+100),
            near(quote.get("amount"),bar[4],500001))


def verified_history(code, payload, last, anchors, quote):
    """Validate against direct observations, the calendar and published changes.

    Some dated files include the prior year-end close repeated on holidays.
    Only genuine sessions are retained. Never infer the price of a missing day.
    """
    cni=bool(CNI.fullmatch(code))
    scale=1_000_000 if cni else 1
    dates=[d for y in range(int(START[:4]),int(last[:4])+1)
           for d in known_sessions("CN",y) if START<=d<=last]
    positions={d:i for i,d in enumerate(dates)}
    rows={}
    before=None
    for d,bar,change,pct,volume,value in disclosure(code,payload):
        if not START<=d<=last or date.fromisoformat(d).isoformat()!=d or (before and before>=d):
            raise ValueError("unexpected date or ordering")
        before=d
        if d not in positions:
            continue
        opening,high,low,price=(positive(bar[k]) for k in ("open","high","low","close"))
        if not low<=min(opening,price)<=max(opening,price)<=high:
            raise ValueError("inconsistent OHLC")
        i=positions[d]
        prior=rows.get(dates[i-1]) if i else None
        if (not math.isfinite(float(pct)) or not math.isfinite(float(change))
                or any(isinstance(v,bool) for v in (pct,change))):
            raise ValueError("non-finite daily change")
        if not prior:
            implied=price-float(change)
            if implied<=0 or abs(100*(price/implied-1)-float(pct))>.02:
                raise ValueError("implausible daily movement")
        if prior:
            derived=100*(price/prior[1]-1)
            if (abs(derived-float(pct))>.011 or
                    abs(price-prior[1]-float(change))>(.0011 if cni else .0151)):
                raise ValueError("inconsistent price movement")
        def quantity(value, multiplier):
            if value in (None,0,"0",""):
                return None
            return round(positive(value)*multiplier)
        rows[d]=[d,price,round(derived,6) if prior else float(pct),
                 quantity(volume,scale),quantity(value,100_000_000),
                 opening,high,low,prior[1] if prior else None]
    common=anchors.keys() & rows.keys()
    if (sum(anchors[d][1] for d in common)<MIN_DIRECT_OVERLAP or not rows
            or positions[max(common)]<len(dates)-6
            or any(abs(rows[d][1]-positive(anchors[d][0]))>(.0011 if cni else .0051) for d in common)):
        raise ValueError("unconfirmed sector identity")
    if not rows.keys()-anchors.keys():
        raise ValueError("no historical extension")
    vol,amt=units(rows,quote,code,scale)
    for row in rows.values():
        if not vol:
            row[3]=None
        if not amt:
            row[4]=None
    return list(rows.values())


def receipt(db, tag, stamp, delay, count, status):
    db.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
               (tag,stamp,stamp+delay,count,status))


def queue(db, codes, now, *, max_scans=8):
    """One request or none, even when the entire directory is missing data."""
    stamp=int(now.timestamp())
    primary={}
    held=set()
    for tag,updated,retry,count,status in db.execute(
            """SELECT tag,updated,retry,count,status FROM receipts
               WHERE tag LIKE 'index_daily/%/2015-01-01' OR tag LIKE 'issuer/%'"""):
        if tag.startswith(BOOTSTRAP) and tag.endswith("/"+START):
            primary[tag.split("/")[1]]=(updated,retry-updated,count,status)
        elif retry>stamp:
            held.add(tag)
    outage=(sum(status in TEMPORARY and 0<=stamp-u<3600
                for u,_,_,status in primary.values())>=4 and
            not any(status=="ok" and stamp-u<1800 for u,_,_,status in primary.values()))
    old,missed,waiting=[],[],[]
    for code in codes:
        if not isinstance(code,str) or not (CNI.fullmatch(code) or SSE.fullmatch(code)):
            continue
        if "issuer/hold/"+code[-2:] in held:
            continue
        if code in CSI and db.execute("SELECT 1 FROM parts WHERE symbol=? AND feed='index_csi_alias' LIMIT 1",
                                      (code,)).fetchone():
            continue
        record=primary.get(code)
        if record and record[3]=="ok" and record[2]>60:
            if "issuer/gaps/"+code not in held:
                old.append(code)
            continue
        if not (CNI.fullmatch(code) or code in CSI) or "issuer/history/"+code in held:
            continue
        if record and (record[3]=="empty" or (record[3] in TEMPORARY and record[1]>=600)):
            missed.append(code)
        elif outage and not record:
            # Only a confirmed outage can advance a queued archive. It still
            # needs independent primary closes, and the main job remains due.
            waiting.append(code)

    def gaps():
        for code in old[:max_scans]:
            values,_=read_series(db,"sector",code,
                                 feeds={"index_daily","index_csi_gap","index_cni_gap"})
            cutoff=(now.date()-timedelta(days=5)).isoformat()
            dates=next((ds for ds in candidates(values) if ds[1]<cutoff and
                        "issuer/gaps/"+code+"/"+ds[1] not in held),None)
            if dates:
                yield code,dates,values
            else:
                with db:
                    receipt(db,"issuer/gaps/"+code,stamp,7*DAY,0,"checked")
    def histories():
        for code in (*missed,*waiting):
            yield code,None,None
    groups=(histories,gaps) if now.minute%2==0 else (gaps,histories)
    for group in groups:
        yield from group()


def step(db,state,codes,now,*,fetch=download):
    if archive_interval(now)!=3 or 8<=now.hour<21 or now.second>12:
        return False
    last=previous_trading_day(now.date(),include_today=now.hour>=21)
    if not last:
        return False
    stamp=int(now.timestamp())
    for code,dates,values in queue(db,codes,now):
        if dates:
            tag="issuer/gaps/"+code+"/"+dates[1]
            first,end=dates[0],dates[-1]
        else:
            tag="issuer/history/"+code
            first,end=START,last.isoformat()
            anchors=reference(state/"asset-research/research.sqlite3",code)
            if sum(row[1] for row in anchors.values())<MIN_DIRECT_OVERLAP:
                with db:
                    receipt(db,tag,stamp,DAY,0,"insufficient overlap")
                return False
        cni=bool(CNI.fullmatch(code))
        feed=("index_cni" if cni else "index_csi")+("_gap" if dates else "_history")
        hold=0
        try:
            payload=fetch(code,first,end)
            if dates:
                verify=verified_cni if cni else verified_csi
                points=[verify(code,payload,dates,values)]
            else:
                quotes=read_packet(state/"quote-output/sector-quotes.json").get("sectors",[])
                quote=next((q for q in quotes if isinstance(q,dict) and q.get("id")==code),{})
                points=verified_history(code,payload,end,anchors,quote)
            with db:
                save_parts(db,feed,stamp,{code:points})
                receipt(db,tag,stamp,3650*DAY,len(points),"ok")
            print("verified archive",code,feed,len(points),points[0][0],points[-1][0],flush=True)
            return True
        except Pause:
            hold=6*3600
            result="access paused"
        except (OSError,http.client.HTTPException):
            hold=240
            result="unavailable"
        except (ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError):
            result="unconfirmed"
        with db:
            receipt(db,tag,stamp,hold or 7*DAY,0,result)
            if hold:
                receipt(db,"issuer/hold/"+code[-2:],stamp,hold,0,result)
        print("archive deferred",code,feed,result,flush=True)
        return True
    return False
