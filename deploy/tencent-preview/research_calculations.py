"""Finite calculations on verified, dated observations. No expressions or I/O."""
from math import fsum, isfinite, sqrt
from statistics import median, pstdev


def finite(v):
    return type(v) in (int,float) and abs(v)<=1e25 and isfinite(v)


def total(values):
    data=list(values)
    return sum(data) if all(type(v) is int for v in data) else fsum(data)


def bounds(pairs):
    highest=max(pairs,key=lambda p:p[1])
    lowest=min(pairs,key=lambda p:p[1])
    return dict(first=pairs[0],last=pairs[-1],min=lowest,max=highest)


def distribution(pairs):
    values=[v for d,v in pairs]
    n=len(values)
    s=total(values)
    return dict(**bounds(pairs),n=n,mean=s/n,median=median(values),
                pop_std=pstdev(values),percentile_le=100*sum(v<=values[-1] for v in values)/n)


def sign_streaks(pairs,expected):
    """A missing session breaks a run. Do not bridge dates with no observations."""
    data=dict(pairs)
    best={1:(),-1:()}
    streak=0
    days=[]
    for day in expected:
        v=data.get(day,0)
        current=1 if v>0 else -1 if v<0 else 0
        if current!=streak:
            days=[]
        streak=current
        if current:
            days.append(day)
            if len(days)>(best[current][0] if best[current] else 0):
                best[current]=(len(days),days[0],day)
    return dict(up=best[1],down=best[-1],trailing=streak*len(days))


def flows(pairs,expected):
    """One signed net per session. Keep integer yuan until display."""
    values=[v for d,v in pairs]
    pos=[v for v in values if v>0]
    neg=[v for v in values if v<0]
    net=total(values)
    stats=dict(**bounds(pairs),n=len(values),net=net,mean=net/len(values),median=median(values),
               positive=len(pos),negative=len(neg),flat=len(values)-len(pos)-len(neg),
               positive_net=total(pos),negative_net=total(neg),streak=sign_streaks(pairs,expected))
    data=dict(pairs)
    if len(expected)>5 and all(d in data for d in expected[-5:]):
        stats["last5"]=total(data[d] for d in expected[-5:])
    if len(values)>2:
        peak=max(pairs,key=lambda p:abs(p[1]))
        stats.update(largest_abs=peak,excluding_peak=net-peak[1])
    return stats


def drawdown(pairs):
    """Largest observed fall from a previous positive peak, in percent."""
    if len(pairs)<2 or any(v<=0 for d,v in pairs):
        raise ValueError("回撤需至少两个正的价格或净值")
    peak=pairs[0]
    worst=(0.0,peak[0],peak[0])
    for day,value in pairs[1:]:
        if value>peak[1]:
            peak=day,value
        dd=100*(value/peak[1]-1)
        if dd<worst[0]:
            worst=dd,peak[0],day
    return dict(max_drawdown_pct=worst[0],peak_day=worst[1],trough_day=worst[2])


def correlation(pairs):
    if len(pairs)<3:
        raise ValueError("没有足够的同日样本，相关性至少需要 3 组")
    ax=fsum(x for x,y in pairs)/len(pairs)
    ay=fsum(y for x,y in pairs)/len(pairs)
    dx=fsum((x-ax)**2 for x,y in pairs)
    dy=fsum((y-ay)**2 for x,y in pairs)
    if dx<=0 or dy<=0:
        raise ValueError("常数序列无法计算相关性")
    return min(1,max(-1,fsum((x-ax)*(y-ay) for x,y in pairs)/sqrt(dx*dy)))


# All operations take series handles for this turn. A model cannot submit its
# own observations, expression string, program or database statement.
ADDITIVE={"stock_large_net","stock_active_net","stock_large_buy","stock_large_sell","amount","volume","trading_amount","trading_volume","individual_volume","individual_amount"}
PRICES={"close","unit_nav","accum_nav"}
QUANTITIES=("describe","sum","mean","median","percentile","min","max","range","change","return",
            "streak","drawdown","top","bottom","exclude","group","rolling","list","count","std",
            "correlation","by_sign","ratio","difference","compare","add","filtered")


def _item(x):
    if isinstance(x,float):
        return round(x,6)
    if isinstance(x,dict):
        return {k:_item(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)):
        return [_item(v) for v in x]
    return x


def additive(series):
    return series.target.kind=="flow" or series.metric in ADDITIVE


