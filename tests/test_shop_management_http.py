"""Real dashboard HTTP management routes on one ephemeral fixture loopback port."""
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from pdd_monitor import dashboard_runtime
from pdd_monitor.competitor_registry import register_target, _target
from tests.test_shop_onboarding import FixtureService
from tests.test_tracking_runtime_http import OtherServiceStub


class OfflineBackupStub(OtherServiceStub):
    def start(self): pass
    def close(self): pass


class ShopManagementHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_shop_manage_http_SYNTHETIC_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        dist = self.project / 'dashboard/dist'; dist.mkdir(parents=True)
        (dist / 'index.html').write_text('<!doctype html><title>SYNTHETIC management fixture</title>', encoding='utf-8')
        source = self.project / 'dashboard/src'; source.mkdir(parents=True)
        (source / 'data.json').write_text('{"queries":{"runs":{"rows":[]}}}', encoding='utf-8')
        self.targets = [register_target(self.project, name, url)['target'] for name, url in (
            ('合成 HTTP 店 A', 'https://mobile.yangkeduo.com/mall_page.html?mall_id=10101'),
            ('合成 HTTP 店 B', 'https://mobile.yangkeduo.com/mall_page.html?mall_id=10102'))]
        self.originals = {path: path.read_bytes() for path in (self.project / 'state/competitors/targets').glob('*.json')}
        self.publisher_calls, self.capture_calls, self.errors = [], [], []
        self.server, self.patchers = None, []
        ready = threading.Event()
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0)); self.port = reservation.getsockname()[1]
        real_connection = socket.create_connection
        def loopback_only(address, *args, **kwargs):
            self.assertEqual(address, ('127.0.0.1', self.port))
            return real_connection(address, *args, **kwargs)
        def server_factory(address, handler):
            self.assertEqual(address, ('127.0.0.1', self.port))
            self.server = ThreadingHTTPServer(address, handler); ready.set(); return self.server
        def collection_factory(project, publisher=None, *, autostart=True):
            self.assertFalse(autostart)
            def runner(job):
                self.capture_calls.append(job)
                raise AssertionError('Synthetic HTTP management must not operate a browser')
            self.collection = FixtureService(project, publisher=publisher, runner=runner, autostart=False)
            self.collection.start_loop = lambda: None
            return self.collection
        for patcher in (
            patch.object(sqlite3, 'connect', side_effect=AssertionError('Business database use forbidden')),
            patch.object(socket, 'create_connection', side_effect=loopback_only),
            patch('pdd_monitor.artist_heat_service.ArtistHeatService', OtherServiceStub),
            patch('pdd_monitor.profit_service.ProfitService', OtherServiceStub),
            patch('pdd_monitor.agent_service.AgentService', OtherServiceStub),
            patch('pdd_monitor.backup_scheduler.BackupScheduler', OfflineBackupStub),
            patch('pdd_monitor.collection_service.CollectionService', side_effect=collection_factory),
            patch.object(dashboard_runtime, 'build_dashboard', side_effect=lambda project: self.publisher_calls.append(project)),
            patch.object(dashboard_runtime, 'ThreadingHTTPServer', side_effect=server_factory),
        ):
            patcher.start(); self.patchers.append(patcher)
        def serving():
            try: dashboard_runtime.serve(self.project, self.port)
            except Exception as error: self.errors.append(str(error)); ready.set()
        self.thread = threading.Thread(target=serving, daemon=True); self.thread.start()
        self.addCleanup(self.stop)
        self.assertTrue(ready.wait(3)); self.assertEqual(self.errors, [])

    def stop(self):
        if self.server:
            if self.thread.is_alive() and not self.errors: self.server.shutdown()
            self.server.server_close()
        self.thread.join(3)
        for patcher in reversed(self.patchers): patcher.stop()

    def request(self, method, path, payload=None, *, headers=None, raw=None):
        body = raw if raw is not None else (json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None)
        selected = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json', 'Sec-Fetch-Site': 'same-origin', **(headers or {})}
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=selected)
            result = connection.getresponse(); data = result.read()
            return result.status, json.loads(data), dict(result.getheaders())
        finally: connection.close()

    def directory(self):
        code, value, _ = self.request('GET', '/__pdd_shop_directory')
        self.assertEqual(code, 200); return value

    def payload(self, operation, category=None):
        directory = self.directory()
        row = next(row for row in directory['targets'] if row['target_id'] == self.targets[0]['target_id'])
        return {'operation': operation, 'target_id': row['target_id'], 'management_key': row['management_key'],
                'expected_revision': row['management_revision'], **({'shop_category': category} if category is not None else {})}

    def assert_untouched(self):
        self.assertEqual(self.publisher_calls, []); self.assertEqual(self.capture_calls, [])
        self.assertFalse((self.project / 'data').exists())
        for path, raw in self.originals.items(): self.assertEqual(path.read_bytes(), raw)

    def test_actual_handler_classifies_deletes_and_restores_complete_scoped_directory(self):
        for operation, category, deleted in (('category', 'old', False), ('delete', None, True), ('restore', None, False)):
            payload = self.payload(operation, category)
            code, result, headers = self.request('POST', '/__pdd_shop_manage', payload)
            self.assertEqual(code, 200, result)
            self.assertEqual(result['status'], 'ok'); self.assertEqual(result['receipt']['operation'], operation)
            self.assertEqual(result['receipt']['shop_id'], self.targets[0]['shop_id'])
            self.assertFalse(result['receipt']['history_deleted']); self.assertFalse(result['receipt']['website_collection_performed'])
            self.assertEqual(len(result['directory']['targets']), 2)
            own = next(row for row in result['directory']['targets'] if row['shop_id'] == self.targets[0]['shop_id'])
            other = next(row for row in result['directory']['targets'] if row['shop_id'] == self.targets[1]['shop_id'])
            self.assertEqual(own['is_deleted'], deleted); self.assertEqual(own['shop_category'], 'old')
            self.assertFalse(other['is_deleted']); self.assertEqual(other['shop_category'], 'unclassified')
            reread = self.directory()
            self.assertEqual(result['directory']['targets'], reread['targets'])
            self.assertEqual(result['directory']['management_revision'], reread['management_revision'])
            self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assert_untouched()

    def test_actual_handler_creates_custom_categories_and_uses_them_on_exact_shop(self):
        before = self.directory()
        code, created, _ = self.request('POST', '/__pdd_shop_manage', {
            'operation': 'category_create', 'category_name': '二次元',
            'expected_revision': before['management_revision']})
        self.assertEqual(code, 200, created)
        category = created['receipt']['category_id']
        self.assertEqual(created['receipt']['category_name'], '二次元')
        self.assertNotIn('target_id', created['receipt'])
        self.assertEqual(created['directory']['shop_categories'][-1], {'id': category, 'label': '二次元'})
        self.assertTrue(all(row['shop_category'] == 'unclassified' for row in created['directory']['targets']))
        code, saved, _ = self.request('POST', '/__pdd_shop_manage', self.payload('category', category))
        self.assertEqual(code, 200, saved)
        own = next(row for row in self.directory()['targets'] if row['target_id'] == self.targets[0]['target_id'])
        other = next(row for row in self.directory()['targets'] if row['target_id'] == self.targets[1]['target_id'])
        self.assertEqual(own['shop_category'], category)
        self.assertEqual(other['shop_category'], 'unclassified')
        for operation in ('delete', 'restore'):
            self.assertEqual(self.request('POST', '/__pdd_shop_manage', self.payload(operation))[0], 200)
        self.assertEqual(self.directory()['shop_categories'][-1]['label'], '二次元')
        self.assert_untouched()

    def test_category_create_http_rejects_invalid_origin_name_and_conflicting_revision(self):
        revision = self.directory()['management_revision']
        payload = {'operation': 'category_create', 'category_name': '宠物', 'expected_revision': revision}
        for data, headers, expected in ((payload, {'Origin': 'https://foreign.invalid'}, 403),
                ({**payload, 'category_name': ''}, None, 422),
                ({**payload, 'shop_id': self.targets[0]['shop_id']}, None, 422)):
            self.assertEqual(self.request('POST', '/__pdd_shop_manage', data, headers=headers)[0], expected)
        self.assertEqual(self.request('POST', '/__pdd_shop_manage', payload)[0], 200)
        path = self.project / 'state/competitors/shop_management.json'
        raw = path.read_bytes()
        code, conflict, _ = self.request('POST', '/__pdd_shop_manage', {**payload, 'category_name': '二次元'})
        self.assertEqual(code, 409)
        self.assertEqual(conflict['error_code'], 'revision_conflict')
        self.assertEqual(path.read_bytes(), raw)
        self.assert_untouched()

    def test_actual_handler_rejects_foreign_origin_bad_fields_and_stale_cas_without_writes(self):
        stale = self.payload('delete')
        for payload, headers, raw, expected in (
            (stale, {'Origin': 'https://foreign.invalid'}, None, 403),
            (stale, {'Host': f'foreign.invalid:{self.port}'}, None, 403),
            (stale, {'Content-Type': 'text/plain'}, None, 403),
            ({**stale, 'unrequested_field': True}, None, None, 422),
            (None, None, b'{"operation":"delete","operation":"restore"}', 422),
        ):
            code, result, _ = self.request('POST', '/__pdd_shop_manage', payload, headers=headers, raw=raw)
            self.assertEqual(code, expected); self.assertEqual(result['status'], 'failed')
            self.assertFalse((self.project / 'state/competitors/shop_management.json').exists())
        self.assertEqual(self.request('POST', '/__pdd_shop_manage', self.payload('category', 'new'))[0], 200)
        path = self.project / 'state/competitors/shop_management.json'; before = path.read_bytes()
        code, result, _ = self.request('POST', '/__pdd_shop_manage', stale)
        self.assertEqual(code, 409); self.assertEqual(result['error_code'], 'revision_conflict')
        self.assertEqual(path.read_bytes(), before); self.assertFalse(self.directory()['targets'][0]['is_deleted'])
        self.assert_untouched()

    def test_actual_handler_adds_fresh_link_after_delete_without_capturing_or_restoring_deleted_shop(self):
        self.assertEqual(self.request('POST', '/__pdd_shop_manage', self.payload('category', 'old'))[0], 200)
        self.assertEqual(self.request('POST', '/__pdd_shop_manage', self.payload('delete'))[0], 200)
        url = 'https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_FRESH_HTTP'
        candidate = _target('合成 HTTP 新店 C', url)
        self.assertFalse((self.project / 'state/competitors/targets' /
                          (candidate['target_id'] + '.json')).exists())
        code, queued, _ = self.request('POST', '/__pdd_collection_onboard',
                                       {'name': '合成 HTTP 新店 C', 'url': url})
        self.assertEqual(code, 202, queued)
        self.assertEqual(queued['target_id'], candidate['target_id'])
        self.assertEqual(queued['mode'], 'identity_only')
        self.assertEqual(queued['stage'], 'verify_storefront')
        self.assertIsNone(queued.get('shop_id'))
        self.assertNotIn('collection_job_id', queued)
        self.assertNotIn('collection_requested_at', queued)
        self.assertFalse(queued['can_collect'])
        self.assertEqual(queued['job']['kind'], 'probe')
        self.assertEqual(len(self.collection.state['jobs']), 1)
        job = self.collection.state['jobs'][0]
        self.assertEqual(job['url'], url)
        self.assertEqual(job['onboarding_id'], queued['id'])
        self.assertTrue(job['verify_storefront'])
        self.assertIsNone(job.get('shop_id'))
        directory = self.directory()
        self.assertEqual(len(directory['targets']), 3)
        own = next(row for row in directory['targets'] if row['target_id'] == self.targets[0]['target_id'])
        other = next(row for row in directory['targets'] if row['target_id'] == self.targets[1]['target_id'])
        new = next(row for row in directory['targets'] if row['target_id'] == candidate['target_id'])
        self.assertTrue(own['is_deleted']); self.assertEqual(own['shop_category'], 'old')
        self.assertFalse(other['is_deleted']); self.assertEqual(other['shop_category'], 'unclassified')
        self.assertFalse(new['is_deleted']); self.assertEqual(new['shop_category'], 'unclassified')
        self.assertIsNone(new.get('shop_id'))
        code, repeated, _ = self.request('POST', '/__pdd_collection_onboard', {'name': None, 'url': url})
        self.assertEqual(code, 202); self.assertEqual(repeated['id'], queued['id'])
        for payload in ({'target_id': self.targets[0]['target_id']},
                        {'name': None, 'url': self.targets[0]['source_url']}):
            code, blocked, _ = self.request('POST', '/__pdd_collection_onboard', payload)
            self.assertEqual(code, 409, blocked)
            self.assertEqual(blocked['error_code'], 'shop_deleted')
        self.assertEqual(len(self.collection.state['jobs']), 1)
        self.assertEqual(len(self.collection.state['onboardings']), 1)
        self.assertEqual(self.directory()['targets'], directory['targets'])
        self.assert_untouched()


if __name__ == '__main__': unittest.main(verbosity=2)
