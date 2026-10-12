import React,{useMemo,useState} from 'react';
import {DataComponent} from '../../data-app-public.jsx';
import {readableText} from './business-presentation.js';
import {productDisplayName} from './product-display-name.js';
import {beijing} from './pdd-model.js';
import './agent-insight-brief.css';

const prose=(value,max=400)=>typeof value==='string'&&value.length<=max?readableText(value,''):'';
const list=value=>Array.isArray(value)?value:[];
const count=value=>Number.isSafeInteger(value)&&value>=0?value:null;
const number=value=>Number.isFinite(value)?value:null;
const displayNumber=value=>value.toLocaleString('zh-CN',{maximumFractionDigits:1});
const date=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/u.test(value)?value.slice(5).replace('-','月')+'日':'';

// All summary denominators and comparisons share the same reviewed snapshot and shop.
// Keep the original rows for source inspection; derived claims never become source rows.
export function insightEvidence(insight,queries,snapshot,shopId){
 const version=insight?.snapshot;
 if(!insight||insight.shop_id!==shopId||!version?.id||version.id!==snapshot?.id||!version.generated_at||version.generated_at!==snapshot?.generatedAt)return null;
 const requested=list(insight.run_ids);
 if(!Array.isArray(insight.run_ids)||requested.some(id=>typeof id!=='string'||!id))return null;
 const runIds=new Set(requested),runs=list(queries?.runs?.rows).filter(run=>run.shop_id===shopId&&runIds.has(run.run_id));
 if(new Set(runs.map(run=>run.run_id)).size!==runIds.size)return null;
 const rows=list(queries?.observations?.rows).filter(row=>runIds.has(row.run_id));
 return {runs,rows,byId:new Map(rows.map(row=>[row.observation_id,row]))};
}

export function insightCandidates(insight,evidence,limit=3){
 if(!evidence)return [];
 const seen=new Set();
 return list(insight?.candidates).flatMap(item=>{
  const row=evidence.byId.get(item?.observation_id),previous=evidence.byId.get(item?.previous_observation_id);
  if(!row||!previous||row.run_id===previous.run_id||item.run_id&&item.run_id!==row.run_id||item.previous_run_id&&item.previous_run_id!==previous.run_id||seen.has(row.observation_id))return [];
  const reason=prose(item.reason,300);
  if(!reason)return [];
  seen.add(row.observation_id);return [{...item,row,previous,reason}];
 }).slice(0,limit);
}

// Decision copy annotates the existing candidates; it cannot introduce or reorder cards.
export function insightDecision(insight,evidence){
 const value=insight?.decision;
 if(!evidence||!value||!['tracking_candidates','verification_needed','data_needed','no_growth'].includes(value.evidence_state))return null;
 const headline=prose(value.headline,400),nextQuestion=prose(value.next_question,400);
 const comparison=list(insight.comparisons).find(item=>(item.key||item.comparison)===value.comparison_key);
 if(!headline||!comparison||!Array.isArray(value.items)||value.items.length>20||!Array.isArray(value.gaps)||value.gaps.length>8)return null;
 const candidates=insightCandidates(insight,evidence,20),positions=new Map(candidates.map((item,index)=>[item.observation_id,index]));
 const items=[];let previous=-1;
 for(const item of value.items){
  const index=positions.get(item?.observation_id),label=prose(item?.label,60),reason=prose(item?.reason,300);
  if(index===undefined||index<=previous||!['follow','verify'].includes(item.state)||!label||!reason)return null;
  const candidate=candidates[index];
  if(number(candidate.delta)===null||candidate.delta<=0)return null;
  if(candidate.comparison&&candidate.comparison!==value.comparison_key||candidate.from_date&&candidate.from_date!==comparison.from_date||candidate.to_date&&candidate.to_date!==comparison.to_date)return null;
  if(item.state==='follow'&&(comparison.state!=='available'||comparison.to_date!==insight.freshness?.today||candidate.basis!=='confirmed_goods_id'||candidate.identity_confirmed===false))return null;
  previous=index;items.push({...candidate,decisionState:item.state,label,decisionReason:reason});
 }
 if(['data_needed','no_growth'].includes(value.evidence_state)&&items.length)return null;
 if(value.evidence_state==='tracking_candidates'&&!items.some(item=>item.decisionState==='follow')||value.evidence_state==='verification_needed'&&(!items.length||items.some(item=>item.decisionState==='follow')))return null;
 const gaps=value.gaps.map(item=>prose(item,300));if(gaps.some(item=>!item))return null;
 return {headline,nextQuestion,comparison,evidenceState:value.evidence_state,items,gaps:[...new Set(gaps)]};
}

