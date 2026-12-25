import json
from datetime import date, datetime
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[1]/'deploy/tencent-preview'), *sys.path]):
    import policy_watch as policy
    import cloud_news


class PolicyDeskTests(unittest.TestCase):
    def test_policy_focus_prioritizes_multiple_topics_and_keeps_publication_dates(self):
        from market_compass import brief_signals
        from market_signal_disclosures import policy_signal
        start, through = date(2026,12,7), date(2026,12,12)
        def item(label,day,topic,stage="文件发布"):
            return dict(title=label,date="2026-12-"+day,topic=topic,stage=stage,source="示例机关",
                        url="https://www.gov.cn/a/"+day+".html")
        docs=[
            item("区域综合实验区税收通知","12","财政与需求"),
            item("关于出口管理的通知","11","产业与贸易"),
            item("养老保险基金办法（征求意见稿）","10","长期资金"),
            item("座谈会","09","财政与需求","机构动态"),
            item("未来通知","13","货币与信贷"),
            {**item("不可信的通知","09","货币与信贷"),"url":"https://www.gov.cn.example.org/"},
            item("旧通知","06","货币与信贷"),
        ]
        result=policy_signal({"items":[*docs,docs[0]]},start,through)
        self.assertEqual(result["date"],"2026-12-10")
        self.assertEqual(result["window_start"],"2026-12-07")
        self.assertEqual([d["date"] for d in result["documents"]],["2026-12-10","2026-12-11","2026-12-12"])
        self.assertTrue(result["documents"][0]["draft"])
        self.assertEqual(result["documents"][0]["stage"],"征求意见")
        self.assertTrue(result["documents"][2]["regional"])
        chosen=brief_signals([result],"2026-12-11")
        self.assertEqual(len(chosen[0]["documents"]),2)
        self.assertNotIn("href",json.dumps(chosen))
        self.assertEqual(brief_signals([result],"2026-12-09"),[])
        self.assertIsNone(policy_signal({"items":docs[3:]},start,through)["date"])

    def test_policy_checks_correct_financial_bills_and_validate_government_origin(self):
        from policy_documents import government_link
        row = policy.make_item("票据市场基础设施建设座谈会","2026-12-12",
                               "https://www.pbc.gov.cn/sample","中国人民银行")
        self.assertEqual((row["stage"],row["topic"]),("机构动态","货币与信贷"))
        for link in ["https://www.gov.cn.example.org/", "https://other@a.gov.cn/",
                     "file:///www.gov.cn/", "https://a.gov.cn:8443/", "https://a.gov.cn\\sample",
                     "https://[", "https://www.gov.cn/ bad", None]:
            self.assertIsNone(government_link(link))
        self.assertTrue(government_link("https://www.mofcom.gov.cn/zwgk/"))

    def test_file_and_commentary_are_distinct(self):
        url = 'https://www.pbc.gov.cn/example'
        row = policy.make_item('央行就《存款管理办法（征求意见稿）》答记者问','2026-11-27',url,'央行')
        self.assertEqual((row['stage'],row['topic']),('政策解读','货币与信贷'))
        draft = policy.make_item('《存款管理办法》<br/>公开征求意见','2026-11-27',url,'央行')
        self.assertNotIn('<br',draft['title'])
        self.assertEqual(draft['stage'],'征求意见')
        self.assertIsNone(policy.make_item('财政部通知','2026-13-01',url,'财政部'))
        self.assertIsNone(policy.make_item('财政部通知','2026-11-01','https://example.com/x','财政部'))
        self.assertIsNone(policy.make_item('工作人员任免','2026-11-01',url,'央行'))

    def test_ndrc_uses_release_date_from_list_and_skips_nested_commentary(self):
        sample = '<ul class="u-list"><li><a href="./main">电力市场交易通知</a><ul><li><a href="explain">相关解读</a></li></ul><span>2026/12/01</span></li></ul>'
        with patch.object(policy,'get_text',return_value=sample):
            rows=policy.ndrc_rows()
        self.assertEqual([(r['date'],r['stage']) for r in rows], [('2026-12-01','文件发布')])
        self.assertEqual([doc['title'] for doc in rows[0]['related']], ['相关解读'])

    def test_extract_dates_from_body_only_and_link_one_exact_subject(self):
        from policy_documents import stated_dates, verified_milestone
        draft=policy.make_item('《上市公司回购管理办法（征求意见稿）》公开征求意见',
                               '2026-01-08','https://www.gov.cn/draft','证监会')
        final=policy.make_item('《上市公司回购管理办法》发布通知','2026-03-10','https://www.csrc.gov.cn/doc','证监会')
        other=dict(final,title='《上市公司回购管理办法实施细则》通知',url='https://www.gov.cn/other')
        rows=[draft,final,other]
        samples=["意见反馈截止日期为 2026 年 2 月 10 日。本办法自2026年3月1日起生效。",
                 "本办法自2026年4月1日起施行。", "本细则自2026年2月31日起实施。"]
        with patch.object(policy,"get_text",side_effect=['<div id="zoom"><p>'+t+'</p></div>' for t in samples]) as get:
            policy.annotate_documents(rows,{})
            self.assertEqual(get.call_count,3)
        self.assertEqual(verified_milestone(draft)["kind"],"反馈截止")
        self.assertEqual(verified_milestone(draft)["date"],"2026-02-10")
        self.assertEqual(verified_milestone(final)["date"],"2026-04-01")
        self.assertEqual([r["title"] for r in final["same_title"]],[draft["title"]])
        self.assertNotIn("same_title",other)
        self.assertNotIn("milestones",other)
        self.assertFalse(stated_dates(draft,[samples[1]]))
        self.assertFalse(stated_dates(final,[samples[1],"本办法自2026年5月2日起施行。"]))
        self.assertFalse(stated_dates(dict(final,stage="政策解读"),[samples[1]]))
        self.assertFalse(verified_milestone(dict(final,milestones=[dict(final["milestones"][0],date="2026-04-02")])))
        with patch.object(policy,"get_text") as get:
            repeated=[{k:v for k,v in r.items() if k not in ("milestones","body_checked")} for r in rows]
            policy.annotate_documents(repeated,{"items":rows})
            get.assert_not_called()
            self.assertEqual(rows,repeated)

    def test_malformed_benchmarks_do_not_block_policy_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            output=Path(tmp)/"history.json"
            for text in ("null","{}","[", "true"):
                output.write_text(text)
                packet={"items":[{"date":"2026-01-01","stage":"文件发布"}]}
                policy.add_market_context(packet, output, "2026-04-11")
                self.assertEqual(packet["after_publication"],{})

    def test_official_digest_never_assumes_the_hour_of_a_date_only_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            output=root/'quote-output/policy-watch.json'
            output.parent.mkdir()
            days=['2026-11-27','2026-11-28','2026-11-30','2026-12-01']
            output.write_text(json.dumps({'items':[{'date':day,'url':'https://www.gov.cn/p','title':day} for day in days]}))
            with patch.object(cloud_news,'STATE',root):
                self.assertEqual([r['date'] for r in cloud_news.official_policy_context('2026-11-30')],days[1:3])
