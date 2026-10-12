import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as requestModel from '../src/content/dashboard/collection-request.js';
import * as progressModel from '../src/content/dashboard/collection-progress.js';
import * as skuModel from '../src/content/dashboard/sku-model.js';
import {dataUpdateTime} from '../src/content/dashboard/data-time.js';
const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const sources=Object.fromEntries(['CollectionControls','AgentCollectionShortcut'].map(name=>[name,compiler.transform(fs.readFileSync(path.join(project,`dashboard/src/content/dashboard/${name}.jsx`),'utf8'),{commonjs:true})]));
const shopId='shop_'+'1'.repeat(24),otherShop='shop_'+'2'.repeat(24),jobId='collect_'+'3'.repeat(32);
const failed=(patch={})=>({id:jobId,shop_id:shopId,kind:'shop',browser_mode:'local_chrome',status:'manual_review',reason:'capture_lock_held',progress:{cards:20,terminal:true,capture_complete:false,accepted_into_history:false},...patch});
const status=(job=failed())=>({shop_id:job.shop_id,browser_mode:'local_chrome',local_worker_available:true,latest_job:job,jobs:[job]});
const recovery=(state,patch={})=>({status:state,shop_id:shopId,id:jobId,message:state==='released'?'原采集占用已解除，记录保留；请点击开始采集。':state==='pending'?'已请求原任务停止，正在核对占用。':'原占用包含完整数据，需按原流程继续保存。',manual_recovery:{status:state,shop_id:shopId,job_id:jobId,message:state==='released'?'原采集占用已解除，记录保留；请点击开始采集。':state==='pending'?'已请求原任务停止，正在核对占用。':'原占用包含完整数据，需按原流程继续保存。',...patch}});
const response=(data,httpStatus=200)=>({ok:httpStatus>=200&&httpStatus<300,status:httpStatus,json:async()=>structuredClone(data)});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&text(node)===label);

// Execute the authored JSX, its real hooks and transport model using bounded,
// synthetic HTTP responses. No project worker, browser or store is touched.
function harness(component,options={}){
 let cursor=0,timer=0,props={shopId,shopName:'SYNTHETIC SHOP',queries:{runs:{rows:[{shop_id:shopId,run_id:'run-a'},{shop_id:otherShop,run_id:'run-b'}]},competitor_shops:{rows:[{shop_id:shopId},{shop_id:otherShop}]},competitor_targets:{rows:[]}}};
 const states=[],effects=[],requests=[],intervals=new Map();
 const react={useState(initial){const i=cursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},useRef(initial){const i=cursor++;return states[i]??(states[i]={current:initial});},useEffect(effect,deps){const i=cursor++,previous=states[i];if(!previous||deps.length!==previous.deps.length||deps.some((value,index)=>value!==previous.deps[index])){states[i]={deps:[...deps],cleanup:previous?.cleanup};effects.push(()=>{states[i].cleanup?.();states[i].cleanup=effect();});}}};
 const jsx=(type,props,key)=>({type,props,key});
 const context={exports:{},module:{exports:{}},require:id=>id.endsWith('business-presentation.js')?businessPresentation:id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id.endsWith('collection-request.js')?{...requestModel,readCollectionJson:(fetcher,url,init)=>requestModel.readCollectionJson(fetcher,url,init,options.timeoutMs??1000)}:id.endsWith('collection-progress.js')?progressModel:id.endsWith('sku-model.js')?skuModel:id.endsWith('data-time.js')?{dataUpdateTime}:{},fetch:async(url,init={})=>{requests.push({url,init});if(options.fetch)return options.fetch(url,init);assert.notEqual(init.method,'POST','initial rendering must not mutate');return response(options.data||status());},setInterval:fn=>{intervals.set(++timer,fn);return timer;},clearInterval:id=>intervals.delete(id),window:{location:{reload(){}}},navigator:{},AbortController,encodeURIComponent,Date,Number,Math,Boolean,Array,Object,Set};
 context.module.exports=context.exports;vm.runInNewContext(`(function(exports,module,require){${sources.CollectionControls}\n})(exports,module,require)`,context);const controls=context.exports;
 if(component==='AgentCollectionShortcut'){context.exports={};context.module.exports=context.exports;const required=context.require;context.require=id=>id.endsWith('CollectionControls.jsx')?controls:required(id);vm.runInNewContext(`(function(exports,module,require){${sources.AgentCollectionShortcut}\n})(exports,module,require)`,context);}
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(item=>collect(item,nodes));if(!node||typeof node!=='object')return;if(typeof node.type==='function')return collect(node.type(node.props),nodes);nodes.push(node);collect(node.props?.children,nodes);};
 const render=()=>{cursor=0;const nodes=[];collect(context.exports[component](props),nodes);effects.splice(0).forEach(effect=>effect());return nodes;};
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 return {requests,render,flush,setProps(value){props={...props,...value};},async mount(){render();await flush();return render();},poll(){for(const callback of intervals.values())callback();},dispose(){for(const state of states)state?.cleanup?.();intervals.clear();}};
}
const components=['CollectionControl','AgentCollectionShortcut'];
const start=(nodes,component)=>nodes.find(node=>node.props?.className===(component==='CollectionControl'?'collection-start':'pdd-agent-capture-start'));
const posts=h=>h.requests.filter(request=>request.init.method==='POST');

