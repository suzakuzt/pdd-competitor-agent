import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as tasks from '../src/content/dashboard/agent-task-model.js';
import * as operations from '../src/content/dashboard/agent-operation-model.js';
import * as guidance from '../src/content/dashboard/agent-guidance-model.js';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as images from '../src/content/dashboard/verified-image.js';
import * as products from '../src/content/dashboard/product-display-name.js';
import * as pdd from '../src/content/dashboard/pdd-model.js';

const project=path.resolve(import.meta.dirname,'../..'),content=path.join(project,'dashboard/src/content/dashboard');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler(),A='shop_'+'a'.repeat(24),B='shop_'+'b'.repeat(24),C='c'.repeat(48),D='d'.repeat(48),E='e'.repeat(48);
const props={mode:'workspace',shopId:A,shopName:'合成甲店'};
const brief={goal:'采集后挑选热销商品',owner:'采集助手 → 选品助手',status:'running',steps:[{label:'采集商品',status:'completed'},{label:'挑选热销商品',status:'running'}]};
const analysis={status:'completed',answer:'合成乙店的热销候选已整理。',observation_ids:[2],scope:{shop_id:B,run_ids:['run-b']},snapshot:{id:'snapshot-one',generated_at:'2026-10-11T10:00:00Z'}};
const receipt={operation:true,status:'completed',request_id:E,message:'商品已保存。',targets:[{shop_id:B,shop_name:'合成乙店'}],rows:[{shop_id:B,job:{id:'collect_'+'f'.repeat(32),kind:'shop',status:'complete',dashboard_built:true,saved_run_id:'run-b'}}],conversation_id:C,task_brief:brief,follow_up_status:'running'};
const offer={operation:true,status:'awaiting_choice',dialogue_token:D,message:'想先采集哪家店？',targets:[],rows:[],conversation_id:C,choices:[{id:'b'.repeat(24),label:'合成乙店',type:'shop',note:'宠物'}]};
const preview={operation:true,status:'awaiting_confirmation',dialogue_token:D,confirmation_token:D,confirmation_label:'确认采集',message:'确认后采集合成乙店。',targets:receipt.targets,rows:[],conversation_id:C};
const answer=(overrides={})=>({assistant:true,status:'completed',answer:'告诉我接下来想处理什么。',conversation_id:C,...overrides});
const response=data=>({ok:true,status:data.status==='running'?202:200,json:async()=>data});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
const native=value=>JSON.parse(JSON.stringify(value));
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};

// Run the authored component's effects with controlled timers and HTTP replies.
// This never opens a browser, contacts a model, or submits a collection task.
function harness(name,{fetch=async()=>response(answer()),queries={},snapshot={}}={}){
 let stateCursor=0,refCursor=0,effectCursor=0,timerId=0;
 const states=[],refs=[],effects=[],pending=[],timers=new Map();
 const react={
  useMemo:fn=>fn(),
  useState(initial){const i=stateCursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},
  useRef(initial){const i=refCursor++;return refs[i]??(refs[i]={current:initial});},
  useEffect(fn,deps){const i=effectCursor++,previous=effects[i];if(previous&&deps?.length===previous.deps?.length&&deps.every((item,j)=>Object.is(item,previous.deps[j])))return;pending.push(()=>{previous?.cleanup?.();effects[i]={deps,cleanup:fn()};});}
 };
 const jsx=(type,props)=>({type,props}),exports={};
 const modules={'agent-task-model.js':tasks,'agent-operation-model.js':operations,'agent-guidance-model.js':guidance,'agent-workspace-model.js':workspace,'business-presentation.js':business,'verified-image.js':images,'product-display-name.js':products,'pdd-model.js':pdd};
 const shared=new Proxy({useDataApp:()=>({queries,snapshot})},{get:(obj,key)=>obj[key]??key});
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?shared:modules[path.basename(id)]||{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},
  fetch:async(url,options)=>url==='/__pdd_agent_status'?response({status:'ready'}):fetch(url,options),window:{localStorage:{getItem:()=>null,setItem(){}},location:{reload(){}}},Map,Set,Date,JSON,Number,String,Boolean,Object,Array,Intl,URL,TextEncoder,AbortController,
  setTimeout(fn,delay){const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout(id){timers.delete(id);}};
 const filename=['AgentAnswer','AgentResultCanvas'].includes(name)?'AgentSearch':name;
 const insightExports={};vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,'AgentInsightBrief.jsx'),'utf8'),{commonjs:true}),{...context,exports:insightExports,module:{exports:insightExports}});
 modules['AgentInsightBrief.jsx']={...insightExports,AgentInsightBrief:'AgentInsightBrief',AgentShopChoices:'AgentShopChoices'};
 const source=fs.readFileSync(path.join(content,filename+'.jsx'),'utf8')+(name==='AgentAnswer'?'\nexport {AgentAnswer};':'');
 vm.runInNewContext(compiler.transform(source,{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(item=>collect(item,nodes));if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {exports,timers,
  render(input=props){stateCursor=0;refCursor=0;effectCursor=0;const nodes=[];collect(exports[name](input),nodes);while(pending.length)pending.shift()();return nodes;},
  async fire(delay){const entry=[...timers].find(([,timer])=>timer.delay===delay);assert.ok(entry,`Expected a ${delay}ms timer`);timers.delete(entry[0]);await entry[1].fn();await settle();},
  unmount(){for(const effect of effects)effect?.cleanup?.();}
 };
}
async function send(h,message,input=props){let nodes=h.render(input);nodes.find(node=>node.type==='textarea'||node.type==='input'&&node.props.type!=='checkbox').props.onChange({target:{value:message}});nodes=h.render(input);await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});return h.render(input);}

test('ordinary turns preserve the server conversation and bounded user history',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer());}});
 await send(h,'想选一些宠物商品');await send(h,'价格低一点');await send(h,'先看销量');
 assert.equal(requests[0].conversation_id,undefined);assert.equal(requests[1].conversation_id,C);assert.equal(requests[2].conversation_id,C);
 assert.deepEqual(requests[2].history,[{role:'user',text:'想选一些宠物商品'},{role:'user',text:'价格低一点'}]);
 assert.equal(requests.every(item=>item.workspace===true),true);h.unmount();
});

test('typed shop-management requests use the Agent API and never open a local management modal',async()=>{
 const requests=[],actions=[],h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(answer({answer:'已整理店铺与分类，你想查看哪家？'}));}}),input={mode:'workspace',view:'warehouse',shopId:'',shopName:'',onAction:command=>actions.push(command)};
 await send(h,'管理店铺',input);const nodes=await send(h,'打开店铺管理',input);
 assert.equal(actions.length,0);assert.equal(requests.length,2);assert.equal(requests.every(request=>request.url==='/__pdd_agent_query'&&request.body.workspace===true),true);
 assert.deepEqual(requests.map(request=>request.body.message),['管理店铺','打开店铺管理']);assert.equal(requests.every(request=>request.body.operation_confirmation===undefined&&request.body.operation_context===undefined&&request.body.shop_id===undefined),true);
 assert.match(text(nodes),/已整理店铺与分类/);assert.equal(nodes.some(node=>node.type==='ShopManagement'),false);h.unmount();
});

test('typed module navigation goes through the Agent so prior conversational shop scope is not replaced by page selection',async()=>{
 const requests=[],actions=[],h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(answer({answer:'已准备乙店商品筛选。',tool:'products',navigation_shop_id:B}));}}),input={...props,onAction:command=>actions.push(command)};
 let nodes=await send(h,'先看看乙店商品',input);nodes=await send(h,'打开商品筛选',input);
 assert.equal(actions.length,0);assert.equal(requests.length,2);assert.equal(requests[1].url,'/__pdd_agent_query');assert.equal(requests[1].body.workspace,true);assert.equal(requests[1].body.message,'打开商品筛选');assert.equal(requests[1].body.conversation_id,C);assert.equal(requests[1].body.shop_id,undefined);
 nodes.find(node=>node.type==='button'&&text(node)==='打开商品筛选'&&!node.props.disabled).props.onClick();assert.equal(actions.length,1);assert.equal(actions[0].shopId,B);h.unmount();
});

