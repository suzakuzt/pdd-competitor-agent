"""Selection requests directly obtain evidence through the real workspace."""
import unittest
from unittest.mock import patch

from tests import test_agent_framework_business as fixtures
from tests.test_agent_business import plan
from tests.test_agent_operations import A, B
from tests.test_agent_runtime import finish, tool
from pdd_monitor.agent_local import _plan
from pdd_monitor.agent_business import analysis_shop_choice_requested


class SelectionBusinessTests(unittest.TestCase):
    setUp = fixtures.FrameworkBusinessTests.setUp
    wait_for_workers = fixtures.FrameworkBusinessTests.wait_for_workers
    agent = fixtures.FrameworkBusinessTests.agent
    settle = fixtures.FrameworkBusinessTests.settle
    user_bodies = fixtures.FrameworkBusinessTests.user_bodies

    def test_direct_selection_avoids_direction_question_and_preserves_privacy(self):
        for message in ('帮我选品', '筛值得跟踪的商品', '哪些值得跟', '先看增长'):
            with self.subTest(message=message):
                service, opener = self.agent(finish())
                with patch.object(service.planner, 'plan_business', side_effect=AssertionError('should not ask direction')):
                    result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': message})
                self.assertEqual(result['insight']['decision']['evidence_state'], 'tracking_candidates')
                self.assertEqual(result['observation_ids'], [111, 112])
                self.assertEqual(result['next_question'], result['insight']['decision']['next_question'])
                self.assertLessEqual(len(result['next_actions']), 2)
                self.assertEqual(result['agent_run']['stop_reason'], 'finished')
                self.assertEqual(opener.open.call_count, 1)
                body = self.user_bodies(opener)[0]
                for private in ('商品1', '合成甲店', 'headline', 'snapshot', A):
                    self.assertNotIn(private, str(body))
                self.assertEqual(self.collection.starts, [])

    def test_missing_shop_asks_real_choices_without_model_or_current_shop_guess(self):
        service, opener = self.agent()
        result = self.settle(service, {'workspace': True, 'message': '帮我选品'})
        self.assertEqual({row['label'] for row in result['shop_choices']}, {'合成甲店', '合成乙店'})
        self.assertNotIn('insight', result)
        service.query_factory.assert_not_called()
        opener.open.assert_not_called()
        self.assertEqual(self.collection.starts, [])

    def category_setup(self):
        self.collection.targets[0]['shop_category'] = 'pets'
        original = self.collection.shop_directory
        def directory():
            result = original()
            result['shop_categories'].append({'id': 'pets', 'label': '宠物分类'})
            return result
        self.collection.shop_directory = directory

    def test_category_selection_never_analyzes_current_other_category(self):
        self.category_setup()
        for category_as_selector in (False, True):
            service, opener = self.agent(plan('query', selector='二次元' if category_as_selector else '',
                category='' if category_as_selector else '二次元', query_focus='brief'), finish())
            first = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我从二次元选品'})
            self.assertEqual([row['label'] for row in first['shop_choices']], ['合成乙店'])
            service.query_factory.assert_not_called()
            second = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我选品',
                                          'conversation_id': first['conversation_id']})
            self.assertEqual([row['label'] for row in second['shop_choices']], ['合成乙店'])
            service.query_factory.assert_not_called()
            chosen = self.settle(service, {'workspace': True, 'shop_id': A,
                'message': second['shop_choices'][0]['message'], 'conversation_id': first['conversation_id']})
            self.assertEqual(chosen['scope']['shop_id'], B)
            self.assertEqual(chosen['insight']['decision']['items'], [])
            self.assertEqual(opener.open.call_count, 2)
        self.assertEqual(self.collection.starts, [])

    def test_unknown_category_stays_unresolved_without_fallback(self):
        self.category_setup()
        service, opener = self.agent(plan('query', category='食品', query_focus='brief'))
        first = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '从食品分类帮我选品'})
        self.assertNotIn('insight', first)
        self.assertNotIn('shop_choices', first)
        self.assertIn('食品', first['answer'])
        second = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我选品',
                                      'conversation_id': first['conversation_id']})
        self.assertNotIn('insight', second)
        self.assertNotIn('shop_choices', second)
        service.query_factory.assert_not_called()
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(self.collection.starts, [])

    def test_category_membership_change_before_choosing_cannot_switch_to_page_store(self):
        self.category_setup()
        service, opener = self.agent(plan('query', category='二次元', query_focus='brief'))
        first = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '二次元分类帮我选品'})
        self.collection.targets[1]['shop_category'] = 'pets'
        selected = self.settle(service, {'workspace': True, 'shop_id': A,
            'message': first['shop_choices'][0]['message'], 'conversation_id': first['conversation_id']})
        self.assertNotIn('insight', selected)
        service.query_factory.assert_not_called()
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(self.collection.starts, [])

    def test_product_keyword_is_not_locally_inferred_as_store_category(self):
        self.category_setup()
        query_plan = _plan('search', limit=5)
        query_plan['terms'] = ['猫粮']
        service, opener = self.agent(plan('query'), query_plan, finish())
        result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我查猫粮商品'})
        self.assertEqual(result['scope']['shop_id'], A)
        self.assertNotIn('shop_choices', result)
        self.assertEqual(result['tool_calls'][0]['tool'], 'search')
        self.assertEqual(result['tool_calls'][0]['criteria']['terms'], ['猫粮'])
        self.assertEqual(opener.open.call_count, 3)
        self.assertEqual(self.collection.starts, [])

    def test_named_other_shop_stays_with_planner_and_never_uses_page_store(self):
        service, opener = self.agent(plan('query', selector='合成乙店', query_focus='brief'), finish())
        result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我看看合成乙店哪些值得跟'})
        self.assertEqual(result['scope']['shop_id'], B)
        self.assertEqual(result['insight']['decision']['items'], [])
        self.assertEqual(result['insight']['decision']['evidence_state'], 'data_needed')
        self.assertEqual(opener.open.call_count, 2)
        self.assertEqual(self.collection.starts, [])

    def test_secondary_read_does_not_replace_decision_or_its_card_ordinals(self):
        service, _ = self.agent(tool('compare_growth', comparison='day_before', limit=3), finish())
        result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': '帮我选品'})
        self.assertEqual(result['insight']['decision']['comparison_key'], 'recent')
        self.assertEqual(result['observation_ids'], [111, 112])
        self.assertEqual([row['observation_id'] for row in result['insight']['decision']['items']], [111, 112])
        self.assertIn(113, result['evidence_observation_ids'])
        self.assertEqual(self.collection.starts, [])

    def test_live_analysis_choice_phrase_corrects_wrong_directory_plan(self):
        self.category_setup()
        phrases = (
            '帮我从二次元分类里选品，先让我选择一家具体店铺',
            '我想从二次元分类跟品，先选择具体店铺',
            '从二次元分类选品，先看一下再选择一家店铺',
        )
        for message in phrases:
            with self.subTest(message=message):
                service, opener = self.agent(plan('directory', category='二次元'))
                result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': message})
                self.assertEqual([row['label'] for row in result['shop_choices']], ['合成乙店'])
                self.assertEqual(result['task_brief']['owner'], '选品助手')
                self.assertNotIn('choices', result)
                self.assertNotIn('allow_multiple', result)
                self.assertNotIn('operation', result)
                self.assertNotIn('dialogue_token', result)
                service.query_factory.assert_not_called()
                self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(self.collection.starts, [])

    def test_analysis_choice_recovers_omitted_actual_category_without_page_fallback(self):
        self.category_setup()
        service, opener = self.agent(plan('directory'))
        result = self.settle(service, {'workspace': True, 'shop_id': A,
            'message': '帮我从二次元分类里选品，先让我选择一家具体店铺'})
        self.assertEqual([row['label'] for row in result['shop_choices']], ['合成乙店'])
        self.assertNotIn('choices', result)
        service.query_factory.assert_not_called()
        self.assertEqual(opener.open.call_count, 1)

    def test_analysis_choice_without_category_requires_store_selection_even_with_page_shop(self):
        self.category_setup()
        for action in ('directory', 'query'):
            service, opener = self.agent(plan(action))
            result = self.settle(service, {'workspace': True, 'shop_id': A,
                'message': '帮我选品，先让我选择一家具体店铺'})
            self.assertEqual({row['label'] for row in result['shop_choices']}, {'合成甲店', '合成乙店'})
            self.assertNotIn('insight', result)
            self.assertNotIn('operation', result)
            service.query_factory.assert_not_called()
            self.assertEqual(opener.open.call_count, 1)

    def test_analysis_choice_unknown_category_cannot_expand_to_all_stores(self):
        self.category_setup()
        for category, selector in (('', ''), ('食品', ''), ('', '食品')):
            service, opener = self.agent(plan('directory', category=category, selector=selector))
            result = self.settle(service, {'workspace': True, 'shop_id': A,
                'message': '帮我从食品分类选品，先选择一家店铺'})
            self.assertNotIn('shop_choices', result)
            self.assertNotIn('insight', result)
            self.assertNotIn('choices', result)
            service.query_factory.assert_not_called()
            self.assertEqual(opener.open.call_count, 1)

    def test_shop_list_for_collection_stays_original_directory_flow(self):
        self.category_setup()
        service, opener = self.agent()
        message = '先列二次元店铺然后我看需要采集哪些'
        result = self.settle(service, {'workspace': True, 'shop_id': A, 'message': message})
        self.assertTrue(result['allow_multiple'])
        self.assertTrue(result['directory_read'])
        self.assertEqual([row['label'] for row in result['choices']], ['合成乙店'])
        self.assertNotIn('shop_choices', result)
        service.query_factory.assert_not_called()
        opener.open.assert_not_called()
        self.assertEqual(self.collection.starts, [])

    def test_analysis_choice_guard_does_not_generalize_all_selection_or_mixed_operations(self):
        for text in ('帮我选品', '帮我从二次元选品', '先列二次元店铺然后我看需要采集哪些',
                     '帮我选品，先选择一家店铺采集', '不要选品，先选择一家店铺',
                     '帮我从二次元选品，列出店铺名单让我选', '选择一家店铺'):
            self.assertFalse(analysis_shop_choice_requested(text), text)


if __name__ == '__main__':
    unittest.main()
