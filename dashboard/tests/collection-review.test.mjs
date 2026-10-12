import test from 'node:test';
import assert from 'node:assert/strict';
import {collectionQuantityReviewPending,collectionReviewEvidence,collectionReviewPayload,collectionProcess,collectionPublicationStage,collectionCatalogueChange} from '../src/content/dashboard/collection-progress.js';
const shopId='shop_'+('a'.repeat(24)),jobId='collect_'+('b'.repeat(32));
const review=(patch={})=>({available:true,can_continue:true,shop_id:shopId,job_id:jobId,capture_job_id:'capture_'+('c'.repeat(32)),snapshot_sha256:'d'.repeat(64),reference_run_id:'run_'+('e'.repeat(24)),current_count:551,reference_count:552,missing_count:1,added_count:0,missing_cards:[{observation_id:10662,title:'合成待核对商品',sales_raw:'已抢1件',image_url:'https://example.invalid/image.jpg'}],added_cards:[],technical_integrity_passed:true,accepted_into_history:false,dashboard_built:false,...patch});
const job=(patch={})=>({id:jobId,kind:'shop',shop_id:shopId,status:'manual_review',reason:'capture_gate_requires_review',gate:{valid:true,status:'passed',coverage_drop_requires_review:true},...patch});
const complete=(patch={})=>job({status:'complete',reason:null,dashboard_built:true,receipt:{ok:true,status:'finished',shop_id:shopId,run_id:'run_'+('f'.repeat(24)),snapshot_status:'complete',new_run:{status:'complete',cards:551,image_refs:551}},...patch});

