"""Resolve selected overview controls against read-only, dated publications."""
from calendar import monthrange
from datetime import date
from decimal import Decimal
import re

from pipeline.calendar import previous_trading_day
from global_indices import INDICES, SESSIONS
from benchmark_comparison import NAMES, ALIASES
from market_pulse import daily_value, observed_history
from research_assistant_skills import number, clock
from research_metric_catalog import panel_selection
from index_turnover import unverified


TENORS = ("1年","3年","5年","7年","10年","30年")
DIRECT = re.compile(r"(?:这个|这项|图中|当前|这里|图上|这张图|上面|所选|选中|这一天|这天|当天|该日|页面上)"
                    r"(?:的)?(?:这个|那个|所选|选中)?(?:的)?(?:指标|选项|数字|值|利差|涨跌|图表|曲线|国债)?"
                    r"(?:的)?(?:数值和口径|口径|定义|收益率|数据|读数|数值|指标值|分位数?|区间分位|历史分位|计算公式|含义)?"
                    r"(?:是?多少|是多少倍|相差多少|是什么(?:意思)?|为多少|是?怎么(?:计算|算|得来)的?|如何计算|"
                    r"为什么(?:没(?:有)?数据|没更新|是空的|不可用|暂不可用)|为何(?:缺失|缺报))")
FIELD = re.compile(r"(?P<prefix>图中|这个指数|所选指数|当前指数|这个|这天|当日|当前|目前|该指数)?的?"
                   r"(?P<field>市盈率|pe|股息率|成交量|成交额|总市值|融资余额占总市值|融资余额|"
                   r"市盈率和股息率|股息率和市盈率|股债利差|融资余额日增减|上涨家数占比|国债收益率|收益率)"
                   r"(?:的)?(?:分别)?(?:是?多少(?:倍)?|呢|为多少|怎么(?:计算|算)的?|是多少|是什么|为什么没有数据)")
INDEX = {"市盈率":"pe","pe":"pe","股息率":"dividend","成交额":"amount","成交量":"volume",
         "总市值":"market_cap","融资余额":"financing_balance","融资余额占总市值":"financing_pct"}
GLANCE = {"市盈率":"pe_ttm","pe":"pe_ttm","成交额":"trading_amount","上涨家数占比":"advancing_pct",
          "股债利差":"spread","融资余额日增减":"margin_change"}
METRICS = {"pe":("pe_ttm","pe"),"dividend":("disclosed_yield","weighted_dv_ttm","dv_ttm","sample_dv_ttm","partial_dv_ttm"),
           "amount":(),"volume":(),"market_cap":("market_cap",),"financing_balance":(),"financing_pct":()}

INDEX_NAMES = {**ALIASES, "恒指":"HSI", "恒生科技":"HKTECH", "恒生":"HSI", "标普500":"SPX",
               "道指":"DJI", "道琼斯":"DJI", "纳指":"IXIC", "纳斯达克综合":"IXIC",
               **{v[0].replace(" ","").lower():k for k,v in INDICES.items()},
               **{k.lower(): k for k in (*NAMES, *INDICES)}}
POINTERS = ("当前指数","这个指数","该指数","所选指数","选中指数","图中指数","图中的指数")
FIELD_LIST = re.compile(r"(?P<subject>" + "|".join(re.escape(s) for s in sorted(
        (*INDEX_NAMES,*POINTERS,"图中","这天","当日","这一天"),key=len,reverse=True)) +
        r")?(?:的|,)?(?:最新|当前|最近一个交易日)?(?:的)?(?P<terms>[^?。]{2,48}?)"
        r"(?:分别|各自|各)?(?:是|为)?(?:多少(?:元|股|倍)?|呢)?")


