import {targetCoverage,deletedManagedShopIds} from './shop-intake-model.js';
import {SHOP_CATEGORIES} from './shop-category-model.js';

export const COLLECTION_FILTERS={all:'全部状态',running:'采集中',attention:'需处理',pending:'待采集',ready:'已有数据'};
const shopIdentity=row=>/^shop_[a-f0-9]{24}$/u.test(row?.shop_id||'')&&!row.identity_conflict&&row.status!=='needs_identity'&&
 (row.management_key===row.shop_id||['stable_url','observed_source'].includes(row.identity_status)||row.verification_status==='verified')?row.shop_id:null;
const rank=row=>(row.can_configure_tracking?8:0)+(row.target_id?.startsWith('target_')?4:0)+(row.onboarding?2:0)+(row.source_url?1:0);
const active=new Set(['queued','running','host_claiming','awaiting_host','awaiting_browser','validating']);
const stopped=new Set(['failed','partial','needs_login','needs_browser','needs_url','manual_review','interrupted','cancelled']);
const shopId=value=>typeof value==='string'&&/^shop_[a-f0-9]{24}$/u.test(value);
const targetId=value=>typeof value==='string'&&/^(?:target|observed_shop)_[a-f0-9]{24}$/u.test(value);
const uniqueIds=(values,valid)=>Array.isArray(values)&&values.length>0&&values.length<=4000&&values.every(valid)&&new Set(values).size===values.length;
const sameIds=(left,right)=>{if(!Array.isArray(left)||!Array.isArray(right)||left.length!==right.length)return false;const sorted=right.slice().sort();return left.slice().sort().every((value,index)=>value===sorted[index]);};

