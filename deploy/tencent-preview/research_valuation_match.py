"""Resolve exact fund shorthand, ambiguous numeric codes and mixed valuation lookups."""
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import re

from research_fast import fields_of, instrument_request, plain
from research_assistant_skills import normalized, number, read
from research_fund_lookup import (FAMILY, GUARD, PAIR, canonical, directory, family, fund_href, index_facts, lookup_answer, matches,
                                  related_holdings, version, _directory)


# Remove only a passive-product suffix. Never collapse enhanced/industry variants
# into a different strategy, or drop the issuer from a retail shorthand.
PASSIVE = re.compile(r"([\u3400-\u9fff]{2,9}?)(中证|沪深|上证|深证|国证|富时|msci|恒生|科创|创业板)"
                     r"([\w]{1,19}?)(?:指数(?:etf联接)?|etf联接)([aceiy])?$")
SPLIT = re.compile(r"和|与|跟|及|、|,|对比")
VALUES = ("市盈率","滚动市盈率","市净率","股息率")
LABEL = r"股息(?:收益)?率|市盈率|滚动市盈率|市净率|pe(?:ttm)?|pb"
TERM = re.compile(r"(?:(?:沪深|中证|上证|深证|国证|创业板|科创|富时|msci|恒生|标普)[\w]{1,18}|"
                  r"a50(?:0)?(?:指数|etf)?|[0-9]{6}\.(?:sh|sz|of))")
REF = re.compile(r"\[([0-9]+)\]")


# A closed set of requests with no external lookup to plan. Unknown qualifiers,
# relative periods and extra sources go through normal tool selection.
SHARE = re.compile(r"(?<![0-9])[0-9]{6}\.of(?![a-z0-9])")
COMPARE_WORDS = re.compile(
    rf"{LABEL}|[0-9]{{1,3}}字(?:以内|内|左右)?|持仓|披露|股票组合|指数|官方|公司|口径|"
    r"比较|对比|分析|比较下|一下|解释|简要|简短|说明|为什么|为何|不同|相同|差别|区别|差异|"
    r"是否|可以|直接|无法|代替|等于|表示|代表|一样|有何|什么|这两只|两只|这几只|基金|场外|公募|份额|"
    r"多少|哪个|哪只|更高|更低|高低|谁|高|低|相差|差了|差|是|列出|分别|原因|各自|最新|目前|请问|帮我|回答|之间|数据|用|只|和|与|跟|及|请|的|并|有|不|能|吗|呢|下|[、,。?!.:;()]")


def explicit_comparison(question):
    q=share_question(question)
    if (len(q)>160 or not re.search(LABEL,q) or
            not re.search("分析|说明|解释|区别|差异|原因|为什么|为何|比较|对比|分别|多少|哪个|哪只|谁|相差|差了",q)):
        return None
    terms=SHARE.findall(q)
    if not 2<=len(terms)<=3 or len(set(terms))!=len(terms):
        return None
    if COMPARE_WORDS.sub("",SHARE.sub("",q)):
        return None
    return [("otc_funds",[code.upper()],None) for code in terms]


def named_comparison(store,question):
    """Resolve two specific fund directions, with explicit consent to use holdings."""
    q=canonical(question)
    basis_only=basis_only_question(q)
    if (len(q)>160 or not re.search(r"场外|基金|持仓",q) or not re.search(LABEL,q) or
            not re.search("为什么|原因|为何|分析|解释|相差多少",q) or re.search(r"场内|etf|分红|期货|风险",q)
            or (not basis_only and re.search(r"官方|指数公司",q))):
        return None
    names=FAMILY.findall(q)
    if len(names)!=2 or any(not prefix for prefix,_ in names):
        return None
    directions=[prefix+"a"+number for prefix,number in names]
    rest=re.sub("结合|依据|根据|里面|中的|不一样|看下|两者|数据","",FAMILY.sub("",q).replace("基金中","基金"))
    if basis_only:
        rest=rest.replace("有差异","差异").replace("有区别","区别")
    if len(set(directions))!=2 or COMPARE_WORDS.sub("",rest):
        return None
    codes=[]
    for target in directions:
        choices=matches(store,target,{},venue="otc",limit=1)
        if not choices or family(choices[0]["name"])!=family(target):
            return None
        codes.append(choices[0]["code"])
    return [("otc_funds",[code],None) for code in codes] if len(set(codes))==2 else None


MULTIPLES = {"holding_pe_ttm": "PE TTM", "holding_pb": "PB", "holding_dv_ttm": "股息率 TTM"}
MULTIPLE = re.compile(r"滚动市盈率|市盈率|pe(?:ttm)?|市净率|pb|股息(?:收益)?率")


def share_question(question):
    q=normalized(question)
    # A bare six-digit number can be a stock or index. Resolve it as a share
    # only when this sentence explicitly requests OTC fund shares.
    if re.search("场外基金|场外份额|场外公募",q) and not re.search("场内|股票|指数公司|官方",q):
        q=re.sub(r"(?<![a-z0-9.])([0-9]{6})(?![a-z0-9.])",r"\1.of",q)
    return q


def requested_metrics(question):
    return list(dict.fromkeys(
        "holding_pb" if m in ("pb","市净率") else "holding_dv_ttm" if m.startswith("股息")
        else "holding_pe_ttm" for m in MULTIPLE.findall(normalized(question))))


# Resolve only explicitly scoped comparisons. A change of topic, venue or date
# invalidates the reference. Generated replies are never a source of codes.
_FOLLOW_LABEL=rf"(?:{LABEL})"
_PAIR_STEP = re.compile(
    rf"(?:那(?:么)?|再|然后|还有)?(?:帮我|请)?(?:看一下|查一下|看下|看看|对比一下|比较一下)?"
    rf"(?:它们|他们|这两只(?:基金)?|这两个|两者|这俩)?的?(?:持仓)?"
    rf"(?P<metric>{_FOLLOW_LABEL}(?:[和与、,/]{_FOLLOW_LABEL})?)?"
    r"(?P<action>为(?:什么|何)(?:会|有)?(?:不同|不一样|有差异|差这么多|差那么多|相差这么多|差异这么大)?|"
    r"差异(?:的)?原因(?:是什么)?|解释(?:一下|下)?(?:差异|原因)|分析(?:一下|下)?(?:差异|原因)|"
    r"怎么(?:会)?(?:不一样|差这么多)|相?差(?:多少|几个点)|差距多大|哪个更?[高低]|谁更?[高低]|哪只更?[高低]|"
    r"分别是多少|是多少|多少|呢)?(?:呢|呀|啊)?")
