// Execute the actual entry script against local stub modules, never a browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {shouldRecoverLateFrontier} from '../scripts/collection_frontier_wait.mjs';
const execute=promisify(execFile);
const source=new URL('../scripts/local_collection.mjs',import.meta.url);

async function run(t,kind,{stopped=false,requestOverrides={},intakeFailure=false,frontier='none',terminal=false,optionalFailure=null}={}){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pdd_on_demand_'));
 t.after(()=>fs.rm(root,{recursive:true,force:true}));
 await fs.copyFile(source,path.join(root,'local_collection.mjs'));
 await fs.copyFile(new URL('../scripts/atomic_collection_json.mjs',import.meta.url),path.join(root,'atomic_collection_json.mjs'));
 await fs.copyFile(new URL('../scripts/collection_stall_diagnostics.mjs',import.meta.url),path.join(root,'collection_stall_diagnostics.mjs'));
 await fs.writeFile(path.join(root,'events.json'),'[]');
 await fs.writeFile(path.join(root,'events.mjs'),`import fs from 'node:fs/promises'; export async function event(value){const p=new URL('./events.json',import.meta.url);const a=JSON.parse(await fs.readFile(p,'utf8'));a.push(value);await fs.writeFile(p,JSON.stringify(a));}`);
 const stubs={
  'collection_frontier_wait.mjs':`import {event} from './events.mjs'; export function createFrontierWaiter(browser,{cancelled,progress,record}){if([cancelled,progress,record].some(value=>typeof value!=='function'))throw new Error('Missing frontier callbacks');return {wait:async current=>{${frontier==='none'?"return {cancelled:false,waited:false};":`await event({wait:true,noProgressReads:current.progress.noProgressReads});await progress({stage:'waiting_storefront_load',phase:'SYNTHETIC frontier waiting',wait_elapsed_ms:5});await record({outcome:'${frontier==='wait_cancel'?'cancelled':'progress_observed'}',noProgressReads:current.progress.noProgressReads});return {cancelled:${frontier==='wait_cancel'},waited:true};`}}};}`,
  'storefront_intake.mjs':`import {event} from './events.mjs'; import {ReviewError} from './local_browser.mjs'; export async function verifyStorefrontIntake(browser,{userShareUrl,progress}){await event('intake');await browser.goto(userShareUrl);await progress({phase:'SYNTHETIC intake verification'});${intakeFailure?"throw new ReviewError('SYNTHETIC intake refusal');":"return {userShareUrl,shopName:'SYNTHETIC VERIFIED SHOP',sourceUrl:'https://mobile.yangkeduo.com/mall_page.html?mall_id=123',header:'SYNTHETIC VERIFIED SHOP',selectedMarkup:'<li class=\"current_x\">上新</li>',observedAt:'2026-10-07T00:00:00Z'};"}}`,
  'local_browser.mjs':`import fs from 'node:fs/promises'; import {event} from './events.mjs'; export class ReviewError extends Error{constructor(message,status='manual_review'){super(message);this.status=status;}} export const guard=async()=>({text:'SYNTHETIC public page '.repeat(10)}); export const delay=async()=>{throw new Error('Unexpected wait');}; export async function openBrowser(project,options){await fs.writeFile(new URL('./open_options.json',import.meta.url),JSON.stringify(options));await event('open');return {executionEvidence:{synthetic:true},tab:{id:777},images:{},canPreserveSkuStorefront(){throw new Error('Shop must never invoke SKU preserve');},goto:async url=>{await fs.writeFile(new URL('./goto_url.json',import.meta.url),JSON.stringify(url));await event('goto');},evaluate:async()=>({top:0,height:600}),collectImages:async()=>({}),flush:async()=>({}),discardImages(){},screenshot:async()=>({saved:false}),close:async (success,options)=>event({closed:success,options})};}`,
  'capture_session.mjs':`export async function createCaptureSession(){return {capture:async()=>({phase:'complete',statusLabel:'Synthetic complete',snapshot:{file:'snapshot.json',status:'complete',cardCount:1},progress:{cards:1}}),seal:async()=>{}};}`,
  'local_storefront.mjs':`import fs from 'node:fs/promises'; export async function waitForStorefront(browser,options){if(options.requireSelected)await fs.writeFile(new URL('./required_storefront.json',import.meta.url),JSON.stringify(options));return {latestSelected:true};}`,
  'local_image_repair.mjs':`import {ReviewError} from './local_browser.mjs'; export const imageRepairBudgetMs=()=>100; export async function repairStoreImages(){${stopped?"throw new ReviewError('Synthetic login','needs_login');":"return {status:'complete'};"}}`,
  'local_sku_capture.mjs':`import {event} from './events.mjs'; export async function captureSku(browser,request,cancelled,progress){await event('sku');await progress({phase:'SYNTHETIC SKU',scrolls:19});return {status:'complete',variants:[]};}`,
  'local_sku_batch.mjs':`import {event} from './events.mjs'; export async function captureSkuBatch(browser,request,options){await event({batch:true,reuse_shop:request.reuse_shop});await options.progress({phase:'SYNTHETIC SKU batch',scrolls:19});await options.saveItem({observation_id:1,status:'complete'});const value={status:'complete',items:[]};await options.checkpoint(value);return value;}`,
 };
 if(frontier!=='none'){
  stubs['capture_session.mjs']=`import {event} from './events.mjs'; export async function createCaptureSession(){return {capture:async()=>{await event('capture');return {phase:'running',progress:{cards:1,pending:0,noProgressReads:1}};},step:async()=>{await event('step');return {phase:'complete',statusLabel:'Synthetic complete',snapshot:{file:'snapshot.json'},progress:{cards:2,pending:0,noProgressReads:0}};},seal:async reason=>{await event({seal:reason});return {phase:'partial',statusLabel:'Synthetic cancelled prefix',lastError:{code:reason},snapshot:{file:'snapshot.json'},progress:{cards:1,pending:0,stop:reason}};}};}`;
  stubs['local_browser.mjs']=stubs['local_browser.mjs']
   .replace("export const guard=async()=>({text:'SYNTHETIC public page '.repeat(10)})",`export const guard=async()=>{await event('guard');${frontier==='guard_cancel'?"await fs.writeFile(new URL('./cancel.json',import.meta.url),JSON.stringify({reason:'SYNTHETIC cancel during guard'}));":""}return {text:'SYNTHETIC public page '.repeat(10)};}`)
   .replace('collectImages:async()=>({})',"collectImages:async()=>{await event('images');return {};}")
   .replace('flush:async()=>({})',"flush:async()=>{await event('flush');return {};}")
   .replace('screenshot:async()=>({saved:false})',"screenshot:async()=>{await event('screenshot');return {saved:false};}");
  stubs['local_image_repair.mjs']=`import {event} from './events.mjs'; export const imageRepairBudgetMs=()=>100; export async function repairStoreImages(){await event('image_repair');return {status:'complete'};}`;
 }
 if(frontier==='timeout'||frontier==='timeout_cancel'){
  stubs['capture_session.mjs']=`import {event} from './events.mjs'; export async function createCaptureSession(){let steps=0;return {capture:async()=>{await event('capture');return {phase:'running',progress:{cards:2000,pending:0,noProgressReads:1}};},step:async()=>{steps++;await event({step:steps,recovery:'bounded_frontier_reentry_v1'});if(steps>1)throw new Error('A third frontier read is forbidden after the wait budget');return {phase:'running',progress:{cards:2000,pending:0,noProgressReads:2}};},seal:async reason=>{await event({seal:reason});return {phase:'partial',statusLabel:'Synthetic preserved prefix',lastError:{code:reason},snapshot:{file:'snapshot.partial.json',status:'partial',cardCount:2000},progress:{cards:2000,pending:0,noProgressReads:2,stop:reason}};}};}`;
  stubs['collection_frontier_wait.mjs']=`import {event} from './events.mjs'; export function createFrontierWaiter(browser,{progress,record}){let waits=0;return {wait:async current=>{waits++;if(waits>2)throw new Error('Unexpected third wait');const exhausted=waits===2,cancelled=exhausted&&${frontier==='timeout_cancel'};await event({wait:waits,noProgressReads:current.progress.noProgressReads,exhausted,cancelled});await progress({stage:'waiting_storefront_load',phase:'SYNTHETIC still loading',cards:2000,waiting_seconds:waits*15,remaining_seconds:30-waits*15});await record({outcome:exhausted?'frontier_budget_exhausted':'frontier_budget_remaining',elapsedMs:15000,frontierSpentMs:waits*15000});return {waited:true,exhausted,cancelled};}};}`;
 }
 if(terminal){
  stubs['capture_session.mjs']=`export async function createCaptureSession(){return {capture:async()=>({phase:'manual_review',statusLabel:'Synthetic frontier stopped',lastError:{code:'three_frontier_reads_without_ready_progress',message:'SYNTHETIC'},snapshot:{file:'snapshot.json',status:'partial',cardCount:2000},progress:{cards:2000,pending:0,noProgressReads:3}}),seal:async()=>{throw new Error('Cannot reseal terminal original');}};}`;
 }
 if(terminal||optionalFailure){
  stubs['local_browser.mjs']=stubs['local_browser.mjs']
   .replace('screenshot:async()=>({saved:false})',`screenshot:async()=>{const p=JSON.parse(await fs.readFile(new URL('./progress.json',import.meta.url),'utf8'));await event({screenshot_stage:p.stage,cards:p.cards});${optionalFailure==='screenshot'?"throw new TypeError('SYNTHETIC screenshot failure');":"return {saved:false};"}}`)
   .replace('flush:async()=>({})',`flush:async()=>{await event('flush');${optionalFailure==='flush'?"throw new RangeError('SYNTHETIC flush failure');":"return {};"}}`)
   .replace('close:async (success,options)=>event({closed:success,options})',`close:async (success,options)=>{await event({closed:success,options});try{await fs.stat(new URL('./browser_result.json',import.meta.url));throw new Error('Shop receipt written before cleanup');}catch(error){if(error.code!=='ENOENT')throw error;}${optionalFailure==='close'?"throw new SyntaxError('SYNTHETIC close failure');":""}}`);
 }
 stubs['local_browser.mjs']=stubs['local_browser.mjs'].replace('await event(\'open\');return',
  'if(typeof options.loginWait?.cancelled!==\'function\'||typeof options.loginWait?.progress!==\'function\')throw new Error(\'Missing login wait callbacks\');await event(\'open\');return');
 if(frontier==='timeout')stubs['local_browser.mjs']=stubs['local_browser.mjs'].replace('close:async (success,options)=>event({closed:success,options})',"close:async (success,options)=>{await event({closed:success,options});if(options.stopOwnedPage)return {status:'closed',reason:'sealed_storefront_load_timeout',page_id:777};}");
 if(requestOverrides.verify_storefront===true)stubs['local_browser.mjs']=stubs['local_browser.mjs'].replace('screenshot:async()=>({saved:false})','screenshot:async()=>{throw new Error("Intake must never depend on screenshot");}');
 stubs['capture_session.mjs']="import fs from 'node:fs/promises'; "+stubs['capture_session.mjs'].replace('createCaptureSession(){',"createCaptureSession(tab,directory,options){await fs.writeFile(new URL('./session_options.json',import.meta.url),JSON.stringify(options));");
 // Keep the new entry interface real; ordinary fixtures have no verified late
 // recovery availability, so the production predicate returns false.
 stubs['collection_frontier_wait.mjs']+=`\nexport ${shouldRecoverLateFrontier.toString()}\n`;
 for(const [file,text] of Object.entries(stubs))await fs.writeFile(path.join(root,file),text);
 await fs.writeFile(path.join(root,'snapshot.json'),JSON.stringify({rows:[]}));
 const historical={};
 if(frontier==='timeout'||frontier==='timeout_cancel'){
  historical['snapshot.partial.json']=JSON.stringify({status:'partial',endBoundaryObserved:false,
   rows:Array.from({length:2000},(_,index)=>({viewOrder:index+1,title:`SYNTHETIC retained card ${index+1}`}))});
  await fs.writeFile(path.join(root,'snapshot.partial.json'),historical['snapshot.partial.json']);
 }
 for(const name of ['sku_queue.json','sku_request.json','sku_receipt.json','sku_followup_error.json','progress.json.tmp','mirrored_progress.json.sku.tmp']){
  historical[name]='SYNTHETIC old evidence '+name;await fs.writeFile(path.join(root,name),historical[name]);
 }
 const request={kind,directory:root,project:root,shop:{shop_name:'SYNTHETIC',source_url:'https://example.invalid/shop'},entry_url:'https://example.invalid/shop',
  capture:{session_directory:root,session_options:{}},followup_sku:true,observations:[],progress_file:path.join(root,'mirrored_progress.json'),...requestOverrides};
 await fs.writeFile(path.join(root,'request.json'),JSON.stringify(request));
 await execute(process.execPath,[path.join(root,'local_collection.mjs'),path.join(root,'request.json')],{timeout:5000});
 return {root,result:JSON.parse(await fs.readFile(path.join(root,'browser_result.json'),'utf8')),
  events:JSON.parse(await fs.readFile(path.join(root,'events.json'),'utf8')),historical,
  sessionOptions:await fs.readFile(path.join(root,'session_options.json'),'utf8').then(JSON.parse).catch(error=>{if(error.code==='ENOENT')return null;throw error;}),
  openOptions:await fs.readFile(path.join(root,'open_options.json'),'utf8').then(JSON.parse).catch(error=>{if(error.code==='ENOENT')return null;throw error;}),
  gotoUrl:await fs.readFile(path.join(root,'goto_url.json'),'utf8').then(JSON.parse).catch(error=>{if(error.code==='ENOENT')return null;throw error;})};
}

