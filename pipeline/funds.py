"""Bounded ETF discovery and dated values; no holdings certification or orders.

Only an explicit domestic industry-index name can create a theme candidate.
It is not proof of SW industry exposure. No broad-index fund fills a gap.
The public directory can include verified non-ETF exchange listings as well.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import time
from contextlib import nullcontext
from datetime import date, time as clock, timedelta
from pathlib import Path

from .data_service import primary_token
from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from pipeline.stock_api import ENDPOINT, PRIMARY_ENDPOINT, _Client as _BaseClient, _Failure, _bounded, _date, _instant, _provider_reason

FIELDS = {
    "etf_basic": "ts_code,csname,cname,index_code,index_name,list_date,list_status,mgr_name,etf_type",
    "fund_basic": "ts_code,name,management,market,status,list_date,delist_date,fund_type,invest_type,found_date",
    "fund_daily": "ts_code,trade_date,close,pct_chg,amount",
    "etf_share_size": "ts_code,trade_date,total_share,total_size,nav,close",
}
REGISTRIES = {"etf_basic", "fund_basic"}
DOCS = {"fund_basic": "https://tushare.pro/document/2?doc_id=19",
        "etf_basic": "https://tushare.pro/document/2?doc_id=385",
        "fund_daily": "https://tushare.pro/document/2?doc_id=127",
        "etf_share_size": "https://tushare.pro/document/2?doc_id=408"}
REGISTRY_PATH = Path(__file__).resolve().parents[1] / "config/fund_managers.json"
# These are transparent name rules, not certified SW constituent mappings.
THEMES = {
    "801010.SI": r"农业|农林牧渔|养殖|畜牧|种业",
    "801030.SI": r"基础化工|化工",
    "801040.SI": r"钢铁",
    "801050.SI": r"有色金属|稀土|黄金股",
    "801080.SI": r"电子|半导体|芯片",
    "801110.SI": r"家用电器|家电",
    "801120.SI": r"食品|白酒|饮料",
    "801130.SI": r"纺织服饰|纺织服装",
    "801140.SI": r"轻工制造",
    "801150.SI": r"医药|医疗|生物科技",
    "801160.SI": r"公用事业|电力(?!设备)",
    "801170.SI": r"交通运输|运输指数|物流|航运",
    "801180.SI": r"房地产",
    "801200.SI": r"商贸零售|零售",
    "801210.SI": r"社会服务|旅游",
    "801710.SI": r"建筑材料|建材",
    "801720.SI": r"建筑装饰|基建",
    "801730.SI": r"电力设备|光伏|电池",
    "801740.SI": r"国防军工|军工",
    "801750.SI": r"计算机|软件",
    "801760.SI": r"传媒|游戏",
    "801770.SI": r"通信",
    "801780.SI": r"(?<!非)银行",
    "801790.SI": r"非银金融|非银行|证券公司|证券行业|保险",
    "801880.SI": r"汽车",
    "801890.SI": r"机械设备|机床|工程机械",
    "801950.SI": r"煤炭",
    "801960.SI": r"石油石化|油气",
    "801970.SI": r"环保",
    "801980.SI": r"美容护理",
}
EXCLUDE = re.compile(r"QDII|港股|沪港|深港|恒生|香港|全球|海外|纳斯达克|标普|日经|美国|日本|韩国|中概|债券|国债|货币|期货|商品|REIT|沪深300|中证500|中证1000|中证A500|中证A50|上证50|红利|联接|FOF", re.I)
# Broad-market index ETFs are deliberately excluded from the SW theme candidates above,
# but the site also links from index pages. Keep them as a separate, clearly labelled group.
INDEX_FUNDS = {
    "sh000001": ("000001", "上证指数", re.compile(r"上证指数|上证综指")),
    "sz399001": ("399001", "深证成指", re.compile(r"深证成指")),
    "sz399006": ("399006", "创业板指", re.compile(r"创业板指|创业板指数")),
    "sh000300": ("000300", "沪深300", re.compile(r"沪深300")),
    "sh000016": ("000016", "上证50", re.compile(r"上证50")),
    "sh000688": ("000688", "科创50", re.compile(r"科创50|科创板50")),
    "sh000905": ("000905", "中证500", re.compile(r"中证500")),
    "sh000852": ("000852", "中证1000", re.compile(r"中证1000")),
    "bj899050": ("899050", "北证50", re.compile(r"北证50")),
}


def _index_code(value):
    match = re.match(r"(\d{6})", str(value or ""))
    return match.group(1) if match else ""


def _index_match(row):
    """Map an ETF's benchmark index to the site's index page code, or None."""
    name = str(row.get("index_name") or "")
    code = _index_code(row.get("index_code"))
    for site, (target, _, pattern) in INDEX_FUNDS.items():
        if code == target or (not code and pattern.fullmatch(name.removesuffix("指数"))):
            return site
    return None


def _rows(payload, api, *, primary=False, fields_by_api=FIELDS):
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        raise _Failure("invalid_payload", 900)
    if payload["code"] != 0:
        if _provider_reason(payload) == "rate_limited":
            raise _Failure("rate_limited", 60, provider_code=payload["code"], provider_reason="rate_limited")
        reason = _provider_reason(payload)
        if payload["code"] in (401, 403):
            reason = "authorization_denied"
        delay = 86400 if reason in {"authorization_denied", "permission_denied", "points_insufficient", "unsupported_api"} else 3600
        raise _Failure("api_denied", delay, provider_reason=reason)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise _Failure("invalid_payload", 900)
    fields, items = data.get("fields"), data.get("items")
    if primary and fields == [] and items == []:
        return []
    expected = fields_by_api[api].split(",")
    if (not isinstance(fields, list) or not all(isinstance(x, str) for x in fields)
            or len(fields) != len(expected) or set(fields) != set(expected)
            or not isinstance(items, list) or len(items) > 5000
            or not all(isinstance(row, list) and len(row) == len(fields) for row in items)):
        raise _Failure("invalid_payload", 900)
    # A full page might be truncated; do not silently label it complete.
    if len(items) == 5000:
        raise _Failure("page_limit_reached", 86400)
    return [dict(zip(fields, row)) for row in items]


class _Client(_BaseClient):
    def __init__(self, token, cfg, now):
        options = dict(cfg)
        options["max_requests"] = int(_bounded(cfg.get("max_requests"), 4, 0, 4))
        super().__init__(token, options, now)

    request_fields = FIELDS
    decode_rows = staticmethod(_rows)

    def request(self, api, params):
        if api not in FIELDS:
            raise _Failure("unsupported_api")
        return super().request(api, params)


def _positive(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and 0 < value < 1e16 else None


def _text(value, token="", limit=180):
    if (not isinstance(value, str) or not 0 < len(value) <= limit
            or any(ord(c) < 32 for c in value) or (token and token in value)):
        return None
    return value.strip() or None


def _registry():
    data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    return {alias: manager for manager in data["managers"] for alias in manager["aliases"]}


def _match(row):
    text = " ".join(str(row.get(key) or "") for key in ("cname", "index_name"))
    if row.get("etf_type") not in {"境内", "纯境内"} or EXCLUDE.search(text):
        return None
    index = row.get("index_name") or ""
    hits = [(code, re.search(pattern, index)) for code, pattern in THEMES.items()]
    hits = [(code, hit.group()) for code, hit in hits if hit]
    return hits[0] if len(hits) == 1 else None


def _clean(api, rows, now, registry, token="", target=None):
    cleaned, disputed = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = row.get("ts_code")
        if not isinstance(code, str) or not re.fullmatch(r"\d{6}\.(SH|SZ)", code):
            continue
        if api in REGISTRIES:
            item = {key: _text(row.get(key), token) for key in FIELDS[api].split(",")}
            if not item["ts_code"] or code in disputed:
                continue
            if api == "etf_basic":
                if item["list_status"] != "L" or not (item["csname"] or item["cname"]):
                    continue
            elif item["market"] != "E" or item["status"] != "L" or not item["name"] or not (item["list_date"] or item["found_date"]):
                continue
            try:
                if row.get("list_date") not in (None, "") and _date(item["list_date"], compact=True) > now.date():
                    continue
                if api == "fund_basic" and row.get("found_date") not in (None, ""):
                    founded = _date(item["found_date"], compact=True)
                    if founded > now.date() or item["list_date"] and item["found_date"] > item["list_date"]:
                        continue
                if api == "fund_basic" and row.get("delist_date") not in (None, "") and (
                        _date(item["delist_date"], compact=True) <= now.date()):
                    continue
            except _Failure:
                continue
            if code in cleaned and cleaned[code] != item:
                disputed.add(code)
                del cleaned[code]
                continue
            cleaned[code] = item
        else:
            try:
                day = _date(row.get("trade_date"), compact=True)
            except _Failure:
                continue
            if day > now.date() or is_trading_day(day) is not True or (target and day != target):
                continue
            item = {"ts_code": code, "trade_date": day.strftime("%Y%m%d")}
            keys = ("close", "amount") if api == "fund_daily" else ("total_share", "total_size", "nav", "close")
            item.update({key: _positive(row.get(key)) for key in keys})
            if api == "etf_share_size" and item["nav"]:
                try:
                    nav_day = _date(row.get("nav_trade_date") or row["trade_date"], compact=True)
                except _Failure:
                    nav_day = None
                if nav_day and nav_day <= day and is_trading_day(nav_day) is True:
                    item["nav_trade_date"] = nav_day.strftime("%Y%m%d")
                else:
                    item["nav"] = None
            if api == "fund_daily":
                pct = row.get("pct_chg")
                item["pct_chg"] = float(pct) if type(pct) in (int, float) and math.isfinite(pct) and abs(pct) < 10000 else None
            if not any(item.get(k) is not None for k in keys):
                continue
            previous = cleaned.get(code)
            if previous is None or item["trade_date"] > previous["trade_date"]:
                cleaned[code] = item
    return list(cleaned.values())


def _with_founding_date(catalog, caches):
    """Keep an ETF's own identifier and benchmark; use an agreeing dated registry for its inception."""
    starts = {r["ts_code"]:r for r in caches.get("fund_basic", {}).get("rows", [])
              if r.get("found_date") and r.get("market")=="E" and r.get("status")=="L"}
    for row in catalog:
        raw = starts.get(row["ts_code"])
        if raw and (raw.get("list_date") or "") == (row.get("list_date") or ""):
            yield {**row, "found_date":raw["found_date"]}
        else:
            yield row


