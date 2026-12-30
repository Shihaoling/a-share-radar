"""Admission rules and an offline replay for serial batched quote collection."""

import argparse
from collections import Counter, deque
from datetime import datetime, timedelta
import json
from pathlib import Path

from pipeline.calendar import market_session, shanghai_now


# The normal rotation still covers the whole index directory twice. The
# two short reads contain only six mainland benchmarks. ETF :16/:46,
# news or minute repair :22, reports (even) or announcements (odd) :52.
QUOTE_SLOTS = ((4, "rt_k"), (10, "rt_idx_k"), (28, "rt_idx_k"),
               (34, "rt_k"), (40, "rt_idx_k"), (58, "rt_idx_k"))
PRIORITY_SLOTS = (10, 40)
THROTTLED_SLOTS = ((4, "rt_k"), (28, "rt_idx_k"))
LEGACY_SLOTS = ((3, "rt_idx_k"), (10, "rt_k"), (35, "rt_idx_k"), (42, "rt_k"))
CLOSING_SLOTS = ((33, "rt_idx_k"), (41, "rt_k"))
RETRY_MINUTES = (1, 2, 4, 7, 12, 17, 22, 32, 47)


def close_retry_second(now):
    if now.hour==15 and now.minute in RETRY_MINUTES:
        return 11 if now.minute % 2 else 41
    return None


def settlement_minute(now, phase):
    """Only on an actual session day, after each auction/continuous trading cutoff."""
    return ((phase=="midday_break" and (now.hour,now.minute)==(11,30)) or
            (phase=="post_close" and (now.hour,now.minute)==(15,0)))