test('complete shop ignores stale followup flag and old SKU queue, then closes immediately',async t=>{
 const f=await run(t,'shop');
 assert.equal(f.result.status,'complete');assert.equal(f.result.sku_collection_mode,'on_demand');
 assert.equal(f.result.image_repair_stopped,false);assert.equal('sku_followup_available' in f.result,false);
 assert.equal(f.sessionOptions.scrollCoveragePolicy,'inspected_dom_frontier_v1');assert.equal(f.sessionOptions.maxScrollViewports,6);
 assert.equal(f.sessionOptions.frontierRecoveryPolicy,'bounded_frontier_reentry_v3');
 assert.equal(f.sessionOptions.postWaitReadPolicy,'formal_stationary_after_wait_v1');
 assert.equal(f.openOptions.freshOwnedPage,true);
 assert.deepEqual(f.sessionOptions.limits,{maxSteps:500,maxBatches:1000,maxCards:10000,maxDurationMs:7200000,maxFreshRetries:0});
 assert.deepEqual(f.events,['open','goto',{closed:true,options:{keepPage:false}}]);
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});
test('image repair pause stays visible without ever starting SKU',async t=>{
 const f=await run(t,'shop',{stopped:true});
 assert.equal(f.result.image_repair_stopped,true);assert.equal(f.result.image_repair.stop_status,'needs_login');
 assert.deepEqual(f.events,['open','goto',{closed:false,options:{keepPage:false}}]);
});

