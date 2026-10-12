import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as intake from '../src/content/dashboard/shop-intake-model.js';
import * as categories from '../src/content/dashboard/shop-category-model.js';
import * as portfolio from '../src/content/dashboard/portfolio-model.js';

const id=(prefix,value)=>`${prefix}_${value.repeat(24)}`,shopA=id('shop','a'),shopB=id('shop','b'),targetA=id('target','c'),aliasA=id('target','d'),targetB=id('target','e');
const shops=[{shop_id:shopA,shop_name:'合成测试店 A'},{shop_id:shopB,shop_name:'合成测试店 B'}];
const complete=(shop,run)=>({shop_id:shop,run_id:run,status:'complete',end_boundary_observed:true,card_count:25,observed_to:'2026-10-08T03:00:00Z'});
const onboarding={id:`onboard_${'f'.repeat(32)}`,target_id:targetA,resolved_target_id:aliasA,shop_id:shopA,status:'ready',created_at:'2026-10-08T02:00:00Z'};
const target=(targetId,shopId,name,patch={})=>({target_id:targetId,shop_id:shopId,display_name:name,status:'observed',run_count:2,management_key:shopId,management_revision:2,shop_category:'unclassified',is_deleted:false,can_manage:true,can_delete:true,...patch});
const queries={competitor_shops:{rows:shops},competitor_targets:{rows:[target(targetA,shopA,'合成测试店 A',{onboarding}),target(aliasA,shopA,'合成测试店 A',{onboarding}),target(targetB,shopB,'合成测试店 B',{shop_category:'old'})]},runs:{rows:[complete(shopA,'run_a'),complete(shopB,'run_b')]}};
const directory=(deletedA=true,deletedB=false)=>({status:'ok',management_revision:2,targets:queries.competitor_targets.rows.map(row=>({...row,is_deleted:row.shop_id===shopA?deletedA:deletedB})),onboardings:[]});
const scope=data=>{const merged=intake.mergeShopDirectory(queries,data);return {merged,shops:portfolio.availableShops(merged),options:intake.shopSelectionOptions(merged,portfolio.availableShops(merged))};};

test('deleted shop and every verified alias disappear from selection without mutating reviewed history',()=>{
 const before=JSON.stringify(queries),{merged,shops:active,options}=scope(directory());
 assert.deepEqual(active,[shops[1]]);assert.deepEqual(options.choices,[shopB]);
 assert.equal(options.choices.includes(`target:${targetA}`),false);assert.equal(options.choices.includes(`target:${aliasA}`),false);
 assert.equal(merged.runs,queries.runs);assert.equal(merged.runs.rows.length,2);assert.equal(JSON.stringify(queries),before);
});

test('old deleted shop or target URLs stay in deleted state and cannot jump to a different shop',()=>{
 const {merged,shops:active}=scope(directory());
 for(const requested of [{shopId:shopA,targetId:''},{shopId:'',targetId:targetA},{shopId:'',targetId:aliasA}]){
  const selection=intake.resolveIntakeSelection(merged,requested,active);
  assert.equal(selection.state,'deleted');assert.equal(selection.canAnalyze,false);assert.equal(selection.shopId,'');assert.equal(selection.shop,null);assert.equal(selection.target.shop_id,shopA);assert.notEqual(selection.shopId,shopB);
 }
 const remaining=intake.resolveIntakeSelection(merged,{shopId:shopB,targetId:''},active);
 assert.equal(remaining.canAnalyze,true);assert.equal(remaining.shopId,shopB);assert.equal(remaining.shop.shop_name,'合成测试店 B');
});

test('deleting the last shop empties both published-shop and run-derived fallback directories',()=>{
 const data=directory(true,true),{merged,shops:active,options}=scope(data);
 assert.deepEqual(active,[]);assert.deepEqual(options.choices,[]);
 const selection=intake.resolveIntakeSelection(merged,{shopId:'',targetId:''},active);
 assert.equal(selection.canAnalyze,false);assert.equal(selection.shopId,'');
 const withoutShopQuery={competitor_targets:merged.competitor_targets,runs:queries.runs};
 assert.deepEqual(portfolio.availableShops(withoutShopQuery),[]);
 assert.equal(intake.resolveIntakeSelection(withoutShopQuery,{shopId:'',targetId:''},portfolio.availableShops(withoutShopQuery)).canAnalyze,false);
 assert.equal(queries.runs.rows.length,2,'original history remains independently available');
});

test('manual old/new category appears in the correct selector label while an untouched shop stays unchanged',()=>{
 const data=directory(false,false);data.targets=data.targets.map(row=>({...row,shop_category:row.shop_id===shopA?'new':row.shop_category}));
 const {merged,shops:active,options}=scope(data);
 assert.equal(options.choiceLabels[shopA],'合成测试店 A · 新店');assert.equal(options.choiceLabels[shopB],'合成测试店 B · 老店');
 const selection=intake.resolveIntakeSelection(merged,{shopId:shopB,targetId:''},active);assert.equal(selection.shopId,shopB);assert.equal(selection.target.shop_category,'old');
 assert.equal(queries.competitor_targets.rows[0].shop_category,'unclassified','no implicit reclassification in snapshot');
});

