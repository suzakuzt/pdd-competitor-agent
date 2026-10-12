// Synthetic DOM/checkpoint tests only. Native IO is separately tested in Chrome.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {pathToFileURL,fileURLToPath} from 'node:url';
import {FRONTIER_V2,validLoadingRegion,v2RecoveryRequest,validV2RecoveryReceipt,readPublicLoadingRegion} from '../scripts/frontier_reentry_v2.mjs';
import {createRenderedCapture,readRenderedDomV2} from '../scripts/rendered_capture_driver.mjs';
import {createCaptureSession,recoverCaptureSession} from '../scripts/capture_session.mjs';
const POST_WAIT='formal_stationary_after_wait_v1',KIND='frontier_stationary_read_v1';
const SHOP='SYNTHETIC FRONTIER SHOP',URL='https://mobile.yangkeduo.com/mall_page.html?mall_id=123';
const region=(y=1000)=>({basis:'public_trailing_loading_region_v1',label:'正在加载中...',documentTop:1996,documentBottom:2148,left:0,right:800,width:800,height:152,viewportTop:1996-y,viewportBottom:2148-y});
const previous=()=>({scrollTop:1000,viewportHeight:1078,viewportWidth:2307,scrollHeight:2148,readCoverageBottom:1996,frontierLoadingRegion:region()});
const ack=(p,request)=>({policy:'inspected_dom_frontier_v1',fromScrollTop:p.scrollTop,observedFrom:p.scrollTop,targetScrollTop:1996,immediateTop:1070,maxAllowedScrollTop:1996,viewportHeight:p.viewportHeight,scrollHeight:p.scrollHeight,
 frontierRecovery:{policy:FRONTIER_V2,upPixels:request.upPixels,upTargetScrollTop:1000-request.upPixels,upObservedScrollTop:1000-request.upPixels,returnTargetScrollTop:1996,returnObservedScrollTop:1070,
  loadingBefore:region(),loadingOutside:region(1000-request.upPixels),loadingReturned:region(1070),settleFrames:2,settleMs:32}});
test('measured 82px overlap requires 86px and records complete exit, not a guessed larger distance',()=>{
 const p=previous(),request=v2RecoveryRequest(p,SHOP);assert.equal(request.upPixels,86);assert(86>80);assert.equal(ack(p,request).frontierRecovery.loadingOutside.viewportTop,1082);
 assert.equal(validV2RecoveryReceipt(ack(p,request),{from:1000,requestedPixels:996},p,request),true);
});
test('a fully outside region is not mislabeled as exit/reentry; normal inspected scrolling remains available',()=>{
 const p=previous();p.frontierLoadingRegion={...region(),documentTop:2080,documentBottom:2148,height:68,viewportTop:1080,viewportBottom:1148};
 assert.equal(validLoadingRegion(p.frontierLoadingRegion,p),true);assert.equal(v2RecoveryRequest(p,SHOP),null);
});
test('unknown or unbounded loading geometry never authorizes recovery',()=>{
 assert.equal(v2RecoveryRequest(null,SHOP),null);assert.equal(validLoadingRegion(region(),null),false);
 for(const change of [null,{...region(),documentTop:100}, {...region(),height:1079},{...region(),left:-3},{...region(),width:true},{...region(),extra:1},{...region(),label:'已经到底了'}]){
  const p=previous();p.frontierLoadingRegion=change;assert.equal(v2RecoveryRequest(p,SHOP),null);
 }
 const p=previous();p.frontierLoadingRegion={...region(),documentTop:1000,documentBottom:2148,height:1148,viewportTop:0,viewportBottom:1148};assert.equal(v2RecoveryRequest(p,SHOP),null);
 for(const key of ['viewportWidth','viewportHeight','scrollTop','scrollHeight','readCoverageBottom']){const p=previous();p[key]=String(p[key]);assert.equal(v2RecoveryRequest(p,SHOP),null);}
 const p2=previous();p2.frontierLoadingRegion.label={toString:()=>region().label};assert.equal(v2RecoveryRequest(p2,SHOP),null);
});
test('missing exit, moved region, unbounded settle, too few native frames and fabricated return reject receipts',()=>{
 const p=previous(),request=v2RecoveryRequest(p,SHOP);
 for(const mutate of [r=>{r.loadingOutside=region();},r=>{r.loadingOutside.documentTop++;r.loadingOutside.viewportTop+=4;},r=>{r.loadingReturned=region(0);},r=>{r.settleFrames=1;r.settleMs=32;},r=>{r.settleMs=3001;},r=>{r.settleFrames=true;},r=>{r.extra=true;},r=>{r.upPixels=80;},r=>{r.loadingBefore.label='加载中...';}]){
  const receipt=ack(p,request);mutate(receipt.frontierRecovery);assert.equal(validV2RecoveryReceipt(receipt,{from:1000,requestedPixels:996},p,request),false);
 }
});

