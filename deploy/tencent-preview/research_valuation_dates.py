"""Select dated valuation points without attaching current metadata to earlier readings."""
from datetime import date, timedelta
from decimal import Decimal
import re

from pipeline.calendar import previous_trading_day
from research_assistant_skills import date_of, number, project
from research_fast import plain


def on_date(metrics, day, today):
    """Project a single point per series. Never substitute a nearby observation.

    Holding series are already built with the disclosures known at each point.
    Report periods, coverage and percentiles on the series head describe only
    its latest value. The public charts have no such metadata for older points.
    """
    if not day or day > today:
        return []
    output = []
    for row in metrics:
        if not isinstance(row, dict) or not isinstance(row.get("key"), str):
            continue
        latest = date_of(row.get("as_of"))
        if latest == day:
            if date_of(row.get("ann_date")) <= day and number(row.get("value")):
                output.append(row)
            continue
        if latest < day or latest > today:
            continue
        values = {p["value"] for p in row.get("points") or []
                  if isinstance(p, dict) and p.get("date") == day and number(p.get("value"))}
        if len(values) != 1:
            continue
        point = project(row, ("key", "label", "unit"))
        point.update(as_of=day, value=values.pop(), basis="估值图该日的历史读数")
        output.append(point)
    return output


# Keep the year separate from a preceding fund or index name, e.g. 'A50 12月1日'.
DAY = re.compile(r"(?:(20\d{2})[年./-])?(\d{1,2})(?(1)[月./-]|[月/])(\d{1,2})(?:日|号|(?![\d%]))"
                 r"|上(?:一?个|一)交易日|昨天|昨日|前天|前日|今天|今日")
SHARE = re.compile(r"([0-9]{6}\.(?:of|sz|sh))(持仓|跟踪指数)?")
COMPARE = re.compile(r"(?:的)?(?:相?差多少|变化多少|变动多少|各是多少|分别是多少|对比|相比|有何变化|差几个点)(?:呢)?$")
JOIN = re.compile(r"(?:和|与|比|跟|、|及|,|至|到|相比|对比|比较|相比于)")


def read_day(match, today):
    if match[2]:
        try:
            return date(int(match[1] or today.year), int(match[2]), int(match[3]))
        except ValueError:
            return None
    if match[0].endswith("交易日"):
        return previous_trading_day(today)
    return today - timedelta(days={"昨天":1, "昨日":1, "前天":2, "前日":2}.get(match[0], 0))


def _share_reference(text,context):
    from research_fund_lookup import _share_fact
    selected=(context.get("fund_code") or "").lower()
    parsed=_share_fact(text,selected,None)
    if parsed:
        code,basis,fields,today,mode=parsed
        if not (mode or today) and set(fields)<={"股息率","市盈率","滚动市盈率","市净率","净值","折溢价率"}:
            return code+{"holding":"持仓","benchmark":"跟踪指数"}.get(basis,""),fields,False


def _dated_text(question):
    return plain(re.sub(r"(?<=\d)\s+(?=\d{1,2}月|\d{6}\.(?:sh|sz|of))",",",question,flags=re.I))


def _metric_reply(text):
    from research_fast import fields_of
    return fields_of(re.sub(r"^(?:那么?|还有)?(?:它的?)?", "",plain(text)))


