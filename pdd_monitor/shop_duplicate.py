"""Read-only duplicate clues from exact identities, never display-name merges."""
from copy import deepcopy
from datetime import datetime, timezone
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .competitor_registry import _target

SHOP_ID = re.compile(r'shop_[0-9a-f]{24}')
TARGET_ID = re.compile(r'(?:target_|observed_shop_)[0-9a-f]{24}')
JOB_ID = re.compile(r'(?:collect_|onboard_|intake_)[0-9a-f]{32}')
ACTIVE = {'queued', 'running', 'awaiting_host', 'host_claiming', 'host_claimed', 'awaiting_browser', 'validating'}


def _text(value, limit=200):
    if not isinstance(value, str):
        return ''
    return ' '.join(''.join(c for c in value if not unicodedata.category(c).startswith('C')).split())[:limit]


def validate_duplicate_payload(payload):
    if not isinstance(payload, dict) or not payload:
        raise ValueError('Provide exactly one shop scope')
    fields = set(payload)
    if fields == {'shop_id'}:
        if not isinstance(payload['shop_id'], str) or not SHOP_ID.fullmatch(payload['shop_id']):
            raise ValueError('Invalid shop ID')
        return {'scope': 'shop_id', 'value': payload['shop_id']}
    if fields == {'target_id'}:
        if not isinstance(payload['target_id'], str) or not TARGET_ID.fullmatch(payload['target_id']):
            raise ValueError('Invalid target ID')
        return {'scope': 'target_id', 'value': payload['target_id']}
    if not fields <= {'name', 'url'} or not fields:
        raise ValueError('Do not mix shop scopes')
    nullable_url = payload.get('url') is None and isinstance(payload.get('name'), str) and bool(payload['name'].strip())
    if 'url' in payload and not nullable_url and (not isinstance(payload['url'], str) or not payload['url'].strip()):
        raise ValueError('Provide a shop URL')
    if 'name' in payload and payload['name'] is not None and not isinstance(payload['name'], str):
        raise ValueError('Shop name must be text')
    candidate = _target(payload.get('name'), payload.get('url'))
    return {'scope': 'input', 'candidate': candidate, 'name': (payload.get('name') or '').strip()}


def _source(value):
    if not value:
        return None
    _target(None, value)  # Fixed PDD shop routes; credentials/products rejected.
    parsed = urlsplit(value)
    # Unknown shares retain every query value, including ps and tracking. This
    # normalization does not invent an identity or resolve a redirect.
    port = parsed.port
    host = parsed.hostname.lower()
    if port is not None and not (parsed.scheme == 'https' and port == 443 or parsed.scheme == 'http' and port == 80):
        host += ':' + str(port)
    return urlunsplit((parsed.scheme.lower(), host, parsed.path or '/',
                      urlencode(sorted(parse_qsl(parsed.query, keep_blank_values=True))), ''))


def _identity(row):
    if row.get('identity_conflict'):
        return None
    source = row.get('resolved_source_url') if row.get('verification_status') == 'verified' else row.get('source_url')
    try:
        identity = _target(None, source)
    except (ValueError, TypeError):
        return None
    if (identity.get('identity_status') != 'stable_url' or identity['shop_id'] != row.get('shop_id')
            or row.get('identity_kind') not in (None, identity['identity_kind'])
            or row.get('stable_identifier') not in (None, identity['stable_identifier'])):
        return None
    return identity['identity_kind'], identity['stable_identifier'], identity['shop_id']


def _job(row):
    if not isinstance(row, dict) or (row.get('status') not in ACTIVE and not (
            row.get('status') in {'failed', 'interrupted', 'cancelled'} and (
                row.get('host_attempt_open') is True or row.get('host_status_unavailable') is True))):
        return None
    identifier = row.get('id') or row.get('job_id')
    kind = row.get('kind')
    if not isinstance(identifier, str) or not JOB_ID.fullmatch(identifier):
        return None
    if kind not in ('shop', 'sku', 'sku_batch', 'probe', 'onboarding', 'registration'):
        kind = 'onboarding' if identifier.startswith('onboard_') else 'registration'
    return {'id': identifier, 'status': row['status'], 'kind': kind}


