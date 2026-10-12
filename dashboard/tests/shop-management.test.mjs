import * as businessPresentation from '../src/content/dashboard/business-presentation.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as model from '../src/content/dashboard/shop-management-model.js';
import * as categories from '../src/content/dashboard/shop-category-model.js';
import {readIntakeJson} from '../src/content/dashboard/shop-intake-model.js';

const project = path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler} = await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler = await loadPrebuiltCompiler(),compiled = compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopManagement.jsx'),'utf8'),{commonjs:true});
const id = (prefix,character) => `${prefix}_${character.repeat(24)}`;
const targetId = id('target','a'),otherTarget = id('target','b'),shopId = id('shop','c'),otherShop = id('shop','d');
const row = (patch={}) => ({target_id:targetId,shop_id:shopId,management_key:shopId,management_revision:4,shop_category:'unclassified',is_deleted:false,can_manage:true,can_delete:true,display_name:'合成测试店 A',observed_shop_name:'合成测试店 A',status:'observed',run_count:3,latest_card_count:125,...patch});
const directory = (patch={}) => ({status:'ok',management_revision:4,targets:[row(),row({target_id:otherTarget,shop_id:otherShop,management_key:otherShop,display_name:'合成测试店 B',observed_shop_name:'合成测试店 B',shop_category:'old',latest_card_count:23})],onboardings:[],...patch});
function saved(before,selected,operation,category) {
 const revision = before.management_revision+1,deleted = operation === 'delete' ? true : operation === 'restore' ? false : selected.is_deleted;
 const next = {...before,management_revision:revision,targets:before.targets.map(value => ({...value,management_revision:revision,...(value.management_key === selected.management_key ? {shop_category:operation === 'category' ? category : value.shop_category,is_deleted:deleted} : {})}))};
 return {status:'ok',directory:next,receipt:{operation,target_id:selected.target_id,shop_id:selected.shop_id,management_key:selected.management_key,management_revision:revision,shop_category:operation === 'category' ? category : selected.shop_category,is_deleted:deleted,history_deleted:false,website_collection_performed:false}};
}
const text = node => typeof node === 'string' || typeof node === 'number' ? String(node) : Array.isArray(node) ? node.map(text).join('') : text(node?.props?.children ?? '');
const button = (nodes,label) => nodes.find(node => node.type === 'button' && text(node) === label);
const forTarget = (nodes,name) => nodes.find(node => node.type === 'article' && node.props['aria-label'] === name);
const walk = (node,nodes=[]) => {if(Array.isArray(node)){node.forEach(value=>walk(value,nodes));return nodes;}if(!node||typeof node!=='object')return nodes;nodes.push(node);if(node.type!=='Dialog'||node.props.open)walk(node.props?.children,nodes);return nodes;};
const response = (data,status=200) => ({ok:status>=200&&status<300,status,json:async()=>data});
const customCategory=id('category','f');
function created(before,name='二次元') {
 const revision=before.management_revision+1;
 return {status:'ok',directory:{...before,management_revision:revision,shop_categories:[...Object.entries(model.SHOP_CATEGORIES).map(([id,label])=>({id,label})),{id:customCategory,label:name}],targets:before.targets.map(row=>({...row,management_revision:revision}))},receipt:{status:'saved',operation:'category_create',category_id:customCategory,category_name:name,management_revision:revision,history_deleted:false,website_collection_performed:false,baseline_changed:false,prediction_ledger_changed:false}};
}