def dated_request(question, previous, context, today):
    from research_fund_lookup import ask_for_fund, reference_step
    q = _dated_text(question)
    if len(q)>120 or re.search("上周|去年|今年|上月|下月|未来|历史分位|走势|区间|为什么|原因|研报|原文|分析|官方|官网|期货|分红率",q):
        return None
    stamps = list(DAY.finditer(q))
    if not 1 <= len(stamps) <= 2 or len(stamps)==1 and stamps[0][0] in ("今日","今天"):
        return None
    days = [read_day(match, today) for match in stamps]
    if not all(days) or any(day > today for day in days):
        return None
    if len(days)==2:
        if days[0] == days[1] or not JOIN.fullmatch(q[stamps[0].end():stamps[1].start()]):
            return None
        q = COMPARE.sub("", re.sub(r"^(?:对比|比较)(?:一下|下)?", "", q))
        stamps = list(DAY.finditer(q))
    before, after = q[:stamps[0].start()], q[stamps[-1].end():]
    if before.endswith(("年","月","季度")) or after.startswith(("年","月","周","个月")):
        return None
    if re.search("自$|近$|截至$|截止$|从$|过去$|最近$|不晚于$",before) or re.match("以来|至今|之后|之前|开始", after):
        return None
    short = before.removesuffix("在").rstrip("的,") + after.lstrip("的,")
    if re.fullmatch("(?:那|那么|还有|再看下|再看看)?(?:呢|的呢|是多少|多少)?", short):
        if not previous:
            return None
        parsed = previous
    else:
        parsed = _share_reference(short,context) or reference_step(short, previous)
    if not parsed or parsed[2] or not set(parsed[1]) <= {"股息率","市盈率","滚动市盈率","市净率","净值","折溢价率"}:
        return None
    if (re.fullmatch(r"[0-9]{6}",parsed[0])
            or re.fullmatch(r"(?:沪深|中证|上证|深证|创业板|国证|科创)[\w.]{0,24}",parsed[0])
            and set(parsed[1])<={"股息率","市盈率","滚动市盈率"}):
        return parsed, sorted(d.isoformat() for d in days)
    request = parsed if SHARE.fullmatch(parsed[0]) else ask_for_fund(short, parsed, context, [])
    if request:
        return request, sorted(d.isoformat() for d in days)
    return None


