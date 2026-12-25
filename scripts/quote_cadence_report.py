"""Read-only audit of archived quote publication timing, optionally with batch and attempt traces."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date, datetime
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "deploy/tencent-preview")]
from pipeline.calendar import SHANGHAI, is_trading_day, previous_trading_day
from quote_cadence import Cadence, MAX_SIZE, WINDOWS, day_part, quantile, window_key


NAMES = {"indices":"指数", "industry":"行业", "sector":"板块", "core":"核心股票",
         "universe":"全量股票", "estimated":"申万估算", "ths":"同花顺成分等权", "etf":"全部 ETF",
         "etf_active":"ETF 成交额达 1 亿", "etf_other":"ETF 成交额不足 1 亿",
         "etf_zero":"ETF 累计零成交", "etf_unknown":"ETF 金额不可比"}
PERIODS = {"day":"全天", "opening":"09:30–10:00", "late_morning":"10:00–11:30",
           "early_afternoon":"13:00–14:30", "closing":"14:30–15:00",
           "morning":"整个上午", "afternoon":"整个下午"}
FIELDS = ("from_at", "last_at", "updates", "pairs", "within60", "over60", "median", "p95",
          "lag90", "repeated", "regressed", "carried")
APIS = ("rt_idx_k", "rt_k", "rt_etf_k")
RESULTS = ("ok", "empty", "timeout", "limited", "invalid", "other")


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def read_session(path):
    """Project only allowlisted summary fields. Ignore IDs and any unrelated metadata."""
    if not 0 < path.stat().st_size <= MAX_SIZE:
        raise ValueError("文件大小异常 " + path.name)
    saved = json.loads(path.read_bytes())
    if not isinstance(saved, dict) or saved.get("schema") != 1:
        raise ValueError("不支持的汇总版本 " + path.name)
    if saved.get("kind") == "quote-cadence-day":
        data, source = saved, "archive"
    else:
        data, source = Cadence(path).summary(), "checkpoint"
    if not data:
        raise ValueError("没有可用的报价记录 " + path.name)
    day = date.fromisoformat(data["day"])
    if is_trading_day(day) is not True:
        raise ValueError("非交易日或日历尚未覆盖 " + day.isoformat())
    legacy = data.get("windows") is None
    if legacy:
        views = {"day":data["groups"], **data.get("periods", {})}
    else:
        views = data["windows"]
        if set(views) != {"day", *WINDOWS}:
            raise ValueError("四个时段不完整 " + path.name)
    result = {}
    for key in PERIODS:
        if key not in views:
            continue
        rows = result[key] = []
        for row in views[key]:
            if row["group"] not in NAMES or any(row.get(k) is not None and not numeric(row[k]) for k in FIELDS):
                raise ValueError("无效的汇总行 " + path.name)
            rows.append({"group":row["group"], **{k:row.get(k) for k in FIELDS}})
    return dict(day=day.isoformat(), source=source, window_partial=legacy, views=result)


def sessions(path, days=3, through=None):
    if path.is_file():
        return [read_session(path)]
    if not path.is_dir() or days < 1:
        raise ValueError("请指定有效目录及正数交易日数")
    root = path / "quote-cadence" if (path / "quote-cadence").is_dir() else path
    archives = {p.stem:p for p in root.glob("????-??-??.json")}
    current = path / "quote-histograms.json"
    latest = read_session(current) if current.is_file() else None
    if not archives and not latest:
        raise ValueError("目录内没有按日归档或当日检查点")
    end = through or date.fromisoformat(max([*archives, latest["day"] if latest else ""]))
    if is_trading_day(end) is False:
        end = previous_trading_day(end)
    result = []
    for _ in range(days):
        if not end or is_trading_day(end) is not True:
            raise ValueError("请求日期超出已核验的交易日历")
        day = end.isoformat()
        if day in archives:
            packet = read_session(archives[day])
            if packet["day"] != day:
                raise ValueError("归档日期与文件名不一致 " + day)
        elif latest and latest["day"] == day:
            packet = latest
        else:
            packet = dict(day=day, source="missing", window_partial=True, views={})
        result.append(packet)
        end = previous_trading_day(end)
    return result[::-1]


def time_ms(value):
    if not isinstance(value, str):
        return None
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("批次时间缺少时区")
    return round(t.timestamp() * 1000)


def timing(values):
    return dict(n=sum(values.values()), median_ms=quantile(values, .5), p95_ms=quantile(values, .95))


def traces(path, kind, selected):
    """Group batch work and actual HTTP attempts independently, using their own start time."""
    raw = json.loads(path.read_bytes())
    batch = kind == "batches"
    records = raw if isinstance(raw, list) else raw["preview-relay" if batch else "quotes"]
    counts = defaultdict(Counter)
    times = defaultdict(lambda: defaultdict(Counter))
    for item in records:
        if batch:
            start = time_ms(item["started_at"]) / 1000
            api, route = item["api"], ""
            if item["event"] not in ("quote_batch", "request_deferred", "source_failure"):
                continue
        else:
            start, api, route, result, duration = item
            if route not in ("primary", "backup") or result not in RESULTS:
                continue
        local = datetime.fromtimestamp(start, SHANGHAI)
        day = local.date().isoformat()
        if day not in selected or not day_part(local) or api not in APIS:
            continue
        for key in ("day", window_key(local)):
            group = (day, key, api, route)
            c, t = counts[group], times[group]
            c["n"] += 1
            if not batch:
                c[result] += 1
                if numeric(duration):
                    t["duration"][duration] += 1
                continue
            c[item["event"]] += 1
            c["stale"] += int(item.get("status") == "stale")
            if numeric(item.get("wait_ms")):
                t["wait"][item["wait_ms"]] += 1
            if item.get("route") in ("primary", "backup") and numeric(item.get("request_ms")):
                t["request"][item["request_ms"]] += 1
            collected, published = time_ms(item.get("collected_at")), time_ms(item.get("published_at"))
            if collected is not None and published is not None and published >= collected:
                t["publish"][published-collected] += 1
    views = {day:{name:[] for name in ("day", *WINDOWS)} for day in selected}
    for day, key, api, route in sorted(counts):
        group = (day, key, api, route)
        c, t = counts[group], times[group]
        if batch:
            row = dict(api=api, events=c["n"], returned=c["quote_batch"], deferred=c["request_deferred"],
                       failure=c["source_failure"], stale=c["stale"], wait=timing(t["wait"]),
                       request=timing(t["request"]), publish=timing(t["publish"]))
        else:
            row = dict(api=api, route=route, requests=c["n"], duration=timing(t["duration"]),
                       **{name:c[name] for name in RESULTS})
        views[day][key].append(row)
    return views


def report(path, days=3, through=None, batches=None, attempts=None):
    records = sessions(path, days, through)
    for kind, source in (("batches", batches), ("attempts", attempts)):
        if source:
            views = traces(source, kind, {r["day"] for r in records})
            for r in records:
                r[kind] = views[r["day"]]
    return dict(schema=1, days=records)


def markdown(data):
    def table(header, views, columns):
        yield "| 时段 | " + header + " |"
        yield "|" + "---|" * (header.count("|") + 2)
        for period, rows in views.items():
            for row in rows:
                values = [PERIODS[period], *columns(row)]
                yield "| " + " | ".join("—" if v is None else str(v) for v in values) + " |"
        yield ""

    def publication(row):
        yield NAMES[row["group"]]
        yield from (row[k] for k in ("updates","pairs","median","p95"))
        yield f'{row["within60"]:.2f}%' if row["within60"] is not None else None
        yield from (row[k] for k in ("lag90","repeated","regressed","carried"))

    def batch(row):
        yield from (row[k] for k in ("api","events","returned","deferred","failure","stale"))
        yield from (row[k]["p95_ms"] for k in ("wait","request","publish"))

    def attempt(row):
        yield row["api"]
        yield "主源" if row["route"] == "primary" else "备用"
        yield from (row[k] for k in ("requests","ok","empty","timeout","limited","invalid","other"))
        yield row["duration"]["p95_ms"]

    yield "# 盘中报价发布复查"
    yield ""
    yield "只统计同一标的源时间前进后相邻文件的落地间隔，按后一笔落地时间分段，跳过午休与服务重启。延迟指源报价至文件落地。"
    yield "ETF 分组看当时的累计成交额和成交量。重复、倒退和跨时段沿用以文件中的观测次数统计，不计为新报价。"
    for record in data["days"]:
        yield ""
        yield "## " + record["day"]
        yield ""
        if record["source"] == "missing":
            yield "本交易日缺少发布记录。"
        else:
            if record["window_partial"]:
                yield "旧版记录仅展示可核验的原始分组。开盘已包含在整个上午，缺少尾盘及 ETF 分组明细。"
            else:
                missing = [PERIODS[k] for k in WINDOWS if not any(r["updates"] for r in record["views"][k])]
                if missing:
                    yield "尚未观测到有效发布的时段有 " + "、".join(missing) + "。"
            if record["source"] == "checkpoint":
                yield "数据来自当日检查点，可能只覆盖部分交易时段。"
            yield ""
            yield from table("品类 | 更新 | 相邻对 | 中位秒 | P95 秒 | 60 秒内 | 延迟 P90 秒 | 重复 | 倒退 | 沿用",
                             record["views"], publication)
        if "batches" in record:
            yield "### 采集批次"
            yield ""
            yield "按批次启动时间分组。等待含未发出的批次，请求耗时仅计实际发出，发布耗时从采集完成算至写完文件。"
            yield ""
            yield from table("接口 | 批次 | 返回 | 延后 | 失败 | 核心报价过期 | 等待 P95 毫秒 | 请求 P95 毫秒 | 发布 P95 毫秒",
                             record["batches"], batch)
        if "attempts" in record:
            yield "### 实际请求"
            yield ""
            yield "按每次实际请求的开始时间分组。备用重试单独计数，同一批次可能触发多次请求。"
            yield ""
            yield from table("接口 | 路径 | 请求 | 正常 | 空结果 | 超时 | 限流 | 无效 | 其他 | 耗时 P95 毫秒",
                             record["attempts"], attempt)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="request-usage 目录、归档目录或一份检查点或归档")
    parser.add_argument("--days", type=int, default=3, help="目录模式下的连续交易日数，默认 3")
    parser.add_argument("--through", type=date.fromisoformat, help="目录模式下的截止日 YYYY-MM-DD")
    parser.add_argument("--batches", type=Path, help="可选的已脱敏采集批次 JSON")
    parser.add_argument("--attempts", type=Path, help="可选的已脱敏实际请求 JSON")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = vars(parser.parse_args())
    output = args.pop("format")
    try:
        data = report(**args)
        if output == "json":
            print(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        else:
            print("\n".join(markdown(data)))
    except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
        parser.error(f"无法复查本地记录，{exc}")


if __name__ == "__main__":
    main()
