"""Read-only, same-session cash flows from the overview's two public books.

No network, account data, portfolio inference or model arithmetic. Intraday
values are cumulative, so one observation per session may enter an interval.
"""
from dataclasses import dataclass, replace
from datetime import date
import re

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from research_assistant_skills import Evidence, normalized
from research_local_answers import requested_day
import research_windows as windows
from research_calculations import flows as flow_statistics

SOURCE = "https://data.eastmoney.com/zjlx/dpzjlx.html"
KEYS = ("main", "extra", "large", "medium", "small")
LABEL = dict(zip(KEYS, ("主力", "超大单", "大单", "中单", "小单")))
LABEL.update(south="南向资金", both="中小单合计")
MARKET = re.compile(r"大a股?|全a股?|a股(?:市场)?|沪深(?:两市|股市|市场)?|两市|全市场|大盘|股市大盘|股市整体|股票市场")
SIGNAL = re.compile(r"资金(?:面|动向|去向|走向|方向|流|情况|净|进出|出入)|(?:净流[入出]|流入流出)|主力(?:资金|动向|进出|在|流|净|撤)|超?大单|中小?单|小单|南[向下]资金|港股通(?:资金|净)|北[向上]资金|(?:沪|深)股通(?:资金|净)")
SOUTH = re.compile("南向|南下|港股通")
NORTH = re.compile("北向|北上|沪股通|深股通")
UNRELATED = re.compile(r"个股|板块|行业|etf|基金|债券|融资|外资|期货|黄金|港股(?!通)|美股|[0-9]{6}|哪[些个]|排名")
SOURCE_NAMES = {"east":"东方财富 · 沪深两市分档资金", "book":"沪深个股盘后汇总", "south":"港股通 · 南向资金", "north":"北向资金"}


READING_WORDS = re.compile(
    r"请问|麻烦|帮我|帮忙|给我|告诉我|想知道|能否|能不能|可以|请|查看|查一?下|查询|看一?下|看看|查|说一?下|说说|简单|简要"
    r"|汇总|总结|分析一下|概括|介绍|一下|列出|分别|具体|明细|数据|情况|显示|提供|最新|目前|现在|当前|此刻|截至|截止"
    r"|实时|当日|当天|盘中|收盘时|收盘后?|盘后|最近一个交易日|单日|累计|统计|合计|共计|总共|一共|整体|总额|金额|总量|数值"
    r"|趋势|日均|平均|合起来|总计|合计|加起来|加总|总和|小计|合共|求和|日合计|累加|一共有|天数|几天|最多|最少|最大|最小|表现|详细|东方财富|东财|个股分档|个股汇总|资金流向|资金面|资金动向|资金进出|资金去向|资金方向|资金走向|资金流(?![入出])"
    r"|主力|南向|北向|南下|北上|港股通|沪股通|深股通|分档|各档|超大单|大单|中小单|中单|小单|资金|流向|流动|流入|流出|净额|净|流进"
    r"|流走|撤出|撤场|进场|离场|出场|进出|买入|卖出|买卖|怎么样|怎样|如何|多少钱|多少|什么样|多大|额度|亿|人民币|港元|元|变化"
    r"|对比|比较|相比|比|增加|减少|差了|差|较|多了|少了|以及|跟|还是|或者|或|是不是|是否|有没有|进|出|是|在|有|为|都|呢|吗|啊|吧"
    r"|了|的|各|和|与|及|再|那|也|只看|仅看")


def _int(n):
    return type(n) is int and abs(n) <= 10**15


def _gross(r):
    return (isinstance(r, dict) and all(_int(r.get(k)) for k in ("buy","sell","net"))
            and min(r["buy"], r["sell"]) >= 0 and r["buy"]-r["sell"] == r["net"])


def _valid_row(row):
    if not isinstance(row,list) or len(row)!=6 or not all(_int(x) for x in row[1:]):
        return False
    main, parts = row[1], row[2]+row[3]
    return abs(main-parts)<=max(65536, 1e-6*max(abs(main),abs(parts)))


def _nets(row):
    return {k:{"net":n} for k,n in zip(KEYS,row[1:])}


def _stamp(clock):
    if not isinstance(clock,str) or not re.fullmatch(r"\d\d:[0-5]\d:[0-5]\d",clock):
        return False
    return "09:30:00"<=clock<="11:30:00" or "13:00:00"<=clock<="15:00:00"


