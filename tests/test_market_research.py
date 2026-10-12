from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from pdd_monitor.market_research import (
    ResearchUnavailable, RevisionConflict, RecordConflict, build_research_queries, database_path,
    import_records, normalize_record, read_research, save_followup,
)
from pdd_monitor.project_maintenance import MaintenanceBusy, maintenance_lock


def birthday(**changes):
    return {'kind': 'birthday', 'title': '角色生日', 'ip_name': '测试作品',
            'ip_category': 'game', 'character_name': '测试角色', 'market': '中国大陆',
            'birthday_month_day': '02-29', 'verification': 'verified',
            'source_url': 'https://example.test/official/birthday', 'source_name': '测试官方来源',
            'checked_at': '2026-10-08T10:00:00+08:00',
            'evidence_summary': '临时目录测试证据，非真实研究资料。', **changes}


def activity(**changes):
    base = birthday(kind='activity', title='活动测试', character_name=None,
                    birthday_month_day=None, date_precision='day', start_date='2026-10-10',
                    end_date='2026-10-20')
    return {**base, **changes}


class MarketResearchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_market_research_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve()

    def query(self, sql, values=()):
        with closing(sqlite3.connect(database_path(self.project))) as connection:
            return connection.execute(sql, values).fetchall()

    def test_missing_read_and_queries_create_nothing(self):
        before = list(self.project.iterdir())
        data = read_research(self.project, '2026-10-08')
        self.assertEqual(data['revision'], 0)
        self.assertEqual(data['summary']['database_status'], 'not_created')
        self.assertEqual(data['records'], [])
        queries = build_research_queries(self.project, '2026-10-08')
        self.assertEqual(set(queries), {'market_research_records', 'market_research_summary'})
        source = queries['market_research_records']['source']
        self.assertEqual(source['files'], [])
        self.assertEqual(source['timezone'], 'Asia/Shanghai')
        self.assertEqual(len(source['snapshot_sha256']), 64)
        self.assertEqual(list(self.project.iterdir()), before)

    def test_separate_db_delete_full_and_exact_import_idempotent(self):
        (self.project / 'data').mkdir()
        for name in ('monitor.sqlite3', 'images.sqlite3'):
            (self.project / 'data' / name).write_bytes(b'untouched-test-fixture')
        first = import_records(self.project, [birthday()], expected_revision=0)
        self.assertEqual(first['status'], 'saved')
        second = import_records(self.project, [birthday()], expected_revision=1)
        self.assertEqual(second['status'], 'duplicate')
        self.assertEqual(second['revision'], 1)
        self.assertEqual(self.query('SELECT count(*) FROM research_versions'), [(1,)])
        self.assertEqual(self.query('PRAGMA journal_mode'), [('delete',)])
        # FULL is the connection's SQLite default and is explicitly set on writes.
        self.assertEqual(self.query('PRAGMA synchronous'), [(2,)])
        self.assertEqual(self.query('PRAGMA foreign_key_check'), [])
        for name in ('monitor.sqlite3', 'images.sqlite3'):
            self.assertEqual((self.project / 'data' / name).read_bytes(), b'untouched-test-fixture')

    def test_evidence_revision_append_and_followup_independent(self):
        initial = birthday(product_notes='初始产品笔记')
        receipt = import_records(self.project, [initial], expected_revision=0)
        record_id = receipt['record_ids'][0]
        old_evidence = self.query('SELECT evidence_json FROM research_versions')[0][0]
        result = save_followup(self.project, {'record_id': record_id, 'product_notes': '实际产品跟进',
            'lead_days': 35, 'followup_state': 'planning'}, expected_revision=1)
        self.assertEqual(result['revision'], 2)
        self.assertEqual(self.query('SELECT evidence_json FROM research_versions'), [(old_evidence,)])
        revised = {**initial, 'record_id': record_id, 'evidence_summary': '重新核对来源补充事实。',
                   'product_notes': '旧导入备注不覆盖跟进', 'lead_days': 1}
        result = import_records(self.project, [revised], expected_revision=2)
        self.assertEqual(result['revised'], 1)
        row = read_research(self.project, '2026-10-08')['records'][0]
        self.assertEqual(row['product_notes'], '实际产品跟进')
        self.assertEqual(row['lead_days'], 35)
        self.assertEqual(row['followup_state'], 'planning')
        self.assertEqual(row['version'], 2)
        self.assertEqual(row['followup_version'], 2)
        self.assertEqual(self.query('SELECT evidence_json FROM research_versions WHERE version=1'), [(old_evidence,)])
        # Reverting evidence adds a version; it cannot rewrite or erase history.
        import_records(self.project, [{**initial, 'record_id': record_id}], expected_revision=3)
        self.assertEqual(self.query('SELECT count(*) FROM research_versions'), [(3,)])
        same = save_followup(self.project, {'record_id': record_id, 'product_notes': '实际产品跟进',
            'lead_days': 35, 'followup_state': 'planning'}, expected_revision=4)
        self.assertEqual(same['status'], 'duplicate')
        self.assertEqual(same['revision'], 4)

    def test_revision_cas_and_whole_batch_rollback(self):
        first = import_records(self.project, [birthday()], expected_revision=0)
        before = database_path(self.project).read_bytes()
        with self.assertRaises(RevisionConflict):
            import_records(self.project, [activity()], expected_revision=0)
        self.assertEqual(database_path(self.project).read_bytes(), before)
        bad_id = activity(record_id='activity_' + 'a' * 32)
        with self.assertRaises(ValueError):
            import_records(self.project, [activity(title='先插入再回滚'), bad_id], expected_revision=1)
        data = read_research(self.project, '2026-10-08')
        self.assertEqual(data['revision'], 1)
        self.assertEqual(data['counts']['total'], 1)
        self.assertEqual(self.query('SELECT count(*) FROM research_versions'), [(1,)])
        self.assertEqual(data['records'][0]['record_id'], first['record_ids'][0])

    def test_leap_birthday_current_day_and_actual_next_leap(self):
        import_records(self.project, [birthday()], expected_revision=0)
        row = read_research(self.project, '2026-10-08')['records'][0]
        self.assertEqual(row['next_date'], '2028-02-29')
        self.assertEqual(row['preparation_date'], '2028-02-08')
        self.assertEqual(row['date_status'], 'upcoming')
        row = read_research(self.project, '2028-02-29')['records'][0]
        self.assertEqual(row['days_until'], 0)
        self.assertEqual(row['date_status'], 'today')
        row = read_research(self.project, '2099-03-01')['records'][0]
        self.assertEqual(row['next_date'], '2104-02-29')

    def test_unknown_month_past_ongoing_and_count_scope(self):
        records = [activity(), activity(title='过去活动', start_date='2026-01-01', end_date='2026-01-02'),
                   activity(title='进行中活动', start_date='2026-10-01'),
                   activity(title='月精度', date_precision='month', start_date='2026-12', end_date=None),
                   activity(title='待核无日期', date_precision='unknown', start_date=None, end_date=None, verification='pending'),
                   activity(title='待核未来日期', verification='pending'),
                   activity(title='放弃线索', followup_state='dismissed')]
        import_records(self.project, records, expected_revision=0)
        data = read_research(self.project, '2026-10-08')
        rows = {r['title']: r for r in data['records']}
        self.assertEqual(rows['过去活动']['date_status'], 'past')
        self.assertIsNone(rows['过去活动']['next_date'])
        self.assertEqual(rows['进行中活动']['date_status'], 'ongoing')
        self.assertEqual(rows['进行中活动']['next_date'], '2026-10-08')
        self.assertEqual(rows['进行中活动']['preparation_date'], '2026-09-10')
        self.assertEqual(rows['月精度']['date_status'], 'month_only')
        self.assertIsNone(rows['月精度']['preparation_date'])
        self.assertEqual(rows['待核无日期']['date_status'], 'unknown')
        self.assertEqual(data['counts']['upcoming_30_days'], 2)
        self.assertEqual(data['summary']['recent_activities_30'], 7)

    def test_validation_precedes_storage_creation(self):
        invalid = [birthday(source_url='javascript:alert(1)'), birthday(source_url='https://u:p@example.test/x'),
                   birthday(source_url='https://example.test\\@evil.test/x'), birthday(birthday_month_day='02-30'),
                   birthday(birthday_month_day='2026-10-08'), birthday(checked_at='2026-10-08T10:00:00'),
                   birthday(checked_at=None), birthday(lead_days=True), birthday(extra='unknown'),
                   activity(start_date='2026-10-20', end_date='2026-10-10'),
                   activity(start_date='2026-10', date_precision='day'), birthday(evidence_summary=''),
                   birthday(title='a' * 241), birthday(followup_state='open'), birthday(verification='hot')]
        for record in invalid:
            with self.subTest(record=record), self.assertRaises(ValueError):
                import_records(self.project, [record], expected_revision=0)
        self.assertEqual(list(self.project.iterdir()), [])
        for revision in (True, -1, '0'):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                import_records(self.project, [birthday()], expected_revision=revision)

    def test_duplicate_batch_and_count_limits_do_not_delete_history(self):
        with self.assertRaises(ValueError):
            import_records(self.project, [birthday(), birthday()], expected_revision=0)
        import_records(self.project, [birthday()], expected_revision=0)
        with patch('pdd_monitor.market_research.MAX_RECORDS', 1), self.assertRaises(ValueError):
            import_records(self.project, [activity()], expected_revision=1)
        self.assertEqual(read_research(self.project)['counts']['total'], 1)
        old = database_path(self.project).read_bytes()
        with patch('pdd_monitor.market_research.MAX_VERSIONS_PER_RECORD', 1), self.assertRaises(ValueError):
            import_records(self.project, [birthday(evidence_summary='新增证据')], expected_revision=1)
        self.assertEqual(database_path(self.project).read_bytes(), old)

    def test_busy_gate_is_nonblocking_and_read_requires_no_gate(self):
        import_records(self.project, [birthday()], expected_revision=0)
        entered, release = threading.Event(), threading.Event()
        def hold():
            with maintenance_lock(self.project):
                entered.set()
                release.wait(2)
        worker = threading.Thread(target=hold)
        worker.start()
        self.assertTrue(entered.wait(1))
        try:
            self.assertEqual(read_research(self.project)['counts']['total'], 1)
            with self.assertRaises(MaintenanceBusy):
                import_records(self.project, [activity()], expected_revision=1)
        finally:
            release.set()
            worker.join(2)

    def test_corruption_and_wal_fail_explicitly(self):
        path = database_path(self.project, create=True)
        path.write_bytes(b'not a database')
        with self.assertRaises(ResearchUnavailable):
            read_research(self.project)
        path.unlink()
        import_records(self.project, [birthday()], expected_revision=0)
        with closing(sqlite3.connect(path)) as connection:
            connection.execute('PRAGMA journal_mode=WAL')
        with self.assertRaises(ResearchUnavailable):
            read_research(self.project)
        with self.assertRaises(ResearchUnavailable):
            import_records(self.project, [activity()], expected_revision=1)

    def test_read_lock_failure_does_not_masquerade_as_empty(self):
        import_records(self.project, [birthday()], expected_revision=0)
        with closing(sqlite3.connect(database_path(self.project))) as connection:
            connection.execute('BEGIN EXCLUSIVE')
            with self.assertRaises(ResearchUnavailable):
                read_research(self.project)
            connection.rollback()

    def test_provenance_same_snapshot_and_actual_source_links(self):
        import_records(self.project, [birthday()], expected_revision=0)
        queries = build_research_queries(self.project, '2026-10-08')
        source = queries['market_research_records']['source']
        self.assertEqual(source['revision'], 1)
        self.assertEqual(source['snapshot_sha256'], queries['market_research_summary']['source']['snapshot_sha256'])
        self.assertEqual(source['links'], [{'label': '测试官方来源', 'url': 'https://example.test/official/birthday'}])
        self.assertTrue(source['methods'] if 'methods' in source else queries['market_research_records']['methods'])
        self.assertEqual(queries['market_research_records']['rows'][0]['verification'], 'verified')
        self.assertEqual(len(source['files']), 1)

    def test_beijing_date_converts_aware_datetime(self):
        import_records(self.project, [birthday()], expected_revision=0)
        snapshot = read_research(self.project, datetime(2026, 10, 8, 17, tzinfo=timezone.utc))
        self.assertEqual(snapshot['as_of_date'], '2026-10-09')

    def test_pending_without_source_check_is_honest_and_excluded_from_recent_checks(self):
        candidate = activity(title='尚未检查网页线索', verification='pending', checked_at=None)
        import_records(self.project, [candidate], expected_revision=0)
        data = read_research(self.project, '2026-10-08')
        self.assertIsNone(data['records'][0]['checked_at'])
        self.assertIsNone(data['summary']['checked_latest_at'])
        self.assertEqual(data['summary']['recent_activities_30'], 0)
        self.assertEqual(data['counts']['upcoming_30_days'], 0)
        for verification in ('verified', 'conflicting'):
            with self.subTest(verification=verification), self.assertRaises(ValueError):
                normalize_record({**candidate, 'verification': verification})

    def test_partial_followup_does_not_reset_unspecified_fields(self):
        result = import_records(self.project, [birthday(product_notes='原计划', lead_days=35)], expected_revision=0)
        save_followup(self.project, {'record_id': result['record_ids'][0], 'followup_state': 'planning'}, expected_revision=1)
        row = read_research(self.project)['records'][0]
        self.assertEqual(row['product_notes'], '原计划')
        self.assertEqual(row['lead_days'], 35)
        self.assertEqual(row['followup_state'], 'planning')

    def test_parameter_bound_sql_preserves_text(self):
        title = "'); DROP TABLE research_records; --"
        import_records(self.project, [birthday(title=title)], expected_revision=0)
        self.assertEqual(read_research(self.project)['records'][0]['title'], title)
        self.assertEqual(self.query('SELECT count(*) FROM research_records'), [(1,)])

    def test_pending_implicit_duplicate_cannot_replace_verified_evidence_across_markets(self):
        receipt = import_records(self.project, [birthday(market='日本')], expected_revision=0)
        record_id = receipt['record_ids'][0]
        before = database_path(self.project).read_bytes()
        candidate = birthday(market='中国大陆', verification='pending', checked_at=None,
                             birthday_month_day='01-01', evidence_summary='人工线索待核实')
        with self.assertRaises(RecordConflict):
            import_records(self.project, [candidate], expected_revision=1)
        self.assertEqual(database_path(self.project).read_bytes(), before)
        data = read_research(self.project)
        self.assertEqual(data['counts']['total'], 1)
        self.assertEqual(data['records'][0]['record_id'], record_id)
        self.assertEqual(data['records'][0]['verification'], 'verified')
        self.assertEqual(data['records'][0]['birthday_month_day'], '02-29')
        # A deliberate, scoped evidence correction keeps original history.
        import_records(self.project, [{**candidate, 'record_id': record_id}], expected_revision=1)
        self.assertEqual(self.query('SELECT count(*) FROM research_versions'), [(2,)])
        self.assertEqual(read_research(self.project)['revision'], 2)

    def test_activity_preparation_is_fixed_and_missing_end_does_not_invent_completion(self):
        import_records(self.project, [activity(title='期间明确', start_date='2026-10-01', end_date='2026-10-20'),
                    activity(title='结束未知', start_date='2026-10-01', end_date=None)], expected_revision=0)
        first = {r['title']: r for r in read_research(self.project, '2026-10-08')['records']}
        later = {r['title']: r for r in read_research(self.project, '2026-10-09')['records']}
        self.assertEqual(first['期间明确']['next_date'], '2026-10-08')
        self.assertEqual(later['期间明确']['next_date'], '2026-10-09')
        self.assertEqual(first['期间明确']['preparation_date'], '2026-09-10')
        self.assertEqual(later['期间明确']['preparation_date'], '2026-09-10')
        self.assertEqual(first['结束未知']['date_status'], 'end_unknown')
        self.assertIsNone(first['结束未知']['next_date'])
        self.assertIsNone(first['结束未知']['days_until'])
        self.assertEqual(first['结束未知']['preparation_date'], '2026-09-10')
        on_start = {r['title']: r for r in read_research(self.project, '2026-10-01')['records']}
        self.assertEqual(on_start['结束未知']['date_status'], 'today')
        self.assertEqual(on_start['结束未知']['days_until'], 0)


if __name__ == '__main__':
    unittest.main()
