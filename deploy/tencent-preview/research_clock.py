"""Same-time market comparisons from the shared observations, with no on-demand network I/O."""
from dataclasses import dataclass
import re
import statistics

from pipeline.calendar import is_trading_day, previous_trading_day
import market_clock as clock
from market_pulse import checked, public_pulse, daily_value
from research_assistant_skills import normalized
from research_windows import digits

METRICS={"amount":("成交额","亿元",1e8),"volume":("成交量","亿股",1e8),
         "advancing":("上涨家数","家",1),"declining":("下跌家数","家",1),
         "advancing_pct":("上涨家数占比","%",1)}
NAMES={"both":"沪深两市","sh":"沪市 A 股","sz":"深市 A 股"}
TOKENS=re.compile(r"上涨(?:股票|个股)?(?:家数)?(?:占比|比例)|上涨家数|上涨股票数|红盘家数|下跌家数|下跌股票数|绿盘家数|"
                  r"成交金额|成交总额|总成交额|成交额|交易金额|成交量|成交股数|成交量额|量能|放量|缩量")
COMPARE=re.compile(r"往日|往常|平常|平时|平日|同刻|此刻|此时|这个时候|这一?刻|同一?时(?:间|段|点|刻)|同期|昨天|昨日|上[一个]*交易日|前[一个]*交易日|"
                   r"前天|前日|前几天|历史|以往|(?:近|前|过去)[0-9零一二三四五六七八九十两]+(?:个)?(?:交易)?[天日]|放量|缩量")
SCOPE=re.compile("沪深(?:两市|市场|a股)?|两市|沪市|深市|全市场|大盘|全a股?|a股市场|a股")
NOT_MARKET=re.compile(r"板块|行业|基金|股票中|创业板|科创板|(?:上证|深证)(?:综?指|成指|50)|指数|股指|个股的|"
                      r"沪深[0-9]|北交|三市|北证|北向|南向|etf|港股|美股|股票代码|[0-9]{6}|控股|涨停|跌停|历史新|历史最|历史高|历史低|波动率|中位数|分位|排名|排第|历史记录|历史数据|逐日|连续|趋势|相关性|主力|净额|流入|流出|资金|净买|净卖|大单|"
                      r"融资|市值|换手率|估值|成交均价|市盈率|市净率|如何计算|怎么算|什么意思|定义|为什么|归因|原因|预测|预计|预估|年[内底]|去年|上周|本周|上月|本月|前一月|近一月|[0-9]月[0-9]|同比|季度|"
                      r"(?:近|最近|过去)[一二三四五六七八九十两\d]+个?(?:月|年|星期|周)|买入|卖出|建议|交易策略|新闻|研报|公告|持仓|分时成交明细")
NUMBER=r"[0-9零一二三四五六七八九十两]+"
RANGE=re.compile(r"(?:最近|近|前|过去)("+NUMBER+r")个?(?:交易)?[日天]")
TIME=re.compile(r"(?<!同)(?P<half>上午|下午|早上)?(?P<h>[零一二三四五六七八九十两\d]{1,3})(?:点|时|:)(?P<m>半|[零一二三四五六七八九十两\d]{1,3})?分?")

@dataclass(frozen=True)
class Query:
    scope:str
    metrics:tuple
    count:int
    hm:str=""
    offset:int=0
    explicit:bool=False


def requested_time(q):
    times=list(TIME.finditer(q))
    if len(times)>1:
        return None
    if times:
        t=times[0]
        hour=digits(t["h"])
        minute=30 if t["m"]=="半" else digits((t["m"] or "0").lstrip("零") or "0")
        if t["half"]=="下午" and 1<=hour<=5:
            hour+=12
        return f"{hour:02d}:{minute:02d}"
    if re.search("午间收盘|午盘收盘|上午收盘|午休|半日收盘|早盘结束",q):
        return "11:30"
    if "收盘" in q:
        return "15:00"
    return ""


