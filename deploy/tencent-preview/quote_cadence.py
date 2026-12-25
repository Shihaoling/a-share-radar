"""Measure distinct quote updates in the files served to the browser.

No upstream requests. Only aggregate per-session histograms survive a restart.
Instrument IDs live in memory, with no intervals across a blind spot.
"""
from collections import Counter
from datetime import date, datetime
import json
import math

from pipeline.calendar import SHANGHAI, is_trading_day
from public_snapshot_db import file_version

FILES = ("live-quotes", "sector-quotes", "stock-quotes", "board-stock-quotes", "board-live-summary", "etf-liquidity")
GROUPS = ("indices", "industry", "sector", "core", "universe", "estimated", "ths", "etf", "etf_active")
ETF_EXTRA = ("etf_other", "etf_zero", "etf_unknown")
WINDOWS = ("opening", "late_morning", "early_afternoon", "closing")
SKIPS = ("repeated", "regressed", "carried")
SOURCE = {"etf-liquidity":"rt_etf_k","board-live-summary":"sxdata_board_summary"}
MAX_SIZE = 12_000_000


def day_part(local, *, closing=False):
    """Allow a short delay to write the last stamped observations."""
    minute = local.hour*60+local.minute
    extra = int(closing)
    if 570 <= minute <= 690+extra:
        return 1
    if 780 <= minute <= 900+extra:
        return 2
    return None


def window_key(local):
    """Non-overlapping windows. A gap belongs to the later file's ready time."""
    part = day_part(local, closing=True)
    if part == 1:
        return "opening" if local.hour == 9 else "late_morning"
    if part == 2:
        return "closing" if (local.hour, local.minute) >= (14, 30) else "early_afternoon"
    return None


def etf_cohort(item):
    """Use the cumulative volume and cash disclosed at this tick, never end-of-day values."""
    volume, amount = item["volume"], item.get("amount")
    if volume["value"] == 0:
        return "etf_zero"
    if (not isinstance(amount, dict) or type(amount.get("value")) not in (float, int)
            or not math.isfinite(amount["value"]) or amount["value"] <= 0
            or amount.get("unit") != "元" or amount.get("as_of") != volume.get("as_of")):
        return "etf_unknown"
    return "etf_active" if amount["value"] >= 100_000_000 else "etf_other"


def rows(name, data, *, include_active=True):
    if name=="board-live-summary":
        for code,item in data.get("items",{}).items():
            if not isinstance(item,dict) or not isinstance(code,str) or not code.endswith(".TI"):
                continue
            total,count=item.get("total_count"),item.get("quoted_count")
            change=item.get("change_pct")
            if (type(total) is int and type(count) is int and total>0 and count<=total and count*5>=total*4
                    and type(change) in (int,float) and math.isfinite(change)):
                yield "ths",code,item.get("quote_at")
        return
    if name == "etf-liquidity":
        for code, item in data.get("items",{}).items():
            volume = item.get("volume") if isinstance(item, dict) else None
            if (isinstance(volume, dict) and type(volume.get("value")) in (int, float)
                    and math.isfinite(volume["value"]) and volume["value"] >= 0):
                yield "etf", code, volume.get("as_of")
                # Also track a transparent liquidity cohort. No filter by
                # publication delay or last-trade age, and no change to all-ETF.
                if include_active and etf_cohort(item) == "etf_active":
                    yield "etf_active", code, volume.get("as_of")
        return
    for key, group in (("market","indices"), ("sectors","industry" if name=="live-quotes" else "sector"),
                       ("stocks","core" if name=="stock-quotes" else "universe"), ("board_estimates","estimated")):
        core = set(data.get("core_stock_ids",[])) if group=="core" else None
        for item in data.get(key,[]):
            if not isinstance(item,dict) or item.get("stale"):
                continue
            code = item.get("id")
            if core is not None and code not in core:
                continue
            if group=="estimated":
                if (item.get("basis")!="constituent_estimate" or type(item.get("change_pct")) not in (int,float)
                        or not math.isfinite(item["change_pct"])):
                    continue
            elif (item.get("timestamp_quality") not in ("source_reported","exchange_timestamp")
                  or type(item.get("price")) not in (int,float) or not item["price"]>0
                  or not math.isfinite(item["price"])):
                continue
            yield group, code, item.get("quote_timestamp")


