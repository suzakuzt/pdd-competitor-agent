"""Publication-only recovery preserves original failed collection evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor import collection_log as journal
from pdd_monitor.store import import_snapshot, shop_identity_evidence

URL = 'https://example.invalid/shop?mall_id=9000000001'
SHOP = shop_identity_evidence({'sourceUrl': URL})['shop_id']


class PublicationRecoveryJournalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='SYNTHETIC_publication_only_')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state, self.data = self.root / 'state', self.root / 'data'
        self.now = patch.object(journal, '_now', return_value=self.at('00:00')).start()
        self.addCleanup(patch.stopall)
        self.original = journal.begin_attempt(self.state, trigger_kind='manual', shop_id=SHOP)
        self.snapshot = self.root / 'sealed.json'
        self.snapshot.write_text(json.dumps({'shopName': 'SYNTHETIC', 'sourceUrl': URL,
            'sort': '上新', 'observedFrom': '2026-10-04T00:01:00Z', 'observedTo': '2026-10-04T00:05:00Z',
            'status': 'complete', 'endBoundaryObserved': True,
            'rows': [{'viewOrder': 1, 'title': 'SYNTHETIC card', 'salesRaw': '已拼11件',
                      'imageUrl': 'https://example.invalid/image.png'}]}), encoding='utf-8')
        self.run_id = import_snapshot(self.data, self.snapshot)['run_id']
        self.sha = hashlib.sha256(self.snapshot.read_bytes()).hexdigest()
        self.now.return_value = self.at('00:06')
        journal.finish_attempt(self.state, self.original['attempt']['attempt_id'], self.original['owner_token'],
                               status='failed', reason='review_deferred')
        self.old_row = self.original_row()
        self.old_projection = (self.state / (self.original['attempt']['attempt_id'] + '.json')).read_bytes()
        self.now.return_value = self.at('03:00')
        self.binding = {'schema_version': 1, 'kind': 'coverage_count_review', 'job_id': 'capture_' + 'b' * 32,
            'attempt_id': self.original['attempt']['attempt_id'], 'shop_id': SHOP, 'snapshot_sha256': self.sha,
            'reference_run_id': 'run_' + 'a' * 24, 'reference_card_count': 2, 'captured_card_count': 1}

    @staticmethod
    def at(clock):
        return datetime.fromisoformat('2026-10-04T' + clock + ':00+00:00')

    def original_row(self):
        db = journal._connect(self.state)
        try:
            return dict(db.execute('SELECT * FROM attempts WHERE attempt_id=?',
                           (self.original['attempt']['attempt_id'],)).fetchone())
        finally:
            db.close()

    def acquire(self, **overrides):
        args = dict(shop_id=SHOP, snapshot_sha256=self.sha, review_binding=self.binding)
        args.update(overrides)
        return journal.begin_publication_recovery(self.state, self.original['attempt']['attempt_id'], **args)

    def finish(self, recovery, **overrides):
        args = dict(original_attempt_id=self.original['attempt']['attempt_id'], run_id=self.run_id,
                    snapshot_path=self.snapshot, data_dir=self.data)
        args.update(overrides)
        return journal.finish_publication_recovery(self.state, recovery['attempt']['attempt_id'],
                                                  recovery['owner_token'], **args)

    def assert_original_preserved(self):
        self.assertEqual(self.original_row(), self.old_row)
        self.assertEqual((self.state / (self.original['attempt']['attempt_id'] + '.json')).read_bytes(), self.old_projection)

    def test_real_import_finishes_old_window_without_rewriting_original_or_business_data(self):
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.data.glob('*.sqlite3')}
        recovery = self.acquire()
        result = self.finish(recovery)
        self.assertEqual(result['attempt']['status'], 'complete')
        self.assertEqual(result['attempt']['run_id'], self.run_id)
        self.assertTrue(result['attempt']['evidence']['publication_only'])
        self.assertFalse(result['attempt']['evidence']['website_collection_performed'])
        self.assertIsNone(journal.get_status(self.state)['active_lock'])
        self.assert_original_preserved()
        self.assertEqual(before, {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.data.glob('*.sqlite3')})

    def test_repeat_claim_and_finish_do_not_mint_another_owner_or_run(self):
        recovery = self.acquire()
        repeat = self.acquire()
        self.assertFalse(repeat['acquired'])
        self.assertNotIn('owner_token', repeat)
        self.assertEqual(repeat['attempt']['attempt_id'], recovery['attempt']['attempt_id'])
        self.finish(recovery)
        self.assertTrue(self.finish(recovery)['duplicate'])
        self.assertFalse(self.acquire()['acquired'])
        self.assertEqual(len(journal.get_status(self.state)['attempts']), 2)
        self.assert_original_preserved()

    def test_parallel_claim_has_exactly_one_new_owner(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.acquire(), range(2)))
        self.assertEqual(sum(item['acquired'] for item in results), 1)
        self.assertEqual(len(journal.get_status(self.state)['attempts']), 2)
        self.assert_original_preserved()

    def test_cross_shop_and_binding_sha_or_private_fields_rejected(self):
        for changes in ({'shop_id': 'shop_' + 'f' * 24}, {'snapshot_sha256': '0' * 64},
                        {'review_binding': {**self.binding, 'owner_token': 'never serialized'}}):
            with self.subTest(changes=list(changes)):
                with self.assertRaises(journal.CollectionLogError):
                    self.acquire(**changes)
        self.assertEqual(len(journal.get_status(self.state)['attempts']), 1)

    def test_different_review_cannot_borrow_existing_claim(self):
        self.acquire()
        with self.assertRaises(journal.CollectionLogError):
            self.acquire(review_binding={**self.binding, 'reference_card_count': 3})

    def test_other_active_or_expired_owner_is_not_stolen(self):
        other = journal.begin_attempt(self.state, trigger_kind='manual', lease_minutes=1, shop_id=SHOP)
        self.now.return_value = self.at('03:02')
        result = self.acquire()
        self.assertFalse(result['acquired'])
        self.assertEqual(result['active_attempt_id'], other['attempt']['attempt_id'])
        self.assertTrue(result['recovery_required'])
        self.assertEqual(journal.get_status(self.state)['active_lock']['attempt_id'], other['attempt']['attempt_id'])

    def test_wrong_owner_cannot_release_recovery_lease(self):
        recovery = self.acquire()
        with self.assertRaises(journal.CollectionLogError):
            self.finish({**recovery, 'owner_token': 'wrong'})
        self.assertEqual(journal.get_status(self.state)['active_lock']['attempt_id'], recovery['attempt']['attempt_id'])

    def test_ordinary_finish_cannot_accept_a_recovery_capture(self):
        recovery = self.acquire()
        with self.assertRaises(journal.CollectionLogError):
            journal.finish_attempt(self.state, recovery['attempt']['attempt_id'], recovery['owner_token'],
                status='complete', run_id=self.run_id, snapshot_path=self.snapshot, data_dir=self.data)
        self.assert_original_preserved()

    def test_failed_publication_keeps_recovery_binding_and_original_failure(self):
        recovery = self.acquire()
        failed = journal.finish_attempt(self.state, recovery['attempt']['attempt_id'], recovery['owner_token'],
                                       status='failed', reason='SYNTHETIC save failure')
        self.assertEqual(failed['attempt']['evidence']['original_attempt_id'], self.original['attempt']['attempt_id'])
        self.assertEqual(failed['attempt']['evidence']['review_binding'], self.binding)
        self.assert_original_preserved()
        with self.assertRaises(journal.CollectionLogError):
            self.finish(recovery)

    def test_original_window_and_bad_run_evidence_rejected(self):
        recovery = self.acquire()
        good = journal._run_evidence(self.data, self.run_id, self.snapshot)
        for bad in ({'observed_from': '2026-10-03T23:59:00Z'}, {'observed_to': '2026-10-04T00:07:00Z'},
                    {'shop_id': 'shop_' + 'f' * 24}, {'snapshot_sha256': '0' * 64}, {'status': 'partial'}):
            with self.subTest(bad=bad), patch.object(journal, '_run_evidence', return_value={**good, **bad}):
                with self.assertRaises(journal.CollectionLogError):
                    self.finish(recovery)
        self.assert_original_preserved()

    def test_source_changed_after_run_validation_cannot_finish(self):
        recovery = self.acquire()
        good = journal._run_evidence(self.data, self.run_id, self.snapshot)
        self.snapshot.write_bytes(self.snapshot.read_bytes() + b'\n')
        with patch.object(journal, '_run_evidence', return_value=good):
            with self.assertRaises(journal.CollectionLogError):
                self.finish(recovery)

    def test_journal_backup_restores_running_recovery_binding_and_lock(self):
        recovery = self.acquire()
        output = self.root / 'journal_backup'
        manifest = journal.backup_journal(self.state, output)
        self.assertTrue(manifest['restore_verification']['ok'])
        restored = journal.get_status(output)
        self.assertEqual(restored['active_lock']['attempt_id'], recovery['attempt']['attempt_id'])
        self.assertEqual(next(a for a in restored['attempts'] if a['attempt_id'] == recovery['attempt']['attempt_id'])['evidence']['review_binding'], self.binding)
        self.assert_original_preserved()
