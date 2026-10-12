from copy import deepcopy
import unittest
from unittest.mock import patch

from pdd_monitor import warehouse_new_clues as clues_module
from pdd_monitor.warehouse_new_clues import build_new_clue_queries, build_new_product_clues
from pdd_monitor.warehouse_discovery import build_discovery_evidence
from tests.test_daily_warehouse import card, run


def row(number, source, name, goods=None, **extra):
    return card(number, source, goods=goods, title=name,
                **{'image_url': 'https://images.example/' + name + '.jpg', **extra})


class NewProductClueTests(unittest.TestCase):
    def build(self, runs, rows):
        before = deepcopy((runs, rows))
        result = build_new_product_clues(runs, rows)
        self.assertEqual((runs, rows), before)
        return result

    def clues(self, result, date, shop='A'):
        return [item for item in result['warehouse_new_product_clues']
                if item['shop_id'] == shop and item['date'] == date]

    def summary(self, result, date, shop='A'):
        return next(item for item in result['warehouse_new_product_summary']
                    if item['shop_id'] == shop and item['date'] == date)

    def test_initial_catalogue_and_existing_recollections_never_become_new(self):
        a, b, c = run('initial', 4), run('same-day', 4, 2), run('later', 6)
        result = self.build([c, a, b], [row(1, a, 'old'), row(2, b, 'old'), row(3, c, 'old')])
        self.assertEqual(result['warehouse_new_product_clues'], [])
        self.assertTrue(all(summary['new_clue_count'] == 0 for summary in result['warehouse_new_product_summary']))
        self.assertEqual(self.summary(result, '2026-10-06')['initial_catalogue_excluded_count'], 1)

    def test_new_clue_retains_first_card_and_latest_pointer_without_overwriting(self):
        a, b, c = run('initial', 4), run('first', 5), run('latest', 6)
        rows = [row(1, a, 'old'), row(2, b, 'new', sales=1, price_raw='¥9'),
                row(3, c, 'new', sales=20, price_raw='¥7')]
        result = self.build([a, b, c], rows)
        earlier, later = self.clues(result, '2026-10-05')[0], self.clues(result, '2026-10-06')[0]
        self.assertEqual(earlier['clue_id'], later['clue_id'])
        self.assertEqual(later['observation_id'], 2)
        self.assertEqual(later['first_observed_run_id'], 'first')
        self.assertEqual(later['first_observed_date'], '2026-10-05')
        self.assertEqual(later['sales_value'], 1)
        self.assertEqual(later['price_raw'], '¥9')
        self.assertEqual(later['latest_observation_id'], 3)
        self.assertEqual(later['current_observation_ids'], [3])
        self.assertEqual(later['basis'], 'exact_title_original_image')
        self.assertIsNone(later['listing_date'])

    def test_partial_first_anchor_survives_same_day_canonical_disappearance(self):
        a, b, c, d = run('initial', 4), run('partial-new', 5, complete=False), run('canonical', 5, 2), run('next-day', 6)
        rows = [row(1, a, 'old'), row(2, b, 'new'), row(3, c, 'old'), row(4, d, 'old')]
        result = self.build([a, b, c, d], rows)
        for date in ('2026-10-05', '2026-10-06'):
            clue = self.clues(result, date)[0]
            self.assertEqual(clue['observation_id'], 2)
            self.assertEqual(clue['latest_observation_id'], 2)
            self.assertTrue(clue['archived_anchor'])
            self.assertEqual(clue['presence_status'], 'not_observed_in_current_canonical')
            self.assertEqual(self.summary(result, date)['new_clue_count'], 1)
        self.assertFalse(self.clues(result, '2026-10-05')[0]['first_run_complete'])

    def test_old_partial_coverage_produces_candidate_not_confirmed_new(self):
        a, b = run('partial-initial', 4, complete=False), run('complete', 5)
        clue = self.clues(self.build([a, b], [row(1, a, 'old'), row(2, b, 'new')]), '2026-10-05')[0]
        self.assertEqual(clue['clue_status'], 'first_observed_candidate')
        self.assertEqual(clue['reason'], 'no_prior_complete_card_list')

    def test_original_image_change_is_a_candidate_and_repeats_once(self):
        a, b, c = run('initial', 4), run('changed', 5), run('repeat', 6)
        rows = [row(1, a, 'same'), row(2, b, 'same', image_url='https://images.example/changed.jpg'),
                row(3, c, 'same', image_url='https://images.example/changed.jpg')]
        result = self.build([a, b, c], rows)
        clue = self.clues(result, '2026-10-06')[0]
        self.assertEqual(len(self.clues(result, '2026-10-06')), 1)
        self.assertEqual(clue['status'], 'first_observed_candidate')
        self.assertEqual(clue['reason'], 'title_or_image_changed')
        self.assertEqual(clue['first_observed_date'], '2026-10-05')

    def test_reliable_id_is_not_new_after_title_or_image_change(self):
        a, b, c = run('initial', 4), run('new', 5), run('changed', 6)
        rows = [row(1, a, 'old', goods='123'), row(2, b, 'new', goods='456'),
                row(3, c, 'renamed', goods='456'), row(4, c, 'old-renamed', goods='123')]
        result = self.build([a, b, c], rows)
        clues = self.clues(result, '2026-10-06')
        self.assertEqual(len(clues), 1)
        self.assertEqual(clues[0]['observation_id'], 2)
        self.assertEqual(clues[0]['latest_observation_id'], 3)
        self.assertEqual(clues[0]['basis'], 'verified_goods_id')

    def test_new_duplicate_keys_keep_each_original_card_unresolved_without_daily_readdition(self):
        a, b, c = run('initial', 4), run('duplicates', 5), run('repeat', 6)
        rows = [row(1, a, 'old'), row(2, b, 'new'), row(3, b, 'new'),
                row(4, c, 'new'), row(5, c, 'new')]
        result = self.build([a, b, c], rows)
        clues = self.clues(result, '2026-10-06')
        self.assertEqual({clue['observation_id'] for clue in clues}, {2, 3})
        self.assertEqual(len({clue['clue_id'] for clue in clues}), 2)
        self.assertTrue(all(clue['status'] == 'identity_unresolved' for clue in clues))
        self.assertTrue(all(clue['presence_status'] == 'presence_unresolved' for clue in clues))
        self.assertEqual(self.summary(result, '2026-10-06')['new_clue_count'], 0)
        self.assertEqual(self.summary(result, '2026-10-06')['unresolved_count'], 2)

    def test_existing_duplicate_keys_are_excluded(self):
        a, b = run('initial', 4), run('repeat', 5)
        result = self.build([a, b], [row(1, a, 'old'), row(2, a, 'old'), row(3, b, 'old')])
        self.assertEqual(result['warehouse_new_product_clues'], [])

    def test_conflicting_known_id_same_old_image_is_not_a_new_claim(self):
        a, b = run('initial', 4), run('conflict', 5)
        result = self.build([a, b], [row(1, a, 'same', goods='123'), row(2, b, 'same', goods='456')])
        self.assertEqual(result['warehouse_new_product_clues'], [])

    def test_shop_isolation_initial_in_other_shop_and_same_clue_ids_are_distinct(self):
        a, b, c, d = run('A-old', 4), run('A-new', 5), run('B-old', 4, shop='B'), run('B-new', 5, shop='B')
        rows = [row(1, a, 'old'), row(2, b, 'new'), row(3, c, 'old'), row(4, d, 'new')]
        result = self.build([a, b, c, d], rows)
        left, right = self.clues(result, '2026-10-05'), self.clues(result, '2026-10-05', 'B')
        self.assertEqual([clue['observation_id'] for clue in left], [2])
        self.assertEqual([clue['observation_id'] for clue in right], [4])
        self.assertNotEqual(left[0]['clue_id'], right[0]['clue_id'])
        with self.assertRaisesRegex(ValueError, 'shop differs'):
            build_new_product_clues([a], [row(1, a, 'old', shop_id='B')])

    def test_cutoff_reuses_no_future_latest_image_or_value(self):
        a, b, c = run('initial', 4), run('first', 5), run('future', 6)
        rows = [row(1, a, 'old'), row(2, b, 'new', goods='456', sales=1),
                row(3, c, 'future-name', goods='456', sales=999)]
        result = self.build([a, b, c], rows)
        earlier = self.clues(result, '2026-10-05')[0]
        self.assertEqual(earlier['latest_observation_id'], 2)
        self.assertEqual(earlier['latest_seen_date'], '2026-10-05')
        self.assertEqual(earlier['current_run_id'], 'first')
        self.assertEqual(earlier['sales_value'], 1)
        self.assertEqual(self.summary(result, '2026-10-05')['first_observed_today_count'], 1)
        self.assertEqual(self.summary(result, '2026-10-06')['first_observed_today_count'], 0)

    def test_latest_interest_points_to_exact_original_card_without_future_leak(self):
        a, b, c = run('initial', 4), run('first', 5), run('latest', 6)
        rows = [row(1, a, 'old'), row(2, b, 'new', want_pin_raw='3人想拼', want_pin_value=3,
                                   want_pin_precision='exact_display', want_pin_unit='人', want_pin_source='dedicated_card_interest'),
                row(3, c, 'new', want_pin_raw='9人想拼', want_pin_value=9,
                    want_pin_precision='exact_display', want_pin_unit='人', want_pin_source='dedicated_card_interest')]
        result = self.build([a, b, c], rows)
        earlier, later = self.clues(result, '2026-10-05')[0], self.clues(result, '2026-10-06')[0]
        self.assertEqual(earlier['want_pin_value'], 3)
        self.assertEqual(earlier['want_pin_observation_id'], 2)
        self.assertEqual(later['want_pin_value'], 9)
        self.assertEqual(later['want_pin_observation_id'], 3)
        self.assertEqual(later['observation_id'], 2)

    def test_latest_duplicate_weak_matches_do_not_choose_arbitrary_card_interest(self):
        a, b, c = run('initial', 4), run('first', 5), run('ambiguous', 6)
        def interest(value):
            return dict(want_pin_raw=f'{value}人想拼', want_pin_value=value,
                        want_pin_precision='exact_display', want_pin_unit='人',
                        want_pin_source='dedicated_card_interest')
        rows = [row(1, a, 'old'), row(2, b, 'new', **interest(3)),
                row(3, c, 'new', **interest(9)), row(4, c, 'new', **interest(99))]
        result = self.build([a, b, c], rows)
        earlier, later = self.clues(result, '2026-10-05')[0], self.clues(result, '2026-10-06')[0]
        self.assertEqual(earlier['want_pin_value'], 3)
        self.assertEqual(earlier['latest_observation_id'], 2)
        self.assertEqual(earlier['latest_observation_ids'], [2])
        self.assertEqual(earlier['presence_status'], 'current_canonical')
        self.assertEqual(later['clue_id'], earlier['clue_id'])
        self.assertEqual(later['observation_id'], 2)
        self.assertEqual(later['latest_observation_ids'], [3, 4])
        self.assertEqual(later['current_observation_ids'], [3, 4])
        self.assertEqual(later['latest_seen_date'], '2026-10-06')
        self.assertEqual(later['latest_run_id'], 'ambiguous')
        self.assertEqual(later['presence_status'], 'presence_unresolved')
        self.assertIsNone(later['latest_observation_id'])
        self.assertIsNone(later['want_pin_observation_id'])
        self.assertEqual(later['want_pin_precision'], 'ambiguous_identity')
        for field in ('want_pin_raw', 'want_pin_value', 'want_pin_unit', 'want_pin_source'):
            self.assertIsNone(later[field])
        self.assertEqual(self.summary(result, '2026-10-06')['current_canonical_count'], 0)

    def test_future_overlapping_windows_do_not_poison_earlier_cutoff(self):
        a, b, c = run('initial', 4), run('first', 5, 14), run('overlap-next-date', 5, 16)
        c['observed_from'] = b['observed_from']
        rows = [row(1, a, 'old'), row(2, b, 'new'), row(3, c, 'new')]
        discovery = build_discovery_evidence([a, b, c], rows)
        result = build_new_product_clues([a, b, c], rows, discovery=discovery)
        earlier = self.clues(result, '2026-10-05')[0]
        self.assertEqual(earlier['status'], 'first_observed_after_complete')
        later = self.clues(result, '2026-10-06')[0]
        self.assertEqual(later['clue_id'], earlier['clue_id'])
        self.assertEqual(later['status'], 'identity_unresolved')

    def prefix_reference(self, runs, rows):
        # Reference is the former independent per-shop/cutoff discovery call.
        # The clue projection itself remains identical, not duplicated in tests.
        with patch.object(clues_module, '_prefix_discovery',
                side_effect=lambda selected, future, selected_rows, full, times:
                    build_discovery_evidence(selected, selected_rows)):
            return build_new_product_clues(runs, rows)

    def test_nonoverlapping_cutoffs_reuse_one_discovery_and_match_independent_prefixes(self):
        runs, rows = [], []
        for shop in ('A', 'B', 'C'):
            a, b, c = (run(shop + suffix, day, shop=shop)
                       for suffix, day in (('-initial', 4), ('-new', 5), ('-later', 6)))
            first = len(rows) + 1
            runs.extend((c, a, b))
            rows.extend((row(first, a, 'old'), row(first + 1, b, 'new', goods='456'),
                         row(first + 2, c, 'renamed', goods='456')))
        original = deepcopy((runs, rows))
        expected = self.prefix_reference(runs, rows)
        with patch.object(clues_module, 'build_discovery_evidence', wraps=build_discovery_evidence) as discovery:
            actual = build_new_product_clues(runs, rows)
        self.assertEqual(expected, actual)
        self.assertEqual(1, discovery.call_count)
        supplied = build_discovery_evidence(runs, rows)
        with patch.object(clues_module, 'build_discovery_evidence', wraps=build_discovery_evidence) as discovery:
            self.assertEqual(expected, build_new_product_clues(runs, rows, discovery=supplied))
        self.assertEqual(0, discovery.call_count)
        self.assertEqual(original, (runs, rows))

    def test_future_conflicting_goods_and_weak_keys_do_not_change_prior_cutoff(self):
        a, b, c = run('initial', 4), run('first', 5), run('future-conflict', 6)
        rows = [row(1, a, 'old', goods='100'), row(2, b, 'new', goods='456'),
                row(3, b, 'weak-new'), row(4, c, 'new', goods='789'),
                row(5, c, 'weak-new'), row(6, c, 'weak-new')]
        expected = self.prefix_reference([a, b, c], rows)
        actual = self.build([a, b, c], rows)
        self.assertEqual(expected, actual)
        historical = self.clues(actual, '2026-10-05')
        self.assertEqual({item['observation_id'] for item in historical}, {2, 3})
        self.assertTrue(all(item['status'] == 'first_observed_after_complete' for item in historical))
        self.assertTrue(all(item['latest_run_id'] == 'first' for item in historical))

    def test_equal_window_endpoints_use_independent_prefix_without_future_poison(self):
        a, b, c = run('initial', 4), run('first', 5), run('future-touching', 6)
        c['observed_from'] = b['observed_to']
        rows = [row(1, a, 'old'), row(2, b, 'new', goods='456'), row(3, c, 'renamed', goods='456')]
        expected = self.prefix_reference([a, b, c], rows)
        with patch.object(clues_module, 'build_discovery_evidence', wraps=build_discovery_evidence) as discovery:
            actual = self.build([a, b, c], rows)
        self.assertEqual(expected, actual)
        self.assertEqual(2, discovery.call_count, 'full evidence plus affected historical cutoff')
        self.assertEqual(self.clues(actual, '2026-10-05')[0]['status'], 'first_observed_after_complete')
        self.assertEqual(self.clues(actual, '2026-10-06')[0]['status'], 'identity_unresolved')

    def test_cross_date_interleaved_window_preserves_all_original_cutoff_fields(self):
        a, b, c = run('initial', 4), run('first', 5, 14), run('future-long', 5, 16)
        c['observed_from'] = a['observed_from']
        d = run('other-shop', 6, shop='B')
        rows = [row(1, a, 'old'), row(2, b, 'new'), row(3, c, 'new'), row(4, d, 'new')]
        self.assertEqual(self.prefix_reference([a, b, c, d], rows), self.build([a, b, c, d], rows))

    def test_missing_keys_retained_only_as_independent_review_cards(self):
        a, b = run('initial', 4), run('unidentified', 5)
        result = self.build([a, b], [row(1, a, 'old'), row(2, b, 'unidentified', image_url=None)])
        clue = self.clues(result, '2026-10-05')[0]
        self.assertEqual(clue['status'], 'identity_unresolved')
        self.assertEqual(clue['reason'], 'missing_identity_clue')
        self.assertIsNone(clue['image_url'])
        self.assertEqual(self.summary(result, '2026-10-05')['new_clue_count'], 0)

    def test_invalid_card_time_exposed_unknown_run_time_fails_closed(self):
        a, b = run('initial', 4), run('later', 5)
        clue = self.clues(self.build([a, b], [row(1, a, 'old'), row(2, b, 'new', observed_at='unknown')]), '2026-10-05')[0]
        self.assertEqual(clue['first_time_status'], 'time_unverified')
        self.assertEqual(clue['first_observed_date'], '2026-10-05')
        invalid = deepcopy(b)
        invalid['observed_to'] = None
        with self.assertRaisesRegex(ValueError, 'Invalid observation window'):
            build_new_product_clues([a, invalid], [])

    def test_missing_card_read_time_uses_only_recorded_run_window(self):
        a, b = run('initial', 4), run('later', 5)
        clue = self.clues(self.build([a, b], [row(1, a, 'old'), row(2, b, 'new', observed_at=None,
                                                                                observed_at_precision='unknown')]), '2026-10-05')[0]
        self.assertEqual(clue['first_time_status'], 'run_window_only')
        self.assertEqual(clue['first_time_basis'], 'observation_window')
        self.assertIsNone(clue['observed_at'])

    def test_beijing_archive_date_not_utc_or_invented_listing_date(self):
        a, b = run('initial', 4, 14), run('new', 4, 16)
        clue = self.clues(self.build([a, b], [row(1, a, 'old'), row(2, b, 'new')]), '2026-10-05')[0]
        self.assertEqual(clue['first_observed_date'], '2026-10-05')
        self.assertIsNone(clue['listing_date'])

    def test_empty_input_and_duplicate_ids_fail_closed(self):
        self.assertEqual(build_new_product_clues([], []), {'warehouse_new_product_clues': [], 'warehouse_new_product_summary': []})
        a = run('initial', 4)
        with self.assertRaisesRegex(ValueError, 'Duplicate run'):
            build_new_product_clues([a, a], [])
        with self.assertRaisesRegex(ValueError, 'Duplicate observation'):
            build_new_product_clues([a], [row(1, a, 'x'), row(1, a, 'y')])
        with self.assertRaisesRegex(ValueError, 'without source run'):
            build_new_product_clues([], [row(1, a, 'x')])

    def test_query_lineage_fields_and_input_are_preserved(self):
        a, b = run('initial', 4), run('new', 5)
        queries = {'runs': {'rows': [a, b], 'source': {'sql': 'SYNTHETIC RUNS'}},
                   'observations': {'rows': [row(1, a, 'old'), row(2, b, 'new', asset_sha256='a' * 64,
                                              image_content_status='verified_local', want_pin_value=5, want_pin_raw='5人想拼')],
                                    'source': {'sql': 'SYNTHETIC OBSERVATIONS', 'files': []}}}
        before = deepcopy(queries)
        result = build_new_clue_queries(queries)
        self.assertEqual(queries, before)
        self.assertEqual(set(result), {'warehouse_new_product_clues', 'warehouse_new_product_summary'})
        clue = result['warehouse_new_product_clues']['rows'][0]
        self.assertEqual(clue['asset_sha256'], 'a' * 64)
        self.assertEqual(clue['want_pin_value'], 5)
        for query in result.values():
            self.assertEqual(query['source']['classification'], 'derived')
            self.assertTrue(any(path.endswith('warehouse_new_clues.py') for path in query['source']['files']))
            self.assertTrue(any('不是实际上架' in caveat for caveat in query['source']['caveats']))
            self.assertIn('methods', query)


if __name__ == '__main__':
    unittest.main()