def quantile(counts, fraction):
    need = math.ceil(sum(counts.values())*fraction)
    for value in sorted(counts):
        need -= counts[value]
        if need<=0:
            return value
    return None


def period_keys(local):
    """Opening is a subset of the morning. Do not add the three views together."""
    part=day_part(local,closing=True)
    if part==1:
        return ("morning","opening") if local.hour==9 else ("morning",)
    return ("afternoon",) if part==2 else ()


def restore_counts(values):
    counts = Counter()
    for k, n in values.items():
        if not k.isascii() or not k.isdecimal() or int(k) > 86400 or type(n) != int or not 0 < n <= 10**8:
            raise ValueError
        counts[int(k)] = n
    return counts


def restore_counters(records,day,period=None):
    groups={}
    for group,item in records.items():
        if group not in GROUPS:
            raise ValueError
        first,latest=item["first"],item["latest"]
        for at in (first,latest):
            if type(at) not in (int,float):
                raise ValueError
            local=datetime.fromtimestamp(at,SHANGHAI)
            if local.date().isoformat()!=day or period and period not in period_keys(local):
                raise ValueError
        if first>latest:
            raise ValueError
        entry=groups[group]=dict(first=first,latest=latest)
        for name in ("gaps","lags"):
            entry[name] = restore_counts(item[name])
        if sum(entry["lags"].values())<=sum(entry["gaps"].values()):
            raise ValueError
    return groups


def add_observation(groups,group,written_at,lag,gap):
    if group not in groups:
        groups[group]=dict(gaps=Counter(),lags=Counter(),first=written_at,latest=written_at)
    item=groups[group]
    if gap is not None:
        item["gaps"][gap]+=1
    item["lags"][lag]+=1
    item["latest"]=max(item["latest"],written_at)


def summarize_groups(groups, order=GROUPS):
    for group in order:
        if group not in groups:
            continue
        item=groups[group]
        counts=item["gaps"]
        n=sum(counts.values())
        timely=sum(count for delta,count in counts.items() if delta<=60)
        row = dict(group=group,from_at=item["first"],last_at=item["latest"],
                   updates=sum(item["lags"].values()),pairs=n,
                   median=quantile(counts,.5),p95=quantile(counts,.95),
                   within60=round(100*timely/n,2) if n else None,
                   lag90=quantile(item["lags"],.90))
        if "repeated" in item:
            row.update({name: item[name] for name in SKIPS}, over60=n-timely)
        yield row


def needs_bins(key, group):
    # Reuse the existing opening and half-day bins. The high-cardinality
    # sub-threshold ETF distribution is the remainder of the all-ETF sample.
    return group != "etf_other" and (key == "closing" or group in ETF_EXTRA)


def count_window(view, key, group, written_at, lag, gap, skipped):
    if group not in view:
        item = view[group] = dict(first=None, latest=None, **dict.fromkeys(SKIPS, 0))
        if needs_bins(key, group):
            item.update(gaps=Counter(), lags=Counter())
    item = view[group]
    if skipped:
        item[skipped] += 1
        return
    if item["first"] is None:
        item["first"] = written_at
    item["latest"] = written_at
    if "lags" in item:
        item["lags"][lag] += 1
        if gap is not None:
            item["gaps"][gap] += 1


