// Isolated pacing tests: fake monotonic clock and public DOM, no browser or DB.
import nodeTest,{after} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import crypto from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import {createFrontierWaiter,readFrontierHint} from '../scripts/collection_frontier_wait.mjs';
import {createRenderedCapture,readRenderedDom} from '../scripts/rendered_capture_driver.mjs';
import {ReviewError} from '../scripts/local_browser.mjs';

const SHOP='SYNTHETIC FRONTIER SHOP',URL='https://mobile.yangkeduo.com/mall_page.html?mall_id=123';
const results=[];
function test(name,fn){nodeTest(name,async t=>{try{await fn(t);results.push({name,status:'passed'});}
 catch(error){results.push({name,status:'failed',error:String(error)});throw error;}});}
const current=(reads=1,cards=10,pending=0)=>({phase:'running',progress:{cards,pending,noProgressReads:reads}});
const validHint=()=>({url:URL,text:SHOP,shopVerified:true,listPresent:true,latestSelected:true,
 login:false,challenge:false,cards:10,pending:0,endVisible:false,loadingVisible:true});
function fixture({hint=()=>validHint(),onProbe=null,onSleep=null,onProgress=null,onRecord=null,progressMs=0,recordMs=0}={}){
 let clock=0,cancel=false,active=0,maxActive=0;
 const probes=[],sleeps=[],receipts=[],progress=[];
 const browser={evaluate:async(fn,arg,options)=>{
  assert.equal(fn,readFrontierHint);assert.deepEqual(arg,{shopName:SHOP});
  assert.equal(options.timeoutMs,3000);
  active++;maxActive=Math.max(maxActive,active);probes.push({at:clock,timeoutMs:options.timeoutMs});
  try{if(onProbe)await onProbe(api,options);return await hint(clock,api);}
  finally{active--;}
 },scroll:()=>assert.fail('A hint must never scroll'),goto:()=>assert.fail('A hint must never navigate')};
 const waiter=createFrontierWaiter(browser,{shopName:SHOP,sourceUrl:URL,now:()=>clock,
  cancelled:async()=>cancel,sleep:async ms=>{assert.ok(ms>0&&ms<=250);sleeps.push(ms);clock+=ms;if(onSleep)await onSleep(api);},
  progress:async value=>{progress.push(value);clock+=progressMs;if(onProgress)await onProgress(api);},record:async value=>{receipts.push(value);clock+=recordMs;if(onRecord)await onRecord(api);}});
 const api={waiter,probes,sleeps,receipts,progress,get clock(){return clock;},get maxActive(){return maxActive;},
  advance:ms=>{clock+=ms;},cancel:()=>{cancel=true;}};
 return api;
}