test('quantity review is narrowly distinguished from partial, invalid, SKU and other technical failure gates',()=>{
 assert.equal(collectionQuantityReviewPending(job()),true);
 for(const patch of [{kind:'sku'},{status:'failed'},{reason:'capture_lock_held'},{gate:{valid:false,status:'passed',coverage_drop_requires_review:true}},{gate:{valid:true,status:'partial',coverage_drop_requires_review:true}},{gate:{valid:true,status:'passed',coverage_drop_requires_review:false}}])assert.equal(collectionQuantityReviewPending(job(patch)),false);
});
test('review evidence requires exact shop, sealed capture, reference and card multiplicity binding',()=>{
 const accepted=collectionReviewEvidence(review(),shopId,jobId);assert.equal(accepted.current,551);assert.equal(accepted.reference,552);assert.equal(accepted.canContinue,true);assert.equal(accepted.missingCards[0].observationId,10662);assert.equal(accepted.missingCards[0].salesRaw,'已抢1件');assert.equal('image_url' in accepted.missingCards[0],false);
 for(const patch of [{shop_id:'shop_'+('f'.repeat(24))},{job_id:'collect_'+('f'.repeat(32))},{capture_job_id:null},{snapshot_sha256:'bad'},{reference_run_id:''},{current_count:'551'},{reference_count:551},{missing_count:2},{added_count:1},{accepted_into_history:true},{dashboard_built:true},{missing_cards:[{},{}]},{missing_cards:null}])assert.throws(()=>collectionReviewEvidence(review(patch),shopId,jobId));
});
test('only the server-confirmed technical review can enable the explicit continuation',()=>{
 for(const patch of [{can_continue:false},{technical_integrity_passed:false},{technical_integrity_passed:'true'}]){const evidence=collectionReviewEvidence(review(patch),shopId,jobId);assert.equal(evidence.canContinue,false);assert.throws(()=>collectionReviewPayload(evidence));}
 assert.deepEqual(collectionReviewEvidence({available:false,can_continue:false,shop_id:shopId,job_id:jobId},shopId,jobId),{available:false,canContinue:false});
});
test('one explicit continuation binds real counts and supplies a precise review note without a fresh collection',()=>{
 const payload=collectionReviewPayload(collectionReviewEvidence(review(),shopId,jobId));
 assert.equal(payload.confirm,true);assert.equal(payload.shop_id,shopId);assert.equal(payload.job_id,jobId);assert.equal(payload.current_count,551);assert.equal(payload.reference_count,552);assert.equal(payload.snapshot_sha256,review().snapshot_sha256);assert.equal(payload.reference_run_id,review().reference_run_id);assert.match(payload.review_note,/本轮 551 张.*参考轮 552 张/);assert.match(payload.review_note,/保留历史.*不推断下架/);assert.doesNotMatch(payload.review_note,/批准|确认数量|人工复核/);assert.equal('kind' in payload,false);
 assert.match(collectionReviewPayload(collectionReviewEvidence(review(),shopId,jobId),' 用户补充 ').review_note,/补充：用户补充$/);
});
test('process steps follow actual worker stage and have no invented percentage or timer',()=>{
 for(const [stage,index] of [['shop',0],['images',1],['image_validation',1],['release_preparation',2],['release_commit',2],['dashboard_build',3]]){
  const process=collectionProcess(job({status:'running',progress:{stage},reason:null}));assert.equal(process.steps[index].state,'current');assert.equal(process.steps[4].state,'pending');assert.equal(process.finished,false);assert.equal('percent' in process,false);
 }
 const pending=collectionProcess(job());assert.equal(pending.review,true);assert.equal(pending.steps[0].state,'review');assert.equal(pending.steps[1].state,'pending');assert.match(pending.note,/按本轮实际数量继续检查主图/);assert.doesNotMatch(pending.note,/确认数量/);
});
test('daily catalogue counts are change clues and accept decreases, additions and unchanged snapshots',()=>{
 for(const [current,reference,phrase] of [[551,552,'减少 1 张'],[600,552,'增加 48 张'],[551,551,'数量不变']]){
  const change={count_policy:'latest_verified_capture',current_count:current,reference_count:reference,reference_run_id:'run_'+('e'.repeat(24))};
  const value=collectionCatalogueChange(job({status:'running',reason:null,catalogue_change:change}));assert.equal(value.delta,current-reference);assert.ok(value.text.includes(phrase));assert.match(value.text,/按本轮实际记录每日更新，历史记录保留/);
 }
 assert.equal(collectionCatalogueChange(complete({catalogue_change:{count_policy:'latest_verified_capture',current_count:600,reference_count:552,reference_run_id:'run_'+('e'.repeat(24))}})),null);
 assert.equal(collectionCatalogueChange(job({catalogue_change:{current_count:551,reference_count:552}})),null);
 const grown=collectionReviewEvidence(review({count_policy:'latest_verified_capture',current_count:554,reference_count:552,missing_count:0,added_count:2,missing_cards:[],added_cards:[{title:'新增原卡A'},{title:'新增原卡B'}]}),shopId,jobId);assert.equal(grown.current,554);assert.equal(grown.countPolicy,'latest_verified_capture');assert.equal(grown.canContinue,true);
});
test('daily preparation names the actual data check while legacy protocols keep their backup stage',()=>{
 const daily=collectionPublicationStage(job({progress:{stage:'release_preparation',release_protocol:'daily-release-v1'}}));assert.equal(daily.label,'正在核验本轮商品，准备保存');assert.doesNotMatch(daily.label,/备份|预演/);
 assert.match(collectionPublicationStage(job({progress:{stage:'release_preparation',release_protocol:'legacy-paired-release'}})).label,/备份并预演/);
});
test('all-complete process requires independently released image coverage plus the real dashboard result',()=>{
 assert.equal(collectionProcess(complete()).finished,true);assert.ok(collectionProcess(complete()).steps.every(step=>step.state==='done'));
 for(const patch of [{dashboard_built:false},{receipt:null},{status:'partial'},{status:'failed'},{reason:'dashboard_build_failed'},{image_summary:{total:551,saved:550,missing:1,status:'partial'}},{receipt:{...complete().receipt,new_run:{status:'complete',cards:551,image_refs:550}}}]){const process=collectionProcess(complete(patch));assert.equal(process.finished,false);assert.notEqual(process.steps[4].state,'done');}
 const fake=collectionProcess(complete({receipt:null}));assert.doesNotMatch(fake.note,/数据已更新|均已完成/);
 assert.equal(collectionProcess(complete(),'shop_'+('f'.repeat(24))),null);assert.equal(collectionProcess(job({kind:'sku'})),null);
});
