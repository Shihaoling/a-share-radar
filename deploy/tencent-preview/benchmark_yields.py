"""Build dated benchmark curves, keeping issuer numbers and estimates separate."""
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sqlite3
import zlib
from statistics import median

from cycle_history import valid_date, pack, unpack, sqlite_read
from issuer_series import ROOT, SYMBOL, num, stamp, market_for, session
from relay_common import STATE
from research_valuation import read_packet


def prior_year(iso):
    d=date.fromisoformat(iso)
    try:
        return d.replace(year=d.year-1).isoformat()
    except ValueError:
        return d.replace(year=d.year-1,day=28).isoformat()


def cash_proxy(series):
    """Gross return uses the *opening ex-dividend reference*, per CSI 300 §4.6.
    Attribute movements in price/TR to cash only for a verified, like-currency
    pair. Keep signed rounding residuals to avoid summing a daily positive bias.
    A failed date check invalidates every 12-month interval crossing that break.
    """
    if not series.get("gross_symbol") or not series.get("gross") or not series.get("launch"):
        return {}
    prices=series["prices"]
    gross=series["gross"]
    market=market_for(series)
    days=sorted(d for d in prices.keys() & gross.keys() if session(d,market))
    sums=[0.]
    prior=""
    boundary=0
    result={}
    for i,d in enumerate(days):
        price,tri=prices[d][0],gross[d]
        cash=0.
        if prior:
            a,b=prices[prior][0],gross[prior]
            cash=a-price*b/tri
            gap=(date.fromisoformat(d)-date.fromisoformat(prior)).days
            # Coverage checks on both instruments, not merely the intersection.
            tol=.012*(1+a/b)
            if (cash < -tol or cash>a*.05 or gap>13 or
                    (gap>1 and any((day:=str(date.fromisoformat(prior)+timedelta(days=off))) in prices or
                                  day in gross or session(day,market) for off in range(1,gap)))):
                cash=0.
                boundary=i
        sums.append(sums[-1]+cash)
        prior=d
        if d<max("2015-01-01",series["launch"]):
            continue
        anniversary=prior_year(d)
        j=bisect_right(days,anniversary)-1
        if j<boundary or i-j<210:
            continue
        v=(sums[i+1]-sums[j+1])*100/price
        if .01<=v<=30:
            result[d]=round(v,4)
    return result


def compare(series,estimated):
    return {d:round(estimated[d]-row[3],4) for d,row in series.get("table",{}).items()
            if d in estimated and row[3] is not None}


def series_for(data):
    """[day, rolling PE, yield, PE anchor?, yield method?]. Blank origin=issuer.
    'TR' is the implied cash return, a date is the most recent raw anchor.
    No estimate may ever serve as an anchor for a later observation.
    """
    code=data["code"]
    spx=code=="SPX" and data.get("source")=="SSGA" and data.get("currency")=="USD"
    if not (spx or SYMBOL.fullmatch(code)) or not data.get("name"):
        raise ValueError("invalid benchmark")
    prices=data["prices"]
    table=data.get("table",{})
    implied=cash_proxy(data)
    errors=compare(data,implied)
    recent=sorted(errors)[-20:]
    cni=data.get("source")=="CNI"
    # SZSE publishes each exact pair in the corresponding methodology.
    # No issuer D/P2 is available for these pairs. Publish the implied
    # yield as a distinct *estimate* only after a full daily overlap.
    accepted=cni and len(implied)>=210
    quality=dict(accepted=True,source="published_pair") if accepted else {}
    if len(recent)>=8:
        deviations=[abs(errors[d]) for d in recent]
        scale=median(table[d][3] for d in recent)
        mid,peak=round(median(deviations),4),max(deviations)
        accepted=mid<=max(.15,.15*scale) and peak<=max(.25,.22*scale)
        quality=dict(first=recent[0],last=recent[-1],count=len(recent),
                     median_pp=mid,max_pp=peak,accepted=accepted)
    market="US" if spx else market_for(data)
    rows=[]
    last_pe=last_dv=None
    for d in sorted(set(prices)|set(table)):
        if not valid_date(d,"NAV") or not session(d,market):
            continue
        quote=prices.get(d,[None,None])
        price,pe=num(quote[0]),num(quote[1])
        dv=num(table.get(d,[None]*4)[3],zero=True)
        anchor=method=None
        if pe is not None:
            last_pe=(d,price,pe) if price else None
        elif (price and last_pe and (date.fromisoformat(d)-date.fromisoformat(last_pe[0])).days<=12
              and .8<=price/last_pe[1]<=1.2):
            anchor=last_pe[0]
            pe=round(last_pe[2]*price/last_pe[1],4)
        if dv is not None:
            last_dv=(d,price,dv) if price else None
        elif accepted and d in implied:
            dv,method=implied[d],"TR"
        elif (price and last_dv and (date.fromisoformat(d)-date.fromisoformat(last_dv[0])).days<=12
              and .8<=price/last_dv[1]<=1.2):
            method=last_dv[0]
            dv=round(last_dv[2]*last_dv[1]/price,4)
        if (pe is not None or dv is not None):
            rows.append([d,pe,dv,anchor,method])
    return dict(code=code,name=data['name'],launch=data.get('launch') or "",
                source="SSGA" if spx else "CNI" if cni else "CSI",pair=data.get("gross_symbol") if accepted else None,
                check=quality,rows=rows)