test('deleted targets cannot expose new-link collection control or published-data navigation',()=>{
 const {merged}=scope(directory()),selected=merged.competitor_targets.rows.find(row=>row.target_id===targetA);
 assert.equal(intake.readyShopTarget(merged,shopA),null);
 assert.equal(intake.targetDataHref({...selected,latest_collection:{shop_id:shopA,status:'complete',dashboard_built:true}},'http://localhost:8878/'),null);
 const restored=intake.mergeShopDirectory(queries,directory(false,false));
 assert.equal(intake.readyShopTarget(restored,shopA)?.shop_id,shopA);
 assert.equal(new URL(intake.targetDataHref({...selected,is_deleted:false,latest_collection:{shop_id:shopA,status:'complete',dashboard_built:true}},'http://localhost:8878/'),'http://localhost:8878').searchParams.get('pdd_shop'),shopA);
});

test('an authoritative directory does not resurrect targets removed from its latest projection',()=>{
 const data=directory();data.targets=data.targets.filter(row=>row.target_id!==aliasA);const merged=intake.mergeShopDirectory(queries,data);
 assert.equal(merged.competitor_targets.rows.some(row=>row.target_id===aliasA),false);
 const selection=intake.resolveIntakeSelection(merged,{shopId:'',targetId:aliasA},portfolio.availableShops(merged));
 assert.equal(selection.canAnalyze,false);assert.equal(selection.shopId,'');assert.equal(selection.state,'unknown');
});

test('an observed-shop tombstone removes its exact historical shop even if the conflicted row has no shop_id',()=>{
 const observedKey=`observed_${shopA}`,tombstone=target(observedKey,null,'合成历史身份冲突店',{management_key:observedKey,is_deleted:true,identity_conflict:true,status:'needs_identity'}),data=directory(false,false);
 data.targets.push(tombstone);
 assert.deepEqual([...intake.deletedManagedShopIds(data.targets)],[shopA]);
 const {merged,shops:active,options}=scope(data);assert.deepEqual(active,[shops[1]]);assert.deepEqual(options.choices,[shopB]);
 for(const requested of [{shopId:shopA,targetId:''},{shopId:'',targetId:targetA},{shopId:'',targetId:aliasA}]){const selection=intake.resolveIntakeSelection(merged,requested,active);assert.equal(selection.state,'deleted');assert.equal(selection.canAnalyze,false);assert.equal(selection.shopId,'');}
 assert.equal(intake.readyShopTarget(merged,shopA),null);assert.equal(intake.targetCoverage(merged.competitor_targets.rows[0],merged).canAnalyze,false);
 const fallback={runs:queries.runs,competitor_targets:merged.competitor_targets};assert.deepEqual(portfolio.availableShops(fallback).map(row=>row.shop_id),[shopB]);
});

test('a deleted unresolved target never hides another real shop using candidate identity clues',()=>{
 const unresolvedId=id('target','9'),data=directory(false,false),unresolved=target(unresolvedId,null,'合成待核实分享',{management_key:unresolvedId,is_deleted:true,identity_conflict:true,status:'needs_identity',candidate_shop_id:shopB});
 data.targets.push(unresolved);
 assert.deepEqual([...intake.deletedManagedShopIds(data.targets)],[]);
 const {merged,shops:active,options}=scope(data);assert.deepEqual(active,shops);assert.ok(options.choices.includes(shopA));assert.ok(options.choices.includes(shopB));
 const real=intake.resolveIntakeSelection(merged,{shopId:shopB,targetId:''},active);assert.equal(real.canAnalyze,true);assert.equal(real.shopId,shopB);
 const removed=intake.resolveIntakeSelection(merged,{shopId:'',targetId:unresolvedId},active);assert.equal(removed.state,'deleted');assert.equal(removed.canAnalyze,false);
});

