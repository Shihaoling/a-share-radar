"""Read the same dated cash distributions as a stock or share-class detail."""
from datetime import date
from math import isclose
import re

from research_assistant_skills import normalized, number
from research_visuals import choice
from research_fund_lookup import directory, fund_href

TRIGGER = re.compile(r"分红|派息|派现|派发现金|现金股息|除息|除净|股权登记日|发放日")
CODE = re.compile(r"(?:[0-9]{6}\.(?:SH|SZ|BJ|OF)|[0-9]{5}\.HK)")
MONEY = dict(CNY="元", HKD="港元", USD="美元", JPY="日元", SGD="新加坡元",
             CAD="加元", EUR="欧元", AUD="澳元", GBP="英镑")
TERMS = re.compile(
    r"什么时候到账|什么时候|什么时间|时间|日期|几号|哪天|多久|多少|何时|几次|几笔|几日|哪些|"
    r"怎么计算|如何计算|怎么算的|怎么算|计算公式|怎么得出|如何算|公式|"
    r"历史|历次|历年|明细|情况|数据|记录|派发|派了|发放|发了|到账|金额|安排|方案|"
    r"分红(?:利率|收益率|率|了)?|现金股息|派息(?:率|日|了)?|派现|除息(?:日|了)?|除净日?|股权登记日|登记日|"
    r"最?近(?:12|十二)个?月|最?近(?:一|1)年|最近|近来|当前|最新|上次|上一次|这次|本次|下一次|下次|下一笔|即将|"
    r"最后|一笔|一次|单次|每股|每份|现在|目前|今年|去年|实际|现金|有没有|有无|是不是|有没有过|"
    r"一下|给出|帮我|请问|请|显示|列出|给我|看看|查询|查一查|查查|看一下|查一下|看下|查下|告诉我|"
    r"a股|港股|h股|该只|这只|这支|这家|这个|这款|该股|该公司|该|本页|这里|它|股票|个股|公司|基金|份额|场内|场外|"
    r"[有没的了过会是为和及与吗么呢呀啊在都还共各日,。?、!：:]")
YEAR = re.compile(r"(?<!\d)(20\d{2})年(?!\d)|今年|去年")
SKIP = re.compile(r"股利支付率|净利润|投资|持仓|为什么|意思|税后|红利再投|对比|比较|预测|公告|[+/%％]")
# “派息率” by itself can refer to the proportion of profits paid as dividends.


def valid_day(d):
    try:
        return isinstance(d, str) and len(d) == 10 and date.fromisoformat(d).isoformat() == d
    except ValueError:
        return False


def checked_rate(pair, cash, rate, stop, *, previous=False):
    return (isinstance(pair, list) and len(pair) == 2 and valid_day(pair[0])
            and (pair[0] < stop if previous else pair[0] <= stop)
            and number(pair[1]) and pair[1] > 0 and number(rate) and rate >= 0
            and isclose(rate, cash * 100 / pair[1], abs_tol=1e-6))


def record(store, kind, code):
    """The query supplies only an ID. Reject a missing, future or inconsistent file."""
    if kind not in ("stock", "fund") or not isinstance(code, str) or not CODE.fullmatch(code):
        return None
    suffix = code.split(".")[0][-3:]
    packet = store.load(store.out/"cash-dividends"/kind, suffix+".json")
    stamp = packet.get("as_of")
    if (packet.get("schema_version") != 1 or packet.get("kind") != kind or
            not valid_day(stamp) or stamp > store.now.date().isoformat()):
        return None
    entries = packet.get("items")
    entry = entries.get(code) if isinstance(entries,dict) else None
    if not isinstance(entry, dict) or not isinstance(entry.get("events"), list):
        return None
    last = "9999-12-31"
    for r in entry["events"]:
        if (not isinstance(r, dict) or not valid_day(r.get("ex")) or r["ex"] > last or
                not number(r.get("cash")) or r["cash"] <= 0 or
                any(not valid_day(r[k]) for k in ("ann","record","pay") if k in r) or
                r.get("pay", r["ex"]) < r["ex"] or r.get("ann", stamp) > stamp or
                "rate" in r and (r["ex"] > stamp or not checked_rate(
                    r.get("prior"), r["cash"], r["rate"], r["ex"], previous=True))):
            return None
        last = r["ex"]
    t = entry.get("trailing")
    if t is not None and (not isinstance(t, dict) or not number(t.get("cash")) or t["cash"] <= 0 or
            not checked_rate(entry.get("anchor"), t["cash"], t.get("rate"), stamp)
            or not valid_day(t.get("start")) or type(t.get("count")) is not int or t["count"] < 1):
        return None
    if t:
        sample = [r for r in entry["events"] if t["start"] < r["ex"] <= entry["anchor"][0]]
        if len(sample) != t["count"]:
            return None
    return stamp, entry