def corporate(s):
    return re.sub(r"(?:基金管理|基金|资产管理)?(?:股份|有限责任|有限)?公司$","",s or "").strip()


def share_family(r):
    match=re.fullmatch(r"(.{3,})[-－]([ABCDEIY])",r.get("name",""))
    if not match or not stamp(r.get("found_date")) or not r.get("manager"):
        return None
    return (r["manager"],r["found_date"],r.get('category'),r.get('style'),match[1])


def resolve(funds,tickers,products):
    """Connect only explicit tracking codes or issuer-listed products.
    Sibling share classes require the same management company, inception,
    fund type and *exact* class-stripped name. Conflicts always remain empty.
    """
    from cni_yields import PAIRS
    families=defaultdict(set)
    classes=defaultdict(list)
    links={}
    for code,r in funds.items():
        if not re.fullmatch(r"\d{6}\.(?:SH|SZ|OF)",code):
            continue
        family=share_family(r) if code.endswith(".OF") else None
        if family:
            classes[family].append(code)
        direct=(r.get("index_code") or "")
        declared=direct.partition(".")[0]
        if declared=="399300":
            declared="000300"
        elif declared=="399905":
            declared="000905"
        accepted=set()
        if direct=="SPX.OTH" and "SPX" in tickers and code.endswith((".SH",".SZ")):
            if r.get("index_name") in ("标普500","标普500指数"):
                accepted.add("SPX")
        elif declared in PAIRS:
            # Identical digits in another provider's namespace are not a match.
            if direct!=declared+('.SZ' if declared.startswith('399') else '.CNI'):
                continue
            if declared in tickers:
                accepted.add(declared)
        elif direct and re.fullmatch(r"(?:[A-Z]\d{5}|\d{6})\.(?:CSI|SH|SZ)",direct):
            if declared in tickers and (not direct.endswith('.SZ') or direct.startswith('399')):
                accepted.add(declared)
        for key,issued,manager,exchange in products.get(code[:6],()):
            if key not in tickers or direct and declared!=key:
                continue
            if not stamp(issued) or stamp(issued)!=stamp(r.get('found_date')):
                continue
            if code.endswith(".OF"):
                if exchange not in ('','-','场外') or not manager or corporate(r.get("manager"))!=corporate(manager):
                    continue
            elif exchange!={"SH":"上海证券交易所","SZ":"深圳证券交易所"}[code[-2:]]:
                continue
            accepted.add(key)
        if family:
            families[family].update(accepted)
        if len(accepted)==1:
            links[code]=(next(iter(accepted)),"link" if direct else "product")
    for name,shares in classes.items():
        matches=families[name]
        if len(matches)==1:
            symbol=next(iter(matches))
            for code in shares:
                if code not in links and not funds[code].get("index_code") and not products.get(code[:6]):
                    links[code]=(symbol,"class")
    return links

def us_benchmark(state):
    """SPX index characteristics published by the SPY sponsor, never SPY's own yield.

    Join US trading dates only. Keep independent anchors for the ordinary
    (not FY1) P/E and the indicated dividend yield. Omit unanchored history.
    """
    from cycle_history import disclosed_metrics, read_series
    metrics=disclosed_metrics(state,"SPX")
    if not metrics:
        return None
    values={m["key"]:{p["date"]:v for p in m["points"]
                       if valid_date(p["date"],"US") and
                       (v:=num(p.get("value"),zero=m["key"]=="disclosed_yield")) is not None}
            for m in metrics}
    pe=values.get("pe",{})
    yields=values.get("disclosed_yield",{})
    if not pe and not yields:
        return None
    start=min((*pe,*yields))
    prices={}
    path=state/"asset-research/cycles/cycles.sqlite3"
    if path.is_file():
        try:
            with closing(sqlite_read(path)) as db:
                market,_=read_series(db,"index","SPX")
            prices={d:[v,pe.get(d)] for d,row in market.items()
                    if d>=start and valid_date(d,"US") and (v:=num(row.get("close")))}
        except (OSError,ValueError,zlib.error,sqlite3.Error):
            pass
    for d,v in pe.items():
        prices.setdefault(d,[None,v])
    table={d:[None,None,None,v] for d,v in yields.items()}
    return dict(code="SPX",name="标普500",source="SSGA",currency="USD",prices=prices,table=table)


