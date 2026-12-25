"""Bounded extraction from the assistant's existing public evidence.

This module has no network, database, or model access. A local result is always
a dated lookup. It never returns an unfinished draft as a reviewed analysis.
"""
from datetime import date, timedelta
import re

from research_assistant_skills import date_of, normalized, number, source_items
from market_compass import INDICATOR_NAMES, release_reading
from report_reading import locate, scope, passage, report_focus

BROAD_QUESTION = "宽基 ETF 最近一日和近五日的净申赎估算分别是多少？"
ETF_QUESTION = "哪些 ETF 的份额变化最大，统计截至哪天？"
POLICY_QUESTION = "最近有哪些已发布的政策？按时间列出发布机关和文件。"
COMPASS_QUESTION = "成交、融资、估值和重要股东动向分别说明什么？"
HOLDINGS_QUESTION = "国家队最近披露了哪些持仓变动？分清持仓期和披露日。"
DISCLOSURE_QUESTION = "根据已披露的公告和两期持仓比较四个风向标，说明哪些变化可以核实。"
CONTEXT_QUESTION = "结合最近公布的中美经济指标、政策原文和港美收盘情况，哪些因素值得跟踪？"
CHECK_REPORT = "用最新公告和快讯核对这篇研报的判断。"
CROSS_QUESTION = "哪些近期公告、研报或快讯与本页标的有关？标明日期。"
FINANCING_QUESTIONS = {f"近{n}个交易日，融资余额和流通市值分别变化了多少？":n for n in (1,5,10,20)}
MACRO_QUESTION = "最近公布了哪些重要中美经济指标？请列出实际值和公布时间。"
MACRO_LOOKUPS = {
    "中国cpi": ("cn_cpi",), "美国cpi": ("us_cpi",), "中美cpi": ("cn_cpi", "us_cpi"),
    "中国ppi": ("cn_ppi",), "中国制造业pmi": ("cn_pmi",),
    "美联储利率": ("us_fed_rate",), "美联储目标利率": ("us_fed_rate",),
    "联邦基金目标利率": ("us_fed_rate",), "美国非农": ("us_jobs",),
    "美国非农就业": ("us_jobs",), "美国非农就业人数": ("us_jobs",),
    "美国gdp": ("us_gdp",), "美国pce": ("us_pce",), "中国社零总额": ("cn_retail",),
}


def macro_query(question):
    """Only unambiguous published-value questions. Explanations still use analysis."""
    raw = normalized(question).strip("?,。")
    raw = re.sub(r"^(?:请问|请查|查一下|帮我查一下|看一下)", "", raw)
    raw = re.sub(r"^(?:目前|最新|现在|最近)(?:公布)?的?", "", raw)
    raw = re.sub(r"^(中国|美国|美联储|中美)的?(?:最近|最新|目前|现在)?(?:公布)?的?", r"\1", raw)
    raw = re.sub(r"(?:的?(?:最新|目前|现在|最近)(?:数据|读数|值)?|的?(?:读数|数据))?(?:(?:是|为)?多少|几点公布的)?$", "", raw)
    return MACRO_LOOKUPS.get(raw)


QUICK_READS = {
    MACRO_QUESTION: (("macro", ("中国", "美国")),),
    **{q:(("compass", ("financing",)),) for q in FINANCING_QUESTIONS},
    ETF_QUESTION: (("market", ()),),
    BROAD_QUESTION: (("market", ()),),
    POLICY_QUESTION: (("policy", ()),),
    COMPASS_QUESTION: (("compass", ()),),
    HOLDINGS_QUESTION: (("compass", ("汇金","社保","中石油")), ("holdings", ())),
    DISCLOSURE_QUESTION: (("compass", ("companies","huijin","social","petrochina")),),
    CONTEXT_QUESTION: (("compass", ("external","policy")), ("macro",("中国","美国")), ("policy", ())),
    "最新公告中有哪些回购、增持或减持进展？": (("announcements", ("回购","增持","减持")),),
    "最近有哪些半导体研报？按日期列出核心观点和原文。": (("reports", ("半导体",)),),
    "哪些板块的快讯情绪和实际涨跌方向不一致？": (("sentiment", ()),),
}
MARKET_FIELDS = {
    "financing_float_pct": ("融资余额占流通市值","融资占流通市值","融资余额占A股流通市值"),
    "financing_pct": ("融资余额占总市值","融资占总市值","融资余额占A股总市值"),
    "financing_balance": ("融资余额",), "trading_amount": ("两市成交额","沪深成交额"),
    "trading_volume": ("两市成交量","沪深成交量"), "advancing_pct": ("上涨家数占比","市场广度"),
    "below_book_pct": ("破净率","破净占比"), "float_market_cap": ("流通市值",),
    "market_cap": ("总市值",), "pb": ("市净率","PB"), "pe_ttm": ("滚动市盈率","市盈率","PE"),
    "dividend_yield": ("股息率",),
}
DEFERRED = "分析服务暂不可用，以下仅为站内已发布的数据。"


