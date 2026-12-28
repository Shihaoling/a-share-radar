"""Primary A-share industries must be complete, dated, and exclusive."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/tencent-preview'))
import equity_industries as sw


class EquityIndustriesTest(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.state = Path(home.name)
        self.out = self.state/'quote-output'
        self.catalog = self.state/'public'
        self.dest = self.out/'equities/industries.json'
        self.symbols = [f'{i:06}.SZ' for i in range(62)]
        self.ids = [f'801{i:03}.SI' for i in range(31)]
        sw.publish(self.out/'equities/catalog.json', dict(CN=[[s] for s in self.symbols]+[['00700.HK']]))
        sw.publish(self.catalog/'ths-sector-catalog.json',
                   dict(sw_items=[dict(code=k, name=f'行业{i}', kind='L1') for i,k in enumerate(self.ids)]))
        for i in range(31):
            self.save(i, self.symbols[i*2:i*2+2])

    def save(self, i, symbols, stamp='2026-12-24', method='index_member_all'):
        k = self.ids[i]
        sw.publish(self.out/'sector-members'/(k+'.json'),
                   dict(code=k, status='ready', method=method, checked_at=stamp+'T10:00:01+08:00',
                        members=[dict(code=s) for s in symbols]))

    def refresh(self):
        return sw.refresh(self.state, self.catalog)

    def test_repeated_members_count_once_and_conflicts_are_unassigned(self):
        self.save(0, self.symbols[:3]+[self.symbols[0], '999999.SH', '00700.HK'])
        result = self.refresh()
        self.assertEqual((result['total'],result['covered'],result['ambiguous']), (62,61,1))
        self.assertEqual(result['groups'][0][3], self.symbols[:2])
        self.assertEqual(result['groups'][1][3], [self.symbols[3]])
        self.assertEqual(json.loads(self.dest.read_bytes()), result)

    def test_refuse_regression_partial_and_other_method(self):
        self.refresh()
        before = self.dest.read_bytes()
        self.save(3, self.symbols[6:8], '2026-12-23')
        with self.assertRaisesRegex(ValueError,'older'):
            self.refresh()
        self.save(3, self.symbols[6:8], method='ths_member')
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self.refresh()
        for i in range(8):
            self.save(i, self.symbols[2*i:2*i+1])
        with self.assertRaisesRegex(ValueError,'partial'):
            self.refresh()
        self.assertEqual(self.dest.read_bytes(),before)

    def test_wrong_catalog_and_empty_group(self):
        self.save(3, ['00700.HK'])
        with self.assertRaisesRegex(ValueError, 'partial'):
            self.refresh()
        sw.publish(self.catalog/'ths-sector-catalog.json', dict(sw_items=[]))
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.refresh()
        self.assertFalse(self.dest.exists())
