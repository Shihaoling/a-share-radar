"""Bounded, read-only question grammars. Longer analytical questions are left intact."""
import re
from research_assistant_skills import normalized, date_of, number
from research_local_answers import MARKET_FIELDS, market_value, requested_day, clean

INTRO = re.compile(r"^(?:我让你|我要查|我想查|帮忙|查一查|看一看|找一找|麻烦(?:你)?|请(?:问|你)?|能否|可以|帮我|给我|查询|查(?:一下|下|查)?|看(?:一下|下|看)|告诉我|列出|介绍一下|说一下|简单说说)+")
LEAD_DAY=r"最近(?:一|1)个交易日|最近交易日|上一个交易日|上一交易日|最新一个交易日|最新交易日"
END = re.compile(r"(?:分别|各自|各|大概)?(?:是|为)?(?:多少(?:点|元|倍|亿|亿元|股)?|几(?:点|元|倍)|怎么样|如何|什么情况)?(?:呢|啊|呀|吗|吧)?$")
SEP=re.compile(r"(?:[,、?。;]+|以及|和|与|还有|及)")
FIELD={"收盘":"收盘","收盘价":"收盘","收盘点位":"收盘","收盘指数":"收盘","闭市点位":"收盘",
       "报价":"价格","股价":"价格","价格":"价格","现价":"价格","点位":"点位","行情":"行情",
       "日涨跌幅":"涨跌幅","涨跌幅":"涨跌幅","涨跌百分比":"涨跌幅","涨幅":"涨跌幅","跌幅":"涨跌幅",
       "成交额":"成交额","成交量":"成交量","涨跌":"涨跌幅","涨了":"涨跌幅","跌了":"涨跌幅","市盈率":"市盈率","pe":"市盈率",
       "滚动市盈率":"滚动市盈率","pettm":"滚动市盈率","pe-ttm":"滚动市盈率","pe(ttm)":"滚动市盈率",
       "pb":"市净率","市净率":"市净率","股息收益率":"股息率","股息率":"股息率","估值":"估值",
       "折溢价率":"折溢价率","溢价率":"折溢价率","溢折率":"折溢价率","溢折价率":"折溢价率",
       "折溢价":"折溢价率","溢折价":"折溢价率","单位净值":"净值","净值":"净值","基金规模":"规模","规模":"规模"}
FIELD_START="|".join(map(re.escape,sorted(FIELD,key=len,reverse=True)))
INSTRUMENT=re.compile(r"(?P<prefix>今天|今日)?(?P<subject>[\w.&·-]{2,32}?)(?:的)?"
    r"(?P<when>"+LEAD_DAY+r"|今天|今日|现在|目前|当前|最新|实时)?(?:的)?"
    r"(?:表现(?:如何|怎么样)?[,?。])?(?P<fields>(?:"+FIELD_START+r").*)$")
DEFINITION=re.compile(r"(?:(?:什么是|如何理解|解释一下)(?P<leading>.+?)|(?P<term>.+?)的?"
    r"(?:是什么意思|是什么|是指什么|什么意思|怎么理解|含义|计算方法|计算公式|公式|如何计算|怎么算的?|怎么计算的?))"
    r"(?:[,、?。]*(?:以及|和|及|它的?|具体|还有|又|的)*(?:是?怎么(?:计算|算)(?:出来)?的?|是?如何计算的?|计算公式(?:是什么)?|公式(?:是什么)?|有什么含义|含义|意义))?(?:呢|吗)?$")


POINTED = re.compile(r"^(?:请|帮我|给我)?(?:解读|看看|概括|总结|解释|分析|读|查|打开)?(?:一下)?(?:这页的?|本页的?|当前页面的?)?"
                     r"(?:第(?P<n>[1-9]|1[0-2]|十一|十二|[一二三四五六七八九十])(?:条|份|则)|(?:这|选中的这?|刚才选的这?)(?:条|份|则))"
                     r"(?P<name>新闻|资讯|快讯|公告)")
TITLE_QUOTE = re.compile(r"^(?:请)?解读这条(?:快讯|公告)「(.{1,36})」，")


