"""Isolated continuous-analysis contract; no real model, store or collection."""
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock

from pdd_monitor.agent_runtime import (
    AgentRuntime, TOOL_REGISTRY, clean_next_question, safe_observations,
    validate_agent_step, validate_tool_arguments,
)
from pdd_monitor.agent_deepseek import API_ENDPOINT, DeepSeekPlanner
from tests.test_agent_deepseek import FAKE_KEY, Response, completion


def tool(name, **arguments):
    return {'action': 'tool', 'tool': name, 'arguments': arguments, 'next_question': ''}


def finish(question='要继续查看这些商品的历史变化吗？'):
    return {'action': 'finish', 'tool': '', 'arguments': {}, 'next_question': question}


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


class AgentRuntimeTests(unittest.TestCase):
    def planner(self, *steps):
        planner = Mock()
        planner.supports_agent_runtime = True
        planner.plan_agent_step.side_effect = steps or [finish()]
        return planner

    def test_observes_local_result_then_dynamically_selects_and_finishes(self):
        planner = self.planner(tool('compare_growth', comparison='yesterday'), finish())
        dispatch = Mock(side_effect=[{'answer': '本机店名与销量秘密', 'rows': [{'sales': 876543}]}, {'answer': '本机增长'}])
        observe = Mock(side_effect=[['growth_available', 'products_available'], ['comparable_days', 'provisional_identity']])
        updates = []
        result = AgentRuntime(planner, dispatch, observe=observe, on_event=updates.append).run('最近情况如何？')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['stop_reason'], 'finished')
        self.assertEqual(result['model_requests'], 2)
        self.assertEqual([row['tool'] for row in result['results']], ['shop_brief', 'compare_growth'])
        self.assertEqual(dispatch.call_args_list[1].args, ('compare_growth', {'comparison': 'yesterday', 'limit': 5}))
        self.assertIn('growth_available', planner.plan_agent_step.call_args_list[0].args[1][0]['signals'])
        self.assertEqual(len(planner.plan_agent_step.call_args_list[1].args[1]), 2)
        sent = str(planner.plan_agent_step.call_args_list)
        self.assertNotIn('本机店名', sent)
        self.assertNotIn('876543', sent)
        self.assertEqual([row['status'] for row in updates], ['running', 'completed', 'running', 'completed'])
        self.assertEqual([row['label'] for row in result['events']], ['查看店铺近况', '核对跨日增长'])
        self.assertTrue(all(set(row) == {'tool', 'label', 'status', 'step'} for row in updates))

    def test_default_observer_sends_no_local_data(self):
        planner = self.planner()
        local = {'observations': [{'shop_name': 'LOCAL_SECRET'}], 'signals': ['LOCAL_SECRET'], 'answer': 'LOCAL_SECRET'}
        result = AgentRuntime(planner, Mock(return_value=local)).run('查看近况')
        self.assertEqual(result['results'][0]['result'], local)
        self.assertEqual(planner.plan_agent_step.call_args.args[1], [{'tool': 'shop_brief', 'status': 'completed', 'signals': []}])

    def test_invalid_observation_stops_without_sending_to_model(self):
        for signals in ('growth_available', ['LOCAL_SECRET'], [{'count': 10}], ['growth_available', 123], None):
            with self.subTest(signals=signals):
                planner = self.planner()
                result = AgentRuntime(planner, Mock(return_value={'answer': 'known'}), observe=lambda *_: signals).run('近况')
                self.assertEqual(result['stop_reason'], 'observation_error')
                self.assertEqual(len(result['results']), 1)
                planner.plan_agent_step.assert_not_called()

    def test_identical_default_normalized_tool_does_not_execute_again(self):
        planner = self.planner(tool('shop_brief', comparison='recent', limit=5))
        dispatch = Mock(return_value={})
        result = AgentRuntime(planner, dispatch).run('近况')
        self.assertEqual(result['stop_reason'], 'repeated_tool')
        dispatch.assert_called_once()
        self.assertEqual(len(result['events']), 1)

    def test_third_model_decision_is_hard_limit_without_fabricated_finish(self):
        planner = self.planner(tool('context'), tool('search'), tool('trends'), finish())
        dispatch = Mock(return_value={})
        result = AgentRuntime(planner, dispatch).run('看看重点')
        self.assertEqual(result['stop_reason'], 'step_limit')
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['model_requests'], 3)
        self.assertEqual(len(result['results']), 4)
        self.assertEqual(result['next_question'], '')
        self.assertEqual(planner.plan_agent_step.call_count, 3)

    def test_timeout_includes_initial_tool_and_prevents_model(self):
        clock = Clock()
        def read(*_):
            clock.now = 46
            return {'answer': 'local result'}
        planner = self.planner()
        result = AgentRuntime(planner, read, clock=clock).run('看近况')
        self.assertEqual(result['stop_reason'], 'deadline')
        self.assertEqual(len(result['results']), 1)
        planner.plan_agent_step.assert_not_called()

    def test_remaining_deadline_passed_to_model_and_late_step_never_executes(self):
        clock = Clock()
        def read(*_):
            clock.now += 4
            return {}
        def slow_model(*_, **__):
            clock.now = 46
            return tool('trends')
        planner = self.planner(); planner.plan_agent_step.side_effect = slow_model
        dispatch = Mock(side_effect=read)
        result = AgentRuntime(planner, dispatch, clock=clock).run('近况')
        self.assertEqual(planner.plan_agent_step.call_args.kwargs, {'timeout': 41})
        self.assertEqual(result['stop_reason'], 'deadline')
        dispatch.assert_called_once()

    def test_failed_tool_is_not_retried_and_partial_result_retained(self):
        planner = self.planner(tool('trends'), finish())
        dispatch = Mock(side_effect=[{'answer': '已核对'}, ValueError('PRIVATE_PATH_AND_KEY')])
        events = []
        result = AgentRuntime(planner, dispatch, on_event=events.append).run('近况')
        self.assertEqual(result['stop_reason'], 'tool_error')
        self.assertEqual(result['model_requests'], 1)
        self.assertEqual(len(result['results']), 1)
        self.assertEqual(events[-1]['status'], 'failed')
        self.assertNotIn('PRIVATE_PATH_AND_KEY', json.dumps(result))
        self.assertEqual(dispatch.call_count, 2)

    def test_explicit_failed_receipt_not_reported_as_completed(self):
        planner = self.planner()
        result = AgentRuntime(planner, Mock(return_value={'status': 'failed', 'answer': '查询失败'})).run('近况')
        self.assertEqual(result['stop_reason'], 'tool_error')
        self.assertEqual(result['events'][0]['status'], 'failed')
        planner.plan_agent_step.assert_not_called()

    def test_failed_model_never_retries_or_changes_provider(self):
        planner = self.planner(RuntimeError('PRIVATE_KEY'))
        result = AgentRuntime(planner, Mock(return_value={'answer': 'local'})).run('近况')
        self.assertEqual(result['stop_reason'], 'model_error')
        self.assertNotIn('PRIVATE_KEY', str(result))
        self.assertEqual(len(result['results']), 1)
        planner.plan_agent_step.assert_called_once()

    def test_unsupported_mock_does_not_accidentally_enable_runtime(self):
        planner = Mock()
        result = AgentRuntime(planner, Mock(return_value={})).run('近况')
        self.assertEqual(result['stop_reason'], 'unavailable')
        planner.plan_agent_step.assert_not_called()

    def test_mutating_progress_observer_cannot_change_execution(self):
        def callback(event):
            event['tool'] = 'collect'
            raise RuntimeError('progress failure')
        result = AgentRuntime(self.planner(), Mock(return_value={}), on_event=callback).run('近况')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['events'][0]['tool'], 'shop_brief')

    def test_model_cannot_change_shop_or_dispatch_write_or_unsupported_tools(self):
        for step in (tool('collect'), tool('shell'), tool('search', shop_id='shop_secret'),
                     tool('card', observation_id=3), tool('context', sql='SELECT *'), tool('search', command='run')):
            planner = self.planner(step)
            dispatch = Mock(return_value={})
            result = AgentRuntime(planner, dispatch).run('近况')
            self.assertEqual(result['stop_reason'], 'model_error')
            dispatch.assert_called_once()

    def test_invalid_initial_tools_are_rejected_before_dispatch(self):
        for initial in ([], [tool('collect')], [{'tool': 'search', 'arguments': {'shop_id': 'other'}}],
                        [{'tool': 'context', 'arguments': {}}] * 4):
            dispatch = Mock()
            with self.assertRaises(ValueError):
                AgentRuntime(self.planner(), dispatch).run('近况', initial_tools=initial)
            dispatch.assert_not_called()

    def test_runtime_configuration_bounded(self):
        for options in ({'max_steps': 4}, {'max_steps': True}, {'timeout': 46}, {'timeout': 0},
                        {'timeout': float('nan')}, {'timeout': True}, {'observe': {}}, {'on_event': 'write'}):
            with self.assertRaises(ValueError): AgentRuntime(self.planner(), Mock(), **options)


