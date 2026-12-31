"""Chart only observed prices and source-reported heat-list changes, with their original timestamps."""
from bisect import bisect_right
from contextlib import closing
from datetime import datetime, timedelta
import math
import json
import sqlite3

from market_clock import LABELS as SESSION_MINUTES
from public_snapshot_db import file_version, reusable_version

from pipeline.calendar import SHANGHAI, previous_trading_day


WRITE_CHART_POINT = """INSERT INTO chart_points VALUES(?,?,?,?,?,?)
    ON CONFLICT(kind,code,day,minute) DO UPDATE SET stamp=excluded.stamp,price=excluded.price
    WHERE excluded.stamp>=chart_points.stamp"""


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def observation(stamp, value, day, *, percentage=False):
    if not finite(value) or (value < -100 if percentage else value <= 0):
        return None
    try:
        t = datetime.fromisoformat(stamp)
        if t.tzinfo is None:
            return None
        t = t.astimezone(SHANGHAI)
    except (ValueError, TypeError, OverflowError):
        return None
    return (t.isoformat(timespec="seconds"), value) if t.date().isoformat() == day else None


def archive_heat(path, rows, known, now, publish):
    series = {}
    day = now.date().isoformat()
    if path.exists():
        try:
            previous = json.loads(path.read_bytes())
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict) or not isinstance(previous.get("series", {}), dict):
            previous = {}
        if previous.get("day") == day:
            series = previous.get("series", {})
        elif str(previous.get("day", "")) > day:
            return
    for r in rows:
        code = r.get("ts_code")
        if code not in known or r.get("data_type") != "概念板块" or str(r.get("trade_date")).replace("-","") != day.replace("-",""):
            continue
        try:
            t = datetime.fromisoformat(r["rank_time"])
        except (ValueError, TypeError, KeyError):
            continue
        t = t.astimezone(SHANGHAI) if t.tzinfo else t.replace(tzinfo=SHANGHAI)
        point = observation(t.isoformat(), r.get("pct_change"), day, percentage=True)
        if point and t <= now:
            series.setdefault(code, {})[point[0]] = point[1]
    if series:
        publish(path, {"day":day, "series":series})


def relative_changes(points, prior, percentage, benchmark, bench_points, day):
    """Pair with the last observed benchmark point at or before the asset timestamp."""
    bench_prior = benchmark.get("previous_close")
    if (benchmark.get("quote_date") != day or not finite(bench_prior) or bench_prior <= 0
            or not percentage and (not finite(prior) or prior <= 0)):
        return []
    sample = {}
    for row in bench_points:
        if not isinstance(row, (list,tuple)) or len(row)<2:
            continue
        point = observation(row[0],row[1],day)
        if point:
            sample[datetime.fromisoformat(point[0]).timestamp()] = point[1]
    stamps = sorted(sample)
    result = []
    for stamp, price in points:
        at = datetime.fromisoformat(stamp).timestamp()
        idx = bisect_right(stamps,at)-1
        if idx>=0 and at-stamps[idx]<=90:
            change = price if percentage else (price/prior-1)*100
            result.append([stamp,change-(sample[stamps[idx]]/bench_prior-1)*100])
    return result


def confirmed_stock_minutes(db, code, day, cutoff):
    """Read the independent endpoint table only after a period is complete.

    The draw cache may contain quotes from, for instance, 09:31:47. They
    remain intact for live replay. At 09:31 the provider's labelled closing
    bar belongs to an earlier instant and must not lose a timestamp tie.
    """
    if cutoff[:16]<day+"T11:30" or not code.endswith((".SH",".SZ",".BJ")):
        return {}
    try:
        receipt=db.execute("SELECT coverage FROM stock_history_jobs WHERE day=? AND code=?",(day,code)).fetchone()
        if not receipt or receipt[0] not in (120,240):
            return {}
        n=receipt[0]
        if cutoff[:16]<day+"T"+SESSION_MINUTES[n-1]:
            return {}
        bars={m:v for m,v in db.execute("SELECT minute,close FROM stock_history_minutes WHERE day=? AND code=?",
                                        (day,code)) if finite(v) and 0<v<1e12}
        if any(m not in bars for m in SESSION_MINUTES[:n]):
            return {}
        if n==240:
            quote=db.execute("SELECT close FROM bars WHERE kind='stock' AND code=? AND day=?",(code,day)).fetchone()
            if quote and (not finite(quote[0]) or abs(quote[0]-bars["15:00"])>=.0001):
                return {}
    except sqlite3.OperationalError:
        # Fresh deployments have no recovery tables until the first sweep.
        return {}
    wanted=(("09:30",) if "09:30" in bars else ())+SESSION_MINUTES[:n]
    return {day+"T"+m:(day+"T"+m+":00+08:00",bars[m]) for m in wanted}