def _movement(pairs,unit):
    first=pairs[0][1]
    last=pairs[-1][1]
    out={"change_pp" if unit=="%" else "change":last-first}
    if first>0 and unit!="%":
        out["change_vs_first_pct"]=(last/first-1)*100
    return out


def summary(series,pairs=None):
    all_samples=pairs is None
    pairs=series.pairs if all_samples else pairs
    if not pairs:
        raise ValueError("条件内没有观测值")
    if series.target.kind=="flow" or series.metric in ("stock_large_net","stock_active_net"):
        expected=series.interval.dates if all_samples else [d for d in series.interval.dates if pairs[0][0]<=d<=pairs[-1][0]]
        stats=flows(pairs,expected)
        values=[v for d,v in pairs]
        stats.update(pop_std=pstdev(values),percentile_le=100*sum(v<=values[-1] for v in values)/len(values))
        return _item(stats)
    stats=distribution(pairs)
    values=[v for _,v in pairs]
    if additive(series):
        stats["sum"]=total(values)
    if series.metric=="change_pct":
        stats.update(up_days=sum(v>0 for v in values),down_days=sum(v<0 for v in values),flat_days=values.count(0),
                     up_pct=100*sum(v>0 for v in values)/len(values))
        if len(values)>1:
            from statistics import stdev
            stats["annualized_volatility_pct_252"]=stdev(values)*sqrt(252)
        if all_samples and not series.missing() and min(values)>-100:
            from math import prod
            gain=100*(prod(1+v/100 for v in values)-1)
            if finite(gain):
                stats["compounded_pct"]=gain
    elif len(pairs)>1:
        stats.update(_movement(pairs,series.unit))
        if all_samples and series.daily:
            changes=[(d,series.data[d]-series.data[p]) for p,d in zip(series.interval.dates,series.interval.dates[1:])
                     if p in series.data and d in series.data]
            if changes:
                stats["one_session_diff"]={**bounds(changes),"unit":"百分点" if series.unit=="%" else series.unit}
    if series.metric in PRICES:
        if len(pairs)>1 and min(values)>0:
            stats.update(drawdown(pairs))
        if (all_samples and series.prior and series.prior[1]>0 and series.interval.dates and
                pairs[0][0]==series.interval.dates[0] and pairs[-1][0]==series.interval.dates[-1]):
            stats["prior"]=series.prior
            stats["period_return_pct"]=(values[-1]/series.prior[1]-1)*100
    return _item(stats)


def _brief(series,pairs):
    data=[v for _,v in pairs]
    if not data:
        return {"count":0}
    out={"count":len(data),"mean":total(data)/len(data),"median":median(data),
         "up_count":sum(v>0 for v in data),"negative_count":sum(v<0 for v in data)}
    if additive(series):
        out["sum"]=total(data)
    if series.metric=="change_pct":
        out["up_pct"]=100*out["up_count"]/len(data)
    return out



def nested_periods(series,question,now):
    """Summarize a shorter trailing interval and the disjoint first part in one pass."""
    import research_windows as windows
    if series.target.kind!="flow" or series.metric=="south":
        return
    text="".join(question.split())
    matches=list(windows.DURATION.finditer(text))
    if len(matches)!=2 or windows.DATED.search(text):
        return
    try:
        ranges=[windows.window(m[0],now,live=True) for m in matches]
    except (ValueError,OverflowError):
        return
    whole,tail=sorted(ranges,key=lambda r:len(r.dates),reverse=True)
    n=len(tail.dates)
    if not (0<n<len(whole.dates) and series.interval.dates==whole.dates and whole.dates[-n:]==tail.dates):
        return
    result={}
    for label,days in (("earlier",whole.dates[:-n]),("recent",tail.dates)):
        pairs=[(d,series.data[d]) for d in days if d in series.data]
        if not pairs:
            return
        brief=_brief(series,pairs)
        pos,neg=brief["up_count"],brief["negative_count"]
        result[label]=dict(dates=[days[0],days[-1]],observed=brief["count"],expected=len(days),net=brief["sum"],
                           mean=brief["mean"],positive=pos,negative=neg,flat=len(pairs)-pos-neg,**bounds(pairs))
    result["mean_change"]=result["recent"]["mean"]-result["earlier"]["mean"]
    return _item(result)


def _allowed(v,relation,target):
    return {"gt":v>target,"lt":v<target,"ge":v>=target,"le":v<=target,"eq":v==target,"ne":v!=target,
            "positive":v>0,"negative":v<0,"all":True}[relation]


