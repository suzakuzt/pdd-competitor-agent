// Synthetic temporary sessions only; no website, service or database operations.
import assert from 'node:assert/strict';
import fsDefault, * as fs from 'node:fs/promises';
import {syncBuiltinESMExports} from 'node:module';
import {test} from 'node:test';
import path from 'node:path';
import os from 'node:os';
import {spawnSync} from 'node:child_process';
import {pathToFileURL} from 'node:url';
import {createCaptureSession,recoverCaptureSession} from '../scripts/capture_session.mjs';

const SOURCE='https://mobile.yangkeduo.com/mall_page.html?mall_id=101';
const OPTIONS={sourceUrl:SOURCE,shopName:'SYNTHETIC SHOP',checkpointReference:'SYNTHETIC/batches',attemptId:'attempt_synthetic_incremental'};
const ROOT=path.resolve(import.meta.dirname,'..');
const originalRead=fsDefault.readFile,originalOpen=fsDefault.open;

function page(n,{end=false,y=0}={}){
 const cards=Array.from({length:n},(_,i)=>{
  const top=100+i*150,bottom=top+140;
  return {slot:`0:${i}`,domColumn:0,domRow:i,title:`SYNTHETIC ${i}`,identityTitle:`SYNTHETIC ${i}`,
   imageUrl:`https://example.invalid/synthetic/${i}.png`,goodsUrl:null,goodsId:null,salesRaw:null,
   priceRaw:'1',rawText:'SYNTHETIC',ready:true,pendingReasons:[],inViewport:bottom>y&&top<y+300,
   position:{top,left:100,bottom,viewportTop:top-y,viewportBottom:bottom-y}};
 });
 return {at:new Date(Date.UTC(2026,9,1,0,0,n)).toISOString(),pageUrl:SOURCE,
  shopVerified:true,listPresent:true,scrollTop:y,viewportHeight:300,viewportWidth:1000,scrollHeight:20000,
  columnLayoutVerified:true,columnSlotCounts:[cards.length],loadedCardCount:cards.length,
  slotManifest:cards.map(c=>({slot:c.slot,domColumn:0,domRow:c.domRow,state:'ready',position:{...c.position},pendingReasons:[]})),
  cards,readCoverageBottom:cards.at(-1).position.bottom,endBoundaryObserved:end,
  boundaries:end?[{rendered:true,visible:true,documentTop:y+280,top:280,bottom:295}]:[],recommendations:[]};
}

function tabFor(pages){
 let reads=0;
 return {id:'SYNTHETIC_INCREMENTAL_TAB',playwright:{evaluate:async()=>{
  const next=pages[reads++];assert.ok(next,'Synthetic page exhausted');return structuredClone(next);
 }},scroll:async()=>{},readCount:()=>reads};
}

async function temporary(fn){
 const parent=path.resolve(os.tmpdir()),root=await fs.mkdtemp(path.join(parent,'SYNTHETIC_INCREMENTAL_SESSION_'));
 try{return await fn(root);}
 finally{
  fsDefault.readFile=originalRead;fsDefault.open=originalOpen;syncBuiltinESMExports();
  if(path.dirname(root)===parent&&path.basename(root).startsWith('SYNTHETIC_INCREMENTAL_SESSION_'))await fs.rm(root,{recursive:true,force:true});
 }
}

function instrument(directory,{read=null,open=null}={}){
 const counters=new Map(),writeFlags=[];
 const batchRoot=path.join(directory,'batches')+path.sep;
 fsDefault.readFile=async(file,...args)=>{
  const result=await originalRead(file,...args),name=String(file);
  if(name.startsWith(batchRoot)&&/^batch_\d+\.json$/.test(path.basename(name))){
   const old=counters.get(path.basename(name))||{reads:0,bytes:0};old.reads++;old.bytes+=Buffer.byteLength(result);counters.set(path.basename(name),old);
   if(read)return await read(file,result,args);
  }
  return result;
 };
 fsDefault.open=async(file,flags,...args)=>{
  writeFlags.push({file:String(file),flags});
  const handle=await originalOpen(file,flags,...args);return open?await open(file,flags,handle):handle;
 };
 syncBuiltinESMExports();return {counters,writeFlags};
}

