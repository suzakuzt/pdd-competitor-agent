import React,{useEffect,useRef,useState} from 'react';
import {AgentOperationResult} from './AgentOperationResult.jsx';
import {userMessage,readableText} from './business-presentation.js';
import {validOperationResult} from './agent-operation-model.js';
import './batch-collection.css';

export function BatchCollectionControl({publishedRuns=[]}){
 const [data,setData]=useState(null),[selected,setSelected]=useState([]),[time,setTime]=useState('08:00'),[enabled,setEnabled]=useState(false),[busy,setBusy]=useState(false),[notice,setNotice]=useState(''),[search,setSearch]=useState(''),[receipt,setReceipt]=useState(null);
 const mounted=useRef(true),abort=useRef(null),busyRef=useRef(false);
 const request=async body=>{
  abort.current?.abort();const controller=new AbortController();abort.current=controller;const timer=setTimeout(()=>controller.abort(),15000);
  try{
   const response=await fetch('/__pdd_collection_batch',{signal:controller.signal,credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json',...(body?{'Content-Type':'application/json'}:{})},...(body?{method:'POST',body:JSON.stringify(body)}:{})});
   const value=await response.json();
   if(!response.ok)throw new Error(userMessage(value.message,'操作尚未确认，请刷新计划核对。'));
   if(!mounted.current||abort.current!==controller)return null;
   return value;
  }finally{clearTimeout(timer);}
 };
 const refresh=async()=>{
  if(busyRef.current)return;busyRef.current=true;setBusy(true);
  try{const value=await request();if(!value)return;setData(value);setSelected(value.plan.targets.map(row=>row.shop_id));setTime(value.plan.time);setEnabled(value.plan.enabled);setReceipt(value.latest);setNotice('');}
  catch(error){if(mounted.current)setNotice(error.name==='AbortError'?'读取计划超时，请稍后刷新。':error.message);}
  finally{busyRef.current=false;if(mounted.current)setBusy(false);}
 };
 useEffect(()=>{mounted.current=true;refresh();return()=>{mounted.current=false;abort.current?.abort();};},[]);
 const act=async action=>{
  if(!data||busyRef.current)return;busyRef.current=true;setBusy(true);
  const targets=selected.map(sid=>data.catalog.find(row=>row.shop_id===sid)).filter(Boolean).map(({shop_id,shop_name})=>({shop_id,shop_name}));
  try{
   const value=await request({action,revision:data.plan.revision,...(action==='save'?{enabled,time,targets}:action==='run'?{targets}:{})});
   if(!value)return;
   if(validOperationResult(value)){setReceipt(value);setNotice('已提交所选店铺，按顺序执行。');}
   else{setData(value);setNotice(userMessage(value.message,'计划已保存。'));setEnabled(value.plan.enabled);}
  }catch(error){if(mounted.current)setNotice(error.name==='AbortError'?'等待超时，保存或启动结果待确认；请先刷新计划，避免重复提交。':error.message);}
  finally{busyRef.current=false;if(mounted.current)setBusy(false);}
 };
 const choose=sid=>setSelected(previous=>previous.includes(sid)?previous.filter(value=>value!==sid):[...previous,sid]);
 const categories=[...new Set((data?.catalog||[]).flatMap(row=>row.categories))];
 return <section className="agent-batch-panel" aria-label="批量与每日采集" aria-busy={busy}>
  <div className="agent-batch-heading"><strong>批量与每日采集</strong><button type="button" disabled={busy} onClick={refresh}>刷新计划</button></div>
  {!data?<p role="status">{notice||'正在读取店铺与计划…'}</p>:<>
   <div className="agent-batch-setting"><label>每日时间<input type="time" aria-label="每日采集时间" value={time} disabled={busy} onChange={event=>setTime(event.target.value)}/></label><label><input type="checkbox" checked={enabled} disabled={busy} onChange={event=>setEnabled(event.target.checked)}/>启用每日采集</label><small>北京时间 · 已选 {selected.length} 家</small></div>
   <input className="agent-batch-search" type="search" aria-label="搜索批量店铺" placeholder="搜索店名或分类" value={search} onChange={event=>setSearch(event.target.value)}/>
   <div className="pdd-agent-suggestions"><button type="button" disabled={busy} onClick={()=>setSelected(data.catalog.filter(row=>row.eligible).map(row=>row.shop_id))}>选择全部可用店铺</button><button type="button" disabled={busy} onClick={()=>setSelected([])}>清空选择</button>{categories.map(category=><button key={category} type="button" disabled={busy} onClick={()=>setSelected(data.catalog.filter(row=>row.eligible&&row.categories.includes(category)).map(row=>row.shop_id))}>{category}</button>)}</div>
   <div className="agent-batch-shop-list" role="group" aria-label="选择批量采集店铺">{data.catalog.filter(row=>`${row.shop_name} ${row.categories.join(' ')}`.includes(search)).map(row=><label key={row.shop_id}><input type="checkbox" checked={selected.includes(row.shop_id)} disabled={busy||!row.eligible} onChange={()=>choose(row.shop_id)}/><span><strong>{readableText(row.shop_name,'店铺')}</strong><small>{row.note||row.categories.join(' · ')||'未分类'}</small></span></label>)}</div>
   <div className="pdd-agent-actions"><button type="button" disabled={busy||!selected.length||!data.available} onClick={()=>act('run')}>立即采集所选店铺</button><button type="button" disabled={busy||!selected.length||!time||!data.available} onClick={()=>act('save')}>保存{enabled?'并启用每日计划':'清单'}</button>{data.plan.enabled&&<button type="button" disabled={busy} onClick={()=>act('pause')}>暂停每日计划</button>}</div>
   <p className="agent-batch-note">{data.plan.blocked?'自动计划已暂停，请处理异常后重新保存启用。':data.plan.enabled?`下次执行：${data.plan.next_at?new Date(data.plan.next_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'待确认'}`:'每日自动采集尚未启用。'} 电脑、本机服务和 Chrome 登录需保持可用；关闭网页后仍可执行。</p>
   <details><summary>执行记录与说明</summary><p>新店先完成首次采集。异常会暂停后续店铺和每日计划；错过时间超过10分钟会记录并跳过，避免连续补采。</p>{data.history.map(row=><p key={row.id}>{new Date(row.created_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})} · {userMessage(row.message,'进度待核对')}</p>)}</details>
  </>}
  {notice&&data&&<p role="status">{notice}</p>}
  {receipt&&<AgentOperationResult key={receipt.request_id} result={receipt} publishedRuns={publishedRuns} onResult={setReceipt}/>}
 </section>;
}