def same_day_stock_minutes(db, code, day, cutoff, quote):
    """A complete, separately dated rt_min_daily curve before bulk publication."""
    if cutoff[:16]<day+"T15:02" or not code.endswith((".SH",".SZ",".BJ")):
        return {}
    try:
        row=db.execute("SELECT body FROM stock_day_curves WHERE day=? AND code=?",(day,code)).fetchone()
        if not row:
            return {}
        values=json.loads(row[0])
        if not isinstance(values,list) or len(values)!=241:
            return {}
        if not all(finite(v) and 0<v<1e12 for v in values[1:]):
            return {}
        closed=db.execute("SELECT close FROM bars WHERE kind='stock' AND code=? AND day=?",(code,day)).fetchone()
        end=closed[0] if closed else None
        if not closed and quote.get("quote_date")==day:
            tick=observation(quote.get("quote_timestamp"),quote.get("price"),day)
            if tick and tick[0]<=cutoff and tick[0][11:16]=="15:00":
                end=tick[1]
        if not finite(end) or abs(end-values[-1])>=.0001:
            return {}
    except (sqlite3.OperationalError,ValueError,TypeError):
        return {}
    moments=("09:30",*SESSION_MINUTES)
    return {day+"T"+m:(day+"T"+m+":00+08:00",v) for m,v in zip(moments,values)
            if finite(v) and 0<v<1e12}


def session_samples(store, days, *, indices=True):
    """Read each feed once. Break ties in favour of observed ticks, then the later display feed."""
    packets = []
    for name in ("today-intraday", "minute-recovery", "overview-index-intraday"):
        display = name == "overview-index-intraday"
        if display and not indices:
            continue
        feed = store.feed(name)
        if display and feed.get("source") != "sxdata_relay":
            continue
        for session in (feed.get("previous_session"), feed):
            if isinstance(session, dict) and session.get("trade_date") in days:
                packets.append(session)
    for field in ("recovered", "series"):
        for session in packets:
            series = session.get(field)
            if isinstance(series, dict):
                yield session["trade_date"], series


