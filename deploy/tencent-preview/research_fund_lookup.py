"""Find published fund metrics independently of the quote and document searches."""
from datetime import date
from functools import lru_cache
import re
from threading import RLock

import research_curve_facts as curves

from research_assistant_skills import date_of, normalized, number, project, read
from research_fast import fields_of, fund_alias, instrument_request, plain

CODE = re.compile(r"[0-9]{6}\.(?:OF|SZ|SH)")
NAME = re.compile(r"[\w.·&()\-]{2,60}")
FAMILY = re.compile(r"(富时(?:中国)?|中证|国证|msci(?:中国)?)?a(50|500)(?![0-9])")
INTERNET_50 = re.compile(r"(?:易方达)?(?:中概互联(?:网)?(?:50)?|(?:中证海外)?中国互联网50)(?:etf)?(?:联接)?(?:易方达)?"
                         r"(?:(人民币|美元|cny|usd)?([ac])(?:类)?)?")
A50_GROUPS = ("富时中国", "中证", "MSCI中国", "国证")
DETAILS = ("key","label","unit","value","as_of","basis","report_date","ann_date",
           "coverage_pct","stock_count","disclosed_stock_count","percentile",
           "comparison_count","start_date","end_date")
FIELDS = {
    "股息率": ("benchmark_disclosed_yield","benchmark_issuer_yield","benchmark_dv_ttm","holding_dv_ttm"),
    "市盈率": ("benchmark_issuer_pe_ttm","benchmark_pe_ttm","benchmark_pe","benchmark_sample_pe_ttm","holding_pe_ttm"),
    "滚动市盈率": ("benchmark_issuer_pe_ttm","benchmark_pe_ttm","benchmark_sample_pe_ttm","holding_pe_ttm"),
    "市净率": ("benchmark_pb","holding_pb"),
    "折溢价率": ("premium_pct",),
    "净值": ("unit_nav",),
}
HOLDINGS = {"holding_dv_ttm":"持仓股息率 TTM","holding_pe_ttm":"持仓 PE TTM","holding_pb":"持仓 PB"}
GUARD = RLock()
DISPLAY_ROW = re.compile(
    r"^(?:那|帮我|请|看看|查一下|看下|说说|查查|查看|现在|当前|这个|本页|这页|"
    r"页面|下方|上面|列表|基金列表|搜索结果|里|中|的|排在|排|场外|场内)*"
    r"第(10|[1-9一二三四五六七八九十])(?:只|支|行|条|个|名)(?:基金|etf|公募)?")


def visible_position(question, context):
    """Bind references to the displayed page, never to library order or a
    model-supplied metric. Only a validated code is reused as the lookup key.
    """
    if context.get("page") not in ("funds","otc-funds"):
        return None
    q=plain(question)
    hit=DISPLAY_ROW.match(q)
    if not hit:
        return None
    tail=q[hit.end():]
    if (re.search(r"第.{1,3}(?:只|支|行|条|个|名)|[0-9]{6}|对比|相比|股票|个股|板块|研报|公告|快讯",tail)
            or ("场外" in hit[0] and context["page"]!="otc-funds")
            or ("场内" in hit[0] and context["page"]!="funds")):
        return None
    index=(int(hit[1])-1 if hit[1].isdigit() else "一二三四五六七八九十".index(hit[1]))
    rows=context.get("visible_fund_codes") or []
    if index>=len(rows):
        return ()
    code=rows[index]
    if not CODE.fullmatch(code) or code.endswith(".OF")!=(context["page"]=="otc-funds"):
        return ()
    if tail in ("","呢","的情况","怎么样","是什么","是哪只"):
        return code, f"请概括 {code} 的最新数据，并说明各项数据的日期。"
    return code, code+tail


def canonical(text):
    word = fund_alias(text).replace("富时中国","富时").replace("ftsechina","富时").replace("ftse","富时")
    word = word.replace("msci中国","msci").replace("沪深三百","沪深300")
    return re.sub(r"[-－·()（）]", "", word)


def family(text):
    hit = FAMILY.search(canonical(text))
    if hit and hit[1]:
        return dict(富时="富时中国", 中证="中证", msci="MSCI中国", 国证="国证")[hit[1]]+"A"+hit[2]
    return ""


def token_hit(term, value):
    """A50 must not match A500. 同名不同份额 use their full codes."""
    if term not in value:
        return False
    if term[-1].isdigit() or term[0].isdigit():
        boundary = (r"(?<![0-9])" if term[0].isdigit() else "")+re.escape(term)
        return bool(re.search(boundary+(r"(?![0-9])" if term[-1].isdigit() else ""), value))
    return True


def version(path):
    info = path.stat()
    return info.st_ino,info.st_mtime_ns,info.st_size


# The two directory snapshots contain >28k rows. Cache only the bounded public
# projection. Serialize cold parses so three simultaneous requests cannot each
# expand the same large JSON under the assistant service's memory limit.
@lru_cache(maxsize=2)
def _directory(path, revision):
    rows = read(path.parent,path.name).get("funds",[])
    otc = path.name == "public-otc-funds.json"
    result = []
    for item in rows:
        if not isinstance(item,dict):
            continue
        code,name = item.get("code"),item.get("name")
        if not (isinstance(code,str) and CODE.fullmatch(code) and code.endswith(".OF")==otc
                and isinstance(name,str) and 1<=len(name)<=120):
            continue
        row = project(item,("name","code","index_name","index_code","style","nav","nav_date",
                            "accum_nav","ann_date","nav_source","price","price_date","pct_chg","aum_cny","aum_date",
                            "found_date","list_date"))
        result.append((canonical(name),row))
    return tuple(result)


def directory(store, otc):
    path = store.state/"request-usage"/("public-otc-funds.json" if otc else "public-funds.json")
    try:
        with GUARD:
            return _directory(path,version(path))
    except OSError:
        return ()


@lru_cache(maxsize=32)
def _shard(path, revision):
    # Do not retain the point histories of hundreds of unrelated funds.
    items = read(path.parent,path.name).get("items",{})
    result = {}
    for code,item in items.items():
        if not CODE.fullmatch(code) or not isinstance(item,dict) or item.get("code",code)!=code:
            continue
        if item.get("kind","fund")!="fund":
            continue
        result[code] = dict(metrics=[project(m,DETAILS) for m in item.get("metrics",[]) if isinstance(m,dict)],
                            liquidity=item.get("liquidity",{}))
    return result


def profile(store, code, *, with_points=False):
    if not isinstance(code,str) or not CODE.fullmatch(code):
        return {}
    for start in (3, 4):
        path = store.out/"fund-valuations"/(code[start:6]+".json")
        try:
            if with_points:
                if not path.is_file():
                    continue
                # Retain only the named fund, not 30+ point histories per read.
                with GUARD:
                    item = read(path.parent,path.name).get("items",{}).get(code)
                if (isinstance(item,dict) and item.get("code",code)==code and item.get("kind","fund")=="fund"
                        and isinstance(item.get("metrics",[]),list)):
                    return item
                continue
            with GUARD:
                item = _shard(path,version(path)).get(code)
            if item is not None:
                return item
        except OSError:
            continue
    return {}


def fund_href(code):
    return "/?code="+code+("#funds-otc" if code.endswith(".OF") else "#funds")


def passive_name(term, name):
    """Exact strategy suffix only. 红利 and 红利低波动100 must never substitute for one another."""
    if not term or not re.fullmatch(r"[\w]{3,24}",term):
        return False
    core=term.removesuffix("指数")
    variant="动?" if core.endswith("低波") else ""
    return bool(re.search(re.escape(core)+variant+r"(?:指数(?:etf联接)?|etf(?:联接)?)[aceiy]?$",name))


def _stem(row):
    return re.sub(r"[-－][A-Za-z]$","",row["name"])


