import {userMessage} from './business-presentation.js';
import React,{useEffect,useMemo,useRef,useState} from 'react';
import {DataComponent,Dialog,SourceSidebar,useDataApp} from '../../data-app-public.jsx';
import {beijing} from './pdd-model.js';
import {historyReviewedSource} from './history-source-model.js';
import {targetCoverage,safeIntakeLink,intakePayload,intakeCompletion,intakeReloadHref,intakeCollectionRequest,readIntakeJson,targetTracking,trackingPayload,trackingCompletion,trackingReloadHref,targetDataHref,targetSavedPartial,deletedManagedShopIds} from './shop-intake-model.js';
import {collectionStoppedCause,collectionFailureDetails,collectionReadEvidence,collectionPublicationPending} from './collection-progress.js';
import './shop-intake.css';
import './collection-directory.css';
import {COLLECTION_FILTERS,collectionDirectory,filterCollectionDirectory,collectionCategories,collectionEvidence} from './collection-directory-model.js';
import {ShopOnboardingControl} from './ShopOnboarding.jsx';
import {ShopDuplicateNotice} from './ShopDuplicateNotice.jsx';
import {readShopDuplicate,duplicateNeedsChoice,duplicateShopHref,startDuplicateUpdate,readDuplicateTask} from './shop-duplicate-model.js';
import {readCollectionJson} from './collection-request.js';
import {CollectionVerificationBadge,CollectionVerificationMembers,ShopVerificationControl} from './CollectionDirectory.jsx';

