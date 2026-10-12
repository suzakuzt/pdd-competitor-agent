// Synthetic synchronous formal DOM, no live website, browser or database.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {pathToFileURL,fileURLToPath} from 'node:url';
import {FRONTIER_V2,FRONTIER_V3,v2RecoveryRequest,v3RecoveryRequest,validV2RecoveryReceipt,validV3RecoveryReceipt} from '../scripts/frontier_reentry_v2.mjs';
import {createRenderedCapture,readRenderedDomV2} from '../scripts/rendered_capture_driver.mjs';
import {createCaptureSession,recoverCaptureSession} from '../scripts/capture_session.mjs';
import {createFrontierWaiter,readFrontierHint,shouldRecoverLateFrontier} from '../scripts/collection_frontier_wait.mjs';
const POST_WAIT='formal_stationary_after_wait_v1',KIND='frontier_stationary_read_v1';
const SHOP='SYNTHETIC FRONTIER SHOP',URL='https://mobile.yangkeduo.com/mall_page.html?mall_id=123';
const region=(y=1000)=>({basis:'public_trailing_loading_region_v1',label:'正在加载中...',documentTop:1996,documentBottom:2148,left:0,right:800,width:800,height:152,viewportTop:1996-y,viewportBottom:2148-y});
function card(i,y){const top=100+i*12,bottom=top+10;return {slot:`0:${i}`,domColumn:0,domRow:i,title:`SYNTHETIC ${i}`,identityTitle:`SYNTHETIC ${i}`,imageUrl:`https://example.invalid/${i}.jpg`,rawImageUrl:`https://example.invalid/${i}.jpg`,goodsUrl:null,goodsId:null,priceRaw:'¥1',salesRaw:null,rawText:`SYNTHETIC ${i}`,ready:true,pendingReasons:[],inViewport:bottom-y>0&&top-y<1078,position:{top,left:0,bottom,viewportTop:top-y,viewportBottom:bottom-y}};}
function page(count,time,y,{end=false,loading=true,noProgress=null}={}){
 const cards=Array.from({length:count},(_,i)=>card(i,y)),bottom=cards.at(-1).position.bottom,scrollHeight=Math.max(bottom+152,1078);
 return {at:`2026-10-09T01:00:0${time}.000Z`,pageUrl:URL,shopVerified:true,listPresent:true,scrollTop:y,viewportHeight:1078,viewportWidth:2307,scrollHeight,columnLayoutVerified:true,columnSlotCounts:[count],loadedCardCount:count,
  slotManifest:cards.map(c=>({slot:c.slot,domColumn:0,domRow:c.domRow,state:'ready',position:{...c.position},pendingReasons:[]})),cards,readCoverageBottom:bottom,endBoundaryObserved:end,
  boundaries:end?[{rendered:true,visible:true,documentTop:y+1050,top:1050,bottom:1070}]:[],recommendations:[],frontierLoadingRegion:loading?{...region(y),documentTop:bottom,documentBottom:scrollHeight,viewportTop:bottom-y,viewportBottom:scrollHeight-y}:null};
}
function syntheticTab(pages){
 let index=0;const scrolls=[];
 const tab={id:'SYNTHETIC',playwright:{evaluate:async(fn)=>{assert.equal(fn,readRenderedDomV2);return structuredClone(pages[index++]);}},scroll:async(_point,_direction,_amount,c)=>{
  scrolls.push(c);const next=pages[index],receipt={...c,observedFrom:c.fromScrollTop,immediateTop:next.scrollTop,scrollHeight:next.scrollHeight};delete receipt.frontierRecovery;
  if(c.frontierRecovery){const q=c.frontierRecovery,up=c.fromScrollTop-q.upPixels,translate=y=>({...q.region,viewportTop:q.region.documentTop-y,viewportBottom:q.region.documentBottom-y});receipt.frontierRecovery={policy:q.policy,upPixels:q.upPixels,upTargetScrollTop:up,upObservedScrollTop:up,returnTargetScrollTop:c.targetScrollTop,returnObservedScrollTop:next.scrollTop,loadingBefore:translate(c.fromScrollTop),loadingOutside:translate(up),loadingReturned:translate(next.scrollTop),settleFrames:2,settleMs:32};}
  return receipt;
 }};return {tab,scrolls};
}
async function withCapture(pages,run,extra={}){
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-frontier-v3-'));const {tab,scrolls}=syntheticTab(pages);
 try{const capture=await createRenderedCapture(tab,dir,{sourceUrl:URL,shopName:SHOP,checkpointReference:'.',maxScrollViewports:100,scrollCoveragePolicy:'inspected_dom_frontier_v1',frontierRecoveryPolicy:FRONTIER_V3,postWaitReadPolicy:POST_WAIT,...extra});await run({capture,scrolls,dir});}
 finally{assert.equal(path.dirname(dir),path.resolve(os.tmpdir()));assert(path.basename(dir).startsWith('pdd-frontier-v3-'));await fs.rm(dir,{recursive:true});}
}

