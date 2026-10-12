import {readableText} from './business-presentation.js';

export const conversationId=value=>typeof value==='string'&&/^[a-f0-9]{48}$/u.test(value)?value:null;
export const TASK_STATES={waiting:'等你补充',running:'正在处理',completed:'已完成',blocked:'需要处理',cancelled:'已取消'};
const clean=(value,max)=>typeof value==='string'&&value.length<=max?readableText(value,''):'';
export function taskBrief(value){
 if(!value||typeof value!=='object'||!Object.hasOwn(TASK_STATES,value.status))return null;
 const goal=clean(value.goal,240),owner=clean(value.owner,60);
 if(!goal||!Array.isArray(value.steps)||value.steps.length>6)return null;
 const steps=value.steps.map(step=>({label:clean(step?.label,80),status:step?.status}));
 if(steps.some(step=>!step.label||!Object.hasOwn(TASK_STATES,step.status)))return null;
 return {goal,owner,status:value.status,steps,next_question:clean(value.next_question,240)};
}
export function taskActions(value){
 if(!Array.isArray(value)||value.length>3)return [];
 const seen=new Set();
 return value.flatMap(action=>{
  const label=clean(action?.label,30),message=clean(action?.message,200);
  if(!label||!message||seen.has(message))return [];
  seen.add(message);return [{label,message}];
 });
}
export function taskPolling(result){
 return result?.follow_up_status==='running'||result?.follow_up_status==='waiting'&&['running','cancelling'].includes(result.status);
}
export function taskAnalysis(result){
 const answer=result?.analysis_result;
 return result?.follow_up_status==='completed'&&answer?.status==='completed'&&typeof answer.answer==='string'&&
  Array.isArray(answer.observation_ids)&&Array.isArray(answer.scope?.run_ids)&&typeof answer.scope.shop_id==='string'&&
  Array.isArray(result.targets)&&result.targets.some(target=>target.shop_id===answer.scope.shop_id)&&
  result.rows?.some(row=>row.shop_id===answer.scope.shop_id&&row.job?.kind==='shop'&&row.job.status==='complete'&&row.job.dashboard_built===true&&answer.scope.run_ids.includes(row.job.saved_run_id))?answer:null;
}
export const latestGoodsHref=shopId=>/^shop_[a-f0-9]{24}$/u.test(shopId||'')?`/?pdd_view=products&pdd_tool=filter&pdd_shop=${shopId}&view=1&tab=dashboard`:null;
