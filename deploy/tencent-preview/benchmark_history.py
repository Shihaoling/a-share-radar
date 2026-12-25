"""Daily close receipts for long-horizon comparisons, using only the shared idle queue."""
from datetime import date, timedelta
import math
import sqlite3
from contextlib import closing
import cycle_history
from pipeline.calendar import is_trading_day
from pipeline.stock_api import _Failure
from relay_quotes import publish
from research_valuation import read_packet

from benchmark_comparison import NAMES, known_gaps

FIELDS = {"index_daily":"ts_code,trade_date,close,pre_close,pct_chg"}
SOURCE = "index_daily"


def valid_number(x):
    return type(x) in (int, float) and math.isfinite(x)


def recent_boundary(end):
    try:
        return end.replace(year=end.year - 10)
    except ValueError:
        return end.replace(year=end.year - 10, day=28)


def boundary(end):
    return min(date(2015, 1, 1), recent_boundary(end))


def longer_closes(out, code, start, end):
    """Share validated index closes with the chart archive. No extra API hit."""
    path = out.parent / "asset-research/cycles/cycles.sqlite3"
    if not path.is_file():
        return {}
    try:
        with closing(cycle_history.sqlite_read(path)) as db:
            days, _ = cycle_history.read_series(db,"index",code)
    except (OSError,sqlite3.Error,ValueError):
        return {}
    return {d:r["close"] for d,r in days.items() if start<=d<=end and
            valid_number(r.get("close")) and r["close"]>0 and cycle_history.valid_date(d)}


def receipts(rows, code, start, end):
    """Keep actual dates only. A date absent from the receipt is never manufactured."""
    if len(rows) >= 3000:
        raise _Failure("index_series_truncated")
    result = {}
    for row in rows:
        if row.get("ts_code") != code:
            raise _Failure("unexpected_index_code")
        try:
            day = date.fromisoformat(row["trade_date"])
        except (KeyError, ValueError, TypeError):
            raise _Failure("invalid_index_date") from None
        if day < start or day > end or day.weekday() >= 5 or is_trading_day(day) is False:
            raise _Failure("unexpected_index_date")
        close, prior, pct = (row.get(k) for k in ("close","pre_close","pct_chg"))
        if not valid_number(close) or close <= 0 or day.isoformat() in result:
            raise _Failure("invalid_index_close")
        if valid_number(prior) and prior > 0 and valid_number(pct) and abs((close/prior-1)*100-pct)>.06:
            raise _Failure("inconsistent_index_change")
        result[day.isoformat()] = close
    if (len(result) < 650 or max(result) < (end-timedelta(days=12)).isoformat()
            or min(result) > (end-timedelta(days=1020)).isoformat()):
        raise _Failure("incomplete_index_closes")
    return result


def listed_closes(daily, code, cutoff):
    key = code[-2:].lower() + code[:6]
    data = {}
    for day, row in (daily.get("bars",{}).get(key) or {}).items():
        if (not isinstance(row,dict) or row.get("date")!=day or day>cutoff or row.get("complete") is not True
                or (row.get("provider") or row.get("source")) not in ("stock_api","sxdata_daily")
                or not valid_number(row.get("close")) or row["close"]<=0):
            continue
        try:
            if is_trading_day(day):
                data[day] = row["close"]
        except (TypeError,ValueError):
            pass
    return data


def step(client, cache, out, end, now):
    """Reuse completed daily bars; at most one range request per eligible idle tick."""
    status_path = cache/"benchmark-retry.json"
    output = out/"benchmark-history.json"
    existing = read_packet(output)
    retry = {k:v for k,v in read_packet(status_path).items() if k in NAMES and v>now.timestamp()}
    start, cutoff = boundary(end), end.isoformat()
    daily = read_packet(out/"daily-market.json")
    data, targets, notes = {}, [], {}
    for code in NAMES:
        series = (existing.get("series") or {}).get(code,[])
        values = {k:v for k,v in series if start.isoformat()<=k<=cutoff and valid_number(v) and v>0}
        updates = listed_closes(daily,code,cutoff)
        values.update(updates)
        long = longer_closes(out,code,start.isoformat(),cutoff)
        if all(abs(values[d]/long[d]-1)<=.00005 for d in values.keys() & long.keys()):
            values = {**long, **values}
        data[code] = values
        if (len(values)<650 or max(values,default="") < cutoff) and code not in retry:
            targets.append(code)
    attempted = False
    if targets:
        code = targets[0]
        # Keep each individual request below the source limit of 3,000 rows.
        start = recent_boundary(end)
        client.request_fields = FIELDS
        try:
            rows = client.request_primary("index_daily", {"ts_code":code,"start_date":start.strftime("%Y%m%d"),
                                          "end_date":end.strftime("%Y%m%d")},bulk=True)
            fresh = receipts(rows,code,start,end)
            overlap = data[code].keys() & fresh.keys()
            if any(abs(data[code][k]/fresh[k]-1)>.0002 for k in overlap):
                raise _Failure("conflicting_index_close")
            data[code].update(fresh)
            if max(fresh)<cutoff:
                retry[code]=now.timestamp()+3*3600
            attempted=True
            print("benchmark archive",code,min(fresh),max(fresh),len(fresh),flush=True)
        except _Failure as err:
            print("benchmark archive",code,err.code,flush=True)
            if err.deferred:
                return True
            retry[code]=now.timestamp()+max(3*3600,err.retry_seconds)
            attempted=True
    for code,values in data.items():
        if values:
            notes[code]={"name":NAMES[code],"first":min(values),"last":max(values),"count":len(values)}
    series = {k:[[d,v[d]] for d in sorted(v)] for k,v in data.items() if v}
    gaps=known_gaps({d for column in data.values() for d in column})
    if series and (existing.get("series")!=series or existing.get("missing_sessions")!=gaps):
        publish(output,{"schema_version":1,"source":SOURCE,"generated_at":now.isoformat(timespec="seconds"),
                        "series":series,"coverage":notes,"missing_sessions":gaps})
    if retry or status_path.is_file():
        publish(status_path,retry)
    return attempted
