"""Incremental protocol tests use only synthetic temporary stores."""
import json
import hashlib
import io
import os
from pathlib import Path
import shutil
import tempfile
import tarfile
import time
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout

from scripts import backup_store, restic_backup, release_snapshot
from tests import test_backup_store as fixtures


class FakeRepository:
    snapshots = {}
    restore_calls = []
    mutate_source = False
    tamper_restore = False

    def __init__(self, project, *, create=False):
        self.project = Path(project)
        self.state = self.project / 'runtime/restic/.state'
        self.state.mkdir(parents=True, exist_ok=True)
        self.repo = self.project / restic_backup.REPOSITORY_RELATIVE

    def initialize(self):
        self.repo.mkdir(parents=True, exist_ok=True)
        for name in ('data', 'index', 'snapshots', 'keys', 'locks'):
            (self.repo / name).mkdir(exist_ok=True)
        (self.repo / 'config').write_bytes(b'SYNTHETIC encrypted configuration')
        (self.repo / 'keys' / ('e' * 64)).write_bytes(b'SYNTHETIC encrypted key, no password')
        (self.repo / 'data' / ('f' * 64)).write_bytes(b'SYNTHETIC authenticated encrypted pack')
        return 'b' * 64

    def repository_id(self):
        return 'b' * 64

    def archive(self):
        files = backup_store._inventory(self.project)
        sid = f'{len(self.snapshots) + 1:064x}'
        self.snapshots[sid] = {name: (self.project / name).read_bytes() for name in files}
        (self.repo / 'snapshots' / sid).write_bytes(b'SYNTHETIC encrypted snapshot ' + sid.encode())
        if self.mutate_source:
            (self.project / 'sources/unexpected.json').write_text('{}', encoding='utf-8')
        return {'snapshot_id': sid}

    def verify_paths(self, snapshot_id, files):
        restic_backup.require(set(self.snapshots[snapshot_id]) == set(files), 'Snapshot inventory differs')
        return {'snapshot_id': snapshot_id, 'tree_id': 'c' * 64, 'file_count': len(files),
                'total_bytes': sum(row['bytes'] for row in files.values())}

    def restore(self, snapshot_id, destination, *, paired_only):
        self.restore_calls.append((snapshot_id, destination, paired_only))
        for name, data in self.snapshots[snapshot_id].items():
            if paired_only and name not in restic_backup.MATERIALIZED:
                continue
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if self.tamper_restore:
            (destination / 'schema.sql').write_text('tampered', encoding='utf-8')

    def run(self, *arguments):
        assert arguments in (('check', '--read-data'), ('check',))
        return {}

    def verify_content(self, snapshot_id, files, *, materialize=None):
        if materialize is not None:
            for name in restic_backup.MATERIALIZED:
                target = materialize / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as writer:
                    writer.write(self.snapshots[snapshot_id][name])
            if self.tamper_restore:
                (materialize / 'schema.sql').write_text('tampered', encoding='utf-8')
        return {'all_files_sha256_match': True, 'file_count': len(files),
                'inventory_sha256': restic_backup.inventory_digest(files)}


