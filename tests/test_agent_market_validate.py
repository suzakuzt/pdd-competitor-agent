"""Fixed numerical worker boundaries and actual isolated-library checks."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from pdd_monitor import agent_market_validate as subject


PROJECT = Path(__file__).resolve().parents[1]


def records():
    return [dict(shop_id=sid, observation_id=index + 1,
                 ip='genshin' if index % 2 else 'demon_slayer',
                 form='badge' if index % 2 else 'acrylic_stand',
                 style=['cute'] if index % 2 else ['unknown'],
                 price_basis='plain_display' if index % 2 else 'coupon_display',
                 price_band='le10', price_value=float(index + 1),
                 sales_label='已拼', sales_value=index * 10,
                 title='原神可爱徽章' if index % 2 else '鬼灭之刃动漫立牌')
            for index, sid in enumerate(('shop_a', 'shop_a', 'shop_b', 'shop_b', 'shop_c', 'shop_c'))]


class MarketValidationBoundaryTests(unittest.TestCase):
    def test_input_records_are_unchanged(self):
        rows = records()
        before = deepcopy(rows)
        with patch.object(subject, '_runtime_paths', side_effect=FileNotFoundError):
            result = subject.verify_market_rows(PROJECT, rows)
        self.assertEqual(rows, before)
        self.assertEqual(result['status'], 'unavailable')

    def test_duplicate_original_record_rejected(self):
        rows = records()
        rows.append(deepcopy(rows[0]))
        with patch.object(subject.subprocess, 'run') as runner:
            self.assertEqual(subject.verify_market_rows(PROJECT, rows)['status'], 'unavailable')
        runner.assert_not_called()

    def test_invalid_fields_price_and_unresolved_scalar_rejected(self):
        edits = [dict(api_key='must_not_be_forwarded'), dict(price_value=float('nan')),
                 dict(price_value=-1), dict(price_basis='range_or_mixed'),
                 dict(price_band='gt30'), dict(observation_id=True), dict(style=['cute', 'cute'])]
        for edit in edits:
            with self.subTest(edit=edit):
                rows = records()
                rows[0].update(edit)
                with patch.object(subject.subprocess, 'run') as runner:
                    self.assertEqual(subject.verify_market_rows(PROJECT, rows)['status'], 'unavailable')
                runner.assert_not_called()

    def test_timeout_missing_environment_and_malformed_response_are_nonfatal(self):
        with patch.object(subject, '_runtime_paths', return_value=(PROJECT, Path('python.exe'), Path('worker.py'))):
            with patch.object(subject, '_execute_fixed', side_effect=subprocess.TimeoutExpired('worker', 30)):
                self.assertEqual(subject.verify_market_rows(PROJECT, records())['reason'], 'worker_timeout')
            with patch.object(subject, '_execute_fixed', return_value=subprocess.CompletedProcess([], 0, b'not json', b'secret traceback')):
                result = subject.verify_market_rows(PROJECT, records())
                self.assertEqual(result['status'], 'unavailable')
                self.assertNotIn('secret', json.dumps(result))

    def test_worker_uses_fixed_args_and_does_not_inherit_credentials(self):
        fake = dict(status='verified', versions=subject.EXPECTED_VERSIONS,
                    record_count=6, validation=dict(record_count=6), title_clusters=dict(status='completed', clusters=[]))
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'do-not-forward', 'HTTPS_PROXY': 'private', 'PYTHONPATH': 'private'}):
            with patch.object(subject, '_runtime_paths', return_value=(PROJECT, Path('fixed-python.exe'), Path('fixed-worker.py'))):
                with patch.object(subject, '_execute_fixed', return_value=subprocess.CompletedProcess([], 0, json.dumps(fake).encode(), b'')) as runner:
                    self.assertEqual(subject.verify_market_rows(PROJECT, records())['status'], 'verified')
        args, kwargs = runner.call_args
        self.assertEqual(args[0], ['fixed-python.exe', '-I', '-B', '-X', 'utf8', 'fixed-worker.py', '--worker', '--clusters'])
        self.assertEqual(kwargs['timeout'], 30)
        self.assertFalse(kwargs['shell'])
        self.assertNotIn('DEEPSEEK_API_KEY', kwargs['env'])
        self.assertNotIn('HTTPS_PROXY', kwargs['env'])
        self.assertNotIn('PYTHONPATH', kwargs['env'])
        self.assertEqual(kwargs['env']['NUMEXPR_NUM_THREADS'], '1')
        self.assertEqual(set(json.loads(kwargs['input'])) , {'version', 'records'})

    def test_response_cannot_claim_wrong_version_or_scope(self):
        for versions, count in (({'duckdb': '1.0'}, 6), (subject.EXPECTED_VERSIONS, 5)):
            packet = dict(status='verified', versions=versions, validation=dict(record_count=count), title_clusters={})
            with patch.object(subject, '_runtime_paths', return_value=(PROJECT, Path('python.exe'), Path('worker.py'))):
                with patch.object(subject, '_execute_fixed', return_value=subprocess.CompletedProcess([], 0, json.dumps(packet).encode(), b'')):
                    self.assertEqual(subject.verify_market_rows(PROJECT, records())['status'], 'unavailable')

    def test_malformed_verified_shapes_and_payload_budget_are_nonfatal(self):
        packets = [dict(status='verified', versions=subject.EXPECTED_VERSIONS, validation=[], title_clusters={}),
                   dict(status='verified', versions=subject.EXPECTED_VERSIONS, validation={'record_count': 6}, title_clusters=[])]
        for packet in packets:
            with self.subTest(packet=packet):
                with patch.object(subject, '_runtime_paths', return_value=(PROJECT, Path('python.exe'), Path('worker.py'))):
                    with patch.object(subject, '_execute_fixed', return_value=subprocess.CompletedProcess([], 0, json.dumps(packet).encode(), b'')):
                        self.assertEqual(subject.verify_market_rows(PROJECT, records())['status'], 'unavailable')
        with patch.object(subject, 'MAX_BYTES', 16):
            with patch.object(subject.subprocess, 'run') as runner:
                self.assertEqual(subject.verify_market_rows(PROJECT, records())['reason'], 'payload_budget')
                runner.assert_not_called()

    def test_python_reference_does_not_sum_sales(self):
        counts, prices = subject._python_reference(records())
        self.assertEqual(sum(counts['ip'].values()), 6)
        self.assertEqual(prices['plain_display'], {'count': 3, 'mean': 4.0, 'median': 4.0})
        self.assertNotIn('sales', counts)
        self.assertNotIn('sales', prices)

    def test_title_worker_timeout_retains_verified_statistics(self):
        packet = dict(status='verified', versions=subject.EXPECTED_VERSIONS,
                      validation=dict(record_count=6), title_clusters=dict(status='not_run', clusters=[]))
        with patch.object(subject, '_runtime_paths', return_value=(PROJECT, Path('python.exe'), Path('worker.py'))):
            with patch.object(subject, '_execute_fixed', side_effect=[subprocess.CompletedProcess([], 0, json.dumps(packet).encode(), b''), subprocess.TimeoutExpired('cluster-worker', 30)]):
                result = subject.verify_market_rows(PROJECT, records())
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['validation']['record_count'], 6)
        self.assertEqual(result['title_clusters']['status'], 'unavailable')
        self.assertEqual(result['title_clusters']['reason'], 'worker_timeout')

    @unittest.skipUnless(os.name == 'nt', 'Windows launcher timeout contract')
    def test_timeout_terminates_only_this_exact_worker_tree_and_closes_pipes(self):
        child = MagicMock(pid=4321, returncode=None)
        child.poll.return_value = None
        child.communicate.side_effect = [subprocess.TimeoutExpired('worker', 30), (b'', b'')]
        environment = subject._worker_environment()
        with patch.object(subject.subprocess, 'Popen', return_value=child):
            with patch.object(subject.subprocess, 'run') as terminator:
                with self.assertRaises(subprocess.TimeoutExpired):
                    subject._execute_fixed(['fixed-python.exe'], input=b'{}', stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=30, check=False, cwd=str(PROJECT),
                        env=environment, shell=False, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(terminator.call_args.args[0][-4:], ['/PID', '4321', '/T', '/F'])
        self.assertEqual(terminator.call_args.kwargs['timeout'], 5)
        child.kill.assert_called_once()
        child.stdin.close.assert_called_once()
        child.stdout.close.assert_called_once()
        child.stderr.close.assert_called_once()


@unittest.skipUnless((PROJECT / 'reports/market_intelligence_20261011/validation_env/Scripts/python.exe').is_file(), 'Pinned local validation env not installed')
class ActualMarketNumericalWorkerTests(unittest.TestCase):
    def test_actual_pinned_libraries_check_all_groups_and_title_clusters(self):
        rows = records()
        before = deepcopy(rows)
        actual = subject.verify_market_rows(PROJECT, rows)
        self.assertEqual(actual['status'], 'verified', actual)
        self.assertEqual(actual['versions'], subject.EXPECTED_VERSIONS)
        checked = actual['validation']
        self.assertEqual(checked['record_count'], 6)
        self.assertEqual(checked['price_stats']['plain_display'], {'count': 3, 'mean': 4.0, 'median': 4.0})
        self.assertEqual(checked['price_stats']['coupon_display'], {'count': 3, 'mean': 3.0, 'median': 3.0})
        self.assertEqual(sum(row['count'] for row in checked['intersection_counts']), 6)
        self.assertEqual(sum(row['count'] for row in checked['shop_counts']), 6)
        self.assertFalse(checked['sales_counters_summed'])
        clusters = actual['title_clusters']
        self.assertEqual(clusters['status'], 'completed', clusters)
        self.assertEqual(sum(row['count'] for row in clusters['clusters']), 6)
        self.assertLessEqual(len(clusters['clusters']), 12)
        self.assertFalse(clusters['customer_preference_validated'])
        self.assertFalse(clusters['visual_style_recognized'])
        self.assertFalse(actual['prediction_generated'])
        self.assertEqual(rows, before)
        repeated = subject.verify_market_rows(PROJECT, rows)
        self.assertEqual(clusters, repeated['title_clusters'])

    def test_empty_rows_and_unknown_prices_are_valid_without_invented_values(self):
        actual = subject.verify_market_rows(PROJECT, [])
        self.assertEqual(actual['status'], 'verified', actual)
        self.assertEqual(actual['validation']['record_count'], 0)
        self.assertEqual(actual['validation']['price_stats']['plain_display'], {'count': 0, 'mean': None, 'median': None})
        self.assertEqual(actual['title_clusters']['status'], 'insufficient_text')
        rows = records()
        for row in rows:
            row.update(price_basis='unknown', price_band='unknown', price_value=None)
        actual = subject.verify_market_rows(PROJECT, rows)
        self.assertEqual(actual['status'], 'verified', actual)
        self.assertEqual(actual['validation']['price_stats']['coupon_display']['count'], 0)
        self.assertIsNone(actual['validation']['price_stats']['coupon_display']['mean'])


if __name__ == '__main__':
    unittest.main()
