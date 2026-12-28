"""Select additional public-policy, global and industrial stories from the primary feed.

One primary call per slot. The main CLS watermark and the existing training
sample are separate. Keep actual media names; no new trusted-source grants.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
import json
import re
import unicodedata

from pipeline.calendar import shanghai_now
from pipeline.data_service import primary_token
from pipeline.model_plan import allowance, pressure, read_plan
from pipeline.sentiment import _is_rumor, _merge_stock_api_news
from pipeline.stock_api import _Failure, _news_records
from relay_common import relay_client
from recovery_priority import ledger
import cloud_news as news
import news_health
import major_news
from news_signals import CORRECTION, market_note, urgent


CHANNELS = {"10jqka":"同花顺财经", "wallstreetcn":"华尔街见闻", "sina":"新浪财经"}
MAX_ADDITIONS = 4
MAX_INTAKE = 12
MAX_WAITING = 12
PUBLIC = re.compile(r"国务院|政治局会议|中央经济工作会议|中央财办|全国人大|人民银行|中国央行|(?<![日欧英国美加澳俄挪韩瑞法巴泰印德纽新联])央行|外汇局|证监会|中基协|"
                    r"金融监管总局|中金所|上交所|深交所|北交所|财政部|商务部|工信部|工业和信息化部|(?<![省市区县州])发改委|"
                    r"国家外汇管理局|国家发展改革委|国家发展和改革委员会|(?<![省市区县州])国资委|国家能源局|市场监管总局|中央汇金|国家医保局|国家数据局|科技部|自然资源部|港交所|香港金管局")
ACTION = re.compile(r"发布|出台|修订|印发|公告|公布|宣布|要求|通知|意见|调整|支持|推进|实施|监管|新规|执法|启动|回应|明确|"
                    r"试点|取消|扩大|批准|审议|施行|决定|降低|暂停|免征|补贴|限制|关税|管制|政策|从严|预算")
DATA = re.compile(r"(?:中国|美国|日本|欧元区|我国|国家统计局|海关总署).{0,24}?(?:非农|失业率|通胀|CPI|PPI|PMI|GDP|PCE|"
                  r"社会融资|社会消费品|工业增加值|制造业指数|进出口总值|出口额|外汇储备|新增贷款|零售额|国内生产总值)",re.I)
GLOBAL = re.compile(r"欧英日央行|美联储|联邦储备|美国财政部|美国商务部|美众议院|欧洲央行|日本央行|美债收益率|中美经贸|"
                    r"中美贸易|贸易谈判|出口管制|进口关税|加征关税|关税豁免|关税协议|实体清单|资本管制|"
                    r"OPEC|欧佩克|国际能源署|霍尔木兹|重要航道|国际货币基金组织|世贸组织",re.I)
INTERNATIONAL = re.compile(r"美国|美方|白宫|特朗普|欧盟|日本|韩国|俄乌|俄罗斯|伊朗|以色列|中东|也门|G7|东盟|德国")
LINK = re.compile(r"关税|制裁|利率|加息|降息|通胀|管制|财政刺激|芯片|半导体|稀土|原油|油价|供应链|天然气|"
                  r"运价|航运|红海|油轮|贸易协定|经贸|停火协议|数据中心|人工智能|算力|稀有金属|财政赤字|美债|出口限制|禁售")
TECH = re.compile(r"黄仁勋|英伟达|NVIDIA|台积电|ASML|阿斯麦|OpenAI|Anthropic|华为|中芯国际|DeepSeek|"
                  r"中国移动|工业母机|半导体设备|光刻机|光模块|大模型|算力|存储芯片|先进制程|HBM|人形机器人|具身智能|"
                  r"固态电池|动力电池|光伏组件|碳酸锂|新能源车|新能源汽车|电网投资|电价机制|国家电网|创新药",re.I)
INDUSTRY = re.compile(r"量产|停产|扩产|投产|产能|供货|断供|订单|签署|新建|涨价|降价|上调|下调|出货|交付|销售数据|"
                      r"禁令|出口|核准|项目获批|开工|研发投入|收购|发布|推出|融资|产品价格|最高执行官|首席执行官|CEO|辞任",re.I)
IGNORE = re.compile(r"龙虎榜|早盘必读|荐股|牛股|涨停揭秘|股民必看|复盘必读|投资日历|风险提示书|中奖|抽奖|"
                    r"点击领取|广告推广|扫码|盘中快讯|异动拉升|短线拉升|短线跳水|概念股一览|机构推荐|个股雷达|新浪声明")
FILLER = re.compile(r"^(?:【.{1,40}?】)?(?:财联社|新浪财经|同花顺|华尔街见闻|新华社)?\s*\d{1,2}月\d{1,2}日(?:讯|电)[，：,\s]*")


NOT_POLICY = re.compile(r"限售股|首次公开发行|路演|股票交易|[退上]市风险|股价连续|增持股份|公司债券|募资|定增|董秘|召开股东|"
                        r"招股书|股票停牌|投资者互动|发行价格|股票终止|上市辅导|非公开发行|收到.{0,9}监管函|问询函|"
                        r"省委书记.{0,50}会见|签署.{0,12}合作协议|会谈|座谈交流|会见|股东大会|申报稿|IPO",re.I)
POLICY_SIGNAL = re.compile(r"国务院|中央经济工作会议|政治局会议|财政政策|货币政策|产业政策|调控|降息|降准|逆回购|"
                           r"专项债|印发|通知|实施方案|方案|办法|管理规定|指导意见|征求意见|行动计划|改革|许可|补贴|"
                           r"税率|减税|贴息|预算|暂停进口|出口管制|反倾销|关税|罚则|新规|工作会议|管理条例|监管规则")
RELEASED = re.compile(r"同比|环比|前值|初值|终值|录得|公布.{0,20}\d|升至|降至|增速|%|％")
OUTLOOK = re.compile(r"下周|前瞻|或将|即将|预测|有望|预计|将公布|预告|猜测")

FOREIGN_AUTHORITY = re.compile(r"(?:美国|美方|欧盟|英国|日本|韩国|印度|俄罗斯|法国|德国|欧洲|欧英日|加拿大|澳大利亚)(?:央行|政府|国会|财政部|商务部|能源部|证监会)|美联储")

def classify(item):
    text = (item.get("title") or "") + " " + (item.get("full_text") or "")[:420]
    if (not text.strip() or IGNORE.search(text) or _is_rumor(item)
            or re.search(r"抽奖|制作人.{0,10}谈|游戏主播|畅谈|召开学习|领导小组.{0,8}会议上强调|"
                         r"传达学习|深入学习|会见.{0,20}(?:一行|董事长)|粉丝|路演|交易异动|股价连续",text)):
        return None
    topic = item.get("title") or text[:72]
    if DATA.search(text) and RELEASED.search(text) and not OUTLOOK.search(topic):
        return 10, "经济数据"
    if (PUBLIC.search(text) and ACTION.search(text) and POLICY_SIGNAL.search(text) and not NOT_POLICY.search(text)
            and not FOREIGN_AUTHORITY.match(topic.lstrip("【（("))):
        return 9, "政策动向"
    if GLOBAL.search(text) or FOREIGN_AUTHORITY.search(text) and ACTION.search(text) and LINK.search(text):
        return 8, "全球市场"
    if INTERNATIONAL.search(text) and LINK.search(text):
        return 7, "全球市场"
    if (TECH.search(text) and INDUSTRY.search(text)
            and not re.search(r"省委书记|代省长|会见|调研座谈|学习贯彻|观点分享|IPO路演|上市风险|受邀出席|到场参观|主旨演讲",text)):
        return 6, "产业动态"
    if item.get("source") == major_news.CHANNEL and major_news.matches(item):
        return 5, "市场动态"
    return None


def signature(item):
    raw = FILLER.sub("",unicodedata.normalize("NFKC",item.get("full_text") or ""))
    text = "".join(c for c in raw.casefold() if c.isalnum())
    # A revised value, a sign reversal, or a denial is not a duplicate.
    qualifiers = tuple(re.findall(r"[+−-]?\d+(?:[.]\d+)?%?|否认|澄清|修正|尚未|不会|不再|取消|暂停|未获|下调|上调|"
                                  r"增长|下降|减少|降低|提高|上涨|下跌|不|无",raw))
    grams = {text[i:i+5] for i in range(max(0,len(text)-4))} if len(text)<=1000 else set()
    # A reissued headline can withdraw a fact even if the wire service
    # hasn't replaced its original body yet.
    title = FILLER.sub("",unicodedata.normalize("NFKC",item.get("title") or ""))
    changed = tuple(w for w in CORRECTION.findall(title) if w not in raw)
    figures = tuple(v for v in re.findall(r"[+−-]?\d+(?:[.]\d+)?%?",title) if v not in qualifiers)
    return text,(qualifiers,changed,figures),grams


def repeated(a,b):
    if a[1]!=b[1] or not a[0] or not b[0]:
        return False
    if a[0]==b[0]:
        return True
    if min(len(a[0]),len(b[0]))<36 or not a[2] or not b[2]:
        return False
    return len(a[2] & b[2]) >= .88*max(len(a[2]),len(b[2]))


def candidates(channel, rows, start, now, secret, *, observed=None):
    """Check requested time, origin and body independently of the CLS feed."""
    accepted=[]
    rejected=0
    for raw in rows:
        try:
            if channel == major_news.CHANNEL:
                raw, publisher = major_news.dispatch(raw, secret)
            else:
                publisher = CHANNELS[channel]
            parsed = _news_records([raw],now,now.isoformat(),secret)
            if not parsed or datetime.fromisoformat(parsed[0]["published_at"]) < start:
                rejected+=1
                continue
        except (KeyError,TypeError,ValueError,AssertionError,_Failure):
            rejected+=1
            continue
        item=parsed[0]
        if observed is not None:
            observed.append(item["published_at"])
        item.update(source=channel,source_name=publisher,credibility="media",verification="unverified")
        if channel == major_news.CHANNEL:
            item.update(full_text_method="provider_major_news_text",full_text_scope="要闻来源正文，已去除页面标签")
        if len(item["full_text"].strip())<14 or len(item["full_text"])>12000:
            continue
        scored=classify(item)
        if not scored:
            continue
        points,topic=scored
        if channel == major_news.CHANNEL and market_note(item.get("title") or ""):
            # Keep attributable analysis, behind primary events about markets,
            # industry or policy. Long reports often quote all three.
            points,topic=3,"机构观点"
        item.update(category=topic)
        title=item["title"] or item["full_text"]
        if len(title)>70:
            headline=re.split(r"[。；！？\n]",title,1)[0].strip()
            title=headline if len(headline)>=10 else title
            if len(title)>70:
                title=title[:68].rstrip("、，,。；")+"…"
        item["title"]=title
        normalized={"stock_api_news":[item]}
        _merge_stock_api_news(normalized,now)
        if normalized.get("news"):
            article=normalized["news"][0]
            # Supplementary rows must not satisfy CLS-specific recovery checks.
            article["id"]=article["id"].replace("stock-api-news-","channel-news-",1)
            accepted.append((points,article))
    return accepted,rejected


def select(pairs,known,limit=MAX_ADDITIONS,*,qualified=None,priority=()):
    """Prefer policy and macro events while retaining topic diversity."""
    # Distinct numeric or correction markers cannot match. Only compare
    # the full text against the bucket with exactly the same markers.
    seen=defaultdict(list)
    for item in known:
        if item.get("full_text"):
            sig=signature(item)
            seen[sig[1]].append(sig)
    count=Counter()
    hits=[]
    selected=[]
    for score,item in sorted(pairs,key=lambda pair:(pair[0],pair[1]["published_at"]),reverse=True):
        sig=signature(item)
        if any(repeated(sig,prior) for prior in seen[sig[1]]):
            continue
        seen[sig[1]].append(sig)
        hits.append((score,item))
        if qualified is not None:
            qualified.append(item)
    while hits and len(selected)<limit:
        i=max(range(len(hits)),key=lambda i:(hits[i][1].get("id") in priority,
              hits[i][0]-3*count[hits[i][1]["category"]],hits[i][1]["published_at"]))
        _,item=hits.pop(i)
        selected.append(item)
        count[item["category"]]+=1
    return selected


def waiting_candidates(db,bucket):
    """Read only the designated selection window. Unpublished text stays private."""
    raw=news.checkpoint(db,"context_waiting")
    if not raw or len(raw)>512000:
        return []
    try:
        record=json.loads(raw)
        if record["bucket"]!=bucket:
            return []
        items=[]
        for item in record["items"][:MAX_WAITING]:
            if (not isinstance(item,dict) or not item.get("id","").startswith("channel-news-")
                    or item.get("source_id") not in {"stock_api:"+key for key in CHANNELS}
                    or not item.get("full_text") or not item.get("category") or not item.get("published_at")):
                continue
            if scored:=classify(item):
                items.append((scored[0],item))
        return items
    except (ValueError,KeyError,AttributeError,TypeError):
        return []


def carry_candidates(db,choices,now,bucket):
    """Let an idle channel use verified overflow without another source call.

    The last channel used to discard all of its excess at :07. Only rows
    first returned in this ten-minute window may cross its boundary. A
    receipt cannot perpetually renew itself by circulating between sources.
    """
    if not choices:
        return ""
    keep=choices[:MAX_WAITING]
    if now.minute%10>=7:
        start=datetime.fromisoformat(bucket)
        end=start+timedelta(minutes=10)
        if start.date()!=end.date():
            return ""
        keep=[row for row in keep if db.execute("""SELECT 1 FROM news_delivery
            WHERE id=? AND source=? AND returned>=? AND returned<? AND lane='live'
            AND admitted IS NULL""",(row["id"],row["source_id"],start.timestamp(),end.timestamp())).fetchone()]
        bucket=end.isoformat()
    if not keep:
        return ""
    return json.dumps({"bucket":bucket,"items":keep},separators=(",",":"),ensure_ascii=False)


def rank_candidates(pairs,waiting,known,now,*,unserved=(),qualified=None):
    # A newly announced measure takes precedence over older coverage of
    # comparable importance. A late source can still supply a major release.
    cutoff=(now-timedelta(hours=1)).isoformat()
    combined=[*pairs,*waiting]
    priority={item["id"] for _,item in combined if urgent(item)}
    pool=[(score-2*(item["published_at"]<cutoff)+(item["id"] in unserved)+10*(item["id"] in priority),item)
          for score,item in combined]
    choices=select(pool,known,limit=MAX_WAITING+MAX_INTAKE,qualified=qualified,priority=priority)
    # Keep a place for this source, even when another channel had a burst.
    if waiting and pairs and choices and not urgent(choices[0]):
        current_ids={item["id"] for _,item in pairs}
        for i,item in enumerate(choices):
            if item["id"] in current_ids:
                choices.insert(0,choices.pop(i))
                break
    return choices


def intake_limit(now):
    """More room only under fresh, healthy quota conditions. Never bill here."""
    at=now.timestamp()
    plan=read_plan(news.STATE/"request-usage",at)
    if pressure(plan,at)!="normal":
        return MAX_ADDITIONS
    slots=allowance(plan,at)
    if not slots.get("digest"):
        return MAX_ADDITIONS
    remaining=min(plan["interval"]["remaining"],(plan.get("weekly") or {}).get("remaining",100))
    if remaining>=75 and slots.get("batch") and slots.get("stream"):
        return MAX_INTAKE
    if slots.get("stream"):
        return 8
    return 6 if slots.get("briefs") else MAX_ADDITIONS


def capacity(limit, spent, minute, choices):
    """Share remaining places across channels unless an urgent release arrives."""
    reserve=(limit//2 if minute%10<4 else max(1,limit//4) if minute%10<7 else 0)
    free=max(0,limit-spent)
    return min(free,max(free-reserve,sum(urgent(r) for r in choices)))


def current(db,day):
    return [json.loads(raw) for raw, in db.execute(
        "SELECT payload FROM articles WHERE day=? ORDER BY published DESC",(day,))]


def next_channel(db,now):
    # No outbound traffic when a channel is cooling down. Rotate by observed
    # check, not a modulo of the wall clock, to survive missed timer slots.
    now_text=now.isoformat()
    eligible=[k for k in CHANNELS if news.checkpoint(db,"channel_retry:"+k)<=now_text]
    if not eligible:
        return None
    return min(eligible,key=lambda k:news.checkpoint(db,"channel_at:"+k))


def collect(db, now, fetch, secret, book=None, *, features=False):
    now=now.replace(microsecond=0)
    day=now.date().isoformat()
    channel=major_news.CHANNEL if features else next_channel(db,now)
    if features and news.checkpoint(db,"channel_retry:"+channel)>now.isoformat():
        return {"deferred":True}
    if not channel or (book is not None and book.should_defer("other",now.timestamp())):
        return {"deferred":True}
    previous=news.checkpoint(db,"channel_ok:"+channel)
    start=now.replace(hour=0,minute=0,second=0)
    if features:
        # The magazine feed may arrive well after its publication time.
        # Include the end of yesterday on the first poll after midnight.
        start=now-timedelta(hours=5)
        if latest:=news.checkpoint(db,"major_latest"):
            # Allow late and corrected titles without downloading a whole session at each poll.
            start=max(start,min(now-timedelta(minutes=90),datetime.fromisoformat(latest)-timedelta(minutes=55)))
    if previous and not features:
        # A late 23:xx dispatch may arrive after midnight. Bound recovery
        # after long downtime and keep the article under its original date.
        start=max(now-timedelta(hours=4),datetime.fromisoformat(previous)-timedelta(hours=3))
    if not features and news.checkpoint(db,"channel_cut:"+channel)=="1":
        start=max(start,now-timedelta(hours=1))
    row_limit=major_news.LIMIT if features else news.NEWS_LIMIT
    params={"start_date":start.strftime("%F %T"),"end_date":now.strftime("%F %T"),"limit":row_limit}
    if not features:
        params["src"]=channel
    try:
        rows=fetch(major_news.CHANNEL if features else "news",params)
        returned=shanghai_now().timestamp()
        observed=[]
        pairs,rejected=candidates(channel,rows,start,now,secret,observed=observed)
    except _Failure as exc:
        if features and exc.deferred:
            return {"channel":channel,"deferred":True}
        with db:
            news.poll_receipt(db,channel,now,None,0,0,failed=True)
            news.set_checkpoint(db,"channel_at:"+channel,now.isoformat())
            news.set_checkpoint(db,"channel_retry:"+channel,
                                (now+timedelta(seconds=max(60,exc.retry_seconds))).isoformat())
        return {"channel":channel,"error":exc.code}
    capped=len(rows)>=row_limit
    result={"channel":channel,"checked_at":now.isoformat(),"received":len(rows),"matched":len(pairs),
            "rejected":rejected,"capped":capped}
    # Gram comparison and source I/O must not take a write lock away from CLS.
    last=db.execute("SELECT COALESCE(max(rowid),0) FROM articles").fetchone()[0]
    bucket=now.replace(minute=(now.minute//10)*10,second=0).isoformat()
    waiting=[] if features else waiting_candidates(db,bucket)
    earliest=min([start.date().isoformat(),*(item["published_at"][:10] for _,item in waiting)])
    known=current(db,day) if pairs or waiting else []
    if (pairs or waiting) and earliest<day:
        known+=current(db,earliest)
    limit=intake_limit(now)
    unserved={row[0] for row in db.execute(
        "SELECT id FROM news_waiting_delivery WHERE source=? AND rounds>=2 AND touched>=?",
        ("stock_api:"+channel,now.timestamp()-4*3600))}
    qualified=[]
    choices=rank_candidates(pairs,waiting,known,now,unserved=unserved,qualified=qualified) if pairs or waiting else []
    with db:
        db.execute("BEGIN IMMEDIATE")
        # The three flash channels share their existing budget. A late burst
        # of wire releases must not lock out every feature in the final slot.
        # Only intake is separate. Model calls still use the common quota.
        spend_key="major_spent" if features else "context_spent"
        spent=news.checkpoint(db,spend_key).split("|")
        used=int(spent[1]) if len(spent)==2 and spent[0]==bucket and spent[1].isdigit() else 0
        if choices:
            changed=[json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM articles WHERE rowid>? AND day BETWEEN ? AND ?",
                (last,earliest,day))]
            if changed:
                signatures=[signature(item) for item in changed]
                duplicate=set()
                for item in qualified:
                    sig=signature(item)
                    if any(repeated(sig,s) for s in signatures):
                        duplicate.add(item["id"])
                choices=[item for item in choices if item["id"] not in duplicate]
                qualified=[item for item in qualified if item["id"] not in duplicate]
        if features:
            limit=min(4,limit//2)
            available=max(0,limit-used)
        else:
            available=capacity(limit,used,now.minute,choices)
        news.observe_candidates(db,(item for _,item in pairs),returned)
        admitted=[]
        while choices and len(admitted)<available:
            item=choices.pop(0)
            if news.admit(db,item):
                admitted.append(item)
        result["added"]=len(admitted)
        current_ids={item["id"] for _,item in pairs}
        added_here=sum(item["id"] in current_ids for item in admitted)
        result["from_waiting"]=len(admitted)-added_here
        carry=""
        if not features:
            carry=carry_candidates(db,choices,now,bucket)
            news.set_checkpoint(db,"context_waiting",carry)
        news.set_checkpoint(db,spend_key,bucket+"|"+str(used+result["added"]))
        if features and observed:
            news.set_checkpoint(db,"major_latest",max(max(observed),news.checkpoint(db,"major_latest")))
        news.poll_receipt(db,channel,now,max(observed,default=None),len(observed),added_here,
                          incomplete=bool(capped or rejected))
        if not capped and not rejected:
            news_health.round_completed(db,channel,now,returned,len(observed),added_here,
                                        (item for item in qualified if item["id"] in current_ids))
        result.update(intake_limit=limit,waiting=len(json.loads(carry)["items"]) if carry else 0)
        result["topics"]=dict(Counter(item["category"] for item in admitted))
        news.set_checkpoint(db,"channel_at:"+channel,now.isoformat())
        news.set_checkpoint(db,"channel_cut:"+channel,"1" if capped else "")
        if not capped and not rejected:
            news.set_checkpoint(db,"channel_ok:"+channel,now.isoformat())
        news.set_checkpoint(db,"channel_receipt:"+channel,json.dumps(result,separators=(",",":")))
        if result["added"]:
            (news.STATE/"news/analyze.trigger").touch()
    return result


def primary(api,params):
    with relay_client("",timeout=16) as client:
        return client.request_primary(api,params)


if __name__=="__main__":
    with closing(news.db_open()) as db:
        now=shanghai_now()
        features=now.minute%10==9
        outcome=collect(db,now,major_news.primary if features else primary,primary_token(),ledger(),features=features)
        print(json.dumps(outcome,ensure_ascii=False),flush=True)
        if outcome.get("added"):
            news.publish_news(db)
