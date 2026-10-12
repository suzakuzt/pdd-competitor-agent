import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as intake from '../src/content/dashboard/shop-intake-model.js';
import * as portfolio from '../src/content/dashboard/portfolio-model.js';
import * as model from '../src/content/dashboard/market-research-model.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const dashboardSource=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/DashboardContent.jsx'),'utf8');
const researchSource=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/MarketResearchContent.jsx'),'utf8');
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const walk=(node,nodes)=>{if(Array.isArray(node))return node.forEach(value=>walk(value,nodes));if(!node||typeof node!=='object')return;nodes.push(node);for(const key of ['children','filters','headerControls'])walk(node.props?.[key],nodes);};
const flatten=node=>{const result=[];walk(node,result);return result;};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const query=rows=>({rows,source:{label:'SYNTHETIC TEST ONLY',tables:['synthetic_market_research'],revision:1,snapshot_sha256:'a'.repeat(64),as_of_date:'2026-10-01',executedAt:'2026-10-01T01:00:00Z'}});
const asOf='2026-10-08';
const savedRecord={record_id:'synthetic_1',kind:'birthday',title:'合成角色生日',ip_name:'合成作品',ip_category:'anime',character_name:'合成角色',birthday_month_day:'11-01',date_precision:'day',verification:'verified',source_url:'https://example.com/birthday',source_name:'合成公告',checked_at:'2026-10-08T10:00:00+08:00',product_notes:'',lead_days:21,followup_state:'watching'};
const envelope={status:'ok',revision:3,snapshot_sha256:'f'.repeat(64),as_of_date:asOf,records:[savedRecord],summary:{}};
const json=(data,status=200)=>({ok:status<400,status,json:async()=>data});

function dashboardHarness({href='http://localhost:8878/?pdd_view=research',queries={},directory={targets:[],onboardings:[]}}={}){
 let cursor=0;const states=[],history=[];
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];}};
 const jsx=(type,props)=>({type,props});
 const window={location:{href,search:new URL(href).search},history:{replaceState(_state,_title,value){history.push(value);window.location.href=new URL(value,window.location.href).href;window.location.search=new URL(window.location.href).search;}}};
 const shared=new Proxy({useDataApp:()=>({queries})},{get:(object,key)=>object[key]??key});
 const context={exports:{},module:{exports:{}},require:id=>id.endsWith('agent-workspace-model.js')?workspace:id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx,Fragment:'Fragment'}:id==='../../data-app-public.jsx'?shared:id.endsWith('shop-intake-model.js')?intake:id.endsWith('portfolio-model.js')?portfolio:id.endsWith('ShopDirectory.jsx')?{useShopDirectory:()=>({directory,error:'',refresh(){},accept(){return true;}})}:new Proxy({},{get:(_object,name)=>name}),window,URL,URLSearchParams,Map,Set,Date,Number,String,Boolean,Array,Object};
 context.module.exports=context.exports;vm.runInNewContext(compiler.transform(dashboardSource,{commonjs:true}),context,{filename:'DashboardContent.jsx'});
 return {window,history,render(){cursor=0;return flatten(context.exports.DashboardContent());}};
}

function researchHarness(options={}){
 let cursor=0;const slots=[],effects=[],requests=[];
 const changed=(prior,next)=>!prior||next.some((value,index)=>value!==prior[index]);
 const react={
  useState(initial){const index=cursor++;if(!(index in slots))slots[index]=typeof initial==='function'?initial():initial;return [slots[index],value=>slots[index]=typeof value==='function'?value(slots[index]):value];},
  useRef(initial){const index=cursor++;return slots[index]??(slots[index]={current:initial});},
  useCallback(callback,deps){const index=cursor++;if(changed(slots[index]?.deps,deps))slots[index]={deps:[...deps],callback};return slots[index].callback;},
  useEffect(effect,deps){const index=cursor++;if(changed(slots[index]?.deps,deps)){const prior=slots[index];slots[index]={deps:[...deps]};effects.push(()=>{prior?.cleanup?.();slots[index].cleanup=effect();});}},
  useMemo:fn=>fn(),
 };
 const jsx=(type,props)=>({type,props}),queries={market_research_records:query([savedRecord]),market_research_summary:query([{as_of_date:asOf}])};
 const shared=new Proxy({useDataApp:()=>({queries})},{get:(object,key)=>object[key]??key});
 const fetcher=async(url,init)=>{requests.push({url,init});return options.fetch?options.fetch(url,init):json(envelope);};
 const context={exports:{},module:{exports:{}},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx,Fragment:'Fragment'}:id==='../../data-app-public.jsx'?shared:id.endsWith('market-research-model.js')?{...model,readMarketResearch:(fetch,init)=>model.readMarketResearch(fetch,init,options.timeoutMs??1000),saveMarketResearch:(fetch,payload,init)=>model.saveMarketResearch(fetch,payload,init,options.timeoutMs??1000)}:id.endsWith('pdd-model.js')?{beijing:value=>value}:{},fetch:fetcher,AbortController,setTimeout,clearTimeout,Intl,Map,Set,Date,Number,String,Boolean,Array,Object};
 context.module.exports=context.exports;vm.runInNewContext(compiler.transform(researchSource,{commonjs:true}),context,{filename:'MarketResearchContent.jsx'});
 return {requests,render(){cursor=0;return flatten(context.exports.MarketResearchContent({}));},runEffects(){while(effects.length)effects.shift()();},unmount(){for(const slot of slots)slot?.cleanup?.();}};
}

