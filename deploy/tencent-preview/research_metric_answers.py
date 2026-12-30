"""Exact historical metric lists, including interactive clarification.

This path has no planner. Resolve each requested name once and preserve the
input order, even if a name, the history service, or a column is unavailable.
Analytical questions remain with the research tools.
"""
from dataclasses import dataclass, replace
from datetime import date
import re

from research_assistant_skills import normalized
import research_series as series
import research_windows as windows
import research_visuals as visuals

METRICS = {
    "滚动市盈率":"pe_ttm", "市盈率ttm":"pe_ttm", "市盈率":"pe", "市净率":"pb",
    "pe(ttm)":"pe_ttm", "pe-ttm":"pe_ttm", "pettm":"pe_ttm", "pe":"pe", "pb":"pb",
    "股息率ttm":"dv_ttm", "股息率":"dv_ttm", "股息收益率":"dv_ttm", "市销率":"ps_ttm",
    "收盘价":"close", "收盘点位":"close", "点位":"close", "股价":"close", "收盘":"close",
    "成交量":"volume", "成交额":"amount", "流通市值":"float_mv", "总市值":"market_cap",
    "市值":"market_cap", "换手率":"turnover_rate", "每日涨跌幅":"change_pct", "日涨跌幅":"change_pct",
    "融资余额":"financing_balance", "单位净值":"unit_nav", "累计净值":"accum_nav", "净值":"unit_nav",
    "折溢价率":"premium_pct", "开盘价":"open",
}
METRIC = re.compile("|".join(map(re.escape, sorted(METRICS, key=len, reverse=True))))
SEPARATOR = re.compile(r"[,、;/+&]|以及|还有|和|与|及|跟(?!踪)")
INTRO = re.compile(r"^(?:(?:能不能|能否|请问|请你|请|麻烦|帮忙|帮我|帮忙查|给我|把|对比|比较|想知道|我想看|"
                   r"查一查|查下|查询|查看|查|看一下|看看|看下|看|列出|展示|画出|画|统计|显示|分别)(?:一下|下)?)+")
YEAR = re.compile(r"(?<![\d.])((?:20)?\d\d)年(?![\d一二三四五六七八九十]+[月季]|以来|前|后|到|至)")
CONFIRM = re.compile(r"^(?:是的?|对的?|没错|就这个|就它|可以|好[的吧]?|确认|确定|嗯嗯?|yes|ok)[。!,.]*$")
NAME = re.compile(r"[\w&.·\-()]{1,32}")
BANK = "399986.SZ"
BANK_NAMES = {"399986.SZ": "中证银行", "801780.SI": "申万银行", "881155.TI": "同花顺银行"}
FAMILIES = ("a50", "a50指数", "a500", "a500指数")
SKILLS = (None, "market", "funds", "otc_funds", "instrument", "valuations", "metrics", "trend")
BLOCKED = re.compile(r"为什么|分析|如何|说明|原因|预测|建议|贵吗|便宜|高低|合理|风险|算不算|怎么算|怎么计算|公式|"
                     r"差[距值多]|哪个|分别在|高于|低于|大于|最多|最少|最高|最低|中位|复权|增长|变化率|日均成交|"
                     r"区间收益|回撤|相关|收益率对比|比较一下谁|板块排名|筛选|静态|动态|持仓|分红|公告|研报|新闻|行情快讯|"
                     r"买入|卖出|定投|推荐|超大单|主力|举例|逐日列|每个交易日|逐天|年度报告|每年|按年|分年|上半年|下半年|季度末")
SUFFIX = re.compile(r"(?:的|各自|分别|各|都|大概|大约|平均值?|均值|分位数?|是多少倍?|多少倍?|是几倍|各为|为多少|"
                    r"是什么|是多少呢|是什么水平|是什么情况|情况|数据|数值|走势|趋势|曲线|折线图|图表|变化|对比|比较|"
                    r"图|怎么样|有没有|呢|呀|吗|啊|看一下|能不能|画图|列一下|[?,。!.])")


