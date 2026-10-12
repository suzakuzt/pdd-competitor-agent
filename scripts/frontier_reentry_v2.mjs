// Public rendered loading geometry only. Serialized readers and native scrolling
// never inspect application state, send HTTP, synthesize events or refresh.
export const FRONTIER_V2='bounded_frontier_reentry_v2';
export const FRONTIER_V3='bounded_frontier_reentry_v3';
export const LOADING_REGION_BASIS='public_trailing_loading_region_v1';
export const loadingRegionFields=['basis','label','documentTop','documentBottom','left','right','width','height','viewportTop','viewportBottom'];
const exact=(value,keys)=>value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).length===keys.length&&keys.every(key=>Object.hasOwn(value,key));
const finite=value=>typeof value==='number'&&Number.isFinite(value);
export function validLoadingRegion(region,page){
 return !!page&&['viewportWidth','viewportHeight','scrollTop','scrollHeight','readCoverageBottom'].every(key=>finite(page[key]))&&page.viewportWidth>0&&page.viewportHeight>0&&page.scrollTop>=0&&page.scrollHeight>=page.viewportHeight&&
  exact(region,loadingRegionFields)&&region.basis===LOADING_REGION_BASIS&&typeof region.label==='string'&&/^(?:正在加载中|正在加载|加载中)[.…\s]*$/.test(region.label)&&
  loadingRegionFields.filter(key=>!['basis','label'].includes(key)).every(key=>finite(region[key]))&&
  region.width>0&&region.height>0&&region.height<=page.viewportHeight&&region.documentTop>=page.readCoverageBottom-2&&
  region.documentBottom<=page.scrollHeight+2&&region.left>=-2&&region.right<=page.viewportWidth+2&&
  Math.abs(region.right-region.left-region.width)<=1e-6&&Math.abs(region.documentBottom-region.documentTop-region.height)<=1e-6&&
  Math.abs(region.viewportTop-(region.documentTop-page.scrollTop))<=2&&Math.abs(region.viewportBottom-(region.documentBottom-page.scrollTop))<=2;
}
export function loadingRegionsMatch(a,b){
 return a?.basis===b?.basis&&a?.label===b?.label&&['documentTop','documentBottom','left','right','width','height'].every(key=>finite(a?.[key])&&finite(b?.[key])&&Math.abs(a[key]-b[key])<=2);
}
function measuredRecoveryRequest(previous,shopName,policy){
 const region=previous?.frontierLoadingRegion;
 if(typeof shopName!=='string'||!shopName.trim()||!validLoadingRegion(region,previous)||region.viewportTop>=previous.viewportHeight||region.viewportBottom<=0)return null;
 // Four CSS pixels include the existing two-pixel native rounding allowance.
 // At most one actual viewport, always within already inspected document space.
 const upPixels=Math.max(4,Math.ceil(previous.scrollTop+previous.viewportHeight-region.documentTop+4));
 if(upPixels<=2||upPixels>Math.min(previous.viewportHeight,previous.scrollTop))return null;
 return {policy,upPixels,region:{...region},shopName,readCoverageBottom:previous.readCoverageBottom,viewportWidth:previous.viewportWidth};
}

export function v2RecoveryRequest(previous,shopName){return measuredRecoveryRequest(previous,shopName,FRONTIER_V2);}
export function v3RecoveryRequest(previous,shopName){return measuredRecoveryRequest(previous,shopName,FRONTIER_V3);}

