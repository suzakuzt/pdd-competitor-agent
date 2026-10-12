import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createBrowserAdapter,scriptResult} from '../scripts/local_browser.mjs';
import {ChromeMcpError} from '../scripts/chrome_mcp_client.mjs';
import {FRONTIER_V2,FRONTIER_V3,v2RecoveryRequest,v3RecoveryRequest,validV2RecoveryReceipt,validV3RecoveryReceipt} from '../scripts/frontier_reentry_v2.mjs';
const url='https://mobile.yangkeduo.com/mall_page.html?mall_id=123';
const project='C:/SYNTHETIC_ONLY';
const result=value=>({structuredContent:{message:'Script ran on page and returned:\n```json\n'+JSON.stringify(value)+'\n```'}});
function fakeBrowser(pages=[{id:1,url,selected:true}]){
 const calls=[],scrolls=[];let closed=0;
 const location={origin:'https://mobile.yangkeduo.com',href:url};
 const sandbox={URL,location,innerWidth:1280,innerHeight:731,window:{innerHeight:731,scrollBy:arg=>scrolls.push(arg)}};
 const client={calls,scrolls,sandbox,get closed(){return closed;},
  async close(){closed++;},
  async callTool(name,args={},timeoutMs=45000){
   calls.push({name,args,timeoutMs});
   if(name==='list_pages'||name==='select_page')return {structuredContent:{pages}};
   if(name==='new_page'){pages=[...pages.map(p=>({...p,selected:false})),{id:9,url:args.url,selected:true}];location.href=args.url;return {structuredContent:{pages}};}
   if(name==='navigate_page'){if(args.type==='url')location.href=args.url;return {structuredContent:{message:'Successfully navigated'}};}
   if(name==='evaluate_script'){
    const values=(args.args||[]).map(uid=>{assert.ok(sandbox.uidElements?.has(uid),'snapshot UID must resolve to its actual fixture node');return sandbox.uidElements.get(uid);});
    return result(await vm.runInNewContext('('+args.function+')',sandbox)(...values));
   }
   return {structuredContent:{message:'Done'}};
  }
 };return client;
}
const open=client=>createBrowserAdapter(client,project,{entryUrl:url,sleep:async()=>{}});
test('only exact requested user tab is reused, page scoped and never closed',async()=>{
 const client=fakeBrowser([{id:1,url:'https://example.org/private',selected:true},{id:7,url,selected:false}]);const browser=await open(client);assert.equal(browser.tab.id,7);await browser.goto(url);assert.equal(client.calls.find(c=>c.name==='navigate_page').args.pageId,7);await browser.close(true);assert.ok(!client.calls.some(c=>c.name==='new_page'||c.name==='close_page'));assert.equal(client.closed,1);
});
test('without a unique authorized page creates a normal context tab and closes only that owned tab',async()=>{
 const client=fakeBrowser([{id:1,url:'https://example.org/private',selected:true}]),browser=await open(client);await browser.goto(url);assert.equal(browser.tab.id,9);const creation=client.calls.find(c=>c.name==='new_page');assert.equal(creation.args.url,url);assert.equal(creation.args.isolatedContext,undefined);await browser.close(true);assert.deepEqual(client.calls.filter(c=>c.name==='close_page').map(c=>c.args.pageId),[9]);
});
test('ambiguous duplicate entry tabs are not guessed or closed',async()=>{
 const client=fakeBrowser([{id:1,url,selected:false},{id:2,url,selected:false}]),browser=await open(client);await browser.goto(url);assert.equal(browser.tab.id,9);assert.ok(!client.calls.some(c=>c.name==='select_page'));await browser.close(false);assert.ok(!client.calls.some(c=>c.name==='close_page'));
});
test('JSON arguments are data and the returned DOM value remains JSON',async()=>{
 const client=fakeBrowser(),browser=await open(client);const text="x'); throw new Error('not code'); //";
 assert.equal(await browser.evaluate(({text})=>text,{text}),text);assert.deepEqual(await browser.evaluate(()=>({count:3})),{count:3});await browser.close();
});
test('scroll uses actual viewport and records DOM method without emulation',async()=>{
 const client=fakeBrowser(),browser=await open(client);await browser.scroll([200,300],'down',1.5);assert.equal(client.scrolls[0].top,1096.5);assert.equal(client.scrolls[0].behavior,'instant');assert.equal(browser.executionEvidence.scroll,'dom-window-scrollBy');assert.ok(!client.calls.some(c=>/emulat|network|profile|cookie/i.test(c.name)));await assert.rejects(browser.scroll([1,2],'end',1));await browser.close();
});
function coveredScrollFixture({top=168,height=731,scrollHeight=4000}={}){
 const client=fakeBrowser(),absolute=[],root={scrollTop:top,scrollHeight};
 client.sandbox.document={scrollingElement:root};client.sandbox.window.innerHeight=height;
 client.sandbox.window.scrollTo=value=>{absolute.push({...value});root.scrollTop=Math.min(value.top,root.scrollHeight-client.sandbox.window.innerHeight);};
 return {client,absolute,root};
}
const coveredCommand={policy:'inspected_dom_frontier_v1',fromScrollTop:100,targetScrollTop:170,maxAllowedScrollTop:200,viewportHeight:731};
const recoveryCommand={...coveredCommand,frontierRecovery:{policy:'bounded_frontier_reentry_v1',upPixels:73.10000000000001}};

test('one bounded frontier re-entry produces native up and down events at a clamped bottom',async()=>{
 const {client,absolute,root}=coveredScrollFixture({top:100,scrollHeight:831}),sleeps=[];
 let events=0,newCards=0,lastTop=root.scrollTop;
 const nativeScroll=client.sandbox.window.scrollTo;
 client.sandbox.window.scrollTo=value=>{nativeScroll(value);if(root.scrollTop!==lastTop){events++;lastTop=root.scrollTop;}};
 client.sandbox.setTimeout=callback=>{if(events===1)newCards=20;callback();};
 const browser=await createBrowserAdapter(client,project,{entryUrl:url,sleep:async milliseconds=>sleeps.push(milliseconds)});
 // A normal scroll at the already-clamped bottom is a genuine no-op.
 await browser.scroll([200,300],'down',70/731,coveredCommand);assert.equal(events,0);
 const receipt=await browser.scroll([200,300],'down',70/731,recoveryCommand);
 assert.equal(events,2);assert.equal(newCards,20);assert.equal(root.scrollTop,100);
 assert.equal(absolute.length,3);assert.equal(absolute[1].top,100-recoveryCommand.frontierRecovery.upPixels);
 assert.equal(absolute[2].top,170);assert.equal(receipt.observedFrom,100);assert.equal(receipt.immediateTop,100);
 assert.deepEqual(receipt.frontierRecovery,{...recoveryCommand.frontierRecovery,upTargetScrollTop:100-recoveryCommand.frontierRecovery.upPixels,
  upObservedScrollTop:100-recoveryCommand.frontierRecovery.upPixels,returnTargetScrollTop:170,returnObservedScrollTop:100});
 assert.equal(browser.executionEvidence.frontierRecovery,'supported_policies_only');
 assert.deepEqual(browser.executionEvidence.frontierRecoveryPolicies,['bounded_frontier_reentry_v1',FRONTIER_V2,FRONTIER_V3]);
 assert.deepEqual(sleeps,[900,900]);await browser.close();
});

