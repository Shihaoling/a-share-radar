"""Dated stock eligibility and verified dual listings for evening reconciliation."""
from datetime import date, timedelta
import json
import math
import re

from pipeline.calendar import is_trading_day, next_trading_day, previous_trading_day, shanghai_now

STOCK = re.compile(r"[0-9]{6}\.(?:SH|SZ|BJ)")
MEMBERSHIP_FILE = "listing-dates.json"
STOCK_FIELDS = "ts_code,name,list_status,list_date,delist_date"

# Exact fullname matches in the two index_basic directories, rechecked against
# 60 original SSE closes per series. No generic suffix substitution is allowed.
CSI = {"000812.SH":"000812.CSI", "000813.SH":"000813.CSI", "000949.SH":"000949.CSI"}
CSI_SOURCE = "sxdata_index_daily_csi"
CNI = re.compile(r"98[0-9]{4}\.SZ")
CNI_SOURCE = "index_cni_gap"
MIN_DIRECT_OVERLAP = 20
REPAIR_DAYS = 150
MAX_VERIFICATION_DAYS = 365


def continuous_sessions(first,last,prices):
    """Require every genuine session between an independent anchor and the target."""
    start=date.fromisoformat(first)
    end=date.fromisoformat(last)
    if start>end:
        return False
    while start<=end:
        active=is_trading_day(start)
        if active is None or (active and start.isoformat() not in prices):
            return False
        start+=timedelta(days=1)
    return True

# Saved stock_api closes predate the relay cache names for the mainland
# indices and Shenwan sectors. A code must match the original source family.
DAILY_SOURCES = {
    "stock": frozenset(("daily","equity_cache")),
    "index": frozenset(("index_daily","sxdata_daily","stock_api")),
    "sw": frozenset(("sw_daily","sxdata_daily","stock_api")),
    "ths": frozenset(("ths_daily",)),
    "exchange_sector": frozenset(("index_daily",)),
}
PROVISIONAL = frozenset(("estimate","constituent_estimate","sxdata_rt_idx_k.pre_close"))