@dataclass(frozen=True)
class Request:
    names: tuple
    metrics: tuple
    period: str
    args: dict
    official: bool = False

    @property
    def window(self):
        return "近一年" if self.period == "最新披露" else self.period

    def replacing(self, position, new):
        names = list(self.names)
        names[position] = new
        return replace(self, names=tuple(names))

    def selecting(self, position, new):
        names = self.replacing(position, new).names
        tags = "、".join(DISPLAY[k] for k in self.metrics)
        return self.window + display_name("、".join(names)) + "的" + ("官方" if self.official else "") + tags + "是多少？"


DISPLAY = {v:k for k,v in reversed(list(METRICS.items()))}
DISPLAY.update(pe="PE", pe_ttm="PE TTM", pb="PB", close="收盘价", market_cap="总市值", dv_ttm="股息率")


def display_name(name):
    return re.sub(r"a(?=50)", "A", name)


def period_for(q, now):
    found = windows.find_window(q)
    if found:
        raw = found[0]
        return q[:found.start()] + q[found.end():], raw, {"window":raw}
    if year := YEAR.search(q):
        y = 2000 + int(year[1]) % 100
        end = f"{y}-12-31"
        if y == now.year:
            end = str(now.date())
        rest = q[:year.start()] + re.sub(r"^(?:年底|末|底|全年|全年度|度)", "", q[year.end():])
        return rest, f"{y}年", dict(start=f"{y}-01-01", end=end)
    return q, "", {}


def parse(question, now):
    if len(question) > 250:
        return
    q = normalized(question).strip("?,。!.")
    if not METRIC.search(q) or BLOCKED.search(q):
        return
    q, period, args = period_for(q, now)
    q = INTRO.sub("", q.strip(",的"))
    if re.search(r"年|去年|今年|月[初底末]|日[至到]|明天|至今|截至|[0-9][月日]|[0-9]{4}[-./]\d|历史|前[一二三四五六七八九十\d]|以来", q):
        return
    official = "官方" in q
    q = re.sub(r"官方(?:公布的?|披露的?|的)?|全年|年末|年底", "", q)
    matches = list(METRIC.finditer(q))
    if not matches:
        return
    start, end = matches[0].start(), matches[-1].end()
    if SUFFIX.sub("",q[end:]):
        return
    body = METRIC.sub("", q[start:end])
    if SEPARATOR.sub("", body).strip("的和"):
        return
    metrics = tuple(dict.fromkeys(METRICS[m[0]] for m in matches))
    scope = re.sub(r"(?:的|分别|各自|各|平均|每日|日均|期末|最新|走势|曲线|对比)+$", "", q[:start]).strip(",的")
    if scope in ("那", "那么", "换成", "改成", "再", "再看", "它们", "这些", "这几个", "它", "它的"):
        return
    if not scope and metrics == ("financing_balance",):
        scope = "a股"
    names = tuple(s.strip("的") for s in SEPARATOR.split(scope))
    if not names or any(not NAME.fullmatch(s) or re.search("请|你|我|里面|页面|去查|查下|找不",s) for s in names):
        return
    if not period:
        if len(names)==1 and names[0] in FAMILIES:
            return
        # For an undated, exact index valuation, use its own curve first.
        # Preserve the existing point readers for funds, short tickers,
        # live quotes, holdings proxies and ambiguous family comparisons.
        exact = all(s in series.ALIASES or series.REFERENCE_CODE.fullmatch(s.upper()) or s in ("中概互联", "中概互联网", "中国互联网50", "中证海外中国互联网50")
                    or re.fullmatch(r"(?:中证|上证|深证|沪深)a\d{2,4}(?:指数)?", s) for s in names)
        if names==("银行",) and all(m in visuals.RATIOS for m in metrics):
            return Request(names,metrics,"近一年",{"window":"近一年"},official)
        if len(names) < 3 and not re.search("走势|曲线|折线图|画图|图表", q):
            if not exact or not all(m in visuals.RATIOS for m in metrics):
                return
            return Request(names, metrics, "最新披露", {"window":"近一年"}, official)
        if re.search("今天|今日|实时|盘中|昨天|昨日|现在|最新|当前|目前|刚才|涨跌|本月|上月|当日|当周|[0-9]天", q):
            return
        period, args = "近20个交易日", {"window":"近20个交易日"}
    return Request(names, metrics, period, args, official)


