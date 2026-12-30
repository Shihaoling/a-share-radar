from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'deploy/tencent-preview')]
from asset_research import ResearchStore
from intraday_chart import archive_heat, relative_changes
from relay_quotes import publish

NOW=datetime.fromisoformat('2026-11-19T12:10:00+08:00')


class IntradayChartTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.store=ResearchStore(root,root/'public',root/'runtime')

    def test_expiry_is_bounded_by_symbol_and_keeps_cutoff(self):
        with closing(self.store.db()) as db, db:
            db.executemany("INSERT INTO chart_points VALUES(?,?,?,?,?,?)",
                           [(kind, code, day, "10:00",day+"T10:00:00+08:00", 10.)
                            for kind, code in (("stock","000001.SZ"), ("stock","000002.SZ"), ("sector","000001.SZ"))
                            for day in ("2026-11-08","2026-11-09","2026-11-10")])
        self.store.intraday.expire(NOW, batch=1)
        with closing(self.store.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chart_points").fetchone()[0],8)
        self.store.intraday.expire(NOW)
        with closing(self.store.db()) as db:
            self.assertEqual(tuple(db.execute("SELECT count(*),min(day) FROM chart_points").fetchone()), (6,"2026-11-09"))
        self.assertIsNone(self.store.intraday.cleanup_after)

    def test_confirmed_session_precedes_later_tick_without_changing_disk(self):
        from stock_minute_recovery import SCHEMA,MINUTES
        day,code="2026-11-19","000001.SZ"
        stamp=day+"T09:31:47+08:00"
        close=NOW.replace(hour=16)
        q=dict(quote_date=day,quote_timestamp=day+"T15:00:23+08:00",price=12.33)
        with closing(self.store.db()) as db, db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO chart_points VALUES('stock',?,?,?,?,?)",(code,day,stamp[:16],stamp,12.1))
            db.executemany("INSERT INTO stock_history_minutes VALUES(?,?,?,?)",[
                (day,code,m,12) for m in ("09:30",*MINUTES,"13:00")])
            db.execute("INSERT INTO stock_history_jobs VALUES(?,?,1,2,240,'complete')",(day,code))
            db.execute("INSERT INTO bars VALUES('stock',?,?,12,11.9,0,'daily')",(code,day))
            def read(now):
                return self.store.intraday.render(db,"stock",code,q,now)
            self.assertEqual(read(NOW)["points"],[[stamp,12.1]]) # future receipt, no look-ahead
            chart=read(close)
            self.assertEqual(len(chart["points"]),241)
            self.assertEqual(chart["minute_coverage"],dict(expected=240,observed=240,confirmed=240))
            self.assertEqual(chart["points"][1],[day+"T09:31:00+08:00",12])
            self.assertEqual(chart["points"][-1],[day+"T15:00:00+08:00",12])
            self.assertNotIn("13:00:",str(chart["points"]))
            self.assertEqual(db.execute("SELECT price FROM chart_points").fetchone()[0],12.1)
            db.execute("UPDATE bars SET close=13")
            self.assertEqual(read(close)["points"][0],[stamp,12.1])
            db.execute("UPDATE bars SET close=12")
            db.execute("DELETE FROM stock_history_minutes WHERE minute='13:45'")
            self.assertEqual(read(close)["minute_coverage"]["confirmed"],0)
            db.execute("UPDATE stock_history_jobs SET coverage=120")
            self.assertEqual(read(NOW)["minute_coverage"]["confirmed"],120)
            self.assertEqual(len(read(NOW)["points"]),121)
            self.assertEqual(read(close)["points"][-1][1],12.33)

    def test_early_curve_needs_all_minutes_and_independent_close_and_cannot_supplant_archive(self):
        import stock_opportunities as spare
        from stock_minute_recovery import SCHEMA,MINUTES
        t=NOW.replace(hour=15,minute=6)
        day,code=str(t.date()),"600000.SH"
        q=dict(quote_date=day,quote_timestamp=day+"T15:00:09+08:00",price=11)
        sample=[dict(ts_code=code,freq="1MIN",time=day+" "+m+":00",close=11) for m in ("09:30",*MINUTES)]
        with closing(self.store.db()) as db,db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO chart_points VALUES('stock',?,?,?,?,?)",
                       (code,day,day+"T09:31",day+"T09:31:47+08:00",12))
            def chart():
                return self.store.intraday.render(db,"stock",code,q,t)
            self.assertEqual(spare.repair(db,code,t,sample[:-1]),(239,238))
            self.assertEqual(chart()["minute_coverage"]["confirmed"],0)
            self.assertEqual(spare.repair(db,code,t,sample),(240,1))
            self.assertEqual(chart()["minute_source"],"rt_min_daily")
            self.assertEqual(chart()["points"][1][1],11)
            self.assertEqual(db.execute("select count(*) from stock_history_jobs").fetchone()[0],0)
            q["price"]=12
            self.assertNotIn("minute_source",chart())
            db.execute("INSERT INTO bars VALUES('stock',?,?,11,11,0,'daily')",(code,day))
            self.assertEqual(chart()["minute_source"],"rt_min_daily")
            db.executemany("INSERT INTO stock_history_minutes VALUES(?,?,?,?)",
                           [(day,code,m,11 if m=="15:00" else 10) for m in ("09:30",*MINUTES)])
            db.execute("INSERT INTO stock_history_jobs VALUES(?,?,1,2,240,'complete')",(day,code))
            self.assertEqual(chart()["minute_source"],"stk_mins")
            self.assertEqual(chart()["points"][1][1],10)

    def test_archives_source_heat_without_inventing_an_index_level(self):
        code='885864.TI'; path=self.store.out/'sector-heat-samples.json'
        base={'ts_code':code,'data_type':'概念板块','trade_date':'20261119'}
        rows=[{**base,'rank_time':'2026-11-19 10:30:00','pct_change':-1.2},
              {**base,'rank_time':'2026-11-19 11:00:00','pct_change':0.0},
              {**base,'rank_time':'2026-11-19 15:00:00','pct_change':8.0}]
        archive_heat(path,rows,{code},NOW,publish)
        with closing(self.store.db()) as db:
            chart=self.store.intraday.render(db,'sector',code,{},NOW)
        self.assertEqual(chart['measure'],'change_pct')
        self.assertEqual([p[1] for p in chart['points']],[-1.2,0.0])
        self.assertIsNone(chart['previous_close'])

    def test_local_capture_preserves_real_time_gaps_and_latest_sample_in_minute(self):
        code='000001.SZ'
        for stamp,price in [('10:05:04',12),('10:05:35',13),('10:08:17',12.5)]:
            q={'id':code,'quote_date':'2026-11-19','quote_timestamp':'2026-11-19T'+stamp+'+08:00','price':price}
            publish(self.store.out/'stock-quotes.json',{'stocks':[q]})
            self.store.intraday.capture(NOW)
        with closing(self.store.db()) as db:
            chart=self.store.intraday.render(db,'stock',code,q,NOW)
        self.assertEqual(chart['points'],[['2026-11-19T10:05:35+08:00',13],['2026-11-19T10:08:17+08:00',12.5]])

    def test_mainland_index_uses_the_same_later_real_quote_as_the_overview(self):
        day = NOW.date().isoformat()
        def point(clock, price):
            return [day+"T"+clock+"+08:00", price]
        def source(name, points, source="sxdata_relay"):
            publish(self.store.out/(name+".json"), dict(source=source, trade_date=day, series={"sh000001":points}))
        a, b, c = point("09:30:04", 100), point("09:30:36", 102), point("09:31:04", 101)
        source("today-intraday", [a, c])
        with closing(self.store.db()) as db:
            def chart():
                return self.store.intraday.render(db, "index", "000001.SH", {}, NOW)["points"]
            self.assertEqual(chart(), [a, c])
            source("overview-index-intraday", [b, point("14:00:05", 199)])
            self.assertEqual(chart(), [b, c])
            source("overview-index-intraday", [b], "unsupported")
            self.assertEqual(chart(), [a, c])

    def test_relative_strength_never_uses_a_future_or_distant_benchmark(self):
        day="2026-11-19"
        def at(hhmmss):return day+"T"+hhmmss+"+08:00"
        series=[[at("10:05:45"),102],[at("10:08:00"),99]]
        ref={"quote_date":day,"previous_close":100}
        bench=[[at("10:05:00"),101],[at("10:05:50"),150]]
        paired=relative_changes(series,100,False,ref,bench,day)
        self.assertEqual(len(paired),1)
        self.assertAlmostEqual(paired[0][1],1)
        self.assertEqual(relative_changes(series,None,False,ref,bench,day),[])

    def test_reference_index_tracks_its_own_observations_even_after_the_session_rolls(self):
        day = "2026-11-18"
        def tick(ts, value):
            return [f"{day}T{ts}+08:00", value]
        first = tick("09:30:30", 103)
        bar = tick("09:31:00", 105)
        quote = dict(quote_date=day, previous_close=100, quote_timestamp=day+"T09:32:01+08:00", price=104)
        publish(self.store.out/"today-intraday.json",
                {"trade_date":day, "series":{"sh000300":[tick("09:30:03", 100)]}})
        publish(self.store.out/"overview-index-intraday.json",
                {"source":"sxdata_relay", "trade_date":day, "series":{"sh000300":[first]}})
        publish(self.store.out/"minute-recovery.json",
                {"trade_date":"2026-11-19","previous_session":{"trade_date":day,"recovered":{"sh000300":[bar]}}})
        with closing(self.store.db()) as db:
            chart = self.store.intraday.render(db, "index", "000300.SH", quote, NOW)
            missing = self.store.intraday.render(db, "index", "000300.SH", {}, NOW)
        self.assertEqual(chart["points"], [first, bar, tick("09:32:01", 104)])
        self.assertEqual(chart["relative"], [[t, 0] for t, _ in chart["points"]])
        self.assertEqual(missing["relative"], [])

    def test_relative_keeps_earlier_ticks_and_uses_only_verified_asof_prices(self):
        day = "2026-11-18"
        def tick(ts, value):
            return [f"{day}T{ts}+08:00", value]
        other = [tick(ts, 100) for ts in ("09:30:05", "09:31:29", "09:32:01", "09:34:00", "09:36:05")]
        publish(self.store.out/"live-quotes.json", {"market":[
            dict(id="sh000300", price=188, previous_close=100, quote_date=day, quote_timestamp=day+"T09:36:06+08:00")]})
        publish(self.store.out/"today-intraday.json", {"trade_date":day, "series":{
            "sh000001":other, "sh000300":[tick("09:30:15", 100), tick("09:31:15", 101)]}})
        publish(self.store.out/"minute-recovery.json", {"trade_date":"2026-11-19","previous_session":{
            "trade_date":day,"recovered":{"sh000300":[tick("09:31:15", 197), tick("09:34:00", 103)]}}})
        with closing(self.store.db()) as db:
            for source, second in (("sxdata_relay", 2), ("unsupported", 1)):
                publish(self.store.out/"overview-index-intraday.json", {
                    "source":source,"trade_date":day, "series":{"sh000300":[tick("09:31:30", 102)]}})
                chart = self.store.intraday.render(db, "index", "000001.SH", dict(quote_date=day,previous_close=100), NOW)
                self.assertEqual([[t,round(v,6)] for t,v in chart["relative"]],
                                 [[other[1][0],-1], [other[2][0],-second], [other[3][0],-3]])

    def test_first_open_prefers_archived_current_day_when_last_quote_is_from_yesterday(self):
        code='000685.SH';stamp='2026-11-19T10:00:02+08:00'
        publish(self.store.out/'sector-intraday'/(code+'.json'),
                {'id':code,'trade_date':'2026-11-19','points':[[stamp,123],['2026-11-19T14:00:00+08:00',150]]})
        old=dict(quote_date='2026-11-18',quote_timestamp='2026-11-18T14:59:58+08:00',price=100,previous_close=80)
        with closing(self.store.db()) as db:
            chart=self.store.intraday.render(db,'sector',code,old,NOW)
        self.assertEqual((chart['day'],chart['points'],chart['previous_close']),('2026-11-19',[[stamp,123]],None))

    def test_sw_percentage_without_index_level_is_saved_and_reopens_independently(self):
        code='801001.SI';stamp='2026-11-19T10:20:10+08:00'
        quote=dict(id=code,quote_date='2026-11-19',quote_timestamp=stamp,change_pct=-1.8,basis='constituent_estimate')
        publish(self.store.out/'stock-quotes.json',{'board_estimates':[quote]})
        self.store.intraday.capture(NOW)
        with closing(self.store.db()) as db:
            chart=self.store.intraday.render(db,'sector',code,{},NOW)
        self.assertEqual((chart['measure'],chart['points'],chart['previous_close']),('weighted_change_pct',[[stamp,-1.8]],None))

    def test_index_series_uses_matching_code_and_date(self):
        published={'trade_date':'2026-11-19','series':{'sh000300':[['2026-11-19T10:05:00+08:00',3901]]}}
        publish(self.store.out/'today-intraday.json',published)
        publish(self.store.out/'minute-recovery.json',{'trade_date':'2026-11-18','series':published['series']})
        with closing(self.store.db()) as db:
            chart=self.store.intraday.render(db,'index','000300.SH',{},NOW)
        self.assertEqual(chart['points'],published['series']['sh000300'])