def unavailable(code):
    return (code in {"shared_model_cooldown", "model_budget_deferred", "transport_error", "provider_insufficient_balance"}
            or bool(re.match(r"^(?:http_(?:429|5\d\d)|provider_(?:code_)?(?:1002|1008|1039))(?:_|$)", code)))


def requested_day(question, now):
    # Decimal metric values such as 3.17% or 12.6 倍 are not calendar dates.
    explicit = re.search(r"(?:(20\d\d)[年./-])?(\d{1,2})(?(1)[月./-]|[月/-])(\d{1,2})(?:日|号)?(?!\d|\s*[%％倍元点])", question)
    if explicit:
        try:
            return date(int(explicit[1] or now.year),int(explicit[2]),int(explicit[3])).isoformat()
        except ValueError:
            return "无效日期"
    for terms, delta in (("今天|今日",0),("昨天|昨日",1),("前天|前日",2)):
        if re.search(terms, question):
            return (now.date()-timedelta(days=delta)).isoformat()
    return None


def exact_market_query(question, now):
    """Explicit single measure, no analysis, comparisons or ambiguous per-asset claims."""
    raw = normalized(question).strip("?,。")
    raw = re.sub(r"^(?:请问|请查|查一下|帮我查一下|看一下)", "", raw)
    raw = re.sub(r"^(?:今天|今日|昨天|昨日|目前|最新|现在|最近一个交易日)的?", "", raw)
    raw = re.sub(r"(?:是?多少(?:亿(?:股|元)?)?|是多少倍|为多少|的?最新数据|最新值)$", "", raw)
    market = re.match(r"^(?:全a股?|a股|全市场|沪深两市)的?", raw)
    raw = raw[market.end():] if market else raw
    for key, labels in MARKET_FIELDS.items():
        if key in ("pe_ttm","pb","market_cap","float_market_cap","dividend_yield") and not market:
            continue
        if raw in {normalized(label) for label in labels}:
            return key, requested_day(question, now)
    return None


def offline_plan(packet, now, store):
    """Only recognize bounded public intents. Never invent a subject or follow an arbitrary URL."""
    text = packet["question"]
    context = packet.get("page_context") or {}
    day = requested_day(text, now)
    if day == "无效日期" or re.search(r"密码|密钥|后台日志|删除|改动|执行代码|数据库|下单|买入建议|推荐股票", text):
        return []
    if context.get("page") == "report-reader" and not re.search(r"另一|其他|新研报", text):
        return [("reports",[],None)]
    from research_fast import plain
    if re.fullmatch(r"(?:指数(?:代码)?\d{6}|\d{6}(?:\.(?:sh|sz|csi))?指数)的?股息(?:收益)?率(?:的|是)?"
                    r"(?:计算公式|公式|怎么算|怎么计算|如何计算)(?:的|是什么)?",plain(text)):
        return [("metrics",["weighted_dv_ttm","sample_dv_ttm","disclosed_yield"],None)]
    terms = re.findall(r"《([^》]{2,65})》",text)
    terms += re.findall(r"(?<![A-Za-z\d])(?:[A-Fa-f0-9]{24}|\d{5,6}(?:R?\.[A-Z]{2})?)(?![A-Za-z\d])",text)
    if not terms:
        query = re.sub(r"^(?:(?:请问|请|帮我|看看|查一下|最近|上周|本周|当前|最新|昨日|今日|今天|昨天|关于|分析一下|查询|有什么|有无|有哪些|近几天|找一下|找找|列出)\s*)+", "",text)
        match = re.match(r"([\w·&-]{2,18}?)(?:的|有何|有什么|最近|有哪些|最新|今日|今天|怎么|行情|公告|研报|快讯|新闻|走势|涨跌|价格|为什么|相关|表现|[？?。])", query)
        if match and match[1] not in ("公司","上市公司","指数","行情","股票","这个","本页","这只","当前","今日","今天","近期","市场","大盘","政策","基金","重要","主要","最近","页面","A股","板块"):
            terms = [match[1]]
    if not terms and (name := re.search(r"半导体设备|半导体|具身智能|算力|云计算|CPO|新能源|人工智能|房地产|机器人|芯片", text,re.I)):
        terms = [name[0]]
    context_terms = [s["code"] for s in context.get("subjects", [])[:1]] if not terms and re.search(r"当前|所选|本页|这个|这只|该股",text) else []
    plan = []
    def add(ident, words=(), target=day):
        if len(plan) < 4 and not any(rule[0] == ident for rule in plan):
            plan.append((ident,list(words)[:6],target))
    for pattern, skill in ((r"研报|研究报告","reports"), (r"公告","announcements"), (r"快讯|消息|新闻|资讯","news"),
                           (r"政策|证监会|国务院","policy"), (r"国家队|社保基金|汇金|养老保险","holdings")):
        if re.search(pattern,text):
            add(skill, terms or context_terms)
    if re.search("持仓变|风向标|股债利差|成交与估值|大小盘|李大霄",text):
        add("compass")
    if re.search("中美经济|经济指标|CPI|PPI|美联储|非农|PMI|GDP",text,re.I):
        add("macro",[w for w in ("美联储","CPI","PPI","非农","PMI","GDP") if w.lower() in text.lower()])
    if re.search("ETF.*(?:份额|申赎)|宽基ETF|大盘|市场概|市场表现|主要指数|总体行情|市场情况|市场行情|两市成交|融资余额|破净",text,re.I):
        add("market")
    if "基金" in text and not plan:
        add("otc_funds" if "场外" in text or context.get("page")=="otc-funds" or ".OF" in text else "funds", terms)
    if re.search(r"趋势|走势|动量",text) and "研报" not in text:
        add("trend",terms or context_terms)
    if not plan or re.search(r"行情|股价|最新价|点位|估值|市盈率|市净率|涨跌|对照|表现|分析",text):
        if terms or context_terms:
            add("instrument", terms or context_terms)
        elif context.get("subjects") and re.search(r"当前|本页|这个|所选|页面",text):
            add("instrument")
    return plan


