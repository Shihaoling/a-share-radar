"""Read the published ownership cards. No external fetch, account lookup, or model-supplied URL."""
import re
from research_assistant_skills import normalized
import research_visuals as visuals
from research_series import Series,Target
from research_windows import Range

ALIAS = {"399300.SZ":"000300.SH", "399905.SZ":"000905.SH"}
SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,15}(?:\.[A-Za-z0-9]{1,7}){0,2}$")
OWNER = re.compile(r"(?:前(?:三|3)(?:位|名|个)?(?:大)?|第[一二三123]|大|主要|重要)股东|股东(?:变动|名单|持股|动向|增持|减持)")
TRACKER = re.compile(r"etf.{0,8}(?:份额|申赎|资金|动向|净流|净额)|(?:基金|社保|养老|公募).{0,8}(?:持仓|持股|动向|覆盖|增持|减持)")
SKIP = re.compile(r"(?:20\d{2}年|20\d\d[-/]\d|[一二三四五六七八九十\d]+(?:年|个月|个交易日|天|周)|今天|今日|今年|昨天|昨日|本周|上周|本月|上月|去年|财报分析|利好|利空|为什么|原因|概念|定义|如何计算|什么意思|意味着什么|公告原文|哪些股票|重叠|相同|对比|比较|市盈率|股息率|估值|主力资金|投资建议|预测|能买吗|会涨|卖出吗)")


def reading(store, kind, code):
    if not isinstance(code,str) or kind not in ("index","stock") or not SYMBOL.fullmatch(code):
        return {}
    code = ALIAS.get(code,code) if kind=="index" else code
    p = store.load(store.out/"ownership"/kind,code+".json")
    return p if p.get("code")==code and p.get("schema")==1 and p.get("kind")==kind else {}


def compact(store, kind, code):
    p = reading(store,kind,code)
    if kind=="stock" and p.get("holders"):
        return {"period":p["period"],"published":p.get("notice"),"prior":p.get("previous"),
                "basis":"仅列名册前三名。名义账户不归为单一投资人。仅 trade 可称买卖，区间不拆至单日，estimated 为均价估算金额，currency=HKD 为港元，其他为人民币元。",
                "holders":[{k:x.get(k) for k in ("name","rank","shares","pct","delta","nominee")} for x in p["holders"]],
                "events":[{k:x.get(k) for k in ("name","start","end","notice","filed","change","kind","daily","estimated","currency")}
                          for x in p.get("events",())[:5]]}
    if kind=="index" and p:
        info=dict(p.get("institutions") or {})
        if info:
            info["positions"]=[{k:r.get(k) for k in ("code","name","holder","group","shares","delta")}
                               for r in info.get("positions",())[:8]]
        return {"basis":"境内 ETF 份额变化按单位净值估算申赎净额，元。公募、社保及养老仅统计成分股披露持仓覆盖。",
                "daily":p.get("daily",[])[:2],"quarter":p.get("quarter"),"institutions":info}
    return {}


def target(store, q, context):
    explicit = re.findall(r"(?<![a-z0-9])(?:\d{5,6}\.(?:sh|sz|bj|hk|csi)|\d{5,6}|hkah|hktech|hsi|dji|ixic|spx)(?![a-z0-9])",q)
    path = store.out/"ownership"
    catalog = store.load(path,"catalog.json")
    candidates = set()
    if len(explicit)>1:
        return None
    if explicit and re.fullmatch(r"\d{5,6}\.(?:sz|sh|bj|hk)",explicit[0]):
        code = explicit[0].upper()
        return ("index" if any(r[0]==ALIAS.get(code,code) for r in catalog.get("indices",())) else "stock", code)
    labels = {"中证a50":"930050.CSI","沪深300":"000300.SH","恒生科技":"HKTECH","恒生指数":"HSI","上证指数":"000001.SH"}
    for code,name,*_ in catalog.get("indices",()):
        if explicit and explicit[0] in (code.lower(),code.split(".")[0].lower()):
            candidates.add(("index",code))
        elif not explicit and len(normalized(name))>=4 and normalized(name) in q:
            labels[normalized(name)] = code
    if not explicit:
        matches=[s for s in labels if s in q and (not s[-1].isdigit() or re.search(re.escape(s)+r"(?!\d)",q))]
        candidates.update(("index",labels[k]) for k in matches if not any(k!=other and k in other for other in matches))
    if not candidates or (explicit and explicit[0].isdigit()):
        stocks = store.load(store.out/"equities","catalog.json")
        for region in ("CN","HK"):
            for code,name,*_ in stocks.get(region,()):
                if explicit and explicit[0]==code.split(".")[0]:
                    candidates.add(("stock",code))
                if not explicit and len(normalized(name))>=3 and normalized(name) in q:
                    candidates.add(("stock",code))
    if candidates or explicit:
        return next(iter(candidates)) if len(candidates)==1 else None
    here = context.get("subjects") or []
    if (len(here)==1 and context.get("page")=="asset" and
            (re.search("这家|这只|这个|该股|该公司|本页|当前|这里",q) or
             re.match(r"(?:请|帮我|分析|看看|一下|近期|最近|目前|的|解读)*(?:前三|前3|第[一二三123]|主要股东|大股东|股东|etf|社保|基金动向)",q))):
        return here[0].get("type"),here[0].get("code")
    return None