const otherJob='collect_'+'6'.repeat(32);
const lock=(patch={})=>({status:'held',owner_shop_id:otherShop,owner_shop_name:'SYNTHETIC 占用店',owner_job_id:otherJob,owner_job_status:'failed',...patch});
const withLock=(job,captureLock)=>({...status(job),capture_lock:captureLock});
const priorStopped=()=>failed({reason:'storefront_load_timeout',capture_lock_released:true,progress:{cards:2000,terminal:true,capture_complete:false,accepted_into_history:false}});
const ownerLink=nodes=>nodes.find(node=>node.type==='a'&&text(node).includes('SYNTHETIC 占用店'));

test('initial foreign ownership blocks both entries without creating a denied local task or a foreign recovery',async()=>{
 for(const component of components){const old=priorStopped(),data=withLock(old,lock()),h=harness(component,{data});try{
  const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,true);assert.equal(button(nodes,'处理异常'),undefined);assert.equal(button(nodes,'继续保存已采集数据'),undefined);
  assert.match(text(nodes),/其他店铺占用采集资源/);assert.match(text(nodes),/SYNTHETIC 占用店/);assert.doesNotMatch(text(nodes),/上次采集尚未释放|本店原任务仍占用/);
  assert.equal(ownerLink(nodes).props.href,`?pdd_view=warehouse&view=1&tab=dashboard&pdd_shop=${otherShop}#collection-control-${otherShop}`);
  assert.ok(button(nodes,'刷新进度'));await start(nodes,component).props.onClick();h.poll();await h.flush();assert.equal(posts(h).length,0);
  assert.equal(data.latest_job,old);assert.equal(data.jobs.length,1);assert.equal(data.latest_job.capture_lock_released,true);assert.match(text(nodes),/2000/);
 }finally{h.dispose();}}
});

