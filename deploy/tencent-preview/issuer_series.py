"""Accumulate CSI's dated valuations, price & total return index and product list.

Raw disclosures only. All estimates, and all links to individual funds, are
made downstream. Never align by row number, name fragment or similar ticker.
"""
from collections import Counter
from datetime import date, datetime, timedelta, time as clock
from pathlib import Path
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import gzip
import io
import json
import math
import re
import time

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now
from global_indices import session as overseas_session, last_completed
from relay_common import STATE
from relay_quotes import publish
from research_valuation import read_packet

ROOT = STATE/"asset-research/issuer-series"
CSI = "https://www.csindex.com.cn/csindex-home/"
TABLE = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/"
FIRST = "2014-01-01"  # one year for deriving trailing cash payments starting in 2015
SYMBOL = re.compile(r"(?:[A-Z]\d{5}|\d{6})")
PRICE = ("close","pe_ttm")
HEADERS = ["日期Date","指数代码Index Code","指数中文全称Chinese Name(Full)","指数中文简称Index Chinese Name",
           "指数英文全称English Name(Full)","指数英文简称Index English Name",
           "市盈率1（总股本）P/E1","市盈率2（计算用股本）P/E2","股息率1（总股本）D/P1","股息率2（计算用股本）D/P2"]
PRIORITY = ("930050","000300","000510","399986","000905","000016","000688","000852","000001","000922",
            "000015","399975","H30590","931151","931643","931637","930955","932000","000903","000680",
            "H30533","930604","H11136","930796","930709","931250","931573","931574","930914","930931","931233","931239",
            "930965","930967","931454","931722","932069","H11146","H11153","931755")


class Pause(Exception):
    pass


def stamp(value):
    try:
        if not isinstance(value,str) or not re.fullmatch(r"(?:\d{8}|\d{4}-\d\d-\d\d)",value):
            return ""
        d=date.fromisoformat(value) if len(value)==10 else date(int(value[:4]),int(value[4:6]),int(value[-2:]))
        return d.isoformat()
    except ValueError:
        return ""


def market_for(info):
    # Currency alone cannot identify the market. These RMB benchmarks
    # include listings on both Hong Kong and overseas exchanges.
    if info.get("code") in ("H30533","930604","H11136"):
        return "CROSS"
    if info.get("code")=="930796":
        return "GLOBAL"
    if (info.get("currency") in ("HKD","CNY") and
            (info.get("full") or "").startswith(("中证港股通","中证香港","中证国新港股通"))):
        return "HK"
    return "CN"


def session(d,market="CN"):
    if d<FIRST:
        return False
    if d<"2015":
        return date.fromisoformat(d).weekday()<5
    if market=="CN":
        return is_trading_day(d) is True
    day=date.fromisoformat(d)
    if market in ("CROSS","GLOBAL"):
        return bool(overseas_session("HK",day) or overseas_session("US",day)
                    or market=="GLOBAL" and is_trading_day(day))
    return bool(overseas_session(market,day))


def num(value,zero=False):
    if type(value) not in (float,int) or not math.isfinite(value) or value<0 or not (value or zero) or value>=1e8:
        return None
    return value


def raw(url):
    req=Request(url,headers={"User-Agent":"Mozilla/5.0 (MarketResearch)","Accept-Encoding":"gzip", "Referer":"https://www.csindex.com.cn/"})
    try:
        with urlopen(req,timeout=18) as resp:
            if resp.geturl()!=url:
                raise ValueError("unexpected redirect")
            data=resp.read(3200001)
            if len(data)<=3200000 and resp.headers.get("Content-Encoding")=="gzip":
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as decoded:
                    data=decoded.read(3200001)
    except HTTPError as e:
        if e.code in (401,403,429):
            raise Pause(str(e.code)) from e
        raise
    if len(data)>3200000:
        raise ValueError("oversized series")
    return data


def unpack(data):
    response=json.loads(data)
    if str(response.get("code")) in ("401","403","429"):
        raise Pause(response.get("code"))
    if str(response.get("code"))!="200" or response.get("success") is not True:
        raise ValueError("issuer unavailable")
    return response["data"]


