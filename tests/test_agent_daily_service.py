"""Daily Agent cache/scope contracts use a temporary project and pure fakes."""
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_daily import DailyAgent


A, B, C = ['shop_' + str(number) * 24 for number in range(1, 4)]
ANIME, PET = 'category_' + 'a' * 24, 'category_' + 'b' * 24
NOW = '2026-10-11T12:00:00+08:00'


class FakeQuery:
    def __init__(self):
        self._snapshot = {'id': 'daily-test', 'generated_at': NOW, 'sha256': 'f' * 64}
        self._shops = {A: {'shop_id': A}, B: {'shop_id': B}}
        self.cards = {100: {'shop_id': A, 'run_id': 'run_a', 'observation_id': 100},
                      200: {'shop_id': B, 'run_id': 'run_b', 'observation_id': 200}}

    def _check_card(self, oid, sid):
        if oid not in self.cards or self.cards[oid]['shop_id'] != sid:
            raise ValueError('原卡不属于指定店铺。')
        return deepcopy(self.cards[oid])


def catalog():
    anime, pet = {'id': ANIME, 'label': '二次元'}, {'id': PET, 'label': '宠物'}
    return {'management_revision': 1, 'categories': [anime, pet], 'shops': [
        {'shop_id': A, 'shop_name': '二次元A店', 'categories': [anime], 'current_category': anime,
         'identity_verified': True, 'is_deleted': False},
        {'shop_id': B, 'shop_name': '二次元B店', 'categories': [anime], 'current_category': anime,
         'identity_verified': True, 'is_deleted': False},
        {'shop_id': C, 'shop_name': '宠物店', 'categories': [pet], 'current_category': pet,
         'identity_verified': True, 'is_deleted': False},
    ]}


def evidence(query, shop_ids):
    card = {'shop_id': A, 'run_id': 'run_a', 'observation_id': 100, 'title': '真实商品',
            'image_url': 'https://private.example/original.png', 'raw_text': 'private original card text'}
    return {'version': 1, 'date': '2026-10-11', 'snapshot': deepcopy(query._snapshot),
            'summary': '本机事实：2家店已核对，成本未知。', 'covered_shop_ids': list(shop_ids),
            'shops': [{'shop_id': sid, 'shop_name': '店铺', 'date': '2026-10-11'} for sid in shop_ids],
            'candidates': [{'shop_id': A, 'run_id': 'run_a', 'observation_id': 100,
                            'title': '真实商品', 'anchor_card': deepcopy(card), 'card': deepcopy(card),
                            'delta': 20, 'growth_rate': 1., 'from_date': '2026-10-10',
                            'to_date': '2026-10-11', 'previous_value': 20, 'current_value': 40,
                            'previous_run_id': 'run_prev_a', 'previous_observation_id': 90,
                            'identity_confirmed': True, 'cost_status': 'unknown'}],
            'provisional_candidates': [], 'coverage': {'shops': len(shop_ids), 'missing_today': 0},
            'website_collection_performed': False, 'business_data_written': False}


