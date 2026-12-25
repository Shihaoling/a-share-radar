"""Validate completed index minute reports against the site's own raw quotes.

Check real opening ticks separately after a complete end-labelled response.
Other gaps must wait for repeated empty primary replies. Rows are for
display only. First observations used for research are never changed.
"""
from datetime import date, datetime
import json
import math
import re
import http.client
from urllib.request import Request, urlopen

from pipeline.calendar import previous_trading_day

SOURCE = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code="
SCHEMA = """
CREATE TABLE IF NOT EXISTS index_minute_checks (
 day TEXT NOT NULL, id TEXT NOT NULL, checked REAL NOT NULL,
 outcome TEXT NOT NULL, added INTEGER NOT NULL, PRIMARY KEY(day,id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS index_minute_sources (
 id TEXT NOT NULL, minute TEXT NOT NULL, provider TEXT NOT NULL,
 symbol TEXT NOT NULL, PRIMARY KEY(id,minute)
) WITHOUT ROWID;
"""


def exchange_symbol(code):
    if not re.fullmatch(r"(?:000[0-9]{3}\.SH|399[0-9]{3}\.SZ)",code):
        raise ValueError("unconfirmed exchange")
    return code[-2:].lower()+code[:6]


def fetch(symbol):
    url=SOURCE+symbol
    request=Request(url,headers={"Referer":"https://finance.qq.com/",
                                 "User-Agent":"Mozilla/5.0 (compatible; MarketResearch/1.0)"})
    with urlopen(request,timeout=4) as response:
        if response.geturl()!=url:
            raise ValueError("unexpected origin")
        raw=response.read(120001)
    if len(raw)>120000:
        raise ValueError("oversized minute report")
    return json.loads(raw)


def price(x):
    value=float(x)
    if not math.isfinite(value) or not 0<value<1e7:
        raise ValueError("invalid price")
    return value


def verified(response, code, day, allowed, observations, previous):
    """Only minute labels actually supplied by the exchange snapshot.
    A real-time quote inside a minute differs from the rounded minute bar.
    Require the rounded close and prior close to match within 0.006 points,
    plus broad price agreement over the session, not matching prices alone.
    """
    symbol=exchange_symbol(code)
    key=day.replace("-","")
    if response["code"]!=0:
        raise ValueError("no report")
    row=response["data"][symbol]
    quote=row["qt"][symbol]
    data=row["data"]
    if (data["date"]!=key or quote[2]!=code[:6] or
            quote[0]!=("1" if code.endswith(".SH") else "51") or
            not re.fullmatch(key+r"\d{6}",quote[30]) or
            not "150000"<=quote[30][8:]<="235959" or
            abs(price(quote[4])-price(previous))>.006 or
            not isinstance(data["data"],list) or len(data["data"])>242):
        raise ValueError("wrong session or previous close")
    close=price(observations[day+"T15:00"])
    if abs(close-price(quote[3]))>.006:
        raise ValueError("closing quote differs")
    high,low=price(quote[33]),price(quote[34])
    if low>high or not low-.006<=close<=high+.006:
        raise ValueError("invalid trading range")
    points={}
    for line in data["data"]:
        stamp,value,*_=line.split()
        label=day+"T"+stamp[:2]+":"+stamp[2:]
        if len(stamp)!=4 or label not in allowed or label in points:
            raise ValueError("duplicate or unexpected minute")
        points[label]=price(value)
        if not low-.011<=points[label]<=high+.011:
            raise ValueError("out of range")
    if abs(points[day+"T15:00"]-close)>.006:
        raise ValueError("closing minute differs")
    overlap=points.keys() & observations.keys()
    if (len(overlap)<120 or
            sum(abs(points[t]/price(observations[t])-1)<=.0025 for t in overlap)<.90*len(overlap)):
        raise ValueError("insufficient agreement")
    return points


def primary_close(db,ident,code,day):
    """Exact provider close, never a prior secondary result or a 14:57 tick."""
    label=day+"T15:00"
    point=db.execute("SELECT price FROM samples WHERE id=? AND minute=?",(ident,label)).fetchone()
    if not point:
        point=db.execute("""SELECT r.price FROM minute_recovery r
              WHERE r.id=? AND r.code=? AND r.minute=? AND r.source_stamp=?
              AND NOT EXISTS (SELECT 1 FROM index_minute_sources s
                              WHERE s.id=r.id AND s.minute=r.minute)""",
              (ident,code,label,label+":00+08:00")).fetchone()
    return point[0] if point else None