// Run the actual authored JSX, payload/receipt checks and fetch JSON helper. The
// harness only substitutes React, timers and networking; no real shop is mutated.
function harness(initial=directory()) {
 let cursor=0,timer=0,refreshes=0;const states=[],effects=[],timers=new Map(),requests=[],changes=[];
 let props={open:true,directory:initial,onClose(){props={...props,open:false};},onChanged(next,receipt){changes.push({directory:next,receipt});props={...props,directory:next};},onRefresh(){refreshes++;}};
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return[states[index],value=>states[index]=typeof value==='function'?value(states[index]):value];},useRef(initial){const index=cursor++;return states[index]??(states[index]={current:initial});},useEffect(effect,deps){const index=cursor++,prior=states[index];if(!prior||deps.some((value,i)=>value!==prior.deps[i])){states[index]={deps:[...deps],cleanup:prior?.cleanup};effects.push(()=>{states[index].cleanup?.();states[index].cleanup=effect();});}}};
 const jsx=(type,props,key)=>({type,props,key});
 const context={exports:{},module:{exports:{}},require:key=>key.endsWith('business-presentation.js')?businessPresentation:key==='react'?{__esModule:true,default:react,...react}:key==='react/jsx-runtime'?{jsx,jsxs:jsx}:key==='../../data-app-public.jsx'?{Dialog:'Dialog',Dropdown:'Dropdown'}:key.endsWith('shop-category-model.js')?categories:key.endsWith('shop-management-model.js')?model:key.endsWith('shop-intake-model.js')?{readIntakeJson}:{},
 fetch:(url,options={})=>new Promise((resolve,reject)=>{assert.equal(url,'/__pdd_shop_manage');requests.push({url,options,resolve,reject});options.signal?.addEventListener('abort',()=>{const error=new Error('synthetic abort');error.name='AbortError';reject(error);},{once:true});}),setTimeout(fn,ms){const current=++timer;timers.set(current,{fn,ms});return current;},clearTimeout:id=>timers.delete(id),AbortController,Object,Array,Number,String,Boolean,Set,Map,Error,JSON};
 context.module.exports=context.exports;vm.runInNewContext(compiled,context,{filename:'ShopManagement.jsx'});
 const render=()=>{cursor=0;const nodes=walk(context.exports.ShopManagement(props));effects.splice(0).forEach(fn=>fn());return nodes;},flush=()=>new Promise(resolve=>setImmediate(resolve));
 return{requests,changes,timers,render,flush,get refreshes(){return refreshes;},get props(){return props;},async respond(index,data,status=200){requests[index].resolve(response(data,status));await flush();},setDirectory(value){props={...props,directory:value};},close(){render().find(node=>node.type==='Dialog').props.onClose();render();},reopen(){props={...props,open:true};return render();},dispose(){states.forEach(value=>value?.cleanup?.());timers.clear();}};
}

test('management directory preserves exact identities, zero counts and manual unclassified category',()=>{
 const data=directory({targets:[row({latest_card_count:0,run_count:0}),row({target_id:otherTarget,shop_id:otherShop,management_key:otherShop,is_deleted:true,shop_category:'new'})]});
 assert.equal(model.validateManagementDirectory(data),data);
 assert.deepEqual(model.managementCounts(data),{active:1,deleted:1});
 assert.deepEqual(model.managementCoverage(data.targets[0]),{cards:0,runs:0});
 assert.equal(model.managementRows(data)[0].shop_category,'unclassified');
 assert.equal(model.managementRows(data,{deleted:true,category:'new'})[0].target_id,otherTarget);
 assert.deepEqual(model.managementCoverage(row({latest_card_count:undefined,run_count:undefined})),{cards:null,runs:null});
});

test('same verified management key groups aliases without merging same-name shops',()=>{
 const alias=row({target_id:id('target','e')}),sameNameOther=row({target_id:otherTarget,shop_id:otherShop,management_key:otherShop});
 const rows=model.managementRows(directory({targets:[row(),alias,sameNameOther]}));
 assert.equal(rows.length,2);assert.equal(rows.find(value=>value.management_key===shopId).aliases.length,2);
 assert.equal(model.managementRows(directory(),{search:otherShop})[0].shop_id,otherShop);
 assert.throws(()=>model.validateManagementDirectory(directory({targets:[row(),{...alias,is_deleted:true}]})),/不一致/);
});