const live=(capture)=>({phase:'running',options:{frontierRecoveryPolicy:FRONTIER_V3},progress:capture.status()});
const validHint=(count=2000)=>({url:URL,text:SHOP,shopVerified:true,listPresent:true,latestSelected:true,login:false,challenge:false,cards:count,pending:0,endVisible:false,loadingVisible:true});
function waiterFixture({appendAt=Infinity,cancelAt=Infinity}={}){
 let clock=0,cancel=false,probes=0;const receipts=[];
 const browser={evaluate:async(fn,_arg,options)=>{assert.equal(fn,readFrontierHint);assert.equal(options.timeoutMs,3000);probes++;return validHint(clock>=appendAt?2001:2000);},scroll:()=>assert.fail('hint never scrolls')};
 const waiter=createFrontierWaiter(browser,{shopName:SHOP,sourceUrl:URL,now:()=>clock,cancelled:async()=>cancel,
  sleep:async ms=>{assert(ms>0&&ms<=250);clock+=ms;if(clock>=cancelAt)cancel=true;},record:async r=>receipts.push(r)});
 return {waiter,receipts,get clock(){return clock;},get probes(){return probes;}};
}
async function candidatePython(snapshot){
 const project=path.resolve('.'),python=path.join(project,'runtime/python/python.exe');
 const code="import sys,json;from pdd_monitor.capture_integrity import verify_capture;r=verify_capture(sys.argv[1]);print(json.dumps(r));sys.exit(not r['valid'])";
 const {stdout}=await promisify(execFile)(python,['-B','-X','utf8','-c',code,snapshot],{cwd:project,timeout:20000});return JSON.parse(stdout);
}

function latePages({end=true}={}){
 const bottom=card(1999,0).position.bottom,y=bottom+152-1078;
 return [page(2000,1,0,{loading:false}),page(2000,2,y,{loading:false}),page(2000,3,y),page(2000,4,y),page(2001,5,y,{loading:!end,end})];
}
const options=()=>({sourceUrl:URL,shopName:SHOP,attemptId:'attempt_synthetic_v3',checkpointReference:'.',maxScrollViewports:100,scrollCoveragePolicy:'inspected_dom_frontier_v1',frontierRecoveryPolicy:FRONTIER_V3,postWaitReadPolicy:POST_WAIT,limits:{maxCards:10000}});

test('late null→valid second unchanged read exposes one recovery; async append wakes only formal stationary validation',async()=>{
 await withCapture(latePages(),async({capture,scrolls,dir})=>{
  await capture.capture();await capture.step();let current=live(capture);
  assert.equal(current.progress.noProgressReads,1);assert.equal(current.progress.frontierRecovery.available,false);
  const waiter=waiterFixture({appendAt:17000});assert.equal((await waiter.waiter.wait(current)).exhausted,false);assert.equal(waiter.clock,15000);
  await capture.step();current=live(capture);assert.equal(current.progress.noProgressReads,2);assert.equal(shouldRecoverLateFrontier(current),true);
  await capture.step();current=live(capture);assert.equal(current.progress.noProgressReads,3);assert.equal(current.progress.stop,null);
  assert.equal(current.progress.frontierRecovery.used,true);assert.equal(current.progress.frontierRecovery.available,false);assert.equal(shouldRecoverLateFrontier(current),false);
  const waiting=await waiter.waiter.wait(current);assert.equal(waiting.outcome,'formal_read_required');assert.equal(waiter.clock,17000);assert.equal(current.progress.cards,2000);assert.equal(capture.status().ended,false);
  await capture.step({stationaryRead:true});assert.equal(capture.status().cards,2001);assert.equal(capture.status().ended,true);assert.equal(scrolls.filter(s=>s.frontierRecovery).length,1);
  const saved=JSON.parse(await fs.readFile(path.join(dir,'batch_0005.json'),'utf8'));assert.equal(saved.scrollEvidence.kind,KIND);assert.equal(saved.scrollEvidence.requestedPixels,0);assert.equal('frontierRecoveryRequest' in saved.scrollEvidence,false);
  const snapshot=await capture.snapshot(),file=path.join(dir,'snapshot.json');await fs.writeFile(file,JSON.stringify(snapshot));const gate=await candidatePython(file);assert.equal(gate.valid,true);assert.equal(gate.card_count,2001);assert.equal(gate.verified_status,'complete');
 });
});