def _valid(packet):
    return (isinstance(packet,dict) and packet.get("schema_version")==1
            and packet.get("source")==SOURCE and packet.get("currency")=="CNY"
            and packet.get("columns")==list(KEYS))


def _rows(packet,key):
    r=packet.get(key)
    return r if isinstance(r,list) else []


def _daily(packet,day):
    matches=[r for r in _rows(packet,"history") if _valid_row(r) and r[0]==day]
    return matches[0] if len(matches)==1 else None


def _latest(packet,day,clock):
    """Follow the overview's precedence at lunch, auction, and on net-only feeds."""
    snap=packet.get("snapshot")
    snap=snap if isinstance(snap,dict) else {}
    orders=snap.get("orders")
    stamp=snap.get("as_of")
    if not (_stamp(stamp) and stamp<=clock and isinstance(orders,dict)
            and all(_gross(orders.get(k)) for k in KEYS)
            and all(orders["main"][f]==orders["extra"][f]+orders["large"][f] for f in ("buy","sell","net"))):
        stamp=None
    daily=_daily(packet,day) if clock>="15:00:00" else None
    last=None
    for row in _rows(packet,"points")[-240:]:
        if not _valid_row(row) or not isinstance(row[0],str):
            continue
        end=row[0]+":00"
        if _stamp(end) and end<=clock and (last is None or row[0]>last[0]):
            last=row
    candidate=daily or last
    if candidate:
        at="15:00:00" if daily else last[0]+":00"
        if (not stamp or (daily and packet.get("closing")=="net")
                or (at>stamp and (at=="15:00:00" or stamp<"13:00:00"<=at or _age(stamp,clock)>60))):
            return at,_nets(candidate)
    if stamp:
        return stamp,{k:{f:orders[k][f] for f in ("buy","sell","net")} for k in KEYS}
    return "",{}


def _age(start,end):
    def seconds(clock):
        h,m,s=map(int,clock.split(":"))
        return h*3600+m*60+s
    return seconds(end)-seconds(start)


def archive(store):
    """Merged by date, newest published close wins over a stale archive."""
    key=("cash","verified_history")
    cache=getattr(store,"cache",{})
    if key in cache:
        return cache[key]
    saved={}
    for name in ("order-history","intraday"):
        block=store.load(store.out,"capital-flows/"+name+".json")
        if not _valid(block):
            continue
        seen=set()
        for row in _rows(block,"history"):
            if not _valid_row(row) or not isinstance(row[0],str):
                continue
            d=row[0]
            if d in seen:
                saved.pop(d,None)
                continue
            seen.add(d)
            if d==block.get("date") and name=="intraday" and block.get("closing")=="pending":
                continue
            saved[d]=row
    cache[key]=saved
    return saved


def _east(store,day,now,gross=False):
    feed=store.load(store.out,"capital-flows/intraday.json")
    today=now.date().isoformat()
    packet=feed
    settled=archive(store).get(day) if day<today else None
    if settled and not gross:
        return "15:00:00","收盘",_nets(settled)
    if feed.get("date")!=day and day<today:
        packet=store.load(store.out,"capital-flows/intraday-archive/"+day+".json")
    # The historical daily series may have been settled *after* the archive.
    # Retain gross legs only when all five net totals match the newer source.
    if _valid(packet) and packet.get("date")==day:
        clock=now.strftime("%H:%M:%S") if day==today else "23:59:59"
        at,data=_latest(packet,day,clock)
        if settled:
            if at=="15:00:00" and all(data[k]["net"]==v for k,v in zip(KEYS,settled[1:])):
                return at,"收盘",data
            return "15:00:00","收盘",_nets(settled)
        if data:
            target=min(clock,"15:00:00")
            if "11:30:00"<target<"13:00:00":
                target="11:30:00"
            if at=="15:00:00":
                state="收盘" if packet.get("closing") in ("confirmed","net") else "收盘核对中"
            elif _age(at,target)>60 or at<"13:00:00"<=target or target=="15:00:00":
                state="更新延迟" if day==today else "缺少收盘值"
            else:
                state="午间收盘" if at=="11:30:00" else "当日累计"
            return at,state,data
    # A settled prior session can be looked up by date in the 20-day net series.
    if settled:
        return "15:00:00","收盘",_nets(settled)
    return "","暂无该交易日的沪深资金数据",{}