def recover(db, now, symbols, slots, clock, *, read=fetch):
    """One post-close request per invocation, with a separate retry interval."""
    if not ((15,5) <= (now.hour,now.minute) < (23,30) and len(slots.expected)==240):
        return
    day=now.date().isoformat()
    if db.execute("SELECT 1 FROM index_minute_checks WHERE outcome='limited' AND checked>? LIMIT 1",
                  (now.timestamp()-6*3600,)).fetchone():
        return
    # For actual missing bars wait through all three evening rounds.
    # Opening-only gaps cannot be recovered by repeating an end-labelled
    # response. A complete receipt AND the live union are required.
    pending=db.execute("""SELECT t.id,t.code,b.id IS NOT NULL FROM minute_recovery_tasks t
        JOIN minute_recovery_last_response r ON r.day=t.day AND r.id=t.id
        LEFT JOIN minute_recovery_full_bars b ON b.day=t.day AND b.id=t.id
        LEFT JOIN index_minute_checks c ON c.day=t.day AND c.id=t.id
        WHERE t.day=? AND t.complete=0 AND (c.checked IS NULL OR c.checked<=?)
        AND ((b.id IS NOT NULL AND t.outcome IN ('awaiting_opening','partial','no_new_minutes'))
             OR (? AND t.no_progress>=3 AND t.outcome='no_new_minutes'
                 AND r.response_rows=0 AND r.received_at>=?))
        ORDER BY c.checked,CASE WHEN t.id='sh000001' THEN 0 WHEN t.id<>t.code THEN 1 ELSE 2 END,
                 t.attempted,t.id""",
        (day,now.timestamp()-3600,(now.hour,now.minute)>=(21,35),day+"T21:00")).fetchall()
    for ident,code,opening_only in pending:
        if symbols.get(code)!=ident:
            continue
        try:
            symbol=exchange_symbol(code)
        except ValueError:
            continue
        prior=previous_trading_day(date.fromisoformat(day))
        if not prior:
            return
        older=primary_close(db,ident,code,prior.isoformat())
        samples=dict(db.execute("SELECT minute,price FROM samples WHERE id=? AND minute BETWEEN ? AND ?",
                                 (ident,day+"T09:30",day+"T15:00")))
        if not older or len(samples)<120:
            continue
        if day+"T15:00" not in samples:
            close=primary_close(db,ident,code,day)
            if not close:
                continue
            samples[day+"T15:00"]=close
        seen=set(samples)
        seen.update(r[0] for r in db.execute(
            "SELECT minute FROM minute_recovery WHERE id=? AND minute BETWEEN ? AND ?",
            (ident,day+"T09:30",day+"T15:00")))
        gaps=slots.expected-seen
        if not gaps or (opening_only and not slots.bar_ends<=seen):
            continue
        outcome="unconfirmed"
        try:
            points=verified(read(symbol),code,day,slots.expected|slots.bar_ends,samples,older)
        except (OSError,http.client.HTTPException,ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError) as exc:
            outcome="limited" if getattr(exc,"code",None) in (403,429) else "unconfirmed"
            points={}
        received=clock()
        if received.date()!=now.date():
            return
        added=0
        with db:
            for label in sorted(gaps & points.keys()):
                stamp=datetime.fromisoformat(label).replace(tzinfo=now.tzinfo)
                inserted=db.execute("""INSERT OR IGNORE INTO minute_recovery
                    (id,minute,source_stamp,price,code,available_at) SELECT ?,?,?,?,?,?
                    WHERE NOT EXISTS (SELECT 1 FROM samples WHERE id=? AND minute=?)""",
                    (ident,label,stamp.isoformat(),points[label],code,received.isoformat(),ident,label))
                if inserted.rowcount:
                    db.execute("INSERT INTO index_minute_sources VALUES(?,?,?,?)",
                               (ident,label,"tencent",symbol))
                    added+=1
            if added:
                outcome="partial" if gaps-points.keys() else "confirmed"
                if outcome=="confirmed":
                    db.execute("UPDATE minute_recovery_tasks SET complete=1,outcome='covered' WHERE day=? AND id=?",
                               (day,ident))
            db.execute("INSERT OR REPLACE INTO index_minute_checks VALUES(?,?,?,?,?)",
                       (day,ident,received.timestamp(),outcome,added))
        print("closing minute check",day,code,outcome,added,flush=True)
        return ident if outcome=="confirmed" else None
