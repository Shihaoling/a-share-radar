"""Public Eastmoney mobile data-center fields for the two-exchange money view.

MK0010 returns both indices on one clock. The day table has a separate
resource per exchange, so only the intersection of validated dates is usable.
"""
from datetime import datetime
import gzip
import io
import json

from order_flows import amount, check_total, is_trading_day, snapshot, nets, shanghai_now
from order_push import CODES

PAGE="https://emdatah5.eastmoney.com/dc/zjlx/index"
BASE="https://emdatah5.eastmoney.com/dc/ZJLX/"
QUOTES=(BASE+"getZDYLBData?fields=f12,f13,f14,f62,f66,f72,f78,f84,f64,f65,f70,f71,f76,f77,f82,f83,f124"
        "&pn=1&pz=60&fid=f3&po=1&fs=b:MK0010")
BARS=BASE+"getZJLKXData?secid=1.000001&secid2=0.399001&lmt=0&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56"


def daily_url(market,code):
    return BASE+f"getDBHistoryData?secid={market}.{code}&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56"


DAYS=tuple(daily_url(*instrument) for instrument in CODES)


def decode(raw):
    if len(raw)>90000:
        raise ValueError("oversized cash response")
    # The minute service can gzip a response even without negotiation.
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
            raw=f.read(90001)
    if len(raw)>90000:
        raise ValueError("oversized expanded cash response")
    payload=json.loads(raw)
    if not isinstance(payload,dict) or payload.get("rc")!=0 or not isinstance(payload.get("data"),dict):
        raise ValueError("invalid cash response")
    return payload["data"]


def exchanges(data):
    rows=data.get("diff")
    if not isinstance(rows,list) or not 2<=len(rows)<=60 or len(rows)!=data.get("total"):
        raise ValueError("incomplete index directory")
    legs=[r for r in rows if (r.get("f13"),r.get("f12")) in CODES]
    if len(legs)!=2 or {(r.get("f14"),r.get("f12")) for r in legs}!={("上证指数","000001"),("深证成指","399001")}:
        raise ValueError("missing exchange leg")
    return {"diff":legs}


def daily_book(item,market,code,today):
    if (item.get("code")!=code or item.get("market")!=market
            or not 1<=len(item["klines"])<=250):
        raise ValueError("unexpected daily instrument")
    saved={}
    previous=""
    for line in item["klines"]:
        d,*fields=line.split(",")
        if (len(fields)!=5 or datetime.fromisoformat(d).date().isoformat()!=d
            or not is_trading_day(d) or not previous<d<=today):
            raise ValueError("invalid daily cash row")
        values=[amount(v) for v in fields]
        check_total(values[0],values[3]+values[4])
        saved[d]=values
        previous=d
    return saved


def daily(items,today):
    if len(items)!=2:
        raise ValueError("expected exactly two books")
    a,b=(daily_book(item,m,c,today) for (m,c),item in zip(CODES,items))
    rows=[]
    for d in sorted(a.keys()&b.keys()):
        values=[n+k for n,k in zip(a[d],b[d])]
        rows.append(",".join([d,*map(str,values)]))
    if not rows:
        raise ValueError("disjoint exchange dates")
    return dict(code="000001",market=1,klines=rows)


def verified(read,key,now=None):
    import order_flows as original
    now=shanghai_now(now)
    if key==original.SNAPSHOT:
        data=exchanges(read(QUOTES))
        snapshot(data,now)
    elif key==original.MINUTES:
        data=read(BARS)
        nets(data,now)
    elif key==original.DAILY:
        data=daily([read(u) for u in DAYS],now.date().isoformat())
        nets(data,now,True)
    else:
        raise ValueError("unknown cash resource")
    return data
