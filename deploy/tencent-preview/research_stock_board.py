"""Research assistant access to the published, per-exchange stock board.

Only the order of public instrument IDs comes from the UI. Names, prices,
turnover, timestamps and market membership are read from server snapshots.
"""
from datetime import datetime, time, timedelta
from math import isfinite
import re
import unicodedata

from global_indices import SESSIONS, session
from hk_board_close import close_row, published_close
from pipeline.calendar import is_trading_day

SCOPES = {"internet":"港股互联网科技", "HK":"港股", "CN":"A 股"}
INTERNET = {code+".HK" for code in (
    "00700 09988 03690 09618 09888 01024 09999 09626 09961 00780 "
    "06618 00241 00772 03888 03896 00268 06060 01810 09901").split()}
ALIASES = {
    "腾讯":"00700", "tencent":"00700", "美团":"03690", "阿里":"09988",
    "阿里巴巴":"09988", "baba":"09988", "京东":"09618", "百度":"09888",
    "小米":"01810", "快手":"01024", "网易":"09999", "携程":"09961",
    "哔哩哔哩":"09626", "b站":"09626",
}
CODE = re.compile(r"(?:[0-9]{5}\.HK|[0-9]{6}\.(?:SH|SZ|BJ))")
QUESTIONS = {"当前页涨跌分布如何","本页谁涨得最多","本页谁跌得最多","本页成交额最高的是谁",
             "当前页成交额最高的是谁","当前页涨跌幅最大的是谁","总结本页股票","总结这些股票"}
HK_VALUES = {"pe":("市盈率 · 行情口径","倍"),"pb":("市净率","倍"),
             "annual_yield":("年度股息率","%"),"turnover_rate":("港股换手率","%"),
             "hk_market_cap":("港股市值","亿港元")}


def number(v):
    return type(v) in (float,int) and isfinite(v)


def page(raw):
    section = raw.get("section")
    if not isinstance(section,str) or section not in SCOPES:
        return {}
    output = {"section":section}
    if (isinstance(raw.get("day"),str) and re.fullmatch(r"\d{4}-\d\d-\d\d",raw["day"])):
        output["day"] = raw["day"]
    subjects = raw.get("subjects")
    if isinstance(subjects,list):
        codes = []
        for r in subjects[:30]:
            if not isinstance(r,dict) or r.get("type")!="stock":
                continue
            code = r.get("code")
            if (not isinstance(code,str) or not CODE.fullmatch(code) or code in codes or
                    (section=="CN")==code.endswith(".HK") or section=="internet" and code not in INTERNET):
                continue
            codes.append(code)
        output["visible_stocks"] = codes
        output["subjects"] = [{"type":"stock","code":code} for code in codes[:3]]
    return output


def catalog(store, market):
    key=("public stock names",market)
    if key not in store.cache:
        entries=store.load(store.out,"equities/catalog.json").get(market) or []
        store.cache[key]={r[0]:r[1] for r in entries if isinstance(r,list) and len(r)>1
                          and isinstance(r[0],str) and CODE.fullmatch(r[0]) and isinstance(r[1],str)
                          and r[0].endswith(".HK")== (market=="HK")}
    return store.cache[key]


def hk_unit(store,code):
    key=("counter currency","HK")
    if key not in store.cache:
        entries=store.load(store.out,"equities/catalog.json").get("HK") or []
        store.cache[key]={item[0]:{"CNY":"人民币元","USD":"美元"}[item[2]]
                          for item in entries if isinstance(item,list) and len(item)>2
                          and isinstance(item[0],str) and item[2] in ("CNY","USD")}
    return store.cache[key].get(code,"港元")


def name_matches(store, term):
    word=unicodedata.normalize("NFKC",term).strip().lower()
    word=re.sub(r"^港股\s*","",word)
    names=catalog(store,"HK")
    code=None
    if word in ALIASES:
        code=ALIASES[word]+".HK"
    elif found:=re.fullmatch(r"(?:hk[. ]*)?(\d{3,5})(?:[. ]?hk)?",word):
        code=found[1].zfill(5)+".HK"
    if code in names:
        return [("stock",code)]
    return [("stock",k) for k,v in names.items() if v.casefold()==word]


def current_day(market, now):
    local=now.astimezone(SESSIONS["HK"])
    d=local.date()
    if local.time()<time(9,30):
        d-=timedelta(days=1)
    for _ in range(32):
        valid=bool(session("HK",d)) if market=="HK" else is_trading_day(d) is True
        if valid:
            return d.isoformat()
        d-=timedelta(days=1)
    return ""


def row(store, market, code, day):
    feed=store.load(store.out,"equities/"+market.lower()+".json")
    if not day or feed.get("schema")!=1 or feed.get("day")!=day or code not in catalog(store,market):
        return {}
    fields=feed.get("fields")
    official=published_close(feed,store.now).get("items",{}).get(code) if market=="HK" else None
    closed=bool(isinstance(fields,list) and close_row(code,official,fields,day))
    values=official if closed else (feed.get("items") or {}).get(code)
    if not (isinstance(fields,list) and isinstance(values,list) and
            all(isinstance(k,str) for k in fields) and len(set(fields))==len(fields)):
        return {}
    q=dict(zip(fields,values))
    if closed:
        q.update(quote_basis="close",quote_source="hkex")
    else:
        try:
            stamp=datetime.fromisoformat(q["quote_timestamp"])
            if stamp.tzinfo is None or stamp>store.now or stamp.astimezone(SESSIONS["HK"]).date().isoformat()!=day:
                return {}
        except (TypeError,ValueError,KeyError):
            return {}
    if not number(q.get("price")) or q["price"]<=0:
        return {}
    q["currency"]=hk_unit(store,code) if market=="HK" else "元"
    return q