class Element{
 constructor(text,top,height=20){this.textContent=text;this.innerText=text;this.top=top;this.height=height;this.children=[];this.parentElement=null;this.scrollHeight=height;this.clientHeight=height;}
 getBoundingClientRect(){const y=document.scrollingElement.scrollTop;return {top:this.top-y,bottom:this.top+this.height-y,left:0,right:800,width:800,height:this.height};}
 getAttribute(){return null;}
 querySelector(){return this.interactive?{}:null;}
 contains(other){return this===other||this.children.some(child=>child.contains(other));}
 compareDocumentPosition(other){return this===other?0:4;}
 append(child){this.children.push(child);child.parentElement=this;return this;}
}
function readFixture({ambiguous=false,nested=false,nestedSelf=false,hidden=false,interactive=false}={}){
 const prior={document:globalThis.document,innerHeight:globalThis.innerHeight,innerWidth:globalThis.innerWidth,getComputedStyle:globalThis.getComputedStyle};
 const body=new Element(SHOP,0,2148),list=new Element('',0,1996),row=new Element('正在加载中...',1996,152),leaf=new Element('正在加载中...',2030,20);row.append(leaf);body.append(list);body.append(row);
 row.hidden=hidden;row.interactive=interactive;if(nestedSelf){row.scrollHeight=800;row.overflowY='auto';}if(nested){body.children.pop();const port=new Element('',1900,200);port.scrollHeight=800;port.overflowY='auto';port.append(row);body.append(port);}
 try{globalThis.innerHeight=1078;globalThis.innerWidth=2307;globalThis.document={body,documentElement:body,scrollingElement:{scrollTop:1000,scrollHeight:2148},querySelectorAll:s=>s==='.waterfall-list-container_egohG8wQ'?[list]:ambiguous?[leaf,new Element('加载中',2100)]:[leaf]};
  globalThis.getComputedStyle=e=>({display:e.hidden?'none':'block',visibility:'visible',opacity:'1',overflowY:e.overflowY||'visible'});
  return readPublicLoadingRegion({shopName:SHOP,readCoverageBottom:1996});
 }finally{for(const [key,value]of Object.entries(prior))if(value===undefined)delete globalThis[key];else globalThis[key]=value;}
}
test('public reader includes spinner region but rejects ambiguity, hidden ancestors and nested scroll ports',()=>{
 assert.deepEqual(readFixture(),region());for(const options of [{ambiguous:true},{nested:true},{nestedSelf:true},{hidden:true}])assert.equal(readFixture(options),null);
 const leaf=readFixture({interactive:true});assert.equal(leaf.documentTop,2030);assert.equal(leaf.height,20);
});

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
  if(c.frontierRecovery){const q=c.frontierRecovery,up=c.fromScrollTop-q.upPixels,translate=y=>({...q.region,viewportTop:q.region.documentTop-y,viewportBottom:q.region.documentBottom-y});receipt.frontierRecovery={policy:FRONTIER_V2,upPixels:q.upPixels,upTargetScrollTop:up,upObservedScrollTop:up,returnTargetScrollTop:c.targetScrollTop,returnObservedScrollTop:next.scrollTop,loadingBefore:translate(c.fromScrollTop),loadingOutside:translate(up),loadingReturned:translate(next.scrollTop),settleFrames:2,settleMs:32};}
  return receipt;
 }};return {tab,scrolls};
}
async function withCapture(pages,run,extra={}){
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-frontier-v2-'));const {tab,scrolls}=syntheticTab(pages);
 try{const capture=await createRenderedCapture(tab,dir,{sourceUrl:URL,shopName:SHOP,checkpointReference:'.',maxScrollViewports:100,scrollCoveragePolicy:'inspected_dom_frontier_v1',frontierRecoveryPolicy:FRONTIER_V2,...extra});await run({capture,scrolls,dir});}
 finally{assert.equal(path.dirname(dir),path.resolve(os.tmpdir()));assert(path.basename(dir).startsWith('pdd-frontier-v2-'));await fs.rm(dir,{recursive:true});}
}
test('2000 ready cards are not a terminal limit; measured one-off recovery accepts 2001 and visible end only',async()=>{
 const bottom=card(1999,0).position.bottom,y=bottom+152-1078;
 await withCapture([page(2000,1,0,{loading:false}),page(2000,2,y),page(2001,3,y,{end:true,loading:false})],async({capture,scrolls,dir})=>{
  await capture.capture();await capture.step();assert.equal(capture.status().noProgressReads,1);await capture.step();assert.equal(capture.status().cards,2001);assert.equal(capture.status().ended,true);assert.equal(scrolls.filter(c=>c.frontierRecovery).length,1);
  const snapshot=await capture.snapshot();const file=path.join(dir,'snapshot.json');await fs.writeFile(file,JSON.stringify(snapshot));
  const project=path.resolve('.'),python=path.join(project,'runtime/python/python.exe'),code="import sys,json;from pdd_monitor.capture_integrity import verify_capture;r=verify_capture(sys.argv[1]);print(json.dumps(r));sys.exit(not r['valid'])";
  const {stdout}=await promisify(execFile)(python,['-B','-X','utf8','-c',code,file],{cwd:project,timeout:15000});const verified=JSON.parse(stdout);assert.equal(verified.valid,true);assert.equal(verified.card_count,2001);
 });
});

