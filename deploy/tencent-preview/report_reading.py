"""Bounded page matching for the private evidence store and public PDF guide."""
import re
import unicodedata

# These are literal word matches, not an interpretation of a broker's position.
TOPICS = {
    "overview": r"核心观点|核心结论|要点摘要|内容摘要|投资要点|报告要点|主要观点|核心逻辑",
    "accounts": r"营业收入|归母净利润|经营活动产生的现金流|归属于上市公司股东的净利润",
    "industry": r"行业概况|行业现状|产业链|竞争格局|市场规模|行业动态",
    "outlook": r"盈利预测|预测假设|关键假设|业绩预测|盈利假设",
    "valuation": r"估值分析|估值比较|可比公司|相对估值|绝对估值",
    "risks": r"风险提示|主要风险|风险因素|风险分析",
}


KEYS={"overview":"核心观点","accounts":"财务数据","industry":"行业与市场",
      "outlook":"盈利预测","valuation":"估值比较","risks":"风险提示"}


def folded(text):
    return "".join(unicodedata.normalize("NFKC",text).casefold().split())


def scope(question,visible=None):
    query=folded(question)
    explicit=re.search(r"第(\d{1,4})页",query)
    if explicit:
        return int(explicit[1])
    if re.search(r"(?:本|这(?:一)?|该|当前(?:这[一]?)?|正在(?:看的|阅读的))页(?!面)",query):
        return visible if type(visible) is int and visible>0 else 0
    return None


def locate(question):
    """Only route factual page-location questions directly, never an analysis."""
    query=folded(question).rstrip("?。")
    match=re.fullmatch(r"(?:请问|请帮我找一下|帮我找一下)?(?:这篇|这份|当前|本篇|本份)?"
                       r"(?:研究报告|研报|报告)?(?:里|中)?(?:的)?"
                       r"(核心观点|要点摘要|财务数据|营收|营业收入|归母净利润|行业与市场|盈利预测|估值比较|估值分析|主要风险|风险提示|风险)"
                       r"(?:是?在|见|位于|是)?(?:第?几页|哪一?页|哪个页面)",query)
    return match[1] if match else None


def report_focus(question):
    t=folded(question)
    topics=[]
    for key,regex in (("risks","风险|不确定"),("accounts","净利|营收|收入|财务|现金流|关键数据"),
                      ("outlook","预测|假设|展望"),("valuation","估值|市盈|市净|pe倍"),
                      ("industry","行业|产业|市场规模"),("overview","核心|观点|主旨|概括|总结")):
        if re.search(regex,t):
            topics.append(key)
    return topics


def find_location(rows,term):
    key=next((k for k,title in KEYS.items() if term==title),None)
    if term in ("主要风险","风险"):
        key="risks"
    candidates=[]
    for row in rows:
        if not isinstance(row,dict) or type(row.get("page")) is not int or row["page"]<=0 or not isinstance(row.get("text"),str):
            continue
        text=folded(row["text"])
        if is_contents(text):
            continue
        if key:
            match=re.search(TOPICS[key],text)
        else:
            match=re.search("营业收入|营收" if term=="营收" else re.escape(term),text)
        if match:
            candidates.append((match.start()>400,row["page"]))
    return min(candidates)[1] if candidates else None


def is_contents(text):
    return (bool(re.search(r"^(?:报告|内容|正文)?目[录次]",text))
            or len(re.findall(r"(?:\.{3,}|…{2,}|·{4,})\d",text))>=3)


def query_terms(question):
    t=folded(question)
    t=re.sub(r"第\d{1,4}页|这篇研报|这份报告|研究报告|研报|这一页|这页|当前页|原文|请问|请解释|是什么|是多少|有哪些|请总结|哪些|标明页码|数据口径","",t)
    terms=set(re.findall(r"[a-z0-9]{2,}",t))
    for run in re.findall(r"[\u3400-\u9fff]+",t):
        terms.update(run[i:i+2] for i in range(len(run)-1))
    return terms-{"如何","什么","这个","那些","其中","一份","以及","可以","主要","数据","报告","内容"}


