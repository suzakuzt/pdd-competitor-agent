import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import * as requestModel from '../src/content/dashboard/collection-request.js';
import * as progressModel from '../src/content/dashboard/collection-progress.js';
import * as skuModel from '../src/content/dashboard/sku-model.js';
import * as displayModel from '../src/content/dashboard/product-display-name.js';
import {dataUpdateTime} from '../src/content/dashboard/data-time.js';
import {duplicateModel,duplicateNotice,collectNodes,nodesText} from './shop-duplicate-test-loader.mjs';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const controls=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/CollectionControls.jsx'),'utf8'),{commonjs:true});
const shortcut=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/AgentCollectionShortcut.jsx'),'utf8'),{commonjs:true});
const shopA='shop_'+'a'.repeat(24),shopB='shop_'+'b'.repeat(24),targetA='target_'+'1'.repeat(24),targetB='target_'+'2'.repeat(24),jobA='collect_'+'3'.repeat(32);
const queries={runs:{rows:[{shop_id:shopA,run_id:'run-a'},{shop_id:shopB,run_id:'run-b'}]},competitor_shops:{rows:[{shop_id:shopA,shop_name:'SYNTHETIC 店A'},{shop_id:shopB,shop_name:'SYNTHETIC 店B'}]},competitor_targets:{rows:[]}};
const originalHref=`http://localhost:8878/?pdd_view=portfolio&pdd_tool=collection&pdd_shop=${shopB}&pdd_target=${targetB}&f.run_id=old-run&view=1#catalogue`;
const job=(patch={})=>({id:jobA,shop_id:shopA,kind:'shop',status:'queued',progress:{cards:0},...patch});
const status=(patch={})=>({browser_mode:'local_chrome',local_worker_available:true,jobs:[],...patch});
const duplicate=(patch={},envelopePatch={})=>({status:'ok',kind:'shop_duplicate',result:'existing',duplicate:true,match_basis:'shop_id',checked_at:'2026-10-11T00:00:00Z',matches:[{shop_id:shopA,target_id:targetA,shop_name:'SYNTHETIC 店A',category:'二次元',identity_verified:true,deleted:false,registration_pending:false,history_count:2,latest_complete_at:'2026-10-10T16:00:00+08:00',latest_complete_cards:150,active_job:null,...patch}],...envelopePatch});
const response=(data,httpStatus=200)=>({ok:httpStatus>=200&&httpStatus<300,status:httpStatus,json:async()=>data});
const defer=()=>{let resolve;const promise=new Promise(complete=>resolve=complete);return {promise,resolve};};
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&(typeof label==='string'?nodesText(node)===label:label.test(nodesText(node))));