function waitingPages({progress=true,end=false}={}){
 const y=card(119,0).position.bottom+152-1078,next=progress?140:120;
 return [page(120,1,0,{loading:false}),page(120,2,y),page(next,3,y,{loading:!end,end}),page(next,4,card(next-1,0).position.bottom+152-1078,{end:true,loading:false})];
}
const sessionOptions=()=>({sourceUrl:URL,shopName:SHOP,attemptId:'attempt_synthetic_stationary',checkpointReference:'.',maxScrollViewports:100,scrollCoveragePolicy:'inspected_dom_frontier_v1',frontierRecoveryPolicy:FRONTIER_V2,postWaitReadPolicy:POST_WAIT,limits:{maxCards:10000}});
async function candidatePython(snapshot){
 const project=path.resolve('.'),python=path.join(project,'runtime/python/python.exe');
 const code="import sys,json;from pdd_monitor.capture_integrity import verify_capture;r=verify_capture(sys.argv[1]);print(json.dumps(r));sys.exit(not r['valid'])";
 const result=await promisify(execFile)(python,['-B','-X','utf8','-c',code,snapshot],{cwd:project,timeout:15000});return JSON.parse(result.stdout);
}
test('120 to 140 public slots after waiting use a native zero ACK and fresh formal batch without old loader recovery',async()=>{
 const pages=waitingPages();await withCapture(pages,async({capture,scrolls,dir})=>{
  await capture.capture();await capture.step();assert.equal(capture.status().noProgressReads,1);const previous=JSON.parse(await fs.readFile(path.join(dir,'batch_0002.json'),'utf8'));assert(v2RecoveryRequest(previous,SHOP));
  await capture.step({stationaryRead:true});assert.equal(capture.status().cards,140);assert.equal(capture.status().noProgressReads,0);assert.equal(capture.status().ended,false);const command=scrolls[1];assert.equal(command.targetScrollTop,previous.scrollTop);assert.equal(command.fromScrollTop,previous.scrollTop);assert.equal('frontierRecovery' in command,false);
  const fresh=JSON.parse(await fs.readFile(path.join(dir,'batch_0003.json'),'utf8'));assert.equal(fresh.postWaitReadPolicy,POST_WAIT);assert.equal(fresh.scrollEvidence.kind,KIND);assert.equal(fresh.scrollEvidence.requestedPixels,0);assert.equal(fresh.frontierLoadingRegion.documentTop,card(139,0).position.bottom);assert.equal('frontierRecoveryRequest' in fresh.scrollEvidence,false);
  await capture.step();assert.equal(capture.status().ended,true);assert.equal(scrolls.filter(c=>c.frontierRecovery).length,0);const snapshot=await capture.snapshot();assert.equal(snapshot.collectionEvidence.postWaitReadPolicy,POST_WAIT);const file=path.join(dir,'snapshot.json');await fs.writeFile(file,JSON.stringify(snapshot));const verified=await candidatePython(file);assert.equal(verified.valid,true);assert.equal(verified.card_count,140);
 },{postWaitReadPolicy:POST_WAIT});
});
test('a false wake hint with no formally accepted progress does not reset noProgress or invent completion',async()=>{
 const pages=waitingPages({progress:false});pages[3]=page(120,4,pages[2].scrollTop);
 await withCapture(pages,async({capture,scrolls})=>{
  await capture.capture();await capture.step();await capture.step({stationaryRead:true});assert.equal(capture.status().noProgressReads,2);assert.equal(capture.status().ended,false);assert.equal(capture.status().cards,120);await capture.step({stationaryRead:true});assert.equal(capture.status().stop,'three_frontier_reads_without_ready_progress');assert.equal((await capture.snapshot()).status,'partial');assert.equal(scrolls.filter(c=>c.frontierRecovery).length,0);
 },{postWaitReadPolicy:POST_WAIT});
});
test('new stationary mode and policy require exact options, a declared v2 policy and a verified waiting frontier before any action',async()=>{
 await withCapture(waitingPages(),async({capture,scrolls})=>{await capture.capture();await assert.rejects(capture.step({stationaryRead:true}));assert.equal(scrolls.length,0);await capture.step();const count=scrolls.length;await assert.rejects(capture.step({stationaryRead:true}));assert.equal(scrolls.length,count);});
 await withCapture(waitingPages(),async({capture,scrolls})=>{await capture.capture();await capture.step();const count=scrolls.length;for(const value of [null,true,1,'true',[],{stationaryRead:'true'},{stationaryRead:true,extra:true}])await assert.rejects(capture.step(value));await assert.rejects(capture.step({},{}));assert.equal(scrolls.length,count);},{postWaitReadPolicy:POST_WAIT});
 for(const extra of [{postWaitReadPolicy:'unknown'},{postWaitReadPolicy:POST_WAIT,frontierRecoveryPolicy:'bounded_frontier_reentry_v1'},{postWaitReadPolicy:POST_WAIT,frontierRecoveryPolicy:null},{postWaitReadPolicy:POST_WAIT,scrollCoveragePolicy:null}])await assert.rejects(withCapture([],()=>assert.fail('invalid policy accepted'),extra));
});
test('zero ACK starting, immediate and formal-read positions each remain within two pixels of the previous batch',async()=>{
 for(const which of ['observedFrom','immediateTop','final']){
  await withCapture(waitingPages(),async({dir})=>{
   const pages=waitingPages(),{tab,scrolls}=syntheticTab(pages),normalScroll=tab.scroll;tab.scroll=async(...args)=>{const receipt=await normalScroll(...args);if(scrolls.length===2&&which!=='final')receipt[which]+=3;return receipt;};if(which==='final')pages[2]=page(140,3,pages[1].scrollTop+3);
   const capture=await createRenderedCapture(tab,path.join(dir,'positions'),sessionOptions());await capture.capture();await capture.step();await capture.step({stationaryRead:true});assert.equal(capture.status().stop,'invalid_post_wait_stationary_read');assert.equal(capture.status().cards,120);
  },{postWaitReadPolicy:POST_WAIT});
 }
});
test('session stationary mode shares the normal ownership/CAS and strict call guards without modifying state on invalid options',async()=>{
 await withCapture(waitingPages(),async({dir})=>{
  const {tab,scrolls}=syntheticTab(waitingPages()),directory=path.join(dir,'scope'),session=await createCaptureSession(tab,directory,sessionOptions());await session.capture();await session.step();const file=path.join(directory,'session.json'),before=await fs.readFile(file),count=scrolls.length;
  for(const value of [null,true,[],{stationaryRead:1},{stationaryRead:true,extra:true}])await assert.rejects(session.step(value),e=>e.code==='INVALID_STEP_OPTIONS');await assert.rejects(Promise.resolve().then(()=>session.step({},{})),e=>e.code==='INVALID_STEP_OPTIONS');assert.deepEqual(await fs.readFile(file),before);assert.equal(scrolls.length,count);
  const state=JSON.parse(before);state.revision++;await fs.writeFile(file,JSON.stringify(state));await assert.rejects(session.step({stationaryRead:true}),e=>e.code==='SESSION_CHANGED');assert.equal(scrolls.length,count);
 },{postWaitReadPolicy:POST_WAIT});
});
test('dead real child stationary session replay keeps original batches and proves only a partial prefix independently',async()=>{
 const pages=waitingPages().slice(0,3);await withCapture(pages,async({dir})=>{
  const directory=path.join(dir,'dead-stationary'),input=path.join(dir,'child-stationary.json');await fs.writeFile(input,JSON.stringify({directory,pages,options:sessionOptions()}));
  const candidateDir=path.join(path.resolve('.'),'scripts'),moduleUrl=file=>JSON.stringify(pathToFileURL(path.join(candidateDir,file)).href);
  const script=`import fs from 'node:fs/promises';import assert from 'node:assert/strict';import {createCaptureSession} from ${moduleUrl('capture_session.mjs')};import {readRenderedDomV2} from ${moduleUrl('rendered_capture_driver.mjs')};import {FRONTIER_V2} from ${moduleUrl('frontier_reentry_v2.mjs')};const syntheticTab=${syntheticTab.toString()};const f=JSON.parse(await fs.readFile(process.argv[1],'utf8'));const {tab}=syntheticTab(f.pages);const session=await createCaptureSession(tab,f.directory,f.options);await session.capture();await session.step();await session.step({stationaryRead:true});process.exit(0);`;
  await promisify(execFile)(process.execPath,['--input-type=module','-e',script,input],{cwd:path.resolve('.'),timeout:30000});const state=JSON.parse(await fs.readFile(path.join(directory,'session.json'),'utf8')),file=path.join(directory,'batches/batch_0003.json'),before=await fs.readFile(file);
  const recovered=await recoverCaptureSession(directory,{interruptionConfirmed:true,expectedSessionId:state.sessionId});assert.equal(recovered.phase,'partial');assert.equal(recovered.snapshot.cardCount,140);assert.equal(recovered.progress.verifiedBatches,3);assert.deepEqual(await fs.readFile(file),before);const verified=await candidatePython(path.join(directory,recovered.snapshot.file));assert.equal(verified.valid,true);assert.equal(verified.verified_status,'partial');assert.equal(verified.card_count,140);
 },{postWaitReadPolicy:POST_WAIT});
});
test('no confirmed loading region performs no recovery and preserves three-read partial stop',async()=>{
 const bottom=card(0,0).position.bottom,y=0;
 await withCapture([1,2,3,4].map(t=>page(1,t,y,{loading:false})),async({capture,scrolls})=>{
  await capture.capture();for(let i=0;i<3;i++)await capture.step();assert.equal(capture.status().stop,'three_frontier_reads_without_ready_progress');assert.equal(scrolls.filter(c=>c.frontierRecovery).length,0);assert.equal((await capture.snapshot()).status,'partial');
 });
});

