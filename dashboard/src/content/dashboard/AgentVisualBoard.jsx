import {userMessage} from './business-presentation.js';
import React,{useEffect,useMemo,useState} from 'react';
import {DataComponent,Dialog,SourceSidebar,useDataApp} from '../../data-app-public.jsx';
import {tableShopScope,buildTableView,tableSourceBinding,productTableSource,beijingTime} from './product-tables-model.js';
import {verifiedCardImage} from './verified-image.js';
import {productDisplayName} from './product-display-name.js';
import {salesDistribution,comparisonGroups} from './agent-workspace-model.js';
import {artistDrilldown,artistSourceScope} from './artist-research-model.js';
import {MARKET_FILTERS,filterMarketRecords,marketNextLabel} from './market-research-model.js';
import {AgentProductDetail} from './AgentProductDetail.jsx';
import {AgentCardArt} from './AgentCardArt.jsx';

function VisualCard({group,assets,selected,onSelect,onDetail,onAsk}){
 const row=group.representative,src=verifiedCardImage(row,assets);
 return <article className={`agent-product-card${selected?' is-selected':''}`} data-reviewed-rows="true">
  <button type="button" className="agent-product-image" onClick={()=>onDetail(group)} aria-label={`查看 ${row.title||'商品'} 详情`}>{src?<img src={src} alt={row.title||'商品主图'} loading="lazy" decoding="async"/>:<span className="agent-image-missing">▧<small>主图待补</small></span>}<span className="agent-image-open" aria-hidden="true">↗</span></button>
  <div className="agent-product-info"><h3 title={row.title}>{productDisplayName(row.title)}</h3><div className="agent-product-numbers"><strong>{row.price_raw||'价格未知'}</strong><span>{row.sales_raw||'销量未知'}</span></div><div className="agent-product-actions"><label><input type="checkbox" checked={selected} onChange={()=>onSelect(group.id)}/>对比</label><button type="button" onClick={()=>onAsk(`查看原卡 ${row.observation_id} 的商品来源`,row.observation_id)}>问 Agent ↗</button></div></div>
 </article>;
}

function Comparison({groups,onDetail}){
 return <div className="agent-table-scroll" tabIndex={0} role="region" aria-label="已选商品对比"><table className="agent-compare-table"><thead><tr><th>商品</th><th>原展示价</th><th>单卡精确销量</th><th>来源原卡</th><th>查看</th></tr></thead><tbody>{groups.map(group=><tr key={group.id}><th scope="row" title={group.representative.title}>{productDisplayName(group.representative.title)}</th><td>{group.representative.price_raw||'未知'}</td><td>{group.highestSales===null?'未知':group.highestSales.toLocaleString('zh-CN')+' 件'}</td><td>{group.originalCount} 张</td><td><button type="button" onClick={()=>onDetail(group)}>原卡 ↗</button></td></tr>)}</tbody></table></div>;
}

