"""Integrated daily-to-chat contracts over disposable real AgentQuery fixtures."""
from copy import deepcopy
import json
import uuid
from unittest.mock import Mock
import unittest

from pdd_monitor.agent_trial_bridge import model_trial_result
from pdd_monitor.profit_lab import evaluate_trial, save_trial
from tests import test_agent_workspace_runtime as runtime_fixtures
A, B, tool, finish = runtime_fixtures.A, runtime_fixtures.B, runtime_fixtures.tool, runtime_fixtures.finish


class DailyFake:
    def __init__(self, query):
        self.query, self.applied, self.selected = query, [], []
        self.profile = dict(version=1, revision=0, category_id='category_anime', shop_ids=[A, B], enabled=True)
        self.report_current = True
        self.candidate_row = dict(shop_id=B, shop_name='测试乙店', observation_id=999, run_id='b-11',
            title='别店商品', growth=dict(delta=30, previous_value=10, current_value=40,
            from_date='2026-10-10', to_date='2026-10-11', basis='confirmed_goods_id', identity_confirmed=True))
        self.report = dict(date='2026-10-11', snapshot=deepcopy(query._snapshot),
            summary='两家店已分别核对，成本未提供，先选择商品补成本。',
            candidates=[self.candidate_row], provisional_candidates=[], trials=[], limitations=['竞品展示数不是自家订单'],
            coverage={'shops': 2}, shops=[dict(shop_id=sid, shop_name=name, latest_date='2026-10-11',
                selected_comparison=dict(label='今天对比昨天', from_date='2026-10-10', to_date='2026-10-11'),
                status='complete', note='昨日同口径核对')
                for sid, name in ((A, '测试甲店'), (B, '测试乙店'))])

    def scope(self, profile=None):
        profile = deepcopy(profile if profile is not None else self.profile)
        return dict(profile, category_label='二次元', shop_names=['测试甲店' if sid == A else '测试乙店' for sid in profile['shop_ids']])

    def status(self, refresh=True):
        return dict(status='ready', message='已准备简报。', profile=self.scope(),
                    report_current=self.report_current, report=deepcopy(self.report))

    def candidate(self, args):
        if (type(args) is not dict or set(args) != {'shop_id', 'observation_id'}
                or type(args['observation_id']) is not int or not self.report_current
                or args['shop_id'] not in self.profile['shop_ids']
                or self.report['snapshot'] != self.query._snapshot
                or (args['shop_id'], args['observation_id']) != (B, 999)):
            raise ValueError('不在当前已核对候选中。')
        card = self.query._check_card(args['observation_id'], args['shop_id'])
        if card['run_id'] != self.candidate_row['run_id']: raise ValueError('原卡轮次不匹配。')
        self.selected.append(deepcopy(args))
        return deepcopy(self.candidate_row)

    def prepare_scope(self, args):
        if not args or set(args) - {'category', 'shop_ids', 'enabled'}: raise ValueError('观察范围不正确。')
        after = deepcopy(self.profile)
        if 'shop_ids' in args: after.update(category_id='', shop_ids=args['shop_ids'][:])
        if 'category' in args: after.update(category_id='category_anime', shop_ids=[A, B])
        if 'enabled' in args: after['enabled'] = args['enabled']
        return dict(before=deepcopy(self.profile), after=after, scope=self.scope(after))

    def apply_scope(self, value):
        if value['before'] != self.profile: raise ValueError('旧观察清单已变化。')
        self.applied.append(deepcopy(value))
        self.profile = dict(value['after'], revision=self.profile['revision'] + 1)
        return dict(message='观察范围保存并核对。', revision=self.profile['revision'])


