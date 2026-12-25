"""Read-only price-index comparisons using the same common endpoints as the browser."""
from calendar import monthrange
from datetime import date, timedelta
from math import isfinite
from pipeline.calendar import is_trading_day, previous_trading_day
import re

NAMES = {"000001.SH":"上证指数", "000300.SH":"沪深300", "000905.SH":"中证500",
         "399001.SZ":"深证成指", "399006.SZ":"创业板指", "000688.SH":"科创50"}
ALIASES = {**{v:k for k,v in NAMES.items()}, "上证综指":"000001.SH", "沪指":"000001.SH",
           "创业板指数":"399006.SZ","科创50指数":"000688.SH","深成指":"399001.SZ",
           **{word:"000688.SH" for word in ("科创板50","科创板50指数","上证科创板50","上证科创板50成份指数","上证科创板50成分指数")},
           "沪深300指数":"000300.SH","中证500指数":"000905.SH"}
NAME="(?:"+"|".join(sorted(ALIASES,key=len,reverse=True))+")"
DUR=r"(?:最近|过去|近)?(?:一|两|三|五|十|1|2|3|5|10)(?:个)?(?:月|年)"
QUERY=re.compile(
    r"(?:(?:比较|对比|对照|比较一下|对比一下|看看|分析一下|列一下)下?)?(?P<head>"+DUR+r")?(?:的)?"
    r"(?P<a>"+NAME+r")(?:和|与|跟|、|对比|vs|相比)(?P<b>"+NAME+r")(?:的)?"
    r"(?P<tail>"+DUR+r")?(?:的)?(?:区间|累计)?(?:涨幅|涨跌幅|涨跌|收益率|表现|走势|回报|对比|比较|差距|谁涨得多|哪个涨得多|相差多少)?"
    r"(?:分别)?(?:是多少|多少|怎么样|如何|对比|对照|差多少|差多少个百分点)?(?:呢|吗)?$")
SCREEN=re.compile(r"(?:比较|对比|概括|总结|说说|看下|读一下)?(?:当前|这个|这张|这里|所选|选中|图中)(?:页面|界面|图表|对比图|图|区间)?(?:上|中|里|的)*(?:所选|选中的|几个|两[个只]|这些)?(?:指数|指数对比|指数对比图)(?:的)?(?:区间|累计)?(?:对比|表现|差距|涨跌幅|涨跌|收益率|涨幅|谁涨得多)?(?:分别)?(?:是多少|多少|怎么样|如何|差多少|谁涨得多)?(?:呢|吗)?$")


TRADING = r"(?:近|最近|过去|最新)?(?:1|5|10|20|60|一|五|十|二十|六十)(?:个)?(?:交易日|日|天)"
LOOKBACK = r"(?:"+TRADING+"|"+DUR+r")"
OBJECTIVE = re.compile(
    r"(?:比较|对比|对照|统计|计算|比较一下|对比一下|算一下)?(?P<head>"+LOOKBACK+r")?的?"
    r"(?P<names>"+NAME+r"(?:(?:和|与|跟|、|,|对比|vs|相比)"+NAME+r"){0,5})的?"
    r"(?P<tail>"+LOOKBACK+r")?的?(?:区间|累计)?"
    r"(?P<measure>(?:涨跌幅|涨幅|收益率|表现|涨跌|回报|谁涨得多|谁表现最好|哪个涨得多)(?:(?:及|和|与|、)最大回撤)?|最大回撤)?"
    r"(?:分别|各自)?(?:是?多少|怎么样|如何|谁涨得多|相差多少|排名|差多少个百分点)?(?:呢|吗)?$")
DRAWDOWN_SCREEN = re.compile(r"(?:比较|计算|核对|看下|对比|查一下)?(?:当前|图中|所选|这里|这几[只个])(?:页面|图表|区间)?"
    r"(?:所选|这几[只个]|的|中|里|各个|各|两[只个])*(?:指数)?的?(?:区间)?(?:涨跌幅[和与及、])?最大回撤(?:分别)?(?:是?多少|如何)?")
DAYS={"一":1,"五":5,"十":10,"二十":20,"六十":60}


def controls(raw):
    if not isinstance(raw,dict):
        return None
    codes=raw.get("codes")
    if (not isinstance(codes,list) or not 1<=len(codes)<=len(NAMES)
            or not all(isinstance(k,str) and k in NAMES for k in codes) or len(codes)!=len(set(codes))):
        return None
    try:
        a,b=(date.fromisoformat(raw[k]) for k in ("from","to"))
    except (TypeError,KeyError,ValueError):
        return None
    if a>=b or any(raw[k]!=v.isoformat() for k,v in (("from",a),("to",b))):
        return None
    return {"codes":codes.copy(),"from":a.isoformat(),"to":b.isoformat()}