def parse(question,recent=()):
    q=normalized(question)
    if not q or len(q)>169 or NOT_MARKET.search(q) or re.search(r"\d{4}[-./年]|[0-9][/.]\d|几点|[0-9]+分钟",q):
        return
    found=[]
    for token in TOKENS.findall(q.replace("成交量额","成交量成交额")):
        key=("advancing_pct" if "占比" in token or "比例" in token else
             "advancing" if token.startswith(("上涨","红盘")) else "declining" if token.startswith(("下跌","绿盘"))
             else "volume" if token in ("成交量","成交股数") else "amount")
        if token in ("放量","缩量","量能") and found:
            continue
        if key not in found:
            found.append(key)
    if not found and re.search(r"(?:大盘|两市|沪市|深市|a股)的?(?:累计|这个时候|今天|现在|此刻|此时|一共|目前)*成交(?!价|均|笔|速度|单|活跃股|明细)",q):
        found=["amount"]
    prior=None
    if recent and len(q)<55 and re.search(r"^(?:那|换|再|只|比较|看|改|和|与|前|午|下|上|近|过去|[0-9]|成交|上涨|下跌|按|对照|对比|跟|仅|用|最近)",q):
        # Carry the subject through short consecutive follow-ups. An
        # unrelated intervening question breaks the chain.
        history=[r for r in recent[-12:] if isinstance(r,dict) and r.get("role")=="user"][-6:]
        if history and isinstance(last:=history[-1].get("text"),str):
            prior=parse(last,history[:-1])
    if prior:
        # Keep the window on follow-up requests like “换成六十个交易日”.
        q=re.sub(r"^(?:那)?(?:换成|改成|只看|改看|换看|看|对比|用)("+NUMBER+r"个?(?:交易)?[日天])",
                 r"近\1",q)
    hm=requested_time(q)
    if hm is None or not found and not prior:
        return
    if not COMPARE.search(q) and not (prior and (found or hm or RANGE.search(q) or SCOPE.search(q))):
        return
    if prior and not SCOPE.search(q) and not found and not (hm or RANGE.search(q) or COMPARE.search(q)):
        return
    if not SCOPE.search(q) and (not prior or found):
        # Do not absorb instrument lookups like "贵州茅台的成交额比昨天同期多吗".
        subject=TOKENS.split(q,maxsplit=1)[0]
        generic=re.sub(r"目前|当前|今日|今天|现在|此刻|此时|昨日|昨天|上一个交易日|看看|帮我|看下|请问|请|对比|比较|到|截至|截止|的|[,?。]|市场|累计|午间|收盘|盘中|那|换成|再看|换看|呢|只看|同一?时(?:间|段|点|刻)|如何","",TIME.sub("",RANGE.sub("",subject)))
        if generic or not prior and not re.search(r"同刻|同期|同一?时|此刻|此时|往日|往常|现在|今天|今日|目前|盘中|累计",q):
            return
    if re.search(r"沪市.*深市|深市.*沪市",q):
        return
    scope="sh" if "沪市" in q else "sz" if "深市" in q else prior.scope if prior and not SCOPE.search(q) else "both"
    metrics=tuple(found) or prior.metrics
    if scope!="both" and not set(metrics)<={"amount","volume"}:
        return
    ranges=list(RANGE.finditer(q))
    if len(ranges)>1:
        return
    offset=2 if re.search("前天|前日",q) else 1 if re.search(r"昨天|昨日|[上前]一?个?交易日",q) else 0
    explicit=bool(ranges)
    retain=prior and not re.search(r"往日|往常|平常|以往|历史|平时",q)
    count=digits(ranges[0][1]) if ranges else (offset or (prior.count if retain else 20))
    if not hm and prior and not re.search("现在|此刻|目前|当前",q):
        hm=prior.hm
    if not 1<=count<clock.HORIZON or len(metrics)>3:
        return
    # A longer plain daily comparison still belongs to the general series
    # tool, unless the reader specified a time or is continuing this view.
    if count>20 and not (prior or hm or re.search(r"同一?时|同刻|此时|此刻|同期|这个时候|盘中|目前|现在",q)):
        return
    if not ranges and not offset and retain:
        offset=prior.offset
        explicit=prior.explicit
    return Query(scope,metrics,count,hm,offset if not ranges else 0,explicit)


def read_at(store,feed,day,now):
    """Scope every row to the Shanghai session. A stale/future file is never a live quote."""
    rows={}
    book=store.load(store.state/"relay/market-clock",day+".json")
    for hm,value in book.items():
        if hm in clock.SESSION and (raw:=checked(value,day,now)) and clock.cash_time(raw)==hm:
            if hm!="15:00" or raw.get("settled"):
                rows[hm]=raw
    for key in ("last_close_pulse","market_pulse"):
        if raw:=checked(feed.get(key),day,now):
            hm=clock.cash_time(raw)
            if hm not in clock.SESSION or hm=="15:00" and not raw.get("settled"):
                continue
            if hm not in rows or raw["as_of"]>=rows[hm]["as_of"]:
                rows[hm]=raw
    return rows


