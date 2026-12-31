"""The night-time queue hint is advisory, bounded and never a rate reservation."""
from datetime import datetime,timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now
from history_cadence import share_night_slot, history_turn, night_wait


class NightTurns(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.gate=Path(folder.name)/"rate-gate.json"
        self.hint=self.gate.parent/"capital-flows/history-slot.json"
        self.hint.parent.mkdir()
        self.now=shanghai_now(datetime(2026,12,31,22,43,17))
    def mark(self,elapsed=0):
        self.hint.write_text(json.dumps({"at":self.now.timestamp()-elapsed}))
    def pause(self):
        waits=[]
        share_night_slot(self.gate,lambda:self.now,waits.append)
        self.assertFalse(self.gate.exists())
        return sum(waits)
    def test_priority_hint_is_short_lived_and_only_for_real_work(self):
        state=self.gate.parent
        relay=state/"relay"
        relay.mkdir(exist_ok=True)
        marker=relay/"night-history-turn.json"
        start=self.now.replace(second=4,microsecond=0)
        def emit(p,x):
            p.write_text(json.dumps(x))
        with self.assertRaises(TimeoutError),history_turn(state,emit) as announce:
            self.assertFalse(marker.exists())
            for h in (7,9,15,21):
                announce(start.replace(hour=h))
            announce(start.replace(second=40))
            self.assertFalse(marker.exists())
            announce(start)
            announce(start+timedelta(seconds=17))
            self.assertEqual(night_wait(start,relay),3)
            self.assertEqual(night_wait(start-timedelta(seconds=1),relay),0)
            self.assertEqual(night_wait(start+timedelta(seconds=34),relay),0)
            waits=[]
            def pause(n):
                waits.append(n)
                marker.unlink()
            share_night_slot(relay/"rate-gate.json",lambda:start,pause,archive=True)
            self.assertEqual(waits,[2])
            emit(marker,dict(at=start.timestamp()))
            raise TimeoutError()
        self.assertFalse(marker.exists())
        for body in ("[]","null","{",'{"at":[]}','{"at":1e999}'):
            marker.write_text(body)
            self.assertEqual(night_wait(start,relay),0)
        def error(*_):
            raise PermissionError()
        marker.unlink()
        with history_turn(state,error) as announce:
            announce(start)
        self.assertFalse(marker.exists())

    def test_holding_archive_yields_between_pages_only(self):
        import fund_valuation_sources as src
        from unittest.mock import patch
        events=[]
        class Client:
            def __init__(self,*args):
                events.append("start")
            def request(self,api,params):
                events.append(api)
                return []
        with patch.dict("os.environ",RADAR_SERVICE_GATE_FILE=str(self.gate)),patch.object(src,"Client",Client),patch.object(src,"load_token",return_value="stub"),patch.object(src,"share_night_slot",side_effect=lambda *a,**k:events.append((a[0],k.get("archive")))):
            src.fetch("fund_daily",{})
            src.fetch("fund_portfolio",{})
        self.assertEqual(events,["start","fund_daily",(self.gate,True),"start","fund_portfolio"])

    def test_overnight_reference_turn_has_a_strict_end(self):
        time=self.now.replace(hour=0,minute=6,second=52,microsecond=0)
        (self.gate.parent/"sector-minute-window.json").write_text(json.dumps({"pending_at":time.timestamp()-60}))
        self.assertEqual(night_wait(time,self.gate.parent),3)
        for s in (0,35,41,57,58):
            self.assertFalse(night_wait(time.replace(second=s),self.gate.parent))
        self.assertFalse(night_wait(time+timedelta(seconds=120),self.gate.parent))
        self.assertFalse(night_wait(time.replace(hour=9),self.gate.parent))

    def test_skip_no_hint_daytime_and_bad_timestamps(self):
        self.assertEqual(self.pause(),0)
        self.hint.write_text("{")
        self.assertEqual(self.pause(),0)
        for elapsed in (-3,56,3600):
            self.mark(elapsed)
            self.assertEqual(self.pause(),0)
        for h in (8,9,14,15,16,18):
            self.now=self.now.replace(hour=h)
            self.mark()
            self.assertEqual(self.pause(),0)
    def test_end_on_release_without_owning_a_lock(self):
        self.mark()
        waits=[]
        def release(n):
            self.assertFalse(self.gate.exists())
            waits.append(n)
            self.hint.unlink()
        share_night_slot(self.gate,lambda:self.now,release)
        self.assertEqual(waits,[2])
    def test_absolute_limit_and_natural_expiration(self):
        self.mark()
        self.assertEqual(self.pause(),56)
        self.mark(53)
        t=self.now
        def sleep(n):
            self.now+=timedelta(seconds=n)
        share_night_slot(self.gate,lambda:self.now,sleep)
        self.assertEqual((self.now-t).total_seconds(),4)
