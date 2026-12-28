"""Rank new source material before editorial selection. Never infer market impact here."""
import re


AUTHORITY = re.compile(
    r"人民银行|中国央行|(?<![日欧英国美加澳俄挪韩瑞法巴泰印德纽新联])央行|国务院|国常会|政治局会议|"
    r"中央经济工作会议|全国人大|证监会|金融监管总局|国家外汇管理局|外汇局|财政部|商务部|"
    r"国家发展改革委|发改委|交易所|上交所|深交所|北交所|港交所|中央汇金|国家统计局")
POLICY = re.compile(
    r"降准|降息|再贷款|逆回购|关税|管制|印花税|交易规则|融资融券|限售|双创债|特别国债|"
    r"印发|实施方案|征求意见|正式施行|政策利率|存款准备金|管理办法|政策新规|监管新规|资本市场|行业标准")
GLOBAL = re.compile(
    r"美联储|联邦储备|鲍威尔|美国商务部|美国政府|白宫|中美|欧洲央行|日本央行|"
    r"石油输出国组织|OPEC|欧佩克|霍尔木兹|俄乌|中东|伊朗|以色列|美国贸易代表|欧盟",re.I)
EVENT = re.compile(
    r"加息|降息|利率|决议|非农|通胀|关税|管制|制裁|停火|开战|协议|禁令|谈判|撤销|禁售|"
    r"原油|油价|减产|封锁|供应链|财政刺激|贸易战|提高.{0,6}税|降税|债务上限")
TECH = re.compile(r"黄仁勋|英伟达|NVIDIA|台积电|ASML|阿斯麦|OpenAI|DeepSeek",re.I)
CORRECTION = re.compile(
    r"更正|修正|澄清|辟谣|不实|否认|未获|推迟|暂缓|撤销|取消|此前.{0,12}有误|最终核实|修订值")
OUTLOOK = re.compile(r"或将|有望|前瞻|可能会|市场猜测|下周关注|机构预计|传闻|据传|展望|持仓披露")


# A broker's trading note may cite several prior official releases. Those
# mentions are context, not another rate decision or statistical release.
MARKET_NOTE = re.compile(
    r"^[【（(]?[A-Za-z0-9\u3400-\u9fff·]{2,14}期货(?:[：:丨|】）)]|.{0,8}(?:早报|晨报|周报|日报|收评|策略))|"
    r"(?:期市|期货|大宗商品|黑色系|有色金属)(?:早报|晨报|周报|日报|夜盘点评|收盘点评)|"
    r"(?:本周|今日|每日)(?:期货|商品|大宗)(?:策略|观点|研判)")


def market_note(title):
    return bool(MARKET_NOTE.search(title.strip()) and not CORRECTION.search(title))


def urgent(item):
    """Fast lane for high-impact releases and corrections, never speculative outlooks."""
    title=item.get("title") or ""
    if item.get("source_id") == "stock_api:major_news" and market_note(title):
        return False
    if OUTLOOK.search(title) and not CORRECTION.search(title):
        return False
    text=title+" "+(item.get("full_text") or item.get("summary") or "")[:360]
    return bool((AUTHORITY.search(text) and POLICY.search(text)) or
                (GLOBAL.search(text) and EVENT.search(text)) or
                (TECH.search(text) and re.search(r"管制|禁售|停产|断供|出口|辞任|CEO|首席执行官|换帅",text,re.I)) or
                re.search(r"(?:中国|美国|欧元区).{0,16}(?:非农|通胀|CPI|PPI|PMI|GDP|PCE).{0,16}(?:公布|录得|%|％|修订值)",text,re.I) or
                (CORRECTION.search(title) and (AUTHORITY.search(text) or GLOBAL.search(text) or TECH.search(text))))
