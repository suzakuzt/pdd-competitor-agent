from copy import deepcopy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pdd_monitor.agent_market_report import build_market_dashboard
from pdd_monitor.agent_market_growth import build_growth_rankings
from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_workspace_market import (growth_ranking_projection, ground_growth_answer,
                                               read_market_report, resolve_market_scope)
from pdd_monitor.agent_workspace_protocol import PROMPT, TOOL_SPECS
from test_agent_market import snapshot, SHOPS, NOW, cards_for


def population():
    """No rapid candidates, >10 actual positive records in a single store."""
    data = snapshot()
    runs = data['queries']['runs']['rows']
    cards = []
    for run in runs:
        day = int(run['run_id'].split('-')[1])
        for n in range(14 if run['shop_id'] == 'a' else 1):
            base = 10000 if run['shop_id'] == 'a' else 100
            delta = n + 1 if run['shop_id'] == 'a' else 20
            value = base + (delta if day == 11 else 0)
            cards.append(dict(observation_id=len(cards)+1, run_id=run['run_id'], view_order=n+1,
                title=f"原神徽章完整商品标题{run['shop_id']}-{n}", price_raw='券后¥8.50',
                goods_id=str(n+1), identity_status='unique_goods_id',
                sales_value=value, sales_raw=f'已拼{value}件', sales_label='已拼', sales_unit='件',
                sales_precision='exact_display', observed_at=run['observed_from'], observed_at_precision='card_read',
                image_url=f"https://example.test/{run['shop_id']}/{n}.png"))
    data['queries']['observations']['rows'] = cards
    return data


