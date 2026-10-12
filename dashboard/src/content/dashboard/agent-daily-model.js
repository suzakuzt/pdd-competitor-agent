import {readableText} from './business-presentation.js';
import {exactSingleCardSales} from './product-tables-model.js';

const list=value=>Array.isArray(value)?value:[];
const id=value=>typeof value==='string'&&/^shop_[0-9a-f]{24}$/u.test(value);
const observation=value=>Number.isSafeInteger(value)&&value>0;
const number=value=>Number.isFinite(value)?value:null;
export const dailyCopy=(value,max=1600)=>typeof value==='string'&&value.length<=max?readableText(value,''):'';
export function dailyDate(value){
 if(typeof value!=='string'||!/^\d{4}-\d{2}-\d{2}$/u.test(value))return '';
 const epoch=Date.parse(`${value}T00:00:00Z`);
 return Number.isFinite(epoch)&&new Date(epoch).toISOString().slice(0,10)===value?value:'';
}

export function dailyBeijingDate(value=new Date()){
 const time=value instanceof Date?value.getTime():Date.parse(value);
 return Number.isFinite(time)?new Date(time+8*3600000).toISOString().slice(0,10):'';
}
export function dailySnapshotMatches(report,snapshot){
 return Boolean(report?.snapshot?.id&&report.snapshot.id===snapshot?.id&&report.snapshot.generated_at&&report.snapshot.generated_at===snapshot?.generatedAt);
}
const unique=rows=>{
 const index=new Map();
 for(const row of rows){const key=row.observation_id;index.set(key,index.has(key)?null:row);}
 return index;
};
const runDate=run=>dailyBeijingDate(run?.observed_to||run?.observed_from);
const complete=run=>run?.status==='complete'&&run.end_boundary_observed===true;
const comparisonDays=(from,to)=>dailyDate(from)&&dailyDate(to)?Math.round((Date.parse(`${to}T00:00:00Z`)-Date.parse(`${from}T00:00:00Z`))/86400000):null;

// The formal dashboard names this query competitor_shops. Older embedding
// callers may provide shops instead; disagreeing identities cannot be borrowed.
export function dailyShopMetadata(queries,shopId){
 const actual=list(queries.competitor_shops?.rows).filter(shop=>shop.shop_id===shopId),legacy=list(queries.shops?.rows).filter(shop=>shop.shop_id===shopId);
 const conflict=actual.length>1||legacy.length>1||actual.length===1&&legacy.length===1&&actual[0].shop_name!==legacy[0].shop_name;
 return {row:conflict?null:actual[0]||legacy[0]||null,conflict};
}

