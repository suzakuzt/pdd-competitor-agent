"""Idle-only, verified public project backup at 23:00 Asia/Shanghai.

The archive contains both SQLite databases, schema, immutable sources and public
state (including SKU data and collection history). Browser credentials, owner
leases and the authoritative private collection journal are deliberately absent.
The existing pinned restic launcher alone accesses its credential internally.
Each attempt gets a new external directory; success is committed only after an
authenticated complete archive read and an independent full restore validation.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack, closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import backup_store, restic_backup
else:
    from . import backup_store, restic_backup
from pdd_monitor.backup_policy import read_backup_policy, validate_backup_policy
from pdd_monitor.project_maintenance import maintenance_lock, MaintenanceBusy

BEIJING = timezone(timedelta(hours=8), 'Asia/Shanghai')
SCHEMA = 'pdd-nightly-public-backup-v1'
STATE = 'state/nightly_backups'
REQUIRED = (*backup_store.DATABASES, 'schema.sql',
            'pdd_monitor/validation.py', 'pdd_monitor/image_variants.py')
PRIVATE_PARTS = ('private', 'token', 'credential', 'cookie', 'password', 'owner.')
PRIVATE_KEYS = {'ownertoken', 'token', 'accesstoken', 'refreshtoken', 'apikey',
                'password', 'cookies', 'authorization', 'credentials', 'secret'}
TERMINAL = {'complete', 'completed', 'partial', 'failed', 'cancelled', 'canceled',
            'interrupted', 'missed', 'needs_login', 'needs_url', 'needs_browser',
            'manual_review', 'succeeded', 'finished', 'saved', 'idle', 'not_configured'}
ACTIVE = {'queued', 'running', 'ready', 'prepared', 'collecting', 'awaiting_host',
          'host_claiming', 'host_claimed', 'awaiting_browser', 'validating', 'saving',
          'loading', 'processing', 'in_progress', 'waiting_login', 'waiting_authorization'}
KNOWN_LOCKS = ('reports/.sealed_release.lock', 'state/competitors/intakes/.intake.lock')


FAILURE_STAGES = frozenset({
    'due_check', 'maintenance_gate', 'operation_check', 'output_prepare',
    'paired_database_lock', 'inventory_before', 'freeze_check_before_archive',
    'repository_setup', 'repository_lock', 'repository_initialize', 'archive_write',
    'archive_paths', 'archive_content', 'restore_write', 'restore_inventory',
    'restore_validator_load', 'restore_validate', 'restore_inventory_after_validation',
    'inventory_after', 'freeze_check_after_archive', 'repository_identity',
    'receipt_commit', 'result_record', 'unknown',
})
FAILURE_CODES = frozenset({
    'public_secret_field', 'verification_guard_failed', 'storage_or_lock_unavailable',
    'unexpected_exception',
})
TIMING_FIELDS = frozenset({
    'inventory_before_seconds', 'archive_seconds', 'content_read_seconds',
    'restore_validation_seconds', 'inventory_after_seconds',
})


class NightlyBackupError(RuntimeError):
    def __init__(self, reason, *, diagnostic_code='verification_guard_failed'):
        super().__init__(reason)
        self.diagnostic_code = (diagnostic_code if isinstance(diagnostic_code, str) and diagnostic_code in FAILURE_CODES
                                else 'verification_guard_failed')


def require(value, reason, *, diagnostic_code='verification_guard_failed'):
    if not value:
        raise NightlyBackupError(reason, diagnostic_code=diagnostic_code)


def _stamp(moment=None):
    return (moment or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='milliseconds')


def _moment(value=None):
    result = value or datetime.now(timezone.utc)
    if isinstance(result, str):
        result = datetime.fromisoformat(result.replace('Z', '+00:00'))
    require(isinstance(result, datetime) and result.tzinfo is not None, 'Timezone-aware time required')
    return result


def _json(path):
    backup_store._regular(path)
    require(path.stat().st_size <= 64 * 1024 * 1024, 'Public JSON size limit exceeded')
    return json.loads(path.read_text(encoding='utf-8'),
                      parse_constant=lambda _: (_ for _ in ()).throw(NightlyBackupError('Invalid public JSON')))


def _atomic(path, value):
    backup_store._ordinary_directory_path(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):
        backup_store._regular(path)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    backup_store._write_json(temporary, value)
    os.replace(temporary, path)


def _safe(name):
    if not isinstance(name, str):
        return False
    relative = PurePosixPath(name)
    return (bool(name) and relative.as_posix() == name
            and not relative.is_absolute() and '..' not in relative.parts
            and ':' not in name and '\\' not in name and not any(c in name for c in '\x00\r\n'))


def _exclusion(name):
    text = name.lower()
    if text in KNOWN_LOCKS:
        return 'known_operation_lock_not_business_state'
    if text == 'state/collection_attempts/journal.sqlite3' or text.startswith('state/collection_attempts/journal.sqlite3-'):
        return 'private_collection_lease_database'
    if text in ('state/nightly_backups', 'state/nightly_backup') or text.startswith(('state/nightly_backups/', 'state/nightly_backup/')):
        return 'nightly_orchestration_status_not_business_state'
    if any(part in text for part in PRIVATE_PARTS):
        return 'private_path'
    if any(part == '.env' or part.startswith('.env.') for part in PurePosixPath(text).parts):
        return 'private_environment_file'
    if '__pycache__' in text or text.endswith('.pyc'):
        return 'generated_python_cache'
    return None


def _public_partial_confirmation(value):
    """Only the project's exact public user-confirmation schema is exempt."""
    if not isinstance(value, dict):
        return False
    from pdd_monitor.collection_log import _partial_publication_binding, CollectionLogError
    try:
        _partial_publication_binding(value.get('attempt_id'), value.get('shop_id'),
                                     value.get('snapshot_sha256'), value)
    except (CollectionLogError, ValueError, TypeError, KeyError):
        return False
    return True


