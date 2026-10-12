import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const {humanMessage,targetRoute,bannerCopy,createClient}=createRequire(import.meta.url)('./inject.js');
const T='12345678-1234-4123-8123-123456789abc',C='c'.repeat(48),R='d'.repeat(48);
const settle=async()=>{for(let index=0;index<20;index++)await Promise.resolve();};
const response=(data,{ok=true,cloneJson}={})=>({ok,json:async()=>data,clone:()=>({json:cloneJson||(async()=>data)})});

function environment(fetchImpl=async url=>response(url==='/__codex_cooperate/status'?{online:true,message:'当前会话临时接手已就绪。'}:{status:'ok'}),{savedTab=T,storageFails=false,withHeading=true}={}){
 const requests=[],listeners=[],timers=new Map(),banners=[],storageCalls=[],styles=new Map();let timerId=0,uuidSequence=0;
 const element=tag=>{const attrs=new Map();return {tagName:tag,textContent:'',isConnected:true,style:{},setAttribute:(key,value)=>attrs.set(key,value),getAttribute:key=>attrs.get(key),set innerHTML(_){throw new Error('Unsafe innerHTML');}};};
 const label=element('strong');label.textContent='选品搭档';
 const heading={querySelector:selector=>selector==='strong'?label:null,insertAdjacentElement(position,banner){assert.equal(position,'afterend');banners.push(banner);}};
 const doc={visibilityState:'visible',head:{appendChild:node=>styles.set(node.id,node)},documentElement:{},querySelectorAll:selector=>selector==='.agent-chat-workspace .agent-chat-heading'&&withHeading?[heading]:[],getElementById:id=>styles.get(id),createElement:element,addEventListener:(type,fn,capture)=>listeners.push({type,fn,capture}),removeEventListener:(type,fn)=>{const index=listeners.findIndex(listener=>listener.type===type&&listener.fn===fn);if(index>=0)listeners.splice(index,1);}};
 const win={document:doc,location:{origin:'http://127.0.0.1:8889'},Headers,Request,AbortController,crypto:{randomUUID(){uuidSequence++;return uuidSequence===1?'10000000-0000-4000-8000-000000000001':`10000000-0000-4000-8000-${String(uuidSequence).padStart(12,'0')}`;}},sessionStorage:{getItem(key){storageCalls.push(key);if(storageFails)throw new Error('restricted');assert.equal(key,'codex.cooperate.tab.v1');return savedTab;},setItem(key,value){storageCalls.push(key);if(storageFails)throw new Error('restricted');assert.equal(key,'codex.cooperate.tab.v1');assert.match(value,/^[a-f0-9-]{36}$/);}},get localStorage(){throw new Error('No private storage access');},fetch:async(input,options)=>{const url=typeof input==='string'?input:input.url;requests.push({input,url,options});return fetchImpl(url,options);},setTimeout(fn,delay){const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id),MutationObserver:class{observe(){}disconnect(){}}};
 const emitReset=(text='新对话',{trusted=true,inside=true}={})=>{const button={textContent:text,closest:selector=>selector==='.pdd-agent-search'&&inside?{}:null};listeners.find(listener=>listener.type==='click').fn({isTrusted:trusted,target:{closest:selector=>selector==='button'?button:null}});};
 return {win,doc,requests,timers,banners,label,storageCalls,emitReset};
}

