"""Verified stock order-size and active-side flows shared by the assistant and asset chart.

No network access. The market-wide order tape and index order series are
different sources. They must never fill missing observations in a stock.
"""
from datetime import date,timedelta
import re

from research_assistant_skills import normalized
import research_windows as windows

CODE = re.compile(r"[0-9]{6}\.(?:SH|SZ|BJ)")
NUMBER = re.compile(r"(?<!\d)([0-9]{6}(?:\.(?:sh|sz|bj))?)(?!\d)")
FIELDS = {
    "stock_large_net": ("大单净额","大单及特大单买入额减卖出额"),
    "stock_active_net": ("主动净额","逐笔主动买卖净额，独立披露"),
    "stock_large_buy": ("大单买入额","大单及特大单买入金额"),
    "stock_large_sell": ("大单卖出额","大单及特大单卖出金额"),
}
COLUMNS = ["large_buy","large_sell","active_net"]


def valid(x):
    return type(x) is int and abs(x)<2**53


def read(store,code):
    if not isinstance(code,str) or not CODE.fullmatch(code):
        raise ValueError("个股资金仅覆盖沪深北股票")
    packet=store.load(store.out/"capital-flows","stock-history-"+code[3:6]+".json")
    if (not isinstance(packet,dict) or packet.get("source")!="moneyflow"
            or packet.get("schema_version")!=1 or packet.get("currency")!="CNY"
            or packet.get("columns")!=COLUMNS or not isinstance(packet.get("items"),dict)):
        raise ValueError("该股尚无可核验的历史资金")
    dates=packet.get("sessions")
    bits=packet.get("verified")
    rows=packet["items"].get(code)
    asof=windows.latest(store.now)
    if (not asof or not isinstance(dates,list) or not 1<=len(dates)<=60
            or any(not isinstance(day,str) or not re.fullmatch(r"\d{4}-\d\d-\d\d",day) for day in dates)
            or packet.get("target_session")!=dates[-1] or not isinstance(rows,list)
            or not isinstance(bits,list) or not len(rows)==len(bits)==len(dates)
            or any(type(bit)is not bool for bit in bits)
            or tuple(dates)!=windows.trailing(date.fromisoformat(dates[-1]),len(dates)).dates):
        raise ValueError("该股历史资金尚未核实")
    output={}
    for day,verified,values in zip(dates,bits,rows):
        if day>asof.isoformat() or not verified or values is None:
            continue
        if values==[]:
            output[day]={}
            continue
        if not isinstance(values,list) or len(values)!=3:
            raise ValueError("个股资金字段不完整")
        buy,sell,active=values
        if (not valid(buy) or not valid(sell) or min(buy,sell)<0
                or active is not None and not valid(active)):
            raise ValueError("个股资金金额无效")
        output[day]={"stock_large_net":buy-sell,"stock_large_buy":buy,
                     "stock_large_sell":sell,"stock_active_net":active}
    return output


def raw(packet,key):
    title,basis=FIELDS[key]
    values={d:v[key]/1e4 for d,v in packet.items() if valid(v.get(key))}
    return values,set(),title,"万元",basis+"，人民币。无成交和未披露日期留空",True


def catalog(store):
    if not hasattr(store,"out") or not hasattr(store,"load"):
        return {}
    tag=("stock-flow-catalog",)
    if tag in store.cache:
        return store.cache[tag]
    packet=store.load(store.out/"equities","catalog.json")
    names={}
    for row in (packet.get("CN") or []) if isinstance(packet,dict) else ():
        if (isinstance(row,list) and len(row)>=2 and isinstance(row[0],str) and CODE.fullmatch(row[0])
                and isinstance(row[1],str) and 1<=len(row[1])<=32 and normalized(row[1])):
            names[row[0]]=(row[1],normalized(row[1]))
    store.cache[tag]=names
    return names


def exact(store,term):
    """No fuzzy match, in particular do not infer an exchange from a prefix."""
    w=normalized(term)
    return [(code,name) for code,(name,key) in catalog(store).items()
            if w in (key,code.casefold(),code[:6])]


