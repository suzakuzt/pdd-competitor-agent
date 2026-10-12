import {duplicateModel,duplicateNotice,newDuplicateResponse} from './shop-duplicate-test-loader.mjs';
import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import * as progressModel from '../src/content/dashboard/collection-progress.js';
import * as requestModel from '../src/content/dashboard/collection-request.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as intakeModel from '../src/content/dashboard/shop-intake-model.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const compiled=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopOnboarding.jsx'),'utf8'),{commonjs:true});
const targetId='target_'+'1'.repeat(24),otherTarget='target_'+'9'.repeat(24);
const jobId='onboard_'+'2'.repeat(32),retryId='onboard_'+'3'.repeat(32),foreignId='onboard_'+'8'.repeat(32);
const shopId='shop_'+'4'.repeat(24),otherShop='shop_'+'5'.repeat(24);
const currentHref=`http://localhost:8878/?pdd_shop=${otherShop}&pdd_target=${otherTarget}&pdd_view=settings&f.run_id=old-run#catalogue`;
const sourceUrl='https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_STORE';
const target={target_id:targetId,source_url:sourceUrl,display_name:'SYNTHETIC pending shop'};
const job=(status='running',extra={})=>({id:jobId,target_id:targetId,status,collection_job_id:'collect_synthetic',shop_id:shopId,shop_name:'SYNTHETIC SHOP',message:'SYNTHETIC 正在读取本店',...extra});
const completed=(extra={})=>job('complete',{job:{shop_id:shopId,dashboard_built:true,progress:{cards:20,image_saved:20,image_total:20}},...extra});
const response=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>data});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&(typeof label==='string'?text(node)===label:label.test(text(node))));
const resultLink=nodes=>nodes.find(node=>node.type==='a'&&text(node)==='查看本店数据');
const errorMessage=nodes=>nodes.filter(node=>String(node.props?.className||'').includes('is-error')).map(text).join('');

// Compile the actual JSX and run its hooks, request helper and handlers. All
// network responses, timers and dialog visibility remain inside this process.
function harness(component='ShopOnboardingControl'){
 let cursor=0,timerId=0,props=component==='ShopLinkIntake'?{open:true,onClose:()=>{props={...props,open:false};}}:{target};
 const states=[],effects=[],requests=[],checkRequests=[],timers=new Map();
 const react={
  useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];},
  useRef(initial){const index=cursor++;return states[index]??(states[index]={current:initial});},
  useEffect(effect,deps){const index=cursor++,prior=states[index];if(!prior||deps.length!==prior.deps.length||deps.some((value,i)=>value!==prior.deps[i])){states[index]={deps:[...deps],cleanup:prior?.cleanup};effects.push(()=>{states[index].cleanup?.();states[index].cleanup=effect();});}}
 };
 const jsx=(type,props,key)=>({type,props,key});
 const context={exports:{},module:{exports:{}},
  require:id=>id.endsWith('shop-duplicate-model.js')?duplicateModel:id.endsWith('ShopDuplicateNotice.jsx')?duplicateNotice:id.endsWith('business-presentation.js')?businessPresentation:id.endsWith('collection-progress.js')?progressModel:id.endsWith('collection-request.js')?requestModel:id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:
   id.endsWith('shop-intake-model.js')?intakeModel:id==='../../data-app-public.jsx'?{Dialog:'Dialog'}:{},
  fetch:(url,options={})=>{
   if(url==='/__pdd_shop_duplicate_check'){checkRequests.push({url,options});return Promise.resolve(response(newDuplicateResponse()));}
   return new Promise((resolve,reject)=>{
   assert.match(url,/^\/__pdd_collection_onboard(?:_cancel|_collect|\?(?:id|target_id)=[^&]+)?$/);
   requests.push({url,options,resolve,reject});
   const abort=()=>{const error=new Error('synthetic abort');error.name='AbortError';reject(error);};
   if(options.signal?.aborted)abort();else options.signal?.addEventListener('abort',abort,{once:true});
  });},
  setTimeout:(fn,ms)=>{const id=++timerId;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),
  window:{location:{href:currentHref}},URL,AbortController,encodeURIComponent,Date,Number,Boolean,Array,Object,Set,Math
 };
 context.module.exports=context.exports;vm.runInNewContext(compiled,context,{filename:'ShopOnboarding.jsx'});
 const collect=(node,nodes)=>{
  if(Array.isArray(node))return node.forEach(item=>collect(item,nodes));
  if(!node||typeof node!=='object')return;
  nodes.push(node);
  if(typeof node.type==='function')return collect(node.type(node.props),nodes);
  if(node.type!=='Dialog'||node.props.open)collect(node.props?.children,nodes);
 };
 const render=()=>{cursor=0;const nodes=[];collect(context.exports[component](props),nodes);effects.splice(0).forEach(effect=>effect());return nodes;};
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 return {exports:context.exports,requests,checkRequests,timers,render,flush,
  async respond(index,data,status=200){await flush();assert.ok(requests[index],`request ${index} exists`);requests[index].resolve(response(data,status));await flush();return render();},
  click(label){const control=button(render(),label);assert.ok(control,`button ${label} exists`);assert.notEqual(control.props.disabled,true);return control.props.onClick();},
  fill(name=' SYNTHETIC 新店 ',url=' '+sourceUrl+' '){const nodes=render();nodes.find(node=>node.type==='textarea').props.onChange({target:{value:url}});nodes.find(node=>node.type==='input').props.onChange({target:{value:name}});render();},
  submit(){const form=render().find(node=>node.type==='form');assert.ok(form);let prevented=false;form.props.onSubmit({preventDefault(){prevented=true;}});assert.equal(prevented,true);},
  poll(){const entry=[...timers].find(([,value])=>[800,2500].includes(value.ms));assert.ok(entry,'poll scheduled');timers.delete(entry[0]);entry[1].fn();},
  pendingPolls(){return [...timers.values()].filter(value=>[800,2500].includes(value.ms));},
  close(){render().find(node=>node.type==='Dialog').props.onClose();return render();},
  reopen(){props={...props,open:true};return render();},
  changeTarget(value){props={target:value};render();return render();},
  dispose(){for(const state of states)state?.cleanup?.();timers.clear();}
 };
}
const posts=h=>h.requests.filter(request=>request.options.method==='POST');
function assertShopLink(nodes){
 const link=resultLink(nodes);assert.ok(link,'data link exists only for published own-shop data');
 const destination=new URL(link.props.href,currentHref);
 assert.equal(destination.searchParams.get('pdd_shop'),shopId);assert.equal(destination.searchParams.get('pdd_view'),'warehouse');
 assert.equal(destination.searchParams.has('pdd_target'),false);assert.equal(destination.searchParams.has('f.run_id'),false);
 assert.equal(destination.hash,'#catalogue');assert.doesNotMatch(link.props.href,new RegExp(`${otherShop}|${otherTarget}|old-run`));
}

