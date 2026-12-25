"""Project dated market indicators from the existing public snapshots."""

from datetime import date
from math import isfinite
from statistics import median

from pipeline.calendar import previous_trading_day, is_trading_day

from market_fundamentals import EXCHANGES, METHOD, broad_snapshot, history_sessions, number
from market_pulse import daily_value


def observation_date(value):
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
        except ValueError:
            return ""
        if day.isoformat() == value:
            return value
    return ""


def signal(ident, title, day, text, source, **facts):
    return {"id": ident, "title": title, "date": day, "text": text, "source": source,
            "href": "/#overview", **facts}


def month_day(day):
    return f"{int(day[5:7])}月{int(day[8:10])}日"


def has_two_exchange_volume(row):
    total = row.get("trading_volume")
    sh, sz = row.get("sh_volume"), row.get("sz_volume")
    return all(number(value) for value in (total, sh, sz)) and total == sh + sz


def trailing_change(rows, key, basis=None, window=20):
    """Only complete, consecutive sessions before the observation may form the baseline."""
    if len(rows) < window + 1:
        return {}
    latest = rows[-1]
    if not number(latest.get(key)) or (basis and not latest.get(basis)):
        return {}
    expected = date.fromisoformat(latest["date"])
    previous = rows[-window-1:-1]
    for item in reversed(previous):
        expected = previous_trading_day(expected)
        if not expected or item["date"] != expected.isoformat() or not number(item.get(key)):
            return {}
        if basis and item.get(basis) != latest[basis]:
            return {}
    center = median(item[key] for item in previous)
    if not center:
        return {}
    return {"start": previous[0]["date"], "through": previous[-1]["date"], "sessions": window,
            "median": center, "vs_median_pct": round((latest[key] / center - 1) * 100, 3),
            "above_last_five": sum(r[key] > center for r in rows[-5:])}


def turnover_signal(rows):
    samples = [row for row in rows if has_two_exchange_volume(row)]
    if not samples:
        return None
    latest = samples[-1]
    total = latest["trading_volume"]
    basis = latest.get("volume_basis")
    text = f"沪深A股成交 {total / 1e8:,.2f} 亿股"
    change = {}
    if len(samples) > 1:
        previous = samples[-2]
        if basis and basis == previous.get("volume_basis") and previous["trading_volume"] > 0:
            pct = (total / previous["trading_volume"] - 1) * 100
            text += f"，较{month_day(previous['date'])} {pct:+.2f}%"
            change = {"comparison_date": previous["date"], "change_pct": round(pct, 4)}
        elif basis and previous.get("volume_basis") and basis != previous["volume_basis"]:
            text += "。近两次成交数据口径不同"
    if base := trailing_change(samples, "trading_volume", "volume_basis"):
        change["volume_comparison"] = base
    amount = daily_value(latest, "trading_amount")
    if number(amount):
        text += f"。成交额 {amount / 1e12:.3f} 万亿元"
        change.update(amount=amount, amount_basis=latest.get("amount_basis"))
        # Check each amount against its exchange components. Missing share
        # volume on another date must not invalidate a verified yuan total.
        amounts = [r for r in rows if r["date"] <= latest["date"] and number(daily_value(r,"trading_amount"))]
        if base := trailing_change(amounts, "trading_amount", "amount_basis"):
            change["amount_comparison"] = base
            text += f"，较前20日中位数 {base['vs_median_pct']:+.1f}%"
    if all(number(latest.get(k)) for k in ("up_count", "down_count", "flat_count")):
        up, down, flat = (latest[k] for k in ("up_count", "down_count", "flat_count"))
        if up + down + flat:
            change.update(up=up, down=down, flat=flat, advancing_pct=round(up * 100 / (up + down + flat), 2))
            text += f"。沪深样本 {up:,} 涨、{down:,} 跌、{flat:,} 平"
    return signal("turnover", "两市成交与广度", latest["date"], text + "。", "沪深A股成交统计",
                  volume=total, basis=basis, **change)


