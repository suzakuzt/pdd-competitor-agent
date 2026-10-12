import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as daily from '../src/content/dashboard/agent-daily-model.js';
import * as images from '../src/content/dashboard/verified-image.js';
import * as names from '../src/content/dashboard/product-display-name.js';
import * as pdd from '../src/content/dashboard/pdd-model.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const source=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/AgentDailyBrief.jsx'),'utf8');
const A='shop_'+'a'.repeat(24),B='shop_'+'b'.repeat(24),OTHER='shop_'+'c'.repeat(24),SHA='a'.repeat(64);
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children||'');
const today=daily.dailyBeijingDate(),previous=new Date(Date.parse(today+'T00:00:00Z')-86400000).toISOString().slice(0,10);
const snapshot={id:'reviewed-daily-fixture',generatedAt:today+'T03:00:00Z'};
const fixture=()=>{
 const runs=[{shop_id:A,run_id:'run-a',status:'complete',end_boundary_observed:true,observed_to:today+'T02:00:00Z'},
  {shop_id:A,run_id:'old-a',status:'complete',end_boundary_observed:true,observed_to:previous+'T02:00:00Z'},
  {shop_id:B,run_id:'run-b',status:'complete',end_boundary_observed:true,observed_to:today+'T02:30:00Z'},
  {shop_id:B,run_id:'old-b',status:'complete',end_boundary_observed:true,observed_to:previous+'T02:30:00Z'}];
 const row=(observation_id,run_id,title,value,goods_id)=>({observation_id,run_id,title,goods_id,identity_status:goods_id?'unique_goods_id':'provisional',sales_label:'已拼',sales_unit:'件',sales_precision:'exact_display',sales_value:value,sales_raw:`已拼${value}件`,image_url:'https://img.example.test/'+title,image_content_status:'verified_local',asset_sha256:SHA});
 const rows=[row(11,'run-a','甲商品吧唧',120,'10001'),row(1,'old-a','甲商品吧唧',100,'10001'),row(21,'run-b','乙商品立牌',40,null),row(2,'old-b','乙商品立牌',20,null)];
 const queries={runs:{rows:runs},observations:{rows},shops:{rows:[{shop_id:A,shop_name:'甲店'},{shop_id:B,shop_name:'乙店'}]},image_assets:{rows:[{integrity_status:'verified_local',sha256:SHA,data_url:'/__pdd_image/'+SHA}]}};
 const make=(sid,observation_id,old_id,run_id,oldrun,current,old,basis)=>({shop_id:sid,shop_name:'模型伪造店',observation_id,run_id,previous_observation_id:old_id,previous_run_id:oldrun,title:'模型伪造商品',card:{title:'模型伪造商品',data_url:'https://evil.test/a.png'},growth:{previous_value:old,current_value:current,delta:current-old,growth_rate:(current-old)/old,basis,identity_confirmed:basis==='confirmed_goods_id',from_date:previous,to_date:today,comparison:'yesterday',rapid_growth:true}});
 const report={date:today,generated_at:today+'T03:30:00Z',snapshot:{id:snapshot.id,generated_at:snapshot.generatedAt},summary:'已核对两家店，甲商品有增长，乙商品需要核对身份。成本待补，暂不能判断盈利。',next_question:'想先跟进哪款？请补进货成本与试卖目标。',shops:[{shop_id:A,shop_name:'模型伪造店',latest_date:today,comparable:true,change_summary:'1款展示数增长',gaps:['成本待补']},{shop_id:B,latest_date:today,comparisons:[{key:'yesterday',state:'available',compared_count:1,growth_count:1,note:'同图身份待核对'}]}],candidates:[make(A,11,1,'run-a','old-a',120,100,'confirmed_goods_id')],provisional_candidates:[make(B,21,2,'run-b','old-b',40,20,'provisional_title_image')],limitations:['展示数变化不是核实订单。']};
 return {queries,report,payload:{status:'ready',report_current:true,profile:{enabled:true,category_label:'二次元',shop_ids:[A,B],shop_names:['甲店','乙店']},report}};
};

