"""Public, compact screener attributes. Join by the full share-class identifier."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import json
import math
import re

from public_snapshot_db import file_version

DIRECTORIES = ("request-usage/public-funds.json", "request-usage/public-otc-funds.json",
               "quote-output/money-fund-yields.json", "quote-output/fund-valuations/liquidity.json")
CATEGORIES = {"index":"宽基与指数","sector":"行业主题","bond":"债券型","cash":"货币型","reit":"REITs",
              "overseas":"跨境","commodity":"商品","strategy":"策略","active":"主动管理","mixed":"混合型",
              "other":"其他场内基金"}


def versions(state):
    def revision(path):
        try:
            return file_version(path)
        except FileNotFoundError:
            return None
    return tuple(revision(state / name) for name in DIRECTORIES)


def text(value):
    return value.strip()[:96] if isinstance(value, str) else ""


def number(value):
    return type(value) in (float,int) and math.isfinite(value)


def dated(value, through):
    try:
        return date.fromisoformat(value).isoformat()==value and value <= through
    except (TypeError,ValueError):
        return False


def attributes(state, screen, catalog, *, through=None):
    through = through or datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()

    def read(index):
        path = state / DIRECTORIES[index]
        if not path.exists():
            return {}
        if not 0 < path.stat().st_size <= 32_000_000:
            raise ValueError("fund directory size")
        return json.loads(path.read_bytes())

    directory = {}
    for index in (0, 1):
        for fund in read(index).get("funds", []):
            code = fund.get("code")
            if not isinstance(code,str) or not re.fullmatch(r"\d{6}\.(?:SH|SZ|OF)",code):
                continue
            if bool(index) != code.endswith(".OF"):
                continue
            if index:
                group = text(fund.get("category")) or text(fund.get("fund_type"))
            else:
                tags = [t.get("type") for t in fund.get("tags") or [] if isinstance(t,dict)]
                group = next((CATEGORIES[t] for t in tags if t in CATEGORIES),"")
            benchmark = " ".join(filter(None,(text(fund.get("index_name")),text(fund.get("index_code")))))
            directory[code] = (group or "其他",text(fund.get("manager")),benchmark)
    # One dated figure per share class replaces the separate, multi-megabyte
    # liquidity download in the screener. Detail pages keep the full record.
    liquidity = read(3)
    flows = liquidity.get("items") if liquidity.get("schema_version")==1 else None
    cash = read(2)
    returns = cash.get("items",{}) if cash.get("schema")==1 and cash.get("source")=="csrc_eid" else {}
    navs = {r["code"]:r["metrics"].get("unit_nav") for r in catalog["items"] if r.get("kind")=="fund"}
    labels = {}
    def label(value):
        return labels.setdefault(value,len(labels))

    facts, types = [], {}
    for code, _, _, day, cells in screen["rows"]:
        group, manager, benchmark = directory.get(code,("其他","",""))
        segment = "场外公募" if code.endswith(".OF") else "场内基金"
        types.setdefault(segment,set()).add(group)
        item = [label(group),label(manager),label(benchmark)]
        nav = navs.get(code) or {}
        # Per-share NAV is a dated reference only. Never rank fund prices by it.
        if number(nav.get("value")) and nav["value"]>0 and dated(nav.get("as_of"), through):
            item.extend([nav["value"],None if nav["as_of"]==day else nav["as_of"],label(text(nav.get("unit")))])
        if isinstance(flows,dict):
            row = flows.get("fund:"+code) or {}
            fields = ("float_shares","net_assets") if code.endswith(".OF") else ("volume","amount","float_shares")
            for key in fields:
                figure = row.get(key)
                if not isinstance(figure,dict) or not number(figure.get("value")) or figure["value"]<0:
                    continue
                if not dated(figure.get("as_of"), through) or not text(figure.get("unit")):
                    continue
                item.extend([None]*(6-len(item)))
                item.append([label(key),figure["value"],label(text(figure["unit"])),label(figure["as_of"])])
                break
        income = returns.get(code) or {}
        if group=="货币型" and dated(income.get("day"), through):
            annual = number(income.get("annual_pct"))
            if annual:
                cells["money_annual_pct"] = [income["annual_pct"],None,income["day"]]
            if income.get("shares") in (100,10000,1000000) and number(income.get("income")):
                # An issuer may publish just the realized income. Retain its
                # basis and date without manufacturing an annualized return.
                item.extend([None]*(7-len(item)))
                row = [income["shares"],income["income"]]
                if not annual:
                    row.append(income["day"])
                item.append(row)
        facts.append(item)
    return dict(screen, labels=list(labels), facts=facts, projected_flows=isinstance(flows,dict),
                categories={k:sorted(v) for k,v in types.items()})


def presets(screen):
    """Return every disclosed cash yield and benchmark metric, with full denominators."""
    if (screen.get("kind") != "fund" or screen.get("schema_version") != 1
            or len(screen["facts"]) != len(screen["rows"])):
        raise ValueError("invalid fund screen")
    groups, rows, facts = {}, [], []
    for (code, name, tax, day, cells), ref in zip(screen["rows"], screen["facts"]):
        market = tax or ("场外公募" if code.endswith(".OF") else "场内基金")
        family = screen["labels"][ref[0]]
        bucket = groups.setdefault((market,family), [0,set()])
        bucket[0] += 1
        bucket[1].update(key for key, cell in cells.items() if len(cell)<4 or cell[3] is not False)
        selected = {k:v for k,v in cells.items() if k.startswith("benchmark_") or k == "money_annual_pct"}
        if selected:
            rows.append([code, name, tax, day, selected])
            facts.append(ref)
    choices = [[market,count,sorted(options),family] for (market,family),(count,options) in sorted(groups.items())]
    return dict(screen, primary="presets", groups=choices, rows=rows, facts=facts)
