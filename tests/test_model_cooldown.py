"""Exercise fallback, shared state and single-flight recovery without any real provider requests."""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from pipeline import minimax_news as m

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
from request_usage import model_recovery


class ModelCooldownTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/"news/minimax-cooldown.sqlite3"
        self.enterContext(patch.dict(os.environ, {"RADAR_MINIMAX_COOLDOWN_DB":str(self.path)}))
        self.clock = self.enterContext(patch.object(m.time,"time",return_value=10_000))
        self.api = self.enterContext(patch.object(m,"_infer_article"))

    def ask(self):
        return m.infer_article({}, {}, "fixture")

    def confirmed_plan(self,stamp):
        return patch("pipeline.model_plan.read_plan",return_value={
            "fresh":True,"interval":{"remaining":24},"checked_at":stamp})

    def recent_success(self):
        folder=self.root/"request-usage"
        folder.mkdir(exist_ok=True)
        with closing(sqlite3.connect(folder/"metrics.sqlite3")) as db,db:
            db.execute("CREATE TABLE model_events(started_at REAL,accepted INTEGER)")
            db.execute("INSERT INTO model_events VALUES(?,1)",(self.clock.return_value-20,))

    def test_single_reject_recheck_requires_both_independent_signals(self):
        self.api.side_effect=m._provider_failure("http_401")
        with self.assertRaises(m.ModelFailure) as failure:
            self.ask()
        self.assertEqual(failure.exception.retry,300)
        self.clock.return_value+=299
        with self.confirmed_plan(10299),self.assertRaisesRegex(m.ModelFailure,"shared_model_cooldown"):
            self.ask()
        self.clock.return_value+=1
        with self.confirmed_plan(10300),self.assertRaisesRegex(m.ModelFailure,"shared_model_cooldown"):
            self.ask()
        self.clock.return_value=10000
        self.recent_success()
        self.clock.return_value=10300
        for stamp in (9999,10000):
            with self.confirmed_plan(stamp),self.assertRaisesRegex(m.ModelFailure,"shared_model_cooldown"):
                self.ask()
        def during(*a,**kw):
            with self.assertRaisesRegex(m.ModelFailure,"shared_model_cooldown"):
                self.ask()
            return "ok"
        self.api.side_effect=during
        with self.confirmed_plan(10299):
            self.assertEqual(self.ask(),"ok")
        self.assertEqual(self.api.call_count,2)
        self.assertEqual(model_recovery(self.root,10300),{"state":"open"})

    def test_repeated_auth_or_provider_wait_is_never_shortened(self):
        self.recent_success()
        self.api.side_effect=m._provider_failure("http_401",{"Retry-After":"1200"})
        with self.assertRaises(m.ModelFailure):
            self.ask()
        self.clock.return_value+=300
        with self.confirmed_plan(10300),self.assertRaises(m.ModelFailure) as wait:
            self.ask()
        self.assertEqual(wait.exception.retry,900)
        self.assertEqual(self.api.call_count,1)
        self.clock.return_value+=900
        self.api.side_effect=m._provider_failure("http_401")
        with self.assertRaises(m.ModelFailure) as failed:
            self.ask()
        self.assertEqual(failed.exception.retry,86400)
        self.clock.return_value+=300
        with self.confirmed_plan(11500),self.assertRaises(m.ModelFailure) as wait:
            self.ask()
        self.assertEqual(wait.exception.retry,86100)
        self.assertEqual(self.api.call_count,2)

    def test_local_quota_recovers_once_across_all_jobs(self):
        for delay in (300,600,900,900):
            self.api.side_effect = m._provider_failure("http_429_plan_or_quota")
            with self.assertRaises(m.ModelFailure) as failure:
                self.ask()
            self.assertEqual(failure.exception.retry,delay)
            info = model_recovery(self.root,self.clock.return_value)
            self.assertEqual((info["state"],info["origin"]),("waiting","本站渐进重试"))
            self.clock.return_value += delay
        def in_progress(*args, **kwargs):
            self.assertEqual(model_recovery(self.root,self.clock.return_value)["state"], "checking")
            with self.assertRaisesRegex(m.ModelFailure,"shared_model_cooldown"):
                self.ask()
            return {"ok":True}
        self.api.side_effect = in_progress
        self.assertEqual(self.ask(),{"ok":True})
        self.assertEqual(self.api.call_count,5)
        self.assertEqual(model_recovery(self.root,self.clock.return_value),{"state":"open"})
        self.api.side_effect=m._provider_failure("http_429_plan_or_quota")
        with self.assertRaises(m.ModelFailure) as first:
            self.ask()
        self.assertEqual(first.exception.retry,300)

    def test_existing_cooldown_and_explicit_delay_are_not_shortened(self):
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE cooldown(id INTEGER PRIMARY KEY,until REAL NOT NULL)")
            db.execute("INSERT INTO cooldown VALUES(1,13600)")
        with self.assertRaises(m.ModelFailure) as error:
            self.ask()
        self.assertEqual(error.exception.retry,3600)
        self.api.assert_not_called()
        self.clock.return_value += 3600
        self.api.side_effect = m._provider_failure("http_429_plan_or_quota",{"Retry-After":"7200"})
        with self.assertRaises(m.ModelFailure) as error:
            self.ask()
        self.assertEqual(error.exception.retry,7200)
        self.assertEqual(model_recovery(self.root,self.clock.return_value)["origin"],"服务商指定")
        self.clock.return_value += 3600
        with self.assertRaises(m.ModelFailure) as error:
            self.ask()
        self.assertEqual(error.exception.retry,3600)
        self.assertEqual(self.api.call_count,1)

    def test_short_rate_limits_and_auth_have_different_schedules(self):
        self.assertEqual(m._provider_failure("provider_code_1039").retry,60)
        self.assertEqual(m._provider_failure("http_503").retry,60)
        self.assertEqual(m._provider_failure("provider_code_1008").retry,3600)
        self.assertEqual(m._provider_failure("http_401").retry,86400)
        self.assertEqual(m._provider_failure("http_429_insufficient_balance").retry,3600)
        for delay in (60,120,300):
            self.api.side_effect=m._provider_failure("http_429")
            with self.assertRaises(m.ModelFailure) as raised:
                self.ask()
            self.assertEqual(raised.exception.retry,delay)
            self.clock.return_value += delay

    def test_late_success_cannot_clear_a_longer_active_restriction(self):
        m._admit(self.path)
        m._complete(self.path,None,m._provider_failure("http_429"))
        self.clock.return_value += 60
        owner = m._admit(self.path)
        m._complete(self.path,None,m._provider_failure("http_429",{"Retry-After":"800"}))
        m._complete(self.path,owner,None)
        with self.assertRaises(m.ModelFailure) as refused:
            self.ask()
        self.assertEqual(refused.exception.retry,800)

    def test_real_error_decoder_classifies_and_does_not_write_provider_text(self):
        raw = BytesIO(json.dumps({"error":{"message":"plan limit private-string"}}).encode())
        with patch.object(m.urllib.request,"build_opener") as opener, patch.object(m,"model_start"),patch.object(m,"model_finish"):
            opener.return_value.open.side_effect=HTTPError("https://example.invalid",429,"error",{},raw)
            self.api.side_effect=actual_infer
            with self.assertRaisesRegex(m.ModelFailure,"http_429_plan_or_quota") as error:
                m.infer_article({"full_text":"行情测试"}, {}, "fixture")
        self.assertEqual(error.exception.retry,300)
        self.assertNotIn(b"private-string",self.path.read_bytes())

    def test_bounded_assistant_waits_do_not_cool_the_site(self):
        from urllib.error import URLError
        self.api.side_effect=actual_infer
        with patch.object(m.urllib.request,"build_opener") as opener, patch.object(m,"model_start"),patch.object(m,"model_finish") as done:
            for stage,fault in ((m.ANSWER_STAGE,TimeoutError()),(m.REVIEW_STAGE,URLError(TimeoutError())),(m.PLAN_STAGE,TimeoutError())):
                opener.return_value.open.side_effect=fault
                with self.assertRaises(m.ModelFailure) as caught:
                    m.infer_article({"full_text":"测试"},{"assistant_timeout_s":9.5},"fixture",stage=stage)
                self.assertEqual((caught.exception.code,caught.exception.retry),("assistant_timeout",0))
                self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"],9.5)
                self.assertEqual(done.call_args.args[1:],(False,None,"timeout"))
                self.assertEqual(model_recovery(self.root,10_000)["state"],"open")
            for stage,value,want in ((m.ANSWER_STAGE,900,80),(m.PLAN_STAGE,None,240),("news_digest",4,240),
                                     ("research_assistant_summary",4,240),(m.ANSWER_STAGE,True,240)):
                opener.return_value.open.side_effect=TimeoutError()
                with self.assertRaises(m.ModelFailure) as caught:
                    m.infer_article({"full_text":"测试"},{"assistant_timeout_s":value},"fixture",stage=stage)
                self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"],want)
                self.assertEqual(caught.exception.code,"assistant_timeout" if want<240 else "transport_error")

    def test_one_deadline_covers_a_slow_body_and_cancels_the_timer(self):
        from unittest.mock import Mock
        class Reply(BytesIO):
            def read(self, *args):
                guard=opener.call_args.args[-1]
                guard.timer=watchdog
                guard.interrupt(sock)
                return super().read(*args)
        watchdog,sock=Mock(),Mock()
        with patch.object(m.urllib.request,"build_opener") as opener:
            opener.return_value.open.return_value=Reply(b'{}')
            with self.assertRaisesRegex(m.ModelFailure,"assistant_timeout"):
                m._fetch_reply(None,m.ANSWER_STAGE,{"assistant_timeout_s":5})
        watchdog.cancel.assert_called_once()
        sock.shutdown.assert_called_once_with(m.socket.SHUT_RDWR)

    def test_error_body_has_same_deadline_without_losing_the_provider_status(self):
        from unittest.mock import Mock
        self.api.side_effect=actual_infer
        watchdog,sock=Mock(),Mock()
        seen=[]
        class Stalled(BytesIO):
            def read(self,limit):
                seen.append((watchdog.cancel.call_count,limit))
                guard.interrupt(sock)
                raise TimeoutError
        def respond(*args,**kw):
            nonlocal guard
            guard=opener.call_args.args[-1]
            guard.timer=watchdog
            raise HTTPError("https://example.invalid",429,"wait",{"Retry-After":"120"},raw)
        guard=None
        raw=Stalled()
        with patch.object(m.urllib.request,"build_opener") as opener,patch.object(m,"model_start"),patch.object(m,"model_finish"):
            opener.return_value.open.side_effect=respond
            with self.assertRaisesRegex(m.ModelFailure,"http_429") as caught:
                m.infer_article({"full_text":"测试"},{"assistant_timeout_s":5},"fixture",stage=m.REVIEW_STAGE)
        self.assertEqual(caught.exception.retry,120)
        self.assertTrue(raw.closed)
        self.assertEqual(seen,[(0,16384)])
        sock.shutdown.assert_called_once()
        watchdog.cancel.assert_called_once()

    def test_interactive_provider_limits_keep_real_retry_after(self):
        self.api.side_effect=actual_infer
        raw=BytesIO(b'{}')
        with patch.object(m.urllib.request,"build_opener") as opener,patch.object(m,"model_start"),patch.object(m,"model_finish"):
            opener.return_value.open.side_effect=HTTPError("https://example.invalid",429,"wait",{"Retry-After":"120"},raw)
            with self.assertRaisesRegex(m.ModelFailure,"http_429") as caught:
                m.infer_article({"full_text":"测试"},{"assistant_timeout_s":5},"fixture",stage=m.ANSWER_STAGE)
            self.assertEqual(caught.exception.retry,120)


actual_infer = m._infer_article
