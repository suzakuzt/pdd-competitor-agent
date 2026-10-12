"""Workspace model transport uses bounded facts; legacy privacy is unchanged."""
import json
import unittest
from unittest.mock import Mock

from pdd_monitor.agent_deepseek import DeepSeekPlanner
from pdd_monitor.agent_workspace_protocol import model_packet, validate_step, tool_catalog
from test_agent_deepseek import FAKE_KEY, Response, completion


FINISH = dict(action='finish', tool='', arguments={}, answer='已核对，先给你看建议。', next_question='')


class WorkspaceProtocolTests(unittest.TestCase):
    def test_previous_complete_date_is_advertised_as_read_only_actual_interval(self):
        tool = next(row for row in tool_catalog() if row['name'] == 'analyze_products')
        self.assertIn('previous', tool['arguments']['focus'].split('|'))
        self.assertIn('区间总增量', tool['description'])
        value = dict(action='tool', tool='analyze_products', arguments={'shop_id': 'shop_' + 'a' * 24, 'focus': 'previous'}, answer='', next_question='')
        self.assertEqual(validate_step(value), value)

    def test_known_forecast_statuses_are_human_prose_without_changing_numbers(self):
        value = dict(FINISH, answer='completed_backtest_windows=0；insufficient_data；prediction_generated=false；not_run；已有8天。')
        result = validate_step(value)
        self.assertEqual(result['answer'], '真实回测尚未运行；数据不足；本轮未生成预测；尚未运行；已有8天。')

    def test_management_is_handled_in_conversation_not_navigation_catalog(self):
        navigation = next(row for row in tool_catalog() if row['name'] == 'open_module')
        self.assertNotIn('manage', navigation['arguments']['module'].split('|'))
        self.assertIn('list_shops', navigation['description'])
        self.assertIn('管理弹窗', navigation['description'])
        # Earlier model replies remain a supported redirect in the runtime.
        legacy = dict(action='tool', tool='open_module', arguments={'module': 'manage'}, answer='', next_question='')
        self.assertEqual(validate_step(legacy), legacy)

    def test_real_summary_and_assistant_context_reach_model_without_secrets(self):
        opener = Mock()
        opener.open.return_value = Response(completion(FINISH))
        planner = DeepSeekPlanner(lambda: FAKE_KEY, opener=opener)
        context = {'capabilities': tool_catalog(), 'last_products': [{'title': '合成商品', 'observation_id': 13}]}
        result = planner.plan_workspace('检查全部店铺', [{'role': 'assistant', 'text': '上轮已核对甲店'}], context, [])
        self.assertEqual(result, FINISH)
        wire = json.loads(opener.open.call_args.args[0].data)
        data = json.loads(wire['messages'][1]['content'])
        self.assertEqual(data['context']['last_products'][0]['title'], '合成商品')
        self.assertEqual(data['history'][0]['role'], 'assistant')
        self.assertNotIn(FAKE_KEY, json.dumps(wire))
        self.assertTrue(planner.last_diagnostics['business_context_sent'])

    def test_short_new_goal_reaches_model_alongside_prior_history_and_navigation_is_only_ready(self):
        opener = Mock()
        next_step = dict(action='tool', tool='list_shops', arguments={'include_deleted': True}, answer='先核对店铺目录。', next_question='')
        opener.open.return_value = Response(completion(next_step))
        planner = DeepSeekPlanner(lambda: FAKE_KEY, opener=opener)
        context = {'capabilities': tool_catalog(), 'task': {'goal': '管理店铺', 'stage': 'working'},
                   'last_results': [{'tool': 'open_module', 'status': 'completed',
                                     'result': {'requested_module': 'products', 'navigation_ready': True, 'saved': False}}]}
        result = planner.plan_workspace('管理店铺', [{'role': 'user', 'text': '打开刚才这家店的商品筛选模块'},
                             {'role': 'assistant', 'text': '可以点击下方入口查看商品。'}], context, [])
        self.assertEqual(result, next_step)
        wire = json.loads(opener.open.call_args.args[0].data)
        data = json.loads(wire['messages'][1]['content'])
        self.assertEqual(data['message'], '管理店铺')
        self.assertEqual(data['context']['task']['goal'], data['message'])
        self.assertEqual(data['context']['last_results'][0]['result']['navigation_ready'], True)
        self.assertIn('无论长短都优先于旧任务', wire['messages'][0]['content'])
        self.assertIn('先list_shops展示真实目录', wire['messages'][0]['content'])
        self.assertIn('不得声称页面已经打开', wire['messages'][0]['content'])

    def test_private_fields_rejected_before_network(self):
        for field in ['cookie', 'server_payload', 'management_key', 'image_url', 'api_key', 'authorization', 'source_url']:
            with self.subTest(field=field):
                opener = Mock()
                planner = DeepSeekPlanner(lambda: FAKE_KEY, opener=opener)
                with self.assertRaises(ValueError):
                    planner.plan_workspace('检查', [], {'last_results': [{field: 'secret'}]}, [])
                opener.open.assert_not_called()

    def test_key_hidden_in_title_is_not_transmitted(self):
        opener = Mock()
        planner = DeepSeekPlanner(lambda: FAKE_KEY, opener=opener)
        with self.assertRaises(ValueError):
            planner.plan_workspace('检查', [], {'last_products': [{'title': FAKE_KEY}]}, [])
        opener.open.assert_not_called()

    def test_unknown_tool_and_extra_args_are_rejected(self):
        for tool, args in [('shell', {'command': 'x'}), ('list_shops', {'execute': True})]:
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                validate_step(dict(action='tool', tool=tool, arguments=args, answer='', next_question=''))

    def test_no_mutation_on_finish(self):
        with self.assertRaises(ValueError): validate_step({**FINISH, 'tool': 'category_create'})

    def test_limits_and_local_paths_are_rejected(self):
        for value in ['C:\\private\\key', 'https://example.test/image', 'data:image/png;base64,AAAA', 'x' * 3501]:
            with self.subTest(value=value[:20]), self.assertRaises(ValueError):
                model_packet({'last_products': [{'title': value}]}, [])

    def test_nonfinite_data_is_rejected(self):
        with self.assertRaises(ValueError): model_packet({'task': {'price': float('nan')}}, [])


if __name__ == '__main__': unittest.main()
