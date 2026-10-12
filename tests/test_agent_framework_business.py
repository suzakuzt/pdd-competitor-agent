"""End-to-end Agent workspace contracts with real planners and synthetic HTTP.

Only temporary directories, synthetic store rows and in-memory model responses
are used. No browser, business store, credentials or real model is contacted.
"""
from copy import deepcopy
from datetime import datetime
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_business import AgentBusiness
from pdd_monitor.agent_deepseek import DeepSeekPlanner
from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_runtime import OBSERVATION_SIGNALS, TOOL_REGISTRY
from pdd_monitor.agent_service import AgentService
from tests.test_agent_business import plan
from tests import test_agent_conversation as conversation_tests
from tests.test_agent_deepseek import FAKE_KEY, Response, completion
from tests.test_agent_insights import fixture, NOW
from tests import test_agent_operations as operation_tests
from tests.test_agent_operations import A, B
from tests.test_agent_runtime import finish, tool


class FrameworkBusinessTests(unittest.TestCase):
    settle = conversation_tests.ConversationTests.settle

    def setUp(self):
        operation_tests.OperationTests.setUp(self)
        data = fixture()
        for row in data['queries']['runs']['rows']:
            row['shop_id'] = A if row['shop_id'] == 'a' else B
            row['shop_name'] = '合成甲店' if row['shop_id'] == A else '合成乙店'
        self.query = AgentQuery(data)
        clock = patch('pdd_monitor.agent_insights._clock', return_value=datetime.fromisoformat(NOW))
        clock.start()
        self.addCleanup(clock.stop)
        self.services = []
        self.addCleanup(self.wait_for_workers)

    def wait_for_workers(self):
        deadline = time.monotonic() + 2
        while any(service.busy for service in self.services) and time.monotonic() < deadline:
            time.sleep(.01)

    def agent(self, *replies, transport=None):
        opener = Mock()
        opener.open.side_effect = transport or [Response(completion(reply)) for reply in replies]
        service = AgentService(self.project, DeepSeekPlanner(lambda: FAKE_KEY, opener=opener),
                               query_factory=Mock(return_value=self.query), operations=self.ops)
        # This suite (and selection tests sharing its helper) exercises the
        # retained signals-only compatibility protocol, not workspace v2.
        # The latter has independent true-capability runtime/transport tests.
        service.planner.supports_workspace_agent = False
        service.business = AgentBusiness(service)
        self.services.append(service)
        return service, opener

    def read(self, service, shop='合成甲店', cid=None, **extra):
        payload = {'workspace': True, 'message': f'查看「{shop}」最近的数据情况', **extra}
        if cid is not None:
            payload['conversation_id'] = cid
        return self.settle(service, payload)

    def user_bodies(self, opener):
        return [json.loads(json.loads(call.args[0].data)['messages'][1]['content']) for call in opener.open.call_args_list]

    def test_missing_shop_provides_actual_choices_then_exact_click_runs_brief_without_collecting(self):
        service, opener = self.agent(finish())
        choices = self.settle(service, {'workspace': True, 'message': '帮我筛值得关注的商品'})
        self.assertEqual({row['label'] for row in choices['shop_choices']}, {'合成甲店', '合成乙店'})
        self.assertTrue(all(row['category'] == '二次元' for row in choices['shop_choices']))
        service.query_factory.assert_not_called()
        opener.open.assert_not_called()
        option = next(row for row in choices['shop_choices'] if row['label'] == '合成甲店')
        result = self.settle(service, {'workspace': True, 'message': option['message'], 'conversation_id': choices['conversation_id']})
        self.assertEqual(result['scope']['shop_id'], A)
        self.assertEqual(result['execution_mode'], 'agent_loop')
        self.assertEqual(result['insight']['candidates'][0]['observation_id'], 111)
        self.assertEqual(result['insight']['candidates'][0]['delta'], 30)
        self.assertNotIn('operation', result)
        self.assertFalse(result['website_collection_performed'])
        self.assertFalse(result['business_data_written'])
        self.assertEqual(self.collection.starts, [])
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(result['agent_run']['stop_reason'], 'finished')

    def test_runtime_uses_observed_signals_to_get_next_evidence_and_render_one_question(self):
        question = '要继续看第一款的历史变化吗？'
        service, opener = self.agent(tool('compare_growth', comparison='day_before', limit=2), finish(question))
        result = self.read(service)
        self.assertEqual([row['tool'] for row in result['agent_trace']], ['shop_brief', 'compare_growth'])
        self.assertEqual(result['agent_run'], {'status': 'completed', 'stop_reason': 'finished', 'tool_count': 2})
        self.assertEqual(result['next_question'], result['insight']['next_question'])
        self.assertEqual(result['next_question'].count('？'), 1)
        self.assertEqual(result['insight']['comparison'], 'recent')
        self.assertEqual(result['tool_calls'][1]['criteria']['comparison'], 'day_before')
        bodies = self.user_bodies(opener)
        self.assertEqual(len(bodies[0]['observations']), 1)
        self.assertEqual(len(bodies[1]['observations']), 2)
        self.assertEqual(bodies[1]['observations'][1]['tool'], 'compare_growth')
        self.assertEqual(self.collection.starts, [])

    def test_server_remembers_single_question_once_and_keeps_card_evidence_local(self):
        question = '要继续看第一款的历史变化吗？'
        service, opener = self.agent(finish(question))
        result = self.read(service)
        cid = result['conversation_id']
        state = service.business.conversations.sessions[cid]
        question = result['next_question']
        self.assertEqual(state['question'], question)
        history = deepcopy(state['history'])
        self.assertEqual(sum(question in row['text'] for row in history), 1)
        self.assertEqual(state['last_observation_ids'], result['observation_ids'])
        self.assertEqual(state['last_insight']['shop_id'], A)
        for _ in range(3):
            service.result(state['active_query_request'])
        self.assertEqual(state['history'], history)
        self.assertNotIn('商品1', str(history))
        self.assertNotIn('展示数 10', str(history))

    def test_first_item_followup_uses_server_references_and_explains_original_recommendation(self):
        question = '要继续看第一款的历史变化吗？'
        service, opener = self.agent(finish(question), finish('还要查看另一款吗？'))
        first = self.read(service)
        question = first['next_question']
        # A model may misunderstand a short reference as general chat. The
        # actual displayed ordinal must still use retained local evidence.
        with patch.object(service.planner, 'plan_business', return_value=plan(
                'chat', answer='此前的商品明细未保留，请重新提供。')) as business:
            result = self.settle(service, {'workspace': True, 'message': '为什么推荐第1个商品',
                                          'conversation_id': first['conversation_id'], 'last_observation_ids': []})
            business.assert_not_called()
        self.assertEqual(result['scope']['shop_id'], A)
        self.assertEqual(result['observation_ids'], [first['observation_ids'][0]])
        self.assertEqual(result['observation_ids'], [111])
        self.assertIn('刚才将它列入关注项', result['answer'])
        self.assertIn('增加 30 件', result['answer'])
        self.assertEqual(result['agent_trace'][0]['tool'], 'card')
        self.assertEqual(result['agent_run']['stop_reason'], 'finished')
        self.assertEqual(opener.open.call_count, 2)
        self.assertEqual(self.collection.starts, [])
        second_dialogue = self.user_bodies(opener)[1]
        self.assertTrue(any(question in row['text'] for row in second_dialogue['history']))
        self.assertNotIn('商品1', str(second_dialogue))

    def test_reference_without_prior_results_still_asks_instead_of_inventing_a_card(self):
        service, opener = self.agent(plan('chat', answer='先选择要看的店铺，我再帮你筛选商品。'))
        result = self.settle(service, {'workspace': True, 'message': '为什么推荐第1个商品'})
        self.assertTrue(result['assistant'])
        self.assertNotIn('observation_ids', result)
        service.query_factory.assert_not_called()
        opener.open.assert_called_once()
        self.assertEqual(self.collection.starts, [])

    def test_general_explanation_stays_dialogue_even_when_previous_cards_exist(self):
        service, opener = self.agent(finish(), plan('chat', answer='推荐依据已有可比记录，增长线索不能当作利润保证。'))
        first = self.read(service)
        before = service.query_factory.call_count
        result = self.settle(service, {'workspace': True, 'message': '先解释一下推荐口径，暂时不要查商品',
                                      'conversation_id': first['conversation_id']})
        self.assertTrue(result['assistant'])
        self.assertIn('推荐依据已有可比记录', result['answer'])
        self.assertEqual(service.query_factory.call_count, before)
        self.assertEqual(opener.open.call_count, 2)
        self.assertEqual(self.collection.starts, [])

    def test_explicit_other_store_query_overrides_analysis_store_without_cross_store_cards(self):
        service, opener = self.agent(plan('query', selector='合成乙店', query_focus='brief'), finish())
        result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我看合成乙店最近数据情况'})
        self.assertEqual(result['scope']['shop_id'], B)
        self.assertEqual(result['observation_ids'], [])
        self.assertEqual([row['observation_id'] for row in result['insight']['top_sales']], [999])
        self.assertEqual(result['scope']['run_ids'], ['b-11'])
        state = service.business.conversations.sessions[result['conversation_id']]
        self.assertEqual(state['shop_id'], A)
        self.assertEqual(state['query_shop_id'], B)
        self.assertEqual(self.collection.starts, [])

    def test_model_cannot_invent_store_not_named_by_user(self):
        service, opener = self.agent(plan('query', selector='合成乙店', query_focus='brief'))
        result = self.settle(service, {'workspace': True, 'message': '帮我安排选品工作'})
        self.assertTrue(result['assistant'])
        self.assertNotIn('insight', result)
        service.query_factory.assert_not_called()
        self.assertEqual(self.collection.starts, [])

    def test_changed_page_store_refuses_to_borrow_existing_conversation(self):
        service, opener = self.agent(finish())
        first = self.read(service, shop_id=A)
        calls = opener.open.call_count
        with self.assertRaisesRegex(ValueError, '切换店铺'):
            service.start({'workspace': True, 'shop_id': B, 'message': '继续', 'conversation_id': first['conversation_id']})
        self.assertEqual(opener.open.call_count, calls)
        self.assertEqual(self.collection.starts, [])

    def test_deleted_shop_is_removed_from_choices_and_stale_click_cannot_query_it(self):
        service, opener = self.agent(plan('query', query_focus='brief'))
        choices = self.settle(service, {'workspace': True, 'message': '帮我看看店铺数据'})
        option = next(row for row in choices['shop_choices'] if row['label'] == '合成乙店')
        self.collection.targets[1]['is_deleted'] = True
        result = self.settle(service, {'workspace': True, 'message': option['message'], 'conversation_id': choices['conversation_id']})
        self.assertEqual([row['label'] for row in result['shop_choices']], ['合成甲店'])
        self.assertNotIn('insight', result)
        service.query_factory.assert_not_called()
        self.assertEqual(self.collection.starts, [])

    def test_deletion_after_first_read_prevents_further_tools_and_publishing_old_results(self):
        deleted = False
        def guard(project, shop):
            self.assertEqual(shop, A)
            if deleted:
                raise ValueError('店铺已删除，请重新选择。')
        def transport(*_, **__):
            nonlocal deleted
            deleted = True
            return Response(completion(tool('search')))
        service, opener = self.agent(transport=transport)
        with patch('pdd_monitor.agent_assistant.require_active_shop', side_effect=guard) as checked:
            result = self.read(service)
        self.assertTrue(result['assistant'])
        self.assertNotIn('insight', result)
        self.assertIn('店铺已删除', result['answer'])
        self.assertGreaterEqual(checked.call_count, 5)
        opener.open.assert_called_once()
        self.assertEqual(self.collection.starts, [])

    def test_polling_old_shop_answer_cannot_overwrite_latest_references_question_or_insight(self):
        service, opener = self.agent(finish('要继续核对第一款吗？'), finish('要先积累这家店的每日记录吗？'))
        first = self.read(service)
        cid = first['conversation_id']
        state = service.business.conversations.sessions[cid]
        old_rid = state['active_query_request']
        second = self.read(service, shop='合成乙店', cid=cid)
        protected = {key: deepcopy(state.get(key)) for key in ('query_shop_id', 'last_query_shop', 'last_observation_ids', 'last_insight', 'question', 'history', 'active_query_request')}
        old = service.result(old_rid)[1]
        self.assertEqual(old['scope']['shop_id'], A)
        self.assertEqual(second['scope']['shop_id'], B)
        for key, expected in protected.items():
            self.assertEqual(state.get(key), expected, key)
        self.assertEqual(state['last_observation_ids'], [])
        self.assertEqual(state['last_insight']['shop_id'], B)
        self.assertEqual(self.collection.starts, [])

    def test_actual_progress_is_pollable_while_planner_waits_and_contains_no_arguments(self):
        entered, release = threading.Event(), threading.Event()
        def transport(*_, **__):
            entered.set()
            release.wait(2)
            return Response(completion(finish()))
        service, opener = self.agent(transport=transport)
        self.addCleanup(release.set)
        code, accepted = service.start({'workspace': True, 'message': '查看「合成甲店」最近的数据情况'})
        self.assertEqual(code, 202)
        self.assertTrue(entered.wait(1))
        try:
            pending = service.result(accepted['request_id'])[1]
            self.assertEqual(pending['status'], 'running')
            self.assertTrue(pending['agent_trace'])
            for event in pending['agent_trace']:
                self.assertEqual(set(event), {'tool', 'label', 'status', 'step'})
                self.assertEqual(event['label'], TOOL_REGISTRY[event['tool']]['label'])
            self.assertEqual(pending['task_brief']['status'], 'running')
            self.assertNotIn('商品1', str(pending))
            self.assertNotIn('arguments', str(pending))
        finally:
            release.set()
            self.wait_for_workers()
        final = service.result(accepted['request_id'])[1]
        self.assertEqual(final['agent_run']['stop_reason'], 'finished')
        self.assertEqual(self.collection.starts, [])

    def test_provider_only_receives_enumerated_observation_not_catalog_or_product_evidence(self):
        service, opener = self.agent(tool('compare_growth', comparison='yesterday'), finish())
        result = self.read(service)
        self.assertTrue(result['insight']['candidates'])
        for body in self.user_bodies(opener):
            wire = json.dumps(body, ensure_ascii=False)
            for private in (A, B, '商品1', '商品2', '商品3', '合成乙店', '99999', 'a-11', '已拼40件', 'example.test', FAKE_KEY):
                self.assertNotIn(private, wire)
            self.assertEqual(body['last_observation_ids'], [])
            for observation in body['observations']:
                self.assertEqual(set(observation), {'tool', 'status', 'signals'})
                self.assertTrue(set(observation['signals']) <= OBSERVATION_SIGNALS)

    def test_legacy_planner_can_still_provide_local_brief_without_fake_runtime(self):
        service, opener = self.agent()
        planner = Mock()
        planner.plan_business.return_value = plan('query', query_focus='brief')
        service.planner = planner
        result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '这家店最近数据情况怎么样'})
        self.assertEqual(result['scope']['shop_id'], A)
        self.assertTrue(result['insight']['candidates'])
        self.assertNotIn('agent_run', result)
        planner.plan.assert_not_called()
        planner.plan_agent_step.assert_not_called()
        self.assertEqual(self.collection.starts, [])


if __name__ == '__main__':
    unittest.main()
