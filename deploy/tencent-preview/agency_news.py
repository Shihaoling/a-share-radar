"""Dated releases and attributed news. Never treat a publisher mention as authorship."""
from datetime import date, datetime, timedelta
from html import unescape
import re
from urllib.parse import urljoin, urlsplit

from policy_documents import government_link, stage_for

SASAC, NFRA, CSRC, PBC = AGENCIES = ("国务院国资委","国家金融监督管理总局","中国证监会","中国人民银行")
SHORT = dict(zip(AGENCIES,("国务院国资委","金融监管总局","证监会","央行")))
ALIASES = {SASAC: ("国务院国资委","国务院国有资产监督管理委员会","国资委"),
           NFRA: ("国家金融监督管理总局","金融监管总局","国家金融监管总局"),
           CSRC: ("中国证监会","中国证券监督管理委员会","证监会"),
           PBC: ("中国人民银行","人民银行","央行")}
# Limit broad synonyms to user queries. Local SASACs, Hong Kong SFC and foreign central banks
# do not qualify just because their names end with the same characters.
DOMAINS = {"sasac.gov.cn":SASAC, "nfra.gov.cn":NFRA, "csrc.gov.cn":CSRC, "pbc.gov.cn":PBC}
NEWS_ID = re.compile(r"(?:channel|stock-api)-news-[a-f0-9]{24}")
ACTION = re.compile(r"^(?:(?:有关)?(?:负责人|新闻发言人|行长|副行长|主席|副主席|司长|主任|办公厅)|近日|今日|决定|将于?|已|等\d*部门|联合|会同|等|[\s，、]){0,5}"
                    r"(?:[：:]|发布|公告|公布|披露|印发|出台|召开|举行|会议|要求|表示|回应|答|就|部署|开展|施行|实施|征求|修订|通报|核准|批复|发文|明确|拟|强调|决定|下调|上调|降准|加大|逆回购|净投放|公开市场|买断式|加量|操作|开展|暂停|调整|数据|指出|研究|支持|发声|在|对|将)")
BLOCK = re.compile(r"传闻|网传|据传|澄清.*不实|假冒|辟谣|小作文|未获证实|有望|或将|市场猜测|预计.*(?:央行|证监会|金融监管总局)")
SASAC_LIST = "http://www.sasac.gov.cn/n2588025/n2643314/index.html"
OMO = "https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/index.html"
NFRA_LIST = "https://www.nfra.gov.cn/cbircweb/static/itemDoc/{}/getDocListByItemid_18_1_PUBLISHDATE"


def clean(s):
    return re.sub(r"\s+"," ",unescape(re.sub("<[^>]*>","",s))).strip() if isinstance(s,str) else ""


def agencies(text):
    return [a for a in AGENCIES if any(n in text for n in ALIASES[a])] if isinstance(text,str) else []


def attributed(title):
    """Only report clear statements or releases, not guesses or local offices."""
    if not isinstance(title,str) or BLOCK.search(title):
        return []
    value=re.sub(r"^(?:【[^】]{1,12}】|快讯[：:]|财联社\d+月\d+日电[，,]?)","",title.strip()).strip("【 ")
    found=[]
    for a,names in ALIASES.items():
        for name in names:
            match=re.search(r"(?:^|[，。；、\s]|据|来自|获悉[，,]|和|与|会同|联合|以及)"+name,value)
            if not match or a==SASAC and name=="国资委":
                continue
            tail=value[match.end():]
            if re.match(r"^(?:[\u4e00-\u9fa5]{2,6}(?:监管局|分行|分局)|香港分行|地方)",tail):
                continue
            if ACTION.search(tail):
                found.append(a)
                break
    return found


def dated(raw):
    try:
        return date.fromisoformat(raw[:10]).isoformat() if isinstance(raw,str) else None
    except ValueError:
        return None


def release(row):
    if not isinstance(row,dict) or not government_link(row.get("url")):
        return
    url=row["url"]
    host=urlsplit(url).hostname
    source=clean(row.get("source"))
    authors=[]
    for domain,a in DOMAINS.items():
        if host in (domain,"www."+domain,"wap."+domain):
            if a==SASAC and not re.fullmatch(r"/n\d+/n\d+/c\d+/content\.html",urlsplit(url).path):
                return
            authors=[a]
    # A joint release at the central policy repository must explicitly list its issuing offices.
    if not authors and host in ("www.gov.cn","gov.cn","www.ndrc.gov.cn","www.mof.gov.cn"):
        authors=[a for a in agencies(source) if any(n in re.split(r"[\s、,，;；]+",source)
                 for n in ALIASES[a] if n!="国资委")]
    title=clean(row.get("title"))
    # Some SASAC list pages append the first full clause of a headline a second time.
    if authors==[SASAC]:
        duplicate=re.search(r" (.{10,32}?) .+\1$",title)
        if duplicate:
            title=title[:-len(duplicate[1])].rstrip()
    day=dated(row.get("date"))
    if not authors or not day or not 4<=len(title)<=250 or title.endswith(("...","…")):
        return
    return dict(agencies=authors,title=title,date=day,source=authors[0] if len(authors)==1 and
                host not in ("www.gov.cn","gov.cn","www.ndrc.gov.cn","www.mof.gov.cn") else source,
                kind="original",url=url,stage=stage_for(title))


