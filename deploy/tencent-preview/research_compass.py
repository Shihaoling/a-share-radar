"""Read the market compass by topic, without treating definitions as a request for data."""
from dataclasses import dataclass
import re

from market_pulse import daily_value, observed_history
from market_signal_metrics import metric_signals, observation_date
from research_assistant_skills import normalized, number
from research_metric_catalog import ALIASES as METRIC_ALIASES, CATALOG


# These are the four lenses of the market-reading card. The separate
# “四个风向标” tab covers named holders and has its own disclosure workflow.
TOPICS = {
    "turnover": ("成交", "看交易有多活跃。成交额放大可能伴随上涨，也可能伴随下跌，要结合价格和涨跌家数看。"),
    "financing": ("融资", "看投资者借钱买证券的力度。融资余额上升，说明新增借款多于偿还。"),
    "valuation": ("估值", "看价格相对盈利贵不贵。市盈率表示市场愿意为每元盈利付多少钱。"),
    "companies": ("重要股东动向", "看谁在增持或减持。要看实际变动的股数和金额，计划公告不能当成交记录。"),
}
ALIASES = {
    "成交": "turnover", "市场成交": "turnover", "两市成交": "turnover", "成交额": "turnover",
    "融资": "financing", "融资余额": "financing",
    "估值": "valuation", "市场估值": "valuation",
    "重要股东": "companies", "重要股东动向": "companies", "重要股东的动向": "companies",
    "重要股东增减持": "companies", "大股东动向": "companies", "股东增减持": "companies",
    "重要股东的增减持": "companies", "重要股东持仓变化": "companies",
}
WHEN = r"今天|今日|现在|目前|当前|最新"
INTRO = re.compile(r"^(?:请你|请问|请|帮我|给我|能否|用大白话|用一句话|简单|简要|通俗地?)+")
VERB = re.compile(r"^(?:如何理解|怎么理解|怎样理解|什么是|解释|解读|说说|讲讲|说明|介绍|分析)(?:一下|下)?")
MEANING = re.compile(
    r"(?:这[四几]个?(?:指标|方面|信号))?(?:分别|各自|各|都)?(?:能|可以)?"
    r"(?:(?:说明|反映|代表|意味|体现|表明|看出)(?:了|着|的?是)?(?:什么|啥)(?:问题|含义|意思|信号)?"
    r"|是什么(?:意思)?|什么意思|有(?:何|什么)(?:含义|意义)|怎么(?:看|理解)|如何(?:看|理解)|的?(?:含义|意义))$")
FOLLOW = re.compile(r"(?:那么?|再看|结合|看看)?(?:"+WHEN+r")的?(?:数据|情况|表现)?(?:怎么样|怎么看|如何|看|说明什么)?$")
SEP = re.compile(r"[,、/]|以及|还有|和|与|及")


@dataclass(frozen=True)
class Request:
    keys: tuple
    current: bool = False


def _clean(text):
    return INTRO.sub("", normalized(text).strip("?,。!")).rstrip("呢呀啊吧吗")


def _request(q):
    """Only entire, named indicator lists. Leave named securities, causes,
    date comparisons, formulas and requests for advice to their own routes."""
    when = re.match(r"^(?:结合|根据|按照|看)?("+WHEN+r")(?:的)?(?:数据|读数|情况)?[,，]?", q)
    if when:
        q = q[when.end():]
    verb = VERB.match(q)
    if verb:
        q = q[verb.end():]
    if not when and (when := re.match(r"^("+WHEN+r")的?", q)):
        q = q[when.end():]
    q = re.sub(r"^(?:a股|大a|市场风向标(?:中|里|上))的?", "", q)
    meaning = MEANING.search(q)
    if meaning:
        q = q[:meaning.start()].rstrip(",的")
    elif not verb:
        return None
    current = bool(when or (verb and not meaning and verb[0].startswith(("分析", "解读"))))
    if q == "市场风向标":
        return Request(tuple(TOPICS), current)
    names = SEP.split(q)
    if not 1 <= len(names) <= len(TOPICS) or any(name not in ALIASES for name in names):
        return None
    keys = tuple(ALIASES[n] for n in names)
    if len(set(keys)) != len(keys):
        return None
    return Request(keys, current)