def margin_ratio(row):
    balance, cap = row["financing_balance"], row.get("market_cap")
    return 100 * balance / cap if number(cap, positive=True) else None


def financing_windows(rows, methods):
    """Compare balance and circulating cap over the same consecutive sessions.

    The denominator is the market's reporting sample for each day. Components
    may change and both quantities must be available through the final date.
    """
    if not rows or any(methods.get(k) != METHOD[k] for k in ("float_market_cap","financing_balance")):
        return {}
    tail = rows[-21:]
    recent = []
    cursor = date.fromisoformat(tail[-1]["date"])
    if is_trading_day(cursor) is not True:
        return {}
    result = {}
    for window, row in enumerate(reversed(tail)):
        counts = row.get("stock_counts")
        if (not cursor or cursor.isoformat()!=row["date"] or not number(row.get("financing_balance"),positive=True)
                or not number(row.get("float_market_cap"),positive=True)
                or set(row.get("exchanges") or ())!=set(EXCHANGES) or not isinstance(counts,dict)
                or not all(type(counts.get(key)) is int for key in ("SH","SZ","BJ"))
                or not broad_snapshot(row) or row.get("stock_count")!=sum(counts[key] for key in ("SH","SZ","BJ"))):
            break
        recent.append(row)
        cursor = previous_trading_day(cursor)
        if window not in (1,5,10,20):
            continue
        last = recent[0]
        b0,b1 = row["financing_balance"],last["financing_balance"]
        c0,c1 = row["float_market_cap"],last["float_market_cap"]
        r0,r1 = 100*b0/c0,100*b1/c1
        balance_pct,cap_pct = 100*(b1/b0-1),100*(c1/c0-1)
        diff = r1-r0
        if abs(diff)<0.0005:
            explanation = "融资占比基本持平。"
        elif b1<b0 and diff>0:
            explanation = "融资余额减少，样本流通市值降幅更大，融资占比仍然上升。"
        elif b1>b0 and diff<0:
            explanation = "融资余额增加，样本流通市值增幅更大，融资占比反而下降。"
        elif b1>b0 and c1<c0:
            explanation = "融资余额增加、样本流通市值下降，两项变化都推高了占比。"
        elif b1<b0 and c1>c0:
            explanation = "融资余额减少、样本流通市值上升，两项变化都拉低了占比。"
        elif b1==b0:
            explanation = "融资余额不变，占比随样本流通市值下降而上升。" if diff>0 else "融资余额不变，占比随样本流通市值上升而下降。"
        elif c1==c0:
            explanation = "样本流通市值不变，占比随融资余额同步变化。"
        else:
            explanation = "融资余额增幅更大，融资占比上升。" if diff>0 else "融资余额降幅更大，融资占比下降。"
        result[str(window)] = dict(start=row["date"],through=last["date"],sessions=window,
            start_balance=b0,end_balance=b1,start_cap=c0,end_cap=c1,start_count=row["stock_count"],
            end_count=last["stock_count"],balance_pct=round(balance_pct,6),cap_pct=round(cap_pct,6),
            start_ratio=round(r0,6),end_ratio=round(r1,6),change_pp=round(diff,6),explanation=explanation)
    return result


