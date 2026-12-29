from datetime import datetime
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys,"path",[str(ROOT / "deploy/tencent-preview"),*sys.path]):
    import relay_common
    import fund_filters
    import request_usage
    from feed_freshness import FeedFreshness


class FeedTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.check = FeedFreshness(self.state)
        self.now = "2026-12-29"

    def put(self,name,data):
        path = self.state / (name + ".json")
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def rows(self,hhmm,day=None):
        stamp = datetime.fromisoformat((day or self.now)+"T"+hhmm+"+08:00")
        return {item["name"]:item for item in self.check.scan(stamp)}

    def test_inactive_sessions_and_a_stopped_source_with_a_new_file(self):
        for hour in ("08:00","11:30","12:59","15:00"):
            self.assertNotIn("A 股指数",self.rows(hour))
        self.assertNotIn("股票",self.rows("10:00","2026-12-27"))
        self.assertEqual(self.rows("09:30")["股票"]["status"],"warming")
        file = "quote-output/stock-quotes"
        valid = dict(price=1,quote_timestamp=self.now+"T09:59:40+08:00")
        old = {**valid,"quote_timestamp":self.now+"T09:30:19+08:00"}
        self.put(file,dict(generated_at=self.now+"T10:00:00+08:00",stocks=[valid,old,old,old]))
        self.assertEqual(self.rows("10:00")["股票"]["status"],"late")
        self.put(file,dict(stocks=[valid,valid,valid,dict(valid,price=-1)]))
        self.assertEqual(self.rows("10:00")["股票"]["fresh"],3)
        self.assertEqual(self.rows("10:03")["股票"]["status"],"late")
        self.put(file,dict(stocks=[dict(valid,quote_timestamp=self.now+"T10:05:00+08:00")]))
        self.assertEqual(self.rows("10:00")["股票"]["status"],"missing")

    def test_news_freshness_is_the_checked_window_not_article_age(self):
        file = "request-usage/public-news"
        path = self.put(file,dict(collector={"latest_checked_end":self.now+"T08:57:00+08:00"}))
        self.assertEqual(self.rows("09:00")["资讯窗口"]["status"],"ready")
        self.assertEqual(self.rows("09:09")["资讯窗口"]["status"],"late")
        path.write_text("{")
        self.assertEqual(self.rows("09:09")["资讯窗口"]["status"],"missing")
        self.assertEqual(self.rows("09:09")["基金估值目录"]["expected"],"2026-12-28")
        self.assertEqual(self.rows("22:12")["基金估值目录"]["expected"],self.now)

    def test_new_york_day_and_stalled_constituent(self):
        data = {code:dict(points=[["2026-12-28T12:59:00-05:00",2.3]]) for code in ["DJI","SPX","IXIC"]}
        file = "quote-output/daily-market"
        self.put(file, dict(trade_date="2026-12-28",global_intraday=data))
        rows = self.rows("02:00")
        self.assertEqual(rows["美股指数"]["status"],"ready")
        self.assertEqual(rows["日线"]["status"],"ready")
        data.pop("IXIC")
        self.put(file,dict(trade_date="2026-12-28",global_intraday=data))
        self.assertEqual(self.rows("02:00")["美股指数"]["status"],"late")
        self.assertNotIn("美股指数",self.rows("06:00"))

    def test_watchdog_pings_only_from_the_unit_process_and_is_throttled(self):
        with patch.dict(os.environ,dict(NOTIFY_SOCKET="@test",WATCHDOG_USEC="180000000",
                                       WATCHDOG_PID=str(os.getpid()))),patch.object(relay_common.socket,"socket") as sender:
            watch = relay_common.Watchdog()
            watch.tick()
            watch.tick()
            sender.return_value.__enter__.return_value.sendto.assert_called_once_with(b"WATCHDOG=1","\x00test")
            os.environ["WATCHDOG_PID"]="0"
            relay_common.Watchdog().tick()
            self.assertEqual(sender.call_count,1)

    def test_share_class_identity_and_nav_reference(self):
        self.put("request-usage/public-funds",dict(funds=[dict(code="123456.SH",manager="甲",tags=[dict(type="bond")])]))
        self.put("request-usage/public-otc-funds",dict(funds=[dict(code="123456.OF",manager="乙",category="货币型")]))
        versions = fund_filters.versions(self.state)
        self.put("quote-output/money-fund-yields",dict(schema=1,source="csrc_eid",items={
            "123456.OF":dict(day=self.now,annual_pct=0,shares=10000,income=0),"123456.SH":dict(day=self.now,annual_pct=100)}))
        self.assertNotEqual(versions,fund_filters.versions(self.state))
        cash_versions = fund_filters.versions(self.state)
        self.put("quote-output/fund-valuations/liquidity",dict(schema_version=1,items={
            "fund:123456.OF":dict(float_shares=dict(value=123,unit="份",as_of=self.now)),
            "fund:123456.SH":dict(volume=dict(value=0,unit="份",as_of=self.now))}))
        self.assertNotEqual(cash_versions,fund_filters.versions(self.state))
        a = dict(kind="fund",code="123456.OF",metrics={"unit_nav":dict(value=1,as_of=self.now)})
        b = dict(kind="fund",code="123456.SH",metrics={"premium_pct":dict(value=0,as_of=self.now)})
        packet = dict(schema_version=1,items=[a,b])
        screen = fund_filters.attributes(self.state,request_usage.valuation_screen(packet,"fund"),packet,through=self.now)
        future = fund_filters.attributes(self.state,request_usage.valuation_screen(packet,"fund"),packet,through="2026-12-28")
        self.assertEqual(future["rows"][0][4],{})
        self.assertEqual(len(future["facts"][0]),3)
        self.assertEqual(screen["rows"][0][4],{"money_annual_pct":[0,None,self.now]})
        self.assertEqual(screen["facts"][0][3],1)
        primary = request_usage.primary_screen(screen,"fund")
        self.assertEqual(len(primary["rows"]),1)
        self.assertEqual(set(primary["rows"][0][4]),{"premium_pct"})
        self.assertEqual(primary["labels"][primary["facts"][0][1]],"甲")
        self.assertEqual(primary["categories"]["场外公募"],["货币型"])
        self.assertTrue(primary["projected_flows"])
        self.assertEqual(screen["facts"][0][7],[10000,0])
        self.assertEqual(screen["facts"][0][6][1],123)
        self.assertEqual(primary["facts"][0][6][1],0)
        self.assertEqual(primary["labels"][primary["facts"][0][6][0]],"volume")
        self.assertIsNone(primary["facts"][0][3])
        self.put("quote-output/money-fund-yields",dict(schema=1,source="csrc_eid",items={
            "123456.OF":dict(day=self.now,annual_pct=None,shares=10000,income=0)}))
        partial = fund_filters.attributes(self.state,request_usage.valuation_screen(packet,"fund"),packet,through=self.now)
        self.assertEqual(partial["facts"][0][7],[10000,0,self.now])
        self.assertNotIn("money_annual_pct",partial["rows"][0][4])

    def test_precise_success_clock_is_not_advanced_on_timeout(self):
        from pipeline import data_service as gate
        with patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE":str(self.state/"gate.json")}), \
                patch.object(gate.time,"time",return_value=10000) as tick:
            event=gate.reserve_request("rt_k",6,9)[3]
            gate.finish_request("rt_k",event,"ok",230)
            tick.return_value=10030
            event=gate.reserve_request("rt_k",6,9)[3]
            gate.finish_request("rt_k",event,"transport_error",8999)
            self.assertEqual(gate.request_usage()["apis"]["rt_k"]["last_success_at"],10000)
