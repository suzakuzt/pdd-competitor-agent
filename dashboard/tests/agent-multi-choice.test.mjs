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
const compiler=await loadPrebuiltCompiler(),T='a'.repeat(48),U='b'.repeat(48),C='c'.repeat(48),ids=['1'.repeat(24),'2'.repeat(24),'3'.repeat(24)];
const offer={operation:true,status:'awaiting_choice',allow_multiple:true,dialogue_token:T,conversation_id:C,message:'宠物分类有3家可选店铺，请选出这次要准备采集的店铺。',targets:[],rows:[],choices:ids.map((id,index)=>({id,type:'shop',label:`合成宠物店${index+1}`,note:index?'暂无完整采集记录':'最近完整：10月10日 · 19张商品 · 缺今天数据'}))};
const preview={operation:true,status:'awaiting_confirmation',dialogue_token:U,confirmation_token:U,conversation_id:C,message:'已选择2家店铺，确认后才会开始采集。',targets:[{shop_id:'shop_'+ids[0],shop_name:'合成宠物店1'},{shop_id:'shop_'+ids[2],shop_name:'合成宠物店3'}],rows:[],confirmation_label:'确认采集'};
const response=data=>({ok:true,status:200,json:async()=>data});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
const native=value=>JSON.parse(JSON.stringify(value));

function harness(name='AgentOperationResult',fetchImpl=async()=>response(preview)){
 let stateCursor=0,refCursor=0,effectCursor=0,timerId=0;const states=[],refs=[],effects=[],pending=[],timers=new Map();
 const react={useMemo:fn=>fn(),useState(initial){const i=stateCursor++;if(!(i in states))states[i]=typeof initial==='function'?initial():initial;return [states[i],value=>states[i]=typeof value==='function'?value(states[i]):value];},useRef(initial){const i=refCursor++;return refs[i]??(refs[i]={current:initial});},useEffect(fn,deps){const i=effectCursor++,before=effects[i];if(before&&deps?.length===before.deps?.length&&deps.every((item,j)=>Object.is(item,before.deps[j])))return;pending.push(()=>{before?.cleanup?.();effects[i]={deps,cleanup:fn()};});}};
 const modules={'agent-operation-model.js':operations,'agent-task-model.js':tasks,'business-presentation.js':business,'agent-guidance-model.js':guidance,'agent-workspace-model.js':workspace};
 const jsx=(type,props)=>({type,props}),exports={};
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{useDataApp:()=>({queries:{},snapshot:{}})}:modules[path.basename(id)]||{[path.basename(id,'.jsx')]:path.basename(id,'.jsx')},Map,Set,Date,JSON,Number,String,Boolean,Object,Array,URL,TextEncoder,AbortController,window:{localStorage:{getItem:()=>null,setItem(){}}},fetch:(url,options)=>url==='/__pdd_agent_status'?response({status:'ready'}):fetchImpl(url,options),setTimeout(fn,delay){const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id)};
 vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,name+'.jsx'),'utf8'),{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node)){node.forEach(item=>collect(item,nodes));return;}if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {render(props={result:offer}){stateCursor=0;refCursor=0;effectCursor=0;const nodes=[];collect(exports[name](props),nodes);while(pending.length)pending.shift()();return nodes;},unmount(){for(const effect of effects)effect?.cleanup?.();}};
}
const checks=nodes=>nodes.filter(node=>node.type==='input'&&node.props.type==='checkbox');
const prepare=nodes=>nodes.find(node=>node.type==='button'&&text(node).startsWith('准备采集所选'));

test('multiple-choice receipt accepts true shop-only choices and preserves the legacy absent field',()=>{
 assert.equal(operations.validOperationResult(offer),true);
 const legacy={...offer};delete legacy.allow_multiple;legacy.choices=[{...legacy.choices[0],type:'category'}];assert.equal(operations.validOperationResult(legacy),true);
 for(const value of [false,null,1,'true',{},[]])assert.equal(operations.validOperationResult({...offer,allow_multiple:value}),false);
 for(const value of [{...offer,choices:[{...offer.choices[0],type:'category'}]},{...offer,choices:[{...offer.choices[0],type:'unknown'}]},{...preview,allow_multiple:true},{...offer,choices:[offer.choices[0],offer.choices[0]]},{...offer,choices:[{...offer.choices[0],id:'unknown'}]},{...offer,choices:[{...offer.choices[0],note:{raw:'code'}}]}])assert.equal(operations.validOperationResult(value),false);
});