// Service grouping is a presentation association. Every declared member must
// still be an original active row with the same category and proof projection.
// Invalid or incomplete hints fall back to the existing exact-SID directory.
export function verificationGroups(rows,labels,verification){
 const accepted=new Map();if(!Array.isArray(verification?.groups)||verification.groups.length>2000)return accepted;
 const deleted=deletedManagedShopIds(rows);
 const byTarget=new Map(),duplicates=new Set();for(const row of rows){if(byTarget.has(row?.target_id))duplicates.add(row.target_id);else byTarget.set(row?.target_id,row);}
 const groupCounts=new Map(),targetCounts=new Map();for(const group of verification.groups){groupCounts.set(group?.id,(groupCounts.get(group?.id)||0)+1);for(const id of Array.isArray(group?.target_ids)?group.target_ids:[])targetCounts.set(id,(targetCounts.get(id)||0)+1);}
 for(const group of verification.groups){
  if(!group||typeof group.id!=='string'||!/^shop_group_[a-f0-9]{24}$/u.test(group.id)||groupCounts.get(group.id)!==1||!Object.hasOwn(labels,group.category_id)||!shopId(group.primary_shop_id)||!uniqueIds(group.shop_ids,shopId)||!uniqueIds(group.target_ids,targetId)||!group.shop_ids.includes(group.primary_shop_id)||typeof group.source_evidence_verified!=='boolean'||typeof group.same_store_identity_verified!=='boolean'||typeof group.review_required!=='boolean')continue;
  const associated=group.basis==='associated_share_source',typed=group.basis==='typed_identity';
  if(!associated&&!typed||typed&&(group.shop_ids.length!==1||!group.same_store_identity_verified||group.review_required)||associated&&(group.shop_ids.length<2||group.category_id==='unclassified'||!group.source_evidence_verified||group.same_store_identity_verified||!group.review_required))continue;
  const members=group.target_ids.map(id=>byTarget.get(id));
  if(group.target_ids.some(id=>duplicates.has(id)||targetCounts.get(id)!==1)||members.some(row=>!row||row.is_deleted||deleted.has(row.shop_id)||shopIdentity(row)!==row.shop_id||row.shop_category!==group.category_id)||!sameIds([...new Set(members.map(row=>row.shop_id))],group.shop_ids))continue;
  const declared=rows.filter(row=>row?.shop_verification?.group_id===group.id);
  if(!sameIds(declared.map(row=>row.target_id),group.target_ids))continue;
  const folded=group.target_ids.length>1;
  if(members.some(row=>{const value=row.shop_verification;return !value||value.group_id!==group.id||value.primary_shop_id!==group.primary_shop_id||value.group_category!==group.category_id||value.basis!==group.basis||value.source_evidence_verified!==group.source_evidence_verified||value.same_store_identity_verified!==group.same_store_identity_verified||value.review_required!==group.review_required||value.display_deduplicated!==folded||!uniqueIds(value.related_shop_ids,shopId)||!sameIds(value.related_shop_ids,group.shop_ids);}))continue;
  const value={id:group.id,basis:group.basis,category:group.category_id,primaryShopId:group.primary_shop_id,shopIds:group.shop_ids.slice(),targetIds:group.target_ids.slice(),reviewRequired:group.review_required,sourceEvidenceVerified:group.source_evidence_verified,sameStoreIdentityVerified:group.same_store_identity_verified};
  for(const id of group.target_ids)accepted.set(id,value);
 }
 return accepted;
}
export function collectionDirectory(queries={},managementTargets,categoryLabels,shopVerification){
 const rows=managementTargets??queries.competitor_targets?.rows??[],deleted=deletedManagedShopIds(rows),groups=new Map();
 const labels=categoryLabels||queries.shopCategories||SHOP_CATEGORIES;
 const verified=verificationGroups(rows,labels,shopVerification);
 for(const row of rows){
  if(row.is_deleted||deleted.has(shopIdentity(row))||typeof row.target_id!=='string')continue;
  const verification=verified.get(row.target_id),key=verification?`verification:${verification.id}`:shopIdentity(row)||`target:${row.target_id}`;
  if(!groups.has(key))groups.set(key,{key,members:[],...(verification?{verification}:{})});
  groups.get(key).members.push(row);
 }
 return [...groups.values()].map(group=>{
  const primary=group.verification?.primaryShopId,members=group.members.slice().sort((a,b)=>Number(b.shop_id===primary)-Number(a.shop_id===primary)||rank(b)-rank(a)||a.target_id.localeCompare(b.target_id)),target=members[0];
  const coverage=targetCoverage(shopIdentity(target)?target:{...target,shop_id:null,identity_conflict:true},{...queries,competitor_targets:{rows}});
  const categoryIds=[...new Set(members.map(row=>row.shop_category||'unclassified'))];
  const category=categoryIds.length===1?categoryIds[0]:'__conflict';
  const categoryLabel=category==='__conflict'?'分类待核对':labels[category]||'分类待核对';
  // A target with conflicting/unverified identity cannot borrow another shop's job.
  const primaryMembers=members.filter(row=>row.shop_id===target.shop_id),jobs=shopIdentity(target)?primaryMembers.flatMap(row=>[row.latest_collection,row.onboarding?.job]).filter(job=>job?.shop_id===target.shop_id):[];
  const job=jobs.sort((a,b)=>String(b.created_at||b.updated_at||'').localeCompare(String(a.created_at||a.updated_at||'')))[0];
  const running=active.has(job?.status)||primaryMembers.some(row=>['queued','running'].includes(row.onboarding?.status));
  const awaitingPage=job?.status==='complete'&&(job.dashboard_built!==true||typeof job.saved_run_id==='string'&&!coverage.runs.some(run=>run.run_id===job.saved_run_id));
  const attention=group.verification?.reviewRequired||coverage.state==='needs_identity'||coverage.hasData&&!coverage.latestComplete||['saved_unpublished','awaiting_snapshot'].includes(coverage.state)||stopped.has(job?.status)||awaitingPage;
  const status=running?'running':attention?'attention':coverage.canAnalyze?'ready':'pending';
  const statusLabel=running?'采集中':group.verification?.reviewRequired?'关联待核验':coverage.state==='needs_identity'?'待核验':stopped.has(job?.status)?'需处理':awaitingPage?'页面待更新':coverage.hasData&&!coverage.latestComplete?'部分数据':['saved_unpublished','awaiting_snapshot'].includes(coverage.state)?'页面待更新':COLLECTION_FILTERS[status];
  return {...group,members,target,coverage,category,categoryLabel,status,statusLabel,name:target.observed_shop_name||target.display_name||'待核验店铺'};
 });
}
export function filterCollectionDirectory(entries,{category='all',status='all',search=''}={}){
 const term=search.trim().toLocaleLowerCase();
 return entries.filter(item=>(category==='all'||item.category===category)&&(status==='all'||item.status===status)&&(!term||[item.name,item.categoryLabel,...item.members.flatMap(row=>[row.display_name,row.observed_shop_name,row.shop_id,row.target_id])].some(value=>typeof value==='string'&&value.toLocaleLowerCase().includes(term))));
}
export function collectionCategories(entries,labels=SHOP_CATEGORIES){
 const counts=new Map();for(const entry of entries)counts.set(entry.category,(counts.get(entry.category)||0)+1);
 const keys=[...new Set([...Object.keys(labels),...counts.keys()])];
 return keys.filter(key=>(counts.get(key)||0)>0).map(id=>({id,label:id==='__conflict'?'分类待核对':labels[id]||'分类待核对',count:counts.get(id)}));
}
export function collectionEvidence(entries,queries){
 const ids=new Set(entries.flatMap(entry=>entry.members.map(row=>row.target_id))),shops=new Set(entries.flatMap(entry=>entry.members.map(shopIdentity)).filter(Boolean));
 return {targets:(queries.competitor_targets?.rows||[]).filter(row=>ids.has(row.target_id)),runs:(queries.runs?.rows||[]).filter(row=>shops.has(row.shop_id))};
}