export function ShopIntake({open,onClose}){
 const [name,setName]=useState(''),[url,setUrl]=useState(''),[state,setState]=useState({status:'idle',message:''}),[elapsed,setElapsed]=useState(0);
 const busy=useRef(false),controller=useRef(null),timer=useRef(null),alive=useRef(true),sequence=useRef(0);
 const choice=useRef(null);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;sequence.current+=1;controller.current?.abort();clearTimeout(timer.current);};},[]);
 useEffect(()=>{if(state.status!=='running')return;const tick=()=>setElapsed(Math.max(0,Math.floor((Date.now()-state.startedAt)/1000)));tick();const clock=setInterval(tick,1000);return()=>clearInterval(clock);},[state.status,state.startedAt]);
 const run=async(existingJob=null)=>{
  if(busy.current)return;let payload;try{if(!existingJob)payload=intakePayload(name,url);}catch(error){setState({status:'failed',message:error.message});return;}
  busy.current=true;const current=++sequence.current;controller.current?.abort();const request=new AbortController();controller.current=request;
  const valid=()=>alive.current&&current===sequence.current,started=Date.now();let jobId=existingJob,lastReceipt=existingJob?state.receipt:null,startedAt=existingJob&&Number.isFinite(state.startedAt)?state.startedAt:started,workStartedAt=null;
  const failed=(error,receipt)=>{if(!valid())return;busy.current=false;setState({status:'failed',jobId,startedAt,message:error.message||'登记未完成，请核对后再试。',receipt:receipt||error.receipt||lastReceipt,errorCode:error.errorCode});};
  const read=async(endpoint,options={})=>{const timeout=setTimeout(()=>request.abort(),20000);try{return await readIntakeJson(fetch,endpoint,{...options,signal:request.signal});}finally{clearTimeout(timeout);}};
  setState({status:'running',jobId,startedAt,receipt:lastReceipt,message:existingJob?'正在核对上次添加结果…':'正在核对是否已有这家店…'});
  const poll=async()=>{
   if(!valid())return;
   if(workStartedAt!==null&&Date.now()-workStartedAt>180000){failed(new Error('等待登记结果超时；尚未确认完成，可继续检查这次任务，勿重复登记。'));return;}
   try{const {data}=await read(`/__pdd_competitor_status?job_id=${encodeURIComponent(jobId)}`);if(!valid())return;
    if(['queued','waiting_maintenance','running'].includes(data.status)){if(data.status==='running'&&data.stage!=='waiting_maintenance'&&workStartedAt===null)workStartedAt=Date.now();if(data.receipt)lastReceipt=data.receipt;setState(previous=>({...previous,status:'running',receipt:lastReceipt,message:userMessage(data.message,previous.message||'请求已排队，等待前一家保存与校验完成。')}));timer.current=setTimeout(poll,1200);return;}
    if(data.status==='failed'){const error=new Error(data.message||data.error||'本次登记或页面更新失败。');error.errorCode=data.error_code;failed(error,data.receipt);return;}
    const receipt=intakeCompletion(data);busy.current=false;setState({status:'succeeded',jobId,receipt,message:receipt.registration_status==='unchanged'?'已找到同一登记目标，正在刷新列表；本次没有采集。':'目标已登记，正在刷新列表；本次没有采集。'});
    window.location.assign(intakeReloadHref(window.location.href,receipt.target_id));
   }catch(error){failed(error.name==='AbortError'?new Error('读取登记结果超时，可检查这次任务；没有自动重复提交。'):error);}
  };
  try{
   if(!jobId){const check=await readShopDuplicate(fetch,payload,{signal:request.signal});if(!valid())return;if(duplicateNeedsChoice(check)){busy.current=false;choice.current=check;setState({status:'choice',check,payload,message:''});return;}choice.current=null;setState(previous=>({...previous,message:'正在保存店铺链接…'}));}
   if(!jobId){const {data,httpStatus}=await read('/__pdd_competitor_add',{method:'POST',body:JSON.stringify(payload)});if(!valid())return;if(httpStatus!==202||!['queued','waiting_maintenance','running'].includes(data.status)||typeof data.job_id!=='string'||!data.job_id||data.job_id.length>200)throw new Error('服务没有确认接收登记；请核对目标列表，输入已保留。');jobId=data.job_id;lastReceipt=data.receipt;setState({status:'running',jobId,startedAt:started,receipt:lastReceipt,message:userMessage(data.message,data.receipt&&['registered','unchanged'].includes(data.receipt.registration_status)?'店铺链接已保存，正在更新店铺列表…':'请求已接收，后台正在处理店铺登记。')});}
   await poll();
  }catch(error){failed(error.name==='AbortError'?new Error('提交等待超时，尚未确认接收；输入已保留，请先核对目标列表。'):error);}
 };
 const clearChoice=()=>{choice.current=null;if(state.status==='choice'){sequence.current+=1;controller.current?.abort();setState({status:'idle',message:''});}};
 const continueExisting=async match=>{
  if(!alive.current||busy.current||choice.current!==state.check||state.status!=='choice'||state.check?.result!=='existing'||!state.check.matches.includes(match)||match.active||match.deleted)return;
  busy.current=true;const current=++sequence.current,request=new AbortController();controller.current?.abort();controller.current=request;const valid=()=>alive.current&&current===sequence.current;
  setState(previous=>({...previous,status:'running',startedAt:Date.now(),message:match.verified?'正在提交这家店的更新…':'正在继续原店铺核验…'}));
  try{if(match.verified&&(match.historyCount>0||match.readyOnboardingId))await startDuplicateUpdate(fetch,match,{signal:request.signal});else{const payload=match.registrationPending?state.payload:{target_id:match.targetId};const {data}=await readCollectionJson(fetch,'/__pdd_collection_onboard',{method:'POST',body:JSON.stringify(payload),signal:request.signal});if(data.target_id!==match.targetId||!/^onboard_[0-9a-f]{32}$/.test(data.id||''))throw new Error('核验任务与已有登记不符，请查看原任务。');}if(valid())window.location.assign(duplicateShopHref(match,window.location.href,{task:true}));}
  catch(error){if(valid())setState({status:'failed',message:error.name==='AbortError'?'更新结果尚未确认，请先查看原店铺进度。':error.message});}
  finally{if(valid())busy.current=false;}
 };
 const continueInput=async()=>{
  if(!alive.current||busy.current||choice.current!==state.check||state.status!=='choice'||state.check?.result!=='name_conflict'||!safeIntakeLink(state.payload?.url))return;
  busy.current=true;const current=++sequence.current,request=new AbortController();controller.current?.abort();controller.current=request;const valid=()=>alive.current&&current===sequence.current;
  setState(previous=>({...previous,status:'running',startedAt:Date.now(),message:'正在核验你输入的链接，已有同名店铺不会合并…'}));
  try{const {data}=await readCollectionJson(fetch,'/__pdd_collection_onboard',{method:'POST',body:JSON.stringify(state.payload),signal:request.signal});if(!/^target_[0-9a-f]{24}$/.test(data.target_id||'')||!/^onboard_[0-9a-f]{32}$/.test(data.id||''))throw new Error('核验任务尚未确认，请先检查原请求。');if(valid())window.location.assign(duplicateShopHref({targetId:data.target_id},window.location.href,{task:true}));}
  catch(error){if(valid())setState({status:'failed',message:error.name==='AbortError'?'核验请求结果尚未确认，请先查看原任务。':error.message});}
  finally{if(valid())busy.current=false;}
 };
 const viewExisting=async(match,options)=>{
  if(!alive.current||busy.current||choice.current!==state.check)return;
  if(options.task&&(match.active?.id.startsWith('intake_')||match.active?.id.startsWith('onboard_'))){
   busy.current=true;const current=++sequence.current,request=new AbortController();controller.current?.abort();controller.current=request;const valid=()=>alive.current&&current===sequence.current;
   try{const progress=await readDuplicateTask(fetch,match,{signal:request.signal});if(valid())setState(previous=>({...previous,message:userMessage(progress.message,'原任务状态已读取，请继续查看本店进度。')}));}
   catch(error){if(valid())setState(previous=>({...previous,message:userMessage(error.message,'原任务进度尚未确认，请稍后再查看。')}));}
   finally{if(valid())busy.current=false;}return;
  }
  window.location.assign(duplicateShopHref(match,window.location.href,options));
 };
 const registered=state.receipt&&['registered','unchanged'].includes(state.receipt.registration_status)&&state.receipt.website_collection_performed===false&&typeof state.receipt.target_id==='string'&&state.receipt.target_id.length>0;
 return <Dialog open={open} onClose={onClose} title="添加拼多多店铺"><form className="pdd-intake-form" onSubmit={event=>{event.preventDefault();run();}}>
  <p>保存目标后再核实与采集。登记不会打开店铺或抓取商品；新店没有真实数据前不显示其他店的分析。</p>
  <label>店铺链接<textarea value={url} maxLength={4096} onChange={event=>{clearChoice();setUrl(event.target.value);}} placeholder="粘贴拼多多店铺网址或分享链接" rows={3} disabled={state.status==='running'}/></label>
  <label>店铺名称 / 备注（可选）<input value={name} maxLength={200} onChange={event=>{clearChoice();setName(event.target.value);}} placeholder="填写完整店铺名称，方便后续查找" disabled={state.status==='running'}/></label>
  <small>相同名字不自动合并；分享链接及网址身份线索仍需核实。</small>
  <div className="pdd-intake-actions"><button type="submit" disabled={state.status==='running'||(!name.trim()&&!url.trim())}>{state.status==='running'?'正在处理…':'加入待分析列表'}</button>{state.status==='failed'&&state.jobId&&<button type="button" onClick={()=>run(state.jobId)}>检查这次任务</button>}</div>
  <ShopDuplicateNotice check={state.check} busy={state.status==='running'} onView={viewExisting} onContinue={continueExisting} onContinueInput={state.check?.result==='name_conflict'&&safeIntakeLink(state.payload?.url)?continueInput:null}/>
  <p className={`pdd-intake-message ${state.status==='failed'?'is-error':''}`} role="status">{userMessage(state.message,'操作结果尚未确认，请刷新核对。')}{state.status==='running'&&` 已用 ${elapsed} 秒`}</p>
  {registered&&state.status==='running'&&<div className="pdd-intake-saved"><strong>✓ {state.receipt.registration_status==='unchanged'?'已找到这家店铺，无需重复添加':'链接已添加成功'}</strong><p>{name.trim()||'待核实店名'} · {state.receipt.target_status==='needs_identity'?'待核验':state.receipt.target_status==='observed'?'已有商品数据':'待采集'}</p><small>列表更新完成后自动进入这家店铺。商品将在核验、采集后显示。</small></div>}
  {registered&&state.status==='failed'&&state.receipt.dashboard_built!==true&&<p className="pdd-intake-warning">链接已保存，但店铺列表更新失败。请点击“检查这次任务”，无需重新添加。</p>}
  {state.status==='running'&&<small>可以关闭窗口；后台会继续处理，完成后自动打开这家店铺。</small>}
 </form></Dialog>;
}