def story_request(context,question,summary,suggested):
    if context.get("page")!="news" or context.get("section") not in (None,"news","news-announcements"):
        return None
    skill="announcements" if context.get("section")=="news-announcements" else "news"
    if suggested not in (None,skill):
        return None
    visible=context.get("visible_stories")
    if summary and isinstance(visible,list):
        return {"skill":skill,"ids":visible,"summary":True,"day":context.get("visible_day")}
    match=POINTED.match(question.strip())
    if not match or (match["name"]=="公告")!=(skill=="announcements"):
        return None
    if match["n"]:
        word=match["n"]
        n=int(word) if word.isdigit() else ("一","二","三","四","五","六","七","八","九","十","十一","十二").index(word)+1
        ids=(visible or [])[n-1:n]
        return {"skill":skill,"ids":ids,"day":context.get("visible_day")}
    selected=context.get("selected_story") or {}
    title=TITLE_QUOTE.match(question.strip())
    return {"skill":skill,"ids":[selected["id"]] if selected.get("id") else [],
            "day":selected.get("date"),"title":title[1] if title else None}


def story_fact(question,row,source):
    if not re.fullmatch(r"(?:请|给我|帮我)?(?:查|读|看看|概括|总结)?(?:一下)?(?:这页的?|本页的?|当前页面的?)?"
                        r"(?:第[一二三四五六七八九十\d]{1,2}|这|选中的这?)(?:条|则|份)(?:资讯|快讯|新闻|公告)"
                        r"(?:的?(?:内容|标题|摘要|来源|时间|发布时间)|说了什么|讲了什么|是什么|主要内容是什么)?[。？?]?",question):
        return None
    stamp=(row.get("published_at") or row.get("date") or "")[:16].replace("T"," ")
    name=row.get("source") or row.get("name") or ""
    head=" · ".join(x for x in (stamp,name,row.get("title")) if x)
    text=row.get("summary") or row.get("published_summary") or row.get("original_excerpt")
    parts=[head]
    if text and text.strip()!=row.get("title") and not re.search(r"(?:标题|时间|来源)[。？?]?$",question):
        parts.append(text[:205]+("…" if len(text)>205 else ""))
    if not text and re.search(r"摘要|内容|说了什么|讲了什么",question):
        parts.append("站内目前只有标题，详细内容待核实。")
    return "\n".join(parts)+" [1]",[source]


def fund_alias(text):
    """Use the same complete numeric token as the two public fund directories."""
    return re.sub(r"中证50(?!\d)", "中证a50", normalized(text))


def plain(question):
    q=fund_alias(question).strip("?,。!;")
    return INTRO.sub("",q).strip("?,。!;")


TRADE_REQUEST = re.compile(
    r"(?:我|我要|请|帮我|现在|今天|明天|应该|建议|你看|适合|能不能|要不要|该不该|能否|是否|值得)"
    r".{0,14}?(?:全仓|满仓|清仓|梭哈|买入|卖出|加仓|减仓|建仓|抄底|止损|止盈|买哪|卖哪|买什么|卖什么|怎么配仓)"
    r"|(?:推荐|选出|挑选)(?:给我)?(?:一只|几只|[1-9]只|值得买的)(?:股票|基金|etf|个股)"
    r"|(?:我|帮我|给我).{0,8}?(?:投资建议|交易建议|买卖建议|目标仓位)")
TRADE_DIRECTIVE = re.compile(
    r"(?:建议(?:你|您)?|你(?:应该|可以|最好)|您(?:应该|可以|最好)|宜|务必|应当)(?:立刻|现在|今天|明天|逢低|逢高|分批|适当|择机|在.{1,14}?时)?"
    r"(?:买入|卖出|清仓|建仓|加仓|减仓|满仓|全仓|抄底|做空|做多|止损|止盈)"
    r"|(?:推荐你|推荐您|建议你|建议您)(?:买|卖|持有|配置|增持|减持)"
    r"|(?:^|[。；\n])(?:立即|马上|现在就|明天开盘|逢低|逢高|分批)(?:买入|卖出|加仓|减仓|清仓|建仓)")
