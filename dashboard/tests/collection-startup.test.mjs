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
 return {api:controls,requests,render,flush,setProps(value){props={...props,...value};},async mount(){render();await flush();return render();},poll(){for(const callback of intervals.values())callback();},dispose(){for(const state of states)state?.cleanup?.();intervals.clear();}};
}
const components=['CollectionControl','AgentCollectionShortcut'];
const start=(nodes,component)=>nodes.find(node=>node.props?.className===(component==='CollectionControl'?'collection-start':'pdd-agent-capture-start'));
const posts=h=>h.requests.filter(request=>request.init.method==='POST');

const controlledMessage='正在连接你已打开的 Chrome；出现连接提示时请点允许。';
const starting=patch=>failed({status:'running',reason:null,started_at:'2026-10-09T02:55:24.921356+00:00',trigger:'manual',message:controlledMessage,...patch});
const phases=[['waiting_maintenance','正在等待备份或保存结束','等待系统空闲…','采集启动维护等待状态'],['scope_validation','正在核对本店身份','核对店铺…','采集启动店铺核对状态'],['cache_preparation','正在准备主图缓存','准备采集…','采集启动准备状态'],['browser_connect','正在连接已登录的 Chrome','连接 Chrome…','Chrome 连接等待状态']];

test('pre-browser stages render their real wait or preparation status with all business steps still pending',async()=>{
 for(const component of components)for(const [stage,phase,label,aria] of phases){const original=starting({progress:{stage,phase}}),h=harness(component,{data:status(original)});try{
  const nodes=await h.mount(),steps=nodes.filter(node=>node.type==='li'&&node.props?.className?.startsWith('collection-process-'));
  assert.equal(text(start(nodes,component)),label);assert.equal(start(nodes,component).props.disabled,true);assert.equal(steps.length,5);assert.ok(steps.every(step=>step.props.className==='collection-process-pending'));assert.ok(steps.every(step=>step.props['aria-current']===undefined));
  const bar=nodes.find(node=>node.props?.role==='progressbar');assert.equal(bar.props['aria-label'],aria);assert.equal(bar.props['aria-valuenow'],undefined);assert.match(text(nodes),/尚未开始读取商品/);assert.doesNotMatch(text(nodes),/采集中|SKU 采集中|读取商品进行中|已读取 0|100%/);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('the actual message-only startup shape is compatibility-mapped without pretending 40 seconds of collection',async()=>{
 for(const component of components)for(const progress of [null,undefined,{}]){const original=starting({progress}),h=harness(component,{data:status(original)});try{
  const nodes=await h.mount(),view=h.api.collectionView(status(original),Date.parse(original.started_at)+40000);
  assert.equal(view.connecting,true);assert.equal(view.startup.key,'browser_connect');assert.equal(view.progress,'等待 Chrome 连接 · 启动已等待 0分40秒');assert.equal(text(start(nodes,component)),'连接 Chrome…');assert.doesNotMatch(text(nodes),/采集中|已读取|0 张|100%/);assert.equal(button(nodes,'取消本次采集'),undefined);assert.equal(posts(h).length,0);
 }finally{h.dispose();}}
});

test('real browser progress overrides the old connection message instead of permanently hiding collection',()=>{
 const fixtures=[['shop','正在读取全店商品'],['capturing','正在读取全店商品'],['images','正在核对并补齐商品图片'],['waiting_login','等待扫码登录，登录成功后将自动继续采集'],['release_preparation','正在核验本轮商品，准备保存'],['release_commit','正在保存商品数据'],['dashboard_build','正在更新数据舱'],['waiting_storefront_load','等待店铺加载下一批商品'],['sku','SYNTHETIC 正在读取规格']];
 for(const [stage,phase] of fixtures){const original=starting({progress:{stage,phase,cards:25}});assert.equal(progressModel.collectionStartupStage(original),null);}
 const h=harness('CollectionControl');const view=h.api.collectionView(status(starting({progress:{stage:'shop',phase:'正在读取全店商品',cards:25}})));assert.equal(view.connecting,false);assert.equal(view.startup,null);assert.match(view.progress,/采集中.*已读取 25 张/);
 const mixed=starting({progress:{stage:'shop',phase:'正在连接你已打开的 Chrome'}});assert.equal(progressModel.collectionStartupStage(mixed),null);h.dispose();
});

test('legacy explicit connection phase remains valid but raw unknown text cannot invent startup evidence',()=>{
 const explicit=starting({message:'different message',progress:{phase:'正在连接你已打开的 Chrome'}});assert.equal(progressModel.collectionStartupStage(explicit).key,'browser_connect');
 for(const original of [starting({message:'raw worker exception',progress:null}),starting({message:controlledMessage+' trailing unknown',progress:null}),starting({progress:{stage:'unknown_stage'}}),starting({progress:{phase:'正在读取其他内容'}}),starting({status:'manual_review',progress:{stage:'browser_connect'}}),starting({host_status_unavailable:true,progress:{stage:'browser_connect'}}),starting({host_attempt_open:true,progress:{stage:'browser_connect'}}),starting({browser_mode:'codex_iab',progress:{stage:'browser_connect'}}),starting({trigger:'publication_recovery',progress:null}),starting({trigger:'coverage_review_recovery',progress:{stage:'waiting_maintenance'}})])assert.equal(progressModel.collectionStartupStage(original),null);
});

test('startup progress hides stale card, image and SKU counters and never fabricates a total',()=>{
 for(const [stage,phase] of phases){const original=starting({progress:{stage,phase,cards:777,sku_total:10,sku_completed:10,sku_partial:0,sku_failed:0,variants:6,total:6,image_total:777,image_saved:777,image_missing:0}}),value=progressModel.collectionProgress(original);assert.equal(value.determinate,false);for(const key of ['percent','counts','current','imageCounts','segments'])assert.equal(value[key],null);assert.doesNotMatch(value.ariaText,/777|10|100%/);assert.ok(progressModel.collectionProcess(original).steps.every(step=>step.state==='pending'));}
});

test('a maintenance wait offers only exact same-shop cancellation and repeated clicks do not duplicate it',async()=>{
 for(const component of components){let current=starting({progress:{stage:'waiting_maintenance',phase:'正在等待备份或保存结束'}}),finish;const h=harness(component,{fetch:async(url,init)=>{if(init.method==='POST'){assert.equal(url,'/__pdd_collection_cancel');await new Promise(resolve=>finish=resolve);current={...current,cancel_requested:true};return response({message:'已请求取消本次采集，正在结束等待。'});}return response(status(current));}});try{
  const nodes=await h.mount(),cancel=button(nodes,'取消本次采集');assert.ok(cancel);assert.equal(cancel.props.disabled,false);assert.equal(posts(h).length,0);
  const pending=cancel.props.onClick();await h.flush();await cancel.props.onClick();assert.equal(posts(h).length,1);assert.deepEqual(JSON.parse(posts(h)[0].init.body),{shop_id:shopId,id:jobId});finish();await pending;await h.flush();const stopping=h.render();assert.match(text(stopping),/已请求取消.*安全结束启动准备/);assert.equal(button(stopping,'正在取消…').props.disabled,true);assert.equal(start(stopping,component).props.disabled,true);assert.doesNotMatch(text(stopping),/将自动继续|本店采集完成/);
  current={...current,status:'cancelled',reason:'operator_cancelled_local_job'};h.poll();await h.flush();assert.equal(h.render().some(node=>node.props?.role==='progressbar'),false);assert.equal(posts(h).length,1);
 }finally{h.dispose();}}
});

test('only supported maintenance cancellation is exposed and terminal or foreign status never grants it',async()=>{
 for(const component of components)for(const original of [starting({progress:{stage:'scope_validation'}}),starting({progress:{stage:'cache_preparation'}}),starting({progress:{stage:'browser_connect'}}),starting({status:'cancelled',progress:{stage:'waiting_maintenance'}}),starting({shop_id:otherShop,progress:{stage:'waiting_maintenance'}})]){const h=harness(component,{data:status(original)});try{const nodes=await h.mount();assert.equal(button(nodes,'取消本次采集'),undefined);assert.equal(posts(h).length,0);}finally{h.dispose();}}
});

test('a queued ordinary capture has not begun any of the five business steps',()=>{
 const value=progressModel.collectionProcess(starting({status:'queued',progress:null}));assert.ok(value.steps.every(step=>step.state==='pending'));assert.match(value.note,/已排队.*尚未开始读取商品/);assert.equal(value.finished,false);
});
