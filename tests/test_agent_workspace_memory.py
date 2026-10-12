"""Task persistence in isolated directories; restoration never restores consent."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace
import stat
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor.agent_workspace_memory import WorkspaceMemory, TTL, MAX_BYTES, _ordinary
from tests import test_agent_workspace_runtime as runtime_fixtures


CID = '1' * 48
SID = 'shop_' + 'a' * 24
SNAPSHOT = {'id': 'test-snapshot', 'generated_at': '2026-10-11T00:00:00Z', 'sha256': 'f' * 64}


def state():
    return {'goal': '检查店铺分类，再看增长商品', 'shop_id': SID, 'query_shop_id': SID,
            'last_query_shop': SID, 'last_observation_ids': [101, 102], 'snapshot_reference': SNAPSHOT,
            'history': [{'role': 'user', 'text': '请先给修改建议'}, {'role': 'assistant', 'text': '已整理建议，等待核对'}],
            'last_insight': {'shop_id': SID, 'snapshot': SNAPSHOT, 'observation_ids': [101, 102], 'summary': '有增长线索'},
            'workspace_state': {'last_products': [{'observation_id': 101, 'title': '样例商品'}],
                                'last_result_shop': {'shop_id': SID, 'shop_name': '测试店'},
                                'last_results': [{'tool': 'list_shops', 'result': {'shops': []}}],
                                'stage': 'awaiting_confirmation',
                                'last_proposal': {'tool': 'category_set_many', 'changes': [{'subject': '测试店', 'before': '宠物', 'after': '二次元'}], 'status': 'awaiting_confirmation'},
                                'category_evidence': {'status': 'ok', 'tool': 'shop_evidence', 'snapshot': SNAPSHOT,
                                                      'management_revision': 5, 'shops': []}}}


class WorkspaceMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pdd_memory_SYNTHETIC_')
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.now = datetime(2026, 10, 11, 1, 0, tzinfo=timezone.utc)
        self.memory = WorkspaceMemory(self.project, clock=lambda: self.now)

    def path(self, cid=CID):
        return self.project / 'state/agent_workspace_memory' / (cid + '.json')

    def test_roundtrip_preserves_context_with_snapshot_and_requires_new_confirmation(self):
        original = state()
        self.assertTrue(self.memory.save(CID, original))
        restored = self.memory.load(CID)
        self.assertEqual(restored['goal'], original['goal'])
        self.assertEqual(restored['history'], original['history'])
        self.assertEqual(restored['last_observation_ids'], [101, 102])
        self.assertEqual(restored['snapshot_reference'], SNAPSHOT)
        self.assertEqual(restored['workspace_state']['category_evidence']['management_revision'], 5)
        self.assertEqual(restored['workspace_state']['stage'], 'needs_review')
        self.assertEqual(restored['workspace_state']['last_proposal']['status'], 'needs_confirmation')
        self.assertEqual(original, state())

    def test_tokens_execution_authority_credentials_and_payloads_never_persist(self):
        value = state()
        value.update(confirmation_token='2' * 48, operation_request='3' * 48, dialogue_token='4' * 48,
                     api_key='sk-private012345', workspace_proposal={'kind': 'execute'}, follow_up='growth')
        value['workspace_state']['last_results'][0]['result'].update(
            nested={'cookie': 'sid=credential', 'api_key': 'sk-private012345',
                    'server_payload': {'operation': 'category_batch'}, 'request_id': '5' * 48,
                    'password': 'private-password'}, message='Bearer secret123')
        value['workspace_state']['last_proposal']['server_payload'] = {'operation': 'delete'}
        value['workspace_state']['last_proposal']['confirmation_token'] = '6' * 48
        self.memory.save(CID, value)
        raw = self.path().read_text(encoding='utf-8')
        for forbidden in ('sk-private012345', 'private-password', 'sid=credential', 'secret123',
                          'confirmation_token', 'operation_request', 'dialogue_token', 'server_payload',
                          'request_id', 'workspace_proposal', 'api_key', 'follow_up'):
            self.assertNotIn(forbidden, raw)
        restored = self.memory.load(CID)
        self.assertNotIn('operation_request', restored)

    def test_suspected_secrets_in_history_are_redacted_and_history_is_bounded(self):
        value = state()
        value['history'] = [{'role': 'user', 'text': str(i)} for i in range(20)]
        value['history'][-1]['text'] = 'api_key=hiddenvalue 密码是hiddenpass ' + '9' * 48 + ' sk-secret012345'
        self.memory.save(CID, value)
        result = self.memory.load(CID)
        self.assertEqual(len(result['history']), 12)
        self.assertEqual(result['history'][0]['text'], '8')
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ('hiddenvalue', 'hiddenpass', '9' * 48, 'sk-secret012345'):
            self.assertNotIn(secret, encoded)

    def test_missing_snapshot_drops_loose_product_references_but_keeps_directory_context(self):
        value = state()
        value.pop('snapshot_reference')
        value.pop('last_insight')
        value['workspace_state']['last_results'][0]['result']['observation_ids'] = [101]
        self.memory.save(CID, value)
        result = self.memory.load(CID)
        self.assertNotIn('last_observation_ids', result)
        self.assertNotIn('last_products', result['workspace_state'])
        self.assertNotIn('observation_ids', result['workspace_state']['last_results'][0]['result'])
        self.assertEqual(result['workspace_state']['last_results'][0]['tool'], 'list_shops')
        self.assertEqual(result['workspace_state']['category_evidence']['snapshot'], SNAPSHOT)

    def test_matching_insight_snapshot_can_bind_references_but_wrong_shop_cannot(self):
        value = state()
        value.pop('snapshot_reference')
        self.memory.save(CID, value)
        self.assertEqual(self.memory.load(CID)['last_observation_ids'], [101, 102])
        value['last_insight']['shop_id'] = 'shop_' + 'b' * 24
        self.memory.save(CID, value)
        self.assertNotIn('last_observation_ids', self.memory.load(CID))

    def test_invalid_identifiers_unknown_fields_and_nonfinite_data_not_restored(self):
        value = state()
        value.update(shop_id='../other', last_observation_ids=[{}, True], arbitrary={'a': 1})
        value['workspace_state']['last_results'][0]['result'].update(value=float('nan'), arbitrary_object=object())
        self.memory.save(CID, value)
        result = self.memory.load(CID)
        self.assertNotIn('shop_id', result)
        self.assertNotIn('last_observation_ids', result)
        self.assertNotIn('arbitrary', result)
        self.assertIsNone(result['workspace_state']['last_results'][0]['result']['value'])

    def test_invalid_nested_product_ids_or_mismatched_shop_cannot_keep_references(self):
        value = state()
        value['workspace_state']['last_products'] = [{'observation_id': {}}, {'observation_id': True}, {'observation_id': 101}]
        self.memory.save(CID, value)
        self.assertEqual(self.memory.load(CID)['workspace_state']['last_products'], [{'observation_id': 101}])
        value['workspace_state']['last_result_shop']['shop_id'] = 'shop_' + 'b' * 24
        self.memory.save(CID, value)
        self.assertNotIn('last_products', self.memory.load(CID)['workspace_state'])

    def test_expiration_unknown_cid_and_disabled_memory_do_not_create_files(self):
        self.assertIsNone(self.memory.load(CID))
        self.assertFalse((self.project / 'state').exists())
        disabled = WorkspaceMemory(None)
        self.assertFalse(disabled.save(CID, state()))
        self.assertIsNone(disabled.load(CID))
        self.assertFalse(disabled.forget(CID))
        self.memory.save(CID, state())
        self.now += TTL
        self.assertIsNone(self.memory.load(CID))

    def test_invalid_cids_cannot_escape_project(self):
        for cid in ('../' + CID, CID + '/file', CID.upper().replace('1', 'A'), '', None, 'a' * 47):
            for method in (self.memory.load, lambda v: self.memory.save(v, state()), self.memory.forget):
                with self.subTest(cid=cid), self.assertRaises(ValueError):
                    method(cid)
        self.assertFalse((self.project / 'state').exists())

    def test_corrupt_duplicate_oversize_and_wrong_identity_files_are_ignored(self):
        for kind in ('corrupt', 'duplicate', 'oversize', 'wrong_cid', 'future', 'excess_ttl'):
            with self.subTest(kind=kind):
                self.memory.save(CID, state())
                path = self.path()
                data = json.loads(path.read_text(encoding='utf-8'))
                if kind == 'corrupt': path.write_text('{broken', encoding='utf-8')
                elif kind == 'duplicate': path.write_text('{"version":1,"version":1}', encoding='utf-8')
                elif kind == 'oversize': path.write_bytes(b' ' * (MAX_BYTES + 1))
                else:
                    if kind == 'wrong_cid': data['conversation_id'] = '2' * 48
                    if kind == 'future': data['saved_at'] = (self.now + timedelta(days=1)).isoformat()
                    if kind == 'excess_ttl': data['expires_at'] = (self.now + TTL + timedelta(days=1)).isoformat()
                    path.write_text(json.dumps(data), encoding='utf-8')
                self.assertIsNone(self.memory.load(CID))

    def test_atomic_failure_keeps_previous_file_and_removes_temporary(self):
        self.memory.save(CID, state())
        previous = self.path().read_bytes()
        with patch('pdd_monitor.agent_workspace_memory.os.replace', side_effect=OSError('synthetic interrupted replace')):
            with self.assertRaises(OSError):
                self.memory.save(CID, {**state(), 'goal': '新目标'})
        self.assertEqual(self.path().read_bytes(), previous)
        self.assertEqual(list(self.path().parent.glob('*.tmp')), [])

    def test_bounded_storage_prunes_oldest_valid_and_expired_owned_files_only(self):
        with patch('pdd_monitor.agent_workspace_memory.MAX_FILES', 3):
            for i in range(5):
                self.memory.save(format(i, '048x'), state())
                self.now += timedelta(seconds=1)
            names = {path.name for path in self.path().parent.glob('*.json')}
            self.assertEqual(names, {format(i, '048x') + '.json' for i in (2, 3, 4)})
            unrelated = self.path().parent / 'unrelated.json'
            unrelated.write_text('keep', encoding='utf-8')
            self.now += TTL
            self.memory.save(CID, state())
            self.assertEqual(unrelated.read_text(encoding='utf-8'), 'keep')
            self.assertEqual({p.name for p in self.path().parent.glob('*.json')}, {CID + '.json', 'unrelated.json'})

    def test_forget_only_requested_valid_file(self):
        self.memory.save(CID, state())
        self.memory.save('2' * 48, state())
        self.assertTrue(self.memory.forget(CID))
        self.assertFalse(self.memory.forget(CID))
        self.assertIsNotNone(self.memory.load('2' * 48))

    def test_large_facts_trim_before_losing_goal_or_snapshot_bound_ids(self):
        value = state()
        value['workspace_state']['category_evidence']['shops'] = [
            {'shop_id': SID, 'evidence': [{'title': '长' * 3500} for _ in range(100)]} for _ in range(20)]
        self.memory.save(CID, value)
        restored = self.memory.load(CID)
        self.assertNotIn('category_evidence', restored['workspace_state'])
        self.assertEqual(restored['last_observation_ids'], [101, 102])
        self.assertEqual(restored['goal'], value['goal'])
        self.assertLessEqual(self.path().stat().st_size, MAX_BYTES)

    def test_hardlinked_files_cannot_be_read_written_or_forgotten(self):
        self.memory.save(CID, state())
        linked = self.project / 'outside.json'
        try:
            os.link(self.path(), linked)
        except OSError:
            self.skipTest('hard links unavailable')
        self.assertIsNone(self.memory.load(CID))
        with self.assertRaises(ValueError): self.memory.save(CID, state())
        with self.assertRaises(ValueError): self.memory.forget(CID)
        self.assertTrue(linked.exists())

    def test_symlink_directory_is_rejected_without_outside_write(self):
        outside = self.project / 'outside'
        outside.mkdir()
        try:
            os.symlink(outside, self.project / 'state', target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        with self.assertRaises(ValueError): self.memory.save(CID, state())
        self.assertEqual(list(outside.iterdir()), [])

    def test_reparse_flag_guard_rejects_windows_junction_even_when_normal_directory_mode(self):
        info = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 1024))
        with patch.object(Path, 'lstat', return_value=info), self.assertRaises(ValueError):
            _ordinary(self.project, directory=True)


class WorkspaceMemoryIntegrationTests(unittest.TestCase):
    """Exercise actual Conversations, AgentBusiness and workspace restart paths."""
    category = runtime_fixtures.WorkspaceRuntimeTests.category
    normal_service = runtime_fixtures.WorkspaceRuntimeTests.normal_service
    send = runtime_fixtures.WorkspaceRuntimeTests.send

    def setUp(self):
        runtime_fixtures.WorkspaceRuntimeTests.setUp(self)
        self.query._snapshot['sha256'] = 'f' * 64
        self.normal_service()

    def first_products(self):
        code, result = self.send({'workspace': True, 'shop_id': runtime_fixtures.A,
                                 'message': '帮我查看测试甲店销量最高的两款商品'}, [
            runtime_fixtures.tool('analyze_products', shop_id=runtime_fixtures.A, focus='sales', limit=2),
            runtime_fixtures.finish('这两款的已有记录已核对。')])
        self.assertEqual(code, 200)
        self.assertEqual(result['observation_ids'], [113, 112])
        return result['conversation_id']

    def restart(self):
        self.planner = runtime_fixtures.Planner()
        self.normal_service()

    def test_service_restart_restores_goal_history_and_snapshot_bound_product_order(self):
        cid = self.first_products()
        goal = self.business.conversations.sessions[cid]['goal']
        history = deepcopy(self.business.conversations.history(cid))
        self.restart()
        self.assertEqual(self.business.conversations.open(cid, runtime_fixtures.A), cid)
        restored = self.business.conversations.sessions[cid]
        self.assertEqual(restored['goal'], goal)
        self.assertEqual(self.business.conversations.history(cid), history)
        code, result = self.send({'workspace': True, 'shop_id': runtime_fixtures.A,
                                 'conversation_id': cid, 'message': '继续'}, [runtime_fixtures.finish('继续核对这两款。')])
        self.assertEqual(code, 200)
        context = self.planner.calls[0]['context']
        self.assertEqual(context['task']['goal'], '继续')
        self.assertEqual([row['observation_id'] for row in context['last_products']], [113, 112])
        self.assertEqual(self.planner.calls[0]['history'], history)
        self.assertFalse(self.collection.state['jobs'])

    def test_restart_does_not_restore_old_confirm_token_or_executor_references(self):
        category_id = self.category('二次元')
        code, result = self.send({'workspace': True, 'shop_id': runtime_fixtures.A,
                                 'message': '把二次元分类改名为动漫周边'}, [
            runtime_fixtures.tool('category_rename', category=category_id, name='动漫周边')])
        self.assertEqual(code, 200)
        cid, old_token = result['conversation_id'], result['confirmation_token']
        self.restart()
        self.business.conversations.open(cid)
        restored = self.business.conversations.sessions[cid]
        self.assertIsNone(restored['operation_request'])
        self.assertNotIn('confirmation_token', restored)
        self.assertEqual(self.business.conversations.references, {})
        self.assertEqual(self.business.conversations.plans, {})
        self.assertEqual(self.business.conversations.tasks, {})
        self.assertFalse(self.business.pending)
        self.assertEqual(restored['workspace_state']['last_proposal']['status'], 'needs_confirmation')
        with self.assertRaises(ValueError):
            self.send({'conversation_id': cid, 'operation_confirmation': old_token})
        labels = [row['label'] for row in self.collection.shop_directory()['shop_categories']]
        self.assertIn('二次元', labels)
        self.assertNotIn('动漫周边', labels)
        self.ops.launch.assert_not_called()

    def test_changed_snapshot_rejects_restored_card_and_watchlist_references(self):
        cid = self.first_products()
        self.query._snapshot['sha256'] = 'e' * 64
        self.restart()
        for step in (runtime_fixtures.tool('analyze_products', shop_id=runtime_fixtures.A, focus='card', index=1),
                     runtime_fixtures.tool('watchlist_prepare', action='add', observation_ids=[113])):
            self.planner.calls = []
            _, result = self.send({'workspace': True, 'shop_id': runtime_fixtures.A,
                                   'conversation_id': cid, 'message': '继续处理第一款'}, [
                step, runtime_fixtures.finish('商品记录已更新，需要重新查询。')])
            self.assertEqual(self.planner.calls[1]['observations'][0]['status'], 'failed')
            self.assertNotIn('confirmation_token', result)
            self.assertFalse(self.business.pending)
            self.assertEqual(self.actions.watchlist_read()['items'], [])
        self.assertEqual(self.business.conversations.sessions[cid]['last_observation_ids'], [])
        self.ops.launch.assert_not_called()

    def test_changed_snapshot_removes_old_product_facts_from_model_context(self):
        cid = self.first_products()
        self.query._snapshot['sha256'] = 'e' * 64
        for empty_ordinals in (False, True):
            with self.subTest(empty_ordinals=empty_ordinals):
                self.restart()
                self.business.conversations.open(cid)
                restored = self.business.conversations.sessions[cid]
                if empty_ordinals:
                    # Cross-store analysis clears ordinals while retaining its
                    # two product summaries; those facts still require proof.
                    restored['last_observation_ids'] = []
                    restored['workspace_state'].update(last_products=[], last_result_shop=None)
                context = self.agent.context(restored)
                self.assertEqual(context['last_products'], [])
                self.assertIsNone(context['last_result_shop'])
                self.assertTrue(all(row.get('tool') != 'analyze_products' or not row.get('result', {}).get('products')
                                    for row in context['last_results']))
                self.assertNotIn('last_insight', restored)

    def test_failed_snapshot_validation_retains_restore_guard_until_successful_retry(self):
        cid = self.first_products()
        self.restart()
        self.business.conversations.open(cid)
        restored = self.business.conversations.sessions[cid]
        with patch.object(self.service, 'query', side_effect=OSError('synthetic snapshot unavailable')):
            with self.assertRaises(OSError):
                self.agent.context(restored)
        self.assertTrue(restored.get('_workspace_restored'))
        self.query._snapshot['sha256'] = 'e' * 64
        context = self.agent.context(restored)
        self.assertEqual(restored['last_observation_ids'], [])
        self.assertEqual(context['last_products'], [])
        self.assertFalse(restored.get('_workspace_restored'))


if __name__ == '__main__':
    unittest.main()
