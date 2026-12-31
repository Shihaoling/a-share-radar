"""Old sparse stock sessions can only pass a fully corroborated two-feed read."""
from datetime import datetime,timedelta
import json
from pathlib import Path
import sqlite3
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import cycle_collect as collect
import cycle_inputs as inputs
import cycle_sparse as sparse
from cycle_history import read_market
from pipeline.calendar import shanghai_now,previous_trading_day,next_trading_day
from pipeline.stock_api import _Failure


class JointSession(unittest.TestCase):
    day="2016-02-19"
    now=shanghai_now(datetime(2026,12,31,22))
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        collect.setup(self.db)
        self.bars=[]
        self.metrics=[]
        for n,start,ex in ((654,600000,"SH"),(683,1,"SZ")):
            for i in range(n):
                row=dict(ts_code=f"{start+i:06}.{ex}",trade_date=self.day.replace("-",""),close=10.42)
                self.bars.append(dict(row,pct_chg=1,amount=1000,vol=100))
                self.metrics.append(dict(row,total_mv=1100,pe_ttm=25,pb=2,circ_mv=800,dv_ttm=2))
            key=ex.lower()
            inputs.save_market(self.db,"daily_info" if ex=="SH" else "sz_daily_info",
                               {self.day:{key+"_amount":n*1000000,key+"_volume":n*10000}})
        for d in (previous_trading_day(self.day),next_trading_day(self.day)):
            inputs.save_market(self.db,"daily",{d.isoformat():dict(daily_sh=700,daily_sz=735)})
            inputs.save_market(self.db,"daily_basic",{d.isoformat():dict(sh_count=700,sz_count=735)})
        self.db.commit()
    def add(self,feed,now=None):
        with self.db:
            return collect.store(self.db,collect.Job(feed,self.day,self.day),
                                 self.bars if feed=="daily" else self.metrics,now or self.now)
    def report(self):
        return json.loads(self.db.execute("SELECT report FROM sparse_checks WHERE feed='daily'").fetchone()[0])
    def unconfirmed(self):
        self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM market WHERE day=? AND feed IN ('daily','daily_basic')",
                                          (self.day,)).fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM receipts WHERE status='ok'").fetchone()[0],0)
    def test_same_codes_closes_and_independent_exchange_turnover(self):
        with self.assertRaises(_Failure):
            inputs.crossed("daily",self.bars,self.day)
        self.assertEqual(self.add("daily_basic"),"awaiting_verified_pair")
        self.unconfirmed()
        self.assertEqual(self.db.execute("SELECT retry-updated FROM receipts").fetchone()[0],21600)
        self.bars.reverse()
        self.assertEqual(self.add("daily"),1337)
        self.assertEqual(self.report()["result"],"paired_with_exchange_sheets")
        self.assertEqual(self.db.execute("SELECT count(*) FROM sparse_checks WHERE body IS NULL").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM receipts WHERE status='ok' AND count=1337").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0],2)
        book=read_market(self.db)[0][self.day]
        self.assertEqual(book["individual_volume"],13370000)
        self.assertEqual(book["sh_count"],654)
        self.assertEqual(book["daily_sz"],683)
        self.assertAlmostEqual(book["pe_ttm"],25)
        for feed in ("daily","daily_basic"):
            self.assertEqual(inputs.flush(self.db,feed,all_rows=True),1)
            self.assertEqual(self.db.execute("SELECT count(*) FROM parts WHERE feed=?",(feed,)).fetchone()[0],1337)
    def test_mismatched_price(self):
        self.metrics[-1]["close"]+=.01
        self.add("daily")
        self.add("daily_basic")
        self.unconfirmed()
        self.assertEqual(self.report()["result"],"close_disagrees")
    def test_same_size_different_symbols(self):
        self.bars[-1]["ts_code"]="300333.SZ"
        self.add("daily_basic")
        self.add("daily")
        self.unconfirmed()
        self.assertEqual(self.report()["result"],"coverage_disagrees")
    def test_total_not_enough_each_exchange_must_agree(self):
        for row in self.bars[:400]:
            row["vol"]+=5
        for row in self.bars[-400:]:
            row["vol"]-=5
        self.add("daily_basic")
        self.add("daily")
        self.unconfirmed()
        self.assertEqual(self.report()["result"],"exchange_turnover_disagrees")
    def test_neighbor_sheet_and_both_terminals_required(self):
        self.db.execute("DELETE FROM market WHERE day<?",(self.day,))
        self.add("daily")
        self.add("daily_basic")
        self.unconfirmed()
        self.assertIn("missing_reference",self.report()["result"])
    def test_stale_staged_rows_not_reused(self):
        self.add("daily_basic")
        self.add("daily",self.now+timedelta(hours=2))
        self.unconfirmed()
        self.assertEqual(self.report()["result"],"awaiting_pair")
    def test_damaged_input_preserves_older_receipts(self):
        self.add("daily_basic")
        self.db.execute("UPDATE sparse_checks SET body=x'01'")
        self.add("daily")
        self.unconfirmed()
        self.assertEqual(self.report()["result"],"damaged_stage")
    def test_no_bypass_for_duplicates_active_sessions_and_obvious_truncation(self):
        with self.assertRaises(_Failure):
            inputs.crossed("daily",self.bars+[self.bars[0]],self.day)
        for day in ("2026-12-29","2022-07-04"):
            self.assertIsNone(sparse.observe(self.db,collect.Job("daily",day,day),self.bars,self.now))
        with self.assertRaises(_Failure):
            collect.store(self.db,collect.Job("daily",self.day,self.day),self.bars[:23],self.now)
        self.unconfirmed()
    def test_atomic_rollback(self):
        self.add("daily")
        self.db.execute("""CREATE TRIGGER fail_test BEFORE INSERT ON pending WHEN NEW.feed='daily_basic'
                         BEGIN SELECT RAISE(ABORT,'test rollback'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.add("daily_basic")
        self.unconfirmed()
        self.assertEqual(self.report()["result"],"awaiting_pair")
    def test_failed_validation_diagnostic_only(self):
        self.bars[0]["vol"]=0
        self.bars[-1]["amount"]=None
        import io
        from contextlib import redirect_stdout
        capture=io.StringIO()
        with redirect_stdout(capture),self.assertRaises(_Failure):
            self.add("daily")
        report=json.loads(capture.getvalue().split("sparse rejection ")[-1])
        self.assertEqual(report["issues"],dict(vol=1,amount=1))
        self.assertEqual(report["counts"],dict(SH=654,SZ=683))
        self.assertNotIn(".SH",capture.getvalue())
        self.unconfirmed()
    def test_existing_values_do_not_get_overwritten(self):
        inputs.save_market(self.db,"daily",{self.day:{"retained":123}})
        self.db.commit()
        with self.assertRaises(_Failure):
            self.add("daily_basic")
        self.assertEqual(read_market(self.db)[0][self.day]["retained"],123)
