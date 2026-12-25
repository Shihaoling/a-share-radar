import json
import sys
from datetime import datetime, date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
from market_pulse import MarketPulse, observed, restore, newest, daily_value, observed_history, public_pulse


NOW = datetime.fromisoformat("2026-12-18T10:03:30+08:00")
PRIOR = date(2026, 12, 17)
DAY = NOW.date().isoformat()


def quote(code, price=11):
    return dict(id=code, provider="stock_api", volume_unit="share", volume=100, amount=1000,
                timestamp_quality="source_reported", price=price, previous_close=10,
                quote_date=DAY, quote_timestamp=DAY+"T10:03:00+08:00")


class MarketPulseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pulse = MarketPulse(self.root)
        self.rows = {f"{start+i:06d}.{exchange}": quote(f"{start+i:06d}.{exchange}")
                     for start, exchange, size in [(600000, "SH", 1810), (300000, "SZ", 2310), (920000, "BJ", 160)]
                     for i in range(size)}
        self.roster = set(self.rows)

    def read(self):
        return self.pulse.snapshot(self.rows, self.roster, NOW, PRIOR)

    def test_mixed_settlement_one_field_at_a_time_and_no_ratio_from_estimates(self):
        row = self.read()
        row.update(estimates=dict(base_date=str(PRIOR),stock_count=5000,market_cap=1000,pe_ttm=24))
        feed=dict(source="sxdata_relay",trade_date=DAY,market_pulse=row)
        history=[dict(date=DAY,trading_amount=30,sh_amount=10,sz_amount=20,
                      financing_balance=10,market_cap=None,financing_pct=None)]
        current=observed_history({"history":history},feed,NOW)[0]
        self.assertEqual(current["trading_amount"],30)
        self.assertEqual(current["trading_volume"],row["trading_volume"])
        self.assertEqual(current["pe_ttm"],24)
        self.assertNotIn("trading_amount",current["_snapshots"])
        self.assertIn("盘中",current["_snapshots"]["trading_volume"])
        self.assertIn("估算",current["_snapshots"]["pe_ttm"])
        self.assertIsNone(current["financing_pct"])
        self.assertNotIn("pe_ttm",history[0])
        self.assertIsNone(history[0]["market_cap"])
        self.assertEqual(public_pulse(feed,NOW.replace(hour=10,minute=7))[1],"更新延迟")
        self.assertIsNone(newest(None,{**row,"advancing_pct":-1},DAY,NOW))
        self.assertIsNone(newest(None,{**row,"sh_volume":0},DAY,NOW))

    def test_restart_weekend_and_next_session_open(self):
        row=self.read()
        close=NOW.replace(hour=15,minute=1)
        settled={**row,"as_of":DAY+"T15:00:03+08:00","settled":True}
        self.assertEqual(newest(settled,row,DAY,close),settled)
        self.assertEqual(newest(settled,None,DAY,close),settled)
        path=self.root/"stock-quotes.json"
        packet=dict(source="sxdata_relay",trade_date=DAY,market_pulse=settled)
        path.write_text(json.dumps(packet))
        self.assertEqual(restore(path,close,PRIOR),(settled,None))
        sat=close.replace(day=19)
        self.assertEqual(restore(path,sat,close.date()),(None,settled))
        weekend=dict(source="sxdata_relay",trade_date=str(sat.date()),last_close_pulse=settled)
        path.write_text(json.dumps(weekend))
        self.assertEqual(restore(path,sat,close.date()),(None,settled))
        self.assertEqual(public_pulse(weekend,sat),(settled,"收盘快照"))
        before=close.replace(day=21,hour=9,minute=29)
        monday={**weekend,"trade_date":str(before.date())}
        self.assertEqual(public_pulse(monday,before),(settled,"收盘快照"))
        self.assertEqual(public_pulse(monday,before.replace(minute=30)),(None,None))
        self.assertEqual(public_pulse(weekend,before),(None,None))

    def test_settled_turnover_does_not_retime_or_erase_partial_valuations(self):
        row=self.read()
        close=NOW.replace(hour=15,minute=1)
        first={**row,"as_of":DAY+"T14:59:55+08:00","estimates":dict(
            base_date=str(PRIOR),stock_count=4900,pe_ttm=24,pb=1.5,dividend_yield=2.2)}
        settled={**row,"as_of":DAY+"T15:00:03+08:00","settled":True}
        held=newest(first,settled,DAY,close)
        self.assertEqual(held["estimates"]["pe_ttm"],24)
        self.assertEqual(held["as_of"],settled["as_of"])
        self.assertNotIn("estimates",settled)
        update={**settled,"as_of":DAY+"T15:00:05+08:00","estimates":dict(
            base_date=str(PRIOR),stock_count=5000,pb=1.6)}
        merged=newest(held,update,DAY,close)
        self.assertEqual(merged["estimates"]["pb"],1.6)
        self.assertNotIn("pb",merged["estimates"]["observations"])
        self.assertEqual(merged["estimates"]["observations"]["pe_ttm"],
                         dict(as_of=first["as_of"],stock_count=4900))
        self.assertEqual(newest(merged,first,DAY,close),merged)
        data=dict(source="sxdata_relay",trade_date=DAY,market_pulse=merged)
        recent=observed_history({"history":[dict(date=str(PRIOR),pe_ttm=22)]},data,close)[-1]
        self.assertEqual(recent["pe_ttm"],24)
        self.assertIn("14:59:55",recent["_snapshots"]["pe_ttm"])
        self.assertIn("15:00:05",recent["_snapshots"]["trading_amount"])
        self.assertIn("15:00:05",recent["_snapshots"]["pb"])
        final=observed_history({"history":[dict(date=DAY,pe_ttm=25)]},data,close)[-1]
        self.assertEqual(final["pe_ttm"],25)
        self.assertNotIn("pe_ttm",final["_snapshots"])
        for when in (DAY+"T15:00:06+08:00",str(PRIOR)+"T14:00:01+08:00",DAY+"T12:00:00+08:00"):
            merged["estimates"]["observations"]["pe_ttm"]["as_of"]=when
            self.assertNotIn("pe_ttm",newest(merged,None,DAY,close)["estimates"])

    def test_leverage_checks_disclosure_and_same_row_balance_and_cap(self):
        row=dict(financing_balance=50,market_cap=1000,financing_pct=5,exchanges=["SSE","BSE","SZSE"])
        self.assertEqual(daily_value(row,"financing_pct"),5)
        self.assertIsNone(daily_value({**row,"market_cap":2000},"financing_pct"))
        self.assertIsNone(daily_value({**row,"exchanges":["SSE"]},"financing_balance"))
        for name in ("market_cap","financing_balance","exchanges"):
            self.assertIsNone(daily_value({k:v for k,v in row.items() if k!=name},"financing_pct"))
        self.assertIsNone(daily_value({**row,"_snapshots":{"market_cap":"估算"}},"financing_pct"))

    def test_exclusions_and_session(self):
        row = quote("600001.SH")
        self.assertTrue(observed(row, DAY, NOW))
        for bad in ({"quote_date": str(PRIOR)}, {"quote_timestamp": "2026-12-17T15:00:00+08:00"},
                    {"quote_timestamp": DAY+"T11:00:00+08:00"}, {"volume_unit": "lot"},
                    {"timestamp_quality": "inferred"}, {"volume": float("nan")}, {"price": 0},
                    {"amount": -1}, {"quote_timestamp": DAY+"T10:03:00"}):
            self.assertFalse(observed({**row, **bad}, DAY, NOW), bad)
        self.assertIsNone(self.pulse.snapshot(self.rows, self.roster, NOW.replace(day=21), NOW.date()))

    def test_cumulative_sh_sz_only_and_breadth(self):
        for other in ("689009.SH", "900001.SH", "200001.SZ"):
            self.roster.add(other)
            self.rows[other] = quote(other)
        self.rows["600000.SH"].update(quote_date=str(PRIOR))
        self.rows["600001.SH"].update(price=10)
        self.rows["300002.SZ"].update(price=9)
        self.rows["300003.SZ"].update(volume=250)
        pulse = self.read()
        self.assertEqual((pulse["sh_volume"],pulse["sz_volume"]), (180900,231150))
        self.assertEqual((pulse["trading_volume"],pulse["trading_amount"]), (412050,4119000))
        self.assertEqual((pulse["advancing"],pulse["flat"],pulse["declining"]), (4117,1,1))
        self.assertNotIn("estimates",pulse)
        self.assertEqual(self.read(),pulse)
        self.rows = {k:v for k,v in self.rows.items() if not k.endswith(".SZ") or k.startswith("3000")}
        self.assertIsNone(self.read())

    def test_close_requires_both_exchanges_and_ignores_isolated_stale_ticks(self):
        now = NOW.replace(hour=15,minute=2)
        for k, row in self.rows.items():
            if k.endswith(".SH"):
                row["quote_timestamp"] = DAY+"T15:00:03+08:00"
        self.assertFalse(self.pulse.snapshot(self.rows,self.roster,now,PRIOR)["settled"])
        for k, row in self.rows.items():
            if k.endswith(".SZ") and k != "300010.SZ":
                row["quote_timestamp"] = DAY+"T15:00:03+08:00"
        self.assertTrue(self.pulse.snapshot(self.rows,self.roster,now,PRIOR)["settled"])

    def test_priority_batch_cannot_mask_delayed_exchange(self):
        for code, row in self.rows.items():
            if code.endswith(".SH") and code.startswith("600"):
                row.update(quote_timestamp=DAY+"T09:46:10+08:00")
        self.assertEqual(self.read()["as_of"], DAY+"T09:46:10+08:00")

    def test_valuation_uses_prior_day_basis_and_refreshes_after_file_replacement(self):
        close = {"date": str(PRIOR), "market_cap": 100000000000, "financing_balance": 175000000}
        self.pulse.daily.write_text(json.dumps({"history":[close]}))
        base = {"trade_date":str(PRIOR),"items":{key:dict(market_cap=2,pe_ttm=10,pb=.95,dv_ttm=2.2) for key in self.rows}}
        self.pulse.valuation.write_text(json.dumps(base))
        self.pulse.liquidity.parent.mkdir()
        self.pulse.liquidity.write_text(json.dumps({"items":{"stock:"+key:{"float_shares":{
            "value":100, "as_of":str(PRIOR), "unit":"股"}} for key in self.rows}}))
        result = self.read()
        values = result["estimates"]
        self.assertEqual(values["market_cap"],110000000000)
        self.assertEqual(values["float_market_cap"],1100*len(self.rows))
        self.assertEqual(values["below_book_pct"],0)
        self.assertEqual((values["pe_ttm"],values["pb"],values["dividend_yield"]),(11,1.045,2))
        self.assertNotIn("financing_balance",values)
        self.assertNotIn("financing_balance",result)
        self.pulse.liquidity.write_text("not yet available")
        self.assertNotIn("float_market_cap",self.read()["estimates"])
        self.rows = {k:v for k,v in self.rows.items() if not k.endswith(".BJ")}
        self.assertNotIn("estimates",self.read())
        self.pulse.valuation.write_text(json.dumps({**base,"trade_date":DAY}))
        self.assertNotIn("estimates",self.read())
