"""Exchange timestamp, stock directory and accounting safeguards."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import equity_board as e


def fields(code="00700", stamp="2026/12/21 11:20:15"):
    f = [""] * 78
    for key, value in {0:"100", 1:"腾讯控股", 2:code, 3:"350", 4:"340", 5:"343", 6:"126028",
                       30:stamp, 33:"355", 34:"339", 37:"44109800", 45:"3500", 70:"1000000000"}.items():
        f[key]=value
    return f


def wire(f):
    return ('v_r_hk' + f[2] + '="' + '~'.join(f) + '";\n').encode("gb18030")


NOW=datetime(2026,12,21,11,22,tzinfo=e.HK)


class StockBoardTest(unittest.TestCase):
    def test_first_page_uses_full_breadth_and_live_ranking(self):
        codes=[f"{i:05d}.HK" for i in range(1,40)]+["00700.HK"]
        directory={code:[code,"示例"] for code in codes}
        day="2026-12-21"
        at=day+"T10:30:11+08:00"
        feed=dict(day=day,fields=e.QUOTE_KEYS,items={
            code:e.encode(dict(price=10.,amount=i*10,change_pct=0 if i==1 else -1 if i%2 else 1,quote_timestamp=at))
            for i,code in enumerate(codes[:38])})
        feed["items"][codes[0]][2]="2026-12-18T16:00:00+08:00"
        feed["no_trades"]={"00700.HK":[at,300.]}
        first=e.first_page("HK",directory,feed)
        self.assertEqual(first["views"]["HK"]["counts"],[18,1,18,1])
        self.assertEqual(first["views"]["HK"]["total"],40)
        self.assertEqual([r[0] for r in first["views"]["HK"]["rows"]],codes[8:38][::-1])
        self.assertEqual(first["views"]["internet"]["total"],1)
        self.assertEqual(first["views"]["internet"]["counts"],[0,0,0,1])
        self.assertEqual(first["no_trades"],feed["no_trades"])
        self.assertEqual(len(first["items"]),30)
        self.assertEqual(first["as_of"],at)
        self.assertIsNone(e.first_page("HK",directory,{**feed,"day":"2026-12-22"}))
        self.assertIsNone(e.first_page("HK",{},feed))

    def test_first_page_turnover_ties_and_missing_values(self):
        codes=["000001.SZ","600001.SH","920100.BJ"]
        day="2026-12-21"
        feed=dict(day=day,fields=e.QUOTE_KEYS,items={
            code:e.encode(dict(price=5.,amount=amount,change_pct=1.,quote_timestamp=day+"T10:31:55+08:00"))
            for code,amount in zip(codes,[5.,None,5.])})
        first=e.first_page("CN",{code:[code,"例"] for code in reversed(codes)},feed)
        self.assertEqual([r[0]for r in first["views"]["CN"]["rows"]],[codes[0],codes[2],codes[1]])
        self.assertNotIn("internet",first["views"])
        self.assertEqual(first["views"]["CN"]["counts"],[3,0,0,0])

    def test_listed_master_identity_no_cross_market_merge(self):
        raw=[dict(ts_code="00700.HK",name="腾讯控股",list_date="20040616",curr_type="HKD",trade_unit=100),
             dict(ts_code="00700.HKX",name="bad"),dict(ts_code="000700.SZ",name="模拟A股"),
             dict(ts_code="600519.SH",name="白酒"),dict(ts_code="00017.HK",name="暂停",list_status="P"),
             dict(ts_code="510300.SH",name="基金"),dict(ts_code="00020.HK",name="不一致"),
             dict(ts_code="00020.HK",name="冲突"),dict(ts_code="920001.BJ",name="北交所")]
        self.assertEqual(set(e.directory(raw, "CN")),{"600519.SH","000700.SZ","920001.BJ"})
        self.assertEqual(e.directory(raw,"HK"),{"00700.HK":["00700.HK","腾讯控股","HKD","2004-06-16","",100,""]})

    def test_source_time_and_units(self):
        q=e.parse_batch(wire(fields()),{"00700.HK"},NOW)["00700.HK"]
        self.assertAlmostEqual(q["change_pct"],2.941176)
        self.assertEqual(q["amount"],44109800)
        self.assertEqual(q["market_cap"],350000000000)
        self.assertEqual(q["quote_timestamp"],"2026-12-21T11:20:15+08:00")
        self.assertEqual(q["volume"],126028)
        self.assertEqual(e.decode("00700.HK",e.encode(q)),dict(q,id="00700.HK"))
        f=fields()
        f[37]="44"
        f[45]="342"
        f[4]="0"
        for k in ("market_cap","change_pct","amount"):
            self.assertNotIn(k,e.tick(f,"00700",NOW))

    def test_hstech_turnover_separate_from_whole_exchange(self):
        for code in ("HSTECH","HSI"):
            f=fields(code)
            f[37]="6617777.4525"
            q=e.tick(f,code,NOW)
            self.assertEqual(q["amount" if code=="HSTECH" else "exchange_amount"],66177774525)
            self.assertNotIn("volume",q)
            if code=="HSI":self.assertNotIn("amount",q)

    def test_invalid_session_and_code_are_rejected(self):
        for stamp in ("2026/12/20 11:19:25","2026/12/18 11:19:15","2026/12/21 12:36:00",
                      "2026/12/21 11:22:30","11:20:00","2026/12/21 09:15:00"):
            self.assertFalse(e.parse_batch(wire(fields(stamp=stamp)),{"00700.HK"},NOW))
        self.assertFalse(e.parse_batch(wire(fields()),{"09988.HK"},NOW))
        self.assertFalse(e.parse_batch(wire(fields()).replace(b"v_r_hk",b"v_hk"),{"00700.HK"},NOW))
        f=fields()
        f[3]="0"
        self.assertIsNone(e.tick(f,"00700",NOW))
        f=fields()
        f[6]="0"
        self.assertIsNone(e.tick(f,"00700",NOW))
        f[6]="1"
        self.assertFalse(e.parse_batch(wire(fields())+wire(f),{"00700.HK"},NOW))
        self.assertTrue(e.trading(NOW))
        self.assertFalse(e.trading(NOW.replace(hour=12,minute=30)))
        self.assertFalse(e.trading(NOW.replace(day=24,hour=13)))
        self.assertTrue(e.trading(NOW.replace(day=24,hour=12,minute=5)))

    def test_rotation_no_starvation_and_hot_always_included(self):
        codes={str(x).zfill(5)+".HK" for x in range(3000)}
        visited=set()
        cursor=0
        for i in range(9):
            groups,cursor=e.rotate(codes,e.WATCHED,cursor,4)
            self.assertIn("00700.HK",groups[0])
            self.assertLessEqual(max(map(len,groups)),e.BATCH)
            flat=[c for gr in groups for c in gr]
            self.assertEqual(len(set(flat)),len(flat))
            visited.update(flat)
        self.assertEqual(visited,codes)

    def test_older_trade_cannot_replace_current_quote_or_create_synthetic_ticks(self):
        listing={"HK":{"00700.HK":["00700.HK","腾讯控股","HKD",None]},"CN":{}}
        with TemporaryDirectory() as d,patch.object(e,"PRIVATE",Path(d)/"priv"),\
             patch.object(e,"PUBLIC",Path(d)/"pub"),patch.object(e,"current_catalog",return_value=listing):
            path=e.PUBLIC/"hk.json"
            for stamp in ("11:20:15","11:20:11","11:20:15"):
                e.collect(NOW,fetch=lambda _:e.parse_batch(wire(fields(stamp="2026/12/21 "+stamp)),listing["HK"],NOW))
            self.assertEqual(e.read_packet(path)["items"]["00700.HK"][2],"2026-12-21T11:20:15+08:00")
            with e.closing(e.sqlite3.connect(e.PRIVATE/"ticks.sqlite3")) as db:
                self.assertEqual(db.execute("select count(*) from ticks").fetchone()[0],1)

    def test_index_quote_has_its_own_time_and_never_leaks_into_next_day(self):
        from global_intraday import tencent_series,merge_series
        q=fields("HSTECH")
        sample={"code":0,"data":{"hkHSTECH":{"qt":{"hkHSTECH":q},
                "data":{"date":"20261221","data":["1119 349.12 0", "1120 349.77 0"]}}}}
        row=tencent_series(sample,"hkHSTECH",NOW)
        self.assertEqual(row["previous_close"],340)
        self.assertEqual(row["quote"]["price"],350)
        self.assertEqual(row["points"][-1][1],349.77)
        q[30]="2026/12/21 11:18:15"
        merged=merge_series(row,tencent_series(sample,"hkHSTECH",NOW))
        self.assertEqual(merged["quote"],row["quote"])
        self.assertNotIn("quote",merge_series(merged,{"date":"2026-12-22","points":[]}))
