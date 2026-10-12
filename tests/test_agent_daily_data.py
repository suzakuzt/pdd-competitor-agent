"""Daily multi-shop evidence tests use isolated reviewed facts, never production."""
from copy import deepcopy
from datetime import datetime
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_daily_data import build_daily_evidence
from pdd_monitor.agent_insights import shop_brief
from pdd_monitor.agent_query import AgentQuery


A, B, C, D = ['shop_' + str(number) * 24 for number in range(1, 5)]
ANIME = 'category_' + 'a' * 24
NOW = '2026-10-11T12:00:00+08:00'


def fixture(count=2, extra=False):
    directory = {'status': 'ok', 'management_revision': 3,
                 'shop_categories': [{'id': ANIME, 'label': '二次元'}], 'targets': []}
    verified, runs, cards = {}, [], []
    scope = [A, B, C, D] if extra else [A, B, C]
    for number, sid in enumerate(scope, 1):
        name = f'测试店{number}'
        directory['targets'].append({'shop_id': sid, 'target_id': 'target_' + str(number) * 24,
                                     'management_key': sid, 'shop_category': ANIME,
                                     'display_name': name, 'observed_shop_name': name, 'run_count': 1})
        verified[sid] = {'shop_id': sid, 'shop_name': name, 'categories': {ANIME}}
        if sid == C and not extra:
            continue
        for day in (9, 10, 11):
            rid = f'run_{number}_{day}'
            runs.append({'run_id': rid, 'shop_id': sid, 'shop_name': name, 'status': 'complete',
                         'end_boundary_observed': True, 'observed_from': f'2026-10-{day:02d}T10:00:00+08:00',
                         'observed_to': f'2026-10-{day:02d}T10:10:00+08:00', 'snapshot_sha256': 'e' * 64})
            for index in range(1, count + 1):
                value = (5, 10, 40)[day - 9] if index == 1 else 1000 + day * index
                cards.append({'observation_id': number * 10000 + day * 100 + index, 'run_id': rid,
                              'view_order': index, 'title': f'商品{index}', 'goods_id': str(index),
                              'identity_status': 'unique_goods_id', 'sales_value': value,
                              'sales_raw': f'已拼{value}件', 'sales_label': '已拼', 'sales_unit': '件',
                              'sales_precision': 'exact_display',
                              'observed_at': f'2026-10-{day:02d}T10:05:00+08:00',
                              'observed_at_precision': 'card_read', 'price_raw': '¥9.9',
                              'image_url': f'https://example.test/shop{number}/{index}.png',
                              'image_status': 'saved', 'image_content_status': 'verified_local',
                              'asset_sha256': 'a' * 64})
    snapshot = {'id': 'daily-test', 'generatedAt': NOW,
                'queries': {'runs': {'rows': runs}, 'observations': {'rows': cards},
                            'image_assets': {'rows': [{'sha256': 'a' * 64, 'integrity_status': 'verified_local'}]}}}
    service = SimpleNamespace(operations=SimpleNamespace(catalog=Mock(side_effect=lambda: (deepcopy(directory), deepcopy(verified)))))
    return service, directory, verified, snapshot


def query_service(service, snapshot):
    query = AgentQuery(snapshot, source_sha256='f' * 64)
    service.query = Mock(return_value=query)
    return query


def card(snapshot, shop_number, day, index=1):
    oid = shop_number * 10000 + day * 100 + index
    return next(row for row in snapshot['queries']['observations']['rows'] if row['observation_id'] == oid)


def remove_day(snapshot, number, day):
    rid = f'run_{number}_{day}'
    for name in ('runs', 'observations'):
        snapshot['queries'][name]['rows'] = [row for row in snapshot['queries'][name]['rows'] if row['run_id'] != rid]


