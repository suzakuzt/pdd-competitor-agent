#!/usr/bin/env node
// Build-time, immutable history exports. No network, database writes or deletion.
import {readFile,writeFile,mkdir,lstat,rename,unlink} from 'node:fs/promises';
import {resolve,join,dirname,parse} from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash,randomUUID} from 'node:crypto';
import {parseArgs} from 'node:util';
import {createInterface} from 'node:readline';
import {createReadStream} from 'node:fs';
import {createStreamingJsonParser} from '../runtime/data-analytics/1.0.11/templates/data-app/base/src/streaming-json.js';

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const jsonBytes=(value,compact=false)=>Buffer.from(`${JSON.stringify(value,null,compact?undefined:2)}\n`,'utf8');
const HISTORY_QUERIES=new Set(['comparison_summaries','comparison_items','observations']);
// Use the shipped Data parser without changing its protected implementation.
// Validate every byte/JSON value, retain complete history rows, and omit only
// unrelated query containers from this exporter's temporary in-memory view.
export async function readHistorySnapshot(path){
 const hash=createHash('sha256'),decoder=new TextDecoder('utf8',{ignoreBOM:true});
 const parser=createStreamingJsonParser({discard:path=>path.length===2&&path[0]==='queries'&&!HISTORY_QUERIES.has(path[1])});
 for await(const chunk of createReadStream(path,{highWaterMark:64*1024})){
  hash.update(chunk);parser.write(decoder.decode(chunk,{stream:true}));
 }
 parser.write(decoder.decode());
 return {snapshot:parser.finish(),sha256:hash.digest('hex')};
}
async function fileSha(path){
 const hash=createHash('sha256');
 for await(const chunk of createReadStream(path))hash.update(chunk);
 return hash.digest('hex');
}
export const HISTORY_IO_WORKERS=4;
export async function forEachHistoryFile(files,operation){
 let next=0,failed=false,failure;
 const worker=async()=>{
  while(!failed&&next<files.length){
   const file=files[next++];
   try{await operation(file);}
   catch(error){if(!failed){failed=true;failure=error;}throw error;}
  }
 };
 // A failed operation stops new work, but every in-flight file operation must
 // settle before the caller can leave this phase or report failure.
 await Promise.allSettled(Array.from({length:Math.min(HISTORY_IO_WORKERS,files.length)},worker));
 if(failed)throw failure;
}
async function regularOrAbsent(path){
 // lstat deliberately inspects the entry without following symbolic links or
 // Windows junction/reparse links. This is a type/existence check only: it
 // does not certify content, equality, size, mtime or a passed validation.
 try{const info=await lstat(path);if(info.isSymbolicLink()||!info.isFile())throw new Error(`Expected a regular file: ${path}`);return true;}
 catch(error){if(error.code==='ENOENT')return false;throw error;}
}
async function regularOrMissing(path){
 try{if(!await regularOrAbsent(path))return null;return await readFile(path);}
 catch(error){if(error.code==='ENOENT')return null;throw error;}
}
async function regularDirectoryChain(path){
 const absolute=resolve(path),root=parse(absolute).root;
 for(let current=absolute;current!==root;current=dirname(current)){
  try{const info=await lstat(current);if(info.isSymbolicLink()||!info.isDirectory())throw new Error(`Expected a regular directory: ${current}`);}
  catch(error){if(error.code!=='ENOENT')throw error;}
 }
}
function safeComparisonFilename(id){
 if(typeof id!=='string'||!/^[A-Za-z0-9][A-Za-z0-9_.:-]*$/.test(id))throw new Error('Invalid comparison_id for a static filename');
 const name=id.replaceAll(':','_');
 if(/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(name))throw new Error('Reserved comparison filename');
 return `${name}.json`;
}
function referencedObservations(items,byId){
 // Match the public history model's explicit references exactly. Keep strong
 // JS key identity, all repeated observation rows, and original query order;
 // an index never merges cards or expands a reference to a whole run.
 const ids=new Set(items.flatMap(item=>[item.old_observation_id,item.new_observation_id,...(item.identity_clue_observation_ids||[]),...(item.earlier_observation_ids||[])]).filter(id=>id!==null&&id!==undefined));
 return [...ids].flatMap(id=>byId.get(id)||[]).sort((a,b)=>a.index-b.index).map(value=>value.row);
}
export async function planHistoryExports(projectRoot,{compact=false}={}){
 if(typeof compact!=='boolean')throw new Error('compact must be a boolean');
 const project=resolve(projectRoot),app=join(project,'dashboard'),snapshotPath=join(app,'src','data.json');
 const {snapshot,sha256:snapshotSha256}=await readHistorySnapshot(snapshotPath);
 const generatedAt=snapshot.generatedAt;
 if(typeof generatedAt!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(generatedAt)||!Number.isFinite(Date.parse(generatedAt)))throw new Error('Snapshot generatedAt must be an ISO timestamp');
 const generation=generatedAt.replaceAll(':','-').replaceAll('+','plus');
 const staticDirectory=join(app,'dist','history-exports'),reportDirectory=join(project,'reports','history_exports',generation);
 for(const directory of [staticDirectory,reportDirectory])await regularDirectoryChain(directory);
 const queries=snapshot.queries||{},summaries=queries.comparison_summaries?.rows,items=queries.comparison_items?.rows,observations=queries.observations?.rows;
 if(!Array.isArray(summaries)||!Array.isArray(items)||!Array.isArray(observations))throw new Error('History export requires comparison_summaries, comparison_items and observations rows');
 const {makeHistoryExport}=await import(pathToFileURL(join(app,'src','content','dashboard','history-model.js')).href);
 if(typeof makeHistoryExport!=='function')throw new Error('history-model.js does not export makeHistoryExport');
 const itemsByComparison=new Map(),observationsById=new Map();
 for(const item of items){const id=item.comparison_id;if(!itemsByComparison.has(id))itemsByComparison.set(id,[]);itemsByComparison.get(id).push(item);}
 observations.forEach((row,index)=>{const id=row.observation_id;if(!observationsById.has(id))observationsById.set(id,[]);observationsById.get(id).push({row,index});});
 const seen=new Set(),ids=new Set(),outputs=[];
 for(const summary of summaries){
  const filename=safeComparisonFilename(summary.comparison_id);
  if(seen.has(filename.toLowerCase())||ids.has(summary.comparison_id))throw new Error('Duplicate or colliding comparison IDs');
  seen.add(filename.toLowerCase());ids.add(summary.comparison_id);
  const comparisonItems=itemsByComparison.get(summary.comparison_id)||[];
  if(summary.item_count!==comparisonItems.length)throw new Error(`Comparison item count mismatch: ${summary.comparison_id}`);
  const payload=makeHistoryExport(summary,comparisonItems,{search:'',category:'all'},referencedObservations(comparisonItems,observationsById));
  const bytes=jsonBytes(payload,compact);
  if(bytes.includes(Buffer.from('data:image/')))throw new Error(`Image base64 is not allowed in history JSON: ${summary.comparison_id}`);
  outputs.push({filename,comparison_id:summary.comparison_id,item_count:payload.item_count,observation_count:payload.observations.length,bytes,sha256:sha(bytes)});
 }
 if(items.some(item=>!ids.has(item.comparison_id)))throw new Error('Comparison items refer to an absent summary');
 const manifest={version:1,export_type:'pdd_full_history_comparisons',generated_at:generatedAt,app_id:snapshot.id||null,
  source_snapshot_sha256:snapshotSha256,comparison_count:outputs.length,total_item_count:outputs.reduce((sum,item)=>sum+item.item_count,0),
  files:outputs.map(({filename,comparison_id,item_count,observation_count,sha256,bytes})=>({filename,comparison_id,item_count,observation_count,sha256,bytes:bytes.length}))};
 const persistentFiles=outputs.map(item=>({path:join(reportDirectory,item.filename),bytes:item.bytes}));
 persistentFiles.push({path:join(reportDirectory,'manifest.json'),bytes:jsonBytes(manifest)});
 const staticFiles=outputs.map(item=>({path:join(staticDirectory,item.filename),bytes:item.bytes}));
 // Immutable timestamp evidence must agree before any write. Static files are current derived views.
 await forEachHistoryFile(persistentFiles,async file=>{const previous=await regularOrMissing(file.path);if(previous!==null&&!previous.equals(file.bytes))throw new Error(`History export conflict; existing report preserved: ${file.path}`);});
 // Static bytes were never used by preflight. Their complete current bytes
 // are still read, compared, and verified during actual static publication.
 await forEachHistoryFile(staticFiles,file=>regularOrAbsent(file.path));
 return {project,snapshotPath,snapshotSha256,staticDirectory,reportDirectory,manifest,persistentFiles,staticFiles,compact};
}
export function historyPreflightResult(plan){
 return {status:'validated',comparison_count:plan.manifest.comparison_count,total_item_count:plan.manifest.total_item_count,source_snapshot_sha256:plan.snapshotSha256,static_directory:plan.staticDirectory,report_directory:plan.reportDirectory,files_written:0};
}
export async function publishHistoryPlan(plan){
 // Refuse a snapshot race before creating any output.
 if(await fileSha(plan.snapshotPath)!==plan.snapshotSha256)throw new Error('Snapshot changed during history export; retry after build is stable');
 let written=0;
 const persist=async file=>{
  await mkdir(dirname(file.path),{recursive:true});
  try{await writeFile(file.path,file.bytes,{flag:'wx'});written++;}
  catch(error){if(error.code!=='EEXIST')throw error;const previous=await regularOrMissing(file.path);if(!previous?.equals(file.bytes))throw new Error(`History export conflict; existing file preserved: ${file.path}`);}
  if(sha(await readFile(file.path))!==sha(file.bytes))throw new Error(`History export verification failed: ${file.path}`);
 };
 // Keep the generation manifest last, after all immutable comparison files
 // have been written and verified successfully.
 await forEachHistoryFile(plan.persistentFiles.slice(0,-1),persist);
 await persist(plan.persistentFiles.at(-1));
 // Publish only after the complete permanent report exists. Replace individual derived files atomically.
 if(await fileSha(plan.snapshotPath)!==plan.snapshotSha256)throw new Error('Snapshot changed before static history publication; retained reports remain intact');
 await mkdir(plan.staticDirectory,{recursive:true});
 await forEachHistoryFile(plan.staticFiles,async file=>{
  const previous=await regularOrMissing(file.path);if(previous?.equals(file.bytes))return;
  const temporary=join(plan.staticDirectory,`.history-export-${process.pid}-${randomUUID()}.tmp`);
  try{await writeFile(temporary,file.bytes,{flag:'wx'});await rename(temporary,file.path);written++;}
  finally{try{await unlink(temporary);}catch(error){if(error.code!=='ENOENT')throw error;}}
  if(sha(await readFile(file.path))!==sha(file.bytes))throw new Error(`Static history verification failed: ${file.path}`);
 });
 return {status:written?'exported':'unchanged',comparison_count:plan.manifest.comparison_count,total_item_count:plan.manifest.total_item_count,
  static_directory:plan.staticDirectory,report_directory:plan.reportDirectory,manifest_path:join(plan.reportDirectory,'manifest.json'),
  manifest_sha256:sha(jsonBytes(plan.manifest)),source_snapshot_sha256:plan.snapshotSha256,files_written:written};
}
export async function exportHistory({projectRoot,checkOnly=false,compact=false}){
 const plan=await planHistoryExports(projectRoot,{compact});
 return checkOnly?historyPreflightResult(plan):publishHistoryPlan(plan);
}
async function sessionCommand(){
 const input=createInterface({input:process.stdin,crlfDelay:Infinity});
 try{
  const line=await new Promise((resolve,reject)=>{
   input.once('line',resolve);
   input.once('close',()=>reject(new Error('History export session ended before publication')));
   input.once('error',reject);
  });
  const command=JSON.parse(line);
  if(!command||typeof command!=='object'||Array.isArray(command)||Object.keys(command).length!==1||!['publish','abort'].includes(command.action))throw new Error('Invalid history export session action');
  return command.action;
 }finally{input.close();process.stdin.pause();}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
 try{const {values}=parseArgs({options:{'project-root':{type:'string'},'check-only':{type:'boolean',default:false},session:{type:'boolean',default:false}},strict:true});
  if(!values['project-root'])throw new Error('Use --project-root <PDDCompetitorAgent project> [--check-only]');
  if(values.session&&values['check-only'])throw new Error('Use either --session or --check-only');
  if(values.session){
   // Retain one preflight plan in memory while the caller runs the complete
   // canonical Data builder. No file is written until its explicit publish.
   // New publication generations omit formatting whitespace only. The
   // standalone CLI/API retain the historic byte format and conflict rules.
   const plan=await planHistoryExports(values['project-root'],{compact:true});
   console.log(JSON.stringify(historyPreflightResult(plan)));
   const action=await sessionCommand();
   console.log(JSON.stringify(action==='abort'?{status:'aborted',files_written:0}:await publishHistoryPlan(plan)));
  }else console.log(JSON.stringify(await exportHistory({projectRoot:values['project-root'],checkOnly:values['check-only']})));
 }catch(error){console.error(`History export failed: ${error.message}`);process.exitCode=1;}
}
