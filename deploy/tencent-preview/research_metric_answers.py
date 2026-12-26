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

    def selecting(self, position, new):
        names = list(self.names)
        names[position] = new
        tags = "、".join(DISPLAY[k] for k in self.metrics)
        names = [re.sub("a(500|50)", lambda m:m[0].upper(), s) for s in names]
        return self.period + "、".join(names) + "的" + ("官方" if self.official else "") + tags + "是多少？"


DISPLAY = {v:k for k,v in reversed(list(METRICS.items()))}
DISPLAY.update(pe="PE", pe_ttm="PE TTM", pb="PB", close="收盘价", market_cap="总市值", dv_ttm="股息率")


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
    if len(names)==1 and names[0] in ("a50","a500","a50指数","a500指数"):
        return
    if not period:
        # For an undated, exact index valuation, use its own curve first.
        # Preserve the existing point readers for funds, short tickers,
        # live quotes, holdings proxies and ambiguous family comparisons.
        exact = all(s in series.ALIASES or s in ("中概互联", "中概互联网", "中证a50", "中证a500",
                    "中证a50指数", "中国互联网50", "中证海外中国互联网50") for s in names)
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
    if word in ("a50", "a50指数", "a500", "a500指数"):
        matches = []
        for prefix in ("中证", "富时中国", "国证", "msci中国"):
            matches.extend(series.resolve(store, "index", prefix + word, context))
        if matches:
            return list(dict.fromkeys(matches))
    return series.resolve(store, "auto", word, context)


def label(word, target):
    if not target:
        return word.upper() if word.isascii() else word
    if target.code == "H30533.CSI" and "中概互联" in word:
        return "中概互联网 · " + target.name
    if target.code in BANK_NAMES:
        return BANK_NAMES[target.code]
    return target.name


def clarification(req, pos, options):
    word = req.names[pos]
    choices = []
    for t in options[:6]:
        # Use the name for an unambiguous named index, code for a share class.
        new = t.name if t.code in BANK_NAMES or t.via and t.name != word else t.code
        if action := visuals.choice(t.name, t.code, req.selecting(pos, new)):
            choices.append(action)
    rest = "、".join(v for i,v in enumerate(req.names) if i != pos)
    prompt = f"请确认「{word}」的口径。"
    if choices and (choices[0]["code"]==BANK or len(choices)==1):
        choices[0]["primary"] = True
        prompt = f"「{word}」指的是{choices[0]['label']}吗？"
    if rest:
        prompt += "其余保留" + re.sub("a(50|500)", lambda m:m[0].upper(), rest) + "。"
    lead = f"按{req.period}查询" + "、".join(DISPLAY[k] for k in req.metrics)
    if choices:
        lead += "，可选" + "、".join(c["label"]+"（"+c["code"]+"）" for c in choices)
    return prompt + "\n" + lead + "。", [], dict(choices=choices, prompt=prompt)


def follow_request(question, recent, now):
    if len(question)>48 or len(recent) < 2 or [r["role"] for r in recent[-2:]] != ["user", "assistant"]:
        return
    previous, reply = (r["text"] for r in recent[-2:])
    req = parse(previous, now)
    if not req:
        # Follow a typed confirmation or a second short change of window.
        # Retain the original user list, never turn model prose into a query.
        prior=follow_request(previous,recent[:-2],now)
        if not prior:
            return
        req,selection=prior
        if selection:
            offered,choice=selection
            if not (BANK in offered and "中证银行" in reply and CONFIRM.fullmatch(choice)):
                return
            req=replace(req,names=tuple("中证银行" if s in ("银行","银行指数","银行板块") else s for s in req.names))
    q = normalized(question).strip("?,。!.")
    if reply.startswith(("请确认「", "请确认所指的标的")) or re.match(r"^「[^」]{1,32}」指的是",reply):
        if not (CONFIRM.fullmatch(q) or len(q) <= 36 and q and q in normalized(reply)):
            return
        return req, (reply, q)
    if not reply.startswith("近一年" if req.period=="最新披露" else req.period):
        return
    # A short change of period/metric may retain subjects, never a new question.
    change = re.sub(r"^(?:那么?|改成|换成|再看|再查|看看|看)", "", q).rstrip("的呢呀")
    if change in METRICS:
        return replace(req, metrics=(METRICS[change],)), None
    rest, period, args = period_for(change, now)
    if period and (not rest or rest.strip("的") in METRICS):
        metrics=(METRICS[rest.strip("的")],) if rest else req.metrics
        return replace(req, period=period, args=args, metrics=metrics), None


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


def answer(store, question, context, recent, emit):
    req = parse(question, store.now)
    selected = None
    if not req:
        follow = follow_request(question, recent, store.now)
        if not follow:
            return
        req, selected = follow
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
        if spot and (len(options)!=1 or options[0].kind not in ("index","sector")):
            return
        if len(options) > 1 or word in ("银行", "银行指数", "银行板块") and options:
            match = None
            if selected:
                reply, q = selected
                # Only a choice that was actually offered in the immediately
                # preceding turn can be selected by a bare "yes".
                offered = [t for t in options if t.code in reply]
                if offered and CONFIRM.fullmatch(q) and (len(offered) == 1 or offered[0].code == BANK):
                    match = offered[0]
                elif offered:
                    match = next((t for t in offered if q in (normalized(t.code), normalized(t.name))), None)
            if not match:
                return clarification(req, pos, options)
            options = [match]
            selected = None
        resolved.append(options[0] if options else None)
    if selected:
        return
    views, sources, memo = [], [], {}
    if not spot:
        emit("step", label="读取历史曲线并核对样本", detail="、".join(DISPLAY[k] for k in req.metrics))
    for word, target in zip(req.names, resolved):
        title = label(word, target)
        for metric in req.metrics:
            problem = "未匹配到标的，请补充全名或代码"
            if target:
                try:
                    s = series.read_target(store, target, metric, req.args, official=req.official, memo=memo)
                    ref = len(sources) + 1
                    view = visuals.chart(s, ref, name=title,
                                         detailed=len(req.names) == len(req.metrics) == 1)
                    sources.append(dict(ref=ref, label=title+" · "+s.title, href=target.link(),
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
    heading = ("近一年" if spot else req.period) + (" · 仅官方披露" if req.official else "")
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
    """Attach context to direct spot lookups only when the cited endpoint,
    day and last observed number actually match. Never manufacture points
    by parsing a model's prose. Failure is local to this optional view.
    """
    if not sources or len(question)>120 or not hasattr(store,"cache") or re.search(
            "什么是|什么意思|怎么算|为什么|分析|公告|研报|新闻|原理|公式|计算方法|期货|预期|分位|研判",question):
        return []
    metrics = list(dict.fromkeys(METRICS[m[0]] for m in METRIC.finditer(normalized(question))))
    if not metrics or len(metrics)>3:
        return []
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
        for metric in metrics:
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