test('pending target lookup, explicit target POST, and same-job polling lead to the exact published shop',async()=>{
 const h=harness();try{
  h.render();assert.equal(h.requests[0].url,`/__pdd_collection_onboard?target_id=${targetId}`);
  await h.respond(0,{status:'idle',target_id:targetId});h.click('识别店铺');
  assert.deepEqual(JSON.parse(h.requests[1].options.body),{target_id:targetId});
  await h.respond(1,job('queued'),202);assert.equal(posts(h).length,1);assert.equal(resultLink(h.render()),undefined);
  h.poll();assert.equal(h.requests[2].url,`/__pdd_collection_onboard?id=${jobId}`);
  let nodes=await h.respond(2,job('running',{job:{shop_id:shopId,kind:'shop',progress:{phase:'SYNTHETIC 主图读取',cards:20,image_saved:18,image_total:20}}}));
  assert.match(text(nodes),/SYNTHETIC 主图读取/);assert.match(text(nodes),/已读取 20 件商品/);assert.match(text(nodes),/图片 18 \/ 20/);
  assert.equal(resultLink(nodes),undefined);h.poll();nodes=await h.respond(3,completed());assertShopLink(nodes);
  assert.equal(h.pendingPolls().length,0);assert.equal(posts(h).length,1);
 }finally{h.dispose();await h.flush();}
});

test('new link submission posts only trimmed name/url and polls the receipt ID without double submit',async()=>{
 const h=harness('ShopLinkIntake');try{
  h.fill();assert.equal(h.requests.length,0);h.submit();h.submit();await h.flush();assert.equal(posts(h).length,1);
  assert.deepEqual(JSON.parse(posts(h)[0].options.body),{name:'SYNTHETIC 新店',url:sourceUrl});
  await h.respond(0,job('queued'),202);h.poll();assert.equal(h.requests[1].url,`/__pdd_collection_onboard?id=${jobId}`);
  const nodes=await h.respond(1,completed());assertShopLink(nodes);assert.equal(posts(h).length,1);
 }finally{h.dispose();await h.flush();}
});

test('optional name stays null and rejected input is retained without claiming a saved task',async()=>{
 const h=harness('ShopLinkIntake');try{
  h.fill('   ');h.submit();await h.flush();assert.deepEqual(JSON.parse(posts(h)[0].options.body),{name:null,url:sourceUrl});
  const nodes=await h.respond(0,{message:'SYNTHETIC 分享链接拒绝'},400);
  assert.match(errorMessage(nodes),/SYNTHETIC 分享链接拒绝/);assert.equal(resultLink(nodes),undefined);
  assert.equal(nodes.find(node=>node.type==='textarea').props.value,' '+sourceUrl+' ');assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}
});

