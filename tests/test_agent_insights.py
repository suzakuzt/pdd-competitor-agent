"""Assistant brief contracts with synthetic evidence; never use live collection."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch

from pdd_monitor.agent_insights import shop_brief
from pdd_monitor.agent_query import AgentQuery


NOW = '2026-10-11T12:00:00+08:00'


def fixture():
    runs, cards = [], []
    for day, values in ((9, (5, 50, 500)), (10, (10, 80, 800)), (11, (40, 90, 800))):
        rid = f'a-{day}'
        runs.append(dict(run_id=rid, shop_id='a', shop_name='测试店A', status='complete',
                         end_boundary_observed=True, observed_from=f'2026-10-{day:02d}T10:00:00+08:00',
                         observed_to=f'2026-10-{day:02d}T10:10:00+08:00', snapshot_sha256=rid))
        for index, value in enumerate(values, 1):
            cards.append(dict(observation_id=day * 10 + index, run_id=rid, view_order=index,
                              title=f'商品{index}', goods_id=str(index), identity_status='unique_goods_id',
                              sales_value=value, sales_raw=f'已拼{value}件', sales_label='已拼', sales_unit='件',
                              sales_precision='exact_display', observed_at=f'2026-10-{day:02d}T10:05:00+08:00',
                              observed_at_precision='card_read', image_url=f'https://example.test/{index}.jpg',
                              image_content_status='verified_local', image_status='saved', asset_sha256='a' * 64))
    runs.append(dict(runs[-1], run_id='b-11', shop_id='b', shop_name='别家店'))
    cards.append(dict(cards[-1], observation_id=999, run_id='b-11', sales_value=99999))
    return dict(id='brief-test', generatedAt=NOW, queries=dict(runs=dict(rows=runs), observations=dict(rows=cards),
                    image_assets=dict(rows=[dict(sha256='a' * 64, integrity_status='verified_local')])) )


def comparisons(result):
    return {row['key']: row for row in result['comparisons']}


class AgentInsightTests(unittest.TestCase):
    def test_previous_complete_date_skips_missing_days_and_reports_true_interval(self):
        data = fixture()
        for key in ('runs', 'observations'):
            data['queries'][key]['rows'] = [r for r in data['queries'][key]['rows'] if r['run_id'] != 'a-10']
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='previous')
        period = comparisons(result)['previous']
        self.assertEqual((period['from_date'], period['to_date'], period['comparison_days']), ('2026-10-09', '2026-10-11', 2))
        self.assertTrue(period['fallback_used'])
        self.assertEqual(period['previous_run_id'], 'a-9')
        self.assertEqual(result['candidates'][0]['delta'], 300)
        self.assertEqual(result['candidates'][0]['daily_delta'], 150)
        self.assertIn('区间总增量', result['candidates'][0]['reason'])
        self.assertEqual(comparisons(result)['yesterday']['state'], 'missing_baseline')

    def test_previous_complete_date_skips_partial_baseline_and_same_day_repeats(self):
        data = fixture()
        data['queries']['runs']['rows'][1].update(status='partial', end_boundary_observed=False)
        data['queries']['runs']['rows'].append(dict(data['queries']['runs']['rows'][2], run_id='a-11-later',
            observed_from='2026-10-11T11:00:00+08:00', observed_to='2026-10-11T11:10:00+08:00'))
        data['queries']['observations']['rows'].append(dict(data['queries']['observations']['rows'][6],
            observation_id=700, run_id='a-11-later', observed_at='2026-10-11T11:05:00+08:00'))
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='previous')
        self.assertEqual(comparisons(result)['previous']['previous_run_id'], 'a-9')
        self.assertEqual(comparisons(result)['recent']['previous_run_id'], 'a-9')
        self.assertEqual(comparisons(result)['previous']['run_id'], 'a-11-later')
        self.assertNotEqual(comparisons(result)['previous']['previous_run_id'], 'b-11')

    def test_only_one_complete_date_does_not_invent_baseline(self):
        data = fixture()
        for key in ('runs', 'observations'):
            data['queries'][key]['rows'] = [r for r in data['queries'][key]['rows'] if r['run_id'] in ('a-11', 'b-11')]
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='previous')
        self.assertEqual(comparisons(result)['previous']['state'], 'missing_baseline')
        self.assertIsNone(comparisons(result)['previous']['from_date'])
        self.assertEqual(result['candidates'], [])

    def test_multi_day_total_does_not_gain_single_day_rapid_flag(self):
        data = fixture()
        for key in ('runs', 'observations'):
            data['queries'][key]['rows'] = [r for r in data['queries'][key]['rows'] if r['run_id'] != 'a-10']
        for row in data['queries']['observations']['rows']:
            if row['observation_id'] in (91, 111):
                value = 20 if row['observation_id'] == 91 else 35
                row.update(sales_value=value, sales_raw=f'已拼{value}件')
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='previous')
        row = next(row for row in result['candidates'] if row['observation_id'] == 111)
        self.assertEqual(row['delta'], 15)
        self.assertEqual(row['daily_delta'], 7.5)
        self.assertEqual(row['rapid_basis'], 'per_24h')
        self.assertFalse(row['rapid_growth'])
        for row in data['queries']['observations']['rows']:
            row.update(observed_at=None, observed_at_precision='run_window')
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='previous')
        self.assertTrue(result['candidates'])
        self.assertTrue(all(r['daily_delta'] is None and not r['rapid_growth'] for r in result['candidates']))

    def test_primary_candidates_are_growth_ranked_not_cumulative_ranked(self):
        result = shop_brief(AgentQuery(fixture()), 'a', now=NOW, comparison='yesterday', limit=1)
        self.assertEqual(result['observation_ids'], [111])
        row = result['candidates'][0]
        self.assertEqual((row['previous_value'], row['current_value'], row['delta']), (10, 40, 30))
        self.assertEqual(row['growth_rate'], 3.)
        self.assertEqual(row['rate24'], 30.)
        self.assertTrue(row['rapid_growth'])
        self.assertEqual(row['basis'], 'confirmed_goods_id')
        self.assertFalse(row['same_sku_verified'])
        self.assertEqual(result['top_sales'][0]['observation_id'], 113)
        self.assertIn('不代表近期增长', result['top_sales'][0]['reason'])
        self.assertNotIn(999, result['observation_ids'])
        self.assertNotIn('b-11', result['run_ids'])
        self.assertEqual(set(result['run_ids']), {'a-9', 'a-10', 'a-11'})

    def test_explicit_beijing_yesterday_and_day_before(self):
        result = shop_brief(AgentQuery(fixture()), 'a', now=NOW)
        groups = comparisons(result)
        self.assertEqual((groups['yesterday']['from_date'], groups['yesterday']['to_date']), ('2026-10-10', '2026-10-11'))
        self.assertEqual(groups['day_before']['from_date'], '2026-10-09')
        self.assertEqual(groups['day_before']['rows'][0]['delta'], 300)
        self.assertEqual(result['freshness']['age_days'], 0)
        self.assertEqual(result['freshness']['today'], '2026-10-11')

    def test_old_snapshot_does_not_become_today_or_yesterday(self):
        result = shop_brief(AgentQuery(fixture()), 'a', now='2026-10-14T12:00:00+08:00', comparison='yesterday')
        groups = comparisons(result)
        self.assertEqual(groups['yesterday']['state'], 'missing_today')
        self.assertEqual(groups['yesterday']['from_date'], '2026-10-13')
        self.assertEqual(groups['yesterday']['to_date'], '2026-10-14')
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['metrics'][-1]['value'], '待比较')
        self.assertEqual(groups['recent']['to_date'], '2026-10-11')
        self.assertEqual(result['freshness']['age_days'], 3)

    def test_missing_yesterday_is_not_replaced_by_day_before(self):
        data = fixture()
        data['queries']['runs']['rows'] = [r for r in data['queries']['runs']['rows'] if r['run_id'] != 'a-10']
        data['queries']['observations']['rows'] = [r for r in data['queries']['observations']['rows'] if r['run_id'] != 'a-10']
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='yesterday')
        self.assertEqual(comparisons(result)['yesterday']['state'], 'missing_baseline')
        self.assertEqual(result['candidates'], [])
        self.assertEqual(comparisons(result)['day_before']['state'], 'available')

    def test_partial_does_not_replace_complete_same_day(self):
        data = fixture()
        data['queries']['runs']['rows'].append(dict(data['queries']['runs']['rows'][2], run_id='a-partial',
            observed_from='2026-10-11T11:00:00+08:00', observed_to='2026-10-11T11:10:00+08:00',
            status='partial', end_boundary_observed=False))
        data['queries']['observations']['rows'].append(dict(data['queries']['observations']['rows'][6],
                                                           run_id='a-partial', observation_id=500, sales_value=999999))
        result = shop_brief(AgentQuery(data), 'a', now=NOW)
        self.assertTrue(result['freshness']['latest_partial'])
        self.assertEqual(comparisons(result)['yesterday']['run_id'], 'a-11')
        self.assertNotIn(500, result['observation_ids'])
        self.assertIn('a-partial', result['run_ids'])

    def test_partial_baseline_is_named_and_never_used(self):
        data = fixture()
        data['queries']['runs']['rows'][1].update(status='partial', end_boundary_observed=False)
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='yesterday')
        self.assertEqual(comparisons(result)['yesterday']['state'], 'partial_baseline')
        self.assertEqual(result['candidates'], [])
        self.assertIn('a-10', result['run_ids'])

    def test_zero_baseline_does_not_produce_infinite_growth(self):
        data = fixture()
        data['queries']['observations']['rows'][3].update(sales_value=0, sales_raw='已拼0件')
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='yesterday')
        row = result['candidates'][0]
        self.assertIsNone(row['growth_rate'])
        self.assertTrue(row['zero_baseline'])
        self.assertTrue(row['rapid_growth'])
        self.assertIn('不计算涨幅', row['reason'])
        json.dumps(result, allow_nan=False)

    def test_same_title_original_image_is_only_provisional(self):
        data = fixture()
        for row in data['queries']['observations']['rows']:
            row.update(goods_id=None, identity_status='unknown_no_goods_id')
        result = shop_brief(AgentQuery(data), 'a', now=NOW)
        row = result['candidates'][0]
        self.assertEqual(row['basis'], 'provisional_title_image')
        self.assertFalse(row['identity_confirmed'])
        self.assertIn('身份待核对', row['reason'])
        self.assertEqual(comparisons(result)['yesterday']['provisional_growth_count'], 2)

    def test_duplicate_or_conflicting_identity_does_not_choose_a_match(self):
        for change in ('duplicate', 'conflict'):
            with self.subTest(change=change):
                data = fixture()
                if change == 'duplicate':
                    data['queries']['observations']['rows'].append(dict(data['queries']['observations']['rows'][3], observation_id=700))
                else:
                    data['queries']['observations']['rows'][3]['identity_status'] = 'conflict_goods_id'
                result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='yesterday')
                self.assertNotIn(111, result['observation_ids'])

    def test_missing_variant_provenance_never_uses_sha_as_original_image_match(self):
        data = fixture()
        for row in data['queries']['observations']['rows']:
            row.update(goods_id=None, identity_status='unknown_no_goods_id', image_url=f"https://example.test/{row['observation_id']}.jpg")
        result = shop_brief(AgentQuery(data), 'a', now=NOW)
        self.assertEqual(result['candidates'], [])
        self.assertEqual(comparisons(result)['recent']['state'], 'no_comparable_cards')

    def test_bad_sales_or_negative_delta_stay_unknown(self):
        data = fixture()
        data['queries']['observations']['rows'][6].update(sales_value=9, sales_raw='已拼9件')
        data['queries']['observations']['rows'][7].update(sales_precision='non_exact_or_unparsed')
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='yesterday')
        self.assertEqual(result['candidates'], [])
        self.assertEqual(comparisons(result)['yesterday']['gaps'], {'negative_anomaly': 1, 'sales_not_comparable': 1})
        self.assertEqual(comparisons(result)['yesterday']['state'], 'no_growth')

    def test_sales_alias_is_comparable_other_labels_are_not(self):
        data = fixture()
        data['queries']['observations']['rows'][6].update(sales_label='已抢', sales_raw='已抢40件')
        data['queries']['observations']['rows'][7].update(sales_label='总售', sales_raw='总售90件')
        result = shop_brief(AgentQuery(data), 'a', now=NOW)
        self.assertEqual(result['observation_ids'], [111])

    def test_window_time_never_gets_precise_daily_rate(self):
        data = fixture()
        for row in data['queries']['observations']['rows']:
            row.update(observed_at=None, observed_at_precision='run_window')
        row = shop_brief(AgentQuery(data), 'a', now=NOW)['candidates'][0]
        self.assertEqual(row['delta'], 30)
        self.assertIsNone(row['rate24'])
        self.assertEqual(row['rate_status'], 'precision_unknown')

    def test_future_evidence_is_not_used_and_beijing_day_is_correct(self):
        result = shop_brief(AgentQuery(fixture()), 'a', now='2026-10-10T17:00:00Z')
        self.assertEqual(result['freshness']['today'], '2026-10-11')
        self.assertEqual(result['freshness']['last_complete_at'], '2026-10-10T10:10:00+08:00')
        self.assertNotIn('a-11', result['run_ids'])
        self.assertEqual(comparisons(result)['yesterday']['state'], 'missing_today')

    def test_all_partial_no_fake_complete_count_or_growth(self):
        data = fixture()
        for run in data['queries']['runs']['rows']:
            run.update(status='partial', end_boundary_observed=False)
        result = shop_brief(AgentQuery(data), 'a', now=NOW)
        self.assertEqual(comparisons(result)['recent']['state'], 'no_complete_run')
        self.assertEqual(result['metrics'][0]['value'], '待采集')
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['top_sales'], [])

    def test_newest_complete_daily_version_selected(self):
        data = fixture()
        data['queries']['runs']['rows'].append(dict(data['queries']['runs']['rows'][1], run_id='a-10-later',
            observed_from='2026-10-10T12:00:00+08:00', observed_to='2026-10-10T12:10:00+08:00'))
        data['queries']['observations']['rows'].append(dict(data['queries']['observations']['rows'][3],
            run_id='a-10-later', observation_id=700, sales_value=20, sales_raw='已拼20件',
            observed_at='2026-10-10T12:05:00+08:00'))
        result = shop_brief(AgentQuery(data), 'a', now=NOW, comparison='yesterday')
        self.assertEqual(result['candidates'][0]['previous_observation_id'], 700)
        self.assertEqual(result['candidates'][0]['delta'], 20)

    def test_finite_inputs_scope_and_pure_read_only_return(self):
        query = AgentQuery(fixture())
        before = deepcopy(query._cards)
        with patch('builtins.open', side_effect=AssertionError('file access')), \
                patch('socket.create_connection', side_effect=AssertionError('network')), \
                patch('sqlite3.connect', side_effect=AssertionError('database')):
            result = shop_brief(query, 'a', now=NOW)
        result['candidates'][0]['anchor_card']['title'] = 'changed'
        result['comparisons'][0]['rows'].clear()
        self.assertEqual(query._cards, before)
        for values in ({'shop_id': 'unknown'}, {'limit': True}, {'limit': 0}, {'limit': 21},
                       {'comparison': 'all'}, {'now': datetime(2026, 10, 11)}, {'now': 'bad'}, {'now': True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                shop_brief(query, **({'shop_id': 'a', 'now': NOW} | values))


if __name__ == '__main__':
    unittest.main()
