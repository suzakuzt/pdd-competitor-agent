"""Real sealed complete/defer journal pipeline in temporary synthetic projects."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor import capture_control as control, collection_recovery as recovery
from pdd_monitor import collection_worker as worker
from pdd_monitor.collection_service import CollectionService, atomic
from pdd_monitor.store import import_snapshot, shop_identity_evidence
from tests import test_capture_control as fixture

OTHER_URL = 'https://mobile.yangkeduo.com/mall_page.html?mall_id=902000009'
OTHER = shop_identity_evidence({'sourceUrl': OTHER_URL})['shop_id']


class ImageFailureRecoveryTests(unittest.TestCase):
    digest = fixture.CaptureReviewAcceptance.digest
    baseline = fixture.CaptureReviewAcceptance.baseline
    source_bytes = fixture.CaptureReviewAcceptance.source_bytes
    database_bytes = fixture.CaptureReviewAcceptance.database_bytes
    update_session = fixture.CaptureReviewAcceptance.update_session

    def setUp(self):
        fixture.CaptureReviewAcceptance.setUp(self)
        self.update_session(owner={'kind': 'node_process', 'pid': 12345},
            snapshot={'file': 'snapshot.json', 'sha256': self.digest(), 'status': 'complete', 'cardCount': 2})
        expected, url = self.shop, self.url
        class Service(CollectionService):
            def _shop(instance, shop_id):
                if shop_id not in (expected, OTHER):
                    raise ValueError('Wrong synthetic store')
                return {'shop_name': 'SYNTHETIC ONLY', 'source_url': url if shop_id == expected else OTHER_URL}
        self.service = Service(self.project, autostart=False,
            publisher=lambda _: self.fail('Exception review cannot publish a dashboard'))
        self.original = {'id': 'collect_'+'a'*32, 'kind': 'shop', 'shop_id': self.shop,
            'shop_name': 'SYNTHETIC ONLY', 'browser_mode': 'local_chrome', 'status': 'failed',
            'reason': 'local_worker_failed_requires_review', 'capture_job_id': self.job['job_id']}
        self.denied = {'id': 'collect_'+'b'*32, 'kind': 'shop', 'shop_id': self.shop,
            'shop_name': 'SYNTHETIC ONLY', 'browser_mode': 'local_chrome', 'status': 'manual_review',
            'reason': 'capture_lock_held'}
        self.service.state['jobs'] = [self.original, self.denied]
        self.service._save()
        self.result_path = self.service.directory / self.original['id'] / 'result.json'
        atomic(self.result_path, {'status': 'failed', 'reason': self.original['reason'],
            'capture_job_id': self.job['job_id'], 'error_type': 'EvidenceValidationError',
            'error_details': {'stage': 'image_validation'}})
        self.result_bytes = self.result_path.read_bytes()
        self.source_before, self.db_before = self.source_bytes(), self.database_bytes()
        self.dead = patch.object(recovery, 'process_state', return_value='dead')
        self.dead.start(); self.addCleanup(self.dead.stop)

    def request(self):
        return self.service.recover_exception({'shop_id': self.shop, 'id': self.denied['id']})

    def queue(self):
        code, result = self.request()
        self.assertEqual((code, result['status']), (202, 'pending'), result)
        self.assertNotIn('job', result)
        return self.service.state['jobs'][-1]

    def run_pipeline(self, mutate=None):
        child = self.queue()
        if mutate:
            mutate(child)
        calls = []
        def execute(args, **kwargs):
            self.assertEqual(args[args.index('-m')+1], 'pdd_monitor.collection_recovery')
            child_id = args[args.index('--job')+1]; calls.append(child_id)
            try:
                result = recovery.work(self.project, child_id)
            except Exception as error:
                result = {'status': 'manual_review', 'reason': getattr(error, 'code', 'capture_exception_review_unconfirmed')}
            atomic(self.service.directory / child_id / 'result.json', result)
            return SimpleNamespace(returncode=0)
        with patch('subprocess.run', side_effect=execute), patch('pdd_monitor.collection_service.verify_shop_release',
                side_effect=AssertionError('Unpublished review cannot claim imported products')):
            self.service.tick()
        self.assertEqual(calls, [child['id']])
        return child

    def assert_preserved(self):
        self.assertEqual(self.result_path.read_bytes(), self.result_bytes)
        self.assertEqual(self.source_bytes(), self.source_before)
        self.assertEqual(self.database_bytes(), self.db_before)
        self.assertEqual((self.original['status'], self.original['reason']), ('failed','local_worker_failed_requires_review'))

    def test_real_async_defer_denied_request_and_status_scope(self):
        child = self.run_pipeline()
        status = self.service.status(self.shop)
        self.assertEqual(status['shop_id'], self.shop)
        self.assertEqual(status['latest_job']['id'], self.denied['id'])
        self.assertEqual(status['recovery_job']['id'], child['id'])
        self.assertNotIn(child['id'], [row['id'] for row in status['jobs']])
        self.assertEqual(status['capture_lock'], {'status': 'free'})
        self.assertEqual(status['latest_job']['manual_recovery']['status'], 'released')
        self.assertTrue(self.original['capture_lock_released'])
        self.assertTrue(self.denied['capture_lock_released'])
        self.assertEqual(child['status'], 'manual_review')
        self.assertFalse(child['website_collection_performed'])
        self.assertNotIn('receipt', child)
        self.assertNotIn('dashboard_built', child)
        self.assertEqual(control.status(self.project, self.job['job_id'])['journal_status'], 'failed')
        self.assertTrue(recovery.confirmed_image_review(self.project, child['exception_review']))
        self.assert_preserved()

    def test_queue_lightweight_repeated_click_same_durable_child(self):
        with patch.object(control, 'check', side_effect=AssertionError('Full replay must not run in HTTP')):
            first = self.queue()
            code, repeated = self.request()
        self.assertEqual(code, 200)
        self.assertEqual(repeated['recovery_job']['id'], first['id'])
        self.assertEqual(len(self.service.state['jobs']), 3)
        self.assertIsNotNone(recovery.current_owner(self.project))
        self.assertEqual(self.service.status(self.shop)['latest_job']['id'], self.denied['id'])

    def test_running_child_repeat_remains_pending_when_maintenance_is_busy(self):
        from pdd_monitor.project_maintenance import MaintenanceBusy
        child=self.queue(); child['status']='running'; self.service._save()
        with patch('pdd_monitor.project_maintenance.maintenance_lock',side_effect=MaintenanceBusy('busy')):
            code,result=self.request()
        self.assertEqual((code,result['status']),(200,'pending'))
        self.assertEqual(result['recovery_job']['id'],child['id'])
        self.assertEqual(self.denied['manual_recovery']['status'],'pending')
        status=self.service.status(self.shop)
        self.assertEqual(status['capture_lock']['owner_job_id'],self.original['id'])
        self.assertNotIn(child['id'],[row['id'] for row in status['jobs']])
        self.assertEqual(status['latest_job']['id'],self.denied['id'])

    def test_first_missing_receipt_is_false_and_old_unconfirmed_child_not_requeued(self):
        ref = recovery.image_review_scope(self.project, self.original, self.job)
        self.assertFalse(recovery.confirmed_image_review(self.project, ref))
        child = self.queue(); child['status'] = 'interrupted'; self.service._save()
        self.assertEqual(self.request()[1]['status'], 'blocked')
        self.assertEqual(len(self.service.state['jobs']), 3)
        self.assertIsNotNone(recovery.current_owner(self.project))

    def test_pending_pinned_result_change_blocks(self):
        def mutate(_):
            atomic(self.result_path, {'status': 'failed','capture_job_id':self.job['job_id'],
                'error_details': {'stage':'image_validation'}, 'error_type':'ChangedEvidence'})
        child = self.run_pipeline(mutate)
        self.assertEqual(self.denied['manual_recovery']['status'], 'blocked')
        self.assertIsNotNone(recovery.current_owner(self.project))
        self.assertFalse(child.get('capture_lock_released', False))

    def test_pending_request_cross_reference_rejected_before_confirmation(self):
        child = self.queue(); reference = deepcopy(child['exception_review'])
        recovery.defer_image_review(self.project, self.original, self.job)
        child.update(status='running', original_job_id=self.denied['id'])
        self.service._save()
        with patch.object(recovery, 'confirmed_image_review', side_effect=AssertionError('Scope must be checked first')):
            with self.assertRaises(ValueError): recovery.work(self.project, child['id'])
        self.assertEqual(reference['local_job_id'], self.original['id'])

    def test_lost_result_read_only_confirms_normal_defer_receipt_once(self):
        child = self.queue()
        recovery.defer_image_review(self.project, self.original, self.job)
        child['status'] = 'running'; self.service._save()
        with patch.object(control, 'defer_review', side_effect=AssertionError('Do not blindly replay unknown mutation')):
            result = recovery.work(self.project, child['id'])
        self.assertTrue(result['capture_lock_released'])
        self.assertEqual(result['status'], 'manual_review')
        self.assert_preserved()

    def test_helper_live_unknown_kind_and_operation_keep_original_lease(self):
        for state in ('alive', 'unknown'):
            with self.subTest(state=state), patch.object(recovery,'process_state',return_value=state):
                self.assertEqual(self.request()[1]['status'],'blocked')
        self.update_session(owner={'pid':12345})
        self.assertEqual(self.request()[1]['status'],'blocked')
        self.update_session(owner={'kind':'node_process','pid':12345}, operation={'kind':'step'})
        self.assertEqual(self.request()[1]['status'],'blocked')
        self.assertIsNotNone(recovery.current_owner(self.project))

    def test_release_pointer_or_imported_source_never_deferred(self):
        pointer = self.result_path.parent / 'release_recovery.json'
        atomic(pointer, {'schema_version':1})
        self.assertEqual(self.request()[1]['status'], 'blocked')
        pointer.unlink()
        (self.project / 'sources' / ('release_'+self.digest()[:24])).mkdir()
        child = self.run_pipeline()
        self.assertEqual(self.denied['manual_recovery']['status'],'blocked')
        self.assertIsNotNone(recovery.current_owner(self.project))

    def test_prepared_metadata_prevents_queue(self):
        with patch.object(recovery, '_no_prepublication_metadata', side_effect=recovery.RecoveryBlocked(
                'publication_requires_recovery','Exact prepared receipt exists')):
            self.assertEqual(self.request()[1]['status'],'blocked')
        self.assertEqual(len(self.service.state['jobs']),2)

    def test_imported_snapshot_keeps_lease_even_with_complete_valid_source(self):
        import_snapshot(self.project/'data', self.snapshot)
        child=self.run_pipeline()
        self.assertEqual(self.denied['manual_recovery']['status'],'blocked')
        self.assertIsNotNone(recovery.current_owner(self.project))

    def test_global_owner_held_foreign_scope_identity_conflict_unknown_and_free(self):
        held=self.service.status(OTHER)
        self.assertEqual(held['shop_id'], OTHER)
        self.assertEqual(held['capture_lock'], {'status':'held','owner_shop_id':self.shop,
            'owner_shop_name':'SYNTHETIC ONLY','owner_job_id':self.original['id'],'owner_job_status':'failed'})
        self.assertEqual(held['jobs'], [])
        self.assertNotIn('owner_token', json.dumps(held))
        own = deepcopy(self.denied); own.update(id='collect_'+'c'*32,shop_id=OTHER,capture_lock_released=True)
        self.service.state['jobs'].append(own); self.service._save()
        code, blocked = self.service.recover_exception({'shop_id':OTHER,'id':own['id']})
        self.assertEqual(blocked['manual_recovery']['reason_code'],'another_shop_owns_capture')
        self.assertEqual(self.service.status(OTHER)['capture_lock']['status'],'held')
        self.assertTrue(self.service.status(OTHER)['latest_job']['capture_lock_released'])
        self.service.state['jobs'].append(deepcopy(self.original))
        self.assertEqual(self.service.status(OTHER)['capture_lock'], {'status':'unknown'})
        self.service.state['jobs'].pop()
        recovery.defer_image_review(self.project,self.original,self.job)
        self.assertEqual(self.service.status(OTHER)['capture_lock'], {'status':'free'})
        with patch.object(recovery,'current_owner',side_effect=OSError('Unreadable')):
            self.assertEqual(self.service.status(OTHER)['capture_lock'], {'status':'unknown'})

    def test_forged_complete_child_never_enters_publication_verifier(self):
        child=self.queue()
        atomic(self.service.directory/child['id']/'result.json', {'status':'complete','receipt':{'ok':True}})
        with patch('subprocess.run',return_value=SimpleNamespace(returncode=0)), patch(
                'pdd_monitor.collection_service.verify_shop_release',side_effect=AssertionError('Role violation')):
            result=self.service._execute(child)
        self.assertEqual(result['status'],'manual_review')
        self.assertFalse(result['capture_lock_released'])
        self.assertNotIn('receipt',result)

    def worker_image_error(self,error,*,live=False,after_publication=False):
        self.service.state['jobs']=[self.original]
        self.original['status']='running'; self.service._save()
        atomic(self.result_path.parent/'browser_result.json', {'status':'complete','images':{}})
        process=SimpleNamespace(returncode=0,poll=lambda:None if live else 0)
        images=patch.object(worker,'image_package',side_effect=error if not after_publication else None,
            return_value=(None,None,{'total':2,'saved':2,'missing':0}))
        with patch.object(control,'begin',return_value=self.job), patch.object(control,'_resolve_shop',return_value={
                'shop_name':'SYNTHETIC ONLY','source_url':self.url}), patch.object(worker,'browser_image_policy',return_value={}),\
                patch.object(worker,'_start_shop_browser',return_value=process),\
                patch.object(worker,'_close_shop_browser'), images,\
                patch.object(worker,'_release_shop_snapshot',side_effect=error) as publish,\
                patch.object(recovery,'process_state',return_value='alive' if live else 'dead'):
            result=worker.work(self.project,self.original['id'])
        if not after_publication: publish.assert_not_called()
        return result

    def test_automatic_worker_size_failure_defer_preserves_original_cause_and_source(self):
        class IsolatedPackagerSizeError(ValueError):
            code='image_manifest_size_requires_review'
            actual_bytes=4*1024*1024+500
            limit_bytes=4*1024*1024
            snapshot_card_count=2
        result=self.worker_image_error(IsolatedPackagerSizeError('Private body must not leak'))
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['reason'],'image_manifest_size_requires_review')
        self.assertEqual(result['error_type'],'IsolatedPackagerSizeError')
        self.assertEqual(result['error_details']['stage'],'image_validation')
        self.assertEqual(result['error_details']['image_manifest']['actual_bytes'],4*1024*1024+500)
        self.assertTrue(result['capture_lock_released'])
        self.assertEqual(recovery.current_owner(self.project),None)
        self.assertEqual(self.source_bytes(),self.source_before)
        self.assertEqual(self.database_bytes(),self.db_before)
        self.assertNotIn('Private body',json.dumps(result))

    def test_automatic_alive_helper_keeps_lease_and_reason(self):
        result=self.worker_image_error(ValueError('private details'),live=True)
        self.assertEqual(result['reason'],'local_worker_failed_requires_review')
        self.assertTrue(result['lock_release_requires_review'])
        self.assertNotIn('capture_lock_released',result)
        self.assertIsNotNone(recovery.current_owner(self.project))

    def test_failure_after_publication_called_never_uses_image_defer(self):
        with patch.object(control,'defer_review',side_effect=AssertionError('Cannot defer possible publication')):
            result=self.worker_image_error(ValueError('publish failed'),after_publication=True)
        self.assertTrue(result['lock_release_requires_review'])
        self.assertIsNotNone(recovery.current_owner(self.project))

    def test_forged_size_fields_do_not_change_public_failure_code(self):
        class ForgedSize(ValueError):
            code='image_manifest_size_requires_review'
            actual_bytes=True
            limit_bytes=4*1024*1024
            snapshot_card_count=2
        result=self.worker_image_error(ForgedSize('secret'))
        self.assertEqual(result['reason'],'local_worker_failed_requires_review')
        self.assertNotIn('image_manifest', result['error_details'])
