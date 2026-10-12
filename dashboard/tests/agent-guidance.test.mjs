import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as guidance from '../src/content/dashboard/agent-guidance-model.js';
import * as operations from '../src/content/dashboard/agent-operation-model.js';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import * as taskModel from '../src/content/dashboard/agent-task-model.js';

const root=path.resolve(import.meta.dirname,'../..'),content=path.join(root,'dashboard/src/content/dashboard');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(root,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler(),A='shop_'+'a'.repeat(24),B='shop_'+'b'.repeat(24),T='c'.repeat(48),U='d'.repeat(48);
const offer={operation:true,status:'awaiting_choice',dialogue_token:T,message:'这次想采集哪家店？',targets:[],rows:[],choices:[{id:'a'.repeat(24),label:'合成甲店',type:'shop',note:'二次元 · 已有商品记录'},{id:'b'.repeat(24),label:'合成乙店',type:'shop',note:'宠物 · 首次采集'}]};
const preview={operation:true,status:'awaiting_confirmation',dialogue_token:U,confirmation_token:U,confirmation_label:'确认采集',message:'已选合成乙店，确认后采集。',targets:[{shop_id:B,shop_name:'合成乙店'}],rows:[],scope_note:'采集商品和主图，完成后更新页面。'};
const running={operation:true,status:'running',request_id:'e'.repeat(48),message:'正在处理合成乙店。',targets:preview.targets,rows:[]};
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
const store=()=>{const values=new Map();return {getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value)};};
const response=data=>({ok:true,status:data.status==='running'?202:200,json:async()=>data});
function harness(name,{fetch=async()=>response(offer),storage=store(),queries={},snapshot={}}={}){
 let cursor=0,refsCursor=0;const states=[],refs=[];
 const react={useEffect(){},useMemo:fn=>fn(),useRef:value=>refs[refsCursor++]??(refs[refsCursor-1]={current:value}),useState(initial){const i=cursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];}};
 const modules={'agent-guidance-model.js':guidance,'agent-operation-model.js':operations,'business-presentation.js':business,'agent-workspace-model.js':workspace,'agent-task-model.js':taskModel};
 const exports={},jsx=(type,props)=>({type,props});
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{useDataApp:()=>({queries,snapshot})}:modules[path.basename(id)]||{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},fetch,window:{localStorage:storage},Map,Set,Date,JSON,Number,String,Boolean,Object,Array,Intl,URL,TextEncoder,AbortController,setTimeout,clearTimeout};
 vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,name+'.jsx'),'utf8'),{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(row=>collect(row,nodes));if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {storage,render(props){cursor=0;refsCursor=0;const nodes=[];collect(exports[name](props),nodes);return nodes;}};
}
const props={mode:'workspace',shopId:A,shopName:'合成甲店'};
const write=async(h,value)=>{let nodes=h.render(props);nodes.find(node=>node.type==='textarea').props.onChange({target:{value}});nodes=h.render(props);await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});return h.render(props);};