TRADE_BOUNDARY = "我可以比较标的的估值、走势和风险，不能替你决定买卖、仓位或交易时点。"


def personal_trade_request(question):
    q=normalized(question)
    if re.search(r"含义|定义|什么意思|是什么|研报|公告|历史|统计|交易记录|谁在|大股东|董监高|融资买入|持仓变动|不(?:要|用|提供|需要).{0,8}建议",q):
        return False
    if re.fullmatch(r"(?:请问|我|我现在|现在|今天|明天)?(?:能|能不能|可以|该不该|要不要|适合|建议|应该|值得)(?:买|卖)(?:入|出)?"
                    r"(?!方|家|卖|的规则|多少|几(?:股|手|份))[^，。?？]{1,25}?(?:吗|么|不|呢)?[?。]?",q):
        return True
    return bool(TRADE_REQUEST.search(q))


def report_lookup(question, row, context, *, summary=False):
    """Use only metadata or a published summary with the exact reader ID."""
    report=row.get("report") or {}
    if not report.get("id") or report["id"]!=context.get("report_id") or not report.get("title"):
        return None
    q=plain(question)
    q=re.sub(r"^(?:这篇|这份|当前|本篇|本份)?(?:研究报告|报告|研报)?(?:的)?","",q)
    field=re.fullmatch(r"(标题|题目|名称|日期|发布时间|发布日期|券商|机构|作者|研究员|页数)(?:是?什么|是?谁|是?多少|是?哪[家个天]|是?哪一天)?",q)
    if field:
        key={"标题":"title","题目":"title","名称":"title","日期":"date","发布时间":"date",
             "发布日期":"date","券商":"broker","机构":"broker","作者":"author","研究员":"author"}.get(field[1])
        value=report.get(key) if key else row.get("original_pdf_total_pages")
        if isinstance(value,list):
            value="、".join(str(v) for v in value[:6])
        title="发布日期" if key=="date" else field[1]
        return (title+" · "+str(value)[:180] if value else "研报资料里没有列出"+title)+" [1]"
    if not (summary or re.fullmatch(r"(?:简要|简单|请)?(?:概括|总结|介绍)?(?:一下)?(?:这篇|这份|本篇)?"
                                   r"(?:研究报告|研报|报告)?(?:的)?(?:核心观点|核心结论|主要内容|主要观点|摘要|要点|主旨)"
                                   r"(?:是什么|有哪些|讲了什么|说了什么)?",q)):
        return None
    text=row.get("published_summary")
    basis={"source_abstract":"机构摘要","pdf_excerpt":"PDF 节选"}.get(row.get("summary_basis"))
    if (not basis or not isinstance(text,str) or len(text.strip())<12
            or TRADE_DIRECTIVE.search(text) or re.search(r"\[\d+\]|https?://|(?i:minimax)",text)):
        return None
    text=" ".join(text.split())
    if len(text)>340:
        end=text.rfind("。",100,340)
        text=text[:end+1] if end!=-1 else text[:335]+"…"
    name=report.get("broker")
    return " · ".join(v for v in (report.get("date"),name,report["title"]) if isinstance(v,str) and v) + \
        " [1]\n"+text+"\n依据"+basis+"整理。"


