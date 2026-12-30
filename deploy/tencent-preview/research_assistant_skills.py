"""Read-only evidence skills backed by the same published snapshots as the site."""

from contextlib import closing
from market_pulse import daily_value, observed_history
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import math
from pathlib import Path
from statistics import median
from math import isfinite
import re
import socket
import unicodedata
import research_stock_board as stock_board
from urllib.parse import urlencode

from disclosure_queue import published_excerpt
from policy_documents import classify, government_link, document_id, model_documents, verified_milestone
from broad_etf_evidence import broad_evidence
from report_reading import report_sections, locate, scope
import report_text_search
from pipeline.calendar import previous_trading_day, shanghai_now
from global_indices import INDICES as GLOBAL_INDICES, SESSIONS as GLOBAL_SESSIONS, last_completed
from market_regime import observed
from research_metric_catalog import ALIASES as METRIC_ALIASES, CATALOG, CODES, REPORT_ID, valid_subject
from research_valuation import asset_metrics

STATE = Path("/var/lib/ashare-radar-preview")
SITE = Path("/srv/ashare-radar-preview/public/data")
MAX_FILE = 16_000_000
RESEARCH_SOCKET = "/run/ashare-asset-research/research.sock"
STATES = {-2: "大幅下降", -1: "抖动下降", 0: "波动", 1: "波动上升", 2: "快速上升"}
ALIASES = {
    "886069.TI": ("具身智能", "聚生智能"),
    "886033.TI": ("CPO",),
    "885728.TI": ("AI",),
    "885957.TI": ("东数西算",),
    "sz399006": ("创业板",),
    "sz399001": ("深成指",),
    "sh000001": ("沪指",),
    "HKTECH": ("恒生科技", "恒科"),
    "HKAH": ("恒生AH股H指数",),
    "DJI": ("道指", "道琼斯"),
    "SPX": ("标普500", "标普", "S&P 500"),
    "IXIC": ("纳指", "纳斯达克", "纳斯达克指数"),
}


@dataclass
class Evidence:
    label: str
    href: str
    latest: str
    count: int
    facts: dict
    document_links: dict | None = None

    def source(self):
        return {"label": self.label, "href": self.href, "date": self.latest, "count": self.count}


def report_link(ident, page=None):
    params = {"id":ident}
    if type(page) is int and 1 <= page <= 10000:
        params["page"] = page
    return "/reports/?" + urlencode(params)


STORY_ID = re.compile(r"(?:channel|stock-api)-news-[a-f0-9]{24}")


def news_link(row):
    """A permanent reference is tied to one public item and its Shanghai date."""
    ident = row.get("id")
    if not isinstance(ident, str) or not STORY_ID.fullmatch(ident):
        return "/#news"
    day = date_of(row.get("published_at"))
    try:
        if datetime.fromisoformat(day).date().isoformat() == day:
            return f"/?story={ident}&day={day}#news"
    except ValueError:
        pass
    return "/#news"


def source_items(ident, facts, document_links=None):
    """Concrete articles/announcements/reports behind an evidence skill."""
    rows = []
    if ident == "news":
        for row in facts.get("articles", [])[:5]:
            ident_value = row.get("id")
            if not isinstance(ident_value, str) or not ident_value or not row.get("title"):
                continue
            rows.append({
                "id": ident_value, "kind": "资讯", "title": row["title"],
                "date": date_of(row.get("published_at", "")),
                "meta": row.get("source", ""), "excerpt": row.get("published_summary", ""),
                "href": news_link(row), "ref_href": "/data/cloud-articles/" + sha256(ident_value.encode()).hexdigest() + ".json",
            })
    elif ident == "policy":
        for row in facts.get("publications", [])[:12]:
            ident_value = row.get("id")
            url = government_link((document_links or {}).get(ident_value))
            if not url or document_id(url) != ident_value or not row.get("title"):
                continue
            rows.append({
                "id": ident_value, "kind": "政策", "title": row["title"],
                "date": date_of(row.get("date", "")),
                "meta": " · ".join(filter(None, ("草案解读" if row.get("draft") and row.get("stage")=="政策解读" else row.get("stage"), row.get("source"),
                                                   "区域事项" if row.get("regional") else ""))),
                "excerpt": row.get("excerpt", ""), "href": "/#news-policy", "ref_href": url,
            })
    elif ident == "announcements":
        for row in facts.get("titles", [])[:5]:
            ident_value = row.get("id")
            if not isinstance(ident_value, str) or not ident_value or not row.get("title"):
                continue
            rows.append({
                "id": ident_value, "kind": "公告", "title": row["title"],
                "date": date_of(row.get("date", "")),
                "meta": " · ".join(filter(None, (row.get("name", ""), row.get("code", "")))),
                "excerpt": row.get("summary", ""), "href": "/#news-announcements", "ref_href": "",
            })
    elif ident == "reports":
        seen = set()
        for detail in ([facts] if facts.get("report") else facts.get("matched_reports", [])):
            report = detail.get("report") or {}
            ident_value = report.get("id")
            if not isinstance(ident_value, str) or not REPORT_ID.fullmatch(ident_value) or ident_value in seen:
                continue
            seen.add(ident_value)
            page = detail.get("matched_page")
            page_label = f"原文第 {page} 页" if type(page) is int and 1 <= page <= 10000 else ""
            rows.append({
                "id": ident_value, "kind": "研报", "title": report.get("title", ""),
                "date": date_of(report.get("date", "")),
                "meta": " · ".join(filter(None, (report.get("broker", ""), page_label or report.get("author", "")))),
                "excerpt": ("原文提及 " + "、".join(detail["matched_terms"]) if page_label and detail.get("matched_terms")
                            else (detail.get("published_summary") or "")[:220]),
                # Never trust a link from collected data; rebuild the canonical local route.
                "href": report_link(ident_value, page), "ref_href": "",
            })
        for row in facts.get("titles", []):
            ident_value = row.get("id")
            if not isinstance(ident_value, str) or not REPORT_ID.fullmatch(ident_value) or ident_value in seen or len(rows) >= 5:
                continue
            seen.add(ident_value)
            rows.append({
                "id": ident_value, "kind": "研报", "title": row.get("title", ""),
                "date": date_of(row.get("date", "")), "meta": "研报目录",
                "excerpt": "", "href": "/reports/?" + urlencode({"id": ident_value}), "ref_href": "",
            })
    return [row for row in rows if row["title"]]