class RuntimeValidationTests(unittest.TestCase):
    def test_tool_defaults_and_good_boundaries(self):
        self.assertEqual(validate_tool_arguments('compare_growth', {}), {'comparison': 'recent', 'limit': 5})
        self.assertEqual(validate_tool_arguments('compare_growth', {'comparison': 'previous'}), {'comparison': 'previous', 'limit': 5})
        self.assertEqual(validate_tool_arguments('card', {'index': 20}), {'index': 20})
        search = validate_tool_arguments('search', {'terms': [' 宠物 '], 'sales_min': 0, 'sales_max': 12, 'limit': 10})
        self.assertEqual(search['terms'], ['宠物'])

    def test_bad_arguments_rejected(self):
        values = [('card', {'index': True}), ('card', {'index': 0}), ('card', {'index': 21}),
                  ('search', {'terms': ['x'] * 6}), ('search', {'terms': ['']}), ('search', {'terms': ['https://evil']}),
                  ('search', {'sales_min': -1}), ('search', {'sales_max': 2**53}), ('search', {'sales_min': True}),
                  ('search', {'sales_min': 5, 'sales_max': 3}), ('search', {'terms': ['x\ny']}),
                  ('context', {'limit': 0}), ('trends', {'limit': 11}), ('context', {'limit': 1.1}),
                  ('compare_growth', {'comparison': '2026-01-01'}), ('shop_brief', {'comparison': ['recent']})]
        for name, args in values:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                validate_tool_arguments(name, args)

    def test_step_structure_requires_one_action(self):
        for value in ([], {}, {**finish(), 'answer': 'invented facts'}, tool('search', ignored=True),
                      {**tool('search'), 'next_question': '继续吗？'}, {**finish(), 'tool': 'search'},
                      {**finish(), 'arguments': {'limit': 5}}, {**finish(), 'action': []}):
            with self.assertRaises(ValueError): validate_agent_step(value)

    def test_question_only_no_codes_links_ids_multiple_or_numeric_claims(self):
        self.assertEqual(clean_next_question('要先看热销还是增长？'), '要先看热销还是增长？')
        for value in ('销售增长了500件，要继续吗？', '请运行```x```吗？', '打开https://evil吗？',
                      '查看shop_abc123吗？', '看哪个？要采集吗？', '这是结论。', 'x\n继续吗？',
                      '查看C:\\private\\file吗？', '已完成采集，需要继续吗？',
                      '<script>继续吗？', '{"x":1}继续吗？', '要' * 241 + '？', None):
            self.assertEqual(clean_next_question(value), '')
        self.assertEqual(validate_agent_step(finish('```x```'))['next_question'], '')

    def test_observation_allowlist_and_duplicate_projection(self):
        safe = safe_observations([{'tool': 'search', 'status': 'completed', 'signals': ['more_results', 'more_results']}])
        self.assertEqual(safe[0]['signals'], ['more_results'])
        for row in ({'tool': 'search', 'status': 'completed', 'signals': [], 'rows': []},
                    {'tool': 'search', 'status': 'completed', 'signals': ['SHOP_SECRET']},
                    {'tool': 'collect', 'status': 'completed', 'signals': []},
                    {'tool': 'search', 'status': 'SHOP_SECRET', 'signals': []}):
            with self.assertRaises(ValueError): safe_observations([row])