test('v2 session seals persisted geometry and native receipts, independently verified only after append plus end',async()=>{
 const bottom=card(1999,0).position.bottom,y=bottom+152-1078;
 const pages=[page(2000,1,0,{loading:false}),page(2000,2,y),page(2001,3,y,{end:true,loading:false})];
 await withCapture(pages,async({dir})=>{
  const {tab,scrolls}=syntheticTab(pages),directory=path.join(dir,'session');
  const session=await createCaptureSession(tab,directory,{sourceUrl:URL,shopName:SHOP,attemptId:'attempt_synthetic_v2',checkpointReference:'.',maxScrollViewports:100,scrollCoveragePolicy:'inspected_dom_frontier_v1',frontierRecoveryPolicy:FRONTIER_V2,limits:{maxCards:10000}});
  await session.capture();await session.step();const done=await session.step();
  assert.equal(done.phase,'complete',JSON.stringify(done));assert.equal(done.importReady,true);assert.equal(done.snapshot.cardCount,2001);assert.equal(scrolls.filter(c=>c.frontierRecovery).length,1);
  const state=JSON.parse(await fs.readFile(path.join(directory,'session.json'),'utf8'));
  assert.equal(state.options.frontierRecoveryPolicy,FRONTIER_V2);assert.equal(state.batchManifest.length,3);
  const project=path.resolve('.'),python=path.join(project,'runtime/python/python.exe'),code="import sys,json;from pdd_monitor.capture_integrity import verify_capture;r=verify_capture(sys.argv[1]);print(json.dumps(r));sys.exit(not r['valid'])";
  const {stdout}=await promisify(execFile)(python,['-B','-X','utf8','-c',code,path.join(directory,done.snapshot.file)],{cwd:project,timeout:15000});assert.equal(JSON.parse(stdout).card_count,2001);
 });
});