test('running shop waits at its frontier before guard and the next formal step, keeping images and SKU on demand',async t=>{
 const f=await run(t,'shop',{frontier:'progress'});
 assert.equal(f.result.status,'complete');assert.equal(f.result.sku_collection_mode,'on_demand');
 assert.deepEqual(f.events,['open','goto','capture','images',{wait:true,noProgressReads:1},'guard','step','images','image_repair','flush',{closed:true,options:{keepPage:false}}]);
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'frontier_waits.json'),'utf8')),{policy:'caller_frontier_wait_v1',waits:[{outcome:'progress_observed',noProgressReads:1}]});
 const progress=JSON.parse(await fs.readFile(path.join(f.root,'progress.json'),'utf8'));
 assert.equal(progress.stage,'capture_sealed');assert.equal(progress.cards,2);assert.equal(progress.capture_complete,true);
 assert.equal(progress.accepted_into_history,false,'browser capture cannot claim the Python release has committed');
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'mirrored_progress.json'),'utf8')),progress);
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});

test('frontier cancellation seals the original prefix without another guard, step or image read and keeps the page',async t=>{
 const f=await run(t,'shop',{frontier:'wait_cancel'});
 assert.equal(f.result.status,'partial');assert.deepEqual(f.result.reason,{code:'operator_cancelled_local_job'});
 assert.equal(f.result.entry_verified,false);assert.equal(f.result.sku_collection_mode,'on_demand');
 assert.deepEqual(f.events,['open','goto','capture','images',{wait:true,noProgressReads:1},{seal:'operator_cancelled_local_job'},'flush',{closed:false,options:{keepPage:false}}]);
 assert.equal(f.result.progress.stage,'collection_stopped');assert.equal(f.result.progress.cards,1);assert.equal(f.result.progress.accepted_into_history,false);assert.equal(f.result.screenshot.reason,'operator_cancelled');
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'frontier_waits.json'),'utf8')),{policy:'caller_frontier_wait_v1',waits:[{outcome:'cancelled',noProgressReads:1}]});
 assert.equal(f.events.filter(value=>value==='images').length,1);await assert.rejects(fs.stat(path.join(f.root,'image_repair.json')),error=>error.code==='ENOENT');
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});

