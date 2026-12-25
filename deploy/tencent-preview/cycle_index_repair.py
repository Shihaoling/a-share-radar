"""Recover isolated missing daily index bars, never overwrite the main provider.

Use an independently timestamped unadjusted bar, verify its neighbouring
sessions against primary closes and require agreement with the next
session's reported *previous* close. Never infer a bar from that reference.
"""
from datetime import date, timedelta
import math
import re

from cycle_history import known_sessions, read_series, CSI_ALIASES
from cycle_inputs import save_parts
from equity_hongkong import DAILY, remote

FEED = "index_tencent_gap"
CN = re.compile(r"[0-9]{6}\.(?:SH|SZ)")
INTERVAL = 7 * 86400


def candidates(days):
    """Only bridge a single exchange day bracketed by two confirmed closes."""
    dates = sorted(d for d, r in days.items() if r.get("close", 0) > 0)
    if len(dates) < 2:
        return
    start, end = dates[0], dates[-1]
    sessions = [d for y in range(int(start[:4]), int(end[:4]) + 1)
                for d in known_sessions("CN", y) if start <= d <= end]
    for left, day, right in zip(sessions, sessions[1:], sessions[2:]):
        if (days.get(day, {}).get("close") is None
                and days.get(left, {}).get("close")
                and days.get(right, {}).get("close")
                and days[right].get("previous_close")):
            yield left, day, right


def positive(value):
    if isinstance(value, bool):
        raise ValueError("invalid quote")
    n = float(value)
    if not math.isfinite(n) or not 0 < n < 1e12:
        raise ValueError("invalid quote")
    return n


def verified(symbol, data, dates, days):
    start, day, end = dates
    rows = data["data"][symbol]["day"]
    if len(rows) != 3 or tuple(row[0] for row in rows) != dates:
        raise ValueError("ambiguous dates")
    references = (days[start]["close"], days[end]["previous_close"], days[end]["close"])
    for row, value in zip(rows, references):
        # Tencent can round a 4-decimal index to two decimal places.
        if abs(positive(row[2]) - positive(value)) > .0051:
            raise ValueError("index close mismatch")
    o, close, high, low = map(positive, rows[1][1:5])
    if not low <= min(o, close) <= max(o, close) <= high:
        raise ValueError("invalid range")
    # Keep the alternate independent bar's precision. Only carry volume
    # across when both neighbours confirm the same lot unit.
    volume = positive(rows[1][5]) * 100
    if not all(days[d].get("volume") and abs(positive(r[5])*100-days[d]["volume"]) < 100
               for r,d in ((rows[0],start),(rows[2],end))):
        volume = None
    prior = references[0]
    return [day,close,round(100*(close/prior-1),6),volume,None,o,high,low,prior]


def verified_csi(code, data, dates, days):
    """Validate a dated disclosure against two adjacent primary sessions.

    CSI publishes points rounded to 0.01 and traded value in 100 million.
    Accept volume and value independently, only when both surrounding
    sessions confirm that unit and the identity of the series.
    """
    records = data.get("data")
    if (not CN.fullmatch(code) or str(data.get("code"))!="200" or data.get("success") is not True
            or not isinstance(records,list) or len(records)!=3 or
            any(row.get("indexCode")!=code[:6] or row.get("tradeDate")!=when.replace("-","")
                for when,row in zip(dates,records))):
        raise ValueError("unexpected publication")
    return validated_disclosure(records,dates,days,volume_scale=1)


def verified_cni(code, payload, dates, days):
    data = payload.get("data") or {}
    fields = data.get("item",[])
    if (payload.get("code")!=200 or not code.endswith(".SZ") or not CN.fullmatch(code)
            or data.get("indexCode")!=code[:6] or len(set(fields))!=len(fields)):
        raise ValueError("unexpected CNI index")
    bars = [dict(zip(fields,r,strict=True)) for r in reversed(data.get("data",[]))]
    if len(bars)!=3 or tuple(bar["timestamp"] for bar in bars)!=tuple(dates):
        raise ValueError("unexpected CNI sessions")
    for bar in bars:
        if abs(positive(bar["current"])-positive(bar["close"]))>.0001:
            raise ValueError("CNI close mismatch")
        bar["changePct"]=float(bar["percent"].removesuffix("%"))
        bar["tradingValue"]=bar.get("amount")
        bar["tradingVol"]=bar.get("volume")
    return validated_disclosure(bars,dates,days,volume_scale=1e6)


