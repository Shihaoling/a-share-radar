"""Fixed user-authorized data destination, primary credential and shared rate gate."""
import hashlib,hmac,json,math,os,sys,time
from contextlib import contextmanager
from pathlib import Path
from .request_policy import MAX_REQUESTS, read_policy

PRIMARY_ENDPOINT='http://1.15.232.63:8030/'
ENDPOINT=PRIMARY_ENDPOINT
REGULAR_APIS=frozenset({'trade_cal','daily','daily_basic','index_daily','index_classify','sw_daily','index_member_all','index_basic','income','income_vip','balancesheet','balancesheet_vip','cashflow','cashflow_vip','fina_indicator','forecast','express','moneyflow','moneyflow_ind_ths','fund_basic','fund_nav','fund_daily','etf_basic','etf_share_size','cn_cpi','cn_gdp','cyq_perf'})

def credential_matches(token):
    expected = os.environ.get("RADAR_EXPECTED_PRIMARY_KEY_SHA256")
    return not expected or hmac.compare_digest(hashlib.sha256(token.strip().encode()).hexdigest(), expected)


def primary_token():
    """Use only the primary credential. A failed systemd mount must fail closed."""
    directory = os.getenv("CREDENTIALS_DIRECTORY")
    if directory:
        try:
            value = (Path(directory) / "primary-data-token").read_text().strip()
        except (OSError, UnicodeError):
            return ""
    else:
        value = os.getenv("PRIMARY_DATA_TOKEN", "").strip()
    if (40 <= len(value) <= 128 and all(c in "0123456789abcdef" for c in value)
            and credential_matches(value)):
        return value
    return ""


def _gate_path():
    value=os.environ.get('RADAR_SERVICE_GATE_FILE')
    return Path(value) if value else None

def _read():
    path = _gate_path()
    if path is None:
        return {}
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("invalid shared gate")
    for key in ("last", "host_until", "primary_until", "last_accounted", "etf_limited_at"):
        stamp = state.get(key, 0)
        if type(stamp) not in (int, float) or not math.isfinite(stamp):
            raise ValueError("invalid gate timestamp")
    for key in ("apis", "api_codes", "usage"):
        if key in state and not isinstance(state[key], dict):
            raise ValueError("invalid gate mapping")
    if any(type(t) not in (int, float) or not math.isfinite(t) for t in state.get("apis", {}).values()):
        raise ValueError("invalid API cooldown")
    for key in ("request_window", "recent_rt_429"):
        stamps = state.get(key, [])
        if not isinstance(stamps, list) or any(type(t) not in (int, float) or not math.isfinite(t) for t in stamps):
            raise ValueError("invalid gate window")
    return state


def _save(state):
    path=_gate_path()
    if path:
        path.parent.mkdir(parents=True,exist_ok=True)
        temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(state));temporary.replace(path)
