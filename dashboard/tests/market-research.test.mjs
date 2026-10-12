import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {MARKET_FILTERS,validMarketDate,validBirthday,nextBirthday,marketRecordDates,filterMarketRecords,marketSummary,marketDateLabel,marketNextLabel,blankMarketRecord,prepareMarketRecord,prepareMarketFollowup,marketScopeFilters,reviewedMarketSource,readMarketResearch,saveMarketResearch} from '../src/content/dashboard/market-research-model.js';

const asOf='2026-10-08';
const record=(id,extra={})=>({record_id:id,kind:'birthday',title:'角色生贺',ip_name:'经典作品',ip_category:'anime',character_name:'角色甲',birthday_month_day:'11-01',date_precision:'day',verification:'verified',source_url:'https://example.com/birthday',source_name:'官方公告',checked_at:'2026-10-08T10:00:00+08:00',evidence_summary:'官方生日公告给出11月1日。',heat_note:'有官方生贺公告。',product_notes:'',lead_days:21,followup_state:'watching',...extra});
const draft=(extra={})=>({...blankMarketRecord(),kind:'birthday',title:'角色甲生日线索',ip_name:'经典作品',birthday_month_day:'11-01',source_url:'https://example.com/birthday',source_name:'官方公告',evidence_summary:'网页提到角色生日，仍待核实。',...extra});
const envelope=(records=[])=>({status:'ok',revision:3,snapshot_sha256:'f'.repeat(64),as_of_date:asOf,records,summary:{}});
const response=data=>({ok:true,status:200,json:async()=>data});

test('birthday dates remain annual while 02-29 uses the next real leap day',()=>{
 assert.equal(validMarketDate('2026-02-29'),false);assert.equal(validBirthday('02-29'),true);assert.equal(validBirthday('02-30'),false);
 assert.equal(nextBirthday('10-08',asOf),asOf);assert.equal(nextBirthday('10-07',asOf),'2027-10-07');
 assert.equal(nextBirthday('02-29',asOf),'2028-02-29');assert.equal(nextBirthday('02-29','2096-03-01'),'2104-02-29');
 assert.deepEqual(marketRecordDates(record('leap',{birthday_month_day:'02-29'}),asOf),{next_date:'2028-02-29',days_until:509,preparation_date:'2028-02-08',date_status:'upcoming'});
 assert.equal(marketDateLabel(record('annual')),'每年 11-01');
});

test('past activity history, month precision and unknown dates never become today',()=>{
 const past=record('past',{kind:'collab',start_date:'2025-10-01',end_date:'2025-10-20'}),month=record('month',{kind:'activity',start_date:'2026-10',date_precision:'month'}),unknown=record('unknown',{kind:'activity',start_date:null,date_precision:'unknown'});
 for(const row of [past,month,unknown])assert.equal(marketRecordDates(row,asOf).next_date,null);
 assert.equal(marketRecordDates(past,asOf).date_status,'past');assert.equal(marketRecordDates(month,asOf).preparation_date,null);
 assert.equal(marketNextLabel({...past,...marketRecordDates(past,asOf)}),'已结束 · 历史记录');
 assert.equal(filterMarketRecords([past,month,unknown],{...MARKET_FILTERS,window:'all'},asOf).length,3);
 assert.equal(filterMarketRecords([past,month,unknown],MARKET_FILTERS,asOf).length,0);
 assert.equal(marketRecordDates(record('x'),'bad').next_date,null);
});

test('ongoing events and exact preparation dates use the service date',()=>{
 const row=record('event',{kind:'activity',start_date:'2026-10-01',end_date:'2026-10-10',lead_days:7});
 assert.deepEqual(marketRecordDates(row,asOf),{next_date:asOf,days_until:0,preparation_date:'2026-09-24',date_status:'ongoing'});
 assert.equal(marketRecordDates(row,'2026-10-09').preparation_date,'2026-09-24');
 assert.equal(filterMarketRecords([row],MARKET_FILTERS,asOf).length,1);
 assert.equal(marketRecordDates(record('future',{kind:'activity',start_date:'2026-11-01',end_date:null}),asOf).preparation_date,'2026-10-11');
});

test('started activities with no known end retain uncertainty and their original preparation date',()=>{
 const row=record('unknown-end',{kind:'collab',start_date:'2026-10-01',end_date:null,lead_days:21});
 const dates=marketRecordDates(row,asOf);
 assert.deepEqual(dates,{next_date:null,days_until:null,preparation_date:'2026-09-10',date_status:'end_unknown'});
 assert.equal(marketNextLabel({...row,...dates}),'已开始 · 结束日期未知');
 assert.equal(filterMarketRecords([row],MARKET_FILTERS,asOf).length,0);
 assert.equal(filterMarketRecords([row],{...MARKET_FILTERS,window:'all'},asOf).length,1);
 assert.equal(filterMarketRecords([row],{...MARKET_FILTERS,window:'recent30'},asOf).length,1);
 assert.equal(marketRecordDates({...row,start_date:asOf},asOf).date_status,'today');
});