test('a slow append after the previous five-second failure window wakes only a formal read',async()=>{
 const f=fixture({hint:ms=>({...validHint(),cards:ms>=8000?12:10})});
 const state=current(),original=structuredClone(state),outcome=await f.waiter.wait(state);
 assert.equal(f.clock,8000);assert.equal(outcome.outcome,'formal_read_required');
 assert.equal(outcome.cancelled,false);assert.equal(f.receipts[0].last_hint.cards,12);
 assert.deepEqual(state,original);assert.equal('phase' in outcome,false);assert.equal('complete' in outcome,false);
 assert.equal(f.maxActive,1);assert.ok(f.sleeps.every(ms=>ms<=250));
});
test('new pending slots and pending-to-ready transitions use the same ready-plus-pending baseline',async()=>{
 for(const [state,hint]of [[current(1,10,0),{cards:10,pending:2}],
  [current(1,10,1),{cards:11,pending:0}]]){
  const f=fixture({hint:ms=>({...validHint(),...(ms>=5000?hint:{cards:state.progress.cards,pending:state.progress.pending})})});
  const result=await f.waiter.wait(state);assert.equal(result.outcome,'formal_read_required');assert.equal(f.clock,5000);
 }
});
test('a same-origin stable mall id on a non-storefront pathname cannot wake collection',async()=>{
 const f=fixture({hint:()=>({...validHint(),url:'https://mobile.yangkeduo.com/goods.html?mall_id=123',cards:12})});
 await assert.rejects(f.waiter.wait(current()),error=>error instanceof ReviewError&&error.reason==='frontier_scope_changed');
 assert.equal(f.probes.length,1);assert.equal(f.sleeps.length,0);
});
test('two bounded waits still stop a real driver without a verified end boundary as a durable partial prefix',async()=>{
 const parent=path.resolve(os.tmpdir()),directory=await fs.mkdtemp(path.join(parent,'pdd-frontier-partial-'));
 try{
  let index=0,scrolls=0;
  const tab={id:'SYNTHETIC FRONTIER PARTIAL',playwright:{evaluate:async(fn,arg)=>{
   assert.equal(fn,readRenderedDom);assert.equal(arg.shopName,SHOP);index++;
   const y=index===1?0:260,position={top:100,left:10,bottom:260,viewportTop:100-y,viewportBottom:260-y};
   const item={slot:'0:0',domColumn:0,domRow:0,title:'SYNTHETIC PRODUCT',identityTitle:'SYNTHETIC PRODUCT',
    imageUrl:'https://example.invalid/frontier.jpg',rawImageUrl:'https://example.invalid/frontier.jpg',goodsUrl:null,goodsId:null,
    salesRaw:null,priceRaw:'¥2',rawText:'SYNTHETIC PRODUCT',ready:true,pendingReasons:[],position,inViewport:y===0};
   return {at:`2026-10-08T01:00:0${index}.000Z`,pageUrl:URL,shopVerified:true,listPresent:true,scrollTop:y,
    viewportHeight:300,viewportWidth:1000,scrollHeight:8000,columnLayoutVerified:true,columnSlotCounts:[1],loadedCardCount:1,
    slotManifest:[{slot:item.slot,domColumn:0,domRow:0,state:'ready',position:{...position},pendingReasons:[]}],
    cards:[item],readCoverageBottom:260,endBoundaryObserved:false,boundaries:[],recommendations:[]};
  }},scroll:async()=>{scrolls++;}};
  const capture=await createRenderedCapture(tab,directory,{sourceUrl:URL,shopName:SHOP,checkpointReference:'.'});
  const f=fixture({hint:()=>({...validHint(),cards:1,pending:0,endVisible:false})});
  await capture.capture();await capture.step();
  const state=()=>({phase:'running',progress:capture.status()});
  const first=await f.waiter.wait(state());assert.equal(first.outcome,'budget_elapsed');assert.equal(first.exhausted,false);await capture.step();
  const second=await f.waiter.wait(state());assert.equal(second.outcome,'budget_elapsed');assert.equal(second.exhausted,true);
  assert.equal(f.clock,30000);assert.equal(index,3);assert.equal(scrolls,1);
  const snapshot=await capture.snapshot('storefront_load_timeout');assert.equal(snapshot.status,'partial');assert.equal(snapshot.endBoundaryObserved,false);
  assert.equal(snapshot.collectionEvidence.stopReason,'storefront_load_timeout');
  assert.equal(snapshot.collectionEvidence.verifiedBatchCount,3);assert.equal(snapshot.rows.length,1);
  await assert.rejects(fs.stat(path.join(directory,'batch_0004.json')),error=>error.code==='ENOENT');
 }finally{
  assert.equal(path.dirname(path.resolve(directory)),parent);assert.ok(path.basename(directory).startsWith('pdd-frontier-partial-'));
  await fs.rm(directory,{recursive:true});
 }
});
test('a real stall waits at most fifteen seconds at each of the first two formal no-progress reads',async()=>{
 const f=fixture();assert.equal((await f.waiter.wait(current(1))).outcome,'budget_elapsed');
 assert.equal(f.clock,15000);const before=f.probes.length;
 assert.equal((await f.waiter.wait(current(1))).waited,false);assert.equal(f.probes.length,before);
 assert.equal((await f.waiter.wait(current(2))).outcome,'budget_elapsed');assert.equal(f.clock,30000);
 assert.equal((await f.waiter.wait(current(3))).waited,false);assert.equal(f.clock,30000);
 assert.deepEqual(f.receipts.map(r=>r.no_progress_reads),[1,2]);
 assert.deepEqual(f.waiter.status(),{frontier_wait_ms:30000,total_wait_ms:30000,frontier_limit_ms:30000,total_limit_ms:120000});
});
test('new progress resets the local streak and last read while the 120-second total budget is never replenished',async()=>{
 const f=fixture();
 for(let streak=0;streak<4;streak++){
  await f.waiter.wait(current(0));assert.equal(f.waiter.status().frontier_wait_ms,0);
  await f.waiter.wait(current(1));await f.waiter.wait(current(2));
  assert.equal(f.waiter.status().total_wait_ms,(streak+1)*30000);
 }
 const probes=f.probes.length;await f.waiter.wait(current(0));
 assert.deepEqual(await f.waiter.wait(current(1)),{cancelled:false,waited:false,exhausted:true,outcome:'budget_exhausted'});
 assert.deepEqual(await f.waiter.wait(current(2)),{cancelled:false,waited:false,exhausted:true,outcome:'budget_exhausted'});
 assert.equal(f.probes.length,probes);assert.equal(f.clock,120000);assert.equal(f.waiter.status().total_wait_ms,120000);
});

