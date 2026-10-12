import {userMessage} from './business-presentation.js';
import React,{useEffect,useRef,useState} from 'react';
import {dataUpdateTime} from './data-time.js';
import {Dialog} from '../../data-app-public.jsx';
import {ZoomableImage} from './ZoomableImage.jsx';
import {productDisplayName} from './product-display-name.js';
import {skuPrice,skuSpecs,skuView,skuSummaryText} from './sku-model.js';
import {readCollectionJson,validateCollectionStatus} from './collection-request.js';
import {collectionProgress,collectionReleasedImages,collectionFailureDetails,collectionPublicationStage,collectionLoginWait,collectionQuantityReviewPending,collectionReviewEvidence,collectionReviewPayload,collectionProcess,collectionCatalogueChange,collectionReason,collectionReadEvidence,collectionStorefrontWait,collectionPartialPublication,collectionLatestSavedPartial,collectionCaptureLock,collectionDeniedBeforeCapture,collectionManualRecovery,collectionManualRecoveryResponse,collectionManualRecoveryAvailable,collectionManualResumeAvailable,collectionManualResumeResponse,collectionStartupStage} from './collection-progress.js';
import './collection-controls.css';
import './sku-panel.css';
import {ShopDuplicateNotice} from './ShopDuplicateNotice.jsx';
import {readShopDuplicate,duplicateNeedsChoice,duplicateShopHref} from './shop-duplicate-model.js';

