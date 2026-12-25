"""Intraday A-share aggregates from the relay's existing cumulative per-symbol snapshots."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
import json
import math

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now

ESTIMATES = ("market_cap","float_market_cap","pe_ttm","pb","dividend_yield","below_book_pct")


def finite(value):
    return type(value) in (float,int) and math.isfinite(value)


def financing_parts(row):
    """Return one coherent publication. A subtotal is never an A-share balance."""
    raw, codes = row.get("financing_by_exchange"), row.get("exchanges")
    if (not isinstance(raw, dict) or not raw or not isinstance(codes, list)
            or len(codes)!=len(raw) or not all(c in codes for c in raw)
            or not raw.keys() <= {"SSE","SZSE","BSE"}
            or any(type(v) is not int or not 0 <= v < 2**53 for v in raw.values())):
        return {}
    total = row.get("financing_balance")
    if len(raw)==3:
        if not finite(total) or total != sum(raw.values()):
            return {}
    elif total is not None:
        return {}
    return {k:raw[k] for k in ("SSE","SZSE","BSE") if k in raw}


def daily_value(row, key):
    """Reject mismatched components before selecting an observation or computing a ratio."""
    value = row.get(key)
    if not finite(value):
        return None
    if key in ("trading_volume","trading_amount"):
        parts = [row.get(m+key[7:]) for m in ("sh","sz")]
        if not all(finite(v) and v>=0 for v in parts) or abs(sum(parts)-value)>.5:
            return None
    if key in ("advancing_pct","below_book_pct") and not 0<=value<=100:
        return None
    if key.startswith("financing_"):
        if value<0 or not isinstance(row.get("exchanges"),list) or not all(
                k in row["exchanges"] for k in ("SSE","SZSE","BSE")):
            return None
        base={"financing_pct":"market_cap","financing_float_pct":"float_market_cap"}.get(key)
        if base:
            cap, debt=row.get(base),row.get("financing_balance")
            if not positive(cap) or not finite(debt) or debt<0 or abs(100*debt/cap-value)>.000001:
                return None
            stamps=row.get("_snapshots")
            if isinstance(stamps,dict) and (base in stamps or "financing_balance" in stamps):
                return None
    return value


def checked(row, day, now):
    if not isinstance(row,dict) or not day or row.get("date")!=day:
        return None
    try:
        at=datetime.fromisoformat(row["as_of"])
        if (at.utcoffset()!=timedelta(hours=8) or at.date().isoformat()!=day or at>now+timedelta(seconds=5)
                or is_trading_day(at.date()) is not True):
            return None
        minute=60*at.hour+at.minute
        if not (570<=minute<=691 or 780<=minute<=905) or (row.get("settled") and minute<900):
            return None
        counts=[row[key] for key in ("advancing","flat","declining")]
        if not all(type(v) is int and v>=0 for v in counts) or not sum(counts):
            return None
        if any(daily_value(row,k) is None for k in ("trading_volume","trading_amount","advancing_pct")):
            return None
        if abs(counts[0]*100/sum(counts)-row["advancing_pct"])>.00001:
            return None
        return row
    except (TypeError,KeyError,OverflowError,ValueError):
        return None


def estimate_readings(row):
    """Carry provenance with the individual estimate, even during a feed rollover."""
    values=row.get("estimates")
    if not isinstance(values,dict) or values.get("base_date")!=str(previous_trading_day(row["date"])):
        return
    provenance=values.get("observations",{})
    if not isinstance(provenance,dict):
        return
    for key in ESTIMATES:
        value=daily_value(values,key)
        if value is None or value<0 or (key not in ("dividend_yield","below_book_pct") and not value):
            continue
        point=provenance.get(key,{"as_of":row["as_of"],"stock_count":values.get("stock_count")})
        if not isinstance(point,dict) or type(point.get("stock_count")) is not int or point["stock_count"]<=0:
            continue
        try:
            at=datetime.fromisoformat(point["as_of"])
            minute=at.hour*60+at.minute
            if (at.utcoffset()==timedelta(hours=8) and at.date().isoformat()==row["date"]
                    and at<=datetime.fromisoformat(row["as_of"]) and (570<=minute<=691 or 780<=minute<=905)):
                yield key,value,point["as_of"],point["stock_count"]
        except (KeyError,TypeError,ValueError,OverflowError):
            continue


def newest(previous, candidate, day, now):
    """A transient empty batch must never erase or rewind the day's observation."""
    valid = [r for r in (checked(previous,day,now),checked(candidate,day,now)) if r]
    if not valid:
        return None
    best=max(valid,key=lambda r:(bool(r.get("settled")),r["as_of"],r is candidate))
    points={}
    for row in valid:
        for key,value,stamp,count in estimate_readings(row):
            if stamp<=best["as_of"] and (key not in points or stamp>=points[key][0]):
                points[key]=(stamp,value,count)
    if not points and "estimates" not in best:
        return best
    merged=best.copy()
    merged.pop("estimates",None)
    if points:
        count=max(points.values(),key=lambda point:point[0])[2]
        values=dict(stock_count=count,base_date=str(previous_trading_day(day)))
        carried={}
        for key,(stamp,value,n) in points.items():
            values[key]=value
            if stamp!=best["as_of"] or n!=count:
                carried[key]=dict(as_of=stamp,stock_count=n)
        if carried:
            values["observations"]=carried
        merged["estimates"]=values
    return merged


