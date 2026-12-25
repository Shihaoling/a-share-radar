"""Cross-check the provenance of short answers using only published evidence."""
import json
from pathlib import Path
import re
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if sys.platform=="win32":
    raise unittest.SkipTest("The assistant runs with POSIX sockets")

with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"),*sys.path]):
    import research_briefs as briefs
    import research_assistant_skills as skills


def _observations(text, pattern):
    """Show bounded public context only for the measured statements."""
    text=" ".join((text or "").split())
    spans=[]
    for hit in re.finditer(pattern,text):
        start=max(0,hit.start()-26)
        end=min(len(text),hit.end()+24)
        if spans and start<=spans[-1][1] and end-spans[-1][0]<=136:
            spans[-1][1]=end
        else:
            spans.append([start,end])
    return [excerpt for begin,end in spans[:10] if (excerpt:=briefs._public(text[begin:end],136))]


def _published_sources(store, term):
    """Reconstruct the compact evidence, without chat, user data or a model."""
    question=f"结合研报和公告分析{term}最近变化"
    documents=store.reports([term],None,{"page":"overview"},question)
    filings=store.announcements([term],None)
    rows=[]
    pattern=r"\d+[.]\d+[%％]|AI需求|国产替代|拐点|增速|估值|净利润|不良率|拨备|20\d\d\s*年\s*\d{1,2}\s*月"
    for part in briefs.parts("reports",documents,term,store=store):
        report=part.facts.get("report") or {}
        excerpts=part.facts.get("original_pdf_excerpts") or [{}]
        rows.append(dict(ref=len(rows)+1,id=report.get("id"),page=part.facts.get("matched_page"),
                         scope=part.facts.get("source_scope"),chars=len(json.dumps(part.facts,ensure_ascii=False)),
                         broker=briefs._public(report.get("broker"),25),date=report.get("date"),
                         title=briefs._public(report.get("title"),110),
                         observations=_observations(excerpts[0].get("text"),pattern)))
    pattern=r"\d+[.]\d+[%％]|拟购买|拟收购|配套资金|自查|核查|已完成|尚需|尚未"
    for part in briefs.parts("announcements",filings,term,store=store):
        for row in briefs.disclosure_facts(part.facts).get("titles",[]):
            ident=row.get("id","")
            if not re.fullmatch(r"[a-f0-9]{16}",ident):
                continue
            item={key:briefs._public(row.get(key),260) for key in
                  ("name","title","date","summary","summary_basis","evidence","original_phrase","source_scope")}
            original=(store.announcements([],None,visible=[ident]).facts.get("titles") or [{}])[0]
            body=original.get("original_excerpt") if original.get("id")==ident else ""
            rows.append(dict(ref=len(rows)+1,id=ident,fields=item,chars=len(json.dumps(row,ensure_ascii=False)),
                             writer_observations=_observations(row.get("original_excerpt"),pattern),
                             sentences=[(len(s),s.endswith("。"),bool(briefs._public(s,900))) for s in
                                        re.split(r"(?<=[。！？])"," ".join((body or "").split()))[:5]],
                             body_length=len(body or ""),observations=_observations(body,pattern)))
    return rows


