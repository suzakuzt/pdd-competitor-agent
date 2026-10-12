"""Failure causes must not break status reads or retain a stopped collector's lease."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor import capture_control, collection_log, store
from pdd_monitor.collection_service import CollectionService, normalize_capture_failure_reason
from pdd_monitor.collection_worker import work


URL = 'https://mobile.yangkeduo.com/mall_page.html?mall_id=9000000001'
SHOP = store.shop_identity_evidence({'sourceUrl': URL})['shop_id']


class SyntheticService(CollectionService):
    def _shop(self, shop_id):
        if shop_id != SHOP:
            raise ValueError('Unknown synthetic shop')
        return {'shop_name': 'SYNTHETIC_ONLY', 'source_url': URL}


class CaptureFailureReasonTests(unittest.TestCase):
    def test_normalizer_bounds_codes_and_sanitizes_public_message_independently(self):
        self.assertEqual(normalize_capture_failure_reason('document_layout_changed'),
                         {'code': 'document_layout_changed'})
        value = {'code': 'document_layout_changed', 'message': '需人工复核',
                 'private_debug': 'DO_NOT_EXPOSE'}
        self.assertEqual(normalize_capture_failure_reason(value),
                         {'code': 'document_layout_changed', 'message': '需人工复核'})
        self.assertNotIn('DO_NOT_EXPOSE', json.dumps(normalize_capture_failure_reason(value)))
        self.assertEqual(normalize_capture_failure_reason('a' * 128), {'code': 'a' * 128})
        for value in (None, True, 1, [], {}, {'code': []}, {'code': 'x' * 129},
                      'x' * 129, 'a-b', 'Login_Required', ' login_required',
                      'login_required\n', {'code': {'code': 'login_required'}}):
            with self.subTest(value=value):
                self.assertIsNone(normalize_capture_failure_reason(value))
        for message in (None, {}, [], True, '', ' ', 'x' * 513, 'bad\nmessage', 'bad\x7fmessage'):
            with self.subTest(message=message):
                self.assertEqual(normalize_capture_failure_reason({'code': 'login_required', 'message': message}),
                                 {'code': 'login_required'})
        self.assertEqual(normalize_capture_failure_reason({'code': 'login_required', 'message': 'x' * 512})['message'],
                         'x' * 512)

    def test_status_accepts_historical_structured_or_malformed_reason_without_rewriting_it(self):
        cases = [('login_required', True, 'login_required'),
                 ({'code': 'login_required', 'message': '需登录'}, True, 'login_required'),
                 ({'code': 'document_layout_changed', 'message': '需人工复核'}, False, None),
                 ({'code': ['login_required']}, False, None),
                 (['login_required'], False, None), (None, False, None)]
        for reason, required, recovery in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory(prefix='pdd_reason_SYNTHETIC_') as name:
                project = Path(name)
                service = SyntheticService(project, autostart=False)
                job = {'id': 'collect_' + 'a' * 32, 'kind': 'shop', 'shop_id': SHOP,
                       'status': 'manual_review', 'browser_mode': 'local_chrome', 'reason': reason}
                service.state['jobs'].append(job)
                service._save()
                before = service.path.read_bytes()
                value = service.status(SHOP)
                self.assertEqual((value['recovery_required'], value['recovery_reason']), (required, recovery))
                self.assertEqual(value['latest_job']['reason'], reason)
                self.assertEqual(service.path.read_bytes(), before)
                self.assertFalse((project / 'data').exists())

    def _project(self, name, reason, *, phase='manual_review', operation=None):
        project = Path(name).resolve()
        (project / 'AGENTS.md').write_text('SYNTHETIC TEST PROJECT', encoding='utf-8')
        store.initialize(project / 'data')
        prepared = capture_control.begin(project, source_url=URL, shop_name='SYNTHETIC_ONLY')
        session_directory = Path(prepared['session_directory'])
        session_directory.mkdir(parents=True)
        session = {'attemptId': prepared['attempt_id'], 'phase': phase, 'operation': operation,
                   'lastError': deepcopy(reason), 'importReady': False,
                   'snapshot': {'file': 'snapshot.partial.json', 'sha256': 'b' * 64,
                                'status': 'partial', 'cardCount': 1440}}
        (session_directory / 'session.json').write_text(json.dumps(session), encoding='utf-8')
        (session_directory / 'snapshot.partial.json').write_text('SYNTHETIC SEALED PREFIX', encoding='utf-8')
        job_id = 'collect_' + 'c' * 32
        directory = project / 'state/local_collection' / job_id
        directory.mkdir(parents=True)
        (directory.parent / 'settings.json').write_text(json.dumps({'jobs': [
            {'id': job_id, 'kind': 'shop', 'shop_id': SHOP, 'status': 'running'}]}), encoding='utf-8')
        (directory / 'browser_result.json').write_text(json.dumps(
            {'status': 'manual_review', 'reason': reason, 'message': 'SYNTHETIC browser stopped'}), encoding='utf-8')
        return project, job_id, directory, session_directory, prepared

    def _run(self, project, job_id, prepared, process, events=None):
        events = events if events is not None else []
        resolved = {'shop_name': 'SYNTHETIC_ONLY', 'source_url': URL}
        real_abandon = capture_control.abandon
        def stopped(*args):
            self.assertIn('closed', events)
            events.append('abandon')
            return real_abandon(*args)
        with patch('pdd_monitor.collection_worker.capture_control._resolve_shop', return_value=resolved), \
                patch('pdd_monitor.collection_worker.capture_control.begin', return_value=prepared), \
                patch('pdd_monitor.collection_worker._start_shop_browser', return_value=process), \
                patch('pdd_monitor.collection_worker._close_shop_browser', side_effect=lambda *args: events.append('closed')), \
                patch('pdd_monitor.collection_worker.browser_image_policy', return_value={}), \
                patch('pdd_monitor.collection_worker.capture_control.abandon', side_effect=stopped) as abandon, \
                patch('pdd_monitor.collection_worker.image_package') as images, \
                patch('pdd_monitor.collection_worker._release_shop_snapshot') as release:
            result = work(project, job_id)
        images.assert_not_called()
        release.assert_not_called()
        return result, abandon, events

    def test_stopped_failure_releases_its_actual_lease_and_preserves_original_evidence(self):
        cases = [('login_or_session_required', 'login_or_session_required', None),
                 ({'code': 'document_layout_changed', 'message': '需人工复核'},
                  'document_layout_changed', {'code': 'document_layout_changed', 'message': '需人工复核'}),
                 ({'code': 'document_layout_changed', 'message': 'DO_NOT_STRINGIFY\nPRIVATE'},
                  'document_layout_changed', None),
                 ({'code': ['document_layout_changed'], 'private_debug': 'DO_NOT_STRINGIFY'},
                  'browser_failure_reason_invalid', None),
                 (['DO_NOT_STRINGIFY'], 'browser_failure_reason_invalid', None),
                 (None, 'browser_failure_reason_invalid', None)]
        for reason, code, detail in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory(prefix='pdd_reason_SYNTHETIC_') as name:
                project, job_id, directory, session, prepared = self._project(name, reason)
                evidence = {path: path.read_bytes() for path in (directory / 'browser_result.json',
                            session / 'session.json', session / 'snapshot.partial.json')}
                business_hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest()
                                   for path in (project / 'data').glob('*.sqlite3')}
                result, abandon, events = self._run(project, job_id, prepared,
                    SimpleNamespace(returncode=0, poll=lambda: 0))
                self.assertEqual(result['status'], 'manual_review')
                self.assertEqual(result['reason'], code)
                self.assertEqual(result.get('reason_detail'), detail)
                self.assertTrue(result['capture_lock_released'])
                self.assertNotIn('cleanup_error_type', result)
                self.assertNotIn('lock_release_requires_review', result)
                abandon.assert_called_once_with(project, prepared['job_id'], code)
                self.assertLess(events.index('closed'), events.index('abandon'))
                journal = collection_log.get_status(project / 'state/collection_attempts')
                self.assertIsNone(journal['active_lock'])
                attempt = next(item for item in journal['attempts'] if item['attempt_id'] == prepared['attempt_id'])
                self.assertEqual((attempt['status'], attempt['reason']), ('failed', code))
                self.assertFalse(capture_control.status(project, prepared['job_id'])['accepted_into_history'])
                self.assertEqual({path: path.read_bytes() for path in evidence}, evidence)
                self.assertEqual({path: hashlib.sha256(path.read_bytes()).hexdigest() for path in business_hashes}, business_hashes)
                self.assertNotIn('DO_NOT_STRINGIFY', json.dumps(result))

    def test_partial_gate_failure_uses_validated_code_for_the_same_official_stop_path(self):
        with tempfile.TemporaryDirectory(prefix='pdd_reason_SYNTHETIC_') as name:
            reason = {'code': 'read_coverage_incomplete', 'message': 'SYNTHETIC partial coverage'}
            project, job_id, directory, session, prepared = self._project(name, reason, phase='partial')
            raw = json.loads((session / 'session.json').read_text(encoding='utf-8'))
            raw['importReady'] = True
            (session / 'session.json').write_text(json.dumps(raw), encoding='utf-8')
            browser = {'status': 'partial', 'reason': reason, 'message': 'SYNTHETIC partial'}
            (directory / 'browser_result.json').write_text(json.dumps(browser), encoding='utf-8')
            before = (directory / 'browser_result.json').read_bytes()
            gate = {'ready_for_rehearsal': False, 'captured_card_count': 1440}
            with patch('pdd_monitor.collection_worker.capture_control.check', return_value=gate):
                result, abandon, _ = self._run(project, job_id, prepared,
                    SimpleNamespace(returncode=0, poll=lambda: 0))
            self.assertEqual(result['reason'], 'read_coverage_incomplete')
            self.assertTrue(result['capture_lock_released'])
            abandon.assert_called_once_with(project, prepared['job_id'], 'read_coverage_incomplete')
            self.assertIsNone(collection_log.get_status(project / 'state/collection_attempts')['active_lock'])
            self.assertEqual((directory / 'browser_result.json').read_bytes(), before)

    def test_valid_partial_gate_retains_actual_scroll_stop_prefix_and_never_offers_count_publication(self):
        with tempfile.TemporaryDirectory(prefix='pdd_reason_SYNTHETIC_') as name:
            reason = {'code': 'scroll_failed', 'message': 'SYNTHETIC scroll receipt stopped'}
            project, job_id, directory, session, prepared = self._project(name, reason, phase='partial')
            raw = json.loads((session / 'session.json').read_text(encoding='utf-8'))
            raw['importReady'] = True
            raw['snapshot']['cardCount'] = 2000
            (session / 'session.json').write_text(json.dumps(raw), encoding='utf-8')
            progress = {'stage': 'collection_stopped', 'cards': 2000, 'recorded_cards': 2000,
                        'business_saved_cards': 0, 'capture_complete': False, 'accepted_into_history': False}
            browser = {'status': 'partial', 'reason': reason, 'session': raw['snapshot'],
                       'progress': progress, 'entry_verified': False, 'message': 'SYNTHETIC retained prefix'}
            (directory / 'browser_result.json').write_text(json.dumps(browser), encoding='utf-8')
            evidence = {path: path.read_bytes() for path in (directory / 'browser_result.json',
                        session / 'session.json', session / 'snapshot.partial.json')}
            gate = {'valid': True, 'status': 'passed', 'verified_status': 'partial',
                    'ready_for_rehearsal': False, 'captured_card_count': 2000,
                    'reference_card_count': 2001, 'catalogue_count_decreased': True}
            with patch('pdd_monitor.collection_worker.capture_control.check', return_value=gate), \
                    patch('pdd_monitor.collection_worker.capture_control.defer_review') as deferred:
                result, abandon, events = self._run(project, job_id, prepared,
                    SimpleNamespace(returncode=0, poll=lambda: 0))
            self.assertEqual(result['status'], 'manual_review')
            self.assertEqual(result['reason'], 'scroll_failed')
            self.assertEqual(result['reason_detail'], reason)
            self.assertEqual(result['session'], raw['snapshot'])
            self.assertEqual(result['progress'], progress)
            self.assertFalse(result['entry_verified'])
            self.assertTrue(result['capture_lock_released'])
            self.assertIn('未完整采集', result['message'])
            self.assertIn('未入库', result['message'])
            self.assertNotIn('卡数减少', result['message'])
            deferred.assert_not_called()
            abandon.assert_called_once_with(project, prepared['job_id'], 'scroll_failed')
            self.assertLess(events.index('closed'), events.index('abandon'))
            service = object.__new__(SyntheticService)
            service.project = project
            public = service._public_job({'id': job_id, 'kind': 'shop', 'shop_id': SHOP,
                'browser_mode': 'local_chrome', **result})
            self.assertEqual(public['progress']['cards'], 2000)
            self.assertEqual(public['progress']['business_saved_cards'], 0)
            self.assertFalse(public['progress']['accepted_into_history'])
            self.assertNotIn('coverage_review', public)
            self.assertEqual({path: path.read_bytes() for path in evidence}, evidence)
            self.assertIsNone(collection_log.get_status(project / 'state/collection_attempts')['active_lock'])

    def test_cancelled_partial_without_import_readiness_retains_prefix_cause_and_confirmed_release(self):
        with tempfile.TemporaryDirectory(prefix='pdd_reason_SYNTHETIC_') as name:
            reason = {'code': 'operator_cancelled_local_job'}
            project, job_id, directory, session, prepared = self._project(name, reason, phase='partial')
            browser = {'status': 'partial', 'reason': reason,
                       'session': {'file': 'snapshot.partial.json', 'status': 'partial', 'cardCount': 1440},
                       'progress': {'stage': 'collection_stopped', 'cards': 1440, 'accepted_into_history': False}}
            (directory / 'browser_result.json').write_text(json.dumps(browser), encoding='utf-8')
            evidence = {path: path.read_bytes() for path in (directory / 'browser_result.json',
                        session / 'session.json', session / 'snapshot.partial.json')}
            result, abandon, events = self._run(project, job_id, prepared,
                SimpleNamespace(returncode=0, poll=lambda: 0))
            self.assertEqual(result['status'], 'manual_review')
            self.assertEqual(result['reason'], 'operator_cancelled_local_job')
            self.assertEqual(result['session']['cardCount'], 1440)
            self.assertEqual(result['progress']['cards'], 1440)
            self.assertFalse(result['progress']['accepted_into_history'])
            self.assertTrue(result['capture_lock_released'])
            abandon.assert_called_once_with(project, prepared['job_id'], 'operator_cancelled_local_job')
            self.assertLess(events.index('closed'), events.index('abandon'))
            self.assertEqual({path: path.read_bytes() for path in evidence}, evidence)
            self.assertIsNone(collection_log.get_status(project / 'state/collection_attempts')['active_lock'])

    def test_live_helper_live_operation_or_wrong_session_never_releases_the_lease(self):
        cases = [(True, 'manual_review', None, False),
                 (False, 'running', None, False),
                 (False, 'manual_review', {'kind': 'step'}, False),
                 (False, 'manual_review', None, True),
                 (False, 'complete', None, False)]
        for live, phase, operation, wrong_attempt in cases:
            with self.subTest(live=live, phase=phase, operation=operation, wrong_attempt=wrong_attempt), \
                    tempfile.TemporaryDirectory(prefix='pdd_reason_SYNTHETIC_') as name:
                project, job_id, directory, session, prepared = self._project(name,
                    {'code': 'document_layout_changed', 'message': '需人工复核'}, phase=phase, operation=operation)
                if wrong_attempt:
                    raw = json.loads((session / 'session.json').read_text(encoding='utf-8'))
                    raw['attemptId'] = 'attempt_' + 'f' * 32
                    (session / 'session.json').write_text(json.dumps(raw), encoding='utf-8')
                result, abandon, _ = self._run(project, job_id, prepared,
                    SimpleNamespace(returncode=None if live else 0, poll=lambda: None if live else 0))
                self.assertEqual(result['reason'], 'document_layout_changed')
                self.assertTrue(result['lock_release_requires_review'])
                self.assertEqual(result['cleanup_error_type'], 'ValueError')
                self.assertNotEqual(result.get('capture_lock_released'), True)
                self.assertEqual(abandon.call_count, 0 if live else 1)
                journal = collection_log.get_status(project / 'state/collection_attempts')
                self.assertEqual(journal['active_lock']['attempt_id'], prepared['attempt_id'])
                attempt = next(item for item in journal['attempts'] if item['attempt_id'] == prepared['attempt_id'])
                self.assertEqual(attempt['status'], 'running')


if __name__ == '__main__':
    unittest.main()
