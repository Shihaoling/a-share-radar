"""Use only SZSE's documented total-return partners of Shenzhen price indices."""
from contextlib import closing
from datetime import datetime, timedelta, date
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError

from cycle_history import read_series,sqlite_read
from issuer_series import FIRST,Pause,num,stamp,session
from pipeline.calendar import SHANGHAI
from relay_quotes import publish
from research_valuation import read_packet

# The identities are from https://www.cnindex.com.cn/docs/gz_399001.pdf,
# gz_399004.pdf, gz_399005.pdf, gz_399344.pdf, gz_399612.pdf and
# https://investor.szse.cn/video/t20100707_538280.html.
PAIRS={
    '399001':('深证成指','399002','深成指R','Shenzhen TRI'),
    '399006':('创业板指','399606','创业板R','ChiNext TRI'),
    '399330':('深证100','399004','深证100R','Shenzhen 100 TRI'),
    '399005':('中小100','399333','中小100R','SME 100 TRI'),
    '399007':('深证300','399344','深证300R','SZSE 300 TRI'),
    '399009':('深证200','399679','深证200R','SZSE 200 TRI'),
    '399612':('中创100','399611','中创100R','SME-ChiNext 100R'),
    # Verified against the "指数代码" section of each issuer factsheet
    # /html2pdf/preview/jj_{code}.pdf and each leg's published name.
    '399019':('创业200','CN2019','创业200R','ChiNext 200 TRI'),
    '399264':('创业软件','39926401','创业软件R','CNTSFT TRI'),
    '399295':('创价值','CN2295','创价值R','CNTLVV TRI'),
    '399303':('国证2000','CN2303','国证2000R','CNI 2000 Index R'),
    '399324':('深证红利','CN2324','深证红利R','SZSE Dividend R'),
    '399326':('成长40','CN2326','成长40R','SZSE Growth 40 R'),
    '399362':('民企100','39936201','民企100R','CNI POEs 100 TRI'),
    '399365':('国证粮食','39936501','国证粮食R','CNI Grain TRI'),
    '399378':('ESG 300','CN2378','ESG 300R','CNI ESG 300R'),
    '399389':('国证通信','CN2389','国证通信R','CNI Communications R'),
    '399393':('国证地产','CN2393','国证地产R','CNI Real Estate R'),
    '399396':('国证食品','CN2396','国证食品R','CNI Food & Beverage R'),
    '399412':('国证新能','CN2412','国证新能R','CNI New Energy TRI'),
    '399417':('新能源车','CN2417','新能源车R','CNI New Energy Vehicles TRI'),
    '399437':('证券龙头','CN2437','证券龙头R','Securities Top R'),
    '399438':('绿色电力','CN2438','绿色电力R','Green Electricity R'),
    '399439':('国证油气','39943901','国证油气R','CNI Oil&Gas TRI'),
    '399441':('生物医药','CN2441','生物医药R','CNI Biomedicine R'),
    '399550':('央视50','CN2550','央视50R','CCTV 50 R'),
    '399667':('创业成长','CN2667','创业成长R','ChiNextG TRI'),
    '399673':('创业板50','CN2673','创业板50R','SZSE ChiNext 50 R'),
    '399699':('金融科技','CN2699','金融科技R','Fintech R'),
    '399850':('深证50','CN2850','深证50R','Shenzhen 50 TRI'),
    '970081':('创业板电池','97008101','创业板电池R','CNTB TRI'),
    '970083':('创业板算力','97008301','创业板算力R','CNTCI TRI'),
    '980081':('价值100','480081','价值100R','CNIV100 TRI'),
}
CNI='https://www.cnindex.com.cn/'
BASE='https://hq.cnindex.com.cn/market/market/getIndexDailyDataWithDataFormat?'


def read(url):
    time.sleep(1.5)
    req=Request(url,headers={"User-Agent":"Mozilla/5.0 (MarketResearch)","Referer":CNI})
    try:
        with urlopen(req,timeout=14) as resp:
            if resp.geturl()!=url:
                raise ValueError("unexpected CNI redirect")
            b=resp.read(1200001)
    except HTTPError as exc:
        if exc.code in (401,403,429):
            raise Pause(exc.code) from exc
        raise
    if len(b)>1200000:
        raise ValueError("oversized CNI reply")
    row=json.loads(b)
    if row.get("code")!=200 or not isinstance(row.get("data"),dict):
        raise ValueError("missing CNI data")
    return row["data"]


