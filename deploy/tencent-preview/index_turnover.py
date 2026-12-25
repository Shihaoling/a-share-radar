"""Keep SZ component turnover distinct from figures supplied for the wider market.

The relay already receives cumulative individual quotes. Sum only observed
constituents. Never scale partial coverage, impute suspended names, mix dates,
or overwrite the price clock with the stock sample time.
"""
from datetime import date, datetime, timedelta
import json
import math
import re

from market_pulse import observed, positive

COUNTS = {"399001.SZ": 500, "399006.SZ": 100}
IDENTS = {"sz" + code[:6]: code for code in COUNTS if code.endswith(".SZ")}
COMPONENTS = {**COUNTS, "000300.SH": 300, "000905.SH": 500, "000688.SH": 50}
# SZSE / Shenzhen Securities Information, effective 2026-12-14.
# https://www.cnindex.com.cn/zh_information/notices_news/2026/202611/P020261127658591088278.pdf
# The published in/out sets apply only to the last pre-change snapshot.
# Once a new weight file is available, use it directly, never reapply a delta.
# CSI and SSE close-of-day 2026-12-11 changes, first used the following session.
# https://oss-ch.csindex.com.cn/notice/20261127153013-附件：部分指数样本调整名单.pdf
# https://www.sse.com.cn/market/sseindex/diclosure/c/c_20261127_10839235.shtml
CHANGES = {
    "000300.SH": (
        ("000958 001248 001309 001399 002008 002080 002128 002156 002281 002379 "
         "300604 300857 301200 301377 301526 600236 601168 601869 603228 603256 "
         "603268 688120 688249 688347 688361 688498 688525 688702 688729 688783").split(),
        ("000002 000596 000999 001391 300122 300251 300413 300628 300832 300896 "
         "301236 600061 600085 600515 600570 600588 600600 600845 600918 601021 "
         "601058 601117 601136 601607 601878 603369 603392 688009 688303 688472").split(),
    ),
    "000905.SH": (
        ("000636 000688 000999 001257 002240 002428 002484 002595 002636 300251 "
         "300628 300672 300765 300832 300896 300979 301511 600061 600085 600096 "
         "600570 600580 600600 600726 600845 600869 600895 600918 601021 601058 "
         "601117 601126 601136 601208 601607 601878 601933 688009 688048 688141 "
         "688147 688303 688409 688433 688472 688519 688548 688627 688630 688766").split(),
        ("000537 000785 000898 001309 002008 002281 002410 002508 002583 002851 "
         "002984 300100 300136 300144 300146 300223 300475 300604 300676 300735 "
         "300757 300857 300957 301200 301377 301526 600062 600655 600763 600764 "
         "600820 600879 600988 601019 601179 601869 601958 601991 603256 603341 "
         "603589 603858 688120 688172 688347 688361 688469 688498 688520 688702").split(),
    ),
    "000688.SH": (
        ("688172 688200 688313 688783 688825").split(),
        ("688169 688213 688220 688599 689009").split(),
    ),
    "399001.SZ": (
        ("000811 000962 001257 001270 001339 002046 002149 002364 002379 002491 "
         "002498 002536 002636 002768 002859 002975 300257 300260 300489 300503 "
         "300602 300806 300814 300903 301018 301396 301486 301638 301666 301696").split(),
        ("000099 000555 000801 000998 001213 002019 002060 002096 002139 002268 "
         "002368 002373 002416 002544 002607 002698 002701 002755 002978 300070 "
         "300229 300357 300468 300674 300682 300775 300777 300910 301039 301155").split(),
    ),
    "399006.SZ": (
        ("300570 301396 301511 301638 301656 301666 301696").split(),
        ("300002 300144 300253 300718 300888 301301 301498").split(),
    ),
}


def effective_roster(packet, code, day):
    if code not in COMPONENTS:
        return packet
    if (not isinstance(packet, dict) or packet.get("code") != code or packet.get("status") != "ready"
            or packet.get("method") != "index_weight"):
        return {}
    stamp = packet.get("as_of")
    try:
        age = (date.fromisoformat(day) - date.fromisoformat(stamp)).days
    except (TypeError, ValueError):
        return {}
    rows = packet.get("members")
    if not 0 <= age <= 45 or not isinstance(rows, list) or len(rows) != COMPONENTS[code]:
        return {}
    names = {r["code"] for r in rows if isinstance(r, dict)
             and isinstance(r.get("code"), str) and re.fullmatch(r"(?:[03]\d{5}\.SZ|6\d{5}\.SH)", r["code"])
             and (code.endswith(".SH") or r["code"].endswith(".SZ"))}
    if len(names) != len(rows):
        return {}
    if not stamp < "2026-12-14" <= day:
        return packet
    incoming, outgoing = ({s + (".SH" if s.startswith("6") else ".SZ") for s in group} for group in CHANGES[code])
    if (stamp != "2026-11-30" or incoming & names or not outgoing <= names
            or len(incoming) != len(outgoing)):
        return {}
    return {**packet, "as_of": "2026-12-14", "base_date": stamp, "adjusted": True,
            "members": [{"code": s} for s in sorted((names - outgoing) | incoming)]}


