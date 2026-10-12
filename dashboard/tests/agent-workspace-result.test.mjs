import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as operations from '../src/content/dashboard/agent-operation-model.js';
import * as tasks from '../src/content/dashboard/agent-task-model.js';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as guidance from '../src/content/dashboard/agent-guidance-model.js';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';

const root=path.resolve(import.meta.dirname,'../..'),content=path.join(root,'dashboard/src/content/dashboard');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(root,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler(),T='a'.repeat(48),U='b'.repeat(48),C='c'.repeat(48);
const report=(kind='directory',count=8)=>({kind,title:kind==='changes'?'待保存的分类调整':'店铺分类核查',summary:'依据最近完整记录，样本不代表全店。',columns:[{key:'shop',label:'店铺'},{key:'before',label:'当前分类'},{key:'after',label:'建议分类'},{key:'evidence',label:'依据'}],rows:Array.from({length:count},(_,index)=>({key:`row-${index}`,cells:{shop:`合成店${index+1}`,before:'宠物',after:'二次元',evidence:'最近完整记录包含角色徽章和亚克力立牌。'}}))});
const proposal=()=>({operation:true,status:'awaiting_confirmation',confirmation_token:T,confirmation_label:'确认保存',message:'先核对这2项分类变更，再确认保存。',targets:[],rows:[],conversation_id:C,workspace_result:report('changes',2)});
const reply=value=>({ok:true,status:value.status==='running'?202:200,json:async()=>value});
const native=value=>JSON.parse(JSON.stringify(value));
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');

function harness(name='AgentWorkspaceResult',fetchImpl=async()=>reply({assistant:true,status:'completed',answer:'已保存并核对。',workspace_result:report('category_review',2)}),clock=null){
 let stateCursor=0,refCursor=0,effectCursor=0,timerId=0;const states=[],refs=[],effects=[],pending=[],timers=new Map();
 const react={useMemo:fn=>fn(),useState(initial){const i=stateCursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},useRef(initial){const i=refCursor++;return refs[i]??(refs[i]={current:initial});},useEffect(fn,deps){const i=effectCursor++,before=effects[i];if(before&&deps?.length===before.deps?.length&&deps.every((item,j)=>Object.is(item,before.deps[j])))return;pending.push(()=>{before?.cleanup?.();effects[i]={deps,cleanup:fn()};});}};
 const modules={'agent-operation-model.js':operations,'agent-task-model.js':tasks,'business-presentation.js':business,'agent-guidance-model.js':guidance,'agent-workspace-model.js':workspace};
 const jsx=(type,props)=>({type,props}),exports={};
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{useDataApp:()=>({queries:{},snapshot:{}})}:modules[path.basename(id)]||{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},Map,Set,Date:clock?class extends Date {static now(){return clock.now;}}:Date,JSON,Number,String,Boolean,Object,Array,URL,TextEncoder,AbortController,window:{localStorage:{getItem:()=>null,setItem(){}}},fetch:(url,options)=>url==='/__pdd_agent_status'?reply({status:'ready'}):fetchImpl(url,options),setTimeout(fn,delay){const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id)};
 if(name!=='AgentWorkspaceResult'){
  const resultExports={};vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,'AgentWorkspaceResult.jsx'),'utf8'),{commonjs:true}),{...context,exports:resultExports,module:{exports:resultExports}});
  modules['AgentWorkspaceResult.jsx']={...resultExports,AgentWorkspaceResult:'AgentWorkspaceResult'};
 }
 vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,name+'.jsx'),'utf8'),{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node)){node.forEach(item=>collect(item,nodes));return;}if(!node||typeof node!=='object')return;if(node.type?.name==='WorkspaceCell')return collect(node.type(node.props),nodes);nodes.push(node);collect(node.props?.children,nodes);};
 return {exports,render(props={value:report()}){stateCursor=0;refCursor=0;effectCursor=0;const nodes=[];collect(exports[name](props),nodes);while(pending.length)pending.shift()();return nodes;},async fire(delay){const item=[...timers].find(([,timer])=>timer.delay===delay);assert.ok(item);timers.delete(item[0]);await item[1].fn();},unmount(){for(const effect of effects)effect?.cleanup?.();}};
}
const props={mode:'workspace',view:'warehouse',shopId:'',shopName:''};
async function send(h,message,input=props){let nodes=h.render(input);nodes.find(node=>node.type==='textarea').props.onChange({target:{value:message}});nodes=h.render(input);await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});return h.render(input);}