class GrowthRankTests(unittest.TestCase):
    def report(self, data=None, **kw):
        return build_market_dashboard(AgentQuery(data or population()), SHOPS, now=NOW, **kw)

    def group(self, report, basis='confirmed', metric='已拼', period='yesterday'):
        return next(g for g in report['growth_top_groups'] if
                    (g['basis'], g['sales_label'], g['comparison_key']) == (basis, metric, period))

    def test_full_scope_not_daily_or_per_shop_sample_and_no_rapid_gate(self):
        data = population()
        before = deepcopy(data)
        report = self.report(data)
        group = self.group(report)
        self.assertEqual(group['candidate_count'], 15)
        self.assertEqual(group['returned_count'], 10)
        self.assertEqual(group['products'][0]['shop_id'], 'b')
        self.assertEqual([p['delta'] for p in group['products']], [20,14,13,12,11,10,9,8,7,6])
        self.assertTrue(all(not p['rapid_growth'] for p in group['products']))
        self.assertEqual(report['growth_groups'][0]['rapid_listing_count'], 0)
        self.assertFalse(group['sampled'])
        self.assertFalse(group['rapid_filter_applied'])
        self.assertEqual(data, before)

    def test_rate_order_is_not_delta_order_and_ties_stable(self):
        data = population()
        for row in cards_for(data, 'a-11'):
            if row['view_order'] == 14:
                row.update(sales_value=10100, sales_raw='已拼10100件')
        report = self.report(data)
        group = self.group(report)
        self.assertEqual(group['rankings']['growth_rate'][0]['shop_id'], 'b')
        self.assertEqual(group['rankings']['delta'][0]['delta'], 100)
        self.assertEqual(self.group(self.report(data, growth_rank_by='delta'))['products'][0]['delta'], 100)

    def test_reliable_and_provisional_separate_even_confirmed_empty(self):
        data = population()
        for row in data['queries']['observations']['rows']:
            row.update(goods_id=None, identity_status='missing_goods_id')
        report = self.report(data)
        self.assertEqual(self.group(report)['products'], [])
        clues = self.group(report, 'provisional')['products']
        self.assertEqual(len(clues), 10)
        self.assertTrue(all(not p['identity_confirmed'] and not p['same_sku_verified'] for p in clues))
        self.assertTrue(all(p['identity_confidence'] == 'provisional_title_image' for p in clues))

    def test_zero_baseline_separate_rate_null_and_delta_includes_it(self):
        data = population()
        old, new = cards_for(data, 'b-10')[0], cards_for(data, 'b-11')[0]
        old.update(sales_value=0, sales_raw='已拼0件')
        new.update(sales_value=200, sales_raw='已拼200件')
        group = self.group(self.report(data))
        self.assertEqual(group['candidate_count'], 15)
        self.assertEqual(group['rankable_count'], 14)
        self.assertEqual(group['zero_baseline_count'], 1)
        self.assertIsNone(group['zero_baseline_products'][0]['growth_rate'])
        self.assertEqual(group['rankings']['delta'][0]['delta'], 200)
        self.assertNotIn(new['observation_id'], [p['observation_id'] for p in group['products']])

    def test_metric_interval_split_and_missing_data_deliver_partial(self):
        data = snapshot()
        for row in data['queries']['observations']['rows']:
            if row['run_id'].startswith('b'):
                row.update(sales_label='已抢', sales_raw=f"已抢{row['sales_value']}件")
        data['queries']['runs']['rows'] = [r for r in data['queries']['runs']['rows'] if r['run_id'] != 'a-10']
        data['queries']['observations']['rows'] = [r for r in data['queries']['observations']['rows'] if r['run_id'] != 'a-10']
        report = self.report(data)
        yesterday = report['growth_ranking']['periods'][0]
        self.assertEqual(yesterday['baseline_complete_shop_count'], 1)
        self.assertEqual(self.group(report, metric='已抢')['returned_count'], 1)
        two_day = self.group(report, period='day_before')['products']
        self.assertTrue(all(p['comparison_days'] == 2 and p['from_date'] == '2026-10-09' for p in two_day))
        self.assertTrue(all(p['sales_label'] == '已拼' for p in two_day))
        self.assertEqual(yesterday['shop_rows'][0]['state'], 'missing_baseline')

    def test_user_confirmed_yipin_yiqiang_item_alias_preserves_both_labels(self):
        data = population()
        old = cards_for(data, 'b-10')[0]
        old.update(sales_label='已抢', sales_raw='已抢100件')
        group = self.group(self.report(data))
        item = next(p for p in group['products'] if p['shop_id'] == 'b')
        self.assertEqual(item['previous_sales_label'], '已抢')
        self.assertEqual(item['sales_label'], '已拼')
        self.assertEqual(item['delta'], 20)
        self.assertEqual(item['growth_rate'], .2)

    def test_conflict_negative_ambiguous_and_bad_time_do_not_enter(self):
        data = population()
        rows = cards_for(data, 'a-11')
        rows[0].update(identity_status='conflict_duplicate')
        rows[1].update(sales_value=1, sales_raw='已拼1件')
        rows[2].update(observed_at='2026-10-09T09:00:00+08:00')
        rows[3].update(sales_label='总售')
        rows[4].update(goods_id='999', image_url='https://example.test/unmatched.png')
        report = self.report(data)
        all_ids = {p['observation_id'] for g in report['growth_top_groups'] for p in g['products']}
        self.assertTrue(all(r['observation_id'] not in all_ids for r in rows[:5]))
        self.assertGreater(report['growth_ranking']['periods'][0]['gaps']['negative_anomaly'], 0)

    def test_images_fulltitle_price_and_old_observation_evidence_preserved(self):
        data = population()
        query = AgentQuery(data)
        report = self.report(data)
        for group in report['growth_top_groups']:
            for p in group['products']:
                row, old = query._cards[p['observation_id']], query._cards[p['previous_observation_id']]
                self.assertEqual(p['title'], row['title'])
                self.assertEqual(p['image_url'], row['image_url'])
                self.assertEqual(p['price_raw'], row['price_raw'])
                self.assertEqual(p['delta'], row['sales_value'] - old['sales_value'])
                self.assertEqual(p['previous_run_id'], old['run_id'])
                self.assertEqual(p['shop_id'], old['shop_id'])
                self.assertLess(p['time_evidence']['previous_upper'], p['time_evidence']['current_lower'])
        json.dumps(report, allow_nan=False)

    def test_ip_filter_before_ranking_and_partial_latest_not_used(self):
        data = population()
        cards_for(data, 'b-11')[0]['title'] = '鬼灭之刃立牌'
        report = self.report(data, ip='genshin')
        self.assertEqual(self.group(report)['candidate_count'], 14)
        self.assertTrue(all(p['shop_id'] == 'a' for p in self.group(report)['products']))

    def test_projection_omission_is_explicit_and_finish_cannot_deny_delivery(self):
        report = self.report()
        report['requested_dimension'] = 'growth'
        data = growth_ranking_projection(report)
        first = data['growth_top_groups'][0]
        self.assertEqual(len(first['top_product_examples']), 3)
        self.assertEqual(first['model_omitted_product_count'], 7)
        serialized = json.dumps(data, ensure_ascii=False)
        self.assertNotIn('https://', serialized)
        answer = ground_growth_answer('只有1款快速增长，所以无法生成前10榜单。', report)
        self.assertIn('已按区间增长率', answer)
        self.assertNotIn('无法生成', answer)
        self.assertIn('先核对规格', ground_growth_answer('先核对规格再试卖。', report))

    def test_model_contract_and_argument_validation(self):
        self.assertIn('growth_rank_by', TOOL_SPECS['market_report'][3])
        self.assertIn('rapid数量少不妨碍', PROMPT)
        for value in (0, 51, True, '10'):
            with self.assertRaises(ValueError):
                self.report(growth_top_n=value)
        with self.assertRaises(ValueError):
            self.report(growth_rank_by='rapid')


