import React,{useMemo,useState} from 'react';
import {DataComponent,Dropdown,SourceSidebar,Tabs,useDataApp} from '../../data-app-public.jsx';
import {warehouseSource} from './warehouse-model.js';
import {productDisplayName} from './product-display-name.js';
import {NEXTDAY_CHANNELS,NEXTDAY_MODES,nextdayNumber,nextdayValidationView} from './nextday-validation-model.js';
import {ZoomableImage} from './ZoomableImage.jsx';
import './nextday-validation.css';

export function NextDayValidationPanel({shopId,asOfDate='',onOpenProduct}){
 const {queries}=useDataApp(),[choice,setChoice]=useState(null),[source,setSource]=useState(null),[limit,setLimit]=useState(6);
 const scope=`${shopId}:${asOfDate}`,requested=choice?.scope===scope?choice:null;
 const view=useMemo(()=>nextdayValidationView(queries,shopId,asOfDate,requested?.mode,requested?.channel),[queries,shopId,asOfDate,requested]);
 if(!view.available)return <section className="nextday-validation"><h3>前两日预测 · 第三日对照</h3><p className="nextday-note">本轮次日对照资料尚未生成。</p></section>;
 const change=(mode,channel='')=>{setChoice({scope,mode,channel});setSource(null);setLimit(6);};
 const sourceScope=`${scope}:${view.batchKey}`,activeSource=source?.scope===sourceScope?source.component:null;
 const filters=[{field:'shop_id',label:'店铺',value:shopId},{field:'as_of_date',label:'截至日期',value:view.date},{field:'mode',label:'记录方式',value:NEXTDAY_MODES[view.mode]},{field:'evidence_channel',label:'对应依据',value:NEXTDAY_CHANNELS[view.channel]}];
 return <section className="nextday-validation">
  <DataComponent id="nextday-prediction-validation" queryId="trend_nextday_predictions" queryIds={view.queryIds} sourceRows={view.sourceRowsByQuery.trend_nextday_predictions} sourceRowsByQuery={view.sourceRowsByQuery} displayRows={view.cards.map(card=>({...card.prediction,predicted_rate24:card.predictedRate24,evaluation_state:card.state,actual_rate24:card.state==='evaluated'?card.validation.actual_rate24:null,absolute_error_rate24:card.state==='evaluated'?card.validation.absolute_error_rate24:null}))} scopeFilters={filters} title="前两日预测 · 第三日对照" kind="table" variant="plain" headerControls={<><Dropdown label="记录方式" showLabel value={view.mode} choices={Object.keys(NEXTDAY_MODES)} choiceLabels={NEXTDAY_MODES} onChange={value=>change(value)}/><Tabs id="nextday-evidence-channel" label="次日对照依据" value={view.channel} variant="pills" items={Object.entries(NEXTDAY_CHANNELS).map(([id,label])=>({id,label}))} onChange={value=>change(view.mode,value)}/></>} onOpen={(action,component)=>{if(action==='source')setSource({scope:sourceScope,component});}}>
   <div data-reviewed-rows="true">
    <div className="nextday-heading"><strong>{NEXTDAY_MODES[view.mode]} · 已对照 {view.evaluatedCount} · 待验证 {view.waitingCount} · 资料不足 {view.unknownCount}</strong><small>截至 {view.date||'待定'}</small></div>
    <p className="nextday-note">可比覆盖 {view.evaluatedCount} / {view.eligiblePredictionCount}（{view.coverage==null?'—':`${nextdayNumber(view.coverage*100)}%`}） · 平均绝对误差 {nextdayNumber(view.meanAbsoluteErrorRate24)} 件/24h。未知结果保留在合格预测分母中；这是数值误差，不是准确率。</p>
    <p className="nextday-note">{view.mode==='historical_replay'?'历史回放：用前两日资料重算，与第三日记录对照；当时未提前冻结，主图为当前已保存图片。':'提前冻结：保留第二日预测，第三日资料到齐后自动更新对照。'}{view.channel==='provisional'?' 同图线索仍待核实商品身份。':''}{view.mode==='historical_replay'&&view.prospectiveWaitingCount>0?` 另有 ${view.prospectiveWaitingCount} 条提前冻结预测等待下一日验证。`:''}</p>
    <div className="nextday-table-wrap"><table className="nextday-table" aria-label="前两日预测与第三日实际对照"><thead><tr><th>图片 / 第二日原卡</th><th>基准日 → 验证日</th><th>预测24h增量</th><th>实际24h增量</th><th>绝对误差</th><th>状态 / 依据</th></tr></thead><tbody>{view.cards.slice(0,limit).map(card=>{
     const {prediction,validation,product}=card,evaluated=card.state==='evaluated';
     return <tr key={prediction.prediction_id}><td><div className="nextday-product">{card.image?<ZoomableImage src={card.image} alt={prediction.title||'第二日原卡主图'} className="nextday-image"/>:<span className="nextday-image-missing">主图待核验</span>}<div><span title={prediction.title}>{productDisplayName(prediction.title||'商品原卡')}</span><small>第二日原卡 #{prediction.origin_observation_id}</small></div></div></td><td>{prediction.origin_date}<small>→ {prediction.target_date}</small></td><td>{nextdayNumber(card.predictedRate24)}</td><td>{evaluated?nextdayNumber(validation.actual_rate24):'—'}</td><td>{evaluated?nextdayNumber(validation.absolute_error_rate24):'—'}</td><td><span>{card.label}</span>{evaluated&&validation.validation_recorded===false&&<small>当前只读对照，尚未留存结果</small>}<details><summary>两日依据</summary><p>{prediction.evidence_dates?.join(' → ')||prediction.origin_date} · 前段折算24h {nextdayNumber(prediction.training_interval?.rate24)} 件</p><p>前段读取间隔 {nextdayNumber(prediction.training_interval?.interval_hours)} 小时；展示差值 {nextdayNumber(prediction.training_interval?.display_delta)} 件。</p>{evaluated&&<p>验证段读取间隔 {nextdayNumber(validation.actual_interval_hours)} 小时；展示差值 {nextdayNumber(validation.actual_display_delta)} 件。</p>}<p>{NEXTDAY_MODES[prediction.mode]} · 预测依据：{NEXTDAY_CHANNELS[prediction.prediction_evidence_channel||prediction.evidence_channel||'unknown']}{card.channel!==prediction.evidence_channel?` · 对照依据：${NEXTDAY_CHANNELS[card.channel]}`:''}</p></details><button type="button" disabled={typeof onOpenProduct!=='function'||!product} onClick={()=>product&&onOpenProduct?.(product)}>查看走势</button></td></tr>;
    })}</tbody></table></div>
    {!view.cards.length&&<p className="nextday-empty">当前范围尚无两日预测记录，等待连续完整采集和可比较的商品来源。</p>}
    {view.conflictCount>0&&<p className="nextday-note">{view.conflictCount} 条重复预测记录待核验，暂不参与展示数值。</p>}
    {view.cards.length>limit&&<button type="button" className="nextday-more" onClick={()=>setLimit(value=>value+6)}>查看更多 · 还有 {view.cards.length-limit} 个</button>}
    <p className="nextday-note">只用两次读取形成的增量作初步基线；实际值按读取间隔折算24小时，单位为件。绝对误差是预测与实际的差额，不代表模型准确率或成功概率。</p>
   </div>
  </DataComponent>
  {activeSource&&<SourceSidebar key={sourceScope} component={activeSource} queries={queries} getSource={id=>warehouseSource(queries,activeSource,id)} onClose={()=>setSource(null)}/>}
 </section>;
}
