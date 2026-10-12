"""Publication-only recovery: temporary sources/stores; no browser requests."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor import capture_control as control
from pdd_monitor import collection_review as review
from pdd_monitor.collection_service import CollectionService, atomic
from pdd_monitor.store import import_snapshot
from tests import test_capture_control as fixture


class CountReviewRecoveryTests(unittest.TestCase):
    setUp = fixture.CaptureReviewAcceptance.setUp
    baseline = fixture.CaptureReviewAcceptance.baseline
    digest = fixture.CaptureReviewAcceptance.digest
    defer = fixture.CaptureReviewAcceptance.defer
    source_bytes = fixture.CaptureReviewAcceptance.source_bytes
    database_bytes = fixture.CaptureReviewAcceptance.database_bytes
    update_session = fixture.CaptureReviewAcceptance.update_session

    def binding(self):
        gate = control.check(self.project, self.snapshot, self.shop, _use_review=False)
        return control._review_binding(self.job, self.digest(), gate)

    def begin_recovery(self, **changes):
        binding = self.binding(); binding.update(changes)
        return control.begin_review_publication(self.project, self.job['job_id'],
                                               binding=binding, review_note='SYNTHETIC explicit count confirmation')

    def parent(self):
        parent = {'id': 'collect_' + '1' * 32, 'shop_id': self.shop, 'kind': 'shop',
                  'status': 'manual_review', 'reason': 'capture_gate_requires_review',
                  'capture_lock_released': True, 'capture_job_id': self.job['job_id'],
                  'browser_mode': 'local_chrome', 'trigger': 'manual'}
        directory = self.project / 'state/local_collection' / parent['id']
        atomic(directory / 'request.json', {'kind': 'shop', 'capture': {'job_id': self.job['job_id']}})
        atomic(directory / 'browser_result.json', {'status': 'complete', 'images': {}})
        return parent

    def confirmation(self, parent):
        value = review.detail(self.project, parent)
        return {**{k: value[k] for k in ('shop_id','job_id','snapshot_sha256','reference_run_id',
                                        'current_count','reference_count')},
                'confirm': True, 'review_note': 'SYNTHETIC user reviewed count clues; retain old records'}

    def service(self, parent):
        atomic(self.project / 'state/local_collection/settings.json',
               {'version': 1, 'jobs': [parent], 'schedules': {}, 'entries': {}})
        return CollectionService(self.project, autostart=False)

    def test_deferred_review_detail_is_readonly_and_shows_exact_count_clues(self):
        self.defer(); parent = self.parent(); before, db = self.source_bytes(), self.database_bytes()
        value = review.detail(self.project, parent)
        self.assertTrue(value['technical_integrity_passed']); self.assertTrue(value['can_continue'])
        self.assertEqual((3, 4), (value['current_count'], value['reference_count']))
        self.assertEqual(value['reference_count'] - value['current_count'],
                         value['missing_count'] - value['added_count'])
        self.assertFalse(value['accepted_into_history']); self.assertFalse(value['dashboard_built'])
        self.assertEqual(before, self.source_bytes()); self.assertEqual(db, self.database_bytes())
        self.assertNotIn('owner_token', json.dumps(value))

    def test_new_publication_lease_preserves_original_failed_attempt_and_source(self):
        self.defer(); old = deepcopy(control._attempt(self.project, self.job['attempt_id']))
        before, db = self.source_bytes(), self.database_bytes()
        state = self.begin_recovery()
        self.assertEqual('failed', state['original_journal_status']); self.assertEqual('running', state['journal_status'])
        self.assertNotEqual(self.job['attempt_id'], state['publication_recovery']['recovery_attempt_id'])
        self.assertFalse(state['accepted_into_history']); self.assertNotIn('owner_token', json.dumps(state))
        self.assertEqual(old, control._attempt(self.project, self.job['attempt_id']))
        self.assertEqual(before, self.source_bytes()); self.assertEqual(db, self.database_bytes())
        self.assertTrue(control.check(self.project, self.snapshot, self.shop)['ready_for_rehearsal'])
        self.assertEqual(state, self.begin_recovery())

    def test_finish_uses_exact_original_window_without_changing_original_attempt(self):
        self.defer(); before = deepcopy(control._attempt(self.project, self.job['attempt_id']))
        self.begin_recovery(); imported = import_snapshot(self.project / 'data', self.snapshot)
        result = control.finish(self.project, self.job['job_id'], imported['run_id'])
        self.assertEqual('complete', result['journal_status']); self.assertTrue(result['accepted_into_history'])
        self.assertEqual('failed', result['original_journal_status'])
        self.assertEqual(before, control._attempt(self.project, self.job['attempt_id']))
        self.baseline(5, '2026-10-05T02:00:00Z')
        self.assertEqual(result['run_id'], control.finish(self.project, self.job['job_id'], imported['run_id'])['run_id'])

    def test_approval_cannot_bind_another_shop_snapshot_or_reference(self):
        self.defer()
        for changes in ({'shop_id': 'shop_' + 'f' * 24}, {'snapshot_sha256': '0' * 64},
                        {'reference_run_id': 'run_' + '0' * 24}, {'captured_card_count': 99}):
            with self.assertRaises(ValueError): self.begin_recovery(**changes)
        self.assertFalse((control._job_dir(self.project, self.job['job_id']) / 'publication_recovery.json').exists())

    def test_reference_change_to_equal_or_lower_count_cannot_erase_review_gate(self):
        for count in (3, 2):
            with self.subTest(count=count):
                if count == 2:
                    self.tmp.cleanup(); self.setUp()
                self.defer(); self.begin_recovery()
                self.baseline(count, '2026-10-05T02:00:00Z')
                with self.assertRaises(ValueError): control.check(self.project, self.snapshot, self.shop)

    def test_changed_source_or_batch_and_live_operation_cannot_resume(self):
        self.defer()
        old = self.source_bytes()
        self.update_session(operation={'kind': 'late_browser_read'})
        with self.assertRaises(ValueError): self.begin_recovery()
        self.session_path.write_bytes(old['session.json'])
        path = self.path / 'batches/batch_0002.json'
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaises(ValueError): self.begin_recovery()

    def test_possible_old_publication_cannot_create_new_authority(self):
        self.defer()
        (self.project / 'sources' / ('release_' + self.digest()[:24])).mkdir()
        with self.assertRaises(ValueError): self.begin_recovery()
        self.assertEqual('failed', control._attempt(self.project, self.job['attempt_id'])['status'])

    def test_new_browser_attempt_is_not_created_by_service_confirmation(self):
        self.defer(); parent = self.parent(); service = self.service(parent)
        payload = self.confirmation(parent); before = self.source_bytes()
        with patch.object(control, 'begin', side_effect=AssertionError('No browser attempt')):
            status, result = service.continue_review(payload)
            self.assertEqual(202, status)
            second, duplicate = service.continue_review(payload)
        self.assertEqual(200, second); self.assertEqual(result['job']['id'], duplicate['job']['id'])
        self.assertEqual('coverage_review_recovery', result['job']['trigger'])
        self.assertEqual(parent['id'], result['job']['recovery_of'])
        self.assertTrue(result['job']['publication_only']); self.assertEqual(before, self.source_bytes())
        self.assertEqual('manual_review', service.state['jobs'][0]['status'])

    def test_post_rejects_implicit_or_stale_or_cross_shop_confirmation(self):
        self.defer(); parent = self.parent(); service = self.service(parent)
        original = self.confirmation(parent)
        for changes in ({'confirm': False}, {'current_count': True}, {'snapshot_sha256': 'f' * 64},
                        {'reference_count': 5}, {'review_note': ''}, {'job_id': 'collect_' + '2' * 32}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                service.continue_review({**original, **changes})
        self.assertEqual(1, len(service.state['jobs']))
        self.assertIsNone(control._publication_recovery(self.project, self.job))

    def test_get_cannot_show_other_shop_and_invalid_source_is_unavailable(self):
        self.defer(); parent = self.parent(); service = self.service(parent)
        with self.assertRaises(ValueError): service.review(self.shop, 'collect_' + '9' * 32)
        self.snapshot.write_bytes(self.snapshot.read_bytes() + b' ')
        result = service.review(self.shop, parent['id'])
        self.assertFalse(result['review']['available']); self.assertFalse(result['review']['can_continue'])
        self.assertEqual(parent['id'], result['review']['job_id'])

    def test_foreign_reference_tamper_never_returns_other_shop_cards(self):
        self.defer(); parent = self.parent(); service = self.service(parent)
        path = self.project / 'foreign_shop.json'
        path.write_text(json.dumps({'shopName':'SYNTHETIC FOREIGN PRIVATE LABEL',
            'sourceUrl':self.url.replace('0001','0002'),'sort':'上新',
            'observedFrom':'2026-10-05T00:00:00Z','observedTo':'2026-10-05T00:00:00Z',
            'status':'complete','endBoundaryObserved':True,
            'rows':[{'viewOrder':1,'title':'SYNTHETIC FOREIGN CARD','salesRaw':None,'imageUrl':None}]}),encoding='utf-8')
        foreign = import_snapshot(self.project/'data',path)
        receipt_path = control._job_dir(self.project,self.job['job_id'])/'review_deferred.json'
        receipt = control._read(receipt_path); receipt['gate']['reference_run_id'] = foreign['run_id']
        receipt_path.write_text(json.dumps(receipt),encoding='utf-8')
        value = service.review(self.shop,parent['id'])
        self.assertFalse(value['review']['available']); self.assertNotIn('FOREIGN',json.dumps(value))

    def requested_work(self):
        self.defer(); parent = self.parent(); service = self.service(parent)
        _, requested = service.continue_review(self.confirmation(parent))
        temp = tempfile.TemporaryDirectory(prefix='pdd_review_workspace_SYNTHETIC_')
        self.addCleanup(temp.cleanup)
        return service, requested['job'], Path(temp.name) / 'workspace'

    def test_other_active_lease_disables_review_without_stealing_it(self):
        self.defer(); parent = self.parent()
        other = control.begin(self.project, source_url=self.url.replace('0001','0002'), shop_name='SYNTHETIC OTHER')
        value = review.detail(self.project, parent)
        self.assertFalse(value['can_continue']); self.assertEqual('capture_lock_held', value['blocking_reason'])
        self.assertEqual(other['attempt_id'], control.journal.get_status(self.project / 'state/collection_attempts')['active_lock']['attempt_id'])

    def test_cancel_before_authority_preserves_capture_and_never_calls_images_or_release(self):
        _, job, workspace = self.requested_work(); before, db = self.source_bytes(), self.database_bytes()
        atomic(self.project / 'state/local_collection' / job['id'] / 'cancel.json', {'requested_at': 'SYNTHETIC'})
        with patch('pdd_monitor.collection_worker.image_package', side_effect=AssertionError('No images')):
            result = review.work(self.project, job['id'], workspace=workspace)
        self.assertEqual('cancelled', result['status']); self.assertEqual(before, self.source_bytes())
        self.assertEqual(db, self.database_bytes()); self.assertIsNone(control._publication_recovery(self.project, self.job))

    def test_missing_images_cannot_approve_or_save_from_count_confirmation(self):
        _, job, workspace = self.requested_work(); before = self.database_bytes()
        with patch('pdd_monitor.collection_worker.image_package', return_value=(None,None,{'total':3,'saved':2,'missing':1})), \
                patch.object(control, 'begin_review_publication', side_effect=AssertionError('No approval')):
            result = review.work(self.project, job['id'], workspace=workspace)
        self.assertEqual('review_images_missing', result['reason']); self.assertFalse(result['dashboard_built'])
        self.assertEqual(before, self.database_bytes()); self.assertIsNone(control._publication_recovery(self.project, self.job))

    def test_cancel_after_prepare_only_finishes_new_uncommitted_authority(self):
        from scripts import release_daily
        _, job, workspace = self.requested_work(); original = deepcopy(control._attempt(self.project,self.job['attempt_id']))
        atomic(self.project / 'state/backup_policy.json', {'schema':'pdd-backup-policy-v2','mode':'daily',
               'time':'23:00','timezone':'Asia/Shanghai','destination':str(workspace.parent/'backup'),
               'activated_at':'2026-10-08T00:00:00Z'})
        def prepared(*args, **kwargs):
            atomic(self.project/'state/local_collection'/job['id']/'cancel.json', {'requested_at':'SYNTHETIC'})
        with patch('pdd_monitor.collection_worker.image_package', return_value=(None,None,{'total':3,'saved':3,'missing':0})), \
                patch.object(release_daily,'prepare',side_effect=prepared), \
                patch.object(release_daily,'apply',side_effect=AssertionError('No commit')):
            result = review.work(self.project,job['id'],workspace=workspace)
        self.assertEqual('cancelled', result['status'])
        claim, authority = control._publication_recovery(self.project,self.job)
        self.assertEqual('failed', authority['status']); self.assertIsNone(control.journal.get_status(self.project/'state/collection_attempts')['active_lock'])
        self.assertEqual(original, control._attempt(self.project,self.job['attempt_id']))

    def test_service_restart_marks_publication_running_interrupted_even_iab_mode(self):
        service, job, _ = self.requested_work()
        current = service.state['jobs'][-1]; current.update(status='running',browser_mode='codex_iab')
        service._save()
        restarted = CollectionService(self.project,autostart=False)
        self.assertEqual('interrupted', restarted.state['jobs'][-1]['status'])
        self.assertEqual('manual_review', restarted.state['jobs'][0]['status'])

    def test_ui_progress_reads_iab_publication_only_stage(self):
        service, job, _ = self.requested_work()
        current = service.state['jobs'][-1]; current.update(status='running',browser_mode='codex_iab')
        atomic(self.project / 'state/local_collection/browser_policy.json',{'mode':'codex_iab'})
        atomic(self.project / 'state/local_collection' / job['id'] / 'progress.json',
               {'stage':'release_preparation','phase':'SYNTHETIC','release_protocol':'daily-release-v1'})
        value = service.status(self.shop)['latest_job']
        self.assertEqual('release_preparation',value['progress']['stage'])
        self.assertEqual('daily-release-v1',value['progress']['release_protocol'])

    def dynamic_capture(self, count):
        from tests.test_capture_integrity import batch, card, snapshot
        value = batch(1)
        value['cards'] = [card(index,100+index*200,0) for index in range(count)]
        boundary_top = 100 + count*200
        value.update(columnSlotCounts=[count],loadedCardCount=count,added=count,seen=count,
                     pending=0,complete=True,endBoundaryObserved=True,
                     viewportHeight=boundary_top+500,scrollHeight=boundary_top+1500,
                     readCoverageBottom=100+(count-1)*200+150,
                     boundaries=[{'top':boundary_top,'bottom':boundary_top+50,'documentTop':boundary_top,
                                  'visible':True,'rendered':True}])
        value['slotManifest'] = [{k: deepcopy(item[k]) for k in ('slot','domColumn','domRow','position','pendingReasons')}
                                 | {'state':'ready'} for item in value['cards']]
        doc = snapshot([value]); doc['collectionEvidence']['attemptId'] = self.job['attempt_id']
        self.snapshot.write_text(json.dumps(doc),encoding='utf-8')
        (self.path/'batches/batch_0001.json').write_text(json.dumps(value),encoding='utf-8')
        (self.path/'batches/batch_0002.json').unlink()
        self.update_session(snapshot={'file':'snapshot.json','sha256':self.digest(),'status':'complete'})

    def test_complete_552_to_551_is_dynamic_catalogue_and_not_manual_review(self):
        self.baseline(552,'2026-10-05T00:30:00Z'); self.dynamic_capture(551)
        value = control.check(self.project,self.snapshot,self.shop)
        self.assertTrue(value['valid'],value); self.assertEqual('complete',value['verified_status'])
        self.assertTrue(value['ready_for_rehearsal']); self.assertFalse(value['coverage_drop_requires_review'])
        self.assertEqual((552,551),(value['reference_card_count'],value['captured_card_count']))
        self.assertEqual('latest_verified_capture',value['count_policy'])
        self.assertFalse((control._job_dir(self.project,self.job['job_id'])/'coverage_review.json').exists())

    def test_complete_new_products_increase_pass_without_approval(self):
        self.baseline(2,'2026-10-05T00:30:00Z')
        value = control.check(self.project,self.snapshot,self.shop)
        self.assertEqual((2,3),(value['reference_card_count'],value['captured_card_count']))
        self.assertTrue(value['ready_for_rehearsal']); self.assertFalse(value['coverage_drop_requires_review'])

    def test_count_policy_does_not_allow_missing_end_or_batches_or_wrong_shop(self):
        before = self.source_bytes()
        batch_path = self.path/'batches/batch_0002.json'
        value = control._read(batch_path); value['endBoundaryObserved'] = False
        batch_path.write_text(json.dumps(value),encoding='utf-8')
        gate = control.check(self.project,self.snapshot,self.shop)
        self.assertFalse(gate['valid']); self.assertFalse(gate['ready_for_rehearsal'])
        batch_path.write_bytes(before['batches/batch_0002.json']); batch_path.unlink()
        gate = control.check(self.project,self.snapshot,self.shop)
        self.assertFalse(gate['valid']); self.assertFalse(gate['ready_for_rehearsal'])
        batch_path.write_bytes(before['batches/batch_0002.json'])
        gate = control.check(self.project,self.snapshot,'shop_'+'a'*24)
        self.assertFalse(gate['valid']); self.assertFalse(gate['ready_for_rehearsal'])


class DailyRecoveryIntegration(unittest.TestCase):
    """Real subprocess import/finish/service verification in an independent copy."""
    def test_explicit_confirmation_saves_all_images_then_publishes_once_and_preserves_failure(self):
        from tests import test_release_snapshot as release_fixture
        release_fixture.ReleaseTests.setUp(self)
        # Worker code is copied; no subprocess imports mutable production data.
        source = Path(__file__).resolve().parents[1]
        for script in (source / 'scripts').glob('*.py'):
            shutil.copyfile(script, self.project / 'scripts' / script.name)
        baseline = {'shopName': self.job['shop_name'], 'sourceUrl': self.job['source_url'], 'sort': '上新',
                    'observedFrom': '2026-10-04T02:00:00Z', 'observedTo': '2026-10-04T02:00:00Z',
                    'status': 'complete', 'endBoundaryObserved': True,
                    'rows': [{'viewOrder': i + 1, 'title': f'SYNTHETIC BASELINE {i}', 'salesRaw': None,
                              'imageUrl': None} for i in range(3)]}
        baseline_path = self.root / 'baseline.json'; release_fixture.write(baseline_path, baseline)
        import_snapshot(self.project / 'data', baseline_path)
        control.defer_review(self.project, self.job['job_id'], 'SYNTHETIC complete capture awaits count review')
        original_attempt = deepcopy(control._attempt(self.project, self.job['attempt_id']))
        original_source = {p.relative_to(self.capture).as_posix(): p.read_bytes() for p in self.capture.rglob('*') if p.is_file()}
        parent = {'id': 'collect_' + '3' * 32, 'shop_id': self.job['shop_id'], 'kind': 'shop',
                  'status': 'manual_review', 'reason': 'capture_gate_requires_review', 'capture_lock_released': True,
                  'capture_job_id': self.job['job_id'], 'browser_mode': 'local_chrome', 'trigger': 'manual'}
        directory = self.project / 'state/local_collection' / parent['id']
        release_fixture.write(directory / 'request.json', {'kind': 'shop', 'capture': {'job_id': self.job['job_id']}})
        rows = control._read(self.snapshot)['rows']
        loaded = {row['imageUrl']: {'base64': base64.b64encode(release_fixture.PNG).decode(), 'mime': 'image/png'} for row in rows}
        release_fixture.write(directory / 'browser_result.json', {'status': 'complete', 'images': loaded})
        release_fixture.write(self.project / 'state/local_collection/settings.json', {'version': 1, 'jobs': [parent], 'schedules': {}, 'entries': {}})
        release_fixture.write(self.project / 'state/backup_policy.json', {'schema': 'pdd-backup-policy-v2', 'mode': 'daily',
                             'time': '23:00', 'timezone': 'Asia/Shanghai', 'destination': str(self.root / 'backup'),
                             'activated_at': '2026-10-08T00:00:00Z'})
        published = []
        service = CollectionService(self.project, autostart=False, publisher=lambda project: published.append(project))
        value = service.review(parent['shop_id'], parent['id'])['review']
        payload = {**{k: value[k] for k in ('shop_id','job_id','snapshot_sha256','reference_run_id','current_count','reference_count')},
                   'confirm': True, 'review_note': 'SYNTHETIC reviewed exact reduced count; old records retained'}
        status, requested = service.continue_review(payload)
        self.assertEqual(202, status)
        original_run = subprocess.run
        def isolated_worker(command, **kwargs):
            if '-m' in command and command[command.index('-m') + 1] == 'pdd_monitor.collection_review':
                code = ('import sys;from pathlib import Path;'
                        'from pdd_monitor.collection_review import main;'
                        'raise SystemExit(main(["--project",sys.argv[1],"--job",sys.argv[2]],workspace=Path(sys.argv[3])))')
                command = [sys.executable, '-B', '-X', 'utf8', '-c', code, str(self.project),
                           requested['job']['id'], str(self.root / 'publication_workspace')]
            return original_run(command, **kwargs)
        with patch('pdd_monitor.collection_service.subprocess.run', side_effect=isolated_worker):
            service.tick(background=False)
        result = next(item for item in service.state['jobs'] if item['id'] == requested['job']['id'])
        self.assertEqual('complete', result['status'], result)
        self.assertTrue(result['dashboard_built']); self.assertEqual([self.project], published)
        self.assertEqual({'total': 2, 'saved': 2, 'missing': 0}, {k: result['image_summary'][k] for k in ('total','saved','missing')})
        self.assertEqual('failed', result['receipt']['journal']['original_journal_status'])
        self.assertEqual(original_attempt, control._attempt(self.project, self.job['attempt_id']))
        self.assertEqual(original_source, {p.relative_to(self.capture).as_posix(): p.read_bytes() for p in self.capture.rglob('*') if p.is_file()})
        self.assertFalse(result['website_collection_performed'])
        self.assertEqual(200, service.continue_review(payload)[0])
        self.assertEqual(2, len(service.state['jobs']))
        self.assertEqual([self.project], published)

    make_capture = lambda self, partial=False: __import__('tests.test_release_snapshot', fromlist=['ReleaseTests']).ReleaseTests.make_capture(self, partial)


if __name__ == '__main__':
    unittest.main()
