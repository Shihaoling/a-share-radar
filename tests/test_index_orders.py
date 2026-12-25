"""Production source contracts for the mainland index sub-chart."""
from copy import deepcopy
from datetime import datetime, timedelta
from http.client import RemoteDisconnected
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"deploy/tencent-preview")]
import index_orders as io
import order_h5 as h5
import index_order_minutes as repair
import order_push as push
import order_session as session

DAY="2026-12-24"
SYMBOL="sh000300"
NETS=[-50_000_000,-35_000_000,-15_000_000,12_000_000,38_000_000]


def when(t,day=DAY):
    return datetime.fromisoformat(day+"T"+t+"+08:00")


def directory(t="10:05:12"):
    rows=[]
    for j,(market,code,name) in enumerate(io.INDICES.values(),1):
        row=dict(f12=code,f13=market,f14=name,f124=int(when(t).timestamp()),f62=NETS[0]*j)
        for field,(buy,sell) in zip((64,70,76,82),((10,45),(15,30),(37,25),(48,10))):
            for i,v in enumerate((buy,sell,buy-sell)):
                row["f"+str(field+i)]=j*v*1_000_000
        rows.append(row)
    return dict(diff=rows,total=len(rows))


def daily(key):
    m,c,n=io.INDICES[key]
    j=list(io.INDICES).index(key)+1
    suffix=","+",".join(str(NETS[i]*j) for i in [0,4,3,2,1])
    return dict(market=m,code=c,name=n,klines=[day+suffix for day in ("2026-12-23",DAY)])


def snapshot(key,t):
    return io.observations(directory(t),when(t))[key]