const project=path.resolve(import.meta.dirname,'../..'),{loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const compiled=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/DashboardContent.jsx'),'utf8'),{commonjs:true});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
function harness(initial=directory(false,false),href=`http://localhost:8878/?pdd_view=warehouse&pdd_shop=${shopA}&f.run_id=run_a&view=1`){
 let cursor=0,data=initial;const states=[],history=[];
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return[states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];}};
 const jsx=(type,props)=>({type,props}),window={location:{href,search:new URL(href).search},history:{replaceState(_state,_title,value){history.push(value);window.location.href=new URL(value,window.location.href).href;window.location.search=new URL(window.location.href).search;}}};
 const publicApi=new Proxy({useDataApp:()=>({queries})},{get:(object,key)=>object[key]??key});
 const context={exports:{},module:{exports:{}},require:key=>key.endsWith('agent-workspace-model.js')?workspace:key.endsWith('business-presentation.js')?businessPresentation:key==='react'?{__esModule:true,default:react,...react}:key==='react/jsx-runtime'?{jsx,jsxs:jsx}:key==='../../data-app-public.jsx'?publicApi:key.endsWith('shop-intake-model.js')?intake:key.endsWith('portfolio-model.js')?portfolio:key.endsWith('ShopDirectory.jsx')?{useShopDirectory:()=>({directory:data,error:'',refresh(){},accept(next){data=next;return true;}})}:new Proxy({},{get:(_object,name)=>name}),window,URL,URLSearchParams,Object,Array,Set,Map,Boolean,Number,String};
 context.module.exports=context.exports;vm.runInNewContext(compiled,context,{filename:'DashboardContent.jsx'});
 const walk=(node,nodes)=>{if(Array.isArray(node))return node.forEach(value=>walk(value,nodes));if(!node||typeof node!=='object')return;nodes.push(node);walk(node.props?.children,nodes);};
 return{history,window,setDirectory(next){data=next;},render(){cursor=0;const nodes=[];walk(context.exports.DashboardContent(),nodes);return nodes;}};
}

test('Agent management handoff uses all shops while fresh deleted state prevents analysis and routes recovery back to Agent',()=>{
 const h=harness();let nodes=h.render();assert.equal(nodes.find(node=>node.type==='AgentSearch').props.shopId,shopA);
 nodes.find(node=>node.type==='StudioNavigation').props.onManage();nodes=h.render();assert.equal(nodes.find(node=>node.type==='AgentSearch').props.promptRequest.submit,true);assert.match(nodes.find(node=>node.type==='AgentSearch').props.promptRequest.text,/所有店铺及分类.*不要采集/);assert.equal(nodes.some(node=>node.type==='ShopManagement'),false);
 h.setDirectory(directory());nodes=h.render();assert.equal(nodes.some(node=>node.type==='WarehouseContent'||node.type==='CollectionControl'),false);assert.equal(nodes.find(node=>node.type==='AgentSearch').props.shopId,'');assert.equal(nodes.find(node=>node.type==='AgentSearch').props.selectedTarget.shop_id,shopA);
 nodes.find(node=>node.type==='StudioNavigation').props.onChange('portfolio','collection');nodes=h.render();assert.match(text(nodes),/已删除.*历史数据保留/);assert.equal(nodes.some(node=>node.type==='CollectionControl'||node.type==='ShopOnboardingControl'),false);
 nodes.find(node=>node.type==='button'&&text(node)==='让 Agent 帮我恢复').props.onClick();nodes=h.render();const agent=nodes.find(node=>node.type==='AgentSearch');assert.equal(agent.props.active,true);assert.equal(agent.props.promptRequest.submit,true);assert.match(agent.props.promptRequest.text,/已删除店铺.*恢复「合成测试店 A」.*核对/);assert.equal(new URL(h.window.location.href).searchParams.get('pdd_shop'),shopA);
});

test('deleting another shop preserves current analysis identity and its URL',()=>{
 const h=harness();h.render();h.setDirectory(directory(false,true));
 const nodes=h.render();assert.equal(nodes.find(node=>node.type==='AgentSearch').props.shopId,shopA);assert.equal(h.history.length,0);assert.equal(new URL(h.window.location.href).searchParams.get('pdd_shop'),shopA);
});

test('a deleted URL on reload cannot mount active analysis or silently fall back to the remaining store',()=>{
 for(const parameter of [`pdd_shop=${shopA}`,`pdd_target=${aliasA}`]){const h=harness(directory(),`http://localhost:8878/?pdd_view=warehouse&${parameter}`),nodes=h.render();assert.equal(nodes.some(node=>node.type==='WarehouseContent'||node.type==='CollectionControl'||node.type==='AgentVisualBoard'),false);const agent=nodes.find(node=>node.type==='AgentSearch');assert.equal(agent.props.shopId,'');assert.equal(agent.props.selectedTarget.is_deleted,true);assert.equal(agent.props.selectedTarget.shop_id,shopA);assert.equal(h.history.length,0);}
});

