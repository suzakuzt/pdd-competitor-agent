"""Multi-step workspace execution with real isolated catalogs and source data."""
from copy import deepcopy
import time
from unittest.mock import Mock, patch
import unittest

from pdd_monitor.agent_business import AgentBusiness
from pdd_monitor.agent_service import AgentService
from pdd_monitor.agent_workspace_protocol import model_packet
from pdd_monitor.shop_management import load_shop_management
from tests import test_agent_workspace_actions as action_fixtures
A, B = action_fixtures.A, action_fixtures.B


def tool(tool_name, **arguments):
    return dict(action='tool', tool=tool_name, arguments=arguments, answer='正在核对本次事项。', next_question='')


def finish(answer='已核对本次资料。', question=''):
    return dict(action='finish', tool='', arguments={}, answer=answer, next_question=question)


class Planner:
    supports_workspace_agent = True

    def __init__(self):
        self.steps, self.calls = [], []

    def plan_workspace(self, message, history, context, observations, timeout=None):
        # Exercise the production adapter's data boundary without a network call.
        model_packet(context, observations)
        self.calls.append(dict(message=message, history=deepcopy(history), context=deepcopy(context),
                               observations=deepcopy(observations), timeout=timeout))
        if not self.steps: raise AssertionError('Unexpected extra planner call')
        next_step = self.steps.pop(0)
        if isinstance(next_step, Exception): raise next_step
        if callable(next_step): return next_step(self.calls[-1])
        return deepcopy(next_step)