export function dailyDecisionRecords(report,profile,queries,snapshot){
 const shopIds=new Set(list(profile.shop_ids).filter(id)),names=new Map(list(profile.shop_ids).map((sid,index)=>[sid,dailyCopy(list(profile.shop_names)[index],100)]));
 const rows=unique(list(queries.observations?.rows)),runs=new Map(list(queries.runs?.rows).map(run=>[run.run_id,run]));
 const matching=(sid,oid)=>{const row=rows.get(oid),run=runs.get(row?.run_id);return shopIds.has(sid)&&row&&run?.shop_id===sid?row:null;};
 const seen=new Set();
 const followed=dailySnapshotMatches(report,snapshot)?list(report.followed).flatMap(item=>{
  const row=matching(item?.shop_id,item?.observation_id);
  if(!row||row.run_id!==item.run_id||seen.has(row.observation_id))return [];
  seen.add(row.observation_id);return [{row,shopId:item.shop_id,addedAt:typeof item.added_at==='string'&&Number.isFinite(Date.parse(item.added_at))?item.added_at:''}];
 }):[];
 const trials=list(report.trials).flatMap(item=>{
  if(!shopIds.has(item?.shop_id)||item.user_input_only!==true||item.platform_verified!==false||typeof item.trial_id!=='string'||!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/u.test(item.trial_id)||!Number.isSafeInteger(item.revision)||item.revision<1)return [];
  const name=dailyCopy(item.name,160),summary=dailyCopy(item.summary,1000),actual=item.actual||{};
  if(!name||!summary)return [];
  const metadata=dailyShopMetadata(queries,item.shop_id),shopName=metadata.conflict?'':metadata.row?dailyCopy(metadata.row.shop_name,100):names.get(item.shop_id);
  if(!shopName)return [];
  return [{trialId:item.trial_id,revision:item.revision,shopId:item.shop_id,shopName,observationId:observation(item.observation_id)?item.observation_id:null,actionable:observation(item.observation_id),name,summary,from:dailyDate(actual.period_start),to:dailyDate(actual.period_end),needsResults:actual.paid_orders===null||actual.paid_orders===undefined||actual.net_receipts===null||actual.net_receipts===undefined}];
 }).slice(0,20);
 const plan=report.collection_plan,time=typeof plan?.time==='string'&&/^(?:[01]\d|2[0-3]):[0-5]\d$/u.test(plan.time)?plan.time:'';
 const blocked=plan?.blocked===true||typeof plan?.blocked==='string'&&Boolean(plan.blocked)||plan?.blocked&&typeof plan.blocked==='object'&&Object.keys(plan.blocked).length>0;
 const collectionPlan=typeof plan?.enabled==='boolean'?{label:blocked?'每日采集异常暂停':plan.enabled?`每日采集${time?` ${time}`:''}已启用`:'每日采集未启用',count:new Set(list(plan.shop_ids).filter(id)).size}:null;
 return {followed,trials,collectionPlan};
}

// Report numbers are calculated by the local service. The view still checks both
// source rows and their arithmetic, rather than trusting model-authored cards.
export function dailyCandidateEvidence(candidate,{queries,shopIds,rowsById,runsById,reportDate}){
 const growth={...candidate,...(candidate?.growth&&typeof candidate.growth==='object'?candidate.growth:{})};
 const row=rowsById.get(candidate?.observation_id),run=runsById.get(candidate?.run_id);
 if(!id(candidate?.shop_id)||!shopIds.has(candidate.shop_id)||!observation(candidate?.observation_id)||!row||!run||run.shop_id!==candidate.shop_id||row.run_id!==run.run_id||row.shop_id&&row.shop_id!==candidate.shop_id)return null;
 const metadata=dailyShopMetadata(queries,candidate.shop_id);
 if(!metadata.row)return null;
 const previous=rowsById.get(growth.previous_observation_id),previousRun=runsById.get(growth.previous_run_id);
 const previousValue=exactSingleCardSales(previous),currentValue=exactSingleCardSales(row);
 const from=dailyDate(growth.from_date),to=dailyDate(growth.to_date),delta=number(growth.delta);
 const validPair=Boolean(previous&&previousRun&&previousRun.shop_id===candidate.shop_id&&previous.run_id===previousRun.run_id&&(!previous.shop_id||previous.shop_id===candidate.shop_id)&&previousRun.run_id!==run.run_id&&complete(run)&&complete(previousRun)&&from&&to&&from<to&&from===runDate(previousRun)&&to===runDate(run)&&Date.parse(previousRun.observed_to)<Date.parse(run.observed_to)&&previousValue!==null&&currentValue!==null&&['已拼','已抢'].includes(previous.sales_label)&&['已拼','已抢'].includes(row.sales_label)&&delta!==null&&delta>0&&growth.previous_value===previousValue&&growth.current_value===currentValue&&delta===currentValue-previousValue);
 let basis='',rate=null;
 if(validPair){
  if(growth.basis==='confirmed_goods_id'&&growth.identity_confirmed!==false&&row.identity_status==='unique_goods_id'&&previous.identity_status==='unique_goods_id'&&row.goods_id&&row.goods_id===previous.goods_id){
   const duplicates=list(queries.observations?.rows).filter(item=>[run.run_id,previousRun.run_id].includes(item.run_id)&&item.goods_id===row.goods_id);
   if(duplicates.length===2)basis='confirmed_goods_id';
  }else if(growth.basis==='provisional_title_image'&&row.title&&row.title===previous.title&&row.image_url&&row.image_url===previous.image_url&&(!row.goods_id||!previous.goods_id||row.goods_id===previous.goods_id)&&[run.run_id,previousRun.run_id].every(runId=>list(queries.observations?.rows).filter(item=>item.run_id===runId&&item.title===row.title&&item.image_url===row.image_url).length===1))basis='provisional_title_image';
  if(previousValue>0&&number(growth.growth_rate)!==null&&Math.abs(growth.growth_rate-delta/previousValue)<1e-8)rate=growth.growth_rate;
 }
 const verified=Boolean(validPair&&basis),isToday=to===reportDate;
 return {row,run,previous:verified?previous:null,previousRun:verified?previousRun:null,shopId:candidate.shop_id,shopName:dailyCopy(metadata.row.shop_name,100)||'观察店铺',growth:verified?{delta,rate,previousValue,currentValue,from,to,basis,days:comparisonDays(from,to),comparison:dailyCopy(growth.comparison,40),rapid:growth.rapid_growth===true}:null,state:!verified?'data_needed':!isToday?'stale_data':basis==='confirmed_goods_id'?'follow':'verify',label:!verified?'补充可比数据':!isToday?'补今日数据':basis==='confirmed_goods_id'?'有增长，值得观察':'需要核对身份'};
}

