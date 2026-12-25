"""Publish searchable off-exchange public fund share classes and dated NAVs."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
import re
import unicodedata
from datetime import date, timedelta
from hashlib import sha256
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

from pipeline.calendar import shanghai_now
from pipeline.funds import _Failure, _positive, _rows, _text
from pipeline.stock_api import _Client as ApiClient
from fund_history import load_token, publish, read
import fund_nav_cache as nav_cache

OUTPUT = Path("/var/lib/ashare-radar-preview/request-usage/public-otc-funds.json")
FIELDS = {"fund_basic": "ts_code,name,management,fund_type,found_date,status,invest_type,type,market",
          "fund_nav": nav_cache.NAV_FIELDS}
DOCS = {"catalog": "https://tushare.pro/document/2?doc_id=19",
        "nav": "https://tushare.pro/document/2?doc_id=119"}
CODE = re.compile(r"^\d{6}\.OF$")
PAGE_SIZE = 4000
PREVIEW_SIZE = 30
# Every literal or alias containing one of these terms can be resolved from
# the first part alone. Publish the terms with the part, never a user's query.
INDEX_TERMS = ("etf", "lof", "指数", "联接", "中证", "沪深", "国证", "上证",
               "恒生", "富时", "msci", "a50", "标普", "纳斯达克", "科创", "创业板")
INDEX_PATTERN = re.compile("|".join(map(re.escape, INDEX_TERMS)))
WHITESPACE = re.compile(r"[\s\ufeff]+")


class Client(ApiClient):
    request_fields = FIELDS

    @staticmethod
    def decode_rows(payload, api, *, primary=False):
        return _rows(payload, api, primary=primary, fields_by_api=FIELDS)


def dated(value):
    value = str(value or "")
    if not re.fullmatch(r"\d{8}", value):
        return None
    try:
        return date.fromisoformat(f"{value[:4]}-{value[4:6]}-{value[6:]}").isoformat()
    except ValueError:
        return None


def category(kind, name):
    label = (kind + " " + name).upper()
    if "FOF" in label or "基金中基金" in label or "基金中的基金" in label:
        return "FOF"
    if "QDII" in label or "国际(" in label or "国际（" in label:
        return "QDII"
    return kind or "未披露类别"


def all_pages(fetch, api, params):
    """Run through the terminal empty page. Some routes cap page sizes independently."""
    result, seen_pages = [], set()
    while len(result) < 80000:
        page = fetch(api, {**params, "offset": len(result), "limit": PAGE_SIZE})
        if not page:
            return result
        signature = (len(page), tuple(page[0].items()), tuple(page[-1].items()))
        if signature in seen_pages or len(page) > PAGE_SIZE:
            raise _Failure("invalid_pagination")
        seen_pages.add(signature)
        result.extend(page)
    raise _Failure("page_limit_reached")


def catalog_rows(records, today, token=""):
    funds = {}
    for row in records:
        code, name = row.get("ts_code"), _text(row.get("name"), token)
        if not isinstance(code, str) or not CODE.fullmatch(code) or not name:
            continue
        if row.get("market") != "O" or row.get("status") != "L":
            continue
        start = dated(row.get("found_date"))
        if start and start > today:
            continue
        kind = _text(row.get("fund_type"), token) or _text(row.get("type"), token) or ""
        funds[code] = {"code": code, "name": name, "manager": _text(row.get("management"), token),
                       "category": category(kind, name), "fund_type": kind, "found_date": start,
                       "style": _text(row.get("invest_type"), token)}
    return funds


def apply_nav(funds, records, day, today):
    for row in records:
        fund = funds.get(row.get("ts_code"))
        stamp, ann = dated(row.get("nav_date")), dated(row.get("ann_date"))
        if not fund or not stamp or stamp != day:
            continue
        if row.get("ann_date") not in (None,"") and not ann:
            continue
        if not (fund.get("found_date") or "") <= stamp <= today or (ann and not stamp <= ann <= today):
            continue
        if (stamp, ann or "") < (fund.get("nav_date") or "", fund.get("ann_date") or ""):
            continue
        nav = _positive(row.get("unit_nav"))
        if nav is not None:
            # The primary release supersedes the provisional disclosure,
            # including on an identical valuation date.
            fund.pop("nav_source",None)
            accumulated = _positive(row.get("accum_nav"))
            if accumulated is None and stamp == fund.get("nav_date"):
                accumulated = fund.get("accum_nav")
            fund.update(nav=nav, accum_nav=accumulated, nav_date=stamp, ann_date=ann)


def directory_summary(packet):
    funds = packet["funds"]
    disclosed = [row for row in funds
                 if type(row.get("nav")) in (int, float) and isfinite(row["nav"])]
    summary = {key: packet[key] for key in ("schema_version", "market", "generated_at", "catalog_as_of", "categories")}
    summary.update(fund_count=len(funds), nav_count=len(disclosed),
                   manager_count=len({row["manager"] for row in funds if row.get("manager")}),
                   latest_nav_date=max((row.get("nav_date") or "" for row in disclosed), default=""))
    return summary


def _preview_rows(rows):
    ordered = sorted(rows, key=lambda row: row["code"])
    ordered.sort(key=lambda row: row.get("nav_date") or "", reverse=True)
    return ordered[:PREVIEW_SIZE]


def publish_preview(output, packet, *, revision=None):
    """Project the first default-sorted page without contacting the provider."""
    preview = dict(directory_summary(packet), funds=_preview_rows(packet["funds"]))
    if revision:
        preview["revision"] = revision
    output = Path(output)
    publish(output.with_name(output.stem + "-preview.json"), preview)
    return preview


def _columns(rows, *keys):
    """Encode repeated manager names and dates once. Preserve missing disclosures."""
    columns = {}
    for key in keys:
        dictionary = {}
        indices = [dictionary.setdefault(row.get(key), len(dictionary)) for row in rows]
        columns[key] = [list(dictionary), indices]
    # The six-digit share code is reconstructed separately in each packet.
    codes = [int(row["code"][:6]) for row in rows]
    columns["steps"] = [code-prior for code, prior in zip(codes, [0]+codes)]
    return columns


def _search_columns(letters, summary):
    search = _columns(letters, "manager", "category", "nav_date")
    lengths, tails, previous = [], [], ""
    for row in letters:
        name = row["name"]
        prefix = os.path.commonprefix((previous, name))
        # JavaScript String.slice counts UTF-16 units, including surrogate pairs.
        lengths.append(len(prefix.encode("utf-16-le")) // 2)
        tails.append(name[len(prefix):])
        previous = name
    filing_codes = [r["code"] for r in letters if r.get("nav_source")=="csrc_eid"]
    if filing_codes:
        search["filing_codes"]=filing_codes
    search.update(summary, prefix=lengths, names=tails)
    return search


def _publish_stream(path, letters, summary, search):
    """One JSON array. Its sole comma + LF separates two self-contained parts."""
    default = {row["code"] for row in _preview_rows(letters)}
    first, rest = [], []
    for row in letters:
        text = "\0".join((row["name"], row["code"], row.get("manager") or ""))
        key = WHITESPACE.sub("", unicodedata.normalize("NFKC", text).lower())
        (first if row["code"] in default or INDEX_PATTERN.search(key) else rest).append(row)
    if not rest:
        publish(path, search)
        return
    head, tail = _search_columns(first, summary), _search_columns(rest, summary)
    head["index_terms"] = INDEX_TERMS
    for part, group, label in ((head, first, "index-v1"), (tail, rest, "other-v1")):
        part.update(revision=search["revision"], source_part=label,
                    total_count=len(letters), fund_count=len(group))
    # JSON string values escape literal newlines. Even names containing commas
    # or quotes cannot end the first packet early. Keep normal JSON fallback.
    raw = ("[" + ",\n".join(json.dumps(part, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                           for part in (head, tail)) + "]\n").encode()
    if path.is_file() and path.read_bytes() == raw:
        return
    with NamedTemporaryFile(dir=path.parent, prefix="otc-stream-", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(raw)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def publish_search(output, packet):
    """Project two compatible name indexes and a shared, separately fetched NAV supplement.

    All come from one completed publication, with no new provider requests.
    The name order compresses adjacent classes. The NAV supplement is in code order.
    Clients verify the revision and each code/date pair before joining the two.
    """
    rows = packet["funds"]
    if (packet["market"] != "O" or not rows or
            any(not CODE.fullmatch(r["code"]) or not r["name"] for r in rows)
            or len({r["code"] for r in rows}) != len(rows)):
        raise ValueError("invalid public share directory")
    letters = sorted(rows, key=lambda row: (row["name"], row["code"]))
    summary = directory_summary(packet)
    search = _search_columns(letters, summary)
    ordered = sorted(rows, key=lambda row: row["code"])
    values = _columns(ordered, "nav_date", "found_date", "ann_date", "fund_type")
    values.update({f: [r.get(f) for r in ordered] for f in ("nav", "accum_nav")})
    values.update({f: search[f] for f in ("schema_version", "market", "generated_at", "catalog_as_of", "fund_count")})
    raw = json.dumps([search, values], ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    search["revision"] = values["revision"] = sha256(raw.encode()).hexdigest()[:20]
    base = Path(output)
    publish(base.with_name(base.stem + "-values.json"), values)
    publish(base.with_name(base.stem + "-search.json"), search)
    _publish_stream(base.with_name(base.stem + "-search-stream.json"), letters, summary, search)
    return search


VALUE_FIELDS = ("nav", "accum_nav", "nav_date", "ann_date", "nav_source")


def disclosure_key(fund):
    return tuple(fund.get(k) for k in VALUE_FIELDS)


def publish_bundle(output, packet):
    """Final preview points at already published, version-matched values."""
    search = publish_search(output, packet)
    publish(Path(output), packet)
    publish_preview(output, packet, revision=search["revision"])


@contextmanager
def directory_writer(output):
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".publish.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def publish_disclosures(output, cache, now):
    """Propagate late verified disclosures to search without an API request.

    Only merge an existing exact share class. Never synthesize NAV from
    another suffix and never move the directory clock for a cache hit.
    """
    now = shanghai_now(now)
    output = Path(output)
    if not output.is_file():
        return 0
    with directory_writer(output):
        packet = read(output)
        entries = packet.get("funds")
        if (packet.get("market") != "O" or packet.get("schema_version") != 1
                or not isinstance(entries, list) or not entries):
            return 0
        stamp = now.isoformat(timespec="seconds")
        if (packet.get("generated_at") or "") > stamp:
            return 0
        funds = {row.get("code"): row for row in entries if isinstance(row, dict)
                 and CODE.fullmatch(str(row.get("code") or ""))}
        if len(funds) != len(entries):
            return 0
        snapshot = {code: disclosure_key(row) for code, row in funds.items()}
        for day in nav_cache.recent_disclosures(now):
            receipt = nav_cache.verified(Path(cache)/("fund_nav-"+day), day, now)
            if not receipt or receipt[0].isoformat(timespec="seconds") < (packet.get("generated_at") or ""):
                continue
            try:
                rows = nav_cache.normalize(receipt[1], day, now.date(), ambiguous=set())
            except _Failure:
                continue
            apply_nav(funds, rows.values(), day, now.date().isoformat())
            del rows, receipt
        changed = sum(snapshot[k] != disclosure_key(row) for k,row in funds.items())
        if changed:
            packet["generated_at"] = stamp
            publish_bundle(output, packet)
        return changed


def collect(output=OUTPUT, now=None, fetch=None, *, cache=None):
    now = shanghai_now(now)
    today = now.date().isoformat()
    old = read(Path(output))
    previous = {row["code"]: row for row in old.get("funds", []) if isinstance(row, dict) and row.get("code")}
    token = load_token()
    if fetch is None:
        if cache is None and Path(output)==OUTPUT:
            cache=nav_cache.CACHE
        if not token:
            raise _Failure("not_configured")
        def fetch(api, params):
            client = Client(token, {"max_requests": 1, "timeout_seconds": 18, "budget_seconds": 55}, now)
            return client.request(api, params)

    as_of = old.get("catalog_as_of") or ""
    if previous and as_of[:10] == today:
        funds = previous
    else:
        rows = all_pages(fetch, "fund_basic", {"market": "O", "status": "L"})
        funds = catalog_rows(rows, today, token)
        if not funds:
            raise _Failure("empty_catalog")
        as_of = now.isoformat(timespec="seconds")
        for code, fund in funds.items():
            prior = previous.get(code) or {}
            if (prior.get("nav_date") or "") < (fund.get("found_date") or ""):
                continue
            for field in VALUE_FIELDS:
                if prior.get(field) is not None:
                    fund[field] = prior[field]

    # Delayed FOF and QDII filings share the same date-checked source as the charts.
    errors, queried = [], []
    for age, session in enumerate(nav_cache.recent_disclosures(now)):
        try:
            rows = (nav_cache.refresh(fetch,session,now,age,cache) if cache is not None else
                    all_pages(fetch,"fund_nav",{"market":"O","nav_date":session.replace("-","")}))
            apply_nav(funds, rows, session, today)
            if rows:
                queried.append(session)
        except _Failure as error:
            errors.append(error.code)
            if error.code in {"incomplete_snapshot","conflicting_snapshot","empty_response"}:
                continue
            break
    if previous and not queried and errors:
        raise _Failure(errors[0])

    # Some FOF and non-daily share classes file weekly or monthly. Rotate a
    # small batch of exact codes; a missing currency-fund NAV cannot be
    # inferred from a money-market return.
    cursor = old.get("gap_cursor") or ""
    gaps = sorted(code for code, fund in funds.items()
                  if not fund.get("nav") and fund["category"] != "货币型")
    candidates = [code for code in gaps if code > cursor] + [code for code in gaps if code <= cursor]
    selected = candidates[:8]
    if selected and not errors:
        try:
            records = all_pages(fetch, "fund_nav", {"ts_code": ",".join(selected), "market": "O",
                                "start_date": (now.date() - timedelta(days=180)).strftime("%Y%m%d"),
                                "end_date": now.date().strftime("%Y%m%d")})
            for row in records:
                code = row.get("ts_code")
                stamp = dated(row.get("nav_date"))
                if code in selected and stamp:
                    apply_nav(funds, [row], stamp, today)
            cursor = selected[-1]
        except _Failure as error:
            errors.append(error.code)
    counts = {}
    for share in funds.values():
        counts[share["category"]] = counts.get(share["category"], 0) + 1
    payload = {"schema_version": 1, "generated_at": now.isoformat(timespec="seconds"),
               "catalog_as_of": as_of, "sources": DOCS, "market": "O",
               "categories": counts, "queried_nav_dates": queried, "gap_cursor": cursor, "errors": errors,
               "funds": sorted(funds.values(), key=lambda f: f["code"])}
    # No writer lock while acquiring data. A concurrent late release may
    # have advanced the valuations while this directory was in flight.
    with directory_writer(output):
        saved = read(Path(output))
        if (saved.get("generated_at") or "") > (old.get("generated_at") or ""):
            for row in saved.get("funds", ()):
                candidate = funds.get(row["code"])
                if (candidate and row.get("nav") and row.get("name") == candidate.get("name")
                        and (row.get("nav_date") or "") >= (candidate.get("found_date") or "")
                        and (row.get("nav_date") or "",row.get("nav_source") != "csrc_eid",row.get("ann_date") or "") >=
                            (candidate.get("nav_date") or "",candidate.get("nav_source") != "csrc_eid",
                             candidate.get("ann_date") or "")):
                    candidate.update({field: row.get(field) for field in VALUE_FIELDS})
            payload["generated_at"] = max(payload["generated_at"], saved["generated_at"])
        publish_bundle(output, payload)
    return payload


if __name__ == "__main__":
    data = collect()
    print(json.dumps({"shares": len(data["funds"]), "with_nav": sum(bool(x.get("nav")) for x in data["funds"]),
                      "dates": data["queried_nav_dates"], "errors": data["errors"]}))
