import sys
from datetime import datetime,timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy"/"tencent-preview"))
import agency_news as gov
from research_assistant import chat,parse_request
from research_assistant_skills import Published

NOW=datetime.fromisoformat("2026-12-30T15:00:00+08:00")
DAY=NOW.date().isoformat()
def news(title):
    return dict(credibility="media",title=title,source="媒体",id="channel-news-"+"a"*24,published_at=NOW.isoformat())
O=dict(date=DAY,title="中国人民银行发布测试公告",url="https://www.pbc.gov.cn/test1",source="中国人民银行")

class AgencyFocus(unittest.TestCase):
    def test_dates_and_hosts(self):
        self.assertEqual(gov.release(O)["agencies"],[gov.PBC])
        for url in ("https://www.pbc.gov.cn.example.org/test","https://pbc.gov.cn@www.gov.cn",
                    "https://evil.pbc.gov.cn/x","https://www.sasac.gov.cn/whatever",
                    "https://local.gov.cn/x","data:text/plain,test"):
            self.assertFalse(gov.release(dict(O,url=url)),url)
        joint=gov.release(dict(O,url="https://www.gov.cn/1",source="财政部 中国人民银行 金融监管总局"))
        self.assertEqual(set(joint["agencies"]),{gov.PBC,gov.NFRA})
        self.assertFalse(gov.release(dict(O,url="https://www.gov.cn/1",source="上海市国资委")))
        self.assertEqual(gov.project([dict(O,date="2026-12-31"),dict(O,date="2026-12-27")],[],NOW),[])

    def test_office_lists(self):
        data=[dict(docSubtitle="金融监管总局公布测试规定",docId=12344,publishDate=DAY+" 12:00:00"),
              dict(docSubtitle="忽略另一条",docId="../",publishDate=DAY)]
        rows=list(gov.nfra_rows(json.dumps(dict(rptCode=200,data=dict(rows=data))),"915"))
        self.assertEqual(len(rows),1)
        self.assertIn("docId=12344&itemId=915",rows[0]["url"])
        html='<li><a title="中央企业负责人会议" href="../../n2588025/n2643314/c12345/content.html">...</a><span>[2026-12-30]</span></li>'
        self.assertEqual(next(gov.sasac_rows(html))["title"],"中央企业负责人会议")
        r=next(gov.sasac_rows(html))
        phrase="开展年度重点项目专题调研"
        title="中央企业 "+phrase+" 完成任务"
        self.assertEqual(gov.release(dict(r,title=title+phrase))["title"],title)
        self.assertEqual(list(gov.sasac_rows(html.replace("../../","//invalid.example/"))),[])
        pb='<td><a istitle="true" title="公开市场业务交易公告" href="/d">...</a><span class="hui12">2026-12-30</span></td>'
        self.assertEqual(next(gov.pbc_rows(pb,gov.OMO))["title"],"公开市场业务交易公告")

    def test_reports_and_loose_mentions(self):
        for title in ("美国证监会发布公告","香港证监会公布新规则","阿联酋央行表示经济将增长","上海市国资委召开会议",
                      "央行上海分行发布通知","传闻央行降准","市场人士预计央行将降息","某公司获证监会批准"):
            self.assertFalse(gov.media(news(title),NOW),title)
        for title in ("央行公告，今日开展公开市场操作","证监会发布新规","国务院国资委举行发布会","金融监管总局：支持小微企业"):
            self.assertEqual(gov.media(news(title),NOW)["kind"],"report")
        r=news("央行发布测试公告")
        for bad in (dict(r,credibility="rumor"),dict(r,id="x"),dict(r,published_at=(NOW+timedelta(minutes=1)).isoformat()),
                    dict(r,llm_analysis=dict(fact_status="rumor"))):
            self.assertFalse(gov.media(bad,NOW))
        rows=gov.project([O,O],[r,r],NOW)
        self.assertEqual([t["kind"] for t in rows],["original"])
        self.assertFalse(gov.project([],[dict(r,credibility="rumor"),r],NOW))

    def test_focus_has_links_and_fair_coverage(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"relay"
            path.mkdir()
            items=[dict(O,title="中国人民银行发布公告"+str(i),url=O["url"]+str(i)) for i in range(9)]
            items+=[dict(O,title="测试动态"+name,source=name,date="2026-12-29",url="https://www."+host+"/n2588025/n2643314/c1234/content.html")
                    for name,host in zip(gov.AGENCIES[:3],("sasac.gov.cn","nfra.gov.cn","csrc.gov.cn"))]
            (path/"agency-library.json").write_text(json.dumps({"items":items}))
            store=Published(NOW,Path(tmp),Path(tmp))
            def ask(q):
                packet=parse_request(json.dumps({"question":q,"page_context":{"page":"overview"}}).encode())
                events=[]
                chat(packet,"stub",lambda kind,**d:events.append((kind,d)),now=NOW,snapshots=lambda _:store,
                     model=lambda *a,**kw:self.fail("no model for a release list"))
                return events[-1][1]
            prior=ask("四个部门最近有哪些新消息？")
            self.assertEqual(len(prior["items"]),5)
            for a in gov.SHORT.values():
                self.assertIn(a,prior["answer"])
            self.assertTrue(all(c["ref_href"].startswith("https://www.") for c in prior["items"]))
            self.assertEqual(len(ask("金融监管总局最新消息")["items"]),1)
            self.assertIn("暂未查到",ask("今天证监会有什么消息")["answer"])
            self.assertFalse(gov.bulletin(store,"央行的降准对房地产的影响是什么"))
            self.assertFalse(gov.bulletin(store,"欧洲央行最近有什么政策"))
            self.assertTrue(store.policy(["金融监管总局"],None).facts["publications"])
            self.assertEqual(len(store.policy([],None).facts["publications"]),12)