def index_readings(q, context):
    """Only pure field lists. Explanations, predictions and other assets continue to their usual routes."""
    hit = FIELD_LIST.fullmatch(q)
    if not hit:
        return None
    parts = re.split(r"和|与|以及|及|、|,|/",hit["terms"])
    if not 1 <= len(parts) <= 6 or any(term not in INDEX for term in parts):
        return None
    fields = list(dict.fromkeys(INDEX[term] for term in parts))
    subject = hit["subject"]
    explicit = INDEX_NAMES.get(subject)
    if explicit:
        # Do not override an open fund whose short name is the same as an index.
        if context.get("page") != "overview" and "指数" not in subject:
            return None
        # Valuation lookups also search explicitly identified tracking benchmarks in
        # the fund catalogue. Keep that path for names/codes outside the native panel.
        if (set(fields) <= {"pe","dividend"} and explicit in NAMES
                and subject not in ("上证指数","上证综指","深证成指","创业板指","科创50")):
            return None
        return {"view":"index","code":explicit,"fields":fields,"explain":True,"rank":False}
    subjects = context.get("subjects") or []
    indices = [item["code"] for item in subjects if item["type"]=="index"]
    if len(indices)!=1 or indices[0] not in NAMES and indices[0] not in INDICES:
        return None
    selected = panel_selection(context.get("reading"), subjects) or {}
    if subject not in POINTERS:
        if (selected.get("view")!="index" or len(fields)<2 or context.get("comparison")
                or context.get("page")!="overview"):
            return None
    elif context.get("page") not in ("overview","index","asset") or context.get("comparison"):
        return None
    answer = {"view":"index","code":indices[0],"fields":fields,"explain":True,"rank":False}
    if subject in ("图中","这天","当日","这一天","图中指数","图中的指数"):
        if selected.get("view")!="index" or not selected.get("day"):
            return None
        answer["day"] = selected["day"]
    elif len(fields)==1 and selected.get("view")=="index" and selected.get("key")==fields[0] and selected.get("day"):
        if "最新" not in q and "当前" not in q and "最近" not in q:
            answer["day"]=selected["day"]
    return answer


def request(q, context):
    if fields:=index_readings(q,context):
        return fields
    if context.get("page")!="overview" or context.get("comparison"):
        return None
    group=re.fullmatch(r"(美股|港股)(?:主要|三大)?(?:指数)?(?:的)?(股息率|市盈率|pe)(?:怎么样|如何|是?多少|分别是?多少)?",q)
    if group:
        return {"view":"regional","region":group[1],"key":INDEX[group[2]]}
    subjects = context.get("subjects") or []
    picked = panel_selection(context.get("reading"),subjects)
    if not picked:
        return None
    view, key = picked["view"], picked["key"]
    code = next((item["code"] for item in subjects if item["type"]=="index"),None)
    if view=="index" and code not in NAMES and code not in INDICES:
        return None
    fields = [key]
    if match:=FIELD.fullmatch(q):
        field = match["field"]
        if view=="index":
            fields=[INDEX[k] for k in field.split("和") if k in INDEX]
            if not fields:
                return None
            # Without a date pointer use each requested field's actual publication day.
            if match["prefix"] not in ("图中","当日","这天") and (fields!=[key] or match["prefix"] in ("目前","当前")):
                picked.pop("day",None)
        elif view=="glance" and (GLANCE.get(field)!=key or "指数" in q):
            return None
        elif view=="bond" and (field not in ("国债收益率","收益率") or "指数" in q):
            return None
    elif not DIRECT.fullmatch(q):
        return None
    if ("收益率" in q and view!="bond") or ("利差" in q and key!="spread"):
        return None
    return {**picked,"code":code,"fields":fields,"rank":"分位" in q,
            "explain":any(x in q for x in ("算","口径","公式","含义","什么意思","得来","定义"))}


def day_ok(day, end):
    try:
        return bool(isinstance(day,str) and "1990-01-01"<=day<=end and date.fromisoformat(day).isoformat()==day)
    except ValueError:
        return False


def cited(text, name, day, href="/#overview"):
    return text+" [1]",[{"ref":1,"label":name,"date":day,"count":1,"href":href}]


def observations(rows, end):
    """Do not choose arbitrarily between repeated dates."""
    unique={}
    for row in rows if isinstance(rows,list) else []:
        if isinstance(row,dict) and day_ok(day:=row.get("date"),end):
            unique[day]=row if day not in unique else {}
    return unique


def _years_ago(day, years):
    dt=date.fromisoformat(day)
    year=dt.year-years
    return dt.replace(year=year,day=min(dt.day,monthrange(year,dt.month)[1])).isoformat()


def bond_rates(store, end, at):
    packet=store.load(store.out,"china-bond-yields.json")
    if packet.get("source")!="chinabond" or packet.get("tenors")!=list(TENORS) or not isinstance(packet.get("years"),dict):
        return {}
    if not day_ok(packet.get("as_of"),end):
        return {}
    rates={}
    for year,rows in packet["years"].items():
        for day,row in observations(rows,packet["as_of"]).items():
            cells=row.get("rates")
            if day[:4]==year and isinstance(cells,list) and len(cells)==len(TENORS) and number(cells[at]):
                rates[day]=Decimal(str(cells[at]))
    return rates


