import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import {duplicateModel,duplicateNotice,newDuplicateResponse,nodesText as text} from './shop-duplicate-test-loader.mjs';
import * as intake from '../src/content/dashboard/shop-intake-model.js';
import * as request from '../src/content/dashboard/collection-request.js';
import * as progress from '../src/content/dashboard/collection-progress.js';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as operation from '../src/content/dashboard/agent-operation-model.js';
import * as task from '../src/content/dashboard/agent-task-model.js';
import * as dates from '../src/content/dashboard/data-time.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const sources=Object.fromEntries(['ShopIntake','ShopOnboarding','AgentOperationResult'].map(name=>[name,compiler.transform(fs.readFileSync(path.join(project,`dashboard/src/content/dashboard/${name}.jsx`),'utf8'),{commonjs:true})]));
const SID='shop_'+'a'.repeat(24),OTHER='shop_'+'b'.repeat(24),TID='target_'+'1'.repeat(24),OTHER_TID='target_'+'9'.repeat(24);
const OID='onboard_'+'2'.repeat(32),IID='intake_'+'3'.repeat(32),CID='collect_'+'4'.repeat(32),SESSION='conversation_'+'5'.repeat(32);
const URL_INPUT='https://mobile.yangkeduo.com/mall_page.html?mall_id=SYNTHETIC_INPUT';
const HREF=`http://localhost:8878/?pdd_shop=${OTHER}&pdd_target=${OTHER_TID}&pdd_view=warehouse&f.run_id=old#products`;
const rawMatch=(extra={})=>({shop_id:SID,target_id:TID,shop_name:'合成二次元店',category:'二次元',deleted:false,identity_verified:true,registration_pending:false,latest_complete_at:'2026-10-10T05:00:00Z',latest_complete_cards:24,history_count:2,active_job:null,...extra});
const check=(extra={})=>({...newDuplicateResponse(),result:'existing',duplicate:true,match_basis:'shop_id',matches:[rawMatch()],...extra});
const ready=()=>({id:OID,target_id:TID,status:'ready',shop_id:SID,shop_name:'合成二次元店',identified_at:'2026-10-11T02:00:00Z',can_collect:true});
const response=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>data});
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&(typeof label==='string'?text(node)===label:label.test(text(node))));
const flush=()=>new Promise(resolve=>setImmediate(resolve));

