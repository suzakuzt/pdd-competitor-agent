"""Request completion and full-scope reads with disposable fixtures only."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import patch

from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_workspace_protocol import PROMPT, model_packet
from pdd_monitor.agent_workspace_market import market_price_facts, market_price_claims_conflict, verified_market_summary
from tests import test_agent_workspace_runtime as runtime
from tests import test_agent_market_workspace as market
from tests.test_agent_workspace_data import fixture as directory_fixture, ANIME, A as DIR_A, B as DIR_B
A, B = runtime.A, runtime.B


class DirectoryCompletionTests(unittest.TestCase):
    def test_all_pages_preserve_full_classification_scope_without_product_query(self):
        data, catalog, verified, _ = directory_fixture()
        for number in range(10, 92):
            sid = 'shop_' + format(number, '024x')
            catalog['targets'].append(dict(shop_id=sid, management_key=sid,
                target_id='target_' + format(number, '024x'), shop_category=ANIME,
                display_name='合成店' + str(number)))
            verified[sid] = {'shop_name': '合成店' + str(number)}
        first = data.directory({'category': '二次元', 'for_collection': True})
        second = data.directory({'category': '二次元', 'for_collection': True, 'offset': first['next_offset']})
        self.assertEqual(first['total'], 83)
        self.assertEqual(first['returned_count'], 50)
        self.assertEqual(second['returned_count'], 33)
        self.assertIsNone(second['next_offset'])
        ids = [row['shop_id'] for row in first['shops'] + second['shops']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn(DIR_A, ids)
        self.assertIn(DIR_B, ids)
        data.service.query.assert_not_called()

    def test_collection_list_does_not_hide_unconfirmed_associated_identity(self):
        data, catalog, _, _ = directory_fixture()
        for row in catalog['targets']:
            if row.get('shop_id') in (DIR_A, DIR_B): row['shop_category'] = ANIME
        catalog['shop_verification'] = {'groups': [dict(basis='associated_share_source',
            source_evidence_verified=True, same_store_identity_verified=False, review_required=True,
            shop_ids=[DIR_A, DIR_B], primary_shop_id=DIR_A, category_id=ANIME)]}
        display = data.directory({'category': '二次元'})
        collection = data.directory({'category': '二次元', 'for_collection': True})
        self.assertEqual(display['total'], 1)
        self.assertEqual(collection['total'], 2)
        self.assertEqual({row['shop_id'] for row in collection['shops']}, {DIR_A, DIR_B})
        self.assertTrue(all(row['association_review_required'] for row in collection['shops']))

    def test_bad_pagination_and_flags_rejected(self):
        data, _, _, _ = directory_fixture()
        for args in ({'offset': True}, {'offset': -1}, {'offset': 10001}, {'offset': 100}, {'for_collection': 'yes'}):
            with self.subTest(args=args), self.assertRaises(ValueError): data.directory(args)


class CompletionRuntimeTests(unittest.TestCase):
    setUp = runtime.WorkspaceRuntimeTests.setUp
    category = runtime.WorkspaceRuntimeTests.category
    saved_schedule = runtime.WorkspaceRuntimeTests.saved_schedule
    normal_service = runtime.WorkspaceRuntimeTests.normal_service
    run_turn = runtime.WorkspaceRuntimeTests.run_turn
    state = runtime.WorkspaceRuntimeTests.state

    def test_planning_timeout_explains_stage_and_keeps_real_directory(self):
        with self.assertLogs('pdd_monitor.agent_workspace', level='WARNING') as logs:
            result = self.run_turn('先列出店铺再准备名单', [runtime.tool('list_shops'), TimeoutError('secret-must-not-log')])
        self.assertEqual(result['workspace_stage'], 'partial')
        self.assertEqual(result['workspace_result']['kind'], 'directory')
        self.assertIn('等待超时', result['continuation_notice'])
        self.assertEqual(result['execution_issue']['reason'], 'planning_timeout')
        self.assertNotIn('secret-must-not-log', str(logs.output) + json.dumps(result))
        self.ops.launch.assert_not_called()

    def test_context_read_consumes_deadline_before_network_planning(self):
        clock = [0]
        original = self.agent.context
        def slow_context(state):
            value = original(state)
            clock[0] = 151
            return value
        with patch('pdd_monitor.agent_workspace.time.monotonic', side_effect=lambda: clock[0]), \
             patch.object(self.agent, 'context', side_effect=slow_context):
            result = self.run_turn('核对二次元名单', [runtime.finish('不得调用')])
        self.assertEqual(self.planner.calls, [])
        self.assertEqual(result['execution_issue']['reason'], 'time_budget')
        self.assertEqual(result['workspace_stage'], 'partial')

    def test_receipt_decoration_failure_releases_busy_and_preserves_result(self):
        self.normal_service()
        cid = self.business.conversations.open()
        rid = 'f' * 48
        self.service.jobs[rid] = {'status': 'running', '_created': time.monotonic()}
        self.service.busy = True
        completed = {'assistant': True, 'status': 'completed', 'answer': '已核对完整名单。'}
        with patch.object(self.agent, 'run', return_value=completed), \
             patch.object(self.business, '_remember', return_value=completed), \
             patch.object(self.business.conversations, 'decorate', side_effect=ValueError('private-value')):
            self.business.work(rid, {'_conversation_id': cid})
        self.assertFalse(self.service.busy)
        self.assertEqual(self.service.jobs[rid]['answer'], completed['answer'])
        self.assertEqual(self.service.jobs[rid]['status'], 'completed')
        self.assertEqual(self.service.jobs[rid]['conversation_id'], cid)
        self.assertNotIn('private-value', json.dumps(self.service.jobs[rid]))


class FullMarketCompletionTests(unittest.TestCase):
    setUp = market.MarketWorkspaceTests.setUp
    category = runtime.WorkspaceRuntimeTests.category
    saved_schedule = runtime.WorkspaceRuntimeTests.saved_schedule
    normal_service = runtime.WorkspaceRuntimeTests.normal_service
    run_turn = runtime.WorkspaceRuntimeTests.run_turn
    state = runtime.WorkspaceRuntimeTests.state
    assert_no_writes = market.MarketWorkspaceTests.assert_no_writes

    def test_twenty_shops_each_top_five_complete_in_one_local_tool(self):
        runs, cards, catalog = [], [], self.agent.data._catalog()
        catalog['shops'] = []
        for number in range(20):
            sid, rid = 'shop_' + format(number, '024x'), 'run_' + format(number, '024x')
            name = '合成测试店' + str(number)
            catalog['shops'].append(dict(shop_id=sid, shop_name=name, identity_verified=True,
                is_deleted=False, categories=[{'id': self.anime, 'label': '二次元'}]))
            runs.append(dict(run_id=rid, shop_id=sid, shop_name=name, status='complete', end_boundary_observed=True,
                observed_from='2026-10-10T10:00:00+08:00', observed_to='2026-10-10T10:10:00+08:00'))
            for rank in range(7):
                cards.append(dict(observation_id=number * 10 + rank + 1, run_id=rid, view_order=rank + 1,
                    title=f'原神吧唧 合成{number}-{rank}', goods_id=str(number * 10 + rank + 1), identity_status='unique_goods_id',
                    sales_value=100-rank, sales_raw=f'已拼{100-rank}件', sales_label='已拼', sales_unit='件',
                    sales_precision='exact_display', price_raw='¥5', observed_at='2026-10-10T10:05:00+08:00'))
        self.query = AgentQuery(dict(id='twenty-shops', generatedAt=market.NOW,
            queries={'runs': {'rows': runs}, 'observations': {'rows': cards}}))
        with patch.object(self.agent.data, '_catalog', return_value=catalog):
            result = self.run_turn('把二次元所有店铺各自销量前5的数据列出来，先不采集', [
                runtime.tool('market_report', category='二次元', dimension='sales', top_per_shop=5),
                runtime.finish('20家店每家前5已分别列出，合计100张原卡。')])
        self.assertEqual(len(self.planner.calls), 2)
        report = result['market_report']
        self.assertEqual(report['report_version'], 'agent_market_report_v2')
        self.assertEqual(len(report['shop_rows']), 20)
        self.assertTrue(all(len(row['top_products']) == 5 for row in report['shop_rows']))
        self.assertEqual(len(result['workspace_result']['rows']), 100)
        self.assertEqual({row['sales_value'] for shop in report['shop_rows'] for row in shop['top_products']}, {100, 99, 98, 97, 96})
        observation = self.planner.calls[-1]['observations'][0]['result']
        self.assertEqual(observation['sales_coverage']['computed_shop_count'], 20)
        self.assertEqual(observation['sales_coverage']['reported_product_count'], 100)
        packet = model_packet(self.planner.calls[-1]['context'], self.planner.calls[-1]['observations'])
        self.assertNotIn('market_report', packet['observations'][0]['result'])
        self.assertNotIn('image_url', json.dumps(packet))
        self.assertLess(len(json.dumps(packet, ensure_ascii=False).encode()), 110000)
        self.assert_no_writes()

    def test_unrelated_daily_facts_not_injected_into_full_category_context(self):
        context = self.agent.context(self.state)
        self.assertIn('report_available', context['daily_research'])
        self.assertNotIn('candidates', context['daily_research'])
        self.assertNotIn('market', context['daily_research'])
        self.assertNotIn('shops', context['daily_research'])
        self.assertIn('daily_report', context['daily_research']['note'])

    def test_bulk_routing_contract_does_not_infer_missing_shops_from_single_read(self):
        self.assertIn('不循环20次单店', PROMPT)
        self.assertIn('不得用单店结果判断其余店铺缺数', PROMPT)
        self.assertIn('不得凭空凑20家', PROMPT)

    def test_sales_table_shows_numbers_and_ranks_each_public_metric_separately(self):
        run = dict(run_id='mixed-a', shop_id=A, shop_name='测试甲店', status='complete',
                   end_boundary_observed=True, observed_from='2026-10-11T10:00:00+08:00',
                   observed_to='2026-10-11T10:10:00+08:00')
        cards = []
        for metric in ('已拼', '已抢'):
            for value in (30, 70, 20, 60, 10, 50, 40):
                oid = len(cards) + 1
                cards.append(dict(observation_id=oid, run_id='mixed-a', view_order=oid,
                    title=f'原神吧唧{metric}{value}', goods_id=str(oid), identity_status='unique_goods_id',
                    sales_value=value, sales_raw=f'{metric}{value}件',
                    sales_label=metric, sales_unit='件', sales_precision='exact_display',
                    price_raw='¥5', observed_at='2026-10-11T10:05:00+08:00'))
        self.query = AgentQuery(dict(id='mixed-metrics', generatedAt=market.NOW,
            queries={'runs': {'rows': [run]}, 'observations': {'rows': cards}}))
        result = self.run_turn('各店各口径销量前5都列出', [runtime.tool('market_report',
            category='二次元', dimension='sales', top_per_shop=5), runtime.finish()])
        rows = [row['cells'] for row in result['workspace_result']['rows']]
        for metric in ('已拼', '已抢'):
            group = [row for row in rows if row['metric'] == metric]
            self.assertEqual([row['rank'] for row in group], ['1', '2', '3', '4', '5'])
            self.assertEqual([row['sales'] for row in group], [f'{metric}{v}件' for v in (70, 60, 50, 40, 30)])
        missing = [row for row in rows if row['shop'] == '测试乙店']
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]['sales'], '待补资料')
        self.assertEqual(missing[0]['rank'], '—')
        self.assertIn('共10张商品原卡', result['workspace_result']['summary'])
        self.assert_no_writes()

    def test_overview_summary_counts_registered_identities(self):
        result = self.run_turn('看二次元市场概览', [runtime.tool('market_report', category='二次元'), runtime.finish()])
        summary = result['workspace_result']['summary']
        self.assertIn('2个登记店铺身份', summary)
        self.assertNotIn('2家店', summary)


class MarketCandidateCompletionTests(unittest.TestCase):
    category = runtime.WorkspaceRuntimeTests.category
    saved_schedule = runtime.WorkspaceRuntimeTests.saved_schedule
    normal_service = runtime.WorkspaceRuntimeTests.normal_service
    send = runtime.WorkspaceRuntimeTests.send
    run_turn = runtime.WorkspaceRuntimeTests.run_turn
    state = runtime.WorkspaceRuntimeTests.state
    assert_no_writes = market.MarketWorkspaceTests.assert_no_writes
    dispatch = market.MarketWorkspaceTests.dispatch

    def setUp(self):
        market.MarketWorkspaceTests.setUp(self)
        self.daily.profile['category_id'] = self.anime

    def request(self, reference, steps=None):
        return self.send(dict(workspace=True, message='先评估这一款值不值得跟，不要保存或采集。',
            conversation_id=self.cid, market_candidate=reference), steps or [])

    def test_proactive_exact_card_binds_current_source_and_model_reference_without_write(self):
        _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'), [runtime.finish('先核对商品，再补成本。')])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['scope']['shop_id'], B)
        self.assertEqual(result['observation_ids'], [999])
        self.assertEqual(result['snapshot'], self.query._snapshot)
        context = self.planner.calls[0]['context']
        self.assertEqual(context['turn_reference']['shop']['shop_id'], B)
        self.assertEqual(context['turn_reference']['products'][0]['observation_id'], 999)
        self.assertEqual(context['turn_reference']['products'][0]['title'], self.query._cards[999]['title'])
        self.assertEqual(self.planner.calls[0]['observations'][0]['tool'], 'review_market_candidate')
        self.assertEqual(self.state['shop_id'], A)
        self.assertNotIn('confirmation_token', result)
        self.assert_no_writes()

    def test_invalid_foreign_old_partial_or_wrong_run_refs_never_rebind(self):
        refs = [dict(shop_id=A, observation_id=999, run_id='b-11'),
            dict(shop_id=A, observation_id=91, run_id='a-9'),
            dict(shop_id=B, observation_id=999, run_id='a-11'),
            dict(shop_id=B, observation_id=True, run_id='b-11'),
            dict(shop_id=B, observation_id=999, run_id='b-11', title='forged title'),
            dict(shop_id='shop_' + 'f' * 24, observation_id=999, run_id='b-11')]
        before = {key: deepcopy(self.state.get(key)) for key in ('query_shop_id', 'last_observation_ids')}
        for ref in refs:
            with self.subTest(reference=ref):
                _, result = self.request(ref)
                self.assertEqual(self.planner.calls, [])
                self.assertIn('重新选择', result['answer'])
                self.assertNotIn('observation_ids', result)
                self.assertEqual({key: self.state.get(key) for key in before}, before)
        self.query._runs['b-11']['end_boundary_observed'] = False
        _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
        self.assertIn('重新选择', result['answer'])
        self.assertEqual(self.planner.calls, [])
        self.assert_no_writes()

    def test_disabled_removed_or_changed_classification_scope_rejects_proactive_card(self):
        original = deepcopy(self.daily.profile)
        for profile in (dict(original, enabled=False), dict(original, shop_ids=[A]),
                        dict(original, category_id='category_missing')):
            with self.subTest(profile=profile):
                self.daily.profile = profile
                _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
                self.assertIn('重新选择', result['answer'])
                self.assertNotIn('observation_ids', result)
                self.assertEqual(self.planner.calls, [])
        self.daily.profile = original
        catalog = self.agent.data._catalog()
        next(row for row in catalog['shops'] if row['shop_id'] == B)['categories'] = []
        with patch.object(self.agent.data, '_catalog', return_value=catalog):
            _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
        self.assertIn('重新选择', result['answer'])
        self.assertEqual(self.planner.calls, [])
        self.assert_no_writes()

    def test_exact_session_report_can_supply_scope_when_daily_disabled(self):
        self.dispatch({'shop_ids': [B], 'dimension': 'sales'})
        self.daily.profile['enabled'] = False
        _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'), [runtime.finish()])
        self.assertEqual(result['observation_ids'], [999])
        _, rejected = self.request(dict(shop_id=A, observation_id=111, run_id='a-11'))
        self.assertIn('重新选择', rejected['answer'])
        self.assertNotIn('observation_ids', rejected)
        self.assert_no_writes()

    def test_deleted_unverified_or_replaced_source_cannot_reuse_session_report(self):
        self.dispatch({'shop_ids': [B], 'dimension': 'sales'})
        self.daily.profile['enabled'] = False
        original = self.agent.data._catalog()
        for changes in ({'is_deleted': True}, {'identity_verified': False}):
            catalog = deepcopy(original)
            next(row for row in catalog['shops'] if row['shop_id'] == B).update(changes)
            with self.subTest(changes=changes), patch.object(self.agent.data, '_catalog', return_value=catalog):
                _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
                self.assertIn('重新选择', result['answer'])
                self.assertNotIn('observation_ids', result)
        self.query._snapshot = dict(self.query._snapshot, id='new-source')
        _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
        self.assertIn('重新选择', result['answer'])
        self.assertEqual(self.planner.calls, [])
        self.assert_no_writes()

    def test_future_or_invalid_reference_time_is_rejected(self):
        run = self.query._runs['b-11']
        original = deepcopy(run)
        for stamp in ('2999-10-11T10:10:00+08:00', 'invalid-time'):
            run.update(original)
            run['observed_to'] = stamp
            _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
            self.assertIn('重新选择', result['answer'])
            self.assertNotIn('observation_ids', result)
        self.assertEqual(self.planner.calls, [])
        self.assert_no_writes()

    def test_proactive_exact_click_can_supersede_other_session_report_within_saved_scope(self):
        self.dispatch({'shop_ids': [A], 'dimension': 'sales'})
        _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'), [runtime.finish()])
        self.assertEqual(result['scope']['shop_id'], B)
        self.assertEqual(result['observation_ids'], [999])
        self.assert_no_writes()

    def test_scope_change_during_card_build_leaves_prior_context_intact(self):
        self.run_turn('先读甲店热销', [runtime.tool('analyze_products', shop_id=A, focus='sales', limit=1), runtime.finish()])
        prior = {key: deepcopy(self.state.get(key)) for key in ('query_shop_id', 'last_query_shop', 'last_observation_ids')}
        analyze = self.agent.analyze
        def changing_scope(args, state):
            result = analyze(args, state)
            self.daily.profile['enabled'] = False
            return result
        with patch.object(self.agent, 'analyze', side_effect=changing_scope):
            _, result = self.request(dict(shop_id=B, observation_id=999, run_id='b-11'))
        self.assertIn('重新选择', result['answer'])
        self.assertEqual({key: self.state.get(key) for key in prior}, prior)
        self.assert_no_writes()

    def test_candidate_envelopes_are_mutually_exclusive_before_execution(self):
        with self.assertRaises(ValueError):
            self.send(dict(workspace=True, message='核对所选', conversation_id=self.cid,
                market_candidate=dict(shop_id=B, observation_id=999, run_id='b-11'),
                daily_candidate=dict(shop_id=B, observation_id=999)))
        self.assertEqual(self.planner.calls, [])
        self.assert_no_writes()


class MarketPriceSummaryTests(unittest.TestCase):
    """Bounded copy of the real 2026-10-12 failed price summary, no live reads."""
    setUp = market.MarketWorkspaceTests.setUp
    category = runtime.WorkspaceRuntimeTests.category
    saved_schedule = runtime.WorkspaceRuntimeTests.saved_schedule
    normal_service = runtime.WorkspaceRuntimeTests.normal_service
    run_turn = runtime.WorkspaceRuntimeTests.run_turn
    state = runtime.WorkspaceRuntimeTests.state
    assert_no_writes = market.MarketWorkspaceTests.assert_no_writes

    @staticmethod
    def report():
        return dict(scope_label='二次元', scope=dict(shop_count=20, registered_identity_count=20,
            source_association_groups=[{}, {}]), coverage=dict(selected_listing_count=3937,
            today_complete_shop_count=15, stale_shop_count=5), price_rows=[
            dict(price_basis=basis, price_band=band, listing_count=count)
            for basis, counts in (('plain_display', (2554, 7, 1)), ('coupon_display', (1351, 23, 1)))
            for band, count in zip(('le10', '10to30', 'gt30'), counts)],
            price_summary=dict(plain_display=dict(mean=3.420219, median=2.9),
                               coupon_display=dict(mean=4.214851, median=3.9)))

    def test_real_failed_31_claim_conflicts_with_exact_full_32_references(self):
        # Verbatim price sentence from explicit_scope_override_result.json.
        answer = '价格上普通展示价≤10元有2554条（18家），券后≤10元1351条（9家），>10元仅31条，两个基准分开看；'
        facts = market_price_facts(self.report())
        self.assertEqual(facts['plain_display']['gt10'], 8)
        self.assertEqual(facts['coupon_display']['gt10'], 24)
        self.assertEqual(facts['combined_gt10_reference_count'], 32)
        self.assertTrue(market_price_claims_conflict(answer, self.report()))
        self.assertFalse(market_price_claims_conflict(answer.replace('仅31条', '共32条'), self.report()))

    def test_basis_and_threshold_specific_counts_are_valid(self):
        for answer in ('普通展示价>10元8条，券后展示价>10元24条。',
                       '普通展示价>10且≤30元7条，券后展示价>10且≤30元23条。',
                       '普通价≤30元2561条，券后价≤30元1374条。',
                       '普通价>30元1条，券后价>30元1条。',
                       '>30元2条。', '≤10元3905条。'):
            with self.subTest(answer=answer):
                self.assertFalse(market_price_claims_conflict(answer, self.report()))

    def test_number_from_wrong_basis_or_bucket_is_not_allowed(self):
        for answer in ('普通展示价>10元24条', '券后展示价≤10元2554条',
                       '普通价>30元7条', '普通价>10且≤30元8条', '>10元30条'):
            with self.subTest(answer=answer):
                self.assertTrue(market_price_claims_conflict(answer, self.report()))

    def test_means_and_medians_check_exact_basis_with_decimal_rounding(self):
        for answer in ('普通展示价均值¥3.42，券后价均值4.21元。',
                       '普通价中位数2.90元，券后价中位数¥3.90。', '普通价均价约3.4元。'):
            self.assertFalse(market_price_claims_conflict(answer, self.report()))
        for answer in ('普通展示价均值¥4.21', '券后价中位数¥2.90', '普通价均值¥3.90'):
            self.assertTrue(market_price_claims_conflict(answer, self.report()))

    def test_subgroup_hypothetical_and_qualitative_interpretation_are_not_rewritten(self):
        for answer in ('原神普通展示价>10元7条。', '若普通价均值变成10元，再复核成本。',
                       '建议先比较同IP与同形态，再结合增长核对跟品价值。',
                       '普通价≤10元2554条，>10元8条。'):
            self.assertFalse(market_price_claims_conflict(answer, self.report()))

    def test_finish_corrects_known_failure_keeps_report_and_valid_question(self):
        report = self.report()
        question = '要不要按同一IP、同一形态和价格基准继续核对原卡？'
        source = dict(assistant=True, status='completed', answer='原报告已完成。', market_report=deepcopy(report))
        with patch.object(self.agent, 'dispatch', return_value=({}, source, False)):
            result = self.run_turn('看全部二次元的价格定位', [runtime.tool('market_report'),
                runtime.finish('>10元仅31条，可以据此继续核对。', question)])
        self.assertIn('合计32条', result['answer'])
        self.assertIn('普通展示价均值¥3.42', result['answer'])
        self.assertIn('券后展示价均值¥4.21', result['answer'])
        self.assertIn('20个登记店铺身份', result['answer'])
        self.assertIn('2组来源关联', result['answer'])
        self.assertEqual(result['next_question'], question)
        self.assertEqual(result['market_report'], report)
        self.assertEqual(result['workspace_stage'], 'ready')
        self.assertNotIn('31条', str(self.business.conversations.history(self.cid)))
        self.assert_no_writes()

    def test_finish_checks_question_and_actions_but_keeps_legal_answer(self):
        answer = '普通展示价>10元8条，券后展示价>10元24条，建议按同规格继续核对。'
        step = dict(runtime.finish(answer, '>10元仅31条，要继续吗？'), next_actions=[
            dict(label='比较基准', message='普通价>10元8条，进一步比较规格'),
            dict(label='继续31条', message='>10元仅31条，展开这些商品')])
        source = dict(assistant=True, status='completed', answer='已完成', market_report=self.report())
        with patch.object(self.agent, 'dispatch', return_value=({}, source, False)):
            result = self.run_turn('核对展示价格', [runtime.tool('market_report'), step])
        self.assertEqual(result['answer'], answer)
        self.assertNotIn('31', result['next_question'])
        self.assertEqual(len(result['next_actions']), 1)
        self.assertEqual(result['next_actions'][0]['label'], '比较基准')

    def test_market_tool_sends_computed_totals_and_verified_summary_to_planner(self):
        result = self.run_turn('先看价格', [runtime.tool('market_report', category='二次元'), runtime.finish()])
        data = self.planner.calls[1]['observations'][0]['result']
        self.assertEqual(data['price_band_totals'], market_price_facts(result['market_report']))
        self.assertEqual(data['verified_market_summary'], verified_market_summary(result['market_report']))
        self.assertFalse(market_price_claims_conflict(data['verified_market_summary'], result['market_report']))


if __name__ == '__main__': unittest.main()