class IntradayCharts:
    def __init__(self, store):
        self.store = store
        self.seen = {}
        self.last_day = None
        self.cleanup_date = self.cleanup_after = None
        with closing(store.db()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS chart_points(kind TEXT,code TEXT,day TEXT,minute TEXT,
                    stamp TEXT,price REAL,PRIMARY KEY(kind,code,day,minute)) WITHOUT ROWID""")

    def expire(self, now, batch=24):
        """Keep ten days without scanning all stock minutes under the writer lock.

        chart_points is ordered by (kind, code, day, minute), not by day.
        Seek one series at a time and delete only that series' expired prefix.
        """
        day = now.date()
        if self.cleanup_date != day:
            self.cleanup_date, self.cleanup_after = day, ("", "")
        if self.cleanup_after is None:
            return
        cutoff = (day - timedelta(days=10)).isoformat()
        cursor = self.cleanup_after
        with closing(self.store.db()) as db:
            for _ in range(batch):
                row = db.execute("""SELECT kind,code,day FROM chart_points WHERE (kind,code)>(?,?)
                                  ORDER BY kind,code,day,minute LIMIT 1""", cursor).fetchone()
                if row is None:
                    cursor = None
                    break
                cursor = (row[0], row[1])
                if row[2] < cutoff:
                    with db:
                        db.execute("DELETE FROM chart_points WHERE kind=? AND code=? AND day<?", (*cursor, cutoff))
        self.cleanup_after = cursor

    def capture(self, now):
        day = now.date().isoformat()
        path = self.store.out / "stock-quotes.json"
        try:
            version = reusable_version(file_version(path))
        except OSError:
            return
        if version is not None and self.seen.get(path) == version and day == self.last_day:
            return
        data = self.store.feed("stock-quotes")
        rows = []
        for kind, group in (("stock","stocks"),("sector","board_estimates")):
            for r in data.get(group, []):
                source_day = r.get("quote_date")
                if source_day != day or not isinstance(r.get("id"), str):
                    continue
                series = [(kind, r.get("price"), False)]
                if kind == "sector" and r.get("basis") == "constituent_estimate":
                    series.append(("sector_change", r.get("change_pct"), True))
                for key, value, percent in series:
                    point = observation(r.get("quote_timestamp"), value, source_day, percentage=percent)
                    if point and point[0] <= now.isoformat(timespec='seconds'):
                        rows.append((key,r["id"],day,point[0][:16],*point))
        with closing(self.store.db()) as db, db:
            db.executemany(WRITE_CHART_POINT,rows)
        self.last_day = day
        self.seen[path] = version

    def render(self, db, kind, code, quote, now):
        today = now.date().isoformat()
        quote_day = quote.get("quote_date")
        days = [today]
        if isinstance(quote_day, str) and quote_day < today:
            days.append(quote_day)
        estimate = kind == "sector" and code.endswith(".SI")
        heat = kind == "sector" and code.endswith(".TI")
        if (kind in ("stock", "index") or kind == "sector") and (previous := previous_trading_day(today)):
            prior = previous.isoformat()
            if prior not in days:
                days.insert(1, prior)
        prices = {day: [] for day in days}
        changes = {day: [] for day in days}
        index_samples = None
        if kind == "stock" or estimate:
            for stored_kind, target in [(kind,prices)] + ([("sector_change",changes)] if estimate else []):
                for day in days:
                    target[day].extend(db.execute("""SELECT stamp,price FROM chart_points
                                   WHERE kind=? AND code=? AND day=? ORDER BY minute""",(stored_kind,code,day)))
        elif heat:
            packet = self.store.feed("sector-heat-samples")
            if packet.get("day") in days:
                changes[packet["day"]].extend(packet.get("series",{}).get(code,{}).items())
        else:
            ident = code[-2:].lower()+code[:6] if kind=="index" else code
            samples = list(session_samples(self.store, days, indices=kind=="index"))
            if kind == "index":
                index_samples = samples
            for session_day, series in samples:
                prices[session_day].extend(series.get(ident, []))
            if kind == "sector":
                path = self.store.out / "sector-intraday" / (code+".json")
                try:
                    packet=json.loads(path.read_bytes())
                    for part in (packet,packet.get("previous_session")):
                        if (isinstance(part,dict) and part.get("id")==code and part.get("trade_date") in days
                                and isinstance(part.get("points"),list)):
                            prices[part["trade_date"]].extend(part["points"])
                except (OSError,ValueError,AttributeError):
                    pass
        if quote_day in days:
            if not heat:
                prices[quote_day].append((quote.get("quote_timestamp"),quote.get("price")))
            if heat or estimate:
                changes[quote_day].append((quote.get("quote_timestamp"),quote.get("change_pct")))

        # Prefer any verified current-session series over the prior day's last displayed quote.
        # Percent-only estimates and genuine point levels keep separate units throughout.
        latest = {}
        cutoff = now.astimezone(SHANGHAI).isoformat(timespec="seconds")
        for day in days:
            for percentage, points in ((False,prices[day]),(True,changes[day])):
                for row in points:
                    if not hasattr(row,"__len__") or len(row)<2:
                        continue
                    point = observation(row[0],row[1],day,percentage=percentage)
                    if point and point[0]<=cutoff and (point[0][:16] not in latest or point[0] >= latest[point[0][:16]][0]):
                        latest[point[0][:16]] = point
                if latest:
                    break
            if latest:
                break
        if not latest:
            percentage = heat
        # Select one coherent source for a completed period. Opening auction
        # is separate and the 13:00 boundary is never an invented 241st bar.
        confirmed=confirmed_stock_minutes(db,code,day,cutoff) if kind=="stock" and latest else {}
        secondary=False
        if kind=="stock" and latest and len(confirmed)<240:
            if daily:=same_day_stock_minutes(db,code,day,cutoff,quote):
                confirmed=daily
                secondary=True
        if confirmed:
            end=max(confirmed)
            latest={**confirmed,**{k:r for k,r in latest.items() if k>end and k<=day+"T15:00"}}
        weighted_change = estimate and percentage
        out=dict(day=day, points=[list(latest[k]) for k in sorted(latest)],
                 measure="change_pct" if heat else "weighted_change_pct" if weighted_change else "price",
                 basis="概念热榜涨跌幅快照" if heat else "权重股估算涨跌幅" if weighted_change else
                       "权重股估算点位" if estimate else "中转站实际行情", max_gap_minutes=35 if heat else 3)
        if kind=="stock" and latest and code.endswith((".SH",".SZ",".BJ")):
            slots={k[11:16] for k in latest}
            hm=cutoff[11:16] if day==cutoff[:10] else "15:00"
            expected=[m for m in SESSION_MINUTES if m<=hm]
            known=sum(m in slots for m in expected)
            n=len(confirmed)-int(day+"T09:30" in confirmed)
            out["minute_coverage"]=dict(observed=known,expected=len(expected),confirmed=n)
            if n==240:
                out["basis"]=("当日分钟收盘价" if secondary else "正式分钟收盘价")+" 240/240"
                out["minute_source"]="rt_min_daily" if secondary else "stk_mins"
            elif expected:
                label="上午正式分钟，午后实采" if n and hm>="13:00" else "上午正式分钟" if n else "实时采样与补采"
                out["basis"]=f"{label} {known}/{len(expected)}"
        for field in ("previous_close","open","high","low"):
            out[field] = quote[field] if not percentage and quote_day == day and finite(quote.get(field)) and quote[field]>0 else None
        if kind == "index" and code == "000300.SH":
            # The two legs must share the very same observation and previous close.
            benchmark = quote
            bench_points = out["points"]
        else:
            benchmark = self.store.live("index","000300.SH")
            bench_points = []
            if out["points"] and benchmark.get("quote_date") == day:
                # Keep earlier observations in each minute for stocks sampled before
                # the final display tick. relative_changes never looks ahead.
                if index_samples is None:
                    index_samples = session_samples(self.store, (day,))
                for session_day, series in index_samples:
                    if session_day == day:
                        bench_points.extend(series.get("sh000300", []))
                bench_points.append((benchmark.get("quote_timestamp"), benchmark.get("price")))
        out["relative"] = relative_changes(out["points"],out["previous_close"],percentage,benchmark,bench_points,day)
        return out
