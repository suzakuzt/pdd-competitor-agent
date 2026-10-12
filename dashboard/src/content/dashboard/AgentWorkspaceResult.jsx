import React,{useState} from 'react';
import {readableText} from './business-presentation.js';
import {AgentMarketReport} from './AgentMarketReport.jsx';
import {marketReportView} from './agent-market-report-model.js';

const KINDS=new Set(['directory','category_review','schedule','watchlist','capabilities','changes','profit','daily','trials','market']);
const KEY=/^[a-z][a-z0-9_]{0,39}$/u;
const RESERVED=new Set(['constructor','prototype']);
const copy=(value,limit,fallback='')=>typeof value==='string'&&value.length<=limit&&!/<\/?[a-z][^>]*>/iu.test(value)?readableText(value,fallback):fallback;
const own=(value,key)=>Object.prototype.hasOwnProperty.call(value,key);

// This is a bounded presentation contract, not a tool definition. Only declared
// text/number cells can render; extra fields cannot add actions or HTML.
export function workspaceResult(value){
 if(!value||typeof value!=='object'||Array.isArray(value)||!KINDS.has(value.kind)||!Array.isArray(value.columns)||!value.columns.length||value.columns.length>8||!Array.isArray(value.rows)||value.rows.length>200)return null;
 const title=copy(value.title,120),summary=copy(value.summary,600);
 if(!title)return null;
 const keys=new Set(),columns=[];
 for(const column of value.columns){
  const key=column?.key,label=copy(column?.label,60);
  if(typeof key!=='string'||!KEY.test(key)||RESERVED.has(key)||keys.has(key)||!label)return null;
  keys.add(key);columns.push({key,label});
 }
 const seen=new Set(),rows=[];
 for(const row of value.rows){
  if(typeof row?.key!=='string'||!row.key.trim()||row.key.length>200||seen.has(row.key)||!row.cells||typeof row.cells!=='object'||Array.isArray(row.cells))return null;
  const cells={};
  for(const {key} of columns){
   const raw=own(row.cells,key)?row.cells[key]:null;
   if(raw===null||raw===undefined)cells[key]='—';
   else if(typeof raw==='number'&&Number.isFinite(raw))cells[key]=raw;
   else if(typeof raw==='string'&&raw.length<=600)cells[key]=copy(raw,600,'—');
   else return null;
  }
  seen.add(row.key);rows.push({key:row.key,cells});
 }
 return {kind:value.kind,title,summary,columns,rows};
}

function WorkspaceCell({value,compact}){
 if(typeof value==='number')return <span className="agent-work-result-number">{String(value)}</span>;
 const lines=value.split(/\n+/u).filter(Boolean),preview=lines.slice(0,3).join('；');
 const long=compact&&(lines.length>3||preview.length>110);
 return long?<details className="agent-work-result-evidence"><summary>{preview.length>110?`${preview.slice(0,110)}…`:preview}</summary><p>{value}</p></details>:<span>{value}</span>;
}

export function AgentWorkspaceResult({value,marketReport,onAsk,active=true,suppressMarket=false,showReportSuggestions=true}){
 const [expanded,setExpanded]=useState(null),result=workspaceResult(value);
 const report=!suppressMarket&&(marketReport||value?.market_report);
 if(report&&marketReportView(report))return <>{result&&result.kind!=='market'&&<AgentWorkspaceResult value={value} suppressMarket/>}<AgentMarketReport value={report} active={active} onAsk={onAsk} showSuggestions={showReportSuggestions} embedded/></>;
 if(!result)return value?<p className="pdd-agent-warning" role="status">这次工作结果暂时无法展示，请让 Agent 重新整理。</p>:null;
 const showAll=expanded===value,visible=showAll?result.rows:result.rows.slice(0,6);
 return <section className={`agent-work-result agent-work-result-${result.kind}`} aria-label={result.title} data-workspace-result={result.kind}>
  <header><h3>{result.title}</h3><span>{result.rows.length} 项</span></header>
  {result.summary&&<p className="agent-work-result-summary">{result.summary}</p>}
  {result.rows.length?<div className="agent-work-result-scroll" tabIndex={0} role="region" aria-label={`${result.title}明细`}><table><thead><tr>{result.columns.map(column=><th key={column.key} scope="col">{column.label}</th>)}</tr></thead><tbody>{visible.map(row=><tr key={row.key}>{result.columns.map((column,index)=>{const Cell=index===0?'th':'td';return <Cell key={column.key} scope={index===0?'row':undefined} className={typeof row.cells[column.key]==='number'?'agent-work-result-numeric':undefined}><WorkspaceCell value={row.cells[column.key]} compact={result.kind==='category_review'&&/evidence|reason|basis|sample/u.test(column.key)}/></Cell>;})}</tr>)}</tbody></table></div>:<p className="agent-work-result-empty">暂无符合条件的记录。</p>}
  {result.rows.length>6&&<button type="button" className="pdd-agent-link" aria-expanded={showAll} onClick={()=>setExpanded(showAll?null:value)}>{showAll?'收起明细':`查看全部 ${result.rows.length} 项`}</button>}
 </section>;
}
