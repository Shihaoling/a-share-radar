"""Programmatic checks and small, data-bound replies when a turn cannot finish."""
from math import isfinite
import re

import research_windows as windows
from research_assistant_skills import normalized


NUMBER=re.compile(r"(?<![0-9.])([+-]?\d{1,15}(?:\.\d{1,9})?)\s*(万亿元|亿港元|亿元|亿份|亿股|亿|百分点|[%％]|倍|个交易日|天|组|点|元)?")
DATE=re.compile(r"(?:20\d\d[年/-])?\d{1,2}[月/-]\d{1,2}[日号]?")
NEXT=re.compile("次日|后一天|第二天|隔天|下一(?:个)?交易日|次交易日")
WITHOUT=re.compile("去掉|不算|剔除|排除|扣掉|去除|除去")
MISSING=re.compile("缺|仅有|仅覆盖|实际|样本|已观测|已知|有数据|能查|可用|小计|有效|覆盖|[0-9] */ *[0-9]")
METRICS=re.compile("大单|主力|流入|流出|融资|成交额|股价|涨跌|净值|股息率|市盈率|市净率|回撤|收盘|分位|收益率|上涨占比")
WINDOWS=re.compile("交易日|近[0-9一二两三四五六七八九十]|过去|本月|本周|上个月|今年|去年")
STATS=re.compile("相关|回撤|分组|净流入|流出|均值|累计|周度|分位|收益|波动|股息|变化|涨跌|平均|剔除|最多|最大|最少|中位|概率")
BASIC=re.compile("公式|指什么|是什么|怎么判断|怎么算|定义|概念|原理|意味着什么|能不能做|能做什么")


def requested_operation(box):
    """Perform cheap one-step work on the model-selected data in the same batch."""
    q=normalized(box.question)
    if len(box.handles)==1 and WITHOUT.search(q):
        alias,s=next(iter(box.handles.items()))
        if re.search("最多|最大|最高|最低|最少|最小|极端|排在前|排名前|绝对值",q):
            if re.search(r"(?:和|与|各).{0,9}(?:最小|最低|最高|最多|最大|最少|流出|流入)|\d+[月/-]\d+",q):
                return
            match=re.search(r"(?:前|最[多高低少大小]的?|最大值的?|极端的?|那|这|排名前)([两一二三四五六七八九十\d]{1,2})(?:个交易日|个|日|天|次|名)",q)
            n=windows.digits(match[1]) if match else 1
            if not match and not re.search("一天|单日|那天|当天|那日|那笔|一个|第一",q):
                return
            mode="absolute" if re.search("绝对值|极端|幅度",q) else "bottom" if re.search("最低|最少|最小|流出最多|流出最大|跌幅最大",q) else "top"
            if 1<=n<len(s.data) and n<=12:
                return {"op":"exclude","a":alias,"order":mode,"n":n}
    if len(box.handles)==2 and re.search("涨跌|分组|上涨|下跌|比例|概率|相关|同向|正负|次日|后一天|第二天|隔天|下一(?:个)?交易日",q):
        flows=[k for k,s in box.handles.items() if s.target.kind=="flow"]
        deltas=[k for k,s in box.handles.items() if s.metric=="change_pct"]
        if len(flows)!=1 or len(deltas)!=1 or re.search("大于|小于|超过|低于|高于|只要|万元|亿元|滞后|领先|个交易日后|次次日",q):
            return
        return {"op":"by_sign","a":flows[0],"b":deltas[0],"lag":int(bool(NEXT.search(q)))}


def complete_batch(box,computed=False):
    if box.calls>=10:
        return
    args=requested_operation(box)
    if not args or any(op["op"]==args["op"] and op["a"]==args["a"] and op.get("b")==args.get("b") and
                       op.get("settings",{}).get("lag",0)==args.get("lag",0) for op in box.ops):
        return
    if computed and args["op"]=="by_sign" and not re.search("均值|平均|分组|正负|概率|占比|比例|胜率",box.question):
        return
    result=box.execute("calculate",args)
    if "error" not in result:
        return result