def prices(rows,code,through,market="CN"):
    result={}
    name=""
    if not isinstance(rows,list):
        raise ValueError("invalid performance response")
    for row in rows:
        if row.get("indexCode")!=code:
            raise ValueError("unexpected performance ticker")
        d=stamp(row.get("tradeDate"))
        if not d or d>through or not session(d,market):
            continue
        close=num(row.get("close"))
        if close is None:
            continue
        name=row.get("indexNameCn") or name
        value=[close,num(row.get("peg"))]
        if result.setdefault(d,value)!=value:
            raise ValueError("conflicting issuer quotes")
    if not result or not isinstance(name,str) or not name or len(name)>90:
        raise ValueError("no price history")
    return name,result


def indicator(sheet,code,through,market="CN"):
    if sheet.ncols!=10 or not 2<=sheet.nrows<=5000 or sheet.row_values(0)!=HEADERS:
        raise ValueError("unexpected indicator layout")
    rows={}
    for i in range(1,sheet.nrows):
        day,symbol,*fields=sheet.row_values(i)
        if symbol!=code:
            raise ValueError("unexpected indicator code")
        d=stamp(day)
        if not d or d>through or not session(d,market):
            continue
        values=[num(v,j>=2) for j,v in enumerate(fields[-4:])]
        if not any(v is not None for v in values) or any(x is not None and x>100 for x in values[2:]):
            continue
        if rows.setdefault(d,values)!=values:
            raise ValueError("ambiguous indicator")
    if not rows:
        raise ValueError("no dated indicator")
    return rows


def gross_symbol(rows,base="",currency="CNY"):
    # Accept only the issuer’s own unique unhedged same-currency gross series.
    found=set()
    for row in rows:
        code=row.get("indexCode","")
        name=(row.get("indexNameEn") or "").strip().upper()
        cn=row.get("indexNameCn") or ""
        if not re.fullmatch(r"[A-Z0-9]{6,14}",code):
            continue
        if (base=="000001" and code=="000888" and name=="SSE TR" and cn=="上证收益" and currency=="CNY"):
            return code
        if currency not in ("CNY","HKD","USD"):
            continue
        if re.search(r"净|税后|对冲|美元|港币|港元|中间价|\b(?:NET|NTRI?|CPR|EUR|CAD|GBP|CNH|JPY|AUD|HEDGED)\b",cn+" "+name):
            continue
        if any(c!=currency and (c in code or re.search(r"\b"+c+r"\b",name)) for c in ("CNY","HKD","USD")):
            continue
        if not (re.search(r"\b(?:TRI|TOTAL RETURN)(?: INDEX)?$",name) or cn.endswith("全收益")):
            continue
        found.add(code)
    return next(iter(found)) if len(found)==1 else ""


def products(rows,code):
    result=[]
    for r in rows:
        if (r.get("indexCode")!=code or r.get("assetClass")!="股票" or r.get("coverage")!="境内"
                or not re.fullmatch(r"\d{6}",str(r.get("productCode",""))) or not stamp(r.get("inceptionDate"))):
            continue
        fields=[r.get(k) or "" for k in ("productCode","inceptionDate","fundName","fundManager","fundType","exchange")]
        if all(isinstance(s,str) and len(s)<200 for s in fields):
            result.append(fields)
    return result


def candidates(state):
    ranking=Counter()
    for r in read_packet(state/"request-usage/public-funds.json").get("funds",[]):
        rawcode=r.get("index_code") or ""
        code,_,market=rawcode.partition(".")
        if not SYMBOL.fullmatch(code):
            continue
        if market not in ("CSI","SH","SZ") or (market=="SZ" and not code.startswith("399")):
            continue
        if re.search("债|货币|存单|国库|REIT|期货|同业|黄金|现金管理",r.get("index_name") or "",re.I):
            continue
        ranking[code]+=1
    for r in read_packet(state/"quote-output/valuation-history/catalog.json").get("items",[]):
        if r.get("kind") not in ("index","sector"):
            continue
        if re.fullmatch(r"(?:000\d{3}\.SH|399\d{3}\.SZ)",r["code"]):
            ranking[r["code"][:6]]+=1
    return list(dict.fromkeys([*PRIORITY,*(k for k,_ in ranking.most_common())]))


def url_perf(code,start,end):
    return CSI+"perf/index-perf?"+urlencode(dict(indexCode=code,startDate=start.replace("-",""),endDate=end.replace("-","")))