def matches(store, subject, context, *, venue=None, limit=8):
    """Exact code and page selection take precedence. Diversify a broad family
    query before truncating, so adjacent A/C share classes cannot fill the list.
    """
    subject = fund_alias(subject)
    if len(subject)>140:
        return []
    selected = (context or {}).get("fund_code")
    page = (context or {}).get("page")
    if subject in ("当前基金","当前页面的基金","这只基金","这只etf","这个基金","该基金","这只","它","它的","这支基金","当前标的"):
        subject = fund_alias(selected or (context or {}).get("fund_query") or "")
    if not subject:
        return []
    if subject.endswith(".of") or "场外" in subject or "联接" in subject:
        venue = "otc"
    elif subject.endswith((".sh",".sz")) or "场内" in subject or "etf" in subject:
        venue = "exchange"
    elif venue is None and page in ("otc-funds","funds"):
        venue = "otc" if page=="otc-funds" else "exchange"
    term = re.sub(r"^(?:你|能不能|帮我|查一下|看下|看看|请|查看|搜索|查找|在|从|目前|现在|当前|最近|最新|的|场外(?:公募)?(?:基金)?(?:里面|里|中(?!证|国|概))?|场内(?:基金)?|基金|里面|里|中(?=的)|寻找|找一下|有没有|有(?=[a-z0-9])|国内的?)+", "",subject)
    term = re.sub(r"(?:目前|现在|最近|最新|持仓|股票持仓|披露持仓|披露股票持仓|场外基金|场内基金|场外|场内|基金|的)+$","",term)
    if not term or not NAME.fullmatch(term):
        return []
    # Mirror the fund search's published short name. Restrict it to the
    # overseas China Internet *50* product and actual catalogued share classes.
    alias=INTERNET_50.fullmatch(term)
    if alias:
        if alias[2] or "联接" in term:
            if "场内" in subject:
                return []
            venue="otc"
        if not venue and selected:
            venue="otc" if selected.endswith(".OF") else "exchange"
        if not venue:
            venue="exchange"
        rows=[]
        for name,row in directory(store,venue=="otc"):
            if not re.search(r"中证海外中国互联网50etf(?!\d)",name):
                continue
            if venue=="otc":
                if "联接" not in name:
                    continue
                if alias[2]:
                    unit="usd" if alias[1] in ("美元","usd") else "cny"
                    if not name.endswith(alias[2]+unit):
                        continue
            elif row.get("index_code")!="H30533.CSI":
                continue
            rows.append(row)
        return sorted(rows,key=lambda r:(r["code"]!=selected,not r["name"].upper().endswith("CNY"),r["code"]))[:limit]
    code_match = re.fullmatch(r"(.*?)([0-9]{6})(\.(?:of|sz|sh))?",term)
    code = (code_match[2]+(code_match[3] or "")).upper() if code_match else ""
    needle = canonical(code_match[1] if code else term)
    if not code and (len(needle)<2 or needle in ("指数","公募","场外","场内","etf","基金")):
        return []
    # The published directory, not a historical set of ETF prefixes, determines
    # whether a fully qualified code belongs to a fund.
    if code and "." not in code and not (venue or "基金" in subject or selected and selected.startswith(code+".")):
        return []
    alt = re.sub(r"指数$","",needle)
    if alt in ("中国a50","中国a500"):
        alt=alt[2:]
    grouped = alt in ("a50","a500")
    linked = needle.endswith("联接") and "etf" not in needle
    alternate = needle[:-2]+"etf联接" if linked else ""
    ranked = []
    for otc in (True,False):
        if venue and (venue=="otc")!=otc:
            continue
        for name,row in directory(store,otc):
            ident = row["code"]
            if code and ident!=code and ident[:6]!=code:
                continue
            if needle and not token_hit(needle,name) and not (len(alt)>=2 and token_hit(alt,name)):
                if not (alternate and token_hit(alternate,name)) and (
                        not row.get("index_name") or alt!=canonical(row["index_name"])):
                    continue
            # 恒生前海 is an issuer, not a tracker of 恒生指数.
            if (alt=="恒生" and "恒生指数" not in name and "恒生etf" not in name
                    and canonical(row.get("index_name") or "").removesuffix("指数")!=alt):
                continue
            if code and ("." in code or not selected or selected==ident):
                return [row]
            shown = (context or {}).get("visible_fund_codes") or ()
            displayed = (not code and not grouped and alt==canonical((context or {}).get("fund_query") or "")
                         and ident in shown)
            rank = (name!=needle, shown.index(ident) if displayed else 10, not otc, "增强" in name, "联接" in name,
                    not name.endswith("a"), len(name),ident)
            ranked.append((rank,row))
    if (not code and not grouped and not FAMILY.search(alt) and
            re.match(r"^(?:中证|上证|国证|沪深|科创|创业|深证|北证|红利低波)",alt)):
        exact=[p for p in ranked if passive_name(alt,canonical(p[1]["name"])) or
               canonical(p[1].get("index_name") or "").removesuffix("指数")==alt]
        if exact:
            ranked=exact
    ranked.sort(key=lambda pair:pair[0])
    if not ranked:
        return []
    if code:
        return [ranked[0][1]]
    exact=[r for rank,r in ranked if not rank[0]]
    if not exact and not FAMILY.fullmatch(alt):
        exact=[r for _,r in ranked if canonical(_stem(r))==needle]
    if selected and (chosen:=next((r for r in (exact or [v for _,v in ranked]) if r["code"]==selected),None)):
        return [chosen]
    if exact:
        return exact[:limit]
    rows, seen = [],set()
    for _,row in ranked:
        stem = _stem(row)
        if stem not in seen:
            rows.append(row)
            seen.add(stem)
    if grouped:
        first = {family(r["name"]):r for r in reversed(rows) if family(r["name"])}
        lead = [first[v+alt.upper()] for v in A50_GROUPS if v+alt.upper() in first]
        rows = lead+[r for r in rows if r not in lead]
    return rows[:limit]


# Rebuild a short reference chain only from typed questions, never from a
# generated answer. Each lookup still reads the current, published snapshots.
FAMILY_TERM=r"(?:富时(?:中国)?|中证|国证|msci(?:中国)?|ftse(?:china)?)?a50(?:0)?"
SHARE_TERM=r"[0-9]{6}\.(?:of|sz|sh)"
PAIR_TERM=rf"(?:{FAMILY_TERM}|{SHARE_TERM})"
PAIR=re.compile(rf"({PAIR_TERM})(?:和|与|及|、|,|跟)({PAIR_TERM})")
EMPTY_SUBJECT=re.compile(r"(?:那(?:么)?|还有|再看下|再看看|最近|最新|现在|目前)?(?:它|这个|这只|这支|这只基金|该基金|这个指数)?的?")
BASE_INDEX=r"(?:上证|中证|沪深|科创|创业板|深证|恒生|标普|纳斯达克)[\d一二三四五六七八九十百千]{1,5}(?:指数)?"
SHORT_SELECTOR=re.compile(rf"(?:那(?:么)?|还有|再看看|再看下|再查下|换成|换到|比较一下)?"
                          rf"({PAIR_TERM}|{BASE_INDEX}|富时(?:中国)?|中证|国证|msci(?:中国)?|ftse(?:china)?|[0-9]{{6}}|场内|场外)(?:指数)?的?(?:呢|怎么样|是多少)?")
TRAILING_VENUE=re.compile(r"(?:在|你|去)?(场外|场内)(?:基金|公募)?(?:里面|里|中)?(?:就有|有|你找找|查一下|找找|看看|再查一下|再找找|再看看)")

# Consume only a full navigation hint; keep all extra analysis and history clauses.
VENUE_HINT=re.compile(
    r"(?:我(?:说|指|问)的(?:是)?|其实|就在|去|从|我在|在|请看|看看|你看下|你看看|请查下|你去)?"
    r"(场外|场内)(?:公募)?(?:基金)?(?:的)?(?:板块|列表|页面|那页|那一页|界面|栏目|这页|那里|那边)?(?:里面|里|上|中|下)?"
    r"(?:本来|应该|明明|其实)?(?:就|也|都)?(?:有|能查到|可以查到|能看到|可以看到|看到(?:了|有)|找到了|找一下|找找|看看|查一下|搜一下)?"
    r"(?:这个|这项|相关|该|对应的)?(?:数值|数据|指标|信息)?(?:的|了|啊|吧|呀|呢|吗)?"
    r"(?:[,。]?(?:你|请你)?(?:再|重新)(?:找|查|看|搜)(?:一下|下))?")
ASK_LOCATION=re.compile(r"^(?:那么?|再|我想|我想要|我希望)?(?:请你|你|帮我|请|麻烦你)?(?:帮我)?(?:看一下|查看|看看|看下|看一看|查一下|查查|查下|找一下|找找|搜下|搜索)?(?:在|从|去)?")


# A location can surround a query ("去…里面找", "找不到就到…查").
# Recognize the whole location clause, never delete an unparsed qualifier.
LOCATION_PREFIX = re.compile(
    r"^(?:(?:我(?:说|指|问)的是|你就|我在|在|到|去|从|上面|你去|请去|其实|就去|请到)?"
    r"(场内|场外)(?:公募)?(?:基金)?(?:的)?(?:板块|列表|界面|页面|那边|那页|那一页|栏目)?"
    r"(?:里面|里|上|中(?!证|国|概))?(?:的)?"
    r"(?:应该|就|也|明明|确实)?(?:有没有|看到|找到|查看|查找|查一查|看一看|看|找|查|搜|有)?"
    r"(?:一下|下|找|看|查)?(?:的|那个|那只)?)")
LOCATION_SUFFIX = re.compile(
    r"[,。;]?(?:如果)?(?:找不到|查不到|没有)?(?:的话)?(?:就|再)?(?:可以)?"
    r"(?:到|去|在|从)?(场外|场内)(?:公募)?(?:基金)?(?:的)?(?:板块|列表|页面|界面|那边|那)?"
    r"(?:里面|里|中|上)?(?:应该|明明|本来|也|就)?(?:可以|能)?"
    r"(?:看到|查到|找到|查看|找找|查查|查|找|看|搜|有)?(?:一下|下|的|吧|啊)?$")
FACT_FIELD=r"(?:股息(?:收益)?率|滚动市盈率|市盈率|市净率|pe(?:ttm)?|pb)"


def valuation_wording(q):
    """Normalize venue hints and conversational wrappers, keeping the original
    scope for any analysis, date, official source or mixed-venue question."""
    q=re.sub(r"(?<=pe)/(?=pb)|(?<=pb)/(?=pe)|(?<=股息率)/(?=p[eb])","、",q)
    q=re.sub(r"^([0-9]{6}(?:\.of)?)(?:这|那)一?只(?:基金)?的?(?=持仓)",r"\1基金",q)
    if not re.search("场外|场内",q) or re.search(
            r"历史|上周|上月|今年|去年|官方|指数公司|期货|期权|研报|公告|建议|分红|个股|股票代码",q):
        return q
    if len(re.findall("场外|场内",q))!=1:
        return q
    head=LOCATION_PREFIX.match(q)
    tail=LOCATION_SUFFIX.search(q) if not head else None
    if not head and not tail:
        return q
    body=q[head.end():] if head else q[:tail.start()]
    venue=(head or tail)[1]
    if not re.search(FACT_FIELD,body) or not re.search(r"[a-z0-9\u3400-\u9fff]{2,}",body):
        return q
    body=re.sub(r"了?[,。;](?:你|请)?(?:可以|能|可以请你)?(?:帮我)?(?:确认|核实|核对|查|找|看)(?:一下|下)?(?:吗|吧)?$","",body)
    body=re.sub(rf"[,。;](?:请|再)?(?:给我|帮我|提供|告诉我)(?={FACT_FIELD})","的",body)
    body=re.sub(r"^(?:那个|那只|这个|这只|的)(?=.{2,})","",body)
    if re.search("[?,。;]",body) or re.match(FACT_FIELD,body) or re.match(r"(?:的|基金)?持仓"+FACT_FIELD,body):
        return q
    if (venue=="场内" and ".of" in body) or (venue=="场外" and re.search(r"\.(?:sz|sh)",body)):
        return q
    return venue+"基金"+body


# A follow-up may only change where to look, or which metric to read.
# Reuse one typed subject. Never infer a ticker from an assistant response,
# an unrelated current selection or an unqualified six-digit number.
LOCATION_REPLY=re.compile(
    rf"(?:我(?:说|指|问)的是|你(?:去|在)?|在|去|到|从)?(场内|场外)?(?:公募)?基金"
    rf"(?:板块|那边|页面|列表|界面)?(?:里面|里|中|上)?(?:有没有|查一下|找找|看看|有没有数据|能查到吗|公布的|显示的|的)?"
    rf"(持仓)?({FACT_FIELD})?(?:是?多少|有没有)?(?:呢|吗|啊|吧)?")