def _numbers(row):
    if type(row) in (int,float) and isfinite(row):
        yield row
    elif isinstance(row,(list,tuple)):
        for val in row:
            yield from _numbers(val)
    elif isinstance(row,dict):
        for k,val in row.items():
            if k not in ("ref","refs","settings","code","series"):
                yield from _numbers(val)


def _fits(v,measurements,digits):
    epsilon=.50002*10**(-digits)+.0000006
    return any(abs(v-x)<=epsilon for x in measurements)


def _number_check(text,data,question):
    """Require every quoted measurement to be a rounded value actually returned."""
    numbers=list(_numbers(data))
    values=[abs(n) for n in numbers]
    cleaned=re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))","",text.replace("**","").replace("−","-"))
    cleaned=DATE.sub(" ",cleaned)
    for match in NUMBER.finditer(cleaned):
        raw,unit=match.groups()
        if not unit and "." not in raw:
            continue
        if not unit and raw in question:
            continue
        if raw in question and unit and raw+unit in question:
            continue
        if unit=="点" and cleaned[match.end():].startswith(("钟","半","前","后")):
            continue
        digits=len(raw.partition(".")[2])
        x=abs(float(raw))
        if unit=="万亿元":
            x*=10000
            digits-=4
        if unit in ("组","个交易日","天"):
            if raw in question:
                continue
        if not _fits(x,values,digits):
            return False
    return True


def _sign_check(text,rows):
    amounts=[]
    for r in rows:
        if r.get("unit") not in ("亿元","亿港元"):
            continue
        stats=r.get("stats",{})
        if "net" in stats:
            for part in r.get("segments",{}).values():
                if isinstance(part,dict):
                    amounts.extend([part["net"],part["mean"],*(part[k][1] for k in ("first","last","min","max"))])
            amounts.extend(stats[k] for k in ("net","last5","excluding_peak","mean","median","positive_net","negative_net") if k in stats)
            amounts.extend(stats[k][1] for k in ("first","last","min","max","largest_abs") if k in stats)
        elif r.get("op"):
            amounts.extend(_numbers(r["result"]))
    if not amounts:
        return True
    for direction,raw in re.findall(r"净流(入|出)\s*(?:约|共|为|合计|达)?\s*([+−-]?\d+(?:\.\d+)?)\s*亿",text.replace(",","").replace("**","")):
        x=float(raw.replace("−","-"))
        digits=len(raw.partition(".")[2])
        if direction=="出" and x<0:
            return False
        v=x if direction=="入" else -x
        if v and not _fits(v,amounts,digits) and _fits(-v,amounts,digits):
            return False
    return True


def _range_issue(box,q):
    duration=windows.find_window(q)
    if not duration or not box.handles or len(windows.DURATION.findall(q))>1:
        return False
    if windows.find_window(q[duration.end():]) or re.search("另|对照|上一个|前一个|此前|前后|相比|前半|后半|年同期|分别比较|过去同期",q):
        return False
    for s in box.handles.values():
        if s.metric=="south":
            continue
        try:
            target=windows.window(duration[0],box.store.now,s.venue,live=s.target.kind=="flow")
        except (ValueError,OverflowError):
            return False
        if target.dates!=s.interval.dates:
            return True
    return False


