"""Local-only observation of the shared relay and actual MiniMax request boundary."""
from contextlib import closing, nullcontext
from datetime import datetime
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from pipeline import minimax_news as model
from pipeline.usage_meter import counts,connect,model_start,model_finish
DEPLOY = Path(__file__).resolve().parents[1]/"deploy/tencent-preview"
with patch.object(sys,"path",[str(DEPLOY),*sys.path]):
    import request_usage as usage



class PublicationTimingTests(unittest.TestCase):
    def test_public_progress_reacts_to_new_receipts_but_skips_stable_ticks(self):
        import collection_coverage
        at=datetime(2027,1,1,1,25,tzinfo=usage.SHANGHAI).timestamp()
        with TemporaryDirectory() as tmp, patch.object(collection_coverage,"publish") as emit:
            root=Path(tmp)
            mark=usage.update_coverage(root,at)
            self.assertEqual(emit.call_count,1)
            for dt in (1,12,40,59):
                self.assertEqual(usage.update_coverage(root,at+dt,mark),mark)
            self.assertEqual(emit.call_count,1)
            folder=root/"asset-research"/"minute-books"
            folder.mkdir(parents=True)
            path=folder/"catchup.json"
            usage.write_snapshot(path,dict(version=1))
            mark=usage.update_coverage(root,at+59,mark)
            self.assertEqual(emit.call_count,2)
            usage.write_snapshot(path,dict(version=1,batches=[[1,5]]))
            mark=usage.update_coverage(root,at+60,mark)
            self.assertEqual(emit.call_count,3)
            self.assertEqual(usage.update_coverage(root,at+80,mark),mark)
            mark=usage.update_coverage(root,at+120,mark)
            usage.update_coverage(root,at-2,mark)
            self.assertEqual(emit.call_count,5)

    def test_restart_in_any_phase_lands_between_collector_and_first_reader(self):
        # 100 possible restart phases; exercise real epoch precision and
        # different amounts of work without changing the number of passes.
        for i in range(100):
            now = 1_800_000_000.0 + i / 10
            for elapsed in (.2, 3.6, .5, 1.0, .05, .13):
                gap = elapsed + usage.projection_delay(now, elapsed)
                self.assertGreaterEqual(gap, 8.999)
                self.assertLessEqual(gap, 11.001)
                now += gap
            self.assertTrue(6.399 <= now % 10 <= 6.801)
            passes = []
            for j in range(60):
                elapsed = (j % 9) * .7
                passes.append(now % 60)
                now += elapsed + usage.projection_delay(now, elapsed)
            scheduled = [s for s in passes if 30 <= s < 40]
            self.assertEqual(len(scheduled), 10)
            self.assertTrue(all(36.39 < s < 36.81 for s in scheduled))

    def test_slow_cycle_or_clock_jump_never_spins_or_sleeps_for_a_minute(self):
        for wall in (1_800_000_000., 1_799_999_996.6, 1_800_010_003.7):
            for elapsed in (9.8, 10, 30, 170):
                self.assertEqual(usage.projection_delay(wall, elapsed), 2.)
            self.assertTrue(9 <= usage.projection_delay(wall, 0) <= 11)
        for wall in (6.5, 16.6, 36.7):
            self.assertAlmostEqual(usage.projection_delay(wall, .625), 9.375)


class CaptureStatusTests(unittest.TestCase):
    def test_thread_health_and_actual_market_observations_are_distinct(self):
        with TemporaryDirectory() as root:
            state=Path(root)
            def ts(x):
                return datetime.fromisoformat("2026-12-15T"+x+"+08:00").timestamp()
            now=ts("10:10:00")
            cap=state/"asset-research/capture-health.json"
            board=state/"quote-output/board-live-summary.json"
            self.assertEqual(usage.capture_status(state,now)["state"],"unknown")
            meta=dict(schema_version=1,checked_at=now,errors={},last_ok=dict.fromkeys(
                ["intraday","boards","cleanup","watches"],now),internal_name="private")
            usage.write_snapshot(cap,meta)
            row=dict(change_pct=.13,quoted_count=4,total_count=5,quote_at="2026-12-15T10:08:41+08:00")
            packet=dict(schema_version=1,source="sxdata_board_summary",trade_date="2026-12-15",items={
                "111111.TI":row,"222222.TI":dict(row,quoted_count=3),"333333.TI":dict(row,quote_at="2026-12-15T10:16:00+08:00"),
                "444444.SI":row,"555555.TI":dict(row,quote_at="2026-12-15T10:01:01+08:00")})
            usage.write_snapshot(board,packet)
            data=usage.capture_status(state,now)
            self.assertEqual((data["state"],data["boards"],data["recent_boards"]),("ok",2,1))
            self.assertIn("10:08:41",data["board_at"])
            self.assertNotIn(".TI",json.dumps(data))
            self.assertNotIn("private",json.dumps(data))
            self.assertEqual(usage.capture_status(state,now+90)["state"],"stale")
            meta["errors"]={"watches":"TypeError: private"}
            usage.write_snapshot(cap,meta)
            info=usage.capture_status(state,now+10)
            self.assertEqual(info["state"],"partial")
            self.assertEqual(info["failed"],["watches"])
            self.assertNotIn("private",json.dumps(info))
            meta["errors"]={}
            usage.write_snapshot(cap,meta)
            usage.write_snapshot(board,dict(packet,items={}))
            self.assertEqual(usage.capture_status(state,now)["recent_boards"],0)
            for at in ("09:32:59","11:30:00","12:30:00","13:02:59","15:00:00"):
                self.assertNotIn("recent_boards",usage.capture_status(state,ts(at)))
            self.assertEqual(usage.capture_status(state,ts("13:03:00"))["recent_boards"],0)
            self.assertEqual(usage.capture_status(state,ts("09:32:30"))["state"],"unknown")
            cap.write_text("[")
            self.assertEqual(usage.capture_status(state,now)["state"],"unknown")


