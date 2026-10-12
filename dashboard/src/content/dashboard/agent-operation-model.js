import {readableText} from './business-presentation.js';

export const operationIntent=message=>typeof message==='string'&&/采集|补采|^\s*(?:(?:请|帮我|麻烦|我想|我要|我需要)\s*)?更新|查(?:询|看)?(?:采集)?进度|停止任务|取消任务|Agent能做什么|Agent可以做什么|^\s*(?:确认|好的|好|可以|开始吧|就这个|执行|取消)\s*[。！!？?]*$/iu.test(message);
export const dialogueReply=(message,result)=>{
 if(!['awaiting_choice','awaiting_confirmation'].includes(result?.status)||!/^[0-9a-f]{48}$/u.test(result?.dialogue_token||''))return false;
 const value=message.trim().replace(/[。！!？?]+$/u,'').trim().replace(/^(?:请|帮我|麻烦)(?:帮我)?\s*/u,'').replace(/^我(?:想|要|需要)\s*/u,'').replace(/(?:一下|吧)+$/u,'').trim();
 return /^(确认|确认采集|确认执行|好的|好|可以|开始|就这个|执行|开始采集|取消|先不采集|不采集了|暂时不要|不了|算了)$/u.test(value)||(result.choices||[]).some(choice=>choice.label===value);
};
export const operationActive=result=>['running','cancelling'].includes(result?.status);
const STATES={queued:'排队中',running:'采集中',host_claiming:'连接中',awaiting_host:'等待接入',awaiting_browser:'等待浏览器',validating:'核验中',complete:'已完成',partial:'部分采集',needs_login:'等待登录',needs_url:'需要店铺入口',needs_browser:'需要连接浏览器',manual_review:'需要复核',failed:'采集未完成',cancelled:'已停止',interrupted:'已中断',missed:'未执行'};
export const collectionLabel=(job,pageUpdated=false)=>{
 if(!job)return '尚无采集任务';
 if(job.status==='complete'&&(job.kind==='shop'||job.reason==='dashboard_build_failed'))return job.dashboard_built===true||pageUpdated?'本轮完成':'页面待更新';
 return STATES[job.status]||'状态待核对';
};
export const publishedCollection=(row,runs=[])=>row?.job?.status==='complete'&&row.job.kind==='shop'&&typeof row.job.saved_run_id==='string'&&runs.some(run=>run.run_id===row.job.saved_run_id&&run.shop_id===row.shop_id&&run.status==='complete'&&run.end_boundary_observed===true);
export function operationMessage(result,runs=[]){
 const saved=(result?.rows||[]).filter(row=>row.job?.status==='complete'&&row.job.reason==='dashboard_build_failed');
 if(result?.status==='paused'&&saved.length){
  if(saved.every(row=>publishedCollection(row,runs))){
   const allDone=result.targets.length===result.rows.length&&result.rows.every(row=>row.job?.status==='complete'&&(row.job.dashboard_built===true||publishedCollection(row,runs)));
   return allDone?'商品和主图已保存，页面已更新。':'已保存店铺的页面已更新，其余任务仍暂停。';
  }
  return '商品和主图已保存，页面待更新；后续店铺暂停，无需重新采集。';
 }
 return result?.message;
}
export function validOperationResult(value){
 if(value?.operation!==true||!['clarify','awaiting_choice','awaiting_confirmation','running','cancelling','completed','paused','cancelled'].includes(value.status)||!Array.isArray(value.targets)||!Array.isArray(value.rows)||value.targets.length>50)return false;
 if(value.allow_multiple!==undefined&&(value.allow_multiple!==true||value.status!=='awaiting_choice'))return false;
 const ids=new Set();
 for(const row of value.targets){if(!/^shop_[0-9a-f]{24}$/u.test(row?.shop_id)||typeof row.shop_name!=='string'||ids.has(row.shop_id))return false;ids.add(row.shop_id);}
 if(value.rows.some(row=>!ids.has(row?.shop_id)||row?.job&&(!/^collect_[0-9a-f]{32}$/u.test(row.job.id)||typeof row.job.status!=='string')))return false;
 if(operationActive(value)&&!/^[0-9a-f]{48}$/u.test(value.request_id))return false;
 if(value.status==='awaiting_confirmation'&&!/^[0-9a-f]{48}$/u.test(value.confirmation_token))return false;
 if(value.dialogue_token!==undefined&&!/^[0-9a-f]{48}$/u.test(value.dialogue_token))return false;
 if(value.status==='awaiting_choice'){
  if(!/^[0-9a-f]{48}$/u.test(value.dialogue_token)||!Array.isArray(value.choices)||!value.choices.length||value.choices.length>100||value.targets.length||value.rows.length)return false;
  const choices=new Set();
  for(const choice of value.choices){if(!/^[0-9a-f]{24}$/u.test(choice?.id)||choices.has(choice.id)||!['shop','category'].includes(choice.type)||value.allow_multiple===true&&choice.type!=='shop'||typeof choice.label!=='string'||!choice.label.trim()||choice.label.length>200||typeof choice.note!=='string'||choice.note.length>250)return false;choices.add(choice.id);}
 }
 return typeof value.message==='string';
}
export function multiShopChoice(result,selected){
 if(!validOperationResult(result)||result.status!=='awaiting_choice'||result.allow_multiple!==true||!Array.isArray(selected)||!selected.length||selected.length>50)return null;
 const ids=new Set(selected),allowed=new Set(result.choices.map(choice=>choice.id));
 if(ids.size!==selected.length||selected.some(id=>!allowed.has(id)))return null;
 return {operation_choice:{token:result.dialogue_token,options:result.choices.filter(choice=>ids.has(choice.id)).map(choice=>choice.id)}};
}
export function collectionProgress(row,pageUpdated=false){
 const job=row?.job;if(!job)return '';
 const progress=job.progress||{},images=job.images||{};
 const count=Number.isSafeInteger(progress.cards)&&progress.cards>=0?`已读 ${progress.cards} 张`:'';
 const coverage=Number.isSafeInteger(images.saved)&&Number.isSafeInteger(images.total)?`主图 ${images.saved}/${images.total}`:'';
 const sku=job.sku||{};
 const specs=Number.isSafeInteger(sku.completed)&&Number.isSafeInteger(sku.total)?`规格 ${sku.completed}/${sku.total}`:'';
 const phase=job.status==='complete'&&job.reason==='dashboard_build_failed'?(pageUpdated?'商品已保存，页面已更新':'商品已保存，页面待更新'):readableText(progress.phase||job.message,'');
 return [count,coverage,specs,phase].filter(Boolean).join(' · ');
}