def overview_brief(evidence, context):
    """A bounded factual screen recap, with no implied causal links or old model text."""
    market=next((r for r in evidence if r.get("skill")=="market" and r.get("count")),None)
    if not market or context.get("indicator") or context.get("comparison") or context.get("market_day"):
        return None
    day=market.get("session")
    selected={normalized(r.get("code") or "") for r in context.get("subjects",[]) if r.get("code")}
    items=[]
    for row in [*market.get("indices",[]),*market.get("global_indices",[])]:
        code=normalized(row.get("id") or "")
        if (not code or not number(row.get("change_pct")) or not row.get("name")
                or not date_of(row.get("as_of"))):
            continue
        if selected and code not in selected and code[2:]+"."+code[:2] not in selected:
            continue
        if not selected and (date_of(row.get("as_of"))!=day or row.get("market") in ("US","HK")):
            continue
        items.append(row)
    if not items:
        return None
    head=items[0]
    stamp=date_of(head["as_of"])
    if selected and any(r.get("market") in ("US","HK") for r in items):
        return None
    pct="、".join(f'{clean(r["name"],16)} {r["change_pct"]:+.2f}%' for r in items[:3] if date_of(r["as_of"])==stamp)
    tag=f' [{market["ref"]}]'
    lines=[stamp+" · "+pct+tag]
    dated=market.get("market_fundamentals",{}).get("indicators",{})
    amount,changes=(dated.get(k,{}) for k in ("trading_amount","advancing_pct"))
    counts=market.get("industry_breadth") or {}
    extra=[]
    if amount.get("date")==stamp and number(amount.get("value")):
        extra.append(f'沪深成交 {amount["value"]/1e8:,.2f} 亿元'+
                     ("（"+amount["snapshot"]+"）" if amount.get("snapshot") else ""))
    if changes.get("date")==stamp and number(changes.get("value")):
        extra.append(f'上涨家数占 {changes["value"]:.2f}%')
    if stamp==day and counts and sum(counts.values()):
        extra.append(f'申万一级行情中 {counts.get("上涨",0)} 涨、{counts.get("下跌",0)} 跌')
    if extra:
        lines.append("，".join(extra)+tag)
    moves=market.get("etf_share_moves") or {}
    if moves.get("as_of")==stamp:
        flow=(moves.get("broad_market") or {}).get("daily") or {}
        net=flow.get("estimated_net_amount")
        if number(net) and flow.get("as_of")==stamp:
            lines.append(f"宽基 ETF 净申赎估算 {net/1e8:+,.2f} 亿元，含实物申赎。"+tag)
    for kind,title,key in (("news","快讯","articles"),("announcements","公告","titles")):
        source=next((r for r in evidence if r["skill"]==kind and r.get("count")),None)
        if not source:
            continue
        entry=next((r for r in source.get(key,[]) if r.get("title")),None)
        if not entry:
            continue
        date=date_of(entry.get("published_at") or entry.get("date"))
        text=clean(entry["title"],72)
        if date and text and not TRADE_DIRECTIVE.search(text):
            lines.append(f'{title} · {date[5:]} {text} [{source["ref"]}]')
    if len(lines)<2:
        return None
    return "\n".join(lines)


def definition(question, names):
    match=DEFINITION.fullmatch(plain(question))
    if match:
        name=match["leading"] or match["term"]
        if name in names:
            return name
    return None


def fields_of(raw):
    answer=[]
    for part in SEP.split(raw):
        part=END.sub("",part)
        part=re.sub(r"^(?:最新|当前|目前|现在|今日|当日|对应的|它的|它|其|的)","",part)
        if part not in FIELD:
            return []
        if FIELD[part] not in answer:
            answer.append(FIELD[part])
    return answer if 1<=len(answer)<=6 else []


def instrument_request(question):
    q=plain(question)
    # '上一个交易日' and dates need a different session lookup. Never silently
    # treat them as an unqualified latest query.
    if len(q)>100 or re.search(r"前天|昨天|昨日|上(?:一?个|一)交易日|未来|明天|上周|本周|历史|过去|[0-9]{1,2}月",q):
        return None
    q=re.sub(r"^(?:最近(?:一|1)个交易日|最新交易日)的?","",q)
    q=re.sub(r"(?:现在|目前)?(?:是|报)?多少点$","点位",q)
    q=re.sub(r"(?<=指数)收(?:于|在)多少(?:点)?$","收盘",q)
    item=INSTRUMENT.fullmatch(q)
    if not item or not (fields:=fields_of(item["fields"])):
        return None
    subject=item["subject"]
    if subject.endswith("的"):
        subject=subject[:-1]
    if re.search(r"对比|比较|差额|预测|趋势|为什么|解读|分析|走势|预期|原因|政策|建议|统计",subject):
        return None
    day=bool(item["prefix"] or item["when"] in ("今日","今天"))
    return subject,fields,day


