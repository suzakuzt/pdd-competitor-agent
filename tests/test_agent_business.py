"""Business dialogue executes only bound local tools; no live capture."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_business import AgentBusiness, validate_business
from pdd_monitor.agent_service import AgentService
from pdd_monitor.agent_deepseek import DeepSeekPlanner
from tests.test_agent_deepseek import Response, completion, FAKE_KEY
from tests import test_agent_operations as opfixtures
A, B = opfixtures.A, opfixtures.B
from tests import test_agent_first_collection as firstfixtures

def plan(action='chat', **values):
    return {'action': action, 'selector': '', 'category': '', 'answer': '先确定你要处理的事项。', 'tool': '', **values}

class BusinessTests(unittest.TestCase):
    setUp = opfixtures.OperationTests.setUp

    def test_previous_complete_date_is_read_only_query_focus(self):
        self.assertEqual(validate_business(plan('query', query_focus='previous'))['query_focus'], 'previous')
        self.assertEqual(validate_business(plan('chat', query_focus='previous'))['query_focus'], '')

    def agent(self, value=None):
        planner = Mock()
        planner.plan_business.return_value = plan() if value is None else value
        agent = AgentService(self.project, planner, operations=self.ops,
                             query_factory=Mock(side_effect=AssertionError('No snapshot for dialogue')))
        agent.business = AgentBusiness(agent)
        return agent

    def settled(self, agent, payload):
        code, result = agent.start(payload)
        if code == 202 and not result.get('operation'):
            rid = result['request_id']
            until = time.monotonic() + 2
            while time.monotonic() < until:
                result = agent.result(rid)[1]
                if result['status'] != 'running': break
                time.sleep(.01)
        return result

    def test_no_shop_message_reaches_actual_planner_without_loading_snapshot(self):
        agent = self.agent()
        result = self.settled(agent, {'workspace': True, 'message': '我想让你帮我安排工作'})
        self.assertTrue(result['assistant'])
        agent.planner.plan_business.assert_called_once_with('我想让你帮我安排工作', [])
        self.assertEqual(self.collection.starts, [])

    def test_free_language_collection_requires_review_of_user_named_exact_target(self):
        agent = self.agent(plan('collect', selector='合成乙店'))
        result = self.settled(agent, {'workspace': True, 'message': '帮我把合成乙店商品收录进来', 'shop_id': A})
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['targets'][0]['shop_id'], B)
        self.assertEqual(self.collection.starts, [])
        code, accepted = agent.start({'operation_confirmation': result['confirmation_token']})
        self.assertEqual(code, 202)
        time.sleep(.08)
        self.assertEqual(self.collection.starts, [{'shop_id': B, 'kind': 'shop'}])
        self.assertEqual(agent.start({'operation_confirmation': result['confirmation_token']})[1]['request_id'], accepted['request_id'])

    def test_invented_selector_never_executes(self):
        agent = self.agent(plan('collect', selector='合成乙店'))
        result = self.settled(agent, {'workspace': True, 'message': '帮我整理业务'})
        self.assertTrue(result['assistant']); self.assertEqual(self.collection.starts, [])

    def test_daily_request_is_interpreted_without_creating_implicit_schedule(self):
        agent = self.agent(plan('batch'))
        result = self.settled(agent, {'workspace': True, 'message': '每天采集我选的店铺'})
        self.assertEqual(result['tool'], 'batch'); agent.planner.plan_business.assert_called_once()
        self.assertEqual(self.collection.starts, [])

    def test_enable_without_prior_task_asks_instead_of_defaulting_current_shop(self):
        agent = self.agent()
        result = self.settled(agent, {'workspace': True, 'message': '已经启用了', 'shop_id': A})
        self.assertTrue(result['assistant']);self.assertEqual(self.collection.starts, [])

    def test_business_schema_rejects_arbitrary_programs_and_extra_fields(self):
        for value in [plan('shell'), plan('chat', tool='terminal'), {**plan(), 'command': 'run'}, {**plan(), 'selector': ['x']}]:
            with self.assertRaises(ValueError): validate_business(value)

    def test_fixed_deepseek_business_transport_only_sends_user_dialogue(self):
        value = plan('category_create', category='宠物')
        opener = Mock(); opener.open.return_value = Response(completion(value))
        planner = DeepSeekPlanner(lambda: FAKE_KEY, opener=opener)
        self.assertEqual(planner.plan_business('新增宠物分类', [{'role': 'user', 'text': '准备做宠物'}]), value)
        request = json.loads(opener.open.call_args.args[0].data)
        self.assertIn('category_create', request['messages'][0]['content'])
        self.assertNotIn(A, json.dumps(request)); self.assertNotIn(FAKE_KEY, json.dumps(request))
        opener.open.assert_called_once()

class FirstRetryBusinessTests(unittest.TestCase):
    setUp = firstfixtures.AgentFirstCollectionTests.setUp
    make_service = firstfixtures.AgentFirstCollectionTests.make_service
    record_fixture_intake = firstfixtures.AgentFirstCollectionTests.record_fixture_intake
    evidence = firstfixtures.AgentFirstCollectionTests.evidence
    runner = firstfixtures.AgentFirstCollectionTests.runner
    start = firstfixtures.AgentFirstCollectionTests.start
    status = firstfixtures.AgentFirstCollectionTests.status
    wait_for = firstfixtures.AgentFirstCollectionTests.wait_for

    def test_category_creation_and_assignment_use_original_revision_checked_service(self):
        agent = AgentService(self.root, Mock(), operations=self.ops); agent.business = AgentBusiness(agent)
        before = self.service.shop_directory()['management_revision']
        preview = agent.business.execute(plan('category_create', category='合成宠物'), {'message': '新增合成宠物分类'})
        self.assertEqual(self.service.shop_directory()['management_revision'], before)
        saved = agent.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.assertEqual(saved['answer'], '已保存。')
        self.assertEqual(self.service.shop_directory()['management_revision'], before + 1)
        preview = agent.business.execute(plan('category_set', selector='合成核验店', category='合成宠物'), {'message': '把合成核验店归到合成宠物'})
        assigned = agent.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.assertEqual(assigned['answer'], '已保存。')
        directory = self.service.shop_directory()
        label = next(row['id'] for row in directory['shop_categories'] if row['label'] == '合成宠物')
        self.assertEqual(directory['targets'][0]['shop_category'], label)

    def test_changed_management_revision_requires_new_confirmation(self):
        agent = AgentService(self.root, Mock(), operations=self.ops); agent.business = AgentBusiness(agent)
        preview = agent.business.execute(plan('category_create', category='合成宠物'), {'message': '新增合成宠物分类'})
        self.service.manage_shop({'operation': 'category_create', 'category_name': '合成二次元', 'expected_revision': self.service.shop_directory()['management_revision']})
        result = agent.start({'operation_confirmation': preview['confirmation_token']})[1]
        self.assertNotEqual(result['answer'], '已保存。')
        self.assertFalse(any(row['label'] == '合成宠物' for row in self.service.shop_directory()['shop_categories']))

    def test_connected_reply_retries_only_bound_failed_first_child_after_confirmation(self):
        agent = AgentService(self.root, Mock(), operations=self.ops)
        agent.business = AgentBusiness(agent)
        accepted = agent.start({'message': '采集合成核验店'})[1]
        self.assertEqual(accepted['status'], 'awaiting_confirmation')
        self.assertEqual(len(self.service.state['jobs']), 1)
        accepted = agent.start({'operation_confirmation': accepted['confirmation_token']})[1]
        self.wait_for(lambda: len(self.service.state['jobs']) == 2)
        self.result_override = {'status': 'needs_browser', 'message': 'Synthetic disconnected'}
        self.service.tick()
        self.wait_for(lambda: self.ops.result(accepted['request_id'])[1]['status'] == 'paused')
        old = deepcopy(self.service.state['jobs'][-1])
        # An executed synthetic worker must retain the same terminal journal
        # evidence required before an actual stopped capture can be retried.
        from pdd_monitor.collection_log import begin_attempt, finish_attempt
        journal = self.root / 'state/collection_attempts'
        begun = begin_attempt(journal, trigger_kind='manual',
                              owner_label='SYNTHETIC Agent retry ' + old['id'], shop_id=old['shop_id'])
        self.assertTrue(begun['acquired'])
        finish_attempt(journal, begun['attempt']['attempt_id'], begun['owner_token'],
                       status='failed', reason='Synthetic disconnected')
        payload = {'workspace': True, 'message': '已经启用了', 'operation_request': accepted['request_id'], 'shop_id': 'shop_' + 'f' * 24}
        preview = agent.start(payload)[1]
        self.assertEqual(preview['status'], 'awaiting_confirmation')
        self.assertEqual(len(self.service.state['jobs']), 2)
        with patch.object(self.service, '_capture_lock_status', return_value={'status': 'free'}), patch.object(self.service, 'onboard_collect', wraps=self.service.onboard_collect) as original:
            receipt = agent.start({'operation_confirmation': preview['confirmation_token']})[1]
            self.assertEqual(receipt['status'], 'running', receipt)
            original.assert_called_once_with({'id': old['onboarding_id'], 'retry': True})
        self.assertEqual(self.service.state['jobs'][1], old)
        self.assertEqual(self.service.state['jobs'][-1]['shop_id'], old['shop_id'])
        self.assertNotEqual(self.service.state['jobs'][-1]['id'], old['id'])
        self.assertEqual(agent.start({'operation_confirmation': preview['confirmation_token']})[1]['request_id'], receipt['request_id'])
        self.result_override = None
        self.service.tick()
        self.wait_for(lambda: self.ops.result(receipt['request_id'])[1]['status'] != 'running')
        self.assertEqual(self.ops.result(receipt['request_id'])[1]['status'], 'completed')
