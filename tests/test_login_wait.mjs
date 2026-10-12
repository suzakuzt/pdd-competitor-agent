import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {createBrowserAdapter} from '../scripts/local_browser.mjs';

const store='https://mobile.yangkeduo.com/mall_page.html?mall_id=123';
const otherStore='https://mobile.yangkeduo.com/mall_page.html?mall_id=456';
const share='https://mobile.yangkeduo.com/mall_page.html?ps=SYNTHETIC_SHARE';
const login='https://mobile.yangkeduo.com/login.html?return_token=SYNTHETIC_PRIVATE_LOGIN';
const project='C:/SYNTHETIC_ONLY';
const envelope=value=>({structuredContent:{message:'Script ran on page and returned:\n```json\n'+JSON.stringify(value)+'\n```'}});

function fixture({existing=false,destination=login,text='请先登录',timeoutMs,pollMs,onSleep,onRead}={}){
 const calls=[],returned=[],progress=[],sleeps=[];
 let clock=0,cancelled=false,closed=0,pages=existing?[{id:7,url:store,selected:true}]:[];
 const location={href:existing?store:'about:blank',origin:existing?'https://mobile.yangkeduo.com':'null'};
 const body={innerText:text};
 const document={body,querySelector(){assert.fail('login waiting must not inspect QR/input/image elements');},querySelectorAll(){assert.fail('login waiting must not inspect QR/input/image elements');}};
 const sandbox={URL,location,document};
 Object.defineProperty(document,'cookie',{get(){assert.fail('login waiting must not read credentials');}});
 for(const name of ['localStorage','sessionStorage'])Object.defineProperty(sandbox,name,{get(){assert.fail('login waiting must not read storage');}});
 const state={calls,returned,progress,sleeps,location,body,setClock:value=>{clock=value;},get clock(){return clock;},cancel:()=>{cancelled=true;},
  move(url,newText='本店商品'){location.href=url;location.origin=new URL(url).origin;body.innerText=newText;},get closed(){return closed;}};
 const client={
  async close(){closed++;},
  async callTool(name,args){
   calls.push({name,args});
   if(name==='list_pages'||name==='select_page')return {structuredContent:{pages}};
   if(name==='new_page'){assert.equal(existing,false);pages=[{id:9,url:destination,selected:true}];state.move(destination,text);return {structuredContent:{pages}};}
   if(name==='navigate_page'){assert.equal(args.type,'url');state.move(destination,text);return {structuredContent:{message:'Successfully navigated'}};}
   assert.equal(name,'evaluate_script','waiting uses only page-scoped DOM boolean/address reads');
   assert.equal(args.pageId,existing?7:9);assert.equal(args.waitForStableDom,false);
   onRead?.(state,args);
   const value=await vm.runInNewContext('('+args.function+')',sandbox)();returned.push(value);return envelope(value);
  },
 };
 const loginWait={cancelled:async()=>cancelled,progress:async value=>{progress.push(value);},now:()=>clock,
  sleep:async ms=>{sleeps.push(ms);clock+=ms;await onSleep?.(state,ms);},...(timeoutMs===undefined?{}:{timeoutMs}),...(pollMs===undefined?{}:{pollMs})};
 state.open=options=>createBrowserAdapter(client,project,{entryUrl:share,verifiedStorefrontUrl:store,sleep:async()=>{},loginWait,...options});
 return state;
}

test('explicit task waits past ten seconds on the one bound page and continues after login without navigation or credential output',async()=>{
 const state=fixture({onSleep:state=>{if(state.clock>=12000)state.move(store);}}),browser=await state.open();
 await browser.goto(share);
 assert.equal(browser.tab.id,9);assert.equal(state.clock,12000);
 assert.deepEqual(state.progress.map(item=>item.login_wait_seconds),Array.from({length:12},(_,i)=>i));
 assert.ok(state.progress.every(item=>item.stage==='waiting_login'&&item.phase==='等待扫码登录，登录成功后将自动继续采集'&&item.login_timeout_seconds===600));
 assert.equal(state.calls.filter(call=>call.name==='new_page').length,1);
 assert.ok(!state.calls.some(call=>['navigate_page','take_snapshot','take_screenshot','close_page'].includes(call.name)));
 assert.equal(state.closed,0);assert.doesNotMatch(JSON.stringify(state.returned)+JSON.stringify(state.progress),/SYNTHETIC_PRIVATE_LOGIN|请先登录/);
 const progressCount=state.progress.length,sleepCount=state.sleeps.length;
 await browser.waitForLogin();await browser.waitForLogin();
 assert.equal(state.progress.length,progressCount);assert.equal(state.sleeps.length,sleepCount);
 await browser.close();assert.equal(state.closed,1);
});

test('normal storefront navigation and subsequent checks never enter the login wait',async()=>{
 const state=fixture({destination:store,text:'本店商品'}),browser=await state.open();
 await browser.goto(share);await browser.waitForLogin();
 assert.deepEqual(state.progress,[]);assert.deepEqual(state.sleeps,[]);await browser.close();
});

test('an initial DOM login overlay is awaited without navigating an already bound storefront',async()=>{
 const state=fixture({existing:true,onSleep:state=>{if(state.clock>=11000)state.body.innerText='本店商品';}}),browser=await state.open();
 await browser.waitForLogin();assert.equal(state.clock,11000);assert.equal(browser.tab.id,7);
 assert.ok(!state.calls.some(call=>['navigate_page','new_page'].includes(call.name)));await browser.close();
});

