"""Publish dated, A-share-relevant policy documents with links to the original releases."""
import argparse
from datetime import date, timedelta
from html import unescape
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from pipeline.data_service import primary_token
from pipeline.calendar import shanghai_now
from pipeline.stock_api import FIELDS, _Failure
from relay_common import STATE, relay_client
from benchmark_comparison import publication_windows
from policy_documents import attach_progress, classify, government_link, stage_for, stated_dates
from relay_quotes import publish

OUTPUT = STATE / "quote-output/policy-watch.json"
GOV = "https://www.gov.cn/zhengce/zuixin/"
PBC = "https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html"
NDRC = "https://www.ndrc.gov.cn/xxgk/zcfb/tz/"
CSRC = "https://www.csrc.gov.cn/"
# Topic rules specify which economic mechanism readers can verify. They do not predict returns.
TOPICS = [
    ("长期资金", r"中长期资金|社保基金|养老保险基金|养老金|中央汇金|险资|保险资金|长期资金入市|基金入市"),
    ("货币与信贷", r"票据市场|同业拆借|货币政策|存款|贷款|利率|降准|准备金|逆回购|再贴现|流动性|信贷|金融稳定|外汇|人民币汇率"),
    ("资本市场制度", r"资本市场|证券|上市公司|基金管理人|公募基金|股权投资|注册制|退市|回购|分红|并购|减持|股票|债券市场|期货|不动产投资信托"),
    ("财政与需求", r"财政|专项债|税收|增值税|退税|消费|以旧换新|房地产|保障房|基础设施|扩大内需|公共投资"),
    ("产业与贸易", r"产业|电力|电网|能源|储能|天然气|石油|光伏|半导体|集成电路|人工智能|算力|数字经济|制造业|汽车|医药|医疗器械|出口|对外投资|贸易|关税|稀土|新能源|民营经济"),
]
def get_text(url):
    request = Request(url, headers={"User-Agent": "GuanlanMarketResearch/1.0", "Accept": "*/*"})
    with urlopen(request, timeout=8) as response:
        data = response.read(3_000_001)
        if len(data) > 3_000_000:
            raise ValueError("oversize response")
        return data.decode("utf-8-sig")


def make_item(title, day, url, source, *, category="", regulator=False):
    title = " ".join(BeautifulSoup(unescape(str(title or "")), "html.parser").stripped_strings)
    if not title or not government_link(url):
        return None
    try:
        day = date.fromisoformat(str(day)[:10].replace("/", "-")).isoformat()
    except ValueError:
        return None
    topic = next((name for name, pattern in TOPICS if re.search(pattern, title)), None)
    if not topic and category:
        topic = next((name for name, pattern in TOPICS if re.search(pattern, category)), None)
    if not topic and regulator:
        topic = "资本市场制度"
    if not topic:
        return None
    return classify(dict(title=title, date=day, url=url, source=source, topic=topic, stage=stage_for(title)))


def national_repository(now):
    token = primary_token()
    FIELDS["npr"] = "pubtime,title,url,puborg,ptype"
    with relay_client(token, timeout=12) as client:
        rows = client.request_primary("npr", {
            "start_date": (now.date() - timedelta(days=30)).isoformat() + " 00:00:00",
            "end_date": now.strftime("%Y-%m-%d %H:%M:%S"),
        })
    return [make_item(r["title"], r["pubtime"], r["url"], r["puborg"] or "国家政策库",
                      category=r["ptype"] or "") for r in rows]


def gov_rows():
    rows = json.loads(get_text(urljoin(GOV, "ZUIXINZHENGCE.json")))
    return [make_item(r["TITLE"], r["DOCRELPUBTIME"], urljoin(GOV, r["URL"]), "中国政府网") for r in rows]


def ndrc_rows():
    page = BeautifulSoup(get_text(NDRC), "html.parser")
    rows = []
    for li in page.select(".u-list > li"):
        a, stamp = li.find("a", recursive=False), li.find("span", recursive=False)
        if a and stamp:
            row = make_item(a.get_text(strip=True), stamp.get_text(strip=True), urljoin(NDRC, a["href"]), "国家发展改革委")
            if row:
                # The nested links are the agency's own explanations for this particular document.
                row["related"] = [{"title": child.get_text(strip=True), "url": urljoin(NDRC, child["href"])}
                                  for child in li.select("ul a[href]")[:3]
                                  if child is not a and urlsplit(urljoin(NDRC, child["href"])).hostname == "www.ndrc.gov.cn"
                                  and urljoin(NDRC, child["href"]) != row["url"]]
            rows.append(row)
    return rows


def central_bank_rows():
    page = BeautifulSoup(get_text(PBC), "html.parser")
    rows = []
    for a in page.select('a[istitle="true"][href]'):
        td = a.find_parent("td")
        stamp = td.select_one("span.hui12") if td else None
        if stamp:
            rows.append(make_item(a.get_text(strip=True), stamp.get_text(strip=True), urljoin(PBC, a["href"]), "中国人民银行"))
    return rows


def csrc_rows(known):
    page = BeautifulSoup(get_text(CSRC), "html.parser")
    rows = []
    for a in page.select('li.li-height a[href^="/csrc/c100028/c"][href$="/content.shtml"]')[:10]:
        url = urljoin(CSRC, a["href"])
        # The home page gives only month/day. Read the complete release date from the original.
        if url in known:
            rows.append(known[url])
            continue
        try:
            article = BeautifulSoup(get_text(url), "html.parser")
        except (OSError, ValueError):
            continue
        stamp = article.select_one('meta[name="PubDate"]')
        if stamp:
            rows.append(make_item(a.get_text(strip=True), stamp.get("content"), url, "中国证监会", regulator=True))
    return rows


