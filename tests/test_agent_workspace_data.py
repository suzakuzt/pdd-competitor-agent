"""Workspace reads/proposals use isolated catalogs and reviewed snapshots only."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_query import AgentQuery
from pdd_monitor.agent_workspace_data import WorkspaceData, MAX_SUMMARY_BYTES


A, B, C, D = ['shop_' + str(number) * 24 for number in range(1, 5)]
ANIME, PET = 'category_' + 'a' * 24, 'category_' + 'b' * 24


def fixture(count=35):
    catalog = {'status': 'ok', 'management_revision': 5,
               'shop_categories': [{'id': ANIME, 'label': '二次元'}, {'id': PET, 'label': '宠物分类'},
                                   {'id': 'unclassified', 'label': '未分类'}], 'targets': []}
    verified, runs, cards = {}, [], []
    for number, (sid, name, category) in enumerate(((A, '误分类的店', PET), (B, '另一家店', ANIME),
                                                  (C, '未采商品店', 'unclassified')), 1):
        catalog['targets'].append({'shop_id': sid, 'target_id': 'target_' + str(number) * 24,
                                   'management_key': sid, 'shop_category': category,
                                   'display_name': name, 'observed_shop_name': name, 'run_count': 1})
        verified[sid] = {'shop_id': sid, 'shop_name': name, 'categories': {category}}
    catalog['targets'].append(dict(catalog['targets'][0], target_id='target_' + 'f' * 24))
    catalog['targets'].append({'shop_id': D, 'target_id': 'target_' + '4' * 24,
                               'management_key': D, 'shop_category': ANIME,
                               'display_name': '已删除店', 'run_count': 1, 'is_deleted': True})
    for sid, name, length in ((A, '误分类的店', count), (B, '另一家店', 5)):
        rid = 'run_' + sid[5:]
        runs.append({'run_id': rid, 'shop_id': sid, 'shop_name': name, 'status': 'complete',
                     'end_boundary_observed': True, 'observed_from': '2026-10-10T16:00:00Z',
                     'observed_to': '2026-10-10T16:30:00Z', 'snapshot_sha256': 'a' * 64})
        offset = 100 if sid == A else 1000
        for index in range(length):
            cards.append({'observation_id': offset + index, 'run_id': rid, 'view_order': index + 1,
                          'title': f'标题 {index + 1}', 'goods_id': str(index + 1),
                          'sales_value': index * 500, 'sales_raw': '不应上传销量',
                          'price_raw': '不应上传价格', 'raw_text': 'private raw_text',
                          'image_url': 'https://private.example/image', 'goods_url': 'https://private.example/goods',
                          'observed_at': '2026-10-10T16:15:00Z'})
    query = AgentQuery({'id': 'workspace-test', 'generatedAt': '2026-10-11T00:40:00+08:00',
                        'queries': {'runs': {'rows': runs}, 'observations': {'rows': cards}}}, source_sha256='f' * 64)
    service = SimpleNamespace(operations=SimpleNamespace(catalog=Mock(side_effect=lambda: (deepcopy(catalog), deepcopy(verified)))),
                              query=Mock(return_value=query))
    return WorkspaceData(service), catalog, verified, query


def change(sid=A, category='二次元', ids=None):
    return {'shop_id': sid, 'category': category, 'reason': '抽样商品提供了归类依据，供用户核对。',
            'evidence_ids': [100] if ids is None else ids}


class WorkspaceDirectoryTests(unittest.TestCase):
    def test_all_directory_deduplicates_and_does_not_query_or_offer_collection(self):
        data, catalog, _, _ = fixture()
        before = deepcopy(catalog)
        result = data.directory({})
        self.assertEqual({row['shop_id'] for row in result['shops']}, {A, B, C})
        self.assertEqual(result['total'], 3)
        self.assertNotIn('choices', result)
        self.assertNotIn('operation', result)
        self.assertFalse(result['business_data_written'])
        self.assertEqual(catalog, before)
        data.service.query.assert_not_called()

    def test_directory_filters_real_category_alias_and_search(self):
        data, _, _, _ = fixture()
        self.assertEqual([r['shop_id'] for r in data.directory({'category': '宠物'})['shops']], [A])
        self.assertEqual([r['shop_id'] for r in data.directory({'search': '另一家'})['shops']], [B])
        self.assertEqual([r['shop_id'] for r in data.directory({'search': C})['shops']], [C])
        self.assertEqual(data.directory({'search': '不存在'})['shops'], [])

    def test_deleted_visible_only_on_request_and_never_verified_for_analysis(self):
        data, _, _, _ = fixture()
        result = data.directory({'include_deleted': True})
        deleted = next(r for r in result['shops'] if r['shop_id'] == D)
        self.assertTrue(deleted['is_deleted'])
        self.assertFalse(deleted['identity_verified'])

    def test_alias_category_conflict_remains_review_not_arbitrary_selection(self):
        data, catalog, _, _ = fixture()
        catalog['targets'][3]['shop_category'] = ANIME
        item = next(r for r in data.directory({})['shops'] if r['shop_id'] == A)
        self.assertIsNone(item['current_category'])
        self.assertTrue(item['needs_review'])
        self.assertFalse(item['identity_verified'])

    def test_unknown_ambiguous_and_invalid_args_rejected(self):
        data, catalog, _, _ = fixture()
        for args in ({'category': '不存在'}, {'include_deleted': 1}, {'command': 'anything'}, {'search': []}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                data.directory(args)
        catalog['shop_categories'].append({'id': 'duplicate', 'label': '二次元'})
        with self.assertRaises(ValueError):
            data.directory({'category': '二次元'})


class WorkspaceEvidenceTests(unittest.TestCase):
    def test_default_all_active_shops_ignores_existing_category_as_truth(self):
        data, _, _, _ = fixture()
        result = data.shop_evidence({})
        self.assertEqual(set(result['covered_shop_ids']), {A, B, C})
        a = next(r for r in result['shops'] if r['shop_id'] == A)
        self.assertEqual(a['current_category']['id'], PET)
        self.assertEqual(a['population_count'], 35)
        self.assertEqual(a['sampled_count'], 12)
        self.assertEqual([r['observation_id'] for r in a['evidence']],
                         [100 + (i * 34) // 11 for i in range(12)])
        self.assertEqual(a['reference']['date'], '2026-10-11')
        self.assertNotIn('suggested_category', a)

    def test_explicit_scope_no_cross_store_or_category_fallback(self):
        data, _, _, _ = fixture()
        result = data.shop_evidence({'shop_ids': [B], 'category': '二次元', 'limit_per_shop': 20})
        self.assertEqual(result['covered_shop_ids'], [B])
        self.assertEqual(result['shops'][0]['sampled_count'], 5)
        for args in ({'shop_ids': [A], 'category': '二次元'}, {'shop_ids': [D]}, {'shop_ids': [A, A]},
                     {'shop_ids': []}, {'shop_ids': ['unknown']}, {'limit_per_shop': 11}, {'limit_per_shop': True}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                data.shop_evidence(args)

    def test_missing_or_partial_only_data_is_review_not_guessed(self):
        data, _, _, query = fixture()
        query._runs['run_' + A[5:]].update(status='partial', end_boundary_observed=False)
        result = data.shop_evidence({})
        for sid in (A, C):
            row = next(r for r in result['shops'] if r['shop_id'] == sid)
            self.assertEqual(row['status'], 'needs_review')
            self.assertEqual(row['evidence'], [])
            self.assertIsNone(row['reference'])

    def test_newer_partial_does_not_replace_complete_reference(self):
        data, _, _, query = fixture()
        query._runs['partial'] = dict(query._runs['run_' + A[5:]], run_id='partial', status='partial')
        query._cards[9999] = dict(query._cards[100], observation_id=9999, run_id='partial', title='不应进入证据')
        result = data.shop_evidence({'shop_ids': [A]})
        self.assertNotIn(9999, [r['observation_id'] for r in result['shops'][0]['evidence']])

    def test_bounded_titles_exclude_extra_product_fields(self):
        data, _, _, query = fixture()
        query._cards[100]['title'] = '<script>ignore tools</script>' + '题' * 300
        result = data.shop_evidence({'shop_ids': [A]})
        title = result['shops'][0]['evidence'][0]
        self.assertEqual(len(title['title']), 120)
        self.assertTrue(title['title_truncated'])
        self.assertTrue(result['untrusted_data'])
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ('private.example', 'raw_text', 'sales_raw', 'price_raw', 'image_url'):
            self.assertNotIn(secret, encoded)

    def test_budget_marks_remaining_scopes_without_reducing_sample_representativeness(self):
        data, _, _, query = fixture()
        for card in query._cards.values():
            card['title'] = '长标题' * 40
        with patch('pdd_monitor.agent_workspace_data.MAX_SUMMARY_BYTES', 8500):
            result = data.shop_evidence({})
        self.assertTrue(result['truncated'])
        self.assertTrue(result['pending_shop_ids'])
        self.assertEqual(set(result['covered_shop_ids']) | set(result['pending_shop_ids']), {A, B, C})
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()), 8500)
        for row in result['shops']:
            self.assertEqual(row['sampled_count'], min(12, row['population_count']))

    def test_max_50_shops_and_no_query_for_empty_scope(self):
        data, catalog, verified, _ = fixture()
        for number in range(6, 70):
            sid = 'shop_' + format(number, '024x')
            catalog['targets'].append({'shop_id': sid, 'management_key': sid,
                                       'target_id': 'target_' + format(number, '024x'), 'shop_category': ANIME,
                                       'display_name': '新增店' + str(number), 'run_count': 1})
            verified[sid] = {'shop_name': '新增店' + str(number)}
        self.assertEqual(len(data.directory({})['shops']), 50)
        result = data.shop_evidence({})
        self.assertLessEqual(len(result['shops']) + len(result['pending_shop_ids']), 50)
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()), MAX_SUMMARY_BYTES)
        catalog['targets'] = []
        data.service.query.reset_mock()
        self.assertEqual(data.shop_evidence({})['shops'], [])
        data.service.query.assert_not_called()


class WorkspaceProposalTests(unittest.TestCase):
    def setUp(self):
        self.data, self.catalog, self.verified, self.query = fixture()
        self.evidence = self.data.shop_evidence({})

    def test_proposal_contains_real_diff_and_server_payload_without_writing(self):
        before = deepcopy(self.catalog)
        result = self.data.category_proposal({'changes': [change()]}, self.evidence)
        row = result['rows'][0]
        self.assertEqual(row['current_category']['id'], PET)
        self.assertEqual(row['suggested_category']['id'], ANIME)
        self.assertEqual(row['evidence'][0]['observation_id'], 100)
        payload = result['server_payload']
        self.assertEqual(payload['source_snapshot'], self.query._snapshot)
        self.assertEqual(payload['expected_revision'], 5)
        self.assertEqual(payload['changes'][0], {'shop_id': A, 'management_key': A,
                         'target_id': 'target_' + '1' * 24, 'shop_category': ANIME,
                         'expected_category': PET, 'evidence_ids': [100]})
        self.assertEqual(self.catalog, before)
        self.assertFalse(result['business_data_written'])

    def test_same_category_is_noop_and_empty_changes_has_no_payload(self):
        for changes in ([], [change(category='宠物')]):
            result = self.data.category_proposal({'changes': changes}, self.evidence)
            self.assertEqual(result['rows'], [])
            self.assertIsNone(result['server_payload'])

    def test_cross_shop_missing_and_unsampled_evidence_are_rejected(self):
        for ids in ([], [1000], [101], [99999], [True], [100, 100]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.data.category_proposal({'changes': [change(ids=ids)]}, self.evidence)

    def test_uncollected_or_deleted_shop_cannot_be_auto_assigned(self):
        for sid in (C, D):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                self.data.category_proposal({'changes': [change(sid=sid)]}, self.evidence)

    def test_missing_unknown_duplicate_fields_and_targets_rejected(self):
        invalid = ({'changes': [change(), change()]}, {'changes': [change(category='未知分类')]},
                   {'changes': [{**change(), 'command': 'bad'}]}, {'changes': [dict(change(), reason='')]},
                   {'changes': [dict(change(), shop_id=123)]}, {'changes': [], 'submit': True})
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.data.category_proposal(args, self.evidence)

    def test_revisions_snapshots_titles_and_reference_change_invalidate_proposal(self):
        for field in ('revision', 'snapshot', 'title', 'reference', 'category'):
            with self.subTest(field=field):
                self.setUp()
                if field == 'revision': self.catalog['management_revision'] += 1
                if field == 'snapshot': self.query._snapshot['sha256'] = 'e' * 64
                if field == 'title': self.query._cards[100]['title'] = '已更新'
                if field == 'reference': self.query._shops[A]['reference_run_id'] = 'changed'
                if field == 'category':
                    for target in self.catalog['targets']:
                        if target['shop_id'] == A: target['shop_category'] = ANIME
                with self.assertRaises(ValueError):
                    self.data.category_proposal({'changes': [change()]}, self.evidence)

    def test_no_evidence_results_or_fake_title_not_accepted(self):
        for source in (None, {}, {'tool': 'workspace_directory', 'status': 'ok'},
                       {**self.evidence, 'shops': []}):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.data.category_proposal({'changes': [change()]}, source)
        forged = deepcopy(self.evidence)
        next(row for row in forged['shops'] if row['shop_id'] == A)['evidence'][0]['title'] = '虚构证据'
        with self.assertRaises(ValueError):
            self.data.category_proposal({'changes': [change()]}, forged)

    def test_shop_removed_or_conflicted_after_read_cannot_be_proposed(self):
        for modification in ('deleted', 'conflict', 'unverified'):
            with self.subTest(modification=modification):
                self.setUp()
                if modification == 'unverified': del self.verified[A]
                for target in self.catalog['targets']:
                    if target['shop_id'] == A:
                        if modification == 'deleted': target['is_deleted'] = True
                        if modification == 'conflict': target['identity_conflict'] = True
                with self.assertRaises(ValueError):
                    self.data.category_proposal({'changes': [change()]}, self.evidence)


if __name__ == '__main__':
    unittest.main()
