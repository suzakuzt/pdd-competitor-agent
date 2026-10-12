"""Consumer contracts for workspace tables; fixtures never initialize a live service."""
from copy import deepcopy
import re
import threading
from types import SimpleNamespace
import unittest

from pdd_monitor.agent_workspace import WorkspaceAgent, reply, view
from pdd_monitor.agent_workspace_protocol import model_packet, validate_step


SID = 'shop_' + 'a' * 24
TOKEN = 'b' * 48
CID = 'c' * 48
KINDS = {'directory', 'category_review', 'schedule', 'watchlist', 'capabilities', 'changes', 'profit'}


class WorkspaceViewTests(unittest.TestCase):
    def assert_view(self, result):
        """The actual authored frontend accepts this bounded scalar contract."""
        self.assertIn(result['kind'], KINDS)
        self.assertIsInstance(result['title'], str)
        self.assertTrue(0 < len(result['title']) <= 120)
        self.assertIsInstance(result['summary'], str)
        self.assertLessEqual(len(result['summary']), 600)
        self.assertTrue(1 <= len(result['columns']) <= 8)
        keys = [row['key'] for row in result['columns']]
        self.assertEqual(len(keys), len(set(keys)))
        for column in result['columns']:
            self.assertRegex(column['key'], r'^[a-z][a-z0-9_]{0,39}$')
            self.assertNotIn(column['key'], ('constructor', 'prototype'))
            self.assertTrue(0 < len(column['label']) <= 60)
        self.assertLessEqual(len(result['rows']), 200)
        self.assertEqual(len(result['rows']), len({row['key'] for row in result['rows']}))
        for row in result['rows']:
            self.assertIsInstance(row['key'], str)
            self.assertTrue(0 < len(row['key']) <= 200)
            self.assertEqual(set(row['cells']), set(keys))
            for value in row['cells'].values():
                self.assertIn(type(value), (str, int, float))
                if type(value) is str: self.assertLessEqual(len(value), 600)

    def agent(self):
        agent = WorkspaceAgent.__new__(WorkspaceAgent)
        state = {'workspace_state': {}}
        conversations = SimpleNamespace(sessions={CID: state}, append=lambda *args: None)
        operations = SimpleNamespace(catalog=lambda: ({}, {SID: {'shop_name': '合成二次元店'}}))
        agent.service = SimpleNamespace(operations=operations)
        agent.data = SimpleNamespace(directory=lambda _args: {'shops': [
            {'shop_id': SID, 'shop_name': '合成二次元店', 'is_deleted': False}]})
        agent.business = SimpleNamespace(conversations=conversations, lock=threading.RLock(), pending={},
            prepare=lambda _kind, targets, message, **extra: (200, {
                'operation': True, 'status': 'awaiting_confirmation', 'confirmation_token': TOKEN,
                'targets': deepcopy(targets), 'rows': [], 'message': message}))
        return agent

    def test_view_preserves_real_zero_instead_of_a_missing_placeholder(self):
        result = view('profit', '测算项目', [('count', '记录数')], [{'count': 0}])
        self.assert_view(result)
        self.assertIn(result['rows'][0]['cells']['count'], (0, '0'))

    def test_view_limits_long_cells_and_removes_local_addresses(self):
        result = view('category_review', '依据', [('evidence', '商品依据')],
                      [{'evidence': '依据 https://example.test/private C:\\private\\value ' + '字' * 900}])
        self.assert_view(result)
        self.assertNotIn('https://', result['rows'][0]['cells']['evidence'])
        self.assertNotRegex(result['rows'][0]['cells']['evidence'], r'[A-Z]:[\\/]')

    def test_truncated_tables_identify_both_shown_and_total_rows(self):
        result = view('watchlist', '关注商品', [('name', '商品')],
                      [{'name': f'商品{i}'} for i in range(505)])
        self.assert_view(result)
        self.assertEqual(len(result['rows']), 200)
        self.assertIn('200', result['summary'])
        self.assertIn('505', result['summary'])

    def test_read_reply_is_an_assistant_table_without_product_or_collection_shape(self):
        result = reply('已读取店铺。', view('directory', '店铺目录', [('name', '店铺')], [{'name': '合成店'}]))
        self.assertTrue(result['assistant'])
        self.assertEqual(result['status'], 'completed')
        self.assert_view(result['workspace_result'])
        for key in ('operation', 'choices', 'observation_ids', 'scope', 'confirmation_token'):
            self.assertNotIn(key, result)

    def test_directory_dispatch_has_no_collection_choice_or_selected_shop_fallback(self):
        agent = self.agent()
        agent.data = SimpleNamespace(directory=lambda _args: {'total': 1, 'shops': [{
            'shop_id': SID, 'shop_name': '合成二次元店', 'current_category': {'label': '二次元'},
            'is_deleted': False, 'identity_verified': True}]})
        data, result, prepared = agent.dispatch('list_shops', {'category': '二次元'}, {'_conversation_id': CID})
        self.assertFalse(prepared)
        self.assert_view(result['workspace_result'])
        self.assertEqual(data['shops'][0]['shop_id'], SID)
        self.assertEqual(result['workspace_result']['rows'][0]['cells']['name'], '合成二次元店')
        for key in ('operation', 'choices', 'observation_ids', 'scope'):
            self.assertNotIn(key, result)

    def test_classification_review_exposes_sample_basis_without_claiming_full_coverage(self):
        agent = self.agent()
        agent.data = SimpleNamespace(shop_evidence=lambda _args: {
            'snapshot': {'id': 'reviewed', 'generated_at': '2026-10-11T10:00:00Z'}, 'management_revision': 4,
            'shops': [{'shop_id': SID, 'shop_name': '合成二次元店', 'current_category': {'label': '宠物'},
                'reference': {'date': '2026-10-10'}, 'population_count': 570, 'sampled_count': 12,
                'sampling_note': '只读代表商品样本。', 'evidence': [
                    {'observation_id': i, 'title': f'角色徽章{i}', 'run_id': 'complete-a', 'date': '2026-10-10'}
                    for i in range(1, 13)]}]})
        data, result, prepared = agent.dispatch('inspect_shop_products', {}, {'_conversation_id': CID})
        self.assertFalse(prepared)
        self.assert_view(result['workspace_result'])
        self.assertIn('抽样', result['workspace_result']['summary'])
        self.assertEqual(data['shops'][0]['sampled_count'], 12)
        self.assertEqual(len(data['shops'][0]['evidence']), 12)
        self.assertNotIn('角色徽章4', result['workspace_result']['rows'][0]['cells']['evidence'])

    def test_confirmable_changes_have_concrete_before_after_without_collection_targets(self):
        agent = self.agent()
        data, result, prepared = agent.proposal({'title': '调整分类', 'rows': [
            {'key': SID, 'subject': '合成二次元店', 'before': '宠物', 'after': '二次元', 'reason': '代表商品包含角色徽章。'}]},
            {'_conversation_id': CID})
        self.assertTrue(prepared)
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertRegex(result['confirmation_token'], r'^[0-9a-f]{48}$')
        self.assertEqual(result['confirmation_label'], '确认保存')
        self.assertEqual(result['targets'], [])
        self.assertEqual(result['rows'], [])
        self.assertFalse(data['saved'])
        self.assert_view(result['workspace_result'])
        self.assertEqual(result['workspace_result']['rows'][0]['cells']['before'], '宠物')
        self.assertEqual(result['workspace_result']['rows'][0]['cells']['after'], '二次元')

    def test_blocked_schedule_is_not_presented_as_normally_enabled(self):
        agent = self.agent()
        data, result, prepared = agent.present_read('schedule_read', {'plan': {
            'time': '08:30', 'enabled': True, 'blocked': True,
            'targets': [{'shop_id': SID, 'shop_name': '合成二次元店'}]}})
        self.assertFalse(prepared)
        self.assertTrue(data['blocked'])
        self.assert_view(result['workspace_result'])
        self.assertRegex(result['workspace_result']['rows'][0]['cells']['status'], r'暂停|待处理|需处理')

    def test_stored_watchlist_shop_identity_is_resolved_to_the_correct_local_name(self):
        agent = self.agent()
        data, result, prepared = agent.present_read('watchlist_read', {'items': [{
            'shop_id': SID, 'observation_id': 42, 'run_id': 'complete-a', 'title': '角色徽章',
            'added_at': '2026-10-11T05:00:00+00:00', 'source_snapshot': {'id': 'reviewed'}}]})
        self.assertFalse(prepared)
        self.assert_view(result['workspace_result'])
        self.assertEqual(result['workspace_result']['rows'][0]['cells']['name'], '合成二次元店')
        self.assertEqual(data['items'][0]['shop_id'], SID)
        self.assertNotIn('source_snapshot', data['items'][0])

    def test_capability_table_is_readable_and_does_not_create_executable_buttons(self):
        agent = self.agent()
        _data, result, prepared = agent.dispatch('system_capabilities', {}, {'_conversation_id': CID})
        self.assertFalse(prepared)
        self.assert_view(result['workspace_result'])
        self.assertIn('范围', [row['label'] for row in result['workspace_result']['columns']])
        self.assertNotIn('tool', result)

    def test_protocol_requires_registered_tool_arguments_and_keeps_finish_inert(self):
        base = {'action': 'tool', 'tool': 'schedule_read', 'arguments': {}, 'answer': '查看每日计划。', 'next_question': ''}
        self.assertEqual(validate_step(base), base)
        for value in [{**base, 'arguments': {'enabled': True}}, {**base, 'tool': 'shell'},
                      {**base, 'action': 'finish'}, {**base, 'next_question': '要采集吗？'}]:
            with self.assertRaises(ValueError): validate_step(value)
        self.assertEqual(validate_step({**base, 'action': 'finish', 'tool': ''})['action'], 'finish')

    def test_model_projection_rejects_credentials_urls_and_nonfinite_values(self):
        for context in [{'last_results': [{'api_key': 'redacted'}]},
                        {'last_products': [{'title': 'https://example.test/private'}]},
                        {'last_products': [{'growth': float('nan')}]}, {'unexpected': []}]:
            with self.assertRaises(ValueError): model_packet(context, [])
        self.assertEqual(model_packet({'last_products': [{'title': '角色徽章', 'sales': '已拼20件'}]}, [])['context']['last_products'][0]['title'], '角色徽章')

    def test_multi_shop_analysis_returns_scoped_summary_instead_of_a_mislabelled_single_shop_canvas(self):
        agent = self.agent()
        other = 'shop_' + 'd' * 24
        state = agent.business.conversations.sessions[CID]
        state.update(last_query_shop=other, last_observation_ids=[2])
        state['workspace_state'].update(last_products=[{'index': 1, 'observation_id': 2}], last_result_shop={'shop_id': other})
        steps = iter([
            {'action': 'tool', 'tool': 'analyze_products', 'arguments': {'shop_id': SID}, 'answer': '核对第一家。', 'next_question': ''},
            {'action': 'tool', 'tool': 'analyze_products', 'arguments': {'shop_id': other}, 'answer': '核对第二家。', 'next_question': ''},
            {'action': 'finish', 'tool': '', 'arguments': {}, 'answer': '已分别整理两家店。', 'next_question': '先展开哪家？'},
        ])
        agent.context = lambda _state: {}
        agent.service.planner = SimpleNamespace(plan_workspace=lambda *args, **kwargs: next(steps))
        def dispatch(_tool, args, _payload):
            sid = args['shop_id']
            oid = 1 if sid == SID else 2
            return ({'shop_id': sid, 'shop_name': f'合成店{oid}', 'summary': f'店{oid}的原始记录',
                     'products': [{'index': 1, 'title': f'商品{oid}', 'observation_id': oid}]},
                    {'status': 'completed', 'answer': f'商品{oid}', 'scope': {'shop_id': sid, 'run_ids': [f'run-{oid}']},
                     'observation_ids': [oid]}, False)
        agent.dispatch = dispatch
        result = agent.run({'_conversation_id': CID, 'message': '请分别比较这两家店铺的最近商品数据。'})
        self.assertTrue(result['assistant'])
        self.assert_view(result['workspace_result'])
        self.assertEqual([row['cells']['name'] for row in result['workspace_result']['rows']], ['合成店1', '合成店2'])
        self.assertNotIn('scope', result)
        self.assertNotIn('observation_ids', result)
        self.assertEqual(result['next_question'], '先展开哪家？')
        self.assertFalse(state.get('last_observation_ids'))
        self.assertFalse(state['workspace_state'].get('last_products'))

    def test_second_planning_timeout_keeps_the_already_verified_product_result(self):
        agent = self.agent()
        calls = []
        def plan(*args, **kwargs):
            calls.append(kwargs['timeout'])
            if len(calls) > 1: raise TimeoutError('test-only')
            return {'action': 'tool', 'tool': 'analyze_products', 'arguments': {'shop_id': SID},
                    'answer': '查看商品。', 'next_question': ''}
        agent.context = lambda _state: {}
        agent.service.planner = SimpleNamespace(plan_workspace=plan)
        product = {'status': 'completed', 'answer': '原始结果。', 'scope': {'shop_id': SID, 'run_ids': ['run-a']}, 'observation_ids': [42]}
        agent.dispatch = lambda *args: ({'shop_id': SID, 'shop_name': '合成店', 'summary': '原始结果。',
                                        'products': [{'index': 1, 'title': '角色徽章', 'observation_id': 42}]}, deepcopy(product), False)
        result = agent.run({'_conversation_id': CID, 'message': '请整理最近的数据和商品。'})
        self.assertEqual(result['observation_ids'], [42])
        self.assertEqual(result['scope'], product['scope'])
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assertIn('尚未完成', result['continuation_notice'])
        self.assertTrue(all(0 < timeout <= 60 for timeout in calls))

    def test_prepared_write_stops_the_tool_loop_before_any_second_step(self):
        agent = self.agent()
        calls = []
        def plan(*args, **kwargs):
            calls.append(True)
            self.assertEqual(len(calls), 1)
            return {'action': 'tool', 'tool': 'category_create', 'arguments': {'name': '二次元'}, 'answer': '准备新增分类。', 'next_question': ''}
        agent.context = lambda _state: {}
        agent.service.planner = SimpleNamespace(plan_workspace=plan)
        preview = {'operation': True, 'status': 'awaiting_confirmation', 'targets': [], 'rows': [],
                   'confirmation_token': TOKEN, 'message': '待确认。',
                   'workspace_result': view('changes', '新增分类', [('before', '原值'), ('after', '新值')], [{'before': '未创建', 'after': '二次元'}])}
        agent.dispatch = lambda *args: ({'changes': [{'before': '未创建', 'after': '二次元'}]}, deepcopy(preview), True)
        result = agent.run({'_conversation_id': CID, 'message': '请新增一个二次元分类。'})
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['confirmation_token'], TOKEN)
        self.assertEqual(result['workspace_stage'], 'awaiting_confirmation')
        self.assert_view(result['workspace_result'])


if __name__ == '__main__':
    unittest.main()