TRACK_NAME=rf"(?:{FAMILY_TERM}|{BASE_INDEX}|红利低波(?:动)?|(?:中证|上证|国证|深证|恒生)[\u3400-\u9fff]{{2,10}})"
LOCATION_TARGET=re.compile(rf"(?:(场外|场内)?基金)?({TRACK_NAME}|{SHARE_TERM})(?:指数)?(?:场内基金|场外基金|基金)?(?:的)?(持仓)?")
VALUATIONS={"股息率","市盈率","滚动市盈率","市净率","估值"}
SHARE_FACT=re.compile(
    rf"(今天|今日|当日)?(?:那么?|还有|再看看|再看下|目前|现在|最新)?(?:({SHARE_TERM})(?:这只基金|基金|etf)?|"
    r"(当前页面的基金|当前基金|当前标的|选中的基金|这只基金|这支基金|这只etf|该基金|这个基金|这只|基金|它))?的?"
    r"(披露股票持仓|披露持仓|股票持仓|持仓|跟踪的?指数|对应指数|基准指数|指数)?的?(今天|今日|当日)?的?(.+)")
YIELD_REPLY=(r"(?:那|那么)?(?:这个|它|这个数|该数值|这个股息率|刚才的股息率)?(?:的|是)?"
             r"(?:怎么来的|怎么算的?|怎么计算的?|如何计算的?|(?:计算)?公式(?:呢|是什么)?)")
YIELD_METHOD=r"股息(?:收益)?率(?:ttm)?(?:的|是)?(?:计算方法|计算公式|公式|怎么算|怎么计算|如何计算|怎么算出来)(?:的)?"


def location_followup(q,previous):
    if not previous or previous[2] or not set(previous[1])<=VALUATIONS:
        return None
    hint=VENUE_HINT.fullmatch(q)
    location=re.sub(rf"^(场内|场外)(?=的?(?:持仓)?{FACT_FIELD})",r"\1基金",q)
    reply=LOCATION_REPLY.fullmatch(location)
    if not hint and not reply:
        return None
    subject=previous[0]
    last=LOCATION_TARGET.fullmatch(subject)
    if (not last or re.search("和|与|比较|预测|期货|官方|本月|股票|分红|行业|上周|历史|报告|之前|去年",subject)
            or q=="基金"):
        return None
    term=last[2]
    venue=(hint and hint[1]) or (reply and reply[1]) or last[1] or ""
    if re.fullmatch(SHARE_TERM,term) and venue and (venue=="场外")!=term.endswith(".of"):
        return None
    fields=reply[3] if reply and reply[3] else "和".join(previous[1])
    held=last[3] or (reply and reply[2]) or ""
    return venue+"基金"+term+"的"+held+fields


def spoken_fact(q):
    """Only rewrite complete factual phrases. Keep dates and analysis clauses."""
    q=re.sub(r"a五十(?![0-9〇零一二三四五六七八九十百千万])","a50",q)
    # Keep semantic qualifiers (date, basis, opinion) intact. Only consume
    # polite wrappers and complete requests for a numerical reading.
    q=re.sub(r"^(?:能(?:不能)?(?:请你|帮忙|帮我)|可否(?:帮忙|帮我)?)(?=看|查|找|搜)","",q)
    q=re.sub(r"^(?:我想)?问(?:一下|下)","",q)
    q=re.sub(r"^我想看(?!看|下|一)","",q)
    q=ASK_LOCATION.sub("",q,count=1)
    q=re.sub(rf"({FACT_FIELD})(?:具体|到底|究竟)(?=(?:有|是)?多少(?:呢|啊|吗)?$)",r"\1",q)
    q=re.sub(rf"({FACT_FIELD})\((场外|场内)(?:公募)?基金\)$",r"\1,\2基金",q)
    q=re.sub(rf"[,;](?:主要|重点)(?:是|看)(?={FACT_FIELD}(?:是?多少)?$)","的",q)
    if venue:=re.fullmatch(rf"({TRACK_NAME})(?:指数)?[,;](场内|场外)(?:公募)?基金(?:里面|里|中|上)(?:就|也)?有(?:的)?({FACT_FIELD})",q):
        return venue[2]+"基金"+venue[1]+"的"+venue[3]
    if marked:=re.fullmatch(rf"场外(?:公募)?基金的?(持仓)?({FACT_FIELD})(?:是?多少)?[,;:]?(?:基金)?代码(?:是|为|:)?([0-9]{{6}})(?:\.of)?",q):
        return marked[3]+".of的"+(marked[1] or "")+marked[2]
    if re.fullmatch(rf"(?:有没有)?({FAMILY_TERM}|{BASE_INDEX}|{SHARE_TERM})(?:指数|基金)?的?估值(?:数据|指标)",q):
        return q.removeprefix("有没有").removesuffix("数据").removesuffix("指标")
    if paired:=re.fullmatch(rf"({FAMILY_TERM})(?:基金)?(和|与|及|、)({FAMILY_TERM})基金的?({FACT_FIELD})(?:是?多少)?",q):
        return "".join(paired.groups())
    q=re.sub(rf"({FACT_FIELD})[,;]?(?:能|可以)?(?:给我|给个|告诉我)(?:一个|个)?具体(?:数字|数值|数据)(?:吗|吧)?$",r"\1",q)
    head=re.split("[,;:]",q,maxsplit=1)[0]
    if len(head)<len(q) and not re.search(FACT_FIELD,head):
        q=re.sub(rf"[,;:](?=(?:的|持仓)?{FACT_FIELD})","的",q,count=1)
    return re.sub(rf"(?<=基金)(?:里面|里)(?=的?(?:持仓)?{FACT_FIELD})","",q)


def fund_wording(text, previous):
    q=plain(text)
    if len(q)>140 or not re.search(r"股息|分红收益率|市净率|市盈率|估值|场外|场内|基金|pe|pb",q):
        return q
    q=spoken_fact(q)
    if clarified:=location_followup(q,previous):
        return clarified
    q=valuation_wording(q)
    if location:=re.fullmatch(rf"({FAMILY_TERM})(?:指数)?(?:目前|现在|最新)?(?:在|的)(场外|场内)(?:基金)?(?:页面|列表)?"
                              r"(?:里|上|中)?(?:显示|提供|能查到)?的?(股息(?:收益)?率|市盈率|市净率|pe|pb)(?:是?多少)?",q):
        return location[2]+"基金"+location[1]+"的"+location[3]
    clauses=re.split("[,?。!;]+",q)
    if len(clauses) in (2,3):
        hints=[VENUE_HINT.fullmatch(c) for c in clauses]
        places={m[1] for m in hints if m}
        remaining=[plain(c) for c,m in zip(clauses,hints) if not m]
        if (len(places)==len(remaining)==1 and not re.search(r"场内|场外|官方|历史|期货|研报|公告",remaining[0])
                and re.fullmatch(rf"(?:{FAMILY_TERM}|{BASE_INDEX}|{SHARE_TERM})(?:指数|基金)?(?:目前|现在|最新)?的?(?:持仓)?"
                                 r"(?:股息(?:收益)?率|市净率|市盈率|pe|pb)(?:是?多少)?(?:呢|吗)?",remaining[0])):
            return next(iter(places))+"基金"+remaining[0]
        if (len(clauses)==2 and re.fullmatch(rf"(?:场外|场内)(?:基金)?(?:里)?有{FAMILY_TERM}",clauses[0])
                and (fields:=fields_of(ASK_LOCATION.sub("",clauses[1],count=1)))):
            return clauses[0].replace("里有","").replace("有","")+"的"+"和".join(fields)
    if hit:=re.fullmatch(rf"({FAMILY_TERM})的?(股息(?:收益)?率|市盈率|市净率)(?:和|与|跟)({FAMILY_TERM})(?:的?\2)?(?:分别|各自)?是?多少",q):
        return hit[1]+"和"+hit[3]+"的"+hit[2]
    return re.sub(r"^(场外|场内)(?:基金)?(?:页面|板块|列表)?(?:里|里面)?(?:应该|就|也|明明)?有的?(?=a50|中证|国证|富时|msci|ftse)",r"\1基金",q)


def reference_step(text, previous):
    q=fund_wording(text,previous)
    if not q or len(q)>120:
        return None
    q=re.sub(r"^(?:我想(?:知道|了解|看看|看下|问下)|能不能查一下|能帮我查一下)","",q)
    q=re.sub(r"分红收益率|股息率(?:\(ttm\)|ttm)","股息率",q)
    if reverse:=re.fullmatch(rf"(股息率|股息收益率|市净率|市盈率|pe|pb)[,，:]?({PAIR_TERM}|{BASE_INDEX})",q):
        q=reverse[2]+reverse[1]
    if previous and not previous[2]:
        subject,fields,_=previous
        if shorthand:=re.fullmatch(r"(?:那(?:么)?|还有|再看下|再看看|最近|最新|现在|目前)?(?:它|这个|这只|这支|这只基金|该基金|这个指数)?的?(.+)",q):
            wanted=fields_of(shorthand[1])
            if wanted and not re.search("今天|今日|昨日|昨天|本周|上周",q):
                return subject,wanted,False
        if (re.fullmatch(r"(?:那|它的?)?(?:具体|实际)(?:数值|数字|读数)(?:是多少|呢|多少)?",q)
                and LOCATION_TARGET.fullmatch(subject) and set(fields)<=VALUATIONS):
            return previous
        selection=re.sub(r"^(?:我是说|我(?:说|指|问)的(?:是)?|指的是)","",q)
        selection=re.sub(r"(?:那(?:一个|个|只)|这(?:一个|个|只))$","",selection)
        if selector:=SHORT_SELECTOR.fullmatch(selection):
            value=selector[1]
            family_term=FAMILY.search(canonical(subject))
            if value in ("场内","场外"):
                if family_term and not PAIR.fullmatch(subject):
                    return value+"基金"+family_term[0],fields,False
                return None
            if value.isdecimal():
                if len(value)!=6 or not (family_term or subject.endswith(".of") or "场外" in subject):
                    return None
                value+=".of"
            if not re.fullmatch(rf"{BASE_INDEX}|{PAIR_TERM}",value):
                if not family_term or PAIR.fullmatch(subject):
                    return None
                value+="a"+family_term[2]
            if "场内" in subject and FAMILY.search(value):
                value="场内基金"+value
            return value,fields,False
        if (venue:=TRAILING_VENUE.fullmatch(q)) and (family_term:=FAMILY.search(canonical(subject))):
            if not PAIR.fullmatch(subject):
                return venue[1]+"基金"+family_term[0],fields,False
        if pair:=re.fullmatch(rf"({PAIR_TERM}(?:和|与|跟|及|、|,){PAIR_TERM})(?:的)?(?:分别|各自|各)?(?:是多少|呢)",q):
            return pair[1],fields,False
    parsed=instrument_request(q)
    if not parsed or parsed[2] or EMPTY_SUBJECT.fullmatch(parsed[0]) or re.search(
            r"这页|页面|所选|当前标的|上次|第[一二三四\d]|去年|上月|本月|期货|合约|官方|以前|原文|报告|为什么|原因|会不会",q):
        return None
    if parsed[0] in ("恒生","恒指","纳指100","纳斯达克100") and set(parsed[1])<=VALUATIONS:
        return ("恒生指数" if parsed[0].startswith("恒") else "纳斯达克100指数"),parsed[1],False
    return parsed