class DeepSeekAgentStepTests(unittest.TestCase):
    def planner(self, value=None):
        opener = Mock()
        opener.open.return_value = Response(completion(finish() if value is None else value))
        return DeepSeekPlanner(lambda: FAKE_KEY, opener=opener), opener

    def test_transport_contains_only_dialogue_fixed_tools_and_categorical_observations(self):
        planner, opener = self.planner(tool('compare_growth', comparison='day_before'))
        observations = [{'tool': 'shop_brief', 'status': 'completed', 'signals': ['growth_available']}]
        history = [{'role': 'user', 'text': '帮我选品'}, {'role': 'assistant', 'text': '你想先看热销还是增长？'},
                   {'role': 'assistant', 'text': 'LOCAL_PRODUCT_SECRET 89654件 shop_aaaa'}]
        result = planner.plan_agent_step('增长', observations, history, timeout=12.5)
        self.assertTrue(planner.supports_agent_runtime)
        self.assertEqual(result['arguments'], {'comparison': 'day_before', 'limit': 5})
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, API_ENDPOINT)
        self.assertEqual(opener.open.call_args.kwargs, {'timeout': 12.5})
        body = json.loads(request.data)
        user = json.loads(body['messages'][1]['content'])
        self.assertEqual(user['observations'], observations)
        self.assertEqual(len(user['history']), 2)
        self.assertNotIn('LOCAL_PRODUCT_SECRET', request.data.decode())
        self.assertNotIn('89654', request.data.decode())
        self.assertNotIn(FAKE_KEY, request.data.decode())
        self.assertNotIn('shop_aaaa', request.data.decode())
        self.assertNotIn('tools', body)
        self.assertTrue(planner.last_diagnostics['observation_signals_sent'])
        self.assertFalse(planner.last_diagnostics['business_context_sent'])

    def test_raw_observation_never_reaches_network(self):
        planner, opener = self.planner()
        planner.last_diagnostics = {'request_count': 1}
        for value in ([{'rows': [{'sales': 100}]}], [{'tool': 'shop_brief', 'status': 'completed', 'signals': ['PRIVATE']}], {}):
            with self.assertRaises(ValueError): planner.plan_agent_step('近况', value)
            self.assertEqual(planner.last_diagnostics, {})
        opener.open.assert_not_called()

    def test_agent_timeout_limited_and_separate_from_shared_planner(self):
        for timeout in (0, 46, True, float('nan'), float('inf')):
            planner, opener = self.planner()
            with self.assertRaises(ValueError): planner.plan_agent_step('近况', [], timeout=timeout)
            opener.open.assert_not_called()
        planner, opener = self.planner()
        planner.plan_agent_step('近况', [], timeout=3)
        self.assertEqual(planner.timeout, 60)

    def test_bad_model_tool_is_rejected_before_it_can_be_dispatched(self):
        planner, opener = self.planner(tool('shell', command='echo x'))
        with self.assertRaises(ValueError): planner.plan_agent_step('近况', [])
        opener.open.assert_called_once()

    def test_secret_message_and_secret_model_answer_remain_rejected(self):
        planner, opener = self.planner()
        with self.assertRaises(ValueError): planner.plan_agent_step(FAKE_KEY, [])
        opener.open.assert_not_called()
        planner, opener = self.planner(finish(FAKE_KEY + '？'))
        with self.assertRaises(ValueError) as caught: planner.plan_agent_step('近况', [])
        self.assertNotIn(FAKE_KEY, str(caught.exception))


if __name__ == '__main__':
    unittest.main()