FLOW=re.compile("大单净额|大单净流[入出]|大单资金|主力(?:资金|净[额流]|流[入出])|主动(?:资金|买卖|净[额流])|大单(?:买入|卖出)额?|资金(?:流向|动向|走势|净流入|净流出)")
OTHER=re.compile("北向|南向|沪深两市|两市|大盘|全市场|行业|板块|港股|指数|基金|etf|概念股|股东|消息|新闻|资讯|政策|公告|研报|分钟|盘中|分时|此刻|实时|同一时|上午|下午|为什么|分析原因|换手|市盈率|市净率|收盘价|股价|涨跌|成交量|成交额|比重|占比|相关|联动|超大单|中单|小单|排名|排行|前[十百]|明天|未来|预测|推荐|买点|卖点|建议|连续|同比|最大|最小|最高|最低|阈值|大于|小于|中位|筛选|超过|到现在|年化|买不买")
POINT=re.compile("这只股票|这个股票|当前股票|本页|该股|这只股|这只|它")
PREVIOUS=re.compile("前一个等长区间|上一个等长区间|前一个区间|上一个区间|上期|前一期|上一期|环比|前一个周期|前一段")
BRIEF=re.compile(r"(?:那|再|请|帮我|改|切|换|成|为|看看?|下|看一下|最近|近|过去|这|前|的|相比|和|呢|吗|也|只|要|图|文字|不要|用|一下|怎么样|如何|是什么|多少|有变化|变化|有什么变化|比|金额|资金|净流[入出]|额|合计|净额|个|交易日|天|日|周|月|[0-9一二两三四五六七八九十,?。!、])")
SHORT=re.compile(r"(?<![0-9年月./-])("+windows.NUM+r")(?:个)?(交易日|日|天|周|个月)")
DAY=re.compile(r"(?:20\d\d[年./-])?\d{1,2}[月/-]\d{1,2}(?:日|号)?")


def field(q):
    choices=[key for word,key in (("主动","stock_active_net"),("大单买入","stock_large_buy"),
        ("大单卖出","stock_large_sell"),("大单净","stock_large_net"),("主力","stock_large_net")) if word in q]
    return (choices or ["stock_large_net"])[0] if len(set(choices))<=1 else None


def period(q):
    if m:=windows.find_window(q):
        return m[0]
    if m:=DAY.search(q):
        return m[0]
    if m:=re.search("今天|今日|昨日|昨天|上一交易日|最新一天|最新交易日|最新",q):
        return "最新" if m[0]=="最新交易日" else m[0]
    if m:=SHORT.search(q):
        return "近"+m[0]
    return ""


def identify(store,q):
    nums=NUMBER.findall(q)
    if len(set(nums))>1:
        return False
    if nums:
        options=exact(store,nums[0])
        if len(options)!=1:
            return False
        chosen=options[0][0]
        # A code accompanied by another stock's name is not a single-stock query.
        if any(k in q and k not in normalized(options[0][1]) for c,(_,k) in catalog(store).items()
               if c!=chosen and len(k)>=3):
            return False
        return chosen
    matched=[(k,c) for c,(_,k) in catalog(store).items() if len(k)>=2 and k in q]
    if not matched:
        return ""
    matched.sort(reverse=True,key=lambda x:len(x[0]))
    if any(k not in matched[0][0] or k==matched[0][0] for k,c in matched[1:]):
        return False
    return matched[0][1]


def residue(q):
    return PREVIOUS.sub("",POINT.sub("",FLOW.sub("",q)))


def request(store,question,context,recent):
    """Limit deterministic reads to one unambiguous stock, field and period.
    Analytics involving two subjects, formulas or advice stay with the planner.
    """
    q=normalized(question)
    if (not q or len(q)>148 or OTHER.search(q) or re.search(r"(?:以及|[和与及])(?:主动|主力|大单)|(?:与|和|对比).{0,10}(?:天|[日周月年])|(?:对比|比较|相比|比上|比前|比昨|相较|相对)",PREVIOUS.sub("",q))
            or len(list(windows.DURATION.finditer(q)))>1):
        return
    flow=FLOW.search(q)
    follow=bool(recent and len(q)<=36 and not BRIEF.sub("",residue(q)))
    if not flow and not follow:
        return
    if not flow and not (period(q) or PREVIOUS.search(q)):
        return
    code=identify(store,q)
    if code is False:
        return
    key=field(q) if flow else None
    if flow and not key:
        return
    term=period(q)
    previous=bool(PREVIOUS.search(q))
    if not code and (POINT.search(q) or (flow and not follow and not BRIEF.sub("",residue(q)))):
        subs=context.get("subjects") or []
        if len(subs)==1 and subs[0].get("type")=="stock" and subs[0].get("code") in catalog(store):
            code=subs[0]["code"]
    if not code and follow:
        for turn in [x for x in recent if x.get("role")=="user"][-3:][::-1]:
            old=normalized(turn.get("text") or "")
            if OTHER.search(old):
                return
            if not FLOW.search(old) and BRIEF.sub("",residue(old)):
                return
            if FLOW.search(old):
                key=key or field(old)
            term=term or period(old)
            code=identify(store,old)
            if code is False:
                return
            if code:
                break
        if not code and flow and len(context.get("subjects",[]))==1:
            sub=context["subjects"][0]
            if sub.get("type")=="stock" and sub.get("code") in catalog(store):
                code=sub["code"]
    if not code or not key:
        return
    if not term and re.search(r"\d+[:年月周日号]|前天|前日|前几天|上周|上个月|年初",q):
        return
    return code,catalog(store)[code][0],key,term or "近5个交易日",previous


