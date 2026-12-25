"""Use the latest complete published index weights available on the observation date."""
from calendar import monthrange
from datetime import date, timedelta
import math
import re

from pipeline.calendar import previous_trading_day
from pipeline.stock_api import FIELDS, _Failure
from relay_quotes import publish
from research_valuation import number, read_packet, valid_value

API = "index_weight"
DOC = "https://tushare.pro/document/2?doc_id=96"
NATIVE = ("000001.SH","000005.SH","000006.SH","000016.SH","000300.SH","000688.SH","000852.SH","000905.SH",
          "399001.SZ","399005.SZ","399006.SZ","399016.SZ","399673.SZ")
ALIASES = {"399300.SZ":"000300.SH", "399905.SZ":"000905.SH"}


def complete_weights(code, rows, target):
    daily, conflicts = {}, set()
    for row in rows:
        if row.get("index_code") != code:
            continue
        try:
            stamp = date.fromisoformat(row["trade_date"]).isoformat()
        except (KeyError, ValueError, TypeError):
            continue
        if stamp > target:
            continue
        stock, weight = row.get("con_code"), row.get("weight")
        if not re.fullmatch(r"[0-9A-Z.-]{2,16}", str(stock or "")) or not number(weight) or not 0 <= weight <= 100:
            conflicts.add(stamp)
            continue
        basket = daily.setdefault(stamp, {})
        if stock in basket and weight != basket[stock]:
            conflicts.add(stamp)
        basket[stock] = weight
    return {d:basket for d,basket in daily.items() if d not in conflicts and 99 <= sum(basket.values()) <= 101}


def collect(cache, target, request):
    FIELDS[API] = "index_code,con_code,trade_date,weight"
    end = date.fromisoformat(target)
    month_end = end.replace(day=monthrange(end.year,end.month)[1])
    expected = previous_trading_day(month_end,include_today=True)
    if expected and expected > end:
        expected = previous_trading_day(end.replace(day=1),include_today=False)
    for code in NATIVE:
        path = cache / ("index-weights-" + code + ".json")
        saved = read_packet(path)
        if saved.get("checked_on")==target or (expected and expected.isoformat() in saved.get("weights",{})):
            continue
        # Once the most recent completed month is present, refresh again after the next month-end.
        start = end - timedelta(days=45)
        try:
            params = {"index_code":code,"start_date":start.strftime("%Y%m%d"),"end_date":end.strftime("%Y%m%d"),"limit":5000}
            observations = complete_weights(code, request(API,params), target)
            weights = {**saved.get("weights",{}), **observations}
            publish(path, {"code":code, "checked_on":target, "weights":dict(sorted(weights.items())[-15:])})
        except _Failure as error:
            print("index weights",code,error.code,flush=True)
            if error.code in {"rate_limited","upstream_cooldown"}:
                break


def points(cache, code, snapshots):
    packet = read_packet(cache / ("index-weights-" + ALIASES.get(code,code) + ".json"))
    weights = packet.get("weights",{})
    results = []
    for d, snap in sorted(snapshots.items()):
        stamp = max((v for v in weights if v <= d),default=None)
        if not stamp or (date.fromisoformat(d)-date.fromisoformat(stamp)).days > 62:
            continue
        basket = weights[stamp]
        observations = [(w,snap["items"].get(c,{}).get("dv_ttm")) for c,w in basket.items()]
        known = [(w,v) for w,v in observations if w>0 and valid_value("dv_ttm", v)]
        total = math.fsum(basket.values())
        covered = math.fsum(w for w,_ in known)
        if total > 0 and covered/total >= .7:
            results.append({"date":d, "value":round(math.fsum(w*v for w,v in known)/covered,6),
                            "membership_as_of":stamp,"sample_count":len(known),"total_count":len(basket),
                            "weight_coverage_pct":round(covered/total*100,2)})
    return results
