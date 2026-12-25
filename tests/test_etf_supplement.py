import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
from etf_supplement import parse, augment, etf
from etf_liquidity import project, shanghai_now


def sample(code, changes=None):
    fields = [""] * 85
    for i, value in {2:code[:6], 3:1.2, 4:1.0, 5:1.1, 6:160, 30:"20261221161122",
                     33:1.3, 34:1.1, 35:"1.2/160/19200", 36:160, 57:1.92,
                     61:"ETF", 82:"CNY", **(changes or {})}.items():
        fields[i] = str(value)
    return 'v_'+code[-2:].lower()+code[:6]+'="'+'~'.join(fields)+'";\n'


def primary(code, tm="15:00:00"):
    return dict(ts_code=code, trade_time="2026-12-21 "+tm, vol=16000, amount=19200,
                close=1.2, pre_close=1, high=1.3, low=1.1, open=1.1)


class EtfMissing(unittest.TestCase):
    def setUp(self):
        self.now = shanghai_now(datetime(2026,12,21,16,11,25))
        self.ref = "510300.SH"
        self.new = "589100.SH"
        self.allowed = {self.ref, self.new}
        self.packet = project({},[primary(self.ref)],self.allowed,["SH"],self.now)[0]

    def fill(self, packet=None):
        return augment(packet or self.packet, self.allowed, self.now,
                       lambda wanted: "".join(sample(c) for c in wanted), lambda: self.now)

    def test_catalog_scope_not_based_on_success(self):
        for name in ("某公司ETF联接A","地产REITs","ETF-LOF","ETF-FOF","一般基金"):
            self.assertFalse(etf({"code":self.new,"name":name}))
        self.assertTrue(etf({"code":self.new,"name":"某公司ETF（QDII）"}))
        self.assertFalse(etf({"code":"001111.OF","name":"ETF"}))

    def test_native_units_and_no_symbol_confusion(self):
        data=parse(sample(self.new)+sample("589100.SZ"),self.allowed,self.now)
        self.assertEqual(list(data),[self.new])
        row=data[self.new]
        self.assertEqual(row["volume"]["value"],16000)
        self.assertEqual(row["amount"]["value"],19200)
        self.assertEqual(row["quote"]["change_pct"],20)
        self.assertEqual(row["quote"]["time_basis"],"observation")
        self.assertIn("16:11:22",row["quote"]["as_of"])

    def test_duplicates_stale_inconsistent_amount_and_wrong_instrument(self):
        for bad in ({2:"589101"},{61:"A"},{82:"USD"},{82:""},{6:15},{36:1},{57:5},
                    {33:1.1},{3:"NaN"},{35:"1.2/160/49200",57:4.92},
                    {30:"20261220152231"},{30:"20261221142012"},{30:"20261221161128"}):
            self.assertFalse(parse(sample(self.new,bad),self.allowed,self.now),bad)
        self.assertFalse(parse(sample(self.new)+sample(self.new,{4:1.1}),self.allowed,self.now))
        early=self.now.replace(hour=11)
        self.assertFalse(parse(sample(self.new,{30:"20261221110000"}),self.allowed,early))

    def test_primary_first_and_a_healthy_reference_is_required(self):
        for raw in (sample(self.new),sample(self.ref,{4:2})+sample(self.new),
                    sample(self.ref,{6:80,36:80,35:"1.2/80/9600",57:.96})+sample(self.new)):
            self.assertIs(augment(self.packet,self.allowed,self.now,lambda _:raw,lambda:self.now),self.packet)
        self.assertIs(self.fill({"trade_date":"old"}).get("items"),None)
        self.assertIs(augment(self.packet,self.allowed,self.now,lambda _:"",lambda:self.now+timedelta(days=1)),self.packet)
        filled=self.fill()
        self.assertNotIn(self.new,self.packet["items"])
        self.assertIs(filled["items"][self.ref],self.packet["items"][self.ref])
        self.assertEqual(filled["secondary"],"tencent")
        result,receipt,missing=project(filled,[primary(self.ref,"15:00:01")],self.allowed,["SH"],self.now)
        self.assertEqual(receipt["SH"]["prior"],1)
        self.assertFalse(missing)
        self.assertEqual(result["secondary"],"tencent")
        restored=project(result,[primary(self.new),primary(self.new,"14:59:00")],self.allowed,["SH"],self.now)[0]
        self.assertNotIn("secondary",restored)
        self.assertIn("15:00:00",restored["items"][self.new]["quote"]["as_of"])
        self.assertIs(self.fill(restored),restored)
