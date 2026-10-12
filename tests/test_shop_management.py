from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pdd_monitor.project_maintenance import MaintenanceBusy, maintenance_lock
from pdd_monitor.shop_management import (ShopDeleted, ShopManagementBusy,
    ShopManagementConflict, apply_shop_management, load_shop_management,
    management_fields_for_shop, require_active_shop, require_active_target, set_shop_management)

SHOP_A = 'shop_' + 'a' * 24
SHOP_B = 'shop_' + 'b' * 24
TARGET_A = 'target_' + '1' * 24
TARGET_B = 'target_' + '2' * 24
SHARE = 'target_' + '3' * 24
AT = datetime(2026, 10, 8, 3, 0, tzinfo=timezone.utc)


def target(target_id=TARGET_A, shop_id=SHOP_A, name='同名店铺'):
    return {'target_id': target_id, 'shop_id': shop_id, 'platform': 'pdd',
            'display_name': name, 'status': 'observed' if shop_id else 'needs_identity',
            'identity_status': 'stable_url' if shop_id else 'unresolved_share_link'}


class ShopManagementTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        self.catalog = [target(), target(TARGET_B, SHOP_B)]

    @property
    def state_path(self):
        return self.project / 'state/competitors/shop_management.json'

    def save(self, operation, *, key=SHOP_A, target_id=TARGET_A, category=None,
             revision=None, catalog=None, active_check=None, at=AT):
        if revision is None:
            revision = load_shop_management(self.project)[0]['revision']
        payload = {'operation': operation, 'management_key': key,
                   'target_id': target_id, 'expected_revision': revision}
        if category is not None:
            payload['shop_category'] = category
        return set_shop_management(self.project, self.catalog if catalog is None else catalog,
                                   payload, active_check=active_check, now=at)

    def rows(self, catalog=None):
        return apply_shop_management(self.project, self.catalog if catalog is None else catalog)

    def test_unclassified_is_default_and_read_never_creates_state(self):
        before = deepcopy(self.catalog)
        state, hashes = load_shop_management(self.project)
        self.assertEqual(state['revision'], 0)
        self.assertEqual(hashes, {})
        for row in self.rows():
            self.assertEqual(row['shop_category'], 'unclassified')
            self.assertFalse(row['is_deleted'])
            self.assertEqual(row['management_revision'], 0)
        require_active_shop(self.project, SHOP_A)
        require_active_target(self.project, TARGET_A, self.catalog)
        self.assertEqual(self.catalog, before)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_manual_category_is_per_stable_shop_and_aliases_share_it(self):
        aliases = self.catalog + [target(SHARE, SHOP_A)]
        receipt = self.save('category', category='new', catalog=aliases)
        self.assertEqual(receipt['management_revision'], 1)
        self.assertEqual([row['shop_category'] for row in self.rows(aliases)],
                         ['new', 'unclassified', 'new'])
        self.save('category', target_id=SHARE, category='old', catalog=aliases)
        self.assertEqual([row['shop_category'] for row in self.rows(aliases)],
                         ['old', 'unclassified', 'old'])
        self.save('category', category='unclassified', catalog=aliases)
        self.assertEqual(self.rows()[0]['shop_category'], 'unclassified')

    def test_delete_retains_every_source_byte_and_receipt_does_not_claim_collection(self):
        files = {'data/monitor.sqlite3': b'original business', 'data/images.sqlite3': b'original images',
                 'sources/original/snapshot.json': b'original capture',
                 'state/trend_decisions/decisions.json': b'original seven day ledger',
                 'state/trend_decisions/nextday_forecasts.json': b'original numerical ledger',
                 'state/new_arrivals/baseline.json': b'original baseline',
                 'state/competitors/targets/existing.json': b'original target'}
        for relative, data in files.items():
            path = self.project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        receipt = self.save('delete')
        self.assertTrue(receipt['is_deleted'])
        for flag in ('history_deleted', 'website_collection_performed',
                     'baseline_changed', 'prediction_ledger_changed'):
            self.assertIs(receipt[flag], False)
        for relative, data in files.items():
            self.assertEqual((self.project / relative).read_bytes(), data)
        self.assertTrue(self.rows()[0]['is_deleted'])
        self.assertFalse(self.rows()[1]['is_deleted'])
        with self.assertRaises(ShopDeleted):
            require_active_shop(self.project, SHOP_A)
        with self.assertRaises(ShopDeleted):
            require_active_target(self.project, TARGET_A, self.catalog)
        require_active_shop(self.project, SHOP_B)

    def test_same_shop_delete_hides_all_verified_aliases(self):
        catalog = self.catalog + [target(SHARE, SHOP_A),
                    {**target('observed_' + SHOP_A, SHOP_A), 'identity_status': 'observed_source'}]
        self.save('delete', catalog=catalog, target_id=SHARE)
        self.assertEqual([row['is_deleted'] for row in self.rows(catalog)], [True, False, True, True])
        with self.assertRaises(ShopDeleted):
            require_active_target(self.project, SHARE, catalog)

    def test_unverified_delete_survives_later_identity_resolution(self):
        pending = self.catalog + [target(SHARE, None)]
        self.save('category', key=SHARE, target_id=SHARE, category='old', catalog=pending)
        self.save('delete', key=SHARE, target_id=SHARE, catalog=pending)
        source_before = self.state_path.read_bytes()
        verified = self.catalog + [target(SHARE, SHOP_A)]
        projected = self.rows(verified)
        self.assertTrue(projected[0]['is_deleted'])
        self.assertTrue(projected[2]['is_deleted'])
        self.assertEqual(projected[0]['shop_category'], 'old')
        self.assertEqual(self.state_path.read_bytes(), source_before)
        with self.assertRaises(ShopDeleted):
            require_active_shop(self.project, SHOP_A, targets=verified)
        with self.assertRaises(ShopDeleted):
            require_active_target(self.project, TARGET_A, verified)
        restored = self.save('restore', catalog=verified, at=AT + timedelta(minutes=1))
        self.assertFalse(restored['is_deleted'])
        self.assertEqual(restored['shop_category'], 'old')
        self.assertTrue(all(not row['is_deleted'] for row in self.rows(verified)))
        require_active_shop(self.project, SHOP_A, targets=verified)

    def test_read_gate_resolves_deleted_pending_alias_from_small_registry_only(self):
        pending = [target(SHARE, None)]
        self.save('delete', key=SHARE, target_id=SHARE, catalog=pending)
        verified = self.catalog + [target(SHARE, SHOP_A)]
        with patch('pdd_monitor.competitor_registry.build_targets', return_value=(verified, {})) as lookup:
            with self.assertRaises(ShopDeleted):
                require_active_shop(self.project, SHOP_A)
            lookup.assert_called_once_with(self.project, [])
        with patch('pdd_monitor.competitor_registry.build_targets', return_value=(verified, {})):
            with self.assertRaises(ShopDeleted):
                require_active_target(self.project, TARGET_A)

    def test_pending_delete_restore_then_resolution_retains_schedule_block(self):
        pending = [target(SHARE, None)]
        deleted = self.save('delete', key=SHARE, target_id=SHARE, catalog=pending)
        self.save('restore', key=SHARE, target_id=SHARE, catalog=pending,
                  at=AT + timedelta(minutes=1))
        verified = self.catalog + [target(SHARE, SHOP_A)]
        fields = management_fields_for_shop(self.project, SHOP_A, targets=verified)
        self.assertFalse(fields['is_deleted'])
        self.assertEqual(fields['schedule_blocked_since'], deleted['deletion_timestamp'])
        self.assertNotIn(SHOP_A, load_shop_management(self.project)[0]['entries'])
        require_active_shop(self.project, SHOP_A, targets=verified)

    def test_management_metadata_resolves_alias_labels_without_snapshot_or_database(self):
        pending = [target(SHARE, None)]
        self.save('category', key=SHARE, target_id=SHARE, catalog=pending, category='new')
        verified = self.catalog + [target(SHARE, SHOP_A)]
        with patch('pdd_monitor.competitor_registry.build_targets', return_value=(verified, {})) as lookup:
            fields = management_fields_for_shop(self.project, SHOP_A)
            self.assertEqual(fields['shop_category'], 'new')
            lookup.assert_called_once_with(self.project, [])
        self.assertFalse((self.project / 'data').exists())
        self.assertFalse((self.project / 'dashboard').exists())

    def test_independent_observed_identity_conflict_removal_blocks_its_history_scope(self):
        conflict = {**target('observed_' + SHOP_A, None), 'identity_status': 'observed_source',
                    'candidate_shop_id': SHOP_A, 'identity_conflict': True}
        self.save('delete', key='observed_' + SHOP_A, target_id='observed_' + SHOP_A,
                  catalog=[conflict])
        with self.assertRaises(ShopDeleted):
            require_active_shop(self.project, SHOP_A)
        require_active_shop(self.project, SHOP_B)

    def test_old_target_key_cannot_write_after_verified_resolution(self):
        self.save('delete', key=SHARE, target_id=SHARE, catalog=[target(SHARE, None)])
        before = self.state_path.read_bytes()
        with self.assertRaisesRegex(ValueError, '身份已变化'):
            self.save('restore', key=SHARE, target_id=SHARE, catalog=[target(SHARE, SHOP_A)])
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_same_name_different_shop_cannot_leak_management(self):
        self.save('category', category='new')
        self.save('delete')
        self.assertEqual(self.rows()[1]['shop_category'], 'unclassified')
        self.assertFalse(self.rows()[1]['is_deleted'])
        with self.assertRaisesRegex(ValueError, '身份已变化'):
            self.save('delete', key=SHOP_B)
        with self.assertRaisesRegex(ValueError, '不存在'):
            self.save('delete', target_id='target_' + '9' * 24)

    def test_restore_retains_last_deletion_time_to_block_old_schedule(self):
        deleted = self.save('delete')
        restored = self.save('restore', at=AT + timedelta(hours=1))
        self.assertIsNone(restored['deletion_timestamp'])
        self.assertEqual(restored['schedule_blocked_since'], deleted['deletion_timestamp'])
        self.save('category', category='new', at=AT + timedelta(hours=2))
        self.assertEqual(self.rows()[0]['schedule_blocked_since'], deleted['deletion_timestamp'])
        again = self.save('delete', at=AT + timedelta(hours=3))
        self.assertNotEqual(again['schedule_blocked_since'], deleted['schedule_blocked_since'])

    def test_stale_revision_and_bool_revisions_are_rejected_without_overwrite(self):
        self.save('category', category='old')
        before = self.state_path.read_bytes()
        with self.assertRaises(ShopManagementConflict) as context:
            self.save('delete', revision=0)
        self.assertEqual(context.exception.current_revision, 1)
        for revision in (True, -1, '1', 1.0, 9007199254740992):
            with self.assertRaises(ValueError):
                self.save('delete', revision=revision)
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_noop_is_idempotent_and_no_initial_file_for_default_category(self):
        unchanged = self.save('category', category='unclassified')
        self.assertEqual(unchanged['status'], 'unchanged')
        self.assertFalse(self.state_path.exists())
        self.save('delete')
        before = self.state_path.read_bytes()
        self.assertEqual(self.save('delete')['status'], 'unchanged')
        self.assertEqual(self.state_path.read_bytes(), before)
        self.save('restore')
        self.assertEqual(self.save('restore')['status'], 'unchanged')
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 2)

    def test_atomic_failure_preserves_original_and_cleans_only_own_temp(self):
        self.save('category', category='new')
        before = self.state_path.read_bytes()
        with patch('pdd_monitor.shop_management.os.replace', side_effect=OSError('write failure')):
            with self.assertRaisesRegex(OSError, 'write failure'):
                self.save('delete')
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assertEqual(list(self.state_path.parent.glob('*.tmp')), [])
        self.assertEqual(self.save('delete')['management_revision'], 2)

    def test_active_callback_unknown_or_true_blocks_delete(self):
        for value in (True, None, 'idle', {}):
            with self.assertRaises(ShopManagementBusy):
                self.save('delete', active_check=lambda row, keys: value)
        self.assertFalse(self.state_path.exists())
        seen = []
        self.save('delete', active_check=lambda row, keys: seen.append((row['shop_id'], keys)) or False)
        self.assertEqual(seen[0][0], SHOP_A)
        self.assertIn(TARGET_A, seen[0][1])

    def test_persisted_collection_jobs_and_onboarding_block_delete(self):
        path = self.project / 'state/local_collection/settings.json'
        path.parent.mkdir(parents=True)
        states = [({'jobs': [{'shop_id': SHOP_A, 'status': 'queued'}]}, '任务'),
                  ({'onboardings': [{'target_id': TARGET_A, 'status': 'running'}]}, '任务'),
                  ({'jobs': [{'status': 'running'}]}, '任务'),
                  ({'jobs': [{'shop_id': SHOP_A, 'status': 'unknown'}]}, '任务'),
                  ({'jobs': [{'shop_id': SHOP_A, 'status': 'manual_review', 'host_attempt_open': True}]}, '任务')]
        for fields, reason in states:
            path.write_text(json.dumps({'version': 1, **fields}), encoding='utf-8')
            with self.assertRaisesRegex(ShopManagementBusy, reason):
                self.save('delete')
            self.assertFalse(self.state_path.exists())
        path.write_text(json.dumps({'version': 1, 'jobs': [{'shop_id': SHOP_B, 'status': 'complete'}]}), encoding='utf-8')
        self.save('delete')

    def test_corrupt_collection_settings_and_journal_fail_closed(self):
        path = self.project / 'state/local_collection/settings.json'
        path.parent.mkdir(parents=True)
        path.write_text('{invalid', encoding='utf-8')
        with self.assertRaises(ShopManagementBusy):
            self.save('delete')
        path.unlink()
        journal = self.project / 'state/collection_attempts/journal.sqlite3'
        journal.parent.mkdir(parents=True)
        journal.write_bytes(b'unknown corrupted lease evidence')
        before = journal.read_bytes()
        with self.assertRaises(ShopManagementBusy):
            self.save('delete')
        self.assertEqual(journal.read_bytes(), before)
        self.assertFalse(self.state_path.exists())

    def test_live_or_expired_journal_lease_never_ignored(self):
        from pdd_monitor.collection_log import begin_attempt
        journal_dir = self.project / 'state/collection_attempts'
        begin_attempt(journal_dir, trigger_kind='manual', owner_label='fixture', shop_id=SHOP_A)
        before = (journal_dir / 'journal.sqlite3').read_bytes()
        with self.assertRaisesRegex(ShopManagementBusy, '独占'):
            self.save('delete')
        self.assertEqual((journal_dir / 'journal.sqlite3').read_bytes(), before)
        self.assertFalse(self.state_path.exists())

    def test_other_thread_maintenance_is_busy_and_not_deleted(self):
        errors = []
        def write():
            try:
                self.save('delete')
            except Exception as error:
                errors.append(error)
        with maintenance_lock(self.project):
            worker = threading.Thread(target=write)
            worker.start()
            worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], MaintenanceBusy)
        self.assertFalse(self.state_path.exists())
        self.save('delete')

    def test_catalog_callable_is_resolved_inside_gate(self):
        observed = []
        def provider():
            from pdd_monitor.project_maintenance import maintenance_status
            observed.append(maintenance_status(self.project)['status'])
            return self.catalog
        self.save('category', category='old', catalog=provider)
        self.assertEqual(observed, ['busy'])

    def test_corrupt_management_state_is_never_reset(self):
        self.save('delete')
        valid = json.loads(self.state_path.read_text(encoding='utf-8'))
        mutations = [lambda value: value.update(revision=True),
                     lambda value: value['entries'][SHOP_A].update(is_deleted='yes'),
                     lambda value: value['entries'][SHOP_A].update(schedule_blocked_since=None),
                     lambda value: value['history'].clear(),
                     lambda value: value.update(updated_at='2026-10-08T03:00:00')]
        for mutate in mutations:
            value = deepcopy(valid)
            mutate(value)
            raw = json.dumps(value).encode()
            self.state_path.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.rows()
            with self.assertRaises(ValueError):
                self.save('restore', revision=1)
            self.assertEqual(self.state_path.read_bytes(), raw)
        self.state_path.write_bytes(b'{"revision":0,"revision":1}')
        with self.assertRaisesRegex(ValueError, '重复'):
            load_shop_management(self.project)

    def test_paths_links_and_hardlinks_are_refused(self):
        self.state_path.parent.mkdir(parents=True)
        external = self.project / 'existing'
        external.write_bytes(b'external state')
        os.link(external, self.state_path)
        with self.assertRaisesRegex(ValueError, '硬链接'):
            self.rows()
        with self.assertRaises(ValueError):
            self.save('delete')
        self.assertEqual(external.read_bytes(), b'external state')
        self.state_path.unlink()
        self.state_path.mkdir()
        with self.assertRaises(ValueError):
            load_shop_management(self.project)

    def test_identity_conflict_does_not_merge_candidate_shop(self):
        conflict = {**target(SHARE, None), 'candidate_shop_id': SHOP_A, 'identity_conflict': True}
        self.save('delete', key=SHARE, target_id=SHARE, catalog=self.catalog + [conflict])
        self.assertFalse(self.rows(self.catalog + [conflict])[0]['is_deleted'])
        self.assertTrue(self.rows(self.catalog + [conflict])[2]['is_deleted'])
        require_active_shop(self.project, SHOP_A, targets=self.catalog + [conflict])

    def test_invalid_catalog_and_operation_payload_are_rejected(self):
        for catalog in ([target(), target()], [target('observed_' + SHOP_B, SHOP_A)], [{}]):
            with self.assertRaises(ValueError):
                self.save('delete', catalog=catalog)
        for category in ('', 'new_store', True, [], None):
            with self.assertRaises(ValueError):
                self.save('category', category=category)
        with self.assertRaises(ValueError):
            self.save('delete', category='new')
        with self.assertRaises(ValueError):
            self.save('drop_database')
        self.assertFalse(self.state_path.exists())

    def test_public_helper_does_not_replace_original_generic_identity_validation(self):
        require_active_shop(self.project, 'test_generic_scope')
        self.assertFalse(self.state_path.exists())

    def test_deleted_shop_does_not_block_unrelated_new_share_pre_registration(self):
        from pdd_monitor.competitor_registry import _target
        self.save('delete')
        candidate = _target(None, 'https://mobile.yangkeduo.com/mall_page.html?ps=2VhlHJXqak')
        before = self.state_path.read_bytes()
        self.assertNotIn(candidate['target_id'], {row['target_id'] for row in self.catalog})
        require_active_target(self.project, candidate['target_id'], self.catalog, allow_unknown=True)
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assertFalse((self.project / 'state/competitors/targets').exists())
        with patch('pdd_monitor.competitor_registry.build_targets', return_value=(self.catalog, {})):
            require_active_target(self.project, candidate['target_id'], allow_unknown=True)

    def test_unknown_existing_task_target_remains_strict_with_or_without_deleted_shop(self):
        unknown = 'target_' + '9' * 24
        for deleted in (False, True):
            if deleted:
                self.save('delete')
            with self.assertRaisesRegex(ValueError, '不存在'):
                require_active_target(self.project, unknown, self.catalog)
            with patch('pdd_monitor.competitor_registry.build_targets', return_value=(self.catalog, {})):
                with self.assertRaisesRegex(ValueError, '不存在'):
                    require_active_target(self.project, unknown)

    def test_pre_registration_allow_unknown_never_restores_exact_removed_target(self):
        pending = self.catalog + [target(SHARE, None)]
        self.save('delete', key=SHARE, target_id=SHARE, catalog=pending)
        before = self.state_path.read_bytes()
        for catalog in ([], pending):
            with self.assertRaises(ShopDeleted):
                require_active_target(self.project, SHARE, catalog, allow_unknown=True)
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_pre_registration_verified_alias_of_removed_shop_still_blocked(self):
        self.save('delete')
        aliases = self.catalog + [target(SHARE, SHOP_A)]
        with self.assertRaises(ShopDeleted):
            require_active_target(self.project, SHARE, aliases, allow_unknown=True)
        require_active_target(self.project, TARGET_B, aliases, allow_unknown=True)

    def test_pre_registration_pending_tombstone_survives_later_verification(self):
        self.save('delete', key=SHARE, target_id=SHARE,
                  catalog=self.catalog + [target(SHARE, None)])
        aliases = self.catalog + [target(SHARE, SHOP_A)]
        before = self.state_path.read_bytes()
        with self.assertRaises(ShopDeleted):
            require_active_target(self.project, TARGET_A, aliases, allow_unknown=True)
        with self.assertRaises(ShopDeleted):
            require_active_shop(self.project, SHOP_A, targets=aliases)
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_unknown_pre_registration_flag_is_explicit_boolean_and_read_only(self):
        unknown = 'target_' + '9' * 24
        for flag in (1, 'true', None):
            with self.assertRaisesRegex(ValueError, '布尔'):
                require_active_target(self.project, unknown, [], allow_unknown=flag)
        require_active_target(self.project, unknown, [], allow_unknown=True)
        self.assertEqual(list(self.project.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
