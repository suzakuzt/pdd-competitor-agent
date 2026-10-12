import React,{useEffect,useRef,useState} from 'react';
import {CollectionProgress,CollectionProcess,CollectionSkuHistory,CollectionRecoveryStatus,CollectionCaptureLockStatus,CollectionSavedData,collectionView,collectionCompletion,collectionCompletionTitle} from './CollectionControls.jsx';
import {readCollectionJson,validateCollectionStatus} from './collection-request.js';
import {collectionReadEvidence,collectionManualRecoveryResponse,collectionManualResumeResponse} from './collection-progress.js';
import {ShopDuplicateNotice} from './ShopDuplicateNotice.jsx';
import {readShopDuplicate,duplicateNeedsChoice,duplicateShopHref} from './shop-duplicate-model.js';

export function agentCollectionShopReady(queries,shopId){
 if(typeof shopId!=='string'||!shopId||!(queries?.runs?.rows||[]).some(run=>run.shop_id===shopId&&typeof run.run_id==='string'&&run.run_id))return false;
 if(queries.competitor_shops&&!queries.competitor_shops.rows?.some(shop=>shop.shop_id===shopId))return false;
 return !(queries.competitor_targets?.rows||[]).some(target=>target.shop_id===shopId&&(target.identity_conflict===true||target.status==='needs_identity'));
}

export function agentCollectionStatus(data,shopId){
 return validateCollectionStatus(data,shopId);
}

export function agentCollectionSkillPrompt(){
 return '使用 $pdd-collect 采集店铺：【填写店铺完整名称或编号】。\n请先核对我指定的采集目标，只将结果更新到该店铺，不默认使用当前分析店铺。\n已有目标店铺采集任务时只查看进度，不重复提交。';
}

async function collectionJson(url,options={}){
 const {data,httpStatus}=await readCollectionJson(fetch,url,options);return {data,status:httpStatus};
}