def _book(store,day,scope):
    packet=store.load(store.out,"capital-flows/overview.json")
    for row in _rows(packet,"history") if packet.get("schema_version")==1 else ():
        if not isinstance(row,dict) or row.get("date")!=day:
            continue
        b=row.get("a" if scope=="book" else "south")
        if not isinstance(b,dict) or b.get("date")!=day:
            break
        if scope=="south":
            if b.get("closed") is True:
                return "","港股通休市",{}
            if (b.get("currency")=="HKD" and _gross(b) and _gross(b.get("sh")) and _gross(b.get("sz"))
                    and all(b[k]==b["sh"][k]+b["sz"][k] for k in ("buy","sell","net"))):
                return "","盘后",{"south":{k:b[k] for k in ("buy","sell","net")}}
        else:
            keys=("main","medium","small")
            if b.get("currency")=="CNY" and all(_gross(b.get(k)) for k in keys):
                return "","盘后",{k:{f:b[k][f] for f in ("buy","sell","net")} for k in keys}
    return "","当日数据待披露",{}

@dataclass(frozen=True)
class Request:
    day: str
    scope: str = "east"
    keys: tuple = KEYS
    span: int = 1
    gross: bool = False
    compare: bool = False
    detail: bool = False
    origin: str = ""


def _day(q,now):
    if re.search(r"上一?(?:个)?交易日|前一(?:个)?交易日",q):
        return str(previous_trading_day(now.date()) or "")
    if day:=requested_day(q,now):
        return day
    if not is_trading_day(now.date()) or now.strftime("%H:%M")<"09:30":
        return str(previous_trading_day(now.date()) or "")
    return now.date().isoformat()


def _scope(q):
    if SOUTH.search(q):
        return "south"
    if NORTH.search(q):
        return "north"
    if re.search("盘后统计|个股汇总|个股分档|盘后汇总",q):
        return "book"
    return "east"


def _keys(q,scope):
    if scope in ("south","north"):
        return (scope,)
    masks={"main":"主力","extra":"超大单","large":"(?<!超)大单","medium":"中小?单","small":"小单"}
    keys=tuple(k for k,v in masks.items() if re.search(v,q))
    if "中小单" in q:
        return (*keys,"both")
    if keys:
        return keys
    return ("main","medium","small") if scope=="book" else KEYS


def _prior(recent,now):
    # Resolve a chain such as “大A资金流向” → “昨天呢” → “超大单呢”.
    # Stop at an unrelated user turn. Never read/model the previous answers.
    preceding=[msg for msg in recent if msg.get("role")=="user"][-5:]
    if preceding:
        return parse(preceding[-1].get("text",""),{},now,preceding[:-1])
    return None


