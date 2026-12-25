"""A local, private index of synthetic PDFs, with no request to a model or publisher."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import report_text_search as search


class BodySearchTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "research-reports"
        self.site = self.root / "site"
        self.records = []
        self.ledger = {}
        self.now = datetime.fromisoformat("2026-12-12T22:10:00+08:00")
        self.today = self.now.date().isoformat()

    def write(self, path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False))

    def insert(self, n, *texts, day="2026-12-10", title=None):
        ident, url = f"{n:024x}", f"https://pdf.dfcfw.com/pdf/source{n}.pdf"
        record = (ident, day, url)
        if record not in self.records:
            self.records.append(record)
        report = {"id": ident, "url": url, "date": day, "title": title or f"产业周报 {n}",
                  "broker": "某证券", "code": "", "company": "", "sectors": ["通信"]}
        self.write(self.site / "reports" / "items" / (ident + ".json"),
                   {"source": "primary_research_reports", "report": report, "summary": {"text": "一段不相关摘要。"}})
        pages = [{"page": i, "text": text} for i, text in enumerate(texts, 1)]
        file = self.private / "evidence" / (ident + ".json")
        self.write(file, {"id": ident, "url": url, "pages": pages, "total_pages": len(pages)})
        self.ledger[ident] = {"key": sha256(url.encode()).hexdigest(), "version": search._stamp(file),
                              "indexed": len(pages)}
        return report, pages

    def build(self):
        return search.build(self.private, self.records, self.ledger)

    def hits(self, word, day=None):
        matches, _ = search.candidates(self.private, [word], self.today, day)
        return [r[0][0] for r in matches]

    def test_two_characters_boundaries_spacing_and_dates(self):
        r, pages = self.insert(1, "目录 算力......3", "硅  光互连 的基础。", "新建算 力中心，ＣＰＯ 正常。")
        self.insert(2, "算力发展", day="2026-12-11")
        self.insert(3, "算力发展", day="2026-12-13")
        self.insert(4, "目录 算力......3", "免责声明 算力", "这是一个算", "力中心。")
        self.assertEqual(self.build()["updated"], 4)
        self.assertEqual((self.private / search.INDEX).stat().st_mode & 0o077, 0)
        self.assertEqual(self.hits("算力"), [f"{2:024x}", r["id"]])
        self.assertEqual(self.hits("算力", "2026-12-10"), [r["id"]])
        self.assertEqual(self.hits("硅光互连"), [r["id"]])
        matches, size = search.candidates(self.private, ["cpo"], self.today)
        self.assertEqual(size, 3)
        (ident, day, stamp), terms = matches[0]
        result = search.verify(self.private, r, stamp, pages, terms)
        self.assertEqual(result[0]["page"], 3)
        self.assertIn("CPO", result[0]["text"])
        self.assertEqual(search.verify(self.private, {**r, "url": "different"}, stamp, pages, terms), [])
        self.assertEqual(search.verify(self.private, r, stamp, [{"page": 1, "text": "acpof"}], terms), [])

    def test_replaced_removed_and_corrupt_evidence(self):
        report, pages = self.insert(1, "硅光互连与算力")
        self.build()
        self.assertEqual(self.build()["updated"], 0)
        matches, _ = search.candidates(self.private, ["硅光互连"], self.today)
        (_, _, stamp), terms = matches[0]
        self.insert(1, "换版后仅提及储存设备和内存")
        self.assertEqual(search.verify(self.private, report, stamp, pages, terms), [])
        self.assertEqual(self.build()["updated"], 1)
        self.assertFalse(self.hits("硅光互连"))
        self.assertTrue(self.hits("储存设备"))
        self.records.clear()
        self.assertEqual(self.build()["removed"], 1)
        self.assertFalse(self.hits("储存设备"))
        (self.private / search.INDEX).write_bytes(b"damaged file")
        self.assertEqual(search.candidates(self.private, ["算力"], self.today), ([], None))

    def test_timeout_resume_and_question_scope(self):
        self.insert(1, "算力")
        self.assertEqual(search.build(self.private, self.records, self.ledger, seconds=0)["ready"], 0)
        self.assertEqual(self.build()["ready"], 1)
        for text, word in (("哪些研报正文提到“算力”？", "算力"), ("搜索研报原文：CPO", "CPO"),
                           ("最近有哪些研报提到了硅光互连？", "硅光互连")):
            self.assertEqual(search.library_question(text), word)
        for text in ("这篇研报第2页讲了什么", "哪些研报提到算力并说明原因？", "哪些研报提到行业？",
                     "本周哪些研报提到算力", "搜索研报正文：600519.SH", "搜索研报正文：../xxx",
                     '哪些研报提到“AI" OR "算力”？', "搜索研报正文：风险"):
            self.assertIsNone(search.library_question(text), text)

    def catalog(self):
        from research_assistant_skills import Published
        items = [json.loads((self.site/"reports"/"items"/(ident+".json")).read_bytes())["report"]
                 for ident, _, _ in self.records]
        self.write(self.site / "reports" / "index.json", {"count": len(items), "page_count": 1})
        self.write(self.site / "reports" / "pages" / "1.json", {"reports": items})
        return Published(self.now, self.root, self.site)

    def ask(self, text, page="reports"):
        from research_assistant import chat, parse_request
        context = {"page": page}
        if page == "reports":
            context["visible_reports"] = []
        packet = parse_request(json.dumps({"question": text, "page_context": context}))
        def never(*args, **kwargs):
            self.fail("a phrase lookup should not require any model or recommendation")
        emitted = []
        chat(packet, "", lambda kind, **data: emitted.append((kind, data)),
             now=self.now, model=never, snapshots=lambda _: self.catalog())
        self.assertEqual(emitted[-1][0], "answer")
        return emitted[-1][1]

    def test_direct_answer_does_not_use_title_or_real_model_and_returns_page_links(self):
        report, pages = self.insert(1, "目录 硅光互连......1", "这是正文", "新一代硅光互连设备。")
        self.insert(2, "正文中没有关键词。", title="硅光互连")
        self.insert(3, "包含硅光互连", day="2026-12-13")
        self.insert(4, "硅光互连正文较早。", day="2026-12-09")
        self.build()
        for context in ("overview", "reports", "sectors"):
            result = self.ask("哪些研报正文提到“硅光互连”？", context)
            self.assertEqual(len(result["sources"]), 2)
            self.assertEqual(result["sources"][0]["href"], "/reports/?id="+report["id"]+"&page=3")
            self.assertEqual(result["items"][0]["href"], result["sources"][0]["href"])
            self.assertIn("第 3 页 [1]", result["answer"])
            self.assertNotIn("不相关摘要", json.dumps(result, ensure_ascii=False))
            self.assertNotIn("新一代", json.dumps(result, ensure_ascii=False))
            self.assertNotIn("产业周报 3", result["answer"])
        miss = self.ask("哪些研报正文提到“光伏电池”？")
        self.assertFalse(miss["items"])
        self.assertIn("暂未核实", miss["answer"])
        (self.private / search.INDEX).unlink()
        self.assertIn("暂不可用", self.ask("搜研报正文：算力")["answer"])

    def test_generic_skill_and_current_page_and_explicit_id_remain_distinct(self):
        report, _ = self.insert(1, "普通内容。", "行业光模块产能增长。")
        explicit, _ = self.insert(2, "另一篇。", "另一篇第二页。", title="光模块行业")
        self.build()
        store = self.catalog()
        result = store.reports(["光模块"], None, {"page": "reports"}, "比较光模块厂商的产能")
        matched = result.facts["matched_reports"]
        self.assertEqual(matched[0]["report"]["id"], explicit["id"])
        self.assertEqual(matched[1]["original_pdf_excerpts"][0]["page"], 2)
        self.assertEqual(matched[1]["matched_terms"], ["光模块"])
        self.assertEqual(matched[1]["matched_page"], 2)
        self.assertFalse(store.reports(["光模块"], "2026-12-09").count)
        self.assertFalse(store.reports([], None, {"page":"reports","visible_reports":[]}).count)
        current = store.reports([], None, {"page":"report-reader", "report_id":report["id"], "report_page":1}, "本页有光模块吗？")
        self.assertEqual(current.facts["original_pdf_excerpts"], [{"page": 1, "text": "普通内容。"}])
        original = store.reports(["/reports/?id="+report["id"]+"&page=2"], None)
        self.assertEqual(original.facts["matched_reports"][0]["original_pdf_excerpts"][0]["page"], 2)
        self.assertIsNone(original.facts["matched_reports"][0]["published_summary"])
        original = store.reports(["/reports/?id="+report["id"]+"&page=99"], None)
        self.assertFalse(original.facts["matched_reports"][0]["original_pdf_excerpts"])
        self.assertFalse(original.facts["matched_reports"][0]["published_summary"])

    def test_stale_or_non_public_document_is_ineligible(self):
        report, _ = self.insert(1, "目录", "新一代交换机。")
        self.build()
        self.records.clear()
        self.assertFalse(self.ask("哪些研报提到交换机？")["sources"])
        self.insert(1, "更正稿仅包含其他技术。")
        self.assertFalse(self.ask("哪些研报提到交换机？")["sources"])