def followup(question, history):
    """Reuse only a single explicitly named instrument from the preceding user
    question. The prior answer and conversation summary are not authority."""
    q=plain(question)
    if not history or not (match:=re.fullmatch(r"(?:那(?:么)?|再看下|还有)?(?:它的?|这个指数的?|这只股票的?|该股的?|这个板块的?)?(.+)",q)):
        return None
    fields=fields_of(match[1])
    if not fields or re.search(r"今天|今日|昨日|昨天|最近|本周|上周",q):
        return None
    last=next((r["text"] for r in reversed(history) if r.get("role")=="user"),None)
    if not last:
        return None
    previous=instrument_request(last)
    if not previous or previous[2] or re.search(r"页面|所选|这只|这个|当前|同上|这支",previous[0]):
        return None
    return previous[0],fields,False


def market_bundle(question, now):
    raw=plain(question)
    if len(raw)>100:
        return None
    prefix=re.match(r"^(?:目前|今天|今日|昨日|昨天|现在|最新|最近(?:一|1)个交易日)(?:的)?",raw)
    if prefix:
        raw=raw[prefix.end():]
    found=re.match(r"^(?:全a股?|a股|全市场|沪深两市|两市|沪深a股)(?:的)?",raw)
    if not found:
        return None
    raw=raw[found.end():]
    terms=SEP.split(raw)
    if not 1<=len(terms)<=6:
        return None
    mapping={normalized(alias):key for key,aliases in MARKET_FIELDS.items() for alias in aliases}
    mapping.update({"成交额":"trading_amount","成交量":"trading_volume","股息收益率":"dividend_yield"})
    keys=[]
    for term in terms:
        term=re.sub(r"^(?:全a股?|a股|沪深两市|最新|目前|的)","",END.sub("",term))
        if term not in mapping:
            return None
        if mapping[term] not in keys:
            keys.append(mapping[term])
    return keys,requested_day(question,now)


def market_answer(store,keys,day):
    evidence=store.market([],day)
    lines=[market_value(evidence.facts,k) or MARKET_FIELDS[k][0]+"暂无可核实的同日读数。" for k in keys]
    dates=[r["date"] for k,r in evidence.facts.get("market_fundamentals",{}).get("indicators",{}).items()
           if k in keys and date_of(r.get("date"))]
    if not dates:
        return (day+" · " if day else "")+"\n".join(lines),[]
    return "\n".join(lines)+" [1]",[{"ref":1,**evidence.source(),"label":"A股成交、融资与估值",
                                  "date":max(dates),"count":len(dates)}]


def fund_answer(store, parsed, context):
    subject,fields,today=parsed
    if subject in ("当前基金","当前页面的基金","这只基金","这只etf","这个基金"):
        subject=context.get("fund_code") or ""
    match=re.fullmatch(r"(?P<name>[\w·-]*?)(?P<code>(?:1[568]|5[168])\d{4})(?P<suffix>\.sh|\.sz)?",subject)
    if not match:
        return None
    prefix=match["name"].rstrip("的")
    code=match["code"]+(match["suffix"].upper() if match["suffix"] else (".SH" if match["code"][0]=="5" else ".SZ"))
    result=store.funds([code],None)
    found=[x for x in result.facts.get("funds",[]) if x.get("code")==code]
    if len(found)!=1:
        return None
    row=found[0]
    if prefix and prefix not in ("基金","etf","场内基金") and prefix not in normalized(row.get("name") or ""):
        return None
    target=store.now.date().isoformat()
    lines=[]
    seen_dates=[]
    def put(day,reading):
        day=date_of(day)
        if not day or day>target or today and day!=target:
            return False
        seen_dates.append(day)
        lines.append(day+" · "+reading)
        return True
    def read(field):
        if field in ("行情","估值"):
            pair=("价格","涨跌幅") if field=="行情" else ("市盈率","市净率")
            return any([read(item) for item in pair])
        if field in ("收盘","价格") and number(row.get("price")):
            return put(row.get("price_date"),f'收盘价 {row["price"]:.3f} 元')
        if field=="涨跌幅" and number(row.get("pct_chg")):
            return put(row.get("price_date"),f'涨跌幅 {row["pct_chg"]:+.2f}%')
        if field=="规模" and number(row.get("aum_cny")):
            return put(row.get("aum_date"),f'规模 {row["aum_cny"]/1e8:,.2f} 亿元')
        if field=="净值" and number(row.get("nav")):
            return put(row.get("nav_date"),f'单位净值 {row["nav"]:.4f} 元')
        aliases={"市盈率":("benchmark_pe_ttm","benchmark_pe","holding_pe_ttm"),
                 "滚动市盈率":("benchmark_pe_ttm","holding_pe_ttm"),
                 "市净率":("benchmark_pb","holding_pb"),
                 "股息率":("benchmark_disclosed_yield","benchmark_dv_ttm","holding_dv_ttm"),"折溢价率":("premium_pct",)}
        metrics={v.get("key"):v for v in row.get("valuation_comparison",[])}
        for key in aliases.get(field,()):
            value=metrics.get(key,{})
            if value.get("label") and number(value.get("value")) and put(
                    value.get("as_of"),f'{value["label"]} {value["value"]:.2f}{value.get("unit") or ""}'):
                return True
        return False
    for key in fields:
        if not read(key):
            lines.append((target+" · " if today else "")+key+"暂无可核实读数。")
    title=f'{row.get("name") or "场内基金"}（{code}）'
    return title+"\n"+"\n".join(dict.fromkeys(lines))+" [1]",[
        {"ref":1,**result.source(),"label":title+"资料","date":max(seen_dates,default=""),"count":1}]