// Self-contained for serialization. The outermost exact loading-text region
// after the unique shop list includes its spinner; no arbitrary page container.
export function readPublicLoadingRegion({shopName,readCoverageBottom,returnElement=false}){
 const lists=[...document.querySelectorAll('.waterfall-list-container_egohG8wQ')],root=document.scrollingElement;
 if(lists.length!==1||!root||!Number.isFinite(readCoverageBottom)||!document.body.innerText.includes(shopName))return null;
 const list=lists[0],y=root.scrollTop,h=innerHeight;
 const labelPattern=/^(?:正在加载中|正在加载|加载中)[.…\s]*$/;
 const rendered=e=>{const r=e.getBoundingClientRect();if(!(r.width>0&&r.height>0))return false;for(let p=e;p;p=p.parentElement){const s=getComputedStyle(p);if(p.hidden||p.getAttribute('aria-hidden')==='true'||s.display==='none'||s.visibility==='hidden'||s.visibility==='collapse'||Number(s.opacity)===0)return false;}return true;};
 const allLeaves=[...document.querySelectorAll('div,p,span')].filter(e=>e.children.length===0),listTop=list.getBoundingClientRect().top+y;
 const cutoffs=allLeaves.filter(e=>['本店暂无更多商品','其他店铺的精选推荐'].includes(e.textContent.trim())&&rendered(e)&&e.getBoundingClientRect().top+y>=listTop).map(e=>e.getBoundingClientRect().top+y);
 const cutoff=Math.min(Infinity,...cutoffs);
 const leaves=allLeaves.filter(e=>labelPattern.test(e.textContent.trim())&&rendered(e)&&!list.contains(e)&&
  !!(list.compareDocumentPosition(e)&4)&&e.getBoundingClientRect().top+y>=readCoverageBottom-2&&e.getBoundingClientRect().top+y<cutoff);
 if(leaves.length!==1)return null;
 let region=leaves[0];
 for(let p=region.parentElement;p&&p!==document.body&&p!==document.documentElement;p=p.parentElement){
  const r=p.getBoundingClientRect();if(p.contains(list)||!labelPattern.test(p.innerText.trim())||!rendered(p)||r.top+y<readCoverageBottom-2||r.height>h||
   p.querySelector('.goodsItem_R1ok0MpS,button,a,input,[role="button"],[role="dialog"]'))break;
  region=p;
 }
 // A nested scroll port needs a separately verified adapter. Do not silently
 // target window while the loading region belongs to another scroll container.
 for(let p=region;p&&p!==document.body&&p!==document.documentElement;p=p.parentElement){const s=getComputedStyle(p);if(p.getAttribute('role')==='dialog'||/^(?:auto|scroll)$/.test(s.overflowY)&&p.scrollHeight>p.clientHeight+2)return null;}
 const r=region.getBoundingClientRect(),geometry={basis:'public_trailing_loading_region_v1',label:leaves[0].textContent.trim(),documentTop:r.top+y,documentBottom:r.bottom+y,
  left:r.left,right:r.right,width:r.width,height:r.height,viewportTop:r.top,viewportBottom:r.bottom};
 if(![y,h,root.scrollHeight,r.top,r.bottom,r.left,r.right,r.width,r.height].every(Number.isFinite)||r.height>h||r.left < -2||r.right>innerWidth+2||r.bottom+y>root.scrollHeight+2)return null;
 return returnElement?{geometry,element:region}:geometry;
}

// The serializer binds readPublicLoadingRegion lexically in the same RPC. This
// preserves one native document/element across the complete exit-and-return.
export async function performCoveredScroll(command){
 const root=document.scrollingElement,observedFrom=root?.scrollTop,viewportHeight=window.innerHeight,scrollHeight=root?.scrollHeight,beforeUrl=location.href;
 if(![observedFrom,viewportHeight,scrollHeight].every(Number.isFinite)||observedFrom<command.fromScrollTop-2||observedFrom>command.maxAllowedScrollTop+2||viewportHeight!==command.viewportHeight||scrollHeight<viewportHeight)throw new Error('Covered scroll document changed');
 let recovery=null,loading=null;
 if(command.frontierRecovery){
  const request=command.frontierRecovery,measured=request.policy==='bounded_frontier_reentry_v2'||request.policy==='bounded_frontier_reentry_v3';
  if(measured){
   if(Math.abs(observedFrom-command.fromScrollTop)>2||window.innerWidth!==request.viewportWidth)throw new Error('Frontier recovery start changed');
   loading=readPublicLoadingRegion({shopName:request.shopName,readCoverageBottom:request.readCoverageBottom,returnElement:true});
   const expected=request.region;
   if(!loading||loading.geometry.viewportTop>=viewportHeight||loading.geometry.viewportBottom<=0||loading.geometry.label!==expected.label||['documentTop','documentBottom','left','right','width','height'].some(key=>Math.abs(loading.geometry[key]-expected[key])>2))throw new Error('Frontier loading geometry changed');
  }
  const upTargetScrollTop=Math.max(0,observedFrom-request.upPixels);window.scrollTo({top:upTargetScrollTop,left:0,behavior:'instant'});
  const upObservedScrollTop=root.scrollTop;
  if(!Number.isFinite(upObservedScrollTop)||upObservedScrollTop<0||Math.abs(upObservedScrollTop-upTargetScrollTop)>2||observedFrom-upObservedScrollTop<=2||observedFrom-upObservedScrollTop>request.upPixels+2)throw new Error('Frontier recovery did not move');
  let frames=0,settleMs=null,loadingOutside=null;
  if(measured){
   const started=performance.now();
   await new Promise(resolve=>{let finished=false;const done=()=>{if(!finished){finished=true;resolve();}};requestAnimationFrame(()=>{frames=1;requestAnimationFrame(()=>{frames=2;done();});});setTimeout(done,200);});
   settleMs=performance.now()-started;
   loadingOutside=readPublicLoadingRegion({shopName:request.shopName,readCoverageBottom:request.readCoverageBottom,returnElement:true});
   if(!loadingOutside||loadingOutside.element!==loading.element||loadingOutside.geometry.viewportTop<viewportHeight+2||
    loadingOutside.geometry.label!==loading.geometry.label||['documentTop','documentBottom','left','right','width','height'].some(key=>Math.abs(loadingOutside.geometry[key]-loading.geometry[key])>2))throw new Error('Frontier loading region did not leave viewport');
  }else await new Promise(resolve=>setTimeout(resolve,100));
  if(document.scrollingElement!==root||location.href!==beforeUrl||window.innerHeight!==viewportHeight||Math.abs(root.scrollTop-upObservedScrollTop)>2)throw new Error('Frontier recovery document changed');
  recovery={policy:request.policy,upPixels:request.upPixels,upTargetScrollTop,upObservedScrollTop,returnTargetScrollTop:command.targetScrollTop,
   ...(measured?{loadingBefore:loading.geometry,loadingOutside:loadingOutside.geometry,settleFrames:frames,settleMs}: {})};
 }
 window.scrollTo({top:command.targetScrollTop,left:0,behavior:'instant'});
 if(recovery?.policy==='bounded_frontier_reentry_v2'||recovery?.policy==='bounded_frontier_reentry_v3'){
  const returned=readPublicLoadingRegion({shopName:command.frontierRecovery.shopName,readCoverageBottom:command.frontierRecovery.readCoverageBottom,returnElement:true});
  if(!returned||returned.element!==loading.element||returned.geometry.viewportTop>=viewportHeight||returned.geometry.viewportBottom<=0||document.scrollingElement!==root||location.href!==beforeUrl||window.innerHeight!==viewportHeight||window.innerWidth!==command.frontierRecovery.viewportWidth)throw new Error('Frontier loading region did not return to viewport');
  recovery.loadingReturned=returned.geometry;
 }
 return {policy:command.policy,fromScrollTop:command.fromScrollTop,observedFrom,targetScrollTop:command.targetScrollTop,immediateTop:root.scrollTop,maxAllowedScrollTop:command.maxAllowedScrollTop,viewportHeight:window.innerHeight,scrollHeight:root.scrollHeight,
  ...(recovery?{frontierRecovery:{...recovery,returnObservedScrollTop:root.scrollTop}}:{})};
}
export function coveredScrollExpression(command){return `(async()=>{const readPublicLoadingRegion=(${readPublicLoadingRegion.toString()});return await (${performCoveredScroll.toString()})(${JSON.stringify(command)});})()`;}