test('research JSX and scoped CSS compile through the existing installed compiler',()=>{
 compiler.parseJavaScript(compiler.transform(researchSource,{commonjs:false}));
 compiler.parseCss(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/market-research.css'),'utf8'));
});

test('direct research URL renders without any selected shop or collection UI',()=>{
 const harness=dashboardHarness({directory:{targets:[],onboardings:[{id:'synthetic_running',status:'running',shop_name:'合成采集任务',collection_job_id:'synthetic_job'}]}}),nodes=harness.render();
 assert.equal(nodes.filter(node=>node.type==='MarketResearchContent').length,1);
 assert.deepEqual(nodes.filter(node=>node.type==='TabPanel').map(node=>node.props.tabId),['research']);
 assert.equal(nodes.some(node=>['CollectionControl','WarehouseContent','ShopOnboardingControl','ShopTargetEmpty'].includes(node.type)),false);
 assert.equal(nodes.find(node=>node.type==='AgentSearch').props.mode,'workspace');
 assert.equal(nodes.find(node=>node.type==='AgentSearch').props.shopId,'');
 assert.equal(nodes.some(node=>node.type==='Dropdown'&&node.props.label==='当前分析店铺'),false);
 assert.doesNotMatch(text(nodes),/合成采集任务|采集中/);
 assert.equal(new URL(harness.window.location.href).searchParams.has('pdd_shop'),false);
});

test('the data-cabin entry opens global research with no shop and can return',()=>{
 const harness=dashboardHarness({href:'http://localhost:8878/?pdd_view=warehouse'});let nodes=harness.render();
 nodes.find(node=>node.props?.id==='pdd-workspace-views').props.onChange('research');nodes=harness.render();
 assert.equal(nodes.some(node=>node.type==='MarketResearchContent'),true);assert.equal(nodes.some(node=>node.type==='CollectionControl'),false);assert.equal(nodes.filter(node=>node.type==='AgentSearch').length,1);
 assert.equal(new URL(harness.window.location.href).searchParams.get('pdd_view'),'research');
 nodes.find(node=>node.type==='MarketResearchContent').props.onBack();nodes=harness.render();assert.equal(nodes.some(node=>node.type==='MarketResearchContent'),false);
 assert.equal(new URL(harness.window.location.href).searchParams.get('pdd_view'),'warehouse');
});

test('research hides store collection panels even when a selected shop can be analyzed',()=>{
 const shop_id='shop_'+'a'.repeat(24),harness=dashboardHarness({href:`http://localhost:8878/?pdd_view=research&pdd_shop=${shop_id}`,queries:{competitor_shops:query([{shop_id,shop_name:'合成店'}]),runs:query([{shop_id,run_id:'synthetic_run',status:'complete',end_boundary_observed:true}])}}),nodes=harness.render();
 assert.equal(nodes.some(node=>node.type==='MarketResearchContent'),true);assert.equal(nodes.some(node=>['CollectionControl','WarehouseContent'].includes(node.type)),false);assert.equal(nodes.find(node=>node.props?.className==='agent-workbench-chat').props.hidden,true);
});

test('a stalled dynamic GET settles to an explicitly labelled saved snapshot without polling',async()=>{
 const harness=researchHarness({timeoutMs:10,fetch:async()=>new Promise(()=>{})});harness.render();harness.runEffects();await new Promise(resolve=>setTimeout(resolve,30));
 const nodes=harness.render();harness.runEffects();assert.match(text(nodes),/当前显示已保存快照/);assert.match(text(nodes),/读取市场研究超时/);assert.equal(harness.requests.length,1);
 assert.equal(nodes.find(node=>node.type==='button'&&text(node)==='＋ 新增线索').props.disabled,true);harness.unmount();
});

test('possible-commit database 503 pauses saves and never sends a duplicate POST',async()=>{
 const harness=researchHarness({fetch:async(_url,init)=>init.method==='POST'?json({status:'error',error:'database_unavailable',message:'保存结果未确认'},503):json(envelope)});
 harness.render();harness.runEffects();await flush();let nodes=harness.render();
 nodes.find(node=>node.type==='button'&&text(node)==='编辑备注与跟进').props.onClick();nodes=harness.render();
 await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});nodes=harness.render();
 assert.match(text(nodes),/刷新成功前暂停再次保存/);assert.equal(nodes.find(node=>node.type==='button'&&text(node)==='保存到数据库').props.disabled,true);
 await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});assert.equal(harness.requests.filter(request=>request.init.method==='POST').length,1);harness.unmount();
});

