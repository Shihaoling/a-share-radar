"""Separate index-linked product flows from disclosed holdings of constituents."""
from collections import Counter, defaultdict
from datetime import date
import re

from etf_share_moves import balances, snapshot, listed_on
from etf_supplement import etf
from fund_valuation import portfolios
from institutional_holdings import comparable, valid_day, trusted_report
from ownership_collect import INDEX_ID, tracked
from ownership_feeds import read
from pipeline.calendar import previous_trading_day
from relay_quotes import publish

BENCHMARK = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,23}$")


def daily_windows(state, universe, today, limit=20):
    root = state/"fund-valuations"
    private = root/"etf-moves"
    splits = read(private/"splits.json")
    dates = sorted({p.stem[-10:] for p in private.glob("balances-????-??-??.json")
                    if valid_day(p.stem[-10:].replace("-","")) and p.stem[-10:] <= today.isoformat()})
    current = None
    prev = None
    for day in dates[-limit-6:][::-1]:
        if day != prev:
            current = balances(root/"cache",day,private)
        expected = previous_trading_day(date.fromisoformat(day))
        if not expected:
            continue
        prev = expected.isoformat()
        old = balances(root/"cache",prev,private)
        pair = snapshot(universe, prev, day, old, current, splits)
        current = old
        if pair:
            yield day,prev,pair[1]


def products(rows, names):
    groups = defaultdict(dict)
    universe = {}
    for row in rows:
        if not etf(row):
            continue
        key = row.get("index_code") or ""
        code = row["code"]
        universe[code] = row
        if not BENCHMARK.fullmatch(key) or ".." in key or not row.get("index_name"):
            continue
        index = INDEX_ID.get(key, key)
        names.setdefault(index, row["index_name"])
        groups[index][code] = row
    return groups, universe


def summarize_day(funds, data, day, previous):
    valid = [data[code] for code in funds if code in data]
    eligible = sum(listed_on(row,previous) for row in funds.values())
    priced = [x for x in valid if x["estimated_net_amount"] is not None]
    if not valid:
        return None
    return {"date":day, "previous":previous, "eligible":eligible, "compared":len(valid),
            "priced":len(priced), "estimated":round(sum(x["estimated_net_amount"] for x in priced),2) if priced else None,
            "shares":sum(x["delta_shares"] for x in valid),
            "up":sum(x["delta_shares"]>0 for x in valid), "down":sum(x["delta_shares"]<0 for x in valid)}


def fund_exposure(cache, state, today, period):
    """One fund code per constituent. Never sum NAVs across share classes."""
    path = cache / f"fund-{period}.json"
    coverage = read(state/f"fund-valuations/cache/coverage-{period}.json")
    old = read(path)
    if coverage.get("state") != "ready" or coverage.get("remaining") != 0:
        return old.get("rows", {})
    if old.get("checked") == today.isoformat() and old.get("rows"):
        return old["rows"]
    ids = set()
    for which in ("public-funds","public-otc-funds"):
        ids.update(x["code"] for x in read(state/f"request-usage/{which}.json").get("funds", ()) if x.get("code"))
    holdings = portfolios(state/"fund-valuations/cache",ids,today.isoformat(),only=period)
    by_stock = defaultdict(list)
    for fund, releases in holdings.items():
        if releases:
            for stock, value in releases[max(releases)].items():
                if value > 0 and stock.endswith((".SH",".SZ",".BJ")):
                    by_stock[stock].append(fund)
    if len(by_stock) < max(100,len(old.get("rows",{}))*0.85):
        return old.get("rows",{})
    publish(path, {"checked":today.isoformat(), "rows":by_stock})
    return by_stock


