"""Dated cross-sections for comparing the same valuation definition over time."""
from __future__ import annotations

import argparse
from calendar import monthrange
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from html import unescape
import json
import re
from pathlib import Path
import sqlite3
import statistics
import unicodedata
from urllib.request import Request, urlopen

from pipeline.calendar import previous_trading_day, shanghai_now
from pipeline.stock_api import FIELDS, _Failure
from global_indices import INDICES as INTERNATIONAL
import valuation_liquidity as liquidity
import valuation_hongkong as hongkong
import hsi_daily_pe
import valuation_hk_monthly as hk_monthly
import valuation_international as international
import valuation_index_members as index_members
from relay_common import STATE, relay_client
from relay_quotes import publish
from research_valuation import APIS, DEFINITIONS, KEYS, constituent_metrics, normalized_rows, read_packet

DOCS = {"stock": "https://tushare.pro/document/2?doc_id=32", "index": "https://tushare.pro/document/2?doc_id=128",
        "sector": "https://tushare.pro/document/2?doc_id=327"}
MIN_RECEIPT = {"stock": 4000, "sector": 25, "index": 4}
OUTPUT = STATE / "quote-output/valuation-history"
CACHE = STATE / "asset-research/valuation-history"
NATIVE_NAMES = {"000005.SH": "上证商业指数", "000006.SH": "上证地产指数", "000016.SH": "上证50",
                "000852.SH": "中证1000", "399005.SZ": "中小100", "399016.SZ": "深证创新",
                "399300.SZ": "沪深300", "399673.SZ": "创业板50", "399905.SZ": "中证500"}
ASSET_CODE = re.compile(r"(?:[0-9]{5,6}R?\.(?:SH|SZ|BJ|SI|TI|HK|NQ))\Z")
HISTORY_METHOD = "图表显示可核实的日度与月末样本。历史分位比较最近13个已结束月份的有效月末值，相同值计半。"



def month_ends(latest, count=13):
    """Completed calendar months, including last session if it is a month-end."""
    end = latest.replace(day=monthrange(latest.year, latest.month)[1])
    session = previous_trading_day(end, include_today=True)
    if not session or session > latest:
        end = latest.replace(day=1) - timedelta(days=1)
    dates = set()
    for _ in range(count):
        session = previous_trading_day(end, include_today=True)
        if session:
            dates.add(session.isoformat())
        end = end.replace(day=1) - timedelta(days=1)
    return sorted(dates)


def primary_request(api, params):
    with relay_client("", timeout=30) as client:
        return client.request_primary(api, params, bulk=True)


def collect_sections(cache, quote_output, now, *, request=None, limit=60):
    cache.mkdir(parents=True, exist_ok=True)
    target = previous_trading_day(now.date(), include_today=now.time() >= time(17,10))
    if not target:
        raise RuntimeError("无已核实的最近 A 股交易日")
    target = target.isoformat()
    dates = set(month_ends(date.fromisoformat(target)))
    dates.add(target)
    for kind in APIS:
        # The live snapshot is the preferred full-market date and can arrive later for SW.
        live = read_packet(quote_output / f"valuation-{kind}.json")
        day = live.get("trade_date", "")
        if day and day <= target and len(live.get("items") or {}) >= MIN_RECEIPT[kind]:
            publish(cache / f"{kind}-{day}.json", live)
    request = request or primary_request
    for day in sorted(dates, reverse=True):
        for kind, (api, fields) in APIS.items():
            f = cache / f"{kind}-{day}.json"
            if f.is_file() or limit <= 0:
                continue
            FIELDS[api] = ",".join(("ts_code","trade_date",*fields))
            limit -= 1
            try:
                rows = request(api, {"trade_date":day.replace("-","")})
                values = normalized_rows(kind, rows, day)
                if len(values) < MIN_RECEIPT[kind]:
                    print(kind, day, "incomplete",len(values),flush=True)
                    continue
                publish(f, {"trade_date":day,"items":values})
                print(kind, day, len(values), flush=True)
            except _Failure as error:
                print(kind, day, error.code, flush=True)
                if error.code in {"rate_limited","upstream_cooldown"}:
                    return dates
    return dates