_PAIR_EXTRAS=re.compile(r"现在|那两只|看一下|看看|查一下|请帮我|帮忙|看下|查下|不一样|两者|分别|比较下|能否|左右")


def pair_followup(question, history):
    """Recover two typed OTC codes or two named A50 families from a short follow-up."""
    current=_PAIR_STEP.fullmatch(plain(question))
    if not current or not (current["metric"] or current["action"]):
        return None
    # Preserve ordinary continuations such as “多少” when no pair is mentioned.
    recent=[r["text"] for r in history if r.get("role")=="user"][-6:]
    labels=None
    for prior in reversed(recent):
        body=plain(prior)
        if again:=_PAIR_STEP.fullmatch(body):
            if not again["metric"] and not again["action"]:
                return None
            labels=labels or again["metric"]
            continue
        q=canonical(share_question(body))
        if len(q)>160 or re.search(r"官方|代表|口径|分红|场内|etf|代替|指数公司|期货|是否|等于|[0-9]字左右",q):
            return None
        codes=SHARE.findall(q)
        if codes:
            terms=codes
            rest=SHARE.sub("",q)
        else:
            families=FAMILY.findall(q)
            if not all(prefix for prefix,_ in families):
                return None
            terms=[name+"a"+suffix for name,suffix in families]
            rest=FAMILY.sub("",q)
        rest=rest.replace("基金中","基金").replace("基金里","基金")
        if (len(terms)!=2 or terms[0]==terms[1] or not re.search(LABEL,q) or
                COMPARE_WORDS.sub("",_PAIR_EXTRAS.sub("",rest))):
            return None
        keys=requested_metrics(current["metric"] or labels or q)
        if not keys or "holding_dv_ttm" in keys and len(keys)>1:
            return None
        action=current["action"] or ""
        if len(keys)>1 and re.search("谁|哪",action):
            return None
        why=bool(re.search("为什么|为何|原因|解释|分析|怎么",action))
        wants_yield=keys==["holding_dv_ttm"]
        pair="和".join(terms)
        if wants_yield and not why:
            return pair+"持仓股息率相差多少"
        title={"holding_pe_ttm":"滚动市盈率","holding_dv_ttm":"股息率","holding_pb":"市净率"}
        fields="和".join(title[k] for k in keys)
        return "比较场外基金"+pair+"的持仓"+fields+("为什么不同" if why else "相差多少")
    return None


def same_period_grid(plan, evidence, keys, today):
    """Use one actually published observation per (share, field), with common dates."""
    if not plan or not keys or len(plan)!=len(evidence):
        return None
    from fund_valuation import MIN_WEIGHT
    rows=[]
    stamps=set()
    for i, ((skill,terms,_),row) in enumerate(zip(plan,evidence),1):
        funds=row.get("funds") or []
        if (row.get("skill")!=skill or len(terms)!=1 or row.get("ref")!=i or row.get("count")!=1
                or len(funds)!=1 or funds[0].get("code")!=terms[0]):
            return None
        values=[]
        for key in keys:
            hits=[m for m in funds[0].get("valuation_comparison",[]) if m.get("key")==key]
            if len(hits)!=1:
                return None
            m=hits[0]
            value,coverage=m.get("value"),m.get("coverage_pct")
            pct=key=="holding_dv_ttm"
            if (m.get("unit")!=("%" if pct else "倍") or not number(value) or not 0<=value<=1e6
                    or not pct and value<=0
                    or coverage is not None and (not number(coverage) or not MIN_WEIGHT*100<=coverage<=100)):
                return None
            try:
                day,period=(date.fromisoformat(m[k]) for k in ("as_of","report_date"))
                ann=date.fromisoformat(m["ann_date"]) if m.get("ann_date") else period
            except (KeyError,ValueError,TypeError):
                return None
            if not period<=ann<=day<=today:
                return None
            stamps.add((day,period))
            values.append(Decimal(str(value)).quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP))
        rows.append((terms[0],values))
    if len(stamps)==1:
        return (*stamps.pop(),rows)


def multiple_comparison(question, plan, evidence, today):
    """Check a numerical comparison locally. Leave open-ended analysis to the reviewer."""
    q=share_question(question)
    keys=requested_metrics(q)
    if (len(plan)!=2 or not keys or re.search(
            r"分析|为何|为什么|解释|原因|代表|官方|指数公司|口径|是否|等于|代替|公式|相同|一样|[0-9]字左右",q)
            or "股息" in q and "持仓" not in q and "股票组合" not in q
            or "指数" in q and SHARE.search(q)
            or len(keys)>1 and re.search("哪只|哪个|谁|更高|更低|高低",q)):
        return None
    grid=same_period_grid(plan,evidence,keys,today)
    if not grid:
        return None
    day,period,rows=grid
    labels=[MULTIPLES[k] for k in keys]
    units=["%" if k=="holding_dv_ttm" else "倍" for k in keys]
    deltas=[b-a for a,b in zip(rows[0][1],rows[1][1])]
    named=not SHARE.search(q)
    lines=[f"{day} · {period}披露持仓"+(" · 各取一只场外基金" if named else "")]
    for i,(code,values) in enumerate(rows,1):
        title=family(evidence[i-1]["funds"][0].get("name","")) if named else None
        cells=[f"{label} {v:.4f}{u}" for label,v,u in zip(labels,values,units)]
        lines.append((f"{title} " if title else "")+f"{code} "+"，".join(cells)+f" [{i}]")
    changes=[label+(f"{'高' if d>0 else '低'}{abs(d):.4f}{'个百分点' if u=='%' else '倍'}" if d else "相同")
             for label,d,u in zip(labels,deltas,units)]
    lines.append("后者"+"，".join(changes)+"。")
    answer="\n".join(lines)
    limit=re.search(r"(\d+)字",q)
    if not limit or len(answer)<=int(limit[1]):
        return answer
    sep="、"
    if len(set(units))==1:
        head=sep.join(labels).replace("PE TTM","滚动PE")+f"（{units[0]}）"
        held=f"{period.month}/{period.day}" if period.year==day.year else str(period)
        compact=[f"{day}（{held}持仓）",head]
        for i,(code,values) in enumerate(rows,1):
            compact.append(code[:6]+" "+sep.join(f"{v:.4f}" for v in values)+f" [{i}]")
        unit="个百分点" if units[0]=="%" else "倍"
        if all(d>0 for d in deltas) or all(d<0 for d in deltas):
            diff=("高" if deltas[0]>0 else "低")+sep.join(f"{abs(d):.4f}" for d in deltas)
        else:
            diff=sep.join(f"{d:+.4f}" for d in deltas)
        compact.append("后者"+diff+unit)
        text="\n".join(compact)
        if len(text)<=int(limit[1]):
            return text
    return None