test('IP/category/kind/search/status filters intersect without shop identity',()=>{
 const rows=[record('a',{shop_id:'A'}),record('b',{shop_id:'B',ip_category:'game',ip_name:'游戏甲',product_notes:'制作计划'}),record('c',{shop_id:'C',verification:'pending',birthday_month_day:null}),record('d',{verification:'conflicting',kind:'collab',date_precision:'unknown'})];
 assert.deepEqual(filterMarketRecords(rows,MARKET_FILTERS,asOf).map(row=>row.record_id),['a','b']);
 assert.deepEqual(filterMarketRecords(rows,{...MARKET_FILTERS,category:'game',ip:'游戏甲',search:'制作',kind:'birthday',verification:'verified'},asOf).map(row=>row.record_id),['b']);
 assert.deepEqual(filterMarketRecords(rows,{...MARKET_FILTERS,window:'pending'},asOf).map(row=>row.record_id),['c','d']);
 assert.equal(filterMarketRecords(rows,{...MARKET_FILTERS,window:'all'},asOf).length,4);
 assert.equal(rows[0].next_date,undefined);
});

test('recent checked clues use Beijing day boundaries and ignore missing/future checks',()=>{
 const rows=[record('boundary',{checked_at:'2026-09-07T16:30:00Z'}),record('old',{checked_at:'2026-09-07T15:00:00Z'}),record('unchecked',{checked_at:null}),record('future',{checked_at:'2026-10-09T00:00:00+08:00'})];
 assert.deepEqual(filterMarketRecords(rows,{...MARKET_FILTERS,window:'recent30'},asOf).map(row=>row.record_id),['boundary']);
});

test('summary birthday queue excludes pending, completed and dismissed but retains every archive row',()=>{
 const rows=[record('birthday'),record('done',{followup_state:'done'}),record('dismissed',{followup_state:'dismissed'}),record('pending',{verification:'pending',birthday_month_day:null}),record('conflict',{verification:'conflicting'}),record('event',{kind:'activity',start_date:'2025-01-01',end_date:null})];
 const summary=marketSummary(rows,asOf);
 assert.equal(summary.record_count,6);assert.equal(summary.upcoming_birthdays_90,1);assert.equal(summary.recent_activities_30,1);assert.equal(summary.pending,1);assert.equal(summary.conflicting,1);assert.equal(summary.unknown_dates,1);
});

test('manual records remain pending and cannot manufacture check timestamps or dates',()=>{
 const result=prepareMarketRecord(draft({verification:'verified',checked_at:'2026-10-08T08:00:00Z'}));
 assert.equal(result.verification,'pending');assert.equal(result.checked_at,null);assert.equal(result.birthday_month_day,'11-01');assert.equal(result.start_date,null);
 assert.equal(prepareMarketRecord(draft({birthday_month_day:''})).date_precision,'unknown');
 assert.equal(prepareMarketRecord({...draft(),kind:'activity',date_precision:'unknown',birthday_month_day:''}).start_date,null);
 assert.equal(prepareMarketRecord({...draft(),kind:'collab',date_precision:'month',start_date:'2026-10',end_date:'2026-11'}).start_date,'2026-10');
 for(const extra of [{title:''},{ip_name:''},{birthday_month_day:'02-30'},{source_url:'javascript:alert(1)'},{source_url:''},{source_name:''},{evidence_summary:''},{lead_days:1.5},{lead_days:-1},{lead_days:''},{followup_state:'fake'}])assert.throws(()=>prepareMarketRecord(draft(extra)));
 assert.throws(()=>prepareMarketRecord({...draft(),kind:'activity',date_precision:'day',start_date:'2026-02-29'}));
 assert.throws(()=>prepareMarketRecord({...draft(),kind:'activity',date_precision:'day',start_date:'2026-10-10',end_date:'2026-10-09'}));
 assert.throws(()=>prepareMarketRecord({...draft(),kind:'activity',date_precision:'unknown',start_date:'2026-10-08'}));
 assert.throws(()=>prepareMarketRecord(draft({ip_name:'甲'.repeat(121)})),/120/);
 assert.throws(()=>prepareMarketRecord(draft({source_name:'甲'.repeat(181)})),/180/);
 assert.throws(()=>prepareMarketRecord(draft({heat_note:'甲'.repeat(2001)})),/2000/);
});

test('followup mutations carry only notes/status/lead days and revision',()=>{
 const result=prepareMarketFollowup(record('id'),{product_notes:' 准备设计 ',lead_days:'14',followup_state:'planning'},7);
 assert.deepEqual(result,{action:'followup',record_id:'id',expected_revision:7,product_notes:'准备设计',lead_days:14,followup_state:'planning'});
 assert.throws(()=>prepareMarketFollowup(record('id'),{product_notes:'',lead_days:21,followup_state:'watching'},undefined));
});