def restore(path, now, baseline):
    """Keep a separate previous close for closed sessions and pre-open only."""
    try:
        packet=json.loads(path.read_bytes())
    except (OSError,ValueError):
        return None,None
    if not isinstance(packet,dict) or packet.get("source")!="sxdata_relay":
        return None,None
    today=now.date().isoformat()
    raw=packet.get("market_pulse")
    if not isinstance(raw,dict) or packet.get("trade_date")!=raw.get("date"):
        raw=None
    prior=newest(packet.get("last_close_pulse"),raw,str(baseline),now) if baseline else None
    return checked(raw,today,now),prior if prior and prior["as_of"][11:16]>="14:57" else None


def public_pulse(feed, now):
    now=shanghai_now(now)
    today=now.date().isoformat()
    if not isinstance(feed,dict) or feed.get("source")!="sxdata_relay" or feed.get("trade_date")!=today:
        return None,None
    clock=now.strftime("%H:%M")
    if is_trading_day(now.date()) is False or clock<"09:30":
        prior=previous_trading_day(now.date())
        row=checked(feed.get("last_close_pulse"),str(prior),now)
        if not row or row["as_of"][11:16]<"14:57":
            return None,None
        clock="15:00"
    else:
        row=checked(feed.get("market_pulse"),today,now)
        if not row:
            return None,None
    stamp=row["as_of"][11:16]
    if clock>="15:00":
        status="收盘快照" if row.get("settled") else "更新延迟" if stamp<"14:57" else "尾盘快照"
    elif "11:30"<=clock<"13:00":
        status="午间休市" if stamp>="11:27" else "更新延迟"
    else:
        status="更新延迟" if (now-datetime.fromisoformat(row["as_of"])).total_seconds()>180 else "盘中"
    return row,status


