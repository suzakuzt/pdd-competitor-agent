"""No production state; exercise every conversation preflight path."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from pdd_monitor.agent_duplicate import duplicate_confirmation
from pdd_monitor.agent_business import AgentBusiness
from tests.test_agent_operations import OperationTests, A, B


def known(sid=A, **extra):
    return dict(shop_id=sid, shop_name='合成甲店', deleted=False, identity_verified=True,
                target_id=None, history_count=2, latest_complete_at='2026-10-11T08:00:00+08:00',
                latest_complete_cards=12, active_job=None, **extra)


class AgentDuplicateTests(unittest.TestCase):
    setUp = OperationTests.setUp

    def enable_check(self, rows=None):
        rows = rows if rows is not None else {A: known(), B: known(B)}
        self.collection.check_duplicate = Mock(side_effect=lambda payload: (200, {
            'status': 'ok', 'result': 'existing', 'matches': [deepcopy(rows[payload['shop_id']])]}))

    def test_exact_known_shop_waits_then_reuses_one_original_execution(self):
        self.enable_check()
        code, review = self.ops.start({'message': '采集合成甲店'})
        self.assertEqual(code, 200)
        self.assertEqual(review['status'], 'awaiting_confirmation')
        self.assertEqual(review['confirmation_label'], '确认更新')
        self.assertEqual(review['duplicate_checks'][0]['latest_complete_cards'], 12)
        self.assertEqual(self.collection.starts, [])
        code, accepted = self.ops.confirm(review['confirmation_token'])
        self.assertEqual(code, 202)
        self.assertEqual(self.ops.confirm(review['confirmation_token'])[1]['request_id'], accepted['request_id'])
        self.assertEqual(OperationTests.settled(self, accepted['request_id'])['status'], 'completed')

    def test_ongoing_job_does_not_prepare_another_collection(self):
        self.enable_check({A: {**known(), 'active_job': {'id': 'collect_'+'f'*32, 'status': 'running'}}})
        result = self.ops.start({'message': '采集合成甲店'})[1]
        self.assertEqual(result['status'], 'clarify')
        self.assertIn('已有采集', result['message'])
        self.assertEqual(self.collection.starts, [])

    def test_business_preparation_shares_existing_confirmation_without_execution(self):
        self.enable_check()
        service = SimpleNamespace(project=self.project, operations=self.ops, planner=None)
        business = AgentBusiness(service)
        _, review = business.prepare('workspace_collect', [{'shop_id': A, 'shop_name': '合成甲店'}], '准备采集。')
        self.assertEqual(review['confirmation_label'], '确认更新')
        self.assertIn('保留历史', review['message'])
        self.assertEqual(review['duplicate_checks'][0]['shop_id'], A)
        self.assertEqual(self.collection.starts, [])

    def test_deleted_and_foreign_scope_fail_before_token(self):
        self.enable_check({A: {**known(), 'deleted': True}})
        with self.assertRaises(ValueError):
            duplicate_confirmation(self.collection, [{'shop_id': A, 'shop_name': '合成甲店'}])
        self.collection.check_duplicate = Mock(return_value=(200, {'status': 'ok', 'result': 'existing', 'matches': [known(B)]}))
        with self.assertRaises(ValueError):
            duplicate_confirmation(self.collection, [{'shop_id': A, 'shop_name': '合成甲店'}])
        self.assertEqual(self.collection.starts, [])

    def test_guided_choice_keeps_same_original_confirmation(self):
        self.enable_check()
        _, choice = self.ops.start({'message': '采集'})
        option = next(row['id'] for row in choice['choices'] if row['label'] == '合成甲店')
        _, review = self.ops.start({'operation_choice': {'token': choice['dialogue_token'], 'option': option}})
        self.assertEqual(review['status'], 'awaiting_confirmation')
        self.assertEqual(review['confirmation_label'], '确认更新')
        self.assertEqual(len(review['duplicate_checks']), 1)
        self.assertEqual(self.collection.starts, [])

    def test_repeated_target_rejected_without_mutation(self):
        self.enable_check()
        with self.assertRaises(ValueError):
            duplicate_confirmation(self.collection, [{'shop_id': A, 'shop_name': '合成甲店'}]*2)
        self.assertEqual(self.collection.starts, [])


if __name__ == '__main__':
    unittest.main()
