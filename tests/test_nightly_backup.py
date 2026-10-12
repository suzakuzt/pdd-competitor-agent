"""Only temporary synthetic projects; no production data or credentials opened."""
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tarfile
import threading
import unittest
from unittest.mock import patch

from scripts import backup_store, nightly_backup as nightly
from pdd_monitor.project_maintenance import maintenance_lock
from tests import test_backup_store as fixtures


def public_confirmation():
    return {'schema_version': 1, 'kind': 'explicit_partial_publication_confirmation',
            'job_id': 'capture_' + '1' * 32, 'attempt_id': 'attempt_' + '2' * 32,
            'shop_id': 'shop_' + '3' * 24, 'snapshot_sha256': 'a' * 64,
            'local_collection_job_id': 'collect_' + '4' * 32,
            'captured_card_count': 7, 'stop_reason': 'storefront_load_timeout',
            'review_note': 'Synthetic explicit user confirmation',
            'reviewed_at': '2026-10-01T12:00:00+08:00', 'session_sha256': 'b' * 64,
            'request_sha256': 'c' * 64, 'confirmed_by_user': True}


class FakeRepository:
    archives = {}
    mutate = None
    restore_tamper = False
    authenticated = True
    no_snapshot = False

    def __init__(self, project, archive_root):
        self.project = Path(project)
        self.repo = archive_root / 'repository'
        self.state = self.project / 'runtime/fake-nightly-state'
        self.state.mkdir(parents=True, exist_ok=True)

    def initialize(self):
        self.repo.mkdir(parents=True, exist_ok=True)
        (self.repo / 'config').write_bytes(b'SYNTHETIC CONFIG; NOT A REAL CREDENTIAL')
        return self.repository_id()

    def repository_id(self):
        if not self.authenticated:
            raise ValueError('SYNTHETIC AUTH FAILURE')
        return 'b' * 64

    def run(self, *args):
        if args[0] == 'backup':
            self.assert_backup_args = args
            names = Path(args[-1]).read_bytes().decode('utf-8').rstrip('\0').split('\0')
            sid = f'{len(self.archives) + 1:064x}'
            self.archives[sid] = {name: (self.project / name).read_bytes() for name in names}
            if self.mutate:
                self.mutate(self.project)
            return {'message_type': 'summary', **({} if self.no_snapshot else {'snapshot_id': sid})}
        if args[:2] == ('ls', '--long'):
            sid = args[2]
            return [{'struct_type': 'snapshot', 'id': sid, 'tree': 'c' * 64}, *[
                {'struct_type': 'node', 'type': 'file', 'path': '/' + name, 'size': len(data)}
                for name, data in self.archives[sid].items()]]
        raise AssertionError(args)

    def restore(self, snapshot, output, *, paired_only):
        assert paired_only is False
        for name, data in self.archives[snapshot].items():
            path = output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        if self.restore_tamper:
            (output / 'schema.sql').write_bytes(b'CORRUPTED SYNTHETIC RESTORE')


def tar_bytes(files, *, extra=None):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        if extra is not None:
            name, data, kind = extra
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.type = kind
            archive.addfile(member, io.BytesIO(data))
    return stream.getvalue()


