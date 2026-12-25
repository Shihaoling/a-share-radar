from contextlib import closing
from datetime import datetime
import sqlite3
from unittest import TestCase
from unittest.mock import Mock

from cycle_collect import setup,shanghai_now
from cycle_history import read_market
from cycle_inputs import save_market
import cycle_exchange_repair as repair

DAY = "2024-08-30"
NOW = shanghai_now(datetime(2026,12,21,18,5,3))


def report(day=DAY):
    rows = [
        ("股票",2040,"4,927.45","258,376.64"),
        ("主板A股",1000,"2,645.01","167,603.75"),
        ("主板B股",40,"0.84","454.69"),
        ("创业板A股",1000,"2,281.60","90,318.20")]
    return [dict(metadata=dict(tabkey="tab1",name="证券类别统计",
                 cols=dict(cjje="成交金额<br>(亿元)",sjzz="总市值<br>(亿元)"),
                 conditions=[dict(name="txtQueryDate",defaultValue=day)]),
                 data=[dict(lbmc="&nbsp;"+name,zqsl=str(count),cjje=amount,sjzz=cap)
                       for name,count,amount,cap in rows])]


class ExchangeRepairs(TestCase):
    def test_a_shares_only_and_the_number_of_securities_is_not_volume(self):
        self.assertEqual(repair.extract(report(),DAY),dict(sz_amount=492661000000,sz_market_cap=25792195000000))

    def test_verify_units_date_invoice_and_conflicts(self):
        for bad in (report("2024-08-29"),[],[{}],report()+report()):
            with self.assertRaises((KeyError,ValueError)):
                repair.extract(bad,DAY)
        doc = report()
        doc[0]["metadata"]["cols"]["cjje"]="成交金额（万元）"
        self.assertRaises(ValueError,repair.extract,doc,DAY)
        for key,value in [("cjje","1.00"),("cjje","0"),("zqsl","20"),("sjzz","—"),("lbmc","A股")]:
            doc = report()
            doc[0]["data"][1][key]=value
            self.assertRaises(ValueError,repair.extract,doc,DAY)
        doc = report()
        doc[0]["data"].append(doc[0]["data"][0])
        self.assertRaises(ValueError,repair.extract,doc,DAY)

    def test_spare_slot_only_after_main_feed_and_never_supersedes_unrounded_data(self):
        with closing(sqlite3.connect(":memory:")) as db:
            setup(db)
            save_market(db,"daily_info",{DAY:dict(sh_amount=101)})
            save_market(db,"sz_daily_info",{"2024-09-02":dict(sz_amount=2)})
            read=Mock(return_value=report())
            repair.step(db,NOW,read=read)
            read.assert_not_called()
            db.execute("INSERT INTO receipts VALUES (?,?,?,?,?)",
                       ("sz_daily_info//2024-08-16/2024-09-02",1,100,10,"ok"))
            repair.step(db,NOW,read=read)
            repair.step(db,NOW,read=read)
            read.assert_called_once_with(DAY)
            data, feeds = read_market(db)
            self.assertIn(repair.FEED,feeds)
            self.assertEqual(data[DAY]["trading_amount"],492661000101)
            self.assertNotIn("trading_volume",data[DAY])
            save_market(db,"sz_daily_info",{DAY:dict(sz_amount=492660999999)})
            data, feeds = read_market(db)
            self.assertNotIn(repair.FEED,feeds)
            self.assertEqual(data[DAY]["trading_amount"],492661000100)