class ResearchConnection(HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(RESEARCH_SOCKET)


def research_record(kind, code, *, compact=False):
    if not valid_subject(kind, code):
        return {}
    try:
        with closing(ResearchConnection("localhost", timeout=.65)) as client:
            route = "/read-only/quote" if compact else "/read-only"
            client.request("GET", f"{route}/data/asset-research/{kind}/{code}.json")
            with client.getresponse() as response:
                if response.status != 200:
                    return {}
                raw = response.read(2_000_001)
                value = json.loads(raw) if len(raw) <= 2_000_000 else {}
        return value if isinstance(value, dict) else {}
    except (OSError, HTTPException, ValueError):
        return {}


def read(where, filename):
    try:
        with (where / filename).open("rb") as stream:
            raw = stream.read(MAX_FILE + 1)
        value = json.loads(raw) if len(raw) <= MAX_FILE else None
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def normalized(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def relevance(terms, *fields):
    """Rank exact identifiers/titles ahead of matches in supporting fields."""
    fields = [normalized(value) for value in fields if isinstance(value, str) and value]
    return max((4 if word in fields else
                3 if fields and word in fields[0] else
                1 if any(word in field for field in fields) else 0
                for word in map(normalized, terms) if word), default=0)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def date_of(value):
    return value[:10] if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value[:10]) else ""


def clock(value, now):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(now.tzinfo) if parsed.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def project(row, fields):
    return {key: row[key] for key in fields if key in row and row[key] is not None}


def matches(row, term):
    code = row.get("id", row.get("code", ""))
    term = normalized(term)
    return bool(term and any(term in normalized(value) for value in
                (code, row.get("name", ""), *ALIASES.get(code, ()))))


TREND_GROUPS = {"sw":"申万一级","exchange":"交易所板块","ths":"同花顺"}


def trend_distribution(packet, context):
    """Match the client window exactly. Never mix the previous close into a current-day rank."""
    group = context.get("trend_group", "sw")
    window = context.get("window",10)
    end = date_of(packet.get("expected_date"))
    if not end or group not in TREND_GROUPS or window not in (5,10,20):
        return [],None
    boards = [r for r in packet.get("boards",[]) if r.get("group")==group]
    def sample(row):
        return (row.get("windows") or {}).get(str(window)) or {}
    start = next((date_of(sample(r)["start_date"]) for r in [*packet.get("market",[]),*boards]
                  if r.get("as_of")==end and date_of(sample(r).get("start_date"))),None)
    if not start or start>=end:
        return [],None
    def comparable(row):
        data = sample(row)
        change = data.get("return_pct")
        return (row.get("as_of")==end and data.get("start_date")==start and
                type(data.get("state")) is int and data["state"] in STATES and
                type(change) in (int,float) and isfinite(change))
    current = [r for r in boards if comparable(r)]
    if not current:
        return [],None
    current.sort(key=lambda r:(-sample(r)["return_pct"],r["id"]))
    changes = [sample(r)["return_pct"] for r in current]
    counts = {label:0 for label in STATES.values()}
    for row in current:
        counts[STATES[sample(row)["state"]]] += 1
    summary = {"group":TREND_GROUPS[group],"window":window,"start":start,"end":end,
               "universe":len(boards),"total":len(current),"median_pct":median(changes),
               "advancing":sum(c>0 for c in changes),"declining":sum(c<0 for c in changes),
               "unchanged":changes.count(0),"counts":counts,
               "highest":project(current[0],("name","id"))|{"return_pct":changes[0]},
               "lowest":project(current[-1],("name","id"))|{"return_pct":changes[-1]}}
    selected = [current[0],current[-1]]
    # Prefer the user's open board, then a real example with comparable leaders.
    ident = next((s.get("code") for s in context.get("subjects",[]) if s.get("type")=="sector"),None)
    active = context.get("trend_filter")
    candidates = [row for row in current if row["id"]==ident] if ident else []
    if not candidates:
        candidates = [r for r in current if not active or str(sample(r)["state"])==active]
    stocks = packet.get("stocks") or {}
    for row in candidates:
        leaders = []
        for member in row.get("leaders",[])[:3]:
            stock = stocks.get(member["id"]) or {}
            if comparable(stock):
                leaders.append({"name":member["name"],"return_pct":sample(stock)["return_pct"]})
        if leaders:
            summary["example"] = {"name":row["name"],"id":row["id"],"return_pct":sample(row)["return_pct"],
                                  "leaders":leaders,"rank_basis":row.get("rank_basis"),"rank_date":row.get("rank_date")}
            selected.append(row)
            break
    return selected,summary


def turnover_fields(row, *, live=False):
    """Map known source units into one currency and share-count basis."""
    from index_turnover import unverified
    if live and unverified(row):
        return {}
    fields={}
    if live and row.get("turnover_basis"):
        fields.update(turnover_basis=row["turnover_basis"], turnover_at=row["turnover_at"])
    cash=row.get("amount_cny")
    if not number(cash):
        unit=row.get("amount_unit")
        factor={"CNY":1,"元":1,"CNY_thousand":1000,"CNY_10000":10000}.get(unit)
        if not unit and live and row.get("provider")=="stock_api":
            factor=1
        if factor and number(row.get("amount")):
            cash=row["amount"]*factor
    if number(cash) and cash>=0:
        fields.update(amount=round(cash,2),amount_unit="元")
    factor={"share":1,"股":1,"lot":100,"手":100,"万股":10000}.get(row.get("volume_unit"))
    if factor and number(row.get("volume")) and row["volume"]>=0:
        fields.update(volume=round(row["volume"]*factor,4),volume_unit="股")
    return fields


class Published:
    def __init__(self, now, state=STATE, site=SITE):
        self.now, self.state, self.site = now, state, site
        self.out = state / "quote-output"
        self.cache = {}
        self.asset_cache = {}

    def load(self, where, filename):
        key = (where, filename)
        if key not in self.cache:
            self.cache[key] = read(where, filename)
        return self.cache[key]

    def daily_close(self, packet, requested):
        """Extract only raw closes, never the adjusted chart level or an unclosed day."""
        if str(packet.get("code","")).endswith(".HK"):
            end=last_completed("HK",self.now).date()
        else:
            end = previous_trading_day(self.now.date(), include_today=self.now.hour >= 16)
        if not end:
            return {}
        rows = (packet.get("chart") or {}).get("daily",{}).get("rows", [])
        return next(({"close":r["raw_close"],"day":r["day"]} for r in reversed(rows)
                     if number(r.get("raw_close")) and date_of(r.get("day")) and r["day"]<=end.isoformat()
                     and (not requested or r["day"]==requested)), {})

    def global_history(self, code, requested=None):
        market = self.load(self.out, "daily-market.json").get("global_indices", {}).get(code, {})
        today = self.now.astimezone(GLOBAL_SESSIONS[GLOBAL_INDICES[code][1]]).date().isoformat()
        return [row for row in market.get("history", []) if (day := date_of(row.get("date")))
                and day <= today and (not requested or day == requested)]

    def global_intraday_quote(self, code, market, requested=None, close_date=None):
        entry = self.load(self.out, "daily-market.json").get("global_intraday", {}).get(code, {})
        day = date_of(entry.get("date"))
        local = self.now.astimezone(GLOBAL_SESSIONS[market])
        if not day or day > local.date().isoformat() or (requested and day != requested) or (close_date and day <= close_date):
            return {}
        for stamp, value in reversed(entry.get("points", [])):
            observed = clock(stamp, local)
            if not observed or observed > local or observed.date().isoformat() != day or not number(value) or value <= 0:
                continue
            quote = {"price":value, "quote_at":observed.isoformat(), "quote_basis":"当地交易日分时"}
            previous_close = entry.get("previous_close")
            if number(previous_close) and previous_close > 0:
                quote.update(change_pct=(value / previous_close - 1) * 100,
                             change_at=observed.isoformat(), change_basis="当地交易日分时")
            return quote
        return {}

    def market(self, terms, requested, *, full_coverage=False):
        live = self.load(self.out, "live-quotes.json")
        daily = self.load(self.out, "daily-market.json")
        ths = self.load(self.site, "ths-sector-catalog.json")
        trends = self.load(self.out, "trends.json")
        active = self.load(self.out, "stock-quotes.json")
        today = self.now.date().isoformat()
        index_catalog = {r["id"]: r["name"] for r in trends.get("market", []) + live.get("market", [])}
        sw_catalog = {r["code"]: r["name"] for r in ths.get("sw_items", [])}
        bars = daily.get("bars", {})
        estimate = {r["id"]: r for r in active.get("board_estimates", [])}
        live_indices = {r["id"]: r for r in live.get("market", [])}
        day = requested or max((value for value in (
            date_of(daily.get("trade_date")), *(date_of(r.get("quote_date")) for r in live_indices.values())
        ) if value <= today), default="")

        def quote(code, name, observed, basis, *, include_sample=False):
            suffix = code[2:] + "." + code[:2].upper() if code[:2] in {"sh", "sz"} else code
            close = bars.get(code, {}).get(day) or bars.get(suffix, {}).get(day, {})
            fields = {"id": code, "name": name}
            when = clock(observed.get("quote_timestamp"), self.now)
            sampled = {}
            if observed.get("quote_date") == day and when and when <= self.now and number(observed.get("change_pct")):
                sampled = {"as_of": when.isoformat(), "basis": basis,
                           **project(observed, ("price", "change_pct", "sample_count", "sample_size", "weight_coverage")),
                           **turnover_fields(observed,live=True)}
            if number(close.get("change_pct")):
                return {**fields, "as_of": day, "basis": "已发布收盘日线",
                        **project(close, ("close", "change_pct")), **turnover_fields(close),
                        **({"reference_sample": sampled} if include_sample and sampled else {})}
            return {**fields, **sampled} if sampled else None

        indices = [r for code, name in index_catalog.items()
                   if (r := quote(code, name, live_indices.get(code, {}), "页面行情快照", include_sample=True))]
        industries = [r for code, name in sw_catalog.items() if (r := quote(
            code, name, estimate.get(code, {}), "盘后权重股估算" if estimate.get(code, {}).get("estimate_phase") == "close" else "盘中权重股估算"))]
        industries.sort(key=lambda r: r["change_pct"], reverse=True)
        breadth = {label: sum(predicate(r["change_pct"]) for r in industries) for label, predicate in
                   (("上涨", lambda v: v > 0), ("下跌", lambda v: v < 0), ("持平", lambda v: v == 0))}
        references = self.load(self.out, "sector-reference.json").get("quotes", {})
        samples = self.load(self.out, "board-live-summary.json")
        hot = self.load(self.out, "sector-hot.json")
        hot_rows = hot.get("items", []) if hot.get("trade_date") == day else []
        market_boards = []
        for row in ths.get("items", []):
            code = row["code"]
            if not any(matches(row, term) for term in terms) and not any(item["code"] == code for item in hot_rows):
                continue
            official = references.get(code, {})
            sampled = samples.get("items", {}).get(code, {})
            match = next((item for item in hot_rows if item["code"] == code), {})
            fields = {"id": code, "name": row["name"], "rank": match.get("rank")}
            at = clock(sampled.get("quote_at"), self.now)
            if official.get("quote_date") == day and number(official.get("change_pct")):
                market_boards.append({**fields, "as_of": day, "basis": "同花顺收盘行情",
                                      **project(official, ("price", "change_pct"))})
            elif (samples.get("trade_date") == day and at and at <= self.now and at.date().isoformat() == day
                  and number(sampled.get("change_pct")) and number(sampled.get("quoted_count"))
                  and number(sampled.get("total_count")) and sampled["total_count"] > 0
                  and sampled["quoted_count"] / sampled["total_count"] >= .8):
                market_boards.append({**fields, "as_of": at.isoformat(), "basis": "成分股等权估算",
                                      **project(sampled, ("change_pct", "quoted_count", "total_count"))})
            elif number(match.get("change_pct")):
                market_boards.append({**fields, "as_of": day, "basis": "同花顺热榜快照",
                                      **project(match, ("change_pct",))})
        market_boards.sort(key=lambda row: (not any(matches(row, t) for t in terms), row["rank"] or 100))
        matched = [r for r in industries if any(matches(r, t) for t in terms)]
        selected = industries if full_coverage else list({r["id"]: r for r in [*matched, *industries[:4], *industries[-4:]]}.values())
        if full_coverage:
            return {"session": day, "industries":selected, "boards":market_boards}
        global_quotes = []
        for code, (name, market) in GLOBAL_INDICES.items():
            if history := self.global_history(code, requested):
                bar = history[-1]
                global_quotes.append({"id": code, "name": name, "market": market, "as_of": bar["date"],
                                      "basis": "当地交易日收盘日线", **project(bar, ("close", "change_pct"))})
        facts = {"session": day, "indices": indices, "industry_coverage": [len(industries), len(sw_catalog)],
                 "industry_breadth": breadth, "selected_industries": selected[:16], "ths_boards": market_boards[:14],
                 "global_indices": global_quotes}
        moves = self.load(self.out, "etf-share-moves.json")
        moves_day = date_of(moves.get("as_of"))
        if moves_day and moves_day <= today and (not requested or requested == moves_day):
            facts["etf_share_moves"] = {**project(moves, ("as_of","previous_date","coverage","threshold","counts")),
                **{side:[project(r, ("code","name","delta_shares","delta_pct","estimated_net_amount"))
                         for r in moves.get(side, [])[:5]] for side in ("increases","decreases")},
                "basis":"份额以份计。净申赎估算为每日份额变化乘当日单位净值，金额以元计。含实物申赎，无法确认资金身份。"}
            if broad := broad_evidence(moves):
                facts["etf_share_moves"].update(broad_market=broad,
                    broad_basis="八个宽基指数的非增强ETF。五日为同一组样本。书中第230页列举的四只基金是子集，不重复相加。")
        fundamentals = self.load(self.out, "market-fundamentals.json")
        units = {"financing_balance":"元", "financing_pct":"%", "financing_float_pct":"%", "market_cap":"元",
                 "float_market_cap":"元", "dividend_yield":"%", "pe_ttm":"倍", "pb":"倍", "below_book_pct":"%",
                 "trading_volume":"股", "trading_amount":"元", "advancing_pct":"%"}
        series = [r for r in observed_history(fundamentals,active,self.now) if isinstance(r, dict)
                  and (as_of := date_of(r.get("date"))) and as_of <= today and (not requested or as_of == requested)]
        readings = {}
        for key in units:
            row = max((r for r in series if daily_value(r,key) is not None), key=lambda r:r["date"], default=None)
            if row:
                readings[key] = {"date":row["date"], "value":row[key]}
                if snapshot:=row.get("_snapshots",{}).get(key):
                    readings[key]["snapshot"]=snapshot
                if key == "trading_volume":
                    readings[key].update(project(row, ("sh_volume", "sz_volume", "volume_basis")))
                elif key in ("pe_ttm", "dividend_yield"):
                    readings[key].update(project(row, ("stock_count", "pe_count", "dividend_count")))
                elif key == "trading_amount":
                    readings[key].update(project(row, ("sh_amount", "sz_amount", "amount_basis")))
                elif key == "advancing_pct":
                    readings[key].update(project(row, ("up_count", "down_count", "flat_count")))
                elif key in ("pb", "below_book_pct"):
                    readings[key].update(project(row, ("below_book_count", "pb_count")))
                elif key in ("financing_balance", "financing_pct", "financing_float_pct"):
                    readings[key].update(project(row, ("exchanges",)))
        if readings:
            facts["market_fundamentals"] = {"indicators":readings, "methodology":fundamentals.get("methodology", {}),
                                            "units":units}
        if not terms and (compass := self.compass([], requested)).count:
            # The overview uses these same checked observations, never an expired model digest.
            facts["close_facts"] = compass.facts["close_facts"]
            facts["signals"] = [project(row, ("id", "title", "date", "text")) for row in compass.facts["signals"]]
        domestic_count = len(indices) + len(industries) + len(market_boards[:14])
        latest = max((row["as_of"] for row in global_quotes), default="") if not domestic_count else day
        if readings:
            latest = max(latest, *(row["date"] for row in readings.values()))
        if "etf_share_moves" in facts:
            latest = max(latest, moves_day)
        count = domestic_count + len(global_quotes) + len(readings) + int("etf_share_moves" in facts)
        return Evidence("指数与板块行情", "./#overview", latest, count, facts)

    def flows(self, terms, requested):
        from research_flows import skill
        return skill(self, terms, requested)

    def compass(self, terms, requested):
        snapshot = self.load(self.out, "market-reading.json")
        today = self.now.date().isoformat()
        def valid(day):
            return bool(day and day <= today and (not requested or day == requested))
        def chosen(*fields):
            return not terms or relevance(terms, *fields)
        signals = []
        for row in snapshot.get("signals", []):
            if not isinstance(row, dict) or not valid(date_of(row.get("date"))):
                continue
            if any(date_of(row.get(k)) > today for k in ("last_disclosed", "period", "window_end")):
                continue
            if chosen(row.get("id"), row.get("title"), row.get("text")):
                signals.append(project(row, ("id","title","date","text","source","counts","period","last_disclosed",
                                             "previous_period","company_count","window_start","window_end","comparable",
                                             "increased","decreased","unchanged","added_shares","reduced_shares",
                                             "amount_comparison","volume_comparison","history","sample","ratio_date",
                                             "up","down","flat","spread_pp","closes","float_date","float_pct")))
                if row.get("id")=="policy" and isinstance(row.get("documents"),list):
                    signals[-1]["documents"]=[doc for doc in model_documents(row["documents"],today)
                                             if valid(date_of(doc.get("date")))]
                if row.get("id")=="financing" and isinstance(row.get("windows"),dict):
                    signals[-1]["windows"]={k:item for k,item in row["windows"].items()
                        if k in {"1","5","10","20"} and isinstance(item,dict) and item.get("sessions")==int(k)
                        and item.get("through")==row["date"] and date_of(item.get("start"))
                        and item["start"]<row["date"]}
        close = snapshot.get("close_facts") or {}
        close = (project(close, ("date","text","checks")) if valid(date_of(close.get("date")))
                 and chosen("收盘","市场广度",close.get("text")) else {})
        releases = [project(row, ("at","name","period","text","basis")) for row in snapshot.get("released_indicators", [])
                    if (at := clock(row.get("at"), self.now)) and at <= self.now and valid(at.date().isoformat())
                    and chosen(row.get("name"),row.get("text"))]
        dates = [r["date"] for r in signals] + [date_of(r["at"]) for r in releases]
        if close:
            dates.append(close["date"])
        facts={"signals":signals, "close_facts":close, "released_indicators":releases}
        raw_regime=snapshot.get("regime") or {}
        if (isinstance(raw_regime,dict) and valid(date_of(raw_regime.get("date"))) and
                raw_regime.get("date")==date_of((snapshot.get("close_facts") or {}).get("date")) and
                chosen("市场阶段","历史对照","相似交易日","涨跌家数","市场宽度","分化","市场广度")):
            facts["regime"]=observed(raw_regime,raw_regime["date"])
            dates.append(raw_regime["date"])
            if terms and chosen("历史对照","相似交易日"):
                items=[]
                for sample in (raw_regime.get("comparison") or {}).get("samples",[])[:5]:
                    if not isinstance(sample,dict) or not (day:=date_of(sample.get("date"))) or day>=raw_regime["date"]:
                        continue
                    later={n:project(r,("through","change")) for n,r in (sample.get("later") or {}).items()
                           if n in ("1","5","20") and isinstance(r,dict) and number(r.get("change")) and
                           day<date_of(r.get("through"))<=raw_regime["date"]}
                    items.append(dict(date=day,later=later))
                facts["regime"]["samples"]=items
        return Evidence("市场风向标", "/#overview", max(dates, default=""), len(dates),facts)

    def sentiment(self, terms, requested):
        # Count a matched article at most once in each industry, with the
        # same day and rumor exclusions as the news visualization.
        today = self.now.date().isoformat()
        day = requested or today
        snapshot = self.load(self.out, "market-insights.json")
        eligible = snapshot.get("trade_date") == day
        labels = snapshot.get("article_labels", {}) if eligible else {}
        themes = (snapshot.get("themes") or {}).get("boards", []) if eligible else []
        catalog = self.load(self.site, "ths-sector-catalog.json")
        names = {r["code"]: r["name"] for r in [*catalog.get("sw_items", []), *themes]
                 if r.get("code") and r.get("name") and (not terms or relevance(terms,r["name"],r["code"]))}
        publications = self.load(self.state / "request-usage", "public-news.json")
        counts, seen, related = {}, set(), 0
        for r in publications.get("articles", []) + publications.get("recent_articles", []):
            at, key = clock(r.get("published_at"),self.now), r.get("id")
            if not key or key in seen or not at or at > self.now or at.date().isoformat()!=day:
                continue
            a = r.get("llm_analysis") or {}
            if r.get("credibility")=="rumor" or a.get("fact_status")=="rumor":
                continue
            seen.add(key)
            tag = labels.get(key) or {}
            ready = a.get("status")=="ready"
            tone = (a if ready else tag).get("tone")
            effects = [*(a.get("sector_impacts") or [] if ready else []), *(tag.get("impacts") or [])]
            ids = set(r.get("sector_ids") or []) | {e.get("sector_code") for e in effects if isinstance(e,dict)}
            matched = names.keys() & ids
            if matched:
                related += 1
            for code in matched:
                item = counts.setdefault(code, {"code":code,"name":names[code],"total":0,"labeled":0,"positive":0,"negative":0})
                item["total"] += 1
                if tone in ("mixed","neutral","positive","negative","uncertain","unknown"):
                    item["labeled"] += 1
                if tone in ("positive","negative"):
                    item[tone] += 1
        moves = self.market([], day, full_coverage=True)
        for quote in [*moves["industries"], *moves["boards"]]:
            if quote["id"] in counts and date_of(quote.get("as_of"))==day and number(quote.get("change_pct")):
                counts[quote["id"]].update(project(quote,("change_pct","as_of","basis")))
        rows = sorted(counts.values(),key=lambda r:(-r["total"],r["name"]))
        divergent = [r for r in rows if (r["positive"]-r["negative"])*r.get("change_pct",0) < 0]
        return Evidence("板块资讯可视化","/#news-sectors", day if rows else "", len(rows),
                        {"session":day,"related":related,"dated_news":len(seen),"covered":sum("change_pct" in r for r in rows),
                         "most_covered":rows[:8],"divergent":divergent[:12],
                         "basis":"同日公开快讯的正面条数减负面条数，符号与同日涨跌幅相反才列入。未标注的快讯不视为中性。"})

    def trend(self, terms, requested, context=None):
        packet = self.load(self.out, "trends.json")
        market = packet.get("market", [])
        boards = packet.get("boards", [])
        selected = []
        for term in terms:
            candidates = [row for row in market + boards if matches(row, term)]
            candidates.sort(key=lambda row: normalized(row["name"]) != normalized(term))
            selected.extend(candidates[:4])
        scope = context or {}
        distribution = None
        if not terms:
            selected = market
            if scope.get("page") == "trend" and (not requested or requested==packet.get("expected_date")):
                selected,distribution = trend_distribution(packet,scope)
                if not distribution and not scope.get("trend_group"):
                    selected = market
        selected = list({row["id"]: row for row in selected}.values())[:12]

        def trend_row(row):
            windows = {length: {**project(item, ("start_date", "return_pct", "reason")),
                                "trend": STATES.get(item.get("state"))}
                       for length, item in row.get("windows", {}).items() if length in {"5", "10", "20"}}
            return {**project(row, ("id", "name", "as_of", "group")), "windows": windows}

        result = []
        for row in selected:
            if not row.get("as_of") or (requested and row["as_of"] != requested):
                continue
            leaders = []
            for leader in row.get("leaders", [])[:3]:
                record = packet.get("stocks", {}).get(leader["id"], {})
                if record.get("as_of") == row["as_of"]:
                    leaders.append(trend_row({**leader, **record}))
            result.append({**trend_row(row), "leaders": leaders,
                           **project(row, ("rank_basis", "rank_date", "rank_coverage"))})
        latest = max((row["as_of"] for row in result), default="")
        facts = {"snapshot_expected_date":packet.get("expected_date"),"requested":requested,"rows":result}
        if distribution:
            facts["distribution"] = distribution
        return Evidence("趋势观察室", "./#trend", latest, distribution["total"] if distribution else len(result), facts)

    def news(self, terms, requested, *, visible=None):
        packet = self.load(self.state / "request-usage", "public-news.json")
        articles = {}
        rows = packet.get("recent_articles", []) + packet.get("articles", [])
        # A direct reference can outlive the rolling 400-story feed. Never use
        # a stored version instead of a current correction or withdrawn item.
        if (visible and len(visible) == 1 and isinstance(visible[0], str) and STORY_ID.fullmatch(visible[0])
                and not any(row.get("id") == visible[0] for row in rows)):
            ident = visible[0]
            filename = sha256(ident.encode()).hexdigest() + ".json"
            packet = self.load(self.state / "news-output" / "articles", filename)
            head = packet.get("entry")
            if (packet.get("id") == ident and packet.get("status") == "complete"
                    and isinstance(head, dict) and head.get("id") == ident and head.get("credibility") != "rumor"
                    and isinstance(head.get("title"), str) and isinstance(packet.get("full_text"), str)):
                rows = [dict(head, article_text_url="./data/cloud-articles/" + filename)]
        for row in rows:
            published = clock(row.get("published_at"), self.now)
            if not published or published > self.now or (requested and published.date().isoformat() != requested):
                continue
            review = row.get("llm_analysis") or {}
            if row.get("credibility") == "rumor" or review.get("fact_status") == "rumor" or not row.get("title"):
                continue
            summary = review.get("summary") or row.get("summary") or ""
            ident = row.get("id")
            if not isinstance(ident, str) or not ident:
                continue
            score = relevance(terms, row["title"], ident, summary)
            if terms and not score:
                continue
            articles[ident] = (score, published, row, {**project(row, ("id", "title", "source", "credibility")),
                                                       "published_at": published.isoformat(),
                                                       "published_summary": summary[:300],
                                                       "fact_status": review.get("fact_status")})
        ranked = ([articles[v] for v in visible if v in articles] if visible is not None else
                  sorted(articles.values(), key=lambda item: (item[0], item[1]), reverse=True)[:14])
        if not terms and not requested and visible is None and ranked:
            from agency_news import media
            featured=[v for v in articles.values() if (self.now-v[1]).total_seconds()<=86400 and media(v[2],self.now)]
            first=sorted(featured,key=lambda item:item[1],reverse=True)[:2]
            ranked=(first+[v for v in ranked if v not in first])[:14]
        if terms or requested or visible and len(visible)==1:
            for _, _, row, fields in ranked[:4]:
                filename = sha256(row["id"].encode()).hexdigest() + ".json"
                if row.get("article_text_url") == "./data/cloud-articles/" + filename:
                    body = self.load(self.state / "news-output" / "articles", filename)
                    if body.get("id") == row["id"] and body.get("status") == "complete" and isinstance(body.get("full_text"), str):
                        fields["original_excerpt"] = body["full_text"][:2200]
        latest = max((at.date().isoformat() for _, at, _, _ in ranked), default="")
        return Evidence("A股关联资讯", "./#news", latest, len(ranked), {"articles": [fields for _, _, _, fields in ranked]})

    def study_snapshot(self, kind, code, requested=None, live=None, *, include_flows=True):
        if kind == "fund" and re.fullmatch(r"\d{6}\.(?:OF|SH|SZ)", code):
            from research_fund_lookup import profile
            data = profile(self,code,with_points=bool(requested))
            if not code.endswith(".OF"):
                live = self.load(self.out, "etf-liquidity.json").get("items", {}).get(code, {})
        elif kind in {"stock","sector","index"} and valid_subject(kind,code):
            data = self.load(self.out / "valuation-history" / kind, code+".json")
        else:
            return {}
        today = self.now.date().isoformat()
        def usable(stamp):
            day = date_of(stamp)
            return bool(day and day <= today and (not requested or day == requested))
        liquidity = {key:row for key,row in data.get("liquidity",{}).items()
                     if usable(row.get("as_of")) and number(row.get("value"))}
        for key,row in (live or {}).items():
            stamp=row.get("as_of")
            if not usable(stamp) or not number(row.get("value")):
                continue
            current = liquidity.get(key)
            if not current or date_of(stamp) > date_of(current.get("as_of")):
                liquidity[key]=row
        metrics = data.get("metrics", [])
        if requested:
            from research_valuation_dates import on_date
            metrics = on_date(metrics,requested,today)
        if kind in ("fund","index","sector"):
            from research_curve_facts import readings
            metrics = [*metrics,*readings(self,code,requested,kind=kind).values()]
        historical = [project(row, ("key","label","unit","value","as_of","basis","percentile","comparison_count","start_date","end_date",
                                   "report_date","ann_date","coverage_pct","stock_count","disclosed_stock_count"))
                      for row in metrics if usable(row.get("as_of")) and number(row.get("value"))
                      and date_of(row.get("ann_date"))<=today]
        numeric = re.match(r"^([0-9]{5,6})", code)
        suffix = numeric.group(1)[-2:] if numeric else "intl"
        files = [f"{kind}-trade-{suffix}.json"]
        if kind == "fund" and numeric:
            files.append(f"fund-{suffix}.json")
        capital = []
        for filename in files if include_flows else ():
            item = self.load(self.out / "capital-flows", filename).get("items", {}).get(code, {})
            if item.get("code") == code and item.get("kind") == kind:
                capital.extend(project(r, ("key","label","basis","as_of","period_start","previous_date","unit","inflow","outflow","net","precision_shares","coverage","source"))
                               for r in item.get("series", []) if usable(r.get("as_of"))
                               and any(number(r.get(k)) for k in ("inflow","outflow","net")))
        result = {"liquidity":liquidity,"valuation_comparison":historical,"capital_flows":capital}
        if (kind in ("stock","fund") and include_flows and not requested
                and getattr(self, "distributions_enabled", False)):
            from research_dividends import compact
            if dividends := compact(self, kind, code):
                result["cash_distributions"] = dividends
        return result

    def fund_search(self, words, requested, context, *, otc):
        """Resolve an explicit fund/topic using its valuation date, independently of the NAV date."""
        from research_fund_lookup import matches, fund_href, money_snapshot
        items={}
        # Reserve a place for each named instrument before considering extra
        # share classes. A popular first term must not crowd out later terms.
        from research_valuation_match import by_issuer
        groups=[matches(self,word,context,venue="otc" if otc else "exchange",limit=5)
                or (by_issuer(self,word)[:1] if otc else []) for word in words[:5]]
        for i in range(5 if len(groups)==1 else 2):
            for candidates in groups:
                if i>=len(candidates):
                    continue
                row=candidates[i]
                code=row["code"]
                if code.endswith(".OF")==otc and len(items)<6:
                    items.setdefault(code,dict(row))
        if not items:
            return None
        output,stamps=[],[]
        for code,row in items.items():
            days=[]
            for key,values in (("nav_date",("nav","ann_date","accum_nav")),("price_date",("price","pct_chg")),("aum_date",("aum_cny",))):
                d=date_of(row.get(key))
                if not d or d>self.now.date().isoformat() or requested and d!=requested:
                    for field in (key,*values):
                        row.pop(field,None)
                else:
                    days.append(d)
            if money:=money_snapshot(self,row,requested):
                row["money_market_returns"]=money
                days.append(money["as_of"])
            snap=self.study_snapshot("fund",code,requested,include_flows=len(items)==1)
            if len(items)>1:
                snap={"valuation_comparison":snap.get("valuation_comparison",[])}
            row.update(snap)
            days.extend(date_of(v.get("as_of")) for v in row.get("valuation_comparison",[]))
            if days or not requested:
                stamps.extend(days)
                output.append(row)
        href=fund_href(output[0]["code"]) if len(output)==1 else ("/funds/otc.html" if otc else "/funds/")
        return Evidence("场外公募" if otc else "场内基金",href,max(stamps,default=""),len(output),
                        {"funds":output,"basis":("货币基金年化已按百分数列示，已实现收益对应 income_per_shares 份。"
                           if any(r.get("money_market_returns") for r in output) else "") + "按代码、名称及跟踪方向选取的代表份额。holding_ 为已披露股票持仓，"
                         "benchmark_ 为跟踪指数。各项日期独立，持仓股息率与基金现金分红、指数官方股息率分开。"})

    def funds(self, terms, requested, context=None):
        context = context or {}
        words = [word for word in terms if normalized(word) not in {"基金", "etf", "场内基金"}]
        if not words and context.get("fund_code"):
            words = [context["fund_code"]]
        if words and (focused:=self.fund_search(words,requested,context,otc=False)):
            return focused
        from research_fund_lookup import fund_relevance
        packet = self.load(self.state / "request-usage", "public-funds.json")
        categories = packet.get("categories") or {}
        page_filters = context if context.get("page") == "funds" and not words else {}
        matches, group_counts = [], {}
        for row in packet.get("funds", []):
            tags = row.get("tags") or []
            if not row.get("code") or (requested and row.get("price_date") != requested):
                continue
            if page_filters.get("fund_kind") and not any(tag.get("type") == page_filters["fund_kind"] for tag in tags):
                continue
            if page_filters.get("fund_group") and not any(tag.get("code") == page_filters["fund_group"] for tag in tags):
                continue
            names = [row.get(key) for key in ("name", "code", "manager", "index_code", "index_name")]
            names.extend(name for tag in tags for name in (tag.get("name"), categories.get(tag.get("type"))))
            query = page_filters.get("fund_query")
            if query and not fund_relevance([query], *names):
                continue
            score = fund_relevance(words, *names)
            if words and not score:
                continue
            for kind in {tag.get("type") for tag in tags if tag.get("type") in categories}:
                label = categories[kind]
                group_counts[label] = group_counts.get(label, 0) + 1
            matches.append((score, row))
        matches.sort(key=lambda pair: (-pair[0], -(pair[1].get("aum_cny") or 0), pair[1]["code"]))
        keys = ("code", "name", "manager", "price", "price_date", "nav", "nav_date", "aum_cny", "aum_date",
                "pct_chg", "turnover_cny", "premium_pct", "index_code", "index_name", "stale", "fund_type")
        facts = {"catalog_as_of": packet.get("catalog_as_of"), "catalog_count": len(packet.get("funds", [])),
                 "matched_count":len(matches), "categories":group_counts,
                 "funds": [project(row, keys) for _, row in matches[:8]],
                 "basis": "场内基金，样本按相关性及规模排列。类别可重叠。价格、单位净值与规模各用对应日期，金额单位元。"}
        latest = max((date_of(row.get("price_date")) for _, row in matches), default="")
        if len(matches)==1 or context.get("fund_code"):
            for row in facts["funds"][:1]:
                row.update(self.study_snapshot("fund",row["code"],requested))
        return Evidence("基金专区", "/funds/", latest, len(matches), facts)

    def index_ranks(self, terms, requested, context):
        """Treat client IDs as selectors, not evidence. Re-read the exact public window."""
        board = self.load(self.out, "index-percentiles.json")
        years = context["index_years"]
        interval = "近" + years + "年" if years != "0" else "全部历史"
        visible = context.get("visible_indices", [])[:10]
        selected = context.get("selected_index")
        entries = {s["code"]:s for s in board.get("items", []) if isinstance(s,dict) and s.get("code")}
        names = {c:relevance(terms,c,s.get("name",""),*s.get("aliases",[])) for c,s in entries.items()} if terms else {}
        ordered = sorted(visible,key=lambda c: c != selected)
        if any(names.values()):
            ordered = sorted([c for c,v in names.items() if v],
                             key=lambda c:(-names[c],c != selected,c not in visible))[:10]
        rows,dates = [],[]
        for code in ordered:
            item = entries.get(code)
            if not item:
                continue
            row = dict(code=code,name=item["name"],frequency=item["frequency"],pe=None,pb=None)
            for field in ("pe","pb"):
                meta = item.get(field)
                if not meta or requested and meta["date"] != requested:
                    continue
                sample = meta["periods"][years]
                row[field] = dict(field=meta["field"],as_of=meta["date"],value=meta["value"],
                                  percentile=sample["rank"],count=sample["count"],first=sample.get("first"),
                                  last=sample.get("last"),median=sample.get("median"))
                dates.append(meta["date"])
            if not requested or row["pe"] or row["pb"]:
                rows.append(row)
        facts = dict(kind="index",metric="PE、PB 历史分位",window=interval,
                     selected=selected if any(r["code"]==selected for r in rows) else None,
                     first_results=rows,count=len(rows),
                     method="倍数及百分比分位。各指数分别比较此前同口径正值，排除估算，同值计半。"
                            "day 按日、month 按月。按实际样本区间解读。缺值不可作为零。")
        return Evidence("指数估值分位 · "+interval,"/valuations/",max(dates,default=""),len(rows),facts)

    def fund_screen(self, packet, metric, terms, requested, context):
        """Read the same joined share-class snapshot and ordering as the open table."""
        labels, rows, facts = packet["labels"], packet["rows"], packet["facts"]
        directory = metric == "directory"
        words = unicodedata.normalize("NFKC", context.get("query", "")).lower().split()
        def label(i):
            return labels[i] if type(i) is int and 0 <= i < len(labels) and isinstance(labels[i], str) else ""

        def bounds(value, lower, upper):
            if lower not in context and upper not in context:
                return True
            return number(value) and context.get(lower, -math.inf) <= value <= context.get(upper, math.inf)

        matches = []
        for i, (code, name, market, day, cells) in enumerate(rows):
            market = market or ("场外公募" if code.endswith(".OF") else "场内基金")
            if context.get("taxonomy") and market != context["taxonomy"]:
                continue
            ref = facts[i]
            family = label(ref[0])
            if context.get("family") and context["family"] != family:
                continue
            if words or terms:
                search = [name or code, code, label(ref[1]), label(ref[2]), family]
                text = unicodedata.normalize("NFKC", " ".join(search)).lower()
                if not all(word in text for word in words) or terms and not relevance(terms, *search, market):
                    continue
            if directory:
                value, pct = None, None
                as_of = (ref[4] or day) if len(ref) > 4 and number(ref[3]) else None
                rank = code
            else:
                cell = cells.get(metric) or []
                if len(cell) < 2 or not number(cell[0]) or len(cell) > 3 and cell[3] is False:
                    continue
                value, pct = cell[:2]
                as_of = (cell[2] if len(cell) > 2 else None) or day
                if not bounds(value, "lo", "hi") or not bounds(pct, "plo", "phi"):
                    continue
                if not context.get("bin_min", -math.inf) < value <= context.get("bin_max", math.inf):
                    continue
                rank = (pct if number(pct) else math.inf, value) if context.get("sort") == "pct" else value
            if not requested or as_of == requested:
                matches.append((rank, i, value, pct, as_of))
        matches.sort(key=lambda item:item[0], reverse=not directory and context.get("sort") == "high")
        offset = 0 if terms or requested else context.get("offset", 0)
        results = []
        for _, i, value, pct, as_of in matches[offset:offset + 12]:
            code, name, market, day, cells = rows[i]
            ref = facts[i]
            item = {"code":code, "name":name, "family":label(ref[0]), "manager":label(ref[1]),
                    "benchmark":label(ref[2]), "as_of":as_of}
            if not directory:
                item.update(value=value, percentile=pct)
            if len(ref) > 5 and number(ref[3]):
                item["unit_nav_reference"] = {"value":ref[3], "as_of":ref[4] or day, "currency":label(ref[5])}
            annual = cells.get("money_annual_pct")
            if annual and len(annual) >= 3:
                item["money_annual_pct"] = annual[0]
                item["income_date"] = annual[2]
            if len(ref) > 7 and ref[7]:
                item["income_per_shares"] = {"shares":ref[7][0], "income":ref[7][1]}
                if len(ref[7]) > 2:
                    item["income_date"] = ref[7][2]
            results.append(item)
        return Evidence("估值筛选", "/#valuations", date_of(packet.get("generated_at") or packet.get("as_of")),
                        len(matches), {"kind":"fund", "metric":metric, "filters":context, "count":len(matches),
                                       "offset":offset, "first_results":results})

    def valuations(self, terms, requested, context=None):
        context = context or {}
        kind = context.get("asset_kind", "sector")
        metric = context.get("metric") or {"sector":"pe","fund":"premium_pct"}.get(kind,"pe_ttm")
        if kind == "index" and metric == "index_ranks" and context.get("index_years") in ("0","1","3","5","10"):
            return self.index_ranks(terms, requested, context)
        if kind == "fund":
            screen = self.load(self.state / "request-usage", "public-fund-screen.json")
            if (screen.get("schema_version") == 1 and screen.get("kind") == "fund"
                    and isinstance(screen.get("labels"), list) and isinstance(screen.get("facts"), list)
                    and isinstance(screen.get("rows"), list) and len(screen["facts"]) == len(screen["rows"])):
                return self.fund_screen(screen, metric, terms, requested, context)
        file = "fund-valuations" if kind == "fund" else "valuation-history"
        catalog = self.load(self.out / file, "catalog.json")
        target = context.get("taxonomy")
        words = unicodedata.normalize("NFKC", context.get("query", "")).lower().split()
        category = {}
        if kind == "sector" and target:
            for s in self.load(self.site,"sector-catalog.json").get("items",[]):
                category[s["code"]]={"industry":"交易所行业指数","theme":"交易所主题指数"}.get(s.get("kind"))
            for s in self.load(self.site,"ths-sector-catalog.json").get("items",[]):
                code=s["code"]
                if s.get("kind")=="I":
                    category[code]="同花顺行业" if code.startswith("881") else "同花顺细分行业" if code.startswith("884") else "同花顺其他行业"
                elif s.get("kind") in ("N","TH"):
                    category[code]="同花顺概念" if s["kind"]=="N" else "同花顺主题"
        if kind == "stock" and target:
            for _,name,_,members in self.load(self.out/"equities","industries.json").get("groups",[]):
                if target==name:
                    category.update((code,name) for code in members)
        labels = {}
        if kind == "index":
            labels = {row[0]:row[1] for row in self.load(self.state/"request-usage","public-index-directory.json").get("index",[])}
        result = []
        def bounds(value, lower, upper):
            if lower not in context and upper not in context:
                return True
            return number(value) and context.get(lower, float("-inf")) <= value <= context.get(upper, float("inf"))
        for entity in catalog.get("items", []):
            if entity.get("kind") != kind:
                continue
            code = entity.get("code", "")
            tax = entity.get("taxonomy") or ("场外公募" if code.endswith(".OF") else "场内基金")
            display = "申万一级" if kind=="sector" and code.endswith(".SI") else category.get(code)
            if target and target not in (tax,display):
                continue
            name = labels.get(code) or entity.get("name") or code
            if words and not all(word in unicodedata.normalize("NFKC", name+" "+code).lower() for word in words):
                continue
            if terms and not relevance(terms, code, name, display or tax):
                continue
            m = entity.get("metrics",{}).get(metric) or {}
            v, p = m.get("value"), m.get("percentile")
            if not number(v) or m.get("cross_section_comparable") is False or (requested and m.get("as_of") != requested):
                continue
            if not bounds(v, "lo", "hi") or not bounds(p,"plo","phi"):
                continue
            if v <= context.get("bin_min",float("-inf")) or v > context.get("bin_max",float("inf")):
                continue
            result.append({"code":code,"name":name,"value":v,"percentile":p,"as_of":m.get("as_of"),"samples":m.get("count")})
        order = context.get("sort")
        result.sort(key=lambda r: (r["percentile"] if number(r["percentile"]) else float("inf"),r["value"]) if order=="pct" else r["value"],reverse=order=="high")
        return Evidence("估值筛选","/valuations/",date_of(catalog.get("generated_at") or catalog.get("as_of","")),len(result),
                        {"kind":kind,"metric":metric,"filters":context,"count":len(result),"first_results":result[:12]})

    def otc_funds(self, terms, requested, context=None):
        context = context or {}
        words = [word for word in terms if normalized(word) not in {"基金", "场外基金", "场外公募", "公募基金"}]
        if not words and context.get("fund_code"):
            words = [context["fund_code"]]
        category = context.get("fund_category") if not words else None
        if not words and context.get("fund_query"):
            words = [context["fund_query"]]
        if terms and words and (focused:=self.fund_search(words,requested,context,otc=True)):
            return focused
        from research_fund_lookup import fund_relevance
        packet = self.load(self.state / "request-usage", "public-otc-funds.json")
        matches, counts = [], {}
        for row in packet.get("funds", []):
            if (category and row.get("category") != category) or (requested and row.get("nav_date") != requested):
                continue
            score = fund_relevance(words, *(row.get(key) for key in ("name", "code", "manager", "category", "fund_type", "style")))
            if words and not score:
                continue
            label = row.get("category") or "未分类"
            counts[label] = counts.get(label, 0) + 1
            matches.append((score, row))
        matches.sort(key=lambda pair: (-pair[0], pair[1].get("code", "")))
        keys = ("code", "name", "manager", "category", "fund_type", "style", "found_date",
                "nav", "accum_nav", "nav_date", "ann_date")
        facts = {"catalog_as_of":packet.get("catalog_as_of"), "catalog_count":len(packet.get("funds", [])),
                 "matched_count":len(matches), "categories":counts, "funds":[project(row, keys) for _, row in matches[:8]],
                 "basis":"场外公募按基金份额代码计数。nav 是单位净值，accum_nav 是累计净值，ann_date 是公告日。"}
        latest = max((date_of(row.get("nav_date")) for _, row in matches), default="")
        if len(matches)==1 or context.get("fund_code"):
            for row in facts["funds"][:1]:
                row.update(self.study_snapshot("fund",row["code"],requested))
        return Evidence("场外公募", "/funds/otc.html", latest, len(matches), facts)

    def policy(self, terms, requested):
        import agency_news
        snapshot = self.load(self.out, "policy-watch.json")
        today = self.now.date().isoformat()
        rows, links = [], {}
        for raw in agency_news.policy_rows(self,snapshot.get("items", [])):
            if not isinstance(raw, dict) or not isinstance(raw.get("title"), str):
                continue
            day = date_of(raw.get("date"))
            if not day or day > today or (requested and day != requested):
                continue
            row = classify(raw)
            score = relevance(terms, row.get("title"), row.get("source"), row.get("topic"), row.get("stage"),
                              row.get("excerpt"))
            office=agency_news.release(row)
            if office and terms and any(t in agency_news.ALIASES[n] for t in terms for n in office["agencies"]):
                score=max(score,2)
            if score or not terms:
                entry = project(row, ("title", "date", "source", "topic", "stage", "regional", "draft"))
                if url := government_link(row.get("url")):
                    entry["id"] = document_id(url)
                    links[entry["id"]] = url
                    if mark:=verified_milestone(row):
                        entry["milestone"]=mark
                    if (row.get("stage")!="机构动态" and len(terms or ())==1
                            and normalized(terms[0])==normalized(row["title"])):
                        context=(snapshot.get("after_publication") or {}).get(day)
                        if isinstance(context,dict):
                            base=date_of(context.get("base"))
                            period=(context.get("windows") or {}).get("5")
                            if isinstance(period,dict) and day<=base<date_of(period.get("through"))<=today:
                                diff=(period.get("changes") or {}).get("000300.SH")
                                if number(diff):
                                    entry["five_sessions"]={"from":base,"through":period["through"][:10],
                                                            "hs300_change_pct":round(diff,2)}
                    if isinstance(row.get("excerpt"), str) and row["excerpt"].strip():
                        entry["excerpt"] = " ".join(row["excerpt"].split())[:140]
                rows.append((score, day, entry, bool(office)))
        rows.sort(key=lambda item: (item[0], item[1],item[3]), reverse=True)
        publications = [r[2] for r in rows[:12]]
        return Evidence("政策动向", "/#news-policy", max((r[1] for r in rows), default=""), len(rows),
                        {"publications": publications,
                         "basis": "按公布日列出。摘录仅覆盖部分原文。草案不能视作生效规则，区域事项不推及全国。"},
                        document_links={r["id"]:links[r["id"]] for r in publications if "id" in r})

    def holdings(self, terms, requested):
        groups = {"social": "全国社保基金", "pension": "基本养老保险基金", "petrochina": "中石油 中国石油",
                  "huijin": "中央汇金 汇金公司"}
        snapshot = self.load(self.out, "institutional-holdings.json")
        today = self.now.date().isoformat()
        period = max((row for row in snapshot.get("periods", []) if date_of(row.get("period"))
                      and row["period"] <= today and (not requested or row["period"] == requested)),
                     key=lambda row: row["period"], default={})
        words = [term for term in terms if normalized(term) not in {"国家队", "国家队持仓", "持仓", "国家队机构"}]
        matches = []
        counts = {}
        for row in period.get("rows", []):
            group = row.get("group")
            disclosed = date_of(row.get("disclosed_on"))
            if group not in groups or (disclosed and disclosed > today):
                continue
            scores = [relevance([word], row.get("holder"), row.get("name"), row.get("code"), groups[group])
                      for word in words]
            if words and not any(scores):
                continue
            counts[group] = counts.get(group, 0) + 1
            fields = project(row, ("holder", "name", "code", "table", "shares", "total_percent", "disclosed_on"))
            fields["group"] = groups[group]
            matches.append((sum(bool(score) for score in scores), sum(scores), group, fields))
        # Show multiple groups in an unfiltered overview even when one group has many more records.
        matches.sort(key=lambda item: (-item[0], -item[1], item[3].get("code", ""), item[3].get("holder", "")))
        selected = [item[3] for item in matches[:16]] if words else [
            item[3] for group in groups for item in [m for m in matches if m[2] == group][:4]]
        facts = {"report_period": period.get("period"), "companies_scanned": period.get("companies_scanned"),
                 "coverage": period.get("coverage"), "matched_rows_by_group": {groups[k]: v for k, v in counts.items()},
                 "holdings": selected, "basis": "定期报告披露的具名持仓。shares 为股数，total_percent 为占总股本百分数。"
                 "shareholders 表示前十大股东总持股，tradable 表示仅匹配到流通股数。不能据此推算全部持仓或交易时间。"}
        return Evidence("国家队持仓披露", "/#news-holdings", period.get("period", ""), len(matches), facts)

    def announcements(self, terms, requested, *, visible=None):
        today = self.now.date().isoformat()
        monday = (self.now.date() - timedelta(days=self.now.weekday())).isoformat()
        latest = self.load(self.out, "company-announcements.json")
        day = date_of(latest.get("trade_date"))
        if requested:
            packet = latest if requested == day else self.load(self.out / "company-announcements", requested + ".json")
        elif terms or visible is not None:
            packet = self.load(self.out, "company-announcements-week.json")
            if packet.get("week_start") != monday:
                packet = latest if day >= monday else {}
        else:
            packet = latest
        rows = []
        for row in packet.get("announcements", []):
            row_day = date_of(row.get("date"))
            published = clock(row.get("published_at"), self.now)
            if not row_day or row_day > today or (published and published > self.now):
                continue
            target = requested or (None if terms or visible is not None else day)
            if (target and row_day != target) or (not target and row_day < monday):
                continue
            code = row.get("code", "")
            score = relevance(terms, row.get("title"), row.get("id"), row.get("name"), code, code.split(".")[0])
            if score or not terms:
                rows.append((score, published.isoformat() if published else row_day, row))
        rows.sort(key=lambda item: (item[0], item[1]), reverse=True)
        if visible is not None:
            index={item[2].get("id"):item for item in rows}
            rows=[index[ident] for ident in visible if ident in index]
        selected = []
        for _, _, row in rows[:12 if visible is not None else 10]:
            fields = project(row, ("id", "title", "name", "code", "date", "published_at"))
            # The feed emits a midnight placeholder for date-only batches.
            stamp = clock(row.get("published_at"), self.now)
            if stamp and stamp.date().isoformat() == row.get("date") and stamp.time() == datetime.min.time():
                fields.pop("published_at", None)
                fields["time_precision"] = "disclosure_date"
            if (terms or requested or visible) and (ident := fields.get("id")):
                analysis = self.load(self.out / "announcement-analysis", fields["date"] + ".json")
                if analysis.get("source") == "announcement_analysis" and analysis.get("date") == fields["date"]:
                    summary = analysis.get("items", {}).get(ident) or {}
                    fields.update(project(summary, ("summary", "stock", "sector", "evidence")))
                    fields["summary_basis"] = summary.get("basis")
                if visible and len(visible)==1 and (body:=published_excerpt(self.state,row)):
                    fields["original_excerpt"]=body
                    fields["source_scope"]="交易所公告原文节选"
            selected.append(fields)
        digest = packet.get("digest") if rows and not terms and visible is None else None
        as_of = max((row["date"] for row in selected), default="")
        return Evidence("上市公司公告", "/#news-announcements", as_of, len(rows),
                        {"total":len(rows), "titles":selected,
                         "title_based_digest":digest.get("summary") if digest else None})

    def report_detail(self, ident, requested, question, visible_page=None, *, primary=False, match=None):
        if not isinstance(ident, str) or not REPORT_ID.fullmatch(ident):
            return {}
        packet = self.load(self.site / "reports" / "items", ident + ".json")
        report = packet.get("report") or {}
        day = date_of(report.get("date"))
        if (packet.get("source") != "primary_research_reports" or report.get("id") != ident
                or not day or day > self.now.date().isoformat() or (requested and requested != day)):
            return {}
        digest = packet.get("summary") or {}
        original = self.load(self.state / "research-reports" / "evidence", ident + ".json")
        pages = original.get("pages", []) if original.get("id") == ident and original.get("url") == report.get("url") else []
        options = {} if primary else {"limit": 2, "chars": 2000}
        if locate(question):
            options={"limit":1,"chars":560}
        matched = {}
        if match:
            stamp, terms = match
            excerpts = report_text_search.verify(self.state / "research-reports", report, stamp, pages, terms)
            if not excerpts:
                return {}
            matched = {"matched_page": excerpts[0]["page"], "matched_terms": excerpts[0]["matched_terms"]}
        else:
            excerpts = report_sections(pages, question, visible_page, **options)
        return {
            "report": project(report, ("id", "title", "date", "broker", "author", "company", "code", "type", "sectors")),
            "href": report_link(ident, matched.get("matched_page")), **matched,
            "published_summary": digest.get("text"), "summary_basis": digest.get("basis"),
            "original_pdf_total_pages": original.get("total_pages") if pages else None,
            "original_pdf_indexed_pages": len(pages),
            "original_pdf_excerpts": excerpts,
        }

    def reports(self, terms, requested, context=None, question="", *, body_only=False):
        context = context or {}
        folder = self.site / "reports"
        if not terms and context.get("page") == "report-reader":
            detail = self.report_detail(context.get("report_id"), requested, question, context.get("report_page"), primary=True)
            if not detail:
                return Evidence("当前研报", "/#reports", "", 0, {})
            report = detail["report"]
            return Evidence("当前研报 · " + report["title"], detail["href"], report["date"], 1, detail)

        if not terms and context.get("page") == "reports" and "visible_reports" in context:
            visible = context["visible_reports"][:4]
            details = [d for ident in visible if (d := self.report_detail(ident,requested,question))]
            titles = [d["report"] for d in details]
            # A page summary needs the visible entries, not the first page of the unfiltered catalog.
            return Evidence("研报库 · 当前列表", "/#reports", max((r["date"] for r in titles),default=""),
                            len(titles),{"titles":titles,"matched_reports":[project(d,("report","published_summary","summary_basis")) for d in details]})
        ids, linked_pages, words = [], {}, []
        for term in terms:
            link = re.fullmatch(r"(?:https?://[^/]+)?/reports/\?id=([a-f0-9]{24})(?:&page=([1-9]\d{0,3}|10000))?", term)
            if link or REPORT_ID.fullmatch(term):
                ids.append(link[1] if link else term)
                if link and link[2]:
                    linked_pages[link[1]] = int(link[2])
            else:
                words.append(term)

        index = self.load(folder,"index.json")
        rows, eligible, textual = [], {}, {}
        covered = None
        page_count = max(0,min(index.get("page_count",0),100))
        scan = page_count if words or requested else min(page_count, 1) if not ids else 0
        search = self.load(folder, "search.json") if scan>1 and index.get("revision") else {}
        if (search.get("source")=="primary_research_reports" and search.get("revision")==index.get("revision")
                and isinstance(search.get("reports"),list) and len(search["reports"]) == index.get("count")):
            pages = [search["reports"]]
        else:
            pages = (self.load(folder/"pages",str(i)+".json").get("reports",[]) for i in range(1,scan+1))
        for page in pages:
            for report in page:
                ident, day = report.get("id", ""), date_of(report.get("date"))
                if (not REPORT_ID.fullmatch(ident) or ident in ids or not day
                        or day > self.now.date().isoformat() or (requested and day != requested)):
                    continue
                eligible[ident] = (day, report)
                if body_only:
                    continue
                filename = "_".join([report.get("broker") or "", report.get("title") or "",day.replace("-","")+".pdf"])
                score = relevance(words, report.get("title"), report.get("broker"),filename,*report.get("sectors", []))
                if words and score < 4:
                    metadata = report
                    if "company" not in report or "code" not in report:
                        metadata = read(folder / "items", ident + ".json").get("report") or {}
                    code = metadata.get("code") or ""
                    score = max(score, relevance(words, report.get("title"), metadata.get("company"),
                                                 code, code.split(".")[0]))
                if words and not score:
                    continue
                rows.append((score, day, report))
        if words and not ids and (body_only or (scope(question) is None and not locate(question))):
            matches, covered = report_text_search.candidates(
                self.state / "research-reports", words, self.now.date().isoformat(), requested)
            existing = {r["id"]: score for score, _, r in rows}
            for (ident, day, stamp), found in matches:
                if ident not in eligible or eligible[ident][0] != day:
                    continue
                detail = self.report_detail(ident, day, question, match=(stamp, found))
                if not detail:
                    continue
                textual[ident] = detail
                if not existing.get(ident):
                    rows.append((2, day, eligible[ident][1]))
                if len(textual) >= 3:
                    break
        rows.sort(key=lambda item: (max(2 if item[2]["id"] in textual else 0, item[0]), item[1]), reverse=True)
        targets = list(dict.fromkeys([*ids, *(row["id"] for _, _, row in rows[:3])]))[:3] if terms else []
        details = []
        for ident in targets:
            query = question + " " + " ".join(words)
            if ident in linked_pages and scope(question) is None:
                query = f"第{linked_pages[ident]}页 " + query
            detail = textual.get(ident) or self.report_detail(ident, requested, query, primary=len(targets) == 1)
            if detail:
                if ident in linked_pages:
                    detail.update(published_summary=None, summary_basis=None, requested_pdf_page=scope(query))
                    if detail["original_pdf_excerpts"]:
                        detail["matched_page"] = scope(query)
                        detail["href"] = report_link(ident, scope(query))
                details.append(detail)
        direct = [item["report"] for item in details if item["report"]["id"] in ids]
        titles = [
            {**project(report, ("id", "title", "date", "sectors","broker","company","code")), "href": report_link(report["id"], textual.get(report["id"], {}).get("matched_page"))}
            for report in [*direct, *(row for _, _, row in rows[:10])]][:10]
        latest = max((row["date"] for row in titles),default="")
        count = (len(rows) + len(direct)) if terms or requested else index.get("count",0)
        href = details[0]["href"] if len(details) == 1 else "/#reports"
        return Evidence("查阅本站研报" if terms else "研报目录", href,latest,count,{
            "total":count,"titles":titles,"matched_reports":details,
            **({"body_search_coverage":covered,"body_examples":len(textual)} if body_only or textual else {}),
            "popular_sectors":[row["name"] for row in index.get("groups",[])],
        })

    def macro(self, terms, requested, context=None, *, latest_only=False):
        packet = self.load(self.out, "economic-calendar.json")
        indicators = packet.get("indicators", {})
        subject = [(code, row) for code, row in indicators.items() if not terms or
                   any(normalized(t) in normalized(code + " " + row["name"] + " " + row["country"]) for t in terms)]
        selected = {code for code, _ in subject}
        if not terms and context and context.get("indicator") in indicators:
            current = context["indicator"]
            subject = [(current, indicators[current])]
            selected = {current}
            requested = requested or context.get("indicator_date")
        output = []
        for event in packet.get("events", []):
            code = event.get("indicator")
            when = clock(event.get("at"), self.now)
            if code not in selected or not when or (requested and when.date().isoformat() != requested):
                continue
            if not requested and not self.now - timedelta(days=70 if latest_only else 45) <= when <= self.now + timedelta(days=21):
                continue
            published = when <= self.now
            if latest_only and not published:
                continue
            when = shanghai_now(when)
            info = indicators[code]
            release = event.get("release_analysis") or {}
            output.append((when, {"id": code, "name": info["name"], "country": info["country"], "at": when.isoformat(),
                                  "period": event.get("period"), "status": "已过公布时点" if published else "日程待公布",
                                  "levels": [project(m, ("label", "value", "unit", "basis")) for m in event.get("release_levels", [])] if published else [],
                                  "metrics": [project(m, ("label", "value", "unit", "basis"))
                                              for m in (event.get("release_data") or {}).get("metrics", [])] if published else [],
                                  "published_summary": project(release, ("summary", "impact")) if published else {}}))
        passed = sorted((pair for pair in output if pair[0] <= self.now), key=lambda pair: pair[0], reverse=True)[:9]
        upcoming = sorted((pair for pair in output if pair[0] > self.now), key=lambda pair: pair[0])[:5]
        if latest_only:
            # One row per indicator. Keep missing latest values explicit for named requests.
            newest = {}
            for stamp, item in sorted(output, key=lambda pair: pair[0], reverse=True):
                if item["metrics"] or item["id"] in terms:
                    newest.setdefault(item["id"], (stamp, item))
            passed = list(newest.values())[:6]
        latest = passed[0][0].date().isoformat() if passed else ""
        return Evidence("重要经济指标日历", "./#overview", latest, len(passed) + len(upcoming),
                        {"events": [row for _, row in passed + upcoming],
                         "definitions": [{"code": code, **project(row, ("name", "definition", "formula"))} for code, row in subject]})

    def subject_catalog(self):
        """Reuse the same public names for exact resolution and spelling suggestions."""
        if "subject_catalog" in self.cache:
            return self.cache["subject_catalog"]
        catalogs = self.load(self.site, "ths-sector-catalog.json")
        exchange = self.load(self.site, "sector-catalog.json").get("items", [])
        dashboard = (self.load(self.state / "request-usage", "public-workspace-view.json")
                     or self.load(self.state / "request-usage", "public-overview-view.json") or self.load(self.site, "view.json"))
        names = {(kind, code): row.get("name", "") for kind, rows in (
            ("sector", exchange + catalogs.get("items", []) + catalogs.get("sw_items", []) + dashboard.get("sectors", [])),
            ("index", dashboard.get("market", [])),
            ("stock", self.load(self.out, "board-stock-quotes.json").get("stocks", [])
                      + self.load(self.out, "stock-quotes.json").get("stocks", [])),
        ) for row in rows if (code := self.subject_code(kind, row.get("code") or row.get("id", "")))}
        names.update({("index", code): name for code, (name, _) in GLOBAL_INDICES.items()})
        full_names = {("sector", row.get("code")): row.get("fullname") or "" for row in exchange}
        self.cache["subject_catalog"] = names, full_names
        return names, full_names

    def subjects(self, terms, context):
        if not terms:
            return [(row["type"], row["code"]) for row in (context or {}).get("subjects", [])[:3]]
        found = {}
        names, full_names = self.subject_catalog()
        from benchmark_comparison import ALIASES as index_aliases
        current = [(row["type"], row["code"]) for row in (context or {}).get("subjects", [])]
        for term in terms:
            text = normalized(term)
            code = term.upper()
            exact_current = [item for item in current if normalized(names.get(item, "")) == text or item[1] == code]
            exact_named = [item for item, name in names.items() if text in (
                normalized(name), normalized(full_names.get(item, "")))]
            alias_named = [item for item in names if any(normalized(alias) == text for alias in (
                *ALIASES.get(item[1], ()), *ALIASES.get(item[1][-2:].lower() + item[1][:6], ())))]
            if not alias_named and (alias:=index_aliases.get(text)) and ("index",alias) in names:
                alias_named=[("index",alias)]
            explicit = [item for item in names if item[1] == code]
            if not explicit:
                candidates = [(kind, code) for kind in CODES if valid_subject(kind, code)]
                if len(candidates) == 1:
                    explicit = candidates
                else:
                    explicit = [item for item in candidates if self.load(
                        self.out, f"asset-research/{item[0]}/{item[1]}.json").get("code") == code]
                    if not explicit and ("stock", code) in candidates:
                        stock_rows = self.load(self.out, "valuation-stock.json").get("items", {})
                        if code in stock_rows:
                            explicit = [("stock", code)]
                if re.fullmatch(r"[0-9]{5,6}", code):
                    explicit = [item for item in names if item[1].split(".")[0] == code]
                    if not explicit:
                        stocks = self.load(self.out, "valuation-stock.json").get("items", {})
                        explicit = [("stock", code+suffix) for suffix in (".SH", ".SZ", ".BJ") if code+suffix in stocks]
            hk = stock_board.name_matches(self,term) if not (exact_current or exact_named or alias_named or explicit) else []
            for item in exact_current or exact_named or alias_named or explicit or hk:
                found.setdefault(item, names.get(item))
        return list(found)[:6]

    @staticmethod
    def subject_code(kind, code):
        if kind == "index" and re.fullmatch(r"(?:sh|sz)[0-9]{6}", code, re.I):
            code = code[2:] + "." + code[:2].upper()
        return code if valid_subject(kind, code) else None

    def metric_definitions(self, terms, requested, context=None):
        rows = list(CATALOG.values())
        if terms:
            def matching(row, term):
                word = normalized(term)
                names = (row["key"], *METRIC_ALIASES.get(row["key"], ()))
                if word in normalized(row["label"]) or any(word == normalized(name) for name in names):
                    return True
                return any(re.search(r"[\u4e00-\u9fff]", name) and normalized(name) in word for name in names)

            selected = set()
            for term in terms:
                exact = [row for row in rows if normalized(term) in {
                    normalized(name) for name in (row["key"], row["label"], *METRIC_ALIASES.get(row["key"], ())) }]
                selected.update(row["key"] for row in (exact or [row for row in rows if matching(row, term)]))
            rows = [row for row in rows if row["key"] in selected]
        return Evidence("站内指标公式与释义", "/metrics/", "", len(rows), {"metrics": rows})

    def instrument(self, terms, requested, context=None, *, compact=False):
        subjects = self.subjects(terms, context)
        data = []
        through = self.now.date().isoformat()
        daily = self.load(self.out, "daily-market.json") if not compact or requested else {}
        active = {}
        kinds = {kind for kind, _ in subjects}
        feeds = {"stock": (("board-stock-quotes.json", "stocks"), ("stock-quotes.json", "stocks")),
                 "sector": (("sector-quotes.json", "sectors"),), "index": (("live-quotes.json", "market"),)}
        for kind in kinds:
            if kind=="stock" and all(c.endswith(".HK") for k,c in subjects if k=="stock"):
                active[kind]={}
                continue
            active[kind] = {code: row for filename, field in feeds[kind]
                            for row in self.load(self.out, filename).get(field, [])
                            if (code := self.subject_code(kind, row.get("code") or row.get("id", ""))) and (kind, code) in subjects}
        directory = self.load(self.site, "sector-catalog.json").get("items", []) if "sector" in kinds else []
        full_names = {row.get("code"): row.get("fullname") for row in directory}
        for kind, code in subjects:
            if kind == "index" and code in GLOBAL_INDICES:
                name, market = GLOBAL_INDICES[code]
                history = self.global_history(code, requested)
                quote = {}
                if history:
                    bar = history[-1]
                    quote = {"price": bar["close"], "quote_at": bar["date"], "quote_basis": "当地交易日收盘点位"}
                    if number(bar.get("change_pct")):
                        quote.update(change_pct=bar["change_pct"], change_at=bar["date"], change_basis="当地交易日收盘涨跌幅")
                if compact:
                    quote = self.global_intraday_quote(code, market, requested, quote.get("quote_at")) or quote
                study = self.study_snapshot(kind,code,requested,include_flows=not compact)
                data.append({"type": kind, "code": code, "name": name, "market": market, "quote": quote,
                             "metrics": [], "recent_daily": history[-22:], **study, "href": f"/?index={code}#overview"})
                continue
            target = kind, code, compact
            if target not in self.asset_cache:
                # The chat service's filesystem stays read-only. SQLite WAL sidecars belong
                # to the quote service; even a quick price query uses the private socket.
                fetched = research_record(kind, code, compact=compact) if self.state == STATE else {}
                self.asset_cache[target] = fetched or self.load(self.out, f"asset-research/{kind}/{code}.json")
            packet = self.asset_cache[target]
            if packet.get("code") != code or packet.get("type") != kind:
                packet = {}
            study = self.study_snapshot(kind,code,requested,packet.get("liquidity"),include_flows=not compact)
            valuation = []
            if not compact or not study.get("valuation_comparison"):
                roster = self.load(self.out, f"sector-members/{code}.json") if kind == "sector" else None
                valuation = asset_metrics(kind, code, through, lambda name: self.load(self.out, name), roster)
            saved = () if compact else packet.get("metrics", [])
            if requested:
                valuation = [row for row in valuation if date_of(row.get("as_of")) == requested]
                saved = [row for row in saved if date_of(row.get("as_of")) == requested]
            fields = ("key", "label", "value", "unit", "as_of", "basis", "missing_reason",
                      "sample_count", "total_count", "coverage_pct", "membership_as_of")
            quote = project(packet, ("price", "change_pct", "quote_at", "change_at", "quote_basis", "change_basis"))
            for value, stamp, basis in (("price", "quote_at", "quote_basis"), ("change_pct", "change_at", "change_basis")):
                at = quote.get(stamp)
                day, observed = date_of(at), clock(at, self.now)
                if not number(quote.get(value)) or not day or day > through or (observed and observed > self.now) or (requested and requested != day):
                    for key in (value, stamp, basis):
                        quote.pop(key, None)
            hk = kind=="stock" and code.endswith(".HK")
            snapshot = stock_board.hk_snapshot(self,code,requested) if hk else active[kind].get(code, {})
            if hk:
                latest_closed=last_completed("HK", self.now).date().isoformat()
                if quote.get("quote_basis")=="close" and date_of(quote.get("quote_at"))>latest_closed:
                    quote={}
                if snapshot.get("quote_source")=="hkex" and snapshot["quote_timestamp"]<=latest_closed:
                    settled=snapshot["quote_timestamp"]
                    if settled>=date_of(quote.get("quote_at")):
                        quote.update(price=snapshot["price"],quote_at=settled,quote_basis="close")
                        for key in ("change_pct","change_at","change_basis"):
                            quote.pop(key,None)
                        if number(snapshot.get("change_pct")):
                            quote.update(change_pct=snapshot["change_pct"],change_at=settled,change_basis="close")
                stock_board.add_hk_facts(study,snapshot,quote,packet)
            if not snapshot and kind == "stock" and not hk:
                snapshot = daily.get("stocks", {}).get(code, {})
            at = clock(snapshot.get("quote_timestamp"), self.now)
            if at and at <= self.now and (not requested or requested == at.date().isoformat()):
                for key, stamp, basis in (("price", "quote_at", "quote_basis"), ("change_pct", "change_at", "change_basis")):
                    existing = clock(quote.get(stamp), self.now)
                    newer = at > existing if existing else at.date().isoformat() > date_of(quote.get(stamp))
                    if number(snapshot.get(key)) and (key not in quote or newer):
                        quote.update({key: snapshot[key], stamp: at.isoformat(), basis: "已发布行情快照"})
            if requested and requested <= through and not hk:
                legacy_id = code[-2:].lower() + code[:6] if kind == "index" else code
                bars = daily.get("bars", {})
                bar = bars.get(code, {}).get(requested) or bars.get(legacy_id, {}).get(requested, {})
                history = next((row for row in (packet.get("chart") or {}).get("daily", {}).get("rows", [])
                                if row.get("day") == requested), {})
                close = bar.get("close", history.get("raw_close"))
                if number(close):
                    quote.update(price=close, quote_at=requested, quote_basis="已发布收盘价")
                if number(bar.get("change_pct")):
                    quote.update(change_pct=bar["change_pct"], change_at=requested, change_basis="已发布收盘日线")
            # Match the website's finished-session rule, even if its HTTP worker is busy.
            # Do not pair a closing price with an earlier intraday percentage.
            official = self.daily_close(packet, requested) if not hk or (
                requested and requested<=latest_closed and requested<stock_board.current_day("HK",self.now)) else {}
            if (day := official.get("day")) and day >= date_of(quote.get("quote_at")):
                quote.update(price=official["close"], quote_at=day, quote_basis="close")
            if quote.get("quote_basis") == "close" and quote.get("change_at") != quote.get("quote_at"):
                for key in ("change_pct", "change_at", "change_basis"):
                    quote.pop(key, None)
            metrics = [project(row, fields) for row in valuation]
            metrics.extend(project(row, fields) for row in saved
                           if row.get("key") in CATALOG and row.get("group") != "valuation")
            for metric in metrics:
                metric.update(project(CATALOG[metric["key"]], ("formula", "description")))
            name = (full_names.get(code) if kind == "sector" else None) or packet.get("name") or snapshot.get("name") or code
            href = "/sector/?" + urlencode({"code": code}) if kind == "sector" else "/asset/?" + urlencode({"type": kind, "code": code})
            data.append({"type": kind, "code": code, "name": name, "quote": quote,
                         **({"market":"HK","currency":stock_board.hk_unit(self,code)} if hk else {}),
                         "metrics": metrics, "href": href, **study})
        available = [row for row in data if row["quote"] or row.get("liquidity") or row.get("valuation_comparison")
                     or any(number(m.get("value")) for m in row["metrics"])]
        latest = max((date_of(stamp) for item in available for stamp in [
            item["quote"].get("quote_at"), item["quote"].get("change_at"),
            *(m.get("as_of") for m in item["metrics"] if number(m.get("value")))]), default="")
        href = data[0]["href"] if len(data) == 1 else "/#overview"
        return Evidence("研究详情行情与指标", href, latest, len(available), {"instruments": data})


SKILLS = {
    "market": ("核对指数与板块行情", Published.market),
    "flows": ("核对资金流向、市场范围和时间", Published.flows),
    "compass": ("核对市场风向标与披露期", Published.compass),
    "sentiment": ("比对同日快讯情绪与板块表现", Published.sentiment),
    "trend": ("比较 5／10／20 日收盘趋势", Published.trend),
    "news": ("查阅已发布快讯", Published.news),
    "policy": ("核对政策原文出处", Published.policy),
    "funds": ("核对场内基金目录与净值", Published.funds),
    "valuations": ("核对估值筛选结果", Published.valuations),
    "otc_funds": ("核对场外公募份额与净值", Published.otc_funds),
    "holdings": ("核对机构持仓披露", Published.holdings),
    "announcements": ("查阅上市公司公告", Published.announcements),
    "reports": ("查阅本站研报", Published.reports),
    "macro": ("核对经济指标与公布时间", Published.macro),
    "metrics": ("查阅指标公式与释义", Published.metric_definitions),
    "instrument": ("核对研究详情行情与指标", Published.instrument),
}
