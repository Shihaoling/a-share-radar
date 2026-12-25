from datetime import date, datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import benchmark_comparison as bc
from research_fast import plain
from research_metric_catalog import parse_page
from research_assistant import chat
from pipeline.calendar import SHANGHAI

NOW=datetime(2026,12,13,13,0,tzinfo=SHANGHAI)
A,B="000001.SH","000300.SH"
SELECTION={"codes":[A,B],"from":"2025-12-11","to":"2026-12-11"}


def fixture():
    return {"source":"index_daily","schema_version":1,"series":{
        A:[["2025-12-11",100],["2025-12-12",110],["2026-12-10",121],["2026-12-11",99]],
        B:[["2025-12-12",20],["2026-12-10",19]]}}


class Comparison(unittest.TestCase):
    def setUp(self):
        self.store=Mock(now=NOW,out=Path("."))
        self.store.load.return_value=fixture()

    def test_context_validation(self):
        for val in [[],None,{},dict(SELECTION,codes=[A,A]),dict(SELECTION,codes=[{}]),
                    dict(SELECTION,codes=["../a"]),dict(SELECTION,to="2026-02-29"),dict(SELECTION,to="2021-02-28")]:
            self.assertIsNone(bc.controls(val))
        self.assertNotIn("comparison",parse_page({"page":"news","comparison":SELECTION}))
        value=parse_page({"page":"overview","comparison":dict(SELECTION,other="ignore")})
        self.assertEqual(value["comparison"],SELECTION)
        self.assertEqual(value["chart"],"指数对比")

    def test_same_observed_start_and_finish(self):
        data=bc.compare(self.store,SELECTION)
        self.assertEqual((data["from"],data["through"]),("2025-12-12","2026-12-10"))
        self.assertAlmostEqual(data["indices"][0]["change_pct"],10)
        self.assertAlmostEqual(data["indices"][1]["change_pct"],-5)
        self.assertIn("15.00 个百分点",bc.answer(data)[0])
        self.assertIsNone(bc.compare(self.store,dict(SELECTION,to="2025-12-13")))
        self.assertEqual(bc.months_ago(date(2024,2,29),12),date(2023,2,28))

    def test_policy_weekend_anchor_and_missing_endpoint(self):
        days=["2026-11-27","2026-11-30","2026-12-01","2026-12-02","2026-12-03","2026-12-04","2026-12-07"]
        packet=fixture()
        for code in (A,B,"000905.SH"):
            packet["series"][code]=[[day,100+i] for i,day in enumerate(days)]
        del packet["series"][B][2]
        result=bc.publication_windows(packet,["2026-11-28","2026-12-12","2026-11-31",None,"2026-12-16"],"2026-12-13")
        self.assertEqual(set(result),{"2026-11-28","2026-12-12"})
        self.assertIsNone(result["2026-12-12"]["base"])
        record=result["2026-11-28"]
        self.assertEqual(record["base"],days[1])
        self.assertEqual(record["windows"]["1"]["through"],days[2])
        self.assertNotIn(B,record["windows"]["1"]["changes"])
        self.assertAlmostEqual(record["windows"]["5"]["changes"][B],4.9505)
        self.assertNotIn("20",record["windows"])

    def test_actual_trading_sessions_and_peak_before_trough(self):
        dates=["2026-12-04","2026-12-07","2026-12-08","2026-12-09","2026-12-10","2026-12-11"]
        series={A:[list(v) for v in zip(dates,[100,120,90,108,120,130])],
                B:[list(v) for v in zip(dates,[105,114,115,115,115,116])]}
        self.store.load.return_value=dict(schema_version=1,source="index_daily",series=series)
        q=bc.request(plain("上证指数和沪深300近5个交易日涨跌幅和最大回撤分别是多少？"),{},False)
        result=bc.compare(self.store,q)
        self.assertEqual(result["sessions"],5)
        self.assertEqual((result["from"],result["through"]),(dates[0],dates[-1]))
        self.assertEqual(result["indices"][0]["drawdown"],dict(peak=dates[1],trough=dates[2],pct=-25.0))
        self.assertEqual(result["indices"][1]["drawdown"],dict(pct=0.0))
        self.assertIn("最大回撤 -25.00%",bc.answer(result)[0])
        q2=bc.request(plain("最近五日上证指数最大回撤是多少"),{},False)
        self.assertTrue(q2["risk_only"])
        self.assertNotIn("+30.00%",bc.answer(bc.compare(self.store,q2))[0])
        series[B].pop(2)
        val=bc.compare(self.store,q)
        self.assertIsNone(val["indices"][1]["drawdown"])
        self.assertIn("缺日线",bc.answer(val)[0])
        series[B].pop()
        self.assertIsNone(bc.compare(self.store,q))
        series[A].pop(2)
        self.assertIn("缺日线，无法核实",bc.answer(bc.compare(self.store,q2))[0])

    def test_missing_full_session_no_invented_close_or_shifted_window(self):
        self.assertEqual(bc.known_gaps(["2026-09-30","2026-10-08"]),[])
        self.assertEqual(bc.known_gaps(["2026-12-04","2026-12-08"]),["2026-12-07"])
        days=["2026-12-04","2026-12-08","2026-12-09","2026-12-10","2026-12-11"]
        self.store.load.return_value["series"]={c:[[d,100+idx] for idx,d in enumerate(days)] for c in (A,B)}
        result=bc.compare(self.store,dict(codes=[A,B],sessions=5,drawdown=True))
        self.assertEqual(result["from"],days[0])
        self.assertIsNone(result["indices"][0]["drawdown"])
        self.assertAlmostEqual(result["indices"][1]["change_pct"],4)
        self.assertEqual(bc.peak_to_trough(dict(zip(days,[110,110,100,90,91])),days)["peak"],days[1])

    def test_fact_only_intent_dates_and_comparison_screen(self):
        req=bc.request(plain("对比当前所选指数区间涨跌幅和最大回撤。"),
                       {"page":"overview","comparison":SELECTION},False)
        self.assertEqual(req,dict(SELECTION,drawdown=True,risk_only=False))
        q=bc.request(plain("上证指数、深证成指和沪深300最近20天谁涨得多"),{},False)
        self.assertEqual(q,{"codes":[A,"399001.SZ",B],"sessions":20})
        self.assertEqual(bc.request("近5天中证500和科创50谁涨得多",{},False)["sessions"],5)
        for text in ("预测未来5天上证指数涨跌幅","上证指数近5天为什么下跌","上证指数和沪指近5日涨跌幅",
                     "上证指数今年最大回撤","沪深300近20日最大回撤能买吗","近10日沪深300近5日表现"):
            self.assertIsNone(bc.request(plain(text),{},False))

    def test_malformed_data_no_answer(self):
        for row in [["2026-12-11",10],["2026-12-12",0],["2026-12-12",float('nan')],["bad",1],["2026-12-14",88]]:
            data=fixture()
            data["series"][A].append(row)
            self.store.load.return_value=data
            self.assertIsNone(bc.compare(self.store,SELECTION))

    def test_factual_queries_only(self):
        for q in ("沪深300和上证指数近一年的涨跌幅分别是多少？","比较近1年沪深300和上证指数",
                  "请你对比一下沪深300与上证综指近1年表现"):
            self.assertEqual(bc.request(plain(q),{},False),{"months":12,"codes":[B,A]})
        for q in ("沪深300和上证指数近一年谁更值得买？","解释两只指数的差异",
                  "前五年沪深300和银行股","近3年沪深300和上证指数近10年表现",
                  "比较一下沪深300和上证指数","上证指数和上证指数近1年"):
            self.assertIsNone(bc.request(plain(q),{},False))

    def test_comparison_is_answered_without_model(self):
        for q in ("比较图中所选指数的区间涨跌幅。","帮我概括当前页面","上证指数和沪深300近1年涨跌幅"):
            events=[]
            chat({"question":q,"history":[],"page_context":parse_page({"page":"overview","comparison":SELECTION})},
                 None,lambda kind,**kwargs:events.append((kind,kwargs)),now=NOW,model=Mock(side_effect=AssertionError(q)),
                 snapshots=lambda _:self.store)
            self.assertEqual(events[-1][0],"answer")
            self.assertIn("15.00 个百分点",events[-1][1]["answer"])
            self.assertEqual(events[-1][1]["sources"][0]["date"],"2026-12-10")