def _targets(now):
    previous = previous_trading_day(now.date())
    daily = now.date() if is_trading_day(now.date()) is True and now.time().replace(tzinfo=None) >= clock(15, 5) else previous
    size = previous
    # The prior session is not yet released the following morning before 08:45.
    if size and (now.date() - size).days == 1 and now.time().replace(tzinfo=None) < clock(8, 45):
        size = previous_trading_day(size)
    return daily, size


# Identifiers used by the exchange-fund master and the same indices in our
# local valuation archive. Other Hang Seng family members are not aliases.
FUND_BENCHMARKS = {"HSI.HI": "HSI", "HSTECH.HI": "HKTECH"}


def close_premium(price, nav):
    """Same session, same units only. Never infer a conversion factor.

    Some exchange money-market shares trade near 100 while the disclosed
    account NAV is 1. Such pairs cannot support a per-share comparison.
    """
    if not all(type(v) in (int, float) and 0 < v < 1e16 for v in (price, nav)):
        return None
    ratio = price / nav
    return (ratio - 1) * 100 if .1 < ratio < 10 else None


def comparable_premiums(prices, navs, next_reference=None, accumulated=None):
    """Do not chart a split-day old price divided by a new share's NAV.

    Require independent evidence of a unit change. A high premium by
    itself, including on a QDII, is not evidence of a split. No backfilling
    at the next day's reference price.
    """
    values, skipped = {}, []
    next_reference = next_reference or {}
    previous = None
    for day in sorted(prices.keys() & navs.keys()):
        price, nav = prices[day], navs[day]
        value = close_premium(price, nav)
        if value is None:
            skipped.append(day)
            continue
        reference = next_reference.get(day)
        mismatch = False
        if abs(value) > 18:
            # A reset of the following session's official previous close
            # towards today's NAV confirms the two units are out of step.
            if reference and reference > 0:
                mismatch = abs(price / reference - 1) > .18 and abs(reference / nav - 1) < .09
            # Short published series may not carry a next-day reference.
            # Look for a near-integer rebasing of NAV, not a surge in price.
            if not mismatch and previous:
                d, old_price, old_nav = previous
                if (date.fromisoformat(day) - date.fromisoformat(d)).days <= 10:
                    factor = old_nav / nav
                    multiple = max(factor, 1 / factor)
                    mismatch = (multiple >= 1.8 and abs(multiple / round(multiple) - 1) < .10
                                and abs(price / old_price - 1) < .20
                                and abs(price / (nav * factor) - 1) < .20)
                # With only quarter-end pairs, the preceding share basis
                # can still be checked against both disclosed NAV series.
                if not mismatch and accumulated and accumulated.get(d) and accumulated.get(day):
                    ratio = (accumulated[day] / nav) / (accumulated[d] / old_nav)
                    multiple = max(ratio, 1 / ratio)
                    mismatch = (multiple >= 1.8 and abs(multiple / round(multiple) - 1) < .002
                                and abs(price / (nav * ratio) - 1) < .15)
        previous = day, price, nav
        if mismatch:
            skipped.append(day)
        else:
            values[day] = round(value, 5)
    return values, skipped