const batchPath=(directory,n=1)=>path.join(directory,'batches',`batch_${String(n).padStart(4,'0')}.json`);
async function alterSameSize(file){
 const bytes=await originalRead(file),changed=Buffer.from(bytes);
 const offset=changed.indexOf(Buffer.from('SYNTHETIC'));assert.notEqual(offset,-1);changed[offset]=88;
 await fs.writeFile(file,changed);assert.equal(changed.length,bytes.length);return changed;
}

await test('100 owned refreshes read each new batch once; final seal hashes the whole history twice',async()=>temporary(async root=>{
 const directory=path.join(root,'session'),tab=tabFor(Array.from({length:100},(_,i)=>page(i+1)));
 const session=await createCaptureSession(tab,directory,{...OPTIONS,limits:{maxSteps:120,maxBatches:120,maxCards:1000}});
 const {counters,writeFlags}=instrument(directory);
 await session.capture();for(let i=1;i<100;i++)await session.step();
 assert.equal(session.status().phase,'running');assert.equal(session.status().progress.batches,100);
 assert.equal(counters.size,100);assert.ok([...counters.values()].every(c=>c.reads===1));
 const historyBytes=[...counters.values()].reduce((sum,c)=>sum+c.bytes,0);
 const sealed=await session.seal('synthetic explicit partial stop');assert.equal(sealed.phase,'partial');
 assert.equal(sealed.progress.verifiedBatches,100);assert.ok([...counters.values()].every(c=>c.reads===3));
 assert.equal([...counters.values()].reduce((sum,c)=>sum+c.bytes,0),historyBytes*3);
 assert.ok(writeFlags.length>0);assert.ok(writeFlags.every(r=>r.flags==='wx'));
}));

await test('a cached same-size old batch mutation cannot become a completed or publishable session',async()=>temporary(async root=>{
 const directory=path.join(root,'session'),session=await createCaptureSession(tabFor([page(1),page(2),page(3,{end:true,y:240})]),directory,OPTIONS);
 const {counters}=instrument(directory);await session.capture();
 const changed=await alterSameSize(batchPath(directory));
 assert.equal((await session.step()).phase,'running');assert.equal(counters.get('batch_0001.json').reads,1);
 await assert.rejects(session.step(),e=>e.code==='CHECKPOINT_HASH_CONFLICT');
 const state=JSON.parse(await originalRead(path.join(directory,'session.json'),'utf8'));
 assert.equal(state.phase,'manual_review');assert.equal(state.importReady,false);
 assert.equal(state.snapshot,null);assert.deepEqual(await originalRead(batchPath(directory)),changed);
}));

await test('mutation during snapshot write is rejected before the sealed state commit',async()=>temporary(async root=>{
 const directory=path.join(root,'session'),session=await createCaptureSession(tabFor([page(1)]),directory,OPTIONS);
 await session.capture();let changed;
 instrument(directory,{open:async(file,_flags,handle)=>{
  if(path.basename(String(file))!=='snapshot.json')return handle;
  return {writeFile:async(...args)=>{await handle.writeFile(...args);changed=await alterSameSize(batchPath(directory));},
   sync:()=>handle.sync(),close:()=>handle.close()};
 }});
 await assert.rejects(session.seal('synthetic explicit partial stop'),e=>e.code==='CHECKPOINT_HASH_CONFLICT');
 const state=JSON.parse(await originalRead(path.join(directory,'session.json'),'utf8'));
 assert.equal(state.phase,'manual_review');assert.equal(state.importReady,false);
 assert.deepEqual(await originalRead(batchPath(directory)),changed);
 const events=await fs.readdir(path.join(directory,'events'));
 for(const name of events){const event=JSON.parse(await originalRead(path.join(directory,'events',name),'utf8'));assert.notEqual(event.event,'session_sealed');}
}));

await test('missing cached history is rejected during the next owned refresh',async()=>temporary(async root=>{
 const directory=path.join(root,'session'),session=await createCaptureSession(tabFor([page(1),page(2)]),directory,OPTIONS);
 await session.capture();await fs.unlink(batchPath(directory));
 await assert.rejects(session.step(),e=>e.code==='CHECKPOINT_MISSING');
 assert.equal(session.status().phase,'manual_review');assert.equal(session.status().importReady,false);
}));

