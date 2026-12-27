"""Bounded read access to the same published curves used by the chart.

The only user-provided lookups are exact public fund/market identifiers and
ISO dates. No issuer requests, underlying portfolio database or SQL from a turn.
"""
from datetime import date
import re
import sqlite3
import zlib

from research_assistant_skills import number

ISSUER_KEYS={"benchmark_issuer_pe_ttm","benchmark_issuer_yield"}
FUND_CODE=re.compile(r"\d{6}\.(?:OF|SH|SZ)")
REFERENCE_CODE=re.compile(r"(?:[A-Z][0-9]{5}|[0-9]{6})\.(?:CSI|CNI)")
INDEX_CODE=re.compile(r"(?:000\d{3}\.SH|399\d{3}\.SZ)")


def chart(store,kind,code):
    if (not isinstance(code,str) or not hasattr(store,"state") or not hasattr(store,"cache")
            or not ((kind=="fund" and FUND_CODE.fullmatch(code))
                    or (kind in ("index","sector") and INDEX_CODE.fullmatch(code))
                    or (kind=="index" and REFERENCE_CODE.fullmatch(code)))):
        return {}
    root=store.state/"asset-research/issuer-series"
    if not (root/"benchmarks.sqlite3").is_file():
        return {}
    key=("daily_benchmark",kind,code)
    if key not in store.cache:
        try:
            from benchmark_yields import benchmark
            data=benchmark(root,kind,code)
            spx=(isinstance(data,dict) and data.get("source")=="SSGA" and data.get("code")=="SPX"
                 and data.get("name")=="标普500" and data.get("relation")=="link" and code.endswith((".SH",".SZ")))
            if (not isinstance(data,dict) or not (spx or data.get("source") in ("CSI","CNI")
                    and re.fullmatch(r"[A-Z0-9]{6}",data.get("code") or ""))
                    or not isinstance(data.get("rows"),list) or len(data["rows"])>5500
                    or not isinstance(data.get("name"),str) or not 1<=len(data["name"])<=90):
                data={}
        except (OSError,sqlite3.Error,TypeError,ValueError,IndexError,zlib.error):
            data={}
        # Avoid retaining a full history for every matching share on a broad search.
        if sum(1 for k in store.cache if isinstance(k,tuple) and k[0]=="daily_benchmark")<3:
            store.cache[key]=data
        return data
    return store.cache[key]


def value(data,day,today,*,official=False,kind="fund"):
    """Return the requested date exactly, or the latest known point of each series."""
    result={}
    if not data or (day and day>today):
        return result
    cni=data["source"]=="CNI"
    spx=data["source"]=="SSGA"
    keys=("benchmark_pe","benchmark_disclosed_yield") if spx else ("benchmark_issuer_pe_ttm","benchmark_issuer_yield")
    title=("跟踪指数"+data["name"]+" · " if kind=="fund" else "")
    for row in reversed(data["rows"]):
        if not isinstance(row,list) or len(row)!=5:
            continue
        d=row[0]
        if not isinstance(d,str) or d>today or day and d>day:
            continue
        if day and d<day:
            break
        try:
            stamp=date.fromisoformat(d)
            if stamp.isoformat()!=d:
                continue
        except ValueError:
            continue
        for i,k in enumerate(keys,1):
            v,method=row[i],row[i+2]
            if (k in result or not number(v) or v<0 or i==1 and not v
                    or official and (cni or method is not None)):
                continue
            if method is None and spx:
                origin="道富披露"
                label="预示股息率" if i==2 else "市盈率"
                basis=("道富公布的标普500指数预示年股息与价格之比的加权值，按美国交易日。" if i==2
                       else "道富公布的标普500指数市盈率（Price/Earnings），按美国交易日。")
            elif method is None:
                if cni and i==2:
                    continue
                origin="原始" if cni else "官方"
                label=("股息率 D/P2" if i==2 else "PE TTM")
                basis=("中证指数公司公布的股息率 D/P2，按指数计算用股本口径的现金股息总额除以同口径市值，再乘以 100%。"
                       if i==2 else "指数每日指标的滚动市盈率。" if cni else "中证指数公司公布的滚动市盈率。")
            elif method=="TR" and not spx and i==2 and data.get("pair") and (data.get("check") or {}).get("accepted") is True:
                origin,label="估算","股息率"
                basis="比较同一指数的全收益与价格日线，估算近一年的现金股息点数，除以当日收盘点位。调样和权重变化会带来偏差。"
            elif isinstance(method,str):
                try:
                    if not 1<=(stamp-date.fromisoformat(method)).days<=12:
                        continue
                except ValueError:
                    continue
                origin="估算"
                label=("预示股息率" if i==2 else "市盈率") if spx else ("股息率" if i==2 else "PE TTM")
                basis=method+" 最近公布值按点位"+("反向变动推算，假设股息不变。" if i==2 else "同比例推算，假设盈利不变。")
            else:
                continue
            if data.get("launch") and d<data["launch"]:
                basis="指数发布前回溯数据。"+basis
                label+="（回溯）"
            if spx and method:
                label+="（基准 "+method+"）"
            result[k]=dict(key=k,label=title+origin+label,value=v,unit="倍" if i==1 else "%",as_of=d,
                           origin=origin,estimated=origin=="估算",basis=basis,benchmark_code=data["code"],
                           benchmark_name=data["name"],source=data["source"])
        if len(result)==2 or day:
            break
    return result


def readings(store,code,day=None,*,kind="fund",official=False):
    return value(chart(store,kind,code),day,store.now.date().isoformat(),kind=kind,official=official)