def amount(x, unit):
    if x is None:
        return "暂不可用"
    scale, suffix = (1e8,"亿") if abs(x)>=1e8 else (1e4,"万") if abs(x)>=1e4 else (1,"")
    return f"{x/scale:,.2f}".rstrip("0").rstrip(".")+suffix+unit


def shareholder(p, q):
    owners = p.get("holders",[])
    if not owners:
        return "暂无可核实的股东名册，无法判断前三名持股变化。[1]",[],None
    rank = re.search(r"第([一二三123])(?:大)?股东",q)
    if rank:
        n="一二三123".index(rank[1])%3+1
        owners = [h for h in owners if h["rank"]==n]
        if not owners:
            return f"{p['period']} 的可核实名册未单列第 {n} 名。[1]",[],p.get("period")
    names = {h["name"] for h in owners}
    events = [e for e in p.get("events",()) if e["name"] in names]
    head = p["name"]+" · "+p["period"]+(" 上市披露" if p.get("ipo") else " 股东名册")+" [1]"
    if p.get("previous"):
        head += f" · 较 {p['previous']}"
    if p.get("older_register"):
        head += "（名册已超过一年）"
    out, amounts = [head], []
    for h in owners:
        values = [f"{h['rank']}. {h['name']}"]
        if h.get("pct") is not None:
            values.append(f"{h['pct']:.4f}".rstrip("0").rstrip(".")+"%")
        values.append(amount(h["shares"],"股"))
        if h.get("nominee"):
            values.append("名义持股")
        if h.get("delta") is not None:
            n = h["delta"]
            values.append(("增加" if n>0 else "减少")+amount(abs(n),"股") if n else "持平")
            amounts.append([f"第 {h['rank']} 名",n/10000])
        else:
            values.append("缺可比期")
        out.append(" · ".join(values))
    if p.get("market")=="HK":
        out.append("港股权益可能沿控制链重复披露，比例不相加。")
    if "实时" in q:
        out.insert(0,"无法实时识别股东账户的成交，只能核对公开披露。")
    single=bool(re.search(r"单日|逐日|每天|每日",q))
    if single:
        events=[e for e in events if e.get("daily") and e.get("kind")=="trade"]
    buys=bool(re.search(r"增持|买入",q))
    sells=bool(re.search(r"减持|卖出",q))
    if buys!=sells:
        events=[e for e in events if e.get("kind")=="trade" and bool(e.get("change",0)>0)==buys]
    if events:
        e=events[0]
        when = e["end"] if e.get("daily") else (e["start"]+" 至 " if e.get("start") else "截至 ")+e["end"]
        event = {"trade":"买入" if (e.get("change") or 0)>0 else "卖出","rename":"涉及更名，未计作减持",
                 "transfer":"涉及转让或划转","rights":"披露好仓权益变动","capital":"涉及股本事项",
                 "reported":"披露股数变动，未确认买卖方式"}.get(e["kind"],"变动")
        if e.get("change") and e["kind"] in ("trade","rights","reported","transfer"):
            n=e["change"]
            event+=(" " if e["kind"]=="trade" else "，股数"+("增加" if n>0 else "减少"))+amount(abs(n),"股")
        if e.get("estimated"):
            event+="，按均价估算约 "+amount(e["estimated"],"港元" if e.get("currency")=="HKD" else "元")
        if e.get("filed"):
            event+="（"+e["filed"]+" 申报）"
        if e.get("notice"):
            event+="（"+e["notice"]+" 披露）"
        out.append(f"{when}，{e['name']}{event}。[1]")
    else:
        subject=("单日" if single else "")+("买入记录" if buys else "卖出记录") if buys!=sells else (
            "单日买卖记录" if single else "具名变动披露")
        out.append("近 120 天未匹配到"+subject+"，不能据此断定没有交易。")
    charts=[]
    if p.get("previous") and amounts:
        # Preserve small changes while keeping large values readable in the narrow assistant panel.
        nonzero = [abs(n) for _,n in amounts if n]
        unit = "万股"
        if nonzero and min(nonzero)>=100 and max(nonzero)>=10000:
            unit = "亿股"
            amounts = [[label,value/10000] for label,value in amounts]
        elif nonzero and max(nonzero)<1:
            unit = "股"
            amounts = [[label,round(value*10000)] for label,value in amounts]
        charts.append(dict(name=p["name"],metric="期末股数变化",unit=unit,day=p["period"],amounts=amounts,ref=1,
                           basis="与 "+p["previous"]+" 同名股东比较。期末持股差额不能直接等同交易量。"))
    return "\n\n".join(out),charts,p["period"]


