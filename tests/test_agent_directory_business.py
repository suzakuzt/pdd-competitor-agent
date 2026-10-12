"""Directory questions must not analyze the current shop or start collection."""
from copy import deepcopy
import time
import unittest
from unittest.mock import Mock

from tests.test_agent_business import BusinessTests, plan
from tests.test_agent_operations import A, B, CAT


class DirectoryBusinessTests(unittest.TestCase):
    setUp = BusinessTests.setUp
    agent = BusinessTests.agent
    settled = BusinessTests.settled

    def test_exact_user_complaint_lists_anime_and_ignores_selected_pet_shop(self):
        self.collection.targets[0]['shop_category'] = 'pets'
        original = self.collection.shop_directory
        def directory():
            result = original()
            result['shop_categories'].append({'id': 'pets', 'label': '宠物分类'})
            for row in result['targets']:
                row.update(reference_run_id='r-'+row['shop_id'], reference_observed_to='2026-10-10T08:00:00Z',
                           reference_row_count=19, has_complete_run=True)
            return result
        self.collection.shop_directory = directory
        agent = self.agent(plan('query', query_focus='brief'))
        result = self.settled(agent, {'workspace': True, 'shop_id': A,
            'message': '帮我把二次元店铺都列一下然后我看下哪些需要采集数据'})
        self.assertEqual(result['status'], 'awaiting_choice', result)
        self.assertTrue(result['allow_multiple'])
        self.assertTrue(result['directory_read'])
        self.assertEqual([row['label'] for row in result['choices']], ['合成乙店'])
        self.assertIn('二次元', result['message'])
        self.assertIn('19', result['choices'][0]['note'])
        self.assertEqual(result['task_brief']['owner'], '店铺管家')
        agent.planner.plan_business.assert_not_called()
        agent.query_factory.assert_not_called()
        self.assertEqual(self.collection.starts, [])

    def test_directory_plan_is_a_separate_model_tool(self):
        agent = self.agent(plan('directory', category='二次元'))
        result = self.settled(agent, {'workspace': True, 'shop_id': A, 'message': '请把二次元商家给我过目'})
        self.assertTrue(result['allow_multiple'], result)
        self.assertEqual(len(result['choices']), 2)
        agent.planner.plan_business.assert_called_once()
        agent.query_factory.assert_not_called()
        self.assertEqual(self.collection.starts, [])

    def test_listing_then_select_subset_and_cancel_never_starts_collection(self):
        agent = self.agent()
        result = self.settled(agent, {'workspace': True, 'shop_id': A, 'message': '二次元有哪些店铺'})
        cid = result['conversation_id']
        selected = next(row['id'] for row in result['choices'] if row['label'] == '合成乙店')
        _, preview = agent.start({'conversation_id': cid,
            'operation_choice': {'token': result['dialogue_token'], 'options': [selected]}})
        self.assertEqual(preview['status'], 'awaiting_confirmation', preview)
        self.assertEqual([row['shop_id'] for row in preview['targets']], [B])
        self.assertEqual(self.collection.starts, [])
        _, cancelled = agent.start({'conversation_id': cid, 'operation_context': preview['dialogue_token'], 'message': '取消'})
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(self.collection.starts, [])
        agent.query_factory.assert_not_called()

    def test_explicit_confirm_collects_only_selected_named_shop(self):
        agent = self.agent()
        result = self.settled(agent, {'workspace': True, 'shop_id': A, 'message': '列出二次元店铺'})
        selected = next(row['id'] for row in result['choices'] if row['label'] == '合成乙店')
        _, preview = agent.start({'conversation_id': result['conversation_id'],
            'operation_choice': {'token': result['dialogue_token'], 'options': [selected]}})
        self.assertEqual(self.collection.starts, [])
        _, accepted = agent.start({'conversation_id': result['conversation_id'], 'operation_confirmation': preview['confirmation_token']})
        for _ in range(100):
            if self.collection.starts:
                break
            time.sleep(.01)
        self.assertEqual(self.collection.starts, [{'shop_id': B, 'kind': 'shop'}])
        for _ in range(100):
            if agent.result(accepted['request_id'])[1]['status'] not in ('running', 'cancelling'):
                break
            time.sleep(.01)

    def test_unknown_category_does_not_fall_back_to_selected_shop(self):
        agent = self.agent()
        result = self.settled(agent, {'workspace': True, 'shop_id': A, 'message': '把食品分类的店铺列出来'})
        self.assertTrue(result['assistant'], result)
        self.assertFalse(result.get('choices'))
        self.assertFalse(result.get('insight'))
        self.assertIn('食品', result['answer'])
        self.assertEqual(self.collection.starts, [])
        agent.query_factory.assert_not_called()

    def test_plain_collect_command_still_uses_original_confirmed_category_flow(self):
        agent = self.agent()
        result = self.settled(agent, {'workspace': True, 'message': '采集二次元店铺', 'shop_id': A})
        self.assertEqual(result['status'], 'awaiting_confirmation', result)
        self.assertFalse(result.get('allow_multiple'))
        self.assertEqual(self.collection.starts, [])
        agent.planner.plan_business.assert_not_called()

    def test_invented_model_category_never_lists_unmentioned_scope(self):
        agent = self.agent(plan('directory', category='二次元'))
        result = self.settled(agent, {'workspace': True, 'message': '你好', 'shop_id': A})
        self.assertTrue(result['assistant'])
        self.assertFalse(result.get('choices'))
        agent.query_factory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