def merge_known(saved,updates):
    for d,values in updates.items():
        before=saved.get(d,[None]*len(values))
        saved[d]=[v if v is not None else old for v,old in zip(values,before)]


def gather(cache, key, through, read):
    if not SYMBOL.fullmatch(key) or not stamp(through):
        raise ValueError("expected a dated official security")
    file=cache/"csi"/(key+".json")
    before=read_packet(file)
    if file.exists() and (before.get("code")!=key or not before.get("prices")):
        raise ValueError("invalid saved instrument")
    data={**before,"code":key}
    required=(date.fromisoformat(through)-timedelta(days=14)).isoformat()
    errors=[]
    def optional(label,load):
        try:
            load()
        except (OSError,HTTPException,ValueError,KeyError,TypeError,IndexError,AttributeError) as e:
            errors.append(label+":"+str(getattr(e,"code",type(e).__name__)))
    def identity():
        info=unpack(read(CSI+"indexInfo/index-basic-info/"+key))
        if info.get("indexCode")!=key or info.get("indexType")!="stock":
            raise ValueError("unexpected issuer identity")
        data.update(full=info.get("indexFullNameCn"),launch=stamp(info.get("publishDate")),
                    currency=info.get("currencyEn"))
    if not data.get("launch"):
        optional("information",identity)
    market=market_for(data)
    if not session(through,market):
        raise ValueError("non-session target")
    # Files originally filtered on mainland sessions lost valid HK dates.
    # Read the full pair once under the corrected calendar, preserving the
    # previous raw receipts until the replacement has also passed validation.
    migrate=data.get("calendar","CN")!=market
    old=data.setdefault("prices",{})
    if migrate or not old or max(old)<through:
        start=FIRST if migrate else min(max(old,default=FIRST),required)
        name,recent=prices(unpack(read(url_perf(key,start,through))),key,through,market)
        if migrate and len(recent)<.95*len(old):
            raise ValueError("incomplete calendar migration")
        merge_known(old,recent)
        data["name"]=name
    if migrate:
        for section in ("prices","gross","table"):
            saved=data.get(section,{})
            for d in tuple(saved):
                if not session(d,market):
                    del saved[d]
    def table():
        raw_table=read(TABLE+key+"indicator.xls")
        if not raw_table.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise ValueError("not an Excel indicator")
        try:
            import xlrd
        except ImportError as exc:
            raise ValueError("Excel reader unavailable") from exc
        try:
            book=xlrd.open_workbook(file_contents=raw_table)
        except xlrd.biffh.XLRDError as e:
            raise ValueError("unreadable indicator workbook") from e
        merge_known(data.setdefault("table",{}),indicator(book.sheet_by_index(0),key,through,market))
    if migrate or max(data.get("table",{}),default="")<through:
        optional("table",table)
    def mapping():
        rows=unpack(read(CSI+"index-list/queryByIndexCode/"+key))
        checked=products(rows,key)
        if checked or not data.get("products"):
            data["products"]=checked
        data["products_checked"]=through
    if data.get("products_checked","")<required:
        optional("products",mapping)
    def derivative():
        pair=gross_symbol(unpack(read(CSI+"perf/get-derivative-index?indexCode="+key)),key,data.get("currency"))
        if pair and pair!=key:
            data["gross_symbol"]=pair
        data["pair_checked"]=through
        data["pair_version"]=2
    if not data.get("gross_symbol") and (data.get("pair_checked","")<required or data.get("pair_version")!=2):
        optional("pair",derivative)
    def grosses():
        symbol=data["gross_symbol"]
        if not re.fullmatch("[A-Z0-9]{6,14}",symbol) or symbol==key:
            raise ValueError("invalid partner code")
        history=data.setdefault("gross",{})
        start=FIRST if migrate else min(max(history,default=FIRST),required)
        name,quotes=prices(unpack(read(url_perf(symbol,start,through))),symbol,through,market)
        if migrate and len(quotes)<.95*len(history):
            raise ValueError("incomplete gross calendar migration")
        history.update({d:q[0] for d,q in quotes.items()})
        data["gross_name"]=name
    if data.get("gross_symbol") and (migrate or max(data.get("gross",{}),default="")<through):
        optional("gross",grosses)
    if not any(e.startswith("gross:") for e in errors):
        data["calendar"]=market
    # The chart service can repeat the last close on a session for which
    # it has not computed values yet. Wait for independent confirmation.
    if through in old and len(old)>1 and through not in data.get("table",{}):
        prior=max((d for d in old if d<through),default=None)
        if prior and old[prior]==old[through] and prior<through==max(old):
            old.pop(through)
    data["through"]=through
    data["errors"]=errors
    publish(file,data)
    return data


