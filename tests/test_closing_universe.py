import json
from datetime import datetime, date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import sqlite3
import unittest

from closing_universe import membership, roster, verified_index_history, CSI_SOURCE
from market_gap_recovery import reconcile_daily
from recovery_priority import GapLedger
from pipeline.calendar import is_trading_day

NOW = datetime.fromisoformat("2026-12-19T21:00:00+08:00")
DAY = "2026-12-18"


class ClosingUniverse(unittest.TestCase):
    def test_old_direct_proof_can_extend_a_recent_verified_chain_but_never_itself(self):
        code="000812.SH"
        target=date(2027,12,20)
        days=[target-timedelta(days=n) for n in reversed(range(470))]
        days=[d.isoformat() for d in days if is_trading_day(d)]
        anchor=[d for d in days if d<="2026-11-20"][-20:]
        recent=days[-32:-1]
        def series(start):
            return [dict(ts_code="000812.CSI",trade_date=d,close=2000,pre_close=2000,pct_chg=0)
                    for d in days if d>=start]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source,PRIMARY KEY(kind,code,day))")
            db.executemany("INSERT INTO bars VALUES('sector',?,?,2000,2000,0,?)",
                           [(code,d,"index_daily") for d in anchor]+[(code,d,CSI_SOURCE) for d in recent])
            rows=series(anchor[0])
            def attempt(data):
                def fetch(api,params):
                    self.assertEqual(params["start_date"],anchor[0].replace("-",""))
                    return data
                return verified_index_history(db,code,days[-1],fetch)
            self.assertIsNone(attempt(rows[:42]+rows[43:]))  # gap in the cross-year verification range
            self.assertIsNone(attempt([*rows[:-2],dict(rows[-2],close=2010,pct_chg=.5),rows[-1]]))
            self.assertNotIn((days[-1],),db.execute("SELECT day FROM bars").fetchall())
            result=attempt(rows)
            self.assertEqual(result["overlap"],20)
            self.assertGreaterEqual(result["first"],str(target-timedelta(days=150)))
            self.assertEqual(result["last"],days[-1])
            db.execute("UPDATE bars SET source=? WHERE day=?",(CSI_SOURCE,anchor[0]))
            self.assertIsNone(attempt(rows))

    def test_undated_active_or_malformed_retirement_cannot_suppress_a_gap(self):
        active = [dict(ts_code=f"{i:06d}.SZ",list_date="20200101",list_status="L") for i in range(4000)]
        active.extend(dict(ts_code=f"60000{i}.SH",list_status="L",list_date=start)
                      for i,start in enumerate((None,"","20261301","20270101","2026-W49-3")))
        retired = [dict(ts_code=f"60000{i}.SH",list_status="D",delist_date="20261214") for i in range(7)]
        retired[5]["list_date"] = "not-a-date"
        data = membership(active,retired,NOW)
        self.assertEqual(data["retired"],{"600006.SH":"2026-12-14"})
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"listing-dates.json"
            data["listed"]["600006.SH"] = None
            data["retired"]["600007.SH"] = None
            path.write_text(json.dumps(data))
            listed,excluded = roster(path,DAY)
            self.assertEqual(len(listed),4000)
            self.assertEqual(excluded,{})

    def test_active_conflicts_and_retirement_date_are_not_gaps(self):
        active = [dict(ts_code=f"{i:06d}.SZ",list_date="20200101",list_status="L") for i in range(5000)]
        retired = [dict(ts_code=c,list_status="D",delist_date="20261214")
                   for c in ("600001.SH","001234.SZ","600005.SH")]
        retired.append(dict(ts_code="002718.SH",list_status="D",delist_date="20261231"))
        data = membership(active,retired,NOW)
        self.assertEqual(data["retired"],{"600001.SH":"2026-12-14","600005.SH":"2026-12-14"})
        self.assertIsNone(membership(active[:200],retired,NOW))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/"test.json"
            path.write_text(json.dumps(data))
            self.assertFalse(roster(path,"2026-12-14")[1])
            self.assertFalse(roster(path,"2027-01-06")[1])
            _,inactive = roster(path,DAY)
            self.assertEqual(inactive,data["retired"])
            ledger=GapLedger(state=root)
            ledger.observe("quote",["daily|2026-12-14|600001.SH","daily|2026-12-15|600001.SH",
                                    "daily|2026-12-15|600005.SH","daily|2026-12-15|001234.SZ"])
            with closing(sqlite3.connect(":memory:")) as db:
                db.executescript("""CREATE TABLE assets(kind,code); CREATE TABLE bars(kind,code,day,close,source);
                  INSERT INTO assets VALUES ('stock','600001.SH'),('stock','001234.SZ'),('sector','600005.SH');""")
                result = reconcile_daily(db,ledger,NOW,retired=inactive)
            self.assertEqual((result["delisted"],result["resolved"],result["confirmed"]),(1,1,0))
            self.assertIn("daily|2026-12-14|600001.SH",ledger.open_keys("quote","daily|"))

    def test_index_crosscheck_rejects_wrong_code_wrong_price_and_series_break(self):
        days = [date.fromisoformat(DAY)-timedelta(days=i) for i in reversed(range(50))]
        days = [d.isoformat() for d in days if is_trading_day(d)]
        rows = [dict(ts_code="000812.CSI",trade_date=d.replace("-",""),close=2000,pre_close=2000,pct_chg=0)
                for d in days]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("""CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source,PRIMARY KEY(kind,code,day))""")
            db.executemany("INSERT INTO bars VALUES('sector','000812.SH',?,2000.0005,2000,0,'index_daily')",
                           [(d,) for d in days[:-2]])
            def save(samples,code="000812.SH"):
                return verified_index_history(db,code,DAY,lambda *_:samples)
            self.assertIsNone(save(rows,"000999.SH"))
            self.assertIsNone(save(rows[-10:]))
            self.assertIsNone(save(rows+[rows[-1]]))
            for i,change in [(0,dict(close=2000.04)),(-1,dict(ts_code="000813.CSI")),
                             (-1,dict(pre_close=1999,pct_chg=.05)),(-1,dict(close=float('nan')))]:
                revised=rows.copy()
                revised[i]={**revised[i],**change}
                self.assertIsNone(save(revised))
            self.assertEqual(save(rows)["added"],2)
            self.assertEqual(save(rows)["added"],0)
            self.assertEqual(db.execute("SELECT count(*) FROM bars WHERE source=?",(CSI_SOURCE,)).fetchone()[0],2)
            self.assertEqual(db.execute("SELECT close FROM bars WHERE day=?",(days[0],)).fetchone()[0],2000.0005)

    def test_alias_requires_independent_overlap_and_verified_neighbours_on_both_sides(self):
        days = [date.fromisoformat(DAY)-timedelta(days=i) for i in reversed(range(50))]
        days = [d.isoformat() for d in days if is_trading_day(d)]
        rows = [dict(ts_code="000812.CSI",trade_date=d,close=2000,pre_close=2000,pct_chg=0) for d in days]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("""CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source,PRIMARY KEY(kind,code,day))""")
            db.executemany("INSERT INTO bars VALUES('sector','000812.SH',?,2000,2000,0,'index_daily')",
                           [(d,) for d in days[:-1]])
            def save(samples):
                return verified_index_history(db,"000812.SH",DAY,lambda *_:samples)
            # Provider omitted yesterday. Today's flat return hides a 4x discontinuity.
            bad = {**rows[-1],"close":8000,"pre_close":8000}
            self.assertIsNone(save(rows[:-2]+[bad]))
            db.execute("DELETE FROM bars WHERE day=?",(days[-2],))
            self.assertIsNone(save(rows[:-2]+rows[-1:]))  # disconnected, even at a plausible price
            db.execute("DELETE FROM bars WHERE day=?",(days[2],))
            db.execute("UPDATE bars SET pre_close=3000 WHERE day=?",(days[3],))
            self.assertIsNone(save(rows))  # following local bar contradicts the repair
            db.execute("UPDATE bars SET pre_close=2000")
            db.execute("UPDATE bars SET source=? WHERE day>=?",(CSI_SOURCE,days[20]))
            self.assertIsNone(save(rows))  # only 19 independent originals remain
            self.assertEqual(db.execute("SELECT count(*) FROM bars").fetchone()[0],len(days)-3)
            db.execute("UPDATE bars SET source='index_daily' WHERE day=?",(days[20],))
            confirmed = save(rows)
            self.assertEqual((confirmed["added"],confirmed["overlap"]),(3,20))
            self.assertEqual(save(rows)["added"],0)

    def test_older_overlap_validates_a_single_call_without_extending_the_repair_range(self):
        target = date(2027,4,20)
        start = target-timedelta(days=150)
        days = [target-timedelta(days=i) for i in reversed(range(250))]
        days = [d for d in days if is_trading_day(d)]
        direct = [d for d in days if d<=date(2026,11,20)]
        self.assertLess(direct[-1],start)
        calls = []
        def fetch(api,params):
            calls.append((api,params))
            return [dict(ts_code="000812.CSI",trade_date=d.isoformat(),close=2000,pre_close=2000,pct_chg=0)
                    for d in days if d.strftime("%Y%m%d")>=params["start_date"]]
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source,PRIMARY KEY(kind,code,day))")
            db.executemany("INSERT INTO bars VALUES('sector','000812.SH',?,2000,2000,0,'index_daily')",
                           [(d.isoformat(),) for d in direct])
            result = verified_index_history(db,"000812.SH",target.isoformat(),fetch)
            self.assertEqual(len(calls),1)
            self.assertEqual(calls[0][1]["start_date"],direct[-20].strftime("%Y%m%d"))
            self.assertEqual(result["overlap"],20)
            self.assertEqual(result["added"],sum(d>=start for d in days))
            self.assertGreaterEqual(result["first"],start.isoformat())
            self.assertEqual(db.execute("SELECT count(*) FROM bars WHERE day<? AND source=?",
                                        (start.isoformat(),CSI_SOURCE)).fetchone()[0],0)
            self.assertIsNone(verified_index_history(db,"000812.SH","2027-12-20",fetch))
            self.assertEqual(len(calls),1)