test('slow record I/O is counted before returning and the next read uses only the real remaining frontier budget',async()=>{
 const f=fixture({recordMs:4000});const first=await f.waiter.wait(current(1));assert.equal(first.exhausted,false);assert.equal(f.clock,19000);assert.equal(f.waiter.status().frontier_wait_ms,19000);assert.equal(f.waiter.status().total_wait_ms,19000);
 assert.equal(f.receipts[0].elapsed_ms,15000);assert.equal(f.receipts[0].timing_basis,'before_record_io');assert.equal(f.receipts[0].total_wait_ms,15000);
 const secondStart=f.clock,second=await f.waiter.wait(current(2));assert.equal(second.exhausted,true);assert.equal(second.outcome,'budget_elapsed');assert.equal(f.receipts[1].budget_ms,11000);assert.equal(f.receipts[1].elapsed_ms,11000);assert.equal(f.clock,34000);
 assert.equal(f.waiter.status().frontier_wait_ms,34000);assert.equal(f.waiter.status().total_wait_ms,34000);assert(f.probes.filter(p=>p.at>=secondStart).every(p=>p.at+p.timeoutMs<=30000));const probes=f.probes.length;assert.equal((await f.waiter.wait(current(3))).waited,false);assert.equal(f.probes.length,probes);
});

test('record I/O alone can exhaust the current budget and failed recording still consumes real elapsed time',async()=>{
 const f=fixture({recordMs:16000});const result=await f.waiter.wait(current(1));assert.equal(result.exhausted,true);assert.equal(f.clock,31000);assert.equal(f.waiter.status().frontier_wait_ms,31000);
 const probes=f.probes.length;assert.equal((await f.waiter.wait(current(2))).outcome,'budget_exhausted');assert.equal(f.probes.length,probes);
 const error=new Error('SYNTHETIC record failure'),failed=fixture({recordMs:4000,onRecord:()=>{throw error;}});await assert.rejects(failed.waiter.wait(current(1)),e=>e===error);assert.equal(failed.waiter.status().total_wait_ms,19000);
});

test('slow record I/O never replenishes the 120-second total budget across frontier resets',async()=>{
 const f=fixture({recordMs:4000});
 for(let streak=0;streak<3;streak++){await f.waiter.wait(current(0));await f.waiter.wait(current(1));await f.waiter.wait(current(2));}
 assert.equal(f.clock,102000);assert.equal(f.waiter.status().total_wait_ms,102000);await f.waiter.wait(current(0));await f.waiter.wait(current(1));assert.equal(f.clock,121000);const probes=f.probes.length;
 assert.equal((await f.waiter.wait(current(2))).outcome,'budget_exhausted');assert.equal(f.probes.length,probes);assert.equal(f.waiter.status().total_wait_ms,121000);
});
test('progress and RPC time consume the real wait budget and no probe is issued without its full three seconds',async()=>{
 const f=fixture({progressMs:200,onProbe:api=>api.advance(700)});
 await f.waiter.wait(current(1));
 assert.equal(f.clock,15000);assert.equal(f.receipts[0].elapsed_ms,15000);
 assert.ok(f.probes.length>0);assert.ok(f.probes.every(p=>p.at+p.timeoutMs<=15000));
 assert.ok(f.progress.every(p=>p.stage==='waiting_storefront_load'));
});

