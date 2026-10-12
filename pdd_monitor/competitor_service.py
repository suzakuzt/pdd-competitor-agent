"""Candidate: durable asynchronous registry/settings requests behind publication gate.

HTTP never changes protected registry state. The shared project gate covers both
the mutation and canonical publication. Requests live in local_collection, which
release_snapshot.public_state deliberately excludes.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from .competitor_registry import _target, build_targets, register_target, set_target_tracking
from .project_maintenance import MaintenanceBusy
from .protected_state_lock import protected_state_lock as maintenance_lock
from .shop_tracking import TrackingBusy, TrackingConflict

MAX_BODY_BYTES = 32768
MAX_SNAPSHOT_BYTES = 256 * 1024 * 1024
MAX_PENDING_JOBS = 64
JOB_ID = re.compile(r'intake_[0-9a-f]{32}')
ACTIVE = {'queued', 'running'}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def allowed_competitor_request(headers, port, *, write=False):
    host = headers.get('Host', '')
    if host not in (f'127.0.0.1:{port}', f'localhost:{port}'):
        return False
    origin = 'http://' + host
    if headers.get('Origin') and headers['Origin'] != origin:
        return False
    if headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
        return False
    if headers.get('Referer'):
        try:
            reference = urlsplit(headers['Referer'])
        except ValueError:
            return False
        if reference.scheme + '://' + reference.netloc != origin:
            return False
    if write:
        if headers.get('Origin') != origin or headers.get('Transfer-Encoding'):
            return False
        if headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json':
            return False
        length = headers.get('Content-Length', '')
        return isinstance(length, str) and bool(re.fullmatch(r'[0-9]{1,6}', length)) and 0 < int(length) <= MAX_BODY_BYTES
    return True


def decode_competitor_payload(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BODY_BYTES:
        raise ValueError('登记请求必须为有限大小的 JSON')
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError('登记请求不能有重复字段')
            result[key] = value
        return result
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('登记请求不能包含非法数值')))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError('登记请求不是有效的 UTF-8 JSON') from error


def _read_runs(project):
    from .shop_run_summary import read_run_summaries
    return read_run_summaries(project)


class CompetitorService:
    def __init__(self, project, publisher, runs_provider=None, *, autostart=True):
        self.project = Path(project)
        if not callable(publisher):
            raise TypeError('canonical publisher is required')
        self.publisher = publisher
        self.runs_provider = runs_provider or _read_runs
        self.lock = threading.RLock()
        self.jobs = {}
        self.busy = False
        self.autostart = autostart
        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self.worker = None
        self._load()
        if autostart and any(job['status'] in ACTIVE for job in self.jobs.values()):
            self._kick()

    def _path(self, job_id):
        if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
            raise ValueError('Invalid registration task ID')
        from .shop_management import _local_path
        return _local_path(self.project, 'state/local_collection/registrations/' + job_id + '.json')

    def _save(self, job):
        from .collection_service import atomic
        path = self._path(job['job_id'])
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path(job['job_id'])
        atomic(path, job)

    def _load(self):
        from .shop_management import _local_path
        root = _local_path(self.project, 'state/local_collection/registrations/.path_probe').parent
        paths = sorted(root.glob('intake_*.json')) if root.exists() else []
        if len(paths) > 4096:
            raise ValueError('Registration task archive requires review')
        for path in paths:
            self._path(path.stem)
            if path.stat().st_size > 65536:
                raise ValueError('Registration task exceeds bounded size')
            row = decode_competitor_payload(path.read_bytes())
            if (not isinstance(row, dict) or row.get('job_id') != path.stem
                    or row.get('status') not in ACTIVE | {'succeeded', 'failed', 'cancelled'}
                    or row.get('_operation') not in ('register', 'tracking')):
                raise ValueError('Invalid durable registration task')
            self._validate(row['_operation'], row.get('_payload'))
            if row['status'] == 'running':
                # Reconcile immutable registration / already saved CAS receipt;
                # never restart a browser or silently redo a changed setting.
                row.update(status='queued', stage='resume_publication',
                           message='原登记请求保留，等待安全继续保存与面板更新。')
                self._save(row)
            self.jobs[row['job_id']] = row
        self.jobs = dict(sorted(self.jobs.items(), key=lambda item: (
            item[1].get('created_at', item[1].get('started_at', '')), item[0])))

    @staticmethod
    def _public(row):
        return {key: deepcopy(value) for key, value in row.items() if not key.startswith('_')}

    def status(self, job_id):
        with self.lock:
            if not isinstance(job_id, str) or job_id not in self.jobs:
                return 404, {'status': 'failed', 'error_code': 'job_not_found', 'message': '登记任务不存在，请核对当前目标。'}
            return 200, self._public(self.jobs[job_id])

    def _runs(self):
        runs = self.runs_provider(self.project)
        if not isinstance(runs, list) or any(not isinstance(run, dict) or not isinstance(run.get('shop_id'), str) or not run['shop_id'] for run in runs):
            raise ValueError('已审轮次格式或店铺身份无效')
        return runs

    def _validate(self, operation, payload):
        if operation == 'register':
            if not isinstance(payload, dict) or set(payload) - {'name', 'url'}:
                raise ValueError('登记只接受 name 和 url 字段')
            return _target(payload.get('name'), payload.get('url'))
        if not isinstance(payload, dict) or set(payload) != {'target_id', 'status', 'expected_revision'}:
            raise ValueError('跟踪设置只接受 target_id、status 和 expected_revision')
        if not re.fullmatch(r'(target_[0-9a-f]{24}|observed_shop_[0-9a-f]{24})', str(payload['target_id'])) or payload['status'] not in ('enabled', 'paused') or type(payload['expected_revision']) is not int or payload['expected_revision'] < 0:
            raise ValueError('Invalid tracking request')
        return {'target_id': payload['target_id']}

    def _enqueue(self, operation, payload):
        candidate = self._validate(operation, payload)
        from .shop_management import require_active_target, require_active_shop
        require_active_target(self.project, candidate['target_id'], allow_unknown=operation == 'register')
        if candidate.get('shop_id'):
            require_active_shop(self.project, candidate['shop_id'])
        with self.lock:
            duplicate = next((row for row in self.jobs.values() if row['status'] in ACTIVE
                              and row['_operation'] == operation and (
                                  _target(row['_payload'].get('name'), row['_payload'].get('url'))['target_id'] == candidate['target_id']
                                  if operation == 'register' else row['_payload'] == payload)), None)
            if duplicate:
                return 202, self._public(duplicate)
            if sum(row['status'] in ACTIVE for row in self.jobs.values()) >= MAX_PENDING_JOBS:
                return 409, {'status': 'queued', 'error_code': 'registration_queue_full', 'message': '登记队列已满，原任务保留，请稍后添加。'}
            import secrets
            job_id = 'intake_' + secrets.token_hex(16)
            row = {'job_id': job_id, 'status': 'queued', 'stage': 'waiting_maintenance',
                   'started_at': _now(), 'created_at': datetime.now(timezone.utc).isoformat(timespec='microseconds'),
                   'message': '请求已保存，等待前店保存与验收结束；无需重复提交。',
                   'receipt': {'target_id': candidate['target_id'], 'website_collection_performed': False, 'dashboard_built': False},
                   '_operation': operation, '_payload': deepcopy(payload)}
            self._save(row)  # Durable acknowledgement precedes HTTP 202.
            self.jobs[job_id] = row
            response = self._public(row)
        self._kick()
        return 202, response

    def start(self, payload):
        return self._enqueue('register', payload)

    def update_tracking(self, payload):
        return self._enqueue('tracking', payload)

    def cancel(self, job_id):
        with self.lock:
            row = self.jobs.get(job_id)
            if not row:
                return self.status(job_id)
            if row['status'] != 'queued':
                return 409, self._public(row)
            row.update(status='cancelled', stage='finished', finished_at=_now(), message='排队请求已取消，原数据保留。')
            self._save(row)
            return 200, self._public(row)

    def _kick(self):
        if not self.autostart:
            return
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._loop, daemon=True, name='competitor-registration-queue')
                try:
                    self.worker.start()
                except RuntimeError:
                    self.worker = None
                    for row in self.jobs.values():
                        if row['status'] == 'queued':
                            row.update(stage='dispatcher_unavailable', message='请求已保存，后台暂未启动；无需重复提交，服务恢复后继续。')
                            self._save(row)
        self.wake.set()

    def close(self):
        self.stop_event.set()
        self.wake.set()
        if self.worker:
            self.worker.join(timeout=1)

    def _loop(self):
        while not self.stop_event.is_set():
            if not self._drain_once():
                self.wake.wait(0.5)
                self.wake.clear()

    def _drain_once(self):
        with self.lock:
            row = next((row for row in self.jobs.values() if row['status'] == 'queued'), None)
            if row is None:
                return False
            job_id = row['job_id']
        try:
            # Acquisition never waits while a service/collection mutex is held.
            with maintenance_lock(self.project, blocking=False):
                with self.lock:
                    if row['status'] != 'queued':
                        return True
                    persisted = decode_competitor_payload(self._path(job_id).read_bytes())
                    if persisted != row:
                        raise ValueError('Registration task changed before execution')
                    row.update(status='running', stage='register_target', message='正在安全保存本次请求。')
                    self._save(row)
                    self.busy = True
                self._execute(row)
                return True
        except MaintenanceBusy as error:
            with self.lock:
                message = (str(error) if hasattr(error, 'reason') else '前店正在保存与验收，本次请求已排队。')
                if row.get('message') != message or row.get('stage') != 'waiting_maintenance':
                    row.update(status='queued', stage='waiting_maintenance', message=message)
                    self._save(row)
            return False
        except Exception:
            with self.lock:
                row.update(status='failed', stage='needs_review', finished_at=_now(),
                           error_code='registration_state_unconfirmed', message='保存状态尚未确认，原请求保留，请检查本次任务。')
                self._save(row)
                self.busy = False
            return True

    def _execute(self, row):
        """Entire mutation and publication stay under the same project gate."""
        try:
            payload, operation = row['_payload'], row['_operation']
            from .shop_management import require_active_target, require_active_shop
            candidate = self._validate(operation, payload)
            require_active_target(self.project, candidate['target_id'], allow_unknown=operation == 'register')
            if candidate.get('shop_id'):
                require_active_shop(self.project, candidate['shop_id'])
            runs = self._runs()
            build_targets(self.project, runs)
            if operation == 'register':
                result = register_target(self.project, payload.get('name'), payload.get('url'))
                rows, _ = build_targets(self.project, runs)
                derived = next(item for item in rows if item['target_id'] == result['target']['target_id'])
                receipt = {'registration_status': result['status'], 'target_id': derived['target_id'],
                           'shop_id': derived.get('shop_id'), 'target_status': derived['status'],
                           'website_collection_performed': False, 'dashboard_built': False}
            elif row['receipt'].get('operation') == 'tracking':
                # A saved CAS receipt permits publication only, not a second CAS.
                receipt = deepcopy(row['receipt'])
                from .shop_tracking import read_tracking
                current, _ = read_tracking(self.project, receipt['shop_id'])
                if current['revision'] != receipt['tracking_revision'] or current['status'] != payload['status']:
                    raise ValueError('Saved tracking changed before publication resumed')
            else:
                receipt = set_target_tracking(self.project, runs, **payload)
                receipt['dashboard_built'] = False
            with self.lock:
                row.update(receipt=receipt, stage='publish_dashboard', message='请求已保存，正在更新店铺列表。')
                self._save(row)
            built = self.publisher(self.project)
            if not isinstance(built, dict) or built.get('status') != 'built':
                raise ValueError('Canonical publication did not succeed')
            with self.lock:
                row['receipt']['dashboard_built'] = True
                row.update(status='succeeded', stage='finished', finished_at=_now(),
                           message='请求和店铺列表已更新；本次没有启动网站采集。')
                self._save(row)
        except TrackingConflict as error:
            with self.lock:
                row.update(status='failed', stage='needs_review', error_code='revision_conflict', finished_at=_now(),
                           message=str(error), current_revision=error.current['revision'], current_status=error.current['status'])
                self._save(row)
        except Exception:
            with self.lock:
                row.update(status='failed', stage='needs_review', finished_at=_now(), error_code='registration_finalize_failed',
                           message='请求已保留，保存或面板更新未确认；请检查本次任务，不要重复采集。')
                self._save(row)
        finally:
            with self.lock:
                self.busy = False
