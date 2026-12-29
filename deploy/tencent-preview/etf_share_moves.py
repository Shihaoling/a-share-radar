"""ETF creations/redemptions implied by adjacent exchange share balances."""
import argparse
import fcntl
import json
import os
import re
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.request import Request, urlopen

from etf_supplement import etf
from broad_etf_evidence import BROAD_BENCHMARKS, REFERENCE_PRODUCTS
from fund_history import STATE, load_token, publish, read, target_days
from fund_quarter_flows import CACHE as QUARTERS, SOURCE as QUARTER_SOURCE, collect as collect_quarter
from fund_valuation import EXCHANGE, OTC, number, rows
from fund_valuation_sources import CACHE, pages
from pipeline.calendar import previous_trading_day, shanghai_now
from pipeline.funds import _Failure

OUTPUT = STATE / "quote-output"
PRIVATE = STATE / "fund-valuations/etf-moves"
SOURCE = "https://tushare.pro/document/2?doc_id=408"
SPLIT_SOURCE = "https://fund.eastmoney.com/data/fundchaifen.html"
SPLIT_API = "https://fund.eastmoney.com/Data/funddataIndex_Interface.aspx?dt=9&page=1&rank=FSRQ&sort=desc&gs=&ftype=&year="
THRESHOLD = {"absolute_shares":100_000_000, "relative_min_shares":10_000_000,"relative_pct":5,
             "description":"单日增减至少 1 亿份，或至少 1000 万份且达到前一交易日份额的 5%。"}


def split_calendar(path, now, *, refresh):
    data = read(path)
    if refresh and data.get("checked_on") != now.date().isoformat():
        req = Request(SPLIT_API, headers={"User-Agent":"Mozilla/5.0","Referer":SPLIT_SOURCE})
        with urlopen(req, timeout=15) as resp:
            text = resp.read(1_000_000).decode("utf-8-sig")
        m = re.search(r'var\s+jjcf_data\s*=\s*',text)
        if not m:
            raise ValueError("拆分披露格式变化")
        actions, _ = json.JSONDecoder().raw_decode(text[m.end():])
        dates = [date.fromisoformat(row[2]).isoformat() for row in actions]
        if not dates or sorted(dates,reverse=True) != dates or any(not re.fullmatch(r"\d{6}",r[0]) for r in actions):
            raise ValueError("拆分披露日期或代码无效")
        data = {"checked_on":now.date().isoformat(),"oldest":dates[-1],
                "events":[[r[0],r[2]] for r in actions]}
        publish(path, data)
    return data


