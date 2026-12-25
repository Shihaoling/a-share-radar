"""Read one or two A-share market observations from the published history only.

The browser supplies controls, never trusted values, units, arithmetic or method text.
"""
from datetime import date
from decimal import Decimal
import re

from research_assistant_skills import normalized, number
from research_local_answers import MARKET_FIELDS
from market_pulse import daily_value, financing_parts, observed_history
import research_panel_reading as panel

# The public chart titles are part of its shareable question format.
FIELDS = {
    "financing_balance": ("融资余额", "元"), "financing_pct": ("融资余额占总市值", "%"),
    "financing_float_pct": ("融资余额占流通市值", "%"), "market_cap": ("A 股总市值", "元"),
    "trading_volume": ("沪深两市成交量", "股"), "trading_amount": ("沪深两市成交额", "元"),
    "advancing_pct": ("沪深上涨家数占比", "%"), "float_market_cap": ("A 股样本流通市值", "元"),
    "pe_ttm": ("全 A 市盈率（TTM）", "倍"), "pb": ("全 A 市净率", "倍"),
    "below_book_pct": ("破净股占比", "%"), "dividend_yield": ("全 A 股息率（TTM）", "%"),
}
NAMES = {normalized(t):key for key,(title,_) in FIELDS.items() for t in (title,*MARKET_FIELDS[key])}
for key,aliases in MARKET_FIELDS.items():
    for name in aliases:
        for scope in ("全a股","全a","a股"):
            NAMES[scope+normalized(name)] = key
NAMES.update({"沪深两市上涨家数占比":"advancing_pct", "a股市场广度":"advancing_pct"})
DAY = r"(?:20\d\d[-./年])?\d{1,2}[-./月]\d{1,2}(?:日|号)?"
EXCHANGES = {"SSE":"上交所", "SZSE":"深交所", "BSE":"北交所"}
VENUES = {"上交所":"SSE","上证所":"SSE","沪市":"SSE","深交所":"SZSE","深市":"SZSE","北交所":"BSE","京市":"BSE"}
VENUE_QUERY = re.compile(r"(?:(?P<date>"+DAY+r"|最新|今日|今天)的?)?(?P<venue>"+"|".join(VENUES)+
                         r")的?(?:(?P<after>"+DAY+r"|最新|今日|今天)的?)?融资余额(?:为?多少|是多少|是什么|呢)?")
PAIR = re.compile(r"(?P<left>[^0-9,]{0,24}?)(?P<a>"+DAY+r")(?P<op>较|比|相比于|和|与|、)(?P<b>"+DAY+
                  r")(?:的)?(?P<right>[^0-9,]{0,24}?)(?:分别是?多少|分别为多少|变化了?多少|相?差多少|差额是多少|增加了?多少|减少了?多少|多了?多少|少了?多少|对比)")
SINGLE = re.compile(r"(?P<left>[^0-9,]{0,24}?)(?P<a>"+DAY+r")(?:的)?(?P<right>[^0-9,]{0,24}?)(?:是?多少|为多少|缺报原因|为什么没有数据|为什么没有|为何缺失|缺哪些数据)")
UI = re.compile(r"核对图中(.{2,28}?)在(\d{4}-\d\d-\d\d)(?:较(\d{4}-\d\d-\d\d))?的读数(?:和差额)?,说明统计口径")
POINTER = re.compile(r"(?:图中|图上|当前|所选|选中的|这张图中|这张图的)?(?:的)?(?:这两天|这两日|这两个日期|两个日期|两日|两天|两个交易日|这两个交易日)(?:的)?(?:数值|数据|读数|指标|变化|差额|差值)?(?:分别是?多少|分别为多少|是?多少|相?差(?:了)?多少|变化了?多少|有什么变化|相差几个百分点|差多少个百分点|对比)")
CURSOR = re.compile(r"(?:图中|图上|当前|所选|选中的|这张图的|这天|当天|这一天|这项|这个)(?:所选)?(?:的)?(?:指标|日期|交易日)?(?:的)?(?:数值|数据|读数|统计口径|口径|指标值)(?:是?多少|是什么|怎么算的?|为什么没有|为何缺报|为什么缺失)?")
GAP = re.compile(r"(?:为什么|为何)?(?:这一天|这天|这个日期|选中的日期|当天|这里|这项指标)(?:的)?(?:数据|读数)?(?:为什么|为何)?(?:缺报|没有数据|不完整|缺失|没数据|没有显示|是空的|没更新)")