def parse(question,context,now,recent=()):
    """Accept bounded market requests only. A remaining name may be a stock or sector."""
    q=normalized(question).strip("?,.!。；;")
    q=re.sub(r"[,，。?、!：:；;()]|(?<=流入)/(?=流出)|(?<=流出)/(?=流入)","",q)
    if not q or len(q)>96:
        return None
    now=shanghai_now(now)
    term=windows.find_window(q)
    if term:
        q=q[:term.start()]+q[term.end():]
    span=1
    market=bool(MARKET.search(q))
    scope=_scope(q)
    if scope in ("north","south") and (re.search("主力|大单|小单|中单",q) or (NORTH.search(q) and SOUTH.search(q))):
        return None
    signal=SIGNAL.search(q) or re.search(r"主力|南向|北向|港股通|沪股通|深股通|大单|资金流|资金是?流|资金在|流出|流入|净额",q)
    follow=None
    if not market and recent and (signal or term or re.search(r"昨日|昨天|前天|交易日|今天|今日|现在|目前|当前|最新|实时|买入|卖出|金额|分档|明细|\d+[月/-]\d+",q)):
        follow=_prior(recent,now)
    if not signal and not follow and not (market and "资金" in q):
        return None
    if not (market or follow or scope in ("north","south")) and (
            context.get("page") in ("asset","sector","sectors","sector-detail","report-reader","stocks","funds","otc-funds")
            or context.get("page")!="overview" and context.get("subjects")
            or any(context.get(k) for k in ("asset_code","stock_code","fund_code","sector_code"))):
        return None
    # Do not treat a glossary, investment request or specific instrument as a market read.
    compare=bool(re.search(r"(?:对比|比较|相比|比|较|和|与|跟)(?:昨天|昨日|上个交易日|上一交易日|前一交易日)",q)
                 or re.search(r"(?:昨天|昨日|上个交易日|上一交易日|前一交易日)(?:相比|比较|对比|和今天|与今天)",q))
    if compare:
        q=re.sub("昨天|昨日|上个交易日|上一交易日|前一交易日","",q)
    expr=r"(?:(?:20\d\d)[年./-])?\d{1,2}[月/-]\d{1,2}(?:日|号)?|今天|今日|昨天|昨日|前天|前日|上(?:一)?个?交易日|前一个?交易日"
    if len(re.findall(expr,q))>1:
        return None
    explicit=bool(re.search(expr,q))
    rest=MARKET.sub("",re.sub(expr,"",q)).replace("市场","")
    rest=READING_WORDS.sub("",rest)
    if rest or (term and (explicit or compare)):
        return None
    if not signal and follow and not (explicit or term or compare or re.search("净额|买入|卖出|流入|流出|金额|分档|明细|现在|目前|当前|最新|实时",q)):
        return None
    if follow and not market and not re.search("北向|北上|南向|南下|港股通|沪股通|深股通|主力|大单|中单|小单|盘后|东方财富|东财",q):
        scope=follow.scope
    keys=_keys(q,scope)
    if follow and not market and scope==follow.scope and not re.search(r"主力|大单|小单|中单|分档|各档|资金流向",q):
        keys=follow.keys
    day=_day(q,now)
    origin=""
    if term:
        try:
            interval=windows.window(term[0],now,live=True)
        except (ValueError,OverflowError):
            return None
        span=len(interval.dates)
        day=interval.dates[-1] if span else interval.start
        origin=term[0]
    elif follow and not explicit and not market and not compare and not re.search("现在|目前|当前|最新|实时",q):
        day,span,origin=follow.day,follow.span,follow.origin
    gross=bool(re.search(r"(?<!净)流入|(?<!净)流出|进出|(?<!净)买入|(?<!净)卖出|买卖|明细",q))
    if re.search(r"(?:净?流入还是净?流出|净?流出还是净?流入)",q) and not re.search("多少|明细|总额|金额",q):
        gross=False
    detail=bool(re.search("多少天|日均|平均|天数|几天|最多|最少|最大|最小|如何|怎么样|怎样|表现|情况|动向|趋势|变化",q))
    return Request(day,scope,keys,span,gross,compare,detail,origin)


def _routes(q):
    three=bool(re.search("(?:三|3)大资金",q))
    domestic=three or re.search("主力|大单|小单|中单",q) or (
        MARKET.search(q) and re.search(r"(?:股|大a|全a|两市|沪深|大盘|市场)的?资金(?:流向|动向|[和与及、,])",q))
    south=three or SOUTH.search(q)
    north=three or NORTH.search(q)
    return bool(domestic or not (north or south)),bool(south),bool(north)


def lookups(question,context,now,recent=()):
    """A joint read has one calendar window and separate, never added, books."""
    q=normalized(question)
    # A date-only follow-up to a joint read keeps its original list of sources.
    if recent and re.fullmatch(r"(?:那|再看|看下)?(?:今[天日]|昨[天日]|前[天日]|本周|上周|这周|上(?:一)?个?交易日|近\d+个?交易日)(?:的|呢|[?。!])*",q):
        prior=next((normalized(row.get("text","")) for row in reversed(recent) if row.get("role")=="user"),"")
        if sum(_routes(prior))>1 and (group:=lookups(prior,context,now)):
            target=parse(q,context,now,[{"role":"user","text":"大A资金流向"}])
            if target:
                return tuple(replace(item,day=target.day,span=target.span,compare=False,origin=target.origin) for item in group)
    domestic,south,north=_routes(q)
    if domestic+south+north==1:
        single=parse(question,context,now,recent)
        return (single,) if single else ()
    # Leave independent dates and directional comparisons to the analysis path.
    if len(re.findall(r"今[天日]|昨[天日]|前[天日]|上(?:一)?个?交易日|\d+[月/-]\d+",q))>1:
        return ()
    common=re.sub("(?:三|3)大资金","主力资金",q)
    common=re.sub(r"(?:北向|北上|沪股通|深股通|南向|南下|港股通)(?:资金)?","",common)
    base=parse(common if domestic else common+"北向资金",context,now,recent)
    if not base:
        return ()
    groups=[base] if domestic else []
    if south:
        groups.append(replace(base,scope="south",keys=("south",)))
    if north:
        groups.append(replace(base,scope="north",keys=("north",)))
    return tuple(groups)


