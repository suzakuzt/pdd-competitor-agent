import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as directoryModel from '../src/content/dashboard/collection-directory-model.js';
import * as intakeModel from '../src/content/dashboard/shop-intake-model.js';
import * as business from '../src/content/dashboard/business-presentation.js';
import * as progress from '../src/content/dashboard/collection-progress.js';
import * as history from '../src/content/dashboard/history-source-model.js';
import {beijing} from '../src/content/dashboard/pdd-model.js';

const {collectionDirectory,filterCollectionDirectory,collectionCategories,collectionEvidence}=directoryModel;
const A=`shop_${'a'.repeat(24)}`,B=`shop_${'b'.repeat(24)}`,C=`shop_${'c'.repeat(24)}`,D=`shop_${'d'.repeat(24)}`;
const PET=`category_${'1'.repeat(24)}`,ANIME=`category_${'2'.repeat(24)}`;
const labels={unclassified:'未分类',old:'老店',new:'新店',[PET]:'宠物',[ANIME]:'二次元'};
const target=(id,shopId,name,extra={})=>({target_id:id,shop_id:shopId,display_name:name,observed_shop_name:name,status:'observed',identity_status:'stable_url',shop_category:PET,source_url:`https://mobile.yangkeduo.com/mall_page.html?mall_id=${id}`,can_configure_tracking:true,tracking_status:'unconfigured',tracking_revision:1,...extra});
const run=(id,shopId,extra={})=>({run_id:id,shop_id:shopId,status:'complete',end_boundary_observed:true,observed_to:'2026-10-11T03:51:16Z',card_count:19,...extra});
const queries=(targets,runs=[])=>({competitor_targets:{rows:targets},runs:{rows:runs},shopCategories:labels});
const fixture=()=>{
 const targets=[target('target_a',A,'喵咕喵喵屋'),target('observed_a',A,'喵咕喵喵屋旧入口',{can_configure_tracking:false}),target('target_b',B,'同名店',{shop_category:ANIME}),target('target_c',C,'同名店',{shop_category:ANIME}),target('target_d',D,'待采宠物店')];
 return queries(targets,[run('run-a',A),run('run-b',B),run('run-c',C,{status:'partial',end_boundary_observed:false,card_count:7})]);
};
const deepFreeze=value=>{if(value&&typeof value==='object'){Object.freeze(value);for(const child of Object.values(value))deepFreeze(child);}return value;};

test('only verified exact shop identity groups registrations; same-name shops remain independent',()=>{
 const q=deepFreeze(fixture()),before=JSON.stringify(q),entries=collectionDirectory(q);
 assert.equal(entries.length,4);assert.equal(entries.filter(entry=>entry.name==='同名店').length,2);
 const a=entries.find(entry=>entry.target.shop_id===A);assert.equal(a.members.length,2);assert.equal(a.target.target_id,'target_a');assert.equal(a.coverage.latest.card_count,19);
 assert.equal(JSON.stringify(q),before,'view grouping must not rewrite source rows, histories or provenance');
 assert.equal(a.members[0],q.competitor_targets.rows[0]);assert.equal(a.members[1],q.competitor_targets.rows[1]);
});

test('a plausible ID, identity conflict or needs-identity row cannot merge or borrow a verified shop history',()=>{
 const base=target('target_a',A,'已核验店'),unverified=target('target_unverified',A,'尚未核验',{identity_status:undefined,can_configure_tracking:false});
 const conflict=target('target_conflict',A,'同名冲突',{identity_conflict:true}),pending=target('target_identity',A,'仅登记名称',{status:'needs_identity'});
 const q=queries([base,unverified,conflict,pending],[run('run-a',A)]),entries=collectionDirectory(q);
 assert.equal(entries.length,4);
 for(const id of ['target_unverified','target_conflict','target_identity']){
  const entry=entries.find(row=>row.target.target_id===id);assert.equal(entry.members.length,1,id);assert.equal(entry.coverage.canAnalyze,false,id);assert.notEqual(entry.status,'ready',id);
 }
 assert.equal(entries.find(row=>row.target.target_id==='target_unverified').coverage.latest,null);
});

test('deletion removes verified aliases without removing an independent same-name shop',()=>{
 const q=fixture();q.competitor_targets.rows.push(target('deleted_a',A,'喵咕喵喵屋',{is_deleted:true}),target('target_e',`shop_${'e'.repeat(24)}`,'喵咕喵喵屋'));
 const entries=collectionDirectory(q);assert.equal(entries.some(entry=>entry.target.shop_id===A),false);assert.equal(entries.filter(entry=>entry.name==='喵咕喵喵屋').length,1);
});