import test_agent_market_workspace as market_fixtures
from pdd_monitor.agent_insights import _clock
A, B, tool, finish = market_fixtures.A, market_fixtures.B, market_fixtures.tool, market_fixtures.finish


class GrowthToolLoopTests(unittest.TestCase):
    setUp = market_fixtures.MarketWorkspaceTests.setUp
    category = market_fixtures.MarketWorkspaceTests.category
    saved_schedule = market_fixtures.MarketWorkspaceTests.saved_schedule
    normal_service = market_fixtures.MarketWorkspaceTests.normal_service
    run_turn = market_fixtures.MarketWorkspaceTests.run_turn
    state = market_fixtures.MarketWorkspaceTests.state
    assert_no_writes = market_fixtures.MarketWorkspaceTests.assert_no_writes

    def growth_query(self):
        data = population()
        for run in data['queries']['runs']['rows']:
            run.update(shop_id=A if run['shop_id'] == 'a' else B,
                       shop_name='测试甲店' if run['shop_id'] == 'a' else '测试乙店')
        self.query = AgentQuery(data)

    def test_real_tool_loop_returns_ranked_card_report_despite_model_refusal(self):
        self.growth_query()
        message = '全二次元店铺增速最快前10，给报告和商品图，先不采集。'
        with patch('pdd_monitor.agent_market_report._clock', side_effect=lambda value: _clock(NOW)):
            result = self.run_turn(message, [tool('market_report', category='二次元', dimension='growth',
                growth_top_n=10, growth_rank_by='growth_rate'), finish('只有0款快速增长，无法生成前10榜单。')])
        self.assertEqual(result['workspace_result']['kind'], 'market')
        self.assertEqual(len(result['workspace_result']['rows']), 20)
        self.assertNotIn('无法生成', result['answer'])
        self.assertIn('已按区间增长率', result['answer'])
        products = [p for g in result['market_report']['growth_top_groups'] for p in g['products']]
        self.assertTrue(all(p['title'] and p['image_url'] and p['previous_observation_id'] for p in products))
        self.assertEqual(self.planner.calls[-1]['message'], message)
        self.assertTrue(self.planner.calls[-1]['observations'][0]['result']['growth_top_groups'])
        self.assert_no_writes()

    def test_precise_growth_ref_can_be_selected_and_stale_source_rejected(self):
        from pdd_monitor.agent_workspace_market import verify_market_candidate
        self.growth_query()
        with patch('pdd_monitor.agent_market_report._clock', side_effect=lambda value: _clock(NOW)):
            _, reply, _ = self.agent.dispatch('market_report', {'category':'二次元','dimension':'growth'},
                                             {'_conversation_id':self.cid})
        item = next(g for g in reply['market_report']['growth_top_groups'] if g['products'])['products'][0]
        ref = {k:item[k] for k in ('shop_id','observation_id','run_id')}
        self.assertIn(ref, self.state['workspace_state']['market_reference']['candidates'])
        self.assertEqual(verify_market_candidate(self.agent, ref, self.state)['observation_id'], item['observation_id'])
        ref['run_id'] = item['previous_run_id']
        with self.assertRaises(ValueError):
            verify_market_candidate(self.agent, ref, self.state)
        self.assert_no_writes()


if __name__ == '__main__':
    unittest.main()
