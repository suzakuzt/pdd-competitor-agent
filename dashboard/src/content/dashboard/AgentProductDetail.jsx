import React from 'react';
import {DataComponent,Dialog} from '../../data-app-public.jsx';
import {verifiedCardImage} from './verified-image.js';
import {beijing,ID_LABELS,PRECISION_LABELS} from './pdd-model.js';

// Always re-resolve through the current shop and exact original row. No stale object or foreign run survives.
export function productDetailRows(queries,shopId,requested){
 const allowedRuns=new Set((queries.runs?.rows||[]).filter(row=>row.shop_id===shopId).map(row=>row.run_id));
 const originals=new Map((queries.observations?.rows||[]).filter(row=>allowedRuns.has(row.run_id)&&(!row.shop_id||row.shop_id===shopId)).map(row=>[row.observation_id,row]));
 const seen=new Set();return (requested||[]).filter(row=>{if(originals.get(row.observation_id)!==row||seen.has(row.observation_id))return false;seen.add(row.observation_id);return true;});
}

export function AgentProductDetail({id,queries,shopId,rows,assets,onClose,onDrilldown,onAsk,onOpenSource}){
 const reviewed=productDetailRows(queries,shopId,rows),row=reviewed[0],src=row?verifiedCardImage(row,assets):null;
 const runIds=new Set(reviewed.map(item=>item.run_id)),runs=(queries.runs?.rows||[]).filter(run=>run.shop_id===shopId&&runIds.has(run.run_id));
 const openOriginals=()=>{if(!row)return;onClose?.();onDrilldown?.({shop_id:shopId,run_id:row.run_id,observation_ids:reviewed.filter(item=>item.run_id===row.run_id).map(item=>item.observation_id),label:row.title||`原卡 ${row.observation_id}`,source_query:'observations'});};
 return <Dialog open={Boolean(row)} onClose={onClose} title="商品详情" expanded className="agent-detail-dialog">{row&&<DataComponent id={id} queryId="observations" queryIds={['observations','runs']} kind="table" title="商品原卡依据" variant="plain" sourceRows={reviewed} displayRows={reviewed} sourceRowsByQuery={{observations:reviewed,runs}} scopeFilters={[{field:'shop_id',label:'店铺',value:shopId},{field:'run_id',label:'记录轮次',value:[...runIds].join('；')},{field:'observation_id',label:'原卡',value:reviewed.map(item=>item.observation_id).join('、')}]} onOpen={(type,component)=>{if(type==='source')onClose?.();onOpenSource?.(type,component);}} description="保留完整原标题、原展示价、原销量、图片核验与观察时间；不同原卡销量不合计。">
  <div className="agent-product-detail" data-reviewed-rows="true"><div className="agent-detail-photo">{src?<img src={src} alt={row.title||'商品主图'}/>:<span>本地主图待补</span>}</div><div className="agent-detail-information"><h2>{row.title||'名称未记录'}</h2><div className="agent-detail-metrics"><div><small>原展示价</small><strong>{row.price_raw||'未知'}</strong></div><div><small>单卡销量</small><strong>{row.sales_raw||'未知'}</strong></div></div><dl className="agent-detail-facts"><div><dt>原卡</dt><dd>#{row.observation_id} · 采集位置 {row.view_order??'未知'}</dd></div><div><dt>观察时间</dt><dd>{beijing(row.observed_at)} · {PRECISION_LABELS[row.observed_at_precision]||'时间精度未知'}</dd></div><div><dt>商品身份</dt><dd>{ID_LABELS[row.identity_status]||'待核验'}</dd></div><div><dt>图片</dt><dd>{src?'已核验本地主图':'未取得核验主图'}</dd></div></dl><p className="agent-detail-note">销量按原卡保留，不跨卡合计；首次发现不等于实际上架。</p><div className="agent-detail-actions">{onAsk&&<button type="button" onClick={()=>{onClose?.();onAsk(`查看原卡 ${row.observation_id} 的商品来源`,row.observation_id);}}>问 Agent</button>}<button type="button" onClick={openOriginals}>完整档案 ↗</button></div></div></div>
  {reviewed.length>1&&<details className="agent-detail-related"><summary>同组来源原卡 · {reviewed.length} 张</summary><ul>{reviewed.map(item=><li key={item.observation_id}>#{item.observation_id} · {item.price_raw||'价格未知'} · {item.sales_raw||'销量未知'}</li>)}</ul></details>}
 </DataComponent>}</Dialog>;
}
