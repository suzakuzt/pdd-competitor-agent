import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import * as requestModel from '../src/content/dashboard/collection-request.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as progressModel from '../src/content/dashboard/collection-progress.js';
import * as skuModel from '../src/content/dashboard/sku-model.js';
import {dataUpdateTime} from '../src/content/dashboard/data-time.js';
const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const source=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/CollectionControls.jsx'),'utf8');
const shopId='shop_'+('a'.repeat(24)),jobId='collect_'+('b'.repeat(32)),captureId='capture_'+('c'.repeat(32));
const job={id:jobId,kind:'shop',shop_id:shopId,browser_mode:'local_chrome',status:'manual_review',reason:'capture_gate_requires_review',capture_lock_released:true,gate:{valid:true,status:'passed',coverage_drop_requires_review:true,captured_card_count:551,reference_card_count:552}};
const evidence={available:true,can_continue:true,shop_id:shopId,job_id:jobId,capture_job_id:captureId,snapshot_sha256:'d'.repeat(64),reference_run_id:'run_'+('e'.repeat(24)),current_count:551,reference_count:552,missing_count:1,added_count:0,missing_cards:[{observation_id:10662,title:'合成测试商品',sales_raw:'已抢1件'}],added_cards:[],technical_integrity_passed:true,accepted_into_history:false,dashboard_built:false};
const recovery={...job,id:'collect_'+('f'.repeat(32)),status:'running',reason:null,trigger:'coverage_review_recovery',recovery_of:jobId,capture_job_id:captureId,progress:{stage:'image_validation',cards:551,phase:'正在核对图片缓存和本轮主图'}};
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const response=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>data});
function harness(options={}){
 let cursor=0,shop=shopId;const states=[],effects=[],requests=[],intervals=new Map();let timer=0;
 const data={browser_mode:'local_chrome',local_worker_available:true,shop_id:shopId,latest_job:job,jobs:[job]};
 const react={useState(initial){const i=cursor++;if(!(i in states))states[i]=i===0?{url:`/__pdd_collection_status?shop_id=${shopId}`,value:data}:initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},useRef(initial){const i=cursor++;return states[i]??(states[i]={current:initial});},useEffect(effect,deps){const i=cursor++,previous=states[i];if(!previous||deps.some((value,index)=>value!==previous.deps[index])){states[i]={deps,cleanup:previous?.cleanup};effects.push(()=>{states[i].cleanup?.();states[i].cleanup=effect();});}}};
 const jsx=(type,props,key)=>({type,props,key});
 const context={exports:{},module:{exports:{}},require:id=>id.endsWith('business-presentation.js')?businessPresentation:id.endsWith('collection-request.js')?requestModel:id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id.endsWith('collection-progress.js')?progressModel:id.endsWith('sku-model.js')?skuModel:id.endsWith('data-time.js')?{dataUpdateTime}:{},fetch:async(url,init)=>{requests.push({url,init});if(options.fetch)return options.fetch(url,init,data);if(url.startsWith('/__pdd_collection_review?'))return response({review:{...evidence,...options.evidence}});if(init?.method==='POST'){data.latest_job=options.recovery||recovery;data.jobs=[data.latest_job,job];return response({job:data.latest_job},202);}return response(JSON.parse(JSON.stringify(data)));},setInterval:fn=>{intervals.set(++timer,fn);return timer;},clearInterval:id=>intervals.delete(id),window:{location:{reload(){}}},AbortController,Date,Number,Math,encodeURIComponent};
 context.module.exports=context.exports;vm.runInNewContext(compiler.transform(source,{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(item=>collect(item,nodes));if(!node||typeof node!=='object')return;if(typeof node.type==='function')return collect(node.type(node.props),nodes);nodes.push(node);collect(node.props?.children,nodes);};
 return {requests,data,render(){cursor=0;const nodes=[];collect(context.exports.CollectionControl({shopId:shop}),nodes);effects.splice(0).forEach(effect=>effect());return nodes;},async flush(){await new Promise(resolve=>setImmediate(resolve));},poll(){for(const fn of intervals.values())fn();},setShop(value){shop=value;},dispose(){for(const state of states)state?.cleanup?.();intervals.clear();}};
}
const continueButton=nodes=>nodes.find(node=>node.props?.className==='collection-review-continue');
async function mounted(options){const h=harness(options);h.render();await h.flush();return h;}

test('legacy saved capture explains dynamic daily counts and offers one continuation without a quantity confirmation',async()=>{
 const h=await mounted(),nodes=h.render();assert.equal(h.requests.some(request=>request.init?.method==='POST'),false);assert.equal(nodes.find(node=>node.props?.className==='collection-start').props.disabled,false);assert.match(text(nodes),/本轮 551 张 · 上次完整轮 552 张 · 减少 1 张/);assert.match(text(nodes),/合成测试商品.*原卡 #10662.*已抢1件/);assert.match(text(nodes),/按本轮实际记录每日更新，商品数量不是固定目标.*历史商品及图片继续保留/);assert.match(text(nodes),/复用封存继续检查主图.*保存数据.*更新数据舱/);assert.equal(text(continueButton(nodes)),'继续保存本轮');assert.equal(continueButton(nodes).props.disabled,false);assert.equal(nodes.some(node=>node.type==='input'&&node.props.type==='checkbox'),false);assert.equal(nodes.some(node=>node.type==='textarea'),false);assert.doesNotMatch(text(nodes),/确认本轮数量|需要确认商品数量|等待数量复核/);assert.equal(nodes.some(node=>node.props?.role==='progressbar'),false);
 const click=continueButton(nodes).props.onClick;await Promise.all([click(),click()]);const posts=h.requests.filter(request=>request.init?.method==='POST');assert.equal(posts.length,1);assert.equal(posts[0].url,'/__pdd_collection_review_continue');const payload=JSON.parse(posts[0].init.body);assert.equal(payload.job_id,jobId);assert.equal(payload.shop_id,shopId);assert.equal(payload.confirm,true);assert.equal(payload.current_count,551);assert.equal(payload.reference_count,552);assert.match(payload.review_note,/本轮 551 张.*参考轮 552 张/);assert.equal(h.requests.some(request=>request.url==='/__pdd_collection_start'),false);
 const active=h.render();assert.match(text(active),/正在核对图片缓存和本轮主图/);assert.equal(active.find(node=>node.props?.className==='collection-start').props.disabled,true);assert.equal(continueButton(active),undefined);assert.doesNotMatch(text(active),/本店采集完成，数据已更新/);h.dispose();
});
test('unavailable, failed integrity or mismatched review cannot trigger a continuation',async()=>{
 for(const evidence of [{can_continue:false},{technical_integrity_passed:false},{snapshot_sha256:'invalid'},{shop_id:'shop_'+('f'.repeat(24))},{job_id:'collect_'+('f'.repeat(32))},{available:false,can_continue:false}]){const h=await mounted({evidence}),button=continueButton(h.render());assert.ok(!button||button.props.disabled);if(button)await button.props.onClick();assert.equal(h.requests.some(request=>request.init?.method==='POST'),false);assert.doesNotMatch(text(h.render()),/本店采集完成，数据已更新/);h.dispose();}
});
test('continuation response must bind the selected shop, original review and preserved capture',async()=>{
 for(const patch of [{shop_id:'shop_'+('f'.repeat(24))},{recovery_of:'collect_'+('d'.repeat(32))},{capture_job_id:'capture_'+('e'.repeat(32))},{trigger:'schedule'}]){const h=await mounted({recovery:{...recovery,...patch}});await continueButton(h.render()).props.onClick();assert.match(text(h.render()),/继续保存任务与本店本轮记录不符/);assert.doesNotMatch(text(h.render()),/本店采集完成，数据已更新/);assert.equal(h.requests.filter(request=>request.init?.method==='POST').length,1);h.dispose();}
});
test('backend rejection retains the sealed review and shows the cause without a fresh crawl',async()=>{
 const h=await mounted({fetch:async(url,init,data)=>url.startsWith('/__pdd_collection_review?')?response({review:evidence}):init?.method==='POST'?response({message:'参考轮已变化，请重新核对本轮。'},409):response(data)});await continueButton(h.render()).props.onClick();assert.match(text(h.render()),/参考轮已变化，请重新核对本轮/);assert.match(text(h.render()),/本轮 551 张/);assert.equal(h.requests.filter(request=>request.init?.method==='POST').length,1);assert.equal(h.requests.some(request=>request.url==='/__pdd_collection_start'),false);h.dispose();
});
test('the process ends only after image verification, committed receipt and dashboard build from normal polling',async()=>{
 const h=await mounted();await continueButton(h.render()).props.onClick();h.data.latest_job={...recovery,progress:{stage:'dashboard_build',cards:551,phase:'正在更新数据舱'}};h.data.jobs=[h.data.latest_job,job];h.poll();await h.flush();assert.match(text(h.render()),/正在更新数据舱/);assert.doesNotMatch(text(h.render()),/本店采集完成，数据已更新/);
 h.data.latest_job={...recovery,status:'complete',dashboard_built:true,receipt:{ok:true,status:'finished',run_id:'run_'+('f'.repeat(24)),shop_id:shopId,snapshot_status:'complete',new_run:{status:'complete',cards:551,image_refs:551}},image_summary:{total:551,saved:551,missing:0,status:'complete'},ended_at:'2026-10-08T03:00:00Z'};h.data.jobs=[h.data.latest_job,job];h.poll();await h.flush();h.render();const done=h.render();assert.match(text(done),/本店采集完成，数据已更新/);assert.ok(text(done).includes('图片已齐 551 / 551 · 待补 0'));assert.match(text(done),/商品、主图、入库和数据舱更新均已完成/);h.dispose();
});