class AgentDailyWorkspaceTests(unittest.TestCase):
    category = runtime_fixtures.WorkspaceRuntimeTests.category
    saved_schedule = runtime_fixtures.WorkspaceRuntimeTests.saved_schedule
    normal_service = runtime_fixtures.WorkspaceRuntimeTests.normal_service
    send = runtime_fixtures.WorkspaceRuntimeTests.send
    run_turn = runtime_fixtures.WorkspaceRuntimeTests.run_turn
    state = runtime_fixtures.WorkspaceRuntimeTests.state

    def setUp(self):
        runtime_fixtures.WorkspaceRuntimeTests.setUp(self)
        self.normal_service()
        self.daily = self.service.daily = DailyFake(self.query)
        self.service.profit = Mock()
        self.service.profit.start.side_effect = AssertionError('Production-like trial writes prohibited in these integration tests')

    def request(self, message, steps, candidate=None, cid=None, trial=None):
        value = dict(workspace=True, message=message)
        if candidate is not None: value['daily_candidate'] = candidate
        if trial is not None: value['daily_trial'] = trial
        if cid is not None: value['conversation_id'] = cid
        return self.send(value, steps)

    def assert_no_writes(self):
        self.ops.launch.assert_not_called()
        self.service.profit.start.assert_not_called()
        self.assertEqual(self.daily.applied, [])

    def test_daily_selection_keeps_user_message_and_binds_exact_shop_card_and_model_order(self):
        message = '我想先看这款的成本，再决定要不要跟，不要采集。'
        _, result = self.request(message, [finish('先核对所选商品；请提供进货成本和运费。')],
            candidate={'shop_id': B, 'observation_id': 999})
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['scope']['shop_id'], B)
        self.assertEqual(result['observation_ids'], [999])
        self.assertEqual(result['snapshot'], self.query._snapshot)
        self.assertEqual(self.daily.selected, [{'shop_id': B, 'observation_id': 999}])
        call = self.planner.calls[0]
        self.assertEqual(call['message'], message)
        self.assertEqual(call['context']['task']['goal'], message)
        self.assertEqual(call['context']['last_result_shop']['shop_id'], B)
        self.assertEqual(call['context']['last_products'][0]['observation_id'], 999)
        self.assertEqual(call['context']['last_products'], call['context']['turn_reference']['products'])
        self.assertEqual(call['context']['last_products'][0]['growth']['delta'], 30)
        self.assertEqual(call['observations'][0]['tool'], 'review_daily_candidate')
        self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()

    def test_invalid_daily_candidate_does_not_call_planner_or_any_prepare_writer(self):
        for candidate in ({'shop_id': A, 'observation_id': 999}, {'shop_id': B, 'observation_id': 111},
                          {'shop_id': B, 'observation_id': True}, {'shop_id': B, 'observation_id': 999, 'cost': 0}):
            with self.subTest(candidate=candidate):
                before = len(self.planner.calls)
                _, result = self.request('直接替我保存这一款', [], candidate=candidate)
                self.assertEqual(len(self.planner.calls), before)
                self.assertIn('重新选择', result['answer'])
                self.assertNotIn('confirmation_token', result)
                self.assertFalse(self.business.pending)
        self.assert_no_writes()

    def test_obsolete_or_wrong_run_daily_candidate_never_becomes_canvas_or_write(self):
        for mutation in ('report_current', 'snapshot', 'run'):
            with self.subTest(mutation=mutation):
                daily = self.daily
                if mutation == 'report_current': daily.report_current = False
                elif mutation == 'snapshot': daily.report['snapshot'] = {'id': 'old'}
                else: daily.candidate_row['run_id'] = 'a-11'
                _, result = self.request('跟进它', [], candidate={'shop_id': B, 'observation_id': 999})
                self.assertNotIn('observation_ids', result)
                self.assertNotIn('confirmation_token', result)
                daily.report_current = True
                daily.report['snapshot'] = deepcopy(self.query._snapshot)
                daily.candidate_row['run_id'] = 'b-11'
        self.assert_no_writes()

    def test_explicit_model_daily_candidate_tool_also_checks_real_source(self):
        _, result = self.request('先核对简报推荐的商品', [tool('review_daily_candidate', shop_id=B,
            observation_id=999), finish('这款属于乙店，请提供成本。')])
        self.assertEqual(result['scope']['shop_id'], B)
        self.assertEqual(result['observation_ids'], [999])
        self.assertEqual(self.planner.calls[-1]['context']['last_products'][0]['observation_id'], 999)
        self.assert_no_writes()

    def test_daily_report_multi_shop_answer_does_not_render_old_single_shop_canvas(self):
        _, first = self.request('看甲店热销', [tool('analyze_products', shop_id=A, focus='sales', limit=1), finish()])
        cid = first['conversation_id']
        _, report = self.request('今天整体怎么样', [tool('daily_report'), finish('两店比较后先补成本再决定。')], cid=cid)
        self.assertEqual(report['workspace_result']['kind'], 'daily')
        self.assertEqual({row['cells']['name'] for row in report['workspace_result']['rows']}, {'测试甲店', '测试乙店'})
        self.assertNotIn('observation_ids', report)
        self.assertNotIn('scope', report)
        data = self.planner.calls[-1]['observations'][0]['result']
        self.assertEqual(data['coverage']['shops'], 2)
        self.assertEqual(data['candidates'][0]['shop_id'], B)
        self.assertNotIn('confirmation_token', report)
        self.assert_no_writes()

    def test_pending_daily_report_is_honest_and_does_not_borrow_old_product(self):
        self.daily.report_current = False
        _, result = self.request('告诉我今天情况', [tool('daily_report'), finish('今日简报尚未完成。')])
        self.assertNotIn('workspace_result', result)
        self.assertNotIn('observation_ids', result)
        self.assert_no_writes()

    def test_scope_preview_cancel_and_old_confirm_do_not_save_or_launch_collection(self):
        _, result = self.request('暂停每日观察，先确认', [tool('daily_scope_prepare', enabled=False)])
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['workspace_result']['kind'], 'changes')
        self.assertTrue(any('已暂停' in row['cells']['after'] for row in result['workspace_result']['rows']))
        self.assertTrue(self.daily.profile['enabled'])
        token, cid = result['confirmation_token'], result['conversation_id']
        _, cancelled = self.send({'operation_cancel': token, 'conversation_id': cid})
        self.assertEqual(cancelled['status'], 'cancelled')
        _, repeated = self.send({'operation_confirmation': token, 'conversation_id': cid})
        self.assertEqual(repeated['status'], 'cancelled')
        self.assert_no_writes()

    def test_scope_confirmation_saves_once_and_preserves_collection_plan(self):
        before = deepcopy(self.collection.state)
        _, result = self.request('只观察乙店', [tool('daily_scope_prepare', shop_ids=[B])])
        token, cid = result['confirmation_token'], result['conversation_id']
        self.assertEqual(self.daily.applied, [])
        _, saved = self.send({'operation_confirmation': token, 'conversation_id': cid})
        _, repeated = self.send({'operation_confirmation': token, 'conversation_id': cid})
        self.assertTrue(saved['verified']); self.assertTrue(saved['business_data_written'])
        self.assertEqual(repeated['answer'], saved['answer'])
        self.assertEqual(len(self.daily.applied), 1)
        self.assertEqual(self.daily.profile['shop_ids'], [B])
        self.assertEqual(self.collection.state, before)
        self.ops.launch.assert_not_called(); self.service.profit.start.assert_not_called()

    def test_new_message_supersedes_old_scope_confirmation(self):
        _, proposed = self.request('暂停观察', [tool('daily_scope_prepare', enabled=False)])
        token, cid = proposed['confirmation_token'], proposed['conversation_id']
        self.request('先不改，告诉我今天情况', [tool('daily_report'), finish()], cid=cid)
        _, stale = self.send({'operation_confirmation': token, 'conversation_id': cid})
        self.assertIn('替代', stale['answer'])
        self.assert_no_writes()

    def test_trial_read_model_projection_excludes_sensitive_original_fields(self):
        analysis = evaluate_trial({})
        fake_result = dict(status='ok', tool='trial_read', title='试卖', message='已读原试卖', total=1,
            rows=[dict(subject='试品', before='', after='待补', reason='只根据用户录入')],
            receipt={'path': 'C:\\secret\\db.json', 'token': 'PRIVATE-RECEIPT'},
            trials=[dict(trial_id='11111111-1111-4111-8111-111111111111', revision=1, shop_id=B,
                observation_id=999, name='试品', channel='用户渠道', own_product_ref='own-A', status='draft',
                plan={'goods_cost': '3'}, actual={'paid_orders': 2, 'evidence_reference': 'PRIVATE-EVIDENCE'},
                checks={}, notes='PRIVATE-NOTES', analysis=analysis, summary='用户录入，成本待补')])
        self.actions.trials.read = Mock(return_value=fake_result)
        _, result = self.request('看乙店试卖结果', [tool('trial_read', shop_id=B), finish('成本待补，不代表平台利润。')])
        self.assertEqual(result['workspace_result']['kind'], 'trials')
        data = self.planner.calls[-1]['observations'][0]['result']
        self.assertEqual(data['trials'][0]['plan']['goods_cost'], '3')
        self.assertEqual(data['trials'][0]['actual']['paid_orders'], 2)
        encoded = json.dumps(data)
        for forbidden in ('PRIVATE-RECEIPT', 'PRIVATE-EVIDENCE', 'PRIVATE-NOTES', 'secret'):
            self.assertNotIn(forbidden, encoded)
        self.assert_no_writes()

    def test_same_message_legitimate_plan_actual_preview_then_prepare_bind_cost_evidence(self):
        message = '这款进货成本3元，实际支付订单2单，先核算再给我保存确认。'
        draft = dict(shop_id=B, observation_id=999, plan={'goods_cost': '3'}, actual={'paid_orders': 2},
            input_evidence={'plan.goods_cost': '进货成本3元', 'actual.paid_orders': '实际支付订单2单'})
        _, result = self.request(message, [tool('trial_preview', **draft),
            tool('trial_prepare', expected_revision=0, **draft)], candidate={'shop_id': B, 'observation_id': 999})
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(result['workspace_result']['kind'], 'changes')
        packet = self.planner.calls[1]['observations'][-1]['result']
        self.assertEqual(packet['analysis']['actual_result']['paid_orders'], 2)
        self.assertIsNone(packet['analysis']['actual_result']['actual_profit'])
        self.assertIn('plan.shipping_cost', packet['missing_fields'])
        pending = self.business.pending[result['confirmation_token']]['workspace_proposal']
        self.assertEqual(pending['payload']['trial']['shop_id'], B)
        self.assertEqual(pending['payload']['trial']['observation_id'], 999)
        self.assertEqual(pending['payload']['trial']['plan']['goods_cost'], '3')
        self.assertIsNone(pending['payload']['trial']['plan']['shipping_cost'])
        self.assertEqual(pending['payload']['trial']['actual']['paid_orders'], 2)
        self.assertEqual(self.planner.calls[0]['message'], message)
        self.assertEqual(self.planner.calls[1]['message'], message)
        self.assert_no_writes()

    def test_hallucinated_cost_after_valid_daily_selection_does_not_create_save_token(self):
        _, result = self.request('看这款值得跟吗', [tool('trial_prepare', shop_id=B,
            observation_id=999, expected_revision=0, plan={'goods_cost': '0'}), finish('进货价未提供，先补成本。')],
            candidate={'shop_id': B, 'observation_id': 999})
        self.assertNotIn('confirmation_token', result)
        self.assertFalse(self.business.pending)
        self.assertEqual(self.planner.calls[-1]['observations'][-1]['status'], 'failed')
        self.assert_no_writes()

    def test_existing_chat_switching_from_old_shop_to_new_daily_card_refreshes_turn_reference(self):
        _, first = self.request('先看甲店销量', [tool('analyze_products', shop_id=A, focus='sales', limit=2), finish()])
        cid = first['conversation_id']
        old_ids = first['observation_ids'][:]
        self.assertNotIn(999, old_ids)
        message = '这款进货成本3元，先核算给我看。'
        _, result = self.request(message, [tool('trial_preview', shop_id=B, observation_id=999,
            plan={'goods_cost': '3'}, input_evidence={'plan.goods_cost': '进货成本3元'}), finish('已按乙店这款核对，其他成本待补。')],
            candidate={'shop_id': B, 'observation_id': 999}, cid=cid)
        call = self.planner.calls[-2]
        self.assertEqual(call['context']['turn_reference']['shop']['shop_id'], B)
        self.assertEqual([row['observation_id'] for row in call['context']['turn_reference']['products']], [999])
        self.assertEqual(call['context']['last_products'], call['context']['turn_reference']['products'])
        self.assertEqual(call['message'], message)
        self.assertEqual(result['workspace_result']['kind'], 'trials')
        self.assertEqual(self.planner.calls[-1]['observations'][-1]['status'], 'completed')
        self.assert_no_writes()

    def test_read_saved_historical_trial_does_not_grant_unshown_card_save_authority(self):
        trial_id = str(uuid.uuid4())
        save_trial(self.project, dict(trial_id=trial_id, name='历史试品', shop_id=A, observation_id=91,
            plan={}, actual={}, checks={}, status='draft'), 0)
        message = '核对甲店历史试品，实际支付订单2单，预览更新。'
        _, result = self.request(message, [tool('trial_read', shop_id=A),
            tool('trial_preview', trial_id=trial_id, shop_id=A, observation_id=91,
                actual={'paid_orders': 2}, input_evidence={'actual.paid_orders': '实际支付订单2单'}),
            finish('这份历史记录还需先核对原商品再预览。')])
        history_packet = self.planner.calls[1]['observations'][0]['result']
        self.assertEqual(history_packet['trials'][0]['trial_id'], trial_id)
        self.assertEqual(history_packet['trials'][0]['observation_id'], 91)
        self.assertEqual(self.planner.calls[-1]['observations'][-1]['status'], 'failed')
        self.assertIn('已展示', self.planner.calls[-1]['observations'][-1]['result']['message'])
        self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()

    def saved_trial(self, *, oid=91, sid=A, name='历史试品'):
        value = dict(trial_id=str(uuid.uuid4()), name=name, shop_id=sid, observation_id=oid,
                     plan={}, actual={}, checks={}, status='draft')
        receipt = save_trial(self.project, value, 0)
        reference = {key: receipt['trial'][key] for key in ('trial_id', 'revision', 'shop_id', 'observation_id')}
        return reference, receipt['trial']

    def test_daily_saved_trial_click_binds_historical_card_in_same_chat_then_previews_actuals(self):
        reference, original = self.saved_trial()
        _, first = self.request('先看今日乙店候选', [finish('先看乙店这款。')],
            candidate={'shop_id': B, 'observation_id': 999})
        cid = first['conversation_id']
        selected_count = len(self.daily.selected)
        message = '更新这份历史试品，实际支付订单2单，核算后给我保存确认。'
        draft = dict(trial_id=reference['trial_id'], shop_id=A, observation_id=91,
            actual={'paid_orders': 2}, input_evidence={'actual.paid_orders': '实际支付订单2单'})
        _, result = self.request(message, [tool('trial_preview', **draft),
            tool('trial_prepare', expected_revision=1, **draft)], trial=reference, cid=cid)
        call = self.planner.calls[-2]
        self.assertEqual(call['message'], message)
        self.assertEqual(call['context']['turn_reference']['shop']['shop_id'], A)
        self.assertEqual([row['observation_id'] for row in call['context']['turn_reference']['products']], [91])
        self.assertEqual(call['context']['last_products'], call['context']['turn_reference']['products'])
        self.assertEqual(call['observations'][0]['tool'], 'review_trial')
        self.assertEqual(call['observations'][0]['result']['trial']['trial_id'], reference['trial_id'])
        self.assertEqual(call['observations'][0]['result']['trial']['revision'], 1)
        self.assertEqual(len(self.daily.selected), selected_count)
        self.assertEqual(result['status'], 'awaiting_confirmation')
        proposal = self.business.pending[result['confirmation_token']]['workspace_proposal']
        self.assertEqual(proposal['payload']['trial']['trial_id'], reference['trial_id'])
        self.assertEqual(proposal['payload']['expected_revision'], 1)
        self.assertEqual(proposal['payload']['trial']['actual']['paid_orders'], 2)
        self.assertEqual(proposal['proof']['previous_trial'], original)
        self.assert_no_writes()

    def test_trial_read_then_review_tool_binds_exact_historical_record_and_can_preview(self):
        reference, _ = self.saved_trial()
        _, result = self.request('核对历史试品，实际支付订单3单，先预览。', [tool('trial_read', shop_id=A),
            tool('review_trial', **reference), tool('trial_preview', trial_id=reference['trial_id'],
                shop_id=A, observation_id=91, actual={'paid_orders': 3},
                input_evidence={'actual.paid_orders': '实际支付订单3单'}), finish('已根据原试品队列预览，尚未保存。')])
        self.assertEqual(result['workspace_result']['kind'], 'trials')
        review = self.planner.calls[2]['observations'][1]
        self.assertEqual(review['tool'], 'review_trial'); self.assertEqual(review['status'], 'completed')
        self.assertEqual(review['result']['trial']['trial_id'], reference['trial_id'])
        self.assertEqual(self.planner.calls[-1]['observations'][-1]['status'], 'completed')
        cid = result['conversation_id']
        state = self.business.conversations.sessions[cid]
        self.assertEqual(state['last_observation_ids'], [91])
        self.assertEqual(state['workspace_state']['last_products'][0]['observation_id'], 91)
        self.assertEqual(state['workspace_state']['last_results'][-1]['tool'], 'trial_preview')
        self.assert_no_writes()

    def test_bad_or_stale_saved_trial_click_preserves_previous_references_and_calls_no_model(self):
        reference, original = self.saved_trial()
        _, first = self.request('先看乙店', [finish()], candidate={'shop_id': B, 'observation_id': 999})
        cid = first['conversation_id']
        state = self.business.conversations.sessions[cid]
        old_ids, old_products = state['last_observation_ids'][:], deepcopy(state['workspace_state']['last_products'])
        invalid = [dict(reference, trial_id=str(uuid.uuid4())), dict(reference, revision=True),
            dict(reference, shop_id=B), dict(reference, observation_id=999), dict(reference, revision=2),
            dict(reference, observation_id=True), dict(reference, path='C:\\secret\\config.json')]
        for value in invalid:
            with self.subTest(value=value):
                before = len(self.planner.calls)
                _, result = self.request('补这份实际结果', [], cid=cid, trial=value)
                self.assertEqual(len(self.planner.calls), before)
                self.assertNotIn('confirmation_token', result)
                self.assertEqual(state['last_observation_ids'], old_ids)
                self.assertEqual(state['workspace_state']['last_products'], old_products)
        save_trial(self.project, dict(original, notes='new revision'), 1)
        _, stale = self.request('补实际结果', [], cid=cid, trial=reference)
        self.assertIn('重新选择', stale['answer'])
        self.assertEqual(state['last_observation_ids'], old_ids)
        self.assert_no_writes()

    def test_duplicate_trial_names_use_explicit_id_instead_of_first_matching_queue(self):
        first, _ = self.saved_trial(name='同名试品', oid=91)
        second, _ = self.saved_trial(name='同名试品', oid=111)
        _, result = self.request('核对这份同名试品', [finish('已核对你选中的这份原队列。')], trial=second)
        self.assertEqual(result['observation_ids'], [111])
        packet = self.planner.calls[-1]['observations'][0]['result']
        self.assertEqual(packet['trial']['trial_id'], second['trial_id'])
        self.assertNotEqual(packet['trial']['trial_id'], first['trial_id'])
        self.assert_no_writes()

    def test_saved_trial_selection_cannot_be_combined_with_daily_candidate(self):
        reference, _ = self.saved_trial()
        with self.assertRaises(ValueError):
            self.request('选择', [], candidate={'shop_id': B, 'observation_id': 999}, trial=reference)
        self.assert_no_writes()


if __name__ == '__main__': unittest.main()
