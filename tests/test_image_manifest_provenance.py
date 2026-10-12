"""Synthetic archive boundary tests; never use production DBs or browsers."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile

from pdd_monitor import image_manifest as evidence
from pdd_monitor import store

PNG = b'\x89PNG\r\n\x1a\n' + b'synthetic image'
ASSET = hashlib.sha256(PNG).hexdigest()
URL = 'https://img.example.invalid/exact.png?x=1'
DB = {'monitor.sqlite3': '1' * 64, 'images.sqlite3': '2' * 64}
SNAPSHOT = '3' * 64


def fixture(cards=2, refs=3):
    source_refs = [{'run_id': 'run_' + f'{index:024x}', 'observation_id': index + 1,
                    'view_order': index + 1, 'source_url': URL, 'asset_sha256': ASSET,
                    'archive_path': 'images/' + ASSET + '.png'} for index in range(refs)]
    # Identical historical rows are deliberately preserved, not set-deduped.
    source_refs.append(copy.deepcopy(source_refs[-1]))
    items = [{'viewOrder': index, 'title': f'中文原卡 {index}', 'originalImageUrl': URL,
              'sha256': ASSET, 'archivePath': 'images/' + ASSET + '.png',
              'mime': 'image/png', 'byteCount': len(PNG),
              'acquisitionMethod': 'local_exact_url_cache_reuse',
              'reuseSourceEvidence': copy.deepcopy(source_refs)} for index in range(1, cards + 1)]
    manifest = {'snapshotSha256': SNAPSHOT, 'availableCardImageCount': cards,
                'snapshotCardCount': cards, 'items': items,
                'cardDecisions': [{'viewOrder': item['viewOrder'], 'title': item['title'],
                    'originalImageUrl': URL, 'sha256': ASSET, 'archivePath': item['archivePath']}
                    for item in items]}
    rows = [{'view_order': item['viewOrder'], 'image_url': URL, 'raw': {'title': item['title']}}
            for item in items]
    return manifest, rows


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='proof_fixture_')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'images.zip'
        self.original, self.rows = fixture()
        self.manifest, self.members = evidence.project_cache_provenance(self.original, DB)
        self.members[self.original['items'][0]['archivePath']] = PNG

    def archive(self, manifest=None, members=None, duplicate=False):
        with zipfile.ZipFile(self.path, 'w', compression=zipfile.ZIP_STORED) as archive:
            archive.writestr('manifest.json', evidence.serialize_manifest(manifest or self.manifest))
            for path, payload in (members or self.members).items():
                archive.writestr(path, payload)
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    archive.writestr(next(iter(self.members)), b'duplicate')
        return self.path

    def verify(self, manifest=None, members=None, sha=SNAPSHOT):
        manifest, members = manifest or self.manifest, members or self.members
        return evidence.verify_cache_provenance(manifest, set(members), members.__getitem__, snapshot_sha=sha)

    def test_card_grain_lossless_restore_keeps_duplicate_history_and_original_fields(self):
        entries = self.verify()
        resolved = [evidence.resolve_cache_item(item, entries) for item in self.manifest['items']]
        self.assertEqual(resolved, self.original['items'])
        self.assertEqual(len(entries), 1)
        self.assertEqual(len(next(iter(entries.values()))['reuseSourceEvidence']), 4)
        loaded, text = store._load_archive(self.archive(), self.rows, snapshot_sha=SNAPSHOT)
        self.assertEqual(len(loaded), 2)
        self.assertEqual(json.loads(text), self.manifest)
        self.assertEqual([json.loads(item['manifest_json'])['viewOrder'] for item in loaded], [1, 2])

    def test_large_history_manifest_stays_bounded_without_dropping_sources(self):
        original, _ = fixture(1439, 100)
        self.assertGreater(len(evidence.canonical_bytes(original)), store.MAX_MANIFEST_BYTES)
        manifest, members = evidence.project_cache_provenance(original, DB)
        self.assertLess(len(evidence.serialize_manifest(manifest)), store.MAX_MANIFEST_BYTES)
        entries = evidence.verify_cache_provenance(manifest, set(members), members.__getitem__, snapshot_sha=SNAPSHOT)
        self.assertEqual([evidence.resolve_cache_item(item, entries) for item in manifest['items']], original['items'])

    def test_proof_corruption_and_missing_proof_refused_by_import_boundary(self):
        path = self.manifest['cacheProvenance']['parts'][0]['archivePath']
        altered = dict(self.members)
        altered[path] += b'!'
        with self.assertRaisesRegex(store.EvidenceValidationError, 'part changed'):
            store._load_archive(self.archive(members=altered), self.rows, snapshot_sha=SNAPSHOT)
        altered = {name: data for name, data in self.members.items() if name != path}
        with self.assertRaisesRegex(store.EvidenceValidationError, 'Missing'):
            store._load_archive(self.archive(members=altered), self.rows, snapshot_sha=SNAPSHOT)

    def test_wrong_url_hash_snapshot_and_ref_counts_are_rejected(self):
        for field, value in [('originalImageUrl', URL + '&wrong=1'), ('sha256', '4' * 64)]:
            manifest = copy.deepcopy(self.manifest)
            manifest['items'][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'exact card'):
                self.verify(manifest)
        with self.assertRaises(ValueError):
            self.verify(sha='4' * 64)
        manifest = copy.deepcopy(self.manifest)
        manifest['items'][0]['cacheProvenanceRef']['historicalReferenceCount'] = True
        with self.assertRaises(ValueError):
            self.verify(manifest)

    def test_unreferenced_entry_or_proof_member_rejected_even_with_recomputed_digests(self):
        altered = dict(self.members)
        altered[evidence.PREFIX + '00001.json.part'] = b'{}'
        with self.assertRaisesRegex(ValueError, 'unreferenced'):
            self.verify(members=altered)
        manifest = copy.deepcopy(self.manifest)
        part = manifest['cacheProvenance']['parts'][0]
        proof = json.loads(self.members[part['archivePath']])
        other = copy.deepcopy(next(iter(proof['entries'].values())))
        other['reuseSourceEvidence'][0]['observation_id'] += 100
        key = hashlib.sha256(evidence.canonical_bytes(other)).hexdigest()
        proof['entries'][key] = other
        payload = evidence.canonical_bytes(proof)
        digest = hashlib.sha256(payload).hexdigest()
        manifest['cacheProvenance'].update(sha256=digest, bytes=len(payload), entryCount=2)
        part.update(sha256=digest, bytes=len(payload))
        altered = dict(self.members)
        altered[part['archivePath']] = payload
        with self.assertRaisesRegex(ValueError, 'Unreferenced'):
            self.verify(manifest, altered)

    def test_proof_without_declaration_and_duplicate_zip_paths_are_rejected(self):
        manifest = copy.deepcopy(self.manifest)
        del manifest['cacheProvenance']
        with self.assertRaisesRegex(ValueError, 'declaration'):
            self.verify(manifest)
        with self.assertRaisesRegex(store.EvidenceValidationError, 'Duplicate'):
            store._load_archive(self.archive(duplicate=True), self.rows, snapshot_sha=SNAPSHOT)

    def test_split_proof_reassembled_in_order_and_member_limit_unchanged(self):
        manifest, members = evidence.project_cache_provenance(self.original, DB, max_part_bytes=120)
        self.assertGreater(len(members), 1)
        self.assertTrue(all(len(payload) <= 120 for payload in members.values()))
        entries = evidence.verify_cache_provenance(manifest, set(members), members.__getitem__, snapshot_sha=SNAPSHOT)
        self.assertEqual(evidence.resolve_cache_item(manifest['items'][0], entries), self.original['items'][0])
        manifest['cacheProvenance']['parts'].reverse()
        with self.assertRaises(ValueError):
            self.verify(manifest, members)
        with self.assertRaises(ValueError):
            evidence.project_cache_provenance(self.original, DB, max_part_bytes=store.MAX_IMAGE_BYTES + 1)
        self.assertEqual(evidence.MAX_PROOF_PART_BYTES, store.MAX_IMAGE_BYTES)

    def test_utf8_byte_preflight_at_4mib_boundary_and_one_byte_over(self):
        manifest = {'snapshotCardCount': 1439, 'note': '中'}
        base = len(evidence.canonical_bytes(manifest))
        manifest['note'] += 'x' * (store.MAX_MANIFEST_BYTES - base)
        self.assertEqual(len(evidence.serialize_manifest(manifest)), store.MAX_MANIFEST_BYTES)
        manifest['note'] += 'x'
        with self.assertRaises(evidence.ImageManifestSizeError) as caught:
            evidence.serialize_manifest(manifest)
        self.assertEqual(caught.exception.actual_bytes, store.MAX_MANIFEST_BYTES + 1)
        self.assertEqual(caught.exception.snapshot_card_count, 1439)
        self.assertLess(len(str(caught.exception)), 256)

    def test_browser_review_cannot_be_projected_or_cache_ref_promoted_to_browser(self):
        original = copy.deepcopy(self.original)
        original['items'][0]['acquisitionMethod'] = 'browser_loaded_image_body'
        original['items'][0]['historical_restriction_review'] = {'original_browser_evidence': True}
        with self.assertRaisesRegex(ValueError, 'Only approved'):
            evidence.project_cache_provenance(original, DB)
        manifest = copy.deepcopy(self.manifest)
        manifest['items'][0]['acquisitionMethod'] = 'browser_loaded_image_body'
        with self.assertRaises(ValueError):
            self.verify(manifest)

    def test_proof_chunk_cannot_bypass_recursive_release_public_evidence_gate(self):
        original = copy.deepcopy(self.original)
        original['items'][0]['reuseSourceEvidence'][0]['cookies'] = 'synthetic-secret'
        with self.assertRaisesRegex(ValueError, 'Private field'):
            evidence.project_cache_provenance(original, DB)

    def test_store_checks_title_decision_card_mime_bytes_and_card_count(self):
        mutations = [lambda m: m['items'][0].update(title='changed'),
                     lambda m: m['items'][0].update(mime='image/jpeg'),
                     lambda m: m['items'][0].update(byteCount=True),
                     lambda m: m['cardDecisions'][0].update(viewOrder=2),
                     lambda m: m['cardDecisions'][0].update(sha256='5' * 64),
                     lambda m: m.update(snapshotCardCount=1)]
        for mutation in mutations:
            manifest = copy.deepcopy(self.manifest)
            mutation(manifest)
            with self.subTest(mutation=mutation), self.assertRaises(store.EvidenceValidationError):
                store._load_archive(self.archive(manifest), self.rows, snapshot_sha=SNAPSHOT)

    def test_legacy_archive_without_new_protocol_still_loads(self):
        loaded, _ = store._load_archive(self.archive(self.original,
            {self.original['items'][0]['archivePath']: PNG}), self.rows, snapshot_sha=SNAPSHOT)
        self.assertEqual(len(loaded), 2)

    def test_worker_browser_append_keeps_original_proof_and_strict_final_archive(self):
        manifest = copy.deepcopy(self.manifest)
        third = {**manifest['items'][0], 'viewOrder': 3, 'title': '新卡',
                 'acquisitionMethod': 'browser_loaded_image_body'}
        del third['cacheProvenanceRef']
        manifest['items'].append(third)
        manifest['snapshotCardCount'] = manifest['availableCardImageCount'] = 3
        manifest['cardDecisions'].append({**manifest['cardDecisions'][0], 'viewOrder': 3, 'title': '新卡'})
        rows = [*self.rows, {'view_order': 3, 'image_url': URL, 'raw': {'title': '新卡'}}]
        self.verify(manifest)
        loaded, _ = store._load_archive(self.archive(manifest), rows, snapshot_sha=SNAPSHOT)
        self.assertEqual(len(loaded), 3)


if __name__ == '__main__':
    unittest.main()