def fund_item(row, quote, size, manager, basis, status, target_day):
    def iso(value):
        return _date(value, compact=True).isoformat() if value else None

    code = row["ts_code"]
    # A code can be reassigned. Never attach a pre-listing trade to a new share.
    start = row.get("list_date") or ""
    if (quote.get("trade_date") or "") < start:
        quote = {}
    if (size.get("trade_date") or "") < start:
        size = {}
    price, price_day = quote.get("close"), quote.get("trade_date") if quote.get("close") else None
    price_source = DOCS["fund_daily"]
    if size.get("close") and (not price or (size.get("trade_date") or "") > (price_day or "")):
        price, price_day = size["close"], size["trade_date"]
        price_source = DOCS["etf_share_size"]
    nav, nav_day = size.get("nav"), size.get("nav_trade_date") or size.get("trade_date")
    aum = size.get("total_size")
    if nav is None or (nav_day or "") < (row.get("found_date") or start):
        nav = nav_day = None
    premium = close_premium(price, nav) if price_day == nav_day else None
    return {
        "code": code, "name": row.get("csname") or row.get("cname"), "manager": manager.get("name") or row.get("mgr_name"),
        "broker_relation": manager.get("broker_relation"),
        "broker_source_url": manager.get("source_url"), "broker_source_date": manager.get("source_date"),
        "price": price, "price_date": iso(price_day), "price_kind": "daily_close",
        "pct_chg": quote.get("pct_chg") if price_day == quote.get("trade_date") else None,
        "nav": nav, "nav_date": iso(nav_day), "aum_cny": aum * 10000 if aum else None,
        "aum_date": iso(size.get("trade_date")) if aum else None,
        "total_share": size.get("total_share"),
        "premium_pct": round(premium, 6) if premium is not None else None,
        "match_basis": basis, "match_status": status, "source_url": DOCS["etf_basic"],
        "index_code": row["index_code"], "index_name": row["index_name"],
        "list_date": iso(row.get("list_date")),
        **({"found_date": iso(row["found_date"])} if row.get("found_date") else {}),
        "provider": "stock_api", "upstream_provider": "unknown",
        "data_sources": {"price": price_source, "nav_and_aum": DOCS["etf_share_size"]},
        "stale": not price_day or _date(price_day, compact=True) != target_day,
        "turnover_cny": quote.get("amount") * 1000 if quote.get("amount") and price_day == quote.get("trade_date") else None,
    }