def read_registration_requests(project):
    """Inspect durable pending requests without constructing a write-capable service."""
    from .competitor_service import decode_competitor_payload
    from .shop_management import _local_path
    root = _local_path(project, 'state/local_collection/registrations/.path_probe').parent
    paths = sorted(root.glob('intake_*.json')) if root.exists() else []
    if len(paths) > 4096:
        raise ValueError('Registration task archive requires review')
    rows, fingerprints = [], {}
    for path in paths:
        if not re.fullmatch(r'intake_[0-9a-f]{32}', path.stem):
            raise ValueError('Invalid registration task identity')
        checked = _local_path(project, 'state/local_collection/registrations/' + path.name)
        if not checked.is_file() or not 0 < checked.stat().st_size <= 32768:
            raise ValueError('Invalid registration task file')
        raw = checked.read_bytes()
        if len(raw) > 32768:
            raise ValueError('Registration task grew beyond limit')
        row = decode_competitor_payload(raw)
        if (not isinstance(row, dict) or row.get('job_id') != path.stem
                or row.get('status') not in {'queued', 'running', 'succeeded', 'failed', 'cancelled'}
                or row.get('_operation') not in {'register', 'tracking'}):
            raise ValueError('Invalid registration task catalog')
        fingerprints[checked] = raw
        if row['_operation'] == 'register':
            candidate = validate_duplicate_payload(row.get('_payload'))
            if candidate['scope'] != 'input':
                raise ValueError('Registration task scope changed')
            receipt = row.get('receipt')
            if not isinstance(receipt, dict) or receipt.get('target_id') != candidate['candidate']['target_id']:
                raise ValueError('Registration task target differs')
        else:
            payload = row.get('_payload')
            if (not isinstance(payload, dict) or set(payload) != {'target_id', 'status', 'expected_revision'}
                    or not TARGET_ID.fullmatch(str(payload.get('target_id', '')))
                    or payload.get('status') not in {'enabled', 'paused'}
                    or type(payload.get('expected_revision')) is not int or payload['expected_revision'] < 0):
                raise ValueError('Tracking registration task scope changed')
            if not isinstance(row.get('receipt'), dict) or row['receipt'].get('target_id') != payload['target_id']:
                raise ValueError('Tracking registration target differs')
        rows.append(row)
    if paths != (sorted(root.glob('intake_*.json')) if root.exists() else []) or any(
            path.read_bytes() != raw for path, raw in fingerprints.items()):
        raise ValueError('Registration requests changed during inspection')
    return rows


def _pending_rows(onboardings, registrations):
    rows = []
    for job in [*onboardings, *registrations]:
        if not isinstance(job, dict):
            raise ValueError('Invalid pending request catalog')
        if job.get('status') not in ACTIVE:
            continue
        payload = job.get('pending_registration')
        if payload is None and job.get('_operation') == 'register':
            payload = job.get('_payload')
        if payload is None:
            continue
        if not isinstance(payload, dict) or not set(payload) <= {'name', 'url'}:
            raise ValueError('Pending registration scope is invalid')
        target = _target(payload.get('name'), payload.get('url'))
        if job.get('target_id') not in (None, target['target_id']):
            raise ValueError('Pending registration identity changed')
        rows.append({**target, '_registration_pending': True, '_pending_job': _job(job),
                     'shop_category': 'unclassified', 'run_count': 0})
    return rows


