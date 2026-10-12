"""First-shop Agent operations through the real verified onboarding queue.

All storefront evidence and captures are synthetic in temporary projects.
"""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_operations import AgentOperations
from pdd_monitor.agent_service import AgentService
from pdd_monitor.collection_service import atomic
from pdd_monitor.shop_management import set_shop_management
from scripts.collection_skill import CollectionError
from tests import test_shop_onboarding as fixtures


class AgentFirstCollectionTests(unittest.TestCase):
    make_service = fixtures.ShopOnboardingTests.make_service
    record_fixture_intake = fixtures.ShopOnboardingTests.record_fixture_intake
    evidence = fixtures.ShopOnboardingTests.evidence
    runner = fixtures.ShopOnboardingTests.runner
    start = fixtures.ShopOnboardingTests.start
    status = fixtures.ShopOnboardingTests.status

    def setUp(self):
        fixtures.ShopOnboardingTests.setUp(self)
        self.onboard = self.start()
        self.service.tick()
        self.ready = self.status(self.onboard)
        self.assertEqual(self.ready['status'], 'ready')
        self.ops = AgentOperations(self.root, self.service, poll_seconds=.01)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.01)
        self.fail('Synthetic operation did not settle')

    def parsed(self):
        directory, shops = self.ops.catalog()
        return self.ops.parse('采集合成核验店', directory, shops)[2][0]

    def test_ready_identity_without_product_history_resolves_readonly(self):
        target = self.parsed()
        self.assertEqual(target, {'shop_id': self.ready['shop_id'], 'shop_name': '合成核验店'})
        self.assertEqual([job['kind'] for job in self.service.state['jobs']], ['probe'])
        self.assertFalse((self.root / 'data').exists())
        self.assertEqual(self.target_path.read_bytes(), self.original_target)

    def test_first_collection_uses_original_verified_action_and_exact_child(self):
        planner = Mock()
        agent = AgentService(self.root, planner, query_factory=Mock(side_effect=AssertionError('No snapshot')),
                             operations=self.ops)
        with patch.object(self.service, 'onboard_collect', wraps=self.service.onboard_collect) as action:
            code, accepted = agent.start({'shop_id': 'shop_' + 'f' * 24, 'message': '采集合成核验店'})
            self.assertEqual(code, 200)
            self.assertEqual(accepted['status'], 'awaiting_confirmation')
            self.assertEqual(len(self.service.state['jobs']), 1)
            code, accepted = agent.start({'operation_confirmation': accepted['confirmation_token']})
            self.assertEqual(code, 202)
            self.wait_for(lambda: len(self.service.state['jobs']) == 2)
            repeated = self.ops.start({'message': '采集合成核验店'})[1]
            self.assertEqual(repeated['status'], 'clarify')
            self.assertIn('已有采集', repeated['message'])
            self.assertEqual(len(self.service.state['jobs']), 2)
            self.service.tick()
            self.wait_for(lambda: self.ops.result(accepted['request_id'])[1]['status'] != 'running')
            result = self.ops.result(accepted['request_id'])[1]
            self.assertEqual(result['status'], 'completed', result)
            action.assert_called_once_with({'id': self.ready['id']})
        child = self.service.state['jobs'][1]
        self.assertEqual(child['entry_url'], fixtures.SHARE)
        self.assertEqual(child['shop_id'], self.ready['shop_id'])
        self.assertEqual(child['onboarding_id'], self.ready['id'])
        self.assertTrue(self.service.onboarding.rows[0]['collection_requested_at'])
        self.assertEqual(result['rows'][0]['job']['id'], child['id'])
        self.assertEqual([job['kind'] for job in self.calls], ['probe', 'shop'])
        planner.plan.assert_not_called()
        agent.query_factory.assert_not_called()

    def test_status_before_first_collection_never_submits(self):
        code, result = self.ops.start({'message': '查看合成核验店采集进度'})
        self.assertEqual(code, 200)
        self.assertIsNone(result['rows'][0]['job'])
        self.assertIn('尚未采集', result['rows'][0]['submission_message'])
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_guided_first_collection_waits_for_selection_and_confirmation(self):
        offer = self.ops.start({'message': '采集'})[1]
        self.assertEqual(offer['status'], 'awaiting_choice')
        choice = next(row for row in offer['choices'] if row['type'] == 'shop' and row['label'] == '合成核验店')
        preview = self.ops.start({'operation_choice': {'token': offer['dialogue_token'], 'option': choice['id']}})[1]
        self.assertEqual(preview['status'], 'awaiting_confirmation')
        self.assertEqual(len(self.service.state['jobs']), 1)
        with patch.object(self.service, 'onboard_collect', wraps=self.service.onboard_collect) as action:
            accepted = self.ops.start({'operation_context': preview['dialogue_token'], 'message': '好的'})[1]
            self.wait_for(lambda: len(self.service.state['jobs']) == 2)
            self.service.tick()
            self.wait_for(lambda: self.ops.result(accepted['request_id'])[1]['status'] != 'running')
            result = self.ops.result(accepted['request_id'])[1]
            self.assertEqual(result['status'], 'completed', result)
            action.assert_called_once_with({'id': self.ready['id']})
        self.assertEqual(result['rows'][0]['shop_id'], self.ready['shop_id'])
        self.assertEqual([job['kind'] for job in self.calls], ['probe', 'shop'])

    def test_existing_first_child_is_reused_not_replayed(self):
        target = self.parsed()
        first = self.ops.call('start', target, 'shop')
        repeated = self.ops.call('start', target, 'shop')
        self.assertEqual(first['job']['id'], repeated['job']['id'])
        self.assertEqual(len(self.service.state['jobs']), 2)

    def test_stop_and_progress_bind_exact_first_child(self):
        target = self.parsed()
        first = self.ops.call('start', target, 'shop')
        job_id = first['job']['id']
        self.assertEqual(self.ops.call('status', target, 'shop', job_id)['job']['id'], job_id)
        with self.assertRaises(CollectionError):
            self.ops.call('cancel', target, 'shop', 'collect_' + 'f' * 32)
        self.assertEqual(self.service.state['jobs'][1]['status'], 'queued')
        self.assertTrue(self.ops.call('cancel', target, 'shop', job_id)['cancellation_requested'])
        self.assertEqual(self.service.state['jobs'][1]['status'], 'cancelled')

    def test_unsuccessful_first_child_requires_separate_explicit_retry(self):
        target = self.parsed()
        first = self.ops.call('start', target, 'shop')
        self.result_override = {'status': 'manual_review', 'reason': 'document_layout_changed', 'message': 'Synthetic stop'}
        self.service.tick()
        repeated = self.ops.call('start', target, 'shop')
        self.assertEqual(repeated['job']['id'], first['job']['id'])
        self.assertEqual(repeated['job']['status'], 'manual_review')
        self.assertEqual(len(self.service.state['jobs']), 2)

    def test_sku_cannot_skip_first_product_capture(self):
        code, result = self.ops.start({'message': '批量补采合成核验店SKU'})
        self.wait_for(lambda: self.ops.result(result['request_id'])[1]['status'] != 'running')
        self.assertIn('先采集本店商品和主图', self.ops.result(result['request_id'])[1]['message'])
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_unknown_partial_and_current_names_still_do_not_start(self):
        for message in ('采集当前店铺', '采集合成', '采集合成核验店并删除全部记录'):
            self.assertEqual(self.ops.start({'message': message})[1]['status'], 'awaiting_choice' if message=='采集合成' else 'clarify')
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_pending_same_name_as_observed_shop_is_ambiguous(self):
        directory = self.service.shop_directory()
        directory['targets'].append({'shop_id': 'shop_' + 'f' * 24, 'display_name': '合成核验店',
                                     'run_count': 1, 'shop_category': 'unclassified'})
        with patch.object(self.service, 'shop_directory', return_value=directory):
            self.assertEqual(self.ops.start({'message': '采集合成核验店'})[1]['status'], 'awaiting_choice')
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_unverified_missing_or_conflicting_intake_is_excluded(self):
        original = self.service.shop_directory()
        for change in ({'verification_status': None}, {'identity_status': 'pending'},
                       {'stable_identifier': '7654321'}, {'identity_conflict': True},
                       {'onboarding': None}, {'observed_shop_name': '异店'},
                       {'onboarding': dict(self.ready, shop_id='shop_' + 'f' * 24)},
                       {'onboarding': dict(self.ready, child_scope_unconfirmed=True)}):
            directory = deepcopy(original)
            for row in directory['targets']:
                row.update(change)
            with self.subTest(change=change), patch.object(self.service, 'shop_directory', return_value=directory):
                self.assertEqual(self.ops.start({'message': '采集合成核验店'})[1]['status'], 'clarify')
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_deleted_alias_blocks_first_collection(self):
        target = self.parsed()
        directory = self.service.shop_directory()
        row = next(row for row in directory['targets'] if row['target_id'] == self.ready['target_id'])
        set_shop_management(self.root, directory['targets'], {'operation': 'delete', 'management_key': row['management_key'],
                            'target_id': row['target_id'], 'expected_revision': row['management_revision']})
        self.assertEqual(self.ops.start({'message': '采集合成核验店'})[1]['status'], 'clarify')
        with self.assertRaises(CollectionError):
            self.ops.call('start', target, 'shop')
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_original_action_rechecks_changed_proof_after_catalog(self):
        target = self.parsed()
        original_action = self.service.onboard_collect
        proof = self.root / 'state/local_collection' / self.ready['verification_job_id'] / 'browser_result.json'

        def changed(payload):
            value = json.loads(proof.read_text(encoding='utf-8'))
            value['intakeEvidence']['shopName'] = '异店'
            atomic(proof, value)
            return original_action(payload)

        with patch.object(self.service, 'onboard_collect', side_effect=changed):
            with self.assertRaisesRegex(CollectionError, '核验证据'):
                self.ops.call('start', target, 'shop')
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_foreign_acceptance_is_unknown_and_never_retried(self):
        target = self.parsed()
        with patch.object(self.service, 'onboard_collect', return_value=(202, {
                'id': self.ready['id'], 'shop_id': 'shop_' + 'f' * 24,
                'collection_job_id': 'collect_' + 'f' * 32,
                'job': {'id': 'collect_' + 'f' * 32, 'shop_id': 'shop_' + 'f' * 24, 'kind': 'shop'}})) as action:
            with self.assertRaisesRegex(CollectionError, '尚未确认'):
                self.ops.call('start', target, 'shop')
            action.assert_called_once()
        self.assertEqual(len(self.service.state['jobs']), 1)

    def test_category_preview_can_include_verified_first_shop_without_starting(self):
        directory = self.service.shop_directory()
        category = 'category_' + 'a' * 24
        directory['shop_categories'].append({'id': category, 'label': '二次元'})
        for row in directory['targets']:
            row['shop_category'] = category
        with patch.object(self.service, 'shop_directory', return_value=directory):
            _, plan = self.ops.start({'message': '采集二次元店铺'})
            self.assertEqual(plan['status'], 'awaiting_confirmation')
            self.assertEqual(plan['targets'], [self.parsed()])
        self.assertEqual(len(self.service.state['jobs']), 1)