def comparable_holdings(question, plan, evidence, today):
    q=normalized(question)
    if (not ("持仓股息" in q or not SHARE.search(q) and "股息" in q)
            or re.search(r"市盈|市净|pe|pb",q)):
        return None
    grid=same_period_grid(plan,evidence,["holding_dv_ttm"],today)
    if grid:
        day,period,rows=grid
        return [(code,values[0],day,period) for code,values in rows]


def basis_only_question(q):
    # The user restricted the comparison to holdings. No official numeric gap
    # can be deduced from a pair of fund estimates.
    return ("持仓股息率" in q and "只用场外基金" in q and
            re.search(r"(?:为什么|为何)(?:与|和)指数(?:公司)?官方股息率有(?:差异|区别)",q)
            and not re.search("多少|历史|昨天|查阅|公告|新闻|差额|研报",q))


def basis_comparison(question, points):
    q=normalized(question)
    if basis_only_question(q) and len(points)==2:
        day,period=points[0][2:]
        lines=[f"{day} · 持仓股息率 TTM"]
        lines.extend(f"{code} {value:.4f}% [{i}]" for i,(code,value,*_) in enumerate(points,1))
        delta=points[1][1]-points[0][1]
        gap=f"后者{'高' if delta>0 else '低'} {abs(delta):.4f} 个百分点。" if delta else "两者读数相同。"
        lines.append(gap+f"两只基金采用 {period} 披露的股票和权重，可能与指数当期成分和权重不同。"
                     "仅凭基金持仓无法核实指数官方读数和实际偏差。")
        return "\n".join(lines)
    equivalence=re.search(r"(?:为什么|为何)(?:不(?:能|可以)|无法)(?:直接)?(?:代表|代替|等于)"
                          r"指数(?:公司)?官方的?股息(?:收益)?率(?:[,。]?[0-9]+字以内)?[,.。?!]*$",q)
    if (re.search(r"分析|原因|代表性|[0-9]字左右",q) or
            re.search("为什么|为何",q) and not equivalence):
        return None
    if equivalence and len(points)!=2:
        return None
    # "为什么相差" needs analysis. "不同口径" is a definition, not a quote
    # for the official index. Never substitute a proxy for an index observation.
    basis=re.search(r"指数(?:公司)?官方(?:的)?股息(?:收益)?率(?:有(?:何|什么)?(?:区别|差别|不同)|一样吗|吗)",q)
    if not (basis or equivalence) and (re.search("官方|指数|说明|解释|是否|不|口径|代替|代表|相同",q) or len(points)!=2):
        return None
    day,period=points[0][2:]
    lines=[f"{day} 持仓股息率 TTM"]
    lines.extend(f"{code} {value:.4f}% [{i}]" for i,(code,value,*_) in enumerate(points,1))
    if equivalence:
        delta=points[1][1]-points[0][1]
        gap=f"后者{'高' if delta>0 else '低'}{abs(delta):.4f} 个百分点。" if delta else "两者读数相同。"
        lines.append(gap+f"以上按 {period} 披露的股票持仓市值加权，覆盖的股票和权重可能与指数成分不同，不能代替指数官方股息率。")
    elif basis:
        lines.append(f"按{period}的披露持仓市值加权，指数按其成分与规则计算。")
    else:
        delta=points[1][1]-points[0][1]
        lines.append(f"按{period}持仓，"+(f"后者{'高' if delta>0 else '低'}{abs(delta):.4f}个百分点。" if delta else "二者相同。"))
    answer="\n".join(lines)
    limit=re.search(r"(\d+)字",q)
    return answer if not limit or len(answer)<=int(limit[1]) else None


STOCK_CODE=re.compile(r"([0-9]{5,6})\.(?:SH|SZ|BJ|HK)")
STOCK_NAME=re.compile(r"[\w*·\-]{2,14}")


def holding_parts(root, point, metric):
    code,value,day,period=point
    if (not SHARE.fullmatch(code.lower()) or metric.get("coverage_pct")!=100
            or metric.get("stock_count")!=metric.get("disclosed_stock_count")):
        return None
    key=metric.get("key")
    if key not in MULTIPLES:
        return None
    ratio=key!="holding_dv_ttm"
    data=read(root/"fund-valuations"/("multiples" if ratio else "contributions"),code[4:6]+".json")
    if data.get("schema_version")!=1 or not isinstance(data.get("items"),dict):
        return None
    row=data["items"].get(code)
    if ratio and isinstance(row,dict):
        row=row.get(key)
    if (not isinstance(row,dict) or row.get("as_of")!=day.isoformat()
            or row.get("report_date")!=period.isoformat() or row.get("ann_date")!=metric.get("ann_date")):
        return None
    raw=row.get("parts")
    if not isinstance(raw,dict) or not raw or len(raw)!=metric.get("stock_count") or len(raw)>6000:
        return None
    parts={}
    total=Decimal(0)
    for stock,pair in raw.items():
        if (not STOCK_CODE.fullmatch(stock) or not isinstance(pair,list) or len(pair)!=2
                or not all(number(x) for x in pair) or not 0<pair[0]<=1 or not 0<=pair[1]<=1e6 or ratio and pair[1]<=0):
            return None
        weight,metric_value=map(lambda n:Decimal(str(n)),pair)
        total+=weight
        parts[stock]=(weight,metric_value)
    if abs(total-1)>Decimal("1e-8"):
        return None
    if ratio:
        aggregate=1/sum(w/v for w,v in parts.values())
    else:
        parts={c:(w*v,v) for c,(w,v) in parts.items()}
        aggregate=sum(v for v,_ in parts.values())
    return parts if abs(aggregate-value)<=Decimal("0.000050001") else None


