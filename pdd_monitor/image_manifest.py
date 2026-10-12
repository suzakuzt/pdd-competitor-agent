"""Bounded archive manifests with lossless, SHA-bound local-cache provenance.

This is an evidence encoding, never cache/download authorization. The original
read_cache/restriction policy must approve reuse before projection. Full bundles
remain in the image ZIP so existing release whole-ZIP SHA/copy preserves them.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
import re

MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_PROOF_PART_BYTES = 32 * 1024 * 1024
MAX_PROOF_BYTES = 256 * 1024 * 1024
PURPOSE = 'verified_exact_url_cache_provenance_v1'
PREFIX = 'proof/cache_provenance/'
FIELDS = ('reuseSourceEvidence', 'reviewedRestrictionEvidence')
SHA = re.compile(r'[0-9a-f]{64}')
PRIVATE_KEYS = {'ownertoken', 'accesstoken', 'refreshtoken', 'apikey', 'password',
                'cookies', 'authorization', 'credentials'}


class ImageManifestSizeError(ValueError):
    code = 'image_manifest_size_requires_review'

    def __init__(self, actual_bytes, limit_bytes, snapshot_card_count):
        self.actual_bytes = actual_bytes
        self.limit_bytes = limit_bytes
        self.snapshot_card_count = snapshot_card_count
        super().__init__(f'{self.code}: bytes={actual_bytes}; limit={limit_bytes}; sealed_cards={snapshot_card_count}')


def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(',', ':')).encode('utf-8')


def serialize_manifest(manifest, *, max_bytes=MAX_MANIFEST_BYTES):
    payload = canonical_bytes(manifest)
    if len(payload) > max_bytes:
        raise ImageManifestSizeError(len(payload), max_bytes, manifest.get('snapshotCardCount'))
    return payload


def _check(condition, message='Invalid or unbound cache provenance'):
    if not condition:
        raise ValueError(message)


def _is_sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _integer(value, minimum=0):
    return type(value) is int and value >= minimum


def _safe_path(value):
    if not isinstance(value, str) or not value or '\\' in value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and '..' not in path.parts and ':' not in value


def _database_hashes(value):
    _check(isinstance(value, dict) and set(value) == {'monitor.sqlite3', 'images.sqlite3'}
           and all(_is_sha(digest) for digest in value.values()), 'Invalid cache database SHA fingerprints')


def _public_evidence(value):
    # Raw JSON chunks have .part suffixes. Preserve the release controller's
    # recursive public-JSON gate here after reassembly, including full reviews.
    if isinstance(value, dict):
        _check(not any(re.sub(r'[^a-z]', '', str(key).lower()) in PRIVATE_KEYS for key in value),
               'Private field in cache provenance')
        for item in value.values():
            _public_evidence(item)
    elif isinstance(value, list):
        for item in value:
            _public_evidence(item)


def _bundle(bundle):
    _public_evidence(bundle)
    _check(isinstance(bundle, dict) and set(bundle) in (
        {'originalImageUrl', 'assetSha256', 'reuseSourceEvidence'},
        {'originalImageUrl', 'assetSha256', 'reuseSourceEvidence', 'reviewedRestrictionEvidence'}))
    url, digest = bundle['originalImageUrl'], bundle['assetSha256']
    _check(isinstance(url, str) and bool(url) and _is_sha(digest))
    refs = bundle['reuseSourceEvidence']
    _check(isinstance(refs, list) and bool(refs))
    reviews = []
    for ref in refs:
        _check(isinstance(ref, dict) and set(ref) in (
                   {'run_id', 'observation_id', 'view_order', 'source_url', 'asset_sha256', 'archive_path'},
                   {'run_id', 'observation_id', 'view_order', 'source_url', 'asset_sha256', 'archive_path', 'historical_restriction_review'})
               and isinstance(ref.get('run_id'), str)
               and re.fullmatch(r'run_[0-9a-f]{24}', ref['run_id']) is not None
               and _integer(ref.get('observation_id'), 1) and _integer(ref.get('view_order'), 1)
               and ref.get('source_url') == url and ref.get('asset_sha256') == digest
               and _safe_path(ref.get('archive_path')))
        review = ref.get('historical_restriction_review')
        if review is not None:
            # Every review was fully checked against its original run by
            # read_cache. Bind its exact complete body here; do not turn a
            # projected copy into a new browser acquisition or approval.
            _check(isinstance(review, dict)
                   and review.get('decision') == 'verified_local_cache_reuse_only'
                   and review.get('asset_sha256') == digest
                   and review.get('original_image_url') == url == review.get('loaded_image_url')
                   and review.get('view_order') == ref['view_order']
                   and type(review.get('view_order')) is int
                   and _is_sha(review.get('snapshot_sha256'))
                   and isinstance(review.get('historical_block_refs'), list)
                   and bool(review['historical_block_refs']))
            _check(all(isinstance(block, dict) and block.get('source_url') == url
                       for block in review['historical_block_refs']))
            reviews.append(review)
    if 'reviewedRestrictionEvidence' in bundle:
        _check(isinstance(bundle['reviewedRestrictionEvidence'], list)
               and bool(bundle['reviewedRestrictionEvidence'])
               and canonical_bytes(bundle['reviewedRestrictionEvidence']) == canonical_bytes(reviews),
               'Restriction evidence does not preserve the complete historical reviews')


def project_cache_provenance(manifest, database_hashes, *, max_part_bytes=MAX_PROOF_PART_BYTES):
    """Deduplicate complete bundles; never deduplicate historical source rows."""
    _database_hashes(database_hashes)
    _check(isinstance(manifest, dict) and isinstance(manifest.get('items'), list)
           and _is_sha(manifest.get('snapshotSha256')))
    _check('cacheProvenance' not in manifest and _integer(max_part_bytes, 1)
           and max_part_bytes <= MAX_PROOF_PART_BYTES)
    projected = dict(manifest)
    entries, items = {}, []
    for item in manifest['items']:
        _check(isinstance(item, dict) and 'cacheProvenanceRef' not in item)
        fields = {key: item[key] for key in FIELDS if key in item}
        small = {key: value for key, value in item.items() if key not in fields}
        if fields:
            _check(item.get('acquisitionMethod') == 'local_exact_url_cache_reuse'
                   and 'historical_restriction_review' not in item,
                   'Only approved local-cache evidence may be projected')
            bundle = {'originalImageUrl': item.get('originalImageUrl'),
                      'assetSha256': item.get('sha256'), **fields}
            _bundle(bundle)
            encoded = canonical_bytes(bundle)
            digest = hashlib.sha256(encoded).hexdigest()
            _check(digest not in entries or canonical_bytes(entries[digest]) == encoded)
            entries[digest] = bundle
            small['cacheProvenanceRef'] = {'entrySha256': digest,
                'historicalReferenceCount': len(fields['reuseSourceEvidence']),
                'restrictionReviewCount': len(fields.get('reviewedRestrictionEvidence', []))}
        elif item.get('acquisitionMethod') == 'local_exact_url_cache_reuse':
            _check(False, 'Local cache item lacks its complete provenance')
        items.append(small)
    projected['items'] = items
    if not entries:
        return projected, {}
    proof = {'formatVersion': 1, 'purpose': PURPOSE, 'snapshotSha256': manifest['snapshotSha256'],
             'databaseSha256': database_hashes, 'entries': entries}
    payload = canonical_bytes(proof)
    _check(len(payload) <= MAX_PROOF_BYTES, 'Cache provenance exceeds original archive limit')
    members, parts = {}, []
    for index, offset in enumerate(range(0, len(payload), max_part_bytes)):
        path = f'{PREFIX}{index:05d}.json.part'
        chunk = payload[offset:offset + max_part_bytes]
        members[path] = chunk
        parts.append({'archivePath': path, 'sha256': hashlib.sha256(chunk).hexdigest(), 'bytes': len(chunk)})
    projected['cacheProvenance'] = {'formatVersion': 1, 'purpose': PURPOSE,
        'snapshotSha256': manifest['snapshotSha256'], 'databaseSha256': database_hashes,
        'sha256': hashlib.sha256(payload).hexdigest(), 'bytes': len(payload),
        'entryCount': len(entries), 'parts': parts}
    verify_cache_provenance(projected, set(members), members.__getitem__, snapshot_sha=manifest['snapshotSha256'])
    return projected, members


def _strict_json(payload):
    def pairs(items):
        value = {}
        for key, item in items:
            _check(key not in value, 'Duplicate cache provenance JSON key')
            value[key] = item
        return value
    return json.loads(payload, object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def verify_cache_provenance(manifest, member_names, read_member, *, snapshot_sha=None):
    """Verify complete proof and every reference without per-card expansion."""
    items = manifest.get('items')
    _check(isinstance(items, list))
    reserved = {name for name in member_names if name.startswith(PREFIX)}
    declaration = manifest.get('cacheProvenance')
    if declaration is None:
        _check(not reserved and all('cacheProvenanceRef' not in item for item in items),
               'Cache provenance member or reference lacks its declaration')
        return {}
    _check(isinstance(declaration, dict) and set(declaration) == {
        'formatVersion', 'purpose', 'snapshotSha256', 'databaseSha256',
        'sha256', 'bytes', 'entryCount', 'parts'}
        and type(declaration['formatVersion']) is int and declaration['formatVersion'] == 1
        and declaration['purpose'] == PURPOSE
        and _is_sha(manifest.get('snapshotSha256'))
        and declaration['snapshotSha256'] == manifest['snapshotSha256']
        and (snapshot_sha is None or snapshot_sha == manifest['snapshotSha256'])
        and _is_sha(declaration['sha256']) and _integer(declaration['bytes'], 1)
        and declaration['bytes'] <= MAX_PROOF_BYTES and _integer(declaration['entryCount'], 1))
    _database_hashes(declaration['databaseSha256'])
    parts = declaration['parts']
    _check(isinstance(parts, list) and 0 < len(parts) < 10000)
    chunks, paths = [], []
    for index, part in enumerate(parts):
        _check(isinstance(part, dict) and set(part) == {'archivePath', 'sha256', 'bytes'}
               and part['archivePath'] == f'{PREFIX}{index:05d}.json.part'
               and _is_sha(part['sha256']) and _integer(part['bytes'], 1)
               and part['bytes'] <= MAX_PROOF_PART_BYTES)
        paths.append(part['archivePath'])
    _check(set(paths) == reserved, 'Missing, duplicate or unreferenced cache provenance member')
    _check(sum(part['bytes'] for part in parts) == declaration['bytes'])
    for part in parts:
        chunk = read_member(part['archivePath'])
        _check(isinstance(chunk, bytes) and len(chunk) == part['bytes']
               and hashlib.sha256(chunk).hexdigest() == part['sha256'], 'Cache provenance part changed')
        chunks.append(chunk)
    payload = b''.join(chunks)
    _check(hashlib.sha256(payload).hexdigest() == declaration['sha256'], 'Cache provenance whole digest changed')
    proof = _strict_json(payload)
    _check(isinstance(proof, dict) and set(proof) == {
        'formatVersion', 'purpose', 'snapshotSha256', 'databaseSha256', 'entries'}
        and proof['formatVersion'] == 1 and type(proof['formatVersion']) is int
        and proof['purpose'] == PURPOSE and proof['snapshotSha256'] == declaration['snapshotSha256']
        and proof['databaseSha256'] == declaration['databaseSha256']
        and canonical_bytes(proof) == payload)
    entries = proof['entries']
    _check(isinstance(entries, dict) and len(entries) == declaration['entryCount'])
    for digest, bundle in entries.items():
        _check(_is_sha(digest) and hashlib.sha256(canonical_bytes(bundle)).hexdigest() == digest)
        _bundle(bundle)
    used = set()
    for item in items:
        _check(isinstance(item, dict))
        ref = item.get('cacheProvenanceRef')
        if ref is None:
            _check(item.get('acquisitionMethod') != 'local_exact_url_cache_reuse',
                   'Projected local-cache item lacks its provenance reference')
            continue
        _check(item.get('acquisitionMethod') == 'local_exact_url_cache_reuse'
               and not any(field in item for field in FIELDS)
               and 'historical_restriction_review' not in item
               and isinstance(ref, dict) and set(ref) == {
                   'entrySha256', 'historicalReferenceCount', 'restrictionReviewCount'}
               and _is_sha(ref['entrySha256']) and ref['entrySha256'] in entries
               and _integer(ref['historicalReferenceCount'], 1) and _integer(ref['restrictionReviewCount']))
        bundle = entries[ref['entrySha256']]
        _check(bundle['originalImageUrl'] == item.get('originalImageUrl')
               and bundle['assetSha256'] == item.get('sha256')
               and ref['historicalReferenceCount'] == len(bundle['reuseSourceEvidence'])
               and ref['restrictionReviewCount'] == len(bundle.get('reviewedRestrictionEvidence', [])),
               'Cache provenance does not bind the exact card URL and asset')
        used.add(ref['entrySha256'])
    _check(used == set(entries), 'Unreferenced cache provenance entry')
    return entries


def resolve_cache_item(item, entries):
    """Lossless inspection after verify_cache_provenance; retain card identity."""
    ref = item.get('cacheProvenanceRef')
    if ref is None:
        return dict(item)
    bundle = entries[ref['entrySha256']]
    return {**{key: value for key, value in item.items() if key != 'cacheProvenanceRef'},
            **{key: bundle[key] for key in FIELDS if key in bundle}}
