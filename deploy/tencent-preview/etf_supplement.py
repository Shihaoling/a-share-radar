"""Supplement only listed ETFs missing from a healthy primary quote packet.

Market activity is reported in individual units and yuan. The supplemental
source supplies ETF volume in 100-unit lots and a separate turnover in yuan.
Every observation is checked against the duplicated fields, traded range,
currency, timestamp, symbol and product type before it can be published.
"""
from datetime import datetime, time, timedelta
import math
import re
from urllib.request import Request, urlopen

from pipeline.calendar import shanghai_now

ID = re.compile(r"(\d{6})\.(SH|SZ)")
LINE = re.compile(r'v_(sh|sz)(\d{6})="([^"]*)"')
ANCHORS = ("510300.SH","513050.SH","159915.SZ")
BATCH = 115


def etf(row):
    """The provider ETF directory also contains listed feeders, LOFs and REITs."""
    if not isinstance(row,dict):
        return False
    name = str(row.get("name") or "").upper()
    return bool(ID.fullmatch(str(row.get("code") or "")) and "ETF" in name and not
                re.search(r"联接|连接|LOF|FOF|REITS",name))


def number(x):
    v = float(x)
    if not (math.isfinite(v) and 0 < v < 1e16):
        raise ValueError("invalid price or turnover")
    return v


def parse(text, codes, now):
    found, reject = {}, set()
    for line in text.split(';'):
        match=LINE.fullmatch(line.strip())
        if not match:
            continue
        symbol=match[2]+"."+match[1].upper()
        if symbol not in codes:
            continue
        f=match[3].split("~")
        if len(f)<83 or f[2]!=match[2] or f[61]!="ETF" or f[82]!="CNY":
            continue
        try:
            stamp=shanghai_now(datetime.strptime(f[30],"%Y%m%d%H%M%S"))
            if stamp.date()!=now.date() or stamp>now or stamp.time()<time(9,30):
                continue
            # The vendor's timestamp can be after the session. Keep it as the
            # observation time, never turn it into a fabricated closing trade.
            if now.time()<time(15,2) and now-stamp>timedelta(minutes=5):
                continue
            if now.time()>=time(15,2) and stamp.time()<time(15):
                continue
            price,prior,opening,high,low=map(number,(f[3],f[4],f[5],f[33],f[34]))
            duplicate,lots,cash=map(number,f[35].split('/'))
            if duplicate!=price or lots!=number(f[6]) or lots!=number(f[36]) or int(lots)!=lots:
                continue
            if abs(cash-10000*number(f[57]))>max(5,cash*.00001):
                continue
            volume=int(lots)*100
            if (not low<=price<=high or not low<=opening<=high or
                    not low-.002<=cash/volume<=high+.002):
                continue
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
        key=stamp.isoformat(timespec="seconds")
        values=dict(price=price,pre_close=prior,open=opening,high=high,low=low,
                    change_pct=round((price/prior-1)*100,6),as_of=key,source="tencent",time_basis="observation")
        entry={"quote":values, "source":"tencent",
               "volume":dict(value=volume,unit="份",label="累计成交量",as_of=key,source="tencent"),
               "amount":dict(value=cash,unit="元",label="累计成交额",as_of=key,source="tencent")}
        if symbol in found and found[symbol]!=entry:
            reject.add(symbol)
        found[symbol]=entry
    return {k:v for k,v in found.items() if k not in reject}


def fetch(codes):
    symbols=[c[-2:].lower()+c[:6] for c in codes if ID.fullmatch(c)]
    req=Request("https://qt.gtimg.cn/q="+",".join(symbols),
                headers={"Referer":"https://finance.qq.com/","User-Agent":"Mozilla/5.0"})
    with urlopen(req,timeout=5) as resp:
        raw=resp.read(512001)
    if len(raw)>512000:
        raise ValueError("ETF batch too large")
    return raw.decode("gb18030")


def augment(packet, authorized, now, reader=fetch, clock=shanghai_now):
    """Never replace a primary row, even for an instrument that did not trade."""
    if packet.get("trade_date")!=now.date().isoformat() or packet.get("source")!="rt_etf_k":
        return packet
    items=packet["items"]
    missing=sorted(c for c in authorized if c not in items or items[c].get("source")=="tencent")
    if not missing or len(missing)>max(BATCH,.12*len(authorized)):
        return packet
    # Rotate, including if more new funds are listed in later years.
    if len(missing)>BATCH:
        start=(int(now.timestamp())//30*BATCH)%len(missing)
        missing=(missing*2)[start:start+BATCH]
    controls=[c for c in ANCHORS if c in items and items[c].get("source")!="tencent"]
    if not controls:
        return packet
    wanted=controls+missing
    raw=reader(wanted)
    received=clock()
    if received.date()!=now.date():
        return packet
    data=parse(raw,wanted,received)
    def matches(c):
        if c not in data:
            return False
        ref=items[c].get("quote") or {}
        other=data[c]["quote"]
        if not ref.get("pre_close") or abs(ref["pre_close"]-other["pre_close"])>.0005:
            return False
        if received.time()>=time(15,3) and (ref.get("as_of") or "")[11:16]>="15:00":
            return (abs(ref["price"]-other["price"])<.0005 and
                    data[c]["volume"]["value"]==items[c]["volume"]["value"])
        return True
    if sum(matches(c) for c in controls)<min(len(controls),2):
        return packet
    changes={c:data[c] for c in missing if c in data and
             data[c]["quote"]["as_of"]>items.get(c,{}).get("quote",{}).get("as_of","")}
    if not changes:
        return packet
    return {**packet,"items":{**items,**changes},"secondary":"tencent",
            "generated_at":received.isoformat(timespec="seconds")}