REFERENCE = re.compile(
    r"(?:图中|当前|这里|这张图|所选日期|该日|当天|这天)(?:的)?"
    r"(?:(?:区间|历史)?分位(?:数)?|(?P<n>5|20)?(?:个交易)?日?(?:移动)?均(?:线|值)|平均值|均线和分位)"
    r"(?:是?多少|是?什么(?:意思)?|怎么(?:计算|算)的?|如何计算)?(?:[,?。]?和?(?:怎么(?:计算|算)的?|如何计算|什么含义))?")


def civil(value, year):
    if not isinstance(value,str):
        return ""
    values=re.findall(r"\d+",value)
    if len(values)==2:
        values.insert(0,year)
    try:
        return date(*map(int,values)).isoformat()
    except (ValueError,TypeError,OverflowError):
        return ""


def request(question,context,now):
    if len(question)>135:
        return None
    q=re.sub(r"^(?:请问|请你|请|帮我|查一下|查下|算一下|比较一下|对比一下|告诉我)+","",normalized(question).strip("?,。!"))
    if (hit:=VENUE_QUERY.fullmatch(q)) and not (hit["date"] and hit["after"]):
        stamp=hit["date"] or hit["after"]
        day=(None if not stamp or stamp=="最新" else now.date().isoformat() if stamp in ("今天","今日")
             else civil(stamp,now.year))
        return {"view":"financing_exchange","code":VENUES[hit["venue"]],"day":day}
    if hit:=UI.fullmatch(q):
        key=NAMES.get(hit[1])
        return (key,hit[2],hit[3],True) if key and normalized(FIELDS[key][0])==hit[1] else None
    if hit:=PAIR.fullmatch(q) or SINGLE.fullmatch(q):
        left,right=hit["left"].rstrip("在的"),hit["right"].lstrip("的")
        if bool(left)==bool(right):
            return None
        name=left or right
        key=NAMES.get(name)
        if not key or (key in ("pb","pe_ttm","dividend_yield","market_cap","float_market_cap") and "a" not in name):
            return None
        a=civil(hit["a"],now.year)
        b=civil(hit["b"],now.year) if hit.re==PAIR else None
        if b and a and hit["op"] in ("和","与","、"):
            a,b=max(a,b),min(a,b)
        return key,a,b,False
    if choice:=panel.request(q,context):
        return choice
    key=context.get("market_metric")
    if context.get("page")!="overview" or key not in FIELDS or not context.get("market_day"):
        return None
    if not context.get("comparison") and context.get("market_from") and (ref:=REFERENCE.fullmatch(q)):
        mode="rank" if "分位" in q and "均" not in q else "both" if "分位" in q else "mean"
        window=int(ref["n"]) if ref["n"] else context.get("market_average",0)
        return key,context["market_day"],None,(context["market_from"],window,mode)
    if POINTER.fullmatch(q):
        if not context.get("market_base_day") or context.get("comparison"):
            return None
        return key,context["market_day"],context["market_base_day"],False
    if (CURSOR.fullmatch(q) or GAP.fullmatch(q) or re.fullmatch(r"(?:图中|这里的?)?这个指标(?:怎么(?:算|计算)的?|的?数值和口径是什么)",q)) and not context.get("comparison"):
        return key,context["market_day"],None,"口径" in q or "怎么算" in q
    return None


def verified(row,key):
    value=daily_value(row,key)
    return Decimal(str(value)) if value is not None else None


def quantity(n,unit,*,difference=False):
    if unit in ("元","股"):
        if not difference and unit=="元" and abs(n)>=10**12:
            return f"{n/10**12:,.4f} 万亿元"
        if abs(n)>=10**8:
            return f"{n/10**8:,.2f} 亿{unit}"
        return f"{n:,} {unit}"
    places=8 if 0<abs(n)<Decimal("0.01") else 6 if difference and unit=="倍" else 2
    text=f"{n:,.{places}f}"
    if places>2:
        text=text.rstrip("0").rstrip(".")
    return text+(" 个百分点" if difference and unit=="%" else unit)