function validMeasuredRecoveryReceipt(receipt,evidence,previous,request,policy){
 const r=receipt.frontierRecovery,fields=['policy','upPixels','upTargetScrollTop','upObservedScrollTop','returnTargetScrollTop','returnObservedScrollTop','loadingBefore','loadingOutside','loadingReturned','settleFrames','settleMs'];
 if(!exact(r,fields)||r.policy!==policy||request?.policy!==policy||r.upPixels!==request.upPixels||!['upPixels','upTargetScrollTop','upObservedScrollTop','returnTargetScrollTop','returnObservedScrollTop','settleMs'].every(key=>finite(r[key]))||
  ![0,1,2].includes(r.settleFrames)||r.settleMs<0||r.settleMs>3000||!(r.settleFrames===2||r.settleMs>=200)||
  r.upTargetScrollTop!==Math.max(0,receipt.observedFrom-request.upPixels)||r.upObservedScrollTop<0||Math.abs(r.upObservedScrollTop-r.upTargetScrollTop)>2||
  receipt.observedFrom-r.upObservedScrollTop<=2||receipt.observedFrom-r.upObservedScrollTop>request.upPixels+2||
  r.returnTargetScrollTop!==evidence.from+evidence.requestedPixels||r.returnObservedScrollTop!==receipt.immediateTop||Math.abs(receipt.observedFrom-previous.scrollTop)>2)return false;
 for(const [region,scrollTop] of [[r.loadingBefore,receipt.observedFrom],[r.loadingOutside,r.upObservedScrollTop],[r.loadingReturned,receipt.immediateTop]])if(!validLoadingRegion(region,{...previous,scrollTop,scrollHeight:receipt.scrollHeight})||!loadingRegionsMatch(region,request.region))return false;
 return r.loadingBefore.viewportTop<previous.viewportHeight&&r.loadingBefore.viewportBottom>0&&r.loadingOutside.viewportTop>=previous.viewportHeight+2&&r.loadingReturned.viewportTop<previous.viewportHeight&&r.loadingReturned.viewportBottom>0;
}

export function validV2RecoveryReceipt(receipt,evidence,previous,request){return validMeasuredRecoveryReceipt(receipt,evidence,previous,request,FRONTIER_V2);}
export function validV3RecoveryReceipt(receipt,evidence,previous,request){return validMeasuredRecoveryReceipt(receipt,evidence,previous,request,FRONTIER_V3);}
