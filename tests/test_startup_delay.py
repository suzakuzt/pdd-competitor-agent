"""Startup-delay synthetic tests. No live backup, browser, settings, or database."""
from contextlib import contextmanager
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor.project_maintenance import MaintenanceBusy

from pdd_monitor import backup_scheduler as backup
from pdd_monitor import collection_worker as worker
DAY = '2026-10-08'
NOW = datetime(2026, 10, 9, 1, tzinfo=timezone.utc)


class CandidateBackupPauseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='pdd_backup_delay_SYNTHETIC_')
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        (self.project / 'state').mkdir()
        (self.project / 'state/backup_policy.json').write_text(json.dumps({
            'schema': 'pdd-backup-policy-v2', 'mode': 'daily', 'time': '23:00',
            'timezone': 'Asia/Shanghai', 'destination': 'F:/PDDBackups',
            'activated_at': '2026-10-08T03:00:00Z'}), encoding='utf-8')

    def scheduler(self, runner, **kw):
        return backup.BackupScheduler(self.project, runner=runner, clock=lambda: NOW, **kw)

    def test_failed_day_pauses_after_restart_without_second_program(self):
        calls = []
        runner = lambda project: calls.append(project) or {'status': 'failed', 'business_date': DAY, 'error_type': 'NightlyBackupError'}
        first = self.scheduler(runner)
        self.assertEqual(first.tick()['status'], 'failed')
        self.assertEqual(first.tick()['status'], 'paused')
        restarted = self.scheduler(runner)
        self.assertEqual(restarted.tick()['status'], 'paused')
        self.assertEqual(len(calls), 1)
        self.assertFalse((self.project / 'data').exists())

    def test_historical_failed_attempt_survives_deferred_last_result(self):
        folder = self.project / 'state/nightly_backups'
        (folder / 'attempts').mkdir(parents=True)
        failed = folder / 'attempts/SYNTHETIC_failed.json'
        failed.write_text(json.dumps({'status': 'failed', 'business_date': DAY}), encoding='utf-8')
        last = folder / 'last_result.json'
        last.write_text(json.dumps({'status': 'deferred', 'business_date': DAY}), encoding='utf-8')
        original = (failed.read_bytes(), last.read_bytes())
        self.assertEqual(self.scheduler(lambda _: self.fail('No retry')).tick()['status'], 'paused')
        self.assertEqual(self.scheduler(lambda _: self.fail('No retry after restart')).tick()['status'], 'paused')
        self.assertEqual(original, (failed.read_bytes(), last.read_bytes()))

    def test_deferred_busy_can_recheck(self):
        calls = []
        scheduler = self.scheduler(lambda _: calls.append(1) or {'status': 'deferred', 'business_date': DAY})
        self.assertEqual(scheduler.tick()['status'], 'deferred')
        self.assertEqual(scheduler.tick()['status'], 'deferred')
        self.assertEqual(len(calls), 2)

    def test_next_day_runs_at_beijing_23_not_before(self):
        calls = []
        clock = [datetime(2026, 10, 9, 14, 59, tzinfo=timezone.utc)]
        scheduler = backup.BackupScheduler(self.project, runner=lambda _: calls.append(1) or {
            'status': 'failed', 'business_date': DAY}, clock=lambda: clock[0])
        self.assertEqual(scheduler.tick()['status'], 'failed')
        self.assertEqual(scheduler.tick()['status'], 'paused')
        clock[0] = datetime(2026, 10, 9, 15, tzinfo=timezone.utc)
        scheduler.runner = lambda _: calls.append(1) or {'status': 'succeeded', 'business_date': '2026-10-09'}
        self.assertEqual(scheduler.tick()['status'], 'succeeded')
        self.assertEqual(len(calls), 2)

    def test_explicit_manual_retry_keeps_fixed_runner_and_can_resolve_pause(self):
        calls = []
        scheduler = self.scheduler(lambda _: calls.append(1) or {'status': 'failed', 'business_date': DAY})
        scheduler.tick()
        scheduler.runner = lambda _: calls.append(1) or {'status': 'succeeded', 'business_date': DAY}
        self.assertEqual(scheduler.tick()['status'], 'paused')
        self.assertEqual(scheduler.tick(manual_retry=True)['status'], 'succeeded')
        self.assertEqual(len(calls), 2)
        self.assertTrue(json.loads(backup._pause_path(self.project).read_text())['resolved'])

    def test_runner_exception_pauses_durably_without_private_details(self):
        def broken(_):
            raise OSError('PRIVATE_TOKEN')
        self.assertEqual(self.scheduler(broken).tick()['status'], 'failed')
        self.assertEqual(self.scheduler(lambda _: self.fail('No repeat')).tick()['status'], 'paused')
        self.assertNotIn('PRIVATE', backup._pause_path(self.project).read_text())

    def test_unknown_pause_evidence_does_not_launch_program(self):
        path = backup._pause_path(self.project)
        path.parent.mkdir()
        path.write_text('{', encoding='utf-8')
        result = self.scheduler(lambda _: self.fail('No unsafe backup')).tick()
        self.assertEqual(result['status'], 'failed')

    def test_two_thousand_old_receipts_cannot_stop_next_business_day(self):
        folder = self.project / 'state/nightly_backups'
        (folder / 'attempts').mkdir(parents=True)
        for index in range(2001):
            (folder / 'attempts' / (str(index) + '.json')).write_text(json.dumps({
                'status': 'failed', 'business_date': '2026-10-07', 'recorded_at': '2026-10-07T15:01:00Z'}))
        (folder / 'last_result.json').write_text(json.dumps({'status': 'deferred', 'business_date': '2026-10-07'}))
        backup._persist_pause(self.project, '2026-10-07', {'status': 'failed'})
        calls = []
        with patch.object(Path, 'glob', side_effect=AssertionError('Known old periods must not scan receipts')):
            result = self.scheduler(lambda _: calls.append(1) or {'status': 'deferred', 'business_date': DAY}).tick()
        self.assertEqual(result['status'], 'deferred')
        self.assertEqual(len(calls), 1)

    def test_later_success_in_immutable_history_survives_deferred_without_pause_marker(self):
        folder = self.project / 'state/nightly_backups'
        (folder / 'attempts').mkdir(parents=True)
        for name, status, point in (('failed', 'failed', '2026-10-08T15:01:00Z'),
                                    ('success', 'succeeded', '2026-10-08T15:05:00Z')):
            (folder / 'attempts' / (name + '.json')).write_text(json.dumps({
                'status': status, 'business_date': DAY, 'recorded_at': point}))
        (folder / 'last_result.json').write_text(json.dumps({'status': 'deferred', 'business_date': DAY,
                                                           'recorded_at': '2026-10-08T15:06:00Z'}))
        before = {p.name: p.read_bytes() for p in (folder / 'attempts').iterdir()}
        self.assertFalse(backup._pause_path(self.project).exists())
        self.assertFalse(backup._paused_business_day(self.project, DAY))
        self.assertEqual(before, {p.name: p.read_bytes() for p in (folder / 'attempts').iterdir()})

    def test_equal_time_failure_success_conflict_or_unknown_failure_stays_paused(self):
        folder = self.project / 'state/nightly_backups'
        (folder / 'attempts').mkdir(parents=True)
        (folder / 'last_result.json').write_text(json.dumps({'status': 'deferred', 'business_date': DAY}))
        for status in ('failed', 'succeeded'):
            (folder / 'attempts' / (status + '.json')).write_text(json.dumps({
                'status': status, 'business_date': DAY, 'recorded_at': '2026-10-08T15:01:00Z'}))
        self.assertTrue(backup._paused_business_day(self.project, DAY))
        (folder / 'attempts/failed.json').write_text(json.dumps({'status': 'failed', 'business_date': DAY}))
        self.assertTrue(backup._paused_business_day(self.project, DAY))

    def test_safe_backup_diagnostics_pass_only_fixed_enums(self):
        allowed = backup._safe_result({'status': 'failed', 'failure_stage': 'inventory_before',
                                      'failure_code': 'public_secret_field', 'exception': 'PRIVATE_TOKEN'})
        self.assertEqual(allowed, {'status': 'failed', 'failure_stage': 'inventory_before',
                                  'failure_code': 'public_secret_field'})
        denied = backup._safe_result({'status': 'failed', 'failure_stage': 'PRIVATE_TOKEN',
                                     'failure_code': ['public_secret_field'], 'exception': 'PRIVATE_TOKEN'})
        self.assertEqual(denied, {'status': 'failed'})


class CandidateMaintenanceWaitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='pdd_wait_delay_SYNTHETIC_')
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.job = 'collect_' + 'e' * 32
        self.directory = self.project / 'state/local_collection' / self.job
        self.directory.mkdir(parents=True)

    def progress(self):
        return json.loads((self.directory / 'progress.json').read_text(encoding='utf-8'))

    def test_cancel_while_waiting_has_no_capture_or_browser_and_preserves_other_lock(self):
        other = self.project / 'SYNTHETIC_EXISTING_LOCK'
        other.write_bytes(b'OTHER OPERATION MUST BE PRESERVED')
        def waiting(_):
            self.assertEqual(self.progress()['stage'], 'waiting_maintenance')
            self.assertNotIn('cards', self.progress())
            (self.directory / 'cancel.json').write_text('{}')
        @contextmanager
        def occupied(*args, **kwargs):
            self.assertFalse(kwargs['blocking'])
            raise MaintenanceBusy('SYNTHETIC busy')
            yield
        with patch('pdd_monitor.project_maintenance.maintenance_lock', occupied), patch.object(worker.time, 'sleep', side_effect=waiting), patch.object(worker, '_work') as actual, patch.object(worker.capture_control, 'begin') as begin:
            result = worker.work(self.project, self.job)
        self.assertEqual(result['status'], 'cancelled')
        self.assertFalse(result['website_collection_performed'])
        self.assertNotIn('capture_job_id', result)
        actual.assert_not_called()
        begin.assert_not_called()
        self.assertEqual(other.read_bytes(), b'OTHER OPERATION MUST BE PRESERVED')

    def test_gate_retry_is_only_before_work_and_worker_executes_once(self):
        tries = []
        @contextmanager
        def busy_then_ready(*args, **kwargs):
            tries.append(1)
            if len(tries) < 3:
                raise MaintenanceBusy('SYNTHETIC busy')
            yield
        with patch('pdd_monitor.project_maintenance.maintenance_lock', busy_then_ready), patch.object(worker.time, 'sleep'), patch.object(worker, '_work', return_value={'status': 'needs_login'}) as actual:
            result = worker.work(self.project, self.job)
        self.assertEqual(result['status'], 'needs_login')
        self.assertEqual(len(tries), 3)
        actual.assert_called_once()

    def test_post_acquisition_failure_cannot_retry_work(self):
        @contextmanager
        def ready(*args, **kwargs):
            yield
        with patch('pdd_monitor.project_maintenance.maintenance_lock', ready), patch.object(worker, '_work', side_effect=MaintenanceBusy('SYNTHETIC publish failed')) as actual:
            result = worker.work(self.project, self.job)
        self.assertEqual(result['status'], 'failed')
        actual.assert_called_once()

    def test_scope_cache_and_browser_connection_are_distinct_real_phases(self):
        settings = {'jobs': [{'id': self.job, 'status': 'running', 'shop_id': 'shop_' + 'a' * 24, 'kind': 'shop'}]}
        (self.directory.parent / 'settings.json').write_text(json.dumps(settings))
        captured = {'acquired': True, 'job_id': 'capture_' + 'b' * 32,
                    'session_directory': str(self.project / 'sources/SYNTHETIC'),
                    'session_options': {'shopName': 'SYNTHETIC'}}
        seen = []
        def resolved(*args):
            seen.append(self.progress()['stage'])
            return {'shop_name': 'SYNTHETIC', 'source_url': 'https://mobile.yangkeduo.com/mall_page.html?mall_id=1'}
        def cache(*args):
            seen.append(self.progress()['stage'])
            return {'skip_image_urls': [], 'blocked_image_urls': []}
        def connection(*args):
            seen.append(self.progress()['stage'])
            (self.directory / 'browser_result.json').write_text(json.dumps({'status': 'needs_login', 'reason': 'login', 'message': 'SYNTHETIC'}))
            return SimpleNamespace(returncode=0, poll=lambda: 0)
        with patch.object(worker.capture_control, '_resolve_shop', side_effect=resolved), patch.object(worker.capture_control, 'begin', return_value=captured), patch.object(worker.capture_control, 'abandon'), patch.object(worker, 'browser_image_policy', side_effect=cache), patch.object(worker, '_start_shop_browser', side_effect=connection), patch.object(worker, '_close_shop_browser'):
            result = worker.work(self.project, self.job)
        self.assertEqual(result['status'], 'needs_login')
        self.assertEqual(seen, ['scope_validation', 'cache_preparation', 'browser_connect'])


if __name__ == '__main__':
    unittest.main()
