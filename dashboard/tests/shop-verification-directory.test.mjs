import test from 'node:test';
import assert from 'node:assert/strict';
import {collectionDirectory,collectionEvidence,collectionCategories,filterCollectionDirectory} from '../src/content/dashboard/collection-directory-model.js';

const A='shop_'+'a'.repeat(24),B='shop_'+'b'.repeat(24),C='shop_'+'c'.repeat(24);
const TA='target_'+'1'.repeat(24),AA='observed_shop_'+'2'.repeat(24),TB='target_'+'3'.repeat(24),TC='target_'+'4'.repeat(24),TD='target_'+'5'.repeat(24);
const G='shop_group_'+'6'.repeat(24),H='shop_group_'+'7'.repeat(24);
const ANIME='category_'+'8'.repeat(24),PET='category_'+'9'.repeat(24);
const labels={unclassified:'未分类',[ANIME]:'二次元',[PET]:'宠物'};
const target=(target_id,shop_id,extra={})=>({target_id,shop_id,display_name:'SYNTHETIC 同名店',observed_shop_name:'SYNTHETIC 同名店',status:'observed',identity_status:'stable_url',shop_category:ANIME,can_configure_tracking:target_id.startsWith('target_'),tracking_status:'unconfigured',tracking_revision:0,source_url:`https://mobile.yangkeduo.com/mall_page.html?mall_id=${shop_id===A?'111':shop_id===B?'222':'333'}`,...extra});
const run=(run_id,shop_id,card_count,extra={})=>({run_id,shop_id,card_count,status:'complete',end_boundary_observed:true,observed_to:'2026-10-11T03:00:00Z',...extra});
const native=value=>JSON.parse(JSON.stringify(value));
function freeze(value){if(value&&typeof value==='object'){Object.freeze(value);for(const part of Object.values(value))freeze(part);}return value;}
function fixture(basis='associated_share_source'){
 const rows=[target(TA,A),target(AA,A,{display_name:'SYNTHETIC 已有旧入口',can_configure_tracking:false}),target(TB,B),target(TC,C,{display_name:'SYNTHETIC 独立宠物店',observed_shop_name:'SYNTHETIC 独立宠物店',shop_category:PET})];
 const associated=basis==='associated_share_source',members=associated?rows.slice(0,3):rows.slice(0,2);
 const group={id:G,category_id:ANIME,primary_shop_id:A,shop_ids:associated?[A,B]:[A],target_ids:members.map(row=>row.target_id),basis,source_evidence_verified:associated,same_store_identity_verified:!associated,review_required:associated};
 for(const row of members)row.shop_verification={group_id:G,primary_shop_id:A,related_shop_ids:group.shop_ids.slice(),group_category:ANIME,basis,source_evidence_verified:group.source_evidence_verified,same_store_identity_verified:group.same_store_identity_verified,display_deduplicated:true,review_required:group.review_required};
 return {queries:{competitor_targets:{rows},runs:{rows:[run('run-a',A,100),run('run-old-a',A,90,{observed_to:'2026-10-10T03:00:00Z'}),run('run-b',B,40),run('run-c',C,999)]},shopCategories:labels},verification:{status:'ok',groups:[group]}};
}
const directory=value=>collectionDirectory(value.queries,undefined,labels,value.verification);
const memberIds=entries=>entries.flatMap(entry=>entry.members.map(row=>row.target_id)).sort();
function fallback(value,expected=[AA,TA,TB,TC]){
 const entries=directory(value);assert.equal(entries.some(entry=>entry.verification),false,'invalid metadata may not grant group authority');
 assert.deepEqual(memberIds(entries),expected.slice().sort(),'original live target rows remain visible exactly once');
 return entries;
}

