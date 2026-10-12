from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import threading
import time
import unittest

from pdd_monitor.agent_market_report import build_market_dashboard
from pdd_monitor.agent_market_report_service import AgentMarketReportService
from pdd_monitor.agent_query import AgentQuery
from test_agent_market import snapshot, SHOPS, NOW, cards_for


class FullMarketReportTests(unittest.TestCase):
    def build(self, data=None, shops=None, **kwargs):
        return build_market_dashboard(AgentQuery(data or snapshot()), shops or SHOPS, now=kwargs.pop('now', NOW), **kwargs)

    def test_full_report_reconciles_prices_and_preserves_input(self):
        data = snapshot()
        before = deepcopy(data)
        report = self.build(data)
        self.assertEqual(report['report_version'], 'agent_market_report_v2')
        self.assertEqual(report['price_summary']['plain_display']['count'], 3)
        self.assertAlmostEqual(report['price_summary']['plain_display']['mean'], 55/3, places=5)
        self.assertEqual(report['price_summary']['plain_display']['median'], 15)
        self.assertEqual(report['price_summary']['coupon_display']['mean'], 20)
        self.assertEqual(report['cross_validation']['status'], 'passed')
        self.assertTrue(all(r['status'] == 'passed' for r in report['cross_validation']['checks']))
        self.assertEqual(len(report['sources']['observation_ids']), 7)
        self.assertEqual(data, before)
        json.dumps(report, ensure_ascii=False, allow_nan=False)

    def test_all_shops_top_five_single_call_and_evidence_matches(self):
        report = self.build()
        self.assertEqual([r['shop_id'] for r in report['shop_rows']], ['a', 'b'])
        a, b = report['shop_rows']
        self.assertEqual([r['sales_value'] for r in a['top_products']], [90, 70, 50, 40, 40])
        self.assertEqual(len(b['top_products']), 1)
        self.assertTrue(all(r['run_id'] == 'a-11' and r['shop_id'] == 'a' for r in a['top_products']))
        self.assertEqual(a['unknown_sales_listing_count'], 0)

    def test_mixed_metrics_have_separate_lists(self):
        data = snapshot()
        cards_for(data, 'a-11')[0].update(sales_label='已抢', sales_raw='已抢40件')
        a = self.build(data)['shop_rows'][0]
        self.assertEqual(a['ranking_basis'], 'separate_exact_public_metric_per_shop')
        self.assertEqual({r['sales_label'] for r in a['top_groups']}, {'已拼','已抢'})
        for group in a['top_groups']:
            self.assertTrue(all(r['sales_label'] == group['sales_label'] for r in group['products']))

    def test_missing_shop_preserved_not_inferred_from_another(self):
        report = self.build(shops=SHOPS + [dict(shop_id='c', shop_name='未采店C')])
        self.assertEqual(len(report['shop_rows']), 3)
        self.assertEqual(report['shop_rows'][2]['state'], 'no_complete_run')
        self.assertEqual(report['shop_rows'][2]['top_products'], [])
        self.assertIsNone(report['shop_rows'][2]['price_stats']['plain_display']['mean'])
        self.assertEqual(report['coverage']['missing_complete_shop_count'], 1)

    def test_partial_latest_never_replaces_complete_and_future_excluded(self):
        data = snapshot()
        run = deepcopy(data['queries']['runs']['rows'][0])
        run.update(run_id='a-partial', observed_from='2026-10-11T11:00:00+08:00', observed_to='2026-10-11T11:10:00+08:00', status='partial', end_boundary_observed=False)
        data['queries']['runs']['rows'].append(run)
        row = deepcopy(cards_for(data, 'a-11')[0])
        row.update(observation_id=100, run_id=run['run_id'], sales_value=9999, sales_raw='已拼9999件')
        data['queries']['observations']['rows'].append(row)
        report = self.build(data)
        self.assertEqual(report['shop_rows'][0]['reference_run_id'], 'a-11')
        self.assertNotIn(100, report['sources']['observation_ids'])
        old = self.build(data, now='2026-10-10T12:00:00+08:00')
        self.assertEqual(old['shop_rows'][0]['reference_run_id'], 'a-10')

    def test_trend_same_dates_and_missing_today_are_not_zero(self):
        report = self.build(now='2026-10-12T12:00:00+08:00')
        self.assertEqual(len(report['daily_trend']), 4)
        missing = report['daily_trend'][-1]
        self.assertEqual(missing['complete_shop_count'], 0)
        self.assertIsNone(missing['listing_count'])
        self.assertIsNone(missing['plain_mean'])
        self.assertIsNone(missing['confirmed_growth_count'])
        prior = report['daily_trend'][-2]
        self.assertEqual(prior['confirmed_growth_count'], 4)
        self.assertEqual(prior['confirmed_comparable_count'], 6)

    def test_full_300_shop_scope_no_twenty_shop_cap(self):
        template = snapshot()
        run, card = deepcopy(template['queries']['runs']['rows'][0]), deepcopy(template['queries']['observations']['rows'][0])
        runs, cards, shops = [], [], []
        for n in range(300):
            sid, rid, name = f's{n}', f'r{n}', f'测试店{n}'
            shops.append(dict(shop_id=sid, shop_name=name))
            runs.append(dict(run, run_id=rid, shop_id=sid, shop_name=name))
            cards.append(dict(card, observation_id=n+1, run_id=rid))
        data = dict(id='300:test', generatedAt=NOW, queries=dict(runs=dict(rows=runs), observations=dict(rows=cards)))
        report = self.build(data, shops=shops)
        self.assertEqual(len(report['shop_rows']), 300)
        self.assertEqual(report['coverage']['omitted_shop_count'], 0)
        self.assertEqual(report['price_summary']['plain_display']['shop_count'], 300)
        self.assertEqual(len(report['price_summary']['plain_display']['shop_price_medians']), 300)

    def test_unknowns_keep_denominator_and_title_style_is_not_image_claim(self):
        data = snapshot()
        for row in cards_for(data, 'a-11'):
            row['title'] = '未识别标题'
        report = self.build(data)
        unknown = next(r for r in report['ip_rows'] if r['key'] == 'unknown')
        self.assertEqual(unknown['listing_count'], 6)
        self.assertEqual(report['coverage']['title_style_unknown_count'], 6)
        self.assertFalse(report['cross_validation']['independent_merchant_identity_confirmed'])
        self.assertFalse(report['forecast']['prediction_generated'])

    def test_leave_one_shop_out_price_sensitivity(self):
        report = self.build()
        plain = report['price_summary']['plain_display']
        self.assertEqual(plain['leave_one_shop_out_median_min'], 15)
        self.assertEqual(plain['leave_one_shop_out_median_max'], 20)

    def test_reject_top_count_and_bad_scope(self):
        for value in (0, 21, True, '5'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.build(top_per_shop=value)
        with self.assertRaises(ValueError):
            self.build(shops=[SHOPS[0], SHOPS[0]])


class ReportServiceTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.project = Path(self.folder.name)
        (self.project/'dashboard/src').mkdir(parents=True)
        (self.project/'dashboard/src/data.json').write_text('{}')
        self.scope = dict(enabled=True, shop_ids=['a','b'], shop_names=['测试店A','测试店B'], category_label='二次元', revision=1)
        self.query = AgentQuery(snapshot())
        self.host = SimpleNamespace(project=self.project, daily=SimpleNamespace(scope=lambda: deepcopy(self.scope)), query=lambda: self.query)

    def wait(self, service):
        for _ in range(100):
            result = service.status()
            if result['status'] != 'running':
                return result
            time.sleep(.01)
        self.fail('report worker did not finish')

    def test_get_queues_only_one_read_worker_and_ready_uses_cache(self):
        release = threading.Event()
        calls = []
        def builder(query, shops, **kwargs):
            calls.append(shops)
            release.wait(1)
            return dict(scope={}, marker='facts')
        service = AgentMarketReportService(self.host, builder=builder, clock=lambda:_clock_for_test())
        self.assertEqual(service.status()['status'], 'running')
        self.assertEqual(service.status()['status'], 'running')
        release.set()
        self.assertEqual(self.wait(service)['status'], 'complete')
        self.assertEqual(service.status()['report']['scope_label'], '二次元')
        self.assertEqual(len(calls), 1)

    def test_scope_change_invalidates_in_flight_result(self):
        release = threading.Event()
        def builder(*args, **kwargs):
            release.wait(1)
            return dict(scope={})
        service = AgentMarketReportService(self.host, builder=builder, clock=lambda:_clock_for_test())
        service.status()
        self.scope.update(revision=2, shop_ids=['a'], shop_names=['测试店A'])
        release.set()
        for _ in range(100):
            if not service.busy:
                break
            time.sleep(.01)
        self.assertIsNone(service.report)
        self.assertIsNone(service.key)

    def test_failed_or_missing_scope_does_not_return_stale_report(self):
        def builder(*args, **kwargs):
            raise ValueError('secret technical detail')
        service = AgentMarketReportService(self.host, builder=builder, clock=lambda:_clock_for_test())
        result = self.wait(service)
        self.assertEqual(result['status'], 'failed')
        self.assertNotIn('secret', result['message'])
        self.scope['enabled'] = False
        self.assertEqual(service.status()['status'], 'needs_scope')


def _clock_for_test():
    from datetime import datetime
    return datetime.fromisoformat(NOW)