class IndexOrders(unittest.TestCase):
    def test_disconnected_batch_rechecks_only_next_missing_boundary_after_publishing(self):
        client=session.Client()
        clock=[when("10:05:06")]
        def advance(seconds):
            clock[0]+=timedelta(seconds=seconds)
        with (TemporaryDirectory() as folder,
              patch.object(session.timer,"monotonic",side_effect=lambda:clock[0].timestamp()),
              patch.object(session.timer,"sleep",side_effect=advance) as wait,
              patch.object(session.flow,"shanghai_now",side_effect=lambda value=None:value or clock[0]),
              patch.object(session.flow,"request",side_effect=RemoteDisconnected()) as batch):
            out=Path(folder)
            def last(key):
                return json.loads((out/f"index-orders-{key}.json").read_bytes())["samples"][-1][0]
            def delayed(url):
                self.assertEqual(url,h5.QUOTES)
                self.assertEqual(clock[0],when("10:06:12"))
                self.assertEqual(last("sh000001"),"10:06:03")
                self.assertEqual(last("sh000300"),"10:05:33")
                data=directory("10:06:09")
                client.index_inputs[url]=data
                return data
            client.index_inputs[h5.QUOTES]=directory("10:04:33")
            with patch.object(client,"read",side_effect=delayed) as recheck:
                client.publish_indices(clock[0],output=out,live_root=None)
                batch.assert_called_once_with(io.SIX_QUOTES)
                recheck.assert_not_called()
                # No extra half-minute probe or extra request with all six current.
                for t in ("10:05:36","10:06:06"):
                    clock[0]=when(t)
                    client.index_inputs[h5.QUOTES]=directory(t)
                    client.freshen(clock[0])
                recheck.assert_not_called()
                prior=directory("10:05:33")
                prior["diff"][:2]=directory("10:06:03")["diff"][:2]
                client.index_inputs[h5.QUOTES]=prior
                client.publish_indices(clock[0],output=out,live_root=None)
                for i,k in enumerate(io.INDICES):
                    self.assertEqual(last(k),"10:06:03" if i<2 else "10:06:09")
                client.freshen(clock[0])
                recheck.assert_called_once_with(h5.QUOTES)
                wait.assert_called_once_with(6)
                self.assertEqual(batch.call_count,1)

    def test_failed_recheck_preserves_first_directory_and_respects_retry_window(self):
        client=session.Client()
        original=directory("10:04:33")
        client.index_inputs[h5.QUOTES]=original
        client.network_outage=True
        client.next_batch=float('inf')
        def failed(url):
            client.index_inputs[url]=None
            raise OSError("transport interrupted")
        with (patch.object(client,"read",side_effect=failed) as probe,
              patch.object(session.flow,"shanghai_now",return_value=when("10:05:12")),
              patch.object(session.timer,"monotonic",return_value=100)):
            client.freshen(when("10:05:06"))
            self.assertIs(client.index_inputs[h5.QUOTES],original)
            self.assertGreaterEqual(client.next_probe,220)
            client.freshen(when("10:05:06"))
            probe.assert_called_once_with(h5.QUOTES)

    def test_no_delayed_read_when_throttled_late_or_first_read_failed(self):
        client=session.Client()
        client.index_inputs[h5.QUOTES]=directory("10:04:33")
        error=HTTPError(io.SIX_QUOTES,429,"rate limited",{"Retry-After":"20000"},None)
        with (patch.object(session.flow,"request",side_effect=error) as batch,
              patch.object(client,"read") as probe,
              patch.object(session.timer,"monotonic",return_value=100),
              patch.object(session.flow,"shanghai_now",return_value=when("10:05:06")) as wall,
              patch.object(session.timer,"sleep") as wait):
            client.freshen(when("10:05:06"))
            self.assertEqual(client.cooldown,20100)
            self.assertFalse(client.network_outage)
            wall.return_value=when("10:06:06")
            client.freshen(when("10:06:06"))
            batch.assert_called_once()
            client.network_outage=True
            client.next_batch=1000
            client.next_probe=0
            client.freshen(when("10:06:06"))
            client.cooldown=0
            with patch.object(session.flow,"shanghai_now",return_value=when("10:06:16")):
                client.freshen(when("10:06:06"))
                self.assertEqual(client.next_probe,0)
            client.next_probe=0
            client.index_inputs[h5.QUOTES]=None
            wall.return_value=when("10:07:06")
            client.freshen(when("10:07:06"))
            wait.assert_not_called()
            probe.assert_not_called()

    def test_recheck_rejects_counter_rollbacks_and_wrong_minute_even_with_valid_totals(self):
        primary=directory("10:04:33")
        recovered=directory("10:05:09")
        for field in ("f64","f65"):
            recovered["diff"][0][field]-=1
        recovered["diff"][1]["f124"]=int(when("10:05:16").timestamp())
        recovered["diff"][2]["f124"]=int(when("10:04:56").timestamp())
        recovered["diff"][3]["f124"]=int(when("10:05:09","2026-12-23").timestamp())
        seen={h5.QUOTES:primary}
        n=io.freshen(seen,when("10:05:06"),lambda _:recovered,clock=lambda:when("10:05:12"))
        self.assertEqual(n,2)
        for i,value in enumerate(io.observations(seen[h5.QUOTES],when("10:05:12")).values()):
            self.assertEqual(value[1][0],"10:04:33" if i<4 else "10:05:09")

    def test_batched_fallback_only_replaces_stale_verified_boundaries(self):
        now=when("10:05:06")
        primary=directory("10:04:33")
        fresh=directory("10:05:03")
        primary["diff"][0]=directory("10:05:01")["diff"][0]
        fresh["diff"][2]["f14"]="其他指数"
        fresh["diff"][3]["f124"]=int(when("10:04:45").timestamp())
        read=Mock(return_value=fresh)
        seen={h5.QUOTES:primary}
        self.assertEqual(io.freshen(seen,now,read),3)
        read.assert_called_once_with(io.SIX_QUOTES)
        points=io.observations(seen[h5.QUOTES],now)
        self.assertEqual(points["sh000001"][1][0],"10:05:01")
        self.assertEqual(points["sz399006"][1][0],"10:04:33")
        self.assertEqual(points["sh000300"][1][0],"10:04:33")
        self.assertEqual(points["sh000688"][1][0],"10:05:03")
        io.freshen(seen,when("10:05:36"),read)
        io.freshen({h5.QUOTES:directory("10:05:04")},now,read)
        io.freshen(seen,when("18:00:01"),read)
        self.assertEqual(read.call_count,1)

    def test_push_replay_keeps_existing_samples_and_rejects_wrong_or_decreasing_legs(self):
        now=when("16:21:17")
        key="sh000001"
        close=snapshot(key,"15:00:00")
        initial=io.update(key,now,{},close,io.day_rows(daily(key),key,now))
        initial["samples"].insert(0,snapshot(key,"09:30:05")[1])
        with TemporaryDirectory() as t:
            folder=Path(t)
            for stamp in ("09:31:08","09:31:03","09:31:12","09:31:32","09:32:01","09:33:01","09:34:01"):
                row=directory(stamp)["diff"][0]
                if stamp=="09:33:01":
                    row["f64"]+=1_000_000
                    row["f66"]+=1_000_000
                    row["f62"]+=1_000_000
                if stamp=="09:34:01":
                    row["f13"]=0
                push.remember(row,when(stamp),folder)
            result=repair.replay_push(initial,key,now,folder/DAY)
            self.assertEqual(result["recovered_push"],["09:31:03","09:32:01"])
            self.assertEqual(repair.gross_coverage(result),[2]*5)
            self.assertEqual(repair.replay_push(result,key,now,folder/DAY),result)
            self.assertEqual(initial["samples"],[result["samples"][0],result["samples"][-1]])
            self.assertEqual(repair.replay_push(initial,key,when("16:00:00","2026-12-25"),folder/DAY),initial)
            for change in (dict(currency="USD"),dict(source="other"),dict(code="sz399001"),
                           dict(samples=[["12:10:00",*([1]*8)],initial["samples"][-1]])):
                with self.assertRaises(ValueError):
                    repair.replay_push(dict(initial,**change),key,now,folder/DAY)
            late=[initial["samples"][0],list(initial["samples"][-1])]
            late[-1][1]+=1
            mismatched=dict(initial,samples=late)
            self.assertEqual(repair.replay_push(mismatched,key,now,folder/DAY),mismatched)

    def test_directory_independent_validation_by_exchange_code_and_name(self):
        now=when("10:05:17")
        data=directory()
        values=io.observations(data,now)
        self.assertEqual(set(values),set(io.INDICES))
        self.assertEqual(values[SYMBOL][1],["10:05:12",40_000_000,180_000_000,60_000_000,
            120_000_000,148_000_000,100_000_000,192_000_000,40_000_000])
        self.assertFalse(io.observations(dict(data,total=9),now))
        for field,bad in (("f14","沪深301"),("f13",0),("f64",-1),("f72",0),("f62","-"),
                          ("f124",when("10:06:00").timestamp()),("f124",when("15:00:00","2026-12-23").timestamp())):
            x=deepcopy(data)
            x["diff"][3][field]=bad
            self.assertEqual(set(io.observations(x,now)),set(io.INDICES)-{SYMBOL})
        dup=dict(total=7,diff=data["diff"]+[data["diff"][3]])
        self.assertNotIn(SYMBOL,io.observations(dup,now))

    def test_no_rollover_no_summing_and_no_lunch_axis(self):
        record={}
        for t in ("09:30:03","09:30:20","09:30:40","10:02:02","11:30:18","12:14:06","13:00:02","15:29:11"):
            record=io.update(SYMBOL,when(t),record,snapshot(SYMBOL,t))
        self.assertEqual([r[0] for r in record["samples"]],
            ["09:30:03","09:30:40","10:02:02","11:30:00","13:00:02","15:00:00"])
        self.assertEqual(record["samples"][-1][1],40_000_000)
        self.assertEqual(record,io.update(SYMBOL,when("15:35:01"),record,snapshot(SYMBOL,"15:00:01")))
        self.assertFalse(io.update(SYMBOL,when("09:31:00","2026-12-25"),record)["samples"])
        self.assertRaises(ValueError,io.update,"sz399006",when("15:32:00"),record)
        self.assertFalse(record["history"])

    def test_minute_boundaries_survive_jittered_half_minute_slots(self):
        record={}
        for t in ("09:30:03","09:30:29","09:30:57","09:31:02","09:31:32","09:32:01"):
            record=io.update(SYMBOL,when(t),record,snapshot(SYMBOL,t))
        self.assertEqual([r[0] for r in record["samples"]],
                         ["09:30:03","09:30:29","09:31:02","09:31:32","09:32:01"])

    def test_temporary_table_failure_only_uses_matching_fresh_exchange_legs(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            valid=directory("10:05:01")["diff"]
            sh,sz=valid[:2]
            del sh["f14"]
            del sz["f14"]
            (root/"000001.json").write_text(json.dumps(sh))
            (root/"399001.json").write_text(json.dumps(valid[2]))
            now=when("10:05:06")
            obs={}
            io.supplement(obs,now,root,None)
            self.assertEqual(set(obs),{"sh000001"})
            self.assertEqual(obs["sh000001"][1][0],"10:05:01")
            io.supplement(obs,now,None,dict(diff=[sh,sz]))
            self.assertEqual(set(obs),{"sh000001","sz399001"})
            self.assertEqual(obs["sz399001"][1][1],20_000_000)
            for bad in (dict(sh,f13=0),dict(sh,f70=-1),dict(sh,f14="上证50"),
                        dict(sh,f124=int(when("10:04:32").timestamp()))):
                residue={}
                io.supplement(residue,now,None,dict(diff=[bad,sz]))
                self.assertEqual(set(residue),{"sz399001"})
            primary=io.observations(directory("10:05:00"),now)
            io.supplement(primary,now,root,dict(diff=[sh,sz]))
            self.assertEqual({item[1][0] for item in primary.values()},{"10:05:00"})
            stale=io.observations(directory("10:04:02"),now)
            io.supplement(stale,now,root,dict(diff=[sh,sz]))
            self.assertEqual(stale["sh000001"][1][0],"10:05:01")
            self.assertEqual(stale[SYMBOL][1][0],"10:04:02")

    def test_daily_book_requires_identity_reconciles_gross_and_accepts_corrections(self):
        now=when("15:01:17")
        item=daily(SYMBOL)
        values=io.day_rows(item,SYMBOL,now)
        self.assertNotIn(DAY,io.day_rows(item,SYMBOL,when("15:00:36")))
        self.assertRaises(ValueError,io.day_rows,item,"sz399001",now)
        self.assertRaises(ValueError,io.day_rows,dict(item,name="中证500"),SYMBOL,now)
        self.assertEqual(values[DAY],[4*v for v in NETS])
        trade=snapshot(SYMBOL,"15:00:02")
        saved=io.update(SYMBOL,now,{},trade,values)
        self.assertEqual(saved["history"][-1][6:],trade[1][1:])
        self.assertEqual(len(saved["history"][0]),6)
        wrong=deepcopy(trade)
        wrong[1][3]+=1_000_000
        self.assertEqual(io.update(SYMBOL,now,saved,wrong),saved)
        lower=deepcopy(values)
        lower[DAY][0]-=2_000_000
        lower[DAY][1]-=2_000_000
        changed=io.update(SYMBOL,now,saved,None,lower)
        self.assertEqual(len(changed["history"][-1]),6)
        self.assertEqual(len(saved["history"][-1]),14)
        tomorrow=io.update(SYMBOL,when("09:30:15","2026-12-25"),saved,None,values)
        self.assertEqual(tomorrow["history"],saved["history"])
        self.assertNotIn("source_time",tomorrow)

    def test_rolling_history_keeps_known_boundary_without_freezing_interior(self):
        now=when("16:21:17")
        values=io.day_rows(daily(SYMBOL),SYMBOL,now)
        initial=io.update(SYMBOL,now,{},snapshot(SYMBOL,"15:00:00"),values)
        short=io.update(SYMBOL,now,initial,None,{DAY:values[DAY]})
        self.assertEqual(initial,short)
        correction=[n*2 for n in values[DAY]]
        changed={"2026-12-23":correction,DAY:values[DAY]}
        self.assertEqual(io.update(SYMBOL,now,initial,None,changed),initial)
        before={"2026-12-22":values[DAY],**changed}
        amended=io.update(SYMBOL,now,initial,None,before)
        self.assertEqual(amended["history"][1],["2026-12-23",*correction])
        self.assertEqual(amended["history"][-1],initial["history"][-1])

    def test_one_public_read_for_six_and_no_repeat_when_source_unavailable(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            read=Mock(return_value=directory())
            io.collect(when("10:05:17"),read,{},out)
            read.assert_called_once_with(h5.QUOTES)
            files=sorted(out.glob("index-orders-*.json"))
            self.assertEqual(len(files),6)
            before=[p.read_bytes() for p in files]
            for p in files:
                self.assertEqual(p.stat().st_mode & 0o777,0o644)
                self.assertEqual(p.stem,"index-orders-"+json.loads(p.read_text())["code"])
            read.reset_mock()
            io.collect(when("10:05:47"),read,{h5.QUOTES:None},out)
            io.collect(when("10:05:47"),read,{h5.QUOTES:directory()},out)
            io.collect(when("10:05:47","2026-12-26"),read,{},out)
            read.assert_not_called()
            self.assertEqual(before,[p.read_bytes() for p in files])

    def test_staggered_closing_reads_and_exchange_response_reuse(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            urls={url:key for key,url in io.DAYS.items()}
            read=Mock(side_effect=lambda url:daily(urls[url]))
            for t in ("15:01:17","15:01:47","15:02:17","15:02:47","15:03:17"):
                shared={url:daily(urls[url]) for url in h5.DAYS}
                io.collect(when(t),read,{h5.QUOTES:directory("15:00:03"),**shared},out)
            calls=[call.args[0] for call in read.call_args_list]
            self.assertEqual(len(calls),4)
            self.assertEqual(set(calls),set(urls)-set(h5.DAYS))
            for f in out.glob("index-orders-*.json"):
                self.assertEqual(len(json.loads(f.read_text())["history"][-1]),14)

    def test_exact_public_files_and_asset_cache_versions(self):
        import hashlib
        import re
        conf=(ROOT/"deploy/tencent-preview/nginx.conf").read_text()
        rules=re.findall(r'location ~ "([^"]*index-orders-[^"]*)"',conf)
        self.assertEqual(len(rules),2)
        for rule in rules:
            for key in io.INDICES:
                self.assertIsNotNone(re.fullmatch(rule,"/data/capital-flows/index-orders-"+key+".json"))
            for suffix in ("HSI","sh600000","sh000001/../index-orders-sh000001","sh000001X"):
                self.assertIsNone(re.fullmatch(rule,"/data/capital-flows/index-orders-"+suffix+".json"))
        reader=(ROOT/"web/tide.js").read_text()
        for file in ("index-orders.js","index-orders.css","daily-flows.js"):
            self.assertIn('/'+file+'?v='+hashlib.sha256((ROOT/"web"/file).read_bytes()).hexdigest()[:16],reader)
