import test from 'node:test';
import assert from 'node:assert/strict';
import {collectionPartialPublication,collectionReadEvidence,collectionStoppedCause,collectionFailureDetails,collectionProcess,collectionReleasedImages,collectionQuantityReviewPending} from '../src/content/dashboard/collection-progress.js';
import {tableShopScope,buildTableView,exportProductTable,tableLaneTitle} from '../src/content/dashboard/product-tables-model.js';

const shopId='shop_'+'1'.repeat(24),otherShop='shop_'+'2'.repeat(24),runId='run_'+'3'.repeat(24);
const partialJob=()=>({id:'collect_'+'4'.repeat(32),kind:'shop',shop_id:shopId,status:'manual_review',reason:'capture_gate_requires_review',message:'部分覆盖、卡数减少或取消，需复核',dashboard_built:false,session:{status:'partial',cardCount:2000},progress:{cards:2000,accepted_into_history:false,terminal:true,capture_complete:false,stop:'scroll_failed'},partial_publication:{status:'partial',run_id:runId,shop_id:shopId,cards:2000,image_saved:1950,image_missing:50,dashboard_built:true,verified:true}});

test('verified independent partial publication reports imported coverage without changing capture evidence or completeness',()=>{
 const job=partialJob(),before=JSON.stringify(job),p=collectionPartialPublication(job);
 assert.equal(p.cards,2000);assert.equal(p.imageSaved,1950);assert.equal(p.imageMissing,50);
 assert.match(p.note,/已入库/);assert.match(p.note,/不代表全店商品总数/);
 assert.match(p.note,/未出现商品不判断下架或销量为零/);
 assert.deepEqual(collectionReadEvidence(job),{recorded:2000,committed:true,retained:false,unpublished:false});
 assert.equal(collectionStoppedCause(job),null);
 assert.equal(collectionFailureDetails(job).summary,'已入库（部分采集）');
 assert.equal(collectionFailureDetails(job).reason,'capture_gate_requires_review');
 assert.doesNotMatch(collectionFailureDetails(job).cause,/未入库|卡数减少/);
 assert.equal(collectionProcess(job).finished,false);assert.match(collectionProcess(job).steps.at(-1).label,/未确认/);
 assert.equal(collectionReleasedImages(job).status,'unknown');
 assert.equal(collectionQuantityReviewPending(job),false);
 assert.equal(JSON.stringify(job),before);
});

test('foreign, malformed, unverified, unpublished, live or blocked partial metadata cannot prove an import',()=>{
 const changes=[{shop_id:otherShop},{run_id:'run_wrong'},{cards:0},{cards:'2000'},{cards:-1},{image_saved:2000},{image_missing:-1},{image_saved:null},{image_missing:49},{verified:false},{verified:'true'},{dashboard_built:false},{status:'complete'}];
 for(const change of changes){const job=partialJob();Object.assign(job.partial_publication,change);assert.equal(collectionPartialPublication(job),null,JSON.stringify(change));assert.equal(collectionReadEvidence(job).committed,false);assert.equal(collectionReadEvidence(job).unpublished,true);}
 for(const change of [{kind:'sku'},{id:'wrong'},{status:'running'},{status:'queued'},{status:'complete'},{host_attempt_open:true},{host_status_unavailable:true}]){const job={...partialJob(),...change};assert.equal(collectionPartialPublication(job),null,JSON.stringify(change));}
 assert.equal(collectionPartialPublication(partialJob(),otherShop),null);
 assert.equal(collectionPartialPublication(null),null);
});

test('only-partial shop exposes all 2000 original cards and exact coverage in catalog/export without manufacturing hot or new lanes',()=>{
 const q=rows=>({rows}),observations=Array.from({length:2000},(_,i)=>({observation_id:i+1,run_id:runId,shop_id:shopId,view_order:i+1,title:`合成商品 ${i+1}`,normalized_title:`合成商品 ${i+1}`,sales_raw:i===0?'销量未显示':i===1?'已拼0件':`已拼${i}件`,sales_value:i===0?null:i===1?0:i,sales_label:'已拼',sales_unit:'件',sales_precision:i===0?'missing':'exact_display'}));
 const data={runs:q([{shop_id:shopId,run_id:runId,status:'partial',end_boundary_observed:false},{shop_id:otherShop,run_id:'foreign',status:'complete',end_boundary_observed:true}]),observations:q([...observations,{observation_id:'foreign',run_id:'foreign',shop_id:otherShop,title:'别店产品'}]),product_table_shops:q([{shop_id:shopId,latest_run_id:runId,reference_run_id:null,latest_card_count:2000,latest_is_complete:false,baseline_state:'no_baseline'}]),product_table_items:q([])};
 const scope=tableShopScope(data,shopId),view=buildTableView(scope,'catalog'),exported=exportProductTable(view,scope.shop,'2026-10-08T00:00:00Z');
 assert.equal(view.items.length,2000);assert.equal(view.originals.length,2000);assert.equal(view.groups.length,2000);assert.equal(view.catalogComplete,false);assert.equal(tableLaneTitle(view),'已采集商品（部分）');
 assert.ok(view.items.every(row=>row.run_is_complete===false&&row.run_status==='partial'&&!row.reason.includes('完整参考轮')));
 assert.equal(view.items.find(row=>row.observation_id===1).sales_value,null);assert.equal(view.items.find(row=>row.observation_id===2).sales_value,0);
 assert.equal(buildTableView(scope,'hot').items.length,0);assert.equal(buildTableView(scope,'new_watch').items.length,0);
 assert.equal(exported.source_observations.length,2000);assert.equal(exported.coverage.source_card_count,2000);assert.equal(exported.coverage.scope,'partial_observed_cards');assert.equal(exported.coverage.full_shop_count_known,false);assert.equal(exported.coverage.is_complete,false);
 assert.ok(exported.source_runs.every(row=>row.shop_id===shopId));assert.ok(exported.source_observations.every(row=>row.run_id===runId));
 assert.equal(exported.source_observations[0],observations[0]);
});
