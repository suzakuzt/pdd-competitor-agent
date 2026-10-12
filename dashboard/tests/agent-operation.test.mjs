import * as taskModel from '../src/content/dashboard/agent-task-model.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as model from '../src/content/dashboard/agent-operation-model.js';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import * as guidance from '../src/content/dashboard/agent-guidance-model.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler(),A=`shop_${'a'.repeat(24)}`,B=`shop_${'b'.repeat(24)}`,token='c'.repeat(48);
const plan={operation:true,status:'awaiting_confirmation',confirmation_token:token,message:'确认后逐店采集。',targets:[{shop_id:B,shop_name:'合成乙店'}],rows:[]};
const receipt={...plan,status:'running',request_id:token,message:'正在采集合成乙店。',rows:[{shop_id:B,job:{id:`collect_${'d'.repeat(32)}`,status:'running',progress:{cards:12,phase:'正在读取商品'}}}]};
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');

function harness(filename,fetchImpl){
 let cursor=0,refCursor=0;const states=[],refs=[];
 const react={useEffect(){},useMemo:fn=>fn(),useState(initial){const i=cursor++;if(!(i in states))states[i]=initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},useRef(initial){const i=refCursor++;return refs[i]??(refs[i]={current:initial});}};
 const exports={},jsx=(type,props)=>({type,props});
 const modules={'agent-task-model.js':taskModel,'agent-operation-model.js':model,'business-presentation.js':business,'agent-workspace-model.js':workspace,'agent-guidance-model.js':guidance};
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{useDataApp:()=>({queries:{},snapshot:{}})}:modules[path.basename(id)]||{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},Map,Set,Date,JSON,Number,String,Boolean,Object,Array,URL,TextEncoder,AbortController,fetch:fetchImpl,setTimeout,clearTimeout};
 vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(project,`dashboard/src/content/dashboard/${filename}.jsx`),'utf8'),{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(n=>collect(n,nodes));if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {render(props){cursor=0;refCursor=0;const nodes=[];collect(exports[filename](props),nodes);return nodes;}};
}
const response=value=>({ok:true,status:value.status==='running'?202:200,json:async()=>value});

test('ordinary workspace messages send without product records or a selected analysis shop',async()=>{
 const requests=[],h=harness('AgentSearch',async(_url,options)=>{requests.push(JSON.parse(options.body));return response({assistant:true,status:'completed',answer:'你想先处理店铺还是选品？',tool:''});});
 const props={mode:'workspace',view:'warehouse',shopId:'',shopName:''};
 h.render(props).find(node=>node.type==='textarea').props.onChange({target:{value:'帮我安排今天的任务'}});
 await h.render(props).find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
 assert.equal(requests[0].workspace,true);assert.equal(requests[0].shop_id,undefined);
 assert.match(text(h.render(props)),/你想先处理店铺还是选品/);
});

test('long Chinese business conversations fit the bounded HTTP envelope',async()=>{
 const requests=[],h=harness('AgentSearch',async(_url,options)=>{requests.push(JSON.parse(options.body));return response({assistant:true,status:'completed',answer:'继续沟通。',tool:''});});
 const props={mode:'workspace',view:'warehouse',shopId:'',shopName:''};
 for(let index=0;index<7;index++){
  h.render(props).find(node=>node.type==='textarea').props.onChange({target:{value:'需求'.repeat(990)}});
  await h.render(props).find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
 }
 assert.equal(requests.length,7);for(const body of requests)assert.ok(new TextEncoder().encode(JSON.stringify(body)).byteLength<=32768);
 assert.ok(requests.at(-1).history.length>0);assert.ok(requests.at(-1).history.length<6);
});