test('typed identity folds same-SID registrations without requiring independent source-proof flags',()=>{
 const value=fixture('typed_identity'),entries=directory(value),entry=entries.find(row=>row.verification);
 assert.equal(entries.length,3);assert.equal(entry.members.length,2);assert.equal(entry.target.target_id,TA);assert.equal(entry.target.shop_id,A);assert.equal(entry.coverage.latest.card_count,100);
 assert.deepEqual(entry.verification,{id:G,basis:'typed_identity',category:ANIME,primaryShopId:A,shopIds:[A],targetIds:[TA,AA],reviewRequired:false,sourceEvidenceVerified:false,sameStoreIdentityVerified:true});
 assert.equal(entry.status,'ready');assert.equal(entry.members[0],value.queries.competitor_targets.rows[0]);assert.equal(entry.members[1],value.queries.competitor_targets.rows[1]);
 assert.equal(collectionCategories(entries,labels).find(category=>category.id===ANIME).count,2);
});

test('cross-SID association remains review-only and never borrows member histories or tasks into the primary shop',()=>{
 const value=fixture(),b=value.queries.competitor_targets.rows[2];
 b.latest_collection={id:'collect_'+'a'.repeat(32),shop_id:B,status:'running',created_at:'2026-10-11T04:00:00Z',progress:{cards:700}};
 b.onboarding={id:'onboard_'+'b'.repeat(32),shop_id:B,target_id:TB,status:'running',job:b.latest_collection};
 const entries=directory(value),entry=entries.find(row=>row.verification);assert.equal(entries.length,2);assert.equal(entry.members.length,3);
 assert.equal(entry.verification.sameStoreIdentityVerified,false);assert.equal(entry.verification.reviewRequired,true);assert.equal(entry.status,'attention');assert.equal(entry.statusLabel,'关联待核验');
 assert.equal(entry.target.shop_id,A);assert.equal(entry.target.target_id,TA);assert.equal(entry.coverage.latest.shop_id,A);assert.equal(entry.coverage.latest.card_count,100);
 assert.deepEqual(entry.coverage.runs.map(row=>row.run_id),['run-a','run-old-a']);assert.equal(entry.coverage.historyCount,2);assert.notEqual(entry.status,'running');
 assert.equal(b.shop_id,B);assert.equal(b.latest_collection.shop_id,B);assert.equal(entry.members.find(row=>row.target_id===TB),b);
 assert.equal(collectionCategories(entries,labels).find(category=>category.id===ANIME).count,1);
});

test('associated evidence keeps every original target and every member shop round without merging or including other shops',()=>{
 const value=fixture(),entry=directory(value).find(row=>row.verification),evidence=collectionEvidence([entry],value.queries);
 assert.deepEqual(evidence.targets.map(row=>row.target_id),[TA,AA,TB]);assert.deepEqual(evidence.runs.map(row=>row.run_id),['run-a','run-old-a','run-b']);
 for(const row of evidence.targets)assert.equal(row,value.queries.competitor_targets.rows.find(original=>original.target_id===row.target_id));
 for(const row of evidence.runs)assert.equal(row,value.queries.runs.rows.find(original=>original.run_id===row.run_id));
 assert.equal(evidence.runs.find(row=>row.shop_id===B).card_count,40);assert.equal(evidence.runs.some(row=>row.shop_id===C),false);assert.deepEqual(collectionEvidence([],value.queries),{targets:[],runs:[]});
});

test('top-level and per-row group declarations must agree completely or retain the separate original shops',()=>{
 const changes=[
  value=>{value.verification.groups[0].target_ids=[TA,TB];},
  value=>{value.verification.groups[0].target_ids.push(TD);},
  value=>{value.verification.groups[0].shop_ids=[A];},
  value=>{value.verification.groups[0].shop_ids.push(C);},
  value=>{value.verification.groups[0].primary_shop_id=C;},
  value=>{delete value.queries.competitor_targets.rows[1].shop_verification;},
  value=>{value.queries.competitor_targets.rows[2].shop_verification.related_shop_ids=[B];},
  value=>{value.queries.competitor_targets.rows[2].shop_verification.primary_shop_id=B;},
  value=>{value.queries.competitor_targets.rows[2].shop_verification.group_category=PET;},
  value=>{value.queries.competitor_targets.rows[2].shop_verification.display_deduplicated=false;},
  value=>{value.queries.competitor_targets.rows[3].shop_verification=native(value.queries.competitor_targets.rows[0].shop_verification);}
 ];
 for(const change of changes){const value=fixture();change(value);const entries=fallback(value);assert.equal(entries.length,3);assert.equal(entries.find(row=>row.target.shop_id===B).coverage.latest.card_count,40);}
});

