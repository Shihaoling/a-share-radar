"""Public, compact screener attributes. Join by the full share-class identifier."""
from datetime import date
import json
import math
import re

from public_snapshot_db import file_version

DIRECTORIES = ("request-usage/public-funds.json", "request-usage/public-otc-funds.json",
               "quote-output/money-fund-yields.json")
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


def dated(value):
    try:
        return date.fromisoformat(value).isoformat()==value
    except (TypeError,ValueError):
        return False


def attributes(state, screen, catalog):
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
        if number(nav.get("value")) and nav["value"]>0 and dated(nav.get("as_of")):
            item.extend([nav["value"],None if nav["as_of"]==day else nav["as_of"],label(text(nav.get("unit")))])
        facts.append(item)
        income = returns.get(code) or {}
        if group=="货币型" and dated(income.get("day")) and number(income.get("annual_pct")):
            cells["money_annual_pct"] = [income["annual_pct"],None,income["day"]]
    return dict(screen, labels=list(labels), facts=facts, categories={k:sorted(v) for k,v in types.items()})
