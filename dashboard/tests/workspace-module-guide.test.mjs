import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import * as intake from '../src/content/dashboard/shop-intake-model.js';

const root=path.resolve(import.meta.dirname,'../..'),content=path.join(root,'dashboard/src/content/dashboard');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(root,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
const flatten=node=>!node||typeof node!=='object'?[]:Array.isArray(node)?node.flatMap(flatten):[node,...flatten(node.props?.children)];
const jsx=(type,props,key)=>({type,key,props});
const A='shop_'+'a'.repeat(24),B='shop_'+'b'.repeat(24),shops=[{shop_id:A,shop_name:'合成店'},{shop_id:B,shop_name:'合成乙店'}];
function harness(file,{canAnalyze=true}={}){
 let cursor=0;const states=[],actions=[];
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],next=>states[index]=typeof next==='function'?next(states[index]):next];}};
 const modules={'agent-workspace-model.js':workspace,'shop-intake-model.js':{...intake,resolveIntakeSelection:(_queries,requested)=>{const shop=shops.find(row=>row.shop_id===(requested.shopId||A));return {canAnalyze,shopId:canAnalyze?shop?.shop_id||'':'',shop:canAnalyze?shop:null,state:canAnalyze?'ready':'unknown'};}},'portfolio-model.js':{availableShops:()=>shops},'ShopDirectory.jsx':{useShopDirectory:()=>({directory:null,error:'',refresh(){}})},'ShopIntake.jsx':{ShopTargetList:'ShopTargetList',ShopTargetEmpty:'ShopTargetEmpty'},'ShopOnboarding.jsx':{ShopLinkIntake:'ShopLinkIntake',ShopOnboardingControl:'ShopOnboardingControl'},'CollectionControls.jsx':{CollectionControl:'CollectionControl'}};
 const shared=new Proxy({useDataApp:()=>({queries:{}})},{get:(object,key)=>object[key]??key}),exports={};
 vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,file+'.jsx'),'utf8'),{commonjs:true}),{exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?shared:modules[path.basename(id)]||{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},Date,URL,URLSearchParams,Array,Object,String,Boolean,Map,Set});
 return {actions,render(props={}){cursor=0;return flatten(exports[file]({...props,onAsk:request=>actions.push(request)}));}};
}

test('each specialist tool explains its input and result with one workbench handoff',()=>{
 for(const [view,tools] of [...Object.entries(workspace.WORKSPACE_TOOLS),['profit',[{id:''}]]]){
  for(const {id:tool} of tools){
   const guide=workspace.workspaceModuleGuide(view,tool),h=harness('WorkspaceModuleGuide'),nodes=h.render({view,tool,canAnalyze:true});
   assert.ok(guide.input&&guide.output&&guide.sourceLabel,`${view}/${tool}`);
   assert.match(text(nodes),new RegExp(guide.input));assert.match(text(nodes),new RegExp(guide.output));
   assert.equal(nodes.filter(node=>node.type==='button').length,1);
   assert.equal(nodes.some(node=>node.type==='form'||node.type==='textarea'),false);
   nodes.find(node=>node.type==='button').props.onClick();
   assert.equal(h.actions.length,1);assert.equal(h.actions[0].text,guide.prompt);assert.equal(h.actions[0].sourceLabel,guide.sourceLabel);
  }
 }
});

test('collection handoff always asks for target selection and does not infer the analysis shop',()=>{
 for(const canAnalyze of [false,true]){
  const request=workspace.workspaceTaskRequest('portfolio','collection',canAnalyze);
  assert.equal(request.text,'采集');assert.equal('shopId' in request,false);assert.equal('confirmation_token' in request,false);
  assert.doesNotMatch(request.text,/当前|本店|合成店/);
 }
 assert.equal(workspace.workspaceTaskRequest('products','filter',false).text,'帮我选品');
 assert.equal(workspace.workspaceTaskRequest('history','tracking',false).text,'帮我选品');
});

test('legacy tool identities remain exact and malformed destinations cannot create handoffs',()=>{
 assert.equal(workspace.workspaceModuleGuide('artists').sourceLabel,'情报日历 · 人物与商品');
 assert.equal(workspace.workspaceModuleGuide('pool').sourceLabel,'商品库 · 商品筛选');
 for(const view of ['warehouse','__proto__','constructor',null,{}])assert.equal(workspace.workspaceTaskRequest(view),null);
 const guide=workspace.workspaceModuleGuide('products','filter');guide.prompt='unsafe';
 assert.equal(workspace.workspaceTaskRequest('products','filter',true).text,'热销前5');
});