def board_answer(store, context, question, summary):
    request = re.sub(r"[\s。？！?!.，,]","",question)
    if context.get("page")!="stocks" or (not summary and request not in QUESTIONS):
        return None
    section = context.get("section")
    if section not in SCOPES:
        return "股票列表还在加载，暂时没有可核对的本页数据。",[]
    market = "CN" if section=="CN" else "HK"
    names=catalog(store,market)
    codes=[k for k in context.get("visible_stocks",[]) if k in names][:30]
    if not codes:
        return "当前股票页没有匹配的股票。",[]
    day=current_day(market,store.now)
    if context.get("day") and context["day"]!=day:
        return f"当前页的报价日期与最近交易日 {day} 不同，暂不合并统计。",[]
    rows=[(names[c],row(store,market,c,day)) for c in codes]
    valid=[(name,q) for name,q in rows if q]
    moves=[(q["change_pct"],name) for name,q in valid if number(q.get("change_pct"))]
    amounts={}
    for name,q in valid:
        if number(q.get("amount")) and q["amount"]>0:
            amounts.setdefault(q["currency"],[]).append((q["amount"],name))
    if not valid:
        return f"{SCOPES[section]}本页 {len(codes)} 只股票暂无 {day} 的成交报价。",[]
    latest=max(q["quote_timestamp"] for _,q in valid)
    official=sum(q.get("quote_source")=="hkex" for _,q in valid)
    timing=(f"{day} 港交所收盘数据" if official==len(valid) else
            f"{day}，其中 {official} 只采用港交所收盘数据，其余报价截至 {latest[11:19]}" if official else
            f"最新报价 {day} {latest[11:19]}")
    title=f"{SCOPES[section]}本页 {len(codes)} 只股票，{timing} [1]"
    lines=[title+"。"]
    if moves and (summary or "成交额" not in request):
        up=sum(v>0 for v,_ in moves)
        down=sum(v<0 for v,_ in moves)
        spare=len(codes)-len(moves)
        lines.append(f"{up} 只上涨，{down} 只下跌，{len(moves)-up-down} 只持平"+
                     (f"，{spare} 只暂无涨跌幅" if spare else "")+"。")
        ranks=[]
        if up and "跌得最多" not in request:
            v,name=max(moves)
            ranks.append(f"{name}领涨（{v:+.2f}%）")
        if down and "涨得最多" not in request:
            v,name=min(moves)
            ranks.append(f"{name}跌幅最大（{v:+.2f}%）")
        if ranks:
            lines.append("，".join(ranks)+"。")
    elif not moves and (summary or "成交额" not in request):
        lines.append("尚无可比的涨跌幅读数。")
    if summary or "成交额" in request:
        if amounts:
            for unit,entries in amounts.items():
                value,name=max(entries)
                money=(f"{value/1e8:,.2f} 亿" if value>=1e8 else
                       f"{value/1e4:,.2f} 万" if value>=1e4 else f"{value:,.2f} ")
                scope=unit+"柜台" if len(amounts)>1 else "已披露"
                lines.append(f"{scope}成交额最高的是{name}，为 {money}{unit}。")
        else:
            lines.append("本页暂未取得成交额。")
    source={"ref":1,"label":SCOPES[section]+" · 本页行情","date":day,"href":"/#stocks","count":len(valid)}
    return "\n".join(lines),[source]


def hk_snapshot(store, code, requested):
    if not code.endswith(".HK") or not CODE.fullmatch(code):
        return {}
    day=current_day("HK",store.now)
    if requested and day!=requested:
        return {}
    q=row(store,"HK",code,day)
    return {**q,"name":catalog(store,"HK").get(code,code)} if q else {}


def add_hk_facts(study, current, quote, packet):
    # The private compact record also carries final volume and turnover.
    liquidity=study["liquidity"]
    money=current.get("currency") or {"USD":"美元","CNY":"人民币元"}.get(packet.get("currency"),"港元")
    if quote.get("quote_basis")=="close" and quote.get("quote_at"):
        for key,unit in (("volume","股"),("amount",money)):
            value=packet.get(key)
            at=quote["quote_at"]
            if number(value) and value>=0 and (liquidity.get(key,{}).get("as_of") or "")[:10]<=at[:10]:
                liquidity[key]=dict(value=value,unit=unit,as_of=at)
    if not current:
        return
    day=current["quote_timestamp"][:10]
    # Do not link a yield or valuation to a conflicting official close.
    if (quote.get("quote_basis")=="close" and quote.get("quote_at")==day
            and quote.get("price")!=current["price"]):
        return
    valuations=study["valuation_comparison"]
    for key,(label,unit) in HK_VALUES.items():
        value=current.get(key)
        if not number(value) or (value<=0 and key!="turnover_rate"):
            continue
        if key=="hk_market_cap":
            unit="亿"+money
            value/=1e8
        valuations.append({"key":key,"value":value,"label":label,"unit":unit,
                           "basis":"港股行情快照","as_of":day,"quote_at":current["quote_timestamp"]})
    for key,unit in (("volume","股"),("amount",money)):
        value=current.get(key)
        if number(value) and value>=0:
            previous=study["liquidity"].get(key) or {}
            if (previous.get("as_of") or "")[:10]<day:
                study["liquidity"][key]=dict(value=value,unit=unit,as_of=current["quote_timestamp"])