def months_ago(end,n):
    year,month=divmod(end.year*12+end.month-1-n,12)
    return date(year,month+1,min(end.day,monthrange(year,month+1)[1]))


def month_count(duration):
    value=re.search(r"([一两三五十]|\d+)",duration)[1]
    n=int(value) if value.isdigit() else {"一":1,"两":2,"三":3,"五":5,"十":10}[value]
    return n*(12 if duration[-1]=="年" else 1)


def request(q,context,summary):
    if context.get("page")=="overview" and (current:=controls(context.get("comparison"))):
        if summary or SCREEN.fullmatch(q) or q in ("这些指数表现如何","这几个指数谁涨得多","比较图中所选指数的区间涨跌幅"):
            return current
        if DRAWDOWN_SCREEN.fullmatch(q):
            return dict(current, drawdown=True, risk_only="涨跌幅" not in q)
    if matched:=OBJECTIVE.fullmatch(q):
        duration=matched["head"] or matched["tail"]
        what=matched["measure"] or ""
        if duration and not (matched["head"] and matched["tail"]) and (what or q.startswith(("对比","比较","对照"))):
            codes=[ALIASES[k] for k in re.findall(NAME,matched["names"])]
            if len(codes)!=len(set(codes)):
                return None
            choice={"codes":codes}
            if "回撤" in what:
                choice.update(drawdown=True, risk_only=what=="最大回撤")
            if duration.endswith(("天","日")):
                value=re.search(r"(二十|六十|一|五|十|\d+)",duration)[1]
                return dict(choice,sessions=int(value) if value.isdigit() else DAYS[value])
            return dict(choice,months=month_count(duration))
    if not (matched:=QUERY.fullmatch(q)) or bool(matched["head"])==bool(matched["tail"]):
        return None
    months=month_count(matched["head"] or matched["tail"])
    codes=[ALIASES[matched[k]] for k in ("a","b")]
    if codes[0]!=codes[1]:
        return {"codes":codes,"months":months}


def known_gaps(calendar):
    """Only add axis markers for known exchange sessions between real closes."""
    ordered=sorted(calendar)
    missing=[]
    for a,b in zip(ordered,ordered[1:]):
        older,newer=date.fromisoformat(a),date.fromisoformat(b)
        if (newer-older).days<=1:
            continue
        current=older+timedelta(days=1)
        while current<newer:
            if is_trading_day(current) is True:
                missing.append(current.isoformat())
            current+=timedelta(days=1)
    return missing


def verified_series(body,today,codes):
    """Validate all six columns once before computing any common endpoint."""
    if not isinstance(body,dict) or body.get("source")!="index_daily" or body.get("schema_version")!=1:
        return None
    series=body.get("series")
    if not isinstance(series,dict):
        return None
    cache={}
    calendar=set()
    for code in NAMES:
        rows=series.get(code)
        if not isinstance(rows,list) or not 2<=len(rows)<=8000:
            if code in codes:
                return None
            continue
        mapping={}
        last=""
        for row in rows:
            if not isinstance(row,list) or len(row)!=2:
                return None
            day,value=row
            if (not isinstance(day,str) or not "2000-01-01"<=day<=today or day<=last or type(value) not in (int,float)
                    or not isfinite(value) or value<=0):
                return None
            try:
                if date.fromisoformat(day).isoformat()!=day:
                    return None
            except ValueError:
                return None
            last=day
            mapping[day]=value
        cache[code]=mapping
        calendar.update(mapping)
    calendar.update(known_gaps(calendar))
    return cache,calendar


def peak_to_trough(values,axis):
    """Maximum loss from an earlier closing peak. A gap makes the path unknown."""
    if len(axis)<2 or not all(day in values for day in axis):
        return None
    peak=axis[0]
    result={"pct":0.0}
    for day in axis[1:]:
        if values[day]>=values[peak]:
            peak=day
        else:
            change=100*(values[day]/values[peak]-1)
            if change<result["pct"]:
                result={"pct":change,"peak":peak,"trough":day}
    return result


