"""Fill longer asset valuation histories in the shared historical request budget."""
from collections import defaultdict
from datetime import date, timedelta

from pipeline.calendar import is_trading_day
from pipeline.stock_api import _Failure
from relay_common import STATE
from relay_quotes import publish
from research_valuation import APIS, normalized_rows, read_packet
import valuation_history as valuation

FIELDS = {api: ",".join(("ts_code", "trade_date", *fields)) for api, fields in APIS.values()}
QUOTES = STATE / "quote-output"
DATABASE = STATE / "asset-research/research.sqlite3"


def index_rows(rows, code, start, end):
    if len(rows) >= 3000:
        raise _Failure("truncated_valuation_series")
    grouped = defaultdict(list)
    for row in rows:
        raw = row.get("trade_date")
        try:
            stamp = date.fromisoformat(raw)
        except (TypeError, ValueError):
            continue
        if row.get("ts_code") != code or not start <= stamp <= end:
            raise _Failure("unexpected_valuation_series")
        if is_trading_day(stamp):
            grouped[stamp.isoformat()].append(row)
    items = {}
    for day, observations in grouped.items():
        values = normalized_rows("index", observations, day).get(code)
        if values:
            items[day] = values
    if len(items) < 250 or min(items) > (start + timedelta(days=14)).isoformat():
        raise _Failure("incomplete_index_valuation_series")
    return items


def step(client, cache, latest, now, *, quotes=QUOTES, database=DATABASE):
    status_path = cache / "archive-retry.json"
    retry = {k:v for k,v in read_packet(status_path).items() if v > now.timestamp()}
    day = date.fromisoformat(latest)
    months = valuation.month_ends(day, 36)
    near = valuation.recent_sessions(latest)
    if not months:
        return False
    native = read_packet(quotes / "valuation-index.json").get("items", {})
    index_codes = sorted((c for c in native if valuation.ASSET_CODE.fullmatch(c)), key=lambda c: (c != "000001.SH", c))
    index_dir = cache / "index-daily"
    index_job = next((code for code in index_codes if "index:" + code not in retry and not (index_dir / f"{code}.json").exists()), None)
    options = sorted(near, reverse=True) + [d for d in reversed(months) if d not in near]
    task = next(((kind,d) for d in options for kind in ("stock","sector")
                 if f"{kind}:{d}" not in retry and not (cache / f"{kind}-{d}.json").exists()), None)
    if index_job is None and task is None:
        return False
    key = f"index:{index_job}" if index_job else ":".join(task)
    client.request_fields = FIELDS
    try:
        if index_job:
            try:
                start = day.replace(year=day.year - 3)
            except ValueError:
                start = day.replace(year=day.year - 3, day=28)
            rows = client.request_primary(APIS["index"][0], {"ts_code":index_job, "start_date":start.strftime("%Y%m%d"),
                                                             "end_date":day.strftime("%Y%m%d")}, bulk=True)
            items = index_rows(rows, index_job, start, day)
            publish(index_dir / f"{index_job}.json", {"code":index_job, "items":items})
            valuation.render(cache, quotes / "valuation-history", quotes, database, latest,
                             now.isoformat(timespec="seconds"), only="index", only_code=index_job)
        else:
            kind, session = task
            rows = client.request_primary(APIS[kind][0], {"trade_date":session.replace("-", "")}, bulk=True)
            items = normalized_rows(kind, rows, session)
            if len(items) < valuation.MIN_RECEIPT[kind] or (kind == "stock" and len(rows) >= 6000):
                raise _Failure("incomplete_valuation_cross_section")
            publish(cache / f"{kind}-{session}.json", {"trade_date":session, "items":items})
        print("asset valuation archive", key, len(items), flush=True)
    except _Failure as error:
        print("asset valuation archive", key, error.code, flush=True)
        if error.deferred:
            return True
        retry[key] = now.timestamp() + max(86400, error.retry_seconds)
    publish(status_path, retry)
    return True
