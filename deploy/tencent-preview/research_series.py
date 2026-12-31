"""Bounded reads of the same published daily observations as the charts.

A function receives logical asset identifiers only. Resolve names locally, use
a fixed read-only endpoint on the existing Unix socket, and retain the short
series for one chat request. No model-specified SQL, files, URLs or source code.
"""
from contextlib import closing
from dataclasses import dataclass,field
from datetime import date,timedelta
from http.client import HTTPException
import json
import re

import benchmark_comparison
from benchmark_sessions import market_for
from global_indices import INDICES
from pipeline.calendar import shanghai_now
from research_assistant_skills import ResearchConnection, STATE, normalized
from research_metric_catalog import REFERENCE_CODE, valid_subject
from research_fund_lookup import CODE, INTERNET_50, canonical, directory, fund_href, matches as fund_matches
from research_calculations import finite
import research_windows as windows
import research_flows as flows
import research_stock_flows as stock_orders
import research_stock_minutes as minute_books


ORDER={**flows.LABEL}
MARKET={
    "financing_balance":("融资余额","亿元",1e8),
    "financing_pct":("融资余额占总市值","%",1),
    "financing_float_pct":("融资余额占流通市值","%",1),
    "market_cap":("A股总市值","亿元",1e8),"float_market_cap":("样本流通市值","亿元",1e8),
    "trading_amount":("沪深成交额","亿元",1e8),"trading_volume":("沪深成交量","亿股",1e8),
    "individual_volume":("沪深A股成交量","亿股",1e8),"individual_amount":("沪深A股成交额","亿元",1e8),
    "pe_ttm":("全A市盈率TTM","倍",1),"pb":("全A市净率","倍",1),
    "dividend_yield":("全A股息率TTM","%",1),"advancing_pct":("上涨家数占比","%",1),
    "below_book_pct":("破净股占比","%",1),
}
ASSET={"close":("收盘价","元",1),"change_pct":("日涨跌幅","%",1),
       "volume":("成交量","亿股",1e8),"amount":("成交额","亿元",1e8),
       "pe_ttm":("市盈率TTM","倍",1),"pe":("市盈率","倍",1),"pb":("市净率","倍",1),
       "ps_ttm":("市销率TTM","倍",1),"dv_ttm":("股息率TTM","%",1),
       "market_cap":("总市值","亿元",1),"float_mv":("流通市值","亿元",1),
       "turnover_rate":("换手率","%",1),"unit_nav":("单位净值","元",1),
       "accum_nav":("累计净值","元",1),"premium_pct":("折溢价率","%",1),
       "open":("开盘","元",1),"high":("最高价","元",1),"low":("最低价","元",1)}
LABELS={"flow":"沪深两市","market":"A股","fund":"基金","stock":"股票","sector":"板块","index":"指数"}
ALIASES={"沪深大盘":"000001.SH","上证大盘":"000001.SH","hstech":"HKTECH","恒生科技指数":"HKTECH","恒生指数":"HSI","中证银行指数":"399986.SZ","上证":"000001.SH","深成":"399001.SZ","恒指":"HSI","恒科":"HKTECH",
         "恒生科技":"HKTECH","标普":"SPX","纳指":"IXIC","纳斯达克":"IXIC","道指":"DJI",
         "中证银行":"399986.SZ","创业板":"399006.SZ",**benchmark_comparison.ALIASES,
         **{v[0]:k for k,v in INDICES.items()}}
LABEL_TO_KEY={normalized(v[0]):k for k,v in {**ASSET,**MARKET}.items()}
LABEL_TO_KEY.update({v:k for k,v in ORDER.items()})
LABEL_TO_KEY.update({"超大单净流入":"extra","超大单净额":"extra","主力资金":"main","主力净额":"main",
                     "中小单":"both","涨幅":"change_pct","涨跌幅":"change_pct","日收益率":"change_pct",
                     "点位":"close","收盘":"close","股息率":"dv_ttm","滚动市盈率":"pe_ttm",
                     "市盈率":"pe","净值":"unit_nav","大单净流入":"large","南向":"south","北向":"north",
                     "dividend":"dv_ttm","yield":"dv_ttm","return_pct":"change_pct","nav":"unit_nav"})