function harness(data,{responses=[],fetcher}={}){
 let cursor=0,effectCursor=0;const states=[],effects=[],pending=[],calls=[],timers=new Map();let nextTimer=0;
 const react={useMemo:fn=>fn(),useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];},useEffect(fn,deps){const index=effectCursor++,old=effects[index];if(!old||deps.some((value,i)=>value!==old.deps[i])){old?.cleanup?.();effects[index]={deps};pending.push(()=>{effects[index].cleanup=fn();});}}};
 const jsx=(type,props)=>({type,props}),exports={};
 const modules={'agent-daily-model.js':daily,'verified-image.js':images,'product-display-name.js':names,'pdd-model.js':pdd};
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{DataComponent:'DataComponent',useDataApp:()=>({queries:data.queries,snapshot})}:modules[path.basename(id)]||{},Map,Set,Date,Number,String,Object,Array,Boolean,AbortController,
  setTimeout(fn,ms){timers.set(++nextTimer,{fn,ms});return nextTimer;},clearTimeout(id){timers.delete(id);},async fetch(url,options){calls.push({url,options});if(fetcher)return fetcher(url,options);const value=responses.shift();if(value instanceof Error)throw value;return {ok:true,json:async()=>value};}};
 vm.runInNewContext(compiler.transform(source,{commonjs:true}),context);
 const collect=(node,nodes)=>{if(Array.isArray(node)){node.forEach(item=>collect(item,nodes));return;}if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children,nodes);};
 return {calls,timers,async flush(){for(let i=0;i<6;i++)await Promise.resolve();},render(props={}){cursor=0;effectCursor=0;const nodes=[];collect(exports.AgentDailyBrief({active:true,...props}),nodes);for(const effect of pending.splice(0))effect();return nodes;},tick(){const [key,value]=timers.entries().next().value||[];if(value){timers.delete(key);value.fn();}},dispose(){effects.forEach(effect=>effect.cleanup?.());}};
}