def point(row,key,scope):
    if not row:
        return
    if key in ("amount","volume"):
        value=row[("trading" if scope=="both" else scope)+"_"+key]
    else:
        value=row[key]
    return value/METRICS[key][2]


def breadth(base,key):
    counts=[base.get(k) for k in ("up_count","down_count","flat_count")]
    if not all(type(x) is int and x>=0 for x in counts) or not sum(counts):
        return
    pct=daily_value(base,"advancing_pct")
    if pct is not None and abs(100*counts[0]/sum(counts)-pct)<.00001:
        return dict(advancing_pct=pct,advancing=counts[0],declining=counts[1]).get(key)


def paired(tables,baseline,day,scope):
    """Keep one consistent exchange universe across an entire completed session."""
    curves=[]
    for exchange,code in zip(("sh","sz"),clock.CODES):
        if scope not in ("both",exchange):
            continue
        curve=tables[code].get(day)
        if not clock.usable(curve,day,exchange,baseline):
            return ()
        curves.append(curve)
    return tuple(curves)


def reading(curves,hm,key):
    if not curves or hm not in clock.TAPE or key not in ("amount","volume"):
        return
    i=clock.TAPE.index(hm)
    column=0 if key=="amount" else 1
    return sum(curve[i][column] for curve in curves)/METRICS[key][2]


def close_rows(curves,day,scope):
    """Timestamped closes only, no interpolation between minute boundaries."""
    prefix="trading" if scope=="both" else scope
    return {hm:{"date":day,"as_of":day+"T"+hm+":00+08:00","settled":hm=="15:00",
                prefix+"_amount":sum(t[i][0] for t in curves),
                prefix+"_volume":sum(t[i][1] for t in curves)}
            for i,hm in enumerate(clock.TAPE)}


def other_end(hm,anchor):
    # A live 09:30:58 snapshot includes trades after the opening auction.
    # A completed *historical* minute brackets its unknown second-level value.
    # Never use another session, lunch, or tomorrow to bound a partial minute.
    if (hm not in clock.TAPE or hm in ("11:30","15:00") or
            anchor.get("settled") or anchor["as_of"][17:19]=="00"):
        return
    return clock.TAPE[clock.TAPE.index(hm)+1]


def show(value,unit):
    if unit=="家" and value==round(value):
        return f"{value:,.0f} 家"
    return f"{value:,.2f}"+("" if unit=="%" else " ")+unit


def change(value,base,unit):
    delta=value-base
    if abs(delta)<1e-8:
        return "持平"
    if unit=="%":
        return ("上升" if delta>0 else "下降")+f" {abs(delta):.2f} 个百分点"
    size=abs(delta)
    amount=show(size,unit) if size>=.005 or unit=="家" else (f"{size*10000:,.2f} 万"+unit[1:])
    ratio=abs(delta/base*100) if base else None
    part=("，幅度不足 0.01%" if 0<ratio<.005 else f"（{ratio:.2f}%）") if ratio is not None else ""
    return ("增加" if delta>0 else "减少")+" "+amount+part


def trace(current,other,pair,key,scope,hm):
    """A path only uses real measurements for the pair. A missing minute breaks the line."""
    if key not in ("amount","volume") or len(current)<3 or hm not in clock.TAPE:
        return []
    scales=METRICS[key][2]
    indices=[clock.TAPE.index(t) for t in current if t<=hm and t in clock.TAPE]
    if len(indices)<3:
        return []
    result=[]
    for i,when in enumerate(clock.TAPE[:clock.TAPE.index(hm)+1]):
        if i<min(indices):
            continue
        a=point(current.get(when),key,scope)
        b=(sum(seq[i][0 if key=="amount" else 1] for seq in pair)/scales
           if pair else point(other.get(when),key,scope))
        result.append([when,round(a,5) if a is not None else None,round(b,5) if b is not None else None])
    return result if sum(a is not None and b is not None for t,a,b in result)>=3 else []


