"""Dated Hong Kong and mainland stock directories and observed trading snapshots.

No page request contacts a provider. The scheduled worker rotates through the
HK list, with a separate short list of actively followed companies. The stock
master and onshore quotes already have a primary source on this server.
"""
from datetime import date, datetime, timedelta, time
import json
import math
import market_directory
import re
import sqlite3
import sys
from contextlib import closing
from time import monotonic, sleep
from urllib.request import Request, urlopen

from global_indices import SESSIONS, last_completed, session
from pipeline.calendar import shanghai_now
from hk_board_close import close_row, published_close
from pipeline.data_service import gate_state
from pipeline.stock_api import _Client, _Failure
from relay_common import STATE, relay_client
from relay_quotes import publish
from research_valuation import read_packet

PRIVATE = STATE / "equities"
PUBLIC = STATE / "quote-output" / "equities"
HK = SESSIONS["HK"]
QUOTE_URL = "https://qt.gtimg.cn/q="
HK_CODE = re.compile(r"[0-9]{5}\.HK")
A_CODE = re.compile(r"(?:(?:60|68)\d{4}\.SH|(?:00|30)\d{4}\.SZ|(?:4|8|92)\d{4,5}\.BJ)")
WATCHED = tuple(c + ".HK" for c in (
    "00700 09988 03690 01810 09618 09888 09999 01024 00981 09866 02015 09868 "
    "01211 09961 09992 09626 01093 00241 06618 00780 03888 09901 00268 00772 "
    "06060 03896 01114 09896 02018 02382 02318 03968 01398 00941 08883 00883 "
    "00005 00388 01299 00857 00001 00836 00823 00939 01876 02333 00175 00300 "
    "02518 02577 09660 02252 09922 09633 02628 01347 02800 03033 03067 03088 "
    "00762 00881 00669 01177 00688 01918 00285 00020 06690 06160 02269 01801 "
    "06862 09987 02020 02331 01044 01928 00992 09881 09927 06969 00386 00016"
).split())
QUOTE_KEYS = ("price", "change_pct", "quote_timestamp", "open", "high", "low",
              "previous_close", "volume", "amount", "market_cap", "turnover_rate",
              "hk_market_cap", "issued_shares", "hk_shares", "pe", "pb", "annual_yield")
CAT_KEYS = ("code", "name", "currency", "listed", "industry", "lot", "pinyin", "temporary_counter")
BATCH = 120
HK_UNITS = {"HKD":"港元", "USD":"美元", "CNY":"人民币元"}


def number(x, *, positive=False):
    try:
        if x is None or isinstance(x, bool):
            return None
        v = float(x)
    except (ValueError, TypeError, OverflowError):
        return None
    if math.isfinite(v) and 0 <= v < 1e18 and (v > 0 or not positive):
        return v
    return None


def text(x, length):
    if not isinstance(x, str) or len(x) > length or re.search(r"[\x00-\x1f<>]", x):
        return ""
    return x.strip()


def listed(raw):
    try:
        return datetime.strptime(str(raw), "%Y%m%d").date().isoformat()
    except (ValueError, TypeError):
        return None


def directory(rows, market):
    items = {}
    duplicates = set()
    for row in rows:
        code, name = row.get("ts_code"), text(row.get("name"), 72)
        pattern = A_CODE if market == "CN" else HK_CODE
        if (not name or not isinstance(code, str) or not pattern.fullmatch(code)
                or row.get("list_status", "L") != "L" or len(code.split(".")[0]) != (6 if market == "CN" else 5)):
            continue
        currency = "CNY" if market == "CN" else text(row.get("curr_type"), 4)
        lot = number(row.get("trade_unit"), positive=True)
        result = [code, name, currency, listed(row.get("list_date")), text(row.get("industry"), 32),
                  int(lot) if lot and lot.is_integer() else None,
                  text(row.get("cn_spell") or row.get("cnspell"), 64)]
        if code in items and result != items[code]:
            duplicates.add(code)
        items[code] = result
    return {code: value for code, value in items.items() if code not in duplicates}


class ListingClient(_Client):
    request_fields = {
        "hk_basic": "ts_code,name,market,list_status,list_date,trade_unit,curr_type,cn_spell",
        "stock_basic": "ts_code,name,industry,list_date,list_status,cnspell",
    }


