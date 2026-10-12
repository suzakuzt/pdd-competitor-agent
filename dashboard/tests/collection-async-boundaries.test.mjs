import test from 'node:test';
import assert from 'node:assert/strict';
import {collectionPublicationPending,collectionReadEvidence,collectionFailureDetails} from '../src/content/dashboard/collection-progress.js';

const pending=()=>({id:'collect_'+'2'.repeat(32),kind:'shop',shop_id:'shop_'+'1'.repeat(24),status:'failed',reason:'local_worker_failed_requires_review',session:{status:'complete',cardCount:150},progress:{stage:'publication_pending_validation',terminal:true,capture_complete:true,accepted_into_history:false,cards:150}});

test('interrupted final validation remains pending rather than a false not-imported outcome',()=>{
 const job=pending();
 assert.equal(collectionPublicationPending(job),true);
 assert.equal(collectionReadEvidence(job).committed,false);
 assert.equal(collectionReadEvidence(job).unpublished,false);
 const detail=collectionFailureDetails(job);
 assert.match(detail.summary,/保存结果待复核/);
 assert.match(detail.cause,/150.*最终校验/);
 assert.match(detail.nextStep,/原保存.*无需重新采集/);
 assert.doesNotMatch(detail.cause,/未入库/);
});

test('an incomplete scan retains its existing not-imported explanation',()=>{
 const job=pending();job.session.status='partial';job.progress.stage='collection_stopped';job.progress.capture_complete=false;job.reason='storefront_load_timeout';
 assert.equal(collectionPublicationPending(job),false);
 assert.equal(collectionReadEvidence(job).unpublished,true);
 assert.match(collectionFailureDetails(job).cause,/未入库/);
});

test('pending metadata cannot override a verified finished release or authorize another scope',()=>{
 for(const change of [{kind:'sku'},{shop_id:'invalid'},{status:'complete'},{progress:{stage:'publication_pending_validation',accepted_into_history:true}}]){
  assert.equal(collectionPublicationPending({...pending(),...change}),false);
 }
});