export function ShopTrackingControl({target}){
 const setting=targetTracking(target),[state,setState]=useState({status:'idle',message:''});
 const busy=useRef(false),controller=useRef(null),timer=useRef(null),alive=useRef(true),sequence=useRef(0);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;sequence.current+=1;controller.current?.abort();clearTimeout(timer.current);};},[target.target_id]);
 const run=async(status,existingJob=null)=>{
  if(busy.current)return;let payload;try{payload=trackingPayload(target,status);}catch(error){setState({status:'failed',message:error.message});return;}
  busy.current=true;const current=++sequence.current;controller.current?.abort();const request=new AbortController();controller.current=request;
  const valid=()=>alive.current&&current===sequence.current;let jobId=existingJob,lastReceipt=existingJob?state.receipt:null,workStartedAt=null;
  const failed=error=>{if(!valid())return;busy.current=false;setState({status:'failed',jobId,requestedStatus:status,receipt:error.receipt||lastReceipt,errorCode:error.errorCode,message:error.errorCode==='revision_conflict'?'另一处已更新此店设置。请刷新读取最新版本后再选择；本次没有覆盖。':error.message||'设置未确认保存，请核对后再试。'});};
  const read=async(endpoint,options={})=>{const timeout=setTimeout(()=>request.abort(),20000);try{return await readIntakeJson(fetch,endpoint,{...options,signal:request.signal});}finally{clearTimeout(timeout);}};
  setState({status:'running',requestedStatus:status,jobId,message:existingJob?'正在核对本次设置结果…':'正在保存跟踪设置并更新面板；没有启动采集…'});
  const poll=async()=>{
   if(!valid())return;
   if(workStartedAt!==null&&Date.now()-workStartedAt>180000){failed(new Error('等待设置结果超时。请检查本次任务，不要重复提交。'));return;}
   try{const {data}=await read(`/__pdd_competitor_status?job_id=${encodeURIComponent(jobId)}`);if(!valid())return;
    if(data.receipt)lastReceipt=data.receipt;
    if(['queued','waiting_maintenance','running'].includes(data.status)){if(data.status==='running'&&data.stage!=='waiting_maintenance'&&workStartedAt===null)workStartedAt=Date.now();setState(previous=>({...previous,status:'running',receipt:lastReceipt,message:userMessage(data.message,previous.message||'设置请求已排队，等待前一家保存与验收完成。')}));timer.current=setTimeout(poll,1200);return;}
    if(data.status==='failed'){const error=new Error(data.message||'设置或页面更新失败。');error.receipt=data.receipt;error.errorCode=data.error_code;failed(error);return;}
    const receipt=trackingCompletion(data,target,status);busy.current=false;setState({status:'succeeded',receipt,message:'设置已保存，正在载入更新后的面板；没有启动采集。'});
    window.location.assign(trackingReloadHref(window.location.href,target.target_id));
   }catch(error){failed(error.name==='AbortError'?new Error('读取设置结果超时，可继续检查本次任务。'):error);}
  };
  try{if(!jobId){const {data,httpStatus}=await read('/__pdd_competitor_tracking',{method:'POST',body:JSON.stringify(payload)});if(!valid())return;if(httpStatus!==202||!['queued','waiting_maintenance','running'].includes(data.status)||typeof data.job_id!=='string'||!data.job_id||data.job_id.length>200)throw new Error('服务没有确认接收设置。请先核对状态，不要重复提交。');jobId=data.job_id;lastReceipt=data.receipt;setState({status:'running',requestedStatus:status,jobId,receipt:lastReceipt,message:userMessage(data.message,'设置请求已接收，正在等待保存与页面更新。')});}await poll();}
  catch(error){failed(error.name==='AbortError'?new Error('提交超时，是否保存尚未确认；请刷新核对后再操作。'):error);}
 };
 const saved=state.receipt?.operation==='tracking'&&['saved','unchanged'].includes(state.receipt.setting_status);
 return <div className="pdd-tracking-control"><div className="pdd-tracking-heading"><span className={`pdd-tracking-status is-${setting.status}`}>{setting.label}</span><button type="button" disabled={!setting.canConfigure||state.status==='running'||state.status==='succeeded'} onClick={()=>run(setting.status==='enabled'?'paused':'enabled')}>{setting.status==='enabled'?'暂停跟踪':'开启跟踪'}</button></div>
  <small>{setting.note}</small>{setting.status==='unconfigured'&&setting.canConfigure&&<button type="button" className="pdd-tracking-defer" disabled={state.status==='running'} onClick={()=>run('paused')}>暂停跟踪，保留历史</button>}
  {state.message&&<p className={`pdd-intake-message ${state.status==='failed'?'is-error':''}`} role="status">{userMessage(state.message,'操作结果尚未确认，请刷新核对。')}</p>}
  {saved&&state.status==='failed'&&state.receipt.dashboard_built!==true&&<p className="pdd-intake-warning">设置已经保存，但面板更新尚未成功。当前开关仍显示旧快照；历史与固定起点未删除，请先处理页面更新。</p>}
  {state.status==='failed'&&state.jobId&&state.errorCode!=='revision_conflict'&&<button type="button" onClick={()=>run(state.requestedStatus,state.jobId)}>检查本次设置</button>}
  {state.status==='failed'&&<button type="button" onClick={()=>window.location.assign(trackingReloadHref(window.location.href,target.target_id))}>刷新核对状态</button>}
 </div>;
}

