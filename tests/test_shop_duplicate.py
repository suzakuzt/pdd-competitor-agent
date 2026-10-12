"""Disposable duplicate guard evidence; no production writes or collection."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor.collection_service import CollectionService, atomic
from pdd_monitor.competitor_registry import _target, register_target
from pdd_monitor.competitor_service import CompetitorService, _read_runs
from pdd_monitor.shop_duplicate import check_shop_duplicate, read_registration_requests
from pdd_monitor.shop_run_summary import read_run_summaries
from pdd_monitor.store import import_snapshot
from tests.test_competitor_intake_projection import IntakeProjectionTests, NAME

URL = 'https://mobile.yangkeduo.com/mall_page.html?mall_id=101'
SHARE = 'https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_DUPLICATE'


def files(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and p.suffix in ('.json', '.sqlite3')
            and p.name != 'data.json'}


class DuplicateFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pdd_duplicate_SYNTHETIC_')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.calls = []
        self.service = CollectionService(self.root, runner=lambda *_: self.calls.append('browser'),
            publisher=lambda *_: self.calls.append('publish'), autostart=False,
            clock=lambda: datetime(2026, 10, 11, 15, tzinfo=timezone.utc))

    def target(self, name='合成同名店', url=URL):
        return register_target(self.root, name, url)['target']

    def read(self, payload):
        before = files(self.root)
        code, result = self.service.check_duplicate(payload)
        self.assertEqual(code, 200)
        self.assertEqual(before, files(self.root))
        self.assertEqual(self.calls, [])
        return result

    def capture(self, mall=101, hour=1, count=2, status='complete'):
        stamp = f'2026-10-11T{hour:02d}:00:00Z'
        value = {'synthetic': True, 'shopName': '合成同名店',
            'sourceUrl': URL.replace('101', str(mall)), 'observedFrom': stamp, 'observedTo': stamp,
            'status': status, 'endBoundaryObserved': status == 'complete', 'rows': [
                {'viewOrder': i + 1, 'title': f'SYNTHETIC 卡{i}', 'salesRaw': '已拼11件',
                 'priceRaw': '券后¥4.5', 'imageUrl': f'https://example.invalid/{i}.png',
                 'observedAt': stamp, 'observedAtPrecision': 'batch_read'} for i in range(count)]}
        file = self.root / f'fixture_{mall}_{hour}.json'
        file.write_text(json.dumps(value), encoding='utf-8')
        return import_snapshot(self.root / 'data', file)

class DuplicateGuardTests(DuplicateFixture):
    def test_stable_identity_tracking_changes_reuse_existing_without_write(self):
        row = self.target()
        result = self.read({'name': '用户新输入名', 'url': URL + '&utm_source=other'})
        self.assertEqual(result['result'], 'existing')
        self.assertEqual(result['match_basis'], 'typed_identity')
        self.assertTrue(result['identity_verified'])
        self.assertEqual(len(result['matches']), 1)
        match = result['matches'][0]
        self.assertEqual(match['shop_id'], row['shop_id'])
        self.assertIsNone(match['latest_complete_cards'])
        self.assertEqual(match['history_count'], 0)
        self.assertFalse(match['registration_pending'])
        self.assertFalse((self.root / 'data').exists())

    def test_same_name_distinct_identity_is_conflict_not_duplicate(self):
        first = self.target()
        second = self.target(url=URL.replace('101', '202'))
        result = self.read({'name': first['display_name']})
        self.assertEqual(result['result'], 'name_conflict')
        self.assertFalse(result['duplicate'])
        self.assertEqual({m['shop_id'] for m in result['matches']}, {first['shop_id'], second['shop_id']})
        result = self.read({'name': first['display_name'], 'url': URL.replace('101', '303')})
        self.assertEqual(result['result'], 'name_conflict')
        self.assertEqual(self.read({'url': URL})['match_count'], 1)

    def test_original_nullable_url_name_only_payload_remains_read_only(self):
        first = self.target()
        result = self.read({'name': first['display_name'], 'url': None})
        self.assertEqual(result['result'], 'name_conflict')
        self.assertFalse(result['duplicate'])
        self.assertEqual(result['matches'][0]['shop_id'], first['shop_id'])
        self.assertEqual(self.read({'name': '未登记店', 'url': None})['result'], 'needs_identity')

    def test_explicit_target_scope_keeps_requested_verified_alias_without_changing_other_scopes(self):
        target = self.target()
        share = _target('同店分享入口', SHARE)
        share.update(shop_id=target['shop_id'], resolved_target_id=target['target_id'],
                     resolved_source_url=URL, verification_status='verified', identity_status='stable_url',
                     identity_kind=target['identity_kind'], stable_identifier=target['stable_identifier'])
        directory = self.service.shop_directory()
        directory['targets'].insert(0, share)
        before = deepcopy(directory)
        result = check_shop_duplicate(directory, {'target_id': target['target_id']})
        self.assertEqual(result['result'], 'existing')
        self.assertTrue(result['identity_verified'])
        self.assertEqual(result['match_count'], 1)
        self.assertEqual(result['matches'][0]['target_id'], target['target_id'])
        self.assertEqual(result['matches'][0]['shop_id'], target['shop_id'])
        self.assertEqual(check_shop_duplicate(directory, {'shop_id': target['shop_id']})['matches'][0]['target_id'], share['target_id'])
        self.assertEqual(check_shop_duplicate(directory, {'url': URL})['matches'][0]['target_id'], share['target_id'])
        self.assertEqual(directory, before)

    def test_unknown_share_only_exact_normalized_source_matches(self):
        self.target(url=SHARE + '&utm_source=a')
        exact = self.read({'url': SHARE + '&utm_source=a'})
        self.assertEqual(exact['result'], 'existing')
        self.assertEqual(exact['match_basis'], 'exact_source')
        self.assertFalse(exact['identity_verified'])
        ordered = self.read({'url': 'https://mobile.yangkeduo.com/mall_page.html?utm_source=a&ps=SYNTHETIC_DUPLICATE#ignored'})
        self.assertEqual(ordered['result'], 'existing')
        other = self.read({'url': SHARE + '&utm_source=b'})
        self.assertEqual(other['result'], 'needs_identity')
        self.assertEqual(other['matches'], [])

    def test_typed_hash_collision_is_identity_conflict(self):
        first = self.target()
        result = self.read({'url': URL.replace('mall_id', 'mall_sn')})
        self.assertEqual(result['result'], 'identity_conflict')
        self.assertFalse(result['duplicate'])
        self.assertFalse(result['identity_verified'])
        directory = self.service.shop_directory()
        other = _target('合成同名店', URL.replace('mall_id', 'mall_sn'))
        directory['targets'].append(other)
        self.assertEqual(check_shop_duplicate(directory, {'shop_id': first['shop_id']})['result'], 'identity_conflict')

    def test_complete_reference_and_history_do_not_use_newer_partial_or_other_shop(self):
        first = self.target()
        self.capture(count=2)
        self.capture(hour=2, count=1, status='partial')
        self.capture(mall=202, hour=3, count=3)
        result = self.read({'shop_id': first['shop_id']})
        match = result['matches'][0]
        self.assertEqual(match['latest_complete_cards'], 2)
        self.assertEqual(match['latest_complete_at'], '2026-10-11T01:00:00Z')
        self.assertEqual(match['history_count'], 2)

    def test_partial_only_has_no_complete_card_count(self):
        first = self.target()
        self.capture(status='partial')
        match = self.read({'shop_id': first['shop_id']})['matches'][0]
        self.assertIsNone(match['latest_complete_cards'])
        self.assertIsNone(match['latest_complete_at'])
        self.assertEqual(match['history_count'], 1)

    def test_partial_reference_fallback_never_becomes_latest_complete(self):
        target = self.target()
        directory = self.service.shop_directory()
        directory['targets'][0].update(reference_run_id='run_SYNTHETIC_PARTIAL',
             reference_status='partial', reference_end_boundary_observed=False,
             reference_row_count=22, reference_observed_to='2026-10-11T14:00:00Z', run_count=3)
        before = deepcopy(directory)
        match = check_shop_duplicate(directory, {'shop_id': target['shop_id']})['matches'][0]
        self.assertIsNone(match['latest_complete_at'])
        self.assertIsNone(match['latest_complete_cards'])
        self.assertEqual(match['history_count'], 3)
        directory['targets'][0]['reference_status'] = 'complete'
        self.assertIsNone(check_shop_duplicate(directory, {'shop_id': target['shop_id']})['matches'][0]['latest_complete_cards'])
        directory['targets'][0]['reference_status'] = 'partial'
        self.assertEqual(directory, before)

    def test_public_fields_whitelist_omits_source_paths_tokens_and_full_payload(self):
        first = self.target()
        job = {'id': 'collect_' + 'a' * 32, 'shop_id': first['shop_id'], 'kind': 'shop',
            'status': 'running', 'url': URL, 'token': 'SYNTHETIC_PRIVATE_TOKEN',
            'directory': 'C:/PRIVATE', 'snapshot': {'huge': True}}
        self.service.state['jobs'].append(job)
        result = self.read({'shop_id': first['shop_id']})
        rendered = json.dumps(result)
        for forbidden in ('SYNTHETIC_PRIVATE_TOKEN', 'C:/PRIVATE', 'source_url', 'snapshot', 'mall_page'):
            self.assertNotIn(forbidden, rendered)
        self.assertEqual(result['matches'][0]['active_job'], {'id': job['id'], 'status': 'running', 'kind': 'shop'})

    def test_host_open_failed_task_remains_bound_to_same_shop(self):
        first = self.target()
        self.service.state['jobs'].extend([
            {'id': 'collect_' + 'a' * 32, 'shop_id': first['shop_id'], 'kind': 'shop',
             'status': 'failed', 'host_attempt_open': True},
            {'id': 'collect_' + 'b' * 32, 'shop_id': _target(None, URL.replace('101','202'))['shop_id'],
             'kind': 'shop', 'status': 'running'}])
        match = self.read({'shop_id': first['shop_id']})['matches'][0]
        self.assertEqual(match['active_job']['id'], 'collect_' + 'a' * 32)
        self.assertEqual(match['active_job']['status'], 'failed')

    def test_pending_onboarding_does_not_become_registered_or_start(self):
        candidate = _target('新店', SHARE)
        self.service.state.setdefault('onboardings', []).append({'id': 'onboard_' + 'a' * 32,
            'target_id': candidate['target_id'], 'original_url': SHARE, 'status': 'queued',
            'mode': 'identity_only', 'stage': 'waiting_maintenance',
            'pending_registration': {'name': '新店', 'url': SHARE}})
        result = self.read({'name': '新店', 'url': SHARE})
        self.assertEqual(result['result'], 'existing')
        self.assertTrue(result['matches'][0]['registration_pending'])
        self.assertEqual(result['matches'][0]['active_job']['id'], 'onboard_' + 'a' * 32)
        self.assertFalse((self.root / 'state/competitors/targets').exists())

    def test_pending_registration_read_preserves_running_and_request_bytes(self):
        candidate = _target('新店', URL)
        path = self.root / 'state/local_collection/registrations' / ('intake_' + 'a' * 32 + '.json')
        value = {'job_id': path.stem, 'status': 'running', '_operation': 'register',
            '_payload': {'name': '新店', 'url': URL}, 'receipt': {'target_id': candidate['target_id']}}
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(value), encoding='utf-8')
        before = path.read_bytes()
        result = self.read({'url': URL + '&track=b'})
        self.assertEqual(result['result'], 'existing')
        self.assertTrue(result['matches'][0]['registration_pending'])
        self.assertEqual(result['matches'][0]['active_job']['status'], 'running')
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.root / 'state/competitors/targets').exists())

    def test_registered_target_pending_tracking_reports_only_original_task(self):
        target = self.target()
        path = self.root / 'state/local_collection/registrations' / ('intake_' + 'c' * 32 + '.json')
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'job_id': path.stem, 'status': 'queued', '_operation': 'tracking',
            '_payload': {'target_id': target['target_id'], 'status': 'enabled', 'expected_revision': 0},
            'receipt': {'target_id': target['target_id']}}), encoding='utf-8')
        match = self.read({'shop_id': target['shop_id']})['matches'][0]
        self.assertFalse(match['registration_pending'])
        self.assertEqual(match['active_job']['id'], path.stem)
        self.assertEqual(match['active_job']['kind'], 'registration')

    def test_pending_registration_receipt_scope_mismatch_fails_closed(self):
        path = self.root / 'state/local_collection/registrations' / ('intake_' + 'a' * 32 + '.json')
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'job_id': path.stem, 'status': 'queued', '_operation': 'register',
            '_payload': {'name': '新店', 'url': URL}, 'receipt': {'target_id': 'target_' + 'b' * 24}}), encoding='utf-8')
        before = files(self.root)
        with self.assertRaises(ValueError):
            self.service.check_duplicate({'url': URL})
        self.assertEqual(before, files(self.root))

    def test_intake_verified_binding_reuses_existing_typed_store_and_invalid_receipt_does_not(self):
        pending = self.target('USER ENTERED NAME', SHARE)
        stable = self.target(NAME)
        fixture = SimpleNamespace(root=self.root, stable=stable)
        paths = IntakeProjectionTests.receipt(fixture, original=SHARE)
        result = self.read({'url': SHARE})
        self.assertEqual(result['match_basis'], 'verified_intake')
        self.assertTrue(result['identity_verified'])
        self.assertEqual(result['matches'][0]['shop_id'], stable['shop_id'])
        self.assertEqual(self.read({'url': URL})['match_count'], 1)
        paths[1].write_bytes(paths[1].read_bytes() + b' ')
        invalid = self.read({'target_id': pending['target_id']})
        self.assertEqual(invalid['result'], 'identity_conflict')
        self.assertFalse(invalid['identity_verified'])

    def test_deleted_target_stays_existing_and_no_restore(self):
        row = self.target()
        directory = self.service.shop_directory()
        directory['targets'][0]['is_deleted'] = True
        result = check_shop_duplicate(directory, {'shop_id': row['shop_id']})
        self.assertEqual(result['result'], 'existing')
        self.assertTrue(result['matches'][0]['deleted'])

    def ready_row(self, target, suffix='d'):
        return {'id': 'onboard_' + suffix * 32, 'target_id': target['target_id'],
                'resolved_target_id': target['target_id'], 'shop_id': target['shop_id'],
                'shop_name': target['display_name'], 'status': 'ready', 'stage': 'ready',
                'identified_at': '2026-10-11T14:00:00Z'}

    def test_unique_ready_first_collection_has_exact_original_onboarding_id(self):
        target = self.target()
        ready = self.ready_row(target)
        self.service.state['onboardings'] = [ready]
        match = self.read({'shop_id': target['shop_id']})['matches'][0]
        self.assertEqual(match['ready_onboarding_id'], ready['id'])
        self.assertEqual(match['history_count'], 0)
        self.assertIsNone(match['active_job'])
        self.service.state['jobs'].append({'id': 'collect_' + 'f' * 32, 'kind': 'shop',
                                          'shop_id': target['shop_id'], 'status': 'queued'})
        active = self.read({'shop_id': target['shop_id']})['matches'][0]
        self.assertNotIn('ready_onboarding_id', active)
        self.assertEqual(active['active_job']['id'], 'collect_' + 'f' * 32)

    def test_wrong_shop_and_ambiguous_alias_ready_do_not_choose_default(self):
        target = self.target()
        wrong = self.ready_row(target)
        wrong['shop_id'] = _target(None, URL.replace('101','202'))['shop_id']
        directory = self.service.shop_directory()
        result = check_shop_duplicate(directory, {'shop_id': target['shop_id']}, onboardings=[wrong])
        self.assertNotIn('ready_onboarding_id', result['matches'][0])
        share = _target('同店分享入口', SHARE)
        share.update(shop_id=target['shop_id'], resolved_target_id=target['target_id'],
                     resolved_source_url=URL, verification_status='verified', identity_status='stable_url',
                     identity_kind=target['identity_kind'], stable_identifier=target['stable_identifier'], run_count=0)
        directory['targets'].append(share)
        first = self.ready_row(target)
        second = {**self.ready_row(target,'e'), 'target_id': share['target_id']}
        result = check_shop_duplicate(directory, {'shop_id': target['shop_id']}, onboardings=[first,second])
        self.assertNotIn('ready_onboarding_id', result['matches'][0])

    def test_ready_evidence_read_preserves_raw_state_and_cannot_replace_failed_latest_or_history(self):
        target = self.target()
        ready = self.ready_row(target)
        self.service.state['onboardings'] = [ready]
        before = deepcopy(self.service.state)
        self.read({'target_id': target['target_id']})
        self.assertEqual(self.service.state, before)
        self.service.state['onboardings'].append({**ready, 'id': 'onboard_' + 'e' * 32,
                                                'status': 'failed', 'stage': 'finished'})
        match = self.read({'shop_id': target['shop_id']})['matches'][0]
        self.assertNotIn('ready_onboarding_id', match)
        directory = self.service.shop_directory()
        directory['targets'][0]['run_count'] = 1
        match = check_shop_duplicate(directory, {'shop_id': target['shop_id']}, onboardings=[ready])['matches'][0]
        self.assertNotIn('ready_onboarding_id', match)

    def test_zero_complete_count_is_distinct_from_missing_reference(self):
        row = self.target()
        directory = self.service.shop_directory()
        target = directory['targets'][0]
        target.update(reference_run_id='run_SYNTHETIC', reference_row_count=0,
                      reference_observed_to='2026-10-11T01:00:00Z', reference_status='complete',
                      reference_end_boundary_observed=True, run_count=1)
        summary = check_shop_duplicate(directory, {'shop_id': row['shop_id']})['matches'][0]
        self.assertEqual(summary['latest_complete_cards'], 0)
        self.assertEqual(summary['history_count'], 1)

    def test_custom_category_is_taken_from_original_management_catalog(self):
        row = self.target()
        directory = self.service.shop_directory()
        directory['targets'][0]['shop_category'] = 'category_' + 'a' * 24
        directory['shop_categories'].append({'id': 'category_' + 'a' * 24, 'label': '二次元'})
        summary = check_shop_duplicate(directory, {'shop_id': row['shop_id']})['matches'][0]
        self.assertEqual(summary['category'], '二次元')

    def test_input_scopes_and_credentials_are_rejected_before_directory_read(self):
        invalid = [{}, [], {'shop_id': 'bad'}, {'target_id': 'bad'},
            {'shop_id': 'shop_' + 'a' * 24, 'url': URL}, {'name': 'x', 'command': 'anything'},
            {'url': 'https://u:p@mobile.yangkeduo.com/mall_page.html?mall_id=101'},
            {'url': 'https://mobile.yangkeduo.com/goods.html?goods_id=1'},
            {'url': 'https://example.invalid/?mall_id=101'}, {'name': 1}, {'url': ''},
            {'name': 'x\ncode'}, {'url': URL + '%0a'}, {'url': None},
            {'name': '', 'url': None}, {'name': '  ', 'url': None}, {'name': 1, 'url': None}]
        with patch.object(self.service, 'shop_directory', side_effect=AssertionError('should not read')):
            for payload in invalid:
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    self.service.check_duplicate(payload)
        self.assertEqual(self.calls, [])

    def test_new_identity_and_empty_scope_do_not_pick_current_page(self):
        self.target()
        result = self.read({'url': URL.replace('101','202')})
        self.assertEqual(result['result'], 'new')
        self.assertEqual(result['matches'], [])
        unknown = self.read({'name': '未登记店'})
        self.assertEqual(unknown['result'], 'needs_identity')
        self.assertEqual(unknown['matches'], [])

    def test_projection_bounded_to_twenty_conflict_candidates(self):
        rows = [_target('同名', URL.replace('101', str(i + 1))) for i in range(23)]
        result = check_shop_duplicate({'targets': rows, 'shop_categories': []}, {'name': '同名'})
        self.assertEqual(result['result'], 'name_conflict')
        self.assertEqual(len(result['matches']), 20)
        self.assertEqual(result['match_count'], 23)
        self.assertTrue(result['truncated'])


class RunSummaryTests(DuplicateFixture):
    def test_sparse_large_dashboard_is_never_read_and_paired_db_bytes_unchanged(self):
        first = self.target()
        self.capture()
        file = self.root / 'dashboard/src/data.json'
        file.parent.mkdir(parents=True)
        with file.open('wb') as stream:
            stream.write(b'NOT_JSON_DO_NOT_READ')
            stream.seek(647422752)
            stream.write(b'X')
        self.assertGreater(file.stat().st_size, 256 * 1024 * 1024)
        before = files(self.root)
        original = Path.read_bytes
        original_text = Path.read_text
        def deny_bytes(path, *args, **kwargs):
            if path == file:
                raise AssertionError('dashboard snapshot must not be read')
            return original(path, *args, **kwargs)
        def deny_text(path, *args, **kwargs):
            if path == file:
                raise AssertionError('dashboard snapshot must not be read')
            return original_text(path, *args, **kwargs)
        with patch.object(Path, 'read_bytes', deny_bytes), patch.object(Path, 'read_text', deny_text):
            runs = read_run_summaries(self.root)
            self.assertEqual(_read_runs(self.root), runs)
            self.assertEqual(self.service.shop_directory()['targets'][0]['reference_row_count'], 2)
            self.assertEqual(self.service.check_duplicate({'shop_id': first['shop_id']})[1]['matches'][0]['latest_complete_cards'], 2)
            registry = CompetitorService(self.root, lambda *_: self.calls.append('publish'), autostart=False)
            self.assertEqual(registry._runs(), runs)
        self.assertEqual(before, files(self.root))
        self.assertEqual(self.calls, [])
        self.assertNotIn('snapshot_bytes', runs[0])
        self.assertNotIn('snapshot_json', runs[0])

    def test_run_summary_sql_only_selected_metadata_and_counts(self):
        self.target()
        self.capture()
        from pdd_monitor.shop_run_summary import _connect_readonly as original
        traces = []
        def traced(data):
            conn = original(data)
            conn.set_trace_callback(traces.append)
            return conn
        with patch('pdd_monitor.shop_run_summary._connect_readonly', side_effect=traced):
            rows = read_run_summaries(self.root)
        sql = '\n'.join(traces).lower()
        self.assertNotIn('snapshot_bytes', sql)
        self.assertNotIn('image_blobs', sql)
        self.assertNotIn('select *', sql)
        self.assertIn('json_extract', sql)
        self.assertEqual(rows[0]['snapshot_metadata'], {'sourceUrl': URL})

    def test_projection_matches_original_directory_fixed_sql_semantics(self):
        self.target()
        self.capture()
        self.capture(hour=2, count=1, status='partial')
        self.capture(mall=202, hour=3, count=3)
        from contextlib import closing
        with closing(sqlite3.connect((self.root / 'data/monitor.sqlite3').as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT r.run_id, r.shop_id, r.source_url, r.status,
                       r.observed_from, r.observed_to, r.observed_to_epoch,
                       r.end_boundary_observed,
                       COALESCE(json_extract(r.snapshot_json, '$.shopName'), s.shop_name) AS shop_name,
                       json_extract(r.snapshot_json, '$.sourceUrl') AS snapshot_source,
                       json_extract(r.snapshot_json, '$.shopId') AS snapshot_shop_id,
                       json_extract(r.snapshot_json, '$.mallId') AS snapshot_mall_id,
                       (SELECT count(*) FROM observations o WHERE o.run_id = r.run_id) AS card_count
                FROM runs r JOIN shops s ON s.shop_id = r.shop_id
            """)
            expected = []
            for item in rows:
                run = dict(item)
                run['snapshot_metadata'] = {key: value for key, value in (
                    ('sourceUrl', run.pop('snapshot_source') or run['source_url']),
                    ('shopId', run.pop('snapshot_shop_id')), ('mallId', run.pop('snapshot_mall_id')))
                    if value is not None}
                expected.append(run)
        before = files(self.root)
        self.assertEqual(read_run_summaries(self.root), expected)
        self.assertEqual(before, files(self.root))

    def test_no_pair_initial_registration_is_allowed_without_database_creation(self):
        self.target()
        self.assertEqual(read_run_summaries(self.root), [])
        self.assertEqual(_read_runs(self.root), [])
        self.assertEqual(self.service.shop_directory()['targets'][0]['run_count'], 0)
        self.assertFalse((self.root / 'data').exists())

    def test_one_pair_missing_fails_closed_without_creating_store(self):
        self.target()
        self.capture()
        for missing in ('images.sqlite3', 'monitor.sqlite3'):
            path = self.root / 'data' / missing
            raw = path.read_bytes()
            path.unlink()
            before = files(self.root)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                self.service.check_duplicate({'url': URL})
            self.assertEqual(before, files(self.root))
            self.assertFalse(path.exists())
            path.write_bytes(raw)

    def test_incompatible_schema_fails_closed(self):
        self.target()
        self.capture()
        database = self.root / 'data/images.sqlite3'
        from contextlib import closing
        with closing(sqlite3.connect(database)) as conn:
            conn.execute('PRAGMA user_version = 9')
        before = files(self.root)
        with self.assertRaises(ValueError):
            read_run_summaries(self.root)
        self.assertEqual(before, files(self.root))

    def test_default_provider_can_register_after_large_snapshot_without_reading_snapshot(self):
        self.target()
        self.capture()
        published = []
        registry = CompetitorService(self.root, publisher=lambda *_: (published.append(True) or {'status': 'built'}), autostart=False)
        code, job = registry.start({'name': '新店', 'url': URL.replace('101','202')})
        self.assertEqual(code, 202)
        self.assertEqual(published, [])
        registry._drain_once()
        finished = registry.status(job['job_id'])[1]
        self.assertEqual(finished['status'], 'succeeded')
        self.assertEqual(len(published), 1)
        self.assertEqual(self.calls, [])