export function AgentVisualBoard({shopId,view='products',onDrilldown,onAsk,onOpenTools}){
 const {queries}=useDataApp(),[layout,setLayout]=useState('cards'),[search,setSearch]=useState(''),[lane,setLane]=useState('catalog'),[page,setPage]=useState(0),[selected,setSelected]=useState([]),[notice,setNotice]=useState(''),[sourceRequest,setSourceRequest]=useState(null),[detailRequest,setDetailRequest]=useState(null);
 const scope=useMemo(()=>tableShopScope(queries,shopId),[queries,shopId]);
 const table=useMemo(()=>buildTableView(scope,lane,search),[scope,lane,search]);
 const assets=useMemo(()=>new Map((queries.image_assets?.rows||[]).map(row=>[row.sha256,row])),[queries.image_assets]);
 useEffect(()=>{setPage(0);setSelected([]);setSourceRequest(null);setNotice('');},[shopId,lane,search]);
 const size=12,pageCount=Math.max(1,Math.ceil(table.groups.length/size)),current=Math.min(page,pageCount-1),shown=table.groups.slice(current*size,(current+1)*size),compared=comparisonGroups(table.groups,selected),distribution=salesDistribution(table.groups),maxBand=Math.max(1,...distribution.bands.map(band=>band.count));
 const toggle=id=>{setNotice('');setSelected(previous=>{if(previous.includes(id))return previous.filter(item=>item!==id);if(previous.length===4){setNotice('最多对比 4 款；先取消一款再添加。');return previous;}return [...previous,id];});};
 const binding=tableSourceBinding(table);
 const token=`${shopId}:${view}:${lane}:${search}`,activeSource=sourceRequest?.token===token&&sourceRequest.queries===queries?sourceRequest.component:null;
 const openDetail=group=>setDetailRequest({token,queries,groupId:group.id}),activeDetail=detailRequest?.token===token&&detailRequest.queries===queries?table.groups.find(group=>group.id===detailRequest.groupId):null;
 const detailRows=activeDetail?[...activeDetail.originals].sort((a,b)=>Number(b.observation_id===activeDetail.representative.observation_id)-Number(a.observation_id===activeDetail.representative.observation_id)):[];
 const openSource=(type,component)=>{if(type==='source')setSourceRequest({token,queries,component});};
 const displayTitle=view==='history'?'变化商品':view==='profit'?'选品画布':view==='portfolio'?'竞品商品':'商品画布';
 return <section className="agent-visual-board" aria-label="商品图片与图表">
  <div className="agent-board-heading"><h2>{displayTitle}</h2><button type="button" className="agent-text-action" onClick={onOpenTools}>全部工具 ↗</button></div>
  <div className="agent-board-toolbar"><div className="agent-view-switch" role="group" aria-label="商品显示方式">{[['cards','▧ 图片'],['table','☷ 清单'],['chart','▥ 图表']].map(([value,label])=><button key={value} type="button" aria-pressed={layout===value} onClick={()=>setLayout(value)}>{label}</button>)}</div><select aria-label="商品记录范围" value={lane} onChange={event=>setLane(event.target.value)}><option value="catalog">{table.catalogComplete?'完整参考轮':'已采集范围'}</option><option value="hot">热销参考</option><option value="new_watch">首次发现</option></select><input aria-label="搜索商品画布" type="search" value={search} onChange={event=>setSearch(event.target.value)} placeholder="搜索商品名称 / 原卡编号"/></div>
  <DataComponent id={`agent-visual-${view}`} {...binding} title="商品视觉档案" kind={layout==='chart'?'chart':'table'} variant="plain" onOpen={(type,component)=>{if(type==='source')setSourceRequest({token,queries,component});}} description="同店同轮同标题且同图仅折叠展示；完整参考轮和部分轮区别保留。销量分布按展示组最高单卡精确销量分箱，未知另列；不计算合计销量。图片只使用核验过的本地资产。">
   <div data-reviewed-rows="true"><div className="agent-board-caption"><span>{table.groups.length} 组 · {table.originals.length} 张原卡</span><span>{lane==='catalog'?(table.catalogComplete?'完整参考':'部分采集'):'独立记录'}</span></div>
   {table.groups.length?layout==='cards'?<div className="agent-product-grid">{shown.map(group=><VisualCard key={group.id} group={group} assets={assets} selected={selected.includes(group.id)} onSelect={toggle} onDetail={openDetail} onAsk={onAsk}/>)}</div>:layout==='table'?<Comparison groups={shown} onDetail={openDetail}/>:<div className="agent-distribution"><div className="agent-distribution-summary"><span>单卡销量分布</span><strong>{table.groups.length}</strong><small>个商品展示组</small><p>{distribution.unknown} 组销量口径未知</p></div><div className="agent-distribution-bars">{distribution.bands.map(band=><div className="agent-bar-row" key={band.label}><span>{band.label}</span><div className="agent-bar-track"><i style={{width:`${band.count/maxBand*100}%`}}/></div><b>{band.count} 组</b></div>)}</div></div>:<div className="agent-board-empty"><span aria-hidden="true">▧</span><strong>{search?'没有匹配的商品记录':'这个范围暂没有商品记录'}</strong><p>切换记录范围，或打开模式工具查看采集与基线依据。</p></div>}
   {layout!=='chart'&&table.groups.length>0&&<div className="agent-board-pagination"><span>第 {current+1} / {pageCount} 页</span><div><button type="button" disabled={current===0} onClick={()=>setPage(current-1)}>上一页</button><button type="button" disabled={current+1>=pageCount} onClick={()=>setPage(current+1)}>下一页</button></div></div>}
   <details className="agent-board-method"><summary>数据说明</summary><p>单卡销量分别保留；首次发现不等于实际上架。完整来源与全部页记录可从来源面板查看。</p><p>记录时间：{beijingTime(scope.shop?.reference_observed_to||scope.shop?.latest_observed_to)}</p></details>
   {compared.length>0&&<div className="agent-comparison-dock"><div><strong>已选 {compared.length} / 4 款</strong><button type="button" onClick={()=>setSelected([])}>清空</button></div><Comparison groups={compared} onDetail={openDetail}/></div>}
   {notice&&<p role="status">{notice}</p>}</div>
  </DataComponent>
  <AgentProductDetail id={`agent-product-detail-${view}`} queries={queries} shopId={shopId} rows={detailRows} assets={assets} onClose={()=>setDetailRequest(null)} onDrilldown={onDrilldown} onAsk={onAsk} onOpenSource={openSource}/>
  {activeSource&&<SourceSidebar component={activeSource} queries={queries} getSource={queryId=>productTableSource(queries,activeSource,queryId)} onClose={()=>setSourceRequest(null)}/>}
 </section>;
}

