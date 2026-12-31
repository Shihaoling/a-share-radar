"""Current A/H constituents need dated quotes from the correct market."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import equity_board as board
import equity_hongkong as hongkong

DAY="2026-12-21"
NOW=datetime.fromisoformat(DAY+"T19:30:00+08:00")


class CrossMarket(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.public=self.root/"quote-output"
        self.members=self.public/"sector-members"
        self.members.mkdir(parents=True)

    def fixture(self,code,ids,**kwargs):
        data={"code":code,"method":"index_weight","status":"ready","members":[{"code":i}for i in ids]}
        data.update(kwargs)
        (self.members/(code+".json")).write_text(json.dumps(data))
        return data

    def test_priority_only_from_confirmed_dual_market_members(self):
        self.fixture("980023.SZ",["600519.SH","00268.HK","00700.HK"])
        self.fixture("980068.SZ",["000001.SZ","00700.HK","00144.HK"])
        self.fixture("980069.SZ",["000001.SZ","00991.HK"],status="partial")
        self.fixture("000301.SH",["000300.SH","00993.HK"],method="ths_member")
        self.fixture("000302.SH",["00998.HK"])
        self.fixture("000303.SH",["000300.SH","00995.HK"],members="00995.HK")
        self.fixture("000304.TI",["000300.SH","00994.HK"])
        folder=self.public/"equities"
        self.assertEqual(board.mixed_members(folder),["00144.HK","00268.HK","00700.HK"])
        symbols={k:None for k in ("00144.HK","00996.HK","00700.HK","00268.HK")}
        packet={"day":DAY,"items":symbols}
        with closing(sqlite3.connect(":memory:")) as db,patch.object(hongkong,"watched",return_value=["00996.HK"]),\
             patch.object(hongkong,"PUBLIC",folder),patch.object(hongkong,"read_packet",return_value=packet):
            db.executescript(hongkong.SCHEMA)
            minutes=[j[2]for j in hongkong.jobs(db,NOW,symbols)if j[1]=="minute"]
            self.assertEqual(minutes[0],"00996.HK")
            self.assertCountEqual(minutes,symbols.keys())

    def test_active_mixed_boards_fit_existing_request_count_and_keep_rotation(self):
        codes=[f"{n:05d}.HK"for n in range(3000)]
        seen=set()
        cursor=0
        for i in range(10):
            groups,cursor=board.rotate(codes,codes[:150],cursor,4)
            self.assertEqual(list(map(len,groups)),[120]*4)
            rows=[v for g in groups for v in g]
            self.assertEqual(len(set(rows)),480)
            self.assertEqual(rows[:150],codes[:150])
            seen.update(rows)
        self.assertCountEqual(seen,codes)

    def test_obsolete_alias_needs_both_the_marker_and_retirement_label(self):
        from sector_directory import listed_constituents
        current=[dict(code="600001.SH",name="示例(退市)"),dict(code="T00099.SH",name="待确认"),
                 dict(code="000010.SZ",name="退市整理"),dict(code="000012.SZ",name=None)]
        retired=[dict(code="T00210.SH",name="示例(退市)"),dict(code="T00213.SZ",name="示例（退市） ")]
        data=dict(status="ready",method="index_member_all",members=current+retired,checked_at=DAY,expected_count=6)
        result=listed_constituents(data,{}, {},DAY)
        self.assertEqual(result["members"],current)
        self.assertEqual((result["source_member_count"],result["expected_count"]),(6,4))
        self.assertEqual(len(data["members"]),6)
        for other in (dict(data,method="index_weight"),dict(data,status="partial")):
            self.assertIs(listed_constituents(other,{}, {},DAY),other)

    def test_only_confirmed_past_delistings_leave_a_current_unweighted_roster(self):
        from sector_directory import Directory,publish,listed_constituents,mapping
        from closing_universe import MEMBERSHIP_FILE
        live=["000001.SZ","000002.SZ","000003.SZ","600000.SH"]
        sw="801230.SI"
        hk="980023.SZ"
        listing=self.root/"public"
        listing.mkdir()
        publish(listing/"sector-catalog.json",{"items":[{"code":hk}]})
        publish(listing/"ths-sector-catalog.json",{"items":[],"sw_items":[{"code":sw}]})
        agent=Directory(listing,self.root)
        sw0=self.fixture(sw,live+["000038.SZ"],method="index_member_all",expected_count=5)
        self.fixture(hk,["600000.SH","00700.HK"])
        master=agent.private/MEMBERSHIP_FILE
        publish(master,{"source":"stock_basic","as_of":DAY,
                        "listed":{"000001.SZ":"1991-04-03"},
                        "retired":{"000001.SZ":"2000-01-01","000002.SZ":DAY,
                                   "000003.SZ":"1999-04-30","000038.SZ":"2023-07-12"}})
        # A live conflicting listing vetoes a retirement. No price is required.
        publish(agent.out/"equities/catalog.json",{"CN":[["000003.SZ","在市"]],"HK":[["00700.HK","腾讯控股"]]})
        agent.refresh_listings(NOW)
        path=self.members/(sw+".json")
        projected=mapping(path)
        self.assertEqual([r["code"] for r in projected["members"]],live)
        self.assertEqual((projected["expected_count"],projected["source_member_count"]),(4,5))
        self.assertEqual(projected["listing_check_day"],DAY)
        self.assertIs(listed_constituents(projected,agent.retired,agent.hk_names,DAY),projected)
        self.assertEqual(mapping(self.members/(hk+".json"))["members"][1]["name"],"腾讯控股")
        for variant in (dict(sw0,status="partial"),dict(sw0,method="index_weight")):
            self.assertIs(listed_constituents(variant,agent.retired,{},DAY),variant)
        # An old master must not suppress a new listing.
        publish(path,sw0)
        agent.refresh_listings(NOW+timedelta(days=18))
        self.assertEqual(mapping(path),sw0)

    def hongkong(self, day, packets, *, at="16:08:00"):
        path=self.root/"equities/history.sqlite3"
        path.parent.mkdir(exist_ok=True)
        target=self.public/"equities/hk.json"
        target.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(path)) as db,db:
            db.executescript(hongkong.SCHEMA)
            rows={}
            for code,points in packets.items():
                rows[code]=board.encode(dict(price=12,change_pct=20,previous_close=10,volume=120030,
                                               quote_timestamp=day+"T"+at+"+08:00"))
                db.execute("INSERT OR REPLACE INTO minutes VALUES(?,?,?,?)",
                           (code,day,NOW.timestamp(),json.dumps([[day+"T"+ts+"+08:00",v] for ts,v in points])))
        packet={"day":day,"items":rows}
        target.write_text(json.dumps(packet))
        return packet

    def test_exchange_session_must_overlap_no_alias_or_forward_fill(self):
        from cross_market_members import member_changes, live_members
        c="00700.HK"
        moments=[("09:20:00",10),("09:31:00",11),("09:32:00",12),("09:32:00",13),
                 ("09:33:03",11),("11:30:00",9),("11:55:00",12),("12:45:00",13),
                 ("13:00:00",11),("15:00:00",11),("15:45:00",12),("16:08:00",14)]
        after=self.hongkong(DAY,{c:moments})
        returns=member_changes(self.root,DAY,{c},now=NOW)
        self.assertEqual(sorted(returns),["09:31","11:30","13:00","15:00"])
        self.assertAlmostEqual(returns["09:31"][c],10)
        self.assertAlmostEqual(returns["11:30"][c],-10)
        self.assertFalse(live_members(after,{c},NOW))
        from cross_market_members import exchange_prices
        shown=exchange_prices(after,{c},NOW)
        self.assertEqual([(r["currency"],r["quote_at"])for r in shown],[("HKD",DAY+"T16:08:00+08:00")])
        self.assertEqual((shown[0]["volume"],shown[0]["volume_unit"]),(120030,"share"))
        self.assertEqual(exchange_prices(after,{c},NOW+timedelta(days=1)),[])
        self.assertFalse(member_changes(self.root,DAY,{c},now=NOW-timedelta(days=1)))
        late=self.hongkong(DAY,{c:moments},at="11:31:00")
        self.assertFalse(live_members(late,{c},NOW))
        early=self.hongkong(DAY,{c:moments},at="09:31:04")
        self.assertFalse(live_members(early,{c},NOW.replace(hour=9,minute=30)))
        obs=live_members(early,{c},NOW)
        self.assertEqual(obs[c]["change_pct"],20)
        self.assertNotIn("volume",obs[c])
        self.assertNotIn("previous_close",obs[c])
        early["items"][c][1]=10
        self.assertFalse(live_members(early,{c},NOW))
        # A prior-day quote cannot supply this morning's base. A verified
        # exchange receipt for the exact date can.
        self.hongkong("2026-12-22",{c:moments})
        self.assertFalse(member_changes(self.root,DAY,{c},now=NOW))
        with closing(sqlite3.connect(self.root/"equities/history.sqlite3")) as db,db:
            db.execute(hongkong.INSERT_BAR,(c,DAY,12,11,None,13,9,2800,36000,"hkex"))
        official=member_changes(self.root,DAY,{c},now=NOW)
        self.assertEqual(official["09:31"][c],0)
        self.hongkong("2026-12-24",{c:moments},at="12:00:00")
        self.assertEqual(sorted(member_changes(self.root,"2026-12-24",{c},now=NOW+timedelta(days=3))),["09:31","11:30"])

    def test_reproject_improves_only_same_minute_same_total_synthetic_history(self):
        import stock_minute_recovery as repair
        from collections import Counter
        from asset_research import ResearchStore
        market=ResearchStore(self.root,self.root/"public",self.root/"runtime")
        ids=["000001.SZ","600000.SH","000002.SZ","600001.SH"]
        hk="00700.HK"
        self.hongkong(DAY,{hk:[(t+":00",12)for t in ("09:31","09:32","09:33","09:34","09:35")]})
        group="980023.SZ"
        with closing(market.db()) as db,db,patch("cross_market_members.shanghai_now",return_value=NOW):
            db.executescript(repair.SCHEMA)
            for symbol in ids:
                db.execute("INSERT INTO bars VALUES('stock',?,?,11,10,10,'daily')",(symbol,DAY))
                for t in ("09:31","09:32","09:33","09:34","09:35","09:36"):
                    if t=="09:36" and symbol==ids[-1]:continue
                    db.execute("INSERT INTO stock_history_minutes VALUES(?,?,?,?)",(DAY,symbol,t,11))
            for t,rebuilt,seconds,total in (("09:31",1,0,5),("09:32",0,0,5),("09:33",1,22,5),("09:34",1,0,4)):
                key=DAY+"T"+t
                stamp=key+f":{seconds:02d}+08:00"
                db.execute("INSERT INTO constituent_minutes VALUES(?,?,?,?,?,?,?,?,?)",
                            (group,DAY,key,stamp,stamp,1,4,total,rebuilt))
            counts=Counter()
            boardmap={group:set(ids+[hk])}
            self.assertEqual(repair.reproject(db,DAY,boardmap,state=self.root,outcomes=counts),{group:2})
            self.assertEqual(counts["improved_minutes"],1)
            rows=db.execute("SELECT minute,round(change,6),quoted,total FROM constituent_minutes order by minute").fetchall()
            self.assertEqual([tuple(r[1:])for r in rows],[(12,5,5),(1,4,5),(1,4,5),(1,4,4),(12,5,5)])
            self.assertFalse(repair.reproject(db,DAY,boardmap,state=self.root))
            self.assertEqual(db.execute("select count(*)from board_history_recovered").fetchone()[0],2)

    def test_live_cross_market_board_uses_the_dated_hk_snapshot(self):
        from asset_research import ResearchStore
        store=ResearchStore(self.root,self.root/"public",self.root/"runtime")
        t=NOW.replace(hour=10,minute=0,second=0)
        ids=["600001.SH","600002.SH","600003.SH"]
        names=["00700.HK","00268.HK"]
        self.fixture("980023.SZ",ids+names)
        self.fixture("980068.SZ",ids)
        self.hongkong(DAY,{s:[]for s in names},at="09:59:54")
        rows=[dict(id=c,price=11,previous_close=10,change_pct=10,quote_date=DAY,
                   quote_timestamp=t.isoformat(),provider="stock_api",timestamp_quality="source_reported") for c in ids]
        (self.public/"board-stock-quotes.json").write_text(json.dumps({"stocks":rows}))
        store.capture_members(t)
        boardrow=store.boards.summary["980023.SZ"]
        self.assertEqual((boardrow["quoted_count"],boardrow["total_count"]),(5,5))
        self.assertAlmostEqual(boardrow["change_pct"],14)
        self.assertNotIn("980068.SZ",store.boards.summary)
        with closing(store.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM board_stock_bases WHERE code LIKE '%.HK'").fetchone()[0],0)
        self.hongkong(DAY,{s:[]for s in names},at="11:43:00")
        self.assertFalse(set(store.boards.quotes(t.replace(hour=11,minute=44))[1])&set(names))
