from datetime import date,datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import benchmark_history as bh
from pipeline.calendar import SHANGHAI, is_trading_day

END=date(2026,12,11)
NOW=datetime(2026,12,13,13,0,tzinfo=SHANGHAI)
CODE="000001.SH"


def series():
    return [dict(trade_date=d.strftime("%Y%m%d"),ts_code=CODE,close=3000+i,pre_close=2999+i,pct_chg=100/(2999+i))
            for i,d in enumerate((END-timedelta(days=x) for x in range(1100))) if is_trading_day(d)]


class Archive(unittest.TestCase):
    def test_only_validated_dated_closes(self):
        data=series()
        start=bh.boundary(END)
        self.assertGreater(len(bh.receipts(data,CODE,start,END)),700)
        self.assertEqual(bh.boundary(date(2024,2,29)), date(2014,2,28))
        for bad in (data[:5],data+[data[0]],data+[dict(data[0],ts_code='000300.SH')],
                    [dict(data[0],close=0)]+data[1:],[dict(data[0],pct_chg=20)]+data[1:],
                    [dict(data[0],trade_date="20261212")]+data[1:]):
            with self.assertRaises(bh._Failure):
                bh.receipts(bad,CODE,start,END)

    def test_single_start_conflict_rejection_and_preservation(self):
        with TemporaryDirectory() as temp:
            out=Path(temp)
            client=Mock()
            client.request_primary.return_value=series()
            bh.publish(out/"daily-market.json",{"bars":{"sh000001":{
                "2026-12-11":dict(date="2026-12-11",complete=True,close=3499,provider="stock_api"),
                "2026-12-10":dict(date="2026-12-10",complete=False,close=3444,provider="stock_api")}}})
            self.assertTrue(bh.step(client,out,out,END,NOW))
            client.request_primary.assert_called_once()
            packet=bh.read_packet(out/"benchmark-history.json")
            self.assertEqual(packet['series'][CODE],[["2026-12-11",3499]])
            self.assertIn(CODE,bh.read_packet(out/"benchmark-retry.json"))
            self.assertTrue(bh.step(client,out,out,END,NOW))
            self.assertEqual(client.request_primary.call_args.args[1]["ts_code"],"000300.SH")

    def test_deferred_does_not_cool_good_receipts(self):
        with TemporaryDirectory() as temp:
            client=Mock()
            client.request_primary.side_effect=bh._Failure("shared_spacing",deferred=True)
            self.assertTrue(bh.step(client,Path(temp),Path(temp),END,NOW))
            self.assertFalse((Path(temp)/"benchmark-retry.json").exists())
