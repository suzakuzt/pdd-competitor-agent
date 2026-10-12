"""Explicit, shop-bound recovery. Never launches or terminates a browser."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from . import capture_control as control
from . import collection_log as journal
from .project_maintenance import maintenance_lock


class RecoveryBlocked(ValueError):
    def __init__(self, code, message, **public):
        super().__init__(message)
        self.code, self.message, self.public = code, message, public


def _ordinary_metadata(path, maximum):
    """Bind bounded JSON bytes to one independent ordinary file, including its leaf."""
    path = Path(path)
    before = path.lstat()
    if (path.is_symlink() or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or getattr(before, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
            or before.st_size > maximum):
        raise RecoveryBlocked('release_workspace_unconfirmed', '原保存元数据不是独立普通文件或超出核对范围，未继续保存。')
    with path.open('rb') as handle:
        opened = os.fstat(handle.fileno())
        raw = handle.read(maximum + 1)
    after = path.lstat()
    identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink)
    if (identity(before) != identity(opened) or identity(before) != identity(after)
            or len(raw) != before.st_size or len(raw) > maximum):
        raise RecoveryBlocked('release_scope_conflict', '原保存元数据在核对期间发生变化，未继续保存。')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate recovery metadata key')
            result[key] = value
        return result
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite recovery metadata')))
    if not isinstance(value, dict):
        raise ValueError('Recovery metadata must be a JSON object')
    return value, hashlib.sha256(raw).hexdigest()


def process_state(pid):
    """Return dead/alive/unknown; access failures never prove process exit."""
    if type(pid) is not int or not 0 < pid < 2 ** 31:
        return 'unknown'
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return 'dead' if ctypes.get_last_error() == 87 else 'unknown'
        try:
            value = kernel.WaitForSingleObject(handle, 0)
            return 'dead' if value == 0 else 'alive' if value == 258 else 'unknown'
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return 'alive'
    except ProcessLookupError:
        return 'dead'
    except (PermissionError, OSError):
        return 'unknown'


def current_owner(project):
    project = Path(project).resolve()
    path = project / 'state/collection_attempts/journal.sqlite3'
    control._no_redirect(project, path)
    connection = journal._connect(path.parent)
    if connection is None:
        raise RecoveryBlocked('journal_unavailable', '无法核对原采集日志；占用状态未知，请先保留记录。')
    with closing(connection):
        connection.execute('BEGIN')
        lock = connection.execute('SELECT * FROM active_lock WHERE lock_id=1').fetchone()
        if lock is None:
            return None
        row = connection.execute('SELECT * FROM attempts WHERE attempt_id=?', (lock['attempt_id'],)).fetchone()
        attempt = journal._public(row, lock) if row else None
    if not attempt or attempt.get('status') != 'running' or not attempt.get('shop_id'):
        raise RecoveryBlocked('capture_owner_unconfirmed', '无法核对原采集占用者，未解除占用。')
    return attempt


def capture_owner(project, attempt, jobs):
    """An indexed local request must bind the exact original capture/attempt."""
    matches = []
    for local in jobs:
        capture_id = local.get('capture_job_id')
        if (local.get('kind') != 'shop' or local.get('trigger') in ('publication_recovery', 'capture_exception_recovery')
                or local.get('shop_id') != attempt['shop_id']
                or not isinstance(capture_id, str) or not control.JOB_ID.fullmatch(capture_id)):
            continue
        path = control._job_dir(project, capture_id) / 'job.json'
        control._no_redirect(Path(project).resolve(), path)
        if not path.is_file():
            continue
        # Old or migrated receipts cannot authorize a mutation. Avoid validating
        # their obsolete absolute source paths unless this is the exact owner.
        declared = control._read(path)
        if declared.get('attempt_id') == attempt['attempt_id']:
            matches.append((local, control._job(project, capture_id)))
    if len(matches) != 1:
        raise RecoveryBlocked('capture_request_binding_unconfirmed', '原采集任务与占用者未唯一对应，未解除占用。')
    return matches[0]


def stopped_session(project, capture):
    path = Path(capture['session_directory']) / 'session.json'
    control._no_redirect(Path(project).resolve(), path)
    if not path.is_file():
        raise RecoveryBlocked('browser_exit_unconfirmed', '缺少原浏览器结束凭证，不能据此解除占用。')
    session, session_sha = _ordinary_metadata(path, 32 * 1024 * 1024)
    if session.get('attemptId') != capture['attempt_id']:
        raise RecoveryBlocked('capture_session_conflict', '原浏览器会话与占用任务不一致，未解除占用。')
    owner = session.get('owner') or {}
    if not isinstance(owner, dict) or owner.get('kind') != 'node_process':
        raise RecoveryBlocked('browser_exit_unconfirmed', '原宿主运行状态尚未确认，请先结束原宿主操作。')
    if session.get('snapshot') is not None and not isinstance(session['snapshot'], dict):
        raise RecoveryBlocked('capture_session_conflict', '原封存元数据格式未通过核对，未解除占用。')
    liveness = process_state(owner.get('pid'))
    if liveness != 'dead':
        raise RecoveryBlocked('browser_helper_active' if liveness == 'alive' else 'browser_exit_unconfirmed',
            '原采集助手仍在运行，请先停止原任务后刷新核对。' if liveness == 'alive'
            else '无法确认原采集助手已退出，未解除占用。')
    if session.get('operation') or session.get('phase') not in control.TERMINAL_PHASES:
        raise RecoveryBlocked('capture_operation_unsettled', '原浏览器操作尚未封存，不能直接解除占用。')
    return session, session_sha


def _workspace(project, value):
    from scripts.release_snapshot import ordinary_directory_path
    project = Path(project).resolve()
    candidate = Path(value)
    expected = Path(project.anchor) / 'PDDLR'
    if (not candidate.is_absolute() or candidate.parent.parent != expected
            or not re.fullmatch(r'[0-9a-f]{10}', candidate.parent.name) or candidate.name != 'release'):
        raise RecoveryBlocked('release_workspace_unconfirmed', '原保存工作区未通过路径核对，请保留封存资料。')
    return ordinary_directory_path(candidate).resolve()


def _reference(project, local, capture, session, workspace):
    workspace = _workspace(project, workspace)
    path = workspace / 'prepared.json'
    prepared, prepared_sha = _ordinary_metadata(path, 1024 * 1024)
    digest = (session.get('snapshot') or {}).get('sha256')
    snapshot = Path(capture['session_directory']) / (session.get('snapshot') or {}).get('file', '')
    if (session.get('phase') != 'complete' or session.get('importReady') is not True
            or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
            or prepared.get('project') != str(Path(project).resolve())
            or prepared.get('shop_id') != local['shop_id'] or prepared.get('snapshot_sha256') != digest
            or Path(prepared.get('snapshot_path', '')) != snapshot):
        raise RecoveryBlocked('release_scope_conflict', '原保存工作区与本店完整封存不匹配，未继续保存。')
    protocol = prepared.get('protocol')
    if protocol == 'daily-release-v1':
        from scripts import release_daily as release
    elif 'protocol' not in prepared:
        from scripts import release_snapshot as release
        protocol = 'legacy-paired-release'
    else:
        raise RecoveryBlocked('release_protocol_unconfirmed', '原保存协议尚未确认，不能更换协议继续保存。')
    # Request handling only binds small metadata. Full source/database/image
    # validation belongs to the asynchronous original publisher, not HTTP.
    intent_path = workspace / 'commit_intent.json'
    if intent_path.exists() or intent_path.is_symlink():
        intent, _ = _ordinary_metadata(intent_path, 64 * 1024)
        if (intent.get('job_id') != capture['job_id'] or intent.get('snapshot_sha256') != digest
                or intent.get('run_id') != prepared.get('run_id')):
            raise RecoveryBlocked('release_scope_conflict', '原保存提交记录属于其他任务，未继续保存。')
    return {'schema_version': 1, 'local_job_id': local['id'], 'shop_id': local['shop_id'],
            'capture_job_id': capture['job_id'], 'attempt_id': capture['attempt_id'],
            'snapshot_sha256': digest, 'workspace': str(workspace), 'protocol': protocol,
            'prepared_sha256': prepared_sha}


def publication_reference(project, local, capture, session):
    """Use a fixed-worker pointer; legacy candidates are read-only and bounded."""
    pointer = Path(project) / 'state/local_collection' / local['id'] / 'release_recovery.json'
    control._no_redirect(Path(project).resolve(), pointer)
    if pointer.exists():
        value, _ = _ordinary_metadata(pointer, 64 * 1024)
        if (value.get('local_job_id') != local['id'] or value.get('shop_id') != local['shop_id']
                or value.get('capture_job_id') != capture['job_id']
                or value.get('snapshot_sha256') != (session.get('snapshot') or {}).get('sha256')):
            raise RecoveryBlocked('release_scope_conflict', '原保存指针与本店任务不匹配，未继续保存。')
        return _reference(project, local, capture, session, value.get('workspace', ''))
    # Old workers did not record a pointer. Only the existing fixed directory
    # convention is inspected; a client cannot submit a filesystem path.
    root = Path(Path(project).anchor) / 'PDDLR'
    if not root.is_dir():
        raise RecoveryBlocked('release_workspace_unconfirmed', '完整数据已封存，但原保存工作区尚未找到。')
    candidates = sorted(root.iterdir())
    if len(candidates) > 200:
        raise RecoveryBlocked('release_workspace_unconfirmed', '原保存工作区需人工核对；未扫描更多目录。')
    matches = []
    for candidate in candidates:
        if not re.fullmatch(r'[0-9a-f]{10}', candidate.name):
            continue
        path = candidate / 'release/prepared.json'
        if not path.exists():
            continue
        workspace = _workspace(project, path.parent)
        prepared_path = workspace / 'prepared.json'
        prepared, _ = _ordinary_metadata(prepared_path, 1024 * 1024)
        if (prepared.get('project') == str(Path(project).resolve())
                and prepared.get('shop_id') == local['shop_id']
                and prepared.get('snapshot_sha256') == (session.get('snapshot') or {}).get('sha256')):
            matches.append(workspace)
    if len(matches) != 1:
        raise RecoveryBlocked('release_workspace_unconfirmed', '原保存工作区未唯一对应，未继续保存。')
    return _reference(project, local, capture, session, matches[0])


def abandon_failed(project, local, capture, session, digest):
    """Caller holds maintenance + formal release locks; all evidence stays intact."""
    if session.get('phase') == 'complete' or (session.get('snapshot') or {}).get('status') == 'complete':
        raise RecoveryBlocked('publication_requires_recovery', '完整商品数据已封存，需要继续原保存流程；不能直接解除占用。')
    status = control.status(project, capture['job_id'])
    if status.get('publication_recovery') or status.get('partial_publication') or status.get('accepted_into_history'):
        raise RecoveryBlocked('publication_requires_recovery', '本轮可能已开始入库，需要核对原保存流程；未解除占用。')
    receipt = Path(project) / 'state/local_collection' / local['id'] / 'release_receipt.json'
    control._no_redirect(Path(project).resolve(), receipt)
    if receipt.exists() or local.get('receipt'):
        raise RecoveryBlocked('publication_requires_recovery', '已有保存收据，需核对原保存流程；未解除占用。')
    source_sha = (session.get('snapshot') or {}).get('sha256')
    if source_sha:
        if not isinstance(source_sha, str) or not re.fullmatch(r'[0-9a-f]{64}', source_sha):
            raise RecoveryBlocked('capture_source_unconfirmed', '原封存指纹无效，未解除占用。')
        source = Path(project) / 'sources' / ('release_' + source_sha[:24])
        control._no_redirect(Path(project).resolve(), source)
        with closing(control._connect_readonly(Path(project) / 'data')) as conn:
            found = conn.execute('SELECT run_id FROM runs WHERE snapshot_sha256=?', (source_sha,)).fetchone()
        if source.exists() or found:
            raise RecoveryBlocked('publication_requires_recovery', '本轮已有发布来源或入库记录，需要核对原保存流程。')
    session_path = Path(capture['session_directory']) / 'session.json'
    if hashlib.sha256(session_path.read_bytes()).hexdigest() != digest:
        raise RecoveryBlocked('capture_source_changed', '核对期间原封存状态变化，请刷新后重新核对。')
    job, token = control._owner(project, capture['job_id'])
    control._owned_running(project, job, token)
    control.abandon(project, capture['job_id'], 'manual_exception_recovery_preserved_source')
    if current_owner(project) is not None:
        raise RecoveryBlocked('capture_owner_changed', '占用状态发生变化，请刷新核对；未启动新采集。')


def work(project, job_id):
    """Resume the exact existing publisher, independently rechecking every binding."""
    from .collection_service import atomic, scoped_worker_result, stamp
    from .collection_worker import load, verify_image_release
    project = Path(project).resolve()
    if not isinstance(job_id, str) or not re.fullmatch(r'collect_[0-9a-f]{32}', job_id):
        raise ValueError('Invalid recovery job ID')
    state = load(project / 'state/local_collection/settings.json')
    job = next(row for row in state['jobs'] if row['id'] == job_id)
    if job.get('trigger') == 'capture_exception_recovery':
        return exception_review_work(project, job)
    original = next(row for row in state['jobs'] if row['id'] == job.get('original_job_id'))
    directory = project / 'state/local_collection' / job_id
    if (job.get('status') != 'running' or job.get('kind') != 'shop'
            or job.get('trigger') != 'publication_recovery' or job.get('browser_mode') != 'local_chrome'
            or original.get('shop_id') != job.get('shop_id') or original.get('kind') != 'shop'):
        raise ValueError('Invalid publication recovery request scope')
    request_path = directory / 'request.json'
    control._no_redirect(project, request_path)
    request = control._read(request_path)
    pinned = job.get('release_recovery') or {}
    if request != {'kind': 'shop', 'publication_only': True, 'shop_id': job['shop_id'],
                   'original_request_id': original['id'], 'recovery_of': job['recovery_of'],
                   'capture': {'job_id': job['capture_job_id'], 'attempt_id': pinned.get('attempt_id')},
                   'snapshot_sha256': pinned.get('snapshot_sha256'), 'prepared_sha256': pinned.get('prepared_sha256')}:
        raise ValueError('Publication-only request differs from its pinned scope')
    with maintenance_lock(project):
        owner = current_owner(project)
        if owner is None or owner['shop_id'] != job['shop_id']:
            raise RecoveryBlocked('capture_owner_changed', '原保存占用已变化，未继续保存。')
        local, capture = capture_owner(project, owner, state['jobs'])
        if local['id'] != original['id'] or capture['job_id'] != job.get('capture_job_id'):
            raise ValueError('Recovery belongs to another capture request')
        session, _ = stopped_session(project, capture)
        reference = publication_reference(project, original, capture, session)
        if reference != job.get('release_recovery'):
            raise ValueError('Original publication reference changed')
        cards = (session.get('snapshot') or {}).get('cardCount')
        atomic(directory / 'progress.json', {'stage': 'release_commit',
            'phase': '正在核对原保存记录并继续保存，无需重新采集', 'cards': cards, 'at': stamp()})
        if reference['protocol'] == 'daily-release-v1':
            from scripts import release_daily as release
        else:
            from scripts import release_snapshot as release
        try:
            receipt = release.apply(Path(reference['workspace']), capture['job_id'], execute=True)
        except RuntimeError as error:
            # Interpret only fixed publisher diagnostics, never expose paths or
            # arbitrary exception bodies through the public recovery status.
            detail = str(error).casefold()
            if 'protected' in detail or 'controller changed' in detail:
                code, message = 'release_protected_state_changed', '原保存准备后的代码或业务设置已变化，停止恢复；原封存和占用保留。'
            elif 'database' in detail:
                code, message = 'release_database_changed', '数据库状态与原保存准备时不同，停止恢复；需要核对原保存记录。'
            else:
                code, message = 'release_preflight_failed', '原保存校验未通过，停止恢复；封存和占用保留，请查看原因后处理。'
            raise RecoveryBlocked(code, message) from error
        summary = verify_image_release(receipt, None)
        return scoped_worker_result(job, {'status': 'complete' if not summary['missing'] else 'partial',
            'reason': None if not summary['missing'] else 'images_missing',
            'capture_job_id': capture['job_id'], 'receipt': receipt, 'image_summary': summary,
            'capture_lock_released': True, 'website_collection_performed': False,
            'message': '原封存商品已保存，等待更新数据舱。'})


def main():
    import argparse
    from .collection_service import atomic
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--job', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'collect_[0-9a-f]{32}', args.job):
        parser.error('Invalid recovery job ID')
    args.project = args.project.resolve()
    try:
        result = work(args.project, args.job)
    except RecoveryBlocked as error:
        result = {'status': 'manual_review', 'reason': error.code, 'message': error.message}
    except Exception as error:
        result = {'status': 'manual_review', 'reason': 'publication_recovery_unconfirmed',
                  'error_type': type(error).__name__,
                  'message': '原保存恢复结果尚未确认，封存与占用保留；请刷新核对，勿重复采集。'}
    atomic(args.project / 'state/local_collection' / args.job / 'result.json', result)




def _no_prepublication_metadata(project, local, capture, digest):
    """Bounded fixed metadata only; caller holds the project maintenance gate."""
    directory = Path(project) / 'state/local_collection' / local['id']
    for name in ('release_recovery.json', 'release_receipt.json'):
        file = directory / name
        control._no_redirect(Path(project), file)
        if file.exists() or file.is_symlink():
            raise RecoveryBlocked('publication_requires_recovery', '本轮已进入保存流程，原封存和占用保留，请继续原保存工作区。')
    if local.get('receipt') or local.get('release_recovery'):
        raise RecoveryBlocked('publication_requires_recovery', '本轮已有保存证明，不能按未发布来源解除占用。')
    root = Path(Path(project).anchor) / 'PDDLR'
    if not root.exists():
        return
    candidates = list(root.iterdir())
    if len(candidates) > 200:
        raise RecoveryBlocked('release_workspace_unconfirmed', '原保存工作区超出有界核对范围，未解除占用。')
    for candidate in candidates:
        if not re.fullmatch(r'[0-9a-f]{10}', candidate.name):
            continue
        for name in ('prepared.json', 'commit_intent.json', 'committed.json', 'finished.json'):
            file = candidate / 'release' / name
            if not file.exists() and not file.is_symlink():
                continue
            _workspace(project, file.parent)
            value, _ = _ordinary_metadata(file, 1024 * 1024)
            if (value.get('snapshot_sha256') == digest or value.get('job_id') == capture['job_id']):
                raise RecoveryBlocked('publication_requires_recovery', '原准备或提交记录已存在，需继续原保存协议；未解除占用。')


def image_review_scope(project, local, capture, *, worker_stage=None, publication_started=None):
    """Lightweight original scope; full validation remains the defer protocol."""
    project = Path(project).resolve()
    if (local.get('kind') != 'shop' or local.get('trigger') in ('publication_recovery', 'capture_exception_recovery')
            or local.get('shop_id') != capture.get('shop_id')
            or local.get('capture_job_id') != capture.get('job_id')
            or not re.fullmatch(r'collect_[0-9a-f]{32}', local.get('id', ''))):
        raise RecoveryBlocked('capture_request_binding_unconfirmed', '原异常任务与本店封存不匹配，未解除占用。')
    session, session_sha = stopped_session(project, capture)
    snapshot = session.get('snapshot') or {}
    digest = snapshot.get('sha256')
    if (session.get('phase') != 'complete' or session.get('importReady') is not True
            or snapshot.get('status') != 'complete' or not isinstance(digest, str)
            or not re.fullmatch(r'[0-9a-f]{64}', digest)):
        raise RecoveryBlocked('capture_complete_unconfirmed', '原完整封存尚未确认，不能按未发布完整来源处理。')
    result_sha = None
    if worker_stage is not None:
        if worker_stage != 'image_validation' or publication_started is not False:
            raise RecoveryBlocked('publication_requires_recovery', '异常阶段无法证明保存尚未开始，占用保留。')
    else:
        result, result_sha = _ordinary_metadata(project / 'state/local_collection' / local['id'] / 'result.json', 16 * 1024 * 1024)
        if (local.get('status') != 'failed' or result.get('status') != 'failed'
                or result.get('capture_job_id') != capture['job_id']
                or (result.get('error_details') or {}).get('stage') != 'image_validation'):
            raise RecoveryBlocked('image_failure_unconfirmed', '本轮不是已核实的保存前主图异常，原占用保留。')
    _no_prepublication_metadata(project, local, capture, digest)
    return {'schema_version': 1, 'local_job_id': local['id'], 'shop_id': local['shop_id'],
            'capture_job_id': capture['job_id'], 'attempt_id': capture['attempt_id'],
            'snapshot_sha256': digest, 'session_sha256': session_sha, 'result_sha256': result_sha}


def defer_image_review(project, local, capture, *, worker_stage=None, publication_started=None):
    """No new capture, publication, lock deletion or browser operation."""
    reference = image_review_scope(project, local, capture, worker_stage=worker_stage, publication_started=publication_started)
    owner = current_owner(project)
    if not owner or owner['attempt_id'] != capture['attempt_id'] or owner['shop_id'] != local['shop_id']:
        raise RecoveryBlocked('capture_owner_changed', '原占用已经变化，未解除其他任务。')
    result = control.defer_review(project, capture['job_id'],
        'Complete sealed source retained after image validation failed before publication preparation.')
    if result.get('capture_lock_released') is not True:
        raise RecoveryBlocked('capture_defer_unconfirmed', '完整封存已保留，但异常占用尚未确认解除。')
    return reference


def confirmed_image_review(project, reference):
    """Read-only confirmation after an unknown result; never repeat a mutation."""
    if (not isinstance(reference, dict) or reference.get('schema_version') != 1
            or not re.fullmatch(r'collect_[0-9a-f]{32}', reference.get('local_job_id', ''))
            or not re.fullmatch(r'shop_[0-9a-f]{24}', reference.get('shop_id', ''))
            or not re.fullmatch(r'capture_[0-9a-f]{32}', reference.get('capture_job_id', ''))
            or not re.fullmatch(r'attempt_[0-9a-f]{32}', reference.get('attempt_id', ''))
            or any(not isinstance(reference.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', reference[key])
                   for key in ('snapshot_sha256', 'session_sha256'))):
        return False
    capture = control._job(project, reference['capture_job_id'])
    if capture['attempt_id'] != reference['attempt_id'] or capture['shop_id'] != reference['shop_id']:
        return False
    attempt = control._attempt(project, capture['attempt_id'])
    if attempt.get('status') != 'failed' or attempt.get('reason') != 'review_deferred':
        return False
    receipt, _ = _ordinary_metadata(control._job_dir(project, capture['job_id']) / 'review_deferred.json', 1024 * 1024)
    if (receipt.get('kind') != 'unpublished_capture_review_deferred'
            or any(receipt.get(key) != reference.get(key) for key in ('shop_id', 'attempt_id', 'snapshot_sha256', 'session_sha256'))
            or receipt.get('job_id') != capture['job_id'] or receipt.get('accepted_into_history') is not False
            or receipt.get('business_databases_written') is not False):
        return False
    gate = receipt.get('gate') or {}
    if gate.get('valid') is not True or gate.get('verified_status') != 'complete' or gate.get('errors'):
        return False
    session, session_sha = stopped_session(project, capture)
    snapshot = session.get('snapshot') or {}
    file = Path(capture['session_directory']) / snapshot.get('file', '')
    control._no_redirect(Path(project), file)
    return (session_sha == reference['session_sha256'] and snapshot.get('sha256') == reference['snapshot_sha256']
            and hashlib.sha256(file.read_bytes()).hexdigest() == reference['snapshot_sha256'])


def exception_review_work(project, job):
    from .collection_service import atomic, stamp
    project = Path(project).resolve()
    directory = project / 'state/local_collection' / job['id']
    state, _ = _ordinary_metadata(project / 'state/local_collection/settings.json', 16 * 1024 * 1024)
    original = next(row for row in state['jobs'] if row['id'] == job.get('original_job_id'))
    requested = next(row for row in state['jobs'] if row['id'] == job.get('recovery_of'))
    latest = next((row for row in reversed(state['jobs']) if row.get('kind') == 'shop'
        and row.get('shop_id') == job.get('shop_id')
        and row.get('browser_mode', 'local_chrome') == 'local_chrome'
        and row.get('trigger') != 'capture_exception_recovery'), None)
    reference = job.get('exception_review') or {}
    request, _ = _ordinary_metadata(directory / 'request.json', 64 * 1024)
    if (job.get('kind') != 'shop' or job.get('status') != 'running' or job.get('browser_mode') != 'local_chrome'
            or job.get('trigger') != 'capture_exception_recovery' or original.get('shop_id') != job.get('shop_id')
            or requested.get('shop_id') != job.get('shop_id') or latest is None or latest['id'] != requested['id']
            or requested.get('status') not in {'needs_login','needs_url','needs_browser','manual_review','failed','cancelled','interrupted','missed'}
            or reference.get('local_job_id') != original['id'] or reference.get('shop_id') != job.get('shop_id')
            or reference.get('capture_job_id') != job.get('capture_job_id')
            or original.get('capture_job_id') != job.get('capture_job_id')
            or any(not isinstance(reference.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', reference[key])
                   for key in ('snapshot_sha256', 'session_sha256', 'result_sha256'))
            or not re.fullmatch(r'attempt_[0-9a-f]{32}', reference.get('attempt_id', ''))
            or request != {'kind': 'shop', 'exception_review_only': True, 'recovery_of': job['recovery_of'], 'reference': reference}):
        raise ValueError('Exception review request differs from its pinned original scope')
    atomic(directory / 'progress.json', {'stage': 'exception_review', 'phase': '正在核对完整封存和入库状态，尚未解除占用', 'at': stamp()})
    with maintenance_lock(project):
        pinned_capture = control._job(project, job['capture_job_id'])
        if image_review_scope(project, original, pinned_capture) != reference:
            raise RecoveryBlocked('capture_session_conflict', '原异常与封存证据发生变化，未解除占用。')
        if confirmed_image_review(project, reference):
            # A previous result may have been lost after normal journal finish.
            # Only confirm its receipt; never replay the mutation blindly.
            confirmed = True
        else:
            owner = current_owner(project)
            if owner is None or owner['shop_id'] != job['shop_id']:
                raise RecoveryBlocked('capture_owner_changed', '原占用已变化，未操作其他任务。')
            local, capture = capture_owner(project, owner, state['jobs'])
            if local['id'] != original['id'] or capture['job_id'] != reference.get('capture_job_id'):
                raise RecoveryBlocked('capture_request_binding_unconfirmed', '恢复任务不属于原封存，占用保留。')
            if image_review_scope(project, local, capture) != reference:
                raise RecoveryBlocked('capture_session_conflict', '排队后原异常证据发生变化，未解除占用。')
            try:
                defer_image_review(project, local, capture)
            except Exception:
                if not confirmed_image_review(project, reference):
                    raise
            confirmed = confirmed_image_review(project, reference)
        if not confirmed:
            raise RecoveryBlocked('capture_defer_unconfirmed', '原异常占用尚未确认解除，封存保留。')
    atomic(directory / 'progress.json', {'stage': 'complete', 'phase': '异常占用已解除；完整封存保留，商品尚未入库', 'at': stamp()})
    return {'status': 'manual_review', 'reason': 'unpublished_image_review_deferred',
            'capture_job_id': reference['capture_job_id'], 'capture_lock_released': True,
            'website_collection_performed': False, 'exception_review': reference,
            'message': '已解除保存前异常占用；完整封存及原失败记录保留，商品尚未入库。'}

if __name__ == '__main__':
    main()
