"""Real fixed-save recovery/verification pipeline, all data in temporary projects."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from pdd_monitor import collection_recovery as recovery
from pdd_monitor.collection_service import CollectionService, atomic, verify_shop_release
from scripts import release_daily as daily
from tests import test_release_snapshot as fixture
from tests import test_release_daily as daily_fixture


class PublicationRecoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        fixture.ReleaseTests.setUp(self)
        for name in ('release_daily.py', 'release_snapshot.py'):
            shutil.copyfile(fixture.SOURCE_PROJECT / 'scripts' / name, self.project / 'scripts' / name)
        self.session = json.loads((self.capture / 'session.json').read_text(encoding='utf-8'))
        self.session['owner'] = {'kind': 'node_process', 'pid': 12345}
        self.session['snapshot']['cardCount'] = 2
        fixture.write(self.capture / 'session.json', self.session)
        self.prepared = daily.prepare(self.project, self.snapshot, self.sha, self.job['shop_id'],
                                      self.workspace, image_archive=daily_fixture.DailyReleaseTests.images(self))
        self.before_rows = daily.row_baseline(self.project)
        self.before_source = {str(p.relative_to(self.capture)): p.read_bytes() for p in self.capture.rglob('*') if p.is_file()}
        self.published = []
        expected_shop, source_url = self.job['shop_id'], self.job['source_url']

        class Service(CollectionService):
            def _shop(instance, shop_id):
                if shop_id != expected_shop:
                    raise ValueError('Wrong synthetic recovery shop')
                return {'shop_name': 'SYNTHETIC NEW SHOP', 'source_url': source_url}

        def publisher(project):
            self.assertEqual(Path(project), self.project)
            latest = self.service.state['jobs'][-1]
            result = json.loads((self.service.directory / latest['id'] / 'result.json').read_text(encoding='utf-8'))
            self.assertEqual(verify_shop_release(self.project, latest, result)['saved'], 2)
            self.published.append(latest['id'])
            return {'timings': {'canonical_build_seconds': 0.01}}

        self.service = Service(self.project, publisher=publisher, autostart=False)
        self.original = {'id': 'collect_' + 'a' * 32, 'shop_id': expected_shop, 'shop_name': 'SYNTHETIC NEW SHOP',
            'kind': 'shop', 'browser_mode': 'local_chrome', 'status': 'failed',
            'reason': 'local_worker_failed_requires_review', 'capture_job_id': self.job['job_id']}
        self.denied = {'id': 'collect_' + 'b' * 32, 'shop_id': expected_shop, 'shop_name': 'SYNTHETIC NEW SHOP',
            'kind': 'shop', 'browser_mode': 'local_chrome', 'status': 'manual_review', 'reason': 'capture_lock_held'}
        self.service.state['jobs'] = [self.original, self.denied]
        self.service._save()
        fixture.write(self.service.directory / self.original['id'] / 'release_recovery.json', {
            'schema_version': 1, 'local_job_id': self.original['id'], 'shop_id': expected_shop,
            'capture_job_id': self.job['job_id'], 'snapshot_sha256': self.sha,
            'workspace': str(self.workspace), 'protocol': 'daily-release-v1'})

    def make_capture(self, partial=False):
        fixture.ReleaseTests.make_capture(self, partial)

    def run_pipeline(self):
        real_run = subprocess.run
        calls = []

        def execute(args, **kwargs):
            if '-m' in args and args[args.index('-m') + 1] == 'pdd_monitor.collection_recovery':
                child_id = args[args.index('--job') + 1]
                calls.append(child_id)
                # Substitute only the outer interpreter launch. The actual
                # recovery worker, original apply/import/finish, verifier, and
                # publisher callback all run against these real temp stores.
                result = recovery.work(self.project, child_id)
                atomic(self.service.directory / child_id / 'result.json', result)
                return SimpleNamespace(returncode=0)
            if '-m' in args and args[args.index('-m') + 1] == 'pdd_monitor.collection_worker':
                raise AssertionError('A save recovery cannot launch a collector')
            return real_run(args, **kwargs)

        with (patch.object(recovery, 'process_state', return_value='dead'),
              patch.object(recovery, '_workspace', side_effect=lambda project, value: self.workspace if Path(value) == self.workspace else self.fail('Wrong fixed test workspace')),
              patch('subprocess.run', side_effect=execute),
              patch.object(daily, 'prepare', side_effect=AssertionError('Do not replace original prepared workspace'))):
            code, first = self.service.resume_save({'shop_id': self.job['shop_id'], 'id': self.denied['id']})
            self.assertEqual(code, 202)
            child = first['job']
            self.assertTrue((self.service.directory / child['id'] / 'request.json').is_file())
            self.service.tick()
        return calls, child

    def test_real_apply_verification_and_publisher_preserve_failure_and_original_sources(self):
        calls, child = self.run_pipeline()
        latest = self.service.status(self.job['shop_id'])['latest_job']
        self.assertEqual(calls, [child['id']])
        self.assertEqual(self.published, [child['id']])
        self.assertEqual(latest['status'], 'complete')
        self.assertTrue(latest['dashboard_built'])
        self.assertEqual(latest['progress']['stage'], 'complete')
        progress = json.loads((self.service.directory / child['id'] / 'progress.json').read_text(encoding='utf-8'))
        self.assertEqual(progress['stage'], 'complete')
        self.assertIn('at', progress)
        self.assertEqual(latest['receipt']['new_run']['cards'], 2)
        self.assertEqual(latest['image_summary']['saved'], 2)
        self.assertEqual(latest['manual_recovery']['status'], 'released')
        self.assertEqual(self.original['status'], 'failed')
        self.assertEqual(self.denied['status'], 'manual_review')
        self.assertEqual(self.denied['reason'], 'capture_lock_held')
        self.assertEqual(self.denied['recovery_resolved_by'], child['id'])
        self.assertTrue(all(daily.helpers.preserved(self.before_rows, daily.row_baseline(self.project)).values()))
        self.assertEqual(self.before_source, {str(p.relative_to(self.capture)): p.read_bytes() for p in self.capture.rglob('*') if p.is_file()})
        self.assertTrue((self.workspace / 'finished.json').is_file())
        current = fixture.project_call(self.project, 'from pdd_monitor.capture_control import status;print(json.dumps(status(project,payload)))', self.job['job_id'])
        self.assertEqual(current['journal_status'], 'complete')
        self.assertFalse(latest['website_collection_performed'])
        code, repeated = self.service.resume_save({'shop_id': self.job['shop_id'], 'id': self.denied['id']})
        self.assertEqual((code, repeated['status']), (200, 'released'))
        self.assertEqual(repeated['job']['id'], child['id'])
        self.assertEqual(repeated['manual_recovery']['job_id'], self.denied['id'])
        self.assertEqual(len(self.service.state['jobs']), 3)
