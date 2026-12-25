"""Private queue receipts shared by report summaries and disclosure analysis.

Each worker owns these tables in its existing SQLite database. Only aggregate
counts are projected. No account IDs, URLs, model material or viewer identity
are accepted from the optional interest file or saved in these receipts.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re

from pipeline.calendar import SHANGHAI


COUNTERS = ("added","completed","failed","retries","expired","reopened","important",
            "important_completed","important_received_today","important_same_day","upgraded",
            "retry_batches","retry_receipts","retry_tokens",
            "failed_batches","failed_receipts","failed_tokens")
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS document_state (
       id INTEGER PRIMARY KEY,first_at REAL NOT NULL,as_of REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS document_tasks (
       id TEXT PRIMARY KEY,day TEXT NOT NULL,version TEXT NOT NULL,
       important INTEGER NOT NULL,pending INTEGER NOT NULL,due REAL NOT NULL,
       blocked INTEGER NOT NULL,entered REAL,attempts INTEGER NOT NULL,
       same_day_cohort INTEGER NOT NULL DEFAULT 0
    ) WITHOUT ROWID""",
    "CREATE TABLE IF NOT EXISTS document_daily (day TEXT PRIMARY KEY,"+
    ",".join(k+" INTEGER NOT NULL" for k in COUNTERS)+") WITHOUT ROWID",
)
INCREMENT = ("INSERT INTO document_daily(day,"+",".join(COUNTERS)+") VALUES("+
             ",".join("?" for _ in range(len(COUNTERS)+1))+
             ") ON CONFLICT(day) DO UPDATE SET "+",".join(k+"="+k+"+excluded."+k for k in COUNTERS))
STOCK = re.compile(r"\d{6}(?:\.(?:SH|SZ|BJ))?",re.ASCII)


def day_of(stamp):
    return datetime.fromtimestamp(stamp,SHANGHAI).date().isoformat()


def fresh(value,now,seconds):
    return type(value) in (int,float) and now-seconds<=value<=now+2 and math.isfinite(value)


def read_small(path):
    try:
        with path.open("rb") as source:
            raw=source.read(131073)
        value=json.loads(raw) if len(raw)<=131072 else None
        return value if isinstance(value,dict) else {}
    except (OSError,TypeError,ValueError,RecursionError):
        return {}


@dataclass(frozen=True)
class Interests:
    reports: frozenset = frozenset()
    stocks: frozenset = frozenset()
    sectors: frozenset = frozenset()

    def __bool__(self):
        return bool(self.reports or self.stocks or self.sectors)

    def rank(self,row):
        if row.get("id") in self.reports:
            return 0
        code=row.get("code") or ""
        if isinstance(code,str) and STOCK.fullmatch(code) and code[:6] in self.stocks:
            return 1
        if self.sectors and isinstance(row.get("sectors"),list) and any(
                isinstance(name,str) and name in self.sectors for name in row["sectors"]):
            return 2
        return 3


def interests(state,now):
    """Optional anonymous site-wide priorities can occupy only a bounded slot."""
    data=read_small(Path(state)/"request-usage/disclosure-interest.json")
    if not fresh(data.get("updated_at"),now,86400):
        data={}
    def values(key):
        items=data.get(key)
        return (x for x in items[:500] if isinstance(x,str)) if isinstance(items,list) else ()
    reports={x for x in values("reports") if re.fullmatch(r"[0-9a-f]{24}",x)}
    stocks={x[:6] for x in values("stocks") if STOCK.fullmatch(x)}
    names={x for x in values("sector_names") if 2<=len(x)<=48}
    if data.get("sectors"):
        from pipeline.sentiment import SW2021
        names.update(SW2021[x[:6]][0] for x in values("sectors")
                     if re.fullmatch(r"[0-9]{6}\.SI",x) and x[:6] in SW2021)
    live=read_small(Path(state)/"asset-research/live-watch.json").get("stocks")
    for item in live[:24] if isinstance(live,list) else ():
        if (isinstance(item,list) and len(item)==2 and isinstance(item[0],str)
                and STOCK.fullmatch(item[0]) and fresh(item[1],now,150)):
            stocks.add(item[0][:6])
    return Interests(frozenset(reports),frozenset(stocks),frozenset(names))


def record(db,stamp,counts):
    if any(counts.values()):
        db.execute(INCREMENT,(day_of(stamp),*(counts.get(k,0) for k in COUNTERS)))
    db.execute("UPDATE document_state SET as_of=max(as_of,?) WHERE id=1",(stamp,))