def compare(store,choice):
    codes=choice["codes"]
    checked=verified_series(store.load(store.out,"benchmark-history.json"),store.now.date().isoformat(),codes)
    if not checked:
        return None
    cache,calendar=checked
    if "sessions" in choice:
        n=choice["sessions"]
        if type(n) is not int or n not in (1,5,10,20,60) or len(calendar)<=n:
            return None
        axis=sorted(calendar)[-n-1:]
        # No silent shift to an older base date if an endpoint or the whole market is missing.
        for a,b in zip(axis,axis[1:]):
            prior=previous_trading_day(date.fromisoformat(b))
            if not prior or prior.isoformat()!=a:
                return None
        start,end=axis[0],axis[-1]
        if not all(start in cache[c] and end in cache[c] for c in codes):
            return None
    elif "months" in choice:
        end=max(calendar)
        start=months_ago(date.fromisoformat(end),choice["months"]).isoformat()
    else:
        start,end=choice["from"],choice["to"]
        if start<min(calendar) or end>max(calendar):
            return None
    common=sorted(d for d in calendar if start<=d<=end and all(d in cache[c] for c in codes))
    if len(common)<2:
        return None
    a,b=common[0],common[-1]
    axis=sorted(d for d in calendar if a<=d<=b)
    results=[]
    for code in codes:
        vals=cache[code]
        pct=(vals[b]/vals[a]-1)*100
        if not isfinite(pct):
            return None
        row={"code":code,"name":NAMES[code],"start_close":vals[a],"end_close":vals[b],"change_pct":pct}
        if choice.get("drawdown"):
            row["drawdown"]=peak_to_trough(vals,axis)
        results.append(row)
    if choice.get("risk_only"):
        results.sort(key=lambda r: -r["drawdown"]["pct"] if r["drawdown"] else float("inf"))
    else:
        results.sort(key=lambda r:-r["change_pct"])
    return {"from":a,"through":b,"indices":results,"common_closes":len(common),
            **({"sessions":choice["sessions"]} if "sessions" in choice else {}),
            **({"risk_only":True} if choice.get("risk_only") else {}),
            "basis":"价格指数，按共同区间首尾实际收盘点位计算，不含分红再投资"}


def answer(result):
    if not result:
        return "所选范围内缺少共同的起止收盘数据，暂时无法对比。",[]
    rows=result["indices"]
    period='近'+str(result["sessions"])+'个交易日，' if result.get("sessions") else ""
    risk=result.get("risk_only")
    verb="按共同收盘日比较价格指数" if len(rows)>1 else "按指数收盘点位计算"
    lines=[f'{period}{result["from"]} 至 {result["through"]}，{verb}。[1]']
    for r in rows:
        line=r["name"]
        if not risk:
            line+=f'　{r["change_pct"]:+.2f}%（{r["start_close"]:,.2f} → {r["end_close"]:,.2f} 点）'
        if "drawdown" in r:
            dd=r["drawdown"]
            line+=("　" if risk else "，")+"最大回撤 "
            if dd is None:
                line+="缺日线，无法核实"
            elif dd.get("peak"):
                line+=f'{dd["pct"]:.2f}%（{dd["peak"]} 至 {dd["trough"]}）'
            else:
                line+="0.00%"
        lines.append(line)
    if len(rows)>1 and not risk:
        gap=rows[0]["change_pct"]-rows[-1]["change_pct"]
        lines.append(f'区间涨跌幅相差 {gap:.2f} 个百分点。' if len(rows)==2 else
                     f'最高与最低涨跌幅相差 {gap:.2f} 个百分点。')
    return "\n".join(lines),[{"ref":1,"label":"A 股指数对比","href":"/#overview",
                            "date":result["through"],"count":len(rows)}]

def publication_windows(body,days,today):
    """Actual closes starting at the first session on/after publication.

    Agencies often provide a date only. The change on the publication day is
    excluded. An absent quote is neither a new session nor a zero return.
    """
    chosen=("000001.SH","000300.SH","000905.SH")
    checked=verified_series(body,today,chosen)
    if not checked:
        return {}
    cache,calendar=checked
    axis=sorted(calendar)
    result={}
    for day in sorted({d for d in days if isinstance(d,str)}):
        try:
            if date.fromisoformat(day).isoformat()!=day:
                continue
        except ValueError:
            continue
        if not axis[0]<=day<=today:
            continue
        start=next((i for i,d in enumerate(axis) if d>=day),None)
        record={"as_of":axis[-1],"base":axis[start] if start is not None else None,"windows":{}}
        if start is not None:
            for n in (1,5,20):
                if start+n>=len(axis):
                    break
                a,b=axis[start],axis[start+n]
                returns={code:round((cache[code][b]/cache[code][a]-1)*100,4) for code in chosen
                         if a in cache[code] and b in cache[code]
                         and isfinite((cache[code][b]/cache[code][a]-1)*100)}
                record["windows"][str(n)]={"through":b,"changes":returns}
        result[day]=record
    return result
