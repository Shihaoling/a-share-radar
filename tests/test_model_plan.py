from tempfile import TemporaryDirectory
from contextlib import closing
from unittest.mock import patch
from pathlib import Path
import json, os, sqlite3, unittest
from pipeline import model_plan as plan, minimax_news as m


def response(now, remaining=64):
    return dict(base_resp=dict(status_code=0),secret="private",
       model_remains=[dict(model_name="video",current_interval_remaining_percent=100),
          dict(model_name="general",current_interval_remaining_percent=remaining,current_interval_status=1,
           current_interval_usage_count=0,current_interval_total_count=0,start_time=(now-15000)*1000,
           end_time=(now+3000)*1000,current_weekly_status=3,current_weekly_remaining_percent=100)])


class ModelPlan(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=self.root/"metrics.sqlite3"
        self.now=1797142302

    def test_sampler_wakes_a_held_event_at_reset_only_with_a_fresh_open_window(self):
        after=self.now+90
        pending=self.root/plan.DIGEST_WAIT
        closed=dict(fresh=True,interval=dict(start=self.now-17700,end=self.now+300,remaining=0))
        opened=dict(fresh=True,interval=dict(start=self.now+300,end=self.now+18300,remaining=100))
        self.assertFalse(plan.wake_digest(self.root,opened,self.now+302))
        plan.atomic_json(pending,{"after":after,"until":self.now+3600})
        self.assertFalse(plan.wake_digest(self.root,closed,self.now+92))
        self.assertFalse(plan.wake_digest(self.root,{**closed,"fresh":False},self.now+301))
        self.assertTrue(plan.wake_digest(self.root,opened,self.now+308))
        self.assertFalse(plan.wake_digest(self.root,opened,self.now+310))
        (self.root/plan.DIGEST_READY).unlink()
        for marker in (None,{"after":"1"},{"after":after,"until":self.now+240}):
            plan.atomic_json(pending,marker)
            self.assertFalse(plan.wake_digest(self.root,opened,self.now+308))

    def test_only_active_general_window_is_counted(self):
        row=plan.decode(response(self.now), self.now)
        self.assertEqual(row["interval"]["used"],36)
        self.assertEqual(row["interval"]["remaining"],64)
        self.assertIsNone(row["weekly"])
        plan.save(self.root,row)
        self.assertNotIn("private",(self.root/plan.CACHE).read_text())
        s=plan.plan_status(self.root,self.now+15)
        self.assertTrue(s["available"]["batch"])
        self.assertTrue(s["available"]["archive"])

    def test_reject_malformed_fields_and_expired_samples(self):
        for bad in (-1,101,"100",True,None):
            with self.assertRaises(ValueError):plan.decode(response(self.now,bad),self.now)
        with self.assertRaises(ValueError):plan.decode(response(self.now),self.now+3000)
        packet=response(self.now)
        packet["model_remains"][1]["current_interval_status"]=3
        with self.assertRaises(ValueError):plan.decode(packet,self.now)
        for value in ["{}",'{"checked_at":1,"interval":null}',"no"]:
            (self.root/plan.CACHE).write_text(value)
            self.assertIsNone(plan.read_plan(self.root,self.now))

    def test_protect_front_and_delay_large_jobs_according_to_time(self):
        row=plan.decode(response(self.now,40),self.now)
        self.assertTrue(plan.allowance({**row,"fresh":True},self.now)["batch"])
        row["interval"].update(start=self.now-50,end=self.now+17950)
        flags=plan.allowance({**row,"fresh":True},self.now)
        self.assertTrue(flags["chat"] and flags["digest"])
        self.assertFalse(flags["batch"] or flags["archive"] or flags["stream"])
        row["interval"]["remaining"]=6
        self.assertFalse(plan.allowance({**row,"fresh":True},self.now)["digest"])

    def test_close_brief_is_a_daily_digest_and_keeps_every_other_budget_gate(self):
        state=plan.decode(response(self.now,18),self.now)
        state["interval"].update(start=self.now-17200,end=self.now+800)
        plan.save(self.root,state)
        self.assertEqual(plan.tier("trend_brief"),"digest")
        def gate(scope,dt=0):
            return plan.delay(scope,path=self.db,now=self.now+dt,reserve=True)
        self.assertGreater(gate("news_analysis"),0)
        self.assertEqual(gate("trend_brief"),0)
        self.assertGreater(gate("trend_brief",4),0)
        self.assertGreater(gate("market_reading",9),0)
        self.assertEqual(gate("research_assistant_answer",9),0)
        self.assertGreater(gate("trend_brief",151),0)
        state["interval"]["remaining"]=0
        plan.save(self.root,dict(state,checked_at=self.now+160))
        self.assertGreater(gate("trend_brief",160),0)

    def test_slots_protect_other_jobs_and_do_not_create_false_billings(self):
        plan.save(self.root,plan.decode(response(self.now,90),self.now))
        def gate(k,t):return plan.delay(k,path=self.db,now=self.now+t,reserve=True)
        self.assertEqual(gate("research_report_summary",0),0)
        self.assertGreater(gate("announcement_analysis",2),0)
        self.assertEqual(gate("news_digest",4),0)
        self.assertEqual(gate("research_assistant_answer",2),0)
        self.assertEqual(gate("announcement_analysis",80),0)
        self.assertGreater(gate("research_report_summary",81),0)
        self.assertGreater(gate("training_labels",500),0)
        self.assertGreater(gate("news_digest",500),0)  # stale balance cannot fund an automated task
        plan.save(self.root,plan.decode(response(self.now+500,90),self.now+500))
        self.assertEqual(gate("news_digest",500),0)

    def test_short_group_can_run_once_while_single_articles_are_reserved(self):
        start=self.now
        state=plan.decode(response(start,36),start)
        state["interval"].update(start=start-9600,end=start+8400)
        def gate(scope,dt=0):
            plan.save(self.root,dict(state,checked_at=start+dt))
            return plan.delay(scope,path=self.db,now=start+dt,reserve=True)
        self.assertGreater(gate("news_analysis"),0)
        self.assertGreater(gate("archive_news_batch"),0)
        self.assertEqual(gate("news_batch"),0)
        self.assertGreater(gate("news_batch",50),0)
        with closing(sqlite3.connect(self.db)) as db:
            row=plan.plan_status(self.root,start+50,db)["limits"]["briefs"]
            self.assertEqual(row["reason"],"spacing")
            self.assertEqual(row["eligible_at"],start+900)
        self.assertEqual(gate("research_assistant_answer",51),0)
        self.assertEqual(gate("news_digest",58),0)
        self.assertGreater(gate("news_batch",899),0)
        self.assertEqual(gate("news_batch",900),0)
        self.assertGreater(plan.delay("news_batch",path=self.db,now=start+1100),0)
        self.assertFalse(plan.allowance(dict(state,fresh=True,recent={"drop":6}),start)["briefs"])
        self.assertFalse(plan.allowance(dict(state,fresh=True,weekly={"remaining":18}),start)["briefs"])

    def test_due_reports_get_next_batch_even_if_announcement_timer_runs_first(self):
        start=self.now
        packet=plan.decode(response(start,83),start)
        def gate(scope,t):
            plan.save(self.root,dict(packet,checked_at=start+t))
            plan.batch_work(scope,True,path=self.db,now=start+t)
            return plan.delay(scope,path=self.db,now=start+t,reserve=True)
        a,r="announcement_analysis","research_report_summary"
        self.assertEqual(gate(a,0),0)
        self.assertGreater(gate(r,1),0)
        self.assertGreater(gate(a,165),0)
        self.assertEqual(gate(r,210),0)
        self.assertGreater(gate(a,211),0)
        self.assertGreater(gate(r,396),0)
        self.assertEqual(gate(a,411),0)
        self.assertEqual(gate(a,581),0)
        self.assertGreater(gate(r,600),0)
        self.assertGreater(gate(a,750),0)
        plan.batch_work(r,True,path=self.db,now=start+980)
        self.assertEqual(gate(a,1200),0)
        plan.batch_work(r,False,path=self.db,now=start+1210)
        self.assertEqual(gate(a,1410),0)

    def test_pending_reservations_never_change_the_official_percentage(self):
        from pipeline.usage_meter import connect
        from contextlib import closing
        plan.save(self.root,plan.decode(response(self.now,32),self.now))
        with closing(connect(self.db)) as db,db:
            db.execute("INSERT INTO model_events(started_at,scope) VALUES(?,?)",
                       (self.now-10,"market_weekend_brief"))
            state=plan.plan_status(self.root,self.now,db)
            self.assertEqual((state["in_flight"],state["interval"]["remaining"]),(1,32))
            self.assertTrue(state["available"]["chat"])
            self.assertFalse(state["available"]["batch"])
            self.assertFalse(state["available"]["digest"])
        self.assertGreater(plan.delay("news_digest",path=self.db,now=self.now),0)
        self.assertEqual(plan.delay("research_assistant_answer",path=self.db,now=self.now),0)

    def test_zero_blocks_calls_but_not_past_expiry(self):
        depleted=response(self.now,0)
        depleted["model_remains"][1]["current_interval_status"]=2
        plan.save(self.root,plan.decode(depleted,self.now))
        depleted["model_remains"][1]["current_interval_remaining_percent"]=30
        with self.assertRaises(ValueError):
            plan.decode(depleted,self.now)
        with patch.dict(os.environ,{"RADAR_REQUEST_USAGE_DB":str(self.db)}),patch.object(m,"_infer_article") as model, \
                patch.object(plan.time,"time",return_value=self.now):
            with self.assertRaises(m.ModelFailure) as err:
                m.infer_article({},{},"not-a-key",stage="research_assistant_answer")
            self.assertEqual(err.exception.code,plan.DEFERRED)
            model.assert_not_called()
            self.assertFalse(self.db.exists())
        self.assertEqual(plan.delay("research_assistant_answer",path=self.db,now=self.now+3000),0)
        self.assertFalse(plan.plan_status(self.root,self.now+3001)["fresh"])

    def test_burst_limit_uses_only_contiguous_same_window_receipts(self):
        start=plan.decode(response(self.now,100), self.now)
        def save(at,left):
            plan.save(self.root,dict(start,checked_at=self.now+at,interval=dict(start["interval"],remaining=left)))
            return plan.plan_status(self.root,self.now+at)
        save(0,100)
        self.assertTrue(save(30,95)["available"]["archive"])
        recent=save(60,90)
        self.assertEqual(recent["recent"],dict(seconds=60,drop=10))
        self.assertNotIn("trail",recent)
        self.assertFalse(recent["available"]["batch"])
        self.assertTrue(recent["available"]["digest"])
        high=save(90,82)
        self.assertFalse(high["available"]["digest"])
        self.assertTrue(high["available"]["chat"])
        self.assertGreater(plan.delay("news_digest",path=self.db,now=self.now+90),0)
        self.assertTrue(save(120,100)["available"]["archive"])
        self.assertEqual(save(210,89)["recent"],dict(seconds=90,drop=11))
        self.assertEqual(save(370,88)["recent"],dict(seconds=0,drop=0))
        new=plan.decode(response(self.now+18000,78),self.now+18000)
        plan.save(self.root,new)
        self.assertEqual(plan.plan_status(self.root,self.now+18000)["recent"]["drop"],0)

    def test_expired_burst_does_not_charge_later_work(self):
        original=plan.decode(response(self.now,100),self.now)
        plan.save(self.root,original)
        for i in range(1,13):
            packet=dict(original,checked_at=self.now+60*i,interval=dict(original["interval"],remaining=81))
            plan.save(self.root,packet)
            status=plan.plan_status(self.root,self.now+60*i)
            self.assertLessEqual(status["recent"]["seconds"],600)
            self.assertEqual(status["available"]["digest"],i>=11)
        self.assertEqual(status["recent"]["drop"],0)

    def test_low_headroom_changes_auto_only(self):
        from pipeline.minimax_prompts import request_settings,ANSWER_STAGE,PLAN_STAGE,REVIEW_STAGE
        plan.save(self.root,plan.decode(response(self.now,25),self.now))
        with patch.dict(os.environ,{"RADAR_REQUEST_USAGE_DB":str(self.db)}),patch.object(plan.time,"time",return_value=self.now):
            self.assertEqual(request_settings(ANSWER_STAGE,"msg")[1],"medium")
            self.assertEqual(request_settings(PLAN_STAGE,"msg")[1],"low")
            self.assertEqual(request_settings(ANSWER_STAGE,"msg",answer_effort="xhigh")[1],"xhigh")
            self.assertEqual(request_settings(REVIEW_STAGE,"msg")[1],"medium")
            self.assertEqual(request_settings("news_analysis","msg")[1],"low")
            self.assertEqual(request_settings("research_report_summary","msg")[1],"low")

    def test_window_history_tracks_only_valid_receipts_and_accounts_for_gaps(self):
        initial=plan.decode(response(self.now,63),self.now)
        for delta,remaining in [(0,63),(85,13),(155,83),(356,26)]:
            plan.save(self.root,dict(initial,checked_at=self.now+delta,
                      interval=dict(initial["interval"],remaining=remaining)))
        plan.save(self.root,initial)  # older valid out-of-order sample
        view=plan.plan_status(self.root,self.now+360)
        self.assertEqual(view["interval"]["remaining"],26)
        self.assertEqual(view["sampling"]["gaps"],2)  # initial gap and a broken sequence
        next_time=self.now+18000
        plan.save(self.root,plan.decode(response(next_time,100),next_time))
        closed,=plan.plan_status(self.root,next_time)["closed_windows"]
        self.assertEqual((closed["initial"],closed["minimum"],closed["remaining"]),(63,13,26))
        self.assertEqual((closed["increases"],closed["samples"],closed["gaps"]),(1,4,3))
        self.assertEqual(closed["longest_gap"],15000)
        self.assertEqual(plan.plan_status(self.root,next_time)["curve"],[[next_time,0]])
        data=plan.closed_windows({"closed_windows":[dict(closed,secret="x"),closed,
             dict(closed,minimum=-10),{"secret":"y"}]},next_time)
        self.assertEqual(data,[closed])
        for idx in range(2,13):
            t=self.now+18000*idx
            plan.save(self.root,plan.decode(response(t,50),t))
        view=plan.plan_status(self.root,t)
        self.assertEqual(len(view["closed_windows"]),8)
        self.assertEqual(view["closed_windows"][-1]["end"],view["interval"]["start"])
        self.assertTrue(view["available"]["chat"])

    def test_rapid_consumption_at_start_only_changes_automatic_choices(self):
        from pipeline import minimax_prompts as prompts
        start=self.now-600
        packet=plan.decode(response(self.now,84),self.now)
        packet["interval"].update(start=start,end=start+18000)
        plan.save(self.root,packet)
        self.assertEqual(plan.plan_status(self.root,self.now)["pace"],"fast")
        with patch.dict(os.environ,{"RADAR_REQUEST_USAGE_DB":str(self.db),
                                    "RADAR_MINIMAX_PROMPTS_FILE":str(self.root/"auto.json")}), \
                patch.object(plan.time,"time",return_value=self.now):
            for scope in ("news_digest","announcement_digest","research_report_summary","market_weekend_brief",prompts.PLAN_STAGE):
                self.assertEqual(prompts.request_settings(scope,"msg")[1],"low")
            for scope in ("market_reading",prompts.ANSWER_STAGE,prompts.REVIEW_STAGE):
                self.assertEqual(prompts.request_settings(scope,"msg")[1],prompts.DEFAULT_EFFORT[scope])
            with patch.object(prompts,"read_settings",return_value={"news_digest":{"reasoning_effort":"high"}}):
                self.assertEqual(prompts.request_settings("news_digest","msg")[1],"high")
        self.assertEqual(plan.plan_status(self.root,self.now+160)["pace"],"unknown")
        after=dict(packet,checked_at=self.now+1500)
        plan.save(self.root,after)
        self.assertEqual(plan.plan_status(self.root,self.now+1500)["pace"],"normal")
        with patch.dict(os.environ,{"RADAR_REQUEST_USAGE_DB":str(self.db)}), \
                patch.object(plan.time,"time",return_value=self.now+1500):
            self.assertEqual(prompts.request_settings("research_report_summary","msg")[1],"low")
            self.assertEqual(prompts.request_settings("news_digest","msg")[1],"medium")
            self.assertEqual(prompts.request_settings("news_digest","msg",routine_digest=True)[1],"low")
            self.assertEqual(prompts.request_settings("market_reading","msg",routine_digest=True)[1],"medium")
            with patch.object(prompts,"read_settings",return_value={"news_digest":{"reasoning_effort":"xhigh"}}):
                self.assertEqual(prompts.request_settings("news_digest","msg",routine_digest=True)[1],"xhigh")
            for effort in ("medium","high","xhigh","max"):
                with patch.object(prompts,"read_settings",return_value={"research_report_summary":{"reasoning_effort":effort}}):
                    self.assertEqual(prompts.request_settings("research_report_summary","msg")[1],effort)

    def test_irregular_observations_are_distinct_from_missing_or_expired_quota(self):
        initial=plan.decode(response(self.now,100),self.now)
        initial["interval"].update(start=self.now,end=self.now+18000)
        for seconds in (0,30,121.64,150):
            plan.save(self.root,dict(initial,checked_at=self.now+seconds))
        status=plan.plan_status(self.root,self.now+151)
        sample=status["sampling"]
        self.assertTrue(status["fresh"])
        self.assertEqual((sample["samples"],sample["late_intervals"],sample["max_interval"]),(4,1,91.64))
        self.assertEqual((sample["gaps"],sample["longest_gap"]),(0,0))
        next_at=self.now+18000
        new=dict(initial,checked_at=next_at,interval=dict(start=next_at,end=next_at+18000,remaining=100))
        plan.save(self.root,new)
        status=plan.plan_status(self.root,next_at)
        self.assertIsNone(status["sampling"]["max_interval"])
        closed,=status["closed_windows"]
        self.assertEqual((closed["late_intervals"],closed["max_interval"]),(1,91.64))
        legacy={k:v for k,v in closed.items() if k not in ("late_intervals","max_interval")}
        self.assertEqual(plan.closed_windows({"closed_windows":[legacy]},next_at),[legacy])

    def test_weekly_ceilings_and_preserved_explicit_settings(self):
        from pipeline import minimax_prompts as prompts
        packet=plan.decode(response(self.now,24),self.now)
        plan.save(self.root,packet)
        with patch.dict(os.environ,{"RADAR_REQUEST_USAGE_DB":str(self.db),
                                    "RADAR_MINIMAX_PROMPTS_FILE":str(self.root/"empty.json")}), \
             patch.object(plan.time,"time",return_value=self.now):
            for scope in ("market_reading","market_weekend_brief","news_digest"):
                self.assertEqual(prompts.request_settings(scope,"msg")[1],"low")
            self.assertEqual(prompts.request_settings(prompts.ANSWER_STAGE,"msg")[1],"medium")
            self.assertEqual(prompts.request_settings(prompts.REVIEW_STAGE,"msg")[1],"medium")
            with patch.object(prompts,"read_settings",return_value={"market_weekend_brief":{"reasoning_effort":"xhigh"}}):
                self.assertEqual(prompts.request_settings("market_weekend_brief","msg")[1],"xhigh")
        for level,cap in (("low",6144),("medium",12288),("xhigh",16384)):
            self.assertEqual(m.output_ceiling("market_weekend_brief",level,16384),cap)
            self.assertEqual(m.output_ceiling("market_weekend_brief",level,3000),3000)
            self.assertEqual(m.output_ceiling("market_weekend_brief",level,16384,weekly_retry=True),
                             8192 if level=="low" else cap)
            self.assertEqual(m.output_ceiling("market_weekend_brief",level,3000,weekly_retry=True),3000)
        self.assertEqual(m.output_ceiling("market_reading","low",24576,weekly_retry=True),8192)
        self.assertEqual(m.output_ceiling("news_digest","low",12288,weekly_retry=True),12288)
        self.assertEqual(m.output_ceiling("market_reading","low",24576),8192)
        self.assertEqual(m.output_ceiling("market_reading","medium",24576),24576)

    def test_usage_curve_preserves_gaps_and_topup_but_never_mixes_windows(self):
        original=plan.decode(response(self.now,96),self.now)
        def take(delta,remaining):
            sample=dict(original,checked_at=self.now+delta,interval=dict(original["interval"],remaining=remaining))
            plan.save(self.root,sample)
            return plan.plan_status(self.root,self.now+delta)
        take(0,96);take(30,80);take(60,100);take(100,88)
        current=take(500,83)
        self.assertEqual(current["recent"]["drop"],0)
        self.assertEqual([p[1] for p in current["curve"]],[4,20,0,12,17])
        self.assertNotIn("history",current)
        self.assertNotIn("trail",current)
        newer=self.now+18000
        plan.save(self.root,plan.decode(response(newer,98),newer))
        self.assertEqual(plan.plan_status(self.root,newer)["curve"],[[newer,2]])

    def test_release_timestamp_matches_gate_and_never_predicts_an_execution(self):
        now=self.now
        p=plan.decode(response(now,78),now)
        p["interval"].update(start=now,end=now+18000)
        plan.save(self.root,p)
        state=plan.plan_status(self.root,now)
        row=state["limits"]["batch"]
        self.assertEqual(row["reason"],"reserve")
        self.assertEqual(row["floor"],86)
        self.assertFalse(plan.allowance(state,row["eligible_at"]-1)["batch"])
        self.assertTrue(plan.allowance(state,row["eligible_at"])["batch"])
        self.assertIsNone(state["limits"]["chat"]["eligible_at"])
        self.assertEqual(plan.scheduling(state,now,committed=7)["stream"]["reason"],"pending")
        self.assertEqual(plan.scheduling(dict(state,recent={"drop":16}),now)["digest"]["reason"],"burst")
        self.assertEqual(plan.plan_status(self.root,now+200)["limits"],{})

    def test_active_weekly_limit_and_invalid_redirect(self):
        packet=response(self.now)
        packet["model_remains"][1].update(current_weekly_status=1,weekly_start_time=(self.now-604700)*1000,
            weekly_end_time=(self.now+100)*1000,current_weekly_remaining_percent=5)
        row=plan.decode(packet,self.now)
        self.assertFalse(plan.allowance({**row,"fresh":True},self.now)["batch"])
        self.assertEqual(row["weekly"]["remaining"],5)
        self.assertIsNone(plan.FixedOrigin().redirect_request(None))

    def test_evening_window_and_midnight_rollover(self):
        start=1797336000  # 2026-12-15 20:00 Beijing
        end=start+14400
        packet=response(start,78)
        row=packet["model_remains"][1]
        row.update(start_time=start*1000,end_time=end*1000)
        plan.save(self.root,plan.decode(packet,start))
        s=plan.plan_status(self.root,start)
        self.assertTrue(s["fresh"])
        self.assertEqual(s["interval"]["end"],end)
        self.assertEqual(s["limits"]["batch"]["floor"],86)
        eligible=s["limits"]["batch"]["eligible_at"]
        self.assertEqual(eligible,end-14400*59//68)
        self.assertTrue(plan.allowance(s,eligible)["batch"])
        self.assertFalse(plan.allowance(s,eligible-1)["batch"])
        row.update(current_interval_status=2,current_interval_remaining_percent=0)
        plan.save(self.root,plan.decode(packet,end-200))
        for stage in ("research_assistant_answer","news_digest","market_themes","research_report_summary"):
            self.assertGreater(plan.delay(stage,path=self.db,now=end-190),0)
            self.assertGreater(plan.delay(stage,path=self.db,now=end-1),0)
        self.assertFalse(plan.plan_status(self.root,end)["fresh"])
        self.assertEqual(plan.delay("research_assistant_answer",path=self.db,now=end),0)
        self.assertGreater(plan.delay("market_themes",path=self.db,now=end),0)
        plan.save(self.root,plan.decode(response(end+15000,100),end))
        self.assertEqual(plan.plan_status(self.root,end)["curve"],[[end,0]])
        for minutes in (-60,1,42,120):
            row.update(start_time=(start+minutes*60)*1000,end_time=(end+minutes*60)*1000)
            with self.assertRaises(ValueError):
                plan.decode(packet,start+7800)

    def test_failure_is_redacted_and_background_waits_for_recovery(self):
        (self.root/"minimax-key").write_text("fixture")
        with patch.dict(os.environ,{"CREDENTIALS_DIRECTORY":str(self.root)}), \
             patch.object(plan,"db_path",return_value=self.db),patch.object(plan.time,"time",return_value=self.now):
            with patch.object(plan,"fetch",side_effect=[ValueError("private content"),ValueError("window")]):
                plan.main()
                self.assertNotIn("private",(self.root/plan.POLL).read_text())
                self.assertEqual(plan.plan_status(self.root,self.now)["poll_error"]["reason"],"response")
                plan.main()
            s=plan.plan_status(self.root,self.now)
            self.assertFalse(s["fresh"])
            self.assertEqual(s["poll_error"],{"at":self.now,"failures":2,"reason":"window"})
            self.assertGreater(plan.delay("news_digest"),0)
            self.assertGreater(plan.delay("market_themes"),0)
            self.assertEqual(plan.delay("research_assistant_answer"),0)
            with patch.object(plan,"fetch",return_value=plan.decode(response(self.now,99),self.now)):
                plan.main()
            self.assertNotIn("poll_error",plan.plan_status(self.root,self.now))
            self.assertEqual(plan.delay("news_digest"),0)
            self.assertGreater(plan.delay("news_digest",now=self.now+151),0)