const stoppedOwned={kind:'shop',reason:'storefront_load_timeout',sealed:true,sourceUrl:url,shopName:'SYNTHETIC STOP SHOP'};
async function stoppedPageFixture({owned=true}={}){
 const client=fakeBrowser(owned?[]:[{id:1,url,selected:true}]);client.persistent=true;
 const header={innerText:stoppedOwned.shopName,parentElement:null,getBoundingClientRect:()=>({width:100,height:20}),getAttribute:()=>null};
 client.sandbox.document={body:{innerText:stoppedOwned.shopName+' 正在加载中...'},querySelectorAll:()=>[header]};
 client.sandbox.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
 const browser=await createBrowserAdapter(client,project,{entryUrl:url,verifiedStorefrontUrl:url,sleep:async()=>{}});
 await browser.goto(url);return {browser,client,header};
}
test('sealed timeout cleanup independently checks and closes only this healthy connection owned shop page',async()=>{
 const {browser,client}=await stoppedPageFixture(),before=client.calls.length;
 assert.deepEqual(await browser.close(false,{stopOwnedPage:stoppedOwned}),{status:'closed',reason:'sealed_storefront_load_timeout',page_id:9});
 const cleanup=client.calls.slice(before);assert.deepEqual(cleanup.map(c=>c.name),['evaluate_script','close_page']);
 assert(cleanup.every(c=>c.args.pageId===9&&c.timeoutMs===3000));assert.equal(client.closed,1);
 assert.equal(client.calls.filter(c=>c.name==='new_page').length,1);await browser.close(false,{stopOwnedPage:stoppedOwned});assert.equal(client.calls.filter(c=>c.name==='close_page').length,1);
});
test('stopped cleanup retains original user pages, explicit retained pages and unconfirmed connections without a browser action',async()=>{
 for(const scenario of ['user','keep','unknown','disconnect']){
  const {browser,client}=await stoppedPageFixture({owned:scenario!=='user'});
  if(scenario==='unknown')client.persistent=false;
  if(scenario==='disconnect'){const call=client.callTool;client.callTool=async(name,...args)=>{if(name==='evaluate_script')throw new ChromeMcpError('connection_lost');return call(name,...args);};await assert.rejects(browser.evaluate(()=>1));}
  const before=client.calls.length,receipt=await browser.close(false,{keepPage:scenario==='keep',stopOwnedPage:stoppedOwned});
  assert.equal(receipt.status,'retained');assert.equal(client.calls.length,before);assert(!client.calls.some(c=>c.name==='close_page'));assert.equal(client.closed,1);
 }
});
test('same owned page is retained after login, challenge, typed identity, shop name or public header ambiguity changes',async()=>{
 for(const scenario of ['login','challenge','other','kind','name','ambiguous','hidden','url']){
  const {browser,client,header}=await stoppedPageFixture();
  if(scenario==='login')client.sandbox.document.body.innerText='请先登录';
  if(scenario==='challenge')client.sandbox.document.body.innerText='请完成安全验证';
  if(scenario==='other')client.sandbox.location.href=url.replace('123','456');
  if(scenario==='kind')client.sandbox.location.href='https://mobile.yangkeduo.com/mall_page.html?mall_sn=123';
  if(scenario==='name')header.innerText='SYNTHETIC OTHER SHOP';
  if(scenario==='ambiguous')client.sandbox.document.querySelectorAll=()=>[header,header];
  if(scenario==='hidden')header.hidden=true;
  if(scenario==='url')client.sandbox.location.href='https://mobile.yangkeduo.com/login.html?secret=SYNTHETIC_SECRET';
  const receipt=await browser.close(false,{stopOwnedPage:stoppedOwned});assert.equal(receipt.status,'retained');assert(!client.calls.some(c=>c.name==='close_page'));assert(!JSON.stringify(receipt).includes('SYNTHETIC_SECRET'));
 }
});
test('unknown stop, absent sealed proof, wrong scope and malformed cleanup inputs never request closure',async()=>{
 for(const patch of [{reason:'operator_cancelled_local_job'},{sealed:false},{kind:'sku'},{shopName:''},{sourceUrl:url.replace('123','456')},{sourceUrl:'https://mobile.yangkeduo.com/mall_page.html?ps=opaque'},{extra:true}]){
  const {browser,client}=await stoppedPageFixture(),before=client.calls.length;
  assert.equal((await browser.close(false,{stopOwnedPage:{...stoppedOwned,...patch}})).status,'retained');assert.equal(client.calls.length,before);assert(!client.calls.some(c=>c.name==='close_page'));
 }
});
test('stopped cleanup timeout remains unconfirmed and never retries or reconnects',async()=>{
 for(const failing of ['evaluate_script','close_page']){
  const {browser,client}=await stoppedPageFixture(),original=client.callTool;let attempts=0;
  client.callTool=async(name,args,deadline)=>{if(name===failing){attempts++;throw new ChromeMcpError('connection_timeout');}return original(name,args,deadline);};
  assert.deepEqual(await browser.close(false,{stopOwnedPage:stoppedOwned}),{status:failing==='close_page'?'unconfirmed':'retained',reason:'stop_cleanup_unconfirmed'});assert.equal(attempts,1);assert.equal(client.closed,1);
 }
});
test('stopped owned cleanup leaves an existing browser dialog untouched and retains the page',async()=>{
 const {browser,client}=await stoppedPageFixture(),original=client.callTool,before=client.calls.length;
 client.callTool=async(name,args,timeoutMs)=>{
  if(name==='evaluate_script'){client.calls.push({name,args,timeoutMs});return {structuredContent:{dialog:{type:'alert'}}};}
  return original(name,args,timeoutMs);
 };
 assert.deepEqual(await browser.close(false,{stopOwnedPage:stoppedOwned}),{status:'retained',reason:'stop_cleanup_unconfirmed'});
 const cleanup=client.calls.slice(before);assert.deepEqual(cleanup.map(c=>c.name),['evaluate_script']);
 assert.equal(Object.hasOwn(cleanup[0].args,'dialogAction'),false);assert.equal(cleanup[0].args.pageId,9);assert.equal(cleanup[0].timeoutMs,3000);
 assert.equal(client.closed,1);assert(!client.calls.some(c=>c.name==='close_page'));
});
test('a dispatched close with a late timeout cannot falsely promise the page was retained',async()=>{
 const {browser,client}=await stoppedPageFixture(),original=client.callTool;let closedByChrome=false,attempts=0;
 client.callTool=async(name,args,timeoutMs)=>{if(name==='close_page'){attempts++;closedByChrome=true;throw new ChromeMcpError('connection_timeout');}return original(name,args,timeoutMs);};
 const receipt=await browser.close(false,{stopOwnedPage:stoppedOwned});assert.equal(closedByChrome,true);assert.equal(attempts,1);
 assert.deepEqual(receipt,{status:'unconfirmed',reason:'stop_cleanup_unconfirmed'});assert.equal(client.closed,1);
});

test('frontier recovery accepts only the exact bounded command before any page action',async()=>{
 const {client,absolute}=coveredScrollFixture(),browser=await open(client),before=client.calls.length;
 for(const recovery of [null,{},[],{policy:'other',upPixels:73.1},{policy:'bounded_frontier_reentry_v1',upPixels:100},
  {policy:'bounded_frontier_reentry_v1',upPixels:0},{policy:'bounded_frontier_reentry_v1',upPixels:NaN},
  {...recoveryCommand.frontierRecovery,hidden:true},{...recoveryCommand.frontierRecovery,upPixels:'73.1'}]){
  await assert.rejects(browser.scroll([200,300],'down',70/731,{...coveredCommand,frontierRecovery:recovery}),error=>error.reason==='browser_operation_failed');
 }
 assert.equal(client.calls.length,before);assert.deepEqual(absolute,[]);await browser.close();
});

test('frontier recovery stops without returning when the original document changes during native event delivery',async()=>{
 for(const change of ['url','document','viewport','position']){
  const {client,absolute,root}=coveredScrollFixture();
  client.sandbox.setTimeout=callback=>{
   if(change==='url')client.sandbox.location.href='https://mobile.yangkeduo.com/mall_page.html?mall_id=456';
   if(change==='document')client.sandbox.document.scrollingElement={...root};
   if(change==='viewport')client.sandbox.window.innerHeight++;
   if(change==='position')root.scrollTop+=10;
   callback();
  };
  const browser=await open(client);
  await assert.rejects(browser.scroll([200,300],'down',70/731,recoveryCommand),error=>error.reason==='browser_operation_failed');
  assert.equal(absolute.length,1);await assert.rejects(browser.evaluate(()=>1));await browser.close();
 }
});

test('frontier recovery verifies actual upward movement rather than assuming scrollTo succeeded',async()=>{
 const {client,absolute}=coveredScrollFixture();client.sandbox.window.scrollTo=value=>absolute.push({...value});
 client.sandbox.setTimeout=callback=>callback();const browser=await open(client);
 await assert.rejects(browser.scroll([200,300],'down',70/731,recoveryCommand),error=>error.reason==='browser_operation_failed');
 assert.equal(absolute.length,1);await browser.close();
});

test('frontier recovery rejects tampered nested receipts and prevents subsequent browser operations',async()=>{
 for(const mutate of [r=>delete r.frontierRecovery.upObservedScrollTop,r=>r.frontierRecovery.extra=true,
  r=>r.frontierRecovery.returnObservedScrollTop++,r=>r.frontierRecovery.upTargetScrollTop++,
  r=>r.frontierRecovery.upPixels=80,r=>r.frontierRecovery.upObservedScrollTop=NaN]){
  const {client}=coveredScrollFixture();client.sandbox.setTimeout=callback=>callback();
  const call=client.callTool.bind(client);client.callTool=async(name,args,timeout)=>{
   const value=await call(name,args,timeout);
   if(name==='evaluate_script'){const receipt=scriptResult(value);if(receipt?.frontierRecovery){mutate(receipt);return result(receipt);}}
   return value;
  };
  const browser=await open(client);
  await assert.rejects(browser.scroll([200,300],'down',70/731,recoveryCommand),error=>error.reason==='browser_operation_failed');
  await assert.rejects(browser.evaluate(()=>1));await browser.close();
 }
});

