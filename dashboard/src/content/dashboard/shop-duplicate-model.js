import {readCollectionJson} from './collection-request.js';

const shopPattern=/^shop_[0-9a-f]{24}$/,targetPattern=/^(?:target|observed_shop)_[0-9a-f]{24}$/;
const results=new Set(['existing','new','needs_identity','name_conflict','identity_conflict']);
const safeText=(value,fallback='')=>typeof value==='string'&&value.trim()&&value.length<=300&&!/[\x00-\x1f\x7f]/.test(value)?value.trim():fallback;
export function validateShopDuplicate(data,scope={}){
 if(data?.status!=='ok'||data.kind!=='shop_duplicate'||!results.has(data.result)||typeof data.duplicate!=='boolean'||!Array.isArray(data.matches)||data.matches.length>20||typeof data.checked_at!=='string'||!Number.isFinite(Date.parse(data.checked_at)))throw new Error('店铺核对结果尚未确认，请重新核对；没有启动采集。');
 const matches=data.matches.map(row=>{
  if(!row||!targetPattern.test(row.target_id||'')||row.shop_id!=null&&!shopPattern.test(row.shop_id)||typeof row.identity_verified!=='boolean'||typeof row.deleted!=='boolean'||!Number.isSafeInteger(row.history_count)||row.history_count<0||row.latest_complete_cards!=null&&(!Number.isSafeInteger(row.latest_complete_cards)||row.latest_complete_cards<0)||row.latest_complete_at!=null&&(!safeText(row.latest_complete_at)||!Number.isFinite(Date.parse(row.latest_complete_at)))||row.identity_verified&&!shopPattern.test(row.shop_id||''))throw new Error('已有店铺信息不完整，请刷新核对；没有启动采集。');
  const active=row.active_job;
  if(active&&(!/^(?:collect|onboard|intake)_[0-9a-f]{32}$/.test(active.id||'')||!safeText(active.status)||!safeText(active.kind)))throw new Error('当前任务信息未确认，请刷新核对，不要重复启动。');
  if(row.registration_pending!=null&&typeof row.registration_pending!=='boolean')throw new Error('已有登记状态尚未确认，请刷新核对。');
  if(row.ready_onboarding_id!=null&&(!/^onboard_[0-9a-f]{32}$/.test(row.ready_onboarding_id)||!row.identity_verified||row.history_count!==0||row.deleted||active))throw new Error('首次采集任务尚未确认，请查看原店铺进度。');
  return {shopId:row.shop_id||null,targetId:row.target_id,name:safeText(row.shop_name,'店铺名称待核对'),category:safeText(row.category,'未分类'),deleted:row.deleted,verified:row.identity_verified,registrationPending:row.registration_pending===true,latestAt:row.latest_complete_at||null,cards:row.latest_complete_cards??null,historyCount:row.history_count,readyOnboardingId:row.ready_onboarding_id||null,active:active?{id:active.id,status:active.status,kind:active.kind}:null};
 });
 if(data.result==='existing'&&(!data.duplicate||!matches.length)||data.result!=='existing'&&data.duplicate||['new','needs_identity'].includes(data.result)&&matches.length)throw new Error('同店身份尚未确认，请核对链接；没有启动采集。');
 if(data.result==='existing'&&(scope.shop_id&&matches.some(row=>row.shopId!==scope.shop_id)||scope.target_id&&!matches.some(row=>row.targetId===scope.target_id)))throw new Error('核对结果与指定店铺不符，已停止操作。');
 return {result:data.result,duplicate:data.duplicate,matches,matchBasis:safeText(data.match_basis),checkedAt:safeText(data.checked_at)};
}
export async function readShopDuplicate(fetcher,scope,options={}){
 if(options.signal?.aborted){const error=new Error('店铺核对已取消。');error.name='AbortError';throw error;}
 const keys=scope&&typeof scope==='object'&&!Array.isArray(scope)?Object.keys(scope):[];
 const identified=keys.length===1&&(keys[0]==='shop_id'?typeof scope.shop_id==='string'&&shopPattern.test(scope.shop_id):keys[0]==='target_id'&&typeof scope.target_id==='string'&&targetPattern.test(scope.target_id));
 const named=keys.length>0&&keys.every(key=>['name','url'].includes(key))&&keys.every(key=>scope[key]==null||typeof scope[key]==='string')&&(typeof scope.name==='string'&&scope.name.trim()||typeof scope.url==='string'&&scope.url.trim())&&(scope.name==null||scope.name.length<=200)&&(scope.url==null||scope.url.length<=4096);
 if(!identified&&!named)throw new Error('请提供准确店铺名称、链接或编号；没有启动采集。');
 const {data}=await readCollectionJson(fetcher,'/__pdd_shop_duplicate_check',{...options,method:'POST',body:JSON.stringify(scope)});
 return validateShopDuplicate(data,scope);
}
export function duplicateNeedsChoice(check){return Boolean(check&&['existing','name_conflict','identity_conflict'].includes(check.result));}
export async function readDuplicateTask(fetcher,match,options={}){
 if(options.signal?.aborted){const error=new Error('原任务读取已取消。');error.name='AbortError';throw error;}
 const id=match?.active?.id;if(typeof id!=='string'||!/^(?:onboard|intake)_[0-9a-f]{32}$/.test(id))throw new Error('请查看这家店铺的当前采集进度。');
 const registration=id.startsWith('intake_'),path=registration?`/__pdd_competitor_status?job_id=${encodeURIComponent(id)}`:`/__pdd_collection_onboard?id=${encodeURIComponent(id)}`;
 const {data}=await readCollectionJson(fetcher,path,options);
 const statuses=['queued','waiting_maintenance','running','ready','complete','partial','succeeded','failed','manual_review','cancelled','interrupted','needs_login','needs_browser','needs_url'];
 const mismatched=registration?data.job_id!==id:data.id!==id||!targetPattern.test(data.target_id||'')||(match.shopId?data.shop_id!==match.shopId:data.target_id!==match.targetId);
 if(!statuses.includes(data.status)||mismatched)throw new Error('进度与原店铺任务不符，请核对后再操作。');
 return {status:data.status,message:safeText(data.message,'原任务状态已读取，请继续查看本店进度。')};
}
export function duplicateShopHref(match,currentHref,{task=false}={}){
 if(!match||!targetPattern.test(match.targetId||''))return null;
 const url=new URL(currentHref);url.searchParams.delete('f.run_id');url.searchParams.delete('pdd_shop');url.searchParams.delete('pdd_target');
 if(match.shopId&&match.verified&&!match.deleted&&!task&&match.historyCount>0){url.searchParams.set('pdd_view','warehouse');url.searchParams.set('pdd_shop',match.shopId);url.searchParams.delete('pdd_tool');}
 else{url.searchParams.set('pdd_view','portfolio');url.searchParams.set('pdd_tool','collection');url.searchParams.set('pdd_target',match.targetId);}
 return url.pathname+url.search+url.hash;
}
export async function startDuplicateUpdate(fetcher,match,options={}){
 if(options.signal?.aborted){const error=new Error('本次更新已取消。');error.name='AbortError';throw error;}
 if(match?.verified!==true||match.deleted!==false||typeof match.shopId!=='string'||!shopPattern.test(match.shopId)||typeof match.targetId!=='string'||!targetPattern.test(match.targetId)||match.active)throw new Error('请先核对这家店铺的身份或当前任务。');
 if(!Number.isSafeInteger(match.historyCount)||match.historyCount<0)throw new Error('已有采集记录尚未确认，请核对原店铺。');
 if(match.historyCount===0){
  if(typeof match.readyOnboardingId!=='string'||!/^onboard_[0-9a-f]{32}$/.test(match.readyOnboardingId))throw new Error('这家店尚无采集记录，请先继续原店铺核验。');
  const {data}=await readCollectionJson(fetcher,'/__pdd_collection_onboard_collect',{...options,method:'POST',body:JSON.stringify({id:match.readyOnboardingId})});
  const consent=['queued','waiting_maintenance','running'].includes(data.status)&&['collect_shop','waiting_maintenance'].includes(data.stage)&&typeof data.collection_requested_at==='string'&&Number.isFinite(Date.parse(data.collection_requested_at));
  const child=data.job?.kind==='shop'?data.job:null,childValid=child&&child.shop_id===match.shopId&&/^collect_[0-9a-f]{32}$/.test(child.id||'')&&data.collection_job_id===child.id&&['queued','waiting_maintenance','running','awaiting_host','validating'].includes(child.status);
  if(data.id!==match.readyOnboardingId||data.shop_id!==match.shopId||!consent||child&&!childValid||data.collection_job_id&&!childValid)throw new Error('首次采集结果尚未确认，请查看原店铺任务，不要重复提交。');
  return data;
 }
 const {data}=await readCollectionJson(fetcher,'/__pdd_collection_start',{...options,method:'POST',body:JSON.stringify({shop_id:match.shopId,kind:'shop'})});
 if(data.job?.shop_id!==match.shopId||data.job?.kind!=='shop'||!/^collect_[0-9a-f]{32}$/.test(data.job?.id||'')||!['queued','waiting_maintenance','running','awaiting_host','validating'].includes(data.job.status))throw new Error('服务尚未确认本店更新任务，请先查看当前进度，不要重复提交。');
 return data;
}
