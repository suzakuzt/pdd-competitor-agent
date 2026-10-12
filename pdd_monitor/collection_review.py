"""Explicit publication of one review-deferred sealed shop capture, no browser."""
from collections import Counter
from contextlib import closing
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid

from . import capture_control as control
from .collection_service import atomic, stamp
from .project_maintenance import maintenance_lock
from .store import _connect_readonly

COLLECT_ID = re.compile(r'collect_[0-9a-f]{32}')
FIELDS = {'shop_id', 'job_id', 'snapshot_sha256', 'reference_run_id',
          'current_count', 'reference_count', 'confirm', 'review_note'}


def _parent(project, parent):
    if (not isinstance(parent.get('id'), str) or not COLLECT_ID.fullmatch(parent['id'])
            or parent.get('kind') != 'shop' or parent.get('trigger') == 'coverage_review_recovery'
            or parent.get('status') != 'manual_review' or parent.get('reason') != 'capture_gate_requires_review'
            or parent.get('capture_lock_released') is not True):
        raise ValueError('This original request is not an unpublished deferred count review')
    job = control._job(project, parent.get('capture_job_id'))
    if job['shop_id'] != parent.get('shop_id'):
        raise ValueError('Review request and original capture shop differ')
    directory = Path(project).resolve() / 'state/local_collection' / parent['id']
    control._no_redirect(Path(project).resolve(), directory)
    request = control._read(directory / 'request.json')
    if request.get('kind') != 'shop' or (request.get('capture') or {}).get('job_id') != job['job_id']:
        raise ValueError('Original collection request does not bind this capture')
    snapshot, doc, digest, session_raw, deferred = control._deferred_complete(project, job)
    return job, directory, snapshot, doc, digest, session_raw, deferred


def _changes(project, doc, reference_run_id, limit=8):
    # Exact title and original image references are clues, not reliable SKU IDs.
    with closing(_connect_readonly(Path(project) / 'data')) as db:
        shop_id = control.shop_identity_evidence(doc)['shop_id']
        run = db.execute('SELECT shop_id FROM runs WHERE run_id=?', (reference_run_id,)).fetchone()
        if not run or run['shop_id'] != shop_id:
            raise ValueError('Count comparison reference is not this original shop')
        reference = [dict(row) for row in db.execute(
            'SELECT o.observation_id,o.title,o.image_url,o.sales_raw FROM observations o JOIN runs r ON r.run_id=o.run_id '
            'WHERE o.run_id=? AND r.shop_id=? ORDER BY o.view_order', (reference_run_id, shop_id))]
    current = [{'title': row['title'], 'image_url': row.get('imageUrl'),
                'sales_raw': row.get('salesRaw')} for row in doc['rows']]
    key = lambda row: (row['title'], row['image_url'])
    old_counts, new_counts = Counter(map(key, reference)), Counter(map(key, current))
    def unmatched(rows, other):
        remaining = other.copy()
        found = []
        for row in rows:
            token = key(row)
            if remaining[token]:
                remaining[token] -= 1
            else:
                found.append(row)
        return found
    missing, added = unmatched(reference, new_counts), unmatched(current, old_counts)
    return {'missing_count': len(missing), 'added_count': len(added),
            'missing_cards': missing[:limit], 'added_cards': added[:limit],
            'changes_limit': limit,
            'comparison_basis': '原始标题与原图引用的多重集合线索，不合并商品，不据未出现推断下架'}


def detail(project, parent):
    job, directory, snapshot, doc, digest, _, deferred = _parent(project, parent)
    recovery = control._publication_recovery(project, job)
    gate = control.check(project, snapshot, job['shop_id'], _use_review=False)
    old_gate = deferred['gate']
    valid = (gate.get('valid') is True and gate.get('status') == 'passed'
             and gate.get('verified_status') == 'complete' and not gate.get('errors')
             and gate.get('snapshot_sha256') == digest)
    unchanged = (gate.get('reference_run_id') == old_gate.get('reference_run_id')
                 and gate.get('reference_card_count') == old_gate.get('reference_card_count')
                 and gate.get('captured_card_count') == old_gate.get('captured_card_count'))
    can_continue = valid and unchanged and gate.get('catalogue_count_decreased') is True
    if not recovery:
        with closing(_connect_readonly(Path(project) / 'data')) as db:
            imported = db.execute('SELECT run_id FROM runs WHERE snapshot_sha256=?', (digest,)).fetchone()
        can_continue = can_continue and not imported and not (Path(project) / 'sources' / ('release_' + digest[:24])).exists()
    else:
        can_continue = recovery[1]['status'] in ('running', 'complete') and valid
    lock = control.journal.get_status(Path(project) / 'state/collection_attempts')['active_lock']
    own_attempt = recovery[0]['recovery_attempt_id'] if recovery else None
    blocked_by_lock = bool(lock and lock.get('attempt_id') != own_attempt)
    can_continue = can_continue and not blocked_by_lock
    review = {'available': True, 'can_continue': bool(can_continue), 'shop_id': job['shop_id'],
              'job_id': parent['id'], 'capture_job_id': job['job_id'], 'snapshot_sha256': digest,
              'reference_run_id': old_gate['reference_run_id'],
              'current_count': old_gate['captured_card_count'], 'reference_count': old_gate['reference_card_count'],
              'count_policy': 'latest_verified_capture', 'human_count_confirmation_required': False,
              'technical_integrity_passed': valid, 'accepted_into_history': False, 'dashboard_built': False,
              'blocking_reason': 'capture_lock_held' if blocked_by_lock else None,
              'message': ('当前其他采集或保存任务持有独占占用；本轮封存保留，请等该任务结束后继续。'
                          if blocked_by_lock else
                          '本轮尚未完成。按实际商品目录复用本轮封存，继续图片核验、保存和页面更新；历史记录保留。'
                          if can_continue else '本轮封存、参照或恢复状态已变化，不能直接确认继续；请复核原证据。'),
              **_changes(project, doc, old_gate['reference_run_id'])}
    return review