test('invalid or missing management metadata cannot become mutation authority',()=>{
 for(const patch of [{management_revision:-1},{management_revision:undefined},{targets:[row({target_id:'target_unknown'})]},{targets:[row({management_revision:3})]},{targets:[row({shop_category:'newly-guessed'})]},{targets:[row({management_key:''})]},{targets:[row({management_key:'arbitrary-target'})]},{targets:[row({can_delete:undefined})]},{targets:[row({latest_collection:{shop_id:otherShop}})]}])assert.throws(()=>model.validateManagementDirectory(directory(patch)));
 for(const selected of [row({can_manage:false}),row({can_delete:false}),row({can_delete:undefined}),row({is_deleted:true})])assert.throws(()=>model.managementPayload(selected,'delete'));
 assert.deepEqual(model.managementPayload(row(),'category','old'),{operation:'category',target_id:targetId,management_key:shopId,expected_revision:4,shop_category:'old'});
 assert.throws(()=>model.managementPayload(row(),'category','all'));
});

test('completion rejects wrong shop, operation, revision, deleted state, or history loss',()=>{
 const selected=row(),data=saved(directory(),selected,'delete');
 assert.equal(model.managementCompletion(data,selected,'delete').directory,data.directory);
 for(const patch of [{shop_id:otherShop},{target_id:otherTarget},{management_key:otherShop},{operation:'restore'},{management_revision:3},{is_deleted:false},{history_deleted:true},{website_collection_performed:true}])assert.throws(()=>model.managementCompletion({...data,receipt:{...data.receipt,...patch}},selected,'delete'));
 assert.throws(()=>model.managementCompletion({...data,directory:{...data.directory,targets:data.directory.targets.filter(value=>value.target_id!==targetId)}},selected,'delete'));
});

test('opening management sends no request and exposes accessible labels and truthful original counts',()=>{
 const h=harness();try{const nodes=h.render();assert.equal(h.requests.length,0);assert.equal(nodes.find(node=>node.type==='Dialog').props.title,'店铺管理');assert.match(text(nodes),/125 张商品原卡.*3 轮采集/);assert.ok(nodes.find(node=>node.type==='Dropdown'&&node.props.label==='分类：合成测试店 A'));assert.ok(nodes.find(node=>node.props['aria-label']==='删除店铺：合成测试店 B'));assert.match(text(nodes),/删除后从采集与分析列表移除，历史数据与图片保留，可恢复/);}finally{h.dispose();}
});

test('delete requires exact named confirmation, and cancel or closing never submits',()=>{
 const h=harness();try{let nodes=h.render();button(walk(forTarget(nodes,'合成测试店 A')),'删除店铺').props.onClick();nodes=h.render();assert.match(text(nodes),/删除店铺“合成测试店 A”？/);assert.match(text(nodes),new RegExp(targetId));assert.equal(h.requests.length,0);button(nodes,'取消').props.onClick();assert.equal(button(h.render(),'确认删除'),undefined);assert.equal(h.requests.length,0);nodes=h.render();button(walk(forTarget(nodes,'合成测试店 B')),'删除店铺').props.onClick();h.close();assert.equal(button(h.reopen(),'确认删除'),undefined);assert.equal(h.requests.length,0);}finally{h.dispose();}
});

test('confirmed delete performs one scoped request and removes the row only after validated receipt',async()=>{
 const h=harness();try{let nodes=h.render();button(walk(forTarget(nodes,'合成测试店 A')),'删除店铺').props.onClick();nodes=h.render();const click=button(nodes,'确认删除').props.onClick;click();click();assert.equal(h.requests.length,1);assert.deepEqual(JSON.parse(h.requests[0].options.body),{operation:'delete',target_id:targetId,management_key:shopId,expected_revision:4});assert.ok(forTarget(h.render(),'合成测试店 A'),'no optimistic disappearance');assert.equal(h.changes.length,0);await h.respond(0,saved(directory(),row(),'delete'));nodes=h.render();assert.equal(h.changes.length,1);assert.equal(forTarget(nodes,'合成测试店 A'),undefined);assert.ok(forTarget(nodes,'合成测试店 B'));assert.match(text(nodes),/已从采集与分析列表移除.*恢复/);button(nodes,'已删除 · 1').props.onClick();nodes=h.render();assert.ok(forTarget(nodes,'合成测试店 A'));assert.ok(button(nodes,'恢复店铺'));}finally{h.dispose();await h.flush();}
});

