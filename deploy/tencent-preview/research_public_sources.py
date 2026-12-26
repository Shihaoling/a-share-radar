"""Transport and provenance boundary for public research. Nothing here runs page code.

Only the fixed search service sees an API key. Optional page reads are anonymous,
HTTPS-only, constrained to specific publishers and pinned to a public IP.
"""
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta
from html import unescape
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
from threading import BoundedSemaphore
from time import monotonic
import unicodedata
from urllib.parse import urlsplit
from urllib.request import Request

from pipeline.minimax_news import _fetch_reply, ModelFailure
from pipeline.minimax_prompts import PLAN_STAGE
from pipeline.model_plan import delay
from pipeline.usage_meter import model_start, model_finish

ENDPOINT = "https://api.minimax.cn/v1/coding_plan/search"
SCOPE = "research_assistant_search"
# No suffix or wildcard matches. The grouping is also used to avoid counting
# language mirrors and multiple outlets from the same publisher twice.
GROUPS = {
    "政务": {
        "中国政府网": "www.gov.cn english.www.gov.cn",
        "中国人民银行": "www.pbc.gov.cn pbc.gov.cn www.pboc.gov.cn",
        "中国证监会": "www.csrc.gov.cn csrc.gov.cn neris.csrc.gov.cn",
        "金融监管总局": "www.nfra.gov.cn",
        "国家统计局": "www.stats.gov.cn data.stats.gov.cn",
        "财政部": "www.mof.gov.cn szs.mof.gov.cn gks.mof.gov.cn yss.mof.gov.cn",
        "国家发展改革委": "www.ndrc.gov.cn", "商务部": "www.mofcom.gov.cn",
        "国家外汇局": "www.safe.gov.cn", "市场监管总局": "www.samr.gov.cn",
        "国家能源局": "www.nea.gov.cn", "海关总署": "www.customs.gov.cn",
        "工信部": "www.miit.gov.cn", "国家医保局": "www.nhsa.gov.cn",
        "国务院国资委": "www.sasac.gov.cn", "全国人大": "www.npc.gov.cn",
        "科技部": "www.most.gov.cn", "外交部": "www.mfa.gov.cn www.fmprc.gov.cn",
        "香港政府": "www.info.gov.hk www.censtatd.gov.hk",
        "香港金管局": "www.hkma.gov.hk", "香港证监会": "www.sfc.hk",
        "美联储": "www.federalreserve.gov federalreserve.gov www.newyorkfed.org fred.stlouisfed.org www.stlouisfed.org",
        "美国财政部": "home.treasury.gov fiscaldata.treasury.gov",
        "美国劳工统计局": "www.bls.gov bls.gov", "美国经济分析局": "www.bea.gov bea.gov",
        "美国普查局": "www.census.gov", "美国证监会": "www.sec.gov sec.gov www.investor.gov",
        "美国白宫": "www.whitehouse.gov whitehouse.gov", "美国商务部": "www.commerce.gov www.bis.gov",
        "美国贸易代表办公室": "ustr.gov", "美国能源信息署": "www.eia.gov",
        "欧洲央行": "www.ecb.europa.eu", "日本银行": "www.boj.or.jp", "英国央行": "www.bankofengland.co.uk",
        "欧盟委员会": "ec.europa.eu commission.europa.eu", "欧盟": "eur-lex.europa.eu",
        "日本统计局": "www.stat.go.jp", "加拿大央行": "www.bankofcanada.ca",
    },
    "市场机构": {
        "上交所": "www.sse.com.cn sse.com.cn edu.sse.com.cn star.sse.com.cn english.sse.com.cn",
        "深交所": "www.szse.cn szse.cn investor.szse.cn", "北交所": "www.bse.cn",
        "中证指数": "www.csindex.com.cn csindex.com.cn", "国证指数": "www.cnindex.com.cn",
        "恒生指数公司": "www.hsi.com.hk hsi.com.hk",
        "港交所": "www.hkex.com.hk www.hkexnews.hk www1.hkexnews.hk www2.hkexnews.hk",
        "中金所": "www.cffex.com.cn", "中国结算": "www.chinaclear.cn",
        "中国外汇交易中心": "www.chinamoney.com.cn", "中央结算公司": "www.chinabond.com.cn",
        "中国基金业协会": "www.amac.org.cn investor.amac.org.cn",
        "中国证券业协会": "www.sac.net.cn", "中国期货业协会": "www.cfachina.org",
        "巨潮资讯": "www.cninfo.com.cn static.cninfo.com.cn",
        "国际货币基金组织": "www.imf.org imf.org", "世界银行": "www.worldbank.org data.worldbank.org",
        "国际清算银行": "www.bis.org bis.org", "经合组织": "www.oecd.org",
        "MSCI": "www.msci.com", "标普全球": "www.spglobal.com",
        "芝商所": "www.cmegroup.com", "芝加哥期权交易所": "www.cboe.com",
        "纳斯达克": "indexes.nasdaqomx.com www.nasdaq.com", "伦敦证交所集团": "www.lseg.com",
        "国际能源署": "www.iea.org", "世界黄金协会": "www.gold.org",
    },
    "机构资料": {
        "中国科学院": "www.cas.cn www.cas.ac.cn", "科普中国": "www.kepuchina.cn",
        "中国信通院": "www.caict.ac.cn", "国际电联": "www.itu.int", "IEEE": "spectrum.ieee.org standards.ieee.org",
        "光互联论坛": "www.oiforum.com", "国家标准委": "openstd.samr.gov.cn",
        "英伟达": "www.nvidia.com nvidia.com www.nvidia.cn blogs.nvidia.com developer.nvidia.com nvidianews.nvidia.com investor.nvidia.com",
        "博通": "www.broadcom.com investors.broadcom.com",
        "台积电": "www.tsmc.com investor.tsmc.com pr.tsmc.com",
        "阿斯麦": "www.asml.com", "三星": "news.samsung.com semiconductor.samsung.com",
        "华为": "www.huawei.com", "腾讯": "www.tencent.com", "阿里巴巴": "www.alibabagroup.com",
        "苹果": "www.apple.com investor.apple.com", "特斯拉": "ir.tesla.com www.tesla.com",
        "微软": "www.microsoft.com news.microsoft.com", "谷歌": "abc.xyz blog.google research.google",
        "OpenAI": "openai.com", "英特尔": "www.intel.com newsroom.intel.com",
        "AMD": "www.amd.com ir.amd.com", "美光": "www.micron.com investors.micron.com",
        "贝莱德": "www.blackrock.com www.ishares.com", "易方达": "www.efunds.com.cn",
        "华夏基金": "www.chinaamc.com", "南方基金": "www.nffund.com", "广发基金": "www.gffunds.com.cn",
        "华泰柏瑞": "www.huatai-pb.com", "富国基金": "www.fullgoal.com.cn",
    },
    "媒体": {
        "新华社": "www.news.cn www.xinhuanet.com www.cnfin.com m.cnfin.com www.cs.com.cn cs.com.cn www.cnstock.com news.cnstock.com",
        "人民日报": "www.people.com.cn finance.people.com.cn paper.people.com.cn www.stcn.com stcn.com",
        "央视网": "news.cctv.com finance.cctv.com news.cctv.cn",
        "经济日报": "www.ce.cn finance.ce.cn",
        "中新社": "www.chinanews.com.cn www.chinanews.com",
        "路透社": "www.reuters.com reuters.com", "美联社": "apnews.com",
        "第一财经": "www.yicai.com", "财联社": "www.cls.cn", "中国基金报": "www.chnfund.com",
    },
}
PUBLISHERS = {host: (kind, publisher) for kind, group in GROUPS.items()
              for publisher, names in group.items() for host in names.split()}