def group_mode(q,previous):
    if (not previous or previous[2] or previous[1]!=["股息率"] or not re.fullmatch(
            r"(?:场外基金)?a500?(?:指数|基金)?(?:持仓)?",previous[0])):
        return None
    if re.fullmatch(r"(?:那|它们|他们|这几个)?(?:最高和最低|最高最低)?(?:相?差多少|差几个点|差距多大|谁最高|哪个最高)(?:呢)?",q):
        return "spread"
    if re.fullmatch(r"(?:那(?:么)?)?(?:它们|他们|这几个|这些|这几只基金)?(?:的?股息率)?"
                    r"(?:为什么|为何|怎么)(?:会)?(?:有差异|不同|不一样|相差这么多|差这么多|差异这么大)(?:呢)?",q):
        return "explain_spread"


def typed_focus(history):
    result=None
    for row in [r for r in history or [] if r.get("role")=="user"][-6:]:
        if result and result[1]==["股息率"]:
            if re.fullmatch(YIELD_REPLY,plain(row["text"])):
                continue
            if result[0].isdigit():
                from research_valuation_match import _numbered_reply
                if switch:=_numbered_reply(row["text"],result):
                    result=switch
                    continue
        if not group_mode(plain(row["text"]),result):
            result=reference_step(row["text"],result)
    return result


def inquiry(question, history):
    """Return a referenced instrument and, when explicit, a numerical comparison."""
    q=plain(question)
    if len(q)>120:
        return None,None
    previous=typed_focus(history)
    q=fund_wording(q,previous)
    if verify:=re.fullmatch(r"(.*?)(?:的)?(?:持仓)?股息(?:收益)?率(?:是不是|是否为|为|是|大概是|约为)(\d{1,3}(?:\.\d{1,4})?)%(?:对吗|吗|对不对|吧)?",q):
        base=verify[1] or (previous[0] if previous and previous[1]==["股息率"] else "")
        if base and not re.search(r"昨天|昨日|上周|明天|去年|上月|[0-9]月|历史|期货|分红|预测|官方",base):
            return (base+("持仓" if "持仓" in q else ""),["股息率"],False),("check",verify[2])
    if group:=group_mode(q,previous):
        return previous,group
    if re.fullmatch(r"(?:它们|这两个|这俩|这两只|两者|他们)(?:的股息率)?(?:相?差多少|差几个点|哪个高|谁高|差距多大)",q):
        if previous and PAIR.fullmatch(previous[0]) and previous[1]==["股息率"]:
            return previous,"spread"
    if re.fullmatch(r"(?:那|这个|它的?)?(?:历史分位|历史分位数|历史百分位)(?:呢|是多少)?",q):
        if previous and previous[1]==["股息率"]:
            return previous,"percentile"
    if match:=re.fullmatch(r"(.+?股息(?:收益)?率)(?:的|在)?(?:历史分位(?:数)?|历史百分位|历史什么水平|历史处于什么水平|历史上什么水平|历史上?处于什么(?:位置|水平)|历史上?在什么位置)(?:呢|是多少|多少)?",q):
        return reference_step(match[1],previous),"percentile"
    if match:=re.fullmatch(r"(.+?)(?:的|的持仓|持仓)?股息(?:收益)?率(?:相?差多少|差几个点|哪个高|谁高|差距多大)",q):
        subject=match[1]
        if PAIR.fullmatch(subject) or subject in ("a50","a500"):
            return (subject,["股息率"],False),"spread"
    if match:=re.fullmatch(rf"({PAIR_TERM}(?:和|与|及|、|,|跟){PAIR_TERM})[,。]?(?:到底|究竟)?(?:哪个|哪个的|谁的?)(?:持仓)?股息(?:收益)?率(?:最高|更高|高)",q):
        return (match[1],["股息率"],False),"spread"
    if match:=re.fullmatch(rf"({FAMILY_TERM}|{SHARE_TERM})(?:指数|基金)?(?:现在|目前)?的?(?:持仓)?股息(?:收益)?率(?:现在|目前)?(?:算高吗|高吗|高不高|处在什么水平)",q):
        return (match[1],["股息率"],False),"percentile"
    if match:=re.fullmatch(r"(a500?)(?:的|中|里|里面)?(?:哪个|谁的?)(?:持仓)?股息(?:收益)?率(?:最高|更高|高)",q):
        return (match[1],["股息率"],False),"spread"
    if previous and previous[1]==["股息率"] and re.fullmatch(YIELD_REPLY,q):
        return previous,"formula"
    return reference_step(q,previous),None


def ask_for_fund(question, parsed, context, history):
    """Only direct, latest facts. Never silently downgrade an analysis or a
    dated question to a single current quote."""
    q=plain(question)
    if len(q)>140:
        return None
    last=next((r["text"] for r in reversed(history or []) if r.get("role")=="user"),"")
    if not parsed:
        revised = re.sub(r"股息率(?:\(ttm\)|ttm|有(?=多少)|是几个点|最新(?=是多少)|目前(?=是多少))", "股息率", q)
        revised = re.sub(r"多少了$","多少",revised)
        revised = re.sub(r"[,?]?(?:再)?(?:找|查|看)(?:一下|下|找|查)$","",revised)
        revised = re.sub(r"^有没有","",revised)
        revised = revised.replace("分红收益率","股息率")
        revised = re.sub(r"^(?:比较|对比)(?:一下|下)?","",revised)
        revised = re.sub(r"对比$","",revised)
        if revised!=q:
            parsed=instrument_request(revised)
        short = re.sub(r"[,?。]?(?:是不是)?(?:在|从|去)?场外(?:基金|公募)(?:里面|里|中)?(?:就)?(?:找|查|看|有)?(?:一下|下)?$", "", revised)
        if short != revised:
            item=instrument_request(short or last)
            if item and (short or (not item[2] and FAMILY.search(item[0]))):
                parsed=("场外基金"+item[0],*item[1:])
        if not parsed and context.get("page") in ("funds","otc-funds") and (fields:=fields_of(q)):
            parsed=("当前基金",fields,False)
        if not parsed and (f:=re.fullmatch(
                r"(?:那么?|再看下|换成)?((?:富时(?:中国)?|中证|国证|msci(?:中国)?|ftse(?:china)?)(?:a50(?:0)?)?|a50(?:0)?|[0-9]{6}\.of)(?:指数)?的?呢",q)):
            prev=instrument_request(last)
            if prev and not prev[2] and (family_term:=FAMILY.search(prev[0])):
                parsed=(f[1] if FAMILY.search(f[1]) or f[1].endswith(".of") else f[1]+"a"+family_term[2],
                        prev[1],False)
    if not parsed:
        return None
    subject,fields,today=parsed
    if subject in ("那它","它","那这个","这只","这只基金","这支基金","该基金") and not context.get("fund_code"):
        prior=instrument_request(last)
        if prior and not prior[2] and not re.search("和|与|比较|对比",prior[0]):
            subject=prior[0]
    direct=bool(re.search(r"基金|etf|场外|场内|联接|\.of\b",subject))
    if not direct and _index_name(subject) and set(fields)<=VALUATIONS:
        return None
    direct=direct or bool(re.search(r"a50(?:0)?(?!\d)|中概互联|中国互联网50(?!\d)",subject))
    direct=direct or (context.get("page") in ("funds","otc-funds")
                       and not re.search(r"股票|板块|个股",subject))
    direct=direct or bool({"净值","规模","折溢价率"} & set(fields))
    if re.search(r"官方|指数公司|指数发布|指数本身|官方发布|官网",subject):
        return None
    direct=direct or bool(re.search(r"联接|指数增强|指数[－-]?[aceiy]$|(?:混合|股票|债券|货币)[－-]?[abceiy]$",subject))
    if not direct or re.search(r"分红率|股利支付|份额分红|基金分红|个股|股票代码|期货|合约|收益预测|未来|年初|昨日|去年|上月",subject):
        return None
    if any(f not in FIELDS and f not in ("价格","收盘","涨跌幅","规模","估值","行情") for f in fields):
        return None
    return subject,fields,today


def _index_name(term):
    if not term.endswith("指数") or re.search("基金|etf|场内|场外|持仓",term):
        return False
    if FAMILY.search(term):
        return bool(family(term) and re.fullmatch(FAMILY_TERM+"指数",term))
    return True


def related_holdings(store, parsed):
    """After a true index lookup, allow an explicitly labelled, matched portfolio."""
    if not parsed:
        return None
    name,fields,today=parsed
    if len(fields)!=1 or fields[0] not in ("市盈率","股息率","市净率","滚动市盈率"):
        return None
    term=canonical(name)
    if FAMILY.search(term):
        if not _index_name(term):
            return None
    elif not re.fullmatch(r"(?:中证|上证|国证|沪深|科创|深证|北证|创业板|红利低波)[\w]{0,20}",term):
        return None
    if len(term)<4 or re.search(r"官方|官网|发布|公司|本身|期货|历史|上月|去年|股票|行业|政策|板块|原文|公告|研报",term):
        return None
    rows=[r for r in matches(store,term,{},venue="otc",limit=12)
          if passive_name(term,canonical(r["name"]))]
    if not rows:
        return None
    result=lookup_answer(store,(name+"持仓",fields,today),{},prepared=rows)
    if result and result[1] and "暂缺" not in result[0] and "暂无同日" not in result[0]:
        return "站内暂缺该指数的直接读数。相关场外基金披露如下。\n"+result[0],result[1]
    return None


def _date(value):
    day=date_of(value)
    try:
        return date.fromisoformat(day).isoformat() if day else ""
    except ValueError:
        return ""