test('a remaining one-to-three-second tail sleeps without issuing a shortened RPC',async()=>{
 for(const tail of [1000,1500,2000,2999]){
  const f=fixture({onProgress:api=>{if(api.progress.length===1)api.advance(15000-tail);}});
  const result=await f.waiter.wait(current(1));assert.equal(result.outcome,'budget_elapsed');assert.equal(f.clock,15000);assert.equal(f.probes.length,0);assert.equal(f.receipts[0].elapsed_ms,15000);
  assert(f.sleeps.length>0);assert(f.sleeps.every(ms=>ms<=250));
 }
 const full=fixture({onProgress:api=>{if(api.progress.length===1)api.advance(12000);},onProbe:api=>api.advance(3000)});
 await full.waiter.wait(current(1));assert.equal(full.probes.length,1);assert.deepEqual(full.probes[0],{at:12000,timeoutMs:3000});assert.equal(full.clock,15000);
});

test('cancellation in a remaining one-to-three-second tail stops without any RPC or deadline reset',async()=>{
 for(const tail of [1000,2000,2999]){
  const f=fixture({onProgress:api=>{if(api.progress.length===1)api.advance(15000-tail);},onSleep:api=>api.cancel()});
  const result=await f.waiter.wait(current(1));assert.equal(result.outcome,'cancelled');assert.equal(result.cancelled,true);assert.equal(f.probes.length,0);assert.equal(f.clock,15000-tail+250);assert.equal(f.receipts[0].elapsed_ms,f.clock);
 }
});

test('a full-budget final probe that observes new cards at the deadline requests a formal read instead of timing out',async()=>{
 const f=fixture({onProbe:api=>{if(api.clock>=27000)api.advance(3000);},hint:ms=>({...validHint(),cards:ms>=30000?12:10})});
 const first=await f.waiter.wait(current(1));assert.equal(first.exhausted,false);
 const second=await f.waiter.wait(current(2));assert.equal(second.outcome,'formal_read_required');assert.equal(second.exhausted,false);
 assert.equal(f.clock,30000);assert.equal('complete' in second,false);
});

test('cancellation on the exhausted deadline takes priority and issues no further probes',async()=>{
 const f=fixture({onSleep:api=>{if(api.clock>=30000)api.cancel();}});
 await f.waiter.wait(current(1));const second=await f.waiter.wait(current(2));
 assert.equal(second.cancelled,true);assert.equal(second.outcome,'cancelled');assert.equal(second.exhausted,false);
 assert.equal(f.clock,30000);assert.equal(f.receipts.at(-1).outcome,'cancelled');
});
test('cancellation during segmented sleep prevents all subsequent probes',async()=>{
 const f=fixture({onSleep:api=>{if(api.clock>=750)api.cancel();}});
 const result=await f.waiter.wait(current());
 assert.equal(result.cancelled,true);assert.equal(result.outcome,'cancelled');
 assert.equal(f.clock,750);assert.equal(f.probes.length,1);assert.equal(f.receipts[0].outcome,'cancelled');
});
test('cancellation during a bounded RPC is checked immediately after that RPC without racing a dangling operation',async()=>{
 const f=fixture({onProbe:api=>{api.advance(900);api.cancel();}});
 assert.equal((await f.waiter.wait(current())).cancelled,true);
 assert.equal(f.probes.length,1);assert.equal(f.sleeps.length,0);assert.equal(f.clock,900);
 assert.equal(f.receipts[0].outcome,'cancelled');assert.equal(f.maxActive,1);
});
test('RPC timeout is preserved, accounted and never followed by a retry',async()=>{
 const original=new ReviewError('SYNTHETIC timeout','needs_browser','connection_required');
 const f=fixture({onProbe:api=>{api.advance(3000);throw original;}});
 await assert.rejects(f.waiter.wait(current()),error=>error===original);
 assert.equal(f.probes.length,1);assert.equal(f.sleeps.length,0);assert.equal(f.receipts[0].outcome,'probe_failed');
 assert.equal(f.waiter.status().total_wait_ms,3000);
});
test('identity, origin, login, challenge, shop, sort and malformed-count changes stop before a formal read',async()=>{
 const cases=[['other identity',{url:URL.replace('123','999')},'identity_mismatch'],
  ['other origin',{url:'https://example.invalid/mall_page.html?mall_id=123'},'source_changed'],
  ['login',{login:true},'login_required'],['challenge',{challenge:true},'access_restricted'],
  ['shop',{shopVerified:false},'frontier_scope_changed'],['shop text',{text:'OTHER SYNTHETIC SHOP'},'entry_unavailable'],
  ['list',{listPresent:false},'frontier_scope_changed'],['sort',{latestSelected:false},'frontier_scope_changed'],
  ['fractional cards',{cards:10.5},'frontier_scope_changed'],['negative pending',{pending:-1},'frontier_scope_changed']];
 for(const [name,changed,reason]of cases){
  const f=fixture({hint:()=>({...validHint(),...changed,cards:changed.cards??12})});
  await assert.rejects(f.waiter.wait(current()),error=>error.reason===reason,name);
  assert.equal(f.probes.length,1);assert.equal(f.receipts[0].outcome,'probe_failed');
 }
});
test('a known visible end marker is merely an early-wake hint and an unknown marker does not wake or complete',async()=>{
 const state=current(),original=structuredClone(state),known=fixture({hint:()=>({...validHint(),endVisible:true})});
 const outcome=await known.waiter.wait(state);assert.equal(outcome.outcome,'formal_read_required');
 assert.deepEqual(state,original);assert.equal('complete' in outcome,false);assert.equal('endBoundaryObserved' in outcome,false);
 const unknown=fixture({hint:()=>({...validHint(),unknownEndText:'已经到底了',loadingVisible:false})});
 assert.equal((await unknown.waiter.wait(current())).outcome,'budget_elapsed');assert.equal(unknown.clock,15000);
});
test('terminal or normal-progress inputs neither probe nor mutate capture evidence',async()=>{
 const f=fixture();for(const state of [{phase:'complete',progress:{cards:10,pending:0,noProgressReads:2}},current(0)]){
  const original=structuredClone(state);assert.equal((await f.waiter.wait(state)).waited,false);assert.deepEqual(state,original);
 }
 assert.equal(f.probes.length,0);assert.equal(f.receipts.length,0);assert.equal(f.clock,0);
});