const directoryCompiled=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopDirectory.jsx'),'utf8'),{commonjs:true});
function directoryHarness(){
 let cursor=0,timer=0;const states=[],effects=[],requests=[],timers=new Map();
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return[states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];},useRef(initial){const index=cursor++;return states[index]??(states[index]={current:initial});},useEffect(effect,deps){const index=cursor++,prior=states[index];if(!prior||deps.some((value,i)=>value!==prior.deps[i])){states[index]={deps:[...deps],cleanup:prior?.cleanup};effects.push(()=>{states[index].cleanup?.();states[index].cleanup=effect();});}}};
 const context={exports:{},module:{exports:{}},require:key=>key.endsWith('business-presentation.js')?businessPresentation:key==='react'?react:key.endsWith('shop-category-model.js')?categories:key.endsWith('shop-intake-model.js')?{readIntakeJson:intake.readIntakeJson}:{},
  fetch:(url,options={})=>new Promise((resolve,reject)=>{assert.equal(url,'/__pdd_shop_directory');assert.equal(options.method,undefined);requests.push({url,options,resolve,reject});options.signal?.addEventListener('abort',()=>{const error=new Error('synthetic abort');error.name='AbortError';reject(error);},{once:true});}),
  setTimeout(fn,ms){const index=++timer;timers.set(index,{fn,ms});return index;},clearTimeout:index=>timers.delete(index),AbortController,Object,Array,Boolean,Number,Set,Error};
 context.module.exports=context.exports;vm.runInNewContext(directoryCompiled,context,{filename:'ShopDirectory.jsx'});
 const flush=()=>new Promise(resolve=>setImmediate(resolve)),render=()=>{cursor=0;const value=context.exports.useShopDirectory();effects.splice(0).forEach(effect=>effect());return value;};
 return{requests,timers,exports:context.exports,render,flush,async respond(index,data){requests[index].resolve({ok:true,status:200,json:async()=>data});await flush();},poll(){const pending=[...timers].find(([,value])=>value.ms===5000);assert.ok(pending,'the regular read-only directory poll remains scheduled');timers.delete(pending[0]);pending[1].fn();},dispose(){states.forEach(value=>value?.cleanup?.());timers.clear();}};
}
const withRevision=(data,revision)=>({...data,management_revision:revision,targets:data.targets.map(row=>({...row,management_revision:revision}))});

test('a pre-mutation late poll cannot resurrect a deleted store; new revision polling continues normally',async()=>{
 const h=directoryHarness(),before=withRevision(directory(false,false),1),after=directory(true,false);
 try{
  h.render();await h.respond(0,before);let state=h.render();assert.equal(state.directory.management_revision,1);assert.equal(state.directory.targets[0].is_deleted,false);
  h.poll();assert.equal(h.requests.length,2,'a poll initiated before mutation is in flight');
  assert.equal(state.accept(after),true);
  // Resolve the old request before React cleans up the prior effect: the epoch
  // guard itself must already preserve the accepted mutation receipt.
  await h.respond(1,before);state=h.render();assert.equal(state.directory,after);assert.equal(state.directory.targets[0].is_deleted,true);assert.equal(state.error,'');
  assert.equal(h.requests[1].options.signal.aborted,true);assert.equal(h.requests.length,3,'accept restarts polling against the current directory');
  await h.respond(2,after);state=h.render();assert.equal(state.directory.management_revision,2);assert.equal(state.directory.targets[0].is_deleted,true);
  h.poll();assert.equal(h.requests.length,4);await h.respond(3,after);state=h.render();assert.equal(state.directory,after);assert.equal(state.error,'');
  assert.equal(h.requests.every(request=>request.options.method===undefined),true);
 }finally{h.dispose();await h.flush();}
});

test('even a new polling generation rejects a lower management revision and keeps its next poll',async()=>{
 const h=directoryHarness(),after=directory(),before=withRevision(directory(false,false),1);
 try{
  let state=h.render();state.accept(after);state=h.render();await h.respond(1,before);state=h.render();assert.equal(state.directory,after);assert.equal(state.directory.targets[0].is_deleted,true);
  h.poll();await h.respond(2,after);state=h.render();assert.equal(state.directory.management_revision,2);assert.equal(state.directory.targets[0].is_deleted,true);
  assert.equal(state.accept(before),false,'an older direct receipt cannot replace the accepted management state');assert.equal(h.render().directory,after);
 }finally{h.dispose();await h.flush();}
});

test('directory validation accepts an exact observed-shop management key and rejects malformed keys or missing delete authority',()=>{
 const h=directoryHarness();try{
  const observedKey=id('observed_shop','a'),valid={status:'ok',management_revision:2,targets:[target(observedKey,shopA,'合成身份待核实店',{management_key:observedKey,identity_conflict:true})],onboardings:[]};
  assert.equal(h.exports.validateShopDirectory(valid),valid);
  for(const patch of [{management_key:'observed_shop_invalid'},{management_key:`observed_shop_${'g'.repeat(24)}`},{management_key:'other_'+ 'a'.repeat(24)},{can_delete:undefined},{can_delete:'true'}])assert.throws(()=>h.exports.validateShopDirectory({...valid,targets:[{...valid.targets[0],...patch}]}),/管理状态不完整/);
 }finally{h.dispose();}
});