test('connected follow-up retains exact original task and typed confirmation uses its token',async()=>{
 const requests=[],paused={...receipt,status:'paused',rows:[{shop_id:B,job:{...receipt.rows[0].job,kind:'shop',status:'needs_browser'}}]};
 const h=harness('AgentSearch',async(_url,options)=>{const body=JSON.parse(options.body);requests.push(body);return response(body.message==='已经启用了'?plan:paused);});
 const props={mode:'workspace',view:'warehouse',shopId:'',shopName:''};
 const send=async message=>{h.render(props).find(node=>node.type==='textarea').props.onChange({target:{value:message}});await h.render(props).find(node=>node.type==='form').props.onSubmit({preventDefault(){}});};
 await send('采集合成乙店');await send('已经启用了');await send('好的');
 assert.equal(requests[1].operation_request,token);assert.equal(requests[1].workspace,true);assert.equal(requests[1].shop_id,undefined);
 assert.deepEqual(requests[2],{operation_confirmation:token});
});

test('batch request renders executable schedule panel inside conversation',async()=>{
 const h=harness('AgentSearch',async()=>response({assistant:true,status:'completed',answer:'选择店铺与时间。',tool:'batch'})),props={mode:'workspace',view:'warehouse',shopId:'',shopName:''};
 h.render(props).find(node=>node.type==='textarea').props.onChange({target:{value:'设置每日自动采集'}});
 await h.render(props).find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
 assert.ok(h.render(props).find(node=>node.type==='BatchCollectionControl'));
});

test('batch controls submit exact selected order and explicit daily consent',async()=>{
 const requests=[],catalog=[{shop_id:A,shop_name:'合成甲店',eligible:true,categories:['宠物']},{shop_id:B,shop_name:'合成乙店',eligible:true,categories:['二次元']}];
 const result={plan:{revision:3,targets:[],time:'08:00',enabled:false,next_at:null},catalog,history:[],latest:null,available:true};
 const h=harness('BatchCollectionControl',async(_url,options)=>{if(options.body)requests.push(JSON.parse(options.body));return response(result);});
 const findButton=label=>h.render({}).find(node=>node.type==='button'&&text(node)===label);
 await findButton('刷新计划').props.onClick();assert.equal(requests.length,0);
 let nodes=h.render({});nodes.find(node=>node.type==='label'&&text(node)==='合成乙店二次元').props.children[0].props.onChange();
 nodes=h.render({});nodes.find(node=>node.type==='label'&&text(node)==='合成甲店宠物').props.children[0].props.onChange();
 h.render({}).find(node=>node.type==='input'&&node.props.type==='time').props.onChange({target:{value:'09:30'}});
 h.render({}).find(node=>node.type==='input'&&node.props.type==='checkbox'&&node.props.onChange).props.onChange({target:{checked:true}});
 await findButton('保存并启用每日计划').props.onClick();
 assert.deepEqual(requests,[{action:'save',revision:3,enabled:true,time:'09:30',targets:[{shop_id:B,shop_name:'合成乙店'},{shop_id:A,shop_name:'合成甲店'}]}]);
});

