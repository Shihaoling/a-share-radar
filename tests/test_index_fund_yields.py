from pathlib import Path
import json
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from fund_valuation import holding_metrics
from relay_quotes import publish
from research_valuation import constituent_metrics
from valuation_index_members import complete_weights, points
from valuation_international import parse, report_text, ssga_yield
from valuation_hongkong import daily_pe


class DividendTests(unittest.TestCase):
    def test_constituent_yield_counts_zero_and_respects_cap_coverage(self):
        codes = ["00000"+str(i)+".SZ" for i in range(1,5)]
        roster = {"status":"ready","members":[{"code":x} for x in codes]}
        vals = {c:{"market_cap":w,"dv_ttm":y} for c,w,y in zip(codes,(30,10,45,15),(0,2,4,6))}
        def result():
            out = constituent_metrics({"trade_date":"2026-12-01","items":vals},"2026-12-01",roster)
            return next(m for m in out if m["key"]=="sample_dv_ttm")
        self.assertAlmostEqual(result()["value"],2.9)
        del vals[codes[2]]["dv_ttm"]
        self.assertIsNone(result()["value"])
        self.assertEqual(result()["sample_count"],3)
        output = constituent_metrics({"trade_date":"2026-12-01","items":vals},"2026-12-01",roster)
        partial = next(m for m in output if m["key"]=="partial_dv_ttm")
        self.assertAlmostEqual(partial["value"],(10*2+15*6)/55)
        self.assertAlmostEqual(partial["known_cap_coverage_pct"],55)
        del vals[codes[0]]["dv_ttm"]
        output = constituent_metrics({"trade_date":"2026-12-01","items":vals},"2026-12-01",roster)
        self.assertIsNone(next(m for m in output if m["key"]=="partial_dv_ttm")["value"])

    def test_index_weights_must_be_complete_and_not_from_future(self):
        code = "000300.SH"
        packet = [{"index_code":code,"con_code":c,"trade_date":"20261130","weight":w}
                  for c,w in (("601398.SH",75),("601988.SH",25))]
        dates = complete_weights(code,packet,"2026-12-01")
        self.assertEqual(complete_weights(code,packet[:1],"2026-12-01"),{})
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            publish(cache/("index-weights-"+code+".json"),{"weights":dates})
            snapshots = {d:{"items":{"601398.SH":{"dv_ttm":0},"601988.SH":{"dv_ttm":4}}} for d in ("2026-10-30","2026-12-01")}
            self.assertEqual([(r["date"],r["value"]) for r in points(cache,"399300.SZ",snapshots)],[("2026-12-01",1)])

    def test_fund_combines_disclosed_positions_with_arithmetic_dividend_average(self):
        filings = {("2026-09-30","2026-10-27"):{"A":70,"B":30}}
        def profile(kind,code):
            return {"dv_ttm":("2026-12-01",{"2026-12-01":0 if code=="A" else 6})}
        result, = holding_metrics(filings,profile)
        self.assertEqual((result["key"], result["value"], result["coverage_pct"]),("holding_dv_ttm",1.8,100))
        self.assertEqual(result["ann_date"],"2026-10-27")

    def test_foreign_yield_binds_to_index_field_and_corresponding_date(self):
        text = "INDEX FUNDAMENTALS Index Dividend Yield (%) PE Ratio (Times) HSCAHI 3.36 11.48 HSCAHHI 3.79 10.60 CORRELATION All data as at 30 Oct 2026"
        self.assertEqual(report_text("HKAH",text,dividend=True),{"2026-10-30":3.79})
        raw = b"<section><h2>Yields</h2> as of Nov 27 2026 Fund Distribution Yield 4.1% Index Dividend Yield expressed as a percentage. 1.16%</section>"
        self.assertEqual(ssga_yield(raw),{"2026-11-27":1.16})
        self.assertFalse(ssga_yield(raw.replace(b"Index Dividend Yield",b"Fund Distribution Yield")))
        csv = 'ignore\nTrade Date\tIndex\tIndex Currency\tPE Ratio (times)\tDividend Yield (%)\n20261201\tHang Seng Index 恒生指數\tHKD\t12.76\t3.20'
        self.assertEqual(daily_pe(csv.encode("utf-16"),"2026-12-01",dividend=True),3.2)

    def test_nasdaq_composite_reads_only_exact_benchmark_fields(self):
        data = {"equityCharAsOf":"09/30/2026","equityCharBenchmarkName":"NASDAQ Composite","equityCharacteristics":[
            {"category":"Price/Earnings Trailing","fundValue":"32.1","benchmarkValue":"31.0"},
            {"category":"Price/Earnings Trailing, ex negative earnings","benchmarkValue":"27.0"},
            {"category":"Dividend Yield","fundValue":"0.7","benchmarkValue":"0.5"}]}
        packet={"valueCharacteristics":{"subjectAreaData":data},"fundInformation":{"subjectAreaData":{"cusip":"315912709"}}}
        self.assertEqual(parse("IXIC",json.dumps(packet)),{"2026-09-30":31})
        self.assertEqual(parse("IXIC",json.dumps(packet),dividend=True),{"2026-09-30":.5})
        data["equityCharBenchmarkName"]="NASDAQ-100"
        self.assertEqual(parse("IXIC",json.dumps(packet)),{})
