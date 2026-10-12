"""Read-only directory projections; associated share sources never merge identity.

Input must be the original service's validated directory, not request-supplied
proof. Host/receipt SHA references were verified by build_targets; this pure
projection checks their shape and binding without opening files or a browser.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .competitor_registry import _target

SID = re.compile(r'shop_[0-9a-f]{24}')
TID = re.compile(r'(?:target_|observed_shop_)[0-9a-f]{24}')
SHA = re.compile(r'[0-9a-f]{64}')
# This is only the bounded shape observed in verified public share sources.
# It is not a declaration that msn identifies a platform store.
MSN = re.compile(r'[A-Za-z0-9_-]{32}')


def _name(value):
    return value.strip() if (isinstance(value, str) and 0 < len(value.strip()) <= 200
                            and not any(ord(char) < 32 or ord(char) == 127 for char in value)) else None


def _time(value, now):
    if not isinstance(value, str):
        return None
    try:
        point = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return point.timestamp() if point.tzinfo is not None and point <= now else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _hashes(values):
    return (isinstance(values, list) and 0 < len(values) <= 4096
            and all(isinstance(value, str) and SHA.fullmatch(value) for value in values)
            and len(set(values)) == len(values))


def _source_values(source):
    try:
        parsed = urlsplit(source or '')
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        values = [value for key, value in pairs if key == 'msn']
        single = values[0] if len(values) == 1 and MSN.fullmatch(values[0]) else None
        normalized = urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path,
                                urlencode(sorted(pairs)), ''))
        return single, {value for value in values if MSN.fullmatch(value)}, normalized
    except (ValueError, TypeError, AttributeError):
        return None, set(), None


def _identity(row):
    if row.get('identity_conflict') or not SID.fullmatch(str(row.get('shop_id', ''))):
        return None
    try:
        source = row.get('resolved_source_url') if row.get('verification_status') == 'verified' else row.get('source_url')
        candidate = _target(None, source)
    except (ValueError, TypeError):
        return None
    if (candidate.get('identity_status') != 'stable_url' or candidate['shop_id'] != row['shop_id']
            or row.get('identity_kind') not in (None, candidate['identity_kind'])
            or row.get('stable_identifier') not in (None, candidate['stable_identifier'])):
        return None
    return candidate


def _verified_projection(row, identity, now):
    if (identity is None or row.get('verification_status') != 'verified'
            or row.get('verification_method') != 'authorized_browser_visible_storefront'
            or row.get('identity_status') != 'stable_url'
            or not _hashes(row.get('verification_receipt_sha256'))
            or not _hashes(row.get('verification_host_sha256'))
            or _time(row.get('verification_observed_at'), now) is None
            or row.get('resolved_target_id') != identity['target_id']
            or row.get('resolved_source_url') != identity['source_url']
            or (row.get('identity_kind'), row.get('stable_identifier')) !=
               (identity['identity_kind'], identity['stable_identifier'])
            or not _name(row.get('observed_shop_name'))
            or _name(row.get('display_name')) != _name(row.get('observed_shop_name'))):
        return False
    try:
        original = _target(None, row.get('source_url'))
    except (ValueError, TypeError):
        return False
    return original['identity_status'] == 'unresolved_share_link' and original['target_id'] == row.get('target_id')


def verify_shop_directory(directory):
    """Annotate every original row; no writes, target redirects or history joins."""
    if not isinstance(directory, dict) or not isinstance(directory.get('targets'), list):
        raise ValueError('店铺目录暂不可核对。')
    result = deepcopy(directory)
    rows = result['targets']
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError('店铺目录条目无效。')
    category_rows = result.get('shop_categories')
    category_rows = category_rows if isinstance(category_rows, list) else []
    categories = {row.get('id') for row in category_rows
                  if isinstance(row, dict) and isinstance(row.get('id'), str)
                  and row['id'] != 'unclassified' and _name(row.get('label'))}
    now = datetime.now(timezone.utc)
    infos, by_sid, by_target, by_msn, shares = [], defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(set)
    blocked = set()
    for index, row in enumerate(rows):
        identity = _identity(row)
        sid = row.get('shop_id') if SID.fullmatch(str(row.get('shop_id', ''))) else None
        category = row.get('shop_category')
        category = category if isinstance(category, str) and category in categories else None
        source = row.get('resolved_source_url') or row.get('source_url')
        msn, tokens, _ = _source_values(source)
        verified = _verified_projection(row, identity, now)
        info = dict(index=index, row=row, sid=sid, category=category, identity=identity,
                    name=_name(row.get('observed_shop_name')) or _name(row.get('display_name')),
                    msn=msn, tokens=tokens, verified=verified)
        infos.append(info)
        if sid: by_sid[sid].append(info)
        target_id = row.get('target_id')
        by_target[target_id if isinstance(target_id, str) else ('invalid', index)].append(info)
        for token in tokens: by_msn[token].append(info)
        if verified:
            original = _source_values(row['source_url'])[2]
            shares[original].add(sid)
        if (row.get('identity_conflict') or row.get('is_deleted') or identity is None
                or not TID.fullmatch(str(row.get('target_id', '')))
                or row.get('verification_status') == 'verified' and not verified):
            if sid: blocked.add(sid)
            candidate = row.get('candidate_shop_id')
            if SID.fullmatch(str(candidate)): blocked.add(candidate)
    for sid, members in by_sid.items():
        if len({row['category'] for row in members}) != 1:
            blocked.add(sid)
        identities = {(row['identity']['identity_kind'], row['identity']['stable_identifier'])
                      for row in members if row['identity']}
        if len(identities) != 1:
            blocked.add(sid)
    for members in by_target.values():
        if len(members) > 1:
            blocked.update(row['sid'] for row in members if row['sid'])
    for sids in shares.values():
        if len(sids) > 1: blocked.update(sids)
    verified_sids = {info['sid'] for info in infos if info['verified']}
    for info in infos:
        row, sid = info['row'], info['sid']
        row['shop_verification'] = dict(group_id=None, primary_shop_id=sid,
            related_shop_ids=[sid] if sid else [], group_category=info['category'],
            basis='typed_identity' if info['identity'] else None,
            source_evidence_verified=info['verified'], same_store_identity_verified=bool(info['identity']) and sid not in blocked,
            display_deduplicated=False, review_required=bool(sid in blocked or not info['identity']))

    groups, assigned = [], set()

    def add_group(members, basis):
        member_sids = sorted({row['sid'] for row in members})
        target_ids = sorted({row['row']['target_id'] for row in members})
        category = members[0]['category']
        def priority(sid):
            own = [row['row'] for row in members if row['sid'] == sid]
            times = [_time(row.get('reference_observed_to'), now) for row in own
                     if row.get('reference_status') == 'complete' and row.get('reference_end_boundary_observed') is True]
            valid = [value for value in times if value is not None]
            count = max((row.get('run_count', 0) for row in own if type(row.get('run_count')) is int), default=0)
            return (-bool(valid), -max(valid, default=0), -max(count, 0), sid)
        primary = min(member_sids, key=priority)
        preferred = min((row for row in members if row['sid'] == primary),
                        key=lambda row: (not row['verified'], row['row']['target_id']))
        source_verified = all(sid in verified_sids for sid in member_sids)
        review = basis == 'associated_share_source'
        key = json.dumps([basis, category, member_sids, target_ids], ensure_ascii=False, separators=(',', ':'))
        gid = 'shop_group_' + hashlib.sha256(key.encode()).hexdigest()[:24]
        group = dict(id=gid, category_id=category, primary_shop_id=primary,
                     primary_target_id=preferred['row']['target_id'], shop_ids=member_sids,
                     target_ids=target_ids, shop_name=preferred['name'], basis=basis,
                     review_required=review, source_evidence_verified=source_verified,
                     same_store_identity_verified=not review, display_deduplicated=True)
        groups.append(group)
        for info in members:
            assigned.add(info['index'])
            info['row']['shop_verification'].update(group_id=gid, primary_shop_id=primary,
                related_shop_ids=member_sids[:], group_category=category, basis=basis,
                source_evidence_verified=source_verified, same_store_identity_verified=not review,
                display_deduplicated=True, review_required=review)

    for token, references in sorted(by_msn.items()):
        sids = {row['sid'] for row in references}
        if None in sids or len(sids) < 2 or sids & blocked: continue
        members = [row for sid in sids for row in by_sid[sid]]
        if (len({row['category'] for row in members}) != 1 or members[0]['category'] is None
                or len({row['name'] for row in members}) != 1 or members[0]['name'] is None
                or any(not row['identity'] or row['identity']['identity_kind'] != 'mall_sn' for row in members)
                or any(row['msn'] != token or row['tokens'] != {token} for row in members)
                or any(not any(row['verified'] and row['msn'] == token for row in by_sid[sid]) for sid in sids)):
            continue
        add_group(members, 'associated_share_source')
    typed = defaultdict(list)
    for info in infos:
        if (info['index'] in assigned or info['sid'] in blocked or not info['identity']
                or info['category'] is None): continue
        identity = info['identity']
        typed[(identity['identity_kind'], identity['stable_identifier'], info['sid'], info['category'])].append(info)
    for members in typed.values():
        if len(members) > 1: add_group(members, 'typed_identity')
    groups.sort(key=lambda row: row['id'])
    needs_review = {info['sid'] or str(info['row'].get('target_id') or info['index'])
                    for info in infos if info['row']['shop_verification']['review_required']}
    result['shop_verification'] = dict(status='ok', groups=groups, group_count=len(groups),
        associated_group_count=sum(row['basis'] == 'associated_share_source' for row in groups),
        deduplicated_target_count=sum(len(row['target_ids']) - 1 for row in groups),
        source_verified_shop_count=len(verified_sids), needs_review_count=len(needs_review))
    return result