FLOWS={"主力":"main","超大单":"extra","大单":"large","中单":"medium","小单":"small","中小单":"both",
       "主力资金":"main","南向资金":"south","北向资金":"north","港股通":"south","北向":"north","南向":"south"}
MARKETS={"","cn","大a","a股","大a股","沪深","两市","沪深两市","沪深市场","沪深a股","大盘","全a","全a股","全市场","市场","a股市场","大a市场","中国a股"}
PRICE={"close","unit_nav","accum_nav"}


def checked_day(s):
    if not isinstance(s,str) or not re.fullmatch(r"20\d\d-\d\d-\d\d",s):
        return False
    try:
        return date.fromisoformat(s).isoformat()==s
    except ValueError:
        return False


@dataclass(frozen=True)
class Target:
    kind: str
    code: str
    name: str
    via: str=""

    def link(self):
        if self.kind=="fund" or self.via:
            return fund_href(self.via or self.code)
        if self.kind=="sector":
            return "/sector/?code="+self.code
        if self.code in INDICES:
            return "/?index="+self.code+"#overview"
        if self.kind in ("stock","index"):
            return "/asset/?type="+self.kind+"&code="+self.code
        return "/#overview"


@dataclass
class Series:
    target: Target
    metric: str
    title: str
    unit: str
    interval: windows.Range
    data: dict
    basis: str
    estimates: set=field(default_factory=set)
    prior: tuple=()
    daily: bool=True
    note: str=""
    live: str=""
    venue: str="CN"

    @property
    def pairs(self):
        return sorted(self.data.items())

    def missing(self):
        return [d for d in self.interval.dates if d not in self.data] if self.daily else []

    def header(self):
        keys=sorted(self.data)
        lost=self.missing()
        out=dict(name=self.target.name,code=self.target.code,metric=self.title,unit=self.unit,
                 requested=[self.interval.start,self.interval.end],actual=[keys[0],keys[-1]] if keys else [],
                 observed=len(keys),basis=self.basis)
        if self.daily:
            out.update(expected=len(self.interval.dates),missing_count=len(lost))
            if lost:
                out["missing_dates"]=lost[:6]
                out["coverage_note"]="缺失不补零，统计为已观测样本"
        else:
            out["frequency"]="按已披露日期"
        if self.estimates:
            out["estimated_count"]=len(self.estimates)
            out["latest_estimated"]=bool(keys and keys[-1] in self.estimates)
        if self.note:
            out["note"]=self.note
        if self.live:
            out["last_time"]=self.live
        return out


def _clean_subject(term):
    if not isinstance(term,str) or not 1<=len(term)<=96 or not re.fullmatch(r"[\w&.·\-()（）+ ]+",term):
        raise ValueError("请提供标的简称或带市场后缀的代码")
    return normalized(term)


def _fund_targets(store,term,index=False):
    needle=canonical(term).removesuffix("指数")
    if index and needle=="创业板50":
        needle="深证创业板50"
    matches={}
    for otc in ((False,) if index else (False,True)):
        for _,r in directory(store,otc):
            code=r["code"]
            if index:
                target=r.get("index_code")
                if (not target or not r.get("index_name") or not re.fullmatch(r"[A-Z0-9]{3,10}\.[A-Z]{2,4}",target)
                        or needle not in (canonical(r["index_name"]).removesuffix("指数"),canonical(target))):
                    continue
                matches.setdefault(target,Target("index",target,r["index_name"],code))
            elif term in (code.lower(),code[:6]) or canonical(r["name"])==needle:
                matches[code]=Target("fund",code,r["name"])
            if len(matches)>=6:
                break
    return list(matches.values())[:6]