def targets(store, word, context):
    if word in ("银行", "银行指数", "银行板块"):
        options = series.resolve(store, "auto", "中证银行", context)[:]
        for t in series.resolve(store, "auto", "银行", context):
            if t.code != BANK and t.kind == "sector":
                options.append(replace(t, name=BANK_NAMES.get(t.code, t.name)))
        return options
    if word in ("申万银行", "同花顺银行"):
        code = next(c for c,n in BANK_NAMES.items() if n == word)
        return [series.Target("sector", code, word)]
    if word in FAMILIES:
        matches = []
        for prefix in ("中证", "富时中国", "国证", "msci中国"):
            matches.extend(series.resolve(store, "index", prefix + word, context))
        if matches:
            return list(dict.fromkeys(matches))
    return series.resolve(store, "auto", word, context)


def _near(a, b):
    """One typo, including a transposition, but never change the number in an index."""
    if abs(len(a)-len(b)) > 1 or min(len(a), len(b)) < 3 or re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    if len(a) > len(b):
        a, b = b, a
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            if len(a) < len(b):
                return a[i:] == b[i+1:]
            return a[i+1:] == b[i+1:] or a[i:i+2] == b[i:i+2][::-1] and a[i+2:] == b[i+2:]
    return True


def suggestions(store, word, context):
    """Suggest public names only. A similar name is never a resolved target."""
    word = normalized(word).removesuffix("指数")
    if re.fullmatch(r"[\u4e00-\u9fff]{2,5}",word):
        # A short company name can identify several listings. Always ask the
        # user to choose, even for a single close match. Never edit a code.
        from research_stock_board import catalog
        options={(kind,code):name for (kind,code),name in store.subject_catalog()[0].items()
                 if kind=="stock" and isinstance(name,str)}
        for market in ("CN","HK"):
            options.update({("stock",code):name for code,name in catalog(store,market).items()})
        matches=[(len(name),name,kind,code) for (kind,code),name in options.items()
                 if word in normalized(name) and len(name)<=len(word)+5]
        if 0<len(matches)<=6:
            return [series.Target(kind,code,name) for _,name,kind,code in sorted(matches)]
    if len(word) < 3 or re.fullmatch(r"\d+(?:\.[a-z]+)?", word):
        return []
    if "metric_names" not in store.cache:
        names = set(series.ALIASES)
        names.update(store.subject_catalog()[0].values())
        for otc in (False, True):
            for _, row in series.directory(store, otc):
                names.add(row.get("name"))
                if not otc:
                    names.add(row.get("index_name"))
        store.cache["metric_names"] = [(normalized(n).removesuffix("指数"), n) for n in names
                                       if isinstance(n, str) and NAME.fullmatch(n)]
    matches = [(len(key) != len(word), key, name) for key, name in store.cache["metric_names"]
               if _near(word, key)]
    proposed = {}
    for _, _, name in sorted(matches)[:5]:
        for target in targets(store, name, context):
            proposed.setdefault((target.kind, target.code), target)
    return list(proposed.values())[:4]


def label(word, target):
    if not target:
        return word.upper() if word.isascii() else display_name(word)
    if target.code == "H30533.CSI" and "中概互联" in word:
        return "中概互联网 · " + target.name
    if target.code in BANK_NAMES:
        return BANK_NAMES[target.code]
    return target.name


def choice_name(t, word):
    return t.name if t.code in BANK_NAMES or t.via and normalized(t.name) != normalized(word) else t.code