test('multi-shop report binds original cards and baseline rows, ignoring model replacement card and names',()=>{
 const data=fixture(),value=daily.dailyBriefView(data.payload,data.queries,snapshot);
 assert.equal(value.fresh,true);assert.equal(value.candidates.length,2);assert.equal(value.candidates[0].row,data.queries.observations.rows[0]);assert.equal(value.candidates[0].shopName,'甲店');assert.equal(value.candidates[0].label,'有增长，值得观察');assert.equal(value.candidates[1].label,'需要核对身份');assert.equal(value.sourceRows.length,4);assert.equal(value.sourceRuns.length,4);assert.equal(value.sourceRows.some(row=>'delta' in row||row.title==='模型伪造商品'),false);
});
test('formal competitor_shops metadata binds daily evidence without a fabricated shops query',()=>{
 const data=fixture(),queries={...data.queries,competitor_shops:data.queries.shops};delete queries.shops;
 const value=daily.dailyBriefView(data.payload,queries,snapshot);assert.equal(value.candidates.length,2);assert.equal(value.candidates[0].shopName,'甲店');assert.equal(value.candidates[0].row,data.queries.observations.rows[0]);assert.equal(value.shops.length,2);assert.equal(value.shops[1].name,'乙店');assert.equal('shops' in queries,false);
});
test('formal and compatibility metadata conflicts or duplicate identities cannot select a name',()=>{
 const data=fixture(),queries={...data.queries,competitor_shops:{rows:[{shop_id:A,shop_name:'不同店名'},{shop_id:B,shop_name:'乙店'}]}};
 let value=daily.dailyBriefView(data.payload,queries,snapshot);assert.equal(value.candidates.length,1);assert.equal(value.candidates[0].shopId,B);assert.equal(value.shops[0].name,'店铺名称待核对');
 queries.competitor_shops.rows[0].shop_name='甲店';queries.competitor_shops.rows.push(queries.competitor_shops.rows[0]);value=daily.dailyBriefView(data.payload,queries,snapshot);assert.equal(value.candidates.length,1);assert.equal(value.candidates[0].shopId,B);
});
test('snapshot id and timestamp mismatches show dated explanation without borrowing current images',()=>{
 for(const version of [{id:'different',generatedAt:snapshot.generatedAt},{...snapshot,generatedAt:'old'}]){
  const data=fixture(),value=daily.dailyBriefView(data.payload,data.queries,version);assert.equal(value.status,'snapshot_changed');assert.equal(value.candidates.length,0);assert.equal(value.shops.length,0);assert.equal(value.sourceRows.length,0);assert.equal(value.date,today);
 }
});
test('report profile scope changes and foreign shop or run references cannot bind a candidate',()=>{
 const data=fixture();
 const changed=daily.dailyBriefView({...data.payload,profile:{...data.payload.profile,shop_ids:[A,OTHER]}},data.queries,snapshot);assert.equal(changed.status,'scope_changed');assert.equal(changed.summary,'');assert.equal(changed.candidates.length,0);
 for(const changes of [{shop_id:B},{shop_id:OTHER},{run_id:'run-b'},{observation_id:21},{observation_id:999}]){
  const report={...data.report,candidates:[{...data.report.candidates[0],...changes}],provisional_candidates:[]};assert.equal(daily.dailyBriefView({...data.payload,report},data.queries,snapshot).candidates.length,0);
 }
});
test('ambiguous original rows or duplicate run identity reject binding rather than selecting first',()=>{
 const data=fixture();
 for(const query of [{...data.queries,observations:{rows:[...data.queries.observations.rows,data.queries.observations.rows[0]]}},{...data.queries,runs:{rows:[...data.queries.runs.rows,data.queries.runs.rows[0]]}},{...data.queries,shops:{rows:[...data.queries.shops.rows,data.queries.shops.rows[0]]}}])assert.equal(daily.dailyBriefView({...data.payload,report:{...data.report,provisional_candidates:[]}},query,snapshot).candidates.length,0);
});
test('partial baseline, bad dates or fabricated arithmetic lose growth claims and follow label',()=>{
 const data=fixture(),candidate=data.report.candidates[0];
 for(const growth of [{...candidate.growth,delta:999},{...candidate.growth,current_value:999},{...candidate.growth,to_date:previous},{...candidate.growth,from_date:today}]){
  const value=daily.dailyBriefView({...data.payload,report:{...data.report,candidates:[{...candidate,growth}],provisional_candidates:[]}},data.queries,snapshot).candidates[0];assert.equal(value.growth,null);assert.equal(value.label,'补充可比数据');
 }
 const query={...data.queries,runs:{rows:data.queries.runs.rows.map(run=>run.run_id==='old-a'?{...run,status:'partial'}:run)}};assert.equal(daily.dailyBriefView(data.payload,query,snapshot).candidates[0].growth,null);
});
test('exact goods identity or same-title source-image evidence is required and false rates stay absent',()=>{
 const data=fixture();
 const query={...data.queries,observations:{rows:data.queries.observations.rows.map(row=>row.observation_id===1?{...row,goods_id:'different'}:row)}};assert.equal(daily.dailyBriefView(data.payload,query,snapshot).candidates[0].growth,null);
 const second={...data.queries,observations:{rows:data.queries.observations.rows.map(row=>row.observation_id===2?{...row,image_url:'https://else.test/image'}:row)}};assert.equal(daily.dailyBriefView(data.payload,second,snapshot).candidates[1].growth,null);
 const report={...data.report,candidates:[{...data.report.candidates[0],growth:{...data.report.candidates[0].growth,growth_rate:999}}]};assert.equal(daily.dailyBriefView({...data.payload,report},data.queries,snapshot).candidates[0].growth.rate,null);
});
test('zero baseline keeps interval increase but never creates an infinite or supplied percent',()=>{
 const data=fixture(),queries={...data.queries,observations:{rows:data.queries.observations.rows.map(row=>row.observation_id===1?{...row,sales_value:0,sales_raw:'已拼0件'}:row)}};
 const candidate={...data.report.candidates[0],growth:{...data.report.candidates[0].growth,previous_value:0,delta:120,growth_rate:999}};
 const value=daily.dailyBriefView({...data.payload,report:{...data.report,candidates:[candidate]}},queries,snapshot).candidates[0];assert.equal(value.growth.delta,120);assert.equal(value.growth.rate,null);
});
test('yesterday report is retained with its original date and never marked as today fresh',()=>{
 const data=fixture(),value=daily.dailyBriefView({...data.payload,report:{...data.report,date:previous}},data.queries,snapshot);assert.equal(value.fresh,false);assert.equal(value.date,previous);
 assert.equal(daily.dailyBeijingDate('2026-10-10T17:00:00Z'),'2026-10-11');assert.equal(daily.dailyBeijingDate('2026-10-10T15:00:00Z'),'2026-10-10');
 assert.equal(daily.dailyDate('2026-02-31'),'');assert.equal(daily.dailyDate('2026-11-01T00:00:00Z'),'');
});
test('active workbench reads daily report automatically and polls running at 20 seconds, ready at one minute',async()=>{
 const data=fixture(),h=harness(data,{responses:[{...data.payload,status:'running',report:null},data.payload]});
 h.render();await h.flush();let nodes=h.render();assert.equal(h.calls.length,1);assert.equal(h.calls[0].url,'/__pdd_agent_daily');assert.equal(h.calls[0].options.method,undefined);assert.equal(h.calls[0].options.body,undefined);assert.equal([...h.timers.values()][0].ms,20000);assert.match(text(nodes),/正在综合核对|我正在比较多家店铺/);
 h.tick();await h.flush();nodes=h.render();assert.match(text(nodes),/今日已核对/);assert.equal([...h.timers.values()][0].ms,60000);assert.equal(nodes.filter(node=>node.type==='img').length,2);assert.equal(nodes.find(node=>node.type==='DataComponent').props.sourceRows[0],data.queries.observations.rows[0]);h.dispose();
});
test('inactive or unmounted workbench aborts in-flight read and stops polling without a new task',async()=>{
 const data=fixture();let finish;
 const h=harness(data,{fetcher:()=>new Promise(resolve=>finish=resolve)});h.render({active:false});assert.equal(h.calls.length,0);h.render({active:true});assert.equal(h.calls.length,1);const signal=h.calls[0].options.signal;
 h.render({active:false});assert.equal(signal.aborted,true);finish({ok:true,json:async()=>data.payload});await h.flush();assert.equal(h.timers.size,0);assert.doesNotMatch(text(h.render({active:false})),/甲商品/);h.dispose();
});
test('network failure retains original report date with stale label and disables decision actions',async()=>{
 const data=fixture(),h=harness(data,{responses:[data.payload,new Error('secret diagnostic')]});h.render();await h.flush();h.render();h.tick();await h.flush();const nodes=h.render({onAsk(){throw new Error('must not submit');}});
 assert.match(text(nodes),/上次跟品简报|上次结果/);assert.match(text(nodes),new RegExp(today));assert.match(text(nodes),/本轮简报暂未完成/);assert.doesNotMatch(text(nodes),/今日已核对|secret diagnostic/);assert.equal(nodes.filter(node=>node.type==='button'&&['评估这款','纳入关注'].includes(text(node))).every(node=>node.props.disabled),true);nodes.find(node=>node.type==='button'&&text(node)==='评估这款').props.onClick();h.dispose();
});
test('decision actions only hand precise shop, reviewed title and reference to Agent draft',async()=>{
 const data=fixture(),h=harness(data,{responses:[data.payload]}),asked=[];h.render();await h.flush();const nodes=h.render({onAsk:(...args)=>asked.push(args)});
 nodes.find(node=>node.type==='button'&&text(node)==='评估这款').props.onClick();nodes.find(node=>node.type==='button'&&text(node)==='纳入关注').props.onClick();
 assert.equal(asked.length,2);assert.equal(asked[0][1],11);assert.equal(asked[0][2],A);assert.match(asked[0][0],/「甲店」的「甲商品吧唧」/);assert.match(asked[0][0],/进货成本、运费和试卖目标/);assert.match(asked[1][0],/先让我核对.*再确认保存/);assert.equal(h.calls.length,1);assert.doesNotMatch(text(nodes),/已关注|已保存|模型伪造商品|模型伪造店/);h.dispose();
});
test('untrusted structured copy is suppressed and multi-shop detail remains collapsed',async()=>{
 const data=fixture();data.payload.report={...data.report,summary:'结论已整理。\n```json\n{"secret":"private"}\n```',limitations:['{"secret":"private"}'],next_question:'请补成本。'};
 const h=harness(data,{responses:[data.payload]});h.render();await h.flush();const nodes=h.render();assert.doesNotMatch(text(nodes),/secret|private|```|\{|\}/);assert.match(text(nodes),/成本待补 · 暂不能判断盈利/);const shops=nodes.find(node=>node.type==='details'&&node.props.className==='agent-daily-shops');assert.ok(shops);assert.notEqual(shops.props.open,true);assert.equal(nodes.find(node=>node.type==='table').props.children[1].props.children.length,2);h.dispose();
});
test('only three primary cards appear initially while expanded candidates retain reviewed order and identity',async()=>{
 const data=fixture(),original=data.report.candidates[0];
 for(let n=2;n<=4;n++){
  const row={...data.queries.observations.rows[0],observation_id:10+n,title:`甲${n}商品吧唧`,goods_id:String(10000+n)};
  const old={...data.queries.observations.rows[1],observation_id:100+n,title:row.title,goods_id:row.goods_id};
  data.queries.observations.rows.push(row,old);data.report.candidates.push({...original,observation_id:row.observation_id,previous_observation_id:old.observation_id});
 }
 const h=harness(data,{responses:[data.payload]});h.render();await h.flush();let nodes=h.render();assert.equal(nodes.filter(node=>node.type==='article').length,3);assert.match(text(nodes),/查看其余 2 款/);nodes.find(node=>node.type==='button'&&/查看其余/.test(text(node))).props.onClick();nodes=h.render();assert.equal(nodes.filter(node=>node.type==='article').length,5);assert.deepEqual(nodes.filter(node=>node.type==='strong').map(text),['甲商品吧唧','甲2商品吧唧','甲3商品吧唧','甲4商品吧唧','乙商品立牌']);assert.match(text(nodes.filter(node=>node.type==='article').at(-1)),/乙商品立牌.*需要核对身份/);h.dispose();
});
test('observed shops without published records remain in coverage using verified profile names',()=>{
 const data=fixture();data.payload.profile.shop_ids.push(OTHER);data.payload.profile.shop_names.push('尚无采集店');data.report.covered_shop_ids=[A,B,OTHER];data.report.shops.push({shop_id:OTHER,shop_name:'模型不能提供此名称',latest_date:null,comparisons:[],summary:'尚无已发布商品记录，暂不能判断增长。'});
 const value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.shops.length,3);assert.equal(value.shops[2].name,'尚无采集店');assert.equal(value.shops[2].date,'');assert.equal(value.shops[2].comparable,false);assert.match(value.shops[2].gap,/尚无已发布商品记录/);
});
test('today versus day-before coverage is usable but recent old intervals do not become today comparable',()=>{
 const data=fixture();data.report.shops[0].comparable=undefined;data.report.shops[0].comparisons=[{key:'yesterday',state:'missing_baseline',to_date:today,note:'缺昨日完整记录'},{key:'day_before',state:'available',to_date:today,compared_count:1,growth_count:1},{key:'recent',state:'available',to_date:previous,compared_count:10,growth_count:8}];
 let value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.shops[0].comparable,true);
 data.report.shops[0].comparisons[1].state='missing_baseline';value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.shops[0].comparable,false);assert.match(value.shops[0].gap,/缺昨日完整记录/);
});
test('unverified image assets never use remote candidate images or original URLs as saved thumbnails',async()=>{
 const data=fixture();data.queries.image_assets.rows[0].integrity_status='unverified';
 const h=harness(data,{responses:[data.payload]});h.render();await h.flush();const nodes=h.render();assert.equal(nodes.filter(node=>node.type==='img').length,0);assert.match(text(nodes),/主图待补/);h.dispose();
});
test('needs-scope reply offers an Agent draft and never starts collection or hides a cached old scope',async()=>{
 const data=fixture(),payload={...data.payload,status:'needs_scope',profile:{enabled:false,shop_ids:[],category_label:''}};
 const h=harness(data,{responses:[payload]}),asked=[];h.render();await h.flush();const nodes=h.render({onAsk:message=>asked.push(message)});assert.equal(nodes.filter(node=>node.type==='img').length,0);assert.equal(nodes.filter(node=>node.type==='article').length,0);nodes.find(node=>node.type==='button'&&/交给 Agent 设置/.test(text(node))).props.onClick();assert.deepEqual(asked,['帮我设置每日观察清单，先列出可选分类和店铺。']);assert.equal(h.calls.length,1);assert.doesNotMatch(text(nodes),/已采集|甲商品/);h.dispose();
});
test('bounded read timeout preserves communication and retries later without parallel submissions',async()=>{
 const data=fixture(),h=harness(data,{fetcher:(_url,options)=>new Promise((_resolve,reject)=>options.signal.addEventListener('abort',()=>reject(Object.assign(new Error('timed out'),{name:'AbortError'}))))});
 h.render();assert.equal([...h.timers.values()][0].ms,15000);h.tick();await h.flush();const nodes=h.render();assert.match(text(nodes),/本轮简报暂未完成/);assert.equal(h.calls.length,1);assert.equal([...h.timers.values()][0].ms,60000);h.dispose();
});
const trial=(number=1,changes={})=>({trial_id:`aaaaaaaa-aaaa-aaaa-aaaa-${String(number).padStart(12,'0')}`,revision:1,name:'甲吧唧试卖'+number,shop_id:A,observation_id:11,status:'testing',summary:'计划每单贡献 3 元；自填支付订单 8/10 目标；用户记录结余 18 元',user_input_only:true,platform_verified:false,actual:{paid_orders:8,net_receipts:'80',period_start:previous,period_end:today},...changes});
test('trial progress labels user-entered results and actual periods, with three summaries then expansion',async()=>{
 const data=fixture();data.report.trials=Array.from({length:5},(_,index)=>trial(index+1));data.report.followed=[{shop_id:A,observation_id:11,run_id:'run-a',title:'不借用标题',added_at:today+'T03:00:00Z'}];
 const h=harness(data,{responses:[data.payload]});h.render();await h.flush();let nodes=h.render();assert.match(text(nodes),/此原卡已关注/);assert.match(text(nodes),/已关注 1 张原卡/);assert.match(text(nodes),/你的试卖记录 · 用户录入/);assert.match(text(nodes),new RegExp(`${previous} → ${today}`));assert.equal(nodes.filter(node=>node.props?.className==='agent-daily-trial').length,3);assert.doesNotMatch(text(nodes),/已每天更新|已验证利润/);
 nodes.find(node=>node.type==='button'&&/查看其余 2 份试卖记录/.test(text(node))).props.onClick();nodes=h.render();assert.equal(nodes.filter(node=>node.props?.className==='agent-daily-trial').length,5);h.dispose();
});
test('trial progress callbacks carry exact trial revision and original card separately from daily candidates',async()=>{
 const data=fixture();data.report.trials=[trial(),trial(2,{observation_id:1,actual:{paid_orders:null,net_receipts:null,period_start:null,period_end:null}})];
 const h=harness(data,{responses:[data.payload]}),asked=[];h.render();await h.flush();const nodes=h.render({onAsk:(...args)=>asked.push(args)});nodes.find(node=>node.type==='button'&&text(node)==='核对预期').props.onClick();nodes.find(node=>node.type==='button'&&text(node)==='补实际结果').props.onClick();
 assert.match(asked[0][0],/「甲店」关联的试品「甲吧唧试卖1」/);assert.equal(asked[0][1],undefined);assert.equal(asked[0][2],A);assert.deepEqual({...asked[0][3]},{trial_id:trial().trial_id,revision:1,shop_id:A,observation_id:11});assert.equal(asked[1][1],undefined);assert.equal(asked[1][2],A);assert.deepEqual({...asked[1][3]},{trial_id:trial(2).trial_id,revision:1,shop_id:A,observation_id:1});assert.match(asked[1][0],/等我确认再保存/);assert.match(text(nodes),/实际记录期间待补/);assert.equal(h.calls.length,1);h.dispose();
});
test('a trial with invalid original-card reference cannot submit an actionable handoff',async()=>{
 const data=fixture();data.report.trials=[trial(1,{observation_id:'11'}),trial(2,{observation_id:null})];
 const h=harness(data,{responses:[data.payload]}),asked=[];h.render();await h.flush();const nodes=h.render({onAsk:(...args)=>asked.push(args)});const buttons=nodes.filter(node=>node.type==='button'&&text(node)==='核对预期');assert.equal(buttons.length,2);assert.equal(buttons.every(node=>node.props.disabled),true);buttons.forEach(node=>node.props.onClick());assert.equal(asked.length,0);h.dispose();
});
test('trial scope and user-input declaration are enforced and foreign original watch rows cannot be borrowed',()=>{
 const data=fixture();data.report.trials=[trial(),trial(2,{shop_id:OTHER}),trial(3,{platform_verified:true}),trial(4,{user_input_only:false}),trial(5,{trial_id:'internal-json-code'})];data.report.followed=[{shop_id:B,observation_id:11,run_id:'run-a'},{shop_id:A,observation_id:1,run_id:'wrong-run'}];
 const value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.trials.length,1);assert.equal(value.followed.length,0);
});
test('trial summaries remain useful with no growth candidates and do not infer actual orders from competitor growth',async()=>{
 const data=fixture();data.report.candidates=[];data.report.provisional_candidates=[];data.report.trials=[trial(1,{summary:'待补实际订单、回款和成本；不能判断实际盈利。',actual:{}})];
 const h=harness(data,{responses:[data.payload]});h.render();await h.flush();const nodes=h.render();assert.match(text(nodes),/本轮暂无可核对的增长候选/);assert.match(text(nodes),/待补实际订单、回款和成本/);assert.equal(nodes.filter(node=>node.props?.className==='agent-daily-trial').length,1);assert.equal(nodes.filter(node=>node.type==='button'&&text(node)==='补实际结果').length,1);assert.doesNotMatch(text(nodes),/实际支付20|自填支付订单20/);h.dispose();
});
test('collection schedule displays its independent actual target count and blocked state',()=>{
 const data=fixture();data.report.collection_plan={enabled:true,time:'09:30',blocked:false,shop_ids:[A]};let value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.collectionPlan.label,'每日采集 09:30已启用');assert.equal(value.collectionPlan.count,1);assert.equal(value.shopCount,2);
 data.report.collection_plan.blocked={reason:'do not expose'};value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.collectionPlan.label,'每日采集异常暂停');data.report.collection_plan={enabled:false,time:'99:99',blocked:false,shop_ids:[]};value=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(value.collectionPlan.label,'每日采集未启用');
});
test('a snapshot mismatch cannot make trial or cost write-intent drafts actionable',async()=>{
 const data=fixture();data.report.snapshot={...data.report.snapshot,id:'stale'};data.report.trials=[trial()];const h=harness(data,{responses:[data.payload]}),asked=[];h.render();await h.flush();const nodes=h.render({onAsk:(...args)=>asked.push(args)});
 assert.doesNotMatch(text(nodes),/今日已核对/);const button=nodes.find(node=>node.type==='button'&&text(node)==='核对预期');assert.equal(button.props.disabled,true);button.props.onClick();assert.equal(asked.length,0);assert.equal(nodes.filter(node=>node.type==='img').length,0);h.dispose();
});
test('daily CSS and JSX compile through canonical runtime without protected source changes',()=>{
 compiler.parseCss(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/agent-daily.css'),'utf8'));assert.ok(compiler.transform(source,{commonjs:true}));
});

test('today selected previous complete date takes priority over missing yesterday and reports the actual two-day interval',async()=>{
 const data=fixture(),older=new Date(Date.parse(today+'T00:00:00Z')-2*86400000).toISOString().slice(0,10);
 const previousGroup={key:'previous',state:'available',from_date:older,to_date:today,comparison_days:2,fallback_used:true,compared_count:1,growth_count:1,rapid_count:0};
 data.report.shops[0]={...data.report.shops[0],gaps:[`缺少${previous}的完整采集，不借用其他日期。`],selected_comparison:previousGroup,comparisons:[{key:'yesterday',state:'missing_baseline',from_date:previous,to_date:today,note:'昨日缺完整采集'},previousGroup]};
 const view=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(view.shops[0].comparable,true);assert.equal(view.shops[0].interval,`${older} → ${today} · 间隔 2 天`);assert.equal(view.shops[0].days,2);assert.doesNotMatch(view.shops[0].gap,/缺少.*完整采集/);
 const h=harness(data,{responses:[data.payload]});h.render();await h.flush();const table=h.render().find(node=>node.type==='table');assert.match(text(table),new RegExp(`${older} → ${today} · 间隔 2 天`));assert.doesNotMatch(text(table),/不借用其他日期|单日增量/);h.dispose();
});
test('previous grouping works without selected field and an old recent interval cannot make today comparable',()=>{
 const data=fixture(),older=new Date(Date.parse(today+'T00:00:00Z')-2*86400000).toISOString().slice(0,10);
 data.report.shops[0].comparisons=[{key:'yesterday',state:'missing_baseline',to_date:today},{key:'previous',state:'available',from_date:older,to_date:today,compared_count:2,growth_count:1}];
 let view=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(view.shops[0].comparable,true);assert.equal(view.shops[0].days,2);
 data.report.shops[0].latest_date=previous;data.report.shops[0].selected_comparison={key:'recent',state:'available',from_date:older,to_date:previous,compared_count:2,growth_count:1};view=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(view.shops[0].comparable,false);assert.equal(view.shops[0].interval,`${older} → ${previous} · 间隔 1 天`);
});
test('candidate two-day increases keep the true interval total and duplicated title image clues lose the growth claim',()=>{
 const data=fixture(),older=new Date(Date.parse(today+'T00:00:00Z')-2*86400000).toISOString().slice(0,10);
 data.queries.runs.rows[1].observed_to=older+'T02:00:00Z';data.report.candidates[0].growth.from_date=older;data.report.candidates[0].growth.comparison='previous';
 const view=daily.dailyBriefView(data.payload,data.queries,snapshot);assert.equal(view.candidates[0].growth.days,2);assert.equal(view.candidates[0].growth.delta,20);
 data.queries.observations.rows.push({...data.queries.observations.rows[3],observation_id:99});assert.equal(daily.dailyBriefView(data.payload,data.queries,snapshot).candidates[1].growth,null);
});
