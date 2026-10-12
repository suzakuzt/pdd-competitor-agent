"""Small, exact-job status projections; no browser, source scans or business writes."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor.collection_service import (CollectionService, MAX_PUBLIC_PROGRESS_BYTES,
    public_collection_job_metadata, read_public_collection_progress, safe_collection_progress)
from pdd_monitor.shop_onboarding import ShopOnboarding
from tests.test_local_collection import sealed_result

SHOP = 'shop_' + 'a' * 24
JOB = 'collect_' + 'b' * 32
ONBOARD = 'onboard_' + 'c' * 32
TARGET = 'target_' + 'd' * 24
CAUSE = 'three_frontier_reads_without_ready_progress'


class TerminalProgressTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='pdd_terminal_SYNTHETIC_')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / 'state/local_collection' / JOB
        self.directory.mkdir(parents=True)
        self.job = {'id': JOB, 'kind': 'shop', 'shop_id': SHOP, 'shop_name': 'SYNTHETIC',
            'status': 'manual_review', 'reason': CAUSE, 'onboarding_id': ONBOARD,
            'capture_lock_released': True, 'browser_mode': 'local_chrome',
            'session': {'file': 'snapshot.partial.json', 'sha256': 'e' * 64,
                        'status': 'partial', 'cardCount': 2000, 'bytes': 4_000_000}}
        self.service = object.__new__(CollectionService)
        self.service.project, self.service.directory = self.root, self.directory.parent
        self.service.state = {'jobs': [self.job], 'onboardings': []}
        self.service.batch = None

    def write_progress(self, value):
        path = self.directory / 'progress.json'
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        return path

    def test_legacy_terminal_projection_corrects_stale_phase_without_touching_history(self):
        path = self.write_progress({'phase': '逐批采集上新列表', 'cards': 2000,
                                    'batches': 102, 'pending': 0, 'noProgressReads': 2})
        before_file, before_job = path.read_bytes(), deepcopy(self.job)
        public = self.service._public_job(self.job)
        progress = public['progress']
        self.assertEqual((progress['stage'], progress['cards'], progress['recorded_cards']),
                         ('collection_stopped', 2000, 2000))
        self.assertEqual(progress['business_saved_cards'], 0)
        self.assertFalse(progress['capture_complete'])
        self.assertFalse(progress['accepted_into_history'])
        self.assertTrue(progress['terminal'])
        self.assertTrue(progress['capture_lock_released'])
        self.assertEqual(progress['reason'], CAUSE)
        self.assertIn('原始记录已保留 2000 张', progress['phase'])
        self.assertIn('未入库', progress['phase'])
        self.assertEqual(public['session'], {'status': 'partial', 'cardCount': 2000})
        self.assertEqual(path.read_bytes(), before_file)
        self.assertEqual(self.job, before_job)
        self.assertFalse((self.root / 'data').exists())

    def test_snapshot_count_has_priority_and_only_safe_metadata_is_exposed(self):
        self.job['progress'] = {'phase': 'STALE', 'cards': 12, 'images': {'private': 'BASE64'},
            'session_directory': 'PRIVATE_PATH', 'secret': 'PRIVATE_TOKEN', 'accepted_into_history': True}
        value = public_collection_job_metadata(self.root, self.job)
        self.assertEqual(value['progress']['cards'], 2000)
        self.assertFalse(value['progress']['accepted_into_history'])
        self.assertEqual(value['session'], {'status': 'partial', 'cardCount': 2000})
        self.assertNotIn('PRIVATE', json.dumps(value))
        self.assertNotIn('BASE64', json.dumps(value))
        self.assertNotIn('snapshot.partial.json', json.dumps(value))

    def test_uncommitted_complete_snapshot_is_sealed_but_never_called_incomplete_or_saved(self):
        self.job['session'].update(status='complete', cardCount=2100)
        self.job['reason'] = 'image_cache_flush_failed'
        value = public_collection_job_metadata(self.root, self.job)['progress']
        self.assertTrue(value['capture_complete'])
        self.assertFalse(value['accepted_into_history'])
        self.assertEqual(value['business_saved_cards'], 0)
        self.assertIn('商品原始记录已封存 2100 张', value['phase'])
        self.assertIn('未入库', value['phase'])
        self.assertNotIn('未完整采集', value['phase'])

    def test_only_confirmed_release_can_claim_saved_card_count(self):
        self.job.update(sealed_result({'status': 'complete', 'dashboard_built': True,
            'receipt': {'ok': True, 'status': 'finished', 'snapshot_status': 'complete', 'shop_id': SHOP,
                        'new_run': {'status': 'complete', 'cards': 2, 'image_refs': 2}}}))
        value = public_collection_job_metadata(self.root, self.job)['progress']
        self.assertEqual((value['stage'], value['cards'], value['business_saved_cards']), ('complete', 2, 2))
        self.assertTrue(value['accepted_into_history'])
        self.assertTrue(value['capture_complete'])
        self.job['dashboard_built'] = False
        value = public_collection_job_metadata(self.root, self.job)['progress']
        self.assertEqual(value['stage'], 'saved')
        self.assertEqual(value['phase'], '商品数据已入库，数据舱更新尚未确认。')
        self.assertNotIn('本轮已完成', value['phase'])
        self.job['receipt']['shop_id'] = 'shop_' + 'f' * 24
        value = public_collection_job_metadata(self.root, self.job)['progress']
        self.assertFalse(value['accepted_into_history'])
        self.assertEqual(value['business_saved_cards'], 0)

    def test_progress_reader_is_bounded_and_unknown_count_is_not_zero(self):
        self.job.pop('session')
        path = self.directory / 'progress.json'
        cases = [b'{"cards":2000,"cards":1}', b'[]', b'{"cards":true}',
                 b'{"cards":-1}', b'{"cards":10000001}', b'{not-json',
                 b' ' * (MAX_PUBLIC_PROGRESS_BYTES + 1)]
        for raw in cases:
            with self.subTest(prefix=raw[:40]):
                path.write_bytes(raw)
                self.assertEqual(read_public_collection_progress(self.root, self.job), {})
                value = public_collection_job_metadata(self.root, self.job)['progress']
                self.assertNotIn('cards', value)
                self.assertNotIn('recorded_cards', value)
                self.assertIn('数量尚未确认', value['phase'])
                self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(read_public_collection_progress(self.root, {**self.job, 'id': '../../foreign'}), {})

    def test_running_wait_progress_keeps_bounded_timing_and_never_claims_history(self):
        self.job['status'] = 'running'
        self.write_progress({'stage': 'waiting_storefront_load', 'phase': '等待店铺继续加载',
            'cards': 2000, 'waiting_seconds': 5, 'remaining_seconds': 10,
            'login_wait_seconds': 20, 'login_timeout_seconds': 3600, 'at': '2026-10-08T10:35:43.465Z',
            'accepted_into_history': True, 'images': {'private': 'BASE64'}, 'debug_file': 'PRIVATE'})
        value = public_collection_job_metadata(self.root, self.job)['progress']
        self.assertEqual((value['stage'], value['waiting_seconds'], value['remaining_seconds']),
                         ('waiting_storefront_load', 5, 10))
        self.assertFalse(value['accepted_into_history'])
        self.assertEqual((value['login_wait_seconds'], value['login_timeout_seconds'], value['at']),
                         (20, 3600, '2026-10-08T10:35:43.465Z'))
        self.assertNotIn('PRIVATE', json.dumps(value))
        self.assertEqual(safe_collection_progress({'cards': True, 'phase': 'https://secret.invalid',
            'remaining_seconds': float('inf'), 'stage': ['PRIVATE']}), {})

    def test_onboarding_exposes_only_exact_collection_child_counts_and_release_flag(self):
        row = {'id': ONBOARD, 'target_id': TARGET, 'shop_id': SHOP,
               'status': 'manual_review', 'collection_job_id': JOB}
        self.service.state['onboardings'] = [row]
        onboarding = ShopOnboarding(self.service)
        with patch('pdd_monitor.shop_management.require_active_target'), \
                patch.object(onboarding, '_retry_collection_binding', side_effect=ValueError('Synthetic no retry')):
            for lightweight in (True, False):
                public = onboarding.public(row, lightweight=lightweight)
                self.assertEqual(public['job']['progress']['cards'], 2000)
                self.assertEqual(public['job']['session'], {'status': 'partial', 'cardCount': 2000})
                self.assertTrue(public['job']['capture_lock_released'])
                self.assertNotIn('snapshot.partial.json', json.dumps(public))
                self.assertNotIn('sha256', json.dumps(public))
            for field, value in (('shop_id', 'shop_' + 'f' * 24), ('onboarding_id', 'onboard_' + 'f' * 32), ('kind', 'sku')):
                with self.subTest(field=field):
                    old = self.job[field]
                    self.job[field] = value
                    public = onboarding.public(row, lightweight=True)
                    self.assertNotIn('job', public)
                    self.assertTrue(public['child_scope_unconfirmed'])
                    self.job[field] = old

    def test_future_worker_result_persists_the_same_bounded_terminal_summary(self):
        self.job['status'] = 'running'
        result = {'status': 'manual_review', 'reason': CAUSE,
                  'session': deepcopy(self.job['session']), 'capture_lock_released': True,
                  'progress': {'phase': '逐批采集上新列表', 'cards': 2000,
                               'private_debug': 'PRIVATE_TOKEN', 'images': {'payload': 'BASE64'}}}
        self.service.runner = lambda _: deepcopy(result)
        self.service.clock = lambda: datetime(2026, 10, 8, tzinfo=timezone.utc)
        self.service.lock, self.service.wake = threading.RLock(), threading.Event()
        self.service.active, self.service.path = JOB, self.directory.parent / 'settings.json'
        self.service.onboarding = SimpleNamespace(advance=lambda: None)
        self.service.state.update(version=1, entries={}, schedules={})
        with patch('pdd_monitor.shop_management.require_active_shop'):
            self.service._run_job(self.job)
        persisted = json.loads(self.service.path.read_text(encoding='utf-8'))['jobs'][0]
        self.assertEqual(persisted['reason'], CAUSE)
        self.assertEqual(persisted['progress']['stage'], 'collection_stopped')
        self.assertEqual(persisted['progress']['cards'], 2000)
        self.assertFalse(persisted['progress']['accepted_into_history'])
        self.assertEqual(persisted['session'], result['session'], 'Original source descriptor is preserved in private metadata')
        self.assertNotIn('PRIVATE_TOKEN', json.dumps(persisted))
        self.assertNotIn('BASE64', json.dumps(persisted))
        self.assertIsNone(self.service.active)
        self.assertFalse((self.root / 'data').exists())

    def test_shop_projection_never_truncates_existing_sku_progress_or_session_fields(self):
        sku = {**self.job, 'kind': 'sku', 'status': 'partial',
               'progress': {'phase': '规格已读取', 'sku_partial': 2, 'variants': 7,
                            'total': 12, 'current': {'observation_id': 99}, 'sku_completed': 5},
               'session': {'existing_sku_receipt': 'SYNTHETIC'}}
        before = deepcopy(sku)
        public = self.service._public_job(sku)
        self.assertEqual(public['progress'], before['progress'])
        self.assertEqual(public['session'], before['session'])
        self.assertEqual(sku, before)

    def test_old_file_stop_code_is_exposed_readonly_without_rebinding_reason_gate_or_authority(self):
        self.job.pop('session')
        self.job.update(reason='capture_gate_requires_review', gate={'valid': True, 'verified_status': 'partial'},
                        message='SYNTHETIC old generic count review')
        path = self.write_progress({'phase': '逐批采集上新列表', 'cards': 2000})
        before_public = self.service._public_job(self.job)
        path = self.write_progress({'phase': '逐批采集上新列表', 'cards': 2000,
            'stop': {'code': 'scroll_failed', 'message': 'PRIVATE MUST NOT BE COPIED',
                     'debug_path': 'PRIVATE_PATH'}})
        original_file, original_job = path.read_bytes(), deepcopy(self.job)
        public = self.service._public_job(self.job)
        self.assertEqual(public['progress']['stop'], 'scroll_failed')
        self.assertEqual(public['reason'], before_public['reason'])
        self.assertEqual(public['gate'], before_public['gate'])
        self.assertEqual(public.get('coverage_review'), before_public.get('coverage_review'))
        self.assertEqual(public['message'], before_public['message'])
        self.assertFalse(public['progress']['accepted_into_history'])
        self.assertEqual(public['progress']['business_saved_cards'], 0)
        self.assertNotIn('PRIVATE', json.dumps(public))
        self.assertEqual(path.read_bytes(), original_file)
        self.assertEqual(self.job, original_job)
        for value in ([], {'code': ['scroll_failed']}, 'scroll_failed\n', 'x' * 129):
            with self.subTest(value=value):
                self.assertNotIn('stop', safe_collection_progress({'stop': value}))

    def test_old_index_with_cached_terminal_cards_borrows_only_the_missing_matching_file_stop(self):
        self.job.pop('session')
        self.job.update(reason='capture_gate_requires_review',
            gate={'valid': True, 'verified_status': 'partial', 'captured_card_count': 2000},
            progress={'cards': 2000, 'pending': 7, 'batches': 104, 'verifiedBatches': 102,
                'driverVersion': 5, 'noProgressReads': 2, 'recorded_cards': 2000,
                'business_saved_cards': 0, 'terminal': True, 'capture_complete': False,
                'accepted_into_history': False, 'stage': 'collection_stopped',
                'status': 'manual_review', 'reason': 'capture_gate_requires_review',
                'phase': 'SYNTHETIC cached terminal phase', 'at': '2026-10-08T11:12:00.000Z',
                'capture_lock_released': True})
        path = self.write_progress({'cards': 2000, 'pending': 0, 'stage': 'collection_stopped',
            'status': 'partial', 'terminal': True, 'accepted_into_history': False,
            'capture_complete': False, 'stop': 'scroll_failed', 'phase': 'SYNTHETIC disk terminal phase',
            'at': '2026-10-08T11:11:00.000Z'})
        original_file, original_job = path.read_bytes(), deepcopy(self.job)
        no_stop = self.service._public_job({**self.job, 'progress': {**self.job['progress'], 'stop': 'scroll_failed'}})
        public = self.service._public_job(self.job)
        self.assertEqual(public['progress']['stop'], 'scroll_failed')
        self.assertEqual(public['progress']['pending'], 7, 'Cached index metadata remains authoritative')
        self.assertEqual(public['progress']['at'], '2026-10-08T11:12:00.000Z')
        self.assertEqual(public, no_stop, 'Only the missing stop code is merged from the exact file')
        self.assertEqual(public['reason'], 'capture_gate_requires_review')
        self.assertEqual(public['gate'], self.job['gate'])
        self.assertEqual(path.read_bytes(), original_file)
        self.assertEqual(self.job, original_job)
        for count in (1999, 2001, True, -1):
            with self.subTest(count=count):
                self.write_progress({'cards': count, 'stop': 'scroll_failed'})
                self.assertNotIn('stop', self.service._public_job(self.job)['progress'])

    def test_confirmed_saved_job_never_borrows_a_stale_failure_stop(self):
        self.job.update(sealed_result({'status': 'complete', 'dashboard_built': True,
            'receipt': {'ok': True, 'status': 'finished', 'snapshot_status': 'complete', 'shop_id': SHOP,
                        'new_run': {'status': 'complete', 'cards': 2, 'image_refs': 2}},
            'progress': {'cards': 2, 'stage': 'complete'}}))
        self.write_progress({'cards': 2, 'stop': 'scroll_failed', 'stage': 'collection_stopped'})
        public = self.service._public_job(self.job)
        self.assertNotIn('stop', public['progress'])
        self.assertTrue(public['progress']['accepted_into_history'])
        self.assertEqual(public['progress']['business_saved_cards'], 2)


if __name__ == '__main__':
    unittest.main()
