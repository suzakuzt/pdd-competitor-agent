"""Durable registration -> verified storefront; collection needs a later click.

Only an explicit registered target can enter this workflow. Browser work stays in
CollectionService's existing single queue; this module never operates a browser.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import uuid

from .competitor_registry import _read_target, _target, register_target
from .project_maintenance import MaintenanceBusy
from .protected_state_lock import protected_state_lock as maintenance_lock

ACTIVE = {'queued', 'running'}
RETRY_COLLECTION = {'manual_review', 'failed', 'interrupted', 'cancelled',
                    'needs_login', 'needs_url', 'needs_browser'}
TARGET_ID = re.compile(r'target_[0-9a-f]{24}')
ONBOARD_ID = re.compile(r'onboard_[0-9a-f]{32}')


def read_evidence(project, path):
    """Read only a bounded ordinary file under the fixed project workspace."""
    project, path = Path(project), Path(path)
    current = project
    for part in path.relative_to(project).parts:
        current = current / part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
            raise ValueError('Redirected onboarding evidence refused')
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 4 * 1024 * 1024:
        raise ValueError('Invalid onboarding evidence size/type')
    raw = path.read_bytes()
    if len(raw) != info.st_size:
        raise ValueError('Onboarding evidence changed')
    from scripts.record_verified_intake import decode
    return decode(raw), hashlib.sha256(raw).hexdigest()


def record_intake(project, evidence_path, original_url, expected_shop_id):
    from scripts.record_verified_intake import record_verified_intake
    return record_verified_intake(project, evidence_path, original_url, expected_shop_id)


class ShopOnboarding:
    def __init__(self, collection):
        self.collection = collection
        self.project = collection.project

    @property
    def rows(self):
        rows = self.collection.state.get('onboardings', [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) or not ONBOARD_ID.fullmatch(str(row.get('id', ''))) for row in rows):
            raise ValueError('Invalid saved onboarding state')
        if len({row['id'] for row in rows}) != len(rows):
            raise ValueError('Duplicate onboarding state')
        return rows

    def target(self, target_id):
        if not isinstance(target_id, str) or not TARGET_ID.fullmatch(target_id):
            raise ValueError('Invalid registered target ID')
        path = self.project / 'state/competitors/targets' / (target_id + '.json')
        try:
            row, digest = read_evidence(self.project, path)
        except FileNotFoundError as error:
            raise ValueError('Unknown registered target') from error
        validated = _read_target(path)
        if row != validated or read_evidence(self.project, path)[1] != digest:
            raise ValueError('Target registration changed')
        return row, digest

    def public(self, row, *, lightweight=False, targets=None):
        result = {key: deepcopy(row[key]) for key in (
            'id', 'target_id', 'resolved_target_id', 'shop_id', 'shop_name', 'status', 'stage',
            'verification_job_id', 'collection_job_id', 'created_at', 'ended_at',
            'message', 'reason', 'cancel_requested', 'retry_of', 'mode',
            'identified_at', 'collection_requested_at') if key in row}
        child_id = row.get('collection_job_id') or row.get('verification_job_id')
        child = next((job for job in self.collection.state['jobs'] if job['id'] == child_id), None)
        if row.get('collection_job_id') and child and (
                child.get('kind') != 'shop' or child.get('shop_id') != row.get('shop_id')
                or child.get('onboarding_id') != row['id']):
            child = None
            result['child_scope_unconfirmed'] = True
        if child:
            # Probe bodies and evidence remain on disk; the UI needs only status.
            # The directory is a navigation/progress read, not a fresh image
            # content audit. Avoid hashing historic image BLOBs on every poll.
            job = child if lightweight else self.collection._public_job(child)
            result['job'] = {key: deepcopy(job[key]) for key in (
                'id', 'kind', 'shop_id', 'shop_name', 'status', 'message', 'reason',
                'started_at', 'ended_at', 'elapsed_seconds', 'image_summary',
                'dashboard_built', 'cancel_requested', 'ai_requests') if key in job}
            from .collection_service import public_collection_job_metadata
            result['job'].update(public_collection_job_metadata(self.project, child))
            if row['status'] in ACTIVE and child['status'] in ACTIVE:
                result['status'] = child['status']
        result.update(execution_mode='fixed_program', ai_requests=0)
        result['can_collect'] = row['status'] == 'ready' and not row.get('cancel_requested')
        result['can_retry_collection'] = False
        from .shop_management import require_active_target, ShopDeleted
        try:
            require_active_target(self.project, row['target_id'], targets, allow_unknown=bool(row.get('pending_registration')))
        except ShopDeleted:
            result.update(can_collect=False, is_deleted=True)
        if not result.get('is_deleted') and row.get('status') in RETRY_COLLECTION:
            try:
                self._retry_collection_binding(row, targets=targets)
                result['can_retry_collection'] = True
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
                pass
        return result

    def start(self, payload):
        if not isinstance(payload, dict) or set(payload) not in ({'target_id'}, {'target_id', 'retry'}, {'name', 'url'}):
            raise ValueError('Use a registered target or one explicit shop URL')
        retry = 'retry' in payload
        if retry and payload['retry'] is not True:
            raise ValueError('A retry must be explicitly requested')
        from .collection_service import TERMINAL, browser_mode, public_shop_entry_url, stamp
        from .shop_management import require_active_target, require_active_shop
        with self.collection.lock:
            if 'url' in payload:
                name, url = payload['name'], payload['url']
                if ((name is not None and (not isinstance(name, str) or len(name) > 200))
                        or not isinstance(url, str) or not 1 <= len(url) <= 4096):
                    raise ValueError('Invalid onboarding name/link')
                candidate = _target(name, url)
                require_active_target(self.project, candidate['target_id'], allow_unknown=True)
                if candidate.get('shop_id'):
                    require_active_shop(self.project, candidate['shop_id'])
                public_shop_entry_url(candidate['source_url'])
                if browser_mode(self.project) != 'local_chrome':
                    return 409, {'status': 'needs_browser', 'message': '请使用本机 Chrome 连接后开始接入。'}
                # Only local request state is saved on the HTTP path. Registry,
                # intake and browser work run from advance(), never here.
                existing = next((row for row in reversed(self.rows)
                                 if row['target_id'] == candidate['target_id']), None)
                if existing:
                    return (202 if existing['status'] in ACTIVE else 200), self.public(existing)
                if sum(row['status'] in ACTIVE for row in self.rows) >= 12:
                    return 409, {'status': 'queued', 'message': '接入队列已满，请等待当前任务结束。'}
                row = {'id': 'onboard_' + uuid.uuid4().hex,
                       'target_id': candidate['target_id'], 'original_url': candidate['source_url'],
                       'shop_name': candidate['display_name'], 'status': 'queued',
                       'mode': 'identity_only', 'stage': 'waiting_maintenance',
                       'created_at': stamp(self.collection.clock()),
                       'pending_registration': {'name': name, 'url': candidate['source_url']},
                       'message': '接入请求已保存，排队等待前店保存与验收结束；无需重复添加。'}
                rows = self.collection.state.setdefault('onboardings', [])
                rows.append(row)
                try:
                    self.collection._save()
                except OSError:
                    rows.remove(row)
                    raise
                self.collection.wake.set()
                return 202, self.public(row)
            target, digest = self.target(payload['target_id'])
            require_active_target(self.project, target['target_id'])
            existing = next((row for row in reversed(self.rows) if row['target_id'] == target['target_id']), None)
            if existing and not retry:
                return (202 if existing['status'] in ACTIVE else 200), self.public(existing)
            if retry:
                if existing is None:
                    raise ValueError('No previous onboarding attempt to retry')
                child_ids = {existing.get('verification_job_id'), existing.get('collection_job_id')} - {None}
                children = [job for job in self.collection.state['jobs'] if job['id'] in child_ids or job.get('onboarding_id') == existing['id']]
                if (existing['status'] not in TERMINAL or existing['status'] == 'complete'
                        or any(job['status'] not in TERMINAL or job['id'] == self.collection.active for job in children)
                        or not child_ids <= {job['id'] for job in children}):
                    return 409, {**self.public(existing), 'message': '仅可在未完成接入及全部子任务结束后明确重试；已完成店铺请使用本店采集入口。'}
            url = public_shop_entry_url(target.get('source_url'))
            if browser_mode(self.project) != 'local_chrome':
                return 409, {'status': 'needs_browser', 'message': '请使用本机 Chrome 连接后开始接入。'}
            if sum(job['status'] in ACTIVE for job in self.collection.state['jobs']) >= 12:
                return 409, {'status': 'queued', 'message': '采集队列已满，请等待当前任务结束。'}
            row = {'id': 'onboard_' + uuid.uuid4().hex, 'target_id': target['target_id'],
                   'target_sha256': digest, 'original_url': url, 'status': 'queued',
                   'mode': 'identity_only',
                   'stage': 'verify_storefront', 'created_at': stamp(self.collection.clock()),
                   'message': '等待打开已登记链接并核验店铺。'}
            if retry:
                row['retry_of'] = existing['id']
            rows = self.collection.state.setdefault('onboardings', [])
            rows.append(row)
            try:
                self.collection._save()
            except OSError:
                rows.remove(row)
                raise
            self.advance()
            self.collection.wake.set()
            return 202, self.public(row)

    def collect(self, payload):
        """A separate explicit action, scoped to one verified onboarding ID.

        The durable consent marker is saved before enqueueing. Restart recovery
        may finish that exact request, but adding/retrying a link never sets it.
        Completed legacy workflows return their existing result, not a new run.
        """
        if not isinstance(payload, dict) or set(payload) not in ({'id'}, {'id', 'retry'}):
            raise ValueError('Collection accepts only a verified onboarding ID')
        if 'retry' in payload:
            if payload['retry'] is not True:
                raise ValueError('Collection retry must be explicitly requested')
            return self._retry_collection(payload['id'])
        from .collection_service import stamp
        from .shop_management import require_active_target
        with self.collection.lock:
            self.status(id=payload['id'])
            row = next(row for row in self.rows if row['id'] == payload['id'])
            target, digest = self.target(row['target_id'])
            require_active_target(self.project, target['target_id'])
            if digest != row['target_sha256'] or target.get('source_url') != row['original_url']:
                raise ValueError('Original registered target changed')
            capture = self.child(row, 'shop', 'collection_job_id')
            if capture:
                if capture.get('shop_id') != row.get('shop_id'):
                    raise ValueError('Existing collection scope differs')
                return (202 if capture['status'] in ACTIVE else 200), self.public(row)
            if row.get('collection_requested_at') and row['status'] in ACTIVE:
                return 202, self.public(row)
            latest = next(item for item in reversed(self.rows) if item['target_id'] == row['target_id'])
            if row['status'] != 'ready' or row.get('cancel_requested') or latest['id'] != row['id']:
                return 409, {**self.public(row), 'message': '请先完成此店铺识别，再点击开始采集。'}
            probe = self._identity_probe(row)
            if not probe or probe['status'] != 'complete':
                raise ValueError('Verified storefront worker is missing')
            identity = row.get('shop_id'), row.get('resolved_target_id')
            try:
                self.verify(row, probe)
            except MaintenanceBusy:
                # Keep this explicit consent; advance retries the same proof
                # behind the gate before it can dispatch any collection.
                pass
            if identity != (row.get('shop_id'), row.get('resolved_target_id')):
                raise ValueError('Verified storefront identity changed')
            before = deepcopy(row)
            row.update(collection_requested_at=stamp(self.collection.clock()), status='queued',
                       stage='collect_shop', message='已确认采集此店铺，等待采集器。')
            row.pop('ended_at', None)
            row.pop('reason', None)
            try:
                self.collection._save()
            except OSError:
                row.clear(); row.update(before)
                raise
            self.advance()
            self.collection.wake.set()
            return (202 if row['status'] in ACTIVE else 409), self.public(row)

    def _identity_probe(self, row):
        """A retry may reuse one immutable identity proof, never old product data."""
        source_id = row.get('identity_source_id')
        if source_id is None:
            return self.child(row, 'probe', 'verification_job_id')
        if not isinstance(source_id, str) or not ONBOARD_ID.fullmatch(source_id):
            raise ValueError('Invalid reused identity source')
        source = next((item for item in self.rows if item['id'] == source_id), None)
        if not source or source is row or source.get('identity_source_id'):
            raise ValueError('Reused identity source must be an original verification')
        for key in ('target_id', 'target_sha256', 'original_url', 'resolved_target_id',
                    'shop_id', 'shop_name', 'intake_receipt_sha256', 'identified_at'):
            if not row.get(key) or row[key] != source.get(key):
                raise ValueError('Reused identity binding differs')
        return self.child(source, 'probe', 'verification_job_id')

    def _retry_collection_binding(self, row, *, targets=None):
        """Read-only proof and occupancy checks used by both UI and action."""
        from .collection_service import TERMINAL
        from .shop_management import require_active_target, require_active_shop, _default_active_check
        if row.get('status') not in RETRY_COLLECTION or not row.get('identified_at'):
            raise ValueError('Only an identified, unsuccessful collection can be retried')
        latest = next(item for item in reversed(self.rows) if item['target_id'] == row['target_id'])
        if latest['id'] != row['id']:
            raise ValueError('Only the latest attempt can be retried')
        target, digest = self.target(row['target_id'])
        require_active_target(self.project, target['target_id'], targets)
        if digest != row.get('target_sha256') or target.get('source_url') != row.get('original_url'):
            raise ValueError('Original registered target changed')
        capture = self.child(row, 'shop', 'collection_job_id')
        if not capture or capture.get('shop_id') != row.get('shop_id') or capture.get('status') not in RETRY_COLLECTION:
            raise ValueError('A stopped unsuccessful collection is required')
        if (self.collection.active or any(job.get('status') not in TERMINAL
                or job.get('host_status_unavailable') or job.get('host_attempt_open')
                for job in self.collection.state['jobs'])):
            raise ValueError('Wait until all original workers have stopped')
        probe = self._identity_probe(row)
        if not probe or probe.get('status') != 'complete':
            raise ValueError('Original verified identity worker is missing')
        evidence, _, _, resolved, directory = self._verification_evidence(row, probe)
        if (resolved['target_id'], resolved['shop_id'], evidence['shopName']) != (
                row.get('resolved_target_id'), row.get('shop_id'), row.get('shop_name')):
            raise ValueError('Saved identity differs from its original proof')
        require_active_target(self.project, resolved['target_id'], targets)
        require_active_shop(self.project, resolved['shop_id'], targets=targets)
        stored, stored_digest = read_evidence(self.project, directory / 'intake_evidence.json')
        receipt_id = row.get('intake_receipt_sha256')
        if stored != evidence or not isinstance(receipt_id, str) or not re.fullmatch(r'[0-9a-f]{64}', receipt_id):
            raise ValueError('Saved intake binding is missing')
        receipt, _ = read_evidence(self.project, self.project / 'state/competitors/intakes' / (receipt_id + '.json'))
        computed = hashlib.sha256(json.dumps(receipt, sort_keys=True, ensure_ascii=False,
                                             separators=(',', ':')).encode('utf-8')).hexdigest()
        host = receipt.get('host_evidence', {})
        if not isinstance(host, dict):
            raise ValueError('Invalid archived identity evidence descriptor')
        if (computed != receipt_id or receipt.get('original_input_url') != row['original_url']
                or receipt.get('stable_target_id') != resolved['target_id']
                or receipt.get('shop_id') != resolved['shop_id']
                or receipt.get('observed_shop_name') != evidence['shopName']
                or receipt.get('resolved_storefront_url') != evidence['sourceUrl']
                or host.get('sha256') != stored_digest
                or host.get('file') != 'evidence/' + stored_digest + '.json'):
            raise ValueError('Saved identity receipt differs')
        if read_evidence(self.project, self.project / 'state/competitors/intakes' / host['file'])[1] != stored_digest:
            raise ValueError('Archived identity evidence changed')
        _default_active_check(self.project, {row['target_id'], resolved['target_id']}, resolved['shop_id'])
        return probe

    def _retry_collection(self, onboarding_id):
        from .collection_service import stamp
        with self.collection.lock:
            self.status(id=onboarding_id)
            original = next(item for item in self.rows if item['id'] == onboarding_id)
            existing = next((item for item in reversed(self.rows)
                             if item.get('collection_retry_of') == onboarding_id), None)
            if existing:
                return (202 if existing['status'] in ACTIVE else 200), self.public(existing)
            try:
                self._retry_collection_binding(original)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
                return 409, {**self.public(original), 'message': '本次采集尚未安全结束或身份凭证需复核；暂不能重试。'}
            row = {key: deepcopy(original[key]) for key in (
                'target_id', 'target_sha256', 'original_url', 'resolved_target_id',
                'shop_id', 'shop_name', 'intake_receipt_sha256', 'identified_at')}
            requested_at = stamp(self.collection.clock())
            row.update(id='onboard_' + uuid.uuid4().hex, status='queued', stage='collect_shop',
                       mode='identity_only', created_at=stamp(self.collection.clock()),
                       collection_requested_at=requested_at,
                       identity_source_id=original.get('identity_source_id') or original['id'],
                       collection_retry_of=original['id'], retry_of=original['id'],
                       message='店铺身份凭证已复核，正在准备重新采集本店。')
            self.rows.append(row)
            try:
                self.collection._save()
            except OSError:
                self.rows.remove(row)
                raise
            # Persist this explicit retry's consent before queueing a worker.
            # Restart advances this same row, never an additional capture.
            self.advance()
            self.collection.wake.set()
            return (202 if row['status'] in ACTIVE else 409), self.public(row)

    def status(self, *, id=None, target_id=None):
        if (id is None) == (target_id is None):
            raise ValueError('Use one onboarding selector')
        with self.collection.lock:
            if id is not None:
                if not isinstance(id, str) or not ONBOARD_ID.fullmatch(id):
                    raise ValueError('Invalid onboarding ID')
                row = next((row for row in self.rows if row['id'] == id), None)
                if row is None:
                    raise ValueError('Unknown onboarding ID')
            else:
                self.target(target_id)
                row = next((row for row in reversed(self.rows) if row['target_id'] == target_id), None)
                if row is None:
                    return {'id': None, 'target_id': target_id, 'status': 'idle', 'stage': 'idle',
                            'message': '该登记目标尚未开始接入。'}
            return self.public(row)

    def stop(self, row, status, reason, message):
        from .collection_service import stamp
        row.update(status=status, reason=reason, message=message,
                   ended_at=stamp(self.collection.clock()))
        if status not in ('complete', 'partial'):
            for child in self.collection.state['jobs']:
                if child.get('onboarding_id') == row['id'] and child['status'] == 'queued':
                    child.update(status='cancelled', reason='onboarding_stopped', ended_at=stamp(self.collection.clock()),
                                 message='接入核验已停止，未执行此排队步骤。')

    def cancel(self, payload):
        if not isinstance(payload, dict) or set(payload) != {'id'}:
            raise ValueError('Cancel accepts only an onboarding ID')
        with self.collection.lock:
            self.status(id=payload['id'])
            row = next(row for row in self.rows if row['id'] == payload['id'])
            if row['status'] not in ACTIVE:
                return 409, self.public(row)
            row['cancel_requested'] = True
            child_id = row.get('collection_job_id') or row.get('verification_job_id')
            child = next((job for job in self.collection.state['jobs'] if job['id'] == child_id), None)
            if child and child['status'] == 'running':
                from .collection_service import atomic, stamp
                atomic(self.collection.directory / child['id'] / 'cancel.json', {'requested_at': stamp(self.collection.clock())})
                child['cancel_requested'] = True
                row['message'] = '正在停止当前步骤，等待清理；不会继续下一步。'
            else:
                if child and child['status'] == 'queued':
                    from .collection_service import stamp
                    child.update(status='cancelled', ended_at=stamp(self.collection.clock()), message='接入任务已取消，未读网页。')
                self.stop(row, 'cancelled', 'operator_cancelled', '接入已取消；已保存证据与历史保留。')
            self.collection._save()
            self.collection.wake.set()
            return 200, self.public(row)

    def child(self, row, kind, id_key):
        matches = [job for job in self.collection.state['jobs'] if job.get('onboarding_id') == row['id'] and job['kind'] == kind]
        if len(matches) > 1:
            raise ValueError('Multiple onboarding children')
        found = matches[0] if matches else None
        if row.get(id_key):
            found = next((job for job in self.collection.state['jobs'] if job['id'] == row[id_key]), None)
            if not found or found['kind'] != kind or found.get('onboarding_id') != row['id']:
                raise ValueError('Missing onboarding child')
        elif found:
            row[id_key] = found['id']
        return found

    def directory(self):
        """Small read-only directory, independent of expensive dashboard builds."""
        from .collection_service import stamp
        from .competitor_registry import build_targets
        from .shop_run_summary import read_run_summaries
        runs = read_run_summaries(self.project)
        with self.collection.lock:
            targets, _ = build_targets(self.project, runs)
            latest = {}
            for row in self.rows:
                # Reuse only this request's verified catalog. Each management
                # guard still reads current metadata; action calls rebuild their
                # own identity catalog and keep the original evidence checks.
                latest[row['target_id']] = self.public(row, lightweight=True, targets=targets)
            onboardings = list(latest.values())
            for target in targets:
                busy = bool(self.collection.active or any(
                    job['status'] in ('queued', 'running', 'awaiting_host', 'host_claiming', 'awaiting_browser', 'validating')
                    or job.get('host_status_unavailable') or job.get('host_attempt_open')
                    for job in self.collection.state['jobs']) or any(row['status'] in ACTIVE for row in self.rows))
                target.update(can_delete=not busy, management_block_reason='当前仍有采集或核验任务，请结束后再删除。' if busy else None)
                own_runs = [run for run in runs if target.get('shop_id') and not target.get('identity_conflict') and run['shop_id'] == target['shop_id']]
                last = max(own_runs, key=lambda run: run['observed_to_epoch'], default=None)
                target['latest_card_count'] = last['card_count'] if last else None
                target['latest_observed_at'] = last['observed_to'] if last else None
                reference = next((run for run in own_runs if run['run_id'] == target.get('reference_run_id')), None)
                target['reference_status'] = reference['status'] if reference else None
                target['reference_end_boundary_observed'] = bool(reference and
                    type(reference.get('end_boundary_observed')) in (bool, int) and reference['end_boundary_observed'] == 1)
                own = latest.get(target['target_id'])
                if own is None and target.get('shop_id') and not target.get('identity_conflict'):
                    own = next((row for row in reversed(onboardings)
                                if row.get('shop_id') == target['shop_id']
                                and row.get('resolved_target_id') == target['target_id']), None)
                target['onboarding'] = deepcopy(own)
                latest_job = next((job for job in reversed(self.collection.state['jobs'])
                                   if target.get('shop_id') and not target.get('identity_conflict')
                                   and job.get('shop_id') == target['shop_id'] and job['kind'] == 'shop'), None)
                target['latest_collection'] = ({key: deepcopy(latest_job[key]) for key in (
                    'id', 'shop_id', 'shop_name', 'kind', 'status', 'message', 'reason',
                    'created_at', 'started_at', 'ended_at', 'progress', 'image_summary',
                    'dashboard_built', 'onboarding_id') if key in latest_job} if latest_job else None)
            from .shop_management import load_shop_management, management_categories
            management, _ = load_shop_management(self.project)
            from .shop_verification import verify_shop_directory
            return verify_shop_directory({'status': 'ok', 'targets': targets, 'onboardings': onboardings,
                    'shop_categories': management_categories(management),
                    'management_revision': targets[0]['management_revision'] if targets else management['revision'],
                    'updated_at': stamp(self.collection.clock())})

    def _verification_evidence(self, row, child):
        from .collection_service import public_shop_entry_url
        if (child.get('verify_storefront') is not True or child.get('url') != row['original_url']
                or child.get('verification_worker_completed') is not True):
            raise ValueError('Storefront worker completion not verified')
        directory = self.collection.directory / child['id']
        result, digest = read_evidence(self.project, directory / 'browser_result.json')
        page, page_digest = read_evidence(self.project, directory / 'public_page.json')
        if (digest != child.get('verification_result_sha256') or page_digest != child.get('verification_page_sha256')
                or result.get('status') != 'complete'):
            raise ValueError('Storefront evidence changed or incomplete')
        evidence = result.get('intakeEvidence')
        if not isinstance(evidence, dict) or set(evidence) != {'userShareUrl', 'shopName', 'sourceUrl', 'header', 'selectedMarkup', 'observedAt'}:
            raise ValueError('Storefront identity evidence missing')
        if any(not isinstance(value, str) or not value for value in evidence.values()):
            raise ValueError('Storefront identity evidence has invalid fields')
        if evidence['userShareUrl'] != row['original_url'] or page.get('url') != evidence['sourceUrl']:
            raise ValueError('Storefront evidence source differs')
        public_shop_entry_url(evidence['sourceUrl'])
        resolved = _target(evidence['shopName'], evidence['sourceUrl'])
        if resolved['identity_status'] != 'stable_url':
            raise ValueError('Storefront stable identity missing')
        observed = datetime.fromisoformat(evidence['observedAt'].replace('Z', '+00:00'))
        started = datetime.fromisoformat(child['started_at'].replace('Z', '+00:00'))
        if observed.tzinfo is None or observed < started or observed > datetime.now(timezone.utc):
            raise ValueError('Storefront evidence is not from this verification')
        return evidence, digest, page_digest, resolved, directory

    def verify(self, row, child):
        from .collection_service import atomic
        evidence, digest, page_digest, resolved, directory = self._verification_evidence(row, child)
        evidence_path = directory / 'intake_evidence.json'
        if evidence_path.exists():
            if read_evidence(self.project, evidence_path)[0] != evidence:
                raise ValueError('Saved intake evidence differs')
        else:
            atomic(evidence_path, evidence)
        receipt = record_intake(self.project, evidence_path, row['original_url'], resolved['shop_id'])
        if (receipt.get('target_id') != resolved['target_id'] or receipt.get('shop_id') != resolved['shop_id']
                or receipt.get('status') not in ('recorded', 'unchanged')):
            raise ValueError('Verified intake receipt differs')
        if (read_evidence(self.project, directory / 'browser_result.json')[1] != digest
                or read_evidence(self.project, directory / 'public_page.json')[1] != page_digest):
            raise ValueError('Storefront evidence changed during registration')
        # The original registration is immutable. Navigation uses the resolved
        # target; the short-link target is not silently rewritten or merged.
        row.update(resolved_target_id=resolved['target_id'], shop_id=resolved['shop_id'],
                   shop_name=evidence['shopName'], intake_receipt_sha256=receipt['receipt_sha256'])

    def advance(self):
        """Called inside the collection lock, never from a client polling loop."""
        from .collection_service import TERMINAL, confirmed_shop_release
        from .shop_management import require_active_target
        for row in self.rows:
            if row['status'] not in ACTIVE:
                continue
            before = deepcopy(row)
            try:
                # Pending rows have no public registry file yet. Cancellation
                # must be checked before registration or opening any page.
                if row.get('pending_registration'):
                    if row.get('cancel_requested'):
                        self.stop(row, 'cancelled', 'operator_cancelled', '接入排队已取消，未打开店铺。')
                        continue
                    pending = row['pending_registration']
                    if not isinstance(pending, dict) or set(pending) != {'name', 'url'}:
                        raise ValueError('Invalid deferred registration request')
                    candidate = _target(pending['name'], pending['url'])
                    if (candidate['target_id'], candidate['source_url']) != (row['target_id'], row['original_url']):
                        raise ValueError('Deferred registration scope changed')
                    from .shop_management import require_active_shop
                    # Never block while CollectionService's RLock is held.
                    with maintenance_lock(self.project, blocking=False):
                        require_active_target(self.project, candidate['target_id'], allow_unknown=True)
                        if candidate.get('shop_id'):
                            require_active_shop(self.project, candidate['shop_id'])
                        register_target(self.project, pending['name'], pending['url'])
                        registered, digest = self.target(row['target_id'])
                        if registered['source_url'] != row['original_url']:
                            raise ValueError('Deferred registered source differs')
                        row['target_sha256'] = digest
                        row.pop('pending_registration')
                        row.update(stage='verify_storefront', message='链接已登记，等待核验店铺。')
                        # A crash before this save retries the same immutable
                        # target, rather than fabricating a new request.
                        self.collection._save()
                target, digest = self.target(row['target_id'])
                require_active_target(self.project, target['target_id'])
                if digest != row['target_sha256'] or target.get('source_url') != row['original_url']:
                    raise ValueError('Original registered target changed')
                capture = self.child(row, 'shop', 'collection_job_id')
                probe = self._identity_probe(row)
                child = capture or probe
                if row.get('cancel_requested'):
                    if child and child['status'] == 'running':
                        continue
                    self.stop(row, 'cancelled', 'operator_cancelled', '接入已取消；已读取部分与历史保留。')
                    continue
                if capture:
                    if capture['shop_id'] != row.get('shop_id'):
                        raise ValueError('Collected shop differs from verified storefront')
                    if capture['status'] in TERMINAL:
                        status = capture['status']
                        reason = capture.get('reason')
                        message = capture.get('message') or '采集已结束，请核对实际保存范围。'
                        if status in ('complete', 'partial') and not confirmed_shop_release(capture, capture):
                            status, reason = 'manual_review', 'release_receipt_unconfirmed'
                            message = '采集结果未通过保存收据核验；原数据与本轮证据保留。'
                        elif status in ('complete', 'partial') and capture.get('dashboard_built') is not True:
                            status, reason = 'manual_review', reason or 'dashboard_build_unconfirmed'
                            message = '数据已保存，但面板更新尚未确认；请核对原采集任务，不重复采集。'
                        self.stop(row, status, reason or 'collection_finished', message)
                        row['stage'] = 'finished'
                    else:
                        row.update(status='running', stage='collect_shop', message=capture.get('message') or '正在采集已核验店铺。')
                    continue
                if probe is None:
                    # Avoid dispatching new browser work while publication is busy.
                    with maintenance_lock(self.project, blocking=False):
                        pass
                    code, response = self.collection.verify_storefront(row['original_url'], onboarding_id=row['id'])
                    if code != 202:
                        self.stop(row, 'failed', 'verification_not_queued', response.get('message') or '店铺核验未启动。')
                        continue
                    row['verification_job_id'] = response['job']['id']
                    row.update(status='queued', stage='verify_storefront')
                    continue
                if probe.get('cancel_requested'):
                    if probe['status'] == 'running':
                        continue
                    self.stop(row, 'cancelled', 'operator_cancelled', '核验已取消，未发起采集。')
                    continue
                if probe['status'] not in TERMINAL:
                    row.update(status=probe['status'], stage='verify_storefront', message=probe.get('message') or '正在核验店铺。')
                    continue
                if probe['status'] != 'complete':
                    self.stop(row, probe['status'], probe.get('reason') or 'verification_stopped', probe.get('message') or '店铺核验停止，未发起采集。')
                    continue
                row.update(status='running', stage='register_storefront', message='店铺已读取，正在核验并保存身份凭证。')
                self.verify(row, probe)
                if not row.get('collection_requested_at'):
                    from .collection_service import stamp
                    # Includes unfinished legacy rows: loading old state must
                    # not create a capture without the new explicit action.
                    row.update(status='ready', stage='ready', mode='identity_only',
                               identified_at=stamp(self.collection.clock()),
                               ended_at=stamp(self.collection.clock()),
                               message='店铺已识别并加入店铺列表，点击开始采集后读取商品。')
                    continue
                # Save the resolved identity before enqueueing; start's internal
                # onboarding ID reconciles a crash after the child was saved.
                self.collection._save()
                code, response = self.collection.start({'shop_id': row['shop_id'], 'kind': 'shop', 'entry_url': row['original_url']}, onboarding_id=row['id'])
                if code != 202 or not isinstance(response.get('job'), dict):
                    self.stop(row, 'manual_review', 'collection_not_queued', response.get('message') or '身份已核验，但采集未启动。')
                    continue
                capture = response['job']
                if capture.get('shop_id') != row['shop_id'] or capture.get('kind') != 'shop':
                    raise ValueError('Unexpected collection child scope')
                row.update(collection_job_id=capture['id'], status='running', stage='collect_shop', message='店铺身份已核验，等待全店采集。')
            except MaintenanceBusy:
                row.update(status='queued', stage='waiting_maintenance',
                           message='前店正在保存与验收，本次接入已排队；完成后继续原请求，无需重复采集。')
                row.pop('ended_at', None)
                row.pop('reason', None)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                self.stop(row, 'manual_review', 'onboarding_evidence_unconfirmed', '接入证据或状态未通过核验；已保存记录保留，未重复发起采集。')
            finally:
                if row != before:
                    self.collection._save()