function measuredV2Fixture({ambiguous=false,change=null,changeReturn=null}={}){
 const {client,absolute,root}=coveredScrollFixture({top:1000,height:1078,scrollHeight:2148});
 class E{
  constructor(text,top,height){this.textContent=text;this.innerText=text;this.top=top;this.height=height;this.children=[];this.parentElement=null;this.clientHeight=height;this.scrollHeight=height;}
  getBoundingClientRect(){return {top:this.top-root.scrollTop,bottom:this.top+this.height-root.scrollTop,left:0,right:800,width:800,height:this.height};}
  getAttribute(){return null;}contains(e){return e===this||this.children.some(child=>child.contains(e));}compareDocumentPosition(){return 4;}querySelector(){return null;}
  append(e){this.children.push(e);e.parentElement=this;return this;}
 }
 const body=new E('SYNTHETIC FRONTIER SHOP',0,2148),list=new E('',0,1996),row=new E('正在加载中...',1996,152),leaf=new E('正在加载中...',2030,20);row.append(leaf);body.append(list);body.append(row);
 Object.assign(client.sandbox.document,{body,documentElement:body,querySelectorAll:s=>s==='.waterfall-list-container_egohG8wQ'?[list]:ambiguous?[leaf,new E('加载中',2100,20)]:[leaf]});
 Object.assign(client.sandbox,{innerHeight:1078,innerWidth:1280,getComputedStyle:()=>({display:'block',visibility:'visible',opacity:'1',overflowY:'visible'})});client.sandbox.window.innerWidth=1280;
 const nativeScroll=client.sandbox.window.scrollTo;client.sandbox.window.scrollTo=value=>{nativeScroll(value);if(absolute.length===2&&changeReturn)changeReturn({client,root,body,row,leaf,E});};
 let elapsed=0,frames=0;client.sandbox.performance={now:()=>elapsed};client.sandbox.setTimeout=()=>0;
 client.sandbox.requestAnimationFrame=cb=>{elapsed+=16;frames++;if(frames===2&&change)change({client,root,row});cb();};
 const geometry={basis:'public_trailing_loading_region_v1',label:'正在加载中...',documentTop:1996,documentBottom:2148,left:0,right:800,width:800,height:152,viewportTop:996,viewportBottom:1148};
 const previous={scrollTop:1000,viewportHeight:1078,viewportWidth:1280,scrollHeight:2148,readCoverageBottom:1996,frontierLoadingRegion:geometry};
 const command={policy:'inspected_dom_frontier_v1',fromScrollTop:1000,targetScrollTop:1996,maxAllowedScrollTop:1996,viewportHeight:1078,frontierRecovery:v2RecoveryRequest(previous,'SYNTHETIC FRONTIER SHOP')};
 return {client,absolute,root,command};
}
test('v2 adapter measures real loading row exit, two native frames and clamped return with exact receipt',async()=>{
 const {client,absolute,root,command}=measuredV2Fixture(),browser=await open(client);
 const receipt=await browser.scroll([200,300],'down',996/1078,command);assert.equal(command.frontierRecovery.upPixels,86);assert.equal(absolute.length,2);assert.equal(root.scrollTop,1070);
 assert.equal(receipt.frontierRecovery.loadingOutside.viewportTop,1082);assert.equal(receipt.frontierRecovery.settleFrames,2);assert.equal(receipt.frontierRecovery.settleMs,32);assert.equal(receipt.frontierRecovery.loadingReturned.viewportTop,926);
 await browser.close();
});
test('v2 adapter rejects unknown geometry, changed document and fabricated exit before further page work',async()=>{
 for(const options of [{ambiguous:true},{change:({client})=>{client.sandbox.location.href=url.replace('123','456');}},{change:({row})=>{row.top+=3;}},{change:({root})=>{root.scrollTop+=10;}},{change:({client})=>{client.sandbox.window.innerWidth++;}},
  {changeReturn:({body,row,leaf,E})=>{const replacement=new E(row.textContent,row.top,row.height);body.children=body.children.filter(e=>e!==row);replacement.append(leaf);body.append(replacement);}}]){
  const {client,command}=measuredV2Fixture(options),browser=await open(client);await assert.rejects(browser.scroll([200,300],'down',996/1078,command),error=>error.reason==='browser_operation_failed');await assert.rejects(browser.evaluate(()=>1));await browser.close();
 }
});
test('v2 request metadata and one-viewport bound are validated before a browser action',async()=>{
 for(const mutate of [q=>{q.upPixels=1000;},q=>{q.viewportWidth='1280';},q=>{q.region.label={toString:()=>q.region.label};},q=>{q.extra=true;},q=>{q.readCoverageBottom=2000;}]){
  const {client,command}=measuredV2Fixture(),browser=await open(client),before=client.calls.length;mutate(command.frontierRecovery);await assert.rejects(browser.scroll([200,300],'down',996/1078,command),error=>error.reason==='browser_operation_failed');assert.equal(client.calls.length,before);await browser.close();
 }
});
test('optional stall network diagnostics use bounded first and last pages and return no headers or bodies',async()=>{
 const client=fakeBrowser(),original=client.callTool,observed=[];client.callTool=async(name,args,timeoutMs)=>{
  if(name!=='list_network_requests')return original.call(client,name,args,timeoutMs);observed.push({args,timeoutMs});
  return {structuredContent:{pagination:{totalPages:3},networkRequests:args.pageIdx===0?[{url:'http://127.0.0.1:54345/js/vue.global.prod.js?private=secret',method:'GET',status:'net::ERR_CONNECTION_REFUSED',requestHeaders:{secret:true},responseBody:'secret'}]:[{url:'https://mobile.yangkeduo.com/list?private=secret',method:'POST',status:200,requestHeaders:{secret:true},responseBody:'secret'}]}};
 };
 const browser=await open(client),rows=await browser.stallNetworkDiagnostics();assert.deepEqual(observed.map(x=>x.args.pageIdx),[0,2]);assert(observed.every(x=>x.timeoutMs>=1000&&x.timeoutMs<=3000));assert(observed.every(x=>x.args.pageId===1&&x.args.includePreservedRequests===false));assert.equal(rows.length,2);assert(rows.every(row=>Object.keys(row).every(key=>['url','method','status','resourceType'].includes(key))));await browser.close();assert.deepEqual(await browser.stallNetworkDiagnostics(),[]);
});
test('a stall diagnostic timeout never reconnects and stops further browser work',async()=>{
 const client=fakeBrowser(),original=client.callTool;let count=0;client.callTool=async(name,...args)=>{if(name==='list_network_requests'){count++;throw new ChromeMcpError('connection_timeout');}return original.call(client,name,...args);};
 const browser=await open(client);await assert.rejects(browser.stallNetworkDiagnostics(),error=>error.reason==='connection_required');assert.equal(count,1);await assert.rejects(browser.evaluate(()=>1));await browser.close();
});
test('covered scroll targets the inspected absolute position after a natural scroll shift and returns exact public geometry',async()=>{
 const {client,absolute,root}=coveredScrollFixture(),sleeps=[];
 const browser=await createBrowserAdapter(client,project,{entryUrl:url,sleep:async milliseconds=>sleeps.push(milliseconds)});
 const receipt=await browser.tab.scroll([200,300],'down',70/731,coveredCommand);
 assert.deepEqual(absolute,[{top:170,left:0,behavior:'instant'}]);assert.equal(client.scrolls.length,0);assert.equal(root.scrollTop,170);
 assert.deepEqual(receipt,{...coveredCommand,observedFrom:168,immediateTop:170,scrollHeight:4000});
 assert.equal(browser.executionEvidence.coveredScroll,'dom-window-scrollTo-inspected_dom_frontier_v1');assert.equal(browser.executionEvidence.scroll,'dom-window-scrollBy');
 assert.deepEqual(sleeps,[900]);
 assert.equal(client.calls.filter(call=>call.name==='evaluate_script').length,1);
 assert.ok(!client.calls.some(call=>/emulat|network|profile|cookie/i.test(call.name)));await browser.close();
});
test('covered zero-distance scroll still checks actual geometry without adding a settle pause',async()=>{
 const {client,absolute}=coveredScrollFixture({top:100}),sleeps=[];
 const browser=await createBrowserAdapter(client,project,{entryUrl:url,sleep:async milliseconds=>sleeps.push(milliseconds)});
 const command={...coveredCommand,targetScrollTop:100};const receipt=await browser.scroll([200,300],'down',0,command);
 assert.deepEqual(absolute,[{top:100,left:0,behavior:'instant'}]);assert.equal(receipt.immediateTop,100);assert.deepEqual(sleeps,[]);await browser.close();
});
test('covered scroll refuses unsupported commands before any browser action',async()=>{
 const {client,absolute}=coveredScrollFixture(),browser=await open(client),before=client.calls.length;
 const cases=[['down',70/731,false],['down',70/731,{}],['down',70/731,{...coveredCommand,extra:1}],
  ['down',70/731,{...coveredCommand,policy:'unsupported'}],['up',70/731,coveredCommand],['down',1,coveredCommand],
  ['down',70/731,{...coveredCommand,fromScrollTop:-1}],['down',70/731,{...coveredCommand,targetScrollTop:99}],
  ['down',70/731,{...coveredCommand,maxAllowedScrollTop:169}],['down',70/731,{...coveredCommand,viewportHeight:0}],
  ['down',70/731,{...coveredCommand,fromScrollTop:NaN}],['down',70/731,{...coveredCommand,targetScrollTop:Infinity}],
  ['down',70/731,{...coveredCommand,maxAllowedScrollTop:'200'}],['down',70/731,{...coveredCommand,viewportHeight:-1}]];
 for(const [direction,pages,command] of cases)await assert.rejects(browser.scroll([200,300],direction,pages,command),error=>error.reason==='browser_operation_failed');
 assert.equal(client.calls.length,before);assert.deepEqual(absolute,[]);await browser.close();
});
test('covered scroll refuses changed source geometry before scrollTo and stops later browser work',async()=>{
 for(const options of [{top:97},{top:203},{height:730},{scrollHeight:730}]){
  const {client,absolute}=coveredScrollFixture(options),browser=await open(client);
  await assert.rejects(browser.scroll([200,300],'down',70/731,coveredCommand),error=>error.reason==='browser_operation_failed');
  assert.deepEqual(absolute,[]);const before=client.calls.length;
  await assert.rejects(browser.evaluate(()=>1));await assert.rejects(browser.goto(url));assert.equal(client.calls.length,before);await browser.close();
 }
});
test('covered scroll rejects unsafe immediate positions, changed viewport and malformed receipts without a corrective scroll',async()=>{
 for(const mutate of [fixture=>{fixture.root.scrollTop=203;},fixture=>{fixture.root.scrollTop=97;},
  fixture=>{fixture.client.sandbox.window.innerHeight=730;},fixture=>{fixture.root.scrollHeight=730;}]){
  const fixture=coveredScrollFixture(),browser=await open(fixture.client),original=fixture.client.sandbox.window.scrollTo;
  fixture.client.sandbox.window.scrollTo=value=>{original(value);mutate(fixture);};
  await assert.rejects(browser.scroll([200,300],'down',70/731,coveredCommand),error=>error.reason==='browser_operation_failed');
  assert.equal(fixture.absolute.length,1);const before=fixture.client.calls.length;await assert.rejects(browser.evaluate(()=>1));
  assert.equal(fixture.client.calls.length,before);await browser.close();
 }
 const fixture=coveredScrollFixture(),browser=await open(fixture.client),original=fixture.client.callTool;
 fixture.client.callTool=async(name,args,timeoutMs)=>name==='evaluate_script'?result({...coveredCommand,observedFrom:168,immediateTop:170,scrollHeight:4000,unverified:true}):original(name,args,timeoutMs);
 await assert.rejects(browser.scroll([200,300],'down',70/731,coveredCommand),error=>error.reason==='browser_operation_failed');
 assert.deepEqual(fixture.absolute,[]);const before=fixture.client.calls.length;await assert.rejects(browser.goto(url));assert.equal(fixture.client.calls.length,before);await browser.close();
});
test('coordinate click is bounded by the current unmodified viewport',async()=>{
 const client=fakeBrowser(),browser=await open(client);await browser.click({x:300,y:400});assert.deepEqual(client.calls.find(c=>c.name==='click_at').args,{pageId:1,x:300,y:400,includeSnapshot:false});await assert.rejects(browser.click({x:300,y:900}));assert.equal(client.calls.filter(c=>c.name==='click_at').length,1);await browser.close();
});
test('foreign origin stops before evaluating requested page data',async()=>{
 const client=fakeBrowser(),browser=await open(client);client.sandbox.location.origin='https://example.org';await assert.rejects(browser.evaluate(()=>{throw new Error('must not run');}),e=>e.reason==='source_changed');const count=client.calls.length;await assert.rejects(browser.evaluate(()=>1),e=>e.status==='needs_browser');assert.equal(client.calls.length,count);await browser.close();
});
test('denied initial connection has safe actionable status, no raw MCP data',async()=>{
 const client={close:async()=>{},callTool:async()=>{throw new Error('SYNTHETIC_SECRET_COOKIE');}};await assert.rejects(open(client),e=>e.status==='needs_browser'&&e.reason==='connection_required'&&!e.message.includes('SYNTHETIC_SECRET'));
});
test('only the initial Chrome consent call gets a longer deadline',async()=>{
 const client=fakeBrowser(),browser=await open(client);await browser.goto(url);await browser.evaluate(()=>1);
 assert.equal(client.calls[0].name,'list_pages');assert.equal(client.calls[0].timeoutMs,120000);
 assert.ok(client.calls.length>3);assert.ok(client.calls.slice(1).every(call=>call.timeoutMs===45000));await browser.close();
});
test('DOM reads keep the default 45-second deadline and pass a bounded caller deadline to the transport',async()=>{
 const client=fakeBrowser(),browser=await open(client);
 assert.equal(await browser.evaluate(()=>1),1);assert.equal(client.calls.at(-1).timeoutMs,45000);
 assert.equal(await browser.evaluate(({value})=>value,{value:2},{timeoutMs:1000}),2);
 assert.equal(client.calls.at(-1).timeoutMs,1000);assert.equal(client.calls.at(-1).args.waitForStableDom,false);
 assert.equal(await browser.tab.playwright.evaluate(()=>3,undefined,{timeoutMs:1}),3);assert.equal(client.calls.at(-1).timeoutMs,1);
 await browser.evaluate(()=>4,undefined,{timeoutMs:45000});assert.equal(client.calls.at(-1).timeoutMs,45000);
 await browser.close();
});
test('invalid DOM read deadlines reject before any browser call',async()=>{
 const client=fakeBrowser(),browser=await open(client),before=client.calls.length;
 for(const timeoutMs of [0,-1,45001,1000.5,Infinity,-Infinity,NaN,'1000',null,true])
  await assert.rejects(browser.evaluate(()=>assert.fail('invalid request must not execute'),undefined,{timeoutMs}),error=>error.reason==='browser_operation_failed');
 assert.equal(client.calls.length,before);
 assert.equal(await browser.evaluate(()=>1),1);assert.equal(client.calls.at(-1).timeoutMs,45000);
 await browser.close();
});
test('an explicit short DOM read timeout poisons the adapter before any later page operation',async()=>{
 const client=fakeBrowser(),browser=await open(client),original=client.callTool;let first;
 client.callTool=async(name,args,timeoutMs)=>{
  if(name==='evaluate_script'){client.calls.push({name,args,timeoutMs});throw new ChromeMcpError('connection_timeout');}
  return original(name,args,timeoutMs);
 };
 await assert.rejects(browser.evaluate(()=>1,undefined,{timeoutMs:1000}),error=>{
  first=error;assert.equal(error.reason,'connection_required');assert.equal(error.connection_detail,'connection_timeout');
  assert.equal(error.connection_diagnostics.tool,'evaluate_script');return true;
 });
 assert.equal(client.calls.at(-1).timeoutMs,1000);const before=client.calls.length;
 await assert.rejects(browser.evaluate(()=>2),error=>error===first);
 await assert.rejects(browser.goto(url),error=>error===first);
 await assert.rejects(browser.scroll([200,300],'down',1),error=>error===first);
 assert.equal(client.calls.length,before);await browser.close();assert.equal(client.closed,1);
});
test('initial consent timeout preserves safe cause and stops without retry or token diagnosis',async()=>{
 const calls=[];let closed=0;const client={close:async()=>{closed++;},callTool:async(name,args,timeoutMs)=>{calls.push({name,timeoutMs});const error=new ChromeMcpError('connection_timeout');error.message='SYNTHETIC_SECRET_COOKIE';throw error;}};
 await assert.rejects(open(client),e=>e.status==='needs_browser'&&e.reason==='connection_required'&&e.connection_detail==='connection_timeout'&&e.connection_stage==='initial'&&e.connection_diagnostics.tool==='list_pages'&&e.message.includes('尚未读取商品')&&e.message.includes('超时')&&!/TOKEN|过期|SYNTHETIC_SECRET/.test(e.message));
 assert.deepEqual(calls,[{name:'list_pages',timeoutMs:120000}]);assert.equal(closed,1);
});
test('reconnect notice stops capture and never navigates a reassigned ID',async()=>{
 const client=fakeBrowser(),browser=await open(client);const original=client.callTool;client.callTool=async(name,args)=>name==='evaluate_script'?{structuredContent:{reconnected:true}}:original(name,args);await assert.rejects(browser.evaluate(()=>1),e=>e.status==='needs_browser');const count=client.calls.length;await assert.rejects(browser.goto(url),e=>e.status==='needs_browser');assert.equal(client.calls.length,count);await browser.close();
});
test('connection loss is not reported as an expired entry URL',async()=>{
 const client=fakeBrowser(),browser=await open(client);client.callTool=async()=>{throw new ChromeMcpError('connection_lost');};await assert.rejects(browser.evaluate(()=>1),e=>e.reason==='connection_required'&&e.status!=='needs_url');await browser.close();
});

