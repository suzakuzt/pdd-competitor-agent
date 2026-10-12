import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as intake from '../src/content/dashboard/shop-intake-model.js';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
const root=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(root,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const file=path.join(root,'dashboard/src/content/dashboard/DashboardContent.jsx');
const compiled=compiler.transform(fs.readFileSync(file,'utf8'),{commonjs:true});
const shopId='shop_'+'a'.repeat(24),targetId='target_'+'b'.repeat(24);
const target={target_id:targetId,shop_id:shopId,display_name:'合成宠物店',status:'observed',shop_category:'pets'};
const queries={competitor_targets:{rows:[{...target,display_name:'旧名称'}]},runs:{rows:[{shop_id:shopId,run_id:'run_synthetic',status:'complete',end_boundary_observed:true}]}};
const directory={status:'ok',targets:[target],onboardings:[],categories:[{id:'pets',name:'宠物'}]};
const text=node=>typeof node==='string'?node:Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
const flatten=node=>Array.isArray(node)?node.flatMap(flatten):node&&typeof node==='object'?[node,...flatten(node.props?.children)]:[];
function harness({href=`http://127.0.0.1:8878/?pdd_view=portfolio&pdd_tool=collection&pdd_shop=${shopId}`,data=directory}={}){
 let cursor=0;const states=[],urls=[];
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];}};
 const window={location:new URL(href),history:{replaceState(_state,_title,value){urls.push(value);window.location=new URL(value,window.location);}}},jsx=(type,props)=>({type,props});
 const shared=new Proxy({useDataApp:()=>({queries})},{get:(object,key)=>object[key]??key});
 const modules={'shop-intake-model.js':intake,'agent-workspace-model.js':workspace,'portfolio-model.js':{availableShops:()=>[{shop_id:shopId,shop_name:'合成宠物店'}]},'ShopDirectory.jsx':{useShopDirectory:()=>({directory:data,error:'',refresh(){}})}};
 const exports={};vm.runInNewContext(compiled,{exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?shared:modules[path.basename(id)]||new Proxy({},{get:(_object,key)=>key}),window,URL,URLSearchParams,Map,Set,Date,Number,String,Boolean,Array,Object});
 return {urls,window,render(){cursor=0;return flatten(exports.DashboardContent());}};
}
const panel=(nodes,kind)=>nodes.find(node=>node.props?.className===`collection-workspace-panel collection-workspace-${kind}`);
test('collection opens with a compact batch entry and the shop directory before current-shop controls',()=>{
 const h=harness(),nodes=h.render(),batch=panel(nodes,'batch'),current=panel(nodes,'current'),list=nodes.find(node=>node.type==='ShopTargetList');
 assert.equal(batch.type,'details');assert.equal(Boolean(batch.props.open),false);assert.equal(current.props.open,false);
 assert.ok(nodes.indexOf(batch)<nodes.indexOf(list));assert.ok(nodes.indexOf(list)<nodes.indexOf(current));
 assert.ok(nodes.find(node=>node.type==='BatchCollectionControl'));assert.ok(nodes.find(node=>node.type==='CollectionControl'));
 assert.match(text(current),/当前店铺 · 合成宠物店/);assert.equal(h.urls.length,0);
 assert.equal(list.props.managementTargets[0].display_name,'合成宠物店');assert.deepEqual({...list.props.categoryLabels},{...intake.mergeShopDirectory(queries,directory).shopCategories});
 list.props.onManage();const managed=h.render(),agent=managed.find(node=>node.type==='AgentSearch');assert.equal(agent.props.active,true);assert.equal(agent.props.promptRequest.submit,true);assert.match(agent.props.promptRequest.text,/列出所有店铺及分类.*不要采集/);assert.equal(managed.some(node=>node.type==='ShopManagement'),false);
});
test('selecting an exact shop opens and focuses its existing controls without starting collection',()=>{
 const h=harness();h.render().find(node=>node.type==='ShopTargetList').props.onSelectTarget(targetId);
 let nodes=h.render(),current=panel(nodes,'current');assert.equal(current.props.open,true);
 assert.equal(new URL(h.window.location).searchParams.get('pdd_target'),targetId);assert.equal(new URL(h.window.location).searchParams.has('pdd_shop'),false);
 assert.equal(nodes.find(node=>node.type==='CollectionControl').props.shopId,shopId);
 const calls=[];current.props.ref({scrollIntoView:options=>calls.push(['scroll',options.block]),querySelector:selector=>({focus:options=>calls.push([selector,options.preventScroll])})});
 assert.deepEqual(calls,[['scroll','start'],['summary',true]]);nodes=h.render();panel(nodes,'current').props.ref({scrollIntoView:()=>calls.push(['unexpected'])});assert.equal(calls.length,2);
 panel(nodes,'current').props.onToggle({currentTarget:{open:false}});assert.equal(panel(h.render(),'current').props.open,false);
});
test('existing exception links expose original exact-shop recovery controls immediately',()=>{
 const h=harness({href:`http://127.0.0.1:8878/?pdd_view=warehouse&pdd_shop=${shopId}#collection-control-${shopId}`}),nodes=h.render();
 assert.equal(panel(nodes,'current').props.open,true);assert.equal(nodes.find(node=>node.type==='CollectionControl').props.shopId,shopId);assert.equal(h.urls.length,0);
 assert.equal(nodes.find(node=>node.props?.className==='agent-workbench-chat').props.hidden,true);
});
test('Agent collection navigation explicitly expands the current control and deleted shops retain recovery only',()=>{
 const h=harness({href:`http://127.0.0.1:8878/?pdd_view=warehouse&pdd_shop=${shopId}`});
 h.render().find(node=>node.type==='AgentSearch').props.onAction({action:'collection'});assert.equal(panel(h.render(),'current').props.open,true);
 const removed=harness({data:{...directory,targets:[{...target,is_deleted:true}]}}),nodes=removed.render();
 assert.equal(nodes.some(node=>node.type==='CollectionControl'),false);assert.match(text(panel(nodes,'current')),/已删除/);
});
test('collection workspace styling compiles within authored scope',()=>{
 const css=fs.readFileSync(path.join(root,'dashboard/src/content/dashboard/collection-workspace.css'),'utf8');compiler.parseCss(css);assert.doesNotMatch(css,/(?:^|\n)\s*(?:html|body|:root)\b/);
});