def request(question, history):
    if len(question) > 120:
        return None
    q = _clean(question)
    if result := _request(q):
        return result
    # Follow only consecutive compass turns. Never look past a topic change.
    if not (FOLLOW.fullmatch(q) or q.startswith("那")):
        return None
    prior = None
    for text in [h["text"] for h in history if h.get("role") == "user"][-4:] + [question]:
        if len(text) > 120:
            prior = None
            continue
        q = _clean(text)
        if prior and FOLLOW.fullmatch(q):
            prior = Request(prior.keys, True)
        elif prior and (one := re.fullmatch(r"那么?(.{2,10})", q)) and one[1] in ALIASES:
            prior = Request((ALIASES[one[1]],), prior.current)
        else:
            prior = _request(q)
    return prior


def explain(keys):
    return "\n\n".join(f"**{TOPICS[k][0]}**{TOPICS[k][1]}" for k in keys), []


def definitions(question):
    """Use the existing dictionary for other explicit lists of concepts.

    Skip ambiguous metrics instead of silently choosing an asset or sample.
    Formulas, single-term dictionary lookups and attribution have separate paths.
    """
    if len(question) > 120:
        return None
    q = _clean(question)
    meaning = MEANING.search(q)
    if not meaning:
        return None
    names = SEP.split(VERB.sub("", q[:meaning.start()].rstrip(",的")))
    if not 2 <= len(names) <= 6 or not all(names):
        return None
    metrics = []
    for name in names:
        matches = {key for key, row in CATALOG.items() if name in {
            normalized(label) for label in (row["label"], *METRIC_ALIASES.get(key, ()))
        }}
        # Generic instrument ratios have distinct entries from portfolio estimates.
        if name in ("pe", "市盈率", "pb", "市净率", "pettm", "滚动市盈率"):
            matches = {"pb" if name in ("pb", "市净率") else
                       "pe_ttm" if name in ("pettm", "滚动市盈率") else "pe"}
        if len(matches) != 1:
            return None
        metric = CATALOG[matches.pop()]
        if metric not in metrics:
            metrics.append(metric)
    text = "\n\n".join(f'**{item["label"]}**　{item["description"]}' for item in metrics)
    return text + " [1]", [dict(ref=1, label="站内指标公式与释义", href="/metrics/", date="", count=len(metrics))]


def _readings(store, keys):
    """Prefer same-scope newer observations over a stale commentary snapshot."""
    today = store.now.date().isoformat()
    rows = {}
    for item in store.compass(list(keys), None).facts.get("signals", ()):
        key = item.get("id")
        day = observation_date(item.get("date"))
        if (key in keys and rows.get(key, {}).get("date", "") < day <= today
                and (not item.get("window_end") or observation_date(item["window_end"]) <= today)):
            rows[key] = item
    if not any(k != "companies" and rows.get(k, {}).get("date") != today for k in keys):
        return rows
    fundamentals = store.load(store.out, "market-fundamentals.json")
    # Use the same series as the card. Never use estimates for the historical
    # percentile or compare a partial day's turnover with a full day.
    if isinstance(fundamentals.get("history"), list) and fundamentals["history"]:
        history = [r for r in fundamentals["history"] if isinstance(r, dict)]
        fundamentals = dict(fundamentals, history=history)
        for item in metric_signals(fundamentals, {}, today):
            key = item["id"]
            if key in keys and item["date"] > rows.get(key, {}).get("date", ""):
                rows[key] = item
    if any(k in keys and rows.get(k, {}).get("date") != today for k in ("turnover", "valuation")):
        feed = store.load(store.out, "stock-quotes.json")
        for r in observed_history(fundamentals, feed, store.now):
            if not isinstance(r, dict) or not (day := observation_date(r.get("date"))) or day > today:
                continue
            snapshots = r.get("_snapshots", {})
            if not snapshots:
                continue
            for key, field in (("turnover", "trading_amount"), ("valuation", "pe_ttm")):
                if key not in keys or day <= rows.get(key, {}).get("date", ""):
                    continue
                value = daily_value(r, field)
                if snapshots.get(field) and number(value) and value > 0:
                    item = dict(date=day, snapshot=snapshots[field], value=value)
                    if key == "turnover" and snapshots.get("advancing_pct") == snapshots[field]:
                        item.update(up=r.get("up_count"), down=r.get("down_count"), flat=r.get("flat_count"))
                    rows[key] = item
    return rows