const directoryHandoff=id=>({id,text:'列出所有店铺及分类，先让我选择要查看或管理哪家店铺，不要采集。',sourceLabel:'店铺与分类',submit:true});

test('daily candidate handoff keeps the evaluation intent and exact source instead of replacing it with a source lookup',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer());}});
 const message='请评估这款，先问进货成本和试卖目标。',input={...props,shopId:B,promptRequest:{id:501,sourceLabel:'每日跟品',shopId:B,observationId:999,text:message,submit:true}};
 h.render(input);await settle();h.render(input);
 assert.equal(requests.length,1);assert.equal(requests[0].message,message);assert.deepEqual(requests[0].daily_candidate,{shop_id:B,observation_id:999});assert.equal(requests[0].daily_trial,undefined);h.unmount();
});

test('daily saved trial handoff passes its exact version independently of current daily candidates',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer());}});
 const trialRef={trial_id:'12345678-1234-1234-1234-123456789abc',revision:2,shop_id:B,observation_id:91},message='请核对这份试品实际结果，等我确认再保存。';
 const input={...props,shopId:B,promptRequest:{id:502,sourceLabel:'每日跟品',shopId:B,trialRef,text:message,submit:true}};
 h.render(input);await settle();h.render(input);assert.equal(requests.length,1);assert.equal(requests[0].message,message);assert.deepEqual(requests[0].daily_trial,trialRef);assert.equal(requests[0].daily_candidate,undefined);assert.equal(requests[0].operation_confirmation,undefined);h.unmount();
});

test('explicit directory handoff auto-submits once and does not repeat across renders, navigation or clearing chat',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(answer());}}),input={...props,promptRequest:directoryHandoff(1)};
 h.render(input);await settle();let nodes=h.render(input);await settle();nodes=h.render(input);
 assert.equal(requests.length,1);assert.equal(requests[0].url,'/__pdd_agent_query');assert.equal(requests[0].body.workspace,true);assert.equal(requests[0].body.message,input.promptRequest.text);assert.equal(requests[0].body.operation_confirmation,undefined);
 h.render({...input,active:false});h.render(input);await settle();assert.equal(requests.length,1);
 nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();h.render(input);await settle();assert.equal(requests.length,1,'clearing does not replay the previous handoff');
 h.render({...input,promptRequest:directoryHandoff(2)});await settle();assert.equal(requests.length,2,'a new explicit click can ask again');h.unmount();
});

test('directory handoff waits until the conversation is active and preserves normal module handoffs as drafts',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(answer());}}),input={...props,active:false,promptRequest:directoryHandoff(3)};
 h.render(input);await settle();assert.equal(requests.length,0);h.render({...input,active:true});await settle();assert.equal(requests.length,1);
 const draft={id:4,text:'看看这份商品档案里的增长情况',sourceLabel:'商品档案',shopId:A};h.render({...props,promptRequest:draft});await settle();const nodes=h.render({...props,promptRequest:draft});
 assert.equal(nodes.find(node=>node.type==='textarea').props.value,draft.text);assert.equal(requests.length,1);assert.match(text(nodes),/来自 商品档案.*发送后交给 Agent 处理/);h.unmount();
});

test('directory handoff waits for an in-flight answer and sends afterward using the same conversation',async()=>{
 const requests=[];let release;
 const h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});if(requests.length===1)return new Promise(resolve=>{release=()=>resolve(response(answer()));});return response(answer());}});
 let nodes=h.render(props);nodes.find(node=>node.type==='textarea').props.onChange({target:{value:'先看我关注的商品'}});nodes=h.render(props);const pending=nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});await settle();
 const next={...props,promptRequest:directoryHandoff(5)};h.render(next);await settle();assert.equal(requests.length,1);assert.match(requests[0].body.message,/关注的商品/);
 release();await pending;h.render(next);await settle();h.render(next);assert.equal(requests.length,2);assert.equal(requests[1].body.message,next.promptRequest.text);assert.equal(requests[1].body.conversation_id,C);assert.equal(requests[1].body.operation_confirmation,undefined);h.unmount();
});

test('a failed auto-submitted directory read leaves its question recoverable without automatic retries',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return {ok:false,status:503,json:async()=>({message:'本次读取暂未完成，请重试。'})};}}),input={...props,promptRequest:directoryHandoff(6)};
 h.render(input);await settle();const nodes=h.render(input);h.render(input);await settle();assert.equal(requests.length,1);assert.equal(nodes.find(node=>node.type==='textarea').props.value,input.promptRequest.text);assert.match(text(nodes),/本次读取暂未完成/);h.unmount();
});

test('running query surfaces actual backend tool progress before completing',async()=>{
 let reads=0;const final={...analysis,agent_trace:[{label:'核对同店数据',status:'completed'},{label:'对比昨天增长',status:'completed'}],next_question:'想先了解第一款为什么值得看吗？',next_actions:[{label:'查看推荐依据',message:'为什么推荐第1个商品'}]};
 const h=harness('AgentSearch',{snapshot:{id:analysis.snapshot.id,generatedAt:analysis.snapshot.generated_at},fetch:async(url)=>url==='/__pdd_agent_query'?response({status:'running',request_id:'query-progress',message:'正在理解店铺需求'}):response(++reads===1?{status:'running',message:'正在对比昨天增长…',agent_trace:[{label:'核对同店数据',status:'completed'},{label:'对比昨天增长',status:'running'}]}:final)});
 let nodes=await send(h,'看看乙店近况');assert.match(text(nodes),/正在对比昨天增长/);assert.doesNotMatch(text(nodes),/agent_trace|request_id/);
 const briefNode=nodes.find(node=>node.type==='AgentTaskBrief');assert.deepEqual(native(briefNode.props.value.steps),[{label:'核对同店数据',status:'completed'},{label:'对比昨天增长',status:'running'}]);
 await h.fire(1200);nodes=h.render();assert.match(text(nodes),/想先了解第一款为什么值得看吗/);assert.ok(nodes.some(node=>node.type==='button'&&text(node)==='查看推荐依据'));h.unmount();
});

test('natural question and partial continuation notice are readable while old actions cannot fire',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer({next_question:'要核对昨天吗？ {"debug":"private"}',continuation_notice:'已有结果保留。 {"secret":"x"}',next_actions:[{label:'核对昨天',message:'帮我对比昨天的增长'}]}));}});
 let nodes=await send(h,'先看近况');assert.match(text(nodes),/要核对昨天吗/);assert.match(text(nodes),/已有结果保留/);assert.doesNotMatch(text(nodes),/debug|private|secret/);
 const oldButton=nodes.find(node=>node.type==='button'&&text(node)==='核对昨天');await send(h,'改看别的方向');await oldButton.props.onClick();assert.equal(requests.length,2);
 nodes=h.render();assert.equal(nodes.filter(node=>node.type==='button'&&text(node)==='核对昨天').length,1);h.unmount();
});

test('assistant shop choices wait for a user click and expire with the originating turn or cleared chat',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer({shop_choices:[{label:'合成乙店',category:'宠物',message:'查看「合成乙店」最近的数据情况'}]}));}});
 let nodes=await send(h,'帮我看家店');const original=nodes.find(node=>node.type==='AgentShopChoices');assert.ok(original);assert.equal(requests.length,1);
 await original.props.onSend('查看「合成乙店」最近的数据情况');assert.equal(requests.length,2);assert.equal(requests[1].workspace,true);assert.equal(requests[1].message,'查看「合成乙店」最近的数据情况');assert.equal(requests[1].operation_confirmation,undefined);
 await original.props.onSend('查看「合成乙店」最近的数据情况');assert.equal(requests.length,2);
 nodes=h.render();const current=nodes.filter(node=>node.type==='AgentShopChoices').at(-1);nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();await current.props.onSend('查看「合成乙店」最近的数据情况');assert.equal(requests.length,2);h.unmount();
});

