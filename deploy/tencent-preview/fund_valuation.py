"""Publish same-date ETF premiums, dated NAV references and disclosed equity valuation."""
import argparse
import fcntl
import functools
import json
import math
import re
import statistics
from time import monotonic
from collections import defaultdict
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from datetime import date
from pathlib import Path

from fund_history import STATE, publish, read
from otc_funds import dated
import fund_nav_cache as nav_cache
from pipeline.calendar import shanghai_now
from pipeline.funds import FUND_BENCHMARKS, comparable_premiums, listed_nav_view

ROOT = STATE / "fund-valuations/cache"
OUTPUT = STATE / "quote-output/fund-valuations"
ASSETS = STATE / "quote-output/valuation-history"
EXCHANGE = STATE / "request-usage/public-funds.json"
OTC = STATE / "request-usage/public-otc-funds.json"
FUND = re.compile(r"[0-9]{6}\.(?:SH|SZ|OF)")
LABELS = {
    "premium_pct": ("场内收盘折溢价率", "%"), "unit_nav": ("单位净值（历史参考）", "元/份"),
    "holding_pe_ttm": ("披露股票持仓 PE TTM", "倍"), "holding_pb": ("披露股票持仓 PB", "倍"),
    "benchmark_pe_ttm": ("跟踪指数 PE TTM", "倍"), "benchmark_pb": ("跟踪指数 PB", "倍"),
    "holding_dv_ttm": ("披露股票持仓股息率 TTM", "%"), "benchmark_dv_ttm": ("跟踪指数成分样本股息率 TTM", "%"),
    "benchmark_pe": ("跟踪指数 PE（发布口径）", "倍"), "benchmark_sample_pe_ttm": ("跟踪指数盈利成分样本 PE TTM", "倍"),
    "benchmark_disclosed_yield": ("跟踪指数股息率（发布口径）", "%"),
}
MIN_WEIGHT = .70


def day(value):
    # The same report end and announcement dates recur across millions
    # of positions. Keep validation for malformed, unhashable input.
    return _text_day(value) if isinstance(value, str) else dated(value)


@functools.lru_cache(maxsize=2048)
def _text_day(value):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        value = value.replace("-", "")
    return dated(value)


# Instrument names can mention an investment in dollar-denominated bonds even
# when the fund share is denominated in RMB. Only an explicit share-class suffix counts.
CURRENCY_CLASS = re.compile(r"(人民币|美元|港币|港元|欧元|英镑|日元|澳元|加元|瑞郎)"
                            r"(?:现钞|现汇|份额|计价|对冲)?[）)]?(?:[-\s（(]*[A-EIY][类级]?[）)]?)?$", re.I)


def nav_unit(code, name):
    if not code.endswith(".OF"):
        return "元/份"
    match = CURRENCY_CLASS.search(name or "")
    return (match.group(1) if match else "披露币种") + "/份"


def number(value, *, allow_zero=False):
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and (v > 0 or v == 0 and allow_zero) else None


def metric(key, values, as_of, basis, reason=None):
    points = [{"date":d, "value":v} for d, v in sorted(values.items()) if d <= as_of]
    prior = [p["value"] for p in points if p["date"] < as_of]
    current = values.get(as_of)
    rank = None
    if current is not None and len(prior) >= 3:
        rank = round(100 * sum((v < current) + .5*(v == current) for v in prior) / len(prior), 2)
    label, unit = LABELS[key]
    return {"key":key, "label":label, "unit":unit, "value":current, "as_of":as_of,
            "percentile":rank, "count":len(points), "comparison_count":len(prior),
            "start_date":points[0]["date"] if points else None, "end_date":points[-1]["date"] if points else None,
            "minimum":min(prior, default=None), "maximum":max(prior, default=None),
            "median":statistics.median(prior) if prior else None, "points":points, "basis":basis,
            "missing_reason":reason if current is None else None}