export function ShopTargetList({selectedTargetId,onSelectTarget,onOpenHistory,managementTargets,categoryLabels,onManage,shopVerification,onVerified}){
 const {queries}=useDataApp();
 const [search,setSearch]=useState(''),[category,setCategory]=useState('all'),[status,setStatus]=useState('all'),[detailKey,setDetailKey]=useState(null),[sourceRequest,setSourceRequest]=useState(null);
 const entries=useMemo(()=>collectionDirectory(queries,managementTargets,categoryLabels,shopVerification),[queries,managementTargets,categoryLabels,shopVerification]);
 const categories=collectionCategories(entries,categoryLabels||queries.shopCategories),currentCategory=category==='all'||categories.some(item=>item.id===category)?category:'all';
 const shown=filterCollectionDirectory(entries,{category:currentCategory,status,search}),evidence=collectionEvidence(shown,queries);
 const detail=entries.find(item=>item.key===detailKey),source=sourceRequest?.component;
 useEffect(()=>setSourceRequest(null),[selectedTargetId,search,category,status]);
 const openTarget=entry=>{setDetailKey(null);const selected=entry.members.find(row=>row.target_id===selectedTargetId);onSelectTarget?.((selected||entry.target).target_id);};
 const grid=<div className="pdd-intake-target-grid collection-directory-grid" data-reviewed-rows="true">{shown.map(entry=>{
  const {target,coverage}=entry,selected=entry.members.some(row=>row.target_id===selectedTargetId),latest=coverage.canAnalyze?coverage.latest:null;
  return <article key={entry.key} className={`pdd-intake-target collection-shop-card${selected?' is-selected':''}`}>
   <div className="collection-shop-heading"><strong title={entry.name}>{entry.name}</strong>{selected&&<small>当前</small>}</div>
   <div className="collection-shop-tags"><span>{entry.categoryLabel}</span><span data-status={entry.status}>{entry.statusLabel}</span><CollectionVerificationBadge entry={entry}/></div>
   <div className="collection-shop-summary"><strong>{latest?.card_count??'—'}<small>{entry.verification?.basis==='associated_share_source'?'主入口商品':'商品'}</small></strong><span>{latest?`${beijing(latest.observed_to).slice(5,16)} · ${coverage.latestComplete?'完整':'部分'}`:entry.status==='running'?'正在处理':entry.status==='attention'?'查看详情处理':'尚未采集'}</span></div>
   <div className="pdd-intake-actions"><button type="button" onClick={()=>openTarget(entry)}>采集 / 进度</button><button type="button" onClick={()=>setDetailKey(entry.key)} aria-label={`查看${entry.name}详情`}>详情</button></div>
  </article>;
 })}</div>;
 return <section className="pdd-intake-targets collection-directory" aria-label="店铺分类列表">
  <div className="collection-directory-heading"><div><h2>我的店铺 <small>{entries.length} 个入口</small></h2></div><div className="pdd-intake-actions"><ShopVerificationControl onVerified={onVerified}/>{onManage&&<button type="button" className="pdd-reset" onClick={onManage}>管理分类</button>}</div></div>
  <div className="collection-directory-categories" role="group" aria-label="按店铺分类筛选"><button type="button" className="pdd-reset" aria-pressed={currentCategory==='all'} onClick={()=>setCategory('all')}>全部 <small>{entries.length}</small></button>{categories.map(item=><button type="button" className="pdd-reset" key={item.id} aria-pressed={currentCategory===item.id} onClick={()=>setCategory(item.id)}>{item.label} <small>{item.count}</small></button>)}</div>
  <div className="collection-directory-filters"><label><span className="agent-visually-hidden">搜索店铺</span><input type="search" value={search} onChange={event=>setSearch(event.target.value)} placeholder="搜索店名 / 编号"/></label><label><span className="agent-visually-hidden">采集状态</span><select aria-label="采集状态" value={status} onChange={event=>setStatus(event.target.value)}>{Object.entries(COLLECTION_FILTERS).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label><small>{shown.length} 家</small>{(search||currentCategory!=='all'||status!=='all')&&<button type="button" className="pdd-reset" onClick={()=>{setSearch('');setCategory('all');setStatus('all');}}>清除筛选</button>}</div>
  {queries.competitor_targets?<DataComponent id="pdd-intake-target-list" queryId="competitor_targets" queryIds={['competitor_targets','runs']} kind="table" title="店铺列表" variant="plain" sourceRows={evidence.targets} displayRows={evidence.targets} sourceRowsByQuery={{competitor_targets:evidence.targets,runs:evidence.runs}} scopeFilters={[{field:'target_id',label:'当前筛选店铺',value:shown.flatMap(item=>item.members.map(row=>row.target_id)).join('；')}]} onOpen={(type,component)=>{if(type==='source')setSourceRequest({component});}} description="分类和操作状态来自本机当前店铺目录；商品数量、时间与历史来自本店已审阅采集记录。同一已核验店铺的多个登记入口仅在列表合并展示，来源保留全部匹配登记行和同店历史；不会合并同名异店。">{grid}</DataComponent>:grid}
  {shown.length===0&&<p className="collection-directory-empty">{entries.length?'没有符合条件的店铺，试试其他分类或关键词。':managementTargets?'还没有店铺，先连接一家店铺。':'店铺列表尚未载入，请刷新核对。'}</p>}
  <Dialog open={Boolean(detail)} onClose={()=>setDetailKey(null)} title={detail?.name||'店铺详情'}>{detail&&<div className="collection-shop-detail" data-reviewed-rows="true">
   <div className="collection-shop-tags"><span>{detail.categoryLabel}</span><span data-status={detail.status}>{detail.statusLabel}</span></div>
   {detail.coverage.canAnalyze?<><p>最近采集：{detail.coverage.latest.card_count} 张商品 · {detail.coverage.latestComplete?'完整':'部分'}<br/>{beijing(detail.coverage.latest.observed_to)}（北京时间）</p>{detail.coverage.reference&&detail.coverage.reference.run_id!==detail.coverage.latest.run_id&&<p>最近完整记录：{detail.coverage.reference.card_count} 张 · {beijing(detail.coverage.reference.observed_to)}</p>}<p>已保留 {detail.coverage.historyCount} 轮历史</p></>:<p>{detail.statusLabel} · 先查看采集进度</p>}
   <div className="pdd-intake-actions"><button type="button" onClick={()=>openTarget(detail)}>采集 / 进度</button>{detail.coverage.canAnalyze&&<button type="button" onClick={()=>{setDetailKey(null);onOpenHistory?.(detail.target.target_id);}}>查看历史</button>}{safeIntakeLink(detail.target.source_url)&&<a href={safeIntakeLink(detail.target.source_url)} target="_blank" rel="noopener noreferrer">打开店铺 ↗</a>}</div>
   <details className="collection-detail-settings"><summary>跟踪设置</summary><small>跟踪用于分析设置；每日自动采集请在批量计划中设置。</small><ShopTrackingControl key={detail.target.target_id} target={detail.target}/></details>
   <CollectionVerificationMembers entry={detail} onSelectTarget={targetId=>{setDetailKey(null);onSelectTarget?.(targetId);}} onOpenHistory={targetId=>{setDetailKey(null);onOpenHistory?.(targetId);}}/>
  </div>}</Dialog>
  {source&&<SourceSidebar component={source} queries={queries} getSource={queryId=>historyReviewedSource(queries,source,queryId)} onClose={()=>setSourceRequest(null)}/>}</section>;
}

export function ShopTargetEmpty({selection,onAdd,onChange}){
 const {queries}=useDataApp(),target=selection.target;
 const [copyMessage,setCopyMessage]=useState(''),[source,setSource]=useState(null);
 const request=target?intakeCollectionRequest(target):'',link=safeIntakeLink(target?.source_url);
 const savedPartial=targetSavedPartial(target),latest=target?.latest_collection,pending=collectionPublicationPending(latest)||target?.onboarding?.job?.shop_id===target?.shop_id&&collectionPublicationPending(target?.onboarding?.job),latestStopped=latest?.shop_id===target?.shop_id?collectionStoppedCause(latest):null;
 const failedCapture=Boolean(latestStopped||!savedPartial&&target?.onboarding?.identified_at&&target?.onboarding?.collection_job_id&&['manual_review','failed','interrupted','cancelled','needs_login','needs_url','needs_browser'].includes(target.onboarding.status));
 const dataHref=typeof window!=='undefined'?targetDataHref(target,window.location.href):null;
 const copy=async()=>{try{if(!navigator.clipboard?.writeText)throw new Error();await navigator.clipboard.writeText(request);setCopyMessage('采集请求已复制；请发到当前对话继续处理。尚未启动采集。');}catch{setCopyMessage('浏览器未允许复制，请从下方文本区手动复制。尚未启动采集。');}};
 const content=<div className="pdd-intake-empty" {...(target?{'data-reviewed-rows':true}:{})}><h2>{target?.display_name||target?.observed_shop_name||'尚未选择可分析店铺'} · {pending?'保存待复核':failedCapture?'采集未完成':selection.label||'目标未载入'}</h2>
  <p>{pending?'本轮商品已封存，保存结果待复核。请继续处理原保存任务，无需重新采集；后续店铺将等待。':selection.state==='needs_identity'?'店铺链接已保存，先识别店铺身份；完成后由你点击“开始采集”。':selection.state==='pending_capture'?(failedCapture?'店铺身份已核验，本次采集尚未完成。请查看下方实际进度与停止原因，再处理本店任务。':'店铺已识别，尚未采集商品。点击“开始采集”读取本店商品和图片。'):selection.state==='awaiting_snapshot'?'本店数据已经保存，当前页面仍是之前载入的版本。点击下方按钮载入本店最新数据。':selection.state==='saved_unpublished'?'本店已有保存记录，但当前页面尚未载入，页面发布还未确认完成。请先查看处理进度，无需重新采集。':'指定目标尚未出现在当前快照，请选择列表中的店铺或核对登记结果。'}</p>
  {latestStopped&&<div className="pdd-onboarding-progress"><p role="alert">本次采集：{latestStopped.summary}</p><p>已读取 {collectionReadEvidence(latest).recorded??'数量待核对'} 张商品，原始记录已保留；本轮尚未保存。</p><p>{collectionFailureDetails(latest).nextStep}</p></div>}
  {savedPartial&&<div className="pdd-onboarding-progress"><strong>最近已保存：{savedPartial.cards} 张商品（部分采集）</strong><p>采集时间：{savedPartial.observedAt?beijing(savedPartial.observedAt):'未记录'}（北京时间） · {savedPartial.imageText}</p><small>上次已保存数据仍可查看，不代表本次采集已入库或全店完整覆盖。</small></div>}
  {dataHref?<div className="pdd-onboarding-progress"><a className="pdd-intake-result" href={dataHref}>查看本店数据</a></div>:target?.source_url&&!target.identity_conflict&&(selection.state!=='saved_unpublished'||target.onboarding)?<ShopOnboardingControl key={target.target_id} target={target} onChange={onChange}/>:selection.state==='saved_unpublished'&&onChange&&<button type="button" onClick={onChange}>刷新本店状态</button>}
  {target&&<>{target.identity_conflict&&<p>店铺身份存在冲突，需要核验。</p>}{link?<a href={link} target="_blank" rel="noopener noreferrer">打开原始店铺链接 ↗</a>:target.source_url?<p>原始输入：{target.source_url}</p>:<p>原始店铺链接待补。</p>}<details><summary>手动处理请求</summary><label>需要协助时，可复制以下请求<textarea readOnly value={request} rows={6} onFocus={event=>event.currentTarget.select()}/></label><button type="button" onClick={copy}>复制采集请求</button><p role="status">{copyMessage}</p></details></>}
  <button type="button" className="pdd-intake-secondary" onClick={onAdd}>添加另一个店铺</button>
 </div>;
 return <>{target&&!target.directory_live&&queries.competitor_targets?<DataComponent id="pdd-intake-selected-target" queryId="competitor_targets" kind="table" title="当前目标的接入状态" variant="plain" sourceRows={[target]} displayRows={[target]} scopeFilters={[{field:'target_id',label:'当前目标',value:target.target_id}]} onOpen={(type,component)=>{if(type==='source')setSource(component);}}>{content}</DataComponent>:content}{source&&<SourceSidebar component={source} queries={queries} getSource={queryId=>historyReviewedSource(queries,source,queryId)} onClose={()=>setSource(null)}/>}</>;
}