test('same-task polling rejects a foreign task ID or target and retains the pinned task',async()=>{
 for(const changed of [{id:foreignId},{target_id:otherTarget}]){
  const h=harness('ShopLinkIntake');try{
   h.fill();h.submit();await h.respond(0,job('queued'),202);h.poll();
   const nodes=await h.respond(1,completed(changed));assert.match(errorMessage(nodes),/不一致/);assert.equal(resultLink(nodes),undefined);
   assert.equal(h.pendingPolls().length,0);h.click('刷新进度');assert.equal(h.requests[2].url,`/__pdd_collection_onboard?id=${jobId}`);
   assert.equal(posts(h).length,1);
  }finally{h.dispose();await h.flush();}
 }
});

test('initial foreign target receipt cannot enable navigation or a foreign polling chain',async()=>{
 const h=harness();try{
  h.render();let nodes=await h.respond(0,{status:'idle',target_id:otherTarget});
  assert.match(errorMessage(nodes),/不一致/);assert.equal(h.pendingPolls().length,0);
  h.click('识别店铺');nodes=await h.respond(1,completed({target_id:otherTarget}),202);
  assert.match(errorMessage(nodes),/不一致/);assert.equal(resultLink(nodes),undefined);assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}
});

test('idle is valid only for initial exact-target lookup, never for an already pinned ID',()=>{
 const h=harness();try{
  const {validateOnboarding}=h.exports;
  assert.equal(validateOnboarding({status:'idle',target_id:targetId},{targetId}).status,'idle');
  for(const [value,scope] of [[{status:'idle',target_id:otherTarget},{targetId}],
    [{status:'idle',target_id:targetId},{id:jobId,targetId}],
    [{status:'idle',id:jobId,target_id:targetId},{id:jobId,targetId}],
    [{status:'idle',id:foreignId,target_id:targetId},{targetId}],
    [{status:'idle',id:foreignId,target_id:targetId},{id:jobId,targetId}],
    [job('running',{id:'invalid'}),{}],[job('running',{target_id:'invalid'}),{}]])assert.throws(()=>validateOnboarding(value,scope));
 }finally{h.dispose();}
});

test('complete or partial needs matching child shop and successful dashboard publication to expose data',()=>{
 const h=harness();try{
  const {onboardingDataHref}=h.exports;
  for(const value of [completed({job:{shop_id:otherShop,dashboard_built:true}}),completed({job:{shop_id:shopId,dashboard_built:false}}),
    completed({job:{shop_id:shopId,dashboard_built:'true'}}),completed({job:null}),completed({shop_id:'invalid'}),completed({status:'running'}),completed({status:'failed'})])assert.equal(onboardingDataHref(value,currentHref),null);
  for(const status of ['complete','partial'])assert.equal(new URL(onboardingDataHref(completed({status}),currentHref),currentHref).searchParams.get('pdd_shop'),shopId);
 }finally{h.dispose();}
});

test('cancel addresses the pinned ID, removes old polling and requires an explicit target-scoped retry',async()=>{
 const h=harness();try{
  h.render();await h.respond(0,job('running'));h.click('停止采集');
  assert.equal(h.requests[1].url,'/__pdd_collection_onboard_cancel');assert.deepEqual(JSON.parse(h.requests[1].options.body),{id:jobId});
  const nodes=await h.respond(1,job('cancelled',{message:'SYNTHETIC 已停止',job:{progress:{phase:'SYNTHETIC 旧的读取进度'}}}));
  assert.match(text(nodes),/SYNTHETIC 已停止/);assert.equal(resultLink(nodes),undefined);assert.equal(h.pendingPolls().length,0);
  assert.doesNotMatch(text(nodes),/SYNTHETIC 旧的读取进度/);
  h.click(/重新|重试/);assert.deepEqual(JSON.parse(h.requests[2].options.body),{target_id:targetId,retry:true});
  await h.respond(2,job('queued',{id:retryId}),202);h.poll();assert.equal(h.requests[3].url,`/__pdd_collection_onboard?id=${retryId}`);
  assert.equal(posts(h).length,2,'only explicit cancel and retry create POSTs');
 }finally{h.dispose();await h.flush();}
});

test('terminal new-link attempt retries its existing target instead of registering the link again',async()=>{
 const h=harness('ShopLinkIntake');try{
  h.fill();h.submit();await h.respond(0,job('failed',{message:'SYNTHETIC 无法核验'}),202);
  assert.equal(posts(h).length,1);assert.equal(h.pendingPolls().length,0);
  h.click(/重新|重试/);assert.deepEqual(JSON.parse(h.requests[1].options.body),{target_id:targetId,retry:true});
  await h.respond(1,job('queued',{id:retryId}),202);h.poll();assert.equal(h.requests[2].url,`/__pdd_collection_onboard?id=${retryId}`);
 }finally{h.dispose();await h.flush();}
});

