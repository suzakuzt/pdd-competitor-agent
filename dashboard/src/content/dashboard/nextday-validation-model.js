import {verifiedCardImage} from './verified-image.js';

export const NEXTDAY_MODES={prospective:'提前冻结',historical_replay:'历史回放'};
export const NEXTDAY_CHANNELS={confirmed:'已确认商品',provisional:'同图展示线索',unknown:'等待建立对照'};
const QUERY_IDS=['trend_nextday_predictions','trend_nextday_validation','trend_nextday_summary'];
const STATES=new Set(['frozen','pending_freeze','insufficient_data','excluded','historical_replay']);
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const nonnegative=value=>finite(value)&&value>=0;
const isoDate=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(value)&&Number.isFinite(Date.parse(`${value}T00:00:00Z`));
const channelOf=row=>row.evidence_channel==null?'unknown':row.evidence_channel;
const scopedKey=row=>`${row.shop_id}:${row.mode}:${row.prediction_id}`;
const cardKey=(run,id)=>`${run}:${id}`;
const nextDate=value=>new Date(Date.parse(`${value}T00:00:00Z`)+86400000).toISOString().slice(0,10);
const endOfDate=value=>isoDate(value)?Date.parse(`${value}T23:59:59.999+08:00`):null;
const timestamp=value=>typeof value==='string'&&/(?:Z|[+-]\d{2}:\d{2})$/.test(value)?Date.parse(value):Number.NaN;

export function nextdayNumber(value){return nonnegative(value)?Number(value.toFixed(1)).toLocaleString('zh-CN',{maximumFractionDigits:1}):'—';}