class Element{
 constructor({text='',top=0,width=200,height=30,hidden=false,attrs={},className='',display='block',visibility='visible',opacity='1'}={}){
  this.ownText=text;this.rect={top,bottom:top+height,left:100,right:100+width,width,height};this.hidden=hidden;
  this.attrs=attrs;this.className=className;this.style={display,visibility,opacity};this.children=[];this.parentElement=null;
 }
 get textContent(){return this.ownText+this.children.map(e=>e.textContent).join('');}
 getBoundingClientRect(){this.geometryReads=(this.geometryReads||0)+1;return this.rect;}
 getAttribute(key){return this.attrs[key]??null;}
 append(...elements){for(const e of elements){this.children.push(e);e.parentElement=this;}return this;}
 contains(other){return other===this||this.children.some(e=>e.contains(other));}
 querySelector(selector){return this.selectors?.[selector]??null;}
 querySelectorAll(selector){return selector==='.goodsItem_R1ok0MpS'?this.cards||[]:[];}
}
const domCard=({top=0,pending=false,...options}={})=>{
 const node=new Element({top,height:150,...options}),title=new Element({text:pending?'加载中':'SYNTHETIC ITEM'});
 const image=new Element({attrs:{src:pending?'data:image/png;base64,SYNTHETIC':'https://example.invalid/SYNTHETIC.png'}});
 node.selectors={'.goodsName_dT8mZSNd':title,'.goodsImage_fU27dxbk img':image};return node;
};
function domHint({cards=[],markers=[],tabSelected=true,body=SHOP,listTop=-900,onNodes=null}={}){
 const old={document:globalThis.document,location:globalThis.location,innerHeight:globalThis.innerHeight,getComputedStyle:globalThis.getComputedStyle};
 const list=new Element({top:listTop,height:5000});list.cards=cards;list.append(...cards);
 const tab=new Element({text:'上新'}),parent=new Element({className:tabSelected?'current_x':''}).append(tab);
 if(onNodes)onNodes({list,tab,parent});
 try{
  globalThis.innerHeight=600;globalThis.location={href:URL};globalThis.getComputedStyle=e=>{e.styleReads=(e.styleReads||0)+1;return e.style;};
  globalThis.document={scrollingElement:{scrollTop:1000},body:{innerText:body},querySelector:()=>list,
   querySelectorAll:selector=>selector==='div,p,span'?markers:[parent,tab]};
  return readFrontierHint({shopName:SHOP});
 }finally{for(const [key,value]of Object.entries(old))if(value===undefined)delete globalThis[key];else globalThis[key]=value;}
}
test('public DOM hint counts ready and pending cards but excludes hidden and recommendation cards',()=>{
 const recommendation=new Element({text:'其他店铺的精选推荐',top:300});
 const result=domHint({cards:[domCard({top:0}),domCard({top:180,pending:true}),domCard({top:200,display:'none'}),domCard({top:400})],markers:[recommendation]});
 assert.equal(result.cards,1);assert.equal(result.pending,1);assert.equal(result.latestSelected,true);assert.equal(result.endVisible,false);
 assert.equal('rows' in result,false);assert.equal('images' in result,false);
});
test('only a visible known shop end before recommendations can wake the formal reader',()=>{
 const visible=new Element({text:'本店暂无更多商品',top:200}),after=new Element({text:'其他店铺的精选推荐',top:300});
 assert.equal(domHint({markers:[visible,after]}).endVisible,true);
 for(const end of [new Element({text:'本店暂无更多商品',top:650}),new Element({text:'本店暂无更多商品',top:200,display:'none'}),
  new Element({text:'本店暂无更多商品',top:-950}),new Element({text:'本店暂无更多商品',top:400}),
  new Element({text:'已经到底了',top:200})]){
  assert.equal(domHint({markers:[end,after]}).endVisible,false);
 }
});
test('hidden ancestors do not become loading or end signals and exact public loading text stays a hint',()=>{
 const end=new Element({text:'本店暂无更多商品',top:200}),loading=new Element({text:'正在加载中...',top:300});
 new Element({opacity:'0'}).append(end);new Element({attrs:{'aria-hidden':'true'}}).append(loading);
 const hidden=domHint({markers:[end,loading]});assert.equal(hidden.endVisible,false);assert.equal(hidden.loadingVisible,false);
 const visible=domHint({markers:[new Element({text:'正在加载中...',top:300})]});
 assert.equal(visible.loadingVisible,true);assert.equal(visible.endVisible,false);
 assert.equal(domHint({tabSelected:false}).latestSelected,false);
});

