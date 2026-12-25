"""Parity of the in-browser historical classification and the observation room."""
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path
import shutil
import subprocess
import unittest
from pipeline import trend

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"),"Node is needed to check browser computation")
class HistoricalTrends(unittest.TestCase):
    def test_browser_matches_all_windows_with_suspensions_and_adjustments(self):
        rng=random.Random(20612)
        start=date(2017,3,6)
        data=[]
        for i in range(432):
            change=rng.uniform(-.022,.022) if i<360 else 0.
            if 243 <= i < 271:
                change=.023
            if 319 <= i < 347:
                change=-.023
            previous=(100 if i==0 else data[-1]["close"] or 80)
            if i in (60,185):
                previous*=.5
            data.append({"date":(start+timedelta(days=i)).isoformat(),
                         "close":round(previous*(1+change),6) if i not in (76,151,152,236) else None,
                         "previous_close":previous if i!=120 else None})
        script="""
        const {historicalTrends}=require('./web/cycle-charts.js');
        const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const output={};
        for(const kind of ['stock','index'])for(const n of [5,10,20])
          output[kind+n]=Object.fromEntries(historicalTrends(data,{kind},n));
        process.stdout.write(JSON.stringify(output));
        """
        result=json.loads(subprocess.check_output(["node","-e",script],cwd=ROOT,input=json.dumps(data).encode()))
        dates=[r["date"] for r in data]
        for kind in ("stock","index"):
            bars=[dict(r,pre_close=r["previous_close"]) for r in data]
            moves=trend.daily_returns(bars,dates,stock=kind=="stock")
            for n in trend.WINDOWS:
                actual=result[kind+str(n)]
                phases=set()
                for i in range(n,len(dates)):
                    expected=trend.classify_window(moves[:i+1],dates[i-n:i+1])
                    point=actual.get(dates[i])
                    if "state" not in expected:
                        self.assertIsNone(point,(i,dates[i],n,kind))
                        continue
                    self.assertIsNotNone(point,(i,dates[i],n,kind))
                    self.assertEqual(point["level"],expected["state"])
                    self.assertEqual(point["start"],expected["start_date"])
                    phases.add(point["level"])
                    for a,b in (("share","direction_share"),("score","score"),("efficiency","efficiency")):
                        self.assertTrue(math.isclose(point[a],expected[b],abs_tol=.000051))
                self.assertEqual(phases,{-2,-1,0,1,2})
