import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,mkdir,readFile,writeFile,stat,readdir,rm,rmdir,copyFile,symlink} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {resolve,join,sep} from 'node:path';
import {createHash} from 'node:crypto';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {exportHistory,planHistoryExports,publishHistoryPlan,forEachHistoryFile,HISTORY_IO_WORKERS,readHistorySnapshot} from '../scripts/export_history.mjs';
import {makeHistoryExport} from '../dashboard/src/content/dashboard/history-model.js';

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const deferred=()=>{let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};
const nextTurn=()=>new Promise(done=>setImmediate(done));
async function fixture(t,count=8){
 const project=await mkdtemp(join(tmpdir(),'pdd_history_export_test_'));
 t.after(async()=>{
  assert.ok(resolve(project).startsWith(resolve(tmpdir())+sep));
  await rm(project,{recursive:true,force:true});
 });
 const app=join(project,'dashboard'),source=join(app,'src/data.json');
 await mkdir(join(app,'src/content/dashboard'),{recursive:true});
 await writeFile(join(app,'package.json'),' {"type":"module"}\n');
 await copyFile(new URL('../dashboard/src/content/dashboard/history-model.js',import.meta.url),join(app,'src/content/dashboard/history-model.js'));
 const summaries=Array.from({length:count},(_,index)=>({comparison_id:`synthetic:${index}`,item_count:1,target_run_id:`new-${index}`,baseline_run_id:`old-${index}`}));
 const items=summaries.map((summary,index)=>({comparison_id:summary.comparison_id,comparison_item_id:`item-${index}`,old_observation_id:index*2+1,new_observation_id:index*2+2,title:`合成原卡${index}`,display_delta:index===0?null:0,status:index===0?'unknown':'comparable'}));
 const observations=Array.from({length:count*2},(_,index)=>({observation_id:index+1,title:`独立观察${index+1}`,price_raw:'¥4.50',sales_value:index===0?null:5,asset_sha256:'a'.repeat(64)}));
 const snapshot={id:'SYNTHETIC HISTORY TEST',generatedAt:'2026-10-07T02:00:00.000Z',queries:{comparison_summaries:{rows:summaries},comparison_items:{rows:items},observations:{rows:observations}}};
 const save=()=>writeFile(source,JSON.stringify(snapshot));await save();
 return {project,app,source,snapshot,save,count};
}
async function fileState(directory){
 const output={};
 for(const name of await readdir(directory)){
  const path=join(directory,name),info=await stat(path,{bigint:true});
  output[name]={sha256:sha(await readFile(path)),inode:info.ino,mtime:info.mtimeNs};
 }
 return output;
}

test('chunked snapshot parsing retains every history field and exact byte hash across UTF-8 and escape boundaries',async t=>{
 const value=await fixture(t,2);
 value.snapshot.queries.observations.rows[0].raw='中文🙂\\\"\n'.repeat(25000);
 value.snapshot.queries.observations.rows[1].unknown=-0.000000001;
 value.snapshot.queries.unrelated={rows:[{large:'无需用于历史导出'.repeat(100000)}]};
 await value.save();
 const bytes=await readFile(value.source),parsed=await readHistorySnapshot(value.source);
 assert.equal(parsed.sha256,sha(bytes));
 for(const key of ['observations','comparison_items','comparison_summaries'])assert.deepEqual(parsed.snapshot.queries[key],value.snapshot.queries[key]);
 assert.deepEqual(parsed.snapshot.queries.unrelated,{});
 const result=await exportHistory({projectRoot:value.project});
 const record=JSON.parse(await readFile(join(result.static_directory,'synthetic_0.json'),'utf8'));
 assert.equal(record.observations[0].raw,value.snapshot.queries.observations.rows[0].raw);
});

test('discarded query containers still validate the complete JSON grammar',async t=>{
 const value=await fixture(t,1);
 for(const suffix of ['"unused":{"rows":[{"bad":"\\x"}]}','"unused":{"rows":[1,]}']){
  const text=JSON.stringify(value.snapshot);
  await writeFile(value.source,text.slice(0,-2)+','+suffix+'}}');
  await assert.rejects(readHistorySnapshot(value.source),SyntaxError);
  await assert.rejects(stat(join(value.project,'reports')),{code:'ENOENT'});
 }
});

