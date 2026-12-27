"""Test date bounds, unadjusted prices and real observations without external I/O."""
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

import equity_hongkong as h
import equity_board as board
from test_equity_board import NOW, fields, wire


CODE = "00700.HK"
DAY = "2026-12-18"
LISTED = {CODE:"2004-06-16"}
REPORT = b"""
DATE: 18 DEC 2026
<a name = "quotations">
  SHARES TRADED/ TURNOVER ($)
 * 700 TENCENT          HKD   345.00   -    347.60     19,393,266
                               341.00   -    339.00     6,627,108,527
    25 COMPANY          HKD      4.15   -      -        -
                                 4.15   -      -        -
<a name = "sales_all">
"""


class HongKongHistoryTest(unittest.TestCase):
    def test_temporary_counter_only_for_announced_window_and_verified_identity(self):
        permanent,temporary="01150.HK","02988.HK"
        listed={permanent:"2011-05-23"}
        item=b"2988 MILAN STATION    HKD    0.33     0.35     0.335              70,400\n       0.335    0.335    0.335              23,778\n"
        doc=REPORT.replace(b" * 700 ",item+b" * 700 ")
        rows=h.exchange_rows(doc,DAY,listed)
        self.assertEqual(rows,[(permanent,DAY,.335,.33,None,.335,.335,70400,23778,"hkex")])
        self.assertFalse(h.exchange_rows(doc,DAY,{permanent:"2026-01-08"}))
        self.assertFalse(h.exchange_rows(doc.replace(b'MILAN STATION',b'OTHER'),DAY,listed))
        self.assertFalse(h.exchange_rows(doc.replace(b'18 DEC',b'31 DEC'),"2026-12-31",listed))
        self.assertEqual(board.counter_code(permanent,"2026-12-15"),permanent)
        self.assertEqual(board.counter_code(permanent,"2026-12-16"),temporary)
        self.assertEqual(board.counter_code(permanent,"2026-12-30"),temporary)
        self.assertEqual(board.counter_code(permanent,"2026-12-31"),permanent)

    def test_live_and_minutes_follow_the_exclusive_counter_without_renaming_the_instrument(self):
        c,alternate="01150.HK","02988.HK"
        day=NOW.date().isoformat()
        listings={c:[c,"米兰站","HKD","2011-05-23","",10000,"MLZ"]}
        board.apply_counters(listings,day)
        self.assertEqual(listings[c][5:],[2000,"MLZ",alternate])
        def fetch(codes):
            self.assertEqual(codes,[alternate])
            return {c:{"quote_date":day,"no_trade":True},alternate:{"quote_date":day,"price":.335}}
        self.assertEqual(board.counter_quotes([c],listings,day,fetch),{c:{"quote_date":day,"price":.335}})
        packet={"data":{"hk02988":{"data":{"date":"20261221","data":["1105 0.335 40000"]}}},"code":0}
        with closing(sqlite3.connect(":memory:")) as db,patch.object(h,"remote",return_value=packet) as get:
            db.executescript(h.SCHEMA)
            self.assertTrue(h.run_job(db,(f"minute/{c}/{day}","minute",c,day,day),NOW))
            get.assert_called_once_with(h.MINUTE+"hk02988")
            self.assertEqual(db.execute("SELECT code FROM minutes").fetchall(),[(c,)])
        board.apply_counters(listings,"2026-12-31")
        self.assertEqual(listings[c][5:],[5000,"MLZ"])

    def test_odd_lots_page_breaks_currencies_and_zero_volume(self):
        raw=REPORT.split(b" * 700")[0]+b"""
     46 NAME             HKD   1.16   1.16     -                  4,000
</font></pre><pre><font size='1'>                               1.16  1.145     -                  4,620
  80700 NAME-R           CNY   291    300      302                4,600
                               300    299      290            1,376,240
    770 USD NAME         USD   0.17   0.17     0.18               4,400
                               0.17   0.17     0.16                 750
    130 ONE SHARE        HKD   0.17   0.185    -                      1
                               0.17   0.168    -                      -
     25 NO TRADES        HKD   4.15   -        -                      -
                               4.15   -        -                      -
<a name = "sales_all">"""
        codes={c+".HK":h.FIRST for c in ("00046","80700","00770","00130","00025")}
        units={}
        r={a[0]:a for a in h.exchange_rows(raw,DAY,codes,currencies=units)}
        self.assertEqual(len(r),4)
        self.assertEqual(r["00046.HK"][5:9],(None,None,4000,4620))
        self.assertEqual(r["00130.HK"][7:9],(1,None))
        self.assertEqual((units["00770.HK"],units["80700.HK"]),("USD","CNY"))
        self.assertFalse(h.exchange_rows(raw.replace(b"4,000",b"0"),DAY,{"00046.HK":h.FIRST}))
        self.assertFalse(h.exchange_rows(raw.replace(b"4,620",b"--"),DAY,{"00046.HK":h.FIRST}))

    def test_a_local_publish_failure_reuses_the_committed_report(self):
        from pathlib import Path
        from datetime import datetime
        service=(Path(h.__file__).with_name("ashare-equity-hongkong.service")).read_text()
        self.assertIn("ProtectSystem=strict",service)
        self.assertIn("ReadWritePaths=-/var/lib/ashare-radar-preview/quote-output/equities",service)
        now=datetime.fromisoformat("2026-12-18T21:00:00+08:00")
        with closing(sqlite3.connect(":memory:")) as db, patch.object(h,"settle_board") as publish:
            db.executescript(h.SCHEMA)
            publish.side_effect=OSError("write unavailable")
            h.capture(db,now,LISTED,fetch=lambda url:REPORT)
            self.assertEqual(db.execute("SELECT count(*) FROM prices").fetchone(),(1,))
            self.assertEqual(db.execute("SELECT count(*) FROM publications").fetchone(),(1,))
            self.assertIn("main-v2/"+DAY,h.ready(db,now))
            publish.side_effect=None
            h.publish_waiting(db,now,LISTED)
            self.assertEqual(publish.call_count,2)
            self.assertEqual(publish.call_args.args[1][0][0],CODE)
            self.assertEqual(db.execute("SELECT count(*) FROM publications").fetchone(),(0,))

    def test_published_rows_use_the_committed_previous_and_open(self):
        from datetime import datetime
        now=datetime.fromisoformat(DAY+"T21:00:00+08:00")
        with closing(sqlite3.connect(":memory:")) as db, patch.object(h,"settle_board") as publish:
            db.executescript(h.SCHEMA)
            db.execute(h.INSERT_BAR,(CODE,DAY,340,345,346,348,339,5,1700,"tencent_checked"))
            row=(CODE,DAY,341,None,None,347.6,339,7,2400,"hkex")
            with patch.object(h,"exchange_rows",return_value=[row]):
                h.capture(db,now,LISTED,fetch=lambda url:REPORT)
            self.assertEqual(publish.call_args.args[1][0][2:5],[341,345,346])

    def test_main_publication_failure_does_not_defer_gem(self):
        import datetime as dt
        now=dt.datetime.fromisoformat("2026-12-18T21:00:00+08:00")
        with closing(sqlite3.connect(":memory:")) as db,patch.object(h,"settle_board") as publish:
            db.executescript(h.SCHEMA)
            listed={**LISTED,"08299.HK":h.FIRST}
            replies=[]
            def get(url):
                replies.append(url)
                if "/GEM/" not in url:
                    raise h.HTTPError(url,404,"pending",{},None)
                return REPORT.replace(b"* 700",b"* 8299")
            for offset in (0,1):
                h.capture(db,now+dt.timedelta(minutes=offset),listed,fetch=get)
            self.assertEqual(len(replies),2)
            self.assertTrue(replies[1].endswith("/GEM/e_G261218.htm"))
            self.assertEqual(db.execute("SELECT code FROM prices").fetchall(),[("08299.HK",)])
            self.assertEqual(publish.call_count,1)
            self.assertFalse("exchange_pause" in h.ready(db,now))
            self.assertEqual(h.exchange_due(now+dt.timedelta(hours=1),h.ready(db,now+dt.timedelta(hours=1))),
                             ("main-v2/"+DAY,DAY))

    def test_settlement_only_attaches_turnover_to_matching_dates_prices_and_volume(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp,patch.object(h,"PRIVATE",Path(tmp)), \
                patch.object(h,"PUBLIC",Path(tmp)/"out"),patch.object(h,"publish_first"):
            code="80700.HK"
            catalog={"HK":[[code,"腾讯-R","HKD","2023-06-19"]]}
            h.publish(h.PUBLIC/"catalog.json",catalog)
            entry=(code,DAY,300.,295.,None,None,None,22,6600.,"hkex")
            for price,volume,d in [(301,22,DAY),(300,20,DAY),(300,22,"2026-12-17"),(300,22,DAY)]:
                q=board.encode(dict(price=price,volume=volume,quote_timestamp=d+"T16:05:22+08:00",previous_close=295.))
                snap={"day":DAY,"fields":board.QUOTE_KEYS,"items":{code:q}}
                h.publish(h.PUBLIC/"hk.json",snap)
                h.settle_board(DAY,[entry],{code:"CNY"},{code:"2023-06-19"})
                snap=h.read_packet(h.PUBLIC/"hk.json")
                good=d==DAY and volume==22 and price==300
                self.assertEqual(snap["confirmed"],[code] if good else [])
                self.assertEqual(snap["items"][code][8],6600. if good else None)
                self.assertEqual(snap["items"][code][2],q[2])
                self.assertEqual(h.read_packet(h.PUBLIC/"catalog.json")["HK"][0][2],"CNY")

    def test_restore_short_day_from_committed_closes_keeps_true_ticks(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from datetime import datetime
        day="2026-12-24"
        now=datetime.fromisoformat("2026-12-27T09:00:00+08:00")
        date=day+"T11:59:59+08:00"
        codes={"03328.HK":"2011-03-01","00700.HK":"2004-06-16"}
        raw=board.encode(dict(price=8,previous_close=9,change_pct=-11,quote_timestamp=date,
                              volume=20,turnover_rate=2,pe=18,pb=1.5,amount=160))
        snap={"day":day,"fields":list(board.QUOTE_KEYS),"items":{"03328.HK":raw},
              "no_trades":{"00700.HK":[date,400]}}
        with TemporaryDirectory() as tmp, patch.object(h,"PRIVATE",Path(tmp)), \
             patch.object(h,"PUBLIC",Path(tmp)/"out"), patch.object(board,"PUBLIC",Path(tmp)/"out"), \
             closing(sqlite3.connect(":memory:")) as db:
            h.publish(h.PUBLIC/"hk.json",snap)
            h.publish(h.PUBLIC/"catalog.json",{"HK":[[c,c,"HKD",d] for c,d in codes.items()]})
            db.executescript(h.SCHEMA)
            db.executemany(h.INSERT_BAR,[("03328.HK",day,9.9,9,None,10,8,50,455,"hkex"),
                                         ("00700.HK",day,402,400,None,402,398,10,4010,"hkex")])
            h.received(db,"main-v2/"+day,now,2)
            self.assertFalse(h.repair_board(db,datetime.fromisoformat(day+"T11:50:00+08:00"),codes,snap))
            self.assertTrue(h.repair_board(db,now,codes,snap))
            full=h.read_packet(h.PUBLIC/"hk.json")
            self.assertEqual(full["items"],snap["items"])
            self.assertFalse(h.repair_board(db,now,codes,full))
            close=full["hkex_close"]
            self.assertEqual(close["session_end"],day+"T12:10:00+08:00")
            q=dict(zip(board.QUOTE_KEYS,close["items"]["03328.HK"]))
            self.assertEqual(q["quote_timestamp"],day)
            self.assertAlmostEqual(q["change_pct"],10)
            for k in ("pb","pe","turnover_rate"):
                self.assertIsNone(q[k])
            first=h.read_packet(h.PUBLIC/"hk-first.json")
            self.assertEqual(first["views"]["HK"]["counts"],[2,0,0,0])
            self.assertFalse(first["no_trades"])
            self.assertEqual(first["items"]["00700.HK"][0],402)
            h.publish(h.PUBLIC/"hk-first.json",{"day":day})
            self.assertTrue(h.repair_board(db,now,codes,full))
            self.assertEqual(h.read_packet(h.PUBLIC/"hk-first.json"),first)
            self.assertFalse(h.repair_board(db,now,codes,full))
            self.assertFalse(h.repair_board(db,now,codes,dict(snap,day="2026-12-28")))

    def test_exchange_precedence(self):
        self.assertFalse(h.exchange_rows(REPORT,"2026-12-21",LISTED))
        row = h.exchange_rows(REPORT,DAY,LISTED)
        self.assertEqual(row[0],(CODE,DAY,341.,345.,None,347.6,339.,19393266,6627108527.,"hkex"))
        daily=h.daily_rows([[DAY,343,340,347.6,339,19393266]],CODE,DAY,DAY)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(h.SCHEMA)
            for items in (daily,row,daily):
                db.executemany(h.INSERT_BAR,items)
            self.assertEqual(db.execute("select close,opening,source from prices").fetchall(), [(341.,343.,"hkex")])

    def test_zero_volume_never_becomes_a_quote(self):
        f = fields(stamp="2026/12/21 09:20:14")
        f[3]=f[4]
        for i in (5,6,33,34,37):
            f[i]="0"
        self.assertFalse(board.parse_batch(wire(f),LISTED,NOW))
        q=board.parse_batch(wire(f),LISTED,NOW,include_idle=True)[CODE]
        self.assertTrue(q["no_trade"])
        f[3]="346"
        self.assertTrue(board.parse_batch(wire(f),LISTED,NOW,include_idle=True)[CODE]["no_trade"])
        auction=fields(stamp="2026/12/21 09:20:14")
        self.assertEqual(board.parse_batch(wire(auction),LISTED,NOW)[CODE]["volume"],126028)
        auction[37]="0"
        self.assertFalse(board.parse_batch(wire(auction),LISTED,NOW))
        self.assertNotIn("price",q)
        self.assertFalse(board.parse_batch(wire(f),LISTED,NOW.replace(day=22),include_idle=True))

    def test_auction_bar_requires_both_snapshots_and_keeps_exchange_precedence(self):
        at=NOW.replace(hour=16,minute=21)
        day=at.date().isoformat()
        q=board.tick(fields(stamp="2026/12/21 16:08:10"),CODE[:5],at)
        raw=h.daily_rows([[day,343,350,355,339,126028]],CODE,day,day)[0]
        snapshot={"day":day,"items":{CODE:board.encode(q)}}
        decoded=board.decode(CODE,snapshot["items"][CODE])
        for bad in (dict(volume=1),dict(open=344),dict(quote_timestamp=day+"T15:58:00+08:00"),
                    dict(quote_timestamp=day+"T16:03:00"),dict(price=349),dict(id="09988.HK")):
            self.assertEqual(h.bind_final_snapshot(raw,{**decoded,**bad},at),raw)
        self.assertEqual(h.bind_final_snapshot(raw,decoded,at.replace(minute=9)),raw)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(h.SCHEMA)
            db.execute(h.INSERT_BAR,raw)
            self.assertEqual(h.finish_unconfirmed(db,at,LISTED,snapshot),1)
            db.execute(h.INSERT_BAR,raw)
            self.assertEqual(db.execute("SELECT source,previous,amount FROM prices").fetchone(),
                             ("tencent_checked",340,44109800))
            db.execute(h.INSERT_BAR,(CODE,day,349,340,None,355,339,126030,44109880,"hkex"))
            db.execute(h.INSERT_BAR,h.bind_final_snapshot(raw,decoded,at))
            self.assertEqual(db.execute("SELECT source,close,volume,amount FROM prices").fetchone(),
                             ("hkex",349,126030,44109880))

    def test_current_tail_independent_of_long_receipt_and_full_market_cold_start(self):
        at=NOW.replace(hour=16,minute=21)
        day=at.date().isoformat()
        q=board.tick(fields(stamp="2026/12/21 16:06:53"),CODE[:5],at)
        snapshot={"day":day,"items":{CODE:board.encode(q)}}
        with closing(sqlite3.connect(":memory:")) as db, patch.object(h,"watched",return_value=[]),\
             patch.object(h,"read_packet",return_value=snapshot):
            db.executescript(h.SCHEMA)
            initial=list(h.jobs(db,at,LISTED))
            self.assertNotIn("tail",[j[1] for j in initial])
            for job in initial:
                h.received(db,job[0],at,30,3600)
            tails=list(h.jobs(db,at,LISTED))
            self.assertEqual(len(tails),1)
            self.assertEqual(tails[0][1],"tail")
            self.assertFalse(list(h.jobs(db,at.replace(minute=6),LISTED)))
            row=h.daily_rows([[day,343,350,355,339,126028]],CODE,day,day)
            with patch.object(h,"daily_fetch",return_value=row):
                self.assertTrue(h.run_job(db,tails[0],at))
            self.assertEqual(db.execute("SELECT source FROM prices").fetchone()[0],"tencent_checked")
            self.assertFalse(list(h.jobs(db,at,LISTED)))

    def test_hk_half_day_resolves_after_auction_not_at_noon(self):
        at=NOW.replace(day=24,hour=12,minute=25)
        day=at.date().isoformat()
        q=board.tick(fields(stamp="2026/12/24 12:05:54"),CODE[:5],at)
        quote=board.decode(CODE,board.encode(q))
        raw=h.daily_rows([[day,343,350,355,339,126028]],CODE,day,day)[0]
        self.assertEqual(h.bind_final_snapshot(raw,quote,at)[-1],"tencent_checked")
        self.assertEqual(h.bind_final_snapshot(raw,quote,at.replace(minute=8)),raw)

    def test_skip_before_listing_after_end_no_trade_and_conflicts(self):
        data=[[d,341,341,342,337,v] for d,v in [("2014-12-31",50),("2026-12-17",0),(DAY,8),
                                                 ("2026-12-21",13),("2026-12-19",4)]]
        self.assertEqual(len(h.daily_rows(data,CODE,h.FIRST,"2026-12-19")),1)
        self.assertFalse(h.daily_rows(data+[[DAY,341,339,342,338,9]],CODE,h.FIRST,DAY))
        self.assertEqual(h.periods("2019-11-26",DAY),[("2022-01-01",DAY),("2019-11-26","2021-12-31")])
        self.assertEqual(h.periods("2027-01-01",DAY),[])

    def test_intraday_respects_hk_recess_and_no_future(self):
        pkt={"code":0,"data":{"hk00700":{"data":{"date":"20261221","data":[
            "0930 341 0", "0940 343 1","1159 342 9", "1200 342 9","1202 344 10","1300 345 19",
            "1305 1 0", "1400 335 35", "1545 338 39"]}}}}
        points=h.minute_rows(pkt,CODE,NOW.replace(hour=14))
        self.assertEqual([x[0][11:16] for x in points],["09:40","11:59","12:00","13:00","14:00"])
        self.assertFalse(h.minute_rows(pkt,CODE,NOW.replace(day=22)))
        self.assertFalse(h.minute_rows(pkt,"09988.HK",NOW))

    def test_closed_session_remainder_allows_traded_codes_only_and_old_failures_can_resume(self):
        at=NOW.replace(hour=16,minute=21)
        day=at.date().isoformat()
        def row(amount=47,volume=10,date=day):
            return [5,1,date+"T16:08:21+08:00",4,6,4,4,volume,amount]
        codes=[f"{n:05d}.HK" for n in range(2200,2211)]
        a,b,c,d,e,f,g,i,j,k,m=codes
        listed={x:"2015-01-01" for x in codes if x!=m}
        listed[k]="2026-12-22"
        snapshot={a:row(),b:row(99),c:row(date=DAY),d:row(volume=0),e:row(),f:row(),
                  g:row(),i:row(100),j:[],k:row(),m:row()}
        tag=f"minute/{g}/{day}"
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(h.SCHEMA)
            h.received(db,tag,at-h.timedelta(seconds=1000),-1,900)
            def rest(now):
                return [r[2] for r in h.remaining_minutes(db,now,listed,{i},snapshot,
                    {f"minute/{e}/{day}"},{f:at.timestamp()})]
            self.assertEqual(rest(at),[b,a])
            self.assertEqual(rest(at+h.timedelta(hours=10)),[b,a,g])
            for when in (at.replace(hour=11),at.replace(hour=12,minute=30),
                         at.replace(minute=17),at.replace(day=22,hour=8,minute=40)):
                with self.subTest(instant=when):
                    self.assertFalse(rest(when))

    def test_viewed_and_hot_codes_first_then_resumable_daily_history_and_idle_minutes(self):
        at=NOW.replace(hour=16,minute=25)
        day=at.date().isoformat()
        codes=["02100.HK","02101.HK",CODE,"02103.HK"]
        listed={c:"2019-01-01" for c in codes}
        packet={"day":day,"items":{c:[10,1,day+"T16:08:22+08:00",10,10,10,10,200,200*n]
                                   for n,c in enumerate(codes,1)}}
        with closing(sqlite3.connect(":memory:")) as db,patch.object(h,"watched",return_value=codes[:1]),\
                patch.object(h,"mixed_members",return_value=()),patch.object(h,"WATCHED",(CODE,)),\
                patch.object(h,"read_packet",return_value=packet):
            db.executescript(h.SCHEMA)
            work=list(h.jobs(db,at,listed))
            self.assertEqual([w[2] for w in work[:3]],[codes[0],CODE,codes[-1]])
            self.assertTrue(all(w[1]=="daily" for w in work[3:-1]))
            self.assertEqual(work[-1][1:3],("minute",codes[1]))
            self.assertEqual(len({r[0] for r in work}),len(work))
            self.assertEqual([r[2] for r in h.jobs(db,NOW,listed) if r[1]=="minute"],[codes[0],CODE])
            h.received(db,"backoff",at,-1,900)
            self.assertFalse(list(h.jobs(db,at,listed)))

    def test_post_close_minute_update_keeps_earlier_observations_and_corrects_overlap(self):
        at=NOW.replace(hour=16,minute=25)
        day=at.date().isoformat()
        points=[[day+"T09:31:00+08:00",349.95],[day+"T09:32:00+08:00",348.97]]
        late=[[points[1][0],348],[day+"T16:08:00+08:00",350]]
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(h.SCHEMA)
            h.save_minutes(db,CODE,day,NOW,points)
            self.assertEqual(h.save_minutes(db,CODE,day,at,late),3)
            seen,body=db.execute("SELECT stamp,points FROM minutes").fetchone()
            self.assertEqual(seen,at.timestamp())
            self.assertEqual(h.json.loads(body),[points[0],*late])

    def test_tasks_resume_and_back_off(self):
        with closing(sqlite3.connect(":memory:")) as db,patch.object(h,"watched",return_value=[]),\
             patch.object(h,"read_packet",return_value={}):
            db.executescript(h.SCHEMA)
            tasks=list(h.jobs(db,NOW,LISTED))
            self.assertEqual(len(tasks),2)
            h.received(db,tasks[0][0],NOW,82,3600)
            self.assertEqual(list(h.jobs(db,NOW,LISTED)),tasks[1:])
            h.received(db,"backoff",NOW,-1,3600)
            self.assertFalse(list(h.jobs(db,NOW,LISTED)))

    def test_hk_asset_uses_its_own_calendar_and_currency_without_view_writes(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from asset_research import ResearchStore
        from relay_quotes import publish
        from datetime import datetime
        now=datetime.fromisoformat("2026-10-02T15:32:35+08:00")
        with TemporaryDirectory() as d:
            state=Path(d)
            store=ResearchStore(state,state/"public",state/"runtime")
            publish(store.out/"equities/catalog.json",{"HK":[[CODE,"腾讯控股","HKD","2004-06-16","",100,"TXKG"]]})
            sample=board.tick(fields(stamp="2026/10/02 15:32:16"),CODE[:5],now)
            publish(store.out/"equities/hk.json",{"day":"2026-10-02","items":{CODE:board.encode(sample)}})
            result=store.instrument("stock",CODE,now,read_only=True)
            self.assertTrue(result["is_trading_day"])
            self.assertEqual(result["price"],350)
            self.assertEqual(result["liquidity"]["amount"]["unit"],"港元")
            self.assertEqual(result["name"],"腾讯控股")
            self.assertFalse((state/"equities/interest.json").exists())
            self.assertNotIn("beta60",[r["key"] for r in result["metrics"]])
            self.assertEqual(result["chart"]["intraday"],{})
            self.assertTrue(store.instrument("stock",CODE,now)["chart"]["intraday"]["points"])
            self.assertIn(CODE,board.read_packet(state/"equities/interest.json"))
            for offset in (1,2,3):
                later=now+h.timedelta(days=offset)
                response=store.instrument("stock",CODE,later)
                self.assertEqual(response["price"],350 if offset<3 else None)

    def test_hk_empty_session_does_not_use_yesterday_as_a_trade(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from asset_research import ResearchStore
        from relay_quotes import publish
        with TemporaryDirectory() as d:
            state=Path(d)
            store=ResearchStore(state,state/"public",state/"runtime")
            publish(store.out/"equities/catalog.json",{"HK":[[CODE,"腾讯控股","HKD",None,"",100,"TXKG"]]})
            publish(store.out/"equities/hk.json",{"day":"2026-12-21","items":{},"no_trades":{CODE:["2026-12-21T09:20:00+08:00",341]}})
            (state/"equities").mkdir()
            with closing(sqlite3.connect(state/"equities/history.sqlite3")) as db,db:
                db.executescript(h.SCHEMA)
                db.executemany(h.INSERT_BAR,h.exchange_rows(REPORT,DAY,LISTED))
            item=store.instrument("stock",CODE,NOW)
            self.assertEqual(item["trade_status"],"no_trades")
            self.assertIsNone(item["price"])
            self.assertEqual(item["chart"]["daily"]["rows"][-1]["close"],341)
            self.assertFalse(item["chart"]["intraday"]["points"])

    def test_class_shares_and_total_market_cap_are_not_interchangeable(self):
        row=fields()
        row[69],row[70]="2000000000","1000000000"
        row[45],row[44]="7000","3500"
        row[39],row[58],row[63],row[75]="18.3","2.35","GP","HKD"
        row[72],row[47]="7.00","2.0"
        quote=board.tick(row,"00700",NOW)
        self.assertEqual(quote["hk_market_cap"],350000000000)
        self.assertEqual(quote["market_cap"],700000000000)
        self.assertAlmostEqual(quote["turnover_rate"],.0126)
        self.assertEqual(quote["annual_yield"],2.)
        self.assertEqual(quote["pb"],2.35)
        row[39],row[47],row[70]="-3","2.95","400000000"
        q=board.tick(row,"00700",NOW)
        for k in ("pe","annual_yield","hk_market_cap","turnover_rate"):
            self.assertNotIn(k,q)
