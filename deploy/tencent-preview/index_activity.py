"""Trade-date turnover for the six domestic benchmarks. No snapshot is archived."""
from datetime import date
import math

from benchmark_comparison import NAMES
from benchmark_history import receipts, valid_number
from pipeline.stock_api import _Failure
from relay_quotes import publish
from research_valuation import read_packet
from valuation_liquidity import field_value

FIELDS = {"index_daily":"ts_code,trade_date,close,pre_close,pct_chg,vol,amount"}


def boundary(end):
    try:
        return end.replace(year=end.year - 3)
    except ValueError:
        return end.replace(year=end.year - 3, day=28)


def positive(value):
    return valid_number(value) and value > 0


def pair(volume, amount):
    # The native index_daily units are lots and thousands of CNY.
    if positive(volume) and positive(amount):
        return [round(volume * 100, 4), round(amount * 1000, 4)]


def valid_day(day):
    try:
        return date.fromisoformat(day).isoformat() == day
    except (ValueError, TypeError):
        return False


def cached(cache, code, end):
    prior = read_packet(cache/"index-activity"/f"{code}.json")
    if prior.get("code") != code or prior.get("source") != "index_daily" or not isinstance(prior.get("days"),dict):
        return {}
    start = boundary(date.fromisoformat(end)).isoformat()
    return {d:v for d,v in prior["days"].items() if valid_day(d) and start <= d <= end
            and date.fromisoformat(d).weekday() < 5 and isinstance(v,list) and len(v)==2 and all(map(positive,v))}


def attach(cache, code, fields, end):
    if code not in NAMES or not (days:=cached(cache,code,end)):
        return fields
    result = dict(fields)
    last = max(days)
    for i,key in enumerate(("volume","amount")):
        newest = field_value(key,days[last][i],last,"index_daily")
        current = fields.get(key) or {}
        if current.get("as_of","") >= last and positive(current.get("value")):
            if current.get("unit") != newest["unit"] or current.get("source") != "index_daily":
                continue
            # Normalize previously published lot conversions on the first
            # refresh as well as freshly collected values.
            newest = {**current, "value":round(current["value"], 4)}
        values = {day:row[i] for day,row in days.items()}
        values[newest["as_of"]] = newest["value"]
        result[key] = {**newest, "points":[{"date":day,"value":values[day]} for day in sorted(values)]}
    return result


def matches(close, expected):
    return positive(close) and positive(expected) and math.isclose(close,expected,abs_tol=.011,rel_tol=.000002)


def collect_bars(bars, code, reference):
    symbol = code[-2:].lower()+code[:6]
    updates = {}
    for day,row in (bars.get(symbol) or {}).items():
        if (day not in reference or not isinstance(row,dict) or row.get("date") != day or
                row.get("complete") is not True or (row.get("provider") or row.get("source")) != "stock_api"
                or row.get("ts_code",code) != code or row.get("api","index_daily") != "index_daily"
                or not matches(row.get("close"),reference[day]) or row.get("volume_unit") != "lot"
                or row.get("amount_unit") != "CNY_thousand"):
            continue
        if values:=pair(row.get("volume"),row.get("amount")):
            updates[day]=values
    return updates


def verify(rows, code, start, end, reference, known):
    closes = receipts(rows,code,start,end)
    fresh = {}
    for row in rows:
        day=date.fromisoformat(row["trade_date"]).isoformat()
        if not matches(closes[day],reference.get(day)):
            raise _Failure("index_activity_close_mismatch")
        values=pair(row.get("vol"),row.get("amount"))
        if not values:
            raise _Failure("index_activity_missing_units")
        if day in known and any(not math.isclose(v,w,rel_tol=1e-7,abs_tol=1)
                                for v,w in zip(values,known[day])):
            raise _Failure("index_activity_overlap_mismatch")
        fresh[day]=values
    if set(fresh) != set(reference):
        raise _Failure("index_activity_incomplete")
    return fresh


def update_detail(cache, out, code, cutoff):
    from valuation_history import export_public
    path = out/"valuation-history"/"index"/f"{code}.json"
    detail = read_packet(path)
    if detail.get("code") != code or detail.get("kind")!="index" or not isinstance(detail.get("liquidity"),dict):
        return
    fields = attach(cache,code,detail["liquidity"],cutoff)
    if fields != detail["liquidity"] and read_packet(path) == detail:
        export_public(path,{**detail,"liquidity":fields})


def step(client,cache,out,end,now):
    """Only on the idle path, after the close archive yielded its single request."""
    start,cutoff = boundary(end),end.isoformat()
    series = read_packet(out/"benchmark-history.json").get("series",{})
    bars = read_packet(out/"daily-market.json").get("bars",{})
    backoff = cache/"activity-retry.json"
    retry = {k:v for k,v in read_packet(backoff).items() if k in NAMES and positive(v) and v>now.timestamp()}
    attempted = False
    for code in NAMES:
        ref = {d:v for d,v in series.get(code,[]) if start.isoformat()<=d<=cutoff and positive(v)}
        if len(ref)<650 or max(ref)!=cutoff:
            continue
        path = cache/"index-activity"/f"{code}.json"
        prior = read_packet(path)
        if max((prior.get("days") or {}),default="") > cutoff:
            continue
        days = cached(cache,code,cutoff)
        days.update(collect_bars(bars,code,ref))
        if not attempted and code not in retry and ref.keys()-days.keys():
            client.request_fields=FIELDS
            attempted=True
            try:
                rows = client.request_primary("index_daily",{"ts_code":code,
                    "start_date":start.strftime("%Y%m%d"),"end_date":end.strftime("%Y%m%d")},bulk=True)
                days.update(verify(rows,code,start,end,ref,days))
                print("index activity",code,min(days),max(days),len(days),flush=True)
            except _Failure as error:
                if not error.deferred:
                    retry[code]=now.timestamp()+max(6*3600,error.retry_seconds)
                print("index activity",code,error.code,flush=True)
        if days:
            if prior.get("days")!=days:
                publish(path,{"code":code,"source":"index_daily","days":days})
            update_detail(cache,out,code,cutoff)
    if retry or backoff.exists():
        publish(backoff,retry)
    return attempted
