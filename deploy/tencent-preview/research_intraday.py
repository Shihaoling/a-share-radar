"""Bounded reads of published index samples, in the exchange's own time zone."""
from datetime import date, time
import re

from benchmark_comparison import ALIASES, NAMES
from global_indices import INDICES, SESSIONS, last_completed, session
from pipeline.calendar import SHANGHAI, is_trading_day, previous_trading_day
from research_assistant_skills import clock, normalized, number

ZONES={"CN":"北京时间","HK":"香港时间","US":"纽约时间"}
KNOWN={**{key:(name,"CN") for key,name in NAMES.items()},**INDICES}
TITLES={normalized(name):key for key,(name,_) in KNOWN.items()}
TITLES.update({k.casefold():k for k in KNOWN})
TITLES.update(ALIASES)
TITLES.update({"恒指":"HSI","恒生":"HSI","恒生科技":"HKTECH","恒科":"HKTECH","恒科指":"HKTECH",
               "道琼斯":"DJI","道指":"DJI","道琼斯指数":"DJI","标普500":"SPX","标普":"SPX",
               "纳指":"IXIC","纳斯达克":"IXIC","纳斯达克指数":"IXIC","纳斯达克综合":"IXIC"})
NAMES_PATTERN="|".join(map(re.escape,sorted(TITLES,key=len,reverse=True)))
DATE=r"(?:今日|今天|(?:最近|最新)(?:[一1]个)?交易日|20\d\d-\d\d-\d\d|(?:20\d\d年)?\d{1,2}月\d{1,2}日)"
MATCH=re.compile(r"(?:(?:读取|查看|列一下|统计|核对|总结|概括|简述|汇总)(?:一下)?)?(?P<head>"+DATE+r")?的?"
                 r"(?P<name>"+NAMES_PATTERN+r"|当前(?:选中的|所选)?指数|这个指数|该指数|这只指数|这张图|当前分时图|图中指数)"
                 r"的?(?P<tail>"+DATE+r")?的?[,、]?(?P<detail>.+)")
AT=re.compile(r"(?:(?:分时图|分时)(?:上|中|里)?的?)?在?(?P<part>上午|下午)?(?P<h>\d{1,2})(?:[:点时](?P<m>\d{1,2})分?|点整?)"
              r"(?:时|那一刻|这分钟|时的|的)?[,、]?(?:的)?(?:点位|多少点|指数|价格|行情|分时点位|涨跌幅|涨幅|跌幅|涨跌点数|数据|有没有数据|有数据|缺数据|采集到了|报|收在)?"
              r"(?:[、和与,]?(?:点位|涨跌幅|涨跌点数))?(?:分别)?(?:是?多少点?|如何|怎么样|吗|呢)?")
FIELDS={"振幅":"amplitude","波幅":"amplitude","前收":"prior","昨收":"prior","前收盘":"prior",
        "涨跌点数":"change","涨跌点":"change","涨跌幅":"change","变化点数":"change",
        "高点":"high","最高":"high","最高点":"high","最高价":"high","低点":"low","最低":"low","最低点":"low","最低价":"low",
        "有效采样":"count","采样数":"count","采样点":"count","采样次数":"count","采集了多少个点":"count",
        "数据点":"count","缺几个点":"count","缺了几个点":"count","缺失点":"count"}
OVERVIEW=("分时","分时图","分时走势","分时数据","分时概况","分时表现","分时波动","分时高低点和振幅","分时高低点与振幅")
SET=("change","prior","high","low","amplitude","count")


