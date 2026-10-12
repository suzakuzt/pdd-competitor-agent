import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as model from '../src/content/dashboard/new-product-clues-model.js';
import * as verifiedImages from '../src/content/dashboard/verified-image.js';
import * as displayNames from '../src/content/dashboard/product-display-name.js';
import * as dataTime from '../src/content/dashboard/data-time.js';
import * as skuModel from '../src/content/dashboard/sku-model.js';
import {warehouseSource} from '../src/content/dashboard/warehouse-model.js';
const project=path.resolve(import.meta.dirname,'../..'),plugin=path.join(project,'runtime/data-analytics/1.0.11');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(plugin,'scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const guard=await import(pathToFileURL(path.join(plugin,'templates/data-app/base/src/source-provenance.js')));
const source=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/NewProductClues.jsx'),'utf8'),compiled=compiler.transform(source,{commonjs:true});
const date='2026-10-08',query=rows=>({rows,source:{label:'SYNTHETIC ONLY',tables:['synthetic_clues']},methods:[]});
const asset={sha256:'a'.repeat(64),data_url:`/__pdd_image/${'a'.repeat(64)}`,integrity_status:'verified_local'};
const clue=(id,patch={})=>({shop_id:'A',date,clue_id:`new_${id}`,observation_id:id,first_observed_date:date,first_observed_run_id:'synthetic-first',clue_status:'first_observed_after_complete',title:`合成新增立牌 ${id}`,observed_at:`${date}T01:00:00Z`,sales_raw:'已拼0件',price_raw:'¥3',asset_sha256:asset.sha256,image_content_status:'verified_local',presence_status:'current_canonical',latest_observation_id:id,...patch});
const clues=[clue(1),clue(2,{first_observed_date:'2026-10-07',presence_status:'not_observed_in_current_canonical'}),clue(3,{clue_status:'identity_unresolved'})];
const observations=[1,2,3].map(observation_id=>({run_id:'synthetic-first',observation_id}));
const runs=[{run_id:'synthetic-first',shop_id:'A'},{run_id:'synthetic-latest',shop_id:'A'},{run_id:'synthetic-foreign',shop_id:'B'}];
const queries={warehouse_new_product_clues:query(clues),observations:query(observations),runs:query(runs)};
const view=(overrides={},options={})=>model.newProductCluesView({...queries,...overrides},'A',date,options);
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
function harness(overrides={},initialProps={}){
 const scopedQueries={...queries,...overrides},states=[],opened=[],skuOpened=[];let cursor=0,props={shopId:'A',asOfDate:date,assets:new Map([[asset.sha256,asset]]),products:[],onOpenProduct:row=>opened.push(row),onOpenSku:row=>skuOpened.push(row),...initialProps};
 const react={useMemo:fn=>fn(),useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],value=>{states[index]=typeof value==='function'?value(states[index]):value;}];}};
 const jsx=(type,props)=>({type,props}),shared=new Proxy({useDataApp:()=>({queries:scopedQueries})},{get:(obj,key)=>obj[key]??key});
 const context={exports:{},module:{exports:{}},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?shared:id.endsWith('new-product-clues-model.js')?model:id.endsWith('verified-image.js')?verifiedImages:id.endsWith('product-display-name.js')?displayNames:id.endsWith('data-time.js')?dataTime:id.endsWith('sku-model.js')?skuModel:id.endsWith('warehouse-model.js')?{warehouseSource}:id.endsWith('ZoomableImage.jsx')?{ZoomableImage:'ZoomableImage'}:{},Map,Set,Date,Math,JSON,Number,String,Boolean,Object,Array};
 context.module.exports=context.exports;vm.runInNewContext(compiled,context);
 const collect=(node,nodes)=>{if(Array.isArray(node))return node.forEach(n=>collect(n,nodes));if(!node||typeof node!=='object')return;nodes.push(node);for(const field of ['children','headerControls'])collect(node.props?.[field],nodes);};
 return {queries:scopedQueries,opened,skuOpened,render(nextProps={}){props={...props,...nextProps};cursor=0;const nodes=[];collect(context.exports.NewProductClues(props),nodes);return nodes;}};
}
test('clues scope uses one cutoff projection, preserving historical first cards without including future or other-shop rows',()=>{
 const rows=Object.freeze([...clues,clue(1,{date:'2026-10-07'}),clue(8,{shop_id:'B'}),clue(9,{first_observed_date:'2026-10-09'}),clue(10,{first_observed_date:null})].map(Object.freeze)),before=JSON.stringify(rows),value=view({warehouse_new_product_clues:query(rows)},{period:'all'});
 assert.equal(value.totalCount,3);assert.equal(value.todayCount,2);assert.deepEqual(value.rows.map(row=>row.observation_id),[1,3,2]);assert.equal(value.rows.at(-1).presence_status,'not_observed_in_current_canonical');assert.equal(JSON.stringify(rows),before);
});
test('today and search filter independently from accumulated count and do not merge same-title original cards',()=>{
 const rows=[clue(1,{title:'相同立牌'}),clue(2,{title:'相同立牌'}),clue(3,{first_observed_date:'2026-10-07',title:'旧发现立牌'})];
 const value=view({warehouse_new_product_clues:query(rows)},{search:'相同'});assert.equal(value.rows.length,2);assert.equal(value.totalCount,3);assert.notEqual(value.rows[0].clue_id,value.rows[1].clue_id);
 assert.equal(view({warehouse_new_product_clues:query(rows)},{search:'旧发现',period:'all'}).rows[0].observation_id,3);
});
test('all retained clues are reachable in small pages after global filtering and ordering',()=>{
 const rows=Array.from({length:13},(_,i)=>clue(i+1)),q={warehouse_new_product_clues:query(rows)},all=[0,1,2].flatMap(page=>view(q,{period:'all',page}).shown);
 assert.equal(all.length,13);assert.equal(new Set(all.map(row=>row.clue_id)).size,13);assert.equal(view(q,{page:99}).currentPage,2);assert.equal(view(q,{page:99}).shown.length,3);assert.equal(view({warehouse_new_product_clues:query([])},{page:99}).maxPage,1);
});
test('original and latest interest observation evidence both remain bound to the same shop',()=>{
 const row=clue(1,{latest_observation_id:90,want_pin_observation_id:91}),value=view({warehouse_new_product_clues:query([row]),observations:query([{run_id:'synthetic-first',observation_id:1},{run_id:'synthetic-latest',observation_id:90},{run_id:'synthetic-latest',observation_id:91},{run_id:'synthetic-foreign',observation_id:91},{run_id:'synthetic-latest',observation_id:92}])});
 assert.deepEqual(value.observations.map(row=>row.observation_id),[1,90,91]);assert.ok(value.observations.every(row=>!('shop_id' in row)));assert.deepEqual(value.runs.map(row=>row.run_id),['synthetic-first','synthetic-latest']);
});
test('current action resolves only the exact same-shop latest observation and never a title match',()=>{
 const row=clue(1,{latest_observation_id:9}),products=[{shop_id:'B',observation_id:9},{shop_id:'A',observation_id:1},{shop_id:'A',observation_id:10,title:row.title}];
 assert.equal(model.currentClueProduct(row,products,'A'),null);products.push({shop_id:'A',observation_id:9});assert.equal(model.currentClueProduct(row,products,'A'),products.at(-1));assert.equal(model.currentClueProduct({...row,shop_id:'B'},products,'A'),null);
 assert.match(model.newCluePresence(clues[1]),/本轮未见，历史保留/);assert.doesNotMatch(model.newCluePresence(clues[1]),/下架/);assert.equal(model.newClueLabel(clues[2]),'新旧待核实');
});
test('new clue content and scoped CSS compile with the official compiler',()=>{
 compiler.parseJavaScript(compiler.transform(source,{commonjs:false}));compiler.parseCss(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/new-product-clues.css'),'utf8'));
});
test('compact first view has truthful counts and separate source scopes for totals and shown clues',()=>{
 const h=harness(),nodes=h.render(),summary=nodes.find(n=>n.props?.id==='warehouse-new-product-clues-summary'),table=nodes.find(n=>n.props?.id==='warehouse-new-product-clues');
 assert.match(text(summary),/当日发现 2 · 累计保留 3/);assert.equal(summary.props.sourceRows.length,3);assert.equal(table.props.sourceRows.length,2);assert.equal(nodes.find(n=>n.props?.className==='new-product-clues-expand').props.open,undefined);
 for(const component of [summary,table])guard.reviewedNarrativeQueries(component.props,h.queries);
 assert.equal(nodes.filter(n=>n.type==='ZoomableImage').length,2);assert.equal(nodes.filter(n=>n.type==='button'&&text(n)==='查看 SKU').length,0);
});
test('switching to all reveals retained originals; searching clears old source inspection without creating a collection',()=>{
 const h=harness();let nodes=h.render();nodes.find(n=>n.props?.id==='warehouse-new-clue-period').props.onChange('all');nodes=h.render();assert.match(text(nodes.find(n=>n.props?.id==='warehouse-new-product-clues')),/本轮未见，历史保留/);assert.equal(nodes.find(n=>n.props?.id==='warehouse-new-product-clues').props.sourceRows.length,3);
 let table=nodes.find(n=>n.props?.id==='warehouse-new-product-clues');table.props.onOpen('source',table.props);nodes=h.render();assert.equal(nodes.filter(n=>n.type==='SourceSidebar').length,1);nodes.find(n=>n.type==='input').props.onChange({target:{value:'新增立牌 2'}});nodes=h.render();assert.equal(nodes.filter(n=>n.type==='SourceSidebar').length,0);assert.equal(nodes.find(n=>n.props?.id==='warehouse-new-product-clues').props.sourceRows[0].observation_id,2);assert.equal(h.opened.length,0);
});
test('clue actions use the current exact card and offer SKU only for positive displayed sales',()=>{
 const product={shop_id:'A',observation_id:90,track_id:'synthetic-current',category:'yipin_gt10',yipin_value:12},h=harness({warehouse_new_product_clues:query([clue(1,{latest_observation_id:90})])},{products:[product]});let nodes=h.render();
 nodes.find(n=>n.type==='button'&&text(n)==='查看走势').props.onClick();nodes.find(n=>n.type==='button'&&text(n)==='查看 SKU').props.onClick();assert.equal(h.opened[0],product);assert.equal(h.skuOpened[0],product);
 nodes=h.render({products:[{...product,category:'unknown',yipin_value:null}]});assert.equal(nodes.filter(n=>n.type==='button'&&text(n)==='查看 SKU').length,0);
});
test('unprepared data and no discoveries render waiting or empty states without inventing zero sales',()=>{
 const unprepared=harness({warehouse_new_product_clues:undefined}).render();assert.match(text(unprepared),/待生成/);assert.equal(unprepared.some(n=>n.type==='DataComponent'),false);
 const empty=harness({warehouse_new_product_clues:query([])}).render();assert.match(text(empty),/当日没有首次发现线索/);assert.equal(empty.some(n=>n.type==='ZoomableImage'),false);
});


test('ambiguous latest observations retain source cards but cannot open a current product or reuse an anchor',()=>{
 const row=clue(1,{presence_status:'presence_unresolved',latest_observation_id:null,want_pin_observation_id:null,latest_observation_ids:[90,91],want_pin_precision:'ambiguous_identity'});
 const products=[{shop_id:'A',observation_id:1},{shop_id:'A',observation_id:90},{shop_id:'A',observation_id:91}];
 assert.equal(model.currentClueProduct(row,products,'A'),null);assert.equal(model.currentClueProduct({...row,presence_status:'current_canonical'},products,'A'),null);
 assert.equal(model.currentClueProduct({...row,presence_status:'current_canonical',latest_observation_id:90},products,'A'),null);
 const value=view({warehouse_new_product_clues:query([row]),observations:query([{run_id:'synthetic-first',observation_id:1},{run_id:'synthetic-latest',observation_id:90},{run_id:'synthetic-latest',observation_id:91},{run_id:'synthetic-foreign',observation_id:90}])});
 assert.deepEqual(value.observations.map(row=>row.observation_id),[1,90,91]);assert.equal(model.newCluePresence(row),'本轮对应关系待核实');
 assert.equal(model.newCluePresence({...row,presence_status:'not_observed_in_partial'}),'部分采集未见，历史保留');
});
test('a missing or conflicting run-to-shop binding cannot add another shop observation to evidence',()=>{
 const row=clue(1,{latest_observation_id:90}),observations= query([{run_id:'unbound',observation_id:1},{run_id:'conflict',observation_id:90}]);
 const value=view({warehouse_new_product_clues:query([row]),observations,runs:query([{run_id:'conflict',shop_id:'A'},{run_id:'conflict',shop_id:'B'}])});
 assert.deepEqual(value.observations,[]);assert.deepEqual(value.runs,[]);assert.equal(value.rows.length,1);
});
test('rendered ambiguous clue keeps its original evidence and offers no current-card actions',()=>{
 const row=clue(1,{presence_status:'presence_unresolved',latest_observation_id:null,want_pin_observation_id:null,latest_observation_ids:[90,91],want_pin_precision:'ambiguous_identity'}),h=harness({warehouse_new_product_clues:query([row])},{products:[{shop_id:'A',observation_id:1,track_id:'first',category:'yipin_gt10',yipin_value:9}]});
 const nodes=h.render();assert.match(text(nodes),/对应关系待核实/);assert.equal(nodes.filter(n=>n.type==='button'&&['查看走势','查看 SKU'].includes(text(n))).length,0);assert.ok(nodes.some(n=>n.type==='summary'&&text(n)==='查看原卡'));
});
