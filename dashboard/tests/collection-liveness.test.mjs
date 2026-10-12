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
const sources=Object.fromEntries(['CollectionControls','AgentCollectionShortcut','ShopOnboarding'].map(name=>[name,compiler.transform(fs.readFileSync(path.join(project,`dashboard/src/content/dashboard/${name}.jsx`),'utf8'),{commonjs:true})]));
const realStatus=JSON.parse(fs.readFileSync(path.join(project,'reports/terminal_loading_fix_20261008/live_collection_status.json'),'utf8'));
const realOnboard=JSON.parse(fs.readFileSync(path.join(project,'reports/terminal_loading_fix_20261008/live_failed_onboarding.json'),'utf8'));
const shopId=realStatus.latest_job.shop_id;
const response=data=>({ok:true,status:200,json:async()=>structuredClone(data)});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&text(node)===label);
const spinner=nodes=>nodes.some(node=>node.props?.role==='progressbar');
const running={...realStatus.latest_job,status:'running',reason:null,reason_detail:null,ended_at:null,session:undefined,progress:{stage:'capturing',cards:123,phase:'SYNTHETIC 正在读取商品'}};
const activeData={...realStatus,latest_job:running,jobs:[running]};

function harness(component,props,options={}){
 let cursor=0,timer=0;const states=[],effects=[],requests=[],intervals=new Map(),timeouts=new Map();
 const react={useState(initial){const i=cursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},useRef(initial){const i=cursor++;return states[i]??(states[i]={current:initial});},useEffect(effect,deps){const i=cursor++,previous=states[i];if(!previous||deps.length!==previous.deps.length||deps.some((value,index)=>value!==previous.deps[index])){states[i]={deps:[...deps],cleanup:previous?.cleanup};effects.push(()=>{states[i].cleanup?.();states[i].cleanup=effect();});}}};
 const jsx=(type,props,key)=>({type,props,key});
 const context={exports:{},module:{exports:{}},require:id=>id.endsWith('business-presentation.js')?businessPresentation:id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id.endsWith('collection-request.js')?{...requestModel,readCollectionJson:(fetcher,url,init)=>requestModel.readCollectionJson(fetcher,url,init,options.timeoutMs??1000)}:id.endsWith('collection-progress.js')?progressModel:id.endsWith('sku-model.js')?skuModel:id.endsWith('data-time.js')?{dataUpdateTime}:id==='../../data-app-public.jsx'?{Dialog:'Dialog'}:{},
  fetch:async(url,init={})=>{requests.push({url,init});if(options.fetch)return options.fetch(url,init,requests.length);assert.notEqual(init.method,'POST','real-receipt replay must not mutate');return response(component==='ShopOnboardingControl'?realOnboard:realStatus);},
  setInterval:fn=>{intervals.set(++timer,fn);return timer;},clearInterval:id=>intervals.delete(id),setTimeout:(fn,ms)=>{timeouts.set(++timer,{fn,ms});return timer;},clearTimeout:id=>timeouts.delete(id),window:{location:{href:`http://127.0.0.1:8878/?pdd_shop=${shopId}`,reload(){}}},navigator:{},URL,AbortController,encodeURIComponent,Date,Number,Math,Boolean,Array,Object,Set};
 context.module.exports=context.exports;vm.runInNewContext(`(function(exports,module,require){${sources.CollectionControls}\n})(exports,module,require)`,context);
 const controls=context.exports;context.exports={};context.module.exports=context.exports;const required=context.require;
 context.require=id=>id.endsWith('CollectionControls.jsx')?controls:required(id);
 if(component!=='CollectionControl')vm.runInNewContext(`(function(exports,module,require){${sources[component==='ShopOnboardingControl'?'ShopOnboarding':'AgentCollectionShortcut']}\n})(exports,module,require)`,context);
 else context.exports=controls;
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(item=>collect(item,nodes));if(!node||typeof node!=='object')return;nodes.push(node);if(typeof node.type==='function')return collect(node.type(node.props),nodes);if(node.type!=='Dialog'||node.props.open)collect(node.props?.children,nodes);};
 const render=()=>{cursor=0;const nodes=[];collect(context.exports[component](props),nodes);effects.splice(0).forEach(effect=>effect());return nodes;};
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 return {requests,render,flush,async mount(){render();await flush();render();await flush();return render();},poll(){for(const callback of intervals.values())callback();for(const [id,value] of timeouts)if([800,2500].includes(value.ms)){timeouts.delete(id);value.fn();}},setProps(value){props={...props,...value};},dispose(){for(const state of states)state?.cleanup?.();intervals.clear();timeouts.clear();}};
}
const syntheticReady={shopId,shopName:'SYNTHETIC ready scope',queries:{runs:{rows:[{shop_id:shopId,run_id:'run-synthetic-scope-only'}]},competitor_shops:{rows:[{shop_id:shopId}]},competitor_targets:{rows:[]}}};

