"""Allowlisted tools for a single, read-only research conversation turn."""
from datetime import date
import json
import re
import sqlite3
from time import monotonic

from research_assistant_skills import SKILLS, source_items, normalized
from research_calculations import QUANTITIES, calculate, nested_periods, summary
import research_series as series
import research_briefs as briefs
import research_fund_lookup


def _text(desc,enum=()):
    s=dict(type="string",description=desc)
    if enum:
        s["enum"]=list(enum)
    return s


def _tool(name,description,properties,required):
    return {"type":"function","function":{"name":name,"description":description,"parameters":{
        "type":"object","properties":properties,"required":required,"additionalProperties":False}}}


SUBJECT=_text("站内完整简称或代码，可用“当前标的”。两市资金传沪深，南向传港股通，全市场传A股。")
KIND=_text("可省略。flow两市分档，market全A，index指数，sector板块，stock股票，fund基金。",
           ("auto","flow","market","index","sector","stock","fund"))
START=_text("起始日期 YYYY-MM-DD，含当日")
END=_text("结束日期 YYYY-MM-DD，含当日")
TOOLS=[
    _tool("read_series","查真实历史并自动计算统计量。多指标并列可同时请求多次。返回序列号、有效日期、缺口、单位、首末值和极值。"
          "资金还给累计净额、日均、流入流出天数、最近5日、去掉最大绝对值日后的净额。仅需这些结果时不要重复计算。",{
          "subject":SUBJECT,"kind":KIND,
          "metric":_text("个股历史分时用 stock_price_HHMM 原价或 stock_change_HHMM 相对各日前收的涨跌幅，如 stock_price_1030。限09:30、09:31至11:30及13:01至15:00，最多60个已收盘交易日。"
                         "个股盘后资金用 stock_large_net 大单净额（含特大单），stock_large_buy 买入，stock_large_sell 卖出，stock_active_net 主动净额。最多60个交易日。"
                         "两市资金 main主力 extra超大单 large大单 medium中单 small小单 both中小单 south南向。"
                         "市场 financing_balance融资余额 financing_pct融资占比 trading_amount成交额 trading_volume成交量 advancing_pct上涨占比 below_book_pct破净占比。"
                         "行情 close收盘价 change_pct日涨跌幅 volume成交量 amount成交额 turnover_rate换手率 market_cap总市值 pe市盈率 pb市净率 dv_ttm股息率。"
                         "基金 unit_nav单位净值 accum_nav累计净值 premium_pct折溢价率 holding_pe/holding_yield仅持仓估算。"),
          "window":_text("遵循原问原文，如近一个月、近20个交易日、近3年、本周、今年。指定起止用start/end。"),
          "start":START,"end":END,"official":{"type":"boolean","description":"明确只要官方公布值时为true"}},
          ["subject","metric"]),
    _tool("calculate","对本轮已取得的序列计算，不用心算。by_sign按A正负统计B均值、上涨占比和相关性，"
          "correlation同日相关，compare共同日期比较，filtered按A条件统计B，difference差，ratio比，add同币种无重叠分档相加。"
          "exclude剔除前n天，top/bottom极值排序，group分组，rolling滚动，list逐日。用交易日对齐，缺失不补零。",{
          "op":_text("运算",QUANTITIES),"a":_text("左序列号，例如 S1"),"b":_text("右序列号，例如 S2"),
          "n":{"type":"integer","description":"前几名、剔除数量、滚动窗口，默认剔除1天、其余5天"},
          "order":_text("exclude、list 排序",("top","bottom","absolute","latest","earliest")),
          "relation":_text("A与threshold比较，默认不筛",("gt","lt","ge","le","eq","ne","positive","negative","all")),
          "threshold":{"type":"number","description":"与A单位一致，默认0"},
          "lag":{"type":"integer","description":"B滞后几个交易日，次日为1，同日0"},
          "by":_text("分组方式",("week","month","year")),"exclude_date":_text("剔除指定日期 YYYY-MM-DD"),
          "start":START,"end":END},["op","a"]),
    _tool("lookup","查站内公开资料。研报可按站内ID继续读原文，快讯、公告、政策分别查询。"
          "instrument行情、指标及个股前三大股东或指数关联基金披露，trend趋势，market指数与行业，compass宏观风向标，holdings国家队，"
          "metrics公式，macro经济日历，sentiment资讯情绪。多日计算用read_series。",{
          "skill":_text("资料类型",sorted(SKILLS)),
          "terms":{"type":"array","items":{"type":"string"},"description":"最多6个名称、证券代码、主题词或研报ID。查全市场可用空列表。"},
          "date":_text("限定一天 YYYY-MM-DD，可省略")},["skill","terms"]),
    _tool("resolve_asset","校验标的类别与代码，返回可能的匹配。已知名称可直接查序列。",{
          "subject":SUBJECT,"kind":KIND},["subject"]),
]
SPEC={t["function"]["name"]:t["function"]["parameters"] for t in TOOLS}
OPS={"by_sign":"分组核对涨跌幅","correlation":"计算同日相关性","filtered":"筛选共同交易日",
     "change":"核对区间变动","exclude":"剔除指定样本后重算","drawdown":"计算区间最大回撤",
     "top":"按数值从高到低排序","bottom":"按数值从低到高排序","percentile":"计算历史分位",
     "group":"按日期分组汇总","rolling":"计算滚动窗口","compare":"比较相同日期的读数",
     "streak":"核对连续交易日","list":"整理逐日读数","ratio":"计算同日比值"}