test('cancel arriving during the formal guard stops before step, image repair or subsequent image collection',async t=>{
 const f=await run(t,'shop',{frontier:'guard_cancel'});
 assert.equal(f.result.status,'partial');assert.deepEqual(f.result.reason,{code:'operator_cancelled_local_job'});assert.equal(f.result.entry_verified,false);
 assert.deepEqual(f.events,['open','goto','capture','images',{wait:true,noProgressReads:1},'guard',{seal:'operator_cancelled_local_job'},'flush',{closed:false,options:{keepPage:false}}]);
 assert.equal(f.events.filter(value=>value==='images').length,1);assert.equal(await fs.readFile(path.join(f.root,'cancel.json'),'utf8'),JSON.stringify({reason:'SYNTHETIC cancel during guard'}));
 await assert.rejects(fs.stat(path.join(f.root,'image_repair.json')),error=>error.code==='ENOENT');
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});

test('two bounded frontier waits preserve 2000 cards and seal timeout before a third formal read or any later guard/images',async t=>{
 const f=await run(t,'shop',{frontier:'timeout'});
 assert.equal(f.result.status,'partial');assert.deepEqual(f.result.reason,{code:'storefront_load_timeout'});
 assert.deepEqual(f.result.session,{file:'snapshot.partial.json',status:'partial',cardCount:2000});
 assert.equal(f.result.progress.stage,'collection_stopped');assert.equal(f.result.progress.cards,2000);
 assert.equal(f.result.progress.business_saved_cards,0);assert.equal(f.result.progress.accepted_into_history,false);assert.equal(f.result.progress.capture_complete,false);
 assert.equal(f.result.entry_verified,false);assert.equal(f.result.sku_collection_mode,'on_demand');
 assert.deepEqual(f.events,['open','goto','capture','images',
  {wait:1,noProgressReads:1,exhausted:false,cancelled:false},'guard',{step:1,recovery:'bounded_frontier_reentry_v1'},'images',
  {wait:2,noProgressReads:2,exhausted:true,cancelled:false},{seal:'storefront_load_timeout'},
  'screenshot','flush',{closed:false,options:{keepPage:false,stopOwnedPage:{kind:'shop',reason:'storefront_load_timeout',sealed:true,sourceUrl:'https://example.invalid/shop',shopName:'SYNTHETIC'}}}]);
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'frontier_waits.json'),'utf8')),
  {policy:'caller_frontier_wait_v1',waits:[{outcome:'frontier_budget_remaining',elapsedMs:15000,frontierSpentMs:15000},
   {outcome:'frontier_budget_exhausted',elapsedMs:15000,frontierSpentMs:30000}]});
 const prefix=await fs.readFile(path.join(f.root,f.result.session.file),'utf8');
 assert.equal(prefix,f.historical['snapshot.partial.json']);assert.equal(JSON.parse(prefix).rows.length,2000);
 await assert.rejects(fs.stat(path.join(f.root,'image_repair.json')),error=>error.code==='ENOENT');
 assert.equal(f.events.filter(value=>value==='guard').length,1);assert.equal(f.events.filter(value=>value?.step).length,1);
 assert.equal(Object.hasOwn(f.result,'capture_lock_released'),false,'Only the Python lease receipt can claim release');
 assert.deepEqual(f.result.browser_cleanup,{status:'closed',reason:'sealed_storefront_load_timeout',page_id:777});
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});

