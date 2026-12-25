"""Private retry sizes and reusable source excerpts for the public disclosure collector."""
from collections import deque
from contextlib import closing
from hashlib import sha256
import re
import sqlite3

MAX_EXCERPT = 1750
IMPORTANT = re.compile(r"业绩(?:预告|快报)|盈利预测|利润分配|权益分派|现金分红|回购|增持|减持|"
                       r"股份转让|控制权|停牌|复牌|合并|并购|收购|重组|重大诉讼|立案|处罚|"
                       r"退市|重大风险|终止上市|债务逾期|中标|重大合同|资产出售|权益变动|重大事项")
PROCEDURAL = re.compile(r"法律意见|核查意见|专项说明|核查报告|独立财务顾问|议事规则|管理制度|条款对照|"
                        r"会议资料|股东会通知|董事会决议|监事会决议|独立董事意见|更正前后")
EXCERPTS = """CREATE TABLE IF NOT EXISTS disclosure_excerpts(
    id TEXT PRIMARY KEY,day TEXT NOT NULL,fingerprint TEXT NOT NULL,body TEXT NOT NULL,after REAL NOT NULL
) WITHOUT ROWID"""


class Excerpt(str):
    """Ordinary excerpt text with offsets for the pages actually extracted."""
    def __new__(cls,text,offsets):
        source=super().__new__(cls,text)
        source.offsets=tuple((n,at) for n,at in offsets if at<len(text))
        return source


def fingerprint(row):
    return sha256("\n".join(str(row.get(k) or "") for k in ("id","date","code","name","title","url")).encode()).hexdigest()


def setup(db,day_start):
    with db:
        db.execute(EXCERPTS)
        db.execute("""CREATE TABLE IF NOT EXISTS disclosure_pages(
            id TEXT NOT NULL,fingerprint TEXT NOT NULL,page INTEGER NOT NULL,start INTEGER NOT NULL,
            PRIMARY KEY(id,page)) WITHOUT ROWID""")
        db.execute("""CREATE TABLE IF NOT EXISTS disclosure_split(
            id TEXT PRIMARY KEY,day TEXT NOT NULL,chunk TEXT NOT NULL,ordered REAL NOT NULL
        ) WITHOUT ROWID""")
        db.execute("CREATE TABLE IF NOT EXISTS disclosure_turn (slot INTEGER PRIMARY KEY, n INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS disclosure_publish (day TEXT PRIMARY KEY) WITHOUT ROWID")
        db.execute("""CREATE TABLE IF NOT EXISTS disclosure_revisions (
            id TEXT NOT NULL,fingerprint TEXT NOT NULL,day TEXT NOT NULL,result TEXT NOT NULL,
            replaced_at REAL NOT NULL,PRIMARY KEY(id,fingerprint)) WITHOUT ROWID""")
        db.execute("""CREATE TABLE IF NOT EXISTS disclosure_validation (
            id TEXT PRIMARY KEY,day TEXT NOT NULL,digest TEXT NOT NULL,chars INTEGER NOT NULL,
            reason TEXT NOT NULL,tries INTEGER NOT NULL
        ) WITHOUT ROWID""")
        db.execute("""CREATE TABLE IF NOT EXISTS disclosure_validation_daily (
            day TEXT NOT NULL,reason TEXT NOT NULL,items INTEGER NOT NULL,
            PRIMARY KEY(day,reason)) WITHOUT ROWID""")
        db.execute("DELETE FROM disclosure_validation WHERE day<?",(day_start,))
        db.execute("DELETE FROM disclosure_validation_daily WHERE day<date(?,'-35 days')",(day_start,))
        db.execute("DELETE FROM disclosure_split WHERE day<?",(day_start,))
        db.execute("DELETE FROM disclosure_excerpts WHERE day<?",(day_start,))
        db.execute("DELETE FROM disclosure_pages WHERE id NOT IN(SELECT id FROM disclosure_excerpts)")


def page_numbers(db,row,chars):
    return [page for page, in db.execute("""SELECT page FROM disclosure_pages
            WHERE id=? AND fingerprint=? AND start>=0 AND start<? AND page BETWEEN 1 AND 8 ORDER BY page""",
            (row["id"],fingerprint(row),chars))]