def joint_reply(results):
    lines,sources=[],[]
    for result in results:
        message,refs=reply(result,len(sources)+1)
        lines.append(message)
        sources.extend(refs)
    return "\n\n".join(lines),sources


def amount_lookup(question):
    """Allow factual gross amounts independently of personal trading advice."""
    q=normalized(question)
    return (bool(re.search(r"(?:主力|资金|大单|中单|小单|港股通|南向|北向)",q))
            and bool(re.search("多少|金额|总额|净额|分档|明细|数据|统计|情况|额度"
                               "|(?:主力|南向|北向|中单|小单|大单)(?:资金)?(?:今天|目前)?(?:有|有没有|是否|是在|在)(?:买入|卖出)",q))
            and not re.search(r"应该|能不能|要不要|我(?!查|看)|适合|该不该|可以|建议|跟随|操作|该买|该卖|推荐",q))


def focus_plan(plan,question,now):
    """Don't allow an ambiguous planned lookup to replace a named cash book."""
    q=normalized(question)
    domestic,south,north=_routes(q)
    day=requested_day(q,now)
    reads=[]
    if domestic:
        terms=["盘后统计"] if re.search("盘后统计|个股汇总|个股分档|盘后汇总",q) else []
        if not terms and not south and not north:
            # Keep the planner's historical date or named tier if it fits.
            if any(k=="flows" and _scope(normalized("".join(t)))=="east" and (not day or day==d)
                   and (not t or parse("".join(t),{},now)) for k,t,d in plan):
                return plan
        reads.append(("flows",terms,day))
    if south:
        reads.append(("flows",["南向资金"],day))
    if north:
        reads.append(("flows",["北向资金"],day))
    return (reads+[step for step in plan if step[0]!="flows"])[:4]


def related(question):
    q=normalized(question)
    return (bool(SIGNAL.search(q)) and bool(MARKET.search(q) or re.match(r"(?:我看|听说|今天|今日|为什么|目前|现在|请问|分析一下)*(?:主力资金|南向资金|北向资金|南下资金|北上资金|港股通|沪股通|深股通)",q))
            and not UNRELATED.search(q) and not re.search(r"定义|公式|是什么意思|怎么计算|[哪什][个么]意思|怎么定义",q))


def _sessions(day,n):
    days=[day]
    while len(days)<n:
        prev=previous_trading_day(days[-1])
        if not prev:
            break
        days.append(prev.isoformat())
    return days