// Actual production JSX, request validators and duplicate projection execute here.
// The only fetch implementation is this in-process allowlisted mock. No business
// request or browser action can reach the running service.
function harness(component,{duplicate=check(),props:extraProps={},route}={}){
 let cursor=0,nextTimer=0,disposed=false,duplicateValue=duplicate;
 const states=[],effects=[],requests=[],navigations=[],timers=new Map();
 let props=component==='ShopOnboardingControl'?{target:{target_id:TID,source_url:URL_INPUT},...extraProps}:{open:true,onClose(){},...extraProps};
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];},useRef(initial){const index=cursor++;return states[index]??(states[index]={current:initial});},useEffect(effect,deps){const index=cursor++,prior=states[index];if(!prior||deps.length!==prior.deps.length||deps.some((v,i)=>v!==prior.deps[i])){states[index]={deps:[...deps],cleanup:prior?.cleanup};effects.push(()=>{states[index].cleanup?.();states[index].cleanup=effect();});}}};
 const jsx=(type,props,key)=>({type,props,key});
 const modules={'shop-duplicate-model.js':duplicateModel,'ShopDuplicateNotice.jsx':duplicateNotice,'shop-intake-model.js':intake,'collection-request.js':request,'collection-progress.js':progress,'business-presentation.js':business,'agent-operation-model.js':operation,'agent-task-model.js':task,'data-time.js':dates,'AgentWorkspaceResult.jsx':{workspaceResult:()=>null,AgentWorkspaceResult:'AgentWorkspaceResult'}};
 const fetcher=async(url,options={})=>{
  assert.ok(/^\/__pdd_(?:shop_duplicate_check|competitor_(?:add|status)|collection_(?:start|onboard(?:_collect)?)(?:\?|$)|agent_query)/.test(url),`Only mocked project routes: ${url}`);
  const body=options.body?JSON.parse(options.body):null;requests.push({url,options,body});
  if(url==='/__pdd_shop_duplicate_check')return response(await (typeof duplicateValue==='function'?duplicateValue(body):duplicateValue));
  if(route){const value=await route(url,body);if(value!==undefined)return value;}
  if(url==='/__pdd_collection_start')return response({job:{id:CID,shop_id:SID,kind:'shop',status:'queued'}},202);
  if(url==='/__pdd_collection_onboard')return response({id:OID,target_id:body.target_id||TID,status:'queued'},202);
  if(url.startsWith('/__pdd_collection_onboard?'))return response(ready());
  if(url==='/__pdd_collection_onboard_collect')return response({...ready(),status:'queued',stage:'collect_shop',collection_requested_at:'2026-10-11T02:05:00Z',collection_job_id:CID,job:{id:CID,shop_id:SID,kind:'shop',status:'queued'}},202);
  if(url==='/__pdd_competitor_add')return response({job_id:IID,status:'queued',message:'已排队'},202);
  if(url.startsWith('/__pdd_competitor_status?'))return response({job_id:IID,status:'queued',message:'原任务仍在排队'});
  if(url==='/__pdd_agent_query')return response({operation:true,status:'completed',message:'已确认',targets:props.result.targets,rows:[]});
  throw new Error(`No mock response for ${url}`);
 };
 const context={exports:{},module:{exports:{}},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{Dialog:'Dialog',DataComponent:'DataComponent',SourceSidebar:'SourceSidebar'}:modules[path.basename(id)]||{},fetch:fetcher,window:{location:{href:HREF,assign:value=>navigations.push(value)}},setTimeout:(fn,ms)=>{const id=++nextTimer;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),setInterval:(fn,ms)=>{const id=++nextTimer;timers.set(id,{fn,ms});return id;},clearInterval:id=>timers.delete(id),URL,AbortController,Date,Number,Boolean,Object,Array,Set,Map,Math,encodeURIComponent};
 context.module.exports=context.exports;vm.runInNewContext(sources[component==='ShopLinkIntake'||component==='ShopOnboardingControl'?'ShopOnboarding':component],context,{filename:component+'.jsx'});
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(n=>collect(n,nodes));if(!node||typeof node!=='object')return;if(typeof node.type==='function')return collect(node.type(node.props),nodes);nodes.push(node);collect(node.props?.children,nodes);};
 const render=()=>{assert.equal(disposed,false);cursor=0;const nodes=[];collect(context.exports[component](props),nodes);effects.splice(0).forEach(fn=>fn());return nodes;};
 return {requests,navigations,render,checks:()=>requests.filter(r=>r.url==='/__pdd_shop_duplicate_check'),writes:()=>requests.filter(r=>r.options.method==='POST'&&r.url!=='/__pdd_shop_duplicate_check'),setDuplicate:value=>duplicateValue=value,
  async settle(){await flush();await flush();return render();},
  fill(name='合成输入店',url=URL_INPUT){const nodes=render();nodes.find(n=>n.type==='textarea').props.onChange({target:{value:url}});nodes.find(n=>n.type==='input').props.onChange({target:{value:name}});render();},
  async submit(){render().find(n=>n.type==='form').props.onSubmit({preventDefault(){}});return this.settle();},
  async click(label){const control=button(render(),label);assert.ok(control,`button ${label} exists`);assert.notEqual(control.props.disabled,true);const pending=control.props.onClick();await pending;return this.settle();},
  update(value){props={...props,...value};return render();},
  poll(){const scheduled=[...timers].find(([,value])=>[800,2500].includes(value.ms));assert.ok(scheduled,'original onboarding poll is scheduled');timers.delete(scheduled[0]);scheduled[1].fn();},
  dispose(){disposed=true;for(const state of states)state?.cleanup?.();timers.clear();}
 };
}