def financing_signal(rows,methods=None):
    samples = [row for row in rows if number(daily_value(row, "financing_balance"))]
    if not samples:
        return None
    latest = samples[-1]
    balance = latest["financing_balance"]
    text = f"沪深北融资余额 {balance / 1e12:.3f} 万亿元"
    change = {}
    if len(samples) > 1 and all(set(row.get("exchanges") or ()) == set(EXCHANGES) for row in samples[-2:]):
        previous = samples[-2]
        delta = (balance - previous["financing_balance"]) / 1e8
        description = f"{'增加' if delta > 0 else '减少'} {abs(delta):,.2f} 亿元" if round(delta, 2) else "基本持平"
        text += f"，较{month_day(previous['date'])}{description}"
        change = {"comparison_date": previous["date"], "change_yuan": balance - previous["financing_balance"]}
    ratio_info = {}
    for row in reversed(samples):
        ratio = margin_ratio(row)
        if ratio is None:
            continue
        day = "同日" if row is latest else month_day(row["date"])
        text += f"。{day}融资余额占A股总市值 {ratio:.2f}%"
        ratio_info = {"ratio_date": row["date"], "ratio_pct": round(ratio, 6)}
        break
    # The book discusses leverage on the tradable base. Keep the original total-cap ratio separately.
    for row in reversed(samples):
        cap = row.get("float_market_cap")
        if not number(cap, positive=True) or set(row.get("exchanges") or ()) != set(EXCHANGES):
            continue
        ratio = 100 * row["financing_balance"] / cap
        day_label = "同日" if row["date"] == ratio_info.get("ratio_date", latest["date"]) else month_day(row["date"])
        text += f"。{day_label}融资余额占A股样本流通市值 {ratio:.2f}%"
        ratio_info.update(float_date=row["date"], float_pct=round(ratio, 6), float_market_cap=cap)
        break
    windows=financing_windows(samples,methods or {})
    if windows:
        ratio_info["windows"]=windows
        period=windows.get("5") or windows["1"]
        text+=(f"。{period['start']}至{period['through']}，余额 {period['balance_pct']:+.2f}%，"
               f"样本流通市值 {period['cap_pct']:+.2f}%，占比变化 {period['change_pp']:+.3f} 个百分点")
    return signal("financing", "融资与杠杆", latest["date"], text + "。", "沪深北融资余额与A股市值",
                  balance=balance, **change, **ratio_info)


def coverage(row, key):
    measured, total = row.get(key), row.get("stock_count")
    return (measured, total) if type(measured) is int and type(total) is int and 0 < measured <= total else None


def comparable_valuations(rows, latest, methodology, key="pe_ttm", count="pe_count"):
    if methodology != METHOD[key]:
        return None
    sessions = history_sessions(date.fromisoformat(latest["date"]))
    if len(sessions) < 700:
        return None
    eligible_days = set(sessions)
    samples = [row for row in rows if row["date"] in eligible_days
               and coverage(row, count) and broad_snapshot({"stock_counts": row.get("stock_counts") or {}})]
    if (not samples or samples[-1] is not latest or len(samples) < .8 * len(sessions)
            or samples[0]["date"] > sessions[21]):
        return None
    percentile = 100 * sum(row[key] <= latest[key] for row in samples) / len(samples)
    return {"percentile": round(percentile, 1), "valid_days": len(samples), "total_days": len(sessions),
            "from": samples[0]["date"], "through": latest["date"]}


def valuation_signal(rows, methodology):
    eligible = [row for row in rows if number(row.get("pe_ttm"), positive=True)]
    if not eligible:
        return None
    latest = eligible[-1]
    value = latest["pe_ttm"]
    sample = coverage(latest, "pe_count")
    text = f"全A盈利样本滚动市盈率 {value:.2f} 倍"
    if sample:
        text += f"（{sample[0]:,}/{sample[1]:,} 只）"
    history = comparable_valuations(eligible, latest, methodology)
    if history:
        text += (f"，近三年同口径位于 {history['percentile']:.1f}% 分位"
                 f"（{history['valid_days']}/{history['total_days']} 个交易日）")
    else:
        text += "。近三年同口径样本不足，暂无历史分位"
    return signal("valuation", "估值位置", latest["date"], text + "。", "全A盈利样本估值",
                  pe_ttm=value, history=history, sample=list(sample) if sample else None)