test('live categories and deletions override the snapshot while reviewed evidence retains original row identity',()=>{
 const q=deepFreeze(fixture()),live=q.competitor_targets.rows.map(row=>({...row,shop_category:row.shop_id===A?ANIME:row.shop_category,is_deleted:row.shop_id===D}));
 const entries=collectionDirectory(q,live,labels),picked=filterCollectionDirectory(entries,{category:ANIME,search:'喵咕',status:'ready'});
 assert.equal(entries.length,3);assert.equal(picked.length,1);assert.equal(picked[0].categoryLabel,'二次元');
 const evidence=collectionEvidence(picked,q);assert.equal(evidence.targets.length,2);assert.equal(evidence.targets[0],q.competitor_targets.rows[0]);assert.equal(evidence.targets[1],q.competitor_targets.rows[1]);assert.equal(evidence.runs[0],q.runs.rows[0]);
 assert.equal(evidence.targets[0].shop_category,PET,'live category overlays never falsify the reviewed source');
});

test('category counts count shops once and retain conflicting classifications as an explicit review group',()=>{
 const q=fixture();q.competitor_targets.rows[1].shop_category=ANIME;
 const entries=collectionDirectory(q),categories=collectionCategories(entries,labels),counts=Object.fromEntries(categories.map(category=>[category.id,category.count]));
 assert.deepEqual(counts,{[PET]:1,[ANIME]:2,__conflict:1});assert.equal(categories.find(category=>category.id==='__conflict').label,'分类待核对');
 assert.equal(filterCollectionDirectory(entries,{category:PET}).some(entry=>entry.target.shop_id===A),false);
});

test('search intersects category and real collection state, including aliases and exact identifiers',()=>{
 const entries=collectionDirectory(fixture());assert.deepEqual(filterCollectionDirectory(entries,{category:ANIME,status:'ready',search:'同名'}).map(row=>row.target.shop_id),[B]);
 assert.deepEqual(filterCollectionDirectory(entries,{category:ANIME,status:'attention',search:'同名'}).map(row=>row.target.shop_id),[C]);
 assert.equal(filterCollectionDirectory(entries,{category:PET,status:'ready',search:'旧入口'})[0].target.shop_id,A);
 assert.equal(filterCollectionDirectory(entries,{search:`  ${B.toUpperCase()}  `})[0].target.shop_id,B);assert.equal(filterCollectionDirectory(entries,{category:PET,search:'同名'}).length,0);
});

test('running and stopped jobs belong to their exact verified shop; completed unpublished runs stay visibly pending',()=>{
 const q=fixture();q.competitor_targets.rows[0].latest_collection={shop_id:A,status:'running',created_at:'2026-10-11T04:00:00Z'};
 q.competitor_targets.rows[2].latest_collection={shop_id:A,status:'failed',created_at:'2026-10-11T05:00:00Z'};
 let entries=collectionDirectory(q);assert.equal(entries.find(entry=>entry.target.shop_id===A).status,'running');assert.equal(entries.find(entry=>entry.target.shop_id===B).status,'ready');
 q.competitor_targets.rows[0].latest_collection={shop_id:A,status:'complete',dashboard_built:true,saved_run_id:'run-not-yet-loaded',created_at:'2026-10-11T04:00:00Z',progress:{cards:999}};
 entries=collectionDirectory(q);const a=entries.find(entry=>entry.target.shop_id===A);assert.equal(a.status,'attention');assert.equal(a.statusLabel,'页面待更新');assert.equal(a.coverage.latest.card_count,19);assert.equal(a.coverage.latest.run_id,'run-a');
 q.runs.rows.push(run('run-not-yet-loaded',A,{card_count:21,observed_to:'2026-10-11T04:00:00Z'}));assert.equal(collectionDirectory(q).find(entry=>entry.target.shop_id===A).status,'ready');
});