class QuoteSchedule:
    def __init__(self, settings):
        self.slot = settings["slot_seconds"]
        self.gap = settings["min_gap_seconds"]
        self.cap = min(settings["project_cap_per_minute"], settings["collector_cap_per_minute"])
        self.batches = tuple(settings["batches"])
        self.staggered = settings.get("staggered_minutes", False)
        self.priority = self.staggered and settings.get("priority_indices") is True
        self.short_read = False
        if self.priority and self.cap != 6:
            raise ValueError("priority index rotation requires a six-start collector budget")
        self.stock_every_slots = settings.get("stock_every_slots", 5)
        if type(self.stock_every_slots) is not int or self.stock_every_slots < 2:
            raise ValueError("expected at least two slots per stock batch")
        if not (1 <= self.slot <= self.gap <= 60 and 1 <= self.cap <= 100):
            raise ValueError("invalid quote request limits")
        if self.batches not in (("rt_idx_k",), ("rt_idx_k", "rt_k")):
            raise ValueError("expected the SXData index batch and optional stock batch")
        self.starts = deque()
        self.last_slot = None
        self.checked_slot = None
        self.slot_ready_at = 0
        self.next_stock_slot = self.stock_every_slots - 1
        self.last_batch = None
        self.paused_until = {}
        self.in_flight = None

    def admit(self, now, *, shared_gate=None, missing_close=False):
        """Reserve at most one start per slot. A missed slot is never replayed."""
        now = shanghai_now(now)
        phase = market_session(now)["phase"]
        settling = self.staggered and settlement_minute(now,phase)
        # One stock-only retry in each bounded window, only until closing quotes arrive.
        retry = close_retry_second(now) if missing_close and self.staggered and phase=="post_close" else None
        if self.in_flight or (not retry and not settling and phase not in {"morning", "afternoon", "closing_auction"}):
            return None
        stamp = now.timestamp()
        while self.starts and self.starts[0] <= stamp - 60:
            self.starts.popleft()
        if len(self.starts) >= self.cap:
            return None
        if self.starts and stamp - self.starts[-1] < self.gap:
            return None
        if self.staggered:
            slots = QUOTE_SLOTS if self.priority else LEGACY_SLOTS
            if retry:
                slots = ((retry, "rt_k"),)
            elif settling:
                # A 15:00:03 call can precede the exchange's closing timestamp.
                # One ordinary pair only. No new cadence beyond the close minute.
                slots = CLOSING_SLOTS if self.gap <= 8 else ((11,"rt_idx_k"), CLOSING_SLOTS[-1])
            elif self.priority and self.gap > 5:
                # Retain one stock batch and one complete index batch when
                # the provider raises its backoff tier. Never add a retry.
                slots = THROTTLED_SLOTS
            elif self.gap > 12:
                slots = (slots[0], slots[-1])
            for second, batch in slots:
                if batch not in self.batches or (now.second-second) % 60 >= 4:
                    continue
                minute = now.replace(second=0, microsecond=0)
                if now.second < second:
                    # :58 may be waiting on the gap after a late report.
                    # Only continue an already checked window, never start
                    # a previous minute or a previous session on cold boot.
                    minute -= timedelta(minutes=1)
                    if self.checked_slot != (minute, second):
                        continue
                key = (minute, second)
                if self.last_slot == key or stamp < self.paused_until.get(batch, 0):
                    return None
                # A background request may finish just before this slot. Wait
                # outside the network lock if the shared gap fits in the slot.
                # The sender still reserves atomically immediately before I/O.
                if shared_gate is not None and self.checked_slot != key:
                    self.checked_slot = key
                    cooldown, gap, _ = shared_gate(batch, self.gap)
                    slot_end = key[0].timestamp() + second + 4
                    self.slot_ready_at = stamp + gap if not cooldown and 1 <= gap < slot_end - stamp else stamp
                if stamp < self.slot_ready_at:
                    return None
                self.short_read = slots is QUOTE_SLOTS and second in PRIORITY_SLOTS
                self.last_slot = key
                self.starts.append(stamp)
                self.in_flight = batch
                return batch
            return None
        start_hour, start_minute = (9, 30) if phase == "morning" else (13, 0)
        opening = now.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)
        slot_index = int((now - opening).total_seconds()) // self.slot
        key = (opening, slot_index)
        if self.last_slot is not None and key <= self.last_slot:
            return None
        if self.last_slot is None or self.last_slot[0] != opening:
            self.next_stock_slot = self.stock_every_slots - 1
            self.last_batch = None
        self.last_slot = key
        # A delayed index call may skip the nominal stock slot. Give the next
        # available slot to stocks, keeping an index turn between stock turns.
        batch = "rt_idx_k"
        if "rt_k" in self.batches and slot_index >= self.next_stock_slot and self.last_batch == "rt_idx_k":
            batch = "rt_k"
            self.next_stock_slot = slot_index + self.stock_every_slots
        self.last_batch = batch
        if stamp < self.paused_until.get(batch, 0):
            return None
        self.starts.append(stamp)
        self.in_flight = batch
        return batch

    def loop_delay(self, now, *, active=False, missing_close=False):
        """Wake at a permitted retry second, without busy polling while closed."""
        if active:
            return self.poll_delay(now)
        if missing_close and self.staggered:
            now=shanghai_now(now)
            second=close_retry_second(now)
            if second is not None:
                start=now.replace(second=second,microsecond=0)
                if start>now:
                    return max(.005,min(2,(start-now).total_seconds()))
                if now.second<second+4 and self.last_slot!=(start.replace(second=0),second):
                    return self.poll_delay(now)
        return 2

    def poll_delay(self, now):
        """Wake on slot/permit boundaries so sub-second jitter does not compound every minute."""
        if not self.staggered:
            return .25
        stamp = now.timestamp()
        minute = now.replace(second=0, microsecond=0).timestamp()
        slots = QUOTE_SLOTS if self.priority else LEGACY_SLOTS
        cues = [minute + second for second, _ in slots+CLOSING_SLOTS]
        if len(self.starts) >= self.cap:
            cues.append(self.starts[0] + 60)
        if self.starts:
            cues.append(self.starts[-1] + self.gap)
        cues.append(self.slot_ready_at)
        return max(.005, min([.25] + [t - stamp for t in cues if t > stamp]))

    def finish(self, now, retry_after=0, *, host=False, deferred=False, sent=True):
        if self.staggered and self.in_flight and deferred and not sent and self.starts:
            # The slot stays consumed. An unsent reservation does not consume
            # next minute's rolling permit or force a second synthetic gap.
            self.starts.pop()
        # A stock slot blocked before sending still owes the market a stock call.
        if not self.staggered and deferred and self.in_flight == "rt_k" and self.last_slot is not None:
            self.next_stock_slot = self.last_slot[1] + 1
            self.last_batch = "rt_idx_k"
        if self.in_flight and retry_after:
            until = shanghai_now(now).timestamp() + max(60, retry_after)
            for batch in self.batches if host else (self.in_flight,):
                self.paused_until[batch] = max(self.paused_until.get(batch, 0), until)
        self.in_flight = None


def replay(settings, start, seconds):
    schedule = QuoteSchedule(settings)
    requests = []
    peak = 0
    for offset in range(seconds):
        now = start + timedelta(seconds=offset)
        batch = schedule.admit(now)
        if batch:
            requests.append({"time": now.isoformat(timespec="seconds"), "batch": batch, "priority":schedule.short_read})
            peak = max(peak, len(schedule.starts))
            schedule.finish(now)
    return {"mode": "offline_schedule_replay", "peak_starts_in_60s": peak,
            "counts": dict(Counter(event["batch"] for event in requests)), "slots": requests}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", required=True, type=datetime.fromisoformat)
    parser.add_argument("--seconds", type=int, default=60, choices=range(1, 301), metavar="1..300")
    args = parser.parse_args()
    profile = Path(__file__).with_name("relay-active.json")
    settings = json.loads(profile.read_text(encoding="utf-8"))
    print(json.dumps(replay(settings, shanghai_now(args.at), args.seconds), ensure_ascii=False))


if __name__ == "__main__":
    main()
