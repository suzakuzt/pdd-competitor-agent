import React,{useEffect,useRef,useState} from 'react';
import {userMessage,readableText} from './business-presentation.js';
import {collectionLabel,collectionProgress,operationActive,validOperationResult,publishedCollection,operationMessage,multiShopChoice} from './agent-operation-model.js';
import './agent-operation-result.css';
import {conversationId as validConversation,taskPolling,taskActions} from './agent-task-model.js';
import {AgentWorkspaceResult,workspaceResult} from './AgentWorkspaceResult.jsx';
import {dataUpdateTime} from './data-time.js';
import {marketReportView} from './agent-market-report-model.js';

export function AgentOperationResult({result,publishedRuns=[],onResult,onAsk,actionable=true,showMarket=true,conversationId}){
 const [current,setCurrent]=useState(result),[busy,setBusy]=useState(false),[notice,setNotice]=useState(''),[search,setSearch]=useState('');
 const [selection,setSelection]=useState({token:null,ids:[]});
 const controller=useRef(null),timer=useRef(null),mounted=useRef(true),acting=useRef(false),live=useRef(null);
 live.current={result:current,actionable};
 const workResult=current.workspace_result?workspaceResult(current.workspace_result):null;
 const report=current.market_report||current.workspace_result?.market_report,reportView=report?marketReportView(report):null;
 const reviewable=!current.workspace_result||workResult?.kind==='changes'&&workResult.rows.length>0;
 const request=async (url,body)=>{
  controller.current?.abort();const active=new AbortController();controller.current=active;
  const timeout=setTimeout(()=>active.abort(),12000);
  try{
   const response=await fetch(url,{credentials:'same-origin',cache:'no-store',signal:active.signal,...(body?{method:'POST',body:JSON.stringify(body)}:{}),headers:{Accept:'application/json',...(body?{'Content-Type':'application/json'}:{})}});
   const data=await response.json();
   if(!response.ok||(!validOperationResult(data)&&!(data?.assistant===true&&data.status==='completed'&&typeof data.answer==='string')))throw new Error(userMessage(data?.message,'进度未确认，请刷新核对；没有重复提交。'));
   if(!mounted.current||controller.current!==active)return null;
   if(data.assistant){setNotice(readableText(data.answer,'操作状态待核对。'));onResult?.(data);return data;}
   live.current={...live.current,result:data};setCurrent(data);setSelection({token:null,ids:[]});setNotice('');setSearch('');onResult?.(data);return data;
  }finally{clearTimeout(timeout);}
 };
 const refresh=async()=>{
  if(!current?.request_id)return null;
  try{return await request(`/__pdd_agent_result?id=${encodeURIComponent(current.request_id)}`);}
  catch(error){if(mounted.current)setNotice(error.name==='AbortError'?'读取进度超时，请刷新核对；任务是否结束尚未确认。':userMessage(error.message,'进度暂不可读，请刷新核对。'));return null;}
 };
 useEffect(()=>{
  mounted.current=true;
  if(operationActive(current)||taskPolling(current))timer.current=setTimeout(refresh,3000);
  return ()=>{clearTimeout(timer.current);controller.current?.abort();mounted.current=false;};
 },[current]);
 const act=async body=>{
  if(!body||!mounted.current||acting.current||live.current?.result!==current||body.operation_confirmation&&!reviewable||(!live.current?.actionable&&['awaiting_choice','awaiting_confirmation'].includes(current.status)))return;acting.current=true;setBusy(true);clearTimeout(timer.current);
  const session=validConversation(current?.conversation_id)||validConversation(conversationId);
  try{await request('/__pdd_agent_query',session?{...body,conversation_id:session}:body);}
  catch(error){if(mounted.current)setNotice(error.name==='AbortError'?'操作结果尚未确认，请先刷新进度；没有自动重试提交。':userMessage(error.message,'操作尚未确认，请先刷新核对。'));}
  finally{acting.current=false;if(mounted.current)setBusy(false);}
 };
 if(!validOperationResult(current))return <p className="pdd-agent-warning">操作结果待核对，请查询指定店铺进度。</p>;
 const rows=new Map(current.rows.map(row=>[row.shop_id,row]));
 const duplicates=new Map();
 if(current.status==='awaiting_confirmation'&&Array.isArray(current.duplicate_checks)&&current.duplicate_checks.length<=50){
  const seen=new Set();for(const row of current.duplicate_checks){
   if(!current.targets.some(target=>target.shop_id===row?.shop_id))continue;
   if(seen.has(row.shop_id)){duplicates.delete(row.shop_id);continue;}seen.add(row.shop_id);
   if(!Number.isSafeInteger(row.history_count)||row.history_count<0||typeof row.identity_verified!=='boolean'||typeof row.deleted!=='boolean'||row.latest_complete_at!=null&&(typeof row.latest_complete_at!=='string'||!Number.isFinite(Date.parse(row.latest_complete_at)))||row.latest_complete_cards!=null&&(!Number.isSafeInteger(row.latest_complete_cards)||row.latest_complete_cards<0))continue;
   duplicates.set(row.shop_id,row);
  }
 }
 const multiple=current.status==='awaiting_choice'&&current.allow_multiple===true;
 const selected=multiple&&selection.token===current.dialogue_token?selection.ids.filter(id=>current.choices.some(choice=>choice.id===id)):[];
 const visibleChoices=(current.choices||[]).filter(choice=>`${choice.label} ${choice.note}`.toLowerCase().includes(search.trim().toLowerCase()));
 const toggleChoice=(id,checked)=>{
  if(!mounted.current||acting.current||!live.current?.actionable||live.current.result!==current||!multiple||!current.choices.some(choice=>choice.id===id))return;
  setSelection(previous=>{
   const ids=previous.token===current.dialogue_token?previous.ids.filter(value=>current.choices.some(choice=>choice.id===value)):[];
   return {token:current.dialogue_token,ids:checked?ids.includes(id)||ids.length>=50?ids:[...ids,id]:ids.filter(value=>value!==id)};
  });
 };
 return <div className="agent-operation-result" aria-label="Agent 操作结果" aria-busy={busy}>
  <p role="status">{userMessage(operationMessage(current,publishedRuns),'操作状态待核对。')}</p>
  {(current.workspace_result&&(!reportView||workResult?.kind!=='market')||reportView&&showMarket)&&<AgentWorkspaceResult value={current.workspace_result} marketReport={showMarket&&reportView?report:undefined} suppressMarket={!showMarket} showReportSuggestions={!taskActions(current.next_actions).length} active={actionable&&!busy} onAsk={(...args)=>{if(mounted.current&&!acting.current&&live.current?.actionable&&live.current.result===current)onAsk?.(...args);}}/>}
  {current.follow_up_status==='running'&&<p className="pdd-agent-wait" role="status">商品已保存，正在接着分析本次任务的商品。</p>}
  {current.follow_up_status==='blocked'&&<p className="pdd-agent-warning" role="status">后续分析需要处理，请查看本次任务提示。</p>}
  {current.status==='awaiting_choice'&&<div className="agent-dialogue-options">
   <label className="agent-choice-search">筛选店铺<input type="search" aria-label="筛选可选店铺" value={search} onChange={event=>setSearch(event.target.value)} placeholder="店名或分类" disabled={busy||!actionable}/></label>
   {multiple?<div className="agent-multi-choice-list" role="group" aria-label="选择要准备采集的店铺">{visibleChoices.map(choice=><label key={choice.id} className="agent-multi-choice-row"><input type="checkbox" checked={selected.includes(choice.id)} disabled={busy||!actionable||selected.length>=50&&!selected.includes(choice.id)} onChange={event=>toggleChoice(choice.id,event.target.checked)}/><span><strong>{readableText(choice.label,'店铺')}</strong><small>{readableText(choice.note,'')}</small></span></label>)}</div>:<div className="agent-choice-list" role="group" aria-label="本次可选店铺与分类">{visibleChoices.map(choice=><button type="button" key={choice.id} disabled={busy||!actionable} onClick={()=>act({operation_choice:{token:current.dialogue_token,option:choice.id}})}><strong>{readableText(choice.label,'店铺')}</strong><small>{readableText(choice.note,'')}</small></button>)}</div>}
   {!visibleChoices.length&&<small className="agent-choice-empty">没有匹配的店铺，换个名称试试。</small>}
   {multiple&&current.choices.length>50&&<small>每次最多选择 50 家店铺。</small>}
   {!actionable&&<small>已有新的对话，请在最新选项中继续。</small>}
  </div>}
  {current.scope_note&&<small>{readableText(current.scope_note,'')}</small>}
  {current.targets.length>0&&<div className="agent-operation-table-wrap"><table><thead><tr><th>店铺</th><th>状态</th><th>{duplicates.size?'已有数据':'进度'}</th></tr></thead><tbody>{current.targets.map(target=>{
   const row=rows.get(target.shop_id),job=row?.job,updated=publishedCollection(row,publishedRuns),duplicate=duplicates.get(target.shop_id);
   return <tr key={target.shop_id}><td>{readableText(target.shop_name,'店铺待核对')}</td><td>{row?collectionLabel(job,updated):duplicate?duplicate.identity_verified?'已存在 · 待确认更新':'已有登记 · 待核对':current.status==='awaiting_confirmation'?'待确认':current.status==='paused'?'待核对':'尚未开始'}</td><td>{row?userMessage(collectionProgress(row,updated),'暂无进度'):duplicate?<>{duplicate.latest_complete_at?`最近完整：${dataUpdateTime(duplicate.latest_complete_at)} · ${duplicate.latest_complete_cards??'待核对'} 件商品`:duplicate.history_count?'已有历史 · 最近完整记录待核对':'尚无完整采集记录'}</>:'—'}</td></tr>;
  })}</tbody></table></div>}
  <div className="pdd-agent-actions">
   {multiple&&<button type="button" disabled={busy||!actionable||!selected.length} onClick={()=>act(multiShopChoice(current,selected))}>准备采集所选（{selected.length}家）</button>}
   {current.status==='awaiting_confirmation'&&<button type="button" disabled={busy||!actionable||!reviewable} onClick={()=>act({operation_confirmation:current.confirmation_token})}>{current.confirmation_label?readableText(current.confirmation_label,'确认采集'):`确认逐店采集（${current.targets.length} 家）`}</button>}
   {current.dialogue_token&&['awaiting_choice','awaiting_confirmation'].includes(current.status)&&<button type="button" disabled={busy||!actionable} onClick={()=>act({operation_context:current.dialogue_token,message:'取消'})}>先不采集</button>}
   {!current.dialogue_token&&current.workspace_result&&current.status==='awaiting_confirmation'&&<button type="button" disabled={busy||!actionable} onClick={()=>act({operation_cancel:current.confirmation_token})}>取消修改</button>}
   {current.request_id&&<button type="button" disabled={busy} onClick={refresh}>刷新进度</button>}
   {actionable&&current.status==='paused'&&current.request_id&&current.rows.some(row=>['needs_browser','needs_login','failed','interrupted','cancelled','partial','needs_url'].includes(row.job?.status))&&<button type="button" disabled={busy} onClick={()=>act({workspace:true,message:'继续',operation_request:current.request_id})}>问题已处理，继续</button>}
   {operationActive(current)&&<button type="button" disabled={busy||current.status==='cancelling'} onClick={()=>act({operation_cancel:current.request_id})}>停止这一组</button>}
  </div>
  {notice&&<p className="pdd-agent-warning" role="status">{notice}</p>}
 </div>;
}
