from pathlib import Path
import tempfile
import threading
import unittest

from pdd_monitor.market_research import database_path
from pdd_monitor.market_research_service import MarketResearchService, allowed_market_research_request, decode_market_research_payload
from pdd_monitor.project_maintenance import maintenance_lock
from tests.test_market_research import birthday


class MarketResearchServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_market_service_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve()
        self.service = MarketResearchService(self.project)

    def test_same_origin_bounded_json_only(self):
        headers = {'Host': '127.0.0.1:8878', 'Origin': 'http://127.0.0.1:8878',
                   'Content-Type': 'application/json; charset=utf-8', 'Content-Length': '1000'}
        self.assertTrue(allowed_market_research_request(headers, 8878))
        self.assertTrue(allowed_market_research_request({**headers, 'Host': 'localhost:8878', 'Origin': 'http://localhost:8878'}, 8878))
        for key, value in [('Origin', 'null'), ('Origin', 'https://127.0.0.1:8878'),
                           ('Host', 'evil.test'), ('Content-Type', 'text/plain'),
                           ('Content-Length', '524289'), ('Content-Length', '0'),
                           ('Content-Length', 'bad'), ('Content-Length', '1_000'),
                           ('Content-Length', '+1000'), ('Transfer-Encoding', 'chunked'),
                           ('Sec-Fetch-Site', 'cross-site'), ('Referer', 'https://foreign.invalid/')]:
            with self.subTest(key=key, value=value):
                self.assertFalse(allowed_market_research_request({**headers, key: value}, 8878))

    def test_create_followup_and_conflict_envelopes(self):
        status, body = self.service.write({'action': 'upsert', 'expected_revision': 0, 'record': birthday()})
        self.assertEqual(status, 200)
        self.assertEqual(body['revision'], 1)
        data = self.service.data()
        self.assertEqual(data['status'], 'ok')
        record_id = data['records'][0]['record_id']
        status, body = self.service.write({'action': 'followup', 'expected_revision': 1,
                                         'record_id': record_id, 'product_notes': '筹备样品', 'followup_state': 'planning'})
        self.assertEqual(status, 200)
        self.assertEqual(body['revision'], 2)
        status, body = self.service.write({'action': 'upsert', 'expected_revision': 1, 'record': birthday()})
        self.assertEqual(status, 409)
        self.assertEqual(body['error'], 'revision_conflict')
        self.assertEqual(body['revision'], 2)

    def test_unknown_fields_bad_revision_and_bad_actions_rejected(self):
        payloads = [None, {}, {'action': 'delete', 'expected_revision': 0},
                    {'action': 'upsert', 'expected_revision': 0, 'record': birthday(), 'path': 'elsewhere'},
                    {'action': 'import', 'expected_revision': 0, 'records': []}]
        payloads += [{'action': 'upsert', 'expected_revision': value, 'record': birthday()} for value in (None, True, -1, '0')]
        for payload in payloads:
            with self.subTest(payload=payload):
                status, body = self.service.write(payload)
                self.assertEqual(status, 400)
                self.assertEqual(body['error'], 'validation_error')
        self.assertEqual(list(self.project.iterdir()), [])

    def test_strict_decoder_rejects_duplicate_nested_keys_nonfinite_and_size(self):
        for raw in (b'{"action":"upsert","action":"import"}',
                    b'{"record":{"kind":"birthday","kind":"activity"}}',
                    b'{"lead_days":NaN}', b'\xff', b'', b' ' * 524289):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                decode_market_research_payload(raw)
        self.assertEqual(decode_market_research_payload(b'{"records":[]}'), {'records': []})

    def test_existing_record_conflict_returns409_and_preserves_verified_birthday(self):
        self.service.write({'action': 'upsert', 'expected_revision': 0, 'record': birthday(market='日本')})
        status, body = self.service.write({'action': 'upsert', 'expected_revision': 1,
            'record': birthday(market='中国大陆', verification='pending', checked_at=None)})
        self.assertEqual(status, 409)
        self.assertEqual(body['error'], 'record_conflict')
        self.assertEqual(body['revision'], 1)
        self.assertEqual(self.service.data()['records'][0]['verification'], 'verified')

    def test_missing_and_invalid_db_statuses_differ(self):
        data = self.service.data()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['summary']['database_status'], 'not_created')
        path = database_path(self.project, create=True)
        path.write_bytes(b'invalid sqlite')
        data = self.service.data()
        self.assertEqual(data['status'], 'error')
        self.assertEqual(data['error'], 'database_unavailable')
        self.assertNotIn('records', data)
        status, body = self.service.write({'action': 'upsert', 'expected_revision': 0, 'record': birthday()})
        self.assertEqual(status, 503)
        self.assertEqual(body['error'], 'database_unavailable')

    def test_busy_returns409_without_mutation(self):
        entered, release = threading.Event(), threading.Event()
        def hold():
            with maintenance_lock(self.project):
                entered.set()
                release.wait(2)
        worker = threading.Thread(target=hold)
        worker.start()
        self.assertTrue(entered.wait(1))
        try:
            status, body = self.service.write({'action': 'upsert', 'expected_revision': 0, 'record': birthday()})
            self.assertEqual(status, 409)
            self.assertEqual(body['error'], 'maintenance_busy')
            self.assertFalse(database_path(self.project).exists())
        finally:
            release.set()
            worker.join(2)


if __name__ == '__main__':
    unittest.main()