test('selection payload contains only valid selected opaque IDs in catalogue order',()=>{
 assert.deepEqual(native(operations.multiShopChoice(offer,[ids[2],ids[0]])),{operation_choice:{token:T,options:[ids[0],ids[2]]}});
 for(const selection of [[],[ids[0],ids[0]],['unknown'],null,'all'])assert.equal(operations.multiShopChoice(offer,selection),null);
 assert.equal(operations.multiShopChoice({...offer,allow_multiple:undefined},[ids[0]]),null);
});

test('multi-choice starts unchecked and cannot submit zero choices even through an old DOM callback',async()=>{
 let calls=0;const h=harness('AgentOperationResult',async()=>{calls++;return response(preview);}),nodes=h.render();
 assert.equal(checks(nodes).length,3);assert.equal(checks(nodes).every(node=>node.props.checked===false),true);
 assert.equal(prepare(nodes).props.disabled,true);await prepare(nodes).props.onClick();assert.equal(calls,0);
 assert.match(text(nodes),/宠物分类有3家/);assert.match(text(nodes),/最近完整：10月10日.*19张商品.*缺今天数据/);assert.match(text(nodes),/暂无完整采集记录/);assert.doesNotMatch(text(nodes),/已采集3家|shop_|dialogue_token|allow_multiple|\{/);h.unmount();
});

test('checking shops only prepares the exact selected set and waits for the existing confirmation',async()=>{
 const requests=[],h=harness('AgentOperationResult',async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return response(preview);});
 let nodes=h.render();checks(nodes)[2].props.onChange({target:{checked:true}});nodes=h.render();checks(nodes)[0].props.onChange({target:{checked:true}});nodes=h.render();
 assert.equal(requests.length,0);assert.equal(text(prepare(nodes)),'准备采集所选（2家）');assert.equal(prepare(nodes).props.disabled,false);
 await prepare(nodes).props.onClick();assert.deepEqual(requests,[{url:'/__pdd_agent_query',body:{operation_choice:{token:T,options:[ids[0],ids[2]]},conversation_id:C}}]);
 nodes=h.render();assert.equal(checks(nodes).length,0);assert.ok(nodes.some(node=>node.type==='button'&&text(node)==='确认采集'));assert.equal(requests.length,1);h.unmount();
});

test('filtering preserves explicitly selected hidden shops and supports deselection',()=>{
 const h=harness();let nodes=h.render();checks(nodes)[0].props.onChange({target:{checked:true}});nodes=h.render();
 nodes.find(node=>node.props?.type==='search').props.onChange({target:{value:'宠物店2'}});nodes=h.render();assert.equal(checks(nodes).length,1);assert.equal(checks(nodes)[0].props.checked,false);assert.equal(text(prepare(nodes)),'准备采集所选（1家）');
 checks(nodes)[0].props.onChange({target:{checked:true}});nodes=h.render();assert.equal(text(prepare(nodes)),'准备采集所选（2家）');checks(nodes)[0].props.onChange({target:{checked:false}});nodes=h.render();assert.equal(text(prepare(nodes)),'准备采集所选（1家）');
 nodes.find(node=>node.props?.type==='search').props.onChange({target:{value:'不存在的店'}});nodes=h.render();assert.equal(checks(nodes).length,0);assert.match(text(nodes),/没有匹配的店铺/);assert.equal(text(prepare(nodes)),'准备采集所选（1家）');h.unmount();
});