class RecoveryRunTests(unittest.TestCase):
    def test_local_and_online_recovery_do_not_share_a_success_clock(self):
        with TemporaryDirectory() as root:
            path=Path(root)/"asset-research/evening-gap-health.json"
            path.parent.mkdir()
            before="2026-12-18T19:00:18+08:00"
            after="2026-12-18T21:54:18+08:00"
            payload=dict(trade_date="2026-12-18",last_success=before,last_local_success=after,
                         runs=[dict(at=before,status="ready"),
                               dict(at="2026-12-18T20:00:30+08:00",status="interrupted"),
                               dict(at="2026-12-18T21:00:00+08:00",status="partial",
                                    issues=dict(daily="unavailable",valuation="deferred",other="private")),
                               dict(at=after,status="ready",local=True)])
            path.write_text(json.dumps(payload))
            data=usage.recovery_attempts(root)
            self.assertEqual((data["last_success"],data["last_local_success"]),(before,after))
            self.assertEqual(data["runs"][1]["status"],"interrupted")
            self.assertEqual(data["runs"][2]["issues"],dict(daily="unavailable",valuation="deferred"))
            self.assertTrue(data["runs"][3]["local"])

    def test_legacy_file_is_one_check_and_excludes_prior_attempts_and_valuations(self):
        with TemporaryDirectory() as root:
            state=Path(root)
            path=state/"asset-research/evening-gap-report.json"
            path.parent.mkdir()
            at="2026-12-15T21:00:28.879919+08:00"
            info=dict(trade_date="2026-12-15",checked_at=at,stock_full_session_suspensions=["private-stock"],
                      index_minutes=dict(remaining_clock_minutes=0),last_exact={
                          "private-id":at,"valuation/private-id":at,"private-old":"2026-12-15T19:00:28+08:00"},
                      daily=dict(stock=dict(new=7,missing=["private-id"]),ths=dict(new=2,missing=[])))
            path.write_text(json.dumps(info))
            actual=usage.recovery_runs(state)
            self.assertTrue(actual["latest_only"] and actual["minutes_complete"])
            row,=actual["checks"]
            self.assertEqual((row["new"],row["missing"],row["exact"],row["suspensions"]),(9,1,1,1))
            self.assertEqual(row["missing_by_kind"],dict(stock=1,ths=0))
            self.assertNotIn("private",json.dumps(actual))
            self.assertNotIn("daily_pending",actual)
            (state/"recovery").mkdir()
            with closing(sqlite3.connect(state/"recovery/gaps.sqlite3")) as db,db:
                db.execute("CREATE TABLE recovery_gaps(kind,gap_key,resolved_at)")
                db.execute("INSERT INTO recovery_gaps VALUES('quote','daily|2026-12-15|private-id',?)",
                           (datetime.fromisoformat(at).timestamp()+30,))
            latest=usage.recovery_runs(state)
            self.assertEqual(latest["daily_pending"],0)
            self.assertEqual(latest["checks"],actual["checks"])
            self.assertNotIn("private",json.dumps(latest))
            info["daily"]["stock"]["missing"]="bad"
            path.write_text(json.dumps(info))
            self.assertIsNone(usage.recovery_runs(state))
            info["checks"]=[]
            path.write_text(json.dumps(info))
            self.assertIsNone(usage.recovery_runs(state))

    def test_times_are_immutable_but_completed_tasks_update_the_standalone_status(self):
        with TemporaryDirectory() as root:
            state=Path(root)
            path=state/"asset-research/evening-gap-report.json"
            path.parent.mkdir()
            (state/"relay").mkdir()
            info=dict(trade_date="2026-12-15",index_minutes=dict(remaining_by_symbol={"private-id":9}),
                      checks=[dict(at="2026-12-15T20:00:25+08:00",daily=dict(ths=dict(new=8,missing=13),
                      stock=dict(new=3,missing=1)),minute_gaps=9,suspensions=3,exact=9,
                      ths_estimates=dict(full=10,partial=1,unavailable=2,raw="private-id"),
                      prior_daily=dict(no_history=8,older=2,recent=4),extra="private-id")])
            path.write_text(json.dumps(info))
            actual=usage.recovery_runs(state)
            one,=actual["checks"]
            self.assertEqual(one["ths_estimates"],dict(full=10,partial=1,unavailable=2))
            self.assertEqual((one["new"],one["missing"],one["no_history"]),(11,14,8))
            self.assertNotIn("private-id",json.dumps(actual))
            self.assertNotIn("minutes_complete",actual)
            with closing(sqlite3.connect(state/"relay/minute-observations.sqlite3")) as db,db:
                db.execute("CREATE TABLE minute_recovery_tasks(day,id,complete)")
                db.execute("INSERT INTO minute_recovery_tasks VALUES('2026-12-15','private-id',1)")
            after=usage.recovery_runs(state)
            self.assertTrue(after["minutes_complete"])
            self.assertEqual(after["checks"],actual["checks"])
            info["checks"][0]["minute_gaps"]=-1
            path.write_text(json.dumps(info))
            self.assertIsNone(usage.recovery_runs(state))


