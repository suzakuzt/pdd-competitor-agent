"""Actual import/export pipeline, with synthetic cards and isolated stores only."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from pdd_monitor.dashboard_data import build_dashboard_snapshot
from pdd_monitor.store import import_snapshot


class InterestPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pdd_interest_synthetic_')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'data'

    def add_run(self, day, cards, status='complete', shop='9000000001'):
        rows = [dict(viewOrder=i, title='SYNTHETIC ' + key, goodsId=None,
                     imageUrl='https://example.invalid/' + key + '.png',
                     observedAt=f'2026-10-{day:02d}T01:05:00Z', priceRaw='¥4.5',
                     **fields) for i, (key, fields) in enumerate(cards, 1)]
        payload = dict(synthetic=True, shopName='SYNTHETIC_' + shop,
                       sourceUrl='https://example.invalid/mall?mall_id=' + shop,
                       observedFrom=f'2026-10-{day:02d}T01:00:00Z',
                       observedTo=f'2026-10-{day:02d}T01:10:00Z',
                       status=status, endBoundaryObserved=status == 'complete', sort='上新', rows=rows)
        path = self.root / f'{shop}-{day}-{status}.json'
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        return import_snapshot(self.data, path)['run_id']

    def export(self):
        return build_dashboard_snapshot(self.data, self.root / 'unused.json',
                                        write_output=False)['queries']

    def test_new_cards_are_all_imported_and_interest_stays_separate_from_sales(self):
        first = self.add_run(4, [('old', {'salesRaw': '已拼0件'})])
        self.add_run(5, [('old', {'salesRaw': '已拼0件', 'wantPinRaw': '3人想拼'}),
                        ('new', {'salesRaw': None, 'wantPinRaw': '已有 1,234 人想拼',
                                 'wantPinSource': 'rendered_dom_card'}),
                        ('newer', {'salesRaw': '已抢9件', 'wantPinRaw': None})])
        before = {p.name: p.read_bytes() for p in self.data.glob('*.sqlite3')}
        queries = self.export()
        observations = queries['observations']['rows']
        self.assertEqual(len(observations), 4)
        self.assertEqual(sum(row['run_id'] == first for row in observations), 1)
        focus = {row['title']: row for row in queries['warehouse_focus_items']['rows']
                 if row['date'] == '2026-10-05'}
        self.assertEqual(len(focus), 3)
        new = focus['SYNTHETIC new']
        self.assertEqual(new['want_pin_value'], 1234)
        self.assertIsNone(new['sales_value'])
        self.assertEqual(focus['SYNTHETIC old']['want_pin_value'], 3)
        self.assertEqual(focus['SYNTHETIC old']['sales_value'], 0)
        self.assertEqual(focus['SYNTHETIC newer']['sales_value'], 9)
        self.assertIsNone(focus['SYNTHETIC newer']['want_pin_value'])
        clues = [row for row in queries['warehouse_new_product_clues']['rows']
                 if row['date'] == '2026-10-05']
        self.assertEqual({row['title'] for row in clues}, {'SYNTHETIC new', 'SYNTHETIC newer'})
        with closing(sqlite3.connect(self.data / 'monitor.sqlite3')) as connection:
            raw = [json.loads(row[0]) for row in connection.execute('SELECT row_json FROM observations')]
        self.assertIn('已有 1,234 人想拼', [row.get('wantPinRaw') for row in raw])
        self.assertEqual({p.name: p.read_bytes() for p in self.data.glob('*.sqlite3')}, before)
        self.assertFalse((self.root / 'unused.json').exists())

    def test_partial_first_discovery_is_retained_and_other_shop_never_fills_its_interest(self):
        self.add_run(4, [('old', {'salesRaw': '已拼0件'})])
        self.add_run(5, [('partial-new', {'salesRaw': None, 'wantPinRaw': '7人想拼'})], status='partial')
        self.add_run(6, [('old', {'salesRaw': '已拼0件'})])
        self.add_run(6, [('partial-new', {'salesRaw': None, 'wantPinRaw': '99人想拼'})], shop='9000000002')
        queries = self.export()
        clues = [row for row in queries['warehouse_new_product_clues']['rows']
                 if row['date'] == '2026-10-06' and row['title'] == 'SYNTHETIC partial-new']
        self.assertEqual(len(clues), 1)
        self.assertEqual(clues[0]['want_pin_value'], 7)
        self.assertEqual(clues[0]['first_observed_date'], '2026-10-05')
        self.assertEqual(clues[0]['presence_status'], 'not_observed_in_current_canonical')
        self.assertEqual(len(queries['observations']['rows']), 4)


if __name__ == '__main__':
    unittest.main()
