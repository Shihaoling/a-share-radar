"""Validated daily and cross-sectional observations for long horizon charts."""
from collections import defaultdict
import math
import re

from global_indices import INDICES
from market_fundamentals import COLUMNS, AFTER_HOURS_SINCE, daily_totals
from pipeline.stock_api import _Failure
from valuation_history import stock_class
from cycle_history import FIELDS, valid_date, compact, unpack, pack

BAR = "ts_code,trade_date,close,pre_close,pct_chg,vol,amount,open,high,low"
REQUEST_FIELDS = {
    **COLUMNS,
    "daily_basic": "ts_code,trade_date,close,pe_ttm,pb,ps_ttm,dv_ttm,total_mv,circ_mv,turnover_rate",
    "daily": BAR+",ah_vol,ah_amount",
    "index_daily": BAR,
    "index_dailybasic": "ts_code,trade_date,pe,pe_ttm,pb,total_mv,float_mv,turnover_rate",
    "index_global": "ts_code,trade_date,close,open,high,low,pct_chg,pre_close,amount",
    "sw_daily": "ts_code,trade_date,close,open,high,low,vol,amount,pct_change,pe,pb,float_mv,total_mv",
    "ths_daily": "ts_code,trade_date,close,open,high,low,vol,pre_close,pct_change,turnover_rate,total_mv,float_mv",
    "fund_daily": BAR,
    "fund_nav": "ts_code,ann_date,nav_date,unit_nav,accum_nav,net_asset",
}
CODE = re.compile(r"(?:\d{6}R?\.(?:SH|SZ|BJ|TI|SI|OF)|HSI|HKTECH|HKAH|SPX|DJI|IXIC)")
EXCHANGES = ("margin","daily_info","sz_daily_info")
MIN_SAMPLES = (("2023",1800,2300), ("2021",1350,1700), ("2018",980,1500), ("2015",500,700))


def num(x, *, signed=False, positive=False):
    if type(x) not in (float,int) or not math.isfinite(x) or abs(x)>1e20:
        return
    if (not signed and x < 0) or (positive and x <= 0):
        return
    return x


def normalize_date(value):
    if isinstance(value,str) and len(value)==8 and value.isascii() and value.isdigit():
        return value[:4]+"-"+value[4:6]+"-"+value[6:]
    return ""


def scaled(value, scale):
    return round(value * scale, 6) if value is not None else None


def observations(feed, row, day, code):
    """Dates and currency units stay unambiguous across providers."""
    if feed=="fund_nav":
        nav = num(row.get("unit_nav"),positive=True)
        if not nav:
            return
        return [day,nav,num(row.get("accum_nav"),positive=True),num(row.get("net_asset"),positive=True)]
    close = num(row.get("close"),positive=True)
    if feed != "index_dailybasic" and not close:
        return
    previous = num(row.get("pre_close"),positive=True)
    change = num(row.get("pct_chg",row.get("pct_change")),signed=True)
    if previous and close:
        derived = (close/previous-1)*100
        if change is None:
            change = round(derived,6)
        elif abs(derived-change)>.12:
            # A split or rounding anomaly cannot be corrected from the raw prices.
            change = None
    vscale,ascale = (10000,10000) if feed=="sw_daily" else (100,1000)
    cap_scale = .0001 if feed in ("sw_daily","daily_basic") else .00000001
    high,low = (num(row.get(k),positive=True) for k in ("high","low"))
    opening = num(row.get("open"),positive=True)
    if not (close and high and low and low<=close<=high):
        opening = low = high = None
    elif opening and not low<=opening<=high:
        opening = None
    amount = scaled(num(row.get("amount")),ascale)
    # Only the Hang Seng TECH series has a confirmed member turnover unit.
    # HSI volumes in quote feeds can refer to the entire HKEX.
    if feed=="index_global":
        amount = scaled(num(row.get("amount"),positive=True),10000) if code=="HKTECH" else None
    values = {"close":close,"previous_close":previous,"change_pct":change,
              "open":opening,"high":high,"low":low,"amount":amount,
              "volume":scaled(num(row.get("vol")),vscale),
              # Historical observations only. Screening/ranking still uses
              # the positive universe. A loss is not a missing disclosure.
              "pe_ttm":num(row.get("pe_ttm"),signed=True) or None,
              "pe":num(row.get("pe"),signed=True) or None,
              "ps_ttm":num(row.get("ps_ttm"),positive=True),"pb":num(row.get("pb"),signed=True),
              "turnover_rate":num(row.get("turnover_rate")),"dv_ttm":num(row.get("dv_ttm")),
              "market_cap":scaled(num(row.get("total_mv"),positive=True),cap_scale),
              "float_mv":scaled(num(row.get("float_mv",row.get("circ_mv")),positive=True),cap_scale)}
    result = [day]+[values.get(k) for k in FIELDS[feed]]
    return result if any(v is not None for v in result[1:]) else None


def normalize(feed, raw, first, last, *, symbol="", today=None):
    days, conflicts = {}, set()
    market = "NAV" if feed=="fund_nav" else INDICES.get(symbol,("","CN"))[1]
    for record in raw:
        code = record.get("ts_code")
        if not isinstance(code,str) or not CODE.fullmatch(code):
            continue
        if symbol and code!=symbol:
            raise _Failure("unexpected_symbol")
        d = normalize_date(record.get("nav_date" if feed=="fund_nav" else "trade_date"))
        if not first<=d<=last:
            raise _Failure("unexpected_cycle_date")
        if not valid_date(d,market):
            continue
        filed = record.get("ann_date")
        if feed=="fund_nav" and filed and not d<=normalize_date(filed)<=(today or last):
            continue
        point = observations(feed,record,d,code)
        if not point:
            continue
        if days.setdefault((code,d),point)!=point:
            conflicts.add((code,d))
    result = defaultdict(list)
    for pair in sorted(days):
        if pair not in conflicts:
            result[pair[0]].append(days[pair])
    return result


