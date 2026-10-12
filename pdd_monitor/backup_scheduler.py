"""Local deterministic daily-backup scheduler and a read-only status view."""
from datetime import date, datetime, timezone, timedelta
import json
import os
from pathlib import Path
import stat
import subprocess
import threading
import uuid

from .backup_policy import read_backup_policy
from .project_maintenance import maintenance_status


_RESULT_FIELDS = ('status', 'business_date', 'scheduled_at', 'receipt_path', 'output_path', 'error_type')
_RESULT_STATUSES = {'succeeded', 'deferred', 'not_due', 'unchanged', 'failed'}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _regular(path):
    attributes = path.lstat()
    if (not stat.S_ISREG(attributes.st_mode) or path.is_symlink()
            or getattr(attributes, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
        raise OSError('Backup program and status must be ordinary files')


def _safe_result(result):
    if not isinstance(result, dict) or result.get('status') not in _RESULT_STATUSES:
        raise ValueError('Invalid nightly backup result')
    value = {key: result[key] for key in _RESULT_FIELDS if key in result
             and (result[key] is None or isinstance(result[key], str))}
    if 'failure_stage' in result or 'failure_code' in result:
        from scripts.nightly_backup import FAILURE_STAGES, FAILURE_CODES
        for key, allowed in (('failure_stage', FAILURE_STAGES), ('failure_code', FAILURE_CODES)):
            if isinstance(result.get(key), str) and result[key] in allowed:
                value[key] = result[key]
    return value


def run_backup_program(project):
    """Run the fixed project program; it decides due dates and owns the gate."""
    project = Path(project).resolve()
    interpreter = project / 'runtime/python/python.exe'
    script = project / 'scripts/nightly_backup.py'
    _regular(interpreter)
    _regular(script)
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
    result = subprocess.run(
        [str(interpreter), '-I', str(script), 'run-due', '--project', str(project)],
        cwd=str(project), env=environment, capture_output=True, text=True,
        encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    # Do not copy stderr or exception messages into the local status endpoint.
    # The program owns durable attempts/receipts and never needs model tokens.
    if len(result.stdout) > 1024 * 1024:
        raise ValueError('Nightly backup result exceeds the status limit')
    parsed = _safe_result(json.loads(result.stdout))
    if result.returncode and parsed['status'] not in ('failed', 'deferred'):
        raise ValueError('Nightly backup process failed without a failure result')
    return parsed



def _status_json(project, path):
    """Read bounded orchestration evidence without touching a backup archive."""
    project, path = Path(project).resolve(), Path(path)
    current = project
    for part in path.relative_to(project).parts[:-1]:
        current = current / part
        if os.path.lexists(current):
            info = current.lstat()
            if (not stat.S_ISDIR(info.st_mode) or current.is_symlink()
                    or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
                raise OSError('Backup pause evidence directory must be ordinary')
    if not os.path.lexists(path):
        return None
    _regular(path)
    info = path.stat()
    if info.st_nlink != 1 or not 0 < info.st_size <= 64 * 1024:
        raise ValueError('Backup pause evidence exceeds ordinary bounded metadata')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Backup pause evidence must be an object')
    return value


def _automatic_day(policy, point):
    """The backup program still decides due/activation/success and validates data."""
    if not isinstance(point, datetime) or point.tzinfo is None:
        raise ValueError('Scheduler clock must have an explicit timezone')
    local = point.astimezone(timezone(timedelta(hours=8)))
    scheduled = local.replace(hour=23, minute=0, second=0, microsecond=0)
    if local < scheduled:
        scheduled -= timedelta(days=1)
    return scheduled.date().isoformat()


def _pause_path(project):
    return Path(project) / 'state/nightly_backups/automatic_failure_pause.json'


def _persist_pause(project, day, result, *, resolved=False):
    path = _pause_path(project)
    _status_json(project, path)  # Reject redirected/linked existing state first.
    path.parent.mkdir(parents=True, exist_ok=True)
    value = {'schema': 'pdd-automatic-backup-pause-v1', 'business_date': day,
             'resolved': resolved, 'recorded_at': _now(),
             'error_type': result.get('error_type') if isinstance(result.get('error_type'), str) else None}
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _paused_business_day(project, day):
    """Immutable failed attempts survive deferred overwrites and service restarts."""
    folder = Path(project) / 'state/nightly_backups'
    last = _status_json(project, folder / 'last_result.json')
    successful = _status_json(project, folder / 'success' / (day + '.json'))
    if successful is not None:
        # This reads only the original marker/manifest. The original protocol
        # verifies its exact business date, SHA and full-restore proof.
        from scripts.nightly_backup import _success, _project_key
        policy = read_backup_policy(project)
        archive_root = Path(policy['destination']).expanduser().resolve() / _project_key(Path(project).resolve())
        if _success(Path(project).resolve(), day, archive_root):
            return False
    # A later original-protocol success supersedes a failure; no receipt is edited.
    if last and last.get('business_date') == day and last.get('status') in ('succeeded', 'unchanged'):
        return False
    pause = _status_json(project, _pause_path(project))
    if pause and pause.get('schema') != 'pdd-automatic-backup-pause-v1':
        raise ValueError('Backup pause schema is unconfirmed')
    known_days = [value['business_date'] for value in (pause, last)
                  if value and isinstance(value.get('business_date'), str)]
    # A prior period's failure cannot stop every subsequent 23:00 period, even
    # if many years of immutable receipts exist. Do not scan old history here.
    if known_days and all(date.fromisoformat(value) < date.fromisoformat(day) for value in known_days):
        return False
    if pause and pause.get('business_date') == day:
        if type(pause.get('resolved')) is not bool:
            raise ValueError('Backup pause resolution is unconfirmed')
        return not pause['resolved']
    if last and last.get('business_date') == day and last.get('status') == 'failed':
        return True
    attempts = folder / 'attempts'
    # Validate the directory even if it contains no receipts.
    _status_json(project, attempts / '__not_a_receipt__.json')
    if not attempts.is_dir():
        return False
    scheduled = datetime.fromisoformat(day).replace(hour=23, tzinfo=timezone(timedelta(hours=8)))
    paths = [path for path in attempts.glob('*.json') if path.lstat().st_mtime >= scheduled.timestamp()]
    if len(paths) > 2000:
        # Unknown evidence must not permit another expensive automatic backup.
        raise ValueError('Current backup-period history exceeds automatic review bound')
    events = []
    unordered_failure = False
    for path in paths:
        value = _status_json(project, path)
        if not value or value.get('business_date') != day or value.get('status') not in ('failed', 'succeeded', 'unchanged'):
            continue
        try:
            point = datetime.fromisoformat(value['recorded_at'].replace('Z', '+00:00'))
            if point.tzinfo is None:
                raise ValueError('Original attempt time must have a timezone')
        except (KeyError, TypeError, ValueError, AttributeError):
            unordered_failure |= value['status'] == 'failed'
            continue
        events.append((point, value['status']))
    if unordered_failure:
        return True  # Missing ordering evidence cannot prove a later success.
    if not events:
        return False
    latest = max(point for point, _ in events)
    outcomes = {status for point, status in events if point == latest}
    return 'failed' in outcomes  # Equal-time conflicting outcomes stay paused.


class BackupScheduler:
    def __init__(self, project, *, runner=None, interval_seconds=60, clock=None):
        self.project = Path(project).resolve()
        self.runner = runner or run_backup_program
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if interval_seconds <= 0:
            raise ValueError('Backup scheduler interval must be positive')
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._state_lock = threading.Lock()
        self._tick_lock = threading.Lock()
        self._thread = None
        self._state = {'status': 'stopped', 'running': False, 'last_checked_at': None}

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError('Backup scheduler can only be started once')
        self._thread = threading.Thread(target=self._loop, name='pdd-nightly-backup', daemon=True)
        self._thread.start()
        return self

    def _loop(self):
        # The startup check also catches a missed 23:00 after a shutdown. The
        # backup program enforces activated_at and success-by-business-date.
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.interval_seconds)
        with self._state_lock:
            self._state.update(status='stopped', running=False)

    def tick(self, *, manual_retry=False):
        if type(manual_retry) is not bool:
            raise TypeError("Manual retry must be an explicit boolean")
        if not self._tick_lock.acquire(blocking=False):
            return {'status': 'deferred'}
        with self._state_lock:
            self._state.update(status='checking', last_checked_at=_now())
        day = None
        try:
            policy = read_backup_policy(self.project)
            if policy['schema'] != 'pdd-backup-policy-v2' or policy['mode'] != 'daily':
                with self._state_lock:
                    self._state['status'] = 'disabled'
                return {'status': 'not_due'}
            day = _automatic_day(policy, self.clock())
            if not manual_retry and _paused_business_day(self.project, day):
                result = {'status': 'paused', 'business_date': day,
                          'reason': 'automatic_backup_failed_requires_review',
                          'message': '本期备份失败，自动重试已暂停；原失败记录保留。可检查原因后明确手动重试。'}
                with self._state_lock:
                    self._state.update(status='paused', last_result=result)
                return result
            with self._state_lock:
                self._state.update(status='running', running=True)
            result = _safe_result(self.runner(self.project))
            if result['status'] == 'failed':
                _persist_pause(self.project, day, result)
            elif result['status'] in ('succeeded', 'unchanged'):
                _persist_pause(self.project, day, result, resolved=True)
            with self._state_lock:
                self._state.update(status=result['status'], last_result=result)
            return result
        except Exception as exc:
            result = {'status': 'failed', 'error_type': type(exc).__name__}
            if day is not None:
                try:
                    _persist_pause(self.project, day, result)
                except (OSError, ValueError, TypeError):
                    pass  # A failed evidence read never invokes the runner.
            with self._state_lock:
                self._state.update(status='failed', last_result=result)
            return result
        finally:
            with self._state_lock:
                self._state['running'] = False
            self._tick_lock.release()

    def close(self, timeout=5):
        """Stop new checks. An active verified backup is allowed to finish."""
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=timeout)
        return self._thread is None or not self._thread.is_alive()

    def status(self):
        with self._state_lock:
            return dict(self._state)


def read_backup_status(project, scheduler=None):
    """No backup, due check, subprocess, or status-file write occurs here."""
    policy = read_backup_policy(project)
    enabled = policy['schema'] == 'pdd-backup-policy-v2' and policy['mode'] == 'daily'
    result = None
    path = Path(project) / 'state/nightly_backups/last_result.json'
    for folder in (Path(project) / 'state', path.parent):
        if os.path.lexists(folder):
            attributes = folder.lstat()
            if (not stat.S_ISDIR(attributes.st_mode) or folder.is_symlink()
                    or getattr(attributes, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
                raise OSError('Backup status parent must be an ordinary directory')
    if path.exists():
        _regular(path)
        if path.stat().st_size > 256 * 1024:
            raise ValueError('Nightly backup status exceeds the size limit')
        result = _safe_result(json.loads(path.read_text(encoding='utf-8')))
    safe_policy = {key: policy[key] for key in
                   ('schema', 'mode', 'time', 'timezone', 'destination', 'activated_at') if key in policy}
    return {'enabled': enabled, 'policy': safe_policy,
            'scheduler': scheduler.status() if scheduler is not None else {'status': 'stopped', 'running': False},
            'maintenance': maintenance_status(project), 'last_result': result}