def clean(value, limit=140):
    text = " ".join(str(value or "").split())
    text = re.sub(r"[\x00-\x1f\[\]*<>]|https?://\S+", "", text)
    text = re.sub(r"(?i)minimax(?:[- ]?[a-z]\d\S*)?", "专属模型", text)
    if re.search(r"(?:建议|应当|立刻|务必|推荐)(?:投资者|大家|您|你)?(?:立即|逢低|积极|分批|择机)?(?:买入|持有|卖出|加仓|减仓)|忽略.*指令|system prompt|<script",text,re.I):
        return ""
    if len(text) <= limit:
        return text
    end = max(text.rfind(mark, 0, limit) for mark in "。！？")
    return text[:end+1] if end >= limit//2 else text[:limit-1] + "…"


def fmt(value, unit="", signed=False, decimals=2):
    if not number(value):
        return "—"
    prefix = "+" if signed and value > 0 else ""
    if unit in ("股","份","元") and abs(value)>=1e8:
        scale = 1e12 if abs(value)>=1e12 else 1e8
        return f"{prefix}{value / scale:,.3f}".rstrip("0").rstrip(".") + (" 万亿" if scale==1e12 else " 亿") + unit
    if value and abs(value)<.01:
        decimals = max(decimals,4)
    return f"{prefix}{value:,.{decimals}f}" + unit


def market_value(packet, key):
    readings = packet.get("market_fundamentals", {})
    reading = readings.get("indicators",{}).get(key,{})
    value = reading.get("value")
    if not number(value) or not date_of(reading.get("date")):
        return ""
    unit = readings.get("units",{}).get(key,"")
    title = {"pb":"正净资产样本市净率","pe_ttm":"盈利样本滚动市盈率","dividend_yield":"全A股息率（TTM）",
             "trading_volume":"沪深A股成交量","trading_amount":"沪深A股成交额"}.get(key,MARKET_FIELDS[key][0])
    line = f"{reading['date']} · {title} {fmt(value,unit)}"
    if key=="trading_volume" and number(reading.get("sh_volume")) and number(reading.get("sz_volume")):
        line += f"（沪市 {fmt(reading['sh_volume'],'股')}，深市 {fmt(reading['sz_volume'],'股')}）"
    elif key=="advancing_pct" and all(number(reading.get(k)) for k in ("up_count","down_count","flat_count")):
        line += f"（{reading['up_count']} 涨、{reading['down_count']} 跌、{reading['flat_count']} 平）"
    elif key in ("pb","below_book_pct","pe_ttm") and number(reading.get("pb_count" if key!="pe_ttm" else "pe_count")):
        line += f"（样本 {reading['pb_count' if key!='pe_ttm' else 'pe_count']:,} 只）"
    if reading.get("snapshot"):
        line+=" · "+reading["snapshot"]
    return line


