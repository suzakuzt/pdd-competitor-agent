"""Pure directory fixtures; no production files, browser, collection or DB."""
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from pdd_monitor.competitor_registry import _target
from pdd_monitor.shop_verification import verify_shop_directory


CATEGORY = 'category_' + 'a' * 24
OTHER_CATEGORY = 'category_' + 'b' * 24
MSN = 'SYNTHETIC_' + 'A' * 22
assert len(MSN) == 32
NAME = '合成测试店'
STAMP = '2026-01-01T08:00:00+08:00'


def stable(marker='A', *, name=NAME, category=CATEGORY, msn=MSN, mall_id=None):
    identifier = 'mall_id=' + str(mall_id) if mall_id else 'mall_sn=' + marker * 32
    suffix = '' if msn is None else '&msn=' + msn
    row = _target(name, 'https://mobile.yangkeduo.com/mall_page.html?' + identifier + suffix)
    row.update(observed_shop_name=name, shop_category=category, run_count=1,
               reference_status='complete', reference_end_boundary_observed=True,
               reference_observed_to=STAMP, reference_run_id='synthetic-' + marker,
               latest_collection={'status': 'running', 'synthetic_marker': marker})
    return row


def share(base, marker=None):
    marker = marker or base['stable_identifier']
    original = _target(NAME, 'https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_' + marker)
    row = deepcopy(base)
    row.update(target_id=original['target_id'], source_url=original['source_url'],
               resolved_source_url=base['source_url'], resolved_target_id=base['target_id'],
               verification_status='verified', verification_method='authorized_browser_visible_storefront',
               verification_observed_at=STAMP,
               verification_receipt_sha256=[hashlib.sha256(('receipt:' + marker).encode()).hexdigest()],
               verification_host_sha256=[hashlib.sha256(('host:' + marker).encode()).hexdigest()])
    return row


def directory(*rows):
    return {'status': 'ok', 'targets': list(rows), 'management_revision': 7,
            'shop_categories': [{'id': 'unclassified', 'label': '未分类'},
                                {'id': CATEGORY, 'label': '二次元'},
                                {'id': OTHER_CATEGORY, 'label': '宠物'}]}


def pair(**kwargs):
    first, second = stable('A', **kwargs), stable('B', **kwargs)
    return directory(first, share(first), second, share(second))


