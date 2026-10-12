import * as taskModel from '../src/content/dashboard/agent-task-model.js';
import test from 'node:test';
import * as intakeModel from '../src/content/dashboard/shop-intake-model.js';
import * as workspaceModel from '../src/content/dashboard/agent-workspace-model.js';
import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import * as guidance from '../src/content/dashboard/agent-guidance-model.js';
import * as operations from '../src/content/dashboard/agent-operation-model.js';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
function harness(name,{url,canAnalyze=true}={}){
 const source=fs.readFileSync(path.join(project,`dashboard/src/content/dashboard/${name}.jsx`),'utf8');let cursor=0;const states=[];
 const react={useMemo:fn=>fn(),useEffect(){},useRef:value=>({current:value}),useState(initial){const i=cursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];}};
 const jsx=(type,props)=>({type,props}),shared=new Proxy({useDataApp:()=>({queries:{},snapshot:{}})},{get:(obj,key)=>obj[key]??key});
 const context={exports:{},module:{exports:{}},require:id=>id.endsWith('agent-task-model.js')?taskModel:id.endsWith('agent-operation-model.js')?operations:id.endsWith('agent-guidance-model.js')?guidance:id.endsWith('business-presentation.js')?businessPresentation:id.endsWith('agent-workspace-model.js')?workspaceModel:id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?shared:id.endsWith('StudioNavigation.jsx')?{StudioNavigation:'StudioNavigation',StudioPageHeading:'StudioPageHeading'}:id.endsWith('ShopDirectory.jsx')?{useShopDirectory:()=>({directory:null,error:'',refresh(){}})}:id.endsWith('portfolio-model.js')?{availableShops:()=>[{shop_id:'A',shop_name:'合成店'}]}:id.endsWith('shop-intake-model.js')?{...intakeModel,resolveIntakeSelection:()=>({canAnalyze,shopId:canAnalyze?'A':'',shop:canAnalyze?{shop_id:'A',shop_name:'合成店'}:null,state:canAnalyze?'ready':'unknown'})}:id.endsWith('ShopIntake.jsx')?{ShopTargetList:'ShopTargetList',ShopTargetEmpty:'ShopTargetEmpty'}:id.endsWith('ShopOnboarding.jsx')?{ShopLinkIntake:'ShopLinkIntake',ShopOnboardingControl:'ShopOnboardingControl'}:id.endsWith('CollectionControls.jsx')?{CollectionControl:'CollectionControl'}:{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},URL,URLSearchParams,Map,Set,Date,Number,String,Boolean,Array,Object};
 const urls=[];if(url){const location=new URL(url);context.window={location,history:{replaceState(_state,_title,value){urls.push(value);context.window.location=new URL(value,location);}}};}
 context.module.exports=context.exports;vm.runInNewContext(compiler.transform(source,{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(n=>collect(n,nodes));if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 const visible=(node,nodes)=>{if(Array.isArray(node))return node.forEach(n=>visible(n,nodes));if(!node||typeof node!=='object'||node.props?.hidden)return;nodes.push(node);visible(node.props?.children,nodes);};
 return {collect,urls,render(props={},visibleOnly=false){cursor=0;const nodes=[];(visibleOnly?visible:collect)(context.exports[name]({shopId:'A',shopName:'合成店',...props}),nodes);return nodes;}};
}
test('one workbench conversation stays mounted but specialised pages display only their own tools',()=>{
 const h=harness('DashboardContent');let nodes=h.render({},true);assert.equal(nodes.filter(n=>n.type==='AgentSearch').length,1);assert.equal(nodes.some(n=>n.type==='WarehouseContent'),false);
 const navigate=nodes.find(n=>n.props?.id==='pdd-workspace-views').props.onChange;
 for(const [view,component] of [['products','ProductPool'],['profit','ProfitWorkbench'],['portfolio','CollectionControl'],['history','WarehouseContent'],['research','MarketResearchContent']]){
  navigate(view);nodes=h.render({},true);assert.equal(nodes.filter(n=>n.type==='AgentSearch').length,0,view);assert.ok(nodes.some(n=>n.type===component),view);assert.equal(nodes.some(n=>n.type==='AgentVisualShortcuts'||n.type==='AgentVisualBoard'),false,view);assert.equal(h.render().filter(n=>n.type==='AgentSearch').length,1,'keep conversation receipts');
 }
 navigate('warehouse');assert.equal(h.render({},true).filter(n=>n.type==='AgentSearch').length,1);
});

test('the home opens with conversation first and mounts the daily brief only on explicit expansion',()=>{
 const h=harness('DashboardContent');let nodes=h.render({},true),agent=nodes.find(node=>node.type==='AgentSearch'),drawer=nodes.find(node=>node.props?.className==='agent-workbench-insights');
 assert.ok(agent);assert.ok(drawer);assert.equal(drawer.props.open,false);assert.equal(nodes.some(node=>node.type==='AgentDailyBrief'),false);
 assert.ok(nodes.indexOf(agent)<nodes.indexOf(drawer));assert.equal(nodes.some(node=>node.type==='AgentVisualBoard'||node.type==='AgentVisualShortcuts'),false);
 drawer.props.onToggle({currentTarget:{open:true}});nodes=h.render({},true);const daily=nodes.find(node=>node.type==='AgentDailyBrief');assert.ok(daily);assert.equal(daily.props.active,true);
 nodes.find(node=>node.props?.className==='agent-workbench-insights').props.onToggle({currentTarget:{open:false}});nodes=h.render({},true);assert.equal(nodes.some(node=>node.type==='AgentDailyBrief'),false);assert.equal(nodes.filter(node=>node.type==='AgentSearch').length,1);
});

test('expanded daily decision callbacks bind exact shop and saved trial while retaining the same Agent',()=>{
 const h=harness('DashboardContent');h.render({},true).find(node=>node.props?.className==='agent-workbench-insights').props.onToggle({currentTarget:{open:true}});
 const nodes=h.render({},true),daily=nodes.find(node=>node.type==='AgentDailyBrief');
 assert.ok(daily);assert.equal(daily.props.active,true);
 const trial={trial_id:'12345678-1234-1234-1234-123456789abc',revision:2,shop_id:'A',observation_id:91};
 daily.props.onAsk('核对试卖结果',undefined,'A',trial);
 const next=h.render({},true),agent=next.find(node=>node.type==='AgentSearch');assert.equal(next.filter(node=>node.type==='AgentSearch').length,1);assert.equal(agent.props.promptRequest.text,'核对试卖结果');assert.equal(agent.props.promptRequest.submit,true);assert.equal(agent.props.promptRequest.shopId,'A');assert.equal(agent.props.promptRequest.trialRef,trial);assert.equal(agent.props.promptRequest.observationId,undefined);
});
test('product assistant starts closed and opens concise labels with explicit ranking meanings',()=>{
 const h=harness('AgentSearch');let nodes=h.render();const heading=nodes.find(n=>n.props?.className==='pdd-agent-heading');assert.equal(heading.props['aria-expanded'],false);assert.match(text(heading),/商品助手/);assert.match(text(heading),/查销量 · 看增长/);assert.equal(nodes.some(n=>n.type==='input'),false);heading.props.onClick();nodes=h.render();assert.match(nodes.find(n=>n.type==='input').props.placeholder,/哪些商品在增长/);const suggestions=nodes.find(n=>n.props?.className==='pdd-agent-suggestions');assert.deepEqual(Array.from(suggestions.props.children,text),['增长观察','销量前5','首次发现','第2项商品来源']);assert.match(text(nodes.find(n=>n.props?.className==='pdd-agent-query-note')),/销量排行看累计销量（含已拼、已抢）；增长观察看前后变化/);assert.match(text(nodes),/首次发现不等于刚上架/);assert.doesNotMatch(text(nodes),/排名按已拼销量从多到少/);
});
test('current-shop capture shortcut stays visible without opening product queries',()=>{
 const h=harness('AgentSearch'),nodes=h.render(),shortcut=nodes.find(node=>node.type==='AgentCollectionShortcut');
 assert.ok(shortcut);assert.equal(shortcut.props.shopId,'A');assert.equal(shortcut.props.shopName,'合成店');assert.equal(nodes.some(node=>node.type==='input'),false);
 nodes.find(node=>node.props?.className==='pdd-agent-heading').props.onClick();assert.equal(h.render().filter(node=>node.type==='AgentCollectionShortcut').length,1);
});
test('workspace chat starts visible and keeps business communication available without a selected shop',()=>{
 const h=harness('AgentSearch'),props={mode:'workspace',view:'research',shopId:'',shopName:''};
 let nodes=h.render(props);assert.equal(nodes.some(n=>n.type==='textarea'),true);assert.equal(nodes.some(n=>n.props?.className==='pdd-agent-heading'),false);assert.equal(nodes.some(n=>n.type==='AgentCollectionShortcut'),false);
 nodes.find(n=>n.type==='textarea').props.onChange({target:{value:'管理店铺'}});nodes=h.render(props);assert.equal(nodes.find(n=>n.type==='textarea').props.value,'管理店铺');assert.equal(nodes.some(n=>n.type==='AgentAnswer'),false);
});

test('shop management entry delegates the all-shop directory to the single Agent conversation and removes global controls',()=>{
 for(const canAnalyze of [true,false]){
  const h=harness('DashboardContent',{url:'http://127.0.0.1:8878/?pdd_view=products&pdd_tool=archive',canAnalyze});let nodes=h.render({},true);
  const heading=nodes.find(node=>node.type==='StudioPageHeading');assert.equal(heading.props.children,undefined);
  assert.equal(nodes.some(node=>node.type==='Dropdown'||node.type==='ShopManagement'),false);
  nodes.find(node=>node.type==='StudioNavigation').props.onManage();nodes=h.render({},true);
  const agent=nodes.find(node=>node.type==='AgentSearch');assert.equal(agent.props.active,true);assert.equal(agent.props.promptRequest.submit,true);assert.equal(agent.props.promptRequest.sourceLabel,'店铺与分类');
  assert.equal(agent.props.promptRequest.text,'列出所有店铺及分类，先让我选择要查看或管理哪家店铺，不要采集。');
  assert.equal(new URL(h.urls.at(-1),'http://127.0.0.1:8878').searchParams.get('pdd_view'),'warehouse');
  assert.equal(nodes.filter(node=>node.type==='AgentSearch').length,1);assert.equal(nodes.some(node=>node.type==='ShopManagement'),false);
 }
});
test('specialised commands open real primary tools rather than the repeated chat or a closed more-tools drawer',()=>{
 const h=harness('DashboardContent');let nodes=h.render();const agent=nodes.find(n=>n.type==='AgentSearch');
 for(const [message,component] of [['打开试品测算','ProfitWorkbench'],['打开商品档案','ProductTables'],['打开商品筛选','ProductPool'],['查看明星与活动','ArtistResearchContent'],['查看新星观察','HeatWatchContent'],['打开变化图表','NewArrivalsContent']]){
  agent.props.onAction(workspaceModel.workspaceCommand(message));nodes=h.render({},true);assert.ok(nodes.some(n=>n.type===component),message);assert.equal(nodes.some(n=>n.type==='AgentSearch'),false);assert.equal(nodes.some(n=>n.props?.className==='agent-tools-drawer'),false);
 }
 agent.props.onAction(workspaceModel.workspaceCommand('打开采集控制'));nodes=h.render({},true);assert.equal(nodes.filter(n=>n.type==='CollectionControl').length,1);assert.equal(nodes.filter(n=>n.type==='ShopTargetList').length,1);
});
test('specialised tool choices preserve the current shop and mount only the selected tool',()=>{
 const h=harness('DashboardContent');let nodes=h.render();const navigate=nodes.find(n=>n.props?.id==='pdd-workspace-views').props.onChange;
 for(const [view,choices] of [['products',[['filter','ProductPool'],['archive','ProductTables']]],['portfolio',[['collection','CollectionControl'],['compare','PortfolioContent']]],['research',[['calendar','MarketResearchContent'],['artists','ArtistResearchContent'],['heat','HeatWatchContent']]],['history',[['tracking','WarehouseContent'],['changes','NewArrivalsContent']]]]){
  navigate(view);
  for(const [tool,component] of choices){nodes=h.render({},true);nodes.find(n=>n.type==='SegmentedControl'&&n.props.label==='本模块工具').props.onChange(tool);nodes=h.render({},true);const rendered=nodes.find(n=>n.type===component);assert.ok(rendered,`${view}/${tool}`);if(!['MarketResearchContent','HeatWatchContent'].includes(component))assert.equal(rendered.props.shopId,'A');for(const [,other] of choices)if(other!==component)assert.equal(nodes.some(n=>n.type===other),false,other);}
 }
});
test('old product and intelligence URLs reopen their exact tools and are safe without a selected shop',()=>{
 for(const [view,component,available] of [['pool','ProductPool',false],['artists','ArtistResearchContent',false],['heat','HeatWatchContent',true],['research','MarketResearchContent',true]]){
  const h=harness('DashboardContent',{url:`http://127.0.0.1:8878/?pdd_view=${view}`,canAnalyze:false}),nodes=h.render({},true);assert.equal(nodes.some(n=>n.type===component),available,view);assert.equal(nodes.some(n=>n.type==='AgentSearch'),false);if(!available)assert.equal(nodes.some(n=>n.type==='ShopTargetEmpty'),true);
 }
});
test('old collection exception deep links show the collection control and no other shop tools',()=>{
 const h=harness('DashboardContent',{url:'http://127.0.0.1:8878/?pdd_view=warehouse&pdd_shop=shop_cccccccccccccccccccccccc#collection-control-shop_cccccccccccccccccccccccc'}),nodes=h.render({},true);
 assert.equal(nodes.some(n=>n.type==='CollectionControl'),true);assert.equal(nodes.some(n=>n.type==='AgentSearch'),false);assert.equal(nodes.some(n=>n.type==='ProductPool'||n.type==='WarehouseContent'),false);
});
test('retained exact-shop component callbacks preserve the current tool without a global shop dropdown',()=>{
 for(const [query,view,tool,component] of [['pdd_view=products&pdd_tool=archive','products','archive','ProductTables'],['pdd_view=portfolio&pdd_tool=compare','portfolio','compare','PortfolioContent']]){
  const h=harness('DashboardContent',{url:`http://127.0.0.1:8878/?${query}`}),nodes=h.render({},true);assert.equal(nodes.some(n=>n.type==='Dropdown'),false);nodes.find(n=>n.type===component).props.onSelectShop('A');const params=new URL(h.urls.at(-1),'http://127.0.0.1:8878').searchParams;assert.equal(params.get('pdd_view'),view);assert.equal(params.get('pdd_tool'),tool);assert.equal(params.get('pdd_shop'),'A');
 }
});
test('query result drilldown routes to exact-shop filtered cards and refuses an unregistered shop',()=>{
 const h=harness('DashboardContent'),agent=h.render().find(n=>n.type==='AgentSearch');agent.props.onDrilldown({shop_id:'other',observation_ids:[9]});assert.equal(h.render({},true).some(n=>n.type==='ProductPool'),false);
 agent.props.onDrilldown({shop_id:'A',run_id:'run-test',observation_ids:[3,8]});const pool=h.render({},true).find(n=>n.type==='ProductPool');assert.equal(pool.props.shopId,'A');assert.deepEqual(Array.from(pool.props.drilldown.observation_ids),[3,8]);
});

test('Agent module receipts navigate only an active registered exact shop',()=>{
 const h=harness('DashboardContent'),agent=h.render().find(node=>node.type==='AgentSearch');
 agent.props.onAction({action:'tools',view:'products',tool:'archive',shopId:'other',label:'商品档案'});assert.equal(h.render({},true).some(node=>node.type==='ProductTables'),false);
 agent.props.onAction({action:'tools',view:'products',tool:'archive',shopId:'A',label:'商品档案'});const nodes=h.render({},true);assert.equal(nodes.find(node=>node.type==='ProductTables').props.shopId,'A');assert.equal(nodes.some(node=>node.type==='AgentSearch'),false);assert.equal(h.render().filter(node=>node.type==='AgentSearch').length,1);
});

test('workbench owns only conversation results and keeps full-shop browsing in the product module',()=>{
 const h=harness('DashboardContent');let nodes=h.render();
 assert.equal(nodes.some(node=>['AgentVisualBoard','AgentVisualShortcuts'].includes(node.type)),false);
 assert.equal(nodes.filter(node=>node.type==='AgentSearch').length,1);assert.equal(nodes.find(node=>node.type==='AgentSearch').props.active,true);
 nodes.find(node=>node.props?.id==='pdd-workspace-views').props.onChange('products');nodes=h.render();
 assert.equal(nodes.find(node=>node.type==='AgentSearch').props.active,false);assert.equal(nodes.filter(node=>node.type==='ProductPool').length,1);
});

test('decision layout CSS passes the canonical scoped parser',()=>{
 for(const name of ['agent-insight-brief.css','agent-search.css','agent-task.css','agent-workspace.css'])compiler.parseCss(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard',name),'utf8'));
});
