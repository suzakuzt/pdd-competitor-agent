"""Selection order is a shared contract for model context, cards and follow-ups.

The query double contains only synthetic reviewed cards. No live service, model,
collection or business writes are initialized by these tests.
"""
from copy import deepcopy
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

from pdd_monitor.agent_decision import build_decision
from pdd_monitor.agent_workspace import WorkspaceAgent
from pdd_monitor.agent_workspace_protocol import model_packet, validate_step


SHOP = 'shop_' + 'a' * 24
OTHER = 'shop_' + 'b' * 24
CID = 'c' * 48


def product_result():
    snapshot = {'id': 'synthetic-reviewed', 'generated_at': '2026-10-11T06:00:00Z'}
    candidates = []
    for index, oid in enumerate((101, 102, 103)):
        candidates.append({
            'observation_id': oid, 'previous_observation_id': index + 1,
            'run_id': 'current', 'previous_run_id': 'baseline',
            'delta': 20 + index, 'growth_rate': .2 + index / 100,
            'previous_value': 100, 'current_value': 120 + index,
            'comparison': 'yesterday', 'from_date': '2026-10-10', 'to_date': '2026-10-11',
            'basis': 'provisional_title_image' if oid == 102 else 'confirmed_goods_id',
            'identity_confirmed': oid != 102, 'reason': f'原卡展示数从100增加到{120 + index}。',
        })
    insight = {
        'shop_id': SHOP, 'snapshot': deepcopy(snapshot), 'run_ids': ['current', 'baseline'],
        'observation_ids': [101, 102, 103], 'summary': '合成商品增长依据。',
        'comparison': 'yesterday', 'candidates': candidates,
        'freshness': {'today': '2026-10-11', 'today_complete': True, 'age_days': 0},
        'comparisons': [{'key': 'yesterday', 'label': '今天对比昨天', 'state': 'available',
                         'from_date': '2026-10-10', 'to_date': '2026-10-11',
                         'compared_count': 30, 'growth_count': 3, 'note': '完整记录可比。',
                         'rows': deepcopy(candidates)}],
        'limitations': ['同名同图商品需核对身份。'],
    }
    insight['decision'] = build_decision(insight)
    return {'status': 'completed', 'answer': insight['decision']['headline'],
            'snapshot': snapshot, 'scope': {'shop_id': SHOP, 'run_ids': ['current', 'baseline']},
            'observation_ids': [101, 102, 103], 'evidence_observation_ids': [1, 2, 3],
            'insight': insight, 'next_question': insight['decision']['next_question'],
            'next_actions': [{'label': '查看旧第三款', 'message': '查看第三款'}]}


class ReviewedQuery:
    def __init__(self):
        self._snapshot = deepcopy(product_result()['snapshot'])
        self.rejected = set()
        self.requests = []

    def card(self, shop, oid):
        self.requests.append((shop, oid))
        if shop != SHOP or oid not in {1, 2, 3, 101, 102, 103} or oid in self.rejected:
            raise ValueError('原卡与本店记录不匹配。')
        return {'card': {'observation_id': oid, 'run_id': 'current' if oid > 100 else 'baseline',
                         'title': f'合成商品{oid}', 'sales_raw': '已拼120件', 'price_raw': '¥8'}}