def etf_answer(store, day, options):
    packet=store.load(store.out,"etf-share-moves.json")
    start=packet.get("previous_date")
    if packet.get("as_of")!=day or not day_ok(start,day) or start>=day:
        return f"{day} · 当前公布的 ETF 份额对照表与所选日期不一致。",[]
    lines=[f"ETF 份额异动 · {start} 至 {day}"]
    for side,direction in (("increases","增加"),("decreases","减少")):
        rows=packet.get(side)
        if (not isinstance(rows,list) or not isinstance(packet.get("counts"),dict) or
                packet["counts"].get(side)!=len(rows)):
            return "当前份额异动数量无法与明细核对。",[]
        text=f"份额{direction} {len(rows)} 只"
        if rows:
            top=rows[0]
            if isinstance(top,dict) and all(number(top.get(k)) for k in ("previous_shares","current_shares","delta_shares")):
                delta=top["delta_shares"]
                if (abs(top["current_shares"]-top["previous_shares"]-delta)<0.5 and delta!=0 and
                        (delta>0)==(side=="increases") and isinstance(top.get("name"),str)):
                    text+=f"，首项为{top['name'][:48]}，{direction} {abs(delta)/1e8:.2f} 亿份"
        lines.append(text+"。")
    if options["explain"] and isinstance(packet.get("threshold"),dict):
        lines.append(str(packet["threshold"].get("description") or "")[:120])
    lines.append("按相邻两期的份额差统计，不能据此确定现金净流入或资金身份。")
    return cited("\n".join(lines),"ETF 份额异动",day)


def provisional(row, key):
    """The closing overlay is per field. Other readings may already be final."""
    sources=row.get("_snapshots")
    return bool(row.get("snapshot") or isinstance(sources,dict) and sources.get(key))


def valuation_rank(store, day, value, dates):
    """Match the overview's verified three-year PE signal, not a chart-window rank."""
    signals=store.load(store.out,"market-reading.json").get("signals")
    if not dates or not isinstance(signals,list):
        return None
    for signal in signals:
        if (not isinstance(signal,dict) or signal.get("id")!="valuation" or signal.get("date")!=day or
                not number(signal.get("pe_ttm")) or Decimal(str(signal["pe_ttm"]))!=value):
            continue
        sample=signal.get("history")
        if (not isinstance(sample,dict) or sample.get("through")!=day or
                not day_ok(sample.get("from"),day) or sample["from"]<min(dates)):
            return None
        total,valid,pct=(sample.get(k) for k in ("total_days","valid_days","percentile"))
        if (type(total) is int and total>=700 and type(valid) is int and
                .8*total<=valid<=min(total,len(dates)) and number(pct) and 0<=pct<=100):
            return f"自 {sample['from']} 至 {day}，{total} 个交易日中有 {valid} 个可比读数，近三年分位为 {pct:.1f}%。"
        return None