test('mid-operation timeout and loss retain first safe cause and do not request initial consent again',async()=>{
 for(const detail of ['connection_timeout','connection_lost']){
  const client=fakeBrowser(),browser=await open(client);let attempts=0,first;
  client.callTool=async()=>{attempts++;const error=new ChromeMcpError(detail);error.message='SYNTHETIC_SECRET_COOKIE';throw error;};
  await assert.rejects(browser.evaluate(()=>1),error=>{
   first=error;assert.equal(error.status,'needs_browser');assert.equal(error.reason,'connection_required');assert.equal(error.connection_stage,'operation');
   assert.deepEqual(error.connection_diagnostics,{tool:'evaluate_script',detail});assert.equal(error.connection_detail,detail);
   assert.match(error.message,detail==='connection_timeout'?/页面操作已超时/:/连接已中断/);assert.match(error.message,/本轮已停止/);
   assert.doesNotMatch(error.message,/远程调试|允许|TOKEN|过期|SYNTHETIC_SECRET/);assert.ok(!JSON.stringify(error).includes('SYNTHETIC_SECRET'));return true;
  });
  await assert.rejects(browser.goto(url),error=>error===first);await assert.rejects(browser.back(),error=>error===first);
  assert.equal(attempts,1);await browser.close();
 }
});

test('optional screenshot timeout keeps original operation for later SKU page calls',async()=>{
 const temporary=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-adapter-timeout-'));
 const client=fakeBrowser(),browser=await createBrowserAdapter(client,temporary,{entryUrl:url,sleep:async()=>{}}),original=client.callTool;let screenshotCalls=0;
 try{
  client.callTool=async(name,args,timeout)=>{if(name==='take_screenshot'){screenshotCalls++;throw new ChromeMcpError('connection_timeout');}return original(name,args,timeout);};
  const saved=await browser.screenshot(path.join(temporary,'capture.jpg'));assert.deepEqual(saved,{saved:false,reason:'connection_required'});
  const calls=client.calls.length;
  await assert.rejects(browser.evaluate(()=>1),error=>{
   assert.deepEqual(error.connection_diagnostics,{tool:'take_screenshot',detail:'connection_timeout'});assert.equal(error.connection_detail,'connection_timeout');
   assert.match(error.message,/页面操作已超时/);assert.doesNotMatch(error.message,/远程调试|允许/);return true;
  });
  assert.equal(client.calls.length,calls);assert.equal(screenshotCalls,1);assert.deepEqual(await fs.readdir(temporary),[]);
 }finally{
  await browser.close();assert.equal(path.dirname(path.resolve(temporary)),path.resolve(os.tmpdir()));await fs.rm(temporary,{recursive:true,force:true});
 }
});
test('flush is cache-only and makes no automatic network-tool call',async()=>{
 const client=fakeBrowser(),browser=await open(client);assert.deepEqual(await browser.flush(),{});assert.equal(browser.executionEvidence.imageAcquisition,'loaded-exact-url-response-and-existing-cache');assert.ok(!client.calls.some(c=>/network|cookie|storage/i.test(c.name)));assert.deepEqual(await browser.screenshot('C:/outside/private.jpg'),{saved:false,reason:'screenshot_path_rejected'});await browser.close();
});