def _render(result, state, registry, now):
    caches = state.get("cache", {})
    catalog = caches.get("etf_basic", {}).get("rows", [])
    daily = {x["ts_code"]: x for x in caches.get("fund_daily", {}).get("rows", [])}
    sizes = {x["ts_code"]: x for x in caches.get("etf_share_size", {}).get("rows", [])}
    groups, index_groups = {}, {}
    target_day = _targets(now)[0]

    rank = lambda fund: (fund["aum_cny"] or 0, fund["turnover_cny"] or 0, fund["code"])
    for row in _with_founding_date(catalog, caches):
        manager = registry.get(row.get("mgr_name"))
        if not manager:
            continue
        code = row["ts_code"]
        quote, size = daily.get(code, {}), sizes.get(code, {})
        match = _match(row)
        if match:
            basis = f"内置接口基准指数“{row['index_name']}”含“{match[1]}”；主题候选，未核验申万持仓比例"
            groups.setdefault(match[0], []).append(
                fund_item(row, quote, size, manager, basis, "index_name_candidate", target_day))
        index_site = _index_match(row)
        if index_site:
            _, index_label, _ = INDEX_FUNDS[index_site]
            basis = f"内置接口基准指数“{row['index_name']}”关联站点指数“{index_label}”；按跟踪指数匹配"
            index_groups.setdefault(index_site, []).append(
                fund_item(row, quote, size, manager, basis, "index_tracked", target_day))
    covered = 0
    for sector in result.get("sectors", []):
        sector["funds"] = []
        sector["funds_note"] = "暂无通过A股行业主题规则的券商关联基金；不以宽基或跨境基金补位。"
        code = sector.get("index_code") or sector.get("id")
        if sector.get("taxonomy") != "SW2021" or code not in THEMES:
            continue
        candidates = sorted(groups.get(code, []), key=rank, reverse=True)
        chosen, seen = [], set()
        for candidate in candidates:
            if candidate["manager"] not in seen:
                chosen.append(candidate)
                seen.add(candidate["manager"])
            if len(chosen) == 3:
                break
        if len(chosen) < 3:
            chosen.extend(x for x in candidates if x not in chosen)
        sector["funds"] = chosen[:3]
        if chosen:
            covered += 1
            sector["funds_note"] = "按基准指数名称关联的主题候选，非申万行业持仓认证。市场价、净值及规模各自显示日期；单位净值高低不代表估值贵贱。"
    result["index_funds"] = {key: sorted(rows, key=rank, reverse=True)[:8]
                             for key, rows in index_groups.items()}
    result["fund_summary"] = {"status": state.get("status"), "covered_sectors": covered,
        "total_sectors": len(result.get("sectors", [])), "candidate_count": sum(len(x) for x in groups.values()),
        "index_count": len(index_groups), "index_fund_count": sum(len(x) for x in index_groups.values()),
        "requests_this_run": state.get("requests_this_run", 0),
        "note": "券商控股与参股分别披露；行业主题最多三只，宽基指数最多八只，不能严谨关联的行业保持空白。"}
    return result