test('permanent loading uses one late recovery and exactly original 30 second wait; durable partial retains 2000',async()=>{
 const parent=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-late-v3-session-'));
 try{const {tab,scrolls}=syntheticTab(latePages()),session=await createCaptureSession(tab,path.join(parent,'session'),options()),waiter=waiterFixture();
  await session.capture();let current=await session.step();assert.equal((await waiter.waiter.wait(current)).exhausted,false);
  current=await session.step();assert.equal(shouldRecoverLateFrontier(current),true);current=await session.step();assert.equal(current.progress.noProgressReads,3);
  const waited=await waiter.waiter.wait(current);assert.equal(waited.exhausted,true);assert.equal(waiter.clock,30000);
  current=await session.seal('storefront_load_timeout');assert.equal(current.phase,'partial');assert.equal(current.lastError.code,'storefront_load_timeout');assert.equal(current.snapshot.cardCount,2000);assert.equal(scrolls.filter(s=>s.frontierRecovery).length,1);
  const gate=await candidatePython(path.join(current.directory,current.snapshot.file));assert.equal(gate.valid,true);assert.equal(gate.verified_status,'partial');assert.equal(gate.card_count,2000);
 }finally{assert(path.basename(parent).startsWith('pdd-late-v3-session-'));await fs.rm(parent,{recursive:true});}
});

test('v3 four-read hard bound cannot be reset by false progress/end hints or repeat recovery',async()=>{
 const y=card(1999,0).position.bottom+152-1078;
 await withCapture([page(2000,1,0,{loading:false}),page(2000,2,y,{loading:false}),page(2000,3,y),page(2000,4,y),page(2000,5,y)],async({capture,scrolls})=>{
  await capture.capture();await capture.step();await capture.step();await capture.step();assert.equal(capture.status().noProgressReads,3);assert.equal(capture.status().stop,null);
  await capture.step({stationaryRead:true});assert.equal(capture.status().noProgressReads,4);assert.equal(capture.status().stop,'four_frontier_reads_without_ready_progress');assert.equal(capture.status().ended,false);assert.equal(scrolls.filter(s=>s.frontierRecovery).length,1);assert.equal((await capture.snapshot()).status,'partial');
 });
});

test('original v2 late geometry still refuses recovery and preserves three-read stop',async()=>{
 await withCapture(latePages(),async({capture,scrolls})=>{
  await capture.capture();await capture.step();await capture.step();assert.equal('frontierRecovery' in capture.status(),false);assert.equal(shouldRecoverLateFrontier({phase:'running',options:{frontierRecoveryPolicy:FRONTIER_V2},progress:{noProgressReads:2,frontierRecovery:{policy:FRONTIER_V3,available:true,used:false}}}),false);
  await capture.step();assert.equal(capture.status().stop,'three_frontier_reads_without_ready_progress');assert.equal(scrolls.filter(s=>s.frontierRecovery).length,0);
 },{frontierRecoveryPolicy:FRONTIER_V2});
});

test('new v3 requires explicit inspected declaration; old source cannot upgrade to v3 geometry/policy',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-late-v3-opt-'));const {tab}=syntheticTab(latePages());
 try{await assert.rejects(createRenderedCapture(tab,dir,{sourceUrl:URL,shopName:SHOP,checkpointReference:'.',frontierRecoveryPolicy:FRONTIER_V3}),/Unsupported/);}
 finally{await fs.rm(dir,{recursive:true});}
 const wrong=latePages();wrong[0].frontierRecoveryPolicy=FRONTIER_V3;
 await withCapture(wrong,async({capture})=>{await capture.capture();assert.equal(capture.status().stop,'frontier_recovery_policy_mismatch');},{frontierRecoveryPolicy:FRONTIER_V2});
});

