import {agentCriteriaSummary,readableText,userMessage} from './business-presentation.js';
import {verifiedCardImage} from './verified-image.js';
import React,{useEffect,useMemo,useRef,useState} from 'react';
import {DataComponent,SourceSidebar,useDataApp} from '../../data-app-public.jsx';
import {historyReviewedSource} from './history-source-model.js';
import {beijing,ID_LABELS,PRECISION_LABELS} from './pdd-model.js';
import './agent-search.css';
import {productDisplayName} from './product-display-name.js';
import {AgentCollectionShortcut} from './AgentCollectionShortcut.jsx';
import {AGENT_MODES} from './agent-workspace-model.js';
import {exactSingleCardSales} from './product-tables-model.js';
import {AgentProductDetail} from './AgentProductDetail.jsx';
import sendButtonImage from '../assets/agent-icons/send-glass-v1.png';
import {operationIntent,validOperationResult,dialogueReply} from './agent-operation-model.js';
import {AgentOperationResult} from './AgentOperationResult.jsx';
import {BatchCollectionControl} from './BatchCollectionControl.jsx';
import {AgentWelcome} from './AgentWelcome.jsx';
import {readAttention,rememberAttention,ATTENTION_OPTIONS,welcomeAdvice} from './agent-guidance-model.js';
import {conversationId,taskActions,taskAnalysis,taskBrief,latestGoodsHref} from './agent-task-model.js';
import {AgentTaskBrief} from './AgentTaskBrief.jsx';
import {AgentInsightBrief,AgentShopChoices,AgentDecisionFacts,insightEvidence,insightDecision} from './AgentInsightBrief.jsx';
import {AgentWorkspaceResult,workspaceResult} from './AgentWorkspaceResult.jsx';
import {AgentMarketReport} from './AgentMarketReport.jsx';
import {marketReportView} from './agent-market-report-model.js';

// The workspace planner has a 150-second budget. Leave room for bounded local
// reads and polling without resubmitting a still-running task.
const MAX_TURNS=12,MAX_HISTORY_TURNS=6,MAX_MESSAGE=2000,POLL_MS=1200,WAIT_MS=240000;
const SUGGESTIONS=[{label:'增长观察',query:'哪些款有趋势'},{label:'销量前5',query:'热销前5'},{label:'首次发现',query:'新增记录'},{label:'第2项商品来源',query:'第二个商品的参考来源'}];
const questionLabel=question=>SUGGESTIONS.find(item=>item.query===question)?.label||question;
const STATUS_LABELS={checking:'本店数据可查询',ready:'Agent 可查询',configuration_required:'Agent 待配置',login_required:'Agent 尚未登录',unavailable:'Agent 暂不可用'};
const text=value=>typeof value==='string'?value:'';
const validId=value=>Number.isSafeInteger(value)&&value>0;
const attentionStorage=()=>{try{return typeof window!=='undefined'?window.localStorage:null;}catch{return null;}};
const businessTool=(tool,shopId)=>{const command=({manage:{action:'manage',label:'店铺与分类'},add:{action:'add',label:'连接新店铺'},collection:{action:'tools',view:'portfolio',tool:'collection',label:'采集控制'},products:{action:'tools',view:'products',tool:'filter',label:'商品筛选'},archive:{action:'tools',view:'products',tool:'archive',label:'商品档案'},trends:{action:'tools',view:'history',tool:'changes',label:'趋势变化'},profit:{action:'tools',view:'profit',label:'试品测算'},research:{action:'tools',view:'research',tool:'calendar',label:'热点日历'}})[tool];return command?{...command,...(typeof shopId==='string'&&/^shop_[0-9a-f]{24}$/u.test(shopId)?{shopId}:{})}:null;};
const cleanFollowUp=value=>typeof value==='string'&&value.length<=400?readableText(value,''):'';

export function agentTraceBrief(turn){
 const supplied=taskBrief(turn?.task_brief);if(supplied)return supplied;
 const steps=new Map();
 for(const event of Array.isArray(turn?.agent_trace)?turn.agent_trace:[]){
  const label=typeof event?.label==='string'&&event.label.length<=80?readableText(event.label,''):'';
  if(label&&['running','completed','failed'].includes(event.status))steps.set(label,{label,status:event.status==='failed'?'blocked':event.status});
 }
 return steps.size?{goal:(cleanFollowUp(turn.question)||'整理店铺数据').slice(0,240),owner:'店铺助手',status:turn.status==='running'?'running':turn.status==='failed'||turn.agent_run?.status==='partial'||[...steps.values()].some(step=>step.status==='blocked')?'blocked':'completed',steps:[...steps.values()].slice(-6)}:null;
}

export function safeAgentReference(value){
 if(typeof value!=='string'||!value.trim()||/[\u0000-\u0020\u007f]/u.test(value))return null;
 try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password?url.href:null;}catch{return null;}
}

// Every displayed card is an unchanged reviewed row, scoped through its actual run.
export function agentSnapshotMatches(result,snapshot){
 return Boolean(result?.snapshot?.id&&result?.snapshot?.generated_at&&result.snapshot.id===snapshot?.id&&result.snapshot.generated_at===snapshot?.generatedAt);
}

export function agentEvidence(queries,shopId,result,snapshot){
 const requestedIds=Array.isArray(result?.observation_ids)?result.observation_ids:[];
 if(result?.scope?.shop_id!==shopId||!agentSnapshotMatches(result,snapshot))return {rows:[],runs:[],rejected_count:requestedIds.length};
 const scopeIds=Array.isArray(result?.scope?.run_ids)?result.scope.run_ids:[];
 const scoped=new Set(scopeIds.filter(value=>typeof value==='string'));
 const runs=(queries.runs?.rows||[]).filter(row=>row.shop_id===shopId&&scoped.has(row.run_id));
 const runIds=new Set(runs.map(row=>row.run_id));
 const byId=new Map((queries.observations?.rows||[]).filter(row=>runIds.has(row.run_id)).map(row=>[row.observation_id,row]));
 const selected=new Set(),rows=[];
 for(const id of requestedIds)if(validId(id)&&byId.has(id)&&!selected.has(id)){selected.add(id);rows.push(byId.get(id));}
 const actualRunIds=new Set(rows.map(row=>row.run_id));
 return {rows,runs:runs.filter(row=>actualRunIds.has(row.run_id)),rejected_count:requestedIds.filter(id=>!validId(id)||!byId.has(id)).length};
}

export function agentSourceEvidence(queries,shopId,result,snapshot){
 const requested=Array.isArray(result?.observation_ids)?result.observation_ids:[];
 const additional=Array.isArray(result?.evidence_observation_ids)?result.evidence_observation_ids:[];
 return agentEvidence(queries,shopId,{...result,observation_ids:[...requested,...additional]},snapshot);
}