export function AgentDecisionFacts({item,comparison}){
 if(!item)return null;
 const from=date(comparison?.from_date),to=date(comparison?.to_date);
 return <div className="agent-decision-facts" data-decision-state={item.decisionState}>
  <div className="agent-decision-card-label"><span>{item.label}</span><small>{item.basis==='confirmed_goods_id'?'商品编号已核对':'同名同图 · 身份待核对'}</small></div>
  {(from||to)&&<small className="agent-decision-card-period">{from&&to?`${from} → ${to}`:to||from} · 展示数变化</small>}
  <div className="agent-decision-card-growth"><strong>+{displayNumber(item.delta)}<small>件</small></strong>{number(item.growth_rate)!==null&&<span>+{displayNumber(item.growth_rate*100)}%</span>}</div>
  <p className="agent-decision-card-reason">{item.decisionReason}</p>
 </div>;
}

export function AgentInsightBrief({insight,queries,snapshot,shopId,turnId,onOpenSource,decisionEnabled,suppressSummary=false}){
 const evidence=useMemo(()=>insightEvidence(insight,queries,snapshot,shopId),[insight,queries,snapshot,shopId]);
 if(!evidence)return null;
 const summary=prose(insight.summary,1600),candidates=insightCandidates(insight,evidence),decision=decisionEnabled===false?null:insightDecision(insight,evidence);
 const comparisons=list(insight.comparisons).filter(item=>prose(item?.label,80)).slice(0,3);
 const metrics=list(insight.metrics).flatMap(item=>{
  const label=prose(item?.label,40),value=number(item?.value)===null?prose(item?.value,80):displayNumber(item.value);
  return label&&value!==''?[{label,value}]:[];
 }).slice(0,4);
 const limitations=list(insight.limitations).map(value=>prose(value,300)).filter(Boolean);
 const freshness=insight.freshness||{},latestAt=freshness.latest_at||freshness.last_complete_at;
 const updated=typeof latestAt==='string'&&Number.isFinite(Date.parse(latestAt))?beijing(latestAt):'';
 const scopeFilters=[{field:'shop_id',label:'本次店铺',value:shopId},{field:'run_id',label:'本次概况与比较轮次',value:evidence.runs.map(run=>run.run_id).join('；')}];
 const Evidence=decision?'details':'div';
 return <DataComponent id={`pdd-agent-insight-${turnId}`} queryId="observations" queryIds={['observations','runs']} kind="table" title="店铺近况" variant="plain" onOpen={onOpenSource}
  sourceRows={evidence.rows} displayRows={evidence.rows} sourceRowsByQuery={{observations:evidence.rows,runs:evidence.runs}} scopeFilters={scopeFilters}
  description="店铺近况由本次同店正式快照中的原卡和完整轮次计算。保留比较两端及概况分母的全部原始行；推荐理由和变化值属于派生判断，不是新增原卡字段。">
  <div className={`agent-insight-brief${decision?' agent-decision-brief':''}`} data-reviewed-rows="true">
   {!suppressSummary&&(decision?.headline||summary)&&<p className="agent-insight-summary">{decision?.headline||summary}</p>}
   {updated&&<small className="agent-insight-updated">数据截至 {updated}{freshness.latest_partial===true?' · 最新采集尚不完整':!freshness.latest_at?' · 最近完整记录':''}</small>}
   {decision&&<div className="agent-decision-context"><span>{prose(decision.comparison.label,80)}{date(decision.comparison.from_date)&&date(decision.comparison.to_date)?` · ${date(decision.comparison.from_date)} → ${date(decision.comparison.to_date)}`:''}</span>{decision.gaps.length>0&&<ul aria-label="判断仍缺的依据">{decision.gaps.map(gap=><li key={gap}>{gap}</li>)}</ul>}</div>}
   <Evidence className="agent-insight-evidence">
   {decision&&<summary>查看比较依据</summary>}
   {metrics.length>0&&<dl className="agent-insight-metrics">{metrics.map((metric,index)=><div key={`${metric.label}:${index}`}><dt>{metric.label}</dt><dd>{metric.value}</dd></div>)}</dl>}
   {comparisons.length>0&&<div className="agent-insight-periods" aria-label="日期比较覆盖">{comparisons.map((comparison,index)=>{
    const from=date(comparison.from_date),to=date(comparison.to_date),compared=count(comparison.compared_count),growth=count(comparison.growth_count),note=prose(comparison.note,300);
    const comparable=['available','no_growth'].includes(comparison.state)&&compared>0;
    return <section key={comparison.comparison||comparison.key||index} className="agent-insight-period"><strong>{prose(comparison.label,80)}</strong>{(from||to)&&<span>{from&&to?`${from} → ${to}`:to||from}</span>}{comparable&&<b>{compared} 项可比{growth!==null?` · ${growth} 项增长`:''}</b>}{note&&<p>{note}</p>}</section>;
   })}</div>}
   {!decision&&candidates.length>0&&<div className="agent-insight-priorities"><h4>优先关注</h4><ol>{candidates.map(item=><li key={item.row.observation_id}>
    <div><strong title={item.row.title}>{productDisplayName(item.row.title)}</strong><p>{item.reason}</p>{item.basis==='provisional_title_image'&&<small>同名同图线索，商品身份仍需核对</small>}</div>
    {number(item.delta)!==null&&<span className="agent-insight-change"><span>{item.delta>0?'+':''}{displayNumber(item.delta)}<small>件</small></span>{number(item.growth_rate)!==null&&<small>{item.growth_rate>0?'+':''}{displayNumber(item.growth_rate*100)}%</small>}{number(item.rate24)!==null&&<small>折算 {displayNumber(item.rate24)} 件 / 24h</small>}</span>}
   </li>)}</ol></div>}
   {limitations.length>0&&<details className="agent-insight-limits"><summary>数据说明</summary>{limitations.map((line,index)=><p key={index}>{line}</p>)}</details>}
   </Evidence>
  </div>
 </DataComponent>;
}