test('brief connects to the original image result and supplements baseline sources without changing recommendation order',()=>{
 const snapshot={id:'brief-ui',generatedAt:'2026-10-11T04:00:00Z'},queries={runs:{rows:[{shop_id:A,run_id:'today'},{shop_id:A,run_id:'yesterday'},{shop_id:B,run_id:'other'}]},observations:{rows:[{observation_id:1,run_id:'yesterday',title:'昨天原卡'},{observation_id:2,run_id:'today',title:'当前推荐'},{observation_id:999,run_id:'other',title:'异店原卡'}]}};
 const turn={status:'completed',localId:6,answer:'核心近况',scope:{shop_id:A,run_ids:['today','yesterday']},snapshot:{id:snapshot.id,generated_at:snapshot.generatedAt},observation_ids:[2],evidence_observation_ids:[1,999,2],insight:{summary:'核心近况',shop_id:A,snapshot:{id:snapshot.id,generated_at:snapshot.generatedAt},run_ids:['today','yesterday']}};
 const h=harness('AgentAnswer'),nodes=h.render({turn,queries,snapshot,shopId:A,shopName:'合成甲店',images:new Map()});
 assert.ok(nodes.some(node=>node.type==='AgentInsightBrief'));assert.equal(nodes.some(node=>node.type==='summary'&&text(node)==='查看完整分析'),false);
 const cards=nodes.find(node=>node.type==='DataComponent');assert.deepEqual(Array.from(cards.props.displayRows,row=>row.observation_id),[2]);assert.deepEqual(Array.from(cards.props.sourceRows,row=>row.observation_id),[2,1]);assert.deepEqual(Array.from(cards.props.sourceRowsByQuery.runs,row=>row.run_id),['today','yesterday']);
 assert.match(text(nodes),/当前推荐/);assert.doesNotMatch(text(nodes),/昨天原卡|异店原卡/);
 const stale=h.render({turn,queries,snapshot:{...snapshot,generatedAt:'old'},shopId:A,images:new Map()});assert.equal(stale.some(node=>node.type==='AgentInsightBrief'||node.type==='DataComponent'),false);assert.match(text(stale),/快照版本/);
 const outOfTurn=h.render({turn:{...turn,scope:{shop_id:A,run_ids:['today']}},queries,snapshot,shopId:A,images:new Map()});assert.equal(outOfTurn.some(node=>node.type==='AgentInsightBrief'),false);assert.deepEqual(Array.from(outOfTurn.find(node=>node.type==='DataComponent').props.sourceRows,row=>row.observation_id),[2]);
});

test('invalid conversation metadata is not sent back or shown as code',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer({conversation_id:'{"secret":"invalid-session"}',task_brief:{goal:'{"secret":"x"}',status:'running',steps:[]},next_actions:[{label:'{"secret":"x"}',message:'执行'}]}));}});
 await send(h,'帮我看看今天的任务');const nodes=await send(h,'继续');
 assert.equal(requests[1].conversation_id,undefined);assert.doesNotMatch(text(nodes),/invalid-session|secret|conversation_id/);
 assert.equal(harness('AgentTaskBrief').render({value:{goal:'{"secret":"x"}',status:'running',steps:[]}}).length,0);h.unmount();
});

test('collection choices and explicit confirmation carry their originating conversation',async()=>{
 const requests=[],h=harness('AgentOperationResult',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(preview);}});
 let nodes=h.render({result:offer,conversationId:'f'.repeat(48)});
 await nodes.find(node=>node.type==='button'&&text(node).includes('合成乙店')).props.onClick();
 nodes=h.render({result:offer,conversationId:'f'.repeat(48)});await nodes.find(node=>node.type==='button'&&text(node)==='确认采集').props.onClick();
 assert.deepEqual(requests.map(item=>item.body),[{operation_choice:{token:D,option:'b'.repeat(24)},conversation_id:C},{operation_confirmation:D,conversation_id:C}]);
 assert.equal(requests.some(item=>item.body.shop_id||item.body.operation_request),false);h.unmount();
});

test('new conversation forgets old task, context and confirmation tokens',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(preview);}});
 let nodes=await send(h,'先采集店铺再挑热销');nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();
 await send(h,'好的');assert.deepEqual(requests[1],{workspace:true,message:'好的',history:[],last_observation_ids:[]});h.unmount();
});

test('an old operation callback cannot revive the previous conversation after reset',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(offer);}});
 const nodes=await send(h,'采集'),oldCallback=nodes.find(node=>node.type==='AgentOperationResult').props.onResult;
 nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();oldCallback(preview);
 await send(h,'好的');assert.equal(requests[1].conversation_id,undefined);assert.equal(requests[1].operation_context,undefined);assert.equal(requests[1].operation_confirmation,undefined);h.unmount();
});

test('compact shop-specific queries still clear their conversation and reject an old-shop callback on shop change',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(offer);}});
 const compact={...props,mode:'compact'};h.render(compact).find(node=>node.props?.className==='pdd-agent-heading').props.onClick();
 const nodes=await send(h,'采集',compact),oldCallback=nodes.find(node=>node.type==='AgentOperationResult').props.onResult;
 const next={...compact,shopId:B,shopName:'合成乙店'};h.render(next);oldCallback(preview);
 await send(h,'帮我选品',next);assert.equal(requests[1].conversation_id,undefined);assert.equal(requests[1].operation_context,undefined);assert.equal(requests[1].shop_id,B);assert.deepEqual(requests[1].history,[]);h.unmount();
});

test('workspace keeps its conversation, earlier answers and exact product references across page shop changes',async()=>{
 const input=decisionFixture(),requests=[],h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async(url,options)=>{if(url==='/__pdd_agent_query'){requests.push(JSON.parse(options.body));return response(requests.length===1?{status:'running',request_id:'cross-page'}:answer({answer:'继续核对刚才第一款。'}));}return response({...input.turn,conversation_id:C});}});
 let nodes=await send(h,'哪些值得跟踪');const next={...props,shopId:B,shopName:'合成乙店'};nodes=h.render(next);
 assert.match(text(nodes),/哪些值得跟踪/);const canvas=nodes.find(node=>node.type?.name==='AgentResultCanvas');assert.equal(canvas.props.value.status,'ready');assert.equal(canvas.props.value.shopId,A);assert.deepEqual(native(canvas.props.value.turn.observation_ids),[15,12,19,10]);
 nodes=await send(h,'看看刚才第一款',next);assert.equal(requests[1].conversation_id,C);assert.equal(requests[1].shop_id,undefined,'existing server context owns its query scope');assert.deepEqual(requests[1].last_observation_ids,[15,12,19,10]);assert.deepEqual(requests[1].history,[{role:'user',text:'哪些值得跟踪'}]);assert.match(text(nodes),/继续核对刚才第一款/);h.unmount();
});

test('an exact-shop module draft can ask about a manually selected new shop inside the existing conversation',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(answer());}});await send(h,'先看甲店商品',props);
 const draft={id:71,text:'查看「合成乙店」：最新一轮采到了什么',shopId:B,sourceLabel:'商品库 · 商品档案',submit:false},input={...props,shopId:B,shopName:'合成乙店',promptRequest:draft};h.render(input);await settle();let nodes=h.render(input);
 assert.equal(requests.length,1,'a module handoff stays an editable draft');assert.equal(nodes.find(node=>node.type==='textarea').props.value,draft.text);
 await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});nodes=h.render(input);assert.equal(requests.length,2);assert.equal(requests[1].url,'/__pdd_agent_query');assert.equal(requests[1].body.conversation_id,C);assert.equal(requests[1].body.shop_id,undefined);assert.equal(requests[1].body.message,draft.text);assert.equal(requests[1].body.operation_confirmation,undefined);assert.equal(requests[1].body.operation_context,undefined);h.unmount();
});