def sasac_rows(html):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,"html.parser")
    for li in soup.select("li"):
        a,stamp=li.select_one("a[href]"),li.find("span")
        if a is None or not stamp:
            continue
        path=urlsplit(urljoin(SASAC_LIST,a["href"]))
        if path.netloc!="www.sasac.gov.cn" or not re.fullmatch(r"/n2588025/n2643314/c\d+/content\.html",path.path):
            continue
        # Construct the final article URL from a fixed origin and a numeric document ID only.
        yield dict(source=SASAC,title=a.get("title") or a.get_text(strip=True),
                   date=stamp.get_text(strip=True).strip("[] "),url="http://www.sasac.gov.cn"+path.path)


def nfra_rows(text,section):
    import json
    data=json.loads(text)
    if data.get("rptCode")!=200 or not isinstance(data.get("data"),dict) or section not in ("915","928","917"):
        raise ValueError("unavailable news")
    for row in data["data"]["rows"]:
        doc=str(row.get("docId",""))
        if not re.fullmatch(r"\d{4,12}",doc) or row.get("isDownload") or row.get("titleLink"):
            continue
        yield dict(source=NFRA,title=row.get("docSubtitle"),date=row.get("publishDate"),
                   url=f"https://www.nfra.gov.cn/cn/view/pages/ItemDetail.html?docId={doc}&itemId={section}")


def pbc_rows(html,address):
    from bs4 import BeautifulSoup
    for a in BeautifulSoup(html,"html.parser").select('a[istitle="true"][href]'):
        cell=a.find_parent("td")
        stamp=cell.select_one("span.hui12") if cell else None
        if stamp:
            yield dict(source=PBC,title=a.get("title") or a.get_text(strip=True),date=stamp.get_text(strip=True),
                       url=urljoin(address,a["href"]))


def media(row,now):
    if not isinstance(row,dict) or row.get("credibility") not in ("media","reliable","official"):
        return
    rating=row.get("llm_analysis")
    if isinstance(rating,dict) and rating.get("fact_status") in ("rumor","disputed","false","unverified"):
        return
    title,source=clean(row.get("title")),clean(row.get("source"))
    if not source or not 5<=len(title)<=230 or not NEWS_ID.fullmatch(str(row.get("id",""))):
        return
    names=attributed(title)
    if not names:
        return
    try:
        stamp=datetime.fromisoformat(row["published_at"])
        if not stamp.tzinfo or not 0<=(now-stamp).total_seconds()<72*3600:
            return
    except (KeyError,ValueError,TypeError,OverflowError):
        return
    return dict(agencies=names,title=title,source=source[:64],kind="report",id=row["id"],
                date=stamp.astimezone(now.tzinfo).date().isoformat(),published_at=stamp.astimezone(now.tzinfo).isoformat())


def signature(r):
    title=re.sub(r"[^\w]","",r["title"])
    return re.sub(r"^(?:中国人民银行|央行|国家金融监督管理总局|金融监管总局|中国证监会|证监会|国务院国资委)(?:公布|发布)?","",title) or title


def ranked(rows,today,limit=12,targets=AGENCIES):
    """One per authority before filling the rest. Sort the chosen set by disclosure date."""
    seen=set()
    keep=[]
    rest=[]
    for r in sorted(rows,key=lambda x:(x["date"],x["kind"]=="original",x.get("published_at","")),reverse=True):
        if r["date"]>today:
            continue
        if seen.issuperset(set(r["agencies"]).intersection(targets)):
            rest.append(r)
        else:
            seen.update(r["agencies"])
            keep.append(r)
    return sorted((keep+rest)[:limit],key=lambda r:r["date"],reverse=True)


