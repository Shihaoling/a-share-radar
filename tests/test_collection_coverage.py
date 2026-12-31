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
        self.assertEqual(s["sessions"][0],[self.days[0],"retry"])
        self.assertEqual(s["sessions"][-4],[self.days[-4],"verified"])
        self.assertEqual(s["sessions"][-1],[DAY,"published"])
        for secret in ("do_not_show","private_error","000001.SZ",str(int(NOW.timestamp()+86400)),"sha256"):
            self.assertNotIn(secret,self.dest.read_text())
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