test('closing and reopening retains one running task and never repeats its POST',async()=>{
 const h=harness('ShopLinkIntake');try{
  h.fill();h.submit();await h.respond(0,job('queued'),202);
  assert.equal(h.close().find(node=>node.type==='Dialog').props.open,false);h.poll();
  await h.respond(1,job('running'));let nodes=h.reopen();assert.match(text(nodes),/SYNTHETIC SHOP/);
  h.submit();h.submit();assert.equal(posts(h).length,1);h.close();h.poll();await h.respond(2,completed());
  nodes=h.reopen();assertShopLink(nodes);assert.equal(posts(h).length,1);assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}
});

test('switching targets aborts the old read and cannot display a late foreign completion',async()=>{
 const h=harness();try{
  h.render();h.changeTarget({...target,target_id:otherTarget});
  assert.equal(h.requests[0].options.signal.aborted,true);assert.equal(h.requests[1].url,`/__pdd_collection_onboard?target_id=${otherTarget}`);
  await h.respond(0,completed());let nodes=await h.respond(1,{status:'idle',target_id:otherTarget});assert.equal(resultLink(nodes),undefined);
  assert.equal(errorMessage(nodes),'');h.click('识别店铺');assert.deepEqual(JSON.parse(h.requests[2].options.body),{target_id:otherTarget});
 }finally{h.dispose();await h.flush();}
});

test('unmount aborts pending requests and late completion never creates a polling timer',async()=>{
 const h=harness('ShopLinkIntake');h.fill();h.submit();await h.flush();h.dispose();
 assert.equal(h.requests[0].options.signal.aborted,true);await h.respond(0,job('running'),202);assert.equal(h.pendingPolls().length,0);assert.equal(posts(h).length,1);
});

test('starting before initial lookup returns supersedes that read without a false timeout error',async()=>{
 const h=harness();try{
  h.render();h.click('识别店铺');assert.equal(h.requests[0].options.signal.aborted,true);
  await h.flush();assert.equal(errorMessage(h.render()),'');
  await h.respond(0,completed({target_id:otherTarget}));const nodes=await h.respond(1,job('queued'),202);
  assert.equal(errorMessage(nodes),'');assert.equal(resultLink(nodes),undefined);assert.equal(posts(h).length,1);
  h.poll();assert.equal(h.requests[2].url,`/__pdd_collection_onboard?id=${jobId}`);
 }finally{h.dispose();await h.flush();}
});

test('cancel supersedes an outstanding poll so a late active receipt cannot restart polling',async()=>{
 const h=harness();try{
  h.render();await h.respond(0,job('running'));h.poll();h.click('停止采集');
  assert.equal(h.requests[1].options.signal.aborted,true);assert.equal(h.requests[2].url,'/__pdd_collection_onboard_cancel');
  await h.respond(2,job('cancelled',{message:'SYNTHETIC 已停止'}));const nodes=await h.respond(1,job('running'));
  assert.match(text(nodes),/SYNTHETIC 已停止/);assert.equal(errorMessage(nodes),'');assert.equal(h.pendingPolls().length,0);
  assert.equal(button(nodes,'停止采集'),undefined);assert.ok(button(nodes,/重新|重试/));
 }finally{h.dispose();await h.flush();}
});

test('adding a link ends at ready and never submits collection or changes the selected shop',async()=>{
 const h=harness('ShopLinkIntake');try{
  h.fill();h.submit();await h.respond(0,job('queued',{collection_job_id:null}),202);h.poll();
  let nodes=await h.respond(1,job('ready',{collection_job_id:null,message:'身份已核实，等待点击采集'}));
  assert.match(text(nodes),/已识别 · 待采集/);assert.match(text(nodes),/已加入“当前分析店铺”/);
  assert.equal(button(nodes,'开始采集'),undefined);assert.equal(h.pendingPolls().length,0);
  assert.equal(posts(h).length,1);assert.equal(posts(h)[0].url,'/__pdd_collection_onboard');
  h.close();nodes=h.reopen();assert.match(text(nodes),/待采集/);assert.equal(posts(h).length,1);
 }finally{h.dispose();await h.flush();}
});

test('only the explicit ready-state button submits the pinned collection ID once',async()=>{
 const h=harness();try{
  h.render();let nodes=await h.respond(0,job('ready',{collection_job_id:null}));
  assert.ok(button(nodes,'开始采集'));assert.equal(posts(h).length,0);assert.equal(h.pendingPolls().length,0);
  h.click('开始采集');await h.flush();assert.equal(h.requests[1].url,'/__pdd_collection_onboard_collect');
  assert.deepEqual(JSON.parse(h.requests[1].options.body),{id:jobId});
  await h.respond(1,job('queued'),202);h.poll();nodes=await h.respond(2,completed());
  assertShopLink(nodes);assert.equal(posts(h).length,1);assert.equal(button(nodes,'开始采集'),undefined);
 }finally{h.dispose();await h.flush();}
});