test('cancellation stops after at most one second even with a long poll, retains login page and cannot trigger a new wait',async()=>{
 const state=fixture({pollMs:5000,onSleep:state=>state.cancel()}),browser=await state.open();let failure;
 await assert.rejects(browser.goto(share),error=>{failure=error;return error.status==='cancelled'&&error.reason==='operator_cancelled';});
 assert.equal(state.clock,1000);assert.equal(browser.tab.id,9);assert.deepEqual(state.sleeps,[1000]);
 const callCount=state.calls.length;
 await assert.rejects(browser.waitForLogin(),error=>error===failure);
 assert.deepEqual(await browser.screenshot('C:/SYNTHETIC_ONLY/stopped.jpg'),{saved:false,reason:'connection_required'});
 assert.equal(state.calls.length,callCount);await browser.close(true);assert.ok(!state.calls.some(call=>call.name==='close_page'));
});

test('cancellation already requested makes no login DOM read or progress event',async()=>{
 const state=fixture({existing:true}),browser=await state.open();state.cancel();const before=state.calls.length;
 await assert.rejects(browser.waitForLogin(),error=>error.status==='cancelled');
 assert.equal(state.calls.length,before);assert.deepEqual(state.progress,[]);await browser.close();
});

test('default ten-minute budget times out with a retryable needs_login result and preserves the login tab',async()=>{
 const state=fixture(),browser=await state.open();let failure;
 await assert.rejects(browser.goto(share),error=>{failure=error;return error.status==='needs_login'&&error.reason==='login_wait_timeout'&&/重新点击开始采集/.test(error.message);});
 assert.equal(state.clock,600000);assert.equal(state.progress.at(-1).login_wait_seconds,600);assert.equal(state.progress.at(-1).login_timeout_seconds,600);
 assert.equal(browser.tab.id,9);const before=state.calls.length;
 await assert.rejects(browser.waitForLogin(),error=>error===failure);assert.equal(state.calls.length,before);
 await browser.close(true);assert.ok(!state.calls.some(call=>call.name==='close_page'));
});

test('re-entering login during the same preflight shares the original deadline instead of renewing it',async()=>{
 const state=fixture({existing:true,timeoutMs:10000,onSleep:state=>{if(state.clock===4000)state.body.innerText='本店商品';}}),browser=await state.open();
 await browser.waitForLogin();assert.equal(state.clock,4000);
 state.setClock(7000);state.body.innerText='请先登录';
 await assert.rejects(browser.waitForLogin(),error=>error.reason==='login_wait_timeout');
 assert.equal(state.clock,10000);assert.deepEqual(state.progress.map(item=>item.login_wait_seconds),[0,1,2,3,7,8,9,10]);await browser.close();
});

test('concurrent calls share one in-flight wait and do not duplicate polling or progress',async()=>{
 let resume,entered;const sleeping=new Promise(resolve=>{entered=resolve;});
 const state=fixture({existing:true,onSleep:async()=>{entered();await new Promise(resolve=>{resume=resolve;});}}),browser=await state.open();
 const first=browser.waitForLogin();await sleeping;const second=browser.waitForLogin();
 assert.equal(state.progress.length,1);assert.equal(state.sleeps.length,1);
 state.body.innerText='本店商品';resume();await Promise.all([first,second]);
 assert.equal(state.progress.length,1);assert.equal(state.sleeps.length,1);await browser.close();
});

test('login completion refuses another typed shop, identity kind, goods page or foreign origin',async()=>{
 for(const destination of [otherStore,'https://mobile.yangkeduo.com/mall_page.html?mall_sn=123','https://mobile.yangkeduo.com/goods.html?goods_id=123','https://example.org/private']){
  const state=fixture({onSleep:state=>state.move(destination)}),browser=await state.open();
  await assert.rejects(browser.goto(share),error=>error.status==='manual_review'&&error.reason==='browser_operation_failed');
  assert.equal(state.sleeps.length,1);await browser.close();assert.ok(!state.calls.some(call=>call.name==='close_page'));
 }
});

test('foreign-origin login pages are rejected before DOM text is read',async()=>{
 const state=fixture({existing:true}),browser=await state.open();state.move('https://example.org/login.html');
 Object.defineProperty(state.body,'innerText',{get(){assert.fail('foreign DOM must never be read');}});
 await assert.rejects(browser.waitForLogin(),error=>error.reason==='browser_operation_failed');assert.deepEqual(state.progress,[]);await browser.close();
});

test('challenge text on either a login page or after login stops without retrying or screenshots',async()=>{
 for(const afterLogin of [false,true]){
  const state=fixture({text:afterLogin?'请先登录':'请先登录 安全验证',onSleep:state=>state.move(store,'请完成安全验证')}),browser=await state.open();
  await assert.rejects(browser.goto(share),error=>error.status==='manual_review'&&error.reason==='access_restricted');
  assert.equal(state.sleeps.length,afterLogin?1:0);await browser.close();
 }
});

test('public opaque entry resolution binds later login recovery to the same resolved typed shop',async()=>{
 const state=fixture({onSleep:state=>state.move(store)}),browser=await state.open({verifiedStorefrontUrl:undefined,publicProbe:true});
 await browser.goto(share);state.move(otherStore,'请先登录');
 await assert.rejects(browser.waitForLogin(),error=>error.reason==='browser_operation_failed');await browser.close();
});

test('without loginWait opt-in the legacy short wait remains and manual wait cannot silently enable recovery',async()=>{
 const state=fixture(),browser=await state.open({loginWait:undefined});
 await assert.rejects(browser.goto(share),error=>error.status==='needs_login'&&error.reason==='login_required');
 assert.deepEqual(state.progress,[]);assert.deepEqual(state.sleeps,[]);await browser.close();
 const normal=fixture({existing:true}),other=await normal.open({loginWait:undefined});const before=normal.calls.length;
 await assert.rejects(other.waitForLogin(),error=>error.reason==='login_required');assert.equal(normal.calls.length,before);await other.close();
});
