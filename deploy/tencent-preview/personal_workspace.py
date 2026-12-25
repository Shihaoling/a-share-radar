"""Account-only collection annotations and optional home layout.

Ordinary session receipts contain a layout and a count. Notes, group names,
alert rules and change tokens only travel on the authenticated collection API.
"""
import json
import math
import re
import secrets
import unicodedata

SECTIONS = ("reading", "flows", "compass", "fundamentals", "bonds", "study", "etf",
            "sectors", "calendar", "trend")
SCHEMA = """
CREATE TABLE IF NOT EXISTS favorite_settings(
 uid INTEGER NOT NULL, kind TEXT NOT NULL, code TEXT NOT NULL,
 folder TEXT NOT NULL, note TEXT NOT NULL, pinned INTEGER NOT NULL CHECK(pinned IN (0,1)),
 threshold REAL, revision TEXT NOT NULL,
 PRIMARY KEY(uid,kind,code),
 FOREIGN KEY(uid,kind,code) REFERENCES favorites(uid,kind,code) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS overview_settings(
 uid INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 arrangement TEXT NOT NULL, revision TEXT NOT NULL
);
"""


class EditConflict(Exception):
    pass


def check_text(value, limit, *, multiline=False):
    if not isinstance(value, str) or len(value)>limit:
        raise ValueError
    for c in value:
        if multiline and c in "\r\n":
            continue
        if unicodedata.category(c) in {"Cc","Cs"} or c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069":
            raise ValueError
    return value.replace("\r\n","\n").replace("\r","\n").strip()


def check_order(value):
    if not isinstance(value,dict) or set(value)!={"order","hidden"}:
        raise ValueError
    order,hidden=value["order"],value["hidden"]
    for items in (order,hidden):
        if (not isinstance(items,list) or len(items)>len(SECTIONS)
                or not all(isinstance(k,str) and k in SECTIONS for k in items)
                or len(items)!=len(set(items))):
            raise ValueError
    # Older accounts and open editors predate the daily capital-flow panel.
    if set(order) == set(SECTIONS) - {"flows"}:
        order = order[:]
        order.insert(order.index("reading")+1, "flows")
    if len(order)!=len(SECTIONS):
        raise ValueError
    return {"order":order[:],"hidden":hidden[:]}


def check_change(body, patterns):
    if not isinstance(body,dict):
        raise ValueError
    revision=body.get("revision")
    if not isinstance(revision,str) or not re.fullmatch(r"(?:[a-f0-9]{24})?",revision):
        raise ValueError
    if set(body)=={"layout","revision"}:
        return {"layout":check_order(body["layout"]),"revision":revision}
    if set(body)!={"kind","code","folder","note","pinned","threshold","revision"}:
        raise ValueError
    kind,code=body["kind"],body["code"]
    if not isinstance(kind,str) or kind not in patterns or not isinstance(code,str) or not patterns[kind].fullmatch(code):
        raise ValueError
    threshold=body["threshold"]
    if threshold is not None:
        if (type(threshold) not in (int,float) or not 0.1<=threshold<=100 or
                not math.isfinite(threshold) or round(threshold,2)!=threshold or code.endswith(".OF")):
            raise ValueError
    if type(body["pinned"]) is not bool:
        raise ValueError
    return dict(body,folder=check_text(body["folder"],24),note=check_text(body["note"],400,multiline=True))


def commit_change(db,uid,edit):
    """Called only inside a transaction that resolves the live session owner."""
    revision=secrets.token_hex(12)
    if "layout" in edit:
        current=db.execute("SELECT revision FROM overview_settings WHERE uid=?",(uid,)).fetchone()
        if edit["revision"]!=(current[0] if current else ""):
            raise EditConflict
        db.execute("""INSERT INTO overview_settings VALUES(?,?,?)
            ON CONFLICT(uid) DO UPDATE SET arrangement=excluded.arrangement, revision=excluded.revision""",
            (uid,json.dumps(edit["layout"],separators=(",",":")),revision))
        return
    key=uid,edit["kind"],edit["code"]
    existing=db.execute("""SELECT a.revision FROM favorites f LEFT JOIN favorite_settings a USING(uid,kind,code)
        WHERE f.uid=? AND f.kind=? AND f.code=?""",key).fetchone()
    if not existing or edit["revision"]!=(existing[0] or ""):
        raise EditConflict
    db.execute("""INSERT INTO favorite_settings VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(uid,kind,code) DO UPDATE SET folder=excluded.folder,note=excluded.note,
        pinned=excluded.pinned,threshold=excluded.threshold,revision=excluded.revision""",
        (*key,edit["folder"],edit["note"],int(edit["pinned"]),edit["threshold"],revision))


def brief(db,uid):
    record=db.execute("SELECT arrangement,revision FROM overview_settings WHERE uid=?",(uid,)).fetchone()
    layout={"order":list(SECTIONS),"hidden":[]}
    if record:
        try:
            layout=check_order(json.loads(record[0]))
        except (ValueError,TypeError):
            pass
    count=db.execute("""SELECT count(*) FROM favorite_settings WHERE uid=?
                        AND (pinned=1 OR threshold IS NOT NULL)""",(uid,)).fetchone()[0]
    return {"layout":layout,"revision":record[1] if record else "","watch_count":count}


def annotations(db,uid):
    rows=db.execute("""SELECT kind,code,folder,note,pinned,threshold,revision FROM favorite_settings
                       WHERE uid=? ORDER BY kind,code""",(uid,))
    return [dict(row,pinned=bool(row["pinned"])) for row in rows]


def watch_entries(db,uid):
    rows=db.execute("""SELECT f.kind,f.code,f.name,a.threshold,a.pinned FROM favorites f
        JOIN favorite_settings a USING(uid,kind,code) WHERE f.uid=? AND (a.pinned=1 OR a.threshold IS NOT NULL)
        ORDER BY a.pinned DESC,f.saved_at DESC,f.kind,f.code""",(uid,))
    return [dict(row,pinned=bool(row["pinned"])) for row in rows]
