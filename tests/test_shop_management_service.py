"""Store management through the real lightweight service, isolated synthetic state.

No browser, business database, publisher, or real project is operated here.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from pdd_monitor.competitor_registry import register_target, _target
from pdd_monitor.collection_service import stamp
from pdd_monitor.shop_management import ShopDeleted, load_shop_management
from tests.test_shop_onboarding import FixtureService


class ShopManagementServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='pdd_shop_manage_service_SYNTHETIC_')
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name)
        self.point = datetime(2026, 10, 8, 11, 0, tzinfo=timezone.utc)
        self.targets = [register_target(self.project, name, url)['target'] for name, url in (
            ('合成管理店 A', 'https://mobile.yangkeduo.com/mall_page.html?mall_id=10001'),
            ('合成管理店 B', 'https://mobile.yangkeduo.com/mall_page.html?mall_id=10002'))]
        self.calls, self.publishes = [], []
        self.service = self.make_service()
        self.source = self.project / 'sources/retained.json'
        self.source.parent.mkdir()
        self.source.write_bytes(b'{"synthetic_original":true}\n')
        self.ledger = self.project / 'state/trend_decisions/nextday_forecasts.json'
        self.ledger.parent.mkdir()
        self.ledger.write_bytes(b'{"synthetic_frozen_history":true}\n')
        self.protected = {path: path.read_bytes() for path in (
            self.source, self.ledger,
            *(self.project / 'state/competitors/targets').glob('*.json'))}

    def make_service(self):
        def runner(job):
            self.calls.append(deepcopy(job))
            return {'status': 'failed', 'reason': 'synthetic_no_browser',
                    'message': '合成队列执行；未操作浏览器。'}
        return FixtureService(self.project, autostart=False, clock=lambda: self.point,
                              runner=runner, publisher=lambda *_: self.publishes.append(True))

    def row(self, index=0):
        return next(row for row in self.service.shop_directory()['targets']
                    if row['target_id'] == self.targets[index]['target_id'])

    def payload(self, operation, index=0, category=None):
        row = self.row(index)
        return {'operation': operation, 'target_id': row['target_id'],
                'management_key': row['management_key'],
                'expected_revision': row['management_revision'],
                **({'shop_category': category} if category is not None else {})}

    def manage(self, operation, index=0, category=None):
        code, result = self.service.manage_shop(self.payload(operation, index, category))
        self.assertEqual(code, 200, result)
        self.assertEqual(result['status'], 'ok')
        return result

    def schedule_payload(self, index=0, revision=0):
        return {'shop_id': self.targets[index]['shop_id'], 'revision': revision,
                'enabled': True, 'mode': 'daily', 'times': ['20:00'], 'at': ''}

    def assert_protected(self):
        for path, before in self.protected.items():
            self.assertEqual(path.read_bytes(), before, str(path))
        self.assertFalse((self.project / 'data').exists())
        self.assertEqual(self.publishes, [])

    def test_category_delete_and_restart_are_scoped_without_build_or_source_changes(self):
        self.manage('category', 0, 'old'); self.manage('category', 1, 'new')
        before_neighbor = {key: value for key, value in self.row(1).items()
                           if key != 'management_revision'}
        result = self.manage('delete')
        self.assertEqual(result['receipt']['shop_id'], self.targets[0]['shop_id'])
        self.assertTrue(result['receipt']['is_deleted'])
        self.assertFalse(result['receipt']['history_deleted'])
        self.assertEqual({key: value for key, value in self.row(1).items()
                          if key != 'management_revision'}, before_neighbor)
        self.assertEqual(self.service.state['jobs'], [])
        self.service = self.make_service()
        self.assertTrue(self.row()['is_deleted']); self.assertEqual(self.row()['shop_category'], 'old')
        self.assertFalse(self.row(1)['is_deleted']); self.assertEqual(self.row(1)['shop_category'], 'new')
        self.assert_protected()

    def test_stale_revision_and_wrong_identity_do_not_overwrite_directory(self):
        stale = self.payload('delete')
        self.manage('category', 1, 'old')
        before = load_shop_management(self.project)[0]
        code, result = self.service.manage_shop(stale)
        self.assertEqual(code, 409)
        self.assertEqual(result['error_code'], 'revision_conflict')
        wrong = self.payload('delete'); wrong['management_key'] = self.targets[1]['shop_id']
        with self.assertRaises(ValueError): self.service.manage_shop(wrong)
        self.assertEqual(load_shop_management(self.project)[0], before)
        self.assert_protected()

    def test_queued_collect_and_pending_identity_refuse_deletion(self):
        code, result = self.service.start({'shop_id': self.targets[0]['shop_id'], 'kind': 'shop'})
        self.assertEqual(code, 202)
        original = deepcopy(self.service.state)
        code, result = self.service.manage_shop(self.payload('delete'))
        self.assertEqual(code, 409); self.assertEqual(result['error_code'], 'management_busy')
        self.assertEqual(self.service.state, original)
        self.assertFalse(self.row()['is_deleted']); self.assertEqual(self.calls, [])
        self.assert_protected()

    def test_queued_unknown_share_refuses_delete_then_explicit_cancel_allows_it(self):
        share = 'https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_DELETE_PENDING'
        target = register_target(self.project, '合成待核验店', share)['target']
        target_path = self.project / 'state/competitors/targets' / (target['target_id'] + '.json')
        raw = target_path.read_bytes()
        code, onboarding = self.service.onboard({'target_id': target['target_id']})
        self.assertEqual(code, 202)
        row = next(row for row in self.service.shop_directory()['targets'] if row['target_id'] == target['target_id'])
        payload = {'operation': 'delete', 'target_id': row['target_id'],
                   'management_key': row['management_key'], 'expected_revision': row['management_revision']}
        self.assertEqual(self.service.manage_shop(payload)[0], 409)
        self.assertEqual(self.service.onboard_cancel({'id': onboarding['id']})[0], 200)
        self.assertEqual(self.service.manage_shop(payload)[0], 200)
        with self.assertRaises(ShopDeleted): self.service.onboard({'name': None, 'url': share})
        self.assertEqual(self.service.onboard_status(id=onboarding['id'])['status'], 'cancelled')
        self.assertEqual(target_path.read_bytes(), raw); self.assertEqual(self.calls, [])
        self.assert_protected()

    def test_deleted_shop_rejects_new_actions_but_other_shop_remains_available(self):
        self.manage('delete')
        shop = self.targets[0]['shop_id']
        actions = [
            lambda: self.service.start({'shop_id': shop, 'kind': 'shop'}),
            lambda: self.service.onboard({'target_id': self.targets[0]['target_id']}),
            lambda: self.service.onboard({'name': '另一个备注', 'url': self.targets[0]['source_url']}),
            lambda: self.service.update_entry({'shop_id': shop, 'entry_url': self.targets[0]['source_url'], 'revision': 0}),
            lambda: self.service.schedule(self.schedule_payload()),
        ]
        before = deepcopy(self.service.state)
        for action in actions:
            with self.subTest(action=action), self.assertRaises(ShopDeleted): action()
        self.assertEqual(self.service.state, before)
        self.assertEqual(self.service.start({'shop_id': self.targets[1]['shop_id'], 'kind': 'shop'})[0], 202)
        self.assertEqual(self.calls, [])
        self.assert_protected()

    def test_deleted_shop_does_not_block_new_share_or_stable_link_identity_queue(self):
        self.manage('category', 0, 'old')
        self.manage('delete')
        old_targets = {target['target_id'] for target in self.targets}
        old_shops = {target['shop_id'] for target in self.targets}
        urls = (
            'https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_FRESH_AFTER_DELETE',
            'https://mobile.yangkeduo.com/mall_page.html?mall_id=10003',
        )
        for index, url in enumerate(urls):
            with self.subTest(url=url):
                candidate = _target('合成新链接店 C', url)
                self.assertNotIn(candidate['target_id'], old_targets)
                self.assertFalse((self.project / 'state/competitors/targets' /
                                  (candidate['target_id'] + '.json')).exists())
                code, queued = self.service.onboard({'name': '合成新链接店 C', 'url': url})
                self.assertEqual(code, 202, queued)
                self.assertEqual(queued['target_id'], candidate['target_id'])
                self.assertEqual(queued['mode'], 'identity_only')
                # New input is durably acknowledged before the original worker
                # registers or verifies it, including after an old deletion.
                self.assertEqual(queued['stage'], 'waiting_maintenance')
                self.assertFalse((self.project / 'state/competitors/targets' /
                                  (candidate['target_id'] + '.json')).exists())
                self.service.onboarding.advance()
                queued = self.service.onboard_status(id=queued['id'])
                self.assertEqual(queued['stage'], 'verify_storefront')
                self.assertIsNone(queued.get('shop_id'))
                self.assertNotIn('collection_job_id', queued)
                self.assertNotIn('collection_requested_at', queued)
                self.assertFalse(queued['can_collect'])
                job = self.service.state['jobs'][index]
                self.assertEqual(job['id'], queued['verification_job_id'])
                self.assertEqual(job['kind'], 'probe')
                self.assertTrue(job['verify_storefront'])
                self.assertEqual(job['onboarding_id'], queued['id'])
                self.assertEqual(job['url'], url)
                self.assertNotIn(job.get('shop_id'), old_shops)
                directory = self.service.shop_directory()
                new = next(row for row in directory['targets'] if row['target_id'] == candidate['target_id'])
                self.assertFalse(new['is_deleted'])
                self.assertEqual(new['shop_category'], 'unclassified')
                self.assertNotIn(new.get('shop_id'), old_shops)
                # Duplicate submission keeps this identity attempt and never
                # starts product collection or falls back to another shop.
                repeated = self.service.onboard({'name': None, 'url': url})[1]
                self.assertEqual(repeated['id'], queued['id'])
                self.assertEqual(len(self.service.state['jobs']), index + 1)
        before = deepcopy(self.service.state)
        for payload in ({'target_id': self.targets[0]['target_id']},
                        {'name': None, 'url': self.targets[0]['source_url']}):
            with self.subTest(payload=payload), self.assertRaises(ShopDeleted):
                self.service.onboard(payload)
        self.assertEqual(self.service.state, before)
        self.assertTrue(self.row()['is_deleted'])
        self.assertFalse(self.row(1)['is_deleted'])
        self.assertEqual(self.calls, [])
        self.assert_protected()

    def test_restore_does_not_resume_prior_schedule_until_explicitly_saved_again(self):
        self.assertEqual(self.service.schedule(self.schedule_payload())[0], 200)
        original = deepcopy(self.service.state['schedules'][self.targets[0]['shop_id']])
        self.point += timedelta(seconds=1)
        self.manage('delete'); self.point += timedelta(seconds=1); self.manage('restore')
        self.point = datetime.fromisoformat(original['next_at']) + timedelta(seconds=1)
        self.service.tick()
        self.assertEqual(self.service.state['jobs'], [])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.service.state['schedules'][self.targets[0]['shop_id']], original)
        status = self.service.status(self.targets[0]['shop_id'])
        self.assertFalse(status['schedule']['enabled']); self.assertTrue(status['schedule']['resume_required'])
        self.assertEqual(self.service.schedule(self.schedule_payload(revision=1))[0], 200)
        self.assertFalse(self.service.status(self.targets[0]['shop_id'])['schedule'].get('resume_required', False))
        self.assert_protected()

    def test_delete_keeps_terminated_job_and_readonly_status_without_restarting_it(self):
        _, started = self.service.start({'shop_id': self.targets[0]['shop_id'], 'kind': 'shop'})
        job_id = started['job']['id']
        self.assertEqual(self.service.cancel({'shop_id': self.targets[0]['shop_id'], 'id': job_id})[0], 200)
        old = deepcopy(self.service.state['jobs'])
        self.manage('delete')
        result = self.service.status(self.targets[0]['shop_id'])
        self.assertEqual(result['latest_job']['id'], job_id)
        self.assertEqual(result['latest_job']['status'], 'cancelled')
        self.service.tick()
        self.assertEqual(self.service.state['jobs'], old)
        self.assertEqual(self.calls, []); self.assert_protected()

    def test_remove_all_shops_retains_individual_directory_rows_with_no_fallback(self):
        self.manage('delete', 0); self.manage('delete', 1)
        directory = self.service.shop_directory()
        self.assertEqual(len(directory['targets']), 2)
        self.assertTrue(all(row['is_deleted'] for row in directory['targets']))
        self.assertEqual({row['shop_id'] for row in directory['targets']}, {row['shop_id'] for row in self.targets})
        self.assertEqual(self.service.state['jobs'], [])
        self.assertEqual(self.calls, []); self.assert_protected()

    def test_late_saved_queue_cannot_operate_removed_shop_at_worker_boundary(self):
        _, queued = self.service.start({'shop_id': self.targets[0]['shop_id'], 'kind': 'shop'})
        job_id = queued['job']['id']
        self.service.cancel({'shop_id': self.targets[0]['shop_id'], 'id': job_id})
        self.manage('delete')
        # Simulate a stale pre-removal queue saved by an earlier process. The
        # current worker must recheck management before opening any browser.
        job = self.service.state['jobs'][0]
        job.update(status='queued'); job.pop('ended_at', None)
        self.service._save()
        self.service.tick()
        self.assertEqual(self.calls, [])
        self.assertEqual(job['status'], 'failed'); self.assertEqual(job['error_type'], 'ShopDeleted')
        self.assertIsNone(self.service.active)
        self.assert_protected()


if __name__ == '__main__': unittest.main(verbosity=2)
