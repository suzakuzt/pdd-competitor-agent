"""Explicit publication of a stopped partial capture; never collects a website.

The original failed capture and sealed source remain immutable. A distinct
journal lease authorizes only the exact already observed cards. Daily release
continues to use its existing partial importer and independent run audit.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import secrets
import stat

from . import capture_control as control
from . import collection_log as journal
from .competitor_registry import write_new_json
from .store import _connect_readonly, shop_identity_evidence

COLLECTION_ID = re.compile(r'collect_[0-9a-f]{32}')
TERMINAL = frozenset(('failed', 'manual_review', 'partial', 'interrupted', 'cancelled', 'needs_login'))
CLAIM_KEYS = frozenset(('schema_version', 'kind', 'job_id', 'original_attempt_id',
                       'publication_attempt_id', 'shop_id', 'snapshot_sha256',
                       'local_collection_job_id', 'captured_card_count', 'confirmation'))


def _small(project, path, *, limit=65536):
    control._no_redirect(project, path)
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError('Partial publication requires a bounded ordinary receipt')
    raw = path.read_bytes()
    if len(raw) > limit:
        raise ValueError('Partial publication receipt exceeds limit')
    value = control._read(path)
    if path.read_bytes() != raw:
        raise ValueError('Partial publication receipt changed while reading')
    return value, raw


def _request(project, job, collection_job_id, *, check_index=False):
    if not isinstance(collection_job_id, str) or not COLLECTION_ID.fullmatch(collection_job_id):
        raise ValueError('An exact original local collection ID is required')
    request, raw = _small(project, project / 'state/local_collection' / collection_job_id / 'request.json',
                          limit=16 * 1024 * 1024)
    capture = request.get('capture') or {}
    options = (capture.get('session_options') or {}) if isinstance(capture, dict) else {}
    if (request.get('kind') != 'shop' or not isinstance(capture, dict)
            or capture.get('job_id') != job['job_id']
            or capture.get('session_directory') != job['session_directory']
            or not isinstance(options, dict) or options.get('attemptId') != job['attempt_id']
            or options.get('sourceUrl') != job['source_url']
            or any(key in capture and capture[key] != job[key] for key in ('shop_id', 'attempt_id'))
            or ('shop_id' in request and request['shop_id'] != job['shop_id'])):
        raise ValueError('Partial publication request belongs to another shop/capture')
    if check_index:
        path = project / 'state/local_collection/settings.json'
        control._no_redirect(project, path)
        settings = control._read(path)
        rows = settings.get('jobs')
        if not isinstance(rows, list):
            raise ValueError('Local collection index is unavailable')
        matches = [row for row in rows if isinstance(row, dict) and row.get('id') == collection_job_id]
        if len(matches) != 1:
            raise ValueError('Partial publication requires one exact registered local job')
        row = matches[0]
        result = row.get('result') or {}
        if not isinstance(result, dict):
            raise ValueError('Original collection result metadata is invalid')
        release_flags = [value for value in (row.get('capture_lock_released'), result.get('capture_lock_released'))
                         if value is not None]
        if (row.get('kind') != 'shop' or row.get('shop_id') != job['shop_id']
                or row.get('status') not in TERMINAL or row.get('host_attempt_open') is True
                or (row.get('capture_job_id') or result.get('capture_job_id')) != job['job_id']
                or any(value is not None and value != job['job_id']
                       for value in (row.get('capture_job_id'), result.get('capture_job_id')))
                or not release_flags or any(value is not True for value in release_flags)):
            raise ValueError('Original collection is not this stopped released capture')
    return request, raw


def _request_sha(project, collection_job_id):
    """Status hashes the bounded original request, without parsing its policy list."""
    if not isinstance(collection_job_id, str) or not COLLECTION_ID.fullmatch(collection_job_id):
        raise ValueError('Invalid original local collection ID')
    path = project / 'state/local_collection' / collection_job_id / 'request.json'
    control._no_redirect(project, path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > 16 * 1024 * 1024:
        raise ValueError('Original request is not a bounded ordinary file')
    digest, count = hashlib.sha256(), 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(65536), b''):
            count += len(block)
            if count > 16 * 1024 * 1024:
                raise ValueError('Original request grew beyond limit')
            digest.update(block)
    after = path.stat()
    control._no_redirect(project, path)
    if (count != before.st_size or any(getattr(before, key) != getattr(after, key)
            for key in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns'))):
        raise ValueError('Original request changed while hashing')
    return digest.hexdigest()


def _sealed(project, job, expected_sha):
    session_path = Path(job['session_directory']) / 'session.json'
    session, session_raw = _small(project, session_path)
    sealed = session.get('snapshot') or {}
    if (session.get('attemptId') != job['attempt_id'] or session.get('phase') != 'partial'
            or session.get('operation') is not None or session.get('importReady') is not True
            or sealed.get('status') != 'partial'
            or sealed.get('file') not in ('snapshot.json', 'snapshot.recovered.json')
            or sealed.get('sha256') != expected_sha):
        raise ValueError('Explicit partial publication requires its stopped sealed partial session')
    path = Path(job['session_directory']) / sealed['file']
    control._no_redirect(project, path)
    snapshot = control._read(path)
    if (hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha
            or snapshot.get('status') != 'partial' or snapshot.get('endBoundaryObserved') is not False
            or shop_identity_evidence(snapshot)['shop_id'] != job['shop_id']
            or (snapshot.get('collectionEvidence') or {}).get('attemptId') != job['attempt_id']):
        raise ValueError('Partial snapshot SHA/status/shop/attempt differs')
    count = len(snapshot.get('rows') or [])
    stop = (snapshot.get('collectionEvidence') or {}).get('stopReason')
    if (not 0 < count <= 10000 or not isinstance(stop, str)
            or not re.fullmatch(r'[a-z][a-z0-9_]{0,127}', stop)):
        raise ValueError('Partial capture needs its actual bounded stop reason and card count')
    with closing(journal._connect(project / 'state/collection_attempts')) as connection:
        original, _ = journal._partial_original(connection, job['attempt_id'], job['shop_id'])
        if not (journal._parse(original['started_at']) <= journal._parse(snapshot['observedFrom'])
                <= journal._parse(snapshot['observedTo']) <= journal._parse(original['finished_at']) <= journal._now()):
            raise ValueError('Partial source is outside its original observation window')
    gate = control.check(project, path, job['shop_id'], _use_review=False)
    if (gate.get('valid') is not True or gate.get('status') != 'passed'
            or gate.get('verified_status') != 'partial' or gate.get('errors')
            or gate.get('snapshot_sha256') != expected_sha or gate.get('captured_card_count') != count):
        raise ValueError('Independent partial capture verification failed')
    control._same_source(path, expected_sha, session_raw)
    control._same_gate_sources(project, path, gate)
    return path, session_raw, count, stop, gate


def read_authority(project, job):
    """Read small exact receipts and journal only; never replays card batches."""
    project = Path(project).resolve()
    path = control._job_dir(project, job['job_id']) / 'partial_publication.json'
    if not path.exists():
        return None
    if (control._job_dir(project, job['job_id']) / 'publication_recovery.json').exists():
        raise ValueError('Partial publication cannot borrow complete recovery authority')
    claim, _ = _small(project, path)
    if (set(claim) != CLAIM_KEYS or type(claim.get('schema_version')) is not int
            or claim['schema_version'] != 1 or claim.get('kind') != 'explicit_partial_publication_authority'
            or claim.get('job_id') != job['job_id'] or claim.get('shop_id') != job['shop_id']
            or claim.get('original_attempt_id') != job['attempt_id']
            or not isinstance(claim.get('publication_attempt_id'), str)
            or not re.fullmatch(r'attempt_[0-9a-f]{32}', claim['publication_attempt_id'])):
        raise ValueError('Partial publication claim does not bind the original capture')
    checked = journal._partial_publication_binding(job['attempt_id'], job['shop_id'],
                        claim['snapshot_sha256'], claim['confirmation'])
    authorization = checked['authorization']
    if (authorization['job_id'] != job['job_id']
            or authorization['local_collection_job_id'] != claim['local_collection_job_id']
            or type(claim['captured_card_count']) is not int
            or authorization['captured_card_count'] != claim['captured_card_count']):
        raise ValueError('Partial authorization scope/count differs from its claim')
    request_sha = _request_sha(project, claim['local_collection_job_id'])
    session, session_raw = _small(project, Path(job['session_directory']) / 'session.json')
    sealed = session.get('snapshot') or {}
    if (request_sha != authorization['request_sha256']
            or hashlib.sha256(session_raw).hexdigest() != authorization['session_sha256']
            or session.get('attemptId') != job['attempt_id'] or session.get('operation') is not None
            or session.get('phase') != 'partial' or session.get('importReady') is not True
            or sealed.get('status') != 'partial' or sealed.get('sha256') != claim['snapshot_sha256']):
        raise ValueError('Original partial session/request changed after authorization')
    with closing(journal._connect(project / 'state/collection_attempts')) as connection:
        original, digest = journal._partial_original(connection, job['attempt_id'], job['shop_id'])
        row = connection.execute('SELECT * FROM attempts WHERE attempt_id=?', (claim['publication_attempt_id'],)).fetchone()
        lock = connection.execute('SELECT * FROM active_lock WHERE attempt_id=?', (claim['publication_attempt_id'],)).fetchone()
        resumed = journal._public(row, lock) if row else None
        evidence = (resumed or {}).get('evidence') or {}
        if (not resumed or resumed['trigger_kind'] != 'manual_partial_publication'
                or resumed['slot_key'] != 'partial-publication/' + job['attempt_id']
                or any(evidence.get(k) != v for k, v in checked.items())
                or evidence.get('original_attempt_sha256') != digest
                or resumed['status'] not in ('running', 'partial', 'failed')
                or (resumed['status'] == 'partial' and (not resumed.get('run_id')
                    or resumed.get('snapshot_sha256') != claim['snapshot_sha256']
                    or evidence.get('status') != 'partial' or evidence.get('end_boundary_observed') != 0))):
            raise ValueError('Partial publication journal/source authority differs')
    return claim, resumed


def _owner(project, job, authority):
    claim, resumed = authority
    owner, _ = _small(project, control._job_dir(project, job['job_id']) / 'partial_publication_owner.private.json')
    if (set(owner) != {'attempt_id', 'owner_token'} or owner.get('attempt_id') != claim['publication_attempt_id']
            or not isinstance(owner.get('owner_token'), str) or not owner['owner_token']):
        raise ValueError('Partial publication owner receipt differs')
    if resumed['status'] == 'partial':
        return owner['owner_token']
    with closing(journal._connect(project / 'state/collection_attempts')) as connection:
        lock = connection.execute('SELECT * FROM active_lock WHERE attempt_id=?', (claim['publication_attempt_id'],)).fetchone()
        if resumed['status'] != 'running' or not lock or not secrets.compare_digest(lock['owner_token'], owner['owner_token']):
            raise ValueError('Partial publication requires its current exclusive owner')
    return owner['owner_token']


def begin(project, capture_id, *, collection_job_id, snapshot_sha256, review_note, confirm=False):
    """Create one user-confirmed publication-only lease for this exact partial."""
    from .project_maintenance import maintenance_lock
    from .shop_management import require_active_shop
    from scripts.release_snapshot import release_lock
    project = Path(project).resolve()
    if confirm is not True:
        raise ValueError('Explicit user authorization of partial publication is required')
    note = control._review_reason(review_note)
    if len(note) > 512:
        raise ValueError('Partial publication review note exceeds limit')
    with maintenance_lock(project), release_lock(project):
        job = control._job(project, capture_id)
        require_active_shop(project, job['shop_id'])
        _, request_raw = _request(project, job, collection_job_id, check_index=True)
        path, session_raw, count, stop, gate = _sealed(project, job, snapshot_sha256)
        existing = read_authority(project, job)
        if existing:
            claim, resumed = existing
            if (claim['local_collection_job_id'] != collection_job_id or claim['snapshot_sha256'] != snapshot_sha256
                    or claim['confirmation']['review_note'] != note or resumed['status'] not in ('running', 'partial')):
                raise ValueError('Repeated partial publication differs or requires explicit recovery')
            _owner(project, job, existing)
            return status(project, capture_id)
        if (control._job_dir(project, capture_id) / 'publication_recovery.json').exists():
            raise ValueError('Complete recovery authority cannot publish a partial')
        with closing(_connect_readonly(project / 'data')) as connection:
            if connection.execute('SELECT run_id FROM runs WHERE snapshot_sha256=?', (snapshot_sha256,)).fetchone():
                raise ValueError('Partial run already exists without this publication authority')
        if (project / 'sources' / ('release_' + snapshot_sha256[:24])).exists():
            raise ValueError('Recover the existing release source instead of adopting it')
        authorization = {'schema_version': 1, 'kind': 'explicit_partial_publication_confirmation',
            'job_id': capture_id, 'attempt_id': job['attempt_id'], 'shop_id': job['shop_id'],
            'snapshot_sha256': snapshot_sha256, 'local_collection_job_id': collection_job_id,
            'captured_card_count': count, 'stop_reason': stop, 'review_note': note,
            'reviewed_at': datetime.now(timezone.utc).isoformat(),
            'session_sha256': hashlib.sha256(session_raw).hexdigest(),
            'request_sha256': hashlib.sha256(request_raw).hexdigest(), 'confirmed_by_user': True}
        control._same_source(path, snapshot_sha256, session_raw)
        control._same_gate_sources(project, path, gate)
        if _request(project, job, collection_job_id)[1] != request_raw:
            raise ValueError('Original local request changed before partial authorization')
        acquired = journal.begin_partial_publication(project / 'state/collection_attempts', job['attempt_id'],
            shop_id=job['shop_id'], snapshot_sha256=snapshot_sha256, authorization=authorization)
        if acquired.get('acquired') is not True:
            raise ValueError('Another collector/publisher or orphan authority owns the journal lease')
        publication_id = acquired['attempt']['attempt_id']
        claim = {'schema_version': 1, 'kind': 'explicit_partial_publication_authority',
                 'job_id': capture_id, 'original_attempt_id': job['attempt_id'],
                 'publication_attempt_id': publication_id, 'shop_id': job['shop_id'],
                 'snapshot_sha256': snapshot_sha256, 'local_collection_job_id': collection_job_id,
                 'captured_card_count': count, 'confirmation': authorization}
        try:
            write_new_json(control._job_dir(project, capture_id) / 'partial_publication_owner.private.json',
                           {'attempt_id': publication_id, 'owner_token': acquired['owner_token']})
            write_new_json(control._job_dir(project, capture_id) / 'partial_publication.json', claim)
        except BaseException:
            journal.finish_attempt(project / 'state/collection_attempts', publication_id, acquired['owner_token'],
                                   status='failed', reason='partial_publication_receipt_write_failed')
            raise
        return status(project, capture_id)


def eligibility(project, capture_id, *, collection_job_id, snapshot_sha256):
    """Read-only exact stopped-source preflight; grants no publication authority."""
    from .shop_management import require_active_shop
    project = Path(project).resolve()
    job = control._job(project, capture_id)
    require_active_shop(project, job['shop_id'])
    _, request_raw = _request(project, job, collection_job_id, check_index=True)
    _, session_raw, count, stop, gate = _sealed(project, job, snapshot_sha256)
    return {'eligible': True, 'job_id': capture_id, 'shop_id': job['shop_id'],
            'local_collection_job_id': collection_job_id, 'snapshot_sha256': snapshot_sha256,
            'captured_card_count': count, 'source_status': 'partial', 'stop_reason': stop,
            'request_sha256': hashlib.sha256(request_raw).hexdigest(),
            'session_sha256': hashlib.sha256(session_raw).hexdigest(),
            'verified_status': gate['verified_status'], 'publication_only': True,
            'publication_authority_granted': False, 'business_databases_written': False,
            'website_collection_performed': False}


def status(project, capture_id):
    """Small public exact-source proof; no source replay or database mutation."""
    return control.status(project, capture_id)


def finish(project, job, run_id, authority):
    claim, resumed = authority
    project = Path(project).resolve()
    token = _owner(project, job, authority)
    path, session_raw, count, stop, gate = _sealed(project, job, claim['snapshot_sha256'])
    if count != claim['captured_card_count'] or stop != claim['confirmation']['stop_reason']:
        raise ValueError('Partial source count/reason changed after authorization')
    current = read_authority(project, job)
    if current[0] != claim:
        raise ValueError('Partial authority changed before finish')
    control._same_source(path, claim['snapshot_sha256'], session_raw)
    control._same_gate_sources(project, path, gate)
    journal.finish_partial_publication(project / 'state/collection_attempts', claim['publication_attempt_id'], token,
        original_attempt_id=job['attempt_id'], run_id=run_id, snapshot_path=path, data_dir=project / 'data')
    return status(project, job['job_id'])
