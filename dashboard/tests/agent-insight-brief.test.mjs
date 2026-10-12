import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as products from '../src/content/dashboard/product-display-name.js';
import * as pdd from '../src/content/dashboard/pdd-model.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const source=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/AgentInsightBrief.jsx'),'utf8');
const A='shop_'+'a'.repeat(24),B='shop_'+'b'.repeat(24);
const snapshot={id:'reviewed-app',generatedAt:'2026-10-11T04:00:00Z'};
const runs=[{shop_id:A,run_id:'run-today',status:'complete'},{shop_id:A,run_id:'run-yesterday',status:'complete'},{shop_id:B,run_id:'run-other',status:'complete'}];
const rows=[{observation_id:11,run_id:'run-today',title:'已审宠物领巾',sales_raw:'已拼120件'},{observation_id:12,run_id:'run-today',title:'已审宠物胸背',sales_raw:'已拼80件'},{observation_id:1,run_id:'run-yesterday',title:'已审宠物领巾',sales_raw:'已拼100件'},{observation_id:2,run_id:'run-yesterday',title:'已审宠物胸背',sales_raw:'已拼70件'},{observation_id:21,run_id:'run-other',title:'其他店商品'}];
const queries={runs:{rows:runs},observations:{rows}};
const candidate={observation_id:11,previous_observation_id:1,run_id:'run-today',previous_run_id:'run-yesterday',delta:20,growth_rate:.2,rate24:20,basis:'confirmed_goods_id',reason:'两次记录间增长20件，可优先观察。',anchor_card:{title:'不可信替代标题'}};
const insight={shop_id:A,shop_name:'甲店',snapshot:{id:snapshot.id,generated_at:snapshot.generatedAt},summary:'已整理甲店的最新情况。',freshness:{as_of:'2026-10-11T04:00:00Z',latest_at:'2026-10-11T03:50:00Z',last_complete_at:'2026-10-11T03:50:00Z',latest_partial:false},metrics:[{label:'商品',value:2},{label:'快速增长',value:0}],comparisons:[{comparison:'yesterday',label:'相比昨天',from_date:'2026-10-10',to_date:'2026-10-11',state:'available',compared_count:2,growth_count:2,note:'使用两日完整记录。'},{comparison:'day_before',label:'相比前天',from_date:'2026-10-09',to_date:'2026-10-11',state:'missing_baseline',note:'前天没有完整记录，暂不能判断。'}],candidates:[candidate],top_sales:[],run_ids:['run-today','run-yesterday'],observation_ids:[11],limitations:['累计销量变化是跟踪线索，不是实际成交明细。']};
const props={insight,queries,snapshot,shopId:A,turnId:1};
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');

function harness(){
 let cursor=0;const states=[];
 const react={useMemo:fn=>fn(),useState(initial){const index=cursor++;if(!(index in states))states[index]=initial;return [states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];}};
 const jsx=(type,props)=>({type,props}),exports={};
 const modules={'business-presentation.js':business,'product-display-name.js':products,'pdd-model.js':pdd};
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{DataComponent:'DataComponent'}:modules[path.basename(id)]||{},Map,Set,Date,Number,String,Object,Array};
 vm.runInNewContext(compiler.transform(source,{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node)){node.forEach(item=>collect(item,nodes));return;}if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {exports,render(name='AgentInsightBrief',input=props){cursor=0;const nodes=[];collect(exports[name](input),nodes);return nodes;}};
}

test('brief source retains current and baseline denominators as original rows and excludes other shops',()=>{
 const nodes=harness().render(),evidence=nodes.find(node=>node.type==='DataComponent');
 assert.equal(evidence.props.id,'pdd-agent-insight-1');
 assert.equal(evidence.props.sourceRows.length,4);
 assert.equal(evidence.props.sourceRows[0],rows[0]);assert.equal(evidence.props.sourceRows[2],rows[2]);
 assert.equal(evidence.props.sourceRowsByQuery.runs.length,2);
 assert.equal(evidence.props.sourceRowsByQuery.runs[1],runs[1]);
 assert.equal(evidence.props.sourceRows.some(row=>'delta' in row||'reason' in row),false);
 assert.doesNotMatch(text(nodes),/其他店商品|不可信替代标题|shop_|run-today/);
});

test('mismatched snapshot, timestamp, shop, unknown run or foreign run prevents insight binding',()=>{
 for(const changes of [{snapshot:{...snapshot,id:'other'}},{snapshot:{...snapshot,generatedAt:'old'}},{shopId:B},{insight:{...insight,run_ids:['run-today','unknown']}},{insight:{...insight,run_ids:['run-today','run-other']}},{insight:{...insight,snapshot:null}}])assert.equal(harness().render('AgentInsightBrief',{...props,...changes}).length,0);
});

test('actual dates and missing baseline appear together without a fabricated comparison',()=>{
 const nodes=harness().render();
 assert.match(text(nodes),/10月10日 → 10月11日/);assert.match(text(nodes),/10月09日 → 10月11日/);
 assert.match(text(nodes),/2 项可比 · 2 项增长/);assert.match(text(nodes),/前天没有完整记录，暂不能判断/);
 const period=nodes.filter(node=>node.props?.className==='agent-insight-period')[1];
 assert.doesNotMatch(text(period),/0 项|\+|%/);
});