class DailyServiceTests(unittest.TestCase):
    def test_model_facts_keep_actual_cross_day_interval_and_normalized_growth(self):
        original = evidence(FakeQuery(), [A])
        period = {'key': 'previous', 'label': '今天对比前次完整采集日', 'from_date': '2026-10-09',
                  'to_date': '2026-10-11', 'comparison_days': 2, 'fallback_used': True,
                  'state': 'available', 'private_file_path': 'C:/hidden'}
        original['shops'][0]['selected_comparison'] = period
        original['candidates'] = [{'shop_id': A, 'growth': {'delta': 15, 'daily_delta': 7.5,
                                  'comparison_days': 2, 'interval_days': 2, 'rapid_basis': 'per_24h',
                                  'rapid_growth': False}}]
        facts = DailyAgent.model_evidence(original)
        self.assertEqual(facts['shops'][0]['selected_comparison']['comparison_days'], 2)
        self.assertTrue(facts['shops'][0]['selected_comparison']['fallback_used'])
        self.assertNotIn('private_file_path', facts['shops'][0]['selected_comparison'])
        self.assertEqual(facts['candidates'][0]['growth']['daily_delta'], 7.5)
        self.assertFalse(facts['candidates'][0]['growth']['rapid_growth'])

    def test_model_facts_keep_today_completeness_separate_from_missing_comparison_baseline(self):
        original = evidence(FakeQuery(), [A, B])
        original['coverage'] = {'today_complete': 1, 'missing_today': 1,
                                'today_complete_shop_ids': [A], 'missing_today_shop_ids': [B]}
        original['shops'][0].update(freshness={'today_complete': True, 'private_file_path': 'C:/hidden'},
                                   status='needs_data', summary='缺昨天基线，不能比较。')
        original['shops'][1]['freshness'] = {'today_complete': False}
        facts = DailyAgent.model_evidence(original)
        self.assertEqual(facts['coverage']['today_complete_shop_ids'], [A])
        self.assertEqual(facts['coverage']['missing_today_shop_ids'], [B])
        self.assertEqual(facts['shops'][0]['freshness'], {'today_complete': True})
        self.assertEqual(facts['shops'][0]['status'], 'needs_data')
        self.assertEqual(facts['shops'][1]['freshness'], {'today_complete': False})

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.query = FakeQuery()
        self.clock_value = datetime.fromisoformat(NOW)
        self.catalog = catalog()
        self.catalog_patch = patch('pdd_monitor.agent_daily.WorkspaceData._catalog',
                                   side_effect=lambda: deepcopy(self.catalog))
        self.catalog_patch.start()
        self.addCleanup(self.catalog_patch.stop)
        self.planner = SimpleNamespace(plan_workspace=Mock(return_value={'action': 'finish', 'answer': '今日核对完成，采购成本仍需确认。'}))
        self.collection = Mock()
        self.service = SimpleNamespace(project=self.project, query=Mock(return_value=self.query),
                                       planner=self.planner, collection=self.collection, business=None)
        self.builder = Mock(side_effect=lambda service, ids, now=None: evidence(self.query, ids))
        self.daily = DailyAgent(self.service, evidence_builder=self.builder, clock=lambda: self.clock_value)

    def save_scope(self, args=None):
        proposal = self.daily.prepare_scope(args or {'category': '二次元'})
        self.daily.apply_scope(proposal)
        return self.daily._current()

    def generate(self, args=None):
        profile, key = self.save_scope(args)
        self.daily._generate(profile, key)
        return profile, key

    def test_no_scope_is_read_only_and_never_defaults_to_page_shop(self):
        self.service.current_shop_id = A
        with patch('pdd_monitor.agent_daily.threading.Thread') as thread:
            status = self.daily.status()
        self.assertEqual(status['status'], 'needs_scope')
        self.assertIsNone(status['report'])
        self.assertFalse(status['profile']['enabled'])
        self.assertEqual(status['profile']['shop_ids'], [])
        thread.assert_not_called()
        self.builder.assert_not_called()
        self.service.query.assert_not_called()
        self.collection.assert_not_called()
        self.assertEqual(self.collection.mock_calls, [])
        self.assertFalse((self.project / 'state').exists())
        with self.assertRaises(ValueError):
            self.daily.prepare_scope({'enabled': True})

    def test_explicit_category_resolves_all_verified_members_and_saves_only_profile(self):
        proposal = self.daily.prepare_scope({'category': '二次元'})
        self.assertEqual(proposal['scope']['shop_ids'], [A, B])
        self.assertEqual(proposal['after']['shop_ids'], [])
        receipt = self.daily.apply_scope(proposal)
        self.assertEqual(receipt['revision'], 1)
        self.assertEqual(self.daily.profile()['category_id'], ANIME)
        self.assertEqual(self.daily.scope()['shop_ids'], [A, B])
        self.assertEqual(list(self.project.rglob('*.json')), [self.daily.folder / 'profile.json'])
        self.builder.assert_not_called()
        self.service.query.assert_not_called()
        self.collection.assert_not_called()

    def test_profile_compare_and_swap_refuses_stale_proposal(self):
        first = self.daily.prepare_scope({'shop_ids': [A]})
        stale = deepcopy(first)
        self.daily.apply_scope(first)
        before = (self.daily.folder / 'profile.json').read_bytes()
        with self.assertRaises(ValueError):
            self.daily.apply_scope(stale)
        self.assertEqual((self.daily.folder / 'profile.json').read_bytes(), before)
        self.assertEqual(self.daily.scope()['shop_ids'], [A])

    def test_category_unverified_member_is_reported_and_explicit_changed_identity_rejected(self):
        self.catalog['shops'][1]['identity_verified'] = False
        profile, _ = self.save_scope()
        self.assertEqual(profile['shop_ids'], [A])
        self.assertEqual(profile['needs_review'], ['二次元B店'])
        self.catalog['shops'][0]['is_deleted'] = True
        with self.assertRaises(ValueError):
            self.daily.prepare_scope({'shop_ids': [A]})
        self.assertEqual(self.daily.profile()['revision'], 1)

    def test_invalid_scope_input_cannot_write_or_collect(self):
        for args in ({}, {'category': '不存在'}, {'category': '二次元', 'shop_ids': [A]},
                     {'shop_ids': [A, A]}, {'shop_ids': []}, {'shop_ids': ['模糊店名']},
                     {'enabled': 1}, {'current_shop': A}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.daily.prepare_scope(args)
        self.assertFalse(self.daily.folder.exists())
        self.collection.assert_not_called()

    def test_current_report_is_reused_without_duplicate_model_or_worker(self):
        _, key = self.generate()
        with patch('pdd_monitor.agent_daily.threading.Thread') as thread:
            status = self.daily.status()
        self.assertEqual(status['status'], 'ready')
        self.assertTrue(status['report_current'])
        self.assertEqual(self.daily.key, key)
        self.assertEqual(self.builder.call_count, 1)
        self.assertEqual(self.planner.plan_workspace.call_count, 1)
        thread.assert_not_called()
        self.collection.assert_not_called()
        self.assertFalse(status['report']['business_data_written'])
        self.assertFalse(status['report']['website_collection_performed'])

    def test_beijing_day_boundary_invalidates_cached_report_even_same_snapshot(self):
        self.generate()
        self.clock_value = datetime.fromisoformat('2026-10-11T16:01:00Z')
        status = self.daily.status(refresh=False)
        self.assertFalse(status['report_current'])
        self.assertEqual(status['report']['date'], '2026-10-11')
        with self.assertRaises(ValueError):
            self.daily.candidate({'shop_id': A, 'observation_id': 100})

    def test_snapshot_change_and_scope_revision_invalidate_cached_report(self):
        self.generate()
        self.query._snapshot['sha256'] = 'b' * 64
        self.assertFalse(self.daily.status(refresh=False)['report_current'])
        self.query._snapshot['sha256'] = 'f' * 64
        self.daily.apply_scope(self.daily.prepare_scope({'shop_ids': [A]}))
        self.assertFalse(self.daily.status(refresh=False)['report_current'])

    def test_collection_plan_enable_time_and_targets_invalidate_cached_report(self):
        plan = {'enabled': False, 'time': '09:00', 'blocked': False, 'targets': [{'shop_id': A}], 'revision': 1}
        actions = SimpleNamespace(watchlist_read=Mock(return_value={'items': []}), trials=None,
                                  schedule_read=Mock(side_effect=lambda: {'plan': deepcopy(plan)}))
        self.service.business = SimpleNamespace(workspace=SimpleNamespace(actions=actions))
        self.service.operations = SimpleNamespace(batch=object())
        profile, _ = self.generate()
        self.assertTrue(self.daily.status(refresh=False)['report_current'])
        self.assertFalse(self.daily.report['collection_plan']['enabled'])
        plan['next_at'] = '2026-10-12T09:00:00+08:00'
        self.assertTrue(self.daily.status(refresh=False)['report_current'])
        for change in ({'enabled': True}, {'time': '20:30'}, {'targets': [{'shop_id': B}]}, {'blocked': True}):
            plan.update(change)
            plan['revision'] += 1
            with self.subTest(change=change):
                self.assertFalse(self.daily.status(refresh=False)['report_current'])
                profile, key = self.daily._current()
                self.daily._generate(profile, key)
                self.assertTrue(self.daily.status(refresh=False)['report_current'])
                self.assertEqual(self.daily.report['collection_plan']['time'], plan['time'])
                self.assertEqual(self.daily.report['collection_plan']['shop_ids'], [row['shop_id'] for row in plan['targets']])
        self.collection.assert_not_called()
        self.assertEqual(self.collection.mock_calls, [])

    def test_verified_shop_without_published_products_does_not_break_whole_daily_report(self):
        def read_trial(args):
            if args['shop_id'] not in self.query._shops:
                raise ValueError('该店铺还没有正式审阅记录。')
            return {'status': 'ok', 'trials': []}
        bridge = SimpleNamespace(read=Mock(side_effect=read_trial))
        actions = SimpleNamespace(watchlist_read=Mock(return_value={'items': []}), trials=bridge)
        self.service.business = SimpleNamespace(workspace=SimpleNamespace(actions=actions))
        self.service.operations = SimpleNamespace(batch=None)
        self.generate({'shop_ids': [A, C]})
        status = self.daily.status(refresh=False)
        self.assertTrue(status['report_current'])
        self.assertEqual([row['shop_id'] for row in status['report']['shops']], [A, C])
        self.assertEqual(status['report']['candidates'][0]['observation_id'], 100)
        self.assertFalse(status['report']['business_data_written'])
        self.assertFalse(status['report']['website_collection_performed'])
        self.assertNotIn(C, [call.args[0]['shop_id'] for call in bridge.read.call_args_list])
        self.collection.assert_not_called()

    def test_late_model_response_for_changed_snapshot_is_never_saved(self):
        profile, key = self.save_scope()
        def late(*args, **kwargs):
            self.query._snapshot['sha256'] = 'b' * 64
            return {'action': 'finish', 'answer': '这是旧资料的回复。'}
        self.planner.plan_workspace.side_effect = late
        self.daily._generate(profile, key)
        self.assertIsNone(self.daily.report)
        self.assertFalse((self.daily.folder / 'latest.json').exists())
        self.assertEqual(self.daily.failed_key, key)
        self.assertFalse(self.daily.busy)
        self.collection.assert_not_called()

    def test_late_reply_after_category_membership_changes_is_not_current_or_saved(self):
        profile, key = self.save_scope()
        def late(*args, **kwargs):
            self.catalog['shops'][1]['categories'] = [{'id': PET, 'label': '宠物'}]
            return {'action': 'finish', 'answer': '这是旧观察清单回复。'}
        self.planner.plan_workspace.side_effect = late
        self.daily._generate(profile, key)
        self.assertIsNone(self.daily.report)
        self.assertFalse((self.daily.folder / 'latest.json').exists())
        self.assertFalse(self.daily.busy)

    def test_pause_retains_old_evidence_but_does_not_present_current_or_generate(self):
        self.generate()
        old = deepcopy(self.daily.report)
        self.daily.apply_scope(self.daily.prepare_scope({'enabled': False}))
        with patch('pdd_monitor.agent_daily.threading.Thread') as thread:
            status = self.daily.status()
        self.assertEqual(status['status'], 'needs_scope')
        self.assertIsNone(status['report'])
        self.assertFalse(status['report_current'])
        self.assertEqual(self.daily.report, old)
        thread.assert_not_called()

    def test_supported_model_failure_keeps_current_local_facts(self):
        self.planner.plan_workspace.side_effect = TimeoutError('private secret error')
        self.generate()
        status = self.daily.status(refresh=False)
        self.assertTrue(status['report_current'])
        self.assertEqual(status['report']['candidates'][0]['delta'], 20)
        self.assertIn('本机事实', status['report']['summary'])
        self.assertNotIn('private secret error', status['report']['summary'])
        self.assertFalse(status['report']['business_data_written'])
        self.collection.assert_not_called()

    def test_unexpected_model_error_or_malformed_return_keeps_local_facts(self):
        for response in (None, [], 'plain answer', TypeError('private malformed model transport')):
            with self.subTest(response=type(response).__name__):
                self.daily.report, self.daily.key = None, None
                self.daily.failed_key = None
                self.planner.plan_workspace.side_effect = response if isinstance(response, Exception) else None
                self.planner.plan_workspace.return_value = response
                profile, key = self.daily._current() if self.daily.profile()['enabled'] else self.save_scope()
                self.daily._generate(profile, key)
                status = self.daily.status(refresh=False)
                self.assertTrue(status['report_current'])
                self.assertEqual(status['report']['candidates'][0]['delta'], 20)
                self.assertIn('本机事实', status['report']['summary'])
                self.assertFalse(status['report']['business_data_written'])

    def test_model_packet_excludes_cards_urls_raw_text_and_local_paths_recursively(self):
        self.generate()
        source = evidence(self.query, [A, B])
        source['candidates'][0]['title'] += ' https://private.example/title?secret=bad'
        source['followed'] = [{'shop_id': A, 'title': '关注标题', 'raw_text': 'private raw',
                               'source_url': 'https://private.example/watch'}]
        source['trials'] = [{'shop_id': A, 'title': '试卖商品', 'analysis': {'margin': 1.2,
                              'raw_text': 'internal trial source', 'url': 'https://private.example/trial'},
                            'source': {'path': 'C:/private/data.json'}}]
        self.daily._summary(source)
        packet = self.planner.plan_workspace.call_args.args[3]
        dumped = json.dumps(packet, ensure_ascii=False)
        for forbidden in ('anchor_card', 'raw_text', 'image_url', 'source_url', 'https://', 'C:/private', 'private raw'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, dumped)
        self.assertIn('20', dumped)
        self.assertIn('真实商品', dumped)
        self.assertEqual(source['candidates'][0]['card']['raw_text'], 'private original card text')

    def test_candidate_is_bound_to_current_scope_and_exact_original_run(self):
        self.generate({'shop_ids': [A]})
        self.assertEqual(self.daily.candidate({'shop_id': A, 'observation_id': 100})['run_id'], 'run_a')
        self.daily.report['candidates'].append({'shop_id': B, 'observation_id': 200, 'run_id': 'run_b'})
        with self.assertRaises(ValueError):
            self.daily.candidate({'shop_id': B, 'observation_id': 200})
        self.daily.report['candidates'] = [{'shop_id': A, 'observation_id': 100, 'run_id': 'different_run'}]
        with self.assertRaises(ValueError):
            self.daily.candidate({'shop_id': A, 'observation_id': 100})

    def test_unknown_duplicate_and_boolean_candidate_are_rejected(self):
        self.generate()
        for args in ({'shop_id': A, 'observation_id': 999}, {'shop_id': A, 'observation_id': True},
                     {'shop_id': A, 'observation_id': 100, 'run_id': 'run_a'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.daily.candidate(args)
        self.daily.report['candidates'].append(deepcopy(self.daily.report['candidates'][0]))
        with self.assertRaises(ValueError):
            self.daily.candidate({'shop_id': A, 'observation_id': 100})

    def test_restart_reuses_saved_report_only_when_current_scope_matches(self):
        self.generate()
        restarted = DailyAgent(self.service, evidence_builder=self.builder, clock=lambda: self.clock_value)
        self.assertTrue(restarted.status(refresh=False)['report_current'])
        self.query._snapshot['sha256'] = 'e' * 64
        self.assertFalse(restarted.status(refresh=False)['report_current'])
        self.assertEqual(restarted.status(refresh=False)['report']['snapshot']['sha256'], 'f' * 64)

    def test_corrupt_oversized_and_wrong_type_profile_refuse_read_and_generation(self):
        self.daily.folder.mkdir(parents=True)
        path = self.daily.folder / 'profile.json'
        bad = ['not-json', 'x' * 32769,
               json.dumps({'version': True, 'revision': 0, 'enabled': False, 'category_id': '', 'shop_ids': []}),
               json.dumps({'version': 2, 'revision': 0, 'enabled': False, 'category_id': '', 'shop_ids': []}),
               json.dumps({'version': 1, 'revision': True, 'enabled': False, 'category_id': '', 'shop_ids': []}),
               json.dumps({'version': 1, 'revision': 0, 'enabled': True, 'category_id': ANIME, 'shop_ids': [A]})]
        for content in bad:
            path.write_text(content, encoding='utf-8')
            with self.subTest(content=content[:100]), self.assertRaises(ValueError):
                self.daily.profile()
            with patch('pdd_monitor.agent_daily.threading.Thread') as thread:
                self.assertEqual(self.daily.status()['status'], 'failed')
            thread.assert_not_called()
        self.builder.assert_not_called()

    def test_malformed_scope_proposal_is_rejected_before_corrupting_saved_profile(self):
        self.save_scope({'shop_ids': [A]})
        original = (self.daily.folder / 'profile.json').read_bytes()
        for updates in ({'version': 2}, {'version': True}, {'enabled': 1},
                        {'shop_ids': [A, A]}, {'category_id': ANIME, 'shop_ids': [A]}):
            proposal = self.daily.prepare_scope({'shop_ids': [A]})
            proposal['after'].update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.daily.apply_scope(proposal)
            self.assertEqual((self.daily.folder / 'profile.json').read_bytes(), original)
            self.assertEqual(self.daily.profile()['version'], 1)

    def test_linked_latest_cache_is_never_trusted(self):
        self.daily.folder.mkdir(parents=True)
        outside = self.project / 'foreign_cache.json'
        outside.write_text(json.dumps({'key': 'untrusted', 'report': {'summary': 'foreign private cached report'}}), encoding='utf-8')
        try:
            os.link(outside, self.daily.folder / 'latest.json')
        except OSError:
            self.skipTest('Filesystem does not support hard links')
        restarted = DailyAgent(self.service, evidence_builder=self.builder, clock=lambda: self.clock_value)
        self.assertIsNone(restarted.report)

    def test_linked_profile_is_rejected_before_scope_write(self):
        self.daily.folder.mkdir(parents=True)
        outside = self.project / 'foreign_profile.json'
        outside.write_text(json.dumps({'version': 1, 'revision': 0, 'enabled': False, 'category_id': '', 'shop_ids': []}), encoding='utf-8')
        try:
            os.link(outside, self.daily.folder / 'profile.json')
        except OSError:
            self.skipTest('Filesystem does not support hard links')
        with self.assertRaises(ValueError):
            self.daily.profile()


if __name__ == '__main__':
    unittest.main()
