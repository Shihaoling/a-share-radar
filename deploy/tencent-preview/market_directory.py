"""Small search index assembled only from local, published security masters."""
from collections import Counter
from datetime import date
import re
import unicodedata

from relay_quotes import publish
from research_valuation import read_packet

CODE = {
    "index": re.compile(r"(?:[0-9]{6}\.(?:SH|SZ)|HSI|HKTECH|HKAH|DJI|SPX|IXIC)"),
    "sector": re.compile(r"[0-9]{6}(?:\.(?:SH|SZ|TI|SI)|R\.TI)"),
    "listed": re.compile(r"[0-9]{6}\.(?:SH|SZ)"),
    "otc": re.compile(r"[0-9]{6}\.OF"),
}


def clean(label):
    if isinstance(label, str) and len(label) <= 120 and not re.search(r"[\x00-\x1f<>]", label):
        return label.strip()
    return ""


def long_names(market, names):
    """Preserve the exchange flag and restore the truncated short name for lookup."""
    for code, row in market.items():
        match = re.fullmatch(r"(XD|XR|DR)(.+)", row[1])
        if not match:
            continue
        full = clean(names.get(code))
        if full and full.startswith(match[2]) and len(full) <= 20 and "退市" not in full:
            row[1] = match[1] + full


def unique_rows(kind, records):
    valid, ambiguous = {}, set()
    for record in records:
        if not isinstance(record, dict):
            continue
        code, name = clean(record.get("code")), clean(record.get("name"))
        if not CODE[kind].fullmatch(code) or not name:
            continue
        if code in valid and valid[code]["name"] != record["name"]:
            ambiguous.add(code)
        valid[code] = record
    return {code: r for code, r in valid.items() if code not in ambiguous}


def build(assets, listed, otc):
    items = assets.get("items", [])
    sectors = unique_rows("sector", (r for r in items if isinstance(r, dict) and r.get("kind") == "sector"))
    indices = unique_rows("index", (r for r in items if isinstance(r, dict) and r.get("kind") == "index"))
    etfs = unique_rows("listed", listed.get("funds", []))
    other = unique_rows("otc", otc.get("funds", []))
    benchmarks = {}
    for fund in etfs.values():
        name, code = clean(fund.get("index_name")), clean(fund.get("index_code"))
        if name and code in indices:
            benchmarks.setdefault(code, Counter())[name] += 1
    result = {"schema": 1, "index": [], "sector": [], "listed": [], "otc": []}
    for kind, records in (("index", indices), ("sector", sectors), ("listed", etfs), ("otc", other)):
        for code, record in records.items():
            name, tag = clean(record["name"]), ""
            if kind == "index" and name == code:
                name = clean(sectors.get(code, {}).get("name")) or (
                    benchmarks[code].most_common(1)[0][0] if code in benchmarks else code)
            if kind in ("index","sector"):
                tag = clean(record.get("taxonomy"))
            if kind == "listed":
                tag = clean(record.get("index_name"))
            row = [code, unicodedata.normalize("NFKC", name)]
            if tag:
                row.append(tag)
            result[kind].append(row)
    return result


def fund_dates(listed, otc):
    """Never join a reused fund code to an earlier vehicle, nor confuse
    the initial NAV disclosure with the start of exchange trading.
    """
    def day(raw):
        if isinstance(raw,str):
            try:
                if date.fromisoformat(raw).isoformat()==raw:
                    return raw
            except ValueError:
                pass
        return ""
    dates,benchmarks={},{}
    for kind,source in (("listed",listed),("otc",otc)):
        for key,item in unique_rows(kind,source.get("funds",[])).items():
            founded=day(item.get("found_date"))
            trading=day(item.get("list_date")) if kind=="listed" else ""
            if founded or trading:
                dates[key]=[founded,trading]
            if kind=="listed" and (symbol:=clean(item.get("index_code"))):
                if CODE["index"].fullmatch(symbol) or symbol in ("HSTECH.HI","HSI.HI"):
                    benchmarks[key]=[symbol,clean(item.get("index_name")) or symbol]
    return {"schema":1,"dates":dates,"benchmarks":benchmarks}


def refresh(state, public):
    inputs = [public.parent / "valuation-history/catalog.json", state / "request-usage/public-funds.json",
              state / "request-usage/public-otc-funds.json"]
    path = public / "search.json"
    dates = state / "request-usage/market-fund-dates.json"
    marker = state / "request-usage/market-search-revision.json"
    try:
        versions = [4, *(p.stat().st_mtime_ns for p in inputs)]
    except FileNotFoundError:
        return False
    if path.is_file() and dates.is_file() and read_packet(marker).get("inputs") == versions:
        return False
    assets,listed,otc=(read_packet(p) for p in inputs)
    packet = build(assets,listed,otc)
    previous = read_packet(path)
    for key, minimum in (("index", 6), ("sector", 31), ("listed", 100), ("otc", 1000)):
        if len(packet[key]) < max(minimum, len(previous.get(key, [])) * .9):
            return False
    publish(dates,fund_dates(listed,otc))
    publish(path, packet)
    publish(marker, {"inputs": versions})
    return True