test('cancellation wins over an exhausted frontier budget and performs no later browser read',async t=>{
 const f=await run(t,'shop',{frontier:'timeout_cancel'});
 assert.equal(f.result.status,'partial');assert.deepEqual(f.result.reason,{code:'operator_cancelled_local_job'});
 assert.equal(f.result.progress.cards,2000);assert.equal(f.result.progress.accepted_into_history,false);assert.equal(f.result.entry_verified,false);
 assert.deepEqual(f.events,['open','goto','capture','images',
  {wait:1,noProgressReads:1,exhausted:false,cancelled:false},'guard',{step:1,recovery:'bounded_frontier_reentry_v1'},'images',
  {wait:2,noProgressReads:2,exhausted:true,cancelled:true},{seal:'operator_cancelled_local_job'},
  'flush',{closed:false,options:{keepPage:false}}]);
 assert.equal(f.result.screenshot.reason,'operator_cancelled');
 assert.equal(await fs.readFile(path.join(f.root,'snapshot.partial.json'),'utf8'),f.historical['snapshot.partial.json']);
 assert.equal(JSON.parse(f.historical['snapshot.partial.json']).rows.length,2000);
 await assert.rejects(fs.stat(path.join(f.root,'image_repair.json')),error=>error.code==='ENOENT');
});