HISTORY_PROMPT="历史上和当前行情最像的几天，后来20个交易日分别涨跌多少？"
STAGE_PROMPT="现在市场处于什么阶段？用最近收盘的指数、市场宽度和成交额解释一下，有哪些信号相互矛盾？"


def observation(question,store):
    """Offer a direct answer for facts and the site's published comparison;
    requests for a forecast or causal analysis remain with the research flow.
    """
    q=plain(question)
    history = re.fullmatch(r"(?:历史上)?(?:和|与)?(?:当前行情|当前市场|当前走势|现在|目前|近期|最近|这次)(?:最像|相似|类似|相近)的?(?:交易日|几天|行情|历史日期|历史样本)(?:有哪些|是哪几天)?(?:[,?。]?(?:此后|后来|之后|后续|随后|后)?(1|5|20)(?:个)?(?:交易)?日(?:分别)?(?:涨跌多少|表现如何|涨跌幅是多少))?", q)
    phase = question==STAGE_PROMPT or re.fullmatch(r"(?:当前|目前|现在|最新)?(?:的)?(?:市场|大盘|a股)(?:现在|目前)?(?:处于|属于|是)?(?:什么阶段|哪个阶段|阶段|宽度|广度|分化情况|收盘观察)(?:如何|怎么样|是多少)?",q)
    if not history and not phase:
        return None
    result=store.compass(["历史对照" if history else "市场阶段"],None)
    reading=result.facts.get("regime") or {}
    if not reading.get("date"):
        return "暂无同一收盘日的指数、个股涨跌家数和成交额对照。",[]
    source={"ref":1,**result.source(),"date":reading["date"],"count":1}
    if history:
        horizon=history[1] or "20"
        values=[f'{s["date"]} 至 {r["through"]}　{r["change"]:+.2f}%' for s in reading.get("samples",[])
                if (r:=s.get("later",{}).get(horizon))]
        if not values:
            return f'截至 {reading["date"]}，还没有适合做后续 {horizon} 个交易日对照的完整样本。[1]',[source]
        source["count"]=len(values)
        return (f'以 {reading["date"]} 收盘为参照，按指数、上涨面、成交额和市盈率选出的历史日期，'
                f'上证指数此后 {horizon} 个交易日累计涨跌如下。[1]\n'+'\n'.join(values)+
                '\n这些是已发生的区间回报，样本很少，不能据此估计未来涨跌概率。'),[source]
    current=reading.get("headline","")
    spread=(f'上证指数 {reading["change"]:+.2f}%，沪深上涨股票占 {reading["breadth"]:.1f}%。'
            if number(reading.get("change")) and number(reading.get("breadth")) else "")
    return f'{reading["date"]} 收盘 · {current}。{spread}\n{reading.get("explanation","")} [1]',[source]