def enrich_funds(dashboard, config=None, now=None, *, request_guard=nullcontext):
    """Return a copy with dated fund candidates and resumable fund_state caches.

    config.funds: enabled, max_requests (hard <=4), min_interval_seconds (>=3),
    budget_seconds (<=50), timeout_seconds (<=15). Network and stock_api enabled
    switches also apply. No key or credential may be supplied through config.
    """
    result = copy.deepcopy(dashboard)
    config = config or {}
    cfg = config.get("funds", {})
    exchange = cfg.get("include_exchange_funds") is True
    now = _instant(now) if now is not None else shanghai_now()
    if now is None:
        raise ValueError("invalid_now")
    registry = _registry()
    token = primary_token()
    stamp = now.isoformat(timespec="seconds")
    old = result.get("fund_state", {})
    if old.get("service_endpoint")!=ENDPOINT: old={**old,"endpoints":{}}
    state = {"service_endpoint":ENDPOINT,"version": 4, "last_run_at": stamp, "requests_this_run": 0, "status": "pending", "cache": {}, "endpoints": {}}
    for api in FIELDS:
        cached = old.get("cache", {}).get(api, {})
        migrate = old.get("version", 1) < 4
        fetched = _instant(cached.get("fetched_at"))
        if fetched and fetched <= now:
            state["cache"][api] = {"fetched_at": fetched.isoformat(timespec="seconds"),
                "target_date": None if migrate else cached.get("target_date"),
                "refresh_required": migrate or cached.get("refresh_required", False),
                "route": cached.get("route", "backup"), "prior_nav_target": cached.get("prior_nav_target"),
                "rows": _clean(api, cached.get("rows", []), now, registry, token)}
        prior = old.get("endpoints", {}).get(api, {})
        retry = _instant(prior.get("cooldown_until"))
        if retry and retry > now:
            state["endpoints"][api] = {"cooldown_until": retry.isoformat(timespec="seconds"), "status": "cooldown"}
    result["fund_state"] = state
    sources = {x["id"]: x for x in result.get("sources", []) if isinstance(x, dict) and x.get("id")}
    source = {"id": "funds", "name": "场内基金", "type": "fund", "url": ENDPOINT,
              "provider": "stock_api", "upstream_provider": "unknown", "status": "pending",
              "message": "沪深场内基金名录、收盘行情和净值规模"}
    sources["funds"] = source
    result["sources"] = list(sources.values())

    def finish(status, error=None):
        state["status"] = source["status"] = status
        if error:
            source["error_code"] = error
        return _render(result, state, registry, now)

    if not config.get("network_enabled", True) or not cfg.get("enabled", True) or not config.get("stock_api", {}).get("enabled", True):
        return finish("pending", "offline")
    if not token:
        return finish("pending", "not_configured")
    # The primary pipeline uses the same credential and host; honor its global
    # rate-limit/authentication cooldown as well as this module's own cooldown.
    retries = [_instant(old.get("cooldown_until")),
               _instant(result.get("stock_api_state", {}).get("cooldown_until"))]
    global_retry = max((value for value in retries if value), default=None)
    if global_retry and global_retry > now:
        state["cooldown_until"] = source["retry_after"] = global_retry.isoformat(timespec="seconds")
        return finish("cooldown")
    daily_target, size_target = _targets(now)
    if daily_target is None or size_target is None:
        return finish("pending", "unknown_calendar")
    try:
        client_cfg = {**config.get("stock_api", {}), **cfg}
        client_cfg["max_requests"] = int(_bounded(cfg.get("max_requests"), 4, 0, 4))
        client = _Client(token, client_cfg, now)
    except _Failure as exc:
        return finish("error", exc.code)
    errors = []
    stop = False

    def fetch(api, target=None, *, prior_nav=False):
        nonlocal stop
        if stop:
            return False
        cached = state["cache"].get(api, {})
        fetched = _instant(cached.get("fetched_at"))
        if prior_nav and cached.get("prior_nav_target") == target.isoformat():
            return True
        if not prior_nav and fetched and not cached.get("refresh_required"):
            if target is None and now - fetched < timedelta(days=7):
                return True
            if target and cached.get("target_date") == target.isoformat():
                return True
        endpoint = state["endpoints"].setdefault(api, {})
        retry = _instant(endpoint.get("cooldown_until"))
        if retry and retry > now:
            errors.append("cooldown")
            return False
        endpoint["last_attempt"] = stamp
        if api == "etf_basic":
            params = {"list_status": "L"}
        elif api == "fund_basic":
            params = {"market": "E", "status": "L"}
        else:
            params = {"trade_date": target.strftime("%Y%m%d")}
        try:
            with request_guard():
                rows = client.request(api, params)
            if not rows:
                raise _Failure("empty_response", 900)
            cleaned = _clean(api, rows, now, registry, token, target)
            if not cleaned:
                raise _Failure("invalid_snapshot", 900)
            if api in REGISTRIES:
                known = {x["ts_code"] for x in cached.get("rows", [])}
                if len(known) >= 100 and len(known.intersection(x["ts_code"] for x in cleaned)) < .95 * len(known):
                    raise _Failure("incomplete_catalog", 900)
            else:
                eligible = {x["ts_code"] for x in state["cache"].get("etf_basic", {}).get("rows", [])}
                if exchange and api == "fund_daily":
                    # The shared daily file arrives before the fourth request (fund_basic).
                    # Keep code-checked trades private until the corresponding listing is verified.
                    eligible.update(x["ts_code"] for x in state["cache"].get("fund_basic", {}).get("rows", []))
                    eligible.update(x["ts_code"] for x in cleaned)
                # Preserve older records for a fund absent from a partial daily publication.
                merged = {x["ts_code"]: x for x in cached.get("rows", []) if x["ts_code"] in eligible}
                for row in cleaned:
                    code = row["ts_code"]
                    if code not in eligible:
                        continue
                    prior = merged.get(code, {})
                    newest = row if row["trade_date"] >= prior.get("trade_date", "") else prior
                    if api == "etf_share_size":
                        nav = max((x for x in (prior, row) if x.get("nav")),
                                  key=lambda x: x["nav_trade_date"], default=None)
                        if nav:
                            newest = {**newest, "nav": nav["nav"], "nav_trade_date": nav["nav_trade_date"]}
                    merged[code] = newest
                cleaned = list(merged.values())
            if prior_nav:
                cached.update(rows=cleaned, prior_nav_target=target.isoformat())
            else:
                state["cache"][api] = {"fetched_at": stamp, "target_date": target.isoformat() if target else None,
                                       "rows": cleaned, "route": client.route}
            endpoint.update(status="success", last_success=stamp, cooldown_until=None)
            source["last_success"] = stamp
            return True
        except _Failure as exc:
            errors.append(exc.code)
            if exc.code == "budget_exhausted":
                stop = True
                endpoint.update(status="pending", error_code=exc.code)
                return False
            until = (now + timedelta(seconds=max(900, exc.retry_seconds))).isoformat(timespec="seconds")
            endpoint.update(status="cooldown", error_code=exc.code, cooldown_until=until)
            if exc.code in {"rate_limited", "authorization_denied", "redirect_blocked"} or exc.provider_reason in {"rate_limited", "authorization_denied"}:
                state["cooldown_until"] = source["retry_after"] = until
                stop = True
            return False
        finally:
            state["requests_this_run"] = client.count

    fetch("etf_basic", daily_target if exchange else None)
    if state["cache"].get("etf_basic", {}).get("rows"):
        fetch("fund_daily", daily_target)
        have_sizes = fetch("etf_share_size", size_target)
        if exchange:
            fetch("fund_basic", daily_target)
        if have_sizes and client.count < client.max_requests:
            prior_nav_day = previous_trading_day(size_target)
            sizes = state["cache"].get("etf_share_size", {}).get("rows", [])
            if prior_nav_day and any((row.get("nav_trade_date") or "") < prior_nav_day.strftime("%Y%m%d")
                                     for row in sizes):
                fetch("etf_share_size", prior_nav_day, prior_nav=True)
    return finish("partial" if errors and state["cache"] else "error" if errors else "success", errors[0] if errors else None)


