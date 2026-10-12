import React,{useMemo,useState} from 'react';
import {DataComponent,EvidenceChart} from '../../data-app-public.jsx';
import {marketClassificationView} from './agent-market-report-model.js';

const count=value=>typeof value==='number'&&Number.isFinite(value)?value.toLocaleString('zh-CN'):'待核对';
const share=value=>typeof value==='number'&&Number.isFinite(value)?`${(value*100).toFixed(1)}%`:'待核对';
const LABELS={ip:{title:'商品所属动漫/游戏',unknown:'作品暂未识别',multi:'标题包含多个作品',detail:'按当前标题作品词表匹配。未匹配可能是词表未覆盖这种表达，需要核对原题与原图，不代表商品不属于二次元。'},form:{title:'商品类型',unknown:'商品类型待识别',multi:'标题包含多种商品类型',detail:'按当前标题类型词表识别徽章、立牌、挂件等。未覆盖表达需核对原题与原图；多类型标题单独核对，不硬拆成独立SKU。'},style:{title:'商品标题中的风格关键词',unknown:'风格词暂未识别',detail:'可爱、治愈、国风等按当前标题词表匹配，并非图片风格识别或客户偏好调查。未覆盖表达需核对原题与原图，同一原卡可匹配多个词。'}};

function CategoryDistribution({dimension,data,evidence}){
 const [selected,setSelected]=useState({data:null,page:0}),page=selected.data===data?selected.page:0,size=12,pages=Math.max(1,Math.ceil(data.knownRows.length/size)),rows=data.knownRows.slice(page*size,(page+1)*size),labels=LABELS[dimension];
 return <div className="agent-market-classification-chart">
  {rows.length?<EvidenceChart {...evidence} id={`agent-market-${dimension}`} queryId="observations" queryIds={['observations','runs']} title={labels.title} rows={rows} displayRows={rows} variant="plain" height={Math.max(270,rows.length*29+60)} spec={{type:'horizontalBar',x:'label',y:'listing_count',stackable:false,valueDecimals:0,showValues:true,legend:{labels:{listing_count:'原卡记录数'}}}} description={labels.detail}>
   <div className="agent-market-category-table agent-market-classification-labels" data-reviewed-rows="true"><table><thead><tr><th>完整{dimension==='ip'?'作品名称':dimension==='form'?'商品类型':'关键词'}</th><th>原卡记录</th><th>占全部原卡</th></tr></thead><tbody>{rows.map(row=><tr key={row.key}><th scope="row">{row.label}</th><td>{count(row.listing_count)}</td><td>{share(data.total>0?row.listing_count/data.total:null)}</td></tr>)}</tbody></table></div>
  </EvidenceChart>:<div className="agent-market-empty"><h4>{labels.title}</h4><p>当前标题词表尚未匹配明确分类，待核对覆盖见下方。</p></div>}
  {pages>1&&<div className="agent-market-pagination"><small>完整名称同步显示 · 第 {page+1}/{pages} 页 · 共 {data.knownRows.length} 个明确分类</small><button type="button" disabled={!page} onClick={()=>setSelected({data,page:page-1})}>上一页</button><button type="button" disabled={page+1>=pages} onClick={()=>setSelected({data,page:page+1})}>下一页</button></div>}
 </div>;
}

function ClassificationCoverage({dimension,data,evidence}){
 const labels=LABELS[dimension];
 return <DataComponent {...evidence} id={`agent-market-${dimension}-coverage`} queryId="observations" queryIds={['observations','runs']} kind="custom" title={`${labels.title} · 识别覆盖与待核对`} variant="plain" displayRows={data.reviewRows} description={labels.detail}>
  <div className="agent-market-classification-coverage agent-market-classification-counts" data-reviewed-rows="true"><div><strong>{count(data.identifiedCount)}</strong><span>{dimension==='style'?'匹配至少一个风格词的原卡':'明确匹配单一分类的原卡'} · {share(data.identifiedShare)}</span></div><div><strong>{count(data.unknownCount)}</strong><span>{labels.unknown} · {share(data.unknownShare)}</span></div>{!data.overlapping&&<div><strong>{count(data.multiCount)}</strong><span>{labels.multi} · {share(data.multiShare)}</span></div>}</div>
  <p className="agent-market-note">{data.overlapping?`全部 ${count(data.total)} 张原卡 = 匹配风格词 ${count(data.identifiedCount)} + 未匹配风格词 ${count(data.unknownCount)}。关键词命中共 ${count(data.knownCount)} 次，同一张可命中多个词，因此不能把各词数量相加当成商品总数。`:`全部 ${count(data.total)} 张原卡 = 单一明确分类 ${count(data.identifiedCount)} + 未识别 ${count(data.unknownCount)} + 多分类待核对 ${count(data.multiCount)}。待核对项保留原始记录，不混入已识别分类排行。`}</p>
  {!data.reconciled&&<p className="agent-market-warning">分类统计与总体依据暂未对齐，请先核对来源；缺值没有补成零。</p>}
 </DataComponent>;
}

export function AgentMarketClassification({view,evidence}){
 const dimensions=useMemo(()=>['ip','form','style'].map(dimension=>({dimension,data:marketClassificationView(view,dimension)})),[view]);
 return <section className="agent-market-section"><h3>作品、商品类型与标题风格</h3><p className="agent-market-note">先看当前标题词表匹配的分类分布；未匹配或多分类标题另列覆盖说明。数量是原卡陈列记录，不能视作实际订单或整个市场的份额。</p><div className="agent-market-classification-grid">{dimensions.map(({dimension,data})=>data?<article key={dimension} className="agent-market-classification-panel"><p className="agent-market-note">{LABELS[dimension].detail}</p><CategoryDistribution dimension={dimension} data={data} evidence={evidence}/><ClassificationCoverage dimension={dimension} data={data} evidence={evidence}/></article>:null)}</div></section>;
}