def _latest_nav(row,metrics,limit):
    """Use a disclosure only for its own date. Never pair it with another class's filing."""
    metric=metrics.get("unit_nav",{})
    stamp=_date(row.get("nav_date"))
    ann=_date(row.get("ann_date"))
    start=_date(row.get("found_date"))
    valid=(stamp and start<=stamp<=limit and (not row.get("ann_date") or stamp<=ann<=limit))
    if metric and (metric.get("as_of","")<start or metric.get("value",0)<=0
                   or stamp and not valid and metric["as_of"]==stamp):
        metric={}
    if valid and number(row.get("nav")) and row["nav"]>0 and stamp>=metric.get("as_of",""):
        return {"as_of":stamp,"value":row["nav"],"ann_date":ann}
    return metric


def exact_shares(store, code, context, *, venue=""):
    """Resolve a fund identifier against published shares, including dual listings."""
    code = code.upper()
    suffix = code[6:]
    kinds = {"场内":False,"场外":True}
    if suffix and (not CODE.fullmatch(code) or venue in kinds and kinds[venue]!=(suffix==".OF")):
        return []
    if not suffix and not re.fullmatch("[0-9]{6}",code):
        return []
    rows = []
    for otc in (False,True):
        if suffix and otc!=(suffix==".OF") or venue in kinds and kinds[venue]!=otc:
            continue
        rows.extend(row for _,row in directory(store,otc)
                    if row["code"]==code or not suffix and row["code"][:6]==code)
    if len(rows)>1:
        selected=context.get("fund_code")
        match=[r for r in rows if r["code"]==selected]
        if len(match)==1:
            return match
        if context.get("page") in ("funds","otc-funds"):
            return [r for r in rows if r["code"].endswith(".OF")==(context["page"]=="otc-funds")]
    return rows


SHARE_QUERY = re.compile(
    r"(?:那么?|还有|最新|当前|目前)?(?P<venue>场内|场外)?(?:公募)?(?:基金)?"
    r"(?:(?P<code>[0-9]{6}(?:\.(?:of|sz|sh))?)(?:这只基金|基金|etf)?|"
    r"(?P<pointer>这只基金|当前页面的基金|当前基金|这支基金|这个基金|该基金|这只etf|这只|它))?"
    r"(?:的)?(?:最新|最近一次|目前)?(?:的)?(?P<term>.+)")
NAV_TERMS = {"单位净值":"nav","净值":"nav","累计净值":"accum","累积净值":"accum",
             "净值公告日":"ann","净值公告日期":"ann","净值披露日期":"ann","净值披露日":"ann",
             "净值所属日":"stamp","净值所属日期":"stamp","净值日期":"stamp",
             "成立日期":"founded","成立日":"founded","上市日":"listed","上市日期":"listed",
             "上市时间":"listed","成立时间":"founded"}


def _disclosure_query(text):
    q=plain(text)
    if len(q)>95 or not (found:=SHARE_QUERY.fullmatch(q)):
        return None
    tail=re.sub(r"(?:各|分别)?(?:是|为)?(?:多少|几号|哪天|哪一天|什么时候)?(?:呢|啊|呀|吗)?$","",found["term"])
    tail=re.sub(r"^(?:单位)?净值(?:披露|更新|公布)?(?:到|截至|截止到|截至到)(?:了)?$","净值所属日",tail)
    tail=re.sub(r"^(?:单位)?净值(?:是)?(?:哪天|哪一天|几号|什么时候)的$","净值所属日",tail)
    tail=re.sub(r"^(?:单位)?净值(?:是)?(?:哪天|哪一天|几号|什么时候)(?:公告|披露|公布)的?$","净值公告日",tail)
    tail=re.sub(r"^(?:是)?(?:何时|哪天|几号|哪一天|什么时候)(上市|成立)的?$",r"\1日期",tail)
    fields=[NAV_TERMS.get(k) for k in re.split("、|和|与|以及|,|及",tail)]
    if tail in ("公告日期","公告日","披露日期","披露日") and not found["code"]:
        fields=["follow_ann"]
    if None in fields or not 1<=len(fields)<=4:
        return None
    return found,fields


CASH_TERM = r"(?:(?:7|七)日年化(?:收益率|收益)?|(?:每)?(?:百|万|百万)份(?:已实现)?收益|已实现收益)"
CASH_FACT = re.compile(
    r"^(?:我想知道|帮我查一下|查询)?(?P<subject>[\w\-.\u00b7]{0,48}?)(?:的)?(?:目前|最新|最近一次|当前)?"
    rf"(?P<terms>{CASH_TERM}(?:(?:、|及|和|与|以及){CASH_TERM})?)(?:是|有|为)?(?:多少|几个点|几点几)?(?:呢|啊)?$")
SHARE_UNITS = {100:"每百份",10000:"每万份",1000000:"每百万份"}


def money_snapshot(store,row,requested=None):
    packet=store.load(store.out,"money-fund-yields.json")
    if packet.get("schema")!=1 or packet.get("source")!="csrc_eid" or not isinstance(packet.get("items"),dict):
        return {}
    cash=packet["items"].get(row.get("code"))
    if not isinstance(cash,dict):
        return {}
    day=_date(cash.get("day"))
    if not day or not _date(row.get("found_date"))<=day<=store.now.date().isoformat() or requested and requested!=day:
        return {}
    details={}
    if number(cash.get("annual_pct")):
        details["seven_day_annualized_pct"]=cash["annual_pct"]
    shares=cash.get("shares")
    if type(shares) is int and shares in SHARE_UNITS and number(cash.get("income")):
        details.update(realized_income_cny=cash["income"],income_per_shares=shares)
    if details:
        details.update(as_of=day,source="证监会基金电子披露网站")
    return details


def money_answer(store,question,context):
    q=plain(question)
    if not re.search(r"(?:7|七)日年化|份(?:已实现)?收益|已实现收益",q):
        return None
    match=CASH_FACT.fullmatch(q)
    if not match:
        return None
    subject=match["subject"]
    if subject in ("","它","这只","这只基金","该基金","这支基金","本页","这个基金","当前基金","本页基金","当前页面的基金"):
        if context.get("page") not in ("funds","otc-funds"):
            return None
        subject=context.get("fund_code") or ""
    if not subject:
        return None
    if re.fullmatch(r"[0-9]{6}(?:\.(?:of|sh|sz))?",subject,re.I):
        rows=exact_shares(store,subject,context)
    else:
        target=canonical(subject)
        if len(target)<3:
            return None
        rows=[row for otc in (True,False) for name,row in directory(store,otc)
              if target==name or (target=="余额宝" and name=="天弘余额宝货币")]
    if len(rows)!=1:
        return None
    row=rows[0]
    cash=money_snapshot(store,row)
    if not cash:
        return None
    terms=match["terms"]
    facts=[]
    if "年化" in terms:
        rate=cash.get("seven_day_annualized_pct")
        facts.append(f"七日年化收益率 {rate:.4f}%" if rate is not None else "七日年化收益率待披露")
    if "份收益" in terms or "已实现收益" in terms:
        shares=cash.get("income_per_shares")
        facts.append(f"{SHARE_UNITS[shares]}已实现收益 {cash['realized_income_cny']:.4f} 元"
                     if shares else "已实现收益待披露")
    code,day=row["code"],cash["as_of"]
    label=row["name"]+"（"+code+"）"
    return label+" · "+day+"\n"+"，".join(facts)+"。[1]",[
        dict(ref=1,label=label,href=fund_href(code),count=1,date=day)]


def disclosure_answer(store,question,context,history):
    """A valuation date, announcement date and listing date are different events."""
    if value:=money_answer(store,question,context):
        return value
    current=_disclosure_query(question)
    if not current or current[1]==["nav"]:
        return None
    found,fields=current
    code,venue=found["code"],found["venue"] or ""
    selected=context.get("fund_code") if context.get("page") in ("funds","otc-funds") else None
    prior=None
    if not code and found["pointer"] in (None,"它"):
        # A bare follow-up can inherit only an unambiguous user reference, never
        # a code in generated prose, or a different subject earlier in the chat.
        for text in [r["text"] for r in history or [] if r.get("role")=="user"][-6:]:
            old=_disclosure_query(text)
            if not old or not set(old[1])<={"nav","stamp","ann","accum","follow_ann"}:
                prior=None
                continue
            if old[0]["code"]:
                prior=old[0]["code"],old[0]["venue"] or ""
            elif (old[0]["pointer"] not in (None,"它") or (not prior and selected and "follow_ann" not in old[1])):
                prior=(selected,"") if selected else None
        if prior:
            code=prior[0]
            venue=venue or prior[1]
    if "follow_ann" in fields:
        if not prior:
            return None
        fields=["ann"]
    code=code or selected
    if not code:
        return None
    if (set(fields)<={"listed","founded"} and not (venue or "基金" in question
            or CODE.fullmatch(code.upper()) or context.get("page") in ("funds","otc-funds"))):
        return None
    rows=exact_shares(store,code,context,venue=venue)
    if len(rows)>1:
        return "该代码有多个基金份额，请指定完整代码或场内、场外。",[]
    if not rows:
        return None
    row=rows[0]
    code=row["code"]
    limit=store.now.date().isoformat()
    founded=_date(row.get("found_date"))
    listed=_date(row.get("list_date"))
    stamp=_date(row.get("nav_date"))
    announced=_date(row.get("ann_date"))
    valid=bool(stamp and founded<=stamp<=limit and (not row.get("ann_date") or stamp<=announced<=limit))
    def positive(x):
        return number(x) and x>0
    values=[]
    dates=[]
    if set(fields)&{"stamp","nav","ann","accum"}:
        nav=_latest_nav(row,_published(store,code),limit)
        if set(fields)&{"nav","stamp"}:
            if nav:
                values.append(f'{nav["as_of"]} 单位净值 {nav["value"]:.4f}')
                dates.append(nav["as_of"])
            else:
                values.append("暂无已核实的单位净值")
        if "accum" in fields:
            if valid and positive(row.get("accum_nav")):
                values.append(("" if stamp in dates else stamp+" ")+f'累计净值 {row["accum_nav"]:.4f}')
                dates.append(stamp)
            else:
                values.append("暂无已核实的累计净值")
        if (stamp in dates and row.get("nav_source")=="csrc_eid"
                and (not nav or nav.get("as_of")==stamp)):
            values.append("来源为证监会基金电子披露网站")
        if "ann" in fields or "stamp" in fields and nav.get("ann_date"):
            stamp=nav.get("as_of","")
            announced=_date(nav.get("ann_date"))
            if stamp and stamp<=announced<=limit:
                values.append(f"净值公告日 {announced}"+(f"（净值所属日 {stamp}）" if stamp not in dates else ""))
                dates.append(announced)
            else:
                values.append("暂无可核实的净值公告日")
    if "founded" in fields:
        if founded and founded<=limit:
            values.append("成立日 "+founded)
            dates.append(founded)
        else:
            values.append("成立日期待披露")
    if "listed" in fields:
        if code.endswith(".OF"):
            values.append("该场外份额不适用上市日期")
        elif listed and founded<=listed<=limit:
            values.append("上市日 "+listed)
            dates.append(listed)
        else:
            values.append("上市日期待披露")
    label=row["name"]+"（"+code+"）"
    return label+"\n"+"，".join(values)+"。[1]",[dict(ref=1,label=label,href=fund_href(code),count=1,date=max(dates,default=""))]