def _read(store,query):
    day=query.day
    now=shanghai_now(store.now)
    try:
        target=date.fromisoformat(day)
    except (ValueError,TypeError):
        return {"status":"日期无效，请提供完整交易日期。"}
    if target.isoformat()!=day:
        return {"status":"日期格式无效。"}
    if target>now.date():
        return {"status":day+" 尚未到来，没有已发生的资金流向。"}
    if is_trading_day(day) is None:
        return {"status":day+" 暂无可核对的交易日历。"}
    if not query.span:
        return {"status":day+" 起的所选区间内，沪深暂无已开市的交易日。"}
    if not is_trading_day(day):
        return {"status":day+" 沪深休市，没有当日资金流向。"}
    if target==now.date() and now.strftime("%H:%M")<"09:30":
        return {"status":day+" 沪深尚未开盘，当日资金流向待更新。"}
    if query.scope=="north":
        return {"status":"站内没有可核实的北向资金净买入额。"}
    days=_sessions(day,query.span)
    if len(days)!=query.span:
        return {"status":"所选区间超出可核对的交易日历。"}
    rows=[]
    missing=[]
    closed=[]
    saved=archive(store) if query.scope=="east" else {}
    for d in days:
        if query.scope=="east":
            if d<str(now.date()) and query.span>1 and d not in saved and not (store.out/"capital-flows/intraday-archive"/(d+".json")).is_file():
                missing.append(d)
                continue
            at,state,data=_east(store,d,now,query.gross and query.span<=60)
        else:
            at,state,data=_book(store,d,query.scope)
        if query.span>1 and state=="港股通休市":
            closed.append(d)
            continue
        if not data:
            if query.span==1:
                return {"status":d+" "+SOURCE_NAMES[query.scope]+"，"+state+"。"}
            missing.append(d)
            continue
        if (d!=day or d<str(now.date())) and state not in ("收盘","盘后") and query.span>1:
            missing.append(d)
            continue
        if "both" in query.keys:
            data["both"]={k:data["medium"][k]+data["small"][k] for k in data["medium"]}
        rows.append((d,at,state,data))
    if not rows:
        if len(closed)==len(days):
            return {"status":"所选区间港股通休市。"}
        return {"status":f"{days[-1]} 至 {day}，{SOURCE_NAMES[query.scope]}没有可核对的日值。"}
    if any(k not in r[3] for k in query.keys for r in rows):
        return {"status":"该口径未单列所选档位。"}
    sums={}
    samples={}
    stats={}
    expected=tuple(d for d in reversed(days) if d not in closed)
    for k in query.keys:
        sums[k]={f:sum(r[3][k][f] for r in rows) for f in ("buy","sell","net") if all(f in r[3][k] for r in rows)}
        samples[k]=[(r[0],r[3][k]["net"]) for r in reversed(rows)]
        if query.span>1:
            stats[k]=flow_statistics(samples[k],expected)
    result={"start":days[-1],"day":day,"last":rows[0][0],"time":rows[0][1],"status":rows[0][2],
            "sessions":len(rows),"amounts":sums,"currency":"HKD" if query.scope=="south" else "CNY",
            "expected":expected,"missing":list(reversed(missing)),"closed":closed,"samples":samples,"statistics":stats}
    # Only compare a full session to the previous close automatically.
    if query.compare or (query.span==1 and query.scope=="east" and rows[0][2]=="收盘" and query.keys==KEYS and not query.gross):
        if previous:=previous_trading_day(day):
            old=_read(store,Request(previous.isoformat(),query.scope,
                                    query.keys if query.compare else ("main",),gross=True))
            if old.get("amounts") and old["status"] in ("收盘","盘后"):
                result["previous"]={"day":old["day"],"amounts":old["amounts"]}
    return result


def _fmt(n):
    if n and abs(n)<500000:
        if abs(n)<10000:
            return f"{abs(n):,} 元"
        return f"{abs(n)/10000:,.2f} 万元"
    return f"{abs(n)/1e8:,.2f} 亿元"


def _net(n):
    return ("净流入 " if n>0 else "净流出 " if n<0 else "净额为 ")+_fmt(n)


