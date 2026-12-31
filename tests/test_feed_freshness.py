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
    import company_announcements as disclosures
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

    def test_same_tick_rewrite_and_subsequent_stable_cache(self):
        path = self.put("observations", {"value":1})
        # Model two same-length writes sharing the same kernel clock tick.
        sample = (1,2,path.stat().st_size,900,1000)
        extract = lambda p:p["value"]
        with patch("feed_freshness.file_version", return_value=sample), \
             patch("public_snapshot_db.time_ns", side_effect=[1200,1400,40_000_000,41_000_000]):
            self.assertEqual(self.check.read("observations",extract),1)
            self.put("observations", {"value":2})
            self.assertEqual(self.check.read("observations",extract),2)
            self.assertEqual(self.check.read("observations",extract),2)
            self.assertEqual(self.check.read("observations",lambda p:self.fail("cache miss")),2)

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

    def test_exchanges_do_not_hide_a_stalled_or_truncated_board(self):
        fresh = dict(price=2,quote_timestamp=self.now+"T09:59:55+08:00")
        self.put("quote-output/stock-quotes",dict(stocks=[fresh]))
        catalog = {"600001.SH":"A", "600002.SH":"B", "000001.SZ":"C", "920100.BJ":"D"}
        self.put("sector-directory/stock-names",catalog)
        file = "quote-output/board-stock-quotes"
        valid = dict(fresh,id="600001.SH")
        late = dict(fresh,id="000001.SZ",quote_timestamp=self.now+"T09:57:50+08:00")
        thin = dict(late,id="920100.BJ")
        rows = [valid,valid,dict(valid,price=0),late,thin,None,dict(id="meta.SH")]
        self.put(file,dict(stocks=rows))
        status = self.rows("10:00")
        self.assertEqual(status["股票"]["status"],"ready")
        self.assertEqual(status["沪市股票"]["status"],"late")
        self.assertEqual((status["沪市股票"]["fresh"],status["沪市股票"]["total"]),(1,2))
        self.assertEqual(status["深市股票"]["status"],"late")
        self.assertEqual(status["北交所股票"]["status"],"ready")
        self.assertEqual(self.rows("10:02")["北交所股票"]["status"],"late")
        self.put(file,dict(stocks=[valid,dict(valid,id="600002.SH"),dict(valid,id="000001.SZ")]))
        recovered = self.rows("10:00")
        self.assertEqual(recovered["沪市股票"]["status"],"ready")
        self.assertEqual(recovered["深市股票"]["status"],"ready")
        self.assertEqual(recovered["北交所股票"]["status"],"missing")
        self.assertNotIn("北交所股票",self.rows("11:32"))
        self.assertEqual(self.rows("13:00")["沪市股票"]["status"],"warming")

    def test_closing_auction_keeps_only_the_last_continuous_window(self):
        def observed(clock):
            return dict(quote_timestamp=self.now+"T"+clock+"+08:00",price=1)
        self.put("quote-output/live-quotes",dict(market=[observed("14:57:03")]))
        self.put("quote-output/board-stock-quotes",dict(stocks=[
            dict(observed("14:56:31"),id="000001.SZ"),
            dict(observed("14:54:59"),id="600001.SH"),
            dict(observed("15:00:00"),id="920001.BJ")]))
        self.put("quote-output/etf-liquidity",dict(items={
            "510123.SH":dict(quote=dict(price=1,as_of=self.now+"T14:56:02+08:00"))}))
        self.put("research-reports/collection",dict(last_success=self.now+"T14:55:00+08:00"))
        result = self.rows("14:59:59")
        self.assertEqual(result["A 股指数"]["status"],"ready")
        self.assertEqual(result["深市股票"]["status"],"ready")
        self.assertEqual(result["沪市股票"]["status"],"late")
        self.assertEqual(result["北交所股票"]["status"],"missing")
        self.assertEqual(result["沪市场内基金"]["status"],"ready")
        self.assertEqual(result["研报采集"]["status"],"late")
        self.assertNotIn("深市股票",self.rows("15:00"))

    def test_news_freshness_is_the_checked_window_not_article_age(self):
        file = "request-usage/public-news"
        path = self.put(file,dict(collector={"latest_checked_end":self.now+"T08:57:00+08:00"}))
        self.assertEqual(self.rows("09:00")["资讯窗口"]["status"],"ready")
        self.assertEqual(self.rows("09:09")["资讯窗口"]["status"],"late")
        path.write_text("{")
        self.assertEqual(self.rows("09:09")["资讯窗口"]["status"],"missing")
        self.assertEqual(self.rows("09:09")["基金估值目录"]["expected"],"2026-12-28")
        self.assertEqual(self.rows("22:12")["基金估值目录"]["expected"],self.now)

    def test_announcement_clock_excludes_summary_rewrites_and_prior_day_backfills(self):
        path = self.state/"quote-output/company-announcements.json"
        path.parent.mkdir()
        at = datetime.fromisoformat(self.now+"T09:40:00+08:00")
        later = at.replace(minute=59)
        saved = {"2026-12-28":{"rows":[{"id":"prior","date":"2026-12-28"}],"checked_at":later.timestamp()},
                 self.now:{"rows":[],"checked_at":at.timestamp(),"head_checked_at":at.timestamp()}}
        disclosures.publish_announcements(path,saved,"2026-12-28",later)
        packet = json.loads(path.read_bytes())
        self.assertEqual(packet["generated_at"],later.isoformat())
        self.assertEqual(packet["collection_checked_at"],at.isoformat())
        self.assertEqual(self.rows("10:00")["公告采集"]["status"],"late")
        del saved[self.now]["head_checked_at"]
        disclosures.publish_announcements(path,saved,"2026-12-28",later)
        self.assertEqual(self.rows("10:00")["公告采集"]["status"],"missing")

    def test_full_disclosure_walk_shares_off_hours_with_idle_collection(self):
        now=datetime.fromisoformat(self.now+"T15:03:28+08:00")
        old={self.now:dict(complete=True,timestamp_schema=disclosures.TIMESTAMP_SCHEMA)}
        slots=list(range(3,60,5))
        self.assertEqual([m for m in slots if not disclosures.head_only(now.replace(minute=m),False,old)],[3,33])
        self.assertFalse(disclosures.head_only(now.replace(minute=13),False,{}))
        self.assertFalse(disclosures.head_only(now.replace(minute=43),False,{self.now:{"complete":False}}))
        self.assertTrue(disclosures.head_only(now.replace(minute=8),False,{}))
        self.assertTrue(disclosures.head_only(now.replace(hour=14,minute=32),True,{}))

    def test_announcement_transport_error_keeps_receipt_but_a_valid_empty_poll_advances(self):
        public = self.state/"quote-output/company-announcements.json"
        public.parent.mkdir()
        private = self.state/"internal.json"
        at = datetime.fromisoformat(self.now+"T09:40:00+08:00")
        later = at.replace(minute=59)
        with patch.object(disclosures,"primary_token",return_value="unused"), patch.object(disclosures,"relay_client") as client:
            request = client.return_value.__enter__.return_value.request
            request.return_value = []
            disclosures.collect_announcements(private,public,None,at,quick=True)
            before = public.read_bytes(),private.read_bytes()
            request.side_effect = disclosures._Failure("timeout")
            disclosures.collect_announcements(private,public,None,later,quick=True)
            self.assertEqual((public.read_bytes(),private.read_bytes()),before)
            self.assertEqual(self.rows("10:00")["公告采集"]["status"],"late")
            request.side_effect = None
            disclosures.collect_announcements(private,public,None,later,quick=True)
            self.assertEqual(self.rows("10:00")["公告采集"]["status"],"ready")
            self.assertEqual(json.loads(public.read_bytes())["announcement_count"],0)

    def test_announcement_pagination_recovers_gaps_without_losing_a_good_head(self):
        public = self.state/"quote-output/company-announcements.json"
        public.parent.mkdir()
        private = self.state/"internal.json"
        at = datetime.fromisoformat(self.now+"T09:40:00+08:00")
        old = {"id":"old","title":"已有公告","date":self.now}
        new = {"id":"new","title":"新公告","date":self.now}
        private.write_text(json.dumps({self.now:dict(rows=[old],checked_at=at.timestamp(),complete=True)}))
        with patch.object(disclosures,"primary_token",return_value="unused"), patch.object(disclosures,"relay_client") as client, \
             patch.object(disclosures,"PAGE_SIZE",1), patch.object(disclosures,"normalized",side_effect=lambda row,day:row), \
             patch.object(disclosures,"collection_days",return_value=[at.date()]):
            request = client.return_value.__enter__.return_value.request
            request.return_value = [old]
            disclosures.collect_announcements(private,public,None,at,quick=True)
            self.assertTrue(json.loads(public.read_bytes())["collection_complete"])
            request.return_value = [new]
            disclosures.collect_announcements(private,public,None,at,quick=True)
            self.assertFalse(json.loads(public.read_bytes())["collection_complete"])
            request.side_effect = [[new],disclosures._Failure("timeout")]
            disclosures.collect_announcements(private,public,None,at)
            packet = json.loads(public.read_bytes())
            self.assertFalse(packet["collection_complete"])
            self.assertEqual({row["id"] for row in packet["announcements"]},{"old","new"})
            self.assertEqual(packet["collection_checked_at"],at.isoformat())
            request.side_effect = [[new],[old],[]]
            disclosures.collect_announcements(private,public,None,at)
            self.assertTrue(json.loads(public.read_bytes())["collection_complete"])

    def test_report_checks_overnight_and_weekend_gap(self):
        file = "research-reports/collection"
        self.put(file,dict(last_success="2026-12-28T23:37:01+08:00"))
        self.assertEqual(self.rows("00:31")["研报采集"]["status"],"ready")
        self.assertEqual(self.rows("00:49")["研报采集"]["status"],"late")
        self.put(file,dict(last_success="2026-12-27T09:22:01+08:00"))
        self.assertEqual(self.rows("11:43","2026-12-27")["研报采集"]["status"],"ready")
        self.assertEqual(self.rows("11:58","2026-12-27")["研报采集"]["status"],"late")
        self.put(file,dict(last_success=self.now+"T09:24:01+08:00"))
        self.assertEqual(self.rows("09:30")["研报采集"]["status"],"warming")
        self.assertEqual(self.rows("09:35")["研报采集"]["status"],"late")

    def test_separate_venues_and_partial_policy_update(self):
        self.put("quote-output/etf-liquidity",dict(items={
            "510123.SH":dict(quote=dict(price=2,as_of=self.now+"T09:59:55+08:00")),
            "159123.SZ":dict(quote=dict(price=2,as_of=self.now+"T09:48:01+08:00"))}))
        policy = {k:dict(last_success=self.now+"T09:17:58+08:00") for k in
                  ("主数据源政策库","中国政府网","国家发展改革委","中国人民银行","中国证监会")}
        file = "quote-output/policy-watch"
        self.put(file,dict(sources=policy))
        result = self.rows("10:00")
        self.assertEqual(result["沪市场内基金"]["status"],"ready")
        self.assertEqual(result["深市场内基金"]["status"],"late")
        self.assertEqual(result["政策采集"]["status"],"ready")
        del policy["中国人民银行"]
        self.put(file,dict(sources=policy))
        result = self.rows("10:00")["政策采集"]
        self.assertEqual((result["status"],result["fresh"],result["total"]),("late",4,5))
        self.assertNotIn("政策采集",self.rows("03:22"))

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

    def test_daily_indices_wait_separately_from_complete_exchange_minutes(self):
        path = "quote-output/daily-market"
        def bar(day):
            return dict(date=day, close=12, change_pct=0, complete=True)
        codes = ("DJI","SPX","IXIC")
        ticks = {k:dict(points=[["2026-12-28T16:00:00-05:00",120]]) for k in codes}
        candles = {k:{"history":[bar("2026-12-28")]} for k in codes}
        candles["SPX"]["history"] = [bar("2026-12-24"), bar("2026-12-29"),
            dict(bar("2026-12-28"),complete=False),dict(bar("2026-12-28"),change_pct=None),
            dict(bar("2026-12-28"),close=0),dict(bar("2026-12-28"),close=True),
            bar("2026-12-27"),bar("2026-12-25"),bar("2026-12-2/"),None]
        self.put(path,dict(global_indices=candles,global_intraday=ticks))
        r=self.rows("05:05")
        self.assertEqual(r["美股盘末分时"]["status"],"ready")
        daily=r["美股正式日线"]
        self.assertEqual((daily["fresh"],daily["total"],daily["latest"],daily["expected"]),
                         (2,3,"2026-12-24","2026-12-28"))
        self.assertEqual(self.rows("12:24")["美股正式日线"]["status"],"warming")
        self.assertEqual(self.rows("12:25")["美股正式日线"]["status"],"late")
        candles["SPX"]["history"].insert(0,bar("2026-12-28"))
        ticks["DJI"]["points"]=[None]
        self.put(path,dict(global_indices=candles,global_intraday=ticks,trade_date=self.now))
        r=self.rows("12:26")
        self.assertEqual(r["美股正式日线"]["status"],"ready")
        self.assertEqual(r["日线"]["status"],"ready")
        self.assertIn("港股正式日线",r)

    def test_official_close_deadlines_respect_holidays_and_early_closes(self):
        self.assertEqual(self.rows("12:25","2026-12-26")["美股正式日线"]["expected"],"2026-12-24")
        self.assertEqual(self.rows("02:02","2026-12-25")["美股正式日线"]["expected"],"2026-12-24")
        self.assertEqual(self.rows("02:02","2026-12-25")["美股正式日线"]["status"],"warming")
        self.assertEqual(self.rows("12:26","2026-12-25")["美股正式日线"]["status"],"missing")
        self.assertEqual(self.rows("23:29")["港股正式日线"]["status"],"warming")
        self.assertEqual(self.rows("23:30")["港股正式日线"]["status"],"missing")
        hk = {k:{"history":[dict(date=self.now,complete=True,close=9,change_pct=-.05)]}
              for k in ("HSI","HKTECH","HKAH")}
        self.put("quote-output/daily-market",dict(global_indices=hk,global_intraday=[]))
        self.assertEqual(self.rows("23:31")["港股正式日线"]["status"],"ready")
        self.assertEqual(self.rows("23:31")["美股正式日线"]["status"],"missing")

    def test_overseas_final_minute_uses_each_exchange_clock_and_the_slowest_series(self):
        path = "quote-output/daily-market"
        entries = {k:dict(points=[["2026-12-28T15:59:00-05:00",1]]) for k in ("SPX","IXIC","DJI")}
        self.put(path,dict(global_intraday=entries))
        self.assertEqual(self.rows("05:01")["美股盘末分时"]["status"],"warming")
        for code in ("SPX","IXIC"):
            entries[code]["points"]=[["2026-12-28T16:00:00-05:00",2]]
        self.put(path,dict(global_intraday=entries))
        r=self.rows("05:05")["美股盘末分时"]
        self.assertEqual((r["fresh"],r["status"],r["latest"]),(2,"late",self.now+"T04:59+08:00"))
        entries["DJI"]=entries["SPX"]
        self.put(path,dict(global_intraday=entries))
        self.assertEqual(self.rows("06:00")["美股盘末分时"]["status"],"ready")
        self.assertNotIn("美股盘末分时",self.rows("13:00"))
        self.assertNotIn("美股盘末分时",self.rows("05:30","2026-12-26"))
        for day,hour in (("2026-12-29",16),("2026-12-24",12)):
            data={k:dict(points=[[f"{day}T{hour}:{mm:02d}:00+08:00",3]])
                  for k,mm in zip(("HSI","HKTECH","HKAH"),(10,8,0))}
            self.put(path,dict(global_intraday=data))
            self.assertNotIn("港股盘末分时",self.rows("11:59",day))
            self.assertEqual(self.rows(f"{hour}:03",day)["港股盘末分时"]["fresh"],1)
            self.assertEqual(self.rows(f"{hour}:11",day)["港股盘末分时"]["status"],"ready")
        self.assertNotIn("港股盘末分时",self.rows("12:05"))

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
        fast = fund_filters.presets(screen)
        self.assertEqual(len(fast["facts"]),1)
        self.assertEqual(fast["facts"][0][7],[10000,0])
        self.assertEqual(fast["rows"][0][0],"123456.OF")
        self.assertEqual(sum(row[1] for row in fast["groups"]),2)
        self.assertIn(["场内基金",1,["premium_pct"],"债券型"],fast["groups"])
        self.assertIn(["场外公募",1,["money_annual_pct"],"货币型"],fast["groups"])
        self.assertEqual(fund_filters.presets(partial)["rows"],[])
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