def weight_effects(left,right):
    """For H=1/sum(w/p) with the same marked stock multiples in both baskets,
    H2-H1 = sum(H2 * (w2-w1) * (1-H1/p)). Use H1 as the reference level.
    """
    if not left or not right or any(left[c][1]!=right[c][1] for c in left.keys() & right.keys()):
        return None
    h1,h2=(1/sum(weight/value for weight,value in basket.values()) for basket in (left,right))
    effects=[]
    for code in left.keys() | right.keys():
        p=(left.get(code) or right[code])[1]
        dw=right.get(code,(0,))[0]-left.get(code,(0,))[0]
        effects.append((h2*dw*(1-h1/p),code))
    if abs(sum(v for v,_ in effects)-(h2-h1))>Decimal("1e-7"):
        return None
    return sorted(effects)


def stock_title(root,stock):
    row=read(root/"valuation-history"/"stock",stock+".json")
    label=row.get("name")
    return label if row.get("code")==stock and isinstance(label,str) and STOCK_NAME.fullmatch(label) else stock


def multiple_attribution(store,question,plan,evidence,today):
    """Explain the difference of same-day harmonic means for complete, disclosed holdings."""
    q=share_question(question)
    keys=requested_metrics(q)
    if (len(plan)!=2 or not keys or "holding_dv_ttm" in keys or
            not re.search("解释|为什么|为何|原因|分析",q) or
            re.search("官方|口径|代表|相同|是否|代替|公司|一样吗",q) or
            not (SHARE.search(q) or re.search("基金|持仓|场外|股票组合",q))):
        return None
    grid=same_period_grid(plan,evidence,keys,today)
    if not grid:
        return None
    day,period,rows=grid
    root=store.state/"quote-output"
    limit=re.search(r"(\d+)字",q)
    terse=bool(limit and int(limit[1])<=120 or "简要" in q or "简短" in q)
    display=[]
    for idx,key in enumerate(keys):
        pair=[]
        for (code,nums),source in zip(rows,evidence):
            m=next(m for m in source["funds"][0]["valuation_comparison"] if m["key"]==key)
            pair.append(holding_parts(root,(code,nums[idx],day,period),m))
        effects=weight_effects(*pair)
        gap=rows[1][1][idx]-rows[0][1][idx]
        if not effects or abs(sum(v for v,_ in effects)-gap)>Decimal("0.000100002"):
            return None
        drivers=[]
        if effects[-1][0]>0:
            drivers.append(effects[-1])
        if effects[0][0]<0:
            drivers.append(effects[0])
        if not terse and len(effects)==2:
            drivers=effects[::-1]
        top=[(stock_title(root,c),v.quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP))
             for v,c in drivers if abs(v)>=Decimal("0.00005")]
        diff=f"后者{'高' if gap>0 else '低'}{abs(gap):.4f}倍" if gap else "显示值相同"
        display.append((MULTIPLES[key],diff,top,gap,len(effects)))
    named=not SHARE.search(q)
    when=(f"{period.month}/{period.day}" if terse and day.year==period.year else str(period))
    labels="、".join(MULTIPLES[k] for k in keys)
    header=[f"{day}（{when}披露持仓）{labels}"+(" · 各取一只场外基金" if named else "")]
    for i,(code,nums) in enumerate(rows,1):
        title=family(evidence[i-1]["funds"][0].get("name","")) if named else None
        values="、".join(f"{value:.4f}倍" for value in nums)
        header.append(f"{title or (code[:6] if terse else code)} {values}[{i}]")
    details=[]
    for label,diff,top,gap,size in display:
        prefix=(label+" " if len(keys)>1 else "")+diff+"。"
        if not top:
            details.append(prefix+"逐股权重影响均小于0.00005倍。")
        elif terse:
            details.append(prefix+"权重影响中，"+"，".join(name+("拉高最多" if v>0 else "拉低最多") for name,v in top)+"。")
        else:
            remaining=gap-sum(v for n,v in top)
            groups=[f"{n} {v:+.4f}" for n,v in top]
            if len(top)<size:
                groups.append(f"其余合计（含舍入） {remaining:+.4f}")
            elif remaining:
                groups.append(f"舍入差 {remaining:+.4f}")
            details.append(prefix+"权重差贡献（倍）\n"+"，".join(groups)+"。")
    if not terse:
        details.append("披露股票按市值加权调和平均。以第一只组合的倍数为基准，同一估值日，较高倍数股票权重更大或较低倍数股票权重更小，都会推高第二只的读数。")
    answer="\n".join(header+details)
    if limit and len(answer)>int(limit[1]):
        answer=answer.replace("披露持仓","持仓").replace("权重影响中，","权重差中").replace("PE TTM","滚动PE")
    return answer if not limit or len(answer)<=int(limit[1]) else None