def reports(query,key,anchor,history,ref,curve,upper):
    title,unit,_=METRICS[key]
    stamp=anchor["as_of"][11:19]
    session=anchor["date"]
    hm=clock.cash_time(anchor)
    current=point(anchor,key,query.scope)
    summaries=[]
    statements=[]
    metrics=[]
    if query.offset:
        metrics=[("前一交易日" if query.offset==1 else "上上个交易日",history[-1:],1)]
    else:
        if query.count!=1:
            metrics.append(("前一交易日",history[-1:],1))
        for n in ([query.count] if query.explicit or query.count==1 else [5,20]):
            metrics.append(("前一交易日" if n==1 else f"前 {n} 个交易日均值",history[-n:],n))
    for label,rows,expected in metrics:
        observed=[n for day,n in rows if n is not None]
        n=len(observed)
        if not n:
            continue
        mean=statistics.fmean(observed)
        if expected>1 and n<2:
            continue
        tag=label if n==expected else f"前 {expected} 日中可比的 {n} 日均值"
        desc=tag+("（"+rows[-1][0][5:]+"）" if expected==1 else "")
        base=dict(label=tag,days=expected,observed=n,value=round(mean,7))
        summaries.append(base)
        ends=[upper[d] for d,v in rows if v is not None and d in upper]
        if len(ends)==n and (ceiling:=statistics.fmean(ends))>mean:
            base["upper"]=round(ceiling,7)
            if mean<=current<=ceiling:
                statements.append(f"落在{desc}的分钟区间 {show(mean,unit)} 至 {show(ceiling,unit)} 内，暂不能判断增减")
                continue
            desc+="的分钟起点"
        statements.append(f"较{desc}"+change(current,mean,unit))
    heading=NAMES[query.scope]+title
    value=show(current,unit)
    first=f"**{heading} {value}**"
    if statements:
        first+="，"+statements[0]+"。"
        if len(statements)>1:
            first+="\n"+"，".join(statements[1:])+"。"
    valid=sum(v is not None for _,v in history)
    if not summaries:
        first+="。"+("可比样本不足，暂时无法计算区间均值。" if valid else "所选日期缺少同刻记录，暂时无法判断增减。")
        if not anchor.get("settled"):
            first+="盘中读数不能直接与全天收盘值比较。"
    elif valid<query.count and not query.offset:
        if history[-1][1] is None:
            first+=" 前一交易日这一时点缺数。"
        first+=f" 有效对照 {valid}/{query.count} 天，缺报日留空。"
    first+=f" [{ref}]"
    view=None
    if valid and summaries:
        view=dict(ref=ref,name=heading,unit=unit,at=stamp,minute=hm,date=session,
                  current=round(current,7),history=[[d,round(v,7) if v is not None else None] for d,v in history],
                  baselines=summaries,trace=curve)
    return first,view