def glance_answer(store, day, options, end):
    from research_market_dates import FIELDS, quantity, unavailable
    key=options["key"]
    if key=="etf":
        return etf_answer(store,day,options)
    packet=store.load(store.out,"market-fundamentals.json")
    history=observations(observed_history(packet,store.load(store.out,"stock-quotes.json"),store.now),end)
    rates=bond_rates(store,end,4) if key=="spread" else {}
    def get(day, field):
        value=daily_value(history.get(day,{}),field)
        return Decimal(str(value)) if value is not None else None
    def prior(d):
        prev=previous_trading_day(date.fromisoformat(d))
        if prev:
            return prev.isoformat()
        # The early portion of the public chart predates the trading calendar.
        if d<"2026-01-01":
            return max((k for k in history if k<d),default=None)
    def value(d):
        row=history.get(d,{})
        if key=="margin_change":
            before,now=get(prior(d),"financing_balance"),get(d,"financing_balance")
            return now-before if None not in (before,now) else None
        if key=="spread":
            dividend=get(d,"dividend_yield")
            return (dividend-rates[d] if dividend is not None and d in rates and
                    "dividend_yield" not in (row.get("_snapshots") or {}) else None)
        return get(d,key)
    v=value(day)
    row=history.get(day,{})
    if v is None:
        reason=("相邻两个交易日的融资余额未同时披露。" if key=="margin_change" else
                "缺少同日全 A 股息率或 10 年期国债收益率。" if key=="spread" else unavailable(row,key,day,end))
        return f"{day} · {reason}",[]
    if key=="margin_change":
        prev=prior(day)
        direction="增加" if v>0 else "减少" if v<0 else "持平"
        text=f"{day} 融资余额较 {prev} {direction}"+(f" {abs(v)/10**8:,.2f} 亿元。" if v else "。")
        text+=f"\n两期沪深京合计为 {get(prev,'financing_balance')/10**12:.4f} 万亿元和 {get(day,'financing_balance')/10**12:.4f} 万亿元，按未取整余额相减。"
    elif key=="spread":
        text=(f"{day} 股息率与十年国债之差为 {v:.2f} 个百分点。\n"
              f"全 A 股息率 {get(day,'dividend_yield'):.4f}% 减去同日 10 年期国债收益率 {rates[day]:.4f}%。")
    else:
        name,unit=FIELDS[key]
        reading=f"{v/10**12:.3f} 万亿元" if key=="trading_amount" and abs(v)>=10**12 else quantity(v,unit)
        text=f"{day} {name} {reading}"
        if key=="advancing_pct" and all(type(row.get(x)) is int for x in ("up_count","down_count","flat_count")):
            text+=f"，{row['up_count']:,} 涨、{row['down_count']:,} 跌、{row['flat_count']:,} 平"
        if source:=(row.get("_snapshots") or {}).get(key):
            text+=" · "+source
        if options["explain"]:
            rule=packet.get("methodology",{}).get(key)
            if isinstance(rule,str):
                text+="\n"+rule[:180]
    if options["rank"]:
        first=_years_ago(day,3)
        def comparable(d):
            r=history[d]
            if provisional(r,key):
                return False
            return key!="trading_amount" or (row.get("amount_basis") and r.get("amount_basis")==row["amount_basis"])
        values={d:n for d in history if first<=d<=day and comparable(d) and (n:=value(d)) is not None}
        if key=="pe_ttm":
            rank=valuation_rank(store,day,v,values) if day in values else None
            text+="\n"+(rank or "该日暂无经核实的近三年市盈率分位。")
        elif len(values)<5 or not comparable(day):
            text+="\n估算值或同口径读数不足 5 个，暂不计算分位。"
        else:
            n=sum(x<=v for x in values.values())
            text+=f"\n截至所选日近三年内，{len(values):,} 个可比读数中 {n:,} 个不高于该值，分位为 {100*n/len(values):.1f}%。"
    return cited(text,"A 股速览",day)


def _live_liquidity(store, ident, key, end):
    rows=store.load(store.out,"live-quotes.json")
    matches=[r for r in (rows.get("market") or []) if isinstance(r,dict) and r.get("id")==ident]
    if len(matches)!=1 or rows.get("source")!="sxdata_relay":
        return None
    item=matches[0]
    if unverified(item):
        return None
    at=clock(item.get("quote_timestamp"),store.now)
    if (not at or at>store.now or at.date().isoformat()!=item.get("quote_date") or item.get("quote_date")!=rows.get("trade_date")
            or item.get("quote_date")>end or not number(item.get(key)) or item[key]<0
            or (key=="amount" and item.get("provider")!="stock_api")
            or (key=="volume" and item.get("volume_unit")!="share")):
        return None
    source=item.get("turnover_basis") or "快照"
    stamp=item.get("turnover_at") or item["quote_timestamp"]
    if stamp!=item["quote_date"]:
        taken=clock(stamp,store.now)
        if not taken or taken>store.now or taken.date()!=at.date():
            return None
        source+=" · "+taken.strftime("%H:%M:%S")
    return {"value":item[key],"unit":"股" if key=="volume" else "元","label":"成交量" if key=="volume" else "成交额",
            "as_of":at.date().isoformat(),"basis":source}


def _index_field(store, data, code, ident, key, end):
    if key in ("amount","volume"):
        items=data.get("liquidity")
        row=items.get(key) if isinstance(items,dict) else None
        if not isinstance(row,dict) or not day_ok(row.get("as_of"),end) or not number(row.get("value")) or row["value"]<0:
            row={}
        live=_live_liquidity(store,ident,key,end) if code in NAMES else None
        if live and live["as_of"]>row.get("as_of",""):
            return {**live,"points":row.get("points")} if row.get("unit")==live["unit"] else live
        return row
    fields=[row for row in (data.get("metrics") or []) if isinstance(row,dict)]
    for name in METRICS[key]:
        matches=[m for m in fields if m.get("key")==name]
        if len(matches)>1:
            return {}
        if (matches and number(matches[0].get("value")) and day_ok(matches[0].get("as_of"),end) and
                isinstance(matches[0].get("label"),str) and isinstance(matches[0].get("unit"),str)):
            return matches[0]
    return {}


