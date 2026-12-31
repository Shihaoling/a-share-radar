"""The night-time queue hint is advisory, bounded and never a rate reservation."""
from datetime import datetime,timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now
from history_cadence import share_night_slot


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
