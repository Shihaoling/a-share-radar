"""Publish same-session ETF prices and turnover using the primary real-time fund quote."""
import math
import etf_supplement
import etf_minutes
import os
from time import monotonic
from datetime import datetime, time, timedelta

from pipeline.calendar import is_trading_day, shanghai_now
from pipeline.data_service import gate_state
from pipeline.stock_api import FIELDS, _Failure
from fund_history import FUNDS_SNAPSHOT, eligible_codes, read
from relay_common import STATE, relay_client
from relay_quotes import publish

API = "rt_etf_k"
QUOTE_FIELDS = "ts_code,pre_close,open,high,low,close,vol,amount,trade_time"
OUTPUT = STATE / "quote-output/etf-liquidity.json"
COOLDOWN = STATE / "relay/etf-liquidity-cooldown.json"
ROUTING = STATE / "relay/etf-liquidity-route.json"
PATTERNS = {"SH":"5*.SH", "SZ":"1*.SZ"}


def slot_delay(start, current, gate):
    """Time past the reserved slot including any pending shared gate wait."""
    late = 49 if (start.hour == 11 and start.minute >= 30) or start.hour == 15 else 46
    slot = late if start.second >= late else 16
    due = start.replace(second=slot,microsecond=0)
    if due > start:
        due = due.replace(second=late) - timedelta(minutes=1)
    return max(0,(current-due).total_seconds()) + max(gate[0],gate[1])


def trading_window(now):
    clock = now.time().replace(tzinfo=None)
    return is_trading_day(now.date()) is True and (
        time(9, 30) <= clock < time(11, 36) or time(13) <= clock < time(15, 11))


def pending_close(packet, allowed, now):
    """Try a late batch only when a venue lacks the lunch / closing print.

    A fund can legitimately have an earlier final trade. Polls are bounded
    and this check never changes the time or certifies the last-trade price.
    """
    clock = now.time().replace(tzinfo=None)
    if clock >= time(15,2):
        cutoff, minimum = "15:00", .9
    elif time(11,32) <= clock < time(12):
        cutoff, minimum = "11:29", .5
    else:
        return True
    stamp = now.date().isoformat()
    if packet.get("trade_date") != stamp:
        return True
    for market in PATTERNS:
        group = [c for c in allowed if c.endswith("."+market)]
        if not group:
            continue
        fields = packet.get("items") or {}
        times = [(fields.get(c,{}).get("quote") or {}).get("as_of") or "" for c in group]
        current = sum(t.startswith(stamp+"T") and t[11:16]>=cutoff for t in times)
        if current < minimum*len(group):
            return True
    return False


def quote_timestamp(raw):
    if not isinstance(raw, str) or len(raw) < 15:
        return None
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            stamp = datetime.strptime(raw, "%Y%m%d%H%M%S.%f")
        except ValueError:
            return None
    return shanghai_now(stamp)


def price_fields(row, stamp):
    """Do not infer a trade from last close or a zero quote on a suspended listing."""
    def positive(value):
        return type(value) in (int, float) and math.isfinite(value) and value > 0

    price = row.get("close")
    if not positive(price) or not positive(row.get("vol")):
        return {}
    result = {"price": price, "as_of": stamp}
    previous = row.get("pre_close")
    if positive(previous):
        result.update(pre_close=previous, change_pct=round(100 * (price / previous - 1), 6))
    high, low, opening = (row.get(k) for k in ("high", "low", "open"))
    if positive(low) and positive(high) and low <= price <= high:
        result.update(high=high, low=low)
        if positive(opening) and low <= opening <= high:
            result["open"] = opening
    return result


