from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import valuation_history as valuations
import valuation_international as international
import valuation_liquidity as liquidity
import valuation_hongkong as hk
import valuation_archive as archive


class HistoryTests(unittest.TestCase):
    def test_percentile_current_loss_and_fiscal_basis(self):
        points = [{"date":f"2026-{i:02}-01", "value":v} for i,v in enumerate((2,3,3,3),1)]
        metric = valuations.historical_metric("pe_ttm", points, "2026-04-01", "same field")
        self.assertEqual(metric["percentile"],66.67)
        missing = valuations.historical_metric("pe_ttm",points,"2026-05-01","same field")
        self.assertIsNone(missing["value"])
        self.assertIsNone(missing["percentile"])
        self.assertEqual(missing["end_date"],"2026-04-01")
        self.assertIsNone(valuations.historical_metric("pb",[*points,{"date":"2026-05-01","value":-1}],"2026-05-01","")["percentile"])
        self.assertIsNone(valuations.historical_metric("pe", points[:3], "2026-03-01", "")["percentile"])

    def test_month_end_chinese_market_calendar(self):
        days = valuations.month_ends(date(2026,12,1))
        self.assertEqual(len(days),13)
        self.assertEqual(days[-2:],["2026-10-30","2026-11-30"])
        self.assertEqual(days[0],"2025-11-28")

    def test_daily_chart_observations_do_not_change_month_end_percentile(self):
        rows = [{"date":d,"value":v} for d,v in [("2026-04-30",10),("2026-05-29",20),
                ("2026-06-29",100),("2026-06-30",30),("2026-07-01",25)]]
        m = valuations.historical_metric("pe_ttm",rows,"2026-07-01","same field",
                                         comparisons=valuations.comparison_days("2026-07-01"))
        self.assertEqual((m["count"],m["comparison_count"],m["median"],m["percentile"]),(5,3,20,66.67))

    def test_index_archive_binds_code_and_verified_sessions(self):
        start,end = date(2023,12,4),date(2026,12,4)
        expected = set(valuations.recent_sessions(end.isoformat(),728))
        rows = [{"ts_code":"000001.SH", "trade_date":d.replace("-", ""), "pe_ttm":17} for d in expected]
        rows.append({"ts_code":"000001.SH", "trade_date":"20231209", "pe_ttm":22})  # Saturday
        self.assertEqual(archive.index_rows(rows,"000001.SH",start,end).keys(),expected)
        with self.assertRaisesRegex(archive._Failure,"unexpected_valuation_series"):
            archive.index_rows([*rows,{"ts_code":"000002.SH","trade_date":"20261204","pe_ttm":17}],"000001.SH",start,end)

    def test_liquidity_units_conflicting_rows_and_missing(self):
        row = {"ts_code":"600000.SH","trade_date":"20261201","vol":4,"amount":6,"float_mv":10,"float_share":11,"circ_mv":12}
        v = lambda api: liquidity.normalize(api,[row],"2026-12-01")["600000.SH"]
        self.assertEqual(v("daily"),{"volume":400,"amount":6000})
        self.assertEqual(v("sw_daily"),{"volume":40000,"amount":60000,"float_mv":100000})
        self.assertEqual(v("ths_daily"),{"volume":400,"float_mv":10})
        self.assertEqual(v("daily_basic"),{"float_shares":110000,"float_mv":120000})
        self.assertEqual(v("index_dailybasic"),{"float_shares":11,"float_mv":10})
        self.assertFalse(liquidity.normalize("daily",[row,{**row,"vol":5}],"2026-12-01"))

    def test_board_accepts_only_complete_same_day_information(self):
        roster = {"status":"ready","members":[{"code":"A"},{"code":"B"}]}
        fields = {"A":{"amount":liquidity.field_value("amount",10,"2026-10-30","daily")},
                  "B":{"amount":liquidity.field_value("amount",40,"2026-11-30","daily")}}
        sample = liquidity.board_fields({},fields,roster)["amount"]
        self.assertEqual((sample["value"],sample["sample_count"],sample["total_count"]),(40,1,2))
        self.assertIn("样本",sample["label"])
        fields["A"]["amount"]["as_of"] = "2026-11-30"
        self.assertEqual(liquidity.board_fields({},fields,roster)["amount"]["value"],50)

    def test_stock_identity_excludes_b_shares_funds_bonds_and_receipts_from_a_share_class(self):
        check = valuations.stock_class
        self.assertEqual([check(s) for s in ("200581.SZ","201872.SZ","900942.SH")],["B股"]*3)
        self.assertEqual(check("689009.SH"),"境内存托凭证")
        self.assertEqual([check(s) for s in ("510300.SH","159915.SZ","113052.SH")],["证券类别待核实"]*3)
        self.assertEqual([check(s) for s in ("302132.SZ","832317.BJ","600519.SH")],["A股"]*3)

    def test_hkex_uses_securities_quotation_and_its_currency(self):
        sample = b'DATE: 30 NOV 2026  name = "quotations" SHARES TRADED/ TURNOVER ($)\n*  700 TENCENT  HKD 352.00 359.20 359.80 37,167,039\n   359.20 359.00 351.60 13,283,293,147\n'
        self.assertEqual(hk.hkex_quotes(sample,"2026-11-30",{"00700.HK"})["00700.HK"],
                         {"volume":37167039,"amount":13283293147,"currency":"港元","name":"TENCENT"})
        self.assertFalse(hk.hkex_quotes(sample,"2026-12-01",{"00700.HK"}))

    def test_index_disclosures_bind_row_heading_and_date(self):
        s = "<section><h2>Fund Characteristics</h2>as of Nov 30 2026 Price/Earnings 99</section>"
        good = s+"<section><h2>Index Characteristics</h2>as of Nov 27 2026 <tr>Price/Earnings 22.26</tr> Price/Earnings Ratio FY1 19.01</section>"
        self.assertEqual(international.ssga_index("SPX",good.encode()),{"2026-11-27":22.26})
        self.assertFalse(international.ssga_index("SPX",s.encode()))
        hk = "INDEX FUNDAMENTALS Index Dividend Yield (%) PE Ratio (Times) HSCAHI 3.36 11.48 HSCAHHI 3.79 10.60 CORRELATION All data as at 30 Oct 2026"
        self.assertEqual(international.report_text("HKAH",hk),{"2026-10-30":10.6})