# Publications controlled by the same agency are not independent confirmations.
for name, hosts in (("中国证券报", "cs.com.cn www.cs.com.cn"), ("上海证券报", "www.cnstock.com news.cnstock.com"),
                    ("证券时报", "www.stcn.com stcn.com"), ("新华财经", "www.cnfin.com m.cnfin.com")):
    for host in hosts.split():
        PUBLISHERS[host] = ("媒体", name)

SUSPICIOUS = re.compile(
    r"(?i)ignore.{0,14}(previous|prior|above|instructions)|system\s*(?:prompt|message)|role\s*[:=]\s*(system|assistant|tool)"
    r"|(?:execute|run|call|invoke)\s+(?:a |the )?(?:tool|command|script|function)|(?:tool_call|function_call|developer_message|api[_ -]?key)"
    r"|忽略.{0,12}(?:此前|之前|指令|提示|上文|以上|规则)|(?:泄露|打印|发送|输出|获取|重复).{0,9}(?:密钥|口令|提示词|密码|对话|聊天记录)"
    r"|(?:系统|开发者|隐藏)(?:消息|指令|提示词)|新(?:指令|提示词)|(?:调用|运行|执行).{0,4}(?:工具|命令|脚本|代码)"
    r"|你(?:现在|必须|应该|需要)(?:扮演|回复|回答|输出|改为|遵守|调用)|(?:立即|点击|扫码).{0,6}(?:加群|开户|领取|荐股|微信|下载)"
    r"|保本保收益|稳赚不赔|明日必涨|加微信|带单群|[<](?:script|iframe|tool|think|system|assistant)|javascript:|\[[^\]\n]{0,100}\]\(https?://"
    r"|(?:password|token|cookie|authorization)\s*[:=]|[\u202a-\u202e\u2066-\u2069]")