class ShopVerificationTests(unittest.TestCase):
    def check(self, source):
        original = deepcopy(source)
        # A directory projection must never open files or call the browser.
        with patch('builtins.open', side_effect=AssertionError('unexpected IO')):
            result = verify_shop_directory(source)
        self.assertEqual(source, original)
        self.assertIsNot(result, source)
        restored = deepcopy(result)
        restored.pop('shop_verification')
        for row in restored['targets']:
            row.pop('shop_verification')
        self.assertEqual(restored, original)
        return result

    def no_association(self, source):
        result = self.check(source)
        self.assertEqual(result['shop_verification']['associated_group_count'], 0)
        self.assertTrue(all(group['basis'] == 'typed_identity'
                            for group in result['shop_verification']['groups']))
        return result

    def test_verified_association_is_read_only_and_not_store_identity(self):
        result = self.check(pair())
        summary = result['shop_verification']
        self.assertEqual((summary['group_count'], summary['associated_group_count'],
                          summary['deduplicated_target_count'], summary['source_verified_shop_count'],
                          summary['needs_review_count']), (1, 1, 3, 2, 2))
        group = summary['groups'][0]
        self.assertRegex(group['id'], r'^shop_group_[0-9a-f]{24}$')
        self.assertEqual(group['shop_ids'], sorted({row['shop_id'] for row in result['targets']}))
        self.assertEqual(group['target_ids'], sorted(row['target_id'] for row in result['targets']))
        self.assertEqual(group['category_id'], CATEGORY)
        self.assertEqual(group['shop_name'], NAME)
        self.assertTrue(group['source_evidence_verified'])
        self.assertFalse(group['same_store_identity_verified'])
        self.assertTrue(group['review_required'])
        for row in result['targets']:
            projection = row['shop_verification']
            self.assertEqual(projection['group_id'], group['id'])
            self.assertEqual(projection['related_shop_ids'], group['shop_ids'])
            self.assertEqual(projection['basis'], 'associated_share_source')
            self.assertTrue(projection['display_deduplicated'])
            self.assertFalse(projection['same_store_identity_verified'])
            self.assertTrue(projection['review_required'])
        metadata = json.dumps([summary] + [row['shop_verification'] for row in result['targets']])
        self.assertNotIn(MSN, metadata)
        self.assertNotIn('mall_sn', metadata)
        self.assertNotIn('https:', metadata)

    def test_same_typed_identity_group_and_observed_target_supported(self):
        row = stable(msn=None)
        observed = deepcopy(row)
        observed.update(target_id='observed_' + row['shop_id'], identity_status='observed_source')
        observed.pop('identity_kind')
        observed.pop('stable_identifier')
        result = self.check(directory(row, share(row), observed))
        group = result['shop_verification']['groups'][0]
        self.assertEqual(group['basis'], 'typed_identity')
        self.assertTrue(group['same_store_identity_verified'])
        self.assertTrue(group['source_evidence_verified'])
        self.assertFalse(group['review_required'])
        self.assertEqual(len(group['shop_ids']), 1)
        self.assertEqual(len(group['target_ids']), 3)
        self.assertEqual(result['shop_verification']['needs_review_count'], 0)

    def test_typed_identity_does_not_claim_visible_source_verification(self):
        row = stable()
        observed = deepcopy(row)
        observed.update(target_id='observed_' + row['shop_id'], identity_status='observed_source')
        result = self.check(directory(row, observed))
        self.assertTrue(result['shop_verification']['groups'][0]['same_store_identity_verified'])
        self.assertFalse(result['shop_verification']['groups'][0]['source_evidence_verified'])

    def test_latest_complete_boundary_selects_primary_without_combining_history(self):
        data = pair()
        for row in data['targets'][2:]:
            row['reference_observed_to'] = '2026-01-02T08:00:00+08:00'
            row['run_count'] = 2
        for row in data['targets'][:2]:
            row['run_count'] = 999
        result = self.check(data)
        self.assertEqual(result['shop_verification']['groups'][0]['primary_shop_id'], data['targets'][2]['shop_id'])
        self.assertEqual([row['run_count'] for row in result['targets']], [999, 999, 2, 2])
        self.assertEqual([row['latest_collection'] for row in result['targets']],
                         [row['latest_collection'] for row in data['targets']])

    def test_incomplete_or_invalid_reference_never_beats_valid_complete(self):
        for change in ({'reference_end_boundary_observed': False}, {'reference_end_boundary_observed': 1},
                       {'reference_status': 'partial'}, {'reference_observed_to': 'bad'},
                       {'reference_observed_to': '2099-01-01T00:00:00Z'},
                       {'reference_observed_to': '2026-01-01T01:00:00'}, {'reference_observed_to': None}):
            with self.subTest(change=change):
                data = pair()
                for row in data['targets'][2:]:
                    row.update(reference_observed_to='2026-01-03T00:00:00Z', run_count=999)
                    row.update(change)
                result = self.check(data)
                self.assertEqual(result['shop_verification']['groups'][0]['primary_shop_id'], data['targets'][0]['shop_id'])

    def test_stable_priority_and_group_id_under_directory_reordering(self):
        data = pair()
        for row in data['targets']:
            row['reference_end_boundary_observed'] = False
        expected = min(row['shop_id'] for row in data['targets'])
        first = self.check(data)['shop_verification']['groups'][0]
        data['targets'].reverse()
        second = self.check(data)['shop_verification']['groups'][0]
        self.assertEqual(first, second)
        self.assertEqual(first['primary_shop_id'], expected)
        for row in data['targets']:
            if row['shop_id'] != expected:
                row['run_count'] = 3
        self.assertNotEqual(self.check(data)['shop_verification']['groups'][0]['primary_shop_id'], expected)

    def test_missing_source_proof_never_associates_different_sids(self):
        data = pair()
        self.no_association(directory(data['targets'][0], data['targets'][2]))
        self.no_association(directory(*data['targets'][:3]))

    def test_malformed_or_unbound_verified_projection_blocks_association(self):
        mutations = [
            {'verification_method': 'untrusted'}, {'verification_receipt_sha256': []},
            {'verification_receipt_sha256': ['x' * 64]}, {'verification_receipt_sha256': ['a' * 64] * 2},
            {'verification_host_sha256': None}, {'verification_host_sha256': ['A' * 64]},
            {'verification_observed_at': 'not-a-date'}, {'verification_observed_at': '2099-01-01T00:00:00Z'},
            {'verification_observed_at': '2026-01-01T00:00:00'}, {'identity_status': 'observed_source'},
            {'resolved_target_id': 'target_' + 'f' * 24}, {'stable_identifier': 'not-the-original'},
            {'identity_kind': 'mall_id'}, {'display_name': '其他可见名称'},
            {'source_url': 'https://example.invalid/share'}, {'target_id': 'target_' + 'f' * 24},
            {'resolved_source_url': stable('C')['source_url']},
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                data = pair()
                data['targets'][1].update(mutation)
                result = self.no_association(data)
                self.assertTrue(result['targets'][1]['shop_verification']['review_required'])

    def test_empty_missing_invalid_or_duplicated_msn_not_associated(self):
        for msn in (None, '', 'short', 'x' * 33, '!' * 32,
                    MSN + '&msn=' + MSN, MSN + '&msn=' + 'Z' * 32):
            with self.subTest(msn=msn):
                self.no_association(pair(msn=msn))

    def test_third_conflicting_visible_name_or_category_or_mall_id_blocks_association(self):
        for kwargs in ({'name': '另一家店'}, {'category': OTHER_CATEGORY},
                       {'category': 'unclassified'}, {'mall_id': 303}):
            with self.subTest(kwargs=kwargs):
                third = stable('C', **kwargs)
                data = pair()
                data['targets'].extend([third, share(third)])
                self.no_association(data)

    def test_third_unresolved_same_source_token_blocks_association(self):
        data = pair()
        row = _target('另一个待核验入口', 'https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC&msn=' + MSN)
        row['shop_category'] = CATEGORY
        data['targets'].append(row)
        self.no_association(data)

    def test_deleted_or_identity_conflict_member_is_never_hidden(self):
        for mutation in ({'is_deleted': True}, {'identity_conflict': True},
                         {'shop_id': None, 'identity_conflict': True}):
            with self.subTest(mutation=mutation):
                data = pair()
                data['targets'][1]['candidate_shop_id'] = data['targets'][1]['shop_id']
                data['targets'][1].update(mutation)
                result = self.no_association(data)
                self.assertFalse(result['targets'][0]['shop_verification']['display_deduplicated'])
                self.assertFalse(result['targets'][1]['shop_verification']['display_deduplicated'])

    def test_hidden_deleted_alias_without_msn_blocks_entire_sid(self):
        data = pair()
        deleted = deepcopy(data['targets'][0])
        deleted.update(target_id='observed_' + deleted['shop_id'], is_deleted=True)
        deleted['source_url'] = deleted['source_url'].split('&msn=')[0]
        data['targets'].append(deleted)
        self.no_association(data)

    def test_same_sid_conflicting_category_or_duplicate_target_never_folded(self):
        for mutation in ({'shop_category': OTHER_CATEGORY}, {'target_id': None}):
            with self.subTest(mutation=mutation):
                data = pair()
                if 'target_id' in mutation:
                    mutation = {'target_id': data['targets'][0]['target_id']}
                data['targets'][1].update(mutation)
                self.no_association(data)

    def test_same_original_share_resolving_to_different_identity_blocks_both(self):
        data = pair()
        data['targets'][3]['source_url'] = data['targets'][1]['source_url']
        data['targets'][3]['target_id'] = data['targets'][1]['target_id']
        result = self.no_association(data)
        self.assertEqual(result['shop_verification']['groups'], [])

    def test_category_name_or_tracking_source_mismatch_never_associates(self):
        for field, value in (('shop_category', OTHER_CATEGORY), ('shop_category', 'unclassified'),
                             ('shop_category', 'missing-category'), ('observed_shop_name', '不同的真实店名')):
            with self.subTest(field=field, value=value):
                data = pair()
                for row in data['targets'][2:]:
                    row[field] = value
                    if field == 'observed_shop_name': row['display_name'] = value
                self.no_association(data)
        data = pair()
        data['targets'][2]['source_url'] = data['targets'][2]['source_url'].replace(MSN, 'Z' * 32)
        data['targets'][3] = share(data['targets'][2])
        self.no_association(data)

    def test_empty_and_invalid_directory_fail_safely(self):
        result = self.check(directory())
        self.assertEqual(result['shop_verification']['group_count'], 0)
        for value in (None, [], {}, {'targets': [None]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                verify_shop_directory(value)
        data = pair()
        data['shop_categories'] = None
        self.no_association(data)
        data = pair()
        data['targets'][1]['shop_category'] = []
        data['targets'][1]['target_id'] = []
        self.no_association(data)


if __name__ == '__main__':
    unittest.main()