export const collectionTime=value=>value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'未设置';
async function api(path,payload,signal){return (await readCollectionJson(fetch,path,{signal,...(payload?{method:'POST',body:JSON.stringify(payload)}:{})})).data;}
function useCollection(shopId,observationId){
 const [loaded,setLoaded]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[fresh,setFresh]=useState(false);
 const url=`/__pdd_collection_status?shop_id=${encodeURIComponent(shopId)}${observationId?`&observation_id=${observationId}`:''}`;
 const sessionRef=useRef({url,active:true,busy:false,revision:0,fresh:false});
 if(sessionRef.current.url!==url){sessionRef.current.active=false;sessionRef.current.controller?.abort();sessionRef.current.actionController?.abort();sessionRef.current={url,active:true,busy:false,revision:0,fresh:false};}
 const session=sessionRef.current;
 useEffect(()=>{session.active=true;session.fresh=false;setFresh(false);setBusy(false);setError('');let loading=false;const load=async()=>{if(loading||session.busy||!session.active)return;loading=true;const revision=session.revision,controller=new AbortController();session.controller=controller;try{const value=validateCollectionStatus(await api(url,undefined,controller.signal),shopId);if(session.active&&revision===session.revision){session.fresh=true;setLoaded({url,value});setFresh(true);setError('');}}catch(e){if(session.active&&revision===session.revision){session.fresh=false;setFresh(false);if(e.name!=='AbortError')setError(e.message);}}finally{loading=false;}};session.load=load;load();const timer=setInterval(load,2500);return()=>{session.active=false;session.controller?.abort();session.actionController?.abort();clearInterval(timer);};},[url]);
 const refresh=()=>{if(!session.busy)session.load?.();};
 const action=async(path,payload,onJob)=>{
  if(session.busy||!session.active||!session.fresh&&path!=='/__pdd_collection_cancel')return null;
  session.busy=true;session.fresh=false;session.revision++;session.controller?.abort();setFresh(false);setBusy(true);setError('');const controller=new AbortController();session.actionController=controller;let accepted=false;
  try{const result=await api(path,payload,controller.signal);if(!session.active)return result;
   if(path==='/__pdd_collection_recover'||path==='/__pdd_collection_resume_save'){
    const recovery=path==='/__pdd_collection_resume_save'?collectionManualResumeResponse(result,shopId,payload.id):collectionManualRecoveryResponse(result,shopId,payload.id);
    setLoaded(current=>{if(current?.url!==url)return current;const update=job=>job?.id===payload.id?{...job,manual_recovery:recovery,...(recovery.status==='released'?{capture_lock_released:true}:{})}:job;return {url,value:{...current.value,...(Object.hasOwn(current.value,'latest_job')?{latest_job:update(current.value.latest_job)}:{}),jobs:current.value.jobs.map(update)}};});
   }
   if(result.job){onJob?.(result.job);if(result.job.shop_id!==shopId||typeof result.job.id!=='string'||!result.job.id)throw new Error('采集任务与当前店铺不符，请刷新后核对。');session.fresh=true;setFresh(true);setLoaded(current=>({url,value:{...(current?.url===url?current.value:{}),[result.job.kind==='sku_batch'?'latest_sku_batch_job':'latest_job']:result.job,recovery_required:result.job.recovery_required===true,recovery_reason:result.job.recovery_reason||null,jobs:[result.job,...(current?.url===url?current.value.jobs||[]:[]).filter(job=>job.id!==result.job.id)]}}));}
   accepted=true;return result;
  }catch(e){if(session.active){session.fresh=false;setFresh(false);setError(e.message);}return null;}finally{session.busy=false;if(session.active){setBusy(false);if(accepted)await session.load?.();}}
 };
 return {data:loaded?.url===url?loaded.value:null,error,busy,fresh:fresh&&session.fresh,refresh,action};
}
export const collectionElapsed=value=>{if(!Number.isFinite(value)||value<0)return '待记录';const seconds=Math.round(value);return `${Math.floor(seconds/60)}分${seconds%60}秒`;};
const announcedCollectionJobs=new Set();
const SKU_BATCH_TERMINAL=['complete','partial','failed','cancelled','interrupted','manual_review','needs_login','needs_browser','needs_url'];
const publishedImagePartial=job=>job?.status==='partial'&&job.dashboard_built===true&&job.reason!=='dashboard_build_failed'&&collectionReleasedImages(job).status==='partial';
export function collectionCompletion(job,shopId){
 const receipt=job?.receipt;
 if(!job?.id||(job.shop_id&&job.shop_id!==shopId))return null;
 const partial=collectionPartialPublication(job,shopId);
 if(partial)return {id:job.id,shopId,kind:'partial_publication',count:partial.cards,completedAt:dataUpdateTime(job.ended_at),coverageNote:partial.note,imageSummary:{total:partial.cards,saved:partial.imageSaved,missing:partial.imageMissing,status:partial.imageMissing?'partial':'complete',text:partial.imageText}};
 if(job.kind==='sku_batch'){
  if(!SKU_BATCH_TERMINAL.includes(job.status))return null;
  const summary=job.sku_summary||{status:job.status,reason:job.reason,message:job.message};
  return {id:job.id,shopId,kind:'sku_batch',count:Number.isSafeInteger(summary.total)?summary.total:null,completedAt:dataUpdateTime(job.ended_at),skuSummary:skuSummaryText(summary,{standalone:true}),skuOutcome:summary.status||job.status};
 }
 // The local service validates the same-shop release receipt before complete.
 if(!job?.id||(job.shop_id&&job.shop_id!==shopId)||job.status!=='complete'&&!publishedImagePartial(job)||job.dashboard_built!==true||job.reason==='dashboard_build_failed')return null;
 const count=Number.isSafeInteger(receipt?.new_run?.cards)&&receipt.new_run.cards>0?receipt.new_run.cards:Number.isSafeInteger(job.progress?.cards)&&job.progress.cards>0?job.progress.cards:null;
 const imageSummary=collectionReleasedImages(job,shopId);
 return {id:job.id,shopId,count,completedAt:dataUpdateTime(job.ended_at),imageSummary};
}
function useCoverageReview(shopId,jobId){
 const [loaded,setLoaded]=useState(null),[error,setError]=useState('');
 useEffect(()=>{let active=true;const controller=new AbortController();setError('');if(!jobId)return ()=>{active=false;controller.abort();};
  (async()=>{try{const result=await api(`/__pdd_collection_review?shop_id=${encodeURIComponent(shopId)}&job_id=${encodeURIComponent(jobId)}`,undefined,controller.signal);const review=collectionReviewEvidence(result.review,shopId,jobId);if(active)setLoaded({shopId,jobId,review});}catch(e){if(active&&e.name!=='AbortError')setError(e.message);}})();
  return ()=>{active=false;controller.abort();};
 },[shopId,jobId]);
 return {review:loaded?.shopId===shopId&&loaded.jobId===jobId?loaded.review:null,error};
}
export function collectionCompletionTitle(completion,announced=false){
 if(completion?.kind==='partial_publication')return '已入库（部分采集）';
 if(completion?.kind==='sku_batch')return completion.skuOutcome==='complete'?(announced?'SKU 采集完成':'最近一次 SKU 采集完成'):completion.skuOutcome==='partial'?'SKU 部分完成':completion.skuOutcome==='cancelled'?'SKU 采集已停止':'SKU 采集未完成';
 if(completion?.imageSummary?.status!=='complete')return completion?.imageSummary?.missing>0?`采集未完成：仍有 ${completion.imageSummary.missing} 张商品主图待补`:'采集未完成：图片完整性待核验';
 return announced?'本店采集完成，数据已更新':'最近一次采集已完成';
}
// Only tasks observed running here (or submitted here) can announce a transition.
// The page-lifetime delivery set also prevents a remount from announcing twice.
export function collectionCompletionEvent(tracker,view,shopId){
 if(tracker.shopId!==shopId){tracker.shopId=shopId;tracker.pending=new Set();}
 if(view.active){if(view.active.shop_id===shopId&&view.active.id)tracker.pending.add(view.active.id);return null;}
 const job=[view.latest,view.latestBatch].find(item=>item?.id&&tracker.pending.has(item.id));
 if(!job)return null;
 tracker.pending.delete(job.id);
 const completion=collectionCompletion(job,shopId),key=`${shopId}:${job.id}`;
 if(!completion||tracker.delivered.has(key))return null;
 tracker.delivered.add(key);
 return completion;
}
export function collectionView(data,now=Date.now()){
 const jobs=data?.jobs||[],mode=data?.browser_mode,local=mode==='local_chrome';
 const inMode=job=>job&&(!job.browser_mode||job.browser_mode===mode)&&(!job.kind||job.kind==='shop');
 const latestShop=Object.prototype.hasOwnProperty.call(data||{},'latest_job')?(inMode(data.latest_job)?data.latest_job:null):jobs.find(inMode);
 const inBatchMode=job=>job?.kind==='sku_batch'&&(!job.browser_mode||job.browser_mode===mode);
 const latestBatch=Object.prototype.hasOwnProperty.call(data||{},'latest_sku_batch_job')?(inBatchMode(data.latest_sku_batch_job)?data.latest_sku_batch_job:null):jobs.find(inBatchMode);
 const active=[...jobs,latestBatch,latestShop].find(job=>job&&(job.host_status_unavailable===true||job.host_attempt_open===true||['queued','running','host_claiming','awaiting_browser','validating'].includes(job.status)));
 // Finished batch attempts are historical evidence, not the current shop outcome.
 const latest=active?.kind==='sku_batch'?active:latestShop;
 const standaloneSku=active?.kind==='sku_batch',singleSku=active?.kind==='sku',standaloneResult=latest?.kind==='sku_batch';
 const publicationRecovery=active?.trigger==='publication_recovery';
 const blocked=active?.host_status_unavailable===true||active?.host_attempt_open===true;
 const reason=collectionReason(latest?.recovery_reason||latest?.reason||data?.recovery_reason||'');
 const connection=local&&(['needs_browser','connection_required'].includes(latest?.status)||reason==='connection_required');
 const login=local&&!active&&(latest?.status==='needs_login'||['login_required','login_wait_timeout'].includes(reason));
 const challenge=reason==='access_restricted';
 const recoverable=local&&!standaloneResult&&!active&&!connection&&!login&&!challenge&&(latest?.status==='needs_url'||['entry_unavailable','zero_products','identity_mismatch'].includes(reason)||data?.recovery_required===true||latest?.recovery_required===true);
 const count=Number.isSafeInteger(active?.progress?.cards)&&active.progress.cards>=0?` · 已读取 ${active.progress.cards} 张`:'';
 const startup=collectionStartupStage(active),connecting=startup?.key==='browser_connect';
 const loginWait=collectionLoginWait(active),waitingLogin=Boolean(loginWait),storefrontWait=collectionStorefrontWait(active);
 const publication=!waitingLogin&&!startup&&active&&['running','validating'].includes(active.status)?collectionPublicationStage(active):null;
 const publishing=publication?.key==='dashboard_build';
 const collectingImages=active?.status==='running'&&active.progress?.stage==='images';
 const validatingImages=publication?.key==='image_validation';
 const validating=!waitingLogin&&!startup&&(active?.status==='validating'||active?.status==='running'&&/校验|核验|验收|备份|发布|配对/.test(active.progress?.phase||''));
 const skuValidating=active?.status==='running'&&active.progress?.stage==='sku_validation'||singleSku&&validating;
 const collectingSku=active?.status==='running'&&!waitingLogin&&!skuValidating&&(singleSku||Number.isSafeInteger(active.progress?.sku_total));
 const skuProgress=collectingSku&&!singleSku?`SKU 已处理 ${(active.progress.sku_completed||0)+(active.progress.sku_partial||0)+(active.progress.sku_failed||0)} / ${active.progress.sku_total} 个商品`:'';
 const started=Date.parse(active?.started_at||''),elapsed=waitingLogin?` · 等待已用 ${collectionElapsed(loginWait.waitSeconds===null?NaN:loginWait.waitSeconds)}${loginWait.timeoutSeconds===null?'':`（最长 ${collectionElapsed(loginWait.timeoutSeconds)}）`}`:active&&Number.isFinite(started)?` · ${startup?'启动已等待':'已用'} ${collectionElapsed(Math.max(0,(now-started)/1000))}`:'';
 const phase=blocked?'采集异常，需处理':waitingLogin?(active.cancel_requested?'已请求停止采集，正在结束登录等待':'等待扫码登录，登录成功后将自动继续采集'):startup?startup.label:storefrontWait?(active.progress?.phase||'等待店铺加载下一批商品')+count:(standaloneSku||singleSku)&&active.cancel_requested?'已请求停止 SKU，正在保存已读取规格':connecting?'等待 Chrome 连接':publication?publication.label+count:collectingImages?'正在核对并补齐商品图片':singleSku?(skuValidating?'单品 SKU 已读取，正在核验并保存':active.status==='queued'?'单品 SKU 已排队，等待采集器启动':active.status==='running'?`单品 SKU · ${active.progress?.phase||'正在读取规格图片和价格'}`:'单品 SKU 等待连接采集器'):skuValidating?`${standaloneSku?'':'全店数据已入库 · '}SKU 正在备份并校验保存`:collectingSku?`${standaloneSku?'补采规格 · ':'全店数据已入库 · '}${skuProgress}`:publishing?`正在更新数据舱${count}`:validating?`正在备份并校验数据${count}`:active?.status==='running'?(standaloneSku?'正在补采 SKU':`采集中${count}`):active?.status==='queued'?userMessage(active.progress?.phase||active.message,standaloneSku?'SKU 已排队，等待采集器启动':'已排队，等待采集器启动'):active?'等待连接采集器':'';
 const recoveryPhase=publicationRecovery&&!blocked&&!waitingLogin&&!publication?(active.status==='queued'?'已采集数据等待继续保存':active.progress?.phase||'正在继续保存已采集数据'):null;
 const progress=(recoveryPhase||phase)?(recoveryPhase||phase)+elapsed:'';
 const partialPublication=!active?collectionPartialPublication(latest):null;
 const failure=standaloneResult||publishedImagePartial(latest)||partialPublication?'':connection?'请在 Chrome 允许本机采集连接，再点开始采集。拼多多登录由原 Chrome 保留。':login?reason==='login_wait_timeout'?'等待扫码登录已超时，本次任务已停止重试。在原 Chrome 完成登录后，可重新开始采集。':'本次任务已结束，不会自动继续。请在原 Chrome 登录拼多多，再点开始采集；登录状态由 Chrome 自动保存。':challenge?'请在 Chrome 完成人工验证后重试。':latest?.status==='complete'&&reason==='dashboard_build_failed'?'商品和主图已保存，当时页面更新失败。刷新网页核对最新数据，无需重新采集。':latest?.status==='complete'&&latest.dashboard_built!==true?'采集已入库，尚未确认数据舱更新完成。':recoverable?reason==='zero_products'?'本次未读取到商品，请更新本店分享链接。':reason==='identity_mismatch'?'链接与本店不符，请粘贴本店最新分享链接。':'分享链接不可用，请更新后重试。':['failed','partial','manual_review','interrupted','cancelled'].includes(latest?.status)?collectionFailureDetails(latest,reason).summary:'';
 const failureDetails=partialPublication?collectionFailureDetails(latest):blocked?collectionFailureDetails(active):failure&&latest?.status!=='complete'?collectionFailureDetails(latest,reason|| (connection?'connection_required':login?'login_required':'')):reason==='dashboard_build_failed'?collectionFailureDetails(latest,reason):null;
 const captureLock=collectionCaptureLock(data),ownerMatches=!captureLock||captureLock.status==='held'&&captureLock.scope==='same_shop'&&captureLock.ownerJobId===latest?.id;
 const ownerStopped=!captureLock||['failed','partial','manual_review','interrupted','cancelled','needs_login','needs_browser','needs_url','complete'].includes(captureLock.ownerJobStatus);
 const deniedSameShopOwner=captureLock?.status==='held'&&captureLock.scope==='same_shop'&&ownerStopped&&collectionDeniedBeforeCapture(latest);
 const manualRecovery=collectionManualRecovery(latest),historicalLockRecovery=captureLock?.status==='free'&&(reason==='capture_lock_held'||manualRecovery?.reason_code==='another_shop_owns_capture');
 const historicalRecoveryDisplay=historicalLockRecovery||manualRecovery?.status==='blocked'&&captureLock&&(captureLock.status==='unknown'||captureLock.status==='held'&&(captureLock.scope==='other_shop'||manualRecovery.blocking_shop_id&&manualRecovery.blocking_shop_id!==captureLock.ownerShopId));
 const canRecoverLock=ownerStopped&&(ownerMatches||deniedSameShopOwner)&&collectionManualRecoveryAvailable(latest,mode)&&(!active||active.id===latest?.id&&!['queued','running','validating','host_claiming','awaiting_browser'].includes(active.status)),canResumeSave=(!captureLock||captureLock.status==='free'||ownerMatches&&ownerStopped)&&collectionManualResumeAvailable(latest,mode)&&!active;
 const manualRecoveryBlocked=!historicalLockRecovery&&(manualRecovery?.status==='pending'||manualRecovery?.status==='blocked');
 const canRetryStopped=!active&&!partialPublication&&reason==='storefront_load_timeout'&&latest?.capture_lock_released===true&&collectionReadEvidence(latest).unpublished;
 return {latest,latestBatch,active,blocked,local,recoverable,connection,connecting,startup,login,waitingLogin,storefrontWait,challenge,validating,publishing,publication,publicationRecovery,collectingImages,validatingImages,collectingSku,skuValidating,standaloneSku,singleSku,progress,failure,failureDetails,partialPublication,manualRecovery,captureLock,historicalRecoveryDisplay,canRecoverLock,canResumeSave,canRetryStopped,recoveryBlocked:captureLock?.blocked===true||canRecoverLock||canResumeSave||manualRecoveryBlocked,reviewPending:!active&&collectionQuantityReviewPending(latest),complete:!active&&(latest?.status==='complete'||publishedImagePartial(latest))};
}
export function CollectionSavedData({jobs,shopId,latestJob}){
 const saved=collectionLatestSavedPartial(jobs,shopId);if(!saved||saved.jobId===latestJob?.id||latestJob?.shop_id!==shopId||!collectionReadEvidence(latestJob).unpublished)return null;
 return <div className="collection-completion" aria-label="最近已保存的部分数据"><div><strong>最近已保存：{saved.cards} 张商品（部分采集）</strong><span>采集时间：{saved.observedAt?dataUpdateTime(saved.observedAt):'未记录'}（北京时间）</span><span>{saved.imageText}</span><small>这是上次已保存的数据；本次采集结果单独保留，不代表全店完整覆盖。</small></div><a className="collection-view-data" href={`?pdd_view=warehouse&view=1&tab=dashboard&pdd_shop=${shopId}`}>查看已保存数据</a></div>;
}
export function CollectionRecoveryStatus({recovery,historical=false}){
 if(!recovery)return null;
 return <div className={`collection-manual-recovery-result collection-manual-recovery-${recovery.status}`} role="status"><strong>{historical?'上次异常处理记录':({released:'异常处理完成',pending:'正在处理采集异常',blocked:'占用需要进一步处理'})[recovery.status]}</strong><span>{userMessage(recovery.message,'异常处理状态尚未确认，请刷新核对。')}</span>{!historical&&recovery.blocking_shop_id&&recovery.blocking_shop_id!==recovery.shop_id&&<a href={`?pdd_view=warehouse&view=1&tab=dashboard&pdd_shop=${recovery.blocking_shop_id}#collection-control-${recovery.blocking_shop_id}`}>到{recovery.blocking_shop_name?`“${recovery.blocking_shop_name}”`:'占用店铺'}处理</a>}</div>;
}
export function CollectionCaptureLockStatus({lock,activeJob}){
 if(!lock||lock.status==='free'||lock.scope==='same_shop'&&activeJob?.id===lock.ownerJobId)return null;
 const foreign=lock.scope==='other_shop';
 return <div className="collection-manual-recovery-result collection-manual-recovery-blocked" role="status" aria-label="采集资源占用状态"><strong>{foreign?'其他店铺占用采集资源':lock.status==='unknown'?'采集资源状态待核实':'本店原任务仍占用采集资源'}</strong><span>{foreign?`当前占用：${lock.ownerShopName||'已核实店铺'}。采集资源暂不可用，请到占用店铺核对原任务。`:lock.status==='unknown'?'尚未确认采集资源归属；请刷新进度核对，不要重复启动或处理其他店铺的任务。':'请核对本店原任务后再处理；异常处理只针对当前明确的任务。'}</span>{foreign&&<a href={`?pdd_view=warehouse&view=1&tab=dashboard&pdd_shop=${lock.ownerShopId}#collection-control-${lock.ownerShopId}`}>到{lock.ownerShopName?`“${lock.ownerShopName}”`:'占用店铺'}处理</a>}</div>;
}
export function CollectionSkuHistory({view,shopId,excludeId}){
 const batch=view.latestBatch?.id!==excludeId?collectionCompletion(view.latestBatch,shopId):null;
 const shop=view.latest,shopSummary=!view.active&&shop?.shop_id===shopId?skuSummaryText(shop.sku_summary):'';
 if(view.active||!batch&&!shopSummary)return null;
 return <details className="collection-failure-details"><summary>历史 SKU 采集结果</summary><div>{batch&&<p>{collectionCompletionTitle(batch)} · 结束时间：{batch.completedAt}（北京时间）<br/>{batch.skuSummary}</p>}{shopSummary&&<p>此前全店任务附带的 SKU 结果：{shopSummary}</p>}<p>需要更新规格时，请打开对应商品并点击“采集 SKU”。</p></div></details>;
}
export function CollectionControl(props){return <CollectionControlBody key={props.shopId} {...props}/>;}
export function CollectionProcess({job,shopId}){
 const process=collectionProcess(job,shopId);if(!process)return null;const change=collectionCatalogueChange(job);
 return <div className="collection-process" aria-label="本轮处理流程"><ol>{process.steps.map((step,index)=><li key={step.label} className={`collection-process-${step.state}`} aria-current={['current','review','attention'].includes(step.state)?'step':undefined}><span aria-hidden="true">{step.state==='done'?'✓':index+1}</span><span>{step.label}<small>{({done:'已完成',current:'进行中',review:'待继续保存',attention:'需要处理',pending:'待处理'})[step.state]}</small></span></li>)}</ol>{change&&<small className="collection-catalogue-change">{change.text}</small>}<small>{process.note}</small></div>;
}
export function CollectionProgress({view}){
 const value=collectionProgress(view.singleSku&&view.skuValidating?{...view.active,progress:{...view.active.progress,stage:'sku_validation',phase:'单品 SKU 已读取，正在核验并保存'}}:view.active);
 if(!value)return <span role="status">{view.progress}</span>;
 return <div className="collection-progress" data-reviewed-rows="true">
  <div className="collection-progress-heading" role="status"><span>{view.progress}</span>{value.determinate&&<strong>{value.percent}%</strong>}</div>
  <div className={`collection-progress-track${value.determinate?'':' collection-progress-indeterminate'}`} role="progressbar" aria-label={value.ariaLabel} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value.determinate?value.percent:undefined} aria-valuetext={value.ariaText}>
   {value.segments&&Object.entries(value.segments).map(([kind,width])=><span key={kind} className={`collection-progress-segment collection-progress-${kind}`} style={{width:`${width}%`}} aria-hidden="true"/>)}
  </div>
  {value.note&&<small>{value.note}</small>}
  {value.counts&&<div className="collection-progress-counts">{value.determinate&&!value.current&&value.stageLabel&&<small>{value.stageLabel}</small>}<span>完整 <b>{value.counts.complete}</b></span><span>部分 <b>{value.counts.partial}</b></span><span>失败 <b>{value.counts.failed}</b></span>{value.traversalNote&&<small>{value.traversalNote}</small>}</div>}
  {value.imageCounts&&<div className="collection-progress-counts"><span>{value.imageCounts.text}</span>{value.traversalNote&&<small>{value.traversalNote}</small>}</div>}
 {value.current&&<div className="collection-progress-current">
   <div className="collection-progress-heading"><span>当前商品 · {value.currentStage}</span><small>{value.current.read} / {value.current.total} 个规格 · {value.current.percent}%</small></div>
   <div className="collection-progress-track collection-progress-secondary" role="progressbar" aria-label="当前商品规格读取进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={value.current.percent} aria-valuetext={`${value.current.read} / ${value.current.total} 个规格已读取；不代表图片和价格全部校验成功。`}><span className="collection-progress-segment collection-progress-current-read" style={{width:`${value.current.percent}%`}} aria-hidden="true"/></div>
  </div>}
  <CollectionProcess job={view.active}/>
 </div>;
}
function CollectionControlBody({shopId}){
 const {data,error,busy,fresh,refresh,action}=useCollection(shopId),[notice,setNotice]=useState(''),[entryUrl,setEntryUrl]=useState(''),[completionNotice,setCompletionNotice]=useState(null);
 const completionTracker=useRef({shopId,pending:new Set(),delivered:announcedCollectionJobs});
 const [duplicate,setDuplicate]=useState(null),[checking,setChecking]=useState(false),duplicateControl=useRef({shopId,active:true,busy:false,controller:null,check:null,payload:null});
 if(duplicateControl.current.shopId!==shopId){duplicateControl.current.active=false;duplicateControl.current.controller?.abort();duplicateControl.current={shopId,active:true,busy:false,controller:null,check:null,payload:null};}
 useEffect(()=>{const control=duplicateControl.current;control.active=true;setDuplicate(null);setChecking(false);return()=>{control.active=false;control.controller?.abort();};},[shopId]);
 const view=collectionView(data),disabled=busy||checking||!data||!fresh||Boolean(view.active)||view.recoveryBlocked,lastRead=collectionReadEvidence(view.active||view.latest);
 const reviewJobId=view.reviewPending&&view.latest.shop_id===shopId?view.latest.id:null,{review,error:reviewError}=useCoverageReview(shopId,reviewJobId);
 const completion=!view.active&&completionNotice?.kind==='sku_batch'&&completionNotice.id===view.latestBatch?.id?completionNotice:view.complete||view.partialPublication?collectionCompletion(view.latest,shopId):null;
 const incomplete=completion&&(completion.kind==='partial_publication'||completion.kind!=='sku_batch'&&completion.imageSummary?.status!=='complete'||completion.skuOutcome&&completion.skuOutcome!=='complete');
 const announced=completion&&completionNotice?.id===completion.id;
 useEffect(()=>{if(!fresh)return;const event=collectionCompletionEvent(completionTracker.current,collectionView(data),shopId);if(event)setCompletionNotice(event);},[data,shopId,fresh]);
 const start=async(replacement=false,chosen=null)=>{
  setNotice('');setCompletionNotice(null);
  if(data?.browser_mode!=='local_chrome'||data?.local_worker_available===false&&!view.connection){
   setNotice('采集器未连接，暂时无法启动。');
   return;
  }
  const control=duplicateControl.current;if(disabled||control.busy||!control.active||control.shopId!==shopId)return;
  let payload=chosen?control.payload:{shop_id:shopId,kind:'shop'};
  if(chosen&&(!control.check?.matches.includes(chosen)||control.check.result!=='existing'||chosen.shopId!==shopId||!chosen.verified||chosen.deleted||chosen.active||payload?.shop_id!==shopId))return;
  if(replacement&&!chosen){const url=entryUrl.trim();if(!url){setNotice('请粘贴本店最新分享链接。');return;}payload.entry_url=url;if(Number.isSafeInteger(data?.entry?.revision)&&data.entry.revision>=0)payload.entry_revision=data.entry.revision;}
  control.busy=true;const controller=new AbortController();control.controller?.abort();control.controller=controller;setChecking(true);
  const current=()=>control.active&&duplicateControl.current===control;
  try{if(!chosen){const check=await readShopDuplicate(fetch,{shop_id:shopId},{signal:controller.signal});if(!current())return;if(duplicateNeedsChoice(check)){control.check=check;control.payload=payload;setDuplicate(check);return;}}
   else{const latest=validateCollectionStatus(await api(`/__pdd_collection_status?shop_id=${encodeURIComponent(shopId)}`,undefined,controller.signal),shopId),latestView=collectionView(latest);if(!current())return;if(latestView.active||latestView.recoveryBlocked||latest.browser_mode!=='local_chrome'||latest.local_worker_available===false&&!latestView.connection){control.check=null;setDuplicate(null);setNotice(latestView.active?'这家店已有任务在处理，请查看当前进度。':'本店采集条件已变化，请刷新进度核对。');refresh();return;}}
   if(!current())return;control.check=null;setDuplicate(null);const result=await action('/__pdd_collection_start',payload,job=>{if(job.id&&job.shop_id===shopId)completionTracker.current.pending.add(job.id);});
   if(!current())return;if(result?.job&&['queued','running','validating'].includes(result.job.status))setEntryUrl('');
   if(result?.job?.status==='awaiting_host')setNotice('采集器未连接，暂时无法启动。');
  }catch(error){if(current()&&error.name!=='AbortError')setNotice(error.message);}
  finally{control.busy=false;if(current())setChecking(false);}
 };
 const continueReview=async()=>{
  if(busy||checking||!fresh||view.active||!review?.canContinue||reviewJobId!==review.jobId||shopId!==review.shopId)return;
  setNotice('');setCompletionNotice(null);
  await action('/__pdd_collection_review_continue',collectionReviewPayload(review),job=>{if(!/^collect_[0-9a-f]{32}$/.test(job.id||'')||job.shop_id!==shopId||job.kind!=='shop'||job.trigger!=='coverage_review_recovery'||job.recovery_of!==review.jobId||job.capture_job_id!==review.captureJobId)throw new Error('继续保存任务与本店本轮记录不符，请核对进度。');completionTracker.current.pending.add(job.id);});
 };
 const recover=async()=>{
  if(busy||checking||!fresh||!view.canRecoverLock||view.latest?.shop_id!==shopId||view.manualRecovery?.status==='pending')return;
  setNotice('');await action('/__pdd_collection_recover',{shop_id:shopId,id:view.latest.id});
 };
 const resumeSave=async()=>{
  if(busy||checking||!fresh||view.active||!view.canResumeSave||view.latest?.shop_id!==shopId)return;
  setNotice('');setCompletionNotice(null);const result=await action('/__pdd_collection_resume_save',{shop_id:shopId,id:view.latest.id},job=>{if(job.shop_id===shopId&&job.id)completionTracker.current.pending.add(job.id);});
  if(result?.status==='blocked'&&result.job)setNotice(collectionManualResumeResponse(result,shopId,view.latest.id).message);
 };
 return <section id={`collection-control-${shopId}`} className="collection-control collection-simple" aria-label="本店数据更新" data-reviewed-rows="true">
  <button type="button" className="collection-start" disabled={disabled} onClick={()=>start()}>{checking?'正在核对…':busy?'正在提交…':!fresh&&data?'状态待确认':view.blocked?'开始采集':view.waitingLogin?view.active.cancel_requested?'正在停止…':'等待登录…':view.storefrontWait?'等待店铺加载…':view.startup?view.startup.buttonLabel:view.publication?view.publication.buttonLabel:view.publicationRecovery?view.active.status==='queued'?'等待保存…':'继续保存中…':view.collectingImages?'正在补图…':view.skuValidating?'SKU 校验中…':view.collectingSku?'SKU 采集中…':view.publishing?'更新数据舱…':view.validating?'正在校验…':view.active?.status==='running'?'采集中…':view.canRetryStopped?'重试采集':'开始采集'}</button>
  <ShopDuplicateNotice check={duplicateControl.current.check===duplicate?duplicate:null} busy={busy||checking} onView={(match,options)=>options.task?refresh():window.location.assign(duplicateShopHref(match,window.location.href,options))} onContinue={!view.active?match=>start(false,match):null}/>
  {view.canRecoverLock&&<button type="button" className="collection-manual-recovery-button" disabled={busy||checking||!fresh||view.manualRecovery?.status==='pending'} onClick={recover}>{busy?'正在核对占用…':view.manualRecovery?.status==='pending'?'正在处理异常…':'处理异常'}</button>}
  {view.canResumeSave&&<button type="button" className="collection-manual-recovery-button" disabled={busy||checking||!fresh||Boolean(view.active)} onClick={resumeSave}>{busy?'正在提交保存…':'继续保存已采集数据'}</button>}
  {view.active&&(view.standaloneSku||view.waitingLogin||view.startup?.canCancel||!fresh)&&<button type="button" className="collection-view-data" disabled={busy||view.active.cancel_requested===true} onClick={()=>action('/__pdd_collection_cancel',{shop_id:shopId,id:view.active.id})}>{!fresh?'取消原任务':view.startup?.canCancel?view.active.cancel_requested?'正在取消…':'取消本次采集':view.waitingLogin?view.active.cancel_requested?'正在取消…':'取消采集':view.active.cancel_requested?'正在停止 SKU…':'停止 SKU'}</button>}
  {(error||notice)?<span className="collection-error" role="alert">{error||notice}</span>:fresh&&view.progress?<CollectionProgress view={view}/>:!data?<span role="status">正在核对本店采集状态…</span>:!fresh?<span role="status">当前任务状态尚未确认，请刷新进度，不要重复启动。</span>:view.failure&&!view.manualRecovery?<span className="collection-error" role="alert">{view.failure}</span>:view.complete&&!completion?<span className="collection-error">完成结果待核验</span>:null}
  <CollectionCaptureLockStatus lock={fresh?view.captureLock:view.captureLock?{status:'unknown',scope:'unknown',blocked:true}:null} activeJob={fresh?view.active:null}/>
  <CollectionRecoveryStatus recovery={view.manualRecovery} historical={view.historicalRecoveryDisplay}/>
  <CollectionSavedData jobs={data?.jobs} shopId={shopId} latestJob={view.latest}/>
  {(view.manualRecovery||view.captureLock?.blocked)&&<button type="button" className="collection-view-data" disabled={busy} onClick={refresh}>刷新进度</button>}
  {!fresh&&data&&<small role="status">{lastRead.recorded===null?'最近已读数量尚未载入':`最近确认已读取 ${lastRead.recorded} 张商品`}；当前运行及入库状态待核对。</small>}
  {(error||!fresh&&data)&&!view.manualRecovery&&!view.captureLock?.blocked&&<button type="button" className="collection-view-data" disabled={busy} onClick={refresh}>刷新进度</button>}
  {fresh&&!view.active&&view.failureDetails?.readNote&&<small role="status">{view.failureDetails.readNote}</small>}
  {fresh&&!view.active&&<CollectionProcess job={view.latest} shopId={shopId}/>}
  {reviewJobId&&<div className="collection-review" aria-label="本轮商品记录与保存进度" data-reviewed-rows="true"><strong>商品已读取 · 本轮尚未保存完成</strong>{reviewError?<p role="alert">{reviewError}</p>:!review?<p role="status">正在核对本轮封存记录和本店参考轮…</p>:!review.available?<p>本轮暂不满足继续保存条件，请查看下方原因与处理方式。</p>:<><p className="collection-review-counts">本轮 <b>{review.current}</b> 张 · 上次完整轮 <b>{review.reference}</b> 张 · {review.current===review.reference?'数量不变':review.current>review.reference?<>增加 <b>{review.current-review.reference}</b> 张</>:<>减少 <b>{review.reference-review.current}</b> 张</>}</p><p>商品会新增或下架，按本轮实际记录每日更新，商品数量不是固定目标。历史商品及图片继续保留。</p>{review.missingCards.length>0&&<details><summary>本轮未再看到的商品线索 · {review.missing} 张</summary><ul>{review.missingCards.map((card,index)=><li key={card.observationId??index}>{card.title}<small>{card.observationId!==null?`原卡 #${card.observationId}`:''}{card.salesRaw?` · ${card.salesRaw}`:''}</small></li>)}</ul><small>未出现仅作为变化线索，不单凭本轮记录判定已下架。{review.missingCards.length<review.missing?'这里显示部分差异，完整原始记录仍保留。':''}</small></details>}<p>这轮商品已经读取，可以复用封存继续检查主图 → 保存数据 → 更新数据舱。最后显示“本轮完成”，才算这轮处理结束。</p><button type="button" className="collection-review-continue" disabled={busy||checking||!fresh||Boolean(view.active)||!review.canContinue} onClick={continueReview}>{busy?'正在继续保存…':'继续保存本轮'}</button>{!review.canContinue&&<small>本轮技术检查或任务状态尚不满足继续条件，需处理具体异常。</small>}</>}</div>}
  {fresh&&view.failureDetails&&!error&&!notice&&<details className="collection-failure-details"><summary>查看原因与处理方式</summary><div><p>{view.failureDetails.cause}</p><p><strong>下一步：</strong>{userMessage(view.failureDetails.nextStep,'请刷新采集进度，核对本店本轮记录。').replace('根据下方任务编号检查采集记录','刷新采集进度，核对本店本轮记录')}</p><dl><div><dt>任务状态</dt><dd>{userMessage(view.failureDetails.status,({partial:'部分采集已入库',manual_review:'部分记录已保存，完整性待复核',failed:'本轮未完成',cancelled:'已取消',denied:'请求未启动'})[view.failureDetails.status]||'状态待核对')}</dd></div>{view.failureDetails.endedAt&&<div><dt>结束时间</dt><dd>{dataUpdateTime(view.failureDetails.endedAt)}（北京时间）</dd></div>}</dl></div></details>}
  {view.connection&&!view.active&&completion?.kind!=='sku_batch'&&<small className="collection-browser-settings">请在 Chrome 中检查远程调试连接设置。</small>}
  {fresh&&completion&&!error&&!notice&&<div className={`collection-completion${announced?' collection-completion-new':''}${incomplete?' collection-completion-incomplete':''}`} role={announced?'status':undefined} aria-live={announced?'polite':'off'} aria-atomic="true">
   <span className="collection-completion-mark" aria-hidden="true">{completion.kind==='partial_publication'||completion.imageSummary&&completion.imageSummary.status!=='complete'||completion.skuOutcome&&completion.skuOutcome!=='complete'?'!':'✓'}</span>
   <div><strong>{collectionCompletionTitle(completion,announced)}</strong><span>{completion.kind==='sku_batch'?'本轮规格采集':completion.count===null?'本店商品':completion.kind==='partial_publication'?`本轮已读 ${completion.count} 张商品`:`本店 ${completion.count} 张商品`} · {completion.kind==='sku_batch'||completion.kind==='partial_publication'||completion.imageSummary&&completion.imageSummary.status!=='complete'?'结束':'完成'}时间：{completion.completedAt}（北京时间）</span>{completion.coverageNote&&<span>{completion.coverageNote}</span>}{completion.imageSummary&&<span>{completion.imageSummary.text}</span>}{completion.skuSummary&&<span>{completion.skuSummary}</span>}</div>
   <button type="button" className="collection-view-data" onClick={()=>window.location.reload()}>查看最新数据</button>
  </div>}
  <CollectionSkuHistory view={view} shopId={shopId} excludeId={completion?.kind==='sku_batch'?completion.id:null}/>
  {view.recoverable&&<form className="collection-recovery" onSubmit={event=>{event.preventDefault();start(true);}}>
   <label htmlFor={`collection-entry-${shopId}`}>粘贴本店最新分享链接</label>
   <div className="collection-recovery-entry"><input id={`collection-entry-${shopId}`} type="url" value={entryUrl} placeholder="https://mobile.yangkeduo.com/…" autoComplete="off" disabled={disabled} onChange={event=>{duplicateControl.current.check=null;duplicateControl.current.payload=null;setDuplicate(null);setEntryUrl(event.target.value);}}/><button type="submit" disabled={disabled||!entryUrl.trim()}>更新链接并采集</button></div>
  </form>}
 </section>;
}