test('successful save closes the editor and reads the new database version once',async()=>{
 let saved=false;const harness=researchHarness({fetch:async(_url,init)=>{if(init.method==='POST'){saved=true;return json({status:'saved',revision:4});}return json({...envelope,revision:saved?4:3});}});
 harness.render();harness.runEffects();await flush();let nodes=harness.render();nodes.find(node=>node.type==='button'&&text(node)==='编辑备注与跟进').props.onClick();nodes=harness.render();
 await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});nodes=harness.render();
 assert.match(text(nodes),/已保存到数据库。记录已重新读取/);assert.match(text(nodes),/数据库版本 4/);
 assert.equal(nodes.find(node=>node.type==='Dialog').props.open,false);assert.equal(harness.requests.filter(request=>request.init.method==='POST').length,1);assert.equal(harness.requests.length,3);harness.unmount();
});

test('record conflicts direct the user to existing archives and freeze writes until refresh',async()=>{
 const harness=researchHarness({fetch:async(_url,init)=>init.method==='POST'?json({status:'error',error:'record_conflict',message:'已有同一IP与角色生日档案'},409):json(envelope)});
 harness.render();harness.runEffects();await flush();let nodes=harness.render();nodes.find(node=>node.type==='button'&&text(node)==='编辑备注与跟进').props.onClick();nodes=harness.render();
 await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});nodes=harness.render();assert.match(text(nodes),/不能通过新增线索覆盖已有档案/);assert.match(text(nodes),/刷新数据库核对现有记录/);assert.equal(nodes.find(node=>node.type==='button'&&text(node)==='保存到数据库').props.disabled,true);harness.unmount();
});

test('live source inspector uses the exact displayed database version/hash and raw row population',async()=>{
 const harness=researchHarness();harness.render();harness.runEffects();await flush();let nodes=harness.render();
 const table=nodes.find(node=>node.type==='DataComponent'&&node.props.id==='market-research-records');
 assert.deepEqual(table.props.sourceRows.map(row=>row.record_id),table.props.displayRows.map(row=>row.record_id));
 assert.equal(table.props.sourceRows[0],savedRecord);assert.equal(table.props.displayRows[0].next_date,'2026-11-01');
 table.props.onOpen('source',{id:'market-research-records',queryId:'market_research_records'});nodes=harness.render();
 const source=nodes.find(node=>node.type==='SourceSidebar').props.getSource('market_research_records');
 assert.equal(source.query.source.revision,3);assert.equal(source.query.source.as_of_date,asOf);assert.equal(source.query.source.snapshot_sha256,'f'.repeat(64));assert.equal(Number.isFinite(Date.parse(source.query.source.executedAt)),true);
 assert.match(source.query.source.evidenceFlow[1].detail,/数据库版本 3/);assert.match(source.query.source.evidenceFlow[1].detail,new RegExp('f'.repeat(64)));assert.equal(source.rows[0],savedRecord);harness.unmount();
});

test('saved snapshot fallback retains its own original source metadata',async()=>{
 const harness=researchHarness({fetch:async()=>{throw new Error('本地服务不可用');}});harness.render();harness.runEffects();await flush();let nodes=harness.render();
 const table=nodes.find(node=>node.type==='DataComponent'&&node.props.id==='market-research-records');table.props.onOpen('source',{id:'market-research-records',queryId:'market_research_records'});nodes=harness.render();
 const source=nodes.find(node=>node.type==='SourceSidebar').props.getSource('market_research_records');
 assert.match(text(nodes),/当前显示已保存快照/);assert.equal(source.query.source.revision,1);assert.equal(source.query.source.snapshot_sha256,'a'.repeat(64));assert.equal(source.query.source.executedAt,'2026-10-01T01:00:00Z');harness.unmount();
});