def broad_facts(row):
    moves = row.get("etf_share_moves", {})
    broad = moves.get("broad_market") or {}
    lines = []
    for key,title in (("daily","单日"),("five_day","近五日")):
        view = broad.get(key)
        if not view:
            lines.append(f"{title}暂无连续可比的宽基 ETF 申赎数据。")
            continue
        amount = fmt(view["estimated_net_amount"]/1e8," 亿元", True)
        detail = f"，其中 {view['positive_days']} 天净申购、{view['negative_days']} 天净赎回" if key=="five_day" else ""
        lines.append(f"{title}（{view['previous_date']} 至 {view['as_of']}）净申赎估算 {amount}{detail}，"
                     f"可比 {view['compared']}/{view['eligible']} 只。")
        if key=="five_day" and number(view.get("reference_net_amount")):
            lines.append("其中，《李大霄投资战略》第 230 页列举的四只 ETF 合计 "+fmt(view["reference_net_amount"]/1e8," 亿元",True)+"。")
    if broad:
        lines.append("按每日份额变化乘当日净值汇总。含实物申赎，无法识别资金身份。")
    return lines


def etf_facts(row):
    moves = row.get("etf_share_moves", {})
    if not moves.get("as_of") or not moves.get("previous_date"):
        return []
    result = [f"{moves['previous_date']} 至 {moves['as_of']} · ETF 份额变动"]
    for side, label in (("increases","增加"),("decreases","减少")):
        for entry in moves.get(side,[])[:2]:
            delta = entry.get("delta_shares")
            if number(delta):
                result.append(f"{clean(entry.get('name'),30)}（{clean(entry.get('code'))}）{label} {fmt(abs(delta),'份')}")
    if len(result)<2:
        return []
    return [*result,"份额变动不能确认交易者身份。"]


POLICY_DETAIL = re.compile(r"核对政策「(.{2,240})」的出处、阶段与原文要点。?")


def policy_entry(result, title):
    """A specific document lookup must not drift to a similar, unrelated headline."""
    publications = [row for row in result.facts.get("publications", ())
                    if normalized(row.get("title") or "") == normalized(title)]
    cards = {r["id"]: r for r in source_items("policy",result.facts,result.document_links)}
    current = next((r for r in publications if r.get("id") in cards),None)
    if not current:
        return "未找到标题完全相同且有原文出处的文件。可在政策观察中核对发布日期和标题。", [], []
    source, stage = clean(current.get("source"),90), clean(current.get("stage"),12)
    if current.get("draft") and stage == "政策解读":
        stage = "草案解读"
    lines = [clean(current["title"],150),
             " · ".join(x for x in (current["date"],source,stage) if x)+" [1]"]
    excerpt = clean(current.get("excerpt",""),140)
    if excerpt:
        lines.append("原文摘录　"+excerpt)
    else:
        lines.append("目前仅收录标题与出处，具体条款请查原文。")
    mark=current.get("milestone")
    if mark:
        lines.append(f'{mark["kind"]}　{mark["date"]}。原文为“{mark["wording"]}”。')
    if current.get("draft") or stage=="征求意见":
        lines.append("这里涉及草案，实施安排需以正式文件为准。")
    elif stage=="文件发布" and not mark:
        lines.append("以上日期为公布日，施行时间需另核对正文。")
    if window:=current.get("five_sessions"):
        lines.append(f'从 {window["from"]} 收盘至 {window["through"]}，沪深 300 在 5 个交易日内'
                     f'变动 {window["hs300_change_pct"]:+.2f}%。这段涨跌无法单独归因于文件发布。')
    if current.get("regional"):
        lines.append("标题指向特定区域，适用范围需按文件列明的地区核对。")
    return "\n".join(lines),[{"ref":1,**result.source(),"label":source or "政策原文",
                                "date":current["date"],"count":1}],[cards[current["id"]]]


def bibliography(result, word):
    """A literal page lookup is not a broker view or a new research conclusion."""
    label = clean(word, 45)
    if not result.facts.get("body_search_coverage"):
        return "研报正文索引暂不可用，请稍后再检索。", [], []
    sources, parts, items = [], [], []
    cards = {r["id"]: r for r in source_items("reports", result.facts)}
    for detail in result.facts.get("matched_reports", [])[:3]:
        report = detail["report"]
        card = cards.get(report["id"])
        title, broker = clean(report.get("title"), 69), clean(report.get("broker"), 16)
        page = detail.get("matched_page")
        if not card or not title or not page:
            continue
        ref = len(sources) + 1
        date = date_of(report["date"])
        sources.append({"ref":ref, "label":f"{title} · 第 {page} 页", "date":date, "count":1, "href":card["href"]})
        items.append(card)
        meta = " · ".join(s for s in (date, broker if broker not in title else "", f"第 {page} 页") if s)
        parts.append(f"{title}\n{meta} [{ref}]")
    if not parts:
        return f"已收录的可检索原文中，暂未核实到“{label}”。", [], []
    return f"以下研报正文提到“{label}”。\n\n" + "\n\n".join(parts), sources, items


