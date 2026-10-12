"""daily-release-v1 fault tests; all stores/jobs/sources are temporary fixtures."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

from scripts import release_daily as daily
from tests import test_release_snapshot as fixture


class DailyReleaseTests(unittest.TestCase):
    def setUp(self):
        fixture.ReleaseTests.setUp(self)

    def make_capture(self, partial=False):
        fixture.ReleaseTests.make_capture(self, partial)

    def prepare(self, **kwargs):
        return daily.prepare(self.project, self.snapshot, self.sha, self.job['shop_id'], self.workspace, **kwargs)

    def images(self, *, bad_sha=False, wrong_url=False, first_only=False):
        archive = self.root / 'new_images.zip'
        snap = json.loads(self.snapshot.read_text(encoding='utf-8'))
        manifest = []
        with zipfile.ZipFile(archive, 'w') as zipped:
            zipped.writestr('new.png', fixture.PNG)
            for row in snap['rows'][:1] if first_only else snap['rows']:
                manifest.append({'viewOrder': row['viewOrder'], 'originalImageUrl': 'https://example.invalid/wrong.png' if wrong_url else row['imageUrl'],
                                 'archivePath': 'new.png', 'sha256': '0' * 64 if bad_sha else daily.helpers.hashlib.sha256(fixture.PNG).hexdigest()})
            zipped.writestr('manifest.json', json.dumps({'items': manifest}))
        return archive

    def assert_unpublished(self, before):
        self.assertEqual(before, daily.db_hashes(self.project))
        self.assertFalse((self.workspace / 'committed.json').exists())
        self.assertFalse((self.workspace / 'finished.json').exists())

    def test_prepare_has_no_backup_rehearsal_or_business_database_write(self):
        before, rows = daily.db_hashes(self.project), daily.row_baseline(self.project)
        original, actions = daily.worker, []
        def record(project, action, payload):
            actions.append(action)
            self.assertNotIn(action, ('import_only', 'import_validate', 'validate_run', 'finish'))
            return original(project, action, payload)
        with patch.object(daily, 'worker', side_effect=record), patch.object(daily.helpers, 'verify_backup', side_effect=AssertionError('No backup')):
            prepared = self.prepare(image_archive=self.images())
        self.assertEqual('daily-release-v1', prepared['protocol'])
        self.assertFalse(prepared['per_capture_backup_created'])
        self.assertFalse(prepared['rehearsal_performed'])
        self.assertNotIn('backup_manifest', prepared)
        self.assertNotIn('rehearsal', prepared)
        self.assertEqual(before, daily.db_hashes(self.project))
        self.assertEqual(rows, daily.row_baseline(self.project))
        self.assertFalse(any(path.suffix == '.sqlite3' for path in self.workspace.rglob('*')))
        self.assertEqual(['capture_check', 'bundle_check', 'find_run'], actions)

    def test_complete_append_preserves_history_and_finished_service_contract(self):
        before, state = daily.row_baseline(self.project), daily.public_state(self.project)
        original_source = {p.name: p.read_bytes() for p in self.old_sources.glob('old*.json')}
        prepared = self.prepare(image_archive=self.images())
        self.assertEqual('preflight_passed', daily.apply(self.workspace, self.job['job_id'])['status'])
        original, actions = daily.worker, []
        def record(project, action, payload):
            actions.append(action)
            return original(project, action, payload)
        with patch.object(daily, 'worker', side_effect=record):
            result = daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertEqual('finished', result['status'])
        self.assertEqual(2, result['new_run']['cards'])
        self.assertEqual(2, result['new_run']['image_refs'])
        self.assertEqual('complete', result['journal']['journal_status'])
        self.assertTrue(all(daily.helpers.preserved(before, daily.row_baseline(self.project)).values()))
        self.assertEqual(state, daily.public_state(self.project))
        self.assertEqual(original_source, {p.name: p.read_bytes() for p in self.old_sources.glob('old*.json')})
        self.assertEqual(1, actions.count('import_validate'))
        self.assertNotIn('validate_run', actions, 'Same-call actual DB-bound full audit is sufficient')
        self.assertNotIn('same_process_validation', daily.read(self.workspace / 'committed.json')['validation'])
        source = Path(result['source_directory'])
        self.assertEqual(self.project / prepared['source_relative'], source)
        self.assertEqual(self.snapshot.read_bytes(), (source / 'snapshot.json').read_bytes())
        self.assertFalse((source / 'session.json').exists())
        # The existing service gate accepts this protocol's public finished fields.
        collect_id = 'collect_' + '0' * 32
        fixture.write(self.project / 'state/local_collection' / collect_id / 'request.json',
                      {'kind': 'shop', 'capture': {'job_id': self.job['job_id']}})
        summary = fixture.project_call(self.project,
            'from pdd_monitor.collection_service import verify_shop_release;print(json.dumps(verify_shop_release(project,payload["job"],payload["result"])))',
            {'job': {'id': collect_id, 'kind': 'shop', 'shop_id': self.job['shop_id']},
             'result': {'status': 'complete', 'capture_job_id': self.job['job_id'], 'receipt': result,
                        'image_summary': {'total': 2, 'saved': 2, 'missing': 0, 'status': 'complete'}}})
        self.assertTrue(summary)
        self.assertEqual(2, summary['saved'])
        hashes = daily.db_hashes(self.project)
        self.assertEqual('already_finished', daily.apply(self.workspace, self.job['job_id'], execute=True)['status'])
        self.assertEqual(hashes, daily.db_hashes(self.project))

    def test_partial_capture_keeps_its_truth_and_missing_images(self):
        self.make_capture(partial=True)
        self.prepare(image_archive=self.images(first_only=True))
        result = daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertEqual('partial', result['snapshot_status'])
        self.assertEqual('partial', result['journal']['journal_status'])
        self.assertEqual(1, result['new_run']['image_refs'])
        self.assertEqual(2, result['new_run']['cards'])

    def test_wrong_shop_is_refused_before_preparation(self):
        before = daily.db_hashes(self.project)
        with self.assertRaises(daily.ReleaseError):
            daily.prepare(self.project, self.snapshot, self.sha, 'shop_' + '0' * 24, self.workspace)
        self.assert_unpublished(before)
        self.assertFalse((self.workspace / 'prepared.json').exists())

    def test_coverage_count_drop_keeps_existing_gate(self):
        original = daily.worker
        def drop(project, action, payload):
            result = original(project, action, payload)
            if action == 'capture_check':
                result.update(ready_for_rehearsal=False, coverage_drop_requires_review=True)
            return result
        before = daily.db_hashes(self.project)
        with patch.object(daily, 'worker', side_effect=drop), self.assertRaisesRegex(daily.ReleaseError, 'coverage-drop'):
            self.prepare()
        self.assert_unpublished(before)

    def test_image_sha_and_original_source_binding_must_pass_before_ready(self):
        before = daily.db_hashes(self.project)
        for index, options in enumerate(({'bad_sha': True}, {'wrong_url': True})):
            self.workspace = self.root / ('bad_images_' + str(index))
            with self.subTest(options=options), self.assertRaises(daily.ReleaseError):
                self.prepare(image_archive=self.images(**options))
            self.assert_unpublished(before)
            self.assertFalse((self.workspace / 'prepared.json').exists())

    def test_sealed_input_changed_is_refused_before_import(self):
        self.prepare(image_archive=self.images())
        before = daily.db_hashes(self.project)
        self.snapshot.write_bytes(self.snapshot.read_bytes() + b' ')
        with self.assertRaisesRegex(daily.ReleaseError, 'Sealed source changed'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)

    def test_local_image_bundle_copy_changed_is_refused_before_import(self):
        self.prepare(image_archive=self.images())
        before = daily.db_hashes(self.project)
        target = self.workspace / 'inputs/import_bundle/images.zip'
        target.write_bytes(target.read_bytes() + b' ')
        with self.assertRaisesRegex(daily.ReleaseError, 'Prepared input copy changed'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)

    def test_protected_code_schema_and_fixed_state_changes_are_refused(self):
        self.prepare()
        before = daily.db_hashes(self.project)
        for target in (self.project / 'schema.sql', self.project / 'pdd_monitor/store.py', self.project / 'state/new_arrivals/fixed.json'):
            previous = target.read_bytes()
            try:
                target.write_bytes(previous + b' ')
                with self.subTest(target=target), self.assertRaisesRegex(daily.ReleaseError, 'Protected business state'):
                    daily.apply(self.workspace, self.job['job_id'], execute=True)
                self.assert_unpublished(before)
            finally:
                target.write_bytes(previous)

    def test_controller_change_invalidates_prepared_release(self):
        self.prepare()
        before, changed = daily.db_hashes(self.project), daily.controllers()
        changed['daily']['sha256'] = '0' * 64
        with patch.object(daily, 'controllers', return_value=changed), self.assertRaisesRegex(daily.ReleaseError, 'controller changed'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)

    def test_plan_number_tamper_is_recomputed_from_raw_inputs(self):
        self.prepare(image_archive=self.images())
        prepared = daily.read(self.workspace / 'prepared.json')
        plan_path = self.workspace / prepared['attempt'] / 'plan.json'
        plan = daily.read(plan_path)
        plan['new_counts']['observations'] -= 1
        fixture.write(plan_path, plan)
        prepared['input_plan'] = daily.fingerprint(plan_path)
        fixture.write(self.workspace / 'prepared.json', prepared)
        before = daily.db_hashes(self.project)
        with self.assertRaisesRegex(daily.ReleaseError, 'independently computed import plan'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)

    def test_database_write_after_prepare_is_not_adopted(self):
        self.prepare()
        fixture.project_call(self.project, 'from pdd_monitor.store import connect;con=connect(project/"data");con.execute("UPDATE shops SET shop_name=shop_name||\'changed\'");con.close();print(json.dumps(True))')
        before = daily.db_hashes(self.project)
        with self.assertRaisesRegex(daily.ReleaseError, 'Business databases changed'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)

    def test_another_job_cannot_finish_this_release(self):
        self.prepare()
        before = daily.db_hashes(self.project)
        with self.assertRaises(daily.ReleaseError):
            daily.apply(self.workspace, 'capture_' + '0' * 32, execute=True)
        self.assert_unpublished(before)

    def test_failure_before_transaction_is_retryable_without_new_run(self):
        self.prepare(image_archive=self.images())
        before = daily.db_hashes(self.project)
        original = daily.worker
        def fail(project, action, payload):
            if action == 'import_validate':
                raise daily.ReleaseError('synthetic before transaction')
            return original(project, action, payload)
        with patch.object(daily, 'worker', side_effect=fail), self.assertRaisesRegex(daily.ReleaseError, 'before transaction'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)
        self.assertTrue((self.workspace / 'commit_intent.json').exists())
        self.assertEqual('finished', daily.apply(self.workspace, self.job['job_id'], execute=True)['status'])

    def test_actual_sqlite_failure_inside_attached_transaction_rolls_back_both_files(self):
        fixture.project_call(self.project,
            'from pdd_monitor.store import connect;con=connect(project/"data");'
            'con.execute("CREATE TRIGGER synthetic_reject_capture BEFORE INSERT ON observations '
            'WHEN NEW.title LIKE \'SYNTHETIC NEW CARD%\' BEGIN SELECT RAISE(ABORT,\'synthetic transaction failure\'); END");'
            'con.close();print(json.dumps(True))')
        prepared = self.prepare(image_archive=self.images())
        before, rows = daily.db_hashes(self.project), daily.row_baseline(self.project)
        with self.assertRaisesRegex(daily.ReleaseError, 'import_validate'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)
        self.assertEqual(rows, daily.row_baseline(self.project))
        self.assertFalse(daily.worker(self.project, 'find_run', {'run_id': prepared['run_id']}))

    def test_interruption_after_transaction_recovers_without_second_import(self):
        self.prepare(image_archive=self.images())
        original = daily.worker
        def interrupt(project, action, payload):
            result = original(project, action, payload)
            if action == 'import_validate':
                raise daily.ReleaseError('synthetic interruption after commit before receipt')
            return result
        with patch.object(daily, 'worker', side_effect=interrupt), self.assertRaisesRegex(daily.ReleaseError, 'after commit'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        after = daily.db_hashes(self.project)
        self.assertFalse((self.workspace / 'committed.json').exists())
        actions = []
        def recovery(project, action, payload):
            actions.append(action)
            self.assertNotEqual('import_validate', action)
            return original(project, action, payload)
        with patch.object(daily, 'worker', side_effect=recovery):
            result = daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertEqual('finished', result['status'])
        self.assertIn('validate_run', actions)
        self.assertEqual(after, daily.db_hashes(self.project))

    def test_finish_failure_after_commit_recovers_exact_job_and_run(self):
        prepared = self.prepare(image_archive=self.images())
        original = daily.worker
        def fail_finish(project, action, payload):
            if action == 'finish':
                raise daily.ReleaseError('synthetic finish unavailable')
            return original(project, action, payload)
        with patch.object(daily, 'worker', side_effect=fail_finish), self.assertRaisesRegex(daily.ReleaseError, 'finish unavailable'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        after = daily.db_hashes(self.project)
        self.assertTrue((self.workspace / 'committed.json').exists())
        result = daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertEqual(prepared['run_id'], result['run_id'])
        self.assertEqual(self.job['job_id'], result['journal']['job_id'])
        self.assertEqual(after, daily.db_hashes(self.project))

    def test_old_rows_or_images_modified_after_import_cannot_be_finished(self):
        self.prepare(image_archive=self.images())
        original = daily.worker
        def mutate_history(project, action, payload):
            result = original(project, action, payload)
            if action == 'import_validate':
                fixture.project_call(self.project, 'from pdd_monitor.store import connect;con=connect(project/"data");con.execute("UPDATE observations SET title=\'SYNTHETIC TAMPER\' WHERE observation_id=1");con.close();print(json.dumps(True))')
            return result
        with patch.object(daily, 'worker', side_effect=mutate_history), self.assertRaisesRegex(daily.ReleaseError, 'binding changed'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertFalse((self.workspace / 'finished.json').exists())
        with self.assertRaises(daily.ReleaseError):
            daily.apply(self.workspace, self.job['job_id'], execute=True)

    def test_same_call_failed_validation_cannot_pass(self):
        self.prepare(image_archive=self.images())
        original = daily.worker
        def failed_report(project, action, payload):
            result = original(project, action, payload)
            if action == 'import_validate':
                result['global_validation']['ok'] = False
            return result
        with patch.object(daily, 'worker', side_effect=failed_report), self.assertRaisesRegex(daily.ReleaseError, 'complete validation'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertFalse((self.workspace / 'finished.json').exists())
        self.assertEqual('finished', daily.apply(self.workspace, self.job['job_id'], execute=True)['status'])

    def test_same_call_forged_additional_records_are_rejected(self):
        self.prepare(image_archive=self.images())
        original = daily.worker
        def extra_count(project, action, payload):
            result = original(project, action, payload)
            if action == 'import_validate':
                result['same_process_validation']['row_baseline']['validation_runs']['count'] += 1
            return result
        with patch.object(daily, 'worker', side_effect=extra_count), self.assertRaisesRegex(daily.ReleaseError, 'unexpected records'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertFalse((self.workspace / 'finished.json').exists())
        self.assertEqual('finished', daily.apply(self.workspace, self.job['job_id'], execute=True)['status'])

    def test_cli_apply_without_execute_is_read_only(self):
        self.prepare(image_archive=self.images())
        before = daily.db_hashes(self.project)
        completed = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(Path(daily.__file__)), 'apply',
                                    '--workspace', str(self.workspace), '--job-id', self.job['job_id']],
                                   text=True, encoding='utf-8', capture_output=True)
        self.assertEqual(0, completed.returncode, completed.stdout)
        self.assertFalse(json.loads(completed.stdout)['production_writes'])
        self.assert_unpublished(before)
        self.assertFalse((self.workspace / 'commit_intent.json').exists())

    def test_old_protocol_receipt_cannot_be_reinterpreted_as_daily(self):
        self.prepare()
        prepared = daily.read(self.workspace / 'prepared.json')
        prepared.pop('protocol')
        fixture.write(self.workspace / 'prepared.json', prepared)
        before = daily.db_hashes(self.project)
        with self.assertRaisesRegex(daily.ReleaseError, 'Not a daily-release-v1'):
            daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assert_unpublished(before)


if __name__ == '__main__':
    unittest.main()