def rows(path):
    if path.name.startswith("fund_nav-") and (path/nav_cache.PART).is_file():
        data = nav_cache.verified(path,path.name[len("fund_nav-"):],shanghai_now())
        if data:
            yield from data[1]
            return
    # Keep complete refreshed partitions bounded by the provider's terminal offset.
    manifest = path / "complete.json"
    receipt = read(manifest) if manifest.exists() else {}
    end = receipt.get("rows")
    # New listed-market receipts put the whole day and its length in one
    # atomic file. Never append pages left by a previous release.
    if "quotes" in receipt:
        values = receipt["quotes"]
        if (isinstance(values, list) and type(end) is int and end == len(values)
                and all(isinstance(r, dict) and r.get("trade_date")==receipt.get("trade_date") for r in values)):
            yield from values
        return
    for part in sorted(path.glob("[0-9]*.json")):
        offset = int(part.stem)
        if end is not None and offset >= end:
            break
        packet = read(part)["rows"]
        yield from packet if end is None else packet[:end-offset]


def recent(cache, prefix, today, *, daily=5):
    datasets = []
    for path in sorted(cache.glob(prefix+"-*")):
        date_ = day(path.name[len(prefix)+1:])
        if date_ and date_ <= today and (date.fromisoformat(today)-date.fromisoformat(date_)).days <= 125:
            datasets.append((date_,path))
    # Keep recent daily detail and the last receipt in each older ISO week.
    by_week = {date.fromisoformat(d).isocalendar()[:2]:(d,path) for d,path in datasets[:-daily]}
    return sorted([*by_week.values(), *datasets[-daily:]])


def collect_market(catalog, cache, today):
    navs, prices, shares, trading, net_assets = (defaultdict(dict) for _ in range(5))
    for code, fund in catalog.items():
        nd, pd, nav, close = day(fund.get("nav_date")), day(fund.get("price_date")), number(fund.get("nav")), number(fund.get("price"))
        listed = (fund.get("list_date") or "") if not code.endswith(".OF") else ""
        founded = (fund.get("found_date") or listed) if not code.endswith(".OF") else ""
        if nd and founded <= nd <= today and nav is not None:
            navs[code][nd] = nav
        if pd and listed <= pd <= today and close is not None and fund.get("price_kind") == "daily_close":
            prices[code][pd] = close
    for api in ("etf_share_size","fund_daily","fund_nav","quarter_nav","otc_share"):
        # A cross-border share's last disclosed NAV may be more than a week old.
        # Keep a trading month of listed points when a newer directory replaces it.
        # Only the listed shares need matching exchange prices. Preserve the OTC window.
        daily = 22 if api in ("etf_share_size","fund_daily","fund_nav") else 5
        ordinary = {d for d,_ in recent(cache,api,today)} if api=="fund_nav" else None
        for d, path in recent(cache,api,today,daily=daily):
            for row in rows(path):
                code = row.get("ts_code")
                if code not in catalog:
                    continue
                basic = catalog[code]
                listed = (basic.get("list_date") or "") if not code.endswith(".OF") else ""
                founded = (basic.get("found_date") or listed) if not code.endswith(".OF") else ""
                # A valid NAV may be disclosed between fund inception and the first trading session.
                if d < (founded if api in ("fund_nav","quarter_nav") else listed):
                    continue
                if (ordinary is not None and d not in ordinary and code.endswith(".OF")
                        and basic.get("category") not in {"FOF","QDII"}):
                    continue
                if api=="otc_share":
                    amount = number(row.get("fd_share"))
                    if code.endswith(".OF") and day(row.get("trade_date"))==d and amount is not None:
                        shares[code][d]=round(amount*10000,3)
                    continue
                if api in ("fund_nav","quarter_nav"):
                    announced = day(row.get("ann_date"))
                    if row.get("ann_date") and not announced and not code.endswith(".OF"):
                        continue
                    if day(row.get("nav_date")) != d or (announced or d) > today:
                        continue
                    aum = number(row.get("net_asset"))
                    if code.endswith(".OF") and aum is not None:
                        net_assets[code][d]=aum
                    nav = number(row.get("unit_nav"))
                    if nav is not None:
                        navs[code][d] = nav
                    continue
                if day(row.get("trade_date")) != d or code.endswith(".OF"):
                    continue
                close = number(row.get("close"))
                if close is not None:
                    prices[code][d] = close
                if api == "fund_daily":
                    trading[code][d] = (number(row.get("vol"),allow_zero=True),number(row.get("amount"),allow_zero=True))
                else:
                    nd = day(row.get("nav_trade_date") or row.get("trade_date"))
                    nav, size = number(row.get("nav")), number(row.get("total_share"))
                    if nd and founded <= nd <= d and nav is not None:
                        navs[code][nd] = nav
                    if size is not None:
                        shares[code][d] = round(size * 10000, 3)
    return navs, prices, shares, trading, net_assets