test('a workspace reply started before a page shop change completes in the same conversation',async()=>{
 const requests=[];let release;
 const h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push(JSON.parse(options.body));if(requests.length===1)return new Promise(resolve=>{release=()=>resolve(response(answer({answer:'甲店数据已核对。'})));});return response(answer({answer:'继续这个任务。'}));}});
 let nodes=h.render(props);nodes.find(node=>node.type==='textarea').props.onChange({target:{value:'看看甲店近况'}});nodes=h.render(props);const pending=nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});await settle();
 const next={...props,shopId:B,shopName:'合成乙店'};h.render(next);release();await pending;nodes=h.render(next);assert.match(text(nodes),/甲店数据已核对/);
 await send(h,'继续刚才的任务',next);assert.equal(requests[1].conversation_id,C);assert.equal(requests[1].shop_id,undefined);assert.deepEqual(requests[1].history,[{role:'user',text:'看看甲店近况'}]);h.unmount();
});

test('Agent module navigation carries its actual returned shop instead of the selected page shop',async()=>{
 const actions=[],h=harness('AgentSearch',{fetch:async()=>response(answer({answer:'已准备乙店商品档案。',tool:'archive',navigation_shop_id:B}))}),input={...props,onAction:command=>actions.push(command)};
 const nodes=await send(h,'打开乙店档案',input);nodes.find(node=>node.type==='button'&&text(node)==='打开商品档案').props.onClick();assert.equal(actions.length,1);assert.equal(actions[0].shopId,B);assert.equal(actions[0].view,'products');assert.equal(actions[0].tool,'archive');h.unmount();
});

test('shop-scoped module buttons stay hidden when the Agent reply omits or supplies malformed shop identity',async()=>{
 for(const navigation_shop_id of [undefined,'other','https://example.com',{},`${B}&pdd_shop=${A}`]){
  const actions=[],h=harness('AgentSearch',{fetch:async()=>response(answer({answer:'需要先核对具体店铺。',tool:'products',navigation_shop_id}))}),input={...props,onAction:command=>actions.push(command)};
  const nodes=await send(h,'打开商品筛选',input);assert.equal(nodes.some(node=>node.type==='button'&&text(node)==='打开商品筛选'),false);assert.equal(actions.length,0);assert.match(text(nodes),/需要先核对具体店铺/);h.unmount();
 }
});

test('a delayed query reply after clearing chat cannot supply the next session token',async()=>{
 const requests=[];let resolveFirst;
 const h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));if(requests.length===1)return new Promise(resolve=>{resolveFirst=resolve;});return response(answer());}});
 const pending=send(h,'帮我选品');await settle();
 h.render(props).find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();
 resolveFirst(response(answer()));await pending;await send(h,'采集');
 assert.equal(requests[1].conversation_id,undefined);assert.deepEqual(requests[1].history,[]);assert.equal(requests[1].shop_id,undefined);h.unmount();
});

test('next actions display readable labels and send a new message in the same conversation',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer({task_brief:brief,next_actions:[{label:'看看热销',message:'请找销量最高的商品'}]}));}});
 const nodes=await send(h,'接着处理今天的选品');assert.ok(nodes.find(node=>node.type==='AgentTaskBrief'));
 await nodes.find(node=>node.type==='button'&&text(node)==='看看热销').props.onClick();
 assert.equal(requests[1].message,'请找销量最高的商品');assert.equal(requests[1].conversation_id,C);assert.equal(requests[1].workspace,true);h.unmount();
});

test('workspace opening waits for the user intent and has no automatic shop query, preset menu or empty product board',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer());}}),input={...props,view:'warehouse'};
 let nodes=h.render(input);await settle();nodes=h.render(input);
 assert.equal(requests.length,0);assert.match(text(nodes),/告诉我你想处理什么/);assert.equal(nodes.some(node=>node.type==='AgentWelcome'),false);
 assert.equal(nodes.some(node=>node.props?.className==='pdd-agent-suggestions'),false);assert.doesNotMatch(text(nodes),/最近完整记录是|整理店铺近况|挑值得关注的款|选品时，你更关注/);
 const canvas=nodes.find(node=>node.type?.name==='AgentResultCanvas');assert.ok(canvas);assert.equal(canvas.props.value.status,'idle');assert.equal(harness('AgentResultCanvas').render(canvas.props).length,0);
 h.unmount();
});

test('assistant intent choices render two or three actual options and send only the selected user message',async()=>{
 for(const count of [2,3]){
  const actions=[{label:'先列店铺',message:'先列出二次元分类的全部店铺，不要采集'},{label:'核对缺失数据',message:'核对这些店铺哪些日期缺少完整数据'},{label:'准备采集',message:'先准备这些店铺的采集清单，等我核对'}].slice(0,count),requests=[];
  const h=harness('AgentSearch',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(answer({execution_mode:'workspace_agent_v2',answer:'先选你要处理的方向。',next_question:'先看店铺清单，还是核对缺失数据？',next_actions:requests.length===1?actions:[]}));}});
  let nodes=await send(h,'我想调研二次元店铺');assert.equal(requests.length,1);const buttons=nodes.filter(node=>node.type==='button'&&actions.some(action=>action.label===text(node)));
  assert.equal(buttons.length,count);assert.deepEqual(buttons.map(text),actions.map(action=>action.label));assert.equal(buttons.every(node=>node.props.disabled===false),true);
  const old=buttons[1];await old.props.onClick();assert.equal(requests.length,2);assert.equal(requests[1].url,'/__pdd_agent_query');assert.equal(requests[1].body.message,actions[1].message);assert.equal(requests[1].body.conversation_id,C);assert.equal(requests[1].body.workspace,true);
  assert.deepEqual(requests[1].body.history,[{role:'user',text:'我想调研二次元店铺'}]);assert.equal(requests[1].body.shop_id,undefined);assert.equal(requests[1].body.operation_confirmation,undefined);assert.equal(requests[1].body.operation_context,undefined);assert.equal(requests[1].body.operation_choice,undefined);
  nodes=h.render();assert.match(text(nodes),/你：核对这些店铺哪些日期缺少完整数据/);assert.equal(nodes.filter(node=>node.type==='button'&&actions.some(action=>action.label===text(node))).length,0);await old.props.onClick();assert.equal(requests.length,2);h.unmount();
 }
});

test('assistant choice double clicks are serialized while busy and do not trigger a write confirmation',async()=>{
 const actions=[{label:'看低价款',message:'比较二次元分类内低价产品的证据'},{label:'看高价款',message:'比较二次元分类内高价产品的证据'}],requests=[];let release;
 const h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));if(requests.length===1)return response(answer({execution_mode:'workspace_agent_v2',next_actions:actions}));return new Promise(resolve=>{release=()=>resolve(response(answer({execution_mode:'workspace_agent_v2',next_actions:actions})));});}});
 let nodes=await send(h,'先看看价格'),old=nodes.find(node=>node.type==='button'&&text(node)==='看低价款');const pending=old.props.onClick();await settle();await old.props.onClick();assert.equal(requests.length,2);
 nodes=h.render();assert.equal(nodes.find(node=>node.type==='button'&&node.props.type==='submit').props.disabled,true);assert.equal(nodes.some(node=>node.type==='button'&&actions.some(action=>action.label===text(node))&&!node.props.disabled),false);
 assert.equal(requests[1].message,actions[0].message);assert.equal(requests[1].operation_confirmation,undefined);release();await pending;await settle();nodes=h.render();assert.equal(nodes.filter(node=>node.type==='button'&&actions.some(action=>action.label===text(node))).length,2);
 await old.props.onClick();assert.equal(requests.length,2);h.unmount();
});