def unavailable(row,key,day,today):
    if day>today:
        return "尚未到该日期"
    if not row:
        return "所选日期无已发布记录"
    if key.startswith("financing_"):
        markets=row.get("exchanges")
        if isinstance(markets,list) and markets:
            missing=[name for code,name in EXCHANGES.items() if code not in markets]
            if missing:
                seen="、".join(f"{EXCHANGES[k]} {v/1e8:,.2f} 亿元" for k,v in financing_parts(row).items())
                return ("已披露"+seen+"，" if seen and key=="financing_balance" else "")+"尚缺"+"、".join(missing)+"融资余额"
        if number(row.get("financing_balance")) and key!="financing_balance":
            return "尚缺同日完整的市值或占比数据"
    if key in ("trading_volume","trading_amount"):
        kind=key.split("_")[1]
        info=row.get("incomplete_"+kind)
        if isinstance(info,dict) and number(info.get("regular")) and info["regular"]>=0:
            counts,short=info.get("counts"),info.get("missing")
            if isinstance(counts,dict) and isinstance(short,dict) and all(type(short.get(k)) is int and
                    type(counts.get(k)) is int and 0<=short[k]<=counts[k] for k in ("SH","SZ")):
                parts=[f"{name} {short[k]} 只" for k,name in (("SH","沪市"),("SZ","深市")) if short[k]]
                if parts:
                    partial=quantity(Decimal(str(info["regular"])),FIELDS[key][1],difference=True)
                    note="、".join(parts)+"缺盘后数据，仅普通成交 "+partial
                    after=info.get("reported_after")
                    if (number(after) and after>=0
                            and sum(short[k] for k in ("SH","SZ"))<sum(counts[k] for k in ("SH","SZ"))):
                        unit=FIELDS[key][1]
                        amount=Decimal(str(after))
                        shown=f"{amount/10**8:,.2f} 亿{unit}" if after>=10**6 else f"{amount:,} {unit}"
                        note+="，已披露盘后成交 "+shown
                    amounts=row.get("board_amounts")
                    if key=="trading_amount" and isinstance(amounts,dict):
                        items=[amounts.get(k) for k in ("SH_A","SH_STAR","主板A股","创业板A股")]
                        if all(number(v) and v>0 for v in items):
                            value=quantity(sum(Decimal(str(v)) for v in items),FIELDS[key][1],difference=True)
                            note+="。另据交易所分板块汇总约 "+value+"，口径不同，不纳入曲线和差额"
                    return note
        if number(row.get(key)):
            return "沪深分项与合计未能核对"
    return "该项数据暂不可用"


def reading_reference(history,day,key,options):
    start,n,mode=options
    relevant=[r for r in history if isinstance(r,dict) and isinstance(r.get("date"),str)
              and start<=r["date"]<=day]
    if (not relevant or relevant[0]["date"]!=start or relevant[-1]["date"]!=day or
            any(b["date"]<=a["date"] for a,b in zip(relevant,relevant[1:]))):
        return ["当前图表的日期与最新发布记录未能对齐。"]
    basis={"trading_volume":"volume_basis","trading_amount":"amount_basis"}.get(key)
    value=verified(relevant[-1],key)
    if value is None:
        return []
    # The curve can end in a close or estimate while its reference lines stop
    # at the last official reading. Match the chart for this metric only.
    if panel.provisional(relevant[-1],key):
        return ["该日读数为快照或估算，暂不计入均线和区间分位，待正式日线发布后再计算。"]
    values=[verified(r,key) if not panel.provisional(r,key) and
            (not basis or (r.get(basis) and r[basis]==relevant[-1].get(basis))) else None
            for r in relevant]
    lines=[]
    if mode in ("mean","both"):
        if n not in (5,20):
            lines.append("图中仅显示日值，可选择 5 日或 20 日均线。")
        elif len(values)<n or None in values[-n:]:
            lines.append(f"图中未凑齐连续 {n} 个同口径交易日，均线在该日留空。")
        else:
            mean=sum(values[-n:])/n
            lines.append(f"{n} 日均值为 {quantity(mean,FIELDS[key][1])}，取 {relevant[-n]['date']} 至所选日的 {n} 个交易日读数相加后除以 {n}。")
    if mode in ("rank","both"):
        valid=[v for v in values if v is not None]
        if len(valid)<5:
            lines.append("区间内同口径读数不足 5 个，暂不计算分位。")
        else:
            count=sum(v<=value for v in valid)
            lines.append(f"自 {start} 到所选日，{len(valid)} 个可比交易日中有 {count} 个读数不高于当日，区间分位为 {count/len(valid)*100:.1f}%。")
    return lines