def components(feed, day):
    """Use the historical exchange classifications. No synthetic STAR or BSE."""
    if feed=="margin":
        return ("SSE","SZSE","BSE") if day >= "2023-02-13" else ("SSE","SZSE")
    if feed=="daily_info":
        return ("SH_A","SH_STAR") if day >= "2019-07-22" else ("SH_A",)
    return ("主板A股","中小板","创业板") if day < "2021-04-06" else ("主板A股","创业板")


def sheets(feed, raw, first, last):
    sections = defaultdict(dict)
    for record in raw:
        day=normalize_date(record.get("trade_date"))
        if not first<=day<=last or not valid_date(day):
            continue
        key=(record.get("exchange_id" if feed=="margin" else "ts_code") or "").strip()
        if feed=="sz_daily_info":
            key={"创业板A股":"创业板","中小板A股":"中小板","中小企业板":"中小板"}.get(key,key)
        if key not in components(feed,day):
            continue
        if feed=="margin":
            values = {"financing_balance":num(record.get("rzye"))}
        else:
            prefix,scale=("sh_",1e8) if feed=="daily_info" else ("sz_",1)
            values={prefix+name:scaled(num(record.get(src),positive=True),scale)
                    for name,src in (("amount","amount"),("volume","vol"),("market_cap","total_mv"))}
        if sections[day].setdefault(key,values)!=values:
            raise _Failure("conflicting_exchange_sheet")
    result={}
    for day,entries in sections.items():
        keys=components(feed,day)
        if any(k not in entries for k in keys):
            continue
        totals={}
        for field in entries[keys[0]]:
            cells=[entries[k][field] for k in keys]
            if all(x is not None for x in cells):
                totals[field]=round(math.fsum(cells))
        if totals:
            result[day]=totals
    return result


def crossed(feed, raw, day):
    """Low floor detects an absent exchange even before the 2015 trading peak."""
    sh,sz = next((a,b) for first,a,b in MIN_SAMPLES if day>=first)
    codes=set()
    market_rows=[]
    counts=defaultdict(int)
    for row in raw:
        code=row.get("ts_code")
        if not isinstance(code,str) or stock_class(code)!="A股":
            continue
        if code in codes or row.get("trade_date")!=day.replace("-",""):
            raise _Failure("conflicting_cross_section")
        codes.add(code)
        counts[code[-2:]]+=1
        if code.endswith((".SZ",".SH")):
            market_rows.append(row)
    if counts["SH"]<sh or counts["SZ"]<sz:
        raise _Failure("incomplete_cross_section")
    return _market_totals(feed,raw,day,market_rows,counts,sh,sz)


def _market_totals(feed,raw,day,market_rows,counts,sh,sz):
    """Called after either the usual count gate or paired exchange reconciliation."""
    if feed=="daily_basic":
        summary=daily_totals(raw,day)
        if summary["stock_counts"]["SH"]<sh or summary["stock_counts"]["SZ"]<sz:
            raise _Failure("incomplete_cap_section")
        result={k:summary[k] for k in ("pe_ttm","dividend_yield","float_market_cap","pb","below_book_pct")
                if summary.get(k) is not None}
        if day>="2021-11-15" and summary["stock_counts"].get("BJ",0) >= 20:
            result["bj_market_cap"]=summary["bj_market_cap"]
        result.update(sh_count=counts["SH"],sz_count=counts["SZ"])
        return result
    result={"daily_sh":counts["SH"],"daily_sz":counts["SZ"]}
    if all(num(r.get("pct_chg"),signed=True) is not None for r in market_rows):
        result["advances"]=sum(r["pct_chg"]>0 for r in market_rows)
    for name,field,scale in (("amount","amount",1000),("volume","vol",100)):
        fields=[field]+(["ah_"+field] if day>=AFTER_HOURS_SINCE else [])
        values=[num(r.get(f)) for f in fields for r in market_rows]
        if all(x is not None for x in values):
            result["daily_"+name]=round(math.fsum(values)*scale)
    return result


def save_market(db,feed,values):
    db.executemany("INSERT OR REPLACE INTO market VALUES(?,?,?)",
                   ((day,feed,compact(row)) for day,row in values.items()))


def save_parts(db,feed,batch,values):
    db.executemany("INSERT OR REPLACE INTO parts VALUES(?,?,?,?)",
                   ((code,feed,batch,pack(series)) for code,series in values.items() if series))


def pending(db,feed,tag,stamp,values):
    if values:
        db.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?,?)",(feed,tag,stamp,pack(values)))


def flush(db, feed, *, limit=28, all_rows=False):
    """Group cross-sections per symbol before committing to avoid random disk I/O."""
    blocks=db.execute("SELECT tag,created,body FROM pending WHERE feed=? ORDER BY created LIMIT ?",
                      (feed,limit)).fetchall()
    if not blocks or (len(blocks)<limit and not all_rows):
        return 0
    grouped=defaultdict(list)
    for tag,stamp,blob in blocks:
        for code,rows in unpack(blob).items():
            grouped[code].extend(rows)
    save_parts(db,feed,max(x[1] for x in blocks),grouped)
    db.executemany("DELETE FROM pending WHERE feed=? AND tag=?",((feed,t) for t,_,_ in blocks))
    return len(blocks)