ISSUER_CODE = re.compile(r"(?:[A-Z][0-9]{5}|[0-9]{6})\.(?:CSI|CNI)")


def issuer_metadata(ticker, item):
    """Directory for issuer-only curves. A tracking product is never a quote."""
    source, name, rows = item.get("source"), item.get("name"), item.get("rows")
    if (source not in ("CSI","CNI") or item.get("code") != ticker or not SYMBOL.fullmatch(ticker)
            or not isinstance(name,str) or not 1 <= len(name.strip()) <= 90 or re.search(r"[\x00-\x1f<>]",name)
            or not isinstance(rows,list) or not 1 <= len(rows) <= 5500):
        return None
    return [ticker+"."+source, name.strip()]


def reference_directory(path):
    """New archives contain the small directory. Read older archives once per revision."""
    with closing(sqlite_read(path)) as conn:
        row=conn.execute("SELECT body FROM facts WHERE name='index_directory'").fetchone()
        if row:
            return json.loads(row[0])
        return [entry for key,blob in conn.execute("SELECT ticker,body FROM benchmarks ORDER BY ticker")
                if (entry:=issuer_metadata(key,unpack(blob)))]


def publish_benchmarks(root=ROOT,state=STATE):
    from tempfile import TemporaryDirectory
    funds={}
    for f in ("public-funds.json","public-otc-funds.json"):
        rows=read_packet(state/"request-usage"/f).get("funds")
        if not rows:
            raise ValueError("missing fund directory")
        funds.update((r["code"],r) for r in rows)
    tickers=set()
    directory=[]
    products=defaultdict(list)
    counts=Counter()
    dest=root/"benchmarks.sqlite3"
    with TemporaryDirectory(prefix=".series-",dir=root) as folder:
        tmp=Path(folder)/dest.name
        with closing(sqlite3.connect(tmp)) as db:
            db.executescript("""
                CREATE TABLE benchmarks(ticker TEXT PRIMARY KEY,body BLOB NOT NULL) WITHOUT ROWID;
                CREATE TABLE links(code TEXT PRIMARY KEY,ticker TEXT NOT NULL,basis TEXT NOT NULL) WITHOUT ROWID;
                CREATE TABLE facts(name TEXT PRIMARY KEY,body TEXT NOT NULL) WITHOUT ROWID;
            """)
            for f in sorted((root/'csi').glob('*.json'))+sorted((root/'cni').glob('*.json')):
                data=read_packet(f)
                symbol=f.stem
                if data.get('code')!=symbol or not data.get("prices"):
                    raise ValueError("missing local series")
                if not data.get("launch") or data.get("currency") not in ("CNY","HKD","USD"):
                    continue
                if f.parent.name=='cni':
                    from cni_yields import augment
                    if symbol in tickers:
                        continue
                    augment(data,state)
                item=series_for(data)
                rows=item["rows"]
                if not rows:
                    continue
                db.execute("INSERT INTO benchmarks VALUES (?,?)",(symbol,pack(item)))
                tickers.add(symbol)
                if entry:=issuer_metadata(symbol,item):
                    directory.append(entry)
                for code,issued,name,manager,_,venue in data.get('products',[]):
                    products[code].append((symbol,issued,manager,venue))
                counts["tickers"]+=1
                counts["gross_accepted"]+=bool(item["pair"])
                for d,pe,dv,a,m in rows:
                    if pe is not None:
                        counts["pe_estimated" if a else "pe_raw"]+=1
                    if dv is not None:
                        counts["dv_estimated" if m else "dv_raw"]+=1
            # Never map a Nasdaq-100 fund to the Nasdaq Composite, or use
            # the ETF share price as a substitute for the benchmark close.
            if any(r.get("index_code")=="SPX.OTH" for r in funds.values()):
                us=us_benchmark(state)
                spx=series_for(us) if us else None
                if dest.exists():
                    with closing(sqlite_read(dest)) as prev:
                        old=prev.execute("SELECT body FROM benchmarks WHERE ticker='SPX'").fetchone()
                    if old and (not spx or not spx["rows"] or spx["rows"][-1][0]<unpack(old[0])["rows"][-1][0]):
                        spx=unpack(old[0])
                if spx and spx["rows"]:
                    db.execute("INSERT INTO benchmarks VALUES ('SPX',?)",(pack(spx),))
                    tickers.add("SPX")
                    counts["tickers"]+=1
                    for d,pe,dv,a,m in spx["rows"]:
                        if pe is not None:
                            counts["pe_estimated" if a else "pe_raw"]+=1
                        if dv is not None:
                            counts["dv_estimated" if m else "dv_raw"]+=1
            links=resolve(funds,tickers,products)
            for code,(key,basis) in links.items():
                counts["otc" if code.endswith(".OF") else "listed"]+=1
                counts[basis]+=1
                db.execute("INSERT INTO links VALUES (?,?,?)",(code,key,basis))
            if not len(tickers) or not links:
                raise ValueError("empty benchmark links")
            if dest.is_file():
                with closing(sqlite_read(dest)) as prev:
                    old=json.loads(prev.execute("SELECT body FROM facts WHERE name='stats'").fetchone()[0])
                if any(counts[k]<.97*old.get(k,0) for k in ("tickers","pe_raw","dv_raw","listed","otc")):
                    raise ValueError("weaker benchmark input, keeping archive")
            db.execute("INSERT INTO facts VALUES ('stats',?)",(json.dumps(counts),))
            db.execute("INSERT INTO facts VALUES ('index_directory',?)",(json.dumps(sorted(directory),ensure_ascii=False),))
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                raise ValueError("corrupt benchmark file")
        tmp.replace(dest)
    print("published benchmark series",dict(counts),flush=True)
    return counts