export function agentShopChoices(value){
 const seen=new Set();
 return list(value).flatMap(item=>{
  const label=prose(item?.label,100),category=prose(item?.category,80)||'未分类',message=`查看「${label}」最近的数据情况`;
  if(!label||seen.has(message))return [];
  seen.add(message);return [{label,category,message}];
 }).slice(0,100);
}

export function AgentShopChoices({choices,onSend,busy=false}){
 const [search,setSearch]=useState(''),[category,setCategory]=useState('全部');
 const options=agentShopChoices(choices),categories=[...new Set(options.map(item=>item.category))];
 const active=categories.includes(category)?category:'全部',needle=search.trim().toLocaleLowerCase('zh-CN');
 const shown=options.filter(item=>(active==='全部'||item.category===active)&&(!needle||`${item.label} ${item.category}`.toLocaleLowerCase('zh-CN').includes(needle)));
 if(!options.length)return null;
 return <div className="agent-shop-choices">
  {options.length>6&&<div className="agent-shop-choice-filters"><input type="search" aria-label="搜索要了解的店铺" placeholder="搜索店铺" value={search} onChange={event=>setSearch(event.target.value)}/>{categories.length>1&&<select aria-label="按分类选择店铺" value={active} onChange={event=>setCategory(event.target.value)}><option value="全部">全部分类</option>{categories.map(value=><option key={value} value={value}>{value}</option>)}</select>}</div>}
  <div className="agent-shop-choice-list">{shown.map(item=><button key={item.message} type="button" disabled={busy||!onSend} onClick={()=>{if(!busy)onSend?.(item.message);}}><span>{item.label}</span><small>{item.category}</small></button>)}</div>
  {!shown.length&&<p className="agent-shop-choice-empty">没有找到这家店，换个名称或分类试试。</p>}
 </div>;
}
