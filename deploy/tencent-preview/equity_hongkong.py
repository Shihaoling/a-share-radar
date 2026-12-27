"""Read-only market inputs for HK equities. Never contact quote sources from a page.

Priority is given to actual dated trades and HKEX's closing report. Slow
history work is serialized, resumable and kept away from the relay queue.
"""
from calendar import month_abbr
from contextlib import closing
from datetime import date, datetime, time, timedelta
import json
import re
import shutil
import sqlite3
from time import sleep, monotonic
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from equity_board import (PRIVATE, PUBLIC, HK, HK_CODE, WATCHED, number, recent_hk_day,
                          session, watched, last_completed, trading, decode, mixed_members,
                          encode, QUOTE_KEYS, publish_first, COUNTERS, counter_code)
from hk_board_close import close_fields, positive, published_close
from relay_quotes import publish
from pipeline.calendar import shanghai_now
from research_valuation import read_packet

DB = PRIVATE / "history.sqlite3"
FIRST = "2015-01-01"
MINUTE = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code="
DAILY = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
EXCHANGE = "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d"
GEM_EXCHANGE = "https://www.hkex.com.hk/eng/stat/smstat/dayquot/GEM/e_G"
QUOTATION = re.compile(
    r"^\s*\*?\s*(\d{1,5})\s+.+?\s+(HKD|CNY|RMB|USD)\s+([\d.-]+)\s+\S+\s+([\d.-]+)\s+([\d,-]+)\s*$")
