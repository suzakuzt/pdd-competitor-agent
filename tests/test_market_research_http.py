"""Actual research routes on an isolated loopback server and temporary project."""
from contextlib import closing, redirect_stdout
import http.client
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import io
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from pdd_monitor import dashboard_runtime, cli
from pdd_monitor.market_research import database_path
from pdd_monitor.market_research_service import MarketResearchService
from tests.test_market_research import birthday, activity


class OfflineServiceStub:
    def __init__(self, project, publisher=None):
        pass

    def start(self):
        pass

    def close(self):
        pass


class MarketResearchHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_research_http_SYNTHETIC_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve()
        dist = self.project / 'dashboard/dist'
        dist.mkdir(parents=True)
        (dist / 'index.html').write_text('<!doctype html><title>Isolated HTTP fixture</title>', encoding='utf-8')
        source = self.project / 'dashboard/src'
        source.mkdir(parents=True)
        (source / 'data.json').write_text('{"queries":{"runs":{"rows":[]}}}', encoding='utf-8')
        data = self.project / 'data'
        data.mkdir()
        for name in ('monitor.sqlite3', 'images.sqlite3'):
            (data / name).write_bytes(b'SYNTHETIC business fixture must stay untouched')
        self.preserved = {path: path.read_bytes() for path in (
            dist / 'index.html', source / 'data.json', data / 'monitor.sqlite3', data / 'images.sqlite3')}
        self.server, self.errors, self.patchers = None, [], []
        self.publisher = unittest.mock.Mock(side_effect=AssertionError('Research must not rebuild dashboard'))
        ready = threading.Event()
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            self.port = reservation.getsockname()[1]
        self.assertNotEqual(self.port, 8878)
        real_connect = socket.create_connection
        real_sqlite = sqlite3.connect
        def loopback_only(address, *args, **kwargs):
            self.assertEqual(address, ('127.0.0.1', self.port))
            return real_connect(address, *args, **kwargs)
        def research_only(path, *args, **kwargs):
            self.assertIn('research.sqlite3', str(path))
            return real_sqlite(path, *args, **kwargs)
        def server_factory(address, handler):
            self.assertEqual(address, ('127.0.0.1', self.port))
            self.server = ThreadingHTTPServer(address, handler)
            self.server.daemon_threads = True
            ready.set()
            return self.server
        for patcher in (
            patch.object(socket, 'create_connection', side_effect=loopback_only),
            patch.object(sqlite3, 'connect', side_effect=research_only),
            patch('pdd_monitor.artist_heat_service.ArtistHeatService', OfflineServiceStub),
            patch('pdd_monitor.profit_service.ProfitService', OfflineServiceStub),
            patch('pdd_monitor.agent_service.AgentService', OfflineServiceStub),
            patch('pdd_monitor.competitor_service.CompetitorService', OfflineServiceStub),
            patch('pdd_monitor.collection_service.CollectionService', OfflineServiceStub),
            patch('pdd_monitor.backup_scheduler.BackupScheduler', OfflineServiceStub),
            patch.object(dashboard_runtime, 'build_dashboard', self.publisher),
            patch.object(dashboard_runtime, 'ThreadingHTTPServer', side_effect=server_factory),
            patch.object(SimpleHTTPRequestHandler, 'log_message', lambda *args: None),
        ):
            patcher.start()
            self.patchers.append(patcher)
        def serving():
            try:
                dashboard_runtime.serve(self.project, self.port)
            except Exception as error:
                self.errors.append(str(error))
                ready.set()
        self.thread = threading.Thread(target=serving, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.assertTrue(ready.wait(3))
        self.assertEqual(self.errors, [])

    def stop(self):
        if self.server:
            if self.thread.is_alive() and not self.errors:
                self.server.shutdown()
            self.server.server_close()
        self.thread.join(3)
        for patcher in reversed(self.patchers):
            patcher.stop()

    def request(self, method, path='/__pdd_market_research', payload=None, *, headers=None, raw=None):
        body = raw if raw is not None else (json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None)
        selected = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json',
                    'Sec-Fetch-Site': 'same-origin', **(headers or {})}
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=selected)
            response = connection.getresponse()
            return response.status, json.loads(response.read()), dict(response.getheaders())
        finally:
            connection.close()

    def assert_untouched(self):
        self.publisher.assert_not_called()
        for path, expected in self.preserved.items():
            self.assertEqual(path.read_bytes(), expected)

    def test_actual_get_missing_storage_creates_nothing(self):
        status, data, headers = self.request('GET')
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['revision'], 0)
        self.assertEqual(data['summary']['database_status'], 'not_created')
        self.assertFalse((self.project / 'state').exists())
        self.assertFalse((self.project / 'reports').exists())
        self.assertEqual(headers['Cache-Control'], 'no-cache')
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assert_untouched()

    def test_actual_post_get_followup_cas_and_repeat_without_rebuild(self):
        status, receipt, _ = self.request('POST', payload={'action': 'upsert', 'expected_revision': 0, 'record': birthday()})
        self.assertEqual(status, 200)
        self.assertEqual(receipt['status'], 'saved')
        status, data, _ = self.request('GET')
        self.assertEqual(status, 200)
        self.assertEqual(data['revision'], 1)
        row = data['records'][0]
        original_digest = row['evidence_sha256']
        status, duplicate, _ = self.request('POST', payload={'action': 'upsert', 'expected_revision': 1, 'record': birthday()})
        self.assertEqual(status, 200)
        self.assertEqual(duplicate['status'], 'duplicate')
        status, changed, _ = self.request('POST', payload={'action': 'followup', 'expected_revision': 1,
            'record_id': row['record_id'], 'product_notes': '产品筹备笔记', 'followup_state': 'planning'})
        self.assertEqual(status, 200)
        self.assertEqual(changed['revision'], 2)
        status, conflict, _ = self.request('POST', payload={'action': 'upsert', 'expected_revision': 1, 'record': activity()})
        self.assertEqual(status, 409)
        self.assertEqual(conflict['error'], 'revision_conflict')
        status, data, _ = self.request('GET')
        self.assertEqual(data['records'][0]['evidence_sha256'], original_digest)
        self.assertEqual(data['records'][0]['product_notes'], '产品筹备笔记')
        self.assertEqual(data['counts']['total'], 1)
        self.assert_untouched()

    def test_actual_pending_manual_add_does_not_overwrite_verified_birthday(self):
        status, _, _ = self.request('POST', payload={'action': 'upsert', 'expected_revision': 0, 'record': birthday(market='日本')})
        self.assertEqual(status, 200)
        status, body, _ = self.request('POST', payload={'action': 'upsert', 'expected_revision': 1,
            'record': birthday(market='中国大陆', verification='pending', checked_at=None, birthday_month_day='01-01')})
        self.assertEqual(status, 409)
        self.assertEqual(body['error'], 'record_conflict')
        status, data, _ = self.request('GET')
        self.assertEqual(data['revision'], 1)
        self.assertEqual(data['counts']['total'], 1)
        self.assertEqual(data['records'][0]['verification'], 'verified')
        self.assertEqual(data['records'][0]['birthday_month_day'], '02-29')
        self.assert_untouched()

    def test_actual_get_rejects_shop_scope_and_foreign_origin(self):
        for path in ('/__pdd_market_research?shop_id=anything', '/__pdd_market_research?as_of_date=2026-10-08', '/__pdd_market_research?run_id=anything'):
            status, body, _ = self.request('GET', path)
            self.assertEqual(status, 422)
            self.assertEqual(body['error'], 'validation_error')
        for headers in ({'Origin': 'https://foreign.invalid'}, {'Host': f'foreign.invalid:{self.port}'},
                        {'Sec-Fetch-Site': 'cross-site'}, {'Referer': 'http://foreign.invalid/'}):
            status, body, _ = self.request('GET', headers=headers)
            self.assertEqual(status, 403)
            self.assertEqual(body['error'], 'request_forbidden')
        self.assertFalse((self.project / 'state').exists())
        self.assert_untouched()

    def test_actual_post_csrf_and_body_bounds_rejected_before_storage(self):
        payload = {'action': 'upsert', 'expected_revision': 0, 'record': birthday()}
        cases = [{'Origin': 'https://foreign.invalid'}, {'Origin': ''},
                 {'Host': f'foreign.invalid:{self.port}'}, {'Content-Type': 'text/plain'},
                 {'Content-Length': '524289'}, {'Content-Length': '0'},
                 {'Content-Length': '1_000'}, {'Transfer-Encoding': 'chunked'},
                 {'Sec-Fetch-Site': 'cross-site'}, {'Referer': 'http://foreign.invalid/'}]
        for headers in cases:
            with self.subTest(headers=headers):
                status, body, _ = self.request('POST', payload=payload, headers=headers)
                self.assertEqual(status, 403)
                self.assertEqual(body['error'], 'request_forbidden')
        self.assertFalse((self.project / 'state').exists())
        self.assert_untouched()

    def test_actual_post_strict_json_rejects_duplicates_nan_and_malformed(self):
        for raw in (b'{"action":"upsert","action":"import","expected_revision":0,"records":[]}',
                    b'{"action":"import","expected_revision":0,"records":[],"expected_revision":1}',
                    b'{"action":"upsert","expected_revision":NaN,"record":{}}',
                    b'{malformed}', b'\xff'):
            with self.subTest(raw=raw):
                status, body, _ = self.request('POST', raw=raw)
                self.assertEqual(status, 422)
                self.assertEqual(body['error'], 'validation_error')
        self.assertFalse((self.project / 'state').exists())
        self.assert_untouched()

    def test_actual_503_is_uncertain_if_failure_occurs_after_commit(self):
        original_write = MarketResearchService.write
        def commit_then_fail(instance, payload):
            status, result = original_write(instance, payload)
            if status == 200:
                raise RuntimeError('Injected post-commit response failure')
            return status, result
        with patch.object(MarketResearchService, 'write', commit_then_fail):
            status, body, _ = self.request('POST', payload={'action': 'upsert', 'expected_revision': 0, 'record': birthday()})
        self.assertEqual(status, 503)
        self.assertEqual(body['error'], 'database_unavailable')
        self.assertIn('尚未确认', body['message'])
        status, data, _ = self.request('GET')
        self.assertEqual(status, 200)
        self.assertEqual(data['revision'], 1)
        self.assertEqual(data['counts']['total'], 1)
        self.assert_untouched()

    def test_actual_corrupt_existing_db_returns503_without_empty_success(self):
        database_path(self.project, create=True).write_bytes(b'corrupt sqlite fixture')
        status, body, _ = self.request('GET')
        self.assertEqual(status, 503)
        self.assertEqual(body['error'], 'database_unavailable')
        self.assertNotIn('records', body)
        self.assert_untouched()

    def test_cli_list_and_import_use_separate_db_and_do_not_build(self):
        with redirect_stdout(io.StringIO()) as output:
            result = cli.main(['--data-dir', str(self.project / 'data'), 'market-research-list'])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue())['revision'], 0)
        self.assertFalse((self.project / 'state').exists())
        source = self.project / 'seed-SYNTHETIC.json'
        source.write_text(json.dumps([birthday()], ensure_ascii=False), encoding='utf-8')
        with redirect_stdout(io.StringIO()) as output:
            result = cli.main(['--data-dir', str(self.project / 'data'), 'market-research-import',
                              str(source), '--expected-revision', '0'])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue())['status'], 'saved')
        status, data, _ = self.request('GET')
        self.assertEqual(data['counts']['total'], 1)
        self.assert_untouched()


if __name__ == '__main__':
    unittest.main()