def compact(store, kind, code):
    """A small optional field for analytical questions that also need other tools."""
    result = record(store, kind, code)
    if not result:
        return {}
    stamp, item = result
    done = [r for r in item["events"] if r["ex"] <= stamp]
    plans = [r for r in item["events"] if r["ex"] > stamp]
    return dict(as_of=stamp, currency=item.get("currency"), anchor=item.get("anchor"),
                trailing=item.get("trailing"), recent=done[:4], upcoming=plans[-2:][::-1],
                basis="每份或每股现金，ex 除息、pay 发放，rate 为百分数。单笔用除息前价，近12个月用 anchor。"
                      "ccy 优先于 currency。未提供的发放日和分红率不可推算。")


def current(context):
    if context.get("page") in ("funds", "otc-funds"):
        return context.get("fund_code")
    subjects = context.get("subjects") or []
    if len(subjects) == 1 and subjects[0].get("type") == "stock":
        return subjects[0].get("code")
    return None


def resolve(store, q, context):
    # Remove recognized query words only. Unknown names, partial names,
    # ambiguous bare codes and comparison questions must not bind to the page.
    term = TERMS.sub("", YEAR.sub("", q))
    here = current(context)
    if term == "etf" and context.get("page") == "funds":
        term = ""
    if not term and not isinstance(here, str):
        return [], term
    if term and term not in q:
        return [], term
    target = term.upper() if term else here
    listed = []
    lookup_name = len(term) >= 2 and not term.isdigit() and "." not in term
    fund_only = bool(re.search(r"基金|份额|场内|场外|etf", q))
    stock_only = bool(re.search(r"股票|个股|该股|公司|港股|a股|h股", q))

    def accept(kind, code, name):
        if not isinstance(code,str) or not CODE.fullmatch(code) or not isinstance(name,str):
            return
        if (code == target or code.split(".")[0] == target or
                lookup_name and normalized(name) == term):
            listed.append((kind, code, name))

    if not fund_only and not target.endswith(".OF"):
        rows = store.load(store.out/"equities", "catalog.json")
        for key in ("CN","HK"):
            if key == "HK" and "a股" in q or key == "CN" and re.search("港股|h股", q):
                continue
            for row in rows.get(key, ()):
                if isinstance(row, list) and len(row) >= 2:
                    accept("stock", row[0], row[1])
    if not stock_only and not target.endswith((".HK", ".BJ")):
        if not term and context.get("fund_code") and target.endswith(".OF") != (context.get("page")=="otc-funds"):
            return [], term
        for otc in (False,True):
            if "场外" in q and not otc or "场内" in q and otc:
                continue
            if target.endswith((".SH",".SZ")) and otc or target.endswith(".OF") and not otc:
                continue
            for _, row in directory(store, otc):
                accept("fund", row["code"], row["name"])
    return listed, term


def cash(n):
    return f"{n:.8f}".rstrip("0").rstrip(".")


def rate(value):
    return "<0.01%" if 0 < value < .005 else f"{value:.2f}%"