class IncrementalBackupTests(unittest.TestCase):
    def setUp(self):
        fixtures.BackupAcceptance.setUp(self)
        FakeRepository.snapshots = {}
        FakeRepository.restore_calls = []
        FakeRepository.mutate_source = FakeRepository.tamper_restore = False
        self.real_stream_verifier = restic_backup.LocalRepository.verify_content
        self.engine = patch.object(restic_backup, 'LocalRepository', FakeRepository)
        self.engine.start()
        self.addCleanup(self.engine.stop)

    def make_backup(self, **kwargs):
        return backup_store.create_backup(self.project, self.output, incremental=True, **kwargs)

    def test_v2_archive_has_all_sources_but_only_independent_pair_is_materialized(self):
        before = backup_store._inventory(self.project)
        retained = self.root / 'retained'
        manifest = self.make_backup(retain_restore=retained)
        self.assertEqual(manifest['format_version'], 2)
        self.assertEqual(manifest['files'], before)
        self.assertEqual(manifest['source_before'], manifest['source_after'])
        self.assertEqual(set(manifest['materialized_files']), set(restic_backup.MATERIALIZED))
        self.assertFalse((self.output / 'sources').exists())
        self.assertFalse((retained / 'sources').exists())
        self.assertTrue(manifest['full_restore_drill']['files_sha256_match'])
        self.assertTrue(manifest['full_restore_drill']['repository_read_data_ok'])
        self.assertEqual(release_snapshot.verify_backup(self.output), manifest)
        self.assertTrue(release_snapshot.verify_retained_restore(retained, self.output, manifest)['ok'])
        self.assertEqual(before, backup_store._inventory(self.project))
        self.assertFalse((self.output / 'INCOMPLETE.json').exists())

    def test_warm_backup_keeps_full_inventory_and_periodic_restore_is_due(self):
        first = self.make_backup()
        self.output = self.root / 'second'
        second = self.make_backup()
        self.assertIsNone(second['full_restore_drill'])
        self.assertEqual(second['files'], first['files'])
        marker = self.project / 'runtime/restic/.state/restore-drill.json'
        state = json.loads(marker.read_text(encoding='utf-8'))
        state['verified_at_epoch'] = 0
        marker.write_text(json.dumps(state), encoding='utf-8')
        self.output = self.root / 'third'
        self.assertTrue(self.make_backup()['full_restore_drill']['validation_ok'])

    def test_independent_rehearsal_restores_validated_materialized_pair_without_second_decryption(self):
        retained = self.root / 'retained_copy'
        before = backup_store._inventory(self.project)
        manifest = self.make_backup(retain_restore=retained)
        paired_calls = [call for call in FakeRepository.restore_calls if call[2]]
        self.assertEqual(paired_calls, [])
        self.assertTrue(any(not call[2] for call in FakeRepository.restore_calls))
        self.assertEqual(manifest['paired_backup_restore_source'], 'sha256_verified_archive_stream')
        self.assertEqual(manifest['paired_rehearsal_restore_source'], 'sha256_validated_materialized_pair')
        restore_receipt = json.loads((self.output / 'restore_validation.json').read_text(encoding='utf-8'))
        self.assertEqual(restore_receipt['restore_source'], 'sha256_validated_materialized_pair')
        for name in restic_backup.MATERIALIZED:
            self.assertEqual(restic_backup.file_record(retained / name), before[name])
            self.assertFalse(os.path.samefile(retained / name, self.output / name))
            self.assertEqual((retained / name).stat().st_nlink, 1)
        for metric in ('archive_content_stream_and_materialization_seconds', 'paired_backup_validation_seconds',
                       'paired_backup_post_validation_hash_seconds', 'paired_rehearsal_initial_hash_seconds',
                       'paired_rehearsal_validation_seconds', 'paired_rehearsal_final_hash_and_identity_seconds'):
            self.assertGreaterEqual(manifest['timings'][metric], 0)
        self.assertGreaterEqual(manifest['timings']['paired_rehearsal_copy']['elapsed_seconds'], 0)
        self.assertEqual(backup_store._inventory(self.project), before)

    def test_corrupt_independent_copy_keeps_failed_evidence_without_success_manifest(self):
        retained = self.root / 'corrupt_copy'
        copy_file = backup_store._copy_file
        def corrupt(source, target):
            metrics = copy_file(source, target)
            if target == retained / 'schema.sql':
                data = target.read_bytes()
                target.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            return metrics
        with patch.object(backup_store, '_copy_file', side_effect=corrupt), \
             self.assertRaisesRegex(backup_store.BackupError, 'Paired restore hash mismatch'):
            self.make_backup(retain_restore=retained)
        self.assertTrue((retained / 'schema.sql').is_file())
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_independent_copy_io_failure_cannot_publish_success_manifest(self):
        retained = self.root / 'failed_copy'
        copy_file = backup_store._copy_file
        def fail_one(source, target):
            if target == retained / 'schema.sql':
                raise OSError('Synthetic independent restore IO failure')
            return copy_file(source, target)
        with patch.object(backup_store, '_copy_file', side_effect=fail_one), \
             self.assertRaisesRegex(OSError, 'Synthetic independent restore'):
            self.make_backup(retain_restore=retained)
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_backup_changed_by_validation_cannot_be_reused_for_independent_restore(self):
        retained = self.root / 'untrusted_copy_source'
        validate, validator_sha = backup_store._load_validator(self.project)
        def mutate_validated_backup(directory):
            result = validate(directory)
            if directory == self.output / 'data':
                with (self.output / 'schema.sql').open('ab') as stream:
                    stream.write(b'\n')
            return result
        with patch.object(backup_store, '_load_validator', return_value=(mutate_validated_backup, validator_sha)), \
             self.assertRaisesRegex(backup_store.BackupError, 'backup changed during validation'):
            self.make_backup(retain_restore=retained)
        self.assertFalse(retained.exists())
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_source_changed_during_copy_cannot_publish_success_manifest(self):
        retained = self.root / 'source_changed_copy'
        copy_file = backup_store._copy_file
        def mutate_source(source, target):
            metrics = copy_file(source, target)
            if target == retained / 'schema.sql':
                with source.open('ab') as stream:
                    stream.write(b'\n')
            return metrics
        with patch.object(backup_store, '_copy_file', side_effect=mutate_source), \
             self.assertRaisesRegex(backup_store.BackupError, 'backup changed during restore'):
            self.make_backup(retain_restore=retained)
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_independent_restore_changed_after_validation_keeps_failed_evidence(self):
        retained = self.root / 'changed_validated_copy'
        validate, validator_sha = backup_store._load_validator(self.project)
        def mutate_validated_restore(directory):
            result = validate(directory)
            if directory == retained / 'data':
                with (retained / 'schema.sql').open('ab') as stream:
                    stream.write(b'\n')
            return result
        with patch.object(backup_store, '_load_validator', return_value=(mutate_validated_restore, validator_sha)), \
             self.assertRaisesRegex(backup_store.BackupError, 'Restored files changed during validation'):
            self.make_backup(retain_restore=retained)
        self.assertTrue(retained.exists())
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_independent_restore_validation_failure_cannot_publish_success(self):
        retained = self.root / 'invalid_restored_pair'
        validate, validator_sha = backup_store._load_validator(self.project)
        calls = []
        def reject_restore(directory):
            calls.append(directory)
            return {'ok': False} if directory == retained / 'data' else validate(directory)
        with patch.object(backup_store, '_load_validator', return_value=(reject_restore, validator_sha)), \
             self.assertRaisesRegex(backup_store.BackupError, 'restored-copy validation failed'):
            self.make_backup(retain_restore=retained)
        self.assertEqual(calls, [self.output / 'data', retained / 'data'])
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_materialized_source_changed_during_restore_validation_cannot_publish_success(self):
        retained = self.root / 'source_changed_after_copy'
        validate, validator_sha = backup_store._load_validator(self.project)
        def mutate_source_after_restore_validation(directory):
            result = validate(directory)
            if directory == retained / 'data':
                with (self.output / 'schema.sql').open('ab') as stream:
                    stream.write(b'\n')
            return result
        with patch.object(backup_store, '_load_validator', return_value=(mutate_source_after_restore_validation, validator_sha)), \
             self.assertRaisesRegex(backup_store.BackupError, 'backup changed during restored-copy validation'):
            self.make_backup(retain_restore=retained)
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_hard_link_restore_is_rejected_even_when_bytes_and_validation_match(self):
        retained = self.root / 'hard_link_restore'
        copy_file = backup_store._copy_file
        def link_instead_of_copy(source, target):
            if target == retained / 'schema.sql':
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(source, target)
                return None
            return copy_file(source, target)
        with patch.object(backup_store, '_copy_file', side_effect=link_instead_of_copy), \
             self.assertRaisesRegex(backup_store.BackupError, 'Independent restored copies'):
            self.make_backup(retain_restore=retained)
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_identical_directory_replacement_during_validation_is_rejected(self):
        retained = self.root / 'replaced_restored_directory'
        validate, validator_sha = backup_store._load_validator(self.project)
        def replace_restore_directory(directory):
            result = validate(directory)
            if directory == retained / 'data':
                original = self.root / 'replaced_directory_original'
                retained.rename(original)
                shutil.copytree(original, retained)
            return result
        with patch.object(backup_store, '_load_validator', return_value=(replace_restore_directory, validator_sha)), \
             self.assertRaisesRegex(backup_store.BackupError, 'Restored directory changed'):
            self.make_backup(retain_restore=retained)
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_source_change_during_archive_fails_without_success_marker(self):
        FakeRepository.mutate_source = True
        with self.assertRaisesRegex(backup_store.BackupError, 'Source changed|Full restored'):
            self.make_backup()
        self.assertTrue((self.output / 'INCOMPLETE.json').exists())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_corrupt_restored_pair_fails_without_success_marker(self):
        FakeRepository.tamper_restore = True
        with self.assertRaisesRegex(backup_store.BackupError, 'hash mismatch'):
            self.make_backup()
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_truncated_authenticated_stream_keeps_incomplete_backup_without_success_marker(self):
        verifier = self.real_stream_verifier
        class StreamingRepository(FakeRepository):
            verify_content = verifier
            def command(self, *arguments):
                return ['synthetic-restic', arguments[-2]], {}
        processes = []
        def incomplete_stream(command, **kwargs):
            payloads = FakeRepository.snapshots[command[-1]]
            binary = ResticProtocolTests.tar_bytes(list(payloads.items()))
            process = ResticProtocolTests.stream_process(binary[:600])
            processes.append(process)
            return process
        with patch.object(restic_backup, 'LocalRepository', StreamingRepository), \
             patch.object(restic_backup.subprocess, 'Popen', side_effect=incomplete_stream), \
             self.assertRaises(backup_store.BackupError):
            self.make_backup()
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].waited)

    def test_consumer_rejects_archive_identity_and_materialized_tampering(self):
        manifest = self.make_backup()
        manifest['archive']['repository_id'] = 'd' * 64
        (self.output / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'identity'):
            release_snapshot.verify_backup(self.output)
        manifest['archive']['repository_id'] = 'b' * 64
        (self.output / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        (self.output / 'schema.sql').write_text('bad', encoding='utf-8')
        with self.assertRaises(release_snapshot.ReleaseError):
            release_snapshot.verify_backup(self.output)

    def test_consumer_rejects_incomplete_materialized_declaration(self):
        manifest = self.make_backup()
        del manifest['materialized_files']['schema.sql']
        (self.output / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertRaisesRegex(release_snapshot.ReleaseError, 'materialized'):
            release_snapshot.verify_backup(self.output)

    def test_opt_in_required_and_v1_default_remains_full(self):
        result = backup_store.create_backup(self.project, self.output)
        self.assertEqual(result['format_version'], 1)
        self.assertTrue((self.output / 'sources/synthetic.json').exists())
        self.assertEqual(release_snapshot.verify_backup(self.output), result)

    def test_invalid_or_unbound_periodic_marker_forces_another_full_drill(self):
        self.make_backup()
        state = self.project / 'runtime/restic/.state'
        marker = state / 'restore-drill.json'
        value = json.loads(marker.read_text(encoding='utf-8'))
        self.assertTrue(restic_backup.load_drill(state, 'b' * 64))
        for changed in ({'verified_at_epoch': float('nan')}, {'verified_at_epoch': time.time() + 86400},
                        {'completed_since_full': -1}, {'completed_since_full': 0.5},
                        {'receipt_sha256': 'f' * 64}, {'snapshot_id': '../bad'}):
            with self.subTest(changed=changed):
                marker.write_text(json.dumps({**value, **changed}), encoding='utf-8')
                self.assertEqual(restic_backup.load_drill(state, 'b' * 64), {})


class ContentAuditTests(unittest.TestCase):
    def setUp(self):
        IncrementalBackupTests.setUp(self)
        scripts = self.project / 'scripts'
        scripts.mkdir()
        for name in ('backup_store.py', 'restic_backup.py'):
            shutil.copyfile(fixtures.SOURCE_PROJECT / 'scripts' / name, scripts / name)
        binary = self.project / 'runtime/restic' / restic_backup.VERSION / 'restic.exe'
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b'SYNTHETIC pinned restic executable')
        binary_patch = patch.object(restic_backup, 'EXECUTABLE_SHA256', hashlib.sha256(binary.read_bytes()).hexdigest())
        binary_patch.start()
        self.addCleanup(binary_patch.stop)

    def make_audit(self):
        audit = {}
        manifest = backup_store.create_backup(self.project, self.output, incremental=True, content_audit_out=audit)
        capability = restic_backup.bind_current_factory_audit(audit, self.project, self.output)
        return manifest, audit, capability

    def verify(self, manifest, capability):
        return restic_backup.verify_archive(self.project, manifest['archive'], manifest['files'],
                                           content_audit=capability, backup_manifest=self.output / 'manifest.json')

    def test_current_factory_audit_reuses_decryption_only_after_actual_cipher_sha_matches(self):
        before = backup_store._inventory(self.project)
        manifest, audit, capability = self.make_audit()
        disk = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(disk, manifest)
        self.assertNotIn('content_audit', disk)
        self.assertNotIn('encrypted_files', disk)
        self.assertEqual(audit['manifest_file'], restic_backup.file_record(self.output / 'manifest.json'))
        self.assertEqual(audit['code_inventory']['pdd_monitor/validation.py']['sha256'], manifest['validator_source_sha256'])
        self.assertTrue(any(name.startswith('keys/') for name in audit['encrypted_files']))
        self.assertFalse(any('password' in name or name.startswith('locks/') for name in audit['encrypted_files']))
        with patch.object(FakeRepository, 'verify_content', side_effect=AssertionError('Redundant decryption')), \
             patch.object(FakeRepository, 'run', side_effect=AssertionError('Unexpected restic CLI')):
            self.assertEqual(self.verify(manifest, capability), manifest['archive']['inventory'])
        self.assertEqual(backup_store._inventory(self.project), before)

    def test_plain_dictionary_and_unbound_constructor_cannot_authorize_reuse(self):
        manifest, audit, _ = self.make_audit()
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'factory provenance'):
            self.verify(manifest, audit)
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'factory provenance'):
            restic_backup.LiveContentAudit(audit, object())

    def test_current_credential_or_repository_authentication_failure_cannot_reuse_audit(self):
        manifest, _, capability = self.make_audit()
        with patch.object(FakeRepository, 'repository_id', side_effect=restic_backup.ResticBackupError('Authentication failed')), \
             self.assertRaisesRegex(restic_backup.ResticBackupError, 'Authentication failed'):
            self.verify(manifest, capability)
        with patch.object(FakeRepository, 'repository_id', return_value='9' * 64), \
             self.assertRaisesRegex(restic_backup.ResticBackupError, 'authentication changed'):
            self.verify(manifest, capability)

    def test_same_size_cipher_change_is_refused_even_with_restored_timestamp(self):
        manifest, _, capability = self.make_audit()
        path = self.project / restic_backup.REPOSITORY_RELATIVE / 'data' / ('f' * 64)
        old = path.stat()
        data = path.read_bytes()
        path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'encrypted archive bytes changed'):
            self.verify(manifest, capability)

    def test_added_or_deleted_authority_file_invalidates_current_audit(self):
        manifest, _, capability = self.make_audit()
        repository = self.project / restic_backup.REPOSITORY_RELATIVE
        new_path = repository / 'index' / ('1' * 64)
        new_path.write_bytes(b'SYNTHETIC appended encrypted index')
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'encrypted archive bytes changed'):
            self.verify(manifest, capability)
        new_path.unlink()
        (repository / 'keys' / ('e' * 64)).unlink()
        with self.assertRaises(restic_backup.ResticBackupError):
            self.verify(manifest, capability)

    def test_manifest_and_protected_dependency_changes_invalidate_current_audit(self):
        manifest, _, capability = self.make_audit()
        dependency = self.project / 'pdd_monitor/image_variants.py'
        original = dependency.read_bytes()
        dependency.write_bytes(original + b'\n# SYNTHETIC mutation\n')
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'protected code changed'):
            self.verify(manifest, capability)
        dependency.write_bytes(original)
        path = self.output / 'manifest.json'
        path.write_bytes(path.read_bytes() + b'\n')
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'manifest binding changed'):
            self.verify(manifest, capability)

    def test_copied_audit_cannot_bind_other_project_backup_or_snapshot(self):
        manifest, audit, _ = self.make_audit()
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'another factory target'):
            restic_backup.bind_current_factory_audit(audit, self.root / 'another_project', self.output)
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'another factory target'):
            restic_backup.bind_current_factory_audit(audit, self.project, self.root / 'another_backup')
        audit['snapshot_id'] = '8' * 64
        corrupt = restic_backup.bind_current_factory_audit(audit, self.project, self.output)
        with self.assertRaisesRegex(restic_backup.ResticBackupError, 'archive binding changed'):
            self.verify(manifest, corrupt)

    def test_cipher_mutation_during_authenticated_read_cannot_return_proof_or_manifest(self):
        audit = {}
        original = FakeRepository.verify_content
        def mutate_during_read(repo, *args, **kwargs):
            result = original(repo, *args, **kwargs)
            pack = repo.repo / 'data' / ('f' * 64)
            pack.write_bytes(pack.read_bytes() + b'SYNTHETIC mutation')
            return result
        with patch.object(FakeRepository, 'verify_content', mutate_during_read), \
             self.assertRaisesRegex(backup_store.BackupError, 'changed during content audit'):
            backup_store.create_backup(self.project, self.output, incremental=True, content_audit_out=audit)
        self.assertEqual(audit, {})
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_cipher_mutation_at_manifest_commit_retains_rejected_evidence_without_proof(self):
        audit = {}
        write_json = backup_store._write_json
        def mutate_at_commit(path, value):
            write_json(path, value)
            if path == self.output / '.backup-commit.tmp':
                pack = self.project / restic_backup.REPOSITORY_RELATIVE / 'data' / ('f' * 64)
                pack.write_bytes(pack.read_bytes() + b'SYNTHETIC commit mutation')
        with patch.object(backup_store, '_write_json', mutate_at_commit), \
             self.assertRaisesRegex(backup_store.BackupError, 'changed at manifest commit'):
            backup_store.create_backup(self.project, self.output, incremental=True, content_audit_out=audit)
        self.assertEqual(audit, {})
        self.assertTrue((self.output / 'INCOMPLETE.json').is_file())
        self.assertTrue((self.output / 'rejected_content_audit_manifest.json').is_file())
        self.assertFalse((self.output / 'manifest.json').exists())

    def test_volatile_locks_do_not_authorize_or_change_cipher_content_audit(self):
        manifest, _, capability = self.make_audit()
        locks = self.project / restic_backup.REPOSITORY_RELATIVE / 'locks'
        (locks / ('2' * 64)).write_bytes(b'SYNTHETIC volatile lock')
        self.assertEqual(self.verify(manifest, capability), manifest['archive']['inventory'])

    def test_internal_cli_returns_current_proof_but_normal_cli_does_not(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = backup_store.main(['--project', str(self.project), '--output', str(self.output),
                                      '--incremental', '--return-content-audit'])
        result = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertTrue(result['ok'])
        self.assertIn('content_audit', result)
        self.assertNotIn('content_audit', json.loads((self.output / 'manifest.json').read_text(encoding='utf-8')))
        self.output = self.root / 'normal_cli'
        output = io.StringIO()
        with redirect_stdout(output):
            code = backup_store.main(['--project', str(self.project), '--output', str(self.output), '--incremental'])
        self.assertEqual(code, 0)
        self.assertNotIn('content_audit', json.loads(output.getvalue()))

    def test_audit_output_is_explicit_new_and_only_incremental(self):
        for kwargs in ({'content_audit_out': {}}, {'incremental': True, 'content_audit_out': {'old': True}}):
            with self.assertRaises(backup_store.BackupError):
                backup_store.create_backup(self.project, self.output, **kwargs)
        self.assertFalse(self.output.exists())


class ResticProtocolTests(unittest.TestCase):
    @staticmethod
    def tar_bytes(entries):
        binary = io.BytesIO()
        with tarfile.open(fileobj=binary, mode='w') as archive:
            for name, data in entries:
                member = tarfile.TarInfo(name)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        return binary.getvalue()

    @staticmethod
    def stream_process(binary, code=0):
        class Process:
            def __init__(self):
                self.stdout = io.BytesIO(binary)
                self.waited = self.killed = False
            def wait(self, **kwargs):
                self.waited = True
                return code
            def poll(self): return code if self.waited or self.killed else None
            def kill(self): self.killed = True
        return Process()

    def stream_fixture(self):
        repo = object.__new__(restic_backup.LocalRepository)
        repo.project = Path('.')
        payloads = {name: (name + '\narchive bytes').encode() for name in restic_backup.MATERIALIZED}
        payloads['sources/source.json'] = b'raw archive source, not materialized'
        files = {name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                 for name, data in payloads.items()}
        return repo, payloads, files

    def test_authenticated_stream_materializes_only_pair_and_keeps_verification_contract(self):
        repo, payloads, files = self.stream_fixture()
        process = self.stream_process(self.tar_bytes(list(payloads.items())))
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(repo, 'command', return_value=(['synthetic-restic'], {})), \
             patch.object(restic_backup.subprocess, 'Popen', return_value=process), \
             patch.object(restic_backup.os, 'fsync', wraps=os.fsync) as synced:
            destination = Path(folder)
            result = repo.verify_content('a' * 64, files, materialize=destination)
            self.assertEqual(result, {'all_files_sha256_match': True, 'file_count': len(files),
                                     'inventory_sha256': restic_backup.inventory_digest(files)})
            self.assertEqual(synced.call_count, 3)
            self.assertFalse((destination / 'sources').exists())
            for name in restic_backup.MATERIALIZED:
                self.assertEqual((destination / name).read_bytes(), payloads[name])
                self.assertEqual((destination / name).stat().st_nlink, 1)
        self.assertTrue(process.stdout.closed)
        self.assertTrue(process.waited)

    def test_stream_materialization_rejects_existing_file_before_process_without_overwrite(self):
        repo, _, files = self.stream_fixture()
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(restic_backup.subprocess, 'Popen') as started:
            destination = Path(folder)
            sentinel = destination / 'data/monitor.sqlite3'
            sentinel.parent.mkdir()
            sentinel.write_bytes(b'untouched existing backup')
            with self.assertRaisesRegex(restic_backup.ResticBackupError, 'already exists'):
                repo.verify_content('a' * 64, files, materialize=destination)
            self.assertEqual(sentinel.read_bytes(), b'untouched existing backup')
            started.assert_not_called()

    def test_stream_materialization_rejects_wrong_sha_and_failed_process(self):
        repo, payloads, files = self.stream_fixture()
        changed = {**payloads, 'data/monitor.sqlite3': b'X' * len(payloads['data/monitor.sqlite3'])}
        for binary, code in ((self.tar_bytes(list(changed.items())), 0),
                             (self.tar_bytes(list(payloads.items())), 1)):
            process = self.stream_process(binary, code)
            with tempfile.TemporaryDirectory() as folder, \
                 patch.object(repo, 'command', return_value=(['synthetic-restic'], {})), \
                 patch.object(restic_backup.subprocess, 'Popen', return_value=process), \
                 self.assertRaises(restic_backup.ResticBackupError):
                repo.verify_content('a' * 64, files, materialize=Path(folder))
            self.assertTrue(process.stdout.closed)
            self.assertTrue(process.waited)

    def test_truncated_materialization_kills_process_and_keeps_partial_failed_file(self):
        repo, payloads, files = self.stream_fixture()
        payloads['data/monitor.sqlite3'] = b'A' * (2 * 1024 * 1024)
        files['data/monitor.sqlite3'] = {'bytes': len(payloads['data/monitor.sqlite3']),
                                       'sha256': hashlib.sha256(payloads['data/monitor.sqlite3']).hexdigest()}
        binary = self.tar_bytes(list(payloads.items()))[:512 + 1024 * 1024 + 256]
        process = self.stream_process(binary)
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(repo, 'command', return_value=(['synthetic-restic'], {})), \
             patch.object(restic_backup.subprocess, 'Popen', return_value=process):
            destination = Path(folder)
            with self.assertRaisesRegex(restic_backup.ResticBackupError, 'truncated|SHA256'):
                repo.verify_content('a' * 64, files, materialize=destination)
            partial_size = (destination / 'data/monitor.sqlite3').stat().st_size
            self.assertGreater(partial_size, 0)
            self.assertLess(partial_size, files['data/monitor.sqlite3']['bytes'])
            self.assertFalse((destination / 'schema.sql').exists())
        self.assertTrue(process.stdout.closed)
        self.assertTrue(process.waited)
        self.assertTrue(process.killed)

    def test_stream_materialization_rejects_duplicate_and_unsafe_paths(self):
        repo, payloads, files = self.stream_fixture()
        for entries in ([*payloads.items(), ('data/monitor.sqlite3', payloads['data/monitor.sqlite3'])],
                        [('../escape.sqlite3', b'bad'), *payloads.items()],
                        [('//data/monitor.sqlite3', payloads['data/monitor.sqlite3']), *payloads.items()],
                        [('data/./monitor.sqlite3', payloads['data/monitor.sqlite3']), *payloads.items()]):
            process = self.stream_process(self.tar_bytes(entries))
            with tempfile.TemporaryDirectory() as folder, \
                 patch.object(repo, 'command', return_value=(['synthetic-restic'], {})), \
                 patch.object(restic_backup.subprocess, 'Popen', return_value=process), \
                 self.assertRaisesRegex(restic_backup.ResticBackupError, 'path'):
                repo.verify_content('a' * 64, files, materialize=Path(folder))
            self.assertTrue(process.stdout.closed)
            self.assertTrue(process.waited)

    def test_materialization_short_write_fails_and_preserves_partial_file(self):
        repo, payloads, files = self.stream_fixture()
        process = self.stream_process(self.tar_bytes(list(payloads.items())))
        open_file = Path.open
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            def open_short(path, mode='r', *args, **kwargs):
                stream = open_file(path, mode, *args, **kwargs)
                if path == destination / 'data/monitor.sqlite3' and mode == 'xb':
                    class ShortWriter:
                        def __enter__(self): return self
                        def __exit__(self, *args): stream.close()
                        def write(self, chunk): return stream.write(chunk[:len(chunk) // 2])
                    return ShortWriter()
                return stream
            with patch.object(repo, 'command', return_value=(['synthetic-restic'], {})), \
                 patch.object(restic_backup.subprocess, 'Popen', return_value=process), \
                 patch.object(Path, 'open', open_short), \
                 self.assertRaisesRegex(restic_backup.ResticBackupError, 'write was incomplete'):
                repo.verify_content('a' * 64, files, materialize=destination)
            self.assertEqual((destination / 'data/monitor.sqlite3').stat().st_size,
                             len(payloads['data/monitor.sqlite3']) // 2)
            self.assertFalse((destination / 'schema.sql').exists())
        self.assertTrue(process.killed)
        self.assertTrue(process.stdout.closed)

    def test_materialization_fsync_failure_cannot_return_verification(self):
        repo, payloads, files = self.stream_fixture()
        process = self.stream_process(self.tar_bytes(list(payloads.items())))
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(repo, 'command', return_value=(['synthetic-restic'], {})), \
             patch.object(restic_backup.subprocess, 'Popen', return_value=process), \
             patch.object(restic_backup.os, 'fsync', side_effect=OSError('Synthetic fsync failure')), \
             self.assertRaisesRegex(OSError, 'fsync failure'):
            repo.verify_content('a' * 64, files, materialize=Path(folder))
        self.assertTrue(process.killed)
        self.assertTrue(process.stdout.closed)

    def test_streaming_archive_verification_rejects_same_size_wrong_content_and_missing_pack(self):
        repo = object.__new__(restic_backup.LocalRepository)
        repo.project = Path('.')
        payloads = {name: b'abc' for name in restic_backup.MATERIALIZED}
        payloads['sources/source.json'] = b'AAA'
        files = {name: {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in payloads.items()}
        def process_for(payloads, code=0):
            binary = io.BytesIO()
            with tarfile.open(fileobj=binary, mode='w') as archive:
                for name, data in payloads.items():
                    member = tarfile.TarInfo(name)
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
            class Process:
                stdout = io.BytesIO(binary.getvalue())
                def wait(self, **kwargs): return code
                def poll(self): return code
                def kill(self): pass
            return Process()
        with patch.object(repo, 'command', return_value=(['synthetic-restic'], {})):
            with patch.object(restic_backup.subprocess, 'Popen', return_value=process_for(payloads)):
                self.assertTrue(repo.verify_content('a' * 64, files)['all_files_sha256_match'])
            corrupt = {**payloads, 'sources/source.json': b'BBB'}
            with patch.object(restic_backup.subprocess, 'Popen', return_value=process_for(corrupt)):
                with self.assertRaisesRegex(restic_backup.ResticBackupError, 'SHA256'):
                    repo.verify_content('a' * 64, files)
            with patch.object(restic_backup.subprocess, 'Popen', return_value=process_for(payloads, 1)):
                with self.assertRaisesRegex(restic_backup.ResticBackupError, 'stream failed'):
                    repo.verify_content('a' * 64, files)

    def test_ls_requires_exact_snapshot_all_paths_sizes_and_no_special_files(self):
        repo = object.__new__(restic_backup.LocalRepository)
        files = {name: {'bytes': 3, 'sha256': 'e' * 64} for name in restic_backup.MATERIALIZED}
        files['sources/example.json'] = {'bytes': 4, 'sha256': 'f' * 64}
        nodes = [{'struct_type': 'snapshot', 'id': 'a' * 64, 'tree': 'c' * 64}]
        nodes += [{'struct_type': 'node', 'type': 'file', 'path': '/' + name, 'size': value['bytes']}
                  for name, value in files.items()]
        with patch.object(repo, 'run', return_value=nodes):
            self.assertEqual(repo.verify_paths('a' * 64, files)['file_count'], 4)
        for changed in (nodes[:-1], nodes + [nodes[-1]],
                        [{**nodes[0], 'id': 'b' * 64}, *nodes[1:]],
                        [*nodes, {'struct_type': 'node', 'type': 'symlink', 'path': '/sources/link'}]):
            with self.subTest(changed=changed), patch.object(repo, 'run', return_value=changed):
                with self.assertRaises(restic_backup.ResticBackupError):
                    repo.verify_paths('a' * 64, files)

    def test_archive_forces_content_read_and_uses_exact_summary_id(self):
        repo = object.__new__(restic_backup.LocalRepository)
        with patch.object(repo, 'run', return_value=[{'message_type': 'summary', 'snapshot_id': 'a' * 64}]) as run:
            self.assertEqual(repo.archive()['snapshot_id'], 'a' * 64)
        self.assertIn('--force', run.call_args.args)
        self.assertNotIn('data', run.call_args.args)
        self.assertIn('data/monitor.sqlite3', run.call_args.args)

    def test_wrong_binary_checksum_refused_before_any_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            binary = project / 'runtime/restic/0.19.1/restic.exe'
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b'synthetic wrong binary')
            with patch.object(restic_backup.subprocess, 'run') as run:
                with self.assertRaisesRegex(restic_backup.ResticBackupError, 'checksum'):
                    restic_backup.LocalRepository(project, create=True)
                run.assert_not_called()


@unittest.skipUnless(os.name == 'nt' and os.environ.get('PDD_RUN_RESTIC_INTEGRATION') == '1',
                     'Explicit isolated Windows restic integration run required')
class RealResticReleaseIntegration(unittest.TestCase):
    def test_real_v2_prepare_restores_pair_and_rehearses_without_old_source_files(self):
        from tests import test_release_snapshot as release_fixtures
        fixture = release_fixtures.ReleaseTests('test_complete_end_to_end_preserves_old_images_and_fixed_state')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        project = fixture.project
        shutil.copyfile(fixtures.SOURCE_PROJECT / 'scripts/restic_backup.py', project / 'scripts/restic_backup.py')
        runtime = project / 'runtime/restic/0.19.1'
        runtime.mkdir(parents=True)
        shutil.copyfile(fixtures.SOURCE_PROJECT / 'runtime/restic/0.19.1/restic.exe', runtime / 'restic.exe')
        before = backup_store._inventory(project)
        original_run = release_fixtures.release.subprocess.run
        def diagnosed_run(*args, **kwargs):
            result = original_run(*args, **kwargs)
            if result.returncode and any('backup_store.py' in str(value) for value in args[0]):
                raise AssertionError('Isolated backup failed: ' + result.stdout + result.stderr)
            return result
        with patch.object(release_fixtures.release.subprocess, 'run', side_effect=diagnosed_run):
            ready = fixture.prepare(incremental_backup=True)
        self.assertEqual(ready['status'], 'prepared')
        attempt = fixture.workspace / ready['attempt']
        manifest = json.loads((attempt / 'paired_backup/manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['format_version'], 2)
        self.assertTrue(manifest['full_restore_drill']['files_sha256_match'])
        self.assertFalse((attempt / 'recovery_project/sources/old901.json').exists())
        self.assertEqual(release_fixtures.release.check(fixture.workspace)['status'], 'preflight_passed')
        self.assertEqual(before, backup_store._inventory(project))
        warm = backup_store.create_backup(project, fixture.root / 'warm_backup', incremental=True)
        self.assertIsNone(warm['full_restore_drill'])
        self.assertTrue(warm['archive']['content_verification']['all_files_sha256_match'])


if __name__ == '__main__':
    unittest.main()