def clarification(req, pos, options):
    word = display_name(req.names[pos])
    choices = []
    for t in options[:6]:
        # Use the name for an unambiguous named index, code for a share class.
        new = choice_name(t, word)
        if action := visuals.choice(t.name, t.code, req.selecting(pos, new)):
            choices.append(action)
    rest = "、".join(v for i,v in enumerate(req.names) if i != pos)
    prompt = f"「{word}」指的是哪个标的？"
    if choices and (choices[0]["code"]==BANK or len(choices)==1):
        choices[0]["primary"] = True
        prompt = f"「{word}」指的是{choices[0]['label']}吗？"
    scope = req.window + ("的官方 " if req.official else "的 ") + "、".join(DISPLAY[k] for k in req.metrics)
    prompt += f"选定后查看{scope}，也可回复名称或代码。" if choices else f"请回复全名或代码，继续查看{scope}。"
    if rest:
        prompt += "其余保留" + display_name(rest) + "。"
    text = prompt
    if choices:
        text += "\n可选" + "、".join(c["label"]+"（"+c["code"]+"）" for c in choices) + "。"
    return text, [], dict(choices=choices, prompt=prompt)


ASKING = re.compile(r"^(?:请确认「([^」]+)」|「([^」]+)」指的是|请确认所指的标的)")
CHANGE = re.compile(r"^(?:那么?|改成|换成|再看|再查|看看|看|我说的是|我指的是|我想查的是|应该是|就是|选(?:择)?|是)+")
ORDINAL = re.compile(r"第?([1-6一二三四五六])(?:个|只|项)?")


def pending(recent):
    return bool(recent and recent[-1]["role"] == "assistant" and
                (ASKING.match(recent[-1]["text"]) or "未匹配" in recent[-1]["text"]))


def is_edit(req, question, recent):
    return not req or pending(recent) and (req.period == "最新披露" or bool(CHANGE.match(normalized(question))))


def choosing_position(question, recent):
    term = CHANGE.sub("", normalized(question).strip("?,。!.")).rstrip("呢呀")
    return pending(recent) and "可选" in recent[-1]["text"] and bool(ORDINAL.fullmatch(term))


def unresolved(req, reply):
    """Identify the slot being clarified, including pre-button replies in saved chats."""
    if match := ASKING.match(reply):
        asked = normalized(match[1] or match[2] or "银行")
        return next((i for i, w in enumerate(req.names) if normalized(w) == asked), None)
    if "未匹配" in reply:
        for i, word in enumerate(req.names):
            if any(normalized(f"{word}·{DISPLAY[k]}未匹配") in normalized(reply) for k in req.metrics):
                return i


def pick(store, context, word, reply, term):
    # Use the displayed order but accept only codes independently resolved in
    # this request. A bare yes cannot select one of several equal candidates.
    listed = re.findall(r"（([A-Z0-9]{2,12}(?:\.[A-Z]{2,4})?)）", reply or "")
    if not listed and reply is not None and CONFIRM.fullmatch(term):
        return
    options = targets(store, word, context) or suggestions(store, word, context)
    if listed:
        options = [t for code in listed for t in options if t.code == code]
    if CONFIRM.fullmatch(term):
        single = len(options) == 1 and len(listed) <= 1
        default_bank = word in ("银行","银行指数","银行板块") and (not listed or listed[0] == BANK)
        if single or default_bank and options and options[0].code == BANK:
            return options[0]
    elif m := ORDINAL.fullmatch(term):
        i = windows.digits(m[1])-1
        if 0 <= i < len(listed):
            return next((t for t in options if t.code == listed[i]), None)
    else:
        found = [t for t in options if term in (normalized(t.name), normalized(t.code), normalized(t.code.split(".")[0]))]
        if len(found) == 1:
            return found[0]