def _published(store,code,day=None,*,official=False):
    """One latest, public reading per metric. Filing dates and valuation dates differ."""
    target=store.now.date().isoformat()
    metrics={}
    for m in profile(store,code).get("metrics",[]):
        key=m.get("key")
        stamp=_date(m.get("as_of"))
        if (not isinstance(key,str) or not number(m.get("value"))
                or not stamp or stamp>target or (day and day!=stamp)):
            continue
        if any(m.get(k) and not (""<_date(m[k])<=target) for k in ("ann_date","report_date")):
            continue
        if key in HOLDINGS and not (_date(m.get("report_date"))<=(_date(m.get("ann_date")) or stamp)<=stamp):
            continue
        if key not in metrics or stamp>metrics[key]["as_of"]:
            metrics[key]={**m,"as_of":stamp}
    supplement=curves.readings(store,code,day,official=official)
    # The index issuer wins a same-day conflict. Do not displace a newer
    # original market P/E with an older or extrapolated value of the same type.
    pe=supplement.get("benchmark_issuer_pe_ttm")
    direct=metrics.get("benchmark_pe_ttm")
    if pe and direct and (direct["as_of"]>pe["as_of"] or (direct["as_of"]==pe["as_of"] and pe["estimated"])):
        supplement.pop("benchmark_issuer_pe_ttm")
    metrics.update(supplement)
    return metrics


def _ambiguous(found):
    if len(found)>1 and len({canonical(_stem(r)) for r in found})==1:
        refs=[dict(ref=i,label=r["name"]+" · "+r["code"],href=fund_href(r["code"]),count=1,date="")
              for i,r in enumerate(found[:4],1)]
        return "匹配到多个基金份额，请指定代码。\n"+"\n".join(f'{r["label"]} [{r["ref"]}]' for r in refs),refs


def lookup_answer(store, parsed, context, *, mode=None, prepared=None, holdings_only=False, benchmark_only=False):
    subject,fields,today=parsed
    pair=PAIR.fullmatch(subject)
    if prepared is not None:
        found=prepared
    elif not (pair or holdings_only or mode) and _index_name(subject) and set(fields)<=VALUATIONS:
        return index_facts(store,parsed) or (None if benchmark_only else related_holdings(store,parsed))
    elif pair:
        names = pair.groups()
        # Compare like for like when both unqualified abbreviations are used.
        if set(names)=={"a50","a500"}:
            names=tuple("中证"+name for name in names)
        elif any(not family(name) and not re.fullmatch(SHARE_TERM,name) for name in names):
            return None
        candidates=[matches(store,name,context,limit=1) for name in names]
        if not all(candidates) or candidates[0]==candidates[1]:
            return None
        found=[rows[0] for rows in candidates]
    else:
        found=matches(store,subject,context,limit=8)
    if not found:
        return None
    if not pair and (choice:=_ambiguous(found)):
        return choice
    if "行情" in fields or "价格" in fields or "收盘" in fields or "涨跌幅" in fields:
        # An index price cannot be substituted with a linked fund's NAV.
        if not (CODE.fullmatch(subject.upper()) or re.search(r"基金|\.of|etf|场内|场外",subject) or context.get("fund_code")):
            return None
    target=store.now.date().isoformat()
    day=target if today else None
    fields=list(dict.fromkeys(k for f in fields for k in (("市盈率","市净率") if f=="估值" else
                    ("收盘","涨跌幅") if f=="行情" else (f,))))
    proxy_only = "持仓" in subject or holdings_only
    folded=canonical(subject)
    broad=bool(pair or FAMILY.search(folded) and not family(folded))
    one=len(found)==1
    lines,refs,dates,periods=[],[],set(),set()
    used=set()
    holding=False
    only_holding_yield=fields==["股息率"]
    yields=[]
    for row in found:
        title,code=row["name"],row["code"]
        group=family(title)
        if broad and not pair and group and group in used:
            continue
        metrics=_published(store,code,day)
        parts,seen=[],set()
        def put(stamp,text):
            d=_date(stamp)
            if not d or d>target or day and day!=d:
                return False
            seen.add(d)
            parts.append((d,text))
            return True
        for field in fields:
            if field=="净值":
                from fund_valuation import nav_unit
                nav=_latest_nav(row,metrics,target)
                unit=nav_unit(code,title)
                if unit=="披露币种/份":
                    unit="（每份，按披露币种）"
                if nav and put(nav["as_of"],f'单位净值 {nav["value"]:.4f}{unit}'):
                    continue
            field_key={"规模":("aum_cny","aum_date","规模","亿元",2),
                       "收盘":("price","price_date","收盘价","元",3),"价格":("price","price_date","收盘价","元",3),
                       "涨跌幅":("pct_chg","price_date","涨跌幅","%",2)}.get(field)
            if field_key:
                key,stamp,label,unit,digits=field_key
                value=row.get(key)
                if number(value) and put(row.get(stamp),f'{label} {value/(1e8 if key=="aum_cny" else 1):,.{digits}f}{unit}'):
                    continue
            for key in FIELDS.get(field,()):
                if (key=="unit_nav" or proxy_only and not key.startswith("holding_")
                        or benchmark_only and not key.startswith("benchmark_")):
                    continue
                m=metrics.get(key,{})
                value=m.get("value")
                if not number(value):
                    continue
                from fund_valuation import LABELS
                unit=m.get("unit") or LABELS[key][1]
                label=m.get("label") or HOLDINGS.get(key) or LABELS[key][0]
                digits=4 if unit=="%" else 2
                if put(m.get("as_of"),f'{label} {value:.{digits}f}{unit}'):
                    only_holding_yield &= key=="holding_dv_ttm"
                    if field=="股息率":
                        yields.append((title,code,key,m,len(refs)+1))
                    if key in HOLDINGS:
                        holding=True
                        if report:=date_of(m.get("report_date")):
                            periods.add(report)
                    break
            else:
                only_holding_yield=False
                scope="跟踪指数" if benchmark_only else "持仓" if proxy_only and field in VALUATIONS else ""
                parts.append((None,scope+field+("暂无同日读数" if day else "暂缺")))
        if not seen and not one and not pair:
            continue
        dates.update(seen)
        used.add(group)
        ref=len(refs)+1
        refs.append(dict(ref=ref,label=title+" · "+code,href=fund_href(code),count=1,date=max(seen,default="")))
        lines.append((title,code,parts,ref))
        if len(lines)>=(4 if broad else 1 if family(folded) else 2):
            break
    if not lines:
        if not pair and ("中概互联" in subject or "中国互联网50" in subject) and found:
            choices=found[:2]
            names="、".join(f'{r["name"]}（{r["code"]}）[{i}]' for i,r in enumerate(choices,1))
            notes=[dict(ref=i,label=r["name"],href=fund_href(r["code"]),count=1,date="") for i,r in enumerate(choices,1)]
            return names+"。"+(day+" " if day else "")+"暂无可核实的"+"、".join(fields)+"数据。",notes
        return (f"{day} 尚无符合条件的基金读数。" if day else "匹配的基金暂未披露所查指标。"),[]
    prefix=(next(iter(dates))+" · " if len(dates)==1 else (day+" · " if day else ""))
    compact = (broad and only_holding_yield and len(lines)>1 and len(dates)==1
               and len({family(v[0]) for v in lines})==len(lines) and all(family(v[0]) for v in lines)
               and not (pair and re.search(r"\.[a-z]{2}",subject)))
    if len(lines)>1 and not compact:
        prefix+="按跟踪方向各列一只基金" if broad else "以下为匹配的基金份额"
    if only_holding_yield:
        prefix=prefix.rstrip(" ·")+(" · " if prefix else "")+"持仓股息率 TTM"
    out=[]
    if prefix.rstrip(" ·"):
        out.append(prefix.rstrip(" ·"))
    for title,code,parts,ref in lines:
        values="，".join((d+" " if d and len(dates)>1 else "")+v for d,v in parts)
        if only_holding_yield:
            values=values.replace("披露股票持仓股息率 TTM ","").replace("持仓股息率 TTM ","")
        if compact:
            label=family(title).replace("A5"," A5")
            out.append(f"{label}　**{values}** [{ref}]")
        elif only_holding_yield:
            out.append(f"{title}\n{code}　**{values}** [{ref}]")
        else:
            out.append(f"{title}（{code}）{values} [{ref}]")
    if compact:
        source="场外基金" if all(code.endswith(".OF") for _,code,_,_ in lines) else "基金"
        period=next(iter(periods))+" " if len(periods)==1 else ""
        out.append(f"\n各取一只{source}，按 {period}披露持仓的市值加权。指数官方股息率和基金实际派息另计。")
    elif holding:
        scope="持仓报告期 "+next(iter(periods))+"。" if len(periods)==1 else ""
        out.append(scope+("持仓股息率按披露股票近 12 个月的分红计算，与指数官方股息率、基金实际分红有别。"
                          if "股息率" in fields else "持仓估值按基金披露的股票组合计算。"))
    if mode in ("spread","explain_spread"):
        if len(yields)<2 or len(yields)!=len(lines):
            out.append("同口径读数不足两项，暂时无法比较。")
        elif len(dates)>1 or len({(key,m.get("report_date"),m.get("origin"),m.get("basis") if key in curves.ISSUER_KEYS else None) for _,_,key,m,_ in yields})!=1 or any(
                key=="holding_dv_ttm" and not date_of(m.get("report_date")) for _,_,key,m,_ in yields):
            out.append("估值日、持仓报告期或股息率口径不同，暂不排序。")
        else:
            from decimal import Decimal
            def value(i):
                return Decimal(str(yields[i][3]["value"])).quantize(Decimal("0.0001"))
            def name(i):
                title,code,*_=yields[i]
                return (family(title) if compact else code)+f" [{i+1}]"
            low=min(range(len(yields)),key=value)
            high=max(range(len(yields)),key=value)
            gap=value(high)-value(low)
            if gap:
                out.append(f"上述样本中，{name(high)} 比 {name(low)} 高 {gap:.4f} 个百分点。")
            else:
                out.append("按展示精度，上述样本的股息率相同。")
            if mode=="explain_spread" and gap and compact:
                out.append("这些基金跟踪的指数不同。股息率按样本内各股的市值权重加权，股票名单、权重和可用数据范围都会影响结果。")
    if isinstance(mode,tuple) and mode[0]=="check" and yields:
        from decimal import Decimal, ROUND_HALF_UP
        expected=Decimal(mode[1])
        matched=[(family(title) if compact else code)+f" [{i}]" for title,code,key,m,i in yields
                 if Decimal(str(m["value"])).quantize(expected,rounding=ROUND_HALF_UP)==expected]
        out.append(("按提问精度四舍五入，"+"、".join(matched)+f" 为 {expected}%。") if matched
                   else f"按提问精度四舍五入，以上读数均与 {expected}% 不符。")
    if mode=="percentile":
        out.append("站内历史分位" if yields else "暂无可计算历史分位的读数。")
        for title,code,key,m,i in yields:
            count=m.get("comparison_count")
            first=date_of(m.get("start_date"))
            rank=m.get("percentile")
            label=family(title) if compact else code
            if (type(count) is int and count>=3 and number(rank) and 0<=rank<=100 and
                    first and first<date_of(m.get("as_of"))):
                out.append(f"{label}　{rank:.2f}%（从 {first} 起，共 {count} 个历史读数）[{i}]")
            else:
                out.append(f"{label}　可比样本不足 [{i}]")
        out.append("分位为历史读数低于当前值的比例，持平计半。各基金覆盖时段可能不同。")
    return "\n".join(out),refs