def validated_disclosure(records, dates, days, *, volume_scale):
    start, day, end = dates
    if not (start < day < end and [d for y in range(int(start[:4]),int(end[:4])+1)
            for d in known_sessions("CN",y) if start < d < end]==[day]):
        raise ValueError("not adjacent sessions")
    refs = [days[start]["close"],days[end]["previous_close"],days[end]["close"]]
    for raw, expected in zip(records,refs):
        if abs(positive(raw["close"])-positive(expected)) > .0051:
            raise ValueError("unexpected close")
    bar = records[1]
    opening, high, low, close = (positive(bar[k]) for k in ("open","high","low","close"))
    if not low<=min(close,opening)<=max(close,opening)<=high:
        raise ValueError("unexpected range")
    prior = refs[0]
    change = 100*(close/prior-1)
    if not math.isfinite(float(bar["changePct"])) or abs(change-float(bar["changePct"]))>.011:
        raise ValueError("unexpected daily percentage")
    def corroborated(key, source, scale, tolerance):
        try:
            for d,r in ((start,records[0]),(end,records[2])):
                if abs(positive(days[d][key])-positive(r[source])*scale)>tolerance:
                    return None
            return round(positive(bar[source])*scale)
        except (KeyError,ValueError,TypeError):
            return None
    volume = corroborated("volume","tradingVol",volume_scale,volume_scale*.005+1)
    value = corroborated("amount","tradingValue",1e8,500001)
    return [day,close,round(change,6),volume,value,opening,high,low,prior]


def issuer_bar(db, code, payload, dates, provider):
    days,_ = read_series(db,"index",code)
    if provider=="index_cni_gap":
        point = verified_cni(code,payload,dates,days)
    elif provider=="index_csi_gap":
        original = CSI_ALIASES.get(code,code)
        if code!=original:
            peer,_ = read_series(db,"index",original)
            common = sorted((days.keys() & peer.keys()) - {dates[1]},key=lambda d:abs(
                (date.fromisoformat(d)-date.fromisoformat(dates[1])).days))[:120]
            if len(common)<60 or any(days[d].get(key) is None or days[d][key]!=peer[d].get(key)
                    for d in common for key in ("close","previous_close","amount","volume")):
                raise ValueError("unconfirmed dual code")
        point = verified_csi(original,payload,dates,days)
    else:
        raise ValueError("unexpected publication")
    known = days.get(dates[1],{}).get("close")
    if known and abs(known-point[1])>.0051:
        raise ValueError("conflict with existing close")
    return point


def step(db, codes, now, *, fetch=remote):
    """A single bounded read at most, at idle time. No user-provided URLs."""
    ts = int(now.timestamp())
    for code in codes:
        if not CN.fullmatch(code):
            continue
        marker = FEED + "/" + code
        row = db.execute("SELECT retry FROM receipts WHERE tag=?", (marker,)).fetchone()
        if row and row[0] > ts:
            continue
        # A recent-only snapshot cannot establish a historical gap.
        if not db.execute("SELECT 1 FROM parts WHERE symbol=? AND feed='index_daily' LIMIT 1",
                          (code,)).fetchone():
            continue
        days, _ = read_series(db, "index", code)
        if sum(bool(x.get("close")) for x in days.values()) < 250:
            continue
        cutoff = (now.date() - timedelta(days=5)).isoformat()
        eligible = next((dates for dates in candidates(days) if dates[1] < cutoff and
                         not db.execute("SELECT 1 FROM receipts WHERE tag=? AND retry>?",
                                        (marker+"/"+dates[1],ts)).fetchone()), None)
        if not eligible:
            with db:
                db.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
                           (marker, ts, ts+86400, 0, "checked"))
            continue
        a, d, b = eligible
        symbol = code[-2:].lower() + code[:6]
        status, count = "unconfirmed", 0
        try:
            payload = fetch(f"{DAILY}{symbol},day,{a},{b},10,")
            point = verified(symbol, payload, eligible, days)
            with db:
                save_parts(db, FEED, ts, {code:[point]})
            status, count = "ok", 1
        except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError):
            pass
        with db:
            db.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
                       (marker+"/"+d,ts,ts+INTERVAL,count,status))
        print("index repair", code, d, status, flush=True)
        return True
    return False