def project(originals,news,now):
    """Government URLs win. Media must still be present in the corrected live newsroom."""
    today=now.date()
    start=(today-timedelta(days=2)).isoformat()
    once={}
    for raw in originals:
        row=release(raw)
        if row and start<=row["date"]<=today.isoformat():
            once.setdefault(row["url"],row)
    rows=sorted(once.values(),key=lambda r:r["date"],reverse=True)
    seen={(r["date"],signature(r)) for r in rows}
    handled=set()
    for raw in news:
        if not isinstance(raw,dict) or not isinstance(raw.get("id"),str) or raw["id"] in handled:
            continue
        handled.add(raw["id"])
        r=media(raw,now)
        if not r or r["date"]<start or (r["date"],signature(r)) in seen:
            continue
        if PBC in r["agencies"] and "逆回购" in r["title"] and any(
                x["date"]==r["date"] and x["kind"]=="original" and PBC in x["agencies"]
                and "公开市场业务交易公告" in x["title"] for x in rows):
            continue
        seen.add((r["date"],signature(r)))
        rows.append(r)
    return ranked(rows,today.isoformat())


def additional_releases(library,featured,now):
    """Complement the three-day rotation with dated originals from this week.
    Keep the reader projection bounded and free of internal source metadata.
    """
    today=now.date()
    start=(today-timedelta(days=6)).isoformat()
    seen={(r["date"],signature(r)) for r in featured}
    links={r.get("url") for r in featured}
    more=[]
    for item in library:
        row=release(item)
        if not row or not start<=row["date"]<=today.isoformat() or row["url"] in links:
            continue
        key=row["date"],signature(row)
        if key not in seen:
            seen.add(key)
            links.add(row["url"])
            more.append({k:row[k] for k in ("title","source","agencies","date","url","kind")})
    return ranked(more,today.isoformat(),20)


def fetch_offices(now,known,fetch,bank_address,csrc_read):
    """No relay or model call. Retain good releases independently on partial outages."""
    from concurrent.futures import ThreadPoolExecutor
    from http.client import HTTPException
    jobs=[(SASAC,lambda:sasac_rows(fetch(SASAC_LIST))),
          (NFRA,lambda:nfra_rows(fetch(NFRA_LIST.format("915")),"915")),
          (CSRC,lambda:csrc_read(known)),
          (PBC,lambda:pbc_rows(fetch(bank_address),bank_address)),
          (PBC,lambda:pbc_rows(fetch(OMO),OMO))]
    if now.minute<10:
        for channel in ("917","928"):
            jobs.append((NFRA,lambda section=channel:nfra_rows(fetch(NFRA_LIST.format(section)),section)))
    def process(job):
        name,read=job
        try:
            rows=[row for r in read() if (row:=release(r)) and name in row["agencies"]
                  and row["date"]<=now.date().isoformat()]
            return name,rows
        except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,HTTPException) as error:
            print("agency",name,type(error).__name__,flush=True)
            return name,[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(process,jobs))


def refresh(now,output,fetch,bank_address,csrc_read,write):
    from research_valuation import read_packet
    public=output.with_name("agency-news.json")
    archive=output.parent.parent/"relay/agency-library.json"
    old=read_packet(archive)
    snapshot=read_packet(output)
    desk=read_packet(output.parent.parent/"request-usage/public-news.json")
    start=(now.date()-timedelta(days=90)).isoformat()
    stamp=now.isoformat(timespec="seconds")
    known={}
    for r in [*old.get("items",[]),*snapshot.get("items",[])]:
        if (row:=release(r)) and start<=row["date"]<=stamp[:10]:
            known[row["url"]]=row
    stats={}
    for name,rows in fetch_offices(now,known,fetch,bank_address,csrc_read):
        stat=stats.setdefault(name,dict(confirmed=0,pages=0,available=0,
                                      last_success=old.get("sources",{}).get(name,{}).get("last_success")))
        stat["pages"]+=1
        if rows:
            stat["available"]+=1
            stat.update(last_success=stamp,confirmed=stat["confirmed"]+len(rows))
            known.update((r["url"],r) for r in rows if start<=r["date"])
    uniq={}
    for row in sorted(known.values(),key=lambda r:r["date"],reverse=True):
        uniq.setdefault((row["date"],signature(row)),row)
    library=list(uniq.values())[:500]
    if library:
        write(archive,dict(checked_at=stamp,sources=stats,items=library))
    rows=project(library,[*desk.get("articles",[]),*desk.get("recent_articles",[])],now)
    previous=read_packet(public)
    more=additional_releases(library,rows,now)
    if (previous.get("items")!=rows or previous.get("more")!=more or
            previous.get("generated_at","")[:10]!=stamp[:10]):
        write(public,dict(schema_version=1,source="agency_news",generated_at=stamp,items=rows,more=more))
    print("agency public",len(rows),"library",len(library),{k:v["confirmed"] for k,v in stats.items()},flush=True)
    return rows


