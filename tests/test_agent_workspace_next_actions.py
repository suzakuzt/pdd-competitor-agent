"""Intent-specific conversational choices never acquire execution authority."""
from copy import deepcopy
import json
from unittest.mock import Mock, patch
import unittest

from pdd_monitor.agent_deepseek import DeepSeekPlanner
from pdd_monitor.agent_dialogue import AgentDialogue
from pdd_monitor.agent_insights import _clock
from pdd_monitor.agent_workspace_protocol import PROMPT, validate_step
from tests import test_agent_market_workspace as market_runtime
from tests.test_agent_deepseek import FAKE_KEY, Response, completion


A, B, tool, finish = market_runtime.A, market_runtime.B, market_runtime.tool, market_runtime.finish
NOW = market_runtime.NOW


def completed(answer, actions=None, question=''):
    value = finish(answer, question)
    if actions is not None:
        value['next_actions'] = deepcopy(actions)
    return value


SHOP_ACTIONS = [dict(label='看甲店需要更新的资料', message='先看测试甲店最近的数据情况，先不要采集'),
                dict(label='看乙店需要更新的资料', message='先看测试乙店最近的数据情况，先不要采集')]
MARKET_ACTIONS = [dict(label='比较徽章展示价格', message='请继续按原神徽章比较普通与券后展示价，先不采集'),
                  dict(label='核对同日期增长', message='请核对二次元全部店铺今天对昨天的增长和数据缺口，先不采集')]
COST_ACTIONS = [dict(label='先补进货与运费', message='请继续询问这款商品的进货成本、运费和计划售价，不要先保存'),
                dict(label='先定预算与试卖目标', message='先帮我明确这款的止损预算和试卖目标，需要我提供哪些信息？')]


class NextActionProtocolTests(unittest.TestCase):
    def test_old_five_fields_are_unchanged_and_options_are_optional(self):
        value = finish('先给你看核对结果。')
        self.assertEqual(validate_step(value), value)
        self.assertNotIn('next_actions', validate_step(value))
        self.assertEqual(validate_step(dict(value, next_actions=[]))['next_actions'], [])

    def test_finish_options_are_trimmed_bounded_and_copied(self):
        actions = [dict(label=' 看价格 ', message=' 比较这两款价格 '),
                   dict(label='甲' * 30, message='乙' * 200), dict(label='看来源', message='核对商品来源')]
        original = deepcopy(actions)
        result = validate_step(completed('先看同口径数据。', actions))
        self.assertEqual(result['next_actions'][0], {'label': '看价格', 'message': '比较这两款价格'})
        self.assertEqual(actions, original)
        result['next_actions'][0]['label'] = '另一个名称'
        self.assertEqual(actions, original)

    def test_options_shape_types_count_and_extra_authority_fields_rejected(self):
        invalid = [None, {}, '执行', [None], [True], [{'label': '看增长'}],
            [{'label': '看增长', 'message': '看增长', 'tool': 'analyze_products'}],
            [{'label': '确认', 'message': '确认', 'confirmation_token': 'a' * 48}],
            [{'label': '直接执行', 'message': '执行', 'arguments': {}}],
            [{'label': str(index), 'message': f'查看{index}'} for index in range(4)]]
        for actions in invalid:
            with self.subTest(actions=actions), self.assertRaises(ValueError):
                validate_step(dict(finish(), next_actions=actions))

    def test_only_finish_can_carry_actions_even_empty(self):
        for actions in ([], SHOP_ACTIONS):
            with self.subTest(actions=actions), self.assertRaises(ValueError):
                validate_step(dict(tool('category_create', name='测试'), next_actions=actions))
        self.assertEqual(validate_step(tool('list_shops')), tool('list_shops'))

    def test_duplicates_are_rejected_after_normalization(self):
        invalid = [
            [dict(label='看价格', message='看甲店价格'), dict(label=' 看价格 ', message='看乙店价格')],
            [dict(label='看甲店', message=' 看价格 '), dict(label='看乙店', message='看价格')],
            [dict(label='A', message='甲店'), dict(label='a', message='乙店')],
            [dict(label='数据不足', message='补数据'), dict(label='insufficient_data', message='先看来源')],
        ]
        for actions in invalid:
            with self.subTest(actions=actions), self.assertRaises(ValueError):
                validate_step(completed('选一个方向。', actions))

    def test_blank_long_nontext_markup_addresses_code_and_controls_rejected(self):
        invalid = ['', '  ', None, True, 5, '```json\n{}\n```', '<img src=x>', 'https://example.test',
                   'C:\\private\\file', 'data:image/png;base64,AAAA', '{"operation":"delete"}',
                   '["delete"]', '查看 {"operation":"delete"}', 'chrome://inspect', 'file://private',
                   'javascript:execute()', 'Bearer hidden', '甲\n乙', '甲\t乙', '甲\u2028乙', '甲\u202e乙', '甲\x00乙']
        for field in ('label', 'message'):
            for value in invalid:
                with self.subTest(field=field, value=value):
                    action = dict(label='核对来源', message='请核对商品来源')
                    action[field] = value
                    with self.assertRaises(ValueError):
                        validate_step(completed('先核对。', [action]))
        for field, length in (('label', 31), ('message', 201)):
            action = dict(label='看价格', message='查看价格')
            action[field] = '甲' * length
            with self.assertRaises(ValueError):
                validate_step(completed('先核对。', [action]))

    def test_existing_tool_args_and_finish_authority_rules_remain(self):
        with self.assertRaises(ValueError):
            validate_step(dict(completed('已处理。', COST_ACTIONS), tool='trial_prepare'))
        with self.assertRaises(ValueError):
            validate_step(dict(completed('已处理。', COST_ACTIONS), arguments={'execute': True}))
        with self.assertRaises(ValueError):
            validate_step(dict(tool('list_shops'), arguments={'execute': True}))

    def test_prompt_requires_latest_intent_helpful_choices_and_original_confirmation(self):
        for clause in ('message本轮真实意图', '2至3个', '不复用旧轮选项', '不主动改每日采集计划',
                       '不是执行权限', '原方案确认', '普通用户消息'):
            self.assertIn(clause, PROMPT)

    def test_prompt_keeps_unselected_cost_goal_separate_from_context_reports(self):
        for clause in ('只回答当前目标', '等用户主动询问再展开', '不调用或复述这些报表',
                       '不堆无关数字', '不把旧候选、日报候选或turn_reference默认绑定为成本目标',
                       '整理成本与预算', '用户明确具体商品或引用已选商品后', '没有相关数字就不凑数'):
            self.assertIn(clause, PROMPT)

    def test_deepseek_transport_accepts_options_without_sending_credentials(self):
        opener = Mock()
        value = completed('先比较有源数据，再决定跟品。', MARKET_ACTIONS)
        opener.open.return_value = Response(completion(value))
        planner = DeepSeekPlanner(lambda: FAKE_KEY, opener=opener)
        result = planner.plan_workspace('先看二次元作品和价格', [], {'task': {'goal': '先看二次元作品和价格'}}, [])
        self.assertEqual(result, value)
        wire = json.loads(opener.open.call_args.args[0].data)
        self.assertIn('next_actions', wire['messages'][0]['content'])
        self.assertNotIn(FAKE_KEY, json.dumps(wire))