export function SkuDialog({row,shopId,onClose}){
 return <Dialog open={Boolean(row)} onClose={onClose} title="商品 SKU" expanded>{row&&<SkuPanel key={`${shopId}:${row.observation_id}`} row={row} shopId={shopId}/>}</Dialog>;
}
export function SkuPanel({row,shopId=row?.shop_id}){
 const {data,error,busy,fresh,refresh,action}=useCollection(shopId,row.observation_id);
 const view=skuView(data,row,shopId),capture=view.capture,variants=capture?.variants||[];
 const activeProgress=fresh&&view.active?collectionView({browser_mode:data?.browser_mode,jobs:[view.active]}):null;
 const start=()=>fresh?action('/__pdd_collection_start',{shop_id:shopId,kind:'sku',observation_id:row.observation_id}):null;
 return <div className="pdd-sku-panel" data-reviewed-rows="true">
  <div className="sku-heading"><div><h3 title={row.title}>{productDisplayName(row.title)}</h3><small>原卡 #{row.observation_id} · SKU 价格以采集时页面展示为准</small></div>{view.eligible&&<button type="button" className="sku-refresh" disabled={!data||!fresh||busy||!!view.active||!!view.pipelineActive||data.browser_mode!=='local_chrome'} onClick={start}>{busy?'正在提交…':!fresh&&data?'状态待确认':activeProgress?.waitingLogin?view.active.cancel_requested?'正在停止…':'等待登录…':view.validating||activeProgress?.skuValidating?'SKU 校验中…':view.active?'SKU 采集中…':view.pipelineActive?'全店任务进行中…':capture?'重新采集 SKU':'采集 SKU'}</button>}</div>
  {error&&<p className="sku-alert" role="alert">{error}</p>}
  {!fresh&&data&&<p className="sku-alert" role="status">当前 SKU 任务状态尚未确认，保留上次结果；请刷新进度，不要重复启动。</p>}
  {(error||!fresh&&data)&&<button type="button" className="sku-refresh" disabled={busy} onClick={refresh}>刷新进度</button>}
  {!data&&!error&&<p className="sku-note" role="status">正在读取 SKU 数据…</p>}
  {activeProgress&&<CollectionProgress view={activeProgress}/>}
  {activeProgress?.waitingLogin&&<button type="button" className="sku-refresh" disabled={busy||view.active.cancel_requested===true} onClick={()=>action('/__pdd_collection_cancel',{shop_id:shopId,id:view.active.id})}>{view.active.cancel_requested?'正在取消…':'取消采集'}</button>}
  {fresh&&!view.active&&view.pipelineActive&&<p className="sku-alert" role="status">{view.validating?'SKU 已读取，正在备份并校验保存。':view.pipelineActive.kind==='sku_batch'||Number.isSafeInteger(view.pipelineActive.progress?.sku_total)?'已有 SKU 任务正在运行，请等待结束。':'全店商品和主图正在采集；结束后可点击“采集 SKU”读取本商品。'}</p>}
  {view.failure&&(view.failureIsHistorical?<details className="sku-source"><summary>上次 SKU 采集结果</summary><p>{view.failure}{capture?' 下方保留上次已保存结果。':''}</p></details>:<p className="sku-alert" role="alert">{view.failure}{capture?' 下方保留上次已保存结果。':''}</p>)}
  {capture?<>
   <div className="sku-status"><strong>{variants.length} 个规格 · {view.coverage.complete?'完整采集':'部分采集'}</strong><span>更新于 <time dateTime={capture.observed_at}>{dataUpdateTime(capture.observed_at)}</time>（北京时间）</span></div>
   {view.stale&&<p className="sku-alert">这是上次保存的 SKU，早于当前商品清单；可重新采集更新。</p>}
   <p className="sku-note">点击“重新采集 SKU”才会重新读取本商品；采集期间保留已保存结果。</p>
   {!view.coverage.complete&&<p className="sku-note">{!view.coverage.catalogComplete?'部分规格尚未读取或目录完整性待核验。':''}待补图片 {view.coverage.missingImages}／当前价未显示 {view.coverage.missingCurrentPrices}。下表仅展示已保存结果。</p>}
   <div className="sku-table-wrap"><table className="sku-table" aria-label="商品 SKU 图片与价格" data-reviewed-rows="true"><thead><tr><th>图片</th><th>规格</th><th className="sku-price">原始价</th><th className="sku-price">当前价格</th><th>状态</th></tr></thead><tbody>{variants.map((variant,index)=><tr key={variant.sku_id||`${skuSpecs(variant)}:${index}`}>
    <td>{variant.image_data_url?<ZoomableImage className="sku-image" src={variant.image_data_url} alt={skuSpecs(variant)}/>:<span className="sku-image-missing">暂无图片</span>}</td>
    <td className="sku-spec">{(variant.specs||[]).map((spec,i)=><div key={`${spec.name}:${i}`}>{spec.name}：{spec.value}</div>)}{variant.sku_id&&<small>SKU {variant.sku_id}</small>}</td>
    <td className="sku-price" title={variant.original_price_raw||'页面未显示该规格原始价'}>{skuPrice(variant,'original')}{variant.original_price_label&&<small>{variant.original_price_label}</small>}</td>
    <td className="sku-price" title={variant.current_price_raw||variant.price_raw||'页面未显示该规格当前价'}><strong>{skuPrice(variant)}</strong>{variant.current_price_label&&<small>{variant.current_price_label}</small>}</td>
    <td>{variant.available===false?'不可购买':variant.available===true?'可购买':'未确认'}</td>
   </tr>)}</tbody></table></div>
   <p className="sku-note">原始价按页面标注区分券前价、原价或划线价；未显示时标为“未显示”。</p>
   <details className="sku-source"><summary>采集来源</summary><p>{capture.row_scope_note||(capture.identity_basis==='current_unique_card_candidate'?'按当前同标题同图候选读取，商品对应关系待确认。':'当前商品规格页面')}</p><p>商品 ID：{capture.goods_id||'未记录'} · 记录：{capture.capture_id}</p><p>{capture.goods_url}</p></details>
  </>:data&&!view.active&&!view.pipelineActive&&(!view.failure||view.failureIsHistorical)&&!error&&<p className="sku-note">{view.eligible?'尚未采集此商品 SKU。点击“采集 SKU”后才会读取本商品规格图片和价格。':'仅采集销量 1–10 和超过 10 件的商品 SKU。'}</p>}
 </div>;
}