def restore_windows(records, day):
    if set(records) != set(WINDOWS):
        raise ValueError
    result = {key: {} for key in WINDOWS}
    for key, view in records.items():
        for group, item in view.items():
            if group not in GROUPS + ETF_EXTRA:
                raise ValueError
            first, latest = item["first"], item["latest"]
            if first is not None or latest is not None:
                for at in (first, latest):
                    if type(at) not in (int, float):
                        raise ValueError
                    local = datetime.fromtimestamp(at, SHANGHAI)
                    if local.date().isoformat() != day or window_key(local) != key:
                        raise ValueError
                if first > latest:
                    raise ValueError
            entry = result[key][group] = dict(first=first, latest=latest)
            for field in SKIPS:
                value = item[field]
                if type(value) is not int or not 0 <= value <= 10**8:
                    raise ValueError
                entry[field] = value
            if needs_bins(key, group):
                for field in ("gaps", "lags"):
                    entry[field] = restore_counts(item[field])
            if group == "etf" and "switches" in item:
                entry["switches"] = restore_counts(item["switches"])
    return result


def window_groups(key, windows, periods, validate):
    parent = {"late_morning":"morning", "early_afternoon":"afternoon"}.get(key, key)
    whole = periods.get(parent, {})
    remove = periods.get("opening", {}) if key == "late_morning" else windows["closing"]
    split = {group:dict(row) for group, row in windows[key].items()}
    for group, item in split.items():
        if "gaps" in item or group == "etf_other":
            continue
        for field in ("gaps", "lags"):
            counts = whole.get(group, {}).get(field, Counter())
            if key != "opening":
                counts = counts - remove.get(group, {}).get(field, Counter())
            item[field] = counts

    # All ETF observations belong to one cohort. A transition between
    # cohorts is a pair for the market, but not for either individual cohort.
    if "etf_other" in split or validate:
        etf = split.get("etf", {})
        others = [split[name] for name in ("etf_active", "etf_zero", "etf_unknown") if name in split]
        for field in ("lags", "gaps"):
            all_counts = etf.get(field, Counter())
            taken = Counter()
            for row in others:
                taken.update(row[field])
            if field == "gaps":
                taken.update(etf.get("switches", {}))
            if "etf_other" in split:
                split["etf_other"][field] = all_counts - taken
            if validate and (taken - all_counts or ("etf_other" not in split and all_counts != taken)):
                raise ValueError
        if validate:
            for field in SKIPS:
                rest = split.get("etf_other", {}).get(field, 0)
                if sum(r[field] for r in others) + rest != etf.get(field, 0):
                    raise ValueError
    return split


def window_summary(windows, periods, check=None):
    """Recover disjoint distributions from counters, never subtract percentages or percentiles."""
    result, totals = {}, {}
    for key in WINDOWS:
        split = window_groups(key, windows, periods, check is not None)
        for group, item in split.items():
            if check is not None:
                # The first tick of a sub-window can complete a preceding gap.
                if (bool(item["lags"]) != (item["first"] is not None)
                        or sum(item["lags"].values()) < sum(item["gaps"].values())):
                    raise ValueError
            if group not in totals:
                totals[group] = dict(first=None, latest=None, gaps=Counter(), lags=Counter(), **dict.fromkeys(SKIPS, 0))
            day = totals[group]
            if item["first"] is not None:
                day["first"] = day["first"] or item["first"]
                day["latest"] = item["latest"]
            for field in SKIPS:
                day[field] += item[field]
            for field in ("gaps", "lags"):
                day[field].update(item[field])
        result[key] = list(summarize_groups(split, GROUPS + ETF_EXTRA))
    if check is not None:
        for group in GROUPS:
            for field in ("first", "latest", "gaps", "lags"):
                empty = None if field in ("first", "latest") else Counter()
                if totals.get(group, {}).get(field, empty) != check.get(group, {}).get(field, empty):
                    raise ValueError
    return {"day":list(summarize_groups(totals, GROUPS + ETF_EXTRA)), **result}


