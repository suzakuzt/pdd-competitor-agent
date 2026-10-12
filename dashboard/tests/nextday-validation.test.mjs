import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as model from '../src/content/dashboard/nextday-validation-model.js';
import * as displayNames from '../src/content/dashboard/product-display-name.js';
import {warehouseSource} from '../src/content/dashboard/warehouse-model.js';

const project=path.resolve(import.meta.dirname,'../..'),plugin=path.join(project,'runtime/data-analytics/1.0.11');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(plugin,'scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const guard=await import(pathToFileURL(path.join(plugin,'templates/data-app/base/src/source-provenance.js')));
const compiled=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/NextDayValidationPanel.jsx'),'utf8'),{commonjs:true});
const query=rows=>({rows,source:{label:'SYNTHETIC ONLY',tables:['synthetic_nextday']},methods:[]});
const sha='a'.repeat(64),day1='2026-10-05',day2='2026-10-06',day3='2026-10-07';
const asset={sha256:sha,data_url:`/__pdd_image/${sha}`,integrity_status:'verified_local'};
const seed=(id=1,changes={})=>({prediction_id:`synthetic-${id}`,shop_id:'A',mode:'historical_replay',prediction_state:'historical_replay',
 origin_date:day2,target_date:day3,evidence_channel:'provisional',title:`SYNTHETIC 商品 ${id}`,view_order:id,
 origin_run_id:'a-d2',origin_observation_id:id,origin_snapshot_sha256:'2'.repeat(64),baseline_run_id:'a-d1',baseline_observation_id:100+id,baseline_snapshot_sha256:'1'.repeat(64),
 asset_sha256:sha,image_content_status:'verified_local',sales_raw:'已拼20件',yipin_value:20,
 predicted_rate24:4,forecast_increment_1d:4,input_cutoff:`${day2}T02:00:00Z`,frozen_at:null,evidence_dates:[day1,day2],
 training_interval:{display_delta:4,interval_hours:24,rate24:4,from_time:`${day1}T02:00:00Z`,to_time:`${day2}T02:00:00Z`},...changes});
const outcome=(prediction,changes={})=>({...prediction,evaluation_state:'evaluated',actual_rate24:6,error_rate24:2,absolute_error_rate24:2,
 actual_run_id:'a-d3',actual_observation_id:200+prediction.origin_observation_id,actual_snapshot_sha256:'3'.repeat(64),actual_date:day3,
 actual_observed_at:`${day3}T02:00:00Z`,actual_imported_at:`${day3}T02:05:00Z`,outcome_available_at:`${day3}T02:05:00Z`,
 actual_interval_hours:24,actual_display_delta:6,expected_actual_interval_delta:4,reason_label:'已对照',...changes});
const predictions=[seed(),seed(2,{evidence_channel:'confirmed'}),seed(3,{mode:'prospective',prediction_state:'frozen',frozen_at:`${day2}T03:00:00Z`})];
const validations=[outcome(predictions[0]),outcome(predictions[1],{evaluation_state:'unknown',actual_rate24:null,error_rate24:null,absolute_error_rate24:null,actual_run_id:null,actual_observation_id:null,actual_snapshot_sha256:null,actual_observed_at:null,actual_imported_at:null,outcome_available_at:null,comparison_as_of:`${day3}T03:00:00Z`,reason_label:'未来商品无法配对'})];
const observations=predictions.flatMap(p=>[
 {shop_id:'A',run_id:p.baseline_run_id,observation_id:p.baseline_observation_id,title:p.title},
 {shop_id:'A',run_id:p.origin_run_id,observation_id:p.origin_observation_id,title:p.title},
 {shop_id:'A',run_id:'a-d3',observation_id:200+p.origin_observation_id,title:p.title},
]);
const runs=[1,2,3].map(n=>({shop_id:'A',run_id:`a-d${n}`,snapshot_sha256:String(n).repeat(64)}));
const summaries=Object.keys(model.NEXTDAY_MODES).flatMap(mode=>Object.keys(model.NEXTDAY_CHANNELS).map(evidence_channel=>({shop_id:'A',mode,evidence_channel,as_of_date:day3,prediction_count:1})));
const base={trend_nextday_predictions:query(predictions),trend_nextday_validation:query(validations),trend_nextday_summary:query(summaries),observations:query(observations),runs:query(runs),image_assets:query([asset]),warehouse_focus_items:query([])};
const view=(overrides={},date=day3,mode='',channel='')=>model.nextdayValidationView({...base,...overrides},'A',date,mode,channel);
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');

function harness(overrides={},initialProps={}){
 const queries={...base,...overrides},states=[],opened=[];let cursor=0,props={shopId:'A',asOfDate:day3,onOpenProduct:row=>opened.push(row),...initialProps};
 const react={useMemo:fn=>fn(),useState(initial){const index=cursor++;if(!(index in states))states[index]=initial;return [states[index],value=>{states[index]=typeof value==='function'?value(states[index]):value;}];}};
 const jsx=(type,props)=>({type,props}),shared=new Proxy({useDataApp:()=>({queries})},{get:(obj,key)=>obj[key]??key});
 const context={exports:{},module:{exports:{}},require:id=>{
  if(id==='react')return {__esModule:true,default:react,...react};if(id==='react/jsx-runtime')return {jsx,jsxs:jsx};
  if(id==='../../data-app-public.jsx')return shared;if(id.endsWith('nextday-validation-model.js'))return model;
  if(id.endsWith('product-display-name.js'))return displayNames;if(id.endsWith('warehouse-model.js'))return {warehouseSource};
  if(id.endsWith('ZoomableImage.jsx'))return {ZoomableImage:'ZoomableImage'};return {};
 }};context.module.exports=context.exports;vm.runInNewContext(compiled,context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(value=>collect(value,nodes));if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {queries,opened,render(nextProps={}){props={...props,...nextProps};cursor=0;const nodes=[];collect(context.exports.NextDayValidationPanel(props),nodes);return nodes;}};
}
const panel=nodes=>nodes.find(node=>node.props?.id==='nextday-prediction-validation');
const control=(nodes,name)=>nodes.find(node=>node.type===name)||panel(nodes)?.props.headerControls?.props.children?.find(node=>node.type===name);

test('retains the D2 frozen pool when cards disappear from the D3 catalogue',()=>{
 const before=JSON.stringify(base),result=view({},day3,'historical_replay','confirmed');
 assert.equal(result.cards.length,1);assert.equal(result.cards[0].prediction,predictions[1]);assert.equal(result.cards[0].product,null);
 assert.equal(result.cards[0].state,'unknown');assert.match(result.cards[0].label,/无法配对/);assert.equal(result.cards[0].image,asset.data_url);
 assert.equal(JSON.stringify(base),before);
});

test('chooses a populated evaluated mode and keeps evidence channels and modes independent',()=>{
 assert.equal(view().mode,'historical_replay');assert.equal(view().channel,'provisional');
 const replay=view({},day3,'historical_replay','provisional');assert.equal(replay.evaluatedCount,1);assert.equal(replay.cards[0].validation,validations[0]);
 const prospective=view({},day3,'prospective','provisional');assert.equal(prospective.cards.length,1);assert.equal(prospective.waitingCount,1);assert.equal(prospective.evaluatedCount,0);
 const foreign=seed(50,{shop_id:'B'});assert.equal(view({trend_nextday_predictions:query([foreign,...predictions])}).cards.length,1);
});

test('filtered coverage retains unknown eligible seeds and MAE keeps zero without mixing channels or modes',()=>{
 const known=seed(10),unknown=seed(11),excluded=seed(12,{prediction_state:'insufficient_data'}),otherChannel=seed(13,{evidence_channel:'confirmed'}),otherMode=seed(14,{mode:'prospective',prediction_state:'frozen',frozen_at:`${day2}T03:00:00Z`});
 const unknownResult=outcome(unknown,{evaluation_state:'unknown',actual_rate24:null,error_rate24:null,absolute_error_rate24:null,actual_run_id:null,actual_observation_id:null,actual_snapshot_sha256:null,actual_observed_at:null,actual_imported_at:null,outcome_available_at:null,comparison_as_of:`${day3}T03:00:00Z`});
 const scoped={trend_nextday_predictions:query([known,unknown,excluded,otherChannel,otherMode]),trend_nextday_validation:query([outcome(known,{actual_rate24:4,error_rate24:0,absolute_error_rate24:0}),unknownResult,outcome(otherChannel,{actual_rate24:104,error_rate24:100,absolute_error_rate24:100}),outcome(otherMode,{actual_rate24:204,error_rate24:200,absolute_error_rate24:200})])};
 const result=view(scoped,day3,'historical_replay','provisional');assert.equal(result.eligiblePredictionCount,2);assert.equal(result.evaluatedCount,1);assert.equal(result.coverage,0.5);assert.equal(result.meanAbsoluteErrorRate24,0);
 assert.equal(view(scoped,day3,'historical_replay','confirmed').meanAbsoluteErrorRate24,100);assert.equal(view(scoped,day3,'prospective','provisional').meanAbsoluteErrorRate24,200);
 const historical=view(scoped,day2,'historical_replay','provisional');assert.equal(historical.eligiblePredictionCount,2);assert.equal(historical.coverage,0);assert.equal(historical.meanAbsoluteErrorRate24,null);
 const selected=harness(scoped),initialNodes=selected.render();assert.match(text(initialNodes),/可比覆盖 1 \/ 1（100%）/);
 control(initialNodes,'Dropdown').props.onChange('historical_replay');control(selected.render(),'Tabs').props.onChange('provisional');
 const textValue=text(selected.render());assert.match(textValue,/可比覆盖 1 \/ 2（50%）/);assert.match(textValue,/平均绝对误差 0 件\/24h/);assert.match(textValue,/数值误差，不是准确率/);
});

test('historical asof keeps the seed but never uses a later outcome or its raw source rows',()=>{
 const result=view({},day2,'historical_replay','provisional');assert.equal(result.cards.length,1);assert.equal(result.cards[0].state,'waiting');assert.equal(result.cards[0].validation,null);
 assert.deepEqual(result.sourceRowsByQuery.trend_nextday_validation,[]);assert.deepEqual(result.sourceRowsByQuery.trend_nextday_summary,[]);
 assert.deepEqual(result.sourceRowsByQuery.runs.map(row=>row.run_id),['a-d1','a-d2']);assert.deepEqual(result.sourceRowsByQuery.observations.map(row=>row.observation_id),[101,1]);
 assert.equal(view({},day1).cards.length,0);
 const leaked=seed(51,{evidence_dates:[day1,day3]});assert.equal(view({trend_nextday_predictions:query([leaked])}).cards.length,0);
});

test('same-day outcome not yet available by the cutoff remains waiting without actual values',()=>{
 const unavailable=outcome(predictions[0],{outcome_available_at:'2026-10-08T00:00:00Z'}),result=view({trend_nextday_validation:query([unavailable])},day3,'historical_replay','provisional');
 assert.equal(result.cards[0].state,'waiting');assert.equal(result.cards[0].validation,null);assert.deepEqual(result.sourceRowsByQuery.trend_nextday_validation,[]);
 assert.ok(result.sourceRowsByQuery.runs.every(row=>row.run_id!=='a-d3'));
 const nodes=harness({trend_nextday_predictions:query([predictions[0]]),trend_nextday_validation:query([unavailable])}).render();
 assert.equal(nodes.filter(node=>node.type==='td'&&text(node)==='—').length,2);
});

test('late import and input availability cannot leak a prior-day seed or its source rows',()=>{
 const lateRuns=runs.map(row=>row.run_id==='a-d2'?{...row,imported_at:`${day3}T02:00:00Z`}:row);
 const result=view({runs:query(lateRuns)},day2,'historical_replay','provisional');assert.equal(result.cards.length,0);assert.deepEqual(result.sourceRowsByQuery.observations,[]);
 const lateInput={...predictions[0],input_cutoff:`${day3}T02:00:00Z`};assert.equal(view({trend_nextday_predictions:query([lateInput])},day2).cards.length,0);
 assert.equal(view({runs:query(lateRuns)},day3,'historical_replay','provisional').cards.length,1);
});

test('image evidence available after the selected cutoff cannot admit a seed or outcome',()=>{
 const futureImage={...predictions[0],image_available_at:'2026-10-08T02:00:00Z'};assert.equal(view({trend_nextday_predictions:query([futureImage])}).cards.length,0);
 const futureActual={...validations[0],actual_image_available_at:'2026-10-08T02:00:00Z'},result=view({trend_nextday_validation:query([futureActual])},day3,'historical_replay','provisional');
 assert.equal(result.cards[0].state,'waiting');assert.equal(result.sourceRowsByQuery.runs.some(row=>row.run_id==='a-d3'),false);
 const excluded={...predictions[0],prediction_state:'insufficient_data'};assert.equal(view({trend_nextday_predictions:query([excluded])},day3,'historical_replay','provisional').cards[0].predictedRate24,null);
});

test('a backend-shaped unknown with null outcome availability preserves the true reason',()=>{
 const result=view({},day3,'historical_replay','confirmed');assert.equal(result.cards[0].state,'unknown');assert.equal(result.cards[0].validation,validations[1]);assert.match(result.cards[0].label,/无法配对/);
 assert.equal(result.sourceRowsByQuery.runs.some(row=>row.run_id==='a-d3'),false);
 const futureReason={...validations[1],comparison_as_of:'2026-10-08T02:00:00Z'};assert.equal(view({trend_nextday_validation:query([futureReason])},day3,'historical_replay','confirmed').cards[0].state,'waiting');
});

test('a weaker D3 identity moves the whole paired row to the provisional channel',()=>{
 const prediction=predictions[1],downgraded=outcome(prediction,{evidence_channel:'provisional',prediction_evidence_channel:'confirmed'});
 const queries={trend_nextday_predictions:query([prediction]),trend_nextday_validation:query([downgraded])};
 const provisional=view(queries,day3,'historical_replay','provisional');assert.equal(provisional.cards.length,1);assert.equal(provisional.evaluatedCount,1);assert.equal(provisional.cards[0].prediction,prediction);
 assert.equal(view(queries,day3,'historical_replay','confirmed').cards.length,0);
 const upgrade=outcome(predictions[0],{evidence_channel:'confirmed',prediction_evidence_channel:'provisional'});assert.equal(view({trend_nextday_validation:query([upgrade])},day3,'historical_replay','provisional').cards[0].state,'unknown');
});

test('evaluated outcomes need valid values and prospective readings must follow freeze time',()=>{
 const frozen=predictions[2];
 for(const changes of [{actual_rate24:null},{absolute_error_rate24:-1},{actual_rate24:Number.NaN},{actual_observed_at:`${day2}T02:00:00Z`}]){
  const result=view({trend_nextday_validation:query([outcome(frozen,changes)])},day3,'prospective','provisional');assert.equal(result.cards[0].state,'unknown');
 }
 const zero=outcome(predictions[0],{actual_rate24:0,error_rate24:-4,absolute_error_rate24:4});assert.equal(view({trend_nextday_validation:query([zero])},day3,'historical_replay','provisional').cards[0].state,'evaluated');
 assert.equal(model.nextdayNumber(0),'0');assert.equal(model.nextdayNumber(null),'—');assert.equal(model.nextdayNumber(Number.NaN),'—');
});

test('conflicting validation sources preserve the candidate as unknown without selecting an outcome',()=>{
 const mismatched={...validations[0],origin_snapshot_sha256:'f'.repeat(64)};
 for(const rows of [[mismatched],[validations[0],{...validations[0]}]]){
  const result=view({trend_nextday_validation:query(rows)},day3,'historical_replay','provisional');assert.equal(result.cards.length,1);assert.equal(result.cards[0].state,'unknown');assert.equal(result.cards[0].validation,null);
 }
 const result=view({trend_nextday_predictions:query([predictions[0],{...predictions[0]}])},day3,'historical_replay','provisional');assert.equal(result.cards.length,0);assert.equal(result.conflictCount,2);
});

test('insufficient, excluded and image-missing seed rows remain visible without invented numbers',()=>{
 for(const state of ['pending_freeze','insufficient_data','excluded']){
  const prediction=seed(10,{mode:'prospective',prediction_state:state,evidence_channel:null,predicted_rate24:null,forecast_increment_1d:null,image_content_status:'url_only',reason_label:'等待资料'});
  const result=view({trend_nextday_predictions:query([prediction]),trend_nextday_validation:query([])},day3,'prospective','unknown');
  assert.equal(result.cards.length,1);assert.equal(result.cards[0].image,null);assert.equal(result.cards[0].state,state==='pending_freeze'?'waiting':'unknown');
  const nodes=harness({trend_nextday_predictions:query([prediction]),trend_nextday_validation:query([])}).render();assert.match(text(nodes),/主图待核验/);assert.equal(nodes.some(node=>node.type==='ZoomableImage'),false);
 }
});

test('source rows cite only selected reviewed seed and actual IDs with correct shop and run SHA',()=>{
 const foreignRun={...runs[0],shop_id:'B'},wrongHash={...runs[1],snapshot_sha256:'f'.repeat(64)},foreignCard={...observations[0],shop_id:'B'},unrelated={...observations[0],run_id:'unrelated'};
 const queries={...base,runs:query([...runs,foreignRun,wrongHash]),observations:query([...observations,foreignCard,unrelated])};
 const result=model.nextdayValidationView(queries,'A',day3,'historical_replay','provisional');
 assert.deepEqual(result.sourceRowsByQuery.observations,observations.slice(0,3));assert.deepEqual(result.sourceRowsByQuery.runs,runs);
 assert.deepEqual(result.sourceRowsByQuery.trend_nextday_predictions,[predictions[0]]);assert.deepEqual(result.sourceRowsByQuery.trend_nextday_validation,[validations[0]]);
 for(const [id,rows] of Object.entries(result.sourceRowsByQuery))for(const row of rows)assert.ok(queries[id].rows.includes(row),id);
});

test('official JSX/CSS compiler and provenance guard accept the independent panel',()=>{
 compiler.parseCss(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/nextday-validation.css'),'utf8'));
 const h=harness(),nodes=h.render(),component=panel(nodes);assert.ok(component);guard.reviewedNarrativeQueries(component.props,h.queries);
 assert.ok(nodes.some(node=>node.props?.['data-reviewed-rows']==='true'));assert.equal(nodes.some(node=>node.type==='main'),false);
 assert.match(text(nodes),/历史回放/);assert.match(text(nodes),/当时未提前冻结/);assert.match(text(nodes),/不代表模型准确率或成功概率/);
 assert.doesNotMatch(text(nodes),/命中率|1-MAPE/);
 const warehouse=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/WarehouseContent.jsx'),'utf8');
 assert.ok(warehouse.indexOf('<NextDayValidationPanel')>warehouse.indexOf('<ProductForecastPanel'));
});

test('mode and channel controls close stale sources and refresh the reviewed scope',()=>{
 const h=harness();let nodes=h.render();const openedComponent=panel(nodes).props;openedComponent.onOpen('source',openedComponent);nodes=h.render();
 const sidebar=nodes.find(node=>node.type==='SourceSidebar');assert.ok(sidebar);assert.equal(sidebar.props.getSource('unrelated'),null);
 for(const id of openedComponent.queryIds)assert.equal(sidebar.props.getSource(id).rows,openedComponent.sourceRowsByQuery[id]);
 control(nodes,'Dropdown').props.onChange('prospective');nodes=h.render();assert.equal(nodes.some(node=>node.type==='SourceSidebar'),false);assert.match(text(nodes),/提前冻结/);assert.match(text(nodes),/待验证 1/);
 control(nodes,'Tabs').props.onChange('confirmed');nodes=h.render();assert.deepEqual(Array.from(panel(nodes).props.displayRows),[]);
 nodes=h.render({shopId:'B'});assert.equal(nodes.some(node=>node.type==='SourceSidebar'),false);assert.deepEqual(Array.from(panel(nodes).props.displayRows),[]);
});

test('trend action requires an exact original D2 card and never maps by title to D3',()=>{
 const original={shop_id:'A',run_id:'a-d2',date:day2,observation_id:1,title:predictions[0].title,asset_sha256:sha,yipin_value:20,track_id:'synthetic-track'},later={...original,date:day3,run_id:'a-d3',observation_id:201};
 const h=harness({trend_nextday_predictions:query([predictions[0]]),warehouse_focus_items:query([original])},{asOfDate:day2});
 h.render().find(node=>node.type==='button'&&text(node)==='查看走势').props.onClick();assert.equal(h.opened[0],original);
 const late=harness({trend_nextday_predictions:query([predictions[0]]),warehouse_focus_items:query([later])});assert.equal(late.render().find(node=>node.type==='button'&&text(node)==='查看走势').props.disabled,true);
});

test('missing new queries show an explicit unavailable state without borrowing old forecasts',()=>{
 for(const id of ['trend_nextday_predictions','trend_nextday_validation','trend_nextday_summary']){
  const nodes=harness({[id]:undefined,trend_forecasts:query([{forecast_increment_1d:99}])}).render();assert.match(text(nodes),/对照资料尚未生成/);assert.equal(panel(nodes),undefined);
 }
});