def exchange_answer(store, choice):
    code, requested = choice["code"], choice["day"]
    title=EXCHANGES[code]+"融资余额"
    today=store.now.date().isoformat()
    if requested=="" or requested and requested>today:
        return title+" · 未能核实日期或尚未到该日期。",[]
    packet=store.load(store.out,"market-fundamentals.json")
    dates={}
    for row in packet.get("history") or ():
        d=row.get("date") if isinstance(row,dict) else None
        if isinstance(d,str) and d<=today and civil(d,store.now.year)==d:
            dates[d]=financing_parts(row) if d not in dates else {}
    day=requested or max((d for d,parts in dates.items() if code in parts),default=None)
    if code not in dates.get(day,{}):
        return title+" · "+((day+" ") if day else "")+"暂无可核实的单所数据。",[]
    value=dates[day][code]
    text=f"{day} · {title} {value/1e8:,.2f} 亿元 [1]"
    if not requested and (last:=max((d for d in dates if dates[d]),default=day))>day:
        text+=f"。{last} 的单所数值尚未齐备。"
    return text,[{"ref":1,"label":"A 股成交、融资与估值","href":"/#overview","date":day,"count":1}]


def answer(store,choice):
    if isinstance(choice,dict) and choice.get("view")=="financing_exchange":
        return exchange_answer(store,choice)
    if isinstance(choice,dict):
        return panel.answer(store,choice)
    key,day,base,method=choice
    today=store.now.date().isoformat()
    dates=list(dict.fromkeys([day]+([base] if base is not None else [])))
    if any(not d or civil(d,store.now.year)!=d for d in dates):
        return "未能核实日期，请使用有效的年、月、日。",[]
    packet=store.load(store.out,"market-fundamentals.json")
    history=observed_history(packet,store.load(store.out,"stock-quotes.json"),store.now)
    rows={}
    for row in history if isinstance(history,list) else ():
        if isinstance(row,dict) and (stamp:=row.get("date")) in dates and stamp<=today:
            # A duplicate date is ambiguous. Do not pick the first or last value.
            rows[stamp]=row if stamp not in rows else {}
    label,unit=FIELDS[key]
    values={d:verified(rows.get(d,{}),key) for d in dates}
    lines=[label]
    if base is not None:
        if None in values.values():
            lines[0]+=" · 数据未齐，暂不计算差额"
        elif key in ("trading_volume","trading_amount") and (
            not (basis:=rows[day].get(key.split("_")[1]+"_basis")) or
            basis!=rows[base].get(key.split("_")[1]+"_basis")):
            lines[0]+=" · 成交口径不同或未注明，无法直接比较"
        else:
            change=values[day]-values[base]
            lines[0]+=f" · {day} 较 {base} "+(("增加 " if change>0 else "减少 ")+
                      quantity(abs(change),unit,difference=True) if change else "持平")
    for d in dates:
        row=rows.get(d,{})
        if values[d] is None:
            lines.append(d+" · "+unavailable(row,key,d,today))
            continue
        detail=quantity(values[d],unit)
        if key in ("trading_volume","trading_amount"):
            field=key.split("_")[1]
            if basis:=row.get(field+"_basis"):
                detail+="（"+str(basis)[:60]+"）"
        if key=="advancing_pct" and all(type(row.get(k)) is int for k in ("up_count","down_count","flat_count")):
            detail+=f"（{row['up_count']:,} 涨、{row['down_count']:,} 跌、{row['flat_count']:,} 平）"
        if source:=row.get("_snapshots",{}).get(key):
            detail+=" · "+source
        lines.append(d+" · "+detail)
    if isinstance(method,tuple) and values[day] is not None:
        lines.extend(reading_reference(history,day,key,method))
    if method is True and isinstance(packet.get("methodology"),dict) and isinstance(rule:=packet["methodology"].get(key),str):
        lines.append(rule[:240])
    confirmed=[d for d in dates if rows.get(d)]
    if not confirmed:
        return "\n".join(lines),[]
    return "\n".join(lines)+" [1]",[{"ref":1,"label":"A 股成交、融资与估值","href":"/#overview",
                                    "count":len(confirmed),"date":max(confirmed)}]