test('duplicate group identities, target memberships and source target rows cannot authorize a folded group',()=>{
 for(const change of [
  value=>{value.verification.groups.push(native(value.verification.groups[0]));},
  value=>{value.verification.groups.push({...native(value.verification.groups[0]),id:H});},
  value=>{value.verification.groups[0].target_ids.push(TA);},
  value=>{value.verification.groups[0].shop_ids.push(B);}
 ]){const value=fixture();change(value);fallback(value);}
 const duplicateTarget=fixture();duplicateTarget.queries.competitor_targets.rows.push({...duplicateTarget.queries.competitor_targets.rows[0]});
 assert.equal(directory(duplicateTarget).some(entry=>entry.verification),false);
});

test('only declared proof bases and literal proof flags grant the matching bounded presentation scope',()=>{
 for(const patch of [{id:'shop_group_bad'},{basis:'typed_same_store'},{basis:'same_name'},{review_required:false},{review_required:'true'},{source_evidence_verified:false},{source_evidence_verified:'true'},{same_store_identity_verified:true},{same_store_identity_verified:0},{primary_shop_id:TA},{shop_ids:[]},{target_ids:[]}]){
  const value=fixture();Object.assign(value.verification.groups[0],patch);fallback(value);
 }
 for(const patch of [{basis:'typed_identity'},{source_evidence_verified:'true'},{same_store_identity_verified:true},{review_required:false},{display_deduplicated:'true'},{related_shop_ids:[A,A]}]){
  const value=fixture();Object.assign(value.queries.competitor_targets.rows[0].shop_verification,patch);fallback(value);
 }
 const unclassified=fixture();unclassified.verification.groups[0].category_id='unclassified';
 for(const row of unclassified.queries.competitor_targets.rows.slice(0,3)){row.shop_category='unclassified';row.shop_verification.group_category='unclassified';}
 fallback(unclassified);
});

test('matching names and leftover row hints never group distinct SIDs without an accepted top-level declaration',()=>{
 for(const verification of [undefined,null,{}, {groups:[]},{groups:null}]){
  const value=fixture(),entries=collectionDirectory(value.queries,undefined,labels,verification);
  assert.equal(entries.length,3);assert.equal(entries.some(row=>row.verification),false);
  assert.equal(entries.filter(row=>row.name==='SYNTHETIC 同名店').length,2);assert.equal(entries.find(row=>row.target.shop_id===A).members.length,2);
 }
});

test('changed live classification invalidates stale grouping and same-SID classification conflicts remain explicit',()=>{
 const value=fixture(),live=value.queries.competitor_targets.rows.map(row=>({...row,shop_category:row.shop_id===B?PET:row.shop_category}));
 const entries=collectionDirectory(value.queries,live,labels,value.verification);assert.equal(entries.length,3);assert.equal(entries.some(row=>row.verification),false);
 assert.equal(entries.find(row=>row.target.shop_id===B).category,PET);assert.equal(entries.find(row=>row.target.shop_id===A).category,ANIME);
 assert.deepEqual(filterCollectionDirectory(entries,{category:PET}).map(row=>row.target.shop_id),[B,C]);assert.equal(value.queries.competitor_targets.rows[2].shop_category,ANIME);
 const conflict=fixture('typed_identity');conflict.queries.competitor_targets.rows[1].shop_category=PET;
 const own=directory(conflict).find(row=>row.target.shop_id===A);assert.equal(own.verification,undefined);assert.equal(own.category,'__conflict');assert.equal(own.categoryLabel,'分类待核对');
 assert.equal(filterCollectionDirectory(directory(conflict),{category:ANIME}).some(row=>row.target.shop_id===A),false);
});

