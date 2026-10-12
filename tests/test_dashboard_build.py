"""Publication ordering and failure preservation, only in synthetic projects."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor.dashboard_runtime import build_dashboard, _HistoryExportSession
# Load dependency bindings before patching their defining modules. Otherwise a
# first import of trend_dashboard would permanently bind the temporary mocks in
# its `from ... import ...` statements and contaminate later snapshot tests.
from pdd_monitor import dashboard_data, trend_decisions, trend_backtest, trend_dashboard, trend_nextday


class DashboardBuildPublication(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_build_synthetic_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        self.snapshot = self.project / 'dashboard/src/data.json'
        for name in ('dashboard/src/content/dashboard/DashboardContent.jsx',
                     'scripts/export_history.mjs', 'plugin/scripts/data-app.mjs'):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('// SYNTHETIC', encoding='utf-8')
        self.original = b'{"id":"SYNTHETIC","queries":{"old":{"rows":[]}}}\n'
        self.snapshot.write_bytes(self.original)
        self.payload = {'id': 'SYNTHETIC', 'metadata': {'default_run_id': 'synthetic-run'},
                        'queries': {'observations': {'rows': [{'observation_id': 1}]},
                                    'trend_signals': {'rows': []}}}

    def run_build(self, *, failed_step=None, bad_number=False, timeout_step=None, with_nextday=False):
        commands = []
        closed = []
        if with_nextday:
            self.payload['queries']['trend_nextday_predictions'] = {'rows': []}

        def freeze_nextday(project, queries):
            self.assertEqual(self.snapshot.read_bytes(), self.original)
            self.assertIn('decision-evidence', queries)
            self.nextday_recorded = True
            return {'revision': 3}

        def build_source(*args, **kwargs):
            self.assertEqual(self.snapshot.read_bytes(), self.original)
            self.assertFalse(kwargs['write_output'])
            self.assertEqual(kwargs['image_delivery'], 'local_http')
            if bad_number:
                self.payload['invalid'] = float('nan')
            return self.payload

        def freeze(project, queries):
            self.assertEqual(self.snapshot.read_bytes(), self.original)
            return {'revision': 7}

        def run(arguments, **kwargs):
            commands.append(arguments)
            published = json.loads(self.snapshot.read_text(encoding='utf-8'))
            self.assertNotIn(b'\n ', self.snapshot.read_bytes())
            self.assertEqual(published['metadata']['trend_decision_ledger_revision'], 7)
            self.assertEqual(published['buildStatus'], 'complete')
            self.assertEqual(published['queries']['decision-evidence']['rows'], [7])
            if with_nextday:
                self.assertTrue(self.nextday_recorded)
                self.assertEqual(published['metadata']['trend_nextday_ledger_revision'], 3)
                self.assertEqual(published['queries']['trend_nextday_validation']['rows'], ['SYNTHETIC_D3'])
            if timeout_step == len(commands):
                raise subprocess.TimeoutExpired(arguments, 60)
            if failed_step == len(commands):
                return subprocess.CompletedProcess(arguments, 1, '', 'synthetic failure')
            (self.project / 'dashboard/dist').mkdir(exist_ok=True)
            status = 'validated' if arguments[-1] == '--session' else 'exported'
            return subprocess.CompletedProcess(arguments, 0, json.dumps({'status': status}), '')

        def history_session(arguments, project):
            class SyntheticSession:
                def start(self):
                    return run(arguments)

                def publish(self):
                    return run(arguments + ['PUBLISH_RETAINED_PLAN'])

                def close(self):
                    closed.append(True)
            return SyntheticSession()

        with patch.dict('os.environ', {'PDD_DATA_PLUGIN': str(self.project / 'plugin')}), \
                patch('pdd_monitor.dashboard_runtime._node', return_value='synthetic-node'), \
                patch.object(dashboard_data, 'build_dashboard_snapshot', side_effect=build_source), \
                patch.object(trend_decisions, 'record_decisions', side_effect=freeze), \
                patch.object(trend_decisions, 'build_decision_queries', return_value={'decision-evidence': {'rows': [7]}}), \
                patch.object(trend_backtest, 'build_backtest_queries', return_value={'backtest-evidence': {'rows': []}}), \
                patch.object(trend_nextday, 'record_nextday_forecasts', side_effect=freeze_nextday), \
                patch.object(trend_nextday, 'build_nextday_queries', return_value={
                    'trend_nextday_validation': {'rows': ['SYNTHETIC_D3']}}), \
                patch.object(trend_dashboard, 'trend_status_manifest', return_value={'synthetic': True}), \
                patch('pdd_monitor.dashboard_runtime._HistoryExportSession', side_effect=history_session), \
                patch('pdd_monitor.dashboard_runtime.subprocess.run', side_effect=run):
            try:
                result = build_dashboard(self.project)
            finally:
                self.assertEqual(closed, [] if bad_number else [True])
        return result, commands

    def test_decisions_are_in_the_only_published_snapshot_before_canonical_build(self):
        result, commands = self.run_build()
        self.assertEqual(result['status'], 'built')
        self.assertEqual(len(commands), 3)
        self.assertIn('--session', commands[0])
        self.assertIn('--separate-data', commands[1])
        self.assertEqual(commands[2][:-1], commands[0], 'Publish reuses the existing preflight session')
        self.assertEqual(commands[2][-1], 'PUBLISH_RETAINED_PLAN')
        self.assertEqual(result['observation_count'], 1)
        self.assertGreaterEqual(result['timings']['total_seconds'], result['timings']['snapshot_seconds'])
        self.assertTrue((self.project / 'dashboard/dist/trend-status.json').is_file())

    def test_nextday_freeze_and_outcomes_are_in_same_canonical_publication(self):
        result, commands = self.run_build(with_nextday=True)
        self.assertEqual(len(commands), 3)
        self.assertTrue(self.nextday_recorded)
        self.assertIn('nextday_decision_seconds', result['timings'])

    def test_failed_build_preserves_previous_page_but_does_not_retract_analysis_freeze(self):
        with self.assertRaisesRegex(ValueError, 'failed'):
            self.run_build(with_nextday=True, failed_step=2)
        self.assertTrue(self.nextday_recorded)
        self.assertEqual(self.snapshot.read_bytes(), self.original)

    def test_history_preflight_conflict_and_builder_failure_restore_previous_bytes(self):
        for failed_step in (1, 2, 3):
            with self.subTest(failed_step=failed_step), self.assertRaisesRegex(ValueError, 'failed'):
                self.run_build(failed_step=failed_step)
            self.assertEqual(self.snapshot.read_bytes(), self.original)

    def test_nonfinite_payload_is_rejected_before_any_snapshot_replacement(self):
        with self.assertRaises(ValueError):
            self.run_build(bad_number=True)
        self.assertEqual(self.snapshot.read_bytes(), self.original)

    def test_builder_timeout_closes_preflight_session_and_preserves_original_snapshot(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_build(timeout_step=2)
        self.assertEqual(self.snapshot.read_bytes(), self.original)

    def test_real_export_session_drains_large_stderr_and_only_publishes_after_command(self):
        script = self.project / 'synthetic-export-session.py'
        script.write_text("""import json,sys