def problems(box,packet,text,cited):
    q=normalized(packet["question"])
    issues=[]
    if cited-set(i["ref"] for i in box.sources):
        issues.append("引用编号无效，只能引用工具实际返回的 ref")
    if not cited and box.sources and not re.search("请问|请指明|请确认|需要确认|请补充|没有找到|未找到",text):
        issues.append("补上每项数据的真实引用 [ref]")
    if not box.results:
        if (not BASIC.search(q) and not box.calls and (METRICS.search(q) or WINDOWS.search(q))) or (
                re.search(r"\d(?:\.\d+)?\s*(?:亿|%|倍|点|元|港元)",text) and not BASIC.search(q)):
            issues.append("先查真实公开数据。查不到就说明具体限制，不可凭记忆报数")
        return issues
    if (not box.handles and windows.find_window(q) and METRICS.search(q) and STATS.search(q) and
            not BASIC.search(q) and not re.search("披露|快讯|公告|研报|持仓",q)):
        issues.append("多日问题必须先尝试 read_series，不能仅查一天")
    if not box.handles:
        return issues
    if _range_issue(box,q):
        issues.append("按问题原始区间重新取数，近一个月不能自行改为20日或单日")
    if not box.cards and all("series" in r or "op" in r for r in box.results):
        if not _number_check(text,box.results,q) or not _sign_check(text,box.results):
            issues.append("金额、百分数或正负有未核实之处，按工具返回的数值与方向核实，勿自行推算")
    if re.search("相关系数|相关性|相关度|正相关|负相关",q) and not any(
            "pearson_r" in r["result"] for r in box.ops) and not re.search("无法|不宜|不足|不够|缺|没有",text):
        issues.append("用 correlation 或 by_sign 取得实际相关系数")
    if WITHOUT.search(q) and not any(r["op"]=="exclude" for r in box.ops):
        if not (re.search("最大|最多|峰值|极端",q) and not re.search(r"(?:前|最高|最大|最多)?[两二三四五六七八九十2-9](?:个交易日|天|日)|前\d+名",q)
                and any("excluding_peak" in r.get("stats",{}) for r in box.results)):
            issues.append("剔除后须调用 calculate 的 exclude 运算核实剩余样本")
    if NEXT.search(q) and not any(r.get("settings",{}).get("lag")==1 for r in box.ops) and not BASIC.search(q):
        issues.append("分析次日要用 lag=1 对齐下一交易日，无次日的样本不参与")
    if any(r.get("missing_count") and r.get("ref") in cited for r in box.results) and not MISSING.search(text):
        issues.append("补充实际样本数及应有数，缺失时只能写已观测样本")
    if any(r.get("estimated_count") and r.get("ref") in cited for r in box.results) and not re.search("估算|估计|推算|估测|推估",text):
        issues.append("注明样本中含有估算值")
    if any(r.get("last_time") and r.get("ref") in cited for r in box.results) and not re.search("盘中|截至|实时|分时|[0-9]{1,2}:[0-9]{2}",text):
        issues.append("标出最新盘中时间，不能视作收盘")
    return issues


def fmt(v):
    return f"{v:,.2f}"


def net(v,unit):
    return ("净流入 " if v>0 else "净流出 " if v<0 else "净额 ")+fmt(abs(v))+unit


def _summary(box,r):
    s=box.handles[r["series"]]
    stats=r["stats"]
    n=stats["n"]
    unit=s.unit
    days=f"{n}/{r['expected']} 个交易日" if r.get("missing_count") else f"{n} 个交易日" if s.daily else f"{n} 期披露"
    limits=f"{r['actual'][0]} 至 {r['actual'][1]}，{days}"
    if s.estimates:
        limits+=f"，含 {len(s.estimates)} 个估算值"
    if s.live:
        limits+="，截至 "+s.live
    note="已知小计" if r.get("missing_count") else "累计"
    label=s.target.name+" "+s.title
    if "net" in stats:
        label=label.removesuffix("净流入")
        info=note+net(stats["net"],unit)
        if n>1:
            info+="，日均"+net(stats["mean"],unit)+f"。净流入 {stats['positive']} 天，净流出 {stats['negative']} 天"
    else:
        info="最新 "+fmt(stats["last"][1])+unit
        if n>1:
            info+="，均值 "+fmt(stats["mean"])+unit
            if "max_drawdown_pct" in stats:
                info+=f"。区间最大回撤 {fmt(stats['max_drawdown_pct'])}%（{stats['peak_day']} 至 {stats['trough_day']}）"
            elif "percentile_method" in r:
                info+=f"，最新值位于样本的 {fmt(stats['percentile_le'])}% 分位"
            elif "sum" in stats:
                info+="，"+note+" "+fmt(stats["sum"])+unit
    return f"{label}（{limits}）{info}。[{r['ref']}]"