def _public_json(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if re.sub('[^a-z]', '', str(key).lower()) in PRIVATE_KEYS:
                require(key == 'authorization' and _public_partial_confirmation(item),
                        'Secret field in declared public data', diagnostic_code='public_secret_field')
            _public_json(item)
    elif isinstance(value, list):
        for item in value:
            _public_json(item)


def _scan(path):
    """Public files are checked before they can enter any archive."""
    if path.suffix.lower() == '.json':
        _public_json(_json(path))
    elif path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            require(len(members) <= 10000 and sum(m.file_size for m in members) <= 256 * 1024 * 1024,
                    'Public ZIP exceeds size limit')
            for member in members:
                name = member.filename.rstrip('/')
                require(_safe(name) and not _exclusion(name) and member.file_size <= 32 * 1024 * 1024
                        and ((member.external_attr >> 16) & 0o170000) != 0o120000, 'Unsafe public ZIP member')
                if name.lower().endswith('.json'):
                    _public_json(json.loads(archive.read(member).decode('utf-8')))


def _terminal_progress_diagnostics(project):
    """One exact crashed progress draft may be kept outside business recovery.

    Only the current authoritative terminal job can grant this exclusion. The
    draft itself is never opened, so an abandoned draft cannot expose a secret.
    Unknown, duplicated, live or host-owned jobs grant no temporary-file waiver.
    """
    path = project / 'state/local_collection/settings.json'
    if not path.exists():
        return set()
    backup_store._ordinary_directory_path(path.parent)
    value = _json(path)
    require(isinstance(value, dict) and isinstance(value.get('jobs', []), list),
            'Invalid authoritative collection settings')
    groups = {}
    for job in value.get('jobs', []):
        if isinstance(job, dict) and isinstance(job.get('id'), str):
            groups.setdefault(job['id'], []).append(job)
    allowed = set()
    for identity, rows in groups.items():
        if len(rows) != 1 or not re.fullmatch('collect_[0-9a-f]{32}', identity):
            continue
        job = rows[0]
        if (job.get('status') in TERMINAL and job.get('host_attempt_open', False) is False
                and job.get('host_status_unavailable', False) is False):
            allowed.add('state/local_collection/' + identity + '/progress.json.tmp')
    return allowed


def inventory(project):
    """Full actual-byte inventory; private subtrees are never opened."""
    project = Path(project)
    paths = {name: project / name for name in REQUIRED}
    excluded = {}
    terminal_drafts = _terminal_progress_diagnostics(project)
    for scope in ('sources', 'state', 'pdd_monitor', 'scripts'):
        root = project / scope
        if not root.exists():
            require(scope not in ('sources', 'pdd_monitor'), 'Required public scope missing')
            continue
        backup_store._regular(root, directory=True)
        for folder, dirs, names in os.walk(root, followlinks=False):
            for name in list(dirs):
                path = Path(folder) / name
                relative = path.relative_to(project).as_posix()
                why = _exclusion(relative)
                if why:
                    excluded[relative] = why
                    dirs.remove(name)
                else:
                    backup_store._regular(path, directory=True)
            for name in names:
                path = Path(folder) / name
                relative = path.relative_to(project).as_posix()
                why = ('historical_terminal_progress_diagnostic' if relative in terminal_drafts
                       else _exclusion(relative))
                if why:
                    if why == 'historical_terminal_progress_diagnostic':
                        backup_store._regular(path)
                    excluded[relative] = why
                    continue
                if scope in ('pdd_monitor', 'scripts') and path.suffix != '.py':
                    continue
                require(not name.endswith(('.tmp', '.part')), 'Uncommitted public file requires review')
                require(_safe(relative), 'Unsafe public file path')
                backup_store._regular(path)
                _scan(path)
                paths[relative] = path
    files = {}
    for name, path in sorted(paths.items()):
        backup_store._ordinary_directory_path(path.parent)
        backup_store._regular(path)
        files[name] = {'bytes': path.stat().st_size, 'sha256': backup_store._hash(path)}
    return files, dict(sorted(excluded.items()))


def _tree_inventory(root):
    files = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        for name in dirs:
            backup_store._regular(Path(folder) / name, directory=True)
        for name in names:
            path = Path(folder) / name
            backup_store._regular(path)
            require(path.stat().st_nlink == 1, 'Restore file must be independent')
            files[path.relative_to(root).as_posix()] = {'bytes': path.stat().st_size, 'sha256': backup_store._hash(path)}
    return dict(sorted(files.items()))


def _job_busy(value):
    # An immutable historical request may retain running/operation fields.
    # Only the authoritative job's top-level current status is actionable.
    require(isinstance(value, dict), 'Invalid current job record')
    return (value.get('host_attempt_open') is True or value.get('host_status_unavailable') is True
            or value.get('status') not in TERMINAL)


@contextmanager
def _existing_lock(path):
    if not os.path.lexists(path):
        yield
        return
    backup_store._ordinary_directory_path(path.parent)
    backup_store._regular(path)
    with path.open('r+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise MaintenanceBusy('Known operation lock occupied') from error
        else:
            import fcntl
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise MaintenanceBusy('Known operation lock occupied') from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def _legacy_locks(project):
    with ExitStack() as stack:
        for name in KNOWN_LOCKS:
            stack.enter_context(_existing_lock(project / name))
        yield


def busy_reasons(project, *, legacy_locked=False):
    """No lease stealing and no private owner file read."""
    reasons = []
    attempts = {}
    terminal_drafts = _terminal_progress_diagnostics(project)
    if not legacy_locked:
        try:
            with _legacy_locks(project):
                pass
        except MaintenanceBusy:
            reasons.append('known_operation_lock_occupied')
    for name in backup_store.DATABASES:
        if any(Path(str(project / name) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
            reasons.append('sqlite_recovery_or_writer_sidecar')
    journal = project / 'state/collection_attempts/journal.sqlite3'
    if journal.exists():
        backup_store._regular(journal)
        # Deliberately do not SELECT owner_token or deserialize private evidence.
        with closing(sqlite3.connect(journal.as_uri() + '?mode=ro', uri=True, timeout=1)) as connection:
            require(connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'Collection journal needs review')
            if (connection.execute('SELECT attempt_id FROM active_lock LIMIT 1').fetchone()
                    or connection.execute("SELECT attempt_id FROM attempts WHERE status='running' LIMIT 1").fetchone()):
                reasons.append('unreleased_collection_lease')
            attempts = dict(connection.execute('SELECT attempt_id, status FROM attempts'))
    for scope in ('state', 'sources'):
        base = project / scope
        if not base.exists():
            continue
        for folder, dirs, files in os.walk(base, followlinks=False):
            for name in list(dirs):
                path = Path(folder) / name
                if _exclusion(path.relative_to(project).as_posix()):
                    dirs.remove(name)
                else:
                    backup_store._regular(path, directory=True)
            for name in files:
                path = Path(folder) / name
                if _exclusion(path.relative_to(project).as_posix()):
                    continue
                if path.relative_to(project).as_posix() in terminal_drafts:
                    continue
                if name.endswith(('.tmp', '.part')):
                    reasons.append('uncommitted_public_file')
                    continue
                if name.endswith(('.lock', '.lockfile')) and path.relative_to(project).as_posix() not in KNOWN_LOCKS:
                    reasons.append('unknown_public_lock')
                elif scope == 'state' and name in ('settings.json', 'jobs.json'):
                    value = _json(path)
                    jobs = value.get('jobs', []) if isinstance(value, dict) else value
                    if isinstance(jobs, dict):
                        jobs = list(jobs.values())
                    require(isinstance(jobs, list), 'Invalid current job collection')
                    if any(_job_busy(job) for job in jobs):
                        reasons.append('active_public_operation')
                elif (scope == 'sources' and name == 'session.json'
                      and path.parent.name.startswith('capture_')):
                    session = _json(path)
                    require(isinstance(session, dict), 'Invalid source session')
                    attempt = session.get('attemptId', session.get('attempt_id'))
                    # Closed journal attempts retain failed/unfinished sessions
                    # for diagnosis; they cannot own a live collection lease.
                    if attempts.get(attempt) in TERMINAL:
                        continue
                    if session.get('phase') not in TERMINAL:
                        reasons.append('unsealed_source_session')
    return sorted(set(reasons))


class NightlyRepository(restic_backup.LocalRepository):
    """Same pinned launcher and internal credential, separate external archive."""
    def __init__(self, project, archive_root):
        super().__init__(project, create=True)
        require(not self.repo.exists() or self.password.exists(), 'Original repository credential unavailable')
        self.repo = archive_root / 'repository'
        backup_store._ordinary_directory_path(self.repo.parent)
        self.repo.parent.mkdir(parents=True, exist_ok=True)


def _archive(repo, files, output):
    paths = output / 'public-files.raw'
    with paths.open('xb') as stream:
        stream.write(b''.join(name.encode('utf-8') + b'\0' for name in files))
        stream.flush()
        os.fsync(stream.fileno())
    lines = repo.run('backup', '--force', '--host', 'pdd-nightly-public-backup', '--tag', SCHEMA,
                     '--files-from-raw', str(paths))
    lines = lines if isinstance(lines, list) else [lines]
    summaries = [line for line in lines if isinstance(line, dict) and line.get('message_type') == 'summary']
    require(len(summaries) == 1 and re.fullmatch('[0-9a-f]{64}', summaries[0].get('snapshot_id', '')),
            'Archive did not return exactly one snapshot ID')
    return summaries[0]['snapshot_id']


def _verify_paths(repo, snapshot, files):
    nodes = repo.run('ls', '--long', snapshot)
    nodes = nodes if isinstance(nodes, list) else [nodes]
    heads = [node for node in nodes if node.get('struct_type') == 'snapshot']
    require(len(heads) == 1 and heads[0].get('id') == snapshot
            and re.fullmatch('[0-9a-f]{64}', heads[0].get('tree', '')), 'Snapshot identity mismatch')
    actual = {}
    for node in nodes:
        if node.get('struct_type') != 'node':
            continue
        require(node.get('type') in ('file', 'dir'), 'Special archived file refused')
        raw = node.get('path', '')
        require(raw.startswith('/') and _safe(raw[1:]), 'Unsafe snapshot path')
        if node['type'] == 'file':
            name = raw[1:]
            require(name not in actual, 'Duplicate snapshot path')
            actual[name] = node.get('size')
    require(actual == {name: row['bytes'] for name, row in files.items()}, 'Snapshot inventory differs')
    return {'snapshot_id': snapshot, 'tree_id': heads[0].get('tree'), 'file_count': len(actual)}


def _verify_tar(stream, files):
    actual = {}
    try:
        with tarfile.open(fileobj=stream, mode='r|') as archive:
            for member in archive:
                raw = member.name
                name = raw[1:] if raw.startswith('/') else raw
                if member.isdir():
                    if raw in ('', '.', '/'):
                        continue
                    require(_safe(name.rstrip('/')), 'Unsafe archive directory')
                    continue
                require(member.isfile() and _safe(name) and name in files and name not in actual,
                        'Unsafe, special or duplicate archive file')
                require(member.size == files[name]['bytes'], 'Archive file size mismatch')
                reader = archive.extractfile(member)
                checksum = hashlib.sha256()
                count = 0
                for block in iter(lambda: reader.read(1024 * 1024), b''):
                    count += len(block)
                    checksum.update(block)
                    require(count <= member.size, 'Archive file exceeds declared size')
                actual[name] = {'bytes': count, 'sha256': checksum.hexdigest()}
                require(actual[name] == files[name], 'Archive actual bytes differ')
        # Consume the complete authenticated process output, including TAR pads.
        while stream.read(1024 * 1024):
            pass
    except tarfile.TarError as error:
        raise NightlyBackupError('Archive stream is truncated or invalid') from error
    require(actual == files, 'Archive complete actual-byte inventory differs')
    return {'all_files_sha256_match': True, 'file_count': len(actual),
            'inventory_sha256': restic_backup.inventory_digest(files)}


def _verify_stream(repo, snapshot, files):
    command, env = repo.command('dump', '--archive', 'tar', snapshot, '/')
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, cwd=repo.project, env=env, stdout=subprocess.PIPE, stderr=errors)
        deadline = threading.Timer(900, process.kill)
        deadline.daemon = True
        deadline.start()
        try:
            result = _verify_tar(process.stdout, files)
            require(process.wait(timeout=30) == 0, 'Authenticated archive process failed')
            return result
        finally:
            deadline.cancel()
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()


def _project_key(project):
    return hashlib.sha256(os.path.normcase(str(project)).encode('utf-8')).hexdigest()[:24]


def _success(project, day, archive_root):
    path = project / STATE / 'success' / (day + '.json')
    if not path.exists():
        return None
    marker = _json(path)
    manifest = Path(marker.get('manifest_path', ''))
    require(manifest.is_absolute() and manifest.is_relative_to(archive_root) and manifest.name == 'manifest.json',
            'Success marker outside configured destination')
    backup_store._ordinary_directory_path(manifest.parent)
    require(backup_store._hash(manifest) == marker.get('manifest_sha256'), 'Success manifest changed')
    value = _json(manifest)
    require(value.get('schema') == SCHEMA and value.get('business_date') == day
            and value.get('project_key') == _project_key(project) and value.get('status') == 'succeeded'
            and value.get('source_unchanged') is True and value.get('restore_validation_ok') is True
            and value.get('archive_content', {}).get('all_files_sha256_match') is True,
            'Success marker is not a verified nightly backup')
    require(isinstance(value.get('snapshot_started_at'), str), 'Success snapshot timestamp missing')
    scheduled = datetime.fromisoformat(day).replace(hour=23, tzinfo=BEIJING)
    # A valid daytime manual drill must never satisfy that evening's scheduled
    # recovery point. Older manual markers are conservatively ignored too.
    if _moment(value.get('snapshot_started_at')) < scheduled:
        return None
    require((archive_root / 'repository/config').is_file(), 'Successful archive repository unavailable')
    return {'receipt_path': str(path), 'output_path': str(manifest.parent), 'manifest_path': str(manifest)}


def check_due(project, at=None, policy=None, *, run_now=False):
    project = backup_store._ordinary_directory_path(Path(project).expanduser()).resolve()
    point = _moment(at)
    policy = validate_backup_policy(policy) if policy is not None else read_backup_policy(project)
    if policy.get('schema') != 'pdd-backup-policy-v2' or policy.get('mode') != 'daily':
        return {'status': 'not_due', 'reason': 'daily_policy_disabled', 'checked_at': _stamp(point)}
    local = point.astimezone(BEIJING)
    scheduled = local.replace(hour=23, minute=0, second=0, microsecond=0)
    if not run_now and point < scheduled:
        scheduled -= timedelta(days=1)
    day = (local if run_now else scheduled).date().isoformat()
    result = {'business_date': day, 'scheduled_at': _stamp(scheduled), 'checked_at': _stamp(point),
              'explicit_run_now': bool(run_now), 'project_key': _project_key(project)}
    if not run_now and 'activated_at' in policy and scheduled < _moment(policy['activated_at']):
        return {**result, 'status': 'not_due', 'reason': 'first_due_after_activation'}
    destination = backup_store._ordinary_directory_path(Path(policy['destination']).expanduser()).resolve()
    require(not destination.is_relative_to(project) and not project.is_relative_to(destination),
            'Backup destination must be separate from project')
    root = destination / _project_key(project)
    successful = _success(project, day, root)
    return {**result, 'status': 'unchanged' if successful else 'due',
            'reason': 'verified_business_day_already_backed_up' if successful else 'latest_due_business_day',
            'archive_root': str(root), **(successful or {})}


def _record(project, attempt, result):
    value = {**result, 'attempt_id': attempt, 'recorded_at': _stamp()}
    path = project / STATE / 'attempts' / (attempt + '.json')
    _atomic(path, value)
    _atomic(project / STATE / 'last_result.json', {**value, 'receipt_path': str(path)})
    return {**value, 'receipt_path': str(path)}


def _failure_diagnostics(stage, error, timings, started):
    """Fixed codes and numeric timings only; never copy exception text/paths."""
    code = getattr(error, 'diagnostic_code', None)
    if not isinstance(code, str) or code not in FAILURE_CODES:
        code = ('storage_or_lock_unavailable' if isinstance(error, (sqlite3.OperationalError, OSError))
                else 'unexpected_exception')
    safe_timings = {key: value for key, value in timings.items()
                    if key in TIMING_FIELDS and type(value) in (int, float)
                    and math.isfinite(value) and value >= 0}
    safe_timings['elapsed_seconds'] = round(time.perf_counter() - started, 3)
    return {'failure_stage': stage if isinstance(stage, str) and stage in FAILURE_STAGES else 'unknown',
            'failure_code': code, 'timings': safe_timings}


def run_due(project, at=None, *, run_now=False, policy=None, backend_factory=None):
    """Run at most one latest-due backup; never fabricate older point-in-time data."""
    project = backup_store._ordinary_directory_path(Path(project).expanduser()).resolve()
    attempt = uuid.uuid4().hex
    started = time.perf_counter()
    base = {'business_date': None, 'website_collection_performed': False}
    output = None
    stage = 'due_check'
    timings = {}
    try:
        due = check_due(project, at, policy, run_now=run_now)
        base.update(due)
        if due['status'] != 'due':
            # Repeated scheduler checks must not generate an endless attempt log.
            return due
        stage = 'maintenance_gate'
        with maintenance_lock(project, blocking=False), _legacy_locks(project):
            stage = 'due_check'
            due = check_due(project, at, policy, run_now=run_now)
            base.update(due)
            if due['status'] != 'due':
                return due
            stage = 'operation_check'
            reasons = busy_reasons(project, legacy_locked=True)
            if reasons:
                return _record(project, attempt, {**base, 'status': 'deferred', 'reason': reasons[0], 'busy_reasons': reasons})
            stage = 'output_prepare'
            archive_root = Path(due['archive_root'])
            backup_store._ordinary_directory_path(archive_root)
            archive_root.mkdir(parents=True, exist_ok=True)
            output = archive_root / (due['business_date'] + '_' + attempt)
            output.mkdir(exist_ok=False)
            base['output_path'] = str(output)
            backup_store._write_json(output / 'INCOMPLETE.json', {**base, 'status': 'incomplete', 'attempt_id': attempt})
            stage = 'paired_database_lock'
            with backup_store._paired_locks(project):
                snapshot_started_at = _stamp(_moment(at))
                tick = time.perf_counter()
                stage = 'inventory_before'
                before, excluded = inventory(project)
                timings['inventory_before_seconds'] = round(time.perf_counter() - tick, 3)
                stage = 'freeze_check_before_archive'
                require(not busy_reasons(project, legacy_locked=True), 'Operation started during backup freeze')
                stage = 'repository_setup'
                repo = (backend_factory or NightlyRepository)(project, archive_root)
                stage = 'repository_lock'
                with restic_backup.state_lock(repo.state):
                    stage = 'repository_initialize'
                    identity = repo.initialize()
                    require(re.fullmatch('[0-9a-f]{64}', identity or ''), 'Invalid authenticated repository identity')
                    tick = time.perf_counter()
                    stage = 'archive_write'
                    snapshot = _archive(repo, before, output)
                    stage = 'archive_paths'
                    tree = _verify_paths(repo, snapshot, before)
                    timings['archive_seconds'] = round(time.perf_counter() - tick, 3)
                    tick = time.perf_counter()
                    stage = 'archive_content'
                    content = _verify_stream(repo, snapshot, before)
                    timings['content_read_seconds'] = round(time.perf_counter() - tick, 3)
                    stage = 'restore_write'
                    restored = output / 'restored'
                    restored.mkdir(exist_ok=False)
                    tick = time.perf_counter()
                    repo.restore(snapshot, restored, paired_only=False)
                    stage = 'restore_inventory'
                    require(_tree_inventory(restored) == before, 'Independent restore actual bytes differ')
                    stage = 'restore_validator_load'
                    validate, validator_sha = backup_store._load_validator(restored)
                    stage = 'restore_validate'
                    validation = validate(restored / 'data')
                    require(validation.get('ok') is True, 'Restored paired databases failed validation')
                    # Validators are also part of the restore inventory. Mutation
                    # by validation or any legacy writer must not escape detection.
                    stage = 'restore_inventory_after_validation'
                    require(_tree_inventory(restored) == before, 'Independent restore changed during validation')
                    timings['restore_validation_seconds'] = round(time.perf_counter() - tick, 3)
                    tick = time.perf_counter()
                    stage = 'inventory_after'
                    after, excluded_after = inventory(project)
                    def business_exclusions(items):
                        return {name: why for name, why in items.items()
                                if why != 'nightly_orchestration_status_not_business_state'}
                    require(after == before and business_exclusions(excluded_after) == business_exclusions(excluded),
                            'Frozen public snapshot changed')
                    stage = 'freeze_check_after_archive'
                    require(not busy_reasons(project, legacy_locked=True), 'Operation started during backup freeze')
                    stage = 'repository_identity'
                    require(repo.repository_id() == identity, 'Repository authentication identity changed')
                    timings['inventory_after_seconds'] = round(time.perf_counter() - tick, 3)
                    stage = 'receipt_commit'
                    backup_store._write_json(output / 'restore_validation.json', validation)
                    manifest = {'schema': SCHEMA, 'status': 'succeeded', 'business_date': due['business_date'],
                                'project_key': due['project_key'], 'scheduled_at': due['scheduled_at'],
                                'snapshot_started_at': snapshot_started_at, 'completed_at': _stamp(),
                                'explicit_run_now': bool(run_now), 'attempt_id': attempt,
                                'scope': ['paired_databases', 'schema', 'sources', 'public_state', 'public_python_code'],
                                'excluded': excluded, 'files': before,
                                'inventory_sha256': restic_backup.inventory_digest(before),
                                'source_unchanged': True, 'restore_validation_ok': True,
                                'validator_sha256': validator_sha, 'archive_content': content,
                                'archive': {**tree, 'repository_path': str(repo.repo), 'repository_id': identity,
                                            'restic_version': restic_backup.VERSION,
                                            'pinned_executable_sha256': restic_backup.EXECUTABLE_SHA256},
                                'timings': {**timings, 'elapsed_seconds': round(time.perf_counter() - started, 3)}}
                    # This is the final evidence commit; failed attempts keep
                    # INCOMPLETE and never get a manifest or successful-day marker.
                    backup_store._write_json(output / 'manifest.json', manifest)
                    marker = {'schema': SCHEMA, 'business_date': due['business_date'],
                              'manifest_path': str(output / 'manifest.json'),
                              'manifest_sha256': backup_store._hash(output / 'manifest.json'),
                              'snapshot_id': snapshot, 'completed_at': manifest['completed_at']}
                    if _moment(due['checked_at']) >= _moment(due['scheduled_at']):
                        _atomic(project / STATE / 'success' / (due['business_date'] + '.json'), marker)
                    else:
                        _atomic(project / STATE / 'manual' / (attempt + '.json'), marker)
                    try:
                        (output / 'INCOMPLETE.json').unlink()
                    except OSError:
                        # The verified manifest and successful-day marker are
                        # already committed. A redundant failed-evidence marker
                        # cannot invalidate an otherwise authenticated backup.
                        pass
            stage = 'result_record'
            return _record(project, attempt, {**base, 'status': 'succeeded', 'reason': 'verified_full_public_restore',
                                             'snapshot_id': snapshot, 'manifest_path': str(output / 'manifest.json'),
                                             'timings': manifest['timings']})
    except MaintenanceBusy:
        return _record(project, attempt, {**base, 'status': 'deferred', 'reason': 'project_operation_in_progress'})
    except (sqlite3.OperationalError, OSError) as error:
        return _record(project, attempt, {**base, 'status': 'deferred', 'reason': 'storage_or_lock_unavailable',
                                         'error_type': type(error).__name__,
                                         **_failure_diagnostics(stage, error, timings, started)})
    except Exception as error:
        # Exception text can contain user data or credential paths: expose only
        # the safe class and a fixed category; detailed evidence stays incomplete.
        return _record(project, attempt, {**base, 'status': 'failed', 'reason': 'backup_verification_failed',
                                         'error_type': type(error).__name__,
                                         **_failure_diagnostics(stage, error, timings, started)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check-only', 'check-due', 'run-due', 'run-now'))
    parser.add_argument('--project', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = (check_due(args.project) if args.command in ('check-only', 'check-due')
                  else run_due(args.project, run_now=args.command == 'run-now'))
    except Exception as error:
        result = {'status': 'failed', 'reason': 'backup_preflight_failed', 'error_type': type(error).__name__}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 1 if result['status'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())