test('freshness uses actual collection time and missing comparisons never turn default zero into no growth',()=>{
 const nodes=harness().render();assert.match(text(nodes),/数据截至 2026\/10\/11 11:50|数据截至 2026-10-11 11:50/);assert.doesNotMatch(text(nodes),/12:00/);
 for(const state of ['missing_today','missing_baseline','partial_baseline','no_complete_run','no_comparable_cards']){
  const missing=harness().render('AgentInsightBrief',{...props,insight:{...insight,comparisons:[{label:'相比昨天',state,compared_count:0,growth_count:0,note:'缺少可比记录。'}]}});
  assert.doesNotMatch(text(missing),/0 项增长|0 项可比/);assert.match(text(missing),/缺少可比记录/);
 }
 const withoutDate=harness().render('AgentInsightBrief',{...props,insight:{...insight,freshness:{as_of:insight.freshness.as_of}}});assert.doesNotMatch(text(withoutDate),/数据截至/);
});

test('candidate names use reviewed cards and numeric rates distinguish interval changes from normalized rate',()=>{
 const nodes=harness().render();
 assert.match(text(nodes),/已审宠物领巾/);assert.match(text(nodes),/\+20件/);assert.match(text(nodes),/\+20%/);assert.match(text(nodes),/折算 20 件 \/ 24h/);
 assert.doesNotMatch(text(nodes),/不可信替代标题/);
});

test('unavailable growth rate stays absent and provisional identity remains visibly qualified',()=>{
 const nodes=harness().render('AgentInsightBrief',{...props,insight:{...insight,candidates:[{...candidate,growth_rate:null,rate24:null,basis:'provisional_title_image'}]}});
 assert.doesNotMatch(text(nodes),/%|24h/);assert.match(text(nodes),/同名同图线索，商品身份仍需核对/);
});

test('invalid candidate cross-shop, wrong run or missing baseline IDs never acquire reviewed names',()=>{
 const candidates=[{...candidate,observation_id:21},{...candidate,previous_observation_id:21},{...candidate,run_id:'run-other'},{...candidate,previous_run_id:'run-other'},{...candidate,previous_observation_id:12},{...candidate,previous_observation_id:null}];
 const h=harness(),evidence=h.exports.insightEvidence(insight,queries,snapshot,A);
 assert.equal(h.exports.insightCandidates({...insight,candidates},evidence).length,0);
});

test('candidate priorities are deduplicated and concise while zero metric stays zero',()=>{
 const nodes=harness().render('AgentInsightBrief',{...props,insight:{...insight,candidates:[candidate,candidate]}});
 assert.equal(nodes.filter(node=>node.type==='li').length,1);
 const metrics=nodes.find(node=>node.props?.className==='agent-insight-metrics');
 assert.match(text(metrics),/快速增长0/);
});

test('structured diagnostics never appear in visible insight copy',()=>{
 const bad='{"secret":"private-debug-data"}';
 const nodes=harness().render('AgentInsightBrief',{...props,insight:{...insight,summary:bad,metrics:[{label:bad,value:bad}],comparisons:[{label:bad,note:bad}],candidates:[{...candidate,reason:bad}],limitations:[bad]}});
 assert.doesNotMatch(text(nodes),/secret|private-debug-data|\{|\}/);
});

test('shop choice always sends a fixed readonly exact-name question and ignores an injected operation message',()=>{
 const sent=[],nodes=harness().render('AgentShopChoices',{choices:[{label:'甲店',category:'宠物',message:'采集甲店'}],onSend:message=>sent.push(message)});
 nodes.find(node=>node.type==='button').props.onClick();assert.deepEqual(sent,['查看「甲店」最近的数据情况']);
 assert.doesNotMatch(text(nodes),/采集甲店/);
});

test('busy shop choices cannot send; search and category intersect without source mutations',()=>{
 const choices=Array.from({length:8},(_,i)=>({label:`合成${i}店`,category:i%2?'宠物':'二次元',message:'不使用'})),original=JSON.stringify(choices),sent=[];
 const h=harness();let nodes=h.render('AgentShopChoices',{choices,onSend:message=>sent.push(message),busy:true});
 assert.equal(nodes.filter(node=>node.type==='button').every(node=>node.props.disabled),true);nodes.find(node=>node.type==='button').props.onClick();assert.equal(sent.length,0);
 nodes=h.render('AgentShopChoices',{choices,onSend:message=>sent.push(message)});
 nodes.find(node=>node.type==='input').props.onChange({target:{value:'合成1'}});nodes.find(node=>node.type==='select').props.onChange({target:{value:'宠物'}});
 nodes=h.render('AgentShopChoices',{choices,onSend:message=>sent.push(message)});assert.equal(nodes.filter(node=>node.type==='button').length,1);assert.match(text(nodes.filter(node=>node.type==='button')),/合成1店/);
 nodes.find(node=>node.type==='select').props.onChange({target:{value:'二次元'}});nodes=h.render('AgentShopChoices',{choices,onSend:message=>sent.push(message)});assert.equal(nodes.filter(node=>node.type==='button').length,0);assert.match(text(nodes),/没有找到/);
 assert.equal(JSON.stringify(choices),original);
});