class FilingScope(unittest.TestCase):
    def setUp(self):
        self.title="关于样本半导体材料股份公司重大事项的核查意见"
        self.record=dict(name="样本材料",code="600011.SH",date="2026-12-18",id="aa"*8,title=self.title)
        self.anchor="就交易各方提交的文件进行了核查"
        self.row=dict(self.record,summary_basis="original",evidence=self.anchor,
                      summary="已完成收购67.30%和12.40%的股权，未来盈利大幅增长。")
        self.store=SimpleNamespace(out=None,state=None,load=lambda *_:{"announcements":[self.record]})

    def select(self, body):
        raw=skills.Evidence("公告","/#news-announcements","2026-12-18",1,{"titles":[self.row]})
        with patch.object(briefs,"published_excerpt",return_value=body):
            part=briefs.parts("announcements",raw,"半导体",store=self.store)[0]
        return part.label,briefs.disclosure_facts(part.facts)["titles"][0]

    def test_only_verified_text_supports_amounts_and_the_advisor_check(self):
        terms="样本公司拟收购甲公司67.30%股权，另拟收购乙公司12.40%股权，尚需股东会批准。"
        body="1 "+self.title.replace("半导体","半 导体")+" "+terms+"依据相关法律，财务顾问"+self.anchor+"，"+"其他内容，"*75+"情况如上。"
        label,item=self.select(body)
        self.assertIn("公告原文节选",label)
        self.assertEqual(item["original_excerpt"],terms)
        self.assertEqual(item["original_phrase"],self.anchor)
        self.assertIn(terms,briefs.disclosure_card(item))
        self.assertNotIn("summary",item)
        self.assertNotIn("evidence",item)
        self.assertNotIn("未来盈利",str(item))
        self.assertNotIn("original_excerpt",self.row)

    def test_missing_or_unrelated_quotation_removes_the_entire_generated_summary(self):
        for body in ("","交易尚未完成。","拟收购67.30%和12.40%的股权。"+self.anchor.replace("文件","资料")+"。"):
            with self.subTest(body=body):
                label,item=self.select(body)
                self.assertIn("公告标题",label)
                self.assertNotIn("12.40",str(item))
                self.assertNotIn("盈利",str(item))
                self.assertEqual(briefs.disclosure_card(item),"")

    def test_unverified_terms_in_the_previous_sentence_cannot_leak(self):
        body="甲公司拟收购67.30%股权。独立顾问"+self.anchor+"。"
        _,item=self.select(body)
        self.assertNotIn("67.30",str(item))
        self.assertNotIn("12.40",str(item))
        self.assertEqual(item["original_excerpt"],"独立顾问"+self.anchor+"。")
        _,item=self.select("甲方联系电话13800000000，拟收购67.30%和12.40%股权。"+self.anchor+"。")
        self.assertNotIn("13800000000",str(item))
        self.assertNotIn("67.30",str(item))

    def test_negative_clause_cannot_be_promoted_to_an_affirmative_phrase(self):
        self.row["evidence"]="完成交易各方交割登记"
        for prefix in ("尚未","计划","未能","拟"):
            with self.subTest(prefix=prefix):
                label,item=self.select("本次尚有条件，公司"+prefix+self.row["evidence"]+"，"+"其他条款"*80+"。")
                self.assertIn("公告标题",label)
                self.assertNotIn("original_phrase",item)
        label,item=self.select("顾问"+self.row["evidence"]+"。但尚需"+"办理后续手续"*60+"。")
        self.assertIn("公告标题",label)
        self.assertNotIn("original_phrase",item)

    def test_an_unchecked_summary_is_not_itself_a_topic_match(self):
        row={**self.row,"title":"基金投资业务说明","summary":"半导体业务增长。"}
        raw=skills.Evidence("公告","/#news",row["date"],1,{"titles":[row]})
        self.assertFalse(briefs.parts("announcements",raw,"半导体",store=self.store)[0].count)

    def test_secondary_banking_relationships_do_not_become_bank_issuer_disclosures(self):
        titles=[
            ("其他公司","使用自有资金购买银行理财产品的公告"),
            ("其他公司","关于在关联银行开展存贷款及理财业务的公告"),
            ("乙公司","关于向银行申请授信的更正公告"),
            ("甲银行","甲银行董事会决议公告"),
            ("乙银行","乙银行购买银行理财产品的公告"),
            ("A公司","关于在半导体开展合作研发的公告"),
        ]
        rows=[dict(id=str(i),name=name,title=title,date="2026-12-18") for i,(name,title) in enumerate(titles)]
        raw=skills.Evidence("公告","/#news-announcements","2026-12-18",len(rows),{"titles":rows})
        for term,wanted in (("银行",["甲银行","乙银行"]),("半导体",["A公司"])):
            picked=briefs.parts("announcements",raw,term)
            self.assertEqual([r.facts["titles"][0]["name"] for r in picked],wanted)

    def test_repeated_title_is_not_an_upgrade_to_an_existing_reading(self):
        rich={**self.record,"original_excerpt":"披露了拟交易事项。","original_phrase":self.anchor}
        previous=[dict(skill="announcements",ref=1,count=1,titles=[rich])]
        def reading(row):
            return skills.Evidence("公告","/#news",row["date"],1,{"titles":[row]})
        later=reading({**rich,"original_excerpt":"另有新的交易进展。"})
        self.assertEqual(briefs.new_readings("announcements",
                         [reading(self.record),reading(rich),reading(self.row),later],previous),[later])