def apply_etf_receipt(receipt, published, today, catalog, navs, prices, shares):
    """Fill missing values from confirmed ETF balances, without changing the archive.

    The ETF collector can receive T-1 balances several hours after the morning
    valuation pass. A new receipt must match the public comparison. Keep
    exchange prices independent from fund flows and disclosed NAVs.
    """
    stamp = receipt.get("as_of")
    previous = receipt.get("previous_date")
    coverage = published.get("coverage")
    items = receipt.get("items")
    if (receipt.get("schema_version") != 1 or receipt.get("unit") != "份" or
            published.get("schema_version") != 1 or not isinstance(coverage, dict) or
            not isinstance(items, dict) or not items or
            not receipt.get("published_at") or receipt["published_at"] != published.get("updated_at") or
            not isinstance(stamp, str) or not stamp or stamp != day(stamp) or stamp > today or
            not isinstance(previous, str) or not previous or previous != day(previous) or previous >= stamp or
            (date.fromisoformat(today) - date.fromisoformat(stamp)).days > 125 or
            published.get("as_of") != stamp or published.get("previous_date") != previous):
        return 0
    eligible = coverage.get("eligible")
    if (type(eligible) is not int or type(coverage.get("compared")) is not int or
            not (0 < eligible and 4 * eligible <= 5 * len(items) and len(items) <= eligible) or
            coverage["compared"] != len(items)):
        return 0

    for code, pair in items.items():
        if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ)", code) or
                not isinstance(pair, list) or len(pair) != 2 or
                type(pair[0]) is not int or number(pair[0]) is None or
                (pair[1] is not None and (type(pair[1]) not in (float,int) or number(pair[1]) is None))):
            return 0
    added = 0
    for code, (total, nav) in items.items():
        if code not in catalog or (catalog[code].get("list_date") or "") > previous:
            continue
        if stamp not in shares.get(code, {}):
            shares.setdefault(code, {})[stamp] = total
            added += 1
        if nav is not None and stamp in prices.get(code, {}):
            navs.setdefault(code, {}).setdefault(stamp, nav)
    return added


def liquidity(trades, shares):
    out = {}
    def add(key,label,value,unit,d):
        out[key] = dict(label=label,value=round(value,6),unit=unit,as_of=d)
    for d in reversed(sorted(trades)):
        volume, amount = trades[d]
        if volume is not None and "volume" not in out:
            add("volume","成交份额",volume*100,"份",d)
        if amount is not None and "amount" not in out:
            add("amount","成交金额",amount*1000,"元",d)
        if volume is not None and shares.get(d) and "turnover_rate" not in out:
            add("turnover_rate","份额换手率",volume*100*100/shares[d],"%",d)
    if shares:
        d = max(shares)
        add("float_shares","基金总份额",shares[d],"份",d)
    return out