def benchmark(p, q):
    rows,info=p.get("daily") or [],p.get("institutions") or {}
    out,charts=[],[]
    if "股东" in q:
        out.append("指数没有公司股东名册，可查跟踪基金与成分股的机构持仓。")
    if rows:
        latest=rows[0]
        out.append(f"{p['name']} · {latest['date']}，{latest['compared']} 只可比 ETF 份额合计变化 "+
                   amount(latest["shares"],"份")+"，估算申赎净额 "+amount(latest["estimated"],"元")+
                   f"（当日净值覆盖 {latest['priced']} 只）。[1]")
        values={r["date"]:r["estimated"]/1e8 for r in rows if r.get("estimated") is not None}
        if len(values)>1:
            interval=Range(min(values),max(values),tuple(sorted(values)),"每日申赎")
            s=Series(Target("flow",p["code"],p["name"]),"etf_creation","估算 ETF 净额","亿元",
                     interval,values,"按每只 ETF 当日份额变化与单位净值估算，非成分股成交额。")
            charts.append(visuals.chart(s,1))
    else:
        out.append(p["name"]+" 暂无可比的境内 ETF 份额。[1]")
    if info:
        pairs=[f"{title} {info[key]['stocks']} 家" for key,title in
               (("fund","公募"),("social","社保"),("pension","养老")) if key in info]
        out.append(f"{info['period']}，{info['size']} 家成分公司中披露持仓覆盖"+"、".join(pairs)+"。[1]")
        which="pension" if "养老" in q and "社保" not in q else "social"
        group=info.get(which,{})
        title="养老" if which=="pension" else "社保"
        if group.get("prior") and group["up"]+group["down"]+group["flat"]:
            out.append(f"{title}同口径组合与股票配对较 {group['prior']} 增加 {group['up']} 组、减少 {group['down']} 组、持平 {group['flat']} 组。")
        if title in q and "etf" not in q:
            details=[]
            for item in info.get("positions",()):
                d=item.get("delta")
                if item["group"]!=which or ("增持" in q and (d or 0)<=0) or ("减持" in q and (d or 0)>=0):
                    continue
                change=("，较上期"+amount(d,"股") if d<0 else "，较上期+"+amount(d,"股") if d>0 else "，持平") if d is not None else ""
                details.append(f"{item['name']} · {item['holder']} · "+amount(item["shares"],"股")+change)
            if details:
                out.append("\n\n".join(details[:4])+"。[1]")
    return "\n\n".join(out),charts,rows[0]["date"] if rows else info.get("period")


def answer(store, question, context):
    q=normalized(question)
    if not (OWNER.search(q) or TRACKER.search(q)) or SKIP.search(q) or not hasattr(store,"out"):
        return None
    item=target(store,q,context)
    if not item:
        return None
    kind, code = item
    p=reading(store,kind,code)
    if not p or (kind=="stock" and not OWNER.search(q)):
        return None
    if kind=="stock":
        text,charts,day=shareholder(p,q)
        label,href="大股东动向","/asset/?type=stock&code="+p["code"]+"#ownership"
    else:
        text,charts,day=benchmark(p,q)
        label,href="基金与机构动向","/?benchmark="+p["code"]+"#indices"
    ref={"ref":1,"label":p["name"]+" · "+label,"date":day or "","href":href,
         "count":len(p.get("holders",p.get("daily",())))}
    return text,[ref],{"charts":charts} if charts else {},label
