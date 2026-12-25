"""Compact, dated context shared by the overview, weekend review and research tools."""
from datetime import datetime, time, timedelta
from math import isfinite
from global_indices import INDICES, last_completed, reference_at_close

from market_signal_metrics import observation_date, signal
from pipeline.calendar import previous_trading_day, shanghai_now
from policy_documents import model_documents


def finite(value):
    return type(value) in (int, float) and isfinite(value)


def style_comparison(daily, at):
    # The lookback is ten actual intervening mainland sessions, including holidays correctly.
    day = previous_trading_day(at.date(), include_today=at.time() >= time(15))
    if not day:
        return None
    end = day.isoformat()
    for _ in range(10):
        day = previous_trading_day(day)
        if not day:
            return None
    start = day.isoformat()
    values = {}
    labels = {"sh000300": "沪深300", "sh000905": "中证500", "801780.SI": "申万银行"}
    for code in labels:
        bars = daily.get("bars", {}).get(code, {})
        first, last = bars.get(start) or {}, bars.get(end) or {}
        if all(r.get("complete") is True and finite(r.get("close")) and r["close"] > 0 for r in (first, last)):
            values[code] = round(100 * (last["close"] / first["close"] - 1), 4)
    if not {"sh000300", "sh000905"} <= values.keys():
        return None
    diff = values["sh000300"] - values["sh000905"]
    detail = "、".join(f"{labels[code]} {value:+.2f}%" for code, value in values.items())
    text = f"{start} 至 {end}，{detail}。沪深300与中证500的10日涨幅差为 {diff:+.2f} 个百分点。"
    return signal("styles", "大小盘分化", end, text, "指数与行业收盘价", start=start,
                  returns=values, spread_pp=round(diff, 4))


def global_closes(daily, at):
    closes = []
    for code,label in (("HSI", "恒生指数"), ("SPX", "标普500")):
        market=INDICES[code][1]
        through=last_completed(market,at).date()
        candidates = [r for r in (daily.get("global_indices", {}).get(code) or {}).get("history", [])
                      if r.get("complete") is True and finite(r.get("change_pct"))
                      and (day:=observation_date(r.get("date"))) and day<=through.isoformat()
                      and day>=(through-timedelta(days=8)).isoformat()]
        official=max(candidates,key=lambda r:r["date"],default=None)
        if not official or official["date"]<through.isoformat():
            if tick:=reference_at_close(daily,code,at):
                closes.append({"name":label,**tick})
                continue
        if official:
            basis="收盘" if official["date"]==through.isoformat() else "最近已发布收盘"
            closes.append({"name":label, "date":official["date"], "change_pct":official["change_pct"], "basis":basis})
    if not closes:
        return None
    text="，".join(f"{r['name']} {r['date']} {r['basis']} {r['change_pct']:+.2f}%" for r in closes)
    reference=any(r["basis"]=="盘末分时参考" for r in closes)
    return signal("external", "港美市场", max(r["date"] for r in closes), text+"。日期按当地交易日。",
                  "港美指数日线及盘末分时" if reference else "港美指数收盘价",closes=closes)


INDICATOR_NAMES = {
    "cn_pmi": "中国制造业 PMI", "cn_cpi": "中国 CPI", "cn_ppi": "中国 PPI",
    "us_fed_rate": "美联储目标利率", "us_cpi": "美国 CPI", "us_jobs": "美国非农就业",
    "us_gdp": "美国 GDP", "us_pce": "美国 PCE", "cn_retail": "中国社零总额",
}
OVERVIEW_INDICATORS = ("cn_pmi", "cn_cpi", "cn_ppi", "us_fed_rate", "us_cpi", "us_jobs")


def _fields(entries):
    """Keep the published unit. Drop incomplete values and conflicting duplicates."""
    result = {}
    for row in entries if isinstance(entries, list) else ():
        if not isinstance(row, dict) or not finite(row.get("value")):
            continue
        label, unit = row.get("label"), row.get("unit")
        if not isinstance(label, str) or not 0 < len(label) <= 32 or not isinstance(unit, str) or not 0 < len(unit) <= 10:
            continue
        value = (row["value"], unit)
        result[label] = value if result.get(label, value) == value else None
    return {k: v for k, v in result.items() if v is not None}


def _value(value):
    return f"{value:,.3f}".rstrip("0").rstrip(".")