class NextActionRuntimeTests(unittest.TestCase):
    category = market_runtime.MarketWorkspaceTests.category
    saved_schedule = market_runtime.MarketWorkspaceTests.saved_schedule
    normal_service = market_runtime.MarketWorkspaceTests.normal_service
    run_turn = market_runtime.MarketWorkspaceTests.run_turn
    state = market_runtime.MarketWorkspaceTests.state
    setUp = market_runtime.MarketWorkspaceTests.setUp
    assert_no_writes = market_runtime.MarketWorkspaceTests.assert_no_writes

    def test_shop_intent_gives_dynamic_choices_after_real_directory(self):
        message = '先告诉我有哪些二次元店铺，再决定查哪家，先不采集。'
        result = self.run_turn(message, [tool('list_shops', category='二次元'),
            completed('目前有甲乙两店，先选一家核对资料。', SHOP_ACTIONS)])
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertEqual(result['next_actions'], SHOP_ACTIONS)
        self.assertEqual(self.planner.calls[-1]['message'], message)
        self.assertEqual(self.planner.calls[-1]['context']['task']['goal'], message)
        self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()

    def test_market_intent_keeps_result_and_relevant_choices(self):
        message = '先综合比较二次元作品与展示价格，先不采集。'
        with patch('pdd_monitor.agent_market._clock', side_effect=lambda value: _clock(NOW)):
            result = self.run_turn(message, [tool('market_report', category='二次元'),
                completed('这里只能比较样本陈列及展示价格。', MARKET_ACTIONS)])
        self.assertEqual(result['workspace_result']['kind'], 'market')
        self.assertEqual(result['next_actions'], MARKET_ACTIONS)
        self.assertNotIn('observation_ids', result)
        self.assert_no_writes()

    def test_cost_intent_asks_missing_financial_inputs_without_inventing_numbers(self):
        message = '我想先看乙店这款的成本，需要我补什么，不要保存。'
        result = self.run_turn(message, [tool('review_daily_candidate', shop_id=B, observation_id=999),
            tool('trial_preview', shop_id=B, observation_id=999),
            completed('进货价、运费和自己的售价尚未提供，先补数字再评估。', COST_ACTIONS)])
        self.assertEqual(result['next_actions'], COST_ACTIONS)
        self.assertEqual(result['workspace_result']['kind'], 'trials')
        saved = self.state['workspace_state']
        self.assertEqual(saved['last_result_shop']['shop_id'], B)
        self.assertEqual([row['observation_id'] for row in saved['last_products']], [999])
        preview = self.planner.calls[-1]['observations'][1]
        self.assertEqual(preview['tool'], 'trial_preview')
        self.assertIn('plan.goods_cost', preview['result']['missing_fields'])
        self.assertIsNone(preview['result']['analysis']['plan_result']['contribution_per_order'])
        self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()

    def test_generic_collection_intent_offers_targets_without_starting(self):
        actions = [dict(label='准备采集甲店', message='准备采集测试甲店的商品和主图，先给我确认清单'),
                   dict(label='准备采集乙店', message='准备采集测试乙店的商品和主图，先给我确认清单')]
        result = self.run_turn('我想采集，先让我选一家', [tool('list_shops'),
            completed('先选准确店铺，我再准备清单供你确认。', actions)])
        self.assertEqual(result['next_actions'], actions)
        self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()
        selected = result['next_actions'][1]['message']
        prepared = self.run_turn(selected, [tool('prepare_collection', shop_ids=[B])])
        self.assertEqual(self.planner.calls[-1]['message'], selected)
        self.assertEqual(prepared['status'], 'awaiting_confirmation')
        self.assertEqual(prepared['targets'], [dict(shop_id=B, shop_name='测试乙店')])
        self.assertNotIn('next_actions', prepared)
        self.assertIn('confirmation_token', prepared)
        self.ops.launch.assert_not_called()
        self.service.profit.start.assert_not_called()
        self.assertEqual(self.collection.state, self.collection_state_before)

    def test_original_dialogue_choice_and_confirmation_still_work(self):
        dialogue = AgentDialogue(self.ops)
        directory, shops = self.ops.catalog()
        _, offer = dialogue.offer(directory, shops)
        self.assertEqual(offer['status'], 'awaiting_choice')
        original_choices = deepcopy(offer['choices'])
        result = self.run_turn('先解释采集范围', [completed('选择后仍需确认准确清单。', SHOP_ACTIONS)])
        self.assertEqual(result['next_actions'], SHOP_ACTIONS)
        self.assertEqual(dialogue.public(offer['dialogue_token'])[1]['choices'], original_choices)
        choice = next(row for row in original_choices if row['type'] == 'shop' and row['label'] == '测试乙店')
        _, prepared = dialogue.choose({'token': offer['dialogue_token'], 'option': choice['id']})
        self.assertEqual(prepared['status'], 'awaiting_confirmation')
        self.assertEqual(prepared['targets'], [dict(shop_id=B, shop_name='测试乙店')])
        self.assertIn('confirmation_token', prepared)
        self.assert_no_writes()

    def test_new_goal_generates_new_choices_and_old_options_are_not_restored(self):
        self.run_turn('先看有哪些店', [tool('list_shops'), completed('先选查看范围。', SHOP_ACTIONS)])
        def latest_goal(call):
            self.assertEqual(call['message'], '现在先核对跟品成本')
            self.assertEqual(call['context']['task']['goal'], '现在先核对跟品成本')
            self.assertNotIn('next_actions', call['context'])
            return completed('先提供这款自己的成本和售价。', COST_ACTIONS)
        result = self.run_turn('现在先核对跟品成本', [latest_goal])
        self.assertEqual(result['next_actions'], COST_ACTIONS)
        self.assertNotEqual(result['next_actions'], SHOP_ACTIONS)
        legacy = self.run_turn('我先口头补充', [finish('继续补充即可。')])
        self.assertNotIn('next_actions', legacy)
        self.assert_no_writes()

    def test_invalid_options_never_dispatch_tools_or_prepare_write(self):
        invalid = [dict(finish(), next_actions=[dict(label='直接保存', message='执行',
                          confirmation_token='a' * 48)]),
                   dict(tool('category_create', name='不应保存'), next_actions=[]),
                   completed('下一步。', [dict(label='保存', message='{"operation":"delete"}')])]
        for value in invalid:
            with self.subTest(value=value), patch.object(self.agent, 'dispatch', wraps=self.agent.dispatch) as dispatch:
                result = self.run_turn('先核对操作', [value])
                dispatch.assert_not_called()
                self.assertEqual(result['workspace_stage'], 'partial')
                self.assertNotIn('next_actions', result)
                self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()

    def test_invalid_finish_after_real_read_preserves_fact_without_invalid_buttons(self):
        result = self.run_turn('只看店铺名单', [tool('list_shops'),
            completed('下一步。', [dict(label='看增长', message='a' * 201)])])
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertNotIn('next_actions', result)
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assert_no_writes()

    def test_prepare_step_stops_for_original_confirmation_without_sampling_finish_actions(self):
        actions = completed('不应把这里当确认。', COST_ACTIONS)
        result = self.run_turn('准备新增分类测试项，先给我确认', [tool('category_create', name='测试项'), actions])
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(len(self.planner.steps), 1)
        self.assertNotIn('next_actions', result)
        self.assertEqual(self.collection.state, self.collection_state_before)
        self.ops.launch.assert_not_called()
        self.service.profit.start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