def _calculation(box,r):
    x=r["result"]
    op=r["op"]
    a=box.handles[r["a"]]
    b=box.handles.get(r.get("b"))
    unit=a.unit
    cite="".join(f"[{i}]" for i in r["refs"])
    parts=[]
    if op=="exclude":
        kept=x["remaining"]
        detail="、".join(d+"（"+fmt(v)+unit+"）" for d,v in x["removed"][:5])
        qualifier="等" if len(x["removed"])>5 else ""
        parts.append(f"剔除 {detail}{qualifier}后，剩余 {kept['count']} 天")
        if "sum" in kept:
            parts.append(net(kept["sum"],unit) if a.target.kind=="flow" else "合计 "+fmt(kept["sum"])+unit)
        parts.append("均值 "+fmt(kept["mean"])+unit)
    elif op in ("by_sign","correlation","filtered"):
        lag=x["lag"]
        at="当日" if not lag else "次日" if lag==1 else f"第 {lag} 个交易日后"
        parts.append(f"{a.title}与{b.target.name}{at}{b.title.removeprefix('日')}匹配 {x['matched']} 组")
        if "pearson_r" in x:
            parts.append("相关系数 "+f"{x['pearson_r']:.3f}")
        for k,txt in (("when_A_positive","净流入日" if a.target.kind=="flow" else "正值日"),
                      ("when_A_negative","净流出日" if a.target.kind=="flow" else "负值日"),("right","条件命中")):
            if k in x and x[k]["count"]:
                stats=x[k]
                line=f"{txt} {stats['count']} 天，{at}均值 {fmt(stats['mean'])}{b.unit}"
                if "up_pct" in stats:
                    line+=f"，上涨 {stats['up_count']} 天（{fmt(stats['up_pct'])}%）"
                parts.append(line)
    elif "selected" in x:
        parts.extend(d+" "+fmt(v)+unit for d,v in x["selected"][:20])
    elif op=="group":
        parts.extend(row["group"]+(" 合计 "+fmt(row["sum"]) if "sum" in row else " 均值 "+fmt(row["mean"]))+unit for row in x["groups"][-12:])
    elif op=="rolling":
        parts.append(f"{x['periods']} 期滚动"+("合计" if x["basis"]=="sum" else "均值"))
        parts.extend(word+" "+fmt(x[k][1])+unit+"（截至 "+x[k][0]+"）" for k,word in (("min","最低"),("max","最高"),("last","最新")))
    if parts:
        return "，".join(parts)+"。"+cite
    return ""




DETAIL_ALLOWED=re.compile(r"意义|说明|认定|启示|如何看|适合|意味着|怎么看|原因|解读|理解|估值水平|合理|便宜|贵不贵|分析|为什么|相关|背离|连续|未来|展望|政策|资讯|研报|新闻|公告|影响|可能|预测|计算方法|定义|原理|如果|公式|复核|图表|表格|按月|逐日|不同周期|最近几次|最[近多]的|去掉|剔除|分段|回升|修复|恢复|多久|几点|耗时|前[两二三四五六七八九十\d]名|列出|列举")
PERCENTILE_KEYS={"pe","pe_ttm","pb","dv_ttm","dividend_yield","holding_yield","holding_pe"}


def simple_scope(box,packet):
    """Recognize finished summary operations, never partial multi-asset requests."""
    q=normalized(packet["question"])
    if (not box.handles or box.errors or box.cards or DETAIL_ALLOWED.search(q) or _range_issue(box,q)
            or any(r.get("kind") for r in box.results)
            or not windows.find_window(q) or len(windows.DURATION.findall(q))>1
            or re.search(r"日均|中位|平均|波动率|换手|排名|排序|融资|增长|相比去年|同比|涨跌幅|区间收益|涨幅|收复|回本|涨了|年化收益|成交额|回报|几次|变动|比较近|翻倍",q)):
        return
    values=list(box.handles.values())
    if any(s.estimates for s in values) and re.search("仅官方|只.*官方|不含估|不[要用]估|剔除估",q):
        return
    if len(values)==1 and re.search("和|与|、|对比|相比|比起|分别|两个|区别|比较|对照|跟.{1,12}比",q):
        return
    if len(values)>1 and (len({s.interval.dates for s in values})!=1 or
                          len({s.metric for s in values})!=1):
        return
    if re.search("最大回撤|回撤最大",q) and all(
            s.metric in ("close","unit_nav","accum_nav") and not s.missing()
            and "max_drawdown_pct" in box.readings[id(s)]["stats"] for s in values):
        return "drawdown"
    if (len(values)==1 and "分位" in q and values[0].metric in PERCENTILE_KEYS
            and not re.search("分位数|[0-9]+%?分位|历史最高|历史最低|区间高低|最低|最高|每月|每年",q)):
        return "percentile"