test('source scope includes all registrations and all same-shop rounds, with no unrelated shop rows',()=>{
 const q=fixture();q.runs.rows.push(run('run-older-a',A,{observed_to:'2026-10-10T03:00:00Z',card_count:17}));
 const entry=collectionDirectory(q).find(row=>row.target.shop_id===A),evidence=collectionEvidence([entry],q);
 assert.deepEqual(evidence.targets.map(row=>row.target_id),['target_a','observed_a']);assert.deepEqual(evidence.runs.map(row=>row.run_id),['run-a','run-older-a']);
 assert.deepEqual(collectionEvidence([],q),{targets:[],runs:[]});
});

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const source=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopIntake.jsx'),'utf8'),{commonjs:true});
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const walk=(node,result=[])=>{if(Array.isArray(node)){for(const child of node)walk(child,result);}else if(node&&typeof node==='object'&&!(node.type==='Dialog'&&!node.props.open)){result.push(node);walk(node.props?.children,result);}return result;};
const button=(nodes,label)=>nodes.find(node=>node.type==='button'&&text(node)===label);
const cards=nodes=>nodes.filter(node=>node.type==='article'&&node.props.className.includes('collection-shop-card'));
function harness(q,initialProps={}){
 let cursor=0;const state=[],requests=[],exports={},jsx=(type,props)=>({type,props});
 const react={useMemo:fn=>fn(),useEffect(){},useRef:initial=>({current:initial}),useState(initial){const index=cursor++;if(!(index in state))state[index]=typeof initial==='function'?initial():initial;return [state[index],next=>state[index]=typeof next==='function'?next(state[index]):next];}};
 const modules={'collection-directory-model.js':directoryModel,'shop-intake-model.js':intakeModel,'business-presentation.js':business,'collection-progress.js':progress,'history-source-model.js':history,'pdd-model.js':{beijing},'ShopOnboarding.jsx':{ShopOnboardingControl:'ShopOnboardingControl'}};
 const context={exports,module:{exports},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id==='../../data-app-public.jsx'?{useDataApp:()=>({queries:q}),DataComponent:'DataComponent',Dialog:'Dialog',SourceSidebar:'SourceSidebar'}:id.endsWith('.css')?{}:modules[path.basename(id)]||{},fetch:(...args)=>{requests.push(args);throw new Error('Directory interactions must not send a collection request');},URL,Map,Set,Date,Number,String,Boolean,Object,Array,JSON,AbortController,setTimeout,clearTimeout};
 vm.runInNewContext(source,context);return {requests,render(extra={}){cursor=0;return walk(exports.ShopTargetList({...initialProps,...extra}));}};
}