// Actual authored JSX, model helpers and notice component are executed. Hooks,
// lifecycle, interval scheduling, navigation and a fixed local-route transport
// are simulated; none of these tests can contact the business service.
function harness(component,overrides={}){
 let cursor=0,timerId=0,props={shopId:shopA,shopName:'SYNTHETIC 店A',queries},disposed=false;
 const states=[],effects=[],intervals=new Map(),requests=[],navigations=[];
 const live=new Map(),react={
  useState(initial){const i=cursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>{if(!disposed)states[i]=typeof value==='function'?value(states[i]):value;}];},
  useRef(initial){const i=cursor++;return states[i]??(states[i]={current:initial});},
  useEffect(effect,deps){const i=cursor++,old=states[i];if(!old||deps.length!==old.deps.length||deps.some((value,j)=>value!==old.deps[j])){states[i]={deps:[...deps],cleanup:old?.cleanup};effects.push(()=>{states[i].cleanup?.();states[i].cleanup=effect();});}}
 };
 const jsx=(type,props,key)=>({type,props,key});
 const transport=async(url,options={})=>{
  assert.ok(url==='/__pdd_shop_duplicate_check'||url==='/__pdd_collection_start'||/^\/__pdd_collection_status\?shop_id=shop_[0-9a-f]{24}$/.test(url),`unexpected local route ${url}`);
  const request={url,options};requests.push(request);
  if(url==='/__pdd_shop_duplicate_check')return overrides.check?overrides.check(request):response(duplicate());
  if(url==='/__pdd_collection_start'){
   if(overrides.start)return overrides.start(request);
   const id=JSON.parse(options.body).shop_id,value=job({shop_id:id});live.set(id,value);return response({job:value},202);
  }
  const id=new URL(url,'http://localhost:8878').searchParams.get('shop_id');
  return overrides.status?overrides.status(request,id):response(status(live.has(id)?{jobs:[live.get(id)],latest_job:live.get(id)}:{}));
 };
 const baseRequire=id=>{
  if(id==='react')return {__esModule:true,default:react,...react};
  if(id==='react/jsx-runtime')return {jsx,jsxs:jsx};
  if(id.endsWith('business-presentation.js'))return businessPresentation;
  if(id.endsWith('collection-request.js'))return requestModel;
  if(id.endsWith('collection-progress.js'))return progressModel;
  if(id.endsWith('sku-model.js'))return skuModel;
  if(id.endsWith('product-display-name.js'))return displayModel;
  if(id.endsWith('data-time.js'))return {dataUpdateTime};
  if(id.endsWith('shop-duplicate-model.js'))return duplicateModel;
  if(id.endsWith('ShopDuplicateNotice.jsx'))return duplicateNotice;
  if(id.endsWith('ZoomableImage.jsx'))return {ZoomableImage:'ZoomableImage'};
  if(id.endsWith('data-app-public.jsx'))return {Dialog:'Dialog'};
  if(id.endsWith('.css'))return {};
  throw new Error(`Unexpected authored import ${id}`);
 };
 const context={exports:{},module:{exports:{}},require:baseRequire,fetch:transport,URL,AbortController,encodeURIComponent,Date,Number,Boolean,Array,Object,Set,Math,
  navigator:{clipboard:{writeText:async()=>assert.fail('unexpected clipboard action')}},
  setInterval:(fn,ms)=>{const id=++timerId;intervals.set(id,{fn,ms});return id;},clearInterval:id=>intervals.delete(id),
  window:{location:{href:originalHref,assign:value=>navigations.push(value),reload:()=>assert.fail('unexpected reload')}}};
 context.module.exports=context.exports;vm.runInNewContext(controls,context,{filename:'CollectionControls.jsx'});
 const shared=context.exports;
 if(component==='shortcut'){
  context.exports={};context.module.exports=context.exports;context.require=id=>id.endsWith('CollectionControls.jsx')?shared:baseRequire(id);
  vm.runInNewContext(shortcut,context,{filename:'AgentCollectionShortcut.jsx'});
 }
 const exported=component==='shortcut'?context.exports.AgentCollectionShortcut:shared.CollectionControl;
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 const render=()=>{assert.equal(disposed,false);cursor=0;const nodes=collectNodes(exported(props));effects.splice(0).forEach(effect=>effect());return nodes;};
 return {requests,navigations,flush,render,setProps(next){props={...props,...next};},
  get checks(){return requests.filter(item=>item.url==='/__pdd_shop_duplicate_check');},get starts(){return requests.filter(item=>item.url==='/__pdd_collection_start');},get reads(){return requests.filter(item=>item.url.startsWith('/__pdd_collection_status?'));},
  main(){return render().find(node=>node.type==='button'&&node.props.className===(component==='shortcut'?'pdd-agent-capture-start':'collection-start'));},
  poll(){for(const timer of [...intervals.values()])timer.fn();},
  dispose(){if(disposed)return;for(const state of states)state?.cleanup?.();intervals.clear();disposed=true;}};
}
async function mounted(component,overrides){const h=harness(component,overrides);h.render();await h.flush();h.render();return h;}
async function showChoice(h){await h.main().props.onClick();await h.flush();return h.render();}