def result_text(box,mode):
    lines=[]
    for key,s in box.handles.items():
        row=box.readings[id(s)]
        stats=row["stats"]
        name=s.target.name
        cite=f"[{box.refs[key]}]"
        if mode=="drawdown":
            value=stats["max_drawdown_pct"]
            if not value:
                lines.append(f"{name}区间内没有回撤。{cite}")
                continue
            peak,low=stats["peak_day"],stats["trough_day"]
            precision=2 if s.unit=="点" else 4
            lines.append(f"{name}最大回撤 **{abs(value):.2f}%**，从 {peak} 的 {s.data[peak]:,.{precision}f}{s.unit}"
                         f"降至 {low} 的 {s.data[low]:,.{precision}f}{s.unit}。{cite}")
        elif mode=="percentile":
            day,v=stats["last"]
            coverage=(f"{row['observed']}/{row['expected']} 个交易日" if s.missing() else
                      f"{row['observed']} 个交易日" if s.daily else f"{row['observed']} 期披露")
            approx=f"，其中 {len(s.estimates)} 个为估算值" if s.estimates else "，未计入估算值"
            basis=s.basis
            badge="（估算）" if day in s.estimates else ""
            lines.append(f"{name} {day} 的{s.title}为 **{v:.2f}{s.unit}**{badge}，处于样本的 **{stats['percentile_le']:.1f}% 分位**。{cite}")
            lines.append(f"{s.interval.start} 至 {s.interval.end}，有效样本为 {coverage}{approx}。分位按不高于最新值的样本占比计算。")
            lines.append(basis+"。")
    if mode=="drawdown":
        first=next(iter(box.handles.values()))
        price="未复权收盘价" if any("未复权" in s.basis for s in box.handles.values()) else "收盘价" if first.metric=="close" else first.title
        lines.append(f"{first.interval.start} 至 {first.interval.end}，按区间内 {len(first.data)} 个交易日的{price}计算。")
    return "\n".join(lines)


