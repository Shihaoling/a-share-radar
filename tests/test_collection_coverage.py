"""Tiny public progress view must not expose individual jobs or the administration feed."""
from datetime import date,datetime,timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now,previous_trading_day
import collection_coverage as coverage
from request_usage import write_snapshot
from research_assistant import parse_request,chat
from research_assistant_skills import Published

NOW=shanghai_now(datetime(2026,12,31,21,30))
DAY="2026-12-31"
STAMP="2026-12-31T21:00:00+08:00"


class PublicReceipts(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.cache=self.root/"relay/capital-flows/stock-history"
        self.site=self.root/"quote-output/capital-flows"
        self.dest=self.root/"request-usage"/coverage.NAME
        self.m=dict(trade_date=DAY,checked_at=STAMP,stock_codes_attempted=200,complete_stock_minutes=195,
                    last_run={"private_error":"do_not_show"})
        self.check=dict(trade_date=DAY,checked_at=STAMP,undated_stock_universe=False,
                        stock_full_session_suspensions=["000001.SZ"],daily=dict(stock=dict(expected=250,missing=[])))
        days=[date.fromisoformat(DAY)]
        for i in range(59):
            days.append(previous_trading_day(days[-1]))
        self.days=[x.isoformat() for x in reversed(days)]
        self.book=dict(target_session=DAY,history=[dict(date=d,
            a=dict(date=d,matched=250,reported=250,currency="CNY",main=dict(buy=10,sell=13,net=-3)),
            south=dict(date=d,closed=True) if d==self.days[0] else
                dict(date=d,currency="HKD",buy=15,sell=19,net=-4)) for d in self.days])
        self.progress=dict(goal=60,updated_at=STAMP,target_session=DAY,jobs={"private":"do_not_show"},
                          retry={self.days[0]:NOW.timestamp()+86400},
                          verified={d:dict(total=270,sha256="do_not_show") for d in self.days[-5:]})
        self.public=dict(target=DAY,count=3,published_sessions=self.days[-3:],id="do_not_show")
    def show(self):
        write_snapshot(self.root/"asset-research/stock-minute-recovery-report.json",self.m)
        write_snapshot(self.root/"asset-research/evening-gap-report.json",self.check)
        write_snapshot(self.site/"overview.json",self.book)
        write_snapshot(self.cache/"progress.json",self.progress)
        write_snapshot(self.cache/"public.json",self.public)
        coverage.publish(self.root,write_snapshot,NOW)
        return json.loads(self.dest.read_bytes())
    def test_separate_attempted_verified_and_published(self):
        data=self.show()
        m=data["minutes"]
        self.assertEqual((m["attempted"],m["eligible"],m["complete"],m["suspended"]),(200,249,195,1))
        h=data["history"]
        self.assertEqual((h["south"],h["domestic"],h["closed"]),(60,60,1))
        s=h["stocks"]
        self.assertEqual((s["verified"],s["published"],s["records"]),(5,3,1350))
        self.assertEqual(s["daily"][0],[None,250,True])
        self.assertEqual(s["daily"][-1],[270,250,False])
        self.assertEqual(s["sessions"][0],[self.days[0],"retry"])
        self.assertEqual(s["sessions"][-4],[self.days[-4],"verified"])
        self.assertEqual(s["sessions"][-1],[DAY,"published"])
        for secret in ("do_not_show","private_error","000001.SZ",str(int(NOW.timestamp()+86400)),"sha256"):
            self.assertNotIn(secret,self.dest.read_text())
    def test_complete_venue_is_not_a_complete_day(self):
        from unittest.mock import patch
        idx={"2026-12-29":dict(stocks=8,eligible=11),
             "2026-12-30":dict(stocks=10,eligible=11,venues=["SH","SZ"]),
             DAY:dict(stocks=11,eligible=11)}
        with patch("stock_minute_books.books",return_value=idx):
            rec=self.show()["minutes"]["archive"]
        self.assertEqual((rec["days"],rec["first"],rec["sh_sz_only"]),(1,DAY,1))
        answer=coverage.answer(Published(NOW,self.root,self.root/"site"),"股票历史分钟补采情况")[0]
        self.assertIn("1 天沪深已可回看",answer)
        self.assertIn("59 天未完整开放",answer)

    def test_minutes_pending_projection_omits_private_job_values(self):
        from unittest.mock import patch
        path=self.root/"asset-research/minute-books/catchup.json"
        row=dict(day="2026-12-23",eligible=5575,verified=146,reason="do_not_show",codes=["000001.SZ"])
        def save():
            write_snapshot(path,dict(version=1,checked_at=STAMP,in_progress=[row]))
            with patch("stock_minute_books.books",return_value={"2026-12-31":{}}):
                return self.show()["minutes"]["archive"]
        a=save()
        self.assertEqual(a["progress"],dict(day="2026-12-23",verified=146,eligible=5575,checked_at=STAMP))
        reply=coverage.answer(Published(NOW,self.root,self.root/"site"),"股票分钟行情补齐了吗？")
        self.assertIn("146 / 5,575",str(reply))
        for key in ("do_not_show","000001.SZ"):
            self.assertNotIn(key,self.dest.read_text())
        for change in ({"day":DAY},{"verified":5576},{"verified":True},{"day":"2027-01-02"}):
            old=row.copy()
            row.update(change)
            self.assertNotIn("progress",save())
            row.clear()
            row.update(old)

    def test_parallel_read_and_rechecks_have_separate_public_receipts(self):
        from unittest.mock import patch
        path=self.root/"asset-research/minute-books/catchup.json"
        old="2026-12-21"
        work="2026-12-18"
        draft=[dict(day=old,verified=5338,eligible=5575,unmatched_closes=237,
                    reason="reading",raw_codes=["920000.BJ"],retry="private_retry"),
               dict(day=work,verified=312,eligible=5578,reason="reading")]
        def read(rows):
            write_snapshot(path,dict(version=1,checked_at=STAMP,in_progress=rows))
            with patch("stock_minute_books.books",return_value={DAY:dict(stocks=5560,eligible=5560)}):
                return self.show()["minutes"]["archive"]
        a=read(draft)
        self.assertEqual(a["progress"]["day"],work)
        self.assertEqual(a["other_days"],[dict(day=old,verified=5338,eligible=5575,checked_at=STAMP,unmatched_closes=237)])
        for private in ["920000.BJ","private_retry","reading","raw_codes"]:
            self.assertNotIn(private,self.dest.read_text())
        for day,found in ((old,"北交所 237 只"),(work,"312 / 5,578")):
            self.assertIn(found,coverage.date_receipt(a,day,NOW))
        text=str(coverage.answer(Published(NOW,self.root,self.root/"site"),"股票分钟数据补齐了吗？"))
        for word in (work,old,"5,338 / 5,575","北交所 237 只","312 / 5,578"):
            self.assertIn(word,text)
        for n in (True,"237",238,-1):
            a=read([dict(draft[0],unmatched_closes=n),draft[1]])
            self.assertNotIn("unmatched_closes",str(a))
        a=read(draft+[dict(draft[0],verified=10)])
        self.assertEqual(len(a["other_days"]),1)
        a=read([dict(draft[1],day=DAY),draft[0]])
        self.assertEqual(a["progress"]["day"],old)
        self.assertNotIn("other_days",a)
        a=read(draft*2)
        self.assertNotIn("progress",a)
        self.assertNotIn("other_days",a)

    def test_real_transfer_activity_independent_of_poll_and_open_day(self):
        from unittest.mock import patch
        at=int(NOW.timestamp())
        path=self.root/"asset-research/minute-books/catchup.json"
        info=dict(version=1,checked_at=NOW.isoformat(),in_progress=[],private="secret",
                  batches=[[at-3601,24],[at-3300,10],[at-3291,1],[at-103,24],[at-1,2]])
        write_snapshot(path,info)
        with patch("stock_minute_books.books",return_value={DAY:{}}):
            result=self.show()["minutes"]["archive"]
        self.assertNotIn("progress",result)
        activity=result["activity"]
        self.assertEqual(activity["minutes"],[2640]+[0]*9+[6240,0])
        self.assertEqual(activity["last_at"],"2026-12-31T21:29:00+08:00")
        for value in ("batches","secret",str(at-1)):
            self.assertNotIn(value,self.dest.read_text())
        answer,refs,visual=coverage.answer(Published(NOW,self.root,self.root/"site"),"收盘后还在持续补采吗")
        chart=visual["charts"][0]
        self.assertEqual((len(chart["amounts"]),chart["unit"],chart["ref"]),(6,"条",refs[0]["ref"]))
        self.assertEqual([v for t,v in chart["amounts"]],[2640,0,0,0,0,6240])
        for q,show in [("盘后补采进度",True),("盘后补采进度，只要文字",False)]:
            packet=parse_request(json.dumps(dict(question=q,page_context={"page":"overview"})))
            calls=[]
            chat(packet,None,lambda k,**kw:calls.append((k,kw)),now=NOW,model=None,
                 snapshots=lambda now:Published(now,self.root,self.root/"site"))
            self.assertEqual(calls[-1][0],"answer")
            self.assertEqual(calls[-1][1]["progress"].get("visuals"),visual if show else None)
        for phrase in ("59 天未完整开放","21:29","8,880 条分钟记录"):
            self.assertIn(phrase,answer)
        self.assertTrue(coverage.interested("收盘后还在持续补采吗"))
        self.assertTrue(coverage.interested("盘后补采进度"))
        self.assertFalse(coverage.interested("夜间怎么补采新闻公告"))
        later=NOW+timedelta(hours=2)
        self.assertEqual(coverage.archive_activity(info,later),dict(last_at=activity["last_at"]))
        charts=[]
        stale=coverage.activity_text(activity,later,charts=charts)
        self.assertIn("近 15 分钟",stale)
        self.assertNotIn("8,880",stale)
        self.assertNotIn("新增",coverage.activity_text(dict(activity,minutes=[2640]+[0]*10+[6240]),NOW,charts=charts))
        self.assertEqual(charts,[])
        self.assertNotIn("8,880",coverage.activity_text(dict(activity,minutes=[8880]),NOW))

    def test_single_date_receipt_joins_verified_books_and_funds_without_substitution(self):
        from unittest.mock import patch
        first,ready,venue,active,old=self.days[0],DAY,self.days[-2],self.days[-3],self.days[-5]
        idx={ready:dict(stocks=250,eligible=250,minutes=60000,signature="private"),
             venue:dict(stocks=240,eligible=250,minutes=57600,venues=["SH","SZ"]),
             first:dict(stocks=250,eligible=250,minutes=239)}
        path=self.root/"asset-research/minute-books/catchup.json"
        rows=[dict(day=old,verified=249,eligible=250,reason="close_review",codes=["000001.SZ"]),
              dict(day=active,verified=160,eligible=250,reason="reading",secret="do_not_show")]
        write_snapshot(path,dict(version=1,checked_at=STAMP,in_progress=rows))
        with patch("stock_minute_books.books",return_value=idx):
            a=self.show()["minutes"]["archive"]
        self.assertEqual(a["sessions"],[[venue,240,250],[ready,250,250]])
        self.assertEqual(a["progress"]["day"],active)
        for secret in ("private","secret","close_review","do_not_show","000001.SZ","signature"):
            self.assertNotIn(secret,self.dest.read_text())
        def ask(q):
            payload=parse_request(json.dumps(dict(question=q,page_context={"page":"training-progress"})))
            def disabled(*a,**kw):
                self.fail("published date receipt should not invoke the model")
            calls=[]
            chat(payload,None,lambda k,**kw:calls.append((k,kw)),now=NOW,model=disabled,read_console=disabled,
                 snapshots=lambda now:Published(now,self.root,self.root/"site"))
            self.assertEqual(calls[-1][0],"answer")
            return calls[-1][1]
        result=ask(ready+" 的股票分钟和个股资金数据补齐了吗？")
        self.assertIn("60,000 条",result["answer"])
        self.assertIn("270 条记录已发布",result["answer"])
        self.assertEqual(result["sources"][0]["date"],ready)
        result=ask(active+" 的股票分钟和个股资金数据补齐了吗？")
        self.assertIn("还差 90 只",result["answer"])
        self.assertNotIn("60,000 条",result["answer"])
        result=ask("12月30日的股票分时补齐了吗")
        self.assertIn("沪深 240 只",result["answer"])
        self.assertIn("北交所仍在复核",result["answer"])
        self.assertNotIn("个股资金",result["answer"])
        result=ask(first+" 的股票分钟和个股资金数据补齐了吗？")
        self.assertIn("未找到",result["answer"])
        self.assertIn("南向资金休市",result["answer"])
        self.assertIn("待重试",result["answer"])
        self.assertIn("不在当前",ask("2026-12-32 的股票分钟补齐了吗")["answer"])
        self.assertIn("指定一个",ask("2026-12-31 和 2026-12-30 的股票分钟补齐了吗")["answer"])

    def test_activity_window_and_validation(self):
        now=shanghai_now(datetime(2027,1,1,0,3,45))
        t=int(now.timestamp())
        data=dict(version=1,checked_at=now.isoformat())
        for invalid in (None,[],[[t+1,4]],[[t-3,4],[t-4,3]],[[t-1,2],[t-1,2]],
                        [[t,0]],[[t,True]],[[t,145]],[[t,1,"private"]],["x"]):
            self.assertIsNone(coverage.archive_activity(dict(data,batches=invalid),now))
        first=coverage.archive_activity(dict(data,batches=[[t-330,24],[t,1]]),now)
        self.assertEqual(first["minutes"],[5760,240])
        label=coverage.activity_text(first,now)
        self.assertIn("12-31 23:58",label)
        self.assertIn("6,000 条",label)

    def test_no_rewrite_when_stable(self):
        self.show()
        def skip(*a):
            self.fail("no rewrite")
        coverage.publish(self.root,skip,NOW+timedelta(seconds=100))
    def test_missing_newer_roster_cannot_claim_full_coverage(self):
        self.check["trade_date"]="2026-12-30"
        self.assertNotIn("eligible",self.show()["minutes"])
        self.check.update(trade_date=DAY,stock_full_session_suspensions=["bad code"])
        self.assertNotIn("suspended",self.show()["minutes"])
        self.m["complete_stock_minutes"]=201
        self.assertNotIn("minutes",self.show())
    def test_do_not_count_unverified_legs_or_unrelated_sessions(self):
        self.book["history"][-1]["a"]["main"]["buy"]=0
        self.book["history"][1]["south"]["date"]=DAY
        h=self.show()["history"]
        self.assertEqual((h["domestic"],h["south"]),(59,59))
        self.assertEqual(h["stocks"]["verified"],4)
        self.assertEqual(h["stocks"]["published"],2)
        self.progress["target_session"]="2026-12-30"
        self.assertNotIn("stocks",self.show()["history"])
        self.book["history"].append(self.book["history"][-1])
        self.assertNotIn("history",self.show())
    def test_legacy_marker_consistent_header_only(self):
        self.public.pop("published_sessions")
        header=dict(schema_version=1,verified=[False]*57+[True]*3,sessions=self.days,source="moneyflow",target_session=DAY)
        path=self.site/"stock-history-024.json"
        write_snapshot(path,header)
        self.assertEqual(self.show()["history"]["stocks"]["published"],3)
        header["verified"][-1]=False
        write_snapshot(path,header)
        with self.assertRaises(ValueError):
            self.show()
        self.assertEqual(json.loads(self.dest.read_bytes())["history"]["stocks"]["published"],3)
    def test_assistant_reads_only_the_allowlisted_projection(self):
        from unittest.mock import patch
        with patch("stock_minute_books.books",return_value={"2026-12-30":{},"2026-12-31":{}}):
            self.show()
        for page in ("training-progress","overview"):
            packet=parse_request(json.dumps(dict(question="股票分钟行情和个股资金历史补齐了吗？还有多少天待发布？",
                                                  page_context={"page":page})))
            def disabled(*a,**kw):
                self.fail("no model or dashboard request")
            calls=[]
            chat(packet,None,lambda k,**kw:calls.append((k,kw)),now=NOW,model=disabled,read_console=disabled,
                 snapshots=lambda now:Published(now,self.root,self.root/"site"))
            self.assertEqual(calls[-1][0],"answer")
            result=calls[-1][1]
            for piece in ("195 / 249","历史分时可回看 2 个交易日","5/60","已发布 3 天","2 天已核验","有 54 只待核对"):
                self.assertIn(piece,result["answer"])
            self.assertEqual(result["sources"][0]["href"],"/training-progress/")
        for q in ("股票分钟收益对比","600519的分时补采了吗","公告补采进度","盘后补采接口用量","股票日线怎么补采"):
            self.assertFalse(coverage.interested(q))
