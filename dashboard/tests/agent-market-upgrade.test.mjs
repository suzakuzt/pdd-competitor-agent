import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {marketReportView,marketClassificationView,marketProductImage} from '../src/content/dashboard/agent-market-report-model.js';
import {reportHarness,nodeText} from './helpers/market-report-harness.mjs';

const evidenceFile=process.env.MARKET_REPORT_FIXTURE||'C:/Users/何晓燕/Documents/ChatGPT/电商金融模型/agent-cooperation/market-upgrade/backend-staging/evidence/actual_growth_report.json';
const raw=JSON.parse(fs.readFileSync(evidenceFile,'utf8')),report=raw.report||raw,view=marketReportView(report);
assert.ok(view&&!view.growthTopIncomplete,'The actual fixture must be accepted without dropping evidence');
const snapshot={id:view.snapshot.id,generatedAt:view.snapshot.generated_at},stale={id:'old-page',generatedAt:'2026-01-01T00:00:00Z'};
const cards=nodes=>nodes.filter(node=>node.type?.name==='GrowthProduct');
const charts=nodes=>nodes.filter(node=>node.type==='EvidenceChart');
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&nodeText(node)===label);
const firstGroup=view.growthTopGroups.find(group=>group.candidate_count>0),clone=value=>structuredClone(value);

test('actual report places all-positive growth image cards before price and classification sections',async()=>{
 const h=await reportHarness({snapshot:stale}),nodes=h.render({value:report});
 assert.equal(cards(nodes).length,20);assert.ok(cards(nodes).every(node=>node.props.product.identity_confidence==='provisional_title_image'));
 assert.ok(cards(nodes).some(node=>node.props.product.rapid_growth===false));
 const headings=nodes.filter(node=>node.type==='h3').map(nodeText);
 assert.ok(headings.indexOf('跨店增长前 10 · 实际商品与原图')<headings.indexOf('价格区间与跨店价格'));
 assert.ok(nodes.some(node=>node.type==='img'&&/^\/__pdd_image\/[a-f0-9]{64}$/u.test(node.props.src)));
 assert.match(nodeText(nodes),/身份待核验/);assert.match(nodeText(nodes),/尚未证明|还未证明/);assert.equal(h.requests.length,0);h.unmount();
});

test('switching percent and delta rankings is local and retains distinct exact ranks and ordinary growth',async()=>{
 const h=await reportHarness({snapshot:stale}),input={value:report};let nodes=h.render(input);
 const before=cards(nodes).filter(node=>node.props.group.key===firstGroup.key).map(node=>node.props.product.observation_id);
 assert.deepEqual(before,firstGroup.rankings.growth_rate.map(row=>row.observation_id));
 button(nodes,'按新增件数').props.onClick();nodes=h.render(input);
 const products=cards(nodes).filter(node=>node.props.group.key===firstGroup.key).map(node=>node.props.product);
 assert.deepEqual(products.map(row=>row.observation_id),firstGroup.rankings.delta.map(row=>row.observation_id));
 assert.deepEqual(products.map(row=>row.rank),[1,2,3,4,5,6,7,8,9,10]);
 assert.ok(products.some(row=>!row.rapid_growth));assert.ok(products.every(row=>row.current_value-row.previous_value===row.delta));
 assert.equal(h.requests.length,0);h.unmount();
});

test('each date interval stays separate and date selection never fills an empty confirmed-ID group',async()=>{
 const h=await reportHarness({snapshot:stale}),input={value:report};let nodes=h.render(input);
 const other=view.growthTopGroups.find(group=>group.comparison_key!==firstGroup.comparison_key);
 button(nodes,`${other.from_date} → ${other.to_date}`).props.onClick();nodes=h.render(input);
 assert.equal(cards(nodes).length,20);assert.ok(cards(nodes).every(node=>node.props.group.comparison_key===other.comparison_key));
 assert.ok(cards(nodes).every(node=>node.props.product.previous_date===other.from_date));
 assert.match(nodeText(nodes),/可靠商品|商品编号/);assert.equal(h.requests.length,0);h.unmount();
});

test('complete classification names are in a visible table, unknown coverage is independent, and counts reconcile',async()=>{
 const h=await reportHarness({snapshot:stale}),nodes=h.render({value:report});
 for(const dimension of ['ip','form','style']){
  const data=marketClassificationView(view,dimension),chart=charts(nodes).find(node=>node.props.id===`agent-market-${dimension}`);
  assert.ok(data.reconciled);assert.ok(chart);assert.ok(chart.props.rows.every(row=>!['unknown','multi'].includes(row.key)));
  const table=nodes.find(node=>node.type==='div'&&node.props.className==='agent-market-category-table agent-market-classification-labels'&&nodeText(node).includes(chart.props.rows[0].label));
  assert.ok(table);assert.ok(chart.props.rows.every(row=>nodeText(table).includes(row.label)));
  assert.match(nodeText(nodes),/关键词命中共.*同一张可命中多个词/);
 }
 assert.deepEqual(['ip','form','style'].map(d=>charts(nodes).find(c=>c.props.id===`agent-market-${d}`).props.title),['商品所属动漫/游戏','商品类型','商品标题中的风格关键词']);h.unmount();
});