def cached(db, row, stamp):
    data=db.execute("SELECT fingerprint,body,after FROM disclosure_excerpts WHERE id=? AND day=?",
                    (row["id"],row["date"])).fetchone()
    if data and data[0]==fingerprint(row) and (data[1] or data[2]>stamp):
        return data[1]
    return None


def published_excerpt(state,row):
    """Read-only, exact publication match. Never follow a URL from a chat request."""
    path=state/"news"/"announcement-analysis.sqlite3"
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.04)) as db:
            return (cached(db,row,float("inf")) or "")[:MAX_EXCERPT]
    except (sqlite3.Error,ValueError):
        return ""


def prepare(db,batch,reader,workers,stamp,*,refresh=()):
    by_id={r["id"]:cached(db,r,stamp) for r in batch}
    needed=[r for r in batch if by_id[r["id"]] is None or r["id"] in refresh and db.execute(
        "SELECT 1 FROM disclosure_excerpts WHERE id=? AND after<=?",(r["id"],stamp)).fetchone()]
    pending=[]
    pages=[]
    def safely(url):
        try:
            return reader(url)
        except Exception:
            # One damaged file cannot cancel every other document in this batch.
            return ""
    for r,text in zip(needed,workers.map(safely,(r["url"] for r in needed))):
        excerpt=text[:MAX_EXCERPT] if isinstance(text,str) else ""
        if not excerpt and by_id[r["id"]]:
            # Never discard readable evidence or page offsets on a failed probe.
            continue
        by_id[r["id"]]=excerpt
        version=fingerprint(r)
        pending.append((r["id"],r["date"],version,excerpt,stamp+1800))
        if isinstance(text,Excerpt):
            pages.extend((r["id"],version,n,at) for n,at in text.offsets if at<len(excerpt))
    if pending:
        with db:
            db.executemany("INSERT OR REPLACE INTO disclosure_excerpts VALUES(?,?,?,?,?)",pending)
            db.executemany("DELETE FROM disclosure_pages WHERE id=?",[(r[0],) for r in pending])
            db.executemany("INSERT INTO disclosure_pages VALUES(?,?,?,?)",pages)
    return [{**{k:r[k] for k in ("id","title","code","name","date")},"text":by_id[r["id"]]} for r in batch]


def record_split(db,batch,middle,stamp,*,usage=None):
    """Even a one-request timer must be able to resume the two halves after restart."""
    from document_queue import finish
    with db:
        for i,part in enumerate((batch[:middle],batch[middle:])):
            group=sha256("|".join(r["id"] for r in part).encode()).hexdigest()
            db.executemany("INSERT OR REPLACE INTO disclosure_split VALUES(?,?,?,?)",
                           [(r["id"],r["date"],group,stamp+i*.001) for r in part])
        advance(db)
        finish(db,stamp,{r["id"]:(False,0,False,False) for r in batch},usage=usage)


def advance(db):
    db.execute("""INSERT INTO disclosure_turn VALUES(1,1)
        ON CONFLICT(slot) DO UPDATE SET n=(n+1)%4""")


def important(row):
    title=row["title"]
    return bool(IMPORTANT.search(title) and not PROCEDURAL.search(title))