test('resolved stable target restores its proven original share task without another identification',async()=>{
 const h=harness();try{
  h.changeTarget({...target,target_id:otherTarget,shop_id:shopId,onboarding:job('ready',{collection_job_id:null,resolved_target_id:otherTarget})});
  assert.equal(h.requests[0].url,`/__pdd_collection_onboard?target_id=${targetId}`);
  await h.respond(0,job('ready',{collection_job_id:null,resolved_target_id:otherTarget}));
  h.click('开始采集');await h.flush();assert.equal(posts(h)[0].url,'/__pdd_collection_onboard_collect');
  assert.deepEqual(JSON.parse(posts(h)[0].options.body),{id:jobId});
 }finally{h.dispose();await h.flush();}
});

test('foreign-shop resolved alias cannot redirect the target-scoped status read',async()=>{
 const h=harness();try{
  h.changeTarget({...target,target_id:otherTarget,shop_id:otherShop,onboarding:job('ready',{resolved_target_id:otherTarget})});
  assert.equal(h.requests[0].url,`/__pdd_collection_onboard?target_id=${otherTarget}`);
 }finally{h.dispose();await h.flush();}
});

test('re-adding a completed link labels saved data without implying another capture',async()=>{
 const h=harness('ShopLinkIntake');try{
  h.fill();h.submit();const nodes=await h.respond(0,completed());
  assert.match(text(nodes),/已识别 · 已有数据/);assert.match(text(nodes),/本次添加没有重新采集/);
  assertShopLink(nodes);assert.equal(posts(h).length,1);assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}
});

const identifiedFailure=(extra={})=>job('manual_review',{identified_at:'2026-10-08T16:26:19+08:00',can_collect:false,can_retry_collection:true,reason:{code:'document_layout_changed',message:'SYNTHETIC 页面结构需复核'},message:'SYNTHETIC 页面结构需复核',job:{kind:'shop',shop_id:shopId,status:'manual_review',reason:{code:'document_layout_changed',message:'SYNTHETIC 页面结构需复核'}},...extra});

test('identified collection failure shows the real structured reason and offers collection retry rather than identification',async()=>{
 const h=harness();try{h.render();const nodes=await h.respond(0,identifiedFailure());assert.match(text(nodes),/已识别 · 采集未完成/);assert.match(text(nodes),/SYNTHETIC 页面结构需复核/);assert.doesNotMatch(text(nodes),/停止原因：document_layout_changed/);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(button(nodes,'识别店铺'),undefined);assert.equal(button(nodes,'重试采集').props.disabled,false);assert.equal(posts(h).length,0);}finally{h.dispose();await h.flush();}
});

test('explicit collection retry posts one old task binding and then follows only its new proven lineage ID',async()=>{
 const h=harness();try{h.render();await h.respond(0,identifiedFailure());h.click('重试采集');const disabled=button(h.render(),'重试采集');assert.equal(disabled.props.disabled,true);disabled.props.onClick();assert.equal(posts(h).length,1);assert.equal(posts(h)[0].url,'/__pdd_collection_onboard_collect');assert.deepEqual(JSON.parse(posts(h)[0].options.body),{id:jobId,retry:true});
  await h.respond(1,job('queued',{id:retryId,retry_of:jobId,identified_at:'2026-10-08T16:26:19+08:00'}),202);h.poll();assert.equal(h.requests[2].url,`/__pdd_collection_onboard?id=${retryId}`);const nodes=await h.respond(2,completed({id:retryId,retry_of:jobId}));assertShopLink(nodes);assert.equal(posts(h).length,1);assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}
});

test('same-shop identified directory evidence survives a status-read failure without enabling stale retry authority',async()=>{
 const h=harness(),seed=identifiedFailure();try{h.changeTarget({...target,shop_id:shopId,verification_status:'verified',directory_live:true,onboarding:seed});let nodes=await h.respond(0,{status:'failed',message:'SYNTHETIC 接入任务编号读取错误'},422);assert.match(text(nodes),/已识别 · 采集未完成/);assert.match(text(nodes),/已保留本店已有进度/);assert.match(errorMessage(nodes),/SYNTHETIC 接入任务编号读取错误/);assert.equal(button(nodes,'识别店铺'),undefined);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(button(nodes,'重试采集').props.disabled,true);button(nodes,'重试采集').props.onClick();assert.equal(posts(h).length,0);
  h.click('刷新进度');assert.equal(h.requests[1].url,`/__pdd_collection_onboard?id=${jobId}`);nodes=await h.respond(1,identifiedFailure());assert.equal(button(nodes,'重试采集').props.disabled,false);assert.equal(errorMessage(nodes),'');assert.equal(posts(h).length,0);
 }finally{h.dispose();await h.flush();}
});