def portfolios(cache, catalog, today, *, only=None):
    result = defaultdict(lambda:defaultdict(dict))
    # One identifier per security in this run, not one per holding line.
    securities = {}
    def add(path, period, required=None, announced=None):
        if not (path/"complete.json").exists():
            return
        for row in rows(path):
            code, ann, stock, size = row.get("ts_code"),day(row.get("ann_date")),row.get("symbol"),number(row.get("mkv"))
            if code not in catalog or (required is not None and code not in required) or day(row.get("end_date")) != period:
                continue
            if not ann or (announced and announced!=ann) or not period <= ann <= today or not isinstance(stock,str) or size is None:
                continue
            # For a duplicated disclosure line, keep one observation of its same stock.
            result[code][(period,ann)][securities.setdefault(stock,stock)]=size
    periods = [only] if only is not None else sorted({p.name.split("-")[1] for pattern in ("portfolio-*","seed-*","disclosures-*","batches-*") for p in cache.glob(pattern)
                      if day(p.name.split("-")[1]) and day(p.name.split("-")[1]) <= today})[-3:]
    for q in periods:
        bulk = cache/("portfolio-"+q)
        if (bulk/"complete.json").exists():
            add(bulk,day(q))
        else:
            batches=cache/("batches-"+q)
            for i, group in enumerate(read(batches/"groups.json").get("groups",[])):
                add(batches/f"{i:05d}",day(q),required=set(group))
            for path in (cache/("disclosures-"+q)).glob("*"):
                if day(path.name):
                    add(path,day(q),announced=day(path.name))
            for path in (cache/("seed-"+q)).glob("*"):
                add(path,day(q),required={path.name})
    return result


def profile_reader(assets):
    dates = {}
    @functools.lru_cache(maxsize=8192)
    def profile(kind, code):
        if not re.fullmatch(r"[A-Z0-9.]{2,16}",str(code or "")):
            return None
        p = read(assets/kind/(code+".json"))
        if not p or p.get("code") != code:
            return None
        data = {}
        for m in p.get("metrics",[]):
            if m["key"] in ("pe","pe_ttm","pb","dv_ttm","sample_pe_ttm","sample_dv_ttm","weighted_dv_ttm","disclosed_yield"):
                is_yield = m["key"].endswith("dv_ttm") or m["key"] == "disclosed_yield"
                values = {dates.setdefault(v["date"],v["date"]):v["value"] for v in m["points"] if number(v.get("value"),allow_zero=is_yield) is not None}
                data[m["key"]] = (day(m["as_of"]),values)
        return data
    return profile


def holding_metrics(disclosures, profile, *, contributions=None, multiples=None):
    if not disclosures:
        return []
    # Resolve each stock once for this portfolio. Multiple disclosures and
    # indicator dates reuse the same validated, immutable price histories.
    profiles = {}
    dates, available = set(),set()
    for basket in disclosures.values():
        for stock in basket:
            if stock in profiles:
                continue
            snapshot = profiles[stock] = profile("stock",stock) or {}
            available.update(snapshot)
            for last, vals in snapshot.values():
                dates.update(vals)
                if last:
                    dates.add(last)
    if not dates:
        return []
    # A manager may report the largest holdings before a complete filing.
    # Accumulate additions to the same period only, and keep the latest
    # reporting period known at each observation, even if filings cross.
    as_disclosed, running, last_period = {},{},None
    for period,ann in sorted(disclosures):
        if period != last_period:
            running = {}
        running.update(disclosures[period,ann])
        as_disclosed[period,ann] = running.copy()
        last_period = period
    spans = defaultdict(list)
    for d in sorted(dates):
        active = max(((period,ann) for period,ann in disclosures if ann <= d), default=None)
        if active:
            spans[active].append(d)
    if not spans:
        return []
    out = []
    for key in ("pe_ttm","pb","dv_ttm"):
        if key not in available:
            continue
        values = {}
        is_yield = key == "dv_ttm"
        for (period,ann),observations in spans.items():
            basket = as_disclosed[period,ann]
            total = sum(basket.values())
            series = [(weight,profiles[stock][key][1]) for stock,weight in basket.items()
                      if key in profiles[stock]]
            for d in observations:
                market = aggregate = 0.
                n = 0
                for weight,history in series:
                    v = history.get(d)
                    if v is not None:
                        market += weight
                        aggregate += weight*v if is_yield else weight/v
                        n += 1
                fraction = market/total
                if fraction >= MIN_WEIGHT and (is_yield or aggregate > 0):
                    values[d] = round(aggregate/market if is_yield else market/aggregate,4)
        # The final available date may lack coverage. Report that shortfall
        # instead of moving the as-of date back to the last valid reading.
        as_of = observations[-1]
        total_names,coverage = len(basket),round(fraction*100,1)
        method = ("按期末披露股票市值加权平均近12个月个股股息率，明确零值计入。这是股票组合的股息率，与基金份额分红分别统计"
                  if key == "dv_ttm" else "按期末股票市值加权调和平均，仅纳入指标为正的持仓")
        basis = f"{period} 持仓，同报告期披露截至 {ann}。{method}。覆盖披露股票市值 {coverage:g}%（{n}/{total_names} 只）。"
        entry = metric("holding_"+key,values,as_of,basis,"估值有效的披露股票市值覆盖不足 70%")
        entry.update(report_date=period,ann_date=ann,coverage_pct=coverage,stock_count=n,disclosed_stock_count=total_names)
        publish_parts = contributions is not None if key=="dv_ttm" else multiples is not None
        if publish_parts and entry["value"] is not None and n==total_names and n>0:
            # A normalized, latest-only decomposition for reproducible attribution.
            # Store no amounts. A missing constituent must never become a zero.
            basket=as_disclosed[period,ann]
            total=sum(basket.values())
            parts={stock:[weight/total,profiles[stock][key][1][as_of]]
                   for stock,weight in sorted(basket.items())}
            component=dict(as_of=as_of,report_date=period,ann_date=ann,parts=parts)
            if key=="dv_ttm":
                contributions.update(component)
            else:
                multiples["holding_"+key]=component
        out.append(entry)
    return out


