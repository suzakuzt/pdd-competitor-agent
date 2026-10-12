"""Synthetic execution bridge tests: original skill runner, no real browser."""
from copy import deepcopy
from contextlib import closing
from pathlib import Path
import json
import http.client
from http.server import ThreadingHTTPServer
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from pdd_monitor.agent_operations import AgentOperations, FixedClient
from pdd_monitor.agent_service import AgentService
from scripts.collection_skill import CollectionError

A, B = 'shop_' + 'a' * 24, 'shop_' + 'b' * 24
CAT = 'category_' + 'c' * 24


class FakeCollection:
    def __init__(self):
        self.targets = [dict(shop_id=A, display_name='合成甲店', observed_shop_name='合成甲店', run_count=1, shop_category=CAT),
                        dict(shop_id=B, display_name='合成乙店', observed_shop_name='合成乙店', run_count=1, shop_category=CAT)]
        self.jobs = {A: [], B: []}
        self.starts, self.cancels = [], []
        self.finish = True
        self.mode = 'local_chrome'
        self.foreign = False
        self.rejection = None
        self.no_receipt = False
        self.state = {'batch_runs': []}
        self.lock = threading.RLock()

    def start_loop(self):
        pass

    def shop_directory(self):
        return dict(status='ok', targets=deepcopy(self.targets), shop_categories=[{'id': CAT, 'label': '二次元'}])

    def status(self, shop_id):
        jobs = deepcopy(self.jobs[shop_id])
        if self.foreign:
            jobs.append(dict(id='collect_' + 'd' * 32, shop_id=B if shop_id == A else A, kind='shop', status='queued'))
        return dict(shop_id=shop_id, jobs=jobs, latest_job=next((r for r in reversed(jobs) if r['kind'] == 'shop'), None),
                    latest_sku_batch_job=next((r for r in reversed(jobs) if r['kind'] == 'sku_batch'), None),
                    browser_mode=self.mode, local_worker_available=self.mode == 'local_chrome')

    def start(self, payload):
        self.starts.append(deepcopy(payload))
        if self.rejection:
            return 409, {'message': self.rejection}
        job = dict(id='collect_' + format(len(self.starts), '032x'), **payload,
                   status='complete' if self.finish else 'queued', dashboard_built=self.finish)
        self.jobs[payload['shop_id']].append(job)
        return 202, {} if self.no_receipt else {'job': deepcopy(job), 'message': '合成任务已接收'}

    def cancel(self, payload):
        self.cancels.append(deepcopy(payload))
        for job in self.jobs[payload['shop_id']]:
            if job['id'] == payload['id']:
                job.update(status='cancelled')
        return 200, {'message': '合成停止请求已接收'}


