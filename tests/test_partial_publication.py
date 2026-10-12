"""Publication-only authorization fixtures; never opens a real browser/store."""
import hashlib
import json
from pathlib import Path
import unittest

from scripts import release_daily as daily
from tests import test_release_snapshot as fixture


class PartialPublicationTests(unittest.TestCase):
    def setUp(self):
        fixture.ReleaseTests.setUp(self)
        self.make_capture(partial=True)
        self.collection_id = 'collect_' + 'c' * 32
        self.directory = self.project / 'state/local_collection' / self.collection_id
        fixture.write(self.directory / 'request.json', {'kind': 'shop', 'directory': str(self.directory),
            'project': str(self.project), 'capture': {key: self.job[key]
                for key in ('job_id', 'session_directory', 'session_options')}})
        fixture.write(self.directory.parent / 'settings.json', {'version': 1, 'jobs': [{
            'id': self.collection_id, 'kind': 'shop', 'shop_id': self.job['shop_id'],
            'status': 'manual_review', 'capture_job_id': self.job['job_id'],
            'reason': 'synthetic_interrupted', 'capture_lock_released': True}]})
        fixture.project_call(self.project,
            'from pdd_monitor.capture_control import abandon;print(json.dumps(abandon(project,payload,"synthetic_interrupted")))',
            self.job['job_id'])
        self.original = self.original_attempt()
        self.source_bytes = {p.relative_to(self.capture).as_posix(): p.read_bytes()
                             for p in self.capture.rglob('*') if p.is_file()}
        self.original_job = (self.project / 'state/capture_jobs' / self.job['job_id'] / 'job.json').read_bytes()
        self.settings_before = (self.directory.parent / 'settings.json').read_bytes()

    def make_capture(self, partial=False):
        fixture.ReleaseTests.make_capture(self, partial)

    def original_attempt(self):
        return fixture.project_call(self.project,
            'from pdd_monitor import collection_log as log;from contextlib import closing;'
            'c=log._connect(project/"state/collection_attempts");'
            'r=dict(c.execute("SELECT * FROM attempts WHERE attempt_id=?",(payload,)).fetchone());'
            'r["events"]=[dict(x) for x in c.execute("SELECT * FROM events WHERE attempt_id=? ORDER BY event_id",(payload,))];'
            'c.close();print(json.dumps(r))', self.job['attempt_id'])

    def begin(self, **changes):
        args = {'collection_job_id': self.collection_id, 'snapshot_sha256': self.sha,
                'review_note': 'User explicitly requested existing partial cards only', 'confirm': True}
        args.update(changes)
        return fixture.project_call(self.project,
            'from pdd_monitor.partial_publication import begin;print(json.dumps(begin(project,payload["id"],**payload["args"])))',
            {'id': self.job['job_id'], 'args': args})

    def status(self):
        return fixture.project_call(self.project,
            'from pdd_monitor.partial_publication import status;print(json.dumps(status(project,payload)))', self.job['job_id'])

    def authority_path(self, name='partial_publication.json'):
        return self.project / 'state/capture_jobs' / self.job['job_id'] / name

    def assert_original_unchanged(self):
        self.assertEqual(self.original, self.original_attempt())
        self.assertEqual(self.source_bytes, {p.relative_to(self.capture).as_posix(): p.read_bytes()
                                          for p in self.capture.rglob('*') if p.is_file()})
        self.assertEqual(self.original_job, (self.authority_path().parent / 'job.json').read_bytes())
        self.assertEqual(self.settings_before, (self.directory.parent / 'settings.json').read_bytes())

    def test_explicit_partial_release_uses_new_authority_and_existing_daily_pipeline(self):
        before, protected = daily.row_baseline(self.project), daily.public_state(self.project)
        first = self.begin()
        self.assertEqual('running', first['journal_status'])
        self.assertEqual('failed', first['original_journal_status'])
        self.assertFalse(first['accepted_into_history'])
        self.assertFalse(first['website_collection_performed'])
        self.assertNotEqual(self.job['attempt_id'], first['partial_publication']['publication_attempt_id'])
        prepared = daily.prepare(self.project, self.snapshot, self.sha, self.job['shop_id'], self.workspace)
        self.assertEqual('partial', prepared['snapshot_status'])
        self.assertEqual('preflight_passed', daily.apply(self.workspace, self.job['job_id'])['status'])
        result = daily.apply(self.workspace, self.job['job_id'], execute=True)
        self.assertEqual('finished', result['status'])
        self.assertEqual('partial', result['snapshot_status'])
        self.assertEqual(2, result['new_run']['cards'])
        self.assertFalse(result['new_run']['end_boundary_observed'])
        self.assertEqual('partial', result['journal']['journal_status'])
        self.assertTrue(result['journal']['accepted_into_history'])
        self.assertEqual('failed', result['journal']['original_journal_status'])
        self.assertTrue(all(daily.helpers.preserved(before, daily.row_baseline(self.project)).values()))
        self.assertEqual(protected, daily.public_state(self.project))
        self.assert_original_unchanged()
        hashes = daily.db_hashes(self.project)
        authority = self.authority_path().read_bytes()
        again = self.begin()
        self.assertEqual(result['run_id'], again['run_id'])
        self.assertEqual(authority, self.authority_path().read_bytes())
        self.assertEqual('already_finished', daily.apply(self.workspace, self.job['job_id'], execute=True)['status'])
        self.assertEqual(hashes, daily.db_hashes(self.project))
        journal = fixture.project_call(self.project,
            'from pdd_monitor.collection_log import get_status;print(json.dumps(get_status(project/"state/collection_attempts")))')
        self.assertIsNone(journal['active_lock'])
        self.assertEqual(1, sum(row['trigger_kind'] == 'manual_partial_publication' for row in journal['attempts']))

    def test_absent_confirmation_wrong_sha_or_local_scope_cannot_create_authority(self):
        before = daily.db_hashes(self.project)
        for changes in ({'confirm': False}, {'confirm': 1}, {'snapshot_sha256': '0' * 64},
                        {'collection_job_id': 'collect_' + 'd' * 32}, {'review_note': ' '}):
            with self.subTest(changes=changes), self.assertRaises(AssertionError):
                self.begin(**changes)
        self.assertFalse(self.authority_path().exists())
        self.assertEqual(before, daily.db_hashes(self.project))
        self.assert_original_unchanged()

    def test_request_real_shape_explicit_conflicts_are_rejected(self):
        original = json.loads((self.directory / 'request.json').read_text(encoding='utf-8'))
        for key, value in (('shop_id', 'shop_' + 'f' * 24), ('attempt_id', 'attempt_' + 'f' * 32),
                           ('session_directory', str(self.project / 'sources/other'))):
            request = json.loads(json.dumps(original))
            request['capture'][key] = value
            fixture.write(self.directory / 'request.json', request)
            with self.subTest(key=key), self.assertRaises(AssertionError):
                self.begin()
        fixture.write(self.directory / 'request.json', original)
        self.assertFalse(self.authority_path().exists())

    def test_active_other_lease_cannot_be_stolen(self):
        other = fixture.project_call(self.project,
            'from pdd_monitor.collection_log import begin_attempt;print(json.dumps(begin_attempt(project/"state/collection_attempts",trigger_kind="manual",shop_id=payload)))',
            self.job['shop_id'])
        with self.assertRaises(AssertionError):
            self.begin()
        journal = fixture.project_call(self.project,
            'from pdd_monitor.collection_log import get_status;print(json.dumps(get_status(project/"state/collection_attempts")))')
        self.assertEqual(other['attempt']['attempt_id'], journal['active_lock']['attempt_id'])
        self.assertFalse(self.authority_path().exists())
        self.assert_original_unchanged()

    def test_actual_flat_job_and_large_request_policy_preflight_and_status_are_bounded(self):
        request_path = self.directory / 'request.json'
        request = json.loads(request_path.read_text(encoding='utf-8'))
        request['image_policy'] = {'skip_urls': ['https://example.invalid/' + 'a' * 70] * 6000}
        fixture.write(request_path, request)
        self.assertGreater(request_path.stat().st_size, 497379)
        request_before = request_path.read_bytes()
        before = daily.db_hashes(self.project)
        result = fixture.project_call(self.project,
            'from pdd_monitor.partial_publication import eligibility;print(json.dumps(eligibility(project,payload["id"],**payload["args"])))',
            {'id': self.job['job_id'], 'args': {'collection_job_id': self.collection_id, 'snapshot_sha256': self.sha}})
        self.assertTrue(result['eligible'])
        self.assertFalse(result['publication_authority_granted'])
        self.assertFalse(self.authority_path().exists())
        self.assertEqual(before, daily.db_hashes(self.project))
        self.assertEqual(request_before, request_path.read_bytes())
        self.begin()
        result = fixture.project_call(self.project,
            'from unittest.mock import patch;from pdd_monitor.partial_publication import status;'
            'p=patch("pdd_monitor.partial_publication._request",side_effect=AssertionError("no large policy deserialize on poll"));'
            'p.start();v=status(project,payload);p.stop();print(json.dumps(v))', self.job['job_id'])
        self.assertEqual(2, result['partial_publication']['captured_card_count'])
        self.assertEqual(request_before, request_path.read_bytes())

    def test_flat_and_nested_release_metadata_conflict_refuses(self):
        path = self.directory.parent / 'settings.json'
        original = json.loads(path.read_text(encoding='utf-8'))
        conflicted = json.loads(json.dumps(original))
        conflicted['jobs'][0]['result'] = {'capture_job_id': self.job['job_id'], 'capture_lock_released': False}
        fixture.write(path, conflicted)
        with self.assertRaises(AssertionError):
            self.begin()
        fixture.write(path, original)
        self.assertFalse(self.authority_path().exists())

    def test_partial_authority_cannot_finish_with_existing_complete_run(self):
        self.begin()
        authority = json.loads(self.authority_path().read_text(encoding='utf-8'))
        owner = json.loads(self.authority_path('partial_publication_owner.private.json').read_text(encoding='utf-8'))
        complete_path = self.old_sources / 'old901.json'
        complete_run = 'run_' + hashlib.sha256(complete_path.read_bytes()).hexdigest()[:24]
        with self.assertRaises(AssertionError):
            fixture.project_call(self.project,
                'from pdd_monitor.collection_log import finish_partial_publication;print(json.dumps(finish_partial_publication(project/"state/collection_attempts",payload["id"],payload["token"],original_attempt_id=payload["original"],run_id=payload["run"],snapshot_path=payload["snapshot"],data_dir=project/"data")))',
                {'id': authority['publication_attempt_id'], 'token': owner['owner_token'],
                 'original': self.job['attempt_id'], 'run': complete_run, 'snapshot': str(complete_path)})
        self.assertFalse(self.status()['accepted_into_history'])
        self.assert_original_unchanged()

    def test_running_authority_is_idempotent_but_changed_confirmation_is_not(self):
        first = self.begin()
        self.assertEqual(first['partial_publication'], self.begin()['partial_publication'])
        with self.assertRaises(AssertionError):
            self.begin(review_note='Different approval')
        self.assert_original_unchanged()

    def test_public_status_reads_only_small_receipts_without_source_replay_or_private_token(self):
        self.begin()
        result = fixture.project_call(self.project,
            'from unittest.mock import patch;from pdd_monitor.partial_publication import status;'
            'p=patch("pdd_monitor.capture_integrity.verify_capture",side_effect=AssertionError("no replay"));p.start();'
            'v=status(project,payload);p.stop();print(json.dumps(v))', self.job['job_id'])
        self.assertEqual(self.collection_id, result['partial_publication']['local_collection_job_id'])
        self.assertEqual(2, result['partial_publication']['captured_card_count'])
        self.assertEqual(self.sha, result['partial_publication']['snapshot_sha256'])
        self.assertNotIn('owner_token', json.dumps(result))
        self.assert_original_unchanged()

    def test_receipt_mutation_or_wrong_owner_cannot_finish(self):
        self.begin()
        owner_path = self.authority_path('partial_publication_owner.private.json')
        owner = json.loads(owner_path.read_text(encoding='utf-8'))
        owner['owner_token'] = 'wrong-token'
        fixture.write(owner_path, owner)
        with self.assertRaises(AssertionError):
            self.begin()
        self.assertFalse(self.status()['accepted_into_history'])
        self.assert_original_unchanged()

    def test_authorized_request_or_session_changed_public_status_refuses(self):
        self.begin()
        request_path = self.directory / 'request.json'
        original = request_path.read_bytes()
        request = json.loads(original)
        request['extra_public_marker'] = True
        fixture.write(request_path, request)
        with self.assertRaises(AssertionError):
            self.status()
        request_path.write_bytes(original)
        session_path = self.capture / 'session.json'
        original = session_path.read_bytes()
        session = json.loads(original)
        session['operation'] = {'kind': 'step'}
        fixture.write(session_path, session)
        with self.assertRaises(AssertionError):
            self.status()
        session_path.write_bytes(original)
        self.assert_original_unchanged()

    def test_ordinary_finish_cannot_claim_new_authority_as_complete_or_partial(self):
        self.begin()
        authority = json.loads(self.authority_path().read_text(encoding='utf-8'))
        owner = json.loads(self.authority_path('partial_publication_owner.private.json').read_text(encoding='utf-8'))
        imported = fixture.project_call(self.project,
            'from pdd_monitor.store import import_snapshot;print(json.dumps(import_snapshot(project/"data",payload)))', str(self.snapshot))
        for status in ('complete', 'partial'):
            with self.subTest(status=status), self.assertRaises(AssertionError):
                fixture.project_call(self.project,
                    'from pdd_monitor.collection_log import finish_attempt;print(json.dumps(finish_attempt(project/"state/collection_attempts",payload["id"],payload["token"],status=payload["status"],run_id=payload["run"],snapshot_path=payload["snapshot"],data_dir=project/"data",reason="synthetic_interrupted")))',
                    {'id': authority['publication_attempt_id'], 'token': owner['owner_token'], 'status': status,
                     'run': imported['run_id'], 'snapshot': str(self.snapshot)})
        self.assertEqual('running', self.status()['journal_status'])
        self.assertFalse(self.status()['accepted_into_history'])
        self.assert_original_unchanged()


if __name__ == '__main__':
    unittest.main()