def attribution(store, question, points, evidence):
    """Exact weight × yield differences. No inference about portfolio managers' intentions."""
    q=normalized(question)
    if (len(points)!=2 or not re.search("原因|为什么|为何|分析|解释",q)
            or re.search("官方|代替|代表|公司|口径|等于",q)):
        return None
    root=store.state/"quote-output"
    def components(point,row):
        metric=next(m for m in row["funds"][0]["valuation_comparison"] if m["key"]=="holding_dv_ttm")
        return holding_parts(root,point,metric)
    left,right=(components(p,r) for p,r in zip(points,evidence))
    if not left or not right or any(left[k][1]!=right[k][1] for k in left.keys()&right.keys()):
        return None
    changes=sorted((right.get(k,(0,))[0]-left.get(k,(0,))[0],k) for k in set(left)|set(right))
    gap=points[1][1]-points[0][1]
    if abs(sum(v for v,_ in changes)-gap)>Decimal("0.000100002"):
        return None
    low,high=changes[0],changes[-1]
    leaders=[]
    if high[0]>=Decimal("0.00005"):
        leaders.append((stock_title(root,high[1]),high[0]))
    if low[0]<=-Decimal("0.00005"):
        leaders.append((stock_title(root,low[1]),low[0]))
    day,period=points[0][2:]
    named=not SHARE.search(q)
    header=[f"{day} 持仓股息率"+(" · 各取一只场外基金" if named else "")]
    for i,(code,value,*_) in enumerate(points,1):
        label=family(evidence[i-1]["funds"][0].get("name","")) if named else None
        header.append(f"{label or code} {value:.4f}% [{i}]")
    diff=f"后者{'高' if gap>0 else '低'}{abs(gap):.4f}个百分点" if gap else "显示值相同"
    short="，".join(n+("拉高最多" if v>0 else "拉低最多") for n,v in leaders)
    limit=re.search(r"(\d+)字",q)
    if (limit and int(limit[1])<=120 or "简短" in q or "简要" in q) and len(leaders)==2:
        stamp=f"{period.month}月末" if period.day==monthrange(period.year,period.month)[1] and period.year==day.year else period.isoformat()
        body="\n".join([*header,f"{diff}。按{stamp}披露持仓，{short}。"]).replace("% [","%[")
        if not limit or len(body)<=int(limit[1]):
            return body
    lines=[*header,f"按 {period} 披露持仓，{diff}。"]
    if leaders:
        rounded=[(n,v.quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP)) for n,v in leaders]
        other=gap-sum(v for _,v in rounded)
        items=[f"{n} {v:+.4f}" for n,v in rounded]
        if len(changes)>len(leaders):
            items.append(f"其余合计（含舍入） {other:+.4f}")
        elif other:
            items.append(f"舍入差 {other:+.4f}")
        lines.append("差值拆分（百分点）\n"+"，".join(items)+"。")
        lines.append("按各股在披露股票中的市值权重乘以其股息率，再用后者减前者。")
    elif all(not v for v,_ in changes):
        lines.append("逐股核对后，各股的加权贡献相同。")
    else:
        lines.append("没有单只股票的贡献差达到 0.00005 个百分点。")
    return "\n".join(lines)


def focused_analysis(packet):
    """Only shorten inference for small, well-defined valuation questions."""
    q=normalized(packet.get("question",""))
    evidence=packet.get("evidence") or []
    if (not 1<=len(evidence)<=3 or len(q)>160 or not re.search(LABEL,q)
            or packet.get("review_feedback") or packet.get("source_lookup_status","ready")!="ready"
            or re.search(r"未来|预测|明年|明天|趋势|风险|操作|买|卖|配置|策略|建议|研报|新闻|快讯|政策|公告|宏观|"
                         r"历史|分位|收益表现|跟踪误差|最高|最低|详细|深度|全面|研究|仓位|个股|市场|资金",q)):
        return False
    for row in evidence:
        funds=row.get("funds") or []
        if (row.get("skill") not in ("funds","otc_funds") or row.get("count")!=1 or len(funds)!=1
                or not any(number(m.get("value")) and m.get("as_of") and m.get("unit")
                           for m in funds[0].get("valuation_comparison",[]))):
            return False
    return True


def printed_values(value):
    """The number of claimed decimals is part of the claim (3.2 vs 3.2000)."""
    v=Decimal(str(value))
    options={(v.quantize(Decimal(1).scaleb(-i),rounding=ROUND_HALF_UP),i) for i in range(1,5)}
    if v==v.to_integral_value():
        options.add((v,0))
    return options


def printed(token):
    return Decimal(token),len(token.partition(".")[2])


def checked_multiples(draft, evidence):
    """Each referenced fund must actually show each quoted PE/PB under its
    own code or citation. Unclear column mappings fall back to the source rows.
    """
    expected={}
    for row in evidence:
        fund=row["funds"][0]
        for m in fund.get("valuation_comparison",[]):
            key=m.get("key")
            v=m.get("value")
            if key not in ("holding_pe_ttm","holding_pb") or not number(v):
                continue
            if m.get("unit")!="倍" or not 0<v<=1e9:
                return False
            expected[(row["ref"],key)]=printed_values(v)
    if not expected:
        return True
    codes={row["funds"][0]["code"][:6]:row["ref"] for row in evidence}
    shown=set()
    text=normalized(draft.replace("\n",";")).replace("**","")
    for clause in re.split("[。;]",text):
        ids=set(re.findall(r"(?<![0-9])([0-9]{6})(?![0-9])",clause))
        refs={int(i) for i in REF.findall(clause)}
        if ids-set(codes):
            return False
        candidates=refs|{codes[k] for k in ids}
        for item in re.finditer(r"(滚动市盈率|市盈率|pe(?:\(ttm\)|ttm)?|市净率|pb)"
                                r"(?:为|是|约为|约|:|=)?([+-]?[0-9]+(?:\.[0-9]+)?)(倍|%)?",clause):
            if len(candidates)!=1 or item[3]=="%":
                return False
            field="holding_pb" if item[1] in ("pb","市净率") else "holding_pe_ttm"
            key=(next(iter(candidates)),field)
            if printed(item[2]) not in expected.get(key,set()):
                return False
            shown.add(key)
    return shown==set(expected)


