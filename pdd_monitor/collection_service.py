"""Durable per-shop local collection jobs. One browser worker, explicit schedules.

The worker owns capture_control and the existing paired-backup release pipeline.
The service never treats queued/running jobs as new business observations.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import parse_qs, urlsplit

from .capture_control import _resolve_shop
from . import capture_control

BEIJING = timezone(timedelta(hours=8))
TERMINAL = {'complete', 'partial', 'needs_login', 'needs_url', 'needs_browser', 'manual_review', 'failed', 'cancelled', 'interrupted', 'missed'}
JOB_SCOPE_FIELDS = ('id', 'shop_id', 'shop_name', 'kind', 'observation_id', 'source_run_id',
                    'browser_mode', 'entry_url', 'entry_revision', 'trigger', 'created_at',
                    'verify_storefront', 'onboarding_id', 'batch_run_id', 'batch_index')
FAILED_TERMINAL = TERMINAL - {'complete', 'partial'}
MAX_COLLECTION_PAYLOAD_BYTES = 64 * 1024 * 1024
MAX_PUBLIC_PROGRESS_BYTES = 64 * 1024


def normalize_capture_failure_reason(value):
    """Read bounded public cause fields without stringifying arbitrary evidence."""
    fields = value if isinstance(value, dict) else {'code': value}
    code = fields.get('code')
    if (not isinstance(code, str) or len(code) > 128
            or re.fullmatch(r'[a-z][a-z0-9_]{0,127}', code) is None):
        return None
    result = {'code': code}
    message = fields.get('message')
    if (isinstance(message, str) and 0 < len(message) <= 512 and message.strip()
            and not any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in message)):
        result['message'] = message.strip()
    return result


def scoped_worker_result(job, result):
    """A worker return describes progress; it cannot rebind the requested target."""
    conflicts = [key for key in JOB_SCOPE_FIELDS if key in result
                 and (key not in job or type(result[key]) is not type(job[key]) or result[key] != job[key])]
    if conflicts:
        return {'status': 'manual_review', 'reason': 'worker_target_conflict',
                'conflicting_fields': conflicts,
                'message': '执行结果与指定采集店铺或原卡范围不一致；目标未改写，保留证据待复核。'}
    return {key: value for key, value in result.items() if key not in JOB_SCOPE_FIELDS}


def released_image_summary(receipt, summary=None):
    """Use independently validated committed references, never worker status alone."""
    actual = receipt.get('new_run') or {}
    total, saved = actual.get('cards'), actual.get('image_refs')
    if (receipt.get('ok') is not True or receipt.get('status') != 'finished'
            or receipt.get('snapshot_status') != 'complete' or actual.get('status') != 'complete'
            or type(total) is not int or type(saved) is not int or not 0 <= saved <= total or total <= 0):
        return None
    expected = {'total': total, 'saved': saved, 'missing': total - saved,
                'status': 'complete' if saved == total else 'partial'}
    if summary is not None:
        if (not isinstance(summary, dict)
                or any(type(summary.get(key)) is not int for key in ('total', 'saved', 'missing'))
                or any(summary.get(key) != value for key, value in expected.items())):
            return None
    return {**(summary or {}), **expected}


def confirmed_shop_release(job, result):
    """A missing-image result may publish complete card data, never a partial scan."""
    receipt = result.get('receipt') or {}
    if scoped_worker_result(job, result).get('reason') == 'worker_target_conflict':
        return False
    if not isinstance(receipt, dict):
        return False
    capture_id, digest = result.get('capture_job_id'), receipt.get('snapshot_sha256')
    journal = receipt.get('journal') or {}
    if not isinstance(journal, dict):
        return False
    session = journal.get('session') or {}
    if not isinstance(session, dict) or not isinstance(session.get('snapshot') or {}, dict):
        return False
    return (job.get('kind') == 'shop' and result.get('status') in ('complete', 'partial')
            and isinstance(capture_id, str) and re.fullmatch(r'capture_[0-9a-f]{32}', capture_id)
            and (not job.get('capture_job_id') or job['capture_job_id'] == capture_id)
            and receipt.get('job_id') == capture_id
            and isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest)
            and receipt.get('shop_id') == job.get('shop_id')
            and receipt.get('run_id') == 'run_' + digest[:24]
            and journal.get('job_id') == capture_id and journal.get('shop_id') == job.get('shop_id')
            and journal.get('run_id') == receipt['run_id'] and bool(journal.get('attempt_id'))
            and journal.get('accepted_into_history') is True and journal.get('journal_status') == 'complete'
            and session.get('phase') == 'complete' and session.get('importReady') is True
            and (session.get('snapshot') or {}).get('sha256') == digest
            and released_image_summary(receipt, result.get('image_summary')) is not None)


def safe_collection_progress(value):
    """UI counters and stage text only; never pass paths, bodies or image bytes."""
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ('cards', 'pending', 'batches', 'verifiedBatches', 'verified_batches',
                'driverVersion', 'noProgressReads', 'recorded_cards', 'business_saved_cards',
                'image_total', 'image_saved', 'image_missing', 'sku_completed', 'sku_total',
                'sku_failed', 'sku_pending', 'sku_observation_id'):
        number = value.get(key)
        if type(number) is int and 0 <= number <= 10_000_000:
            result[key] = number
    for key in ('waiting_seconds', 'remaining_seconds', 'wait_elapsed_ms',
                'login_wait_seconds', 'login_timeout_seconds'):
        number = value.get(key)
        if type(number) in (int, float) and math.isfinite(number) and 0 <= number <= 7_500_000:
            result[key] = number
    for key in ('terminal', 'capture_complete', 'accepted_into_history', 'capture_lock_released',
                'publication_pending_validation'):
        if type(value.get(key)) is bool:
            result[key] = value[key]
    for key in ('stage', 'status'):
        text = value.get(key)
        if isinstance(text, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}', text):
            result[key] = text
    if value.get('release_protocol') in ('daily-release-v1', 'legacy-paired-release'):
        result['release_protocol'] = value['release_protocol']
    phase = value.get('phase')
    if (isinstance(phase, str) and 0 < len(phase) <= 512 and phase.strip()
            and not any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in phase)
            and '://' not in phase and '\\' not in phase):
        result['phase'] = phase.strip()
    for key in ('reason', 'stop'):
        reason = normalize_capture_failure_reason(value.get(key))
        if reason:
            result[key] = reason['code']
    observed_at = value.get('at')
    if isinstance(observed_at, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', observed_at):
        try:
            if datetime.fromisoformat(observed_at.replace('Z', '+00:00')).tzinfo is not None:
                result['at'] = observed_at
        except ValueError:
            pass
    return result


def read_public_collection_progress(project, job):
    """Read one exact request's small progress file without changing old evidence."""
    job_id = job.get('id')
    if not isinstance(job_id, str) or re.fullmatch(r'collect_[0-9a-f]{32}', job_id) is None:
        return {}
    project = Path(project).resolve()
    path = project / 'state/local_collection' / job_id / 'progress.json'
    try:
        capture_control._no_redirect(project, path)
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0)
                & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
                or not 0 < info.st_size <= MAX_PUBLIC_PROGRESS_BYTES):
            return {}
        with path.open('rb') as handle:
            raw = handle.read(MAX_PUBLIC_PROGRESS_BYTES + 1)
        if len(raw) != info.st_size or len(raw) > MAX_PUBLIC_PROGRESS_BYTES:
            return {}
        from scripts.record_verified_intake import decode
        return safe_collection_progress(decode(raw))
    except (OSError, ValueError, TypeError):
        return {}


def public_collection_job_metadata(project, job):
    """Lightweight exact-job status projection, with no source/image/DB scans."""
    progress = safe_collection_progress(job.get('progress'))
    if job.get('status') == 'running' or not progress or 'cards' not in progress:
        saved = read_public_collection_progress(project, job)
        if saved:
            progress = saved
    result = {'progress': progress} if progress else {}
    snapshot = job.get('session')
    session = {}
    if isinstance(snapshot, dict):
        if snapshot.get('status') in ('complete', 'partial'):
            session['status'] = snapshot['status']
        if type(snapshot.get('cardCount')) is int and 0 <= snapshot['cardCount'] <= 10_000_000:
            session['cardCount'] = snapshot['cardCount']
    if session:
        result['session'] = session
    if type(job.get('capture_lock_released')) is bool:
        result['capture_lock_released'] = job['capture_lock_released']
    if type(job.get('lock_release_requires_review')) is bool:
        result['lock_release_requires_review'] = job['lock_release_requires_review']
    if job.get('kind') != 'shop' or job.get('status') not in TERMINAL:
        if job.get('kind') == 'shop' and result.get('progress'):
            result['progress']['accepted_into_history'] = False
        return result
    try:
        released = confirmed_shop_release(job, job)
    except (AttributeError, TypeError, KeyError, ValueError):
        released = False
    cards = job['receipt']['new_run']['cards'] if released else session.get('cardCount', progress.get('cards'))
    # Unknown is distinct from zero: an invalid/missing file is never a fake count.
    known_cards = type(cards) is int and 0 <= cards <= 10_000_000
    if not released and known_cards and 'stop' not in progress:
        # Older indexes already cached cards but omitted the original stop.
        # Borrow only that missing code from this exact stopped request, and
        # only when the persisted count agrees; never replace other metadata.
        saved = read_public_collection_progress(project, job)
        if saved.get('cards') == cards and 'stop' in saved:
            progress['stop'] = saved['stop']
    sealed = released or session.get('status') == 'complete'
    error_details = job.get('error_details')
    publication_pending = (not released and (
        isinstance(error_details, dict) and error_details.get('stage') == 'release_commit'
        or progress.get('stage') in ('release_commit', 'publication_pending_validation')
        or job.get('publication_started') is True
        or isinstance(job.get('progress'), dict) and job['progress'].get('publication_started') is True
        or progress.get('publication_pending_validation') is True))
    phase = (('本轮已完成，商品数据已入库，数据舱已更新。' if job.get('dashboard_built') is True else
              '商品数据已入库，数据舱更新尚未确认。') if released else
             (f'本轮已停止，商品原始记录已封存 {cards} 张；保存未完成，未入库。' if sealed else
              f'本轮已停止，原始记录已保留 {cards} 张；未完整采集，未入库。') if known_cards else
             '本轮已停止，原始证据已保留；记录数量尚未确认，未入库。')
    result['progress'] = {**progress,
        'stage': 'complete' if released and job.get('dashboard_built') is True else 'saved' if released else 'collection_stopped',
        'phase': phase, 'status': job['status'], 'terminal': True,
        'capture_complete': sealed, 'accepted_into_history': released,
        'business_saved_cards': cards if released else 0}
    if publication_pending:
        pending_message = '本轮原始记录已封存，保存结果待复核；请继续处理原保存，不要重新采集。'
        result.update(publication_pending_validation=True, message=pending_message)
        result['progress'].update(stage='publication_pending_validation', phase=pending_message,
                                  publication_pending_validation=True)
        # A possibly committed release cannot be described as zero saved cards
        # until the original receipt has been independently verified.
        result['progress'].pop('business_saved_cards', None)
    if known_cards:
        result['progress'].update(cards=cards, recorded_cards=cards)
    else:
        result['progress'].pop('cards', None)
        result['progress'].pop('recorded_cards', None)
    if 'capture_lock_released' in result:
        result['progress']['capture_lock_released'] = result['capture_lock_released']
    reason = normalize_capture_failure_reason(job.get('reason'))
    if reason:
        result['progress']['reason'] = reason['code']
    # An explicit partial publication has its own verified run and authority.
    # It does not mutate the original failure or grant complete-run privileges.
    from .partial_publication_view import public_summary as partial_publication_summary
    partial = partial_publication_summary(project, job)
    if partial:
        result['partial_publication'] = partial
        result['progress'].update(stage='partial_saved', terminal=True,
            phase=f"已入库 {partial['cards']} 张已采集商品（部分采集）；店铺列表尚未完整读取。",
            capture_complete=False, accepted_into_history=True,
            business_saved_cards=partial['cards'], image_total=partial['cards'],
            image_saved=partial['image_saved'], image_missing=partial['image_missing'])
    return result


def verify_shop_release(project, job, result):
    """Recheck the same shop, closed attempt, sealed bytes and committed images."""
    import hashlib
    from contextlib import closing
    from .store import _connect_readonly, shop_identity_evidence
    if not confirmed_shop_release(job, result):
        raise ValueError('Release receipt does not identify this sealed shop attempt')
    receipt = result['receipt']
    project = Path(project).resolve()
    if not isinstance(job.get('id'), str) or not re.fullmatch(r'collect_[0-9a-f]{32}', job['id']):
        raise ValueError('Release receipt needs its local collection request ID')
    request_path = project / 'state/local_collection' / job['id'] / 'request.json'
    capture_control._no_redirect(project, request_path)
    request = capture_control._read(request_path)
    if (request.get('kind') != 'shop'
            or (request.get('capture') or {}).get('job_id') != result['capture_job_id']):
        raise ValueError('Release receipt belongs to another local collection request')
    current = capture_control.status(project, result['capture_job_id'])
    saved = receipt['journal']
    session = current.get('session') or {}
    if (any(current.get(key) != saved.get(key) for key in ('job_id', 'shop_id', 'run_id', 'attempt_id'))
            or current.get('accepted_into_history') is not True or current.get('journal_status') != 'complete'
            or session.get('phase') != 'complete' or session.get('importReady') is not True
            or (session.get('snapshot') or {}).get('sha256') != receipt['snapshot_sha256']):
        raise ValueError('Release receipt differs from its current closed capture attempt')
    sealed = session.get('snapshot') or {}
    if sealed.get('file') not in ('snapshot.json', 'snapshot.recovered.json'):
        raise ValueError('Release receipt has no recognized sealed snapshot')
    snapshot_path = project / 'sources' / result['capture_job_id'] / sealed['file']
    capture_control._no_redirect(project, snapshot_path)
    sealed_bytes = snapshot_path.read_bytes()
    if hashlib.sha256(sealed_bytes).hexdigest() != receipt['snapshot_sha256']:
        raise ValueError('Release receipt differs from the actual sealed snapshot bytes')
    with closing(_connect_readonly(Path(project) / 'data')) as db:
        run = db.execute('SELECT * FROM runs WHERE run_id=?', (receipt['run_id'],)).fetchone()
        if (run is None or run['shop_id'] != job['shop_id'] or run['status'] != 'complete'
                or run['end_boundary_observed'] != 1 or run['snapshot_sha256'] != receipt['snapshot_sha256']
                or bytes(run['snapshot_bytes']) != sealed_bytes):
            raise ValueError('Release receipt differs from the committed shop run')
        identity = shop_identity_evidence(json.loads(run['snapshot_json']))
        if identity['shop_id'] != job['shop_id']:
            raise ValueError('Committed snapshot belongs to another shop')
    actual = current_run_image_summary(project, job['shop_id'], receipt['run_id'], receipt['new_run']['cards'])
    if released_image_summary(receipt, actual) is None:
        raise ValueError('Release receipt differs from committed original-card images')
    return actual