export function AgentCollectionShortcut({shopId,shopName,queries,captureNotice=''}){
 const ready=agentCollectionShopReady(queries,shopId),captureBlocked=Boolean(captureNotice);
 const [loaded,setLoaded]=useState(null),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[skillCopy,setSkillCopy]=useState(null),[fresh,setFresh]=useState(false);
 const [duplicate,setDuplicate]=useState(null);
 const sessionRef=useRef(null);
 if(!sessionRef.current||sessionRef.current.shopId!==shopId||sessionRef.current.ready!==ready||sessionRef.current.captureBlocked!==captureBlocked){
  if(sessionRef.current)sessionRef.current.active=false;
  sessionRef.current={shopId,ready,captureBlocked,active:true,busy:false,revision:0,fresh:false};
 }
 const session=sessionRef.current,isCurrent=()=>session.active&&sessionRef.current===session;
 const url=`/__pdd_collection_status?shop_id=${encodeURIComponent(shopId||'')}`;
 useEffect(()=>{
  session.active=true;session.fresh=false;session.noticeFromStart=false;session.duplicate=null;setDuplicate(null);setLoaded(null);setFresh(false);setNotice('');setBusy(false);setSkillCopy(null);
  if(!ready||captureBlocked)return ()=>{session.active=false;};
  let loading=false;
  const load=async()=>{
   if(loading||session.busy||!isCurrent())return;loading=true;const revision=session.revision,controller=new AbortController();session.controller=controller;
   try{const {data}=await collectionJson(url,{signal:controller.signal});const value=agentCollectionStatus(data,shopId);if(isCurrent()&&revision===session.revision){session.fresh=true;setLoaded({session,shopId,value});setFresh(true);if(!session.noticeFromStart)setNotice('');}}
   catch(error){if(isCurrent()&&revision===session.revision){session.fresh=false;setFresh(false);if(error.name!=='AbortError')setNotice(error.message);}}
   finally{loading=false;}
  };
  session.load=load;load();const timer=setInterval(load,2500);
  return ()=>{session.active=false;session.controller?.abort();session.startController?.abort();clearInterval(timer);};
 },[shopId,ready,captureBlocked]);
 const data=ready&&loaded?.session===session&&loaded.shopId===shopId?loaded.value:null,view=collectionView(data),confirmed=fresh&&session.fresh,lastRead=collectionReadEvidence(view.active||view.latest);
 const completion=confirmed&&(view.complete||view.partialPublication)?collectionCompletion(view.latest,shopId):null;
 const skillPrompt=agentCollectionSkillPrompt(),copyState=skillCopy?.session===session?skillCopy:null;
 const copySkill=async()=>{
  if(!skillPrompt||!isCurrent()||session.copyBusy)return;
  session.copyBusy=true;setSkillCopy({session,phase:'copying'});
  try{
   if(!navigator.clipboard?.writeText)throw new Error('clipboard unavailable');
   await navigator.clipboard.writeText(skillPrompt);
   if(isCurrent())setSkillCopy({session,phase:'copied'});
  }catch{if(isCurrent())setSkillCopy({session,phase:'manual'});}
  finally{session.copyBusy=false;}
 };
 const start=async(chosen=null)=>{
  if(captureBlocked||!ready||!data||!session.fresh||session.busy||!isCurrent()||view.active||view.recoveryBlocked)return;
  if(chosen&&(!session.duplicate?.matches.includes(chosen)||session.duplicate.result!=='existing'||chosen.shopId!==shopId||!chosen.verified||chosen.deleted||chosen.active))return;
  session.busy=true;session.revision++;session.noticeFromStart=false;setBusy(true);setNotice('');
  const controller=new AbortController();session.startController=controller;
  try{
   // Recheck after the click: the other capture control may have started a task.
   const status=await collectionJson(url,{signal:controller.signal});if(!isCurrent())return;
   const current=agentCollectionStatus(status.data,shopId),currentView=collectionView(current);session.fresh=true;setFresh(true);setLoaded({session,shopId,value:current});
   if(currentView.active||currentView.recoveryBlocked)return;
   if(current.browser_mode!=='local_chrome'||current.local_worker_available===false&&!currentView.connection){session.noticeFromStart=true;setNotice('采集器未连接，暂时无法启动。');return;}
   if(currentView.recoverable){session.noticeFromStart=true;setNotice('请在上方采集区域更新本店链接后再采集。');return;}
   if(!chosen){const check=await readShopDuplicate(fetch,{shop_id:shopId},{signal:controller.signal});if(!isCurrent())return;if(duplicateNeedsChoice(check)){session.duplicate=check;setDuplicate({session,check});return;}}
   session.duplicate=null;setDuplicate(null);
   session.fresh=false;setFresh(false);const result=await collectionJson('/__pdd_collection_start',{method:'POST',body:JSON.stringify({shop_id:shopId,kind:'shop'}),signal:controller.signal});if(!isCurrent())return;
   const job=result.data.job;
   if(result.status!==202||typeof job?.id!=='string'||!job.id||job.id.length>80||job.shop_id!==shopId||!['shop','sku','sku_batch'].includes(job.kind)||!['queued','running','validating','host_claiming','awaiting_browser','manual_review'].includes(job.status))throw new Error('采集服务未确认本店任务，请核对上方采集状态后再操作。');
   session.fresh=true;setFresh(true);setLoaded({session,shopId,value:{...current,...(job.kind==='shop'?{latest_job:job}:job.kind==='sku_batch'?{latest_sku_batch_job:job}:{}),jobs:[job,...current.jobs.filter(item=>item.id!==job.id)]}});
  }catch(error){if(isCurrent()){session.fresh=false;setFresh(false);if(error.name!=='AbortError'){session.noticeFromStart=true;setNotice(error.message);}}}
  finally{session.busy=false;if(isCurrent())setBusy(false);}
 };
 const handleRecovery=async(resume=false)=>{
  if(captureBlocked||!ready||!data||!session.fresh||session.busy||!isCurrent()||!(resume?view.canResumeSave:view.canRecoverLock)||view.manualRecovery?.status==='pending'||view.latest?.shop_id!==shopId||resume&&view.active)return;
  const jobId=view.latest.id;session.busy=true;session.revision++;session.noticeFromStart=false;setBusy(true);setNotice('');
  const controller=new AbortController();session.startController=controller;let accepted=false;
  try{
   const status=await collectionJson(url,{signal:controller.signal});if(!isCurrent())return;
   const current=agentCollectionStatus(status.data,shopId),currentView=collectionView(current);session.fresh=true;setFresh(true);setLoaded({session,shopId,value:current});
   if(!(resume?currentView.canResumeSave&&!currentView.active:currentView.canRecoverLock)||currentView.latest?.id!==jobId||currentView.manualRecovery?.status==='pending'){session.noticeFromStart=true;setNotice('本店任务状态已变化，请核对当前进度后再处理。');return;}
   session.fresh=false;setFresh(false);
   const result=await collectionJson(resume?'/__pdd_collection_resume_save':'/__pdd_collection_recover',{method:'POST',body:JSON.stringify({shop_id:shopId,id:jobId}),signal:controller.signal});if(!isCurrent())return;
   const recovery=resume?collectionManualResumeResponse(result.data,shopId,jobId):collectionManualRecoveryResponse(result.data,shopId,jobId),update=job=>job?.id===jobId?{...job,manual_recovery:recovery,...(recovery.status==='released'?{capture_lock_released:true}:{})}:job;
   const jobs=current.jobs.map(update),value={...current,...(Object.hasOwn(current,'latest_job')?{latest_job:update(current.latest_job)}:{}),jobs};
   if(resume&&result.data.job){value.latest_job=result.data.job;value.jobs=[result.data.job,...jobs.filter(job=>job.id!==result.data.job.id)];if(recovery.status==='blocked'){session.noticeFromStart=true;setNotice(recovery.message);}}
   setLoaded({session,shopId,value});accepted=true;
  }catch(error){if(isCurrent()){session.fresh=false;setFresh(false);if(error.name!=='AbortError'){session.noticeFromStart=true;setNotice(error.message);}}}
  finally{session.busy=false;if(isCurrent()){setBusy(false);if(accepted)await session.load?.();}}
 };
 const recover=()=>handleRecovery(false),resumeSave=()=>handleRecovery(true);
 const cancelStartup=async()=>{
  if(!ready||captureBlocked||!isCurrent()||session.busy||!session.fresh||!view.startup?.canCancel||!view.active||view.active.shop_id!==shopId||view.active.cancel_requested===true)return;
  session.busy=true;session.fresh=false;session.revision++;session.noticeFromStart=false;session.controller?.abort();setBusy(true);setFresh(false);setNotice('');
  const controller=new AbortController();session.startController=controller;let accepted=false;
  try{await collectionJson('/__pdd_collection_cancel',{method:'POST',body:JSON.stringify({shop_id:shopId,id:view.active.id}),signal:controller.signal});if(!isCurrent())return;accepted=true;}
  catch(error){if(isCurrent()&&error.name!=='AbortError'){session.noticeFromStart=true;setNotice(error.message);}}
  finally{session.busy=false;if(isCurrent()){setBusy(false);if(accepted)await session.load?.();}}
 };
 return <div className="pdd-agent-capture" data-reviewed-rows="true">
  <div className="pdd-agent-capture-action"><button type="button" className="pdd-agent-capture-start" disabled={captureBlocked||!ready||!data||!confirmed||busy||Boolean(view.active)||view.recoveryBlocked} onClick={()=>start()}>{busy?'正在提交…':!confirmed&&data?'状态待确认':view.startup?view.startup.buttonLabel:view.canRetryStopped?'重试采集':'采集当前店铺'}</button>{view.canRecoverLock&&<button type="button" className="collection-manual-recovery-button" disabled={busy||!confirmed||captureBlocked||view.manualRecovery?.status==='pending'} onClick={recover}>{busy?'正在核对占用…':view.manualRecovery?.status==='pending'?'正在处理异常…':'处理异常'}</button>}{view.canResumeSave&&<button type="button" className="collection-manual-recovery-button" disabled={busy||!confirmed||captureBlocked||Boolean(view.active)} onClick={resumeSave}>{busy?'正在提交保存…':'继续保存已采集数据'}</button>}<button type="button" className="pdd-agent-skill-copy" disabled={!skillPrompt||copyState?.phase==='copying'} onClick={copySkill}>{copyState?.phase==='copying'?'正在复制…':'复制 Skill 指令'}</button><small>当前店铺：{shopName||shopId||'尚未选择店铺'}</small></div>
  <ShopDuplicateNotice check={duplicate?.session===session?duplicate.check:null} busy={busy} onView={(match,options)=>options.task?session.load?.():window.location.assign(duplicateShopHref(match,window.location.href,options))} onContinue={!view.active?match=>start(match):null}/>
  {captureNotice&&<p role="status">{captureNotice}</p>}
  {confirmed&&view.startup?.canCancel&&view.active&&<button type="button" disabled={busy||view.active.cancel_requested===true} onClick={cancelStartup}>{view.active.cancel_requested?'正在取消…':'取消本次采集'}</button>}
  <p className="pdd-agent-skill-hint">在 Codex 说：采集店铺“完整店铺名称”。采集目标由你指定，与当前分析店铺独立。</p>
  {copyState?.phase==='copied'&&<div className="pdd-agent-skill-manual"><p className="pdd-agent-skill-feedback" role="status">已复制，粘贴到 Codex 后填写采集店铺，再发送。</p><details className="pdd-agent-skill-hint"><summary>查看调用指令</summary><textarea aria-label="采集 Skill 指令" readOnly rows={3} value={skillPrompt} onFocus={event=>event.currentTarget.select()}/></details></div>}
  {copyState?.phase==='manual'&&<div className="pdd-agent-skill-manual"><p className="pdd-agent-skill-feedback" role="status">自动复制未成功，请复制下面的指令，填写采集店铺后发给 Codex。</p><textarea aria-label="采集 Skill 指令" readOnly rows={3} value={skillPrompt} onFocus={event=>event.currentTarget.select()}/></div>}
  {!ready?<p className="pdd-agent-warning" role="status">先选择已核实且已有采集数据的店铺。</p>:!confirmed&&data?<p className="pdd-agent-warning" role="status">{notice||'当前任务状态尚未确认，请刷新进度，不要重复启动。'}</p>:view.active?<CollectionProgress view={view}/>:notice?<p className="pdd-agent-warning" role="alert">{notice}</p>:!data?<p className="pdd-agent-notice" role="status">正在核对本店采集状态…</p>:view.failure&&!view.manualRecovery?<p className="pdd-agent-warning" role="alert">{view.failure}</p>:view.complete&&!completion?<p className="pdd-agent-warning" role="status">完成结果待核验</p>:null}
  <CollectionCaptureLockStatus lock={confirmed?view.captureLock:view.captureLock?{status:'unknown',scope:'unknown',blocked:true}:null} activeJob={confirmed?view.active:null}/>
  <CollectionRecoveryStatus recovery={view.manualRecovery} historical={view.historicalRecoveryDisplay}/>
  <CollectionSavedData jobs={data?.jobs} shopId={shopId} latestJob={view.latest}/>
  {!confirmed&&data&&<small role="status">{lastRead.recorded===null?'最近已读数量尚未载入':`最近确认已读取 ${lastRead.recorded} 张商品`}；当前运行及入库状态待核对。</small>}
  {(notice||!confirmed&&data||view.manualRecovery||view.captureLock?.blocked)&&<button type="button" disabled={busy} onClick={()=>session.load?.()}>刷新进度</button>}
  {confirmed&&!view.active&&view.failureDetails?.readNote&&<small role="status">{view.failureDetails.readNote}</small>}
  {confirmed&&!view.active&&<CollectionProcess job={view.latest} shopId={shopId}/>}
  {confirmed&&view.reviewPending&&<p><a href={`#collection-control-${shopId}`}>查看本轮商品记录，继续保存本轮</a>。商品已读取，无需重新采集；后续采集按当天实际商品数量更新。</p>}
  {confirmed&&view.failureDetails&&!view.active&&!notice&&<details className="pdd-agent-tools"><summary>查看采集原因与处理方式</summary><p>{view.failureDetails.cause}</p><p>{view.failureDetails.nextStep}</p></details>}
  {completion&&!view.active&&!notice&&<div className="pdd-agent-capture-result" role="status"><strong>{collectionCompletionTitle(completion)}</strong>{completion.coverageNote&&<small>{completion.coverageNote}</small>}{completion.imageSummary&&<small>{completion.imageSummary.text}</small>}{completion.skuSummary&&<small>{completion.skuSummary}</small>}<button type="button" onClick={()=>window.location.reload()}>查看最新数据</button></div>}
  {confirmed&&!notice&&<CollectionSkuHistory view={view} shopId={shopId}/>}
 </div>;
}