def _format(q,data):
    if not data.get("amounts"):
        return data["status"]
    rows=data["amounts"]
    lead={"east":"沪深两市","south":"港股通"}.get(q.scope,SOURCE_NAMES[q.scope])
    if q.span>1:
        period=f"{data['start']} 至 {data['day']}，{data['sessions']} 个交易日累计"
        if data["missing"]:
            period=f"{data['start']} 至 {data['day']}，已取得 {data['sessions']}/{len(data['expected'])} 个交易日"
        if data.get("closed"):
            period+=f"（另有 {len(data['closed'])} 日港股通休市）"
        if data["time"] and data["status"]!="收盘":
            period+=f"（截至 {data['time']}，{data['status']}）"
    else:
        period=data["day"]
        if data["time"]:
            period+=" "+data["time"]
        period+=" "+data["status"]
    lines=[]
    for k,row in rows.items():
        prefix="已知小计 · " if data["missing"] else ""
        lines.append(prefix+LABEL[k]+_net(row["net"]))
        if q.gross and "buy" in row:
            lines.extend(("流入 "+_fmt(row["buy"]),"流出 "+_fmt(row["sell"])))
    if q.span>1 and q.detail:
        k=next(iter(rows))
        stats=data["statistics"][k]
        lines.append("")
        days=f"净流入 {stats['positive']} 天，净流出 {stats['negative']} 天"
        if stats["flat"]:
            days+=f"，持平 {stats['flat']} 天"
        lines.append((LABEL[k]+" · " if len(rows)>1 else "")+days+"，日均"+_net(round(stats["mean"]))+"。")
        if "last5" in stats:
            lines.append("最近 5 个交易日"+_net(stats["last5"])+"，"+stats["last"][0][5:]+" "+_net(stats["last"][1])+"。")
        if stats["n"]>=3:
            if stats["max"][1]>0 and stats["min"][1]<0:
                lines.append(f"单日净流入最多为 {stats['max'][0][5:]} 的 {_fmt(stats['max'][1])}，净流出最多为 {stats['min'][0][5:]} 的 {_fmt(stats['min'][1])}。")
            if stats["net"]*stats["excluding_peak"]<0:
                lines.append("剔除 "+stats["largest_abs"][0][5:]+" 这一天，其余日期合计"+_net(stats["excluding_peak"])+"。")
    if data.get("missing"):
        lost=data["missing"]
        if len(lost)>7:
            lines.append(f"缺 {len(lost)} 天，从 {lost[0]} 到 {lost[-1]} 有缺口，未将缺失值计作零。")
        else:
            lines.append("缺少 "+"、".join(lost)+"，未计入小计。")
    if q.gross and any("buy" not in r for r in rows.values()):
        lines.append("该时点仅有净额，未取得同口径的流入和流出总额。" if q.span==1 else
                     "部分日期只有净额，无法核对区间的流入和流出总额。")
    if prior:=data.get("previous"):
        if not q.compare:
            before,after=prior["amounts"]["main"]["net"],rows["main"]["net"]
            if before*after<0:
                lines.insert(1,f"上一交易日为{_net(before)}。")
            elif before*after>0 and abs(before-after)>=500000:
                move="扩大" if abs(after)>abs(before) else "收窄"
                lines.insert(1,f"较上一交易日{move} {_fmt(after-before)}。")
        else:
            lines.append("上一交易日（"+prior["day"]+"）")
            lines.extend(LABEL[k]+_net(row["net"]) for k,row in prior["amounts"].items())
    elif q.compare:
        lines.append("上一交易日同口径数据暂不可用。")
    if q.keys==KEYS and not q.gross:
        lines.insert(2 if data.get("previous") and len(lines)>5 and not q.compare else 1,"")
    text="\n".join(lines+["",period+" · "+lead])
    return text.replace("元","港元") if q.scope=="south" else text


def evidence(store,q,*,values=None):
    if values is None:
        values=_read(store,q)
    message=_format(q,values)
    facts={"fund_flow":message,"scope":SOURCE_NAMES[q.scope],
           "basis":"累计净额，流入减流出。主力为超大单与大单之和，不能再次相加。分档不代表实际投资者身份。"
                   if q.scope in ("east","book") else "港股通，单位为港元。" if q.scope=="south" else "仅限北向。"}
    if q.span>1 and values.get("statistics"):
        facts.update(window=[values["start"],values["day"]],expected=len(values["expected"]),
                     observed=values["sessions"],missing=values["missing"][:10])
    return Evidence(SOURCE_NAMES[q.scope],"/#overview",values.get("last",""),
                    values["sessions"] if q.span>1 and values.get("sessions") else len(values.get("amounts",{})),facts)


def skill(store,terms,day):
    q=normalized("".join(terms))
    if parsed:=parse(q,{},store.now):
        return evidence(store,replace(parsed,day=day or parsed.day,gross=True))
    if q and q not in ("东财","东方财富","盘后统计","个股汇总","个股分档","盘后汇总","大盘","两市","沪深","全市场","a股","大a","沪深两市","资金","分档"):
        return Evidence("沪深资金流向","/#overview","",0,{"fund_flow":"该工具只覆盖两市合计及南向资金，未查到该标的资金。"})
    scope=_scope(q)
    return evidence(store,Request(day or _day("",shanghai_now(store.now)),scope,_keys(q,scope),gross=True))


def reply(result,ref=1):
    if not result.count:
        return result.facts["fund_flow"],[]
    first,_,body=result.facts["fund_flow"].partition("\n")
    return f"**{first}**\n{body} [{ref}]",[{"ref":ref,**result.source()}]