class WorkspaceSelectionTests(unittest.TestCase):
    def setUp(self):
        self.state = {'workspace_state': {}}
        self.query = ReviewedQuery()
        self.original = product_result()
        self.agent = WorkspaceAgent.__new__(WorkspaceAgent)
        self.agent.business = SimpleNamespace(conversations=SimpleNamespace(sessions={CID: self.state}, append=lambda *_args: None),
                                             lock=threading.RLock(), pending={})
        self.agent.service = SimpleNamespace(project='synthetic-project', query=lambda: self.query,
            operations=SimpleNamespace(catalog=lambda: ({}, {SHOP: {'shop_name': '合成店'}, OTHER: {'shop_name': '其他店'}})))
        self.active = self.enterContext(patch('pdd_monitor.shop_management.require_active_shop'))
        self.brief = self.enterContext(patch('pdd_monitor.agent_assistant._brief_result',
            side_effect=lambda *_args: deepcopy(self.original)))
        self.payload = {'_conversation_id': CID}

    def analyze(self):
        return self.agent.dispatch('analyze_products', {'shop_id': SHOP, 'focus': 'yesterday'}, self.payload)

    def select(self, ids, shop=SHOP):
        return self.agent.dispatch('select_products', {'shop_id': shop, 'observation_ids': ids}, self.payload)

    def test_selected_order_is_identical_in_canvas_decision_model_context_and_next_ordinal(self):
        _, initial, _ = self.analyze()
        before = deepcopy(initial)
        data, result, prepared = self.select([103, 101])
        self.assertFalse(prepared)
        self.assertTrue(result['selection_applied'])
        self.assertTrue(data['selection_applied'])
        self.assertEqual(result['observation_ids'], [103, 101])
        self.assertEqual(result['insight']['observation_ids'], [103, 101])
        self.assertEqual([row['observation_id'] for row in result['insight']['candidates']], [103, 101])
        self.assertEqual([row['observation_id'] for row in result['insight']['decision']['items']], [103, 101])
        self.assertEqual([row['observation_id'] for row in data['products']], [103, 101])
        self.assertEqual([row['index'] for row in data['products']], [1, 2])
        self.assertEqual(data['products'][0]['growth']['delta'], 22)
        self.assertEqual(data['products'][0]['growth']['previous_value'], 100)
        self.assertEqual(self.state['last_observation_ids'], [103, 101])
        self.assertEqual(self.state['last_insight'], result['insight'])
        self.assertEqual(self.state['workspace_state']['last_products'], data['products'])
        self.assertEqual(result['scope'], before['scope'])
        self.assertEqual(result['snapshot'], before['snapshot'])
        self.assertEqual(result['evidence_observation_ids'], [1, 2, 3])
        self.assertIn('2 款', result['answer'])
        self.assertIn('第一款', result['next_question'])
        self.assertNotIn('next_actions', result)
        self.assertEqual(initial, before, 'Selecting must not mutate the previous user-visible reply.')
        self.assertEqual(result['insight']['comparisons'][0]['compared_count'], 30)

    def test_only_unverified_candidate_rebuilds_the_conclusion_instead_of_retaining_follow_claim(self):
        self.analyze()
        _, result, _ = self.select([102])
        self.assertEqual(result['insight']['decision']['evidence_state'], 'verification_needed')
        self.assertEqual(result['insight']['decision']['items'][0]['state'], 'verify')
        self.assertNotIn('值得跟踪', result['answer'])
        self.assertIn('身份', result['next_question'])
        self.assertEqual(result['next_question'], result['insight']['next_question'])

    def test_reordering_mixed_evidence_recomputes_first_follow_ordinal(self):
        self.analyze()
        _, result, _ = self.select([102, 103])
        self.assertEqual([row['state'] for row in result['insight']['decision']['items']], ['verify', 'follow'])
        self.assertIn('第二款', result['next_question'])

    def test_first_card_followup_reads_the_selected_first_observation(self):
        self.analyze()
        self.select([103, 101])
        result = {key: deepcopy(value) for key, value in self.original.items() if key != 'insight'}
        result['observation_ids'] = [103]
        with patch('pdd_monitor.agent_service.execute_plan', return_value=result) as execute:
            data, reply, _ = self.agent.dispatch('analyze_products', {'shop_id': SHOP, 'focus': 'card', 'index': 1}, self.payload)
        self.assertEqual(execute.call_args.args[1], SHOP)
        self.assertEqual(execute.call_args.args[2]['observation_id'], 103)
        self.assertEqual(data['products'][0]['observation_id'], 103)
        self.assertEqual(reply['observation_ids'], [103])

    def test_rejects_unknown_baseline_duplicate_boolean_empty_or_oversized_ids_without_mutation(self):
        self.analyze()
        before = deepcopy(self.state)
        for ids in ([], [101, 101], [1], [104], [True], ['101'], [101.0], None, '101', list(range(21))):
            with self.subTest(ids=ids), self.assertRaises(ValueError): self.select(ids)
            self.assertEqual(self.state, before)

    def test_wrong_shop_and_missing_original_query_cannot_select(self):
        with self.assertRaises(ValueError): self.select([101])
        self.analyze()
        before = deepcopy(self.state)
        with self.assertRaises(ValueError): self.select([101], OTHER)
        self.assertEqual(self.state, before)

    def test_snapshot_refresh_rejects_old_selection_without_changing_any_order(self):
        self.analyze()
        before = deepcopy(self.state)
        self.query._snapshot = {**self.query._snapshot, 'generated_at': '2026-10-11T07:00:00Z'}
        with self.assertRaisesRegex(ValueError, '已更新'): self.select([103, 101])
        self.assertEqual(self.state, before)

    def test_card_identity_or_deleted_shop_failure_stops_selection(self):
        self.analyze()
        before = deepcopy(self.state)
        self.query.rejected.add(103)
        with self.assertRaises(ValueError): self.select([103, 101])
        self.assertEqual(self.state, before)
        self.query.rejected.clear()
        self.active.side_effect = ValueError('店铺已删除。')
        with self.assertRaisesRegex(ValueError, '已删除'): self.select([101])
        self.assertEqual(self.state, before)

    def test_narrowed_result_cannot_reintroduce_a_dropped_candidate_without_a_fresh_read(self):
        self.analyze()
        self.select([103, 101])
        with self.assertRaises(ValueError): self.select([102])
        self.analyze()
        self.assertEqual(self.select([102])[1]['observation_ids'], [102])

    def test_multishop_cleared_references_cannot_be_revived_by_the_old_cached_product_result(self):
        self.analyze()
        self.state['last_observation_ids'] = []
        self.state['workspace_state'].update(last_products=[], last_result_shop=None)
        with self.assertRaises(ValueError): self.select([103])

    def test_sales_selection_keeps_verified_records_without_inventing_growth_decision(self):
        sales = {key: deepcopy(value) for key, value in self.original.items() if key != 'insight'}
        with patch('pdd_monitor.agent_service.execute_plan', return_value=sales):
            self.agent.dispatch('analyze_products', {'shop_id': SHOP, 'focus': 'sales'}, self.payload)
        data, result, _ = self.select([103, 101])
        self.assertEqual(result['observation_ids'], [103, 101])
        self.assertTrue(result['selection_applied'])
        self.assertNotIn('insight', result)
        self.assertNotIn('growth', data['products'][0])

    def test_registered_selection_is_read_only_and_rejects_unregistered_extra_arguments(self):
        step = {'action': 'tool', 'tool': 'select_products',
                'arguments': {'shop_id': SHOP, 'observation_ids': [103, 101]},
                'answer': '整理本次候选顺序。', 'next_question': ''}
        self.assertEqual(validate_step(step), step)
        with self.assertRaises(ValueError): validate_step({**step, 'arguments': {**step['arguments'], 'save': True}})

    def test_second_selection_in_one_turn_finishes_ready_without_reinterpreting_changed_ordinals(self):
        self.analyze()
        contexts = []
        steps = iter([
            {'action': 'tool', 'tool': 'select_products', 'arguments': {'shop_id': SHOP, 'observation_ids': [103, 101, 102]},
             'answer': '把第三款放到第一位。', 'next_question': ''},
            {'action': 'tool', 'tool': 'select_products', 'arguments': {'shop_id': SHOP, 'observation_ids': [102, 103, 101]},
             'answer': '再次按第三款重新排序。', 'next_question': ''},
        ])
        def plan(_message, _history, context, observations, **_kwargs):
            contexts.append(deepcopy(context))
            model_packet(context, observations)
            return next(steps)
        self.agent.service.planner = SimpleNamespace(plan_workspace=plan)
        with patch.object(self.agent, 'dispatch', wraps=self.agent.dispatch) as dispatch:
            result = self.agent.run({**self.payload, 'message': '把第三款排到第一位，其他顺序依次往后。'})
        self.assertEqual(dispatch.call_count, 1)
        self.assertEqual(result['workspace_stage'], 'ready')
        self.assertEqual(result['status'], 'completed')
        self.assertNotIn('continuation_notice', result)
        self.assertEqual(result['observation_ids'], [103, 101, 102])
        self.assertEqual(self.state['last_observation_ids'], [103, 101, 102])
        self.assertEqual(len(contexts), 2)
        for context in contexts:
            self.assertEqual([row['observation_id'] for row in context['turn_reference']['products']], [101, 102, 103])
            self.assertEqual(context['turn_reference']['shop']['shop_id'], SHOP)
        self.assertEqual([row['observation_id'] for row in contexts[0]['last_products']], [101, 102, 103])
        self.assertEqual([row['observation_id'] for row in contexts[1]['last_products']], [103, 101, 102])
        self.assertEqual([event['status'] for event in result['agent_trace']], ['running', 'completed'])

    def test_next_user_turn_may_select_again_with_the_previous_visible_order_as_its_reference(self):
        self.analyze()
        self.select([103, 101, 102])
        contexts = []
        steps = iter([
            {'action': 'tool', 'tool': 'select_products', 'arguments': {'shop_id': SHOP, 'observation_ids': [102, 103]},
             'answer': '保留现在的第三款和第一款。', 'next_question': ''},
            {'action': 'finish', 'tool': '', 'arguments': {}, 'answer': '已按本次要求整理。', 'next_question': ''},
        ])
        def plan(_message, _history, context, observations, **_kwargs):
            contexts.append(deepcopy(context))
            model_packet(context, observations)
            return next(steps)
        self.agent.service.planner = SimpleNamespace(plan_workspace=plan)
        result = self.agent.run({**self.payload, 'message': '现在保留第三款和第一款，按这个顺序。'})
        self.assertEqual(result['workspace_stage'], 'ready')
        self.assertEqual(result['observation_ids'], [102, 103])
        self.assertEqual(len(contexts), 2)
        self.assertTrue(all([row['observation_id'] for row in context['turn_reference']['products']] == [103, 101, 102]
                            for context in contexts))
        self.assertEqual([row['observation_id'] for row in contexts[-1]['last_products']], [102, 103])


if __name__ == '__main__':
    unittest.main()
