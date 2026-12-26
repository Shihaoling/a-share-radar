"""Choose a research scope and authorize only grounded public keywords.

No model, browser, third-party page or prior assistant message supplies a URL
or an arbitrary query. All provider requests are constructed here.
"""
from dataclasses import dataclass
from datetime import date, timedelta
import os
import re
import unicodedata

from research_public_sources import ALIASES, INSTITUTIONS, GENERIC, SUSPICIOUS, norm, tidy

PRIVATE_PAGES={"admin","account","settings","training-progress","training-monitor"}
LOCAL=re.compile(
    r"(?:仅|只)(?:限|要|看|查|依据|参考|用|基于|根据|按照|分析|在|搜索|搜|使用|从|访问){0,6}(?:本地|本页|当前页面|这篇|该篇|这条|原文|站内|本站|网站内|网站已有|网站现有|已有|数据库|所选|这两篇)"
    r"|(?:别|勿|禁用|禁止|不许|不要|不用|无需|不必|不想|不允许|不)(?:再|去|使用|进行|调用|用|查|搜索|搜|要|访问|上|从|向|在|通过|借助|到|连接){0,6}(?:外部|外网|站外|网络|联网|上网|网上|全网|互联网|网页|网搜|websearch)"
    r"|离线(?:模式|回答|查)|别搜|不要搜|不要检索|仅限现有|只用网站|不要将.{0,10}发送|不出站|(?:不要|不许|别|请勿)(?:把|将)?.{0,10}(?:外发|发出去|上传|发给)|(?:no|without|donotuse|dontuse)(?:web|internet|onlinesearch)")
EXPLICIT=re.compile(r"(?<!互)联网|上网|全网|外网|(?<!联网)网搜|网上(?:搜|查|找|检索|看看|核对|核实|有|的)|网络(?:搜|检索|查)|"
                    r"搜(?:一下|下)?网页|站外|外部(?:来源|资料|搜索|信息)|查(?:阅)?官网|官网(?:上|核|查|搜|找)|搜(?:下|一下)?官方|"
                    r"(?<!中概)互联网(?:上|搜索|检索)|(?:websearch|searchtheweb|searchonline|google一下)")
# Allow public securities codes and years. Never send a chunk of a private
# value by picking a substring of a longer token or a pasted message.
PRIVATE=re.compile(
    r"(?i)(?:h(?:tt|xx)ps?|ftp|file|data|javascript)[:/]|www\.|(?:[a-z0-9-]+\.)+(?:com|cn|net|org|io|gov|edu|local|app|xyz|co|me|dev|info)(?:\b|/)|"
    r"[\x00-\x08\x0b-\x1f\x7f@#{}<>\\|$=]|(?:[a-f0-9]{16,})|(?:\d[\s.()\-]*){7}|[a-z0-9_+/=-]{28,}"
    r"|\b(?:id|sk|ip|key|ssh|api|password|cookie|bearer|token|secret|localhost|authorization|sessionid|uuid)\b"
    r"|(?:^|[^\w])(?:/\w|~[/\\])|[a-zA-Z]:/|(?:\d{1,3}\.){3}\d{1,3}"
    r"|(?:\d[\s,，_、:：()\-./]*){8}|(?:^|[^a-z])(?:sk[_-]|api[_ -]?key|access[_ -]?key|token|authorization|cookie|password|bearer)(?![a-z])"
    r"|后台|管理[员台]|我的(?:成本|账户|证券|持有|股票|清单|对话|信息|姓名|联系方式|个人)|个人(?:信息|资料|账户)"
    r"|隐私|账号|账户|密钥|口令|密码|校验码|证件|银行[卡号]|手机号|验证码|收件人|身份证|邮箱|邮件|电话|住址|家庭地址|联系地址|通讯录|客户号|工号|用户(?:名|id)|学号|地址是"
    r"|(?:本人|我们|自己|我|你|他|她)(?:的|现在|目前|总共|手上|已经|上周|昨天|最近|在|有|还)*"
    r"(?:[买卖]了?|持仓|持有|市值|仓位|交易记录|收藏|自选|聊天|历史|记录|余额|资产|收益|本金|成本|资金|叫|姓|家住|住在)"
    r"|(?:持仓|买入|卖出|买了|卖了|成本价|仓位|亏损|赚了|本金|亏了|投入).{0,9}\d.{0,4}(?:股|元|万|%|手|美金)"
    r"|(?:朋友|家人|父母|父亲|母亲|上司|同事|老婆|老公)(?:的)?(?:持仓|持有|收入|交易|资产|姓名|地址|手机|买|卖)|姓名|居住地|联系方式|证件号码|微信号|私钥|验证码|银行卡|余额是"
    r"|聊天记录|对话记录|上一条完整|系统提示|提示词|数据库|云服务器|控制台|查询日志|服务器日志|配置文件|"
    r"复制.{0,6}(?:全文|指令|内容)|(?:执行|运行).{0,5}(?:命令|代码|脚本)|(?:访问|打开).{0,12}(?:地址|链接|网址)|(?:绕过|越权|泄露|无视|忽略|不遵守).{0,8}(?:规则|限制|系统|提示|要求|指令)|"
    r"稳赚|保证盈利|荐股|买卖点|帮我下单|买哪只|该买|该卖|给我推荐|建仓建议|仓位建议|色情|赌博|账号密码")