export function AgentInsightBoard({view,shopId,onDrilldown,onOpenTools}){
 const {queries,snapshot}=useDataApp(),[sourceRequest,setSourceRequest]=useState(null),[detailRequest,setDetailRequest]=useState(null);
 useEffect(()=>setSourceRequest(null),[view,shopId]);
 const queryId=view==='artists'?'artist_watchlist':view==='heat'?'artist_heat_people':'market_research_records';
 const all=queries[queryId]?.rows||[],scoped=view==='artists'?all.filter(row=>row.shop_id===shopId):all;
 const asOf=queries.market_research_summary?.rows?.[0]?.as_of_date;
 const marketRows=view==='research'&&asOf?filterMarketRecords(scoped,{...MARKET_FILTERS,window:'all'},asOf):scoped;
 const shown=marketRows.slice(0,8),filters=[{field:view==='artists'?'shop_id':'scope',label:'研究范围',value:view==='artists'?shopId:'跨店公开研究；不继承商品轮次'}];
 const token=`${view}:${shopId}`,activeSource=sourceRequest?.token===token&&sourceRequest.queries===queries?sourceRequest.component:null;
 const activeDetailOriginal=detailRequest?.token===token&&detailRequest.queries===queries&&scoped.includes(detailRequest.row)?detailRequest.row:null;
 const activeDetail=activeDetailOriginal?(view==='research'?marketRows.find(row=>row.record_id===activeDetailOriginal.record_id):activeDetailOriginal):null;
 const assets=new Map((queries.image_assets?.rows||[]).map(row=>[row.sha256,row]));
 const artistEvidence=view==='artists'?artistSourceScope(queries,shopId,scoped):null;
 const associated=row=>artistEvidence?.observations.filter(card=>card.run_id===row.run_id&&(row.observation_ids||[]).includes(card.observation_id))||[];
 const cover=row=>associated(row).map(card=>({card,src:verifiedCardImage(card,assets)})).find(item=>item.src);
 const usedAssets=artistEvidence?(queries.image_assets?.rows||[]).filter(asset=>artistEvidence.observations.some(card=>card.asset_sha256===asset.sha256&&verifiedCardImage(card,assets))):[];
 const sourceProps=artistEvidence?{queryIds:[queryId,'observations','runs','image_assets'],sourceRowsByQuery:{[queryId]:scoped,observations:artistEvidence.observations,runs:artistEvidence.runs,image_assets:usedAssets}}:{};
 const title=row=>view==='artists'?row.artist_name:view==='heat'?row.name:row.title||row.ip_name;
 const verification=row=>row.verification==='verified'?'已核实':row.verification==='conflicting'?'来源冲突':'待核实';
 const showDetail=row=>setDetailRequest({token,queries,row:view==='research'?scoped.find(original=>original.record_id===row.record_id):row});
 const safeLink=value=>{try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password&&!/[\u0000-\u0020\u007f]/u.test(value)?url.href:null;}catch{return null;}};
 const open=(type,component)=>{if(type==='source'){setDetailRequest(null);setSourceRequest({token,queries,component});}};
 return <section className="agent-visual-board agent-insight-board"><div className="agent-board-heading"><h2>{view==='artists'?'人物灵感':view==='heat'?'作品线索':'灵感日历'}</h2><button type="button" className="agent-text-action" onClick={onOpenTools}>研究工具 ↗</button></div>
  <DataComponent id={`agent-insight-${view}`} queryId={queryId} {...sourceProps} kind="table" title={view==='research'?'研究日历快照':'研究线索快照'} sourceRows={scoped} displayRows={scoped} scopeFilters={filters} variant="plain" onOpen={open} description="只展示已审阅快照的独立原行。人物封面为同店同轮关联商品图，其余封面为装饰插画。人物卡数不相加为销量；作品排名不代表艺人排名。未核实日期和来源不补造，实时编辑请打开研究工具。">
   <div data-reviewed-rows="true"><p className="agent-board-caption">{scoped.length} 条线索 · 已存快照</p>
   <div className="agent-insight-grid">{shown.map((row,index)=>{const preview=cover(row),identity=row.record_id||row.person_id||row.artist_id||index;return <article className={`agent-insight-card agent-cover-card agent-insight-${view}`} key={identity}>
    <button type="button" className="agent-insight-cover" aria-label={`查看 ${title(row)||'线索'} 详情`} onClick={()=>showDetail(row)}>{preview?<img src={preview.src} alt={`${title(row)}的关联商品图`} loading="lazy"/>:<AgentCardArt kind={view==='research'?row.kind:view} identity={identity}/>}<span className="agent-cover-kind">{preview?'关联商品图':view==='research'?(row.kind==='birthday'?'生日':row.kind==='collab'?'联名':'活动'):'线索插画'}</span><span className="agent-image-open" aria-hidden="true">↗</span>{view==='research'&&<strong className="agent-cover-date">{asOf?marketNextLabel(row):'日期待核对'}</strong>}</button>
    <div className="agent-insight-brief"><h3 title={title(row)}>{title(row)||'名称待补'}</h3><div>{view==='artists'?<span>{row.reference_card_count??'未知'} 张关联原卡</span>:view==='heat'?<span title={(row.associated_works||[])[0]?.title}>{(row.associated_works||[])[0]?.title||'作品待补'}</span>:<span className={`agent-verification is-${row.verification}`}>{verification(row)}</span>}<button type="button" aria-label={`打开 ${title(row)||'线索'} 详情`} onClick={()=>showDetail(row)}>详情 ↗</button></div></div>
    </article>;})}</div>{!shown.length&&<div className="agent-board-empty"><span aria-hidden="true">✧</span><strong>暂无线索</strong><button type="button" onClick={onOpenTools}>打开研究工具</button></div>}
   {scoped.length>8&&<button type="button" className="agent-text-action" onClick={onOpenTools}>查看全部 {scoped.length} 条线索 ↗</button>}</div>
  </DataComponent>
  <Dialog open={Boolean(activeDetail)} onClose={()=>setDetailRequest(null)} title="灵感详情" expanded className="agent-detail-dialog">{activeDetail&&<DataComponent id={`agent-insight-detail-${view}`} queryId={queryId} {...(artistEvidence?{...sourceProps,sourceRowsByQuery:{...sourceProps.sourceRowsByQuery,[queryId]:[activeDetailOriginal]}}:{})} kind="table" title="线索与来源" sourceRows={[activeDetailOriginal]} displayRows={[activeDetailOriginal]} scopeFilters={filters} variant="plain" onOpen={open} description="完整线索来自已存快照；请通过研究工具核对实时状态和执行跟进。装饰封面不是人物或活动照片。">
   <div className="agent-insight-detail" data-reviewed-rows="true"><h2>{title(activeDetail)}</h2><p className="agent-detail-note">快照 {beijingTime(snapshot?.generatedAt)}</p>
    {view==='artists'?<><p>{activeDetail.reference_card_count??'未知'} 张参考轮提及卡 · 标题线索，活动待核实</p><div className="agent-detail-associations">{associated(activeDetail).slice(0,4).map(card=>{const src=verifiedCardImage(card,assets);return src?<img key={card.observation_id} src={src} alt={`关联商品：${card.title}`}/>:null;})}</div><p>{activeDetail.identity_note||'人物身份待核验'}</p><ul>{(activeDetail.title_event_clues||[]).map((clue,i)=><li key={i}>{clue.label} · {clue.count} 卡</li>)}</ul>{(activeDetail.sources||[]).map((source,i)=>safeLink(source.url)?<p key={i}><a href={safeLink(source.url)} target="_blank" rel="noopener noreferrer">{source.label||'公开来源'} ↗</a><small>{userMessage(source.verification,({verified:'入口已核验',pending:'入口待核验',unverified:'入口待核验'})[source.verification]||'入口状态待核验')}</small></p>:null)}<button type="button" disabled={!activeDetail.run_id||!activeDetail.observation_ids?.length} onClick={()=>{setDetailRequest(null);onDrilldown?.(artistDrilldown(activeDetail));}}>关联商品 ↗</button></>:view==='heat'?<><p>{activeDetail.identity_brief||'来源仅提供姓名，身份待核验。'}</p><p className="agent-detail-note">公开作品排名，不能作为人物排名或人物热度。</p>{(activeDetail.associated_works||[]).map((work,i)=><div className="agent-detail-work" key={i}><h3>#{work.rank??'未知'} · {work.title||'作品待补'}</h3><p>{work.metric_label||'指标待补'} · {work.value_raw??'未知'}</p><p>{beijingTime(work.captured_at)} · {work.full_board_complete?'完整榜单':'可见部分榜单'}</p>{safeLink(work.work_url)&&<a href={safeLink(work.work_url)} target="_blank" rel="noopener noreferrer">作品来源 ↗</a>}</div>)}</>:<><span className={`agent-verification is-${activeDetail.verification}`}>{verification(activeDetail)}</span><dl className="agent-detail-facts"><div><dt>关联</dt><dd>{[activeDetail.ip_name,activeDetail.character_name,activeDetail.brand_name].filter(Boolean).join(' · ')||'未知'}</dd></div><div><dt>日期</dt><dd>{asOf?marketNextLabel(activeDetail):'待核对'}</dd></div><div><dt>准备日</dt><dd>{activeDetail.preparation_date||'尚未确定'}</dd></div><div><dt>活动期间</dt><dd>{activeDetail.start_date||'未知'} 至 {activeDetail.end_date||'未知'}</dd></div></dl><p>{activeDetail.evidence_summary||'来源依据待补'}</p><p>{activeDetail.product_notes||activeDetail.heat_note||'跟进建议待补'}</p>{safeLink(activeDetail.source_url)&&<a href={safeLink(activeDetail.source_url)} target="_blank" rel="noopener noreferrer">{activeDetail.source_name||'原始来源'} ↗</a>}</>}
    <div className="agent-detail-actions"><button type="button" onClick={()=>{setDetailRequest(null);onOpenTools?.();}}>打开研究工具 ↗</button></div>
   </div></DataComponent>}</Dialog>
  {activeSource&&<SourceSidebar component={activeSource} queries={queries} getSource={id=>productTableSource(queries,activeSource,id)} onClose={()=>setSourceRequest(null)}/>}
 </section>;
}