test('specialist handoff opens the existing conversation and only fills a source-labelled draft',()=>{
 const h=harness('DashboardContent');let nodes=h.render();
 const firstAgent=nodes.find(node=>node.type==='AgentSearch'),navigate=nodes.find(node=>node.props.id==='pdd-workspace-views').props.onChange;
 navigate('products','filter');nodes=h.render();
 assert.equal(nodes.find(node=>node.props.className==='agent-workbench-chat').props.hidden,true);
 assert.equal(nodes.filter(node=>node.type==='AgentSearch').length,1);
 const module=nodes.find(node=>node.type==='WorkspaceModuleGuide'),request=workspace.workspaceTaskRequest(module.props.view,module.props.tool,module.props.canAnalyze);
 module.props.onAsk(request);nodes=h.render();
 const agent=nodes.find(node=>node.type==='AgentSearch');
 assert.equal(nodes.find(node=>node.props.className==='agent-workbench-chat').props.hidden,false);
 assert.equal(firstAgent.key,undefined);assert.equal(agent.key,undefined,'the single workspace instance survives page shop changes');
 assert.equal(agent.props.shopId,firstAgent.props.shopId);
 assert.equal(agent.props.promptRequest.text,'查看「合成店」：热销前5');assert.equal(agent.props.promptRequest.sourceLabel,'商品库 · 商品筛选');
 assert.equal(agent.props.promptRequest.observationId,undefined);
 assert.equal(agent.props.promptRequest.submit,false,'ordinary specialist handoffs remain editable drafts');
 assert.equal(nodes.some(node=>node.type==='WorkspaceModuleGuide'),false);
});

test('manually selecting a different shop in an exact-shop module binds the Agent draft to that shop name',()=>{
 const h=harness('DashboardContent');let nodes=h.render();const first=nodes.find(node=>node.type==='AgentSearch');assert.equal(first.props.shopId,A);
 nodes.find(node=>node.props.id==='pdd-workspace-views').props.onChange('products','archive');nodes=h.render();nodes.find(node=>node.type==='ProductTables').props.onSelectShop(B);nodes=h.render();
 assert.equal(nodes.find(node=>node.type==='ProductTables').props.shopId,B);const module=nodes.find(node=>node.type==='WorkspaceModuleGuide'),request=workspace.workspaceTaskRequest(module.props.view,module.props.tool,module.props.canAnalyze);module.props.onAsk(request);nodes=h.render();
 const agent=nodes.find(node=>node.type==='AgentSearch');assert.equal(agent.props.active,true);assert.equal(agent.key,first.key);assert.equal(agent.props.shopId,B);assert.equal(agent.props.promptRequest.shopId,B);assert.equal(agent.props.promptRequest.text,'查看「合成乙店」：最新一轮采到了什么');assert.equal(agent.props.promptRequest.sourceLabel,'商品库 · 商品档案');assert.equal(agent.props.promptRequest.submit,false);assert.doesNotMatch(agent.props.promptRequest.text,/查看「合成店」/);
});

test('collection and other non-data module handoffs keep their original drafts without inferred shop names',()=>{
 for(const [view,tool] of [['portfolio','collection'],['portfolio','compare'],['profit',''],['research','calendar'],['research','heat']]){
  const h=harness('DashboardContent');let nodes=h.render();nodes.find(node=>node.props.id==='pdd-workspace-views').props.onChange(view,tool);nodes=h.render();const module=nodes.find(node=>node.type==='WorkspaceModuleGuide'),request=workspace.workspaceTaskRequest(view,tool,true);module.props.onAsk(request);nodes=h.render();const draft=nodes.find(node=>node.type==='AgentSearch').props.promptRequest;
  assert.equal(draft.text,request.text);assert.equal(draft.submit,false);assert.doesNotMatch(draft.text,/查看「|合成店/);if(tool==='collection')assert.equal(draft.text,'采集');
 }
 const h=harness('DashboardContent',{canAnalyze:false});let nodes=h.render();nodes.find(node=>node.props.id==='pdd-workspace-views').props.onChange('products','filter');nodes=h.render();const module=nodes.find(node=>node.type==='WorkspaceModuleGuide');module.props.onAsk(workspace.workspaceTaskRequest('products','filter',false));const draft=h.render().find(node=>node.type==='AgentSearch').props.promptRequest;assert.equal(draft.text,'帮我选品');assert.equal(draft.submit,false);
});

test('module guide JSX and its scoped layout compile with the canonical runtime',()=>{
 compiler.parseJavaScript(compiler.transform(fs.readFileSync(path.join(content,'WorkspaceModuleGuide.jsx'),'utf8'),{commonjs:false}));
 compiler.parseCss(fs.readFileSync(path.join(content,'workspace-module-guide.css'),'utf8'));
});
