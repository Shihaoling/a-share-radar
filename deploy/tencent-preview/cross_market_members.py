"""A/H constituent moves on the mainland clock, from existing local deposits only."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time
import json
import math
import sqlite3

from equity_board import HK_CODE, HK, decode, recent_hk_day
from global_indices import session
from pipeline.calendar import is_trading_day, shanghai_now
from research_valuation import read_packet


def _price(value):
    return type(value) in (int,float) and math.isfinite(value) and value>0


def _overlap(stamp, windows):
    clock=stamp.time()
    return (time(9,30)<=clock<=time(11,30) or time(13)<=clock<=time(15)) and any(
        start<=clock<=end for start,end in windows)


def _quotes(packet, symbols, target, now):
    day=target.isoformat()
    quotes=packet.get("items") if isinstance(packet,dict) and packet.get("day")==day else None
    if not isinstance(quotes,dict):
        return
    for code in symbols:
        raw=quotes.get(code)
        if not isinstance(raw,list) or not HK_CODE.fullmatch(code):
            continue
        try:
            q=decode(code,raw)
            stamp=datetime.fromisoformat(q["quote_timestamp"])
            if stamp.tzinfo is None or stamp>now or stamp.astimezone(HK).date()!=target:
                continue
            price,prior=q["price"],q["previous_close"]
            pct=q["change_pct"]
            if (not _price(price) or not _price(prior) or type(pct) not in (float,int)
                    or not math.isfinite(pct) or not math.isclose(100*(price/prior-1),pct,abs_tol=.000001)):
                continue
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
        yield code,stamp.astimezone(HK),price,prior,pct


def live_members(packet, symbols, now):
    """Hong Kong midday and closing auction ticks do not extend an A-share board."""
    target=now.date()
    windows=session("HK",target)
    if not windows or not is_trading_day(target):
        return {}
    # These observations belong in constituent history only. In particular,
    # keep HKD amounts out of yuan aggregates and the mainland daily price base.
    return {code:dict(code=code,quote_at=stamp.isoformat(timespec="seconds"),
                      price=price,change_pct=pct)
            for code,stamp,price,_,pct in _quotes(packet,symbols,target,now) if _overlap(stamp,windows)}


def exchange_prices(packet, symbols, now):
    """The price table can show a Hong Kong quote later than the A-share close.
    It retains its own timestamp. Never feed those rows into a 15:00 sample.
    """
    target=recent_hk_day(now)
    windows=session("HK",target)
    rows=[]
    for code,stamp,price,_,pct in _quotes(packet,symbols,target,now):
        if not any(start<=stamp.time()<=end for start,end in windows):
            continue
        row=dict(code=code,price=price,change_pct=pct,quote_at=stamp.isoformat(timespec="seconds"),currency="HKD")
        quote=decode(code,packet["items"][code])
        if quote.get("volume_unit")=="share" and _price(quote.get("volume")):
            row.update(volume=quote["volume"],volume_unit="share")
        rows.append(row)
    return rows


def member_changes(state, day, symbols, *, now=None):
    """Return exact observed HK minute moves, indexed by mainland wall clock.
    No currency conversion is needed for dimensionless individual returns.
    """
    symbols={s for s in symbols if HK_CODE.fullmatch(s)}
    path=state/"equities/history.sqlite3"
    if not symbols or not path.is_file():
        return {}
    now=now or shanghai_now()
    target=date.fromisoformat(day)
    windows=session("HK",target)
    if not windows or not is_trading_day(target) or target>now.date():
        return {}
    current=read_packet(state/"quote-output/equities/hk.json")
    bases={c:prior for c,_,_,prior,_ in _quotes(current,symbols,target,now)}
    output=defaultdict(dict)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
            for c in symbols:
                record=db.execute("SELECT points FROM minutes WHERE code=? AND day=?",(c,day)).fetchone()
                if not record:
                    continue
                official=db.execute("""SELECT previous FROM prices WHERE code=? AND day=?
                         AND source in ('hkex','tencent_checked')""",(c,day)).fetchone()
                prior=official[0] if official and _price(official[0]) else bases.get(c)
                if not _price(prior):
                    continue
                try:
                    points=json.loads(record[0])
                except (ValueError,TypeError):
                    continue
                if not isinstance(points,list):
                    continue
                prices={}
                invalid=set()
                for point in points:
                    if not isinstance(point,list) or len(point)!=2 or not _price(point[1]):
                        continue
                    try:
                        at=datetime.fromisoformat(point[0])
                        if at.tzinfo is None or at>now:
                            continue
                        at=at.astimezone(HK)
                    except (TypeError,ValueError,OverflowError):
                        continue
                    if at.date()!=target or at.second or at.microsecond or not _overlap(at,windows):
                        continue
                    label=at.strftime("%H:%M")
                    if prices.setdefault(label,point[1])!=point[1]:
                        invalid.add(label)
                for label,price in prices.items():
                    pct=(price/prior-1)*100
                    if label not in invalid and math.isfinite(pct):
                        output[label][c]=pct
    except (OSError,sqlite3.Error):
        return {}
    return output