test('all supported work-result kinds accept only bounded declared scalar columns',()=>{
 const parse=harness().exports.workspaceResult;
 for(const kind of ['directory','category_review','schedule','watchlist','capabilities','changes','profit','daily','trials','market'])assert.equal(parse(report(kind)).kind,kind);
 const zero=report('schedule',0);assert.deepEqual(native(parse(zero).rows),[]);
 for(const value of [null,{},report('unknown'),{...report(),columns:[]},{...report(),columns:Array.from({length:9},(_,index)=>({key:`k${index}`,label:'列'}))},report('directory',201),{...report(),columns:[{key:'constructor',label:'列'}]},{...report(),columns:[{key:'shop',label:'店'},{key:'shop',label:'店'}]},{...report(),rows:[{key:'a',cells:{shop:{text:'嵌套数据'}}}]},{...report(),rows:[{key:'a',cells:{shop:Infinity}}]},{...report(),rows:[{key:'a',cells:{shop:'字'.repeat(601)}}]}])assert.equal(parse(value),null);
 const value=report('watchlist',1);value.columns=[{key:'count',label:'数量'}];value.rows[0].cells={count:0,secret:{token:'do-not-render'}};assert.deepEqual(native(parse(value).rows[0].cells),{count:0});
});

test('report starts with six rows, expands without reordering, and resets for a replaced result',()=>{
 const h=harness(),value=report();let nodes=h.render({value});assert.equal(nodes.filter(node=>node.type==='tr').length,7);assert.match(text(nodes),/合成店6/);assert.doesNotMatch(text(nodes),/合成店7/);
 nodes.find(node=>node.type==='button').props.onClick();nodes=h.render({value});assert.equal(nodes.filter(node=>node.type==='tr').length,9);assert.match(text(nodes),/合成店8/);
 nodes=h.render({value:{...value}});assert.equal(nodes.filter(node=>node.type==='tr').length,7);assert.match(text(nodes.find(node=>node.type==='button')),/查看全部 8 项/);
});