def parse(text,context):
    if (context.get("page")=="overview" and context.get("chart")=="指数分时" and
            (AT.fullmatch(text) or re.match("^(?:分时|当前分时图的?)(?:高点|低点|振幅|采样|涨跌点数)",text))):
        text="这个指数"+text
    if len(text)>100 or not (m:=MATCH.fullmatch(text)) or m["head"] and m["tail"]:
        return
    code=TITLES.get(m["name"])
    if not code:
        targets=[r.get("code") for r in context.get("subjects",[]) if r.get("type")=="index"]
        if context.get("comparison") or len(targets)!=1 or targets[0] not in KNOWN:
            return
        code=targets[0]
    day=m["head"] or m["tail"]
    q=m["detail"]
    if m["name"]=="当前分时图":
        q="分时"+q
    if hit:=AT.fullmatch(q):
        hour,minute=int(hit["h"]),int(hit["m"] or 0)
        if hit["part"]=="下午" and 1<=hour<=11:
            hour+=12
        if hour>23 or minute>59 or (hit["part"] and not 1<=int(hit["h"])<=12):
            return
        return code,day,hour*60+minute,()
    q=re.sub(r"(?:分别|各自|各)?(?:是?多少(?:点|次|个)?|在哪里|在几点|是什么时候|如何|怎么样|是什么|有多少个|有多少个点)?(?:呢|吗)?$","",q)
    if q in OVERVIEW:
        return code,day,None,SET
    if not re.search("分时|振幅|波幅|采样|高点|低点|最低|最高|缺[失了几]|涨跌点|前收|昨收|采集了多少个点",q):
        return
    parts=re.sub(r"(?:分时图|分时|盘中|图中)(?:的|上|中)?","",q)
    parts=parts.replace("高低点","高点、低点").replace("最高最低","最高、最低")
    values=[]
    for term in re.split(r"[,、]|以及|还有|和|与|及",parts):
        key=FIELDS.get(re.sub(r"(?:分别)?(?:是?多少(?:点|个)?|在几点|是什么时候)?$","",term))
        if not key:
            return
        if key not in values:
            values.append(key)
    if values:
        return code,day,None,tuple(values)


def windows(market,day):
    if market=="CN":
        return ((time(9,30),time(11,30)),(time(13),time(15))) if is_trading_day(day) is True else ()
    return session(market,day)


def requested_day(market,local,when):
    today=local.date()
    if when in ("今日","今天"):
        return today
    if when and when.endswith("日") and "月" in when:
        parts=[int(n) for n in re.findall(r"\d+",when)]
        try:
            return date(*(parts if len(parts)==3 else [today.year]+parts))
        except ValueError:
            return
    if when and re.fullmatch(r"20\d\d-\d\d-\d\d",when):
        try:
            return date.fromisoformat(when)
        except ValueError:
            return
    if local.time()>=time(9,30) and windows(market,today):
        return today
    if market=="CN":
        return previous_trading_day(today)
    return last_completed(market,local).date()


def price(x):
    return number(x) and 0<x<1_000_000_000


def data(store,code,market,day):
    daily=store.load(store.out,"daily-market.json")
    if market!="CN":
        feed=(daily.get("global_intraday") or {}).get(code) or {}
        if feed.get("date")==day:
            return [(feed.get("points"),"分时采样")],feed.get("previous_close")
        return [],None
    key=code[-2:].lower()+code[:6]
    live=store.load(store.out,"live-quotes.json")
    last=next((item for item in live.get("market",[]) if item.get("id")==key and item.get("quote_date")==day),{})
    previous=last.get("previous_close") or last.get("pre_close")
    if not price(previous):
        previous_day=previous_trading_day(day)
        bars=daily.get("bars",{}).get(key) or {}
        bar=bars.get(previous_day.isoformat()) if previous_day else None
        previous=bar["close"] if (bar and bar.get("complete") is True and bar.get("date")==previous_day.isoformat()
                                     and price(bar.get("close"))) else None
    small=store.load(store.out,"overview-index-intraday.json")
    recovery=store.load(store.out,"minute-recovery.json")
    archive=recovery.get("previous_session") or {}
    if archive.get("trade_date")==day:
        layers=[(archive,"recovered","分钟补采"),(archive,"series","分时采样")]
    else:
        layers=[(recovery,"series","分钟补采"),(small,"series","分时采样")]
    inputs=[((feed.get(field) or {}).get(key),origin) for feed,field,origin in layers if feed.get("trade_date")==day]
    if last.get("timestamp_quality")=="source_reported":
        inputs.append(([[last.get("quote_timestamp"),last.get("price")]],"分时采样"))
    return inputs,previous


def minute_of(t):
    return t.hour*60+t.minute


