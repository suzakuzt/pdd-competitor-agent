// Caller pacing only. These public DOM hints never prove a complete capture.
import {performance} from 'node:perf_hooks';
import {checkPageGuard,ReviewError,delay} from './local_browser.mjs';
import {verifyStoreIdentity} from './local_storefront.mjs';

export function readFrontierHint({shopName}){
 const list=document.querySelector('.waterfall-list-container_egohG8wQ'),y=document.scrollingElement.scrollTop;
 // These caches belong to this synchronous hint only. Shared list/body
 // ancestors and repeated marker/tab checks must not re-read style or layout
 // thousands of times; the next RPC takes an entirely fresh public DOM read.
 const rects=new WeakMap(),styles=new WeakMap(),ancestry=new WeakMap(),visibility=new WeakMap();
 const rect=e=>{if(!rects.has(e))rects.set(e,e.getBoundingClientRect());return rects.get(e);};
 const style=e=>{if(!styles.has(e)){const s=getComputedStyle(e);styles.set(e,{display:s.display,visibility:s.visibility,opacity:s.opacity});}return styles.get(e);};
 const ancestorsVisible=e=>{
  const path=[];let visible=true;
  for(let p=e;p;p=p.parentElement){
   if(ancestry.has(p)){visible=ancestry.get(p);break;}
   const s=style(p);
   if(p.hidden||p.getAttribute('aria-hidden')==='true'||s.display==='none'||s.visibility==='hidden'||s.visibility==='collapse'||Number(s.opacity)===0){ancestry.set(p,false);visible=false;break;}
   path.push(p);
  }
  for(const p of path)ancestry.set(p,visible);return visible;
 };
 const nonhidden=e=>{
  if(visibility.has(e))return visibility.get(e);
  const r=rect(e),visible=r.width>0&&r.height>0&&ancestorsVisible(e)&&
   (typeof e.checkVisibility==='function'?e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}):true);
  visibility.set(e,visible);return visible;
 };
 const listTop=list?rect(list).top+y:Infinity;
 const loading=/^(?:正在加载中|正在加载|加载中)[.…\s]*$/;
 const leaves=[...document.querySelectorAll('div,p,span')].filter(e=>{
  if(e.children.length!==0)return false;const text=e.textContent.trim();
  return (text==='本店暂无更多商品'||text==='其他店铺的精选推荐'||loading.test(text))&&nonhidden(e);
 });
 const points=label=>leaves.filter(e=>e.textContent.trim()===label&&rect(e).top+y>=listTop);
 const recommendations=points('其他店铺的精选推荐');
 const recommendationTop=recommendations.length?Math.min(...recommendations.map(e=>rect(e).top+y)):Infinity;
 const boundaries=points('本店暂无更多商品').filter(e=>rect(e).top+y<=recommendationTop);
 const cutoff=Math.min(recommendationTop,...boundaries.map(e=>rect(e).top+y));
 const nodes=[...list?.querySelectorAll('.goodsItem_R1ok0MpS')||[]].filter(e=>nonhidden(e)&&rect(e).top+y<cutoff);
 const ready=nodes.filter(e=>{
  const title=e.querySelector('.goodsName_dT8mZSNd')?.textContent.trim()||'';
  const image=e.querySelector('.goodsImage_fU27dxbk img');
  let imageReady=false;try{imageReady=['http:','https:'].includes(new URL(image?.getAttribute('data-src')||image?.getAttribute('src'),location.href).protocol)&&!!(image?.getAttribute('data-src')||image?.getAttribute('src'));}catch{}
  const prices=[...e.querySelectorAll('.priceDesc_Rt9mZDhD,.priceIcon_vjoyxmSd,.price_af78GRrq,.fraction_EQGvgNnL')];
  return !!title&&!/^(?:加载中|正在加载|商品加载中|loading)[.…\s]*$/i.test(title)&&imageReady&&(!prices.length||prices.map(p=>p.textContent).join('').trim())&&e.getAttribute('aria-busy')!=='true';
 }).length;
 const tabs=[...document.querySelectorAll('button,a,[role="button"],[role="tab"],li,div,span')].filter(e=>e.textContent.trim()==='上新'&&nonhidden(e));
 const latest=tabs.find(e=>!tabs.some(child=>child!==e&&e.contains(child)));
 const selected=e=>e&&(e.getAttribute('aria-selected')==='true'||/(?:^|\s|_)current(?:\s|_|$)|(?:^|\s|_)active(?:\s|_|$)/i.test(e.className||''));
 const visible=e=>{const r=rect(e);return r.bottom>0&&r.top<innerHeight;};
 const text=document.body.innerText;
 return {url:location.href,text:text.slice(0,16000),shopVerified:text.includes(shopName),listPresent:!!list,latestSelected:!!(selected(latest)||selected(latest?.parentElement)),
  login:/login\.html|login\.yangkeduo|请先登录|登录后查看|验证码登录|短信登录|手机号码登录/.test(location.href+' '+text),challenge:/滑动.*验证|请完成.*验证|安全验证|访问受限|操作过于频繁/.test(text),
  cards:ready,pending:nodes.length-ready,endVisible:boundaries.some(visible),
  loadingVisible:leaves.some(e=>rect(e).top+y>=listTop&&visible(e)&&loading.test(e.textContent.trim()))};
}

