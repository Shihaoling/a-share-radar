"""Confirm named, long-position on-exchange transactions against individual HKEX notices.

Only the public issuer/holder/event tuple and filing reference are retained. A list hit
alone (often repeated up a chain of companies) never supplies an amount or currency.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
import time
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from ownership_feeds import read
from ownership_stocks import identity, numeric, quantity, registries, stamp
from relay_quotes import publish

DI = "https://di.hkex.com.hk/di/"
FORM = re.compile(r"(NSForm(?:1|2|3A))\.aspx\?fn=([A-Z]{2}\d{8}[A-Z]\d{5})(?:&|$)")
# Conservative spelling variants seen in the traditional/simplified disclosures.
SPELLING = str.maketrans("臺灣東陳集團國資產發業雲蘇滬銀實慶滙華吳謝凱藍紅寶馬張龍鄭劉楊萬興開廣許創運寧藥電",
                         "台湾东陈集团国资产发业云苏沪银实庆汇华吴谢凯蓝红宝马张龙郑刘杨万兴开广许创运宁药电")


def name(s):
    return identity(s).translate(SPELLING)


def date_text(s):
    try:
        return datetime.strptime(s[:10], "%d/%m/%Y").date().isoformat()
    except ValueError:
        return ""


def fetch(path):
    for delay in (1.9, 7, 19):
        time.sleep(delay)
        try:
            with urlopen(Request(DI+path,headers={"User-Agent":"Mozilla/5.0 (compatible; Guanlan/1.0)"}),timeout=22) as response:
                content=response.read(650_001)
            break
        except OSError as exc:
            if delay==19 or (isinstance(exc,HTTPError) and exc.code not in (502,503,504)):
                raise
    if len(content)>650_000:
        raise ValueError("HKEX page too large")
    return BeautifulSoup(content.decode("utf-8"),"html.parser")


def key(day, owner, count, post, avg):
    if not (day and owner and count and post and numeric(avg)):
        return None
    try:
        return day,name(owner),count,post,Decimal(str(avg)).quantize(Decimal("0.0001"))
    except InvalidOperation:
        return None


def match_row(row):
    cells=row.find_all("td",class_="tbCell",recursive=False)
    if len(cells)!=11:
        return None
    fields=[n.get_text(strip=True) for n in cells]
    if fields[4] not in ("1101(L)","1201(L)") or not cells[0].a:
        return None
    form=FORM.match(cells[0].a.get("href",""))
    if not form or form[2]!=fields[0]:
        return None
    shares=re.fullmatch(r"([\d,]+)\(L\)", fields[5])
    after=re.match(r"([\d,]+)\(L\)",fields[7])
    price=re.fullmatch(r"HKD\s*([\d.,]+)",fields[6])
    if not (shares and after and price):
        return None
    delta=int(shares[1].replace(",",""))*(1 if fields[4]=="1101(L)" else -1)
    signature=key(date_text(fields[1]),fields[3],delta,int(after[1].replace(",","")),price[1].replace(",",""))
    return (signature,form[1],form[2]) if signature else None


def verify(doc, code, signature, serial):
    def value(field):
        node=doc.find(id="lblD"+field)
        return node.get_text(strip=True) if node else ""
    event,holder,change,_,average=signature
    filed=date_text(value("SignDate"))
    if (value("SerialNo")!=serial or value("StockCode")+".HK"!=code or date_text(value("EventDate"))!=event
            or not event<=filed or value("EvtPosition")!="好倉" or value("EvtCurrency")!="HKD"
            or not value("EvtReason").startswith("1101" if change>0 else "1201")
            or not value("EvtCapAfter" if change>0 else "EvtCapBefore").startswith("2101")
            or quantity(value("EvtShare").replace(",",""))!=abs(change)):
        return None
    declared=value("Name") or value("ChiName")
    if not declared or name(declared)!=holder:
        return None
    price=value("EvtAPrice").replace(",","")
    if not numeric(price) or Decimal(price)!=average:
        return None
    return filed


def collect(cache,state,today,*,max_days=4,get=fetch):
    """Small incremental read. Retain confirmed references, never synthesize blank days."""
    path=cache/"hkex.json"
    previous=read(path)
    cutoff=(today-timedelta(days=120)).isoformat()
    known={k:v for k,v in previous.get("forms",{}).items() if cutoff<=v["event"]<=today.isoformat()}
    done={d:v for d,v in previous.get("dates",{}).items() if d>=cutoff}
    registered=registries(cache,{r[0] for r in read(state/"quote-output/equities/catalog.json").get("HK",())},today)
    selected={(code,identity(h["name"])) for code,history in registered.items() if history
              for h in history[max(history)]["holders"][:3] if not h.get("nominee")}
    candidates={}
    for row in read(cache/"di.json").get("rows",()):
        code=row["SECUCODE"]
        if ((code,identity(row.get("HOLDER_NAME"))) not in selected or row.get("POSITION_TYPE")!="L"
                or row.get("HOLDER_TYPE")!="实益拥有人" or row.get("ACT") not in ("你买入了股份","你完成出售股份")):
            continue
        event=stamp(row["EVENT_DATE"])
        sig=key(event,row.get("HOLDER_NAME"),quantity(row.get("CHANGE_SHARES")),
                quantity(row.get("AFTER_HOLD_SHARES")),row.get("EXCHANGE_AVERAGE_PRICE"))
        if sig and cutoff<=event<=today.isoformat():
            candidates.setdefault(event,{})[sig]=(code,row["HOLDER_NAME"])
    count=0
    # Never starve older, previously unverified observations during busy filing weeks.
    fresh = [k for k in sorted(candidates,reverse=True) if k not in done]
    retry = [k for k in sorted(candidates,reverse=True) if k in done and done[k]!=today.isoformat()
             and k >= (today-timedelta(days=9)).isoformat()]
    split = max(1, max_days//2)
    for event in fresh[:split]+retry+fresh[split:]:
        targets = candidates[event]
        if count>=max_days:
            break
        if not targets:
            continue
        day=date.fromisoformat(event).strftime("%d/%m/%Y")
        forms={}
        for page in range(1,21):
            body=get("NSAllFormDateList.aspx?"+urlencode(dict(sa2="ns",lang="ZH",scsd=day,sced=day,src="MAIN",pg=page)))
            total=body.find(id="lblRecCount")
            span=body.find(id="lblRecRange")
            if not total or not total.get_text(strip=True).isdigit():
                raise ValueError("HKEX list unavailable")
            size=int(total.get_text(strip=True))
            if not size or (page>1 and (not span or not re.search(r"\b"+str((page-1)*50+1)+r"\s*-",span.get_text()))):
                raise ValueError("HKEX list incomplete")
            for row in body.find_all("tr"):
                match=match_row(row)
                if match and match[0] in targets:
                    sig,table,serial=match
                    forms.setdefault(sig,set()).add((table,serial))
            if page*50>=size:
                break
        else:
            raise ValueError("too many HKEX filings")
        for sig, hits in forms.items():
            if len(hits)!=1:
                continue
            table,serial=next(iter(hits))
            if serial in known:
                continue
            code,owner=targets[sig]
            doc=get(f"{table}.aspx?fn={serial}&lang=ZH")
            filed=verify(doc,code,sig,serial)
            if filed and filed<=today.isoformat():
                known[serial]={"table":table,"code":code,"name":owner,"event":event,"change":sig[2],
                               "after":sig[3],"price":float(sig[4]),"filed":filed}
                publish(path,{"forms":known,"dates":done})
        done[event]=today.isoformat()
        count+=1
        publish(path,{"forms":known,"dates":done})
        print("HKEX",event,len(known),"verified filings",flush=True)