const decision={headline:'先核对这款的增长，再决定是否持续跟踪。',comparison_key:'yesterday',evidence_state:'verification_needed',items:[{observation_id:11,state:'verify',label:'先核验',reason:'两日出现增长，商品身份还需要确认。'}],gaps:['商品身份尚未核对。'],next_question:'要先核对这款的商品身份吗？'};

test('decision presents a short conclusion and gaps while coverage and duplicate rankings stay folded',()=>{
 const nodes=harness().render('AgentInsightBrief',{...props,insight:{...insight,decision}});
 assert.match(text(nodes),/先核对这款的增长/);assert.match(text(nodes),/商品身份尚未核对/);
 const details=nodes.find(node=>node.type==='details'&&node.props.className==='agent-insight-evidence');assert.ok(details);assert.notEqual(details.props.open,true);
 assert.equal(nodes.some(node=>node.props?.className==='agent-insight-priorities'),false);
 assert.equal(nodes.find(node=>node.type==='DataComponent').props.sourceRows.length,4);
 assert.match(text(nodes.find(node=>node.props?.className==='agent-decision-context')),/10月10日 → 10月11日/);
});

test('decision annotations reject reordered IDs, missing baselines and unsupported follow claims',()=>{
 const h=harness(),evidence=h.exports.insightEvidence(insight,queries,snapshot,A);
 assert.equal(h.exports.insightDecision({...insight,decision},evidence).items[0].row,rows[0]);
 const invalid=[{...decision,comparison_key:'other'},{...decision,items:[{...decision.items[0],observation_id:21}]},{...decision,items:[decision.items[0],decision.items[0]]},{...decision,headline:'{"debug":"x"}'},{...decision,gaps:['{"debug":"x"}']},{...decision,evidence_state:'no_growth'},{...decision,evidence_state:'tracking_candidates'}];
 for(const value of invalid)assert.equal(h.exports.insightDecision({...insight,decision:value},evidence),null);
 const follow={...decision,evidence_state:'tracking_candidates',items:[{...decision.items[0],state:'follow',label:'值得跟踪'}]};
 const current={...insight,freshness:{...insight.freshness,today:'2026-10-11'},decision:follow};
 assert.equal(h.exports.insightDecision(current,evidence).items[0].decisionState,'follow');
 for(const changes of [{freshness:{...current.freshness,today:'2026-10-12'}},{candidates:[{...candidate,basis:'provisional_title_image'}]},{candidates:[{...candidate,previous_observation_id:21}]},{candidates:[{...candidate,delta:0}]},{candidates:[{...candidate,to_date:'2026-10-09'}]},{candidates:[{...candidate,identity_confirmed:false}]}])assert.equal(h.exports.insightDecision({...current,...changes},evidence),null);
 const second={...candidate,observation_id:12,previous_observation_id:2};
 assert.equal(h.exports.insightDecision({...insight,candidates:[candidate,second],decision:{...decision,items:[{...decision.items[0],observation_id:12},decision.items[0]]}},evidence),null);
});

test('missing and no-growth decisions cannot manufacture zero growth or a candidate from sales ranking',()=>{
 for(const state of ['data_needed','no_growth']){
  const value={...insight,candidates:[],top_sales:[candidate],comparisons:[{comparison:'yesterday',label:'今天对比昨天',from_date:'2026-10-10',to_date:'2026-10-11',state:'missing_today',compared_count:0,growth_count:0,note:'缺少今天完整记录。'}],decision:{...decision,evidence_state:state,items:[],headline:'暂不能给出跟踪建议。',gaps:['缺少今天完整记录。']}};
  const h=harness(),nodes=h.render('AgentInsightBrief',{...props,insight:value});assert.match(text(nodes),/暂不能给出跟踪建议/);assert.doesNotMatch(text(nodes),/0 项增长|0 项可比|优先关注/);assert.equal(h.exports.insightDecision(value,h.exports.insightEvidence(value,queries,snapshot,A)).items.length,0);
 }
});

test('image annotations show exact dates, preserve zero-base unknown rate and qualify provisional identity',()=>{
 const h=harness(),evidence=h.exports.insightEvidence(insight,queries,snapshot,A),value={...insight,candidates:[{...candidate,growth_rate:null,basis:'provisional_title_image'}],decision};
 const item=h.exports.insightDecision(value,evidence).items[0],nodes=h.render('AgentDecisionFacts',{item,comparison:insight.comparisons[0]});
 assert.match(text(nodes),/10月10日 → 10月11日 · 展示数变化/);assert.match(text(nodes),/\+20件/);assert.match(text(nodes),/同名同图 · 身份待核对/);assert.doesNotMatch(text(nodes),/%|值得跟踪|商品编号已核对/);
});
