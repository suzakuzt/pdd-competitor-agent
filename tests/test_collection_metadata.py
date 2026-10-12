"""Control-plane compaction uses only isolated temporary job receipts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor import collection_log
from pdd_monitor.collection_service import (atomic, compact_collection_settings,
    _worker_result_metadata, _verified_image_evidence)
from tests.test_capture_failure_reason import SyntheticService, SHOP


class CollectionMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_metadata_SYNTHETIC_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve()
        self.settings = self.project / 'state/local_collection/settings.json'
        self.job = {'id': 'collect_' + 'a' * 32, 'kind': 'shop', 'shop_id': SHOP,
                    'status': 'manual_review', 'reason': {'code': 'document_layout_changed', 'message': '需复核'},
                    'ended_at': '2026-10-08T00:00:00Z', 'capture_lock_released': True,
                    'images': {'https://img.pddpic.com/SYNTHETIC.png':
                               {'mime': 'image/png', 'base64': 'SYNTHETIC_ONLY_' * 10000}}}
        self.state = {'version': 1, 'jobs': [deepcopy(self.job)], 'onboardings': [],
                      'schedules': {SHOP: {'enabled': False, 'revision': 3}}, 'entries': {}}
        atomic(self.settings, self.state)
        self.result = self.settings.parent / self.job['id'] / 'result.json'
        atomic(self.result, {key: value for key, value in self.job.items() if key not in ('ended_at',)})
        self.before = self.settings.read_bytes()
        self.result_before = self.result.read_bytes()

    def compact(self, expected=None):
        return compact_collection_settings(self.project,
            expected_settings_sha256=expected or hashlib.sha256(self.before).hexdigest())

    def assert_original(self):
        self.assertEqual(self.settings.read_bytes(), self.before)
        self.assertFalse((self.project / 'data').exists())

    def test_offline_compaction_keeps_every_job_field_and_raw_receipt_and_is_idempotent(self):
        receipt = self.compact()
        after = json.loads(self.settings.read_bytes())
        projected = after['jobs'][0]
        reference = projected.pop('worker_result_evidence')
        expected = deepcopy(self.job)
        expected.pop('images')
        self.assertEqual(projected, expected)
        self.assertEqual({key: value for key, value in after.items() if key != 'jobs'},
                         {key: value for key, value in self.state.items() if key != 'jobs'})
        self.assertEqual(reference['file'], 'state/local_collection/' + self.job['id'] + '/result.json')
        self.assertEqual(reference['sha256'], hashlib.sha256(self.result_before).hexdigest())
        self.assertEqual(reference['bytes'], len(self.result_before))
        self.assertEqual(self.result.read_bytes(), self.result_before)
        self.assertEqual(receipt['archived_jobs'][0]['job_id'], self.job['id'])
        self.assertLess(receipt['after_bytes'], 2000)
        self.assertGreater(receipt['before_bytes'], 100000)
        self.assertFalse(receipt['source_files_changed'])
        current = self.settings.read_bytes()
        duplicate = self.compact(hashlib.sha256(current).hexdigest())
        self.assertEqual(duplicate['archived_jobs'], [])
        self.assertEqual(self.settings.read_bytes(), current)
        self.assertFalse((self.project / 'data').exists())

    def test_missing_modified_images_cross_scope_or_preexisting_pointer_refuses_without_partial_write(self):
        for case in ('missing', 'modified', 'cross_scope', 'pointer'):
            with self.subTest(case=case):
                atomic(self.settings, self.state)
                atomic(self.result, self.job)
                if case == 'missing':
                    self.assertTrue(self.result.resolve().is_relative_to(self.project))
                    self.result.unlink()
                elif case == 'modified':
                    changed = deepcopy(self.job)
                    changed['images']['https://img.pddpic.com/SYNTHETIC.png']['base64'] = 'OTHER_SYNTHETIC'
                    atomic(self.result, changed)
                elif case == 'cross_scope':
                    atomic(self.result, {**self.job, 'shop_id': 'shop_' + 'f' * 24})
                else:
                    changed = deepcopy(self.state)
                    changed['jobs'][0]['worker_result_evidence'] = {'file': 'WRONG_SYNTHETIC'}
                    atomic(self.settings, changed)
                before = self.settings.read_bytes()
                with self.assertRaises((OSError, ValueError)):
                    self.compact(hashlib.sha256(before).hexdigest())
                self.assertEqual(self.settings.read_bytes(), before)

    def test_wrong_settings_sha_active_or_successful_jobs_refuse(self):
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.compact('0' * 64)
        self.assert_original()
        for status in ('queued', 'running', 'unknown', 'complete', 'partial', 'ready'):
            with self.subTest(status=status):
                state = deepcopy(self.state)
                state['jobs'][0]['status'] = status
                atomic(self.settings, state)
                before = self.settings.read_bytes()
                with self.assertRaises(ValueError):
                    self.compact(hashlib.sha256(before).hexdigest())
                self.assertEqual(self.settings.read_bytes(), before)

    def test_occupied_or_missing_required_lease_journal_refuses(self):
        state = deepcopy(self.state)
        state['jobs'][0]['capture_job_id'] = 'capture_' + 'b' * 32
        atomic(self.settings, state)
        before = self.settings.read_bytes()
        with self.assertRaisesRegex(ValueError, 'journal is missing'):
            self.compact(hashlib.sha256(before).hexdigest())
        lease = collection_log.begin_attempt(self.project / 'state/collection_attempts',
            trigger_kind='manual', owner_label='SYNTHETIC_ONLY', shop_id=SHOP)
        self.assertTrue(lease['acquired'])
        with self.assertRaisesRegex(ValueError, 'lease remains occupied'):
            self.compact(hashlib.sha256(before).hexdigest())
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(collection_log.get_status(self.project / 'state/collection_attempts')['active_lock']['attempt_id'],
                         lease['attempt']['attempt_id'])

    def test_final_compare_and_swap_never_overwrites_a_concurrent_metadata_change(self):
        def raced(*args, **kwargs):
            evidence = _verified_image_evidence(*args, **kwargs)
            altered = deepcopy(self.state)
            altered['operator_note'] = 'SYNTHETIC concurrent change'
            atomic(self.settings, altered)
            return evidence
        with patch('pdd_monitor.collection_service._verified_image_evidence', side_effect=raced), \
                self.assertRaisesRegex(ValueError, 'during compaction'):
            self.compact()
        latest = json.loads(self.settings.read_bytes())
        self.assertEqual(latest['operator_note'], 'SYNTHETIC concurrent change')
        self.assertIn('images', latest['jobs'][0])
        self.assertEqual(self.result.read_bytes(), self.result_before)

    def test_replaced_worker_receipt_cannot_leave_a_stale_pointer_after_compaction(self):
        calls = []
        def raced(*args, **kwargs):
            evidence = _verified_image_evidence(*args, **kwargs)
            calls.append(evidence)
            if len(calls) == 1:
                altered = json.loads(self.result.read_bytes())
                altered['reason'] = {'code': 'identity_mismatch', 'message': 'SYNTHETIC replacement'}
                atomic(self.result, altered)
            return evidence
        with patch('pdd_monitor.collection_service._verified_image_evidence', side_effect=raced), \
                self.assertRaisesRegex(ValueError, 'Worker receipt changed'):
            self.compact()
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0]['sha256'], calls[1]['sha256'])
        self.assertEqual(calls[0]['images_sha256'], calls[1]['images_sha256'])
        self.assert_original()

    def test_explicit_cross_attempt_result_cannot_archive_images(self):
        job = {**self.job, 'capture_job_id': 'capture_' + 'b' * 32}
        atomic(self.result, {**self.job, 'capture_job_id': 'capture_' + 'c' * 32})
        original = self.result.read_bytes()
        with self.assertRaisesRegex(ValueError, 'another capture attempt'):
            _verified_image_evidence(self.project, job, job)
        self.assertEqual(self.result.read_bytes(), original)
        self.assert_original()

    def test_future_runner_persists_only_reference_and_keeps_original_cause(self):
        for has_original in (True, False):
            with self.subTest(has_original=has_original), tempfile.TemporaryDirectory(prefix='pdd_metadata_runner_SYNTHETIC_') as name:
                project = Path(name).resolve()
                original = {key: deepcopy(value) for key, value in self.job.items()
                            if key not in ('id', 'kind', 'shop_id', 'ended_at')}
                service = SyntheticService(project, runner=lambda job: deepcopy(original), autostart=False)
                _, response = service.start({'shop_id': SHOP, 'kind': 'shop'})
                job_id = response['job']['id']
                raw = service.directory / job_id / 'result.json'
                if has_original:
                    atomic(raw, original)
                    raw_before = raw.read_bytes()
                service.tick()
                job = service.status(SHOP)['latest_job']
                self.assertEqual((job['status'], job['reason']), (original['status'], original['reason']))
                self.assertNotIn('images', job)
                reference = job['worker_result_evidence']
                source = project / reference['file']
                self.assertEqual(json.loads(source.read_bytes())['images'], original['images'])
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), reference['sha256'])
                self.assertLess(service.path.stat().st_size, 4000)
                if has_original:
                    self.assertEqual(raw.read_bytes(), raw_before)
                    self.assertFalse((raw.parent / 'worker_result_payload.json').exists())
                else:
                    self.assertEqual(source.name, 'worker_result_payload.json')
                self.assertFalse((project / 'data').exists())

    def test_future_projection_failure_never_overwrites_an_archive_or_hides_actual_reason(self):
        job = {**self.job, 'status': 'running'}
        altered = {**self.job, 'shop_id': 'shop_' + 'f' * 24}
        atomic(self.result, altered)
        payload = self.result.with_name('worker_result_payload.json')
        atomic(payload, {'status': 'failed', 'reason': 'SYNTHETIC original append-only evidence'})
        originals = {path: path.read_bytes() for path in (self.result, payload)}
        metadata = _worker_result_metadata(self.project, job, self.job)
        self.assertEqual((metadata['status'], metadata['reason']), (self.job['status'], self.job['reason']))
        self.assertEqual(metadata['images'], self.job['images'])
        self.assertTrue(metadata['worker_result_evidence_unconfirmed'])
        self.assertEqual(metadata['worker_result_projection_error_type'], 'ValueError')
        for path, raw in originals.items():
            self.assertEqual(path.read_bytes(), raw)

    def test_fallback_io_failure_preserves_the_only_runner_images_and_real_stop_cause(self):
        self.assertTrue(self.result.resolve().is_relative_to(self.project))
        self.result.unlink()
        payload = self.result.with_name('worker_result_payload.json')
        original_open = Path.open
        def unavailable(path, *args, **kwargs):
            if path == payload and args and args[0] == 'xb':
                raise PermissionError('SYNTHETIC archive write unavailable')
            return original_open(path, *args, **kwargs)
        with patch('pdd_monitor.collection_service.Path.open', new=unavailable):
            metadata = _worker_result_metadata(self.project, {**self.job, 'status': 'running'}, self.job)
        self.assertEqual((metadata['status'], metadata['reason']), (self.job['status'], self.job['reason']))
        self.assertEqual(metadata['images'], self.job['images'])
        self.assertTrue(metadata['worker_result_evidence_unconfirmed'])
        self.assertEqual(metadata['worker_result_projection_error_type'], 'PermissionError')
        self.assertFalse(payload.exists())
        self.assert_original()


if __name__ == '__main__':
    unittest.main()
