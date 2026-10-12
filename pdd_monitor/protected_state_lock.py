"""Protect mutable business state from both live work and retained capture leases.

This is not the owner recovery gate. Capture/release/recovery continue to use
project_maintenance.maintenance_lock; ordinary business edits use this context.
The journal is opened read-only and never initialized, repaired or unlocked.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3

from .project_maintenance import maintenance_lock, MaintenanceBusy, _ordinary


class ProtectedStateBusy(MaintenanceBusy):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def _path(project, relative, *, directory=False):
    current = project
    parts = Path(relative).parts
    for index, part in enumerate(parts):
        current = current/part
        if os.path.lexists(current):
            attributes = _ordinary(current, directory=index < len(parts)-1 or directory)
            if index == len(parts)-1 and not directory and attributes.st_nlink != 1:
                raise OSError('Protected-state evidence must be one ordinary file')
    return current


def _has_capture_history(project):
    """A missing journal is only harmless before the first actual capture."""
    for relative in ('state/capture_jobs', 'state/collection_attempts'):
        folder = _path(project, relative, directory=True)
        if folder.exists() and next(folder.iterdir(), None) is not None:
            return True
    sources = _path(project, 'sources', directory=True)
    if sources.exists() and next(sources.glob('capture_*'), None) is not None:
        return True
    settings = _path(project, 'state/local_collection/settings.json')
    if not settings.exists():
        return False
    if not 0 < settings.stat().st_size <= 32*1024*1024:
        raise ValueError('Unknown capture history size')
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError('Duplicate capture history key')
            result[key] = value
        return result
    raw = settings.read_bytes()
    state = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite capture history')))
    if (not isinstance(state, dict) or type(state.get('version')) is not int
            or state['version'] != 1 or not isinstance(state.get('jobs'), list)):
        raise ValueError('Unknown capture history')
    for job in state['jobs']:
        if not isinstance(job, dict) or not isinstance(job.get('kind'), str) or not isinstance(job.get('status'), str):
            raise ValueError('Unknown capture history row')
        if job['kind'] not in ('shop','probe','sku','sku_batch') or job['status'] not in (
                'queued','running','complete','partial','needs_login','needs_url',
                'needs_browser','manual_review','failed','cancelled','interrupted',
                'missed','not_started','awaiting_host','host_claiming','host_claimed','validating'):
            raise ValueError('Unknown capture history state')
        if (job.get('capture_job_id') or job.get('attempt_id') or job.get('host_attempt_open')
                or job['kind'] != 'probe' and (job.get('started_at')
                    or job['status'] not in ('queued', 'missed', 'not_started', 'cancelled','awaiting_host'))):
            return True
    if settings.read_bytes() != raw:
        raise ValueError('Capture history changed while checking')
    return False


def _open_clear_journal(project):
    journal = _path(project, 'state/collection_attempts/journal.sqlite3')
    if not journal.exists():
        if _has_capture_history(project):
            raise ProtectedStateBusy('capture_journal_unconfirmed', '已有采集记录，但采集日志缺失；请求已保留，等待核对原任务。')
        return None
    if not 0 < journal.stat().st_size <= 128*1024*1024:
        raise ValueError('Unknown collection journal size')
    # The authoritative journal uses DELETE mode. Do not open a WAL journal
    # and risk SQLite creating or changing sidecar files during a read.
    if any(os.path.lexists(str(journal)+suffix) for suffix in ('-wal','-shm','-journal')):
        raise ValueError('Unconfirmed journal sidecar state')
    before = journal.stat()
    connection = sqlite3.connect(journal.absolute().as_uri()+'?mode=ro', uri=True, timeout=.1, isolation_level=None)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA busy_timeout=100')
        connection.execute('BEGIN')
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version not in (1,2) or connection.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'delete':
            raise ValueError('Unknown collection journal version')
        # Any holder blocks ordinary mutations, even expired or locally failed.
        # Tokens, URLs and leases are not returned to ordinary editing callers.
        if connection.execute('SELECT attempt_id FROM active_lock LIMIT 1').fetchone() is not None:
            raise ProtectedStateBusy('capture_lock_held', '原采集保存锁仍保留；本次请求已排队，等待原任务完成或复核。')
        required = ('attempts','active_lock','events','configuration')+ (('scheduler_events',) if version == 2 else ())
        known_tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(required).issubset(known_tables):
            raise ValueError('Incomplete authoritative journal schema')
        for table, columns in (('active_lock','lock_id,attempt_id,owner_token,lease_expires_at'),
                ('events','event_id,attempt_id,recorded_at,event_type,payload_json'),
                ('configuration','config_id,scheduler_state,recorded_at')):
            connection.execute(f'SELECT {columns} FROM {table} LIMIT 0')
        if version == 2:
            connection.execute('SELECT event_id,recorded_at,effective_at,scheduler_state FROM scheduler_events LIMIT 0')
        for attempt_id, status in connection.execute('SELECT attempt_id,status FROM attempts'):
            if not isinstance(attempt_id,str) or not re.fullmatch(r'attempt_[0-9a-f]{32}',attempt_id) or status not in ('complete','partial','failed','missed'):
                raise ValueError('Unclosed or unknown collection attempt without a confirmed lease')
        after = _path(project, 'state/collection_attempts/journal.sqlite3').stat()
        if (before.st_dev,before.st_ino) != (after.st_dev,after.st_ino):
            raise OSError('Collection journal replaced while checking')
        return connection
    except BaseException:
        connection.close()
        raise


@contextmanager
def protected_state_lock(project, blocking=False):
    """Nonblocking gate; retain a journal read transaction through the edit."""
    if blocking is not False:
        raise TypeError('Protected business edits use a nonblocking gate')
    with maintenance_lock(project, blocking=False):
        connection = None
        try:
            try:
                connection = _open_clear_journal(Path(project).absolute())
            except ProtectedStateBusy:
                raise
            except (OSError,ValueError,TypeError,sqlite3.Error) as error:
                raise ProtectedStateBusy('capture_journal_unconfirmed', '采集锁或历史状态无法确认；本次请求保留，等待核对原任务。') from error
            yield
        finally:
            if connection is not None:
                connection.close()
