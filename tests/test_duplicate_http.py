"""Real request guards and route, using the isolated server fixture."""
from unittest.mock import Mock
import sqlite3
import unittest
from tests.test_agent_operations import OperationHTTPTests, A


class DuplicateHTTPTests(unittest.TestCase):
    setUp = OperationHTTPTests.setUp
    close_server = OperationHTTPTests.close_server
    request = OperationHTTPTests.request
    settled = OperationHTTPTests.settled

    def test_same_origin_reads_only_bounded_preflight(self):
        value = {'status': 'ok', 'kind': 'shop_duplicate', 'result': 'existing', 'duplicate': True, 'matches': []}
        self.collection.check_duplicate = Mock(return_value=(200, value))
        code, result = self.request('POST', '/__pdd_shop_duplicate_check', {'shop_id': A})
        self.assertEqual(code, 200)
        self.assertEqual(result, value)
        self.collection.check_duplicate.assert_called_once_with({'shop_id': A})
        self.assertEqual(self.collection.starts, [])
        self.assertEqual(self.collection.cancels, [])

    def test_foreign_origin_cannot_read_or_start(self):
        self.collection.check_duplicate = Mock(side_effect=AssertionError('No cross-origin IO'))
        self.assertEqual(self.request('POST', '/__pdd_shop_duplicate_check', {'shop_id': A}, 'https://example.invalid')[0], 403)
        self.collection.check_duplicate.assert_not_called()

    def test_invalid_input_and_unavailable_state_return_business_copy(self):
        self.collection.check_duplicate = Mock(side_effect=ValueError('private internal parser'))
        code, result = self.request('POST', '/__pdd_shop_duplicate_check', {'extra': True})
        self.assertEqual(code, 422)
        self.assertNotIn('private', result['message'])
        self.collection.check_duplicate = Mock(side_effect=OSError('C:/private/state.json'))
        code, result = self.request('POST', '/__pdd_shop_duplicate_check', {'shop_id': A})
        self.assertEqual(code, 503)
        self.assertNotIn('C:/', result['message'])
        self.assertEqual(self.collection.starts, [])

    def test_database_error_keeps_input_without_exposing_internal_details(self):
        self.collection.check_duplicate = Mock(side_effect=sqlite3.OperationalError('private database path'))
        code, result = self.request('POST', '/__pdd_shop_duplicate_check', {'shop_id': A})
        self.assertEqual(code, 503)
        self.assertIn('保留输入', result['message'])
        self.assertNotIn('private', result['message'])
        self.assertEqual(self.collection.starts, [])
        self.assertEqual(self.collection.cancels, [])


if __name__ == '__main__':
    unittest.main()