def direct_statistics(box,packet):
    """Render only exact descriptive requests. Leave interpretation to the writer."""
    q=normalized(packet["question"])
    if not box.ops or re.search(r"怎么理解|说明什么|分析|解读|意义|能否说明|如何看|推断|启示|为什么|展望|是不是|建议|解释|验证|逻辑|原因|解答|论证|稳健|显著|风险|频率|概率分布|怎么计算|举例|写成|表格|公式|对照组|标准差|回撤|累计收益|周度|中位|差值|方差|斜率|多少倍|差多少|高多少|比较一下|列出|逐日",q):
        return
    op=box.ops[-1]
    a=box.handles[op["a"]]
    r=op["result"]
    if a.target.kind!="flow":
        return
    refs="".join(f"[{i}]" for i in op["refs"])
    title=a.target.name+a.title.removesuffix("净流入")
    dates=f"{a.interval.start} 至 {a.interval.end}"
    cutoff="，截至 "+a.live if a.live else ""
    if op["op"]=="exclude":
        if (not WITHOUT.search(q) or len(r["removed"])>6 or
                re.search("明细|占比|其他|最大流出|剔除后.{0,6}最高|最差|各日|最弱|一半|每周|连续|具体表现",q)):
            return
        before=r["before"]
        kept=r["remaining"]
        if "sum" not in kept or len(a.data)!=before["count"]:
            return
        removed="、".join(d+"（"+net(v,a.unit)+"）" for d,v in r["removed"])
        coverage=f"仅覆盖 {len(a.data)}/{len(a.interval.dates)} 个交易日，以下是已知小计。" if a.missing() else ""
        movement="从"+net(before["sum"],a.unit)+"转为"+net(kept["sum"],a.unit) if before["sum"]*kept["sum"]<0 else net(kept["sum"],a.unit)
        return (f"{coverage}剔除后，{title}**{movement}**。剩余 {kept['count']} 个交易日，日均{net(kept['mean'],a.unit)}。{refs}\n\n"
                f"{dates}{cutoff}，剔除 {removed}。")
    if op["op"]!="by_sign" or not (NEXT.search(q) or re.search("分组|净流入|净流出|正负|上涨|相关|比例|平均|概率",q)):
        return
    b=box.handles[op["b"]]
    if (b.metric!="change_pct" or a.interval.dates!=b.interval.dates or r["lag"] not in (0,1)
            or a.missing() or b.missing() or a.live or b.live or "pearson_r" not in r):
        return
    if any(not r[k]["count"] for k in ("when_A_positive","when_A_negative")):
        return
    time="次一交易日" if r["lag"] else "当日"
    lines=[]
    if r.get("same_day_reference") and r["lag"]:
        before=r["same_day_reference"]["pearson_r"]
        lead=f"**{time}的相关系数为 {r['pearson_r']:.3f}**，同日为 {before:.3f}。"
    else:
        lead=f"**{time}的相关系数为 {r['pearson_r']:.3f}**。"
    for key,label in (("when_A_positive","净流入"),("when_A_negative","净流出"),("when_A_zero","净额持平")):
        v=r[key]
        if not v["count"]:
            continue
        lines.append(f"{label}的 {v['count']} 天，{b.target.name}{time}平均涨跌幅 {v['mean']:+.2f}%，"
                     f"上涨 {v['up_count']} 天（{v['up_pct']:.1f}%）。")
    tail=f"{dates}，{title}净额与{b.target.name}涨跌幅共 {r['matched']} 组。"
    if r["lag"]:
        tail+=f"{max(a.data)[5:]} 尚无下一交易日表现，未计入。"
    return lead+refs+"\n"+"\n".join(lines)+"\n\n"+tail


def partial(box,packet):
    rows=[r for r in box.results if r.get("series")]
    if rows:
        relevant={i for r in box.ops[-3:] for i in r["refs"]}
        chosen=[r for r in rows if r["ref"] in relevant] or rows[:3]
        pairs={(v.get("a"),v.get("b"),v.get("settings",{}).get("lag",0)) for v in box.ops if v["op"]=="by_sign"}
        ops=[v for v in box.ops if not (v["op"]=="correlation" and (v["a"],v.get("b"),v.get("settings",{}).get("lag",0)) in pairs)]
        sections=[_calculation(box,r) for r in ops[-3:]]
        if pairs and any(sections) and all(not r.get("missing_count") and not r.get("estimated_count") for r in chosen):
            start,end=chosen[0]["requested"]
            sections.insert(0,start+" 至 "+end)
        else:
            sections.extend(_summary(box,r) for r in chosen[:4])
        answer="\n\n".join(v for v in sections if v)
        return {"answer":answer[:2380]}
    for hit in reversed(box.cache.values()):
        if options:=hit.get("choices"):
            return {"answer":"请确认所指的标的。站内匹配到"+"、".join(v["name"]+"（"+v["code"]+"）" for v in options[:5])+"。"}
    if box.cards:
        lines=[]
        for ref,cards in box.cards.items():
            lines.extend(f"{c.get('date','')} {c['title']} [{ref}]" for c in cards[:1] if c.get("title"))
        if lines:
            return {"answer":"目前可核对的原文有\n\n"+"\n\n".join(lines[:4])}
    if getattr(box,"errors",None):
        return {"answer":box.errors[-1].rstrip("。")+"。"}
    return {"answer":"暂未查到足以回答这个问题的站内数据。请提供标的名称、代码或想比较的时间范围。"}