test('classifying one shop neither changes its neighbour nor starts collection',async()=>{
 const h=harness();try{h.render().find(node=>node.type==='Dropdown'&&node.props.label==='分类：合成测试店 B').props.onChange('new');assert.equal(h.requests.length,1);assert.deepEqual(JSON.parse(h.requests[0].options.body),{operation:'category',target_id:otherTarget,management_key:otherShop,expected_revision:4,shop_category:'new'});assert.equal(h.props.directory.targets[1].shop_category,'old');await h.respond(0,saved(directory(),directory().targets[1],'category','new'));const nodes=h.render();assert.equal(h.props.directory.targets[0].shop_category,'unclassified');assert.equal(h.props.directory.targets[1].shop_category,'new');assert.match(text(nodes),/“合成测试店 B”已标注为新店/);assert.equal(h.requests.every(value=>value.url==='/__pdd_shop_manage'),true);}finally{h.dispose();await h.flush();}
});

test('restore is explicit and preserves category without reclassifying deleted rows',async()=>{
 const initial=directory({targets:[row({is_deleted:true,shop_category:'old'})]}),h=harness(initial);try{button(h.render(),'已删除 · 1').props.onClick();let nodes=h.render();assert.equal(nodes.some(node=>node.type==='Dropdown'&&String(node.props.label).startsWith('分类：')),false);button(nodes,'恢复店铺').props.onClick();assert.deepEqual(JSON.parse(h.requests[0].options.body),{operation:'restore',target_id:targetId,management_key:shopId,expected_revision:4});await h.respond(0,saved(initial,initial.targets[0],'restore'));nodes=h.render();assert.match(text(nodes),/已恢复到店铺列表/);assert.equal(h.props.directory.targets[0].shop_category,'old');assert.equal(h.props.directory.targets[0].is_deleted,false);}finally{h.dispose();await h.flush();}
});

test('revision conflict refreshes but preserves original rows and requires a new selection',async()=>{
 const h=harness();try{button(walk(forTarget(h.render(),'合成测试店 A')),'删除店铺').props.onClick();button(h.render(),'确认删除').props.onClick();await h.respond(0,{error_code:'revision_conflict',message:'synthetic conflict'},409);const nodes=h.render();assert.equal(h.refreshes,1);assert.equal(h.changes.length,0);assert.ok(forTarget(nodes,'合成测试店 A'));assert.equal(button(nodes,'确认删除'),undefined);assert.match(text(nodes),/另一处已更新.*本次没有覆盖/);}finally{h.dispose();await h.flush();}
});

test('a directory update invalidates pending confirmation instead of deleting a stale row',()=>{
 const h=harness();try{button(walk(forTarget(h.render(),'合成测试店 A')),'删除店铺').props.onClick();const next=directory({management_revision:5,targets:directory().targets.map(value=>({...value,management_revision:5}))});h.setDirectory(next);const nodes=h.render();assert.equal(button(nodes,'确认删除').props.disabled,true);assert.match(text(nodes),/店铺列表已更新/);button(nodes,'确认删除').props.onClick();assert.equal(h.requests.length,0);}finally{h.dispose();}
});