def read_sections(cache, kind, target):
    candidates = {}
    for path in cache.glob(f"{kind}-????-??-??.json"):
        day = path.stem[len(kind) + 1:]
        if day <= target:
            candidates[day] = path
    if not candidates:
        raise RuntimeError(f"缺少经核实的 {kind} 估值横截面")
    latest = max(candidates)
    # Retain previously captured daily closes and the longer monthly archive.
    monthly = month_ends(date.fromisoformat(latest), 36)
    periods = ({d for d in candidates if not monthly or d >= monthly[0]} if kind == "index"
               else set(monthly) | recent_sessions(latest))
    snapshots = {}
    for day in sorted(periods.intersection(candidates)):
        packet = read_packet(candidates[day])
        if packet.get("trade_date") == day and len(packet.get("items") or {}) >= MIN_RECEIPT[kind]:
            snapshots[day] = packet
        else:
            raise ValueError(f"{kind} {day} 横截面损坏，保留已发布数据")
    return snapshots


def recent_sessions(latest, count=25):
    day = date.fromisoformat(latest)
    dates = set()
    for _ in range(count):
        if not day:
            break
        dates.add(day.isoformat())
        day = previous_trading_day(day)
    return dates


@lru_cache(maxsize=16)
def comparison_days(latest):
    return frozenset(month_ends(date.fromisoformat(latest)))


def historical_metric(key, points, latest, basis, *, reason=None, comparisons=None):
    """Keep missing latest observations missing regardless of earlier values."""
    label, unit, formula, meaning = DEFINITIONS[key]
    value = points[-1]["value"] if points and points[-1]["date"] == latest else None
    prior = [p["value"] for p in points if p["date"] < latest and (comparisons is None or p["date"] in comparisons)]
    positive_only = key in ("pb","pe","pe_ttm")
    if positive_only:
        eligible = [v for v in prior if v > 0]
    else:
        eligible = prior
    rank = None
    comparable = value is not None and (not positive_only or value > 0)
    if comparable and len(eligible) >= 3:
        rank = round(100 * (sum(v < value for v in eligible) + .5 * sum(v == value for v in eligible)) / len(eligible), 2)
    if key == "pb":
        basis += "。净资产为负时列出原值，历史分位仅比较正净资产样本"
    elif positive_only and any(p["value"]<=0 for p in points):
        basis += "。保留披露的非正市盈率，分位仅比较正值"
    return {"key":key, "label":label, "unit":unit, "formula":formula.replace("；","。"), "description":meaning, "basis":basis,
            "value":value, "as_of":latest, "percentile":rank, "count":len(points),
            "comparison_count":len(eligible), "start_date":points[0]["date"] if points else None,
            "end_date":points[-1]["date"] if points else None, "points":points,
            "minimum": min(eligible, default=None), "median":statistics.median(eligible) if eligible else None,
            "maximum":max(eligible, default=None), "missing_reason":reason if value is None else None}


def native_metrics(kind, code, snapshots, archive=None):
    latest = max(snapshots)
    comparisons = comparison_days(latest)
    dated = {d:v for d,v in (archive or {}).items() if d <= latest}
    for day, packet in snapshots.items():
        if code in packet["items"]:
            dated[day] = packet["items"][code]
    dated_items = sorted(dated.items())
    keys = [k for k in KEYS[kind] if k != "turnover_rate"]
    metrics = []
    for key in keys:
        points = []
        for day, values in dated_items:
            v = values.get(key)
            if v is not None:
                points.append({"date":day, "value":v})
        basis = f"{APIS[kind][0]} 收盘数据"
        if key == "pe" and kind == "sector":
            basis += "。申万行业市盈率，数据源未标明滚动口径"
        reason = "当日未披露有效值"
        if key == "pe_ttm":
            reason += "，亏损或零利润时通常留空"
        metrics.append(historical_metric(key, points, latest, basis, reason=reason, comparisons=comparisons))
    return metrics