def older_work(db,stamp):
    """Publication day is only a tie-breaker once a real wait is known."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='document_tasks'").fetchone():
        return {}
    # The initial inventory predates observation. Its first observation
    # establishes a lower bound for scheduling, never a claimed receipt time.
    return {ident:(since,material) for ident,since,material in db.execute("""
        SELECT t.id,coalesce(t.entered,s.first_at),t.important
        FROM document_tasks t JOIN document_state s ON s.id=1
        WHERE t.pending=1 AND t.blocked=0 AND t.due<=? AND coalesce(t.entered,s.first_at)<=?""",
        (stamp,stamp-1200))}


def has_work(db,candidates,stamp):
    """Refresh the runnable signal after a batch, including title upgrades.

    A partial source page may leave older tracked tasks outside this worker's
    usable input. Never advertise them as runnable just because they are due.
    """
    available={row["id"] for row in candidates}
    rows=db.execute("""SELECT d.id FROM document_tasks d LEFT JOIN analysis a ON a.id=d.id
                       WHERE (d.pending=1 AND d.blocked=0 AND d.due<=?)
                          OR (a.basis='title' AND a.retry_at<=? AND (a.attempts<3 OR
                              EXISTS(SELECT 1 FROM disclosure_validation v WHERE v.id=d.id)))""",(stamp,stamp))
    return any(ident in available for ident, in rows)


def batches(db,candidates,ledger,stamp,limit,size,*,interest=None):
    """Alternate material disclosures, source order, and already due retries."""
    cursor=db.execute("SELECT n FROM disclosure_turn WHERE slot=1").fetchone()
    pos=cursor[0] if cursor else 0
    cuts=dict(db.execute("SELECT id,chunk FROM disclosure_split ORDER BY ordered,id"))
    by_id={r["id"]:r for r in candidates}
    candidates=list(by_id.values())
    split={}
    for ident,chunk in cuts.items():
        if ident in by_id and (ident not in ledger or ledger[ident][2]<=stamp):
            split.setdefault(chunk,[]).append(by_id[ident])
    halves=deque(split.values())
    checks=dict(db.execute("SELECT id,tries FROM disclosure_validation"))
    fresh=[row for row in candidates if row["id"] not in cuts and row["id"] not in ledger]
    retries=[row for row in candidates if row["id"] not in cuts and row["id"] in ledger
             and ledger[row["id"]][2]<=stamp and (ledger[row["id"]][0] is None or
                 ledger[row["id"]][0]=="title" and (ledger[row["id"]][1]<3 or row["id"] in checks))]
    retries.sort(key=lambda row:(checks.get(row["id"],0)>=2,
                                 ledger[row["id"]][0] is not None,ledger[row["id"]][2]))
    older=older_work(db,stamp) if fresh and size>=4 else {}
    output=[]
    for _ in range(limit):
        # Progress even while the newest feed is busy. A split is local to its
        # original set of IDs and cannot grow back into an unrelated full batch.
        # With all three lanes active a four-turn cycle still gives one
        # fresh batch, two saved splits and a due retry their own turns.
        if halves and (pos!=0 or not fresh) and (pos!=3 or not (fresh or retries)):
            batch=halves.popleft()
        elif retries and (pos==3 or not fresh):
            cutoff=size
            if any(ledger[r["id"]][1]>=2 for r in retries[:size]):
                cutoff=max(1,size//2)
            # Correct only the affected disclosure in its normal retry turn.
            # Never move a correction into the fresh or split allocation.
            for i,row in enumerate(retries[:cutoff]):
                if row["id"] in checks:
                    cutoff=max(1,i)
                    break
            batch,retries=retries[:cutoff],retries[cutoff:]
        elif fresh:
            batch=[]
            if interest and size>=4:
                # One slot for current readers and favorites, never an entire batch.
                preferred=min(fresh,key=interest.rank)
                if interest.rank(preferred)<3:
                    batch.append(preferred)
            if pos in (0,2):
                seen={row["code"] for row in batch}
                for row in fresh:
                    # Source order still favors today's filings. Unused
                    # material seats can serve an earlier reporting day.
                    if important(row) and row["code"] not in seen:
                        seen.add(row["code"])
                        batch.append(row)
                        if len(batch)>=max(1,size//2):
                            break
            picked={r["id"] for r in batch}
            tail=[r for r in fresh if r["id"] not in picked]
            if size>=4 and len(batch)<size-1 and tail:
                old=min((r for r in tail if r["id"] in older),
                        key=lambda r:(older[r["id"]][0],r["date"],pos%2 or not older[r["id"]][1]),
                        default=None)
                if not old and tail[-1]["date"]<fresh[0]["date"]:
                    earliest=tail[-1]["date"]
                    old=next((r for r in tail if r["date"]==earliest and (pos%2 or important(r))),tail[-1])
                if old:
                    tail.remove(old)
                    batch.append(old)
            need=size-len(batch)
            batch.extend(tail[:need])
            fresh=tail[need:]
        else:
            break
        output.append(batch)
        pos=(pos+1)%4
    return output