test('fresh backend refusal and missing verified identity cannot enable collection retry or re-register a known shop',async()=>{
 for(const extra of [{can_retry_collection:false},{can_retry_collection:undefined},{can_retry_collection:'true'},{identified_at:undefined}]){const h=harness();try{h.render();const nodes=await h.respond(0,identifiedFailure(extra));assert.equal(button(nodes,'重试采集'),undefined);assert.equal(posts(h).length,0);if(extra.identified_at!==undefined||Object.hasOwn(extra,'can_retry_collection'))assert.equal(button(nodes,'重新识别'),undefined);}finally{h.dispose();await h.flush();}}
});

test('retry result must introduce the original task lineage and retain exact target and shop',async()=>{
 for(const patch of [{id:jobId},{retry_of:foreignId},{target_id:otherTarget},{shop_id:otherShop},{job:{kind:'shop',shop_id:otherShop}}]){const h=harness();try{h.render();await h.respond(0,identifiedFailure());h.click('重试采集');const nodes=await h.respond(1,job('queued',{id:retryId,retry_of:jobId,...patch}),202);assert.match(errorMessage(nodes),/不一致/);assert.equal(resultLink(nodes),undefined);assert.equal(h.pendingPolls().length,0);assert.equal(posts(h).length,1);assert.equal(button(nodes,'重试采集').props.disabled,true);}finally{h.dispose();await h.flush();}}
});

test('refresh failure removes earlier retry authority and retains the already identified shop',async()=>{
 const h=harness();try{h.render();await h.respond(0,identifiedFailure());h.click('刷新进度');assert.equal(button(h.render(),'重试采集').props.disabled,true);const nodes=await h.respond(1,{message:'SYNTHETIC 服务暂不可读'},503);assert.match(text(nodes),/已识别 · 采集未完成/);assert.equal(button(nodes,'重试采集').props.disabled,true);button(nodes,'重试采集').props.onClick();assert.equal(posts(h).length,0);}finally{h.dispose();await h.flush();}
});

test('an uncertain retry is refreshed through the exact target and follows a validated new attempt without resubmitting',async()=>{
 const h=harness();try{h.render();await h.respond(0,identifiedFailure());h.click('重试采集');await h.respond(1,{message:'SYNTHETIC 等待结果未确认'},503);assert.equal(button(h.render(),'重试采集').props.disabled,true);h.click('刷新进度');assert.equal(h.requests[2].url,`/__pdd_collection_onboard?target_id=${targetId}`);await h.respond(2,job('running',{id:retryId,retry_of:jobId}));h.poll();assert.equal(h.requests[3].url,`/__pdd_collection_onboard?id=${retryId}`);assert.equal(posts(h).length,1);}finally{h.dispose();await h.flush();}
});

test('string and structured failure formats remain human-readable while malformed identity and foreign child receipts are rejected',()=>{
 const h=harness();try{assert.deepEqual(JSON.parse(JSON.stringify(h.exports.onboardingFailure({reason:'document_layout_changed',reason_detail:{message:'SYNTHETIC 图片列表有变化'}}))),{code:'document_layout_changed',message:'SYNTHETIC 图片列表有变化'});assert.equal(h.exports.onboardingIdentified(identifiedFailure()),true);assert.equal(h.exports.onboardingIdentified(identifiedFailure({identified_at:'not-a-date'})),false);assert.throws(()=>h.exports.validateOnboarding(identifiedFailure({job:{kind:'shop',shop_id:otherShop}}),{targetId}));assert.throws(()=>h.exports.validateOnboarding(identifiedFailure({shop_id:otherShop}),{targetId,shopId}));}finally{h.dispose();}
});

test('known layout stops explain empty or generic messages while preserving detailed evidence and unknown reasons',()=>{
 const h=harness();try{
  for(const [code,explanation] of [['document_layout_changed','商品页面结构变化'],['column_relative_layout_changed','商品卡片的列位置变化']]){
   for(const message of ['', '   ', '需人工复核', ' 需要人工复核。 ']){const actual=h.exports.onboardingFailure({reason:{code,message}});assert.equal(actual.code,code);assert.match(actual.message,new RegExp(explanation));}
   const detailed='SYNTHETIC 需人工复核：第二列卡片和第一列高度不同';
   assert.equal(h.exports.onboardingFailure({reason:{code,message:detailed}}).message,detailed);
   assert.match(h.exports.onboardingFailure({reason:code,reason_detail:{message:'需人工复核'}}).message,new RegExp(explanation));
  }
  assert.equal(h.exports.onboardingFailure({reason:{code:'unknown_layout_stop',message:'需人工复核'}}).message,'需人工复核');
 }finally{h.dispose();}
});

test('layout explanation keeps the stop code and does not authorize a refused collection retry',async()=>{
 const h=harness();try{
  h.render();const nodes=await h.respond(0,identifiedFailure({can_retry_collection:false,reason:{code:'column_relative_layout_changed',message:'需人工复核'}}));
  assert.match(text(nodes),/商品卡片的列位置变化/);assert.doesNotMatch(text(nodes),/停止原因：column_relative_layout_changed/);
  assert.match(text(nodes),/已识别 · 采集未完成/);assert.equal(button(nodes,'重试采集'),undefined);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(posts(h).length,0);
 }finally{h.dispose();await h.flush();}
});