def master(market, now):
    api = "hk_basic" if market == "HK" else "stock_basic"
    if gate_state(api)[0] > 0:
        return {}
    from relay_common import relay_guard
    with relay_guard():
        client = ListingClient("", {"max_requests": 1, "timeout_seconds": 10, "budget_seconds": 16}, now)
        return directory(client.request_primary(api, {"list_status": "L"}), market)


# HKEX trading arrangements e2988q_261214.htm and circular NOM/436/2026,
# appendix I. Only the exclusive replacement period maps to the issuer.
# Once parallel trading begins, do not mix the two counters or their volumes.
# https://www.hkex.com.hk/eng/market/sec_tradinfo/tradarng/tradarng_news/currentmonth/e2988q_261214.htm
# https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/HKSCC/2026/ce_HKSCC_NOM_436_2026.pdf#page=3
COUNTERS = {
    "01150.HK": ("2011-05-23", "2026-12-16", "2026-12-30", "02988.HK", "MILAN STATION", 2000, 5000)
}


def counter_code(code, day):
    rule = COUNTERS.get(code)
    return rule[3] if rule and rule[1] <= day <= rule[2] else code


def apply_counters(rows, day):
    """Keep the stable code for links, holding history, and accounts."""
    for code, (listed_at, begin, end, temporary, _, lot, new_lot) in COUNTERS.items():
        row = rows.get(code)
        if not row or len(row)<7 or row[3]!=listed_at:
            continue
        del row[7:]
        if begin<=day<=end and temporary not in rows:
            row[5]=lot
            row.append(temporary)
        elif end<day<="2027-01-21" and row[5] in (lot,10000):
            row[5]=new_lot


def counter_quotes(codes, listed_hk, day, fetch):
    """Only an explicitly mapped, same-session quote may replace an idle code."""
    keys={}
    for code in codes:
        raw=counter_code(code,day)
        if raw!=code and (raw in listed_hk or listed_hk[code][3]!=COUNTERS[code][0]):
            raw=code
        keys[raw]=code
    return {keys[c]:q for c,q in fetch(list(keys)).items()
            if c in keys and q.get("quote_date")==day}


def current_catalog(now, source=master):
    path = PUBLIC / "catalog.json"
    old = read_packet(path)
    stamp = now.date().isoformat()
    dates = dict(old.get("dates") or {})
    markets = {k: {row[0]: row for row in old.get(k, [])} for k in ("HK", "CN")}
    for market, minimum in (("HK", 1800), ("CN", 3800)):
        if dates.get(market, "") >= stamp:
            continue
        # Once populated, refresh masters out of trading hours only.
        if markets[market] and time(9, 5) < now.time() < time(16, 30):
            continue
        try:
            received = source(market, now)
        except _Failure as exc:
            print("listing", market, exc.code, flush=True)
            continue
        if len(received) >= max(minimum, len(markets[market]) * .92):
            markets[market] = received
            dates[market] = stamp
    if not markets["CN"]:
        rows = read_packet(PUBLIC.parent / "board-stock-quotes.json").get("stocks", [])
        markets["CN"] = directory([{"ts_code": r.get("id"), "name": r.get("name")} for r in rows], "CN")
    if not markets["HK"]:
        rows = read_packet(PUBLIC.parent / "valuation-history/catalog.json").get("items", [])
        markets["HK"] = directory([{"ts_code": r.get("code"), "name": r.get("name")}
                                   for r in rows if r.get("taxonomy") == "港股"], "HK")
    # The listing master sometimes labels every counter HKD, even when
    # the HKEX trading sheet explicitly publishes CNY or USD for its code.
    snapshot = read_packet(PRIVATE/"currencies.json")
    reported = snapshot.get("day") or ""
    if reported and reported<=stamp:
        for code,unit in snapshot.get("items",{}).items():
            row = markets["HK"].get(code)
            if row and (row[3] or "")<=reported and unit in ("USD","CNY"):
                row[2]=unit
    apply_counters(markets["HK"], recent_hk_day(now).isoformat())
    if any(row[1].startswith(("XD","XR","DR")) for row in markets["CN"].values()):
        market_directory.long_names(markets["CN"], read_packet(STATE / "sector-directory/stock-names.json"))
    if markets["CN"] or markets["HK"]:
        publish(path, {"schema": 1, "dates": dates, "fields": CAT_KEYS,
                       **{k: [v[c] for c in sorted(v)] for k, v in markets.items()}})
    return markets


