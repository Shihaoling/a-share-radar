from contextlib import closing, nullcontext, redirect_stdout
from datetime import datetime, timedelta
import fcntl
from io import StringIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"deploy/tencent-preview")]
from asset_research import ResearchStore
from market_gap_recovery import confirmed_suspensions, reconcile_daily, run, session, publication_history
from recovery_priority import GapLedger
import market_gap_recovery as recovery
from request_usage import recovery_attempts, recovery_runs

NOW = datetime.fromisoformat("2026-11-22T20:00:00+08:00")
DAY = "2026-11-20"


class MarketGapRecoveryTests(unittest.TestCase):
    def test_presence_publication_and_settlement_require_the_same_official_source(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ResearchStore(root,root/"public",root/"runtime")
            store.out.mkdir()
            accepted = [("index","000001.SH","stock_api"),("sector","801780.SI","stock_api"),
                        ("sector","801010.SI","sxdata_daily"),("sector","000812.SH","sxdata_index_daily_csi"),
                        ("stock","600000.SH","equity_cache"),("sector","885000.TI","ths_daily")]
            rejected = [("index","000300.SH","sxdata_rt_idx_k.pre_close"),("sector","801020.SI","estimate"),
                        ("sector","000999.SH","sxdata_index_daily_csi"),("stock","600001.SH","index_daily"),
                        ("sector","885001.TI","constituent_estimate"),("index","000688.SH","index_daily")]
            rows = accepted+rejected
            ledger = GapLedger(state=root)
            ledger.observe("quote",["daily|"+DAY+"|"+code for _,code,_ in rows])
            with closing(store.db()) as db,db:
                db.executemany("INSERT INTO assets VALUES(?,?,NULL)",[(kind,c) for kind,c,_ in rows])
                db.executemany("INSERT INTO bars VALUES(?,?,?,?,20,0,?)",[
                    (kind,code,DAY,float("inf") if code=="000688.SH" else 20,src) for kind,code,src in rows])
                _,present,missing,_ = recovery.inspect(db,root,DAY,{"600000.SH","600001.SH"})
                self.assertEqual(set.union(*present.values()),{c for _,c,_ in accepted})
                self.assertEqual(set.union(*missing.values()),{c for _,c,_ in rejected})
                source = {"market":[{"id":k} for k in ("sh000001","sh000300","sh000688")]}
                recovery.publish_closes(db,root,source,DAY,NOW)
                self.assertEqual(reconcile_daily(db,ledger,NOW)["resolved"],len(accepted))
            daily = json.loads((store.out/"daily-market.json").read_bytes())
            self.assertRegex(daily["daily_revision"],"^[a-f0-9]{64}$")
            boards = json.loads((store.out/"sector-reference.json").read_bytes())
            self.assertEqual(set(daily["bars"]),{"sh000001","801780.SI","801010.SI"})
            self.assertEqual(set(boards["quotes"]),{"885000.TI"})
            self.assertEqual(set(ledger.open_keys("quote","daily|")),{"daily|"+DAY+"|"+c for _,c,_ in rejected})

    def test_repair_rechecks_existing_prices_and_does_not_inherit_estimate_fields(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ResearchStore(root,root/"public",root/"runtime")
            code = "000001.SH"
            row = dict(ts_code=code,trade_date="20261120",close=20)
            with closing(store.db()) as db, closing(store.db()) as other:
                with db:
                    db.execute("INSERT INTO bars VALUES('index',?,?,99,80,23,'sxdata_rt_idx_k.pre_close')",(code,DAY))
                def bar():
                    return tuple(db.execute("SELECT close,pre_close,pct_chg,source FROM bars").fetchone())
                def save(*rows):
                    recovery.save_daily(db,"index","index_daily",{code},DAY,rows)
                save({**row,"ts_code":"000300.SH"},{**row,"trade_date":"20261119"},
                     {**row,"trade_date":"2026-W47-5"},{**row,"close":float("inf")})
                save(row,{**row,"close":22})
                self.assertEqual(bar(),(99,80,23,"sxdata_rt_idx_k.pre_close"))
                save(row)
                self.assertEqual(bar(),(20,None,None,"index_daily"))
                # A collector wrote an official close after this sweep selected the gap.
                with other:
                    other.execute("UPDATE bars SET close=21,source='sxdata_daily'")
                save(row)
                self.assertEqual(bar(),(21,None,None,"sxdata_daily"))
                with other:
                    other.execute("UPDATE bars SET source='unverified'")
                save(row)
                self.assertEqual(bar(),(21,None,None,"unverified"))
                self.assertEqual(db.execute("SELECT count(*) FROM bars").fetchone()[0],1)

    def test_ledger_ignores_weekends_future_dates_and_intraday_marks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ResearchStore(root,root/"public",root/"runtime")
            ledger = GapLedger(state=root)
            days = ["2026-11-19",DAY,"2026-11-21","2026-11-23"]
            ledger.observe("quote",["daily|"+d+"|600000.SH" for d in days])
            with closing(store.db()) as db,db:
                db.execute("INSERT INTO assets VALUES('stock','600000.SH',NULL)")
                db.executemany("INSERT INTO bars VALUES('stock','600000.SH',?,20,20,0,'daily')",[(d,) for d in days])
                now = datetime.fromisoformat(DAY+"T14:59:59+08:00")
                self.assertEqual(reconcile_daily(db,ledger,now)["confirmed"],1)
                self.assertEqual(reconcile_daily(db,ledger,NOW)["confirmed"],1)
                self.assertEqual(set(ledger.open_keys("quote","daily|")),{"daily|"+d+"|600000.SH" for d in days[2:]})

    def test_estimated_board_points_do_not_settle_a_daily_gap(self):
        from constituent_live import SCHEMA
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(SCHEMA)
            db.executemany("INSERT INTO constituent_minutes(code,day,minute,change,quoted,total) VALUES(?,?,?,?,?,?)",
                           ((code,DAY,str(i),0,n,5) for code,n,count in (("a",4,240),("b",5,12),("c",3,240))
                            for i in range(count)))
            counts,group=recovery.estimate_coverage(db,DAY,["a","b","c","d"])
            self.assertEqual(counts,{"a":240,"b":12,"c":0,"d":0})
            self.assertEqual(group,dict(full=1,partial=1,unavailable=2))

    def test_keyset_coverage_skips_history_but_includes_retired_symbols(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("""CREATE TABLE chart_points(kind TEXT,code TEXT,day TEXT,minute TEXT,
                    stamp TEXT,price REAL,PRIMARY KEY(kind,code,day,minute)) WITHOUT ROWID""")
            self.assertEqual(recovery.observed_stocks(db, DAY),0)
            db.executemany("INSERT INTO chart_points VALUES(?,?,?,?,?,?)", (
                (kind,str(i),day,str(n),"",1)
                for i in range(1200) for n in range(3) for kind in ("stock","sector")
                for day in ("2026-10-12",DAY) if kind!="stock" or i%4 or day!=DAY))
            self.assertEqual(recovery.observed_stocks(db,DAY),900)
            self.assertEqual(recovery.observed_stocks(db,"2026-10-12"),1200)
            self.assertEqual(recovery.observed_stocks(db,"2026-10-13"),0)

    def test_real_minute_writer_lock_does_not_skip_the_ledger_or_the_receipt(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            store=ResearchStore(root,root/"public",root/"runtime")
            store.out.mkdir()
            (root/"relay").mkdir()
            (root/"sector-directory").mkdir()
            (root/"sector-directory/stock-names.json").write_text('{"600001.SH":"test"}')
            (store.out/"valuation-stock.json").write_text(json.dumps(
                {"trade_date":DAY,"items":{"600001.SH":{}}}))
            ledger=GapLedger(state=root)
            ledger.observe("quote",["daily|"+DAY+"|600001.SH"])
            with closing(store.db()) as records, records:
                records.execute("INSERT INTO assets VALUES('stock','600001.SH','test')")
                records.execute("INSERT INTO bars VALUES('stock','600001.SH',?,20,19,5,'equity_cache')",(DAY,))
            path=root/"relay/minute-observations.sqlite3"
            with closing(sqlite3.connect(path)) as writer:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("CREATE TABLE samples(id,minute)")
                writer.executescript(recovery.MINUTE_SCHEMA)
                dates=[datetime.fromisoformat(f"{DAY}T{h}:00:00+08:00") for h in (19,20,21)]
                def no_request(*_):
                    self.fail("The previously filled close does not need an upstream request")
                def check(at):
                    return run(root, {"market":[{"id":"sh000001"}]},DAY,at,no_request,ledger=ledger)
                writer.execute("BEGIN IMMEDIATE")
                first=check(dates[0])
                self.assertEqual(first["daily_ledger"]["resolved"],1)
                self.assertEqual(first["index_minutes"]["status"],"queue_busy")
                self.assertEqual(first["index_minutes"]["remaining_clock_minutes"],17*240)
                self.assertFalse(ledger.open_keys("quote","daily|"))
                self.assertEqual(recovery_runs(root)["attempts"]["runs"][-1]["status"],"partial")
                writer.rollback()
                second=check(dates[1])
                self.assertEqual(second["daily_ledger"]["resolved"],0)
                writer.execute("BEGIN IMMEDIATE")
                third=check(dates[2])
                self.assertEqual(third["index_minutes"]["status"],"pending")
                self.assertEqual(len(third["checks"]),3)
                self.assertEqual(writer.execute("SELECT count(*) FROM minute_recovery_tasks").fetchone()[0],17)
                attempts=recovery_runs(root)["attempts"]
                self.assertEqual([x["status"] for x in attempts["runs"]],["partial","ready","ready"])
                self.assertEqual(attempts["last_success"],dates[2].isoformat())
                writer.rollback()

    def test_attempt_receipts_do_not_expose_private_errors_or_silently_expire(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.object(recovery,"_daily",side_effect=sqlite3.OperationalError("private data locked")):
                with self.assertRaises(sqlite3.OperationalError):
                    run(root, {},DAY,NOW,None)
            result=recovery_runs(root)
            self.assertFalse(result["checks"])
            self.assertEqual(result["attempts"]["runs"][0]["issues"],{"sweep":"database_busy"})
            self.assertNotIn("private",json.dumps(result))
            path=root/"asset-research/evening-gap-health.json"
            data=json.loads(path.read_text())
            data["runs"][0].update(status="running",issues={})
            path.write_text(json.dumps(data))
            self.assertEqual(recovery_attempts(root,now=NOW.timestamp()+661)["runs"][0]["status"],"interrupted")

    def test_only_manual_run_targets_previous_session_on_a_weekend(self):
        self.assertIsNone(session(NOW, "session"))
        self.assertEqual(session(NOW, "latest").isoformat(), DAY)
        self.assertIsNone(session(datetime.fromisoformat("2026-11-20T18:59:59+08:00"), "session"))
        self.assertEqual(session(datetime.fromisoformat("2026-11-20T19:00:00+08:00"), "session").isoformat(), DAY)
        self.assertEqual(session(datetime.fromisoformat("2026-11-20T11:00:00+00:00"), "session").isoformat(),DAY)
        self.assertEqual(session(datetime.fromisoformat("2026-11-20T16:00:00+00:00"), "latest").isoformat(),DAY)
        self.assertIsNone(session(datetime.fromisoformat("2026-11-20T16:00:00+00:00"), "session"))

    def test_only_full_day_suspensions_for_the_target_date_explain_absence(self):
        base = {"trade_date":"20261120","suspend_timing":None,"suspend_type":"S"}
        rows = [{**base,"ts_code":"600000.SH"}, {**base,"ts_code":"600001.SH","suspend_timing":"09:30-10:00"},
                {**base,"ts_code":"600002.SH","trade_date":"20261119"}, {**base,"ts_code":"600003.SH","suspend_type":"R"}]
        self.assertEqual(confirmed_suspensions(rows,DAY),{"600000.SH"})
        rows.append({**base,"ts_code":"600000.SH","suspend_type":"R"})
        self.assertEqual(confirmed_suspensions(rows,DAY),set())

    def test_prior_sources_distinguish_absent_long_and_recent_without_using_future_bars(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE bars(kind,code,day,close,source)")
            db.executemany("INSERT INTO bars VALUES(?,?,?,?,?)",[
                ("sector","1","2026-11-19",20,"ths_daily"),("sector","1","2024-06-01",25,"ths_daily"),
                ("sector","2","2026-10-15",90,"ths_daily"),("sector","2","2026-11-19",12,"estimate"),
                ("sector","3","2026-11-21",50,"ths_daily"),("stock","4","2026-11-19",0,"daily")])
            actual=publication_history(db,DAY,dict(ths={"1","2","3"},stock={"4","5"}),{"5"})
            self.assertEqual(actual,{"1":"recent","2":"older","3":"no_history","4":"no_history"})

    def test_reconcile_prior_bulk_and_history_needs_real_source_day_and_unique_kind(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            ledger=GapLedger(state=root)
            store=ResearchStore(root,root/"public",root/"runtime")
            codes=["885959.TI","000812.SH","600000.SH","600001.SH","600002.SH","600003.SH","600004.SH"]
            keys=["daily|"+DAY+"|"+code for code in codes]
            prior="daily|2026-11-19|000812.SH"
            ledger.observe("quote",keys+[prior,"stock_minute|"+DAY+"|600001.SH"])
            ledger.attempted("quote",[keys[1],keys[1]])
            with closing(store.db()) as db,db:
                for i,code in enumerate(codes):
                    kind="stock" if i>=2 else "sector"
                    db.execute("INSERT INTO assets VALUES(?,?,?)",(kind,code,code))
                    if i==2:
                        continue
                    day="2026-11-19" if i==1 else DAY
                    api=("ths_daily","index_daily","daily","daily","estimate","daily","daily")[i]
                    db.execute("INSERT INTO bars VALUES(?,?,?,?,?,?,?)",
                               (kind,code,day,0 if i==3 else 11.2,10,12,api))
                db.execute("INSERT INTO assets VALUES('sector',?,'另一个类别')",(codes[5],))
                preview=reconcile_daily(db,ledger,NOW,apply=False)
                self.assertEqual((preview["confirmed"],preview["resolved"],preview["checked"]),(3,0,8))
                active=reconcile_daily(db,ledger,NOW,day=DAY,suspended={codes[2]})
                self.assertEqual((active["confirmed"],active["suspended"],active["resolved"]),(2,1,3))
                self.assertEqual(reconcile_daily(db,ledger,NOW,before="2026-11-19")["resolved"],0)
                self.assertEqual(reconcile_daily(db,ledger,NOW,before=DAY)["resolved"],1)
                self.assertEqual(reconcile_daily(db,ledger,NOW)["resolved"],0)
            self.assertEqual(set(ledger.open_keys("quote","daily|")),{keys[i] for i in [1,3,4,5]})
            self.assertEqual(len(ledger.open_keys("quote","stock_minute|")),1)
            self.assertEqual(sum(x["attempts"] for x in ledger.pending("quote")),1)

    def test_fills_only_requested_dated_gaps_and_skips_complete_feeds(self):
        source = {"market":[]}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ResearchStore(root, root/"public", root/"runtime")
            names = root/"sector-directory/stock-names.json"
            names.parent.mkdir()
            names.write_text(json.dumps({"600000.SH":"已覆盖","600001.SH":"缺日线"}))
            store.out.mkdir()
            (store.out/"valuation-stock.json").write_text(json.dumps(
                {"trade_date":DAY,"items":{"600000.SH":{},"600001.SH":{}}}))
            with closing(store.db()) as db, db:
                db.execute("INSERT INTO assets VALUES('sector','885959.TI','PCB')")
                db.execute("INSERT INTO bars VALUES('stock','600000.SH',?,20,19,5,'daily')",(DAY,))
            calls = []
            def request(api, params):
                calls.append((api,params))
                if api == "suspend_d":
                    return []
                if api == "daily":
                    return [{"ts_code":"600000.SH","trade_date":"20261120","close":999},
                            {"ts_code":"600001.SH","trade_date":"20261120","close":13,"pct_chg":1.2}]
                if api == "ths_daily":
                    return [{"ts_code":"885959.TI","trade_date":"20261120","close":1100,"pct_change":-2.0}]
                raise AssertionError(api)
            ledger=GapLedger(state=root)
            ledger.observe("quote",["daily|"+DAY+"|885959.TI","daily|"+DAY+"|600001.SH"])
            result = run(root,source,DAY,NOW,request,ledger=ledger)
            self.assertEqual(result["daily_ledger"]["resolved"],2)
            self.assertEqual(result["checks"][0]["daily"]["ths"],dict(new=1,missing=0))
            self.assertFalse(ledger.open_keys("quote","daily|"))
            self.assertEqual([api for api,_ in calls],["suspend_d","daily","ths_daily"])
            self.assertEqual(result["daily"]["stock"],{"expected":2,"missing":[],"new":1})
            self.assertEqual(result["daily"]["ths"]["new"],1)
            self.assertFalse(result["valuation_missing"]["stock"])
            with closing(store.db()) as db:
                self.assertEqual(db.execute("SELECT close FROM bars WHERE code='600000.SH'").fetchone()[0],20)
            self.assertEqual(json.loads((store.out/"sector-reference.json").read_text())["quotes"]["885959.TI"]["price"],1100)
            calls.clear()
            second=run(root,source,DAY,NOW,request,ledger=ledger)
            self.assertEqual(len(second["checks"]),2)
            self.assertEqual(calls,[])
            with patch.object(recovery, "publish_closes", side_effect=AssertionError):
                third=run(root,source,DAY,NOW,None,ledger=ledger)
            self.assertEqual(third["requests"],{})
            self.assertTrue(third["checks"][-1]["local"])
            self.assertEqual(third["daily_ledger"]["resolved"],0)


class EveningSweepTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = ResearchStore(self.root,self.root/"public",self.root/"runtime")
        self.store.out.mkdir()
        (self.root/"relay").mkdir()
        with closing(sqlite3.connect(self.root/"relay/minute-observations.sqlite3")) as db:
            db.execute("CREATE TABLE samples(id,minute)")
            db.executescript(recovery.MINUTE_SCHEMA)
        self.ledger = GapLedger(state=self.root)
        self.codes = [f"{880000+i}.TI" for i in range(52)]
        with closing(self.store.db()) as db,db:
            db.executemany("INSERT INTO assets VALUES('sector',?,NULL)",[(c,) for c in self.codes])
        self.calls = []
        self.start = datetime.fromisoformat("2026-12-17T19:00:00+08:00")

    def request(self,api,params):
        self.calls.append((api,params.get("ts_code")))
        return []

    def check(self,at,request):
        with redirect_stdout(StringIO()):
            result = run(self.root,{"market":[{"id":"sh000001"}]},at.date().isoformat(),at,request,self.ledger)
        return result,recovery_attempts(self.root,now=at.timestamp())

    def test_restart_uses_only_received_replies_from_this_hour(self):
        class Interrupt(BaseException):
            pass
        def stop(api,params):
            if len(self.calls)==3:
                raise Interrupt
            return self.request(api,params)
        with self.assertRaises(Interrupt):
            self.check(self.start,stop)
        after,health = self.check(self.start+timedelta(minutes=4),self.request)
        self.assertEqual([r["status"] for r in health["runs"]],["interrupted","ready"])
        self.assertEqual(len(self.calls),4)
        self.assertEqual(len(set(self.calls)),4)
        self.assertEqual(after["reused_replies"],3)
        self.assertEqual(sum(after["requests"].values()),1)
        self.assertEqual(sum(r["attempts"] for r in self.ledger.pending("quote")),3)
        self.check(self.start+timedelta(hours=1),self.request)
        self.assertEqual(len(self.calls),8)
        self.assertEqual(len(list((self.root/"asset-research/evening-replies").glob("*.json"))),4)

    def test_report_failure_cannot_repeat_checks_or_attempt_counts(self):
        published = recovery.publish
        def break_at_report(path,data):
            if path.name=="evening-gap-report.json":
                raise OSError("interrupted")
            published(path,data)
        with patch.object(recovery,"publish",side_effect=break_at_report), self.assertRaises(OSError):
            self.check(self.start,self.request)
        result,health = self.check(self.start+timedelta(minutes=11),self.request)
        self.assertEqual(result["reused_replies"],4)
        self.assertEqual(health["runs"][0]["status"],"failed")
        self.assertEqual(len(self.calls),4)
        self.assertEqual(sum(r["attempts"] for r in self.ledger.pending("quote")),3)

    def test_held_exact_rows_are_revalidated_after_writer_recovers(self):
        self.ledger.observe("quote",[f"daily|2026-12-17|{c}" for c in self.codes])
        def read(api,params):
            self.request(api,params)
            if not params.get("ts_code"):
                return []
            return [dict(ts_code=params["ts_code"],trade_date="20261217",close=1250.,pct_change=0)]
        original=recovery.save_daily
        def hold(db,kind,api,codes,day,rows):
            if rows:
                raise sqlite3.OperationalError("busy")
            return original(db,kind,api,codes,day,rows)
        with patch.object(recovery,"save_daily",side_effect=hold),patch("collector_db.time.sleep"):
            report,status=self.check(self.start,read)
        self.assertEqual(status["runs"][-1]["status"],"partial")
        self.assertEqual(report["daily_ledger"]["resolved"],0)
        complete,status=self.check(self.start+timedelta(minutes=3),read)
        self.assertEqual(len(self.calls),4)
        self.assertEqual(status["runs"][-1]["status"],"ready")
        self.assertEqual(complete["reused_replies"],1)
        self.assertEqual(complete["daily_ledger"]["resolved"],3)
        self.assertEqual(len(complete["daily"]["ths"]["missing"]),49)

    def test_cached_response_cannot_corrupt_a_different_request(self):
        calls = []
        def foo(api,params):
            calls.append((api,params))
            return []
        private=self.root/"asset-research"
        def capture(at):
            return recovery.SweepRequests(foo, "2026-12-17", at, {}, {}, private=private)
        params=dict(ts_code=self.codes[0],start_date="20261217",end_date="20261217")
        capture(self.start).fetch("ths_daily",params)
        path=next((private/"evening-replies").glob("*.json"))
        path.write_text("{")
        second=capture(self.start+timedelta(minutes=2))
        second.fetch("ths_daily",params)
        second.fetch("ths_daily",params)
        self.assertEqual(second.reused,1)
        second.fetch("ths_daily",{**params,"ts_code":self.codes[1]})
        with patch.dict(recovery.FIELDS,{"ths_daily":"ts_code,close"}):
            second.fetch("ths_daily",params)
        self.assertEqual(len(calls),4)

    def test_long_missing_samples_rotate_across_days_and_retrying_same_hour_is_bounded(self):
        for delta in (0,1):
            for h in (0,1,2):
                at = self.start+timedelta(days=delta,hours=h)
                report,_ = self.check(at,self.request)
                self.assertEqual(report["checks"][-1]["exact"],3)
                self.assertEqual(len(report["last_exact"]),3*(h+1))
                self.assertEqual(len(report["ths_rotation"]),3*(h+1+delta*3))
                self.assertTrue(all(v.startswith(at.date().isoformat()) for v in report["last_exact"].values()))
                repeat,_ = self.check(at+timedelta(minutes=12),self.request)
                self.assertEqual(repeat["requests"],{})
                self.assertEqual(repeat["checks"][-1]["exact"],0)
        self.assertEqual(len(self.calls),6*4)
        self.assertEqual(len({code for _,code in self.calls if code}),18)
        self.assertEqual(len(self.ledger.open_keys("quote","daily|")),104)

    def test_local_rechecks_do_not_delay_unrelated_history(self):
        self.check(self.start, self.request)
        before = {x["gap_key"]:x["last_seen"] for x in self.ledger.pending("quote")}
        self.assertEqual(sum(k.startswith("daily|") for k in before), len(self.codes))
        later = self.start+timedelta(minutes=11)
        self.check(later, None)
        self.assertEqual({x["gap_key"]:x["last_seen"] for x in self.ledger.pending("quote")}, before)
        self.assertFalse(self.ledger.should_defer("news", now=later.timestamp()))
        self.check(self.start+timedelta(hours=1), self.request)
        self.assertTrue(self.ledger.should_defer("news", now=self.start.timestamp()+3600))

    def test_local_replays_preserve_all_three_original_online_receipts(self):
        expected = [(self.start+timedelta(hours=h)).isoformat() for h in range(3)]
        for at in expected:
            self.check(datetime.fromisoformat(at),self.request)
        for i in range(9):
            report,health = self.check(self.start+timedelta(hours=3,minutes=i),None)
        for entries in (report["checks"],health["runs"]):
            self.assertEqual(len(entries),8)
            self.assertEqual([item["at"] for item in entries if not item["local"]],expected)
            self.assertEqual(entries[-1]["at"],health["last_local_success"])
        self.assertEqual(health["last_success"],expected[-1])

    def test_daily_and_valuation_quotas_survive_repeated_invocations(self):
        indexes = [f"{i:06d}.SH" for i in range(1,6)]
        with closing(self.store.db()) as db,db:
            db.executemany("INSERT INTO bars VALUES('sector',?,'2026-12-16',20,20,0,'ths_daily')",
                           [(c,) for c in self.codes[:20]])
            db.executemany("INSERT INTO assets VALUES('index',?,NULL)",[(c,) for c in indexes])
            db.executemany("INSERT INTO bars VALUES('index',?,'2026-12-17',20,20,0,'index_daily')",
                           [(c,) for c in indexes])
        (self.store.out/"valuation-index.json").write_text(json.dumps({"trade_date":"2026-12-17","items":{}}))
        for h in (0,1):
            at = self.start+timedelta(hours=h)
            report,_ = self.check(at,self.request)
            self.check(at+timedelta(minutes=8),self.request)
            self.assertEqual(sum(api=="ths_daily" for api,_ in self.calls),19*(h+1))
            self.assertEqual(sum(api=="index_dailybasic" for api,_ in self.calls),4*(h+1))
            self.assertEqual(len(report["ths_rotation"]),3*h)  # sample before repeating urgent codes
        self.assertEqual(len({c for api,c in self.calls if api=="index_dailybasic" and c}),5)
        self.assertTrue(set(self.codes[:20]).issubset({c for _,c in self.calls}))

    def test_failed_exact_is_not_confirmed_and_local_sweep_cannot_replace_online_success(self):
        def one_failure(api,params):
            if params.get("ts_code")==self.codes[3]:
                raise recovery._Failure("transport_error")
            return self.request(api,params)
        self.check(self.start,self.request)
        failed = self.start+timedelta(hours=1)
        report,health = self.check(failed,one_failure)
        self.assertEqual(health["runs"][-1]["issues"],{"daily":"unavailable"})
        self.assertEqual(health["runs"][-1]["status"],"partial")
        self.assertEqual(report["checks"][-1]["exact"],2)
        self.assertNotIn(self.codes[3],report["last_exact"])
        self.assertEqual(len(report["last_attempt"]),6)
        self.assertEqual(len(report["ths_rotation"]),6)
        repeated,health = self.check(failed+timedelta(minutes=3),self.request)
        self.assertFalse(repeated["requests"])
        self.assertEqual(health["runs"][-1]["issues"],{"daily":"deferred"})
        local = failed+timedelta(minutes=10)
        replay,health = self.check(local,None)
        self.assertEqual(health["last_success"],self.start.isoformat())
        self.assertEqual(health["last_local_success"],local.isoformat())
        self.assertFalse(replay["requests"])
        _,health = self.check(failed+timedelta(hours=1),self.request)
        self.assertEqual(health["last_success"],(failed+timedelta(hours=1)).isoformat())
        self.assertEqual(health["last_local_success"],local.isoformat())

    def test_valuation_failure_cannot_hide_successful_daily_work_or_reset_online_receipt(self):
        self.check(self.start,self.request)
        with closing(self.store.db()) as db,db:
            db.execute("INSERT INTO assets VALUES('sector','801010.SI',NULL)")
            db.execute("INSERT INTO bars VALUES('sector','801010.SI','2026-12-17',20,20,0,'sw_daily')")
        def fail_valuation(api,params):
            if api=="sw_daily":
                raise recovery._Failure("transport_error")
            return self.request(api,params)
        report,health = self.check(self.start+timedelta(hours=1),fail_valuation)
        self.assertEqual(health["runs"][-1]["issues"],{"valuation":"unavailable"})
        self.assertEqual(health["last_success"],self.start.isoformat())
        self.assertEqual(report["checks"][-1]["exact"],3)
        self.assertEqual(report["valuation_missing"]["sector"],["801010.SI"])

    def test_shenwan_close_and_valuation_share_one_dated_batch(self):
        with closing(self.store.db()) as db,db:
            db.execute("INSERT INTO assets VALUES('sector','801010.SI',NULL)")
        valuation = self.store.out/"valuation-sector.json"
        valuation.write_text(json.dumps({"trade_date":"2026-12-17","items":{}}))
        def read(api,params):
            self.request(api,params)
            if api=="sw_daily":
                return [dict(ts_code="801010.SI",trade_date="20261217",close=2600,pct_change=0,pe=13,pb=1)]
            return []
        report,health = self.check(self.start,read)
        self.assertEqual(health["runs"][-1]["status"],"ready")
        self.assertEqual(report["daily"]["sw"]["new"],1)
        self.assertEqual(report["valuation_missing"]["sector"],[])
        self.assertEqual(json.loads(valuation.read_bytes())["items"]["801010.SI"]["pe"],13)
        self.assertEqual(sum(api=="sw_daily" for api,_ in self.calls),1)

    def test_daily_writer_lock_does_not_skip_minutes_or_previously_confirmed_settlements(self):
        def read(api,params):
            self.request(api,params)
            if not params.get("ts_code"):
                return [dict(ts_code=self.codes[1],trade_date="20261217",close=2600,pct_change=0)]
            return []
        with closing(self.store.db()) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            with writer:
                writer.execute("INSERT INTO bars VALUES('sector',?,'2026-12-17',2000,2000,0,'ths_daily')",
                               (self.codes[0],))
            self.ledger.observe("quote",["daily|2026-12-17|"+c for c in self.codes[:2]])
            writer.execute("BEGIN IMMEDIATE")
            failed,health = self.check(self.start,read)
            self.assertEqual(health["runs"][-1]["issues"],{"daily":"database_busy"})
            self.assertEqual(failed["daily_ledger"]["resolved"],1)
            self.assertEqual(failed["index_minutes"]["status"],"pending")
            self.assertEqual(self.calls,[("ths_daily",None)])
            writer.rollback()
            repaired,health = self.check(self.start+timedelta(minutes=4),read)
            self.assertEqual(repaired["daily_ledger"]["resolved"],1)
            self.assertEqual(health["runs"][-1]["status"],"ready")
            self.assertNotIn(self.codes[1],repaired["daily"]["ths"]["missing"])

    def test_ledger_failure_does_not_masquerade_as_a_minute_failure(self):
        with patch.object(self.ledger,"observe",side_effect=sqlite3.OperationalError("database locked")):
            report,health = self.check(self.start,self.request)
        self.assertEqual(health["runs"][-1]["issues"],{"ledger":"database_busy"})
        self.assertEqual(report["checks"][-1]["exact"],3)
        self.assertEqual(report["index_minutes"]["status"],"pending")
        self.assertTrue(report["index_minutes"]["remaining_clock_minutes"])

    def test_legacy_local_success_is_separated_even_when_the_target_session_changes(self):
        path = self.store.private/"evening-gap-health.json"
        online = "2026-12-19T21:49:54+08:00"
        local = "2026-12-19T22:01:54+08:00"
        for previous in (online,None):
            runs = [dict(at=online,status="ready",local=False)] if previous else []
            runs.append(dict(at=local,status="ready",local=True))
            path.write_text(json.dumps(dict(trade_date="2026-12-18",last_success=local,runs=runs)))
            def unavailable(*_):
                raise recovery._Failure("transport_error")
            _,health = self.check(datetime.fromisoformat("2026-12-21T19:00:00+08:00"),unavailable)
            self.assertEqual(health.get("last_success"),previous)
            self.assertEqual(health["last_local_success"],local)
            self.assertEqual(health["runs"][-1]["status"],"partial")

    def test_local_gate_does_not_spend_a_sample_and_time_is_recorded_per_request(self):
        def deferred(*_):
            raise recovery._Failure("rate_limited",3600,deferred=True,host=True)
        first,health = self.check(self.start,deferred)
        self.assertEqual(health["runs"][-1]["issues"],{"daily":"deferred"})
        self.assertFalse(first["last_attempt"])
        self.assertFalse(first["ths_rotation"])
        ticks = iter(range(30))
        with patch.object(recovery.time,"monotonic",side_effect=lambda:next(ticks)):
            sweep = recovery.SweepRequests(self.request,"2026-12-17",self.start,first,{})
            for c in self.codes[:3]:
                sweep.fetch("ths_daily",{"ts_code":c},exact=c,sample=True)
        self.assertEqual(len(set(sweep.checked.values())),3)
        self.assertEqual(sweep.checked,sweep.rotation)

    def test_sent_primary_counts_once_when_the_backup_is_deferred(self):
        class Client:
            last = None
            def request(self,*args):
                raise recovery._Failure("rate_limited",3600,deferred=True)
        for sent in (False,True):
            client = Client()
            sweep = recovery.SweepRequests(recovery.RelayRequest("fixture"),"2026-12-17",self.start,{},{})
            if sent:
                client.last = sweep.started+7
            code = self.codes[0]
            with patch.object(recovery,"relay_client",return_value=nullcontext(client)):
                self.assertIsNone(sweep.fetch("ths_daily",{"ts_code":code},exact=code,sample=True))
            self.assertFalse(sweep.checked)
            self.assertEqual(sweep.attempts,{code:"2026-12-17T19:00:07+08:00"} if sent else {})
            self.assertEqual(sweep.attempts,sweep.rotation)

    def test_provider_cooldown_does_not_consume_unsent_codes_or_block_other_apis(self):
        def read(api,params):
            self.request(api,params)
            if api=="ths_daily":
                raise recovery._Failure("transport_error",60)
            return []
        stale = {self.codes[2]:"2026-12-16T21:01:04+08:00",self.codes[3]:"invalid",
                 self.codes[4]:"2027-01-01T19:00:00+08:00"}
        old = dict(trade_date="2026-12-17",last_exact=stale)
        sweep = recovery.SweepRequests(read,"2026-12-17",self.start,old,{})
        self.assertEqual(sweep.checked,{})
        self.assertEqual(sweep.rotation,{self.codes[2]:stale[self.codes[2]]})
        for c in self.codes[:2]:
            self.assertIsNone(sweep.fetch("ths_daily",{"ts_code":c},exact=c,sample=True))
        self.assertEqual(sweep.fetch("daily_basic",{"trade_date":"20261217"},stage="valuation"),[])
        self.assertEqual(self.calls,[("ths_daily",self.codes[0]),("daily_basic",None)])
        self.assertEqual(set(sweep.attempts),{self.codes[0]})
        self.assertEqual(sweep.issues,{"daily":"unavailable"})

    def test_local_replay_does_not_overlap_a_running_worker(self):
        lock = self.store.private/"evening-gap.lock"
        with lock.open("a") as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            script = ("import sys,pathlib,market_gap_recovery as m; m.STATE=pathlib.Path(sys.argv[1]); "
                      "m.shanghai_now=lambda now=None:now or m.datetime.fromisoformat('2026-12-17T19:00:00+08:00'); "
                      "sys.argv=['worker','session','--local']; m.main()")
            result = subprocess.run([sys.executable,"-B","-c",script,str(self.root)],capture_output=True,
                                    cwd=ROOT,text=True,check=True,timeout=15,env={"PYTHONPATH":str(ROOT/"deploy/tencent-preview")})
        self.assertIn("already running",result.stdout)
        self.assertFalse((self.store.private/"evening-gap-health.json").exists())


if __name__ == "__main__":
    unittest.main()