test('report-cache images preserve exact SHA while old page actions remain disabled and cannot borrow foreign images',async()=>{
 const product=firstGroup.rankings.growth_rate.find(row=>row.image_status==='cached');assert.ok(product);
 assert.equal(marketProductImage(product,view,{observation_id:product.observation_id,run_id:'wrong',asset_sha256:'e'.repeat(64)},stale,new Map()),product.image_url);
 for(const mutate of [p=>delete p.asset_sha256,p=>p.asset_sha256='f'.repeat(64),p=>p.image_status='remote',p=>p.image_url='https://example.invalid/image.png',p=>p.run_id='run-unrelated']){
  const changed=clone(product);mutate(changed);assert.equal(marketProductImage(changed,view,null,stale,new Map()),null);
 }
 const calls=[],h=await reportHarness({snapshot:stale}),nodes=h.render({value:report,onAsk:(...args)=>calls.push(args)});
 const candidate=cards(nodes)[0],article=nodes.find(node=>node.type==='article'&&node.props.className==='agent-market-growth-card'&&nodeText(node).includes(candidate.props.product.title));
 assert.ok(article);const ask=nodes.find(node=>node.type==='button'&&nodeText(node)==='让 Agent 评估这款');assert.equal(ask.props.disabled,true);ask.props.onClick();assert.equal(calls.length,0);
 assert.match(nodeText(nodes),/不借用旧原卡图片/);h.unmount();
});

test('fresh candidate click carries only own shop run and observation through ordinary onAsk and stale callback cannot submit',async()=>{
 const calls=[],h=await reportHarness({snapshot}),input={value:report,onAsk:(...args)=>calls.push(args)};let nodes=h.render(input);
 const candidate=cards(nodes)[0].props.product,ask=button(nodes,'让 Agent 评估这款');assert.equal(ask.props.disabled,false);ask.props.onClick();
 assert.deepEqual(JSON.parse(JSON.stringify(calls[0][4])),{shop_id:candidate.shop_id,observation_id:candidate.observation_id,run_id:candidate.run_id});
 assert.match(calls[0][0],/不要采集或保存/);assert.equal(calls[0][4].title,undefined);assert.equal(h.requests.length,0);
 h.render({...input,active:false});ask.props.onClick();assert.equal(calls.length,1);h.unmount();ask.props.onClick();assert.equal(calls.length,1);
});

test('forged or unlisted references cannot be displayed as original growth evidence',()=>{
 const altered=clone(report),group=altered.growth_top_groups.find(g=>g.candidate_count>0);group.rankings.growth_rate[0].previous_observation_id=Number.MAX_SAFE_INTEGER;
 const parsed=marketReportView(altered);assert.ok(parsed.growthTopIncomplete);assert.equal(parsed.growthTopGroups.some(g=>g.key===group.key),false);
 const wrong=clone(report),ranking=wrong.growth_top_groups.find(g=>g.candidate_count>0);ranking.rankings.growth_rate[0].rank_by='delta';assert.ok(marketReportView(wrong).growthTopIncomplete);
});

test('a stale page cannot open a source drawer that might lend unrelated old rows',async()=>{
 const h=await reportHarness({snapshot:stale}),input={value:report};let nodes=h.render(input);
 const chart=charts(nodes)[0];chart.props.onOpen('source',{id:chart.props.id,queryId:'observations'});nodes=h.render(input);
 assert.equal(nodes.some(node=>node.type==='SourceSidebar'),false);assert.equal(h.requests.length,0);h.unmount();
});

test('zero-base cards show a null rate and never masquerade as a percent rank',async()=>{
 const changed=clone(report),group=changed.growth_top_groups.find(g=>g.candidate_count>0),product=clone(group.rankings.delta[0]);
 product.previous_value=0;product.current_value=product.delta;product.growth_rate=null;product.rank=1;product.rank_by='delta';group.zero_baseline_products=[product];
 const h=await reportHarness({snapshot:stale}),nodes=h.render({value:changed});assert.match(nodeText(nodes),/从 0 起量，增幅不可计算/);assert.match(nodeText(nodes),/单列，不编造增幅名次/);h.unmount();
});

test('unmatched classification wording describes the current dictionary instead of claiming words are absent',async()=>{
 const h=await reportHarness({name:'AgentMarketClassification'}),nodes=h.render({view,evidence:{}});
 assert.match(nodeText(nodes),/作品暂未识别/);assert.match(nodeText(nodes),/商品类型待识别/);assert.match(nodeText(nodes),/风格词暂未识别/);
 assert.match(nodeText(nodes),/当前标题词表|当前标题作品词表/);assert.match(nodeText(nodes),/未覆盖.*原图/);
 assert.doesNotMatch(nodeText(nodes),/标题里未明确写出|标题未写出|没写风格词|写出了至少一个/);h.unmount();
});

test('growth heading follows actual requested quantities and never promises ten for a different or mixed request',async()=>{
 const changed=clone(report);for(const group of changed.growth_top_groups){group.requested_top_n=5;group.rankings.growth_rate=group.rankings.growth_rate.slice(0,5);group.rankings.delta=group.rankings.delta.slice(0,5);group.products=group.products.slice(0,5);group.returned_count=group.products.length;}
 const h=await reportHarness({snapshot:stale});let nodes=h.render({value:changed});let title=nodes.find(node=>node.type==='h3'&&nodeText(node).startsWith('跨店增长'));
 assert.equal(nodeText(title),'跨店增长前 5 · 实际商品与原图');assert.equal(cards(nodes).length,10);
 changed.growth_top_groups[0].requested_top_n=10;nodes=h.render({value:clone(changed)});title=nodes.find(node=>node.type==='h3'&&nodeText(node).startsWith('跨店增长'));
 assert.equal(nodeText(title),'跨店增长榜 · 各分榜按所请求数量展示');h.unmount();
});