def current_run_image_summary(project, shop_id, run_id, expected_cards):
    """Read-only verification of later image attachments to the same immutable run."""
    from contextlib import closing
    import hashlib
    from .store import _connect_readonly, _image_mime, MAX_IMAGE_BYTES
    with closing(_connect_readonly(Path(project) / 'data')) as db:
        run = db.execute('SELECT shop_id,status FROM runs WHERE run_id=?', (run_id,)).fetchone()
        if not run or run['shop_id'] != shop_id or run['status'] != 'complete':
            raise ValueError('Image recovery belongs to another or incomplete run')
        rows = db.execute('''SELECT o.observation_id,o.image_url,t.status,t.run_id task_run,t.source_url task_url,
            t.asset_sha256 task_sha,l.run_id link_run,l.source_url link_url,l.asset_sha256 link_sha,
            a.sha256,a.data,a.mime,a.byte_count FROM observations o
            LEFT JOIN image_tasks t ON t.observation_id=o.observation_id
            LEFT JOIN images.source_links l ON l.observation_id=o.observation_id AND l.run_id=o.run_id
            LEFT JOIN images.assets a ON a.sha256=l.asset_sha256 WHERE o.run_id=?''', (run_id,)).fetchall()
        if (type(expected_cards) is not int or expected_cards <= 0 or len(rows) != expected_cards
                or len({row['observation_id'] for row in rows}) != len(rows)):
            raise ValueError('Image recovery card count differs from the original release')
        saved, checked = 0, set()
        for row in rows:
            if row['status'] != 'saved':
                if row['link_sha'] or row['task_sha']:
                    raise ValueError('Unconfirmed task contains an image reference')
                continue
            if (row['task_run'] != run_id or row['link_run'] != run_id or not row['image_url']
                    or row['task_url'] != row['image_url'] or row['link_url'] != row['image_url']
                    or not row['sha256'] or row['task_sha'] != row['sha256'] or row['link_sha'] != row['sha256']):
                raise ValueError('Saved image is not bound to the original card')
            if row['sha256'] not in checked:
                content = bytes(row['data'])
                if (not 0 < len(content) <= MAX_IMAGE_BYTES or len(content) != row['byte_count']
                        or hashlib.sha256(content).hexdigest() != row['sha256'] or _image_mime(content) != row['mime']):
                    raise ValueError('Saved image bytes failed independent verification')
                checked.add(row['sha256'])
            saved += 1
    return {'total': len(rows), 'saved': saved, 'missing': len(rows) - saved,
            'status': 'complete' if saved == len(rows) else 'partial'}