class WindowUsageTests(unittest.TestCase):
    def test_counts_are_exclusive_at_reset_and_missing_receipts_remain_unknown(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""CREATE TABLE state(key TEXT PRIMARY KEY,value REAL);
                INSERT INTO state VALUES ('model_window_since',1000);
                CREATE TABLE model_events(started_at REAL,total_tokens INTEGER);
                INSERT INTO model_events VALUES(1000,150),(18999.99,NULL),(19000,NULL);""")
            windows=[dict(start=0,end=1000),dict(start=1000,end=19000),
                     dict(start=19000,end=37000),dict(start=37000,end=55000)]
            usage.window_usage(db,55005,dict(closed_windows=windows))
            self.assertNotIn("requests",windows[0])
            self.assertEqual([v["requests"] for v in windows[1:]],[2,1,0])
            self.assertEqual([v["token_receipts"] for v in windows[1:]],[1,0,0])
            self.assertEqual([v["total_tokens"] for v in windows[1:]],[150,None,0])


class CalendarProjectionTests(unittest.TestCase):
    def sample(self):
        return dict(schema_version=1,source="official_economic_calendar",schedule_day="2026-12-12",
                    updated_at="2026-12-12T09:30:00+08:00",model="internal",
                    events=[dict(indicator="fed",at="2026-11-30T19:00:00Z",period="2026-12",source_url="official",
                                 release_levels=[dict(value=3.25)],release_data=dict(metrics=[dict(value=3.5)]),
                                 release_analysis=dict(summary="public",references=[dict(title="News")]),unneeded="x"),
                            dict(indicator="cpi",at="2026-12-31T17:00:00Z")],
                    indicators=dict(fed=dict(name="FOMC"),cpi=dict(name="CPI")),
                    analysis=dict(fed=dict(focus="FOMC"),cpi=dict(focus="CPI")))

    def test_early_weekly_card_preserves_verified_section_times_only(self):
        stamp="2026-12-13T18:00:00+08:00"
        older="2026-12-12T12:00:00+08:00"
        item=dict(schema_version=1,source="weekend_market_brief",week_start="2026-12-07",week_end="2026-12-11",
                  market_through="2026-12-11",next_trade_day="2026-12-14",generated_at=stamp,sections={},
                  section_times=dict(market=older,week_news=stamp,other="x"),section_receipts=dict(market="hidden"))
        key,card=usage.opening_card("weekend-brief",item,"2026-12-13")
        self.assertEqual(key,"weekendBrief")
        self.assertEqual(card["section_times"],{"market":older})
        self.assertNotIn("section_receipts",card)

    def test_shanghai_month_and_actual_values(self):
        feed=self.sample()
        result=usage.current_calendar(feed)
        self.assertEqual(result["month"],"2026-12")
        self.assertEqual(set(result["analysis"]),{"fed"})
        self.assertEqual(set(result["indicators"]),{"fed"})
        self.assertNotIn("model",result)
        self.assertEqual(len(feed["events"]),2)
        self.assertEqual(result["events"],[{k:v for k,v in feed["events"][0].items() if k!="unneeded"}])

    def test_new_month_uses_published_schedule_without_relabelling_its_source(self):
        feed=dict(self.sample(),schedule_day="2026-12-31",updated_at="2026-12-31T23:10:00+08:00")
        before=usage.current_calendar(feed,"2026-12")
        key,after=usage.opening_card("economic-calendar",feed,"2027-01-01")
        self.assertEqual((key,after["month"]),("economicCalendar","2027-01"))
        self.assertEqual([x["indicator"] for x in after["events"]],["cpi"])
        self.assertEqual(after["schedule_day"],feed["schedule_day"])
        self.assertEqual(after["updated_at"],feed["updated_at"])
        self.assertEqual(usage.current_calendar(feed,"2027-02"),before)
        self.assertIsNone(usage.opening_card("economic-calendar",self.sample(),"2027-01-01"))
        self.assertIsNone(usage.opening_card("economic-calendar",feed,"2026-12-30"))
        feb=dict(feed,schedule_day="2028-02-29")
        self.assertEqual(usage.current_calendar(feb,"2028-03")["month"],"2028-03")
        self.assertEqual(usage.current_calendar(dict(feb,schedule_day="2028-02-28"),"2028-03")["month"],"2028-02")

    def test_calendar_month_invalidates_only_the_small_projection(self):
        with TemporaryDirectory() as tmp:
            state=Path(tmp)
            path=state/"quote-output/economic-calendar.json"
            usage.write_snapshot(path,dict(self.sample(),schedule_day="2026-12-31"))
            target=state/"request-usage/public-economic-calendar-current.json"
            versions={}
            def run(day):
                with patch.object(usage,"shanghai_now",return_value=datetime.fromisoformat(day+"T00:01:00+08:00")):
                    usage.publish_feeds(state,versions,state/"site")
                return json.loads(target.read_text())["month"]
            self.assertEqual(run("2026-12-31"),"2026-12")
            prior=versions["economic-calendar-current"]
            self.assertEqual(run("2027-01-01"),"2027-01")
            self.assertNotEqual(prior,versions["economic-calendar-current"])
            self.assertEqual(json.loads(path.read_text())["schedule_day"],"2026-12-31")

    def test_current_month_fails_closed_and_full_calendar_survives(self):
        for key,value in [("source","other"),("events",None),("schedule_day","12-2026"),
                          ("events",[dict(indicator="fed",at="2026-12-01T16:00")])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                usage.current_calendar({**self.sample(),key:value})
        self.assertEqual(usage.current_calendar({**self.sample(),"schedule_day":"2026-10-01"})["events"],[])


def when(clock):
    return datetime.fromisoformat("2026-11-19T"+clock+"+08:00").timestamp()


def event(seq,api,clock,outcome="ok"):
    return dict(id=seq,api=api,started_at=when(clock),outcome=outcome)


class CollectionReceiptTests(unittest.TestCase):
    def test_whitelist_and_quarter_dates(self):
        with TemporaryDirectory() as folder:
            state=Path(folder)
            usage.write_snapshot(state/"research-reports/collection.json",{"state":"waiting","error":"http_error","payload":"private"})
            usage.write_snapshot(state/"fund-valuations/cache/coverage-20260930.json",
                {"state":"partial","complete":284,"groups":289,"remaining":5,"extra":"private"})
            items=usage.collection_health(state)
            self.assertEqual(items[0]["reason"],"上游 HTTP 错误")
            self.assertIn("2026-09-30",items[1]["name"])
            self.assertNotIn("private",str(items))
            self.assertIn("research_report",usage.METERED_APIS)
            self.assertIn("fund_portfolio",usage.METERED_APIS)


class UsageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.db = self.state/"request-usage"/"metrics.sqlite3"
        env = patch.dict(os.environ,{"RADAR_REQUEST_USAGE_DB":str(self.db)},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.gate = dict(since=when("09:29:00"),recent=[],peak_60s=2,starts_last_60s=0,apis={})
        live = patch.object(usage,"live_gate",side_effect=lambda:self.gate)
        live.start()
        self.addCleanup(live.stop)

    def take(self,clock):
        usage.sample(self.db,self.gate,when(clock))

    def result(self,clock):
        return usage.dashboard(when(clock),self.state)

    def test_quote_attempts_count_once_after_finish_and_exclude_non_trading_or_unsent(self):
        self.gate["recent"]=[
            dict(event(1,"rt_k","09:29:59"),route="primary",duration_ms=171),
            dict(event(2,"rt_k","09:30:11","transport_error"),route="primary",duration_ms=8100,transport="open_timeout"),
            dict(event(3,"rt_k","09:30:19"),route="backup",duration_ms=2300,row_count=359),
            dict(event(4,"rt_idx_k","09:30:33"),route="primary",duration_ms=188,row_count=0),
            dict(event(5,"rt_k","09:30:41","in_flight"),route="primary"),
            dict(event(6,"news","09:30:49","http_429"),route="primary"),
            dict(event(7,"rt_etf_k","09:30:55","invalid_payload"),route="primary",duration_ms=540)]
        self.take("09:31:00")
        self.gate["recent"][4].update(outcome="provider_429",duration_ms=390)
        self.take("09:31:05")
        self.take("09:31:06")
        data=self.result("09:31:10")["relay"]["intraday_quality"]
        self.assertEqual(data["day"],"2026-11-19")
        ix,stock,backup,etf=data["groups"]
        self.assertEqual((ix["empty"],ix["ok"],etf["invalid"]),(1,0,1))
        self.assertEqual((stock["requests"],stock["timeout"],stock["limited"],stock["p90_ms"]),(2,1,1,8100))
        self.assertEqual((backup["route"],backup["ok"]),("backup",1))

    def test_quotes_split_at_open_and_lunch_by_send_time(self):
        self.gate["recent"]=[dict(event(i,"rt_k",clock),route="primary",duration_ms=100*i,row_count=4)
                             for i,clock in enumerate(("09:30:25","09:59:59","10:00:00","11:30:01","13:00:01"),1)]
        self.take("13:00:05")
        quality=self.result("13:01:00")["relay"]["intraday_quality"]
        self.assertEqual(quality["groups"][0]["requests"],4)
        self.assertEqual({k:v[0]["requests"] for k,v in quality["periods"].items()},
                         dict(opening=2,morning=3,afternoon=1))
        self.assertEqual(quality["periods"]["opening"][0]["p90_ms"],200)
        self.assertEqual({k:v[0]["requests"] if v else 0 for k,v in quality["windows"].items()},
                         dict(opening=2,late_morning=1,early_afternoon=1,closing=0))

    def test_finished_late_once_and_zero_minutes_use_wall_clock(self):
        self.gate["recent"]=[dict(event(1,"news","09:29:55"),route="primary"),event(2,"rt_idx_k","09:30:01","in_flight")]
        self.gate["apis"]={"news":{"starts":1,"outcomes":{"ok":1}},"rt_idx_k":{"starts":1,"outcomes":{}}}
        self.take("09:30:15")
        self.gate["recent"][1]["outcome"]="http_429"
        self.gate["apis"]["rt_idx_k"]["outcomes"]["http_429"]=1
        self.take("09:32:30")
        self.take("09:32:40")
        result = self.result("09:32:50")
        self.assertEqual(result["relay"]["periods"]["trading"]["avg_requests_per_minute"],.5)
        self.assertEqual(result["relay"]["periods"]["other"]["avg_requests_per_minute"],1)
        self.assertEqual(result["relay"]["apis"]["news"]["periods"]["trading"]["requests"],0)
        per = result["relay"]["apis"]["rt_idx_k"]["periods"]["trading"]
        self.assertEqual((per["minutes"],per["requests"],per["failed"]),(2,1,1))
        self.assertEqual(result["relay"]["observed"]["requests"],2)
        self.assertEqual(result["relay"]["cumulative"]["failed"],1)
        usage.publish_sources(self.state,result)
        public = json.loads((self.db.parent/"connected-sources.json").read_text())
        self.assertEqual(set(public["sources"][0]),{"id","name","last_success_at","cooling_down"})
        self.assertEqual(public["sources"][0]["id"],"sxdata")

    def test_overwritten_ring_leaves_a_gap_and_partial_first_minutes_excluded(self):
        self.gate["recent"]=[event(21,"news","11:28:19")]
        self.take("11:30:00")
        self.gate["recent"]=[event(98,"news","12:58:20"),event(99,"idx_mins","13:00:12")]
        self.take("13:02:10")
        periods = self.result("13:02:10")["relay"]["periods"]
        self.assertEqual((periods["other"]["minutes"],periods["other"]["requests"]),(1,0))
        self.assertEqual((periods["trading"]["minutes"],periods["trading"]["requests"]),(3,1))
        self.assertEqual(self.result("13:02:10")["relay"]["observed"]["requests"],3)
        with closing(connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM receipts").fetchone()[0],2)

    def test_primary_totals_use_route_tags_and_late_receipts_only_count_once(self):
        self.gate["recent"] = [
            event(7,"news","09:29:12"),
            {**event(8,"news","09:29:55"),"route":"primary"},
            {**event(9,"news","09:31:02","http_429"),"route":"backup"},
            {**event(10,"anns_d","09:31:06","in_flight"),"route":"primary"},
        ]
        self.gate["apis"] = {"news":{"starts":8,"routes":{"primary":3,"backup":2},"outcomes":{"ok":4}},
                              "anns_d":{"starts":1,"routes":{"primary":1},"outcomes":{}}}
        self.gate["starts_last_60s"] = 2
        self.take("09:31:10")
        self.gate["recent"][-1]["outcome"] = "transport_error"
        self.take("09:31:15")
        self.take("09:32:15")
        current = self.result("09:31:15")
        self.assertEqual(current["primary"]["rolling_60s"],1)
        self.assertEqual(current["primary"]["cumulative"]["requests"],4)
        self.assertEqual(current["relay"]["cumulative"]["requests"],9)
        final = self.result("09:32:15")
        primary = final["primary"]
        self.assertEqual(primary["apis"]["news"]["outcomes"],{"ok":1})
        self.assertEqual(primary["apis"]["anns_d"]["outcomes"],{"transport_error":1})
        self.assertEqual(primary["periods"]["trading"]["requests"],1)
        self.assertEqual(primary["periods"]["trading"]["failed"],1)
        source = final["sources"][0]
        self.assertEqual(source["route"],"primary")
        self.assertIsNone(source["expires_at"])

    def model_request(self,body,*,training=False,error=False):
        response = Mock()
        response.read.return_value = json.dumps(body).encode()
        opener = Mock()
        if error:
            opener.open.side_effect=HTTPError(model.ENDPOINT,429,"secret-upstream",{},
                                              io.BytesIO(json.dumps(body).encode()))
        else:
            opener.open.return_value=nullcontext(response)
        argv = ["training_news.py" if training else "cloud_news.py"]
        with patch.object(sys,"argv",argv),patch.object(model.urllib.request,"build_opener",return_value=opener):
            return model.infer_article({"full_text":"secret-article","title":"secret-title"},{},
                                       "secret-key",prompt="secret-prompt",validator=lambda row:row)

    def test_recent_timings_and_cause_allowlist(self):
        self.assertEqual(usage.latency([10,30,50,None,-4,True,20]),dict(samples=4,median_ms=25,p90_ms=50,high_ms=50))
        self.take("08:00:00")
        with patch("pipeline.usage_meter.clock.time",return_value=when("08:55:00")):
            query = model_start("market_reading")
        with patch("pipeline.usage_meter.clock.time",return_value=when("08:55:01")):
            model_finish(query,False,{},"secret")
            model_finish(query,True,{})
        data = self.result("09:00:00")["minimax"]["rolling"]["3600"]
        self.assertEqual((data["median_ms"],data["failures"]),(1000,{"other":1}))
        self.assertEqual((data["failed_ms"],data["failed_samples"]),(1000,1))
        self.assertIsNone(data["failed_tokens"])
        self.assertEqual(data["failed_token_receipts"],0)
        with closing(connect(self.db)) as db:
            self.assertNotIn("secret"," ".join(db.iterdump()))
        self.assertEqual(model._failure_group(model.ModelFailure("http_429_plan_or_quota")),"quota")
        self.assertEqual(model._failure_group(model.ModelFailure("invalid_analysis_invalid_json")),"format")

    def test_plan_window_is_not_the_last_five_hours(self):
        self.take("08:00:00")
        with patch("pipeline.usage_meter.clock.time",return_value=when("08:59:59")):
            before=model_start("market_reading","high")
            model_finish(before,True,{"total_tokens":53})
        with patch("pipeline.usage_meter.clock.time",return_value=when("09:00:00")):
            new=model_start("news_analysis","low")
            model_finish(new,True,{"total_tokens":27})
        plan={"fresh":True,"interval":{"start":when("09:00:00")}}
        with closing(connect(self.db)) as db:
            result=usage.rolling_model(db,when("09:12:00"),plan)
            self.assertEqual(result["plan"]["total_tokens"],27)
            self.assertEqual(result["plan"]["scopes"]["news_analysis"]["efforts"],{"low":1})
            self.assertEqual(result["3600"]["total_tokens"],80)
            self.assertNotIn("plan",usage.rolling_model(db,when("09:12:00"),dict(plan,fresh=False)))

    def test_rolling_minimax_has_exact_second_boundaries_and_pending_receipts(self):
        self.take("08:00:00")
        with patch("pipeline.usage_meter.clock.time",return_value=when("08:59:29")):
            older = model_start("economic_release")
            model_finish(older,True,{"prompt_tokens":7,"completion_tokens":2,"total_tokens":9})
        with patch("pipeline.usage_meter.clock.time",return_value=when("08:59:30")):
            boundary = model_start("market_reading")
            model_finish(boundary,False,{"total_tokens":6})
            model_finish(boundary,False,{"total_tokens":6})
        with patch("pipeline.usage_meter.clock.time",return_value=when("09:00:00")):
            model_start("trend_brief")
        recent = self.result("09:00:30")["minimax"]["rolling"]
        self.assertEqual((recent["60"]["requests"],recent["60"]["total_tokens"],recent["60"]["token_receipts"]),(2,6,1))
        self.assertEqual(recent["3600"]["total_tokens"],15)
        self.assertEqual(recent["3600"]["failed_tokens"],6)
        self.assertEqual(recent["3600"]["failed_token_receipts"],1)
        self.assertEqual(recent["60"]["scopes"]["market_reading"]["failed_tokens"],6)
        self.assertEqual(recent["3600"]["scopes"]["economic_release"]["failed_tokens"],0)
        self.assertEqual(recent["60"]["scopes"]["trend_brief"]["failed_tokens"],0)
        self.assertEqual(recent["60"]["pending"],1)
        self.assertEqual(recent["86400"]["observed_seconds"],3630)
        self.assertIsNone(recent["60"]["scopes"]["trend_brief"]["total_tokens"])
        self.assertEqual(recent["60"]["scopes"]["news_analysis"]["total_tokens"],0)

    def test_stage_note_reaches_actual_outbound_system_prompt(self):
        from pipeline.minimax_prompts import save_note
        path = self.state/"minimax-prompts.json"
        save_note(path,"economic_release","补充：优先解释指标构成。",0)
        opener = Mock()
        response = Mock()
        response.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
        opener.open.return_value = nullcontext(response)
        with patch.dict(os.environ,{"RADAR_MINIMAX_PROMPTS_FILE":str(path)}), \
             patch.object(model.urllib.request,"build_opener",return_value=opener):
            for stage in ("economic_release","market_reading"):
                model.infer_article({"full_text":"article"},{}, "key",prompt="固定格式",
                                    validator=lambda row:row,stage=stage)
        outgoing = [json.loads(call.args[0].data)["messages"][0]["content"] for call in opener.open.call_args_list]
        self.assertTrue(outgoing[0].startswith("固定格式"))
        self.assertIn("优先解释指标构成",outgoing[0])
        self.assertEqual(outgoing[1],"固定格式")

    def test_per_stage_effort_reaches_model_and_preserves_legacy_shared_note(self):
        from pipeline.minimax_prompts import ANSWER_STAGE, PLAN_STAGE, REVIEW_STAGE, save_note
        path = self.state/"minimax-prompts.json"
        path.write_text(json.dumps({"research_assistant":{"note":"原来的说明","revision":3}}))
        opener = Mock()
        response = Mock()
        response.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
        opener.open.return_value = nullcontext(response)
        stages = (PLAN_STAGE, ANSWER_STAGE, "news_digest", "market_reading", "market_weekend_brief")
        with patch.dict(os.environ, {"RADAR_MINIMAX_PROMPTS_FILE":str(path)}), \
             patch.object(model.urllib.request,"build_opener",return_value=opener):
            for stage in stages:
                model.infer_article({"full_text":"article"},{}, "key",prompt="固定格式",
                                    validator=lambda row:row,stage=stage)
            save_note(path,ANSWER_STAGE,"新的回答说明",0,reasoning_effort="high")
            save_note(path,PLAN_STAGE,"新的规划说明",0,reasoning_effort="max")
            save_note(path,ANSWER_STAGE,"仅修改说明",1)
            model.infer_article({"full_text":"article"},{}, "key",stage=ANSWER_STAGE,
                                prompt="固定格式",validator=lambda row:row)
            save_note(path,REVIEW_STAGE,"复核说明",0,reasoning_effort="low")
            for stage in (ANSWER_STAGE, PLAN_STAGE, REVIEW_STAGE):
                model.infer_article({"full_text":"article"},{"answer_effort":"low"},"key",stage=stage,
                                    prompt="固定格式",validator=lambda row:row)
        sent = [json.loads(call.args[0].data) for call in opener.open.call_args_list]
        self.assertTrue(all(row["model"] == "MiniMax-M4" and row["reasoning_split"] is True for row in sent))
        self.assertEqual([row["reasoning_effort"] for row in sent],
                         ["medium","high","medium","medium","medium","high","low","max","low"])
        self.assertTrue(all("原来的说明" in row["messages"][0]["content"] for row in sent[:2]))
        self.assertIn("仅修改说明",sent[-3]["messages"][0]["content"])
        self.assertIn("复核说明",sent[-1]["messages"][0]["content"])
        self.assertEqual(json.loads(path.read_text())[PLAN_STAGE]["reasoning_effort"],"max")

    def test_fund_prompts_match_admin_and_do_not_change_complex_research(self):
        from research_assistant import ask, ANSWER_STAGE, REVIEW_STAGE, ANSWER_PROMPT, REVIEW_PROMPT
        from minimax_prompt_catalog import prompt_item
        from pipeline.minimax_prompts import save_note,read_settings
        path=self.state/"minimax-prompts.json"
        opener=Mock()
        response=Mock()
        response.read.return_value=b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
        opener.open.return_value=nullcontext(response)
        fund=dict(code="000001.OF",valuation_comparison=[dict(key="holding_dv_ttm",value=3.2,unit="%",as_of="2026-12-15")])
        packet=dict(question="分析基金持仓股息率差异",evidence=[dict(skill="otc_funds",funds=[fund],count=1)])
        with patch.dict(os.environ,{"RADAR_MINIMAX_PROMPTS_FILE":str(path)}), \
             patch.object(model.urllib.request,"build_opener",return_value=opener):
            for stage,prompt in ((ANSWER_STAGE,ANSWER_PROMPT),(REVIEW_STAGE,REVIEW_PROMPT)):
                save_note(path,stage,"单独注明披露日期",0,reasoning_effort="medium")
                entry=prompt_item(stage,read_settings(path)[stage])
                self.assertLess(len(entry["focused_prompt"]),len(entry["system_prompt"]))
                for body,key in ((packet,"focused_prompt"),({**packet,"question":"结合公告和研报解读持仓股息率"},"system_prompt")):
                    ask(body,"key",prompt,lambda r:r,4096,stage=stage)
                    sent=json.loads(opener.open.call_args.args[0].data)
                    self.assertEqual(sent["messages"][0]["content"],entry[key])
                    self.assertIn("单独注明披露日期",entry[key])
                    self.assertEqual(sent["reasoning_effort"],"medium")

    def test_prompt_catalog_shows_weekly_retry_and_announcement_checks(self):
        from minimax_prompt_catalog import prompt_item
        from weekend_brief import RETRY_PROMPT
        from announcement_analysis import CORRECTIONS
        item=prompt_item("market_weekend_brief",{"note":"仅列已核实数据"})
        self.assertIn(RETRY_PROMPT,item["retry_prompt"])
        self.assertIn("仅列已核实数据",item["retry_prompt"])
        self.assertIn("仅列已核实数据",item["system_prompt"])
        self.assertEqual(prompt_item("announcement_analysis",{})["corrections"],list(CORRECTIONS.values()))
        self.assertNotIn("corrections",item)

    def test_focused_valuation_effort_real_outbound_and_override(self):
        from research_assistant import ask, ANSWER_STAGE, REVIEW_STAGE
        from pipeline.minimax_prompts import save_note
        path=self.state/"minimax-prompts.json"
        opener=Mock()
        response=Mock()
        response.read.return_value=b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
        opener.open.return_value=nullcontext(response)
        fund=dict(code="000001.OF",valuation_comparison=[dict(key="holding_dv_ttm",value=0,unit="%",as_of="2026-12-15")])
        packet=dict(question="分析基金持仓股息率差异",evidence=[dict(skill="otc_funds",funds=[fund],count=1)])
        with patch.dict(os.environ,{"RADAR_MINIMAX_PROMPTS_FILE":str(path)}), \
             patch.object(model.urllib.request,"build_opener",return_value=opener):
            for stage in (ANSWER_STAGE,REVIEW_STAGE):
                ask(packet,"key","回答",lambda r:r,16384 if stage==ANSWER_STAGE else 4096,stage=stage)
            ask(packet,"key","回答",lambda r:r,16384,stage=ANSWER_STAGE,answer_effort="xhigh")
            ask({**packet,"question":"分析研报中的基金持仓股息率"},"key","回答",lambda r:r,4096,stage=REVIEW_STAGE)
            save_note(path,REVIEW_STAGE,"复核完整性",0,reasoning_effort="high")
            ask(packet,"key","回答",lambda r:r,4096,stage=REVIEW_STAGE)
            model.infer_article(dict(full_text="",digest_articles=[packet]),{},"key",
                                prompt="摘要",validator=lambda r:r,stage="news_digest")
        sent=[json.loads(call.args[0].data) for call in opener.open.call_args_list]
        self.assertEqual([(r["reasoning_effort"],r["max_completion_tokens"]) for r in sent[:-1]],
                         [("medium",4096),("low",4096),("xhigh",16384),("medium",4096),("high",4096)])
        self.assertEqual(json.loads(sent[0]["messages"][1]["content"]),packet)
        self.assertIn("复核完整性",sent[4]["messages"][0]["content"])
        self.assertEqual(json.loads(sent[-1]["messages"][1]["content"])["articles"],[packet])

    def test_raw_usage_from_rejected_outputs_and_http_errors_model_scopes_and_privacy(self):
        self.take("09:29:00")
        tokens = {"prompt_tokens":35,"completion_tokens":2,"total_tokens":37,"secret-field":"secret-body"}
        with patch("pipeline.usage_meter.clock.time",return_value=when("09:45:01")):
            with self.assertRaises(model.ModelFailure):
                self.model_request({"usage":tokens,"choices":[{"finish_reason":"length"}]},training=True)
            with self.assertRaises(model.ModelFailure):
                self.model_request({"usage":{"total_tokens":1}},error=True)
            self.model_request({"usage":{},"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]})
            with self.assertRaises(model.ModelFailure):
                model.infer_article({"full_text":"abc"},{"max_input_characters":1},"private")
        self.take("09:46:05")
        data = self.result("09:46:05")["minimax"]
        self.assertEqual((data["observed"]["requests"],data["observed"]["success"],data["observed"]["failed"]),(3,1,2))
        self.assertEqual((data["observed"]["usage_responses"],data["observed"]["total_tokens"]),(2,38))
        detail = data["rolling"]["3600"]
        self.assertEqual((detail["accepted"],detail["failed"],detail["pending"],detail["samples"]),(1,2,0,3))
        self.assertEqual(detail["scopes"]["training_labels"]["failures"],{"truncated":1})
        self.assertEqual(detail["scopes"]["training_labels"]["efforts"],{"low":1})
        self.assertEqual(data["scopes"]["training_labels"]["input_tokens"],35)
        self.assertEqual(data["scopes"]["news_analysis"]["failed"],1)
        period = data["periods"]["trading"]
        self.assertEqual((period["requests"],period["minutes"]),(3,7))
        self.assertNotIn("secret",json.dumps(data))
        with closing(connect(self.db)) as db:
            self.assertNotIn("secret"," ".join(db.iterdump()))

    def test_model_startup_transition_unknown_and_persisted_archived_and_lifetime(self):
        self.take("09:30:30")
        with closing(connect(self.db)) as db,db:
            counts(db,when("09:31:00"),"minimax","news_analysis",start=True,success=True,usage={"total_tokens":0})
        self.take("09:32:05")
        start=self.result("09:32:05")["minimax"]
        self.assertIsNone(start["periods"]["trading"]["avg_requests_per_minute"])
        self.assertEqual(start["observed"]["total_tokens"],0)
        future=when("09:32:05")+usage.HOUR_RETENTION+86400
        with closing(connect(self.db)) as db,db:
            usage.set_value(db,"model_through",future)
            usage.set_value(db,"relay_through",future)
        usage.sample(self.db,self.gate,future)
        with closing(connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM meter WHERE grain!='all'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT requests FROM meter WHERE grain='all'").fetchone()[0],1)

    def test_historical_receipts_report_unknown_news_failures_and_training_batches(self):
        for parent in ("news","training-news"):
            (self.state/parent).mkdir()
        with closing(sqlite3.connect(self.state/"news/news.sqlite3")) as db,db:
            db.execute("CREATE TABLE model_usage(at,input_tokens,output_tokens,total_tokens)")
            db.execute("INSERT INTO model_usage VALUES('2026-11-18T10:00:00+08:00',12,1,13)")
        with closing(sqlite3.connect(self.state/"training-news/dataset.sqlite3")) as db,db:
            db.execute("CREATE TABLE usage(at,input_tokens,output_tokens,total_tokens,outcome)")
            db.executemany("INSERT INTO usage VALUES('2026-11-18T10:00:00+08:00',?,?,?,?)",
                           [(8,2,10,"partial"),(None,None,None,"transport_error"),(None,None,None,"input_over_budget")])
        data=self.result("09:40:50")
        past=data["minimax"]["historical"]
        self.assertEqual(past["news_analysis"]["total_tokens"],13)
        self.assertIsNone(past["news_analysis"]["failed"])
        self.assertEqual((past["training_labels"]["requests"],past["training_labels"]["failed"]),(2,1))
        self.assertIsNone(data["minimax"]["observed"])
        self.assertEqual([row["id"] for row in data["sources"]],["minimax"])

    def test_public_training_progress_allowlists_nested_fields_and_preserves_last_valid_snapshot(self):
        input_path = self.state/"training-status"/"progress.json"
        input_path.parent.mkdir()
        raw = dict(schema_version=1,start_day="2026-11-18",end_day_exclusive="2026-11-19",
                   total_days=1,audited_days=1,collected=10,labelled=7,generated_at="2026-11-19T15:00:00+08:00",
                   usage={"calls":123,"total_tokens":456},collection_attempts=789,label_error="secret",
                   latest_collection={"checked_at":"2026-11-18T16:00:00+08:00","requests":100},
                   label_rate={"minutes":30,"articles":7,"calls":5},
                   days=[{"day":"2026-11-18","windows":1,"verified_windows":1,"collected":10,"labelled":7,
                          "label_retry_pending":3,"usage":{"input_tokens":999}}])
        input_path.write_text(json.dumps(raw))
        version = usage.publish_training_progress(self.state)
        target = self.state/"request-usage"/"public-training-progress.json"
        public = json.loads(target.read_bytes())
        self.assertEqual(public["label_rate"],{"minutes":30,"articles":7})
        self.assertEqual(public["days"][0]["label_retry_pending"],3)
        self.assertEqual(public["label_error"],"retry")
        for forbidden in ("secret","usage","tokens","calls","requests","attempts"):
            self.assertNotIn(forbidden,target.read_text())
        self.assertEqual(input_path.read_text(),json.dumps(raw))
        self.assertEqual(usage.publish_training_progress(self.state,version),version)
        input_path.write_text(json.dumps({**raw,"days":[]}))
        with self.assertRaises(ValueError):
            usage.publish_training_progress(self.state,version)
        self.assertEqual(json.loads(target.read_bytes()),public)

    def test_public_news_research_and_home_are_sanitized_even_after_a_legacy_worker_writes(self):
        site=self.state/"site"
        site.mkdir()
        for folder in ("news-output","research-output"):
            (self.state/folder).mkdir()
        original={"articles":[{"llm_analysis":{"usage":{"total_tokens":99},"summary":"行情分析"}}],
                  "news_digest":{"summary":"今天","usage":{}},"previous_digest":{"usage":{},"date":"2026-11-18"}}
        news=self.state/"news-output/news.json"
        news.write_text(json.dumps(original))
        (self.state/"research-output/research.json").write_text(json.dumps(
            {"entities":{"A":{"price":123}},"fund_state":{"requests_this_run":19,"status":"ready"}}))
        (site/"view.json").write_text(json.dumps({"market":[{"price":12}],"sectors":[{"name":"光刻胶"}],
                  "sources":[{"id":"fed"}],"news":[{"source":"财联社","title":"测试快讯"}],
                  "collection":{"market_http_requests":110,"status":"ready"},"fallback":{"baostock_calls":15}}))
        (site/"health.json").write_text(json.dumps({"status":"ready","requests_this_run":7,
                  "sources":[{"id":"ecb","requests_this_run":2}],"article_count":342,"training_samples":600}))
        folder=self.state/"request-usage"
        folder.mkdir()
        directory=folder/"connected-sources.json"
        directory.write_text(json.dumps({"schema_version":1,"sources":[{"id":"sxdata","last_success_at":"12:00"}]}))
        versions={}
        usage.publish_feeds(self.state,versions,site)
        home=folder/"public-view.json"
        health=folder/"public-health.json"
        version=usage.file_version(home)
        checked=[{"id":"sxdata","name":"行情与资讯接口"}]
        source_fields=dict(sources=checked,sources_url="/data/connected-sources.json")
        self.assertEqual(json.loads(home.read_bytes()),{"market":[{"price":12}],"sectors":[{"name":"光刻胶"}],
                         "news":[{"source":"财联社","title":"测试快讯"}],
                         "collection":{"status":"ready"},"fallback":{},**source_fields})
        self.assertEqual(json.loads((folder/"public-research.json").read_bytes())["fund_state"],{"status":"ready"})
        # Health is now generated from the running collectors, never site/health.json.
        live = json.loads(health.read_bytes())
        self.assertEqual(live["schema_version"], 1)
        self.assertIn("market_session", live)
        self.assertIn("generated_at", live)
        self.assertFalse({"article_count","training_samples","requests_this_run"}.intersection(live))
        self.assertEqual([row["id"] for row in live["sources"]], ["sxdata"])
        self.assertNotIn("usage",(folder/"public-news.json").read_text())
        original["news_digest"].update(summary="最新摘要",usage={"total_tokens":33})
        news.write_text(json.dumps(original))
        directory.write_text(json.dumps({"schema_version":1,"sources":[{"id":"sxdata","last_success_at":"12:01"}]}))
        usage.publish_feeds(self.state,versions,site)
        self.assertEqual(usage.file_version(home),version)
        self.assertEqual(json.loads((folder/"public-news.json").read_bytes())["news_digest"],{"summary":"最新摘要"})
        self.assertEqual(json.loads(news.read_bytes()),original)
        directory.write_text(json.dumps({"schema_version":1,"sources":[{"id":"minimax"},{"id":"sxdata"}]}))
        usage.publish_feeds(self.state,versions,site)
        checked.append({"id":"minimax","name":"专属模型"})
        self.assertEqual(json.loads(home.read_bytes())["sources"],checked)
        self.assertEqual({s["id"] for s in json.loads(health.read_bytes())["sources"]}, {"sxdata","minimax"})
        self.assertEqual(json.loads((site/"health.json").read_bytes())["sources"][0]["id"],"ecb")

    def test_workspace_projections_preserve_chart_units_and_latest_points(self):
        bars = [{"date": "2026-12-0"+str(i), "open": i, "close": i+1, "volume": 15,
                 "volume_unit": "lot", "amount": 91, "amount_unit": "CNY_thousand",
                 "provider": "stock_api"} for i in (1, 3, 2)]
        raw = {"market": [{"id":"sh000001","history":bars}],
               "sectors": [{"id":"801010.SI","history":bars,"market_cap_history":bars,
                            "stocks":[{"ts_code":"000001.SZ"}]}]}
        full = usage.public_overview(raw, {})
        small = usage.workspace_view(full)
        self.assertEqual([bar["close"] for bar in small["market"][0]["history"]], [2,4,3])
        self.assertEqual(small["market"][0]["history"][-1]["volume_unit"], "lot")
        self.assertEqual(small["sectors"][0]["history"], [bars[2],bars[1]])
        self.assertEqual(len(full["sectors"][0]["history"]), 3)
        self.assertEqual(small["sectors"][0]["stocks"], raw["sectors"][0]["stocks"])
        self.assertEqual(small["sectors"][0]["market_cap_history"][-1]["date"], "2026-12-03")
        ids = ("index:000001.SH", "sector:801010.SI", "stock:000001.SZ")
        flow = usage.workspace_liquidity({"schema_version":1,"items":{c:{"amount":1} for c in ids}})
        self.assertEqual(set(flow["items"]), set(ids[:2]))
        self.assertEqual(list(usage.workspace_liquidity(flow, "index:")["items"]), [ids[0]])
        with self.assertRaises(ValueError):
            usage.workspace_liquidity({"schema_version":1,"items":{"stock:000001.SZ":{}}})

    def test_synchronized_sw_closes_without_room_for_private_or_stale_fields(self):
        folder=self.state/"request-usage"
        folder.mkdir(exist_ok=True,parents=True)
        compact=folder/"public-index-market.json"
        source=self.state/"daily.json"
        catalog=folder/"ths-sector-catalog.json"
        codes=[str(801010+10*i)+".SI" for i in range(31)]
        days=["2026-12-29","2026-12-30","2026-12-31"]
        intro=[dict(code=c,kind="L1",intro="公开说明",internal="secret") for c in codes]
        catalog.write_text(json.dumps(dict(sw_items=intro)))
        row=lambda c,d:dict(date=d,ts_code=c,provider="stock_api",api="sw_daily",as_of=d+"T15:00:00+08:00",
                            close=123,change_pct=-2.0,market_cap_cny=8900,complete=True,internal="secret")
        bars={c:{d:row(c,d) for d in days} for c in codes}
        daily=dict(source="sxdata_daily",schema_version=1,trade_date=days[-1],bars=bars,daily_revision="1"*64)
        compact.write_text(json.dumps(dict(source="sxdata_daily",daily_revision="1"*64)))
        dep=usage.workspace_dependency(folder,folder)
        overview=dict(schema_version=1,market=[],sectors=[
             dict(id=c,taxonomy="SW2021",level="L1",history=[],name="板块") for c in codes])
        def project():
            source.write_text(json.dumps(daily))
            return usage.workspace_boards(overview,source,catalog,dep)
        result=project()
        self.assertEqual(result["sw_revision"],"1"*64)
        self.assertEqual(result["sw_date"],days[-1])
        self.assertNotIn("secret",str(result))
        for i,s in enumerate(result["sectors"]):
            self.assertEqual([b["date"] for b in s["history"]],days[-2:])
            self.assertEqual(s["daily_quote"]["price"],123)
            self.assertEqual(s["daily_quote"]["quote_date"],days[-1])
            self.assertEqual(s["market_cap"],8900)
            self.assertEqual(s["intro"],"公开说明")
            self.assertFalse(overview["sectors"][i]["history"])
        original=bars[codes[-1]][days[-1]]
        for damaged in (dict(close=None),dict(api="unknown"),dict(ts_code=codes[0]),dict(change_pct=True),
                        dict(complete=False),dict(as_of=days[-2]+"T15:00:00+08:00"),dict(market_cap_cny=0)):
            bars[codes[-1]][days[-1]]={**original,**damaged}
            self.assertEqual(project(),overview)
        bars[codes[-1]][days[-1]]=original
        daily["daily_revision"]="2"*64
        self.assertEqual(project(),overview)
        daily["daily_revision"]="1"*64
        catalog.write_text(json.dumps(dict(sw_items=intro[:-1])))
        self.assertEqual(project(),overview)
        self.assertNotEqual(usage.workspace_dependency(folder,folder),dep)
        self.assertEqual(usage.workspace_boards(overview,source,catalog,None),overview)

    def test_index_session_keeps_raw_observations_and_no_unrelated_symbols(self):
        points = [["2026-12-24T09:31:00+08:00", 3456.18]]
        hsi = {"id": "HKTECH", "market": "HK", "history": [{"date": "2026-12-23", "close": 3450}]}
        bars = {d: {"date": d, "close": 3500.01} for d in ("2026-12-25", "2026-12-23", "2026-12-24")}
        raw = {"source": "sxdata_daily", "schema_version": 1, "trade_date": "2026-12-25",
               "bars": {"sh000001": bars, "ignored": bars}, "stocks": {"ignored": {}},
               "global_indices": {"HKTECH": hsi, "other": {}},
               "global_intraday": {"HKTECH": {"points": points, "previous_close": 3450}, "other": {}}}
        data = usage.index_market(raw)
        self.assertEqual(data["global_indices"], {"HKTECH": hsi})
        self.assertEqual(data["global_intraday"], {"HKTECH": raw["global_intraday"]["HKTECH"]})
        self.assertEqual(data["bars"], {"sh000001": {d: bars[d] for d in sorted(bars)[-2:]}})
        self.assertEqual(data["stocks"], {})
        self.assertEqual(len(raw["bars"]["sh000001"]), 3)
        self.assertNotIn("tile_history", data)
        all_rows = [bars[d] for d in sorted(bars)]
        hsi["history"] = all_rows
        lean = usage.index_market(raw)
        self.assertTrue(lean["tile_history"])
        self.assertEqual(lean["global_indices"]["HKTECH"]["history"], all_rows[-2:])
        self.assertEqual(len(hsi["history"]), 3)
        self.assertEqual(lean["global_intraday"]["HKTECH"]["points"], points)
        for bad in (list(reversed(all_rows)), [all_rows[0]]*3, [None]*3):
            with self.assertRaises(ValueError):
                usage.index_market({**raw, "global_indices": {"HKTECH": {**hsi, "history": bad}}})
        for bad in ({"source": "wrong"}, {"bars": {"sh000001": {"2026-12-24": {"date": "2026-12-25"}}}}):
            with self.assertRaises(ValueError):
                usage.index_market({**raw, **bad})

    def test_index_recovery_keeps_previous_and_live_sessions_independent(self):
        old = {"trade_date": "2026-12-25", "series": {"sh000001": [["15:00", 3100]], "other": []},
               "recovered": {"sh000001": [["14:59", 3102]], "other": [["14:59", 1200]]}}
        raw = {"source": "sxdata_minute_recovery", "schema_version": 1, "trade_date": "2026-12-28",
               "generated_at": "2026-12-28T08:05:00+08:00", "series": {}, "previous_session": old}
        small = usage.index_recovery(raw)
        self.assertEqual(small["series"], {})
        self.assertEqual(small["trade_date"], "2026-12-28")
        for key in ("series", "recovered"):
            self.assertEqual(small["previous_session"][key], {"sh000001": old[key]["sh000001"]})
        self.assertEqual(small["previous_session"]["trade_date"], old["trade_date"])
        self.assertNotIn("other", json.dumps(small))
        stamp = raw["trade_date"]+"T10:43"
        full = {**raw, "series":{"sh000001":[[stamp+":00+08:00",3500], [stamp[:-1]+"4:00+08:00",3501]]},
                "supplement_sources":{"sh000001":{stamp:"tencent",stamp[:-1]+"4":"private",stamp[:-1]+"5":"tencent"},
                                      "other":{stamp:"tencent"}}}
        self.assertEqual(usage.index_recovery(full)["supplement_sources"],{"sh000001":{stamp:"tencent"}})
        with self.assertRaises(ValueError):
            usage.index_recovery({**raw, "series": None})

    def test_index_valuation_catalog_is_versioned_and_never_uses_an_etf_row(self):
        source = self.state/"quote-output/valuation-history/catalog.json"
        out = self.state/"request-usage/public-index-valuations.json"
        m = {"pe": {"as_of": "2026-11-30", "value": 15.2}, "pb": {"as_of": "2026-11-30", "value": 0}}
        i = {"code": "HSI", "kind": "index", "metrics": m}
        full = {"schema_version": 1, "items": [{**i, "kind": "fund", "metrics": {}}, i]}
        site = self.state/"site"
        site.mkdir()
        versions = {}
        usage.write_snapshot(source, full)
        usage.publish_feeds(self.state, versions, site)
        self.assertEqual(json.loads(out.read_bytes())["items"], [i])
        v = usage.file_version(out)
        usage.publish_feeds(self.state, versions, site)
        self.assertEqual(usage.file_version(out), v)
        m["pe"]["value"] = 16.5
        usage.write_snapshot(source, full)
        usage.publish_feeds(self.state, versions, site)
        self.assertEqual(json.loads(out.read_bytes())["items"][0]["metrics"], m)
        with self.assertRaises(ValueError):
            usage.index_valuations({"schema_version": 1, "items": [full["items"][0]]})

    def test_valuation_screen_preserves_dates_disclosure_denominators_and_zero(self):
        metrics = {"pb": {"value": 0, "percentile": 0, "as_of": "2026-11-12"},
                   "pe": {"value": 0.9, "percentile": None, "as_of": "2026-11-10"},
                   "dv_ttm": {"value": 2, "cross_section_comparable": False},
                   "unit_nav": {"value": 1.25}, "unpublished": {"value": None}}
        s = {"code": "000001.SZ", "kind": "stock", "name": "示例", "taxonomy": "A股",
             "as_of": "2026-11-12", "metrics": metrics, "private": "ignore"}
        packet = {"schema_version": 1, "items": [s, {**s, "kind": "sector"},
                                                  {**s, "code": "000002.SZ", "metrics": {}}]}
        actual = usage.valuation_screen(packet, "stock")
        self.assertEqual(len(actual["rows"]), 2)
        self.assertEqual(actual["rows"][0], ["000001.SZ", "示例", "A股", "2026-11-12",
            {"pb": [0, 0], "pe": [0.9, None, "2026-11-10"], "dv_ttm": [2, None, None, False]}])
        self.assertEqual(actual["rows"][1][-1], {})
        self.assertEqual(len(usage.valuation_screen(packet, "sector")["rows"]), 1)
        with self.assertRaises(ValueError):
            usage.valuation_screen(packet, "fund")

    def test_fund_preview_keeps_off_exchange_choices_and_unpriced_denominators(self):
        def row(code, values):
            return [code, "示例", None, "2026-11-12", values]
        screen={"kind":"fund", "schema_version":1, "rows":[
            row("100001.OF", {"holding_pb":[2,5]}), row("510002.SH", {"premium_pct":[0,0]}),
            row("510003.SH", {}), row("100004.OF", {"premium_pct":[1,None,None,False]})]}
        data=usage.primary_screen(screen,"fund")
        self.assertEqual(dict((k,n) for k,n,_ in data["groups"]),{"场外公募":2,"场内基金":2})
        self.assertEqual(next(opts for group,_,opts in data["groups"] if group=="场外公募"),["holding_pb"])
        self.assertEqual(data["rows"],[screen["rows"][1],screen["rows"][3]])
        with self.assertRaises(ValueError):
            usage.primary_screen(screen,"stock")

    def test_expanded_index_directory_excludes_direct_codes_and_fails_closed(self):
        directory=self.state/"quote-output/equities/search.json"
        series=self.state/"asset-research/issuer-series/benchmarks.sqlite3"
        out=self.state/"request-usage/public-index-directory.json"
        directory.parent.mkdir(parents=True,exist_ok=True)
        series.parent.mkdir(parents=True,exist_ok=True)
        names=[[code,"指数"+str(i)] for i,code in enumerate(("000001.SH","000300.SH","000510.SH","HSI","SPX","IXIC"))]
        directory.write_text(json.dumps({"schema":1,"index":names,"listed":[["159593.SZ","中证A50"]]}))
        self.assertIsNone(usage.publish_index_directory(self.state))
        with closing(sqlite3.connect(series)) as archive:
            archive.execute("CREATE TABLE facts(name TEXT PRIMARY KEY,body TEXT)")
            archive.execute("INSERT INTO facts VALUES('index_directory',?)",
                            (json.dumps([["000510.CSI","中证A500"],["930050.CSI","中证A50"]]),))
            archive.commit()
            version=usage.publish_index_directory(self.state)
            view=out.read_bytes()
            self.assertEqual(json.loads(view),{"schema":1,"index":names,"reference":[["930050.CSI","中证A50"]]})
            with patch.object(usage,"reference_rows",side_effect=AssertionError):
                self.assertEqual(version,usage.publish_index_directory(self.state,version))
            archive.execute("UPDATE facts SET body=?",(json.dumps([["930050.CSI","<bad>"]]),))
            archive.commit()
            with self.assertRaises(ValueError):
                usage.publish_index_directory(self.state)
            self.assertEqual(out.read_bytes(),view)

    def test_index_projection_tracks_only_valid_public_names_and_independent_updates(self):
        directory = self.state / "quote-output/equities/search.json"
        flow = self.state / "quote-output/valuation-history/liquidity.json"
        out = self.state / "request-usage/public-index-liquidity.json"
        ids = ["000001.SH", "000300.SH", "399001.SZ", "399006.SZ", "HSI", "HKTECH"]
        rows = [[code, code + "指数", "公开目录"] for code in ids]
        site = self.state / "site"
        site.mkdir()
        versions = {}
        def projected():
            usage.publish_feeds(self.state, versions, site)
            return json.loads(out.read_bytes())
        usage.write_snapshot(flow, {"schema_version": 1, "items": {"index:HSI": {"amount": 15}, "stock:x": {}}})
        self.assertNotIn("index", projected())
        usage.write_snapshot(directory, {"schema": 1, "index": rows, "otc": [["ignored"]], "other": "internal"})
        packet = projected()
        self.assertEqual(packet["index"], rows)
        self.assertEqual(set(packet), {"schema_version", "items", "generated_at", "index"})
        self.assertEqual(packet["items"], {"index:HSI": {"amount": 15}})
        version = usage.file_version(out)
        self.assertEqual(projected(), packet)
        self.assertEqual(usage.file_version(out), version)
        rows[-1][1] = "恒生科技指数"
        usage.write_snapshot(directory, {"schema": 1, "index": rows})
        self.assertEqual(projected()["index"], rows)
        for invalid in (rows[:1], rows+[rows[0]], rows+[["999999.OF", "其他"]], rows+[["SPX", "<invalid>"]]):
            usage.write_snapshot(directory, {"schema": 1, "index": invalid})
            self.assertNotIn("index", projected())
        directory.write_text("[")
        self.assertEqual(projected()["items"], packet["items"])

    def test_overview_keeps_chart_values_and_republishes_when_research_changes(self):
        site = self.state / "site"
        site.mkdir()
        research_dir = self.state / "research-output"
        research_dir.mkdir()
        research = research_dir / "research.json"
        member = {"ts_code":"600001.SH", "name":"成分股", "price":10, "provider":"stock_api", "weight_pct":22}
        bars = [{"date":"2026-11-30", "close":8, "source":"other"},
                {"date":"2026-12-01", "close":9, "provider":"stock_api", "complete":True},
                {"date":"2026-12-02", "close":10, "change_pct":11.1, "source":"stock_api", "previous_close":9}]
        sector = {"id":"801010.SI", "taxonomy":"SW2021", "level":"L1", "history":bars,
                  "market_cap_history":[{"date":"2026-12-02","value":500}], "stocks":[member]}
        index = {"id":"sh000001", "name":"上证指数", "daily_quote":{"price":10,"quote_date":"2026-12-02"}}
        raw = {"schema_version":1,"market":[index],"sectors":[sector],"generated_at":"2026-12-01T15:00:00+08:00",
               "news":[{"title":"旧稿"}],"intraday":{"unused":[1, 2]},"ledger":["older"]}
        (site / "view.json").write_text(json.dumps(raw))
        packet = {"entities":{}, "data_checks":[{"entity_id":"sh000001","status":"conflict","comparisons":[1,2]}],
                  "moneyflow":{"trade_date":"2026-12-02","stocks":{"600001.SH":{"net_mf_amount":5,"usage":4}}}}
        research.write_text(json.dumps(packet))
        versions = {}
        usage.publish_feeds(self.state,versions,site)
        target = self.state / "request-usage/public-overview-view.json"
        view = json.loads(target.read_bytes())
        self.assertEqual(view["generated_at"],raw["generated_at"])
        self.assertEqual(view["market"],[index])
        self.assertEqual(view["sectors"][0]["history"],bars[1:])
        self.assertEqual(view["sectors"][0]["market_cap_history"],sector["market_cap_history"])
        self.assertEqual(view["sectors"][0]["stocks"],[{**member,"moneyflow":{"net_mf_amount":5,"date":"2026-12-02"}}])
        self.assertEqual(view["data_checks"],[{"entity_id":"sh000001","status":"conflict"}])
        self.assertFalse({"news","ledger","intraday"}.intersection(view))
        stamp = usage.file_version(target)
        usage.publish_feeds(self.state,versions,site)
        self.assertEqual(usage.file_version(target),stamp)
        packet["data_checks"][0]["status"] = "verified"
        research.write_text(json.dumps(packet))
        usage.publish_feeds(self.state,versions,site)
        self.assertEqual(json.loads(target.read_bytes())["data_checks"][0]["status"],"verified")
        self.assertNotEqual(usage.file_version(target),stamp)

    def test_read_only_wal_fallback_requires_stable_main_and_absent_sidecars(self):
        path=self.state/"model.sqlite3"
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("CREATE TABLE sample(value INTEGER)")
            db.execute("INSERT INTO sample VALUES(17)")
        real=usage.readonly
        failure=sqlite3.OperationalError("cannot open")
        failure.sqlite_errorcode=sqlite3.SQLITE_CANTOPEN
        def restricted(path,immutable=False):
            if not immutable:
                raise failure
            return real(path,immutable=True)
        with patch.object(usage,"readonly",side_effect=restricted) as access:
            self.assertEqual(usage.aggregate_row(path,"SELECT value FROM sample"),(17,))
            self.assertTrue(any(call.kwargs.get("immutable") for call in access.call_args_list))
            Path(str(path)+"-wal").write_bytes(b"still has committed work")
            access.reset_mock()
            with self.assertRaises(sqlite3.OperationalError):
                usage.aggregate_row(path,"SELECT value FROM sample")
            self.assertFalse(any(call.kwargs.get("immutable") for call in access.call_args_list))