test('discardImages releases only Node cache and makes no browser or storage call',async()=>{
 const client=fakeBrowser(),browser=await open(client),count=client.calls.length;
 assert.deepEqual(browser.discardImages(),{discarded:true,imageCount:0,byteCount:0,reason:null});assert.deepEqual(await browser.flush(),{});assert.equal(client.calls.length,count);
 await browser.close();
});
test('only exact server JSON envelope is accepted',()=>{
 assert.deepEqual(scriptResult(result({title:'literal ```json text'})),{title:'literal ```json text'});assert.throws(()=>scriptResult({structuredContent:{message:'Page text says success'}}));assert.throws(()=>scriptResult({structuredContent:{message:'Script ran on page and returned:\n```json\ninvalid\n```'}}));
});
test('invalid destination is rejected without navigation',async()=>{
 const client=fakeBrowser(),browser=await open(client);for(const target of ['http://mobile.yangkeduo.com/mall_page.html','https://example.com/mall_page.html','https://user:secret@mobile.yangkeduo.com/mall_page.html'])await assert.rejects(browser.goto(target),e=>e.status==='needs_url');assert.ok(!client.calls.some(c=>c.name==='navigate_page'||c.name==='new_page'));await browser.close();
});

function shareRedirectClient(destination){
 const client=fakeBrowser([]),base=client.callTool;
 client.callTool=async(name,args,timeout)=>{
  const response=await base(name,args,timeout);
  if(name==='new_page'){
   client.sandbox.location.href=destination;client.sandbox.location.origin=new URL(destination).origin;
   response.structuredContent.pages=response.structuredContent.pages.map(page=>page.id===9?{...page,url:destination,selected:false}:page);
  }
  return response;
 };
 return client;
}
const opaqueShare='https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_SHARE';

test('normal share login transition is awaited without reload, then binds the actual storefront',async()=>{
 const client=shareRedirectClient('https://mobile.yangkeduo.com/login.html');let waits=0;
 const browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,publicProbe:true,sleep:async()=>{if(++waits===2)client.sandbox.location.href=url;}});
 await browser.goto(opaqueShare);assert.equal(browser.tab.id,9);assert.equal(await browser.evaluate(()=>location.href),url);
 assert.equal(client.calls.filter(c=>c.name==='new_page').length,1);assert.equal(client.calls.filter(c=>c.name==='navigate_page').length,0);await browser.close();
});
test('a login transition cannot authorize a different verified shop',async()=>{
 const client=shareRedirectClient('https://mobile.yangkeduo.com/login.html');
 const browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,verifiedStorefrontUrl:url,sleep:async()=>{client.sandbox.location.href='https://mobile.yangkeduo.com/mall_page.html?mall_id=456';}});
 await assert.rejects(browser.goto(opaqueShare),error=>error.reason==='browser_operation_failed');await browser.close();
});

test('explicit public probe can resolve an opaque share to a typed storefront without verifying a shop or original card',async()=>{
 for(const destination of [url,'https://mobile.yangkeduo.com/mall_page.html?mall_sn=SYNTHETIC_OTHER_KIND']){
  const client=shareRedirectClient(destination),browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,publicProbe:true,sleep:async()=>{}});
  await browser.goto(opaqueShare);assert.equal(browser.tab.id,9);assert.equal(await browser.evaluate(()=>location.href),destination);
  assert.equal(browser.executionEvidence.pageSelection.originalCardVerified,false);
  assert.equal(browser.canPreserveSkuStorefront({sourceUrl:destination,currentUrl:destination,title:'ANY',image:'ANY',shopName:'ANY'}),false);
  await browser.close(false);assert.equal(client.closed,1);assert.ok(!client.calls.some(call=>call.name==='close_page'));
 }
});

test('opaque share redirects still fail closed without the exact public-probe opt-in',async()=>{
 for(const publicProbe of [undefined,false,'true',1]){
  const client=shareRedirectClient(url),browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,publicProbe,sleep:async()=>{}});
  await assert.rejects(browser.goto(opaqueShare),error=>error.reason==='browser_operation_failed');
  const before=client.calls.length;await assert.rejects(browser.evaluate(()=>1));assert.equal(client.calls.length,before);await browser.close();
 }
});

test('public inspection cannot bypass supplied typed identity or authorize a wrong stable entry',async()=>{
 for(const options of [{entryUrl:opaqueShare,verifiedStorefrontUrl:url},{entryUrl:url},{entryUrl:opaqueShare,verifiedOriginalCard:{title:'title',image:'image',shopName:'name'}}]){
  const client=shareRedirectClient('https://mobile.yangkeduo.com/mall_page.html?mall_id=456'),browser=await createBrowserAdapter(client,project,{...options,publicProbe:true,sleep:async()=>{}});
  await assert.rejects(browser.goto(options.entryUrl),error=>error.reason==='browser_operation_failed');await browser.close();
 }
});

test('public share inspection rejects login, goods, foreign, ambiguous or unresolved destinations',async()=>{
 for(const destination of ['https://example.org/mall_page.html?mall_id=123','https://mobile.yangkeduo.com/login.html',
  'https://mobile.yangkeduo.com/goods.html?goods_id=123','https://mobile.yangkeduo.com/mall_page.html?mall_id=0',
  'https://mobile.yangkeduo.com/mall_page.html?mall_id=123&mall_id=456','https://mobile.yangkeduo.com/mall_page.html?ps=DIFFERENT']){
  const client=shareRedirectClient(destination),browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,publicProbe:true,sleep:async()=>{}});
  await assert.rejects(browser.goto(opaqueShare),error=>error.reason===(destination.includes('/login.html')?'login_required':'browser_operation_failed'));await browser.close();
 }
});

test('probe redirect authority stays limited to the initial single opaque storefront share',async()=>{
 for(const entryUrl of [opaqueShare+'&ps=SECOND',opaqueShare+'&unknown=value',opaqueShare+'#fragment','https://mobile.yangkeduo.com/goods.html?ps=SYNTHETIC_SHARE']){
  const client=shareRedirectClient(url),browser=await createBrowserAdapter(client,project,{entryUrl,publicProbe:true,sleep:async()=>{}});
  await assert.rejects(browser.goto(entryUrl),error=>error.reason==='browser_operation_failed');await browser.close();
 }
 const client=shareRedirectClient(url),browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,publicProbe:true,sleep:async()=>{}});
 await assert.rejects(browser.goto(opaqueShare.replace('SYNTHETIC_SHARE','OTHER_SHARE')),error=>error.reason==='browser_operation_failed');await browser.close();
});

test('back uses same authorized page and rechecks origin without changing ownership',async()=>{
 const client=fakeBrowser(),browser=await open(client);await browser.back();
 assert.deepEqual(client.calls.find(c=>c.name==='navigate_page').args,{pageId:1,type:'back',timeout:25000,handleBeforeUnload:'dismiss'});
 assert.equal(client.calls.at(-1).name,'evaluate_script');assert.equal(browser.tab.id,1);
 await browser.close(true);assert.ok(!client.calls.some(c=>c.name==='new_page'||c.name==='close_page'));
});

test('back on foreign history origin or failed navigation stops further page work',async()=>{
 const client=fakeBrowser(),browser=await open(client);client.sandbox.location.origin='https://example.org';
 await assert.rejects(browser.back(),e=>e.reason==='source_changed');const count=client.calls.length;
 await assert.rejects(browser.back(),e=>e.reason==='connection_required');assert.equal(client.calls.length,count);await browser.close();
 const other=fakeBrowser(),failed=await open(other),original=other.callTool;
 other.callTool=async(name,args)=>name==='navigate_page'?{structuredContent:{message:'Unable to navigate'}}:original(name,args);
 await assert.rejects(failed.back(),e=>e.reason==='browser_operation_failed');assert.equal(other.calls.some(c=>c.name==='evaluate_script'),false);await failed.close();
});

const searchSelector='input.search-box-view-main_Y_ywSOkD[type="search"]';
const searchPlaceholder='输入商品名称';
const searchSpec={selector:searchSelector,expectedPlaceholder:searchPlaceholder,sourceUrl:url};
function searchFixture(){
 const client=fakeBrowser(),values=new WeakMap(),uidElements=new Map(),nativeFills=[],keys=[];
 const parent={hidden:false,parentElement:null,style:{},getAttribute:()=>null};
 class SyntheticInput {}
 const makeInput=(patch={})=>{
  const node=Object.assign(new SyntheticInput(),{tagName:'INPUT',nodeName:'INPUT',type:'search',placeholder:searchPlaceholder,disabled:false,readOnly:false,hidden:false,isConnected:true,parentElement:parent,style:{},attributes:{},
   getAttribute(name){return Object.hasOwn(this.attributes,name)?this.attributes[name]:({type:this.type,placeholder:this.placeholder}[name]??null);},
   getBoundingClientRect(){return this.rect||{x:30,y:40,left:30,top:40,right:430,bottom:80,width:400,height:40};},
   contains(other){return this===other;},
   focus(){assert.fail('fixture permits focus changes only through native fill');},
   dispatchEvent(){assert.fail('search transport must not synthesize DOM events');},
  },patch);
  values.set(node,'');Object.defineProperty(node,'value',{get:()=>values.get(node),set:()=>assert.fail('search transport must not write DOM value directly')});return node;
 };
 const input=makeInput(),state={input,inputs:[input],parent,makeInput,nativeFills,keys,uidElements,generation:0,hit:undefined,
  setValue:(node,value)=>values.set(node,value),snapshotEntries:null,snapshotUidTarget:null,afterSnapshot:null,afterFill:null};
 const document={body:{innerText:'SYNTHETIC_PUBLIC_PAGE',parentElement:null},activeElement:null,
  querySelectorAll:selector=>selector===searchSelector?state.inputs:[],querySelector:selector=>selector===searchSelector?state.inputs[0]||null:null,
  elementFromPoint:()=>state.hit===undefined?state.inputs[0]||null:state.hit};
 Object.assign(client.sandbox,{document,HTMLInputElement:SyntheticInput,uidElements,getComputedStyle:node=>({display:node.style?.display||'block',visibility:node.style?.visibility||'visible',opacity:node.style?.opacity??'1'})});
 const callTool=client.callTool.bind(client);
 client.callTool=async(name,args={},timeoutMs=45000)=>{
  if(!['take_snapshot','fill','press_key'].includes(name))return callTool(name,args,timeoutMs);
  client.calls.push({name,args,timeoutMs});assert.equal(args.pageId,1);assert.equal(args.filePath,undefined);
  if(name==='take_snapshot'){
   const uid=`${++state.generation}_1`;uidElements.clear();uidElements.set(uid,state.snapshotUidTarget||state.input);state.lastUid=uid;
   const children=state.snapshotEntries?state.snapshotEntries(uid):[{id:uid,role:'searchbox',name:searchPlaceholder}];
   const snapshot={id:`${state.generation}_0`,role:'RootWebArea',name:'SYNTHETIC_PRIVATE_SNAPSHOT',children};
   state.afterSnapshot?.();return {structuredContent:{snapshot}};
  }
  if(name==='fill'){
   assert.equal(args.includeSnapshot,false);assert.ok(uidElements.has(args.uid));const node=uidElements.get(args.uid);
   nativeFills.push({uid:args.uid,value:args.value,node});values.set(node,args.value);document.activeElement=node;state.afterFill?.(node,args.value);return {structuredContent:{message:'Successfully filled out the element'}};
  }
  assert.equal(args.key,'Enter');assert.equal(args.includeSnapshot,false);keys.push(args.key);return {structuredContent:{message:'Successfully pressed key: Enter'}};
 };
 return {client,state,document,input};
}