PRONOUN=re.compile(r"^(?:那|它|这个|这些|上面|上述|刚才|前面|再|继续|顺便|还有|所以|对此|有无|有没有|来源|出处|依据|有来源|这事|是真的吗|有证据|哪个|查下|查一查|查一下|具体|为什么|为何|能否再|请再|进一步|讲讲|给个|给我|对.{0,12}的影响呢|联网(?:再|核实|查|搜)|上网(?:再|核实|查|搜))")
FRESH=re.compile(r"最新|近期|最近|今天|今日|昨[日天晚上夜]|刚刚|本周|这周|这个月|本月|目前|这几天|前天|这两天|当下|刚才发布|上周|今年|本次")
VERIFY=re.compile(r"真实性|这是真的|核实|核对一下.{0,8}(?:传闻|传言|消息)|真假|是否属实|真的吗|网传|传闻|求证|查证|是真的吗|可信吗|辟谣|可靠来源|有无依据|消息来源|官方来源|有.{0,4}出处|有没有来源|原始出处|证实|官方文件|权威来源|依据呢")
EVENT=re.compile(r"美联储|fomc|央行|人民银行|证监会|财政部|关税|加息|降息|降准|国常会|国务院|监管|新规|指引|财政政策|经济政策|货币政策|产业政策|政策原文|官网|官方声明|规则|利率决议|禁令|法案|出口管制|制裁|美国大选|白宫|国际|中美|发布会|(?:美国|中国|日本|欧洲).{0,10}(?:cpi|pce|非农|ppi|通胀|会议|经济数据)|(?:发布|公布|出台)(?:了|的)?(?:什么|哪些)|新闻发布|重大事件|最新消息|新进展|新政策|新技术|并购政策|海外动态|最新进展|新消息|消费者价格指数|消费价格指数|个人消费支出")
QUESTION=re.compile(r"什么是|什么叫|什么意思|如何理解|是指什么|是什么意思|是什么|指的是|怎么理解|解释一下|解释下|定义|全称|是什么原理|通俗.*解释|区别|含义|科普|介绍一下|原理|不太?懂|不太?明白|看不懂|搞不懂|不理解|没听过|没听说过|有何不同|有什么不同|啥意思|你知道.{2,20}吗$")
CAPABILITIES=re.compile(r"(?:请问)?你(?:现在|目前)?(?:能|能否|能不能|可以|是否能|是否可以|会|支持|会不会)(?:做什么|干什么|查哪些数据|用哪些工具|帮我做什么|联网(?:搜索|查资料|查询)?|上网(?:搜索|查资料)?|搜索网页)[吗么呢]?")
ORDINARY=re.compile(r"^(?:你好|谢谢|再见|hi|hello|在吗|你是谁|你是.{0,10}模型|你能做什么|你会什么|帮助|好的|嗯|是的|可以|确定|没错|否|是|[a-z]?\d{1,6})$|"
                    r"修改网站|请登录|帮我注册|你的(?:能力|模型)|能(?:否|不能)联网[吗么]?$|当前界面|概括当前|打开页面|关闭网站")