def _summary(rows, categories, jobs, onboardings, registrations):
    preferred = max(rows, key=lambda row: (not row.get('_registration_pending'),
                                          bool(row.get('reference_run_id')), bool(_identity(row)),
                                          row.get('identity_status') != 'unresolved_share_link'))
    identity = _identity(preferred)
    shop_id = preferred.get('shop_id') if SHOP_ID.fullmatch(str(preferred.get('shop_id', ''))) else None
    target_id = preferred.get('target_id') if TARGET_ID.fullmatch(str(preferred.get('target_id', ''))) else None
    target_ids = {row.get('target_id') for row in rows}
    own = [row for row in jobs if shop_id and row.get('shop_id') == shop_id]
    own += [row for row in onboardings if row.get('target_id') in target_ids
            or shop_id and row.get('shop_id') == shop_id]
    own += [row for row in registrations if row.get('receipt', {}).get('target_id') in target_ids
            or shop_id and row.get('receipt', {}).get('shop_id') == shop_id]
    active = next((_job(row) for row in reversed(own) if _job(row)), None)
    if active is None:
        active = next((row['_pending_job'] for row in rows if row.get('_pending_job')), None)
    count = preferred.get('reference_row_count')
    history = preferred.get('run_count')
    complete = preferred.get('reference_status') == 'complete' and preferred.get('reference_end_boundary_observed') is True
    result = {'shop_id': shop_id, 'target_id': target_id,
            'shop_name': _text(preferred.get('observed_shop_name') or preferred.get('display_name') or '待核实店名'),
            'category': _text(categories.get(preferred.get('shop_category'), '未分类'), 24),
            'deleted': any(row.get('is_deleted') is True for row in rows),
            'identity_verified': bool(identity),
            'registration_pending': all(row.get('_registration_pending') for row in rows),
            'latest_complete_at': (_text(preferred.get('reference_observed_to'), 40) or None) if complete else None,
            'latest_complete_cards': count if complete and type(count) is int and count >= 0 else None,
            'history_count': history if type(history) is int and history >= 0 else 0,
            'active_job': active}

    if identity and result['history_count'] == 0 and not result['deleted'] and active is None:
        aliases = target_ids | {row.get('resolved_target_id') for row in rows}
        canonical = _target(None, preferred.get('resolved_source_url')
                            if preferred.get('verification_status') == 'verified'
                            else preferred.get('source_url'))['target_id']
        latest = {row.get('target_id'): row for row in onboardings}
        ready = [row for row in latest.values()
                 if row.get('status') == 'ready' and row.get('shop_id') == shop_id
                 and row.get('target_id') in target_ids and row.get('resolved_target_id') == canonical
                 and row.get('resolved_target_id') in aliases
                 and row.get('identified_at') and not row.get('cancel_requested')
                 and isinstance(row.get('id'), str) and re.fullmatch(r'onboard_[0-9a-f]{32}', row['id'])]
        if len(ready) == 1:
            result['ready_onboarding_id'] = ready[0]['id']
    return result