def library(store):
    """Return permitted originals, independently of the freshness of the small home strip."""
    if not hasattr(store,"state") or not hasattr(store,"load"):
        return []
    raw=store.load(store.state/"relay","agency-library.json")
    today=store.now.date()
    start=(today-timedelta(days=90)).isoformat()
    return [row for item in raw.get("items",[]) if (row:=release(item)) and start<=row["date"]<=today.isoformat()]


def policy_rows(store,items):
    """Keep fuller existing policy excerpts, then add current priority offices."""
    seen=set()
    for row in [*items,*library(store)]:
        if not isinstance(row,dict) or not isinstance(row.get("title"),str):
            continue
        key=dated(row.get("date")),signature(row)
        if key not in seen:
            seen.add(key)
            yield row


def bulletin_request(question):
    """Only route plain list requests. Preserve the full question for analysis or verification."""
    q=re.sub(r"[\s，、。？！!?,]+","",question)
    targeted=agencies(q)
    all_four=re.search("四(?:个|家|大)?(?:部门|部委|监管机构)|监管要闻|重点监管|监管快讯",q)
    if not (targeted or all_four) or len(q)>88:
        return
    rest=re.sub(r"四(?:个|家|大)?(?:部门|部委|监管机构)|监管要闻|重点监管|监管快讯","",q)
    for name in sorted((n for v in ALIASES.values() for n in v),key=len,reverse=True):
        rest=rest.replace(name,"")
    if re.sub(r"帮我|请|带我|看(?:看|一下|下)?|最近|今天|今日|昨天|昨日|最新|近期|现在|刚刚|目前|发布|"
              r"有(?:没有|哪些|什么)|消息|资讯|新闻|动态|监管|政策|重要|公告|咨询|原文|快讯|重点|汇总|梳理|"
              r"更新|报道|关注|介绍|列出|给我|一下|这几天|近(?:7|七)天|近一周|官方|的新|[有发和跟及与新了吗呢呀条把的]","",rest):
        return
    if any(w in q for w in ("昨天","昨日")) and any(w in q for w in ("今天","今日")):
        return
    return q,list(AGENCIES) if all_four else targeted


def bulletin(store,question):
    if request:=bulletin_request(question):
        return publications(store,request)


def publications(store,request):
    from research_assistant_skills import source_items
    from policy_documents import document_id
    q,names=request
    today=store.now.date()
    day=(today-timedelta(days=1)).isoformat() if re.search("昨天|昨日",q) else (
         today.isoformat() if re.search("今日|今天",q) else None)
    start=day or (today-timedelta(days=6)).isoformat()
    rows=library(store)
    if not rows:
        return
    if not any(term in q for term in ("原文","公告","官方")):
        for r in store.load(store.out,"agency-news.json").get("items",[]):
            if isinstance(r,dict) and r.get("kind")=="report" and (m:=media(dict(r,credibility="media"),store.now)):
                rows.append(m)
    unique={}
    for row in rows:
        if start<=row["date"]<=(day or today.isoformat()) and set(names).intersection(row["agencies"]):
            unique.setdefault((row["date"],signature(row)),row)
    matches=list(unique.values())
    picks=ranked(matches,today.isoformat(),5 if len(names)>1 else 4,names)
    used,items,parts=[],[],[]
    scope=day if day else "近 7 天"
    if picks:
        label="、".join(SHORT[n] for n in names) if len(names)<4 else "四部门"
        count=f"，列出其中 {len(picks)} 条" if len(matches)>len(picks) else ""
        parts.append(f"{scope}站内收录{label}动态 {len(matches)} 条{count}。")
    for row in picks:
        title,when=row["title"],row["date"]
        who="、".join(SHORT[a] for a in row["agencies"])
        if row["kind"]=="original":
            ident=document_id(row["url"])
            item=source_items("policy",dict(publications=[dict(row,id=ident)]),{ident:row["url"]})[0]
            label=who+" 原文"
        else:
            item=source_items("news",dict(articles=[row]))[0]
            label=who+" "+row["source"]+"转述"
        i=len(used)+1
        parts.append(f"{when[5:]} **{label}**\n{title} [{i}]")
        used.append(dict(ref=i,label=label,date=when,count=1,href=item["href"]))
        items.append(item)
    missing=[SHORT[n] for n in names if not any(n in r["agencies"] for r in matches)]
    if missing:
        parts.append(scope+"的站内记录中，暂未查到"+"、".join(missing)+"的相应发布。")
    return "\n\n".join(parts),used,items