test('real stopped 2000-card receipt displays retained unpublished evidence with no active animation or success',async()=>{
 assert.equal(realStatus.latest_job.id,'collect_73c58c78a4d9441daa82a83769ce60e6');
 assert.equal(realStatus.latest_job.session.cardCount,2000);assert.equal(realStatus.latest_job.status,'manual_review');
 for(const component of ['CollectionControl','AgentCollectionShortcut']){const h=harness(component,component==='CollectionControl'?{shopId}:syntheticReady);try{
  const nodes=await h.mount();assert.equal(spinner(nodes),false);assert.match(text(nodes),/已读取 2000 张商品.*封存保留.*本轮未入库/);assert.match(text(nodes),/本轮采集已停止/);assert.doesNotMatch(text(nodes),/采集中…|本店采集完成，数据已更新/);assert.equal(h.requests.some(request=>request.init.method==='POST'),false);
 }finally{h.dispose();await h.flush();}}
});
test('real identified onboarding stop retains its exact shop and exposes only explicit fresh retry',async()=>{
 const h=harness('ShopOnboardingControl',{target:{target_id:realOnboard.target_id,shop_id:shopId,display_name:realOnboard.shop_name,verification_status:'verified',directory_live:true,onboarding:realOnboard}});try{
  const nodes=await h.mount();assert.match(text(nodes),/左糖微宠物店.*已识别 · 采集未完成/);assert.match(text(nodes),/下一批商品已加载完成/);assert.equal(button(nodes,'重新识别'),undefined);assert.equal(button(nodes,'重试采集').props.disabled,false);assert.equal(spinner(nodes),false);assert.equal(h.requests[0].url,`/__pdd_collection_onboard?target_id=${realOnboard.target_id}`);assert.equal(h.requests.some(request=>request.init.method==='POST'),false);
 }finally{h.dispose();await h.flush();}
});
test('control and shortcut turn an errored old running read into unknown status, retain last counts and recover from a fresh terminal read',async()=>{
 for(const component of ['CollectionControl','AgentCollectionShortcut']){let mode='running';const h=harness(component,component==='CollectionControl'?{shopId}:syntheticReady,{fetch:async(_,init)=>{assert.notEqual(init.method,'POST');if(mode==='error')throw new Error('SYNTHETIC 状态读取失败');return response(mode==='running'?activeData:realStatus);}});try{
  assert.equal(spinner(await h.mount()),true);mode='error';h.poll();await h.flush();let nodes=h.render();assert.equal(spinner(nodes),false);assert.match(text(nodes),/状态待确认|状态尚未确认/);assert.match(text(nodes),/最近确认已读取 123 张商品/);assert.doesNotMatch(text(nodes),/本轮采集已停止|本轮未入库/);
  const start=nodes.find(node=>node.props?.className===(component==='CollectionControl'?'collection-start':'pdd-agent-capture-start'));assert.equal(start.props.disabled,true);await start.props.onClick();assert.equal(h.requests.some(request=>request.init.method==='POST'),false);
  mode='terminal';button(nodes,'刷新进度').props.onClick();await h.flush();nodes=h.render();assert.equal(spinner(nodes),false);assert.match(text(nodes),/2000.*本轮未入库/);assert.equal(nodes.find(node=>node.props?.className===start.props.className).props.disabled,false);
 }finally{h.dispose();await h.flush();}}
});
test('hung status transport reaches a finite unknown state and allows read-only recovery',async()=>{
 let hang=true;const h=harness('CollectionControl',{shopId},{timeoutMs:10,fetch:async()=>hang?new Promise(()=>{}):response(realStatus)});try{
  h.render();await new Promise(resolve=>setTimeout(resolve,25));let nodes=h.render();assert.match(text(nodes),/读取采集状态超时/);assert.equal(spinner(nodes),false);assert.equal(nodes.find(node=>node.props?.className==='collection-start').props.disabled,true);
  hang=false;button(nodes,'刷新进度').props.onClick();await h.flush();nodes=h.render();assert.match(text(nodes),/2000.*本轮未入库/);assert.equal(h.requests.length,2);
 }finally{h.dispose();await h.flush();}
});
test('onboarding poll error removes active display and retry authority until its own fresh receipt returns',async()=>{
 let mode='running';const inFlight={...realOnboard,status:'running',job:{...running,kind:'shop'},reason:null};
 const h=harness('ShopOnboardingControl',{target:{target_id:realOnboard.target_id,shop_id:shopId,verification_status:'verified',directory_live:true,onboarding:realOnboard}},{fetch:async()=>{if(mode==='error')throw new Error('SYNTHETIC 进度暂不可读');return response(mode==='running'?inFlight:realOnboard);}});try{
  await h.mount();mode='error';h.poll();await h.flush();let nodes=h.render();assert.match(text(nodes),/任务状态待确认/);assert.match(text(nodes),/最近确认已读取 123 件商品/);assert.doesNotMatch(text(nodes),/SYNTHETIC 正在读取商品/);assert.equal(button(nodes,'重试采集'),undefined);
  mode='terminal';button(nodes,'刷新进度').props.onClick();await h.flush();nodes=h.render();assert.equal(button(nodes,'重试采集').props.disabled,false);assert.equal(h.requests.some(request=>request.init.method==='POST'),false);
 }finally{h.dispose();await h.flush();}
});
test('storefront wait shows recorded remaining seconds only while active, then removes its progress bar at terminal',async()=>{
 const waiting={...running,progress:{stage:'waiting_storefront_load',phase:'等待店铺加载下一批商品',cards:123,waiting_seconds:12,remaining_seconds:48}};let done=false;
 const h=harness('CollectionControl',{shopId},{fetch:async()=>response(done?realStatus:{...realStatus,latest_job:waiting,jobs:[waiting]})});try{
  let nodes=await h.mount();assert.match(text(nodes),/本次剩余等待不超过 48 秒/);assert.match(text(nodes),/已等待 12 秒/);assert.equal(spinner(nodes),true);
  done=true;h.poll();await h.flush();nodes=h.render();assert.equal(spinner(nodes),false);assert.doesNotMatch(text(nodes),/剩余等待|等待店铺加载…/);assert.match(text(nodes),/2000.*本轮未入库/);
 }finally{h.dispose();await h.flush();}
});