# Keep the public detail card independently readable from a research citation.
# Explicitly select public display fields. Never mirror whole source records.
DIRECTORY_FIELDS = ("code", "name", "manager", "nav", "nav_date")
OTC_FIELDS = ("category", "fund_type", "found_date", "accum_nav", "ann_date", "nav_source")
ETF_FIELDS = ("nav_source", "price", "price_date", "price_kind", "pct_chg", "aum_cny", "aum_date", "total_share",
              "turnover_cny", "premium_pct", "index_name", "index_code", "broker_relation",
              "list_date", "stale", "match_basis", "source_url", "fund_type", "found_date")


def publish_fund_details(output, shard, bucket, catalog, generated, put=publish):
    cards = defaultdict(dict)
    for code, item in bucket.items():
        fund = catalog[code]
        otc = code.endswith(".OF")
        fields = DIRECTORY_FIELDS + (OTC_FIELDS if otc else ETF_FIELDS)
        row = {k: fund[k] for k in fields if k in fund}
        sources = fund.get("data_sources")
        if not otc and isinstance(sources, dict):
            row["data_sources"] = {k: sources[k] for k in ("price", "nav_and_aum") if k in sources}
        cards[code[3:6]][code] = {**item, "directory": row, "directory_at": generated.get(otc)}
    for digit in "0123456789":
        key = digit + shard
        path = output/(key+".json")
        if key in cards or path.is_file():
            put(path, {"schema_version": 1, "items": cards.get(key, {})})