def fund_relevance(words, *values):
    """Apply the same numeric boundary in the tag and manager fallback."""
    fields=[canonical(v) for v in values if isinstance(v,str) and v]
    return max((4 if term in fields else 3 if fields and token_hit(term,fields[0]) else
                1 if any(token_hit(term,field) for field in fields) else 0
                for term in map(canonical,words) if term),default=0)


def official_family(store, question, context):
    """Clarify the benchmark before giving a publication-only yield."""
    q=plain(question)
    if not re.fullmatch(r"(?:官方(?:公布的?)?)?(?:中国)?a50的?(?:指数)?的?(?:官方|官网|指数公司)?(?:发布|公布)?"
                        r"(?:口径)?的?股息(?:收益)?率(?:是?多少|具体是?多少|呢)?",q):
        return None
    if not re.search("官方|官网|指数公司",q):
        return None
    selected=(context or {}).get("fund_code")
    candidates=matches(store,"a50",{"fund_code":selected} if selected else {},limit=8)
    names={}
    for item in candidates:
        name=family(item.get("name",""))
        if name and name not in names:
            names[name]=item
    if selected and len(names)==1:
        name,item=next(iter(names.items()))
        if item["code"]==selected:
            value=index_facts(store,(name+"官方",["股息率"],False))
            if value:
                return value
            return (f"当前份额对应{name}。站内还没有可核实的指数官方股息率，基金持仓股息率是另一项指标。[1]",
                    [dict(ref=1,label=item["name"],href=fund_href(selected),count=1,
                          date=item.get("nav_date") or item.get("price_date") or "")])
    if len(names)<2:
        return None
    entries=[]
    for i,(name,item) in enumerate(list(names.items())[:4],1):
        entries.append(dict(ref=i,label=name+" · "+item["name"],href=fund_href(item["code"]),count=1,
                            date=item.get("nav_date") or item.get("price_date") or ""))
    labels="、".join(k+f" [{i}]" for i,k in enumerate(list(names)[:4],1))
    return ("你想查哪个指数的官方股息率？站内有"+labels+"等不同跟踪方向。基金持仓估算不能替代指数公布值。",entries)


def index_facts(store, parsed, *, explain=False, chart_only=False, as_of=None):
    """Use actual benchmark metrics from an exactly identified tracking product.
    Never copy the equity holdings statistic into the index namespace.
    """
    if not parsed:
        return None
    term,fields,today=parsed
    if not fields or any(f not in ("股息率","市盈率","滚动市盈率","市净率","估值") for f in fields):
        return None
    if re.search(r"基金|场外|场内|持仓|etf|股票|个股|期货|合约|历史|去年|昨日|分红",term):
        return None
    official=bool(re.search(r"官方|指数公司|官网|发布口径",term))
    subject=canonical(re.sub(r"(?:的|官方|指数公司|官网|发布口径|指数本身|指数)+$","",term))
    if len(subject)<2 or subject.isdecimal() or subject in ("a50","a500"):
        return None
    if subject=="创业板50":
        subject="深证创业板50"
    rows={}
    for _,row in directory(store,False):
        code=row.get("index_code")
        if (not code or not row.get("index_name") or subject not in
                (canonical(row["index_name"]).removesuffix("指数"),canonical(code))):
            continue
        rows.setdefault(code,[]).append(row)
    if len(rows)!=1:
        return None
    code,products=next(iter(rows.items()))
    target=store.now.date().isoformat()
    wanted=list(dict.fromkeys(k for f in fields for k in (("市盈率","市净率") if f=="估值" else (f,))))
    best={}
    for candidate in products[:5]:
        values={k:m for k,m in _published(store,candidate["code"],target if today else as_of,official=official).items()
                if k.startswith("benchmark_") and (not official or k in ("benchmark_disclosed_yield","benchmark_pe")
                                                   or m.get("origin")=="官方")}
        chosen={f:next(values[k] for k in FIELDS[f] if k in values)
                for f in wanted if any(k in values for k in FIELDS[f])}
        if len(chosen)>len(best):
            product,best=candidate,chosen
            if len(best)==len(wanted):
                break
    if not best or (chart_only and not any(m["key"] in curves.ISSUER_KEYS for m in best.values())):
        if chart_only and (today or as_of or official):
            first=products[0]
            chart=curves.chart(store,"fund",first["code"])
            if chart and chart["code"]==code.split(".")[0]:
                title=f'{first["index_name"]}（{code}）'
                label=("官方" if official else "")+"、".join(wanted)
                stamp=target if today else as_of or ""
                return (title+(f" {stamp}" if stamp else "")+f" 暂无可核实的{label}读数。[1]",
                        [dict(ref=1,count=1,label=title+" · 跟踪指数",href=fund_href(first["code"]),date="")])
        return None
    if explain and wanted==["股息率"] and best["股息率"]["key"] not in curves.ISSUER_KEYS:
        return _yield_reading(product,best["股息率"])
    from fund_valuation import LABELS
    title=f'{product["index_name"]}（{code}）'
    parts=[title]
    for field in wanted:
        m=best.get(field)
        if not m:
            parts.append(field+"暂缺 [1]")
            continue
        label=m.get("label") or LABELS[m["key"]][0]
        if m["key"] in curves.ISSUER_KEYS:
            label=label.split(" · ",1)[-1]
        unit=m.get("unit") or LABELS[m["key"]][1]
        digits=4 if unit=="%" else 2
        parts.append(f'{m["as_of"]} · {label.removeprefix("跟踪指数").strip()} {m["value"]:.{digits}f}{unit} [1]')
        if explain and m.get("basis"):
            parts.append(m["basis"])
    issuer=next((m["source"] for m in best.values() if m["key"] in curves.ISSUER_KEYS),None)
    source_name={"CSI":"中证指数公司","CNI":"国证指数"}.get(issuer,product["name"]+"跟踪资料")
    return "\n".join(parts),[dict(ref=1,count=1,label=title+" · "+source_name,
                                href=fund_href(product["code"]),date=max(m["as_of"] for m in best.values()))]


def _share_fact(text,selected,prior):
    if len(text)>120:
        return None
    hit=SHARE_FACT.fullmatch(fund_wording(text,None))
    if not hit:
        return None
    when,explicit,pointer,scope,when2,tail=hit.groups()
    same=prior and not explicit and pointer in (None,"它")
    code=explicit or (prior[0] if same else selected)
    if not code:
        return None
    today=bool(when or when2)
    kind=("holding" if "持仓" in scope else "benchmark") if scope else (prior[1] if same else "")
    fields=fields_of(tail)
    mode=None
    if not fields and not today:
        if re.fullmatch(YIELD_METHOD,tail) or (same and prior[2]==["股息率"] and re.fullmatch(YIELD_REPLY,tail)):
            fields,mode=["股息率"],"formula"
        elif re.search(r"股息|历史分位|历史百分位",tail):
            target,mode=inquiry(code+tail,[])
            if target and target[0]==code and (mode=="percentile" or isinstance(mode,tuple)):
                fields=target[1]
            elif same and prior[2]==["股息率"] and re.fullmatch(r"历史(?:分位数?|百分位)(?:呢|是多少)?",tail):
                fields,mode=prior[2],"percentile"
    if not fields or scope and not set(fields)<=VALUATIONS:
        return None
    return code,kind if set(fields)<=VALUATIONS else "",fields,today,mode


def share_answer(store,question,context,history):
    """Bind a complete share code or a page selection to one public metric basis.
    A new subject clears the basis. Never infer a code from generated text.
    """
    selected=(context.get("fund_code") or "").lower() if context.get("page") in ("funds","otc-funds") else ""
    turns=[r["text"] for r in history or [] if r.get("role")=="user"][-6:]
    if not selected and not any(re.search(SHARE_TERM,plain(q)) for q in [question,*turns]):
        return None
    prior=None
    for text in turns:
        old=prior
        prior=_share_fact(text,selected,old)
        if not prior and selected:
            named=reference_step(text,(old[0],old[2],False) if old else None)
            if named and not named[2] and (LOCATION_TARGET.fullmatch(named[0]) or PAIR.fullmatch(named[0])):
                prior=(named[0],"holding" if "持仓" in named[0] else "",named[1],False,None)
            elif DISPLAY_ROW.match(plain(text)):
                # A changed page can put another product in yesterday's first row.
                prior=(plain(text),"",[],False,None)
        if prior and prior[3]:
            prior=None
    fact=_share_fact(question,selected,prior)
    if not fact:
        return None
    code,kind,fields,today,mode=fact
    if PAIR.fullmatch(code) or DISPLAY_ROW.match(code):
        return "请指定要核对的基金代码或当前列表序号。",[]
    if mode=="formula":
        method=yield_method(store,code+"股息率怎么算",context,[],kind=kind)
        if method or not kind:
            return method
    return lookup_answer(store,(code,fields,today),context,mode=mode,
                         holdings_only=kind=="holding",benchmark_only=kind=="benchmark")