test('primary cards show compact category/status/count with operational detail only after opening the dialog',()=>{
 const q=fixture(),h=harness(q,{selectedTargetId:'observed_a'});let nodes=h.render();assert.equal(cards(nodes).length,4);
 for(const card of cards(nodes)){
  assert.ok(text(card).length<100,'primary cards must remain scannable');assert.doesNotMatch(text(card),/跟踪|原始链接|独立保留|设置来源|历史完整参考|target_id|shop_id|\{\s*"/);
 }
 assert.equal(nodes.some(node=>node.type==='pre'||node.type==='code'||node.type?.name==='ShopTrackingControl'),false);assert.equal(nodes.some(node=>node.type==='Dialog'),false);
 const first=cards(nodes)[0];assert.match(first.props.className,/is-selected/);assert.match(text(first),/当前/);assert.match(text(first),/宠物/);
 button(walk(first),'详情').props.onClick();nodes=h.render();const dialog=nodes.find(node=>node.type==='Dialog');assert.equal(dialog.props.open,true);assert.equal(dialog.props.title,'喵咕喵喵屋');
 assert.match(text(dialog),/已保留 1 轮历史/);assert.match(text(dialog),/跟踪设置/);assert.equal(walk(dialog).some(node=>node.type?.name==='ShopTrackingControl'),true);assert.ok(button(walk(dialog),'查看历史'));
 assert.doesNotMatch(text(dialog),/shop_[a-f0-9]{24}|target_id|\{\s*"/);dialog.props.onClose();assert.equal(h.render().some(node=>node.type==='Dialog'),false);
});

test('collection and history actions hand off only the selected exact target without network side effects',()=>{
 const selected=[],opened=[],managed=[],q=fixture(),h=harness(q,{selectedTargetId:'target_d',onSelectTarget:id=>selected.push(id),onOpenHistory:id=>opened.push(id),onManage:()=>managed.push(true)});
 let nodes=h.render(),b=cards(nodes).find(card=>text(card).includes('同名店')&&text(card).includes('已有数据'));
 button(walk(b),'采集 / 进度').props.onClick();assert.deepEqual(selected,['target_b']);assert.equal(h.requests.length,0);
 button(walk(cards(h.render())[0]),'详情').props.onClick();nodes=h.render();button(walk(nodes.find(node=>node.type==='Dialog')),'查看历史').props.onClick();assert.deepEqual(opened,['target_a']);assert.equal(h.render().some(node=>node.type==='Dialog'),false);
 button(h.render(),'管理分类').props.onClick();assert.equal(managed.length,1);assert.equal(h.requests.length,0);
});

test('a selected original alias is retained by the grouped capture/progress action, while unrelated selection uses the real primary',()=>{
 const selected=[],h=harness(fixture(),{selectedTargetId:'observed_a',onSelectTarget:id=>selected.push(id)});
 let first=cards(h.render())[0];button(walk(first),'采集 / 进度').props.onClick();assert.deepEqual(selected,['observed_a']);
 first=cards(h.render({selectedTargetId:'target_d'}))[0];button(walk(first),'采集 / 进度').props.onClick();assert.deepEqual(selected,['observed_a','target_a']);assert.equal(h.requests.length,0);
});

test('an associated cross-SID card keeps its selected secondary target and labels counts as primary-entry products',()=>{
 const q=fixture(),ids=['target_'+'1'.repeat(24),'observed_shop_'+'2'.repeat(24),'target_'+'3'.repeat(24)],group='shop_group_'+'4'.repeat(24),members=q.competitor_targets.rows.slice(0,3);
 for(let index=0;index<members.length;index++){const row=members[index];row.target_id=ids[index];row.shop_category=ANIME;row.shop_verification={group_id:group,primary_shop_id:A,related_shop_ids:[A,B],group_category:ANIME,basis:'associated_share_source',source_evidence_verified:true,same_store_identity_verified:false,display_deduplicated:true,review_required:true};}
 const verification={groups:[{id:group,category_id:ANIME,primary_shop_id:A,shop_ids:[A,B],target_ids:ids,basis:'associated_share_source',source_evidence_verified:true,same_store_identity_verified:false,review_required:true}]},selected=[];
 const h=harness(q,{selectedTargetId:ids[2],shopVerification:verification,onSelectTarget:id=>selected.push(id)}),card=cards(h.render())[0];assert.match(text(card),/主入口商品/);assert.match(card.props.className,/is-selected/);button(walk(card),'采集 / 进度').props.onClick();assert.deepEqual(selected,[ids[2]]);assert.equal(h.requests.length,0);
 const primary=cards(h.render({selectedTargetId:'target_d'}))[0];button(walk(primary),'采集 / 进度').props.onClick();assert.deepEqual(selected,[ids[2],ids[0]]);assert.equal(h.requests.length,0);
});

test('category, search and state controls compose in the rendered directory and clear restores all visible shops',()=>{
 const h=harness(fixture());let nodes=h.render(),group=nodes.find(node=>node.props?.['aria-label']==='按店铺分类筛选');
 walk(group).find(node=>node.type==='button'&&text(node).startsWith('二次元')).props.onClick();nodes=h.render();assert.equal(cards(nodes).length,2);
 nodes.find(node=>node.type==='select').props.onChange({target:{value:'attention'}});nodes=h.render();assert.equal(cards(nodes).length,1);assert.match(text(cards(nodes)[0]),/部分数据/);
 nodes.find(node=>node.type==='input').props.onChange({target:{value:'不存在的店'}});nodes=h.render();assert.equal(cards(nodes).length,0);assert.match(text(nodes),/没有符合条件的店铺/);
 button(nodes,'清除筛选').props.onClick();nodes=h.render();assert.equal(cards(nodes).length,4);assert.equal(nodes.find(node=>node.type==='input').props.value,'');assert.equal(nodes.find(node=>node.type==='select').props.value,'all');assert.equal(button(nodes,'清除筛选'),undefined);assert.equal(h.requests.length,0);
});

test('filtered JSX evidence carries original reviewed targets and run scope even when live categories change',()=>{
 const q=fixture(),live=q.competitor_targets.rows.map(row=>({...row,shop_category:row.shop_id===A?ANIME:row.shop_category})),h=harness(q,{managementTargets:live,categoryLabels:labels});
 let nodes=h.render();nodes.find(node=>node.type==='input').props.onChange({target:{value:'旧入口'}});nodes=h.render();assert.equal(cards(nodes).length,1);
 const data=nodes.find(node=>node.type==='DataComponent');assert.equal(data.props.queryId,'competitor_targets');assert.equal(data.props.sourceRows.length,2);assert.equal(data.props.sourceRows[0],q.competitor_targets.rows[0]);assert.equal(data.props.sourceRowsByQuery.runs[0],q.runs.rows[0]);
 assert.equal(data.props.scopeFilters[0].value,'target_a；observed_a');assert.match(text(cards(nodes)[0]),/二次元/);
 data.props.onOpen('source',data.props);nodes=h.render();const sidebar=nodes.find(node=>node.type==='SourceSidebar');assert.ok(sidebar);assert.equal(sidebar.props.getSource('runs').rows[0],q.runs.rows[0]);assert.equal(h.requests.length,0);
});

test('live removal of the selected category falls back to all instead of leaving an invisible stale filter',()=>{
 const q=fixture(),h=harness(q);let nodes=h.render(),group=nodes.find(node=>node.props?.['aria-label']==='按店铺分类筛选');
 walk(group).find(node=>node.type==='button'&&text(node).startsWith('二次元')).props.onClick();assert.equal(cards(h.render()).length,2);
 const live=q.competitor_targets.rows.filter(row=>row.shop_category!==ANIME);nodes=h.render({managementTargets:live,categoryLabels:labels});assert.equal(cards(nodes).length,2);
 group=nodes.find(node=>node.props?.['aria-label']==='按店铺分类筛选');assert.equal(walk(group).find(node=>node.type==='button'&&text(node).startsWith('全部')).props['aria-pressed'],true);
});
