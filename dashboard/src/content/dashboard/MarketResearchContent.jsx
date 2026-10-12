import React,{useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {DataComponent,Dialog,Dropdown,Section,SectionHeader,SegmentedControl,SourceSidebar,useDataApp} from '../../data-app-public.jsx';
import {beijing} from './pdd-model.js';
import {MARKET_FILTERS,MARKET_WINDOW_LABELS,MARKET_KIND_LABELS,MARKET_CATEGORY_LABELS,MARKET_VERIFICATION_LABELS,MARKET_FOLLOWUP_LABELS,filterMarketRecords,marketSummary,marketDateLabel,marketNextLabel,marketScopeFilters,reviewedMarketSource,blankMarketRecord,marketSafeLink,prepareMarketRecord,prepareMarketFollowup,readMarketResearch,saveMarketResearch,validMarketDate} from './market-research-model.js';
import './market-research.css';

const GLOBAL_SCOPE=[{field:'scope',label:'市场范围',value:'跨店全局市场研究，不继承当前店铺、商品观察轮次或页面筛选'}];
function SourceLink({record}){const href=marketSafeLink(record.source_url);return href?<a href={href} target="_blank" rel="noopener noreferrer">{record.source_name||'原网站'} ↗</a>:<span className="market-muted">{record.source_name||'来源链接待补'}</span>;}
function TextField({label,value,onChange,required=false,maxLength=240,placeholder='',type='text'}){return <label className="market-field">{label}{required?' *':''}<input type={type} value={value??''} required={required} maxLength={maxLength} placeholder={placeholder} onChange={event=>onChange(event.target.value)}/></label>;}
function NoteFields({draft,onChange}){return <><label className="market-field">产品动作备注<textarea rows={4} maxLength={4000} value={draft.product_notes} placeholder="记录准备方向、验证动作和需要的资料" onChange={event=>onChange('product_notes',event.target.value)}/></label><div className="market-form-grid"><label className="market-field">跟进状态<select value={draft.followup_state} onChange={event=>onChange('followup_state',event.target.value)}>{Object.entries(MARKET_FOLLOWUP_LABELS).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label><TextField label="准备提前天数" value={draft.lead_days} type="number" maxLength={3} onChange={value=>onChange('lead_days',value)}/></div></>;}

export function MarketResearchContent({onBack}){
 const {queries}=useDataApp();
 const [filters,setFilters]=useState({...MARKET_FILTERS}),[state,setState]=useState({data:null,executedAt:null,loading:true,error:''}),[sourceRequest,setSourceRequest]=useState(null);
 const [editor,setEditor]=useState(null),[editorError,setEditorError]=useState(''),[saving,setSaving]=useState(false),[message,setMessage]=useState(''),[needsRefresh,setNeedsRefresh]=useState(false);
 const activeRead=useRef(null),activeWrite=useRef(null),mounted=useRef(true);
 const reload=useCallback(async()=>{
  activeRead.current?.abort();const controller=new AbortController();activeRead.current=controller;
  setState(previous=>({...previous,loading:true,error:''}));
  try{const data=await readMarketResearch(fetch,{signal:controller.signal});if(!mounted.current||controller.signal.aborted)return false;setState({data,executedAt:new Date().toISOString(),loading:false,error:''});setNeedsRefresh(false);return true;}
  catch(error){if(!mounted.current||controller.signal.aborted)return false;setState(previous=>({...previous,loading:false,error:error.message||'读取数据库失败；可手动重试。'}));return false;}
 },[]);
 useEffect(()=>{mounted.current=true;reload();return()=>{mounted.current=false;activeRead.current?.abort();activeWrite.current?.abort();};},[reload]);
 const savedRecords=queries.market_research_records?.rows||[],savedSummary=queries.market_research_summary?.rows||[];
 const usingSnapshot=!state.data&&!state.loading&&Boolean(state.error)&&Boolean(queries.market_research_records);
 const records=state.data?.records||(usingSnapshot?savedRecords:[]);
 const summarySourceRows=state.data?[{...state.data.summary,as_of_date:state.data.as_of_date,revision:state.data.revision}]:(usingSnapshot?savedSummary:[]);
 const asOf=state.data?.as_of_date||(usingSnapshot?savedSummary[0]?.as_of_date:null),revision=state.data?.revision;
 const rows=useMemo(()=>filterMarketRecords(records,filters,asOf),[records,filters,asOf]);
 const summary=useMemo(()=>({...summarySourceRows[0],...marketSummary(records,asOf)}),[records,asOf,summarySourceRows[0]]);
 const rawById=useMemo(()=>new Map(records.map(record=>[record.record_id,record])),[records]);
 const scopedSourceRows=useMemo(()=>rows.map(row=>rawById.get(row.record_id)),[rows,rawById]);
 const ipChoices=useMemo(()=>['all',...[...new Set(records.map(row=>row.ip_name).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'))],[records]);
 const sourceQueries=useMemo(()=>{
  const queryWithRows=(query,rows)=>({...query,rows,source:state.data?{...query?.source,revision:state.data.revision,as_of_date:state.data.as_of_date,snapshot_sha256:state.data.snapshot_sha256,executedAt:state.executedAt,evidenceFlow:[
   {title:'实时读取本地市场研究数据库',detail:'成功执行同源 GET /__pdd_market_research；未触发网页采集或全量店铺数据构建。'},
   {title:'当前显示记录的版本与逻辑快照',detail:`数据库版本 ${state.data.revision}；北京时间日期基准 ${state.data.as_of_date}；逻辑快照 SHA-256 ${state.data.snapshot_sha256}；读取时间 ${state.executedAt}。`},
  ]}:query?.source});
  return {...queries,market_research_records:queryWithRows(queries.market_research_records,records),market_research_summary:queryWithRows(queries.market_research_summary,summarySourceRows)};
 },[queries,records,summarySourceRows,state.data,state.executedAt]);
 const scope=marketScopeFilters(filters,asOf),globalScope=[...GLOBAL_SCOPE,{field:'as_of_date',label:'日期基准',value:validMarketDate(asOf)?`${asOf}（北京时间）`:'日期基准未载入'}];
 const canSave=Boolean(state.data)&&!state.loading&&!state.error&&!saving&&!needsRefresh;
 const openSource=(type,component)=>{if(type==='source')setSourceRequest(component);};
 const sourceViews={'market-research-summary':{sourceRows:summarySourceRows,sourceRowsByQuery:{market_research_summary:summarySourceRows,market_research_records:records},scopeFilters:globalScope},'market-research-records':{sourceRows:scopedSourceRows,scopeFilters:scope}};
 const activeSource=sourceRequest?{...sourceRequest,...sourceViews[sourceRequest.id]}:null;
 const setFilter=(field,value)=>setFilters(previous=>({...previous,[field]:value}));
 const changeDraft=(field,value)=>setEditor(previous=>({...previous,draft:{...previous.draft,[field]:value}}));
 function openAdd(){setEditorError('');setEditor({mode:'add',draft:blankMarketRecord()});}
 function openFollowup(row){setEditorError('');setEditor({mode:'followup',record:rawById.get(row.record_id),draft:{product_notes:row.product_notes||'',lead_days:row.lead_days??21,followup_state:row.followup_state||'watching'}});}
 async function submitEditor(event){
  event.preventDefault();if(!canSave)return;
  let payload;try{payload=editor.mode==='add'?{action:'upsert',expected_revision:revision,record:prepareMarketRecord(editor.draft)}:prepareMarketFollowup(editor.record,editor.draft,revision);}catch(error){setEditorError(error.message);return;}
  setSaving(true);setEditorError('');setMessage('');const controller=new AbortController();activeWrite.current=controller;
  try{
   const result=await saveMarketResearch(fetch,payload,{signal:controller.signal});if(!mounted.current)return;
   setNeedsRefresh(true);setEditor(null);const reloaded=await reload();if(!mounted.current)return;
   setMessage(`${result.status==='duplicate'?'数据库中已有相同线索，未新增重复记录。':'已保存到数据库。'}${reloaded?'记录已重新读取。':'重新读取失败，请刷新数据库核对；暂时停止继续保存。'}`);
  }catch(error){
   if(!mounted.current)return;
   if(error.uncertain||['revision_conflict','record_conflict'].includes(error.code))setNeedsRefresh(true);
   setEditorError(error.code==='record_conflict'?`${error.message} 不能通过新增线索覆盖已有档案；请刷新数据库核对现有记录。`:error.code==='revision_conflict'?`${error.message} 请刷新数据库后核对最新内容再保存。`:error.uncertain?`${error.message} 刷新成功前暂停再次保存。`:error.message||'保存失败，本次修改未确认保存。');
  }finally{if(mounted.current)setSaving(false);}
 }
 const controls=<div className="market-controls"><label className="market-search">关键词<input type="search" value={filters.search} placeholder="IP、角色、品牌或活动" onChange={event=>setFilter('search',event.target.value)}/></label><Dropdown label="类型" showLabel value={filters.kind} choices={Object.keys(MARKET_KIND_LABELS)} choiceLabels={MARKET_KIND_LABELS} allLabel="全部类型" onChange={value=>setFilter('kind',value)}/><Dropdown label="IP类别" showLabel value={filters.category} choices={Object.keys(MARKET_CATEGORY_LABELS)} choiceLabels={MARKET_CATEGORY_LABELS} allLabel="全部IP类别" onChange={value=>setFilter('category',value)}/><Dropdown label="IP" showLabel value={filters.ip} choices={ipChoices} choiceLabels={{all:'全部IP'}} allLabel="全部IP" onChange={value=>setFilter('ip',value)}/><Dropdown label="核实状态" showLabel value={filters.verification} choices={Object.keys(MARKET_VERIFICATION_LABELS)} choiceLabels={MARKET_VERIFICATION_LABELS} allLabel="全部核实状态" onChange={value=>setFilter('verification',value)}/></div>;
 return <article className="market-research">
  <SectionHeader id="market-research-heading" title="热点与日历" filters={<div className="market-actions">{onBack&&<button className="market-text-button" onClick={onBack}>返回数据舱</button>}<button className="market-text-button" disabled={state.loading||saving} onClick={reload}>{state.loading?'读取中…':'刷新数据库'}</button><button className="market-primary" disabled={!canSave} onClick={openAdd}>＋ 新增线索</button></div>}/>
  <p className="market-scope-note">跨店查看市场活动、联名和角色生日，用于安排产品准备时间。热度依据保留来源中的文字事实，不作为销量预测。</p>
  <div className="market-read-status" role="status">{state.loading?'正在读取本地市场研究数据库…':usingSnapshot?'本地服务暂不可用 · 当前显示已保存快照':state.data?state.error?'当前连接失败 · 显示上次读取的数据库记录':'数据库记录已载入':'尚未读取到市场研究记录'}{validMarketDate(asOf)&&<span>日期基准 {asOf} · 北京时间{state.data?` · 数据库版本 ${revision}`:''}</span>}</div>
  {state.error&&<div className="market-message is-error" role="status">{state.error}<button className="market-text-button" disabled={state.loading||saving} onClick={reload}>重试读取</button></div>}
  {message&&<p className="market-message" role="status">{message}</p>}
  {needsRefresh&&<p className="market-message is-error" role="status">请先刷新数据库核对保存结果，刷新成功后可继续保存。</p>}
  {queries.market_research_summary&&<DataComponent id="market-research-summary" queryId="market_research_summary" queryIds={['market_research_summary','market_research_records']} kind="metric" title="准备时间与核实队列" variant="plain" sourceRows={summarySourceRows} displayRows={summarySourceRows.length?[summary]:[]} sourceRowsByQuery={{market_research_summary:summarySourceRows,market_research_records:records}} scopeFilters={globalScope} onOpen={openSource} loading={state.loading&&!state.data} loadingKind="metric" loadingHeight={90} description="即将生日按未来90天的已核实记录计算，排除跟进状态为已完成或暂不跟进的记录；近期活动为近30个北京时间自然日检查过的活动/联名条目，与活动举办时间及市场热度不同。队列为待核实与来源冲突记录。统计覆盖全部本地档案，独立于列表筛选。">
   <div className="market-summary" data-reviewed-rows="true"><div><strong>{summary.upcoming_birthdays_90}</strong><span>未来90天已核实生日</span><small>已排除“已完成”与“暂不跟进”</small></div><div><strong>{summary.recent_activities_30}</strong><span>近30天检查过的活动 / 联名</span><small>按来源检查时间，不表示热度排名</small></div><div><strong>{summary.pending+summary.conflicting}</strong><span>待核实 / 来源冲突</span><small>{summary.pending} 条待核实 · {summary.conflicting} 条冲突</small><button className="market-text-button" onClick={()=>setFilters({...MARKET_FILTERS,window:'pending'})}>查看核实队列</button></div></div>
  </DataComponent>}
  <Section id="market-research-list-heading" title="活动、联名与角色生日档案" spacing="content" filters={controls}>
   <div className="market-window"><SegmentedControl value={filters.window} options={Object.entries(MARKET_WINDOW_LABELS).map(([value,label])=>({value,label}))} onChange={value=>setFilter('window',value)}/></div>
   <p className="market-date-note">生日按每年 MM-DD 保存；活动按特定年份保存，结束后保留历史。日期未确认或只有月份的条目在“待核实”与“全部档案”查看，不补为今天。准备日按生日的下一次日期或活动开始日期减去提前天数，默认21天。</p>
   {queries.market_research_records?<DataComponent id="market-research-records" queryId="market_research_records" kind="table" title="市场研究记录" variant="plain" sourceRows={scopedSourceRows} displayRows={rows} scopeFilters={scope} onOpen={openSource} loading={state.loading&&!state.data} loadingKind="table" loadingHeight={260} description="列表保留独立记录、来源、核实与跟进状态。日期以服务提供的北京时间基准计算，2月29日生日取下一真实闰日。未核实条目仅供核验；已核实表示保存了来源核对依据，未代表全网完整覆盖。热度依据不是销售量或销量预测。">
    <div className="market-result-note" data-reviewed-rows="true"><strong>{rows.length} 条匹配记录</strong><span>全部档案 {records.length} 条 · 按下一日期排列 · 不按热度排名</span></div>
    {rows.length?<div className="market-table-wrap"><table className="market-table" data-reviewed-rows="true"><thead><tr><th>IP与研究线索</th><th>时间与准备日</th><th>事实、来源与核实</th><th>产品动作与跟进</th></tr></thead><tbody>{rows.map(row=><tr key={row.record_id}>
     <td><strong className="market-record-title">{row.title}</strong><span className="market-tag">{MARKET_KIND_LABELS[row.kind]} · {MARKET_CATEGORY_LABELS[row.ip_category]||'其他'}</span><p>{row.ip_name}{row.character_name&&<> · {row.character_name}</>}</p>{row.brand_name&&<small>联名品牌：{row.brand_name}</small>}<small>市场：{row.market||'未记录'}</small></td>
     <td><strong className="market-date">{marketNextLabel(row)}</strong><small>{marketDateLabel(row)}</small>{row.preparation_date?<><p>准备日 <b>{row.preparation_date}</b></p><small>提前 {row.lead_days??21} 天{row.preparation_date<asOf?' · 已到准备窗口':''}</small></>:<small>准备日待具体日期确认</small>}</td>
     <td><span className={`market-verification is-${row.verification}`}>{MARKET_VERIFICATION_LABELS[row.verification]||'待核实'}</span><p className="market-evidence">{row.evidence_summary||'事实摘要待补'}</p><div className="market-source-line"><SourceLink record={row}/></div><small>来源发布时间：{row.source_published_at?beijing(row.source_published_at):'来源未给出 / 未记录'}</small><small>{row.verification==='verified'?'核实时间':'来源检查时间'}：{row.checked_at?beijing(row.checked_at):'尚未核实'}{row.verification!=='verified'&&row.checked_at?' · 核实仍待完成':''}</small><details className="market-detail"><summary>热度文字依据</summary><p>{row.heat_note||'尚无独立热度依据，先核对来源。'}</p></details></td>
     <td><span className="market-tag">{MARKET_FOLLOWUP_LABELS[row.followup_state]||'观察中'}</span><p className="market-product-note">{row.product_notes||'尚未填写产品动作'}</p><button className="market-text-button" disabled={!canSave} onClick={()=>openFollowup(row)}>编辑备注与跟进</button></td>
    </tr>)}</tbody></table></div>:<div className="market-empty"><strong>{records.length?'当前筛选没有匹配记录':'尚无已保存的市场研究记录'}</strong><p>{records.length?'可查看全年生日与历史活动，或打开待核实队列。':'连接本地服务后，可通过“新增线索”保存活动、联名和生日档案。'}</p>{records.length>0&&<button className="market-text-button" onClick={()=>setFilters({...MARKET_FILTERS,window:'all'})}>查看全部档案</button>}</div>}
   </DataComponent>:<div className="market-empty">市场研究来源尚未载入，请刷新页面。</div>}
  </Section>
  <Dialog open={Boolean(editor)} onClose={()=>{if(!saving)setEditor(null);}} expanded title={editor?.mode==='add'?'新增市场研究线索 · 待核实':'产品动作备注与跟进'}>
   {editor&&<form className="market-editor" onSubmit={submitEditor}>
    {editor.mode==='add'?<><p className="market-editor-note">保存后标记为待核实。填入网页链接和摘要不会自动核实网页；日期未知时留空。</p><div className="market-form-grid"><label className="market-field">类型<select value={editor.draft.kind} onChange={event=>changeDraft('kind',event.target.value)}>{['activity','collab','birthday'].map(value=><option key={value} value={value}>{MARKET_KIND_LABELS[value]}</option>)}</select></label><label className="market-field">IP类别<select value={editor.draft.ip_category} onChange={event=>changeDraft('ip_category',event.target.value)}>{['game','anime','donghua','other'].map(value=><option key={value} value={value}>{MARKET_CATEGORY_LABELS[value]}</option>)}</select></label><TextField label="线索标题" value={editor.draft.title} required onChange={value=>changeDraft('title',value)}/><TextField label="IP名称" value={editor.draft.ip_name} required maxLength={120} onChange={value=>changeDraft('ip_name',value)}/><TextField label="角色名称" value={editor.draft.character_name} maxLength={120} onChange={value=>changeDraft('character_name',value)}/><TextField label="品牌名称" value={editor.draft.brand_name} maxLength={120} onChange={value=>changeDraft('brand_name',value)}/><TextField label="对应市场" value={editor.draft.market} maxLength={120} onChange={value=>changeDraft('market',value)}/></div>
     {editor.draft.kind==='birthday'?<><TextField label="每年生日月日 MM-DD（可留空）" value={editor.draft.birthday_month_day} maxLength={5} placeholder="如 10-08" onChange={value=>changeDraft('birthday_month_day',value)}/><small className="market-editor-note">同一IP与角色保留一个生日档案，面向不同市场也不重复建立。</small></>:<><label className="market-field">活动日期精度<select value={editor.draft.date_precision} onChange={event=>setEditor(previous=>({...previous,draft:{...previous.draft,date_precision:event.target.value,start_date:'',end_date:''}}))}><option value="unknown">日期未确认</option><option value="day">精确到日 YYYY-MM-DD</option><option value="month">只确认月份 YYYY-MM</option></select></label>{editor.draft.date_precision!=='unknown'&&<div className="market-form-grid"><TextField label="开始日期" value={editor.draft.start_date} maxLength={10} placeholder={editor.draft.date_precision==='month'?'2026-10':'2026-10-08'} onChange={value=>changeDraft('start_date',value)}/><TextField label="结束日期（可留空）" value={editor.draft.end_date} maxLength={10} placeholder={editor.draft.date_precision==='month'?'2026-11':'2026-10-09'} onChange={value=>changeDraft('end_date',value)}/></div>}</>}
     <div className="market-form-grid"><TextField label="原网站链接" value={editor.draft.source_url} required maxLength={2000} placeholder="https://…" onChange={value=>changeDraft('source_url',value)}/><TextField label="来源名称" value={editor.draft.source_name} required maxLength={180} onChange={value=>changeDraft('source_name',value)}/></div><label className="market-field">事实摘要 *<textarea required rows={3} maxLength={4000} value={editor.draft.evidence_summary} placeholder="写明网页提到的活动、角色或生日线索，待确认的部分请标注" onChange={event=>changeDraft('evidence_summary',event.target.value)}/></label><label className="market-field">热度文字依据<textarea rows={3} maxLength={2000} value={editor.draft.heat_note} placeholder="记录具体榜单、官方活动发布或可核查的讨论依据；没有则留空" onChange={event=>changeDraft('heat_note',event.target.value)}/></label></>:<strong>{editor.record.title}</strong>}
    <NoteFields draft={editor.draft} onChange={changeDraft}/>
    {editorError&&<p className="market-message is-error" role="alert">{editorError}</p>}
    <div className="market-editor-actions"><button type="button" className="market-text-button" disabled={saving} onClick={()=>setEditor(null)}>取消</button>{needsRefresh&&<button type="button" className="market-text-button" disabled={saving||state.loading} onClick={reload}>刷新数据库核对</button>}<button type="submit" className="market-primary" disabled={!canSave}>{saving?'保存中…':'保存到数据库'}</button></div>
   </form>}
  </Dialog>
  {activeSource&&<SourceSidebar key={activeSource.id} component={activeSource} queries={sourceQueries} getSource={queryId=>reviewedMarketSource(sourceQueries,activeSource,queryId)} onClose={()=>setSourceRequest(null)}/>}
 </article>;
}
