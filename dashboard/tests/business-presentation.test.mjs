import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import {readableText,userMessage,agentCriteriaSummary,recordSummary} from '../src/content/dashboard/business-presentation.js';
import {profitMissingSummary,profitTrialRows,previewProfit,trialExport} from '../src/content/dashboard/profit-model.js';
import {evidenceText} from '../src/content/dashboard/artist-research-model.js';
import {readIntakeJson} from '../src/content/dashboard/shop-intake-model.js';
import {readCollectionJson} from '../src/content/dashboard/collection-request.js';

test('Agent filters explain real limits in Chinese and exclude nulls, false flags and internal IDs',()=>{
 const calls=[{tool:'search',criteria:{scope:'reference',terms:[],sales_min:null,sales_max:null,limit:10,artists_only:false},observation_id:null}];
 assert.deepEqual(agentCriteriaSummary(calls),['参考记录 · 最多 10 项']);
 assert.deepEqual(agentCriteriaSummary([{criteria:{scope:'latest',terms:['宠物','二次元'],sales_min:11,sales_max:50,limit:5,artists_only:true}}]),['最新观察 · 关键词：宠物、二次元 · 销量 11–50 件 · 最多 5 项 · 人物相关商品']);
 assert.deepEqual(agentCriteriaSummary([{criteria:{scope:'all',sales_min:0,sales_max:0}}]),['全部独立观察 · 销量 0–0 件']);
 assert.deepEqual(agentCriteriaSummary([{criteria:{scope:'unrecognized',internal_secret:'do not display'}}]),[]);
});
test('prose survives while inline objects, JSON arrays and fenced code cannot become chat output',()=>{
 assert.equal(readableText('找到 2 项商品。\n```json\n{"terms":[],"scope":"reference"}\n```\n请查看图片。'),'找到 2 项商品。\n\n请查看图片。');
 assert.equal(readableText('筛选完成 {"criteria":{"limit":10}}。'),'筛选完成 。');
 assert.equal(readableText('{"terms":[],"scope":"reference"}','待整理'),'待整理');
 assert.equal(readableText([{statement:'先核对规格'},{internal_id:'run-abc',code:'SELECT * FROM products'}]),'先核对规格');
 assert.equal(readableText('no_confirmed_comparable_pairs','待核对'),'待核对');
 assert.equal(readableText('Baby pet / ACG 商品标题'),'Baby pet / ACG 商品标题');
});
test('structured runtime errors never stringify into a user message or imply success',()=>{
 assert.equal(userMessage({message:'记录已变化，请刷新后再保存。'}),'记录已变化，请刷新后再保存。');
 for(const error of [{code:'internal_error',details:{sql:'SELECT 1'}},'TypeError: unexpected token','{"error":"failed"}','请求失败（HTTP 500）']){
  const message=userMessage(error,'操作尚未确认，请先核对。');assert.equal(message,'操作尚未确认，请先核对。');assert.doesNotMatch(message,/JSON|\{|\}|HTTP|TypeError/);
 }
});
test('artist structured evidence preserves explicit prose but never dumps unknown fields',()=>{
 assert.equal(evidenceText({description:'名称与公开认证一致',raw:{id:'artist_0001'}}),'名称与公开认证一致');
 assert.equal(evidenceText({internal_id:'artist_0001',sql:'SELECT 1'}),'相关资料已记录，请打开来源查阅。');
 assert.equal(evidenceText(null),'未记录');
});
test('profit missing fields and saved trial preview translate keys without inventing zero values',()=>{
 const summary=profitMissingSummary({plan_result:{missing_fields:['plan.price']},actual_result:{missing_fields:['actual.net_receipts','actual.period_end']},readiness:{unconfirmed_checks:['supply_confirmed']}});
 assert.match(summary,/我的计划售价/);assert.match(summary,/净回款/);assert.match(summary,/累计结束日期/);assert.match(summary,/供应和交付核验/);assert.doesNotMatch(summary,/plan\.|actual\.|supply_confirmed/);
 const rows=profitTrialRows({plan:{price:0},actual:{},checks:{rights_confirmed:false}});
 assert.equal(rows.find(row=>row.name==='我的计划售价').detail,'0 · 元 / 每笔订单');
 assert.match(rows.find(row=>row.name==='货品成本').detail,/未知/);
 assert.equal(rows.find(row=>row.name==='商品 / 素材使用权已核验').detail,'未核验');
 assert.equal(rows.find(row=>row.name==='结算状态').detail,'待确认');
});
test('readable copies include every filtered item; archive remains complete and machine-readable internally',()=>{
 const rows=Array.from({length:12},(_,i)=>({title:`商品${i+1}`,sales_raw:`已拼${i}件`,price_raw:'¥12'}));
 const summary=recordSummary(rows,'筛选商品');assert.match(summary,/12\. 商品12/);assert.doesNotMatch(summary,/"title"|sales_raw|\{/);
 const row={name:'用户试品',plan:{price:null},notes:'保留我的记录'};assert.deepEqual(JSON.parse(trialExport(row)).trial,row);
});
test('failed registration and collection reads preserve receipt/error identity but present human text',async()=>{
 const response={ok:false,status:500,json:async()=>({message:{code:'failure',stack:'Traceback'},receipt:{target_id:'synthetic'},error_code:'internal'})};
 await assert.rejects(readIntakeJson(async()=>response,'/__synthetic'),error=>error.errorCode==='internal'&&error.receipt.target_id==='synthetic'&&!/\{|\}|JSON|HTTP|object Object/.test(error.message));
 await assert.rejects(readCollectionJson(async()=>response,'/__synthetic',{},1000),error=>/核对采集状态/.test(error.message));
 await assert.rejects(previewProfit(async()=>response,{trial_id:'synthetic',revision:0,name:'试品',shop_id:'synthetic',observation_id:1,plan:{},actual:{},checks:{}}),error=>/未完成/.test(error.message)&&!/\{|\}|JSON|HTTP/.test(error.message));
});

const content=path.resolve(import.meta.dirname,'../src/content/dashboard');
const project=path.resolve(content,'../../../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler(),models={};
for(const filename of fs.readdirSync(content).filter(name=>name.endsWith('.js')))models[filename]=await import(pathToFileURL(path.join(content,filename)));
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
function renderPrivate(filename,componentName,props){
 const react={useState:initial=>[typeof initial==='function'?initial():initial,()=>{}],useMemo:fn=>fn(),useRef:value=>({current:value}),useEffect:()=>{},Fragment:'Fragment'};
 const jsx=(type,props)=>({type,props}),modules={},nodes=[];
 const shared=new Proxy({Dialog:({open,children})=>open?children:null,useDataApp:()=>({queries:{},snapshot:{},visible:()=>true})},{get:(object,key)=>object[key]??key});
 const globals={Map,Set,Date,Math,JSON,Number,String,Boolean,Object,Array,URL,Intl,TextEncoder};
 function load(name,extra=''){
  if(modules[name])return modules[name];
  const exports={};modules[name]=exports;
  const require=id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?shared:models[path.basename(id)]|| (id.endsWith('.jsx')?load(path.basename(id)):{});
  vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,name),'utf8')+extra,{commonjs:true}),{exports,module:{exports},require,...globals});return exports;
 }
 const exports=load(filename,`\nexport {${componentName} as TestedPanel};`);
 function expand(node){if(Array.isArray(node))return node.forEach(expand);if(!node||typeof node!=='object')return;if(typeof node.type==='function')return expand(node.type(node.props));nodes.push(node);expand(node.props?.children);}
 expand(exports.TestedPanel(props));return {nodes,body:text(nodes)};
}
function assertBusinessPanel(result){assert.equal(result.nodes.some(node=>['pre','code','textarea'].includes(node.type)),false);assert.doesNotMatch(result.body,/JSON|"terms"|sales_min|snapshot_sha256|comparison_item_id|run_internal|a{64}/);}
test('actual Agent answer renders Chinese filters and rejects code from a model answer',()=>{
 const row={observation_id:1,run_id:'run_internal',title:'宠物商品',sales_raw:'已拼21件',price_raw:'¥12'};
 const result=renderPrivate('AgentSearch.jsx','AgentAnswer',{turn:{localId:1,snapshot:{id:'synthetic',generated_at:'2026-10-10T00:00:00Z'},scope:{shop_id:'A',run_ids:['run_internal']},observation_ids:[1],answer:'查看商品图片。\n```json\n{"criteria":{"limit":10}}\n```',tool_calls:[{tool:'search',criteria:{scope:'reference',limit:10,terms:[],sales_min:null,artists_only:false}}]},snapshot:{id:'synthetic',generatedAt:'2026-10-10T00:00:00Z'},shopId:'A',queries:{observations:{rows:[row]},runs:{rows:[{shop_id:'A',run_id:'run_internal'}]}},images:new Map()});
 assertBusinessPanel(result);assert.match(result.body,/参考记录 · 最多 10 项/);assert.match(result.body,/宠物商品/);
});
test('actual profit analysis exposes missing business inputs and formula explanations',()=>{
 const result=renderPrivate('ProfitWorkbench.jsx','Analysis',{analysis:{plan_result:{missing_fields:['plan.price']},actual_result:{missing_fields:['actual.net_receipts']},recommendation:{label:'信息待补',reasons:['请填写成本']}}});
 assertBusinessPanel(result);assert.match(result.body,/我的计划售价/);assert.match(result.body,/每单贡献 = 售价/);assert.match(result.body,/未知/);
});
test('actual product export previews business rows instead of serialized archive text',()=>{
 const result=renderPrivate('ProductPool.jsx','FilteredExportDialog',{document:{cardCount:2,runLabel:'参考记录',conditions:[],sortLabel:'原列表顺序',previewRows:[{title:'商品甲',sales_raw:'已拼21件'}],text:'{"internal_secret":"do not render"}'},onClose(){}});
 assertBusinessPanel(result);assert.match(result.body,/商品甲/);assert.match(result.body,/复制文字摘要/);assert.match(result.body,/下载完整记录/);assert.doesNotMatch(result.body,/internal_secret/);
});
test('actual history export previews change reasons while full archive is download-only',()=>{
 const result=renderPrivate('HistoryContent.jsx','HistoryExport',{document:{count:1,scope:'昨天同档',previewRows:[{title:'商品乙',detail:'精确正增量 +2 件'}],text:'{"internal_secret":true}',fullFilePath:'history-exports/synthetic.json'},onClose(){}});
 assertBusinessPanel(result);assert.match(result.body,/精确正增量/);assert.ok(result.nodes.some(node=>node.type==='a'&&node.props.download===true));
});
test('actual public work detail contains dates and comparison notes, no technical dump',()=>{
 const result=renderPrivate('HeatWatchContent.jsx','Work',{work:{title:'合成作品',rank:1,metric_label:'实时热度',value:123,value_raw:'123',value_precision:'exact_display',previous_value:null,captured_at:'2026-10-10T00:00:00Z',change_status:'no_previous_snapshot'}});
 assertBusinessPanel(result);assert.match(result.body,/当前榜单值/);assert.match(result.body,/上次榜单值：未知/);
});
test('every authored JSX file remains compilable and contains no raw code blocks or serialized preview controls',()=>{
 for(const filename of fs.readdirSync(content).filter(name=>name.endsWith('.jsx'))){
  const source=fs.readFileSync(path.join(content,filename),'utf8');compiler.parseJavaScript(compiler.transform(source,{commonjs:false}));
  assert.doesNotMatch(source,/<(?:pre|code)\b|<textarea[^>]*(?:JSON|\.text\.slice)/,filename);
 }
 compiler.parseCss(fs.readFileSync(path.join(content,'business-record-preview.css'),'utf8'));
});
