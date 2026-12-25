"""Actual server publication updates, independent of API status and page views."""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from quote_cadence import Cadence


DAY="2026-12-15"


def stamp(clock,day=DAY):
    return f"{day}T{clock}+08:00"


def second(clock,day=DAY):
    return datetime.fromisoformat(stamp(clock,day)).timestamp()


def ticker(clock,code="600000.SH",day=DAY):
    return dict(id=code,price=10.23,quote_timestamp=stamp(clock,day),timestamp_quality="source_reported")


def feed(*items,day=DAY,**extra):
    return dict(trade_date=day,stocks=items,source="sxdata_relay",**extra)


class CadenceTest(unittest.TestCase):
    def setUp(self):
        self.meter=Cadence()

    def record(self,seen,written,day=DAY):
        self.meter.observe("board-stock-quotes",feed(ticker(seen,day=day),day=day),second(written,day))

    def test_advancing_time_counts_even_same_price_but_a_repeat_or_regression_does_not(self):
        for source,ready in (("09:30:00","09:30:05"),("09:30:30","09:30:35"),("09:30:30","09:31:01"),
                             ("09:30:08","09:31:04"),("09:31:26","09:31:35"),("09:32:15","09:32:40")):
            self.record(source,ready)
        data=self.meter.summary()
        self.assertEqual(data["day"],DAY)
        self.assertNotIn("600000",json.dumps(data))
        only,=data["groups"]
        self.assertEqual((only["updates"],only["pairs"],only["median"],only["p95"],only["within60"],only["lag90"]),
                         (4,3,60,65,66.67,25))

    def test_prior_day_lunch_break_future_and_restart_never_create_intervals(self):
        self.record("11:30:00","11:30:19")
        self.record("11:30:05","12:01:00")
        self.record("11:30:10","13:00:01")
        self.record("13:00:15","13:00:14")
        self.record("13:00:30","13:00:35")
        only,=self.meter.summary()["groups"]
        self.assertIsNone(only["median"])
        self.assertIsNone(only["within60"])
        self.assertEqual((only["pairs"],only["updates"]),(0,2))
        self.record("09:30:01","09:30:07","2026-12-16")
        self.assertEqual(self.meter.summary()["groups"][0]["updates"],1)
        self.record("13:00:00","13:00:03","2026-12-19")
        self.assertEqual(self.meter.summary()["day"],"2026-12-16")
        self.assertIsNone(Cadence().summary())

    def test_sessions_split_by_publication_time_and_do_not_count_the_break(self):
        for tick,ready in (("09:30:00","09:30:02"),("09:59:18","09:59:29"),("09:59:59","10:00:00"),
                          ("11:30:00","11:30:43"),("13:00:05","13:00:13"),("13:00:38","13:00:44")):
            self.record(tick,ready)
        result=self.meter.summary()
        samples={k:(a["updates"],a["pairs"]) for k,(a,) in result["periods"].items()}
        self.assertEqual(samples,dict(opening=(2,1),morning=(4,3),afternoon=(2,1)))
        self.assertEqual(result["groups"][0]["pairs"],4)
        self.assertEqual(result["periods"]["afternoon"][0]["median"],31)
        self.assertNotIn("600000",json.dumps(result))

    def test_latest_timestamps_age_without_new_files_and_reset_at_lunch(self):
        self.meter.observe("board-stock-quotes",feed(ticker("09:30:00"),ticker("09:30:28","600100.SH")),
                           second("09:30:33"))
        def watched(at):
            return self.meter.summary(second(at))["groups"][0]
        self.assertEqual((watched("09:31:00")["fresh60"],watched("09:31:00")["monitored"]),(2,2))
        self.assertEqual(watched("09:31:06")["fresh60"],1)
        self.assertEqual(watched("09:31:29")["fresh60"],0)
        self.assertNotIn("fresh60",watched("12:31:29"))
        self.assertNotIn("fresh60",watched("13:00:00"))
        self.record("13:00:00","13:00:05")
        self.assertEqual((watched("13:00:05")["monitored"],watched("13:00:05")["fresh60"]),(1,1))

    def test_only_aggregates_survive_restart_no_duplicate_tick_and_no_restart_pair(self):
        from request_usage import write_snapshot
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"cadence.json"
            self.meter=Cadence(path)
            self.record("09:30:00","09:30:05")
            self.record("09:30:30","09:30:35")
            def fail(*args):
                raise OSError
            self.assertFalse(self.meter.save(fail))
            self.assertTrue(self.meter.save(write_snapshot))
            self.assertNotIn("600000",path.read_text())
            self.assertTrue(self.meter.save(fail))
            prev=self.meter.summary()
            self.meter=Cadence(path)
            self.record("09:30:30","09:30:37")
            self.assertEqual(self.meter.summary(),prev)
            self.record("09:32:01","09:32:09")
            self.record("09:32:31","09:32:40")
            current=self.meter.summary()["groups"][0]
            self.assertEqual((current["updates"],current["pairs"],current["p95"]),(4,2,31))
            self.record("09:32:31","09:32:40","2026-12-16")
            self.assertEqual(self.meter.summary()["groups"][0]["updates"],1)
            saved=json.loads(path.read_text())
            saved["groups"]["universe"]["gaps"]["30"]=-99
            path.write_text(json.dumps(saved))
            self.assertIsNone(Cadence(path).summary())

    def test_indices_sectors_core_estimates_and_etf_keep_different_clocks(self):
        t="09:31:00"
        quote=ticker(t)
        data=feed(quote,ticker(t,"600100.SH"),dict(ticker(t,"600200.SH"),stale=True),
                  core_stock_ids=["600000.SH","600200.SH"],board_estimates=[
                      dict(id="801750.SI",basis="constituent_estimate",quote_timestamp=stamp(t),change_pct=-.04)])
        self.meter.observe("stock-quotes",data,second("09:31:04"))
        self.meter.observe("live-quotes",feed(market=[quote],sectors=[quote]),second("09:31:03"))
        self.meter.observe("sector-quotes",feed(sectors=[quote]),second("09:31:06"))
        self.meter.observe("etf-liquidity",dict(source="rt_etf_k",trade_date=DAY,
            items={"512000.SH":{"volume":{"value":0,"as_of":stamp(t)}}}),second("09:31:07"))
        self.assertEqual({m["group"]:m["updates"] for m in self.meter.summary()["groups"]},
                         dict(indices=1,industry=1,core=1,estimated=1,sector=1,etf=1))

    def test_etf_active_is_a_subset_that_keeps_slow_updates(self):
        def add(time,at):
            def item(amount,date):
                return dict(volume=dict(value=10,as_of=stamp(time)),
                            amount=dict(value=amount,unit="元",as_of=stamp(date)))
            self.meter.observe("etf-liquidity",dict(source="rt_etf_k",trade_date=DAY,items={
                "fast":item(1e8,time), "small":item(9e7,time), "wrong_day":item(1e9,"09:29:02")}),second(at))
        add("09:37:02","09:37:03")
        add("09:37:02","09:38:03")
        add("09:40:02","09:40:03")
        groups={r["group"]:r for r in self.meter.summary()["groups"]}
        self.assertEqual(groups["etf"]["pairs"],3)
        self.assertEqual(groups["etf_active"]["pairs"],1)
        self.assertEqual(groups["etf_active"]["p95"],180)

    def test_ths_counts_only_advancing_publications_with_qualified_constituent_coverage(self):
        def observe(tick,at,source="sxdata_board_summary",n=8):
            row=dict(quote_at=stamp(tick),total_count=10,quoted_count=n,change_pct=0.)
            self.meter.observe("board-live-summary",dict(source=source,trade_date=DAY,
                items={"880001.TI":row,"880002.TI":{**row,"quoted_count":4},
                       "880003.TI":{**row,"quoted_count":11},"880004.TI":{**row,"change_pct":None},
                       "801820.SI":row}),second(at))
        observe("09:30:00","09:30:11",n=7)
        observe("09:30:07","09:30:14",source="wrong")
        self.assertIsNone(self.meter.summary())
        observe("09:30:15","09:30:18")
        observe("09:30:15","09:30:28")
        observe("09:30:50","09:30:53")
        row,=self.meter.summary(second("09:31:05"))["groups"]
        self.assertEqual([row[k] for k in ("group","pairs","p95","fresh60","monitored","updates")],
                         ["ths",1,35,1,1,2])

    def test_measurement_is_based_on_file_time_not_reader_time(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            path=root/"board-stock-quotes.json"
            for tick,ready,poll in (("09:30:00","09:30:06","09:30:15"),("09:30:30","09:30:36","09:30:37")):
                path.write_text(json.dumps(feed(ticker(tick))))
                at=second(ready)
                os.utime(path,(at,at))
                data=self.meter.scan(root,second(poll))
                self.assertEqual(self.meter.scan(root,second(poll)+1),data)
            self.assertEqual(data["groups"][0]["median"],30)
            self.assertEqual(data["groups"][0]["lag90"],6)
            path.write_text("{")
            os.utime(path,(at,at))
            self.assertEqual(self.meter.scan(root,at+1),data)
            path.write_text(json.dumps(feed(ticker("09:30:31"))))
            os.utime(path,(at,at))
            self.assertIsNone(Cadence().scan(root,at+60))