def recent_hk_day(now):
    day = now.astimezone(HK).date()
    windows = session("HK", day)
    return (day if windows and now.astimezone(HK).time() >= windows[0][0]
            else last_completed("HK", now).date())


def trading(now):
    at = now.astimezone(HK)
    for start, end in session("HK", at.date()):
        if start <= at.time() and at <= datetime.combine(at.date(), end, HK) + timedelta(minutes=8):
            return True
    return False


def trade_stamp(raw, now, *, auction=False):
    if not isinstance(raw, str):
        return None
    try:
        stamp = datetime.strptime(raw, "%Y/%m/%d %H:%M:%S").replace(tzinfo=HK)
    except ValueError:
        return None
    windows = session("HK", stamp.date())
    if not windows or stamp > now or stamp.date() != recent_hk_day(now):
        return None
    # HKEX opening auction matches at a random time from 09:20 to 09:22.
    if auction and time(9,20) <= stamp.time() <= time(9,22):
        return stamp
    if not any(a <= stamp.time() <= b for a,b in windows):
        return None
    return stamp


def tick(fields, symbol, now):
    """Decode the quote and keep only time-matched values with explicit units."""
    if len(fields) < 38 or fields[2] != symbol:
        return None
    auction = (symbol.isdigit() and number(fields[6],positive=True) is not None
               and number(fields[37],positive=True) is not None)
    stamp = trade_stamp(fields[30], now, auction=auction)
    price, previous, opening, high, low = [number(fields[i], positive=True) for i in (3,4,5,33,34)]
    if not price or not stamp:
        return None
    q = {"price": price, "quote_timestamp": stamp.isoformat(timespec="seconds"),
         "quote_date": stamp.date().isoformat(), "provider": "tencent", "timestamp_quality": "source_reported"}
    if previous:
        change = round((price / previous - 1) * 100, 6)
        q.update(previous_close=previous, change_pct=change)
    if high and low and low <= price <= high:
        q.update(low=low, high=high)
        if opening and low <= opening <= high:
            q["open"] = opening
    amount = number(fields[37], positive=True)
    if symbol in ("HSI", "HSTECH"):
        # The TECH field is in HKD 10,000. HSI's field covers the exchange,
        # not its index members. Never put one series in the other's history.
        if amount:
            q["amount" if symbol == "HSTECH" else "exchange_amount"] = round(amount * 10000, 2)
        return q
    volume = number(fields[6], positive=True)
    if not volume or not volume.is_integer():
        return None
    q.update(volume=int(volume), volume_unit="share")
    if amount and low and high and low * .90 <= amount / volume <= high * 1.10:
        q["amount"] = amount
    if len(fields) > 70:
        def matches(shares, cap):
            return bool(shares and cap and shares.is_integer()
                        and abs(price * shares - cap * 1e8) <= max(10000,cap * 1e8 * .0001))
        issued,total = number(fields[69],positive=True),number(fields[45],positive=True)
        traded,local = number(fields[70],positive=True),number(fields[44],positive=True)
        if matches(issued,total):
            q.update(market_cap=round(price*issued,2),issued_shares=int(issued))
        if matches(traded,local) and (not issued or traded<=issued):
            q.update(hk_market_cap=round(price*traded,2),hk_shares=int(traded),
                     turnover_rate=round(volume/traded*100,5))
        # Some historical snapshots only report a single capital line.
        elif not issued and not local and matches(traded,total):
            q.update(market_cap=round(price*traded,2),turnover_rate=round(volume/traded*100,5))
        if len(fields)>75 and fields[75]=="HKD" and fields[63]=="GP":
            for pos,key in ((39,"pe"),(58,"pb")):
                if val:=number(fields[pos],positive=True):
                    q[key]=val
            amount_per_share=number(fields[72],positive=True)
            quoted=number(fields[47],positive=True)
            if amount_per_share and quoted and abs(amount_per_share*100/price-quoted) <= .012:
                q["annual_yield"]=quoted
    return q