test('late recovery helper requires exact accepted v3 availability and unchanged-read stage',()=>{
 const valid={phase:'running',options:{frontierRecoveryPolicy:FRONTIER_V3},progress:{noProgressReads:2,frontierRecovery:{policy:FRONTIER_V3,available:true,used:false}}};assert.equal(shouldRecoverLateFrontier(valid),true);
 for(const mutate of [x=>x.phase='partial',x=>x.options.frontierRecoveryPolicy=FRONTIER_V2,x=>x.progress.noProgressReads=1,x=>x.progress.noProgressReads=3,x=>x.progress.frontierRecovery.policy=FRONTIER_V2,x=>x.progress.frontierRecovery.available='true',x=>x.progress.frontierRecovery.used=true]){const next=structuredClone(valid);mutate(next);assert.equal(shouldRecoverLateFrontier(next),false);}
});

test('v3 third read waits remaining budget and cancellation; v2 third read never probes',async()=>{
 const v3={phase:'running',options:{frontierRecoveryPolicy:FRONTIER_V3},progress:{cards:2000,pending:0,noProgressReads:1}},f=waiterFixture({cancelAt:17000});
 await f.waiter.wait(v3);const result=await f.waiter.wait({...v3,progress:{...v3.progress,noProgressReads:3}});assert.equal(result.cancelled,true);assert.equal(f.clock,17000);assert.equal(f.waiter.status().frontier_wait_ms,17000);
 const old=waiterFixture();assert.equal((await old.waiter.wait({...v3,options:{frontierRecoveryPolicy:FRONTIER_V2},progress:{...v3.progress,noProgressReads:3}})).waited,false);assert.equal(old.probes,0);
});

test('third-read v3 no budget is immediate exhausted and same read does not create repeated probes',async()=>{
 const f=waiterFixture(),v3={phase:'running',options:{frontierRecoveryPolicy:FRONTIER_V3},progress:{cards:2000,pending:0,noProgressReads:1}};
 await f.waiter.wait(v3);await f.waiter.wait({...v3,progress:{...v3.progress,noProgressReads:2}});const count=f.probes;
 const result=await f.waiter.wait({...v3,progress:{...v3.progress,noProgressReads:3}});assert.equal(result.exhausted,true);assert.equal(result.waited,false);assert.equal(f.clock,30000);assert.equal(f.probes,count);
});

test('dead original child owner replays late v3 recovery and third-read stationary append as partial immutable prefix',async()=>{
 const candidate=path.join(path.resolve('.'),'scripts'),parent=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-late-v3-dead-'));
 try{const directory=path.join(parent,'session'),input=path.join(parent,'input.json'),moduleUrl=name=>JSON.stringify(pathToFileURL(path.join(candidate,name)).href);
  await fs.writeFile(input,JSON.stringify({directory,pages:latePages({end:false}),options:options()}));
  const script=`import fs from 'node:fs/promises';import assert from 'node:assert/strict';import {createCaptureSession} from ${moduleUrl('capture_session.mjs')};import {readRenderedDomV2} from ${moduleUrl('rendered_capture_driver.mjs')};const syntheticTab=${syntheticTab.toString()};const f=JSON.parse(await fs.readFile(process.argv[1],'utf8'));const {tab}=syntheticTab(f.pages);const session=await createCaptureSession(tab,f.directory,f.options);await session.capture();await session.step();await session.step();await session.step();await session.step({stationaryRead:true});process.exit(0);`;
  await promisify(execFile)(process.execPath,['--input-type=module','-e',script,input],{cwd:path.resolve('.'),timeout:30000});
  const state=JSON.parse(await fs.readFile(path.join(directory,'session.json'),'utf8')),file=path.join(directory,'batches/batch_0005.json'),before=await fs.readFile(file);
  assert.equal(state.progress.cards,2001);assert.equal(state.progress.ended,false);assert.equal(state.batchManifest.length,5);
  const recovered=await recoverCaptureSession(directory,{interruptionConfirmed:true,expectedSessionId:state.sessionId});assert.equal(recovered.phase,'partial');assert.equal(recovered.snapshot.cardCount,2001);assert.equal(recovered.progress.verifiedBatches,5);assert.deepEqual(await fs.readFile(file),before);
  const gate=await candidatePython(path.join(directory,recovered.snapshot.file));assert.equal(gate.valid,true);assert.equal(gate.verified_status,'partial');assert.equal(gate.card_count,2001);
 }finally{assert(path.basename(parent).startsWith('pdd-late-v3-dead-'));await fs.rm(parent,{recursive:true});}
});