from pathlib import Path
sys.stderr.write('SYNTHETIC DIAGNOSTIC' * 8192)
sys.stderr.flush()
print(json.dumps({'status':'validated'}),flush=True)
command=json.loads(sys.stdin.readline())
if command == {'action':'publish'}:
 Path('synthetic-published').write_text('SYNTHETIC',encoding='utf-8')
 print(json.dumps({'status':'exported'}),flush=True)
""", encoding='utf-8')
        session = _HistoryExportSession([sys.executable, '-I', str(script)], self.project)
        try:
            self.assertEqual(json.loads(session.start().stdout)['status'], 'validated')
            self.assertFalse((self.project / 'synthetic-published').exists())
            result = session.publish()
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)['status'], 'exported')
            self.assertGreater(len(result.stderr), 65536)
            self.assertTrue((self.project / 'synthetic-published').is_file())
        finally:
            session.close()

    def test_real_export_session_close_does_not_publish_waiting_plan(self):
        script = self.project / 'synthetic-waiting-session.py'
        script.write_text("""import json,sys
from pathlib import Path
print(json.dumps({'status':'validated'}),flush=True)
if sys.stdin.readline():
 Path('synthetic-published').write_text('SYNTHETIC',encoding='utf-8')
""", encoding='utf-8')
        session = _HistoryExportSession([sys.executable, '-I', str(script)], self.project)
        try:
            self.assertEqual(json.loads(session.start().stdout)['status'], 'validated')
        finally:
            session.close()
        self.assertIsNotNone(session.child.poll())
        self.assertFalse((self.project / 'synthetic-published').exists())


if __name__ == '__main__':
    unittest.main()