def check_shop_duplicate(directory, payload, *, jobs=(), onboardings=(), registrations=(), checked_at=None):
    requested = validate_duplicate_payload(payload)
    if not isinstance(directory, dict) or not isinstance(directory.get('targets'), list):
        raise ValueError('Shop directory unavailable')
    rows = deepcopy(directory['targets']) + _pending_rows(onboardings, registrations)
    categories = {row['id']: row['label'] for row in directory.get('shop_categories', [])}
    matched, basis, conflict = [], 'none', False
    if requested['scope'] == 'shop_id':
        matched = [row for row in rows if row.get('shop_id') == requested['value']
                   or row.get('candidate_shop_id') == requested['value']]
        basis = 'shop_id'
    elif requested['scope'] == 'target_id':
        matched = [row for row in rows if row.get('target_id') == requested['value']
                   or row.get('resolved_target_id') == requested['value']]
        basis = 'target_id'
    else:
        candidate = requested['candidate']
        if candidate.get('shop_id'):
            identity = candidate['identity_kind'], candidate['stable_identifier'], candidate['shop_id']
            matched = [row for row in rows if _identity(row) == identity]
            conflicting = [row for row in rows if row.get('candidate_shop_id') == candidate['shop_id']
                           or row.get('shop_id') == candidate['shop_id'] and _identity(row) != identity]
            if conflicting:
                matched += conflicting
                conflict = True
            basis = 'typed_identity'
        elif candidate.get('source_url'):
            normalized = _source(candidate['source_url'])
            matched = [row for row in rows if row.get('source_url') and _source(row['source_url']) == normalized]
            basis = ('verified_intake' if matched and all(_identity(row) and row.get('verification_status') == 'verified'
                                                          for row in matched) else 'exact_source')
        if not matched and requested['name']:
            matched = [row for row in rows if requested['name'] in
                       {row.get('display_name'), row.get('observed_shop_name'), row.get('registered_display_name')}]
            if matched:
                basis = 'none'
                conflict = True
    identity_conflict = any(row.get('identity_conflict') for row in matched)
    identities = {_identity(row) for row in matched if _identity(row)}
    if requested['scope'] in ('shop_id', 'target_id') and len(identities) > 1:
        identity_conflict = True
    groups = {}
    for row in matched:
        key = _identity(row) or ('target', row.get('target_id'))
        groups.setdefault(key, []).append(row)
    matches = [_summary(group, categories, jobs, onboardings, registrations) for group in groups.values()][:20]
    if requested['scope'] == 'target_id':
        # Every group came from an exact target/resolved-target match. Preserve
        # that explicit scope even when a richer verified alias is preferred.
        for match in matches:
            match['target_id'] = requested['value']
    if identity_conflict or conflict and basis != 'none':
        result, duplicate, message = 'identity_conflict', False, '店铺身份存在冲突，请先核对已有登记，未合并或开始采集。'
    elif conflict:
        result, duplicate, message = 'name_conflict', False, '找到同名店铺，请核对链接或编号；同名不代表同一家店。'
    elif matches:
        result, duplicate = 'existing', True
        if any(row['deleted'] for row in matches):
            message = '此店已存在且已删除，请查看或恢复已有店铺，避免重复添加。'
        elif any(row['active_job'] for row in matches):
            message = '此店已有待处理任务，请查看原任务，避免重复提交。'
        elif all(row['identity_verified'] for row in matches):
            message = '此店已存在，可查看已有数据或继续更新这家店。'
        else:
            message = '此链接已有登记，身份待核验，请继续已有登记。'
    else:
        stable = requested['scope'] in ('shop_id', 'target_id') or requested['candidate'].get('shop_id')
        result, duplicate = ('new' if stable else 'needs_identity'), False
        message = '未找到相同店铺登记。' if stable else '此链接尚未核实店铺身份，可继续核验；没有按店名合并。'
    names = {row.get('observed_shop_name') or row.get('display_name') for row in matched}
    if requested.get('name'):
        names.add(requested['name'])
    exact_sids = {row.get('shop_id') for row in matched}
    other_groups = {}
    for row in rows:
        identity = _identity(row)
        if (identity and row.get('shop_id') not in exact_sids
                and (row.get('observed_shop_name') or row.get('display_name')) in names):
            other_groups.setdefault(identity, []).append(row)
    related = [_summary(group, categories, jobs, onboardings, registrations)
               for group in other_groups.values()][:20]
    associated = any((row.get('shop_verification') or {}).get('basis') == 'associated_share_source'
                     for row in matched)
    if related and result == 'existing' and not any(row['deleted'] or row['active_job'] for row in matches):
        message += (' 同分类关联分享入口已归并展示，实际同店身份仍待核验。' if associated
                    else ' 另有同名登记，请核对分类和来源。')
    return {'status': 'ok', 'kind': 'shop_duplicate', 'result': result, 'duplicate': duplicate,
            'identity_verified': bool(matches) and all(row['identity_verified'] for row in matches) and not conflict and not identity_conflict,
            'match_basis': basis if matched else 'none', 'matches': matches,
            'match_count': len(groups), 'truncated': len(groups) > 20, 'message': message,
            'related_entries': related, 'association_review_required': associated,
            'checked_at': checked_at or datetime.now(timezone.utc).isoformat(timespec='seconds')}
