"""The overnight backfill cannot claim live slots or infer missing minute prices."""
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import json,sqlite3,sys,tempfile,unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now
from pipeline.stock_api import _Failure
import stock_minute_books as books
import stock_minute_backfill as f
import cycle_collect as worker

NOW=shanghai_now(datetime(2026,12,31,23,32,5))
DAY="2026-12-23"


class Backfill(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.src=self.root/"asset-research/research.sqlite3"
        self.out=self.src.parent/books.FOLDER
        self.out.mkdir(parents=True)
        self.source=sqlite3.connect(self.src)
        self.addCleanup(self.source.close)
        self.source.executescript("""
        CREATE TABLE bars(kind TEXT,code TEXT,day TEXT,source TEXT,close REAL,pre_close REAL);
        CREATE TABLE coverage(kind TEXT,day TEXT,source TEXT,complete INTEGER,rows INTEGER);
        """)
        self.codes=[f"{600000+i:06}.SH" for i in range(26)]
        with self.source:
            self.source.execute("INSERT INTO coverage VALUES('stock',?,'equity_cache',1,26)",(DAY,))
            self.source.executemany("INSERT INTO bars VALUES('stock',?,?,'equity_cache',8,7)",
                                    ((c,DAY) for c in self.codes))
            self.source.execute("INSERT INTO bars VALUES('stock','000001.SZ',?,'daily',9,9)",(DAY,))
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(f.SCHEMA)
        self.stamp=int(NOW.timestamp())
        self.index=patch.object(f,"candidates",return_value=[DAY])
        self.index.start()
        self.addCleanup(self.index.stop)
        self.calls=[]
    def plan(self,stamp=None):
        return f.plan(self.db,self.src,self.out,[DAY],stamp or self.stamp)
    def request(self,now,params):
        self.calls.append(params)
        self.assertEqual(params["freq"],"1min")
        self.assertEqual(params["start_date"],DAY+" 09:30:00")
        self.assertEqual(params["end_date"],DAY+" 15:00:59")
        return self.rows(params["ts_code"].split(","))
    def rows(self,codes):
        return [dict(ts_code=c,trade_time=DAY+" "+t+":00",close=8)
                for c in codes for t in books.EXPECTED]
    def sweep(self,request=None,gate=None,db=None,now=NOW,clock=None):
        f.sweep(self.root,now,db or self.db,self.out,request or self.request,gate or (lambda t:(0,0)),
                clock=clock or (lambda:now),pause=lambda t:None)
    def test_complete_then_reopen(self):
        self.sweep()
        self.assertEqual([len(x["ts_code"].split(",")) for x in self.calls],[24,2])
        self.assertNotIn("000001.SZ",str(self.calls))
        self.assertEqual(f.counts(self.db,DAY),(0,0))
        index=books.books(self.root,NOW)
        self.assertEqual(index[DAY]["minutes"],6240)
        self.assertEqual(books.read(self.root,self.codes[-1],DAY,index)["previous_close"],7)
        self.assertIsNone(books.read(self.root,self.codes[0],DAY,index)["opening"])
        self.assertIsNone(books.read(self.root,"000001.SZ",DAY,index))
    def test_activity_counts_only_durable_new_stock_sessions(self):
        d,batch=self.plan()
        rows=self.rows([r[0] for r in batch])
        rows[239]["close"]=8.5
        future=NOW+timedelta(seconds=9)
        self.db.execute("INSERT INTO verified_batches VALUES(?,?)",(self.stamp-7400,11))
        def accept(records):
            return f.accept(self.db,d,batch,records,self.stamp,completed=lambda:future)
        self.assertEqual(accept(rows)["verified"],23)
        self.assertEqual(accept(rows)["verified"],0)
        self.assertEqual(accept([])["verified"],0)
        f.report(self.db,self.out,NOW+timedelta(minutes=3))
        data=json.loads((self.out/f.STATUS).read_bytes())
        self.assertEqual(data["batches"],[[self.stamp+9,23]])
        self.assertEqual(data["in_progress"][0]["verified"],23)

    def test_activity_survives_seal_and_failed_transaction_does_not_increment(self):
        d,batch=self.plan()
        self.db.execute("""CREATE TRIGGER reject_receipt BEFORE INSERT ON verified_batches
                        BEGIN SELECT RAISE(ABORT,'stop'); END;""")
        with self.assertRaises(sqlite3.IntegrityError):
            f.accept(self.db,d,batch,self.rows([r[0] for r in batch]),self.stamp)
        self.assertEqual(f.counts(self.db,d),(26,0))
        self.db.execute("DROP TRIGGER reject_receipt")
        self.sweep()
        f.report(self.db,self.out,NOW)
        data=json.loads((self.out/f.STATUS).read_bytes())
        self.assertEqual(data["in_progress"],[])
        self.assertEqual(data["batches"],[[self.stamp,26]])

    def test_resumes_without_duplicate_or_partial_publication(self):
        def read(now,args):
            if self.calls:
                raise _Failure("shared_spacing",deferred=True)
            return self.request(now,args)
        f.run(self.root,NOW,read,lambda now:(0,0),clock=lambda:NOW)
        self.assertFalse(books.books(self.root,NOW))
        partial=json.loads((self.out/f.STATUS).read_bytes())
        self.assertEqual(partial["in_progress"][0]["verified"],24)
        self.assertNotIn("600000",str(partial))
        self.assertFalse((self.out/(DAY+".sqlite3")).exists())
        future=NOW+timedelta(minutes=1)
        f.run(self.root,future,self.request,lambda now:(0,0),clock=lambda:future)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[-1]["ts_code"],",".join(self.codes[-2:]))
        self.assertEqual(books.books(self.root,future)[DAY]["stocks"],26)
    def test_no_use_of_live_slots_or_special_release_seconds(self):
        for h in (7,8,9,10,11,12,13,14,15,16,17,18,19,20,21):
            self.assertFalse(f.slot(NOW.replace(hour=h)))
        for now in (NOW.replace(second=1),NOW.replace(second=40),NOW.replace(minute=19,second=15),
                    NOW.replace(minute=1,second=10,hour=0),NOW.replace(minute=4,second=8)):
            self.assertFalse(f.slot(now),str(now))
        self.sweep(gate=lambda t:(1,0))
        self.sweep(clock=lambda:NOW+timedelta(minutes=1))
        self.assertEqual(self.calls,[])
    def test_retention_and_latest_gate(self):
        self.index.stop()
        index={"2026-12-31":{"eligible":5,"stocks":5}}
        with patch.object(books,"books",return_value=index):
            self.assertEqual(f.candidates(self.root,NOW)[0],DAY)
            self.assertEqual(len(f.candidates(self.root,NOW)),54)
            index["2026-12-31"]["stocks"]=4
            self.assertFalse(f.candidates(self.root,NOW))
    def test_bounded_night_response_time_does_not_consume_reserved_slot(self):
        def exercise(state,now,request,gate):
            request(now,{})
        with patch.dict("os.environ",RADAR_SERVICE_GATE_FILE=str(self.root/"rate-gate.json")),\
             patch.object(f,"run",side_effect=exercise),\
             patch.object(worker.ArchiveClient,"__init__",return_value=None) as init,\
             patch.object(worker.ArchiveClient,"request_primary",return_value=[]) as get:
            for second,expected in ((2,16),(20,16),(33,15),(39,9)):
                worker.spare_stock_minutes(self.root,NOW.replace(second=second))
                policy=init.call_args.args[1]
                self.assertEqual(policy["timeout_seconds"],expected)
                self.assertEqual(policy["max_requests"],1)
                self.assertLessEqual(second+policy["budget_seconds"],51)
                self.assertEqual(get.call_args.args[0],f.API)
            self.assertEqual(get.call_count,4)
    def test_protected_seconds_are_honored_then_rechecked_once(self):
        with patch.dict("os.environ",RADAR_SERVICE_GATE_FILE=str(self.root/"rate-gate.json")), \
             patch.object(worker,"archive_blocked",return_value=False), \
             patch.object(worker,"flow_waiting",return_value=False), \
             patch.object(worker,"gate_state",return_value=(0,0,None)), \
             patch.object(f,"run") as run:
            for hour,minute,second,end in [(0,1,14,21),(1,19,15,25),(23,19,4,25),(22,4,3,21),(6,59,24,25)]:
                now=NOW.replace(hour=hour,minute=minute,second=second,microsecond=250000)
                when=now.replace(second=end,microsecond=0)
                self.assertFalse(f.slot(now))
                self.assertEqual(f.after_reserved(now),when)
                waits=[]
                worker.spare_stock_minutes(self.root,now,pause=waits.append,clock=lambda:when)
                self.assertEqual(waits,[end-second-.25])
                self.assertEqual(run.call_args.args[1],when)
                self.assertFalse((self.root/"relay/night-history-turn.json").exists())
            self.assertEqual(run.call_count,5)
    def test_recheck_yields_to_repair_clock_change_and_empty_queue(self):
        start=NOW.replace(hour=1,minute=19,second=9)
        when=start.replace(second=25)
        with patch.dict("os.environ",RADAR_SERVICE_GATE_FILE=str(self.root/"rate-gate.json")), \
             patch.object(worker,"archive_blocked",return_value=False), \
             patch.object(worker,"flow_waiting",return_value=False) as flow, \
             patch.object(worker,"gate_state",return_value=(0,0,None)), \
             patch.object(f,"run") as run:
            waits=[]
            for actual in (start,when.replace(second=40),when+timedelta(minutes=1)):
                worker.spare_stock_minutes(self.root,start,pause=waits.append,clock=lambda:actual)
            flow.side_effect=[False,True,True]
            for _ in range(2):
                worker.spare_stock_minutes(self.root,start,pause=waits.append,clock=lambda:when)
            flow.side_effect=None
            with patch.object(f,"candidates",return_value=[]):
                worker.spare_stock_minutes(self.root,start,pause=waits.append,clock=lambda:when)
            for blocked in (start.replace(hour=7),start.replace(second=41),start.replace(second=0)):
                worker.spare_stock_minutes(self.root,blocked,pause=waits.append,clock=lambda:when)
            self.assertEqual(waits,[16]*4)
            run.assert_not_called()
    def test_exact_gate_integration(self):
        with patch.dict("os.environ",RADAR_SERVICE_GATE_FILE=str(self.root/"rate-gate.json")),\
             patch.object(worker,"archive_blocked",return_value=True),\
             patch.object(worker.ArchiveClient,"request_primary",side_effect=AssertionError("must yield")):
            worker.spare_stock_minutes(self.root,NOW)
            self.assertFalse((self.out/f.DB).exists())
        with patch.dict("os.environ",RADAR_SERVICE_GATE_FILE=str(self.root/"rate-gate.json")),\
             patch.object(worker,"archive_blocked",return_value=False),\
             patch.object(worker,"flow_waiting",return_value=True),\
             patch.object(worker.ArchiveClient,"request_primary",side_effect=AssertionError("active flows first")):
            worker.spare_stock_minutes(self.root,NOW)
            self.assertFalse((self.out/f.DB).exists())
    def test_turn_is_advertised_only_while_a_real_page_waits(self):
        hint=self.root/"relay/night-history-turn.json"
        def page(now,params):
            self.assertTrue(hint.is_file())
            return self.request(now,params)
        f.run(self.root,NOW,page,lambda now:(0,0),clock=lambda:NOW)
        self.assertEqual(len(self.calls),2)
        self.assertFalse(hint.exists())
        self.assertTrue((self.out/(DAY+".sqlite3")).is_file())

    def test_waits_out_only_the_used_slots_and_checks_again(self):
        # Six batches, started ten through twenty-five seconds into the
        # preceding minute. These must not consume a second whole minute.
        prior=[self.stamp-55+3*i for i in range(6)]
        with self.db:
            self.db.executemany("INSERT INTO starts VALUES(?)",[(t,) for t in prior])
        tick=NOW
        waiting=[];sent=[];hints=[]
        def sleep(seconds):
            nonlocal tick
            self.assertFalse(self.db.in_transaction)
            waiting.append(seconds)
            tick+=timedelta(seconds=seconds)
        def request(when,args):
            sent.append(when.timestamp())
            self.assertTrue(f.slot(when))
            self.assertLessEqual(sum(t>when.timestamp()-60 for t in prior+sent),f.MAX_REQUESTS)
            return self.request(when,args)
        f.sweep(self.root,NOW,self.db,self.out,request,lambda t:(0,0),
                clock=lambda:tick,pause=sleep,announce=hints.append)
        self.assertEqual(len(sent),2)
        self.assertEqual(len(waiting),2)
        self.assertGreater(sent[0],prior[0]+60)
        self.assertGreater(sent[1],prior[1]+60)
        self.assertTrue(hints)
    def test_rolling_wait_yields_to_live_work_deadline_and_clock_change(self):
        with self.db:
            self.db.executemany("INSERT INTO starts VALUES(?)",[(self.stamp-48+3*i,) for i in range(6)])
        for mode in ("guard","deadline","late","frozen","limit"):
            tick=NOW
            waiting=[];hints=[]
            def sleep(seconds):
                nonlocal tick
                waiting.append(seconds)
                tick+=timedelta(seconds=0 if mode=="frozen" else 60 if mode=="late" else seconds)
            def gate(when):
                return (mode=="guard" and bool(waiting),20 if mode=="limit" else 0)
            f.sweep(self.root,NOW,self.db,self.out,self.request,gate,clock=lambda:tick,pause=sleep,
                    budget=10 if mode=="deadline" else 34,announce=hints.append)
            self.assertEqual(len(waiting),0 if mode in ("deadline","limit") else 1)
            self.assertEqual(self.calls,[])
            self.assertFalse(hints)
    def test_wait_cannot_cross_reserved_seconds(self):
        start=NOW.replace(minute=39,second=3)
        with self.db:
            self.db.executemany("INSERT INTO starts VALUES(?)",[(start.timestamp()-54+i,) for i in range(6)])
        f.sweep(self.root,start,self.db,self.out,self.request,lambda t:(0,0),
                clock=lambda:start,pause=lambda s:self.fail("reserved slot"))
        self.assertEqual(self.calls,[])
    def test_warm_gate_and_disk_guard(self):
        from types import SimpleNamespace
        with patch("shutil.disk_usage",return_value=SimpleNamespace(free=200)):
            f.run(self.root,NOW,self.request,lambda now:(0,0),clock=lambda:NOW)
        self.assertFalse(self.calls)
        with self.db:
            self.db.executemany("INSERT INTO starts VALUES(?)",((self.stamp-10-i,) for i in range(6)))
        self.sweep()
        self.assertEqual(self.calls,[])
        self.sweep(now=NOW+timedelta(minutes=1))
        self.assertEqual(len(self.calls),2)
    def test_failure_keeps_cooldown_across_turns(self):
        def fail(now,params):
            raise _Failure("rate_limited",7200)
        self.sweep(request=fail)
        self.sweep(now=NOW+timedelta(hours=1))
        self.assertEqual(self.calls,[])
        self.assertGreaterEqual(self.db.execute("SELECT until FROM pauses").fetchone()[0],self.stamp+7200)
    def test_mismatched_close_conflict_and_out_of_day_do_not_advance(self):
        d,rows=self.plan()
        raw=self.rows([c[0] for c in rows])
        raw[239]["close"]=8.1
        raw.append({**raw[240],"close":9})
        raw[480]["trade_time"]="2026-12-20 09:31:00"
        raw[720]["close"]=float("nan")
        result=f.accept(self.db,d,rows,raw,self.stamp)
        self.assertEqual((result["verified"],result["incomplete"],result["close_mismatch"]),(20,3,1))
        with self.assertRaises(ValueError):
            f.seal(self.db,self.out,self.src,d,NOW)
        self.assertEqual(len(self.plan()[1]),2)
        self.assertEqual(len(self.plan(self.stamp+2101)[1]),6)
        self.assertFalse(books.books(self.root,NOW))
    def test_bad_reference_and_modified_settlement(self):
        self.source.execute("UPDATE coverage SET rows=20")
        self.source.commit()
        self.assertIsNone(self.plan())
        self.source.execute("UPDATE coverage SET rows=26")
        self.source.commit()
        self.assertIsNone(self.plan(self.stamp+60))
        future=self.stamp+22000
        for _ in range(2):
            d,batch=self.plan(future)
            f.accept(self.db,d,batch,self.rows([x[0] for x in batch]),future)
        self.source.execute("UPDATE bars SET close=9 WHERE code=?",(self.codes[0],))
        self.source.commit()
        with self.assertRaisesRegex(ValueError,"changed_roster"):
            f.seal(self.db,self.out,self.src,d,NOW)
        self.assertFalse(books.books(self.root,NOW))
        f.seed(self.db,self.src,self.out,d,future)
        self.assertEqual(f.counts(self.db,d),(26,25))

    def prepare_bj(self):
        code="920000.BJ"
        with self.source:
            self.source.execute("UPDATE bars SET code=? WHERE code=?",(code,self.codes[-1]))
            self.source.execute("CREATE TABLE chart_points(kind TEXT,code TEXT,day TEXT,minute TEXT,stamp TEXT,price REAL)")
            self.source.executemany("INSERT INTO chart_points VALUES('stock',?,?,?,?,?)",(
                (code,DAY,DAY+"T"+t,DAY+"T"+t+":00+08:00",v)
                for t,v in zip(("14:58","14:59","15:00"),(8.1,8.13,8))))
        return code

    def test_corroboration_rechecks_persisted_evidence_and_hides_rejected_print(self):
        import zlib
        code=self.prepare_bj()
        def fetch(t,params):
            rows=self.request(t,params)
            if code in params["ts_code"]:
                for row,v in zip(rows[-3:],(8.1,8.13,8.13)):
                    row["close"]=v
            return rows
        self.sweep(request=fetch)
        record=books.response(self.root,code,"view=minutes&day="+DAY,NOW)
        self.assertEqual(record["close_source"],"session_observation")
        self.assertEqual(record["close_at"],DAY+"T15:00:00+08:00")
        self.assertEqual(record["prices"][-3:],[8.1,8.13,8])
        self.assertNotIn("reported",record)
        self.assertNotIn("ticks",record)
        self.assertEqual(self.db.execute("SELECT sum(added) FROM verified_batches").fetchone(),(26,))
        self.assertNotIn("close_source",books.read(self.root,self.codes[0],DAY,books.books(self.root,NOW)))
        with closing(books.read_only(self.out/(DAY+".sqlite3"))) as db:
            raw=db.execute("SELECT body FROM instrument WHERE code=?",(code,)).fetchone()[0]
        for defect in range(9):
            data=json.loads(zlib.decompress(raw))
            self.assertEqual(data["reported"],8.13)
            if defect==0: data["ticks"][1][0]="920001.BJ"
            if defect==1: data["ticks"][0][1]="2026-12-22T14:58"
            if defect==2: data["ticks"][-1][2]=DAY+"T15:00:01+08:00"
            if defect==3: data["ticks"][-1][3]=8.01
            if defect==4: data["reported"]=8.12
            if defect==5: data["ticks"].pop()
            if defect==6: data["ticks"][0][3]=True
            if defect==7: data["source"]="daily"
            if defect==8: data["values"][-1]=8.00001
            bogus=zlib.compress(json.dumps(data).encode())
            with self.assertRaises(ValueError):
                books.decode(code,DAY,bogus,books.digest(code,DAY,bogus))

    def test_disagreement_with_any_anchor_stays_private_and_can_retry(self):
        code=self.prepare_bj()
        self.assertTrue(f.seed(self.db,self.src,self.out,DAY,self.stamp))
        batch=[(code,8,7,0)]
        def prices(tail):
            data=self.rows([code])
            for row,v in zip(data[-3:],tail):
                row["close"]=v
            return data
        original=prices((8.1,8.13,8.13))
        seen=f.close_observations(self.src,DAY,batch)
        for rows,ticks in [(original,{}),(original,{code:seen[code][:2]}),
                            (prices((8.11,8.13,8.13)),seen),(prices((8.1,8.13,8.12)),seen),
                            (prices((8.1,8.1,8.1)),seen)]:
            result=f.accept(self.db,DAY,batch,rows,self.stamp,observations=ticks)
            self.assertEqual(result["close_mismatch"],1)
            self.assertFalse(result["verified"])
        self.assertTrue(self.db.execute("SELECT 1 FROM close_issues").fetchone())
        self.assertFalse(self.db.execute("SELECT 1 FROM verified_batches").fetchone())
        self.assertEqual(f.counts(self.db,DAY),(26,0))
        batch=[(code,8,7,5)]
        result=f.accept(self.db,DAY,batch,original,self.stamp,observations=seen)
        self.assertEqual((result["verified"],result["observed_close"]),(1,1))
        self.assertFalse(self.db.execute("SELECT 1 FROM close_issues").fetchone())
        self.assertEqual(f.counts(self.db,DAY),(26,1))
        self.assertFalse(books.books(self.root,NOW))
        self.assertFalse(f.close_observations(self.src,"2026-12-22",batch)[code])
        with self.source:
            self.source.execute("DROP TABLE chart_points")
        self.assertFalse(f.close_observations(self.src,DAY,batch))

    def test_isolated_exchange_disagreement_does_not_delay_other_sessions(self):
        with self.source:
            self.source.execute("UPDATE coverage SET rows=60")
            self.source.executemany("INSERT INTO bars VALUES('stock',?,?,'equity_cache',8,7)",
                 [(f"601{i:03}.SH",DAY) for i in range(28)]+[(f"920{i:03}.BJ",DAY) for i in range(6)])
        def response(t,params):
            return [{**r,"close":8.1} if r["ts_code"].endswith(".BJ") else r for r in self.request(t,params)]
        self.sweep(request=response)
        self.assertEqual(f.counts(self.db,DAY),(60,54))
        start=NOW+timedelta(hours=1)
        self.sweep(request=response,now=start)
        self.assertEqual(self.db.execute("SELECT count(*) FROM pauses").fetchone(),(0,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM close_issues").fetchone(),(6,))
        f.report(self.db,self.out,start)
        rows=json.loads((self.out/f.STATUS).read_text())["in_progress"]
        self.assertEqual(rows[0]["unmatched_closes"],6)
        self.assertNotIn(".BJ",json.dumps(rows))
        self.assertEqual(self.db.execute("SELECT after,reason FROM sessions").fetchone(),
                         (int(start.timestamp())+2100,"close_review"))
        self.assertIsNone(self.plan(int(start.timestamp())+100))
        self.assertFalse(books.books(self.root,NOW))


    def test_only_whole_verified_exchanges_are_served_while_closes_are_rechecked(self):
        with self.source:
            self.source.execute("UPDATE coverage SET rows=60")
            self.source.executemany("INSERT INTO bars VALUES('stock',?,?,'equity_cache',8,7)",
                 [(f"000{i:03}.SZ",DAY) for i in range(28)]+[(f"920{i:03}.BJ",DAY) for i in range(6)])
        def disagree(t,params):
            return [{**r,"close":8.1} if r["ts_code"].endswith(".BJ") else r for r in self.request(t,params)]
        self.sweep(request=disagree)
        self.assertFalse(books.books(self.root,NOW))
        self.assertFalse(f.ready_venues(self.db,DAY))
        later=NOW+timedelta(hours=1)
        self.sweep(request=disagree,now=later)
        idx=books.books(self.root,later)
        self.assertEqual(idx[DAY]["venues"],["SH","SZ"])
        self.assertEqual((idx[DAY]["stocks"],idx[DAY]["eligible"]),(54,60))
        for code in ("600000.SH","000000.SZ"):
            self.assertEqual(books.response(self.root,code,"view=minutes",later)["sessions"],[DAY])
            self.assertEqual(books.response(self.root,code,"view=minutes&day="+DAY,later)["prices"],[8]*240)
        self.assertEqual(books.response(self.root,"920000.BJ","view=minutes",later)["sessions"],[])
        self.assertIsNone(books.read(self.root,"920000.BJ",DAY,idx))
        self.assertEqual(self.db.execute("SELECT reason FROM sessions").fetchone(),("paired",))
        self.assertEqual(f.counts(self.db,DAY),(60,54))
        f.report(self.db,self.out,later)
        self.assertEqual(json.loads((self.out/f.STATUS).read_text())["in_progress"],[])
        self.assertEqual(self.db.execute("SELECT sum(added) FROM verified_batches").fetchone(),(54,))
        self.sweep(now=later+timedelta(hours=6))
        final=books.books(self.root,later)
        self.assertNotIn("venues",final[DAY])
        self.assertEqual(final[DAY]["stocks"],60)
        self.assertEqual(books.response(self.root,"920000.BJ","view=minutes",later)["sessions"],[DAY])
        self.assertEqual(f.counts(self.db,DAY),(0,0))
        self.assertFalse(self.db.execute("SELECT 1 FROM close_rechecks").fetchone())
        self.assertEqual(self.db.execute("SELECT sum(added) FROM verified_batches").fetchone(),(6,))

    def test_identical_second_read_required_before_venue_review(self):
        code=self.prepare_bj()
        f.seed(self.db,self.src,self.out,DAY,self.stamp)
        def attempt(at,v,n):
            data=self.rows([code])
            data[-1]["close"]=v
            f.accept(self.db,DAY,[(code,8,7,n)],data,at)
        attempt(self.stamp,8.11,0)
        attempt(self.stamp+2100,8.12,1)
        self.assertFalse(self.db.execute("SELECT 1 FROM close_rechecks").fetchone())
        attempt(self.stamp+2102,8.12,2)
        self.assertFalse(self.db.execute("SELECT 1 FROM close_rechecks").fetchone())
        attempt(self.stamp+4800,8.12,3)
        self.assertFalse(f.ready_venues(self.db,DAY)) # unverified Shanghai rows
        with self.assertRaisesRegex(ValueError,"missing_jobs"):
            f.seal(self.db,self.out,self.src,DAY,NOW,venues=True)
        self.assertFalse(books.books(self.root,NOW))

    def prepare_close_groups(self):
        sh=self.codes+[f"601{i:03}.SH" for i in range(190)]
        sz=[f"000{i:03}.SZ" for i in range(216)]
        bj=[f"920{i:03}.BJ" for i in range(48)]
        with self.source:
            self.source.execute("UPDATE coverage SET rows=480")
            self.source.executemany("INSERT INTO bars VALUES('stock',?,?,'equity_cache',8,7)",
                [(c,DAY) for c in sh[26:]+sz+bj])
        self.assertTrue(f.seed(self.db,self.src,self.out,DAY,self.stamp))
        for codes in (sh,sz,bj):
            for start in range(0,len(codes),24):
                current=codes[start:start+24]
                rows=self.rows(current)
                if codes is bj:
                    for r in rows:
                        if r["trade_time"][11:16] in ("14:59","15:00"):
                            r["close"]=8.1
                f.accept(self.db,DAY,[(c,8,7,0) for c in current],rows,self.stamp)
        self.assertEqual(f.counts(self.db,DAY),(480,432))
        self.assertIsNone(self.plan(self.stamp+2099))
        self.assertFalse(f.ready_venues(self.db,DAY))
        return bj

    def held_close(self,t,params):
        return [{**r,"close":8.1} if r["trade_time"][11:16] in ("14:59","15:00") else r
                for r in self.request(t,params)]

    def test_mature_identical_groups_do_not_renew_each_others_cooldown(self):
        bj=self.prepare_close_groups()
        start=NOW+timedelta(hours=1)
        later=start+timedelta(seconds=60)
        self.sweep(request=self.held_close,now=start)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0]["ts_code"].split(","),bj[:24])
        self.assertEqual(self.db.execute("SELECT count(*) FROM close_rechecks").fetchone(),(24,))
        self.assertEqual(self.db.execute("SELECT after,reason FROM sessions").fetchone(),
                         (int(later.timestamp()),"close_review"))
        self.assertFalse(books.books(self.root,start))
        self.assertIsNone(self.plan(int(later.timestamp())-1))
        self.assertEqual(self.db.execute("SELECT min(retry) FROM jobs WHERE attempt=2").fetchone(),
                         (int(start.timestamp())+21600,))
        self.sweep(request=self.held_close,now=later,gate=lambda t:(1,0))
        self.assertEqual(len(self.calls),1)
        self.sweep(request=self.held_close,now=later)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[1]["ts_code"].split(","),bj[24:])
        info=books.books(self.root,later)[DAY]
        self.assertEqual((info["stocks"],info["eligible"],info["venues"]),(432,480,["SH","SZ"]))
        self.assertEqual(f.counts(self.db,DAY),(480,432))
        self.assertIsNone(books.read(self.root,bj[0],DAY,{DAY:info}))
        self.assertEqual(self.db.execute("SELECT sum(added) FROM verified_batches").fetchone(),(432,))

    def test_changed_repeat_or_unconfirmed_job_keeps_whole_date_protection(self):
        bj=self.prepare_close_groups()
        start=NOW+timedelta(hours=1)
        def changed(t,params):
            return [{**r,"close":8.2} if r["ts_code"]==bj[1] else r
                    for r in self.held_close(t,params)]
        self.sweep(request=changed,now=start)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.db.execute("SELECT after,reason FROM sessions").fetchone(),
                         (int(start.timestamp())+2100,"close_review"))
        self.assertIsNone(self.plan(int(start.timestamp())+2099))
        self.assertFalse(books.books(self.root,start))
        self.assertFalse(f.ready_venues(self.db,DAY))

    def test_second_read_requires_intact_time_guards_on_other_jobs(self):
        bj=self.prepare_close_groups()
        at=self.stamp+3600
        batch=[(c,8,7,1) for c in bj[:24]]
        params=dict(ts_code=",".join(bj[:24]),freq="1min",start_date=DAY+" 09:30:00",end_date=DAY+" 15:00:59")
        f.accept(self.db,DAY,batch,self.held_close(NOW,params),at)
        self.assertEqual(f.review_delay(self.db,DAY,batch,at),60)
        self.assertEqual(f.review_delay(self.db,DAY,batch,at+1),2100)
        self.assertEqual(f.review_delay(self.db,DAY,[(bj[0],8,7,2)],at),2100)
        with self.db:
            self.db.execute("UPDATE jobs SET retry=? WHERE attempt=1 AND body IS NULL",(at+185,))
        self.assertEqual(f.review_delay(self.db,DAY,batch,at),185)
        for change,params in (
            ("UPDATE jobs SET retry=? WHERE code=?",(at+60,bj[2])),
            ("UPDATE jobs SET retry=0 WHERE code=?",(bj[-1],)),
            ("UPDATE jobs SET attempt=0 WHERE code=?",(bj[-1],)),
            ("DELETE FROM close_issues WHERE code=?",(bj[-1],)),
            ("DELETE FROM close_rechecks WHERE code=?",(bj[4],)),
            ("UPDATE close_issues SET previous=7 WHERE code=?",(bj[5],)),
            ("UPDATE jobs SET body=NULL WHERE code='600001.SH'",()),
        ):
            with self.subTest(change=change):
                self.db.execute("SAVEPOINT change")
                self.db.execute(change,params)
                self.assertEqual(f.review_delay(self.db,DAY,batch,at),2100)
                self.db.execute("ROLLBACK TO change")
                self.db.execute("RELEASE change")

    def test_separate_close_reviews_cannot_consume_every_extraction_slot(self):
        self.db.executemany("INSERT INTO sessions VALUES(?, 'hash', 60, 0, 'paired')",
                            [(f"2026-12-{day:02}",) for day in range(10,16)])
        self.db.commit()
        self.assertEqual(self.plan()[0],DAY)
        f.drop(self.db,DAY)
        self.db.execute("UPDATE sessions SET reason='reading'")
        self.db.commit()
        self.assertIsNone(self.plan())
        # An unstarted newer date cannot prevent a pending older one from resuming.
        self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,0,0,NULL,NULL)",("2026-12-10","920123.BJ",8,7))
        self.db.commit()
        self.assertEqual(f.plan(self.db,self.src,self.out,[DAY,"2026-12-10"],self.stamp)[0],"2026-12-10")

    def test_corruption_never_escapes(self):
        for _ in range(2):
            d,batch=self.plan()
            f.accept(self.db,d,batch,self.rows([x[0] for x in batch]),self.stamp)
        self.db.execute("UPDATE jobs SET checksum='bad' WHERE code=?",(self.codes[0],))
        self.db.commit()
        with self.assertRaisesRegex(ValueError,"checksum"):
            f.seal(self.db,self.out,self.src,d,NOW)
        f.seed(self.db,self.src,self.out,d,self.stamp)
        self.assertEqual(f.counts(self.db,d),(26,25))
        self.assertFalse(books.books(self.root,NOW))