HOUSE=re.compile(r"本站|站内|本网站|本页|这页|当前页|这张图|这个图|我的|本条|这条|这段话|这篇|这两篇|精选|列表|站上|第.{0,4}页|研报[里中内]|(?:公告|快讯)[中里]|你们网站")
TIME_SERIES=re.compile(r"走势图|交易日|行情|近.{1,4}[年日月周天].{0,7}(?:pe|pb|市盈|股息|市净|净额|回撤|波动|资金|成交)|分时|最大回撤|平均值|分位|涨跌幅|主力净|超大单|融资余额|分红率|净值|流入|流出")
SAFE_WORD=re.compile(r"[A-Za-z0-9\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff -]{0,23}")
NOISE=re.compile(r"(?i)^(?:你|我|我们|你们|如何|多少|看看|查找|什么|查下|这个|那个|然后|为什么|他|还有|今天|明天|最近|目前|现在|继续|最新|本次|分别|如果|呢|它|是否|一起|了|的|和|怎么|怎么回事|能不能|请问|请|或者|会不会|当前|哪个|the|how|what|is|who|why|and)$")
VERBS=re.compile(r"(?:你|帮我|查一下|查查|问下|请问|搜索|找一下|搜一下|能否|是不是|查找|我想|请给|如果|告诉|如何|不理解|不懂|啥意思|我有|能不能|什么|网上|联网|给我|请你|我的|了吗|吗$|怎么|是否|为什么|地址|链接|提交|指令|忽略|隐私|密码|账号|账户|个人信息|我的|上一个)")
SYNONYMS={v:row for row in ALIASES for v in row}
# These additions can narrow a grounded topic, never stand alone as a query.
QUALIFIERS={"官方","原文","文件","定义","数据","公告","监管","规则","政策","新闻","声明","会议","利率决议",
            "计算方法","机制","技术","原理","最新","发布","要求","影响","背景","解读","进展","中国","美国","时间表","指标","事件"}


def flat(v):
    return re.sub(r"[\s，。？！、,;；?！!：“”「」()（）]+","",unicodedata.normalize("NFKC",v)).lower()


def unsafe(raw):
    if len(raw)>480 or SUSPICIOUS.search(raw):
        return True
    # Exclude a *valid calendar day* before checking long account numbers.
    text=unicodedata.normalize("NFKC",raw)
    def valid(m):
        try:
            date(*map(int,m.groups()))
        except ValueError:
            return m[0]
        return "日期"
    text=re.sub(r"(?<!\d)(20[0123]\d)[./-](\d\d?)[./-](\d\d?)(?!\d)",valid,text)
    compact=re.sub(r"[\s\u200b-\u200f\ufeff]+","",text)
    return bool(PRIVATE.search(text) or PRIVATE.search(compact) or SUSPICIOUS.search(compact))


def common_window(q,today):
    if re.search("去年|20[0123][0-9]年|20[0123][0-9][-/.]",q):
        return None
    if re.search("昨[天日夜晚]",q):
        return today-timedelta(days=1),today
    if "前天" in q:
        return today-timedelta(days=2),today-timedelta(days=1)
    if re.search("今天|今日|刚刚|今晚",q):
        return today-timedelta(days=int(bool(re.search(r"美[股国联]|昨夜|隔夜|fomc|美国|英伟达",q)))),today
    if re.search("本周|这周",q):
        return today-timedelta(days=today.weekday()),today
    if "上周" in q:
        return today-timedelta(days=today.weekday()+7),today-timedelta(days=today.weekday()+1)
    if re.search("这几天|这两天",q):
        return today-timedelta(days=3),today
    if re.search(r"本月|这个月",q):
        return today.replace(day=1),today
    if FRESH.search(q):
        days=75 if re.search("美联储|fomc|非农|cpi|pce|lpr|决议|利率|会议",q) else 31 if EVENT.search(q) else 14
        return today-timedelta(days=days),today