test('intent choice callbacks pause outside the workbench and keep the same conversation after returning',async()=>{
 const requests=[],choice={label:'看跨店比较',message:'对比已选店铺的增长证据，不采集'},h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(answer({execution_mode:'workspace_agent_v2',next_actions:[choice]}));}});
 let nodes=await send(h,'调研二次元分类'),old=nodes.find(node=>node.type==='button'&&text(node)===choice.label);
 h.render({...props,active:false,shopId:B,shopName:'合成乙店'});await old.props.onClick();assert.equal(requests.length,1);
 nodes=h.render({...props,active:true,shopId:B,shopName:'合成乙店'});assert.match(text(nodes),/你：调研二次元分类/);await nodes.find(node=>node.type==='button'&&text(node)===choice.label).props.onClick();assert.equal(requests.length,2);assert.equal(requests[1].conversation_id,C);assert.equal(requests[1].message,choice.message);assert.equal(requests[1].shop_id,undefined);h.unmount();
});

test('workspace answers without real next actions leave the next step to the user instead of inventing fixed follow ups',async()=>{
 for(const payload of [{}, {execution_mode:'workspace_agent_v2'}, {execution_mode:'workspace_agent_v2',next_actions:[{label:'{"args":[]}',message:'执行'}]}, {execution_mode:'workspace_agent_v2',next_actions:Array.from({length:4},(_,index)=>({label:`建议${index+1}`,message:`查看方向${index+1}`}))}]){
  const h=harness('AgentSearch',{fetch:async()=>response(answer({answer:'已经回答你的问题。',next_question:'',...payload}))}),nodes=await send(h,'先看店铺清单');
  assert.equal(nodes.some(node=>node.props?.className==='pdd-agent-suggestions'),false);assert.equal(nodes.some(node=>node.props?.className==='agent-next-question'),false);assert.doesNotMatch(text(nodes),/核对昨天|第2项商品来源|args/);h.unmount();
 }
});

test('task cards show owners and accessible step status and hide malformed metadata',()=>{
 const h=harness('AgentTaskBrief'),nodes=h.render({value:brief});assert.match(text(nodes),/采集助手 → 选品助手/);assert.match(text(nodes),/采集商品：已完成/);assert.match(text(nodes),/挑选热销商品：正在处理/);
 assert.equal(nodes.filter(node=>node.type==='li'&&node.props['aria-current']==='step').length,1);
 for(const invalid of [null,{}, {...brief,status:'shell'}, {...brief,goal:{}}, {...brief,goal:'x'.repeat(241)}, {...brief,steps:[{label:'执行',status:'execute'}]}, {...brief,steps:Array.from({length:7},()=>brief.steps[0])}, {...brief,steps:'[]'}])assert.equal(h.render({value:invalid}).length,0);
 assert.deepEqual(tasks.taskActions([{label:'看看商品',message:'展示商品'},{label:'重复按钮',message:'展示商品'},{label:'{"args":[]}',message:'执行'}]),[{label:'看看商品',message:'展示商品'}]);
 assert.deepEqual(tasks.taskActions({label:'错误结构'}),[]);assert.deepEqual(tasks.taskActions(Array.from({length:4},()=>({label:'看看商品',message:'展示商品'}))),[]);
});

test('completed collection continues polling through analysis and stops when the answer arrives',async()=>{
 const requests=[],updates=[],completed={...receipt,follow_up_status:'completed',analysis_result:analysis};
 const h=harness('AgentOperationResult',{fetch:async(url,options)=>{requests.push({url,method:options.method||'GET'});return response(requests.length===1?{...receipt}:completed);}});
 h.render({result:receipt,onResult:result=>updates.push(result)});await h.fire(3000);h.render({result:receipt,onResult:result=>updates.push(result)});await h.fire(3000);
 const nodes=h.render({result:receipt,onResult:result=>updates.push(result)});
 assert.deepEqual(requests,[{url:`/__pdd_agent_result?id=${E}`,method:'GET'},{url:`/__pdd_agent_result?id=${E}`,method:'GET'}]);
 assert.equal(updates.at(-1).analysis_result,analysis);assert.equal([...h.timers.values()].some(timer=>timer.delay===3000),false);assert.doesNotMatch(text(nodes),/正在接着分析/);h.unmount();
});

test('blocked follow-up does not poll forever or claim that analysis completed',()=>{
 const h=harness('AgentOperationResult'),nodes=h.render({result:{...receipt,follow_up_status:'blocked'}});
 assert.match(text(nodes),/后续分析需要处理/);assert.equal([...h.timers.values()].some(timer=>timer.delay===3000),false);
 assert.equal(tasks.taskPolling({...receipt,status:'paused',follow_up_status:'waiting'}),false);assert.equal(tasks.taskPolling({...receipt,status:'running',follow_up_status:'waiting'}),true);h.unmount();
});

test('follow-up analysis must be completed and bound to a collection target',()=>{
 const completed={...receipt,follow_up_status:'completed',analysis_result:analysis};assert.equal(tasks.taskAnalysis(completed),analysis);
 for(const changed of [{follow_up_status:'running'},{targets:[{shop_id:A,shop_name:'合成甲店'}]},{rows:[]},{rows:[{...receipt.rows[0],shop_id:A}]},{analysis_result:{...analysis,status:'running'}},{analysis_result:{...analysis,scope:{shop_id:B,run_ids:null}}},{analysis_result:{...analysis,observation_ids:null}},{analysis_result:{...analysis,answer:{text:'猜测'}}}])assert.equal(tasks.taskAnalysis({...completed,...changed}),null);
 for(const job of [{kind:'sku'},{status:'partial'},{dashboard_built:false},{saved_run_id:'run-a'}])assert.equal(tasks.taskAnalysis({...completed,rows:[{...receipt.rows[0],job:{...receipt.rows[0].job,...job}}]}),null);
});

test('follow-up answer uses the task shop and only unchanged reviewed rows from its snapshot',async()=>{
 const queries={shops:{rows:[{shop_id:A,shop_name:'合成甲店'},{shop_id:B,shop_name:'合成乙店'}]},runs:{rows:[{shop_id:A,run_id:'run-a'},{shop_id:B,run_id:'run-b'}]},observations:{rows:[{observation_id:1,run_id:'run-a',title:'甲店商品'},{observation_id:2,run_id:'run-b',title:'乙店商品'}]}};
 const snapshot={id:analysis.snapshot.id,generatedAt:analysis.snapshot.generated_at},completed={...receipt,follow_up_status:'completed',analysis_result:{...analysis,observation_ids:[1,2,999]}};
 const h=harness('AgentSearch',{queries,snapshot,fetch:async()=>response(completed)}),nodes=await send(h,'采集合成乙店，之后帮我挑热销');
 const canvas=nodes.find(node=>typeof node.type==='function'&&node.type.name==='AgentResultCanvas');assert.ok(canvas);assert.equal(canvas.props.value.status,'ready');
 const component=harness('AgentResultCanvas').render(canvas.props).find(node=>typeof node.type==='function'&&node.type.name==='AgentAnswer');assert.ok(component);assert.equal(component.props.shopId,B);assert.equal(component.props.shopName,'合成乙店');
 const evidence=h.exports.agentEvidence(queries,B,component.props.turn,snapshot);assert.deepEqual(native(evidence.rows),[queries.observations.rows[1]]);assert.equal(evidence.rejected_count,2);assert.equal(evidence.rows[0],queries.observations.rows[1]);
 assert.deepEqual(native(h.exports.agentEvidence(queries,A,component.props.turn,snapshot).rows),[]);
 assert.deepEqual(native(h.exports.agentEvidence(queries,B,component.props.turn,{...snapshot,generatedAt:'old'}).rows),[]);h.unmount();
});

