"""Evidence verification stays read-only and keeps explicit source operations."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_workspace_protocol import validate_step, tool_catalog
from tests.test_agent_workspace_data import fixture, A, B, ANIME
from tests.test_agent_operations import OperationHTTPTests


class WorkspaceVerificationTests(unittest.TestCase):
    def setUp(self):
        self.data, self.catalog, verified, _ = fixture()
        for row in self.catalog['targets']:
            if row['shop_id'] == A:
                row['shop_category'] = ANIME
        verified[A]['categories'] = {ANIME}
        self.catalog['shop_verification'] = {'groups': [{
            'id': 'shop_group_' + 'f' * 24, 'basis': 'associated_share_source',
            'shop_ids': [A, B], 'primary_shop_id': B, 'category_id': ANIME,
            'target_ids': [row['target_id'] for row in self.catalog['targets'] if row['shop_id'] in (A, B)],
            'source_evidence_verified': True, 'same_store_identity_verified': False,
            'review_required': True}]}

    def test_directory_folds_only_display_and_explicit_search_keeps_original(self):
        result = self.data.directory({})
        self.assertEqual(result['associated_entry_count'], 1)
        primary = next(row for row in result['shops'] if row['shop_id'] == B)
        self.assertEqual(primary['related_shop_ids'], [A, B])
        self.assertTrue(primary['association_review_required'])
        searched = self.data.directory({'search': A})
        self.assertEqual([row['shop_id'] for row in searched['shops']], [A])
        self.assertEqual(searched['associated_entry_count'], 0)
        self.data.service.query.assert_not_called()

    def test_business_catalog_and_explicit_evidence_scope_remain_independent(self):
        self.assertIn(A, {row['shop_id'] for row in self.data._catalog()['shops']})
        result = self.data.shop_evidence({'shop_ids': [A]})
        self.assertEqual([row['shop_id'] for row in result['shops']], [A])
        self.assertEqual(result['shops'][0]['shop_name'], '误分类的店')

    def test_validation_reports_association_without_claiming_one_actual_store(self):
        original = deepcopy(self.catalog)
        result = self.data.verify_shops({'category': '二次元'})
        self.assertEqual(result['associated_groups'], 1)
        self.assertFalse(result['rows'][0]['same_store_identity_verified'])
        self.assertTrue(result['rows'][0]['review_required'])
        self.assertFalse(result['business_data_written'])
        self.assertFalse(result['website_collection_performed'])
        self.assertEqual(self.catalog, original)
        self.data.service.query.assert_not_called()

    def test_changed_category_invalidates_display_group(self):
        self.catalog['targets'][0]['shop_category'] = 'unclassified'
        self.assertEqual(self.data.directory({})['associated_entry_count'], 0)

    def test_tool_is_registered_and_rejects_unregistered_write_arguments(self):
        self.assertEqual(next(row for row in tool_catalog() if row['name'] == 'verify_shops')['mode'], 'read')
        value = {'action': 'tool', 'tool': 'verify_shops', 'arguments': {'category': '二次元'},
                 'answer': '核对店铺来源与分类。', 'next_question': ''}
        self.assertEqual(validate_step(value)['tool'], 'verify_shops')
        value['arguments']['delete'] = True
        with self.assertRaises(ValueError):
            validate_step(value)


class ShopVerifyHTTPTests(unittest.TestCase):
    def setUp(self):
        monitor = patch('pdd_monitor.agent_daily.DailyAgent.start', return_value=None)
        monitor.start()
        self.addCleanup(monitor.stop)
        OperationHTTPTests.setUp(self)
    close_server = OperationHTTPTests.close_server
    request = OperationHTTPTests.request
    settled = OperationHTTPTests.settled

    def test_original_directory_read_route_and_verify_are_consistent(self):
        directory = {'status': 'ok', 'targets': [], 'shop_categories': [],
                     'onboardings': [], 'shop_verification': {'groups': []}}
        self.collection.shop_directory = Mock(return_value=directory)
        code, result = self.request('GET', '/__pdd_shop_verify')
        self.assertEqual((code, result), (200, directory))
        self.assertEqual(self.request('GET', '/__pdd_shop_directory')[1], directory)
        self.assertEqual(self.collection.starts, [])
        self.assertEqual(self.collection.cancels, [])

    def test_foreign_origin_and_unaccepted_query_never_start_validation(self):
        self.collection.shop_directory = Mock(side_effect=AssertionError('No invalid IO'))
        self.assertEqual(self.request('GET', '/__pdd_shop_verify', None, 'https://example.invalid')[0], 403)
        self.assertEqual(self.request('GET', '/__pdd_shop_verify?shop_id=all')[0], 422)
        self.collection.shop_directory.assert_not_called()

    def test_unavailable_evidence_preserves_business_state_and_hides_internal_details(self):
        self.collection.shop_directory = Mock(side_effect=OSError('private path and proof'))
        code, result = self.request('GET', '/__pdd_shop_verify')
        self.assertEqual(code, 503)
        self.assertNotIn('private', result['message'])
        self.assertEqual(self.collection.starts, [])


if __name__ == '__main__':
    unittest.main()
