"""Fresh product retries reuse exact public identity proof, never failed scans."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests import test_shop_onboarding as onboarding_fixtures
SHARE = onboarding_fixtures.SHARE
from pdd_monitor.collection_service import atomic
from pdd_monitor.collection_log import begin_attempt, finish_attempt, get_status
from pdd_monitor.competitor_registry import build_targets
from pdd_monitor.shop_management import ShopManagementBusy, set_shop_management


class CollectionRetryTests(unittest.TestCase):
    setUp = onboarding_fixtures.ShopOnboardingTests.setUp
    make_service = onboarding_fixtures.ShopOnboardingTests.make_service
    record_fixture_intake = onboarding_fixtures.ShopOnboardingTests.record_fixture_intake
    evidence = onboarding_fixtures.ShopOnboardingTests.evidence
    start = onboarding_fixtures.ShopOnboardingTests.start
    status = onboarding_fixtures.ShopOnboardingTests.status

    def runner(self, job):
        result = onboarding_fixtures.ShopOnboardingTests.runner(self, job)
        if job['kind'] == 'shop' and result.get('status') == 'manual_review':
            # A stopped synthetic capture must leave the same authoritative,
            # terminal journal evidence required of an actual stopped worker.
            journal = self.root / 'state/collection_attempts'
            begun = begin_attempt(journal, trigger_kind='manual',
                                  owner_label='SYNTHETIC retry fixture ' + job['id'], shop_id=job['shop_id'])
            self.assertTrue(begun['acquired'])
            finished = finish_attempt(journal, begun['attempt']['attempt_id'], begun['owner_token'],
                                      status='failed', reason=result['reason'])
            self.failed_journal_attempt = finished['attempt']
        return result

    def failed_collection(self):
        row = self.start()
        self.service.tick()
        self.service.onboard_collect({'id': row['id']})
        self.result_override = {'status': 'manual_review', 'reason': 'document_layout_changed',
                                'message': 'Synthetic layout stopped; no products stored'}
        self.service.tick()
        self.result_override = None
        return self.status(row)

    def test_retry_reuses_identity_only_and_preserves_failed_attempt_idempotently(self):
        old = self.failed_collection()
        self.assertTrue(old['can_retry_collection'])
        original = deepcopy(self.service.onboarding.rows[-1])
        original_job = deepcopy(self.service.state['jobs'][-1])
        original_journal = get_status(self.root / 'state/collection_attempts')['attempts'][0]
        self.assertEqual(original_journal['attempt_id'], self.failed_journal_attempt['attempt_id'])
        self.assertEqual(original_journal['status'], 'failed')
        self.assertEqual(original_journal['reason'], 'document_layout_changed')
        self.assertEqual(original_journal['shop_id'], old['shop_id'])
        proof = self.root / 'state/local_collection' / old['verification_job_id'] / 'browser_result.json'
        original_proof = proof.read_bytes()
        code, retry = self.service.onboard_collect({'id': old['id'], 'retry': True})
        self.assertEqual(code, 202)
        self.assertNotEqual(retry['id'], old['id'])
        self.assertNotEqual(retry['collection_job_id'], old['collection_job_id'])
        self.assertEqual(retry['retry_of'], old['id'])
        self.assertEqual(retry['target_id'], old['target_id'])
        self.assertEqual(retry['shop_id'], old['shop_id'])
        self.assertEqual(self.service.onboarding.rows[0], original)
        self.assertEqual(self.service.state['jobs'][1], original_job)
        self.assertEqual(proof.read_bytes(), original_proof)
        self.assertEqual([job['kind'] for job in self.service.state['jobs']], ['probe', 'shop', 'shop'])
        self.assertEqual(self.service.state['jobs'][-1]['entry_url'], SHARE)
        self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[1]['id'], retry['id'])
        self.assertEqual(len(self.service.state['jobs']), 3)
        journal = get_status(self.root / 'state/collection_attempts')
        self.assertIsNone(journal['active_lock'])
        self.assertEqual(journal['attempts'], [original_journal])
        self.service.tick()
        self.assertEqual(self.status(retry)['status'], 'complete')
        self.assertEqual([job['kind'] for job in self.calls], ['probe', 'shop', 'shop'])
        self.assertFalse(self.status(old)['can_retry_collection'])
        self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[1]['id'], retry['id'])
        self.assertEqual(len(self.service.state['jobs']), 3)
        self.assertEqual(get_status(self.root / 'state/collection_attempts')['attempts'], [original_journal])

    def test_no_retry_marker_never_starts_another_collection(self):
        old = self.failed_collection()
        code, returned = self.service.onboard_collect({'id': old['id']})
        self.assertEqual(code, 200)
        self.assertEqual(returned['id'], old['id'])
        self.assertEqual(len(self.service.state['jobs']), 2)
        for invalid in (False, 1, 'true', None):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.service.onboard_collect({'id': old['id'], 'retry': invalid})
        self.assertEqual(len(self.service.state['jobs']), 2)

    def test_live_worker_or_successful_collection_cannot_retry(self):
        row = self.start()
        self.service.tick()
        _, active = self.service.onboard_collect({'id': row['id']})
        self.assertFalse(active['can_retry_collection'])
        self.assertEqual(self.service.onboard_collect({'id': row['id'], 'retry': True})[0], 409)
        self.service.tick()
        self.assertFalse(self.status(row)['can_retry_collection'])
        self.assertEqual(self.service.onboard_collect({'id': row['id'], 'retry': True})[0], 409)
        self.assertEqual(len(self.service.state['jobs']), 2)

    def test_occupied_or_unknown_lease_blocks_permission_and_action(self):
        old = self.failed_collection()
        with patch('pdd_monitor.shop_management._default_active_check',
                   side_effect=ShopManagementBusy('Synthetic occupied lease')):
            self.assertFalse(self.status(old)['can_retry_collection'])
            self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[0], 409)
        self.assertEqual(len(self.service.state['jobs']), 2)

    def test_changed_identity_evidence_or_cross_shop_scope_is_rejected(self):
        old = self.failed_collection()
        parent = self.service.onboarding.rows[-1]
        parent['shop_id'] = 'shop_' + 'f' * 24
        self.assertFalse(self.status(old)['can_retry_collection'])
        self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[0], 409)
        parent['shop_id'] = old['shop_id']
        proof = self.root / 'state/local_collection' / old['verification_job_id'] / 'intake_evidence.json'
        atomic(proof, {'shopName': 'Synthetic altered identity'})
        self.assertFalse(self.status(old)['can_retry_collection'])
        self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[0], 409)
        self.assertEqual(len(self.service.state['jobs']), 2)

    def _assert_deleted_alias_blocks_retry(self, target_field):
        old = self.failed_collection()
        rows, _ = build_targets(self.root, [])
        alias = next(row for row in rows if row['target_id'] == old[target_field])
        before_rows = deepcopy(self.service.onboarding.rows)
        before_jobs = deepcopy(self.service.state['jobs'])
        receipt = set_shop_management(self.root, rows, {
            'operation': 'delete', 'management_key': alias['management_key'],
            'target_id': alias['target_id'], 'expected_revision': alias['management_revision']})
        self.assertTrue(receipt['is_deleted'])
        self.assertEqual(receipt['target_id'], old[target_field])
        self.assertFalse(self.status(old)['can_retry_collection'])
        self.assertTrue(self.status(old)['is_deleted'])
        code, returned = self.service.onboard_collect({'id': old['id'], 'retry': True})
        self.assertEqual(code, 409)
        self.assertTrue(returned['is_deleted'])
        self.assertFalse(returned['can_retry_collection'])
        self.assertEqual(self.service.onboarding.rows, before_rows)
        self.assertEqual(self.service.state['jobs'], before_jobs)
        self.assertEqual([job['kind'] for job in self.calls], ['probe', 'shop'])
        self.assertFalse((self.root / 'data').exists())

    def test_deleting_original_pending_share_alias_blocks_verified_collection_retry(self):
        self._assert_deleted_alias_blocks_retry('target_id')

    def test_deleting_resolved_stable_alias_blocks_original_share_collection_retry(self):
        self._assert_deleted_alias_blocks_retry('resolved_target_id')

    def test_missing_or_changed_archived_receipt_or_host_evidence_blocks_retry(self):
        old = self.failed_collection()
        parent = self.service.onboarding.rows[-1]
        archive = self.root / 'state/competitors/intakes'
        receipt_path = archive / (parent['intake_receipt_sha256'] + '.json')
        archived_receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        host_path = archive / archived_receipt['host_evidence']['file']
        before_rows = deepcopy(self.service.onboarding.rows)
        before_jobs = deepcopy(self.service.state['jobs'])
        for path, changed_field in ((receipt_path, 'observed_shop_name'), (host_path, 'shopName')):
            self.assertTrue(path.resolve().is_relative_to(self.root.resolve()))
            original = path.read_bytes()
            for missing in (True, False):
                with self.subTest(file=path.name, missing=missing):
                    try:
                        if missing:
                            path.unlink()
                        else:
                            changed = json.loads(original)
                            changed[changed_field] = 'SYNTHETIC altered archived identity'
                            atomic(path, changed)
                        self.assertFalse(self.status(old)['can_retry_collection'])
                        self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[0], 409)
                        self.assertEqual(self.service.onboarding.rows, before_rows)
                        self.assertEqual(self.service.state['jobs'], before_jobs)
                        self.assertEqual([job['kind'] for job in self.calls], ['probe', 'shop'])
                        self.assertFalse((self.root / 'data').exists())
                    finally:
                        path.write_bytes(original)
                    self.assertTrue(self.status(old)['can_retry_collection'])

    def test_restart_queues_only_the_same_consented_retry(self):
        old = self.failed_collection()
        with patch.object(self.service.onboarding, 'advance', return_value=None):
            code, retry = self.service.onboard_collect({'id': old['id'], 'retry': True})
        self.assertEqual(code, 202)
        self.assertNotIn('collection_job_id', retry)
        self.service = self.make_service()
        self.service.tick()
        self.assertEqual(self.service.onboard_status(target_id=old['target_id'])['id'], retry['id'])
        self.assertEqual([job['kind'] for job in self.service.state['jobs']], ['probe', 'shop', 'shop'])
        self.assertEqual(self.service.onboard_collect({'id': old['id'], 'retry': True})[1]['id'], retry['id'])
        self.assertEqual(len(self.service.state['jobs']), 3)

    def test_save_failure_does_not_create_retry_or_worker(self):
        old = self.failed_collection()
        with patch.object(self.service, '_save', side_effect=OSError('Synthetic storage failure')):
            with self.assertRaises(OSError):
                self.service.onboard_collect({'id': old['id'], 'retry': True})
        self.assertEqual(len(self.service.onboarding.rows), 1)
        self.assertEqual(len(self.service.state['jobs']), 2)


if __name__ == '__main__':
    unittest.main()
