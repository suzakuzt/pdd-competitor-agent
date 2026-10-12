import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import os from 'node:os';
import {pathToFileURL} from 'node:url';
import * as workspace from '../src/content/dashboard/agent-workspace-model.js';
import * as tables from '../src/content/dashboard/product-tables-model.js';
import * as images from '../src/content/dashboard/verified-image.js';
import * as display from '../src/content/dashboard/product-display-name.js';
import * as artists from '../src/content/dashboard/artist-research-model.js';
import * as market from '../src/content/dashboard/market-research-model.js';
import * as pdd from '../src/content/dashboard/pdd-model.js';

const project=path.resolve(import.meta.dirname,'../..'),content=path.join(project,'dashboard/src/content/dashboard');
const plugin=path.join(process.env.CODEX_HOME||path.join(os.homedir(),'.codex'),'plugins/cache/openai-curated-remote/data-analytics/1.0.11');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(plugin,'scripts/data-app-runtime.mjs'))),compiler=await loadPrebuiltCompiler();
const guard=await import(pathToFileURL(path.join(plugin,'templates/data-app/base/src/source-provenance.js')));
const query=rows=>({rows,source:{title:'SYNTHETIC TEST ONLY',tables:['synthetic']},methods:[]});
const hash='a'.repeat(64),rows=Array.from({length:15},(_,i)=>({observation_id:i+1,run_id:'a1',title:`合成商品 ${i+1}`,normalized_title:`合成商品 ${i+1}`,view_order:i+1,sales_value:i===14?null:i*11,sales_label:'已拼',sales_unit:'件',sales_precision:'exact_display',sales_raw:i===14?'已拼1万+件':`已拼${i*11}件`,price_raw:'¥12',image_content_status:i===13?'verified_local':'missing',asset_sha256:i===13?hash:null,image_url:'https://example.invalid/unreviewed.jpg'}));
const data={observations:query([...rows,{observation_id:99,run_id:'b1',title:'异店商品'}]),runs:query([{shop_id:'A',run_id:'a1',status:'complete',end_boundary_observed:true},{shop_id:'B',run_id:'b1',status:'complete',end_boundary_observed:true}]),product_table_shops:query([{shop_id:'A',reference_run_id:'a1',reference_observed_to:'2026-10-09T02:00:00Z'},{shop_id:'B',reference_run_id:'b1'}]),product_table_items:query([]),new_arrival_items:query([]),image_assets:query([{sha256:hash,integrity_status:'verified_local',data_url:`/__pdd_image/${hash}`}]),artist_watchlist:query([{shop_id:'A',artist_id:'artist-a',artist_name:'合成人物A',reference_card_count:3,observation_ids:[1]},{shop_id:'B',artist_id:'artist-b',artist_name:'异店人物B',reference_card_count:4,observation_ids:[99]}]),artist_heat_people:query([{person_id:'p',name:'合成新人',associated_works:[{rank:3,title:'合成作品'}]}]),market_research_records:query([{record_id:'r',title:'合成角色生日',kind:'birthday',birthday_month_day:'02-29',ip_name:'合成作品',verification:'pending'}]),market_research_summary:query([{as_of_date:'2026-10-10'}])};
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
function harness(name='AgentVisualBoard'){
 const source=fs.readFileSync(path.join(content,'AgentVisualBoard.jsx'),'utf8'),instances=new Map();let active;
 const react={useMemo:fn=>fn(),useEffect(){},useState(initial){const i=active.cursor++,owner=active;if(!(i in owner.states))owner.states[i]=typeof initial==='function'?initial():initial;return [owner.states[i],value=>owner.states[i]=typeof value==='function'?value(owner.states[i]):value];}};
 const shared=new Proxy({useDataApp:()=>({queries:data,snapshot:{id:'synthetic',generatedAt:'2026-10-09T02:00:00Z'}})},{get:(obj,key)=>obj[key]??key}),jsx=(type,props)=>({type,props});
 const modules={'business-presentation.js':businessPresentation,'product-tables-model.js':tables,'verified-image.js':images,'product-display-name.js':display,'agent-workspace-model.js':workspace,'artist-research-model.js':artists,'market-research-model.js':market,'pdd-model.js':pdd};
 function requireModule(id){if(id==='react')return {__esModule:true,default:react,...react};if(id==='react/jsx-runtime')return {jsx,jsxs:jsx};if(id==='../../data-app-public.jsx')return shared;const file=path.basename(id);if(modules[file])return modules[file];if(file.endsWith('.jsx')){const exports={};modules[file]=exports;vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,file),'utf8'),{commonjs:true}),{exports,module:{exports},require:requireModule,Map,Set,Date,Math,JSON,Number,String,Boolean,Object,Array,URL,Intl});return exports;}return {};}
 const exports={},context={exports,module:{exports},require:requireModule,Map,Set,Date,Math,JSON,Number,String,Boolean,Object,Array,URL,Intl};
 vm.runInNewContext(compiler.transform(source,{commonjs:true}),context);
 function expand(node,key,nodes){if(Array.isArray(node))return node.forEach((child,i)=>expand(child,`${key}:${i}`,nodes));if(!node||typeof node!=='object')return;if(typeof node.type==='function'){const previous=active,id=`${key}:${node.type.name}`;if(!instances.has(id))instances.set(id,{cursor:0,states:[]});active=instances.get(id);active.cursor=0;const tree=node.type(node.props);active=previous;expand(tree,`${key}:render`,nodes);return;}nodes.push(node);expand(node.props?.children,`${key}:children`,nodes);}
 return {render(props={}){const nodes=[];expand({type:exports[name],props:{shopId:'A',onAsk(){},onOpenTools(){},...props}},'root',nodes);return nodes;}};
}
test('new authored components and responsive CSS compile with the canonical compiler',()=>{
 for(const file of ['DashboardContent.jsx','AgentSearch.jsx','AgentVisualBoard.jsx','StudioNavigation.jsx','AgentProductDetail.jsx','AgentCardArt.jsx'])compiler.parseJavaScript(compiler.transform(fs.readFileSync(path.join(content,file),'utf8'),{commonjs:false}));
 compiler.parseCss(fs.readFileSync(path.join(content,'agent-workspace.css'),'utf8'));
});
test('picture board uses verified local images, one shop/run and complete source rows across pages',()=>{
 const before=JSON.stringify(data),nodes=harness().render(),wrapper=nodes.find(n=>n.type==='DataComponent');guard.reviewedNarrativeQueries(wrapper.props,data);
 assert.equal(wrapper.props.sourceRows.length,15);assert.equal(wrapper.props.sourceRows[0],rows[0]);assert.equal(nodes.filter(n=>n.props?.className?.startsWith('agent-product-card')).length,12);
 assert.deepEqual(nodes.filter(n=>n.type==='img').map(n=>n.props.src),[`/__pdd_image/${hash}`]);assert.doesNotMatch(text(nodes),/异店商品|1万\+件/);assert.equal(JSON.stringify(data),before);
});
test('changing table/chart layout preserves provenance and keeps unknown sales out of exact bands',()=>{
 const h=harness();let nodes=h.render();nodes.find(n=>n.type==='button'&&text(n)==='▥ 图表').props.onClick();nodes=h.render();const wrapper=nodes.find(n=>n.type==='DataComponent');guard.reviewedNarrativeQueries(wrapper.props,data);assert.equal(wrapper.props.sourceRows.length,15);assert.match(text(nodes),/1 组销量口径未知/);assert.equal(nodes.some(n=>n.type==='table'),false);
 nodes.find(n=>n.type==='button'&&text(n)==='☷ 清单').props.onClick();nodes=h.render();assert.equal(nodes.some(n=>n.type==='table'),true);guard.reviewedNarrativeQueries(nodes.find(n=>n.type==='DataComponent').props,data);
});
test('comparison never exceeds four, and opening original cards uses reviewed IDs instead of guessed URLs',()=>{
 const h=harness();let opened,asked;const props={onDrilldown:value=>opened=value,onAsk:(message,id)=>asked={message,id}};let nodes=h.render(props);for(let i=0;i<5;i++){nodes.filter(n=>n.type==='input'&&n.props.type==='checkbox')[i].props.onChange();nodes=h.render(props);}
 assert.match(text(nodes),/已选 4 \/ 4 款/);assert.match(text(nodes),/最多对比 4 款/);nodes.find(n=>n.props?.className==='agent-product-image').props.onClick();assert.equal(opened,undefined);nodes=h.render(props);assert.equal(nodes.find(n=>n.type==='Dialog').props.open,true);assert.match(text(nodes),/原卡依据|商品身份|合成商品 14/);guard.reviewedNarrativeQueries(nodes.find(n=>n.type==='DataComponent'&&n.props.id==='agent-product-detail-products').props,data);
 nodes.find(n=>n.type==='button'&&text(n)==='完整档案 ↗').props.onClick();assert.equal(opened.shop_id,'A');assert.equal(opened.run_id,'a1');assert.deepEqual(Array.from(opened.observation_ids),[14]);
 nodes.find(n=>n.type==='button'&&text(n)==='问 Agent ↗').props.onClick();assert.equal(asked.id,14);assert.match(asked.message,/原卡 14/);
});
test('closing an image detail retains the gallery and changing scope synchronously closes it',()=>{
 const h=harness();let nodes=h.render();nodes.find(n=>n.props?.className==='agent-product-image').props.onClick();nodes=h.render();let dialog=nodes.find(n=>n.type==='Dialog');assert.equal(dialog.props.open,true);dialog.props.onClose();nodes=h.render();assert.equal(nodes.find(n=>n.type==='Dialog').props.open,false);assert.equal(nodes.filter(n=>n.props?.className?.startsWith('agent-product-card')).length,12);
 nodes.find(n=>n.props?.className==='agent-product-image').props.onClick();assert.equal(h.render({shopId:'B'}).find(n=>n.type==='Dialog').props.open,false);
 nodes=h.render();nodes.find(n=>n.props?.['aria-label']==='搜索商品画布').props.onChange({target:{value:'商品 1'}});nodes=h.render();assert.equal(nodes.find(n=>n.type==='Dialog').props.open,false);assert.equal(nodes.some(n=>n.props?.className==='agent-product-detail'),false);
});
test('folded product detail opens the representative original and preserves other cards without summing',()=>{
 const previous=data.observations.rows.slice(12,14);
 for(let index=12;index<14;index++)data.observations.rows[index]={...previous[index-12],title:'合成折叠组',normalized_title:'合成折叠组',asset_sha256:hash,image_content_status:'verified_local'};
 try{const h=harness();let nodes=h.render();nodes.find(n=>n.props?.className==='agent-product-image').props.onClick();nodes=h.render();const wrapper=nodes.find(n=>n.type==='DataComponent'&&n.props.id==='agent-product-detail-products');assert.deepEqual(Array.from(wrapper.props.sourceRows,row=>row.observation_id),[14,13]);assert.equal(wrapper.props.sourceRows[0],data.observations.rows[13]);guard.reviewedNarrativeQueries(wrapper.props,data);assert.match(text(nodes),/同组来源原卡 · 2 张/);}finally{data.observations.rows.splice(12,2,...previous);}
});
test('source inspector closes synchronously when shop or search changes, without effect timing',()=>{
 const h=harness();let nodes=h.render();const wrapper=nodes.find(n=>n.type==='DataComponent');wrapper.props.onOpen('source',wrapper.props);nodes=h.render();assert.equal(nodes.find(n=>n.type==='SourceSidebar').props.getSource('observations').rows.length,15);
 assert.equal(h.render({shopId:'B'}).some(n=>n.type==='SourceSidebar'),false);
 nodes=h.render();nodes.find(n=>n.props?.['aria-label']==='搜索商品画布').props.onChange({target:{value:'商品 1'}});nodes=h.render();assert.equal(nodes.some(n=>n.type==='SourceSidebar'),false);guard.reviewedNarrativeQueries(nodes.find(n=>n.type==='DataComponent').props,data);
});
test('inspiration boards keep shop-specific artist data separate from global works and dates',()=>{
 const h=harness('AgentInsightBoard'),artist=h.render({view:'artists'});assert.match(text(artist),/合成人物A/);assert.doesNotMatch(text(artist),/异店人物B/);guard.reviewedNarrativeQueries(artist.find(n=>n.type==='DataComponent').props,data);
 const heat=h.render({view:'heat',shopId:''});assert.match(text(heat),/合成新人|公开作品排名/);guard.reviewedNarrativeQueries(heat.find(n=>n.type==='DataComponent').props,data);
 const calendar=h.render({view:'research',shopId:''});assert.match(text(calendar),/2028-02-29|待核实|快照/);guard.reviewedNarrativeQueries(calendar.find(n=>n.type==='DataComponent').props,data);
});
test('calendar image entrances open the exact record and hide it when switching modes',()=>{
 const h=harness('AgentInsightBoard');let nodes=h.render({view:'research',shopId:''});const card=nodes.find(n=>n.props?.className==='agent-insight-cover');assert.equal(nodes.some(n=>n.type==='img'),false);card.props.onClick();nodes=h.render({view:'research',shopId:''});assert.equal(nodes.find(n=>n.type==='Dialog').props.open,true);const detail=nodes.find(n=>n.type==='DataComponent'&&n.props.id==='agent-insight-detail-research');assert.equal(detail.props.sourceRows[0],data.market_research_records.rows[0]);guard.reviewedNarrativeQueries(detail.props,data);assert.match(text(nodes),/准备日|待核实|2028-02-29/);assert.equal(h.render({view:'heat',shopId:''}).find(n=>n.type==='Dialog').props.open,false);
});
test('artist photo covers only resolve reviewed local assets from the same shop and linked run',()=>{
 const original=data.artist_watchlist.rows[0];data.artist_watchlist.rows[0]={...original,run_id:'a1',observation_ids:[14,99]};
 try{const nodes=harness('AgentInsightBoard').render({view:'artists'});assert.deepEqual(nodes.filter(n=>n.type==='img').map(n=>n.props.src),[`/__pdd_image/${hash}`]);assert.match(nodes.find(n=>n.type==='img').props.alt,/关联商品图/);const wrapper=nodes.find(n=>n.type==='DataComponent');guard.reviewedNarrativeQueries(wrapper.props,data);assert.equal(wrapper.props.sourceRowsByQuery.observations.length,1);assert.equal(wrapper.props.sourceRowsByQuery.observations[0],rows[13]);assert.equal(wrapper.props.sourceRowsByQuery.runs[0].shop_id,'A');assert.equal(wrapper.props.sourceRowsByQuery.image_assets[0],data.image_assets.rows[0]);}finally{data.artist_watchlist.rows[0]=original;}
});
test('workspace commands only navigate tools and never infer a collection target or delete records',()=>{
 assert.equal(workspace.workspaceCommand('帮我管理店铺！'),null);assert.equal(workspace.workspaceCommand('更新店铺数据').action,'collection');
 assert.equal(workspace.workspaceCommand('采集另一家店'),null);assert.equal(workspace.workspaceCommand('删除全部店铺'),null);assert.equal(workspace.workspaceCommand('热销前5'),null);
 const groups=[{highestSales:0},{highestSales:11},{highestSales:1001},{highestSales:null},{highestSales:1.5}];const chart=workspace.salesDistribution(groups);assert.equal(chart.bands.reduce((sum,band)=>sum+band.count,0),3);assert.equal(chart.unknown,2);
});