def no_trade(fields, symbol, now):
    if (len(fields) < 38 or fields[2] != symbol or number(fields[6]) != 0
            or number(fields[37]) != 0 or number(fields[5]) != 0
            or not number(fields[4], positive=True)):
        return None
    try:
        stamp = datetime.strptime(fields[30], "%Y/%m/%d %H:%M:%S").replace(tzinfo=HK)
    except (TypeError, ValueError):
        return None
    if stamp > now or stamp.date() != recent_hk_day(now) or stamp.time() < time(9, 0):
        return None
    return {"quote_date": stamp.date().isoformat(), "no_trade": True, "previous_close": number(fields[4]),
            "quote_timestamp": stamp.isoformat(timespec="seconds")}


def parse_batch(raw, allowed, now, *, include_idle=False):
    quotes = {}
    conflicts = set()
    for line in raw.decode("gb18030", "replace").splitlines():
        found = re.fullmatch(r'v_r_hk(\d{5})="([^"]*)";?', line.strip())
        if not found:
            continue
        code = found[1] + ".HK"
        if code not in allowed:
            continue
        fields = found[2].split("~")
        q = tick(fields, found[1], now)
        if q is None and include_idle:
            q = no_trade(fields, found[1], now)
        if q:
            if code in quotes and quotes[code] != q:
                conflicts.add(code)
            quotes[code] = q
    return {c: q for c,q in quotes.items() if c not in conflicts}


def fetch_batch(codes):
    if not 0 < len(codes) <= BATCH or any(not HK_CODE.fullmatch(c) for c in codes):
        raise ValueError("invalid HK batch")
    params = ",".join("r_hk" + code[:5] for code in codes)
    req = Request(QUOTE_URL + params, headers={"Referer":"https://finance.qq.com/","User-Agent":"Mozilla/5.0"})
    with urlopen(req, timeout=5) as response:
        raw = response.read(540001)
        if len(raw) > 540000 or response.geturl() != req.full_url:
            raise ValueError("invalid quote response")
    return parse_batch(raw, set(codes), shanghai_now(), include_idle=True)


def encode(quote):
    return [quote.get(k) for k in QUOTE_KEYS]


def decode(code, row):
    values = {k: v for k,v in zip(QUOTE_KEYS, row) if v is not None}
    stamp = values.get("quote_timestamp")
    if stamp:
        values.update(id=code, quote_date=stamp[:10], volume_unit="share", timestamp_quality="source_reported",
                      provider="tencent" if code.endswith(".HK") else "stock_api")
    return values


def first_page(market, catalog, feed):
    """The same ranking and market totals as the full board in one small response."""
    from research_stock_board import INTERNET
    day = feed["day"]
    if not catalog or not isinstance(day,str) or listed(day.replace("-",""))!=day:
        return None
    items, idle = feed["items"], feed.get("no_trades") or {}
    fields = feed["fields"]
    idx = {key:fields.index(key) for key in ("amount","price","change_pct","quote_timestamp")}
    def valid(row):
        return (isinstance(row,(list,tuple)) and len(row)==len(fields)
                and str(row[idx["quote_timestamp"]]).startswith(day+"T")
                and number(row[idx["price"]],positive=True) is not None)
    clean = {c:r for c,r in items.items() if c in catalog and valid(r)}
    sheet = published_close(feed) if market == "HK" else {}
    closes = {c:r for c,r in sheet.get("items", {}).items() if c in catalog and close_row(c,r,fields,day)}
    clean.update(closes)
    if not clean:
        return None
    available = {code for code,row in idle.items() if code in catalog and code not in clean
                 and isinstance(row,(tuple,list)) and len(row)>=2 and str(row[0]).startswith(day+"T")}
    def order(code):
        x = clean[code][idx["amount"]] if code in clean else None
        # Quotes without turnover go last, ties keep catalogue order.
        rank = ({"CNY":1, "USD":2}.get(catalog[code][2],0)
                if market=="HK" and len(catalog[code])>2 else 0)
        return (x is None, rank, -x if type(x) in (int,float) and math.isfinite(x) else math.inf, code)
    def group(codes):
        top = sorted(codes,key=order)[:30]
        counts = [0,0,0]
        for c in codes:
            pct = clean[c][idx["change_pct"]] if c in clean else None
            if type(pct) in (int,float) and math.isfinite(pct):
                counts[0 if pct>0 else 2 if pct<0 else 1] += 1
        return {"rows":[catalog[c] for c in top], "total":len(codes),
                "counts":[*counts,len(available.intersection(codes))]}
    views = {market:group(catalog)}
    if market=="HK":
        views["internet"] = group(INTERNET.intersection(catalog))
    wanted = {r[0] for view in views.values() for r in view["rows"]}
    packet = {"schema":1, "market":market, "day":day, "fields":fields, "views":views,
              "as_of":max(r[idx["quote_timestamp"]] for r in clean.values()),
              "items":{c:clean[c] for c in sorted(wanted.intersection(clean))},
              "no_trades":{c:idle[c] for c in sorted(wanted.intersection(available))}}
    if closes:
        packet["hkex_total"] = len(closes)
    return packet