export function dailyBriefView(payload,queries,snapshot,now=new Date()){
 const profile=payload?.profile||{},shopIds=new Set(list(profile.shop_ids).filter(id));
 const report=payload?.report,reportDate=dailyDate(report?.date),today=dailyBeijingDate(now);
 const base={status:payload?.status||'loading',category:dailyCopy(profile.category_label,80)||'观察清单',shopCount:shopIds.size,message:dailyCopy(payload?.message,400),date:reportDate,today,candidates:[],shops:[],sourceRows:[],sourceRuns:[],summary:'',limitations:[],nextQuestion:'',followed:[],trials:[],collectionPlan:null,fresh:false};
 if(!report||!reportDate||!shopIds.size||!profile.enabled)return base;
 const reportedIds=list(report.covered_shop_ids?.length?report.covered_shop_ids:report.shop_ids?.length?report.shop_ids:list(report.shops).map(shop=>shop.shop_id));
 if(reportedIds.length!==shopIds.size||new Set(reportedIds).size!==shopIds.size||reportedIds.some(value=>!shopIds.has(value)))return {...base,status:'scope_changed',message:'观察清单已变化，正在核对对应店铺。'};
 const fresh=payload.status==='ready'&&payload.report_current!==false&&reportDate===today;
 const summary=dailyCopy(report.summary),nextQuestion=dailyCopy(report.next_question,400),limitations=list(report.limitations).map(value=>dailyCopy(value,300)).filter(Boolean).slice(0,6);
 const value={...base,...dailyDecisionRecords(report,profile,queries,snapshot),fresh,summary,nextQuestion,limitations,generatedAt:typeof report.generated_at==='string'&&Number.isFinite(Date.parse(report.generated_at))?report.generated_at:''};
 if(!dailySnapshotMatches(report,snapshot))return {...value,fresh:false,status:'snapshot_changed',message:'商品资料已更新，刷新页面后可查看对应图卡。'};
 const runs=list(queries.runs?.rows),runsById=new Map();
 for(const run of runs)runsById.set(run.run_id,runsById.has(run.run_id)?null:run);
 const context={queries,shopIds,runsById,rowsById:unique(list(queries.observations?.rows)),reportDate};
 const seen=new Set();
 const candidates=[...list(report.candidates),...list(report.provisional_candidates)].flatMap(candidate=>{
  const item=dailyCandidateEvidence(candidate,context);
  if(!item||seen.has(item.row.observation_id))return [];
  seen.add(item.row.observation_id);return [item];
 }).slice(0,15);
 const profileNames=new Map(list(profile.shop_ids).map((value,index)=>[value,dailyCopy(list(profile.shop_names)[index],100)]));
 const shops=list(report.shops).flatMap(shop=>{
  const metadata=dailyShopMetadata(queries,shop.shop_id);
  if(!shopIds.has(shop.shop_id))return [];
  const comparisons=list(shop.comparisons).filter(item=>['previous','recent','yesterday','day_before'].includes(item.key||item.comparison));
  const selected=shop.selected_comparison&&typeof shop.selected_comparison==='object'?shop.selected_comparison:null;
  const available=item=>['available','no_growth'].includes(item?.state)&&number(item.compared_count)>0&&item.to_date===reportDate;
  const comparison=selected||comparisons.find(item=>(item.key||item.comparison)==='previous'&&available(item))||comparisons.find(item=>['yesterday','day_before'].includes(item.key||item.comparison)&&available(item))||comparisons.find(item=>(item.key||item.comparison)==='previous')||comparisons[0];
  const latestAt=shop.freshness?.last_complete_at||shop.freshness?.latest_at;
  const latest=dailyDate(shop.latest_date)||dailyDate(shop.data_date)||dailyDate(shop.freshness?.last_complete_date)||(latestAt?dailyBeijingDate(latestAt):'');
  const comparable=latest===reportDate&&(comparison?available(comparison):shop.comparable===true);
  const from=dailyDate(comparison?.from_date),to=dailyDate(comparison?.to_date),days=comparisonDays(from,to);
  const interval=from&&to&&days>0?`${from} → ${to} · 间隔 ${days} 天`:'';
  const changes=comparable&&Number.isSafeInteger(comparison?.growth_count)?`${comparison.growth_count} 项区间展示数增长${Number.isSafeInteger(comparison?.rapid_count)?`，其中 ${comparison.rapid_count} 项快速增长`:''}`:dailyCopy(shop.change_summary||shop.change||shop.summary,180)||'暂无可比变化';
  const gaps=list(shop.gaps||shop.limitations).map(value=>dailyCopy(value,180)).filter(Boolean).filter(value=>!comparable||!/(?:缺少|缺).*\d{4}-\d{2}-\d{2}.*完整采集/u.test(value));
  return [{shopId:shop.shop_id,name:metadata.row?dailyCopy(metadata.row.shop_name,100)||'观察店铺':metadata.conflict?'店铺名称待核对':profileNames.get(shop.shop_id)||'尚无商品记录的店铺',date:latest,comparable,interval,days,changes,gap:!comparable?dailyCopy(comparison?.note,180)||dailyCopy(shop.summary,180)||gaps[0]||'缺少完整可比记录':gaps[0]||'成本与试卖结果待补'}];
 });
 const sourceRows=[...new Set(candidates.flatMap(item=>[item.row,...(item.previous?[item.previous]:[])]))];
 const sourceRuns=[...new Set(candidates.flatMap(item=>[item.run,...(item.previousRun?[item.previousRun]:[])]))];
 return {...value,candidates,shops,sourceRows,sourceRuns,rejectedCount:list(report.candidates).length+list(report.provisional_candidates).length-candidates.length};
}

export function dailyCandidateQuestion(item,action){
 const shop=dailyCopy(item?.shopName,100),title=dailyCopy(item?.row?.title,300);
 if(!shop||!title||!observation(item?.row?.observation_id)||!id(item.shopId))return '';
 return action==='watch'?`请把「${shop}」的「${title}」纳入关注，先让我核对具体商品和跟进目标，再确认保存。`:`请评估「${shop}」的「${title}」是否值得跟进，结合已核对增长，先询问进货成本、运费和试卖目标，再判断预期。`;
}

export function dailyTrialQuestion(item){
 const shop=dailyCopy(item?.shopName,100),name=dailyCopy(item?.name,160);
 if(!shop||!name||!id(item?.shopId))return '';
 return item.needsResults?`请核对「${shop}」关联的试品「${name}」，先问我实际订单、结算回款、各项成本和记录期间，核对预期后预览更新，等我确认再保存。`:`请核对「${shop}」关联的试品「${name}」是否按照预期走，读取我的试卖记录，比较计划与实际；缺少依据先问我，不从竞品销量推算自家利润。`;
}