def dated_answer(store, question, context, history):
    """One product/family, one or two exact observation dates. No extrapolation."""
    from research_fund_lookup import FIELDS, HOLDINGS, family, fund_href, matches, profile, reference_step
    from research_fast import fields_of
    by_date = bool(DAY.search(_dated_text(question)))
    latest = re.fullmatch(r"(?:那)?(?:它的?)?(?:最新|目前|现在|当前)(?:的)?(.+)",plain(question))
    metric_only = fields_of(latest[1]) if latest else _metric_reply(question)
    if not by_date and not metric_only:
        return None
    current = store.now.date()
    previous = last_dates = None
    for turn in [item["text"] for item in history or [] if item.get("role")=="user"][-6:]:
        if prior := dated_request(turn,previous,context,current):
            previous, last_dates = prior
        elif previous and last_dates and not re.search("最新|目前|现在|当前|今天|今日|当日",turn) and (fields:=_metric_reply(turn)):
            previous=(previous[0],fields,False)
        else:
            previous = _share_reference(turn,context) or reference_step(turn,previous)
            last_dates = None
    selection = dated_request(question, previous, context, current)
    bound=previous and SHARE.fullmatch(previous[0])
    if latest and metric_only and previous and last_dates and (bound or not context.get("fund_code")):
        from research_fund_lookup import ask_for_fund, lookup_answer
        if bound:
            return lookup_answer(store,(bound[1],metric_only,False),context,
                                 holdings_only=bound[2]=="持仓",benchmark_only=bound[2]=="跟踪指数")
        if request := ask_for_fund(question,(previous[0],metric_only,False),context,[]):
            return lookup_answer(store,request,context)
    if (not by_date and metric_only and previous and last_dates and (bound or not context.get("fund_code"))
            and not re.search("最新|当前|现在|目前|今天|今日|当日",question)
            and set(metric_only) <= {"股息率","市盈率","滚动市盈率","市净率","净值","折溢价率"}):
        selection = (previous[0],metric_only,False), last_dates
    if not selection:
        return None
    (subject, fields, _), days = selection
    share=SHARE.fullmatch(subject)
    if not share and not subject.isdecimal() and len(days)==1 and set(fields)<={"股息率","市盈率","滚动市盈率"}:
        from research_fund_lookup import index_facts
        if result:=index_facts(store,(subject,fields,False),as_of=days[0],chart_only=True):
            return result
    if re.fullmatch(r"[0-9]{6}",subject):
        from research_fund_lookup import exact_shares
        rows = exact_shares(store,subject,context)
        if len(rows)>1:
            return "该代码对应多个基金份额，请指定完整代码或场内、场外。",[]
        if rows and not set(fields)<={"净值","折溢价率"} and context.get("page") not in ("funds","otc-funds"):
            from research_valuation_match import _numbered_choices
            matches_by_code=_numbered_choices(store,subject)
            if any(t not in ("exchange","otc") for t,_ in matches_by_code):
                return "该代码同时匹配基金和其他标的，请提供带市场后缀的完整代码。",[]
    else:
        rows = matches(store, share[1] if share else subject, context, limit=8)
    if not rows:
        return None
    groups = set()
    lines, refs, empty = [], [], []
    has_holdings = False
    def keys_for(field):
        return [key for key in FIELDS[field] if ("持仓" not in subject or key in HOLDINGS)
                and (not share or share[2]!="跟踪指数" or key.startswith("benchmark_"))]
    for row in rows:
        code, title = row["code"], row["name"]
        group = family(title) or code
        if group in groups:
            continue
        series = profile(store, code, with_points=True).get("metrics", [])
        from research_curve_facts import readings, ISSUER_KEYS
        by_day = [{**{m["key"]:m for m in on_date(series,d,current.isoformat())}, **readings(store,code,d)} for d in days]
        parts, stamps = [], []
        for field in fields:
            # Same calculation across dates, especially for benchmark vs holding yields.
            keys = keys_for(field)
            key = next((key for key in keys if all(key in m for m in by_day)), None)
            key = key or next((key for key in keys if any(key in m for m in by_day)), None)
            if not key:
                parts.append(field + " 暂无当日读数")
                continue
            metric = next(m[key] for m in by_day if key in m)
            has_holdings |= key in HOLDINGS
            label = HOLDINGS.get(key) or metric.get("label") or field
            if key in ISSUER_KEYS:
                label="跟踪指数"+metric["benchmark_name"]+" · "+field
            unit = metric.get("unit") or ("%" if field in ("股息率","折溢价率") else "元/份" if field=="净值" else "倍")
            digits = 2 if unit=="倍" else 4
            nums = []
            for d,m in zip(days,by_day):
                if key in m:
                    stamps.append(d)
                    nums.append(format(m[key]["value"],f".{digits}f"))
                else:
                    nums.append(None)
            if unit=="披露币种/份":
                unit="（每份，按披露币种）"
            values = " → ".join((" ".join(filter(None,(m[key].get("origin"),v+unit)))) if v else "缺数"
                                for v,m in zip(nums,by_day))
            if len(nums)==2 and all(nums):
                delta = Decimal(nums[1])-Decimal(nums[0])
                values += f"（{delta:+f}{' 个百分点' if unit=='%' else unit}）"
            parts.append(label+" "+values)
        if not stamps:
            keys = {key for field in fields for key in keys_for(field)}
            actual = sorted({p["date"] for m in series if isinstance(m,dict) and m.get("key") in keys
                             for p in m.get("points") or [] if isinstance(p,dict) and number(p.get("value"))
                             and date_of(p.get("date"))==p.get("date") and p["date"] and p["date"]<=current.isoformat()})
            if actual:
                empty.append((code, title, actual))
            continue
        groups.add(group)
        ref = len(refs)+1
        refs.append(dict(ref=ref, label=title+" · "+code, href=fund_href(code), count=1, date=max(stamps)))
        lines.append(f'{title}（{code}）'+"，".join(parts)+f" [{ref}]")
        if len(lines)>=(1 if family(subject) else 4 if group!=code else 2):
            break
    if not lines and empty:
        code, title, actual = empty[0]
        left = max((d for d in actual if d < days[0]), default="")
        right = min((d for d in actual if d > days[-1]), default="")
        adjacent = "、".join(d for d in (left,right) if d)
        text = f'{"、".join(days)} 没有匹配的{"、".join(fields)}读数。'
        if adjacent:
            text += f"\n{title}（{code}）可查的相邻日期为 {adjacent}。[1]"
        else:
            text += f"\n{title}（{code}）可查区间为 {actual[0]} 至 {actual[-1]}。[1]"
        return text,[dict(ref=1,label=title+" · "+code,href=fund_href(code),count=1,date=left or right or actual[-1])]
    if not lines and share:
        row=rows[0]
        label=f'{row["name"]}（{row["code"]}）'
        return f'{"、".join(days)} {label}{share[2] or ""}{"、".join(fields)}暂无可核实读数。[1]',[
            dict(ref=1,label=label,href=fund_href(row["code"]),count=1,date="")]
    if not lines:
        return None
    note = ["持仓指标按各日已披露的股票组合计算，基金实际派息另计。"] if has_holdings else []
    return "\n".join([" → ".join(days),*lines,*note]), refs