test('only exact same-origin Agent routes are decorated',()=>{
 const origin='http://127.0.0.1:8889';assert.equal(targetRoute('/__pdd_agent_query',{method:'POST'},origin).method,'POST');assert.equal(targetRoute(new Request(origin+'/__pdd_agent_result?id='+R),undefined,origin).path,'/__pdd_agent_result');
 for(const url of ['http://127.0.0.1:8878/__pdd_agent_query','https://example.test/__pdd_agent_query','/__pdd_collection_start','/__pdd_agent_query_extra','/__pdd_agent_market_report','/__pdd_agent_daily'])assert.equal(targetRoute(url,{},origin),null);
});
test('client reuses only its own session tab identifier and preserves original requests and responses',async()=>{
 const data={status:'running',conversation_id:C,request_id:R},reply=response(data);const env=environment(async url=>url==='/__codex_cooperate/status'?response({online:true,message:'当前 Codex 已接手。'}):reply),client=createClient(env.win);client.start();await settle();
 const body=JSON.stringify({workspace:true,message:'先看二次元店铺',operation_context:'a'.repeat(48)}),options={method:'POST',body,headers:{'Content-Type':'application/json'}};
 const result=await env.win.fetch('/__pdd_agent_query',options);await settle();const request=env.requests.find(request=>request.url==='/__pdd_agent_query');assert.equal(result,reply);assert.equal(request.options.body,body);assert.equal(request.options.headers.get('X-Codex-Cooperate-Tab'),T);assert.match(request.options.headers.get('X-Codex-Cooperate-Request'),/^[a-f0-9-]{36}$/);assert.equal(options.headers['X-Codex-Cooperate-Tab'],undefined);assert.equal(client.getState().conversationId,C);assert.equal(client.getState().requestId,R);assert.ok(env.storageCalls.every(key=>key==='codex.cooperate.tab.v1'));client.stop();
});
test('an explicit retry of identical options keeps the key; a distinct message gets a new key; no automatic retry occurs',async()=>{
 const env=environment(),client=createClient(env.win);client.start();await settle();const options={method:'POST',body:'{"workspace":true,"message":"问题一"}'};
 await env.win.fetch('/__pdd_agent_query',options);await env.win.fetch('/__pdd_agent_query',options);options.body='{"workspace":true,"message":"问题二"}';await env.win.fetch('/__pdd_agent_query',options);
 const requests=env.requests.filter(request=>request.url==='/__pdd_agent_query');assert.equal(requests.length,3);assert.equal(requests[0].options.headers.get('X-Codex-Cooperate-Request'),requests[1].options.headers.get('X-Codex-Cooperate-Request'));assert.notEqual(requests[1].options.headers.get('X-Codex-Cooperate-Request'),requests[2].options.headers.get('X-Codex-Cooperate-Request'));client.stop();
});
test('unrelated collection, report and external HTTP requests pass through untouched',async()=>{
 const env=environment(),client=createClient(env.win);client.start();await settle();for(const url of ['/__pdd_collection_status?shop_id=test','/__pdd_agent_market_report','https://example.test/anything']){const options={headers:{Accept:'application/json'}};await env.win.fetch(url,options);assert.equal(env.requests.at(-1).options,options);}assert.equal(env.requests.filter(request=>request.url==='/__pdd_agent_query').length,0);client.stop();
});
test('transparent banner and heading use text only and distinguish temporary offline versus waiting',async()=>{
 const env=environment(async url=>response(url==='/__codex_cooperate/status'?{online:false,message:'当前 Codex 暂未接手，请稍后发送。'}:{status:'running',conversation_id:C,request_id:R,message:'正在核对这次问题。'})),client=createClient(env.win);client.start();await settle();assert.equal(env.label.textContent,'当前 Codex · 协作联调');assert.match(env.banners[0].textContent,/接手暂离线.*当前 Codex 暂未接手/);assert.equal(env.banners[0].getAttribute('role'),'status');
 assert.match(bannerCopy({online:true,phase:'waiting',progressMessage:'正在核对这次问题。'}),/接手等待/);assert.doesNotMatch(humanMessage('```json\n{"token":"secret"}\n```','资料待核对'),/token|secret/);client.stop();
});
test('public metadata observation never accesses answer, credentials or raw control fields',async()=>{
 const data={status:'completed',conversation_id:C,request_id:R};for(const key of ['answer','api_key','cookies','operation_confirmation'])Object.defineProperty(data,key,{get(){throw new Error('Private field accessed');}});
 const env=environment(async url=>response(url==='/__codex_cooperate/status'?{online:true,message:'当前 Codex 已接手。'}:data)),client=createClient(env.win);client.start();await env.win.fetch('/__pdd_agent_result?id='+R);await settle();assert.equal(client.getState().conversationId,C);assert.equal(client.getState().phase,'completed');assert.equal('answer' in client.getState(),false);client.stop();
});
test('trusted native new-conversation click sends reset before React and rejects late old metadata',async()=>{
 let resolveOld;const env=environment(async url=>url==='/__pdd_agent_query'?response({}, {cloneJson:()=>new Promise(resolve=>resolveOld=resolve)}):response(url==='/__codex_cooperate/status'?{online:true,message:'当前 Codex 已接手。'}:{status:'ok'})),client=createClient(env.win);client.start();await env.win.fetch('/__pdd_agent_query',{method:'POST',body:'{}'});env.emitReset();const reset=env.requests.find(request=>request.url==='/__codex_cooperate/reset');assert.ok(reset);assert.deepEqual(JSON.parse(reset.options.body),{});assert.equal(reset.options.headers['X-Codex-Cooperate-Tab'],T);resolveOld({status:'completed',conversation_id:C,request_id:R});await settle();assert.equal(client.getState().conversationId,null);assert.equal(client.getState().requestId,null);client.stop();
});
test('reset carries the observed exact conversation and gates the next query until acknowledged',async()=>{
 let resolveReset;const env=environment(async url=>url==='/__codex_cooperate/reset'?new Promise(resolve=>resolveReset=resolve):response(url==='/__codex_cooperate/status'?{online:true,message:'当前 Codex 已接手。'}:{status:'running',conversation_id:C,request_id:R})),client=createClient(env.win);client.start();await env.win.fetch('/__pdd_agent_query',{method:'POST',body:'{"message":"旧问题"}'});await settle();env.emitReset();assert.deepEqual(JSON.parse(env.requests.at(-1).options.body),{conversation_id:C});
 const next=env.win.fetch('/__pdd_agent_query',{method:'POST',body:'{"message":"新问题"}'});await settle();assert.equal(env.requests.filter(request=>request.url==='/__pdd_agent_query').length,1);resolveReset(response({status:'ok'}));await next;assert.equal(env.requests.filter(request=>request.url==='/__pdd_agent_query').length,2);client.stop();
});
test('failed reset blocks a new query without automatic resubmission or changing input',async()=>{
 const env=environment(async url=>response(url==='/__codex_cooperate/status'?{online:true,message:'当前 Codex 已接手。'}:{status:'failed'},{ok:url!=='/__codex_cooperate/reset'})),client=createClient(env.win);client.start();const originalInput='我要保留这个问题';env.emitReset();await settle();await assert.rejects(()=>env.win.fetch('/__pdd_agent_query',{method:'POST',body:JSON.stringify({message:originalInput})}),/当前问题已保留/);assert.equal(env.requests.filter(request=>request.url==='/__pdd_agent_query').length,0);assert.match(env.banners[0].textContent,/尚未确认清空/);client.stop();
});
test('synthetic clicks and buttons outside the native Agent never cancel a queue',async()=>{
 const env=environment(),client=createClient(env.win);client.start();env.emitReset('新对话',{trusted:false});env.emitReset('新对话',{inside:false});env.emitReset('取消修改');await settle();assert.equal(env.requests.filter(request=>request.url==='/__codex_cooperate/reset').length,0);env.emitReset('清空查询');await settle();assert.equal(env.requests.filter(request=>request.url==='/__codex_cooperate/reset').length,1);client.stop();
});
test('storage failure generates an isolated in-memory UUID rather than reading other storage',async()=>{
 const env=environment(undefined,{storageFails:true}),client=createClient(env.win);client.start();await env.win.fetch('/__pdd_agent_status');assert.match(client.getState().tabId,/^[a-f0-9-]{36}$/);assert.equal(client.getState().identityError,false);assert.ok(env.storageCalls.every(key=>key==='codex.cooperate.tab.v1'));client.stop();
});
test('stop restores fetch and removes observers; checking status never submits a question',async()=>{
 const env=environment(),original=env.win.fetch,client=createClient(env.win);client.start();await settle();assert.equal(env.requests.length,1);assert.equal(env.requests[0].url,'/__codex_cooperate/status');client.stop();assert.equal(env.win.fetch,original);await env.win.fetch('/__pdd_agent_status');assert.equal(env.requests.at(-1).options,undefined);assert.equal(env.requests.some(request=>request.url==='/__pdd_agent_query'),false);
});
test('a successful HTTP reset without a valid acknowledgement cannot silently unlock new messages',async()=>{
 const env=environment(async url=>response(url==='/__codex_cooperate/status'?{online:true,message:'当前 Codex 已接手。'}:{status:'running'})),client=createClient(env.win);client.start();assert.equal(await client.resetSession(),false);assert.equal(client.getState().resetBlocked,true);await assert.rejects(()=>env.win.fetch('/__pdd_agent_query',{method:'POST',body:'{}'}),/尚未.*确认/);client.stop();
});
test('confirmation controls remain byte-for-byte unchanged and transport failure does not resubmit them',async()=>{
 const env=environment(async url=>{if(url==='/__pdd_agent_query')throw new Error('Connection unavailable');return response({online:true,message:'当前 Codex 已接手。'});}),client=createClient(env.win);client.start();const body=JSON.stringify({operation_confirmation:'a'.repeat(48),conversation_id:C});await assert.rejects(()=>env.win.fetch('/__pdd_agent_query',{method:'POST',body}),/Connection unavailable/);await settle();const requests=env.requests.filter(request=>request.url==='/__pdd_agent_query');assert.equal(requests.length,1);assert.equal(requests[0].options.body,body);assert.equal(client.getState().conversationId,null);client.stop();
});
test('a stalled reset JSON body reaches its bounded deadline and cannot unlock a new query',async()=>{
 const env=environment(async url=>url==='/__codex_cooperate/reset'?{ok:true,json:()=>new Promise(()=>{})}:response({online:true,message:'当前 Codex 已接手。'})),client=createClient(env.win);client.start();const pending=client.resetSession();const timeout=[...env.timers.values()].find(timer=>timer.delay===5000);assert.ok(timeout);timeout.fn();assert.equal(await pending,false);assert.equal(client.getState().resetBlocked,true);await assert.rejects(()=>env.win.fetch('/__pdd_agent_query',{method:'POST',body:'{}'}),/当前问题已保留/);client.stop();
});