test('search fills the latest snapshot UID natively and presses Enter only after same-node focus and value verification',async()=>{
 const {client,state,input,document}=searchFixture(),browser=await open(client),text="商品 'quoted' \\ literal ); globalThis.injected=true; //";
 await browser.fillSearch(searchSpec,text);assert.equal(input.value,text);assert.equal(document.activeElement,input);assert.equal(client.sandbox.injected,undefined);
 assert.deepEqual(state.nativeFills.map(({uid,value})=>({uid,value})),[{uid:state.lastUid,value:text}]);
 const fillIndex=client.calls.findIndex(call=>call.name==='fill'),snapshotIndex=client.calls.findIndex(call=>call.name==='take_snapshot');
 assert.ok(snapshotIndex>=0&&snapshotIndex<fillIndex);assert.ok(client.calls.slice(snapshotIndex+1,fillIndex).some(call=>call.name==='evaluate_script'&&call.args.args?.[0]===state.lastUid));
 assert.ok(client.calls.slice(fillIndex+1).some(call=>call.name==='evaluate_script'&&call.args.args?.[0]===state.lastUid));
 const beforeEnter=client.calls.length;await browser.pressSearchEnter();assert.deepEqual(state.keys,['Enter']);
 assert.equal(client.calls.at(-1).name,'press_key');assert.ok(client.calls.slice(beforeEnter,-1).some(call=>call.name==='evaluate_script'&&call.args.args?.[0]===state.lastUid));
 assert.ok(client.calls.filter(call=>['evaluate_script','take_snapshot','fill','press_key'].includes(call.name)).every(call=>call.args.pageId===1&&call.args.filePath===undefined));
 await assert.rejects(browser.pressSearchEnter());assert.deepEqual(state.keys,['Enter']);await browser.close();
});

test('search only accepts the fixed input contract and bounded nonblank control-free text',async()=>{
 const cases=[
  [{...searchSpec,selector:'input'},'商品'],[{...searchSpec,expectedPlaceholder:'其他输入框'},'商品'],
  [{...searchSpec,sourceUrl:`${url}&ps=DIFFERENT`},'商品'],[{...searchSpec,sourceUrl:'https://example.org/mall_page.html?mall_id=123'},'商品'],
  [{...searchSpec,sourceUrl:'https://mobile.yangkeduo.com/mall_page.html?ps=UNRESOLVED'},'商品'],
  [searchSpec,''],[searchSpec,'   '],[searchSpec,'\n商品'],[searchSpec,'商品\r'],[searchSpec,'商品\t'],[searchSpec,'商品\0'],[searchSpec,'商品\x7f'],[searchSpec,'x'.repeat(301)],[searchSpec,42],[searchSpec,null],
 ];
 for(const [spec,text] of cases){const {client,state}=searchFixture(),browser=await open(client);await assert.rejects(browser.fillSearch(spec,text));assert.equal(state.nativeFills.length,0);assert.equal(state.keys.length,0);await browser.close();}
 for(const text of ['a','商'.repeat(300)]){const {client,state}=searchFixture(),browser=await open(client);await browser.fillSearch(searchSpec,text);assert.equal(state.nativeFills.length,1);await browser.close();}
});

test('search refuses missing, duplicate, wrong-kind, wrong-placeholder and unusable DOM inputs before native fill',async()=>{
 const patches=[state=>{state.inputs=[];},state=>{state.inputs.push(state.makeInput());},
  state=>{state.input.type='password';},state=>{state.input.tagName='TEXTAREA';},state=>{state.input.placeholder='其他输入框';},
  state=>{state.input.disabled=true;},state=>{state.input.readOnly=true;},state=>{state.input.hidden=true;},state=>{state.input.isConnected=false;},
  state=>{state.parent.hidden=true;},state=>{state.parent.style.display='none';},state=>{state.parent.style.visibility='hidden';},state=>{state.parent.style.opacity='0';},
  state=>{state.input.attributes['aria-hidden']='true';},state=>{state.input.attributes['aria-disabled']='true';},state=>{state.parent.getAttribute=name=>name==='aria-hidden'?'true':null;},state=>{state.hit=state.makeInput();},
  state=>{state.input.rect={x:30,y:800,left:30,top:800,right:430,bottom:840,width:400,height:40};},
  state=>{state.input.rect={x:30,y:40,left:30,top:40,right:30,bottom:80,width:0,height:40};},
 ];
 for(const patch of patches){const {client,state}=searchFixture(),browser=await open(client);patch(state);await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await browser.close();}
});

test('search snapshot candidate must resolve to the exact unique DOM input, never just another similarly named node',async()=>{
 for(const role of ['searchbox','textbox']){
  const {client,state}=searchFixture(),browser=await open(client);state.snapshotEntries=uid=>[{id:uid,role,name:searchPlaceholder}];state.snapshotUidTarget=state.makeInput();
  await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await browser.close();
 }
 const {client,state}=searchFixture(),browser=await open(client);state.afterSnapshot=()=>{state.input.isConnected=false;state.inputs=[state.makeInput()];};
 await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await browser.close();
});

test('search snapshot name preference still needs one candidate and allows the sole unnamed textbox',async()=>{
 const accepted=[uid=>[{id:uid,role:'textbox',name:''}],uid=>[{id:'9_9',role:'textbox',name:'Other input'},{id:uid,role:'searchbox',name:searchPlaceholder}]];
 for(const entries of accepted){const {client,state}=searchFixture(),browser=await open(client);state.snapshotEntries=entries;await browser.fillSearch(searchSpec,'商品');assert.equal(state.nativeFills.length,1);await browser.close();}
 const rejected=[()=>[],uid=>[{id:uid,role:'button',name:searchPlaceholder}],uid=>[{id:uid,role:'searchbox',name:searchPlaceholder},{id:'9_9',role:'textbox',name:searchPlaceholder}],uid=>[{id:uid,role:'textbox',name:'Other 1'},{id:'9_9',role:'textbox',name:'Other 2'}]];
 for(const entries of rejected){const {client,state}=searchFixture(),browser=await open(client);state.snapshotEntries=entries;await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await browser.close();}
});

test('search rejects malformed, stale and oversized snapshot UID evidence before native input',async()=>{
 const entries=[()=>null,()=>[null],()=>[[]],()=>[{id:'not_a_uid',role:'searchbox',name:searchPlaceholder}],()=>[{uid:'1_1',role:'searchbox',name:searchPlaceholder}],()=>Array.from({length:20001},()=>({role:'StaticText'}))];
 for(const snapshotEntries of entries){const {client,state}=searchFixture(),browser=await open(client);state.snapshotEntries=snapshotEntries;await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await browser.close();}
 const {client,state}=searchFixture(),browser=await open(client);state.afterSnapshot=()=>state.uidElements.clear();
 await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await assert.rejects(browser.pressSearchEnter());assert.equal(state.keys.length,0);await browser.close();
});

test('search verifies the exact current typed storefront URL before fill and again before Enter',async()=>{
 const targets=[`${url}&ps=CHANGED`,'https://mobile.yangkeduo.com/mall_page.html?mall_id=456','https://mobile.yangkeduo.com/mall_page.html?mall_sn=123','https://mobile.yangkeduo.com/goods.html?goods_id=123','https://example.org/mall_page.html?mall_id=123'];
 for(const target of targets){
  const {client,state}=searchFixture(),browser=await open(client);Object.assign(client.sandbox.location,{href:target,origin:new URL(target).origin});
  await assert.rejects(browser.fillSearch(searchSpec,'商品'));assert.equal(state.nativeFills.length,0);await browser.close();
  const second=searchFixture(),other=await open(second.client);await other.fillSearch(searchSpec,'商品');Object.assign(second.client.sandbox.location,{href:target,origin:new URL(target).origin});
  await assert.rejects(other.pressSearchEnter());assert.equal(second.state.keys.length,0);await other.close();
 }
});