def references(store,term):
    """An exact match in the published index directory, never a fund-code prefix."""
    if not hasattr(store,"state") or not hasattr(store,"load"):
        return []
    source=store.load(store.state/"request-usage","public-index-directory.json")
    if source.get("schema")!=1 or not isinstance(source.get("reference"),list):
        return []
    key=normalized(term).removesuffix("指数")
    lookup={"中概互联":"h30533.csi","中概互联网":"h30533.csi","中概互联网50":"h30533.csi",
            "中概互联50":"h30533.csi","中证海外中国互联网50":"h30533.csi","中证50":"930050.csi"}
    key=lookup.get(key,key)
    matches=[]
    for r in source["reference"][:4096]:
        if (not isinstance(r,list) or len(r)!=2 or not isinstance(r[0],str) or not REFERENCE_CODE.fullmatch(r[0])
                or not isinstance(r[1],str) or not 1<=len(r[1])<=90):
            continue
        if key in (r[0].lower(),r[0][:6].lower(),normalized(r[1]).removesuffix("指数")):
            matches.append(Target("index",r[0],r[1]))
    return matches[:6]


def _resolve(store,kind,subject,context):
    if kind not in LABELS and kind!="auto":
        raise ValueError("标的类别不支持")
    term=_clean_subject(subject) if subject else ""
    if term in ("本页","当前","当前标的","本页标的","当前页面","current","这只基金","这只股票","这个板块","该指数","当前指数","这个指数","本页指数"):
        if (code:=context.get("fund_code")) and CODE.fullmatch(code):
            return [Target("fund",code,code)]
        targets=[]
        for r in context.get("subjects",[])[:3]:
            if kind not in ("auto",r.get("type")):
                continue
            if valid_subject(r.get("type"),r.get("code")):
                targets.append(Target(r["type"],r["code"],r["code"]))
            elif r.get("type")=="index" and isinstance(r.get("code"),str) and REFERENCE_CODE.fullmatch(r["code"]):
                targets.extend(references(store,r["code"]))
        return targets
    if kind in ("flow","market") or (kind=="auto" and (term in MARKETS or term in FLOWS)):
        if kind=="flow" or term in FLOWS:
            if term not in MARKETS|set(FLOWS):
                raise ValueError("两市分档不能当作某只股票或某一板块的资金")
            return [Target("flow","CN","沪深两市")]
        if term not in MARKETS:
            raise ValueError("全A指标不能代替单个标的")
        return [Target("market","CN","A股")]
    if not term:
        raise ValueError("缺少标的名称或代码")
    code=ALIASES.get(term,term.upper())
    if code in INDICES:
        return [Target("index",code,INDICES[code][0])] if kind in ("auto","index") else []
    if (kind=="index" or kind=="auto" and (REFERENCE_CODE.fullmatch(code) or re.fullmatch(r"(?:[A-Z]|9)[0-9]{5}",code)
            or re.match(r"(?:中证|国证|上证|科创|中概互联|中国互联网)",term) or term.endswith("指数"))):
        if found:=references(store,term):
            return found
    alias=INTERNET_50.fullmatch(term.removesuffix("指数").removesuffix("基金"))
    if alias and kind in ("auto","index","fund"):
        if kind=="fund" or kind=="auto" and (alias[2] or re.search("基金|联接|etf",term)):
            return [Target("fund",r["code"],r["name"]) for r in fund_matches(store,term,{},limit=6)]
        # A product is only an entry point to the verified benchmark series.
        # _valuation checks the index code again before using any observation.
        return _fund_targets(store,"H30533.CSI",index=True)
    if kind=="fund" or (kind=="auto" and CODE.fullmatch(code) and code.endswith(".OF")):
        return _fund_targets(store,term)
    if (term in ALIASES or code in benchmark_comparison.NAMES or code=="399986.SZ") and kind in ("auto","index","sector"):
        k="sector" if code=="399986.SZ" else "index"
        return [Target(k,code,benchmark_comparison.NAMES.get(code,"中证银行" if code=="399986.SZ" else term))]
    out=[]
    if kind in ("stock","sector","index") and valid_subject(kind,code):
        out=[Target(kind,code,benchmark_comparison.NAMES.get(code,code))]
    else:
        for k,c in store.subjects([subject],context):
            if kind in ("auto",k) or (kind=="index" and k=="sector" and c.endswith((".SH",".SZ"))):
                if valid_subject(k,c):
                    out.append(Target(k,c,benchmark_comparison.NAMES.get(c,subject)))
    if not out and kind in ("index","auto","sector"):
        out=_fund_targets(store,term,index=True)
    if kind=="auto" and (not out or CODE.fullmatch(code) or term.isdecimal()):
        found=_fund_targets(store,term)
        if found and (code.endswith(".OF") or re.fullmatch(r"(?:5\d{5}\.SH|1[568]\d{4}\.SZ)",code)):
            return found
        out.extend(found)
    return out[:6]


