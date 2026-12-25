from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'deploy/tencent-preview'))
import order_session as session
import order_flows as f
import order_h5 as h5


def when(t):
    return datetime.fromisoformat('2026-12-24T'+t+'+08:00')


class Reply:
    status=200
    will_close=False
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def getheader(self,name,default=''):return default
    def read(self,limit):return b'{"rc":0,"data":{"total":2}}'


class Sessions(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(session.following(when('09:30:06')),when('09:30:36'))
        self.assertEqual(session.following(when('09:30:36')),when('09:31:06'))
        self.assertEqual(session.following(when('09:30:30')),when('09:31:06'))
        self.assertEqual(session.following(when('14:59:47')),when('15:00:06'))
        self.assertEqual(session.following(when('11:32:17')),when('11:32:36'))
        timer=Path(session.__file__).with_name("ashare-order-flows.timer").read_text()
        self.assertEqual(timer.count(":06,36 Asia/Shanghai"),4)
        self.assertIn("15:12,32:17 Asia/Shanghai",timer)
        for t in ('09:29:47','11:32:47','12:30:17','15:04:47','18:21:17'):
            self.assertIsNone(session.following(when(t)))
        self.assertIsNone(session.following(when('13:13:17').replace(day=26)))

    def test_one_early_quote_fetch_shared_by_both_readers(self):
        factory=Mock()
        factory.return_value.getresponse.return_value=Reply()
        client=session.Client(factory)
        client.start_slot()
        self.assertEqual(client.from_slot(h5.QUOTES),{"total":2})
        self.assertEqual(client.from_slot(h5.QUOTES),client.index_inputs[h5.QUOTES])
        self.assertEqual(factory.return_value.request.call_count,1)
        client.exchanges={"diff":[]}
        with patch.object(client,"read",side_effect=OSError):
            client.start_slot()
        self.assertIsNone(client.exchanges)
        with self.assertRaises(OSError):
            client.from_slot(h5.QUOTES)
        self.assertIn(h5.QUOTES,client.index_inputs)
        self.assertIsNone(client.index_inputs[h5.QUOTES])
        with patch.object(f,"request",return_value={"diff":[1,2]}) as alternate:
            self.assertEqual(client(f.SNAPSHOT),client.exchanges)
            alternate.assert_called_once_with(f.SNAPSHOT)
        self.assertEqual(factory.return_value.request.call_count,1)

    def test_reuse_and_close(self):
        factory=Mock()
        reply=Reply()
        factory.return_value.getresponse.return_value=reply
        client=session.Client(factory)
        with patch.object(session.select,'select',return_value=([],[],[])):
            self.assertEqual(client.read(h5.QUOTES),{"total":2})
            reply.will_close=True
            self.assertEqual(client.read(h5.BARS),{"total":2})
            factory.assert_called_once_with('emdatah5.eastmoney.com',timeout=5)
            self.assertIsNone(client.connection)
            self.assertEqual(client.success,2)
            with self.assertRaises(ValueError):
                client('https://example.invalid/')
            self.assertEqual(factory.call_count,1)
            client.read(h5.QUOTES)
            self.assertEqual(factory.call_count,2)

    def test_pause_on_denial_no_immediate_retry(self):
        factory=Mock()
        reply=Reply()
        reply.status=429
        factory.return_value.getresponse.return_value=reply
        client=session.Client(factory)
        with self.assertRaises(OSError):client.read(h5.QUOTES)
        self.assertIsNone(client.connection)
        with self.assertRaises(RuntimeError):client.read(h5.BARS)
        self.assertEqual(factory.call_count,1)