def checked_comparison(draft, plan, evidence):
    """Keep a verified extraction if a comparison drops a source, invents a
    quoted yield, or assigns the right number to the wrong fund. This check
    costs no inference call. Leave qualitative statements to the reviewer.
    """
    if not plan or len(evidence)<len(plan):
        return False
    cited={int(i) for i in REF.findall(draft)}
    if cited-{r["ref"] for r in evidence if r.get("count")}:
        return False
    verified={}
    codes={}
    allowed=set()
    observations=[]
    for order,(_,terms,_) in enumerate(plan,1):
        code=terms[0]
        row=evidence[order-1]
        funds=row.get("funds",[])
        if (row.get("ref")!=order or not row.get("count") or len(funds)!=1
                or funds[0].get("code")!=code or order not in cited):
            return False
        metrics=funds[0].get("valuation_comparison",[])
        if not metrics:
            return False
        codes[code[:6]]=order
        yields=set()
        for metric in metrics:
            for field in ("value","coverage_pct","percentile"):
                value=metric.get(field)
                if not number(value) or abs(value)>1e9 or (field=="value" and metric.get("unit")!="%"):
                    continue
                representations=printed_values(value)
                allowed.update(representations)
                if field=="value" and metric.get("key","").endswith(("dv_ttm","yield")):
                    yields.update(representations)
                    observations.append((order,metric.get("as_of"),metric.get("report_date"),
                                         metric["key"],Decimal(str(value))))
        if yields:
            verified[order]=yields
    if not checked_multiples(draft, evidence[:len(plan)]):
        return False
    text=normalized(draft.replace("\n",";")).replace("**","")
    identifiers=re.findall(r"(?<![0-9])[0-9]{6}\.[a-z]{2}",text)
    if set(identifiers)-{terms[0].lower() for _,terms,_ in plan}:
        return False
    if not verified:
        return True
    shown=set()
    expected=set.union(*verified.values())
    for line in re.split(r"[。;]|[,、](?=[^%,、;。]{0,36}(?<![.0-9])[0-9]{6}(?![0-9]))",text):
        percents={printed(v) for v in re.findall(r"([+-]?[0-9]+(?:\.[0-9]+)?)%",line)}
        if percents-allowed:
            return False
        readings=percents & expected
        if not readings:
            continue
        owners={int(ref) for ref in REF.findall(line)}
        owners.update(codes.get(c) for c in re.findall(r"(?<![.0-9])[0-9]{6}(?![0-9])",line))
        if len(owners)!=1:
            return False
        owner=owners.pop()
        if not readings<=verified.get(owner,set()):
            return False
        shown.add(owner)
    if shown!=set(verified):
        return False
    if "个百分点" in text and len(plan)==2:
        if (len(observations)!=2 or set(verified)!={1,2} or not observations[0][1]
                or observations[0][1:4]!=observations[1][1:4]):
            return False
        delta=observations[1][-1]-observations[0][-1]
        for m in re.finditer(r"(前者|后者|[0-9]{6}(?:\.of)?)?(高|低|相差|差)?([+-]?[0-9]+(?:\.[0-9]+)?)个百分点",text):
            if printed(m[3].lstrip("+-")) not in printed_values(abs(delta)):
                return False
            entity=m[1] or ""
            side={"前者":1,"后者":2}.get(entity,codes.get(entity[:6]))
            if side and m[2] in ("高","低"):
                change=delta if side==2 else -delta
                if change==0 or (change>0)!=(m[2]=="高"):
                    return False
    return True


@lru_cache(maxsize=1)
def aliases(path, revision):
    output={}
    for name,row in _directory(path,revision):
        hit=PASSIVE.fullmatch(name)
        if not hit:
            continue
        issuer,provider,base,unit=hit.groups()
        if "增强" in base or not (2<=len(base) or base.isnumeric()):
            continue
        stems={base,base[:-1]} if base.endswith("低波动") else {base}
        for stem in stems:
            for prefix in (provider,"") if not stem[0].isdigit() else (provider,):
                alias=issuer+prefix+stem
                for label in {alias,alias+(unit or "")}:
                    output.setdefault(label,{}).setdefault((provider,base),[]).append(row)
    return output


def by_issuer(store, term):
    word=canonical(term)
    if (not re.fullmatch(r"[\u3400-\u9fff]{2,9}[\w]{2,20}",word)
            or re.search("股票|个股|指数公司|官方|期货|合约|增强|昨天|上周|历史|行情|趋势",word)
            or re.match(r"(?:沪深|中证|上证|深证|国证|创业板|科创|富时|恒生|标普)",word)):
        return []
    path=store.state/"request-usage/public-otc-funds.json"
    try:
        with GUARD:
            groups=aliases(path,version(path)).get(word,{})
    except OSError:
        return []
    if len(groups)!=1:
        return []
    return sorted(next(iter(groups.values())),key=lambda r:(not canonical(r["name"]).endswith("a"),
                                                   len(r["name"]),r["code"]))


def combine(results):
    """Renumber source links together with the text; never fuse the metric bases."""
    paragraphs, refs = [], []
    for body, sources in results:
        if not sources:
            return None
        remap = {}
        for source in sources:
            ref = len(refs)+1
            remap[source["ref"]] = ref
            refs.append({**source,"ref":ref})
        if any(int(i) not in remap for i in REF.findall(body)):
            return None
        paragraphs.append(REF.sub(lambda hit:f'[{remap[int(hit[1])]}]',body))
    return "\n\n".join(paragraphs), refs


def distinct_directions(store, term):
    """Give the user explicit choices when a benchmark shorthand spans strategies."""
    topic=canonical(term).removesuffix("指数")
    if not re.fullmatch(r"(?:中证|上证|国证|深证|港股通|沪港深|恒生)[\u3400-\u9fff]{3,11}",topic):
        return None
    groups={}
    for name,row in directory(store,True):
        if topic not in name or not (hit:=PASSIVE.fullmatch(name)):
            continue
        issuer,provider,base,unit=hit.groups()
        label=provider+base
        if topic in (base,label):
            return None
        if not (base.startswith(topic) or label.startswith(topic)) or "增强" in base:
            continue
        choices=groups.setdefault(label,[])
        # Prefer a standard A share and a direct tracker.
        choices.append(((unit!="a","联接" in name,len(name),row["code"]),row))
    if not 2<=len(groups)<=5:
        return None
    lines=[f"「{topic}」匹配多个跟踪方向，请用完整名称或基金代码区分。"]
    sources=[]
    for ref,(label,rows) in enumerate(sorted(groups.items()),1):
        row=min(rows,key=lambda pair:pair[0])[1]
        lines.append(f'{label} · {row["name"]}（{row["code"]}）[{ref}]')
        sources.append(dict(ref=ref,count=1,href=fund_href(row["code"]),label=row["name"],date=""))
    return "\n".join(lines),sources