def _ranked(pairs,n,order):
    if order=="absolute":
        return sorted(pairs,key=lambda p:-abs(p[1]))[:n]
    if order=="earliest":
        return pairs[:n]
    if order=="latest":
        return pairs[-n:]
    return sorted(pairs,key=lambda p:p[1],reverse=order!="bottom")[:n]


def _group(series,pairs,by):
    from datetime import date
    bins={}
    for d,v in pairs:
        key=d[:7] if by=="month" else d[:4] if by=="year" else "%04d-W%02d"%date.fromisoformat(d).isocalendar()[:2]
        bins.setdefault(key,[]).append((d,v))
    if len(bins)>50:
        raise ValueError("分组超过50，请缩短区间或改用月、年")
    result=[]
    for key,rows in bins.items():
        b=_brief(series,rows)
        part=dict(group=key,n=len(rows),mean=b["mean"])
        if "sum" in b:
            part["sum"]=b["sum"]
        if series.metric=="change_pct":
            part["up_pct"]=b["up_pct"]
        if series.metric in PRICES:
            part["first"]=rows[0]
            part["last"]=rows[-1]
        result.append(part)
    return result


def _rolling(series,pairs,n):
    # A moving statistic may not reach past an absent observation.
    intervals=series.interval.dates if series.daily else [d for d,_ in pairs]
    observed=dict(pairs)
    result=[]
    window=[]
    for d in intervals:
        if d not in observed:
            window.clear()
            continue
        window.append(observed[d])
        if len(window)>n:
            window.pop(0)
        if len(window)==n:
            result.append((d,total(window) if additive(series) else total(window)/n))
    if not result:
        raise ValueError("没有完整的连续窗口")
    return {"periods":n,"basis":"sum" if additive(series) else "mean",**bounds(result)}