def change_request(req, reply, question, now, store, context):
    """Change only what the user specified. Never use answer prose as a query."""
    pos = unresolved(req, reply or "")
    if reply is not None and pos is None and reply.partition("\n")[0] not in (req.window, req.window+" · 仅官方披露"):
        # Before this fix a correction could have been answered with one
        # official reading. Allow the next follow-up to recover its window.
        if len(req.names) != 1 or not normalized(reply).startswith(normalized(req.names[0])+"(") or "官方" not in reply:
            return
    q = normalized(question).strip("?,。!.")
    if not q or BLOCKED.search(q):
        return
    term = q if CONFIRM.fullmatch(q) else CHANGE.sub("", q).strip(",").rstrip("的呢呀")
    rest, period, args = period_for(term, now)
    if period:
        req = replace(req, period=period, args=args)
        if not rest:
            return req
    term = rest.strip("的")
    if term in METRICS:
        return replace(req, metrics=(METRICS[term],))
    if not store:
        return
    if METRIC.search(term):
        revised = parse(req.window + term, now)
        if not revised or len(revised.names) != 1:
            return
        req = replace(req, metrics=revised.metrics, official=req.official or revised.official)
        term = revised.names[0]
    if not NAME.fullmatch(term):
        return
    if reply is None:
        pos = next((i for i, w in enumerate(req.names) if w in ("银行","银行指数","银行板块")
                    or len(targets(store, w, context)) != 1), None)
    short_choice = CONFIRM.fullmatch(term) or ORDINAL.fullmatch(term)
    if pos is not None and (short_choice or term.isascii()):
        if chosen := pick(store, context, req.names[pos], reply, term):
            return req.replacing(pos, choice_name(chosen, req.names[pos]))
        if short_choice:
            return req
    if pos is None:
        if len(req.names) != 1 or short_choice:
            return
        pos = 0
    # Allow a different exact asset, not just one of the displayed options.
    if targets(store, term, context):
        return req.replacing(pos, term)


def follow_request(question, recent, now, store=None, context=None):
    if len(question)>48 or len(recent)<2 or [r["role"] for r in recent[-2:]] != ["user","assistant"]:
        return
    # Walk back only to the nearest complete user query, then replay short
    # edits in order. A prefix retained across compression is user-only.
    edits = []
    for i in range(len(recent)-2, -1, -1):
        if recent[i]["role"] != "user":
            continue
        reply = recent[i+1]["text"] if recent[i+1]["role"] == "assistant" else None
        edits.append((reply, question))
        question = recent[i]["text"]
        req = parse(question, now)
        if not is_edit(req, question, recent[:i]):
            break
        if not question or len(question)>48:
            return
    else:
        return
    if len(req.names)>8 or len(req.names)*len(req.metrics)>visuals.MAX_CHARTS:
        return
    for reply, question in reversed(edits):
        req = change_request(req, reply, question, now, store, context or {})
        if req is None:
            return
    return req


def format_row(view):
    name, metric = view["name"], view["metric"]
    if "problem" in view:
        return f"{name} · {metric}　{view['problem']}"
    unit = view["unit"]
    day, value, *estimate = view["points"][-1]
    n, expected = view["observed"], view.get("expected")
    places = 4 if metric in ("单位净值", "累计净值") else 2
    amount = f"{value:,.{places}f}" + unit + ("（估算）" if estimate else "")
    text = f"{name} · {metric}　{day} {amount}"
    if n > 1:
        text += f"，均值 {view['mean']:,.{places}f}{unit}"
        if "percentile" in view:
            text += f"，区间分位 {view['percentile']:.2f}%"
    text += f"，{n}/{expected} 个交易日" if expected else f"，{n} 期披露"
    if expected and n < expected and view["points"][0][0] > view["requested"][0]:
        text += "，区间内首条记录 " + view["points"][0][0]
    if view.get("estimated"):
        text += f"，含 {view['estimated']} 个估算值"
    if "跟踪指数为" in view.get("basis",""):
        text += "（" + view["basis"].split("跟踪指数为", 1)[1].split("，")[0] + "指数口径）"
    return text + f"。[{view['ref']}]"


