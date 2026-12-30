"""Bound concurrent I/O. Every send reserves the same atomic primary rate gate."""

from contextlib import contextmanager
import fcntl
import os
import socket
import time
from pathlib import Path

from pipeline.calendar import market_session, shanghai_now
from pipeline.stock_api import _Client

STATE = Path("/var/lib/ashare-radar-preview")


class Watchdog:
    """Ping systemd from the worker loop only. A blocked collector cannot ping."""
    def __init__(self):
        self.address = os.getenv("NOTIFY_SOCKET")
        self.due = 0
        try:
            interval = int(os.getenv("WATCHDOG_USEC", "0")) / 1_000_000
            owner = int(os.getenv("WATCHDOG_PID", str(os.getpid())))
        except (ValueError, OverflowError):
            interval, owner = 0, None
        if not self.address or interval <= 0 or owner != os.getpid():
            self.address = None
        elif self.address.startswith("@"):
            self.address = "\0" + self.address[1:]
        self.interval = min(interval / 3, 25)

    def tick(self):
        if not self.address or time.monotonic() < self.due:
            return
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                sock.sendto(b"WATCHDOG=1", self.address)
            self.due = time.monotonic() + self.interval
        except OSError:
            # A transient notify backlog must not delay an exchange slot.
            self.due = time.monotonic() + 1


def collection_due(now, *, announcements=False):
    """Select the active schedule from the systemd timer's combined slots."""
    now = shanghai_now(now)
    trading = market_session(now)["phase"] in {"morning", "afternoon", "closing_auction"}
    if trading:
        # :28 also wakes on a ten-minute out-of-hours schedule. Suppress
        # these redundant starts during trading, including on the odd :03.
        if announcements:
            return now.minute % 2 == 1 and now.second >= 52
        return now.minute % 2 == 0
    # Even slots only for CLS. The :08 announcement pass only reads the head.
    return now.minute % 10 in ((3, 8) if announcements else (0, 4, 8))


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