for(const component of ['ShopIntake','ShopLinkIntake']){
 test(`${component}: existing verified shop displays history before any mutation and exact update reuses the original shop`,async()=>{
  const h=harness(component);try{h.fill();let nodes=await h.submit();assert.equal(h.checks().length,1);assert.deepEqual(h.checks()[0].body,{name:'合成输入店',url:URL_INPUT});assert.equal(h.writes().length,0);assert.match(text(nodes),/这家店已存在/);assert.match(text(nodes),/合成二次元店 · 二次元/);assert.match(text(nodes),/10[/-]10.*24 件商品/);assert.ok(button(nodes,'查看已有数据'));
   await h.click('继续更新这家店');assert.deepEqual(h.writes().map(r=>[r.url,r.body]),[['/__pdd_collection_start',{shop_id:SID,kind:'shop'}]]);assert.equal(h.navigations.length,1);const destination=new URL(h.navigations[0],HREF);assert.equal(destination.searchParams.get('pdd_target'),TID);assert.equal(destination.searchParams.has('pdd_shop'),false);assert.equal(destination.searchParams.has('f.run_id'),false);
  }finally{h.dispose();}
 });
 test(`${component}: existing data is opened without a registration or collection action`,async()=>{
  const h=harness(component);try{h.fill();await h.submit();await h.click('查看已有数据');assert.equal(h.writes().length,0);const destination=new URL(h.navigations[0],HREF);assert.equal(destination.searchParams.get('pdd_shop'),SID);assert.equal(destination.searchParams.get('pdd_view'),'warehouse');assert.equal(destination.searchParams.has('pdd_target'),false);}finally{h.dispose();}
 });
 for(const hasReady of [false,true])test(`${component}: verified first collection ${hasReady?'reuses exact ready task':'continues original verification'} without ordinary shop start`,async()=>{
  const h=harness(component,{duplicate:check({matches:[rawMatch({history_count:0,latest_complete_at:null,latest_complete_cards:null,...(hasReady?{ready_onboarding_id:OID}:{})})]})});try{h.fill();const nodes=await h.submit();assert.match(text(nodes),/尚未采集/);assert.equal(button(nodes,'继续更新这家店'),undefined);assert.equal(h.writes().length,0);await h.click(hasReady?'继续首次采集':'继续核验此链接');assert.deepEqual(h.writes().map(r=>[r.url,r.body]),[[hasReady?'/__pdd_collection_onboard_collect':'/__pdd_collection_onboard',hasReady?{id:OID}:{target_id:TID}]]);assert.equal(h.requests.some(r=>r.url==='/__pdd_collection_start'),false);}finally{h.dispose();}
 });
 for(const pending of [false,true])test(`${component}: unverified ${pending?'pending':'registered'} link resumes the original verification without collecting`,async()=>{
  const h=harness(component,{duplicate:check({match_basis:'exact_source',matches:[rawMatch({shop_id:null,identity_verified:false,registration_pending:pending,latest_complete_at:null,latest_complete_cards:null,history_count:0})]})});try{h.fill();const nodes=await h.submit();assert.match(text(nodes),/身份待核验/);assert.doesNotMatch(text(nodes),/这家店已存在/);await h.click('继续核验此链接');assert.deepEqual(h.writes().map(r=>[r.url,r.body]),[['/__pdd_collection_onboard',pending?{name:'合成输入店',url:URL_INPUT}:{target_id:TID}]]);}finally{h.dispose();}
 });
 test(`${component}: same-name conflict warns and explicitly verifies only the user's current link`,async()=>{
  const h=harness(component,{duplicate:check({result:'name_conflict',duplicate:false,match_basis:'exact_name'})});try{h.fill();const nodes=await h.submit();assert.equal(h.writes().length,0);assert.match(text(nodes),/同名店铺待核对/);assert.equal(button(nodes,'继续更新这家店'),undefined);await h.click('继续核验当前链接');assert.deepEqual(h.writes().map(r=>[r.url,r.body]),[['/__pdd_collection_onboard',{name:'合成输入店',url:URL_INPUT}]]);}finally{h.dispose();}
 });
 test(`${component}: identity conflict, deleted shop and active task cannot create a second task`,async()=>{
  for(const duplicate of [check({result:'identity_conflict',duplicate:false}),check({matches:[rawMatch({deleted:true})]}),check({matches:[rawMatch({active_job:{id:CID,status:'failed',kind:'shop'}})]})]){
   const h=harness(component,{duplicate});try{h.fill();const nodes=await h.submit();assert.equal(h.writes().length,0);assert.equal(button(nodes,'继续更新这家店'),undefined);assert.equal(button(nodes,'继续核验当前链接'),undefined);assert.equal(button(nodes,'继续核验此链接'),undefined);if(duplicate.matches[0].active_job)assert.ok(button(nodes,'查看当前任务'));}finally{h.dispose();}
  }
 });
 test(`${component}: changing the input invalidates a captured previous-shop continue handler`,async()=>{
  const h=harness(component);try{h.fill();const nodes=await h.submit(),old=button(nodes,'继续更新这家店');h.render().find(n=>n.type==='textarea').props.onChange({target:{value:'https://example.invalid/DIFFERENT_STORE'}});h.render();await old.props.onClick();await h.settle();assert.equal(h.writes().length,0);assert.equal(h.navigations.length,0);}finally{h.dispose();}
 });
 test(`${component}: duplicate transport failure is visible and does not fall through to a mutation`,async()=>{
  const h=harness(component,{duplicate:()=>Promise.reject(new Error('合成核对暂不可用'))});try{h.fill();const nodes=await h.submit();assert.match(text(nodes),/合成核对暂不可用/);assert.equal(h.writes().length,0);}finally{h.dispose();}
 });
 test(`${component}: closing the component aborts a deferred precheck and never submits a late mutation`,async()=>{
  let resolve;const deferred=new Promise(done=>resolve=done);const h=harness(component,{duplicate:deferred});h.fill();h.render().find(n=>n.type==='form').props.onSubmit({preventDefault(){}});await flush();assert.equal(h.checks().length,1);h.dispose();resolve(newDuplicateResponse());await flush();await flush();assert.equal(h.writes().length,0);assert.equal(h.navigations.length,0);
 });
}