def sync(db,tasks,stamp,*,expire_before=None,complete_days=()):
    """Refresh admissions on each timer, including when the model is paused.

    tasks maps private id to (publication day, input version, material,
    pending, retry time, blocked, prior attempts). Existing inventory on the
    first observation has an unknown admission time. Do not inflate additions
    or count an unrelated previously generated title as a new summary.
    """
    for statement in SCHEMA:
        db.execute(statement)
    columns={row[1] for row in db.execute("PRAGMA table_info(document_daily)")}
    for key in COUNTERS:
        if key not in columns:
            db.execute("ALTER TABLE document_daily ADD COLUMN "+key+" INTEGER NOT NULL DEFAULT 0")
    if "same_day_cohort" not in {row[1] for row in db.execute("PRAGMA table_info(document_tasks)")}:
        db.execute("ALTER TABLE document_tasks ADD COLUMN same_day_cohort INTEGER NOT NULL DEFAULT 0")
    first=db.execute("INSERT OR IGNORE INTO document_state VALUES(1,?,?)",(stamp,stamp)).rowcount
    previous={row[0]:tuple(row[1:]) for row in db.execute(
        "SELECT id,day,version,important,pending,due,blocked,entered,attempts,same_day_cohort FROM document_tasks")}
    counts=Counter()
    changes=[]
    current_day=day_of(stamp)
    for ident,(day,version,important,pending,due,blocked,attempts) in tasks.items():
        old=previous.get(ident)
        entered=old[6] if old else None
        cohort=old[8] if old else 0
        # Freeze the denominator at admission. Later classification changes
        # cannot turn a backfill or legacy item into a same-day success.
        if pending and not first and (not old or not old[3]):
            entered=stamp
            cohort=int(important and day==current_day)
            counts["reopened" if old else "added"]+=1
            counts["important"]+=int(important)
            counts["important_received_today"]+=cohort
        if old:
            if old[3] and not pending:
                counts["completed"]+=1
                counts["important_completed"]+=int(important)
                if cohort and entered and day_of(entered)==current_day==day:
                    counts["important_same_day"]+=1
            if version==old[1]:
                attempts=max(attempts,old[7])
        item=(day,version,int(important),int(pending),due,int(blocked),entered,attempts,cohort)
        if old!=item:
            changes.append((ident,*item))
    if changes:
        db.executemany("INSERT OR REPLACE INTO document_tasks VALUES(?,?,?,?,?,?,?,?,?,?)",changes)
    if complete_days:
        # A partial upstream page must not make outstanding work disappear.
        removed=[ident for ident,old in previous.items() if ident not in tasks and old[0] in complete_days]
        counts["expired"]+=sum(previous[ident][3] for ident in removed)
        db.executemany("DELETE FROM document_tasks WHERE id=?",[(ident,) for ident in removed])
    if expire_before:
        counts["expired"]+=db.execute("SELECT count(*) FROM document_tasks WHERE pending=1 AND day<?",
                                    (expire_before,)).fetchone()[0]
        db.execute("DELETE FROM document_tasks WHERE day<?",(expire_before,))
    record(db,stamp,counts)
    cutoff=(datetime.fromtimestamp(stamp,SHANGHAI).date()-timedelta(days=45)).isoformat()
    db.execute("DELETE FROM document_daily WHERE day<?",(cutoff,))


def finish(db,stamp,outcomes,*,usage=None,submitted=None):
    """Called in the same transaction as the worker's revision-checked updates.

    outcomes maps id to (accepted, retry time, blocked, upgraded). A retry
    batch can also contain new work. Its whole receipt is counted once.
    """
    if not outcomes or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_tasks'").fetchone():
        return
    day=day_of(stamp)
    counts=Counter()
    groups=set()
    for ident,(accepted,retry,blocked,upgraded) in outcomes.items():
        old=db.execute("SELECT day,important,pending,entered,attempts,same_day_cohort FROM document_tasks WHERE id=?",
                       (ident,)).fetchone()
        if not old:
            continue
        publication,important,pending,entered,attempts,cohort=old
        sent=submitted is None or ident in submitted
        if attempts:
            counts["retries"]+=1
            if sent:
                groups.add("retry")
        if accepted:
            if pending:
                counts["completed"]+=1
                counts["important_completed"]+=int(important)
                if cohort and entered and day_of(entered)==day==publication:
                    counts["important_same_day"]+=1
            elif upgraded:
                counts["upgraded"]+=1
        else:
            counts["failed"]+=1
            if sent:
                groups.add("failed")
        db.execute("""UPDATE document_tasks SET pending=?,due=?,blocked=?,attempts=attempts+1 WHERE id=?""",
                   (int(pending and not accepted),retry,int(blocked),ident))
    # These are overlapping classifications. A retry that failed belongs to
    # both. Neither is an extra debit on top of the central usage meter.
    for group in groups:
        counts[group+"_batches"]=1
        value=usage.get("total_tokens") if isinstance(usage,dict) else None
        if type(value) is int and 0<=value<=10**12:
            counts[group+"_receipts"]=1
            counts[group+"_tokens"]=value
    record(db,stamp,counts)


def attempts(db,ident):
    row=db.execute("SELECT attempts FROM document_tasks WHERE id=?",(ident,)).fetchone()
    return row[0] if row else 0