test('outdated follow-up snapshot opens the exact task shop in a new tab and keeps chat intact',async()=>{
 const snapshot={id:'snapshot-older',generatedAt:'old'},completed={...receipt,follow_up_status:'completed',analysis_result:analysis};
 const h=harness('AgentSearch',{snapshot,fetch:async()=>response(completed)}),nodes=await send(h,'采集后分析');
 const link=nodes.find(node=>node.type==='a'&&text(node).includes('最新商品'));assert.ok(link);assert.equal(link.props.target,'_blank');assert.equal(link.props.rel,'noopener noreferrer');
 assert.equal(new URL(link.props.href,'http://127.0.0.1:8878').searchParams.get('pdd_shop'),B);assert.match(text(link),/保留当前对话/);
 const canvas=nodes.find(node=>typeof node.type==='function'&&node.type.name==='AgentResultCanvas');assert.equal(canvas.props.value.status,'stale');
 const rendered=harness('AgentResultCanvas').render(canvas.props);assert.match(text(rendered),/数据已更新，请重新查询/);assert.equal(rendered.some(node=>node.type==='DataComponent'),false);assert.equal(rendered.some(node=>node.type==='img'),false);h.unmount();
});

test('latest product navigation rejects arbitrary URLs and only uses validated shop identity',()=>{
 const href=tasks.latestGoodsHref(B),url=new URL(href,'http://127.0.0.1:8878');assert.equal(url.searchParams.get('pdd_shop'),B);assert.equal(url.searchParams.get('pdd_view'),'products');
 for(const value of [null,'',{},'https://example.com','javascript:alert(1)',`${B}&pdd_shop=${A}`])assert.equal(tasks.latestGoodsHref(value),null);
});

test('a follow-up product question references the reviewed previous analysis, not current-shop cards',async()=>{
 const queries={runs:{rows:[{shop_id:A,run_id:'run-a'},{shop_id:B,run_id:'run-b'}]},observations:{rows:[{observation_id:1,run_id:'run-a'},{observation_id:2,run_id:'run-b'}]}};
 const snapshot={id:analysis.snapshot.id,generatedAt:analysis.snapshot.generated_at},requests=[];
 const h=harness('AgentSearch',{queries,snapshot,fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(requests.length===1?{...receipt,follow_up_status:'completed',analysis_result:analysis}:answer());}});
 await send(h,'采集合成乙店，帮我挑热销');await send(h,'第一个商品的参考来源');
 assert.equal(requests[1].conversation_id,C);assert.equal(requests[1].operation_request,E);assert.deepEqual(requests[1].last_observation_ids,[2]);h.unmount();
});

function decisionFixture(){
 const snapshot={id:'decision-reviewed',generatedAt:'2026-10-11T06:00:00Z'},ids=[15,12,19,10],runs=[{shop_id:A,run_id:'current'},{shop_id:A,run_id:'baseline'}];
 const current=ids.map((id,index)=>({observation_id:id,run_id:'current',title:`已审候选${index+1}`,sales_raw:'已拼25件',price_raw:'¥8',asset_sha256:String(index+1).repeat(64),image_content_status:'verified_local'}));
 const previous=current.map(row=>({...row,observation_id:row.observation_id+100,run_id:'baseline',sales_raw:'已拼20件'}));
 const assets=current.map(row=>({sha256:row.asset_sha256,integrity_status:'verified_local',data_url:`/__pdd_image/${row.asset_sha256}`}));
 const candidates=current.map(row=>({observation_id:row.observation_id,previous_observation_id:row.observation_id+100,run_id:'current',previous_run_id:'baseline',delta:5,growth_rate:.25,basis:'confirmed_goods_id',reason:'原卡展示数从20增长到25。'}));
 const decision={headline:'这4款可以继续观察增长。',comparison_key:'yesterday',evidence_state:'tracking_candidates',items:candidates.map(row=>({observation_id:row.observation_id,state:'follow',label:'值得跟踪',reason:'两日完整记录可比，可继续观察。'})),gaps:[],next_question:'先查看第一款为什么值得跟踪吗？'};
 const insight={shop_id:A,snapshot:{id:snapshot.id,generated_at:snapshot.generatedAt},run_ids:['current','baseline'],summary:'详细旧摘要。',freshness:{today:'2026-10-11',latest_at:'2026-10-11T05:00:00Z'},comparisons:[{key:'yesterday',label:'今天对比昨天',from_date:'2026-10-10',to_date:'2026-10-11',state:'available',compared_count:4,growth_count:4}],candidates,decision};
 const turn={status:'completed',localId:1,answer:'详细旧摘要。',snapshot:insight.snapshot,scope:{shop_id:A,run_ids:insight.run_ids},observation_ids:ids,evidence_observation_ids:previous.map(row=>row.observation_id),insight,next_question:decision.next_question,next_actions:[{label:'看第一款依据',message:'为什么推荐第1个商品'},{label:'对比前天',message:'帮我对比前天的增长'},{label:'其他方向',message:'看累计销量'}],task_brief:{goal:'筛选值得跟踪的商品',owner:'选品助手',status:'completed',steps:[{label:'核对日期与增长',status:'completed'}]}};
 return{turn,queries:{runs:{rows:runs},observations:{rows:[...current,...previous]},image_assets:{rows:assets}},snapshot,shopId:A,shopName:'合成甲店',images:new Map(assets.map(row=>[row.sha256,row]))};
}

test('decision image cards show three original candidates and expand without changing identity or evidence',()=>{
 const input=decisionFixture(),h=harness('AgentAnswer');let nodes=h.render(input);
 const cards=nodes.find(node=>node.type==='DataComponent');assert.equal(cards.props.title,'本次跟踪候选');
 assert.deepEqual(Array.from(cards.props.displayRows,row=>row.observation_id),[15,12,19,10]);
 assert.deepEqual(Array.from(cards.props.sourceRows,row=>row.observation_id),[15,12,19,10,115,112,119,110]);
 assert.equal(nodes.filter(node=>node.type==='article').length,3);
 const facts=nodes.filter(node=>node.type?.name==='AgentDecisionFacts');assert.deepEqual(Array.from(facts,node=>node.props.item.observation_id),[15,12,19]);
 assert.deepEqual(nodes.filter(node=>node.type==='img').map(node=>node.props.src),input.queries.image_assets.rows.slice(0,3).map(row=>row.data_url));
 nodes.find(node=>node.props?.className==='agent-answer-photo').props.onClick();nodes=h.render(input);assert.equal(nodes.find(node=>node.type==='AgentProductDetail').props.rows[0],input.queries.observations.rows[0]);
 nodes.find(node=>node.type==='button'&&text(node)==='查看其余 1 款').props.onClick();nodes=h.render(input);assert.equal(nodes.filter(node=>node.type==='article').length,4);assert.deepEqual(Array.from(nodes.filter(node=>node.type?.name==='AgentDecisionFacts'),node=>node.props.item.observation_id),[15,12,19,10]);
 const legacy={...input,turn:{...input.turn,insight:{...input.turn.insight,decision:undefined}}},old=harness('AgentAnswer').render(legacy);assert.equal(old.filter(node=>node.type==='article').length,4);assert.equal(old.some(node=>node.type?.name==='AgentDecisionFacts'),false);
});

test('decision scope cannot annotate missing card references, cross-shop runs or stale snapshots',()=>{
 const input=decisionFixture(),h=harness('AgentAnswer');
 for(const changes of [{observation_ids:[15]},{scope:{shop_id:B,run_ids:['current','baseline']}},{scope:{shop_id:A,run_ids:['current']}},{snapshot:{...input.turn.snapshot,generated_at:'old'}}]){
  const nodes=h.render({...input,turn:{...input.turn,...changes}});assert.equal(nodes.some(node=>node.type?.name==='AgentDecisionFacts'),false);
 }
});