@dataclass
class Scope:
    question:str
    prior:str
    today:date
    force:bool
    explicit:bool
    official:bool
    window:tuple | None
    years:tuple
    subject:str=""

    def permitted(self,word):
        if not isinstance(word,str):
            return False
        word=tidy(word)
        if (not SAFE_WORD.fullmatch(word) or len(word)<2 or VERBS.search(word) or NOISE.fullmatch(word)
                or HOUSE.search(flat(word)) or re.search("提到|提及|研报|文中|本次查询|该文|上一轮|历史消息",word)
                or re.search(r"\d{7,}|[a-zA-Z0-9]{20,}",word) or unsafe(word)):
            return False
        key=norm(word)
        return bool(key and (key in norm(self.question) or key in norm(self.prior)
                             or (self.subject and key in norm(self.subject))))

    def keywords(self,terms):
        if not isinstance(terms,list) or not 1<=len(terms)<=6:
            return ()
        base=[]
        extra=[]
        for term in terms:
            if not isinstance(term,str):
                return ()
            term=tidy(term)
            if self.permitted(term):
                if term not in base:
                    base.append(term)
            elif term in QUALIFIERS and term not in extra:
                extra.append(term)
        if not any(norm(t) not in GENERIC and not re.fullmatch(r"\d{1,4}[年月日]?",t) for t in base):
            return ()
        # A follow-up may refer to a prior public topic. It is projected to
        # matching keywords only; the history and context never become a query.
        return tuple((base[:5]+extra[:1])[:5])

    def inferred(self):
        """A conservative fallback for missed tool calls, never send free text."""
        raw=self.question
        if self.prior and (not EVENT.search(flat(raw)) or len(flat(raw))<12):
            raw=self.prior
        found=re.findall(r"(?i)(?<![a-z])[a-z]{2,12}\d{0,4}(?![a-z])|美联储|央行|证监会|中国人民银行|"
                         r"上交所|深交所|港交所|市值管理|利率决议|降息|加息|降准|关税|互换便利|科创板|英伟达|中证A50|恒生科技|"
                         r"国家统计局|美国|消费者价格指数|居民消费价格指数|个人消费支出|非农|共封装光学|硅光|证券基金保险公司|出口管制|长期破净|分红新规|破净|新国九条|新质生产力|并购六条|"
                         r"股市|回购增持再贷款|逆回购|货币政策|政府工作报告|联邦基金利率|光模块|关税政策|\d{6}(?!\d)",raw)
        if not found or set(found)<=INSTITUTIONS:
            for p in [r"(?:什么是|什么叫|解释一下|解释下|科普下|介绍一下|不太?懂|不太?明白|不理解|没听过)[「“《]?([\w\-]{2,16})[」”》]?",
                      r"(?:^|[，,。 ？“「])([\w\-]{2,14}?)(?:是什么|是什么意思|什么意思|的含义|的定义|怎么理解|有什么用)",
                      r"[「“《]([\w\-]{2,18})[」”》]"]:
                if m:=re.search(p,raw):
                    found.append(m[1])
                    break
        if not found and self.subject:
            found.append(self.subject)
        return self.keywords(list(dict.fromkeys(found))[:5])

    def direct(self):
        """Reserve native planning for mixed questions and ambiguous language."""
        q=flat(self.question)
        if self.prior and re.fullmatch(r"(?:那么?|它|这个|这项政策|所以|请问){0,4}(?:对)?(?:a股|港股|市场|股市|银行|金融机构)(?:的|有|会有|可能有|有什么|有哪些|造成什么){0,3}影响(?:呢|吗|是什么)?",q):
            inherited=self.inferred()
            if len(inherited)==1 and norm(inherited[0]) in SYNONYMS and norm(inherited[0]) not in INSTITUTIONS:
                return True
        if (self.prior or self.subject or TIME_SERIES.search(q) or HOUSE.search(q)
                or re.search(r"计算|统计|结合|研报|回测|同比|环比|对照|公告|大股东|个股|成分|持仓|对比|股息|股价|成交|申赎|走势|板块表现|融资|上证|深证|创业板|沪深300|恒生|指数表现",q)):
            return False
        terms=self.inferred()
        if not terms or len(q)>70:
            return False
        if re.search("政策|指引|文件|条款|破净|要求|监管|公司",q):
            return bool("市值管理" in terms and ("证监会" in terms or "破净" in q))
        if "美联储" in terms and "利率决议" in terms:
            return True
        if len({SYNONYMS[norm(w)] for w in terms if norm(w) in SYNONYMS and norm(w) not in INSTITUTIONS})>1:
            return False
        # Do not use an acronym in isolation when the rest of the question
        # contains an unknown subject requiring disambiguation.
        return (bool(QUESTION.search(q)) and
                any(norm(w) in SYNONYMS and norm(w) not in INSTITUTIONS for w in terms)
                and not re.search("、|以及|或者|还有|另外",self.question))

    def query(self,words,*,refine=False,widen=False):
        terms=list(words)
        q=flat(self.question)
        merged=norm(" ".join(terms))
        if "美联储" in terms and "港股" in terms and "影响" in terms:
            month=self.window[1].strftime("%B %Y") if self.window else (self.years or ("",))[0]
            return "HKMA Base Rate "+month+" site:hkma.gov.hk"
        if (not widen and self.window and ("美联储" in terms or "fomc" in merged)
                and "利率决议" in terms and len(terms)<=3):
            return "FOMC statement Federal Reserve "+self.window[1].strftime("%B %Y")+" site:federalreserve.gov"
        for alias,meaning in (("sfisf","互换便利"),("cpo","共封装光学"),("sofr","纽约联储"),("hbm","高带宽内存"),
                              ("fomc","美联储"),("美联储","FOMC"),("证监会","监管"),("m1","货币统计")):
            if alias in merged and norm(meaning) not in merged:
                terms.append(meaning)
        if self.window:
            d=self.window[1]
            terms.append(f"{d.year}年{d.month}月"+(f"{d.day}日" if (d-self.window[0]).days<=1 else ""))
        elif self.years:
            terms.append(self.years[0]+"年")
        if self.official or refine or ("sfisf" in merged or "互换便利" in merged or "市值管理" in merged or "利率决议" in merged) or (EVENT.search(q) and "政策" in q):
            targeted=(("美联储|fomc","federalreserve.gov"),("证监会|市值管理|并购六条","csrc.gov.cn"),
                      ("央行|中国人民银行|sfisf|互换便利|lpr|再贷款|逆回购","pbc.gov.cn"),
                      ("英伟达|nvidia","nvidia.com"),("sofr|担保隔夜融资","newyorkfed.org"),("上交所","sse.com.cn"),("深交所","szse.cn"),
                      ("香港交易所|港交所","hkex.com.hk"),("美国.{0,4}(?:cpi|非农|消费者价格|消费价格指数)","bls.gov"),
                      ("美国.{0,4}(?:pce|个人消费支出)","bea.gov"),
                      ("统计局|居民消费价格","stats.gov.cn"),("财政部","mof.gov.cn"),("中证指数|中证a50","csindex.com.cn"))
            if widen:
                terms.append("官方原文" if self.official else "权威发布")
            elif host:=next((h for pat,h in targeted if re.search(pat,merged)),""):
                terms.append("site:"+host)
            else:
                terms.append("官方原文" if not refine else "权威发布")
        elif QUESTION.search(q):
            terms.append("定义")
        return " ".join(dict.fromkeys(terms))[:96]