for(const component of ['control','shortcut']){
 test(`${component}: existing precheck displays real evidence with zero collection starts`,async()=>{
  const h=await mounted(component);try{
   assert.equal(h.checks.length,0);assert.equal(h.starts.length,0);const nodes=await showChoice(h);
   assert.equal(h.checks.length,1);assert.deepEqual(JSON.parse(h.checks[0].options.body),{shop_id:shopA});assert.equal(h.starts.length,0);
   assert.match(nodesText(nodes),/这家店已存在/);assert.match(nodesText(nodes),/150 件商品/);assert.ok(button(nodes,'查看已有数据'));assert.ok(button(nodes,'继续更新这家店'));
  }finally{h.dispose();}
 });

 test(`${component}: viewing existing data navigates to its exact shop and never starts a task`,async()=>{
  const h=await mounted(component);try{
   const nodes=await showChoice(h);await button(nodes,'查看已有数据').props.onClick();assert.equal(h.navigations.length,1);
   const destination=new URL(h.navigations[0],originalHref);assert.equal(destination.searchParams.get('pdd_shop'),shopA);assert.equal(destination.searchParams.get('pdd_view'),'warehouse');
   assert.equal(destination.searchParams.has('pdd_target'),false);assert.equal(destination.searchParams.has('f.run_id'),false);assert.equal(destination.searchParams.has('pdd_tool'),false);assert.equal(destination.hash,'#catalogue');assert.equal(h.starts.length,0);
  }finally{h.dispose();}
 });

 test(`${component}: one explicit continuation starts the exact shop once despite immediate double clicks`,async()=>{
  const h=await mounted(component);try{
   const nodes=await showChoice(h),continueNow=button(nodes,'继续更新这家店').props.onClick;
   await Promise.all([continueNow(),continueNow()]);await h.flush();
   assert.equal(h.starts.length,1);assert.deepEqual(JSON.parse(h.starts[0].options.body),{shop_id:shopA,kind:'shop'});assert.equal(h.checks.length,1);assert.equal(h.navigations.length,0);
   assert.equal(h.main().props.disabled,true);
  }finally{h.dispose();}
 });

 test(`${component}: an active duplicate offers only viewing its current task without POST`,async()=>{
  let refreshActive=false;const active=job({status:'running',progress:{cards:12}});
  const h=await mounted(component,{check:()=>response(duplicate({active_job:{id:jobA,status:'running',kind:'shop'}})),status:()=>response(status(refreshActive?{jobs:[active],latest_job:active}:{}))});
  try{const nodes=await showChoice(h);assert.equal(button(nodes,'继续更新这家店'),undefined);assert.ok(button(nodes,'查看当前任务'));
   refreshActive=true;await button(nodes,'查看当前任务').props.onClick();await h.flush();assert.equal(h.starts.length,0);assert.equal(h.navigations.length,0);assert.match(nodesText(h.render()),/已读取 12/);
  }finally{h.dispose();}
 });

 test(`${component}: deleted duplicates retain the original shop and do not offer another update`,async()=>{
  const h=await mounted(component,{check:()=>response(duplicate({deleted:true}))});try{
   const nodes=await showChoice(h);assert.match(nodesText(nodes),/恢复原店铺/);assert.equal(button(nodes,'继续更新这家店'),undefined);
   await button(nodes,'查看已有店铺').props.onClick();const destination=new URL(h.navigations[0],originalHref);assert.equal(destination.searchParams.get('pdd_target'),targetA);assert.equal(h.starts.length,0);
  }finally{h.dispose();}
 });

 test(`${component}: fresh status on continuation stops an intervening task from creating another start`,async()=>{
  let activeNow=false;const active=job({status:'running',progress:{cards:21}});
  const h=await mounted(component,{status:()=>response(status(activeNow?{jobs:[active],latest_job:active}:{}))});try{
   const nodes=await showChoice(h),readsBefore=h.reads.length;activeNow=true;
   await button(nodes,'继续更新这家店').props.onClick();await h.flush();assert.ok(h.reads.length>readsBefore,'continuation must read current status before a new POST');assert.equal(h.starts.length,0);assert.match(nodesText(h.render()),/已读取 21|这家店已有任务在处理/);assert.equal(h.main().props.disabled,true);
  }finally{h.dispose();}
 });

 test(`${component}: a foreign fresh status cannot authorize the chosen shop`,async()=>{
  let foreignNow=false;const h=await mounted(component,{status:()=>response(status(foreignNow?{jobs:[job({shop_id:shopB,status:'running'})]}:{}))});try{
   const nodes=await showChoice(h);foreignNow=true;await button(nodes,'继续更新这家店').props.onClick();await h.flush();assert.equal(h.starts.length,0);assert.match(nodesText(h.render()),/当前店铺不符/);
  }finally{h.dispose();}
 });

 test(`${component}: precheck double clicks share one pending read and never start automatically`,async()=>{
  const pending=defer(),h=await mounted(component,{check:()=>pending.promise});try{
   const submit=h.main().props.onClick,first=submit(),second=submit();await h.flush();assert.equal(h.checks.length,1);assert.equal(h.starts.length,0);
   pending.resolve(response(duplicate()));await Promise.all([first,second]);await h.flush();assert.equal(h.starts.length,0);assert.ok(button(h.render(),'继续更新这家店'));
  }finally{h.dispose();}
 });

 test(`${component}: changing shops discards a late precheck without actions or an old-shop notice`,async()=>{
  const pending=defer(),h=await mounted(component,{check:()=>pending.promise});try{
   const submit=h.main().props.onClick(),oldChecks=()=>h.checks[0];await h.flush();assert.equal(h.checks.length,1);
   h.setProps({shopId:shopB,shopName:'SYNTHETIC 店B'});h.render();await h.flush();assert.equal(oldChecks().options.signal.aborted,true);
   pending.resolve(response(duplicate()));await submit;await h.flush();const nodes=h.render();assert.equal(h.starts.length,0);assert.equal(h.navigations.length,0);assert.equal(button(nodes,'继续更新这家店'),undefined);assert.doesNotMatch(nodesText(nodes),/SYNTHETIC 店A|150 件商品/);
  }finally{h.dispose();}
 });

 test(`${component}: unmount aborts pending precheck and a late answer cannot create a task`,async()=>{
  const pending=defer(),h=await mounted(component,{check:()=>pending.promise});const submit=h.main().props.onClick();await h.flush();assert.equal(h.checks.length,1);
  h.dispose();assert.equal(h.checks[0].options.signal.aborted,true);pending.resolve(response(duplicate()));await submit;await h.flush();assert.equal(h.starts.length,0);assert.equal(h.navigations.length,0);
 });

 test(`${component}: a stale continuation callback cannot act after changing shops or unmounting`,async()=>{
  for(const stop of ['switch','unmount']){
   const h=await mounted(component);try{
    const nodes=await showChoice(h),continueOld=button(nodes,'继续更新这家店').props.onClick;
    if(stop==='switch'){h.setProps({shopId:shopB,shopName:'SYNTHETIC 店B'});h.render();await h.flush();}else h.dispose();
    await continueOld();await h.flush();assert.equal(h.starts.length,0);assert.equal(h.navigations.length,0);
   }finally{h.dispose();}
  }
 });

 test(`${component}: a late start acknowledgment cannot show another shop's task or navigate`,async()=>{
  const pending=defer(),h=await mounted(component,{start:()=>pending.promise});try{
   const nodes=await showChoice(h),start=button(nodes,'继续更新这家店').props.onClick();await h.flush();assert.equal(h.starts.length,1);
   h.setProps({shopId:shopB,shopName:'SYNTHETIC 店B'});h.render();await h.flush();assert.equal(h.starts[0].options.signal.aborted,true);
   pending.resolve(response({job:job({status:'running',progress:{cards:99}})},202));await start;await h.flush();
   assert.equal(h.starts.length,1);assert.equal(h.navigations.length,0);assert.doesNotMatch(nodesText(h.render()),/已读取 99|SYNTHETIC 店A/);assert.equal(h.main().props.disabled,false);
  }finally{h.dispose();}
 });

 test(`${component}: precheck failures and foreign duplicate responses never start or retry`,async()=>{
  for(const reply of [response({message:'SYNTHETIC 核对失败'},503),response(duplicate({shop_id:shopB,target_id:targetB}))]){
   const h=await mounted(component,{check:()=>reply});try{
    await showChoice(h);assert.equal(h.starts.length,0);assert.equal(h.checks.length,1);assert.equal(h.navigations.length,0);assert.match(nodesText(h.render()),/核对失败|指定店铺不符/);
    h.poll();await h.flush();assert.equal(h.checks.length,1);assert.equal(h.starts.length,0);
   }finally{h.dispose();}
  }
 });
}