class DailyEvidenceTests(unittest.TestCase):
    def test_all_shops_covered_source_bound_and_growth_not_cumulative(self):
        service, _, _, snapshot = fixture()
        query = query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B, C], now=NOW)
        self.assertEqual([row['shop_id'] for row in result['shops']], [A, B, C])
        self.assertEqual(result['coverage']['shops'], 3)
        self.assertEqual(result['coverage']['today_complete'], 2)
        self.assertEqual(result['coverage']['missing_today'], 1)
        self.assertEqual(result['coverage']['yesterday_comparable'], 2)
        self.assertEqual(result['date'], '2026-10-11')
        self.assertEqual(result['snapshot'], query._snapshot)
        self.assertEqual(service.query.call_count, 1)
        first = result['candidates'][0]
        self.assertEqual(first['observation_id'], 11101)
        self.assertEqual((first['previous_value'], first['current_value'], first['delta']), (10, 40, 30))
        self.assertEqual(first['growth']['growth_rate'], 3.)
        self.assertEqual(first['growth']['from_date'], '2026-10-10')
        self.assertEqual(first['card'], first['anchor_card'])
        self.assertEqual(first['candidate_key'], A + '|run_1_11|11101')
        self.assertFalse(first['same_sku_verified'])
        self.assertFalse(result['website_collection_performed'])
        self.assertFalse(result['business_data_written'])
        self.assertEqual(result['shops'][0]['latest_date'], '2026-10-11')

    def test_usable_no_growth_yesterday_does_not_borrow_old_positive_growth(self):
        service, _, _, snapshot = fixture()
        for index in (1, 2):
            current, previous = card(snapshot, 1, 11, index), card(snapshot, 1, 10, index)
            current.update(sales_value=previous['sales_value'], sales_raw=previous['sales_raw'])
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['shops'][0]['selected_comparison']['key'], 'previous')
        self.assertEqual(result['shops'][0]['selected_comparison']['state'], 'no_growth')
        self.assertEqual(result['shops'][0]['metrics'][-1]['value'], 0)
        self.assertGreater(next(c for c in result['shops'][0]['comparisons'] if c['key'] == 'day_before')['growth_count'], 0)

    def test_missing_yesterday_uses_previous_complete_date_not_fake_yesterday(self):
        service, _, _, snapshot = fixture()
        remove_day(snapshot, 1, 10)
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        selected = result['shops'][0]['selected_comparison']
        self.assertEqual((selected['key'], selected['from_date'], selected['to_date']), ('previous', '2026-10-09', '2026-10-11'))
        self.assertEqual(selected['comparison_days'], 2)
        self.assertTrue(selected['fallback_used'])
        self.assertEqual(result['coverage']['previous_comparable'], 1)
        self.assertEqual(result['coverage']['yesterday_comparable'], 0)
        self.assertEqual(result['coverage']['day_before_comparable'], 1)
        self.assertEqual(result['candidates'][0]['comparison'], 'previous')
        self.assertEqual(result['candidates'][0]['daily_delta'], 17.5)
        self.assertEqual(result['candidates'][0]['delta'], 35)

    def test_stale_snapshot_is_clearly_old_interval_and_today_missing(self):
        service, _, _, snapshot = fixture()
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now='2026-10-14T12:00:00+08:00')
        self.assertEqual(result['date'], '2026-10-14')
        self.assertEqual(result['coverage']['today_complete'], 0)
        self.assertEqual(result['coverage']['recent_only_shop_ids'], [A, B])
        self.assertTrue(all(row['comparison'] == 'recent' and row['to_date'] == '2026-10-11' for row in result['candidates']))
        self.assertEqual(result['shops'][0]['date'], '2026-10-11')
        yesterday = next(row for row in result['shops'][0]['comparisons'] if row['key'] == 'yesterday')
        self.assertEqual(yesterday['state'], 'missing_today')
        self.assertTrue(result['shops'][0]['needs_data'])

    def test_future_runs_excluded_and_beijing_day_uses_actual_clock(self):
        service, _, _, snapshot = fixture()
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now='2026-10-10T17:00:00Z')
        self.assertEqual(result['date'], '2026-10-11')
        self.assertEqual(result['shops'][0]['latest_date'], '2026-10-10')
        self.assertEqual(result['coverage']['today_complete'], 0)
        self.assertNotIn('run_1_11', result['shops'][0]['run_ids'])
        self.assertTrue(all(row['run_id'] == 'run_1_10' for row in result['candidates']))

    def test_partial_today_does_not_replace_complete_or_create_fake_growth(self):
        service, _, _, snapshot = fixture()
        current = next(row for row in snapshot['queries']['runs']['rows'] if row['run_id'] == 'run_1_11')
        current.update(status='partial', end_boundary_observed=False)
        card(snapshot, 1, 11).update(sales_value=999999, sales_raw='已拼999999件')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        self.assertTrue(result['shops'][0]['freshness']['latest_partial'])
        self.assertFalse(result['shops'][0]['freshness']['today_complete'])
        self.assertEqual(result['shops'][0]['selected_comparison']['key'], 'recent')
        self.assertTrue(all(row['run_id'] == 'run_1_10' for row in result['candidates']))

    def test_all_partial_and_no_snapshot_shop_stay_unknown_not_zero(self):
        service, _, _, snapshot = fixture()
        for run in snapshot['queries']['runs']['rows']:
            run.update(status='partial', end_boundary_observed=False)
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, C], now=NOW)
        self.assertEqual(result['candidates'], [])
        self.assertIsNone(result['shops'][0]['selected_comparison'])
        self.assertEqual(result['shops'][0]['metrics'][0]['value'], '待采集')
        self.assertEqual(result['shops'][1]['status'], 'no_reviewed_records')
        self.assertIsNone(result['shops'][1]['date'])
        self.assertEqual(result['shops'][1]['metrics'], [])
        self.assertEqual(result['coverage']['not_comparable_shop_ids'], [A, C])

    def test_provisional_identity_separate_from_verified_candidates(self):
        service, _, _, snapshot = fixture()
        for row in snapshot['queries']['observations']['rows']:
            if row['run_id'].startswith('run_2_'):
                row.update(goods_id=None, identity_status='unknown_no_goods_id')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now=NOW)
        self.assertTrue(result['candidates'])
        self.assertTrue(result['provisional_candidates'])
        self.assertTrue(all(row['shop_id'] == A and row['identity_confirmed'] for row in result['candidates']))
        self.assertTrue(all(row['shop_id'] == B and not row['identity_confirmed'] and row['basis'] == 'provisional_title_image'
                            for row in result['provisional_candidates']))
        self.assertEqual(result['shops'][1]['provisional_candidate_count'], 2)

    def test_different_periods_are_not_a_global_delta_ranking(self):
        service, _, _, snapshot = fixture()
        remove_day(snapshot, 2, 10)
        card(snapshot, 2, 11).update(sales_value=1000, sales_raw='已拼1000件')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now=NOW)
        firsts = [row for row in result['candidates'] if row['rank_in_group'] == 1]
        self.assertEqual(len(firsts), 2)
        self.assertEqual([row['comparison'] for row in firsts], ['previous', 'previous'])
        self.assertEqual([row['comparison_days'] for row in firsts], [2, 1])
        self.assertEqual([row['shop_id'] for row in firsts], [B, A])
        self.assertGreater(firsts[0]['delta'], firsts[1]['delta'])
        self.assertNotEqual(firsts[0]['comparison_group_id'], firsts[1]['comparison_group_id'])
        self.assertNotIn('global_rank', firsts[0])
        self.assertTrue(all(row['ranking_scope'] == 'this_interval_only' for row in result['comparison_groups']))

    def test_same_calendar_dates_different_observation_endpoints_stay_separate(self):
        service, _, _, snapshot = fixture()
        for run in snapshot['queries']['runs']['rows']:
            if run['shop_id'] == B:
                run['observed_from'] = run['observed_from'].replace('T10:00', 'T11:00')
                run['observed_to'] = run['observed_to'].replace('T10:10', 'T11:10')
        for row in snapshot['queries']['observations']['rows']:
            if row['run_id'].startswith('run_2_'):
                row['observed_at'] = row['observed_at'].replace('T10:05', 'T11:05')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now=NOW)
        self.assertEqual(len(result['comparison_groups']), 2)
        self.assertEqual([row['shop_ids'] for row in result['comparison_groups']], [[A], [B]])

    def test_budget_preserves_full_shop_coverage_and_no_candidate_duplicates(self):
        service, _, _, snapshot = fixture(count=7, extra=True)
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B, C, D], now=NOW, limit_per_shop=5)
        rows = result['candidates'] + result['provisional_candidates']
        self.assertEqual(len(rows), 15)
        self.assertEqual(len({row['candidate_key'] for row in rows}), len(rows))
        self.assertEqual(len(result['shops']), 4)
        self.assertEqual(result['candidate_population'], 28)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['coverage']['covered_shops'], 4)
        self.assertEqual(result['comparison_groups'][0]['candidate_population'], 28)
        self.assertEqual(result['comparison_groups'][0]['sampled_candidate_count'], 20)
        self.assertEqual(result['comparison_groups'][0]['displayed_candidate_count'], 15)

    def test_rapid_growth_below_delta_top_five_is_kept_from_bounded_twenty_pool(self):
        service, _, _, snapshot = fixture(count=7)
        for index in range(1, 8):
            previous = 20 if index == 6 else 1000
            delta = 15 if index == 6 else 120 - index * 10 if index <= 5 else 1
            card(snapshot, 1, 10, index).update(sales_value=previous, sales_raw=f'已拼{previous}件')
            card(snapshot, 1, 11, index).update(sales_value=previous + delta, sales_raw=f'已拼{previous + delta}件')
        query = query_service(service, snapshot)
        original = shop_brief(query, A, now=NOW, comparison='yesterday', limit=5)
        self.assertNotIn(11106, original['observation_ids'])
        with patch('pdd_monitor.agent_daily_data.shop_brief', wraps=shop_brief) as insight:
            result = build_daily_evidence(service, [A], now=NOW)
        self.assertEqual(insight.call_args.kwargs['limit'], 20)
        first = result['candidates'][0]
        self.assertEqual(first['observation_id'], 11106)
        self.assertTrue(first['rapid_growth'])
        self.assertTrue(first['growth']['rapid_growth'])
        self.assertEqual(first['delta'], 15)
        self.assertEqual(len(result['candidates']), 5)
        self.assertEqual(result['candidate_population'], 7)
        self.assertEqual(result['shops'][0]['selected_comparison']['rapid_count'], 1)
        self.assertEqual(result['shops'][0]['source_sampled_count'], 7)
        self.assertEqual(result['shops'][0]['selected_candidate_count'], 5)
        self.assertTrue(result['truncated'])

    def test_four_real_intervals_rotate_and_show_multiple_shops_without_global_delta_rank(self):
        service, _, _, snapshot = fixture(count=6, extra=True)
        for number, sid in enumerate((A, B, C, D), 1):
            hour = number + 7
            for run in snapshot['queries']['runs']['rows']:
                if run['shop_id'] == sid:
                    run['observed_from'] = run['observed_from'].replace('T10:00', f'T{hour:02d}:00')
                    run['observed_to'] = run['observed_to'].replace('T10:10', f'T{hour:02d}:10')
            for row in snapshot['queries']['observations']['rows']:
                if row['run_id'].startswith(f'run_{number}_'):
                    row['observed_at'] = row['observed_at'].replace('T10:05', f'T{hour:02d}:05')
        card(snapshot, 4, 11).update(sales_value=1000, sales_raw='已拼1000件')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B, C, D], now=NOW)
        self.assertEqual(len(result['comparison_groups']), 4)
        rows = result['candidates']
        self.assertEqual(len(rows), 15)
        self.assertEqual([row['shop_id'] for row in rows[:4]], [A, B, C, D])
        self.assertEqual(len({row['shop_id'] for row in rows[:3]}), 3)
        self.assertEqual([row['rank_in_group'] for row in rows[:8]], [1, 1, 1, 1, 2, 2, 2, 2])
        self.assertGreater(rows[3]['delta'], rows[0]['delta'])
        self.assertEqual([row['display_order'] for row in rows], list(range(1, 16)))
        self.assertEqual({row['shop_id'] for row in rows}, {A, B, C, D})
        self.assertEqual(result['candidate_population'], 24)
        self.assertEqual(sum(group['source_sampled_count'] for group in result['comparison_groups']), 24)
        self.assertEqual(sum(group['sampled_candidate_count'] for group in result['comparison_groups']), 20)
        self.assertEqual(sum(group['displayed_candidate_count'] for group in result['comparison_groups']), 15)
        self.assertTrue(all(group['candidate_population'] == 6 for group in result['comparison_groups']))

    def test_unreturned_rapid_beyond_twenty_is_not_claimed_to_be_displayed(self):
        service, _, _, snapshot = fixture(count=22)
        for index in range(1, 23):
            previous = 20 if index == 21 else 1000
            delta = 15 if index == 21 else 150 - index * 2 if index <= 20 else 1
            card(snapshot, 1, 10, index).update(sales_value=previous, sales_raw=f'已拼{previous}件')
            card(snapshot, 1, 11, index).update(sales_value=previous + delta, sales_raw=f'已拼{previous + delta}件')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        self.assertEqual(result['shops'][0]['selected_comparison']['rapid_count'], 1)
        self.assertEqual(result['candidate_population'], 22)
        self.assertEqual(result['shops'][0]['source_sampled_count'], 20)
        self.assertEqual(result['comparison_groups'][0]['sampled_candidate_count'], 5)
        self.assertFalse(any(row['rapid_growth'] for row in result['candidates']))
        self.assertNotIn(11121, [row['observation_id'] for row in result['candidates']])
        self.assertEqual(result['source_candidate_limit'], 20)
        self.assertIn('不代表全部快速增长项已展示', result['sampling_note'])
        self.assertTrue(result['truncated'])

    def test_provisional_rapid_growth_stays_separate_after_confirmed_channel(self):
        service, _, _, snapshot = fixture(count=2)
        for row in snapshot['queries']['observations']['rows']:
            if row['run_id'].startswith('run_2_'):
                row.update(goods_id=None, identity_status='unknown_no_goods_id')
        card(snapshot, 2, 11).update(sales_value=1000, sales_raw='已拼1000件')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now=NOW)
        confirmed, provisional = result['candidates'], result['provisional_candidates']
        self.assertTrue(confirmed)
        self.assertTrue(provisional)
        self.assertTrue(all(row['identity_confirmed'] for row in confirmed))
        self.assertTrue(all(not row['identity_confirmed'] for row in provisional))
        self.assertGreater(provisional[0]['delta'], confirmed[0]['delta'])
        self.assertGreater(provisional[0]['display_order'], confirmed[-1]['display_order'])

    def test_identical_goods_title_and_image_across_shops_are_not_merged(self):
        service, _, _, snapshot = fixture()
        for row in snapshot['queries']['observations']['rows']:
            row['image_url'] = f"https://example.test/common/{row['goods_id']}.png"
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now=NOW)
        first_goods = [row for row in result['candidates'] if row['anchor_card']['goods_id'] == '1']
        self.assertEqual(len(first_goods), 2)
        self.assertEqual({row['shop_id'] for row in first_goods}, {A, B})
        self.assertNotEqual(first_goods[0]['candidate_key'], first_goods[1]['candidate_key'])
        self.assertNotIn('total_sales', result)
        self.assertNotIn('summed_sales', result)

    def test_duplicate_identity_and_unknown_or_negative_sales_do_not_gain_growth(self):
        service, _, _, snapshot = fixture()
        snapshot['queries']['observations']['rows'].append(dict(card(snapshot, 1, 10), observation_id=88000))
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        self.assertNotIn(11101, [row['observation_id'] for row in result['candidates']])
        service, _, _, snapshot = fixture()
        card(snapshot, 1, 11).update(sales_value=1, sales_raw='已拼1件')
        card(snapshot, 1, 11, 2).update(sales_precision='non_exact_or_unparsed')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['provisional_candidates'], [])
        yesterday = next(row for row in result['shops'][0]['comparisons'] if row['key'] == 'yesterday')
        self.assertEqual(yesterday['gaps']['negative_anomaly'], 1)
        self.assertEqual(yesterday['gaps']['sales_not_comparable'], 1)

    def test_shared_sha_without_original_image_provenance_is_not_identity(self):
        service, _, _, snapshot = fixture()
        for row in snapshot['queries']['observations']['rows']:
            row.update(goods_id=None, identity_status='unknown_no_goods_id',
                       image_url=f"https://example.test/{row['observation_id']}.png")
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A, B], now=NOW)
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['provisional_candidates'], [])
        self.assertEqual(result['coverage']['not_comparable_shop_ids'], [A, B])

    def test_zero_baseline_has_no_infinite_rate_or_invented_cost(self):
        service, _, _, snapshot = fixture()
        card(snapshot, 1, 10).update(sales_value=0, sales_raw='已拼0件')
        query_service(service, snapshot)
        result = build_daily_evidence(service, [A], now=NOW)
        candidate = result['candidates'][0]
        self.assertTrue(candidate['zero_baseline'])
        self.assertIsNone(candidate['growth_rate'])
        self.assertEqual(candidate['cost_status'], 'unknown')
        self.assertIsNone(candidate['purchase_cost'])
        self.assertIsNone(candidate['margin'])
        self.assertEqual(candidate['anchor_card']['price_raw'], '¥9.9')
        json.dumps(result, allow_nan=False)

    def test_deleted_unknown_conflicting_unverified_scope_fails_before_query(self):
        cases = ('deleted', 'unknown', 'category_conflict', 'unverified')
        for mode in cases:
            with self.subTest(mode=mode):
                service, directory, verified, snapshot = fixture()
                query_service(service, snapshot)
                ids = [A]
                if mode == 'deleted':
                    directory['targets'][0]['is_deleted'] = True
                elif mode == 'unknown':
                    ids = [D]
                elif mode == 'category_conflict':
                    directory['targets'].append(dict(directory['targets'][0], target_id='target_' + 'f' * 24,
                                                      shop_category='unclassified'))
                else:
                    del verified[A]
                with self.assertRaises(ValueError):
                    build_daily_evidence(service, ids, now=NOW)
                service.query.assert_not_called()

    def test_invalid_inputs_rejected_without_implicit_current_shop(self):
        service, _, _, snapshot = fixture()
        query_service(service, snapshot)
        for ids, kwargs in ((None, {}), ([], {}), ([A, A], {}), ('二次元', {}), (['测试店1'], {}),
                            ([A], {'limit_per_shop': True}), ([A], {'limit_per_shop': 0}),
                            ([A], {'limit_per_shop': 21}), ([A], {'now': datetime(2026, 10, 11)})):
            with self.subTest(ids=ids, kwargs=kwargs), self.assertRaises(ValueError):
                build_daily_evidence(service, ids, **({'now': NOW} | kwargs))
        service.query.assert_not_called()

    def test_cross_shop_card_cannot_borrow_valid_identity_or_period(self):
        service, _, _, snapshot = fixture()
        query = query_service(service, snapshot)
        brief = shop_brief(query, A, now=NOW)
        selected = next(row for row in brief['comparisons'] if row['key'] == 'previous')
        selected['rows'][0]['anchor_card']['shop_id'] = B
        with patch('pdd_monitor.agent_daily_data.shop_brief', return_value=brief), self.assertRaises(ValueError):
            build_daily_evidence(service, [A], now=NOW)

    def test_read_only_results_are_independent_copies(self):
        service, directory, _, snapshot = fixture()
        query = query_service(service, snapshot)
        before = deepcopy((query._cards, query._runs, query._snapshot, directory))
        with patch('builtins.open', side_effect=AssertionError('unexpected file write/read')), \
                patch('sqlite3.connect', side_effect=AssertionError('unexpected database access')), \
                patch('socket.create_connection', side_effect=AssertionError('unexpected network')):
            result = build_daily_evidence(service, [A, B], now=NOW)
        result['candidates'][0]['anchor_card']['title'] = 'changed'
        result['candidates'][0]['card']['title'] = 'changed again'
        result['snapshot']['sha256'] = 'changed'
        result['shops'][0]['current_category']['label'] = 'changed'
        self.assertEqual((query._cards, query._runs, query._snapshot, directory), before)


if __name__ == '__main__':
    unittest.main()