test('search refuses Enter when fill completion no longer proves node identity, value or focus',async()=>{
 const changes=[({state})=>{state.setValue(state.input,'OTHER');},({document})=>{document.activeElement=null;},({state})=>{state.input.isConnected=false;state.inputs=[state.makeInput()];}];
 for(const change of changes){const fixture=searchFixture(),browser=await open(fixture.client);fixture.state.afterFill=()=>change(fixture);await assert.rejects(browser.fillSearch(searchSpec,'商品'));await assert.rejects(browser.pressSearchEnter());assert.equal(fixture.state.nativeFills.length,1);assert.equal(fixture.state.keys.length,0);await browser.close();}
});

test('search rechecks original node, value, focus and hit target immediately before consuming Enter proof',async()=>{
 const changes=[({state})=>{state.setValue(state.input,'OTHER');},({document})=>{document.activeElement=null;},({state})=>{state.inputs=[state.makeInput()];},({state})=>{state.hit=state.makeInput();},({state})=>{state.input.disabled=true;}];
 for(const change of changes){const fixture=searchFixture(),browser=await open(fixture.client);await browser.fillSearch(searchSpec,'商品');change(fixture);await assert.rejects(browser.pressSearchEnter());assert.equal(fixture.state.keys.length,0);await assert.rejects(browser.pressSearchEnter());assert.equal(fixture.state.keys.length,0);await browser.close();}
});

test('search cannot press without fill proof and a new failed fill invalidates the previous proof',async()=>{
 const {client,state}=searchFixture(),browser=await open(client);await assert.rejects(browser.pressSearchEnter());assert.equal(state.keys.length,0);
 await browser.fillSearch(searchSpec,'商品');await assert.rejects(browser.fillSearch(searchSpec,''));await assert.rejects(browser.pressSearchEnter());assert.equal(state.nativeFills.length,1);assert.equal(state.keys.length,0);await browser.close();
});

test('search Enter accepts no caller-supplied key or arguments and consumes proof on argument rejection',async()=>{
 for(const argument of ['Enter','Control+L',{key:'Enter'},undefined]){
  const {client,state}=searchFixture(),browser=await open(client);await browser.fillSearch(searchSpec,'商品');
  await assert.rejects(browser.pressSearchEnter(argument));await assert.rejects(browser.pressSearchEnter());assert.equal(state.keys.length,0);await browser.close();
 }
});

test('search takes a fresh snapshot for each fill and only the most recent native value can be submitted',async()=>{
 const {client,state}=searchFixture(),browser=await open(client);await browser.fillSearch(searchSpec,'FIRST');const first=state.lastUid;
 await browser.fillSearch(searchSpec,'SECOND');assert.notEqual(state.lastUid,first);assert.equal(state.generation,2);assert.deepEqual(state.nativeFills.map(fill=>fill.value),['FIRST','SECOND']);
 await browser.pressSearchEnter();assert.equal(state.keys.length,1);assert.equal(client.calls.filter(call=>call.name==='evaluate_script').at(-1).args.args[0],state.lastUid);await browser.close();
});

test('navigation, back, click, scroll and close invalidate pending search submission proof',async()=>{
 const operations=[browser=>browser.goto(url),browser=>browser.back(),browser=>browser.click({x:300,y:400}),browser=>browser.scroll([200,300],'down',1),browser=>browser.close()];
 for(const operation of operations){const {client,state}=searchFixture(),browser=await open(client);await browser.fillSearch(searchSpec,'商品');await operation(browser);await assert.rejects(browser.pressSearchEnter());assert.equal(state.keys.length,0);await browser.close();}
});

test('search transport timeout stops exactly once and redacts snapshot or input details from failures',async()=>{
 for(const failedTool of ['take_snapshot','fill','press_key']){
  const {client,state}=searchFixture(),browser=await open(client),callTool=client.callTool.bind(client);let attempts=0;
  client.callTool=async(name,args,timeoutMs)=>{if(name===failedTool){attempts++;const error=new ChromeMcpError('connection_timeout');error.message='SYNTHETIC_PRIVATE_SNAPSHOT SECRET_QUERY';throw error;}return callTool(name,args,timeoutMs);};
  if(failedTool==='press_key')await browser.fillSearch(searchSpec,'SECRET_QUERY');
  await assert.rejects(failedTool==='press_key'?browser.pressSearchEnter():browser.fillSearch(searchSpec,'SECRET_QUERY'),error=>{
   assert.equal(error.reason,'connection_required');assert.equal(error.connection_detail,'connection_timeout');assert.equal(error.connection_diagnostics.tool,failedTool);assert.doesNotMatch(JSON.stringify(error)+error.message,/SYNTHETIC_PRIVATE|SECRET_QUERY/);return true;
  });
  await assert.rejects(browser.pressSearchEnter());await assert.rejects(browser.fillSearch(searchSpec,'ANOTHER_QUERY'));assert.equal(attempts,1);assert.equal(state.keys.length,0);await browser.close();
 }
});

test('explicit full-shop fresh ownership never selects or navigates the existing typed user page',async()=>{
 const client=fakeBrowser([{id:1,url,selected:true}]);client.persistent=true;
 const header={innerText:stoppedOwned.shopName,parentElement:null,getBoundingClientRect:()=>({width:100,height:20}),getAttribute:()=>null};
 client.sandbox.document={body:{innerText:stoppedOwned.shopName+' 正在加载中...'},querySelectorAll:()=>[header]};client.sandbox.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
 const browser=await createBrowserAdapter(client,project,{entryUrl:url,verifiedStorefrontUrl:url,freshOwnedPage:true,sleep:async()=>{}});
 const selection=browser.executionEvidence.pageSelection;assert.equal(selection.freshOwnedPageRequested,true);assert.equal(selection.strategy,'fresh_owned_storefront');assert.equal(selection.candidateCount,1);assert.equal(selection.qualifiedCount,0);assert.equal(selection.selectedPageId,null);assert.equal(selection.decision,'fresh_required');assert.equal(selection.selectionReason,'fresh_owned_requested');
 assert.equal(browser.tab.id,null);await browser.goto(url);assert.equal(browser.tab.id,9);
 assert(!client.calls.some(call=>call.name==='select_page'||call.name==='navigate_page'));assert.equal(client.calls.filter(call=>call.name==='new_page').length,1);
 assert.deepEqual(await browser.close(false,{stopOwnedPage:stoppedOwned}),{status:'closed',reason:'sealed_storefront_load_timeout',page_id:9});
 assert.deepEqual(client.calls.filter(call=>call.name==='close_page').map(call=>call.args.pageId),[9]);assert(!client.calls.some(call=>/emulat|cookie|storage/i.test(call.name)));
});
test('explicit false retains original typed storefront reuse and never acquires the user page',async()=>{
 const client=fakeBrowser(),browser=await createBrowserAdapter(client,project,{entryUrl:url,verifiedStorefrontUrl:url,freshOwnedPage:false,sleep:async()=>{}});
 assert.equal(browser.tab.id,1);assert.equal(browser.executionEvidence.pageSelection.freshOwnedPageRequested,false);assert.equal(browser.executionEvidence.pageSelection.decision,'reused');
 await browser.close(true);assert(!client.calls.some(call=>call.name==='new_page'||call.name==='close_page'));
});
test('fresh ownership rejects illegal types, unknown scope, original-card probe or typed conflicts before Chrome calls',async()=>{
 for(const options of [
  ...[null,1,'true',{},[]].map(value=>({entryUrl:url,verifiedStorefrontUrl:url,freshOwnedPage:value})),
  {entryUrl:url,freshOwnedPage:true},{verifiedStorefrontUrl:url,freshOwnedPage:true},
  {entryUrl:url,verifiedStorefrontUrl:url.replace('123','456'),freshOwnedPage:true},
  {entryUrl:'https://mobile.yangkeduo.com/goods.html?goods_id=123',verifiedStorefrontUrl:url,freshOwnedPage:true},
  {entryUrl:opaqueShare,verifiedStorefrontUrl:url,publicProbe:true,freshOwnedPage:true},
  {entryUrl:url,verifiedStorefrontUrl:url,verifiedOriginalCard:{title:'card',image:'image',shopName:'shop'},freshOwnedPage:true},
  {entryUrl:'https://mobile.yangkeduo.com/mall_page.html?unknown=123',verifiedStorefrontUrl:url,freshOwnedPage:true}
 ]){const client=fakeBrowser();await assert.rejects(createBrowserAdapter(client,project,{...options,sleep:async()=>{}}),error=>error.reason==='browser_operation_failed');assert.deepEqual(client.calls,[]);}
});
test('fresh owned share entry binds the verified canonical and preserves original normal context',async()=>{
 const client=shareRedirectClient(url),browser=await createBrowserAdapter(client,project,{entryUrl:opaqueShare,verifiedStorefrontUrl:url,freshOwnedPage:true,sleep:async()=>{}});
 await browser.goto(opaqueShare);assert.equal(browser.tab.id,9);assert.equal(await browser.evaluate(()=>location.href),url);assert.equal(client.calls.filter(call=>call.name==='new_page').length,1);assert(!client.calls.some(call=>call.name==='select_page'||call.name==='navigate_page'));await browser.close(false);
});