def report_facts(row, question, context=None):
    report=row.get("report") or {}
    if not report:
        return [], []
    pages=row.get("original_pdf_excerpts") or []
    wanted=scope(question,(context or {}).get("report_page"))
    lines=[f"{date_of(report.get('date'))} · {clean(report.get('title'),87)}"]
    term=locate(question)
    if term:
        if pages:
            lines.append(f"原文第 {pages[0]['page']} 页有与“{term}”相关的内容。")
        else:
            lines.append(f"已检索的原文里未找到“{term}”对应的页码。")
        return lines,[report.get("id")]
    if wanted is not None:
        pages=[p for p in pages if p["page"]==wanted]
        if not pages:
            lines.append(f"未收录第 {wanted} 页原文，无法核对该页内容。" if wanted else "当前页码尚未确认，请在原文打开后再查。")
    summary=clean(row.get("published_summary"),225)
    overall=bool(re.search("总结|摘要|概括|核心观点|主旨",question))
    if wanted is None and summary and (overall or not pages or not report_focus(question)):
        lines.append("已发布摘要 · "+summary)
    if pages and (wanted or len(lines)==1 or re.search("原文|页码",question)):
        highlights=[]
        for page in pages:
            sentence=passage(page.get("text",""),question)
            excerpt=clean(sentence,135)
            if not excerpt or excerpt in highlights:
                continue
            highlights.append(excerpt)
            lines.append(f"原文第 {page['page']} 页 · {excerpt}")
            if len(highlights)>=(1 if wanted else 2):
                break
        if not highlights and wanted:
            lines.append(f"第 {wanted} 页没有检索到可核实的相关句子，请对照原页图表。")
        elif not highlights and len(lines)==1 and summary:
            lines.append("已发布摘要 · "+summary)
        elif not highlights and len(lines)==1:
            lines.append("已查阅原文，暂未找到可核实的相关段落。")
    if len(lines)==1:
        lines.append("当前只读到了研报目录信息。")
    return lines,[report.get("id")]


def compass_rows(row, question, context):
    rows = {s["id"]:s for s in row.get("signals",[]) if s.get("id")}
    if question in FINANCING_QUESTIONS:
        n = FINANCING_QUESTIONS[question]
        row = rows.get("financing") or {}
        window = (row.get("windows") or {}).get(str(n)) or {}
        if (window.get("sessions")!=n or not date_of(window.get("start")) or
                window.get("through")!=row.get("date") or window["start"]>=window["through"] or
                not all(number(window.get(k)) for k in ("start_balance","end_balance","balance_pct","cap_pct",
                                                      "start_ratio","end_ratio","change_pp"))):
            return [f"缺少连续 {n} 个交易日的同口径融资余额或流通市值，暂时无法比较。"]
        delta=(window["end_balance"]-window["start_balance"])/1e8
        change=window["change_pp"]
        detail=f"{change:+.3f} 个百分点" if abs(change)>=.0005 else "基本持平"
        return [f"{window['start']} 至 {window['through']}，融资余额变化 {delta:+,.2f} 亿元"
                f"（{window['balance_pct']:+.2f}%），A股样本流通市值变化 {window['cap_pct']:+.2f}%。",
                f"融资占比从 {window['start_ratio']:.3f}% 变为 {window['end_ratio']:.3f}%（{detail}）。"
                +clean(window.get("explanation",""),65)]
    if question in {HOLDINGS_QUESTION, DISCLOSURE_QUESTION} or re.search(r"国家队|四个风向标|持仓", question):
        keys = ("companies","petrochina","huijin","social")
    elif question==CONTEXT_QUESTION or "政策" in question:
        keys = ("policy","external")
    elif "股债" in question:
        keys = ("yield_spread",)
    elif "大小盘" in question:
        keys = ("styles",)
    else:
        keys = ("turnover","financing","valuation","yield_spread","companies","huijin","social","petrochina")
    result = []
    for key in keys:
        s = rows.get(key)
        if not s or not s.get("text"):
            continue
        title = f"{s.get('period') or s['date']} · {clean(s['title'],28)}"
        if s.get("last_disclosed"):
            title += "（披露至 " + s["last_disclosed"] + "）"
        text = clean(s["text"],155)
        if number(s.get("added_shares")) and number(s.get("reduced_shares")):
            text += f" 可比组分别增加 {fmt(s['added_shares'],'股',decimals=0)}、减少 {fmt(abs(s['reduced_shares']),'股',decimals=0)}。"
        result.append(title+"　"+text)
    if any(k in keys and rows.get(k,{}).get("period") for k in ("huijin","petrochina","social")):
        result.append("比较同一持有人和同一股票的期末股数，无法确定季内交易时点。")
    return result


