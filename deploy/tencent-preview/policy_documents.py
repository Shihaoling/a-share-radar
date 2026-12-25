"""Policy metadata shared by collection, market readings and read-only research tools.

Keep dates at the precision of the source. A document's title alone never
establishes an effective date, its detailed terms or a nationwide impact.
"""
from datetime import date
from hashlib import sha256
import re
from urllib.parse import urlsplit

TOPICS = ("长期资金", "货币与信贷", "资本市场制度", "财政与需求", "产业与贸易")
STAGES = ("文件发布", "征求意见", "政策解读", "机构动态")
REGION = re.compile(r"自贸试验区|自由贸易试验区|自由贸易港|综合实验区|综合试验区|经济特区|特定地区|部分地区|示范区|试点城市|试点地区|综合保税区|粤港澳大湾区")
DRAFT = re.compile(r"征求意见|草案")
INTERPRETATION = re.compile(r"答记者问|政策解读|负责人就|图解")
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+gov\.cn")


def government_link(url):
    if not isinstance(url, str) or len(url) > 600 or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme in {"http","https"} and not parts.username and parts.password is None
                and parts.port is None and HOST.fullmatch(parts.hostname or "")
                and parts.netloc.lower() == parts.hostname):
            return url
    except ValueError:
        pass
    return None


def document_id(url):
    return "policy-" + sha256(url.encode()).hexdigest()[:24]


def stage_for(title):
    if INTERPRETATION.search(title):
        return "政策解读"
    if DRAFT.search(title):
        return "征求意见"
    if re.search(r"通知|办法|意见|方案|规定|条例|指引|批复|复函|决定|公告|规划|清单|实施细则|发布.{0,12}目录", title):
        return "文件发布"
    return "机构动态"


def classify(item):
    """Enrich old cached items as well as incoming publications."""
    title = item.get("title") or ""
    result = dict(item)
    if re.search(r"票据市场|票据再贴现|同业拆借|存款准备金", title):
        result["topic"] = "货币与信贷"
    if DRAFT.search(title) or INTERPRETATION.search(title) or item.get("stage") not in STAGES:
        result["stage"] = stage_for(title)
    if REGION.search(title):
        result["regional"] = True
    if DRAFT.search(title):
        result["draft"] = True
    return result


def public_documents(items, start, through, limit=3):
    """Select different subjects first. Keep agency events in the separate news feed."""
    rows = []
    for source in items:
        if not isinstance(source,dict) or not all(isinstance(source.get(k),str) and source[k].strip()
                                                  for k in ("date","title","source")):
            continue
        try:
            day = date.fromisoformat(source["date"])
        except ValueError:
            continue
        if not start <= day <= through or not government_link(source.get("url")):
            continue
        row = classify(source)
        if row.get("topic") not in TOPICS or row["stage"] == "机构动态":
            continue
        row["date"] = day.isoformat()
        rows.append(row)

    def priority(r):
        return (not r.get("regional"), r["topic"] in TOPICS[:3],
                r["date"], not r.get("draft"), r["stage"] == "文件发布")

    rows.sort(key=priority,reverse=True)
    seen, topics, chosen = set(), set(), []
    for distinct in (True, False):
        for r in (rows if distinct else sorted(rows, key=lambda x:x["date"], reverse=True)):
            key = re.sub(r"\s+", "", r["title"])
            if key in seen or r["url"] in seen or (distinct and r["topic"] in topics):
                continue
            seen.update((key, r["url"]))
            topics.add(r["topic"])
            doc = {"date":r["date"],"title":r["title"].strip()[:120],"source":r["source"].strip()[:90],
                   "href":r["url"],"topic":r["topic"],"stage":r["stage"]}
            for flag in ("regional","draft"):
                if r.get(flag) is True:
                    doc[flag] = True
            chosen.append(doc)
            if len(chosen) == limit:
                return chosen
    return chosen


def model_documents(items, through):
    """Pass only dated facts. The original URLs stay with the UI for inspection."""
    return [{k:item[k] for k in ("date","title","source","topic","stage","draft","regional") if k in item}
            for item in items if isinstance(item,dict) and item.get("date") and item["date"] <= through
            and item.get("stage") in STAGES[:3] and government_link(item.get("href"))][:3]


DATE_PATTERN=r"(20\d{2})年(\d{1,2})月(\d{1,2})日"
EFFECTIVE=re.compile(r"本(?:办法|通知|条例|规定|方案|细则|规则|指引|决定|意见|公告|标准|指令)自"+DATE_PATTERN+r"起(?:施行|实施|执行|生效)")
COMMENTS=re.compile(r"(?:反馈意见|征求意见|意见反馈|提交意见|公开征求意见)(?:的)?(?:截止时间|截止日期|期限)(?:为|至|是|：|:)?"+DATE_PATTERN)


def stated_dates(row,paragraphs):
    """Use an explicit self-reference. A release date is never an effective date."""
    if row.get("stage") not in ("征求意见","文件发布"):
        return []
    draft=row["stage"]=="征求意见"
    if not draft and row.get("draft"):
        return []
    regex=COMMENTS if draft else EFFECTIVE
    results={}
    for p in paragraphs:
        compact=re.sub(r"\s+","",p)
        for found in regex.finditer(compact):
            try:
                day=date(*map(int,found.groups())).isoformat()
            except ValueError:
                continue
            if draft and day<row["date"]:
                continue
            results[day]=found[0]
    if len(results)!=1:
        return []
    day,text=next(iter(results.items()))
    return [{"kind":"反馈截止" if draft else "施行日期","date":day,"wording":text}]


def same_subject(row):
    """Match named documents, not agencies/topics or a word shared by two policies."""
    title=re.sub(r"\s+","",row.get("title") or "")
    quoted=re.findall(r"《([^《》]+)》",title)
    if len(quoted)>1 or row.get("stage")=="机构动态":
        return None
    if quoted:
        subject=quoted[0]
    else:
        subject=re.sub(r"^.{2,45}?(?=关于)","",title)
        subject=re.sub(r"[（(][^（）()]{1,28}〔20\d{2}〕\d+号[）)]$","",subject)
        subject=re.sub(r"^中华人民共和国国务院令[（(]第\d+号[）)]","",subject)
    subject=re.sub(r"[（(](?:征求意见稿|草案|草案征求意见稿)[）)]$","",subject)
    return subject if len(subject)>=8 else None


def attach_progress(rows):
    groups={}
    for r in rows:
        r.pop("same_title",None)
        if government_link(r.get("url")) and (key:=same_subject(r)):
            groups.setdefault(key,[]).append(r)
    for group in groups.values():
        if len(group)<2:
            continue
        for row in group:
            row["same_title"]=[{k:other[k] for k in ("title","date","url","source","stage")}
                               for other in sorted(group,key=lambda r:r["date"]) if other["url"]!=row["url"]][:6]


def verified_milestone(row):
    """Recheck the text and date together before putting a milestone into a model packet."""
    marks = row.get("milestones")
    if not isinstance(marks,list) or len(marks)!=1 or not isinstance(marks[0],dict):
        return None
    wording = marks[0].get("wording")
    if isinstance(wording,str) and len(wording)<=64 and stated_dates(row,[wording])==marks:
        return dict(marks[0])