def constituent_sample(roster, quotes, now):
    """At least 98% of the roster in one 2-minute window, timed at the oldest quote."""
    day = now.date().isoformat()
    rows = roster.get("members") or []
    if not rows:
        return {}
    values = []
    for item in rows:
        symbol = item["code"]
        tick = quotes.get(symbol)
        if (isinstance(tick, dict) and tick.get("id") == symbol and observed(tick, day, now)
                and tick["quote_timestamp"][11:16] >= "09:30"):
            values.append(tick)
    if len(values) * 100 < len(rows) * 98:
        return {}
    newest = max(t["quote_timestamp"] for t in values)
    cutoff = (datetime.fromisoformat(newest) - timedelta(minutes=2)).isoformat()
    values = [t for t in values if t["quote_timestamp"] >= cutoff]
    if len(values) * 100 < len(rows) * 98:
        return {}
    through = min(t["quote_timestamp"] for t in values)
    return {"amount": round(math.fsum(t["amount"] for t in values), 2),
            "volume": round(math.fsum(t["volume"] for t in values)), "volume_unit": "share",
            "turnover_at": through, "turnover_until": newest, "turnover_roster": roster["as_of"],
            "turnover_basis": f"成分估算 · {len(values)}/{len(rows)} 只"}


def _read(path):
    try:
        result = json.loads(path.read_bytes())
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def closed(packet, code, day):
    if (packet.get("code") != code or packet.get("kind") != "index"
            or not isinstance(packet.get("liquidity"), dict)):
        return {}
    values = {}
    for key, unit in (("amount", "元"), ("volume", "股")):
        row = packet["liquidity"].get(key)
        if (not isinstance(row, dict) or row.get("source") != "index_daily"
                or row.get("as_of") != day or row.get("unit") != unit or not positive(row.get("value"))):
            return {}
        values[key] = round(row["value"], 2) if key == "amount" else round(row["value"])
    return {**values, "volume_unit": "share", "turnover_at": day, "turnover_basis": "成分日线"}


def readings(state, stocks, indices, now):
    result = {}
    today = now.date().isoformat()
    for ident, code in IDENTS.items():
        day = (indices.get(ident) or {}).get("quote_date")
        if not day or day > today:
            continue
        if day < today or now.hour >= 15:
            packet = _read(state / f"quote-output/valuation-history/index/{code}.json")
            if row := closed(packet, code, day):
                result[ident] = row
                continue
        roster = effective_roster(_read(state / f"relay/capital-flows/index-{code}.json"), code, day)
        # A restart on a nontrading day can still restore the last dated snapshot.
        clock = now if day == today else datetime.fromisoformat(day + "T15:06:00+08:00")
        if row := constituent_sample(roster, stocks, clock):
            result[ident] = row
    return result


def attach(tick, latest):
    ident = tick.get("id")
    if ident not in IDENTS:
        return tick
    clean = {k: v for k, v in tick.items() if k not in ("amount", "volume", "volume_unit", "amount_cny",
             "amount_unit", "volume_unit_label", "amount_unit_label") and not k.startswith("turnover_")}
    row = latest.get(ident)
    if row and row["turnover_at"][:10] == tick.get("quote_date"):
        clean.update(row)
    return clean


def unverified(tick):
    code = IDENTS.get(tick.get("id"))
    if not code:
        return False
    at = tick.get("turnover_at")
    if not isinstance(at, str) or at[:10] != tick.get("quote_date") or tick.get("volume_unit") != "share":
        return True
    label = tick.get("turnover_basis")
    if len(at) == 10:
        return label != "成分日线"
    match = re.fullmatch(r"成分估算 · (\d{1,3})/(\d{1,3}) 只", label) if isinstance(label, str) else None
    return not (match and int(match[2]) == COUNTS[code] and .98 * COUNTS[code] <= int(match[1]) <= COUNTS[code])


def accept(previous, row):
    if not previous:
        return True
    def order(item):
        stamp = item["turnover_at"]
        return stamp[:10], len(stamp) == 10, stamp, item.get("turnover_until", "")
    return order(row) >= order(previous)