test('dynamic reads validate envelope and failed/hung GET stops with one transport',async()=>{
 let calls=0,signal;await assert.rejects(readMarketResearch(async(_,options)=>{calls++;signal=options.signal;return new Promise(()=>{});},{},10),error=>error.name==='TimeoutError');
 assert.equal(calls,1);assert.equal(signal.aborted,true);
 assert.deepEqual(await readMarketResearch(async()=>response(envelope([record('a')]))),envelope([record('a')]));
 await assert.rejects(readMarketResearch(async()=>response({records:[],revision:1,as_of_date:'2026-10-08'})),/不完整/);
 await assert.rejects(readMarketResearch(async()=>response({...envelope(),as_of_date:'2026-02-29'})),/不完整/);
 await assert.rejects(readMarketResearch(async()=>response({...envelope(),snapshot_sha256:null})),/不完整/);
});

test('POST timeout is uncertain, aborts and never repeats the mutation',async()=>{
 let calls=0,signal;await assert.rejects(saveMarketResearch(async(_,options)=>{calls++;signal=options.signal;assert.equal(options.method,'POST');return new Promise(()=>{});},{action:'upsert',expected_revision:3,record:prepareMarketRecord(draft())},{},10),error=>error.name==='TimeoutError'&&error.uncertain&&/不要重复保存/.test(error.message));
 assert.equal(calls,1);assert.equal(signal.aborted,true);
});

test('known save errors remain errors, revision conflicts and success are explicit',async()=>{
 let calls=0;
 await assert.rejects(saveMarketResearch(async()=>{calls++;return {ok:false,status:409,json:async()=>({status:'error',error:'revision_conflict',message:'版本已变化',revision:4})};},{action:'followup'}),error=>error.code==='revision_conflict'&&error.revision===4&&!error.uncertain);
 assert.equal(calls,1);
 assert.deepEqual(await saveMarketResearch(async()=>response({status:'saved',revision:4}),{action:'followup'}),{status:'saved',revision:4});
 await assert.rejects(saveMarketResearch(async()=>response({status:'ok'}),{action:'upsert'}),error=>error.uncertain===true);
});

test('every mutation 5xx is uncertain, including database unavailable after possible commit',async()=>{
 for(const [status,code] of [[500,'database_unavailable'],[503,'database_unavailable'],[503,'maintenance_busy'],[502,undefined]]){
  let calls=0;await assert.rejects(saveMarketResearch(async()=>{calls++;return {ok:false,status,json:async()=>({status:'error',error:code,message:'保存结果未确认'})};},{action:'upsert'}),error=>error.httpStatus===status&&error.uncertain===true);assert.equal(calls,1);
 }
 await assert.rejects(saveMarketResearch(async()=>({ok:false,status:409,json:async()=>({status:'error',error:'maintenance_busy',message:'维护中，未写入'})}),{action:'upsert'}),error=>error.code==='maintenance_busy'&&error.uncertain===false);
 await assert.rejects(saveMarketResearch(async()=>({ok:false,status:409,json:async()=>({status:'error',error:'record_conflict',message:'已有角色生日档案'})}),{action:'upsert'}),error=>error.code==='record_conflict'&&error.uncertain===false);
});

test('caller cancellation settles without hanging an ignored abort transport',async()=>{
 const controller=new AbortController();const waiting=readMarketResearch(async()=>new Promise(()=>{}),{signal:controller.signal});controller.abort();
 await assert.rejects(waiting,error=>error.name==='AbortError');
});

test('source inspection stays aligned with exact filtered record IDs and cross-shop scope',()=>{
 const rows=[record('A',{shop_id:'A'}),record('B',{shop_id:'B'})],filters=marketScopeFilters({...MARKET_FILTERS,category:'anime'},asOf),queries={market_research_records:{rows}};
 const component={id:'market-research-records',queryId:'market_research_records',sourceRows:[rows[1]],scopeFilters:filters};
 assert.deepEqual(reviewedMarketSource(queries,component).rows,[rows[1]]);assert.equal(reviewedMarketSource(queries,component).filters,filters);assert.equal(reviewedMarketSource(queries,component,'observations'),null);
 assert.match(filters[0].value,/跨店/);
});

test('UI preserves public evidence wrappers, snapshot disclosure and explicit save feedback',async()=>{
 const source=await readFile(new URL('../src/content/dashboard/MarketResearchContent.jsx',import.meta.url),'utf8');
 assert.match(source,/data-app-public\.jsx/);assert.match(source,/queryId="market_research_records"/);assert.match(source,/queryId="market_research_summary"/);assert.match(source,/SourceSidebar/);
 assert.match(source,/当前显示已保存快照/);assert.match(source,/已保存到数据库/);assert.match(source,/尚未核实/);assert.match(source,/保存后标记为待核实/);assert.match(source,/刷新成功前暂停再次保存/);
 assert.match(source,/不能通过新增线索覆盖已有档案/);assert.match(source,/同一IP与角色保留一个生日档案/);
 assert.doesNotMatch(source,/setInterval|window\.location\.reload|shopId|Date\.now\(/);
 assert.match(source,/readMarketResearch\(fetch/);assert.match(source,/saveMarketResearch\(fetch/);
});