# A name-based navigation aid for exchange-listed ETFs. A benchmark code is
# required for links to a specific site index. Sector matching stays stricter.
FUND_CATEGORIES = {
    "index": "宽基指数", "sector": "行业主题", "strategy": "风格策略",
    "overseas": "跨境市场", "bond": "债券", "commodity": "商品", "cash": "货币", "active": "主动管理", "mixed": "混合型基金",
    "reit": "REITs", "other": "其他场内基金",
}
# Check asset class before geography, so a QDII gold/commodity fund remains
# discoverable alongside domestic commodity funds. Use the actual benchmark
# for broad-index matches; industry sub-indices also contain names like 沪深300.
ASSET_PATTERNS = {
    "active": re.compile(r"主动管理|主动ETF", re.I),
    "cash": re.compile(r"货币市场|货币ETF|交易型货币|保证金|货币基金|交易货币", re.I),
    "bond": re.compile(r"债券|国债|政金债|信用债|公司债|转债|城投债|地方债|地债|政策性金融债|短融|同业存单|债ETF|科创债", re.I),
    "commodity": re.compile(r"黄金9999|黄金现货|上海金|黄金交易|黄金ETF(?!股票)|商品期货|原油期货|豆粕期货|有色金属期货|白银期货|能源化工期货", re.I),
    "overseas": re.compile(r"QDII|跨境|港股|恒生|沪港|深港|香港|中华交易服务|中概|纳斯达克|纳指|标普|道琼斯|日经|德国|巴西|法国|东南亚|沙特|美股|海外|全球", re.I),
}
BROAD_NAMES = re.compile(r"(?:中证(?:A?50|A?100|A?500|800|1000|2000|A股|全指)|科创(?:创业50|50|100|200|综指)|"
                         r"(?:深证)?创业板(?:50|综|指)|上证(?:180|380)|深证(?:50|100)|中小100|国证(?:1000|2000)|"
                         r"富时(?:中国)?A50|MSCI中国A股(?:国际通|人民币)|MSCI中国A50互联互通(?:[（(]人民币[）)])?|"
                         r"科创价格|创业200|深证创业板大盘|上证580)(?:指数)?", re.I)