def board_metrics(snapshots, roster):
    series = defaultdict(list)
    latest = max(snapshots)
    for day, packet in snapshots.items():
        rows = constituent_metrics(packet, day, roster)
        for row in rows:
            if row["value"] is not None:
                series[row["key"]].append({"date":day, "value":round(row["value"], 6), "sample_count":row["sample_count"]})
    metrics = []
    for row in rows:
        key = row["key"]
        metric = historical_metric(key, series[key], latest, "按本次已核验的同一份成分名单回看历史收盘，历史成分调整未还原",
                                   reason=row["missing_reason"], comparisons=comparison_days(latest))
        for field in ("sample_count","total_count","coverage_pct","required_samples","membership_as_of","known_cap_coverage_pct"):
            if field in row:
                metric[field] = row[field]
        if key in {"sample_dv_ttm","partial_dv_ttm"} and row.get("total_count"):
            metric["basis"] += f"。本期有股息率的成分 {row['sample_count']}/{row['total_count']} 只"
            if "known_cap_coverage_pct" in row:
                metric["basis"] += f"，占已知成分市值的 {row['known_cap_coverage_pct']:.1f}%"
        if key == "partial_dv_ttm":
            metric["basis"] += "。较多成分未披露，该样本值可能偏离板块整体。"
            metric["cross_section_comparable"] = False
        metric["source_url"] = DOCS["stock"]
        metric["membership_checked_at"] = roster.get("checked_at")
        metrics.append(metric)
    return metrics


def registry(database):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=8)) as db:
        assets = {kind:{} for kind in APIS}
        for kind, code, name in db.execute("select kind,code,name from assets"):
            if kind in assets and ASSET_CODE.fullmatch(code):
                assets[kind][code] = name or code
        return assets


B_SHARE_URLS = {
    "SH": "https://query.sse.com.cn/sseQuery/commonQuery.do?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L&STOCK_TYPE=2&isPagination=true&pageHelp.pageSize=100&pageHelp.pageNo=1",
    "SZ": "https://www.szse.cn/api/report/ShowReport/data?SHOWTYPE=JSON&CATALOGID=1110&TABKEY=tab2",
}


def stock_class(code):
    if re.fullmatch(r"(?:20[01]\d{3}\.SZ|900\d{3}\.SH)",code):
        return "B股"
    if re.fullmatch(r"689\d{3}\.SH",code):
        return "境内存托凭证"
    if re.fullmatch(r"(?:(?:600|601|603|605|688)\d{3}\.SH|(?:000|001|002|003|300|301|302)\d{3}\.SZ|(?:43|83|87|92)\d{4}\.BJ)",code):
        return "A股"
    if code.endswith(".HK"):
        return "港股"
    return "全国股转系统" if code.endswith(".NQ") else "证券类别待核实"


def refresh_b_names(cache, today):
    path = cache / "b-share-names.json"
    old = read_packet(path)
    if old.get("checked_on","")[:7] == today[:7]:
        return
    def read(url, origin):
        with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":origin}),timeout=12) as response:
            raw = response.read(2_000_001)
        if len(raw)>2_000_000:
            raise ValueError("oversized directory")
        return json.loads(raw)
    names = dict(old.get("items",{}))
    checks = 0
    try:
        packet = read(B_SHARE_URLS["SH"],"https://www.sse.com.cn/")
        for row in packet["result"]:
            code = str(row.get("B_STOCK_CODE",""))+".SH"
            if stock_class(code)=="B股" and row.get("SEC_NAME_CN"):
                names[code]=row["SEC_NAME_CN"]
        checks += int(bool(packet["result"]))
    except Exception as err:
        print("B-share directory SH",type(err).__name__,flush=True)
    try:
        for page in range(1,8):
            packet = read(B_SHARE_URLS["SZ"]+f"&PAGENO={page}","https://www.szse.cn/")
            table = next(x for x in packet if x.get("metadata",{}).get("tabkey")=="tab2")
            meta = table["metadata"]
            if int(meta["pageno"])!=page:
                break
            for row in table["data"]:
                code = str(row.get("bgdm",""))+".SZ"
                if stock_class(code)=="B股" and row.get("bgjc"):
                    names[code]=unescape(re.sub(r"<[^>]+>","",row["bgjc"])).strip()
            if page>=int(meta["pagecount"]):
                checks+=1
                break
    except Exception as err:
        print("B-share directory SZ",type(err).__name__,flush=True)
    if names:
        publish(path,{"items":names,"checked_on":today if checks==2 else old.get("checked_on","")})


def classification(kind, code):
    if code in INTERNATIONAL:
        return "港股指数" if INTERNATIONAL[code][1] == "HK" else "美股指数"
    if kind == "index":
        return "A股指数"
    if kind == "stock":
        return stock_class(code)
    if code.endswith(".SI"):
        return "申万行业"
    return "同花顺板块" if code.endswith(".TI") else "交易所指数板块"