def calculate(a,op,b=None,*,n=5,order="top",relation="all",threshold=0,by="month",lag=0,
              start=None,end=None,exclude_date=None):
    """Merge by trading date, not row number. lag=1 tests B on the next session."""
    if not isinstance(op,str) or op not in QUANTITIES:
        raise ValueError("未知计算方式")
    if type(n) is not int or not 1<=n<=120 or type(lag) is not int or not 0<=lag<=20:
        raise ValueError("窗口或滞后天数无效")
    if (order not in ("top","bottom","absolute","latest","earliest") or by not in ("week","month","year")
            or relation not in ("gt","lt","ge","le","eq","ne","positive","negative","all")
            or not finite(threshold)):
        raise ValueError("请核对条件和单位")
    from research_series import checked_day
    if any(d is not None and not checked_day(d) for d in (start,end,exclude_date)):
        raise ValueError("请使用标准日期")
    pairs=[(d,v) for d,v in a.pairs if (not start or start<=d) and (not end or d<=end)]
    if not pairs:
        raise ValueError("时间范围内没有观测值")
    # Restrict ambiguous requests. In particular, do not add the market's
    # 'main' group to one of its components, or add HKD and CNY amounts.
    if op=="sum" and not additive(a):
        raise ValueError("该指标是水平或比例，不可逐日相加。可用 change、return、mean 或 percentile")
    if op in ("correlation","by_sign","difference","ratio","compare","add","filtered") or lag:
        if b is None:
            raise ValueError("请提供另一个已读取的序列")
        axis=b.interval.dates
        at={d:i for i,d in enumerate(axis)}
        def when(d):
            if not lag:
                return d
            i=at.get(d)
            return axis[i+lag] if i is not None and i+lag<len(axis) else ""
        both=[(d,v,b.data[when(d)]) for d,v in pairs if when(d) in b.data]
        if not both:
            raise ValueError("没有共同观测日期")
        if len(both)<2 and op in ("correlation","by_sign"):
            raise ValueError("共同日期不足")
        if op in ("difference","ratio","add") and a.unit!=b.unit:
            raise ValueError("单位或币种不同，不可直接相除或加减")
        shared={"matched":len(both),"first_date":both[0][0],"last_date":both[-1][0],"lag":lag,
                "left_unit":a.unit,"right_unit":b.unit,"left_unmatched":len(pairs)-len(both)}
        if lag:
            shared.update(right_first=when(both[0][0]),right_last=when(both[-1][0]))
            if op in ("by_sign","correlation"):
                same=[(x,b.data[d]) for d,x in pairs if d in b.data]
                try:
                    shared["same_day_reference"]={"count":len(same),"pearson_r":correlation(same)}
                except ValueError:
                    pass
        if op=="correlation":
            shared["pearson_r"]=correlation([(x,y) for _,x,y in both])
            shared["same_sign_days"]=sum(x*y>0 for _,x,y in both)
            shared["opposite_sign_days"]=sum(x*y<0 for _,x,y in both)
        elif op=="by_sign":
            # Split B by the sign of A; split on net, never on abs(net).
            for sign,predicate in [("when_A_positive",lambda v:v>0),("when_A_negative",lambda v:v<0),
                                   ("when_A_zero",lambda v:v==0)]:
                shared[sign]=_brief(b,[(d,y) for d,x,y in both if predicate(x)])
            if len(both)>=3:
                try:
                    shared["pearson_r"]=correlation([(x,y) for _,x,y in both])
                except ValueError:
                    pass
        elif op=="filtered":
            keep=[(d,y) for d,x,y in both if _allowed(x,relation,threshold)]
            shared.update(right=_brief(b,keep),qualifying_dates=[when(d) for d,_ in keep[:18]])
            if keep:
                shared["right_extremes"]=bounds([(when(d),y) for d,y in keep])
        elif op=="compare":
            left=[(d,x) for d,x,y in both]
            right=[(when(d),y) for d,x,y in both]
            shared.update(left=summary(a,left),right=summary(b,right))
            if a.unit==b.unit:
                shared["A_greater_count"]=sum(x>y for _,x,y in both)
                shared["last_difference"]=both[-1][1]-both[-1][2]
        else:
            if op=="add":
                if a.target.kind!="flow" or b.target.kind!="flow":
                    raise ValueError("仅支持同币种、无重叠资金分档相加")
                groups={"main":{"extra","large"},"both":{"small","medium"}}
                if groups.get(a.metric,{a.metric}) & groups.get(b.metric,{b.metric}):
                    raise ValueError("分档有重叠，合计将重复计算")
            result=[(d,x/y if op=="ratio" else x-y if op=="difference" else x+y)
                    for d,x,y in both if op!="ratio" or y]
            if not result:
                raise ValueError("分母均为零")
            shared["value"]=distribution(result)
            if op!="ratio" and additive(a) and additive(b):
                shared["total"]=total(v for _,v in result)
            shared["unit"]="比值" if op=="ratio" else "百分点" if a.unit=="%" else a.unit
        return _item(shared)
    if b is not None:
        raise ValueError("该运算只支持一组序列")
    pairs=[(d,v) for d,v in pairs if _allowed(v,relation,threshold)]
    if not pairs:
        if op=="count":
            return {"count":0}
        raise ValueError("所选条件未命中任何交易日")
    if op in ("top","bottom","list"):
        if n>36:
            raise ValueError("每次最多列出36条，请分段查阅或分组统计")
        chosen=_ranked(pairs,n,order if op=="list" else op)
        return _item(dict(selected=chosen,**_brief(a,chosen),
                          total_period=total(v for _,v in pairs) if additive(a) else None))
    if op=="exclude":
        removed=([p for p in pairs if p[0]==exclude_date] if exclude_date else _ranked(pairs,n,order))
        omit={d for d,v in removed}
        kept=[(d,v) for d,v in pairs if d not in omit]
        if not omit or not kept:
            raise ValueError("剔除日期不在序列内，或剔除后没有数据")
        return _item(dict(removed=removed[:12],removed_stats=_brief(a,removed),
                          remaining=_brief(a,kept),before=_brief(a,pairs)))
    if op=="group":
        return _item({"groups":_group(a,pairs,by)})
    if op=="rolling":
        return _item(_rolling(a,pairs,n))
    if op=="count":
        return _item(dict(_brief(a,pairs),dates=[d for d,_ in pairs[:16]]))
    if op=="streak":
        return _item(sign_streaks(pairs,a.interval.dates))
    if op=="drawdown":
        if a.metric not in PRICES:
            raise ValueError("回撤需要收盘价或净值序列")
        return _item(drawdown(pairs))
    if op=="return" and a.metric not in PRICES|{"change_pct"}:
        raise ValueError("收益率需要价格、涨跌幅或净值序列")
    result=summary(a,None if len(pairs)==len(a.data) else pairs)
    if op=="change" and len(pairs)>1:
        result.update(_item(_movement(pairs,a.unit)))
    return result
