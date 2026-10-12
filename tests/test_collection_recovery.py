"""Manual exception controls: synthetic projects, no real browser or business writes."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor import capture_control as control
from pdd_monitor import collection_log as journal
from pdd_monitor.collection_service import CollectionService
from pdd_monitor import collection_recovery as recovery
from pdd_monitor.project_maintenance import MaintenanceBusy
from pdd_monitor.store import initialize, shop_identity_evidence

URL = 'https://mobile.yangkeduo.com/mall_page.html?mall_id=901000001'
OTHER_URL = 'https://mobile.yangkeduo.com/mall_page.html?mall_id=901000002'
SHOP = shop_identity_evidence({'sourceUrl': URL})['shop_id']
OTHER = shop_identity_evidence({'sourceUrl': OTHER_URL})['shop_id']


class Service(CollectionService):
    def _shop(self, shop_id):
        if shop_id not in (SHOP, OTHER):
            raise ValueError('Unknown synthetic shop')
        return {'shop_name': 'SYNTHETIC ' + shop_id, 'source_url': URL if shop_id == SHOP else OTHER_URL}


class ManualRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pdd_manual_recovery_SYNTHETIC_')
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name).resolve()
        (self.project / 'AGENTS.md').write_text('SYNTHETIC TEST PROJECT', encoding='utf-8')
        initialize(self.project / 'data')
        self.service = Service(self.project, autostart=False, runner=lambda _: self.fail('No collection is authorized'))
        self.capture = control.begin(self.project, source_url=URL, shop_name='SYNTHETIC')
        self.session_path = Path(self.capture['session_directory']) / 'session.json'
        self.session_path.parent.mkdir(parents=True)
        self.session = {'attemptId': self.capture['attempt_id'], 'sessionId': 'SYNTHETIC',
            'phase': 'partial', 'importReady': False, 'operation': None,
            'owner': {'kind': 'node_process', 'pid': 12345}, 'progress': {'cards': 2, 'batches': 1},
            'snapshot': {'file': 'snapshot.json', 'sha256': 'a' * 64, 'status': 'partial', 'cardCount': 2}}
        self.write_session()
        (self.session_path.parent / 'snapshot.json').write_text('SYNTHETIC PRESERVED SOURCE', encoding='utf-8')
        self.original = {'id': 'collect_' + 'a' * 32, 'shop_id': SHOP, 'shop_name': 'SYNTHETIC',
            'kind': 'shop', 'browser_mode': 'local_chrome', 'status': 'failed',
            'reason': 'storefront_load_timeout', 'capture_job_id': self.capture['job_id']}
        self.denied = {'id': 'collect_' + 'b' * 32, 'shop_id': SHOP, 'shop_name': 'SYNTHETIC',
            'kind': 'shop', 'browser_mode': 'local_chrome', 'status': 'manual_review', 'reason': 'capture_lock_held'}
        self.service.state['jobs'] = [self.original, self.denied]
        self.service._save()

    def write_session(self):
        self.session_path.write_text(json.dumps(self.session), encoding='utf-8')

    def hashes(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.project / 'data').glob('*.sqlite3')}

    def request(self, method='recover_exception', **fields):
        payload = {'shop_id': SHOP, 'id': self.denied['id'], **fields}
        return getattr(self.service, method)(payload)

    def test_dead_exact_owner_is_abandoned_once_and_failed_source_is_preserved(self):
        before = self.hashes()
        source_before = {p.name: p.read_bytes() for p in self.session_path.parent.iterdir()}
        with patch.object(recovery, 'process_state', return_value='dead'):
            code, result = self.request()
            second_code, second = self.request()
        self.assertEqual((code, result['status']), (200, 'released'))
        self.assertEqual((second_code, second['status']), (200, 'released'))
        self.assertEqual(self.original['status'], 'failed')
        self.assertEqual(self.denied['reason'], 'capture_lock_held')
        self.assertEqual(control.status(self.project, self.capture['job_id'])['journal_status'], 'failed')
        self.assertIsNone(journal.get_status(self.project / 'state/collection_attempts')['active_lock'])
        self.assertTrue(self.service.status(SHOP)['latest_job']['capture_lock_released'])
        self.assertEqual(source_before, {p.name: p.read_bytes() for p in self.session_path.parent.iterdir()})
        self.assertEqual(before, self.hashes())
        self.assertNotIn('owner_token', json.dumps(result))

    def test_live_unknown_or_cua_owner_cannot_be_abandoned(self):
        for state in ('alive', 'unknown'):
            with self.subTest(state=state), patch.object(recovery, 'process_state', return_value=state), patch.object(control, 'abandon') as abandon:
                code, result = self.request()
                self.assertEqual((code, result['status']), (200, 'blocked'))
                abandon.assert_not_called()
        self.session['owner'] = {'kind': 'cua_host', 'pid': None}
        self.write_session()
        with patch.object(control, 'abandon') as abandon:
            self.assertEqual(self.request()[1]['status'], 'blocked')
            abandon.assert_not_called()
        self.session['owner'] = {'pid': 12345}
        self.write_session()
        with patch.object(recovery, 'process_state', return_value='dead'), patch.object(control, 'abandon') as abandon:
            self.assertEqual(self.request()[1]['manual_recovery']['reason_code'], 'browser_exit_unconfirmed')
            abandon.assert_not_called()
        self.assertEqual(control.status(self.project, self.capture['job_id'])['journal_status'], 'running')

    def test_missing_or_active_operation_evidence_cannot_be_abandoned(self):
        self.session['operation'] = {'kind': 'read'}
        self.write_session()
        with patch.object(recovery, 'process_state', return_value='dead'), patch.object(control, 'abandon') as abandon:
            self.assertEqual(self.request()[1]['manual_recovery']['reason_code'], 'capture_operation_unsettled')
            abandon.assert_not_called()
        self.session_path.unlink()
        with patch.object(control, 'abandon') as abandon:
            self.assertEqual(self.request()[1]['manual_recovery']['reason_code'], 'browser_exit_unconfirmed')
            abandon.assert_not_called()

    def test_malformed_nested_owner_or_snapshot_is_blocked_without_abandon(self):
        for field, value, reason in (('owner', 'unknown helper', 'browser_exit_unconfirmed'),
                                    ('owner', ['node_process'], 'browser_exit_unconfirmed'),
                                    ('snapshot', 'not a snapshot', 'capture_session_conflict')):
            with self.subTest(field=field, value=value):
                previous = self.session[field]
                self.session[field] = value
                self.write_session()
                with patch.object(recovery, 'process_state', return_value='dead'), patch.object(control, 'abandon') as abandon:
                    code, result = self.request()
                    self.assertEqual((code, result['status']), (200, 'blocked'))
                    self.assertEqual(result['manual_recovery']['reason_code'], reason)
                    abandon.assert_not_called()
                self.session[field] = previous
        self.assertEqual(control.status(self.project, self.capture['job_id'])['journal_status'], 'running')

    def test_another_store_is_only_linked_and_never_stopped(self):
        self.denied['shop_id'] = OTHER
        before = journal.get_status(self.project / 'state/collection_attempts')['active_lock']
        with patch.object(control, 'abandon') as abandon:
            code, result = self.request(shop_id=OTHER)
        self.assertEqual((code, result['status']), (200, 'blocked'))
        self.assertEqual(result['manual_recovery']['blocking_shop_id'], SHOP)
        self.assertEqual(before, journal.get_status(self.project / 'state/collection_attempts')['active_lock'])
        self.assertFalse(self.original.get('cancel_requested'))
        abandon.assert_not_called()

    def test_old_page_cannot_cancel_a_later_request(self):
        later = {**self.denied, 'id': 'collect_' + 'c' * 32, 'status': 'running'}
        self.service.state['jobs'].append(later)
        code, result = self.request()
        self.assertEqual((code, result['status']), (200, 'blocked'))
        self.assertEqual(result['manual_recovery']['reason_code'], 'recovery_request_stale')
        self.assertFalse(later.get('cancel_requested'))

    def test_running_exact_worker_requests_cancellation_but_does_not_claim_release(self):
        self.original['status'] = 'running'
        self.service.active = self.original['id']
        with patch.object(control, 'abandon') as abandon:
            code, result = self.request()
        self.assertEqual((code, result['status']), (200, 'pending'))
        self.assertTrue(self.original['cancel_requested'])
        self.assertTrue((self.service.directory / self.original['id'] / 'cancel.json').is_file())
        self.assertFalse(self.denied.get('capture_lock_released', False))
        abandon.assert_not_called()

    def test_maintenance_busy_does_not_touch_capture_lease(self):
        with (patch('pdd_monitor.project_maintenance.maintenance_lock', side_effect=MaintenanceBusy('SYNTHETIC')),
              patch.object(control, 'abandon') as abandon):
            code, result = self.request()
        self.assertEqual(result['manual_recovery']['reason_code'], 'maintenance_busy')
        abandon.assert_not_called()

    def test_existing_publication_source_cannot_be_abandoned(self):
        (self.project / 'sources' / ('release_' + 'a' * 24)).mkdir()
        with patch.object(recovery, 'process_state', return_value='dead'), patch.object(control, 'abandon') as abandon:
            code, result = self.request()
        self.assertEqual(result['manual_recovery']['reason_code'], 'publication_requires_recovery')
        abandon.assert_not_called()

    def test_complete_capture_exposes_only_verified_explicit_save_action(self):
        self.session.update(phase='complete', importReady=True)
        self.session['snapshot']['status'] = 'complete'
        self.write_session()
        with (patch.object(recovery, 'process_state', return_value='dead'),
             patch.object(recovery, 'publication_reference', return_value={'SYNTHETIC': True}) as reference,
             patch.object(control, 'abandon') as abandon):
            code, result = self.request()
        self.assertEqual((code, result['status']), (200, 'blocked'))
        self.assertEqual(result['manual_recovery']['resume_save'], {'available': True, 'shop_id': SHOP, 'job_id': self.denied['id']})
        reference.assert_called_once()
        abandon.assert_not_called()
        self.assertEqual(len(self.service.state['jobs']), 2)

    def test_unverified_complete_publication_preserves_lock(self):
        self.session.update(phase='complete', importReady=True)
        self.write_session()
        with (patch.object(recovery, 'process_state', return_value='dead'),
             patch.object(recovery, 'publication_reference', side_effect=recovery.RecoveryBlocked('release_preflight_failed', 'SYNTHETIC mismatch')),
             patch.object(control, 'abandon') as abandon):
            code, result = self.request()
        self.assertEqual(result['manual_recovery']['reason_code'], 'release_preflight_failed')
        self.assertNotIn('resume_save', result['manual_recovery'])
        abandon.assert_not_called()

    def test_save_click_queues_one_pinned_publication_task_and_never_starts_browser(self):
        self.session.update(phase='complete', importReady=True)
        self.write_session()
        reference = {'local_job_id': self.original['id'], 'shop_id': SHOP,
                     'capture_job_id': self.capture['job_id'], 'workspace': 'SYNTHETIC PRIVATE WORKSPACE',
                     'attempt_id': self.capture['attempt_id'], 'snapshot_sha256': 'a' * 64, 'prepared_sha256': 'b' * 64}
        with (patch.object(recovery, 'process_state', return_value='dead'),
              patch.object(recovery, 'publication_reference', return_value=reference)):
            code, first = self.request('resume_save')
            second_code, second = self.request('resume_save')
        self.assertEqual((code, first['status']), (202, 'pending'))
        self.assertEqual(first['job']['id'], second['job']['id'])
        self.assertEqual(first['job']['recovery_of'], self.denied['id'])
        self.assertEqual(first['job']['trigger'], 'publication_recovery')
        self.assertEqual(first['job']['capture_job_id'], self.capture['job_id'])
        self.assertNotIn('release_recovery', first['job'])
        self.assertNotIn('SYNTHETIC PRIVATE WORKSPACE', json.dumps(first))
        self.assertEqual(len(self.service.state['jobs']), 3)
        self.assertEqual(self.original['status'], 'failed')
        self.assertEqual(control.status(self.project, self.capture['job_id'])['journal_status'], 'running')

    def test_invalid_scope_or_client_filesystem_path_is_rejected(self):
        for extra in ({'shop_id': OTHER}, {'id': 'collect_bad'}, {'workspace': 'C:/secret'}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.request(**extra)

    def test_repeat_save_click_returns_true_terminal_child_without_resubmission(self):
        child = {'id': 'collect_' + 'c' * 32, 'shop_id': SHOP, 'shop_name': 'SYNTHETIC',
                 'kind': 'shop', 'browser_mode': 'local_chrome', 'trigger': 'publication_recovery',
                 'recovery_of': self.denied['id'], 'status': 'manual_review',
                 'receipt': {'new_run': {'cards': 2}},
                 'message': '原保存代码核对未通过；封存保留。'}
        self.service.state['jobs'].append(child)
        for status, expected in (('manual_review', 'blocked'), ('failed', 'blocked'), ('partial', 'blocked'),
                                 ('complete', 'released')):
            child.update(status=status, dashboard_built=status == 'complete', capture_lock_released=status == 'complete')
            with self.subTest(status=status), patch('pdd_monitor.collection_service.confirmed_shop_release', return_value=status == 'complete'):
                code, result = self.request('resume_save')
            self.assertEqual((code, result['status']), (200, expected))
            self.assertEqual(result['job']['id'], child['id'])
            self.assertEqual(result['manual_recovery']['job_id'], self.denied['id'])
            self.assertEqual(result['manual_recovery']['recovery_job_id'], child['id'])
            self.assertEqual(len(self.service.state['jobs']), 3)
        self.assertEqual(self.denied['reason'], 'capture_lock_held')
        self.assertEqual(self.original['status'], 'failed')

    def test_repeat_save_incomplete_dashboard_stays_blocked(self):
        child = {'id': 'collect_' + 'c' * 32, 'shop_id': SHOP, 'shop_name': 'SYNTHETIC',
                 'kind': 'shop', 'browser_mode': 'local_chrome', 'trigger': 'publication_recovery',
                 'recovery_of': self.denied['id'], 'status': 'complete', 'dashboard_built': False,
                 'receipt': {'new_run': {'cards': 2}},
                 'capture_lock_released': True, 'message': '商品已保存，数据舱尚未更新。'}
        self.service.state['jobs'].append(child)
        with patch('pdd_monitor.collection_service.confirmed_shop_release', return_value=True):
            code, result = self.request('resume_save')
        self.assertEqual((code, result['status']), (200, 'blocked'))
        self.assertEqual(result['message'], child['message'])
        self.assertEqual(result['job']['id'], child['id'])
        self.assertEqual(len(self.service.state['jobs']), 3)

    def test_process_state_does_not_invent_exit_for_invalid_pid(self):
        self.assertEqual(recovery.process_state(os.getpid()), 'alive')
        for pid in (None, True, 0, -1, 2 ** 40, '12'):
            self.assertEqual(recovery.process_state(pid), 'unknown')

    def test_workspace_path_cannot_escape_fixed_publisher_location(self):
        for value in ('relative/release', str(self.project / 'release'),
                      str(Path(self.project.anchor) / 'PDDLR/../secret/release')):
            with self.subTest(value=value), self.assertRaises((ValueError, OSError)):
                recovery._workspace(self.project, value)

    def test_save_request_metadata_never_runs_full_publisher_validation(self):
        self.session.update(phase='complete', importReady=True)
        self.write_session()
        workspace = self.project / 'SYNTHETIC WORKSPACE'
        workspace.mkdir()
        prepared = {'protocol': 'daily-release-v1', 'project': str(self.project), 'shop_id': SHOP,
                    'snapshot_sha256': 'a' * 64, 'snapshot_path': str(self.session_path.parent / 'snapshot.json'),
                    'run_id': 'run_' + 'a' * 24}
        (workspace / 'prepared.json').write_text(json.dumps(prepared), encoding='utf-8')
        with (patch.object(recovery, '_workspace', return_value=workspace),
              patch('scripts.release_daily.apply', side_effect=AssertionError('Full publisher validation must be asynchronous')),
              patch.object(control, '_connect_readonly', side_effect=AssertionError('HTTP must not scan business data'))):
            reference = recovery._reference(self.project, self.original, self.capture, self.session, workspace)
        self.assertEqual(reference['snapshot_sha256'], 'a' * 64)
        self.assertEqual(len(reference['prepared_sha256']), 64)
        (workspace / 'commit_intent.json').write_text(json.dumps({'job_id': 'capture_' + '0' * 32,
            'snapshot_sha256': 'a' * 64, 'run_id': prepared['run_id']}), encoding='utf-8')
        with patch.object(recovery, '_workspace', return_value=workspace), self.assertRaises(recovery.RecoveryBlocked):
            recovery._reference(self.project, self.original, self.capture, self.session, workspace)

    def test_linked_prepared_or_commit_intent_leaf_is_refused(self):
        workspace = self.project / 'SYNTHETIC WORKSPACE'
        workspace.mkdir()
        prepared = {'protocol': 'daily-release-v1', 'project': str(self.project), 'shop_id': SHOP,
                    'snapshot_sha256': 'a' * 64, 'snapshot_path': str(self.session_path.parent / 'snapshot.json'),
                    'run_id': 'run_' + 'a' * 24}
        self.session.update(phase='complete', importReady=True)
        for name, payload in (('prepared.json', prepared), ('commit_intent.json', {
                'job_id': self.capture['job_id'], 'snapshot_sha256': 'a' * 64, 'run_id': prepared['run_id']})):
            with self.subTest(name=name):
                target = workspace / name
                target.write_text(json.dumps(payload), encoding='utf-8')
                if name != 'prepared.json':
                    (workspace / 'prepared.json').write_text(json.dumps(prepared), encoding='utf-8')
                link = self.project / ('SYNTHETIC_LINK_' + name)
                os.link(target, link)
                with patch.object(recovery, '_workspace', return_value=workspace), self.assertRaises(recovery.RecoveryBlocked):
                    recovery._reference(self.project, self.original, self.capture, self.session, workspace)
                link.unlink()
                target.unlink()

    def test_oversized_or_duplicate_prepared_metadata_is_refused(self):
        path = self.project / 'SYNTHETIC prepared.json'
        path.write_bytes(b'{' + b' ' * 1024)
        with self.assertRaises(recovery.RecoveryBlocked):
            recovery._ordinary_metadata(path, 1024)
        path.write_text('{"shop_id":"A","shop_id":"B"}', encoding='utf-8')
        with self.assertRaises(ValueError):
            recovery._ordinary_metadata(path, 1024)

    def publication_worker(self, reference):
        self.session.update(phase='complete', importReady=True)
        self.write_session()
        new = {'id': 'collect_' + 'c' * 32, 'shop_id': SHOP, 'shop_name': 'SYNTHETIC',
               'kind': 'shop', 'browser_mode': 'local_chrome', 'trigger': 'publication_recovery',
               'original_job_id': self.original['id'], 'recovery_of': self.denied['id'], 'status': 'running',
               'capture_job_id': self.capture['job_id'], 'release_recovery': reference}
        self.service.state['jobs'].append(new)
        directory = self.service.directory / new['id']
        directory.mkdir()
        (directory / 'request.json').write_text(json.dumps({'kind': 'shop', 'publication_only': True,
            'shop_id': SHOP, 'original_request_id': self.original['id'], 'recovery_of': self.denied['id'],
            'capture': {'job_id': self.capture['job_id'], 'attempt_id': reference.get('attempt_id')},
            'snapshot_sha256': reference.get('snapshot_sha256'), 'prepared_sha256': reference.get('prepared_sha256')}), encoding='utf-8')
        self.service._save()
        return new

    def test_async_save_uses_exact_original_protocol_and_never_prepares_or_collects(self):
        reference = {'protocol': 'daily-release-v1', 'workspace': str(self.project / 'SYNTHETIC WORKSPACE')}
        new = self.publication_worker(reference)
        receipt = {'SYNTHETIC': 'publisher receipt'}
        with (patch.object(recovery, 'process_state', return_value='dead'),
              patch.object(recovery, 'publication_reference', return_value=reference),
              patch('scripts.release_daily.apply', return_value=receipt) as apply,
              patch('scripts.release_daily.prepare', side_effect=AssertionError('No replacement prepare')),
              patch('pdd_monitor.collection_worker.verify_image_release', return_value={'total': 2, 'saved': 2, 'missing': 0}),
              patch('subprocess.Popen', side_effect=AssertionError('No browser/collector launch'))):
            result = recovery.work(self.project, new['id'])
        apply.assert_called_once_with(Path(reference['workspace']), self.capture['job_id'], execute=True)
        self.assertEqual(result['status'], 'complete')
        self.assertFalse(result['website_collection_performed'])
        self.assertEqual(result['capture_job_id'], self.capture['job_id'])
        self.assertEqual(result['receipt'], receipt)
        self.assertEqual(self.original['status'], 'failed')

    def test_async_save_conflict_retains_capture_lease_and_explains_exact_cause_class(self):
        reference = {'protocol': 'daily-release-v1', 'workspace': str(self.project / 'SYNTHETIC WORKSPACE')}
        new = self.publication_worker(reference)
        before = journal.get_status(self.project / 'state/collection_attempts')['active_lock']
        for error, code in ((RuntimeError('Protected importer changed'), 'release_protected_state_changed'),
                            (RuntimeError('Business databases changed'), 'release_database_changed')):
            with self.subTest(code=code), patch.object(recovery, 'process_state', return_value='dead'), \
                 patch.object(recovery, 'publication_reference', return_value=reference), \
                 patch('scripts.release_daily.apply', side_effect=error):
                with self.assertRaises(recovery.RecoveryBlocked) as raised:
                    recovery.work(self.project, new['id'])
                self.assertEqual(raised.exception.code, code)
        self.assertEqual(before, journal.get_status(self.project / 'state/collection_attempts')['active_lock'])

    def test_async_save_rechecks_original_reference_before_any_apply(self):
        reference = {'protocol': 'daily-release-v1', 'workspace': str(self.project / 'SYNTHETIC WORKSPACE')}
        new = self.publication_worker(reference)
        with (patch.object(recovery, 'process_state', return_value='dead'),
              patch.object(recovery, 'publication_reference', return_value={**reference, 'prepared_sha256': 'changed'}),
              patch('scripts.release_daily.apply') as apply,
              self.assertRaises(ValueError)):
            recovery.work(self.project, new['id'])
        apply.assert_not_called()


if __name__ == '__main__':
    unittest.main()