def _turnover(row):
    if row.get("snapshot"):
        breadth = ""
        up, down, flat = (row.get(k) for k in ("up", "down", "flat"))
        if all(type(v) is int and v >= 0 for v in (up, down, flat)) and up + down + flat:
            total = up + down + flat
            if max(up, down) * 2 > total:
                breadth = f'，样本中 {max(up, down)/total:.1%} 的股票{"上涨" if up > down else "下跌"}'
            else:
                breadth = f"，样本中 {up:,} 家上涨、{down:,} 家下跌"
        return f'{row["snapshot"]}，沪深两市成交 {row["value"]/1e8:,.0f} 亿元{breadth}。'
    for key, label in (("amount_comparison", "成交额"), ("volume_comparison", "成交量")):
        ref = row.get(key) or {}
        diff = ref.get("vs_median_pct")
        if not (ref.get("sessions") == 20 and number(diff) and diff >= -100
                and "" < observation_date(ref.get("through")) < row["date"]):
            continue
        status = ("高" if diff > 0 else "低") + f" {abs(diff):.1f}%" if round(diff, 1) else "基本持平"
        up, down = row.get("up"), row.get("down")
        breadth = ""
        if all(type(n) is int and n >= 0 for n in (up, down)) and up + down:
            breadth = "，上涨家数" + ("多于下跌家数" if up > down else "少于下跌家数" if up < down else "与下跌家数相同")
        return f"沪深{label}较前 20 个交易日中位数{status}{breadth}。"
    if number(row.get("amount")):
        return f'沪深成交额为 {row["amount"]/1e8:,.0f} 亿元，缺少可比的近期基准。'


def _financing(row):
    win = (row.get("windows") or {}).get("5") or {}
    balance, cap, ratio = (win.get(k) for k in ("balance_pct", "cap_pct", "change_pp"))
    if (win.get("sessions") == 5 and win.get("through") == row.get("float_date") == row["date"]
            and "" < observation_date(win.get("start")) < row["date"]
            and all(number(x) for x in (balance, cap, ratio))):
        move = ("增加" if balance > 0 else "减少") + f" {abs(balance):.2f}%" if round(balance, 2) else "基本持平"
        text = "近 5 个交易日融资余额" + move
        if cap < balance < 0 and ratio > 0:
            text += "，流通市值降得更快，所以融资占比反而上升"
        elif cap > balance > 0 and ratio < 0:
            text += "，流通市值涨得更快，所以融资占比反而下降"
        return text + "。"
    if number(row.get("balance")):
        delta, prev = row.get("change_yuan"), observation_date(row.get("comparison_date"))
        if number(delta) and prev and prev < row["date"] and round(delta / 1e8, 2):
            return f'融资余额较 {prev} {"增加" if delta > 0 else "减少"} {abs(delta)/1e8:,.2f} 亿元。'
        return f'沪深北未偿还的融资余额为 {row["balance"]/1e8:,.2f} 亿元。'


def _valuation(row):
    if row.get("snapshot"):
        return f'按滚动市盈率估算，每元盈利对应约 {row["value"]:.2f} 元市值（{row["snapshot"].removeprefix("估算 ")}）。'
    hist = row.get("history") or {}
    pct = hist.get("percentile")
    if number(pct) and 0 <= pct <= 100 and hist.get("through") == row["date"]:
        position = "接近历史中位" if 45 <= pct <= 55 else ("高于" if pct > 50 else "低于") + "历史中位"
        return f"盈利样本市盈率在近三年的 {pct:.1f}% 分位，{position}。"
    if number(row.get("pe_ttm")) and row["pe_ttm"] > 0:
        return f'盈利样本滚动市盈率为 {row["pe_ttm"]:.2f} 倍，缺少可比的历史分位。'


def _companies(row):
    counts = row.get("counts") or {}
    start, end = (observation_date(row.get(k)) for k in ("window_start", "window_end"))
    inc, dec = counts.get("增持"), counts.get("减持")
    if (start and start <= row["date"] <= end
            and all(type(v) is int and v >= 0 for v in (inc, dec))):
        return f"收录增持公告 {inc} 条、减持公告 {dec} 条。公告条数无法反映净买入金额。"


FORMAT = dict(turnover=_turnover, financing=_financing, valuation=_valuation, companies=_companies)


def latest(store, keys):
    rows = _readings(store, keys)
    lines, sources = [], []
    for key in keys:
        title = TOPICS[key][0]
        row = rows.get(key)
        if not row or not (text := FORMAT[key](row)):
            lines.append(f"**{title}**　暂无可核实的近期读数。")
            continue
        day = row["date"]
        span = day if day == store.now.date().isoformat() else "最新可核实至 " + day
        if key == "companies":
            day = row["window_end"]
            span = row["window_start"] + " 至 " + day
        ref = len(sources) + 1
        label = "股东增减持公告" if key == "companies" else title
        sources.append(dict(ref=ref, label=label, date=day, count=1, href="/#overview"))
        lines.append(f"**{title}**　{span}，{text} [{ref}]")
    return "\n\n".join(lines), sources
