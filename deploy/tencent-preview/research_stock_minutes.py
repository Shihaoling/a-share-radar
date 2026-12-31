"""Exact-minute comparisons from closed stock sessions, independent of market turnover."""
from datetime import date,timedelta
import re
from math import fsum

from research_assistant_skills import normalized
import research_windows as windows
import research_stock_flows as stocks
import stock_minute_books as archive

METRIC=re.compile(r"stock_(price|change)_(\d\d)(\d\d)")
CLOCK=re.compile(r"(?<!\d)(上午|下午)?(\d\d?)(?::(\d\d)|[点时](半|\d{1,2})?分?)(?!\d)")
COUNT=re.compile(r"(?:前|近|过去|往前|最近)("+windows.NUM+r")(?:个)?(?:交易日|天|日)")
DATE=re.compile(r"(?<!\d)(?:20\d\d[年./-])?\d{1,2}[月/-]\d{1,2}(?:日|号)?(?!\d)")
IGNORE=re.compile(r"成交|换手|资金|两市|大盘|北向|南向|类股|板块|指数|etf|基金|港股|估值|市盈率|股息|行业|公告|研报|资讯|新闻|最高|最低|预测|买入|卖出|涨停|跌停|相关性|波动率|开盘价|收盘价|前复权|后复权|原因|推荐|收益率|同比|方差|中位数|涨幅排名|是否适合|为什么|为何|如何操作|怎么办|看好|预测|影响|走势预判|板块|选股|[0-9]分钟|分位数|持仓")
SLOTS={"09:30":-1,**{hm:n for n,hm in enumerate(archive.EXPECTED)}}


def minute(key):
    if isinstance(key,str) and (hit:=METRIC.fullmatch(key)):
        return hit[2]+":"+hit[3]
    return ""


def key_for(hm,change):
    return "stock_"+("change_" if change else "price_")+hm.replace(":","")


def packet(store,target,key,interval):
    hhmm=minute(key)
    if (target.kind!="stock" or target.via or not archive.CODE.fullmatch(target.code) or hhmm not in SLOTS):
        raise ValueError("只支持境内股票的 09:30 记录和两个交易时段内的分钟收盘价")
    if len(interval.dates)>archive.N:
        raise ValueError("历史分时最多覆盖最近60个已收盘交易日")
    source=("stock_minutes",)
    if source not in store.cache:
        store.cache[source]=archive.books(store.state,store.now)
    index=store.cache[source]
    pos=SLOTS[hhmm]
    values={}
    for d in interval.dates:
        if d not in index:
            continue
        cache_key=("stock_price_book",d,target.code)
        if cache_key not in store.cache:
            store.cache[cache_key]=archive.read(store.state,target.code,d,index)
        frame=store.cache[cache_key]
        if not frame:
            continue
        value=frame["opening"] if pos<0 else frame["prices"][pos]
        if not archive.positive(value):
            continue
        if key.startswith("stock_change_"):
            prior=frame["previous_close"]
            if not prior:
                continue
            value=(value/prior-1)*100
        values[d]=value
    return values


def raw(values,key):
    hm=minute(key)
    change=key.startswith("stock_change_")
    title=hm+(" 涨跌幅" if change else " 股价")
    method="相对各自前收的涨跌幅" if change else "原始价格，未复权"
    basis="盘后核验的"+("09:30 单列价格" if hm=="09:30" else hm+" 分钟收盘价")+"，"+method+"。缺失日留空"
    return values,set(),title,"%" if change else "元",basis,True


def link(code,day,hm):
    return "/asset/?type=stock&code="+code+"#minute-"+day+"-"+hm.replace(":","")


def spec(store,question,context,recent):
    # Keep a separator between the ticker, date and clock through NFKC whitespace removal.
    q=normalized(re.sub(r"(?<=\d)\s+(?=\d)","，",question))
    if len(q)>150 or IGNORE.search(q):
        return
    hits=list(CLOCK.finditer(q))
    if len(hits)!=1 or len(DATE.findall(q))>1 or len(COUNT.findall(q))>1:
        return
    hit=hits[0]
    h=int(hit[2])
    if hit[1]=="下午" and h<12:
        h+=12
    if hit[1]=="上午" and h>=12 or hit[1]=="下午" and not 12<=h<=18:
        return
    m=int(hit[3] or (30 if hit[4]=="半" else hit[4] or "0"))
    if h>=24 or m>=60:
        return
    hm=f"{h:02}:{m:02}"
    short=CLOCK.sub("",q).strip(",。?!")
    follow=bool(recent and re.fullmatch("(?:那|改成|换成|同样看|再看|的|呢|如何|吗|怎么样|看看|涨跌幅|股价|涨幅|再比较){0,6}",short))
    if not follow and not re.search("价格|价位|股价|涨跌幅|涨幅|分时|多少钱|同一时刻|同时刻|相同时刻",q):
        return
    if not hasattr(store,"state"):
        return
    code=stocks.identify(store,q)
    if code is False:
        return
    if follow and not code:
        kind="涨" in short if re.search("涨跌幅|股价|涨幅",short) else None
        for item in reversed(recent[-8:]):
            if item.get("role")!="user":
                continue
            last=item.get("text","")
            previous=spec(store,last,context,()) if last else None
            if previous:
                return (*previous[:2],hm,*previous[3:5],kind if kind is not None else previous[5])
            old=normalized(last)
            if not re.fullmatch(r"(?:那|改成|换成|再看)?"+CLOCK.pattern+r"(?:的)?(?:涨跌幅|股价|涨幅)?(?:呢|吗)?[?。]?",old):
                return
            if kind is None and re.search("涨跌幅|股价|涨幅",old):
                kind="涨" in old
        return
    if not code and re.search("这只股票|该股|当前个股|这只股|本页",q):
        choices=context.get("subjects",[])
        if len(choices)==1 and choices[0].get("type")=="stock" and choices[0].get("code") in stocks.catalog(store):
            code=choices[0]["code"]
    if not code:
        return
    has_price=bool(re.search("价格|股价|价位",q))
    has_change=bool(re.search("涨幅|涨跌幅",q))
    if has_price and has_change:
        return
    today=windows.shanghai_now(store.now).date()
    end=windows.latest(store.now)
    if stamp:=DATE.search(q):
        try:
            end=windows.parse_stamp(stamp[0],today.year)
            if end>today and not re.match(r"20\d\d[年./-]",stamp[0]):
                end=end.replace(year=today.year-1)
        except ValueError:
            return
    elif re.search("今天|今日|当天",q):
        end=today
    elif re.search("昨天|昨日",q):
        end=today-timedelta(days=1)
    elif re.search(r"上周|上月|上季|上年|上个|前天|去年|这周|\d{4}年",q):
        return
    elif windows.opened(today,"CN") and windows.shanghai_now(store.now).hour<15:
        end=today
    if not end:
        return
    count=0
    if n:=COUNT.search(q):
        count=windows.digits(n[1])
        if not n[0].startswith(("前","往前")) and not re.search("相比|相较|对比|往日",q):
            count-=1
        if not 0<=count<=59 or not windows.digits(n[1]):
            return
    elif "上一交易日" in q:
        count=1
    elif re.search("往日|以往|同一时刻|同时刻|相同时刻|历史|对比|相比|近几天",q):
        count=5
    return code,stocks.catalog(store)[code][0],hm,end,count,has_change