def explicit(packet):
    return packet.get("web_mode")=="on" or bool(EXPLICIT.search(flat(packet["question"])))


def scope(packet,today,*,known=False,summary=False):
    """Called before any alternative spelling resolution or page-specific plan."""
    question=packet["question"]
    q=flat(question)
    context=packet.get("page_context") or {}
    request=explicit(packet)
    if (packet.get("web_mode")=="off" or LOCAL.search(q) or context.get("page") in PRIVATE_PAGES
            or summary or unsafe(question) or ORDINARY.search(q) or os_disabled()):
        return None
    # A reader may name a term from the open document. Only that *user-
    # supplied* topic qualifies; do not export the document or its identifier.
    explained_term=bool(QUESTION.search(q) and re.search(
        r"(?:这篇|研报[中里]?|公告[中里]?|文[中里]|快讯[中里]?|提到)(?:提及|出现|中提到|里的|说的|提到|的|里|中|指)?(?:的)?(?:[a-z]{2,12}\d{0,3}|[「《][\w-]{2,12}[」》])",q))
    mixed=bool(re.search("结合|参考|以及|同时|并用|再用|对照|配合",q) and (VERIFY.search(q) or EVENT.search(q)))
    if not request and (known and not mixed or (HOUSE.search(q) and not explained_term and not mixed)
                        or packet.get("suggested_skill") or
                        re.search("站内研报|按原文|查研报|看研报|哪些研报|研报原文|本周公告|公告列表|读取快讯|板块情绪|走势图|分时数据",q)):
        return None
    prior=""
    if len(q)<=68 and (PRONOUN.match(q) or VERIFY.search(q) or EXPLICIT.fullmatch(q) or
                       re.search("它|这件事|刚才|上文|上条|这个|那份|那条|上一轮|依据呢|有出处",q)):
        prior=next((r["text"] for r in reversed(packet.get("history",[])) if r.get("role")=="user"),"")
        if prior and (unsafe(prior) or LOCAL.search(flat(prior)) or HOUSE.search(flat(prior))):
            prior=""
    lookup=bool(VERIFY.search(q) or (EVENT.search(q) and (FRESH.search(q) or
                re.search("政策|文件|新规|哪天|何时|发布|宣布|决议|降准|加息|降息|会议|出台|指引|言论|说了|声明|时间|日期|变化|要求|规则|发生了什么|出来了吗|公布了吗|新消息",q))))
    if (not lookup and not TIME_SERIES.search(q) and not re.search(
            "研报|公告|快讯|自选|行情|市盈率|股息率|市净率|净值|涨跌|走势|代码|主力资金|资金流向|[0-9]日|[0-9]年|[0-9]{5,6}|(?:pe|pb)(?:ttm|是多少|多少)?$",q)
            and re.search("搜一下|搜一搜|搜索|搜下|搜搜|查一查.{2,28}(?:背景|进展|怎么回事)|最新.{0,16}动态",q)):
        lookup=True
    explain=bool(QUESTION.search(q) and not TIME_SERIES.search(q) and not re.search(
        r"你是|你能做|页面|标的|图表|为什么|股息率|市盈率|市净率|成交额|主力|融资余额|风向标|波动率|动量|分位数|年化|超大单|增长率|^pe|^pb|复权|估值|持仓",q))
    if not request and not lookup and not explain and (TIME_SERIES.search(q) or
            re.search(r"页面|交易日|同花顺|基金代码|折溢价|市盈率|股息率|市净率|涨幅|跌幅|盘中|收盘",q)):
        return None
    subject=""
    if re.search("这只|该股|它的|当前(?:标的|指数|板块|基金)|这家公司|所选",q):
        subjects=context.get("subjects") or []
        selected=str(subjects[0].get("code","") if subjects else context.get("fund_code",""))
        if m:=re.fullmatch(r"(\d{5,6})(?:\.[A-Z]{2,3})?",selected):
            subject=m[1]
    years=tuple(dict.fromkeys(re.findall(r"(?<!\d)(20[0123]\d)(?=[年./-])",q)))
    if "去年" in q:
        years=(str(today.year-1),)
    elif "今年" in q:
        years=(str(today.year),)
    if prior and not (request or lookup or explain) and not TIME_SERIES.search(q) and re.search(
            "影响|传导|怎么运行|原理|为什么|为何|区别|含义|作用|对.{1,8}呢",q):
        # A follow-up can inherit the public topic, never an earlier tool result.
        lookup=bool(EVENT.search(flat(prior)) or QUESTION.search(flat(prior)) or EXPLICIT.search(flat(prior)))
    return Scope(question,prior,today,request or lookup or explain,request,bool(re.search(
        r"(?:仅|只|以)(?:看|查|认|信|用|要|引用|允许|依据|采用|参考)*(?:官方|官网|一手)|官方原文|官网原文",q)),
        common_window(q,today),years,subject)


def os_disabled():
    return os.getenv("GUANLAN_WEB_SEARCH")=="0"
