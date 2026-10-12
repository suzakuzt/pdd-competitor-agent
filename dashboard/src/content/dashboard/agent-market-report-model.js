import {readableText,userMessage} from './business-presentation.js';
import {readCollectionJson} from './collection-request.js';
import {verifiedCardImage} from './verified-image.js';

const list=value=>Array.isArray(value)?value:[];
const sid=value=>typeof value==='string'&&/^shop_[a-f0-9]{24}$/u.test(value);
const key=value=>typeof value==='string'&&/^[A-Za-z0-9_:-]{1,180}$/u.test(value);
const count=value=>Number.isSafeInteger(value)&&value>=0?value:null;
const number=value=>typeof value==='number'&&Number.isFinite(value)?value:null;
const nonnegative=value=>number(value)!==null&&value>=0?value:null;
export const marketReportCopy=(value,max=1200)=>typeof value==='string'&&value.length<=max&&!/<\/?[a-z][^>]*>/iu.test(value)?readableText(value,''):'';
export const marketReportDate=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/u.test(value)&&Number.isFinite(Date.parse(value))&&new Date(value+'T00:00:00Z').toISOString().slice(0,10)===value?value:'';
export const MARKET_PRICE_LABELS={plain_display:'普通展示价',coupon_display:'显式券后价'};
export function marketPriceStats(value){
 if(!value||typeof value!=='object'||Array.isArray(value)||count(value.count)===null)return null;
 const fields=['mean','median','p25','p75','minimum','maximum','median_shop_price','leave_one_shop_out_median_min','leave_one_shop_out_median_max'],stats={count:value.count,shopCount:count(value.shop_count)};
 for(const field of fields){if(value[field]!=null&&nonnegative(value[field])===null)return null;stats[field]=value[field]??null;}
 if(!stats.count&&fields.some(field=>stats[field]!==null))return null;
 const ordered=['minimum','p25','median','p75','maximum'].map(field=>stats[field]).filter(value=>value!==null);
 if(ordered.some((value,index)=>index>0&&value<ordered[index-1]))return null;
 if(stats.mean!==null&&(stats.minimum!==null&&stats.mean<stats.minimum-1e-6||stats.maximum!==null&&stats.mean>stats.maximum+1e-6))return null;
 return stats;
}
export function marketReportReference(value,shops){
 if(!value||!sid(value.shop_id)||!shops.has(value.shop_id)||!key(value.run_id)||!Number.isSafeInteger(value.observation_id)||value.observation_id<=0)return null;
 return {shop_id:value.shop_id,run_id:value.run_id,observation_id:value.observation_id,observed_date:marketReportDate(value.observed_date),...(Number.isSafeInteger(value.previous_observation_id)&&value.previous_observation_id>0&&key(value.previous_run_id)?{previous_observation_id:value.previous_observation_id,previous_run_id:value.previous_run_id}:{}),...(typeof value.basis==='string'?{basis:value.basis}:{})};
}
function groupRows(value,shops){
 if(!Array.isArray(value)||value.length>10000)return [];
 const seen=new Set();return value.flatMap(row=>{
  if(!key(row?.key)||seen.has(row.key)||!marketReportCopy(row.label,260)||count(row.listing_count)===null||count(row.shop_count)===null||row.shop_count>shops.size)return [];
  const refs=list(row.source_samples).map(ref=>marketReportReference(ref,shops));if(refs.some(ref=>!ref))return [];
  seen.add(row.key);return [{...row,label:marketReportCopy(row.label,260),listing_count:row.listing_count,shop_count:row.shop_count,source_samples:refs,priceStats:Object.fromEntries(Object.keys(MARKET_PRICE_LABELS).map(basis=>[basis,marketPriceStats(row.price_stats?.[basis])]))}];
 });
}
function growthSummary(value){
 if(!value||typeof value!=='object')return null;
 const fields=['listing_count','comparable_listing_count','growth_listing_count','rapid_listing_count','uncomparable_listing_count','shop_count','comparable_shop_count','growth_shop_count'],result={};
 for(const field of fields){result[field]=count(value[field]);if(result[field]===null)return null;}
 if(result.growth_listing_count>result.comparable_listing_count||result.rapid_listing_count>result.growth_listing_count||result.comparable_listing_count>result.listing_count||result.comparable_shop_count>result.shop_count||result.growth_shop_count>result.comparable_shop_count)return null;
 result.median_delta=number(value.median_delta);result.median_growth_rate=number(value.median_growth_rate);result.growth_share=number(value.growth_share);
 if(result.growth_share!==null&&(result.growth_share<0||result.growth_share>1||!result.comparable_listing_count||Math.abs(result.growth_share-result.growth_listing_count/result.comparable_listing_count)>1e-5))return null;
 return result;
}
export function marketGrowthRows(group,channel){
 if(!['confirmed','provisional'].includes(channel))return [];
 return list(group?.ip_rows).flatMap(row=>{const growth=growthSummary(row[channel]);return growth&&growth.comparable_listing_count?[{label:row.label,key:row.key,comparable: growth.comparable_listing_count,growing:growth.growth_listing_count,rapid:growth.rapid_listing_count}]:[];});
}
export function marketClassificationView(view,dimension){
 if(!view||!['ip','form','style'].includes(dimension))return null;
 const rows=view.groups[dimension],total=count(view.coverage.selected_listing_count),overlapping=dimension==='style';
 const knownRows=rows.filter(row=>!['unknown','multi'].includes(row.key)),reviewRows=rows.filter(row=>['unknown','multi'].includes(row.key));
 const unknown=reviewRows.find(row=>row.key==='unknown'),multi=reviewRows.find(row=>row.key==='multi');
 const fallback={ip:'unknown_ip_count',form:'unknown_form_count',style:'title_style_unknown_count'}[dimension],multiKey={ip:'multi_ip_count',form:'multi_form_count'}[dimension];
 const unknownCount=unknown?.listing_count??count(view.coverage[fallback]),multiCount=multi?.listing_count??(overlapping?0:count(view.coverage[multiKey]));
 const knownCount=knownRows.reduce((sum,row)=>sum+row.listing_count,0),identifiedCount=overlapping&&total!==null&&unknownCount!==null&&unknownCount<=total?total-unknownCount:overlapping?null:knownCount;
 const unknownEvidence=count(view.coverage[fallback]),multiEvidence=count(view.coverage[multiKey]);
 const consistent=(unknownEvidence===null||unknownEvidence===unknownCount)&&(multiEvidence===null||multiEvidence===multiCount);
 const reconciled=consistent&&total!==null&&unknownCount!==null&&multiCount!==null&&(overlapping?identifiedCount!==null:knownCount+unknownCount+multiCount===total);
 return {dimension,total,knownRows,reviewRows,knownCount,identifiedCount,unknownCount,multiCount,reconciled,overlapping,identifiedShare:total>0&&identifiedCount!==null?identifiedCount/total:null,unknownShare:total>0&&unknownCount!==null?unknownCount/total:null,multiShare:total>0&&multiCount!==null?multiCount/total:null};
}
function growthProducts(values,group,shops,mode,{zeroOnly=false}={}){
 if(!Array.isArray(values)||values.length>group.requested_top_n)return null;
 const seen=new Set(),products=[];let previousSort=Infinity;
 const confidence=group.basis==='confirmed'?'confirmed_goods_id':'provisional_title_image';
 for(let index=0;index<values.length;index++){
  const row=values[index],ref=marketReportReference(row,shops),old=number(row?.previous_value),current=number(row?.current_value),delta=number(row?.delta),rate=number(row?.growth_rate);
  if(!ref||!ref.previous_observation_id||row.run_id===row.previous_run_id||seen.has(row.observation_id)||row.rank!==index+1||row.rank_by!==mode||row.shop_name!==shops.get(row.shop_id)||!marketReportCopy(row.title,600)||row.previous_date!==group.from_date||row.observed_date!==group.to_date||row.sales_label!==group.sales_label||row.sales_unit!=='件'||row.identity_confidence!==confidence||![group.basis,confidence].includes(row.match_basis)||old===null||old<0||current===null||current<0||delta===null||delta<=0||Math.abs(current-old-delta)>1e-7)return null;
  if(old===0?(rate!==null||zeroOnly===false&&mode==='growth_rate'):rate===null||Math.abs(delta/old-rate)>1e-7)return null;
  if(zeroOnly&&old!==0)return null;
  const sort=mode==='growth_rate'?rate:delta;if(sort===null||sort>previousSort+1e-9)return null;previousSort=sort;
  seen.add(row.observation_id);products.push({...row,title:marketReportCopy(row.title,600),price_raw:marketReportCopy(row.price_raw,160),previous_sales_raw:marketReportCopy(row.previous_sales_raw,160),sales_raw:marketReportCopy(row.sales_raw,160),basis_label:marketReportCopy(row.basis_label,160),previous_value:old,current_value:current,delta,growth_rate:rate});
 }
 return products;
}
export function marketGrowthTopGroups(value,shops){
 if(!Array.isArray(value)||value.length>48)return [];
 const seen=new Set();return value.flatMap(group=>{
  const days=marketReportDate(group?.from_date)&&marketReportDate(group.to_date)?(Date.parse(group.to_date)-Date.parse(group.from_date))/86400000:0;
  const groupKey=typeof group?.comparison_key==='string'&&/^[a-z0-9_:-]{1,80}$/u.test(group.comparison_key)?`${group.comparison_key}:${group.basis}:${group.sales_label}`:null;
  if(!groupKey||group.key!==groupKey||seen.has(group.key)||!Number.isSafeInteger(days)||days<=0||group.comparison_days!==days||!['confirmed','provisional'].includes(group.basis)||!['已拼','已抢'].includes(group.sales_label)||group.sales_unit!=='件'||!['growth_rate','delta'].includes(group.rank_by)||!Number.isSafeInteger(group.requested_top_n)||group.requested_top_n<1||group.requested_top_n>50||count(group.candidate_count)===null||count(group.rankable_count)===null||group.rankable_count>group.candidate_count||group.all_candidates_computed!==true||group.sampled!==false)return [];
  const modeRows={};for(const mode of ['growth_rate','delta']){const products=growthProducts(group.rankings?.[mode],group,shops,mode);if(!products)return [];modeRows[mode]=products;}
  const zeros=growthProducts(group.zero_baseline_products||[],group,shops,'delta',{zeroOnly:true});if(!zeros)return [];
  const selected=modeRows[group.rank_by];if(group.returned_count!==selected.length||selected.length>group.rankable_count||modeRows.delta.length>group.candidate_count)return [];
  const rankableCounts={growth_rate:count(group.rankable_counts?.growth_rate),delta:count(group.rankable_counts?.delta)};
  if(Object.keys(rankableCounts).some(mode=>rankableCounts[mode]===null||rankableCounts[mode]>group.candidate_count||rankableCounts[mode]<modeRows[mode].length))return [];
  seen.add(group.key);return [{...group,label:marketReportCopy(group.label,240),renderKey:`${group.comparison_key}-${group.basis}-${group.sales_label==='已拼'?'yipin':'yiqiang'}`,basisLabel:marketReportCopy(group.basis_label,180)||(group.basis==='confirmed'?'商品编号已核验':'同标题同原图 · 待核验'),rankBy:group.rank_by,rankableCounts,rankings:modeRows,zeroProducts:zeros}];
 });
}
export function marketProductImage(product,view,row,snapshot,assets){
 const ref=marketReportReference(product,view?.shops||new Map());if(!ref)return null;
 const current=(view.report.sources?.observation_ids||[]).includes(product.observation_id)&&(view.report.sources?.run_ids||[]).includes(product.run_id),historical=(view.report.daily_sources?.observation_ids||[]).includes(product.observation_id)&&(view.report.daily_sources?.run_ids||[]).includes(product.run_id);
 if(!current&&!historical)return null;
 const same=view.snapshot.id===snapshot?.id&&view.snapshot.generated_at===snapshot?.generatedAt;
 if(same&&row?.observation_id===product.observation_id&&row.run_id===product.run_id&&(!row.shop_id||row.shop_id===product.shop_id)){
  const local=verifiedCardImage(row,assets);if(local&&(!product.asset_sha256||product.asset_sha256===row.asset_sha256))return local;
 }
 const sha=product.asset_sha256,match=typeof product.image_url==='string'&&/^\/__pdd_image\/([a-f0-9]{64})$/u.exec(product.image_url);
 return product.image_status==='cached'&&typeof sha==='string'&&/^[a-f0-9]{64}$/u.test(sha)&&match&&match[1]===sha?product.image_url:null;
}
export function marketReportView(value){
 const report=value?.report||value;
 if(!report||typeof report!=='object'||report.report_version!=='agent_market_report_v2'||typeof report.as_of!=='string'||!Number.isFinite(Date.parse(report.as_of)))return null;
 const originalShops=list(report.scope?.shops);if(!originalShops.length||originalShops.length>300||report.scope.shop_count!==originalShops.length)return null;
 const shops=new Map();for(const row of originalShops){if(!sid(row?.shop_id)||shops.has(row.shop_id)||!marketReportCopy(row.shop_name,200))return null;shops.set(row.shop_id,marketReportCopy(row.shop_name,200));}
 const sourceShops=list(report.shop_rows||report.shops);if(sourceShops.length!==shops.size)return null;
 const seen=new Set(),shopRows=[],nameCounts=new Map(),namePositions=new Map();
 for(const name of shops.values())nameCounts.set(name,(nameCounts.get(name)||0)+1);
 for(const row of sourceShops){
  if(!sid(row?.shop_id)||!shops.has(row.shop_id)||seen.has(row.shop_id)||row.shop_name!==shops.get(row.shop_id)||count(row.listing_count)===null||typeof row.today_complete!=='boolean'||row.reference_date!=null&&!marketReportDate(row.reference_date))return null;
  seen.add(row.shop_id);
  const top=list(row.top_products).flatMap(product=>{
   if(!marketReportReference(product,shops)||product.shop_id!==row.shop_id||product.shop_name!==row.shop_name||!marketReportCopy(product.title,600))return [];
   return [{...product,title:marketReportCopy(product.title,600),price_raw:marketReportCopy(product.price_raw,160),sales_raw:marketReportCopy(product.sales_raw,160),ip_label:marketReportCopy(product.ip_label,150),form_label:marketReportCopy(product.form_label,150),style_labels:list(product.style_labels).map(label=>marketReportCopy(label,80)).filter(Boolean)}];
  });
  const topGroups=list(row.top_groups).flatMap(group=>{if(!['已拼','已抢'].includes(group?.sales_label)||!Array.isArray(group.products)||group.products.length>5)return [];const products=group.products.map(product=>top.find(item=>item.observation_id===product.observation_id&&item.run_id===product.run_id&&item.sales_label===group.sales_label));return products.some(product=>!product)?[]:[{salesLabel:group.sales_label,products}];});
  const shopName=shops.get(row.shop_id),namePosition=(namePositions.get(shopName)||0)+1;namePositions.set(shopName,namePosition);
  shopRows.push({...row,shopName,shopLabel:nameCounts.get(shopName)>1?`${shopName} · 入口${namePosition}`:shopName,reference_date:marketReportDate(row.reference_date),priceStats:Object.fromEntries(Object.keys(MARKET_PRICE_LABELS).map(basis=>[basis,marketPriceStats(row.price_stats?.[basis])])),topProducts:top,topGroups});
 }
 const groups=Object.fromEntries(['ip','form','style','price','intersection'].map(dimension=>[dimension,groupRows(report[dimension+'_rows'],shops)]));
 const growth=list(report.growth_groups).flatMap(group=>{
  if(!key(group?.key)||!marketReportDate(group.from_date)||!marketReportDate(group.to_date)||group.from_date>=group.to_date)return [];
  const confirmed=growthSummary(group.confirmed),provisional=growthSummary(group.provisional);if(!confirmed||!provisional)return [];
  return [{...group,from_date:group.from_date,to_date:group.to_date,confirmed,provisional,ip_rows:groupRows(group.ip_rows,shops),form_rows:groupRows(group.form_rows,shops),style_rows:groupRows(group.style_rows,shops),intersection_rows:groupRows(group.intersection_rows,shops)}];
 });
 const daily=list(report.daily_trend).filter(row=>marketReportDate(row?.date)&&count(row.complete_shop_count)!==null&&row.complete_shop_count<=shops.size).map(row=>({date:row.date,complete_shop_count:row.complete_shop_count,listing_count:count(row.listing_count),plain_mean:nonnegative(row.plain_mean),plain_median:nonnegative(row.plain_median),coupon_mean:nonnegative(row.coupon_mean),coupon_median:nonnegative(row.coupon_median),confirmed_comparable_count:count(row.confirmed_comparable_count),confirmed_growth_count:count(row.confirmed_growth_count),provisional_comparable_count:count(row.provisional_comparable_count),provisional_growth_count:count(row.provisional_growth_count)}));
 const coverage=report.coverage||{},insights=list(report.insights).flatMap(row=>marketReportCopy(row?.title,180)&&marketReportCopy(row.detail,1600)?[{title:marketReportCopy(row.title,180),detail:marketReportCopy(row.detail,1600),evidence:marketReportCopy(row.evidence,1600),action:marketReportCopy(row.action,500)}]:[]);
 const limitations=list(report.limitations).map(line=>marketReportCopy(line,1200)).filter(Boolean);
 const checkLabels={ip:'IP 分组',form:'产品形态分组',style:'标题风格分组',price:'价格档分组',intersection:'交叉分组'};
 const checks=list(report.cross_validation?.checks).flatMap(row=>marketReportCopy(row?.name,150)&&marketReportCopy(row.detail,900)?[{name:checkLabels[row.name]||userMessage(row.name,'数据完整性'),status:['passed','pass','ok'].includes(row.status)?'已核对':['failed','fail','blocked'].includes(row.status)?'待处理':'待核对',detail:marketReportCopy(row.detail,900)}]:[]);
 const nextActions=list(report.next_actions).length<=3?list(report.next_actions).flatMap(action=>{const label=userMessage(marketReportCopy(action?.label,60),''),message=userMessage(marketReportCopy(action?.message,1000),'');return label&&message?[{label,message}]:[];}):[];
 const associations=list(report.scope.source_association_groups).flatMap(group=>marketReportCopy(group?.shop_name,200)&&count(group.registered_identity_count)>=2&&group.review_required===true&&group.same_store_identity_verified===false?[{shopName:marketReportCopy(group.shop_name,200),identities:group.registered_identity_count}]:[]);
 const sensitivity=report.cross_validation?.association_sensitivity;
 const associationSensitivity=sensitivity&&count(sensitivity.original_card_count)!==null&&count(sensitivity.sensitivity_card_count)!==null&&count(sensitivity.excluded_secondary_identity_count)!==null?{originalCards:sensitivity.original_card_count,scenarioCards:sensitivity.sensitivity_card_count,excluded:sensitivity.excluded_secondary_identity_count,note:marketReportCopy(sensitivity.note,1400),priceStats:Object.fromEntries(Object.keys(MARKET_PRICE_LABELS).map(basis=>[basis,marketPriceStats(sensitivity.price_stats?.[basis])]))}:null;
 const growthSourceIds=new Set([...list(report.sources?.observation_ids),...list(report.daily_sources?.observation_ids)]),growthRunIds=new Set([...list(report.sources?.run_ids),...list(report.daily_sources?.run_ids)]);
 const growthTopGroups=marketGrowthTopGroups(report.growth_top_groups,shops).filter(group=>[...group.rankings.growth_rate,...group.rankings.delta,...group.zeroProducts].every(product=>growthSourceIds.has(product.observation_id)&&growthSourceIds.has(product.previous_observation_id)&&growthRunIds.has(product.run_id)&&growthRunIds.has(product.previous_run_id)));
 return {report,asOf:report.as_of,scopeLabel:marketReportCopy(report.scope_label||report.scope.label,200)||'已授权店铺',shops,shopRows,groups,growth,growthTopGroups,growthTopIncomplete:Array.isArray(report.growth_top_groups)&&report.growth_top_groups.length!==growthTopGroups.length,daily,coverage,insights,limitations,checks,nextActions,associations,associationSensitivity,independent:report.independent_validation||{},titleClusters:groupRows(report.title_clusters,shops),priceSummary:Object.fromEntries(Object.keys(MARKET_PRICE_LABELS).map(basis=>[basis,marketPriceStats(report.price_summary?.[basis])])),forecast:report.forecast||{},snapshot:report.snapshot||report.sources?.snapshot||{id:coverage.snapshot_id,generated_at:coverage.snapshot_generated_at}};
}
export function marketReportSourceRows(view,queries,snapshot,group,{historical=false}={}){
 if(!view||!view.snapshot?.id||view.snapshot.id!==snapshot?.id||view.snapshot.generated_at!==snapshot?.generatedAt)return {rows:[],runs:[],matched:false};
 const dataSources=historical?view.report.daily_sources:view.report.sources;
 const refs=group?.source_samples||(historical?dataSources?.references||[]:view.report.sources?.references||view.report.source_refs||[]);
 const requestedIds=new Set(list(dataSources?.observation_ids)),requestedRuns=new Set(list(dataSources?.run_ids)),wanted=new Map();
 for(const ref of list(refs)){const checked=marketReportReference(ref,view.shops);if(!checked)continue;wanted.set(checked.observation_id,checked);if(checked.previous_observation_id)wanted.set(checked.previous_observation_id,{shop_id:checked.shop_id,run_id:checked.previous_run_id,observation_id:checked.previous_observation_id});}
 const runs=new Map();for(const run of list(queries.runs?.rows)){if(!view.shops.has(run.shop_id))continue;runs.set(run.run_id,runs.has(run.run_id)?null:run);}
 const observationCounts=new Map();for(const row of list(queries.observations?.rows))observationCounts.set(row.observation_id,(observationCounts.get(row.observation_id)||0)+1);
 const rows=list(queries.observations?.rows).filter(row=>{const run=runs.get(row.run_id),ref=wanted.get(row.observation_id);return observationCounts.get(row.observation_id)===1&&run&&(!row.shop_id||row.shop_id===run.shop_id)&&(ref?run.shop_id===ref.shop_id&&row.run_id===ref.run_id:!group&&requestedIds.has(row.observation_id)&&requestedRuns.has(row.run_id));});
 const ids=new Set(rows.map(row=>row.run_id));return {rows,runs:[...runs.values()].filter(run=>run&&ids.has(run.run_id)),matched:true};
}
export async function readAgentMarketReport(fetcher,options={}){
 const {data}=await readCollectionJson(fetcher,'/__pdd_agent_market_report',options);
 if(!data||typeof data!=='object'||Array.isArray(data)||!['complete','running','needs_scope','empty','failed'].includes(data.status))throw new Error('跨店报告尚未返回有效状态，请稍后重新读取。');
 if(data.status==='complete'&&!marketReportView(data.report))throw new Error('报告的店铺范围或数据依据不完整，暂未作为有效报告展示。');
 return data;
}
export const marketReportMessage=(data,fallback='跨店报告暂未完成，请重新读取。')=>userMessage(data?.message,fallback);