def substantive(text, title):
    if not text or len(text) < 32 or text.endswith(("：", ":")):
        return False
    if title in text or re.match(r"^[（(].{0,75}(?:审议通过|修订|公布)", text):
        return False
    # Some portals put the title and document number together in a paragraph.
    return not re.search(r"(?:通知|规划|办法|方案)\s*[^，。；]{0,15}〔20\d{2}〕\s*\d+号[。\s]*$", text)


def annotate_documents(rows, previous, *, max_reads=10):
    """Preserve checked originals across feed refreshes, including older items.

    Fetch at most the previous scan budget. Give new headlines precedence.
    Unparseable pages do not keep later ones from being examined.
    """
    old = {r["url"]:r for r in previous.get("items", [])}
    fresh, backlog = [], []
    for i, row in enumerate(rows):
        cached = old.get(row["url"], {})
        same = all(cached.get(k) == row.get(k) for k in ("title","date","stage"))
        for key in ("excerpt","milestones","body_checked"):
            row.pop(key, None)
        if same:
            if substantive(cached.get("excerpt"), row["title"]):
                row["excerpt"] = cached["excerpt"]
            if cached.get("body_checked") is True:
                row["body_checked"] = True
                if cached.get("milestones"):
                    row["milestones"] = cached["milestones"]
                continue
        if not same and i < 10:
            fresh.append(row)
        elif i<10 or row["stage"]!="机构动态":
            backlog.append(row)
    # Rotate past unsupported layouts without growing the network budget.
    # A failed retry cannot monopolize the first page at every refresh.
    checked = previous.get("checked_at","")
    tick = int(checked[11:13]) if isinstance(checked,str) and checked[11:13].isdigit() else 0
    offset = tick*5 % max(1,len(backlog)) if len(backlog)>max_reads else 0
    queue = fresh + (backlog[offset:]+backlog[:offset])[:5]
    for row in queue[:max_reads]:
        try:
            article = BeautifulSoup(get_text(row["url"]), "html.parser")
        except (ValueError, OSError):
            continue
        nodes = article.select("#UCAP-CONTENT p, #zoom p, .detail-news p, .article_con p, .TRS_Editor p, #zoom .content")
        if not nodes:
            content = article.select_one(".article_con")
            nodes = content.find_all(["div", "span"], recursive=True) if content else []
        paragraphs = [" ".join(node.stripped_strings) for node in nodes if not node.find(["p","div"])]
        if paragraphs:
            row["body_checked"] = True
        for text in paragraphs:
            if substantive(text, row["title"]):
                row["excerpt"] = text[:130] + ("…" if len(text)>130 else "")
                break
        if milestones := stated_dates(row, paragraphs):
            row["milestones"] = milestones
    attach_progress(rows)


def add_market_context(result, history_path, today):
    # A failure here must never block a new official publication.
    try:
        history = json.loads(history_path.read_bytes())
        dates = [r["date"] for r in result["items"] if r["stage"] != "机构动态"]
        result["after_publication"] = publication_windows(history, dates, today)
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        result["after_publication"] = {}


def collect(output=OUTPUT):
    now = shanghai_now()
    previous = json.loads(output.read_text()) if output.exists() else {}
    since = (now.date() - timedelta(days=90)).isoformat()
    items = {r["url"]: r for r in previous.get("items", []) if r["date"] >= since}
    status = {}
    for name, load in [("主数据源政策库", lambda: national_repository(now)), ("中国政府网", gov_rows),
                       ("国家发展改革委", ndrc_rows), ("中国人民银行", central_bank_rows),
                       ("中国证监会", lambda: csrc_rows(items))]:
        last = (previous.get("sources") or {}).get(name, {}).get("last_success")
        try:
            rows = load()
            if not rows:
                raise ValueError("empty source")
            valid = [r for r in rows if r and since <= r["date"] <= now.date().isoformat()]
            for row in valid:
                items[row["url"]] = row
            status[name] = dict(status="ok", last_success=now.isoformat(timespec="seconds"), received=len(valid))
        except (_Failure, OSError, ValueError, KeyError, TypeError) as error:
            status[name] = dict(status="unavailable", last_success=last)
            print(name, getattr(error, "code", type(error).__name__), flush=True)
    # A government release can appear on multiple feeds. Keep one original per headline.
    unique = {}
    for r in sorted(items.values(), key=lambda row: row["date"], reverse=True):
        key = re.sub(r"\s+", "", r["title"])
        if government_link(r["url"]):
            unique.setdefault(key, classify(r))
    if not unique:
        raise RuntimeError("no verified policy records")
    result = dict(schema_version=1, source="policy_watch", items=list(unique.values()), sources=status)
    annotate_documents(result["items"], previous)
    add_market_context(result, output.with_name("benchmark-history.json"), now.date().isoformat())
    changed = result["items"] != previous.get("items")
    result["generated_at"] = now.isoformat(timespec="seconds") if changed else previous["generated_at"]
    result["checked_at"] = now.isoformat(timespec="seconds")
    publish(output, result)
    print(json.dumps({"documents":len(unique), "sources": {k:v["status"] for k,v in status.items()}}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--scheduled",action="store_true")
    args=parser.parse_args()
    now=shanghai_now()
    if args.scheduled and now.minute!=17:
        import agency_news
        agency_news.refresh(now,args.output,get_text,PBC,csrc_rows,publish)
    else:
        collect(args.output)
