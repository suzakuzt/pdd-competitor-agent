import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from pdd_monitor.project_maintenance import MaintenanceBusy, maintenance_lock, maintenance_status


class ProjectMaintenanceTests(unittest.TestCase):
    def test_reentrant_and_exception_release_without_deleting_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            with self.assertRaisesRegex(ValueError, 'intentional'):
                with maintenance_lock(project, blocking=False):
                    with maintenance_lock(project, blocking=False):
                        self.assertEqual(maintenance_status(project)['status'], 'busy')
                    raise ValueError('intentional')
            path = project / 'reports/.project_maintenance.lock'
            before = path.read_bytes()
            self.assertEqual(maintenance_status(project)['status'], 'available')
            with maintenance_lock(project, blocking=False):
                pass
            self.assertEqual(path.read_bytes(), before)

    def test_other_thread_is_busy_then_acquires_after_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            results = []
            def attempt():
                try:
                    with maintenance_lock(temporary, blocking=False):
                        results.append('acquired')
                except MaintenanceBusy:
                    results.append('busy')
            with maintenance_lock(temporary):
                worker = threading.Thread(target=attempt)
                worker.start()
                worker.join(5)
                self.assertFalse(worker.is_alive())
            worker = threading.Thread(target=attempt)
            worker.start()
            worker.join(5)
            self.assertEqual(results, ['busy', 'acquired'])

    def test_cross_process_live_lock_and_normal_exit_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            repository = str(Path(__file__).resolve().parents[1])
            program = "import sys; sys.path.insert(0, sys.argv[2]); from pdd_monitor.project_maintenance import maintenance_lock;\nwith maintenance_lock(sys.argv[1]):\n print('ready', flush=True)\n sys.stdin.buffer.read(1)\n"
            child = subprocess.Popen([sys.executable, '-I', '-c', program, str(project), repository],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                self.assertEqual(child.stdout.readline().strip(), b'ready')
                self.assertEqual(maintenance_status(project)['status'], 'busy')
                with self.assertRaises(MaintenanceBusy):
                    with maintenance_lock(project, blocking=False):
                        self.fail('A live external lock cannot be replaced')
                child.stdin.write(b'x')
                child.stdin.flush()
                stdout, stderr = child.communicate(timeout=10)
                self.assertEqual(child.returncode, 0, stderr.decode('utf-8', errors='replace'))
                with maintenance_lock(project, blocking=False):
                    pass
                self.assertTrue((project / 'reports/.project_maintenance.lock').exists())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate(timeout=10)

    def test_existing_file_is_never_truncated_or_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            (project / 'reports').mkdir()
            path = project / 'reports/.project_maintenance.lock'
            original = b'unknown lock owner metadata remains intact'
            path.write_bytes(original)
            with maintenance_lock(project):
                self.assertEqual(path.stat().st_size, len(original))
            self.assertEqual(path.read_bytes(), original)

    def test_status_is_read_only_and_bad_types_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            self.assertEqual(maintenance_status(project)['status'], 'available')
            self.assertFalse((project / 'reports').exists())
            (project / 'reports').mkdir()
            path = project / 'reports/.project_maintenance.lock'
            path.mkdir()
            for action in (maintenance_status, lambda p: maintenance_lock(p).__enter__()):
                with self.assertRaises(OSError):
                    action(project)

    def test_symlinks_and_hardlinks_cannot_redirect_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            (project / 'reports').mkdir()
            target = project / 'ordinary'
            target.write_bytes(b'x')
            path = project / 'reports/.project_maintenance.lock'
            os.link(target, path)
            with self.assertRaises(OSError):
                with maintenance_lock(project):
                    pass
            path.unlink()
            try:
                os.symlink(target, path)
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(OSError):
                with maintenance_lock(project):
                    pass