def public_shop_entry_url(value):
    """A navigation hint only: accepting it never establishes shop identity."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 4096
            or value != value.strip() or re.search(r'[\x00-\x20\x7f]', value)
            or re.search(r'%(?![0-9A-Fa-f]{2})', value)):
        raise ValueError('店铺入口无效')
    url = urlsplit(value)
    fields = {'ps', 'mall_id', 'mall_sn', 'ts', 'refer_share_channel', 'msn',
              'refer_share_id', 'refer_share_uin', 'decrypt_mall_sn', 'st_e_sn',
              'force_use_web_bundle', '_x_org', '_x_query', '_x_share_id',
              'refer_page_name', 'refer_page_id', 'refer_page_sn', 'page_id',
              'mall_tab_key', 'sort_type', 'is_back', 'has_decoration'}
    query = parse_qs(url.query, keep_blank_values=True, max_num_fields=32, errors='strict')
    if (url.scheme != 'https' or url.netloc != 'mobile.yangkeduo.com'
            or url.path != '/mall_page.html' or url.fragment
            or not query or not set(query) <= fields
            or not set(query) & {'ps', 'mall_id', 'mall_sn'}
            or any(len(items) != 1 or not 1 <= len(items[0]) <= 512
                   or re.search(r'[\x00-\x1f\x7f]', items[0]) for items in query.values())):
        raise ValueError('仅接受拼多多公开店铺分享链接，不接受商品、登录或凭据字段')
    for key in ('ps', 'mall_sn'):
        if key in query and not re.fullmatch(r'[A-Za-z0-9_+=/-]{1,512}', query[key][0]):
            raise ValueError('店铺分享标识无效')
    if 'mall_id' in query and not re.fullmatch(r'[0-9]{1,32}', query['mall_id'][0]):
        raise ValueError('店铺分享标识无效')
    if 'has_decoration' in query and query['has_decoration'][0] not in ('0', '1'):
        raise ValueError('店铺装修标记无效')
    return value


def public_probe_url(value):
    """Only ordinary public product/shop links; no arbitrary navigation targets."""
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('链接无效')
    url = urlsplit(value)
    query = parse_qs(url.query, keep_blank_values=True)
    expected = 'mall_id' if url.path == '/mall_page.html' else 'goods_id'
    share_fields = {'ps', expected, 'mall_sn', 'ts', 'refer_share_channel', 'msn',
                    'refer_share_id', 'refer_share_uin', 'decrypt_mall_sn', 'st_e_sn', 'force_use_web_bundle'}
    is_share = (url.path == '/mall_page.html' and 'mall_sn' in query
                and set(query) <= share_fields
                and all(len(items) == 1 and re.fullmatch(r'[A-Za-z0-9_+=/-]{1,512}', items[0]) for items in query.values()))
    is_simple = (set(query) in ({'ps'}, {expected})
                 and all(len(items) == 1 and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', items[0]) for items in query.values()))
    if (url.scheme != 'https' or url.netloc != 'mobile.yangkeduo.com'
            or url.path not in ('/mall_page.html', '/goods.html', '/goods1.html')
            or url.fragment or not (is_simple or is_share)):
        raise ValueError('仅接受拼多多公开商品或店铺分享链接')
    return value


def browser_mode(project):
    path = Path(project) / 'state/local_collection/browser_policy.json'
    if not path.exists():
        return 'local_chrome'
    mode = json.loads(path.read_text(encoding='utf-8'))['mode']
    if mode not in ('local_chrome', 'codex_iab'):
        raise ValueError('Unknown browser policy')
    return mode


def now():
    return datetime.now(timezone.utc)


def stamp(value=None):
    return (value or now()).isoformat()


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _collection_payload_path(project, job_id, filename='result.json'):
    if (not isinstance(job_id, str) or re.fullmatch(r'collect_[0-9a-f]{32}', job_id) is None
            or filename not in ('result.json', 'worker_result_payload.json')):
        raise ValueError('Invalid worker payload scope')
    project = Path(project).resolve()
    path = project / 'state/local_collection' / job_id / filename
    capture_control._no_redirect(project, path)
    return path


def _collection_payload_read(project, path):
    capture_control._no_redirect(project, path)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
            or not 0 < info.st_size <= MAX_COLLECTION_PAYLOAD_BYTES):
        raise ValueError('Invalid collection payload file')
    raw = path.read_bytes()
    if len(raw) != info.st_size:
        raise ValueError('Collection payload changed while reading')
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate collection payload field')
            value[key] = item
        return value
    value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-finite collection payload')))
    if not isinstance(value, dict):
        raise ValueError('Collection payload must be an object')
    return value, raw


def _image_payload_digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(raw) > MAX_COLLECTION_PAYLOAD_BYTES:
        raise ValueError('Worker image payload exceeds limit')
    return hashlib.sha256(raw).hexdigest()


def _verified_image_evidence(project, job, result, filename='result.json'):
    path = _collection_payload_path(project, job['id'], filename)
    payload, raw = _collection_payload_read(project, path)
    if scoped_worker_result(job, payload).get('conflicting_fields'):
        raise ValueError('Archived worker result belongs to another request')
    expected_capture = job.get('capture_job_id', result.get('capture_job_id'))
    if ('capture_job_id' in payload and expected_capture is not None
            and (type(payload['capture_job_id']) is not type(expected_capture)
                 or payload['capture_job_id'] != expected_capture)):
        raise ValueError('Archived worker result belongs to another capture attempt')
    digest = _image_payload_digest(result['images'])
    if 'images' not in payload or _image_payload_digest(payload['images']) != digest:
        raise ValueError('Archived worker images differ from job metadata')
    return {'schema_version': 1, 'file': path.relative_to(project).as_posix(),
            'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'images_sha256': digest}


def _worker_result_metadata(project, job, result):
    """Keep image bytes in one exact job receipt, outside the mutable job index."""
    if 'images' not in result:
        return result
    project = Path(project).resolve()
    value = {key: item for key, item in result.items() if key != 'images'}
    try:
        try:
            evidence = _verified_image_evidence(project, job, result)
        except (OSError, ValueError, TypeError, KeyError):
            # A custom runner may not write result.json. Preserve its original
            # payload append-only; never replace an existing worker receipt.
            path = _collection_payload_path(project, job['id'], 'worker_result_payload.json')
            raw = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2).encode('utf-8')
            if len(raw) > MAX_COLLECTION_PAYLOAD_BYTES:
                raise ValueError('Worker result payload exceeds limit')
            path.parent.mkdir(parents=True, exist_ok=True)
            capture_control._no_redirect(project, path)
            try:
                with path.open('xb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                if _collection_payload_read(project, path)[1] != raw:
                    raise ValueError('Append-only worker payload differs')
            evidence = _verified_image_evidence(project, job, result, 'worker_result_payload.json')
        value['worker_result_evidence'] = evidence
    except (OSError, ValueError, TypeError, KeyError) as error:
        # Preserve the observed stop cause; projection failure is additional
        # evidence trouble. Without a durable matching receipt retain the
        # payload too, even though this exceptional path keeps a heavy index.
        value = dict(result)
        value['worker_result_evidence_unconfirmed'] = True
        value['worker_result_projection_error_type'] = type(error).__name__
    return value


def compact_collection_settings(project, *, expected_settings_sha256):
    """Offline operator CAS: replace failed-job image copies with verified pointers.

    Stop the service before calling. No service constructor, browser, business
    DB, source file or worker receipt is changed by this maintenance operation.
    """
    from .project_maintenance import maintenance_lock
    from . import collection_log
    if (not isinstance(expected_settings_sha256, str)
            or re.fullmatch(r'[0-9a-f]{64}', expected_settings_sha256) is None):
        raise ValueError('Settings compaction requires its exact previous SHA')
    project = Path(project).resolve()
    path = project / 'state/local_collection/settings.json'
    with maintenance_lock(project, blocking=False):
        state, original = _collection_payload_read(project, path)
        if hashlib.sha256(original).hexdigest() != expected_settings_sha256:
            raise ValueError('Settings changed before compaction')
        if type(state.get('version')) is not int or state['version'] != 1 or not isinstance(state.get('jobs'), list):
            raise ValueError('Unknown collection settings')
        jobs = state['jobs']
        if (any(not isinstance(job, dict) or not isinstance(job.get('status'), str)
                or job['status'] not in TERMINAL or job.get('host_status_unavailable')
                or job.get('host_attempt_open') for job in jobs)
                or any(not isinstance(job.get('id'), str) for job in jobs)
                or len({job['id'] for job in jobs}) != len(jobs)):
            raise ValueError('Collection workers are not confirmed stopped')
        onboarding = state.get('onboardings', [])
        if (not isinstance(onboarding, list) or any(not isinstance(row, dict)
                or not isinstance(row.get('status'), str) or row['status'] not in TERMINAL | {'ready'}
                for row in onboarding)):
            raise ValueError('Storefront verification is not confirmed stopped')
        journal_path = project / 'state/collection_attempts/journal.sqlite3'
        capture_control._no_redirect(project, journal_path)
        if os.path.lexists(journal_path):
            info = journal_path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('Unknown collection lease journal file')
        if not journal_path.is_file() and any(job.get('capture_job_id') for job in jobs):
            raise ValueError('Collection lease journal is missing')
        if collection_log.get_status(journal_path.parent).get('active_lock') is not None:
            raise ValueError('Collection lease remains occupied')
        projected = deepcopy(state)
        archived = []
        for job in projected['jobs']:
            if 'images' not in job:
                continue
            if job['status'] not in FAILED_TERMINAL:
                raise ValueError('Only stopped unsuccessful image payloads can be compacted')
            evidence = _verified_image_evidence(project, job, job)
            if 'worker_result_evidence' in job and job['worker_result_evidence'] != evidence:
                raise ValueError('Existing worker evidence pointer differs')
            job.pop('images')
            job['worker_result_evidence'] = evidence
            archived.append({'job_id': job['id'], **evidence})
        originals_by_id = {job['id']: job for job in jobs}
        for evidence in archived:
            job = originals_by_id[evidence['job_id']]
            if _verified_image_evidence(project, job, job) != {
                    key: value for key, value in evidence.items() if key != 'job_id'}:
                raise ValueError('Worker receipt changed during compaction')
        if _collection_payload_read(project, path)[1] != original:
            raise ValueError('Settings changed during compaction')
        if archived:
            atomic(path, projected)
        _, current = _collection_payload_read(project, path)
        return {'status': 'ok', 'operation': 'compact_collection_settings', 'archived_jobs': archived,
                'before_sha256': expected_settings_sha256, 'after_sha256': hashlib.sha256(current).hexdigest(),
                'before_bytes': len(original), 'after_bytes': len(current),
                'source_files_changed': False, 'business_data_changed': False,
                'website_collection_performed': False}


def next_due(schedule, after):
    """Strictly future Beijing execution; no historical catch-up on save."""
    if not schedule.get('enabled'):
        return None
    if schedule['mode'] == 'once':
        point = datetime.fromisoformat(schedule['at']).replace(tzinfo=BEIJING)
        return stamp(point.astimezone(timezone.utc)) if point > after else None
    local = after.astimezone(BEIJING)
    choices = []
    for clock in schedule['times']:
        hour, minute = map(int, clock.split(':'))
        point = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if point <= local:
            point += timedelta(days=1)
        choices.append(point)
    return stamp(min(choices).astimezone(timezone.utc))


def validate_schedule(payload, at):
    if set(payload) != {'shop_id', 'revision', 'enabled', 'mode', 'times', 'at'}:
        raise ValueError('定时字段无效')
    if type(payload['enabled']) is not bool or type(payload['revision']) is not int:
        raise ValueError('定时版本或开关无效')
    mode, times, point = payload['mode'], payload['times'], payload['at']
    if mode not in ('daily', 'once') or not isinstance(times, list) or not isinstance(point, str):
        raise ValueError('定时模式无效')
    if mode == 'daily':
        if not 1 <= len(times) <= 6 or len(set(times)) != len(times) or any(not isinstance(t, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', t) for t in times):
            raise ValueError('每天设置1至6个不同的北京时间')
        point = ''
    else:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', point):
            raise ValueError('请设置有效的一次执行时间')
        selected = datetime.fromisoformat(point).replace(tzinfo=BEIJING)
        if payload['enabled'] and not at < selected <= at + timedelta(days=366):
            raise ValueError('一次执行时间须在未来一年内')
        times = []
    return {'enabled': payload['enabled'], 'mode': mode, 'times': sorted(times), 'at': point, 'timezone': 'Asia/Shanghai'}


class CollectionService:
    def __init__(self, project, publisher=None, *, runner=None, clock=now, autostart=True):
        self.project = Path(project).resolve()
        self.path = self.project / 'state/local_collection/settings.json'
        self.directory = self.path.parent
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.clock = clock
        self.publisher = publisher
        self.runner = runner or self._execute
        self._image_verifications = {}
        self.state = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {'version': 1, 'schedules': {}, 'jobs': []}
        if self.state.get('version') != 1:
            raise ValueError('Unsupported local collection settings')
        self.state.setdefault('entries', {})
        self.active = None
        self.batch = None
        self.loop_started = False
        # A prior process may still hold capture_control. Never forge its owner or delete locks.
        changed = False
        for job in self.state['jobs']:
            if job.get('browser_mode') == 'codex_iab' and job.get('trigger') != 'coverage_review_recovery':
                if job['status'] == 'host_claiming':
                    job.update(status='manual_review', host_status_unavailable=True,
                               message='接手过程被中断；请复核采集日志和锁，不能重复接手。')
                    changed = True
                continue
            if job['status'] == 'running':
                job.update(status='interrupted', message='服务中断；旧采集证据和锁保留，请复核后重新采集。', ended_at=stamp(self.clock()))
                changed = True
        if changed:
            self._save()
        from .shop_onboarding import ShopOnboarding
        self.onboarding = ShopOnboarding(self)
        if autostart:
            self.start_loop()

    def start_loop(self):
        with self.lock:
            if self.loop_started:
                return
            self.loop_started = True
            threading.Thread(target=self._loop, daemon=True, name='pdd-local-collection').start()

    def _save(self):
        atomic(self.path, self.state)

    def _shop(self, shop_id):
        if not isinstance(shop_id, str) or not re.fullmatch(r'shop_[0-9a-f]{24}', shop_id):
            raise ValueError('店铺编号无效')
        return _resolve_shop(self.project, shop_id)

    def _recovered_images(self, job):
        receipt, recovery = job.get('receipt') or {}, job.get('image_recovery') or {}
        invalid = {'verified': False, 'status': 'unknown'}
        if (not re.fullmatch(r'collect_[0-9a-f]{32}', job.get('id', ''))
                or receipt.get('ok') is not True or receipt.get('status') != 'finished'
                or receipt.get('shop_id') != job.get('shop_id') or recovery.get('run_id') != receipt.get('run_id')):
            return invalid
        try:
            evidence = self.directory / job['id'] / 'image_recovery.json'
            paths = [self.project / 'data' / name for name in ('monitor.sqlite3', 'images.sqlite3')]
            # A changed database or append receipt triggers a fresh SHA/MIME check.
            fingerprints = tuple((path.stat().st_mtime_ns, path.stat().st_size) for path in [*paths, evidence])
            key = (fingerprints, json.dumps(recovery, sort_keys=True), receipt.get('run_id'), job.get('shop_id'),
                   (receipt.get('new_run') or {}).get('cards'))
            previous = self._image_verifications.get(job['id'])
            if previous and previous[0] == key:
                return deepcopy(previous[1])
            if json.loads(evidence.read_text(encoding='utf-8')) != recovery:
                return invalid
            summary = current_run_image_summary(self.project, job['shop_id'], receipt['run_id'],
                                                (receipt.get('new_run') or {}).get('cards'))
            if fingerprints != tuple((path.stat().st_mtime_ns, path.stat().st_size) for path in [*paths, evidence]):
                return invalid
            verified = {'verified': True, 'basis': 'current_run_image_refs', 'shop_id': job['shop_id'],
                        'run_id': receipt['run_id'], **summary}
            self._image_verifications[job['id']] = (key, verified)
            return deepcopy(verified)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            return invalid

    def _public_job(self, job):
        if job.get('browser_mode') != 'codex_iab' or job.get('trigger') == 'coverage_review_recovery':
            result = deepcopy(job)
            result.pop('entry_url', None)
            # Fixed publisher paths remain private dispatch inputs.
            result.pop('release_recovery', None)
            result.pop('exception_review', None)
            if job.get('kind') == 'shop' and job.get('image_recovery'):
                verification = self._recovered_images(job)
                result['image_verification'] = verification
                if verification.get('verified'):
                    result['image_summary'] = {key: verification[key] for key in ('total', 'saved', 'missing', 'status')}
                    if verification['missing']:
                        result.update(status='partial', reason='images_missing')
            result.update(self._recovery(result))
            if job.get('kind') == 'shop':
                metadata = public_collection_job_metadata(self.project, result)
                result.pop('progress', None)
                result.pop('session', None)
                result.update(metadata)
            if (job.get('kind') == 'shop' and job.get('reason') == 'capture_gate_requires_review'
                    and job.get('capture_lock_released') is True):
                result['coverage_review'] = {'available': True, 'shop_id': job['shop_id'], 'job_id': job['id']}
            return result
        result = {key: deepcopy(job[key]) for key in (
            'id', 'shop_id', 'shop_name', 'kind', 'status', 'trigger', 'created_at',
            'claimed_at', 'ended_at', 'capture_job_id', 'browser_mode', 'message',
            'host_status_unavailable', 'superseded_by') if key in job}
        result.update(execution_mode='codex_iab_host', ai_requests=None,
                      website_collection_started=False, accepted_into_history=False,
                      dashboard_built=False, can_cancel=job['status'] == 'awaiting_host')
        result['handoff_text'] = (
            f"请接手采集请求 {job['id']}，店铺 {job['shop_name']}（{job['shop_id']}）。"
            '只使用 Codex 右侧浏览器，先核对店铺后通过 collection_service host-claim 接手。'
            '用固定程序采集上新栏目全部原卡，不读取 SKU；完整性校验、双库备份和副本验收通过后更新数据舱。'
            '若无法完整采集则保留证据并说明原因，不覆盖已有完整清单。')
        if job['status'] != 'host_claimed':
            return result
        try:
            evidence = capture_control.status(self.project, job['capture_job_id'])
            if evidence.get('shop_id') != job['shop_id']:
                raise ValueError('Wrong capture scope')
            # Follow only an existing exclusive retry claim, never infer a child
            # from timestamps or scan unrelated jobs. The original request stays immutable.
            current_id = job['capture_job_id']
            for _ in range(capture_control.MAX_FRESH_RETRIES + 1):
                claim_path = capture_control._job_dir(self.project, current_id) / 'retry_claim.json'
                capture_control._no_redirect(self.project, claim_path)
                if not claim_path.exists():
                    break
                claim = capture_control._read(claim_path)
                child_id = claim.get('child_job_id')
                if claim.get('parent_job_id') != current_id or not isinstance(child_id, str):
                    raise ValueError('Invalid retry claim')
                child = capture_control.status(self.project, child_id)
                parent_index, child_index = evidence.get('fresh_retry_index'), child.get('fresh_retry_index')
                if (child.get('shop_id') != job['shop_id'] or child.get('parent_job_id') != current_id
                        or type(parent_index) is not int or type(child_index) is not int
                        or child_index != parent_index + 1 or child_index > capture_control.MAX_FRESH_RETRIES
                        or child.get('attempt_id') != claim.get('child_attempt_id')):
                    raise ValueError('Retry does not belong to this request')
                current_id, evidence = child_id, child
            else:
                raise ValueError('Retry chain exceeds the existing budget')
            result['capture_job_id'] = current_id
            session = evidence.get('session') or {}
            progress = session.get('progress') or {}
            counts = {key: progress.get(key, 0) for key in ('cards', 'verifiedBatches', 'pending')}
            if any(type(value) is not int or value < 0 for value in counts.values()):
                raise ValueError('Invalid capture counts')
            phase = session.get('phase')
            if phase not in (None, 'ready', 'running', 'complete', 'partial', 'needs_login', 'manual_review', 'failed'):
                raise ValueError('Unknown capture phase')
            result['progress'] = {'cards': counts['cards'], 'verified_batches': counts['verifiedBatches'],
                                  'pending': counts['pending'], 'phase': phase or 'prepared'}
            result['website_collection_started'] = evidence.get('website_collection_started') is True
            accepted = evidence.get('accepted_into_history') is True and bool(evidence.get('run_id'))
            journal_status = evidence.get('journal_status')
            if accepted and journal_status in ('complete', 'partial'):
                result.update(status=journal_status, accepted_into_history=True,
                              run_id=evidence['run_id'], message='本轮已入库；面板是否已更新请刷新核对。')
            elif phase == 'complete':
                result.update(status='validating', message='网页读取已封存，等待完整性校验与入库。')
            elif phase in ('partial', 'needs_login', 'manual_review', 'failed') or journal_status in ('failed', 'partial'):
                result.update(status=phase if phase in TERMINAL else 'manual_review',
                              message='本轮采集已停止，需在当前对话复核；原完整清单保留。')
                if journal_status == 'running':
                    result.update(host_attempt_open=True,
                                  message='网页采集已停止，但宿主日志尚未关闭；请在当前对话封存并结束后再重采。')
            elif phase == 'running':
                result.update(status='running', message='当前对话正在推进右侧浏览器采集。')
            elif phase in (None, 'ready') and journal_status == 'running':
                result.update(status='awaiting_browser', message='Codex 已接手，等待开始读取右侧店铺页。')
            else:
                raise ValueError('Capture state unavailable')
        except (OSError, ValueError, TypeError, KeyError):
            result.update(status='manual_review', host_status_unavailable=True,
                          message='无法核对宿主采集证据；请在当前对话复核，不能重复发起。')
        return result

    @staticmethod
    def _recovery(job):
        reason = (normalize_capture_failure_reason(job.get('reason')) or {}).get('code')
        if job.get('status') == 'needs_login':
            reason = 'login_required'
        elif job.get('status') == 'needs_browser':
            reason = 'connection_required'
        elif job.get('status') == 'needs_url' and reason is None:
            reason = 'entry_unavailable'
        reasons = {'login_required', 'entry_unavailable', 'zero_products',
                   'identity_mismatch', 'access_restricted', 'connection_required'}
        required = job.get('status') in TERMINAL and reason in reasons
        return {'recovery_required': required, 'recovery_reason': reason if required else None}

    def _public_entry(self, shop_id):
        entry = self.state['entries'].get(shop_id) or {}
        return {'revision': entry.get('revision', 0), 'configured': bool(entry.get('entry_url')),
                'verification': entry.get('verification', 'unverified'),
                'updated_at': entry.get('updated_at'), 'verified_at': entry.get('verified_at')}

    def _entry_value(self, shop_id, url):
        previous = self.state['entries'].get(shop_id) or {}
        if previous.get('entry_url') == url:
            return deepcopy(previous)
        return {'revision': previous.get('revision', 0) + 1, 'entry_url': url,
                'verification': 'unverified', 'updated_at': stamp(self.clock())}

    def update_entry(self, payload):
        if set(payload) != {'shop_id', 'entry_url', 'revision'} or type(payload['revision']) is not int or payload['revision'] < 0:
            raise ValueError('店铺入口字段或版本无效')
        shop_id = payload['shop_id']
        self._shop(shop_id)
        url = public_shop_entry_url(payload['entry_url'])
        with self.lock:
            from .shop_management import require_active_shop
            require_active_shop(self.project, shop_id)
            previous = self.state['entries'].get(shop_id)
            if payload['revision'] != (previous or {}).get('revision', 0):
                return 409, {'message': '店铺入口已更新，请刷新后再保存。', 'entry': self._public_entry(shop_id)}
            self.state['entries'][shop_id] = self._entry_value(shop_id, url)
            try:
                self._save()
            except OSError:
                if previous is None:
                    self.state['entries'].pop(shop_id, None)
                else:
                    self.state['entries'][shop_id] = previous
                raise
            return 200, {'message': '本机入口已保存，下次采集时核对实际店铺；尚未采集或确认身份。',
                         'entry': self._public_entry(shop_id)}

    def _active(self, job):
        public = self._public_job(job)
        return public.get('host_status_unavailable') is True or public.get('host_attempt_open') is True or public['status'] in (
            'queued', 'running', 'awaiting_host', 'host_claiming', 'awaiting_browser', 'validating')

    def _observation(self, shop_id, observation_id):
        if type(observation_id) is not int or observation_id < 1:
            raise ValueError('原卡编号无效')
        from contextlib import closing
        import sqlite3
        with closing(sqlite3.connect((self.project / 'data/monitor.sqlite3').as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT o.*, r.shop_id FROM observations o JOIN runs r ON r.run_id=o.run_id WHERE o.observation_id=? AND r.shop_id=?', (observation_id, shop_id)).fetchone()
        if row is None:
            raise ValueError('此原卡不属于当前店铺')
        return dict(row)


    def _capture_lock_status(self):
        """Global ownership is separate from any shop's historical result."""
        from . import collection_recovery as recovery
        try:
            journal_path = self.project / 'state/collection_attempts/journal.sqlite3'
            capture_control._no_redirect(self.project, journal_path)
            if not journal_path.exists():
                # A first-ever request has no journal yet. A missing journal
                # after a capture was recorded cannot prove that its lease ended.
                return {'status': 'unknown' if any(job.get('capture_job_id') for job in self.state['jobs']) else 'free'}
            owner = recovery.current_owner(self.project)
            if owner is None:
                return {'status': 'free'}
            try:
                local, capture = recovery.capture_owner(self.project, owner, self.state['jobs'])
            except recovery.RecoveryBlocked:
                # Count-review publication owns a separate attempt over the
                # original sealed capture. It must not look like a free slot.
                if owner.get('trigger_kind') != 'manual_publication_recovery':
                    raise
                original_attempt = (owner.get('evidence') or {}).get('original_attempt_id')
                if not re.fullmatch(r'attempt_[0-9a-f]{32}', original_attempt or ''):
                    raise ValueError('Publication owner has no original attempt binding')
                matches = []
                for candidate in self.state['jobs']:
                    if (candidate.get('kind') != 'shop' or candidate.get('shop_id') != owner['shop_id']
                            or candidate.get('trigger') in ('coverage_review_recovery', 'publication_recovery', 'capture_exception_recovery')
                            or not re.fullmatch(r'capture_[0-9a-f]{32}', candidate.get('capture_job_id', ''))):
                        continue
                    path = capture_control._job_dir(self.project, candidate['capture_job_id']) / 'job.json'
                    capture_control._no_redirect(self.project, path)
                    if not path.is_file() or capture_control._read(path).get('attempt_id') != original_attempt:
                        continue
                    capture = capture_control._job(self.project, candidate['capture_job_id'])
                    claim = capture_control._publication_recovery(self.project, capture)
                    if claim and claim[0]['recovery_attempt_id'] == owner['attempt_id']:
                        matches.append((candidate, capture))
                if len(matches) != 1:
                    raise ValueError('Publication owner is not uniquely bound')
                local, capture = matches[0]
            name = self._shop(owner['shop_id'])['shop_name']
            if (not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 120
                    or any(ord(ch) < 32 for ch in name) or capture['shop_id'] != owner['shop_id']
                    or not re.fullmatch(r'shop_[0-9a-f]{24}', owner['shop_id'])
                    or not re.fullmatch(r'collect_[0-9a-f]{32}', local['id'])
                    or local.get('status') not in TERMINAL | {'queued', 'running', 'validating', 'awaiting_host', 'host_claiming', 'awaiting_browser'}):
                return {'status': 'unknown'}
            return {'status': 'held', 'owner_shop_id': owner['shop_id'], 'owner_shop_name': name,
                    'owner_job_id': local['id'], 'owner_job_status': local['status']}
        except Exception:
            return {'status': 'unknown'}

    def _queued_recovery_ready(self, job, ownership):
        """Only the original, pinned recovery can use its existing owner slot.

        These are read-only checks. The worker repeats the original protocol;
        a trigger name or matching shop alone never authorizes recovery.
        """
        from . import collection_recovery as recovery
        try:
            trigger = job.get('trigger')
            if (ownership.get('status') not in ('free', 'held') or job.get('kind') != 'shop'
                    or job.get('status') != 'queued'
                    or job.get('host_attempt_open') is True or job.get('host_status_unavailable') is True
                    or not re.fullmatch(r'collect_[0-9a-f]{32}', job.get('id', ''))
                    or not re.fullmatch(r'capture_[0-9a-f]{32}', job.get('capture_job_id', ''))):
                return False
            parents = [row for row in self.state['jobs'] if row['id'] == job.get('recovery_of')]
            if len(parents) != 1:
                return False
            parent = parents[0]
            local_id = parent['id'] if trigger == 'coverage_review_recovery' else job.get('original_job_id')
            originals = [row for row in self.state['jobs'] if row['id'] == local_id]
            if len(originals) != 1:
                return False
            original = originals[0]
            if (parent.get('shop_id') != job.get('shop_id') or parent.get('kind') != 'shop'
                    or parent.get('status') not in TERMINAL or original.get('status') not in TERMINAL
                    or original.get('kind') != 'shop' or original.get('shop_id') != job.get('shop_id')
                    or original.get('capture_job_id') != job.get('capture_job_id')
                    or (ownership['status'] == 'held' and
                        (ownership.get('owner_shop_id') != job.get('shop_id') or ownership.get('owner_job_id') != original['id']))):
                return False
            if self._recovery_slot_busy(original, job['capture_job_id'],
                    allow_free=trigger in ('coverage_review_recovery', 'capture_exception_recovery'),
                    ignored_queued_job=job):
                return False
            directory = self.directory / job['id']
            request_path = directory / 'request.json'
            capture_control._no_redirect(self.project, request_path)
            request = capture_control._read(request_path)
            if trigger == 'coverage_review_recovery':
                from .collection_review import validate_confirmation
                path = directory / 'review_authorization.json'
                capture_control._no_redirect(self.project, path)
                authority = capture_control._read(path)
                if (job.get('publication_only') is not True
                        or authority.get('schema_version') != 1
                        or authority.get('kind') != 'explicit_sealed_publication_request'
                        or authority.get('job_id') != job['id'] or authority.get('shop_id') != job['shop_id']
                        or authority.get('count_policy') != 'latest_verified_capture'
                        or authority.get('human_count_confirmation_required') is not False
                        or request != {'kind': 'shop', 'publication_only': True,
                            'original_request_id': parent['id'], 'capture': {'job_id': job['capture_job_id']}}):
                    return False
                validate_confirmation(self.project, parent, authority['confirmation'])
                return True
            if job.get('browser_mode') != 'local_chrome':
                return False
            capture = capture_control._job(self.project, job['capture_job_id'])
            if capture['shop_id'] != job['shop_id']:
                return False
            if trigger == 'capture_exception_recovery':
                reference = job.get('exception_review') or {}
                if request != {'kind': 'shop', 'exception_review_only': True,
                        'recovery_of': parent['id'], 'reference': reference}:
                    return False
                if recovery.image_review_scope(self.project, original, capture) != reference:
                    return False
                if ownership['status'] == 'free':
                    return recovery.confirmed_image_review(self.project, reference)
            elif trigger == 'publication_recovery':
                reference = job.get('release_recovery') or {}
                if (ownership['status'] != 'held' or request != {'kind': 'shop', 'publication_only': True,
                        'shop_id': job['shop_id'], 'original_request_id': original['id'],
                        'recovery_of': parent['id'], 'capture': {'job_id': job['capture_job_id'],
                            'attempt_id': reference.get('attempt_id')},
                        'snapshot_sha256': reference.get('snapshot_sha256'),
                        'prepared_sha256': reference.get('prepared_sha256')}):
                    return False
                session, _ = recovery.stopped_session(self.project, capture)
                if recovery.publication_reference(self.project, original, capture, session) != reference:
                    return False
            else:
                return False
            owner = recovery.current_owner(self.project)
            if owner is None:
                return False
            local, current = recovery.capture_owner(self.project, owner, self.state['jobs'])
            return (local['id'] == original['id'] and current['job_id'] == capture['job_id']
                    and owner['shop_id'] == job['shop_id'] and current['attempt_id'] == capture['attempt_id'])
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
            return False

    def _queued_wait(self, jobs, ownership, *, running=False):
        """Describe the exact blocker on queued requests, preserving their intent."""
        status = ownership.get('status')
        waiting = {'reason': 'previous_worker_running' if running else
                   'capture_owner_held' if status == 'held' else 'capture_owner_unconfirmed'}
        if status == 'held':
            waiting.update({key: ownership[key] for key in ('owner_shop_id', 'owner_job_id') if key in ownership})
            name = ownership.get('owner_shop_name') or '上家店铺'
            message = (f'等待{name}完成主图核验、保存和页面更新；本店保持排队，尚未开始采集。' if running else
                       f'等待{name}上次任务处理或入库完成；本店保持排队，尚未开始采集。')
        else:
            message = '上次采集占用尚未核对，当前请求保持排队；未开始采集，也未解除原占用。'
        changed = False
        for job in jobs:
            if job.get('queue_wait') != waiting or job.get('message') != message:
                job.update(queue_wait=deepcopy(waiting), message=message)
                changed = True
        if changed:
            self._save()

    def _recovery_slot_busy(self, original, capture_id, *, allow_free=False, ignored_queued_job=None):
        """An unstarted queue is not an executing worker or a recovery claim.

        Callers still validate the original authorization and stopped helper.
        Only that exact original owner can bypass ordinary waiting requests;
        queued requests are retained, and no lease is removed here.
        """
        if self.active is not None:
            return True
        if (original.get('kind') != 'shop' or original.get('status') not in TERMINAL
                or original.get('capture_job_id') != capture_id
                or not re.fullmatch(r'collect_[0-9a-f]{32}', original.get('id', ''))
                or not re.fullmatch(r'capture_[0-9a-f]{32}', capture_id or '')):
            return True
        ownership = self._capture_lock_status()
        if ownership.get('status') == 'held':
            if (ownership.get('owner_shop_id') != original.get('shop_id')
                    or ownership.get('owner_job_id') != original['id']):
                return True
        elif ownership.get('status') != 'free' or not allow_free:
            return True
        try:
            for row in self.state['jobs']:
                if row is ignored_queued_job and row.get('status') == 'queued':
                    # Only dispatch passes the exact, separately source-checked
                    # candidate object. This is not a general job-ID exemption.
                    continue
                public = self._public_job(row)
                # Raw and independently checked public status both matter:
                # a finished-looking host row may still have an open attempt.
                if (row.get('host_status_unavailable') is True or row.get('host_attempt_open') is True
                        or public.get('host_status_unavailable') is True or public.get('host_attempt_open') is True):
                    return True
                actual = {'running', 'awaiting_host', 'host_claiming', 'host_claimed', 'awaiting_browser', 'validating'}
                if row.get('status') in actual or public.get('status') in actual:
                    return True
                if row.get('status') != 'queued' and public.get('status') != 'queued':
                    continue
                if (row.get('status') != 'queued' or public.get('status') != 'queued'
                        or row.get('browser_mode') != 'local_chrome'
                        or row.get('kind') not in ('shop', 'sku', 'sku_batch')
                        or row.get('trigger') in ('coverage_review_recovery', 'publication_recovery', 'capture_exception_recovery')
                        or any(key in row for key in ('started_at', 'claimed_at', 'capture_job_id', 'original_job_id',
                                                     'recovery_of', 'publication_only', 'release_recovery', 'exception_review'))):
                    return True
            return False
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
            return True

    def _queue_exception_review(self, requested, local, capture, reference):
        from . import collection_recovery as recovery
        existing = next((row for row in self.state['jobs'] if row.get('trigger') == 'capture_exception_recovery'
                         and row.get('recovery_of') == requested['id'] and row.get('original_job_id') == local['id']
                         and row.get('shop_id') == requested['shop_id']), None)
        if existing is not None:
            pending = existing.get('status') in ('queued', 'running')
            confirmed = False
            if not pending:
                try:
                    confirmed = recovery.confirmed_image_review(self.project, existing.get('exception_review') or {})
                except Exception:
                    pass
            status = 'pending' if pending else 'released' if confirmed else 'blocked'
            message = ('正在核对原完整封存和入库状态；尚未确认解除占用。' if pending else
                       '异常占用已解除；完整封存和原失败保留，商品尚未入库。' if confirmed else
                       '上次异常处理未确认完成；原封存和占用保留，请刷新核对。')
            code, result = self._manual_recovery_result(requested, status, 'capture_exception_review_'+status,
                message, recovery_job_id=existing['id'])
            result['recovery_job'] = self._public_job(existing)
            return code, result
        child = {'id': 'collect_' + uuid.uuid4().hex, 'kind': 'shop', 'browser_mode': 'local_chrome',
            'trigger': 'capture_exception_recovery', 'shop_id': requested['shop_id'],
            'shop_name': self._shop(requested['shop_id'])['shop_name'], 'status': 'queued',
            'created_at': stamp(self.clock()), 'capture_job_id': capture['job_id'],
            'recovery_of': requested['id'], 'original_job_id': local['id'],
            'exception_review': reference, 'message': '等待核对完整封存并解除保存前异常占用；不启动采集。'}
        directory = self.directory / child['id']
        capture_control._no_redirect(self.project, directory)
        directory.mkdir(parents=True)
        atomic(directory / 'request.json', {'kind': 'shop', 'exception_review_only': True,
               'recovery_of': requested['id'], 'reference': reference})
        self.state['jobs'].append(child)
        self._save()
        _, result = self._manual_recovery_result(requested, 'pending', 'capture_exception_review_queued',
            '正在排队核对原完整封存和入库状态；尚未解除占用，不会重新采集。', recovery_job_id=child['id'])
        result['recovery_job'] = self._public_job(child)
        self.wake.set()
        return 202, result

    def status(self, shop_id, observation_id=None):
        self._shop(shop_id)
        with self.lock:
            jobs = [self._public_job(j) for j in self.state['jobs'] if j['shop_id'] == shop_id
                    and j.get('trigger') != 'capture_exception_recovery'
                    and (observation_id is None or j.get('observation_id') == observation_id)]
            for job in jobs:
                progress = self.directory / job['id'] / 'progress.json'
                if (job.get('kind') != 'shop' and (job.get('browser_mode') != 'codex_iab'
                        or job.get('trigger') == 'coverage_review_recovery')
                        and job['status'] == 'running' and progress.exists()):
                    try:
                        job['progress'] = json.loads(progress.read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        pass
            schedule = deepcopy(self.state['schedules'].get(shop_id, {'revision': 0, 'enabled': False, 'mode': 'daily', 'times': ['08:00', '20:00'], 'at': '', 'timezone': 'Asia/Shanghai', 'next_at': None}))
            if self._schedule_suspended(shop_id, schedule):
                schedule.update(enabled=False, next_at=None, resume_required=True)
            result = {'shop_id': shop_id, 'schedule': schedule, 'jobs': jobs[-12:][::-1], 'scheduler_running': True, 'poll_seconds': 15,
                      'message': '电脑和本机面板服务需运行；超过10分钟的错过任务记录为错过，不连续补跑。'}
            result['capture_lock'] = self._capture_lock_status()
            result['browser_mode'] = browser_mode(self.project)
            result['local_worker_available'] = result['browser_mode'] == 'local_chrome'
            # Availability means this local worker is configured, not that the
            # user has already accepted Chrome's per-connection permission.
            result['browser_connector'] = 'normal_chrome_auto_connect' if result['local_worker_available'] else None
            result['scheduler_running'] = result['local_worker_available']
            current_jobs = [job for job in jobs if job.get('kind') == 'shop'
                            and job.get('browser_mode', 'local_chrome') == result['browser_mode']]
            reviews = [self._public_job(row) for row in self.state['jobs'] if row.get('shop_id') == shop_id
                       and row.get('trigger') == 'capture_exception_recovery']
            result['recovery_job'] = deepcopy(reviews[-1]) if reviews else None
            result['latest_job'] = deepcopy(current_jobs[-1]) if current_jobs else None
            latest = result['latest_job'] or {}
            # A lock-denied click made no capture. After an explicit, validated
            # recovery of its owner, show that recovered collection while keeping
            # the denied request and its failure receipt in the job history.
            resolved_id = latest.get('recovery_resolved_by')
            if (latest.get('status') == 'manual_review' and latest.get('reason') == 'capture_lock_held'
                    and latest.get('capture_lock_released') is True and isinstance(resolved_id, str)):
                recovered = next((candidate for candidate in current_jobs if candidate['id'] == resolved_id), None)
                if (recovered and recovered.get('shop_id') == shop_id and recovered.get('status') == 'complete'
                        and recovered.get('dashboard_built') is True and confirmed_shop_release(recovered, recovered)):
                    result['latest_job'] = deepcopy(recovered)
            sku_jobs = [job for job in jobs if job.get('kind') == 'sku_batch'
                        and job.get('browser_mode', 'local_chrome') == result['browser_mode']]
            result['latest_sku_batch_job'] = deepcopy(sku_jobs[-1]) if sku_jobs else None
            result.update(self._recovery(result['latest_job'] or {}))
            result['entry'] = self._public_entry(shop_id)
        if observation_id is not None:
            observation = self._observation(shop_id, observation_id)
            from .sku_store import read_latest, sku_eligible
            result['sku'] = read_latest(self.project, shop_id, observation_id)
            result['sku_eligibility'] = {'eligible': sku_eligible(observation),
                'reason': '仅采集销量 1–10 和超过 10 件的商品；未出单、模糊或缺失销量暂不采集。'}
            with self.lock:
                parents = [j for j in self.state['jobs'] if j.get('shop_id') == shop_id
                           and j.get('kind') in ('shop', 'sku_batch') and j.get('browser_mode') != 'codex_iab']
                parent = self._public_job(parents[-1]) if parents else None
                if parent and parent.get('status') == 'running':
                    path = self.directory / parent['id'] / 'progress.json'
                    try:
                        parent['progress'] = json.loads(path.read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        pass
                if parent and parent.get('progress'):
                    progress = parent['progress']
                    progress.update(completed=progress.get('sku_completed'), total=progress.get('sku_total'),
                                    current_observation_id=progress.get('sku_observation_id'))
                result['sku_pipeline'] = parent
        return result

    def _schedule_suspended(self, shop_id, schedule):
        from .shop_management import management_fields_for_shop, require_active_shop, ShopDeleted
        try:
            require_active_shop(self.project, shop_id)
        except ShopDeleted:
            return True
        blocked = management_fields_for_shop(self.project, shop_id)['schedule_blocked_since']
        if not blocked:
            return False
        updated = schedule.get('updated_at')
        return not updated or datetime.fromisoformat(updated.replace('Z', '+00:00')) <= datetime.fromisoformat(blocked.replace('Z', '+00:00'))

    def schedule(self, payload):
        shop_id = payload.get('shop_id')
        self._shop(shop_id)
        selected = validate_schedule(payload, self.clock())
        if selected['enabled'] and browser_mode(self.project) == 'codex_iab':
            return 409, {'message': '右侧浏览器定时执行尚未接通，不能开启后台采集；原时间设置保留。'}
        with self.lock:
            from .shop_management import require_active_shop
            require_active_shop(self.project, shop_id)
            previous = self.state['schedules'].get(shop_id, {'revision': 0})
            if payload['revision'] != previous['revision']:
                return 409, {'message': '设置已更新，请刷新后再保存。'}
            selected.update(revision=previous['revision'] + 1, updated_at=stamp(self.clock()), next_at=next_due(selected, self.clock()), blocked_by=None)
            self.state['schedules'][shop_id] = selected
            self._save()
            self.wake.set()
            return 200, {'message': '本店定时设置已保存。', 'schedule': deepcopy(selected)}

    def probe(self, payload):
        if set(payload) != {'url'}:
            raise ValueError('链接检查字段无效')
        return self._probe(public_probe_url(payload['url']))

    def verify_storefront(self, url, *, onboarding_id=None):
        """Internal identity check; the public probe API cannot enable it."""
        return self._probe(public_shop_entry_url(url), verify_storefront=True, onboarding_id=onboarding_id)

    def _probe(self, url, *, verify_storefront=False, onboarding_id=None):
        if browser_mode(self.project) == 'codex_iab':
            return 409, {'message': '已改用 Codex 右侧浏览器，请在当前对话发起页面检查；不启动外部浏览器。'}
        with self.lock:
            existing = next((j for j in self.state['jobs'] if j['kind'] == 'probe'
                             and j.get('url') == url and bool(j.get('verify_storefront')) == verify_storefront
                             and j.get('onboarding_id') == onboarding_id
                             and (j['status'] in ('queued', 'running') or onboarding_id is not None)), None)
            if existing:
                return 202, {'job': deepcopy(existing)}
            if sum(j['status'] in ('queued', 'running') for j in self.state['jobs']) >= 12:
                return 409, {'message': '采集队列已满'}
            job = {'id': 'collect_' + uuid.uuid4().hex, 'kind': 'probe', 'shop_id': None,
                   'url': url, 'status': 'queued', 'trigger': 'manual', 'created_at': stamp(self.clock()),
                   'message': '等待 Chrome 检查公开页面。'}
            if verify_storefront:
                job['verify_storefront'] = True
            if onboarding_id is not None:
                job['onboarding_id'] = onboarding_id
            self.state['jobs'].append(job)
            try:
                self._save()
            except OSError:
                self.state['jobs'].remove(job)
                raise
            self.wake.set()
            return 202, {'job': deepcopy(job)}

    def probe_status(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r'collect_[0-9a-f]{32}', job_id):
            raise ValueError('链接检查编号无效')
        with self.lock:
            job = next((j for j in self.state['jobs'] if j['kind'] == 'probe' and j['id'] == job_id), None)
            if not job:
                raise ValueError('链接检查不存在')
            return deepcopy(job)

    def onboard(self, payload):
        return self.onboarding.start(payload)

    def onboard_status(self, *, id=None, target_id=None):
        return self.onboarding.status(id=id, target_id=target_id)

    def onboard_cancel(self, payload):
        return self.onboarding.cancel(payload)

    def onboard_collect(self, payload):
        return self.onboarding.collect(payload)

    def shop_directory(self):
        return self.onboarding.directory()

    def check_duplicate(self, payload):
        """Advisory read only; original action guards still validate on submit."""
        from .shop_duplicate import check_shop_duplicate, read_registration_requests, validate_duplicate_payload
        validate_duplicate_payload(payload)  # Reject malformed scopes before I/O.
        registrations = read_registration_requests(self.project)
        with self.lock:
            directory = self.shop_directory()
            return 200, check_shop_duplicate(directory, payload, jobs=deepcopy(self.state['jobs']),
                                        onboardings=deepcopy(self.onboarding.rows),
                                        registrations=registrations, checked_at=stamp(self.clock()))

    def manage_shop(self, payload):
        """One small compare-and-swap; never rebuild or erase source data."""
        from .project_maintenance import maintenance_lock, MaintenanceBusy
        from .shop_management import set_shop_management, create_shop_category, ShopManagementConflict, ShopManagementBusy
        try:
            with maintenance_lock(self.project, blocking=False), self.lock:
                current = self.shop_directory()
                def busy(_target, _aliases):
                    return bool(self.active or any(self._active(job) for job in self.state['jobs'])
                                or any(row['status'] in ('queued', 'running') for row in self.onboarding.rows))
                if isinstance(payload, dict) and payload.get('operation') == 'category_create':
                    receipt = create_shop_category(self.project, payload, now=self.clock())
                else:
                    receipt = set_shop_management(self.project, current['targets'], payload,
                                                 active_check=busy, now=self.clock())
                return 200, {'status': 'ok', 'receipt': receipt, 'directory': self.shop_directory()}
        except ShopManagementConflict as error:
            return 409, {'status': 'failed', 'error_code': 'revision_conflict',
                         'management_revision': error.current_revision, 'message': str(error)}
        except (ShopManagementBusy, MaintenanceBusy) as error:
            return 409, {'status': 'failed', 'error_code': 'management_busy',
                         'message': str(error) if isinstance(error, ShopManagementBusy) else '当前正在采集、保存或备份，请完成后再管理店铺。'}

    def review(self, shop_id, job_id):
        """Read sealed count differences without accepting or collecting anything."""
        from .collection_review import detail, COLLECT_ID
        self._shop(shop_id)
        if not isinstance(job_id, str) or not COLLECT_ID.fullmatch(job_id):
            raise ValueError('Invalid review request ID')
        with self.lock:
            parent = next((j for j in self.state['jobs'] if j['id'] == job_id and j['shop_id'] == shop_id), None)
            if not parent:
                raise ValueError('This review request does not belong to the selected shop')
            child = next((j for j in self.state['jobs'] if j.get('recovery_of') == job_id
                          and j['shop_id'] == shop_id and j.get('trigger') == 'coverage_review_recovery'), None)
            try:
                value = detail(self.project, deepcopy(parent))
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                value = {'available': False, 'can_continue': False, 'shop_id': shop_id, 'job_id': job_id,
                         'message': '本轮原封存、参照或恢复证据暂不可确认，未继续保存；请复核原记录。'}
            return {'review': value, 'recovery_job': self._public_job(child) if child else None}

    def continue_review(self, payload):
        """Explicit user confirmation queues publication only; no fresh browser task."""
        from .collection_review import validate_confirmation, FIELDS
        from .competitor_registry import write_new_json
        from .project_maintenance import maintenance_lock, MaintenanceBusy
        if set(payload) != FIELDS:
            raise ValueError('Invalid publication review fields')
        self._shop(payload['shop_id'])
        with self.lock:
            existing = next((j for j in self.state['jobs'] if j.get('recovery_of') == payload['job_id']
                             and j.get('shop_id') == payload['shop_id']
                             and j.get('trigger') == 'coverage_review_recovery'), None)
            if existing and existing['status'] in ('queued', 'running'):
                saved = capture_control._read(self.directory / existing['id'] / 'review_authorization.json')
                if saved.get('confirmation') != payload:
                    raise ValueError('Repeated confirmation differs from its immutable request')
                return 200, {'message': '本轮已在继续保存，请查看处理进度。', 'job': self._public_job(existing)}
        try:
            with maintenance_lock(self.project, blocking=False), self.lock:
                from .shop_management import require_active_shop
                require_active_shop(self.project, payload['shop_id'])
                parent = next((j for j in self.state['jobs'] if j['id'] == payload['job_id']
                               and j['shop_id'] == payload['shop_id']), None)
                if parent is None:
                    raise ValueError('Wrong shop review scope')
                validate_confirmation(self.project, parent, payload)
                existing = next((j for j in self.state['jobs'] if j.get('recovery_of') == parent['id']
                                 and j['shop_id'] == parent['shop_id']
                                 and j.get('trigger') == 'coverage_review_recovery'), None)
                if existing:
                    authorization = capture_control._read(self.directory / existing['id'] / 'review_authorization.json')
                    if authorization.get('confirmation') != payload:
                        raise ValueError('Repeated confirmation differs from its immutable request')
                    if existing['status'] in ('queued', 'running'):
                        return 200, {'message': '本轮已在继续保存，请查看处理进度。', 'job': self._public_job(existing)}
                    if existing.get('dashboard_built') is True and confirmed_shop_release(existing, existing):
                        return 200, {'message': '本轮已经完成，复用原保存结果。', 'job': self._public_job(existing)}
                    if self._recovery_slot_busy(parent, parent['capture_job_id'], allow_free=True):
                        return 409, {'message': '当前还有执行任务或占用尚未核对，请等它完成后继续本轮保存。'}
                    existing.update(status='queued', message='等待继续原封存保存；未重新采集网页。')
                    self._save()
                    self.wake.set()
                    return 202, {'message': existing['message'], 'job': self._public_job(existing)}
                if self._recovery_slot_busy(parent, parent['capture_job_id'], allow_free=True):
                    return 409, {'message': '当前还有执行任务或占用尚未核对，请等它完成后继续本轮保存。'}
                shop = self._shop(parent['shop_id'])
                job = {'id': 'collect_' + uuid.uuid4().hex, 'kind': 'shop', 'shop_id': parent['shop_id'],
                       'shop_name': shop['shop_name'], 'browser_mode': parent.get('browser_mode', 'local_chrome'),
                       'status': 'queued', 'trigger': 'coverage_review_recovery',
                       'created_at': stamp(self.clock()), 'capture_job_id': parent['capture_job_id'],
                       'recovery_of': parent['id'], 'publication_only': True,
                       'count_policy': 'latest_verified_capture', 'human_count_confirmation_required': False,
                       'message': '按本轮实际数量继续保存，等待图片核验、保存和页面更新；未重新采集网页。'}
                directory = self.directory / job['id']
                directory.mkdir(parents=True, exist_ok=False)
                write_new_json(directory / 'review_authorization.json',
                    {'schema_version': 1, 'kind': 'explicit_sealed_publication_request',
                     'job_id': job['id'], 'shop_id': job['shop_id'], 'confirmation': deepcopy(payload),
                     'count_policy': 'latest_verified_capture', 'human_count_confirmation_required': False})
                write_new_json(directory / 'request.json', {'kind': 'shop', 'publication_only': True,
                    'original_request_id': parent['id'], 'capture': {'job_id': parent['capture_job_id']}})
                self.state['jobs'].append(job)
                try:
                    self._save()
                except OSError:
                    self.state['jobs'].remove(job)
                    raise
                self.wake.set()
                return 202, {'message': job['message'], 'job': self._public_job(job)}
        except MaintenanceBusy:
            return 409, {'message': '当前正在采集、保存或备份；本轮封存保留，稍后继续保存。'}

    def start(self, payload, trigger='manual', *, onboarding_id=None, batch_context=None):
        if (not {'shop_id', 'kind'} <= set(payload)
                or set(payload) - {'shop_id', 'kind', 'observation_id', 'entry_url', 'entry_revision'}
                or ('entry_revision' in payload and 'entry_url' not in payload)):
            raise ValueError('采集字段无效')
        shop = self._shop(payload['shop_id'])
        if payload['kind'] not in ('shop', 'sku', 'sku_batch') or (payload['kind'] == 'sku') != ('observation_id' in payload):
            raise ValueError('采集类型无效')
        if payload['kind'] == 'sku_batch' and ('entry_url' in payload or trigger != 'manual'):
            raise ValueError('SKU 补采使用已保存的本店入口，仅支持手动开始')
        if payload['kind'] == 'sku':
            if 'entry_url' in payload:
                raise ValueError('店铺入口不用于 SKU 采集')
            from .sku_store import sku_eligible
            observation = self._observation(payload['shop_id'], payload['observation_id'])
            if not sku_eligible(observation):
                return 409, {'message': '此商品没有精确的正销量，暂不采集 SKU。'}
        entry_url = public_shop_entry_url(payload['entry_url']) if 'entry_url' in payload else None
        if 'entry_revision' in payload and (type(payload['entry_revision']) is not int or payload['entry_revision'] < 0):
            raise ValueError('店铺入口版本无效')
        if entry_url is not None and trigger != 'manual':
            raise ValueError('新店铺入口只接受手动提交')
        mode = browser_mode(self.project)
        if mode == 'codex_iab' and (payload['kind'] != 'shop' or trigger != 'manual'):
            return 409, {'message': '右侧浏览器仅接受手动全店采集请求；SKU 与定时独立执行尚未开启。'}
        if mode == 'codex_iab' and entry_url is not None:
            return 409, {'message': '当前为右侧浏览器模式，新入口需由宿主核对后使用。'}
        with self.lock:
            batch_run = None
            if batch_context is not None:
                batch_id, index = batch_context
                batch_run = next((row for row in self.state.get('batch_runs', []) if row['id'] == batch_id), None)
                if (not batch_run or batch_run['status'] not in ('starting', 'starting_next')
                        or type(index) is not int or index != len(batch_run['jobs'])
                        or index >= len(batch_run['targets']) or trigger != batch_run['trigger']
                        or payload != {'shop_id': batch_run['targets'][index]['shop_id'], 'kind': 'shop'}):
                    raise ValueError('批次与店铺范围不符。')
            if onboarding_id is not None:
                parent = next((row for row in self.onboarding.rows if row['id'] == onboarding_id), None)
                if (not parent or parent.get('shop_id') != payload['shop_id']
                        or parent.get('original_url') != entry_url or parent.get('cancel_requested')
                        or not parent.get('collection_requested_at')
                        or payload['kind'] != 'shop' or trigger != 'manual'):
                    raise ValueError('Invalid internal onboarding collection scope')
                child = next((j for j in self.state['jobs'] if j.get('onboarding_id') == onboarding_id and j['kind'] == 'shop'), None)
                if child:
                    return 202, {'job': self._public_job(child), 'entry': self._public_entry(payload['shop_id'])}
            from .shop_management import require_active_shop
            require_active_shop(self.project, payload['shop_id'])
            active = [j for j in self.state['jobs'] if j['shop_id'] == payload['shop_id'] and self._active(j)]
            replaceable = [j for j in active if mode == 'local_chrome' and trigger == 'manual'
                           and payload['kind'] == 'shop' and j.get('browser_mode') == 'codex_iab'
                           and j['status'] == 'awaiting_host' and not j.get('capture_job_id')]
            existing = next((j for j in active if j not in replaceable), None)
            if existing:
                if batch_run is not None:
                    return 409, {'message': '本店已有独立任务，本批次暂停；请先查看原任务。'}
                if onboarding_id is not None and existing.get('onboarding_id') != onboarding_id:
                    return 409, {'message': '本店已有独立采集任务，请先查看该任务；本次接入不重复采集。', 'job': self._public_job(existing)}
                if entry_url is not None and existing.get('entry_url') != entry_url:
                    return 409, {'message': '本店已有未结束任务；不能在采集中替换其入口。', 'job': self._public_job(existing)}
                return 202, {'message': '本店已有未结束请求，请查看当前任务。', 'job': self._public_job(existing)}
            previous_entry = self.state['entries'].get(payload['shop_id'])
            entry_revision = (previous_entry or {}).get('revision', 0)
            if 'entry_revision' in payload and payload['entry_revision'] != entry_revision:
                return 409, {'message': '店铺入口已更新，请刷新后重新开始。', 'entry': self._public_entry(payload['shop_id'])}
            if sum(self._active(j) for j in self.state['jobs']) - len(replaceable) >= 12:
                return 409, {'message': '采集队列已满，请等待或取消任务。'}
            message = '请求已保存，等待 Codex 接手；尚未开始读取网页。' if mode == 'codex_iab' else '等待本机采集器；与其他店铺串行执行。'
            job_payload = {key: value for key, value in payload.items() if key not in ('entry_url', 'entry_revision')}
            job = {'id': 'collect_' + uuid.uuid4().hex, **job_payload, 'shop_name': shop['shop_name'],
                   'browser_mode': mode, 'status': 'awaiting_host' if mode == 'codex_iab' else 'queued',
                   'trigger': trigger, 'created_at': stamp(self.clock()), 'message': message}
            if onboarding_id is not None:
                job['onboarding_id'] = onboarding_id
            if batch_run is not None:
                job.update(batch_run_id=batch_context[0], batch_index=batch_context[1])
            if payload['kind'] == 'sku_batch':
                from .collection_worker import latest_complete_sku_run
                job.update(source_run_id=latest_complete_sku_run(self.project, payload['shop_id']),
                           message='等待补采当前完整清单的 SKU；已完整商品将跳过。')
                if previous_entry:
                    job.update(entry_url=previous_entry['entry_url'], entry_revision=previous_entry['revision'])
                message = job['message']
            if mode == 'local_chrome' and payload['kind'] == 'shop':
                selected_entry = self._entry_value(payload['shop_id'], entry_url) if entry_url is not None else previous_entry
                if selected_entry:
                    job.update(entry_url=selected_entry['entry_url'], entry_revision=selected_entry['revision'])
                    self.state['entries'][payload['shop_id']] = selected_entry
            replaced = [(old, deepcopy(old)) for old in replaceable]
            for old, _ in replaced:
                old.update(status='cancelled', ended_at=stamp(self.clock()), superseded_by=job['id'],
                           message='用户重新开始本机 Chrome 采集，已取消尚未接手的右侧浏览器请求；此旧请求未执行。')
            self.state['jobs'].append(job)
            if batch_run is not None:
                batch_run['jobs'].append(job['id'])
            try:
                self._save()
            except OSError:
                self.state['jobs'].remove(job)
                if batch_run is not None:
                    batch_run['jobs'].remove(job['id'])
                for old, saved in replaced:
                    old.clear(); old.update(saved)
                if previous_entry is None:
                    self.state['entries'].pop(payload['shop_id'], None)
                else:
                    self.state['entries'][payload['shop_id']] = previous_entry
                raise
            self.wake.set()
            return 202, {'message': message, 'job': self._public_job(job), 'entry': self._public_entry(payload['shop_id'])}

    def host_claim(self, payload):
        if set(payload) != {'id', 'shop_id', 'verified_shop_name', 'verified_source_url', 'browser_mode'}:
            raise ValueError('宿主接手字段无效')
        shop = self._shop(payload['shop_id'])
        if payload['browser_mode'] != 'codex_iab' or browser_mode(self.project) != 'codex_iab':
            return 409, {'message': '当前不允许右侧浏览器接手。'}
        if payload['verified_shop_name'] != shop['shop_name']:
            raise ValueError('实际店名与登记店铺不一致')
        from .store import shop_identity_evidence
        from .competitor_registry import _target
        _target(payload['verified_shop_name'], payload['verified_source_url'])
        expected = shop_identity_evidence({'sourceUrl': shop['source_url']})
        actual = shop_identity_evidence({'sourceUrl': payload['verified_source_url']})
        if actual.get('shop_id') != payload['shop_id'] or any(actual.get(key) != expected.get(key) for key in ('identity_kind', 'stable_identifier')):
            raise ValueError('实际页面不属于当前店铺')
        with self.lock:
            from .shop_management import require_active_shop
            require_active_shop(self.project, payload['shop_id'])
            job = next((j for j in self.state['jobs'] if j['id'] == payload['id'] and j['shop_id'] == payload['shop_id']), None)
            if not job or job.get('browser_mode') != 'codex_iab':
                return 409, {'message': '未找到本店右侧浏览器请求。'}
            if job['status'] == 'host_claimed':
                return 200, {'message': '此请求已接手，复用原采集任务。', 'job': self._public_job(job)}
            if job['status'] != 'awaiting_host':
                return 409, {'message': '此请求不能重复接手，请先复核当前状态。', 'job': self._public_job(job)}
            job.update(status='host_claiming', message='正在建立宿主采集任务；尚未读网页。')
            self._save()
            try:
                result = capture_control.begin(self.project, shop_id=payload['shop_id'],
                                               source_url=payload['verified_source_url'], shop_name=payload['verified_shop_name'])
                if result.get('acquired') is not True:
                    job.update(status='awaiting_host', message='其他采集任务占用中，仍等待 Codex 接手。')
                    self._save()
                    return 409, {'message': job['message'], 'job': self._public_job(job)}
                job.update(status='host_claimed', capture_job_id=result['job_id'],
                           claimed_at=stamp(self.clock()), message='Codex 已接手，尚未读取网页。')
                self._save()
            except (OSError, ValueError, TypeError, KeyError):
                job.update(status='manual_review', host_status_unavailable=True,
                           message='接手未确认，请复核采集日志和锁；不能重复建立任务。')
                self._save()
                return 409, {'message': job['message'], 'job': self._public_job(job)}
            return 200, {'message': '接手已登记；通过原 capture_control 任务继续采集。', 'job': self._public_job(job)}

    def _manual_recovery_request(self, payload):
        if (not isinstance(payload, dict) or set(payload) != {'shop_id', 'id'}
                or not isinstance(payload['id'], str)
                or not re.fullmatch(r'collect_[0-9a-f]{32}', payload['id'])):
            raise ValueError('Invalid manual recovery fields')
        self._shop(payload['shop_id'])
        from .shop_management import require_active_shop
        require_active_shop(self.project, payload['shop_id'])
        job = next((row for row in self.state['jobs']
                    if row['id'] == payload['id'] and row.get('shop_id') == payload['shop_id']), None)
        if not job or job.get('kind') != 'shop' or job.get('browser_mode', 'local_chrome') != 'local_chrome':
            raise ValueError('Invalid manual recovery request scope')
        return job

    def _manual_recovery_result(self, job, status, code, message, **public):
        record = {'status': status, 'shop_id': job['shop_id'], 'job_id': job['id'],
                  'checked_at': stamp(self.clock()), 'reason_code': code, 'message': message,
                  'source_preserved': True, 'website_collection_performed': False, **public}
        # This is a recovery check receipt, not a rewrite of the failed capture.
        job['manual_recovery'] = record
        if status == 'released':
            job['capture_lock_released'] = True
        self._save()
        return 200, {'status': status, 'shop_id': job['shop_id'], 'id': job['id'],
                     'message': message, 'manual_recovery': deepcopy(record)}

    def _manual_recovery_current(self, job):
        from .collection_recovery import RecoveryBlocked
        latest = next((row for row in reversed(self.state['jobs']) if row.get('kind') == 'shop'
                       and row.get('trigger') != 'capture_exception_recovery'
                       and row.get('shop_id') == job['shop_id']
                       and row.get('browser_mode', 'local_chrome') == 'local_chrome'), None)
        if latest is None or latest['id'] != job['id']:
            raise RecoveryBlocked('recovery_request_stale', '本店已有后续任务，请刷新查看最新任务后再处理。')
        if job.get('status') not in FAILED_TERMINAL:
            raise RecoveryBlocked('recovery_not_failed', '此任务尚未结束或已有保存结果，请先刷新核对。')

    def recover_exception(self, payload):
        from . import collection_recovery as recovery
        from .project_maintenance import maintenance_lock, MaintenanceBusy
        from scripts.release_snapshot import release_lock
        with self.lock:
            job = self._manual_recovery_request(payload)
            try:
                self._manual_recovery_current(job)
                existing = next((row for row in self.state['jobs'] if row.get('trigger') == 'capture_exception_recovery'
                    and row.get('recovery_of') == job['id'] and row.get('shop_id') == job['shop_id']), None)
                if existing is not None:
                    local = next(row for row in self.state['jobs'] if row['id'] == existing.get('original_job_id')
                                 and row.get('shop_id') == job['shop_id'])
                    return self._queue_exception_review(job, local, None, existing.get('exception_review') or {})
                owner = recovery.current_owner(self.project)
                if owner and owner['shop_id'] != job['shop_id']:
                    try:
                        blocking = self._shop(owner['shop_id'])
                        public = {'blocking_shop_id': owner['shop_id'], 'blocking_shop_name': blocking['shop_name']}
                    except (ValueError, KeyError, TypeError):
                        public = {}
                    raise recovery.RecoveryBlocked('another_shop_owns_capture',
                        '另一个店铺持有采集占用，请到该店核对原任务；本店未操作它。', **public)
                if owner:
                    local, capture = recovery.capture_owner(self.project, owner, self.state['jobs'])
                    if local.get('status') in ('queued', 'running') or self.active == local['id']:
                        local['cancel_requested'] = True
                        atomic(self.directory / local['id'] / 'cancel.json',
                               {'requested_at': stamp(self.clock()), 'reason': 'manual_exception_recovery'})
                        return self._manual_recovery_result(job, 'pending', 'capture_stop_requested',
                            '已请求原任务在安全边界停止；确认退出后可再次核对占用。', owner_job_id=local['id'])
                with maintenance_lock(self.project, blocking=False):
                    current = recovery.current_owner(self.project)
                    if current != owner:
                        raise recovery.RecoveryBlocked('capture_owner_changed', '核对期间占用状态变化，请刷新后再处理。')
                    if owner is None:
                        if self.active is not None or any(self._active(row) for row in self.state['jobs']):
                            raise recovery.RecoveryBlocked('collection_task_active', '仍有采集任务未结束，请先查看进度或停止原任务。')
                        return self._manual_recovery_result(job, 'released', 'capture_already_released',
                            '已确认当前没有采集占用；原记录保留，可点击“开始采集”。')
                    if self._recovery_slot_busy(local, capture['job_id']):
                        raise recovery.RecoveryBlocked('collection_task_active', '仍有任务正在处理或占用尚未核对，请先查看进度；未解除原占用。')
                    session, digest = recovery.stopped_session(self.project, capture)
                    if session.get('phase') == 'complete' or (session.get('snapshot') or {}).get('status') == 'complete':
                        try:
                            recovery.publication_reference(self.project, local, capture, session)
                        except recovery.RecoveryBlocked as error:
                            if error.code != 'release_workspace_unconfirmed':
                                raise
                            reference = recovery.image_review_scope(self.project, local, capture)
                            return self._queue_exception_review(job, local, capture, reference)
                        return self._manual_recovery_result(job, 'blocked', 'publication_requires_recovery',
                            '商品已完整封存，原保存工作区已对应；点击“继续保存已采集数据”核验并恢复入库，无需重新采集。',
                            owner_job_id=local['id'], resume_save={'available': True,
                                'shop_id': job['shop_id'], 'job_id': job['id']})
                    with release_lock(self.project):
                        recovery.abandon_failed(self.project, local, capture, session, digest)
                    return self._manual_recovery_result(job, 'released', 'capture_abandoned_safely',
                        '已确认原采集助手退出并解除异常占用；已读记录保留，可点击“开始采集”。',
                        owner_job_id=local['id'])
            except recovery.RecoveryBlocked as error:
                return self._manual_recovery_result(job, 'blocked', error.code, error.message, **error.public)
            except MaintenanceBusy:
                return self._manual_recovery_result(job, 'blocked', 'maintenance_busy',
                    '采集保存或维护仍在进行，未解除占用；请稍后刷新核对。')
            except OSError:
                return self._manual_recovery_result(job, 'blocked', 'recovery_evidence_unavailable',
                    '本机恢复状态暂不可用，未确认解除占用；原资料保留，请刷新核对。')
            except (ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
                return self._manual_recovery_result(job, 'blocked', 'recovery_evidence_unconfirmed',
                    '原采集证据或占用尚未核对通过，已保留资料；请刷新核对后再处理。')

    def resume_save(self, payload):
        from . import collection_recovery as recovery
        from .project_maintenance import maintenance_lock, MaintenanceBusy
        from scripts.release_snapshot import release_lock
        with self.lock:
            job = self._manual_recovery_request(payload)
            # The same explicit save click returns its one existing attempt,
            # including an unknown/failed result; never automatically resubmit.
            existing = next((row for row in self.state['jobs']
                if row.get('trigger') == 'publication_recovery' and row.get('recovery_of') == job['id']), None)
            if existing:
                if existing.get('shop_id') != job['shop_id']:
                    raise ValueError('Publication recovery scope conflict')
                pending = existing.get('status') in ('queued', 'running', 'validating')
                finished = (existing.get('status') == 'complete' and confirmed_shop_release(existing, existing)
                            and existing.get('dashboard_built') is True and existing.get('capture_lock_released') is True)
                status = 'pending' if pending else 'released' if finished else 'blocked'
                code = 'publication_recovery_pending' if pending else 'publication_recovery_finished' if finished else 'publication_recovery_unconfirmed'
                message = ('原保存恢复请求正在处理，请查看其进度；未重复提交。' if pending else
                           '原封存商品已保存，数据舱已更新；原失败记录保留。' if finished else
                           existing.get('message') or '原保存恢复尚未确认完成，请查看其原因；未重复提交。')
                _, result = self._manual_recovery_result(job, status, code, message, recovery_job_id=existing['id'])
                result['job'] = self._public_job(existing)
                return 202 if pending else 200, result
            try:
                self._manual_recovery_current(job)
                with maintenance_lock(self.project, blocking=False), release_lock(self.project):
                    owner = recovery.current_owner(self.project)
                    if owner is None or owner['shop_id'] != job['shop_id']:
                        raise recovery.RecoveryBlocked('capture_owner_changed', '原保存占用已变化，请先刷新核对；未继续保存。')
                    local, capture = recovery.capture_owner(self.project, owner, self.state['jobs'])
                    if self._recovery_slot_busy(local, capture['job_id']):
                        raise recovery.RecoveryBlocked('collection_task_active', '仍有任务正在处理或占用尚未核对，请先查看进度；未继续保存。')
                    session, _ = recovery.stopped_session(self.project, capture)
                    reference = recovery.publication_reference(self.project, local, capture, session)
                    new = {'id': 'collect_' + uuid.uuid4().hex, 'kind': 'shop',
                           'shop_id': job['shop_id'], 'shop_name': local['shop_name'],
                           'browser_mode': 'local_chrome', 'trigger': 'publication_recovery', 'status': 'queued',
                           'created_at': stamp(self.clock()), 'capture_job_id': capture['job_id'],
                           'original_job_id': local['id'], 'recovery_of': job['id'], 'release_recovery': reference,
                           'message': '等待继续保存原封存商品；不会重新采集或读取 SKU。'}
                    recovery_directory = self.directory / new['id']
                    capture_control._no_redirect(self.project, recovery_directory)
                    recovery_directory.mkdir()
                    atomic(recovery_directory / 'request.json', {
                        'kind': 'shop', 'publication_only': True, 'shop_id': job['shop_id'],
                        'original_request_id': local['id'], 'recovery_of': job['id'],
                        'capture': {'job_id': capture['job_id'], 'attempt_id': capture['attempt_id']},
                        'snapshot_sha256': reference['snapshot_sha256'],
                        'prepared_sha256': reference['prepared_sha256']})
                    self.state['jobs'].append(new)
                    try:
                        _, result = self._manual_recovery_result(job, 'pending', 'publication_recovery_queued',
                            '已提交继续保存请求，正在处理原封存商品；请查看进度。', recovery_job_id=new['id'])
                    except Exception:
                        self.state['jobs'].remove(new)
                        raise
                    result['job'] = self._public_job(new)
                    self.wake.set()
                    return 202, result
            except recovery.RecoveryBlocked as error:
                return self._manual_recovery_result(job, 'blocked', error.code, error.message, **error.public)
            except MaintenanceBusy:
                return self._manual_recovery_result(job, 'blocked', 'maintenance_busy',
                    '保存或维护仍在进行，未提交继续保存；请稍后刷新核对。')
            except OSError:
                return self._manual_recovery_result(job, 'blocked', 'recovery_evidence_unavailable',
                    '本机原保存状态暂不可用，未提交继续保存；请刷新核对。')
            except (ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
                return self._manual_recovery_result(job, 'blocked', 'recovery_evidence_unconfirmed',
                    '原保存证据尚未通过核对，未继续保存；原数据和封存保留。')

    def cancel(self, payload):
        if set(payload) != {'shop_id', 'id'}:
            raise ValueError('取消字段无效')
        self._shop(payload['shop_id'])
        with self.lock:
            job = next((j for j in self.state['jobs'] if j['id'] == payload['id'] and j['shop_id'] == payload['shop_id']), None)
            if not job or job['status'] in TERMINAL:
                return 409, {'message': '任务已结束或不存在。'}
            if (job.get('browser_mode') == 'codex_iab' and job.get('trigger') != 'coverage_review_recovery'
                    and job['status'] != 'awaiting_host'):
                return 409, {'message': 'Codex 已接手，请在当前对话停止并封存本轮；网页未发送自动停止指令。'}
            if job['status'] in ('queued', 'awaiting_host'):
                job.update(status='cancelled', ended_at=stamp(self.clock()), message='排队任务已取消，未读网页。')
            else:
                job['cancel_requested'] = True
                atomic(self.directory / job['id'] / 'cancel.json', {'requested_at': stamp(self.clock())})
                job['message'] = '将在当前批次或发布安全边界停止；已经完成的入库保留。'
            self._save()
            return 200, {'message': job['message']}

    def tick(self, *, background=False):
        with self.lock:
            point = self.clock()
            if browser_mode(self.project) == 'codex_iab' and not any(
                    j['status'] == 'queued' and j.get('trigger') in ('coverage_review_recovery', 'publication_recovery', 'capture_exception_recovery') for j in self.state['jobs']):
                # Host browser tools belong to a Codex turn; a local timer cannot drive them.
                return
            if self.batch is not None:
                self.batch.tick(point)
            for shop_id, schedule in list(self.state['schedules'].items()):
                if browser_mode(self.project) == 'codex_iab':
                    continue
                from .shop_management import require_active_shop, ShopDeleted
                try:
                    require_active_shop(self.project, shop_id)
                except ShopDeleted:
                    continue
                if self._schedule_suspended(shop_id, schedule):
                    continue
                due = schedule.get('next_at')
                if not schedule.get('enabled') or schedule.get('blocked_by') or not due or datetime.fromisoformat(due) > point:
                    continue
                lateness = (point - datetime.fromisoformat(due)).total_seconds()
                if lateness <= 600:
                    self.start({'shop_id': shop_id, 'kind': 'shop'}, 'scheduled')
                else:
                    self.state['jobs'].append({'id': 'collect_' + uuid.uuid4().hex, 'shop_id': shop_id, 'kind': 'shop', 'status': 'missed', 'trigger': 'scheduled', 'created_at': due, 'ended_at': stamp(point), 'message': '服务未及时执行，已记录错过；可手动重新采集。'})
                schedule['last_due_at'] = due
                schedule['next_at'] = next_due(schedule, point)
                if schedule['mode'] == 'once':
                    schedule['enabled'] = False
                self._save()
            if self.active:
                owner = next((row for row in self.state['jobs'] if row['id'] == self.active), None)
                if owner is not None:
                    self._queued_wait([row for row in self.state['jobs'] if row['status'] == 'queued'],
                        {'status': 'held', 'owner_shop_id': owner.get('shop_id'), 'owner_job_id': owner['id'],
                         'owner_shop_name': owner.get('shop_name') or '上家店铺'}, running=True)
                return
            self.onboarding.advance()
            queued = [j for j in self.state['jobs'] if j['status'] == 'queued' and
                      (j.get('browser_mode') != 'codex_iab' or j.get('trigger') in ('coverage_review_recovery', 'publication_recovery', 'capture_exception_recovery'))]
            if not queued:
                return
            ownership = self._capture_lock_status()
            job = None
            recovery_triggers = ('coverage_review_recovery', 'publication_recovery', 'capture_exception_recovery')
            for candidate in queued:
                is_recovery = candidate.get('trigger') in recovery_triggers
                if ((is_recovery and self._queued_recovery_ready(candidate, ownership))
                        or (not is_recovery and ownership.get('status') == 'free')):
                    job = candidate
                    break
            if ownership.get('status') != 'free':
                self._queued_wait([row for row in queued if row is not job], ownership)
            if not job:
                return
            self.active = job['id']
            job.pop('queue_wait', None)
            job.update(status='running', started_at=stamp(point), message=(
                '正在复核并继续本轮封存保存。' if job.get('trigger') in ('coverage_review_recovery', 'publication_recovery')
                else '正在核对原完整封存和入库状态；尚未解除异常占用。' if job.get('trigger') == 'capture_exception_recovery'
                else '正在连接你已打开的 Chrome；出现连接提示时请点允许。'))
            self._save()
        if background:
            threading.Thread(target=self._run_job, args=(job,), daemon=True, name='pdd-collection-worker').start()
        else:
            self._run_job(job)

    def _run_job(self, job):
        if job.get('browser_mode') == 'codex_iab' and job.get('trigger') != 'coverage_review_recovery':
            raise ValueError('IAB requests must never enter the external browser worker')
        started = time.perf_counter()
        try:
            from .shop_management import require_active_shop, require_active_target
            if job.get('shop_id'):
                require_active_shop(self.project, job['shop_id'])
            elif job.get('onboarding_id'):
                parent = next(row for row in self.onboarding.rows if row['id'] == job['onboarding_id'])
                require_active_target(self.project, parent['target_id'])
            result = self.runner(deepcopy(job))
            if result.get('status') not in TERMINAL:
                raise ValueError('Worker did not return terminal status')
            result = scoped_worker_result(job, result)
            result = _worker_result_metadata(self.project, job, result)
        except Exception as error:
            result = {'status': 'failed', 'reason': 'collection_worker_exception',
                      'error_type': type(error).__name__,
                      'message': '采集执行失败；原数据和本轮证据已保留。查看本机采集记录后重试。'}
        result = {**result, 'execution_mode': 'fixed_program', 'ai_requests': 0,
                  'elapsed_seconds': round(max(0.0, time.perf_counter() - started), 3)}
        if job.get('kind') == 'shop':
            metadata = public_collection_job_metadata(self.project, {**job, **result})
            if metadata.get('progress'):
                result['progress'] = metadata['progress']
            elif 'progress' in result:
                result.pop('progress')
        with self.lock:
            job.update(result, ended_at=stamp(self.clock()))
            if job.get('trigger') == 'capture_exception_recovery':
                from .collection_recovery import confirmed_image_review
                try:
                    released = (result.get('capture_lock_released') is True and
                                confirmed_image_review(self.project, job.get('exception_review') or {}))
                except Exception:
                    released = False
                message = ('异常占用已解除；完整封存与原失败记录保留，商品尚未入库。' if released else
                           '原异常处理未确认完成，封存和占用保留；请刷新核对。')
                for target_id in {job.get('recovery_of'), job.get('original_job_id')}:
                    target = next((row for row in self.state['jobs'] if row['id'] == target_id and row.get('shop_id') == job['shop_id']), None)
                    if target is not None:
                        target['manual_recovery'] = {'status': 'released' if released else 'blocked',
                            'shop_id': target['shop_id'], 'job_id': target['id'], 'checked_at': stamp(self.clock()),
                            'reason_code': 'unpublished_image_review_deferred' if released else 'capture_exception_review_unconfirmed',
                            'message': message, 'source_preserved': True, 'website_collection_performed': False,
                            'recovery_job_id': job['id']}
                        if released:
                            target['capture_lock_released'] = True
            if job.get('trigger') == 'publication_recovery':
                original = next((row for row in self.state['jobs'] if row['id'] == job.get('recovery_of')
                                 and row.get('shop_id') == job['shop_id']), None)
                finished = (result.get('status') == 'complete' and confirmed_shop_release(job, result)
                            and result.get('dashboard_built') is True and result.get('capture_lock_released') is True)
                message = ('原封存商品已保存，数据舱已更新；原失败记录保留。' if finished
                           else result.get('message') or '原保存恢复未确认完成，请查看原因；封存和原记录保留。')
                for target in (job, original):
                    if target is None:
                        continue
                    target['manual_recovery'] = {'status': 'released' if finished else 'blocked',
                        'shop_id': job['shop_id'], 'job_id': target['id'], 'checked_at': stamp(self.clock()),
                        'reason_code': 'publication_recovery_finished' if finished else
                            (normalize_capture_failure_reason(result.get('reason')) or {}).get('code', 'publication_recovery_unconfirmed'),
                        'message': message, 'source_preserved': True, 'website_collection_performed': False,
                        'recovery_job_id': job['id']}
                    if finished:
                        target['capture_lock_released'] = True
                if original is not None and finished:
                    original['recovery_resolved_by'] = job['id']
            entry = self.state['entries'].get(job.get('shop_id'))
            receipt = result.get('receipt') or {}
            if (confirmed_shop_release(job, result) and result.get('entry_verified') is True
                    and entry and entry.get('revision') == job.get('entry_revision')
                    and entry.get('entry_url') == job.get('entry_url')):
                entry.update(verification='verified', verified_at=stamp(self.clock()), verified_job_id=job['id'])
            schedule = self.state['schedules'].get(job['shop_id'])
            if schedule and job['kind'] == 'shop':
                # Card data may be published even after a global browser stop in
                # image repair. That publication must never resume timed retries.
                image_stop = (result.get('image_repair_stopped') is True
                    or result.get('sku_followup_available') is False
                    or (result.get('image_repair') or {}).get('stop_status') in
                       ('needs_login', 'needs_url', 'needs_browser', 'cancelled', 'manual_review', 'interrupted', 'failed'))
                schedule['blocked_by'] = job['id'] if image_stop or result['status'] in ('needs_login', 'needs_url', 'needs_browser', 'manual_review', 'interrupted', 'failed') else None
            self.active = None
            self._save()
            if self.batch is not None and self.batch.settle():
                self._save()
            self.onboarding.advance()
            # A queued request may have used its wake while this worker was busy.
            # Hand the released slot to the next request without a polling delay.
            self.wake.set()

    def _execute(self, job):
        if job.get('browser_mode') == 'codex_iab' and job.get('trigger') != 'coverage_review_recovery':
            raise ValueError('IAB requests must never enter the external browser worker')
        directory = self.directory / job['id']
        directory.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.pop('DEEPSEEK_API_KEY', None)
        env['PYTHONUTF8'] = '1'
        with (directory / 'worker.log').open('ab') as log:
            module = ('pdd_monitor.collection_review' if job.get('trigger') == 'coverage_review_recovery'
                      else 'pdd_monitor.collection_recovery' if job.get('trigger') in ('publication_recovery', 'capture_exception_recovery')
                      else 'pdd_monitor.collection_worker')
            process = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m', module, '--project', str(self.project), '--job', job['id']], cwd=self.project, env=env, stdout=log, stderr=log, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        receipt = directory / 'result.json'
        if not receipt.is_file():
            return {'status': 'failed', 'message': '本机采集进程未返回收据，请检查 worker.log。'}
        result = json.loads(receipt.read_text(encoding='utf-8'))
        result = scoped_worker_result(job, result)
        if job['kind'] == 'probe' and job.get('verify_storefront') is True and result.get('status') == 'complete':
            try:
                from .shop_onboarding import read_evidence
                if process.returncode:
                    raise ValueError('Storefront worker did not finish successfully')
                saved, digest = read_evidence(self.project, receipt.parent / 'browser_result.json')
                page, page_digest = read_evidence(self.project, receipt.parent / 'public_page.json')
                if (saved.get('status') != 'complete' or not isinstance(saved.get('intakeEvidence'), dict)
                        or saved['intakeEvidence'] != result.get('intakeEvidence')
                        or page.get('url') != saved['intakeEvidence'].get('sourceUrl')):
                    raise ValueError('Storefront worker evidence missing')
                result.update(verification_worker_completed=True, verification_result_sha256=digest,
                              verification_page_sha256=page_digest)
            except (OSError, ValueError, TypeError, KeyError):
                return {'status': 'manual_review', 'reason': 'verification_receipt_unconfirmed',
                        'message': '店铺核验进程或证据未确认完成，未发起采集。'}
        if 'elapsed_seconds' in result:
            result['worker_elapsed_seconds'] = result['elapsed_seconds']
        if job.get('trigger') == 'capture_exception_recovery':
            from .collection_recovery import confirmed_image_review
            try:
                verified = (process.returncode == 0 and result.get('status') == 'manual_review'
                    and result.get('reason') == 'unpublished_image_review_deferred'
                    and result.get('capture_job_id') == job.get('capture_job_id')
                    and result.get('exception_review') == job.get('exception_review')
                    and result.get('capture_lock_released') is True
                    and result.get('website_collection_performed') is False
                    and not result.get('receipt') and not result.get('dashboard_built')
                    and confirmed_image_review(self.project, job.get('exception_review') or {}))
            except Exception:
                verified = False
            # This child's sole role is ending a verified unpublished review.
            # A forged completion/receipt can never enter publication validation.
            return result if verified else {'status': 'manual_review',
                'reason': 'capture_exception_review_unconfirmed', 'capture_lock_released': False,
                'website_collection_performed': False,
                'message': '异常处理尚未核对完成；原封存和占用保留，商品未入库。'}
        release_claimed = job['kind'] == 'shop' and (result['status'] == 'complete'
            or (result['status'] == 'partial' and bool(result.get('receipt'))))
        if release_claimed:
            try:
                if process.returncode:
                    raise ValueError('Collection worker did not finish successfully')
                verify_shop_release(self.project, job, result)
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                return {**result, 'status': 'manual_review', 'reason': 'release_receipt_unconfirmed',
                        'dashboard_built': False,
                        'message': '执行结束但未确认本店成功入库收据；保留现有面板和本轮证据待复核。'}
            result['image_summary'] = released_image_summary(result['receipt'], result.get('image_summary'))
            if result['image_summary']['missing']:
                result.update(status='partial', reason='images_missing',
                    message=f"采集未完成：仍有{result['image_summary']['missing']}张商品主图待补；已读取商品数据和历史保留。")
        if confirmed_shop_release(job, result) and self.publisher:
            publish_started = time.perf_counter()
            try:
                images = result.get('image_summary') or {}
                image_progress = ({'image_total': images['total'],
                                   'image_saved': images['saved'], 'image_missing': images['missing']}
                                  if all(key in images for key in ('total', 'saved', 'missing')) else {})
                atomic(directory / 'progress.json', {'stage': 'dashboard_build', 'phase': '正在更新数据舱',
                       'cards': (result.get('progress') or {}).get('cards',
                                 (result.get('receipt') or {}).get('new_run', {}).get('cards', 0)),
                       'at': stamp(self.clock()), **image_progress})
                publication = self.publisher(self.project)
                if isinstance(publication, dict) and isinstance(publication.get('timings'), dict):
                    allowed = ('snapshot_seconds', 'decision_seconds', 'snapshot_publish_seconds',
                               'history_preflight_seconds', 'canonical_build_seconds', 'history_export_seconds',
                               'trend_status_publish_seconds', 'total_seconds')
                    timings = {key: round(publication['timings'][key], 3) for key in allowed
                               if type(publication['timings'].get(key)) in (int, float)
                               and math.isfinite(publication['timings'][key]) and publication['timings'][key] >= 0}
                    if timings:
                        result['dashboard_stages_seconds'] = timings
                result['dashboard_built'] = True
                if job.get('trigger') in ('coverage_review_recovery', 'publication_recovery'):
                    result['message'] = '本轮已完成：商品与主图已保存，数据舱页面已更新；历史记录保留。'
                    result['progress'] = {'stage': 'complete', 'phase': '本轮已完成',
                        'cards': result['receipt'].get('new_run', {}).get('cards', 0), **image_progress}
                    atomic(directory / 'progress.json', {**result['progress'], 'at': stamp(self.clock())})
            except Exception as error:
                result.update(dashboard_built=False, reason='dashboard_build_failed', dashboard_error_type=type(error).__name__, message='商品和主图已保存，页面更新失败；无需重新采集。')
                if job.get('trigger') in ('coverage_review_recovery', 'publication_recovery'):
                    result['message'] = '商品与主图已保存，页面更新尚未完成；可继续本轮页面更新，原封存与保存记录保留。'
            finally:
                result['dashboard_elapsed_seconds'] = round(max(0.0, time.perf_counter() - publish_started), 3)
        return result

    def _loop(self):
        while True:
            try:
                self.tick(background=True)
            except Exception:
                # No automatic retry of a failed active browser attempt.
                pass
            self.wake.wait(15)
            self.wake.clear()


def main(argv=None):
    """Host-side commands use the running service as the single request writer."""
    import argparse
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError
    parser = argparse.ArgumentParser(description='通过本机服务查看或接手右侧浏览器采集请求；不直接操作浏览器')
    parser.add_argument('--port', type=int, default=8878)
    sub = parser.add_subparsers(dest='command', required=True)
    show = sub.add_parser('show')
    show.add_argument('--shop-id', required=True)
    claim = sub.add_parser('host-claim')
    claim.add_argument('--id', required=True)
    claim.add_argument('--shop-id', required=True)
    claim.add_argument('--verified-shop-name', required=True)
    claim.add_argument('--verified-source-url', required=True)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error('port must be between 1 and 65535')
    origin = f'http://127.0.0.1:{args.port}'
    if args.command == 'show':
        request = Request(origin + '/__pdd_collection_status?' + urlencode({'shop_id': args.shop_id}))
    else:
        payload = {'id': args.id, 'shop_id': args.shop_id, 'browser_mode': 'codex_iab',
                   'verified_shop_name': args.verified_shop_name, 'verified_source_url': args.verified_source_url}
        request = Request(origin + '/__pdd_collection_host_claim',
                          data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers={'Content-Type': 'application/json', 'Origin': origin, 'Referer': origin + '/'}, method='POST')
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except HTTPError as error:
        try:
            result = json.load(error)
        except (ValueError, OSError):
            result = {'message': '本机服务未返回有效收据。'}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2
    except (URLError, OSError, ValueError):
        print(json.dumps({'message': '本机服务不可用，未确认接手；请查看现有请求后重试。'}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
