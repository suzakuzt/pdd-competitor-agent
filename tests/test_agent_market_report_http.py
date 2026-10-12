from unittest.mock import Mock, patch
import unittest

from tests.test_agent_operations import OperationHTTPTests


class MarketReportHTTPTests(unittest.TestCase):
    def setUp(self):
        for name in ('pdd_monitor.agent_daily.DailyAgent.start', 'pdd_monitor.agent_market_report_service.AgentMarketReportService.start'):
            hook = patch(name, return_value=None)
            hook.start()
            self.addCleanup(hook.stop)
        OperationHTTPTests.setUp(self)
    close_server = OperationHTTPTests.close_server
    request = OperationHTTPTests.request
    settled = OperationHTTPTests.settled

    def test_only_same_origin_get_returns_read_only_report(self):
        data = dict(status='complete', report=dict(report_version='agent_market_report_v2', scope_label='二次元'))
        with patch('pdd_monitor.agent_market_report_service.AgentMarketReportService.status', return_value=data):
            code, result = self.request('GET', '/__pdd_agent_market_report')
        self.assertEqual((code,result), (200,data))
        self.assertEqual(self.collection.starts, [])
        self.assertEqual(self.collection.cancels, [])

    def test_foreign_origin_and_extra_parameters_do_not_run_report(self):
        with patch('pdd_monitor.agent_market_report_service.AgentMarketReportService.status', side_effect=AssertionError('No invalid source read')) as read:
            self.assertEqual(self.request('GET','/__pdd_agent_market_report',None,'https://example.invalid')[0],403)
            self.assertEqual(self.request('GET','/__pdd_agent_market_report?category=all')[0],400)
            read.assert_not_called()

    def test_report_generation_has_no_post_business_action(self):
        code, _ = self.request('POST','/__pdd_agent_market_report',{})
        self.assertGreaterEqual(code,400)
        self.assertEqual(self.collection.starts, [])


if __name__ == '__main__':
    unittest.main()