def update(previous, rows, allowed, market, now, *, receipt=None):
    """Validate each exchange independently, retaining only this session."""
    day = now.date().isoformat()
    items = dict(previous.get("items", {})) if previous.get("trade_date") == day else {}
    # Thinly traded ETFs can have an older last trade. Accept their actual times
    # only when at least one eligible peer confirms this exchange batch is current.
    reference = min(now, now.replace(hour=15, minute=1, second=59, microsecond=0))
    fresh_batch = False
    changes = {}
    valid = {}
    for row in rows:
        code = row.get("ts_code") if isinstance(row,dict) else None
        if not isinstance(code,str) or code not in allowed or not code.endswith("." + market):
            continue
        stamp = quote_timestamp(row.get("trade_time"))
        if not stamp or stamp.date() != now.date() or stamp > now:
            continue
        if not (time(9, 25) <= stamp.time() <= time(11, 31) or time(13) <= stamp.time() <= time(15, 1)):
            continue
        value, cash = row.get("vol"), row.get("amount")
        if not all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in (value,cash)) or int(value) != value:
            continue
        as_of = stamp.isoformat(timespec="seconds")
        valid[code] = max(valid.get(code,""),as_of)
        fresh_batch |= timedelta(0) <= reference - stamp <= timedelta(minutes=8)
        old = changes.get(code, items.get(code, {}))
        old_time = old.get("volume", {}).get("as_of")
        if old_time and old_time > as_of and old.get("source")!="tencent":
            continue
        entry = {"volume":{"value":int(value), "unit":"份", "label":"盘中累计成交量", "as_of":as_of},
                 "amount":{"value":cash, "unit":"元", "label":"盘中累计成交额", "as_of":as_of}}
        quote = price_fields(row, as_of)
        if quote:
            entry["quote"] = quote
        if items.get(code) != entry:
            changes[code] = entry
    if receipt is not None:
        prior = {c:items.get(c,{}).get("volume",{}).get("as_of") or "" for c in valid}
        receipt[market] = dict(valid=len(valid),fresh=fresh_batch,
                               repeated=sum(t==prior[c] for c,t in valid.items()),
                               older=sum(t<prior[c] for c,t in valid.items()),
                               inactive=sum(changes.get(c,items.get(c,{})).get("amount",{}).get("value")==0 for c in valid))
    if not fresh_batch or not changes:
        return previous
    items.update(changes)
    supplement = {"secondary":"tencent"} if any(row.get("source")=="tencent" for row in items.values()) else {}
    return {**supplement, "generated_at":now.isoformat(timespec="seconds"), "trade_date":day, "items":items,
            "source":"rt_etf_k", "source_url":"https://tushare.pro/document/2?doc_id=400"}


def markets(now, route):
    if (route.get("until") or "") > now.isoformat(timespec="seconds") and route.get("even") in PATTERNS:
        # Advance by actual sends, not elapsed slots. Only :49 runs after each cutoff.
        if route.get("pending") in PATTERNS:
            return (route["pending"],)
        # Earlier workers saved a clock-based route. Keep both venues eligible
        # at the close until the first actual send upgrades that route.
        cutoff = (now.hour == 11 and now.minute >= 30) or now.hour == 15
        if not cutoff and route.get("at16") in PATTERNS and (16<=now.second<20 or 46<=now.second<50):
            first = route["at16"]
            return (first if now.second < 46 else ("SH" if first=="SZ" else "SZ"),)
        even = route["even"]
        return (even if now.minute%2==0 else ("SH" if even=="SZ" else "SZ"),)
    return tuple(PATTERNS)


def split(now, preferred=None):
    """Keep the original minute and slot hints for a rolling deployment."""
    wanted = preferred or "SH"
    other = "SH" if wanted=="SZ" else "SZ"
    even = wanted if now.minute%2 or not preferred else other
    return dict(even=even,at16=wanted if now.second>=46 else other,
                until=(now + timedelta(minutes=11)).replace(second=0,microsecond=0).isoformat())


def start_split(now, preferred=None):
    publish(ROUTING, {**split(now, preferred), "pending":preferred or "SH"})


