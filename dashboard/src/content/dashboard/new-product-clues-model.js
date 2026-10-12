export const NEW_CLUE_PAGE_SIZE=5;
export const NEW_CLUE_PERIODS={today:'当日发现',all:'全部发现'};
const validDate=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(value);
export function newProductCluesView(queries,shopId,asOfDate,{period='today',search='',page=0}={}){
 const prepared=Boolean(queries.warehouse_new_product_clues),term=search.trim().toLowerCase();
 // Each cutoff projection contains the complete retained clue set for that day.
 const source=(queries.warehouse_new_product_clues?.rows||[]).filter(row=>row.shop_id===shopId&&row.date===asOfDate&&validDate(row.first_observed_date)&&row.first_observed_date<=asOfDate);
 const today=source.filter(row=>row.first_observed_date===asOfDate);
 const filtered=(period==='all'?source:today).filter(row=>!term||`${row.title||''} ${row.goods_id||''} ${row.observation_id}`.toLowerCase().includes(term)).sort((a,b)=>b.first_observed_date.localeCompare(a.first_observed_date)||(b.observed_at||'').localeCompare(a.observed_at||'')||String(a.clue_id).localeCompare(String(b.clue_id)));
 const maxPage=Math.max(1,Math.ceil(filtered.length/NEW_CLUE_PAGE_SIZE)),currentPage=Math.min(Math.max(0,Number.isInteger(page)?page:0),maxPage-1);
 const shown=filtered.slice(currentPage*NEW_CLUE_PAGE_SIZE,(currentPage+1)*NEW_CLUE_PAGE_SIZE);
 const ids=new Set(filtered.flatMap(row=>[row.observation_id,row.latest_observation_id,row.want_pin_observation_id,...(Array.isArray(row.latest_observation_ids)?row.latest_observation_ids:[])]).filter(id=>id!==null&&id!==undefined).map(String));
 // Observation rows retain their original schema: shop scope is owned by the run.
 const runShops=new Map();
 for(const run of queries.runs?.rows||[]){
  if(!run.run_id)continue;
  runShops.set(run.run_id,runShops.has(run.run_id)&&runShops.get(run.run_id)!==run.shop_id?null:run.shop_id);
 }
 const observations=(queries.observations?.rows||[]).filter(row=>runShops.get(row.run_id)===shopId&&ids.has(String(row.observation_id)));
 const usedRuns=new Set(observations.map(row=>row.run_id)),runs=(queries.runs?.rows||[]).filter(row=>row.shop_id===shopId&&runShops.get(row.run_id)===shopId&&usedRuns.has(row.run_id));
 return {prepared,date:asOfDate,source,rows:filtered,shown,maxPage,currentPage,todayCount:today.length,totalCount:source.length,observations,runs};
}
export function newClueLabel(row){
 return ({first_observed_after_complete:'首次发现',first_observed_candidate:'首见候选 · 待核实',identity_unresolved:'新旧待核实'})[row.clue_status]||'待核实';
}
export function newCluePresence(row){
 return row.presence_status==='current_canonical'?`最近记录 ${row.latest_seen_date||row.first_observed_date}`:row.presence_status==='not_observed_in_current_canonical'?'本轮未见，历史保留':row.presence_status==='not_observed_in_partial'?'部分采集未见，历史保留':'本轮对应关系待核实';
}
export function currentClueProduct(row,products,shopId){
 if(row.shop_id!==shopId||row.presence_status!=='current_canonical'||row.latest_observation_id===null||row.latest_observation_id===undefined||String(row.latest_observation_id).trim()==='')return null;
 const id=row.latest_observation_id;
 if(Array.isArray(row.latest_observation_ids)&&(row.latest_observation_ids.length!==1||String(row.latest_observation_ids[0])!==String(id)))return null;
 return products.find(product=>product.shop_id===shopId&&String(product.observation_id)===String(id))||null;
}
