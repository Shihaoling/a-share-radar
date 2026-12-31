"""Publish dated, CNY-denominated A-share trade flows and constituent totals."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation
import fcntl
import gzip
import json
import os
from pathlib import Path
import re

import daily_flows
from pipeline.calendar import previous_trading_day, shanghai_now
from pipeline.stock_api import FIELDS, _Failure
from relay_common import STATE, relay_client
from relay_quotes import publish
from research_valuation import read_packet
from valuation_history import stock_class
from index_turnover import effective_roster, COMPONENTS

QUOTES = STATE / "quote-output"
CACHE = STATE / "relay/capital-flows"
TIERS = ("sm", "md", "lg", "elg")
STOCK_FIELDS = [f"{side}_{size}_amount" for size in TIERS for side in ("buy", "sell")]
BOARD_FIELDS = "ts_code,trade_date,net_buy_amount,net_sell_amount,net_amount"
APIS = {
    "moneyflow": ",".join(["ts_code", "trade_date", *STOCK_FIELDS, "net_mf_amount"]),
    "moneyflow_ind_ths": BOARD_FIELDS,
    "moneyflow_cnt_ths": BOARD_FIELDS,
    "index_weight": "index_code,con_code,trade_date,weight",
}
DOC = {"moneyflow": 170, "moneyflow_ind_ths": 343, "moneyflow_cnt_ths": 371}
SOURCE = {"moneyflow": "个股资金流向", "moneyflow_ind_ths": "同花顺行业资金流向",
          "moneyflow_cnt_ths": "同花顺概念资金流向"}
KINDS = ("stock", "sector", "index", "fund")
BUCKETS = [f"{i:02d}" for i in range(100)] + ["intl"]
PAGE = 2500
# Tushare moneyflow (doc 170) allows 6,000 rows. The forward may impose a
# smaller cap, so even a short response must be followed by a terminal read.
MONEYFLOW_PAGE = 6000


def request(api, params):
    FIELDS[api] = APIS[api]
    with relay_client("", timeout=25) as client:
        return client.request_primary(api, params, bulk=True)


def all_rows(fetch, api, params):
    rows, seen = [], set()
    size = MONEYFLOW_PAGE if api == "moneyflow" else PAGE
    while len(rows) < 20000:
        page = fetch(api, {**params, "limit": size, "offset": len(rows)})
        if not page:
            return rows
        identifiers = [(r.get("ts_code") or r.get("con_code"), r.get("trade_date")) for r in page]
        if len(page) > size or seen.intersection(identifiers) or len(set(identifiers)) != len(identifiers):
            raise _Failure("invalid_pagination")
        rows.extend(page)
        seen.update(identifiers)
        # Always confirm the terminal page: some relay routes cap the requested limit.
    raise _Failure("page_limit_reached")


def amount(value, scale, *, signed=False):
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = Decimal(str(value))
        if n.is_finite() and (signed or n >= 0) and abs(n) < Decimal("1e18"):
            return int((n * scale).to_integral_value())
    except (ValueError, InvalidOperation):
        pass
    return None


def series(api, key, label, basis, day, inflow, outflow, net):
    return dict(key=key, label=label, basis=basis, as_of=day, unit="元", currency="CNY",
                inflow=inflow, outflow=outflow, net=net, source=SOURCE[api],
                source_api=api, source_url=f"https://tushare.pro/document/2?doc_id={DOC[api]}")


def stock_series(row, day):
    legs, large = {}, {}
    for side in ("buy", "sell"):
        amounts = [amount(row.get(f"{side}_{size}_amount"), 10000) for size in TIERS]
        legs[side] = sum(amounts) if None not in amounts else None
        large[side] = sum(amounts[2:]) if None not in amounts[2:] else None
    result = []
    if any(n is not None for n in legs.values()):
        result.append(series("moneyflow", "trade", "分档买入与卖出", "按买卖两侧分别加总四个订单档位的成交金额。",
                             day, legs["buy"], legs["sell"], None))
    if any(n is not None for n in large.values()):
        result.append(series("moneyflow", "large_trade", "大单与特大单", "单笔成交额在20万元及以上的买单和卖单分别加总。",
                             day, large["buy"], large["sell"], None))
    net = amount(row.get("net_mf_amount"), 10000, signed=True)
    if net is not None:
        result.append(series("moneyflow", "active_net", "主动买卖净额", "数据源按逐笔二级行情计算的主动买卖净值。",
                             day, None, None, net))
    return result


def source_packet(api, rows, day):
    items = {}
    for row in rows:
        if row.get("trade_date") != day.replace("-", ""):
            raise _Failure("wrong_trade_date")
        code = row.get("ts_code")
        if not isinstance(code, str):
            continue
        if api == "moneyflow":
            if stock_class(code) not in {"A股", "境内存托凭证"}:
                continue
            data = stock_series(row, day)
        else:
            if not re.fullmatch(r"\d{6}\.TI", code):
                continue
            values = [amount(row.get(k), 100000000, signed=k == "net_amount")
                      for k in ("net_buy_amount", "net_sell_amount", "net_amount")]
            basis = "各字段按同花顺披露精度独立取值，净额可能与显示金额之差略有差异。"
            data = ([series(api, "ths", "板块资金流向", basis, day, *values)]
                    if any(v is not None for v in values) else [])
        if data:
            items[code] = data
    if api == "moneyflow":
        # The BSE feed may populate both trading legs while filling the entire
        # exchange's L2 net column with zeros. Keep the independently observed legs.
        beijing = [values for code, values in items.items() if code.endswith(".BJ")]
        bse_net = [r["net"] for values in beijing for r in values if r["key"] == "active_net"]
        traded = any(r.get("inflow") or r.get("outflow") for values in beijing for r in values)
        if len(bse_net) >= 5 and not any(bse_net) and traded:
            for code in [c for c in items if c.endswith(".BJ")]:
                items[code] = [r for r in items[code] if r["key"] != "active_net"]
                if not items[code]:
                    del items[code]
    packet = {"day": day, "items": items}
    if api == "moneyflow" and len(items) >= 4000:
        packet["summary"] = daily_flows.domestic(rows, day)
        if not packet["summary"]:
            print("moneyflow summary failed coverage checks", day, flush=True)
    return packet


def update_source(cache, api, day, fetch):
    path = cache / f"{api}.json"
    old = read_packet(path)
    days = [day]
    if not old.get("items"):
        previous = previous_trading_day(day)
        if previous:
            days.append(previous.isoformat())
    for candidate in days:
        if candidate < (old.get("day") or ""):
            break
        try:
            rows = all_rows(fetch, api, {"trade_date": candidate.replace("-", "")})
            packet = source_packet(api, rows, candidate)
            minimum = {"moneyflow": 4000, "moneyflow_ind_ths": 50, "moneyflow_cnt_ths": 200}[api]
            if len(packet["items"]) < minimum:
                print(api, candidate, "incomplete", len(packet["items"]), flush=True)
                continue
            if old.get("day") == candidate:
                packet["items"] = {**old["items"], **packet["items"]}
            publish(path, packet)
            print(api, candidate, len(packet["items"]), flush=True)
            return packet
        except _Failure as exc:
            print(api, candidate, exc.code, flush=True)
            break
    return old


def latest_bse(cache, stocks, fetch):
    """BSE trading legs can appear a session later than the Shanghai/Shenzhen batch."""
    current = {c: v for c, v in stocks.get("items", {}).items() if c.endswith(".BJ")}
    if not stocks.get("day"):
        return current
    previous = previous_trading_day(stocks["day"])
    if not previous:
        return current
    day = previous.isoformat()
    path = cache / "bse-previous.json"
    packet = read_packet(path)
    if (packet.get("day") or "") < day:
        try:
            rows = all_rows(fetch, "moneyflow", {"trade_date": day.replace("-", "")})
            rows = [r for r in rows if str(r.get("ts_code", "")).endswith(".BJ")]
            prior = source_packet("moneyflow", rows, day)
            if prior["items"]:
                packet = prior
                publish(path, packet)
                print("moneyflow BSE", day, len(prior["items"]), flush=True)
        except _Failure as exc:
            print("moneyflow BSE", day, exc.code, flush=True)
    return {**packet.get("items", {}), **current}


def weight_packet(code, rows, day):
    if not rows:
        return {}
    roster = {}
    for row in rows:
        symbol = row.get("con_code")
        if row.get("index_code") != code or row.get("trade_date") != day.replace("-", ""):
            return {}
        if not isinstance(symbol, str) or not re.fullmatch(r"\d{5,6}\.(?:SH|SZ|BJ|HK)", symbol) or symbol in roster:
            return {}
        value = row.get("weight")
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return {}
        if not number.is_finite() or not 0 <= number <= 100:
            return {}
        roster[symbol] = number
    if not 97 <= sum(roster.values()) <= 103:
        return {}
    return {"code": code, "status": "ready", "as_of": day, "method": "index_weight",
            "members": [{"code": symbol} for symbol in roster]}


def index_roster(cache, code, day, fetch):
    path = cache / f"index-{code}.json"
    prior = read_packet(path)
    if prior.get("checked_on") == day:
        return prior
    cutoff = date.fromisoformat(day) - timedelta(days=65)
    try:
        params = {"index_code": code, "start_date": cutoff.strftime("%Y%m%d"), "end_date": day.replace("-", "")}
        # A range can contain several snapshots; only its latest complete roster
        # represents the index. Verify all pages before testing the weight sum.
        rows = all_rows(fetch, "index_weight", params)
        stamps = [r["trade_date"] for r in rows if r.get("index_code") == code
                  and re.fullmatch(r"\d{8}", str(r.get("trade_date") or ""))]
        if stamps:
            stamp = max(stamps)
            stamp_day = date.fromisoformat(stamp).isoformat()
            if cutoff <= date.fromisoformat(stamp_day) <= date.fromisoformat(day):
                members = [r for r in rows if r.get("trade_date") == stamp]
                roster = weight_packet(code, members, stamp_day)
                if roster and stamp_day >= (prior.get("as_of") or ""):
                    prior = roster
        # Empty exact matches often reflect vendor update delay; a later session retries.
        prior = {**prior, "checked_on": day}
        publish(path, prior)
    except (_Failure, ValueError) as exc:
        print("index_weight", code, getattr(exc, "code", "invalid_date"), flush=True)
    return prior


def aggregate(code, roster, packet):
    day = packet.get("day")
    roster = effective_roster(roster, code, day)
    if not day or roster.get("status") != "ready" or roster.get("code") != code:
        return []
    members = [r.get("code") for r in roster.get("members", []) if isinstance(r, dict)]
    if not members or None in members or len(set(members)) != len(members):
        return []
    # A dated exchange snapshot may remain valid between monthly rebalances.
    # THS/SW lists carry a retrieval date when an effective date is unavailable.
    method = roster.get("method")
    effective = roster.get("as_of")
    checked = (roster.get("checked_at") or "")[:10]
    stamp = effective or checked
    try:
        age = (date.fromisoformat(day) - date.fromisoformat(stamp)).days
    except (TypeError, ValueError):
        return []
    if not 0 <= age <= (65 if effective else 7):
        return []
    by_key = defaultdict(list)
    for symbol in members:
        for row in packet["items"].get(symbol, []):
            if row.get("as_of") == day and row.get("currency") == "CNY":
                by_key[row["key"]].append(row)
    result = []
    labels = {"trade": "成分股分档买入与卖出", "large_trade": "成分股大单与特大单", "active_net": "成分股主动买卖净额"}
    for key, label in labels.items():
        required = ("net",) if key == "active_net" else ("inflow", "outflow")
        selected = [r for r in by_key[key] if all(r.get(f) is not None for f in required)]
        matched, total = len(selected), len(members)
        if matched * 100 < total * 80:
            continue
        coverage = dict(matched=matched, total=total, pct=round(100 * matched / total, 2),
                        roster_as_of=stamp, method=method, roster_date_type="生效日" if effective else "名单核验日")
        totals = {k: sum(r[k] for r in selected) if k in required else None for k in ("inflow", "outflow", "net")}
        basis = selected[0]["basis"] + "按已覆盖成分股的人民币金额加总。"
        if roster.get("adjusted"):
            basis += f"已按 {stamp} 生效的样本调整更新名单。"
        if code == "000001.SH":
            basis += "上证综指样本与沪市全部证券范围不同。"
        result.append({**series("moneyflow", key, label, basis, day, **totals),
                       "coverage": coverage})
    return result


def regular_amounts(state, day):
    """Use the local daily archive only. A partial file cannot certify membership."""
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return {}
    file = state / "research/equity/daily" / (day.replace("-", "") + ".json.gz")
    try:
        with gzip.open(file) as stream:
            data = json.load(stream)
        if (data.get("trade_date") != day or data.get("complete") is not True or data.get("source") != "stock_api"
                or len(data["rows"]) != data["row_count"]):
            return {}
        amounts = {}
        for row in data["rows"]:
            code = row["ts_code"]
            value = row.get("amount")
            if (code in amounts or row.get("trade_date") != day or row.get("amount_unit") != "CNY_1000"
                    or type(value) not in (int, float) or not 0 <= value < 1e12):
                return {}
            amounts[code] = round(value * 1000, 2)
        return amounts
    except (OSError, EOFError, ValueError, KeyError, AttributeError, TypeError):
        return {}


def reconciled(code, values, directory, roster=None, ordinary=None):
    """Verify the roster against regular trading, then check the two order-flow legs.

    A moneyflow cross section can include trades outside the index daily window.
    Never force either field to equal another source, or use one as a substitute.
    """
    if code not in COMPONENTS or not values:
        return values
    trade = next((v for v in values if v["key"] == "trade"), None)
    if not trade or trade["coverage"]["matched"] != COMPONENTS[code]:
        return []
    # Four independently rounded 100-yuan brackets on each side.
    if abs(trade["inflow"] - trade["outflow"]) > 400 * COMPONENTS[code]:
        return []
    packet = read_packet(directory / "valuation-history" / "index" / (code + ".json"))
    liquidity = packet.get("liquidity")
    amount = liquidity.get("amount") if isinstance(liquidity,dict) else None
    if not isinstance(amount, dict):
        return []
    if (packet.get("code") == code and packet.get("kind") == "index" and amount.get("unit") == "元"
            and amount.get("source") == "index_daily" and amount.get("as_of") == trade["as_of"]
            and type(amount.get("value")) in (float, int) and amount["value"] > 0):
        gap = max(abs(trade[k] - amount["value"]) for k in ("inflow", "outflow"))
        if ordinary and roster:
            refs = effective_roster(roster, code, trade["as_of"])
            total = sum(ordinary.get(x["code"], 0) for x in refs.get("members", []))
            if abs(total - amount["value"]) > 50:
                print("moneyflow_roster_mismatch", code, trade["as_of"], flush=True)
                return []
        elif gap > 200 * COMPONENTS[code]:
            # Wait for the daily archive if the per-stock totals cannot be checked.
            return []
        if gap > max(200 * COMPONENTS[code], amount["value"] * .01):
            print("moneyflow_index_mismatch", code, trade["as_of"], flush=True)
            return []
        if gap > 200 * COMPONENTS[code]:
            detail = "分档资金统计和普通成交额的统计范围有差异，不能直接互换。"
            return [{**v, "basis":v["basis"] + detail} if v is trade else v for v in values]
        return values
    return []


def shard(code):
    match = re.match(r"(\d+)", code)
    return match.group(1)[-2:].zfill(2) if match else "intl"


def publish_shards(out, items, day):
    for kind in KINDS:
        groups = defaultdict(dict)
        for code, values in items[kind].items():
            if values:
                groups[shard(code)][code] = {"kind": kind, "code": code, "series": values}
        for bucket in BUCKETS:
            path = out / f"{kind}-trade-{bucket}.json"
            # Retain each asset's last dated evidence across suspensions or delayed releases.
            old = read_packet(path).get("items", {})
            for code, prior in old.items():
                fresh = groups[bucket].get(code)
                if not fresh or max(r["as_of"] for r in prior["series"]) > max(r["as_of"] for r in fresh["series"]):
                    groups[bucket][code] = prior
            values = groups[bucket]
            latest = max((r["as_of"] for asset in values.values() for r in asset["series"]), default=None)
            packet = {"schema_version": 1, "as_of": latest, "target_session": day, "items": values}
            publish(path, packet)
            if path.stat().st_mode & 0o777 != 0o644:
                path.chmod(0o644)


def publish_overview(quotes, day, stocks, fetch):
    path = quotes / "capital-flows/overview.json"

    def repair(missing):
        try:
            rows = all_rows(fetch, "moneyflow", {"trade_date": missing.replace("-", "")})
            return daily_flows.domestic(rows, missing)
        except _Failure as exc:
            print("moneyflow retry", missing, exc.code, flush=True)

    old = read_packet(path)
    packet = daily_flows.advance(day, old, stocks, repair)
    if packet and packet != old:
        publish(path, packet)
        path.chmod(0o644)
        now = packet["history"][-1]
        print("market flows", now["date"], (now.get("a") or {}).get("matched"),
              (now.get("south") or {}).get("net"), flush=True)


def collect(quotes=QUOTES, cache=CACHE, now=None, fetch=request):
    now = shanghai_now(now)
    target = previous_trading_day(now.date(), include_today=now.time() >= time(15, 10))
    if not target:
        raise RuntimeError("尚无已核实交易日")
    day = target.isoformat()
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (cache / "collector.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        packets = {api: update_source(cache, api, day, fetch) for api in DOC}
        publish_overview(quotes, day, packets["moneyflow"], fetch)
        if not any(p.get("items") for p in packets.values()):
            raise RuntimeError("资金流接口尚无有效截面")
        stocks = packets["moneyflow"]
        ordinary = regular_amounts(quotes.parent, stocks.get("day"))
        items = {kind: {} for kind in KINDS}
        items["stock"].update(stocks.get("items", {}))
        # These older figures are for individual detail pages only. Constituent
        # totals below continue to use the single-date moneyflow cross-section.
        items["stock"].update(latest_bse(cache, stocks, fetch))
        for api in ("moneyflow_ind_ths", "moneyflow_cnt_ths"):
            items["sector"].update(packets[api].get("items", {}))
        catalog = read_packet(quotes / "valuation-history/catalog.json").get("items", [])
        for asset in catalog:
            code, kind = asset.get("code", ""), asset.get("kind")
            if kind not in {"sector", "index"} or not re.fullmatch(r"\d{6}\.(?:SH|SZ|SI|TI)", code):
                continue
            existing = items[kind].get(code, [])
            if existing and existing[0]["as_of"] >= (stocks.get("day") or ""):
                continue
            roster = read_packet(quotes / "sector-members" / f"{code}.json")
            if kind == "index" and stocks.get("items") and not aggregate(code, roster, stocks):
                roster = index_roster(cache, code, stocks["day"], fetch)
            values = reconciled(code, aggregate(code, roster, stocks), quotes, roster, ordinary)
            if values:
                items[kind][code] = values
        publish_shards(quotes / "capital-flows", items, day)
        print(json.dumps({kind: len(values) for kind, values in items.items()}), flush=True)


if __name__ == "__main__":
    import sys
    now=shanghai_now()
    if sys.argv[1:]==["--scheduled"] and now.minute!=18:
        import flow_history
        try:
            aggregate_job=flow_history.run(QUOTES,CACHE,APIS["moneyflow"])
            # Individual history uses an idle window only after the market
            # books have had their turn. Its reader shares all rate limits.
            import stock_flow_history
            stock_flow_history.maintain(QUOTES,CACHE,APIS["moneyflow"],permit=aggregate_job is None)
        except (_Failure,OSError,ValueError,KeyError,TypeError) as exc:
            print("history deferred",exc.code if isinstance(exc,_Failure) else type(exc).__name__,flush=True)
    else:
        collect(now=now)
