"""Policy routing and real per-card SKU persistence; no browser or production IO."""
from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor import collection_worker, sku_append
from tests.test_sku_async_pipeline import synthetic_project
from tests.test_sku_pipeline import A, B, JOB, observation, capture, assets


class DailyCollectionPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='pdd_daily_policy_')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.project = self.root / 'project'
        synthetic_project(self.project)
        self.directory = self.project / 'state/local_collection' / JOB
        self.directory.mkdir(parents=True)

    def policy(self, daily=True):
        value = ({'schema': 'pdd-backup-policy-v2', 'mode': 'daily', 'time': '23:00',
                  'timezone': 'Asia/Shanghai', 'destination': str(self.root / 'backups'),
                  'activated_at': '2026-10-08T00:00:00Z'} if daily else
                 {'schema': 'pdd-backup-policy-v1', 'mode': 'incremental'})
        (self.project / 'state/backup_policy.json').write_text(json.dumps(value), encoding='utf-8')

    def release(self):
        return collection_worker._release_shop_snapshot(self.project, self.root / 'snapshot.json',
            'a' * 64, A, self.root / 'release', 'capture_' + 'b' * 32,
            self.root / 'images.zip', self.root / 'queue.json', self.directory,
            {'image_total': 2}, {})

    def test_daily_route_has_no_paired_backup_or_rehearsal_option(self):
        self.policy()
        with patch('scripts.release_daily.prepare') as prepare, \
             patch('scripts.release_daily.apply', return_value={'ok': True}) as apply, \
             patch('scripts.release_snapshot.prepare', side_effect=AssertionError('Legacy backup invoked')):
            self.assertEqual(self.release(), {'ok': True})
        self.assertNotIn('incremental_backup', prepare.call_args.kwargs)
        apply.assert_called_once_with(self.root / 'release', 'capture_' + 'b' * 32, execute=True)

    def test_legacy_incremental_remains_explicit_old_protocol(self):
        self.policy(False)
        with patch('scripts.release_snapshot.prepare') as prepare, \
             patch('scripts.release_snapshot.apply', return_value={'legacy': True}), \
             patch('scripts.release_daily.prepare', side_effect=AssertionError('Daily migration inferred')):
            self.assertEqual(self.release(), {'legacy': True})
        self.assertIs(prepare.call_args.kwargs['incremental_backup'], True)

    def test_invalid_policy_fails_before_any_preparation(self):
        (self.project / 'state/backup_policy.json').write_text('{"schema":"unknown","mode":"daily"}')
        with patch('scripts.release_daily.prepare') as daily, patch('scripts.release_snapshot.prepare') as legacy:
            with self.assertRaises(ValueError):
                self.release()
            daily.assert_not_called()
            legacy.assert_not_called()

    def test_actual_daily_sku_batch_retains_pair_and_binds_each_pointer(self):
        from pdd_monitor.sku_store import read_latest
        self.policy()
        files = list((self.project / 'data').iterdir())
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        result = {'status': 'complete', 'sku_batch': {'status': 'complete', 'items': [
            {'observation_id': oid, 'status': 'complete', 'sku': capture(), 'images': assets()}
            for oid in (1, 2)]}}
        with patch('pdd_monitor.sku_store.prepare_batch_backup', side_effect=AssertionError('Whole database copy invoked')):
            summary = collection_worker._persist_sku_batch(self.project, {'id': JOB, 'shop_id': A},
                [observation(1), observation(2)], result, self.directory, self.root / 'sku_batch')
        self.assertEqual(summary['status'], 'complete', summary)
        self.assertEqual(summary['completed'], 2)
        self.assertEqual(before, {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files})
        for oid in (1, 2):
            latest = read_latest(self.project, A, oid)
            self.assertEqual(latest['observation_id'], oid)
            self.assertEqual(latest['variants'][0]['current_price_yuan'], '14.50')
            self.assertIsNone(read_latest(self.project, B, oid))
            self.assertEqual(summary['items'][oid-1]['receipt']['backup_scope'], 'sku_append_only')

    def test_batch_child_job_suffix_cannot_protect_another_card(self):
        with self.assertRaises(ValueError):
            sku_append.prepare_append_protection(self.project, self.root / 'bad',
                {'id': JOB + '_o2', 'shop_id': A, 'observation_id': 1})

    def test_worker_holds_gate_and_releases_on_success_and_failure(self):
        from pdd_monitor.project_maintenance import maintenance_status
        def run(*args, **kwargs):
            self.assertEqual(maintenance_status(self.project)['status'], 'busy')
            return {'status': 'complete'}
        with patch('pdd_monitor.collection_worker._work', side_effect=run):
            self.assertEqual(collection_worker.work(self.project, JOB)['status'], 'complete')
        self.assertEqual(maintenance_status(self.project)['status'], 'available')
        with patch('pdd_monitor.collection_worker._work', side_effect=OSError('SYNTHETIC')):
            self.assertEqual(collection_worker.work(self.project, JOB)['status'], 'failed')
        self.assertEqual(maintenance_status(self.project)['status'], 'available')


if __name__ == '__main__':
    unittest.main()