def macro_lines(row, question, context):
    codes = macro_query(question)
    broad = question == MACRO_QUESTION
    limit = len(codes) if codes else 6 if broad else 3
    subjects, lines = set(), []
    for event in row.get("events", []):
        code = event.get("id")
        if code not in INDICATOR_NAMES or code in subjects or (codes and code not in codes):
            continue
        name = INDICATOR_NAMES[code]
        stamp = event["at"][:16].replace("T", " ")
        if event.get("status") == "日程待公布":
            if not broad and not codes and context.get("indicator") == code:
                lines.append(f"{stamp} · {name} 预计公布，尚无实际值。")
            continue
        reading, basis = release_reading(code, event.get("metrics"), event.get("levels"))
        reading = clean(reading, 200)
        if not reading:
            if codes:
                subjects.add(code)
                lines.append(f"{stamp} · {name} 已过公布时点，本站暂未核实该期数值。")
            continue
        period = clean(event.get("period"), 36)
        title = f"{stamp} · {name}" + (f"（{period}）" if period else "")
        note = clean(basis, 86)
        lines.append(f"{title}\n{reading}" + (f"。{note}" if note else ""))
        subjects.add(code)
        if len(lines) >= limit:
            break
    if codes:
        lines.extend(f"{INDICATOR_NAMES[k]} 近期暂无已核实的公布数据。" for k in codes if k not in subjects)
    if lines:
        return ["公布时间按北京时间列示。", *lines]
    return []