test('frontier and boundary stop explanations replace generic review text but keep detailed and unknown evidence',()=>{
 const h=harness();try{
  for(const [code,expected] of [['three_frontier_reads_without_ready_progress','下一批商品已加载完成'],['three_boundary_reads_without_ready_progress','店铺列表已完整加载']]){
   for(const message of ['', '需人工复核', ' 需要人工复核。 ']){const actual=h.exports.onboardingFailure({reason:{code,message}});assert.equal(actual.code,code);assert.match(actual.message,new RegExp(expected));}
   const detailed='SYNTHETIC 已连续等待90秒，仍在加载第六批商品';
   assert.equal(h.exports.onboardingFailure({reason:{code,message:detailed}}).message,detailed);
   assert.match(h.exports.onboardingFailure({reason:code,reason_detail:{message:'需人工复核'}}).message,new RegExp(expected));
  }
  assert.equal(h.exports.onboardingFailure({reason:{code:'unknown_waiting_stop',message:'需人工复核'}}).message,'需人工复核');
 }finally{h.dispose();}
});

test('waiting stop explanation retains exact shop and retry authority without submitting another collection',async()=>{
 for(const code of ['three_frontier_reads_without_ready_progress','three_boundary_reads_without_ready_progress']){
  for(const canRetry of [true,false]){const h=harness();try{
   h.render();const nodes=await h.respond(0,identifiedFailure({can_retry_collection:canRetry,reason:{code,message:'需人工复核'}}));
   assert.match(text(nodes),/SYNTHETIC SHOP.*已识别 · 采集未完成/);assert.doesNotMatch(text(nodes),new RegExp(`停止原因：${code}`));
   if(canRetry)assert.equal(button(nodes,'重试采集').props.disabled,false);else assert.equal(button(nodes,'重试采集'),undefined);
   assert.equal(button(nodes,'重新识别'),undefined);assert.equal(posts(h).length,0);
  }finally{h.dispose();await h.flush();}}
 }
});

test('active storefront wait displays the actual child phase and card count while polling continues',async()=>{
 const h=harness();try{
  h.render();const nodes=await h.respond(0,job('running',{stage:'waiting_storefront_load',job:{kind:'shop',shop_id:shopId,status:'running',progress:{phase:'等待店铺加载下一批商品',stage:'waiting_storefront_load',waiting_seconds:12,remaining_seconds:48,cards:37,noProgress:3}}}));
  assert.match(text(nodes),/等待店铺加载下一批商品/);assert.match(text(nodes),/已读取 37 件商品/);assert.match(text(nodes),/采集中/);
  assert.equal(button(nodes,'重试采集'),undefined);assert.equal(button(nodes,'停止采集').props.disabled,undefined);assert.equal(h.pendingPolls().length,1);assert.equal(posts(h).length,0);
 }finally{h.dispose();await h.flush();}
});

test('scroll coverage stop explains generic review text and preserves detailed evidence',()=>{
 const h=harness();try{
  const code='scroll_beyond_read_coverage',expected='页面滚动位置超过本轮允许范围，因此暂停采集；已读记录和店铺身份保留。';
  for(const message of ['', '需人工复核', ' 需要人工复核。 ']){const actual=h.exports.onboardingFailure({reason:{code,message}});assert.equal(actual.code,code);assert.equal(actual.message,expected);}
  const detailed='SYNTHETIC 当前滚动1120px，已读覆盖上限1052px';
  assert.equal(h.exports.onboardingFailure({reason:{code,message:detailed}}).message,detailed);
  assert.equal(h.exports.onboardingFailure({reason:code,reason_detail:{message:'需人工复核'}}).message,expected);
 }finally{h.dispose();}
});

test('scroll coverage stop retains explicit retry authority without automatically starting another capture',async()=>{
 for(const canRetry of [true,false]){const h=harness();try{
  h.render();const nodes=await h.respond(0,identifiedFailure({can_retry_collection:canRetry,reason:{code:'scroll_beyond_read_coverage',message:'需人工复核'}}));
  assert.match(text(nodes),/页面滚动位置超过本轮允许范围/);assert.doesNotMatch(text(nodes),/停止原因：scroll_beyond_read_coverage/);assert.match(text(nodes),/SYNTHETIC SHOP.*已识别 · 采集未完成/);
  if(canRetry)assert.equal(button(nodes,'重试采集').props.disabled,false);else assert.equal(button(nodes,'重试采集'),undefined);
  assert.equal(button(nodes,'重新识别'),undefined);assert.equal(posts(h).length,0);assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}}
});