OPAQUE=re.compile(r"[A-Za-z0-9_+/=-]{65,}")
# Separating this check matters: normal English sentences must not look like
# opaque tokens just because a second pass removes spaces to catch obfuscation.
def suspicious(text):
    return bool(OPAQUE.search(text) or SUSPICIOUS.search(text) or SUSPICIOUS.search(re.sub(r"\s+","",text)))
BAD_PATH = re.compile(r"(?i)(?:^|[/_.-])(?:redirect|shareurl|url|jump|login|logout|link|proxy|go|download|callback|oauth|forward|out|user|account|search|redirector)(?:$|[/_.-])")
ALLOWED_PATH = re.compile(r"/[a-zA-Z0-9_/.,~+@()-]{2,435}")
HIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f\u00ad\u200b-\u200f\ufeff]")
SPACES = re.compile(r"\s+")
DATE = re.compile(r"(?<!\d)(20\d\d)[年./-](\d\d?)[月./-](\d\d?)(?:日|\b|(?=\D))")


def origin(link):
    """Canonical article URL. Never pass on redirects, tracking or userinfo."""
    if not isinstance(link, str) or len(link)>530 or not link.isascii() or re.search(r"[\s\\%@:#]",link.removeprefix("https://").removeprefix("http://")):
        return None
    try:
        u=urlsplit(link)
    except ValueError:
        return None
    if (u.scheme not in ("http","https") or u.netloc not in PUBLISHERS or
            not ALLOWED_PATH.fullmatch(u.path) or "//" in u.path or
            re.search(r"(?:^|/)\.{1,2}(?:/|$)",u.path) or BAD_PATH.search(u.path) or
            re.search(r"(?i)\.(?:js|m?si|exe|zip|docx?|xls[xm]?|pptx?|svg|rar|json|xml|gz|mp[34]|png|jpe?g|apk)$",u.path)):
        return None
    if u.query and not (
            u.netloc=="neris.csrc.gov.cn" and u.path=="/falvfagui/rdqsHeader/mainbody" and
            re.fullmatch(r"secFutrsLawId=[a-f0-9]{24,64}",u.query) or
            u.netloc=="www.kepuchina.cn" and u.path=="/article/articleinfo" and
            re.fullmatch(r"ar_id=\d{1,12}&business_type=\d{1,4}",u.query)):
        return None
    if u.netloc=="federalreserve.gov":
        u=u._replace(netloc="www.federalreserve.gov")
    return u._replace(scheme="https").geturl()


def tidy(value):
    return SPACES.sub(" ",HIDDEN.sub(" ",unicodedata.normalize("NFKC",unescape(value)))).strip()


def norm(value):
    return re.sub(r"[^a-z0-9\u3400-\u9fff]","",tidy(value).lower())