def day_text(raw):
    try:
        if isinstance(raw,str) and re.fullmatch(r"[0-9]{8}",raw):
            raw=raw[:4]+"-"+raw[4:6]+"-"+raw[6:]
        if not isinstance(raw,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",raw):
            return None
        return date.fromisoformat(raw).isoformat()
    except (TypeError,ValueError):
        return None


def membership(active, inactive, now):
    """Only an explicit, dated delisting can exclude an old directory entry."""
    as_of = shanghai_now(now).date().isoformat()
    listed, retired, active_codes = {}, {}, set()
    for status,rows in (("L",active),("D",inactive)):
        if not rows or len(rows)>=6000:
            return None
        for row in rows:
            if not isinstance(row,dict):
                continue
            code = row.get("ts_code")
            if not isinstance(code,str) or not STOCK.fullmatch(code):
                continue
            # Active evidence vetoes an exclusion, even if the listing date is
            # missing, unusable or inconsistent. Only dated rows can add names.
            if status=="L" or row.get("list_status")=="L":
                active_codes.add(code)
            if row.get("list_status")!=status:
                continue
            start = day_text(row.get("list_date"))
            end = day_text(row.get("delist_date"))
            if status=="L" and start and start<=as_of:
                listed[code] = start
            if (status=="D" and end and end<=as_of
                    and (row.get("list_date") in (None,"") or (start and start<end))):
                retired[code] = max(end,retired.get(code,""))
    if len(listed)<4000 or not retired:
        return None
    # An active listing or an inconsistent pair must never be suppressed.
    retired = {k:v for k,v in retired.items() if k not in active_codes}
    return dict(source="stock_basic",as_of=as_of,listed=listed,retired=retired)


def roster(path,day):
    try:
        data = json.loads(path.read_bytes())
        as_of = date.fromisoformat(data["as_of"])
        if data.get("source")!="stock_basic" or abs((date.fromisoformat(day)-as_of).days)>10:
            return set(),{}
        active = {code for code,start in data["listed"].items() if STOCK.fullmatch(code)
                  and isinstance(start,str) and day_text(start)==start and start<=day}
        # Delisting day itself may have a final observation. Never exclude it.
        retired = {code:end for code,end in data["retired"].items()
                   if STOCK.fullmatch(code) and isinstance(end,str) and day_text(end)==end and end<day
                   and end<=as_of.isoformat() and code not in data["listed"]}
        return active,retired
    except (TypeError,ValueError,KeyError,AttributeError,OSError):
        return set(),{}


def valid_number(value):
    try:
        return type(value) in (int,float) and math.isfinite(value)
    except OverflowError:
        return False


def daily_group(kind,code):
    if kind in ("stock","index"):
        return kind
    if kind=="sector":
        if code.endswith(".TI"):
            return "ths"
        if code.endswith(".SI"):
            return "sw"
        if code.endswith((".SH",".SZ")):
            return "exchange_sector"
    return None


def official_close(group,code,price,source):
    if not valid_number(price) or price<=0:
        return False
    if source==CNI_SOURCE:
        return group=="exchange_sector" and bool(CNI.fullmatch(code))
    if source==CSI_SOURCE:
        return group=="exchange_sector" and code in CSI
    return source in DAILY_SOURCES.get(group,())


def replaceable(current,price):
    """Only known placeholders, invalid values or a corroborated price may be upgraded."""
    if not current:
        return True
    close,source=current
    return (source in PROVISIONAL or not valid_number(close) or close<=0 or abs(close-price)<=.001)


def insert_close(db,kind,code,day,price,previous,change,source):
    """Caller holds the writer transaction. Never inherit provisional ratios."""
    group=daily_group(kind,code)
    if not official_close(group,code,price,source):
        return 0
    current=db.execute("SELECT close,source FROM bars WHERE kind=? AND code=? AND day=?",
                       (kind,code,day)).fetchone()
    if current and (official_close(group,code,*current) or not replaceable(current,price)):
        return 0
    return db.execute("""INSERT INTO bars(kind,code,day,close,pre_close,pct_chg,source) VALUES(?,?,?,?,?,?,?)
                      ON CONFLICT(kind,code,day) DO UPDATE SET close=excluded.close,
                      pre_close=excluded.pre_close,pct_chg=excluded.pct_chg,source=excluded.source""",
                      (kind,code,day,price,previous,change,source)).rowcount


def connected(by_day,known,new_days):
    """Each new run must join a verified neighbour on at least one side.

    The response may omit a date present locally. Check the previous close at
    *both* seams, including the next original bar after a historical repair.
    """
    for current,(_,previous,_) in by_day.items():
        prior=previous_trading_day(current)
        key=prior.isoformat() if prior else None
        for existing in (by_day,known):
            if key in existing and abs(previous-existing[key][0])>.001:
                return False
    waiting=set(new_days)
    for start in new_days:
        if start not in waiting:
            continue
        before=previous_trading_day(start)
        anchored=bool(before and before.isoformat() in known)
        last=start
        while last in waiting:
            waiting.remove(last)
            following=next_trading_day(last)
            key=following.isoformat() if following else None
            if key not in waiting:
                break
            last=key
        if key in known:
            following_previous=known[key][1]
            if following_previous is not None:
                if not valid_number(following_previous) or abs(following_previous-by_day[last][0])>.001:
                    return False
                anchored=True
            elif key in by_day:
                anchored=True  # the original close and the returned previous close were verified above
        if not anchored:
            return False
    return True


def verified_index_history(db, code, day, fetch):
    """Add only absent closes. Disagreeing overlap, duplicates or other codes fail closed."""
    alias = CSI.get(code)
    if not alias or not day or day_text(day)!=day or is_trading_day(day) is not True:
        return None
    target = date.fromisoformat(day)
    start = (target-timedelta(days=REPAIR_DAYS)).isoformat()
    # Keep the same 20 original closes even after the symbol migrates.
    # A previously checked alias may demonstrate recent continuity, but it
    # never counts as one of those independent closes.
    earliest = (target-timedelta(days=MAX_VERIFICATION_DAYS)).isoformat()
    anchor = db.execute("""SELECT day FROM bars WHERE kind='sector' AND code=? AND source='index_daily'
                        AND day<=? AND close>0 ORDER BY day DESC LIMIT 1 OFFSET ?""",
                        (code,day,MIN_DIRECT_OVERLAP-1)).fetchone()
    if not anchor or day_text(anchor[0])!=anchor[0]:
        return None
    extended=anchor[0]<earliest
    if extended:
        recent=db.execute("""SELECT COUNT(*) FROM bars WHERE kind='sector' AND code=? AND source=?
                             AND day BETWEEN ? AND ? AND close>0""",(code,CSI_SOURCE,start,day)).fetchone()[0]
        if recent<MIN_DIRECT_OVERLAP:
            return None
    verify_from = min(start,anchor[0])
    records = fetch("index_daily",dict(ts_code=alias,start_date=verify_from.replace("-",""),
                                       end_date=day.replace("-","")))
    if not records:
        return None
    by_day,seen = {},set()
    for row in records:
        if not isinstance(row,dict):
            return None
        date_key = day_text(row.get("trade_date"))
        close,previous,pct = (row.get(k) for k in ("close","pre_close","pct_chg"))
        if (row.get("ts_code")!=alias or not date_key or not verify_from<=date_key<=day
                or date_key in seen or not all(map(valid_number,(close,previous,pct)))
                or previous<=0 or close<=0 or abs(100*(close/previous-1)-pct)>.01):
            return None
        seen.add(date_key)
        if is_trading_day(date_key) is True:
            by_day[date_key]=(close,previous,pct)
    if day not in by_day or (extended and not continuous_sessions(verify_from,day,by_day)):
        return None
    before,after=previous_trading_day(verify_from),next_trading_day(day)
    with db:
        # Acquire the short writer lock only after the network call, then
        # re-read any closes stored by a concurrent collector.
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        stored={d:(v,prev,src) for d,v,prev,src in db.execute(
            """SELECT day,close,pre_close,source FROM bars WHERE kind='sector' AND code=? AND day BETWEEN ? AND ?""",
            (code,before.isoformat() if before else verify_from,after.isoformat() if after else day))}
        known={d:row for d,row in stored.items() if official_close("exchange_sector",code,row[0],row[2])}
        common=known.keys() & by_day.keys()
        # Previously inserted CSI bars cannot serve as independent evidence.
        overlap={d for d in common if known[d][2]=="index_daily"}
        if len(overlap)<MIN_DIRECT_OVERLAP:
            return None
        if extended and sum(d>=start and known[d][2]==CSI_SOURCE for d in common)<MIN_DIRECT_OVERLAP:
            return None
        maximum=max(abs(known[d][0]-by_day[d][0]) for d in common)
        new_days=sorted(by_day.keys()-known.keys())
        if (maximum>.001 or not connected(by_day,known,new_days)
                or any(not replaceable((stored[d][0],stored[d][2]),by_day[d][0])
                       for d in new_days if d in stored)):
            return None
        new_days=[d for d in new_days if d>=start]
        inserted=sum(insert_close(db,"sector",code,d,*by_day[d],CSI_SOURCE) for d in new_days)
    return dict(source_code=alias,overlap=len(overlap),max_error=round(maximum,7),added=inserted,
                first=min(new_days,default=None),last=max(new_days,default=None))
