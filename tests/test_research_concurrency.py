"""Exercise the real local HTTP handler under pressure. No upstream connections."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from time import perf_counter
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import research_assistant as service


def post(address,question):
    class Local(HTTPConnection):
        def connect(self):
            self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.sock.settimeout(4)
            self.sock.connect(address)
    with closing(Local("localhost")) as client:
        client.request("POST",service.ROUTE,json.dumps({"question":question}).encode(),{
            "Origin":"http://localhost","Content-Type":"application/json","X-Research-Peer":"127.0.0.11"})
        with client.getresponse() as r:
            return r.status,[json.loads(line) for line in r.read().splitlines()]


class Concurrency(unittest.TestCase):
    def test_compressions_cannot_take_both_model_slots_and_errors_release(self):
        def backend(text,*,stage):
            if text=="fail":
                raise RuntimeError("interruption")
            return text
        with patch.multiple(service,MODEL_PEERS={},MODEL_RECENT=deque()):
            with ExitStack() as outer,ExitStack() as rejected:
                first=service.model_for_turn("127.0.0.1",backend,leases=outer)
                first("first",stage=service.SUMMARY_STAGE)
                with self.assertRaises(service.ModelFailure) as cm:
                    service.model_for_turn("127.0.0.2",backend,leases=rejected)("blocked",stage=service.SUMMARY_STAGE)
                self.assertEqual(cm.exception.code,"model_slots_busy")
                self.assertEqual(len(service.MODEL_RECENT),1)
                with self.assertRaises(RuntimeError),ExitStack() as turn:
                    second=service.model_for_turn("127.0.0.2",backend,leases=turn)
                    second("plan",stage=service.PLAN_STAGE)
                    second("answer",stage=service.ANSWER_STAGE)
                    second("fail",stage=service.REVIEW_STAGE)
                self.assertEqual(len(service.MODEL_RECENT),2)
                with ExitStack() as fresh:
                    self.assertEqual(service.model_for_turn("127.0.0.3",backend,leases=fresh)(
                        "next",stage=service.PLAN_STAGE),"next")
            with ExitStack() as final:
                self.assertEqual(service.model_for_turn("127.0.0.2",backend,leases=final)(
                    "last",stage=service.SUMMARY_STAGE),"last")

    def test_checkpoint_has_separate_request_rate_and_does_not_spend_admission_while_depleted(self):
        with patch.multiple(service,ACTIVE=set(),PEER_RECENT={},RECENT=deque(),CHECKPOINT_PEERS={},
                            CHECKPOINT_RECENT=deque(),MODEL_RECENT=deque(),MODEL_PEERS={}):
            for i in range(3):
                self.assertTrue(service.reserve(None,"127.0.0.1",checkpoint=True))
                service.release(None)
            self.assertFalse(service.reserve(None,"127.0.0.1",checkpoint=True))
            self.assertEqual(len(service.RECENT),0)
            self.assertTrue(service.reserve(None,"127.0.0.1"))
            service.release(None)
            with patch("pipeline.model_plan.delay",return_value=90), self.assertRaises(service.ModelFailure) as exc:
                service.model_for_turn("127.0.0.1",backend=lambda *a,**kw:None)("wait",stage=service.SUMMARY_STAGE)
            self.assertEqual(exc.exception.code,"model_budget_deferred")
            self.assertFalse(service.MODEL_RECENT)
            self.assertEqual(len(service.RECENT),1)

    def test_private_conversation_write_lock_and_public_bounds(self):
        with patch.multiple(service,ACTIVE=set(),PEER_RECENT={},RECENT=deque()):
            first=(7,"thread",service.ROUTE)
            second=(8,"thread",service.ROUTE)
            with ExitStack() as stack:
                for tag in (first,second,None):
                    self.assertTrue(service.reserve(tag,"127.0.0.1"))
                    stack.callback(service.release,tag)
                    if tag is not None:
                        self.assertFalse(service.reserve(tag,"127.0.0.1"))
                self.assertFalse(service.reserve(None,"127.0.0.2"))
            self.assertFalse(service.ACTIVE)
            self.assertEqual(len(service.RECENT),3)

    def test_direct_question_during_two_long_turns_without_third_inference(self):
        entered=Barrier(3,timeout=4)
        unblock=Event()
        service_model=service.model_for_turn
        original_chat=service.chat
        called=[]
        def backend(name):
            called.append(name)
            if name in ("A","B"):
                entered.wait()
                unblock.wait(timeout=4)
            return "done"
        def model_for_test(peer,**kwargs):
            return service_model(peer,backend=backend,**kwargs)
        def chat(packet,key,emit,*,model):
            if packet["question"] in ("A","B","C","D"):
                emit("answer",answer=model(packet["question"]))
            else:
                return original_chat(packet,key,emit,model=model)
        with TemporaryDirectory(dir="/tmp") as folder,patch.multiple(service,
                model_for_turn=model_for_test,chat=chat,ACTIVE=set(),MODEL_PEERS={},PEER_RECENT={},
                MODEL_RECENT=deque(),RECENT=deque()):
            address=str(Path(folder)/"chat.sock")
            with service.Server(address,service.Handler) as http:
                http.history=None
                http.key=None
                server=Thread(target=http.serve_forever,args=(.01,),daemon=True)
                server.start()
                try:
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        slow=[pool.submit(post,address,name) for name in ("A","B")]
                        try:
                            entered.wait()
                            t0=perf_counter()
                            status,packets=post(address,"20日动量是什么意思？怎么算的？")
                            print("Two live slots, local formula",status,round(1000*(perf_counter()-t0),1),"ms")
                            self.assertEqual(status,200)
                            self.assertEqual(packets[-1]["type"],"answer")
                            self.assertIn("20",packets[-1]["answer"])
                            self.assertTrue(all(not f.done() for f in slow))
                            busy,error=post(address,"C")
                            self.assertEqual(busy,200)
                            self.assertEqual(error[-1]["type"],"error")
                            self.assertIn("忙",error[-1]["message"])
                            self.assertEqual(len(service.MODEL_RECENT),2)
                            self.assertEqual(set(called),{"A","B"})
                        finally:
                            unblock.set()
                        for f in slow:
                            self.assertEqual(f.result()[1][-1]["answer"],"done")
                    self.assertEqual(post(address,"D")[1][-1]["answer"],"done")
                    self.assertEqual(len(service.MODEL_RECENT),3)
                finally:
                    http.shutdown()
                    server.join(timeout=1)