function measuredV3Fixture(options={}){
 const fixture=measuredV2Fixture(options),q=fixture.command.frontierRecovery;
 fixture.previous={scrollTop:fixture.command.fromScrollTop,viewportHeight:fixture.command.viewportHeight,viewportWidth:q.viewportWidth,scrollHeight:fixture.root.scrollHeight,readCoverageBottom:q.readCoverageBottom,frontierLoadingRegion:q.region};
 fixture.command.frontierRecovery=v3RecoveryRequest(fixture.previous,q.shopName);return fixture;
}
test('v3 measures the same native exit/return geometry with an exact independent policy receipt',async()=>{
 const {client,absolute,root,command,previous}=measuredV3Fixture(),browser=await open(client);
 const receipt=await browser.scroll([200,300],'down',996/1078,command),evidence={from:1000,requestedPixels:996};
 assert.equal(absolute.length,2);assert.equal(root.scrollTop,1070);assert.equal(receipt.frontierRecovery.policy,FRONTIER_V3);
 assert.equal(receipt.frontierRecovery.settleFrames,2);assert.equal(receipt.frontierRecovery.settleMs,32);assert.equal(receipt.frontierRecovery.loadingOutside.viewportTop,1082);
 assert.equal(client.calls.filter(c=>c.name==='evaluate_script').at(-1).timeoutMs,3000);
 assert.equal(validV3RecoveryReceipt(receipt,evidence,previous,command.frontierRecovery),true);
 assert.equal(validV2RecoveryReceipt(receipt,evidence,previous,command.frontierRecovery),false);
 assert.deepEqual(v2RecoveryRequest(previous,command.frontierRecovery.shopName),{...command.frontierRecovery,policy:FRONTIER_V2});
 await browser.close();
});
test('v2 receipt and v3 request cannot be mixed or upgraded by a validator',async()=>{
 const {client,command}=measuredV2Fixture(),browser=await open(client),q=command.frontierRecovery;
 const previous={scrollTop:1000,viewportHeight:1078,viewportWidth:q.viewportWidth,scrollHeight:2148,readCoverageBottom:q.readCoverageBottom,frontierLoadingRegion:q.region};
 const receipt=await browser.scroll([200,300],'down',996/1078,command),evidence={from:1000,requestedPixels:996},v3=v3RecoveryRequest(previous,q.shopName);
 assert.equal(validV2RecoveryReceipt(receipt,evidence,previous,q),true);assert.equal(validV3RecoveryReceipt(receipt,evidence,previous,v3),false);
 assert.equal(validV2RecoveryReceipt(receipt,evidence,previous,v3),false);
 const relabeled=structuredClone(receipt);relabeled.frontierRecovery.policy=FRONTIER_V3;
 assert.equal(validV3RecoveryReceipt(relabeled,evidence,previous,q),false);assert.equal(validV2RecoveryReceipt(relabeled,evidence,previous,q),false);
 await browser.close();
});
test('v3 exact geometry rejects an unknown, changed, nested or replaced loading region',async()=>{
 for(const options of [{ambiguous:true},{change:({row})=>{row.top+=3;}},{change:({client})=>{client.sandbox.window.innerWidth++;}},{change:({client})=>{client.sandbox.location.href=url.replace('123','456');}},
  {changeReturn:({body,row,leaf,E})=>{const other=new E(row.textContent,row.top,row.height);body.children=body.children.filter(e=>e!==row);other.append(leaf);body.append(other);}}]){
  const {client,command}=measuredV3Fixture(options),browser=await open(client);
  await assert.rejects(browser.scroll([200,300],'down',996/1078,command),e=>e.reason==='browser_operation_failed');await assert.rejects(browser.evaluate(()=>1));await browser.close();
 }
 const {client,command,absolute}=measuredV3Fixture();client.sandbox.getComputedStyle=e=>{if(e.textContent==='正在加载中...')e.scrollHeight=e.clientHeight+10;return {display:'block',visibility:'visible',opacity:'1',overflowY:e.textContent==='正在加载中...'?'auto':'visible'};};
 const browser=await open(client);await assert.rejects(browser.scroll([200,300],'down',996/1078,command));assert.equal(absolute.length,0);await browser.close();
});
test('v3 does not relax the original native start tolerance after a loading footer shrinks',async()=>{
 for(const shift of [-3,-68,3]){
  const {client,command,root,absolute}=measuredV3Fixture();root.scrollTop+=shift;const browser=await open(client);
  await assert.rejects(browser.scroll([200,300],'down',996/1078,command),e=>e.reason==='browser_operation_failed');assert.equal(absolute.length,0);await browser.close();
 }
});
test('v3 rejects malformed command metadata before any page operation',async()=>{
 for(const change of [q=>q.upPixels=1000,q=>q.extra=true,q=>q.region.documentTop+=3,q=>q.viewportWidth='1280',q=>q.policy='bounded_frontier_reentry_v4',q=>delete q.region]){
  const {client,command,absolute}=measuredV3Fixture(),browser=await open(client),before=client.calls.length;change(command.frontierRecovery);
  await assert.rejects(browser.scroll([200,300],'down',996/1078,command),e=>e.reason==='browser_operation_failed');assert.equal(client.calls.length,before);assert.equal(absolute.length,0);await browser.close();
 }
});
test('v3 accepts the bounded 200ms fallback when native animation frames never arrive',async()=>{
 const {client,command}=measuredV3Fixture();let elapsed=0;client.sandbox.performance={now:()=>elapsed};client.sandbox.requestAnimationFrame=()=>0;client.sandbox.setTimeout=(fn,ms)=>{assert.equal(ms,200);elapsed+=ms;fn();};
 const browser=await open(client),receipt=await browser.scroll([200,300],'down',996/1078,command);
 assert.equal(receipt.frontierRecovery.settleFrames,0);assert.equal(receipt.frontierRecovery.settleMs,200);await browser.close();
});
test('v3 rejects fabricated exit, return, settle or policy receipts and freezes subsequent work',async()=>{
 for(const mutate of [r=>r.frontierRecovery.policy=FRONTIER_V2,r=>r.frontierRecovery.extra=true,r=>r.frontierRecovery.loadingOutside.viewportTop=1078,r=>r.frontierRecovery.loadingReturned.documentTop+=3,
  r=>r.frontierRecovery.settleFrames=3,r=>{r.frontierRecovery.settleFrames=1;r.frontierRecovery.settleMs=20;},r=>r.frontierRecovery.returnObservedScrollTop++]){
  const {client,command}=measuredV3Fixture(),original=client.callTool;client.callTool=async(name,args,timeout)=>{const out=await original(name,args,timeout);if(name==='evaluate_script'){const value=scriptResult(out);if(value?.frontierRecovery){mutate(value);return result(value);}}return out;};
  const browser=await open(client);await assert.rejects(browser.scroll([200,300],'down',996/1078,command),e=>e.reason==='browser_operation_failed');await assert.rejects(browser.evaluate(()=>1));await browser.close();
 }
});
test('all four precisely allowlisted sealed shop stops close only a healthy verified owned page',async()=>{
 for(const reason of ['storefront_load_timeout','scroll_failed','three_frontier_reads_without_ready_progress','four_frontier_reads_without_ready_progress']){
  const {client,browser}=await stoppedPageFixture(),before=client.calls.length,proof={...stoppedOwned,reason},old=structuredClone(proof);
  assert.deepEqual(await browser.close(false,{stopOwnedPage:proof}),{status:'closed',reason:'sealed_'+reason,page_id:9});assert.deepEqual(proof,old);
  assert.deepEqual(client.calls.slice(before).map(x=>x.name),['evaluate_script','close_page']);assert(client.calls.slice(before).every(x=>x.args.dialogAction===undefined));
 }
});
test('similar, unknown and nonpartial stop reasons do not borrow the whitelist',async()=>{
 for(const reason of ['five_frontier_reads_without_ready_progress','three_frontier_reads_without_ready_progress_extra','scroll_failed_retry','browser_operation_failed','max_cards_reached','operator_cancelled_local_job']){
  const {client,browser}=await stoppedPageFixture(),before=client.calls.length;
  assert.equal((await browser.close(false,{stopOwnedPage:{...stoppedOwned,reason}})).status,'retained');assert.equal(client.calls.length,before);assert(!client.calls.some(x=>x.name==='close_page'));
 }
});
test('a real failed browser operation remains poisoned despite an allowlisted logical stop',async()=>{
 const {client,browser}=await stoppedPageFixture(),original=client.callTool;client.callTool=async(name,...args)=>{if(name==='evaluate_script')throw new ChromeMcpError('browser_tool_failed');return original(name,...args);};
 await assert.rejects(browser.evaluate(()=>1));const before=client.calls.length;
 assert.deepEqual(await browser.close(false,{stopOwnedPage:{...stoppedOwned,reason:'scroll_failed'}}),{status:'retained',reason:'connection_unconfirmed'});assert.equal(client.calls.length,before);assert(!client.calls.some(x=>x.name==='close_page'));
});
test('an in-flight operation prevents a cleanup probe and page close, without reconnect or retry',async()=>{
 const {client,browser}=await stoppedPageFixture(),original=client.callTool;let release;client.callTool=async(name,...args)=>{if(name==='evaluate_script')await new Promise(resolve=>release=resolve);return original(name,...args);};
 const pending=browser.evaluate(()=>1),before=client.calls.length;
 assert.deepEqual(await browser.close(false,{stopOwnedPage:stoppedOwned}),{status:'retained',reason:'connection_unconfirmed'});assert.equal(client.calls.length,before);assert.equal(client.closed,1);
 release();assert.equal(await pending,1);assert(!client.calls.some(x=>x.name==='close_page'));await assert.rejects(browser.evaluate(()=>2));
});
test('starting cleanup prevents new public operations from interleaving with its same-page probe',async()=>{
 const {client,browser}=await stoppedPageFixture(),original=client.callTool;let release;client.callTool=async(name,...args)=>{if(name==='evaluate_script')await new Promise(resolve=>release=resolve);return original(name,...args);};
 const pending=browser.close(false,{stopOwnedPage:stoppedOwned}),before=client.calls.length;await assert.rejects(browser.evaluate(()=>1));assert.equal(client.calls.length,before);
 release();assert.deepEqual(await pending,{status:'closed',reason:'sealed_storefront_load_timeout',page_id:9});assert.equal(client.calls.filter(x=>x.name==='close_page').length,1);
});
