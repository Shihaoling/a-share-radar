"""Deterministic quota windows. Nothing in these tests contacts the provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from pipeline import model_plan as plan
from pipeline.usage_meter import connect


REPORT="research_report_summary"
NOTICE="announcement_analysis"
CHAT="research_assistant_answer"


class ModelLanes(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.db=self.root/"metrics.sqlite3"
        self.start=int(datetime.fromisoformat("2026-12-19T20:00:00+08:00").timestamp())
        self.end=self.start+14400
        self.now=self.start+8045

    def sample(self,offset=0,left=40,weekly=None):
        now=self.now+offset
        plan.save(self.root,dict(checked_at=now,weekly=weekly,
                                 interval=dict(start=self.start,end=self.end,remaining=left)))

    def mark(self,stage,offset=0,due=True):
        plan.batch_work(stage,due,path=self.db,now=self.now+offset)

    def gate(self,stage,offset=0):
        return plan.delay(stage,path=self.db,now=self.now+offset,reserve=True)

    def view(self,offset=0):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA query_only=ON")
            return plan.plan_status(self.root,self.now+offset,db)

    def test_relaxed_gate_requires_live_work_and_is_visible_separately_from_normal_gate(self):
        self.sample()
        self.assertGreater(self.gate(REPORT),0)
        self.assertTrue(plan.paced_batch(path=self.db,now=self.now))
        self.mark(REPORT)
        status=self.view()
        self.assertEqual(status["limits"]["batch"]["reason"],"reserve")
        self.assertEqual(status["lanes"]["reports"],
                         dict(reason="ok",mode="reserved",queued=True,floor=35,last_at=None,eligible_at=None))
        self.assertEqual(status["lanes"]["announcements"]["reason"],"idle")
        self.assertEqual(self.gate(REPORT),0)
        self.mark(REPORT,1)
        self.assertEqual(self.view(1)["lanes"]["reports"]["reason"],"spacing")
        self.assertEqual(self.gate(CHAT,1),0)
        self.assertEqual(self.gate("news_digest",4),0)
        self.assertGreater(self.gate("archive_news_batch",5),0)
        self.sample(500)
        self.assertEqual(self.view(500)["lanes"]["reports"]["reason"],"idle")
        self.assertGreater(self.gate(REPORT,500),0)

    def test_report_and_disclosure_timers_get_bounded_turns_under_identical_pressure(self):
        admissions=[]
        for t in range(0,1261,60):
            self.sample(t)
            for stage,period in ((NOTICE,120),(REPORT,300)):
                if t%period==0:
                    self.mark(stage,t)
                    if not self.gate(stage,t):
                        admissions.append((t,stage))
        self.assertEqual(admissions,[(0,NOTICE),(600,REPORT),(1200,NOTICE)])

    def test_a_stalled_peer_cannot_hold_the_only_slot_forever(self):
        self.sample()
        self.mark(NOTICE)
        self.assertEqual(self.gate(NOTICE),0)
        self.sample(1200)
        self.mark(REPORT,1100)
        self.mark(NOTICE,1200)
        self.assertEqual(self.view(1200)["lanes"]["announcements"]["reason"],"peer")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIsNone(db.execute("SELECT max(first_yield) FROM model_batch_work").fetchone()[0])
        self.assertGreater(self.gate(NOTICE,1200),0)
        self.sample(1620)
        self.mark(REPORT,1500)
        self.mark(NOTICE,1620)
        self.assertEqual(self.gate(NOTICE,1620),0)

    def test_two_workers_contending_for_a_reserved_slot_cannot_both_take_it(self):
        self.sample()
        self.mark(REPORT)
        self.mark(NOTICE)
        start=Barrier(2)
        def request(stage):
            start.wait(timeout=4)
            return self.gate(stage)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(request,[NOTICE,REPORT]))
        self.assertEqual(results.count(0),1)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_slots").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='model_events'").fetchone())

    def test_inflight_batch_is_not_an_idle_queue_and_a_late_receipt_blocks_the_next_one(self):
        self.sample(left=100)
        self.mark(REPORT)
        self.assertEqual(self.gate(REPORT),0)
        with closing(connect(self.db)) as db:
            with db:
                db.execute("INSERT INTO model_events(started_at,scope) VALUES(?,?)",(self.now,REPORT))
            self.sample(120,left=100)
            self.mark(NOTICE,120)
            lane=self.view(130)["lanes"]["reports"]
            self.assertEqual((lane["reason"],lane["queued"],lane["in_flight"]),("pending",True,True))
            with db:
                db.execute("UPDATE model_events SET accepted=1,total_tokens=19977")
                db.execute("INSERT INTO model_results VALUES(1,156569,'accepted')")
            self.mark(REPORT,157)
            status=self.view(160)
            self.assertEqual((status["in_flight"],status["interval"]["remaining"]),(0,100))
            self.assertEqual(status["lanes"]["announcements"]["reason"],"pending")
            self.assertGreater(self.gate(NOTICE,160),0)
            self.assertEqual(self.gate(CHAT,160),0)
            self.sample(190,left=100)
            self.assertEqual(self.gate(NOTICE,190),0)
            self.mark(REPORT,191,False)
            self.assertEqual(self.view(191)["lanes"]["reports"]["reason"],"idle")

    def test_midnight_protects_live_work_but_never_charges_previous_window_completions(self):
        self.now=self.end-100
        self.sample(left=60)
        self.mark(REPORT)
        self.assertEqual(self.gate(REPORT),0)
        reset=self.end
        self.start,self.end=reset,reset+18000
        self.now=reset
        self.sample(5,left=100)
        self.mark(NOTICE,5)
        with closing(connect(self.db)) as db:
            with db:
                db.executemany("INSERT INTO model_events(started_at,scope) VALUES(?,?)",
                               [(reset-100,REPORT),(reset-300,REPORT)])
            view=self.view(5)
            self.assertEqual(view["in_flight"],1)
            self.assertEqual(view["lanes"]["reports"]["reason"],"pending")
            self.assertIsNone(view["lanes"]["reports"]["last_at"])
            self.assertGreater(self.gate(NOTICE,5),0)
            self.assertEqual(self.gate(CHAT,5),0)
            with db:
                db.execute("UPDATE model_events SET accepted=0,total_tokens=4100 WHERE id=1")
                db.execute("INSERT INTO model_results VALUES(1,102000,'truncated')")
            self.assertEqual(self.view(6)["lanes"]["announcements"]["reason"],"pending")
            with db:
                db.execute("UPDATE model_results SET duration_ms=99500")
            self.assertEqual(self.view(7)["lanes"]["announcements"]["reason"],"ok")
            self.assertEqual(self.gate(NOTICE,7),0)

    def test_snapshot_burst_uses_real_readings_and_each_lane_spacing_after_reset(self):
        self.now=self.start=self.end
        self.end=self.start+18000
        for t,left in ((5,100),(34,98),(65,96),(94,93)):
            self.sample(t,left=left)
        self.mark(REPORT,133)
        self.assertEqual(self.gate(REPORT,133),0)
        for t,left in ((184,93),(244,90),(274,90),(304,76),(330,76)):
            self.sample(t,left=left)
        self.mark(NOTICE,330)
        self.mark(REPORT,330)
        status=self.view(330)
        self.assertEqual(status["recent"]["drop"],24)
        reports=status["lanes"]["reports"]
        announcements=status["lanes"]["announcements"]
        self.assertEqual((reports["reason"],announcements["reason"]),("burst","burst"))
        self.assertEqual(reports["eligible_at"],self.start+133+plan.PACED_GAP)
        self.assertEqual(announcements["eligible_at"],self.start+875)
        for t in (420,510,600,690,780,874):
            self.sample(t,left=76)
            self.mark(NOTICE,t)
            self.mark(REPORT,t)
            self.assertGreater(self.gate(NOTICE,t),0)
        self.assertEqual(self.gate(CHAT,874),0)
        self.sample(875,left=76)
        self.assertEqual(self.gate(NOTICE,875),0)
        self.assertGreater(self.gate(REPORT,876),0)

    def test_late_empty_heartbeat_or_cancel_does_not_replace_a_newer_queue_observation(self):
        self.sample(left=90)
        self.mark(REPORT,5)
        self.mark(REPORT,4,False)
        self.assertTrue(self.view(5)["lanes"]["reports"]["queued"])
        self.assertEqual(self.gate(REPORT,6),0)
        self.mark(REPORT,7,False)
        self.assertTrue(plan.release_unsent_batch(REPORT,self.now+6,now=self.now+8))
        self.assertFalse(self.view(8)["lanes"]["reports"]["queued"])

    def test_sparse_poll_just_before_burst_expiry_requests_a_reading_but_not_a_completion(self):
        self.now=self.start=self.end
        self.end=self.start+18000
        for t in (274.9,304,394,484,574,664,754,844,874.64):
            self.sample(t,left=90 if t<300 else 76)
        now=self.now+904
        current=plan.read_plan(self.root,now)
        self.assertEqual(current["recent"]["drop"],14)
        with closing(connect(self.db)) as db:
            self.assertFalse(plan.active_poll(db,current,now))
            self.mark(NOTICE,800)
            self.assertFalse(plan.active_poll(db,current,self.now+874.8))
            self.assertTrue(plan.active_poll(db,current,now))
            self.assertGreater(self.gate(NOTICE,904),0)
            self.assertFalse(db.execute("SELECT 1 FROM model_events").fetchone())
            self.sample(905,left=76)
            updated=plan.read_plan(self.root,self.now+934)
            self.assertFalse(plan.active_poll(db,updated,self.now+934))
            self.assertEqual(self.gate(NOTICE,934),0)
            with db:
                db.execute("INSERT INTO model_events(started_at,scope) VALUES(?,?)",(self.now+934,NOTICE))
            self.assertTrue(plan.active_poll(db,updated,self.now+964))

    def test_unavailable_signal_is_reported_without_database_paths_or_error_text(self):
        self.sample()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE model_batch_work(private_column)")
        with self.assertLogs("pipeline.model_plan",level="WARNING") as logs:
            self.assertFalse(plan.batch_work(REPORT,True,path=self.db,now=self.now))
        joined=" ".join(logs.output)
        self.assertIn("OperationalError",joined)
        self.assertNotIn(str(self.root),joined)
        self.assertNotIn("private_column",joined)

    def test_unsent_cooldown_restores_prior_slot_only_to_the_owning_worker(self):
        self.sample(left=90)
        self.mark(REPORT)
        self.assertEqual(self.gate(REPORT),0)
        self.sample(170,left=90)
        self.mark(REPORT,170)
        self.assertEqual(self.gate(REPORT,170),0)
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertFalse(pool.submit(plan.release_unsent_batch,REPORT,self.now+170,now=self.now+171).result())
        self.assertFalse(plan.release_unsent_batch(NOTICE,self.now+170,now=self.now+171))
        self.assertTrue(plan.release_unsent_batch(REPORT,self.now+170,now=self.now+171))
        lane=self.view(172)["lanes"]["reports"]
        self.assertEqual((lane["last_at"],lane["queued"],lane["reason"]),(self.now,True,"ok"))
        self.assertFalse(plan.release_unsent_batch(REPORT,self.now+170,now=self.now+173))

    def test_release_never_overwrites_a_newer_slot_or_a_started_call(self):
        self.sample(left=90)
        self.assertEqual(self.gate(REPORT),0)
        with closing(connect(self.db)) as db,db:
            db.execute("UPDATE model_slots SET started=? WHERE scope=?",(self.now+1,REPORT))
        self.assertFalse(plan.release_unsent_batch(REPORT,self.now,now=self.now+2))
        self.assertEqual(self.view(2)["lanes"]["reports"]["last_at"],self.now+1)
        self.sample(160,left=90)
        self.assertEqual(self.gate(REPORT,160),0)
        with closing(connect(self.db)) as db,db:
            db.execute("INSERT INTO model_events(started_at,scope) VALUES(?,?)",(self.now+161,REPORT))
        self.assertFalse(plan.release_unsent_batch(REPORT,self.now+160,now=self.now+162))
        self.assertEqual(self.view(162)["lanes"]["reports"]["last_at"],self.now+160)

    def test_in_flight_and_not_yet_metered_completion_hold_the_budget_until_next_receipt(self):
        self.sample()
        self.mark(REPORT)
        with closing(connect(self.db)) as db:
            with db:
                db.execute("INSERT INTO model_events(started_at,scope) VALUES(?,?)",
                           (self.now-5,"news_digest"))
            self.assertEqual(self.view()["lanes"]["reports"]["reason"],"pending")
            self.assertGreater(self.gate(REPORT),0)
            self.assertEqual(self.gate(CHAT),0)
            with db:
                db.execute("UPDATE model_events SET accepted=1,output_tokens=650")
                db.execute("INSERT INTO model_results VALUES(1,6000,'ok')")
            status=self.view(2)
            self.assertEqual(status["in_flight"],0)
            self.assertEqual(status["interval"]["remaining"],40)
            self.assertGreater(self.gate(REPORT,2),0)
            self.sample(50)
            self.assertEqual(self.gate(REPORT,50),0)

    def test_fast_drop_and_midwindow_recharge_never_turn_one_result_into_two(self):
        self.sample(-30,left=46)
        self.sample()
        self.mark(REPORT)
        self.assertEqual(self.view()["lanes"]["reports"]["reason"],"burst")
        self.assertGreater(self.gate(REPORT),0)
        self.assertEqual(self.gate(CHAT),0)
        self.sample(40,left=44)
        self.assertEqual(self.view(40)["recent"]["drop"],0)
        self.assertEqual(self.gate(REPORT,40),0)
        self.sample(60,left=100)
        self.mark(REPORT,60)
        self.assertGreater(self.gate(REPORT,60),0)
        self.assertEqual(self.view(60)["sampling"]["increases"],2)

    def test_weekly_limit_and_interactive_headroom_are_real_constraints(self):
        week=dict(start=self.now+100-7*86400,end=self.now+100,remaining=22)
        self.sample(weekly=week)
        self.mark(REPORT)
        self.assertGreater(self.gate(REPORT),0)
        self.assertGreater(self.gate("news_digest"),0)
        self.assertEqual(self.gate(CHAT),0)
        self.assertFalse(self.view(100)["fresh"])
        self.assertGreater(self.gate("news_digest",100),0)
        self.sample(110)
        self.assertEqual(self.gate(REPORT,110),0)

    def test_midnight_clears_previous_window_and_stale_markers_without_reusing_a_zero(self):
        self.now=self.end-30
        self.sample(left=0)
        self.mark(REPORT)
        self.assertGreater(self.gate(CHAT),0)
        self.assertGreater(self.gate(REPORT,30),0)
        self.assertEqual(self.gate(CHAT,30),0)
        self.start,self.end=self.end,self.end+18000
        self.sample(35,left=60)
        self.assertEqual(self.view(35)["lanes"]["reports"]["reason"],"idle")
        self.assertGreater(self.gate(REPORT,35),0)
        self.mark(REPORT,35)
        self.assertEqual(self.gate(REPORT,35),0)
        self.assertEqual(self.view(186)["lanes"]["reports"]["reason"],"unknown")
        self.assertGreater(self.gate(NOTICE,186),0)
        self.assertEqual(self.gate(CHAT,186),0)

    def test_bad_provider_weekly_window_is_never_treated_as_unlimited(self):
        row=dict(model_name="general",start_time=self.start*1000,end_time=self.end*1000,
                 current_interval_status=1,current_interval_remaining_percent=90,
                 current_weekly_status=1,current_weekly_remaining_percent=4,
                 weekly_start_time=self.start*1000,weekly_end_time=self.end*1000)
        packet=dict(base_resp=dict(status_code=0),model_remains=[row])
        with self.assertRaisesRegex(ValueError,"window"):
            plan.decode(packet,self.now)
        row["current_weekly_status"]=3
        self.assertIsNone(plan.decode(packet,self.now)["weekly"])
        for bad in (True,2,"string",{}):
            with self.assertRaisesRegex(ValueError,"response"):
                plan.decode(dict(packet,model_remains=bad),self.now)

    def test_missing_sample_after_first_use_does_not_disable_the_meter(self):
        self.assertEqual(self.gate(REPORT),0)  # unconfigured, local installation
        self.sample()
        self.mark(REPORT)
        (self.root/plan.CACHE).unlink()
        self.assertGreater(self.gate(REPORT),0)
        self.assertGreater(self.gate("news_digest"),0)
        self.assertEqual(self.gate(CHAT),0)
        self.assertEqual(self.view()["lanes"]["reports"]["reason"],"unknown")
        self.sample(60)
        self.assertEqual(self.gate(REPORT,60),0)


if __name__=="__main__":
    unittest.main()