def resolve(store,kind,subject,context):
    """Share resolver results between the search and the subsequent reader."""
    scope=tuple((s.get("type"),s.get("code")) for s in context.get("subjects",[])[:3])
    key=("resolved",kind,normalized(subject),context.get("fund_code"),scope)
    if key not in store.cache:
        store.cache[key]=_resolve(store,kind,subject,context)
    return store.cache[key]


def _history(store,target):
    """Ask only the private chart reader. Bare series reads have no side effects."""
    k="fund" if target.via else target.kind
    c=target.via or target.code
    key=("research_series",k,c)
    if key in store.cache:
        return store.cache[key]
    if k=="index" and REFERENCE_CODE.fullmatch(c):
        from research_curve_facts import chart
        data=chart(store,k,c)
        if not data or data.get("code")!=c[:6] or data.get("source")!=c[-3:] or data.get("relation")!="issuer":
            return {}
        return dict(kind=k,code=c,fields=["date"],rows=[],daily_valuations={"benchmark":data})
    if not (valid_subject(k,c) or k=="fund" and CODE.fullmatch(c) or (k,c)==("market","CN")):
        raise ValueError("无效的标的代码")
    if store.state!=STATE:
        data=store.load(store.out,f"cycles/{k}/{c}.json")
    else:
        try:
            with closing(ResearchConnection("localhost",timeout=2.3)) as client:
                client.request("GET",f"/data/cycles/{k}/{c}.json")
                with client.getresponse() as response:
                    if response.status!=200:
                        return {}
                    raw=response.read(3_000_001)
                    data=json.loads(raw) if len(raw)<=3_000_000 else {}
        except (OSError,HTTPException,ValueError):
            return {}
    if (not isinstance(data,dict) or data.get("kind")!=k or data.get("code")!=c
            or not isinstance(data.get("fields"),list) or data["fields"][:1]!=["date"]
            or not isinstance(data.get("rows"),list) or len(data["rows"])>6000):
        return {}
    # Keep at most two raw chart payloads. A Series retains only the column it reads.
    cached=[k for k in store.cache if k[0]=="research_series"]
    if len(cached)>=2:
        del store.cache[cached[0]]
    store.cache[key]=data
    return data


