import {readableText} from './business-presentation.js';
import React,{useMemo,useState} from 'react';
import {DataComponent,SourceSidebar,Tabs,useDataApp} from '../../data-app-public.jsx';
import {warehouseSource} from './warehouse-model.js';
import {verifiedCardImage} from './verified-image.js';
import {ZoomableImage} from './ZoomableImage.jsx';
import {productDisplayName} from './product-display-name.js';
import {dataUpdateTime} from './data-time.js';
import {skuEligible} from './sku-model.js';
import {NEW_CLUE_PERIODS,newProductCluesView,newClueLabel,newCluePresence,currentClueProduct} from './new-product-clues-model.js';
import './new-product-clues.css';

export function NewProductClues({shopId,asOfDate='',products=[],assets,onOpenProduct,onOpenSku}){
 const {queries}=useDataApp(),[period,setPeriod]=useState('today'),[search,setSearch]=useState(''),[page,setPage]=useState(0),[source,setSource]=useState(null);
 const view=useMemo(()=>newProductCluesView(queries,shopId,asOfDate,{period,search,page}),[queries,shopId,asOfDate,period,search,page]);
 if(!view.prepared)return <section className="new-product-clues"><h3>新增商品线索</h3><small>发现记录待生成。</small></section>;
 const change=fn=>value=>{fn(value);setPage(0);setSource(null);};
 const scope=[{field:'shop_id',label:'店铺',value:shopId},{field:'date',label:'监测截至日期',value:asOfDate},{field:'period',label:'发现范围',value:NEW_CLUE_PERIODS[period]},{field:'search',label:'搜索',value:search||'全部'},{field:'newness_basis',label:'新增口径',value:'历史首次发现原卡，包含候选与新旧待核实；不是实际上架日期'}];
 return <section className="new-product-clues">
  <DataComponent id="warehouse-new-product-clues-summary" queryId="warehouse_new_product_clues" sourceRows={view.source} displayRows={view.source} scopeFilters={scope.slice(0,2)} kind="metric" title="新增商品线索" variant="plain" onOpen={(action,component)=>{if(action==='source')setSource(component);}}>
  <details className="new-product-clues-expand">
   <summary><span data-reviewed-rows="true">当日发现 {view.todayCount} · 累计保留 {view.totalCount}</span><small>展开查看</small></summary>
   <DataComponent id="warehouse-new-product-clues" queryId="warehouse_new_product_clues" queryIds={['warehouse_new_product_clues','observations','runs']} sourceRows={view.rows} sourceRowsByQuery={{warehouse_new_product_clues:view.rows,observations:view.observations,runs:view.runs}} displayRows={view.rows} scopeFilters={scope} kind="table" title="已发现原卡" variant="plain" onOpen={(action,component)=>{if(action==='source')setSource(component);}}>
    <div className="new-product-clues-controls"><Tabs id="warehouse-new-clue-period" label="新增线索范围" value={period} variant="pills" items={Object.entries(NEW_CLUE_PERIODS).map(([id,label])=>({id,label}))} onChange={change(setPeriod)}/><label className="pdd-search"><input type="search" aria-label="搜索新增商品线索" value={search} placeholder="搜索标题 / 原卡" onChange={e=>change(setSearch)(e.target.value)}/></label></div>
    <div data-reviewed-rows="true">
     <p className="new-product-clues-note">首次发现就保留；本轮未见仍可在“全部发现”查看。首次发现不代表实际上架。</p>
     <div className="new-product-clues-table-wrap"><table className="new-product-clues-table" aria-label="新增商品线索原卡"><thead><tr><th>图片 / 商品</th><th>首次发现</th><th>首见销量 / 价格</th><th>记录</th></tr></thead><tbody>{view.shown.map(row=>{const image=verifiedCardImage(row,assets),product=currentClueProduct(row,products,shopId);return <tr key={row.clue_id}><td><div className="new-product-clues-product">{image?<ZoomableImage src={image} alt={row.title||'商品图片'} className="new-product-clues-image"/>:<span className="new-product-clues-missing">待补图</span>}<div><span title={row.title||'标题未记录'}>{productDisplayName(row.title)}</span><small>{newClueLabel(row)} · 原卡 #{row.observation_id}</small><small>{newCluePresence(row)}</small></div></div></td><td>{row.first_observed_date}<small>{dataUpdateTime(row.observed_at)}</small></td><td>{row.sales_raw||'销量未显示'}<small>{row.price_raw||'价格未显示'}</small></td><td><div className="new-product-clues-actions"><details><summary>查看原卡</summary><p>{row.title}</p><p>{row.sales_raw||'销量未显示'} · {row.price_raw||'价格未显示'}</p><p>首次记录：{row.first_observed_date}</p><p>原卡 #{row.observation_id}</p>{row.discovery_reason&&<p>{readableText(row.discovery_reason,'首次发现线索，实际新旧待核实。')}</p>}</details>{product?.track_id&&typeof onOpenProduct==='function'&&<button type="button" onClick={()=>onOpenProduct(product)}>查看走势</button>}{product&&skuEligible(product)&&typeof onOpenSku==='function'&&<button type="button" onClick={()=>onOpenSku(product)}>查看 SKU</button>}</div></td></tr>;})}</tbody></table></div>
     {!view.rows.length&&<p className="new-product-clues-note">{search?'没有匹配线索。':period==='today'?'当日没有首次发现线索，可切换“全部发现”查看已保留记录。':'截至该日尚无新增线索；首轮建档存量另见全部商品。'}</p>}
     <div className="pdd-pagination"><span>{view.rows.length} 条线索 · 每页 5 条</span><div><button type="button" disabled={view.currentPage===0} onClick={()=>setPage(view.currentPage-1)}>上一页</button><span>{view.currentPage+1} / {view.maxPage}</span><button type="button" disabled={view.currentPage+1>=view.maxPage} onClick={()=>setPage(view.currentPage+1)}>下一页</button></div></div>
    </div>
   </DataComponent>
  </details>
  </DataComponent>
  {source&&<SourceSidebar key={source.id} component={source} queries={queries} getSource={id=>warehouseSource(queries,source,id)} onClose={()=>setSource(null)}/>}
 </section>;
}
