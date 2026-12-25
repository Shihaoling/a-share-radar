"""A dated read of participation and activity, with descriptive historical neighbours.

No model calls. An observation's features are computed only from its date and
earlier sessions. Subsequent returns are joined after selecting the neighbours.
"""
from datetime import date
from math import isfinite, sqrt
from statistics import median
from pipeline.calendar import previous_trading_day, is_trading_day
from market_pulse import daily_value

# Units: percentage points, percentage points, percentage points, PE multiples.
# These fixed display scales are not estimated from subsequent returns.
SCALES={"change_5d":2,"breadth_5d":10,"amount_vs20":20,"pe":2}
HORIZONS=(1,5,20)


def finite(x):
    return type(x) in (int,float) and isfinite(x)


def percent(a,b):
    return round((a/b-1)*100,4)


def inputs(packet, benchmarks, through):
    days={}
    for row in packet.get("history",[]):
        if not isinstance(row,dict) or not isinstance(day:=row.get("date"),str) or day>through:
            continue
        try:
            if len(day)==10 and is_trading_day(day):
                days[day]=row if day not in days else {}
        except ValueError:
            continue
    prices={}
    for part in benchmarks.get("series",{}).get("000001.SH",[]) if benchmarks.get("source")=="index_daily" else ():
        if (isinstance(part,(list,tuple)) and len(part)==2 and isinstance(part[0],str)
                and part[0] in days and finite(part[1]) and part[1]>0):
            prices[part[0]]=part[1] if part[0] not in prices else None
    if not days or through not in days:
        return [],[],[]
    cursor=date.fromisoformat(through)
    earliest=min(days)
    series=[]
    while cursor and cursor.isoformat()>=earliest and len(series)<780:
        series.append(cursor.isoformat())
        cursor=previous_trading_day(cursor)
    series.reverse()
    return series,[days.get(k,{}) for k in series],[prices.get(k) for k in series]


def participation(row):
    counts=[row.get(k) for k in ("up_count","down_count","flat_count")]
    if not all(type(c) is int and c>=0 for c in counts) or not sum(counts):
        return None
    share=counts[0]*100/sum(counts)
    if not finite(row.get("advancing_pct")) or abs(row["advancing_pct"]-share)>.01:
        return None
    return share


def features(rows,closes,i):
    if i<20:
        return None
    recent=rows[i-20:i+1]
    current=recent[-1]
    pe=current.get("pe_ttm")
    if not finite(pe) or pe<=0 or not current.get("amount_basis"):
        return None
    basis=current["amount_basis"]
    if any(r.get("amount_basis")!=basis or daily_value(r,"trading_amount") is None
           or r["trading_amount"]<=0 for r in recent):
        return None
    breadth=[participation(r) for r in recent[-5:]]
    if None in breadth or not all(closes[i-5:i+1]):
        return None
    base=median(r["trading_amount"] for r in recent[:-1])
    return {"change_5d":percent(closes[i],closes[i-5]),"breadth_5d":round(sum(breadth)/5,3),
            "amount_vs20":percent(current["trading_amount"],base),"pe":round(pe,4)}


def neighbours(rows,prices,current):
    """Rank independently of outcomes, then enforce disjoint forward windows."""
    ranked=[]
    count=0
    latest=len(rows)-1
    for i in range(20,latest-25):
        sample=features(rows,prices,i)
        if not sample:
            continue
        count+=1
        deltas=[abs(sample[k]-current[k])/scale for k,scale in SCALES.items()]
        score=sqrt(sum(d*d for d in deltas)/len(deltas))
        if score<=1 and max(deltas)<=2:
            ranked.append((score,-i,sample))
    chosen=[]
    for _,negative,sample in sorted(ranked):
        i=-negative
        if all(abs(i-prior)>20 for prior,_ in chosen):
            chosen.append((i,sample))
        if len(chosen)==5:
            break
    return chosen,count


def historical(days,rows,prices,current):
    chosen,count=neighbours(rows,prices,current)
    examples=[]
    for i,sample in chosen:
        later={str(n):{"through":days[i+n],"change":percent(prices[i+n],prices[i])}
               for n in HORIZONS if all(prices[i:i+n+1])}
        examples.append(dict(date=days[i],**sample,later=later))
    distribution={}
    for n in map(str,HORIZONS):
        values=[r["later"][n]["change"] for r in examples if n in r["later"]]
        if len(values)>=3:
            distribution[n]=dict(count=len(values),median=round(median(values),4),low=min(values),high=max(values))
    return {"from":days[0],"eligible":count,"samples":examples,"distribution":distribution}


def build(fundamentals, benchmarks, close):
    if (not isinstance(close,dict) or not finite(change:=close.get("sse_change_pct"))
            or not isinstance(through:=close.get("date"),str)):
        return None
    days,rows,prices=inputs(fundamentals,benchmarks,through)
    if not rows or (share:=participation(rows[-1])) is None:
        return None
    last=rows[-1]
    counts=[last[k] for k in ("up_count","down_count","flat_count")]
    up,down,flat=counts
    majority=1 if share>50 else -1 if down*2>sum(counts) else 0
    direction=1 if change>0 else -1 if change<0 else 0
    description="上证指数"+{1:"上涨",-1:"下跌",0:"持平"}[direction]+"，"+{
        1:"沪深过半个股上涨",-1:"沪深过半个股下跌",0:"沪深个股涨跌分散"}[majority]
    result=dict(date=through,headline=description,change=round(change,4),up=up,down=down,flat=flat,
                breadth=round(share,3),divergent=direction*majority<0)
    if len(days)<21 or not all(prices[-2:]) or abs(percent(prices[-1],prices[-2])-change)>.03:
        return result
    current=features(rows,prices,len(rows)-1)
    if not current:
        return result
    five=[participation(r) for r in rows[-5:]]
    result.update(current,from_5d=days[-6],majority_days=sum(x>50 for x in five),
                  breadth_path=[[day,round(n,2)] for day,n in zip(days[-5:],five)])
    result["comparison"]=historical(days,rows,prices,current)
    result["explanation"]=(
        f'上证指数近5个交易日{current["change_5d"]:+.2f}%，其中{result["majority_days"]}天沪深过半个股上涨。'
        f'当日成交额较此前20日中位数{current["amount_vs20"]:+.1f}%。')
    if result["divergent"]:
        result["explanation"]+="指数按权重计算，上涨家数按只数统计。两者方向相反，单看指数容易忽略个股分化。"
    return result


def observed(regime, through):
    if not isinstance(regime,dict) or regime.get("date")!=through or not through:
        return {}
    # Model inputs used by the daily and weekend summaries do not contain
    # any neighbour returns. The history tool may request them explicitly.
    return {k:v for k,v in regime.items() if k in ("date","headline","change","breadth","change_5d",
            "from_5d","majority_days","breadth_5d","amount_vs20","pe","explanation")}