STYLE_NAMES = re.compile(r"红利|价值|低波|质量|成长|等权|自由现金流|多因子|高股息|基本面|ESG|治理|股东回报", re.I)
THEME_NAMES = re.compile(r"科技|人工智能|机器人|算力|云计算|数字|大数据|新能源|创新药|芯片|半导体|消费|航空|"
                         r"卫星|金属|资源|券商|光伏|电池|电网|装备|互联网|证券|能源|材料|农业|通信|电子|软件|"
                         r"信创|制造|产业|行业|主题|医药|金融|非银|医疗|传媒|畜牧|粮食|养殖|油气|军工|电力|碳中和|中药|中医|公用|国企|央企|信息|农牧|电车|疫苗|生物|国防|集成电路|白酒|AI", re.I)


def directory_tag(row, sector_names):
    name = row.get("index_name") or ""
    text = " ".join(str(row.get(key) or "").replace("证券投资基金", "")
                    for key in ("index_name", "csname", "cname", "etf_type"))
    kind = next((kind for kind, pattern in ASSET_PATTERNS.items() if pattern.search(text)), None)
    if not kind:
        site = _index_match(row)
        if site:
            return {"type": "index", "code": site, "name": INDEX_FUNDS[site][1]}
        if BROAD_NAMES.fullmatch(name):
            kind = "index"
        elif STYLE_NAMES.search(text):
            kind = "strategy"
        else:
            match = _match(row)
            if match:
                return {"type": "sector", "code": match[0], "name": sector_names.get(match[0]) or name}
            kind = "sector" if THEME_NAMES.search(text) else "other"
    return {"type": kind, "code": row.get("index_code") or name or kind,
            "name": name or FUND_CATEGORIES[kind]}


def listed_nav_view(fund, unit_nav, today):
    """Use only a newer per-unit disclosure for the exact listed share.

    The compact unit_nav mapping stores [ISO valuation day, CNY per unit].
    Price, assets and shares keep their own observation dates.
    """
    code = fund.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ)", code):
        return fund

    def valid_day(value):
        start = str(fund.get("found_date") or fund.get("list_date") or "")
        if not isinstance(value, str) or not (start <= value <= today):
            return False
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False

    def positive(value):
        return type(value) in (int, float) and 0 < value < 1e16

    nav, nd = fund.get("nav"), fund.get("nav_date")
    if not (positive(nav) and valid_day(nd)):
        nav = nd = None
    observed = unit_nav.get(code)
    if isinstance(observed, (tuple, list)) and len(observed) == 2:
        day, value = observed
        if positive(value) and valid_day(day) and (not nd or day > nd):
            nav, nd = value, day
    price, pd = fund.get("price"), fund.get("price_date")
    premium = None
    if nav and nd == pd and pd >= (fund.get("list_date") or "") and fund.get("price_kind") == "daily_close" and positive(price):
        value = close_premium(price, nav)
        if value is not None:
            premium = round(value, 6)
    return {**fund, "nav": nav, "nav_date": nd, "premium_pct": premium}