class OperationTests(unittest.TestCase):
    def test_old_failed_page_receipt_refreshes_only_exact_saved_run_reference_without_replay_or_rewrite(self):
        token='f'*48;run='run_'+'e'*24;jobid='collect_'+'d'*32
        job={'id':jobid,'shop_id':A,'kind':'shop','status':'complete','reason':'dashboard_build_failed','dashboard_built':False,'receipt':{'ok':True,'status':'finished','new_run':{'shop_id':A,'run_id':run}}}
        self.collection.jobs[A]=[job]
        receipt=dict(operation=True,request_id=token,status='paused',targets=[{'shop_id':A,'shop_name':'合成甲店'},{'shop_id':B,'shop_name':'合成乙店'}],rows=[{'shop_id':A,'job':{k:v for k,v in job.items() if k!='receipt'}}],cancel_requested=False,message='原页面更新失败')
        self.ops.save(receipt);before=(self.ops.directory/(token+'.json')).read_bytes()
        result=self.ops.result(token)[1]
        self.assertEqual(result['status'],'paused')
        self.assertEqual(result['rows'][0]['job']['saved_run_id'],run)
        self.assertFalse(result['rows'][0]['job']['dashboard_built'])
        self.assertEqual((self.ops.directory/(token+'.json')).read_bytes(),before)
        self.assertEqual(self.collection.starts,[])
        self.assertEqual(self.collection.cancels,[])
        # Missing child evidence stays unknown; another task is never substituted.
        self.collection.jobs[A]=[]
        self.assertNotIn('saved_run_id',self.ops.result(token)[1]['rows'][0]['job'])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='pdd_AGENT_EXECUTION_SYNTHETIC_')
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        (self.project / 'pdd_monitor').mkdir()
        (self.project / 'pdd_monitor/collection_service.py').write_text('# synthetic')
        (self.project / 'data').mkdir()
        with closing(sqlite3.connect(self.project / 'data/monitor.sqlite3')) as db:
            db.executescript('CREATE TABLE shops(shop_id TEXT,shop_name TEXT); CREATE TABLE runs(run_id TEXT,shop_id TEXT);')
            db.executemany('INSERT INTO shops VALUES (?,?)', [(A, '合成甲店'), (B, '合成乙店')])
            db.executemany('INSERT INTO runs VALUES (?,?)', [('run_a', A), ('run_b', B)])
            db.commit()
        self.collection = FakeCollection()
        self.ops = AgentOperations(self.project, self.collection, poll_seconds=.01)

    def settled(self, request_id):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            result = self.ops.result(request_id)[1]
            if result['status'] not in ('running', 'cancelling'):
                return result
            time.sleep(.01)
        self.fail('Synthetic worker did not settle')

    def test_exact_target_ignores_selected_shop_and_never_calls_model(self):
        planner = Mock()
        service = AgentService(self.project, planner, query_factory=Mock(side_effect=AssertionError('Snapshot forbidden')), operations=self.ops)
        code, accepted = service.start({'shop_id': A, 'message': '帮我采集合成乙店数据'})
        self.assertEqual(code, 202)
        self.assertEqual(self.settled(accepted['request_id'])['status'], 'completed')
        self.assertEqual(self.collection.starts, [{'shop_id': B, 'kind': 'shop'}])
        planner.plan.assert_not_called()
        service.query_factory.assert_not_called()

    def test_actual_display_label_separator_variants_bind_exact_current_category(self):
        directory, shops = self.ops.catalog()
        for label in ('合成甲店 · 二次元', '合成甲店·二次元', '合成甲店 ·二次元', '合成甲店· 二次元'):
            parsed = self.ops.parse('采集' + label, directory, shops)
            self.assertEqual(parsed, ('start', 'shop', [{'shop_id': A, 'shop_name': '合成甲店'}]), label)
        self.assertEqual(self.collection.starts, [])

    def test_wrong_or_removed_category_label_is_not_silently_stripped(self):
        self.assertEqual(self.ops.start({'message': '采集合成甲店·宠物'})[1]['status'], 'clarify')
        self.collection.targets[0]['shop_category'] = 'unclassified'
        self.assertEqual(self.ops.start({'message': '采集合成甲店·二次元'})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_duplicate_decorated_name_remains_ambiguous(self):
        self.collection.targets[1].update(display_name='合成甲店', observed_shop_name='合成甲店')
        self.assertEqual(self.ops.start({'message': '采集合成甲店·二次元'})[1]['status'], 'awaiting_choice')
        self.assertEqual(self.collection.starts, [])

    def test_real_dot_in_registered_shop_name_is_preserved(self):
        self.collection.targets[0].update(display_name='合成·甲店', observed_shop_name='合成·甲店')
        directory, shops = self.ops.catalog()
        parsed = self.ops.parse('采集合成·甲店·二次元', directory, shops)
        self.assertEqual(parsed[2], [{'shop_id': A, 'shop_name': '合成·甲店'}])
        self.assertEqual(self.collection.starts, [])

    def test_legacy_query_envelope_returns_readable_refresh_notice_before_execution(self):
        planner = Mock()
        factory = Mock(side_effect=AssertionError('Snapshot forbidden'))
        service = AgentService(self.project, planner, query_factory=factory, operations=self.ops)
        code, accepted = service.start({'shop_id': A, 'message': '采集合成乙店·二次元', 'history': [], 'last_observation_ids': []})
        self.assertEqual(code, 202)
        code, result = service.result(accepted['request_id'])
        self.assertEqual(result['status'], 'completed')
        self.assertIn('Ctrl+F5', result['answer'])
        self.assertIn('尚未启动采集', result['answer'])
        self.assertEqual(result['scope'], {'shop_id': A, 'run_ids': []})
        self.assertEqual(result['observation_ids'], [])
        self.assertFalse(result['website_collection_performed'])
        self.assertEqual(self.collection.starts, [])
        planner.plan.assert_not_called()
        factory.assert_not_called()

    def test_missing_partial_current_ordinal_conflict_and_injection_do_not_start(self):
        for message in ('采集当前店铺', '采集其他店铺', '采集合成', '采集第一家',
                        '采集', f'采集合成甲店 {B}', '不要采集合成甲店', '怎么采集合成甲店',
                        '例如采集合成甲店', '采集合成甲店并删除全部记录', '采集合成甲店; calc.exe'):
            code, result = self.ops.start({'message': message})
            self.assertEqual(result['status'], 'awaiting_choice' if message in ('采集', '采集合成') else 'clarify', message)
        self.assertEqual(self.collection.starts, [])

    def test_duplicate_name_requires_id(self):
        self.collection.targets[1]['display_name'] = '合成甲店'
        self.collection.targets[1]['observed_shop_name'] = '合成甲店'
        self.assertEqual(self.ops.start({'message': '采集合成甲店'})[1]['status'], 'awaiting_choice')
        _, receipt = self.ops.start({'message': f'采集 {B}'})
        self.settled(receipt['request_id'])
        self.assertEqual(self.collection.starts[0]['shop_id'], B)

    def test_category_reviews_concrete_list_then_serially_executes(self):
        _, plan = self.ops.start({'message': '帮我逐个采集二次元店铺数据 一个个采集'})
        self.assertEqual(plan['status'], 'awaiting_confirmation')
        self.assertEqual({row['shop_id'] for row in plan['targets']}, {A, B})
        self.assertEqual(self.collection.starts, [])
        _, receipt = self.ops.start({'operation_confirmation': plan['confirmation_token']})
        self.assertEqual(self.settled(receipt['request_id'])['status'], 'completed')
        self.assertEqual(len(self.collection.starts), 2)
        _, repeated = self.ops.start({'operation_confirmation': plan['confirmation_token']})
        self.assertEqual(repeated['request_id'], receipt['request_id'])
        self.assertEqual(len(self.collection.starts), 2)

    def test_category_never_starts_next_shop_before_first_finishes(self):
        self.collection.finish = False
        _, plan = self.ops.start({'message': '采集二次元店铺'})
        _, receipt = self.ops.confirm(plan['confirmation_token'])
        deadline = time.monotonic() + 1
        while not self.collection.starts and time.monotonic() < deadline:
            time.sleep(.01)
        time.sleep(.03)
        self.assertEqual(len(self.collection.starts), 1)
        self.ops.cancel(receipt['request_id'])
        result = self.settled(receipt['request_id'])
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(self.collection.starts), 1)
        self.assertEqual(self.collection.cancels[0]['shop_id'], self.collection.starts[0]['shop_id'])

    def test_changed_category_and_expired_confirmation_do_not_start(self):
        _, plan = self.ops.start({'message': '采集二次元店铺'})
        self.collection.targets[1]['shop_category'] = 'unclassified'
        self.assertEqual(self.ops.confirm(plan['confirmation_token'])[1]['status'], 'clarify')
        self.ops.plans[plan['confirmation_token']]['created'] -= 901
        self.assertEqual(self.ops.confirm(plan['confirmation_token'])[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_deleted_alias_identity_conflict_and_no_history_excluded(self):
        for flag in ('is_deleted', 'identity_conflict'):
            self.collection.targets[1][flag] = True
            self.assertEqual(self.ops.start({'message': '采集合成乙店'})[1]['status'], 'clarify')
            del self.collection.targets[1][flag]
        self.collection.targets[1]['run_count'] = 0
        self.assertEqual(self.ops.start({'message': '采集合成乙店'})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])

    def test_fresh_deleted_guard_blocks_even_after_preview(self):
        _, plan = self.ops.start({'message': '采集二次元店铺'})
        with patch('pdd_monitor.agent_operations.require_active_shop', side_effect=ValueError('店铺已删除')):
            with self.assertRaisesRegex(ValueError, '已删除'):
                self.ops.confirm(plan['confirmation_token'])
        self.assertEqual(self.collection.starts, [])

    def test_sku_requires_explicit_batch_request(self):
        self.assertEqual(self.ops.start({'message': '补采 合成乙店 SKU'})[1]['status'], 'clarify')
        _, receipt = self.ops.start({'message': '批量补采 合成乙店 SKU'})
        self.settled(receipt['request_id'])
        self.assertEqual(self.collection.starts, [{'shop_id': B, 'kind': 'sku_batch'}])

    def test_progress_only_reads_and_stop_binds_exact_job(self):
        self.collection.finish = False
        _, receipt = self.ops.start({'message': '采集合成乙店'})
        deadline = time.monotonic() + 1
        while not self.collection.starts and time.monotonic() < deadline:
            time.sleep(.01)
        before = len(self.collection.starts)
        result = self.ops.start({'message': '查询 合成乙店 采集进度'})[1]
        self.assertEqual(result['rows'][0]['shop_id'], B)
        self.assertEqual(len(self.collection.starts), before)
        self.ops.start({'message': '停止 合成乙店 采集'})
        self.settled(receipt['request_id'])
        self.assertEqual(self.collection.cancels[0]['shop_id'], B)

    def test_original_existing_task_is_reused_without_new_start(self):
        self.collection.jobs[A] = [dict(id='collect_' + 'e' * 32, shop_id=A, kind='shop', status='queued')]
        _, receipt = self.ops.start({'message': '采集合成甲店'})
        deadline = time.monotonic() + 1
        while not self.ops.result(receipt['request_id'])[1]['rows'] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.collection.starts, [])
        self.ops.cancel(receipt['request_id'])
        self.settled(receipt['request_id'])

    def test_foreign_state_does_not_submit(self):
        self.collection.foreign = True
        _, receipt = self.ops.start({'message': '采集合成甲店'})
        self.assertEqual(self.settled(receipt['request_id'])['status'], 'paused')
        self.assertEqual(self.collection.starts, [])

    def test_unknown_submission_is_never_replayed_and_remains_paused(self):
        self.collection.no_receipt = True
        _, receipt = self.ops.start({'message': '采集合成甲店'})
        result = self.settled(receipt['request_id'])
        self.assertEqual(result['status'], 'paused')
        self.assertEqual(len(self.collection.starts), 1)
        self.ops.result(receipt['request_id'])
        self.assertEqual(len(self.collection.starts), 1)

    def test_partial_and_complete_without_publication_do_not_advance_queue(self):
        for status in ('partial', 'complete'):
            with self.subTest(status=status):
                self.collection.starts = []
                self.collection.jobs = {A: [], B: []}
                original = self.collection.start
                def stopped(payload):
                    code, value = original(payload)
                    value['job'].update(status=status, dashboard_built=False)
                    return code, value
                with patch.object(self.collection, 'start', side_effect=stopped):
                    _, plan = self.ops.start({'message': '采集二次元店铺'})
                    _, receipt = self.ops.confirm(plan['confirmation_token'])
                    self.assertEqual(self.settled(receipt['request_id'])['status'], 'paused')
                    self.assertEqual(len(self.collection.starts), 1)

    def test_restart_recovers_receipt_without_resuming_or_posting(self):
        token = 'f' * 48
        receipt = dict(operation=True, request_id=token, status='running', kind='shop', targets=[{'shop_id': A, 'shop_name': '合成甲店'}], rows=[], cancel_requested=False, message='合成处理中')
        self.ops.save(receipt)
        other = AgentOperations(self.project, self.collection)
        self.assertEqual(other.result(token)[1]['status'], 'paused')
        self.assertEqual(self.collection.starts, [])
        self.assertEqual(other.result('../../etc/passwd')[0], 404)

    def test_iab_mode_never_submits_or_launches_fallback_browser(self):
        self.collection.mode = 'codex_iab'
        _, receipt = self.ops.start({'message': '采集合成甲店'})
        self.assertEqual(self.settled(receipt['request_id'])['status'], 'paused')
        self.assertEqual(self.collection.starts, [])

    def test_adapter_rejects_unrelated_actions(self):
        with self.assertRaises(CollectionError):
            FixedClient(self.collection).request('/exec', {'command': 'calc'})

    def test_non_operation_query_keeps_existing_query_service(self):
        self.assertIsNone(self.ops.start({'shop_id': A, 'message': '销量前5'}))
        self.assertEqual(self.collection.starts, [])

    def test_sku_progress_does_not_start_another_batch(self):
        self.collection.jobs[B] = [dict(id='collect_' + 'e' * 32, shop_id=B, kind='sku_batch', status='partial')]
        value = self.ops.start({'message': '查询合成乙店SKU采集进度'})[1]
        self.assertEqual(value['rows'][0]['job']['kind'], 'sku_batch')
        self.assertEqual(value['rows'][0]['job']['status'], 'partial')
        self.assertEqual(self.collection.starts, [])

    def test_verified_typed_link_resolves_only_matching_registered_identity(self):
        from pdd_monitor.store import shop_identity_evidence
        url = 'https://mobile.yangkeduo.com/mall_page.html?mall_id=123456'
        identity = shop_identity_evidence({'sourceUrl': url})
        sid = identity['shop_id']
        self.collection.targets = [dict(shop_id=sid, display_name='合成链接店', run_count=1, shop_category=CAT,
                                       identity_kind=identity['identity_kind'], stable_identifier=identity['stable_identifier'])]
        directory, shops = self.ops.catalog()
        self.assertEqual(self.ops.parse('采集 ' + url, directory, shops)[2][0]['shop_id'], sid)
        self.assertEqual(self.ops.start({'message': '采集https://mobile.yangkeduo.com/mall_page.html?ps=unverified'})[1]['status'], 'clarify')
        self.assertEqual(self.collection.starts, [])


