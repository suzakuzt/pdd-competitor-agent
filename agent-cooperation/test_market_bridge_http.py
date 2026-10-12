"""Independent real HTTP integration with a fake, fixed-origin report upstream.

No connection is made to actual port 8878/8889. No real credentials are read.
"""
from copy import deepcopy
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import server


REAL_CONNECTION = http.client.HTTPConnection


class FakeReportHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.calls.append({'method':'GET','path':self.path,'headers':dict(self.headers)})
        self.server.started.set()
        self.server.release.wait(3)
        raw = server.json_text(self.server.reply).encode('utf-8')
        self.send_response(self.server.reply_status)
        self.send_header('Content-Type', 'application/json')
        if self.server.reply_status == 302:
            self.send_header('Location', 'https://example.invalid/never-follow')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


class MarketBridgeHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='.test_market_http_', dir=Path(__file__).resolve().parent)
        self.directory = Path(self.tmp.name)
        self.now = 1000.0
        self.queue = server.Queue(self.directory/'queue.sqlite3', clock=lambda:self.now)
        self.tab, self.host = str(uuid.uuid4()), str(uuid.uuid4())
        self.token = 'f' * 64  # Test-only value, never load the real private file.
        self.report = dict(report_version='agent_market_report_v2', snapshot={'sha256':'a'*64},
            scope_label='二次元', as_of='2026-10-12T20:00:00+08:00',
            scope=dict(shop_count=1,shops=[dict(shop_id='shop_'+'1'*24,shop_name='测试店甲')]),
            growth_top_groups=[dict(key='yesterday:provisional:已拼',rank_by='growth_rate',
                from_date='2026-10-11',to_date='2026-10-12',basis='provisional',products=[
                    dict(rank=1,title='测试完整原卡标题',shop_id='shop_'+'1'*24,run_id='run_test',
                         observation_id=123,previous_observation_id=122,delta=2,growth_rate=.5)])])
        self.upstream = ThreadingHTTPServer(('127.0.0.1',0),FakeReportHandler)
        self.upstream.calls=[]
        self.upstream.started=threading.Event()
        self.upstream.release=threading.Event()
        self.upstream.release.set()
        self.upstream.reply_status=200
        self.upstream.reply=dict(status='complete',report_current=True,report=deepcopy(self.report))
        self.bridge=server.BridgeHTTPServer(('127.0.0.1',0),self.directory,self.queue,self.token,
                                           upstream_port=self.upstream.server_port)
        self.origin=f'http://127.0.0.1:{self.bridge.server_port}'
        self.threads=[]
        for web in (self.upstream,self.bridge):
            t=threading.Thread(target=web.serve_forever,daemon=True)
            t.start();self.threads.append(t)
        def fixed_upstream(host,port,*args,**kwargs):
            if (host,port) != ('127.0.0.1',8878):
                raise AssertionError('Report attempted a non-fixed upstream')
            return REAL_CONNECTION('127.0.0.1',self.upstream.server_port,*args,**kwargs)
        self.patch=patch('server.http.client.HTTPConnection',side_effect=fixed_upstream)
        self.patch.start()
        self.assertEqual(200,self.call('/__codex_cooperate/admin/heartbeat',{'host_id':self.host},admin=True)[0])
        self.nonce=str(uuid.uuid4())
        code,self.queued,_=self.call('/__pdd_agent_query',{'message':'全二次元增速前10和原图'},
            headers={server.REQUEST_HEADER:self.nonce})
        self.assertEqual(202,code)
        _,self.claim,_=self.call('/__codex_cooperate/admin/claim',{'host_id':self.host},admin=True)

    def tearDown(self):
        self.upstream.release.set()
        for web in (self.bridge,self.upstream):
            web.shutdown();web.server_close()
        self.patch.stop()
        for thread in self.threads:thread.join(2)
        self.queue.close();self.tmp.cleanup()

    def call(self,path,body=None,*,admin=False,headers=None):
        h={'Origin':self.origin,'Referer':self.origin+'/',server.TAB_HEADER:self.tab}
        if admin:h['Authorization']='Bearer '+self.token
        if body is not None:h['Content-Type']='application/json'
        h.update(headers or {})
        conn=REAL_CONNECTION('127.0.0.1',self.bridge.server_port,timeout=5)
        conn.request('POST' if body is not None else 'GET',path,
                     server.json_text(body).encode('utf-8') if body is not None else None,h)
        response=conn.getresponse();raw=response.read();status=response.status;rh=dict(response.headers)
        conn.close()
        return status,json.loads(raw),rh

    def reference(self,report=None):
        report=report or self.report
        source={k:v for k,v in report.items() if k!='requested_dimension'}
        return dict(sha256=report['snapshot']['sha256'],scope_label=report['scope_label'],
            report_sha256=hashlib.sha256(server.json_text(source).encode('utf-8')).hexdigest(),requested_dimension='growth')

    def payload(self,**updates):
        response=dict(answer='已核对实际原卡，见增长图卡。',market_report_ref=self.reference())
        response.update(updates)
        return dict(host_id=self.host,request_id=self.claim['request_id'],lease_token=self.claim['lease_token'],response=response)

    def respond(self,payload=None):
        return self.call('/__codex_cooperate/admin/respond',payload or self.payload(),admin=True)

    def poll(self,**kwargs):
        return self.call('/__pdd_agent_result?id='+self.queued['request_id'],**kwargs)

    def test_public_poll_receives_exact_source_report_without_admin_credentials(self):
        code,receipt,_=self.respond()
        self.assertEqual((200,'completed',False),(code,receipt['status'],receipt['idempotent']))
        code,value,headers=self.poll()
        self.assertEqual(200,code)
        self.assertEqual('completed',value['status'])
        self.assertEqual(self.queued['request_id'],value['request_id'])
        self.assertEqual(self.queued['conversation_id'],value['conversation_id'])
        self.assertEqual({**self.report,'requested_dimension':'growth'},value['market_report'])
        self.assertEqual('no-store',headers['Cache-Control'])
        encoded=json.dumps(value)
        self.assertNotIn(self.token,encoded)
        self.assertNotIn(self.claim['lease_token'],encoded)
        self.assertNotIn('lease_token',encoded)
        self.assertEqual(1,len(self.upstream.calls))
        outgoing=self.upstream.calls[0]
        self.assertEqual('/__pdd_agent_market_report',outgoing['path'])
        self.assertNotIn('Authorization',outgoing['headers'])
        self.assertNotIn(server.TAB_HEADER,outgoing['headers'])
        self.assertEqual(404,self.poll(headers={server.TAB_HEADER:str(uuid.uuid4())})[0])

    def test_completed_same_input_is_idempotent_even_upstream_changes_or_goes_offline(self):
        payload=self.payload()
        self.assertEqual(200,self.respond(payload)[0])
        self.upstream.reply_status=503
        code,receipt,_=self.respond(payload)
        self.assertEqual((200,True),(code,receipt.get('idempotent')))
        self.assertEqual(1,len(self.upstream.calls),'Completed retry must not reread latest report')
        changed=deepcopy(payload);changed['response']['answer']='新内容不能覆盖已完成回执'
        self.assertEqual(409,self.respond(changed)[0])
        self.assertEqual(1,len(self.upstream.calls))

    def test_exact_report_digest_detects_same_snapshot_scope_members_and_date_changes(self):
        for change in ('scope','date','ranking'):
            report=deepcopy(self.report)
            if change=='scope':report['scope']['shops'][0]['shop_id']='shop_'+'2'*24
            elif change=='date':report['as_of']='2026-10-13T00:00:01+08:00'
            else:report['growth_top_groups'][0]['products'][0]['delta']=9
            self.upstream.reply['report']=report
            with self.subTest(change=change):
                self.assertEqual(409,self.respond()[0])
                self.assertEqual('running',self.poll()[1]['status'])

    def test_cancel_during_original_report_read_prevents_late_delivery(self):
        self.upstream.release.clear();result=[]
        worker=threading.Thread(target=lambda:result.append(self.respond()))
        worker.start()
        self.assertTrue(self.upstream.started.wait(2))
        self.assertEqual(200,self.call('/__codex_cooperate/reset',{'conversation_id':self.queued['conversation_id']})[0])
        self.upstream.release.set();worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertEqual(409,result[0][0])
        self.assertEqual('cancelled',self.poll()[1]['status'])
        self.assertNotIn('market_report',self.poll()[1])

    def test_expiry_during_original_report_read_prevents_delivery(self):
        self.upstream.release.clear();result=[]
        worker=threading.Thread(target=lambda:result.append(self.respond()))
        worker.start();self.assertTrue(self.upstream.started.wait(2))
        self.now+=226
        self.upstream.release.set();worker.join(4)
        self.assertEqual(409,result[0][0])
        self.assertEqual('failed',self.poll()[1]['status'])

    def test_large_readonly_report_uses_output_budget_not_admin_input_budget(self):
        self.report['descriptive_data']='只读数据'*40000
        self.upstream.reply['report']=deepcopy(self.report)
        payload=self.payload()
        self.assertLess(len(server.json_text(payload).encode()),server.MAX_ADMIN_BODY)
        self.assertEqual(200,self.respond(payload)[0])
        body=self.poll()[1]
        self.assertGreater(len(server.json_text(body).encode()),server.MAX_ADMIN_BODY)
        self.assertLess(len(server.json_text(body).encode()),server.MAX_REPORT_REPLY)

    def test_bad_reference_type_url_and_oversized_submission_never_read_upstream(self):
        for reference in ('text',{},dict(self.reference(),url='http://example.invalid'),dict(self.reference(),sha256=123)):
            with self.subTest(reference_type=type(reference).__name__):
                self.assertEqual(422,self.respond(self.payload(market_report_ref=reference))[0])
        body=self.payload(answer='字'*50000)
        self.assertEqual(413,self.respond(body)[0])
        self.assertEqual([],self.upstream.calls)

    def test_unverified_wrong_snapshot_redirect_and_private_report_are_rejected(self):
        self.upstream.reply['report_current']=False
        self.assertEqual(409,self.respond()[0])
        self.upstream.reply['report_current']=True
        self.upstream.reply_status=302
        self.assertEqual(503,self.respond()[0])
        self.upstream.reply_status=200
        self.upstream.reply['report']['snapshot']['sha256']='b'*64
        self.assertEqual(409,self.respond()[0])
        self.report['growth_top_groups'][0]['confirmation_token']='fake-forbidden'
        self.upstream.reply['report']=deepcopy(self.report)
        self.assertEqual(422,self.respond()[0])
        self.assertEqual('running',self.poll()[1]['status'])

    def test_upstream_response_limit_and_admin_auth_rejection(self):
        payload=self.payload()
        self.assertEqual(403,self.call('/__codex_cooperate/admin/respond',payload)[0])
        self.assertEqual([],self.upstream.calls)
        self.upstream.reply['padding']='x'*200000
        with patch.object(server,'MAX_REPORT_REPLY',131072):
            self.assertEqual(413,self.respond()[0])
        self.assertEqual('running',self.poll()[1]['status'])

    def test_public_envelope_ids_are_included_in_output_budget(self):
        maximum=131072
        answer='字'*20000
        table=dict(kind='directory',title='只读表',summary='',
            columns=[dict(key=f'c{i}',label=f'列{i}') for i in range(8)],
            rows=[dict(key=str(j),cells={f'c{i}':'x'*400 for i in range(8)}) for j in range(5)])
        self.report['readonly_padding']=''
        projected=dict(assistant=True,status='completed',answer=answer,next_actions=[],
            execution_mode=server.MODE,workspace_result=table,
            market_report={**self.report,'requested_dimension':'growth'})
        # The original safe body fits; adding public RID/CID crosses the cap.
        padding=maximum-50-len(server.json_text(projected).encode('utf-8'))
        self.assertGreater(padding,0)
        self.report['readonly_padding']='x'*padding
        self.assertLess(len(server.json_text(self.report).encode('utf-8')),maximum-65536)
        self.upstream.reply['report']=deepcopy(self.report)
        payload=self.payload(answer=answer,workspace_result=table)
        self.assertLess(len(server.json_text(payload).encode('utf-8')),server.MAX_ADMIN_BODY)
        with patch.object(server,'MAX_REPORT_REPLY',maximum):
            self.assertEqual(413,self.respond(payload)[0])
        self.assertEqual('running',self.poll()[1]['status'])


if __name__=='__main__':
    unittest.main()
