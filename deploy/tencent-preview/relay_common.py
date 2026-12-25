"""Bound concurrent I/O. Every send reserves the same atomic primary rate gate."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path

from pipeline.calendar import market_session, shanghai_now
from pipeline.stock_api import _Client

STATE = Path("/var/lib/ashare-radar-preview")


def collection_due(now, *, announcements=False):
    """Select the active schedule from the systemd timer's combined slots."""
    now = shanghai_now(now)
    trading = market_session(now)["phase"] in {"morning", "afternoon", "closing_auction"}
    if trading:
        return announcements or now.minute % 2 == 0
    return now.minute % 10 == (3 if announcements else 0)


@contextmanager
def relay_guard(*, quotes=False):
    gate = Path(os.environ.get("RADAR_SERVICE_GATE_FILE", STATE / "relay/rate-gate.json"))
    os.environ.setdefault("RADAR_SERVICE_GATE_FILE", str(gate))
    gate.parent.mkdir(parents=True, exist_ok=True)
    # A slow 20 s disclosure response must not block two consecutive quotes.
    # Only the serial market worker uses the second lane. The shared atomic
    # start limits, per-route cooldowns and provider 429s still apply to both.
    with gate.with_suffix(".quotes.lock" if quotes else ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def relay_client(token, *, timeout=8, min_gap_seconds=6, quotes=False):
    with relay_guard(quotes=quotes):
        yield _Client(token, {"max_requests": 1, "min_interval_seconds": min_gap_seconds,
                              "timeout_seconds": timeout, "budget_seconds": timeout + 7}, shanghai_now())