def benchmark(root,kind,code):
    path=root/"benchmarks.sqlite3"
    if not path.is_file():
        return
    with closing(sqlite_read(path)) as db:
        if kind=="index" and ISSUER_CODE.fullmatch(code):
            row=db.execute("SELECT body FROM benchmarks WHERE ticker=?",(code[:6],)).fetchone()
            if row:
                data=unpack(row[0])
                entry=issuer_metadata(code[:6],data)
                if entry and entry[0]==code:
                    return {k:data[k] for k in ("code","name","launch","source","pair","check","rows") if k in data} | {"relation":"issuer"}
            return
        if kind=="fund":
            row=db.execute("SELECT b.body,l.basis FROM links AS l JOIN benchmarks AS b ON b.ticker=l.ticker WHERE l.code=?",(code,)).fetchone()
        elif kind in ("index","sector") and re.fullmatch(r"(?:000\d{3}\.SH|399\d{3}\.SZ)",code):
            symbol={"399300.SZ":"000300","399905.SZ":"000905"}.get(code,code[:6])
            row=db.execute("SELECT body,'issuer' FROM benchmarks WHERE ticker=?",(symbol,)).fetchone()
        else:
            return
        if row:
            return dict(unpack(row[0]),relation=row[1])


def portfolio(root,code):
    rows=[]
    next_ann="9999-12-31"
    for f in sorted((root/"holdings").glob("????????.sqlite3"),reverse=True):
        period=stamp(f.stem)
        if not period:
            continue
        with closing(sqlite_read(f)) as db:
            result=db.execute("SELECT ann,body FROM curves WHERE code=?",(code,)).fetchone()
        if not result:
            continue
        first,blob=result
        rows.extend([*r,period] for r in unpack(blob)
                    if period<=first<=r[3]<=r[0]<next_ann and valid_date(r[0]))
        next_ann=min(first,next_ann)
    return sorted(rows)


def daily(state,kind,code):
    """Chart-only. Never convert a holdings proxy into a fund distribution."""
    import zlib
    if kind=="fund" and not re.fullmatch(r"\d{6}\.(?:SH|SZ|OF)",code):
        return {}
    if kind not in ("index","sector","fund"):
        return {}
    root=state/"asset-research/issuer-series"
    result={}
    errors=(sqlite3.Error,OSError,ValueError,IndexError,TypeError,zlib.error)
    try:
        if reference:=benchmark(root,kind,code):
            result["benchmark"]=reference
    except errors:
        pass
    if kind=="fund":
        from cycle_history import fund_master, disclosed_metrics
        ref=fund_master(state).get("benchmarks",{}).get(code)
        if isinstance(ref,list) and len(ref)==2 and ref[0]=="HSI.HI":
            if data:=disclosed_metrics(state,"HSI",chart=True):
                result["hsi"]=data
        try:
            if rows:=portfolio(root,code):
                result["holdings"]=rows
        except errors:
            pass
    return result


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=ROOT)
    publish_benchmarks(p.parse_args().root)