def compare(store,query,emit):
    now=store.now
    today=now.date()
    feed=store.load(store.out,"stock-quotes.json")
    if feed.get("source")!="sxdata_relay":
        feed={}
    live,status=public_pulse(feed,now)
    trading=is_trading_day(today) is True and now.strftime("%H:%M")>="09:30"
    session=today if trading else previous_trading_day(today)
    if not session:
        return "暂时没有可核对的沪深交易日。",[],None
    day=session.isoformat()
    current=read_at(store,feed,day,now)
    if not live or live.get("date")!=day or current.get("15:00") and not live.get("settled"):
        live=current.get("15:00")
        status="收盘快照" if live else None
    if query.hm:
        if query.hm not in clock.SESSION or query.hm=="13:00":
            return "请选沪深交易时段内的时点，上午 09:30 至 11:30，下午 13:01 至 15:00。",[],None
        if trading and query.hm>now.strftime("%H:%M"):
            return f"今天还没到 {query.hm}，暂时没有该时点的成交记录。",[],None
        anchor=current.get(query.hm)
        status="收盘快照" if query.hm=="15:00" else "指定时点快照"
    else:
        anchor=live
    daily={}
    duplicates=set()
    facts=store.load(store.out,"market-fundamentals.json").get("history",[])
    for row in facts if isinstance(facts,list) else []:
        if not isinstance(row,dict) or not isinstance(row.get("date"),str):
            continue
        if row["date"] in daily:
            duplicates.add(row["date"])
        daily[row["date"]]=row
    for t in duplicates:
        del daily[t]
    tables={code:store.load(store.state/"relay/market-clock",code+".json") for code in clock.CODES}
    # Both sides of a completed comparison use the same minute boundary.
    # A 10:30:58 live snapshot must never displace a verified 10:30:00 close.
    filled=False
    if (not trading or now.hour>=15) and set(query.metrics)<={"amount","volume"}:
        at=query.hm or "15:00"
        if at in clock.TAPE and (curves:=paired(tables,daily.get(day),day,query.scope)):
            current=close_rows(curves,day,query.scope)
            anchor=current[at]
            status="收盘累计" if at=="15:00" else "分钟累计"
            filled=True
    if not anchor:
        when=" "+query.hm if query.hm else ""
        return f"{day}{when} 暂无可核对的沪深同刻读数，不能据此判断增减。",[],None
    hm=clock.cash_time(anchor)
    if hm=="13:00":
        # The first afternoon print can include new trades. Never silently use 11:30.
        status="午后首笔快照"
    if hm not in clock.SESSION or (hm=="15:00" and not anchor.get("settled")):
        return "收盘确认仍在更新，暂时无法比较两市同刻读数。",[],None
    current[hm]=anchor
    prev=previous_trading_day(session)
    days=list(clock.sessions(prev,query.count))
    if len(days)!=query.count:
        return "所选日期超出已核对的沪深交易日历。",[],None
    if query.offset:
        days=days[-1:]
    emit("step",label="对齐交易日和沪深时点",detail=f"{day} {hm}，检查前 {len(days)} 个交易日")
    turnover=bool(set(query.metrics)&{"amount","volume"})
    pairs={d:paired(tables,daily.get(d),d,query.scope) if turnover else () for d in days}
    # Do not open 60 snapshot files when verified curves contain all fields.
    need_snapshots=not set(query.metrics)<={"amount","volume"} or hm not in clock.TAPE
    archive={d:read_at(store,feed,d,now) if need_snapshots or not pairs[d] else {} for d in days}
    stamp=anchor["as_of"][11:19]
    next_hm=other_end(hm,anchor) if turnover else None
    notes=[]
    sources=[]
    charts=[]
    kinds=set()
    for ref,key in enumerate(query.metrics,1):
        history=[]
        upper={}
        for d in reversed(days):
            v=reading(pairs[d],hm,key)
            if v is not None:
                kinds.add("minute")
                if next_hm:
                    upper[d]=reading(pairs[d],next_hm,key)
            else:
                v=point(archive[d].get(hm),key,query.scope)
                if v is not None:
                    kinds.add("snapshot")
            if v is None and hm=="15:00" and key not in ("amount","volume"):
                v=breadth(daily.get(d,{}),key)
                if v is not None:
                    kinds.add("breadth")
            history.append((d,v))
        curve=trace(current,archive[days[0]],pairs[days[0]],key,query.scope,hm)
        if curve and pairs[days[0]]:
            kinds.add("minute")
        text,card=reports(query,key,anchor,history,ref,curve,upper)
        notes.append(text)
        if card:
            charts.append(card)
        sources.append(dict(label=NAMES[query.scope]+METRICS[key][0]+" 同刻对照",date=day,count=1+sum(v is not None for _,v in history),
                            href="/#overview",ref=ref))
    emit("step",label="核对可比样本和增减幅度",detail="按原始值计算，缺失时点不补零")
    header=day+" "+stamp+" "+status
    if not trading:
        header="当前休市，最近交易日为 "+header
    if trading and not query.hm and now.hour>=15 and not anchor.get("settled"):
        header+="，尚未确认收盘"
    end=[]
    if "minute" in kinds or filled:
        end.append("历史成交按沪深 A 股分钟数据累计，含开盘集合竞价，剔除盘后交易。" if query.scope=="both"
                   else "该市场历史成交按 A 股分钟数据累计，含开盘集合竞价，剔除盘后交易。")
    if "breadth" in kinds:
        end.append("收盘涨跌家数取沪深 A 股日表，平盘计入占比分母。")
    if next_hm and "minute" in kinds:
        end.append(f"快照取 {stamp}。历史差额以 {hm} 整为基准，用 {hm} 到 {next_hm} 的累计范围判断方向。")
    if not anchor.get("settled") and "snapshot" in kinds:
        end.append(f"同分钟快照按 {hm} 对齐，秒数可能不同。")
    answer=header+"\n\n"+"\n\n".join(notes)+("\n\n"+"".join(end) if end else "")
    return answer,sources,dict(layout="clock",comparisons=charts) if charts else None


def answer(store,question,recent,emit):
    if not hasattr(store,"state") or not hasattr(store,"load") or not (query:=parse(question,recent)):
        return
    emit("step",label="核对行情时点和统计口径",detail=NAMES[query.scope]+"  "+"、".join(METRICS[k][0] for k in query.metrics))
    return compare(store,query,emit)