def money(n,signed=True):
    prefix=("+" if n>0 and signed else "−" if n<0 else "")
    v=abs(n)
    if v>=100000000:
        return f"{prefix}{v/100000000:,.2f} 亿元"
    if v>=10000:
        return f"{prefix}{v/10000:,.2f} 万元"
    return f"{prefix}{v:,} 元"


def span(days):
    return days[0] if len(days)==1 else days[0]+" 至 "+days[-1]


def answer(store,question,context,recent,emit):
    spec=request(store,question,context,recent)
    if not spec:
        return
    import research_series as series
    import research_visuals as visuals
    code,name,key,term,previous=spec
    label,basis=FIELDS[key]
    signed=key in ("stock_large_net","stock_active_net")
    emit("step",label="核对"+name+"的"+label,detail="按已收盘交易日核对日期、金额和缺口")
    if DAY.fullmatch(term):
        try:
            term=windows.parse_stamp(term,windows.shanghai_now(store.now).year).isoformat()
        except ValueError:
            return
    try:
        interval=series._period({"window":term},store,"CN",False)
    except (ValueError,OverflowError):
        return
    days=interval.dates
    if not days:
        return f"{term}没有可核对的已收盘交易日。可以查{name}最近一个交易日的{label}。",[],None
    if len(days)>60:
        return f"{name}的个股资金目前最多保留最近 60 个交易日。所选区间共 {len(days)} 个交易日，无法计算完整合计。",[],None
    now=windows.latest(store.now)
    if not now or days[-1]>now.isoformat():
        return f"{name}在 {days[-1]} 的盘后资金还未发布。最近已收盘交易日为 {now.isoformat() if now else '待核对'}。",[],None
    try:
        packet=read(store,code)
    except (ValueError,OSError):
        return f"{name}（{code}）暂时没有可核验的个股资金历史。",[],None
    target=series.Target("stock",code,name)
    values={d:v.get(key) for d,v in packet.items() if valid(v.get(key))}
    obs=[d for d in days if d in values]
    no_trade=sum(packet.get(d)=={} for d in days)
    missing=len(days)-len(obs)-no_trade
    prefix=name+"（"+code+"）"
    if not obs:
        if no_trade==len(days):
            note="所选交易日均无成交"
        elif key=="stock_active_net" and any(packet.get(d) for d in days):
            note="没有单独披露该股的主动净额，无法用大单净额推算"
        else:
            note="所选日期尚无可核对的记录"
        return f"{prefix} {span(days)} 无法统计{label}。{note}。",[],None
    total=sum(values[d] for d in obs)
    observed=len(obs)
    complete=observed==len(days)
    if not complete:
        tail="，".join(([f"{no_trade} 日无成交"] if no_trade else [])+
                      ([f"{missing} 日缺少已核实的金额"] if missing else []))
        line=f"共 {len(days)} 个交易日，{observed} 日有值，{tail}。缺口留空。"
        title=f"{label}（{observed} 日有值）合计"
    else:
        title=label+("合计" if observed>1 else "")
        line=""
    parts=[f"{prefix} {span(days)}，{title} {money(total,signed)}。[1]"]
    if line:
        parts.append(line)
    if previous:
        past=windows.trailing(date.fromisoformat(days[0])-timedelta(days=1),len(days)).dates
        prior=[values[d] for d in past if d in values]
        if complete and len(prior)==len(days):
            base=sum(prior)
            delta=total-base
            direction="增加" if delta>0 else "减少"
            change=direction+" "+money(abs(delta),False) if delta else "持平"
            parts.append(f"前期（{span(past)}）为 {money(base,signed)}，本期{change}。")
        else:
            parts.append(f"前期（{span(past)}）有 {len(prior)}/{len(past)} 日可核对。两期覆盖不完整，暂不计算差额。")
    if observed>1:
        last=obs[-1]
        sign_detail=""
        if signed:
            pos=sum(values[d]>0 for d in obs)
            neg=sum(values[d]<0 for d in obs)
            sign_detail=f"净流入 {pos} 日，净流出 {neg} 日。"
        parts.append(sign_detail+f"最近有值的 {last} 为 {money(values[last],signed)}。")
    parts.append("口径为"+basis+"，金额为人民币。")
    ref=dict(ref=1,label=name+" 资金走势",date=obs[-1],href=target.link()+"#stock-flow-tape",count=observed)
    view=None
    if observed>=2 and not visuals.text_only(question):
        s=series._series(store,target,key,interval,packet,"CN",False)
        view={"charts":[visuals.chart(s,1)],"inline":True}
    return "\n\n".join(parts),[ref],view