test('the fifty-shop confirmation bound is enforced before sending a larger category',()=>{
 const choices=Array.from({length:51},(_,index)=>({id:(index+1).toString(16).padStart(24,'0'),type:'shop',label:`合成店${index+1}`,note:'待查看'})),result={...offer,choices},h=harness();
 let nodes=h.render({result});for(let index=0;index<50;index++){checks(nodes)[index].props.onChange({target:{checked:true}});nodes=h.render({result});}
 assert.equal(text(prepare(nodes)),'准备采集所选（50家）');assert.equal(checks(nodes)[50].props.disabled,true);checks(nodes)[50].props.onChange({target:{checked:true}});nodes=h.render({result});assert.equal(text(prepare(nodes)),'准备采集所选（50家）');assert.match(text(nodes),/每次最多选择 50 家店铺/);
 assert.equal(operations.multiShopChoice(result,choices.map(choice=>choice.id)),null);h.unmount();
});

test('old callbacks cannot submit after the dialogue becomes inactive or the component unmounts',async()=>{
 const requests=[],h=harness('AgentOperationResult',async(_url,options)=>{requests.push(JSON.parse(options.body));return response(preview);});
 let nodes=h.render();checks(nodes)[0].props.onChange({target:{checked:true}});nodes=h.render();const oldButton=prepare(nodes),oldCheckbox=checks(nodes)[1];
 nodes=h.render({result:offer,actionable:false});assert.equal(prepare(nodes).props.disabled,true);await oldButton.props.onClick();oldCheckbox.props.onChange({target:{checked:true}});assert.equal(requests.length,0);assert.equal(text(prepare(h.render({result:offer,actionable:false}))),'准备采集所选（1家）');
 h.unmount();await oldButton.props.onClick();assert.equal(requests.length,0);
});

test('fast double clicks are serialized and a new dialogue token resets selection',async()=>{
 const requests=[];let resolve;
 const h=harness('AgentOperationResult',async(_url,options)=>{requests.push(JSON.parse(options.body));return new Promise(done=>{resolve=done;});});
 let nodes=h.render();checks(nodes)[0].props.onChange({target:{checked:true}});nodes=h.render();const old=prepare(nodes),pending=old.props.onClick();await old.props.onClick();assert.equal(requests.length,1);
 resolve(response({...offer,dialogue_token:U}));await pending;nodes=h.render();assert.equal(checks(nodes).every(node=>node.props.checked===false),true);assert.equal(text(prepare(nodes)),'准备采集所选（0家）');await old.props.onClick();assert.equal(requests.length,1);h.unmount();
});

test('legacy single-choice remains a one-option request and never introduces automatic multi-selection',async()=>{
 const legacy={...offer};delete legacy.allow_multiple;const requests=[],h=harness('AgentOperationResult',async(_url,options)=>{requests.push(JSON.parse(options.body));return response(preview);});
 const nodes=h.render({result:legacy});assert.equal(checks(nodes).length,0);assert.equal(prepare(nodes),undefined);await nodes.find(node=>node.type==='button'&&text(node).includes('合成宠物店2')).props.onClick();assert.deepEqual(requests,[{operation_choice:{token:T,option:ids[1]},conversation_id:C}]);h.unmount();
});

test('new workbench conversation discards the old multiple-choice token and selection callback',async()=>{
 const requests=[],h=harness('AgentSearch',async(_url,options)=>{requests.push(JSON.parse(options.body));return response(offer);}),props={mode:'workspace',shopId:'',shopName:''};
 const send=async message=>{let nodes=h.render(props);nodes.find(node=>node.type==='textarea').props.onChange({target:{value:message}});nodes=h.render(props);await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});return h.render(props);};
 let nodes=await send('采集宠物分类的店铺');const original=nodes.find(node=>node.type==='AgentOperationResult').props.onResult;
 nodes.find(node=>node.type==='button'&&text(node)==='新对话').props.onClick();original(preview);await send('好的');
 assert.equal(requests.length,2);assert.equal(requests[1].operation_context,undefined);assert.equal(requests[1].operation_confirmation,undefined);assert.equal(requests[1].conversation_id,undefined);assert.deepEqual(requests[1].history,[]);h.unmount();
});

test('multiple-choice layout compiles with the canonical scoped CSS parser',()=>{compiler.parseCss(fs.readFileSync(path.join(content,'agent-operation-result.css'),'utf8'));});