test('attention memory only accepts bounded explicit preferences and tolerates unavailable storage',()=>{
 const storage=store();assert.equal(guidance.readAttention(storage),'');
 assert.equal(guidance.rememberAttention(storage,'growth'),true);assert.equal(guidance.readAttention(storage),'growth');
 assert.equal(guidance.rememberAttention(storage,'arbitrary command'),false);assert.equal(guidance.readAttention(storage),'growth');
 storage.setItem(guidance.ATTENTION_KEY,'{"version":2,"focus":"growth"}');assert.equal(guidance.readAttention(storage),'');
 assert.equal(guidance.rememberAttention({setItem(){throw Error('blocked');}},'sales'),false);
 assert.equal(guidance.readAttention({getItem(){throw Error('blocked');}}),'');
});
test('opening suggestions distinguish fresh, older complete and pending identity using only the same shop',()=>{
 const queries={runs:{rows:[{shop_id:A,status:'complete',end_boundary_observed:true,observed_to:'2026-10-10T02:00:00Z'},{shop_id:B,status:'complete',end_boundary_observed:true,observed_to:'2026-10-11T02:00:00Z'},{shop_id:A,status:'partial',end_boundary_observed:false,observed_to:'2026-10-11T03:00:00Z'}]}};
 const value=guidance.welcomeAdvice({shopId:A,shopName:'合成甲店',queries,now:Date.parse('2026-10-11T04:00:00Z')});
 assert.match(value.message,/合成甲店.*2026-10-10/);assert.equal(value.actions[0].query,'查看「合成甲店」最近的数据情况');assert.equal(value.actions.some(action=>/采集.*热销/.test(action.query)),false);
 const ready=guidance.welcomeAdvice({selectedTarget:{display_name:'合成新店',run_count:0,onboarding:{can_collect:true}}});assert.match(ready.message,/合成新店已识别/);
 const unverified=guidance.welcomeAdvice({selectedTarget:{display_name:'待核验',run_count:0}});assert.equal(unverified.actions[0].query,'添加竞品店铺');
 const preferred=guidance.welcomeAdvice({focus:'growth'});assert.match(preferred.message,/优先关注增长变化/);
});
test('workbench starts with a concise open invitation without unsolicited shop analysis or preferences',()=>{
 let calls=0;const h=harness('AgentSearch',{fetch:async()=>{calls++;return response(offer);}}),nodes=h.render(props);
 const welcome=nodes.find(node=>node.props?.className==='agent-conversation-welcome');assert.ok(welcome);assert.match(text(welcome),/告诉我你想处理什么/);assert.match(text(welcome),/根据你的目标.*下一步选项/);assert.equal(calls,0);
 assert.equal(nodes.some(node=>node.type==='AgentWelcome'||node.props?.className==='agent-attention'||node.props?.className==='pdd-agent-suggestions'),false);assert.equal(nodes.some(node=>node.type==='textarea'),true);assert.doesNotMatch(text(welcome),/合成甲店|最近完整|采集|选品|shop_|collect_|json|confirmation_token/);
});
test('bare collection is sent without selected analysis shop or product context',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(offer);}});
 const nodes=await write(h,'采集');assert.deepEqual(requests,[{workspace:true,message:'采集',history:[],last_observation_ids:[]}]);
 assert.equal(requests[0].shop_id,undefined);
 assert.ok(nodes.some(node=>node.type==='AgentOperationResult'));assert.equal(requests.length,1);
});
test('choices bind opaque option to its dialogue and cannot execute before confirmation',async()=>{
 const requests=[],results=[],h=harness('AgentOperationResult',{fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(preview);}});
 let nodes=h.render({result:offer,onResult:value=>results.push(value)});
 assert.match(text(nodes),/合成甲店|合成乙店/);assert.doesNotMatch(text(nodes),/shop_|operation_choice|dialogue_token|[a-f0-9]{24}/);
 assert.equal(nodes.some(node=>node.type==='button'&&text(node)==='确认采集'),false);
 await nodes.find(node=>node.type==='button'&&text(node).includes('合成乙店')).props.onClick();
 assert.deepEqual(requests,[{url:'/__pdd_agent_query',body:{operation_choice:{token:T,option:'b'.repeat(24)}}}]);
 assert.equal(results[0].confirmation_token,U);nodes=h.render({result:offer});assert.match(text(nodes),/确认采集/);
});
test('confirmation reply uses latest callback token without a model query or current-shop fallback',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{const body=JSON.parse(options.body);requests.push(body);return response(body.operation_context?running:offer);}});
 let nodes=await write(h,'采集');nodes.find(node=>node.type==='AgentOperationResult').props.onResult(preview);
 await write(h,'好的');assert.deepEqual(requests,[{workspace:true,message:'采集',history:[],last_observation_ids:[]},{message:'好的',operation_context:U}]);
 assert.equal(requests.some(row=>row.shop_id),false);assert.equal(requests[1].history,undefined);
});
test('new conversation clears pending confirmation and old choices become inactive',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response(offer);}});
 let nodes=await write(h,'采集');nodes.find(node=>node.type==='AgentOperationResult').props.onResult(preview);
 nodes=h.render(props);nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();
 await write(h,'好的');assert.deepEqual(requests.at(-1),{workspace:true,message:'好的',history:[],last_observation_ids:[]});
 const disabled=harness('AgentOperationResult',{fetch:async()=>{throw Error('Must not post');}});
 nodes=disabled.render({result:preview,actionable:false});const button=nodes.find(node=>node.type==='button'&&text(node)==='确认采集');assert.equal(button.props.disabled,true);await button.props.onClick();
});
test('pick products reaches the workspace assistant to continue a real conversation',async()=>{
 const requests=[],h=harness('AgentSearch',{fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response({assistant:true,status:'completed',answer:'先确认你想看的品类。'});}});
 const nodes=await write(h,'帮我选品');assert.equal(requests.length,1);assert.equal(requests[0].workspace,true);assert.equal(requests[0].message,'帮我选品');assert.equal(requests[0].shop_id,A);
 assert.match(text(nodes),/先确认你想看的品类/);assert.equal(nodes.some(node=>node.type==='AgentWelcome'&&node.props.choosing),false);
});
test('saved attention does not force a workbench menu or query and free-form requests remain available',async()=>{
 const requests=[],storage=store();guidance.rememberAttention(storage,'growth');const h=harness('AgentSearch',{storage,fetch:async(_url,options)=>{requests.push(JSON.parse(options.body));return response({assistant:true,status:'completed',answer:'先确认你想看的范围。',execution_mode:'workspace_agent_v2',next_actions:[]});}}),nodes=h.render(props);
 assert.equal(guidance.readAttention(h.storage),'growth');assert.equal(requests.length,0);assert.equal(nodes.some(node=>node.type==='AgentWelcome'||node.props?.className==='pdd-agent-suggestions'),false);
 await write(h,'这次先看看各店的价格分布');assert.equal(requests.length,1);assert.equal(requests[0].workspace,true);assert.equal(requests[0].message,'这次先看看各店的价格分布');assert.equal(requests[0].operation_confirmation,undefined);assert.equal(guidance.readAttention(h.storage),'growth');
});
test('query follow-ups use current reviewed result and do not mislabel empty data as success',()=>{
 assert.deepEqual(guidance.nextQuestions({status:'running'}),[]);
 assert.equal(guidance.nextQuestions({status:'completed',observation_ids:[]})[0].query,'采集');
 assert.equal(guidance.nextQuestions({status:'completed',observation_ids:[1],tool_calls:[{tool:'trends'}]})[0].query,'热销前5');
});
test('guided schema rejects foreign, repeated, oversized and malformed options',()=>{
 assert.equal(operations.validOperationResult(offer),true);assert.equal(operations.validOperationResult(preview),true);
 for(const value of [{...offer,dialogue_token:'invalid'},{...offer,choices:[offer.choices[0],offer.choices[0]]},{...offer,choices:[]},{...offer,choices:[{...offer.choices[0],type:'shell'}]},{...offer,choices:[{...offer.choices[0],label:{code:'x'}}]},{...offer,targets:[{shop_id:A,shop_name:'合成甲店'}]}])assert.equal(operations.validOperationResult(value),false);
 assert.equal(operations.dialogueReply('好的',preview),true);assert.equal(operations.dialogueReply('好的',running),false);
 assert.equal(operations.dialogueReply('合成乙店',offer),true);assert.equal(operations.dialogueReply('采集其他店铺',preview),false);
});