test('terminal frontier failure publishes the exact retained prefix before optional diagnostics and never claims business save',async t=>{
 const f=await run(t,'shop',{terminal:true});
 assert.equal(f.result.status,'manual_review');assert.equal(f.result.reason.code,'three_frontier_reads_without_ready_progress');
 assert.equal(f.result.session.status,'partial');assert.equal(f.result.session.cardCount,2000);
 assert.equal(f.result.progress.stage,'collection_stopped');assert.equal(f.result.progress.cards,2000);
 assert.equal(f.result.progress.recorded_cards,2000);assert.equal(f.result.progress.business_saved_cards,0);
 assert.equal(f.result.progress.capture_complete,false);assert.equal(f.result.progress.accepted_into_history,false);
 assert.equal(f.result.progress.terminal,true);assert.match(f.result.progress.phase,/原始记录已保留 2000 张.*未入库/);
 assert.deepEqual(f.events,['open','goto',{screenshot_stage:'collection_stopped',cards:2000},'flush',{closed:false,options:{keepPage:false,stopOwnedPage:{kind:'shop',reason:'three_frontier_reads_without_ready_progress',sealed:true,sourceUrl:'https://example.invalid/shop',shopName:'SYNTHETIC'}}}]);
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'progress.json'),'utf8')).cards,2000);
 assert.equal(await fs.readFile(path.join(f.root,'snapshot.json'),'utf8'),JSON.stringify({rows:[]}));
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});

for(const failure of ['screenshot','flush','close'])test(`optional ${failure} failure retains the terminal capture reason and preserved count`,async t=>{
 const f=await run(t,'shop',{terminal:true,optionalFailure:failure});
 assert.equal(f.result.status,'manual_review');assert.deepEqual(f.result.reason,{code:'three_frontier_reads_without_ready_progress',message:'SYNTHETIC'});
 assert.equal(f.result.progress.cards,2000);assert.equal(f.result.progress.stage,'collection_stopped');
 assert.equal(f.result.progress.accepted_into_history,false);assert.equal(f.result.entry_verified,false);
 if(failure==='screenshot')assert.equal(f.result.screenshot.error_type,'TypeError');
 if(failure==='flush')assert.equal(f.result.image_flush_error_type,'RangeError');
 if(failure==='close')assert.equal(f.result.browser_cleanup_error_type,'SyntaxError');
 assert.equal(f.events.filter(value=>value?.closed===false).length,1);
});