def build_funds_snapshot(dashboard, now=None, *, listed_unit_nav=None):
    """Join the complete listed catalog to quotes, disclosures and detail-page links."""
    now = _instant(now) if now is not None else shanghai_now()
    today = now.date().isoformat()
    units = listed_unit_nav or {}
    rows = {}
    sector_names = {row.get("id") or row.get("index_code"): row.get("name")
                    for row in dashboard.get("sectors", []) if isinstance(row, dict)}
    index_names = {row.get("id"): row.get("name")
                   for row in dashboard.get("market", []) if isinstance(row, dict)}

    def add(fund, kind, code, name):
        key = fund.get("code")
        if not isinstance(key, str) or not key:
            return
        item = rows.setdefault(key, copy.deepcopy(listed_nav_view(fund, units, today)))
        tags = item.setdefault("tags", [])
        tag = {"type": kind, "code": code, "name": name or code}
        if tag not in tags:
            tags.append(tag)

    for code, sector in ((row.get("id") or row.get("index_code"), row)
                         for row in dashboard.get("sectors", []) if isinstance(row, dict)):
        for fund in sector.get("funds", []):
            add(fund, "sector", code, sector_names.get(code))
    for code, funds in dashboard.get("index_funds", {}).items():
        label = index_names.get(code) or INDEX_FUNDS.get(code, (None, code))[1]
        for fund in funds:
            add(fund, "index", code, label)

    cache = dashboard.get("fund_state", {}).get("cache", {})
    daily = {row["ts_code"]: row for row in cache.get("fund_daily", {}).get("rows", [])}
    sizes = {row["ts_code"]: row for row in cache.get("etf_share_size", {}).get("rows", [])}
    catalog = cache.get("etf_basic", {}).get("rows", [])
    target = _targets(now)[0]
    registry = _registry()
    for row in _with_founding_date(catalog, cache):
        code = row["ts_code"]
        tag = directory_tag(row, sector_names)
        if code in rows:
            # Preserve the verified shortlist's evidence and sector/index links.
            continue
        manager = registry.get(row.get("mgr_name"), {})
        basis = f"跟踪基准为{row['index_name']}。" if row.get("index_name") else "接口暂未披露跟踪基准。"
        fund = fund_item(row, daily.get(code, {}), sizes.get(code, {}), manager, basis, "listed_etf", target)
        add(fund, tag["type"], tag["code"], tag["name"])

    # The ETF registry supplies benchmark identifiers. Other exchange entries
    # have no comparable benchmark disclosure and do not enter ETF shortlists.
    for raw in cache.get("fund_basic", {}).get("rows", []):
        code = raw["ts_code"]
        if code in rows or raw.get("market") != "E" or raw.get("status") != "L":
            continue
        day = today.replace("-", "")
        if not raw.get("list_date") or raw["list_date"] > day or (raw.get("delist_date") or "99999999") <= day:
            continue
        product = raw.get("fund_type") or "场内基金"
        kind = {"reits":"reit", "reit":"reit", "混合型":"mixed", "债券型":"bond", "货币市场型":"cash"}.get(
            product.casefold(), "other")
        basic = {"ts_code":code, "csname":raw["name"], "mgr_name":raw.get("management"),
                 "index_code":None, "index_name":None, "list_date":raw["list_date"], "found_date":raw.get("found_date")}
        item = fund_item(basic, daily.get(code, {}), {}, registry.get(basic["mgr_name"], {}),
                         f"场内基金名录分类为{product}。", "listed_fund", target)
        item.update(source_url=DOCS["fund_basic"], fund_type=product, data_sources={"price":DOCS["fund_daily"]})
        add(item, kind, kind, FUND_CATEGORIES[kind])

    ranked = sorted(rows.values(), key=lambda x: (x.get("aum_cny") or 0, x.get("turnover_cny") or 0, x.get("code", "")), reverse=True)
    return {
        "schema_version": 1,
        "generated_at": now.isoformat(timespec="seconds"),
        "source": "sxdata_fund_api",
        "provider": "stock_api",
        "endpoint": PRIMARY_ENDPOINT if cache.get("etf_basic", {}).get("route") == "primary" else ENDPOINT,
        "fund_summary": dashboard.get("fund_summary", {}),
        "categories": FUND_CATEGORIES,
        "routes": {api: values.get("route", "backup") for api, values in cache.items()},
        "catalog_as_of": cache.get("etf_basic", {}).get("fetched_at"),
        "registry_dates": {k: v.get("fetched_at") for k,v in cache.items() if k in REGISTRIES},
        "notes": [
            "场内净值取同一上市份额的最新披露值，规模与份额保留各自的披露日期。",
            "行情为场内收盘价与当日涨跌幅；净值、规模、份额为最新披露日，日期可能与行情不同。",
            "溢折率仅在价格与净值日期一致时按（价格÷单位净值−1）计算，日期不一致时留空。",
            "分类依据基金名称、跟踪基准及投资通道。按名称关联的申万行业仅用于检索，实际持仓以基金定期报告为准。",
            "规模单位换算为人民币元，成交额由接口千元字段换算为元；单位净值高低不代表估值贵贱。",
            "仅供站内数据整理，不构成投资建议。",
        ],
        "indices": [{"code": code, "name": index_names.get(code) or INDEX_FUNDS.get(code, (None, code))[1],
                     "funds": [listed_nav_view(f, units, today) for f in funds]}
                    for code, funds in dashboard.get("index_funds", {}).items()],
        "sectors": [{"code": row.get("id") or row.get("index_code"), "name": row.get("name"),
                     "funds": [listed_nav_view(f, units, today) for f in row["funds"]]} for row in dashboard.get("sectors", [])
                    if isinstance(row, dict) and row.get("funds")],
        "funds": ranked,
    }