def named_benchmarks(store,term,fields):
    """For a short index name, only add a publisher prefix, never a strategy.
    Bank, bank AH and 800 bank must remain distinct. No proxy yields here.
    """
    if (not re.fullmatch(r"[\u3400-\u9fff0-9]{2,15}指数",term)
            or re.search("基金|场外|场内|股票|持仓|公司|官方|去年|上月|今日|最近|未来|预测|分析|比较|分红|为何|走势",term)):
        return None
    base=canonical(term).removesuffix("指数")
    targets={base,"中证"+base,"上证"+base,"深证"+base,"国证"+base}
    exact={}
    extended={}
    for _,row in directory(store,False):
        label,code=row.get("index_name"),row.get("index_code")
        if not isinstance(label,str) or not isinstance(code,str) or not code or not label:
            continue
        name=canonical(label).removesuffix("指数")
        if name in targets:
            (exact if name==base else extended).setdefault(code,row)
    found=exact or extended
    if not 1<=len(found)<=4:
        return None
    results=[]
    for code,row in sorted(found.items()):
        value=index_facts(store,(code,fields,False))
        if value:
            results.append(value)
        else:
            label=f'{row["index_name"]}（{code}）'
            source=dict(ref=1,count=1,href=fund_href(row["code"]),label=row["name"]+" · 跟踪资料",date="")
            results.append((f'{label} · 跟踪资料暂无可核实的{"、".join(fields)}读数。[1]',[source]))
    combined=combine(results)
    if combined and not exact:
        return f"按「{term}」查到以下同名跟踪基准。\n"+combined[0],combined[1]
    return combined


CODE_TYPE={"股票":"stock","个股":"stock","指数":"index","板块":"sector","基金":"fund",
           "场外基金":"otc","场外":"otc","场内基金":"exchange","场内":"exchange","etf":"exchange"}
CODE_LABEL={"index":"指数","sector":"板块","stock":"股票","otc":"场外基金","exchange":"场内基金"}
CODE_WORD="|".join(CODE_TYPE)
NUMBERED=re.compile(rf"(?P<first>{CODE_WORD})?(?:代码(?:为|是)?)?(?P<num>[0-9]{{6}})"
                    rf"(?P<suffix>\.(?:of|sh|sz|bj|nq|csi))?(?:的)?(?P<last>{CODE_WORD})?(?:的)?(?P<held>持仓)?")
NUMBER_SWITCH=re.compile(rf"(?:那么?|我是说|我指的是|我要查的是|查|看)?({CODE_WORD})(?:的?|呢)")


def _numbered_reply(text,prior):
    if not prior or prior[2]:
        return None
    q=plain(text)
    if change:=NUMBER_SWITCH.fullmatch(q):
        previous=NUMBERED.fullmatch(prior[0])
        if previous and not previous["suffix"]:
            return change[1]+previous["num"],prior[1],False
    if not re.search("今日|今天|当日|昨日|昨天|上周|历史",q):
        tail=re.sub(r"^(?:那么?|还有|再看下)?(?:它的?)?","",q)
        if fields:=fields_of(tail):
            return prior[0],fields,False
    return None


def _numbered_choices(store,digits):
    """Use published identifiers only. Page subjects can select a row, never invent one."""
    prefix=digits+"."
    choices={(kind,c):None for kind,c in store.subjects([digits],None) if c.startswith(prefix)}
    for item in store.load(store.out,"live-quotes.json").get("market",[]):
        raw=(item.get("code") or item.get("id")) if isinstance(item,dict) else None
        code=store.subject_code("index",raw) if isinstance(raw,str) else None
        if code and code.startswith(prefix):
            choices["index",code]=None
    for otc in (False,True):
        for _,row in directory(store,otc):
            code=row["code"]
            if code.startswith(prefix):
                choices["otc" if otc else "exchange",code]=row
            if otc:
                continue
            benchmark=row.get("index_code")
            if (isinstance(benchmark,str) and benchmark.startswith(prefix)
                    and row.get("index_name") and re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|CSI)",benchmark)
                    and ("sector",benchmark) not in choices):
                choices.setdefault(("index",benchmark),row)
    return choices