def completed(data,through):
    return (not data["errors"] and max(data["prices"],default="")>=through and
            max(data.get("table",{}),default="")>=through and
            (not data.get("gross_symbol") or max(data.get("gross",{}),default="")>=through))


def collect(cache=ROOT, state=STATE, *, now=None, limit=800, deadline=5400, interval=1.5, keys=None, read=raw):
    """One bounded batch. Skip fresh entries, never probe again after a denial."""
    now=shanghai_now(now)
    asof=previous_trading_day(now.date(),include_today=now.time()>=clock(17,10))
    if not asof:
        return
    target=str(asof)
    queue=keys or candidates(state)
    start=last=time.monotonic()
    last-=interval
    stop=start+deadline
    def throttle(url):
        nonlocal last
        if time.monotonic()+interval>=stop:
            raise Pause("time")
        time.sleep(max(0,last+interval-time.monotonic()))
        last=time.monotonic()
        return read(url)
    log=cache/"check-csi.json"
    checks=read_packet(log)
    checked=checks.get("checked",{})
    retry=checks.get("retry_after")
    if retry and datetime.fromisoformat(retry)>now:
        print("Issuer paused until",retry,flush=True)
        return
    recent=str(asof-timedelta(days=21))
    n=ok=failures=0
    print("Issuer coverage",target,len(queue),"candidates",flush=True)
    for key in queue:
        if n>=limit or time.monotonic()>=stop:
            break
        entry=checked.get(key,{})
        if not SYMBOL.fullmatch(key):
            continue
        path=cache/"csi"/(key+".json")
        has_file=path.is_file()
        venue=entry.get("calendar") or market_for(read_packet(path) if has_file else {"code":key})
        through=target
        if venue=="HK":
            through=str(last_completed("HK",now).date())
        elif venue in ("CROSS","GLOBAL"):
            through=str(last_completed("US",now).date())
        if ((entry.get("asof","")>=through and entry.get("state")=="ok" and has_file and
             (venue=="CN" or entry.get("calendar")==venue)) or
                (entry.get("state")=="none" and entry.get("asof","")>recent)):
            continue
        try:
            data=gather(cache,key,through,throttle)
            result={"asof":through,"state":"ok" if completed(data,through) else "partial","price":len(data["prices"]),
                    "table":len(data.get("table",{})),"gross":len(data.get("gross",{})),
                    "funds":len(data.get("products",[])),"calendar":data.get("calendar")}
            print("issuer",key,data["name"],*list(result.values())[2:],*data["errors"],flush=True)
            failures=0
            ok+=1
        except Pause as e:
            print("issuer paused",str(e)[:25],flush=True)
            if str(e) in ("401","403","429"):
                until=shanghai_now()+timedelta(hours=1 if str(e)=="429" else 6)
                publish(log,{"target":target,"checked":checked,"retry_after":until.isoformat(timespec="seconds")})
            return
        except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,HTTPException) as e:
            none=not has_file and (str(e)=="no price history" or getattr(e,"code",0)==404)
            result={"asof":target,"state":"none" if none else "deferred"}
            failures=0 if none else failures+1
            print("issuer",key,result["state"],type(e).__name__,str(e)[:55],flush=True)
            if failures>=5:
                print("issuer paused after repeated failures",flush=True)
                break
        checked[key]=result
        n+=1
        publish(log,{"target":target,"checked":checked})
    print("Issuer batch",target,ok,n,round(time.monotonic()-start,1),flush=True)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--cache",type=Path,default=ROOT)
    parser.add_argument("--limit",type=int,default=800)
    parser.add_argument("--deadline",type=int,default=5400)
    opts=parser.parse_args()
    collect(opts.cache,limit=opts.limit,deadline=opts.deadline)