def snapshot(store,code,when=None,at=None):
    name,market=KNOWN[code]
    local=store.now.astimezone(SHANGHAI if market=="CN" else SESSIONS[market])
    target=requested_day(market,local,when)
    out={"name":name,"code":code,"zone":ZONES[market],"date":target.isoformat() if target else None}
    if not target or target>local.date():
        return dict(out,error="日期无效或尚未到达")
    periods=windows(market,target)
    if not periods:
        return dict(out,error="该日休市或暂无交易日历")
    valid={i for a,b in periods for i in range(minute_of(a),minute_of(b)+1)}
    if at is not None and at not in valid:
        return dict(out,error="该分钟不在交易时段")
    if target==local.date():
        valid={k for k in valid if k<=minute_of(local)}
        if not valid or (at is not None and at not in valid):
            return dict(out,error="尚未到达该交易时点")
    inputs,prev=data(store,code,market,out["date"])
    samples={}
    for rows,origin in inputs:
        if not isinstance(rows,list) or len(rows)>2500:
            continue
        for row in rows:
            if not isinstance(row,list) or len(row)!=2 or not price(row[1]):
                continue
            t=clock(row[0],local)
            if not t or t.date()!=target or t>local or (key:=minute_of(t)) not in valid:
                continue
            prior=samples.get(key)
            if not prior or (prior[2]=="分钟补采" and origin!="分钟补采") or t>=prior[0]:
                samples[key]=(t,row[1],origin)
    if not samples:
        return dict(out,error="所选交易日暂无分时数据")
    if at is not None and at not in samples:
        return dict(out,error="未采集到数据")
    stamp,value,origin=samples[at if at is not None else max(samples)]
    out.update(time=stamp.strftime("%H:%M:%S"),price=value,basis=origin)
    if price(prev):
        out.update(previous_close=prev,change_points=round(value-prev,6),change_pct=round(100*(value/prev-1),6))
    if at is None:
        out.update(count=len(samples),missing_minutes=len(valid)-len(samples))
        for field,op in (("high",max),("low",min)):
            t,v,_=op((samples[k] for k in sorted(samples)),key=lambda r:r[1])
            out[field]=v
            out[field+"_at"]=t.strftime("%H:%M:%S")
        if price(prev) and len(samples)>1:
            out["amplitude_pct"]=round(100*(out["high"]-out["low"])/prev,6)
    return out


def answer(store,choice):
    code,when,at,fields=choice
    r=snapshot(store,code,when,at)
    heading=f'{r["name"]} · {r["date"] or ""}（{r["zone"]}）'
    if "error" in r:
        detail="" if at is None else f"{at//60:02d}:{at%60:02d} "
        return heading+detail+r["error"]+"。",[]
    ident=code[-2:].lower()+code[:6] if code in NAMES else code
    source=[{"ref":1,"label":r["name"]+"分时","date":r["date"],"href":f"/?index={ident}#overview","count":r.get("count",1)}]
    lines=[]
    if "change" in fields or at is not None:
        text=f'{r["time"]} {r["basis"]} {r["price"]:,.2f} 点'
        if "change_pct" in r:
            text+=f'，较前收 {r["change_points"]:+,.2f} 点（{r["change_pct"]:+.2f}%）'
        else:
            text+="，前收缺失，无法核算涨跌"
        lines.append(text)
    if "prior" in fields and not ("change" in fields and "previous_close" not in r):
        lines.append(f'前收 {r["previous_close"]:,.2f} 点' if "previous_close" in r else "前收暂不可用")
    extremes=[]
    for key,label in [("high","分时高点"),("low","分时低点")]:
        if key in fields:
            extremes.append(f'{label} {r[key]:,.2f} 点（{r[key+"_at"]}）')
    if "amplitude" in fields:
        extremes.append(f'分时振幅 {r["amplitude_pct"]:.2f}%' if "amplitude_pct" in r else "前收或样本不足，无法计算振幅")
    if extremes:
        lines.append("，".join(extremes))
    if "count" in fields or (extremes and r["missing_minutes"]):
        extra=f'，{r["missing_minutes"]} 个交易分钟没有采样' if r["missing_minutes"] else ""
        lines.append(f'有效采样 {r["count"]} 个分钟点'+extra)
    return heading+" [1]\n"+"\n".join(lines),source
