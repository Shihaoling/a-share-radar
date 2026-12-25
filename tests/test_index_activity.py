import sys
import unittest
from datetime import date,datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import index_activity as a
from pipeline.calendar import SHANGHAI, is_trading_day

END = date(2026,12,18)
NOW = datetime(2026,12,20,14,52,tzinfo=SHANGHAI)
CODE = "399006.SZ"
LAST = END.isoformat()


def series(code=CODE):
    start=a.boundary(END)
    return [dict(trade_date=d.strftime("%Y%m%d"),ts_code=code,close=2000+i,vol=1023.54+i,amount=9000.12345+i)
            for i in range((END-start).days+1) if is_trading_day(d:=END-timedelta(days=i))]


class Activity(unittest.TestCase):
    def test_single_symbol_and_archive_use_identical_conversion_at_the_join(self):
        from valuation_liquidity import read_latest, normalize
        bar = dict(complete=True,date=LAST,source="stock_api",volume_unit="lot",
                   amount_unit="CNY_thousand",volume=21298212.74,amount=131787519.78566)
        a.publish(self.out/"daily-market.json",{"bars":{"sz399006":{LAST:bar}}})
        native = read_latest(self.cache,self.out)["index"][CODE]
        multi = normalize("index_daily", [{"ts_code":CODE,"trade_date":"20261218",
                          "vol":bar["volume"],"amount":bar["amount"]}], LAST)[CODE]
        self.assertEqual(native["volume"]["value"],2129821274)
        self.assertEqual({k:v["value"] for k,v in native.items()},multi)
        a.publish(self.cache/"index-activity"/f"{CODE}.json",{
            "code":CODE,"source":"index_daily","days":{LAST:a.pair(bar["volume"],bar["amount"])}})
        native["volume"]["value"] = 2129821273.9999998
        joined=a.attach(self.cache,CODE,native,LAST)
        for key in ("volume","amount"):
            self.assertEqual(joined[key]["value"],multi[key])
            self.assertEqual(joined[key]["points"][-1]["value"],multi[key])

    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out=Path(temp.name)
        self.cache=self.out/"private"
        self.client=Mock()
        self.rows=series()
        self.client.request_primary.return_value=self.rows
        self.series=[[date.fromisoformat(r["trade_date"]).isoformat(),r["close"]] for r in self.rows]
        self.detail=self.out/"valuation-history/index"/f"{CODE}.json"
        a.publish(self.detail,dict(kind="index",code=CODE,metrics=[{"key":"pe","value":17}],
                                   liquidity={"float_shares":{"value":12}}))
        a.publish(self.out/"benchmark-history.json",{"series":{CODE:self.series}})

    def step(self):
        return a.step(self.client,self.cache,self.out,END,NOW)

    def test_native_daily_units_repeated_run_and_public_valuation_preserved(self):
        self.assertEqual(a.boundary(date(2024,2,29)),date(2021,2,28))
        self.assertTrue(self.step())
        detail=a.read_packet(self.detail)
        self.assertEqual(detail["metrics"],[{"key":"pe","value":17}])
        items=detail["liquidity"]
        self.assertEqual(items["float_shares"],{"value":12})
        for key,unit,v in (("volume","股",102354),("amount","元",9000123.45)):
            item=items[key]
            self.assertEqual(item["value"],v)
            self.assertEqual(item["unit"],unit)
            self.assertEqual(item["points"][-1],dict(date=LAST,value=v))
            self.assertEqual(len(item["points"]),len(self.rows))
        before=self.detail.stat().st_mtime_ns
        self.assertFalse(self.step())
        self.assertEqual(self.detail.stat().st_mtime_ns,before)
        self.client.request_primary.assert_called_once()
        self.assertEqual(self.client.request_primary.call_args.kwargs,{"bulk":True})
        newer=a.attach(self.cache,CODE,{"amount":a.field_value("amount",122,"2026-12-21","index_daily")},"2026-12-21")
        self.assertEqual(newer["amount"]["points"][-1],dict(date="2026-12-21",value=122))
        self.assertEqual(newer["volume"]["as_of"],LAST)
        self.assertEqual(a.attach(self.cache,"HSI",{},LAST),{})

    def test_one_request_across_six_benchmarks_and_deferred_gate(self):
        a.publish(self.out/"benchmark-history.json",{"series":{k:self.series for k in a.NAMES}})
        self.client.request_primary.side_effect=a._Failure("shared_spacing",deferred=True)
        self.assertTrue(self.step())
        self.client.request_primary.assert_called_once()
        self.assertFalse((self.cache/"activity-retry.json").exists())
        self.assertNotIn("amount",a.read_packet(self.detail)["liquidity"])

    def test_no_unverified_dates_or_wrong_scale_and_resume_after_failure(self):
        bar=dict(complete=True,date=LAST,provider="stock_api",volume_unit="lot",amount_unit="CNY_thousand",
                 volume=1023.54,amount=9000.12345,close=2000)
        for change in (dict(volume_unit="股"),dict(amount_unit="元"),dict(complete=False),
                       dict(close=1999),dict(ts_code="000300.SH"),dict(volume=-1)):
            self.assertFalse(a.collect_bars({"sz399006":{LAST:{**bar,**change}}},CODE,dict(self.series)))
        a.publish(self.out/"daily-market.json",dict(bars={"sz399006":{LAST:bar}}))
        self.rows[0]["amount"]*=1000
        self.assertTrue(self.step())
        self.assertEqual(a.cached(self.cache,CODE,LAST),{LAST:[102354,9000123.45]})
        self.assertFalse(self.step())
        self.assertIn(CODE,a.read_packet(self.cache/"activity-retry.json"))
        self.client.request_primary.return_value=series()
        self.assertTrue(a.step(self.client,self.cache,self.out,END,NOW+timedelta(hours=7)))
        self.assertEqual(len(a.cached(self.cache,CODE,LAST)),len(self.rows))

    def test_missing_duplicated_or_conflicting_receipt_is_not_published(self):
        rows=self.rows
        for bad in (rows[1:],rows+[rows[0]],*[rows[1:]+[{**rows[0],**kw}] for kw in (
                    dict(close=1999),dict(vol=None),dict(vol=True),dict(amount=0),dict(ts_code="000300.SH"))]):
            with self.assertRaises(a._Failure):
                a.verify(bad,CODE,a.boundary(END),END,dict(self.series),{})