test('file work overlaps at exactly four operations while every item executes once', {timeout:5000},async()=>{
 assert.equal(HISTORY_IO_WORKERS,4);
 const release=deferred(),firstWave=deferred();let active=0,maximum=0;const started=[],finished=[];
 const running=forEachHistoryFile(Array.from({length:13},(_,index)=>index),async value=>{
  started.push(value);active++;maximum=Math.max(maximum,active);
  if(started.length===4)firstWave.resolve();
  await release.promise;finished.push(value);active--;
 });
 try{await firstWave.promise;assert.equal(active,4);assert.deepEqual(started,[0,1,2,3]);}
 finally{release.resolve();}
 await running;assert.equal(maximum,4);assert.equal(active,0);
 assert.deepEqual([...finished].sort((a,b)=>a-b),Array.from({length:13},(_,index)=>index));
});

test('first failure stops new files and awaits all in-flight file operations before rejecting', {timeout:5000},async()=>{
 const failure=new Error('SYNTHETIC WRITE FAILURE'),firstWave=deferred(),failed=deferred(),release=deferred();
 const started=[],finished=[];let settled=false;
 const running=forEachHistoryFile([0,1,2,3,4,5,6],async value=>{
  started.push(value);if(started.length===4)firstWave.resolve();
  await firstWave.promise;
  if(value===0){failed.resolve();throw failure;}
  await release.promise;finished.push(value);
 });
 const observed=running.then(()=>({ok:true}),error=>({error})).finally(()=>{settled=true;});
 try{
  await failed.promise;await nextTurn();assert.equal(settled,false);
  assert.deepEqual(started,[0,1,2,3]);assert.deepEqual(finished,[]);
 }finally{release.resolve();}
 assert.equal((await observed).error,failure);
 assert.deepEqual(finished.sort(),[1,2,3]);assert.equal(settled,true);
});

test('full export preserves every independent comparison and verified immutable plus static copies',async t=>{
 const value=await fixture(t);
 const preflight=await exportHistory({projectRoot:value.project,checkOnly:true});
 assert.equal(preflight.files_written,0);
 await assert.rejects(stat(preflight.report_directory),{code:'ENOENT'});
 const result=await exportHistory({projectRoot:value.project});
 assert.equal(result.status,'exported');assert.equal(result.files_written,value.count*2+1);
 const manifest=JSON.parse(await readFile(result.manifest_path,'utf8'));
 assert.equal(manifest.generated_at,value.snapshot.generatedAt);
 assert.equal(manifest.comparison_count,value.count);assert.equal(manifest.total_item_count,value.count);
 assert.equal(manifest.source_snapshot_sha256,sha(await readFile(value.source)));
 for(const file of manifest.files){
  const immutable=join(result.report_directory,file.filename),published=join(result.static_directory,file.filename);
  const bytes=await readFile(immutable),copy=await readFile(published),payload=JSON.parse(bytes);
  assert.deepEqual(copy,bytes);assert.equal(sha(bytes),file.sha256);assert.equal(bytes.length,file.bytes);
  assert.equal(payload.item_count,1);assert.equal(payload.observations.length,2);
  assert.equal(payload.comparison.comparison_id,file.comparison_id);
  assert.equal(bytes.includes(Buffer.from('data:image/')),false);
  assert.notEqual((await stat(immutable)).ino,(await stat(published)).ino);
 }
 const beforeReports=await fileState(result.report_directory),beforeStatic=await fileState(result.static_directory);
 const again=await exportHistory({projectRoot:value.project});
 assert.equal(again.status,'unchanged');assert.equal(again.files_written,0);
 assert.deepEqual(await fileState(result.report_directory),beforeReports);
 assert.deepEqual(await fileState(result.static_directory),beforeStatic);
});

test('new generation keeps all earlier evidence and only rewrites changed static comparisons',async t=>{
 const value=await fixture(t),first=await exportHistory({projectRoot:value.project});
 const reports=await fileState(first.report_directory),published=await fileState(first.static_directory);
 value.snapshot.generatedAt='2026-10-07T03:00:00.000Z';
 value.snapshot.queries.comparison_items.rows[0].title='合成变更，原卡仍独立';await value.save();
 const result=await exportHistory({projectRoot:value.project});
 assert.equal(result.files_written,value.count+2,'One new immutable generation and only one changed static file');
 assert.deepEqual(await fileState(first.report_directory),reports);
 const after=await fileState(result.static_directory);
 for(const [name,before] of Object.entries(published)){
  if(name==='synthetic_0.json')assert.notEqual(after[name].sha256,before.sha256);
  else assert.deepEqual(after[name],before,'Unchanged static bytes and mtimes must survive');
 }
});