def observed_history(packet, feed, now):
    """Provide the assistant with the same per-field readings as the overview.

    Keep estimates out of official files and never use them to derive leverage.
    """
    history=packet.get("history")
    history=history if isinstance(history,list) else []
    row,status=public_pulse(feed,now)
    if not row:
        return history
    day=row["date"]
    matches=[r for r in history if isinstance(r,dict) and r.get("date")==day]
    if len(matches)>1:
        return history
    data=dict(matches[0] if matches else {"date":day})
    details={}
    stamp=row["as_of"][11:19]
    for key in ("trading_volume","trading_amount","advancing_pct"):
        if daily_value(data,key) is not None:
            continue
        data[key]=row[key]
        details[key]=status+" "+stamp
        if key=="advancing_pct":
            data.update(up_count=row["advancing"],down_count=row["declining"],flat_count=row["flat"])
        else:
            field=key.split("_")[1]
            data.update({m+"_"+field:row[m+"_"+field] for m in ("sh","sz")})
            data[field+"_basis"]="逐股汇总 · "+status
    for key,value,when,count in estimate_readings(row):
        if daily_value(data,key) is None:
            if key in ("market_cap","float_market_cap"):
                data["financing_pct" if key=="market_cap" else "financing_float_pct"]=None
            data[key]=value
            details[key]="估算 "+when[11:19]+"，基准日 "+row["estimates"]["base_date"]+"，样本 "+str(count)+" 只"
    if not details:
        return history
    data["_snapshots"]=details
    if matches:
        return [data if r is matches[0] else r for r in history]
    return [*history,data]


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def observed(q, day, now):
    if (not q or q.get("quote_date") != day or q.get("provider") != "stock_api"
            or q.get("timestamp_quality") != "source_reported" or q.get("volume_unit") != "share"
            or not all(positive(q.get(k)) for k in ("volume", "amount", "price", "previous_close"))):
        return False
    try:
        stamp = datetime.fromisoformat(q["quote_timestamp"])
    except (KeyError, TypeError, ValueError):
        return False
    if stamp.utcoffset() != timedelta(hours=8) or stamp.date() != now.date() or stamp > now:
        return False
    minute = stamp.hour * 60 + stamp.minute
    return 565 <= minute <= 691 or 780 <= minute <= 905