def quotes(data,key,name,through,english=None):
    if (data.get("indexCode")!=key or data.get("indexName")!=name or
            (english and data.get("indexEName")!=english)):
        raise ValueError("unexpected CNI instrument")
    cols=data["item"]
    if len(set(cols))!=len(cols):
        raise ValueError("invalid CNI layout")
    stamp_col,close_col=cols.index('timestamp'),cols.index('close')
    result={}
    for row in data['data']:
        if len(row)!=len(cols):
            raise ValueError("unexpected CNI fields")
        d=stamp(row[stamp_col])
        v=num(row[close_col])
        if d and d<=through and session(d) and v:
            if result.setdefault(d,v)!=v:
                raise ValueError("ambiguous CNI price")
    if not result:
        raise ValueError("empty CNI history")
    return result


def products(data,key):
    result=[]
    for r in data.get('rows',[]):
        code=r.get("fundCode","")
        if r.get("fundIndexCode")!=key+(".SZ" if key.startswith("399") else ".CNI") or not re.fullmatch(r"\d{6}",str(code)) or r.get("fundType")=="境外基金":
            continue
        try:
            when=datetime.fromisoformat(r["fundDate"])
            if not when.tzinfo:
                continue
            d=when.astimezone(SHANGHAI).date().isoformat()
        except (KeyError,TypeError,ValueError):
            continue
        result.append([code,d,r["fundName"],r["fundManger"],r.get("fundType"),r.get("foundLocation") or "-"])
    return result


def collect(root,through,request=read):
    for key,(name,partner,gross_name,gross_en) in PAIRS.items():
        path=root/"cni"/(key+".json")
        data=read_packet(path)
        if data and (data.get('code')!=key or data.get('gross_symbol')!=partner):
            raise ValueError("unexpected saved pair")
        try:
            recent=(date.fromisoformat(through)-timedelta(days=15)).isoformat()
            prices=data.setdefault('prices',{})
            gross=data.setdefault('gross',{})
            if min(max(prices,default=''),max(gross,default=''))<through:
                first=min(recent,max(prices,default=FIRST),max(gross,default=FIRST))
                def rows(symbol):
                    return request(BASE+urlencode(dict(indexCode=symbol,startDate=first,endDate=through,frequency='day')))
                p=quotes(rows(key),key,name,through)
                g=quotes(rows(partner),partner,gross_name,through,gross_en)
                if len(set(p)&set(g))<3:
                    raise ValueError("unpaired CNI series")
                prices.update({d:[v,None] for d,v in p.items()})
                gross.update(g)
            data.update(code=key,name=name,gross_symbol=partner,gross_name=gross_name,currency='CNY',source='CNI')
            if not data.get('launch'):
                data['launch']=stamp(request(CNI+'index-intro?indexcode='+key).get('fbrq'))
            if data.get('mapped','')<recent:
                # The fund catalog may be empty even for a long-running
                # price/TR pair. Do not discard verified index observations.
                try:
                    page=request(CNI+'info/fund?'+urlencode(dict(indexCode=key,pageNum=1,rows=100)))
                    mapped=products(page,key)
                    if mapped:
                        data.update(products=mapped,mapped=through)
                    elif not data.get('products'):
                        data.update(products=[],mapped=through)
                except (OSError,ValueError,KeyError,IndexError,TypeError):
                    print("CNI products deferred",key,flush=True)
            if data.get('launch'):
                publish(path,data)
                print("CNI",name,len(prices),len(gross),len(data.get('products',[])),flush=True)
        except (OSError,ValueError,KeyError,IndexError,TypeError) as e:
            print("CNI deferred",key,type(e).__name__,flush=True)


def augment(data,state):
    """Keep Tushare PE as-is. Never identify today's weights with old samples."""
    key=data['code']
    if key not in PAIRS or data['gross_symbol']!=PAIRS[key][1] or data['name']!=PAIRS[key][0]:
        raise ValueError("unverified CNI pair")
    dbpath=state/"asset-research/cycles/cycles.sqlite3"
    if not key.startswith("399") or not dbpath.exists():
        return
    with closing(sqlite_read(dbpath)) as db:
        rows,_=read_series(db,"index",key+".SZ",feeds={"index_dailybasic"})
    for d,r in rows.items():
        if d in data["prices"]:
            data["prices"][d][1]=num(r.get("pe_ttm"))