test('code, JSON, HTML and undeclared fields never become displayed work-result content',()=>{
 const value=report('category_review',1);value.rows[0].cells.evidence='```json\n{"token":"secret"}\n```';value.rows[0].cells.shop='<script>alert(1)</script>';value.rows[0].cells.extra='do-not-render';
 const nodes=harness().render({value});assert.doesNotMatch(text(nodes),/secret|token|script|alert|do-not-render|\{|```/);assert.match(text(nodes),/—/);
 const bad=harness().render({value:{...value,rows:[{key:'a',cells:{shop:{hidden:'code'}}}]}});assert.match(text(bad),/暂时无法展示/);assert.equal(bad.some(node=>node.type==='table'),false);
});

test('classification evidence has at most three preview lines with full evidence available on demand',()=>{
 const value=report('category_review',1);value.rows[0].cells.evidence='样本1：角色徽章\n样本2：亚克力立牌\n样本3：人物挂件\n样本4：透明卡片';
 const nodes=harness().render({value}),details=nodes.find(node=>node.type==='details');assert.ok(details);assert.notEqual(details.props.open,true);
 assert.match(text(details.props.children[0]),/样本1.*样本2.*样本3/);assert.doesNotMatch(text(details.props.children[0]),/样本4/);assert.match(text(details.props.children[1]),/样本4/);
});

test('read-only work results stay in chat with no collection choices or old product canvas',async()=>{
 const h=harness('AgentSearch',async()=>reply({assistant:true,status:'completed',answer:'找到了这8家店。',conversation_id:C,tool:'batch',workspace_result:report()}));
 const nodes=await send(h,'先看看有哪些店');assert.equal(nodes.filter(node=>node.type==='AgentWorkspaceResult').length,1);assert.equal(nodes.some(node=>node.type==='BatchCollectionControl'||node.type==='AgentShopChoices'),false);
 assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'hidden');assert.doesNotMatch(text(nodes),/采集所选|确认采集/);h.unmount();
});

test('a concrete change proposal renders before its existing confirmation and posts the exact token once',async()=>{
 const requests=[],onResult=[],value=proposal(),h=harness('AgentOperationResult',async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return reply({assistant:true,status:'completed',answer:'已保存并核对。',workspace_result:report('category_review',2)});});
 let nodes=h.render({result:value,onResult:data=>onResult.push(data)});assert.equal(nodes.find(node=>node.type==='AgentWorkspaceResult').props.value,value.workspace_result);assert.equal(nodes.some(node=>node.type==='input'),false);
 const confirm=nodes.find(node=>node.type==='button'&&text(node)==='确认保存');assert.ok(confirm);assert.equal(confirm.props.disabled,false);assert.equal(requests.length,0);
 const first=confirm.props.onClick(),second=confirm.props.onClick();await Promise.all([first,second]);assert.deepEqual(requests,[{url:'/__pdd_agent_query',body:{operation_confirmation:T,conversation_id:C}}]);assert.equal(onResult.length,1);h.unmount();
});

test('cancel works for a workspace proposal without collection dialogue metadata',async()=>{
 const requests=[],h=harness('AgentOperationResult',async(_url,options)=>{requests.push(JSON.parse(options.body));return reply({assistant:true,status:'completed',answer:'已取消修改。'});});
 const nodes=h.render({result:proposal()});await nodes.find(node=>node.type==='button'&&text(node)==='取消修改').props.onClick();assert.deepEqual(requests,[{operation_cancel:T,conversation_id:C}]);h.unmount();
});

test('unreadable or empty change proposals cannot be confirmed even through a disabled old handler',async()=>{
 for(const value of [{...report('changes',1),rows:[{key:'bad',cells:{shop:{json:true}}}]},report('changes',0),report('directory',2)]){
  const requests=[],h=harness('AgentOperationResult',async()=>{requests.push(true);return reply({assistant:true,status:'completed',answer:'不会执行'});}),nodes=h.render({result:{...proposal(),workspace_result:value}}),button=nodes.find(node=>node.type==='button'&&text(node)==='确认保存');assert.equal(button.props.disabled,true);await button.props.onClick();assert.equal(requests.length,0);h.unmount();
 }
});

test('superseded proposal buttons cannot execute after a new turn marks them inactive',async()=>{
 const requests=[],value=proposal(),h=harness('AgentOperationResult',async(_url,options)=>{requests.push(JSON.parse(options.body));return reply({assistant:true,status:'completed',answer:'不会执行'});});
 const nodes=h.render({result:value,actionable:true}),button=nodes.find(node=>node.type==='button'&&text(node)==='确认保存');h.render({result:value,actionable:false});await button.props.onClick();assert.equal(requests.length,0);h.unmount();
});

test('chat edits request a new proposal and typed confirmation binds only its latest token',async()=>{
 const requests=[],h=harness('AgentSearch',async(_url,options)=>{const body=JSON.parse(options.body);requests.push(body);if(body.operation_confirmation)return reply({assistant:true,status:'completed',answer:'这一项已保存。',workspace_result:report('category_review',1)});return reply(requests.length===1?proposal():{...proposal(),confirmation_token:U,workspace_result:report('changes',1)});});
 await send(h,'帮我调整这些分类');await send(h,'先只改合成店1');assert.equal(requests[1].message,'先只改合成店1');assert.equal(requests[1].operation_confirmation,undefined);
 const nodes=await send(h,'好的');assert.deepEqual(requests[2],{operation_confirmation:U,conversation_id:C});assert.equal(nodes.filter(node=>node.type==='AgentWorkspaceResult').length,1);assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'hidden');h.unmount();
});

test('new conversation discards workspace proposal confirmation state',async()=>{
 const requests=[],h=harness('AgentSearch',async(_url,options)=>{requests.push(JSON.parse(options.body));return reply(proposal());});let nodes=await send(h,'先给我分类修改建议');
 nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();nodes=h.render(props);assert.equal(nodes.some(node=>node.type==='AgentWorkspaceResult'),false);await send(h,'好的');assert.equal(requests[1].operation_confirmation,undefined);assert.equal(requests[1].conversation_id,undefined);h.unmount();
});

test('typed confirmation also waits for a complete readable workspace proposal',async()=>{
 const requests=[],h=harness('AgentSearch',async(_url,options)=>{requests.push(JSON.parse(options.body));return reply({...proposal(),workspace_result:report('changes',0)});});
 await send(h,'调整分类');const nodes=await send(h,'好的');assert.equal(requests.length,1);assert.match(text(nodes),/修改清单未完整显示/);h.unmount();
});

test('generic task steps remain folded while the concrete result is visible',async()=>{
 const h=harness('AgentSearch',async()=>reply({assistant:true,status:'completed',answer:'已核查分类。',workspace_result:report('category_review',2),task_brief:{goal:'核查分类',owner:'店铺助手',status:'completed',steps:[{label:'读取目录',status:'completed'},{label:'核对抽样商品',status:'completed'}]}}));
 const nodes=await send(h,'帮我核查分类'),details=nodes.find(node=>node.type==='details'&&node.props.className==='pdd-agent-tools agent-work-result-process');assert.ok(details);assert.notEqual(details.props.open,true);assert.equal(nodes.filter(node=>node.type==='AgentWorkspaceResult').length,1);h.unmount();
});

test('workspace wait covers the 150-second planner plus local reads and stops after four minutes without resubmission',async()=>{
 const clock={now:0},requests=[],h=harness('AgentSearch',async(url,options)=>{requests.push({url,body:options?.body});return reply({status:'running',request_id:T,message:'正在核对分类依据…'});},clock);
 let nodes=await send(h,'核查所有店铺的分类');assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'running');
 clock.now=190000;await h.fire(1200);nodes=h.render(props);assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'running');assert.match(text(nodes),/正在核对分类依据/);
 const previous=requests.length;clock.now=241000;await h.fire(1200);nodes=h.render(props);assert.equal(nodes.find(node=>node.type?.name==='AgentResultCanvas').props.value.status,'failed');assert.equal(requests.length,previous);assert.equal(requests.filter(row=>row.url==='/__pdd_agent_query').length,1);assert.equal(nodes.find(node=>node.type==='textarea').props.value,'核查所有店铺的分类');h.unmount();
});