def _period(args,store,venue,live):
    yesterday=windows.latest(store.now,venue,live=live)
    if not yesterday:
        raise ValueError("没有交易日历")
    term=args.get("window") or "近20个交易日"
    if type(term) is int:
        term=f"近{term}个交易日"
    if not isinstance(term,str) or len(term)>56:
        raise ValueError("时间范围无效")
    term=normalized(term)
    end=args.get("end")
    if end and (not checked_day(end) or end>shanghai_now(store.now).date().isoformat()):
        raise ValueError("请核对结束日期")
    if start:=args.get("start"):
        if not checked_day(start):
            raise ValueError("请核对起始日期")
        return windows.between(date.fromisoformat(start),date.fromisoformat(end) if end else yesterday,venue)
    if checked_day(term):
        return windows.between(date.fromisoformat(term),date.fromisoformat(term),venue)
    if term in ("今天","今日","当日","最新一天","上一交易日","昨天","昨日"):
        if term in ("今天","今日","当日"):
            d=shanghai_now(store.now).date()
        elif term in ("昨天","昨日"):
            d=shanghai_now(store.now).date()-timedelta(days=1)
        elif term=="上一交易日":
            d=date.fromisoformat(windows.trailing(yesterday,2,venue).dates[0])
        else:
            d=yesterday
        return windows.between(d,d,venue)
    if re.fullmatch(r"[1-9]\d*(个)?(?:交易日|日|天|个月|周|年)",term):
        term="近"+term
    return windows.window(term,store.now,venue,live=live,anchor=date.fromisoformat(end) if end else None)


def _orders(store,target,key,interval):
    south=key=="south"
    if key=="north":
        raise ValueError("没有可核实的北向资金净额，不可用其他分档代替")
    if key not in ORDER:
        raise ValueError("未知资金档位")
    if not interval.dates:
        raise ValueError("范围中沪深没有已开市的交易日")
    if south:
        target=Target("flow","SOUTH","港股通")
    label=ORDER[key]+"净流入"
    scope="south" if south else "east"
    request=flows.Request(interval.dates[-1],scope,(key,),span=len(interval.dates))
    data=flows._read(store,request)
    pairs=data.get("samples",{}).get(key,[])
    if not pairs:
        raise ValueError(data["status"])
    expected=tuple(data["expected"])
    if expected!=interval.dates:
        if not south or not set(expected).issubset(interval.dates):
            raise ValueError("交易日期不一致")
        interval=windows.Range(interval.start,interval.end,expected,interval.label)
    current=data.get("status") not in ("收盘","盘后")
    return Series(target,key,label,"亿港元" if south else "亿元",interval,{d:v/1e8 for d,v in pairs},
                  "港股通盘后合计" if south else "东方财富沪深合计，主力=超大单+大单，净额按交易日计一次",
                  live=(data["last"]+" "+data["time"]+" "+data["status"]) if current else "")


def _extract(rows,fields,key):
    if key not in fields:
        return {}
    column=fields.index(key)
    data={}
    for r in rows:
        if isinstance(r,list) and len(r)>column and checked_day(r[0]) and finite(r[column]):
            if r[0] in data:
                raise ValueError("数据出现重复日期")
            data[r[0]]=r[column]
    return data