def error_message(error):
    if type(error) is ValueError:
        text = str(error)
        if re.fullmatch(r"[一-鿿a-zA-Z0-9，。 /、（）： ·%+.=_\-]{1,125}", text) and re.search("[一-鿿]", text):
            if "所选区间没有" in text:
                return "该区间暂无" + text.split("所选区间没有", 1)[1]
            return text
    return "历史数据暂时无法读取"


def citation(s):
    """Open the actual issuer series and observed interval, not the default PE."""
    link=s.target.link()
    if (s.target.kind in ("index","sector") and not s.target.via and s.data
            and (s.basis=="中证指数公司" or s.basis.startswith("国证指数") and s.metric=="dv_ttm")
            and (series.REFERENCE_CODE.fullmatch(s.target.code) or re.fullmatch(r"(?:000\d{3}\.SH|399\d{3}\.SZ)",s.target.code))):
        key="issuer_yield" if s.metric in ("dv_ttm","dividend_yield") else "issuer_pe_ttm"
        return f"{link}#{key}/{min(s.data)}/{max(s.data)}"
    return link


def answer(store, question, context, recent, emit, *, pin_day=None):
    subjects=(context or {}).get("subjects") or []
    if len(subjects)==1 and subjects[0].get("type")=="index":
        code=subjects[0].get("code","")
        if isinstance(code,str) and series.REFERENCE_CODE.fullmatch(code):
            question=re.sub(r"(?:当前页面的?|本页的?|该|当前|这个|这只)(?:标的|指数)|当前页面|本页",code,question)
    req = parse(question, store.now)
    if is_edit(req, question, recent):
        req = follow_request(question, recent, store.now, store, context) or req
    if not req:
        return
    if len(req.names) > 8 or len(req.names) * len(req.metrics) > visuals.MAX_CHARTS:
        return "本次共 "+str(len(req.names))+" 个标的，"+str(len(req.metrics))+" 项指标。请分批查询，每次最多 8 个标的、12 条曲线。", [], {}
    spot = req.period=="最新披露"
    if not spot:
        emit("step", label="核对标的与口径", detail=f"{req.period} · {len(req.names)} 个标的")
    resolved = []
    for pos, word in enumerate(req.names):
        try:
            options = targets(store, word, context)
        except (ValueError, OSError):
            options = []
        if word in FAMILIES and len(req.names) == 1 and len(options) < 2:
            # A lone fund proxy cannot disambiguate a family.
            return
        if not options:
            if spot and word.removesuffix("指数") in ("中证a50","中证a500"):
                return
            nearby = suggestions(store, word, context)
            if spot and not nearby:
                return
            if nearby or len(req.names) == 1:
                return clarification(req, pos, nearby)
        if len(options) > 1 or word in ("银行", "银行指数", "银行板块") and options:
            return clarification(req, pos, options)
        if spot and (not options or options[0].kind not in ("index","sector")):
            return
        resolved.append(options[0] if options else None)
    views, sources, memo = [], [], {}
    if not spot:
        emit("step", label="读取历史曲线并核对样本", detail="、".join(DISPLAY[k] for k in req.metrics))
    for word, target in zip(req.names, resolved):
        title = label(word, target)
        for metric in req.metrics:
            problem = "未匹配。你指的是哪个标的？请回复全名或代码。"
            if target:
                try:
                    s = series.read_target(store, target, metric, req.args, official=req.official, memo=memo)
                    ref = len(sources) + 1
                    view = visuals.chart(s, ref, name=title, pin_day=pin_day,
                                         detailed=len(req.names) == len(req.metrics) == 1)
                    sources.append(dict(ref=ref, label=title+" · "+s.title, href=citation(s),
                                        date=max(s.data), count=len(s.data)))
                    views.append(view)
                    continue
                except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError) as error:
                    problem = error_message(error)
            if spot:
                return
            views.append(dict(name=title, code=target.code if target else "", metric=DISPLAY[metric], problem=problem))
    if spot:
        emit("step", label="核对指数最新读数和近一年曲线")
    heading = req.window + (" · 仅官方披露" if req.official else "")
    lines = [format_row(v) for v in views]
    text = heading + "\n\n" + "\n\n".join(lines)
    if len(text) > 2380:
        # Preserve every row and time stamp rather than clipping the last subjects.
        text = heading + "\n\n" + "\n\n".join(line[:130]+"…" if len(line)>143 else line for line in lines)
    return text, sources, dict(layout="metrics", heading=heading, charts=views)