def answer(store, question, context):
    q = normalized(question)
    if (not TRIGGER.search(q) or len(q) > 96 or SKIP.search(q) or len(YEAR.findall(q)) > 1
            or not hasattr(store, "out") or not hasattr(store, "state")):
        return None
    matches, term = resolve(store, q, context)
    if not matches:
        return None
    if len(matches) > 1:
        if not term or len(matches)>6 or q.count(term) != 1:
            return None
        actions = []
        for kind, code, name in matches:
            group = ("场外" if code.endswith(".OF") else "场内") if kind == "fund" else (
                "港股" if code.endswith(".HK") else "A股")
            actions.append(choice(name+" · "+group, code, q.replace(term, code, 1)))
        return "查到多个匹配项，请选择要核对分红的股票或基金份额。", [], {"choices":actions}
    kind, code, name = matches[0]
    fund = kind == "fund"
    if not fund and "派息率" in q:
        return None
    result = record(store, kind, code)
    if not result:
        return None
    stamp, item = result
    year = YEAR.search(q)
    period = None
    if year:
        period = year[1] or str(store.now.year - (year[0] == "去年"))
    upcoming = bool(re.search("下次|下一次|下一笔|即将", q))
    recent = bool(re.search("近(?:12|十二)个?月|近(?:一|1)年", q))
    formula = bool(re.search("怎么算|如何算|计算|怎么得出|公式", q))
    if sum(map(bool, (period, upcoming, recent or formula))) > 1:
        return None
    per = "每份" if fund else "每股"
    ex = "除净" if code.endswith(".HK") else "除息"
    pay = "发放" if fund else "派息"
    label = name+" · "+code
    href = fund_href(code) if fund else "/asset/?type=stock&code="+code
    currency = item.get("currency")

    def money(row):
        unit = MONEY.get(row.get("ccy") or currency, "")
        if fund and currency != "CNY":
            unit = "（币种待核实）"
        return per+cash(row["cash"])+unit

    def detail(r):
        details = [r["ex"]+ex, money(r)]
        if r.get("record"):
            details.append(r["record"]+"登记")
        details.append((r["pay"]+("预计" if r["pay"] > stamp else "")+pay)
                       if r.get("pay") else pay+"日暂缺")
        if r["ex"] <= stamp:
            details.append("单次分红率 "+rate(r["rate"]) if "rate" in r else "单次分红率暂缺")
        return "，".join(details)+"。"

    events = item["events"]
    done = [r for r in events if r["ex"] <= stamp]
    future = [r for r in reversed(events) if r["ex"] > stamp]
    trailing = item.get("trailing")
    lines = [label+" · 现金分红 [1]"]
    if upcoming:
        key = "pay" if re.search("派息|发放|到账",q) and not re.search("除息|除净",q) else "ex"
        next_day = min((r[key] for r in events if r.get(key,"") > stamp), default=None)
        rows = [r for r in events if next_day and r.get(key) == next_day]
        if not rows:
            lines.append("截至 "+stamp+"，未见下一次"+(pay if key=="pay" else ex)+"安排。")
    elif period:
        rows = [r for r in done if r["ex"].startswith(period+"-")]
        lines.append(f"截至 {stamp}，按{ex}日查到 {period} 年 {len(rows)} 笔已{ex}记录。")
    else:
        rows = done
        if trailing:
            total = "折算合计" if trailing.get("adjustments") else "合计"
            lines.append("截至 "+item["anchor"][0]+" 的近 12 个月分红率 "+rate(trailing["rate"])+
                         f"，{trailing['count']} 笔{total}"+money(trailing)+
                         ("，含特别股息。" if trailing.get("special") else "。"))
        elif rows:
            lines.append("近 12 个月分红率暂缺。")
        if recent:
            rows = [r for r in done if trailing and trailing["start"] < r["ex"] <= item["anchor"][0]]
        elif not rows:
            lines.append("截至 "+stamp+"，收录期内未见可核对的已"+ex+"记录。")
    history = bool(period or recent or re.search("明细|历史|历次|历年|记录|几次|几笔",q))
    limit = len(rows) if upcoming else 6 if history and not formula else sum(r["ex"] == rows[0]["ex"] for r in rows)
    lines.extend(detail(r) for r in rows[:limit])
    if history and not formula and len(rows) > limit:
        lines.append("仅列最近 "+str(limit)+" 笔，可在详情中查看其余记录。")
    if formula:
        prior = "单位净值" if code.endswith(".OF") else "未复权收盘价"
        lines.append("单次分红率 = "+per+"现金 ÷ "+ex+"前最近"+prior+" × 100%。")
        ratio = (cash(trailing["cash"])+" ÷ "+cash(item["anchor"][1])+" × 100% ≈ "+
                 rate(trailing["rate"])+"。" if trailing else "")
        lines.append("近 12 个月按"+ex+"日汇总"+per+"现金，除以标注日的"+
                     ("单位净值" if code.endswith(".OF") else "价格")+"。"+
                     ("送转按当前股数折算。" if trailing and trailing.get("adjustments") else "")+ratio)
    if not (period or upcoming or recent or formula) and future:
        lines.extend("下一次已披露安排为 "+detail(r) for r in future if r["ex"]==future[0]["ex"])
    source = dict(ref=1, label=name+" · 现金分红", href=href, date=stamp, count=len(rows))
    view = {}
    window = rows[:6]
    bars = [[r["ex"],r["rate"]] for r in window if "rate" in r]
    if not formula and len(bars) >= 2 and len({r["ex"] for r in window}) == len(window):
        coverage = (f"最近 {len(window)} 笔中有 {len(bars)} 笔可计算。" if len(bars) < len(window) else "")
        view["charts"] = [dict(name=name, metric="单次分红率", unit="%", day=stamp,
                               amounts=bars, ref=1, basis=coverage+"按"+ex+"日排列，"+per+"现金除以"+ex+"前最近"+
                               ("单位净值。" if code.endswith(".OF") else "未复权收盘价。"))]
    return "\n\n".join(lines), [source], view