DOCS={"reports","announcements","news","policy"}


def compact(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":"))


def _trim(value,budget,depth=0):
    """Keep valid JSON and provenance. Truncated fields are never new facts."""
    if depth>6 or budget<=0:
        return None
    if isinstance(value,str):
        return value[:min(750,budget)]
    if isinstance(value,dict):
        result={}
        for k,v in value.items():
            if budget<24:
                break
            if k in ("url","source_url","href","redirect","document_links","raw","file","path") or v is None:
                continue
            part=_trim(v,budget,depth+1)
            if part not in (None,"",[],{}):
                result[k]=part
                budget-=len(k)+len(compact(part))+4
        return result
    if isinstance(value,(tuple,list)):
        result=[]
        for row in value[:10]:
            if budget<24:
                break
            part=_trim(row,budget,depth+1)
            result.append(part)
            budget-=len(compact(part))+1
        return result
    return value


def _validated(name,args):
    if name not in SPEC or not isinstance(args,dict) or len(compact(args))>2200:
        raise ValueError("工具或参数格式无效")
    spec=SPEC[name]
    fields=spec["properties"]
    if set(args)-set(fields) or set(spec["required"])-set(args):
        raise ValueError("只接受列明的字段，请补齐必填字段")
    for k,v in args.items():
        allowed=fields[k]
        typ=allowed["type"]
        valid=(typ=="integer" and type(v) is int or typ=="number" and type(v) in (int,float)
               or typ=="boolean" and type(v) is bool or typ=="string" and isinstance(v,str) and 0<len(v)<=120
               or typ=="array" and isinstance(v,list) and len(v)<=6 and
               all(isinstance(t,str) and 1<=len(t.strip())<=200 for t in v))
        if not valid or "enum" in allowed and v not in allowed["enum"]:
            raise ValueError("工具参数类型或选项无效")
    if args.get("date") and not series.checked_day(args["date"]):
        raise ValueError("日期须为 YYYY-MM-DD")


def lookup(store,context,question,ident,terms,day):
    skill=SKILLS[ident][1]
    if ident=="reports":
        return skill(store,terms,day,context,question)
    if ident=="instrument" and not day:
        from research_ownership import OWNER, TRACKER, compact as ownership_facts, target, reading
        result = skill(store,terms,day,context)
        if hasattr(store,"out") and (OWNER.search(normalized(question)) or TRACKER.search(normalized(question))):
            items = result.facts.get("instruments",[])
            if not items:
                for term in (terms or [question])[:3]:
                    hit=target(store,normalized(term),context or {})
                    if hit and (p:=reading(store,*hit)) and not any(r["code"]==p["code"] for r in items):
                        items.append({"type":p["kind"],"code":p["code"],"name":p["name"]})
            matches = 0
            for i,item in enumerate(items):
                if entry:=ownership_facts(store,item["type"],item["code"]):
                    # Place the requested records before the usually much larger valuation history.
                    items[i]={"type":item["type"],"code":item["code"],"name":item.get("name"),
                              "ownership":entry,**item}
                    matches+=1
            if matches:
                result.count=max(result.count,matches)
                result.label="研究详情与持仓披露"
                if len(items)==1:
                    item=items[0]
                    result.href=("/asset/?type=stock&code="+item["code"]+"#ownership" if item["type"]=="stock"
                                 else "/?benchmark="+item["code"]+"#indices")
                    report=item["ownership"]
                    result.latest=(report.get("daily") or [{}])[0].get("date") or report.get("period") or result.latest
        return result
    if ident in {"valuations","metrics","instrument","macro","funds","otc_funds","trend"}:
        return skill(store,terms,day,context)
    return skill(store,terms,day)


