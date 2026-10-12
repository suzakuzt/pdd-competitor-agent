import {userMessage} from './business-presentation.js';
import React,{useEffect,useRef,useState} from 'react';
import {Dialog} from '../../data-app-public.jsx';
import {readCollectionJson} from './collection-request.js';
import {collectionReadEvidence,collectionPublicationPending,collectionStorefrontWait,collectionStoppedCause,collectionPartialPublication} from './collection-progress.js';
import './shop-intake.css';
import {ShopDuplicateNotice} from './ShopDuplicateNotice.jsx';
import {readShopDuplicate,duplicateNeedsChoice,duplicateShopHref,startDuplicateUpdate,readDuplicateTask} from './shop-duplicate-model.js';
import {safeIntakeLink} from './shop-intake-model.js';

const active=job=>['queued','waiting_maintenance','running'].includes(job?.status);
const stopped=job=>['failed','manual_review','cancelled','interrupted','needs_login','needs_browser','needs_url','partial'].includes(job?.status);
export function onboardingIdentified(job){return Boolean(/^shop_[0-9a-f]{24}$/.test(job?.shop_id||'')&&typeof job?.identified_at==='string'&&Number.isFinite(Date.parse(job.identified_at))&&(!job.job||job.job.kind!=='shop'||job.job.shop_id===job.shop_id));}
export function onboardingFailure(job){
 const reason=job?.reason??job?.job?.reason,detail=typeof reason==='object'&&reason?reason:job?.reason_detail??job?.job?.reason_detail,code=typeof reason==='string'?reason:typeof detail?.code==='string'?detail.code:'',message=typeof detail?.message==='string'?detail.message:typeof job?.message==='string'?job.message:typeof job?.job?.message==='string'?job.job.message:'';
 const failureMessages={document_layout_changed:'采集时检测到商品页面结构变化，因此暂停了本轮采集；店铺身份已保留。',column_relative_layout_changed:'采集时检测到商品卡片的列位置变化，因此暂停了本轮采集；店铺身份已保留。',three_frontier_reads_without_ready_progress:'连续读取仍未确认下一批商品已加载完成，因此暂停本轮采集；已读取数据和店铺身份保留。',three_boundary_reads_without_ready_progress:'连续读取仍未确认店铺列表已完整加载，因此暂停本轮采集；已读取数据和店铺身份保留。',scroll_beyond_read_coverage:'页面滚动位置超过本轮允许范围，因此暂停采集；已读记录和店铺身份保留。',storefront_load_timeout:'等待下一批商品已达到时限，仍未确认新增商品或列表结束，因此本轮采集已停止；原始记录和店铺身份保留，本轮未完整采集、未入库，不会自动重新采集。'},generic=!message.trim()||/^(?:需|需要)人工复核[。.!！]?$/.test(message.trim());
 const partial=job?.job&&job.job.shop_id===job.shop_id?collectionPartialPublication(job.job,job.shop_id):null;
 if(job?.job&&job.job.shop_id===job.shop_id&&collectionPublicationPending(job.job))return {code,message:'本轮商品已封存，保存结果待复核；请继续原保存任务，无需重新采集。'};
 if(partial)return {code,message:partial.note};
 const stoppedCause=['failed','partial','manual_review','interrupted','cancelled'].includes(job?.status)&&job?.job&&job.job.shop_id===job.shop_id?collectionStoppedCause(job.job):null;
 return {code,message:stoppedCause?.message||(generic&&Object.hasOwn(failureMessages,code)?failureMessages[code]:message)};
}
export function validateOnboarding(data,scope={}){
 if(!data||typeof data!=='object'||typeof data.status!=='string')throw new Error('未读取到有效的采集进度。');
 if(data.status==='idle'){
  if(!data.id&&!scope.id&&scope.targetId&&data.target_id===scope.targetId)return data;
  throw new Error('采集任务与指定店铺不一致，已停止读取。');
 }
 if(!/^onboard_[0-9a-f]{32}$/.test(data.id||'')||!/^target_[0-9a-f]{24}$/.test(data.target_id||'')||scope.id&&data.id!==scope.id||scope.targetId&&data.target_id!==scope.targetId)throw new Error('采集任务与指定店铺不一致，已停止读取。');
 if(scope.shopId&&data.shop_id!==scope.shopId||data.job?.kind==='shop'&&data.job.shop_id!==data.shop_id)throw new Error('采集任务与指定店铺身份不一致，已停止读取。');
 if(scope.retryOf&&data.id!==scope.retryOf&&data.retry_of!==scope.retryOf)throw new Error('重试采集结果与本次任务不一致，已停止读取。');
 return data;
}
export function onboardingDataHref(job,currentHref){
 const partial=job?.job&&job.job.shop_id===job.shop_id?collectionPartialPublication(job.job,job.shop_id):null;
 if(!partial&&(!['complete','partial'].includes(job?.status)||job.job?.dashboard_built!==true||job.job?.shop_id!==job.shop_id||!/^shop_[0-9a-f]{24}$/.test(job.shop_id||'')))return null;
 const url=new URL(currentHref);url.searchParams.set('pdd_view','warehouse');url.searchParams.set('pdd_shop',job.shop_id);url.searchParams.delete('pdd_target');url.searchParams.delete('f.run_id');return url.pathname+url.search+url.hash;
}
function useOnboarding(targetId='',onChange,seed=null,shopId=''){
 const [job,setJob]=useState(null),[error,setError]=useState(''),[submitting,setSubmitting]=useState(false),[fresh,setFresh]=useState(false),[action,setAction]=useState('');
 const [duplicate,setDuplicate]=useState(null);
 const changed=useRef(onChange);changed.current=onChange;
 const control=useRef({alive:true,busy:false,timer:null,controller:null,job:null,revision:0});
 useEffect(()=>{const c={alive:true,busy:false,timer:null,controller:new AbortController(),job:null,revision:0,fresh:false,duplicate:null};control.current=c;setJob(null);setDuplicate(null);setError('');setSubmitting(false);setFresh(false);setAction('');if(seed&&shopId){try{const value=validateOnboarding(seed,{targetId,shopId});if(onboardingIdentified(value)){c.job=value;setJob(value);}}catch{}}if(targetId)poll(c,{targetId,...(shopId?{shopId}:{})});return()=>{c.alive=false;clearTimeout(c.timer);c.controller.abort();};},[targetId,shopId]);
 const request=async(c,path,payload)=>(await readCollectionJson(fetch,path,{...(payload?{method:'POST',body:JSON.stringify(payload)}:{}),signal:c.controller.signal})).data;
 const accept=(c,value)=>{c.job=value;c.fresh=true;c.uncertainRetry=null;setJob(value);setFresh(true);setError('');changed.current?.(value);};
 async function poll(c,scope){
  clearTimeout(c.timer);const revision=c.revision;
  try{const suffix=scope.id?`id=${encodeURIComponent(scope.id)}`:`target_id=${encodeURIComponent(scope.targetId)}`;const value=validateOnboarding(await request(c,`/__pdd_collection_onboard?${suffix}`),scope);if(!c.alive||revision!==c.revision)return;if(value.status==='idle'&&onboardingIdentified(c.job))throw new Error('本店身份已保留，但未读到对应的采集任务，请刷新核对。');accept(c,value);if(active(value))c.timer=setTimeout(()=>poll(c,{id:value.id,targetId:value.target_id,...(shopId?{shopId}:{})}),2500);}
  catch(e){if(c.alive&&revision===c.revision){c.fresh=false;setFresh(false);setError(e.name==='AbortError'?'本次进度读取已中断，当前任务状态尚未确认。请刷新进度。':e.message);}}
 }
 const start=async(payload)=>{
  const c=control.current;if(!c.alive||c.busy||active(c.job))return;if(onboardingIdentified(c.job)){setError('本店身份已识别，请使用本店采集操作；无需重新识别。');return;}c.busy=true;c.revision++;clearTimeout(c.timer);c.controller.abort();c.controller=new AbortController();setSubmitting(true);setAction('identify');setError('');
  try{const value=validateOnboarding(await request(c,'/__pdd_collection_onboard',payload),{targetId:payload.target_id});if(!c.alive)return;accept(c,value);if(active(value))c.timer=setTimeout(()=>poll(c,{id:value.id,targetId:value.target_id}),800);}
  catch(e){if(c.alive)setError(e.name==='AbortError'?'请求等待超时，请刷新进度确认，不要重复提交。':e.message);}
  finally{c.busy=false;if(c.alive)setSubmitting(false);}
 };
 const refresh=()=>{const c=control.current;if(c.busy)return;c.revision++;c.fresh=false;setFresh(false);c.controller.abort();c.controller=new AbortController();const scope=c.uncertainRetry?{targetId:c.job.target_id,shopId:c.job.shop_id,retryOf:c.uncertainRetry}:c.job?.id?{id:c.job.id,targetId:c.job.target_id,...(shopId?{shopId}:{})}:targetId?{targetId,...(shopId?{shopId}:{})}:null;if(scope)poll(c,scope);};
 const cancel=async()=>{const c=control.current;if(!c.job?.id||c.busy)return;c.busy=true;c.fresh=false;setFresh(false);c.revision++;clearTimeout(c.timer);c.controller.abort();c.controller=new AbortController();try{const value=validateOnboarding(await request(c,'/__pdd_collection_onboard_cancel',{id:c.job.id}),{id:c.job.id,targetId:c.job.target_id});if(c.alive){accept(c,value);if(active(value))c.timer=setTimeout(()=>poll(c,{id:value.id,targetId:value.target_id}),800);}}catch(e){if(c.alive){c.fresh=false;setFresh(false);setError(e.message);}}finally{c.busy=false;}};
 const collect=async(retry=false,chosen=null)=>{
  const c=control.current;if(!c.alive||c.busy||!c.fresh||!c.job)return;const allowed=retry?stopped(c.job)&&onboardingIdentified(c.job)&&c.job.can_retry_collection===true:c.job.status==='ready'&&c.job.can_collect!==false;if(!allowed)return;const previous=c.job;
  if(chosen&&(retry||c.duplicate!==duplicate||duplicate?.result!=='existing'||!duplicate.matches.includes(chosen)||!chosen.verified||chosen.deleted||chosen.active||chosen.shopId!==previous.shop_id))return;
  c.busy=true;c.fresh=false;c.uncertainRetry=retry?previous.id:null;setFresh(false);const revision=++c.revision;clearTimeout(c.timer);c.controller.abort();c.controller=new AbortController();setSubmitting(true);setAction('collect');setError('');
  try{
   if(!retry&&!chosen){const check=await readShopDuplicate(fetch,{target_id:previous.target_id},{signal:c.controller.signal});if(!c.alive||revision!==c.revision)return;if(duplicateNeedsChoice(check)){c.duplicate=check;c.fresh=true;setDuplicate(check);setFresh(true);return;}}
   if(!c.alive||revision!==c.revision)return;c.duplicate=null;setDuplicate(null);
   const value=validateOnboarding(await request(c,'/__pdd_collection_onboard_collect',{id:previous.id,...(retry?{retry:true}:{})}),{...(!retry?{id:previous.id}:{}),targetId:previous.target_id,shopId:previous.shop_id});if(retry&&(value.id===previous.id||value.retry_of!==previous.id))throw new Error('重试采集结果与本次任务不一致，已停止读取。');if(c.alive&&revision===c.revision){accept(c,value);if(active(value))c.timer=setTimeout(()=>poll(c,{id:value.id,targetId:value.target_id,shopId:value.shop_id}),800);}
  }catch(e){if(c.alive&&revision===c.revision)setError(e.name==='AbortError'?'采集请求等待超时，请刷新进度确认，不要重复提交。':e.message);}
  finally{c.busy=false;if(c.alive&&revision===c.revision)setSubmitting(false);}
 };
 return {job,error,submitting,fresh,action,start,refresh,cancel,collect,duplicate:control.current.duplicate===duplicate?duplicate:null};
}
function OnboardingProgress({flow,onSelectTarget,identificationOnly=false}){
 const {job,error,submitting,refresh,cancel}=flow,progress=job?.job?.progress,identified=onboardingIdentified(job),pending=job?.job?.shop_id===job?.shop_id&&collectionPublicationPending(job?.job),partial=job?.job&&job.job.shop_id===job.shop_id?collectionPartialPublication(job.job,job.shop_id):null,failedCollection=!partial&&identified&&stopped(job)&&Boolean(job?.collection_job_id),failure=onboardingFailure(job),unknownActive=active(job)&&!flow.fresh&&!submitting,read=collectionReadEvidence(job?.job),storefrontWait=flow.fresh?collectionStorefrontWait(job?.job):null;
 const href=typeof window!=='undefined'?onboardingDataHref(job,window.location.href):null;
 return <div className="pdd-onboarding-progress" role="status">
  {submitting&&<p>{flow.action==='collect'?'正在提交本店采集…':'正在保存链接并识别店铺…'}</p>}
  {job&&job.status!=='idle'&&<><strong>{job.shop_name||'新店铺'} · {partial?'已入库（部分采集）':job.status==='ready'?'已识别 · 待采集':identificationOnly&&['complete','partial'].includes(job.status)?'已识别 · 已有数据':job.status==='complete'?'采集已完成':job.status==='partial'?'部分完成':pending?'已识别 · 保存待复核':failedCollection?'已识别 · 采集未完成':unknownActive?'任务状态待确认':active(job)?job.stage==='waiting_maintenance'?'已排队 · 等待前一任务':job.collection_job_id?'采集中':'识别中':'需要处理'}</strong><p>{partial?partial.note:identificationOnly&&['complete','partial'].includes(job.status)?'这家店已在列表中，下面是上次保存的结果；本次添加没有重新采集。':unknownActive?'当前任务状态尚未确认，请刷新进度，不要重复启动。':active(job)&&progress?.phase||userMessage(failure.message,'等待核对本次采集状态。')}</p>
   {partial&&<><p>{partial.imageText}</p>{failure.code&&<small>完整性待复核，按已读取范围保留记录。</small>}</>}
   {failedCollection&&!pending&&<><p>店铺身份已保留，本次商品采集未完成。处理以下原因后，可明确重试本店采集。</p>{failure.code&&<small>{userMessage(failure.message,'停止原因待核对，请刷新进度。')}</small>}{!flow.fresh&&<p>已保留本店已有进度，最新任务状态尚未确认，请刷新核对后再操作。</p>}</>}
   {job.collection_job_id&&job.job?.kind==='shop'&&read.recorded!==null&&<p>{unknownActive?'最近确认已读取':'已读取'} {read.recorded} 件商品{!partial&&!unknownActive&&Number.isSafeInteger(progress?.image_saved)?` · 图片 ${progress.image_saved} / ${progress.image_total}`:''}</p>}
   {failedCollection&&read.unpublished&&<p>已读记录已封存保留；本轮未入库，原有店铺数据保留。</p>}
   {storefrontWait&&<p>{storefrontWait.note}</p>}
   {href&&<a className="pdd-intake-result" href={href}>查看本店数据</a>}
   {job.status==='ready'&&<><p>已加入“当前分析店铺”。选择本店并点击“开始采集”后，才会读取商品和图片。</p>{onSelectTarget&&<button type="button" onClick={()=>onSelectTarget(job.target_id)}>查看店铺</button>}{!identificationOnly&&<button type="button" disabled={submitting||!flow.fresh||job.can_collect===false} onClick={()=>flow.collect()}>开始采集</button>}</>}
   {failedCollection&&identificationOnly&&onSelectTarget&&<button type="button" onClick={()=>onSelectTarget(job.target_id)}>查看店铺</button>}
   {failedCollection&&!pending&&!identificationOnly&&(job.can_retry_collection===true?<button type="button" disabled={submitting||!flow.fresh} onClick={()=>flow.collect(true)}>重试采集</button>:<small>请先处理停止原因并刷新进度；满足采集条件后可重试，已识别身份继续保留。</small>)}
   {active(job)&&<button type="button" onClick={cancel}>{job.collection_job_id?'停止采集':'停止识别'}</button>}
  </>}
  {error&&<p className="pdd-intake-message is-error">{error}</p>}
  {!identificationOnly&&<ShopDuplicateNotice check={flow.duplicate} busy={submitting} onView={(match,options)=>options.task?refresh():window.location.assign(duplicateShopHref(match,window.location.href,options))} onContinue={match=>flow.collect(false,match)}/>}
  {(error||job&&job.status!=='idle'&&job.status!=='ready'&&!active(job)&&!href)&&<button type="button" onClick={refresh}>刷新进度</button>}
  {job?.id&&!active(job)&&!['complete','ready'].includes(job.status)&&!identified&&<button type="button" disabled={submitting} onClick={()=>flow.start({target_id:job.target_id,retry:true})}>重新识别</button>}
 </div>;
}
export function ShopLinkIntake({open,onClose,onChange,onSelectTarget}){
 const [name,setName]=useState(''),[url,setUrl]=useState('');const flow=useOnboarding('',onChange);
 const [check,setCheck]=useState(null),[checking,setChecking]=useState(false),[checkError,setCheckError]=useState('');
 const [taskProgress,setTaskProgress]=useState('');
 const [resolving,setResolving]=useState(false),resolvedCheck=useRef({key:null,controller:null});
 const precheck=useRef({alive:true,busy:false,revision:0,controller:null,payload:null,check:null});
 useEffect(()=>{const current=precheck.current;current.alive=true;return()=>{current.alive=false;current.revision++;current.controller?.abort();resolvedCheck.current.controller?.abort();};},[]);
 useEffect(()=>{
  const current=precheck.current,identified=flow.job;
  if(!current.alive||!current.payload||flow.submitting||!['ready','complete','partial'].includes(identified?.status)||!onboardingIdentified(identified))return;
  const key=`${identified.id}:${identified.shop_id}:${current.revision}`;if(resolvedCheck.current.key===key)return;
  const controller=new AbortController(),revision=current.revision,payload=current.payload;resolvedCheck.current.controller?.abort();resolvedCheck.current={key,controller};current.check=null;setCheck(null);setCheckError('');setResolving(true);
  const valid=()=>current.alive&&revision===current.revision&&current.payload===payload&&resolvedCheck.current.key===key;
  (async()=>{try{const result=await readShopDuplicate(fetch,{shop_id:identified.shop_id},{signal:controller.signal});if(valid()){current.check=duplicateNeedsChoice(result)?result:null;setCheck(current.check);}}catch(error){if(valid())setCheckError(error.name==='AbortError'?'识别后的店铺核对已中断，请查看原店铺进度。':error.message);}finally{if(valid())setResolving(false);}})();
  return()=>controller.abort();
 },[flow.job?.id,flow.job?.status,flow.job?.shop_id,flow.submitting]);
 const blocked=flow.submitting||active(flow.job)||checking||resolving,hasJob=!!flow.job?.id;
 const clearCheck=()=>{const current=precheck.current;current.revision++;current.controller?.abort();resolvedCheck.current.controller?.abort();resolvedCheck.current.key=null;current.payload=null;current.check=null;current.busy=false;setResolving(false);setChecking(false);setCheck(null);setCheckError('');setTaskProgress('');};
 const inspect=async()=>{
  const current=precheck.current;if(blocked||current.busy||!url.trim())return;current.busy=true;const revision=++current.revision,controller=new AbortController();current.controller?.abort();current.controller=controller;const payload={name:name.trim()||null,url:url.trim()};current.payload=payload;setChecking(true);setCheckError('');setCheck(null);
  try{const result=await readShopDuplicate(fetch,payload,{signal:controller.signal});if(!current.alive||revision!==current.revision)return;if(duplicateNeedsChoice(result)){current.check=result;setCheck(result);}else{current.check=null;await flow.start(payload);}}
  catch(error){if(current.alive&&revision===current.revision)setCheckError(error.name==='AbortError'?'店铺核对已中断，没有重新提交。':error.message);}
  finally{if(current.alive&&revision===current.revision){current.busy=false;setChecking(false);}}
 };
 const continueExisting=async match=>{
  const current=precheck.current;if(!current.alive||blocked||current.busy||current.check!==check||check?.result!=='existing'||!check.matches.includes(match)||match.active||match.deleted)return;current.busy=true;const revision=++current.revision,controller=new AbortController();current.controller?.abort();current.controller=controller;setChecking(true);setCheckError('');
  try{if(match.verified&&(match.historyCount>0||match.readyOnboardingId)){await startDuplicateUpdate(fetch,match,{signal:controller.signal});if(current.alive&&revision===current.revision)window.location.assign(duplicateShopHref(match,window.location.href,{task:true}));}else{setCheck(null);await flow.start(match.registrationPending?current.payload:{target_id:match.targetId});}}
  catch(error){if(current.alive&&revision===current.revision)setCheckError(error.name==='AbortError'?'更新结果尚未确认，请先查看原任务。':error.message);}
  finally{if(current.alive&&revision===current.revision){current.busy=false;setChecking(false);}}
 };
 const continueInput=async()=>{
  const current=precheck.current;if(!current.alive||blocked||current.busy||current.check!==check||check?.result!=='name_conflict'||!safeIntakeLink(current.payload?.url))return;
  current.busy=true;const revision=++current.revision;setChecking(true);setCheckError('');setCheck(null);current.check=null;
  try{await flow.start(current.payload);}finally{if(current.alive&&revision===current.revision){current.busy=false;setChecking(false);}}
 };
 const viewExisting=async(match,options)=>{
  const current=precheck.current;if(!current.alive||current.busy||current.check!==check)return;
  if(!options.task||!match.active?.id.startsWith('intake_')&&!match.active?.id.startsWith('onboard_')){window.location.assign(duplicateShopHref(match,window.location.href,options));return;}
  current.busy=true;const revision=++current.revision,controller=new AbortController();current.controller?.abort();current.controller=controller;setChecking(true);setCheckError('');setTaskProgress('');
  try{const progress=await readDuplicateTask(fetch,match,{signal:controller.signal});if(current.alive&&revision===current.revision)setTaskProgress(userMessage(progress.message,'原任务状态已读取，请继续查看本店进度。'));}
  catch(error){if(current.alive&&revision===current.revision)setCheckError(userMessage(error.message,'原任务进度尚未确认，请稍后再查看。'));}
  finally{if(current.alive&&revision===current.revision){current.busy=false;setChecking(false);}}
 };
 return <Dialog open={open} onClose={onClose} title="添加店铺"><form className="pdd-intake-form" onSubmit={event=>{event.preventDefault();inspect();}}>
  <p>先在已登录的 Chrome 中识别店铺，加入“当前分析店铺”。添加完成后，由你点击“开始采集”读取商品和图片。</p>
  <label>店铺链接<textarea value={url} onChange={e=>{clearCheck();setUrl(e.target.value);}} rows={3} maxLength={4096} placeholder="粘贴拼多多店铺网址或分享链接" disabled={blocked}/></label>
  <label>店铺名称（可选）<input value={name} onChange={e=>{clearCheck();setName(e.target.value);}} maxLength={200} placeholder="填写完整店铺名称，便于识别" disabled={blocked}/></label>
  <div className="pdd-intake-actions"><button type="submit" disabled={blocked||!url.trim()}>{checking||resolving?'正在核对已有店铺…':blocked?'正在识别…':'识别并添加'}</button></div>
  <ShopDuplicateNotice check={check} busy={blocked} onView={viewExisting} onContinue={continueExisting} onContinueInput={check?.result==='name_conflict'&&safeIntakeLink(precheck.current.payload?.url)?continueInput:null}/>
  {taskProgress&&<p className="pdd-intake-message" role="status">{taskProgress}</p>}
  {checkError&&<p className="pdd-intake-message is-error" role="alert">{userMessage(checkError,'店铺核对尚未完成。')}</p>}
  <OnboardingProgress flow={flow} identificationOnly onSelectTarget={onSelectTarget}/>
  {hasJob&&<small>可以关闭窗口；在“当前分析店铺”列表中可继续查看本店状态。</small>}
 </form></Dialog>;
}
export function ShopOnboardingControl({target,onChange}){
 const scopedTarget=target.onboarding?.resolved_target_id===target.target_id&&target.shop_id&&target.onboarding.shop_id===target.shop_id?target.onboarding.target_id:target.target_id;
 const knownShop=!target.identity_conflict&&/^shop_[0-9a-f]{24}$/.test(target.shop_id||'')&&(target.verification_status==='verified'||target.onboarding?.shop_id===target.shop_id&&(target.onboarding.status==='ready'||onboardingIdentified(target.onboarding)))?target.shop_id:'';
 const flow=useOnboarding(scopedTarget,onChange,target.directory_live?target.onboarding:null,knownShop),blocked=flow.submitting||active(flow.job);
 return <div className="pdd-intake-form">
  {!flow.job?.id&&<div className="pdd-intake-actions"><button type="button" disabled={blocked||!target.source_url} onClick={()=>flow.start({target_id:scopedTarget})}>{blocked?'正在识别…':'识别店铺'}</button></div>}
  <OnboardingProgress flow={flow}/>
 </div>;
}
