"""Daily scheduling and exact single-worker binding in temporary projects."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor.batch_collection import BatchCollection
from pdd_monitor.collection_service import CollectionService

POINT = datetime(2026, 10, 11, 0, 0, tzinfo=timezone.utc)

class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.time = POINT
        self.catalog = {f'shop_{i:024x}': {'shop_id': f'shop_{i:024x}', 'shop_name': f'合成店{i}', 'identities': {('mall_id', str(i))}, 'categories': {'pets'}, 'has_history': True} for i in range(1, 16)}
        self.worker_calls = []; self.worker_result = {'status': 'complete', 'dashboard_built': True, 'message': 'Synthetic released'}
        class Service(CollectionService):
            def _shop(inner, sid):
                return self.catalog[sid]
        def runner(job):
            self.worker_calls.append(deepcopy(job)); return deepcopy(self.worker_result)
        self.service = Service(self.root, runner=runner, clock=lambda: self.time, autostart=False)
        self.ops = SimpleNamespace(catalog=lambda: ({'shop_categories': [{'id': 'pets', 'label': '宠物'}]}, self.catalog), capabilities=lambda: {'collection_available': True})
        self.batch = BatchCollection(self.service, self.ops); self.service.batch = self.batch
        for target, value in [('pdd_monitor.collection_service._worker_result_metadata', lambda p, j, r: r), ('pdd_monitor.collection_service.public_collection_job_metadata', lambda *args: {})]:
            probe = patch(target, side_effect=value); probe.start(); self.addCleanup(probe.stop)
        self.lock_status = patch.object(self.service, '_capture_lock_status', return_value={'status': 'free'}).start()
        self.addCleanup(patch.stopall)

    def targets(self, count=2):
        return [{key: row[key] for key in ('shop_id', 'shop_name')} for row in list(self.catalog.values())[:count]]

    def save(self, **change):
        return self.batch.write({'action': 'save', 'revision': 0, 'enabled': True, 'time': '08:01', 'targets': self.targets(), **change})

    def test_saving_does_not_collect_and_uses_strict_future_beijing_time(self):
        code, result = self.save(time='08:00')
        self.assertEqual(code, 200); self.assertEqual(self.worker_calls, [])
        self.assertEqual(datetime.fromisoformat(result['plan']['next_at']), POINT + timedelta(days=1))
        self.assertEqual(result['plan']['targets'], self.targets())

    def test_daily_slot_runs_selected_order_once_with_original_worker(self):
        self.save(); self.time += timedelta(minutes=1)
        self.service.tick(); self.service.tick(); self.service.tick()
        self.assertEqual([row['shop_id'] for row in self.worker_calls], [row['shop_id'] for row in self.targets()])
        self.assertEqual(len(self.service.state['batch_runs']), 1)
        self.assertEqual(self.batch.read()['latest']['status'], 'completed')
        jobs = self.service.state['jobs']
        self.assertEqual(jobs[0]['batch_index'], 0); self.assertEqual(jobs[1]['batch_index'], 1)
        disk = json.loads(self.service.path.read_text(encoding='utf-8'))
        self.assertEqual(disk['batch_runs'][0]['jobs'], [row['id'] for row in jobs])

    def test_fifteen_shop_batch_preserves_twelve_job_queue_limit(self):
        code, result = self.batch.write({'action': 'run', 'revision': 0, 'targets': self.targets(15)})
        self.assertEqual(code, 202)
        for _ in range(16):
            self.assertLessEqual(sum(self.service._active(j) for j in self.service.state['jobs']), 1)
            self.service.tick()
        self.assertEqual(len(self.worker_calls), 15)
        final = self.batch.result(result['request_id'])[1]
        self.assertEqual(final['status'], 'completed'); self.assertEqual(len(final['rows']), 15)

    def test_failure_pauses_following_shops_and_daily_plan(self):
        self.save(); self.time += timedelta(minutes=1)
        self.worker_result = {'status': 'needs_browser', 'message': 'Synthetic disconnected'}
        self.service.tick(); self.service.tick()
        self.assertEqual(len(self.worker_calls), 1)
        self.assertTrue(self.service.state['batch_schedule']['blocked'])
        self.time += timedelta(days=1); self.service.tick()
        self.assertEqual(len(self.worker_calls), 1)

    def test_restart_does_not_replay_unknown_submission_or_continue_queue(self):
        self.batch.write({'action': 'run', 'revision': 0, 'targets': self.targets()})
        other = CollectionService(self.root, autostart=False)
        recovered = BatchCollection(other, self.ops)
        self.assertEqual(recovered.read()['latest']['status'], 'paused')
        self.assertEqual(other.state['jobs'][0]['status'], 'cancelled')
        self.assertEqual(self.worker_calls, [])

    def test_busy_deferred_within_window_then_skips_overdue_slot(self):
        self.save(); self.time += timedelta(minutes=1)
        self.lock_status.return_value = {'status': 'held'}
        self.batch.tick(self.time); self.assertEqual(self.service.state.get('batch_runs', []), [])
        self.time += timedelta(minutes=11); self.batch.tick(self.time)
        self.assertEqual(self.batch.read()['latest']['status'], 'paused')
        self.assertEqual(self.service.state['batch_runs'][0]['status'], 'missed')
        self.assertEqual(self.worker_calls, [])

    def test_identity_change_blocks_schedule_before_submission(self):
        self.save(); next(iter(self.catalog.values()))['identities'] = {('mall_id', '999')}
        self.time += timedelta(minutes=1); self.batch.tick(self.time)
        self.assertTrue(self.service.state['batch_schedule']['blocked']); self.assertEqual(self.worker_calls, [])

    def test_cancel_binds_original_batch_without_stopping_foreign_job(self):
        accepted = self.batch.write({'action': 'run', 'revision': 0, 'targets': self.targets()})[1]
        foreign = self.service.start({'shop_id': self.targets(3)[-1]['shop_id'], 'kind': 'shop'})[1]['job']
        self.batch.cancel(accepted['request_id'])
        self.assertEqual(self.service.state['jobs'][0]['status'], 'cancelled')
        self.assertEqual(next(row for row in self.service.state['jobs'] if row['id'] == foreign['id'])['status'], 'queued')

    def test_invalid_scope_revision_and_duplicate_schedule_never_start(self):
        self.assertEqual(self.batch.write({'action': 'run', 'revision': 1, 'targets': self.targets()})[0], 409)
        for targets in [[], self.targets()+self.targets(), [{'shop_id': self.targets()[0]['shop_id'], 'shop_name': 'wrong'}]]:
            with self.assertRaises(ValueError): self.batch.write({'action': 'run', 'revision': 0, 'targets': targets})
        self.service.state['schedules'][self.targets()[0]['shop_id']] = {'enabled': True}
        self.assertEqual(self.save()[0], 409); self.assertEqual(self.worker_calls, [])

    def test_save_failure_rolls_back_in_memory_and_pause_empty_plan_is_valid(self):
        with patch.object(self.service, '_save', side_effect=OSError('Synthetic disk')):
            with self.assertRaises(OSError): self.save()
        self.assertNotIn('batch_schedule', self.service.state)
        self.assertEqual(self.batch.write({'action': 'pause', 'revision': 0})[1]['plan']['targets'], [])

    def test_batch_child_cannot_adopt_unrelated_task_or_worker_scope(self):
        accepted = self.batch.write({'action': 'run', 'revision': 0, 'targets': self.targets()})[1]
        with self.assertRaises(ValueError):
            self.service.start({'shop_id': self.targets()[1]['shop_id'], 'kind': 'shop'}, 'manual_batch', batch_context=(accepted['request_id'], 0))
        self.worker_result = {'status': 'complete', 'dashboard_built': True, 'batch_run_id': 'f'*48}
        self.service.tick();self.assertEqual(self.service.state['jobs'][0]['status'], 'manual_review')
        self.assertEqual(len(self.worker_calls), 1)

    def test_late_stop_does_not_rewrite_completed_batch(self):
        accepted = self.batch.write({'action': 'run', 'revision': 0, 'targets': self.targets(1)})[1]
        self.service.tick()
        before = deepcopy(self.service.state['batch_runs'])
        self.assertEqual(self.batch.cancel(accepted['request_id'])[1]['status'], 'completed')
        self.assertEqual(self.service.state['batch_runs'], before)

    def test_pause_failure_keeps_original_enabled_plan(self):
        self.save(); before = deepcopy(self.service.state['batch_schedule'])
        with patch.object(self.service, '_save', side_effect=OSError('Synthetic disk')):
            with self.assertRaises(OSError): self.batch.write({'action': 'pause', 'revision': 1})
        self.assertEqual(self.service.state['batch_schedule'], before)
