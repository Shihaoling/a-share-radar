"""Admission and recovery of the active Tencent quote profile, without any network."""
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if sys.platform == 'win32':
    raise unittest.SkipTest("Tencent Cloud workers use POSIX file locking")

DEPLOY = Path(__file__).resolve().parents[1] / "deploy/tencent-preview"
with patch.object(sys, "path", [str(DEPLOY), *sys.path]):
    from quote_schedule import QuoteSchedule
    from relay_quotes import restore_gate_cooldowns

ACTIVE = json.loads((DEPLOY / "relay-active.json").read_text())
LEGACY = dict(ACTIVE, priority_indices=False, collector_cap_per_minute=4)
PROFILE = dict(ACTIVE, staggered_minutes=False, collector_cap_per_minute=12)


def at(time):
    return datetime.fromisoformat("2026-11-19T" + time + "+08:00")


def collect(schedule, start, seconds, costs=()):
    events = []
    now = start
    end = start + timedelta(seconds=seconds)
    while now < end:
        batch = schedule.admit(now)
        if batch:
            duration = costs[len(events) % len(costs)] if costs else 0
            events.append((now, batch))
            now += timedelta(seconds=duration)
            schedule.finish(now)
        now += timedelta(seconds=0.25)
    return events


class CloudQuoteScheduleTests(unittest.TestCase):
    def test_retry_wakes_for_late_shared_permit_without_adding_a_slot(self):
        for minute,second in ((1,11),(2,41)):
            opening=at("15:%02d:%02d"%(minute,second))
            now=opening-timedelta(seconds=1)
            first=opening+timedelta(seconds=3.5)
            schedule=QuoteSchedule(ACTIVE)
            starts=[]
            while now<opening+timedelta(seconds=8):
                batch=schedule.admit(now,missing_close=True,
                    shared_gate=lambda *_:(0,max(0,(first-now).total_seconds()),"shared_spacing"))
                if batch:
                    starts.append((batch,now))
                    schedule.finish(now)
                pause=schedule.loop_delay(now,missing_close=True)
                self.assertGreater(pause,0)
                now+=timedelta(seconds=pause)
            self.assertEqual(starts,[("rt_k",first)])
            self.assertEqual(schedule.loop_delay(opening,missing_close=False),2)
            self.assertEqual(schedule.loop_delay(at("15:48:10"),missing_close=True),2)

    def test_missing_close_only_uses_bounded_stock_slots_on_trading_days(self):
        schedule = QuoteSchedule(ACTIVE)
        for stamp in ("15:01:03","15:01:33","15:01:41","15:03:11","15:48:41","16:01:11"):
            self.assertIsNone(schedule.admit(at(stamp), missing_close=True))
        self.assertIsNone(schedule.admit(at("15:01:11")+timedelta(days=2), missing_close=True))
        self.assertIsNone(schedule.admit(at("15:01:11"), missing_close=False))
        self.assertEqual(schedule.admit(at("15:01:11"), missing_close=True), "rt_k")
        schedule.finish(at("15:01:12"),deferred=True,sent=False)
        self.assertIsNone(schedule.admit(at("15:01:13"), missing_close=True))
        self.assertEqual(schedule.admit(at("15:02:41"), missing_close=True), "rt_k")
        schedule.finish(at("15:02:43"),retry_after=120)
        self.assertIsNone(schedule.admit(at("15:04:41"), missing_close=True))
        self.assertIsNone(schedule.admit(at("15:07:11"), missing_close=False))

    def test_active_profile_keeps_each_lane_on_its_own_half_minute(self):
        for opening in ("09:30:00", "13:00:00"):
            start = at(opening)
            events = collect(QuoteSchedule(ACTIVE),start,120)
            self.assertEqual([(int((stamp-start).total_seconds()),batch) for stamp,batch in events],
                             [(k+sec,batch) for k in (0,60) for sec,batch in
                              ((4,"rt_k"),(10,"rt_idx_k"),(28,"rt_idx_k"),(34,"rt_k"),(40,"rt_idx_k"),(58,"rt_idx_k"))])
            slow = QuoteSchedule(ACTIVE)
            slow.gap = 15
            self.assertEqual([batch for _,batch in collect(slow,start,120)], ["rt_k","rt_idx_k"]*2)

    def test_final_pair_after_each_cutoff_obeys_limits_and_never_opens_a_holiday(self):
        for start in (at("11:30:00"),at("15:00:00")):
            self.assertEqual(collect(QuoteSchedule(ACTIVE),start,120),
                             [(start+timedelta(seconds=33),"rt_idx_k"),(start+timedelta(seconds=41),"rt_k")])
            self.assertFalse(collect(QuoteSchedule(PROFILE),start,120))
            self.assertFalse(collect(QuoteSchedule(ACTIVE),start+timedelta(days=2),120))
            limited=QuoteSchedule(ACTIVE)
            limited.gap=15
            self.assertEqual(collect(limited,start,80),
                             [(start+timedelta(seconds=11),"rt_idx_k"),(start+timedelta(seconds=41),"rt_k")])
            hold=QuoteSchedule(ACTIVE)
            self.assertEqual(hold.admit(start-timedelta(seconds=26)),"rt_k")
            hold.finish(start-timedelta(seconds=13),retry_after=120,host=True)
            self.assertFalse(collect(hold,start,120))

    def test_gate_wait_and_unsent_turn_keep_actual_cap_and_do_not_replay(self):
        schedule = QuoteSchedule(LEGACY)
        self.assertIsNone(schedule.admit(at("09:30:03"),shared_gate=lambda *_:(0,2.08,"shared_spacing")))
        self.assertAlmostEqual(schedule.poll_delay(at("09:30:05")),.08,places=5)
        self.assertEqual(schedule.admit(at("09:30:05.080")),"rt_idx_k")
        schedule.finish(at("09:30:05.100"),deferred=True,sent=False)
        self.assertEqual(len(schedule.starts),0)
        self.assertIsNone(schedule.admit(at("09:30:05.600")))
        self.assertEqual(schedule.admit(at("09:30:11")),"rt_k")
        schedule.finish(at("09:30:11.5"),deferred=True,sent=True)
        self.assertEqual(len(schedule.starts),1)
        self.assertAlmostEqual(schedule.poll_delay(at("09:30:32.948")),.052,places=5)

    def test_evening_recovery_has_one_staggered_trigger_per_hour(self):
        config=(DEPLOY/"ashare-market-gap-recovery.timer").read_text().splitlines()
        self.assertEqual([v for v in config if v.startswith("OnCalendar=")],
                         ["OnCalendar=Mon..Fri *-*-* 19,20,21:00:23 Asia/Shanghai"])
        self.assertIn("RandomizedDelaySec=6s",config)
        self.assertIn("Unit=ashare-market-gap-recovery@session.service",config)
        self.assertIn("Persistent=true",config)
        service=(DEPLOY/"ashare-market-fundamentals-history.service").read_text()
        writable=[line for line in service.splitlines() if line.startswith("ReadWritePaths=")]
        self.assertIn("/var/lib/ashare-radar-preview/asset-research/valuation-history"," ".join(writable))

    def test_all_scheduled_starts_leave_room_for_the_shared_gate(self):
        from quote_schedule import QUOTE_SLOTS
        import re
        for minute in range(10):
            starts=[s for s,_ in QUOTE_SLOTS]
            short = {0:("preview-news@","*:00/5"), 1:("news-context","*:01/10,04/10,08/10"),
                     2:("company-announcements","10,13,14:02/5"), 3:("minute-recovery","10,13,14:03/10,09/10"),
                     6:("stock-minute-midday","10,13,14:06/10")}
            lane = short[{4:1,5:0,7:2,8:1,9:3}.get(minute,minute)]
            alternate = ("stock-minute-midday","10,13,14:01/2") if minute%2 else ("research-report-collect","10,13,14:00/2")
            for unit, rule in (("etf-liquidity","10,13,14:*"),alternate,lane):
                content = (DEPLOY/("ashare-"+unit+".timer")).read_text()
                line = next(r for r in content.splitlines() if " "+rule+":" in r)
                starts.extend(map(int,re.search(r":([0-9,]+) Asia/Shanghai",line)[1].split(",")))
            self.assertEqual(sorted(starts),list(range(4,60,6)),minute)

    def test_only_two_reads_are_narrow_and_only_include_the_six_benchmarks(self):
        from relay_quotes import INDUSTRIES, priority_indices
        codes = "000001.SH 000300.SH 000905.SH 000688.SH 399001.SZ 399006.SZ".split()
        main = {code:"test-"+code for code in codes}
        self.assertEqual(priority_indices({**INDUSTRIES, **main, "399999.SZ":"other"}),main)
        self.assertEqual(priority_indices(INDUSTRIES),{})
        schedule = QuoteSchedule(ACTIVE)
        for second in [4,10,28,34,40,58]:
            now = at("09:30:%02d" % second)
            self.assertIsNotNone(schedule.admit(now))
            self.assertEqual(schedule.short_read,second in (10,40))
            schedule.finish(now)
        self.assertEqual(schedule.admit(at("11:30:33")), "rt_idx_k")
        self.assertFalse(schedule.short_read)

    def test_restarted_collector_obeys_rolling_actual_sends_under_lock(self):
        from pipeline import data_service as api
        from tempfile import TemporaryDirectory
        self.assertEqual(api.RELAY_LIMIT, ACTIVE["collector_cap_per_minute"])
        with TemporaryDirectory() as tmp, patch.object(api,"_gate_path",return_value=Path(tmp)/"gate.json"), \
             patch.object(api,"_worker",return_value="relay_quotes"), \
             patch.object(api,"read_policy",return_value={"limit_60s":100}), \
             patch.object(api.time,"time",return_value=1000) as clock:
            for sec in (4,10,28,34,40,58):
                clock.return_value = 1000.3+sec
                batch = "rt_k" if sec in (4,34) else "rt_idx_k"
                event = api.reserve_request(batch,5,10)[3]
                self.assertIsNotNone(event)
                api.finish_request(batch,event,"ok",120)
            clock.return_value = 1063.8
            self.assertAlmostEqual(api.gate_state("rt_k",5)[1],.5)
            self.assertIsNone(api.reserve_request("rt_k",5,10)[3])
            self.assertEqual(api.request_usage()["starts_last_60s"],6)
            clock.return_value = 1064.301
            self.assertIsNotNone(api.reserve_request("rt_k",5,10)[3])
            self.assertEqual(api.request_usage()["starts_last_60s"],6)

    def test_allow_only_in_progress_final_window_to_cross_a_minute(self):
        schedule=QuoteSchedule(ACTIVE)
        self.assertIsNone(schedule.admit(at("09:30:00")))
        gate = lambda *_: (0,2.3,"shared_spacing")
        self.assertIsNone(schedule.admit(at("09:30:58"),shared_gate=gate))
        self.assertEqual(schedule.admit(at("09:31:00.300"),shared_gate=gate),"rt_idx_k")
        schedule.finish(at("09:31:00.450"))
        self.assertIsNone(schedule.admit(at("09:31:01.900")))
        self.assertIsNone(schedule.admit(at("11:29:58"),shared_gate=gate))
        self.assertIsNone(schedule.admit(at("11:30:00.5"),shared_gate=gate))
        self.assertIsNone(schedule.admit(at("13:00:00")))

    def test_new_short_reads_never_override_host_or_endpoint_holds(self):
        for host in (False, True):
            schedule=QuoteSchedule(ACTIVE)
            self.assertEqual(schedule.admit(at("10:32:10")),"rt_idx_k")
            schedule.finish(at("10:32:12"),retry_after=120,host=host)
            events=collect(schedule,at("10:32:13"),119)
            self.assertEqual([b for _,b in events],[] if host else ["rt_k"]*4)
        for gap in (10,15):
            slow = QuoteSchedule(ACTIVE)
            slow.gap = gap
            self.assertEqual([b for _,b in collect(slow,at("13:00:00"),60)], ["rt_k","rt_idx_k"])

    def test_slow_background_reader_cannot_take_a_quote_slot_or_bypass_the_gate(self):
        from tempfile import TemporaryDirectory
        from relay_common import relay_guard
        from pipeline import data_service
        import fcntl, os
        with TemporaryDirectory() as tmp:
            file=Path(tmp)/"gate.json"
            with patch.dict(os.environ,RADAR_SERVICE_GATE_FILE=str(file)), \
                    patch.object(data_service,"read_policy",return_value={"limit_60s":100}), \
                    patch.object(data_service.time,"time",return_value=1000) as clock, relay_guard():
                self.assertIsNotNone(data_service.reserve_request("news",6,15,primary=True)[3])
                with relay_guard(quotes=True):
                    with file.with_suffix(".quotes.lock").open("a") as other:
                        with self.assertRaises(BlockingIOError):
                            fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    self.assertEqual(data_service.reserve_request("rt_idx_k",5,10,primary=True)[2],"shared_spacing")
                    clock.return_value=1006
                    self.assertIsNotNone(data_service.reserve_request("rt_idx_k",5,10,primary=True)[3])
                    self.assertEqual(data_service.request_usage()["starts_last_60s"],2)

    def test_live_profile_keeps_rolling_cap_and_alignment_with_scheduler_jitter(self):
        now = start = at("09:30:00.001")
        schedule=QuoteSchedule(ACTIVE)
        events=[]
        while now < start+timedelta(minutes=60):
            batch = schedule.admit(now)
            if batch:
                events.append((now,batch))
                now += timedelta(seconds=4.42 if batch=="rt_k" else 1.27)
                schedule.finish(now)
            now += timedelta(seconds=schedule.poll_delay(now)+.002)
        self.assertEqual(Counter(b for _,b in events),{"rt_idx_k":240,"rt_k":120})
        self.assertTrue(all((b[0]-a[0]).total_seconds()>=60 for a,b in zip(events,events[6:])))

    def test_slower_recovery_keeps_both_batches_and_retries_unsent_stock_turn(self):
        schedule = QuoteSchedule(PROFILE)
        schedule.gap = 15
        start = at("09:30:00")
        self.assertEqual([batch for _, batch in collect(schedule, start, 45)], ["rt_idx_k", "rt_k", "rt_idx_k"])
        self.assertEqual(schedule.admit(start + timedelta(seconds=45)), "rt_k")
        schedule.finish(start + timedelta(seconds=45), deferred=True)
        self.assertIsNone(schedule.admit(start + timedelta(seconds=50)))
        self.assertEqual(schedule.admit(start + timedelta(seconds=60)), "rt_k")
        schedule.finish(start + timedelta(seconds=60))
        self.assertEqual(schedule.admit(start + timedelta(seconds=75)), "rt_idx_k")

    def test_active_profile_alternates_index_and_stock_batches_every_ten_seconds(self):
        schedule = QuoteSchedule(PROFILE)
        for opening, end in [("09:30:00", "11:29:55"), ("13:00:00", "14:59:55")]:
            events = collect(schedule, at(opening), 2*3600)
            self.assertEqual(Counter(batch for _, batch in events), {"rt_idx_k": 720, "rt_k": 720})
            self.assertEqual(events[:6], [(at(opening)+timedelta(seconds=5*i), batch)
                                         for i,batch in enumerate(["rt_idx_k","rt_k"]*3)])
            self.assertEqual(events[-1], (at(end),"rt_k"))
        for stamp in ("09:29:59","11:30:00","12:59:59","15:00:00","16:00:00"):
            self.assertIsNone(schedule.admit(at(stamp)))

    def test_legacy_six_second_profile_keeps_every_fifth_slot_for_stocks(self):
        config=dict(PROFILE,slot_seconds=6,min_gap_seconds=6,collector_cap_per_minute=10)
        config.pop("stock_every_slots")
        events=collect(QuoteSchedule(config),at("09:30:00"),60)
        self.assertEqual(Counter(batch for _,batch in events),{"rt_idx_k":8,"rt_k":2})
        self.assertEqual([stamp for stamp,batch in events if batch=="rt_k"],
                         [at("09:30:24"),at("09:30:54")])

    def test_blocked_starts_give_both_batches_turns_without_catchup(self):
        start = at("09:30:00")
        slow = collect(QuoteSchedule(PROFILE), start, 120, costs=[29.75])
        self.assertEqual(slow, [(start+timedelta(seconds=30*i), batch)
                               for i,batch in enumerate(["rt_idx_k","rt_k"]*2)])
        events = collect(QuoteSchedule(PROFILE), start, 180, costs=[10.5,1,18])
        self.assertTrue(all((b[0]-a[0]).total_seconds()>=5 for a,b in zip(events,events[1:])))
        self.assertTrue(all((events[i][0]-events[i-12][0]).total_seconds()>=60 for i in range(12,len(events))))
        self.assertTrue(any(batch=="rt_k" for _,batch in events))

    def test_host_429_suppresses_both_batches_until_open_and_does_not_burst(self):
        start = at("09:30:00")
        schedule = QuoteSchedule(PROFILE)
        self.assertEqual(schedule.admit(start),"rt_idx_k")
        schedule.finish(start,120,host=True)
        self.assertEqual(collect(schedule,start+timedelta(seconds=1),119),[])
        events = collect(schedule,start+timedelta(seconds=120),60)
        self.assertEqual(len(events),12)
        self.assertEqual(events[0][0],start+timedelta(seconds=120))
        self.assertEqual(Counter(batch for _,batch in events),{"rt_idx_k":6,"rt_k":6})

    def test_restarted_worker_honors_remaining_gate_without_extending_provider_deadline(self):
        now = at("09:30:00")
        schedule = QuoteSchedule(PROFILE)
        with patch("relay_quotes.gate_delay",return_value=(12,0)):
            restore_gate_cooldowns(schedule,now)
        self.assertEqual(collect(schedule,now,12),[])
        self.assertEqual(schedule.paused_until["rt_idx_k"],(now+timedelta(seconds=12)).timestamp())
        self.assertIsNone(schedule.admit(now+timedelta(seconds=12)))
        self.assertEqual(schedule.admit(now+timedelta(seconds=15)),"rt_k")

    def test_one_transport_hold_keeps_the_next_quote_slot_and_both_rolling_caps(self):
        # Replay the morning in which a timeout at :03 lasted five seconds
        # and the stock timeout at :10 lasted nine. No catch-up starts.
        schedule=QuoteSchedule(LEGACY)
        opening=at("10:43:00")
        first=opening+timedelta(seconds=3)
        self.assertEqual(schedule.admit(first),"rt_idx_k")
        with patch("relay_quotes.gate_delay",side_effect=lambda k: (18 if k=="rt_idx_k" else 0,0)):
            restore_gate_cooldowns(schedule,at("10:43:08"))
        schedule.finish(at("10:43:08"))
        self.assertEqual(schedule.admit(at("10:43:10")),"rt_k")
        with patch("relay_quotes.gate_delay",side_effect=lambda k: (18 if k=="rt_k" else 7,0)):
            restore_gate_cooldowns(schedule,at("10:43:19"))
        schedule.finish(at("10:43:19"))
        events=collect(schedule,at("10:43:19"),60)
        self.assertEqual([(t.strftime("%H:%M:%S"),k) for t,k in events],
                         [("10:43:35","rt_idx_k"),("10:43:42","rt_k"),
                          ("10:44:03","rt_idx_k"),("10:44:10","rt_k")])
        self.assertEqual(len(schedule.starts),4)

    def test_midday_endpoint_pause_does_not_stop_healthy_stocks_after_reopen(self):
        schedule = QuoteSchedule(PROFILE)
        before_lunch = at("11:29:48")
        # A long index cooldown set just before the break persists into the afternoon.
        self.assertEqual(schedule.admit(before_lunch),"rt_idx_k")
        schedule.finish(before_lunch,6000)
        self.assertIsNone(schedule.admit(at("12:59:59")))
        events=collect(schedule,at("13:00:00"),60)
        self.assertEqual([batch for _,batch in events],["rt_k"]*6)
        self.assertEqual(events[0][0],at("13:00:05"))