def _valuation(target,packet,metric,official):
    """One basis per series. Never fill an index with a changing mix of portfolio measures."""
    b=packet.get("daily_valuations") or {}
    tracker=b.get("benchmark") or {}
    if target.via and tracker.get("code")!=target.code.split(".")[0]:
        raise ValueError("未核实该指数与跟踪产品的对应关系")
    pe=metric in ("pe","pe_ttm","holding_pe")
    name="PE" if pe else "股息率"
    i=1 if pe else 2
    data,est={},set()
    if tracker and not metric.startswith("holding_"):
        source=tracker.get("source")
        for row in tracker.get("rows",[]):
            if not isinstance(row,list) or len(row)!=5 or not checked_day(row[0]) or not finite(row[i]):
                continue
            if official and (row[i+2] is not None or source=="CNI"):
                continue
            data[row[0]]=row[i]
            if row[i+2] is not None:
                est.add(row[0])
        if data:
            basis={"CSI":"中证指数公司","CNI":"国证指数价格及全收益序列","SSGA":"道富披露"}.get(source,"跟踪指数")
            if pe and source!="SSGA":
                name+=" TTM"
            if source=="CSI" and not pe:
                name+=" D/P2"
            if source=="SSGA" and not pe:
                name="预示股息率"
            if target.kind=="fund":
                basis+="，跟踪指数为"+str(tracker.get("name",""))[:55]+"，不代表基金分红"
            return data,est,name,basis,True
    if not metric.startswith("holding_"):
        for m in packet.get("metrics",[]) or b.get("hsi",[]):
            if m.get("key")!=("pe" if pe else "disclosed_yield"):
                continue
            raw={x["date"]:x["value"] for x in m.get("points",[]) if checked_day(x.get("date")) and finite(x.get("value"))}
            data.update(raw)
            daily=target.code=="HSI" or bool(b.get("hsi"))
            if not official and daily:
                for d,v,anchor in m.get("estimates",[]):
                    if d not in data and checked_day(d) and checked_day(anchor) and anchor<=d and finite(v):
                        data[d]=v
                        est.add(d)
            if data:
                basis="香港恒生指数公司" if target.code in ("HSI","HKTECH","HKAH") or b.get("hsi") else "指数披露"
                if target.kind=="fund":
                    basis+="，跟踪指数"
                return data,est,name,basis,daily and not official
    if target.kind=="fund" and not official and (not tracker or metric.startswith("holding_")):
        for r in b.get("holdings",[]):
            if (isinstance(r,list) and len(r)>=4 and checked_day(r[0]) and checked_day(r[3])
                    and r[3]<=r[0] and finite(r[i])):
                data[r[0]]=r[i]
        if data:
            return data,set(data),name+" TTM","已披露的股票持仓估算，不代表基金自身分红",True
    return None


def _venue(target,packet,metric=None):
    if metric in ("pe","pe_ttm","dv_ttm","dividend_yield"):
        benchmark=(packet.get("daily_valuations") or {}).get("benchmark") or {}
        if benchmark.get("source")=="CSI" and (venue:=market_for(benchmark))!="CN":
            return venue
    if target.code in INDICES:
        return INDICES[target.code][1]
    if target.code.endswith(".HK") or packet.get("daily_valuations",{}).get("hsi"):
        return "HK"
    if target.code.startswith("SPX.") or packet.get("daily_valuations",{}).get("benchmark",{}).get("source")=="SSGA":
        return "US"
    return "CN"


def _raw(target,key,packet,official):
    if minute_books.minute(key):
        return minute_books.raw(packet,key)
    if key in stock_orders.FIELDS:
        return stock_orders.raw(packet,key)
    market=target.kind=="market"
    if market:
        key={"pe":"pe_ttm","volume":"trading_volume","amount":"trading_amount","dv_ttm":"dividend_yield"}.get(key,key)
    elif key=="dividend_yield":
        key="dv_ttm"
    if not market and key in ("pe","pe_ttm","dv_ttm","holding_pe","holding_yield"):
        if book:=_valuation(target,packet,key,official):
            entries,est,title,basis,daily=book
            return entries,est,title,"倍" if "pe" in key else "%",basis,daily
    if target.via:
        if key in ("pe","pe_ttm","dv_ttm","pb","ps_ttm"):
            raise ValueError("该跟踪指数暂无可核对的"+ASSET[key][0]+"历史数据")
        raise ValueError("该跟踪产品只可核对它的指数估值，不能拿基金价格代替指数")
    if key in ("holding_pe","holding_yield"):
        raise ValueError("尚无该产品可用的持仓估算")
    rows,fields=packet.get("rows",[]),packet.get("fields",[])
    if key=="pe" and "pe_ttm" in fields and any(_extract(rows,fields,"pe_ttm").values()):
        key="pe_ttm"
    if (market and key not in MARKET) or (not market and key not in ASSET):
        raise ValueError("该标的没有此项指标")
    title,unit,scale=(MARKET if market else ASSET)[key]
    if target.kind=="fund" and key=="volume":
        unit="亿份"
    if not market and key in ("close","open","high","low"):
        if target.kind in ("index","sector"):
            unit="点"
        elif target.code.endswith(".HK"):
            unit={"USD":"美元","CNY":"人民币元"}.get(packet.get("currency"),"港元")
    if key=="amount" and target.code.endswith(".HK"):
        unit={"USD":"亿美元","CNY":"亿元"}.get(packet.get("currency"),"亿港元")
    if target.code in INDICES and key=="amount":
        unit="亿港元" if INDICES[target.code][1]=="HK" else "亿美元"
    raw=_extract(rows,fields,key)
    if key=="change_pct" and len(raw)<len(rows):
        closes=_extract(rows,fields,"close")
        prior=_extract(rows,fields,"previous_close")
        venue=_venue(target,packet)
        last=None
        for d,p in sorted(closes.items()):
            base=prior.get(d)
            if not base and last:
                day=date.fromisoformat(d)-timedelta(days=1)
                for _ in range(20):
                    if windows.opened(day,venue):
                        break
                    day-=timedelta(days=1)
                if day.isoformat()==last:
                    base=closes[last]
            if d not in raw and base and base>0:
                raw[d]=(p/base-1)*100
            last=d
    basis="站内逐日序列"
    if key in PRICE or key=="change_pct":
        basis="收盘价口径，未复权" if key in ("close","change_pct") and target.kind in ("stock","fund") else "已公布的逐日读数"
    return {d:v/scale for d,v in raw.items()},set(),title,unit,basis,True


