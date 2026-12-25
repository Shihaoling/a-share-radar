import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy"/"tencent-preview"))
from report_arithmetic import checked_result
from research_report_library import publish_detail


class RelativeReturns(unittest.TestCase):
    def test_display_repairs_direction_preserving_source_and_generation_time(self):
        result={"text":"报告称，通信板块涨16.92%，沪深300涨2.74%，并称跑输14.18个百分点；估值另计。",
                "basis":"source_abstract","generated_at":"2026-12-13T15:40:19+08:00"}
        copy=checked_result(result)
        self.assertIn("按所列涨跌幅计算，前者比沪深300高出14.18个百分点",copy["text"])
        self.assertIn("并称跑输",result["text"])
        self.assertTrue(copy["text"].endswith("；估值另计。"))
        self.assertEqual(copy["generated_at"],result["generated_at"])
        self.assertEqual(copy["arithmetic_checks"][0]["delta_pp"],14.18)
        self.assertEqual(copy,checked_result(copy))
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)
            report={"id":"b"*24,"source_abstract":"内部原始材料","title":"样本","date":"2026-12-08","sectors":[]}
            publish_detail(dest,report,result)
            data=json.loads((dest/"items"/("b"*24+".json")).read_bytes())
            self.assertEqual(data["summary"],copy)
            self.assertNotIn("内部原始材料",str(data))

    def test_negative_benchmark_and_strict_subjects(self):
        a={"text":"计算机行业跌4.21%，同期沪深300指数下跌了0.71%，跑赢沪深300约3.5个百分点。"}
        self.assertIn("前者比沪深300指数低3.5个百分点",checked_result(a)["text"])
        for text in ("行业跌4.21%，沪深300跌0.71%，跑输3.5个百分点。",
                     "行业跌4.21%，沪深300跌0.71%，跑赢上证指数3.5个百分点。",
                     "行业跌4.21%，沪深300跌0.71%，跑赢3.2个百分点。",
                     "行业跌4.21%，上月沪深300跌0.71%，跑赢3.5个百分点。",
                     "净利率跌4.21%，沪深300跌0.71%，跑赢3.5个百分点。"):
            sample={"text":text}
            self.assertIs(checked_result(sample),sample)
        self.assertIsNone(checked_result(None))