test('a valid decision asks one current question, offers at most two actions and removes composer duplicates',async()=>{
 const input=decisionFixture(),requests=[],focus=[],h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async(url,options)=>{if(url==='/__pdd_agent_query'){requests.push(JSON.parse(options.body));return response({status:'running',request_id:'decision-query'});}return response({...input.turn,conversation_id:C});}}),options={...props,onDecisionFocus:value=>focus.push(value)};
 let nodes=await send(h,'帮我选值得跟踪的款',options);
 assert.equal(nodes.filter(node=>node.props?.className==='agent-next-prompt').length,1);assert.match(text(nodes.find(node=>node.props?.className==='agent-next-prompt')),/先查看第一款/);
 const following=nodes.find(node=>node.props?.className==='agent-next-question');assert.equal(following.props.children[1].props.children.length,2);
 assert.equal(nodes.find(node=>node.type==='form').props.children.some(node=>node?.props?.className==='pdd-agent-suggestions'),false);
 assert.equal(nodes.find(node=>node.type==='AgentTaskBrief').props.compact,true);assert.equal(focus.at(-1),true);
 const oldAction=nodes.find(node=>node.type==='button'&&text(node)==='看第一款依据');nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();nodes=h.render(options);await oldAction.props.onClick();assert.equal(requests.length,1);assert.equal(focus.at(-1),false);
 assert.equal(nodes.find(node=>node.type==='form').props.children.some(node=>node?.props?.className==='pdd-agent-suggestions'),false);h.unmount();
});

test('only completed decision tasks collapse while ongoing or blocked work remains exposed',()=>{
 const h=harness('AgentTaskBrief'),completed={...brief,status:'completed',steps:brief.steps.map(step=>({...step,status:'completed'}))};
 const nodes=h.render({value:completed,compact:true});assert.equal(nodes[0].type,'details');assert.notEqual(nodes[0].props.open,true);assert.match(text(nodes.find(node=>node.type==='summary')),/已核对数据/);
 for(const status of ['waiting','running','blocked','cancelled'])assert.equal(h.render({value:{...brief,status},compact:true})[0].type,'section');
 assert.equal(h.render({value:completed})[0].type,'section');
});

test('a follow-up for the fourth candidate retains its original index even when only three cards are visible',async()=>{
 const input=decisionFixture(),turn=input.turn,requests=[];
 turn.insight.candidates=turn.insight.candidates.map((item,index)=>index<3?{...item,basis:'provisional_title_image'}:item);
 turn.insight.decision.items=turn.insight.decision.items.map((item,index)=>index<3?{...item,state:'verify',label:'先核验'}:item);
 turn.insight.decision.next_question='要先查看第4款的增长依据吗？';turn.next_question=turn.insight.decision.next_question;turn.next_actions=[{label:'查看第4款依据',message:'为什么推荐第4个商品'}];
 const h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async(url,options)=>{if(url==='/__pdd_agent_query'){requests.push(JSON.parse(options.body));return response({status:'running',request_id:'mixed-candidates'});}return response({...turn,conversation_id:C});}});
 const nodes=await send(h,'哪些商品值得跟踪');assert.match(text(nodes.find(node=>node.props?.className==='agent-next-prompt')),/第4款/);
 await nodes.find(node=>node.type==='button'&&text(node)==='查看第4款依据').props.onClick();assert.equal(requests[1].message,'为什么推荐第4个商品');assert.deepEqual(requests[1].last_observation_ids,[15,12,19,10]);
 const answer=harness('AgentAnswer').render(input);assert.equal(answer.filter(node=>node.type==='article').length,3);assert.equal(answer.some(node=>node.type==='button'&&text(node)==='查看其余 1 款'),true);h.unmount();
});

test('canvas is owned only by the last current conversation turn and never falls back to a catalogue or old answer',()=>{
 const input=decisionFixture(),select=harness('AgentSearch').exports.agentResultCanvas,first={...input.turn,shop_id:A,question:'找增长'};
 const read=(turns,extra={})=>select({turns,shopId:A,queries:input.queries,snapshot:input.snapshot,...extra});
 assert.equal(read([]).status,'idle');assert.equal(read([first]).status,'ready');assert.deepEqual(native(read([first]).turn.observation_ids),[15,12,19,10]);
 for(const [status,expected] of [['assistant','hidden'],['operation','hidden'],['action','hidden'],['running','running'],['failed','failed']]){
  const result=read([first,{shop_id:A,localId:2,status,question:'新的话题'}]);assert.equal(result.status,expected);assert.equal(result.turn,undefined);
 }
 assert.equal(read([first],{busy:true}).status,'running');assert.equal(read([first],{active:false}).status,'hidden');
 assert.equal(read([first],{shopId:B}).status,'idle');
 assert.equal(read([first,{...first,localId:2,observation_ids:[],evidence_observation_ids:[],insight:undefined}]).status,'empty');
 assert.equal(read([{...first,snapshot:{...first.snapshot,generated_at:'old'}}]).status,'stale');
 assert.equal(read([{...first,observation_ids:[999]}]).status,'invalid');
 assert.equal(read([{...first,scope:{...first.scope,run_ids:['other']}}]).status,'invalid');
});

test('current results render once below conversation, past product replies stay in closed disclosures',async()=>{
 const input=decisionFixture(),h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async url=>response(url==='/__pdd_agent_query'?{status:'running',request_id:'query'}:{...input.turn,conversation_id:C})});
 let nodes=await send(h,'帮我选品');
 assert.equal(nodes.filter(node=>node.type?.name==='AgentAnswer').length,0);
 let canvas=nodes.find(node=>node.type?.name==='AgentResultCanvas');assert.equal(canvas.props.value.status,'ready');assert.deepEqual(native(canvas.props.value.turn.observation_ids),input.turn.observation_ids);
 const canvasNodes=harness('AgentResultCanvas').render(canvas.props);assert.equal(canvasNodes.filter(node=>node.type?.name==='AgentAnswer').length,1);
 assert.match(text(nodes),/查看本次结果/);
 nodes=await send(h,'第二个商品的参考来源');
 assert.equal(nodes.filter(node=>node.type?.name==='AgentAnswer').length,1,'previous answer only exists within its details');
 const history=nodes.find(node=>node.type==='details'&&text(node.props.children[0])==='查看这次商品结果');assert.ok(history);assert.notEqual(history.props.open,true);
 canvas=nodes.find(node=>node.type?.name==='AgentResultCanvas');assert.equal(canvas.props.value.turn.localId,2);h.unmount();
});

test('decision comparison table and chart show verified interval growth, never cumulative-sales substitutes',()=>{
 const input=decisionFixture();input.turn.insight.decision.items.splice(1,1);input.turn.evidence_observation_ids=[];
 const h=harness('AgentAnswer');let nodes=h.render(input);nodes.find(node=>node.type==='button'&&text(node)==='对比表').props.onClick();nodes=h.render(input);
 assert.match(text(nodes),/2026-10-10 → 2026-10-11/);assert.match(text(nodes),/区间增量/);assert.match(text(nodes),/\+5 件/);assert.match(text(nodes),/\+25%/);assert.match(text(nodes),/无可比依据/);
 assert.doesNotMatch(text(nodes),/已拼25件/);
 const evidence=nodes.find(node=>node.type==='DataComponent');assert.deepEqual(Array.from(evidence.props.displayRows,row=>row.observation_id),[15,12,19,10]);
 assert.deepEqual(Array.from(evidence.props.sourceRows,row=>row.observation_id),[15,12,19,10,115,119,110]);
 nodes.find(node=>node.type==='button'&&text(node)==='图表').props.onClick();nodes=h.render(input);
 const bars=nodes.filter(node=>node.props?.className==='agent-bar-row');assert.deepEqual(bars.map(node=>text(node.props.children[2])),['+5','未知','+5']);
 assert.equal(bars[1].props.children[1].props.children,false);assert.match(text(nodes),/区间展示数增量/);assert.doesNotMatch(text(nodes),/累计精确销量/);
});

