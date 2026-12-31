"""Read already-published observations for a member's watch list.

Only per-file public quotes are memoized. No account data, threshold or note
is cached, sent upstream or added to the assistant's tool registry.
"""
from contextlib import closing
from datetime import date, datetime, time, timedelta
import sqlite3
import json
import math
import re
from zoneinfo import ZoneInfo

from hk_board_close import close_row, published_close
from public_snapshot_db import file_version, reusable_version

LOCAL=ZoneInfo("Asia/Shanghai")
NEW_YORK=ZoneInfo("America/New_York")
US={"DJI","SPX","IXIC"}
HK={"HSI","HKTECH","HKAH"}
FEEDS=(
    ("index","quote-output/live-quotes.json","sxdata_relay","market"),
    ("sector","quote-output/sector-quotes.json","sxdata_relay","sectors"),
    ("sector","quote-output/board-live-summary.json","sxdata_board_summary","items"),
    ("stock","quote-output/stock-quotes.json","sxdata_relay","stocks"),
    ("stock","quote-output/board-stock-quotes.json","sxdata_relay","stocks"),
    ("stock","quote-output/equities/hk.json","hk_equity_quote","items"),
    ("fund","quote-output/etf-liquidity.json","rt_etf_k","items"),
    ("fund","request-usage/public-funds.json","sxdata_fund_api","funds"),
    ("both","quote-output/daily-market.json","sxdata_daily","bars"),
)
_CACHE={}


def valid(value):
    return type(value) in (float,int) and -100<=value<100000 and math.isfinite(value)


def market_code(raw):
    if not isinstance(raw,str):
        return ""
    if re.fullmatch(r"(sh|sz)[0-9]{6}",raw):
        return raw[2:]+"."+raw[:2].upper()
    return raw


def project(body,kind,field):
    # Use the row's observation time. Packet dates in the relay can advance
    # on Saturday even when the last price still belongs to Friday.
    data={}
    def add(asset,code,raw,change,basis,*,stale=False):
        if not code or not isinstance(raw,str) or not valid(change):
            return
        zone=NEW_YORK if code in US else LOCAL
        try:
            if len(raw)==10:
                day=date.fromisoformat(raw)
                at=datetime.combine(day,time(16 if code in US|HK else 15),tzinfo=zone)
                if day.isoformat()!=raw:
                    return
            else:
                at=datetime.fromisoformat(raw)
                if at.tzinfo is None:
                    return
                at=at.astimezone(zone)
        except (ValueError,OverflowError):
            return
        key=(asset,code)
        prior=data.get(key)
        if not prior or at>prior[0] or (at==prior[0] and basis=="收盘"):
            data[key]=(at,change,basis,stale)
    rows=body[field]
    if kind=="both":
        for code,days in rows.items():
            for day,row in sorted(days.items(),reverse=True):
                if (row.get("date")==day and valid(row.get("change_pct")) and
                        (row.get("complete") is True or row.get("complete") is None
                         and row.get("timestamp_quality")=="daily_close")):
                    add("sector" if code.endswith(".SI") else "index",market_code(code),day,row["change_pct"],"收盘")
                    break
        for code,item in body.get("global_indices",{}).items():
            if code not in US|HK:
                continue
            for row in reversed(item.get("history",[])):
                if row.get("complete") is True and valid(row.get("change_pct")):
                    add("index",code,row.get("date"),row["change_pct"],"收盘")
                    break
            live=body.get("global_intraday",{}).get(code,{})
            base=live.get("previous_close")
            if type(base) in (int,float) and math.isfinite(base) and base>0:
                for point in reversed(live.get("points",[])):
                    if not isinstance(point,list) or len(point)!=2:
                        continue
                    stamp,value=point
                    if type(value) not in (int,float) or not value>0 or not isinstance(stamp,str):
                        continue
                    zone=NEW_YORK if code in US else LOCAL
                    try:
                        at=datetime.fromisoformat(stamp)
                        if at.tzinfo is None or at.astimezone(zone).date().isoformat()!=live.get("date"):
                            continue
                    except (ValueError,OverflowError):
                        continue
                    prior=data.get(("index",code))
                    if not prior or prior[0].date()<at.astimezone(zone).date():
                        add("index",code,stamp,(value/base-1)*100,"分时")
                    break
    elif field=="items" and body.get("source")=="hk_equity_quote":
        if body.get("fields",[])[:3]!=["price","change_pct","quote_timestamp"]:
            return {}
        sheet=published_close(body)
        official=sheet.get("items",{})
        for code,entry in official.items():
            if close_row(code,entry,body["fields"],body.get("day")):
                add("stock",code,sheet["session_end"],entry[1],"收盘")
        for code,entry in rows.items():
            if close_row(code,official.get(code),body["fields"],body.get("day")):
                continue
            if (isinstance(entry,list) and len(entry)>2 and isinstance(entry[2],str) and
                entry[2][:10]==body.get("day") and re.fullmatch(r"[0-9]{5}\.HK",code)):
                add("stock",code,entry[2],entry[1],"分时")
    elif field=="items" and body.get("source")=="rt_etf_k":
        for code,item in rows.items():
            q=item.get("quote") or {}
            if (re.fullmatch(r"[0-9]{6}\.(SH|SZ)",code) and isinstance(q.get("as_of"),str)
                    and q["as_of"][:10]==body.get("trade_date")):
                add("fund",code,q["as_of"],q.get("change_pct"),"分时")
    elif field=="items":
        for code,row in rows.items():
            count,total=row.get("quoted_count"),row.get("total_count")
            if type(count) is int and type(total) is int and total>0 and .8<=count/total<=1:
                add("sector",code,row.get("quote_at"),row.get("change_pct"),"成分估算")
    elif field=="funds":
        for row in rows:
            if row.get("price_kind")=="daily_close":
                add(kind,row.get("code"),row.get("price_date"),row.get("pct_chg"),"收盘")
    else:
        for row in rows:
            stamp=row.get("quote_timestamp")
            if isinstance(stamp,str) and row.get("quote_date")==stamp[:10]:
                add(kind,market_code(row.get("id")),stamp,row.get("change_pct"),"分时",stale=bool(row.get("stale")))
    return data