def metric_key(raw):
    if not isinstance(raw,str) or not raw.strip() or len(raw)>45:
        raise ValueError("指标名无效")
    word=normalized(raw)
    if word in stock_orders.FIELDS or minute_books.minute(word):
        return word
    for key,(title,_) in stock_orders.FIELDS.items():
        if word=="个股"+title:
            return key
    if word in LABEL_TO_KEY:
        return LABEL_TO_KEY[word]
    if word in (*ASSET,*MARKET,*ORDER,"north","holding_pe","holding_yield"):
        return word
    for suffix in ("资金流向","净流入额","净流入","净流出","净额","资金"):
        if word.endswith(suffix) and word[:-len(suffix)] in FLOWS:
            return FLOWS[word[:-len(suffix)]]
    raise ValueError("指标暂不在目录中，请核对名称")


def _plan(store,args,context):
    key=metric_key(args.get("metric"))
    kind=args.get("kind") or "auto"
    if not isinstance(kind,str):
        raise ValueError("标的类型无效")
    subject=args.get("subject","")
    official=args.get("official",False)
    if not isinstance(subject,str) or type(official) is not bool:
        raise ValueError("参数类型无效")
    if key in stock_orders.FIELDS or minute_books.minute(key):
        if kind not in ("stock","auto"):
            raise ValueError("个股指标只可按股票代码核对")
        if subject:
            matches=stock_orders.exact(store,subject)
            if len(matches)==1:
                return Target("stock",*matches[0]),key
        if not subject:
            subject="当前标的"
        kind="stock"
    if key in ORDER or key=="north":
        if normalized(subject) in ("当前标的","当前","current","本页","当前页面"):
            raise ValueError("分档资金只有两市合计及南向资金，不能套用到当前标的")
        if kind not in ("auto","flow","market") or normalized(subject) in FLOWS and FLOWS[normalized(subject)]!=key:
            raise ValueError("未核对该标的的分档资金，不可使用沪深全市场资金代替")
        kind="flow"
    if not subject and kind not in ("market","flow"):
        if kind=="auto" and (context.get("subjects") or context.get("fund_code")) and key not in MARKET.keys()-ASSET.keys():
            subject="当前标的"
        elif key in MARKET:
            kind="market"
        else:
            raise ValueError("请先找到具体标的")
    matches=resolve(store,kind,subject,context)
    if not matches:
        raise ValueError("未找到精确匹配，请查询标的全称或代码")
    if len(matches)!=1:
        raise ValueError("同名标的，请指定代码或类别："+"、".join(t.name+" "+t.code for t in matches[:4]))
    return matches[0],key


