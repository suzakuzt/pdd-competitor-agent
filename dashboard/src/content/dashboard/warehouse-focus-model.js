import {catalogueDay,warehouseScope,warehouseCards} from './warehouse-model.js';

export const FOCUS_CATEGORIES={yipin_gt10:'销量 >10',yipin_1to10:'销量 1–10',yipin_zero:'销量 0',other_label:'其他销量口径',unknown:'销量未显示 / 模糊'};
export const COMPARISON_LABELS={previous:'较前次完整采集日',yesterday:'较昨日',day_before_yesterday:'较前天'};
export const MATCH_LABELS={confirmed_goods_id:'已确认同商品',provisional_title_image:'同标题同图线索'};
export function focusCategory(row){
 if(!row.sales_label&&row.category in FOCUS_CATEGORIES)return row.category;
 if(row.sales_label&&!['已拼','已抢'].includes(row.sales_label))return 'other_label';
 if(!['已拼','已抢'].includes(row.sales_label)||row.sales_unit!=='件'||row.sales_precision!=='exact_display'||!Number.isInteger(row.sales_value)||row.sales_value<0||typeof row.sales_raw!=='string'||!row.sales_raw.trim())return 'unknown';
 return row.sales_value>10?'yipin_gt10':row.sales_value>0?'yipin_1to10':'yipin_zero';
}
export function focusView(queries,shopId,asOf=''){
 const warehouse=warehouseScope(queries,shopId),day=catalogueDay(warehouse.days,asOf),date=day?.date||'';
 const summary=(queries.warehouse_focus_summary?.rows||[]).find(row=>row.shop_id===shopId&&row.run_id===day?.run_id);
 const queryId=summary&&queries.warehouse_focus_items?'warehouse_focus_items':'warehouse_records';
 const source=queryId==='warehouse_focus_items'?(queries.warehouse_focus_items.rows||[]).filter(row=>row.shop_id===shopId&&row.run_id===day?.run_id):warehouseCards(warehouse.records,date).filter(row=>!row.run_id||row.run_id===day?.run_id);
 const recorded=new Map(warehouse.records.map(row=>[row.observation_id,row]));
 const rawRows=source.map(row=>({...recorded.get(row.observation_id),...row,category:focusCategory(row),yipin_value:row.yipin_value??(['yipin_gt10','yipin_1to10','yipin_zero'].includes(focusCategory(row))?row.sales_value:null),track_id:row.track_id||recorded.get(row.observation_id)?.track_id}));
 const rows=previousFocusRows(rawRows,warehouse,day,queries);
 const counts=Object.fromEntries(Object.keys(FOCUS_CATEGORIES).map(category=>[category,rows.filter(row=>row.category===category).length]));
 return {warehouse,day,date,summary,queryId,source,rows,counts};
}
const validDay=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/u.test(value)&&Number.isFinite(Date.parse(`${value}T00:00:00Z`))&&new Date(`${value}T00:00:00Z`).toISOString().slice(0,10)===value;
const dayGap=(from,to)=>validDay(from)&&validDay(to)?Math.round((Date.parse(`${to}T00:00:00Z`)-Date.parse(`${from}T00:00:00Z`))/86400000):null;
const exactValue=row=>['yipin_gt10','yipin_1to10','yipin_zero'].includes(focusCategory(row))?row.sales_value:null;
const preciseTime=row=>['card_read','batch_read'].includes(row.observed_at_precision)&&typeof row.observed_at==='string'&&/(?:Z|[+-]\d{2}:\d{2})$/u.test(row.observed_at)?Date.parse(row.observed_at):NaN;
// Old snapshots and selected history days use only their own original cards.
// The most recent earlier complete date is selected once for the entire run;
// unmatched products never silently borrow a different baseline date.
function previousFocusRows(rows,warehouse,day,queries){
 if(!day)return rows;
 const earlier=warehouse.days.filter(item=>item.is_complete===true&&item.date<day.date),baseline=earlier[0];
 const runRows=queries.runs?.rows||[],uniqueRun=runId=>runRows.filter(run=>run.run_id===runId);
 const runSafe=item=>{const hits=uniqueRun(item?.run_id);return !hits.length||hits.length===1&&hits[0].shop_id===item.shop_id&&hits[0].status==='complete'&&hits[0].end_boundary_observed===true;};
 const timeEvidence=(row,item)=>{
  const run=uniqueRun(item.run_id)[0]||item,lower=Date.parse(run.observed_from),upper=Date.parse(run.observed_to),point=Date.parse(row.observed_at),precise=preciseTime(row);
  if(!Number.isFinite(lower)||!Number.isFinite(upper)||lower>upper||!Number.isFinite(point)||point<lower||point>upper)return null;
  return Number.isFinite(precise)?{lower:precise,upper:precise,precise:true}:{lower,upper,precise:false};
 };
 const baseRows=baseline?warehouse.records.filter(row=>row.run_id===baseline.run_id&&row.date===baseline.date&&row.shop_id===day.shop_id):[];
 const currentRows=warehouse.records.filter(row=>row.run_id===day.run_id&&row.date===day.date&&row.shop_id===day.shop_id);
 const originals=currentRows.length?currentRows:rows;
 const duplicate=items=>new Set(items.map(item=>item.observation_id)).size!==items.length;
 const counts=items=>{const index=new Map();for(const item of items)if(item.goods_id)index.set(item.goods_id,(index.get(item.goods_id)||0)+1);return index;};
 const indexes=new Map([[originals,counts(originals)],[baseRows,counts(baseRows)]]);
 const reliable=(row,items)=>Boolean(row.goods_id&&(row.identity_status==='unique_goods_id'||row.identity_basis==='verified_goods_id')&&indexes.get(items).get(row.goods_id)===1);
 const conflict=(row,items)=>String(row.identity_status||'').startsWith('conflict_')||Boolean(row.goods_id&&indexes.get(items).get(row.goods_id)>1);
 const clueKey=row=>row.title&&row.image_url?JSON.stringify([row.title,row.image_url]):null;
 const clues=items=>{const index=new Map();for(const row of items){const key=clueKey(row);if(key)index.set(key,[...(index.get(key)||[]),row]);}return index;};
 const currentClues=clues(originals),baseClues=clues(baseRows),baseGoods=new Map(baseRows.filter(row=>reliable(row,baseRows)).map(row=>[row.goods_id,row])),reservedGoods=new Map(originals.filter(row=>reliable(row,originals)).map(row=>[row.goods_id,row.observation_id]));
 const safe=runSafe(day)&&runSafe(baseline)&&!duplicate(baseRows)&&!duplicate(originals)&&(!baseline||earlier.filter(item=>item.date===baseline.date).length===1);
 return rows.map(row=>{
  if(Object.hasOwn(row,'previous_status'))return row;
  const fields={baseline_date:baseline?.date||'',baseline_run_id:baseline?.run_id||null,baseline_observation_id:null,baseline_value:null,match_basis:null,status:!day.is_complete?'target_incomplete':!baseline?'missing_baseline':'unmatched',delta:null,growth_rate:null,comparison_days:baseline?dayGap(baseline.date,day.date):null,interval_days:null,daily_delta:null,daily_growth_rate:null,rapid_growth:false,rapid_basis:'per_24h'};
  const decorate=()=>({...row,...Object.fromEntries(Object.entries(fields).map(([key,value])=>[`previous_${key}`,value]))});
  if(!day.is_complete||!baseline)return decorate();
  if(!safe){fields.status='identity_conflict';return decorate();}
  let old,basis;
  if(reliable(row,originals)){old=baseGoods.get(row.goods_id);if(old)basis='confirmed_goods_id';}
  if(!old&&!conflict(row,originals)){
   const key=clueKey(row),matches=baseClues.get(key)||[];
   if(matches.length===1&&(currentClues.get(key)||[]).length===1&&!conflict(matches[0],baseRows)&&!(row.goods_id&&matches[0].goods_id&&row.goods_id!==matches[0].goods_id)&&!(reservedGoods.has(matches[0].goods_id)&&reservedGoods.get(matches[0].goods_id)!==row.observation_id)){old=matches[0];basis='provisional_title_image';}
   else if(matches.length>1)fields.status='ambiguous_identity';
  }
  if(old){
   fields.baseline_observation_id=old.observation_id;fields.baseline_value=exactValue(old);fields.match_basis=basis;
   const oldTime=timeEvidence(old,baseline),newTime=timeEvidence(row,day),value=exactValue(row);
   if(!oldTime||!newTime||oldTime.upper>=newTime.lower){fields.status='time_unverified';return decorate();}
   if(value===null||fields.baseline_value===null||row.sales_unit!==old.sales_unit){fields.status='sales_not_comparable';return decorate();}
   const delta=value-fields.baseline_value;
   if(delta<0){fields.status='negative_anomaly';return decorate();}
   fields.status=fields.baseline_value===0?'zero_baseline':'comparable';fields.delta=delta;fields.growth_rate=fields.baseline_value>0?delta/fields.baseline_value:null;
  }else {if(conflict(row,originals))fields.status='identity_conflict';return decorate();}
  const days=(preciseTime(row)-preciseTime(old))/86400000;
  if(Number.isFinite(days)&&days>0){fields.interval_days=days;fields.daily_delta=fields.delta/days;fields.daily_growth_rate=fields.baseline_value>0?Math.expm1(Math.log1p(fields.growth_rate)/days):null;fields.rapid_growth=days>=.25&&fields.daily_delta>=10&&(fields.baseline_value===0||fields.daily_growth_rate>=.3-1e-12);}
  return decorate();
 });
}
export function comparisonValue(row,prefix){
 return {value:row[`${prefix}_value`]??row[`${prefix}_baseline_value`]??null,date:row[`${prefix}_baseline_date`]||'',delta:row[`${prefix}_delta`]??null,rate:row[`${prefix}_growth_rate`]??null,basis:row[`${prefix}_match_basis`]||null,status:row[`${prefix}_status`]||'not_prepared',rapid:row[`${prefix}_rapid_growth`]===true,days:row[`${prefix}_comparison_days`]??dayGap(row[`${prefix}_baseline_date`],row.date),dailyDelta:row[`${prefix}_daily_delta`]??null,dailyRate:row[`${prefix}_daily_growth_rate`]??null};
}
export function comparisonDisplayValue(row,prefix){
 const value=comparisonValue(row,prefix);
 return {...value,value:Number.isFinite(value.value)?value.value:null,
  delta:['comparable','zero_baseline'].includes(value.status)&&Number.isFinite(value.delta)?value.delta:null,
  rate:value.status==='comparable'&&Number.isFinite(value.rate)?value.rate:null};
}
export function focusSortLabel(sort,lane='yipin_gt10'){
 const label={delta:'增加',growth_rate:'涨幅'}[sort?.field];
 return label?`${label}${sort.direction==='asc'?'升序':'降序'}`:`${['rapid','rising'].includes(lane)?'增量':'销量'}降序`;
}
export function nextFocusSort(sort,field){
 return {field,direction:sort?.field===field&&sort.direction==='desc'?'asc':'desc'};
}
function comparisonSortValue(row,prefix,field){
 const value=comparisonValue(row,prefix);
 if(field==='growth_rate')return value.status==='comparable'&&Number.isFinite(value.rate)?value.rate:null;
 return ['comparable','zero_baseline'].includes(value.status)&&Number.isFinite(value.delta)?value.delta:null;
}
export function sortComparisonRows(rows,prefix,sort){
 if(!['delta','growth_rate'].includes(sort?.field))return [...rows];
 const direction=sort.direction==='asc'?1:-1;
 // Preserve each module's existing order for ties; unknowns stay last both ways.
 return [...rows].sort((a,b)=>{
  const av=comparisonSortValue(a,prefix,sort.field),bv=comparisonSortValue(b,prefix,sort.field);
  return av===null?(bv===null?0:1):bv===null?-1:direction*(av-bv);
 });
}
export function focusRows(rows,lane='yipin_gt10',search='',prefix='previous',sort=null){
 const term=search.trim().toLowerCase();
 const filtered=rows.filter(row=>(lane==='all'?true:lane==='rapid'||lane==='rising'?row.category==='yipin_gt10'&&(lane==='rapid'?comparisonValue(row,prefix).rapid:comparisonValue(row,prefix).delta>0):row.category===lane)&&(!term||`${row.title||''} ${row.goods_id||''} ${row.observation_id}`.toLowerCase().includes(term))).sort((a,b)=>['rapid','rising'].includes(lane)?(comparisonValue(b,prefix).delta??-1)-(comparisonValue(a,prefix).delta??-1)||(b.yipin_value??-1)-(a.yipin_value??-1):(b.yipin_value??-1)-(a.yipin_value??-1)||(a.view_order??0)-(b.view_order??0));
 return sortComparisonRows(filtered,prefix,sort);
}
export function focusComparisonCounts(rows,prefix){
 const available=rows.map(row=>comparisonValue(row,prefix));
 return {increased:available.filter(row=>Number.isFinite(row.delta)&&row.delta>0).length,confirmed:available.filter(row=>row.rapid&&row.basis==='confirmed_goods_id').length,provisional:available.filter(row=>row.rapid&&row.basis==='provisional_title_image').length,comparable:available.filter(row=>Number.isFinite(row.delta)).length,confirmedComparable:available.filter(row=>Number.isFinite(row.delta)&&row.basis==='confirmed_goods_id').length,provisionalComparable:available.filter(row=>Number.isFinite(row.delta)&&row.basis==='provisional_title_image').length};
}
export function comparisonDate(date,prefix,summary,rows=[]){
 if(prefix==='previous'){
  const declared=summary?.previous_baseline_date;
  if(validDay(declared)&&declared<date)return declared;
  const dates=[...new Set(rows.map(row=>row.previous_baseline_date).filter(value=>validDay(value)&&value<date))];
  return dates.length===1?dates[0]:'';
 }
 if(!/^\d{4}-\d{2}-\d{2}$/.test(date||''))return '';
 return new Date(Date.parse(`${date}T00:00:00Z`)-(prefix==='day_before_yesterday'?2:1)*86400000).toISOString().slice(0,10);
}
export function comparisonInterval(date,prefix,summary,rows=[]){
 const from=comparisonDate(date,prefix,summary,rows),days=dayGap(from,date);
 return from&&days>0?`${from} → ${date} · 间隔 ${days} 天`:'尚无更早完整采集日';
}
export function displayClueSeries(row){
 if(!row||!Number.isFinite(row.yipin_value)||!/^\d{4}-\d{2}-\d{2}$/.test(row.date||''))return {source:[],plot:[],observationIds:[]};
 const earlier=Object.keys(COMPARISON_LABELS).flatMap(prefix=>{
  const c=comparisonValue(row,prefix),observationId=row[`${prefix}_baseline_observation_id`];
  return c.basis==='provisional_title_image'&&['comparable','zero_baseline'].includes(c.status)&&Number.isFinite(c.value)&&validDay(c.date)&&c.date<row.date&&(prefix==='previous'||c.date===comparisonDate(row.date,prefix))&&observationId!=null?[{date:c.date,display_yipin:c.value,observation_id:observationId,run_id:row[`${prefix}_baseline_run_id`],basis:c.basis}]:[];
 });
 if(!earlier.length)return {source:[],plot:[],observationIds:[]};
 const unique=new Map();for(const point of earlier)if(!unique.has(point.observation_id))unique.set(point.observation_id,point);
 const source=[...unique.values(),{date:row.date,display_yipin:row.yipin_value,observation_id:row.observation_id,run_id:row.run_id,basis:'current_card'}].sort((a,b)=>a.date.localeCompare(b.date));
 const byDate=new Map(source.map(p=>[p.date,p])),start=Date.parse(`${source[0].date}T00:00:00Z`),end=Date.parse(`${row.date}T00:00:00Z`);
 const plot=Array.from({length:Math.round((end-start)/86400000)+1},(_,i)=>{const date=new Date(start+i*86400000).toISOString().slice(0,10);return byDate.get(date)||{date,display_yipin:null,missing_day:true};});
 return {source,plot,observationIds:source.map(p=>p.observation_id)};
}
export function comparisonStatus(status){
 return ({comparable:'可比较',zero_baseline:'从零起量',not_prepared:'该日未生成对比',missing_baseline:'无该日采集',partial_baseline:'基期未采完整',target_incomplete:'当前未采完整',unmatched:'无匹配记录',ambiguous_identity:'匹配有歧义',identity_conflict:'身份有冲突',identity_unverified:'暂无匹配记录',sales_not_comparable:'销量口径不可比',negative_anomaly:'负差值待复核',time_unverified:'时间待核验'})[status]||'暂无可比记录';
}
export function formatGrowth(rate,status){return Number.isFinite(rate)?`${rate>0?'+':''}${(rate*100).toFixed(1)}%`:status==='zero_baseline'?'从零起量':'—';}
