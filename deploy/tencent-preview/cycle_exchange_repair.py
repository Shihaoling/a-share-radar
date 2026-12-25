"""Fill isolated missing SZSE A-share sections from the exchange overview.

The public report rounds to 0.01 hundred-million yuan. It does not report
volume. Its other 'quantity' column is the count of listed securities.
Never combine a B-share-inclusive figure with an A-share aggregate.
"""
from datetime import timedelta
from decimal import Decimal
from html import unescape
import json
import re
from urllib.parse import urlencode
from urllib.request import Request,urlopen

from cycle_history import compact,valid_date

FEED = "szse_overview"
ORIGIN = "https://www.szse.cn/"
REFERER = ORIGIN+"market/overview/index.html"
BOARD = ("主板A股","主板B股","创业板A股")
COLUMNS = {"cjje":"成交金额(亿元)","sjzz":"总市值(亿元)"}


def fetch(day):
    params = dict(SHOWTYPE="JSON",CATALOGID="1803_sczm",TABKEY="tab1",txtQueryDate=day)
    url = ORIGIN+"api/report/ShowReport/data?"+urlencode(params)
    headers = {"Referer":REFERER,"User-Agent":"Mozilla/5.0 (compatible; MarketResearch/1.0)"}
    with urlopen(Request(url,headers=headers),timeout=4) as r:
        if r.geturl()!=url:
            raise ValueError("unexpected source")
        raw = r.read(450001)
    if len(raw)>450000:
        raise ValueError("oversized report")
    return json.loads(raw)


def money(value):
    text = str(value).strip()
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d{1,7})\.\d{2}",text):
        raise ValueError("unexpected monetary field")
    return int(Decimal(text.replace(",",""))*100_000_000)


def extract(doc, day):
    if not valid_date(day) or day<"2021-04-06":
        raise ValueError("unsupported sections")
    tab, = (t for t in doc if t["metadata"]["tabkey"]=="tab1")
    meta = tab["metadata"]
    dates = [v["defaultValue"] for v in meta["conditions"] if v["name"]=="txtQueryDate"]
    if dates!=[day] or meta["name"]!="证券类别统计":
        raise ValueError("report date or table mismatch")
    for col,label in COLUMNS.items():
        if re.sub(r"(?:<br\s*/?>|\s)","",meta["cols"][col])!=label:
            raise ValueError("currency unit mismatch")
    rows = {}
    for record in tab["data"]:
        name = unescape(record["lbmc"]).strip()
        if name not in BOARD and name!="股票":
            continue
        if name in rows:
            raise ValueError("duplicate section")
        rows[name] = {c:money(record[c]) for c in COLUMNS}
        rows[name]["count"] = int(record["zqsl"])
    if set(rows)!={*BOARD,"股票"} or sum(rows[k]["count"] for k in BOARD)!=rows["股票"]["count"]:
        raise ValueError("missing section")
    for c in COLUMNS:
        if abs(sum(rows[k][c] for k in BOARD)-rows["股票"][c])>2_000_000:
            raise ValueError("report total differs")
        if not all(rows[k][c]>0 for k in ("主板A股","创业板A股")):
            raise ValueError("empty A-share section")
    return {name:rows["主板A股"][c]+rows["创业板A股"][c]
            for name,c in (("sz_amount","cjje"),("sz_market_cap","sjzz"))}


def step(db, now, *, read=fetch):
    """After the primary archive has passed a date, at most one public report."""
    ts = int(now.timestamp())
    cutoff = (now.date()-timedelta(days=5)).isoformat()
    row = db.execute("""
        SELECT day FROM market AS sh WHERE feed='daily_info'
         AND day BETWEEN '2021-04-06' AND ?
         AND day < (SELECT max(day) FROM market WHERE feed='sz_daily_info')
         AND EXISTS (SELECT 1 FROM receipts WHERE tag LIKE 'sz_daily_info//____-__-__/____-__-__'
                    AND status='ok' AND substr(tag,-21,10)<=sh.day AND substr(tag,-10)>=sh.day)
         AND NOT EXISTS (SELECT 1 FROM market WHERE day=sh.day AND feed IN ('sz_daily_info',?))
         AND NOT EXISTS (SELECT 1 FROM receipts WHERE tag=?||'/'||sh.day AND retry>?)
        ORDER BY day LIMIT 1""",(cutoff,FEED,FEED,ts)).fetchone()
    if not row or not valid_date(row[0]):
        return
    day = row[0]
    try:
        values = extract(read(day),day)
    except (OSError,ValueError,TypeError,KeyError):
        values = None
    with db:
        if values:
            db.execute("INSERT OR IGNORE INTO market VALUES(?,?,?)",(day,FEED,compact(values)))
        status = "ok" if values else "unconfirmed"
        db.execute("INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)",
                   (FEED+"/"+day,ts,ts+(86400*365 if values else 86400),int(bool(values)),status))
    print("SZSE overview",day,status,flush=True)