def _inputs(store,target,key,args):
    if minute_books.minute(key):
        interval=_period(args,store,"CN",False)
        return target,key,interval,minute_books.packet(store,target,key,interval),"CN"
    if key in stock_orders.FIELDS:
        if target.kind!="stock" or target.via:
            raise ValueError("请指定大陆上市的个股")
        interval=_period(args,store,"CN",False)
        if len(interval.dates)>60:
            raise ValueError("个股资金仅保留最近60个交易日，请缩短查询范围")
        return target,key,interval,stock_orders.read(store,target.code),"CN"
    if target.kind=="flow":
        return target,key,_period(args,store,"CN",True),None,"CN"
    packet=_history(store,target)
    if not packet:
        raise ValueError("该标的的历史曲线暂时无法读取")
    venue=_venue(target,packet,key) if target.kind!="fund" or key in ("pe","pe_ttm","dv_ttm","dividend_yield") else "CN"
    interval=_period(args,store,venue,False)
    return target,key,interval,packet,venue


def open_series(store,args,context,*,memo=None):
    """Use the resolved code, source policy and exact interval, never a spelling as identity."""
    target,key=_plan(store,args,context)
    return read_target(store,target,key,args,official=args.get("official",False),memo=memo)


def read_target(store,target,key,args,*,official=False,memo=None):
    """Read an already resolved, local target without searching by spelling a second time."""
    target,key,interval,packet,venue=_inputs(store,target,key,args)
    identity=(target.kind,target.code,target.via,key,interval.start,interval.end,official)
    if memo is not None and identity in memo:
        return memo[identity]
    if target.kind=="flow":
        if memo and key!="south" and interval.dates:
            for other,full in memo.items():
                if (other[:4]==identity[:4] and other[-1]==official and full.interval.start<=interval.start
                        and interval.end<=full.interval.end):
                    subset={d:full.data[d] for d in interval.dates if d in full.data}
                    if subset:
                        result=Series(full.target,key,full.title,full.unit,interval,subset,full.basis,
                                      live=full.live if max(full.data) in subset else "")
                        break
            else:
                result=None
        else:
            result=None
        if result is None:
            result=_orders(store,target,key,interval)
    else:
        result=_series(store,target,key,interval,packet,venue,official)
    if memo is not None:
        memo[identity]=result
    return result


def _series(store,target,key,interval,packet,venue,official):
    raw,estimated,title,unit,basis,daily=_raw(target,key,packet,official)
    latest=windows.latest(store.now,venue)
    if latest is None:
        raise ValueError("交易日历不可用")
    valid={d:v for d,v in raw.items() if checked_day(d) and d<=latest.isoformat() and finite(v)}
    allowed=set(interval.dates)
    data={d:v for d,v in valid.items() if interval.start<=d<=interval.end and (d in allowed or not daily)}
    if not data:
        note=("，当前可核对的范围为 "+min(valid)+" 至 "+max(valid)) if valid else ""
        raise ValueError(target.name+"所选区间没有"+title+note)
    # Only the immediately preceding actual trading day may seed a period return.
    prior=()
    if daily and key in PRICE and interval.dates:
        d=date.fromisoformat(interval.dates[0])-timedelta(days=1)
        for _ in range(20):
            if windows.opened(d,venue):
                if d.isoformat() in valid:
                    prior=(d.isoformat(),valid[d.isoformat()])
                break
            d-=timedelta(days=1)
    note=""
    if not daily:
        note="按披露日期统计，未将相邻月末值填入其他交易日"
    elif official:
        note="仅用原始口径"
    return Series(target,key,title,unit,interval,data,basis,estimated & set(data),prior,daily,note,venue=venue)
