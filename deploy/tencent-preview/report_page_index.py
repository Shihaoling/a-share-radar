"""Index the broker PDFs already in the catalog. Only page numbers leave private storage."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import time

from pipeline.calendar import shanghai_now, market_session
from relay_common import STATE
from relay_quotes import publish
from research_report_library import OUTPUT, MAX_EVIDENCE_PDF_BYTES, MAX_INDEXED_PAGE, pdf_text, source_pdf_url

from report_reading import TOPICS, is_contents
from report_text_search import build as build_text_index

RETRY_MINUTES = (15, 60, 240, 720, 1440)
VERSION = 1
# A new index pass may add literal references to other pages. The original
# first-match topics stay stable for bookmarked and older readers.
GUIDE_REVISION = 2
EXTRA_TOPICS = {
    "rnd": r"研发投入|研发费用|研发支出|研发管线|在研管线|临床试验",
    "overseas": r"海外业务|海外市场|海外收入|境外收入|境外业务|出海|对外授权",
    "capacity": r"产能利用率|产能扩张|新增订单|在手订单|产能规划|产能建设",
    "cash": r"经营活动产生的现金流量净额|经营性现金流|自由现金流|经营现金流",
    "returns": r"现金分红|股利支付率|股息率|分红率|分红比例",
    "rules": r"监管政策|产业政策|行业政策|政策支持|监管要求",
}
MARKERS = {key:re.compile(pattern) for key,pattern in {**TOPICS,**EXTRA_TOPICS}.items()}


def read_object(path):
    try:
        data=json.loads(path.read_bytes())
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):
        return {}


def page_directory(report, original):
    """Reject mismatched article IDs, files, page numbers and empty extractions."""
    if original.get("id")!=report["id"] or original.get("url")!=report["url"]:
        return None
    total=original.get("total_pages")
    pages=original.get("pages")
    if type(total) is not int or not 1<=total<=10000 or not isinstance(pages,list) or not pages:
        return None
    hits={key:[] for key in MARKERS}
    seen=set()
    received=set()
    for row in pages:
        if not isinstance(row,dict):
            return None
        page=row.get("page")
        if type(page) is not int or not 1<=page<=total or page in received or not isinstance(row.get("text"),str):
            return None
        received.add(page)
        text=re.sub(r"\s+","",row["text"][:9000])
        if not text:
            continue
        seen.add(page)
        # Skip tables of contents, where these words only refer to other pages.
        if is_contents(text):
            continue
        for key,pattern in MARKERS.items():
            match=pattern.search(text)
            if match:
                hits[key].append((match.start()>400,page))
    if not seen:
        return None
    topics=[{"key":k,"page":min(hits[k])[1]} for k in TOPICS if hits[k]]
    # Only allowlisted topic codes and real, bounded page numbers leave
    # the private store. Omit the primary link already visible above.
    related={}
    for key,entries in hits.items():
        pages=sorted(entries)[int(key in TOPICS):][:3]
        if pages:
            related[key]=sorted(page for _,page in pages)
    result={"schema_version":VERSION,"source":"report_page_index","id":report["id"],
            "total_pages":total,"indexed_pages":len(seen),"topics":topics}
    if related:
        result["related"]=related
    return result


def version(path):
    try:
        stat=path.stat()
        return [stat.st_ino,stat.st_size,stat.st_mtime_ns]
    except OSError:
        return None


def refresh(db,private,out,now,*,limit,seconds,fetch=pdf_text,monotonic=time.monotonic,extend=False):
    """Single low-priority reader, newest missing summaries first; failures never stall successors."""
    folder=private/"evidence"
    manifest=private/"index-ledger.json"
    old=read_object(manifest)
    saved=old.get("entries") if old.get("version")==VERSION else None
    saved=saved if isinstance(saved,dict) else {}
    entries={}
    admitted=available=waiting=attempts=invalid=page_count=partial=0
    next_retry=[]
    start=monotonic()
    upgrades=0
    rows=db.execute("SELECT id,json_extract(payload,'$.url') FROM reports "
                    "ORDER BY (summary IS NULL) DESC,day DESC,id").fetchall()
    for ident,url in rows:
        if not isinstance(ident,str) or not re.fullmatch("[a-f0-9]{24}",ident) or not url or url!=source_pdf_url(url):
            invalid+=1
            continue
        admitted+=1
        report={"id":ident,"url":url}
        path=folder/(ident+".json")
        dest=out/"guides"/(ident+".json")
        key=sha256(url.encode()).hexdigest()
        entry=saved.get(ident,{})
        if not isinstance(entry,dict) or entry.get("key")!=key:
            entry={"key":key}
        entries[ident]=entry
        stamp=version(path)
        if (stamp and entry.get("version")==stamp and entry.get("indexed",0)>0
                and entry.get("guide") and entry["guide"]==version(dest)):
            # Refresh cached guides a few at a time. An older guide stays
            # available on failure. Never fetch a PDF merely to add links.
            if (entry.get("guide_revision")!=GUIDE_REVISION and upgrades<160
                    and monotonic()-start<min(6,seconds)):
                upgrades+=1
                updated=page_directory(report,read_object(path))
                if (updated and updated["indexed_pages"]==entry["indexed"]
                        and updated["total_pages"]==entry["total"] and version(path)==stamp):
                    if updated!=read_object(dest):
                        publish(dest,updated)
                    entry.update(guide=version(dest),guide_revision=GUIDE_REVISION)
            available+=1
            page_count+=entry["indexed"]
            partial+=int(entry["indexed"]<entry["total"])
            continue
        data=page_directory(report,read_object(path)) if stamp else None
        if not data:
            # Even a failed first attempt has a receipt. A changed document
            # must never inherit the page numbers for its previous edition.
            publish(dest,{"schema_version":VERSION,"source":"report_page_index","id":ident,
                          "total_pages":None,"indexed_pages":0,"topics":[]})
        if not data and entry.get("retry",0)>now.timestamp():
            waiting+=1
            next_retry.append(entry["retry"])
            continue
        if not data and attempts<limit and monotonic()-start<seconds:
            attempts+=1
            try:
                pages,total=fetch(url,page_limit=60,char_limit=140000,max_bytes=MAX_EVIDENCE_PDF_BYTES)
                evidence={**report,"pages":pages,"total_pages":total}
                data=page_directory(report,evidence)
                if data:
                    publish(path,evidence)
            except (ValueError,TypeError,OSError,RuntimeError,OverflowError,IndexError,KeyError,AssertionError):
                data=None
            if not data:
                failures=entry.get("failures",0)+1
                delay=RETRY_MINUTES[min(failures-1,len(RETRY_MINUTES)-1)]
                retry=(now+timedelta(minutes=delay)).timestamp()
                entries[ident]={"key":key,"failures":failures,"retry":retry}
                next_retry.append(retry)
                waiting+=1
                continue
        if data:
            publish(dest,data)
            entries[ident]={"key":key,"version":version(path),"guide":version(dest),"guide_revision":GUIDE_REVISION,
                            "indexed":data["indexed_pages"],"total":data["total_pages"]}
            available+=1
            page_count+=data["indexed_pages"]
            partial+=int(data["indexed_pages"]<data["total_pages"])
    # Fill new reports first. Reuse the verified first 60 pages on long
    # reports, and never let a failed extension replace an existing index.
    extended=extension_attempts=0
    if extend:
        for ident,url in rows:
            if attempts>=limit or monotonic()-start>=seconds or extension_attempts>=6:
                break
            entry=entries.get(ident)
            if not entry or entry.get("total",0)<=60 or entry.get("indexed",0)>=entry["total"]:
                continue
            if entry.get("tail_checked") or entry.get("tail_retry",0)>now.timestamp():
                continue
            path=folder/(ident+".json")
            dest=out/"guides"/(ident+".json")
            original=read_object(path)
            pages=original.get("pages") or []
            if not pages or original.get("url")!=url or original.get("id")!=ident:
                continue
            last=pages[-1].get("page")
            if type(last) is not int or not 1<=last<=60:
                continue
            attempts+=1
            extension_attempts+=1
            # Write a retry receipt before the expensive read. A pathological
            # file cannot monopolize every worker run even if it times out.
            entry["tail_retry"]=(now+timedelta(hours=6)).timestamp()
            publish(manifest,{"version":VERSION,"entries":entries})
            try:
                tail,total=fetch(url,first_page=last,page_limit=min(entry["total"],MAX_INDEXED_PAGE),
                                 char_limit=280000,max_bytes=MAX_EVIDENCE_PDF_BYTES)
                # Re-read the boundary page to detect a replacement under the same URL.
                if (total!=entry["total"] or len(tail)<2 or tail[0]["page"]!=last or
                        not tail[0]["text"].startswith(pages[-1]["text"]) or any(row["page"]<=last for row in tail[1:])):
                    continue
                updated={**original,"pages":[*pages[:-1],*tail]}
                data=page_directory({"id":ident,"url":url},updated)
                if not data or data["indexed_pages"]<=entry["indexed"] or version(path)!=entry["version"]:
                    continue
                publish(path,updated)
                publish(dest,data)
            except (ValueError,TypeError,OSError,RuntimeError,OverflowError,IndexError,KeyError,AssertionError):
                continue
            page_count+=data["indexed_pages"]-entry["indexed"]
            partial-=int(data["indexed_pages"]==total)
            entry.update(version=version(path),guide=version(dest),indexed=data["indexed_pages"],tail_checked=True,guide_revision=GUIDE_REVISION)
            entry.pop("tail_retry",None)
            extended+=1
    publish(manifest,{"version":VERSION,"entries":entries})
    status={"checked_at":now.isoformat(timespec="seconds"),"reports":len(rows),"eligible":admitted,
            "indexed":available,"incomplete":partial,"pages":page_count,"deferred":waiting,"invalid":invalid,
            "remaining":admitted-available,"attempted":attempts,"extended":extended,
            "state":"invalid" if invalid and not admitted else "ready" if available==admitted
                    else "waiting" if available+waiting==admitted else "partial"}
    if next_retry:
        status["retry_at"]=datetime.fromtimestamp(min(next_retry),now.tzinfo).isoformat(timespec="seconds")
    publish(private/"index-status.json",status)
    return status


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--guides-only",action="store_true",help="Use existing private text without fetching PDFs")
    args=parser.parse_args()
    private=STATE/"research-reports"
    path=private/"reports.sqlite3"
    if not path.is_file():
        return
    now=shanghai_now()
    active=market_session(now)['phase'] in {"opening_auction","auction_complete","morning","afternoon","closing_auction"}
    with (private/"page-index.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            result=refresh(db,private,OUTPUT,now,limit=0 if args.guides_only else (4 if active else 18),
                           seconds=22 if active else 88,extend=not active and not args.guides_only)
            records=db.execute("SELECT id,day,json_extract(payload,'$.url') FROM reports ORDER BY day DESC,id").fetchall()
        # Reuse the validated page ledger. Indexing never needs an additional vendor request.
        try:
            result["body_search"]=build_text_index(private,records,read_object(private/"index-ledger.json")["entries"],
                                                    seconds=5 if active else 28)
        except (OSError,sqlite3.Error,KeyError,ValueError) as exc:
            result["body_search"]={"error":type(exc).__name__}
        publish(private/"index-status.json",result)
        print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=="__main__":
    main()