test('same timestamp with changed content fails before writes and preserves static and permanent evidence',async t=>{
 const value=await fixture(t),result=await exportHistory({projectRoot:value.project});
 const reports=await fileState(result.report_directory),published=await fileState(result.static_directory);
 value.snapshot.queries.comparison_items.rows[1].title='SYNTHETIC CONFLICT';await value.save();
 await assert.rejects(exportHistory({projectRoot:value.project}),/History export conflict/);
 assert.deepEqual(await fileState(result.report_directory),reports);
 assert.deepEqual(await fileState(result.static_directory),published);
});

test('invalid counts and colliding IDs remain rejected before output creation',async t=>{
 const value=await fixture(t,2);
 value.snapshot.queries.comparison_summaries.rows[0].item_count=2;await value.save();
 await assert.rejects(exportHistory({projectRoot:value.project}),/item count mismatch/);
 value.snapshot.queries.comparison_summaries.rows[0].item_count=1;
 value.snapshot.queries.comparison_summaries.rows[1].comparison_id='synthetic_0';
 value.snapshot.queries.comparison_items.rows[1].comparison_id='synthetic_0';await value.save();
 await assert.rejects(exportHistory({projectRoot:value.project}),/colliding/);
 await assert.rejects(stat(join(value.project,'reports')),{code:'ENOENT'});
});

test('retained preflight plan rejects snapshot changes before creating any report',async t=>{
 const value=await fixture(t),plan=await planHistoryExports(value.project);
 value.snapshot.queries.observations.rows[0].title='SYNTHETIC SNAPSHOT RACE';await value.save();
 await assert.rejects(publishHistoryPlan(plan),/Snapshot changed during history export/);
 await assert.rejects(stat(join(value.project,'reports')),{code:'ENOENT'});
 await assert.rejects(stat(plan.staticDirectory),{code:'ENOENT'});
});

test('retained plan rechecks permanent files changed after preflight and preserves static bytes',async t=>{
 const value=await fixture(t),initial=await exportHistory({projectRoot:value.project});
 const staticBefore=await fileState(initial.static_directory),plan=await planHistoryExports(value.project);
 const changed=plan.persistentFiles[0].path;
 await writeFile(changed,'SYNTHETIC CHANGED AFTER PREFLIGHT\n');
 const reportsBefore=await fileState(initial.report_directory);
 await assert.rejects(publishHistoryPlan(plan),/History export conflict/);
 assert.deepEqual(await fileState(initial.static_directory),staticBefore);
 assert.deepEqual(await fileState(initial.report_directory),reportsBefore);
});

async function openSession(t,project){
 const child=spawn(process.execPath,[fileURLToPath(new URL('../scripts/export_history.mjs',import.meta.url)),'--project-root',project,'--session'],{stdio:['pipe','pipe','pipe'],windowsHide:true});
 let stderr='';child.stderr.on('data',chunk=>{stderr+=chunk;});
 const exit=new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',(code,signal)=>resolve({code,signal}));});
 const lines=createInterface({input:child.stdout,crlfDelay:Infinity});
 t.after(()=>{if(child.exitCode===null)child.kill();lines.close();});
 const iterator=lines[Symbol.asyncIterator]();
 const first=await iterator.next();assert.equal(first.done,false);
 return {child,exit,iterator,preflight:JSON.parse(first.value),stderr:()=>stderr};
}

test('session waits through canonical build phase without writes then publishes the retained plan', {timeout:15000},async t=>{
 const value=await fixture(t),session=await openSession(t,value.project);
 assert.equal(session.preflight.status,'validated');
 await assert.rejects(stat(session.preflight.report_directory),{code:'ENOENT'});
 // Stand in for the canonical builder's dist replacement; no authored/runtime
 // code is rebuilt or bypassed in this isolated exporter protocol test.
 await mkdir(join(value.app,'dist'),{recursive:true});
 await writeFile(join(value.app,'dist/index.html'),'SYNTHETIC CANONICAL BUILDER OUTPUT');
 session.child.stdin.end('{"action":"publish"}\n');
 const publication=await session.iterator.next();assert.equal(publication.done,false);
 const result=JSON.parse(publication.value);
 assert.equal((await session.exit).code,0,session.stderr());
 assert.equal(result.status,'exported');assert.equal(result.files_written,value.count*2+1);
 const manifest=JSON.parse(await readFile(result.manifest_path,'utf8'));
 assert.equal(manifest.source_snapshot_sha256,sha(await readFile(value.source)));
 for(const file of manifest.files){
  const bytes=await readFile(join(result.report_directory,file.filename));
  assert.equal(bytes.includes(Buffer.from('\n ')),false,'Session payload has no indentation whitespace');
  assert.equal(bytes.at(-1),10);assert.equal(sha(bytes),file.sha256);
 }
});