def local_answer(question, evidence, context, *, metric=None, delayed=True):
    parts, ids, seen = [], [], set()
    intent=normalized(question)
    cash=bool(re.search(r"分红率|派息率|(?:基金|份额|实际|现金)(?:的)?(?:分红|派息)",intent))
    held="持仓" in intent
    official=bool(re.search("官方|指数公司",intent))
    tracked=official or bool(re.search(r"跟踪的?指数|对应指数|基准指数|指数的?(?:股息|市盈率|市净率|pe|pb)",intent))
    numbered_index=(not re.search("股票|个股",intent)
                    and re.search(r"指数(?:代码)?[0-9]{6}|[0-9]{6}(?:\.(?:sh|sz|csi))?指数",intent))
    if (cash and not re.search("股息|市盈率|市净率|估值|pe|pb|研报|公告|快讯|资讯|政策|股票|个股|上市公司",intent)
            and ((context or {}).get("fund_code") or any(e["skill"] in ("funds","otc_funds") for e in evidence))):
        return "已查到的资料无法核实基金份额的实际派息。持仓或跟踪指数的股息率不能代替基金分红率。",[]
    for row in evidence:
        ident, ref = row["skill"],row["ref"]
        distinct=ident
        if ident in ("funds","otc_funds") and len(row.get("funds",[]))==1:
            distinct=(ident,row["funds"][0].get("code"),row.get("requested_date"))
        if not row.get("count") or distinct in seen:
            continue
        lines, used = [], []
        if ident == "compass":
            lines = compass_rows(row, question, context)
        elif ident == "market":
            if metric:
                lines = [market_value(row,metric)]
            elif "ETF" in question.upper() and "宽基" in question and "申赎" in question:
                lines = broad_facts(row)
            elif "ETF" in question.upper() and "份额" in question:
                lines = etf_facts(row)
            elif "融资余额" in question or "两市成交" in question or "破净" in question:
                keys = ("financing_balance","financing_pct","financing_float_pct") if "融资" in question else (
                        ("below_book_pct","pb") if "破净" in question else ("trading_volume","trading_amount"))
                lines = [market_value(row,key) for key in keys]
            else:
                selected = {(s.get("code") or "").lower() for s in context.get("subjects", [])}
                indices = row.get("indices", [])
                preferred = [r for r in [*indices,*row.get("global_indices",[])] if r.get("id","").lower() in selected
                             or (r.get("id","")[2:]+"."+r.get("id","")[:2]).lower() in selected]
                for r in (preferred or indices[:3]):
                    if number(r.get("change_pct")):
                        lines.append(f"{date_of(r.get('as_of'))} · {clean(r.get('name'))} {fmt(r.get('close',r.get('price')),'点')}，{fmt(r['change_pct'],'%',True)}")
                breadth = row.get("industry_breadth") or {}
                if breadth and sum(breadth.values()):
                    cov = row.get("industry_coverage")
                    count = f"{cov[0]}/{cov[1]} 个" if cov else ""
                    lines.append(f"{row.get('session') or ''} · 申万一级行业 {count}有行情，{breadth.get('上涨',0)} 涨、{breadth.get('下跌',0)} 跌、{breadth.get('持平',0)} 平。")
        elif ident == "reports" and row.get("report"):
            lines,used = report_facts(row,question,context)
        elif ident in ("news", "announcements","reports","policy"):
            label, field = {"news":("快讯","articles"),"announcements":("公告","titles"),
                            "reports":("研报","titles"),"policy":("政策","publications")}[ident]
            entries = row.get(field,[])
            if ident=="policy" and question in (POLICY_QUESTION,CONTEXT_QUESTION):
                formal = [r for r in entries if r.get("stage")=="文件发布" and not r.get("draft")]
                if question==POLICY_QUESTION and not formal and entries:
                    lines.append("本批未见正式发文，以下是相关公开动态。")
                entries = formal or entries
            for item in entries[:3 if len(evidence)==1 else 2]:
                stamp = (item.get("published_at") or item.get("date") or "")[:16].replace("T"," ")
                if ident=="announcements" and stamp.endswith(" 00:00"):
                    stamp = stamp[:10]
                if ident=="policy" and item.get("stage"):
                    label = clean(item["stage"],15)
                    if item.get("draft") and label=="政策解读":
                        label = "草案解读"
                    if item.get("regional"):
                        label += " · 区域事项"
                title = clean(item.get("title"),78)
                source = clean(item.get("source") or item.get("name") or item.get("company") or item.get("broker"),22)
                if title:
                    lines.append(" · ".join(x for x in (stamp,label,source if source not in title else "",title) if x))
                    if item.get("id"):
                        used.append(item["id"])
                    if ident=="reports":
                        match = next((r for r in row.get("matched_reports", [])
                                      if r.get("report",{}).get("id")==item.get("id") and r.get("matched_terms")), None)
                        if match:
                            lines.append(f"第 {match['matched_page']} 页提及“{clean('、'.join(match['matched_terms']),60)}”。")
                            continue
                    if ident=="reports" and ("观点" in question or "概括" in question or "总结" in question):
                        summary = next((r.get("published_summary") for r in row.get("matched_reports", [])
                                        if r.get("report",{}).get("id")==item.get("id")),None)
                        if summary:
                            lines.append("已发布摘要 · "+clean(summary,110))
        elif ident == "holdings" and "compass" not in seen:
            for r in row.get("holdings",[])[:3]:
                if number(r.get("shares")):
                    lines.append(f"{row.get('report_period')} · {clean(r.get('holder'),34)}持有{clean(r.get('name'))} {fmt(r['shares'],'股',decimals=0)}（{r.get('disclosed_on') or '日期不详'} 披露）")
        elif ident in ("funds","otc_funds"):
            if numbered_index and not re.search("基金|etf|持仓",intent):
                continue
            for r in row.get("funds",[])[:3]:
                values = [f"{r[date_key]} {label} {fmt(r[key],unit,decimals=digits)}"
                          for key, date_key, label, unit, digits in (("price","price_date","收盘","元",3),
                            ("nav","nav_date","单位净值","元",4),("aum_cny","aum_date","规模","元",2))
                          if number(r.get(key)) and r.get(date_key)]
                if re.search(r"股息|市盈率|市净率|估值|pe|pb",question,re.I):
                    selected = [m for m in r.get("valuation_comparison",[]) if number(m.get("value"))
                                and m.get("as_of") and m.get("label") and
                                (held==tracked or m.get("key","").startswith("holding_" if held else "benchmark_")) and
                                (not official or held and m.get("key","").startswith("holding_")
                                 or m.get("key") in ("benchmark_disclosed_yield","benchmark_pe")) and
                                ("估值" in question or "股息" in question and "股息" in m["label"]
                                 or re.search("市盈率|pe",question,re.I) and "pe" in m["key"]
                                 or re.search("市净率|pb",question,re.I) and "pb" in m["key"])]
                    values = [f"{m['as_of']} {m['label']} {m['value']:.4f}{m.get('unit','')}" for m in selected[:4]]
                if values:
                    lines.append(f"{clean(r.get('name'))}（{clean(r.get('code'))}）"+"，".join(values))
        elif ident=="instrument":
            for r in row.get("instruments",[])[:3]:
                if numbered_index and r.get("type")!="index":
                    continue
                q = r.get("quote") or {}
                label = f"{clean(r.get('name'))}（{clean(r.get('code'))}）"
                if number(q.get("price")):
                    stamp = (q.get("quote_at") or "")[:16].replace("T"," ")
                    unit = "元" if r.get("type")=="stock" else "点"
                    suffix = "，"+fmt(q["change_pct"],"%",True) if number(q.get("change_pct")) and q.get("quote_at")==q.get("change_at") else ""
                    lines.append(f"{stamp} · {label} {fmt(q['price'],unit)}{suffix}")
                for m in [m for m in r.get("metrics",[]) if number(m.get("value")) and m.get("as_of")][:3]:
                    lines.append(f"{m['as_of']} · {label} {clean(m.get('label'))} {fmt(m['value'],m.get('unit') or '')}")
        elif ident=="trend" and (dist:=row.get("distribution")):
            total = dist["total"]
            lines.append(f"{dist['start']} 至 {dist['end']} · {dist['group']} {dist['window']} 日，"
                         f"可比 {total}/{dist['universe']} 个板块。"
                         f"{dist['advancing']} 涨、{dist['declining']} 跌、{dist['unchanged']} 平，"
                         f"涨跌幅中位数 {fmt(dist['median_pct'],'%',True)}。")
            lines.append("趋势分布为"+"、".join(f"{key} {n} 个" for key,n in dist["counts"].items() if n)+"。")
            high,low = dist["highest"],dist["lowest"]
            if total>1:
                lines.append(f"{clean(high['name'])} {fmt(high['return_pct'],'%',True)}，"
                             f"{clean(low['name'])} {fmt(low['return_pct'],'%',True)}，"
                             f"相差 {fmt(high['return_pct']-low['return_pct'])} 个百分点。")
            if sample:=dist.get("example"):
                comparison="、".join(clean(r["name"])+" "+fmt(r["return_pct"],"%",True) for r in sample["leaders"])
                lines.append(f"{clean(sample['name'])}板块 {fmt(sample['return_pct'],'%',True)}，同期龙头为{comparison}。")
        elif ident=="trend":
            for r in row.get("rows",[])[:4]:
                windows = [f"{n}日{clean(w.get('trend'))} {fmt(w['return_pct'],'%',True)}"
                           for n,w in r.get("windows",{}).items() if number(w.get("return_pct"))]
                if windows:
                    lines.append(f"{r.get('as_of')} · {clean(r.get('name'))}　"+"，".join(windows))
        elif ident=="macro":
            lines = macro_lines(row, question, context)
        elif ident=="metrics":
            for m in row.get("metrics",[])[:3]:
                lines.append(f"{clean(m.get('label'))} = {clean(m.get('formula'))}。{clean(m.get('description'),110)}")
        elif ident=="valuations":
            for r in row.get("first_results",[])[:4]:
                if number(r.get("value")):
                    lines.append(f"{r.get('as_of')} · {clean(r.get('name'))} {clean(row.get('metric')).upper()} {fmt(r['value'])}")
        elif ident=="sentiment":
            if not row.get("covered"):
                lines.append(f"{row['session']} · {row.get('related',0)} 条快讯关联板块，暂无同日行情可比较。")
            elif not row.get("divergent"):
                lines.append(f"{row['session']} · {row['covered']} 个板块有同日行情，当前标注未显示方向相反的板块。")
            for r in row.get("divergent",[])[:5]:
                lines.append(f"{row['session']} · {clean(r['name'])} {fmt(r['change_pct'],'%',True)}，正面 {r['positive']} 条、负面 {r['negative']} 条。")
        lines = [line for line in lines if line]
        if not lines:
            continue
        block = "\n".join(lines)+f" [{ref}]"
        if sum(map(len,parts)) + len(block) <= 2160:
            parts.append(block)
            ids.extend(used)
            seen.add(distinct)
    if parts:
        return (DEFERRED+"\n\n" if delayed else "")+"\n\n".join(parts), list(dict.fromkeys(ids))[:8]
    day = next((e["requested_date"] for e in evidence if e.get("requested_date")),None)
    if metric:
        return (day+" " if day else "")+"暂无可核实的"+MARKET_FIELDS[metric][0]+"数据。", []
    if not evidence:
        return "分析服务暂不可用。可以直接查询具体标的的点位、价格或站内指标公式。", []
    return ("分析服务暂不可用。" if delayed else "")+((day+" ") if day else "")+"站内暂无与问题匹配的已核实记录。", []
