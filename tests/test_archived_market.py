"""Date coverage and missing observations across multiple publication years."""
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import contextlib, io, sqlite3, sys, unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'deploy/tencent-preview')]
import benchmark_history as bm
import china_bond_yields as bond
import cycle_history as history

NOW=datetime.fromisoformat("2026-12-21T16:03:00+08:00")


class ArchiveChecks(unittest.TestCase):
    def test_previously_complete_yields_reused_and_incomplete_backfill_rejected(self):
        calls = []
        def fetch(start, end):
            calls.append(start)
            return {(start+timedelta(days=i)).isoformat():[2]*6 for i in range((end-start).days+1)
                    if (start+timedelta(days=i)).weekday()<5}
        with TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            out=Path(d)/'bonds.json'
            bond.refresh(out,NOW,fetch=fetch)
            self.assertEqual(len(calls),12)
            p=bm.read_packet(out)
            self.assertEqual(sorted(p['years'])[0],"2015")
            self.assertEqual(p["as_of"],"2026-12-21")
            calls.clear()
            bond.refresh(out,NOW,fetch=fetch)
            self.assertEqual(calls,[date(2026,12,14)])
            del p["years"]["2017"]
            bm.publish(out,p)
            with self.assertRaises(RuntimeError):
                bond.refresh(out,NOW,fetch=lambda a,b:{a.isoformat():[4]*6})
            self.assertNotIn('2017',bm.read_packet(out)['years'])
            self.assertEqual(len(bm.read_packet(out)['years']['2015']),261)

    def test_comparison_reuses_verified_archive_and_keeps_legacy_range(self):
        self.assertEqual(bm.boundary(NOW.date()),date(2015,1,1))
        self.assertEqual(bm.recent_boundary(date(2028,2,29)),date(2018,2,28))
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/'quote-output'
            d=out.parent/'asset-research/cycles'
            d.mkdir(parents=True)
            with closing(sqlite3.connect(d/'cycles.sqlite3')) as db,db:
                db.executescript(history.SCHEMA)
                bars=[['2015-01-05',100],['2015-01-10',350],['2015-01-06',90],['2015-01-08',None]]
                db.execute('INSERT INTO parts values (?,?,?,?)',('000001.SH','index_daily',1,history.pack(bars)))
            self.assertEqual(bm.longer_closes(out,'000001.SH','2015-01-01','2026-12-18'),
                             {'2015-01-05':100,'2015-01-06':90})