export function nextdayValidationView(queries,shopId,asOfDate='',requestedMode='',requestedChannel=''){
 const rows=id=>queries[id]?.rows||[];
 const summaries=rows('trend_nextday_summary').filter(row=>row.shop_id===shopId);
 const date=asOfDate||summaries.map(row=>row.as_of_date).filter(isoDate).sort().at(-1)||rows('warehouse_focus_summary').filter(row=>row.shop_id===shopId).map(row=>row.date).filter(isoDate).sort().at(-1)||rows('trend_nextday_predictions').filter(row=>row.shop_id===shopId).map(row=>row.origin_date).filter(isoDate).sort().at(-1)||'';
 const cutoff=endOfDate(date),assets=new Map(rows('image_assets').map(row=>[row.sha256,row]));
 const sourceAvailable=row=>['baseline','origin'].every(prefix=>rows('runs').filter(run=>run.shop_id===shopId&&run.run_id===row[`${prefix}_run_id`]&&run.snapshot_sha256===row[`${prefix}_snapshot_sha256`]).every(run=>['imported_at','observed_to'].every(field=>!run[field]||Number.isFinite(timestamp(run[field]))&&timestamp(run[field])<=cutoff)));
 const predictions=rows('trend_nextday_predictions').filter(row=>row.shop_id===shopId&&row.mode in NEXTDAY_MODES&&STATES.has(row.prediction_state)&&channelOf(row) in NEXTDAY_CHANNELS&&typeof row.prediction_id==='string'&&row.prediction_id&&isoDate(row.origin_date)&&row.origin_date<=date&&isoDate(row.target_date)&&row.target_date===nextDate(row.origin_date)&&['frozen_at','input_cutoff','image_available_at'].every(field=>!row[field]||Number.isFinite(timestamp(row[field]))&&timestamp(row[field])<=cutoff)&&sourceAvailable(row)&&(!Array.isArray(row.evidence_dates)||row.evidence_dates.every(value=>isoDate(value)&&value<=row.origin_date)));
 const predictionCounts=new Map();for(const row of predictions)predictionCounts.set(scopedKey(row),(predictionCounts.get(scopedKey(row))||0)+1);
 const availableValidation=rows('trend_nextday_validation').filter(row=>{
  if(row.shop_id!==shopId||!(row.mode in NEXTDAY_MODES)||!isoDate(row.origin_date)||row.origin_date>date||!isoDate(row.target_date))return false;
  if(['waiting','unknown'].includes(row.evaluation_state))return (row.evaluation_state==='waiting'||row.target_date<=date)&&Number.isFinite(timestamp(row.comparison_as_of))&&timestamp(row.comparison_as_of)<=cutoff&&['actual_rate24','absolute_error_rate24','actual_run_id','actual_observation_id'].every(field=>row[field]==null);
  return row.evaluation_state==='evaluated'&&row.target_date<=date&&(!row.actual_date||isoDate(row.actual_date)&&row.actual_date<=date)&&Number.isFinite(timestamp(row.outcome_available_at))&&timestamp(row.outcome_available_at)<=cutoff&&['actual_observed_at','actual_imported_at','actual_image_available_at'].every(field=>!row[field]||Number.isFinite(timestamp(row[field]))&&timestamp(row[field])<=cutoff);
 });
 const validations=new Map();for(const row of availableValidation){const key=scopedKey(row);validations.set(key,[...(validations.get(key)||[]),row]);}
 const focus=rows('warehouse_focus_items').filter(row=>row.shop_id===shopId&&row.date===date);
 const candidates=predictions.filter(row=>predictionCounts.get(scopedKey(row))===1).map(prediction=>{
  const same=validations.get(scopedKey(prediction))||[];
  const matched=same.filter(row=>row.origin_run_id===prediction.origin_run_id&&row.origin_observation_id===prediction.origin_observation_id&&row.origin_snapshot_sha256===prediction.origin_snapshot_sha256&&row.baseline_run_id===prediction.baseline_run_id&&row.baseline_observation_id===prediction.baseline_observation_id&&row.baseline_snapshot_sha256===prediction.baseline_snapshot_sha256&&row.target_date===prediction.target_date&&(row.prediction_evidence_channel??prediction.evidence_channel)===prediction.evidence_channel&&(row.evidence_channel===prediction.evidence_channel||prediction.evidence_channel==='confirmed'&&row.evidence_channel==='provisional')&&row.predicted_rate24===prediction.predicted_rate24&&row.protocol_version===prediction.protocol_version&&row.algorithm_version===prediction.algorithm_version&&row.frozen_at===prediction.frozen_at);
  const validation=same.length===1&&matched.length===1?matched[0]:null;
  const actualDate=validation?.actual_date||validation?.target_date;
  const prospectiveValid=prediction.mode!=='prospective'||(prediction.prediction_state==='frozen'&&Number.isFinite(timestamp(prediction.frozen_at))&&Number.isFinite(timestamp(validation?.actual_observed_at))&&timestamp(validation.actual_observed_at)>timestamp(prediction.frozen_at));
  const actualSourceValid=typeof validation?.actual_run_id==='string'&&Number.isSafeInteger(validation?.actual_observation_id)&&typeof validation?.actual_snapshot_sha256==='string';
  const predictedRate24=['frozen','pending_freeze','historical_replay'].includes(prediction.prediction_state)&&nonnegative(prediction.predicted_rate24)?prediction.predicted_rate24:null;
  const actualValid=validation?.evaluation_state==='evaluated'&&isoDate(actualDate)&&actualDate<=date&&nonnegative(predictedRate24)&&nonnegative(validation.actual_rate24)&&nonnegative(validation.absolute_error_rate24)&&actualSourceValid&&prospectiveValid;
  let state='unknown',label=prediction.reason_label||'资料不足，暂不可评价';
  if(same.length>1)label='验证记录有冲突，暂不可评价';
  else if(same.length===1&&!validation)label='冻结来源与验证记录不一致';
  else if(actualValid){state='evaluated';label='已对照';}
  else if(validation?.evaluation_state==='evaluated')label='实际值或来源待核验';
  else if(validation){state=validation.evaluation_state==='waiting'?'waiting':'unknown';label=validation.reason_label||(state==='waiting'?'待验证':'无法配对或资料不足');}
  else if(['frozen','pending_freeze','historical_replay'].includes(prediction.prediction_state)){state='waiting';label=prediction.prediction_state==='pending_freeze'?'等待提前冻结':'待验证';}
  const matchingFocus=focus.filter(row=>row.run_id===prediction.origin_run_id&&row.observation_id===prediction.origin_observation_id&&row.asset_sha256===prediction.asset_sha256&&row.title===prediction.title&&row.yipin_value===prediction.yipin_value&&typeof row.track_id==='string'&&row.track_id);
  return {prediction,validation,predictedRate24,state,label,channel:channelOf(validation||prediction),image:verifiedCardImage(prediction,assets),product:matchingFocus.length===1?matchingFocus[0]:null};
 });
 const hasEvaluated=mode=>candidates.some(card=>card.prediction.mode===mode&&card.state==='evaluated');
 const hasPrediction=mode=>candidates.some(card=>card.prediction.mode===mode&&nonnegative(card.predictedRate24));
 const defaultMode=hasEvaluated('prospective')?'prospective':hasEvaluated('historical_replay')?'historical_replay':hasPrediction('prospective')?'prospective':hasPrediction('historical_replay')?'historical_replay':candidates.some(card=>card.prediction.mode==='prospective')?'prospective':candidates.some(card=>card.prediction.mode==='historical_replay')?'historical_replay':'prospective';
 const mode=requestedMode in NEXTDAY_MODES?requestedMode:defaultMode;
 const modeCards=candidates.filter(card=>card.prediction.mode===mode);
 const hasChannel=(channel,state)=>modeCards.some(card=>card.channel===channel&&(!state||card.state===state));
 const channel=requestedChannel in NEXTDAY_CHANNELS?requestedChannel:hasChannel('confirmed','evaluated')?'confirmed':hasChannel('provisional','evaluated')?'provisional':hasChannel('confirmed')?'confirmed':hasChannel('provisional')?'provisional':'unknown';
 const cards=modeCards.filter(card=>card.channel===channel).sort((a,b)=>String(b.prediction.origin_date).localeCompare(String(a.prediction.origin_date))||(b.prediction.predicted_rate24??-1)-(a.prediction.predicted_rate24??-1)||(a.prediction.origin_observation_id??0)-(b.prediction.origin_observation_id??0));
 const predictionRows=cards.map(card=>card.prediction),validationRows=availableValidation.filter(row=>cards.some(card=>scopedKey(card.prediction)===scopedKey(row)));
 const summaryRows=summaries.filter(row=>row.as_of_date===date&&row.mode===mode&&channelOf(row)===channel);
 const sourcePairs=new Set(),runHashes=new Map();
 for(const row of [...predictionRows,...validationRows])for(const prefix of ['baseline','origin',...(validationRows.includes(row)&&row.evaluation_state==='evaluated'?['actual']:[])]){
  if(typeof row[`${prefix}_run_id`]==='string'&&Number.isSafeInteger(row[`${prefix}_observation_id`]))sourcePairs.add(cardKey(row[`${prefix}_run_id`],row[`${prefix}_observation_id`]));
  if(typeof row[`${prefix}_run_id`]==='string'&&typeof row[`${prefix}_snapshot_sha256`]==='string'){
   const id=row[`${prefix}_run_id`];if(!runHashes.has(id))runHashes.set(id,new Set());runHashes.get(id).add(row[`${prefix}_snapshot_sha256`]);
  }
 }
 const sourceRowsByQuery={trend_nextday_predictions:predictionRows,trend_nextday_validation:validationRows,trend_nextday_summary:summaryRows,
  runs:rows('runs').filter(row=>row.shop_id===shopId&&runHashes.get(row.run_id)?.has(row.snapshot_sha256)),
  observations:rows('observations').filter(row=>row.shop_id===shopId&&sourcePairs.has(cardKey(row.run_id,row.observation_id))),
  image_assets:rows('image_assets').filter(asset=>cards.some(card=>card.prediction.asset_sha256===asset.sha256)),
  warehouse_focus_items:cards.map(card=>card.product).filter(Boolean)};
 const eligiblePredictionCount=cards.filter(card=>nonnegative(card.predictedRate24)).length;
 const evaluated=cards.filter(card=>card.state==='evaluated');
 return {available:QUERY_IDS.every(id=>queries[id]),date,mode,channel,cards,sourceRowsByQuery,queryIds:Object.keys(sourceRowsByQuery).filter(id=>queries[id]),
  eligiblePredictionCount,coverage:eligiblePredictionCount?evaluated.length/eligiblePredictionCount:null,
  meanAbsoluteErrorRate24:evaluated.length?evaluated.reduce((total,card)=>total+card.validation.absolute_error_rate24,0)/evaluated.length:null,
  prospectiveWaitingCount:candidates.filter(card=>card.prediction.mode==='prospective'&&card.state==='waiting'&&card.prediction.prediction_state==='frozen').length,
  evaluatedCount:evaluated.length,waitingCount:cards.filter(card=>card.state==='waiting').length,unknownCount:cards.filter(card=>card.state==='unknown').length,
  conflictCount:predictions.filter(row=>row.mode===mode&&channelOf(row)===channel&&predictionCounts.get(scopedKey(row))>1).length,
  batchKey:[date,mode,channel,...cards.map(card=>`${card.prediction.prediction_id}:${card.prediction.protocol_version||''}:${card.prediction.frozen_at||''}:${card.validation?.outcome_available_at||''}`)].join('|')};
}
