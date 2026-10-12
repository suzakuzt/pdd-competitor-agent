"""Partial display cannot grant complete capture/publication authority."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from pdd_monitor.partial_publication_view import public_summary, record_dashboard_publication
from pdd_monitor.collection_service import public_collection_job_metadata


class PartialDisplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='pdd_partial_display_SYNTHETIC_')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.shop, self.capture, self.local = 'shop_' + 'a' * 24, 'capture_' + 'b' * 32, 'collect_' + 'c' * 32
        self.digest = 'd' * 64
        self.run = 'run_' + self.digest[:24]
        self.authority = {'local_collection_job_id': self.local, 'shop_id': self.shop,
            'snapshot_sha256': self.digest, 'captured_card_count': 2, 'publication_attempt_id': 'attempt_' + 'e' * 32}
        self.state = {'job_id': self.capture, 'shop_id': self.shop, 'run_id': self.run,
            'journal_status': 'partial', 'accepted_into_history': True, 'partial_publication': self.authority}
        self.job = {'id': self.local, 'kind': 'shop', 'shop_id': self.shop, 'status': 'manual_review',
            'capture_job_id': self.capture, 'reason': 'storefront_load_timeout', 'capture_lock_released': True,
            'progress': {'cards': 2, 'terminal': True, 'capture_complete': False, 'accepted_into_history': False}}
        self.directory = self.root / 'state/capture_jobs' / self.capture
        self.directory.mkdir(parents=True)
        (self.directory / 'partial_publication.json').write_text('{}', encoding='utf-8')
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("ATTACH DATABASE ':memory:' AS images")
        self.conn.executescript('''CREATE TABLE runs(run_id,shop_id,status,end_boundary_observed,snapshot_sha256);
            CREATE TABLE observations(observation_id,run_id,image_url);
            CREATE TABLE image_tasks(observation_id,run_id,status,asset_sha256,source_url);
            CREATE TABLE images.source_links(observation_id,run_id,asset_sha256,source_url);
            CREATE TABLE images.assets(sha256);''')
        self.conn.execute('INSERT INTO runs VALUES(?,?,?,?,?)', (self.run,self.shop,'partial',0,self.digest))
        self.conn.executemany('INSERT INTO observations VALUES(?,?,?)', [(1,self.run,'https://example.invalid/a'),(2,self.run,'https://example.invalid/b')])
        self.conn.execute('INSERT INTO image_tasks VALUES(?,?,?,?,?)', (1,self.run,'saved','f'*64,'https://example.invalid/a'))
        self.conn.execute('INSERT INTO images.source_links VALUES(?,?,?,?)', (1,self.run,'f'*64,'https://example.invalid/a'))
        self.conn.execute('INSERT INTO images.assets VALUES(?)', ('f'*64,))
        # Return an independent copy for each query so production closing owns it.
        def connect(_):
            copy = sqlite3.connect(':memory:');copy.row_factory = sqlite3.Row
            copy.execute("ATTACH DATABASE ':memory:' AS images")
            self.conn.backup(copy)
            copy.executescript('CREATE TABLE images.source_links(observation_id,run_id,asset_sha256,source_url);CREATE TABLE images.assets(sha256);')
            copy.executemany('INSERT INTO images.source_links VALUES(?,?,?,?)', [tuple(r) for r in self.conn.execute('SELECT * FROM images.source_links')])
            copy.executemany('INSERT INTO images.assets VALUES(?)', [tuple(r) for r in self.conn.execute('SELECT * FROM images.assets')])
            return copy
        self.conn.commit();self.addCleanup(self.conn.close)
        self.connect = patch('pdd_monitor.partial_publication_view._connect_readonly',side_effect=connect)
        self.connect.start();self.addCleanup(self.connect.stop)
        self.status = patch('pdd_monitor.partial_publication.status',side_effect=lambda *_:deepcopy(self.state))
        self.status.start();self.addCleanup(self.status.stop)
        dist = self.root / 'dashboard/dist';dist.mkdir(parents=True)
        html = b'SYNTHETIC BUILD';data = json.dumps({'queries':{
            'runs':{'rows':[{'run_id':self.run,'shop_id':self.shop,'status':'partial',
                'end_boundary_observed':False,'snapshot_sha256':self.digest}]},
            'observations':{'rows':[{'run_id':self.run,'observation_id':1},{'run_id':self.run,'observation_id':2}]}}}).encode()
        self.build_sha = hashlib.sha256(data).hexdigest()
        (dist/'index.html').write_bytes(html);(dist/'snapshot.json').write_bytes(data)
        (dist/'data-app-build.json').write_text(json.dumps({'html':{'path':'index.html','sha256':hashlib.sha256(html).hexdigest()},
            'snapshot':{'path':'snapshot.json','sha256':self.build_sha}}),encoding='utf-8')

    def mark(self):
        return record_dashboard_publication(self.root, self.job, self.build_sha)

    def test_exact_committed_partial_is_visible_only_after_real_build_and_preserves_failure(self):
        self.assertIsNone(public_summary(self.root,self.job))
        self.mark();before = deepcopy(self.job)
        result = public_summary(self.root,self.job)
        self.assertEqual((result['status'],result['cards'],result['image_saved'],result['image_missing']),('partial',2,1,1))
        projected = public_collection_job_metadata(self.root,self.job)
        self.assertTrue(projected['progress']['accepted_into_history'])
        self.assertFalse(projected['progress']['capture_complete'])
        self.assertEqual(projected['progress']['business_saved_cards'],2)
        self.assertEqual(projected['progress']['reason'],'storefront_load_timeout')
        self.assertEqual(self.job,before)

    def test_other_shop_job_source_or_unfinished_authority_never_projects(self):
        self.mark()
        for key,value in [('accepted_into_history',False),('journal_status','complete'),('run_id','run_'+'0'*24),('shop_id','shop_'+'0'*24)]:
            old=self.state[key];self.state[key]=value
            self.assertIsNone(public_summary(self.root,self.job),key);self.state[key]=old
        for key,value in [('local_collection_job_id','collect_'+'0'*32),('snapshot_sha256','0'*64),('captured_card_count',3)]:
            old=self.authority[key];self.authority[key]=value
            self.assertIsNone(public_summary(self.root,self.job),key);self.authority[key]=old

    def test_database_complete_or_changed_card_count_cannot_be_adopted(self):
        self.mark()
        self.conn.execute("UPDATE runs SET status='complete'");self.conn.commit()
        self.assertIsNone(public_summary(self.root,self.job))
        self.conn.execute("UPDATE runs SET status='partial'")
        self.conn.execute('DELETE FROM observations WHERE observation_id=2');self.conn.commit()
        self.assertIsNone(public_summary(self.root,self.job))

    def test_dashboard_without_this_run_cannot_be_marked(self):
        data=b'{"run_id":"OTHER_SYNTHETIC_RUN"}'
        dist=self.root/'dashboard/dist';(dist/'snapshot.json').write_bytes(data)
        m=json.loads((dist/'data-app-build.json').read_text());m['snapshot']['sha256']=hashlib.sha256(data).hexdigest()
        (dist/'data-app-build.json').write_text(json.dumps(m))
        with self.assertRaises(ValueError):record_dashboard_publication(self.root,self.job,m['snapshot']['sha256'])
        self.assertFalse((self.directory/'dashboard_publication.json').exists())

    def test_marker_conflict_and_untrusted_active_job_are_not_shown(self):
        self.mark();path=self.directory/'dashboard_publication.json'
        marker=json.loads(path.read_text());marker['shop_id']='shop_'+'0'*24;path.write_text(json.dumps(marker))
        self.assertIsNone(public_summary(self.root,self.job))
        self.assertIsNone(public_summary(self.root,{**self.job,'status':'running'}))
        self.assertIsNone(public_summary(self.root,{**self.job,'kind':'sku'}))

    def test_run_in_diagnostics_without_catalogue_cannot_be_marked(self):
        dist=self.root/'dashboard/dist'
        data=json.dumps({'metadata':{'run_id':self.run},'queries':{}}).encode()
        (dist/'snapshot.json').write_bytes(data)
        m=json.loads((dist/'data-app-build.json').read_text());m['snapshot']['sha256']=hashlib.sha256(data).hexdigest()
        (dist/'data-app-build.json').write_text(json.dumps(m))
        with self.assertRaises(ValueError):record_dashboard_publication(self.root,self.job,m['snapshot']['sha256'])
        self.assertFalse((self.directory/'dashboard_publication.json').exists())


if __name__ == '__main__':unittest.main()