class OperationHTTPTests(unittest.TestCase):
    settled = OperationTests.settled

    def setUp(self):
        OperationTests.setUp(self)
        from contextlib import ExitStack
        from pdd_monitor import dashboard_runtime
        from pdd_monitor.agent_service import AgentService
        dist = self.project / 'dashboard/dist'
        dist.mkdir(parents=True)
        (dist / 'index.html').write_text('<!doctype html><title>SYNTHETIC</title>')
        self.server = None
        ready = threading.Event()
        def server_factory(address, handler):
            self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
            # Handler's origin validator uses this port, supplied to serve below.
            self.server.server_close()
            self.server = ThreadingHTTPServer(address, handler)
            ready.set()
            return self.server
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        class Offline:
            def __init__(self, *args, **kwargs): pass
            def start(self): pass
            def close(self): pass
        self.planner = Mock()
        self.planner.status.return_value = {'status': 'configuration_required', 'message': '合成模型未配置。'}
        self.service = AgentService(self.project, self.planner, query_factory=Mock(side_effect=AssertionError('Snapshot use forbidden')))
        self.patches = ExitStack()
        for name in ('artist_heat_service.ArtistHeatService', 'profit_service.ProfitService',
                     'competitor_service.CompetitorService', 'market_research_service.MarketResearchService',
                     'backup_scheduler.BackupScheduler'):
            self.patches.enter_context(patch('pdd_monitor.' + name, Offline))
        self.patches.enter_context(patch('pdd_monitor.agent_service.AgentService', return_value=self.service))
        self.patches.enter_context(patch('pdd_monitor.collection_service.CollectionService', return_value=self.collection))
        self.patches.enter_context(patch.object(dashboard_runtime, 'ThreadingHTTPServer', side_effect=server_factory))
        self.thread = threading.Thread(target=dashboard_runtime.serve, args=(self.project, self.port), daemon=True)
        self.thread.start()
        self.assertTrue(ready.wait(3))
        self.ops = self.service.operations
        self.ops.poll_seconds = .01
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.patches.close()

    def request(self, method, path, payload=None, origin=None):
        client = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        headers = {'Origin': origin or f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json'}
        client.request(method, path, body=json.dumps(payload) if payload is not None else None, headers=headers)
        response = client.getresponse()
        value = json.loads(response.read())
        code = response.status
        client.close()
        return code, value

    def test_real_query_route_executes_fixed_program_with_model_unconfigured(self):
        code, accepted = self.request('POST', '/__pdd_agent_query', {'shop_id': A, 'message': '采集合成乙店'})
        self.assertEqual(code, 202)
        result = self.settled(accepted['request_id'])
        self.assertEqual(result['status'], 'completed')
        code, response = self.request('GET', '/__pdd_agent_result?id=' + accepted['request_id'])
        self.assertEqual(code, 200)
        self.assertTrue(response['operation'])
        self.assertEqual(response['targets'][0]['shop_id'], B)
        self.assertEqual(self.collection.starts, [{'shop_id': B, 'kind': 'shop'}])
        self.planner.plan.assert_not_called()
        self.service.query_factory.assert_not_called()

    def test_cross_origin_and_unknown_operation_fields_never_start(self):
        self.assertEqual(self.request('POST', '/__pdd_agent_query', {'message': '采集合成甲店'}, 'https://outside.invalid')[0], 403)
        self.assertEqual(self.request('POST', '/__pdd_agent_query', {'message': '采集合成甲店', 'command': 'arbitrary'})[0], 422)
        self.assertEqual(self.collection.starts, [])

    def test_real_category_route_waits_for_bound_confirmation(self):
        code, plan = self.request('POST', '/__pdd_agent_query', {'message': '采集二次元店铺'})
        self.assertEqual(code, 200)
        self.assertEqual(plan['status'], 'awaiting_confirmation')
        self.assertEqual(self.collection.starts, [])
        code, accepted = self.request('POST', '/__pdd_agent_query', {'operation_confirmation': plan['confirmation_token']})
        self.assertEqual(code, 202)
        self.assertEqual(self.settled(accepted['request_id'])['status'], 'completed')
        self.assertEqual(len(self.collection.starts), 2)

    def test_real_status_reports_operations_separately_from_model_availability(self):
        code, state = self.request('GET', '/__pdd_agent_status')
        self.assertEqual(code, 200)
        self.assertEqual(state['status'], 'configuration_required')
        self.assertTrue(state['operation_available'])
        self.assertIn('collect_shop', state['capabilities'])

    def test_real_decorated_instruction_starts_only_resolved_shop(self):
        code, accepted = self.request('POST', '/__pdd_agent_query', {'message': '采集合成乙店·二次元'})
        self.assertEqual(code, 202)
        self.assertEqual(self.settled(accepted['request_id'])['status'], 'completed')
        self.assertEqual(self.collection.starts, [{'shop_id': B, 'kind': 'shop'}])

    def test_real_old_page_gets_refresh_answer_instead_of_unaccepted_query_error(self):
        code, accepted = self.request('POST', '/__pdd_agent_query', {'message': '采集合成乙店·二次元', 'shop_id': A, 'history': [], 'last_observation_ids': []})
        self.assertEqual(code, 202)
        code, result = self.request('GET', '/__pdd_agent_result?id=' + accepted['request_id'])
        self.assertEqual(code, 200)
        self.assertEqual(result['status'], 'completed')
        self.assertIn('刷新网页', result['answer'])
        self.assertEqual(self.collection.starts, [])


if __name__ == '__main__':
    unittest.main()