def _format(value,unit):
    if unit in ("元","股","港元","美元") and abs(value)>=1e8:
        return f"{value/1e8:,.2f} 亿{unit}"
    if unit=="%" and 0<abs(value)<0.01:
        return f"{value:.6f}".rstrip("0")+"%"
    return f"{value:,.2f}"+unit


def index_answer(store, options):
    code, day=options["code"], options.get("day")
    if code in INDICES:
        name, market=INDICES[code]
        end=store.now.astimezone(SESSIONS[market]).date().isoformat()
        ident=code
    elif code in NAMES:
        name=NAMES[code]
        end=store.now.date().isoformat()
        ident=code[-2:].lower()+code[:6]
    else:
        return "请先选择要核对的指数。",[]
    if day and not day_ok(day,end):
        return name+" · 所选日期在当地尚未到来。",[]
    data=store.load(store.out/"valuation-history"/"index",code+".json")
    if data.get("schema_version")!=1 or data.get("code")!=code or data.get("kind")!="index":
        return name+" · 未找到该指数已核实的指标文件。",[]
    lines, dates=[f"{name}（{code}）"], []
    methods = []
    labels={v:k for k,v in INDEX.items() if k!="pe"}
    for key in options["fields"]:
        row=_index_field(store,data,code,ident,key,end)
        stamp=day or row.get("as_of")
        points=observations(row.get("points"),end)
        value=row.get("value") if stamp==row.get("as_of") else points.get(stamp,{}).get("value")
        if stamp in points and points[stamp].get("value")!=value:
            value=None
        if not number(value) or not stamp or not isinstance(row.get("unit"),str):
            missing=(f"{day} " if day else "")+labels[key]+"暂不可用。"
            if key.startswith("financing_"):
                missing+="本站没有该指数成分范围内的同口径融资数据。"
            lines.append(missing)
            continue
        dates.append(stamp)
        lines.append(f"{stamp} · {row.get('label') or labels[key]} {_format(value,row['unit'])}")
        if (options["explain"] or key in ("volume","amount")) and (basis:=row.get("basis") or row.get("source")):
            method = ("index_daily" if key in ("volume","amount") and code in NAMES and day and
                      stamp!=row.get("as_of") else str(basis)[:165])
            if method in ("index_daily", "成分日线"):
                if "指数正式日线" not in methods:
                    methods.append("指数正式日线")
            elif method.startswith("成分估算 · "):
                if method not in methods:
                    methods.append(method)
            else:
                lines.append(method)
        if options["rank"]:
            valid=(stamp==row.get("as_of") and number(row.get("percentile")) and
                   type(row.get("comparison_count")) is int and row["comparison_count"]>=3)
            if valid:
                lines.append(f"历史分位 {row['percentile']:.1f}%（{row['comparison_count']} 个可比样本）。"+str(data.get("sampling") or "")[:90])
            else:
                lines.append("该日期没有已核实的历史分位。")
    if not dates:
        return "\n".join(lines),[]
    if methods:
        lines.append("数据来自"+"、".join(methods)+"。")
    return cited("\n".join(lines),name+" · 指数指标",max(dates),f"/?index={ident}#overview")


def answer(store, options):
    if options["view"]=="regional":
        market="US" if options["region"]=="美股" else "HK"
        field=options["key"]
        lines, refs=["本站跟踪的"+options["region"]+"指数，按各自最近披露日列示。"], []
        for code,(name,group) in INDICES.items():
            if market!=group:
                continue
            text,sources=index_answer(store,{"code":code,"fields":[field],"explain":False,"rank":False})
            if not sources:
                lines.append(name+"暂不可用。")
                continue
            refs.append({**sources[0],"ref":len(refs)+1})
            lines.append(name+" · "+text.partition("\n")[2].removesuffix(" [1]")+f" [{len(refs)}]")
        return "\n".join(lines),refs
    if options["view"]=="index":
        return index_answer(store,options)
    day=options["day"]
    end=store.now.date().isoformat()
    if not day_ok(day,end):
        return "所选日期尚未到来。",[]
    if options["view"]=="bond":
        i=int(options["key"])
        label=TENORS[i]+"期国债收益率"
        value=bond_rates(store,end,i).get(day)
        if value is None:
            return f"{day} · {label}暂不可用。",[]
        text=f"{day} · {label} {value:.4f}%。"
        if options["explain"]:
            text+="按中债人民币国债收益率曲线当日日终值列示，期限指剩余到期年限。"
        if options["rank"]:
            text+="该图按自然年显示日终读数，未发布分位值。"
        return cited(text,"中债国债收益率",day)
    return glance_answer(store,day,options,end)
