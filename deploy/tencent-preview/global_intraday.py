"""Publish timestamped index observations from the site's existing quote fallbacks."""

from datetime import date, datetime, time, timedelta
import fcntl
import json
import re
import sys
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from equity_board import tick
from global_indices import INDICES, SESSIONS, finite, session, with_previous_close
from market_daily import OUTPUT, publish_daily, read_daily
from pipeline.calendar import shanghai_now

TENCENT_SYMBOLS = {"HSI": "hkHSI", "HKTECH": "hkHSTECH"}
SINA_SYMBOLS = {"HKAH": "AHXH", "DJI": ".DJI", "SPX": ".INX", "IXIC": ".IXIC"}
TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
SINA = {
    "HK": "https://quotes.sina.cn/hk/api/openapi.php/HK_MinlineService.getMinline",
    "US": "https://quotes.sina.cn/us/api/openapi.php/US_MinlineNService.getMinline",
}

def due(market, now):
    local = now.astimezone(SESSIONS[market])
    clock = local.time()
    windows = session(market, local.date())
    if not windows:
        return False
    # A short post-close grace captures delayed feeds and the final tick.
    end = datetime.combine(local.date(), windows[-1][1], tzinfo=local.tzinfo)
    return any(start <= clock <= finish for start, finish in windows) or end <= local <= end + timedelta(minutes=20)


def series(market, provider, day_value, rows, now):
    try:
        day = date.fromisoformat(str(day_value))
    except ValueError:
        return None
    local = now.astimezone(SESSIONS[market])
    windows = session(market, day)
    if not windows or day > local.date() or day < local.date() - timedelta(days=14):
        return None
    points, conflicts = {}, set()
    for stamp, price in rows:
        if not isinstance(stamp, str):
            continue
        try:
            clock = time.fromisoformat(stamp)
            price = float(price)
        except (ValueError, TypeError):
            continue
        if clock.tzinfo is not None or not finite(price) or price <= 0:
            continue
        if not any(start <= clock <= end for start, end in windows):
            continue
        observed = datetime.combine(day, clock, tzinfo=local.tzinfo)
        if observed <= local:
            stamp = observed.isoformat()
            if points.setdefault(stamp, price) != price:
                conflicts.add(stamp)
    for stamp in conflicts:
        del points[stamp]
    if not points or (len(points) < 2 and day != local.date()):
        return None
    return {
        "date": day.isoformat(), "provider": provider,
        "windows": [[datetime.combine(day, edge, tzinfo=local.tzinfo).isoformat() for edge in pair] for pair in windows],
        "points": [[stamp, points[stamp]] for stamp in sorted(points)],
    }


def tencent_series(payload, symbol, now):
    if payload.get("code") != 0:
        return None
    entry = (payload.get("data") or {}).get(symbol, {}).get("data") or {}
    rows = []
    for line in entry.get("data", []):
        if isinstance(line, str) and (match := re.match(r"^(\d{2})(\d{2}) (\S+)", line)):
            rows.append((f"{match[1]}:{match[2]}", match[3]))
    packet = series("HK", "tencent", entry.get("date"), rows, now)
    quote = ((payload.get("data") or {}).get(symbol, {}).get("qt") or {}).get(symbol)
    if isinstance(quote, list) and (q := tick(quote, symbol[2:], now)):
        if not packet or q["quote_date"] > packet["date"]:
            packet = series("HK", "tencent", q["quote_date"],
                            [(q["quote_timestamp"][11:19], q["price"])], now)
        if packet and q["quote_date"] == packet["date"]:
            packet["quote"] = q
            if q.get("previous_close"):
                packet["previous_close"] = q["previous_close"]
    return packet


def sina_series(payload, market, now):
    result = payload.get("result") or {}
    if (result.get("status") or {}).get("code") != 0:
        return None
    groups = {}
    for rows in result.get("data") or []:
        if not isinstance(rows, list):
            continue
        # Only an explicit local date can begin a run of undated points.
        day = None
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("date") not in (None, ""):
                try:
                    day = date.fromisoformat(str(row["date"])).isoformat()
                except ValueError:
                    day = None
            if not day:
                continue
            points, previous = groups.setdefault(day, ([], set()))
            points.append((row.get("m"), row.get("price")))
            if row.get("prevclose") is not None:
                try:
                    value = float(row["prevclose"])
                except (TypeError, ValueError):
                    continue
                if finite(value) and value > 0:
                    previous.add(value)
    entries = []
    for day, (points, previous) in groups.items():
        if entry := series(market, "sina", day, points, now):
            if len(previous) == 1:
                entry["previous_close"] = next(iter(previous))
            entries.append(entry)
    return max(entries, key=lambda row: row["date"], default=None)


def fetch(url, key, symbol, referer):
    query = urlencode({key: symbol})
    request = Request(f"{url}?{query}", headers={"User-Agent": "Mozilla/5.0", "Referer": referer})
    with urlopen(request, timeout=7) as response:
        raw = response.read(800_001)
    payload = json.loads(raw) if len(raw) <= 800_000 else None
    if not isinstance(payload, dict):
        raise ValueError("unexpected quote payload")
    return payload


def read_series(code, now):
    if symbol := TENCENT_SYMBOLS.get(code):
        data = fetch(TENCENT, "code", symbol, "https://finance.qq.com/")
        received = shanghai_now()
        return tencent_series(data, symbol, received if 0 < (received - now).total_seconds() < 45 else now)
    symbol = SINA_SYMBOLS[code]
    market = INDICES[code][1]
    return sina_series(fetch(SINA[market], "symbol", symbol, "https://finance.sina.com.cn/"), market, now)


def merge_series(old, new):
    if not old or new["date"] > old["date"]:
        return new
    if new["date"] < old["date"] or new["provider"] != old["provider"]:
        return old
    points = dict(old["points"])
    points.update(new["points"])
    result = {**old, **new, "points": [[stamp, points[stamp]] for stamp in sorted(points)]}
    if old.get("quote", {}).get("quote_timestamp", "") > new.get("quote", {}).get("quote_timestamp", ""):
        result["quote"] = old["quote"]
    return result


def run(now, seed=False):
    markets = {market for market in SESSIONS if seed or due(market, now)}
    updates = {}
    for code in (*TENCENT_SYMBOLS, *SINA_SYMBOLS):
        if INDICES[code][1] not in markets:
            continue
        try:
            if entry := read_series(code, now):
                updates[code] = entry
        except (URLError, OSError, ValueError, TypeError, AttributeError) as error:
            print(f"{code} 分时暂不可用 ({type(error).__name__})", flush=True)
    if updates:
        with OUTPUT.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            daily = read_daily()
            before = daily.get("global_intraday", {})
            intraday = dict(before)
            for code, saved in {**before, **updates}.items():
                if code not in INDICES:
                    continue
                entry = merge_series(intraday.get(code), saved)
                history = daily.get("global_indices", {}).get(code, {}).get("history", [])
                intraday[code] = with_previous_close(entry, INDICES[code][1], history)
            # Post-close retries often return the same final tick. Preserve
            # the file version so unchanged minutes do not invalidate caches.
            if intraday != before or not daily.get("daily_revision"):
                publish_daily(OUTPUT, {**daily, "global_intraday":intraday})
    if markets:
        print(json.dumps({"global_intraday": {code:[row["date"],len(row["points"])] for code,row in updates.items()}}))


if __name__ == "__main__":
    run(shanghai_now(), seed=sys.argv[1:] == ["--seed"])