def _cache_key(name,args):
    """Collapse equivalent defaults. Keep units, order, dates and filters distinct."""
    shaped=dict(args)
    if name=="calculate":
        op=args["op"]
        for field in ("a","b"):
            if field in shaped:
                shaped[field]=shaped[field].upper()
        for field,default in (("lag",0),("relation","all"),("threshold",0),("by","month"),
                              ("n",1 if op=="exclude" else 5),("order","earliest" if op=="list" else "top")):
            if shaped.get(field)==default:
                del shaped[field]
    elif name=="lookup":
        shaped["terms"]=list(dict.fromkeys(normalized(v) for v in args["terms"]))
    elif name in ("resolve_asset","read_series"):
        shaped["subject"]=normalized(args["subject"])
        shaped.setdefault("kind","auto")
    return name,json.dumps(shaped,sort_keys=True,ensure_ascii=False)


class Toolbox:
    """The only dispatcher. Opaque handles are assigned here, scoped to the turn."""
    def __init__(self,store,context,question,emit,deadline):
        self.store,self.context,self.question=store,context,question
        self.emit=emit
        self.deadline=deadline
        self.cache={}
        self.series_cache={}
        self.readings={}
        self.seen_material={}
        self.handles={}
        self.refs={}
        self.sources=[]
        self.cards={}
        self.results=[]
        self.ops=[]
        self.calls=0
        self.errors=[]
        self.unavailable={}

    def execute(self,name,args):
        self.calls+=1
        explicit=None
        try:
            if self.calls>12 or monotonic()>=self.deadline-1:
                return {"error":"本轮工具预算已到，请基于已有证据回答"}
            _validated(name,args)
            key=_cache_key(name,args)
            if key in self.cache:
                return {**self.cache[key],"repeated":True}
            if name in ("read_series","resolve_asset"):
                term=args.get("subject","").strip()
                if (re.fullmatch(r"[\w&.·\-()（） ]{2,42}",term) and normalized(term) in normalized(self.question)
                        and normalized(term) not in series.MARKETS|set(series.FLOWS)):
                    explicit=(normalized(term),args.get("metric",""))
            if name=="read_series":
                r=self._series(args)
                if explicit:
                    self.unavailable.pop(explicit,None)
                    self.unavailable.pop((explicit[0],""),None)
            elif name=="calculate":
                r=self._calculate(args)
            elif name=="resolve_asset":
                choices=series.resolve(self.store,args.get("kind","auto"),args["subject"],self.context)
                r={"choices":[dict(kind=c.kind,name=c.name,code=c.code) for c in choices]}
                if explicit and not choices:
                    self.unavailable[explicit]=(term,"未匹配到标的")
                elif explicit:
                    self.unavailable.pop(explicit,None)
                self.emit("step",label="核对标的名称与代码",detail=f"{len(choices)} 个匹配")
            else:
                r=self._lookup(args)
            self.cache[key]=r
            return r
        except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,sqlite3.Error,OverflowError,
                ArithmeticError,RecursionError) as exc:
            # Only our fixed, public input errors may cross the tool boundary.
            reason=str(exc) if type(exc) is ValueError else ""
            if not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9，。 /、（）： ·%+.=_\-至]{1,146}",reason) or not re.search("[\u3400-\u9fff]",reason):
                reason="没有取得所需观测值，请检查工具参数和可查范围"
            self.errors.append(reason)
            if explicit and name=="read_series":
                self.unavailable[explicit]=(term,reason)
            self.emit("step",label="核对查询范围",detail=reason[:90])
            return {"error":reason}

    def _add_source(self,source):
        if len(self.sources)>=10:
            raise ValueError("本轮已读足够的资料，请先完成分析")
        ref=len(self.sources)+1
        self.sources.append({"ref":ref,**source})
        return ref

    def _series(self,args):
        if len(self.handles)>=6:
            raise ValueError("本轮最多六条序列")
        s=series.open_series(self.store,args,self.context,memo=self.series_cache)
        if id(s) in self.readings:
            return {**self.readings[id(s)],"repeated":True}
        alias="S"+str(1+len(self.handles))
        title=s.target.name+" "+s.title
        at=series.minute_books.minute(s.metric)
        href=(series.minute_books.link(s.target.code,max(s.data),at) if at else
              s.target.link()+("#stock-flow-tape" if s.metric in series.stock_orders.FIELDS else ""))
        ref=self._add_source(dict(label=title+(" 东方财富" if s.target.kind=="flow" and s.metric!="south" else ""),
                                  href=href,
                                  date=max(s.data),count=len(s.data)))
        self.handles[alias]=s
        self.refs[alias]=ref
        r={"ref":ref,"series":alias,**s.header(),"stats":summary(s)}
        if segments:=nested_periods(s,self.question,self.store.now):
            r["segments"]=segments
            self.emit("step",label="按同一序列拆分前后时段",detail=f"前段 {segments['earlier']['observed']} 天，后段 {segments['recent']['observed']} 天")
        if s.metric in ("pe","pe_ttm","pb","dv_ttm","dividend_yield","holding_yield","holding_pe"):
            r["percentile_method"]="样本中不高于最新值的比例，百分数"
        self.results.append(r)
        self.readings[id(s)]=r
        total=len(s.interval.dates)
        cover=f"{len(s.data)}/{total} 个交易日" if s.daily else f"{len(s.data)} 期披露"
        self.emit("step",label="读取"+title[:48],detail=f"{s.interval.start} 至 {s.interval.end} · {cover}")
        return r

    def _calculate(self,args):
        a=args["a"].upper()
        b=args.get("b","").upper()
        if a not in self.handles or (b and b not in self.handles):
            raise ValueError("先调用 read_series 并使用它返回的序列号")
        kwargs={k:v for k,v in args.items() if k not in ("op","a","b")}
        if args["op"]=="exclude":
            kwargs.setdefault("n",1)
        if args["op"]=="list":
            kwargs.setdefault("order","earliest")
        left=self.handles[a]
        # Built-in summaries already supply these results. A filter or a second
        # series still goes through the regular calculator and its type checks.
        quick={"describe","mean","min","max","percentile","median","std","range"}
        if not b and not kwargs and args["op"] in quick:
            return dict(op=args["op"],a=a,result=self.readings[id(left)]["stats"],refs=[self.refs[a]],
                        unit=left.unit,repeated=True)
        data=calculate(left,args["op"],self.handles.get(b),**kwargs)
        refs=[self.refs[x] for x in (a,b) if x]
        r={"refs":refs,"op":args["op"],"a":a,"unit":self.handles[a].unit,"result":data}
        if b:
            r["b"]=b
        if kwargs:
            r["settings"]=kwargs
        self.ops.append(r)
        self.results.append(r)
        label="按次日或滞后交易日对齐" if kwargs.get("lag") else OPS.get(args["op"],"计算样本统计量")
        count=data.get("matched",data.get("count"))
        self.emit("step",label=label,detail=f"有效配对 {count} 组" if count else self.handles[a].title)
        return r

    def _lookup(self,args):
        ident=args["skill"]
        terms=args["terms"]
        day=args.get("date")
        if day and day>self.store.now.date().isoformat() and ident!="macro":
            raise ValueError("不能用尚未发生的数据作依据")
        self.emit("step",label=SKILLS[ident][0],detail=day or "")
        reading=lookup(self.store,self.context,self.question,ident,terms,day)
        if not reading.count:
            return {"kind":ident,"count":0,"tip":reading.facts.get("fund_flow") or "本次检索没有匹配。可缩短检索词、核对全称或改查其他来源。"}
        card_list=source_items(ident,reading.facts,reading.document_links)
        source=reading.source()
        if ident in ("announcements","news","reports") and len(card_list)==1:
            source["href"]=card_list[0]["href"]
        briefs.safe_material(ident,source,card_list)
        signature=(ident,reading.latest,compact(_trim(reading.facts,3200)),tuple(c.get("id") for c in card_list))
        if signature in self.seen_material:
            return {**self.seen_material[signature],"repeated":True}
        ref=self._add_source(source)
        if card_list:
            self.cards[ref]=card_list
        facts=reading.facts
        if ident in ("funds","otc_funds") and terms:
            facts=research_fund_lookup.focus_metrics(facts,self.question)
        if ident=="announcements":
            facts=briefs.disclosure_facts(facts)
        r={"ref":ref,"kind":ident,"count":reading.count,"as_of":reading.latest,"label":source["label"]}
        if card_list:
            r["matches"]=[{k:str(c[k])[:196] for k in ("title","date","excerpt","id") if c.get(k)} for c in card_list[:4]]
        r["facts"]=_trim(facts,2900 if ident in DOCS else 2350)
        self.results.append(r)
        self.seen_material[signature]=r
        self.emit("step",label="已读取",detail=source["label"][:56]+f" · {reading.count} 项")
        return r

    def citation_items(self,refs,used=()):
        result=[]
        for ref in sorted(refs):
            choices=self.cards.get(ref,[])
            result.extend(choices[:1] if not used else [c for c in choices if c.get("id") in used])
        return list({c["id"]:c for c in result if c.get("id")}.values())[:6]
