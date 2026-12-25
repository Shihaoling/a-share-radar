"""Publish dated, like-for-like financing, A-share market capitalisation and valuation series."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, time
import fcntl
import math
from pathlib import Path
import re

from pipeline.calendar import previous_trading_day, shanghai_now
from pipeline.stock_api import _Failure
from relay_common import STATE, relay_client
from relay_quotes import publish
from market_pulse import financing_parts
from research_valuation import normalized_rows, read_packet
from valuation_history import export_public, stock_class
from valuation_liquidity import normalize as normalize_liquidity

EXCHANGES = ("SSE", "SZSE", "BSE")
SECTIONS = {"daily_info": ("SH_A", "SH_STAR"), "sz_daily_info": ("主板A股", "创业板A股")}
COLUMNS = {"margin": "trade_date,exchange_id,rzye",
           "daily_info": "trade_date,ts_code,com_count,total_mv,vol,amount",
           "sz_daily_info": "trade_date,ts_code,count,total_mv,vol,amount",
           "daily": "ts_code,trade_date,vol,ah_vol,amount,ah_amount,pct_chg",
           "daily_basic": "trade_date,ts_code,total_mv,pe_ttm,dv_ttm,circ_mv,pb"}
DEFAULT_CACHE = STATE / "relay/market-fundamentals"
OUTPUT = STATE / "quote-output/market-fundamentals.json"
STOCK_SNAPSHOTS = STATE / "asset-research/valuation-history"
AFTER_HOURS_SINCE = "2026-07-06"
AMOUNT_SOURCE = "daily.amount+ah_amount.v1"
SZSE_OVERVIEW = "https://www.szse.cn/market/overview/index.html"
METHOD = {
    "trading_volume": "沪深A股同日成交股数，优先用两所的分板块汇总。交易所数据缺报时，两市统一按个股日线合计。2026-07-06以前取普通成交，此后加上单列的盘后固定价格成交。逐股汇总不含大宗交易，具体口径随每日读数显示。",
    "trading_amount": "沪深A股逐股成交金额合计，单位为元。2026-07-06 起加上单列的盘后固定价格成交，均不含大宗交易。两市与同日估值样本的股票数须分别一致。",
    "advancing_pct": "沪深A股日涨幅大于零的只数 ÷ 同日涨跌幅可核实的沪深A股样本数。平盘计入分母。两市须分别与当日估值样本数量一致。",
    "float_market_cap": "沪深北当日A股样本的无限售流通市值合计，单位为元。样本内逐股核对当日流通市值，不含缺报的停牌股票。",
    "financing_float_pct": "沪深北三所同日融资余额 ÷ A股样本流通市值 × 100%。余额含符合两融条件的基金，分母仅含当天有完整记录的A股，与按总市值计算的占比分开。",
    "pb": "正净资产样本总市值 ÷ Σ（同日个股总市值 ÷ 个股市净率）。只纳入市值与正市净率均可得的A股。",
    "below_book_pct": "市净率大于0且小于1的A股只数 ÷ 同日市净率为正的A股只数 × 100%。剔除净资产非正或数值缺失的样本。",
    "financing_balance": "沪、深、北三所的融资余额合计，单位为元。交易所汇总含符合两融条件的基金，余额对应交易日，通常在下一交易日上午披露。",
    "market_cap": "沪市主板A股和科创板分别计入，深市主板A股（含原中小板）和创业板分别计入，再加北交所同日可得A股市值，单位为元。深市回执缺失的日期采用深交所市场总貌公开值，按亿元保留两位小数。",
    "financing_pct": "同一交易日的三所融资余额 ÷ 沪深北A股总市值 × 100%。北交所市值按已取得的当日股票样本计算。",
    "pe_ttm": "盈利样本总市值 ÷ Σ（同日个股总市值 ÷ 个股滚动市盈率）。只纳入市值与正PE均可得的A股，按日取样。",
    "dividend_yield": "按同日个股总市值加权的近12个月股息率（%）。只纳入股息率有记录的A股，保留实际零值，未披露值不填零。",
}


def request(api, params):
    with relay_client("", timeout=30) as client:
        client.request_fields = COLUMNS
        return client.request_primary(api, params, bulk=True)


def number(value, *, positive=False):
    return type(value) in (int, float) and math.isfinite(value) and (value > 0 if positive else value >= 0)


def sessions(end, count):
    days = []
    while end and len(days) < count:
        days.append(end.isoformat())
        end = previous_trading_day(end)
    return days[::-1]


def history_sessions(end):
    try:
        start = end.replace(year=end.year - 3)
    except ValueError:  # Feb 29 in the end year.
        start = end.replace(year=end.year - 3, day=28)
    days = []
    day = end
    while day and day >= start:
        days.append(day.isoformat())
        day = previous_trading_day(day)
    return days[::-1]


def stock_totals(items, liquidity=None):
    by_exchange = defaultdict(int)
    cap_by_exchange = defaultdict(float)
    pe_cap = earnings = div_cap = dividends = 0.0
    pe_count = div_count = pb_count = below = 0
    pb_cap = net_assets = 0.0
    floats = []
    liquidity = liquidity or {}
    for code, fields in items.items():
        cap = fields.get("market_cap")  # Normalised stock snapshot is denominated in 亿元.
        if stock_class(code) != "A股" or not number(cap, positive=True):
            continue
        exchange = code.rsplit(".", 1)[1]
        by_exchange[exchange] += 1
        cap_by_exchange[exchange] += cap
        floating = liquidity.get(code, {}).get("float_mv")  # normalised to yuan
        if number(floating, positive=True) and floating <= cap * 1e8 + 1:
            floats.append(floating)
        pb = fields.get("pb")
        if number(pb, positive=True):
            pb_count += 1
            below += int(pb < 1)
            pb_cap += cap
            net_assets += cap / pb
        pe = fields.get("pe_ttm")
        if number(pe, positive=True):
            pe_count += 1
            pe_cap += cap
            earnings += cap / pe
        yld = fields.get("dv_ttm")
        if number(yld):
            div_count += 1
            div_cap += cap
            dividends += cap * yld
    total = sum(by_exchange.values())
    extra = {}
    if total and len(floats) == total:
        extra["float_market_cap"] = round(math.fsum(floats))
    # Exclude incomplete field deliveries. Negative equity is excluded from both PB denominators.
    if pb_count and pb_count >= total * .8:
        extra.update(pb=round(pb_cap / net_assets, 6), pb_count=pb_count,
                     below_book_count=below, below_book_pct=round(100 * below / pb_count, 6))
    return {"stock_count": total, "stock_counts": dict(by_exchange), **extra,
            "bj_market_cap": round(cap_by_exchange["BJ"] * 1e8),
            "pe_count": pe_count, "pe_ttm": round(pe_cap / earnings, 6) if earnings else None,
            "dividend_count": div_count, "dividend_yield": round(dividends / div_cap, 6) if div_cap else None}


def daily_totals(rows, day):
    return stock_totals(normalized_rows("stock", rows, day), normalize_liquidity("daily_basic", rows, day))


def snapshot_totals(snapshot, floats, day):
    return stock_totals(snapshot.get("items", {}), floats.get("items") if floats.get("date") == day else None)


def broad_snapshot(values):
    counts = values["stock_counts"]
    # Detect truncated feeds (and missing whole exchanges) before publishing a whole-market measure.
    return all(counts.get(ex, 0) >= minimum for ex, minimum in (("SH", 1800), ("SZ", 2300), ("BJ", 150)))


def exchange_values(api, rows, allowed_days, *, volume=False, amount=False):
    values = defaultdict(dict)
    for row in rows:
        raw_date = row.get("trade_date")
        try:
            day = datetime.strptime(raw_date, "%Y%m%d").date().isoformat() if isinstance(raw_date, str) else ""
        except ValueError:
            continue
        if day not in allowed_days:
            continue
        if api == "margin":
            key, value = row.get("exchange_id"), row.get("rzye")
            if key not in EXCHANGES or not number(value):
                continue
            value = round(value)
        else:
            key = (row.get("ts_code") or "").strip()
            value = row.get("amount" if amount else "vol" if volume else "total_mv")
            if key not in SECTIONS[api] or not number(value, positive=not volume):
                continue
            value = round(value * (1e8 if api == "daily_info" else 1))
        if key in values[day] and values[day][key] != value:
            raise _Failure("conflicting_market_rows")
        values[day][key] = value
    return values


def daily_cross_section(fetch, api, day):
    query = {"trade_date": day.replace("-", "")}
    rows = fetch(api, query)
    if len(rows) >= 6000:
        more = fetch(api, {**query, "offset": len(rows), "limit": 6000})
        if {r.get("ts_code") for r in rows} & {r.get("ts_code") for r in more} or len(more) >= 6000:
            raise _Failure("stock_result_truncated")
        rows += more
    return rows


def stock_volume(rows, day):
    result = {}
    has_after_hours = day >= AFTER_HOURS_SINCE
    for exchange, minimum in (("SH", 1800), ("SZ", 2300)):
        data = [r for r in rows if isinstance(r.get("ts_code"), str) and r["ts_code"].endswith("." + exchange)
                and stock_class(r["ts_code"]) == "A股"]
        if len(data) < minimum or len(data) != len({r["ts_code"] for r in data}):
            continue
        if not all(r.get("trade_date") == day.replace("-", "") and number(r.get("vol"))
                   and (not has_after_hours or number(r.get("ah_vol"))) for r in data):
            continue
        # Both upstream volume fields use lots of 100 shares. An actual zero is valid.
        result[exchange] = {"count": len(data),
                            "regular": round(math.fsum(r["vol"] for r in data) * 100),
                            "after": round(math.fsum(r["ah_vol"] for r in data) * 100) if has_after_hours else None}
        if all(number(r.get("amount")) and (not has_after_hours or number(r.get("ah_amount"))) for r in data):
            total = math.fsum(r["amount"] + (r["ah_amount"] if has_after_hours else 0) for r in data)
            result[exchange].update(amount=round(total * 1000), amount_source=AMOUNT_SOURCE)
        if all(type(r.get("pct_chg")) in (float, int) and math.isfinite(r["pct_chg"]) for r in data):
            result[exchange]["up"] = sum(r["pct_chg"] > 0 for r in data)
            result[exchange]["down"] = sum(r["pct_chg"] < 0 for r in data)
    return result


def matching_volume_coverage(daily, counts):
    return all(number(counts.get(ex), positive=True) and ex in daily and daily[ex].get("count") == counts[ex]
               for ex in ("SH", "SZ"))


EXTRA_GROUPS = {
    "float_market_cap": (),
    "pb": ("pb_count", "below_book_count", "below_book_pct"),
    "trading_amount": ("sh_amount", "sz_amount", "amount_basis", "amount_source"),
    "advancing_pct": ("up_count", "down_count", "flat_count"),
}


def merge_fields(target, source):
    # Keep the denominator, components and method with each observation during re-publication.
    for key, details in EXTRA_GROUPS.items():
        if number(source.get(key)) and all(source.get(field) is not None for field in details):
            target.update({field: source[field] for field in (key, *details)})


def derive_leverage(row):
    cap, balance = row.get("float_market_cap"), row.get("financing_balance")
    row["financing_float_pct"] = (round(100 * balance / cap, 8) if number(cap, positive=True)
                                  and number(balance) and set(row.get("exchanges") or ()) == set(EXCHANGES) else None)


def extra_fields(day, daily, sample, prior):
    result = dict.fromkeys(EXTRA_GROUPS)
    result["below_book_pct"] = None
    merge_fields(result, prior)
    merge_fields(result, sample)
    counts = sample.get("stock_counts", {})
    if matching_volume_coverage(daily, counts):
        sh, sz = daily["SH"], daily["SZ"]
        if all(number(part.get("amount")) and part.get("amount_source") == AMOUNT_SOURCE for part in (sh, sz)):
            result.update(sh_amount=sh["amount"], sz_amount=sz["amount"], amount_source=AMOUNT_SOURCE,
                          trading_amount=sh["amount"] + sz["amount"],
                          amount_basis="逐股汇总，含盘后固定成交，不含大宗" if day >= AFTER_HOURS_SINCE
                          else "逐股普通成交，盘后未单列，不含大宗")
        if all(number(r.get("up")) and number(r.get("down")) and r["up"] + r["down"] <= r["count"]
               for r in (sh, sz)):
            up, down, n = (sh[k] + sz[k] for k in ("up", "down", "count"))
            result.update(up_count=up, down_count=down, flat_count=n - up - down,
                          advancing_pct=round(100 * up / n, 6))
    return result


def daily_support(rows, day, counts):
    """Keep independent evidence when a volume or turnover component is incomplete.

    A missing post-close value is not zero. Breadth only needs dated, unique
    prices from the exact same population. Ordinary trades, if complete in
    both markets, can be shown separately without extending the total series.
    """
    if not counts:
        return {}
    parts = {}
    for exchange, minimum in (("SH", 1800), ("SZ", 2300)):
        part = [r for r in rows if isinstance(r.get("ts_code"), str) and r["ts_code"].endswith("." + exchange)
                and stock_class(r["ts_code"]) == "A股"]
        if (len(part) < minimum or len(part) != counts.get(exchange)
                or len(part) != len({r["ts_code"] for r in part})
                or any(r.get("trade_date") != day.replace("-", "") for r in part)):
            return {}
        parts[exchange] = part
    stocks = parts["SH"] + parts["SZ"]
    result = {"counts": {ex: len(part) for ex, part in parts.items()}}
    if all(type(r.get("pct_chg")) in (float, int) and math.isfinite(r["pct_chg"]) for r in stocks):
        up = sum(r["pct_chg"] > 0 for r in stocks)
        down = sum(r["pct_chg"] < 0 for r in stocks)
        result.update(up_count=up, down_count=down, flat_count=len(stocks)-up-down,
                      advancing_pct=round(100*up/len(stocks), 6))
    if day >= AFTER_HOURS_SINCE:
        for key, name, unit in (("vol", "volume", 100), ("amount", "amount", 1000)):
            missing = {ex: sum(not number(r.get("ah_" + key)) for r in part) for ex, part in parts.items()}
            if any(missing.values()) and all(number(r.get(key)) for r in stocks):
                result[name] = {"regular": sum(round(math.fsum(r[key] for r in part)*unit)
                                              for part in parts.values()), "missing": missing}
                if sum(missing.values()) < len(stocks):
                    # A partial disclosure is useful, but is not a total.
                    # Keep the same conversion and per-market rounding as stock_volume.
                    field = "ah_" + key
                    result[name]["reported_after"] = sum(
                        round(math.fsum(r[field] for r in part if number(r.get(field))) * unit)
                        for part in parts.values())
    return result


def add_support(row, support):
    """Do not let a partial receipt replace or outlive a verified total."""
    counts = row.get("stock_counts") or {}
    valid = (isinstance(support, dict) and all(counts.get(ex) and support.get("counts", {}).get(ex) == counts[ex]
                                               for ex in ("SH", "SZ")))
    if valid and row.get("advancing_pct") is None and number(support.get("advancing_pct")):
        merge_fields(row, {k: support.get(k) for k in ("advancing_pct", *EXTRA_GROUPS["advancing_pct"])})
    for name in ("amount", "volume"):
        if number(row.get("trading_" + name)):
            row.pop("incomplete_" + name, None)
            continue
        if valid and name in support:
            row["incomplete_" + name] = {**support[name], "counts": support["counts"]}


def amount_reference(row, source):
    """Keep exchange totals out of the constituent series and all moving averages.
    SH_A and SH_STAR use 100 million yuan, the two SZ A-share rows use yuan.
    SZ_MAIN is broader than 主板A股 and must never be substituted.
    """
    if number(row.get("trading_amount")) or not row.get("incomplete_amount"):
        row.pop("board_amounts",None)
        return
    parts = source.get("board_amounts")
    if not isinstance(parts,dict):
        return
    keys = [name for section in SECTIONS.values() for name in section]
    if all(number(parts.get(key),positive=True) for key in keys):
        row["board_amounts"] = {key:parts[key] for key in keys}


def retain_disclosures(row, source):
    if row.get("financing_balance") is None:
        known = set(source.get("exchanges") or ()) & set(EXCHANGES)
        # Never manufacture a complete aggregate from receipt labels alone.
        if len(row.get("exchanges") or ()) <= len(known) < len(EXCHANGES) and known:
            row["exchanges"] = [ex for ex in EXCHANGES if ex in known]
    if source.get("date") == row.get("date") and (parts := financing_parts(source)):
        if financing_parts({**row, "financing_by_exchange":parts}):
            row["financing_by_exchange"] = parts
    for name in ("amount", "volume"):
        key = "incomplete_" + name
        if number(row.get("trading_" + name)):
            row.pop(key, None)
        else:
            saved = row.get(key)
            value = source.get(key) or saved
            if (isinstance(value, dict) and number(value.get("regular"))
                    and all(value.get("counts", {}).get(ex) == (row.get("stock_counts") or {}).get(ex)
                            and number(value.get("missing", {}).get(ex)) for ex in ("SH", "SZ"))):
                # Older cache formats did not include the disclosed subtotal.
                # It is safe to retain only on exactly the same coverage.
                if (isinstance(saved, dict) and "reported_after" not in value
                        and number(saved.get("reported_after"))
                        and all(saved.get(k) == value.get(k) for k in ("counts", "missing", "regular"))):
                    value = {**value, "reported_after": saved["reported_after"]}
                row[key] = value
            else:
                row.pop(key, None)
    amount_reference(row,source)


def assemble(days, receipts, stocks, now, previous=()):
    # Accumulate the original seed and every new close. Retain previously verified observations
    # if a later run loses a receipt or has to recover from a partially restored cache.
    saved = {r["date"]: r for r in previous if isinstance(r, dict) and isinstance(r.get("date"), str)}
    all_dates = set(days) | saved.keys() | stocks.keys()
    for records in receipts.values():
        all_dates.update(records)
    history = []
    for day in sorted(d for d in all_dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d <= days[-1]):
        prior = saved.get(day, {})
        margins = {k:v for k,v in receipts["margin"].get(day, {}).items()
                   if k in EXCHANGES and number(v) and v < 2**53 and v == int(v)}
        parts = {k: receipts[k].get(day, {}) for k in SECTIONS}
        sample = stocks.get(day, {})
        balance = sum(margins[k] for k in EXCHANGES) if all(k in margins for k in EXCHANGES) else None
        cap = None
        cap_basis = None
        if not set(SECTIONS["sz_daily_info"]) <= parts["sz_daily_info"].keys():
            szse = receipts.get("szse-market-cap", {}).get(day, {})
            if all(number(szse.get(section), positive=True) for section in SECTIONS["sz_daily_info"]):
                parts["sz_daily_info"] = szse
                cap_basis = "深市市值取自深交所市场总貌"
        if sample.get("bj_market_cap") and all(set(SECTIONS[k]) <= parts[k].keys() for k in SECTIONS):
            cap = sample["bj_market_cap"] + sum(parts[k][s] for k in SECTIONS for s in SECTIONS[k])
        breakdown = {k:int(margins[k]) for k in EXCHANGES if k in margins}
        exchanges = list(breakdown)
        if balance is None and number(prior.get("financing_balance")):
            balance = prior["financing_balance"]
            exchanges = prior.get("exchanges", [])
            breakdown = financing_parts(prior)
        elif balance is None and (old := financing_parts(prior)) and len(old) > len(breakdown):
            # Prefer a more complete same-day record. Do not combine fragments.
            breakdown, exchanges = old, list(old)
        if cap is None and number(prior.get("market_cap"), positive=True):
            cap = prior["market_cap"]
            cap_basis = prior.get("market_cap_basis")
        volumes = {}
        for api, name in (("daily_info", "sh_volume"), ("sz_daily_info", "sz_volume")):
            segments = receipts.get(api + "-vol", {}).get(day, {})
            volumes[name] = sum(segments[k] for k in SECTIONS[api]) if all(k in segments for k in SECTIONS[api]) else None
        volume_basis = "交易所汇总"
        if not all(number(v) for v in volumes.values()):
            daily = receipts.get("daily-volume", {}).get(day, {})
            counts = sample.get("stock_counts", {})
            if matching_volume_coverage(daily, counts) and (day < AFTER_HOURS_SINCE
                    or all(number(daily[ex].get("after")) for ex in ("SH", "SZ"))):
                if day < AFTER_HOURS_SINCE:
                    volumes = {ex.lower() + "_volume": daily[ex]["regular"] for ex in ("SH", "SZ")}
                    volume_basis = "逐股普通成交，盘后未单列，不含大宗"
                else:
                    volumes = {ex.lower() + "_volume": daily[ex]["regular"] + daily[ex]["after"] for ex in ("SH", "SZ")}
                    volume_basis = "逐股汇总，含盘后固定成交，不含大宗"
            elif number(prior.get("trading_volume")):
                volumes = {k: prior.get(k) for k in volumes}
                volume_basis = prior.get("volume_basis", "交易所汇总")
        total_volume = sum(volumes.values()) if all(number(v) for v in volumes.values()) else None
        history.append({"date": day, "financing_balance": balance, "market_cap": cap,
                        **({"market_cap_basis": cap_basis} if cap is not None and cap_basis else {}),
                        **volumes, "trading_volume": total_volume, "volume_basis": volume_basis if total_volume is not None else None,
                        "financing_pct": round(100 * balance / cap, 8) if cap and balance is not None else None,
                        "exchanges": exchanges,
                        **({"financing_by_exchange": breakdown} if breakdown else {}),
                        **extra_fields(day, receipts.get("daily-volume", {}).get(day, {}), sample, prior),
                        **{k: sample.get(k, prior.get(k)) for k in ("stock_count", "stock_counts", "pe_count", "pe_ttm",
                                                       "dividend_count", "dividend_yield")}})
        retain_disclosures(history[-1], prior)
        add_support(history[-1], receipts.get("daily-support", {}).get(day))
        if history[-1].get("incomplete_amount"):
            amount_reference(history[-1],{"board_amounts":{
                label:value for api in SECTIONS
                for label,value in receipts.get(api+"-amount",{}).get(day,{}).items()}})
    return make_packet(history, now)


def make_packet(history, now):
    for row in history:
        if "financing_by_exchange" in row and not financing_parts(row):
            row.pop("financing_by_exchange")
        derive_leverage(row)
    latest = {key: next(({"date": r["date"], "value": r[key]} for r in reversed(history) if r.get(key) is not None), None)
              for key in METHOD}
    return {"schema_version": 1, "as_of": max((v["date"] for v in latest.values() if v), default=None),
            "generated_at": now.isoformat(timespec="seconds"), "methodology": METHOD,
            "history": history, "latest": latest,
            "sources": {**{api: f"https://tushare.pro/document/2?doc_id={doc}" for api, doc in
                           (("margin", 58), ("daily", 27), ("daily_basic", 32), ("daily_info", 215), ("sz_daily_info", 268))},
                        "szse_overview": SZSE_OVERVIEW}}


def receipt_time(packet):
    """Only compare offset-aware generation times on plausible dated receipts."""
    try:
        stamp = datetime.fromisoformat(packet["generated_at"])
        day = datetime.strptime(packet["as_of"], "%Y-%m-%d").date()
        if stamp.utcoffset() is not None and day <= shanghai_now(stamp).date():
            return stamp
    except (TypeError, ValueError, KeyError, OverflowError):
        pass
    return None


def publish_history(cache, output, now, *, recent=None):
    """Publish only local receipts. Live and archival writers share this short file lock."""
    last = previous_trading_day(now.date(), include_today=now.time() >= time(17, 10))
    if not last:
        raise RuntimeError("未取得最近交易日")
    days = history_sessions(last)
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / "publication.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = read_packet(output)
        # The publication lock does not serialize the preceding network work.
        # A worker started before the cut-over must not prune the newer day or
        # replace the newer worker's receipt in recent.json.
        published = old.get("as_of")
        if (isinstance(published, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", published)
                and days[-1] < published <= str(old.get("generated_at") or "")[:10]):
            return old
        recent_path = cache / "recent.json"
        saved = read_packet(recent_path)
        if recent is None:
            recent = saved
        elif (recent.get("as_of") == saved.get("as_of") and (saved_at := receipt_time(saved))
              and (incoming_at := receipt_time(recent)) and saved_at > incoming_at):
            # A slower collector finished last. Still merge any new archive rows below.
            recent = saved
        else:
            publish(recent_path, recent)
        archive = read_packet(cache / "history/rows.json")
        sources = [{r["date"]: r for r in packet.get("history", []) if isinstance(r, dict) and r.get("date")}
                   for packet in (old, archive, recent)]
        history = []
        for day in days:
            row = {"date": day, **dict.fromkeys(METHOD), "sh_volume": None, "sz_volume": None, "volume_basis": None}
            for source in sources:
                entry = source.get(day, {})
                merge_fields(row, entry)
                for key in ("financing_balance", "market_cap", "pe_ttm", "dividend_yield"):
                    if number(entry.get(key)):
                        if key == "market_cap":
                            # A recent snapshot can still contain the previously published fallback.
                            if row[key] is not None and not row.get("market_cap_basis") and entry.get("market_cap_basis"):
                                continue
                            row.pop("market_cap_basis", None)
                            if entry.get("market_cap_basis"):
                                row["market_cap_basis"] = entry["market_cap_basis"]
                        row[key] = entry[key]
                        for detail in {"financing_balance": ("exchanges",), "pe_ttm": ("pe_count",),
                                       "dividend_yield": ("dividend_count",)}.get(key, ()):
                            if entry.get(detail) is not None:
                                row[detail] = entry[detail]
                if number(entry.get("pe_ttm")) or number(entry.get("dividend_yield")):
                    row.update({k: entry[k] for k in ("stock_count", "stock_counts") if entry.get(k) is not None})
                volume = ("sh_volume", "sz_volume", "trading_volume")
                # Prefer the complete pair of exchange totals even when it
                # first appears in the archive after the per-stock fallback.
                preferred = row.get("volume_basis") != "交易所汇总" or entry.get("volume_basis") == "交易所汇总"
                if (preferred and all(number(entry.get(k)) for k in volume)
                        and entry["trading_volume"] == entry["sh_volume"] + entry["sz_volume"]):
                    row.update({k: entry[k] for k in volume})
                    row["volume_basis"] = entry.get("volume_basis")
                elif row["trading_volume"] is None:
                    # A partial receipt may report one exchange. Never combine independent bases.
                    if any(number(entry.get(k)) for k in volume[:2]):
                        row.update({k: entry.get(k) for k in volume[:2]})
                retain_disclosures(row, entry)
            if row["market_cap"] and row["financing_balance"] is not None:
                row["financing_pct"] = round(100 * row["financing_balance"] / row["market_cap"], 8)
            history.append(row)
        generated = now
        if ((old_at := receipt_time(old)) and now.utcoffset() is not None
                and old_at > now and shanghai_now(old_at).date() == now.date()):
            generated = shanghai_now(old_at)
        packet = make_packet(history, generated)
        if not any(packet["latest"].values()):
            raise RuntimeError("尚未取得有效成交、融资或估值数据，保留上期")
        if all(old.get(k) == v for k, v in packet.items() if k != "generated_at") and old.get("generated_at"):
            return old
        export_public(output, packet)
        return packet


def refresh(cache, output, snapshots, now, *, window=60, stock_limit=6, volume_limit=6, fetch=request):
    last = previous_trading_day(now.date(), include_today=now.time() >= time(17, 10))
    if not last:
        raise RuntimeError("未取得最近交易日")
    days = sessions(last, window)
    daily_volumes = read_packet(cache / "daily-volume.json")
    support = read_packet(cache / "daily-support.json")
    receipts = {"daily-volume": daily_volumes, "daily-support": support}
    for api in ("margin", *SECTIONS):
        path = cache / (api + ".json")
        existing = read_packet(path)
        required = set(EXCHANGES if api == "margin" else SECTIONS[api])
        volume_path = cache / (api + "-vol.json")
        volumes = read_packet(volume_path) if api in SECTIONS else {}
        amounts_path=cache/(api+"-amount.json")
        amounts=read_packet(amounts_path) if api in SECTIONS else {}
        missing = [d for d in days if not required <= existing.get(d, {}).keys() or
                   (api in SECTIONS and d not in daily_volumes and not required <= volumes.get(d, {}).keys())]
        # Always reconsider the latest sessions for revisions. Restrict range to keep below upstream row caps.
        start = min([*missing, days[max(0, len(days)-3)]])
        try:
            params = {"start_date": start.replace("-", ""), "end_date": days[-1].replace("-", "")}
            rows = fetch(api, params)
            if len(rows) >= (2000 if api == "sz_daily_info" else 4000):
                raise _Failure("exchange_result_truncated")
            for day, fields in exchange_values(api, rows, set(days)).items():
                existing.setdefault(day, {}).update(fields)
            publish(path, existing)
            if api in SECTIONS:
                for day, fields in exchange_values(api, rows, set(days), volume=True).items():
                    volumes.setdefault(day, {}).update(fields)
                publish(volume_path, volumes)
                for day, fields in exchange_values(api,rows,set(days),amount=True).items():
                    amounts.setdefault(day,{}).update(fields)
                publish(amounts_path,amounts)
        except _Failure as error:
            print(api, error.code, flush=True)
        receipts[api] = existing
        if api in SECTIONS:
            receipts[api + "-vol"] = volumes
            receipts[api + "-amount"] = amounts

    path = cache / "stock-totals.json"
    stocks = read_packet(path)
    floats = read_packet(snapshots / "liquidity-daily_basic.json")
    for day in reversed(days):
        # Reuse the site's published cross-sections both for staging and on every later refresh.
        snap = read_packet(snapshots / f"stock-{day}.json")
        if snap.get("trade_date") == day and (candidate := snapshot_totals(snap, floats, day)) and broad_snapshot(candidate):
            if candidate["pe_count"] and candidate["dividend_count"]:
                stocks[day] = {**stocks.get(day, {}), **candidate}
        if (day in stocks and (day != days[-1] or stocks[day].get("float_market_cap"))) or stock_limit <= 0:
            continue
        stock_limit -= 1
        try:
            rows = daily_cross_section(fetch, "daily_basic", day)
            candidate = daily_totals(rows, day)
            if broad_snapshot(candidate) and candidate["pe_count"] and candidate["dividend_count"]:
                stocks[day] = {**stocks.get(day, {}), **candidate}
                # Persist per day so a stopped backfill will resume without rereading completed dates.
                publish(path, stocks)
            else:
                print("daily_basic", day, "incomplete", candidate["stock_counts"], flush=True)
        except _Failure as error:
            print("daily_basic", day, error.code, flush=True)
            if error.code in {"rate_limited", "upstream_cooldown", "local_rate_limit", "shared_spacing", "adaptive_spacing"}:
                break
    publish(path, stocks)
    for day in reversed(days):
        if volume_limit <= 0:
            break
        expected = stocks.get(day, {}).get("stock_counts", {})
        if day != days[-1] and (all(set(segs) <= receipts[api + "-vol"].get(day, {}).keys() for api, segs in SECTIONS.items())
                or (matching_volume_coverage(daily_volumes.get(day, {}), expected))):
            continue
        volume_limit -= 1
        try:
            daily_rows = daily_cross_section(fetch, "daily", day)
            data = stock_volume(daily_rows, day)
            if set(data) == {"SH", "SZ"} and (not expected or matching_volume_coverage(data, expected)):
                daily_volumes[day] = data
                publish(cache / "daily-volume.json", daily_volumes)
            if not all(data.get(ex, {}).get("amount") is not None for ex in ("SH", "SZ")):
                if partial := daily_support(daily_rows, day, expected):
                    support[day] = partial
                    publish(cache / "daily-support.json", support)
        except _Failure as error:
            print("daily", day, error.code, flush=True)
            if error.deferred or error.code == "rate_limited":
                break
    active_days = set(days)
    previous = [r for r in read_packet(output).get("history", []) if r.get("date") in active_days]
    recent = assemble(days, receipts, stocks, now, previous)
    recent["history"] = [r for r in recent["history"] if r["date"] in active_days]
    packet = publish_history(cache, output, now, recent=recent)
    print("published", packet["as_of"], {k: sum(r[k] is not None for r in packet["history"]) for k in METHOD}, flush=True)
    return packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--stock-limit", type=int, default=6)
    parser.add_argument("--volume-limit", type=int, default=6)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    with (args.cache / "collector.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        refresh(args.cache, args.output, STOCK_SNAPSHOTS, shanghai_now(),
                stock_limit=args.stock_limit, volume_limit=args.volume_limit)


if __name__ == "__main__":
    main()