for(const failure of ['flush','close'])test(`completed raw scan with ${failure} failure remains sealed but cannot claim a successful release`,async t=>{
 const f=await run(t,'shop',{optionalFailure:failure});
 assert.equal(f.result.status,'manual_review');assert.equal(f.result.entry_verified,false);
 assert.equal(f.result.session.status,'complete');assert.equal(f.result.session.cardCount,1);
 assert.equal(f.result.progress.stage,'collection_stopped');assert.equal(f.result.progress.capture_complete,true);
 assert.equal(f.result.progress.cards,1);assert.equal(f.result.progress.business_saved_cards,0);assert.equal(f.result.progress.accepted_into_history,false);
 assert.match(f.result.progress.phase,/商品原始记录已封存 1 张.*未入库/);assert.doesNotMatch(f.result.progress.phase,/未完整采集/);
 assert.equal(f.result.reason,failure==='flush'?'image_cache_flush_failed':'browser_cleanup_requires_review');
});
test('explicit single SKU remains available and requests retention of its storefront page',async t=>{
 const f=await run(t,'sku');assert.equal(f.result.status,'complete');assert.deepEqual(f.events,['open','sku',{closed:true,options:{keepPage:true}}]);
 assert.equal(Object.hasOwn(f.openOptions,'freshOwnedPage'),false);
 const progress=JSON.parse(await fs.readFile(path.join(f.root,'progress.json'),'utf8'));
 assert.equal(progress.scrolls,19);assert.equal(progress.phase,'SYNTHETIC SKU');
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'mirrored_progress.json'),'utf8')),progress);
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});
test('explicit SKU batch uses its own request without shop handoff',async t=>{
 const f=await run(t,'sku_batch');assert.equal(f.result.status,'complete');
 assert.deepEqual(f.events,['open',{batch:true,reuse_shop:false},{closed:true,options:{keepPage:false}}]);
 assert.equal(f.openOptions.verifiedStorefrontUrl,'https://example.invalid/shop');assert.equal(Object.hasOwn(f.openOptions,'verifiedOriginalCard'),false);assert.equal(Object.hasOwn(f.openOptions,'publicProbe'),false);
 assert.equal(Object.hasOwn(f.openOptions,'freshOwnedPage'),false);
 const progress=JSON.parse(await fs.readFile(path.join(f.root,'progress.json'),'utf8'));
 assert.equal(progress.scrolls,19);assert.equal(progress.phase,'SYNTHETIC SKU batch');
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'mirrored_progress.json'),'utf8')),progress);
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'sku_1.json'),'utf8')),{observation_id:1,status:'complete'});
 for(const [name,bytes] of Object.entries(f.historical))assert.equal(await fs.readFile(path.join(f.root,name),'utf8'),bytes);
});
test('unknown task kind cannot fall back to shop collection',async t=>{
 const f=await run(t,'stale_automatic_sku');assert.equal(f.result.status,'manual_review');assert.deepEqual(f.events,[]);
});

const canonical='https://mobile.yangkeduo.com/mall_page.html?mall_sn=SYNTHETIC_VERIFIED_STORE';
const shortEntry='https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_SHARE';
const verifiedShop={shop_name:'SYNTHETIC VERIFIED SHOP',source_url:canonical};

test('shop sends the verified canonical identity separately from its ps entry without SKU original-card proof',async t=>{
 const f=await run(t,'shop',{requestOverrides:{shop:verifiedShop,entry_url:shortEntry,
  observation:{title:'STALE SKU CARD MUST NOT ENABLE RESUME',image_url:'https://img.pddpic.com/STALE.png'}}});
 assert.equal(f.result.status,'complete');assert.equal(f.openOptions.entryUrl,shortEntry);
 assert.equal(f.openOptions.verifiedStorefrontUrl,canonical);assert.equal(Object.hasOwn(f.openOptions,'verifiedOriginalCard'),false);
 assert.equal(f.openOptions.freshOwnedPage,true);
 assert.equal(f.gotoUrl,shortEntry,'even a selected existing tab must navigate the explicitly supplied shop entry');
 assert.deepEqual(JSON.parse(await fs.readFile(path.join(f.root,'required_storefront.json'),'utf8')),{shopName:verifiedShop.shop_name,sourceUrl:canonical,loginWait:true,requireSelected:true});
 assert.deepEqual(f.events,['open','goto',{closed:true,options:{keepPage:false}}]);
});