def validate_confirmation(project, parent, payload):
    if set(payload) != FIELDS or payload['confirm'] is not True:
        raise ValueError('Explicit count confirmation and exact binding fields are required')
    control._review_reason(payload['review_note'])
    review = detail(project, parent)
    for key in ('shop_id', 'job_id', 'snapshot_sha256', 'reference_run_id', 'current_count', 'reference_count'):
        if type(payload[key]) is not type(review[key]) or payload[key] != review[key]:
            raise ValueError('The displayed review source/reference changed; reload before confirming')
    if not review['can_continue']:
        raise ValueError('This capture cannot continue publication from a count confirmation')
    job = control._job(project, parent['capture_job_id'])
    deferred = control._read(control._job_dir(project, job['job_id']) / 'review_deferred.json')
    return control._review_binding(job, review['snapshot_sha256'], deferred['gate'])


def work(project, job_id, *, workspace=None):
    """Run only the unchanged sealed publication under the usual project gate."""
    from .collection_worker import image_package, verify_image_release
    from .backup_policy import shop_release_daily_enabled, incremental_backup_enabled
    from scripts import release_daily, release_snapshot
    project = Path(project).resolve()
    if not isinstance(job_id, str) or not COLLECT_ID.fullmatch(job_id):
        raise ValueError('Invalid publication request')
    directory = project / 'state/local_collection' / job_id
    with maintenance_lock(project):
        state = control._read(project / 'state/local_collection/settings.json')
        job = next(item for item in state['jobs'] if item['id'] == job_id)
        if job.get('trigger') != 'coverage_review_recovery' or job.get('kind') != 'shop':
            raise ValueError('Not a publication-only recovery request')
        authorization = control._read(directory / 'review_authorization.json')
        if (authorization.get('schema_version') != 1 or authorization.get('kind') != 'explicit_sealed_publication_request'
                or authorization.get('job_id') != job_id or authorization.get('shop_id') != job['shop_id']
                or authorization.get('count_policy') != 'latest_verified_capture'
                or authorization.get('human_count_confirmation_required') is not False):
            raise ValueError('Publication authorization differs from the requested shop/job')
        parent = next(item for item in state['jobs'] if item['id'] == job['recovery_of'])
        if authorization['confirmation']['job_id'] != parent['id']:
            raise ValueError('Publication authorization differs from the original request')
        binding = validate_confirmation(project, parent, authorization['confirmation'])
        capture, original_directory, snapshot, _, digest, _, _ = _parent(project, parent)
        if capture['job_id'] != job.get('capture_job_id') or capture['shop_id'] != job['shop_id']:
            raise ValueError('Recovery changed its original sealed capture scope')
        # The library parameter is for isolated tests; the HTTP/CLI never accepts
        # a path from the user. Ordinary jobs use a short independent Win32 path.
        workspace = Path(workspace).resolve() if workspace is not None else Path(project.anchor) / 'PDDRR' / job_id.removeprefix('collect_')[:10]
        workspace.mkdir(parents=True, exist_ok=True)
        release_workspace = workspace / 'release'
        def cancelled():
            if not (directory / 'cancel.json').exists():
                return None
            # Once the formal commit boundary exists, the original release must
            # verify/finish it. Cancellation cannot roll back an unknown commit.
            if (release_workspace / 'commit_intent.json').exists():
                return None
            source = project / 'sources' / ('release_' + digest[:24])
            with closing(_connect_readonly(project / 'data')) as db:
                imported = db.execute('SELECT run_id FROM runs WHERE snapshot_sha256=?', (digest,)).fetchone()
            if source.exists() or imported:
                raise ValueError('Cancellation requires inspection of the possible publication commit')
            recovery = control._publication_recovery(project, capture)
            if recovery and recovery[1]['status'] == 'running':
                token = control._publication_owner(project, capture, recovery)
                control.journal.finish_attempt(project / 'state/collection_attempts',
                    recovery[0]['recovery_attempt_id'], token, status='failed',
                    reason='user_cancelled_before_publication')
            return {'status': 'cancelled', 'reason': 'user_cancelled_before_publication',
                    'capture_job_id': capture['job_id'], 'capture_lock_released': True,
                    'website_collection_performed': False, 'dashboard_built': False,
                    'message': '继续保存已在入库前取消；原封存、失败记录与历史商品保留。'}
        def progress(stage, phase, **extra):
            atomic(directory / 'progress.json', {'stage': stage, 'phase': phase,
                   'cards': binding['captured_card_count'], 'at': stamp(), **extra})
        progress('capture_validation', '正在复核本轮封存与数量确认')
        stopped = cancelled()
        if stopped:
            return stopped
        browser = control._read(original_directory / 'browser_result.json')
        if browser.get('status') != 'complete':
            raise ValueError('Original browser receipt is not a completed sealed capture')
        progress('image_validation', '正在核对本轮主图与已保存图片')
        image_archive, image_queue, images = image_package(project, snapshot, browser.get('images'),
                                                        workspace / ('images_' + uuid.uuid4().hex[:8]))
        image_progress = {'image_total': images['total'], 'image_saved': images['saved'], 'image_missing': images['missing']}
        if images['missing']:
            return {'status': 'manual_review', 'reason': 'review_images_missing', 'capture_job_id': capture['job_id'],
                    'image_summary': images, 'dashboard_built': False, 'website_collection_performed': False,
                    'message': f"本轮还有{images['missing']}张主图未齐，未入库；原封存与历史记录保留。"}
        stopped = cancelled()
        if stopped:
            return stopped
        # Existing prepared workspaces retain their protocol and exact image inputs.
        prepared_path = release_workspace / 'prepared.json'
        if prepared_path.exists():
            prepared = control._read(prepared_path)
            release = release_daily if prepared.get('protocol') == 'daily-release-v1' else release_snapshot
        else:
            release = release_daily if shop_release_daily_enabled(project) else release_snapshot
        control.begin_review_publication(project, capture['job_id'], binding=binding,
                                         review_note=authorization['confirmation']['review_note'])
        progress('release_preparation', '正在核验封存，准备保存本轮',
                 release_protocol='daily-release-v1' if release is release_daily else 'legacy-paired-release', **image_progress)
        if not prepared_path.exists():
            options = {'image_archive': image_archive, 'image_queue': image_queue}
            if release is release_snapshot:
                options['incremental_backup'] = incremental_backup_enabled(project)
            release.prepare(project, snapshot, digest, job['shop_id'], release_workspace, **options)
        stopped = cancelled()
        if stopped:
            return stopped
        progress('release_commit', '正在保存商品与图片', **image_progress)
        receipt = release.apply(release_workspace, capture['job_id'], execute=True)
        if receipt.get('status') == 'already_finished':
            # The immutable original finish proof is the service's verification contract.
            receipt = control._read(release_workspace / 'finished.json')
        atomic(directory / 'release_receipt.json', receipt)
        images = verify_image_release(receipt, images)
        return {'status': 'complete', 'message': '本轮商品与主图已验收入库，正在更新数据舱。',
                'capture_job_id': capture['job_id'], 'receipt': receipt, 'image_summary': images,
                'website_collection_performed': False, 'publication_only': True,
                'count_policy': 'latest_verified_capture', 'human_count_confirmation_required': False,
                'progress': {'stage': 'release_commit', 'phase': '商品与图片已保存', **image_progress},
                'catalogue_change': {'count_policy': 'latest_verified_capture',
                    'current_count': binding['captured_card_count'], 'reference_count': binding['reference_card_count'],
                    'reference_run_id': binding['reference_run_id']},
                'sku_collection_mode': 'on_demand'}


def main(argv=None, *, workspace=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--job', required=True)
    args = parser.parse_args(argv)
    if not COLLECT_ID.fullmatch(args.job):
        print(json.dumps({'status': 'failed', 'reason': 'invalid_publication_request'}))
        return 2
    try:
        result = work(args.project, args.job, workspace=workspace)
    except Exception as error:
        result = {'status': 'manual_review', 'reason': 'publication_recovery_failed',
                  'error_type': type(error).__name__, 'dashboard_built': False,
                  'website_collection_performed': False,
                  'message': '继续保存尚未完成；原封存、恢复工作区及失败收据保留，请复核后继续。'}
    directory = args.project.resolve() / 'state/local_collection' / args.job
    atomic(directory / ('recovery_result_' + uuid.uuid4().hex + '.json'), result)
    atomic(directory / 'result.json', result)
    print(json.dumps({'status': result['status']}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