test('dead real child owner v2 replay preserves immutable native receipts and seals only a partial source offline',async()=>{
 const bottom=card(1999,0).position.bottom,y=bottom+152-1078;
 const pages=[page(2000,1,0,{loading:false}),page(2000,2,y),page(2001,3,y,{loading:false})];
 await withCapture(pages,async({dir})=>{
  const directory=path.join(dir,'dead-session'),input=path.join(dir,'child.json');
  const options={sourceUrl:URL,shopName:SHOP,attemptId:'attempt_synthetic_v2_dead',checkpointReference:'.',maxScrollViewports:100,scrollCoveragePolicy:'inspected_dom_frontier_v1',frontierRecoveryPolicy:FRONTIER_V2,limits:{maxCards:10000}};
  await fs.writeFile(input,JSON.stringify({directory,pages,options}));
  const project=path.resolve('.'),moduleUrl=file=>JSON.stringify(pathToFileURL(path.join(project,file)).href);
  const script=`import fs from 'node:fs/promises';import assert from 'node:assert/strict';import {createCaptureSession} from ${moduleUrl('scripts/capture_session.mjs')};import {readRenderedDomV2} from ${moduleUrl('scripts/rendered_capture_driver.mjs')};import {FRONTIER_V2} from ${moduleUrl('scripts/frontier_reentry_v2.mjs')};const syntheticTab=${syntheticTab.toString()};const f=JSON.parse(await fs.readFile(process.argv[1],'utf8'));const {tab}=syntheticTab(f.pages);const session=await createCaptureSession(tab,f.directory,f.options);await session.capture();await session.step();await session.step();process.exit(0);`;
  await promisify(execFile)(process.execPath,['--input-type=module','-e',script,input],{cwd:project,timeout:30000});
  const state=JSON.parse(await fs.readFile(path.join(directory,'session.json'),'utf8'));assert.equal(state.batchManifest.length,3,JSON.stringify(state));const file=path.join(directory,'batches/batch_0003.json'),original=await fs.readFile(file);
  assert.notEqual(state.owner.pid,process.pid);
  const recovered=await recoverCaptureSession(directory,{interruptionConfirmed:true,expectedSessionId:state.sessionId});
  assert.equal(recovered.phase,'partial');assert.equal(recovered.progress.verifiedBatches,3);assert.equal(recovered.snapshot.cardCount,2001);assert.deepEqual(await fs.readFile(file),original);
  const python=path.join(project,'runtime/python/python.exe'),code="import sys,json;from pdd_monitor.capture_integrity import verify_capture;r=verify_capture(sys.argv[1]);print(json.dumps(r));sys.exit(not r['valid'])";
  const {stdout}=await promisify(execFile)(python,['-B','-X','utf8','-c',code,path.join(directory,recovered.snapshot.file)],{cwd:project,timeout:15000});const verified=JSON.parse(stdout);assert.equal(verified.card_count,2001);assert.equal(verified.verified_status,'partial');
 });
});