test('legacy trend table and chart use unique reviewed signals, retain dates, and leave missing changes unknown',()=>{
 const input=decisionFixture();input.turn={...input.turn,insight:undefined,tool_calls:[{tool:'trends'}]};
 const signal={shop_id:A,run_id:'current',observation_id:15,latest_delta:7,label:'增长线索',identity_confirmed:false,basis:'provisional_title_image',evidence_dates:['2026-10-09','2026-10-10'],evidence_observation_ids:[15,115]};
 input.queries.trend_signals={rows:[signal,{...signal,observation_id:12},{...signal,observation_id:12},{...signal,observation_id:19,shop_id:B}]};
 const h=harness('AgentAnswer');let nodes=h.render(input);nodes.find(node=>node.type==='button'&&text(node)==='图表').props.onClick();nodes=h.render(input);
 const bars=nodes.filter(node=>node.props?.className==='agent-bar-row');assert.deepEqual(bars.map(node=>text(node.props.children[2])),['+7','未知','未知','未知']);assert.match(text(bars[0]),/2026-10-09 → 2026-10-10/);assert.match(text(bars[0]),/身份待核对/);
 nodes.find(node=>node.type==='button'&&text(node)==='对比表').props.onClick();nodes=h.render(input);assert.match(text(nodes),/\+7 件/);assert.match(text(nodes),/无可比依据/);assert.doesNotMatch(text(nodes),/已拼25件/);
});

test('navigation hides results without dropping the same conversation or its in-flight reply',async()=>{
 const input=decisionFixture(),requests=[];let release;
 const h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async(url,options)=>{if(url==='/__pdd_agent_query'){requests.push(JSON.parse(options.body));return response({status:'running',request_id:'navigation'});}return new Promise(resolve=>{release=()=>resolve(response({...input.turn,conversation_id:C}));});}});
 let nodes=h.render(props);nodes.find(node=>node.type==='textarea').props.onChange({target:{value:'帮我选品'}});nodes=h.render(props);
 const pending=nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});await settle();
 nodes=h.render({...props,active:false});assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'hidden');release();await pending;
 nodes=h.render(props);assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'ready');
 nodes.find(node=>node.type==='textarea').props.onChange({target:{value:'为什么推荐第1个商品'}});nodes=h.render(props);const next=nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});await settle();assert.equal(requests[1].conversation_id,C);assert.deepEqual(requests[1].last_observation_ids,[15,12,19,10]);release();await next;h.unmount();
});

test('selected product order stays identical in photos, decision facts, table, chart and original evidence',()=>{
 const input=decisionFixture(),ids=[19,15];input.turn.observation_ids=ids;input.turn.selection_applied=true;
 input.turn.insight.candidates=ids.map(id=>input.turn.insight.candidates.find(row=>row.observation_id===id));
 input.turn.insight.observation_ids=ids;input.turn.insight.decision.items=ids.map(id=>input.turn.insight.decision.items.find(row=>row.observation_id===id));
 const h=harness('AgentAnswer');let nodes=h.render(input);
 assert.deepEqual(Array.from(nodes.find(node=>node.type==='DataComponent').props.displayRows,row=>row.observation_id),ids);
 assert.deepEqual(Array.from(nodes.filter(node=>node.type?.name==='AgentDecisionFacts'),node=>node.props.item.observation_id),ids);
 assert.deepEqual(nodes.filter(node=>node.type==='img').map(node=>node.props.src),[input.queries.image_assets.rows[2].data_url,input.queries.image_assets.rows[0].data_url]);
 nodes.find(node=>node.type==='button'&&text(node)==='对比表').props.onClick();nodes=h.render(input);
 const labels=nodes.filter(node=>node.type==='th'&&node.props.scope==='row').map(text);assert.match(labels[0],/第 1 款已审候选3/);assert.match(labels[1],/第 2 款已审候选1/);
 nodes.find(node=>node.type==='button'&&text(node)==='图表').props.onClick();nodes=h.render(input);
 assert.deepEqual(nodes.filter(node=>node.props?.className==='agent-bar-row').map(node=>node.props.children[0].props.title),['已审候选3','已审候选1']);
 assert.equal(nodes.find(node=>node.type==='DataComponent').props.sourceRows.some(row=>row.observation_id===119),true);
});

test('selected sales results describe conversation order instead of falsely claiming a sales sort',()=>{
 const input=decisionFixture();input.turn={...input.turn,selection_applied:true,insight:undefined,observation_ids:[19,15],tool_calls:[{tool:'search'}]};
 const nodes=harness('AgentAnswer').render(input);assert.match(text(nodes),/按本次沟通顺序/);assert.doesNotMatch(text(nodes),/按累计销量排序/);
});

test('workspace model reply and its next question are visible before product evidence without template substitution',async()=>{
 const input=decisionFixture();input.turn={...input.turn,execution_mode:'workspace_agent_v2',answer:'先看徽章，它的增长已核对；第二款还需核验身份。',next_question:'要把已核实的徽章加入关注吗？',next_actions:[]};
 const h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async url=>response(url==='/__pdd_agent_query'?{status:'running',request_id:'workspace-model'}:{...input.turn,conversation_id:C})});
 const nodes=await send(h,'哪些值得跟踪');const receipt=nodes.find(node=>node.props?.className==='agent-result-receipt');assert.match(text(receipt),/先看徽章/);
 const follow=nodes.find(node=>node.props?.className==='agent-next-prompt');assert.equal(text(follow),input.turn.next_question);assert.doesNotMatch(text(nodes),/先查看第一款为什么值得跟踪/);
 const answerNodes=harness('AgentAnswer').render(input),reply=answerNodes.find(node=>node.props?.className==='pdd-agent-answer-text'),brief=answerNodes.find(node=>node.type==='AgentInsightBrief');
 assert.equal(text(reply),input.turn.answer);assert.equal(brief.props.suppressSummary,true);assert.ok(answerNodes.indexOf(reply)<answerNodes.indexOf(brief));assert.equal(answerNodes.some(node=>node.type==='summary'&&text(node)==='查看完整分析'),false);h.unmount();
});

test('workspace empty next question stays empty and stale product replies retain the snapshot warning',async()=>{
 const input=decisionFixture();input.turn={...input.turn,execution_mode:'workspace_agent_v2',answer:'这次先查看商品情况。',next_question:'',next_actions:[]};
 const h=harness('AgentSearch',{queries:input.queries,snapshot:input.snapshot,fetch:async url=>response(url==='/__pdd_agent_query'?{status:'running',request_id:'workspace-model'}:{...input.turn,conversation_id:C})});
 const nodes=await send(h,'先看商品');assert.equal(nodes.some(node=>node.props?.className==='agent-next-prompt'),false);h.unmount();
 const stale=harness('AgentAnswer').render({...input,snapshot:{...input.snapshot,generatedAt:'2026-10-12T06:00:00Z'}});
 assert.match(text(stale),/快照版本与本页不同/);assert.equal(stale.some(node=>node.type==='img'),false);
});

test('workspace suppressed fixed summary keeps comparison dates, warnings, metrics and original source rows',()=>{
 const input=decisionFixture();input.turn.insight.decision.gaps=['第二款商品身份尚未核实。'];input.turn.insight.metrics=[{label:'已核对商品',value:4}];
 const nodes=harness('AgentInsightBrief').render({insight:input.turn.insight,queries:input.queries,snapshot:input.snapshot,shopId:A,turnId:1,suppressSummary:true});
 assert.doesNotMatch(text(nodes),/这4款可以继续观察增长|详细旧摘要/);assert.match(text(nodes),/10月10日 → 10月11日/);assert.match(text(nodes),/第二款商品身份尚未核实/);assert.match(text(nodes),/已核对商品4/);
 assert.deepEqual(Array.from(nodes.find(node=>node.type==='DataComponent').props.sourceRows,row=>row.observation_id),[15,12,19,10,115,112,119,110]);
});