test('wrong-scope success or network rejection retains original category and selection',async()=>{
 for(const invalid of [false,true]){const h=harness();try{h.render().find(node=>node.type==='Dropdown'&&node.props.label==='分类：合成测试店 A').props.onChange('old');if(invalid){const result=saved(directory(),row(),'category','old');await h.respond(0,{...result,receipt:{...result.receipt,shop_id:otherShop}});}else await h.respond(0,{message:'合成测试拒绝操作'},503);const nodes=h.render();assert.equal(h.changes.length,0);assert.equal(h.props.directory.targets[0].shop_category,'unclassified');assert.ok(forTarget(nodes,'合成测试店 A'));assert.equal(h.requests.length,1);assert.match(text(nodes),invalid?/不一致.*尚未确认/:/合成测试拒绝操作/);}finally{h.dispose();await h.flush();}}
});

test('active capture disables delete while reversible manual category remains available',()=>{
 const h=harness(directory({targets:[row({can_delete:false,management_block_reason:'本店正在采集，请等待结束。'})]}));try{const nodes=h.render(),deleteButton=button(nodes,'删除店铺');assert.equal(deleteButton.props.disabled,true);assert.match(deleteButton.props.title,/正在采集/);deleteButton.props.onClick();assert.equal(h.requests.length,0);const category=nodes.find(value=>value.type==='Dropdown'&&String(value.props.label).startsWith('分类：'));assert.equal(category.props.disabled,false);}finally{h.dispose();}
});

test('last active shop deletion shows an empty active list without substituting another shop',async()=>{
 const initial=directory({targets:[row()]}),h=harness(initial);try{button(h.render(),'删除店铺').props.onClick();button(h.render(),'确认删除').props.onClick();await h.respond(0,saved(initial,row(),'delete'));const nodes=h.render();assert.match(text(nodes),/暂无采集店铺/);assert.equal(nodes.some(value=>value.type==='article'),false);assert.equal(h.changes[0].receipt.shop_id,shopId);}finally{h.dispose();await h.flush();}
});

test('filter changes and unavailable metadata are read-only, and unmount abort prevents late callbacks',async()=>{
 const unavailable=harness(null);try{const nodes=unavailable.render();assert.match(text(nodes),/管理信息尚未载入/);assert.equal(button(nodes,'删除店铺'),undefined);button(nodes,'刷新店铺列表').props.onClick();assert.equal(unavailable.refreshes,1);assert.equal(unavailable.requests.length,0);}finally{unavailable.dispose();}
 const h=harness();try{let nodes=h.render();nodes.find(value=>value.type==='Dropdown'&&value.props.label==='店铺分类').props.onChange('old');nodes=h.render();assert.equal(forTarget(nodes,'合成测试店 A'),undefined);assert.ok(forTarget(nodes,'合成测试店 B'));assert.equal(h.requests.length,0);nodes.find(value=>value.type==='Dropdown'&&String(value.props.label).startsWith('分类：')).props.onChange('new');h.dispose();assert.equal(h.requests[0].options.signal.aborted,true);await h.respond(0,saved(directory(),directory().targets[1],'category','new'));assert.equal(h.changes.length,0);}finally{h.dispose();await h.flush();}
});

test('new category form cancels without saving and rejects duplicates before requesting',()=>{
 const h=harness();try{
  let nodes=h.render();button(nodes,'＋ 新增分类').props.onClick();nodes=h.render();
  assert.ok(nodes.find(node=>node.type==='form'&&node.props['aria-label']==='新增分类'));
  assert.equal(button(nodes,'保存分类').props.disabled,true);
  nodes.find(node=>node.props.id==='pdd-shop-category-name').props.onChange({target:{value:'老店'}});
  nodes=h.render();nodes.find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
  assert.equal(h.requests.length,0);assert.match(text(h.render()),/分类已存在/);
  button(h.render(),'取消新增').props.onClick();assert.equal(h.render().some(node=>node.type==='form'),false);
  assert.equal(h.requests.length,0);
 }finally{h.dispose();}
});