def numbered_fact(store,question,parsed,context,instrument,history=(),mode=None):
    """Resolve one exact numeric identifier before the stock/index and fund routes diverge."""
    if mode and not isinstance(mode,tuple):
        return None
    term,fields,today=parsed or (plain(question),[],False)
    hit=NUMBERED.fullmatch(term)
    if not hit:
        turns=[r["text"] for r in history if r.get("role")=="user"][-6:]
        if not any(re.search(r"[0-9]{6}",plain(t)) for t in turns):
            return None
        prior=None
        for text in turns:
            direct=instrument_request(text) or (plain(text),[],False)
            prior=direct if NUMBERED.fullmatch(direct[0]) else _numbered_reply(text,prior)
        reply=_numbered_reply(question,prior)
        if not reply or not (hit:=NUMBERED.fullmatch(reply[0])):
            return None
        term,fields,today=reply
    if not set(fields)<=(set(VALUES)|{"估值","净值","规模","折溢价率","收盘","价格","行情","点位","涨跌幅"}):
        return None
    digits,suffix=hit["num"],(hit["suffix"] or "").upper()
    kind=CODE_TYPE.get(hit["first"] or hit["last"])
    if fields and not kind and suffix and (suffix==".OF" or (suffix in (".SH",".SZ") and matches(store,digits+suffix,{}))):
        # A complete fund code has its own basis-aware route, including follow-ups.
        return None
    if hit["first"] and hit["last"] and CODE_TYPE[hit["first"]]!=CODE_TYPE[hit["last"]]:
        return None
    if not kind:
        if hit["held"] or set(fields)&{"净值","规模","折溢价率"}:
            kind="fund"
        elif "点位" in fields:
            kind="index"
    choices=_numbered_choices(store,digits)
    if not choices:
        return None
    selected={(s["type"],s["code"]) for s in context.get("subjects",[]) if s["code"].startswith(digits+".")}
    fund=context.get("fund_code") or ""
    if fund.startswith(digits+"."):
        selected.add(("otc" if fund.endswith(".OF") else "exchange",fund))
    eligible=[key for key in choices if not suffix or key[1]==digits+suffix]
    venue={"funds":"exchange","otc-funds":"otc"}.get(context.get("page"))
    if not kind and not suffix and not selected:
        if context.get("page")=="valuations" and context.get("asset_kind") in ("index","stock","sector","fund"):
            kind=context["asset_kind"]
        elif len(choices)>1 or any(k in ("otc","exchange") for k,_ in choices):
            kind=venue
    if kind:
        eligible=[k for k in eligible if k[0]==kind or kind=="fund" and k[0] in ("exchange","otc")]
    if len(eligible)>1 and kind=="fund" and venue:
        eligible=[k for k in eligible if k[0]==venue]
    if selected and ((not kind and not suffix) or len(eligible)>1 and selected.intersection(eligible)):
        eligible=[k for k in eligible if k in selected]
    if not eligible:
        if suffix and not kind:
            return None
        return f"{digits}{suffix} 在所选类型中暂无可核实的标的，请确认完整代码。",[]
    if len(eligible)>1:
        options="、".join(CODE_LABEL[k]+" "+c for k,c in sorted(eligible))
        return f"{digits} 有多个匹配项。请指定完整代码或类型，例如 {options}。",[]
    key=eligible[0]
    kind,code=key
    if kind in ("otc","exchange"):
        if not fields:
            fields=(["价格"] if kind=="exchange" else [])+["净值","股息率","市盈率"]
        return lookup_answer(store,(code.lower(),fields,today),context,prepared=[choices[key]],
                             holdings_only=bool(hit["held"]),mode=mode)
    if mode:
        return None
    if not fields:
        if len(choices)==1 and not suffix and term==digits and (kind,code) in store.subjects([digits],None):
            return None
        fields=["行情","估值"]
    if kind=="index" and code.endswith(".CSI") and (tracker:=choices[key]):
        if benchmark:=index_facts(store,(code,fields,today)):
            return benchmark
        label=f'{tracker["index_name"]}（{code}）'
        return f'{label}的跟踪资料暂无可核实的{"、".join(fields)}读数。[1]',[
            dict(ref=1,count=1,label=label+" · "+tracker["name"]+"跟踪资料",href=fund_href(tracker["code"]),date="")]
    bound={"subjects":[{"type":kind,"code":code}]}
    answer=instrument("当前页面标的"+fields[0],store,context=bound,parsed=("当前页面标的",fields,today))
    if kind=="index" and (not answer or "暂无可核实" in answer[0]):
        return index_facts(store,(code,fields,today)) or answer
    return answer


def indirect(store, parsed, context):
    if not parsed:
        return None
    term, fields, today=parsed
    if (not set(fields)<=set(VALUES) or not fields or
            re.search(r"股票|板块|官方|个股|指数公司|历史|期货|昨天|昨日|上周|基金分红|[0-9]月",term)):
        return None
    if re.fullmatch(r"\d{6}",term):
        if context.get("fund_code") or context.get("page") in ("funds","otc-funds"):
            return None
        rows=matches(store,term,{},venue="otc",limit=1)
        if not rows:
            return None
        securities=store.subjects([term],None)
        if len(securities)==1:
            # Preserve an unambiguous listed stock already matched by the active page.
            return None
        if securities:
            codes=[code for _,code in securities if code.startswith(term+".")]
            if codes:
                label="、".join(dict.fromkeys([*codes,rows[0]["code"]]))
                return f"{term} 对应多个标的。请指定完整代码，例如 {label}。",[]
        answer=lookup_answer(store,parsed,{},prepared=rows)
        if answer and answer[1]:
            return "按场外基金代码查询。\n"+answer[0], answer[1]
        return None
    if not today and (tracked:=named_benchmarks(store,term,fields)):
        return tracked
    rows=by_issuer(store,re.sub(r"^(?:场外)?(?:基金)?","",term).removesuffix("基金"))
    if not rows:
        return distinct_directions(store,term) if not today else None
    if not store.subjects([term],None):
        return lookup_answer(store,parsed,context,prepared=rows[:1])


def pair_facts(store, question, context, instrument):
    """Answer a bounded factual comparison, leaving inference and dated queries intact."""
    word=plain(question)
    if (len(word)>98 or not re.search(r"股息|市盈率|市净率|pe|pb",word)
            or re.search("为什么|怎么|解读|理由|影响|高低|投资|分析|分红|预计|比较适合|今年|今日|今天|昨日|历史|官方|期货|最近|上周|去年|报告",word)):
        return None
    word=re.sub(r"^(?:比较|对比)(?:一下|下)?|(?:的)?(?:对比|比较)$","",word)
    parts=SPLIT.split(word)
    if len(parts)!=2:
        return None
    terms=[]
    metrics=[]
    for part in parts:
        match=re.fullmatch(rf"(.+?)(?:的)?(?:持仓)?({LABEL})(?:分别|各自|各)?(?:是?多少)?(?:呢|呀|啊)?",part)
        if match:
            metrics.append(fields_of(match[2]))
            part=match[1]
        if not TERM.fullmatch(part):
            return None
        terms.append(part)
    if (not metrics or len(metrics[0])!=1 or metrics[0][0] not in VALUES or any(m!=metrics[0] for m in metrics)
            or terms[0]==terms[1]):
        return None
    pair="和".join(terms)
    if PAIR.fullmatch(pair):
        return lookup_answer(store,(pair,metrics[0],False),context,holdings_only="持仓" in word)
    if "持仓" in word:
        return None
    results=[]
    for term in terms:
        parsed=(term,metrics[0],False)
        if FAMILY.search(term) or term.endswith((".of","etf")) or "联接" in term:
            answer=lookup_answer(store,parsed,context)
        else:
            answer=instrument(term+metrics[0][0],store,context=context,parsed=parsed)
            if not answer or "暂无可核实" in answer[0]:
                answer=index_facts(store,parsed) or related_holdings(store,parsed)
        if not answer or not answer[1] or "暂缺" in answer[0] and "披露如下" not in answer[0]:
            return None
        results.append(answer)
    result=combine(results)
    if result and len(result[1])<=6:
        return result