test('unverified or conflicting members cannot claim group coverage or borrow a verified SID task',()=>{
 for(const patch of [{identity_status:undefined,can_configure_tracking:false},{status:'needs_identity'},{identity_conflict:true}]){
  const value=fixture(),pending=value.queries.competitor_targets.rows[2];Object.assign(pending,patch);
  pending.latest_collection={id:'collect_'+'b'.repeat(32),shop_id:B,status:'running',progress:{cards:800}};
  const entries=directory(value);assert.equal(entries.some(row=>row.verification),false);const entry=entries.find(row=>row.target.target_id===TB);
  assert.equal(entry.members.length,1);assert.equal(entry.coverage.latest,null);assert.equal(entry.coverage.canAnalyze,false);assert.notEqual(entry.status,'running');assert.notEqual(entry.status,'ready');
  const evidence=collectionEvidence([entry],value.queries);assert.equal(evidence.targets[0],pending);assert.deepEqual(evidence.runs,[]);
 }
});

test('a deleted member or independent deleted alias blocks its SID association while preserving the other live shop',()=>{
 for(const sid of [A,B]){
  const value=fixture();value.queries.competitor_targets.rows.push(target(TD,sid,{is_deleted:true}));
  const entries=directory(value);assert.equal(entries.some(row=>row.verification),false,'a surviving member cannot retain a primary pointing to a deleted SID');
  assert.equal(entries.some(row=>row.target.shop_id===sid),false);const remaining=entries.find(row=>row.target.shop_id===(sid===A?B:A));assert.ok(remaining);
  assert.equal(remaining.coverage.latest.shop_id,remaining.target.shop_id);assert.equal(remaining.coverage.latest.card_count,sid===A?40:100);
 }
 const deletedMember=fixture();deletedMember.queries.competitor_targets.rows[2].is_deleted=true;
 const entries=directory(deletedMember);assert.equal(entries.some(row=>row.verification),false);assert.equal(entries.some(row=>row.target.shop_id===B),false);
});

test('primary action scope remains the declared real target and an associated member remains independently addressable',()=>{
 const value=fixture();value.queries.competitor_targets.rows[2].can_configure_tracking=true;value.queries.competitor_targets.rows[2].onboarding={status:'ready',shop_id:B,target_id:TB};
 value.verification.groups[0].target_ids.reverse();value.verification.groups[0].shop_ids.reverse();
 const entry=directory(value).find(row=>row.verification);assert.equal(entry.target.target_id,TA);assert.equal(entry.target.shop_id,A);
 const picked=filterCollectionDirectory([entry],{search:B});assert.equal(picked.length,1);assert.equal(picked[0].members.find(row=>row.target_id===TB).shop_id,B);
 assert.equal(picked[0].members.find(row=>row.target_id===TB).onboarding.target_id,TB);assert.equal(picked[0].target.shop_id,A,'a member search does not silently retarget the primary operation');
 assert.deepEqual(entry.coverage.runs.map(row=>row.shop_id),[A,A]);
});

test('the entire grouped viewing pipeline is pure, sends zero requests and preserves original evidence objects',()=>{
 const value=freeze(fixture()),before=JSON.stringify(value),originalFetch=globalThis.fetch;let requests=0;
 globalThis.fetch=()=>{requests++;throw new Error('No grouped view may call the business service');};
 try{
  const entries=directory(value),shown=filterCollectionDirectory(entries,{category:ANIME,status:'attention',search:'旧入口'}),evidence=collectionEvidence(shown,value.queries);
  assert.equal(shown.length,1);assert.equal(collectionCategories(entries,labels).find(row=>row.id===ANIME).count,1);assert.equal(evidence.targets.length,3);assert.equal(evidence.runs.length,3);
  assert.equal(shown[0].members.find(row=>row.target_id===TB),value.queries.competitor_targets.rows[2]);
  assert.deepEqual(Object.keys(shown[0].verification).sort(),['id','basis','category','primaryShopId','shopIds','targetIds','reviewRequired','sourceEvidenceVerified','sameStoreIdentityVerified'].sort());
  assert.equal(JSON.stringify(value),before);assert.equal(requests,0);
 }finally{globalThis.fetch=originalFetch;}
});