test('ShopIntake: name-only conflict cannot attempt a browser verification without a current link',async()=>{
 const h=harness('ShopIntake',{duplicate:check({result:'name_conflict',duplicate:false})});try{h.fill('合成输入店','');const nodes=await h.submit();assert.equal(button(nodes,'继续核验当前链接'),undefined);assert.equal(h.writes().length,0);}finally{h.dispose();}
});
test('ShopIntake: an in-progress registration is inspected through its original task receipt without re-adding',async()=>{
 const h=harness('ShopIntake',{duplicate:check({matches:[rawMatch({identity_verified:false,registration_pending:true,shop_id:null,active_job:{id:IID,status:'queued',kind:'registration'},latest_complete_at:null,latest_complete_cards:null,history_count:0})]})});try{h.fill();await h.submit();await h.click('查看当前任务');assert.equal(h.writes().length,0);assert.ok(h.requests.some(r=>r.url===`/__pdd_competitor_status?job_id=${IID}`));assert.equal(h.navigations.length,0);}finally{h.dispose();}
});
test('ShopIntake: viewing a completed original tracking intake never expects a registration receipt or claims a new add',async()=>{
 const h=harness('ShopIntake',{duplicate:check({matches:[rawMatch({active_job:{id:IID,status:'queued',kind:'tracking'}})]}),route:url=>url===`/__pdd_competitor_status?job_id=${IID}`?response({job_id:IID,status:'succeeded',message:'原跟踪设置已保存',receipt:{operation:'tracking',setting_status:'saved',target_id:TID,shop_id:SID,dashboard_built:true}}):undefined});try{h.fill();await h.submit();const nodes=await h.click('查看当前任务');assert.equal(h.writes().length,0);assert.equal(h.navigations.length,0);assert.match(text(nodes),/原跟踪设置已保存/);assert.doesNotMatch(text(nodes),/登记.*不完整|添加成功|已登记|operation|setting_status/);}finally{h.dispose();}
});
for(const component of ['ShopIntake','ShopLinkIntake'])test(`${component}: pending identity task is viewed by its exact original ID without navigating to a missing directory entry`,async()=>{
 const h=harness(component,{duplicate:check({matches:[rawMatch({identity_verified:false,registration_pending:true,shop_id:null,active_job:{id:OID,status:'queued',kind:'onboarding'},latest_complete_at:null,latest_complete_cards:null,history_count:0})]}),route:url=>url===`/__pdd_collection_onboard?id=${OID}`?response({id:OID,target_id:TID,status:'waiting_maintenance',message:'原核验任务等待前一家保存'}):undefined});try{h.fill();await h.submit();const nodes=await h.click('查看当前任务');assert.equal(h.writes().length,0);assert.equal(h.navigations.length,0);assert.ok(h.requests.some(r=>r.url===`/__pdd_collection_onboard?id=${OID}`));assert.match(text(nodes),/原核验任务等待前一家保存/);}finally{h.dispose();}
});
test('ShopLinkIntake: pending registration is viewed by its exact intake ID without repeating the add request',async()=>{
 const h=harness('ShopLinkIntake',{duplicate:check({matches:[rawMatch({identity_verified:false,registration_pending:true,shop_id:null,active_job:{id:IID,status:'queued',kind:'registration'},latest_complete_at:null,latest_complete_cards:null,history_count:0})]})});try{h.fill();await h.submit();const nodes=await h.click('查看当前任务');assert.equal(h.writes().length,0);assert.equal(h.navigations.length,0);assert.ok(h.requests.some(r=>r.url===`/__pdd_competitor_status?job_id=${IID}`));assert.match(text(nodes),/原任务仍在排队/);}finally{h.dispose();}
});
for(const queued of [false,true])test(`unknown share ${queued?'after original queued polling':'directly ready'} immediately checks the resolved shop and displays existing data without collection`,async()=>{
 const h=harness('ShopLinkIntake',{duplicate:body=>body.shop_id?check():{...newDuplicateResponse(),result:'needs_identity'},route:(url,body)=>url==='/__pdd_collection_onboard'?response(queued?{id:OID,target_id:TID,status:'queued'}:ready(),202):undefined});try{h.fill();await h.submit();if(queued){assert.equal(h.checks().length,1);h.poll();await h.settle();}const nodes=await h.settle();assert.deepEqual(h.checks().map(r=>r.body),[{name:'合成输入店',url:URL_INPUT},{shop_id:SID}]);assert.deepEqual(h.writes().map(r=>[r.url,r.body]),[['/__pdd_collection_onboard',{name:'合成输入店',url:URL_INPUT}]]);assert.match(text(nodes),/这家店已存在/);assert.match(text(nodes),/最近完整采集.*24 件商品/);assert.ok(button(nodes,'查看已有数据'));assert.ok(button(nodes,'继续更新这家店'));assert.equal(h.navigations.length,0);await h.settle();assert.equal(h.checks().length,2,'rerender does not repeat the identity check');}finally{h.dispose();}
});
test('resolved-share duplicate response cannot switch to an unrelated shop or start any capture',async()=>{
 const h=harness('ShopLinkIntake',{duplicate:body=>body.shop_id?check({matches:[rawMatch({shop_id:OTHER})]}):{...newDuplicateResponse(),result:'needs_identity'},route:url=>url==='/__pdd_collection_onboard'?response(ready(),202):undefined});try{h.fill();await h.submit();const nodes=await h.settle();assert.deepEqual(h.checks().at(-1).body,{shop_id:SID});assert.match(text(nodes),/与指定店铺不符/);assert.equal(button(nodes,'继续更新这家店'),undefined);assert.equal(h.writes().filter(r=>/start|onboard_collect/.test(r.url)).length,0);assert.equal(h.navigations.length,0);}finally{h.dispose();}
});
test('unmount during the resolved identity check aborts it and never displays late data or starts collection',async()=>{
 let resolve;const pending=new Promise(done=>resolve=done),h=harness('ShopLinkIntake',{duplicate:body=>body.shop_id?pending:{...newDuplicateResponse(),result:'needs_identity'},route:url=>url==='/__pdd_collection_onboard'?response(ready(),202):undefined});h.fill();await h.submit();assert.equal(h.checks().length,2);const checkRequest=h.checks().at(-1);h.dispose();assert.equal(checkRequest.options.signal.aborted,true);resolve(check());await flush();await flush();assert.equal(h.writes().length,1);assert.equal(h.writes()[0].url,'/__pdd_collection_onboard');assert.equal(h.navigations.length,0);
});
test('ready onboarding rechecks its exact target after identity resolution and waits for explicit existing-shop update',async()=>{
 const h=harness('ShopOnboardingControl');try{h.render();await h.settle();const nodes=await h.click('开始采集');assert.deepEqual(h.checks().map(r=>r.body),[{target_id:TID}]);assert.equal(h.writes().length,0);assert.match(text(nodes),/最近完整采集/);await h.click('继续更新这家店');assert.deepEqual(h.writes().map(r=>[r.url,r.body]),[['/__pdd_collection_onboard_collect',{id:OID}]]);}finally{h.dispose();}
});
test('ready onboarding does not collect when the resolved target has an active or foreign identity',async()=>{
 for(const duplicate of [check({matches:[rawMatch({active_job:{id:CID,status:'running',kind:'shop'}})]}),check({matches:[rawMatch({shop_id:OTHER,target_id:OTHER_TID})]})]){
  const h=harness('ShopOnboardingControl',{duplicate});try{h.render();await h.settle();const nodes=await h.click('开始采集');assert.equal(h.writes().length,0);assert.equal(button(nodes,'继续更新这家店'),undefined);}finally{h.dispose();}
 }
});

