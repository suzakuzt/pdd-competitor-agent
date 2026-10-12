import React,{useEffect,useMemo,useState} from 'react';
import {DataComponent,useDataApp} from '../../data-app-public.jsx';
import {dailyBriefView,dailyCandidateQuestion,dailyTrialQuestion} from './agent-daily-model.js';
import {verifiedCardImage} from './verified-image.js';
import {productDisplayName} from './product-display-name.js';
import {beijing} from './pdd-model.js';
import './agent-daily.css';

const number=value=>value.toLocaleString('zh-CN',{maximumFractionDigits:1});
export function AgentDailyBrief({active=true,onAsk}){
 const {queries,snapshot}=useDataApp();
 const [payload,setPayload]=useState(null),[refresh,setRefresh]=useState(0),[expanded,setExpanded]=useState(false),[trialsExpanded,setTrialsExpanded]=useState(false);
 useEffect(()=>{
  if(!active)return;
  let cancelled=false,timer,deadline,controller;
  const read=async()=>{
   controller=new AbortController();let delay=60000;
   deadline=setTimeout(()=>controller.abort(),15000);
   try{
    const response=await fetch('/__pdd_agent_daily',{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:controller.signal});
    const data=await response.json();
    if(!response.ok||!data||typeof data!=='object'||Array.isArray(data)||!['ready','running','failed','needs_scope'].includes(data.status))throw new Error('daily unavailable');
    if(cancelled)return;
    setPayload(data);delay=data.status==='running'?20000:60000;
   }catch(error){
    if(cancelled)return;
    setPayload(previous=>({...previous,status:'failed',report_current:false,message:'本轮简报暂未完成，上次结果保留原日期；稍后自动核对。'}));
   }finally{clearTimeout(deadline);}
   if(!cancelled)timer=setTimeout(read,delay);
  };
  read();
  return ()=>{cancelled=true;clearTimeout(timer);clearTimeout(deadline);controller?.abort();};
 },[active,refresh]);
 const view=useMemo(()=>dailyBriefView(payload,queries,snapshot),[payload,queries,snapshot]);
 const images=useMemo(()=>new Map((queries.image_assets?.rows||[]).map(asset=>[asset.sha256,asset])),[queries.image_assets]);
 const shown=expanded?view.candidates:view.candidates.slice(0,3),hasReport=Boolean(view.summary),busy=['loading','running'].includes(view.status);
 const send=(item,action)=>{const message=dailyCandidateQuestion(item,action);if(view.fresh&&message)onAsk?.(message,item.row.observation_id,item.shopId);};
 const sendTrial=item=>{const message=dailyTrialQuestion(item);if(view.fresh&&item.actionable&&message)onAsk?.(message,undefined,item.shopId,{trial_id:item.trialId,revision:item.revision,shop_id:item.shopId,observation_id:item.observationId});};
 const status=view.fresh?'今日已核对':view.status==='running'?'正在综合核对':hasReport?'上次结果':view.status==='needs_scope'?'待设置观察清单':view.status==='loading'?'正在读取':'待重新核对';
 return <section className="agent-daily-brief" aria-label="每日跟品简报" aria-busy={busy} data-reviewed-rows="true">
  <header className="agent-daily-heading"><div><small>{view.category}{view.shopCount?` · ${view.shopCount} 家店`:''}</small><h2>{hasReport&&!view.fresh?'上次跟品简报':'今日跟品简报'}</h2></div><div className="agent-daily-status"><span data-state={view.fresh?'ready':'pending'}>{status}</span><button type="button" disabled={busy} onClick={()=>setRefresh(value=>value+1)}>刷新分析</button></div></header>
  {view.date&&<p className="agent-daily-date">分析日期 {view.date}{view.generatedAt?` · 整理于 ${beijing(view.generatedAt)}`:''}</p>}
  {view.collectionPlan&&<p className="agent-daily-plan">{view.collectionPlan.label}{view.collectionPlan.count?` · 采集清单 ${view.collectionPlan.count} 家`:''}</p>}
  {!view.fresh&&view.message&&<p className="agent-daily-notice" role="status">{view.message}</p>}
  {hasReport?<><p className="agent-daily-summary">{view.summary}</p>
   {view.candidates.length>0&&<DataComponent id="agent-daily-candidates" queryId="observations" queryIds={['observations','runs']} kind="table" variant="plain" title="本次跟品候选" sourceRows={view.sourceRows} displayRows={view.candidates.map(item=>item.row)} sourceRowsByQuery={{observations:view.sourceRows,runs:view.sourceRuns}} scopeFilters={[{field:'shop_id',label:'观察店铺',value:view.shops.map(shop=>shop.shopId).join('；')}]} description="图卡绑定当前正式快照及真实店铺、轮次、原卡。增长核对两端原始展示数，不将模型文字作为指标，也不将展示数变化视为核实成交。">
    <div className="agent-daily-candidates">{shown.map(item=>{const image=verifiedCardImage(item.row,images),growth=item.growth;return <article className="agent-daily-card" key={item.row.observation_id}>
     <div className="agent-daily-photo">{image?<img src={image} alt={item.row.title||'商品主图'} loading="lazy"/>:<span>主图待补</span>}</div>
     <div className="agent-daily-card-body"><small>{item.shopName}</small><strong title={item.row.title}>{productDisplayName(item.row.title)}</strong><span className="agent-daily-recommendation" data-state={item.state}>{item.label}</span>
      {growth?<div className="agent-daily-growth"><small>{growth.from} → {growth.to} · 间隔 {growth.days} 天 · 区间展示数变化</small><b>+{number(growth.delta)} 件{growth.rate!==null&&<em> · +{number(growth.rate*100)}%</em>}</b></div>:<p className="agent-daily-gap">尚无已核对的区间增量</p>}
      {view.followed.some(value=>value.row.observation_id===item.row.observation_id)&&<small className="agent-daily-followed">此原卡已关注</small>}<small className="agent-daily-cost">成本待补 · 暂不能判断盈利</small><div className="agent-daily-actions"><button type="button" disabled={!view.fresh||!onAsk} onClick={()=>send(item,'evaluate')}>评估这款</button><button type="button" disabled={!view.fresh||!onAsk} onClick={()=>send(item,'watch')}>纳入关注</button></div>
     </div></article>;})}</div>
    {view.candidates.length>3&&<button type="button" className="agent-daily-expand" aria-expanded={expanded} onClick={()=>setExpanded(value=>!value)}>{expanded?'收起候选':`查看其余 ${view.candidates.length-3} 款`}</button>}
   </DataComponent>}
   {!view.candidates.length&&<p className="agent-daily-empty">本轮暂无可核对的增长候选。先补齐比较依据，再决定跟进。</p>}
   {(view.followed.length>0||view.trials.length>0)&&<div className="agent-daily-progress"><h3>你的跟进进展</h3>{view.followed.length>0&&<p className="agent-daily-follow-note">已关注 {view.followed.length} 张原卡 · 后续增长仍需核对同款身份与新数据</p>}{view.trials.length>0&&<><small className="agent-daily-record-note">你的试卖记录 · 用户录入</small><div className="agent-daily-trials">{(trialsExpanded?view.trials:view.trials.slice(0,3)).map(item=><article key={item.trialId} className="agent-daily-trial"><small>{item.shopName}</small><strong>{item.name}</strong><small>{item.from&&item.to?`${item.from} → ${item.to}`:'实际记录期间待补'}</small><p>{item.summary}</p><button type="button" disabled={!view.fresh||!onAsk||!item.actionable} onClick={()=>sendTrial(item)}>{item.needsResults?'补实际结果':'核对预期'}</button></article>)}</div>{view.trials.length>3&&<button type="button" className="agent-daily-expand" aria-expanded={trialsExpanded} onClick={()=>setTrialsExpanded(value=>!value)}>{trialsExpanded?'收起试卖记录':`查看其余 ${view.trials.length-3} 份试卖记录`}</button>}</>}</div>}
   {view.shops.length>0&&<details className="agent-daily-shops"><summary>查看多店对比与数据缺口</summary><div className="agent-daily-table-scroll"><table><thead><tr><th>店铺</th><th>完整数据日期</th><th>今天可比</th><th>实际比较区间</th><th>变化</th><th>缺口</th></tr></thead><tbody>{view.shops.map(shop=><tr key={shop.shopId}><th scope="row">{shop.name}</th><td>{shop.date||'尚无完整记录'}</td><td>{shop.comparable?'可比较':'暂不可比'}</td><td>{shop.interval||'尚无完整可比区间'}</td><td>{shop.changes}</td><td>{shop.gap}</td></tr>)}</tbody></table></div></details>}
   {view.limitations.length>0&&<details className="agent-daily-limits"><summary>判断依据说明</summary>{view.limitations.map((line,index)=><p key={index}>{line}</p>)}</details>}
   {view.nextQuestion&&<div className="agent-daily-next"><p>{view.nextQuestion}</p><button type="button" disabled={!onAsk||!view.fresh} onClick={()=>onAsk?.(`继续核对${view.category}观察清单：请先问我想跟进哪款及其进货成本、运费和试卖目标，再做预期判断。`)}>补成本与试卖目标</button></div>}
  </>:view.status==='needs_scope'?<div className="agent-daily-empty"><p>告诉 Agent 需要持续调研的分类或店铺，我会主动比较并整理每日判断。</p><button type="button" disabled={!onAsk} onClick={()=>onAsk?.('帮我设置每日观察清单，先列出可选分类和店铺。')}>交给 Agent 设置观察清单</button></div>:<p className="agent-daily-empty">{busy?'我正在比较多家店铺，你不用逐店查询。':'请稍后核对，或让 Agent 检查观察清单。'}</p>}
 </section>;
}
