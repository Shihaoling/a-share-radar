"""An idle overnight history run cannot accelerate unrelated requests."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import cycle_collect as collect
import history_cadence
from pipeline import data_service as gate
from pipeline import request_policy


class ArchivePacing(unittest.TestCase):
    def setUp(self):
        storage=TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.path=Path(storage.name)
        environment=patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE":str(self.path/"gate.json"),
                                           "RADAR_REQUEST_POLICY_FILE":str(self.path/"policy.json")})
        self.addCleanup(environment.stop)
        environment.start()
        worker=patch.object(gate,"_worker",return_value="cycle_collect")
        self.addCleanup(worker.stop)
        self.label=worker.start()
        clock=patch.object(gate.time,"time",return_value=15000)
        self.addCleanup(clock.stop)
        self.now=clock.start()
        self.admin=request_policy.set_limit(100)
        self.first=gate.reserve_request("daily",3,.01,bulk=True)[-1]
        self.assertIsNotNone(self.first)
        self.now.return_value+=3.2

    def test_only_consecutive_successful_archive_calls_can_speed_up(self):
        self.assertGreater(gate.gate_state("daily_basic",3,bulk=True)[1],2)
        gate.finish_request("daily",self.first,"ok",509)
        for api in ("daily","daily_basic","ths_daily","fund_nav","index_daily","fund_daily"):
            self.assertEqual(gate.gate_state(api,3,bulk=True)[1],0,api)
        for api in ("news","stk_mins","rt_etf_k","rt_idx_k","index_global","anns_d"):
            self.assertAlmostEqual(gate.gate_state(api,3,bulk=True)[1],2.8)
        self.assertGreater(gate.gate_state("daily_basic",6,bulk=True)[1],2)
        self.assertGreater(gate.gate_state("daily_basic",3)[1],2)
        self.label.return_value="asset_research"
        self.assertGreater(gate.gate_state("daily_basic",3,bulk=True)[1],2)
        self.label.return_value="cycle_collect"
        event=gate.reserve_request("fund_nav",3,.01,bulk=True)[3]
        self.assertIsNotNone(event)
        gate.finish_request("fund_nav",event,"ok",2050)
        self.now.return_value+=3.3
        self.assertGreater(gate.gate_state("fund_nav",3,bulk=True)[1],2)

    def test_policy_cooldowns_failures_and_congestion_always_win(self):
        gate.finish_request("daily",self.first,"ok",250)
        self.assertEqual(gate.gate_state("daily",3,bulk=True)[0:2],(0,0))
        request_policy.set_limit(1)
        self.assertEqual(gate.gate_state("daily",3,bulk=True)[2],"local_rate_limit")
        self.assertIsNone(gate.reserve_request("daily",3,.01,bulk=True)[-1])
        request_policy.set_limit(100)
        gate.failed("daily",3600)
        self.assertGreater(gate.gate_state("daily",3,bulk=True)[0],3500)
        state=gate._read()
        t=self.now.return_value
        self.assertFalse(gate._healthy_archive_pair(state,"daily_basic",t,[t]*16))
        self.assertFalse(gate._healthy_archive_pair(dict(state,recent_rt_429=[t-590]),"daily_basic",t,[]))
        state["usage"]["recent"].insert(0,{"outcome":"transport_error","started_at":t-100})
        self.assertFalse(gate._healthy_archive_pair(state,"daily_basic",t,[]))
        state["usage"]["recent"][0]["started_at"]=t-181
        self.assertTrue(gate._healthy_archive_pair(state,"daily_basic",t,[]))

    def test_slow_night_feed_yields_only_after_three_local_consecutive_timeouts(self):
        now=datetime(2026,12,21,23,42,tzinfo=timezone(timedelta(hours=8)))
        def event(api,age,**kwargs):
            e=dict(worker="cycle_collect",api=api,route="primary",outcome="transport_error",
                   finished_at=now.timestamp()-age,transport="open_timeout")
            return {**e,**kwargs}
        recent=[event("index_daily",500),event("daily",350),event("index_daily",300)]
        def check(rows,t=now):
            return history_cadence.slow_history_feeds(t,lambda:{"usage":{"recent":rows}},"cycle_collect")
        for change in ({"worker":"sector_directory"},{"route":"other"},{"outcome":"ok"},
                       {"transport":"dns"},{"outcome":"empty"},{"outcome":"in_flight"}):
            self.assertFalse(check(recent+[event("index_daily",3,**change)]))
        self.assertFalse(check([event("index_daily",905),*recent[1:],event("index_daily",3)]))
        recent.extend([event("index_daily",90,transport="read_timeout"),event("daily",3,outcome="ok")])
        self.assertEqual(check(recent),{"index_daily"})
        self.assertFalse(check(recent,now+timedelta(seconds=150)))
        self.assertFalse(check(recent+[event("index_daily",2,outcome="ok")]))
        self.assertFalse(check(recent+[{},"bad"]))
        reader=unittest.mock.Mock()
        self.assertFalse(history_cadence.slow_history_feeds(now.replace(hour=15),reader,"cycle_collect"))
        reader.assert_not_called()

    def test_publishing_and_exchange_hours_remain_protected(self):
        day=datetime(2026,12,21,19,35,7,tzinfo=timezone(timedelta(hours=8)))
        for hour,minute in ((19,30),(20,58),(21,45),(22,0),(2,0),(8,29)):
            t=day.replace(hour=hour,minute=minute)
            self.assertEqual(collect.archive_interval(t),3)
            self.assertEqual(collect.archive_interval(t,publishing=True),6)
        for hour,minute in ((8,30),(9,32),(12,22),(16,30),(18,5),(19,22),
                            (19,59),(20,18),(20,29),(21,8),(21,59)):
            self.assertEqual(collect.archive_interval(day.replace(hour=hour,minute=minute)),6)

    def test_stock_minutes_yield_for_one_release_outside_relay_lock(self):
        self.assertEqual(len(history_cadence.SECTOR_RELEASES),2)
        for slot in history_cadence.SECTOR_RELEASES:
            d=datetime(2026,12,21,slot.hour,slot.minute,tzinfo=timezone(timedelta(hours=8)))
            for offset,pause in ((-9,0),(-8,26),(-1,19),(3,15),(17.75,.25),(18,0),(60,0)):
                self.assertEqual(history_cadence.release_window_delay(d+timedelta(seconds=offset)),pause)
        self.assertEqual(history_cadence.release_window_delay(datetime(2026,12,21,12,9)),0)

    def test_archive_refuses_to_use_last_three_slots(self):
        gate.finish_request("daily",self.first,"ok",256)
        t=datetime.fromtimestamp(self.now.return_value,timezone(timedelta(hours=8)))
        request_policy.set_limit(4)
        client=collect.ArchiveClient("",{"min_interval_seconds":3},t)
        with patch.object(collect,"shanghai_now",return_value=t),\
                patch.object(collect,"archive_blocked",return_value=False),\
                patch.object(collect,"archive_interval",return_value=3):
            with self.assertRaises(collect._Failure):
                client.reserve("daily",{"primary":True,"bulk":True})
            request_policy.set_limit(5)
            self.assertIsNotNone(client.reserve("daily",{"primary":True,"bulk":True}))
