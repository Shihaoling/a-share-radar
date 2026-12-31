"""Small, deterministic views of public evidence. Never accept chart points or actions from a model."""
from bisect import bisect_right
import re
from research_calculations import distribution
from research_series import Series, Target, checked_day, LABELS
from research_windows import Range
from research_flows import LABEL
from research_assistant_skills import normalized

MAX_POINTS = 420
MAX_DAILY = 1500
MAX_CHARTS = 12
RATIOS = {"pe", "pe_ttm", "pb", "dv_ttm", "dividend_yield", "holding_yield", "holding_pe"}


def sample(rows):
    """Keep full years. For long ranges keep both ends, local extrema and gap markers."""
    if len(rows) <= MAX_POINTS:
        return rows
    visible = [rows[0]]
    buckets = (MAX_POINTS - 2) // 3
    for i in range(buckets):
        bucket = rows[1 + i * (len(rows) - 2) // buckets:1 + (i + 1) * (len(rows) - 2) // buckets]
        known = [p for p in bucket if p[1] is not None]
        chosen = {p[0] for p in (min(known, key=lambda p: p[1]), max(known, key=lambda p: p[1]))} if known else set()
        if len(known) < len(bucket):
            chosen.add(next(p[0] for p in bucket if p[1] is None))
        visible.extend(p for p in bucket if p[0] in chosen)
    return visible + [rows[-1]]


def chart(s, ref, *, name=None, detailed=False, pin_day=None):
    stats = distribution(s.pairs)
    first, last = stats["first"][0], stats["last"][0]
    dates = [d for d in s.interval.dates if first <= d <= last] if s.daily else sorted(s.data)
    rows = [[d, s.data.get(d), 1] if d in s.estimates else [d, s.data.get(d)] for d in dates]
    points = sample(rows)
    # The compact sampler uses at most 2 + 3 * 139 = 419 rows. Reserve
    # the final slot for a requested session even on decade-long curves.
    if pin_day in s.data and len(points)<MAX_POINTS and not any(p[0]==pin_day for p in points):
        points=sorted(points+[p for p in rows if p[0]==pin_day])
    view = dict(name=name or s.target.name, code=s.target.code, ref=ref, metric=s.title, unit=s.unit,
                points=points, observed=stats["n"], mean=stats["mean"], low=list(stats["min"]), high=list(stats["max"]),
                basis=s.basis, requested=[s.interval.start, s.interval.end], venue=s.venue)
    if s.daily:
        view["expected"] = len(s.interval.dates)
    if len(dates) > len(points):
        view["sampled"] = True
        # Older open tabs reject a 'points' array over 420. Keep that preview
        # intact and send only the other dates for a single daily line.
        if detailed and s.daily and len(rows) <= MAX_DAILY and s.metric != "change_pct" and s.target.kind != "flow":
            included = {p[0] for p in points}
            view["other_days"] = [p for p in rows if p[0] not in included]
    if s.estimates:
        view["estimated"] = len(s.estimates)
    if s.live:
        view["live"] = s.live
    if s.target.kind == "flow" or s.metric in ("change_pct","stock_large_net","stock_active_net","stock_large_buy","stock_large_sell"):
        view["bars"] = True
    if s.metric in RATIOS and len(s.data) > 1:
        view["percentile"] = round(stats["percentile_le"], 2)
        if view.get("sampled"):
            # A percentile recomputed from only the extrema would be biased.
            values=sorted(s.data.values())
            view["ranks"]=[round(100*bisect_right(values,v)/len(values),2) if v is not None else None
                           for _,v,*_ in points]
    return view


_OLD_TAB_NOTE = "点来源编号打开新页，再问可查看交互曲线。"
_PREVIEW_LINE = re.compile(r"\n\n走势简图\n[▁▂▃▄▅▆▇█·]{2,16}(?=\n\n|$)")


def text_preview(answer, view, *, old_tab=False):
    """A wire-only projection for browsers that cannot draw the new cards yet."""
    if not view or view.get("layout") != "metrics":
        return answer
    parts = answer.split("\n\n")
    charts = view.get("charts", ())
    if len(parts) != len(charts) + 1:
        return answer
    added = False
    for i, card in enumerate(charts, 1):
        points = card.get("points")
        if not points or len(points) < 2 or card.get("bars"):
            continue
        if card.get("other_days"):
            points = sorted(points + card["other_days"], key=lambda p: p[0])
        low, high = card["low"][1], card["high"][1]
        # Evenly spaced readings include both endpoints. A missing reading
        # remains a gap, and a constant series is always a flat strip.
        last = min(15, len(points) - 1)
        def mark(value):
            if value is None:
                return "·"
            if high <= low:
                return "▄"
            return "▁▂▃▄▅▆▇█"[max(0, min(7, round(7 * (value-low) / (high-low))))]
        row = "".join(mark(points[round(k * (len(points)-1) / last)][1]) for k in range(last + 1))
        parts[i] += "\n\n走势简图\n" + row
        added = True
    if added and old_tab:
        parts.append(_OLD_TAB_NOTE)
    result = "\n\n".join(parts)
    return result if len(result) <= 2400 else answer


def without_preview(answer):
    """Guest clients echo their display text in follow-ups and compression."""
    if "\n\n走势简图\n" not in answer:
        return answer
    return _PREVIEW_LINE.sub("", answer).removesuffix("\n\n" + _OLD_TAB_NOTE) or answer


NO_CHART=r"(?:不(?:用|必|想|要|需|需要|显示|展示|画|提供|附)|别|无需|去掉|取消)(?:再|给我|生成|画|制|显示|展示|提供|使用|加|给|附|做|任何|用|带|看|以)*(?:图|可视化|曲线|折线|柱状)|(?:只|仅|纯)(?:需要|要|用|需|看|给我|给)?(?:纯)?(?:文字|文本)|(?:只|用|就)?一句话(?:回答|说明|告诉我|概括|说清|即可|就好|$)"


def text_only(question):
    q=re.sub(r"(?:不要|别|无需)(?:仅|只)(?:用|给|写|提供)?(?:纯)?(?:文字|文本)","",normalized(question))
    return bool(re.search(NO_CHART,q))


def presentation(raw,box):
    """A model may pick a view of a known series. No model-supplied values, labels or actions."""
    if not isinstance(raw,list) or len(raw)>MAX_CHARTS:
        return {}
    chosen={}
    for item in raw:
        if not isinstance(item,dict) or item.keys()!={"series","style"}:
            continue
        key=item["series"]
        if (isinstance(key,str) and key in box.handles and item["style"] in ("trend","bars","compare")
                and len(box.handles[key].data)>1):
            chosen.setdefault(key,item["style"])
    return chosen


def cited_charts(box, refs, plan=None):
    """Keep citation order. Unspecified series retain their domain defaults."""
    charts=[]
    for key,s in box.handles.items():
        if box.refs[key] not in refs:
            continue
        card=chart(s, box.refs[key])
        style=(plan or {}).get(key)
        if style=="bars" and len(s.data)<=100:
            card["bars"]=True
        elif style=="trend" and len(s.data)>1:
            card.pop("bars",None)
        elif style=="compare":
            card["compare"]=True
        charts.append(card)
    return charts[:MAX_CHARTS]


def flow_charts(readings):
    charts = []
    ref = 0
    for query, values, evidence in readings:
        if not evidence.count:
            continue
        ref += 1
        if not values.get("samples"):
            continue
        interval = Range(values["start"], values["day"], values["expected"], "")
        live = values["time"] if values["status"] not in ("收盘", "盘后") else ""
        currency = "亿港元" if query.scope == "south" else "亿元"
        if len(values["samples"]) > 1 and values["sessions"] == 1:
            amounts = [[LABEL[key], row["net"]/1e8] for key, row in values["amounts"].items()]
            charts.append(dict(name=evidence.label, metric="分档净额", unit=currency, ref=ref, amounts=amounts,
                               day=values["last"], live=live, basis=evidence.facts["basis"]))
            continue
        for key, pairs in values["samples"].items():
            series = Series(Target("flow", "", LABEL[key]), key, "每日净额", currency, interval,
                            {d:v/1e8 for d, v in pairs}, evidence.label, live=live)
            charts.append(chart(series, ref))
    return charts[:MAX_CHARTS]


def choice(label, code, question):
    # Re-submit a complete, readable question via normal chat. No tokens, URLs,
    # tool instructions or hidden state are shared between different turns.
    if not re.fullmatch(r"[A-Z0-9]{2,12}(?:R?\.[A-Z]{2,4})?", code) or len(question) > 1000:
        return None
    return dict(label=label[:60], code=code, question=question)


def clarification(question, text, sources):
    """Make legacy local code and share-class prompts actionable too."""
    if not re.search(r"请指定|请用完整名称|请确认所指|请选择|多个匹配项|匹配到多个", text):
        return []
    result = {}
    if prompt := re.match(r"(\d{5,6}) (?:有多个匹配项|对应多个标的)", text):
        subject = prompt[1]
        for label, code in re.findall(r"([一-鿿]{2,6})? *(" + subject + r"\.[A-Z]{2})", text):
            if subject in question:
                result[code] = choice(label or code, code, question.replace(subject, code, 1))
    topic = re.match(r"「([^」]{1,32})」匹配多个跟踪方向", text)
    for source in sources[:6]:
        match = re.fullmatch(r"/\?code=(\d{6}\.(?:OF|SZ|SH))#funds(?:-otc)?", source.get("href", ""))
        if not match:
            continue
        code = match[1]
        word = topic and topic[1] or ""
        if word and word in question:
            query = question.replace(word, code, 1)
        elif metric := re.search(r"股息率|滚动市盈率|市盈率|市净率|PE(?:\s*TTM)?|PB|净值|规模|价格", question, re.I):
            query = code + "的" + metric[0] + "是多少？"
        else:
            continue
        result[code] = choice(source["label"], code, query)
    items = [v for v in result.values() if v][:6]
    if len(items)==1:
        items[0]["primary"]=True
    return items


def tool_choices(box, text):
    if not re.search("请确认|请指定|请选择|你指的是|是指哪", text):
        return []
    q = normalized(box.question)
    for (key, kind, term, *_), options in reversed([
            (k, v) for k, v in box.store.cache.items()
            if isinstance(k, tuple) and len(k) >= 3 and k[0] == "resolved" and v]):
        if not term or term not in q or not any(t.code in text or t.name in text for t in options):
            continue
        choices = [choice(t.name, t.code, q.replace(term, t.code, 1)) for t in options[:6]
                   if t.kind in LABELS and t.kind not in ("flow", "market")]
        items=[item for item in choices if item]
        if len(items)==1:
            items[0]["primary"]=True
        return items
    return []
