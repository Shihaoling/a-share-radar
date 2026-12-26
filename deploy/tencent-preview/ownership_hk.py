"""Secondary HK named-holder table only for counters with no usable main register."""
from datetime import date, timedelta
import re
import time
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from ownership_feeds import read
from ownership_stocks import identity, numeric, quantity, register, registries, stamp
from relay_quotes import publish


def parse(code, html, today):
    doc = BeautifulSoup(html,"html.parser")
    symbol = "HK"+code[:5].lstrip("0").zfill(4)
    title = doc.title.get_text(strip=True) if doc.title else ""
    if symbol not in title or "股东持股" not in title:
        return {}
    snapshots = {}
    for table in doc.select("table[data-date]")[:3]:
        day = stamp(table.get("data-date"))
        if not day or day > today.isoformat() or (today-date.fromisoformat(day)).days > 750:
            continue
        lines = table.find_all("tr")
        if not lines or [n.get_text(strip=True) for n in lines[0].find_all(["th","td"])] != [
            "股东名称","最终控制人","持股数(万股)","占总股本比(%)","持股变动(万股)","股票类型"]:
            continue
        rows = []
        for tr in lines[1:]:
            cells = [n.get_text(strip=True) for n in tr.find_all(["th","td"])]
            if len(cells)!=6 or not cells[0] or cells[0] in ("合计","总计","--"):
                break
            count = quantity(cells[2].replace(",",""),10000)
            pct = numeric(cells[3],allow_zero=True)
            if not count or count<=0 or not pct or pct>100 or cells[-1] not in ("普通股","H股"):
                break
            rows.append({"name":cells[0],"shares":count,"pct":pct})
        else:
            ranked = register(rows,hk=True)
            if ranked:
                snapshots[day] = {"notice":None,"holders":ranked,"class":"主要股东列示持股","ths":True}
    return snapshots


def retrieve(code, today):
    if not re.fullmatch(r"\d{5}\.HK", code):
        return {}
    link = "https://basic.10jqka.com.cn/HK"+code[:5].lstrip("0").zfill(4)+"/holder.html"
    with urlopen(Request(link,headers={"User-Agent":"Mozilla/5.0 (compatible; Guanlan/1.0)"}),timeout=12) as response:
        raw = response.read(1_500_001)
        if len(raw) > 1_500_000:
            return {}
        return parse(code,raw.decode("utf-8"),today)


def supplement(cache, state, today, *, cap=24):
    path = cache/"hk-alternative.json"
    prior = read(path)
    records, checks = prior.get("items",{}), prior.get("checked",{})
    hk = {r[0]:r[1] for r in read(state/"quote-output/equities/catalog.json").get("HK",())}
    if not hk or not (cache/"hk.json").exists():
        return
    primary = registries(cache,hk,today,supplement=False)
    cutoff = (today-timedelta(days=10)).isoformat()
    completed = failures = 0
    for code in sorted(hk, key=lambda k:checks.get(k,"")):
        if code in primary or checks.get(code,"")>cutoff:
            continue
        if completed or failures:
            time.sleep(2)
        try:
            if items := retrieve(code,today):
                records[code] = items
            checks[code] = today.isoformat()
            completed += 1
        except (OSError,ValueError):
            failures += 1
        if completed % 5 == 0:
            publish(path,{"checked":checks,"items":records})
        if completed >= cap or failures >= 3:
            break
    publish(path,{"checked":checks,"items":records})
    print("HK supplement",completed,"checked",len(records),"available",failures,"unavailable",flush=True)