test('aborted session retains no permanent or static exports', {timeout:15000},async t=>{
 const value=await fixture(t),session=await openSession(t,value.project);
 session.child.stdin.end('{"action":"abort"}\n');
 const response=JSON.parse((await session.iterator.next()).value);
 assert.deepEqual(response,{status:'aborted',files_written:0});
 assert.equal((await session.exit).code,0,session.stderr());
 await assert.rejects(stat(session.preflight.report_directory),{code:'ENOENT'});
 await assert.rejects(stat(session.preflight.static_directory),{code:'ENOENT'});
});

test('session refuses a changed snapshot after the builder phase', {timeout:15000},async t=>{
 const value=await fixture(t),session=await openSession(t,value.project);
 value.snapshot.generatedAt='2026-10-08T00:00:00.000Z';await value.save();
 session.child.stdin.end('{"action":"publish"}\n');
 assert.equal((await session.exit).code,1);
 assert.match(session.stderr(),/Snapshot changed during history export/);
 await assert.rejects(stat(session.preflight.report_directory),{code:'ENOENT'});
});

test('compact new generation preserves every parsed field and prior pretty generation bytes',async t=>{
 const value=await fixture(t),first=await exportHistory({projectRoot:value.project});
 const previous=await fileState(first.report_directory);
 const firstManifest=JSON.parse(await readFile(first.manifest_path,'utf8'));
 for(const file of firstManifest.files){
  const bytes=await readFile(join(first.report_directory,file.filename));
  assert.equal(bytes.includes(Buffer.from('\n ')),true,'Default API preserves original pretty byte format');
 }
 value.snapshot.generatedAt='2026-10-08T04:00:00.000Z';await value.save();
 const second=await exportHistory({projectRoot:value.project,compact:true});
 const manifestBytes=await readFile(second.manifest_path),manifest=JSON.parse(manifestBytes);
 assert.equal(manifestBytes.includes(Buffer.from('\n ')),true,'Small manifest retains its default pretty format');
 let oldBytes=0,newBytes=0;
 for(const file of manifest.files){
  const pretty=await readFile(join(first.report_directory,file.filename));
  const compact=await readFile(join(second.report_directory,file.filename));
  assert.deepEqual(JSON.parse(compact),JSON.parse(pretty),'All comparison items, observations and source fields survive');
  assert.deepEqual(compact,Buffer.from(JSON.stringify(JSON.parse(pretty))+'\n'),'Only formatting whitespace changes');
  assert.equal(sha(compact),file.sha256);assert.equal(compact.length,file.bytes);
  oldBytes+=pretty.length;newBytes+=compact.length;
 }
 assert.ok(newBytes<oldBytes);assert.deepEqual(await fileState(first.report_directory),previous);
 const again=await exportHistory({projectRoot:value.project,compact:true});
 assert.equal(again.status,'unchanged');assert.equal(again.files_written,0);
});

test('format selection does not bypass immutable same-generation conflicts',async t=>{
 const value=await fixture(t),first=await exportHistory({projectRoot:value.project});
 const reports=await fileState(first.report_directory),published=await fileState(first.static_directory);
 await assert.rejects(exportHistory({projectRoot:value.project,compact:true}),/History export conflict/);
 assert.deepEqual(await fileState(first.report_directory),reports);
 assert.deepEqual(await fileState(first.static_directory),published);
 await assert.rejects(planHistoryExports(value.project,{compact:'true'}),/compact must be a boolean/);
});

test('standalone CLI still writes pretty historical bytes and check-only does not alter them', {timeout:15000},async t=>{
 const value=await fixture(t,2);
 const run=extra=>new Promise((resolve,reject)=>{
  const child=spawn(process.execPath,[fileURLToPath(new URL('../scripts/export_history.mjs',import.meta.url)),'--project-root',value.project,...extra],{stdio:['ignore','pipe','pipe'],windowsHide:true});
  let stdout='',stderr='';child.stdout.on('data',chunk=>{stdout+=chunk;});child.stderr.on('data',chunk=>{stderr+=chunk;});
  child.once('error',reject);child.once('close',code=>{if(code!==0)reject(new Error(stderr));else resolve(JSON.parse(stdout));});
 });
 const result=await run([]);
 assert.equal(result.status,'exported');
 const reports=await fileState(result.report_directory),published=await fileState(result.static_directory);
 const manifest=JSON.parse(await readFile(result.manifest_path,'utf8'));
 for(const file of manifest.files){
  const bytes=await readFile(join(result.report_directory,file.filename));
  assert.equal(bytes.includes(Buffer.from('\n ')),true);
  assert.deepEqual(bytes,Buffer.from(JSON.stringify(JSON.parse(bytes),null,2)+'\n'));
 }
 assert.equal((await run(['--check-only'])).status,'validated');
 assert.deepEqual(await fileState(result.report_directory),reports);
 assert.deepEqual(await fileState(result.static_directory),published);
});