const plan=(extra={})=>({operation:true,status:'awaiting_confirmation',confirmation_token:'c'.repeat(48),dialogue_token:'d'.repeat(48),conversation_id:'e'.repeat(48),message:'确认后更新已有店铺，历史保留。',confirmation_label:'确认更新',targets:[{shop_id:SID,shop_name:'合成二次元店'},{shop_id:OTHER,shop_name:'合成第二店'}],rows:[],duplicate_checks:[rawMatch()],...extra});
test('Agent operation confirmation annotates existing target rows once with latest date/cards and submits the same conversation token',async()=>{
 const result=plan(),h=harness('AgentOperationResult',{props:{result,actionable:true}});try{const nodes=h.render();assert.equal(nodes.filter(n=>n.type==='tr').length,3);assert.equal(nodes.filter(n=>n.type==='td'&&text(n)==='合成二次元店').length,1);assert.match(text(nodes),/已有数据/);assert.match(text(nodes),/已存在 · 待确认更新/);assert.match(text(nodes),/最近完整.*10[/-]10.*24 件商品/);assert.doesNotMatch(text(nodes),/shop_[a-f0-9]|target_|latest_complete|identity_verified/);await h.click('确认更新');assert.deepEqual(h.writes().map(r=>r.body),[{operation_confirmation:result.confirmation_token,conversation_id:result.conversation_id}]);}finally{h.dispose();}
});
test('Agent operation excludes foreign, invalid and ambiguous duplicate summaries from its confirmation display',()=>{
 for(const duplicate_checks of [[rawMatch({shop_id:'shop_'+'f'.repeat(24),latest_complete_at:'2024-01-01T00:00:00Z'})],[rawMatch({latest_complete_cards:-1})],[rawMatch({latest_complete_at:'RAW_JSON_CODE'})],[rawMatch(),rawMatch()]]){
  const h=harness('AgentOperationResult',{props:{result:plan({duplicate_checks})}});try{const nodes=h.render();assert.doesNotMatch(text(nodes),/最近完整|RAW_JSON_CODE|已存在 ·/);assert.equal(nodes.filter(n=>n.type==='tr').length,3);}finally{h.dispose();}
 }
});
test('Agent operation old or busy confirmation is non-actionable and zero requests occur merely by rendering a prompt',async()=>{
 const h=harness('AgentOperationResult',{props:{result:plan(),actionable:false}});try{const nodes=h.render();assert.equal(button(nodes,'确认更新').props.disabled,true);await button(nodes,'确认更新').props.onClick();await h.settle();assert.equal(h.writes().length,0);}finally{h.dispose();}
});