@contextmanager
def _edit_gate():
    path = _gate_path()
    if path is None:
        yield {}
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # The worker's network lock is separate. Only serialize the brief file update.
    with path.with_suffix('.update.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        state = _read()
        yield state
        _save(state)


REALTIME_BATCHES = frozenset({"rt_idx_k", "rt_k"})
# Allow a short cadence only between completed calls of the nightly backfill.
# Ordinary clients, user-triggered reads and publishing jobs retain their gaps.
ARCHIVE_BATCHES = frozenset({"daily","daily_basic","index_daily","index_dailybasic",
                             "fund_daily","fund_nav","sw_daily","ths_daily"})


HOST_LIMIT = MAX_REQUESTS
RELAY_LIMIT = 6
EVENT_LIMIT = 64
METERED_APIS = REGULAR_APIS | REALTIME_BATCHES | {
    "rt_etf_k", "rt_sw_k", "news", "major_news", "cctv_news", "anns_d", "idx_mins",
    "sw_mins", "stk_mins", "rt_min_daily", "index_weight", "index_dailybasic", "daily_info", "sz_daily_info", "margin",
    "ths_hot", "ths_daily", "ths_member", "stock_basic", "index_global",
    "research_report", "fund_basic", "fund_daily", "fund_share", "fund_portfolio", "fund_nav",
    "etf_basic", "etf_share_size", "hk_basic", "dividend", "fund_div",
}


def _window(state, now):
    # Keep future timestamps on clock rollback. Forget a start exactly at t-60.
    starts = state.get("request_window", [])
    starts = [t for t in starts if t > now - 60]
    # A still-running old worker writes last/last_api under the same locks.
    last = state.get("last", 0)
    legacy = last > now - 60 and last > state.get("last_accounted", 0)
    if legacy:
        starts.append(last)
    return sorted(starts), legacy


def _realtime_spacing(state, now):
    hits = sum(stamp > now - 600 for stamp in state.get("recent_rt_429", []))
    return 15 if hits >= 3 else 10 if hits >= 2 else 5


def realtime_min_gap():
    """Read the current realtime pacing tier without updating the shared gate."""
    try:
        return _realtime_spacing(_read(), time.time())
    except (OSError, ValueError, TypeError):
        return 15


def _healthy_archive_pair(state, api, now, starts):
    if (api not in ARCHIVE_BATCHES or state.get("last_api") not in ARCHIVE_BATCHES
            or state.get("last_route") != "primary" or _worker() != "cycle_collect"
            or len(starts) >= 16 or any(t > now - 600 for t in state.get("recent_rt_429", []))):
        return False
    recent = state.get("usage", {}).get("recent", [])
    last = recent[-1] if recent else {}
    if (last.get("started_at") != state.get("last") or last.get("worker") != "cycle_collect"
            or last.get("api") != state.get("last_api") or last.get("outcome") != "ok"
            or last.get("route") != "primary" or last.get("duration_ms", 10000) > 1800):
        return False
    return all(row.get("outcome") == "ok" for row in recent
               if row.get("started_at", 0) > now - 180)


# The exchange at 11:30 / 15:00 may still be publishing its last tick.
# Only protect the existing :33 and :41 sends when this session actually
# has a live quote worker. An idle installation has no reserved windows.
def _settlement_wait(state, api, now):
    if api in REALTIME_BATCHES:
        return 0
    local = (now + 8*3600) % 86400
    if int(local // 60) not in (690, 900) or not 29 <= local % 60 < 47:
        return 0
    if any(row.get("api") in REALTIME_BATCHES and row.get("worker") == "relay_quotes"
           and now-135 < row.get("started_at",0) <= now
           for row in state.get("usage",{}).get("recent",())):
        return 47 - local % 60
    return 0


def _gate_state(state, api, min_interval, now, starts, *, bulk=False):
    host_until = state.get("primary_until", 0)
    key = "primary:"+api
    api_until = state.get('apis', {}).get(key, 0)
    reason = (state.get("primary_code") if host_until >= api_until
              else state.get('api_codes', {}).get(key))
    deadline = max(host_until, api_until)
    limit = min(HOST_LIMIT, read_policy()["limit_60s"])
    if len(starts) >= limit:
        quota_until = starts[-limit] + 60
        if quota_until > deadline:
            deadline, reason = quota_until, "local_rate_limit"
    consecutive_quotes = api in REALTIME_BATCHES and state.get('last_api') in REALTIME_BATCHES
    gap = 5 if consecutive_quotes and min_interval <= 5 else 6
    if consecutive_quotes:
        gap = max(gap, _realtime_spacing(state, now))
    if bulk and min_interval == 3 and _healthy_archive_pair(state, api, now, starts):
        gap = 3
    if bulk and api == state.get("last_api") == "stk_mins" and state.get("last_route") == "primary":
        gap = 3
    spacing = max(0, gap-(now-state.get('last', 0)), _settlement_wait(state, api, now))
    if api in REALTIME_BATCHES and _worker() == "relay_quotes":
        # The scheduler cannot see time spent waiting for a lock or starts
        # from before a restart. Bound actual sends under the same lock as
        # the host-wide quota. At >=5s spacing the 64-event tail is ample.
        recent = [r["started_at"] for r in state.get("usage", {}).get("recent", ())
                  if r.get("worker") == "relay_quotes" and r.get("api") in REALTIME_BATCHES
                  and r.get("started_at", 0) > now - 60]
        if len(recent) >= RELAY_LIMIT:
            spacing = max(spacing, sorted(recent)[-RELAY_LIMIT] + 60 - now)
    return max(0, deadline-now), spacing, reason or 'rate_limited'


def gate_state(api, min_interval=6, *, bulk=False):
    try:
        state = _read()
        now = time.time()
        starts = _window(state, now)[0]
        return _gate_state(state, api, min_interval, now, starts, bulk=bulk)
    except (OSError, ValueError, TypeError):
        return 60, 0, "gate_unavailable"


def gate_delay(api):
    return gate_state(api)[:2]


def _counter(state, api, now):
    totals = state.setdefault("usage", {"since": now, "peak_60s": 0, "apis": {}, "recent": []})
    label = api if api in METERED_APIS else "other"
    counts = totals["apis"].setdefault(label, {"starts": 0, "legacy": 0, "outcomes": {}, "deferred": {}})
    return totals, counts, label


def _increment(counts, key):
    counts[key] = counts.get(key, 0) + 1


def _worker():
    name = Path(sys.argv[0]).stem
    return name if name in {"cloud_news", "training_news", "relay_quotes", "market_daily", "market_reference",
                            "minute_recovery", "cloud_research", "cloud_models", "service_rollout",
                            "probe_stock_api", "sector_directory", "asset_research", "stock_minute_recovery",
                            "market_gap_recovery", "market_fundamentals_history", "company_announcements",
                            "fund_valuation_sources", "valuation_history", "research_report_library", "etf_share_moves",
                            "fund_history", "otc_funds", "cycle_collect", "equity_board", "etf_liquidity", "run"} else "other"


def _add_event(state, api, stamp, outcome, size, route=None):
    totals, counts, label = _counter(state, api, stamp)
    counts["starts"] += 1
    totals["peak_60s"] = max(totals["peak_60s"], size)
    seq = totals["sequence"] = totals.get("sequence", 0) + 1
    totals["recent"].append({"id": seq, "api": label, "started_at": stamp, "outcome": outcome,
                             "worker": "legacy" if outcome == "legacy_unobserved" else _worker()})
    if route:
        totals["recent"][-1]["route"] = route
        _increment(counts.setdefault("routes", {}), route)
    del totals["recent"][:-EVENT_LIMIT]
    if outcome == "legacy_unobserved":
        counts["legacy"] += 1
    return seq


def reserve_request(api, min_interval, remaining, *, primary=True, bulk=False):
    """Check cooldown, host cap and gap, and reserve the actual start under one lock."""
    if not primary:
        raise ValueError("secondary route disabled")
    if _gate_path() is None:
        return 0, 0, "budget_exhausted" if remaining <= 0 else None, None
    with _edit_gate() as state:
        now = time.time()
        starts, legacy = _window(state, now)
        state["request_window"] = starts
        if legacy:
            _add_event(state, state.get("last_api"), state["last"], "legacy_unobserved", len(starts))
            state["last_accounted"] = state["last"]
        cooldown, gap, reason = _gate_state(state, api, min_interval, now, starts, bulk=bulk)
        adaptive = (api in REALTIME_BATCHES and state.get("last_api") in REALTIME_BATCHES
                    and _realtime_spacing(state, now) > 6)
        # An early quote can yield its network lock to news and background work.
        # Allow sub-second scheduler jitter to resolve within a healthy slot.
        yield_quote = api in REALTIME_BATCHES and gap >= 1
        if cooldown or yield_quote or gap >= remaining or remaining <= 0:
            if not cooldown:
                if yield_quote or (adaptive and gap > 0):
                    reason = "adaptive_spacing" if adaptive else "shared_spacing"
                    cooldown = gap
                else:
                    reason = "budget_exhausted"
                    cooldown = 0
            _, counts, _ = _counter(state, api, now)
            _increment(counts["deferred"], reason)
            counts["last_deferred_at"] = now
            return cooldown, 0, reason, None
        if gap:
            return 0, gap, None, None
        starts.append(now)
        route = "primary"
        state.update(last=now, last_api=api, last_accounted=now,last_route=route)
        return 0, 0, None, _add_event(state, api, now, "in_flight", len(starts),route)


def sent(api=None):
    # Compatibility for tools using the old API. Production clients call reserve_request.
    with _edit_gate() as state:
        state['last'] = time.time()
        state['last_api'] = api


def finish_request(api, event, outcome, duration_ms, http_status=None, transport=None, *, row_count=None):
    if event is None:
        return
    with _edit_gate() as state:
        now = time.time()
        totals, counts, _ = _counter(state, api, now)
        _increment(counts["outcomes"], outcome)
        if outcome == "ok":
            counts["last_success_at"] = now
        if transport:
            _increment(counts.setdefault("transport", {}), transport)
        if api in REALTIME_BATCHES and outcome in ("http_429", "provider_429"):
            recent = [stamp for stamp in state.get("recent_rt_429", []) if stamp > now - 600]
            state["recent_rt_429"] = (recent + [now])[-3:]
        row = next((row for row in reversed(totals["recent"]) if row["id"] == event), None)
        if row is not None:
            row.update(finished_at=now, duration_ms=max(0, round(duration_ms)), outcome=outcome)
            if type(http_status) is int and 100 <= http_status <= 599:
                row["http_status"] = http_status
            if transport:
                row["transport"] = transport
            if type(row_count) is int and row_count >= 0:
                row["row_count"] = row_count


def request_usage():
    """Read-only local diagnostics. Timestamps are Unix seconds. No credentials or bodies."""
    state, now = _read(), time.time()
    starts, pending_legacy = _window(state, now)
    data = state.get("usage", {})
    return {"limit_60s": min(HOST_LIMIT, read_policy()["limit_60s"]), "starts_last_60s": len(starts), "pending_legacy": pending_legacy,
            "primary_host_until": state.get("primary_until", 0),
            "realtime_min_gap": _realtime_spacing(state, now),
            "recent_rt_429": [stamp for stamp in state.get("recent_rt_429", []) if stamp > now - 600],
            "since": data.get("since"), "peak_60s": max(data.get("peak_60s", 0), len(starts)),
            "apis": data.get("apis", {}), "recent": data.get("recent", [])}


def failed(api, seconds=60, host=False, *, code='rate_limited', primary=True, transport=None):
    now = time.time()
    pause = max(60, seconds)
    if not primary:
        raise ValueError("secondary route disabled")
    # The ETF timer has its own reserved :16/:49 slots. It never participates
    # in the faster stock/index request spacing, including after a timeout.
    etf = api == "rt_etf_k" and _worker() == "etf_liquidity"
    transient = (not host and code == "transport_error"
                 and transport in ("open_timeout","read_timeout") and seconds == 60
                 and (etf or (api in REALTIME_BATCHES and _worker() == "relay_quotes")))
    api = "primary:"+api
    with _edit_gate() as state:
        deadlines = state.setdefault('apis', {})
        if etf and code == "rate_limited":
            state["etf_limited_at"] = now
        # One isolated local timeout should not cost two more half-minute
        # slots. Preserve the full pause on a repeat, a 429, or a host hold.
        # Store this in the shared gate so process restarts cannot reset it.
        if transient:
            key = "quote_timeout:"+api
            previous = state.get(key)
            if ((previous is None or type(previous) in (int,float) and previous <= now-300)
                    and deadlines.get(api,0) <= now and state.get("primary_until",0) <= now
                    and (not etf or state.get("etf_limited_at", now-600) <= now-600)
                    and not any(t > now-600 for t in state.get("recent_rt_429",()))):
                pause = 18
            state[key] = now
        until = now + pause
        if until >= deadlines.get(api, 0):
            deadlines[api] = until
            state.setdefault('api_codes', {})[api] = code
        if host:
            key = "primary_until"
            if until >= state.get(key,0):
                state[key] = until
                state["primary_code"] = code
        return max(pause, deadlines[api]-now, state.get("primary_until",0)-now)