@contextmanager
def publication(output):
    """Calculate against one snapshot, then publish just the changed files.

    The existing writer lock covers both phases. Failed input, computation
    or staging leaves the whole prior projection in place. Replacements use
    the same filesystem, with short-lived hard links for exception recovery.
    """
    with TemporaryDirectory(prefix=".fund-batch-", dir=output) as work:
        pending = []
        def put(path, data):
            raw = (json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n").encode()
            if path.is_file() and path.read_bytes()==raw:
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            target = Path(work)/str(len(pending))
            backup = None
            if path.is_file():
                backup = target.with_suffix(".old")
                backup.hardlink_to(path)
            with target.open("xb") as handle:
                target.chmod(0o600)
                handle.write(raw)
            pending.append((target,path,backup))
        yield put
        changed = []
        started = monotonic()
        try:
            for target,path,backup in pending:
                target.replace(path)
                changed.append((path,backup))
        except BaseException:
            for path,backup in reversed(changed):
                if backup:
                    backup.replace(path)
                else:
                    path.unlink(missing_ok=True)
            raise
        print("fund files published", len(changed), "swap_ms", round((monotonic()-started)*1000), flush=True)


def build(cache=ROOT, assets=ASSETS, output=OUTPUT, etfs=EXCHANGE, otc=OTC, today=None):
    output.mkdir(parents=True,exist_ok=True)
    # Lock before opening any input. An older publisher cannot finish after a newer one.
    with (output/".publish.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _build(cache,assets,output,etfs,otc,today or shanghai_now().date().isoformat())


def _build(cache,assets,output,etfs,otc,today):
    with publication(output) as put:
        return _project(cache,assets,output,etfs,otc,today,put)


def _project(cache,assets,output,etfs,otc,today,put):
    if not (assets/"catalog.json").is_file() or not (assets/"stock").is_dir():
        raise ValueError("股票估值历史尚未就绪，保留基金原投影")
    catalog, generated = {}, {}
    for path in (etfs,otc):
        packet = read(path)
        generated[path == otc] = packet.get('generated_at')
        if not packet.get("funds"):
            raise ValueError(f"基金目录未准备好：{path.name}")
        catalog.update({r["code"]:r for r in packet["funds"] if FUND.fullmatch(r.get("code",""))})
    del packet
    navs, prices, shares, trades, net_assets = collect_market(catalog,cache,today)
    added = apply_etf_receipt(read(cache.parent/"etf-moves/valuation-input.json"),
                              read(output.parent/"etf-share-moves.json"), today,
                              catalog, navs, prices, shares)
    if added:
        print("ETF morning balances applied", added, flush=True)
    from filing_nav import apply_listed
    filings = apply_listed(cache.parent.parent,catalog,navs,today) if cache.parent.name=="fund-valuations" else set()
    holdings, profile = portfolios(cache,catalog,today), profile_reader(assets)
    summary, liquid_catalog, totals = [], {}, defaultdict(int)
    listed_unit_nav = {}
    by_shard = defaultdict(list)
    for code in catalog:
        by_shard[code[4:6]].append(code)
    for path in output.glob('[0-9][0-9].json'):
        by_shard.setdefault(path.stem, [])
    for shard,codes in sorted(by_shard.items()):
        bucket, exposures, ratios = {}, {}, {}
        for code in sorted(codes):
            fund, nav, price = catalog[code], navs.pop(code,{}), prices.pop(code,{})
            etf = not code.endswith(".OF")
            metrics, liquid = [], {}
            if etf:
                if nav:
                    latest = max(nav)
                    listed_unit_nav[code] = [latest, nav[latest]]
                catalog[code] = listed_nav_view(fund, listed_unit_nav, today)
                if code in filings:
                    catalog[code]["nav_source"]="csrc_eid"
                liquid = liquidity(trades[code],shares[code])
                pvals, omitted = comparable_premiums(price,nav)
                if catalog[code].get("price_date") in omitted:
                    catalog[code]["premium_pct"] = None
                if pvals:
                    metrics.append(metric("premium_pct",pvals,max(pvals),"同日收盘价 ÷ 单位净值 − 1。正值为溢价，负值为折价。份额口径不一致时留空。"))
                else:
                    metrics.append(dict(key="premium_pct",label=LABELS["premium_pct"][0],unit="%",value=None,
                        as_of=None,count=0,percentile=None,start_date=None,end_date=None,points=[],basis="需要同日收盘价与单位净值。",
                        missing_reason="份额单位暂不可比" if omitted else "暂无同日收盘价与单位净值"))
            else:
                if shares[code]:
                    d=max(shares[code])
                    liquid["float_shares"]={"label":"披露基金份额","value":shares[code][d],"unit":"份","as_of":d}
                if net_assets[code]:
                    d=max(net_assets[code])
                    liquid["net_assets"]={"label":"基金份额类别净资产","value":net_assets[code][d],"unit":"披露币种","as_of":d}
            idx = fund.get("index_code")
            if idx:
                index_profile = profile("index",FUND_BENCHMARKS.get(idx,idx)) or {}
                sector_profile = profile("sector",idx) or {}
                benchmark = {**sector_profile, **{k:v for k,v in index_profile.items() if v[1]}}
                for key, candidates in (
                    ("pe_ttm", ("pe_ttm",)), ("pb", ("pb",)), ("pe", ("pe",)),
                    ("sample_pe_ttm", ("sample_pe_ttm",)),
                    ("dv_ttm", ("weighted_dv_ttm","sample_dv_ttm","dv_ttm")),
                    ("disclosed_yield", ("disclosed_yield",)),
                ):
                    source_key = next((k for k in candidates if k in benchmark and benchmark[k][1]), None)
                    if source_key:
                        latest, values = benchmark[source_key]
                        basis = f"当前跟踪基准 {fund.get('index_name') or idx}（{idx}）的历史估值，基金实际持仓可有差异。"
                        if key.endswith("yield") or key == "dv_ttm":
                            basis += "取指数披露或成分样本的股息率，基金自身派息另计。"
                        metrics.append(metric("benchmark_"+key,values,latest,basis))
            exposure, breakdown = {}, {}
            metrics.extend(holding_metrics(holdings.pop(code,None),profile,contributions=exposure,multiples=breakdown))
            if breakdown:
                ratios[code]=breakdown
            if exposure:
                exposures[code]=exposure
            if nav:
                nav_metric=metric("unit_nav",nav,max(nav),"基金披露的每份净资产。分红或份额折算会改变单位净值，仅作历史参考。")
                nav_metric.update(unit=nav_unit(code,fund.get("name","")),cross_section_comparable=False)
                if code in filings:
                    nav_metric["nav_source"]="csrc_eid"
                    nav_metric["basis"]+=" 最近一期取自证监会基金电子披露网站。"
                metrics.append(nav_metric)
            last = max([m["as_of"] for m in metrics if m.get("as_of")]+[r["as_of"] for r in liquid.values()],default=None)
            common = dict(kind="fund",code=code,name=fund.get("name") or code,as_of=last)
            bucket[code] = {**common,"metrics":metrics,"liquidity":liquid}
            lookup = {m["key"]:{k:m.get(k) for k in ("value","as_of","count","percentile")} for m in metrics if m.get("value") is not None}
            if "unit_nav" in lookup:
                lookup["unit_nav"]["cross_section_comparable"]=False
                lookup["unit_nav"]["unit"]=nav_unit(code,fund.get("name",""))
            summary.append({**common,"metrics":lookup})
            if liquid:
                liquid_catalog["fund:"+code]={k:{field:entry[field] for field in ("value","unit","as_of")} for k,entry in liquid.items()}
            for k in lookup:
                totals[k]+=1
        put(output/(shard+".json"),{"schema_version":1,"items":bucket})
        publish_fund_details(output, shard, bucket, catalog, generated, put)
        for code in codes:
            catalog.pop(code,None)
            shares.pop(code,None)
            trades.pop(code,None)
            net_assets.pop(code,None)
        # Separate from public quotation responses and the small detail cards.
        put(output/"contributions"/(shard+".json"),{"schema_version":1,"items":exposures})
        put(output/"multiples"/(shard+".json"),{"schema_version":1,"items":ratios})
    put(output/"liquidity.json",{"schema_version":1,"as_of":today,"items":liquid_catalog,
                                     "listed_unit_nav":listed_unit_nav,"listed_filing_codes":sorted(filings)})
    put(output/"catalog.json",{"schema_version":1,"as_of":today,"items":summary})
    print({"funds":len(summary),"metrics":dict(totals)},flush=True)
    return totals


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--cache",type=Path,default=ROOT)
    parser.add_argument("--assets",type=Path,default=ASSETS)
    parser.add_argument("--output",type=Path,default=OUTPUT)
    args=parser.parse_args()
    build(args.cache,args.assets,args.output)