def prior_yield_method(store, prior, context, instrument):
    """Resolve a terse follow-up through exactly the same priorities as the reading."""
    from functools import partial
    from research_valuation_match import NUMBERED, numbered_fact
    name,fields,today=prior
    if today or fields!=["股息率"]:
        return None
    explain=partial(instrument,explain_yield=True)
    if hit:=NUMBERED.fullmatch(name):
        if hit["held"] or hit["suffix"]==".of" or re.search(r"基金|场外|场内|etf",name):
            return None
        if hit["suffix"] and matches(store,name,{},limit=1):
            return None
        answer=numbered_fact(store,name+"股息率",prior,context,explain)
        if answer:
            text,refs=answer
            if len(refs)==1 and (fund:=re.fullmatch(r"/\?code=([0-9]{6}\.(?:OF|SH|SZ))#funds(?:-otc)?",refs[0]["href"])):
                return yield_method(store,fund[1]+"股息率怎么算",{},[]) or answer
            return answer
        return "请确认前一项股息率的标的类型和完整代码。",[]
    if re.fullmatch(r"(?:场外基金)?a500?(?:指数|基金)?(?:持仓)?",name):
        group=lookup_answer(store,prior,context)
        if group and len(group[1])>1 and "持仓股息率" in group[0]:
            return group[0]+"\n"+_holding_formula(),group[1]
    if (FAMILY.search(name) and not _index_name(name)) or re.search("基金|场外|场内|etf|持仓",name):
        return None
    if not _index_name(name) and context.get("page") in ("funds","otc-funds"):
        products=matches(store,name,context,limit=3)
        if len(products)>1:
            return "上次匹配了多个基金份额，请指定要核对的基金代码。",[]
        if products:
            return yield_method(store,products[0]["code"]+"股息率怎么算",{},[])
    return (explain(name+"股息率",store,context=context,parsed=prior)
            or index_facts(store,prior,explain=True))


def yield_definition(metric):
    from research_valuation import DEFINITIONS
    key=metric["key"]
    if key=="disclosed_yield":
        return "这是指数发布机构披露的读数，具体股息期间和计算规则以发布方说明为准。"
    formula=DEFINITIONS[key][2]
    body="股息率 = "+formula+"。"
    if key=="weighted_dv_ttm":
        details=re.search(r"权重日期 [0-9]{4}-[0-9]{2}-[0-9]{2}，覆盖 [0-9]+/[0-9]+ 只、[0-9.]+% 权重",metric.get("basis") or "")
        body+="有效样本权重取最近披露的指数权重。"
        if details:
            body+=details[0]+"。"
    elif key in ("sample_dv_ttm","partial_dv_ttm"):
        body+="有效样本权重取成分股总市值，未披露的股息率不作零处理。"
    return body


def yield_method(store, question, context, history, *, kind=""):
    """Respond to a narrow methodology question using the displayed fund's own basis."""
    q=fund_wording(question,None)
    if re.fullmatch(r"(?:那|这个|这)?(?:基金)?持仓股息(?:收益)?率(?:和|跟|与)(?:官方)?指数(?:官方)?股息(?:收益)?率"
                    r"(?:有(?:何|什么)?(?:区别|不同|差异)|一样吗|相同吗)",q):
        prior=typed_focus(history)
        subject="当前基金" if context.get("fund_code") else (
            prior[0] if prior and prior[1]==["股息率"] and (FAMILY.search(prior[0]) or prior[0].endswith(".of")) else "")
        example=yield_method(store,subject+"的股息率怎么算",context,[]) if subject else None
        body="持仓股息率按基金已披露的股票持仓市值加权。指数股息率按指数成分及编制口径计算。持仓范围、权重或日期不同，结果就可能不同。"
        if example:
            return example[0].split("\n")[0]+"\n"+body,example[1]
        return body,[]
    if len(q)>100 or re.search("官方|个股|股票代码|期货|指数公司|分红率|分红金额|研报|公告",q):
        return None
    hit=re.fullmatch(r"(.*?)(?:的)?(?:持仓)?"+YIELD_METHOD,q)
    if not hit:
        return None
    subject=hit[1]
    if not subject:
        if context.get("fund_code"):
            subject="当前基金"
        else:
            last=next((x["text"] for x in reversed(history or []) if x.get("role")=="user"),"")
            last_request=instrument_request(last)
            if not last_request or last_request[1]!=["股息率"] or last_request[2]:
                return None
            subject=last_request[0]
    if "持仓" in q:
        kind="holding"
    if _index_name(subject) and not kind:
        if result:=index_facts(store,(subject,["股息率"],False),explain=True):
            return result
        kind="holding"
        context={}
    if not (FAMILY.search(subject) or "基金" in subject or re.fullmatch(SHARE_TERM,subject)):
        return None
    found=matches(store,subject,context,limit=3)
    if choice:=_ambiguous(found):
        return choice
    for item in found:
        metrics=_published(store,item["code"])
        metric=next((metrics[k] for k in FIELDS["股息率"] if k in metrics and k.startswith(kind)),None)
        if metric:
            return _yield_reading(item,metric)
    return None


def _holding_formula():
    from fund_valuation import MIN_WEIGHT
    return ('持仓股息率 = 各只股票的「披露持仓市值 × 近 12 个月股息率」之和 ÷ 有效样本持仓市值之和。\n'
            f'明确为零的股息率计入计算，缺数的股票剔除。有效样本须覆盖披露股票市值的 {MIN_WEIGHT:.0%}。')


def _yield_reading(item,metric):
    from fund_valuation import LABELS
    key=metric["key"]
    label=metric.get("label") if key in curves.ISSUER_KEYS or metric.get("source")=="SSGA" else LABELS[key][0]
    head=f'{metric["as_of"]} · {item["name"]}（{item["code"]}）{label} {metric["value"]:.4f}% [1]'
    if key=="benchmark_issuer_yield" or metric.get("source")=="SSGA":
        body=metric["basis"]+"基金持仓和实际派息另计。"
    elif key=="benchmark_disclosed_yield":
        body="该数值由跟踪指数发布，具体公式以指数编制方披露为准。基金持仓和实际派息另计。"
    elif key=="benchmark_dv_ttm":
        body=("按成分样本加权时，股息率 = Σ（有效样本权重 × 个股近 12 个月股息率）÷ Σ有效样本权重。"
              "档案未细分指数权重和市值权重，不能用基金披露持仓直接复算。")
    else:
        body=_holding_formula()
    return head+"\n"+body,[dict(ref=1,count=1,label=item["name"]+" · "+label,href=fund_href(item["code"]),
                                date=metric["as_of"])]


def focus_metrics(facts, question):
    """For a specific valuation question, give the writer and reviewer only the
    requested measurements. Keep disclosure dates, actual basis and coverage.
    Other questions and explicitly requested second reads retain the full tool.
    """
    q=normalized(question)
    if not facts.get("funds") or re.search(
            r"综合|概况|组合构成|概括|总结|全部|整体|所有|估值水平|收益率对比|规模|净值|费用|价格|收益表现|涨跌|资金|流入|流出|成交|折溢价|风险|表现|费率|持仓明细|跟踪误差",q):
        return facts
    wanted=set()
    for term,field in ((r"股息|分红收益率","股息率"),(r"市盈率|pe(?:ttm)?","市盈率"),(r"市净率|pb","市净率")):
        if re.search(term,q):
            wanted.update(FIELDS[field])
    if not wanted or ("估值" in q and len(wanted)<=len(FIELDS["股息率"])):
        return facts
    rows=[]
    for r in facts["funds"]:
        metrics=[m for m in r.get("valuation_comparison",[]) if m.get("key") in wanted]
        rows.append({**project(r,("code","name","index_name","index_code","style")),
                     "valuation_comparison":metrics})
    return {**facts,"funds":rows}


def extra_plan(question, context, plan, day, *, store=None):
    """Give the writer actual fund evidence for a complex valuation question
    even if the planner initially picked only the index or glossary."""
    q=normalized(question)
    if (day=="无效日期" or len(q)>320 or
            not re.search(r"股息|分红率|市盈率|市净率|估值|pe(?:ttm)?|pb|净值",q)
            or re.search(r"密码|密钥|后台日志|数据库|下单|买入建议|推荐股票|合约|期货|[上去]年|上月|历史|上周|基金分红率|股利支付率",q)
            or re.search(r"官方|指数公司|指数发布|指数本身",q) and not (
                re.search("场外|基金持仓|持仓股息率|联接基金",q) and re.search(r"差异|区别|不同|对比|比较|代替|等于",q))
            or ("分红率" in q and "股息" not in q)):
        return plan
    codes=re.findall(r"(?<!\d)[0-9]{6}\.of\b",q,re.ASCII)
    terms=codes or [m[0] for m in FAMILY.finditer(q)]
    if not terms and context.get("fund_code") and re.search("当前|本页|该基金|这只|这个",q):
        terms=[context["fund_code"]]
    if not terms:
        return plan
    venue="funds" if ("场内" in q or "etf" in q and "联接" not in q or
                      context.get("page")=="funds" and "场外" not in q) and not codes else "otc_funds"
    # An unrelated tool term (e.g. A500 for A50) must not block the named fund.
    explicit=list(dict.fromkeys(terms))[:3]
    def resolves(term,word):
        t,w=canonical(term),canonical(word)
        if t==w:
            return True
        if not token_hit(t,w):
            return False
        return store is not None and bool(matches(store,word,context,
                                venue="otc" if venue=="otc_funds" else "exchange",limit=1))
    for kind,words,when in plan:
        if kind==venue and words and day==when and all(any(resolves(t,w) for w in words) for t in explicit):
            return plan
    return [(venue,explicit,day),
            *(item for item in plan if item[0]!=venue)][:4]