def load_items(path, day, floats=False):
    try:
        packet = json.loads(path.read_bytes())
        if floats:
            entries = ((key[6:], row.get("float_shares", {})) for key, row in packet["items"].items()
                       if key.startswith("stock:") and isinstance(row, dict))
            return {code: row["value"] for code, row in entries if isinstance(row, dict)
                    and row.get("as_of") == day and row.get("unit") == "股" and positive(row.get("value"))}
        if packet.get("trade_date") == day:
            return {c: r for c, r in packet["items"].items() if isinstance(r, dict) and positive(r.get("market_cap"))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {}


def version(path):
    try:
        v = path.stat()
        return v.st_ino, v.st_mtime_ns, v.st_size
    except OSError:
        return None


def daily_row(path, day):
    try:
        history = json.loads(path.read_bytes())["history"]
        return next((r for r in reversed(history) if r.get("date") == day), {})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


class MarketPulse:
    def __init__(self, directory):
        self.valuation = directory / "valuation-stock.json"
        self.liquidity = directory / "valuation-history/liquidity.json"
        self.daily = directory / "market-fundamentals.json"
        self.revision = None
        self.base = {}
        self.floats = {}
        self.counts = {}

    def refresh(self, day):
        from valuation_history import stock_class
        revision = day, version(self.valuation), version(self.liquidity), version(self.daily)
        if self.revision == revision:
            return
        raw = load_items(self.valuation, day) if day else {}
        self.base = {c: r for c, r in raw.items() if stock_class(c) == "A股"}
        self.close = daily_row(self.daily, day) if day else {}
        self.counts = Counter(c[-2:] for c in self.base)
        for ex, count in (self.close.get("stock_counts") or {}).items():
            if positive(count):
                self.counts[ex] = max(self.counts[ex], count)
        self.floats = load_items(self.liquidity, day, True) if self.base else {}
        self.revision = revision

    def estimates(self, sample, day):
        from market_fundamentals import stock_totals
        # Share counts and financials stay fixed. Reprice individual ratios before
        # applying the same positive-earnings / equity and dividend rules as daily data.
        prices, liquidity = {}, {}
        for code, q in sample.items():
            row = self.base.get(code)
            if not row:
                continue
            price = q["price"]
            factor = price / q["previous_close"]
            fields = {"market_cap": row["market_cap"] * factor}
            for k in ("pe_ttm", "pb"):
                if positive(row.get(k)):
                    fields[k] = row[k] * factor
            dv = row.get("dv_ttm")
            if positive(dv) or type(dv) in (float, int) and dv == 0:
                fields["dv_ttm"] = dv / factor
            prices[code] = fields
            if code in self.floats:
                liquidity[code] = {"float_mv": price * self.floats[code]}
        counts = Counter(c[-2:] for c in prices)
        if any(not counts[ex] or counts[ex] < .98 * self.counts[ex] for ex in ("SH","SZ","BJ")):
            return None
        prior_cap = math.fsum(self.base[c]["market_cap"] for c in prices)
        if prior_cap < .99 * math.fsum(r["market_cap"] for r in self.base.values()):
            return None
        totals = stock_totals(prices, liquidity)
        result = {"base_date": day, "stock_count": len(prices)}
        # Issuer-level caps do not sum to the exchange's A-share total. Apply
        # only the matched basket's price return to yesterday's published level.
        if positive(self.close.get("market_cap")):
            current_cap = math.fsum(row["market_cap"] for row in prices.values())
            result["market_cap"] = round(self.close["market_cap"] * current_cap / prior_cap)
        for key in ("float_market_cap", "pe_ttm", "pb", "below_book_pct", "dividend_yield"):
            if totals.get(key) is not None:
                result[key] = totals[key]
        return result

    def snapshot(self, quotes, universe, now, previous):
        from valuation_history import stock_class
        day = now.date().isoformat()
        base_day = previous.isoformat() if previous else None
        self.refresh(base_day)
        roster = Counter()
        stamps = {"SH": [], "SZ": []}
        sample = {}
        for code in universe:
            if stock_class(code) != "A股":
                continue
            ex = code[-2:]
            roster[ex] += 1
            q = quotes.get(code)
            if observed(q, day, now) and q["id"] == code:
                sample[code] = q
                if ex in stamps:
                    stamps[ex].append(q["quote_timestamp"])
        # The directory includes delistings. Use the previous session's active
        # counts when available. Never treat a watchlist-only batch as the market.
        if any(len(times) < max({"SH": 1800, "SZ": 2300}[ex], .90 * roster[ex], .98 * self.counts.get(ex, 0))
               for ex, times in stamps.items()):
            return None
        # At least 80% of each exchange has a quote at or after this time.
        as_of = min(sorted(times)[len(times)//5] for times in stamps.values())
        if as_of[11:16] < "09:30":
            return None
        close = day + "T15:00:00+08:00"
        settled = all(sum(stamp >= close for stamp in times) >= .99 * len(times)
                      for times in stamps.values())
        result = {"date": day, "as_of": as_of, "settled": settled}
        advancing = declining = 0
        for ex in stamps:
            rows = [q for c, q in sample.items() if c.endswith("." + ex)]
            result[ex.lower()+"_volume"] = round(math.fsum(q["volume"] for q in rows))
            result[ex.lower()+"_amount"] = round(math.fsum(q["amount"] for q in rows), 2)
            advancing += sum(q["price"] > q["previous_close"] for q in rows)
            declining += sum(q["price"] < q["previous_close"] for q in rows)
        total = sum(map(len, stamps.values()))
        result.update(trading_volume=result["sh_volume"]+result["sz_volume"],
                      trading_amount=round(result["sh_amount"]+result["sz_amount"], 2),
                      advancing=advancing, declining=declining, flat=total-advancing-declining,
                      advancing_pct=round(100*advancing/total, 6))
        bj = sorted(q["quote_timestamp"] for c, q in sample.items() if c.endswith(".BJ"))
        if (self.base and len(bj) >= 150
                and datetime.fromisoformat(as_of) - datetime.fromisoformat(bj[len(bj)//2]) <= timedelta(minutes=3)
                and (values := self.estimates(sample, base_day))):
            result["estimates"] = values
        return result