def read_feed(path,kind,source,field):
    try:
        info=file_version(path)
        if info[2]>12_000_000:
            return {}
        signature=reusable_version(info)
        cached=_CACHE.get(path)
        if cached and signature is not None and cached[0]==signature:
            return cached[1]
        body=json.loads(path.read_bytes())
        if body.get("schema_version",1 if source=="rt_etf_k" else None)!=1 or body.get("source")!=source:
            return {}
        projected=project(body,kind,field)
        if len(_CACHE)>14:
            _CACHE.clear()
        _CACHE[path]=(signature,projected)
        return projected
    except (OSError,ValueError,AttributeError,TypeError,KeyError,OverflowError,RecursionError):
        return {}


def daily_closes(root,entries,now):
    """Use the same certified close as asset detail. Point lookups on the
    (kind,code,day) primary key cannot trigger a collection or alter a watch.
    """
    targets=[(r["kind"],r["code"]) for r in entries if r["kind"] in {"index","sector","stock"}
             and r["code"] not in US|HK and not r["code"].endswith(".HK")]
    if not targets:
        return {}
    upper=now.date() if now.time()>=time(15,0) else now.date()-timedelta(days=1)
    lower=(upper-timedelta(days=21)).isoformat()
    path=root/"asset-research/research.sqlite3"
    results={}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.025)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            for key in targets:
                row=db.execute("""SELECT day,pct_chg,source FROM bars WHERE kind=? AND code=?
                    AND day BETWEEN ? AND ? ORDER BY day DESC LIMIT 1""",(*key,lower,upper.isoformat())).fetchone()
                if not row or row[2] not in {"equity_cache","daily","index_daily","sxdata_daily","sw_daily",
                                            "ths_daily","stock_api"} or not valid(row[1]):
                    continue
                day=date.fromisoformat(row[0])
                if day.isoformat()==row[0] and day<=upper:
                    results[key]=(datetime.combine(day,time(15),tzinfo=LOCAL),row[1],"收盘",False)
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):
        return {}
    return results


def snapshot(root,entries,stamp):
    now=datetime.fromtimestamp(stamp,LOCAL)
    kinds={r["kind"] for r in entries}
    feeds=[daily_closes(root,entries,now)]
    for kind,name,source,field in FEEDS:
        if kind in kinds or (kind=="both" and kinds & {"sector","index"}):
            feeds.append(read_feed(root/name,kind,source,field))
    results=[]
    for entry in entries:
        code=entry["code"]
        key=entry["kind"],code
        options=[packet[key] for packet in feeds if key in packet and packet[key][0]<=now]
        # Prefer an actual official close over an estimate when dates agree.
        best=max(options,key=lambda r:(r[0].date(),r[2]=="收盘",r[0],r[2]!="成分估算",not r[3]),default=None)
        row=dict(entry,quote=None,triggered=False)
        if best:
            at,value,basis,stale=best
            same_day=now.astimezone(at.tzinfo).date()==at.date()
            current=same_day and not stale and (basis=="收盘" or 0<=(now-at).total_seconds()<=240)
            row["quote"]={"at":at.isoformat(timespec="seconds"),"change_pct":value,
                          "basis":basis,"current":current,"local":code in US|HK or code.endswith(".HK")}
            limit=row.get("threshold")
            row["triggered"]=bool(current and limit is not None and abs(value)>=limit)
        results.append(row)
    results.sort(key=lambda r:(not r["triggered"],not r["pinned"]))
    return {"as_of":now.isoformat(timespec="seconds"),"entries":results}
