"""Market tool and daily integration using disposable catalogue/source fixtures."""
from copy import deepcopy
import json
from unittest.mock import Mock, patch
import unittest

from pdd_monitor.agent_daily import DailyAgent
from pdd_monitor.agent_insights import _clock
from pdd_monitor.agent_market import build_market_evidence
from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_workspace_market import compact_daily_market
from pdd_monitor.agent_workspace_protocol import model_packet
from pdd_monitor.shop_management import load_shop_management
from tests import test_agent_workspace_runtime as runtime
from tests.test_agent_daily_workspace import DailyFake
from tests.test_agent_insights import fixture


A, B, tool, finish = runtime.A, runtime.B, runtime.tool, runtime.finish
NOW = '2026-10-11T12:00:00+08:00'


class MarketWorkspaceTests(unittest.TestCase):
    category = runtime.WorkspaceRuntimeTests.category
    saved_schedule = runtime.WorkspaceRuntimeTests.saved_schedule
    normal_service = runtime.WorkspaceRuntimeTests.normal_service
    run_turn = runtime.WorkspaceRuntimeTests.run_turn
    state = runtime.WorkspaceRuntimeTests.state

    def setUp(self):
        runtime.WorkspaceRuntimeTests.setUp(self)
        data = fixture()
        for run in data['queries']['runs']['rows']:
            run.update(shop_id=A if run['shop_id'] == 'a' else B,
                       shop_name='测试甲店' if run['shop_id'] == 'a' else '测试乙店')
        for card in data['queries']['observations']['rows']:
            card.update(title='原神可爱徽章', price_raw='¥10' if card['view_order'] == 1 else '券后¥6')
        self.query = AgentQuery(data)
        self.normal_service()
        self.cid = self.business.conversations.open(shop_id=A)
        self.daily = self.service.daily = DailyFake(self.query)
        self.service.profit = Mock()
        self.service.profit.start.side_effect = AssertionError('Read must not persist trials')
        self.anime = self.category('二次元')
        self.actions.apply(self.actions.prepare('category_set_many', {'changes': [
            {'shop_id': A, 'category': self.anime}, {'shop_id': B, 'category': self.anime}]}))
        self.management_before = deepcopy(load_shop_management(self.project)[0])
        self.collection_saves_before = self.collection.saves
        self.collection_state_before = deepcopy(self.collection.state)
        self.files_before = {str(path.relative_to(self.project)): path.read_bytes()
                             for path in self.project.rglob('*') if path.is_file()}

    def dispatch(self, arguments=None):
        with patch('pdd_monitor.agent_market_report._clock', side_effect=lambda value: _clock(NOW)):
            return self.agent.dispatch('market_report', arguments or {}, {'_conversation_id': self.cid})

    def assert_no_writes(self):
        self.ops.launch.assert_not_called()
        self.service.profit.start.assert_not_called()
        self.assertEqual(self.daily.applied, [])
        self.assertEqual(self.collection.saves, self.collection_saves_before)
        self.assertEqual(self.collection.state, self.collection_state_before)
        self.assertEqual(load_shop_management(self.project)[0], self.management_before)
        self.assertFalse(self.business.pending)

    def test_explicit_category_full_scope_not_page_shop(self):
        self.state['query_shop_id'] = B
        data, result, prepared = self.dispatch({'category': '二次元'})
        self.assertEqual(data['scope']['shop_count'], 2)
        self.assertEqual(set(data['scope']['shop_names']), {'测试甲店', '测试乙店'})
        self.assertEqual(data['scope_label'], '二次元')
        self.assertEqual(result['workspace_result']['kind'], 'market')
        self.assertFalse(prepared)
        self.assertNotIn('scope', result)
        self.assertNotIn('observation_ids', result)
        self.assert_no_writes()

    def test_explicit_ids_and_ip_form_filter_are_exact(self):
        data, result, _ = self.dispatch({'shop_ids': [B], 'dimension': 'intersection', 'ip': '原神', 'form': '徽章/吧唧'})
        self.assertEqual(data['scope']['shop_names'], ['测试乙店'])
        self.assertEqual(data['coverage']['selected_listing_count'], 1)
        self.assertEqual(data['scope']['filters'], {'ip': 'genshin', 'form': 'badge'})
        self.assertEqual({ref['shop_id'] for ref in data['source_refs']}, {B})
        self.assertEqual(result['workspace_result']['rows'][0]['cells']['dimension'], '作品×形态×价档')
        self.assert_no_writes()

    def test_default_uses_saved_enabled_observation_scope_and_never_page(self):
        self.daily.profile['shop_ids'] = [B]
        self.state['query_shop_id'] = A
        data, _, _ = self.dispatch()
        self.assertEqual(data['scope']['shop_count'], 1)
        self.assertEqual(data['scope']['shop_names'], ['测试乙店'])
        self.assertEqual(data['scope_label'], '二次元')
        self.assert_no_writes()

    def test_no_default_scope_or_disabled_profile_never_falls_back(self):
        for profile in (dict(self.daily.profile, enabled=False), dict(self.daily.profile, shop_ids=[])):
            with self.subTest(profile=profile):
                self.daily.profile = profile
                with self.assertRaises(ValueError), patch('pdd_monitor.agent_market.build_market_evidence') as build:
                    self.dispatch()
                build.assert_not_called()
        self.service.daily = None
        with self.assertRaises(ValueError):
            self.dispatch()
        self.assert_no_writes()

    def test_bad_scope_duplicate_unknown_category_ids_and_arguments_rejected(self):
        invalid = [
            {'category': '不存在'}, {'category': ''}, {'category': '二次元', 'shop_ids': [A]},
            {'shop_ids': [A, A]}, {'shop_ids': []}, {'shop_ids': 'all'}, {'shop_ids': ['当前店']},
            {'shop_ids': ['shop_' + 'c' * 24]}, {'shop_ids': [True]}, {'dimension': 'raw_sql'},
            {'ip': ''}, {'form': 123}, {'category': '二次元', 'source_url': 'https://private.test'},
        ]
        for arguments in invalid:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.dispatch(arguments)
        self.assert_no_writes()

    def test_deleted_or_identity_unverified_shop_rejected_for_explicit_and_default_scope(self):
        original = self.collection.raw[1]['status']
        self.collection.raw[1]['status'] = 'needs_identity'
        for arguments in ({'shop_ids': [B]}, {}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.dispatch(arguments)
        self.collection.raw[1]['status'] = original
        catalog = self.agent.data._catalog()
        next(row for row in catalog['shops'] if row['shop_id'] == B).update(is_deleted=True, identity_verified=False)
        with patch.object(self.agent.data, '_catalog', return_value=catalog):
            with self.assertRaises(ValueError):
                self.dispatch({'shop_ids': [B]})
        self.assert_no_writes()

    def test_source_snapshot_change_during_engine_read_rejects_result(self):
        original = self.service.query
        changed = deepcopy(self.query)
        changed._snapshot['id'] = 'changed-source'
        with patch.object(self.service, 'query', side_effect=[self.query, changed]):
            with self.assertRaisesRegex(ValueError, '快照已更新'):
                self.dispatch({'shop_ids': [A, B]})
        self.assertIs(self.service.query.__func__, original.__func__)
        self.assert_no_writes()

    def test_catalog_revision_change_during_engine_read_rejects_result(self):
        first = self.agent.data._catalog()
        changed = deepcopy(first)
        changed['management_revision'] += 1
        with patch.object(self.agent.data, '_catalog', side_effect=[first, changed]):
            with self.assertRaisesRegex(ValueError, '分类已更新|目录已更新|研究范围'):
                self.dispatch({'shop_ids': [A, B]})
        self.assert_no_writes()

    def test_catalog_identity_can_change_without_management_revision(self):
        def change_identity(query, shops, **arguments):
            report = build_market_evidence(query, shops, **arguments)
            self.collection.raw[1]['status'] = 'needs_identity'
            return report
        with patch('pdd_monitor.agent_market_report.build_market_evidence', side_effect=change_identity):
            with self.assertRaisesRegex(ValueError, '目录|身份|范围'):
                self.dispatch({'shop_ids': [A, B]})
        self.assert_no_writes()

    def test_category_membership_change_without_revision_cannot_reuse_old_scope(self):
        first = self.agent.data._catalog()
        changed = deepcopy(first)
        next(row for row in changed['shops'] if row['shop_id'] == B).update(categories=[], current_category=None)
        calls = []
        def changing_catalog():
            calls.append(1)
            return deepcopy(first if len(calls) == 1 else changed)
        with patch.object(self.agent.data, '_catalog', side_effect=changing_catalog):
            with self.assertRaisesRegex(ValueError, '目录|分类|范围'):
                self.dispatch({'category': '二次元'})
        self.assert_no_writes()

    def test_default_scope_changed_between_first_profile_and_resolution_is_rejected(self):
        first = self.daily.scope()
        changed = deepcopy(first)
        changed.update(shop_ids=[B], shop_names=['测试乙店'], revision=1)
        calls = []
        def changing_scope():
            calls.append(1)
            return deepcopy(first if len(calls) == 1 else changed)
        with patch.object(self.daily, 'scope', side_effect=changing_scope):
            with self.assertRaisesRegex(ValueError, '观察清单|研究范围'):
                self.dispatch()
        self.assert_no_writes()

    def test_default_profile_changes_during_engine_read_is_rejected(self):
        original = self.daily.scope
        def change_profile(query, shops, **arguments):
            report = build_market_evidence(query, shops, **arguments)
            self.daily.profile.update(revision=self.daily.profile['revision'] + 1, shop_ids=[B])
            return report
        with patch('pdd_monitor.agent_market_report.build_market_evidence', side_effect=change_profile):
            with self.assertRaisesRegex(ValueError, '观察清单|研究范围'):
                self.dispatch()
        self.assertIs(self.daily.scope.__func__, original.__func__)
        self.assert_no_writes()

    def test_market_visible_rows_are_scalar_chinese_and_price_bases_separate(self):
        _, result, _ = self.dispatch({'category': '二次元', 'dimension': 'form'})
        rows = result['workspace_result']['rows']
        self.assertTrue(rows)
        self.assertEqual({row['cells']['dimension'] for row in rows}, {'商品形态'})
        self.assertTrue(all(type(value) is str for row in rows for value in row['cells'].values()))
        price = rows[0]['cells']['price']
        self.assertIn('普通', price)
        self.assertIn('券后', price)
        self.assertIn('¥10', price)
        self.assertIn('¥6', price)
        _, result, _ = self.dispatch({'dimension': 'forecast'})
        display = json.dumps(result['workspace_result'], ensure_ascii=False)
        self.assertNotIn('insufficient_data', display)
        self.assertNotIn('not_run', display)
        self.assertIn('最长连续完整记录3天', display)
        self.assertIn('真实回测未运行', display)
        self.assert_no_writes()

    def test_market_read_clears_old_single_shop_product_canvas(self):
        self.run_turn('看甲店热销', [tool('analyze_products', shop_id=A, focus='sales', limit=1), finish()])
        self.assertTrue(self.state['workspace_state']['last_products'])
        with patch('pdd_monitor.agent_market_report._clock', side_effect=lambda value: _clock(NOW)):
            result = self.run_turn('现在综合二次元店铺', [tool('market_report', category='二次元'), finish('先看跨店覆盖与变化。')])
        self.assertEqual(result['workspace_result']['kind'], 'market')
        self.assertNotIn('scope', result)
        self.assertNotIn('observation_ids', result)
        self.assertEqual(self.state['last_observation_ids'], [])
        self.assertEqual(self.state['workspace_state']['last_products'], [])
        self.assertIsNone(self.state['workspace_state']['last_result_shop'])
        self.assertNotIn('confirmation_token', result)
        def next_turn(call):
            self.assertEqual(call['context']['last_products'], [])
            self.assertEqual(call['context']['turn_reference']['products'], [])
            self.assertIsNone(call['context']['last_result_shop'])
            return finish('请先选一个有源依据的商品，再测算成本。')
        followup = self.run_turn('先讨论跟品成本，别默认原来那一款', [next_turn])
        self.assertNotIn('observation_ids', followup)
        self.assert_no_writes()

    def test_workspace_market_dispatch_model_packet_whitelist_and_original_message(self):
        message = '按二次元全部店铺看作品和价格分布，先别采集。'
        with patch('pdd_monitor.agent_market_report._clock', side_effect=lambda value: _clock(NOW)):
            result = self.run_turn(message, [tool('market_report', category='二次元'), finish('先看陈列参考，不判断客户接受价。')])
        self.assertEqual(result['workspace_result']['kind'], 'market')
        call = self.planner.calls[-1]
        self.assertEqual(call['message'], message)
        self.assertEqual(call['observations'][0]['tool'], 'market_report')
        packet = model_packet(call['context'], call['observations'])
        encoded = json.dumps(packet, ensure_ascii=False)
        self.assertNotIn('https://', encoded)
        self.assertNotIn('price_raw', encoded)
        self.assertNotIn('source_url', encoded)
        self.assertNotIn('file_path', encoded)
        self.assertLess(len(encoded.encode('utf-8')), 110000)
        self.assert_no_writes()

    def test_daily_compact_keeps_safe_market_facts_and_growth_dates(self):
        report = build_market_evidence(self.query, [dict(shop_id=A, shop_name='测试甲店'),
            dict(shop_id=B, shop_name='测试乙店')], now=NOW)
        report['secret'] = 'should-not-leave'
        report['source_refs'][0]['url'] = 'https://private.test'
        compact = compact_daily_market(report)
        self.assertNotIn('source_refs', compact)
        self.assertEqual([group['from_date'] for group in compact['growth_groups']], ['2026-10-10', '2026-10-09'])
        facts = DailyAgent.model_evidence({'market': report, 'shops': [], 'coverage': {},
                                         'candidates': [], 'provisional_candidates': []})
        self.assertEqual(facts['market'], compact)
        model_packet({'daily_research': facts}, [])
        encoded = json.dumps(facts, ensure_ascii=False)
        self.assertNotIn('should-not-leave', encoded)
        self.assertNotIn('https://', encoded)
        self.assertLess(len(encoded.encode('utf-8')), 35000)
        for key in ('ip_rows', 'form_rows', 'price_rows', 'style_rows', 'intersection_rows'):
            self.assertLessEqual(len(compact[key]), 3)
        self.assert_no_writes()

    def test_three_hundred_shop_daily_compact_does_not_send_all_ids(self):
        shops = [dict(shop_id=A, shop_name='测试甲店'), dict(shop_id=B, shop_name='测试乙店')]
        shops += [dict(shop_id='shop_' + format(index, '024x'), shop_name=f'未采店{index}') for index in range(298)]
        report = build_market_evidence(self.query, shops, now=NOW)
        compact = compact_daily_market(report)
        self.assertEqual(compact['scope']['shop_count'], 300)
        self.assertLessEqual(len(compact['scope']['shop_names']), 20)
        self.assertNotIn('shops', compact['scope'])
        self.assertNotIn('shop_ids', compact['scope'])
        model_packet({'daily_research': {'market': compact}}, [])
        self.assert_no_writes()


if __name__ == '__main__':
    unittest.main()