test('foreign global ownership suppresses historical local release and save capabilities',async()=>{
 for(const component of components)for(const old of [failed(),resumable(),resumable({status:'complete'})]){const h=harness(component,{data:withLock(old,lock())});try{
  const nodes=await h.mount();assert.equal(button(nodes,'处理异常'),undefined);assert.equal(button(nodes,'继续保存已采集数据'),undefined);assert.equal(start(nodes,component).props.disabled,true);assert.ok(ownerLink(nodes));assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('free current resource does not let a historical denied task or foreign recovery receipt block start forever',async()=>{
 for(const component of components)for(const original of [failed(),failed({manual_recovery:recovery('blocked',{reason_code:'another_shop_owns_capture',blocking_shop_id:otherShop,blocking_shop_name:'SYNTHETIC 占用店'}).manual_recovery}),failed({reason:'local_worker_failed_requires_review',manual_recovery:recovery('blocked',{reason_code:'another_shop_owns_capture',blocking_shop_id:otherShop}).manual_recovery})]){const data=withLock(original,{status:'free'}),h=harness(component,{data});try{
  const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,false);assert.equal(button(nodes,'处理异常'),undefined);assert.equal(ownerLink(nodes),undefined);assert.doesNotMatch(text(nodes),/上次采集尚未释放|其他店铺占用采集资源/);
  if(original.manual_recovery){assert.match(text(nodes),/上次异常处理记录/);assert.doesNotMatch(text(nodes),/占用需要进一步处理/);}
  assert.equal(original.status,'manual_review');assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('a fresh free projection keeps unrelated pending publication recovery blocked',async()=>{
 for(const component of components){const original=failed({reason:'local_worker_failed_requires_review',manual_recovery:recovery('pending',{reason_code:'original_save_pending'}).manual_recovery}),h=harness(component,{data:withLock(original,{status:'free'})});try{
  const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,true);assert.match(text(nodes),/正在处理采集异常/);assert.equal(button(nodes,'处理异常'),undefined);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('unknown or malformed current ownership never offers an arbitrary link or a mutation',async()=>{
 const values=[{status:'unknown'},null,[],{},lock({owner_shop_id:'javascript:alert(1)'}),lock({owner_job_id:'collect_other'}),lock({owner_shop_id:{value:otherShop}}),lock({owner_job_id:5})];
 for(const component of components)for(const value of values){const h=harness(component,{data:withLock(failed(),value)});try{
  const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,true);assert.equal(button(nodes,'处理异常'),undefined);assert.equal(button(nodes,'继续保存已采集数据'),undefined);assert.equal(ownerLink(nodes),undefined);
  assert.match(text(nodes),/采集资源状态待核实/);assert.ok(button(nodes,'刷新进度'));await start(nodes,component).props.onClick();assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('same-shop held ownership only enables recovery for the exact current terminal job',async()=>{
 for(const component of components){let data=withLock(failed({reason:'local_worker_failed_requires_review',lock_release_requires_review:true}),lock({owner_shop_id:shopId,owner_job_id:jobId}));const h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST'){assert.equal(url,'/__pdd_collection_recover');data=withLock(failed({capture_lock_released:true,manual_recovery:recovery('released').manual_recovery}),{status:'free'});return response(recovery('released'));}return response(data);}});try{
  const nodes=await h.mount();assert.ok(button(nodes,'处理异常'));assert.equal(start(nodes,component).props.disabled,true);assert.match(text(nodes),/本店原任务仍占用采集资源/);
  await button(nodes,'处理异常').props.onClick();await h.flush();assert.deepEqual(JSON.parse(posts(h)[0].init.body),{shop_id:shopId,id:jobId});assert.equal(posts(h).length,1);assert.equal(start(h.render(),component).props.disabled,false);
 }finally{h.dispose();}}
 for(const component of components){const h=harness(component,{data:withLock(failed(),lock({owner_shop_id:shopId,owner_job_id:otherJob}))});try{const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,true);assert.equal(button(nodes,'处理异常'),undefined);assert.equal(posts(h).length,0);assert.ok(button(nodes,'刷新进度'));}finally{h.dispose();}}
});

test('own live Chrome collection keeps normal progress and cannot expose manual lock recovery',async()=>{
 for(const component of components){const job=failed({status:'running',reason:null,progress:{cards:140,stage:'reading',phase:'SYNTHETIC 读取中'}}),h=harness(component,{data:withLock(job,lock({owner_shop_id:shopId,owner_job_id:jobId,owner_job_status:'running'}))});try{
  const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,true);assert.equal(button(nodes,'处理异常'),undefined);assert.doesNotMatch(text(nodes),/本店原任务仍占用采集资源|其他店铺占用采集资源|采集资源状态待核实/);assert.match(text(nodes),/140/);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('refresh from held foreign to free removes its link and allows an explicit new start without posting',async()=>{
 for(const component of components){let data=withLock(priorStopped(),lock()),h=harness(component,{fetch:async(_,init)=>{assert.notEqual(init.method,'POST');return response(data);}});try{
  assert.ok(ownerLink(await h.mount()));data=withLock(priorStopped(),{status:'free'});await button(h.render(),'刷新进度').props.onClick();await h.flush();const nodes=h.render();assert.equal(ownerLink(nodes),undefined);assert.equal(start(nodes,component).props.disabled,false);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('navigation to the owner shop binds its explicit recovery to that shop and its exact job',async()=>{
 for(const component of components){let currentOwner=lock(),h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST'){assert.equal(url,'/__pdd_collection_recover');const result={...recovery('released'),shop_id:otherShop,id:otherJob,manual_recovery:{...recovery('released').manual_recovery,shop_id:otherShop,job_id:otherJob}};currentOwner={status:'free'};return response(result);}const selected=new URL(url,'http://localhost').searchParams.get('shop_id');return response(withLock(selected===shopId?priorStopped():failed({id:otherJob,shop_id:otherShop}),currentOwner));}});try{
  await h.mount();h.setProps({shopId:otherShop});h.render();await h.flush();const nodes=h.render();assert.equal(ownerLink(nodes),undefined);assert.ok(button(nodes,'处理异常'));assert.equal(posts(h).length,0);
  await button(nodes,'处理异常').props.onClick();await h.flush();assert.equal(posts(h).length,1);assert.deepEqual(JSON.parse(posts(h)[0].init.body),{shop_id:otherShop,id:otherJob});assert.equal(start(h.render(),component).props.disabled,false);
 }finally{h.dispose();}}
});

test('the shortcut recheck observes a new global owner and does not send its previously enabled start',async()=>{
 let data=withLock(priorStopped(),{status:'free'}),h=harness('AgentCollectionShortcut',{fetch:async(_,init)=>{assert.notEqual(init.method,'POST');return response(data);}});try{
  const nodes=await h.mount();assert.equal(start(nodes,'AgentCollectionShortcut').props.disabled,false);data=withLock(priorStopped(),lock());
  await start(nodes,'AgentCollectionShortcut').props.onClick();await h.flush();assert.equal(posts(h).length,0);assert.equal(start(h.render(),'AgentCollectionShortcut').props.disabled,true);assert.ok(ownerLink(h.render()));
 }finally{h.dispose();}
});

test('old-shop delayed ownership results cannot leak a navigation link into the newly selected shop',async()=>{
 for(const component of components){let finish;const h=harness(component,{fetch:async(url,init)=>{assert.notEqual(init.method,'POST');const selected=new URL(url,'http://localhost').searchParams.get('shop_id');if(selected===shopId)return new Promise(resolve=>finish=resolve);return response(withLock(failed({shop_id:otherShop,reason:'storefront_load_timeout',capture_lock_released:true}),{status:'free'}));}});try{
  h.render();h.setProps({shopId:otherShop});h.render();await h.flush();finish(response(withLock(failed(),lock())));await h.flush();const nodes=h.render();assert.equal(ownerLink(nodes),undefined);assert.doesNotMatch(text(nodes),/其他店铺占用采集资源/);assert.equal(start(nodes,component).props.disabled,false);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('a status read failure removes the stale owner navigation and keeps only unknown status refresh',async()=>{
 for(const component of components){let unavailable=false,h=harness(component,{fetch:async(_,init)=>{assert.notEqual(init.method,'POST');if(unavailable)throw new Error('SYNTHETIC 状态读取失败');return response(withLock(priorStopped(),lock()));}});try{
  assert.ok(ownerLink(await h.mount()));unavailable=true;h.poll();await h.flush();const nodes=h.render();assert.equal(ownerLink(nodes),undefined);assert.match(text(nodes),/采集资源状态待核实/);assert.equal(start(nodes,component).props.disabled,true);assert.ok(button(nodes,'刷新进度'));assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('current foreign or unknown ownership removes conflicting navigation from a historical recovery receipt',async()=>{
 const thirdShop='shop_'+'7'.repeat(24),thirdJob='collect_'+'8'.repeat(32);
 for(const component of components)for(const current of [lock({owner_shop_id:thirdShop,owner_job_id:thirdJob,owner_shop_name:'SYNTHETIC 新占用店'}),{status:'unknown'}]){const prior=failed({manual_recovery:recovery('blocked',{reason_code:'another_shop_owns_capture',blocking_shop_id:otherShop,blocking_shop_name:'SYNTHETIC 旧占用店'}).manual_recovery}),h=harness(component,{data:withLock(prior,current)});try{
  const nodes=await h.mount(),links=nodes.filter(node=>node.type==='a'&&String(node.props.href||'').includes('#collection-control-'));
  assert.match(text(nodes),/上次异常处理记录/);assert.equal(links.some(node=>node.props.href.includes(otherShop)),false);assert.equal(links.length,current.status==='held'?1:0);if(links.length)assert.equal(links[0].props.href,`?pdd_view=warehouse&view=1&tab=dashboard&pdd_shop=${thirdShop}#collection-control-${thirdShop}`);
  assert.equal(start(nodes,component).props.disabled,true);assert.equal(button(nodes,'处理异常'),undefined);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('a same-shop denied request can explicitly recover its different stopped owner through the original scoped contract',async()=>{
 for(const component of components){const denied=failed({progress:{},capture_job_id:null});let data=withLock(denied,lock({owner_shop_id:shopId,owner_job_id:otherJob}));const result=recovery('released',{owner_job_id:otherJob});const h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST'){assert.equal(url,'/__pdd_collection_recover');assert.deepEqual(JSON.parse(init.body),{shop_id:shopId,id:jobId});data=withLock({...denied,capture_lock_released:true,manual_recovery:result.manual_recovery},{status:'free'});return response(result);}return response(data);}});try{
  const nodes=await h.mount();assert.ok(button(nodes,'处理异常'));assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);
  await button(nodes,'处理异常').props.onClick();await h.flush();assert.equal(posts(h).length,1);assert.equal(start(h.render(),component).props.disabled,false);assert.equal(denied.id,jobId);assert.equal(denied.reason,'capture_lock_held');assert.equal(denied.capture_job_id,null);
 }finally{h.dispose();}}
});

test('the denied-request exception rejects foreign or unknown owners and any captured or read evidence',async()=>{
 const cases=[
  {current:lock(),patch:{progress:{}}},{current:{status:'unknown'},patch:{progress:{}}},
  ...[{capture_job_id:'capture_'+'9'.repeat(32)},{result:{capture_job_id:'capture_'+'9'.repeat(32)}},{progress:{cards:1}},{progress:{cards:0,recorded_cards:1}},{session:{cardCount:1}},{gate:{captured_card_count:1}},{progress:{capture_complete:true}},{progress:{accepted_into_history:true}},{reason:'local_worker_failed_requires_review',lock_release_requires_review:true}].map(patch=>({current:lock({owner_shop_id:shopId}),patch:{progress:{},...patch}})),
  ...['queued','running','validating','host_claiming','awaiting_browser','unknown',''].map(owner_job_status=>({current:lock({owner_shop_id:shopId,owner_job_status}),patch:{progress:{}}}))
 ];
 for(const component of components)for(const {current,patch} of cases){const h=harness(component,{data:withLock(failed(patch),current)});try{const nodes=await h.mount();assert.equal(button(nodes,'处理异常'),undefined);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('a held live owner cannot be released even when the displayed terminal job id matches',async()=>{
 for(const component of components){const h=harness(component,{data:withLock(failed({progress:{}}),lock({owner_shop_id:shopId,owner_job_id:jobId,owner_job_status:'running'}))});try{const nodes=await h.mount();assert.equal(button(nodes,'处理异常'),undefined);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('an independent exception child keeps the original image failure visible without a collection animation or false completion',async()=>{
 for(const component of components){const childId='collect_'+'a'.repeat(32),original=failed({status:'failed',reason:'local_worker_failed_requires_review',capture_job_id:'capture_'+'b'.repeat(32),lock_release_requires_review:true,progress:{cards:1439,stage:'image_validation',terminal:true,capture_complete:true,accepted_into_history:false}}),child={id:childId,shop_id:shopId,kind:'shop',trigger:'capture_exception_recovery',recovery_of:jobId,status:'running',progress:{stage:'exception_review',phase:'正在核对封存和入库状态'}};
  const pending={...recovery('pending',{reason_code:'capture_exception_review_queued',recovery_job_id:childId,message:'正在核对封存和入库状态，尚未确认解除占用。'})},released=recovery('released',{reason_code:'capture_exception_review_released',message:'占用已解除，完整封存尚未入库。',recovery_job_id:childId});
  let data={...withLock({...original,manual_recovery:pending.manual_recovery},lock({owner_shop_id:shopId,owner_job_id:jobId})),recovery_job:child};const h=harness(component,{fetch:async(_,init)=>{assert.notEqual(init.method,'POST');return response(data);}});try{
   const nodes=await h.mount();assert.equal(start(nodes,component).props.disabled,true);assert.equal(button(nodes,'正在处理异常…').props.disabled,true);assert.match(text(nodes),/正在处理采集异常/);assert.match(text(nodes),/正在核对封存和入库状态/);assert.ok(button(nodes,'刷新进度'));assert.equal(nodes.some(node=>node.props?.role==='progressbar'),false);assert.doesNotMatch(text(nodes),/读取商品进行中|采集中|等待采集器启动|正在安全停止原任务|最近一次采集已完成/);assert.equal(nodes.filter(node=>node.type==='li'&&text(node).includes('本轮完成')).every(node=>node.props.className==='collection-process-pending'),true);
   assert.equal(data.latest_job.id,jobId);assert.equal(data.latest_job.status,'failed');assert.equal(data.jobs.length,1);assert.equal(posts(h).length,0);
   data={...withLock({...original,capture_lock_released:true,manual_recovery:released.manual_recovery},{status:'free'}),recovery_job:{...child,status:'complete'}};h.poll();await h.flush();const after=h.render();assert.equal(start(after,component).props.disabled,false);assert.equal(button(after,'处理异常'),undefined);assert.match(text(after),/异常处理完成/);assert.match(text(after),/完整封存尚未入库/);assert.equal(after.some(node=>node.props?.role==='progressbar'),false);assert.doesNotMatch(text(after),/最近一次采集已完成|本店采集完成|采集中/);assert.equal(after.filter(node=>node.type==='li'&&text(node).includes('本轮完成')).every(node=>node.props.className==='collection-process-pending'),true);assert.equal(data.latest_job.status,'failed');assert.equal(data.latest_job.reason,'local_worker_failed_requires_review');assert.equal(data.latest_job.capture_job_id,original.capture_job_id);assert.equal(posts(h).length,0);
  }finally{h.dispose();}
 }
 const fallback=progressModel.collectionManualRecovery(failed({manual_recovery:{...recovery('pending').manual_recovery,message:undefined}}));assert.match(fallback.message,/正在核对原任务和采集占用/);assert.doesNotMatch(fallback.message,/已请求.*停止/);
});

test('both controls expose the same scoped manual entry and release never starts another capture',async()=>{
 compiler.parseCss(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/collection-controls.css'),'utf8'));
 for(const component of components){let data=status();const result=recovery('released');const h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST'){assert.equal(url,'/__pdd_collection_recover');data=status(failed({capture_lock_released:true,manual_recovery:result.manual_recovery}));return response(result);}return response(data);}});try{
  const nodes=await h.mount();assert.ok(button(nodes,'处理异常'));assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);
  await button(nodes,'处理异常').props.onClick();await h.flush();const updated=h.render();assert.equal(posts(h).length,1);assert.deepEqual(JSON.parse(posts(h)[0].init.body),{shop_id:shopId,id:jobId});
  assert.match(text(updated),/异常处理完成/);assert.match(text(updated),/原采集占用已解除/);assert.equal(start(updated,component).props.disabled,false);assert.equal(button(updated,'处理异常'),undefined);assert.equal(button(updated,'刷新进度').props.disabled,false);assert.doesNotMatch(text(updated),/最近一次采集已完成|本店采集完成|等待采集器启动/);
  assert.equal(data.latest_job.status,'manual_review');assert.equal(data.latest_job.reason,'capture_lock_held');
 }finally{h.dispose();}}
});

test('duplicate clicks submit once; pending recovery keeps start disabled and allows only status refresh',async()=>{
 for(const component of components){let data=status(),finish;const result=recovery('pending');const h=harness(component,{fetch:async(_,init)=>{if(init.method==='POST'){await new Promise(resolve=>finish=resolve);data=status(failed({manual_recovery:result.manual_recovery}));return response(result);}return response(data);}});try{
  const nodes=await h.mount(),handler=button(nodes,'处理异常').props.onClick;const pending=handler();await h.flush();await handler();assert.equal(posts(h).length,1);assert.equal(start(h.render(),component).props.disabled,true);
  finish();await pending;await h.flush();const updated=h.render();assert.match(text(updated),/正在处理采集异常/);assert.equal(button(updated,'正在处理异常…').props.disabled,true);assert.equal(start(updated,component).props.disabled,true);assert.equal(button(updated,'刷新进度').props.disabled,false);
  await button(updated,'正在处理异常…').props.onClick();h.poll();await h.flush();assert.equal(posts(h).length,1);assert.doesNotMatch(text(h.render()),/异常处理完成|本店采集完成/);
 }finally{h.dispose();}}
});

test('a verified cross-shop blocker offers a deliberate navigation link without stopping that shop',async()=>{
 for(const component of components){let data=status();const result=recovery('blocked',{blocking_shop_id:otherShop,blocking_shop_name:'SYNTHETIC 占用店'});const h=harness(component,{fetch:async(_,init)=>{if(init.method==='POST'){data=status(failed({manual_recovery:result.manual_recovery}));return response(result);}return response(data);}});try{
  await button(await h.mount(),'处理异常').props.onClick();await h.flush();const nodes=h.render(),link=nodes.find(node=>node.type==='a'&&text(node).includes('SYNTHETIC 占用店'));
  assert.ok(link);assert.equal(link.props.href,`?pdd_view=warehouse&view=1&tab=dashboard&pdd_shop=${otherShop}#collection-control-${otherShop}`);assert.match(text(nodes),/完整数据.*继续保存/);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,1);assert.equal(JSON.parse(posts(h)[0].init.body).shop_id,shopId);assert.doesNotMatch(text(nodes),/异常处理完成|本店采集完成/);
 }finally{h.dispose();}}
});

test('foreign or malformed recovery results remain unknown and never enable a new capture',async()=>{
 for(const component of components)for(const patch of [{shop_id:otherShop},{id:'collect_other'}, {status:'released',manual_recovery:{status:'released',shop_id:otherShop,job_id:jobId}}]){const result={...recovery('released'),...patch},h=harness(component,{fetch:async(_,init)=>response(init.method==='POST'?result:status())});try{
  await button(await h.mount(),'处理异常').props.onClick();await h.flush();const nodes=h.render();assert.match(text(nodes),/异常处理结果与本店本轮任务不符/);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,1);assert.ok(button(nodes,'刷新进度'));assert.doesNotMatch(text(nodes),/异常处理完成|原采集占用已解除/);
 }finally{h.dispose();}}
});

test('an unconfirmed recovery POST times out, stops its busy indicator and does not retry automatically',async()=>{
 for(const component of components){const h=harness(component,{timeoutMs:10,fetch:async(_,init)=>init.method==='POST'?new Promise(()=>{}):response(status())});try{
  await button(await h.mount(),'处理异常').props.onClick();await h.flush();const nodes=h.render();assert.match(text(nodes),/提交结果尚未确认/);assert.equal(start(nodes,component).props.disabled,true);assert.ok(button(nodes,'刷新进度'));assert.equal(button(nodes,'处理异常').props.disabled,true);assert.equal(posts(h).length,1);h.poll();await h.flush();assert.equal(posts(h).length,1);assert.doesNotMatch(text(h.render()),/异常处理完成|本店采集完成/);
 }finally{h.dispose();}}
});

test('switching shops discards an old recovery response and never submits a new-shop recovery',async()=>{
 for(const component of components){let finish;const h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST')return new Promise(resolve=>finish=resolve);const selected=new URL(url,'http://localhost').searchParams.get('shop_id');return response(status(selected===shopId?failed():failed({shop_id:otherShop,status:'complete',reason:null,dashboard_built:false})));}});try{
  const pending=button(await h.mount(),'处理异常').props.onClick();await h.flush();h.setProps({shopId:otherShop});h.render();await h.flush();finish(response(recovery('released')));await pending;await h.flush();
  const nodes=h.render();assert.doesNotMatch(text(nodes),/异常处理完成|原采集占用已解除/);assert.equal(posts(h).length,1);assert.deepEqual(JSON.parse(posts(h)[0].init.body),{shop_id:shopId,id:jobId});assert.equal(button(nodes,'处理异常'),undefined);
 }finally{h.dispose();}}
});

test('normal active collection, login wait and complete pending-save tasks never expose lock release',async()=>{
 for(const component of components)for(const job of [failed({status:'running',reason:null,capture_lock_released:false}),failed({status:'running',reason:null,progress:{stage:'waiting_login',login_wait_seconds:15,login_timeout_seconds:600}}),failed({status:'complete',capture_lock_released:false,dashboard_built:false})]){const h=harness(component,{data:status(job)});try{const nodes=await h.mount();assert.equal(button(nodes,'处理异常'),undefined);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('an active same-shop SKU task suppresses a historical shop failure recovery control',async()=>{
 for(const component of components){const old=resumable(),live=failed({id:'collect_'+'9'.repeat(32),kind:'sku',status:'running',reason:null,progress:{stage:'sku',phase:'SYNTHETIC 正在读取规格'}}),h=harness(component,{data:{...status(old),jobs:[live,old]}});try{const nodes=await h.mount();assert.equal(button(nodes,'处理异常'),undefined);assert.equal(button(nodes,'继续保存已采集数据'),undefined);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('the first worker failure with unresolved release review exposes recovery without another failed start',async()=>{
 for(const component of components)for(const patch of [{lock_release_requires_review:true},{result:{lock_release_requires_review:true}}]){const original=failed({reason:'local_worker_failed_requires_review',...patch}),h=harness(component,{data:status(original)});try{
  const nodes=await h.mount();assert.ok(button(nodes,'处理异常'));assert.equal(button(nodes,'处理异常').props.disabled,false);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);assert.doesNotMatch(text(nodes),/异常处理完成|本店采集完成/);
 }finally{h.dispose();}}
});

test('release-review eligibility keeps strict booleans, released, live-login and accepted guards',async()=>{
 const base={reason:'local_worker_failed_requires_review',lock_release_requires_review:true};
 for(const component of components)for(const patch of [{lock_release_requires_review:'true'},{capture_lock_released:true},{capture_lock_released:true,result:{capture_lock_released:false}},{status:'running'},{status:'running',progress:{stage:'waiting_login',login_wait_seconds:20,login_timeout_seconds:600}},{accepted_into_history:true},{progress:{accepted_into_history:true}},{receipt:{ok:true,status:'finished',shop_id:shopId,snapshot_status:'complete',new_run:{status:'complete'}}}]){const h=harness(component,{data:status(failed({...base,...patch}))});try{const nodes=await h.mount();assert.equal(button(nodes,'处理异常'),undefined);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('manual result metadata cannot use another shop, another job or an arbitrary navigation target',()=>{
 assert.equal(progressModel.collectionManualRecovery(failed({manual_recovery:recovery('released',{shop_id:otherShop}).manual_recovery})),null);
 assert.equal(progressModel.collectionManualRecovery(failed({manual_recovery:recovery('released',{job_id:'collect_other'}).manual_recovery})),null);
 const safe=progressModel.collectionManualRecovery(failed({manual_recovery:recovery('blocked',{blocking_shop_id:'javascript:alert(1)'}).manual_recovery}));assert.equal(safe.blocking_shop_id,null);
});

const resumable=patch=>failed({manual_recovery:recovery('blocked',{resume_save:{available:true,shop_id:shopId,job_id:jobId}}).manual_recovery,...patch});
const resumedJob=patch=>failed({id:'collect_'+'4'.repeat(32),status:'queued',reason:null,trigger:'publication_recovery',recovery_of:jobId,original_job_id:jobId,progress:{cards:20,stage:'release_preparation'},...patch});
test('exact save capability exposes a separate explicit save button without a browser restart',async()=>{
 for(const component of components)for(const original of [resumable(),resumable({status:'complete'})]){const next=resumedJob(),result={...recovery('pending',{recovery_job_id:next.id}),job:next};let data=status(original),finish;
 const h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST'){assert.equal(url,'/__pdd_collection_resume_save');await new Promise(resolve=>finish=resolve);data={...status(next),jobs:[next,original]};return response(result,202);}return response(data);}});try{
  const nodes=await h.mount();assert.ok(button(nodes,'继续保存已采集数据'));assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,0);
  const handler=button(nodes,'继续保存已采集数据').props.onClick,pending=handler();await h.flush();await handler();assert.equal(posts(h).length,1);finish();await pending;await h.flush();const updated=h.render();
  assert.deepEqual(JSON.parse(posts(h)[0].init.body),{shop_id:shopId,id:jobId});assert.equal(start(updated,component).props.disabled,true);assert.equal(button(updated,'继续保存已采集数据'),undefined);assert.match(text(updated),/已采集数据等待继续保存/);assert.doesNotMatch(text(updated),/等待采集器启动|异常处理完成|本店采集完成/);assert.equal(data.jobs[1].id,jobId);assert.equal(data.jobs[1].reason,original.reason);
 }finally{h.dispose();}}
});

test('save capability never follows a foreign record or a completed displayed publication',async()=>{
 for(const component of components)for(const original of [resumable({dashboard_built:true}),failed({manual_recovery:recovery('blocked',{resume_save:{available:true,shop_id:otherShop,job_id:jobId}}).manual_recovery}),failed({manual_recovery:recovery('blocked',{resume_save:{available:true,shop_id:shopId,job_id:'collect_other'}}).manual_recovery})]){const h=harness(component,{data:status(original)});try{const nodes=await h.mount();assert.equal(button(nodes,'继续保存已采集数据'),undefined);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('a save response cannot masquerade as another collection or another source recovery',async()=>{
 for(const component of components)for(const patch of [{shop_id:otherShop},{trigger:'manual'},{recovery_of:'collect_other'},{id:jobId}]){const result={...recovery('pending'),job:resumedJob(patch)},h=harness(component,{fetch:async(_,init)=>response(init.method==='POST'?result:status(resumable()),init.method==='POST'?202:200)});try{
  await button(await h.mount(),'继续保存已采集数据').props.onClick();await h.flush();const nodes=h.render();assert.match(text(nodes),/继续保存结果与本店封存任务不符/);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,1);assert.doesNotMatch(text(nodes),/已采集数据等待继续保存|本店采集完成/);assert.ok(button(nodes,'刷新进度'));
 }finally{h.dispose();}}
});

test('an exact blocked save without a child displays its real reason without claiming a mismatch',async()=>{
 for(const component of components){const result=recovery('blocked',{message:'正在维护，已封存数据保留；请稍后刷新核对。'});let data=status(resumable());const h=harness(component,{fetch:async(_,init)=>{if(init.method==='POST'){data=status(failed({manual_recovery:result.manual_recovery}));return response(result);}return response(data);}});try{
  await button(await h.mount(),'继续保存已采集数据').props.onClick();await h.flush();const nodes=h.render();assert.match(text(nodes),/正在维护.*已封存数据保留/);assert.doesNotMatch(text(nodes),/封存任务不符|异常处理完成|本店采集完成|等待采集器启动/);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,1);assert.ok(button(nodes,'刷新进度'));
 }finally{h.dispose();}}
});

const finishedRecoveryJob=()=>resumedJob({status:'complete',reason:null,dashboard_built:true,capture_lock_released:true,ended_at:'2026-10-09T03:00:00Z',receipt:{ok:true,status:'finished',shop_id:shopId,run_id:'run_'+'5'.repeat(24),snapshot_status:'complete',new_run:{status:'complete',cards:20,image_refs:20}},image_summary:{status:'complete',total:20,saved:20,missing:0}});
test('an existing finished child is accepted only with released save evidence and never starts another collection',async()=>{
 for(const component of components){const original=resumable(),child=finishedRecoveryJob(),result={...recovery('released',{recovery_job_id:child.id}),job:child};let data=status(original);const h=harness(component,{fetch:async(_,init)=>{if(init.method==='POST'){data={...status(child),jobs:[child,original]};return response(result);}return response(data);}});try{
  await button(await h.mount(),'继续保存已采集数据').props.onClick();await h.flush();const nodes=h.render();assert.doesNotMatch(text(nodes),/封存任务不符|已采集数据等待继续保存/);assert.match(text(nodes),/采集完成|采集已完成/);assert.equal(start(nodes,component).props.disabled,false);assert.equal(posts(h).length,1);assert.equal(posts(h)[0].url,'/__pdd_collection_resume_save');assert.equal(button(nodes,'继续保存已采集数据'),undefined);
 }finally{h.dispose();}}
});

test('an existing stopped child retains the actual blocked reason instead of a false completion',async()=>{
 for(const component of components)for(const patch of [{status:'failed',reason:'local_worker_failed_requires_review'},{status:'manual_review',reason:'capture_gate_requires_review'},{status:'complete',reason:'dashboard_build_failed',dashboard_built:false}]){const original=resumable(),child=resumedJob(patch),result={...recovery('blocked',{recovery_job_id:child.id,message:'原保存任务尚未完成，数据舱更新失败；请核对原任务。'}),job:child};let data=status(original);const h=harness(component,{fetch:async(_,init)=>{if(init.method==='POST'){data={...status(child),jobs:[child,original]};return response(result);}return response(data);}});try{
  await button(await h.mount(),'继续保存已采集数据').props.onClick();await h.flush();const nodes=h.render();assert.match(text(nodes),/原保存任务尚未完成.*数据舱更新失败/);assert.doesNotMatch(text(nodes),/封存任务不符|异常处理完成|最近一次采集已完成|本店采集完成/);assert.equal(posts(h).length,1);assert.equal(posts(h)[0].url,'/__pdd_collection_resume_save');
 }finally{h.dispose();}}
});

test('blocked or terminal save responses cannot bypass original scope and finished-child confirmation',async()=>{
 for(const component of components)for(const result of [{...recovery('blocked'),shop_id:otherShop},{...recovery('blocked'),manual_recovery:{...recovery('blocked').manual_recovery,job_id:'collect_other'}},{...recovery('released',{recovery_job_id:finishedRecoveryJob().id}),job:{...finishedRecoveryJob(),dashboard_built:false}},{...recovery('released',{recovery_job_id:finishedRecoveryJob().id}),job:{...finishedRecoveryJob(),capture_lock_released:false}},{...recovery('released',{recovery_job_id:'collect_other'}),job:finishedRecoveryJob()}]){const h=harness(component,{fetch:async(_,init)=>response(init.method==='POST'?result:status(resumable()))});try{
  await button(await h.mount(),'继续保存已采集数据').props.onClick();await h.flush();const nodes=h.render();assert.match(text(nodes),/结果与本店.*任务不符/);assert.equal(start(nodes,component).props.disabled,true);assert.equal(posts(h).length,1);assert.doesNotMatch(text(nodes),/异常处理完成|最近一次采集已完成|本店采集完成/);assert.ok(button(nodes,'刷新进度'));
 }finally{h.dispose();}}
});