export function agentTurnDecision(turn,queries,snapshot){
 if(!turn?.insight?.decision||!agentSnapshotMatches(turn,snapshot)||turn.scope?.shop_id!==turn.insight.shop_id||!Array.isArray(turn.scope?.run_ids)||!Array.isArray(turn.insight.run_ids)||turn.insight.run_ids.some(id=>!turn.scope.run_ids.includes(id)))return null;
 const decision=insightDecision(turn.insight,insightEvidence(turn.insight,queries,snapshot,turn.scope.shop_id));
 return decision&&decision.items.every(item=>(turn.observation_ids||[]).includes(item.observation_id))?decision:null;
}

export function agentHistory(turns,includeBusiness=false){
 const recent=turns.filter(turn=>(includeBusiness?!['running','failed'].includes(turn.status):turn.status==='completed')&&text(turn.question).trim()).slice(-MAX_HISTORY_TURNS);
 const history=[],encoder=new TextEncoder();
 for(const turn of recent.reverse()){
  const candidate=[{role:'user',text:turn.question},...history];
  // Keep whole recent questions in chronological order; reserve room for the new request.
  if(encoder.encode(JSON.stringify(candidate)).byteLength>20000)break;
  history.unshift(candidate[0]);
 }
 return history;
}

export function agentLocalImage(row,images){
 return verifiedCardImage(row,images);
}

export function agentQuestionPacket({message,shopId,shopName,turns,queries,snapshot}){
 const last=[...turns].reverse().find(turn=>turn.status==='completed');
 const evidence=agentEvidence(queries,shopId,last,snapshot);
 return ['请在当前对话中处理这条竞品查询；本页复制操作尚未调用 Agent。',
  `店铺：${shopName||shopId}（${shopId}）`,`问题：${message.trim()}`,
  `上一答复按顺序关联的原卡ID：${evidence.rows.map(row=>row.observation_id).join('、')||'无'}`,
  `对应轮次：${evidence.runs.map(run=>run.run_id).join('、')||'尚未限定，请区分完整参考与最新部分采集'}`,
  ...evidence.runs.map(run=>`轮次证据：${run.run_id}；${run.status}；${run.observed_from} 至 ${run.observed_to}；SHA ${run.snapshot_sha256}`),
  '项目：F:\\LinXiaoRun\\PDDCompetitorAgent。请从当前已审阅数据取原卡、已有图片与参考来源，不猜商品ID、增长、上架或利润；不同标签/单位分开，缺值保留未知。'].join('\n');
}

async function readAgentJson(url,options={}){
 const response=await fetch(url,{credentials:'same-origin',cache:'no-store',...options,
  headers:{Accept:'application/json',...(options.body?{'Content-Type':'application/json'}:{}),...options.headers}});
 let data;
 try{data=await response.json();}catch{throw new Error('本机 Agent 未返回有效结果；请稍后重新查询。');}
 if(!data||typeof data!=='object'||Array.isArray(data))throw new Error('Agent 返回格式不完整；没有取得查询结果。');
 if(!response.ok){const error=new Error(userMessage(data.message,'查询未成功，请稍后重新查询。'));error.agentStatus=data.status;throw error;}
 return {data,httpStatus:response.status};
}

// The latest conversation turn owns this canvas. Never borrow an earlier result
// or the currently selected shop's catalogue to fill a different conversation.
export function agentResultCanvas({turns,shopId,queries,snapshot,busy=false,active=true,conversation=false}){
 if(!active)return {status:'hidden'};
 const latest=(Array.isArray(turns)?turns:[]).filter(turn=>conversation||turn.shop_id===shopId).at(-1);
 if(busy||latest?.status==='running')return {status:'running',question:latest?.question||''};
 if(!latest)return {status:'idle'};
 if(latest.status==='failed')return {status:'failed',question:latest.question};
 const turn=latest.status==='completed'?latest:taskAnalysis(latest.operation_result);
 if(!turn)return {status:'hidden'};
 const value={turn:{...turn,localId:latest.localId},question:latest.question,shopId:turn.scope?.shop_id||''};
 if(!agentSnapshotMatches(turn,snapshot))return {...value,status:'stale'};
 if(typeof turn.scope?.shop_id!=='string'||!turn.scope.shop_id||!Array.isArray(turn.scope.run_ids)||!Array.isArray(turn.observation_ids))return {...value,status:'invalid'};
 const scopeRuns=new Set(turn.scope.run_ids),actualRuns=(queries.runs?.rows||[]).filter(run=>run.shop_id===turn.scope.shop_id&&scopeRuns.has(run.run_id));
 if(actualRuns.length!==scopeRuns.size)return {...value,status:'invalid'};
 const evidence=agentEvidence(queries,turn.scope.shop_id,turn,snapshot);
 if(turn.observation_ids.length&&!evidence.rows.length)return {...value,status:'invalid'};
 const namedShop=(queries.shops?.rows||[]).find(shop=>shop.shop_id===turn.scope.shop_id);
 return {...value,status:evidence.rows.length?'ready':'empty',shopName:namedShop?.shop_name||'本次查询店铺',count:evidence.rows.length};
}

export function AgentResultCanvas({value,queries,snapshot,images,onDrilldown,onOpenSource,canvasRef}){
 if(!value||['hidden','idle'].includes(value.status))return null;
 const hasResult=['ready','empty'].includes(value.status);
 const stateCopy={idle:'聊到哪些商品，这里就展示哪些。',running:'正在整理本次结果…',failed:'本次未取得结果，请在上方重试。',stale:'数据已更新，请重新查询以匹配当前商品。',invalid:'本次商品与页面记录不匹配，请重新查询。'};
 return <section ref={canvasRef} className="pdd-agent-search agent-chat-workspace agent-result-canvas" aria-label="本次商品结果" aria-busy={value.status==='running'} data-reviewed-rows="true">
  <header className="agent-result-canvas-heading"><div><h2>本次商品结果</h2>{hasResult&&<p>{value.shopName}{value.status==='ready'?` · ${value.count} 项`:''}</p>}</div></header>
  {value.question&&<p className="agent-result-question">{questionLabel(value.question)}</p>}
  {hasResult?<AgentAnswer key={value.turn.localId} turn={value.turn} queries={queries} snapshot={snapshot} shopId={value.shopId} shopName={value.shopName} images={images} onDrilldown={onDrilldown} onOpenSource={onOpenSource}/>:<p className="agent-result-placeholder" role="status">{stateCopy[value.status]}</p>}
 </section>;
}

