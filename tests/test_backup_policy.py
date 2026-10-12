import json
from pathlib import Path
import tempfile
import unittest

from pdd_monitor.backup_policy import incremental_backup_enabled, read_backup_policy, shop_release_daily_enabled, validate_backup_policy


class BackupPolicyTests(unittest.TestCase):
    def test_explicit_opt_in_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            self.assertFalse(incremental_backup_enabled(root))
            (root / 'state').mkdir()
            path = root / 'state/backup_policy.json'
            for mode, expected in [('full', False), ('incremental', True)]:
                path.write_text(json.dumps({'schema': 'pdd-backup-policy-v1', 'mode': mode}), encoding='utf-8')
                self.assertEqual(incremental_backup_enabled(root), expected)
            for value in ({'mode': 'incremental'}, {'schema': 'pdd-backup-policy-v1', 'mode': 'unknown'}, [], None):
                path.write_text(json.dumps(value), encoding='utf-8')
                with self.assertRaises(ValueError):
                    incremental_backup_enabled(root)
            path.write_text('{', encoding='utf-8')
            with self.assertRaises(ValueError):
                incremental_backup_enabled(root)

    def test_daily_policy_and_old_release_mode_are_distinct(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / 'state').mkdir()
            policy = {'schema': 'pdd-backup-policy-v2', 'mode': 'daily', 'time': '23:00',
                      'timezone': 'Asia/Shanghai', 'destination': 'F:/PDDBackups',
                      'activated_at': '2026-10-08T03:00:00Z'}
            (root / 'state/backup_policy.json').write_text(json.dumps(policy), encoding='utf-8')
            self.assertEqual(read_backup_policy(root), policy)
            self.assertTrue(shop_release_daily_enabled(root))
            self.assertFalse(incremental_backup_enabled(root))

    def test_daily_policy_fails_closed_on_schedule_path_and_timestamp_errors(self):
        policy = {'schema': 'pdd-backup-policy-v2', 'mode': 'daily', 'time': '23:00',
                  'timezone': 'Asia/Shanghai', 'destination': 'F:/PDDBackups'}
        self.assertEqual(validate_backup_policy(policy), policy)
        for change in ({'time': '22:00'}, {'timezone': 'UTC'}, {'mode': 'incremental'},
                       {'destination': 'relative'}, {'destination': '//server/share'},
                       {'destination': 'https://example.com'}, {'destination': 'F:/x\nsecret'},
                       {'activated_at': '2026-10-08'}, {'activated_at': '2026-10-08T23:00:00'},
                       {'activated_at': '2026-10-08T23:00:00+08:00'}, {'activated_at': None},
                       {'unexpected': True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_backup_policy({**policy, **change})

    def test_missing_and_v1_policy_do_not_enable_daily_scheduler(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            self.assertFalse(shop_release_daily_enabled(root))
            self.assertEqual(read_backup_policy(root)['mode'], 'full')
            (root / 'state').mkdir()
            for mode in ('full', 'incremental'):
                (root / 'state/backup_policy.json').write_text(json.dumps({
                    'schema': 'pdd-backup-policy-v1', 'mode': mode, 'old_extra': True}), encoding='utf-8')
                self.assertFalse(shop_release_daily_enabled(root))