class WorkspaceRuntimeTests(unittest.TestCase):
    category = action_fixtures.WorkspaceActionTests.category
    saved_schedule = action_fixtures.WorkspaceActionTests.saved_schedule

    def setUp(self):
        action_fixtures.WorkspaceActionTests.setUp(self)
        self.planner = Planner()
        self.service.planner = self.planner
        self.ops.clarify = lambda message: (200, dict(assistant=True, status='clarify', answer=message))
        self.ops.public_target = lambda row: {key: row[key] for key in ('shop_id', 'shop_name')}
        self.ops.launch = Mock(side_effect=AssertionError('Collection must not launch during preparation'))
        self.business = AgentBusiness(self.service)
        self.agent = self.business.workspace
        self.actions = self.agent.actions
        self.cid = self.business.conversations.open(shop_id=A)

    @property
    def state(self): return self.business.conversations.sessions[self.cid]

    def run_turn(self, message, steps, *, events=None):
        self.planner.steps = steps
        history = self.business.conversations.history(self.cid)
        self.business.conversations.append(self.cid, 'user', message)
        return self.agent.run(dict(workspace=True, message=message, _conversation_id=self.cid,
                                   _model_history=history), on_event=events.append if events is not None else None)

    def normal_service(self):
        self.service = AgentService(self.project, self.planner, query_factory=lambda: self.query, operations=self.ops)
        self.service.business = self.business = AgentBusiness(self.service)
        self.agent = self.business.workspace
        self.actions = self.agent.actions
        self.assertIs(self.planner.supports_workspace_agent, True)
        return self.service

    def send(self, payload, steps=None):
        if steps is not None: self.planner.steps = steps
        code, result = self.service.start(payload)
        if code == 202 and not result.get('operation'):
            rid = result['request_id']
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                code, result = self.service.result(rid)
                if result['status'] != 'running': return code, result
                time.sleep(.005)
            self.fail('Workspace worker did not settle')
        return code, result

    def test_reclassification_reads_real_products_and_prepares_changes_without_collection(self):
        cid = self.category('二次元')
        before = deepcopy(load_shop_management(self.project)[0])
        result = self.run_turn('我分类没做好帮我检查确认下哪些是二次元的，帮我重新区分清楚一下', [
            tool('list_shops'), tool('inspect_shop_products'), tool('propose_category_changes', changes=[
                dict(shop_id=A, category=cid, reason='本次代表商品提供分类依据。', evidence_ids=[111, 112])])])
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['confirmation_label'], '确认保存')
        self.assertEqual(result['workspace_result']['kind'], 'changes')
        pending = self.business.pending[result['confirmation_token']]
        self.assertEqual(pending['kind'], 'workspace')
        self.assertEqual(pending['workspace_proposal']['payload']['changes'][0]['shop_id'], A)
        observed = self.planner.calls[2]['observations'][1]['result']['shops']
        self.assertEqual({row['shop_id'] for row in observed}, {A, B})
        self.assertTrue(all(row['evidence'] for row in observed))
        self.assertEqual(load_shop_management(self.project)[0], before)
        self.ops.launch.assert_not_called()

    def test_directory_read_remains_directory_without_collection_choices(self):
        result = self.run_turn('先把店铺名单列给我，先不要采集', [tool('list_shops'), finish('这里是当前店铺名单，尚未采集。')])
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertNotIn('choices', result); self.assertNotIn('confirmation_token', result)
        self.assertFalse(self.business.pending)
        self.ops.launch.assert_not_called()

    def test_legacy_management_navigation_returns_agent_directory_without_modal(self):
        before = deepcopy(load_shop_management(self.project)[0])
        original_shop = self.state['shop_id']
        with patch.object(self.agent.data, 'directory', wraps=self.agent.data.directory) as read:
            result = self.run_turn('帮我管理店铺', [tool('open_module', module='manage'), finish('这些店铺可在当前对话中继续处理。')])
        read.assert_called_once_with({'include_deleted': True})
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertNotIn('tool', result)
        self.assertNotIn('choices', result)
        self.assertNotIn('confirmation_token', result)
        self.assertEqual(self.state['shop_id'], original_shop)
        self.assertTrue(self.state['workspace_state']['directory']['shops'])
        self.assertEqual(load_shop_management(self.project)[0], before)
        self.assertFalse(self.business.pending)
        self.ops.launch.assert_not_called()

    def test_short_new_task_after_analysis_and_navigation_receives_latest_goal_and_real_directory(self):
        before = deepcopy(load_shop_management(self.project)[0])
        self.run_turn('查看测试乙店最近的商品情况，先不采集', [
            tool('analyze_products', shop_id=B, focus='sales', limit=1), finish('先看乙店这款商品。')])
        self.run_turn('打开刚才这家店的商品筛选模块', [
            tool('open_module', module='products'), finish('可以点击下方入口查看乙店。')])
        prior_ids = self.state['last_observation_ids'][:]
        def latest_goal(call):
            self.assertEqual(call['message'], '管理店铺')
            self.assertEqual(call['context']['task']['goal'], '管理店铺')
            self.assertEqual(call['context']['turn_reference']['products'][0]['observation_id'], prior_ids[0])
            self.assertTrue(any('商品筛选模块' in row['text'] for row in call['history']))
            return tool('list_shops', include_deleted=True)
        with patch.object(self.agent.data, 'directory', wraps=self.agent.data.directory) as read:
            result = self.run_turn('管理店铺', [latest_goal, finish('这里是店铺目录。', '要调整分类还是删除恢复店铺？')])
        read.assert_called_once_with({'include_deleted': True})
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertEqual({row['cells']['name'] for row in result['workspace_result']['rows']}, {'测试甲店', '测试乙店'})
        self.assertEqual(self.planner.calls[-1]['context']['task']['goal'], '管理店铺')
        self.assertNotIn('tool', result)
        self.assertNotIn('observation_ids', result)
        self.assertNotIn('navigation_shop_id', result)
        self.assertEqual(self.state['query_shop_id'], B)
        self.assertEqual(self.state['last_observation_ids'], prior_ids)
        self.assertEqual(load_shop_management(self.project)[0], before)
        self.ops.launch.assert_not_called()

    def test_short_reference_followup_updates_goal_but_keeps_verified_product_order(self):
        first = self.run_turn('查看测试甲店销量最高的两款商品', [
            tool('analyze_products', shop_id=A, focus='sales', limit=2), finish('先看这两款商品。')])
        result = self.run_turn('第一款详情', [tool('analyze_products', shop_id=A, focus='card', index=1), finish('这是第一款的原卡详情。')])
        call = self.planner.calls[-2]
        self.assertEqual(call['context']['task']['goal'], '第一款详情')
        self.assertEqual(call['context']['turn_reference']['products'][0]['observation_id'], first['observation_ids'][0])
        self.assertEqual(result['observation_ids'], [first['observation_ids'][0]])
        self.assertNotIn('confirmation_token', result)
        self.ops.launch.assert_not_called()

    def test_new_shop_navigation_preserves_verified_intake_entry(self):
        result = self.run_turn('我要连接一家新店', [tool('open_module', module='add'), finish('请在连接入口核验新店链接。')])
        self.assertEqual(result['tool'], 'add')
        self.assertNotIn('confirmation_token', result)
        self.assertFalse(self.business.pending)
        self.ops.launch.assert_not_called()

    def test_scoped_navigation_follows_verified_agent_query_shop_without_collection_authority(self):
        self.state['query_shop_id'] = B
        for module in ('collection', 'products', 'archive', 'trends', 'profit'):
            with self.subTest(module=module):
                result = self.run_turn('打开刚才这家的对应工具', [tool('open_module', module=module), finish('下方入口对应测试乙店。')])
                self.assertEqual(result['tool'], module)
                self.assertEqual(result['navigation_shop_id'], B)
                self.assertEqual(self.planner.calls[-1]['observations'][0]['result']['navigation_shop_id'], B)
                observed = self.planner.calls[-1]['observations'][0]['result']
                self.assertEqual(observed['requested_module'], module)
                self.assertTrue(observed['navigation_ready'])
                self.assertNotIn('opened_module', observed)
                self.assertNotIn('confirmation_token', result)
                self.assertNotIn('targets', result)
        self.assertEqual(self.state['shop_id'], A)
        self.assertFalse(self.business.pending)
        self.ops.launch.assert_not_called()

    def test_scoped_navigation_can_use_verified_initial_conversation_shop(self):
        result = self.run_turn('打开这家店的商品库', [tool('open_module', module='products'), finish('下方入口对应测试甲店。')])
        self.assertEqual(result['navigation_shop_id'], A)
        self.assertEqual(result['tool'], 'products')

    def test_scoped_navigation_never_falls_back_from_unknown_agent_shop(self):
        self.state['query_shop_id'] = 'shop_' + 'c' * 24
        result = self.run_turn('打开这家店的商品库', [tool('open_module', module='products'), finish('要查看哪家店铺？')])
        self.assertNotIn('navigation_shop_id', result)
        self.assertNotIn('tool', result)
        observed = self.planner.calls[-1]['observations'][0]['result']
        self.assertFalse(observed['navigation_ready'])
        self.assertEqual(self.state['shop_id'], A)

    def test_scoped_navigation_does_not_guess_shop_when_conversation_has_none(self):
        self.state['shop_id'] = None
        result = self.run_turn('打开商品库', [tool('open_module', module='products'), finish('先选一家具体店铺。')])
        self.assertNotIn('navigation_shop_id', result)
        self.assertNotIn('tool', result)
        self.ops.launch.assert_not_called()

    def test_scoped_navigation_omits_deleted_or_conflicting_shop(self):
        self.state['query_shop_id'] = B
        original_directory = self.collection.shop_directory
        for field in ('is_deleted', 'identity_conflict'):
            with self.subTest(field=field):
                def altered_directory():
                    directory = original_directory()
                    for row in directory['targets']:
                        if row['shop_id'] == B: row[field] = True
                    return directory
                with patch.object(self.collection, 'shop_directory', side_effect=altered_directory):
                    result = self.run_turn('打开刚才这家店的商品库', [tool('open_module', module='products'), finish('这家店目前不能绑定，请重新选择。')])
                self.assertNotIn('navigation_shop_id', result)
                self.assertNotIn('tool', result)
                self.assertFalse(self.planner.calls[-1]['observations'][0]['result']['navigation_ready'])
        self.assertFalse(self.business.pending)
        self.ops.launch.assert_not_called()

    def test_multishop_evidence_batches_merge_for_later_proposal(self):
        cid = self.category('二次元')
        result = self.run_turn('检查两家店的经营内容，帮我整理分类建议', [
            tool('inspect_shop_products', shop_ids=[A]), tool('inspect_shop_products', shop_ids=[B]),
            tool('propose_category_changes', changes=[
                dict(shop_id=A, category=cid, reason='甲店样本可核对。', evidence_ids=[111]),
                dict(shop_id=B, category=cid, reason='乙店样本可核对。', evidence_ids=[999])])])
        rows = self.business.pending[result['confirmation_token']]['workspace_proposal']['payload']['changes']
        self.assertEqual({row['shop_id'] for row in rows}, {A, B})
        self.assertEqual({row['shop_id'] for row in self.state['workspace_state']['category_evidence']['shops']}, {A, B})
        self.assertEqual(len(result['workspace_result']['rows']), 2)

    def test_schedule_time_only_proposal_preserves_existing_targets_and_enabled(self):
        before = self.saved_schedule()
        result = self.run_turn('每天采集时间改到九点半，店铺不变', [tool('schedule_read'), tool('schedule_prepare', time='09:30')])
        payload = self.business.pending[result['confirmation_token']]['workspace_proposal']['payload']
        self.assertEqual(payload['time'], '09:30')
        self.assertEqual(payload['targets'], before['targets']); self.assertEqual(payload['enabled'], before['enabled'])
        self.assertEqual(self.ops.batch.read()['plan'], before)
        self.assertFalse(self.collection.state['jobs'])

    def test_watch_followup_uses_previous_actual_product_order_and_requires_confirmation(self):
        first = self.run_turn('看测试甲店销量最高的两款', [tool('analyze_products', shop_id=A, focus='sales', limit=2), finish('先看这两款。')])
        returned = first['observation_ids']
        self.assertEqual(returned, [113, 112])
        result = self.run_turn('把第一款加入关注', [tool('watchlist_prepare', action='add', observation_ids=[returned[0]])])
        self.assertEqual(self.planner.calls[-1]['context']['last_products'][0]['observation_id'], returned[0])
        self.assertEqual(self.actions.watchlist_read()['items'], [])
        code, receipt = self.business.confirm(result['confirmation_token'])
        self.assertEqual(code, 200); self.assertTrue(receipt['verified'])
        self.assertEqual([row['observation_id'] for row in self.actions.watchlist_read()['items']], [113])
        self.assertFalse(self.collection.state['jobs'])

    def test_shop_switch_does_not_reuse_old_shop_ordinals(self):
        self.run_turn('查甲店', [tool('analyze_products', shop_id=A, focus='sales', limit=2), finish()])
        self.run_turn('换看乙店', [tool('analyze_products', shop_id=B, focus='sales', limit=1), finish()])
        self.assertEqual(self.state['last_observation_ids'], [999])
        result = self.run_turn('关注第一款', [tool('watchlist_prepare', action='add', observation_ids=[999])])
        proposal = self.business.pending[result['confirmation_token']]['workspace_proposal']
        self.assertEqual(proposal['payload']['items'][0]['shop_id'], B)

    def test_new_goal_supersedes_pending_write_and_its_model_context(self):
        self.saved_schedule()
        first = self.run_turn('每日改成九点', [tool('schedule_prepare', time='09:00')])
        previous = first['confirmation_token']
        self.run_turn('先不要改时间，给我看看有哪些店铺', [tool('list_shops'), finish()])
        self.assertIsNotNone(self.business.pending[previous]['used'])
        self.business.confirm(previous)
        self.assertEqual(self.ops.batch.read()['plan']['time'], '08:00')
        last = self.planner.calls[-2]['context']['last_proposal']
        self.assertTrue(last is None or last.get('status') != 'awaiting_confirmation')

    def test_side_effect_tool_prepares_but_does_not_apply_or_continue_planning(self):
        cid = self.category('二次元')
        with patch.object(self.actions, 'apply', side_effect=AssertionError('Apply requires confirmation')) as apply:
            result = self.run_turn('把二次元分类改名为动漫周边', [tool('category_rename', category=cid, name='动漫周边'), finish('不应执行')])
        apply.assert_not_called()
        self.assertEqual(len(self.planner.steps), 1)
        self.assertEqual(result['workspace_stage'], 'awaiting_confirmation')
        self.assertEqual(load_shop_management(self.project)[0]['categories'][0]['label'], '二次元')

    def test_prepare_collection_never_launches_before_confirmation(self):
        result = self.run_turn('采集测试乙店', [tool('list_shops'), tool('prepare_collection', shop_ids=[B])])
        self.assertEqual(result['confirmation_label'], '确认采集')
        self.assertEqual(result['targets'], [dict(shop_id=B, shop_name='测试乙店')])
        self.ops.launch.assert_not_called()

    def test_repeat_tool_is_not_reexecuted_and_finish_uses_prior_evidence(self):
        with patch.object(self.agent.data, 'directory', wraps=self.agent.data.directory) as read:
            result = self.run_turn('帮我查店铺', [tool('list_shops'), tool('list_shops'), finish('已列出店铺。')])
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.planner.calls[-1]['observations'][-1]['status'], 'failed')
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertEqual(result['workspace_stage'], 'ready')

    def test_repeat_budget_is_bounded_and_keeps_available_results(self):
        with patch.object(self.agent.data, 'directory', wraps=self.agent.data.directory) as read:
            result = self.run_turn('查店铺', [tool('list_shops')] * 8)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(len(self.planner.calls), 8)
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertIn('continuation_notice', result)

    def test_failed_tool_can_be_recovered_by_correct_scope_without_mutation(self):
        result = self.run_turn('先查不存在的分类再查全部', [tool('list_shops', category='不存在'), tool('list_shops'), finish('已改查全部店铺。')])
        self.assertEqual(self.planner.calls[1]['observations'][0]['status'], 'failed')
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)

    def test_model_exception_after_successful_read_preserves_evidence(self):
        result = self.run_turn('看看全部店铺再给建议', [tool('list_shops'), RuntimeError('isolated unavailable')])
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertIn('continuation_notice', result)
        self.assertFalse(self.business.pending)

    def test_invalid_model_step_retains_prior_evidence(self):
        result = self.run_turn('查看店铺', [tool('list_shops'), dict(action='tool', tool='arbitrary_shell', arguments={}, answer='', next_question='')])
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assertEqual(result['workspace_result']['kind'], 'directory')

    def test_total_deadline_stops_further_planning_after_read(self):
        clock = [0.0]
        original = self.agent.data.directory
        def timed_read(arguments):
            result = original(arguments)
            clock[0] = 151.0
            return result
        with patch('pdd_monitor.agent_workspace.time.monotonic', side_effect=lambda: clock[0]), \
             patch.object(self.agent.data, 'directory', side_effect=timed_read):
            result = self.run_turn('看店铺', [tool('list_shops'), finish('不应执行')])
        self.assertEqual(len(self.planner.calls), 1)
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assertEqual(result['workspace_result']['kind'], 'directory')

    def test_finish_question_and_tool_events_are_returned(self):
        events = []
        result = self.run_turn('看看功能', [tool('system_capabilities'), finish('这些功能已经接入。', '先处理分类还是选品？')], events=events)
        self.assertEqual(result['next_question'], '先处理分类还是选品？')
        self.assertEqual(self.state['question'], result['next_question'])
        self.assertEqual([row['status'] for row in events], ['running', 'completed'])
        self.assertEqual(result['execution_mode'], 'workspace_agent_v2')

    def test_normal_business_entry_uses_workspace_loop_before_legacy_directory_shortcut(self):
        self.normal_service()
        code, result = self.send({'workspace': True, 'message': '哪些店铺是二次元的，帮我检查后重新分类'},
            [tool('inspect_shop_products'), finish('先依据商品样本检查分类。')])
        self.assertEqual(code, 200)
        self.assertEqual(result['execution_mode'], 'workspace_agent_v2')
        self.assertEqual(result['workspace_result']['kind'], 'category_review')
        self.assertEqual(len(self.planner.calls), 2)
        self.assertFalse(self.business.pending)
        self.ops.launch.assert_not_called()

    def test_business_confirmation_cancel_is_scoped_and_never_writes(self):
        cid = self.category('二次元')
        self.normal_service()
        _, pending = self.send({'workspace': True, 'message': '二次元分类改名动漫周边'}, [tool('category_rename', category=cid, name='动漫周边')])
        self.assertEqual(pending['status'], 'awaiting_confirmation')
        token, owner = pending['confirmation_token'], pending['conversation_id']
        with patch.object(self.actions, 'apply', wraps=self.actions.apply) as apply:
            code, cancelled = self.send({'operation_cancel': token, 'conversation_id': owner})
            self.assertEqual(code, 200); self.assertEqual(cancelled['status'], 'cancelled')
            _, repeated = self.send({'operation_confirmation': token, 'conversation_id': owner})
            self.assertEqual(repeated['status'], 'cancelled')
            apply.assert_not_called()
        self.assertEqual(load_shop_management(self.project)[0]['categories'][0]['label'], '二次元')

    def test_business_confirmation_exactly_once_and_cross_conversation_rejected(self):
        cid = self.category('二次元')
        self.normal_service()
        _, pending = self.send({'workspace': True, 'message': '二次元分类改名动漫周边'}, [tool('category_rename', category=cid, name='动漫周边')])
        token, owner = pending['confirmation_token'], pending['conversation_id']
        other = self.business.conversations.open()
        with self.assertRaisesRegex(ValueError, '不属于当前对话'):
            self.send({'operation_confirmation': token, 'conversation_id': other})
        with self.assertRaisesRegex(ValueError, '不属于当前对话'):
            self.send({'operation_cancel': token, 'conversation_id': other})
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 1)
        with patch.object(self.actions, 'apply', wraps=self.actions.apply) as apply:
            _, receipt = self.send({'operation_confirmation': token, 'conversation_id': owner})
            _, repeated = self.send({'operation_confirmation': token, 'conversation_id': owner})
            self.assertEqual(apply.call_count, 1)
        self.assertTrue(receipt['verified']); self.assertTrue(repeated['verified'])
        self.assertTrue(receipt['business_data_written'])
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 2)
        self.assertEqual(load_shop_management(self.project)[0]['categories'][0]['label'], '动漫周边')

    def test_new_goal_through_business_entry_blocks_old_confirmation(self):
        self.saved_schedule()
        self.normal_service()
        _, pending = self.send({'workspace': True, 'message': '每天改为09:00'}, [tool('schedule_prepare', time='09:00')])
        owner, token = pending['conversation_id'], pending['confirmation_token']
        self.send({'workspace': True, 'message': '先不要改计划，列出店铺', 'conversation_id': owner}, [tool('list_shops'), finish()])
        with patch.object(self.actions, 'apply', wraps=self.actions.apply) as apply:
            _, receipt = self.send({'operation_confirmation': token, 'conversation_id': owner})
            apply.assert_not_called()
        self.assertIn('替代', receipt['answer'])
        self.assertEqual(self.ops.batch.read()['plan']['time'], '08:00')

    def test_collection_confirmation_checks_identity_and_launches_exact_target_once(self):
        self.normal_service()
        _, pending = self.send({'workspace': True, 'message': '采集测试乙店'}, [tool('list_shops'), tool('prepare_collection', shop_ids=[B])])
        self.ops.launch.side_effect = None
        self.ops.launch.return_value = (202, dict(operation=True, status='running', request_id='c' * 48,
            targets=[dict(shop_id=B, shop_name='测试乙店')], rows=[], message='已提交测试目标。'))
        token, owner = pending['confirmation_token'], pending['conversation_id']
        code, receipt = self.send({'operation_confirmation': token, 'conversation_id': owner})
        self.assertEqual(code, 202)
        self.assertEqual(receipt['targets'], [dict(shop_id=B, shop_name='测试乙店')])
        self.send({'operation_confirmation': token, 'conversation_id': owner})
        self.ops.launch.assert_called_once_with([dict(shop_id=B, shop_name='测试乙店')], 'shop')

    def test_collection_identity_change_blocks_confirmation(self):
        self.normal_service()
        _, pending = self.send({'workspace': True, 'message': '采集测试乙店'}, [tool('prepare_collection', shop_ids=[B])])
        self.collection.raw[1]['stable_identifier'] = 'changed'
        _, receipt = self.send({'operation_confirmation': pending['confirmation_token'], 'conversation_id': pending['conversation_id']})
        self.assertIn('身份已变化', receipt['answer'])
        self.ops.launch.assert_not_called()

    def test_retry_without_prior_task_asks_for_target_without_starting_collection(self):
        result = self.run_turn('浏览器已连接，继续吧', [tool('retry_collection'), finish('要继续哪家店的采集？')])
        self.assertNotIn('confirmation_token', result)
        self.assertFalse(self.business.pending)
        self.assertEqual(self.planner.calls[-1]['observations'][0]['tool'], 'retry_collection')
        self.assertIn('哪项采集', self.planner.calls[-1]['observations'][0]['result']['message'])
        self.ops.launch.assert_not_called()
        self.assertFalse(self.collection.state['jobs'])

    def test_retry_paused_original_task_only_prepares_exact_retry(self):
        request_id, job_id = 'd' * 48, 'collect_' + 'e' * 32
        target = dict(shop_id=B, shop_name='测试乙店')
        row = dict(shop_id=B, job=dict(id=job_id, kind='shop', status='needs_browser'))
        self.state['operation_request'] = request_id
        self.ops.result = Mock(return_value=(200, dict(operation=True, status='paused', targets=[target], rows=[row])))
        self.ops.call = Mock(return_value=deepcopy(row))
        result = self.run_turn('浏览器已经允许了，继续刚才的采集', [tool('retry_collection'), finish('不应再次规划')])
        self.assertEqual(result['status'], 'awaiting_confirmation')
        pending = self.business.pending[result['confirmation_token']]
        self.assertEqual(pending['kind'], 'retry')
        self.assertEqual(pending['targets'], [target]); self.assertEqual(pending['job_id'], job_id)
        self.assertEqual(pending['workspace_cid'], self.cid)
        self.assertEqual(len(self.planner.steps), 1)
        self.assertEqual(self.ops.call.call_count, 2)
        self.ops.launch.assert_not_called()
        self.assertFalse(self.collection.state['jobs'])

    def test_capabilities_include_retry_and_hide_unavailable_schedule_tools(self):
        live = {row['name'] for row in self.agent.context(self.state)['capabilities']}
        self.assertTrue({'retry_collection', 'schedule_read', 'schedule_prepare', 'category_rename', 'watchlist_prepare'} <= live)
        self.ops.batch = None
        missing = {row['name'] for row in self.agent.context(self.state)['capabilities']}
        self.assertIn('retry_collection', missing)
        self.assertFalse({'schedule_read', 'schedule_prepare'} & missing)
        result = self.run_turn('现在可以帮我做哪些事', [tool('system_capabilities'), finish()])
        listed = {row['name'] for row in self.planner.calls[-1]['observations'][0]['result']['capabilities']}
        self.assertEqual(listed, missing)
        self.assertEqual(result['workspace_result']['kind'], 'capabilities')


if __name__ == '__main__': unittest.main()
