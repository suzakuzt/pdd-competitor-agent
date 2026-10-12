// Read-only, bounded diagnostics. These observations never establish coverage,
// change a stopped capture, or replay a request made by the storefront.
export function diagnosticLocation(value) {
 try {
  const url=new URL(value);
  if(url.username||url.password||!['http:','https:'].includes(url.protocol))return null;
  const local=['127.0.0.1','localhost','[::1]'].includes(url.hostname);
  const publicHost=['yangkeduo.com','pinduoduo.com','pddpic.com'].some(host=>url.hostname===host||url.hostname.endsWith('.'+host));
  if(!local&&!publicHost)return {origin:url.origin};
  const pathname=/^[\x20-\x7e]{1,240}$/.test(url.pathname)?url.pathname:null;
  return {origin:url.origin,...(pathname?{pathname}:{})};
 } catch {return null;}
}

export function sanitizeStallNetworkRequests(value) {
 return (Array.isArray(value)?value:[]).slice(0,100).flatMap(request=>{
  const location=diagnosticLocation(request?.url);
  if(!location)return [];
  const raw=request.status,status=Number(raw);
  return [{...location,method:['GET','POST','HEAD','OPTIONS'].includes(request.method)?request.method:'other',
   status:Number.isInteger(status)&&status>=100&&status<=599?status:null,
   pending:raw==='pending',failed:typeof raw==='string'&&/^(?:failed|net::ERR_[A-Z_]+)$/i.test(raw)}];
 });
}

export function readStallDom() {
 const finite=value=>Number.isFinite(value)?Math.round(value*1000)/1000:null;
 const rect=e=>{const r=e.getBoundingClientRect();return {top:finite(r.top),bottom:finite(r.bottom),left:finite(r.left),right:finite(r.right),width:finite(r.width),height:finite(r.height)};};
 const visible=e=>{const r=e.getBoundingClientRect();if(r.width<=0||r.height<=0)return false;for(let p=e;p&&p.nodeType===1;p=p.parentElement){const s=getComputedStyle(p);if(s.display==='none'||s.visibility==='hidden'||s.visibility==='collapse'||s.opacity==='0')return false;}return true;};
 const lists=[...document.querySelectorAll('.waterfall-list-container_egohG8wQ')].filter(visible);
 const scrolling=document.scrollingElement;
 const loading=[...document.querySelectorAll('div,span,p')].filter(e=>e.children.length===0&&/^(?:正在加载中[.\u2026]*|正在加载[.\u2026]*|加载中[.\u2026]*)$/.test(e.textContent.trim())&&visible(e)).slice(0,8).map(e=>({rect:rect(e),inViewport:e.getBoundingClientRect().bottom>0&&e.getBoundingClientRect().top<innerHeight}));
 // No DOM text, cookie, header, request body, or hidden application state.
 return {viewport:{width:finite(innerWidth),height:finite(innerHeight)},scroll:{top:finite(scrolling?.scrollTop),height:finite(scrolling?.scrollHeight),clientHeight:finite(scrolling?.clientHeight)},
  lists:lists.slice(0,4).map(e=>({rect:rect(e),cards:e.querySelectorAll('.goodsItem_R1ok0MpS').length})),loading,
  scripts:[...document.querySelectorAll('script[src]')].slice(0,80).map(e=>e.src),
  resources:performance.getEntriesByType('resource').slice(-100).map(e=>({url:e.name,initiatorType:['fetch','xmlhttprequest','script','img','link','css'].includes(e.initiatorType)?e.initiatorType:'other',duration:finite(e.duration),responseStatus:Number.isInteger(e.responseStatus)&&e.responseStatus>=100&&e.responseStatus<=599?e.responseStatus:null}))};
}

export async function collectStallDiagnostics(browser) {
 const receipt={version:1,checked_at:new Date().toISOString(),purpose:'read_only_stall_diagnosis'};
 try {
  const dom=await browser.evaluate(readStallDom,undefined,{timeoutMs:3000});
  if(dom&&typeof dom==='object')receipt.dom={viewport:dom.viewport,scroll:dom.scroll,lists:dom.lists,loading:dom.loading,
   scripts:(dom.scripts||[]).flatMap(url=>{const location=diagnosticLocation(url);return location?[location]:[];}),
   resources:(dom.resources||[]).flatMap(resource=>{const location=diagnosticLocation(resource.url);return location?[{...location,initiatorType:resource.initiatorType,duration:resource.duration,responseStatus:resource.responseStatus}]:[];})};
 } catch {receipt.dom_unavailable=true;}
 if(typeof browser.stallNetworkDiagnostics==='function'){
  try {receipt.network=sanitizeStallNetworkRequests(await browser.stallNetworkDiagnostics());}
  catch {receipt.network_unavailable=true;}
 }
 return receipt;
}