SOURCE = re.compile(r"/(?:\?code=(?P<fund>\d{6}\.(?:OF|SH|SZ))#funds(?:-otc)?|"
                    r"asset/\?type=(?P<kind>index|stock)&code=(?P<asset>\d{5,6}\.[A-Z]{2})|"
                    r"sector/\?code=(?P<sector>\d{6}R?\.[A-Z]{2})|\?index=(?P<global>[A-Z]{3,6})#overview)")


def recent_charts(store, question, answer, sources):
    """Offer context whenever useful, but only when the cited endpoint,
    day and last observed number actually match. Never manufacture points
    by parsing a model's prose. Failure is local to this optional view.
    """
    if not sources or not hasattr(store,"cache") or visuals.text_only(question) or re.search(
            "什么是|什么意思|怎么算|原理|公式|计算方法|期货|预期|分位",question):
        return []
    requested = list(dict.fromkeys(METRICS[m[0]] for m in METRIC.finditer(normalized(question))))
    results=[]
    for source in sources[:4]:
        day, ref = source.get("date"), source.get("ref")
        match = SOURCE.fullmatch(source.get("href",""))
        if not match or not series.checked_day(day) or type(ref) is not int:
            continue
        # Limit the equality check to the fragment ending in the current reference.
        parts = re.split(r"\[(\d{1,2})\]",answer)
        cited = " ".join(parts[i-1] for i in range(1,len(parts),2) if parts[i]==str(ref))
        if not cited:
            continue
        code = match["fund"] or match["sector"] or match["asset"] or match["global"]
        kind = match["kind"] or ("fund" if match["fund"] else "sector" if match["sector"] else "index")
        name = re.split(r"[（(·]",source.get("label",""))[0].strip().removesuffix("研究详情") or code
        if len(name)>56:
            name=code
        target = series.Target(kind,code,name)
        # The answer can identify an informative metric absent from the question.
        # Only use a single unambiguous requested metric when the citation is terse.
        metrics=list(dict.fromkeys(METRICS[m[0]] for m in METRIC.finditer(normalized(cited))))
        if not metrics and len(requested)==1:
            metrics=requested
        for metric in metrics[:3]:
            if len(results)>=6:
                return results
            key = metric
            if kind=="fund" and "持仓" in cited and "跟踪指数" not in cited:
                key = {"pe":"holding_pe", "pe_ttm":"holding_pe", "dv_ttm":"holding_yield"}.get(metric, metric)
            try:
                s = series.read_target(store,target,key,dict(window="近3个月",end=day),
                                       official="仅官方" in question or "只看官方" in question)
                if day!=max(s.data) or len(s.data)<2:
                    continue
                unit = re.escape(s.unit)
                numbers = re.findall(r"(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*"+unit, cited.replace(",",""))
                if not any(abs(float(n)-s.data[day])<=0.5*10**(-len(n.partition(".")[2]))+1e-9 for n in numbers):
                    continue
                view=visuals.chart(s,ref)
                if "跟踪指数为" in s.basis:
                    view["name"]=s.basis.split("跟踪指数为",1)[1].split("，")[0]
                if not any((r["name"],r["metric"],r["points"])==(view["name"],view["metric"],view["points"]) for r in results):
                    results.append(view)
            except (AttributeError,ValueError,TypeError,KeyError,IndexError,OverflowError,OSError):
                continue
    return results
