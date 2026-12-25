from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import cycle_history as cycles
import hsi_daily_pe as pe
from relay_quotes import publish
import valuation_history as val
import valuation_international as intl


def receipt(d, ratio=12.7, price=22593.49, name="Hang Seng Index 恒生指數"):
    return ("交易日\nTrade Date\tIndex\tIndex Currency\tIndex Close\tPE Ratio (times)\n"
            f"{d.replace('-','')}\t{name}\tHKD\t{price}\t{ratio}\n").encode("utf-16")


DAYS = ["2026-12-21","2026-12-22","2026-12-23"]


class HangSengDaily(unittest.TestCase):
    def test_session_identity_and_columns(self):
        day = DAYS[-1]
        self.assertEqual(pe.parse(receipt(day),day),dict(close=22593.49,pe=12.7))
        for raw in [receipt(DAYS[1]),receipt(day,0),receipt(day,"nan"),receipt(day,12,-1),
                    receipt(day,name="Hang Seng TECH Index"),receipt(day,price="inf")]:
            with self.assertRaises(ValueError):
                pe.parse(raw,day)
        self.assertFalse(pe.valid_day("2026-12-25"))
        self.assertFalse(pe.valid_day("2026-12-20"))

    def test_backfill_retry_preserves_older_values_and_uses_only_listed_paths(self):
        calls = []
        def read(url):
            if url == pe.REPORTS:
                entries = [dict(date=d,url=pe.resource(d)) for d in DAYS]
                entries.append(dict(date="2026-12-18",url="https://untrusted.example"))
                return json.dumps([dict(seriesCode="hsi",reportList=[dict(reportType="idx",reportDate=entries)])])
            calls.append(url)
            if len(calls)==1:
                raise TimeoutError
            return receipt(next(d for d in DAYS if url==pe.report_url(d)))
        with TemporaryDirectory() as d:
            root=Path(d)
            self.assertEqual(set(pe.collect(root,DAYS[1],read=read,pause=lambda _:None)),{DAYS[0]})
            pe.collect(root,DAYS[2],read=read,pause=lambda _:None)
            self.assertEqual(set(pe.archive(root)),set(DAYS))
            pe.collect(root,DAYS[2],read=read)
            self.assertEqual(calls,[pe.report_url(DAYS[i]) for i in (1,0,2,1)])

    def test_issuer_precedence_comparisons_and_daily_estimates(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            prices = {DAYS[0]:100,DAYS[1]:105,DAYS[2]:120}
            monthly = [dict(date=day,value=v) for day,v in
                       [("2026-09-30",10),("2026-10-30",12),("2026-11-30",14),(DAYS[0],9)]]
            publish(root/pe.ARCHIVE,dict(code="HSI",days={DAYS[0]:dict(pe=11,close=100)}))
            live=dict(date=DAYS[2],hsi_pe=13,hsi_pe_source=pe.report_url(DAYS[2]))
            points=pe.observations(root,monthly,live,prices,DAYS[2])
            self.assertEqual([p["value"] for p in points],[10,12,14,11,13])
            metric=val.historical_metric("pe",points,DAYS[2],pe.METHOD,comparisons=intl.comparison_dates(points))
            self.assertEqual((metric["comparison_count"],metric["median"]),(3,12))
            self.assertEqual(pe.estimates(points,prices,DAYS[2]),[[DAYS[1],11.55,DAYS[0]]])
            self.assertEqual(pe.observations(root,monthly,live,prices,DAYS[1])[-1]["date"],DAYS[0])

    def test_no_lookahead_no_chaining_no_carry_across_prolonged_gaps(self):
        points=[dict(date="2015-01-30",value=15),dict(date="2015-02-27",value=11)]
        prices={"2015-01-02":23605.04,"2015-01-30":20000,"2015-02-02":21000,
                "2015-02-03":23000,"2015-02-04":None,"2015-02-07":4,
                "2015-03-02":24000,"2015-06-09":18000}
        self.assertEqual(pe.estimates(points,prices,"2015-12-31"),[
            ["2015-01-02",11.01,"2014-12-31"],["2015-02-02",15.75,"2015-01-30"],
            ["2015-02-03",17.25,"2015-01-30"]])
        self.assertFalse(pe.estimates([],prices,"2015-12-31"))
        self.assertTrue(all(cycles.valid_date(day,"HK") for day in DAYS))

    def test_chart_only_estimates_do_not_become_official_or_spill_into_tech(self):
        day=DAYS[0]
        with TemporaryDirectory() as d:
            state=Path(d)
            for code in ("HSI","HKTECH"):
                data=dict(kind="index",code=code,metrics=[dict(key="pe",unit="倍",
                    points=[dict(date=day,value=12,source_url=pe.report_url(day)),
                            dict(date=DAYS[2],value=14,source_url=pe.report_url(day))],
                    estimates=[[day,1,day],[DAYS[1],12.3,day],[DAYS[2],13,day],
                               [DAYS[1],13,DAYS[2]],["2026-12-25",13,day]])])
                publish(state/"quote-output/valuation-history/index"/(code+".json"),data)
                m,=cycles.disclosed_metrics(state,code)
                self.assertNotIn("estimates",m)
                self.assertEqual(len(m["points"]),2)
                m,=cycles.packet("index",code,state=state)["metrics"]
                self.assertNotIn("source_url",m["points"][1])
                if code=="HSI":
                    self.assertEqual(m["estimates"],[[DAYS[1],12.3,day]])
                    self.assertEqual(m["points"][0]["source_url"],pe.report_url(day))
                else:
                    self.assertNotIn("estimates",m)
                    self.assertNotIn("source_url",m["points"][0])
