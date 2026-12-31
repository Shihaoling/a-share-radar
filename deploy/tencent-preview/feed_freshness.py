"""Check published observations against their own sessions, without sending requests.

Private diagnostics only. Cache extracted stamps, never the underlying snapshots.
Missing, undecodable and future-dated observations must not advance freshness.
"""
from collections import Counter
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path

from board_quote_watch import STOCK
from global_indices import INDICES, SESSIONS, last_completed, session, valid_close
from pipeline.calendar import SHANGHAI, market_session, previous_trading_day
from public_snapshot_db import file_version, reusable_version


def instant(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo else None
    except (ValueError, OSError, OverflowError):
        return None


def quote(row, field="quote_timestamp"):
    price = row.get("price")
    if type(price) in (int, float) and math.isfinite(price) and price > 0:
        return instant(row.get(field))


def listed_counts(directory):
    return Counter(code[-2:] for code in directory if STOCK.fullmatch(code))


def board_stamps(packet):
    # The homepage is a small priority pool. Check the full board separately
    # and count a security only once even if a truncated packet repeats it.
    unique = {}
    for row in packet["stocks"]:
        code = row.get("id") if isinstance(row, dict) else None
        if isinstance(code, str) and STOCK.fullmatch(code):
            stamp = quote(row)
            if code not in unique or stamp and stamp > (unique[code] or 0):
                unique[code] = stamp
    venues = {}
    for code, stamp in unique.items():
        venues.setdefault(code[-2:], []).append(stamp)
    return venues


def close_dates(item):
    # Only cache dates of usable daily bars. A complete minute curve or an
    # unconfirmed last quote must never satisfy an independent close check.
    history = item.get("history") if isinstance(item, dict) else None
    if not isinstance(history, list):
        return ()
    return tuple(sorted({r["date"] for r in history if valid_close(r)
                         and isinstance(r.get("date"), str) and len(r["date"]) == 10}, reverse=True))


def overseas(packet):
    indices = packet.get("global_indices")
    dates = {k:close_dates(indices.get(k)) for k in INDICES} if isinstance(indices, dict) else {}
    result = {"_day": packet.get("trade_date"), "_closes": dates}
    curves = packet.get("global_intraday")
    if not isinstance(curves, dict):
        return result
    for code, info in curves.items():
        if code not in INDICES or not isinstance(info, dict):
            continue
        points = info.get("points")
        if (isinstance(points, list) and points and isinstance(points[-1], (list, tuple))
                and len(points[-1]) == 2):
            stamp, price = points[-1]
            result[code] = quote({"price":price, "quote_timestamp":stamp})
    return result


def daily_receipt(market, now, dates):
    """Allow time for the existing close reconciliation, including short sessions."""
    end = last_completed(market, now)
    target = end.date().isoformat()
    hour, minute = (23, 30) if market == "HK" else (12, 25)
    deadline = end.astimezone(SHANGHAI).replace(hour=hour, minute=minute, second=0, microsecond=0)
    def observed(items):
        for stamp in items:
            if stamp > target:
                continue
            try:
                day = date.fromisoformat(stamp)
            except ValueError:
                continue
            if day.isoformat() == stamp and session(market, day):
                return stamp
    seen = [observed(dates.get(k, ())) for k,(_,m) in INDICES.items() if m == market]
    fresh = seen.count(target)
    status = "ready" if fresh == len(seen) else (
        "warming" if now < deadline else "late" if all(seen) else "missing")
    return dict(name=("港股" if market == "HK" else "美股")+"正式日线", status=status,
                latest=min(seen) if all(seen) else None, expected=target, fresh=fresh, total=len(seen))


def overseas_window(market, now):
    """Current trading window, or today's continuous close and auction end."""
    local = now.astimezone(SESSIONS[market])
    windows = session(market, local.date())
    if not windows:
        return None, None
    end = datetime.combine(local.date(), windows[-1][1], local.tzinfo)
    # Hong Kong's providers end at different points of the closing auction.
    # Its extra minutes are welcome but not required for every series.
    close = end - timedelta(minutes=10) if market=="HK" else end
    if local >= close:
        return None, (close, end)
    for start, finish in windows:
        if start <= local.time() < finish:
            return datetime.combine(local.date(), start, local.tzinfo).timestamp(), None
    return None, None


class FeedFreshness:
    def __init__(self, state):
        self.state = Path(state)
        self.cache = {}
        self.issues = set()

    def read(self, file, extract):
        path = self.state / (file + ".json")
        try:
            version = file_version(path)
            if not 0 < version[2] <= 16_000_000:
                return None
            version = reusable_version(version)
            if version is None or file not in self.cache or self.cache[file][0] != version:
                value = extract(json.loads(path.read_bytes()))
                self.cache[file] = version, value
            return self.cache[file][1]
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError):
            return None

    def scan(self, now):
        now = now.astimezone(SHANGHAI)
        at = now.timestamp()
        phase = market_session(now)["phase"]
        active = phase in {"morning","afternoon","closing_auction"}
        start = now.replace(hour=9 if phase=="morning" else 13,minute=30 if phase=="morning" else 0,
                            second=0,microsecond=0).timestamp() if active else None
        rows = []

        def live(name, stamps, limit, since=None, fraction=.5, minimum=0):
            stamps = stamps or []
            valid = [s for s in stamps if s is not None and 0 < s <= at]
            fresh = sum(s >= max(at-limit,since or 0) for s in valid)
            total = max(minimum, len(stamps))
            status = "ready" if fresh >= max(1,math.ceil(total*fraction)) else (
                "warming" if since and at-since < limit else "late" if valid else "missing")
            latest = datetime.fromtimestamp(max(valid),SHANGHAI).isoformat(timespec="seconds") if valid else None
            rows.append(dict(name=name,status=status,latest=latest,limit=limit,fresh=fresh,total=total))

        if active:
            # Match the auction to the latest continuous trading window.
            # Retain its lower bound, but do not revive any older quote.
            # Publication clocks for news, reports and filings keep running.
            auction = (int(at-now.replace(hour=14,minute=57,second=0,microsecond=0).timestamp())
                       if phase == "closing_auction" else 0)
            for name, file, field in (("A 股指数","live-quotes","market"),("股票","stock-quotes","stocks"),
                                      ("交易所板块","sector-quotes","sectors")):
                stamps = self.read("quote-output/"+file,lambda p:[quote(q) for q in p[field]])
                live(name,stamps,120+auction,start,.8 if field=="market" else .5)
            counts = self.read("sector-directory/stock-names",listed_counts) or {}
            boards = self.read("quote-output/board-stock-quotes",board_stamps) or {}
            # A healthy, liquid venue must not mask a silent peer. Observations
            # carry last-trade times, which are sparser on the Beijing market.
            for venue, name, limit, fraction in (("SH","沪市股票",120,.8),("SZ","深市股票",120,.8),
                                                 ("BJ","北交所股票",180,.5)):
                live(name,boards.get(venue),limit+auction,start,fraction,counts.get(venue,0))
            etf = self.read("quote-output/etf-liquidity",lambda p:{
                venue:[quote(row.get("quote") or {},"as_of") for code,row in p["items"].items()
                       if code.endswith(venue)] for venue in (".SH",".SZ")}) or {}
            # One healthy exchange must not hide a stopped peer.
            for venue, name in ((".SH","沪市场内基金"),(".SZ","深市场内基金")):
                live(name,etf.get(venue),180+auction,start,.25)

        reports = self.read("research-reports/collection",lambda p:instant(p["last_success"]))
        if active:
            live("研报采集",[reports],240,start)
        else:
            # The hourly overnight window straddles midnight. The two
            # trading-only windows can be absent on holidays and weekends.
            minute = now.hour*60+now.minute
            long_break = 570 <= minute < 710 or 780 <= minute < 910
            limit = 9300 if long_break else 4200 if minute < 430 or minute >= 1320 else 1800
            live("研报采集",[reports],limit)
        if 442 <= now.hour*60+now.minute < 1380:
            sources = self.read("quote-output/policy-watch",lambda p:{
                key:instant(item.get("last_success")) for key,item in p["sources"].items()}) or {}
            # Publication dates do not measure whether the feeds were polled.
            names = ("主数据源政策库","中国政府网","国家发展改革委","中国人民银行","中国证监会")
            live("政策采集",[sources.get(name) for name in names],4200,fraction=1)

        packet = self.read("quote-output/daily-market",overseas) or {}
        for market, label in (("HK","港股指数"),("US","美股指数")):
            try:
                rows.append(daily_receipt(market, now, packet.get("_closes", {})))
            except ValueError:
                # An out-of-range calendar cannot imply a verified close.
                rows.append(dict(name=label[:2]+"正式日线",status="missing",latest=None))
            opened, closing = overseas_window(market,now)
            if opened is None and not closing:
                continue
            stamps = [packet.get(k) for k,(_,m) in INDICES.items() if m==market]
            if not closing:
                live(label,stamps,240,opened,1)
                continue
            # Keep a separate post-close receipt until local midnight. A
            # publish timestamp or the fastest constituent cannot satisfy it.
            close, end = closing
            valid = [s for s in stamps if s and 0 < s <= min(at,end.timestamp())]
            fresh = sum(s >= close.timestamp() for s in valid)
            status = "ready" if fresh==len(stamps) else (
                "warming" if at-close.timestamp()<240 else "late" if valid else "missing")
            latest = datetime.fromtimestamp(min(valid),SHANGHAI).isoformat(timespec="minutes") if valid else None
            rows.append(dict(name=label[:2]+"盘末分时",status=status,latest=latest,
                             expected=close.astimezone(SHANGHAI).isoformat(timespec="minutes"),
                             fresh=fresh,total=len(stamps)))
        news = self.read("request-usage/public-news",lambda p:instant(p["collector"]["latest_checked_end"]))
        live("资讯窗口",[news],360 if active else 600,start)
        # A model can republish these files after the source has gone silent.
        notices = self.read("quote-output/company-announcements",lambda p:instant(p["collection_checked_at"]))
        live("公告采集",[notices],360 if active else 720,start)

        # Allow the evening reconciliation to complete. Do not demand a new
        # NAV, statement or quarter's holdings from an issuer that has not filed.
        day = previous_trading_day(now.date(),include_today=now.hour>=22)
        if day:
            for name, path, field in (("日线","quote-output/daily-market","trade_date"),
                                      ("市场基本面","quote-output/market-fundamentals","as_of"),
                                      ("基金估值目录","request-usage/public-fund-screen","as_of"),
                                      ("资金流向","quote-output/capital-flows/overview","target_session")):
                # The same file may expose two different clocks.
                if field=="trade_date":
                    value = packet.get("_day")
                else:
                    value = self.read(path,lambda p:p.get(field))
                try:
                    observed = date.fromisoformat(value)
                    if observed > now.date():
                        raise ValueError
                    status = "ready" if observed>=day else "late"
                except (ValueError,TypeError):
                    value,status = None,"missing"
                rows.append(dict(name=name,status=status,latest=value,expected=day.isoformat()))
        issues = {r["name"] for r in rows if r["status"] in ("late","missing")}
        if issues != self.issues:
            print(json.dumps({"event":"feed_freshness","delayed":sorted(issues),
                              "cleared":sorted(self.issues-issues)},ensure_ascii=False),flush=True)
            self.issues = issues
        return rows
