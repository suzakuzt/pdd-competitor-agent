import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from pdd_monitor.backup_scheduler import BackupScheduler, read_backup_status, run_backup_program


def policy(project, mode='daily'):
    (project / 'state').mkdir(exist_ok=True)
    value = {'schema': 'pdd-backup-policy-v1', 'mode': mode}
    if mode == 'daily':
        value = {'schema': 'pdd-backup-policy-v2', 'mode': 'daily', 'time': '23:00',
                 'timezone': 'Asia/Shanghai', 'destination': 'F:/PDDBackups',
                 'activated_at': '2026-10-08T03:00:00Z'}
    (project / 'state/backup_policy.json').write_text(json.dumps(value), encoding='utf-8')


class BackupSchedulerTests(unittest.TestCase):
    def test_missing_v1_and_bad_policy_cannot_start_a_program(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            calls = []
            scheduler = BackupScheduler(project, runner=lambda p: calls.append(p))
            self.assertEqual(scheduler.tick()['status'], 'not_due')
            for mode in ('full', 'incremental'):
                policy(project, mode)
                self.assertEqual(scheduler.tick()['status'], 'not_due')
            (project / 'state/backup_policy.json').write_text('{', encoding='utf-8')
            self.assertEqual(scheduler.tick()['status'], 'failed')
            self.assertEqual(calls, [])

    def test_startup_catchup_and_busy_retry_use_fixed_runner(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            policy(project)
            calls = []
            enough = threading.Event()
            def runner(p):
                calls.append(p)
                if len(calls) > 1:
                    enough.set()
                return {'status': 'deferred' if len(calls) == 1 else 'unchanged', 'business_date': '2026-10-07'}
            scheduler = BackupScheduler(project, runner=runner, interval_seconds=0.02).start()
            try:
                self.assertTrue(enough.wait(5))
            finally:
                self.assertTrue(scheduler.close())
            self.assertGreaterEqual(len(calls), 2)
            self.assertTrue(all(p == project.resolve() for p in calls))
            self.assertEqual(scheduler.status()['status'], 'stopped')

    def test_concurrent_ticks_do_not_duplicate_and_close_does_not_kill_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            policy(project)
            entered = threading.Event()
            finish = threading.Event()
            calls = []
            def runner(p):
                calls.append(p)
                entered.set()
                finish.wait(5)
                return {'status': 'succeeded', 'business_date': '2026-10-07'}
            scheduler = BackupScheduler(project, runner=runner, interval_seconds=0.01).start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(scheduler.tick()['status'], 'deferred')
                self.assertFalse(scheduler.close(timeout=0.01))
                self.assertTrue(scheduler.status()['running'])
                finish.set()
                self.assertTrue(scheduler.close())
                self.assertEqual(len(calls), 1)
            finally:
                finish.set()
                scheduler.close()

    def test_failed_run_can_retry_explicitly_and_exception_details_are_not_exposed(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            policy(project)
            def broken(p):
                raise OSError('private token must never reach status')
            scheduler = BackupScheduler(project, runner=broken)
            self.assertEqual(scheduler.tick(), {'status': 'failed', 'error_type': 'OSError'})
            scheduler.runner = lambda p: {'status': 'succeeded', 'business_date': '2026-10-07', 'secret': 'hide'}
            self.assertEqual(scheduler.tick()['status'], 'paused')
            self.assertNotIn('secret', scheduler.tick(manual_retry=True))
            self.assertNotIn('private token', json.dumps(scheduler.status()))

    def test_status_is_read_only_and_only_returns_safe_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            policy(project)
            folder = project / 'state/nightly_backups'
            folder.mkdir()
            path = folder / 'last_result.json'
            path.write_text(json.dumps({'status': 'succeeded', 'business_date': '2026-10-07',
                                        'output_path': 'F:/PDDBackups/example', 'private_token': 'hide'}), encoding='utf-8')
            before = {p.relative_to(project): p.read_bytes() for p in project.rglob('*') if p.is_file()}
            scheduler = BackupScheduler(project, runner=lambda p: self.fail('Status must not run backup'))
            status = read_backup_status(project, scheduler)
            after = {p.relative_to(project): p.read_bytes() for p in project.rglob('*') if p.is_file()}
            self.assertEqual(before, after)
            self.assertTrue(status['enabled'])
            self.assertNotIn('private_token', status['last_result'])
            self.assertFalse((project / 'reports').exists())

    def test_fixed_program_has_no_shell_or_browser_and_uses_hidden_windows_mode(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            for relative in ('runtime/python/python.exe', 'scripts/nightly_backup.py'):
                path = project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')
            with patch('pdd_monitor.backup_scheduler.subprocess.run') as run:
                run.return_value.stdout = '{"status":"not_due"}'
                run.return_value.returncode = 0
                self.assertEqual(run_backup_program(project), {'status': 'not_due'})
                args, kwargs = run.call_args
                self.assertEqual(args[0], [str(project / 'runtime/python/python.exe'), '-I',
                                           str(project / 'scripts/nightly_backup.py'), 'run-due', '--project', str(project)])
                self.assertNotIn('shell', kwargs)
                self.assertEqual(kwargs['cwd'], str(project))