def amount(x,change):
    return (f"{x:+.2f}%" if change and x else "0.00%" if change else f"{x:,.2f} 元")


def answer(store,question,context,recent,emit):
    args=spec(store,question,context,recent)
    if not args:
        return
    import research_series as series
    import research_visuals as visuals
    code,name,hm,end,count,change=args
    emit("step",label="对齐"+name+"的 "+hm+" 分时记录",detail="核对盘后归档、收盘价和相同交易时点")
    if hm not in SLOTS:
        return "该时刻没有独立的交易分钟。可查 09:30 的单列价格，或 09:31 至 11:30、13:01 至 15:00 的分钟收盘价。",[],None
    if not archive.valid_day(end.isoformat()):
        return f"{end} 没有可核对的境内交易时段。",[],None
    latest=windows.latest(store.now)
    if not latest or end>latest:
        return f"{name}在 {end} 的盘后分钟数据还未归档，暂时无法进行同刻比较。",[],None
    key=key_for(hm,change)
    target=series.Target("stock",code,name)
    try:
        interval=windows.trailing(end,count+1)
        points=packet(store,target,key,interval)
    except (ValueError,OSError):
        return
    day=end.isoformat()
    if day not in points:
        return f"{name}在 {day} {hm} 暂无已核验的分时记录。没有用相邻分钟或其他日期的价格代替。",[],None
    value=points[day]
    title="涨跌幅" if change else ("单列价格" if hm=="09:30" else "分钟收盘价")
    parts=[f"{name}（{code}）在 {day} {hm} 的{title}为 {amount(value,change)}。[1]"]
    previous=[points[d] for d in interval.dates[:-1] if d in points]
    if previous:
        mean=fsum(previous)/len(previous)
        delta=value-mean
        unit=" 个百分点" if change else " 元"
        detail="持平" if abs(delta)<1e-9 else ("高 " if delta>0 else "低 ")+("不到 0.001" if abs(delta)<.0005 else f"{abs(delta):,.3f}".rstrip("0").rstrip("."))+unit
        if not change and mean and abs(delta)>=1e-9:
            detail+=f"（{delta/mean*100:+.2f}%）"
        days=f"前 {count} 个交易日同一时刻"+(f"有 {len(previous)} 日可核实" if len(previous)<count else "均有记录")
        parts.append(f"{days}，样本均值为 {amount(mean,change)}。所选日比这一均值{detail}。")
        if len(previous)<count:
            missing=[x[5:] for x in interval.dates[:-1] if x not in points]
            parts.append("缺少 "+"、".join(missing[:4])+(" 等日期" if len(missing)>4 else "")+" 的有效样本，未纳入均值。")
    elif count:
        parts.append(f"前 {count} 个交易日均缺少同刻样本，暂时不能判断变化。")
    if hm=="15:00":
        observed=[d for d in points if (store.cache.get(("stock_price_book",d,code)) or {}).get("close_source")==archive.OBSERVED]
        if observed:
            dates="、".join(d[5:] for d in observed[:4])
            if len(observed)>4:
                dates+=f" 等 {len(observed)} 日"
            parts.append(dates+" 的 15:00 采用当日留存的收盘报价，已核对前两分钟和当日收盘价。")
    if not change:
        parts.append("采用未复权价格，跨除权除息日的变化不等同于持有收益。")
    ref=dict(ref=1,label=name+" 历史分时 "+hm,href=link(code,day,hm),date=day,count=len(points))
    view=None
    if len(points)>=2 and not visuals.text_only(question):
        s=series._series(store,target,key,interval,points,"CN",False)
        chart=visuals.chart(s,1)
        chart["prior_mean"]=mean
        chart["bars"]=change
        chart["basis"]+="。比较基准只包含所选日之前有记录的交易日。"
        view=dict(charts=[chart],inline=True)
    return "\n\n".join(parts),[ref],view
