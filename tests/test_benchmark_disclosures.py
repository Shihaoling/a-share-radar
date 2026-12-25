import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import request_usage
import valuation_history as history
import valuation_international as data


def fidelity(disabled=False):
    detail = {"equityCharAsOf":"10/31/2026","equityCharBenchmarkName":"NASDAQ Composite",
              "equityCharacteristics":[{"category":"Price/Earnings Trailing","benchmarkValue":"28.7"},
                                        {"category":"Dividend Yield","benchmarkValue":"0.60"}]}
    return {"fundInformation":{"subjectAreaData":{"cusip":"315912709"}},
            "valueCharacteristics":{"showSection":str(not disabled),"subjectAreaData":None if disabled else detail}}


def spy(pe="Dec 17 2026", dy="Dec 17 2026", ticker="SPY"):
    return (f"<title>{ticker}: State Street</title>"
            f"<section><h2>Index Characteristics</h2> as of {pe} Price/Earnings 21.59 </section>"
            f"<section><h2>Yields</h2> as of {dy} Index Dividend Yield expressed as a percentage. 1.19%</section>").encode()


class USDisclosures(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.root=self.state/"asset-research/valuation-history"
        self.calls=[]

    def collect(self, raw, local="19T07:14", code="SPX"):
        now=datetime.fromisoformat("2026-12-"+local+":00+08:00")
        def read(url):
            self.calls.append(url)
            if isinstance(raw,Exception):
                raise raw
            return raw
        data.collect(self.root,now.date().isoformat(),now=now,read=read,codes=[code])
        return request_usage.benchmark_checks(self.state,now.timestamp())[0]

    def render(self):
        folder=self.state/"output"
        with patch.object(history,"read_sections",return_value={}):
            history.render(self.root,folder,self.state/"quote-output",self.state/"no.db",
                           "2026-12-18","2026-12-19T18:47:11+08:00",only="index",only_code="SPX")
        return json.loads((folder/"index/SPX.json").read_bytes())

    def test_hidden_monthly_section_preserves_receipts_and_has_no_daily_close_target(self):
        ok=self.collect(json.dumps(fidelity()),"18T07:14","IXIC")
        path=self.root/"disclosed-IXIC.json"
        before=path.read_bytes()
        self.assertEqual(ok["status"],"reported")
        hidden=fidelity(True)
        self.assertEqual(data.parse("IXIC",json.dumps(hidden)),{})
        latest=self.collect(json.dumps(hidden),code="IXIC")
        self.assertEqual((latest["status"],latest["pe_date"],latest["yield_date"],latest["close_date"]),
                         ("not_disclosed","2026-10-31","2026-10-31",None))
        self.collect(json.dumps(fidelity()),"19T21:27","IXIC")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(path.read_bytes(),before)

    def test_unrecognized_benchmark_is_not_reported_as_undisclosed(self):
        for bad in [None,{"fundInformation":None},{"valueCharacteristics":{"subjectAreaData":None}}]:
            self.assertEqual(data.parse("IXIC",json.dumps(bad)),{})
        bad=fidelity()
        bad["valueCharacteristics"]["subjectAreaData"]["equityCharBenchmarkName"]="Nasdaq-100"
        self.assertEqual(self.collect(json.dumps(bad),code="IXIC")["status"],"unrecognized")
        self.assertFalse(data.series(self.root,"IXIC"))

    def test_us_open_day_late_release_independent_dates_and_same_slot_dedupe(self):
        first=self.collect(spy(),"18T07:14")
        self.assertEqual(first["status"],"reported")
        early=self.collect(spy())
        self.assertEqual((early["status"],early["close_date"]),("pending_close","2026-12-18"))
        self.collect(spy("Dec 18 2026"),"19T09:00")
        self.assertEqual(len(self.calls),2)
        later=self.collect(spy("Dec 18 2026"),"19T18:47")
        self.assertEqual((later["pe_date"],later["yield_date"]),("2026-12-18","2026-12-17"))
        self.collect(spy(),"19T21:27")
        self.assertEqual(len(self.calls),3)
        fields={m["key"]:m for m in self.render()["metrics"]}
        self.assertEqual((fields["pe"]["as_of"],fields["disclosed_yield"]["as_of"]),("2026-12-18","2026-12-17"))
        self.assertEqual(fields["pe"]["count"],2)
        self.assertEqual(fields["pe"]["comparison_count"],0)
        latest=self.collect(spy("Dec 18 2026","Dec 18 2026"),"20T07:14")
        self.assertEqual(latest["status"],"reported")
        self.assertEqual(latest["yield_date"],"2026-12-18")
        self.collect(spy(),"20T21:27")
        self.assertEqual(len(self.calls),4)

    def test_dont_change_old_evidence_when_source_is_wrong_or_unreachable(self):
        self.collect(spy())
        before=(self.root/"disclosed-SPX.json").read_bytes()
        self.assertEqual(self.collect(spy(ticker="DIA"),"19T18:47")["status"],"unrecognized")
        row=self.collect(TimeoutError("provider details"),"20T07:14")
        self.assertEqual(row["status"],"fetch_failed")
        self.assertNotIn("provider",str(row))
        self.assertEqual(before,(self.root/"disclosed-SPX.json").read_bytes())

    def test_yield_only_future_filter_and_early_close(self):
        row=self.collect(spy("Dec 18 2026","Dec 17 2026"),"19T02:00")
        self.assertEqual((row["status"],row["close_date"]),("partial","2026-12-17"))
        self.assertNotIn("pe_date",row)
        self.assertEqual([i["key"] for i in self.render()["metrics"]],["disclosed_yield"])
        early=self.collect(spy("Dec 24 2026","Dec 24 2026"),"25T02:01")
        self.assertEqual((early["status"],early["close_date"]),("reported","2026-12-24"))
        self.assertEqual(self.collect(spy("Dec 25 2026","Dec 26 2026"),"27T08:01")["status"],"unrecognized")

    def test_one_previous_end_per_month_and_no_weight_for_current_days(self):
        points=[{"date":"2025-11-26"},{"date":"2025-11-28"},{"date":"2025-12-31"}]
        points.extend({"date":f"2026-{i:02d}-19"} for i in range(1,13))
        points.extend([{"date":"2026-12-20"},{"date":"2026-12-21"}])
        prior=data.comparison_dates(points)
        self.assertEqual(len(prior),13)
        self.assertIn("2025-11-28",prior)
        self.assertNotIn("2025-11-26",prior)
        self.assertNotIn("2026-12-20",prior)

    def test_control_projection_is_a_whitelist(self):
        self.collect(spy())
        p=self.root/"check-SPX.json"
        row=json.loads(p.read_bytes())
        check=lambda:request_usage.benchmark_checks(self.state,datetime.fromisoformat("2026-12-20T19:00:00+08:00").timestamp())
        p.write_text(json.dumps({**row,"other":"private"}))
        self.assertNotIn("private",str(check()))
        for invalid in [{"status":"other"},{"code":"IXIC"},{"day":"2026-12-15"},{"checked_at":None}]:
            p.write_text(json.dumps({**row,**invalid}))
            self.assertFalse(check())
