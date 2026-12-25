"""Market-wide historical coverage with bounded priority for active listings.

Only local published market records are read here. Views, usernames, IPs and
search terms are neither used nor stored by the prioritisation rule.
"""
from collections import defaultdict
from datetime import date
from math import isfinite
import re

from cycle_history import FIELDS, START, valid_date
from cycle_inputs import pending
from research_valuation import read_packet, valid_value

STOCK=re.compile(r"\d{6}\.(?:SH|SZ|BJ)")
LISTING=re.compile(r"\d{6}\.(?:SH|SZ)")
SHARE=re.compile(r"\d{6}\.OF")
TOPICS=("中概互联网","中国互联网","恒生科技","恒生互联网","港股互联网","中国互联",
        "中证A50","中证银行","沪深300","半导体设备","中证半导体","云计算","人工智能")


def cache_stock_values(db, now, path, *, limit=2, minimum=4000):
    """Re-use local daily_basic values in the same normalised units as
    published valuation research. A fresh raw daily_basic will own the day.
    """
    today=now.date().isoformat()
    seen=dict(db.execute("SELECT name,value FROM metadata WHERE name LIKE 'vstock/%'"))
    processed=0
    for file in sorted(path.glob("stock-????-??-??.json"),reverse=True):
        if limit<=0:
            break
        day=file.stem[6:]
        if not START<=day<today or not valid_date(day):
            continue
        name="vstock/"+day
        version=file.stat().st_mtime_ns
        if seen.get(name,0)>=version or (
            seen.get(name+"/invalid")==version and seen.get(name+"/retry",0)>int(now.timestamp())):
            continue
        limit-=1
        packet=read_packet(file)
        entries=packet.get("items")
        values={}
        if (packet.get("trade_date")==day and isinstance(entries,dict)
                and minimum<=len(entries)<=15000):
            for code,row in entries.items():
                if not STOCK.fullmatch(code) or not isinstance(row,dict):
                    continue
                cells=[row[k] if valid_value(k,row.get(k)) else None for k in FIELDS["stock_valuation"]]
                if any(v is not None for v in cells):
                    values[code]=[[day,*cells]]
        if len(values)<minimum or file.stat().st_mtime_ns!=version:
            with db:
                db.executemany("INSERT OR REPLACE INTO metadata VALUES(?,?)",
                      [(name+"/invalid",version),(name+"/retry",int(now.timestamp()+3600))])
            continue
        with db:
            pending(db,"stock_valuation",name,int(now.timestamp()),values)
            db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)",(name,version))
            db.execute("DELETE FROM metadata WHERE name IN (?,?)",(name+"/invalid",name+"/retry"))
        processed+=len(values)
    return processed


def focused_funds(directory, daily, *, listed_limit=48, otc_limit=24):
    """Small exposure-diverse sets from the published universe, selected
    using turnover for exchange-traded products and age for fund classes.
    """
    choices=defaultdict(dict)
    def choose(kind,topic,rank,code):
        if not topic:
            return
        prior=choices[kind].get(topic)
        if prior is None or (rank,code)<prior:
            choices[kind][topic]=(rank,code)
    end=date.fromisoformat(daily)
    day=end.isoformat()
    recent=end.toordinal()-15
    def fresh(value):
        if not isinstance(value,str) or value>day:
            return False
        try:
            return date.fromisoformat(value).toordinal()>=recent
        except ValueError:
            return False
    for entry in read_packet(directory/"public-funds.json").get("funds",[]):
        if not isinstance(entry,dict):
            continue
        code=entry.get("code")
        amount=entry.get("turnover_cny")
        if (not isinstance(code,str) or not LISTING.fullmatch(code) or
                type(amount) not in (float,int) or not isfinite(amount) or amount<=0
                or not fresh(entry.get("price_date")) or (entry.get("list_date") or "")>day):
            continue
        name=entry.get("name")
        if not isinstance(name,str) or "货币" in name:
            continue
        topic=next((t for t in TOPICS if t in name),"")
        # Avoid having many trackers of the same benchmark crowd out other funds.
        group=entry.get("index_code") or entry.get("index_name") or name
        if isinstance(group,str):
            choose("fund_daily",group,(0 if topic else 1,-amount),code)
    for entry in read_packet(directory/"public-otc-funds.json").get("funds",[]):
        if not isinstance(entry,dict):
            continue
        code=entry.get("code")
        name=entry.get("name")
        start=entry.get("found_date")
        if (not isinstance(code,str) or not SHARE.fullmatch(code) or not isinstance(name,str)
                or not isinstance(start,str) or not start or start>day or not fresh(entry.get("nav_date"))):
            continue
        # Preserve the actual class. Never infer a C or USD NAV from an A share.
        if (entry.get("category")=="货币型" or re.search(r"美元|港币|USD|HKD",name)):
            continue
        topic=next((t for t in TOPICS if t in name),"")
        if topic:
            secondary=bool(re.search(r"[-（(][B-Z](?:$|[-）)])",name))
            choose("fund_nav",(topic,secondary),(secondary,start),code)
    for api,limit in (("fund_daily",listed_limit),("fund_nav",otc_limit)):
        yield from ((api,code) for rank,code in sorted(choices[api].values())[:limit])


def dispersed(days):
    """Breadth-first splits keep weekly and daily work spread over all years."""
    years=defaultdict(list)
    for day in days:
        years[day[:4]].append(day)
    queue=[(years[y],0,len(years[y])) for y in sorted(years,reverse=True)]
    while queue:
        smaller=[]
        for series,start,stop in queue:
            mid=(start+stop)//2
            yield series[mid]
            if mid+1<stop:
                smaller.append((series,mid+1,stop))
            if start<mid:
                smaller.append((series,start,mid))
        queue=smaller


def representative_stocks(path, catalog, end, topics):
    """Deduplicate only the leaders already shown in the public observation room."""
    from collections import Counter
    snapshot=read_packet(path)
    through=snapshot.get("expected_date")
    if (snapshot.get("source")!="trend_observations" or not isinstance(through,str) or not valid_date(through)
            or through>end or (date.fromisoformat(end)-date.fromisoformat(through)).days>10):
        return ()
    published=snapshot.get("stocks")
    boards=snapshot.get("boards")
    if not isinstance(published,dict) or not isinstance(boards,list):
        return ()
    stock=catalog.get("stock",{})
    sectors=catalog.get("sector",{})
    positions={}
    counts=Counter()
    for board in boards:
        if not isinstance(board,dict):
            continue
        ident=board.get("id")
        if (not isinstance(ident,str) or ident not in sectors or board.get("as_of")!=through
                or not isinstance(board.get("leaders"),list)):
            continue
        industry=ident.endswith(".SI")
        theme=any(k.casefold() in str(sectors[ident]).casefold() for k in topics)
        seen=set()
        for i,item in enumerate(board["leaders"][:3]):
            code=item.get("id") if isinstance(item,dict) else None
            if (not isinstance(code,str) or not STOCK.fullmatch(code) or code in seen or code not in stock
                    or not isinstance(published.get(code),dict) or published[code].get("as_of")!=through):
                continue
            seen.add(code)
            counts[code]+=1
            if industry or theme:
                positions[code]=min(positions.get(code,8),2*i+(0 if industry else 1))
    for code in sorted(counts,key=lambda c:(-counts[c],c))[:36]:
        positions.setdefault(code,6)
    return tuple(sorted(positions,key=lambda c:(positions[c],-counts[c],c))[:180])
