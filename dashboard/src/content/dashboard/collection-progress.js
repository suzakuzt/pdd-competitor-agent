// Report actual traversal counts only; shop size and save/build duration are unknown.
const count=value=>Number.isSafeInteger(value)&&value>=0?value:null;
const optionalCount=value=>value===undefined?0:count(value);
const percent=(value,total)=>Math.floor(value/total*1000)/10;
export function collectionReason(value){return typeof value==='string'?value:typeof value?.code==='string'?value.code:'';}
const startupStages={
 waiting_maintenance:{label:'正在等待备份或保存结束',buttonLabel:'等待系统空闲…',ariaLabel:'采集启动维护等待状态',note:'当前备份或保存仍在进行，尚未开始读取商品；空闲后将自动继续本次采集。',canCancel:true},
 scope_validation:{label:'正在核对本店身份',buttonLabel:'核对店铺…',ariaLabel:'采集启动店铺核对状态',note:'正在确认本次要采集的店铺，尚未开始读取商品。',canCancel:false},
 cache_preparation:{label:'正在准备主图缓存',buttonLabel:'准备采集…',ariaLabel:'采集启动准备状态',note:'正在准备浏览器采集，尚未开始读取商品。',canCancel:false},
 browser_connect:{label:'等待 Chrome 连接',buttonLabel:'连接 Chrome…',ariaLabel:'Chrome 连接等待状态',note:'请在 Chrome 出现连接提示时点击允许；连接成功后会继续本次采集，尚未开始读取商品。',canCancel:false},
};
export function collectionStartupStage(job){
 if(job?.status!=='running'||job.host_attempt_open===true||job.host_status_unavailable===true||job.browser_mode&&job.browser_mode!=='local_chrome'||['publication_recovery','coverage_review_recovery'].includes(job.trigger))return null;
 const p=job.progress||{};
 const key=Object.hasOwn(startupStages,p.stage)?p.stage:!p.stage&&(p.phase==='正在连接你已打开的 Chrome'||!p.phase&&job.message==='正在连接你已打开的 Chrome；出现连接提示时请点允许。')?'browser_connect':null;
 if(!key)return null;
 const stage={key,...startupStages[key]};
 if(job.cancel_requested===true)return {...stage,label:'已请求取消，正在安全结束启动准备',buttonLabel:'正在取消…',note:'正在停止本次启动等待，尚未开始读取商品；请等待任务结束。'};
 return stage;
}
// Global resource ownership is separate from this shop's job history.
// A missing field preserves older service compatibility; malformed ownership
// stays unknown and cannot provide a navigation target or a release command.
export function collectionCaptureLock(data){
 if(!data||!Object.hasOwn(data,'capture_lock')||data.browser_mode!=='local_chrome')return null;
 const value=data.capture_lock,unknown={status:'unknown',scope:'unknown',blocked:true};
 if(!value||typeof value!=='object'||Array.isArray(value))return unknown;
 if(value.status==='free')return {status:'free',scope:'none',blocked:false};
 if(value.status!=='held'||typeof value.owner_shop_id!=='string'||!/^shop_[0-9a-f]{24}$/.test(value.owner_shop_id)||typeof value.owner_job_id!=='string'||!/^collect_[0-9a-f]{32}$/.test(value.owner_job_id)||typeof data.shop_id!=='string'||!/^shop_[0-9a-f]{24}$/.test(data.shop_id))return unknown;
 return {status:'held',scope:value.owner_shop_id===data.shop_id?'same_shop':'other_shop',blocked:true,ownerShopId:value.owner_shop_id,ownerJobId:value.owner_job_id,ownerShopName:typeof value.owner_shop_name==='string'?value.owner_shop_name.slice(0,100):'',ownerJobStatus:typeof value.owner_job_status==='string'?value.owner_job_status.slice(0,40):''};
}
export function collectionDeniedBeforeCapture(job){
 if(collectionReason(job?.recovery_reason||job?.reason)!=='capture_lock_held'||job.capture_job_id!=null||job.result?.capture_job_id!=null||job.session?.jobId!=null||job.progress?.capture_complete===true||job.progress?.accepted_into_history===true||job.accepted_into_history===true||collectionReadEvidence(job).committed)return false;
 return [job.progress?.cards,job.progress?.recorded_cards,job.session?.cardCount,job.result?.progress?.cards,job.gate?.captured_card_count,job.result?.gate?.captured_card_count].every(value=>value==null||value===0);
}
const recoveryStatuses=['released','pending','blocked'];
export function collectionManualRecovery(job,shopId=job?.shop_id){
 const value=job?.manual_recovery;
 if(!value||value.shop_id!==shopId||value.job_id!==job?.id||!recoveryStatuses.includes(value.status))return null;
 const fallback={released:'采集占用已解除，原始记录和已有数据保留。需要采集时请点击“开始采集”。',pending:'正在核对原任务和采集占用；请刷新进度确认。',blocked:'当前占用尚不能安全解除，请查看处理结果并刷新核对。'};
 return {...value,message:typeof value.message==='string'&&value.message.length<=500?value.message:fallback[value.status],blocking_shop_id:/^shop_[0-9a-f]{24}$/.test(value.blocking_shop_id||'')?value.blocking_shop_id:null,blocking_shop_name:typeof value.blocking_shop_name==='string'?value.blocking_shop_name.slice(0,100):''};
}
export function collectionManualRecoveryResponse(value,shopId,jobId){
 const recovery=collectionManualRecovery({id:jobId,shop_id:shopId,manual_recovery:value?.manual_recovery},shopId);
 if(!recovery||value.shop_id!==shopId||value.id!==jobId||value.status!==recovery.status)throw new Error('异常处理结果与本店本轮任务不符，请刷新进度核对。');
 return recovery;
}
export function collectionManualRecoveryAvailable(job,mode='local_chrome'){
 if(mode!=='local_chrome'||!job?.shop_id||!(/^[a-zA-Z0-9_-]{1,80}$/).test(job.id||'')||!['failed','partial','manual_review','interrupted','cancelled','needs_login','needs_browser','needs_url'].includes(job.status)||job.kind&&job.kind!=='shop')return false;
 if(job.accepted_into_history===true||job.progress?.accepted_into_history===true||collectionReadEvidence(job).committed)return false;
 const recovery=collectionManualRecovery(job),released=job.capture_lock_released===undefined?job.result?.capture_lock_released:job.capture_lock_released;
 const releaseReview=job.lock_release_requires_review===undefined?job.result?.lock_release_requires_review:job.lock_release_requires_review;
 return recovery?.status!=='released'&&(collectionReason(job.recovery_reason||job.reason)==='capture_lock_held'||released===false||releaseReview===true&&released!==true||recovery?.status==='pending'||recovery?.status==='blocked');
}
export function collectionManualResumeAvailable(job,mode='local_chrome'){
 const recovery=collectionManualRecovery(job),resume=recovery?.resume_save;
 return mode==='local_chrome'&&Boolean(resume?.available===true&&resume.shop_id===job?.shop_id&&resume.job_id===job?.id&&recovery.status!=='pending'&&job.dashboard_built!==true&&job.host_attempt_open!==true&&job.host_status_unavailable!==true&&['failed','partial','manual_review','interrupted','cancelled','complete'].includes(job.status));
}
export function collectionManualResumeResponse(value,shopId,jobId){
 const recovery=collectionManualRecoveryResponse(value,shopId,jobId),job=value.job;
 if(recovery.status==='blocked'&&(job===undefined||job===null))return recovery;
 const scope=job&&job.shop_id===shopId&&job.kind==='shop'&&job.trigger==='publication_recovery'&&job.recovery_of===jobId&&/^collect_[0-9a-f]{32}$/.test(job.id||'')&&job.id!==jobId&&recovery.recovery_job_id===job.id;
 const finished=job?.status==='complete'&&job.dashboard_built===true&&job.capture_lock_released===true;
 const allowed=recovery.status==='pending'?['queued','running','validating'].includes(job?.status):recovery.status==='released'?finished:!finished&&['failed','partial','manual_review','interrupted','cancelled','needs_login','needs_browser','needs_url','complete'].includes(job?.status);
 if(!scope||!allowed)throw new Error('继续保存结果与本店封存任务不符，请刷新进度核对。');
 return recovery;
}
// A separate, same-shop verified publication proves a partial import; it never
// changes the original capture outcome or authorizes a new capture/release.
export function collectionPartialPublication(job,shopId=job?.shop_id){
 const p=job?.partial_publication,cards=count(p?.cards),saved=count(p?.image_saved),missing=count(p?.image_missing);
 if(job?.kind!=='shop'||!/^collect_[0-9a-f]{32}$/.test(job.id||'')||job.host_attempt_open===true||job.host_status_unavailable===true||!['partial','failed','manual_review','interrupted','cancelled'].includes(job.status)||!/^shop_[0-9a-f]{24}$/.test(shopId||'')||job.shop_id!==shopId||p?.shop_id!==shopId||p.status!=='partial'||p.verified!==true||p.dashboard_built!==true||!/^run_[0-9a-f]{24}$/.test(p.run_id||'')||cards===null||cards<=0||saved===null||missing===null||saved+missing!==cards)return null;
 return {runId:p.run_id,shopId,cards,imageSaved:saved,imageMissing:missing,title:'已入库（部分采集）',note:`本轮已读 ${cards} 张商品已入库并可查看；这是已读范围，不代表全店商品总数。未出现商品不判断下架或销量为零；完整覆盖与预测仍待核实。`,imageText:`本轮主图 ${saved} / ${cards} · 待补 ${missing}`};
}
export function collectionLatestSavedPartial(jobs,shopId){
 if(!Array.isArray(jobs))return null;
 const saved=jobs.flatMap(job=>{const proof=collectionPartialPublication(job,shopId);return proof?[{...proof,jobId:job.id,observedAt:Number.isFinite(Date.parse(job.ended_at))?job.ended_at:null}]:[];});
 return saved.sort((a,b)=>(Date.parse(b.observedAt)||0)-(Date.parse(a.observedAt)||0))[0]||null;
}
export function collectionPublicationPending(job){
 if(job?.kind!=='shop'||!/^shop_[0-9a-f]{24}$/.test(job.shop_id||'')||!['failed','manual_review','interrupted','cancelled'].includes(job.status)||job.progress?.accepted_into_history===true)return false;
 return job.progress?.stage==='publication_pending_validation'||job.progress?.publication_pending_validation===true;
}
export function collectionReadEvidence(job){
 const partial=collectionPartialPublication(job),recorded=partial?.cards??count(job?.progress?.cards)??count(job?.progress?.recorded_cards)??count(job?.session?.cardCount);
 const retained=job?.session?.status==='partial'||job?.progress?.accepted_into_history===false;
 const committed=Boolean(partial)||job?.receipt?.ok===true&&job.receipt.status==='finished'&&job.receipt.shop_id===job.shop_id&&job.receipt.snapshot_status==='complete'&&job.receipt.new_run?.status==='complete';
 return {recorded,committed,retained:retained&&!committed,unpublished:retained&&!committed&&!collectionPublicationPending(job)&&['failed','partial','manual_review','interrupted','cancelled','needs_login','needs_browser','needs_url'].includes(job?.status)};
}
export function collectionStoppedCause(job){
 const p=job?.progress,stopped=['failed','partial','manual_review','interrupted','cancelled'].includes(job?.status);
 if(job?.kind!=='shop'||!job.shop_id||!stopped||p?.terminal!==true||p.accepted_into_history!==false||p.capture_complete===true||!(job.session?.status==='partial'||p.capture_complete===false)||!collectionReadEvidence(job).unpublished)return null;
 const causes={scroll_failed:'页面滚动未成功确认，商品列表未完整读取。',three_frontier_reads_without_ready_progress:'连续读取仍未确认下一批商品已加载完成。',three_boundary_reads_without_ready_progress:'连续读取仍未确认店铺列表末尾已完整显示。',storefront_load_timeout:'等待下一批商品已达到时限，仍未确认新增商品或列表结束；本轮未完整采集、未入库。',operator_cancelled:'本轮商品采集已被取消。',operator_cancelled_local_job:'本轮商品采集已被取消。'};
 const reasonCode=collectionReason(job.reason),code=typeof p.stop==='string'?p.stop:Object.hasOwn(causes,reasonCode)?reasonCode:'';
 if(code&&!Object.hasOwn(causes,code))return null;
 if(!code&&collectionReason(job.reason)!=='capture_gate_requires_review')return null;
 return {code:code||null,summary:code==='scroll_failed'?'页面滚动未成功确认，本轮采集已停止且未入库。':code==='storefront_load_timeout'?'店铺底部加载超时，本轮采集已停止且未入库。':code==='operator_cancelled'||code==='operator_cancelled_local_job'?'本轮采集已取消且未入库。':'本轮商品未完整读取，采集已停止且未入库。',message:`${code?causes[code]:'本轮商品未完整读取。'}本轮已停止，已读记录保留、未入库；不会自动重新采集。${code?`页面停止原因：${code}。`:''}`};
}
export function collectionStorefrontWait(job){
 if(job?.status!=='running'||job.progress?.stage!=='waiting_storefront_load'||job.host_attempt_open===true||job.host_status_unavailable===true)return null;
 const seconds=value=>Number.isFinite(value)&&value>=0?Math.floor(value):null;
 const waitSeconds=seconds(job.progress.waiting_seconds),remainingSeconds=seconds(job.progress.remaining_seconds);
 return {waitSeconds,remainingSeconds,note:`${waitSeconds===null?'':`已等待 ${waitSeconds} 秒 · `}${remainingSeconds===null?'本次等待时限待核对':`本次剩余等待不超过 ${remainingSeconds} 秒`}；等待结束后会继续读取或明确停止，不代表本轮已入库。`};
}
// Render reviewed explanations, never raw exceptions, filesystem paths or tokens.
export function collectionFailureDetails(job,reasonOverride){
 const reason=collectionReason(reasonOverride||job?.recovery_reason||job?.reason||'');
 const partial=collectionPartialPublication(job);
 if(collectionPublicationPending(job)){const cards=collectionReadEvidence(job).recorded;return {summary:'保存结果待复核',cause:`${cards===null?'本轮商品':`已读取 ${cards} 张商品`}已封存，保存与最终校验尚未完成确认。`,nextStep:'继续处理这家店的原保存任务，无需重新采集；后续店铺将等待。',status:'待验收',readNote:'已保留本轮记录和已有数据。',reason:reason||null,jobId:job.id,endedAt:job.ended_at||null};}
 if(partial)return {summary:partial.title,cause:partial.note,nextStep:'查看本店已入库商品即可；不会自动重新采集。',status:job.status,readNote:partial.imageText,stopCode:collectionReason(job.progress?.stop)||null,reason:reason||null,jobId:job.id,endedAt:job.ended_at||null};
 const gate=job?.gate===undefined?job?.result?.gate:job.gate,reference=count(gate?.reference_card_count),captured=count(gate?.captured_card_count);
 const coverageReview=gate?.valid===true&&gate?.status==='passed'&&gate?.coverage_drop_requires_review===true;
 const gateCounts=reference!==null&&captured!==null?`本轮读取 ${captured} 张商品，参考轮 ${reference} 张；`:coverageReview?'本轮商品数量与参考轮不同；':'本轮采集记录需要复核；';
 const released=job?.capture_lock_released===undefined?job?.result?.capture_lock_released:job.capture_lock_released;
 const gateReleased=released===true&&job?.host_attempt_open!==true&&job?.host_status_unavailable!==true;
 const manuallyReleased=collectionManualRecovery(job)?.status==='released';
 const problems={
  capture_lock_held:manuallyReleased?['本次采集未启动，原占用已解除。','本次请求因当时采集独占锁被占用而未启动；现已解除该占用，原任务记录保留。','需要读取商品时点击“开始采集”；异常处理不会自动重新采集。']:['本次请求因采集资源被占用而未启动。','本次请求当时未取得采集权限，原失败记录保留；当前占用归属请以最新状态为准。','刷新核对当前采集资源；若被其他店铺占用，请到占用店铺处理，连续重试不会解除占用。'],
  capture_gate_requires_review:[coverageReview?'商品已读取，尚未保存到数据舱，本轮尚未完成。':'本轮采集需复核，尚未更新到数据舱。',`${gateCounts}封存记录已保留，尚未更新到数据舱。`,gateReleased?coverageReview?'商品数量可随新增、下架而变化，按本轮实际记录每日更新；可在下方继续检查主图、保存数据并更新数据舱，复用本轮记录，无需重新采集。':'本轮已停止，采集锁已释放；核对本轮采集记录后再处理，技术检查未通过时不能直接继续保存。':'尚未确认本轮采集锁已释放；请先检查原任务和封存记录，不要连续重试。'],
  connection_busy:['采集连接正被占用，暂时不能启动。','已有任务正在使用当前 Chrome 采集连接。','等待原任务结束；如果原任务已停止，先检查连接占用状态。'],
  connection_required:['Chrome 采集连接尚未就绪。','本机采集程序尚未连接到你的 Chrome。','在 Chrome 允许本机采集连接后，再点开始采集。'],
  login_required:['本次任务已结束，需要在原 Chrome 登录拼多多。','页面未确认有效登录状态，原任务已经停止，不会自动继续。','在原 Chrome 完成登录后，再点开始采集；登录状态由 Chrome 自动保存。'],
  login_wait_timeout:['等待扫码登录已超时，本次任务已停止重试。','在本次等待时限内未确认登录成功，原任务已经停止，不会自动继续。','在原 Chrome 完成登录后，再点开始采集。'],
  access_restricted:['需要先在 Chrome 完成人工验证。','网页要求验证，程序已停止自动操作。','在 Chrome 完成页面提示的验证后，再点开始采集。'],
  dashboard_build_failed:['数据已入库，数据舱更新失败。','本次数据发布未完成，当前页面可能仍显示之前的版本。','修复数据舱更新步骤后刷新页面，无需重复采集已入库数据。'],
  zero_products:['本次未读取到商品。','本店页面没有返回可确认的商品卡片。','确认原 Chrome 中店铺商品能正常显示，再更新本店分享链接。'],
  entry_unavailable:['本店分享链接不可用。','采集程序未能从当前入口打开本店商品列表。','粘贴本店最新可访问的分享链接，再点更新链接并采集。'],
  identity_mismatch:['打开的页面与本店不符。','当前页面未通过本店身份核对。','确认分享链接属于当前店铺后，更新链接并采集。'],
  local_file_access_failed:['采集因本地文件访问失败停止。','本机采集程序未能完成项目文件的读取或保存。','先检查项目目录和文件的访问权限、是否被占用；修复后再启动采集。'],
  three_frontier_reads_without_ready_progress:['下一批商品未确认加载完成，本轮采集已停止。','连续读取仍未确认下一批商品已就绪，已停止本轮自动操作。','先确认店铺页面能继续加载商品，再明确重试；不会自动发起新一轮采集。'],
  three_boundary_reads_without_ready_progress:['店铺列表未确认完整加载，本轮采集已停止。','连续读取仍未确认列表末尾的商品已完整显示，已停止本轮自动操作。','先确认店铺页面能完整显示商品，再明确重试；不会自动发起新一轮采集。'],
  storefront_load_timeout:['等待下一批商品已超时，本轮采集已停止。','等待下一批商品已达到时限，仍未确认新增商品或列表结束；本轮未完整采集、未入库，原始记录保留。','先确认店铺页面能继续加载商品，再明确重试；不会自动重新采集。'],
  scroll_beyond_read_coverage:['页面滚动位置超出允许范围，本轮采集已停止。','页面滚动位置超过本轮允许范围，已停止本轮自动操作。','处理页面滚动异常后，再明确重试本店采集。'],
  local_worker_failed_requires_review:job?.error_type==='PermissionError'
   ?['采集因本地文件访问权限问题停止。','本机采集程序遇到文件访问权限错误。','先检查项目目录和文件的访问权限、是否被占用；修复后再启动采集。']
   :['本机采集程序异常停止，需要检查后再启动。','本机程序未正常完成本次采集，尚未确认具体原因。','根据下方任务编号检查采集记录，处理异常后再启动；不要连续重试。'],
 };
 const problem=Object.prototype.hasOwnProperty.call(problems,reason)?problems[reason]:null;
 const status=({failed:'失败',partial:'部分完成',manual_review:'待检查',interrupted:'已中断',cancelled:'已停止',needs_browser:'等待 Chrome 连接',needs_login:'已停止，需登录后重新开始',needs_url:'等待更新链接',complete:'已完成',running:'进行中'})[job?.status]||'待核实';
 const blocked=job?.host_attempt_open===true||job?.host_status_unavailable===true;
 const fallback=blocked?['采集状态待核实，暂时不能启动。','之前的任务尚未确认安全结束，已阻止重复启动。','先确认原任务是否仍在运行并处理异常，再开始新的采集。']:['采集未完成，需要检查本次任务。','本次采集已停止，具体原因尚未确认。','根据下方任务编号检查采集记录，处理异常后再启动。'];
 const [summary,cause,nextStep]=problem||fallback,read=collectionReadEvidence(job),readNote=read.unpublished?`${read.recorded===null?'已读记录':`已读取 ${read.recorded} 张商品`}已封存保留；本轮未入库，原有店铺数据保留。`:'',stoppedCause=collectionStoppedCause(job);
 return {summary:stoppedCause?.summary||summary,cause:`${stoppedCause?.message||cause}${readNote}`,nextStep:stoppedCause?job.capture_lock_released===true?'本轮占用已释放；确认店铺页面能继续加载后，可点击“重试采集”。不会自动重新采集，原有历史数据保留。':'先处理页面停止原因并核对占用状态，再明确重试；不会自动重新采集，原有历史数据保留。':nextStep,status,readNote,stopCode:stoppedCause?.code||null,reason:problem?reason:null,jobId:typeof job?.id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(job.id)?job.id:null,
 endedAt:typeof job?.ended_at==='string'&&Number.isFinite(Date.parse(job.ended_at))?job.ended_at:null};
}
export function collectionQuantityReviewPending(job){
 if(collectionPartialPublication(job))return false;
 const gate=job?.gate===undefined?job?.result?.gate:job.gate;
 return job?.kind==='shop'&&job.status==='manual_review'&&(job.recovery_reason||job.reason)==='capture_gate_requires_review'&&gate?.valid===true&&gate.status==='passed'&&gate.coverage_drop_requires_review===true;
}
export function collectionReviewEvidence(value,shopId,jobId){
 if(!value||value.shop_id!==shopId||value.job_id!==jobId||typeof value.available!=='boolean'||typeof value.can_continue!=='boolean')throw new Error('复核结果与本店本轮任务不符，请刷新进度。');
 if(!value.available)return {available:false,canContinue:false};
 const current=count(value.current_count),reference=count(value.reference_count),missing=count(value.missing_count),added=count(value.added_count);
 if(current===null||current<=0||reference===null||reference<=0||missing===null||added===null||reference-current!==missing-added||!/^collect_[0-9a-f]{32}$/.test(jobId)||!/^shop_[0-9a-f]{24}$/.test(shopId)||!/^capture_[0-9a-f]{32}$/.test(value.capture_job_id||'')||!/^run_[0-9a-f]{24}$/.test(value.reference_run_id||'')||!(/^[0-9a-f]{64}$/).test(value.snapshot_sha256||'')||value.accepted_into_history!==false||value.dashboard_built!==false)throw new Error('本轮封存依据不完整，暂不能继续保存。');
 const safeCards=(cards,expected)=>{if(!Array.isArray(cards)||cards.length>expected)throw new Error('本轮商品差异依据不完整，暂不能继续保存。');return cards.map(card=>({title:typeof card.title==='string'?card.title.slice(0,1000):'名称未记录',salesRaw:typeof card.sales_raw==='string'?card.sales_raw.slice(0,100):'',observationId:count(card.observation_id)}));};
 return {available:true,canContinue:value.can_continue&&value.technical_integrity_passed===true,countPolicy:value.count_policy==='latest_verified_capture'?value.count_policy:null,jobId,shopId,captureJobId:value.capture_job_id,current,reference,missing,added,snapshotSha256:value.snapshot_sha256,referenceRunId:value.reference_run_id,missingCards:safeCards(value.missing_cards,missing),addedCards:safeCards(value.added_cards,added)};
}
export function collectionReviewPayload(review,note=''){
 if(!review?.canContinue)throw new Error('本轮不满足继续保存条件。');
 return {shop_id:review.shopId,job_id:review.jobId,snapshot_sha256:review.snapshotSha256,reference_run_id:review.referenceRunId,current_count:review.current,reference_count:review.reference,confirm:true,review_note:`按本轮 ${review.current} 张的实际商品数量每日独立更新，参考轮 ${review.reference} 张仅作变化线索；保留历史商品记录，不推断下架；复用本轮封存，继续检查主图、核验入库并更新数据舱。${note.trim()?` 补充：${note.trim()}`:''}`};
}
export function collectionCatalogueChange(job){
 const change=job?.catalogue_change,current=count(change?.current_count),reference=count(change?.reference_count);
 if(job?.kind!=='shop'||change?.count_policy!=='latest_verified_capture'||current===null||current<=0||reference===null||reference<=0||!/^run_[0-9a-f]{24}$/.test(change.reference_run_id||''))return null;
 const releasedCount=count(job.receipt?.new_run?.cards);if(releasedCount!==null&&releasedCount!==current)return null;
 return {current,reference,delta:current-reference,text:`本轮 ${current} 张 · 上次完整轮 ${reference} 张 · ${current===reference?'数量不变':current>reference?`增加 ${current-reference} 张`:`减少 ${reference-current} 张`}；按本轮实际记录每日更新，历史记录保留。`};
}
export function collectionProcess(job,shopId=job?.shop_id){
 if(job?.kind!=='shop'||!job.id||!shopId||job.shop_id!==shopId)return null;
 const partial=collectionPartialPublication(job,shopId);
 if(partial)return {steps:['读取商品','核对本轮主图','部分数据入库','更新数据舱','完整范围未确认'].map((label,index)=>({label,state:index===4||index===1&&partial.imageMissing>0?'attention':'done'})),finished:false,review:false,note:partial.note};
 const labels=['读取商品','检查主图','核验入库','更新数据舱','本轮完成'],publication=collectionPublicationStage(job),images=collectionReleasedImages(job,shopId);
 const released=job.receipt?.ok===true&&job.receipt.status==='finished'&&job.receipt.shop_id===shopId&&job.receipt.snapshot_status==='complete'&&job.receipt.new_run?.status==='complete'&&count(job.receipt.new_run.cards)>0;
 const published=released&&['complete','partial'].includes(job.status)&&job.dashboard_built===true&&job.reason!=='dashboard_build_failed';
 const finished=job.status==='complete'&&job.dashboard_built===true&&job.reason!=='dashboard_build_failed'&&images.status==='complete';
 const review=collectionQuantityReviewPending(job),active=['queued','running','validating','host_claiming','awaiting_browser'].includes(job.status);
 const startup=collectionStartupStage(job);
 if(!released&&(startup||job.status==='queued'&&!['publication_recovery','coverage_review_recovery'].includes(job.trigger)))return {steps:labels.map(label=>({label,state:'pending'})),finished:false,review:false,note:startup?.note||'本次采集已排队，尚未开始读取商品；轮到本任务后会自动继续。'};
 const current=publication?({image_validation:1,release_preparation:2,release_commit:2,dashboard_build:3})[publication.key]:job.progress?.stage==='images'?1:released?3:0;
 const steps=labels.map((label,index)=>({label,state:finished?'done':released&&index<4?(index===1&&images.status!=='complete'?'attention':index===3&&!published?'attention':'done'):index<current?'done':index===current?(review?'review':active?'current':'attention'):'pending'}));
 return {steps,finished,review,note:finished?'商品、主图、入库和数据舱更新均已完成。':review?'商品已经读取并保留；按本轮实际数量继续检查主图、保存数据和更新数据舱。':published&&images.status!=='complete'?'商品数据已更新，仍须补齐或核验主图，本轮尚未完成。':active?'程序会自动执行后续步骤；看到“本轮完成”才代表这轮全部处理结束。':'本轮尚未完成，请按下面的原因与处理方式继续。'};
}
export function collectionLoginWait(job){
 if(job?.status!=='running'||job.progress?.stage!=='waiting_login'||job.host_attempt_open===true||job.host_status_unavailable===true)return null;
 const seconds=value=>Number.isFinite(value)&&value>=0?value:null;
 return {waitSeconds:seconds(job.progress.login_wait_seconds),timeoutSeconds:seconds(job.progress.login_timeout_seconds)};
}
export function collectionImageSummary(summary){
 if(summary===undefined||summary===null)return null;
 const total=count(summary.total),saved=count(summary.saved),missing=count(summary.missing);
 const valid=total!==null&&total>0&&saved!==null&&missing!==null&&saved+missing===total;
 if(!valid)return {status:'unknown',total:null,saved:null,missing:null,text:'图片完整性待核验'};
 const status=summary.status==='complete'&&missing===0?'complete':missing>0?'partial':'unknown';
 return {status,total,saved,missing,text:`图片已齐 ${saved} / ${total} · 待补 ${missing}${status==='unknown'?' · 待核验':''}`};
}
export function collectionReleasedImages(job,shopId=job?.shop_id){
 const receipt=job?.receipt,actual=receipt?.new_run,total=count(actual?.cards),verified=job?.image_verification;
 const unknown=()=>collectionImageSummary({});
 if(receipt?.ok!==true||receipt.status!=='finished'||!receipt.run_id||!shopId||receipt.shop_id!==shopId||receipt.snapshot_status!=='complete'||actual?.status!=='complete'||total===null||total<=0)return unknown();
 if(job.image_recovery){
  if(verified?.verified!==true||verified.basis!=='current_run_image_refs'||verified.shop_id!==shopId||verified.run_id!==receipt.run_id||verified.total!==total)return unknown();
  return collectionImageSummary(verified);
 }
 const saved=count(actual?.image_refs);
 if(saved===null||saved>total)return unknown();
 const expected={total,saved,missing:total-saved,status:saved===total?'complete':'partial'},given=job?.image_summary;
 if(given!==undefined&&given!==null&&Object.entries(expected).some(([key,value])=>given[key]!==value))return unknown();
 return collectionImageSummary(expected);
}
const publicationStages={
 image_validation:{label:'正在核对图片缓存和本轮主图',buttonLabel:'图片校验中…',ariaLabel:'商品图片校验进度'},
 release_preparation:{label:'正在备份并预演入库',buttonLabel:'备份验收中…',ariaLabel:'数据备份与入库预演进度'},
 release_commit:{label:'正在保存商品数据',buttonLabel:'正在保存…',ariaLabel:'商品数据保存进度'},
 dashboard_build:{label:'正在更新数据舱',buttonLabel:'更新数据舱…',ariaLabel:'数据舱更新进度'},
};
export function collectionPublicationStage(job){
 const p=job?.progress||{};
 if(['sku','sku_batch'].includes(job?.kind)||String(p.stage||'').startsWith('sku'))return null;
 let key=p.stage;
 // Historical workers kept image_validation throughout backup and publication.
 // The explicit legacy phase remains authoritative for those old records.
 if(!['release_preparation','release_commit','dashboard_build'].includes(key)){
  if(/更新数据舱/.test(p.phase||''))key='dashboard_build';
  else if(/配对备份|恢复副本|验收入库|备份并预演入库|备份并校验数据/.test(p.phase||''))key='release_preparation';
 }
 if(key==='release_preparation'&&p.release_protocol==='daily-release-v1')return {key,label:'正在核验本轮商品，准备保存',buttonLabel:'核验数据中…',ariaLabel:'商品数据核验进度'};
 return Object.prototype.hasOwnProperty.call(publicationStages,key)?{key,...publicationStages[key]}:null;
}
export function collectionProgress(job){
 if(!job||!['queued','running','validating','host_claiming','awaiting_browser'].includes(job.status)&&!job.host_attempt_open&&!job.host_status_unavailable)return null;
 const p=job.progress||{},total=count(p.sku_total),complete=optionalCount(p.sku_completed),partial=optionalCount(p.sku_partial),failed=optionalCount(p.sku_failed);
 const startup=collectionStartupStage(job);
 if(startup)return {determinate:false,percent:null,counts:null,current:null,imageCounts:null,segments:null,ariaLabel:startup.ariaLabel,ariaText:`${startup.label}。${startup.note}`,stageLabel:startup.label,currentStage:null,traversalNote:'',note:startup.note};
 const storefrontWait=collectionStorefrontWait(job);
 if(storefrontWait)return {determinate:false,percent:null,counts:null,current:null,imageCounts:null,segments:null,ariaLabel:'店铺商品加载等待状态',ariaText:`${p.phase||'等待店铺加载下一批商品'}。${storefrontWait.note}`,stageLabel:p.phase||'等待店铺加载下一批商品',currentStage:null,traversalNote:'',note:storefrontWait.note};
 if(collectionLoginWait(job)){
  const stopped=job.cancel_requested===true;
  const stageLabel=stopped?'已请求停止采集，正在结束登录等待':'等待扫码登录，登录成功后将自动继续采集';
  const note=stopped?'正在停止原任务，请等待结束。':'请在原 Chrome 扫码登录；登录成功后将自动继续原任务、采集原店铺，无需再次点击开始。';
  return {determinate:false,percent:null,counts:null,current:null,imageCounts:null,segments:null,
   ariaLabel:'扫码登录等待状态',ariaText:`${stageLabel}。${note}`,stageLabel,currentStage:null,traversalNote:'',note};
 }
 const publication=collectionPublicationStage(job);
 if(publication){
  const imageCounts=p.image_total===undefined?null:collectionImageSummary({total:p.image_total,saved:p.image_saved,missing:p.image_missing,status:p.image_missing===0?'complete':'partial'});
  const explanation=publication.key==='image_validation'?'正在校验保存图片依据':'当前阶段';
  return {determinate:false,percent:null,counts:null,current:null,imageCounts,segments:null,
   ariaLabel:publication.ariaLabel,ariaText:`${publication.label}。${imageCounts?imageCounts.text+'。':''}${explanation}进度尚无法计算。`,
   stageLabel:publication.label,currentStage:null,traversalNote:''};
 }
 if(['images','image_validation'].includes(p.stage)){
  const imageCounts=collectionImageSummary({total:p.image_total,saved:p.image_saved,missing:p.image_missing,status:p.image_missing===0?'complete':'partial'});
  const determinate=p.stage==='images'&&job.status==='running'&&!job.cancel_requested&&!job.host_attempt_open&&!job.host_status_unavailable&&imageCounts.total!==null&&imageCounts.missing>0;
  return {determinate,percent:determinate?percent(imageCounts.saved,imageCounts.total):null,counts:null,current:null,imageCounts,
   segments:determinate?{complete:imageCounts.saved/imageCounts.total*100}:null,
   ariaLabel:'商品图片补齐进度',ariaText:`${imageCounts.text}。${p.stage==='image_validation'?'正在校验保存，进度尚无法计算。':'按已确认图片覆盖计算，不代表整轮采集完成。'}`,
   stageLabel:p.phase||'',currentStage:null,traversalNote:imageCounts.missing===0?'图片已读取，等待保存校验':''};
 }
 const validCounts=total!==null&&complete!==null&&partial!==null&&failed!==null&&complete+partial+failed<=total;
 const counts=validCounts?{total,complete,partial,failed,processed:complete+partial+failed}:null;
 const waiting=job.status!=='running'||job.cancel_requested===true||job.host_attempt_open===true||job.host_status_unavailable===true||p.stage==='sku_validation'||/连接|校验|验收|备份|发布|配对|更新数据舱/.test(p.phase||'');
 const imagesUnverified=job.kind==='shop'&&collectionReleasedImages(job).status!=='complete';
 const determinate=!waiting&&counts!==null&&total>0&&!(imagesUnverified&&counts.processed===total);
 const variants=count(p.variants),variantTotal=count(p.total);
 const current=!waiting&&!(imagesUnverified&&(job.image_summary?.missing>0||p.image_missing>0))&&variants!==null&&variantTotal!==null&&variantTotal>0&&variants<=variantTotal?{read:variants,total:variantTotal,percent:percent(variants,variantTotal)}:null;
 return {determinate,percent:determinate?percent(counts.processed,total):null,counts,current,
  segments:determinate?{complete:complete/total*100,partial:partial/total*100,failed:failed/total*100}:null,
  ariaLabel:total!==null||job.kind==='sku'||job.kind==='sku_batch'?'SKU 商品处理进度':'全店采集进度',
  ariaText:determinate?`${counts.processed} / ${total} 个商品已处理；完整 ${complete}，部分 ${partial}，失败 ${failed}。这是处理进度，不是采集成功率。`:`${p.phase||'等待采集'}；当前阶段进度尚无法计算。`,
  stageLabel:p.phase||'',
  currentStage:current?(p.phase||'读取当前商品规格'):null,
  traversalNote:imagesUnverified&&counts?.processed===total?'商品主图仍待补齐或验收，整轮采集未完成':determinate&&counts.processed===total?(partial||failed?'商品已遍历，仍有未完整项':'商品已遍历，等待保存校验'):''};
}