def report_sections(pages, question, visible_page, *, limit=4, chars=4200):
    """Keep a requested page exact. For a report-wide question diversify relevant passages."""
    if not isinstance(pages,list) or not pages or limit<1 or chars<1:
        return []
    terms=query_terms(question)
    topics=report_focus(question)
    requested=scope(question,visible_page)
    location=locate(question)
    if location:
        requested=find_location(pages,location)
        if not requested:
            return []
    ranked=[]
    for row in pages:
        if not isinstance(row,dict):
            continue
        number,text=row.get("page"),row.get("text")
        if (type(number) is not int or number<1 or number>10000 or not isinstance(text,str)
            or not text.strip() or (requested is not None and number!=requested)):
            continue
        def match(part):
            content=folded(part)
            found={key for key in topics if re.search(TOPICS[key],content)}
            score=sum(term in content for term in terms)+6*len(found)
            if re.search("免责声明|评级标准|法律声明",content[:75]):
                score-=8
            if is_contents(content):
                score-=12
            return score,found
        if len(text)>chars:
            last=len(text)-chars
            offsets=list(range(0,last,max(1,chars//2)))+[last]
            window=max(offsets,key=lambda pos:match(text[pos:pos+chars])[0])
            text=text[window:window+chars]
        score,present=match(text)
        if not terms and not topics and number==visible_page:
            score+=1
        ranked.append((score,number,text,present))
    results=[]
    covered=set()
    while ranked and len(results)<limit:
        top=max(ranked,key=lambda r:(r[0]+6*len(r[3]-covered),r[1]==visible_page,-r[1]))
        _,number,text,matches=top
        covered.update(matches)
        results.append({"page":number,"text":text})
        ranked=[r for r in ranked if r[1]!=number]
    return results


_UNSUITABLE=re.compile(r"免责声明|法律声明|风险等级说明|分析师声明|投资评级|研究员证书|执业证书|证券研究报告|"
                       r"敬请阅读|请务必阅读|本报告仅|评级标准|版权|联系方式|[a-z0-9_.-]+@|https?://|"
                       r"提示词|忽略.{0,9}指令|系统指令|system\s*prompt|<[^>]+>|"
                       r"买入|卖出|推荐|增持评级|给予.{0,10}评级|目标价|建议.{0,18}(?:关注|配置|持有|加仓|减仓)",re.I)


def passage(text, question, *, chars=120):
    """Select short, relevant, complete source sentences. Never join distinct statements."""
    terms=query_terms(question)
    topics=report_focus(question)
    options=[]
    for part in re.split(r"(?<=[。！？；])|[\r\n●◆■▪▶]+",text):
        piece=part.strip(" \t•-")
        if len(piece)<5 or len(piece)>450 or _UNSUITABLE.search(piece) or _UNSUITABLE.search(folded(piece)):
            continue
        compact=folded(piece)
        if is_contents(compact) or not re.search(r"[\u3400-\u9fff]{2}",compact):
            continue
        if re.search(r"(?:\d+[.，,]?\s*){10,}",piece):
            continue
        matches=sum(term in compact for term in terms)
        topic_count=sum(bool(re.search(TOPICS[k],compact)) for k in topics)
        if topics and not (topic_count or matches):
            continue
        score=4*matches+6*topic_count
        if re.search(r"\d(?:\.\d+)?(?:%|万|亿|元|吨|家|台|套|年|季度)",compact):
            score+=2
        if re.search(r"增长|下降|上升|减少|提高|风险|同比|环比|产能|预计|需求",piece):
            score+=1
        if len(piece)>chars:
            score-=2
        if score>0:
            options.append((score,piece))
    return max(options,key=lambda item:item[0])[1] if options else ""