test('operation routing includes explicit collection and leaves normal search to query service',()=>{
 for(const message of ['帮我采集合成乙店','批量补采合成乙店SKU','查询合成乙店采集进度','停止合成乙店采集','更新合成乙店数据'])assert.equal(model.operationIntent(message),true);
 assert.equal(model.operationIntent('销量前5'),false);assert.equal(model.operationIntent('哪些商品在增长'),false);
});
test('operation receipts reject duplicate, foreign and malformed task scope',()=>{
 assert.equal(model.validOperationResult(plan),true);assert.equal(model.validOperationResult(receipt),true);
 for(const value of [{...receipt,rows:[{shop_id:A,job:receipt.rows[0].job}]},{...receipt,request_id:'bad'},{...plan,targets:[...plan.targets,...plan.targets]},{...plan,confirmation_token:'bad'},{...receipt,rows:[{shop_id:B,job:{id:'bad',status:'complete'}}]}])assert.equal(model.validOperationResult(value),false);
});
test('progress labels retain partial and unknown states and exclude structured diagnostic text',()=>{
 assert.equal(model.collectionLabel({status:'partial'}),'部分采集');assert.equal(model.collectionLabel({status:'manual_review'}),'需要复核');assert.equal(model.collectionLabel({status:'unknown_code'}),'状态待核对');
 assert.match(model.collectionProgress(receipt.rows[0]),/已读 12 张/);
 assert.doesNotMatch(model.collectionProgress({job:{message:'{"terms":[],"scope":"reference"}'}}),/scope|terms|\{/);
});

test('saved collection distinguishes failed page update and a later independently published exact shop run',()=>{
 const run='run_'+'e'.repeat(24),row={shop_id:B,job:{...receipt.rows[0].job,kind:'shop',status:'complete',reason:'dashboard_build_failed',dashboard_built:false,saved_run_id:run,images:{total:570,saved:570,missing:0},message:'数据已入库；面板构建失败，请运行 REFRESH_DASHBOARD.cmd。'}};
 const paused={...receipt,status:'paused',rows:[row]};
 assert.equal(model.collectionLabel(row.job),'页面待更新');
 assert.match(model.collectionProgress(row),/主图 570\/570.*商品已保存，页面待更新/);
 assert.doesNotMatch(model.collectionProgress(row),/cmd|REFRESH|相关详情/);
 assert.match(model.operationMessage(paused),/无需重新采集/);
 const runs=[{run_id:run,shop_id:B,status:'complete',end_boundary_observed:true}];
 assert.equal(model.publishedCollection(row,runs),true);
 for(const change of [{shop_id:A},{run_id:'run_'+'f'.repeat(24)},{status:'partial'},{end_boundary_observed:false}])assert.equal(model.publishedCollection(row,[{...runs[0],...change}]),false);
 assert.equal(model.collectionLabel(row.job,true),'本轮完成');
 assert.equal(model.operationMessage(paused,runs),'商品和主图已保存，页面已更新。');
 assert.match(model.operationMessage({...paused,targets:[...paused.targets,{shop_id:A,shop_name:'合成甲店'}]},runs),/其余任务仍暂停/);
 assert.match(model.operationMessage({...paused,targets:[...paused.targets,{shop_id:A,shop_name:'合成甲店'}],rows:[row,{shop_id:A,job:{status:'partial'}}]},runs),/其余任务仍暂停/);
 const h=harness('AgentOperationResult',async()=>response(paused));
 const nodes=h.render({result:paused,publishedRuns:runs});
 assert.match(text(nodes),/本轮完成/);assert.match(text(nodes),/页面已更新/);assert.doesNotMatch(text(nodes),/cmd|run_|shop_|collect_|REFRESH/);
 assert.equal(nodes.some(n=>n.type==='button'&&/确认逐店采集|停止这一组/.test(text(n))),false);
});
test('category review renders named targets with a confirmation action and no internal IDs',async()=>{
 const requests=[],h=harness('AgentOperationResult',async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(receipt);});
 let nodes=h.render({result:plan});assert.match(text(nodes),/合成乙店/);assert.match(text(nodes),/待确认/);assert.doesNotMatch(text(nodes),/shop_|collect_|confirmation_token|\{/);
 await nodes.find(n=>n.type==='button'&&/确认逐店采集/.test(text(n))).props.onClick();
 assert.deepEqual(requests,[{url:'/__pdd_agent_query',body:{operation_confirmation:token}}]);
 nodes=h.render({result:plan});assert.match(text(nodes),/采集中/);assert.equal(nodes.some(n=>n.type==='button'&&text(n)==='停止这一组'),true);
});
test('queue stop uses its bound receipt and refresh never POSTs collection',async()=>{
 const requests=[],h=harness('AgentOperationResult',async(url,options)=>{requests.push({url,...(options.body?{body:JSON.parse(options.body)}:{})});return response({...receipt,status:'cancelling',message:'正在停止，后续店铺不再启动。'});});
 let nodes=h.render({result:receipt});await nodes.find(n=>n.type==='button'&&text(n)==='刷新进度').props.onClick();
 assert.deepEqual(requests[0],{url:`/__pdd_agent_result?id=${token}`});
 nodes=h.render({result:receipt});assert.equal(nodes.find(n=>n.type==='button'&&text(n)==='停止这一组').props.disabled,true);
 const stop=harness('AgentOperationResult',async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response({...receipt,status:'cancelling',message:'正在停止。'});});
 await stop.render({result:receipt}).find(n=>n.type==='button'&&text(n)==='停止这一组').props.onClick();
 assert.deepEqual(requests[1],{url:'/__pdd_agent_query',body:{operation_cancel:token}});
});
test('chat sends execution target independently of current shop and mounts the operation receipt',async()=>{
 const requests=[],h=harness('AgentSearch',async(url,options)=>{requests.push(JSON.parse(options.body));return response(receipt);});
 const props={mode:'workspace',shopId:A,shopName:'合成甲店'};
 let nodes=h.render(props);nodes.find(n=>n.type==='textarea').props.onChange({target:{value:'采集合成乙店'}});nodes=h.render(props);
 await nodes.find(n=>n.type==='form').props.onSubmit({preventDefault(){}});nodes=h.render(props);
 assert.deepEqual(requests,[{workspace:true,message:'采集合成乙店',history:[],last_observation_ids:[]}]);assert.equal(nodes.some(n=>n.type==='AgentOperationResult'),true);assert.equal(nodes.some(n=>n.type==='AgentAnswer'),false);
 assert.equal(nodes.find(n=>n.type==='button'&&n.props.className==='pdd-agent-send').props['aria-busy'],false);
});
test('chat collection works without an analysis shop selected',async()=>{
 const requests=[],h=harness('AgentSearch',async(url,options)=>{requests.push(JSON.parse(options.body));return response(plan);}),props={mode:'workspace',shopId:'',shopName:''};
 let nodes=h.render(props);nodes.find(n=>n.type==='textarea').props.onChange({target:{value:'采集二次元店铺'}});nodes=h.render(props);await nodes.find(n=>n.type==='form').props.onSubmit({preventDefault(){}});
 assert.deepEqual(requests,[{workspace:true,message:'采集二次元店铺',history:[],last_observation_ids:[]}]);assert.equal(h.render(props).some(n=>n.type==='AgentOperationResult'),true);
});
test('failed submission retains input and cannot claim completion',async()=>{
 const h=harness('AgentSearch',async()=>({ok:false,status:503,json:async()=>({message:'本机操作尚未确认。'})})),props={mode:'workspace',shopId:A};
 let nodes=h.render(props);nodes.find(n=>n.type==='textarea').props.onChange({target:{value:'采集合成乙店'}});nodes=h.render(props);await nodes.find(n=>n.type==='form').props.onSubmit({preventDefault(){}});nodes=h.render(props);
 assert.equal(nodes.find(n=>n.type==='textarea').props.value,'采集合成乙店');assert.equal(nodes.some(n=>n.type==='AgentOperationResult'),false);assert.match(text(nodes),/尚未确认/);
});
test('decorated display name is sent intact and operation clarification is readable',async()=>{
 const requests=[],reply={operation:true,status:'clarify',message:'请核对店铺分类后重新输入。',targets:[],rows:[]};
 const h=harness('AgentSearch',async(url,options)=>{requests.push(JSON.parse(options.body));return response(reply);}),props={mode:'workspace',shopId:A};
 let nodes=h.render(props);nodes.find(n=>n.type==='textarea').props.onChange({target:{value:'采集合成乙店·二次元'}});nodes=h.render(props);await nodes.find(n=>n.type==='form').props.onSubmit({preventDefault(){}});nodes=h.render(props);
 assert.deepEqual(requests,[{workspace:true,message:'采集合成乙店·二次元',history:[],last_observation_ids:[]}]);assert.equal(nodes.some(n=>n.type==='AgentOperationResult'),true);assert.doesNotMatch(text(nodes),/未确认接收查询/);
});
test('unexpected successful-status reply preserves actual instruction and gives operation-specific feedback',async()=>{
 const h=harness('AgentSearch',async()=>response({status:'clarify',message:'请刷新页面后重新输入采集店名。'})),props={mode:'workspace',shopId:A};
 let nodes=h.render(props);nodes.find(n=>n.type==='textarea').props.onChange({target:{value:'采集合成乙店·二次元'}});nodes=h.render(props);await nodes.find(n=>n.type==='form').props.onSubmit({preventDefault(){}});nodes=h.render(props);
 assert.match(text(nodes),/请刷新页面后重新输入采集店名/);assert.doesNotMatch(text(nodes),/未确认接收查询/);assert.equal(nodes.find(n=>n.type==='textarea').props.value,'采集合成乙店·二次元');
});