class Cadence:
    def __init__(self, checkpoint=None):
        self.day = ""
        self.versions = {}
        self.last = {}
        self.groups = {}
        self.periods = {}
        self.windows = {key: {} for key in WINDOWS}
        self.window_report = None
        self.etf_classes = {}
        self.pending_archives = {}
        self.archived = ""
        self.checkpoint = checkpoint
        self.dirty = False
        self.restored = {}
        if checkpoint:
            self.restore()

    def restore(self):
        """Reject malformed counters. A missing snapshot just starts a new session."""
        try:
            if not 0<self.checkpoint.stat().st_size<=MAX_SIZE:
                return
            saved=json.loads(self.checkpoint.read_bytes())
            day=saved["day"]
            if saved["schema"]!=1 or not isinstance(day,str) or date.fromisoformat(day).isoformat() != day:
                return
            groups=restore_counters(saved["groups"],day)
            periods={}
            for key,sub in saved.get("periods",{}).items():
                if key not in ("opening","morning","afternoon") or not sub.keys()<=groups.keys():
                    return
                periods[key]=restore_counters(sub,day,key)
            self.groups,self.periods,self.day=groups,periods,day
            self.restored={key:item["latest"] for key,item in groups.items()}
            # A schema-1 reader ignores the optional counters. An earlier file
            # has no valid four-way split, but its original panels still work.
            self.windows = None
            if "window_counters" in saved:
                splits = restore_windows(saved["window_counters"], day)
                self.window_report = window_summary(splits, periods, check=groups)
                self.windows = splits
        except (OSError,TypeError,ValueError,KeyError,AttributeError,OverflowError,RecursionError):
            return

    def queue_archive(self):
        if not self.checkpoint or not self.day or self.day == self.archived:
            return
        summary = self.summary()
        if summary:
            self.pending_archives[self.day] = dict(schema=1, kind="quote-cadence-day", **summary)
        self.archived = self.day

    def save(self,write):
        ok = True
        for day, summary in list(self.pending_archives.items()):
            try:
                path = self.checkpoint.parent / "quote-cadence" / (day + ".json")
                # Reopening the service after the close must not replace a
                # complete archive with a legacy or earlier checkpoint.
                if not path.is_file():
                    write(path, summary)
            except OSError:
                ok = False
            else:
                del self.pending_archives[day]
        if self.dirty and self.checkpoint:
            try:
                data = dict(schema=1, day=self.day, groups=self.groups, periods=self.periods)
                if self.windows is not None:
                    data["window_counters"] = self.windows
                write(self.checkpoint, data)
            except OSError:
                return False
            self.dirty=False
        return ok

    def observe(self, name, data, written_at):
        stamp = datetime.fromtimestamp(written_at,SHANGHAI)
        day = stamp.date().isoformat()
        period = day_part(stamp, closing=True)
        if (not period or data.get("trade_date")!=day or is_trading_day(stamp.date()) is not True
                or day<self.day or data.get("source")!=SOURCE.get(name,"sxdata_relay")):
            return
        keys=period_keys(stamp)
        key = window_key(stamp)
        panels = None
        for group, code, source in rows(name, data, include_active=False):
            if not isinstance(code,str) or not code or not isinstance(source,str) or source[:10]!=day:
                continue
            try:
                quote = datetime.fromisoformat(source)
                if quote.tzinfo is None:
                    continue
                local = quote.astimezone(SHANGHAI)
                if local.date() != stamp.date():
                    continue
                source_period = day_part(local)
                carried = source_period != period
                if carried and not (name == "etf-liquidity" and (local.hour == 9 and 25 <= local.minute < 30
                                                                 or source_period == 1 and period == 2)):
                    continue
                tick = quote.timestamp()
            except (ValueError,OSError,OverflowError):
                continue
            if tick>written_at:
                continue
            if self.day!=day:
                self.queue_archive()
                self.groups.clear()
                self.periods.clear()
                self.windows = {window: {} for window in WINDOWS}
                self.window_report = None
                self.etf_classes.clear()
                self.last.clear()
                self.restored.clear()
                self.day = day
            if (written_at if carried else tick) <= self.restored.get(group,0):
                continue
            old = self.last.get((group,code))
            if old and written_at <= old[1]:
                continue
            skipped = "carried" if carried else None
            if not skipped and old and tick <= old[0]:
                skipped = "repeated" if tick == old[0] else "regressed"
            gap=math.ceil(written_at-old[1]) if old and old[2]==period else None
            lag=math.ceil(written_at-tick)
            if panels is None and not skipped:
                panels = [self.groups] + [self.periods.setdefault(part, {}) for part in keys]
            if self.windows is not None:
                view = self.windows[key]
                count_window(view, key, group, written_at, lag, gap, skipped)
                self.window_report = None
                self.dirty = True
            if group == "etf":
                # Classify an accepted tick only once. An amount correction on
                # the same trade time cannot turn a repeat into an active tick.
                cohort = etf_cohort(data["items"][code])
                pair = gap if self.etf_classes.get(code) == cohort else None
                if self.windows is not None:
                    count_window(view, key, cohort, written_at, lag, pair, skipped)
                    if not skipped and gap is not None and pair is None:
                        etf = view["etf"]
                        if "switches" not in etf:
                            etf["switches"] = Counter()
                        etf["switches"][gap] += 1
                if not skipped:
                    self.etf_classes[code] = cohort
                    if cohort == "etf_active":
                        for panel in panels:
                            add_observation(panel, cohort, written_at, lag, pair)
                        self.last[cohort,code] = (tick,written_at,period)
                    else:
                        self.last.pop(("etf_active",code), None)
            if skipped:
                continue
            for panel in panels:
                add_observation(panel, group, written_at, lag, gap)
            self.last[group,code] = (tick,written_at,period)
            self.dirty = True

    def scan(self, output, now):
        for name in FILES:
            path = output/(name+".json")
            try:
                version = file_version(path)
                if self.versions.get(name)==version or not 0<version[2]<=MAX_SIZE:
                    continue
                at = version[3]/1e9
                if at>now:
                    continue
                # Ignore archived snapshots on start. File mtimes are the
                # server-side ready times, independent of our 10-second poll.
                if now-at<=30:
                    obj = json.loads(path.read_bytes())
                    if file_version(path)!=version:
                        continue
                    self.observe(name,obj,at)
                self.versions[name] = version
            except (OSError,ValueError,TypeError,AttributeError,OverflowError,RecursionError):
                continue
        if self.day and self.archived != self.day:
            local = datetime.fromtimestamp(now, SHANGHAI)
            day = local.date().isoformat()
            # Leave the full thirty-second scan grace past the final accepted
            # 15:01:59 write. A day change also archives after a service outage.
            if day > self.day or (day == self.day and (local.hour, local.minute, local.second) >= (15, 2, 30)):
                self.queue_archive()
        return self.summary(now)

    def summary(self,now=None):
        values=[]
        monitored=Counter()
        fresh=Counter()
        if now is not None and self.last:
            local=datetime.fromtimestamp(now,SHANGHAI)
            period=day_part(local)
            if period and local.date().isoformat()==self.day:
                for (group,_),(tick,_,session) in self.last.items():
                    if session==period and tick<=now:
                        monitored[group]+=1
                        if now-tick<=60:
                            fresh[group]+=1
        for item in summarize_groups(self.groups):
            group=item["group"]
            if monitored[group]:
                item.update(monitored=monitored[group],fresh60=fresh[group])
            values.append(item)
        if values or (self.windows and any(self.windows.values())):
            if self.windows is not None and self.window_report is None:
                self.window_report = window_summary(self.windows, self.periods)
            return {"day":self.day,"groups":values,
                    "periods":{key:list(summarize_groups(view)) for key,view in self.periods.items()},
                    "windows":self.window_report, "window_partial":self.windows is None}