class CitationScope(unittest.TestCase):
    def setUp(self):
        def paper(ref,page,broker,text,indirect=True):
            return dict(ref=ref,skill="reports",count=1,query_terms=["半导体"],matched_page=page,
                        report=dict(id="aa"*12 if ref<3 else "bb"*12,broker=broker,title="电子行业年报",
                                    date="2026-12-18"),source_scope="正文提及" if indirect else "",
                        original_pdf_excerpts=[dict(page=page,text=text)])
        def notice(ref,name,title,body=""):
            return dict(ref=ref,skill="announcements",count=1,query_terms=["半导体"],
                        titles=[dict(id=str(ref)*16,date="2026-12-18",name=name,title=title,
                                     source_scope="公告原文节选" if body else "公告标题",original_excerpt=body)])
        self.rows=[
            paper(1,1,"样本证券","电子行业整体估值回落。半导体行业受益于设备更新。"),
            paper(2,13,"样本证券","截至2026年6月，半导体设备销售和进口的12个月滚动同比增速分别为8.96%和1.53%。"),
            paper(3,7,"乙方证券","半导体设备估值上升，本季度营收同比增长4.30%。",False),
            notice(4,"甲材料","甲材料关于业务事项的核查意见","公司拟收购标的71.89%股权。独立顾问进行了核查。"),
            notice(5,"乙材料","乙材料关于拟收购资产的通知"),
        ]

    def issues(self,value,subject="半导体"):
        return briefs.citation_issues(value,self.rows,[],len(self.rows),subject=subject)

    def test_heading_is_added_only_to_a_grounded_and_compatible_draft(self):
        generic="近期半数样本发布公告。[4]"
        focused=briefs.with_subject(generic,"半导体",self.rows)
        self.assertEqual(focused,"半导体\n"+generic)
        self.assertEqual(briefs.with_subject(focused,"半导体",self.rows),focused)
        self.assertEqual(briefs.with_subject(generic,"半导体",[]),generic)
        for other in ("银行板块近期出现变化。[1]","证券行业整体表现较好。[2]"):
            self.assertEqual(briefs.with_subject(other,"半导体",self.rows),other)
            self.assertTrue(self.issues(other))
        for row in self.rows:
            row["query_terms"]=["中证50"]
        sibling="中证500的近期变化。[1]"
        self.assertEqual(briefs.with_subject(sibling,"中证50",self.rows),sibling)
        self.assertTrue(self.issues(sibling,subject="中证50"))

    def test_same_report_can_include_multiple_industry_scopes_and_dates(self):
        good=("半导体设备需求出现分化。样本证券12月18日研报第13页显示，截至2026年6月，"
              "设备销售和进口的滚动12个月同比增速分别为8.96%和1.53%[2]。"
              "甲材料12月18日披露的核查意见显示拟收购71.89%股权，不能据此认为已交割[4]。")
        self.assertFalse(self.issues(good))
        self.assertFalse(self.issues("半导体设备估值上升，营收同比增长4.3%[3]。"))
        self.assertFalse(self.issues("半导体分化。甲材料尚未交割，独立顾问已核查[4]。"))
        for wrong in (good.replace("滚动12个月","滚动"),good.replace("8.96%","8.95%"),
                      good.replace("8.96%","8.96个百分点"),good.replace("12月18日研报","12月17日研报"),
                      good.replace("样本证券","乙方证券"),good.replace("第13页","第7页"),
                      good.replace("甲材料","乙材料"),good.replace("披露的核查意见显示",""),
                      "半导体估值明显下降[1]。","半导体季度营收上升4.30%[2]。"):
            with self.subTest(wrong=wrong):
                self.assertTrue(self.issues(wrong))

    def test_source_scope_and_status_require_the_correct_disclosure(self):
        self.assertFalse(self.issues("半导体。乙材料披露拟收购资产的通知，目前仅核对标题[5]。"))
        self.assertFalse(self.issues("半导体。甲材料拟收购71.89%股权，核查不代表交割完成[4]。"))
        for wrong in ("乙材料拟收购71.89%的股权[5]。","乙材料披露事项，无正文[5]。",
                      "乙材料的公告正文指出该事项需要进一步审议[5]。","甲材料已收购71.89%股权[4]。",
                      "甲材料已完成交割[4]。","甲材料已获批[4]。","乙材料的已发布摘要显示需进一步审议[5]。",
                      "甲材料12月18日拟收购71.89%股权[4]。","甲材料已发布摘要所示进度[4]。"):
            with self.subTest(wrong=wrong):
                self.assertTrue(self.issues("半导体。"+wrong))

    def test_mixed_references_do_not_attribute_one_issuer_to_another(self):
        for text in ("乙材料拟收购71.89%股权[4][5]。","甲材料已完成交易[3][4]。",
                     "甲材料披露拟收购事项[4]。比例为90.23%。","甲材料披露拟收购事项[4]。转让已经完成。",
                     "甲材料12月19日披露拟收购71.89%股权[4]。"):
            with self.subTest(text=text):
                self.assertTrue(self.issues("半导体。"+text))
        self.assertFalse(self.issues("半导体。甲材料12月18日披露拟收购71.89%股权[4]。尚不能确认交易已完成。"))

    def test_percentage_sign_and_topic_must_remain_attached_to_the_page(self):
        self.rows[0]["original_pdf_excerpts"][0]["text"]="电子整体上涨4.96%。半导体利润同比下降1.92%。"
        for text in ("半导体利润同比上涨1.92%[1]。","半导体上涨4.96%[1]。","半导体利润同比下降1.92个百分点[1]。"):
            self.assertTrue(self.issues(text))
        self.assertFalse(self.issues("半导体利润同比-1.92%[1]。"))
        self.assertFalse(self.issues("半导体利润同比下降1.92%[1]。"))

    def test_report_abstract_and_title_cannot_turn_into_pdf_proof(self):
        head=dict(id="c1"*12,date="2026-12-18",title="半导体设备近况")
        for summary,scope in (("半导体设备增长3%。","研报摘要"),(None,"研报标题")):
            raw=skills.Evidence("研报","/#reports",head["date"],1,
                                {"matched_reports":[{"report":head,"published_summary":summary}]})
            part=briefs.parts("reports",raw,"半导体")[0]
            self.assertEqual(part.facts["source_scope"],scope)
            self.rows[0]=dict(part.facts,ref=1,skill="reports",count=1,query_terms=["半导体"])
            self.assertTrue(self.issues("半导体研报原文指出设备增长3%[1]。"))
            self.assertTrue(self.issues("半导体研报第3页显示设备增长3%[1]。"))
            if summary:
                self.assertFalse(self.issues("半导体设备增长3%，以上来自研报摘要[1]。"))
            else:
                self.assertTrue(self.issues("半导体设备增长3%[1]。"))


if __name__=="__main__" and sys.argv[1:]==["--audit-public"]:
    with patch.object(skills,"research_record",return_value={}), \
         patch.object(socket.socket,"connect",side_effect=AssertionError("offline replay")):
        store=skills.Published(skills.shanghai_now())
        print(json.dumps({term:_published_sources(store,term) for term in ("半导体","银行")},ensure_ascii=False,indent=1))
elif __name__=="__main__":
    unittest.main()