test('single SKU keeps canonical identity and exact original-card proof when entry is a ps share',async t=>{
 const observation={title:'SYNTHETIC ORIGINAL CARD',image_url:'https://img.pddpic.com/SYNTHETIC_ORIGINAL.png'};
 const f=await run(t,'sku',{requestOverrides:{shop:verifiedShop,entry_url:shortEntry,observation}});
 assert.equal(f.result.status,'complete');assert.equal(f.openOptions.entryUrl,shortEntry);assert.equal(f.openOptions.verifiedStorefrontUrl,canonical);
 assert.deepEqual(f.openOptions.verifiedOriginalCard,{title:observation.title,image:observation.image_url,shopName:verifiedShop.shop_name});
 assert.equal(f.gotoUrl,null,'entry must leave the single-SKU locator in charge of its own page preparation');
 assert.deepEqual(f.events,['open','sku',{closed:true,options:{keepPage:true}}]);
});

test('explicit SKU batch receives the verified canonical for a ps share but never single-card or public-probe authority',async t=>{
 const f=await run(t,'sku_batch',{requestOverrides:{shop:verifiedShop,entry_url:shortEntry,observation:{title:'IGNORED OLD CARD',image_url:'https://img.pddpic.com/OLD.png'}}});
 assert.equal(f.openOptions.entryUrl,shortEntry);assert.equal(f.openOptions.verifiedStorefrontUrl,canonical);
 assert.equal(Object.hasOwn(f.openOptions,'verifiedOriginalCard'),false);assert.equal(Object.hasOwn(f.openOptions,'publicProbe'),false);
 assert.equal(f.result.status,'complete');assert.equal(f.gotoUrl,null);
});

test('only explicit public inspection opts into share resolution and never claims website collection or shop identity',async t=>{
 const f=await run(t,'probe',{requestOverrides:{shop:undefined,entry_url:shortEntry}});
 assert.equal(f.openOptions.publicProbe,true);assert.equal(f.openOptions.entryUrl,shortEntry);
 assert.equal(Object.hasOwn(f.openOptions,'freshOwnedPage'),false);
 assert.equal(Object.hasOwn(f.openOptions,'verifiedStorefrontUrl'),false);assert.equal(Object.hasOwn(f.openOptions,'verifiedOriginalCard'),false);
 assert.equal(f.result.status,'complete');assert.equal(f.result.website_collection_performed,false);assert.equal(f.result.website_page_read_performed,true);
 assert.equal(Object.hasOwn(f.result,'entry_verified'),false);assert.deepEqual(f.events,['open','goto',{closed:false,options:{keepPage:false}}]);
});

test('explicit storefront verification writes complete DOM intake and the same public page URL without screenshots',async t=>{
 const f=await run(t,'probe',{requestOverrides:{shop:undefined,entry_url:shortEntry,verify_storefront:true}});
 assert.equal(f.result.status,'complete');assert.equal(f.result.intakeEvidence.userShareUrl,shortEntry);
 const page=JSON.parse(await fs.readFile(path.join(f.root,'public_page.json'),'utf8'));
 assert.equal(page.url,f.result.intakeEvidence.sourceUrl);assert.equal(page.title,f.result.intakeEvidence.shopName);
 assert.equal(f.result.website_collection_performed,false);assert.equal(f.result.website_page_read_performed,true);
 assert.deepEqual(f.events,['open','intake','goto',{closed:true,options:{keepPage:true}}]);
 assert.equal(f.openOptions.publicProbe,true);assert.equal(Object.hasOwn(f.openOptions,'verifiedStorefrontUrl'),false);
});
test('failed storefront verification preserves the failure without a screenshot or success page receipt',async t=>{
 const f=await run(t,'probe',{intakeFailure:true,requestOverrides:{shop:undefined,entry_url:shortEntry,verify_storefront:true}});
 assert.equal(f.result.status,'manual_review');assert.equal(Object.hasOwn(f.result,'intakeEvidence'),false);
 assert.deepEqual(f.events,['open','intake','goto',{closed:false,options:{keepPage:true}}]);
 await assert.rejects(fs.stat(path.join(f.root,'public_page.json')),error=>error.code==='ENOENT');
});
test('a truthy string does not change an ordinary public probe into storefront verification',async t=>{
 const f=await run(t,'probe',{requestOverrides:{shop:undefined,entry_url:shortEntry,verify_storefront:'true'}});
 assert.equal(f.result.status,'complete');assert.equal(Object.hasOwn(f.result,'intakeEvidence'),false);
 assert.deepEqual(f.events,['open','goto',{closed:false,options:{keepPage:false}}]);
});