def project(previous, rows, allowed, selected, now):
    # Fresh Shenzhen listings must not validate a stale Shanghai batch, or vice versa.
    receipt = {}
    packet = previous
    for market in selected:
        packet = update(packet,rows,allowed,market,now,receipt=receipt)
        receipt[market]["prior"] = sum(code.endswith("."+market) for code,row in previous.get("items",{}).items()
                                         if code in allowed and row.get("source")!="tencent")
    # A combined wildcard may one day hit a row limit. Do not spend a second
    # request now. Use the next scheduled minute for the under-covered market.
    missing = [market for market,item in receipt.items() if not item["fresh"] or item["valid"] < item["prior"]*.9]
    return packet, receipt, missing


def main():
    now = shanghai_now()
    begin = monotonic()
    if not trading_window(now) or (read(COOLDOWN).get("until") or "") > now.isoformat(timespec="seconds"):
        return
    funds = read(FUNDS_SNAPSHOT)
    allowed = eligible_codes(funds)
    listed = {r["code"] for r in funds.get("funds",[]) if etf_supplement.etf(r)}
    if not allowed:
        return
    if (now.time() >= time(15,2) or time(11,32) <= now.time() < time(12)) and not pending_close(
            read(OUTPUT),listed or allowed,now):
        return
    route = read(ROUTING)
    selected = markets(now,route)
    pattern = ",".join(PATTERNS[market] for market in selected)
    FIELDS[API] = QUOTE_FIELDS
    client = None
    try:
        with relay_client("", timeout=7) as client:
            if os.environ.get("INVOCATION_ID"):
                delay = slot_delay(now,shanghai_now(),gate_state(API))
                if delay >= 4:
                    print(f"ETF deferred=late_slot delay_s={delay:.2f}",flush=True)
                    return
            sending = monotonic()
            rows = client.request_primary(API, {"ts_code":pattern})
            received = monotonic()
    except _Failure as error:
        if error.provider_reason in {"permission_denied", "points_insufficient", "unsupported_api", "authorization_denied"} or error.code == "primary_not_configured":
            publish(COOLDOWN, {"until":(now + timedelta(days=1)).isoformat(timespec="seconds"), "reason":error.provider_reason or error.code})
        elif len(selected)>1 and (error.code in {"response_too_large","invalid_payload","empty_realtime"}
                                   or error.provider_reason=="invalid_parameters"):
            start_split(now)
        print(f"{'+'.join(selected)}: {error.code} {error.provider_reason or ''}", flush=True)
        return
    finally:
        # route is set only after the shared gate actually grants a send.
        # Never extend the split deadline, including on an empty response.
        if len(selected)==1 and getattr(client,"route",None)=="primary":
            try:
                publish(ROUTING,{**route,"pending":"SZ" if selected[0]=="SH" else "SH"})
            except OSError as error:
                # A scheduling receipt cannot invalidate a successful quote response.
                print("ETF route write failed",type(error).__name__,flush=True)
    previous = read(OUTPUT)
    packet, receipt, missing = project(previous,rows,allowed,selected,shanghai_now())
    if packet is not previous:
        publish(OUTPUT,packet)
    sampled=packet
    supplemented=0
    if not missing and len(selected)>1 and monotonic()-begin<23:
        try:
            filled=etf_supplement.augment(packet,listed,shanghai_now())
            if filled is not packet:
                publish(OUTPUT,filled)
                sampled=filled
                supplemented=sum(r.get("source")=="tencent" for r in filled["items"].values())
        except (OSError, ValueError, KeyError, TypeError) as error:
            print("ETF supplement",type(error).__name__,flush=True)
    if sampled is not previous:
        etf_minutes.record(sampled,shanghai_now())
    if len(selected)>1 and missing:
        start_split(now,missing[0])
    counts=" ".join(f"{name}={data['valid']}" for name,data in receipt.items())
    flow=" ".join(f"{key}={sum(x[key] for x in receipt.values())}" for key in ("repeated","older","inactive"))
    print(f"ETF {counts} source={len(rows)} changed={int(packet is not previous)} missing={','.join(missing) or '-'} "
          f"{flow} supplement={supplemented} queue_s={sending-begin:.2f} request_s={received-sending:.2f} publish_s={monotonic()-received:.3f}",flush=True)


if __name__ == "__main__":
    main()