def publish_public(path, payload):
    raw = (json.dumps(payload,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n").encode()
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_file() and path.read_bytes() == raw:
        path.chmod(0o644)
        return
    with NamedTemporaryFile(dir=path.parent,prefix=".fund-publish-",delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(raw)
            handle.flush()
            os.fchmod(handle.fileno(),0o644)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def clean_balances(records, day):
    result = {}
    duplicates = set()
    for r in records:
        code = r.get("ts_code")
        value = number(r.get("total_share"))
        if r.get("trade_date") != day.replace("-","") or not value or not isinstance(code,str):
            continue
        if code in result:
            duplicates.add(code)
        nav = number(r.get("nav"))
        for date_field in ("nav_trade_date","nav_date"):
            if r.get(date_field) and str(r[date_field]).replace("-","") != day.replace("-",""):
                nav = None
        result[code] = (round(value * 10_000), nav, number(r.get("close")))
    for code in duplicates:
        result.pop(code)
    return result


def balances(cache, day, own=PRIVATE):
    own_path = own / f"balances-{day}.json"
    fresh = clean_balances(read(own_path).get("rows", []),day)
    path = cache / f"etf_share_size-{day}"
    existing = {}
    # The valuation worker can currently be replacing its pages under this lock.
    try:
        lockfile = path/".fetch.lock"
        with (lockfile.open("rb") if lockfile.exists() else nullcontext()) as lock:
            if lock:
                fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
            expected = read(path/"complete.json").get("rows")
            if expected:
                records = list(rows(path))
                if len(records) == expected:
                    existing = clean_balances(records,day)
    except (FileNotFoundError, BlockingIOError):
        pass
    return fresh if len(fresh)>=len(existing) else existing


def refresh_balances(day):
    # Use the primary market client and global rate gate without
    # overwriting a source partition another fund publisher may already serve.
    with TemporaryDirectory(dir=PRIVATE,prefix=".balance-refresh-") as directory:
        path=Path(directory)
        pages("etf_share_size",{"trade_date":day.replace("-","")},path,5,size=3000)
        expected=read(path/"complete.json").get("rows")
        if not expected:
            return
        records=list(rows(path))
        valid=clean_balances(records,day)
        if len(records)!=expected or not valid or len(valid) < len(balances(CACHE,day)):
            return
        publish(PRIVATE/f"balances-{day}.json",{"rows":records})


def listed_on(fund, date_):
    listed = str(fund.get("list_date") or "").replace("-","")
    return not listed or listed <= date_.replace("-","")


def suspicious(old, new):
    ratio = new[0]/old[0]
    for a, b in zip(old[1:], new[1:]):
        if a and b and abs(b/a-1) >= .12 and abs(ratio-1) >= .12 and (ratio-1)*(b/a-1)<0:
            return True
    return bool((ratio>=1.5 or ratio<=2/3) and not any(a and b for a,b in zip(old[1:],new[1:])))


def snapshot(catalog, prev, day, old, new, splits):
    if not (splits.get("oldest","9999") <= prev and day <= splits.get("checked_on","")):
        return None
    actions = {c for c,d in splits["events"] if prev < d <= day}
    eligible = {c for c,f in catalog.items() if listed_on(f,prev)}
    if not eligible:
        return None
    compared = {}
    excluded = Counter()
    ranking = {"increases":[], "decreases":[]}
    for code in sorted(eligible):
        if code not in old or code not in new:
            excluded["missing_balance"] += 1
            continue
        if code[:6] in actions:
            excluded["disclosed_conversion"] += 1
            continue
        o,n = old[code], new[code]
        if suspicious(o,n):
            excluded["suspected_conversion"] += 1
            continue
        delta = n[0]-o[0]
        pct = delta/o[0]*100
        amount = round(delta*n[1],2) if n[1] else None
        compared[code] = {"code":code,"name":catalog[code].get("name") or code,
                          "previous_shares":o[0],"current_shares":n[0],"delta_shares":delta,
                          "delta_pct":round(pct,4),"nav":n[1],"estimated_net_amount":amount}
        if abs(delta)>=THRESHOLD["absolute_shares"] or (
                abs(delta)>=THRESHOLD["relative_min_shares"] and abs(delta)*100>=o[0]*THRESHOLD["relative_pct"]):
            ranking["increases" if delta>0 else "decreases"].append(compared[code])
    ratio = len(compared)/len(eligible)
    if ratio < 0.8:
        return None
    for group in ranking.values():
        group.sort(key=lambda r:(-abs(r["delta_shares"]),r["code"]))
    return {"schema_version":1,"as_of":day,"previous_date":prev,"threshold":THRESHOLD,
            "coverage":{"eligible":len(eligible),"compared":len(compared),"ratio":round(ratio,5),
                        "excluded":dict(excluded),"minimum_ratio":0.8},
            "counts":{k:len(v) for k,v in ranking.items()},"source":"ETF每日份额规模",
            "source_url":SOURCE,"split_source_url":SPLIT_SOURCE,**ranking}, compared


def broad_market(catalog, dates, comparisons):
    """Sum daily changes at that day's NAV on a fixed, consecutive panel."""
    result = {}
    for label, n in (("daily",1), ("five_day",5)):
        window = dates[-n-1:]
        if len(window) != n+1 or any(previous_trading_day(date.fromisoformat(d)) != date.fromisoformat(p)
                                     for p,d in zip(window,window[1:])):
            continue
        population = {c:r["index_code"] for c,r in catalog.items() if r.get("index_code") in BROAD_BENCHMARKS
                      and "增强" not in (r.get("name") or "") and listed_on(r,window[0])}
        sample = set(population)
        for day in window[1:]:
            sample.intersection_update(c for c,row in comparisons.get(day,{}).items()
                                       if row.get("estimated_net_amount") is not None)
        if not sample or len(sample) * 5 < 4 * len(population):
            continue
        def cents(c,d):
            return round(comparisons[d][c]["estimated_net_amount"]*100)
        totals = {c:sum(cents(c,d) for d in window[1:]) for c in sample}
        series = [{"date":d,"estimated_net_amount":sum(cents(c,d) for c in sample)/100} for d in window[1:]]
        groups = []
        for code, name in BROAD_BENCHMARKS.items():
            eligible = sum(v == code for v in population.values())
            matched = [c for c in sample if population[c] == code]
            if eligible:
                groups.append({"name":name,"index_code":code,"eligible":eligible,"compared":len(matched),
                               "estimated_net_amount":sum(totals[c] for c in matched)/100 if matched else None})
        block = {"previous_date":window[0], "as_of":window[-1], "sessions":n,
                 "compared":len(sample),"eligible":len(population),"estimated_net_amount":sum(totals.values())/100,
                 "positive_days":sum(r["estimated_net_amount"]>0 for r in series),
                 "negative_days":sum(r["estimated_net_amount"]<0 for r in series),
                 "series":series, "indices":groups}
        if sample.issuperset(REFERENCE_PRODUCTS):
            block["reference_products"] = [{"code":c,"name":catalog[c]["name"],"estimated_net_amount":totals[c]/100}
                                           for c in REFERENCE_PRODUCTS]
            block["reference_net_amount"] = sum(totals[c] for c in REFERENCE_PRODUCTS)/100
        result[label] = block
    return result


def comparison_windows(dates, catalog, splits, cache):
    # Publish the newest valid single day even if older NAVs have not arrived.
    # Read each partition once. No additional remote request on a cache rebuild.
    from functools import lru_cache
    @lru_cache(maxsize=8)
    def load(day):
        return balances(cache,day)
    latest, comparisons = None, {}
    for prev, day in reversed(list(zip(dates,dates[1:]))):
        result = snapshot(catalog,prev,day,load(prev),load(day),splits)
        if result is None:
            if latest:
                break
            continue
        if not latest:
            latest = result
        comparisons[day] = result[1]
        if len(comparisons) == 5:
            break
    if latest is None:
        raise ValueError("暂无覆盖达到八成且已核对折算日的相邻份额快照")
    overview, entries = latest
    end = dates.index(overview["as_of"]) + 1
    broad = broad_market(catalog,dates[:end],comparisons)
    if "daily" in broad:
        overview["broad_market"] = broad
    return overview, entries


def etf_series(row, day, prev):
    base = {"as_of":day,"previous_date":prev,"inflow":None,"outflow":None,"source":"ETF每日份额规模","source_url":SOURCE}
    series = [{**base,"key":"etf_net_shares","label":"ETF 份额净变动","unit":"份",
               "basis":"相邻交易日已发行份额之差","net":row["delta_shares"]}]
    if row["estimated_net_amount"] is not None:
        series.append({**base,"key":"etf_nav_flow_estimate","label":"ETF 净申赎估算","unit":"元",
                       "basis":"当日份额净变动 × 当日单位净值，含证券实物申赎","net":row["estimated_net_amount"]})
    return series


def quarter_series(code, quarter):
    values = quarter.get("items",{}).get(code[:6])
    if values is None or all(v is None for v in values):
        return []
    intake, out = values
    return [{"key":"fund_reported_subscriptions","label":"季度申购与赎回","basis":"报告期累计份额，按 0.01 亿份披露，显示为零可含小额申赎",
             "period_start":quarter["period_start"],"as_of":quarter["as_of"],"unit":"份","inflow":intake,"outflow":out,
             "net":intake-out if intake is not None and out is not None else None,
             "precision_shares":1_000_000,"source":"基金季报规模变动（天天基金汇集）","source_url":QUARTER_SOURCE}]


def save_valuation_input(path, overview, entries):
    # Only rows that passed both day checks and the split screen. The balance
    # has already been converted from the provider's ten-thousand units.
    items = {code:[item["current_shares"], item.get("nav")] for code,item in entries.items()}
    publish(path, {"schema_version":1, "as_of":overview["as_of"], "published_at":overview["updated_at"],
                   "previous_date":overview["previous_date"], "unit":"份", "items":items})


def publish_snapshot(output, dates, catalog, otc, splits, quarter, now, cache=CACHE, *, valuation_input=None):
    # Keep the broad directory for fund-level quarterly flows, but only ETFs
    # can have daily ETF share balances. Do not filter by balance availability.
    universe = {c:r for c,r in catalog.items() if etf(r)}
    overview, entries = comparison_windows(dates,universe,splits,cache)
    overview["coverage"]["universe"]="场内 ETF，剔除联接基金、LOF、FOF 与 REITs"
    prev, day = overview["previous_date"], overview["as_of"]
    path = output / "etf-share-moves.json"
    old = read(path)
    if old.get("as_of","") > day:
        raise ValueError("已有更新交易日，跳过旧快照")
    old_coverage = old.get("coverage",{})
    def received(c):
        return c.get("eligible",0)-c.get("excluded",{}).get("missing_balance",0)
    if old.get("as_of") == day and received(old_coverage) > received(overview["coverage"]):
        raise ValueError("同一交易日已发布更完整截面，保留并等待补齐")
    buckets = defaultdict(dict)
    counts = Counter()
    for code in sorted(set(otc) | set(catalog)):
        series = etf_series(entries[code],day,prev) if code in entries else []
        # Fund-data tables are keyed by share class code, including listed ETFs.
        qseries = quarter_series(code,quarter)
        if qseries:
            counts["exchange_quarter" if code in catalog else "otc_quarter"] += 1
        series.extend(qseries)
        if series:
            buckets[code[4:6]][code] = {"kind":"fund","code":code,"series":series}
    if not quarter.get("items") and any((output/"capital-flows").glob("fund-[0-9][0-9].json")):
        raise ValueError("季度缓存缺失，保留既有明细")
    for i in range(100):
        shard = f"{i:02d}"
        publish_public(output/"capital-flows"/f"fund-{shard}.json",{"schema_version":1,"items":buckets[shard]})
    old_stamp = old.pop("updated_at",None)
    stamp = old_stamp if old == overview and old_stamp else now.isoformat(timespec="seconds")
    report = {**overview, "updated_at":stamp}
    publish_public(path, report)
    if valuation_input is not None:
        save_valuation_input(valuation_input,report,entries)
    print("ETF",prev,day,overview["coverage"],overview["counts"],dict(counts),flush=True)


def weekend_complete(now, dates, current):
    if now.weekday()!=5 or now.hour<12 or len(dates)<2:
        return False
    coverage = current.get("coverage") or {}
    return (current.get("as_of")==dates[-1] and current.get("previous_date")==dates[-2]
            and (coverage.get("ratio") or 0)>=.995 and bool((current.get("broad_market") or {}).get("daily")))


def main(cache_only=False):
    now = shanghai_now()
    dates = target_days(now,count=8)
    if not cache_only and weekend_complete(now,dates,read(OUTPUT/"etf-share-moves.json")):
        return
    catalog = {r["code"]:r for r in read(EXCHANGE).get("funds",[]) if re.fullmatch(r"\d{6}\.(?:SH|SZ)",r.get("code",""))}
    otc = {r["code"] for r in read(OTC).get("funds",[]) if re.fullmatch(r"\d{6}\.OF",r.get("code",""))}
    if not catalog or not otc:
        raise ValueError("基金目录尚未准备好")
    PRIVATE.mkdir(parents=True,exist_ok=True)
    with (PRIVATE/"publish.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if not cache_only:
            load_token()
            for day in (dates[-1:] if now.weekday()==5 and now.hour>=12 else dates[-3:][::-1]):
                if day not in dates[-2:] and balances(CACHE,day):
                    continue
                try:
                    refresh_balances(day)
                except _Failure as exc:
                    print("份额源待重试",day,exc.code,flush=True)
                    break
            try:
                collect_quarter(now)
            except (OSError,ValueError,IndexError) as exc:
                print("沿用上次完整季报",type(exc).__name__,flush=True)
        split_path = PRIVATE / "splits.json"
        try:
            splits = split_calendar(split_path,now,refresh=not cache_only)
        except (OSError,ValueError,IndexError) as exc:
            print("沿用上次折算日历",type(exc).__name__,flush=True)
            splits = read(split_path)
        publish_snapshot(OUTPUT,dates,catalog,otc,splits,read(QUARTERS/"latest.json"),now,
                         valuation_input=PRIVATE/"valuation-input.json")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--cached-balances",action="store_true")
    args=parser.parse_args()
    main(args.cached_balances)