CLOSING = re.compile(r"^\s+([\d.-]+)\s+\S+\s+([\d.-]+)\s+([\d,-]+)\s*$")
MAX_DAY = 2000
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS prices (
 code TEXT, day TEXT, close REAL NOT NULL, previous REAL, opening REAL,
 high REAL, low REAL, volume INTEGER, amount REAL, source TEXT NOT NULL,
 PRIMARY KEY(code,day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS minutes (
 code TEXT, day TEXT, stamp REAL, points TEXT, PRIMARY KEY(code,day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS publications (
 tag TEXT PRIMARY KEY, day TEXT NOT NULL, body TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS receipts (
 tag TEXT PRIMARY KEY, updated REAL, retry REAL, count INTEGER
) WITHOUT ROWID;
"""
INSERT_BAR = """INSERT INTO prices VALUES(?,?,?,?,?,?,?,?,?,?)
 ON CONFLICT(code,day) DO UPDATE SET
 close=excluded.close, previous=coalesce(excluded.previous,prices.previous),
 opening=case when excluded.opening is not null then excluded.opening
              when prices.opening between excluded.low and excluded.high then prices.opening end,
 high=excluded.high, low=excluded.low, volume=excluded.volume,
 amount=coalesce(excluded.amount,prices.amount), source=excluded.source
 WHERE excluded.source='hkex' OR (prices.source!='hkex'
       AND (prices.source!='tencent_checked' OR excluded.source='tencent_checked'))"""


def valid_price(value):
    return number(value, positive=True)


def value(raw):
    return number(raw.replace(",", "")) if isinstance(raw, str) else number(raw)


def valid_lines(day, code, start, end):
    if not start <= day <= end or not HK_CODE.fullmatch(code):
        return False
    try:
        d = date.fromisoformat(day)
        return d.isoformat() == day and bool(session("HK", d))
    except ValueError:
        return False


def daily_rows(rows, code, start, end):
    """Only unadjusted, traded days inside the requested listing window."""
    accepted, conflicts = {}, set()
    for row in rows:
        if not isinstance(row, list) or len(row) < 6 or not isinstance(row[0], str):
            continue
        day = row[0]
        if not valid_lines(day, code, start, end):
            continue
        opening, close, high, low, volume = map(valid_price, row[1:6])
        if not (close and high and low and low <= close <= high and volume and volume.is_integer()):
            continue
        if not opening or not low <= opening <= high:
            opening = None
        entry = (code, day, close, None, opening, high, low, int(volume), None, "tencent")
        if accepted.setdefault(day, entry) != entry:
            conflicts.add(day)
    return [accepted[d] for d in sorted(accepted) if d not in conflicts]


def exchange_rows(raw, day, listed, *, currencies=None):
    """Read each counter's own currency and dated pair of lines.

    A transaction may be reported without high/low (e.g. small lots).
    The last closing price alone is not a trade. Require positive volume.
    """
    stamp = date.fromisoformat(day)
    text = raw.decode("latin1")
    if not re.search(r"DATE:\s+" + rf"0?{stamp.day} {month_abbr[stamp.month].upper()} {stamp.year}\b", text):
        return []
    text = text.partition('name = "quotations"')[2].partition('name = "sales_all"')[0]
    if "SHARES TRADED/" not in text or "TURNOVER ($)" not in text:
        return []
    rows, units, conflicts = {}, {}, set()
    exclusive = {rule[3]:c for c,rule in COUNTERS.items()
                 if listed.get(c)==rule[0] and rule[3] not in listed and counter_code(c,day)!=c}
    # Pagination can insert a font boundary before the second line.
    lines = re.sub(r"</?(?:font|pre)(?: [^>]*)?>", "", text, flags=re.I).splitlines()
    for i, line in enumerate(lines[:-1]):
        if not (match := QUOTATION.fullmatch(line)):
            continue
        code = match[1].zfill(5) + ".HK"
        if code in exclusive:
            code = exclusive[code]
            if match[2]!="HKD" or COUNTERS[code][4] not in " ".join(line.split()):
                continue
        elif code in COUNTERS and counter_code(code,day) in exclusive:
            continue
        if code not in listed or not valid_lines(day, code, listed[code] or FIRST, day):
            continue
        if not (tail := CLOSING.fullmatch(lines[i+1])):
            continue
        ccy = "CNY" if match[2]=="RMB" else match[2]
        if units.setdefault(code,ccy)!=ccy:
            conflicts.add(code)
        previous, high, volume = map(value, match.groups()[2:])
        close, low, amount = map(value, tail.groups())
        if not (close and close>0 and volume and volume>0 and volume.is_integer()):
            continue
        if tail[3] != "-" and not (amount and amount>0):
            continue
        if any(raw_value!="-" and not (n and n>0) for raw_value,n in
               ((match[3],previous),(match[4],high),(tail[2],low))):
            continue
        # Closing auctions and odd lots can differ from the quoted range.
        if not (low and high and low <= close <= high):
            high = low = None
        entry = (code, day, close, previous, None, high, low, int(volume), amount, "hkex")
        if rows.setdefault(code, entry) != entry:
            conflicts.add(code)
    if currencies is not None:
        currencies.update({c:v for c,v in units.items() if c not in conflicts})
    return [v for c, v in rows.items() if c not in conflicts]


def minute_rows(packet, code, now):
    """Cumulative zero-volume placeholders and future-labelled minutes are not trades."""
    node = (packet.get("data") or {}).get("hk" + code[:5]) or {}
    source = node.get("data") or {}
    day = recent_hk_day(now)
    if packet.get("code") != 0 or source.get("date") != day.strftime("%Y%m%d"):
        return []
    valid, conflicts = {}, set()
    windows = session("HK", day)
    previous_volume = 0
    for raw in source.get("data", []):
        if not isinstance(raw, str):
            continue
        row = raw.split()
        if len(row) < 3 or not re.fullmatch("[0-9]{4}", row[0]):
            continue
        try:
            clock = time(int(row[0][:2]), int(row[0][2:]))
        except ValueError:
            continue
        stamp = datetime.combine(day, clock, HK)
        price, volume = valid_price(row[1]), valid_price(row[2])
        if (not price or not volume or volume < previous_volume or stamp > now
                or not any(start <= clock <= end for start,end in windows)):
            continue
        previous_volume = volume
        label = stamp.isoformat()
        if valid.setdefault(label, price) != price:
            conflicts.add(label)
    return [[k,valid[k]] for k in sorted(valid) if k not in conflicts]


def remote(url):
    req = Request(url, headers={"Referer":"https://finance.qq.com/", "User-Agent":"Mozilla/5.0"})
    with urlopen(req, timeout=9) as response:
        raw = response.read(2000001)
        if response.geturl() != url or len(raw) > 2000000:
            raise ValueError("unexpected history response")
    p = json.loads(raw)
    if not isinstance(p, dict) or p.get("code") != 0 or not p.get("data"):
        raise ValueError("invalid history response")
    return p


def daily_fetch(code, start, end):
    if not HK_CODE.fullmatch(code):
        raise ValueError("invalid code")
    symbol = "hk" + code[:5]
    packet = remote(f"{DAILY}{symbol},day,{start},{end},{MAX_DAY},")
    series = packet["data"].get(symbol) or {}
    if "day" not in series:
        raise ValueError("missing unadjusted prices")
    rows = series["day"]
    if not isinstance(rows, list) or len(rows) >= MAX_DAY:
        raise ValueError("truncated history")
    return daily_rows(rows, code, start, end)


def periods(first, last):
    """Requests span fewer than 2,000 weekdays. Earlier receipts stay immutable."""
    first = max(first or FIRST, FIRST)
    stop = date.fromisoformat(last)
    answer = []
    start = date(2015, 1, 1)
    while start <= stop:
        following = start.replace(year=start.year+7)
        a = max(start.isoformat(), first)
        b = min(stop, following-timedelta(days=1)).isoformat()
        if a <= b:
            answer.append((a, b))
        start = following
    return list(reversed(answer))


def received(db, tag, now, count, wait=0):
    db.execute("INSERT OR REPLACE INTO receipts VALUES (?,?,?,?)",
               (tag, now.timestamp(), now.timestamp()+wait, count))


def settle_board(day, rows, terms, listed):
    """Keep the raw last trade and publish a distinct official closing sheet.

    Both boards can arrive independently. Neither the auction close nor its
    change is ever inserted into an observed minute.
    """
    catalog = read_packet(PUBLIC/"catalog.json")
    by_code = {r[0]:r for r in catalog.get("HK", []) if len(r)>=4 and r[0] in listed}
    if not by_code:
        raise ValueError("HK catalogue unavailable")
    old = read_packet(PRIVATE/"currencies.json")
    if (old.get("day") or "") > day:
        return
    units = {k:v for k,v in old.get("items",{}).items()
             if k in by_code and v in ("CNY","USD") and (by_code[k][3] or "")<=old.get("day","")}
    for code,unit in terms.items():
        if code not in by_code:
            continue
        if unit=="HKD":
            units.pop(code,None)
        else:
            units[code]=unit
        by_code[code][2]=unit
    if terms:
        publish(PRIVATE/"currencies.json", {"day":day,"items":units})
        publish(PUBLIC/"catalog.json",catalog)
    snapshot = read_packet(PUBLIC/"hk.json")
    target = date.fromisoformat(day)
    windows = session("HK", target)
    if not windows or (snapshot.get("day") or "") > day:
        return
    if snapshot.get("day") != day:
        snapshot = {"schema":1, "schema_version":1, "source":"hk_equity_quote",
                    "day":day, "fields":list(QUOTE_KEYS), "items":{}, "no_trades":{}, "as_of":day}
    if snapshot.get("fields")!=list(QUOTE_KEYS):
        return
    final = dict(published_close(snapshot).get("items", {}))
    confirmed = set(snapshot.get("confirmed",[]))
    for code,observed,close,prior,opening,high,low,volume,amount,source in rows:
        if (observed != day or source != "hkex" or code not in by_code or not positive(close)
                or not positive(volume) or not valid_lines(day, code, listed[code] or FIRST, day)):
            continue
        item = snapshot.get("items",{}).get(code)
        quote = decode(code,item) if item else {}
        if quote.get("quote_date") != day:
            quote = {}
        raw = {"close":close, "previous_close":prior, "open":opening, "high":high,
               "low":low, "volume":volume, "amount":amount}
        result = close_fields(quote, {k:v for k,v in raw.items() if positive(v)})
        # A day-only stamp is a close, never a manufactured trade timestamp.
        final[code] = encode(dict(result, quote_timestamp=day))
        confirmed.discard(code)
        if (quote.get("quote_date")!=day or quote.get("price")!=close or
                quote.get("volume")!=volume or prior and quote.get("previous_close")!=prior):
            continue
        if amount and not quote.get("amount"):
            quote["amount"]=amount
            snapshot["items"][code]=encode(quote)
        confirmed.add(code)
    if not final:
        return
    end = datetime.combine(target, windows[-1][1], HK)
    snapshot["hkex_close"] = {"day":day, "source":"hkex", "session_end":end.isoformat(), "items":final}
    snapshot["confirmed"]=sorted(confirmed)
    publish(PUBLIC/"hk.json",snapshot)
    publish_first("HK",by_code,snapshot)


def committed_closes(db, day, codes):
    """Read the same merged bars as detail/history, by the (code,day) primary key."""
    rows = []
    for code in codes:
        row = db.execute("""SELECT code,day,close,previous,opening,high,low,volume,amount,source
                             FROM prices WHERE code=? AND day=? AND source='hkex'""",(code,day)).fetchone()
        if row:
            rows.append(row)
    return rows


def repair_board(db, now, listed, snapshot):
    """Restore an already collected close after an outage or an older publication."""
    day = recent_hk_day(now).isoformat()
    if ((snapshot.get("day") or "") > day or day != last_completed("HK",now).date().isoformat()
            or trading(now)):
        return False
    if snapshot.get("day") == day and (sheet := published_close(snapshot, now)):
        # A crash between the atomic writes can leave only the small first page behind.
        first = read_packet(PUBLIC/"hk-first.json")
        if first.get("day") == day and first.get("hkex_total") == len(sheet["items"]):
            return False
        catalog = read_packet(PUBLIC/"catalog.json")
        by_code = {r[0]:r for r in catalog.get("HK", []) if len(r)>=4 and r[0] in listed}
        if not by_code:
            return False
        publish_first("HK", by_code, snapshot)
        return True
    if not db.execute("SELECT 1 FROM receipts WHERE tag IN (?,?) AND count>0",
                      ("main-v2/"+day,"gem/"+day)).fetchone():
        return False
    rows = committed_closes(db,day,listed)
    if not rows:
        return False
    settle_board(day,rows,{},listed)
    return True


def exchange_due(now, records):
    # Each page has its own publication clock. Older single-page receipts
    # omitted non-HKD counters and odd-lot trades. Recheck the last five
    # actual sessions once, including dates available only in GEM.
    stamp = last_completed("HK", now)
    for _ in range(5):
        day = stamp.date().isoformat()
        if now - stamp > timedelta(minutes=32):
            for prefix in ("main-v2/", "gem/"):
                tag=prefix+day
                if tag not in records:
                    return tag, day
        stamp = last_completed("HK", stamp-timedelta(minutes=1))
    return None


def publish_waiting(db, now, listed):
    """Finish from locally committed data, without redownloading the table."""
    day = recent_hk_day(now).isoformat()
    with db:
        db.execute("DELETE FROM publications WHERE day<?",(day,))
    if trading(now):
        return
    for tag,body in db.execute("SELECT tag,body FROM publications WHERE day=?",(day,)).fetchall():
        try:
            rows,terms=json.loads(body)
            settle_board(day,rows,terms,listed)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            print("HK board publication pending",tag,type(exc).__name__,flush=True)
            continue
        with db:
            db.execute("DELETE FROM publications WHERE tag=?",(tag,))


def capture(db, now, listed, *, fetch=None):
    from valuation_hongkong import exchange_quotations
    fetch = fetch or exchange_quotations
    publish_waiting(db,now,listed)
    records = ready(db, now)
    if "exchange_pause" in records or not (job := exchange_due(now, records)):
        return
    tag, day = job
    gem = tag.startswith("gem/")
    key = day[2:].replace("-", "")
    url = GEM_EXCHANGE+key+".htm" if gem else EXCHANGE+key+"e.htm"
    terms = {}
    try:
        rows = exchange_rows(fetch(url), day, listed, currencies=terms)
        # Require a meaningful table from the right board. Filtered by
        # listing date above. Never turn an unpublished page into success.
        eligible = sum(code.startswith("08")==gem for code in listed)
        if (len(rows)<max(1,eligible*(.18 if gem else .45)) or
                sum(code.startswith("08")==gem for code,*_ in rows)<len(rows)*.9):
            raise ValueError("insufficient disclosure")
    except (OSError, ValueError, TimeoutError) as e:
        shared = getattr(e,"code",None) in (403,429)
        wait = 21600 if shared else 3600
        with db:
            received(db, tag, now, -1, wait)
            if shared:
                received(db, "exchange_pause", now, -1, wait)
        print("hkex", tag, type(e).__name__, flush=True)
        return
    with db:
        db.executemany(INSERT_BAR, rows)
        if day == recent_hk_day(now).isoformat() and not trading(now):
            committed = committed_closes(db,day,(r[0] for r in rows))
            db.execute("INSERT OR REPLACE INTO publications VALUES (?,?,?)",
                       (tag,day,json.dumps([committed,terms],separators=(",",":"),allow_nan=False)))
        received(db, tag, now, len(rows), 60*86400)
        if not gem:
            received(db, "official/"+day, now, len(rows), 60*86400)
    publish_waiting(db,now,listed)
    print("hkex", tag, len(rows), flush=True)


def ready(db, now):
    return {r[0] for r in db.execute("SELECT tag FROM receipts WHERE retry>?",(now.timestamp(),))}


def bind_final_snapshot(row, quote, now):
    """A last tick alone cannot establish a close. Link its prior price and
    consideration only after the session and a matching raw daily bar.
    """
    code, day, close, _, opening, high, low, volume, _, source = row
    final = last_completed("HK", now)
    if (source!="tencent" or day!=final.date().isoformat() or
            quote.get("id")!=code or quote.get("quote_date")!=day):
        return row
    try:
        at = datetime.fromisoformat(quote.get("quote_timestamp"))
        if at.tzinfo is None:
            return row
        at=at.astimezone(HK)
        if (at.date()!=final.date() or at > min(now,final+timedelta(minutes=10))
                or at < final-timedelta(minutes=10)):
            return row
    except (TypeError, ValueError, OverflowError):
        return row
    if not (low and high and opening and volume and
            all(quote.get(key)==value for key,value in (
                ("price",close),("open",opening),("high",high),("low",low),("volume",volume)))):
        return row
    prior = valid_price(quote.get("previous_close"))
    amount = valid_price(quote.get("amount"))
    if not prior or not amount or not low*.9 <= amount/volume <= high*1.1:
        return row
    return (code,day,close,prior,opening,high,low,volume,amount,"tencent_checked")


def finish_unconfirmed(db, now, listed, snapshot):
    """Reconcile already stored raw bars too, e.g. a late auction tick.
    Use indexed per-code lookups, not a scan of a decade of history.
    """
    final = last_completed("HK", now)
    day = final.date().isoformat()
    if snapshot.get("day")!=day or now-final>timedelta(hours=16):
        return 0
    tag = "checked/"+day
    if tag in ready(db,now):
        return 0
    settled=[]
    for code,item in snapshot.get("items",{}).items():
        if code not in listed or not isinstance(item,list):
            continue
        row = db.execute("SELECT * FROM prices WHERE code=? AND day=? AND source='tencent'",
                         (code,day)).fetchone()
        if row:
            merged=bind_final_snapshot(row,decode(code,item),now)
            if merged[-1]=="tencent_checked":
                settled.append(merged)
    with db:
        db.executemany(INSERT_BAR,settled)
        received(db,tag,now,len(settled),1200)
    return len(settled)


def closing_jobs(db, now, listed, priority, prices, records):
    """Fix a rolling end hidden by the multi-year historical receipt.
    The transaction-day table remains authoritative when it arrives.
    """
    final=last_completed("HK",now)
    end=final.date().isoformat()
    if not prices or recent_hk_day(now).isoformat()!=end or now-final<timedelta(minutes=8):
        return
    start=(final.date()-timedelta(days=9)).isoformat()
    for code in priority:
        tag=f"tail/{code}/{end}"
        if code not in prices or tag in records or (listed[code] or FIRST)>end:
            continue
        if db.execute("SELECT 1 FROM prices WHERE code=? AND day=?",(code,end)).fetchone():
            continue
        # Leave the full history for the outer loop on a cold start.
        last_segment = periods(listed[code],end)
        if not last_segment:
            continue
        if f"daily/{code}/{last_segment[0][0]}" not in records:
            continue
        yield tag,"tail",code,max(start,listed[code] or FIRST),end


def remaining_minutes(db, now, listed, priority, prices, records, done):
    """One post-close pass over traded names. No placeholders for idle stocks.

    Never borrow a live slot or order by a different day's turnover. A page
    view can still expedite an interrupted code under its original retry clock.
    """
    final=last_completed("HK",now)
    if not timedelta(minutes=8)<now-final<timedelta(hours=16) or trading(now):
        return
    day=final.date().isoformat()
    if day!=recent_hk_day(now).isoformat():
        return
    skip=set(priority)
    interrupted={tag for tag, in db.execute(
        "SELECT tag FROM receipts WHERE tag LIKE 'minute/%' AND count<0 AND updated>?",
        (now.timestamp()-10800,))}
    ranked=[]
    for code,row in prices.items():
        tag=f"minute/{code}/{day}"
        if (code in skip or code not in listed or (listed[code] or FIRST)>day or
                tag in records or tag in interrupted or done.get(code,0)>=final.timestamp()):
            continue
        if not isinstance(row,list) or len(row)<8 or not isinstance(row[2],str):
            continue
        q=decode(code,row)
        if q.get("quote_date")!=day or not valid_price(q.get("volume")) or not valid_price(q.get("price")):
            continue
        ranked.append((-(valid_price(q.get("amount")) or 0),code))
    for _,code in sorted(ranked):
        yield f"minute/{code}/{day}", "minute", code, day, day


def jobs(db, now, listed):
    """At most one recovery per viewed stock per 5 minutes, then archival work."""
    records = ready(db, now)
    if "backoff" in records:
        return
    day = recent_hk_day(now).isoformat()
    end = last_completed("HK", now).date().isoformat()
    requested = [c for c in watched(now) if c in listed]
    mixed = [c for c in mixed_members(PUBLIC) if c in listed]
    priority = list(dict.fromkeys(requested + [c for c in WATCHED if c in listed] + mixed))
    active = trading(now)
    done = dict(db.execute("SELECT code,stamp FROM minutes WHERE day=?", (day,)))
    quoted = read_packet(PUBLIC / "hk.json")
    prices = quoted.get("items", {}) if quoted.get("day") == day else {}
    for code in priority:
        tag = f"minute/{code}/{day}"
        if code not in prices or tag in records:
            continue
        last = done.get(code)
        if last and (now.timestamp() - last < (300 if code in requested or day==end else 2700)):
            continue
        if last and not active and last >= last_completed("HK", now).timestamp() and day == end:
            continue
        if last and not active and day > end and code not in requested:
            continue
        yield tag, "minute", code, day, day
    yield from closing_jobs(db,now,listed,priority,prices,records)
    # A close can be queried only until the next trading session. Allow one
    # per pass ahead of the deep archive, then use any spare time at the end.
    rest=remaining_minutes(db,now,listed,priority,prices,records,done)
    first=next(rest,None)
    if first:
        yield first
    for code in dict.fromkeys([*priority, *listed]):
        for start, stop in periods(listed[code], end):
            tag = f"daily/{code}/{start}"
            if tag not in records:
                yield tag, "daily", code, start, stop
    yield from rest


def save_minutes(db, code, day, now, points):
    """A partial response must never displace earlier valid minutes."""
    previous=db.execute("SELECT points FROM minutes WHERE code=? AND day=?",(code,day)).fetchone()
    merged={}
    if previous:
        try:
            prior=json.loads(previous[0])
            for item in prior if isinstance(prior,list) else ():
                if (isinstance(item,list) and len(item)==2 and isinstance(item[0],str)
                        and item[0].startswith(day+"T") and valid_price(item[1])):
                    merged[item[0]]=item[1]
        except (TypeError,ValueError):
            pass
    merged.update(points)
    packed=json.dumps(sorted(merged.items()),separators=(",",":"))
    db.execute("INSERT OR REPLACE INTO minutes VALUES(?,?,?,?)",(code,day,now.timestamp(),packed))
    return len(merged)


def run_job(db, job, now):
    tag, kind, code, start, end = job
    try:
        if kind == "minute":
            counter=counter_code(code,end)
            points = minute_rows(remote(MINUTE+"hk"+counter[:5]), counter, now)
            if not points:
                raise ValueError("no minutes")
            with db:
                size=save_minutes(db,code,end,now,points)
                received(db,tag,now,size,285)
        else:
            rows = daily_fetch(code,start,end)
            if rows and rows[-1][1]==end and end==last_completed("HK",now).date().isoformat():
                current = read_packet(PUBLIC/"hk.json")
                item = (current.get("items") or {}).get(code)
                if current.get("day")==end and isinstance(item,list):
                    rows[-1] = bind_final_snapshot(rows[-1],decode(code,item),now)
            with db:
                db.executemany(INSERT_BAR, rows)
                if kind=="tail":
                    settled = bool(rows and rows[-1][1]==end)
                    received(db, tag, now, len(rows), 7*86400 if settled else 3600)
                else:
                    received(db, tag, now, len(rows), (150 if rows else 7)*86400)
        return True
    except (OSError, ValueError, KeyError, TypeError, AttributeError, TimeoutError) as exc:
        rejected = isinstance(exc,HTTPError) and exc.code in (401,403,429)
        with db:
            received(db, tag, now, -1, {"minute":900,"tail":3600}.get(kind,43200))
            if rejected:
                received(db, "backoff", now, -1, 21600)
        print(kind, code, type(exc).__name__, getattr(exc,"code",None), flush=True)
        return False


def run(seconds=46):
    now = shanghai_now()
    tick = monotonic()
    current = read_packet(PUBLIC / "catalog.json")
    listed = {r[0]:r[3] or FIRST for r in current.get("HK",[]) if HK_CODE.fullmatch(r[0])}
    if not listed or shutil.disk_usage(PRIVATE).free < 4_000_000_000:
        return
    with closing(sqlite3.connect(DB,timeout=3)) as db:
        db.executescript(SCHEMA)
        capture(db, now, listed)
        if not trading(now):
            snapshot=read_packet(PUBLIC/"hk.json")
            finish_unconfirmed(db,now,listed,snapshot)
            if repair_board(db,now,listed,snapshot):
                print("HK board restored from exchange closes",flush=True)
        if now.minute == 20:
            with db:
                db.execute("DELETE FROM minutes WHERE day<?", ((now.date()-timedelta(days=8)).isoformat(),))
                db.execute("DELETE FROM receipts WHERE retry<? AND (tag LIKE 'minute/%' OR tag LIKE 'tail/%' OR tag LIKE 'checked/%')",(now.timestamp()-86400,))
        good = failed = streak = 0
        for job in jobs(db, now, listed):
            delay = (3.2 if job[1] == "minute" else 6.3) if good+failed else 0
            if monotonic() + delay >= tick + seconds:
                break
            if delay:
                sleep(delay)
            if run_job(db,job,shanghai_now()):
                good += 1
                streak = 0
            else:
                failed += 1
                streak += 1
                if "backoff" in ready(db, now):
                    break
                if streak >= 3:
                    with db:
                        received(db,"backoff",shanghai_now(),-1,900)
                    break
        if good + failed:
            print("HK recovery", good, "retry", failed, flush=True)


if __name__ == "__main__":
    run()
