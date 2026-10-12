"""Workspace mutations use isolated projects and the original batch service."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_workspace_actions import WorkspaceActions
from pdd_monitor.batch_collection import BatchCollection
from pdd_monitor.shop_management import (ShopManagementConflict, apply_shop_management,
    create_shop_category, load_shop_management, management_categories, rename_shop_category,
    set_shop_categories, set_shop_management)
from tests.test_agent_insights import fixture

A, B = 'shop_' + 'a' * 24, 'shop_' + 'b' * 24
TA, TB = 'target_' + '1' * 24, 'target_' + '2' * 24


class Collection:
    def __init__(self, project):
        self.project = project
        self.lock, self.wake = threading.RLock(), threading.Event()
        self.state = dict(jobs=[], onboardings=[], schedules={}, batch_runs=[])
        self.raw = [dict(shop_id=sid, target_id=tid, display_name=name, observed_shop_name=name,
            status='observed', identity_status='stable_url', run_count=1, identity_kind='mall_id',
            stable_identifier=str(index)) for index, (sid, tid, name) in enumerate(((A, TA, '测试甲店'), (B, TB, '测试乙店')))]
        self.saves = 0

    def clock(self): return datetime.now(timezone.utc)

    def _save(self):
        self.saves += 1
        (self.project / 'batch-settings-test.json').write_text(json.dumps(self.state), encoding='utf-8')

    def shop_directory(self):
        state, _ = load_shop_management(self.project)
        return dict(status='ok', management_revision=state['revision'], shop_categories=management_categories(state),
                    targets=apply_shop_management(self.project, self.raw))

    def manage_shop(self, payload):
        receipt = set_shop_management(self.project, lambda: self.shop_directory()['targets'], payload, active_check=lambda *args: False)
        return 200, dict(receipt=receipt, directory=self.shop_directory())


class Operations:
    def __init__(self, collection):
        self.collection, self.project = collection, collection.project
        self.batch = BatchCollection(collection, self)

    def capabilities(self): return {'collection_available': True}

    def catalog(self):
        directory = self.collection.shop_directory()
        shops = {row['shop_id']: dict(shop_id=row['shop_id'], shop_name=row['display_name'], has_history=True,
            categories={row['shop_category']}, identities={(row['identity_kind'], row['stable_identifier'])})
            for row in directory['targets'] if not row['is_deleted']}
        return directory, shops


class WorkspaceActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name)
        self.collection = Collection(self.project)
        self.ops = Operations(self.collection)
        data = fixture()
        for row in data['queries']['runs']['rows']:
            row['shop_id'] = A if row['shop_id'] == 'a' else B
        self.query = AgentQuery(data)
        self.service = SimpleNamespace(project=self.project, operations=self.ops, query=lambda: self.query)
        self.actions = WorkspaceActions(self.service)
        self.context = dict(last_query_shop=A, last_observation_ids=[111, 112, 113])

    def category(self, name):
        return create_shop_category(self.project, dict(operation='category_create', category_name=name,
            expected_revision=load_shop_management(self.project)[0]['revision']))['category_id']

    def batch_payload(self, changes=None):
        return dict(operation='category_batch', expected_revision=load_shop_management(self.project)[0]['revision'],
            changes=changes or [dict(shop_id=sid, target_id=tid, management_key=sid, shop_category='new',
                expected_category='unclassified', evidence_ids=[]) for sid, tid in ((A, TA), (B, TB))])

    def test_read_only_does_not_create_watch_file_or_settings(self):
        self.assertEqual(self.actions.prepare('watchlist_read', {})['items'], [])
        result = self.actions.prepare('schedule_read', {})
        self.assertEqual(result['plan']['revision'], 0)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_explicit_batch_categories_one_atomic_write_and_persisted_receipt(self):
        proposal = self.actions.prepare('category_set_many', {'changes': [dict(shop_id=A, category='新店'), dict(shop_id=B, category='old')]})
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)
        from pdd_monitor import shop_management
        with patch.object(shop_management, '_atomic', wraps=shop_management._atomic) as write:
            result = self.actions.apply(proposal)
        self.assertEqual(write.call_count, 1)
        self.assertTrue(result['verified']); self.assertTrue(result['business_data_written'])
        self.assertEqual([row['shop_category'] for row in self.collection.shop_directory()['targets']], ['new', 'old'])
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 2)
        self.assertEqual(self.actions.apply(proposal), result)
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 2)

    def test_batch_bad_second_target_has_no_partial_write(self):
        payload = self.batch_payload()
        payload['changes'][1]['target_id'] = TA
        with self.assertRaises(ValueError):
            set_shop_categories(self.project, self.collection.raw, payload)
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)

    def test_batch_conflict_identity_deleted_and_current_category_all_rejected(self):
        for mutation in ('revision', 'identity', 'deleted', 'category'):
            with self.subTest(mutation=mutation):
                payload = self.batch_payload()
                if mutation == 'revision': payload['expected_revision'] += 1
                elif mutation == 'identity': payload['changes'][0]['shop_id'] = B
                elif mutation == 'category': payload['changes'][0]['expected_category'] = 'old'
                else:
                    set_shop_management(self.project, self.collection.raw, dict(operation='delete', target_id=TA,
                        management_key=A, expected_revision=payload['expected_revision']))
                    payload['expected_revision'] += 1
                before = load_shop_management(self.project)[0]
                with self.assertRaises(ValueError): set_shop_categories(self.project, self.collection.raw, payload)
                self.assertEqual(load_shop_management(self.project)[0], before)

    def test_evidence_failure_prevents_entire_atomic_write(self):
        with self.assertRaises(ValueError):
            set_shop_categories(self.project, self.collection.raw, self.batch_payload(), evidence_check=lambda changes: False)
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)

    def test_category_preview_identity_changes_are_rejected_even_with_same_ids(self):
        proposal = self.actions.prepare('category_set_many', {'changes': [dict(shop_id=A, category='new')]})
        self.collection.raw[0]['stable_identifier'] = 'different'
        with self.assertRaises(ValueError): self.actions.apply(proposal)
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)

    def test_evidence_proposal_uses_current_complete_same_shop_cards(self):
        raw = self.batch_payload([dict(shop_id=A, target_id=TA, management_key=A, shop_category='new',
                    expected_category='unclassified', evidence_ids=[111, 112])])
        raw['source_snapshot'] = deepcopy(self.query._snapshot)
        evidence = dict(status='ok', server_payload=raw, rows=[dict(shop_id=A, reason='商品证据已核对')])
        proposal = self.actions.prepare('category_set_many', {}, {'category_proposal': evidence})
        self.assertEqual(proposal['rows'][0]['reason'], '商品证据已核对')
        self.assertTrue(self.actions.apply(proposal)['verified'])

    def test_workspace_data_evidence_proposal_round_trip_to_atomic_save(self):
        from pdd_monitor.agent_workspace_data import WorkspaceData
        cid = self.category('二次元')
        reader = WorkspaceData(self.service)
        evidence = reader.shop_evidence({})
        suggestion = reader.category_proposal({'changes': [dict(shop_id=A, category=cid,
            reason='依据本次抽样商品确认分类建议。', evidence_ids=[111, 112])]}, evidence)
        proposal = self.actions.prepare('category_set_many', {}, {'category_proposal': suggestion})
        receipt = self.actions.apply(proposal)
        self.assertTrue(receipt['verified'])
        self.assertEqual(self.collection.shop_directory()['targets'][0]['shop_category'], cid)
        self.assertEqual(self.collection.shop_directory()['targets'][1]['shop_category'], 'unclassified')

    def test_evidence_wrong_shop_old_run_and_new_snapshot_rejected(self):
        for oid in (999, 101):
            raw = self.batch_payload([dict(shop_id=A, target_id=TA, management_key=A, shop_category='new',
                        expected_category='unclassified', evidence_ids=[oid])])
            raw['source_snapshot'] = deepcopy(self.query._snapshot)
            with self.assertRaises(ValueError):
                self.actions.prepare('category_set_many', {}, {'category_proposal': dict(status='ok', server_payload=raw, rows=[])})
        raw['changes'][0]['evidence_ids'] = [111]
        proposal = self.actions.prepare('category_set_many', {}, {'category_proposal': dict(status='ok', server_payload=raw, rows=[])})
        self.query._snapshot['source_sha256'] = 'changed'
        with self.assertRaises(ValueError): self.actions.apply(proposal)
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)

    def test_rename_preserves_ids_membership_and_validates_old_history(self):
        cid = self.category('二次元')
        proposal = self.actions.prepare('category_set_many', {'changes': [dict(shop_id=A, category=cid)]})
        self.actions.apply(proposal)
        before = load_shop_management(self.project)[0]
        rename = self.actions.prepare('category_rename', dict(category=cid, name='动漫周边'))
        result = self.actions.apply(rename)
        state = load_shop_management(self.project)[0]
        self.assertTrue(result['verified'])
        self.assertEqual(state['history'][:len(before['history'])], before['history'])
        self.assertEqual(state['entries'], before['entries'])
        self.assertEqual(state['categories'][0]['id'], cid)
        self.assertEqual(state['categories'][0]['label'], '动漫周边')
        self.assertEqual(state['history'][-1]['previous_name'], '二次元')
        self.category('二次元')  # The released label can be used by another category.
        load_shop_management(self.project)

    def test_rename_duplicate_builtin_conflict_and_history_tampering_rejected(self):
        cid = self.category('二次元'); self.category('宠物')
        for args in (dict(category=cid, name='宠物'), dict(category='new', name='测试')):
            with self.assertRaises(ValueError): self.actions.prepare('category_rename', args)
        proposal = self.actions.prepare('category_rename', dict(category=cid, name='动漫'))
        self.category('衣服')
        with self.assertRaises(ShopManagementConflict): self.actions.apply(proposal)
        state = load_shop_management(self.project)[0]
        state['history'][0]['category_name'] = '错误名称'
        path = self.project / 'state/competitors/shop_management.json'
        path.write_text(json.dumps(state), encoding='utf-8')
        with self.assertRaises(ValueError): load_shop_management(self.project)

    def saved_schedule(self):
        code, result = self.ops.batch.write(dict(action='save', revision=0, enabled=True, time='08:00',
            targets=[dict(shop_id=A, shop_name='测试甲店')]))
        self.assertEqual(code, 200)
        return result['plan']

    def test_schedule_time_only_preserves_target_and_enabled_and_uses_original_writer(self):
        before = self.saved_schedule()
        proposal = self.actions.prepare('schedule_prepare', {'time': '09:35'})
        self.assertEqual(self.ops.batch.read()['plan'], before)
        result = self.actions.apply(proposal)
        saved = self.ops.batch.read()['plan']
        self.assertEqual(saved['time'], '09:35'); self.assertTrue(saved['enabled'])
        self.assertEqual(saved['targets'], before['targets']); self.assertEqual(saved['revision'], 2)
        self.assertEqual(self.collection.state['jobs'], [])
        self.assertTrue(result['verified'])

    def test_schedule_pause_preserves_time_and_targets(self):
        before = self.saved_schedule()
        result = self.actions.apply(self.actions.prepare('schedule_prepare', {'enabled': False}))
        saved = self.ops.batch.read()['plan']
        self.assertEqual(saved['time'], before['time']); self.assertEqual(saved['targets'], before['targets'])
        self.assertFalse(saved['enabled']); self.assertTrue(result['verified'])

    def test_schedule_rejects_stale_revision_and_changed_identity(self):
        self.saved_schedule()
        first = self.actions.prepare('schedule_prepare', {'time': '10:00'})
        other = self.actions.prepare('schedule_prepare', {'time': '11:00'})
        self.actions.apply(other)
        with self.assertRaises(ValueError): self.actions.apply(first)
        fresh = self.actions.prepare('schedule_prepare', {'time': '12:00'})
        self.collection.raw[0]['stable_identifier'] = 'different'
        with self.assertRaises(ValueError): self.actions.apply(fresh)
        self.assertEqual(self.ops.batch.read()['plan']['time'], '11:00')

    def test_schedule_target_change_preserves_time_and_blocked_plan_does_not_silently_resume(self):
        self.saved_schedule()
        result = self.actions.apply(self.actions.prepare('schedule_prepare', {'shop_ids': [B]}))
        plan = self.ops.batch.read()['plan']
        self.assertEqual(plan['time'], '08:00'); self.assertEqual(plan['targets'][0]['shop_id'], B)
        self.assertTrue(result['verified'])
        self.collection.state['batch_schedule']['blocked'] = True
        with self.assertRaises(ValueError): self.actions.prepare('schedule_prepare', {'time': '11:00'})

    def test_schedule_same_revision_scheduler_pause_invalidates_proposal(self):
        self.saved_schedule()
        proposal = self.actions.prepare('schedule_prepare', {'time': '11:00'})
        revision = self.collection.state['batch_schedule']['revision']
        self.collection.state['batch_schedule']['blocked'] = True
        with self.assertRaises(ValueError): self.actions.apply(proposal)
        saved = self.ops.batch.read()['plan']
        self.assertEqual(saved['revision'], revision)
        self.assertEqual(saved['time'], '08:00')
        self.assertTrue(saved['blocked'])

    def test_schedule_preflight_writer_readback_share_scheduler_and_maintenance_locks(self):
        from pdd_monitor.project_maintenance import maintenance_lock, MaintenanceBusy
        self.saved_schedule()
        proposal = self.actions.prepare('schedule_prepare', {'time': '11:00'})
        original = self.ops.batch.write
        checks = []
        def write(payload):
            self.assertTrue(self.collection.lock._is_owned())
            def probe():
                try:
                    with maintenance_lock(self.project, blocking=False): checks.append('unexpected-free')
                except MaintenanceBusy: checks.append('held')
            worker = threading.Thread(target=probe)
            worker.start(); worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            return original(payload)
        with patch.object(self.ops.batch, 'write', side_effect=write):
            result = self.actions.apply(proposal)
        self.assertEqual(checks, ['held']); self.assertTrue(result['verified'])

    def test_watch_add_exact_returned_cards_persists_sources_and_remove(self):
        proposal = self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[111, 112]), self.context)
        self.assertEqual(self.actions.watchlist_read()['items'], [])
        result = self.actions.apply(proposal)
        self.assertTrue(result['verified'])
        restored = WorkspaceActions(self.service).watchlist_read()['items']
        self.assertEqual([(row['shop_id'], row['run_id'], row['observation_id']) for row in restored], [(A, 'a-11', 111), (A, 'a-11', 112)])
        self.assertEqual(self.actions.apply(proposal), result)
        remove = self.actions.prepare('watchlist_prepare', dict(action='remove', observation_ids=[111]), {})
        self.actions.apply(remove)
        self.assertEqual([row['observation_id'] for row in self.actions.watchlist_read()['items']], [112])

    def test_watch_rejects_nonreturned_cross_shop_and_snapshot_change(self):
        for oid in (101, 999):
            with self.assertRaises(ValueError):
                self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[oid]), self.context)
        with self.assertRaises(ValueError):
            self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[999]), {**self.context, 'last_observation_ids': [999]})
        proposal = self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[111]), self.context)
        self.query._snapshot['source_sha256'] = 'changed'
        with self.assertRaises(ValueError): self.actions.apply(proposal)
        self.assertEqual(self.actions.watchlist_read()['items'], [])

    def test_watch_conflicting_proposals_do_not_overwrite_and_corrupt_file_stays(self):
        first = self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[111]), self.context)
        other = self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[112]), self.context)
        self.actions.apply(other)
        with self.assertRaises(ValueError): self.actions.apply(first)
        path = self.project / 'state/agent_workspace/watchlist.json'
        path.write_text('{broken', encoding='utf-8')
        with self.assertRaises(ValueError): self.actions.watchlist_read()
        self.assertEqual(path.read_text(encoding='utf-8'), '{broken')

    def test_watchlist_failed_write_is_not_replayed(self):
        proposal = self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[111]), self.context)
        with patch('pdd_monitor.agent_workspace_actions.os.replace', side_effect=OSError('isolated write failure')):
            with self.assertRaises(OSError): self.actions.apply(proposal)
        with self.assertRaisesRegex(ValueError, '不会重复提交'): self.actions.apply(proposal)
        self.assertEqual(self.actions.watchlist_read()['items'], [])

    def test_watchlist_does_not_merge_same_goods_across_days(self):
        self.actions.apply(self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[111]), self.context))
        old = self.actions.prepare('watchlist_prepare', dict(action='add', observation_ids=[101]),
            dict(last_query_shop=A, last_observation_ids=[101]))
        self.actions.apply(old)
        items = self.actions.watchlist_read()['items']
        self.assertEqual([row['observation_id'] for row in items], [111, 101])
        self.assertEqual([row['run_id'] for row in items], ['a-11', 'a-10'])

    def test_shop_delete_restore_reuses_management_without_erasing_data(self):
        keep = self.project / 'source-original.txt'; keep.write_text('original')
        delete = self.actions.prepare('shop_change', dict(action='delete', shop_id=A))
        self.assertTrue(self.actions.apply(delete)['verified'])
        self.assertTrue(self.collection.shop_directory()['targets'][0]['is_deleted'])
        restore = self.actions.prepare('shop_change', dict(action='restore', shop_id=A))
        self.assertTrue(self.actions.apply(restore)['verified'])
        self.assertFalse(self.collection.shop_directory()['targets'][0]['is_deleted'])
        self.assertEqual(keep.read_text(), 'original')
        self.assertEqual(self.collection.state['jobs'], [])

    def test_proposal_unknown_modified_expired_and_failed_submission_never_replays(self):
        proposal = self.actions.prepare('category_set_many', {'changes': [dict(shop_id=A, category='new')]})
        altered = deepcopy(proposal); altered['payload']['changes'][0]['shop_id'] = B
        with self.assertRaises(ValueError): self.actions.apply(altered)
        with self.assertRaises(ValueError): WorkspaceActions(self.service).apply(proposal)
        self.actions.clock = lambda: self.actions.proposals[proposal['proposal_id']]['created'] + 901
        with self.assertRaises(ValueError): self.actions.apply(proposal)
        self.assertEqual(load_shop_management(self.project)[0]['revision'], 0)


if __name__ == '__main__': unittest.main()