test('preflight static type check rejects directories and junction/symbolic entries without following them',async t=>{
 const value=await fixture(t,2),directory=join(value.app,'dist/history-exports');
 await mkdir(join(directory,'synthetic_0.json'),{recursive:true});
 await assert.rejects(planHistoryExports(value.project),/Expected a regular file/);
 // Replace only the explicitly checked synthetic directory inside tmpdir.
 const invalid=join(directory,'synthetic_0.json');
 assert.ok(resolve(invalid).startsWith(resolve(value.project)+sep));
 await rmdir(invalid);
 const target=join(value.project,'synthetic-linked-target');await mkdir(target);
 await writeFile(join(target,'preserved.txt'),'SYNTHETIC LINK TARGET');
 await symlink(target,invalid,process.platform==='win32'?'junction':'dir');
 await assert.rejects(planHistoryExports(value.project),/Expected a regular file/);
 assert.equal(await readFile(join(target,'preserved.txt'),'utf8'),'SYNTHETIC LINK TARGET');
 await assert.rejects(stat(join(value.project,'reports')),{code:'ENOENT'});
});

test('static bytes changed after preflight are fully compared and restored during publication',async t=>{
 const value=await fixture(t,2),first=await exportHistory({projectRoot:value.project});
 const plan=await planHistoryExports(value.project),file=plan.staticFiles[0];
 await writeFile(file.path,Buffer.alloc(file.bytes.length,65));
 assert.notEqual(sha(await readFile(file.path)),sha(file.bytes));
 const result=await publishHistoryPlan(plan);
 assert.equal(result.files_written,1);
 assert.deepEqual(await readFile(file.path),file.bytes);
 assert.equal(sha(await readFile(file.path)),sha(file.bytes));
 assert.deepEqual(await readFile(join(first.report_directory,'synthetic_0.json')),file.bytes);
});

test('static file changed to a link after preflight is rejected during actual publication',async t=>{
 const value=await fixture(t,2),plan=await planHistoryExports(value.project);
 await mkdir(plan.staticDirectory,{recursive:true});
 const target=join(value.project,'synthetic-after-plan-target');await mkdir(target);
 await writeFile(join(target,'preserved.txt'),'SYNTHETIC AFTER PLAN');
 await symlink(target,plan.staticFiles[0].path,process.platform==='win32'?'junction':'dir');
 await assert.rejects(publishHistoryPlan(plan),/Expected a regular file/);
 assert.equal(await readFile(join(target,'preserved.txt'),'utf8'),'SYNTHETIC AFTER PLAN');
});

test('indexed planning is byte-equivalent to the public model for explicit references and repeated original rows',async t=>{
 const value=await fixture(t,3),queries=value.snapshot.queries;
 queries.comparison_items.rows[0].identity_clue_observation_ids=[3,'2',2,999,null];
 queries.comparison_items.rows[0].earlier_observation_ids=[5,3];
 queries.comparison_items.rows[1].old_price_raw='¥0';
 queries.observations.rows.splice(1,0,{observation_id:'2',run_id:'SYNTHETIC STRING ID',title:'独立字符串编号',price_raw:'¥1.25'});
 queries.observations.rows.push({...queries.observations.rows.find(row=>row.observation_id===2),run_id:'SYNTHETIC REPEATED RAW ROW',price_raw:'¥7.90'});
 queries.observations.rows.push({observation_id:777,title:'未被任何比较引用的原卡'});
 await value.save();
 for(const compact of [false,true]){
  const plan=await planHistoryExports(value.project,{compact});
  for(const [index,summary] of queries.comparison_summaries.rows.entries()){
   const items=queries.comparison_items.rows.filter(row=>row.comparison_id===summary.comparison_id);
   const expected=makeHistoryExport(summary,items,{search:'',category:'all'},queries.observations.rows);
   const bytes=Buffer.from(JSON.stringify(expected,null,compact?undefined:2)+'\n');
   assert.deepEqual(plan.staticFiles[index].bytes,bytes,'Index preserves original ordering, candidate references, raw duplicates and price fallback');
  }
 }
});