def institutional(period, members, stock_funds, prior=None, names=None):
    """Only pair rows with the identical holder, stock, table type and unchanged capital."""
    basket = set(members["codes"])
    result = {"period":period["period"], "basket_date":members["date"], "size":len(basket)}
    if stock_funds:
        covered = basket & stock_funds.keys()
        codes = set()
        for stock in covered:
            codes.update(stock_funds[stock])
        ranked = sorted(covered,key=lambda k:(-len(stock_funds[k]),k))[:10]
        result["fund"] = {"stocks":len(covered), "fund_codes":len(codes),
                          "leaders":[{"code":k,"name":(names or {}).get(k,k),"count":len(stock_funds[k])}
                                     for k in ranked]}
    comp = period.get("comparison") or {}
    previous = (prior or {}).get("rows",()) if (prior or {}).get("period")==comp.get("prior_period") else ()
    paired = {x["current_index"]:x for x in comp.get("matches",()) if x.get("status") in ("up","down","flat")}
    entries = []
    for group in ("social","pension"):
        selected = {i:r for i,r in enumerate(period["rows"]) if r.get("group")==group and r.get("code") in basket}
        stocks = {r["code"] for r in selected.values()}
        n = Counter(x["status"] for x in comp.get("matches",()) if x.get("current_index") in selected)
        result[group] = {"stocks":len(stocks),"pairs":len(selected),
                         "prior":comp.get("prior_period"),"up":n["up"],"down":n["down"],"flat":n["flat"]}
        for i,row in selected.items():
            entry = {k:row.get(k) for k in ("code","name","holder","group","shares","table","disclosed_on")}
            if trusted_report(row.get("report_url")):
                entry["report"] = row["report_url"]
            match = paired.get(i) or {}
            j = match.get("prior_index")
            if type(j) is int and 0 <= j < len(previous):
                old = previous[j]
                if (old["code"]==row["code"] and old["table"]==row["table"] and old["group"]==row["group"]
                        and comparable(old["holder"])==comparable(row["holder"])):
                    change = row["shares"]-old["shares"]
                    if match["status"] == ("up" if change>0 else "down" if change<0 else "flat"):
                        entry["delta"] = change
            entries.append(entry)
    result["positions"] = sorted(entries,key=lambda x:("delta" not in x,-abs(x.get("delta",0)),-x["shares"],x["code"]))
    return result


def quarterly(funds, flows):
    rows = [flows.get("items",{}).get(code[:6]) for code in funds]
    valid = [a for a in rows if isinstance(a,list) and len(a)==2 and
             all(type(v) in (int,float) and v>=0 for v in a)]
    if valid and flows.get("as_of"):
        return {"start":flows.get("period_start"),"end":flows["as_of"],"count":len(valid),
                "subscriptions":sum(x[0] for x in valid), "redemptions":sum(x[1] for x in valid)}
    return None


def packets(state, cache, today):
    names = tracked(state)
    groups, universe = products(read(state/"request-usage/public-funds.json").get("funds",()), names)
    if len(universe)<500:
        raise ValueError("ETF catalog unavailable")
    windows = list(daily_windows(state, universe, today))[:20]
    if not windows:
        raise ValueError("no comparable daily ETF samples")
    flows = read(state/"fund-valuations/quarter-flows/latest.json")
    institutions = {}
    companies = {r[0]:r[1] for r in read(state/"quote-output/equities/catalog.json").get("CN", ())}
    periods = read(state/"quote-output/institutional-holdings.json").get("periods", ())
    for period in periods:
        q = period["period"].replace("-","")
        weights = read(cache/f"weights-{q}.json").get("members",{})
        if not weights or period["companies_scanned"] < 4000:
            continue
        positions = fund_exposure(cache,state,today,q)
        prior = next((p for p in periods if p["period"]==(period.get("comparison") or {}).get("prior_period")),None)
        for idx, members in weights.items():
            if members["date"][:7] == period["period"][:7] and members["date"] <= period["period"]:
                institutions[idx] = institutional(period,members,positions,prior,companies)
        break
    for index, name in names.items():
        funds = groups.get(index,{})
        entries = []
        daily = []
        for day, prev, rows in windows:
            point = summarize_day(funds,rows,day,prev)
            if point is None:
                continue
            if not daily:
                entries = [rows[code] for code in funds if code in rows]
                entries.sort(key=lambda r:(r["estimated_net_amount"] is None,
                                           -abs(r["estimated_net_amount"] or 0),-abs(r["delta_shares"]),r["code"]))
            daily.append(point)
        yield {"schema":1, "kind":"index", "code":index, "name":name, "tracked":len(funds),
               "products":entries, "daily":daily, "quarter":quarterly(funds, flows),
               "institutions":institutions.get(index), "balance_asof":windows[0][0]}