def publish_first(market,catalog,feed):
    if packet := first_page(market,catalog,feed):
        publish(PUBLIC/(market.lower()+"-first.json"),packet)


def rebuild_first():
    """Re-index only the two already-published feeds, without contacting upstream."""
    cat = read_packet(PUBLIC/"catalog.json")
    for market in ("CN","HK"):
        data = read_packet(PUBLIC/(market.lower()+".json"))
        if data and cat.get(market):
            publish_first(market,{row[0]:row for row in cat[market]},data)


def mainland(catalog):
    source = read_packet(PUBLIC.parent / "board-stock-quotes.json")
    day, rows = source.get("trade_date"), source.get("stocks", [])
    if not day or not rows:
        return
    items = {}
    for row in rows:
        code = row.get("id")
        stamp = row.get("quote_timestamp") or ""
        if (code not in catalog or stamp[:10] != day or row.get("quote_date") != day
                or not number(row.get("price"), positive=True)):
            continue
        items[code] = encode(row)
    if items and len(items) >= .8 * len(catalog):
        payload = {"schema":1, "day": day, "fields":QUOTE_KEYS,
                   "items":items, "as_of":max(v[2] for v in items.values())}
        publish(PUBLIC / "cn.json", payload)
        publish_first("CN",catalog,payload)


