import test from 'node:test';
import assert from 'node:assert/strict';
import {marketPriceStats,marketReportView,marketReportSourceRows,marketGrowthRows,readAgentMarketReport} from '../src/content/dashboard/agent-market-report-model.js';
import {reportHarness,nodeText,reportResponse,settle} from './helpers/market-report-harness.mjs';
import {A,B,CID,snapshot,stats,noPrices,syntheticReport,syntheticQueries} from './helpers/market-report-fixture.mjs';

const clone=value=>JSON.parse(JSON.stringify(value));
const chartNodes=nodes=>nodes.filter(node=>node.type==='EvidenceChart');
const props=()=>({value:syntheticReport()});
const findButton=(nodes,label)=>nodes.find(node=>node.type==='button'&&nodeText(node)===label);
async function send(h,message,input={mode:'workspace',view:'warehouse',shopId:'',shopName:''}){let nodes=h.render(input);nodes.find(node=>node.type==='textarea').props.onChange({target:{value:message}});nodes=h.render(input);await nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});await settle();return h.render(input);}

test('price stats preserve null and zero and reject inconsistent ranges',()=>{
 assert.equal(marketPriceStats(noPrices).median,null);assert.equal(marketPriceStats(stats(0)).mean,0);
 for(const value of [{...stats(),mean:99},{...stats(),median:11},{...noPrices,median:0},{...stats(),count:-1},{...stats(),maximum:Infinity},{...stats(),p25:'12'}])assert.equal(marketPriceStats(value),null);
});
test('scope and reference identity must be exact; malformed and foreign entries cannot replace a shop',()=>{
 for(const alter of [r=>r.scope.shop_count=3,r=>r.scope.shops[1].shop_id=A,r=>r.shop_rows[1].shop_id=A,r=>r.shop_rows[1].shop_name='别家',r=>r.shop_rows[0].reference_date='2026-02-31',r=>r.scope.shops[0].shop_id='shop_BAD']){const r=syntheticReport();alter(r);assert.equal(marketReportView(r),null);}
 const r=syntheticReport();r.ip_rows[0].source_samples[0].shop_id='shop_'+'f'.repeat(24);assert.equal(marketReportView(r).groups.ip.length,0);
});
test('normal and coupon statistics, confirmed and provisional comparisons, and both sales channels stay separate',()=>{
 const view=marketReportView(syntheticReport());assert.equal(view.priceSummary.plain_display.median,12);assert.equal(view.priceSummary.coupon_display.median,null);assert.equal(view.growth[0].confirmed.growth_listing_count,1);assert.equal(view.growth[0].provisional.growth_listing_count,0);
 assert.equal(marketGrowthRows(view.growth[0],'confirmed')[0].growing,1);assert.deepEqual(marketGrowthRows(view.growth[0],'provisional'),[]);
 assert.deepEqual(view.shopRows[0].topGroups.map(group=>group.salesLabel),['已拼','已抢']);
 const bad=syntheticReport();bad.shop_rows[0].top_groups[0].products=[bad.shop_rows[0].top_products[1]];assert.equal(marketReportView(bad).shopRows[0].topGroups.length,1);
});
test('growth shares or malformed dates cannot become apparent growth evidence',()=>{
 const r=syntheticReport();r.growth_groups[0].confirmed.growth_share=.5;assert.equal(marketReportView(r).growth.length,0);
 r.growth_groups[0].confirmed.growth_share=1;r.growth_groups[0].to_date='2026-10-10';assert.equal(marketReportView(r).growth.length,0);
});
test('global, historical and comparison sources remain original rows within exact snapshot, shop and run',()=>{
 const queries=syntheticQueries(),view=marketReportView(syntheticReport()),source=marketReportSourceRows(view,queries,snapshot);assert.deepEqual(source.rows.map(row=>row.observation_id),[1,2,3]);assert.equal(source.rows[0],queries.observations.rows[0]);
 assert.deepEqual(marketReportSourceRows(view,queries,snapshot,null,{historical:true}).rows.map(row=>row.observation_id),[1,2,3,4]);
 assert.deepEqual(marketReportSourceRows(view,queries,snapshot,view.growth[0]).rows.map(row=>row.observation_id),[1,4]);assert.equal(marketReportSourceRows(view,queries,{...snapshot,id:'old'}).matched,false);
 const replaced=syntheticQueries();replaced.observations.rows[0]={...replaced.observations.rows[0],run_id:'run-old'};assert.deepEqual(marketReportSourceRows(view,replaced,snapshot).rows.map(row=>row.observation_id),[2,3]);
 const duplicate=syntheticQueries();duplicate.observations.rows.push(duplicate.observations.rows[0]);assert.deepEqual(marketReportSourceRows(view,duplicate,snapshot).rows.map(row=>row.observation_id),[2,3]);
});
test('report reader is fixed GET only and refuses a false complete envelope',async()=>{
 const requests=[];const reply=await readAgentMarketReport(async(url,options)=>{requests.push({url,options});return reportResponse({status:'complete',report:syntheticReport()});});assert.equal(reply.status,'complete');assert.equal(requests[0].url,'/__pdd_agent_market_report');assert.equal(requests[0].options.method,undefined);assert.equal(requests[0].options.body,undefined);
 await assert.rejects(()=>readAgentMarketReport(async()=>reportResponse({status:'complete',report:{}})),/店铺范围/);
});
test('canonical report JSX contains evidence charts, price currency, null gaps and no invented forecast',async()=>{
 const h=await reportHarness({queries:syntheticQueries(),snapshot}),nodes=h.render(props()),charts=chartNodes(nodes);assert.ok(charts.length>=8);
 assert.ok(charts.every(node=>node.props.spec.stackable===false));assert.ok(charts.find(node=>node.props.id==='agent-market-shop-prices-plain_display').props.spec.currency==='CNY');assert.equal(charts.find(node=>node.props.id==='agent-market-daily-price-plain_display').props.rows[0].plain_mean,null);
 assert.deepEqual(charts.find(node=>node.props.id==='agent-market-daily-price-plain_display').props.sourceRows.map(row=>row.observation_id),[1,2,3,4]);
 assert.match(nodeText(nodes),/独立分析复核已通过/);assert.match(nodeText(nodes),/没有训练模型或生成预测值/);assert.match(nodeText(nodes),/关联入口.*真实同店关系待核验/);assert.equal(charts.find(node=>node.props.id==='agent-market-title-clusters').props.title,'商品标题的相近词群');assert.doesNotMatch(nodeText(nodes),/第6|第7|统一销量榜/);assert.equal(h.requests.length,0);h.unmount();
});
test('all category groups remain accessible through pagination and use scoped originals',async()=>{
 const report=syntheticReport();report.ip_rows=Array.from({length:35},(_,index)=>({...report.ip_rows[0],key:'ip'+index,label:'合成IP'+index}));report.intersection_rows=Array.from({length:31},(_,index)=>({...report.intersection_rows[0],key:'cross'+index,label:'合成交叉'+index}));
 const h=await reportHarness({queries:syntheticQueries(),snapshot}),input={value:report};let nodes=h.render(input),page=nodes.find(node=>node.type?.name==='CategoryDistribution'&&node.props.dimension==='ip');assert.equal(chartNodes(nodes).find(node=>node.props.id==='agent-market-ip').props.rows.length,12);
 const buttons=nodes.filter(node=>node.type==='button'&&nodeText(node)==='下一页');buttons[0].props.onClick();nodes=h.render(input);assert.equal(chartNodes(nodes).find(node=>node.props.id==='agent-market-ip').props.rows[0].label,'合成IP12');assert.match(nodeText(nodes),/全部 31 组/);assert.equal(page.props.data.knownRows.length,35);h.unmount();
});
test('price basis switching preserves missing coupon data without turning it into zero',async()=>{
 const h=await reportHarness({queries:syntheticQueries(),snapshot}),input=props();let nodes=h.render(input);findButton(nodes,'显式券后价').props.onClick();nodes=h.render(input);const chart=chartNodes(nodes).find(node=>node.props.id==='agent-market-shop-prices-coupon_display');assert.equal(chart.props.rows[0].mean,null);assert.match(nodeText(nodes),/缺少证据/);h.unmount();
});
test('product click supplies only exact market candidate; a mismatched snapshot disables it',async()=>{
 const calls=[],h=await reportHarness({queries:syntheticQueries(),snapshot}),input={value:syntheticReport(),onAsk:(...args)=>calls.push(args)};let nodes=h.render(input);findButton(nodes,'让 Agent 评估这款').props.onClick();assert.deepEqual(clone(calls[0][4]),{shop_id:A,observation_id:1,run_id:'run-a'});assert.match(calls[0][0],/合成甲店.*合成角色徽章1/);h.unmount();
 const old=await reportHarness({queries:syntheticQueries(),snapshot:{...snapshot,id:'old'}});nodes=old.render(input);assert.equal(findButton(nodes,'让 Agent 评估这款').props.disabled,true);assert.match(nodeText(nodes),/页面快照不同/);old.unmount();
});
test('automatic report loads before any user message and running state polls GET without sending an Agent question',async()=>{
 let count=0;const h=await reportHarness({queries:syntheticQueries(),snapshot,fetchImpl:async()=>reportResponse(++count===1?{status:'running',retry_after:1,message:'正在整理真实原卡。'}:{status:'complete',report:syntheticReport()})});h.render({});await settle();let nodes=h.render({});assert.match(nodeText(nodes),/正在整理真实原卡/);assert.equal(h.requests[0].url,'/__pdd_agent_market_report');await h.fire(3000);nodes=h.render({});assert.ok(chartNodes(nodes).length);assert.ok(h.requests.every(request=>request.options.method===undefined&&!request.options.body));h.unmount();
});
test('scope and empty states are honest; unmount aborts late report responses',async()=>{
 for(const status of ['needs_scope','empty']){const h=await reportHarness({fetchImpl:async()=>reportResponse({status})});h.render({});await settle();const nodes=h.render({});assert.equal(chartNodes(nodes).length,0);assert.match(nodeText(nodes),status==='needs_scope'?/已确认范围/:/尚无完整商品记录/);h.unmount();}
 let resolve;const h=await reportHarness({fetchImpl:()=>new Promise(accept=>resolve=accept)});h.render({});const signal=h.requests[0].options.signal;h.unmount();assert.equal(signal.aborted,true);resolve(reportResponse({status:'complete',report:syntheticReport()}));await settle();assert.equal(h.timers.size,0);
});
test('report copy strips code and JSON from all narrative output',async()=>{
 const report=syntheticReport();report.insights[0].detail='```json\n{"secret":"hidden"}\n```';report.limitations.push('<script>alert(1)</script>');report.forecast.requirements.push('{"token":"hidden"}');const h=await reportHarness({snapshot}),nodes=h.render({value:report});assert.doesNotMatch(nodeText(nodes),/hidden|secret|token|script|alert|```/);h.unmount();
});
test('Agent reply report replaces the default report and candidate click continues the same ordinary conversation',async()=>{
 const report=syntheticReport(),h=await reportHarness({name:'AgentSearch',queries:syntheticQueries(),snapshot,fetchImpl:async(url)=>reportResponse(url==='/__pdd_agent_market_report'?{status:'complete',report}:{assistant:true,status:'completed',answer:'按你当前范围已整理。',conversation_id:CID,market_report:report})});
 h.render({mode:'workspace',shopId:'',shopName:''});await settle();let nodes=await send(h,'先给我跨店报告');assert.equal(nodes.filter(node=>node.type?.name==='AgentMarketReport').length,1);
 await findButton(nodes,'让 Agent 评估这款').props.onClick();await settle();nodes=h.render({mode:'workspace',view:'warehouse',shopId:'',shopName:''});const requests=h.requests.filter(request=>request.url==='/__pdd_agent_query').map(request=>JSON.parse(request.options.body));assert.equal(requests.length,2);assert.equal(requests[1].conversation_id,CID);assert.equal(requests[1].workspace,true);assert.deepEqual(requests[1].market_candidate,{shop_id:A,observation_id:1,run_id:'run-a'});assert.equal(requests[1].daily_candidate,undefined);assert.equal(requests[1].daily_trial,undefined);assert.equal(requests[1].operation_confirmation,undefined);assert.equal(nodes.filter(node=>node.type?.name==='AgentMarketReport').length,1);h.unmount();
});
test('invalid attached report cannot suppress the valid automatic report',async()=>{
 const h=await reportHarness({name:'AgentSearch',snapshot,fetchImpl:async(url)=>reportResponse(url==='/__pdd_agent_market_report'?{status:'complete',report:syntheticReport()}:{assistant:true,status:'completed',conversation_id:CID,answer:'范围需核对。',market_report:{report_version:'invalid'}})});const nodes=await send(h,'看看报告');assert.equal(nodes.filter(node=>node.type?.name==='AgentMarketReport').length,1);h.unmount();
});
test('concrete change preview remains above confirmation even when report is attached',async()=>{
 const changes={kind:'changes',title:'待修改',columns:[{key:'name',label:'店铺'},{key:'change',label:'改动'}],rows:[{key:'a',cells:{name:'合成甲店',change:'改分类'}}]};const h=await reportHarness({name:'AgentOperationResult',snapshot,queries:syntheticQueries()});const result={operation:true,status:'awaiting_confirmation',confirmation_token:'a'.repeat(48),confirmation_label:'确认保存',targets:[],rows:[],message:'先核对改动。',workspace_result:changes,market_report:syntheticReport()};let nodes=h.render({result});assert.match(nodeText(nodes),/改分类/);assert.equal(findButton(nodes,'确认保存').props.disabled,false);assert.equal(h.requests.length,0);assert.equal(nodes.filter(node=>node.type?.name==='AgentMarketReport').length,1);h.unmount();
});
test('evidence-based report suggestions are bounded ordinary messages, and stale handlers cannot submit',async()=>{
 const report=syntheticReport();report.next_actions=[{label:'补齐今日数据',message:'请先准备具体店铺采集确认清单。'},{label:'看价格交叉',message:'请分析同IP同形态的价档。'}];const calls=[],h=await reportHarness({snapshot,queries:syntheticQueries()}),input={value:report,onAsk:message=>calls.push(message)};let nodes=h.render(input);const previous=findButton(nodes,'补齐今日数据');previous.props.onClick();assert.deepEqual(calls,['请先准备具体店铺采集确认清单。']);assert.equal(h.requests.length,0);
 h.render({...input,active:false});previous.props.onClick();assert.equal(calls.length,1);nodes=h.render({...input,value:syntheticReport()});previous.props.onClick();assert.equal(calls.length,1);h.unmount();previous.props.onClick();assert.equal(calls.length,1);
 const malformed=syntheticReport();malformed.next_actions=[{label:'```json\n{}\n```',message:'执行'},{label:'价格',message:'{"secret":"x"}'}];assert.deepEqual(marketReportView(malformed).nextActions,[]);
});
test('conversation options take precedence over duplicate report menus',async()=>{
 const report=syntheticReport();report.next_actions=[{label:'报告建议',message:'请比较款式。'}];const h=await reportHarness({name:'AgentSearch',snapshot,queries:syntheticQueries(),fetchImpl:async(url)=>reportResponse(url==='/__pdd_agent_market_report'?{status:'complete',report}:{assistant:true,status:'completed',conversation_id:CID,answer:'先明确你的试卖预算。',market_report:report,next_actions:[{label:'确定预算',message:'先定试卖预算。'}]})});const nodes=await send(h,'先看试卖成本');assert.ok(findButton(nodes,'确定预算'));assert.equal(findButton(nodes,'报告建议'),undefined);h.unmount();
});
test('the only long report is after the Agent section and distinguishes automatic versus conversational scope',async()=>{
 const report=syntheticReport(),h=await reportHarness({name:'AgentSearch',snapshot,queries:syntheticQueries(),fetchImpl:async(url)=>reportResponse(url==='/__pdd_agent_market_report'?{status:'complete',report}:{assistant:true,status:'completed',answer:'已按你的范围整理。',conversation_id:CID,market_report:report})});const input={mode:'workspace',view:'warehouse',shopId:'',shopName:''};h.render(input);await settle();let nodes=h.render(input);assert.ok(nodes.some(node=>node.type==='h2'&&nodeText(node)==='观察范围报告'));
 nodes=await send(h,'这次看跨店的价格',input);assert.ok(nodes.some(node=>node.type==='h2'&&nodeText(node)==='本次报告'));assert.equal(nodes.filter(node=>node.type?.name==='AgentMarketReport').length,1);const section=nodes.find(node=>node.type==='section'&&node.props.className.includes('agent-chat-workspace'));assert.match(nodeText(section),/对话下方/);assert.doesNotMatch(nodeText(section),/价格区间与跨店价格|店铺参考窗口与代表商品/);assert.ok(nodes.indexOf(section)<nodes.findIndex(node=>node.type?.name==='AgentMarketReport'));h.unmount();
});
test('same-name authorized identities have distinct chart labels without changing any original identity',()=>{
 const report=syntheticReport();report.scope.shops[1].shop_name='合成甲店';report.shop_rows[1].shop_name='合成甲店';report.shop_rows[1].top_products.forEach(product=>product.shop_name='合成甲店');report.shop_rows[1].top_groups.forEach(group=>group.products.forEach(product=>product.shop_name='合成甲店'));const view=marketReportView(report);assert.deepEqual(view.shopRows.map(row=>row.shopLabel),['合成甲店 · 入口1','合成甲店 · 入口2']);assert.deepEqual(view.shopRows.map(row=>row.shop_id),[A,B]);
});