export function shouldRecoverLateFrontier(current){
 const recovery=current?.progress?.frontierRecovery;
 return current?.options?.frontierRecoveryPolicy==='bounded_frontier_reentry_v3'&&['ready','running'].includes(current.phase)&&
  current.progress?.noProgressReads===2&&recovery?.policy==='bounded_frontier_reentry_v3'&&recovery.available===true&&recovery.used===false;
}

export function createFrontierWaiter(browser,{shopName,sourceUrl,cancelled=async()=>false,progress=async()=>{},record=async()=>{},
 now=()=>performance.now(),sleep=delay}={}){
 // These limits bound additional pacing, including probe/progress I/O. A probe
 // has its own <=3s transport timeout; no dangling Promise.race or refresh.
 const frontierLimit=30000,totalLimit=120000,readLimit=15000,probeLimit=3000;
 let frontierUsed=0,totalUsed=0,lastRead=0;
 const status=()=>({frontier_wait_ms:Math.round(frontierUsed),total_wait_ms:Math.round(totalUsed),frontier_limit_ms:frontierLimit,total_limit_ms:totalLimit});
 async function wait(current){
  const reads=current.progress?.noProgressReads;
  if(!['ready','running'].includes(current.phase)||!Number.isSafeInteger(reads)||reads<1){frontierUsed=0;lastRead=0;return {cancelled:await cancelled(),waited:false};}
  const maxWaitingReads=current.options?.frontierRecoveryPolicy==='bounded_frontier_reentry_v3'?3:2;
  if(reads>maxWaitingReads||reads===lastRead)return {cancelled:await cancelled(),waited:false};
  lastRead=reads;
  const budget=Math.max(0,Math.min(readLimit,frontierLimit-frontierUsed,totalLimit-totalUsed));
  if(budget<=0)return {cancelled:await cancelled(),waited:false,exhausted:true,outcome:'budget_exhausted'};
  const started=now(),deadline=started+budget;
  let probes=0,lastHint=null,outcome='budget_elapsed',result=null;
  const report=async()=>{const elapsed=Math.max(0,now()-started);await progress({...current.progress,stage:'waiting_storefront_load',
   phase:`等待店铺加载下一批商品 · 已等待 ${Math.floor((frontierUsed+elapsed)/1000)} 秒`,
   waiting_seconds:Math.floor((frontierUsed+elapsed)/1000),remaining_seconds:Math.max(0,Math.ceil((frontierLimit-frontierUsed-elapsed)/1000))});};
  try{
   while(now()<deadline){
    if(await cancelled()){outcome='cancelled';break;}
    await report();
    if(await cancelled()){outcome='cancelled';break;}
    const remaining=deadline-now();
    // Each real DOM/transport probe needs its entire bounded deadline. The
    // final 1-3 seconds are cancellable pacing, never a shortened RPC that
    // would incorrectly poison an otherwise healthy Chrome connection.
    if(remaining>=probeLimit){
     const hint=await browser.evaluate(readFrontierHint,{shopName},{timeoutMs:probeLimit});probes++;
     if(await cancelled()){outcome='cancelled';break;}
     checkPageGuard(hint,shopName);verifyStoreIdentity(sourceUrl,hint.url);
     if(new URL(hint.url).pathname!=='/mall_page.html'||!hint.shopVerified||!hint.listPresent||!hint.latestSelected||!Number.isSafeInteger(hint.cards)||!Number.isSafeInteger(hint.pending)||hint.cards<0||hint.pending<0)throw new ReviewError('等待期间未能保持本店上新列表，已暂停并保留记录。','manual_review','frontier_scope_changed');
     lastHint={cards:hint.cards,pending:hint.pending,end_visible:hint.endVisible===true,loading_visible:hint.loadingVisible===true};
     if(hint.cards>current.progress.cards||hint.cards+hint.pending>current.progress.cards+(current.progress.pending||0)||hint.endVisible===true){outcome='formal_read_required';break;}
    }
    const wake=Math.min(deadline,now()+1000);
    while(now()<wake){if(await cancelled()){outcome='cancelled';break;}await sleep(Math.min(250,wake-now()));}
    if(outcome==='cancelled')break;
   }
   if(await cancelled())outcome='cancelled';
   const elapsed=Math.max(0,now()-started);
   const exhausted=outcome==='budget_elapsed'&&
    (frontierUsed+elapsed>=frontierLimit||totalUsed+elapsed>=totalLimit);
   result={cancelled:outcome==='cancelled',waited:true,outcome,exhausted};return result;
  }catch(error){outcome='probe_failed';throw error;}
  finally{
   // A receipt can only describe time observed before its own write. Its
   // basis is explicit; the actual cumulative status and returned exhaustion
   // are updated after that bounded I/O, including a failed record operation.
   const beforeRecord=Math.max(0,now()-started);
   try{
    await record({policy:'caller_frontier_wait_v1',at:new Date().toISOString(),no_progress_reads:reads,cards:current.progress.cards,pending:current.progress.pending||0,
     elapsed_ms:Math.round(beforeRecord),timing_basis:'before_record_io',budget_ms:budget,probes,outcome,last_hint:lastHint,
     ...status(),frontier_wait_ms:Math.round(frontierUsed+beforeRecord),total_wait_ms:Math.round(totalUsed+beforeRecord)});
   }finally{
    const elapsed=Math.max(0,now()-started);frontierUsed+=elapsed;totalUsed+=elapsed;
    if(result?.outcome==='budget_elapsed')result.exhausted=frontierUsed>=frontierLimit||totalUsed>=totalLimit;
   }
  }
 }
 return {wait,status};
}