function AgentAnswer({turn,queries,snapshot,shopId,shopName,images,onDrilldown,onOpenSource}){
 const [showAll,setShowAll]=useState(false),[layout,setLayout]=useState('cards'),[detailRequest,setDetailRequest]=useState(null);
 const sameSnapshot=agentSnapshotMatches(turn,snapshot);
 const evidence=useMemo(()=>agentEvidence(queries,shopId,turn,snapshot),[queries,shopId,turn,snapshot]);
 const hasInsight=Boolean(useMemo(()=>turn.insight&&sameSnapshot&&turn.scope?.shop_id===shopId&&Array.isArray(turn.insight.run_ids)&&Array.isArray(turn.scope.run_ids)&&turn.insight.run_ids.every(id=>turn.scope.run_ids.includes(id))&&insightEvidence(turn.insight,queries,snapshot,shopId),[turn,queries,snapshot,shopId,sameSnapshot]));
 const decision=useMemo(()=>hasInsight?agentTurnDecision(turn,queries,snapshot):null,[hasInsight,turn,queries,snapshot]);
 const decisionItems=new Map((decision?.items||[]).map(item=>[item.observation_id,item]));
 const formatNumber=value=>value.toLocaleString('zh-CN',{maximumFractionDigits:1});
 const rows=evidence.rows,initialCount=decision?3:8,shown=showAll?rows:rows.slice(0,initialCount),action=turn.tool_calls?.[0]?.tool;
 const activeDetail=detailRequest?.queries===queries&&rows.includes(detailRequest.row)?detailRequest.row:null;
 const compactAnswer=rows.length>0&&sameSnapshot&&['search','trends','new_arrivals'].includes(action);
 const workspaceReply=turn.execution_mode==='workspace_agent_v2',answerText=readableText(turn.answer,'请查看本次商品结果。');
 const trendRows=action==='trends'?(queries.trend_signals?.rows||[]).filter(signal=>signal.shop_id===shopId&&rows.some(row=>row.run_id===signal.run_id&&row.observation_id===signal.observation_id)):[];
 const growthMode=Boolean(decision)||action==='trends';
 const growthPeriod=decision?[decision.comparison.from_date,decision.comparison.to_date].filter(value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/u.test(value)).join(' → '):'各商品最近可比区间';
 const growthItems=new Map(decisionItems);
 if(!decision&&action==='trends')for(const row of rows){
  const matches=trendRows.filter(signal=>signal.observation_id===row.observation_id),signal=matches.length===1?matches[0]:null;
  if(!signal||!Number.isFinite(signal.latest_delta))continue;
  const dates=[...new Set((Array.isArray(signal.evidence_dates)?signal.evidence_dates:[]).filter(value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/u.test(value)))].sort().slice(-2);
  growthItems.set(row.observation_id,{delta:signal.latest_delta,basis:signal.identity_confirmed===true?'confirmed_goods_id':signal.basis,label:readableText(signal.label,'增长线索'),period:dates.length===2?dates.join(' → '):'比较日期待核对',decisionReason:'最新可比区间的展示数变化'});
 }
 const resultValue=row=>growthMode?(Number.isFinite(growthItems.get(row.observation_id)?.delta)?growthItems.get(row.observation_id).delta:null):exactSingleCardSales(row);
 const sourceEvidence=useMemo(()=>agentSourceEvidence(queries,shopId,{...turn,evidence_observation_ids:[...(Array.isArray(turn.evidence_observation_ids)?turn.evidence_observation_ids:[]),...(decision?.items||[]).map(item=>item.previous_observation_id),...trendRows.flatMap(signal=>Array.isArray(signal.evidence_observation_ids)?signal.evidence_observation_ids:[])]},snapshot),[queries,shopId,turn,snapshot,decision]);
 const evidenceQueries=['observations','runs',...(trendRows.length?['trend_signals']:[])],evidenceSources={observations:sourceEvidence.rows,runs:sourceEvidence.runs,...(trendRows.length?{trend_signals:trendRows}:{})};
 const latestCapture=[...evidence.runs].filter(run=>run.observed_to).sort((a,b)=>Date.parse(b.observed_to)-Date.parse(a.observed_to))[0]?.observed_to;
 const references=(Array.isArray(turn.references)?turn.references:[]).map(item=>({label:text(item?.label),url:safeAgentReference(item?.url)})).filter(item=>item.url);
 const filters=[{field:'run_id',label:`${shopName||'当前店铺'} · 本回答证据轮次`,value:sourceEvidence.runs.map(run=>run.run_id).join('；')},
  {field:'observation_id',label:'本回答与补充核对原卡',value:sourceEvidence.rows.map(row=>row.observation_id).join('、')}];
 return <div className={`pdd-agent-answer${decision?' agent-decision-answer':''}`} data-reviewed-rows="true">
  {!sameSnapshot&&<p className="pdd-agent-warning">这次答复的快照版本与本页不同或未提供版本依据。文字仅保留为该次答复，不绑定当前商品和图片；请刷新页面后重新查询。</p>}
  {hasInsight?<>{workspaceReply&&<div className="pdd-agent-answer-text">{answerText}</div>}<AgentInsightBrief insight={turn.insight} decisionEnabled={Boolean(decision)} suppressSummary={workspaceReply} queries={queries} snapshot={snapshot} shopId={shopId} turnId={turn.localId} onOpenSource={onOpenSource}/>{!workspaceReply&&readableText(turn.answer,'')!==readableText(turn.insight.summary,'')&&<details className="pdd-agent-tools"><summary>查看完整分析</summary><div className="pdd-agent-answer-text">{answerText}</div></details>}</>:compactAnswer?<>{workspaceReply&&<div className="pdd-agent-answer-text">{answerText}</div>}<p className="pdd-agent-result-summary">{turn.selection_applied===true?`本次返回 ${rows.length} 项商品 · 按本次沟通顺序`:action==='search'?`本次返回 ${rows.length} 项商品 · 按累计销量排序`:action==='trends'?`本次返回 ${rows.length} 项增长观察 · 按变化线索排序`:`本次返回 ${rows.length} 条首次发现记录`}</p>{!workspaceReply&&<details className="pdd-agent-tools"><summary>查看完整说明</summary><div className="pdd-agent-answer-text">{answerText}</div></details>}</>:<div className="pdd-agent-answer-text">{answerText}</div>}
  {!hasInsight&&latestCapture&&<small className="pdd-agent-result-time">数据截至 {beijing(latestCapture)}</small>}
  {evidence.rejected_count>0&&<p className="pdd-agent-warning">{evidence.rejected_count} 条商品引用无法匹配当前店铺和轮次的已审阅原卡，未作为商品结果展示。</p>}
  {rows.length>0&&<DataComponent onOpen={onOpenSource} id={`pdd-agent-evidence-${turn.localId}`} queryId="observations" queryIds={evidenceQueries} kind="table" title={decision?decision.items.length?'本次跟踪候选':'已有商品参考':hasInsight?'本次关注商品':action==='trends'?'增长观察商品':action==='new_arrivals'?'首次发现商品':'查询结果'} variant="plain"
   sourceRows={sourceEvidence.rows} displayRows={rows} sourceRowsByQuery={evidenceSources} scopeFilters={filters}
   description="商品按本次答复的顺序展示。来源保留同快照、同店和指定轮次的全部匹配原卡及补充核对证据，不把比较基线变成新推荐。Agent文字解释不是新增的已核实商品事实。">
   <div className="agent-view-switch" role="group" aria-label="Agent 结果展示">{[['cards','图片'],['table','对比表'],['chart','图表']].map(([value,label])=><button type="button" key={value} aria-pressed={layout===value} onClick={()=>setLayout(value)}>{label}</button>)}</div>
   {layout==='cards'?<div className="pdd-agent-cards" data-reviewed-rows="true">{shown.map((row,index)=>{const src=agentLocalImage(row,images),matchingSignals=trendRows.filter(item=>item.observation_id===row.observation_id),signal=matchingSignals.length===1?matchingSignals[0]:null;return <article className="pdd-agent-card" key={row.observation_id}>
    <button type="button" className="agent-answer-photo" aria-label={`查看 ${row.title||'商品'} 详情`} onClick={()=>setDetailRequest({queries,row})}>{src?<img className="pdd-agent-thumbnail" src={src} alt={row.title||'商品主图'} loading="lazy"/>:<div className="pdd-agent-noimage">主图待补</div>}<span className="agent-image-open" aria-hidden="true">↗</span></button>
    <div className="pdd-agent-card-body"><span className="pdd-agent-card-index">第 {index+1} 款</span><strong className="pdd-agent-card-title" title={row.title}>{productDisplayName(row.title)}</strong>
     <p>{row.sales_raw||'销量未显示'}<span> · {row.price_raw||'价格未显示'}</span></p>
     {Number.isFinite(signal?.latest_delta)&&<p>本次 +{signal.latest_delta} 件<span> · {signal.label||'增长线索'}</span></p>}
     {decisionItems.has(row.observation_id)&&<AgentDecisionFacts item={decisionItems.get(row.observation_id)} comparison={decision.comparison}/>}
    </div></article>;})}</div>:layout==='table'?<div className="agent-table-scroll" tabIndex={0} role="region" aria-label="Agent 商品对比表">
    {growthMode&&<p className="agent-board-caption">{growthPeriod} · 展示数变化</p>}
    <table className="agent-compare-table"><thead><tr><th>商品</th>{growthMode?<><th className="agent-result-number">区间增量</th><th className="agent-result-number">涨幅</th><th>跟踪判断</th></>:<><th>累计销量原文</th><th>展示价</th></>}<th>详情</th></tr></thead><tbody>{shown.map((row,index)=>{const item=growthItems.get(row.observation_id);return <tr key={row.observation_id}><th scope="row"><small>第 {index+1} 款</small>{productDisplayName(row.title)}</th>{growthMode?<><td className="agent-result-number">{Number.isFinite(item?.delta)?`${item.delta>=0?'+':''}${formatNumber(item.delta)} 件`:'无可比依据'}{item?.period&&<small>{item.period}</small>}</td><td className="agent-result-number">{Number.isFinite(item?.growth_rate)?`${item.growth_rate>=0?'+':''}${formatNumber(item.growth_rate*100)}%`:'未知'}</td><td>{item?<><strong>{item.label}</strong><small>{item.basis==='confirmed_goods_id'?'商品编号已核对':'同名同图 · 身份待核对'}</small><small>{item.decisionReason}</small></>:'尚无跟踪判断'}</td></>:<><td>{row.sales_raw||'未显示'}</td><td>{row.price_raw||'未显示'}</td></>}<td><button type="button" onClick={()=>setDetailRequest({queries,row})}>查看详情 ↗</button></td></tr>;})}</tbody></table></div>:<div className="agent-sales-chart" data-reviewed-rows="true">
    <p className="agent-board-caption">{growthMode?`${growthPeriod} · 区间展示数增量，按本次推荐顺序`:'单卡累计精确销量 · 不跨卡或跨轮相加'}</p>
    {shown.map((row,index)=>{const value=resultValue(row),item=growthItems.get(row.observation_id),maximum=Math.max(1,...shown.map(item=>resultValue(item)||0));return <div className="agent-bar-row" key={row.observation_id}><span title={row.title}>第 {index+1} 款 · {productDisplayName(row.title)}{growthMode&&<small>{item?.period?`${item.period} · `:''}{item?item.basis==='confirmed_goods_id'?'商品编号已核对':'同名同图 · 身份待核对':'无可比依据'}</small>}</span><div className="agent-bar-track">{value!==null&&<i style={{width:`${Math.max(0,value)/maximum*100}%`}}/>}</div><b>{value===null?'未知':`${growthMode&&value>=0?'+':''}${formatNumber(value)}`}</b></div>;})}</div>}
   {rows.length>initialCount&&<button type="button" className="pdd-agent-link" onClick={()=>setShowAll(value=>!value)}>{showAll?'收起商品':decision?`查看其余 ${rows.length-initialCount} 款`:'展开全部 '+rows.length+' 张原卡'}</button>}
  </DataComponent>}
  <AgentProductDetail id={`agent-answer-detail-${turn.localId}`} queries={queries} shopId={shopId} rows={activeDetail?[activeDetail]:[]} assets={images} onClose={()=>setDetailRequest(null)} onDrilldown={onDrilldown} onOpenSource={onOpenSource}/>
  {references.length>0&&<div className="pdd-agent-references"><span>相关参考链接</span>{references.map((item,index)=><a key={`${item.url}:${index}`} href={item.url} target="_blank" rel="noopener noreferrer">{item.label||new URL(item.url).hostname} ↗</a>)}</div>}
  {Array.isArray(turn.tool_calls)&&turn.tool_calls.length>0&&<details className="pdd-agent-tools"><summary>查看筛选条件</summary><p>{agentCriteriaSummary(turn.tool_calls).join("；")||"本次没有附加筛选条件。"}</p></details>}
 </div>;
}