def book_value_signal(rows, method):
    eligible = [r for r in rows if number(r.get("pb"), positive=True) and coverage(r, "pb_count")
                and type(r.get("below_book_count")) is int and 0 <= r["below_book_count"] <= r["pb_count"]]
    if not eligible:
        return None
    latest = eligible[-1]
    count, below = latest["pb_count"], latest["below_book_count"]
    fraction = 100 * below / count
    history = comparable_valuations(eligible, latest, method, "pb", "pb_count")
    text = (f"正净资产样本市净率 {latest['pb']:.2f} 倍，{count:,} 只中有 {below:,} 只破净"
            f"（{fraction:.2f}%）。")
    if history:
        text += f"市净率位于近三年 {history['percentile']:.1f}% 分位。"
    return signal("book_value", "市净率与破净面", latest["date"], text, "A股正净资产样本",
                  pb=latest["pb"], below_book_count=below, pb_count=count, below_book_pct=round(fraction, 4),
                  history=history)


def bond_observations(packet, through):
    tenors = packet.get("tenors") or []
    if "10年" not in tenors or packet.get("source") != "chinabond":
        return {}
    tenor = tenors.index("10年")
    rates = {}
    for years in (packet.get("years") or {}).values():
        for row in years:
            day = observation_date(row.get("date"))
            values = row.get("rates") or []
            if day and day <= through and len(values) > tenor:
                value = values[tenor]
                if type(value) in (float, int) and isfinite(value) and -10 < value < 30:
                    rates[day] = value
    return rates


def yield_spread_signal(rows, bonds, through):
    stock_yields = {row["date"]: row["dividend_yield"] for row in rows if number(row.get("dividend_yield"))}
    bond_yields = bond_observations(bonds, through)
    latest_stock = max(stock_yields, default="")
    latest_bond = max(bond_yields, default="")
    if not (latest_stock or latest_bond):
        return None
    if paired := max(stock_yields.keys() & bond_yields.keys(), default=""):
        stock, bond = stock_yields[paired], bond_yields[paired]
        text = (f"全A股息率（TTM）{stock:.2f}%，中债10年期国债收益率 {bond:.2f}%"
                f"，同日股息率减国债收益率为 {stock - bond:+.2f} 个百分点。")
        comparison = {}
        sessions = history_sessions(date.fromisoformat(paired))[-250:]
        common = [d for d in sessions if d in stock_yields and d in bond_yields]
        if len(sessions) == 250 and len(common) >= 200 and common[0] <= sessions[20]:
            diffs = [stock_yields[d] - bond_yields[d] for d in common]
            comparison = {"valid_days": len(common), "total_days": 250, "from": common[0],
                          "percentile": round(100 * sum(x <= diffs[-1] for x in diffs) / len(diffs), 1)}
            text += f"近250个交易日可比样本中处于 {comparison['percentile']:.1f}% 分位。"
        matched = next(row for row in reversed(rows) if row["date"] == paired)
        return signal("yield_spread", "股债比较", paired, text, "全A股息率与中债国债曲线",
                      dividend_yield=stock, bond_yield_10y=bond, spread_pp=round(stock - bond, 6),
                      history=comparison, sample=coverage(matched, "dividend_count"))
    parts = ([f"{month_day(latest_stock)}全A股息率 {stock_yields[latest_stock]:.2f}%"] if latest_stock else [])
    if latest_bond:
        parts.append(f"{month_day(latest_bond)}中债10年期国债收益率 {bond_yields[latest_bond]:.2f}%")
    text = "，".join(parts) + "。暂无同日可比利差。"
    return signal("yield_spread", "股债比较", max(latest_stock, latest_bond), text, "全A股息率与中债国债曲线")


def metric_signals(fundamentals, bonds, through):
    """Use field-level observation dates and compare only compatible data."""
    if isinstance(through, date):
        through = through.isoformat()
    if not observation_date(through):
        return []
    rows = sorted((row for row in fundamentals.get("history") or []
                   if (day := observation_date(row.get("date"))) and day <= through), key=lambda row: row["date"])
    methodology = (fundamentals.get("methodology") or {}).get("pe_ttm")
    observations = (turnover_signal(rows), financing_signal(rows, fundamentals.get("methodology")), valuation_signal(rows, methodology),
                    yield_spread_signal(rows, bonds, through),
                    book_value_signal(rows, (fundamentals.get("methodology") or {}).get("pb")))
    return [row for row in observations if row is not None]