class NightlyTests(unittest.TestCase):
    def setUp(self):
        fixtures.BackupAcceptance.setUp(self)
        self.destination = self.root / 'external-backups'
        self.policy = {'schema': 'pdd-backup-policy-v2', 'mode': 'daily', 'time': '23:00',
                       'timezone': 'Asia/Shanghai', 'destination': str(self.destination)}
        self.at = datetime.fromisoformat('2026-10-08T15:00:00+00:00')
        self.state = self.project / 'state'
        (self.state / 'sku/latest').mkdir(parents=True)
        (self.state / 'sku/latest/product.json').write_text('{"price":4.5,"image":"test-image"}', encoding='utf-8')
        (self.state / 'competitors').mkdir()
        (self.state / 'competitors/targets.json').write_text('{"targets":["SYNTHETIC"]}', encoding='utf-8')
        (self.state / 'local_collection').mkdir()
        (self.state / 'local_collection/settings.json').write_text('{"jobs":[]}', encoding='utf-8')
        FakeRepository.archives = {}
        FakeRepository.mutate = None
        FakeRepository.restore_tamper = FakeRepository.no_snapshot = False
        FakeRepository.authenticated = True
        self.stream_calls = 0
        def verify(repo, snapshot, files):
            self.stream_calls += 1
            return nightly._verify_tar(io.BytesIO(tar_bytes(repo.archives[snapshot])), files)
        self.stream_patch = patch.object(nightly, '_verify_stream', side_effect=verify)
        self.stream_patch.start()
        self.addCleanup(self.stream_patch.stop)

    def run_backup(self, **kwargs):
        return nightly.run_due(self.project, self.at, policy=self.policy, backend_factory=FakeRepository, **kwargs)

    def test_2300_boundary_and_latest_missed_date_catchup(self):
        before = nightly.check_due(self.project, '2026-10-08T14:59:59Z', self.policy)
        after = nightly.check_due(self.project, '2026-10-08T15:00:00Z', self.policy)
        self.assertEqual(before['business_date'], '2026-10-07')
        self.assertEqual(after['business_date'], '2026-10-08')
        self.assertEqual(before['status'], 'due')
        morning = nightly.check_due(self.project, '2026-10-15T02:00:00Z', self.policy)
        self.assertEqual(morning['business_date'], '2026-10-14')
        self.assertFalse(self.destination.exists(), 'Check-only must not create or archive anything')

    def test_activation_avoids_initial_daytime_full_backup(self):
        self.policy['activated_at'] = '2026-10-08T02:00:00Z'
        result = nightly.check_due(self.project, '2026-10-08T03:00:00Z', self.policy)
        self.assertEqual(result['status'], 'not_due')
        self.assertEqual(nightly.check_due(self.project, self.at, self.policy)['status'], 'due')

    def test_default_and_legacy_policy_never_runs_daily(self):
        self.assertEqual(nightly.check_due(self.project, self.at)['status'], 'not_due')
        result = nightly.run_due(self.project, self.at)
        self.assertEqual(result['status'], 'not_due')
        self.assertEqual(FakeRepository.archives, {})

    def test_complete_public_scope_independent_restore_and_day_dedup(self):
        result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        output = Path(result['output_path'])
        manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertTrue(manifest['archive_content']['all_files_sha256_match'])
        self.assertTrue(manifest['restore_validation_ok'])
        self.assertTrue(manifest['source_unchanged'])
        self.assertIn('state/sku/latest/product.json', manifest['files'])
        self.assertIn('state/competitors/targets.json', manifest['files'])
        self.assertEqual((self.state / 'sku/latest/product.json').read_bytes(),
                         (output / 'restored/state/sku/latest/product.json').read_bytes())
        self.assertEqual(backup_store._inventory(self.project), backup_store._inventory(output / 'restored'))
        self.assertFalse((output / 'INCOMPLETE.json').exists())
        self.assertEqual(self.stream_calls, 1)
        second = self.run_backup()
        self.assertEqual(second['status'], 'unchanged')
        self.assertEqual(self.stream_calls, 1)
        self.assertEqual(len(FakeRepository.archives), 1)

    def test_public_attempt_history_saved_but_private_owner_never_opened(self):
        base = self.state / 'capture_jobs/one'
        base.mkdir(parents=True)
        (base / 'owner.private.json').write_bytes(b'NEVER OPEN THIS SYNTHETIC SECRET')
        (base / 'job.json').write_text('{"attempt_id":"old","status":"complete"}', encoding='utf-8')
        original_open = Path.open
        def refuse_private(path, *args, **kwargs):
            if 'owner.private' in str(path):
                raise AssertionError('Attempted private read')
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', refuse_private):
            result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        manifest = json.loads((Path(result['output_path']) / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['excluded']['state/capture_jobs/one/owner.private.json'], 'private_path')
        self.assertIn('state/capture_jobs/one/job.json', manifest['files'])
        self.assertFalse(any('owner.private' in name for name in FakeRepository.archives[result['snapshot_id']]))

    def test_secret_field_in_unexpected_public_json_refuses_success(self):
        (self.state / 'accidental.json').write_text('{"access_token":"SYNTHETIC"}', encoding='utf-8')
        result = self.run_backup()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(FakeRepository.archives, {})
        self.assertFalse((Path(result['output_path']) / 'manifest.json').exists())
        self.assertEqual(result['failure_stage'], 'inventory_before')
        self.assertEqual(result['failure_code'], 'public_secret_field')
        self.assertIn('elapsed_seconds', result['timings'])

    def test_public_partial_confirmation_remains_in_complete_archive_and_restore(self):
        path = self.state / 'collection_attempts/public-receipt.json'
        path.parent.mkdir(parents=True)
        value = {'status': 'partial', 'evidence': {'authorization': public_confirmation()},
                 'events': [{'payload': {'authorization': public_confirmation()}}]}
        path.write_text(json.dumps(value), encoding='utf-8')
        original = path.read_bytes()
        result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        self.assertEqual(FakeRepository.archives[result['snapshot_id']][
            'state/collection_attempts/public-receipt.json'], original)
        self.assertEqual((Path(result['output_path']) / 'restored/state/collection_attempts/public-receipt.json').read_bytes(), original)

    def test_failure_diagnostics_do_not_copy_exception_text_or_paths(self):
        sentinel = 'SYNTHETIC_PRIVATE_VALUE_C:/not-a-real-credential'
        with patch.object(nightly, '_archive', side_effect=RuntimeError(sentinel)):
            result = self.run_backup()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['failure_stage'], 'archive_write')
        self.assertEqual(result['failure_code'], 'unexpected_exception')
        self.assertNotIn(sentinel, json.dumps(result))
        receipt = json.loads(Path(result['receipt_path']).read_text(encoding='utf-8'))
        self.assertEqual(receipt['failure_stage'], 'archive_write')
        self.assertNotIn(sentinel, json.dumps(receipt))

    def test_failed_restore_is_retained_and_next_poll_can_retry(self):
        FakeRepository.restore_tamper = True
        first = self.run_backup()
        self.assertEqual(first['status'], 'failed', first)
        self.assertEqual(first['failure_stage'], 'restore_inventory')
        self.assertEqual(first['failure_code'], 'verification_guard_failed')
        output = Path(first['output_path'])
        self.assertTrue((output / 'INCOMPLETE.json').exists())
        self.assertFalse((output / 'manifest.json').exists())
        self.assertFalse((self.project / nightly.STATE / 'success/2026-10-08.json').exists())
        FakeRepository.restore_tamper = False
        second = self.run_backup()
        self.assertEqual(second['status'], 'succeeded', second)
        self.assertNotEqual(first['output_path'], second['output_path'])
        self.assertTrue(output.exists(), 'Failed evidence cannot be removed by retry')

    def test_source_state_mutation_or_new_member_has_no_success(self):
        FakeRepository.mutate = staticmethod(lambda project: (project / 'state/unplanned.json').write_text('{}'))
        result = self.run_backup()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse((Path(result['output_path']) / 'manifest.json').exists())

    def test_source_actual_bytes_changed_preserving_size_is_detected(self):
        FakeRepository.mutate = staticmethod(lambda project: (project / 'state/sku/latest/product.json').write_text(
            '{"price":8.5,"image":"test-image"}', encoding='utf-8'))
        result = self.run_backup()
        self.assertEqual(result['status'], 'failed', result)

    def test_own_busy_status_creation_during_first_backup_is_excluded(self):
        FakeRepository.mutate = staticmethod(lambda project: nightly._atomic(
            project / nightly.STATE / 'last_result.json', {'status':'deferred'}))
        result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        manifest = json.loads((Path(result['output_path']) / 'manifest.json').read_text())
        self.assertFalse(any(name.startswith(nightly.STATE + '/') for name in manifest['files']))

    def test_current_job_active_or_unknown_defers_without_archiving(self):
        for status in ('running', 'future_unknown_status'):
            (self.state / 'local_collection/settings.json').write_text(json.dumps({'jobs': [{'kind':'shop','status':status}]}))
            result = self.run_backup()
            self.assertEqual(result['status'], 'deferred', result)
            self.assertEqual(FakeRepository.archives, {})

    def test_terminal_job_historical_running_request_does_not_block(self):
        (self.state / 'local_collection/settings.json').write_text(json.dumps({'jobs': [
            {'kind':'shop','status':'complete','historical_request':{'status':'running','phase':'ready','operation':'old'}}]}))
        (self.state / 'legacy-request.json').write_text('{"phase":"prepared","operation":"historical"}')
        result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)

    def test_unknown_lock_is_not_stolen(self):
        lock = self.state / 'unknown.lock'
        lock.write_bytes(b'UNKNOWN OWNER')
        result = self.run_backup()
        self.assertEqual(result['status'], 'deferred')
        self.assertEqual(lock.read_bytes(), b'UNKNOWN OWNER')
        self.assertFalse(self.destination.exists())

    def test_idle_known_intake_lock_not_mistaken_for_live_operation(self):
        path = self.state / 'competitors/intakes/.intake.lock'
        path.parent.mkdir()
        path.write_bytes(b'0')
        self.assertEqual(nightly.busy_reasons(self.project), [])
        result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        self.assertEqual(path.read_bytes(), b'0')

    def test_occupied_known_intake_lock_defers_without_stealing(self):
        path = self.state / 'competitors/intakes/.intake.lock'
        path.parent.mkdir()
        path.write_bytes(b'0')
        with nightly._existing_lock(path):
            result = self.run_backup()
        self.assertEqual(result['status'], 'deferred')
        self.assertEqual(FakeRepository.archives, {})
        self.assertEqual(path.read_bytes(), b'0')

    def test_project_gate_defers_while_other_thread_collects(self):
        ready, release = threading.Event(), threading.Event()
        def owner():
            with maintenance_lock(self.project):
                ready.set()
                release.wait(10)
        thread = threading.Thread(target=owner)
        thread.start()
        self.assertTrue(ready.wait(3))
        try:
            result = self.run_backup()
            self.assertEqual(result['status'], 'deferred', result)
            self.assertFalse(self.destination.exists())
        finally:
            release.set()
            thread.join(3)

    def test_database_sidecar_never_removed_or_treated_as_completed(self):
        sidecar = self.project / 'data/monitor.sqlite3-journal'
        sidecar.write_bytes(b'UNKNOWN SQLITE RECOVERY STATE')
        result = self.run_backup()
        self.assertEqual(result['status'], 'deferred')
        self.assertTrue(sidecar.exists())

    def test_private_authoritative_journal_only_selects_public_status_columns(self):
        directory = self.state / 'collection_attempts'
        directory.mkdir()
        with sqlite3.connect(directory / 'journal.sqlite3') as connection:
            connection.executescript("CREATE TABLE active_lock(attempt_id TEXT, owner_token TEXT); "
                                     "CREATE TABLE attempts(attempt_id TEXT, status TEXT);")
            connection.execute("INSERT INTO attempts VALUES ('past','complete')")
        connection.close()
        (directory / 'past.json').write_text('{"attempt_id":"past","status":"complete"}')
        result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        files = FakeRepository.archives[result['snapshot_id']]
        self.assertNotIn('state/collection_attempts/journal.sqlite3', files)
        self.assertIn('state/collection_attempts/past.json', files)

    def test_expired_owner_lease_still_defers_without_reading_token(self):
        directory = self.state / 'collection_attempts'
        directory.mkdir()
        with sqlite3.connect(directory / 'journal.sqlite3') as connection:
            connection.executescript("CREATE TABLE active_lock(attempt_id TEXT, owner_token TEXT); "
                                     "CREATE TABLE attempts(attempt_id TEXT, status TEXT);")
            connection.execute("INSERT INTO active_lock(attempt_id) VALUES ('unknown')")
        connection.close()
        result = self.run_backup()
        self.assertEqual(result['status'], 'deferred')
        self.assertIn('unreleased_collection_lease', result['busy_reasons'])

    def test_snapshot_exact_id_is_required(self):
        FakeRepository.no_snapshot = True
        result = self.run_backup()
        self.assertEqual(result['status'], 'failed', result)
        self.assertEqual(self.stream_calls, 0)

    def test_authentication_failure_never_creates_ready_manifest(self):
        FakeRepository.authenticated = False
        result = self.run_backup()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse((Path(result['output_path']) / 'manifest.json').exists())

    def test_corrupted_success_manifest_cannot_suppress_retry(self):
        result = self.run_backup()
        manifest = Path(result['output_path']) / 'manifest.json'
        manifest.write_text('{}')
        with self.assertRaises(nightly.NightlyBackupError):
            nightly.check_due(self.project, self.at, self.policy)

    def test_run_now_is_explicit_but_keeps_busy_and_validation_guards(self):
        self.policy['activated_at'] = '2026-10-08T02:00:00Z'
        self.at = datetime.fromisoformat('2026-10-08T03:00:00+00:00')
        self.assertEqual(self.run_backup()['status'], 'not_due')
        result = self.run_backup(run_now=True)
        self.assertEqual(result['status'], 'succeeded', result)
        self.assertTrue(result['explicit_run_now'])
        self.assertEqual(result['business_date'], '2026-10-08')
        self.assertFalse((self.project / nightly.STATE / 'success/2026-10-08.json').exists())
        evening = nightly.check_due(self.project, '2026-10-08T15:00:00Z', self.policy)
        self.assertEqual(evening['status'], 'due', 'Daytime drill cannot suppress 23:00 backup')

    def test_failed_or_incomplete_temporary_file_defers_without_deletion(self):
        unfinished = self.state / 'unfinished.json.tmp'
        unfinished.write_text('{"unfinished":true}')
        result = self.run_backup()
        self.assertEqual(result['status'], 'deferred')
        self.assertIn('uncommitted_public_file', result['busy_reasons'])
        self.assertTrue(unfinished.exists())
        self.assertEqual(FakeRepository.archives, {})

    def test_exact_terminal_crash_progress_draft_excluded_without_open_or_delete(self):
        identity = 'collect_' + 'a' * 32
        (self.state / 'local_collection/settings.json').write_text(json.dumps({'jobs': [
            {'id':identity,'kind':'shop','status':'failed','host_attempt_open':False,
             'host_status_unavailable':False}]}))
        draft = self.state / 'local_collection' / identity / 'progress.json.tmp'
        draft.parent.mkdir()
        draft.write_bytes(b'NEVER OPEN UNCOMMITTED DIAGNOSTIC; POSSIBLE SECRET')
        original_open = Path.open
        def refuse_draft(path, *args, **kwargs):
            if path == draft:
                raise AssertionError('Draft contents must not be read')
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', refuse_draft):
            result = self.run_backup()
        self.assertEqual(result['status'], 'succeeded', result)
        manifest = json.loads((Path(result['output_path']) / 'manifest.json').read_text())
        relative = draft.relative_to(self.project).as_posix()
        self.assertEqual(manifest['excluded'][relative], 'historical_terminal_progress_diagnostic')
        self.assertNotIn(relative, manifest['files'])
        self.assertEqual(draft.read_bytes(), b'NEVER OPEN UNCOMMITTED DIAGNOSTIC; POSSIBLE SECRET')

    def test_progress_draft_live_unknown_duplicate_or_host_owned_job_still_defers(self):
        identity = 'collect_' + 'b' * 32
        draft = self.state / 'local_collection' / identity / 'progress.json.tmp'
        draft.parent.mkdir()
        draft.write_bytes(b'PRESERVE UNCOMMITTED DRAFT')
        cases = [[], [{'id':identity,'kind':'shop','status':'running'}],
                 [{'id':identity,'kind':'shop','status':'future_unknown'}],
                 [{'id':identity,'kind':'shop','status':'failed','host_attempt_open':True}],
                 [{'id':identity,'kind':'shop','status':'failed','host_status_unavailable':True}],
                 [{'id':identity,'kind':'shop','status':'failed'}] * 2]
        for jobs in cases:
            with self.subTest(jobs=jobs):
                (self.state / 'local_collection/settings.json').write_text(json.dumps({'jobs':jobs}))
                result = self.run_backup()
                self.assertEqual(result['status'], 'deferred', result)
                self.assertEqual(FakeRepository.archives, {})
                self.assertTrue(draft.exists())

    def test_terminal_job_does_not_waive_other_drafts_or_source_temp(self):
        identity = 'collect_' + 'c' * 32
        (self.state / 'local_collection/settings.json').write_text(json.dumps({'jobs': [
            {'id':identity,'kind':'shop','status':'complete'}]}))
        for relative in ('state/local_collection/' + identity + '/settings.json.tmp',
                         'sources/' + identity + '/progress.json.tmp',
                         'state/local_collection/' + identity + '/progress.json.part'):
            with self.subTest(relative=relative):
                path = self.project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'PRESERVE OTHER DRAFT')
                result = self.run_backup()
                self.assertEqual(result['status'], 'deferred', result)
                with self.assertRaises(nightly.NightlyBackupError):
                    nightly.inventory(self.project)
                path.unlink()

    def test_unsealed_current_capture_session_defers(self):
        path = self.project / 'sources/capture_current/session.json'
        path.parent.mkdir()
        path.write_text('{"sessionId":"current","phase":"running"}')
        result = self.run_backup()
        self.assertEqual(result['status'], 'deferred')
        self.assertIn('unsealed_source_session', result['busy_reasons'])

    def test_terminal_session_keeps_historical_operation_without_false_busy(self):
        path = self.project / 'sources/capture_past/session.json'
        path.parent.mkdir()
        path.write_text('{"sessionId":"past","phase":"failed","operation":"old-diagnostic"}')
        self.assertEqual(self.run_backup()['status'], 'succeeded')

    def test_validation_mutation_refuses_success(self):
        real_load = backup_store._load_validator
        def mutating(root):
            validate, digest = real_load(root)
            def changed(directory):
                result = validate(directory)
                (root / 'state/sku/latest/product.json').write_text('{}')
                return result
            return changed, digest
        with patch.object(backup_store, '_load_validator', side_effect=mutating):
            result = self.run_backup()
        self.assertEqual(result['status'], 'failed', result)
        self.assertFalse((Path(result['output_path']) / 'manifest.json').exists())

    def test_snapshot_time_is_sampled_before_inventory_not_at_completion(self):
        clock = [self.at]
        original_moment = nightly._moment
        def moment(value=None):
            return clock[0] if value is None else original_moment(value)
        def slow_archive(repo, snapshot, files):
            clock[0] += timedelta(minutes=5)
            return nightly._verify_tar(io.BytesIO(tar_bytes(repo.archives[snapshot])), files)
        with patch.object(nightly, '_moment', side_effect=moment), \
                patch.object(nightly, '_verify_stream', side_effect=slow_archive):
            result = nightly.run_due(self.project, policy=self.policy, backend_factory=FakeRepository)
        self.assertEqual(result['status'], 'succeeded', result)
        manifest = json.loads((Path(result['output_path']) / 'manifest.json').read_text())
        self.assertEqual(manifest['snapshot_started_at'], nightly._stamp(self.at))
        self.assertNotEqual(manifest['snapshot_started_at'], nightly._stamp(clock[0]))

    def test_check_only_cli_is_read_only_and_single_json(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = nightly.main(['check-only', '--project', str(self.project)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue())['status'], 'not_due')
        self.assertFalse(self.destination.exists())

    def test_destination_inside_project_refused(self):
        self.policy['destination'] = str(self.project / 'backups')
        with self.assertRaises(nightly.NightlyBackupError):
            nightly.check_due(self.project, self.at, self.policy)


class ArchiveStreamTests(unittest.TestCase):
    def setUp(self):
        self.data = {'data/a': b'actual bytes', 'state/sku.json': b'{"sku":1}'}
        self.files = {name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                      for name, data in self.data.items()}

    def verify(self, payload):
        return nightly._verify_tar(io.BytesIO(payload), self.files)

    def test_full_authenticated_bytes_are_read(self):
        self.assertTrue(self.verify(tar_bytes(self.data))['all_files_sha256_match'])

    def test_truncated_file_stream_refused(self):
        with self.assertRaises(nightly.NightlyBackupError):
            self.verify(tar_bytes(self.data)[:520])

    def test_same_size_tamper_refused(self):
        data = {**self.data, 'data/a': b'corruptbytes'}
        with self.assertRaises(nightly.NightlyBackupError):
            self.verify(tar_bytes(data))

    def test_unsafe_duplicate_or_link_archive_member_refused(self):
        for member in (('../escape', b'x', tarfile.REGTYPE), ('data/a', b'actual bytes', tarfile.REGTYPE),
                       ('link', b'', tarfile.SYMTYPE)):
            with self.subTest(member=member[0]):
                with self.assertRaises(nightly.NightlyBackupError):
                    self.verify(tar_bytes(self.data, extra=member))

    def test_extra_or_missing_file_refused(self):
        for data in ({'data/a': self.data['data/a']}, {**self.data, 'extra': b'x'}):
            with self.assertRaises(nightly.NightlyBackupError):
                self.verify(tar_bytes(data))

    def test_authenticated_process_failure_refused_and_drained(self):
        class Process:
            stdout = io.BytesIO(tar_bytes(self.data))
            def wait(self, timeout=None): return 7
            def poll(self): return 7
            def kill(self): raise AssertionError('Already exited')
        class Repo:
            project = Path.cwd()
            def command(self, *args): return ['SYNTHETIC'], {}
        with patch.object(nightly.subprocess, 'Popen', return_value=Process()):
            with self.assertRaises(nightly.NightlyBackupError):
                nightly._verify_stream(Repo(), 'a' * 64, self.files)


class PublicConfirmationAndDiagnosticTests(unittest.TestCase):
    def reject(self, value):
        with self.assertRaises(nightly.NightlyBackupError) as caught:
            nightly._public_json(value)
        self.assertEqual(caught.exception.diagnostic_code, 'public_secret_field')

    def test_exact_schema_is_the_only_authorization_exception(self):
        nightly._public_json({'evidence': {'authorization': public_confirmation()}})
        for value in ('Bearer SYNTHETIC', {'token': 'SYNTHETIC'}, None,
                      {'kind': 'explicit_partial_publication_confirmation'}):
            with self.subTest(value_type=type(value).__name__):
                self.reject({'authorization': value})
        self.reject({'Authorization': public_confirmation()})

    def test_extra_fields_never_bypass_recursive_secret_checks(self):
        for key in ('owner_token', 'api_key', 'password', 'unexpected'):
            value = public_confirmation()
            value[key] = 'SYNTHETIC'
            with self.subTest(key=key):
                self.reject({'authorization': value})
        for key in ('owner_token', 'access-token', 'API_Key', 'Password', 'cookies'):
            with self.subTest(nested_key=key):
                self.reject({'authorization': public_confirmation(), 'other': [{key: 'SYNTHETIC'}]})

    def test_existing_public_schema_type_source_and_date_guards_are_retained(self):
        changes = [('schema_version', True), ('kind', 'other'),
                   ('confirmed_by_user', False), ('captured_card_count', True),
                   ('attempt_id', 'attempt_other'), ('shop_id', 'shop_other'),
                   ('job_id', 'capture_other'), ('local_collection_job_id', 'collect_other'),
                   ('snapshot_sha256', 'invalid'), ('session_sha256', 'invalid'),
                   ('request_sha256', 'invalid'), ('review_note', {'token': 'SYNTHETIC'}),
                   ('reviewed_at', (datetime.now(timezone.utc) + timedelta(days=1)).isoformat())]
        for key, replacement in changes:
            value = public_confirmation()
            value[key] = replacement
            with self.subTest(key=key):
                self.reject({'authorization': value})

    def test_diagnostic_values_are_allowlisted_and_numeric_only(self):
        error = RuntimeError('SYNTHETIC_PRIVATE_PATH_AND_TEXT')
        error.diagnostic_code = 'SYNTHETIC_PRIVATE_CODE'
        with patch.object(nightly.time, 'perf_counter', return_value=13.5):
            value = nightly._failure_diagnostics('SYNTHETIC_PRIVATE_STAGE', error,
                {'archive_seconds': 2.1, 'inventory_before_seconds': float('nan'),
                 'private_path': 'SYNTHETIC', 'content_read_seconds': True}, 10)
        self.assertEqual(value, {'failure_stage': 'unknown', 'failure_code': 'unexpected_exception',
                                 'timings': {'archive_seconds': 2.1, 'elapsed_seconds': 3.5}})
        self.assertNotIn('SYNTHETIC', json.dumps(value))


if __name__ == '__main__':
    unittest.main()