def export_public(path, packet):
    publish(path, packet)
    # Files here are explicitly published for the read-only web server.
    if path.stat().st_mode & 0o777 != 0o644:
        path.chmod(0o644)


def render(cache, output, quotes, database, target, generated_at, *, only=None, only_code=None):
    stock = read_sections(cache, "stock", target)
    indices = read_sections(cache, "index", target)
    sw = read_sections(cache, "sector", target)
    # B-share market cap/earnings denominators may use different trading currencies.
    cny_stock = {day:{**packet, "items":{c:r for c,r in packet["items"].items() if stock_class(c) in {"A股","境内存托凭证"}}}
                 for day,packet in stock.items()} if only in (None,"sector") else {}
    market_fields = liquidity.read_latest(cache, quotes)
    hk = read_packet(cache / "hk-disclosures.json")
    if only == "index" and only_code:
        # The archive worker only republishes a known index. Reuse its published
        # name without opening the live registry and its SQLite WAL files.
        saved = read_packet(output / "index" / f"{only_code}.json")
        assets = {kind:{} for kind in APIS}
        assets["index"][only_code] = saved.get("name") or only_code
    else:
        assets = registry(database)
    for code,row in hk.get("stock",{}).items():
        if code in assets["stock"] and assets["stock"][code] == code and row.get("name"):
            assets["stock"][code] = row["name"]
    assets["index"].update(NATIVE_NAMES)
    assets["index"].update({k:v[0] for k,v in INTERNATIONAL.items()})
    for kind, sessions in (("stock",stock),("index",indices)):
        for packet in sessions.values():
            for code in packet["items"]:
                assets[kind].setdefault(code, code)
    names = read_packet(cache / "b-share-names.json").get("items",{})
    # Issuer annual report for the historical Shenzhen B-share not present in every current directory.
    names.setdefault("200581.SZ","苏威孚B")
    # SZSE 2026-103: final exchange name before voluntary delisting.
    names.setdefault("200016.SZ","*ST康佳B（已退市）")
    for code in assets["stock"].keys() & names.keys():
        assets["stock"][code] = unicodedata.normalize("NFKC",names[code])
    catalog = []
    liquid_catalog = {}
    for kind in ("stock", "index", "sector"):
        if only and kind != only:
            continue
        for code, name in sorted(assets[kind].items()):
            if only_code and code != only_code:
                continue
            reason, source = None, DOCS[kind]
            fields = market_fields[kind].get(code,{})
            roster = None
            taxonomy = classification(kind,code)
            if kind=="stock" and taxonomy=="证券类别待核实":
                continue
            points = international.series(cache,code) if code in international.URLS else []
            yield_points = international.series(cache,code,"yields") if code in international.URLS else []
            if code == "HSI":
                through = international.last_completed("HK",datetime.fromisoformat(generated_at)).date().isoformat()
                prices = hsi_daily_pe.closes(database.parent.parent)
                points = hsi_daily_pe.observations(cache,points,hk,prices,through)
            if code in international.URLS and (points or yield_points):
                basis, source = international.BASIS[code], international.URLS[code]
                metrics = []
                if points:
                    if code == "HSI":
                        source = points[-1].get("source_url",source)
                        basis = hsi_daily_pe.METHOD
                    m = historical_metric("pe",points,points[-1]["date"],basis,
                                          comparisons=international.comparison_dates(points))
                    if code == "HSI":
                        m["estimates"] = hsi_daily_pe.estimates(points,prices,through)
                    metrics.append(m)
                if code == "HSI":
                    yield_points = hsi_daily_pe.dividends(cache,yield_points,hk,prices,through)
                if yield_points:
                    if code == "IXIC":
                        method = "富达估值特征表的 NASDAQ Composite 基准 · Dividend Yield"
                    elif code in {"SPX","DJI"}:
                        method = "道富披露的指数成分预示年化股息率，按指数权重加权"
                    else:
                        method = "恒生指数公司披露的指数股息率"
                    if code == "HSI":
                        method = hsi_daily_pe.YIELD_METHOD
                    m = historical_metric("disclosed_yield",yield_points,yield_points[-1]["date"],method,
                                          comparisons=international.comparison_dates(yield_points))
                    if code == "HSI":
                        m["estimates"] = hsi_daily_pe.estimates(yield_points,prices,through,dividend=True)
                    m["source_url"] = (yield_points[-1].get("source_url") or hk.get("hsi_pe_source")
                                       or hk_monthly.LISTING) if code=="HSI" else international.URLS[code]
                    metrics.append(m)
                day = max(m["as_of"] for m in metrics)
            elif code in INTERNATIONAL or (kind == "stock" and code.endswith((".HK",".NQ"))):
                metrics, day = [], None
                reason = "当前数据源未覆盖该标的同口径估值"
            elif kind == "stock":
                metrics, day = native_metrics(kind, code, stock), max(stock)
                if taxonomy=="B股":
                    metrics = [m for m in metrics if m["key"]!="market_cap"]
                    fields = {k:v for k,v in fields.items() if k not in {"float_mv","amount"}}
                elif taxonomy=="境内存托凭证":
                    fields = {k:({**v,"unit":"份"} if k in {"volume","float_shares"} else v) for k,v in fields.items()}
            elif kind == "index" or code in indices[max(indices)]["items"]:
                archive = read_packet(cache / "index-daily" / f"{code}.json")
                metrics = native_metrics("index", code, indices, archive.get("items") if archive.get("code") == code else None)
                day, source = max(indices), DOCS["index"]
            elif code.endswith(".SI"):
                metrics, day = native_metrics("sector", code, sw), max(sw)
            else:
                roster = read_packet(quotes / "sector-members" / f"{code}.json")
                if roster.get("code") != code or roster.get("status") != "ready" or not roster.get("members"):
                    metrics, day, reason = [], None, "尚无经过核验的完整成分名单"
                else:
                    metrics, day = board_metrics(cny_stock, roster), max(stock)
                source = DOCS["stock"]
            if kind == "sector":
                if code.endswith((".SH",".SZ")) and market_fields["index"].get(code):
                    fields = {**market_fields["index"][code], **fields}
                if roster is None:
                    roster = read_packet(quotes / "sector-members" / f"{code}.json")
                    if roster.get("status") == "ready" and roster.get("code") == code:
                        extra = board_metrics(cny_stock, roster)
                        metrics.extend(m for m in extra if m["key"] in {"sample_dv_ttm","partial_dv_ttm"} or
                                       (m["key"] == "sample_pe_ttm" and not any(p["key"] in {"pe","pe_ttm"} and p["value"] is not None for p in metrics)))
                fields = liquidity.board_fields(fields, market_fields["stock"], roster)
            if kind == "index" and code not in INTERNATIONAL:
                from index_activity import attach as activity_fields
                fields = activity_fields(cache,code,fields,target)
                observed = index_members.points(cache,code,stock)
                latest = max(stock)
                basis = "按最近已披露的指数权重，加权同日有效个股近12个月股息率；要求覆盖至少70%指数权重。"
                if observed and observed[-1]["date"] == latest:
                    point = observed[-1]
                    basis += f"权重日期 {point['membership_as_of']}，覆盖 {point['sample_count']}/{point['total_count']} 只、{point['weight_coverage_pct']:g}% 权重。"
                metric = historical_metric("weighted_dv_ttm",observed,latest,basis,reason="尚无近期完整权重或有效股息率覆盖不足70%",
                                           comparisons=comparison_days(latest))
                metric["source_url"] = index_members.DOC
                metrics.append(metric)
            if kind in {"stock","index"} and code not in INTERNATIONAL:
                snapshot = stock if kind == "stock" else indices
                current = snapshot[max(snapshot)]["items"].get(code,{})
                if "turnover_rate" in current and fields.get("turnover_rate",{}).get("as_of","") < max(snapshot):
                    fields = {**fields, "turnover_rate":liquidity.field_value("turnover_rate",current["turnover_rate"],max(snapshot),APIS[kind][0])}
            if not reason and not any(m["value"] is not None for m in metrics):
                reason = next((m["missing_reason"] for m in metrics if m["missing_reason"]), "尚无对应估值")
            summary = {"kind":kind, "code":code, "name":name, "taxonomy":taxonomy, "as_of":day}
            payload = {"schema_version":1, **summary, "sampling":HISTORY_METHOD, "source_url":source if metrics else None,
                       "metrics":metrics, "liquidity":fields, "missing_reason":reason}
            if code in INTERNATIONAL and not fields:
                payload["liquidity_missing_reason"] = "主数据源尚无可核实单位和指数成分归属的成交或流通数据"
            if code == "HSI":
                payload["sampling"] = hsi_daily_pe.SAMPLING
            elif code in international.DAILY:
                payload["sampling"] = "按实际披露日绘制。分位仅比较此前最多13个月各自最后一笔披露值，同值计半。"
            elif code in INTERNATIONAL:
                payload["sampling"] = "取各月最后一期已核实披露值。分位比较此前最近13期，同值计半。"
            export_public(output / kind / f"{code}.json", payload)
            lookup = {m["key"]:{k:m[k] for k in ("value","percentile","as_of","count","comparison_count")}
                      for m in metrics if m["count"] > 0}
            for m in metrics:
                if m["key"] in {"sample_dv_ttm","partial_dv_ttm"} and m["key"] in lookup:
                    lookup[m["key"]].update({k:m[k] for k in ("sample_count","total_count","known_cap_coverage_pct","cross_section_comparable") if k in m})
            catalog.append({**summary, "metrics":lookup})
            compact = {key:{f:values[f] for f in ("value","unit","as_of","label","sample_count","total_count")
                            if f in values and (f != "label" or "sample_count" in values)} for key,values in fields.items()
                       if key in {"volume","amount","float_shares"}}
            if compact:
                liquid_catalog[f"{kind}:{code}"] = compact
        print("rendered",kind,len(assets[kind]),flush=True)
    if not only:
        export_public(output / "liquidity.json", {"schema_version":1,"generated_at":generated_at,"items":liquid_catalog})
        export_public(output / "catalog.json", {"schema_version":1,"generated_at":generated_at,"items":catalog})
    return catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--quotes", type=Path, default=STATE / "quote-output")
    parser.add_argument("--database", type=Path, default=STATE / "asset-research/research.sqlite3")
    parser.add_argument("--from-cache", action="store_true")
    parser.add_argument("--only", choices=tuple(APIS))
    args = parser.parse_args()
    now = shanghai_now()
    target = previous_trading_day(now.date(), include_today=now.time() >= time(17,10))
    if not target:
        raise RuntimeError("当前年份的交易日历尚未确认")
    if not args.from_cache:
        args.cache.mkdir(parents=True, exist_ok=True)
        refresh_b_names(args.cache, now.date().isoformat())
        international.collect(args.cache, now.date().isoformat(), now=now)
        hk_monthly.collect(args.cache,args.database.parent.parent,now.date().isoformat(),international.fetch)
        hongkong.collect(args.cache, now.date().isoformat(), registry(args.database)["stock"])
        try:
            through = international.last_completed("HK",now).date().isoformat()
            hsi_daily_pe.collect(args.cache,through,include_yields=True)
        except Exception as exc:
            print("HSI archive retry at next run",type(exc).__name__,flush=True)
        liquidity.collect(args.cache, target.isoformat(), primary_request)
        liquidity.collect_hk_currencies(args.cache, target.isoformat(), primary_request)
        collect_sections(args.cache, args.quotes, now)
        index_members.collect(args.cache, target.isoformat(), primary_request)
    render(args.cache, args.output, args.quotes, args.database, target.isoformat(), now.isoformat(timespec="seconds"), only=args.only)
    if not args.from_cache and not args.only and args.cache == CACHE and args.output == OUTPUT:
        # The compact board is independent of quote requests and can be retried
        # after a partial archive update without disturbing the previous board.
        try:
            import index_percentiles
            index_percentiles.refresh(STATE)
        except Exception as exc:
            print("index percentiles deferred", type(exc).__name__, flush=True)
        # This reverse lookup is independent of prices and of the cash ledger.
        try:
            import equity_industries
            equity_industries.refresh(STATE)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            print("industry lookup deferred", type(exc).__name__, flush=True)
        # The main valuation tables are already public. An unavailable disclosure
        # service must leave both them and the last good cash ledger intact.
        try:
            import distribution_maintenance
            distribution_maintenance.refresh(STATE, shanghai_now())
        except Exception as exc:
            print("cash distributions deferred", type(exc).__name__, flush=True)


if __name__ == "__main__":
    main()