test('a 2000-card synchronous hint reuses shared ancestor style and geometry once while the next read is fresh',()=>{
 const cards=Array.from({length:2000},(_,i)=>domCard({top:i*160-300000})),loading=new Element({text:'正在加载中...',top:300}),normalLeaf=new Element({text:'SYNTHETIC unrelated leaf',top:250});let nodes;
 const result=domHint({cards,markers:[loading,loading,normalLeaf],onNodes:value=>{nodes=value;nodes.list.append(loading,normalLeaf);}});
 assert.equal(result.cards,2000);assert.equal(result.loadingVisible,true);assert.equal(nodes.list.styleReads,1);assert.equal(nodes.list.geometryReads,1);assert.equal(loading.styleReads,1);assert.equal(loading.geometryReads,1);
 assert(cards.every(card=>card.styleReads===1&&card.geometryReads===1));assert.equal(normalLeaf.styleReads,undefined);assert.equal(normalLeaf.geometryReads,undefined);
 loading.style.opacity='0';const next=domHint({cards,markers:[loading],onNodes:({list})=>list.append(loading)});assert.equal(next.loadingVisible,false);assert.equal(loading.styleReads,2);assert.equal(loading.geometryReads,2);assert(cards.every(card=>card.styleReads===2&&card.geometryReads===2));
});

test('cached shared hidden ancestry excludes every child without changing card/end/loading scope',()=>{
 const cards=Array.from({length:2000},(_,i)=>domCard({top:i*160})),end=new Element({text:'本店暂无更多商品',top:200}),loading=new Element({text:'正在加载中...',top:300});let list;
 const result=domHint({cards,markers:[end,loading],onNodes:({list:node})=>{list=node;list.style.display='none';list.append(end,loading);}});
 assert.equal(result.cards,0);assert.equal(result.pending,0);assert.equal(result.endVisible,false);assert.equal(result.loadingVisible,false);assert.equal(list.styleReads,1);assert(cards.every(card=>card.styleReads===1));
});

after(async()=>{
 if(!process.env.PDD_FRONTIER_TEST_REPORT)return;
 const source=await fs.readFile(new globalThis.URL('../scripts/collection_frontier_wait.mjs',import.meta.url));
 const report={status:results.every(r=>r.status==='passed')?'passed':'failed',checked_at:new Date().toISOString(),test_count:results.length,
  simulated_only:true,real_browser_run:false,production_writes:false,source_sha256:crypto.createHash('sha256').update(source).digest('hex'),results};
 await fs.writeFile(process.env.PDD_FRONTIER_TEST_REPORT,JSON.stringify(report,null,2));
});