await test('new checkpoints must still parse and establish their exact batch number',async()=>temporary(async root=>{
 for(const [name,replace] of [['invalid-json',()=>Buffer.from('{')],['wrong-number',bytes=>{
  const value=JSON.parse(bytes);value.batch=99;return Buffer.from(JSON.stringify(value));
 }]]){
  const directory=path.join(root,name),session=await createCaptureSession(tabFor([page(1),page(2)]),directory,OPTIONS);
  await session.capture();instrument(directory,{read:async(file,bytes)=>path.basename(String(file))==='batch_0002.json'?replace(bytes):bytes});
  await assert.rejects(session.step(),e=>e.code==='CHECKPOINT_INVALID');
  assert.equal(session.status().importReady,false);
  fsDefault.readFile=originalRead;fsDefault.open=originalOpen;syncBuiltinESMExports();
 }
}));

await test('session CAS remains ahead of browser actions and cannot be bypassed by the warm cache',async()=>temporary(async root=>{
 const directory=path.join(root,'session'),tab=tabFor([page(1),page(2)]),session=await createCaptureSession(tab,directory,OPTIONS);
 await session.capture();const file=path.join(directory,'session.json'),value=JSON.parse(await originalRead(file,'utf8'));
 value.revision++;const changed=Buffer.from(JSON.stringify(value));await fs.writeFile(file,changed);
 await assert.rejects(session.step(),e=>e.code==='SESSION_CHANGED');assert.equal(tab.readCount(),1);
 assert.deepEqual(await originalRead(file),changed);
}));

await test('fresh child initialization fully checks its parent history; no cache crosses session boundaries',async()=>temporary(async root=>{
 const directory=path.join(root,'parent'),session=await createCaptureSession(tabFor([page(1)]),directory,{...OPTIONS,limits:{maxSteps:1}});
 const parent=await session.capture();assert.equal(parent.phase,'partial');assert.equal(parent.retry.allowed,true);
 const {counters}=instrument(directory);
 const child=await createCaptureSession(tabFor([page(1)]),path.join(root,'child'),{...OPTIONS,attemptId:'attempt_synthetic_child',parentSession:{directory}});
 assert.equal(counters.get('batch_0001.json').reads,1);await child.seal('synthetic empty child stop');
 await alterSameSize(batchPath(directory));
 await assert.rejects(createCaptureSession(tabFor([page(1)]),path.join(root,'other-child'),{...OPTIONS,attemptId:'attempt_synthetic_other',parentSession:{directory}}),e=>e.code==='CHECKPOINT_HASH_CONFLICT');
}));

await test('dead-owner recovery reads every original checkpoint again on both full validation passes',async()=>temporary(async root=>{
 const directory=path.join(root,'dead'),fixture=path.join(root,'fixture.json');
 await fs.writeFile(fixture,JSON.stringify({directory,pages:[page(1),page(2),page(3)],options:OPTIONS}));
 const moduleUrl=pathToFileURL(path.join(ROOT,'scripts/capture_session.mjs')).href;
 const source=`import fs from 'node:fs/promises';import {createCaptureSession} from ${JSON.stringify(moduleUrl)};
 const f=JSON.parse(await fs.readFile(process.argv[1],'utf8'));let i=0;
 const tab={id:'SYNTHETIC_DEAD_OWNER',playwright:{evaluate:async()=>structuredClone(f.pages[i++])},scroll:async()=>{}};
 const s=await createCaptureSession(tab,f.directory,f.options);await s.capture();await s.step();await s.step();`;
 const child=spawnSync(process.execPath,['--input-type=module','-e',source,fixture],{encoding:'utf8',timeout:15000});assert.equal(child.status,0,child.stderr);
 const state=JSON.parse(await originalRead(path.join(directory,'session.json'),'utf8')),{counters}=instrument(directory);
 const recovered=await recoverCaptureSession(directory,{interruptionConfirmed:true,expectedSessionId:state.sessionId});
 assert.equal(recovered.phase,'partial');assert.equal(recovered.progress.verifiedBatches,3);
 assert.equal(counters.size,3);assert.ok([...counters.values()].every(c=>c.reads===2));
}));

await test('a repeated terminal seal still checks all original history and refuses later mutation',async()=>temporary(async root=>{
 const directory=path.join(root,'session'),session=await createCaptureSession(tabFor([page(1,{end:true})]),directory,OPTIONS);
 assert.equal((await session.capture()).phase,'complete');await alterSameSize(batchPath(directory));
 await assert.rejects(session.seal(),e=>e.code==='CHECKPOINT_HASH_CONFLICT');
}));