test('an idle status cannot erase a proven directory identity and expose another identification attempt',async()=>{
 const h=harness();try{h.changeTarget({...target,shop_id:shopId,verification_status:'verified',directory_live:true,onboarding:identifiedFailure()});const nodes=await h.respond(0,{status:'idle',target_id:targetId});assert.match(text(nodes),/已识别 · 采集未完成/);assert.match(errorMessage(nodes),/本店身份已保留.*未读到对应/);assert.equal(button(nodes,'识别店铺'),undefined);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(button(nodes,'重试采集').props.disabled,true);assert.equal(posts(h).length,0);}finally{h.dispose();await h.flush();}
});

test('storefront load timeout explains the bounded stop but preserves detailed evidence and explicit retry authority',async()=>{
 const h=harness();try{
  const code='storefront_load_timeout';
  for(const message of ['', '需人工复核']){const failure=h.exports.onboardingFailure({reason:{code,message}});assert.equal(failure.code,code);assert.match(failure.message,/已达到时限.*仍未确认新增商品或列表结束.*原始记录.*未完整采集、未入库.*不会自动重新采集/);}
  const detail='SYNTHETIC 等待30秒未加载，封存2000条';assert.equal(h.exports.onboardingFailure({reason:{code,message:detail}}).message,detail);
  h.render();const nodes=await h.respond(0,identifiedFailure({reason:{code,message:'需人工复核'}}));assert.doesNotMatch(text(nodes),/停止原因：storefront_load_timeout/);assert.equal(button(nodes,'重试采集').props.disabled,false);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(posts(h).length,0);assert.equal(h.pendingPolls().length,0);
 }finally{h.dispose();await h.flush();}
});

test('terminal unpublished child source stop replaces an obsolete quantity review message without changing the original reason or permissions',async()=>{
 const h=harness();try{
  const gate='capture_gate_requires_review',generic='部分覆盖、卡数减少或取消，需复核',child={kind:'shop',shop_id:shopId,status:'manual_review',reason:gate,session:null,progress:{terminal:true,capture_complete:false,accepted_into_history:false,cards:2000,stop:'scroll_failed'}};
  const failed=identifiedFailure({reason:gate,message:generic,job:child});const explanation=h.exports.onboardingFailure(failed);assert.equal(explanation.code,gate);assert.match(explanation.message,/滚动未成功确认.*未入库.*页面停止原因：scroll_failed/);assert.doesNotMatch(explanation.message,/卡数减少/);
  for(const patch of [{status:'running'},{status:'complete'},{progress:{...child.progress,stop:'unreviewed_stop'}},{progress:{...child.progress,terminal:false}},{progress:{...child.progress,accepted_into_history:true}}])assert.equal(h.exports.onboardingFailure({...failed,job:{...child,...patch}}).message,generic);
  h.render();const nodes=await h.respond(0,{...failed,can_retry_collection:false});assert.doesNotMatch(text(nodes),/停止原因：capture_gate_requires_review/);assert.doesNotMatch(text(nodes),/页面停止原因：scroll_failed/);assert.equal(button(nodes,'重试采集'),undefined);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(posts(h).length,0);
 }finally{h.dispose();await h.flush();}
});

test('verified same-shop partial import exposes exact store data while original failed capture remains diagnostic and no new collection is submitted',async()=>{
 const child={id:'collect_'+'6'.repeat(32),kind:'shop',shop_id:shopId,status:'manual_review',reason:'capture_gate_requires_review',dashboard_built:false,progress:{cards:2000,terminal:true,capture_complete:false,accepted_into_history:false,stop:'scroll_failed'},partial_publication:{shop_id:shopId,run_id:'run_'+'7'.repeat(24),status:'partial',cards:2000,image_saved:1900,image_missing:100,dashboard_built:true,verified:true}};
 const saved=job('manual_review',{identified_at:'2026-10-08T00:00:00Z',reason:'capture_gate_requires_review',message:'需人工复核',can_retry_collection:true,job:child}),h=harness();
 try{h.render();const nodes=await h.respond(0,saved);assert.match(text(nodes),/已入库（部分采集）/);assert.match(text(nodes),/已读 2000/);assert.ok(text(nodes).includes('主图 1900 / 2000 · 待补 100'));assert.match(text(nodes),/不代表全店商品总数/);assert.doesNotMatch(text(nodes),/原采集停止原因：capture_gate_requires_review/);assert.doesNotMatch(text(nodes),/本轮未入库|采集已完成|重新识别/);assert.equal(button(nodes,'重试采集'),undefined);assert.equal(posts(h).length,0);const link=resultLink(nodes);assert.ok(link);assert.equal(new URL(link.props.href,currentHref).searchParams.get('pdd_shop'),shopId);assert.equal(h.exports.onboardingDataHref({...saved,job:{...child,partial_publication:{...child.partial_publication,shop_id:otherShop}}},currentHref),null);assert.equal(saved.status,'manual_review');}
 finally{h.dispose();await h.flush();}
});
