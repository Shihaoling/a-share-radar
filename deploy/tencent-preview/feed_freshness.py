"""Check published observations against their own sessions, without sending requests.

Private diagnostics only. Cache extracted stamps, never the underlying snapshots.
Missing, undecodable and future-dated observations must not advance freshness.
"""
from datetime import date, datetime
import json
import math
from pathlib import Path

from global_indices import INDICES, SESSIONS, session
from pipeline.calendar import SHANGHAI, market_session, previous_trading_day
from public_snapshot_db import file_version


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


def overseas(packet):
    result = {"_day": packet.get("trade_date")}
    for code, info in (packet.get("global_intraday") or {}).items():
        if code not in INDICES:
            continue
        points = info.get("points")
        if points and len(points[-1]) == 2:
            stamp, price = points[-1]
            result[code] = quote({"price":price, "quote_timestamp":stamp})
    return result


def trading_since(market, now):
    local = now.astimezone(SESSIONS[market])
    for start, end in session(market, local.date()):
        if start <= local.time() < end:
            return datetime.combine(local.date(), start, local.tzinfo).timestamp()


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
            if file not in self.cache or self.cache[file][0] != version:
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

        def live(name, stamps, limit, since=None, fraction=.5):
            stamps = stamps or []
            valid = [s for s in stamps if s is not None and 0 < s <= at]
            fresh = sum(s >= max(at-limit,since or 0) for s in valid)
            status = "ready" if fresh >= max(1,math.ceil(len(stamps)*fraction)) else (
                "warming" if since and at-since < limit else "late" if valid else "missing")
            latest = datetime.fromtimestamp(max(valid),SHANGHAI).isoformat(timespec="seconds") if valid else None
            rows.append(dict(name=name,status=status,latest=latest,limit=limit,fresh=fresh,total=len(stamps)))

        if active:
            for name, file, field in (("A 股指数","live-quotes","market"),("股票","stock-quotes","stocks"),
                                      ("交易所板块","sector-quotes","sectors")):
                stamps = self.read("quote-output/"+file,lambda p:[quote(q) for q in p[field]])
                live(name,stamps,120,start,.8 if field=="market" else .5)
            etf = self.read("quote-output/etf-liquidity",lambda p:{
                venue:[quote(row.get("quote") or {},"as_of") for code,row in p["items"].items()
                       if code.endswith(venue)] for venue in (".SH",".SZ")}) or {}
            # One healthy exchange must not hide a stopped peer.
            for venue, name in ((".SH","沪市场内基金"),(".SZ","深市场内基金")):
                live(name,etf.get(venue),180,start,.25)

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

        for market, label in (("HK","港股指数"),("US","美股指数")):
            opened = trading_since(market,now)
            if opened is not None:
                packet = self.read("quote-output/daily-market",overseas) or {}
                live(label,[packet.get(k) for k,(_,m) in INDICES.items() if m==market],240,opened,1)
        news = self.read("request-usage/public-news",lambda p:instant(p["collector"]["latest_checked_end"]))
        live("资讯窗口",[news],360 if active else 600,start)
        # A model can republish these files after the source has gone silent.
        notices = self.read("quote-output/company-announcements",lambda p:instant(p["collection_checked_at"]))
        live("公告采集",[notices],240 if active else 720,start)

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
                    value = (self.read(path,overseas) or {}).get("_day")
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