export function AgentSearch({shopId,shopName,onDrilldown,captureNotice='',mode='compact',view='warehouse',active=true,onAction,promptRequest,selectedTarget,onDecisionFocus}){
 const workspace=mode==='workspace',agentMode=workspace?(AGENT_MODES[view]||AGENT_MODES.warehouse):null;
 const {queries,snapshot}=useDataApp();
 const [open,setOpen]=useState(workspace),[draft,setDraft]=useState(''),[turns,setTurns]=useState([]),[busy,setBusy]=useState(false);
 const [connection,setConnection]=useState({status:'checking',message:''}),[notice,setNotice]=useState(''),[sourceRequest,setSourceRequest]=useState(null);
 const [attention,setAttention]=useState(readAttention(attentionStorage()));
 const dialogue=useRef(null),operationRequest=useRef(null),conversation=useRef(null),submittedHandoff=useRef(null);
 const rememberConversation=data=>{const id=conversationId(data?.conversation_id);if(id)conversation.current=id;};
 const epoch=useRef(0),sequence=useRef(0),timer=useRef(null),requestController=useRef(null),statusController=useRef(null),inputRef=useRef(null),busyRef=useRef(false),liveShop=useRef(shopId),liveActive=useRef(active),canvasRef=useRef(null);
 liveShop.current=shopId;liveActive.current=active;
 const images=useMemo(()=>new Map((queries.image_assets?.rows||[]).map(asset=>[asset.sha256,asset])),[queries.image_assets]);
 const stopRequests=()=>{epoch.current+=1;busyRef.current=false;dialogue.current=null;operationRequest.current=null;conversation.current=null;clearTimeout(timer.current);requestController.current?.abort();statusController.current?.abort();};
 const checkConnection=async()=>{
  statusController.current?.abort();const controller=new AbortController();statusController.current=controller;const current=epoch.current;
  setConnection({status:'checking',message:''});const timeout=setTimeout(()=>controller.abort(),12000);
  try{const {data}=await readAgentJson('/__pdd_agent_status',{signal:controller.signal});
   if(current!==epoch.current||!workspace&&liveShop.current!==shopId||statusController.current!==controller)return;
   if(!['ready','configuration_required','login_required','unavailable'].includes(data.status))throw new Error('本机 Agent 未返回可识别的连接状态。');
   setConnection({status:data.status,message:userMessage(data.message,'模型连接暂不可用，常用本机查询仍可执行。'),provider:data.provider==='deepseek'?'deepseek':'codex',operationAvailable:data.operation_available===true});
  }catch(error){if(current===epoch.current&&(workspace||liveShop.current===shopId)&&statusController.current===controller)setConnection({status:'unavailable',message:error.name==='AbortError'?'检查连接超时，尚未连接 Agent。':error.message});}
  finally{clearTimeout(timeout);}
 };
 useEffect(()=>{
  stopRequests();setDraft('');setTurns([]);setBusy(false);setNotice('');setSourceRequest(null);checkConnection();
  return stopRequests;
 },[workspace?null:shopId]);
 useEffect(()=>{
  if(!promptRequest?.text||submittedHandoff.current===promptRequest.id)return;
  if(promptRequest.submit===true){
   if(!workspace||!active||busyRef.current)return;
   submittedHandoff.current=promptRequest.id;send(null,promptRequest.text);
  }else{setDraft(promptRequest.text);inputRef.current?.focus();}
 },[promptRequest?.id,active,busy]);
 const completeFailure=(localId,message,question)=>{if(question)setDraft(value=>value||question);setTurns(current=>current.map(turn=>turn.localId===localId?{...turn,status:'failed',message}:turn));busyRef.current=false;setBusy(false);};
 const advice=welcomeAdvice({shopId,shopName,selectedTarget,queries,focus:attention});
 const receiveOperation=(localId,data,expectedEpoch=epoch.current)=>{
  if(!workspace&&liveShop.current!==shopId||expectedEpoch!==epoch.current)return;
  if(data?.assistant===true&&typeof data.answer==='string'){setTurns(previous=>previous.map(turn=>turn.localId===localId?{...turn,...data,status:'assistant'}:turn));if(localId===sequence.current){rememberConversation(data);dialogue.current=null;}return;}
  if(!workspace&&liveShop.current!==shopId||!validOperationResult(data))return;
  setTurns(previous=>previous.map(turn=>turn.localId===localId?{...turn,status:'operation',operation_result:data}:turn));
  if(localId===sequence.current){rememberConversation(data);dialogue.current=['awaiting_choice','awaiting_confirmation'].includes(data.status)?data:null;if(data.request_id)operationRequest.current=data.request_id;}
 };
 const send=async (event,provided,marketCandidate)=>{
  event?.preventDefault();const requestedMessage=(provided??draft).trim(),message=SUGGESTIONS.find(item=>item.label===requestedMessage)?.query||requestedMessage;if(!message||busyRef.current||!liveActive.current)return;
  const businessConfirm=dialogue.current?.status==='awaiting_confirmation'&&!dialogue.current.dialogue_token&&/^(确认|好的|好|可以|执行|开始吧)[。！!]*$/u.test(message);
  if(businessConfirm&&dialogue.current.workspace_result){const preview=workspaceResult(dialogue.current.workspace_result);if(!preview||preview.kind!=='changes'||!preview.rows.length){setNotice('修改清单未完整显示，请先让 Agent 重新整理。');return;}}
  const continuation=dialogueReply(message,dialogue.current)||businessConfirm?dialogue.current:null;
  const operation=operationIntent(message)||Boolean(continuation);
  const directOperation=operation&&/^(?:(?:请|帮我|麻烦|我想|我要|我需要)\s*)?(?:采集|更新|补采|批量补采|查询|查看|停止|取消|Agent能做什么|Agent可以做什么|好的|好$|确认|可以|执行)/iu.test(message)&&!/(?:每日|每天|定时|自动采集|批量采集)/u.test(message)&&!operationRequest.current;
  if(!workspace&&!shopId&&!operation){setNotice('请先选择查询店铺。');return;}
  const current=epoch.current,localId=++sequence.current,controller=new AbortController();requestController.current=controller;busyRef.current=true;
  const isCurrent=()=>current===epoch.current&&(workspace||liveShop.current===shopId);
  const last=[...turns].reverse().map(turn=>turn.status==='completed'?turn:taskAnalysis(turn.operation_result)).find(Boolean);
  const lastIds=agentEvidence(queries,last?.scope?.shop_id||shopId,last,snapshot).rows.map(row=>row.observation_id);
  const boardReference=workspace&&promptRequest?.shopId===shopId&&promptRequest.text===message&&validId(promptRequest.observationId);
  const payload=businessConfirm?{operation_confirmation:continuation.confirmation_token}:continuation?{message,operation_context:continuation.dialogue_token}:workspace?{workspace:true,message:boardReference?'第1个商品的参考来源':message,...(!directOperation&&shopId?{shop_id:shopId}:{}),history:agentHistory(turns,true),last_observation_ids:directOperation?[]:boardReference?[promptRequest.observationId]:lastIds,...(operationRequest.current?{operation_request:operationRequest.current}:{})}:operation?{message}:{shop_id:shopId,message,history:agentHistory(turns),last_observation_ids:lastIds};
  if(workspace&&conversation.current){payload.conversation_id=conversation.current;delete payload.shop_id;}
  if(workspace&&!continuation&&marketCandidate&&/^shop_[a-f0-9]{24}$/u.test(marketCandidate.shop_id||'')&&validId(marketCandidate.observation_id)&&typeof marketCandidate.run_id==='string'&&/^[A-Za-z0-9_:-]{1,160}$/u.test(marketCandidate.run_id)){payload.market_candidate={shop_id:marketCandidate.shop_id,observation_id:marketCandidate.observation_id,run_id:marketCandidate.run_id};delete payload.shop_id;}
  if(workspace&&!payload.market_candidate&&promptRequest?.sourceLabel==='每日跟品'&&promptRequest.text===message&&validId(promptRequest.observationId)){
   payload.message=message;
   payload.daily_candidate={shop_id:promptRequest.shopId,observation_id:promptRequest.observationId};
  }
  if(workspace&&!payload.market_candidate&&promptRequest?.sourceLabel==='每日跟品'&&promptRequest.text===message&&promptRequest.trialRef){
   payload.message=message;
   delete payload.daily_candidate;
   payload.daily_trial=promptRequest.trialRef;
  }
  dialogue.current=null;
  setDraft('');setBusy(true);setNotice('');setSourceRequest(null);setTurns(previous=>[...previous,{localId,shop_id:shopId,question:message,status:'running'}].slice(-MAX_TURNS));
  const started=Date.now();
  const receiveProgress=data=>{
   if(!isCurrent())return;
   setTurns(previous=>previous.map(turn=>turn.localId===localId&&turn.status==='running'?{...turn,message:readableText(data.message,'正在核对店铺资料…'),...(Array.isArray(data.agent_trace)?{agent_trace:data.agent_trace.slice(-8)}:{}),...(data.task_brief?{task_brief:data.task_brief}:{})}:turn));
  };
  const poll=async requestId=>{
   if(!isCurrent())return;
   if(Date.now()-started>WAIT_MS){completeFailure(localId,'等待结果超时，问题已保留。',message);return;}
   const timeout=setTimeout(()=>controller.abort(),20000);
   try{const {data}=await readAgentJson(`/__pdd_agent_result?id=${encodeURIComponent(requestId)}`,{signal:controller.signal});
    if(!isCurrent())return;rememberConversation(data);
    if(data.operation===true){if(!validOperationResult(data))throw new Error('操作结果尚未确认。');receiveOperation(localId,data);busyRef.current=false;setBusy(false);return;}
    if(data.assistant===true&&data.status==='completed'&&typeof data.answer==='string'){receiveOperation(localId,data);busyRef.current=false;setBusy(false);return;}
    if(data.status==='running'){receiveProgress(data);timer.current=setTimeout(()=>poll(requestId),POLL_MS);return;}
    if(data.status==='failed'){completeFailure(localId,text(data.message)||'Agent 查询失败，没有得到有效结果。',message);return;}
    if(data.status!=='completed'||!text(data.answer).trim()||!Array.isArray(data.observation_ids)||!Array.isArray(data.scope?.run_ids)||(!workspace&&data.scope.shop_id!==shopId)||typeof data.scope?.shop_id!=='string')throw new Error('Agent 返回结果不完整或店铺不符；没有标记查询成功。');
    setTurns(previous=>previous.map(turn=>turn.localId===localId?{...turn,...data,localId,shop_id:shopId,question:message,status:'completed'}:turn));busyRef.current=false;setBusy(false);setDraft(value=>value===message?'':value);
   }catch(error){if(isCurrent())completeFailure(localId,error.name==='AbortError'?'读取结果超时，问题已保留。':error.message,message);}
   finally{clearTimeout(timeout);}
  };
  const timeout=setTimeout(()=>controller.abort(),20000);
  try{const {data,httpStatus}=await readAgentJson('/__pdd_agent_query',{method:'POST',body:JSON.stringify(payload),signal:controller.signal});
   if(!isCurrent())return;rememberConversation(data);
   if(data.assistant===true&&data.status==='completed'&&typeof data.answer==='string'){receiveOperation(localId,data);busyRef.current=false;setBusy(false);return;}
   if(data.operation===true){
    if(!validOperationResult(data))throw new Error('操作结果尚未确认，请查询指定店铺进度。');
    receiveOperation(localId,data);busyRef.current=false;setBusy(false);return;
   }
   if(httpStatus!==202||typeof data.request_id!=='string'||!data.request_id||data.request_id.length>200)throw new Error(userMessage(data.message,operation?'采集操作尚未确认，请刷新页面后查询指定店铺进度。':'Agent 未确认接收查询，问题仍保留在输入框。'));
   receiveProgress(data);clearTimeout(timeout);await poll(data.request_id);
  }catch(error){if(isCurrent()){if(['configuration_required','login_required','unavailable'].includes(error.agentStatus))setConnection(previous=>({...previous,status:error.agentStatus,message:error.message}));completeFailure(localId,error.name==='AbortError'?'提交超时，问题已保留。':error.message,message);}}
  finally{clearTimeout(timeout);}
 };
 const chooseAttention=focus=>{
  const option=ATTENTION_OPTIONS.find(item=>item.id===focus);if(!option||busyRef.current)return;
  const saved=rememberAttention(attentionStorage(),focus);setAttention(focus);
  if(shopId)send(null,option.query);else setNotice(saved?`已记住：优先关注${option.label}。选好店铺后就能查看商品。`:`本次优先关注${option.label}。选好店铺后就能查看商品。`);
 };
 const clearConversation=()=>{const wasBusy=busy;stopRequests();setTurns([]);setDraft('');setBusy(false);setSourceRequest(null);setNotice(wasBusy?'已清空本页对话并停止等待；已提交的后台任务不会因此撤销。':'已清空本页对话。');if(connection.status==='checking')checkConnection();};
 const activeSource=sourceRequest?.shopId===shopId&&sourceRequest.queries===queries&&sourceRequest.snapshotId===snapshot?.id&&sourceRequest.generatedAt===snapshot?.generatedAt?sourceRequest.component:null;
 const scopedTurns=turns.filter(turn=>workspace||turn.shop_id===shopId),latest=scopedTurns.at(-1),older=scopedTurns.slice(0,-1);
 const latestReport=latest?.market_report||latest?.workspace_result?.market_report||latest?.operation_result?.market_report||latest?.operation_result?.workspace_result?.market_report;
 const latestHasMarket=Boolean(latestReport&&marketReportView(latestReport));
 const canvas=agentResultCanvas({turns,shopId,queries,snapshot,busy,active,conversation:workspace});
 const openSource=(type,component)=>{if(type==='source')setSourceRequest({shopId,queries,snapshotId:snapshot?.id,generatedAt:snapshot?.generatedAt,component});};
 const focusCanvas=()=>canvasRef.current?.scrollIntoView?.({behavior:'smooth',block:'start'});
 const decisions=useMemo(()=>new Map(scopedTurns.map(turn=>[turn.localId,agentTurnDecision(taskAnalysis(turn.operation_result)||turn,queries,snapshot)])),[turns,shopId,queries,snapshot]);
 const decisionFocused=Boolean(decisions.get(latest?.localId));
 useEffect(()=>{onDecisionFocus?.(decisionFocused);},[decisionFocused,onDecisionFocus]);
 const renderAssistant=turn=>{
  const current=turn.localId===latest?.localId,renderedEpoch=epoch.current,scopedTool=['products','archive','trends','profit','collection'].includes(turn.tool),command=scopedTool&&!/^shop_[0-9a-f]{24}$/u.test(turn.navigation_shop_id||'')?null:businessTool(turn.tool,turn.navigation_shop_id);
  const report=turn.market_report||turn.workspace_result?.market_report,reportView=report?marketReportView(report):null;
  return <div className="pdd-agent-answer"><p className="pdd-agent-answer-text">{readableText(turn.answer,'请补充你想处理的事项。')}</p>{reportView?<>
   {turn.workspace_result&&workspaceResult(turn.workspace_result)?.kind!=='market'&&<AgentWorkspaceResult value={turn.workspace_result} suppressMarket/>}
   {current?<p className="agent-result-receipt">本次跨店报告已整理在对话下方，范围是「{reportView.scopeLabel}」的 {reportView.shops.size} 个店铺身份。</p>:<details className="pdd-agent-history"><summary>查看该轮跨店报告摘要</summary><p>{reportView.scopeLabel} · {beijing(reportView.asOf)} · {reportView.shops.size} 个店铺身份</p>{reportView.insights.map((line,index)=><p key={index}>{line.title}：{line.detail}</p>)}</details>}
  </>:turn.workspace_result?<AgentWorkspaceResult value={turn.workspace_result}/>:<><AgentShopChoices choices={turn.shop_choices} busy={busy||!current} onSend={message=>{if(turn.localId===sequence.current&&renderedEpoch===epoch.current&&!busyRef.current)send(null,message);}}/>{turn.tool==='batch'?<BatchCollectionControl publishedRuns={queries.runs?.rows||[]}/>:command&&<button type="button" disabled={busy||!current} onClick={()=>onAction?.(command)}>打开{command.label}</button>}</>}</div>;
 };
 const renderTurn=turn=>{
  const result=turn.operation_result||turn,analysis=taskAnalysis(result),suggestions=taskActions(result.next_actions),renderedEpoch=epoch.current,decision=decisions.get(turn.localId);
  const productAnswer=analysis||turn,workspaceReply=result.execution_mode==='workspace_agent_v2'||analysis?.execution_mode==='workspace_agent_v2';
  const followUps=decision?suggestions.slice(0,2):suggestions;
  const turnActionable=turn.localId===latest?.localId&&['assistant','operation','completed'].includes(turn.status)&&(turn.status!=='completed'||agentSnapshotMatches(turn,snapshot));
  const nextQuestion=cleanFollowUp(workspaceReply&&typeof result.next_question==='string'?result.next_question:workspaceReply&&typeof analysis?.next_question==='string'?analysis.next_question:decision?.nextQuestion||result.next_question||analysis?.next_question||result.task_brief?.next_question||result.insight?.next_question);
  const continuationNotice=cleanFollowUp(result.continuation_notice||analysis?.continuation_notice);
  const alreadyAsked=(workspaceReply||!decision)&&nextQuestion&&readableText(productAnswer.answer||result.answer,'').includes(nextQuestion);
  const productTurn=turn.status==='completed'||Boolean(analysis),currentProduct=workspace&&productTurn&&turn.localId===latest?.localId;
  const answerView=answer=><AgentAnswer key={turn.localId} turn={{...answer,localId:turn.localId}} queries={queries} snapshot={snapshot} shopId={answer.scope?.shop_id||shopId} shopName={(queries.shops?.rows||[]).find(row=>row.shop_id===answer.scope?.shop_id)?.shop_name||shopName} images={images} onDrilldown={onDrilldown} onOpenSource={openSource}/>;
  const receipt=currentProduct?<div className="agent-result-receipt">{workspaceReply&&['ready','empty'].includes(canvas.status)&&<p className="pdd-agent-answer-text">{readableText(productAnswer.answer,'请查看本次商品结果。')}</p>}<p>{canvas.status==='stale'?'这次答复使用的记录已更新，请重新查询。':canvas.status==='invalid'?'本次商品记录暂时无法匹配，请重新查询。':canvas.status==='empty'?'本次没有可展示的商品，数据情况见下方。':`已整理${canvas.count?` ${canvas.count} 项商品`:''}，请查看下方本次结果。`}</p><button type="button" className="pdd-agent-link" onClick={focusCanvas}>查看本次结果 ↓</button></div>:null;
  return <div className="pdd-agent-turn" key={turn.localId} data-reviewed-rows="true">
   <p className="pdd-agent-question">{workspace?'你':'查询'}：{questionLabel(turn.question)}</p>
   {workspace&&(result.workspace_result?(agentTraceBrief(result)&&<details className="pdd-agent-tools agent-work-result-process"><summary>查看处理过程</summary><AgentTaskBrief value={agentTraceBrief(result)}/></details>):<AgentTaskBrief value={agentTraceBrief(result)} compact={Boolean(decision)}/>)}
   {turn.status==='operation'?<AgentOperationResult result={turn.operation_result} conversationId={conversation.current} publishedRuns={queries.runs?.rows||[]} actionable={turn.localId===latest?.localId&&!busy&&active} showMarket={false} onAsk={(message,_observationId,_shopId,_trialRef,candidate)=>{if(turn.localId===sequence.current&&renderedEpoch===epoch.current&&!busyRef.current)send(null,message,candidate);}} onResult={data=>receiveOperation(turn.localId,data,renderedEpoch)}/>:turn.status==='assistant'?renderAssistant(turn):turn.status==='guidance'?<AgentWelcome advice={advice} choosing={turn.choosing} focus={attention} busy={busy||turn.localId!==latest?.localId} onSend={message=>send(null,message)} onRemember={chooseAttention}/>:turn.status==='completed'?(turn.market_report&&marketReportView(turn.market_report)?renderAssistant(turn):currentProduct?receipt:workspace?<details className="pdd-agent-history"><summary>查看这次商品结果</summary>{answerView(turn)}</details>:answerView(turn)):<p className={turn.status==='failed'?'pdd-agent-warning':'pdd-agent-wait'} role="status">{turn.status==='failed'||turn.status==='action'?userMessage(turn.message,'这次回复尚无完整结果，问题已保留；可重试或查询原任务进度。'):readableText(turn.message,'正在理解目标，安排下一步…')}</p>}
   {analysis&&<div className="agent-follow-up-result">{currentProduct?receipt:workspace?<details className="pdd-agent-history"><summary>查看这次商品结果</summary>{answerView(analysis)}</details>:answerView(analysis)}{!agentSnapshotMatches(analysis,snapshot)&&latestGoodsHref(analysis.scope.shop_id)&&<a href={latestGoodsHref(analysis.scope.shop_id)} target="_blank" rel="noopener noreferrer">在新页查看最新商品 · 保留当前对话 ↗</a>}</div>}
   {continuationNotice&&<p className="pdd-agent-warning">{continuationNotice}</p>}
   {workspace&&turnActionable&&(nextQuestion||followUps.length>0)&&<div className="agent-next-question">{nextQuestion&&!alreadyAsked&&<p className="agent-next-prompt">{nextQuestion}</p>}{followUps.length>0&&<div className="pdd-agent-suggestions">{followUps.map(action=><button type="button" key={action.message} disabled={busy} onClick={()=>{if(turn.localId===sequence.current&&renderedEpoch===epoch.current&&!busyRef.current)send(null,action.message);}}>{action.label}</button>)}</div>}</div>}
  </div>;
 };
 return <><section className={`pdd-agent-search${workspace?' agent-chat-workspace':''}`} aria-label={workspace?'Agent 对话工作台':'商品助手'} data-reviewed-rows="true">
  {workspace?<div className="agent-chat-heading"><span className="agent-avatar" aria-hidden="true">✦</span><div><strong>{agentMode.name}</strong></div><span className={`pdd-agent-status pdd-agent-status-${connection.status}`}>{connection.status==='ready'?'已连接':connection.status==='checking'?'检查连接':STATUS_LABELS[connection.status]}</span></div>:<button type="button" className="pdd-agent-heading" aria-expanded={open} aria-controls="pdd-agent-conversation" onClick={()=>setOpen(value=>!value)}>
   <span><strong>商品助手</strong><small>查销量 · 看增长</small></span><span className={`pdd-agent-status pdd-agent-status-${connection.status}`}>{connection.provider==='deepseek'&&connection.status==='ready'?'可查询':STATUS_LABELS[connection.status]}</span><span aria-hidden="true">{open?'−':'＋'}</span>
  </button>}
  {!workspace&&<AgentCollectionShortcut key={shopId} shopId={shopId} shopName={shopName} queries={queries} captureNotice={captureNotice}/>}
  {(open||workspace)&&<div id="pdd-agent-conversation" className="pdd-agent-body">
   {workspace&&scopedTurns.length===0&&<div className="agent-conversation-welcome"><h2>告诉我你想处理什么</h2><p>我会根据你的目标给出下一步选项，你选方向，我继续处理。</p></div>}
   {workspace&&scopedTurns.length>0&&<div className="agent-chat-timeline" aria-live="polite" aria-busy={busy}>{scopedTurns.map(renderTurn)}</div>}
   {(!workspace||scopedTurns.length>0)&&<div className="pdd-agent-context">{!workspace&&<span>当前店铺：{shopName||shopId||'尚未选择店铺'}</span>}{scopedTurns.length>0&&<button type="button" onClick={clearConversation}>{workspace?'新对话':'清空查询'}</button>}</div>}
   {workspace&&draft===promptRequest?.text&&promptRequest?.sourceLabel&&<p className="agent-handoff-source">来自 {readableText(promptRequest.sourceLabel,'业务模块')} · 发送后交给 Agent 处理</p>}
   <form onSubmit={send} className="pdd-agent-compose">
    <label htmlFor="pdd-agent-message" className={workspace?'agent-visually-hidden':undefined}>{workspace?'和 Agent 沟通':'查询本店商品'}</label><div className="pdd-agent-input-row">{workspace?<textarea ref={inputRef} rows={2} autoComplete="off" id="pdd-agent-message" maxLength={MAX_MESSAGE} value={draft} onChange={event=>setDraft(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.nativeEvent?.isComposing){event.preventDefault();send();}}} placeholder="说你的目标，例如：先看看二次元店铺，再决定采集哪些。"/>:<input ref={inputRef} type="search" autoComplete="off" id="pdd-agent-message" maxLength={MAX_MESSAGE} value={draft} onChange={event=>setDraft(event.target.value)} placeholder="例如：哪些商品在增长？"/>}<button type="submit" className="pdd-agent-send" disabled={busy||!draft.trim()||(!workspace&&!shopId)} aria-label={workspace?(busy?'Agent 正在处理':'发送给 Agent'):'查询'} aria-busy={busy} title={workspace?(busy?'正在处理…':draft.trim()?'发送给 Agent · Enter':'输入消息后发送'):undefined}>{workspace?<><img className="agent-send-image" src={sendButtonImage} width="1254" height="1254" alt="" aria-hidden="true" decoding="async" draggable={false}/>{busy&&<span className="agent-send-spinner" aria-hidden="true"/>}</>:busy?'检索中…':'查询'}</button></div>
    {!workspace&&<div className="pdd-agent-suggestions">{SUGGESTIONS.map(item=><button key={item.query} type="button" disabled={busy||!shopId} onClick={()=>send(null,item.query)}>{item.label}</button>)}</div>}
    {!workspace&&<p className="pdd-agent-query-note">销量排行看累计销量（含已拼、已抢）；增长观察看前后变化。首次发现不等于刚上架。</p>}
   </form>
   {!workspace&&latest&&renderTurn(latest)}
   {!workspace&&older.length>0&&<details className="pdd-agent-history"><summary>之前查询（{older.length} 条）</summary>{older.map(renderTurn)}</details>}
   {connection.status!=='ready'&&connection.status!=='checking'&&<details className="pdd-agent-tools"><summary>复杂问题的 Agent 连接状态</summary><p>{userMessage(connection.message,'模型连接暂不可用，常用本机查询仍可执行。')}</p><button type="button" disabled={busy} onClick={checkConnection}>重新连接</button></details>}
   {notice&&<p className="pdd-agent-notice" role="status" aria-live="polite">{notice}</p>}
  </div>}
  {workspace&&<details className="agent-chat-settings"><summary aria-label="Agent 说明与采集进度" title="Agent 说明与采集进度">ⓘ</summary><div><p>商品查询：{shopName||'尚未选择店铺'}。说「采集」后选择店铺并确认，也可以直接指定完整店名。</p><p>{connection.operationAvailable?'本机操作已接通 · 采集 · 批量补采规格 · 查进度 · 停止任务':'本机操作状态待核对'}。关闭对话不撤销已提交任务。</p><p>销量不跨卡合计；首次发现不等于真实上架日期。</p>{!['research','heat'].includes(view)&&<AgentCollectionShortcut key={shopId} shopId={shopId} shopName={shopName} queries={queries} captureNotice={captureNotice}/>}</div></details>}
  {active&&activeSource&&<SourceSidebar key={activeSource.id} component={activeSource} queries={queries} getSource={queryId=>historyReviewedSource(queries,activeSource,queryId)} onClose={()=>setSourceRequest(null)}/>}
 </section>{workspace&&<AgentMarketReport value={latestHasMarket?latestReport:undefined} active={active} busy={busy} showSuggestions={!latestHasMarket||!taskActions(latest?.operation_result?.next_actions||latest?.next_actions).length} onAsk={(message,_observationId,_shopId,_trialRef,candidate)=>send(null,message,candidate)}/>} {workspace&&!latestHasMarket&&<AgentResultCanvas value={canvas} queries={queries} snapshot={snapshot} images={images} onDrilldown={onDrilldown} onOpenSource={openSource} canvasRef={canvasRef}/>}</>;
}