def release_reading(key, metrics, levels):
    """One representation for the homepage, week review and cited assistant answers."""
    fields = _fields(metrics)
    if not fields:
        return "", ""
    if key == "us_fed_rate":
        low, high = fields.get("目标区间下限"), fields.get("目标区间上限")
        if not low or not high or low[1] != "%" or high[1] != "%" or low[0] >= high[0]:
            return "", ""
        band = f"{_value(low[0])}% 至 {_value(high[0])}%"
        change = fields.get("本次调整")
        if change and change[1] == "基点":
            action = "上调" if change[0] > 0 else "下调"
            band += f"，{action} {_value(abs(change[0]))} 个基点" if change[0] else "，保持不变"
        return band, ""

    # The rate series can also carry the headline level (PMI, retail sales).
    # Use one level and the complementary changes, never the same value twice.
    pieces, note = [], ""
    known_levels = _fields(levels)
    for row in levels if isinstance(levels, list) else ():
        label = row.get("label") if isinstance(row, dict) else None
        if not isinstance(label, str) or label not in known_levels or label in fields:
            continue
        value, unit = known_levels[label]
        basis = row.get("basis")
        if not isinstance(basis, str) or not basis.strip():
            continue
        if key in ("cn_cpi", "cn_ppi"):
            # The chained domestic index is a calculation of this site. Its
            # reference month can move. Never pass it off as an official level.
            if "估算" in basis and "100" in basis and "参考" in label and unit == "点":
                note = f"参考指数约 {value:.2f} 点（{basis[:58]}）"
            break
        if key == "us_gdp" and label != "实际 GDP":
            continue
        if key in ("us_pce", "us_cpi") and "核心" in label:
            continue
        pieces.append(f"{label} {_value(value)}{unit}")
        note = f"{label}口径 · {basis[:64]}"
        break
    for label, (value, unit) in list(fields.items())[:3]:
        if label == "非农就业净增" and value < 0:
            label, value = "非农就业净减", -value
        if label == "较上月" and unit == "个百分点":
            if not value:
                pieces.append("与上月持平")
                continue
            label, value = ("较上月上升" if value > 0 else "较上月下降"), abs(value)
        pieces.append(f"{label} {_value(value)}{unit}")
    return "，".join(pieces), note


def released_indicators(calendar, at):
    at = shanghai_now(at)
    rows = {}
    for event in calendar.get("events", []):
        if not isinstance(event, dict):
            continue
        key = event.get("indicator")
        data = event.get("release_data")
        if key not in OVERVIEW_INDICATORS or not isinstance(data, dict):
            continue
        try:
            stamp = datetime.fromisoformat(event["at"])
            if not stamp.tzinfo or not at - timedelta(days=70) <= stamp <= at:
                continue
            stamp = shanghai_now(stamp)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if key in rows and rows[key]["at"] >= stamp.isoformat():
            continue
        text, note = release_reading(key, data.get("metrics"), event.get("release_levels"))
        if text:
            rows[key] = {"id": key, "name": INDICATOR_NAMES[key], "at": stamp.isoformat(),
                         "period": str(event.get("period") or "")[:32], "text": text, "basis": note}
    return sorted(rows.values(), key=lambda r: r["at"], reverse=True)


def close_checks(close, signals):
    """Interpret only same-day data; period-end filings and earlier releases have independent dates."""
    if not close:
        return []
    day = close["date"]
    current = {r["id"]: r for r in signals if r.get("date") == day}
    turnover = current.get("turnover", {})
    checks = []
    main = close.get("sse_change_pct")
    pct = turnover.get("advancing_pct")
    if finite(main) and finite(pct):
        # Fewer than half advancing need not mean most fell. Flat stocks matter.
        counts = [turnover.get(key) for key in ("up", "down", "flat")]
        more_up = pct > 50
        more_down = all(finite(v) for v in counts) and counts[1] * 2 > sum(counts)
        description = "需结合行业分布查看"
        if main and (more_up or more_down):
            description = "指数方向与多数股票相反" if (main < 0) == more_up else "指数方向与多数股票一致"
        checks.append(f"上证指数 {main:+.2f}%，沪深样本中 {pct:.1f}% 上涨。{description}。")
    elif finite(main) and (n := close.get("sector_count")) and finite(close.get("rising_sectors")):
        up = close["rising_sectors"]
        opposed = (main < 0 and up * 2 > n) or (main > 0 and (close.get("falling_sectors") or 0) * 2 > n)
        suffix = "，指数与多数行业走势分化" if opposed else ""
        checks.append(f"上证指数 {main:+.2f}%，{n} 个申万一级行业中有 {up} 个上涨{suffix}。")
    baseline = turnover.get("amount_comparison") or turnover.get("volume_comparison")
    if baseline:
        measure = "成交额" if turnover.get("amount_comparison") else "成交量"
        checks.append(f"沪深{measure}较前20日中位数 {baseline['vs_median_pct']:+.1f}%，"
                      f"近5个交易日有 {baseline['above_last_five']} 天高于这一水平。")
    pe, spread = current.get("valuation"), current.get("yield_spread")
    if pe and pe.get("history") and spread and finite(spread.get("spread_pp")):
        checks.append(f"盈利样本市盈率处于近三年 {pe['history']['percentile']:.1f}% 分位，"
                      f"股息率与10年期国债收益率之差为 {spread['spread_pp']:+.2f} 个百分点。")
    return checks


def brief_signals(rows, through):
    """No raw URLs, layout metadata, future observations or unverified anecdotes in model input."""
    signals = []
    for r in rows:
        if not observation_date(r.get("date")) or r["date"] > through:
            continue
        signal = {"id":r["id"], "title":r["title"], "date":r["date"], "text":r["text"][:200]}
        if r["id"] == "policy" and r.get("documents"):
            signal["documents"] = model_documents(r["documents"], through)
        signals.append(signal)
    return signals[:12]