def store_minutes(changes, now):
    if not changes:
        return
    with closing(sqlite3.connect(PRIVATE / "ticks.sqlite3", timeout=3)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS ticks (
            code TEXT, minute TEXT, stamp TEXT, price REAL, PRIMARY KEY(code, minute)
        ) WITHOUT ROWID""")
        db.executemany("""INSERT INTO ticks VALUES(?,?,?,?) ON CONFLICT(code, minute) DO UPDATE SET
            stamp=excluded.stamp,price=excluded.price WHERE excluded.stamp > ticks.stamp""",
            ((code, q["quote_timestamp"][:16], q["quote_timestamp"], q["price"]) for code, q in changes.items()))
        db.execute("""CREATE TABLE IF NOT EXISTS valuation (
            code TEXT, day TEXT, stamp TEXT, body TEXT NOT NULL, PRIMARY KEY(code,day)
        ) WITHOUT ROWID""")
        keys=("pe","pb","annual_yield","hk_market_cap","turnover_rate")
        db.executemany("""INSERT INTO valuation VALUES(?,?,?,?) ON CONFLICT(code,day) DO UPDATE SET
                          stamp=excluded.stamp,body=excluded.body WHERE excluded.stamp>=valuation.stamp""",
                       ((code,q["quote_date"],q["quote_timestamp"],json.dumps({k:q[k] for k in keys if k in q}))
                        for code,q in changes.items() if any(k in q for k in keys)))
        if now.hour < 10 and now.minute < 2:
            db.execute("DELETE FROM ticks WHERE minute < ?", ((now.date()-timedelta(days=10)).isoformat(),))


def mixed_members(public):
    """HKD legs of currently published mainland cross-market indices.
    Read the small exchange directory only, without putting a changing
    constituent or a fixed asset count in the ticker configuration.
    """
    selected=set()
    for file in (public.parent/"sector-members").glob("*.[S][HZ].json"):
        if not re.fullmatch(r"\d{6}\.(?:SH|SZ)\.json",file.name):
            continue
        try:
            raw=file.read_bytes()
            if b'.HK"' not in raw:
                continue
            board=json.loads(raw)
        except (OSError,ValueError):
            continue
        if (not isinstance(board,dict) or board.get("code")!=file.name[:-5] or
                board.get("status")!="ready" or board.get("method")!="index_weight" or
                not isinstance(board.get("members"),list)):
            continue
        codes={r["code"] for r in board["members"] if isinstance(r,dict) and isinstance(r.get("code"),str)}
        if any(A_CODE.fullmatch(c) for c in codes):
            selected.update(c for c in codes if HK_CODE.fullmatch(c))
    return sorted(selected)


def rotate(codes, priority, cursor, batches):
    # Preserve at least two rotation batches even when several mixed indices
    # and recently opened stock pages share the priority list.
    hot = [c for c in dict.fromkeys(priority) if c in codes][:max(1,min(2,batches-2))*BATCH]
    rest = sorted(set(codes) - set(hot))
    todo = []
    n = min(len(rest), max(0, batches * BATCH - len(hot)))
    if rest:
        pos = cursor % len(rest)
        todo = (rest[pos:]+rest[:pos])[:n]
    all_codes = hot + todo
    return [all_codes[i:i+BATCH] for i in range(0,len(all_codes),BATCH)], (cursor+n) % max(1,len(rest))


def watched(now):
    popular = read_packet(PRIVATE / "interest.json")
    return [k for k,v in sorted(popular.items(), key=lambda kv:kv[1], reverse=True)
            if HK_CODE.fullmatch(k) and now.timestamp() - v < 300][:32]


def collect(now, *, seed=False, batches=4, fetch=fetch_batch):
    PRIVATE.mkdir(exist_ok=True, parents=True)
    catalog = current_catalog(now)
    try:
        market_directory.refresh(STATE, PUBLIC)
    except (OSError, ValueError, TypeError) as exc:
        print("local search index", type(exc).__name__, flush=True)
    mainland(catalog["CN"])
    listed_hk = catalog["HK"]
    if not listed_hk or not (trading(now) or seed):
        return
    start = monotonic()
    path = PUBLIC / "hk.json"
    prior = read_packet(path)
    state = read_packet(PRIVATE / "cursor.json")
    day = recent_hk_day(now).isoformat()
    items = dict(prior.get("items", {})) if prior.get("day") == day else {}
    idle = dict(prior.get("no_trades", {})) if prior.get("day") == day else {}
    groups, next_cursor = rotate(listed_hk, [*watched(now), *WATCHED, *mixed_members(PUBLIC)], state.get("offset",0), batches)
    changes = {}
    for i, codes in enumerate(groups):
        if monotonic() - start > (145 if seed else 19):
            break
        if i:
            sleep(.38)
        try:
            values = counter_quotes(codes,listed_hk,day,fetch)
        except (OSError, ValueError, TypeError, TimeoutError) as exc:
            print("HK response", type(exc).__name__,flush=True)
            if getattr(exc, "code", None) in (403,429):
                break
            continue
        for c,q in values.items():
            if c not in listed_hk or q.get("quote_date") != day:
                continue
            if q.get("no_trade"):
                if c not in items:
                    idle[c] = [q["quote_timestamp"], q["previous_close"]]
                continue
            idle.pop(c, None)
            entry = encode(q)
            if (not items.get(c) or entry[2] > items[c][2] or
                entry[2] == items[c][2] and len(entry)>len(items[c])) and entry[2][:10] >= (listed_hk[c][3] or ""):
                items[c] = entry
                changes[c] = q
    if changes or idle != prior.get("no_trades", {}):
        store_minutes(changes, now)
        payload = {"schema":1, "schema_version":1, "source":"hk_equity_quote",
                   "day":day, "fields":QUOTE_KEYS, "items":items,
                   "as_of":max((v[2] for v in items.values()), default=None), "no_trades":idle}
        # A late same-day seed can add true ticks but cannot undo a settlement.
        if prior.get("day") == day and (settled := published_close(prior, now)):
            payload["hkex_close"] = settled
        publish(path, payload)
        publish_first("HK",listed_hk,payload)
    publish(PRIVATE / "cursor.json", {"offset": next_cursor})
    print("HK",day,len(listed_hk),"quoted",len(items),"updated",len(changes),flush=True)


if __name__ == "__main__":
    seed = sys.argv[1:] == ["--seed"]
    collect(shanghai_now(), seed=seed, batches=28 if seed else 4)