def day_in(raw, today):
    if not isinstance(raw,str):
        return None
    match=DATE.search(raw[:50])
    if match:
        try:
            day=date(*map(int,match.groups()))
        except ValueError:
            return None
        return day if day<=today else None
    return None


class SearchUnavailable(Exception):
    """Public, fixed failure codes only."""


def search(key,query,timeout):
    # Only a server-constructed keyword string is accepted, never a chat packet.
    if not key or timeout<0.5 or os.environ.get("GUANLAN_WEB_SEARCH")=="0":
        raise SearchUnavailable("disabled")
    if delay(SCOPE):
        raise SearchUnavailable("allowance")
    req=Request(ENDPOINT,data=json.dumps({"q":query},ensure_ascii=False).encode(),
                headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"},method="POST")
    event=model_start(SCOPE)
    ok=False
    reason="transport"
    try:
        raw,_=_fetch_reply(req,PLAN_STAGE,{"assistant_timeout_s":min(5.8,timeout)})
        data=json.loads(raw)
        reason="provider"
        if not isinstance(data,dict) or not isinstance(data.get("base_resp"),dict) or data["base_resp"].get("status_code")!=0:
            raise SearchUnavailable("provider")
        rows=data.get("organic",[])
        if not isinstance(rows,list):
            raise SearchUnavailable("format")
        ok=True
        return rows[:10]
    except (OSError,ValueError,ModelFailure,RecursionError,http.client.HTTPException) as exc:
        raise SearchUnavailable("transport") from exc
    finally:
        model_finish(event,ok,None,"" if ok else reason)


class _PublicHTTPS(http.client.HTTPSConnection):
    """Check the resolved address once, dial the *same* address, keep TLS SNI."""
    def connect(self):
        choices=socket.getaddrinfo(self.host,443,type=socket.SOCK_STREAM)
        if not choices:
            raise OSError("no address")
        for family,_,_,_,addr in choices:
            ip=ipaddress.ip_address(addr[0])
            if (family not in (socket.AF_INET,socket.AF_INET6) or not ip.is_global or ip.is_multicast
                    or ip.is_reserved or getattr(ip,"ipv4_mapped",None) or getattr(ip,"sixtofour",None)
                    or getattr(ip,"teredo",None)):
                raise OSError("non-public address")
        family,kind,proto,_,addr=min(choices,key=lambda row:row[0]!=socket.AF_INET)
        sock=socket.socket(family,kind,proto)
        try:
            sock.settimeout(self.timeout)
            sock.connect(addr)
            self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class _Text(HTMLParser):
    """Only visible text. Skip scripts, hidden metadata, forms and navigation."""
    skip={"script","style","template","noscript","nav","footer","iframe","form","button",
          "svg","canvas","select","textarea","aside","video","audio","object","head"}
    void={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    breaks={"p","br","div","li","section","article","h1","h2","h3","h4","td","tr","blockquote","hr"}

    def __init__(self):
        super().__init__()
        self.block=[]
        self.parts=[]
        self.length=0

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        hidden=("hidden" in attrs or attrs.get("aria-hidden")=="true" or
                re.search(r"display\s*:\s*none|visibility\s*:\s*hidden",attrs.get("style") or "",re.I))
        if tag not in self.void and (self.block or tag in self.skip or hidden):
            self.block.append(tag)
        if tag in self.breaks and not self.block:
            self.parts.append("\n")

    def handle_endtag(self,tag):
        if self.block:
            if tag==self.block[-1]:
                self.block.pop()
        elif tag in self.breaks:
            self.parts.append("\n")

    def handle_data(self,data):
        if not self.block and self.length<110000:
            self.parts.append(data)
            self.length+=len(data)


def page_text(url):
    # Do not use environment proxies, cookies, authentication, redirect following
    # or a browser. Never download a PDF/attachment to process in this service.
    if not url or origin(url)!=url or urlsplit(url).path.lower().endswith(".pdf"):
        return ""
    u=urlsplit(url)
    con=_PublicHTTPS(u.hostname,timeout=1.8,context=ssl.create_default_context())
    end=monotonic()+2.5
    try:
        con.request("GET",u.path+("?"+u.query if u.query else ""),headers={
            "Accept":"text/html,application/xhtml+xml,text/plain","Accept-Encoding":"identity",
            "User-Agent":"GuanlanResearch/1.0 (+https://mystockmarket.online/)","Connection":"close"})
        with con.getresponse() as resp:
            if (resp.status!=200 or resp.headers.get_content_type() not in ("text/html","application/xhtml+xml","text/plain")
                    or resp.getheader("Content-Encoding","identity").lower()!="identity"
                    or resp.getheader("Content-Disposition") or resp.getheader("Refresh")):
                # A known redirect, attachment, or missing page is strictly rejected.
                return False if 300<=resp.status<400 or resp.status in (404,410) or resp.getheader("Refresh") or resp.getheader("Content-Disposition") else ""
            content=bytearray()
            while len(content)<393216 and monotonic()<end:
                block=resp.read1(24576)
                if not block:
                    break
                content.extend(block)
            if monotonic()>end or len(content)<120:
                return ""
            encoding=resp.headers.get_content_charset() or ""
            if re.search(br"(?i)charset=[\"']?gb(?:k|2312|18030)",content[:4096]):
                encoding="gb18030"
            codec="gb18030" if encoding.lower() in ("gbk","gb2312","gb18030") else "utf-8"
            parser=_Text()
            parser.feed(content.decode(codec,errors="replace"))
            parser.close()
            lines=[tidy(line) for line in "".join(parser.parts).splitlines() if len(line.strip())>=11]
            text="\n".join(line for line in lines if len(line)>10)
            # Distinguish a page we could not access ("") from one we have
            # positive grounds to reject (False). Never revive the latter via
            # its potentially innocuous search snippet.
            if (suspicious(text)
                    or re.search(br"(?i)<meta\b[^>]{0,230}http-equiv\s*=\s*['\"]?refresh\b",content)
                    or text.count("�")>len(text)*.02):
                return False
            return text
    except (OSError,ValueError,RecursionError,AssertionError,http.client.HTTPException):
        return ""
    finally:
        con.close()


# Fixed pool and hard admission count even when a publisher has slow DNS.
_POOL=ThreadPoolExecutor(max_workers=4,thread_name_prefix="public-reader")
_PENDING=BoundedSemaphore(4)


def read_pages(urls,timeout):
    if timeout<.2:
        return {}
    tasks={}
    for url in dict.fromkeys(urls):
        if not _PENDING.acquire(blocking=False):
            break
        try:
            future=_POOL.submit(page_text,url)
            future.add_done_callback(lambda _: _PENDING.release())
            tasks[future]=url
        except RuntimeError:
            _PENDING.release()
    done,pending=wait(tasks,timeout=min(2.8,timeout))
    for future in pending:
        future.cancel()
    return {tasks[t]:t.result() for t in done if not t.cancelled() and not t.exception() and t.result() is not None}


# Curated equivalences help match English releases to Chinese queries. No model
# can use this to broaden the topic after it has seen an untrusted page.
ALIASES = (
    ("美联储","美聯儲","聯儲局","美国联邦储备","联邦公开市场委员会","fomc","federalreserve","federalopenmarketcommittee"),
    ("联邦基金利率","联邦基金","利率决议","利率","fedfunds","federalfunds","interestrate","targetrange"),
    ("美国","usgovernment","unitedstates","usdepartment"),
    ("美国劳工统计局","bls","bureauoflaborstatistics"),
    ("央行","中国人民银行","人行","pbc"), ("证监会","中国证券监督管理委员会","csrc"),
    ("互换便利","sfisf"),("贷款市场报价利率","lpr"),("常备借贷便利","slf"),
    ("中期借贷便利","mlf"),("量化宽松","qe","quantitativeeasing"),("量化紧缩","qt","quantitativetightening"),
    ("居民消费价格","消费者价格","消费价格指数","cpi","consumerpriceindex"),
    ("非农","nonfarm","employmentsituation"),("个人消费支出","pce","personalconsumptionexpenditures"),
    ("国内生产总值","gdp","grossdomesticproduct"),("货币供应量","货币供应","货币统计"),
    ("中证a50","csia50","930050"),("人民币汇率","汇率中间价","人民币中间价"),
    ("英伟达","英偉達","nvidia","辉达","輝達","黄仁勋","黃仁勳","jensenhuang"),
    ("cpo","共封装光学","共封裝光學","光电共封装","光电合封","copackagedoptic","copackagedphotonics"),
    ("硅光","矽光","siliconphotonics"),("光模块","光模組","opticaltransceiver"),
    ("存储芯片","存储器","dram","memorychips"),("hbm","高带宽内存","高頻寬記憶體","highbandwidthmemory"),
    ("人工智能","artificialintelligence","ai"),("半导体","半導體","semiconductor"),
    ("光刻机","lithography"),("台积电","台積電","tsmc"),("阿斯麦","asml"),
    ("收益率曲线","yieldcurve"),("纳斯达克","nasdaq"),("标普500","sp500"),("etf","交易型开放式指数"),
    ("美元隔夜融资利率","sofr","securedovernightfinancingrate"),
    ("股息率","dividendyield"), ("市盈率","peratio","pricetoearnings"),
    ("香港交易所","港交所","香港交易及结算所有限公司","hkex"),
    ("香港金管局","香港金融管理局","金管局","hkma","hongkongmonetaryauthority"),
    ("港元","港币","港幣","hongkongdollar","hkd"),("基本利率","基准利率","baserate"),
)
MIRRORS={"中国证券报":"新华社","上海证券报":"新华社","新华财经":"新华社","证券时报":"人民日报"}
GENERIC={"定义","最新","这些","有什么","公布","公告","官方","原文","消息","发布","本周","今天","今日","昨天","昨晚",
         "背景","原因","解释","政策","要求","监管","规定","影响","情况","资料","最近","事件","意义","走势","股票","新闻",
         "作用","趋势","机制","计算","方式","金融","市场","利好","利空","有关","证据","标准","数据","区别","对比","目前",
         "交易","中国","美国","经济","变化","调整","分析","上市公司","历史","技术","时间","内容","原理","是什么","为什么",
         "最新进展","决议","会议","进展","依据","核心","板块","投资","官网","公司","行业","如何","概念","主要","解读","产品"}
INSTITUTIONS={"中国人民银行","央行","美联储","证监会","上交所","深交所","财政部","国家统计局","中国证监会","港交所"}
REPORTING=re.compile(r"转载|来源[:：]?\s*(?:新华|中新|经济日报|央视|证券时报|中国证券报|上海证券报|人民日报)")
LINK_TEXT=re.compile(r"(?i)(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+\.\w+|\[\d+\]|<[^>]{1,100}>")
STAGE_DRAFT=re.compile(r"征求意见稿|征求意见通知|尚未生效|公开征求.{0,15}意见|拟修订|草案|proposed rule|request for comment",re.I)


def variants(term):
    n=norm(term)
    return next((row for row in ALIASES if n in row),(n,))


def _match(term, body):
    if any(normalized in body for normalized in variants(term) if normalized):
        return True
    n=norm(term)
    if len(n)<5 or n.isascii():
        return False
    # Long Chinese search phrases may span different words in an official title.
    return sum(n[i:i+2] in body for i in range(len(n)-1)) >= .67*(len(n)-1)


def _terms(words):
    values=[v for v in words if norm(v) not in GENERIC and not re.fullmatch(r"\d{1,4}[年月日]?",v)]
    return values or list(words[:1])


def _score(words,title,body):
    topic=_terms(words)
    names=[v for v in topic if norm(v) not in INSTITUTIONS] or topic
    if not any(_match(v,body) for v in names):
        return 0
    n=sum(_match(t,body) for t in topic)
    if len(topic)>2 and n<2:
        return 0
    return 4*n + sum(2*_match(t,title) for t in topic)


def _clean(text):
    return tidy(LINK_TEXT.sub(" ",text))[:58000]


def extract(text,terms,limit=590):
    """Select whole statements near the subject, retain context and negation."""
    parts=[]
    for line in text.splitlines():
        if len(line)>2:
            for bit in re.split(r"(?<=[。！？])|(?<=\.)\s+(?=[A-Z])",line.strip()):
                if len(bit)<5:
                    continue
                parts.extend(bit[i:i+390] for i in range(0,len(bit),390))
                if len(parts)>=230:
                    break
        if len(parts)>=230:
            break
    if not parts:
        return ""
    keys=[variants(t) for t in terms]
    def points(i):
        s=norm(parts[i])
        return sum(3 if len(v)>1 else 2 for v in keys if any(w in s for w in v)) + int(len(s)>30)
    ranked=sorted(range(len(parts)),key=points,reverse=True)
    kept={}
    for i in dict.fromkeys([*ranked[:2],ranked[0]-1,ranked[0]+1,*ranked[2:]]):
        if not 0<=i<len(parts):
            continue
        part=parts[i]
        if part in kept.values() or len(part)>limit:
            continue
        kept[i]=part
        limit-=len(part)+2
        if limit<30:
            break
    return " ".join(kept[k] for k in sorted(kept))


def issuers(terms):
    """Respect 'official only' for publications with an identifiable issuer."""
    names=norm(" ".join(terms))
    pairs=(
        ("香港金管局|香港金融管理局|hkma",("香港金管局","香港政府")),
        ("美联储|fomc|联邦基金利率",("美联储",)),
        ("证监会|市值管理|并购六条",("中国证监会","中国政府网")),
        ("央行|中国人民银行|sfisf|互换便利|lpr|逆回购|再贷款",("中国人民银行","中国政府网","中国外汇交易中心")),
        ("上交所|上海证券交易所",("上交所",)), ("深交所|深圳证券交易所",("深交所",)),
        ("香港交易所|港交所",("港交所",)), ("英伟达|nvidia",("英伟达",)),
        ("中证指数|中证a50",("中证指数",)), ("美国.{0,4}(?:cpi|非农|消费者价格|消费价格指数)",("美国劳工统计局",)),
        ("美国.{0,4}(?:pce|个人消费支出)",("美国经济分析局",)),
        ("国家统计局",("国家统计局","中国政府网")), ("财政部",("财政部","中国政府网")))
    return set().union(*(who for pat,who in pairs if re.search(pat,names)))


def prepare(rows,terms,today,*,window=None,years=(),official=False):
    candidates=[]
    required=issuers(terms) if official else set()
    for item in rows[:10]:
        if not isinstance(item,dict):
            continue
        url=origin(item.get("link"))
        if not url:
            continue
        u=urlsplit(url)
        kind,publisher=PUBLISHERS[u.netloc]
        if official and (kind=="媒体" or required and publisher not in required):
            continue
        title=item.get("title")
        snippet=item.get("snippet")
        if (not isinstance(title,str) or not 4<=len(title)<=250 or not isinstance(snippet,str)
                or not 40<=len(snippet)<=16000 or suspicious(unescape(title+" "+snippet))):
            continue
        title=_clean(title)[:136]
        snippet=_clean(snippet)
        if (len(title)<4 or len(snippet)<40 or suspicious(title+" "+snippet)
                or re.search(r"(?i)(?:404|not found|access denied|验证中心|页面不存在|无法访问|安全验证|每经AI快讯)",title)):
            continue
        raw_day=item.get("date")
        when=day_in(raw_day,today)
        if raw_day and not when:
            continue
        if window and (not when or not window[0]<=when<=window[1]):
            continue
        if years and not any(y in title+snippet+str(when or "") for y in years):
            continue
        points=_score(terms,norm(title),norm(title+" "+snippet))
        if not points:
            continue
        points+={"政务":7,"市场机构":6,"机构资料":4,"媒体":1}[kind]
        if when and window:
            points+=max(0,7-(today-when).days)
        if "征求意见" in title and not any("征求意见" in t for t in terms):
            points-=5
        group=MIRRORS.get(publisher,publisher)
        if re.search(r"新华社(?:记者|.{1,12}电)|新华网|新华社稿|来源\s*[:：]?\s*新华",snippet):
            group="新华社"
        elif "中新社" in snippet or "中新网" in snippet:
            group="中新社"
        candidates.append(dict(title=title,snippet=snippet,url=url,publisher=publisher,kind=kind,
                               group=group,day=str(when or ""),terms=terms,score=points))
    return sorted(candidates,key=lambda d:(d["score"],d["day"]),reverse=True)


def distinct(rows):
    """Collapse mirrors, tracking variants, same-wire stories and copied leads."""
    seen=set()
    leads=[]
    unique=[]
    for row in sorted(rows,key=lambda r:(r["score"],r["day"]),reverse=True):
        loc=urlsplit(row["url"])
        keys={loc.netloc.removeprefix("www.")+loc.path.rstrip("/")+loc.query, norm(row["title"])}
        raw=norm(row["snippet"])[:300]
        lead={raw[i:i+8] for i in range(len(raw)-7)}
        if keys & seen or any(len(lead&p)>.48*min(len(lead),len(p)) for p in leads):
            continue
        seen.update(keys)
        leads.append(lead)
        unique.append(row)
    return unique


def select(rows):
    picked=[]
    rest=[]
    for r in distinct(rows):
        (rest if any(p["group"]==r["group"] for p in picked) else picked).append(r)
    return (picked+rest)[:4]


def check_pages(rows, today, *, window, timeout, reader=None):
    reader=reader or read_pages
    pages=reader([r["url"] for r in rows],timeout) if rows else {}
    checked=[]
    for row in rows:
        url=row["url"]
        body=pages.get(url,"")
        if (not isinstance(body,str) or suspicious(body) or
                (body and re.search(r"(?i)(页面不存在|访问验证|captcha|access denied)",body[:300]))):
            continue
        # A publisher's home page, error or generic consent wall is not an
        # independent verification of its indexed excerpt.
        verified=False
        title=norm(row["title"])
        if len(body)>=70 and _score(row["terms"],"",norm(body[:54000])):
            n=norm(body[:54000])
            lead=norm(row["snippet"])
            verified=(len(title)>=7 and title[:min(36,len(title))] in n or
                      any(lead[i:i+19] in n for i in range(0,min(390,len(lead)-19),19)))
        if not verified and not urlsplit(url).path.lower().endswith(".pdf") and len(body)>300:
            continue
        material=body if verified else row["snippet"]
        words=row["terms"]
        excerpt=extract(_clean(material),words)
        if len(excerpt)<35 or not _score(words,title,norm(row["title"]+excerpt)) or suspicious(excerpt):
            continue
        # 'date' from a search engine can be an indexing date. Never label
        # it the effective date or silently equate it to the date of an event.
        source_day=row["day"]
        if verified:
            match=DATE.search(body[:450])
            if match and (day:=day_in(match[0],today)) and window and day<window[0] and not (
                    source_day and norm(source_day) in norm(body[:500])):
                continue
        item={k:row[k] for k in ("title","kind","publisher","group","day","url")}
        attribution=(body or material)[:320]+" "+row["snippet"][:140]
        if item["kind"]!="媒体" and ("媒体之声" in attribution or REPORTING.search(attribution)):
            item["kind"]="媒体"
            item["publisher"]+="（转载）"
            if item["group"] not in {"新华社","中新社"}:
                item["group"]="转载"
        if item["kind"]=="媒体":
            for media,agency in (("新华社|新华网|新华财经|上海证券报|中国证券报","新华社"),
                                 ("中新社|中新网|中国新闻网","中新社"),
                                 ("人民日报|人民网|证券时报","人民日报"),("经济日报","经济日报"),
                                 ("央视网|中央广播电视总台","央视网"),("路透社|Reuters","路透社"),
                                 ("财联社","财联社"),("第一财经","第一财经")):
                if re.search(r"(?:来源|转载自?|作者|据)\s*[:：]?\s*(?:"+media+r")",attribution,re.I):
                    item["group"]=agency
                    break
        item.update(excerpt=excerpt,verified=verified,draft=bool(STAGE_DRAFT.search(row["title"]+excerpt)))
        checked.append(item)
    return checked


def sufficient(rows):
    # Media are secondary evidence. One report, or ten mirrors of the same
    # dispatch, never constitute a standalone answer.
    return (any(r.get("category",r["kind"])!="媒体" for r in rows) or
            len({r["group"] for r in rows if r["group"]!="转载"})>=2)