test('actual create form saves once, exposes custom options, assigns exact shop and filters',async()=>{
 const h=harness();try{
  button(h.render(),'＋ 新增分类').props.onClick();let nodes=h.render();
  nodes.find(node=>node.props.id==='pdd-shop-category-name').props.onChange({target:{value:' 二次元 '}});
  const submit=h.render().find(node=>node.type==='form').props.onSubmit;
  submit({preventDefault(){}});submit({preventDefault(){}});
  assert.equal(h.requests.length,1);assert.deepEqual(JSON.parse(h.requests[0].options.body),{operation:'category_create',category_name:'二次元',expected_revision:4});
  assert.equal(h.changes.length,0);assert.equal(h.render().find(node=>node.type==='Dropdown'&&node.props.label==='店铺分类').props.choices.includes(customCategory),false);
  await h.respond(0,created(directory()));nodes=h.render();
  assert.equal(h.changes.length,1);assert.equal(nodes.some(node=>node.type==='form'),false);
  const dropdown=nodes.find(node=>node.type==='Dropdown'&&node.props.label==='分类：合成测试店 A');
  assert.equal(dropdown.props.choiceLabels[customCategory],'二次元');assert.equal(dropdown.props.value,'unclassified');
  assert.match(text(nodes),/已新增“二次元”/);dropdown.props.onChange(customCategory);
  assert.deepEqual(JSON.parse(h.requests[1].options.body),{operation:'category',target_id:targetId,management_key:shopId,expected_revision:5,shop_category:customCategory});
  const next=h.props.directory;await h.respond(1,saved(next,next.targets[0],'category',customCategory));nodes=h.render();
  assert.equal(h.props.directory.targets[1].shop_category,'old');
  nodes.find(node=>node.type==='Dropdown'&&node.props.label==='店铺分类').props.onChange(customCategory);nodes=h.render();
  assert.ok(forTarget(nodes,'合成测试店 A'));assert.equal(forTarget(nodes,'合成测试店 B'),undefined);
 }finally{h.dispose();await h.flush();}
});

test('unconfirmed category creation keeps draft and original options; conflict refreshes',async()=>{
 for(const failure of ['wrong-scope','conflict']) {
  const h=harness();try{
   button(h.render(),'＋ 新增分类').props.onClick();h.render().find(node=>node.props.id==='pdd-shop-category-name').props.onChange({target:{value:'二次元'}});
   h.render().find(node=>node.type==='form').props.onSubmit({preventDefault(){}});
   if(failure==='wrong-scope') {const data=created(directory());data.directory.targets[0].shop_category=customCategory;await h.respond(0,data);}
   else await h.respond(0,{status:'failed',error_code:'revision_conflict',message:'合成版本冲突'},409);
   const nodes=h.render();assert.equal(h.changes.length,0);assert.equal(h.props.directory.management_revision,4);
   assert.equal(nodes.find(node=>node.props.id==='pdd-shop-category-name').props.value,'二次元');
   assert.equal(nodes.find(node=>node.type==='Dropdown'&&node.props.label==='店铺分类').props.choices.includes(customCategory),false);
   assert.equal(h.refreshes,failure==='conflict'?1:0);
  }finally{h.dispose();await h.flush();}
 }
});

test('custom-category shop deletion keeps exact confirmation and can be restored',async()=>{
 const initial=created(directory()).directory;initial.targets[0].shop_category=customCategory;
 const h=harness(initial);try{
  let nodes=h.render();button(walk(forTarget(nodes,'合成测试店 A')),'删除店铺').props.onClick();nodes=h.render();
  assert.equal(button(nodes,'确认删除').props.disabled,false);button(nodes,'确认删除').props.onClick();
  await h.respond(0,saved(initial,initial.targets[0],'delete'));nodes=h.render();
  button(nodes,'已删除 · 1').props.onClick();nodes=h.render();assert.match(text(nodes),/二次元/);
  button(nodes,'恢复店铺').props.onClick();const next=h.props.directory;await h.respond(1,saved(next,next.targets[0],'restore'));
  assert.equal(h.props.directory.targets[0].shop_category,customCategory);assert.equal(h.props.directory.targets[0].is_deleted,false);
 }finally{h.dispose();await h.flush();}
});
