import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as directory from '../src/content/dashboard/collection-directory-model.js';
import * as categories from '../src/content/dashboard/shop-category-model.js';
import * as intake from '../src/content/dashboard/shop-intake-model.js';
import * as request from '../src/content/dashboard/collection-request.js';
import * as business from '../src/content/dashboard/business-presentation.js';
const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler(),S1='shop_'+'1'.repeat(24),S2='shop_'+'2'.repeat(24),T1='target_'+'3'.repeat(24),T2='target_'+'4'.repeat(24),GROUP='shop_group_'+'5'.repeat(24),CATEGORY='category_'+'6'.repeat(24);
const text=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(text).join(''):text(node?.props?.children??'');
const nodes=(node,result=[])=>{if(Array.isArray(node)){for(const value of node)nodes(value,result);return result;}if(!node||typeof node!=='object')return result;if(typeof node.type==='function')return nodes(node.type(node.props),result);result.push(node);nodes(node.props?.children,result);return result;};
const button=(tree,label)=>tree.find(node=>node.type==='button'&&text(node)===label);
const body=()=>{const group={id:GROUP,category_id:CATEGORY,primary_shop_id:S1,shop_ids:[S1,S2],target_ids:[T1,T2],basis:'associated_share_source',review_required:true,source_evidence_verified:true,same_store_identity_verified:false};return {status:'ok',management_revision:1,shop_categories:[...Object.entries(categories.SHOP_CATEGORIES).map(([id,label])=>({id,label})),{id:CATEGORY,label:'二次元'}],onboardings:[],targets:[S1,S2].map((sid,index)=>({target_id:index?T2:T1,shop_id:sid,display_name:index?'第二原入口':'第一原入口',observed_shop_name:'合成同名店',shop_category:CATEGORY,status:'observed',identity_status:'stable_url',source_url:`https://example.invalid/entry-${index+1}`,shop_verification:{group_id:GROUP,primary_shop_id:S1,related_shop_ids:[S1,S2],group_category:CATEGORY,basis:group.basis,source_evidence_verified:true,same_store_identity_verified:false,display_deduplicated:true,review_required:true}})),shop_verification:{groups:[group]}};};
const reply=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>data});
const flush=()=>new Promise(done=>setImmediate(done));
const source=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/CollectionDirectory.jsx'),'utf8'),{commonjs:true});
const directorySource=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopDirectory.jsx'),'utf8'),{commonjs:true});

// Production JSX and full-directory validation run here. All network and parent
// acceptance functions are local mocks, never a business operation.
function harness(fetcher=async()=>reply(body()),onVerified=()=>true){
 let cursor=0,props={onVerified};const state=[],effects=[],requests=[];
 const react={useState(initial){const index=cursor++;if(!(index in state))state[index]=typeof initial==='function'?initial():initial;return [state[index],value=>state[index]=typeof value==='function'?value(state[index]):value];},useRef(initial){const index=cursor++;return state[index]??(state[index]={current:initial});},useEffect(effect,deps){const index=cursor++;if(!state[index]){state[index]={};effects.push(()=>state[index].cleanup=effect());}}};
 const jsx=(type,props,key)=>({type,props,key}),modules={'collection-directory-model.js':directory,'shop-category-model.js':categories,'shop-intake-model.js':intake,'collection-request.js':request,'business-presentation.js':business};
 const context={exports:{},module:{exports:{}},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:modules[path.basename(id)]||{},fetch:(url,options={})=>{requests.push({url,options});assert.equal(url,'/__pdd_shop_verify');assert.equal(options.body,undefined);assert.ok(!options.method||options.method==='GET');return fetcher(url,options);},URL,AbortController,Set,Map,Number,Object,Array,Boolean,Date,setTimeout,clearTimeout};
 context.module.exports=context.exports;vm.runInNewContext(directorySource,context,{filename:'ShopDirectory.jsx'});modules['ShopDirectory.jsx']=context.exports;context.exports={};context.module={exports:context.exports};vm.runInNewContext(source,context,{filename:'CollectionDirectory.jsx'});
 return {requests,exports:context.exports,render(extra={}){props={...props,...extra};cursor=0;const result=nodes(context.exports.ShopVerificationControl(props));effects.splice(0).forEach(fn=>fn());return result;},async click(){const control=button(this.render(),'验证店铺');assert.ok(control);assert.notEqual(control.props.disabled,true);return control.props.onClick();},dispose(){for(const value of state)value?.cleanup?.();}};
}
test('verification control renders without requests and one explicit click reads and accepts the complete original directory',async()=>{
 const data=body(),accepted=[],h=harness(async()=>reply(data),value=>accepted.push(value));try{assert.equal(h.requests.length,0);h.render();assert.equal(h.requests.length,0);await h.click();assert.equal(h.requests.length,1);assert.equal(h.requests[0].options.credentials,'same-origin');assert.equal(h.requests[0].options.cache,'no-store');assert.equal(accepted[0],data);assert.match(text(h.render()),/已核对 2 个店铺入口 · 归并 1 组/);assert.doesNotMatch(text(h.render()),/shop_|target_|group_id|\{.*\}/);}finally{h.dispose();}
});
test('duplicate click while verification is pending has one GET and no earlier acceptance or success notice',async()=>{
 let resolve;const pending=new Promise(done=>resolve=done),accepted=[],h=harness(()=>pending,data=>accepted.push(data));try{const first=button(h.render(),'验证店铺'),a=first.props.onClick();await first.props.onClick();assert.equal(h.requests.length,1);assert.equal(accepted.length,0);assert.equal(button(h.render(),'正在验证…').props.disabled,true);assert.doesNotMatch(text(h.render()),/已核对/);resolve(reply(body()));await a;assert.equal(accepted.length,1);}finally{h.dispose();}
});
test('malformed or unproven service groups keep the existing directory and show a short error without technical fields',async()=>{
 for(const mutate of [data=>delete data.shop_verification,data=>data.shop_verification.groups[0].source_evidence_verified=false,data=>data.targets[1].shop_verification.related_shop_ids=[S1],data=>data.shop_verification.groups[0].primary_shop_id='shop_'+'f'.repeat(24)]){
  const data=body();mutate(data);const accepted=[],h=harness(async()=>reply(data),value=>accepted.push(value));try{await h.click();assert.equal(accepted.length,0);assert.match(text(h.render()),/不完整|依据尚未确认/);assert.doesNotMatch(text(h.render()),/source_evidence|related_shop_ids|shop_|group_id/);assert.equal(h.requests.length,1);}finally{h.dispose();}
 }
});
test('consumer rejection cannot claim directory verification was applied and does not automatically retry',async()=>{
 const h=harness(undefined,()=>false);try{await h.click();assert.match(text(h.render()),/未同步/);assert.doesNotMatch(text(h.render()),/已核对/);assert.equal(h.requests.length,1);}finally{h.dispose();}
});
test('unmount aborts a pending verification and ignores its late receipt without accepting or restarting anything',async()=>{
 let resolve;const pending=new Promise(done=>resolve=done),accepted=[],h=harness(()=>pending,value=>accepted.push(value));const action=button(h.render(),'验证店铺').props.onClick();await flush();h.dispose();assert.equal(h.requests[0].options.signal.aborted,true);resolve(reply(body()));await action;assert.equal(accepted.length,0);assert.equal(h.requests.length,1);
});
test('disabled verification handler performs no request even when a captured handler is invoked',async()=>{
 const h=harness();try{const control=button(h.render({disabled:true}),'验证店铺');assert.equal(control.props.disabled,true);await control.props.onClick();assert.equal(h.requests.length,0);}finally{h.dispose();}
});
test('associated badge is concise and never upgrades share-source evidence to confirmed same-store identity',()=>{
 const h=harness();try{const data=body(),entry=directory.collectionDirectory({},data.targets,categories.shopCategoryLabels(data),data.shop_verification)[0];const tree=nodes(h.exports.CollectionVerificationBadge({entry}));assert.equal(text(tree),'关联入口 · 待核验');assert.doesNotMatch(text(tree),/已核验身份|已确认同店|shop_|target_|same_store/);}finally{h.dispose();}
});
test('each original member view/history callback retains its exact target and original source link',()=>{
 const h=harness(),selected=[],history=[];try{const data=body(),entry=directory.collectionDirectory({},data.targets,categories.shopCategoryLabels(data),data.shop_verification)[0],tree=nodes(h.exports.CollectionVerificationMembers({entry,onSelectTarget:id=>selected.push(id),onOpenHistory:id=>history.push(id)}));const controls=tree.filter(node=>node.type==='button'&&text(node)==='查看此入口'),historyButtons=tree.filter(node=>node.type==='button'&&text(node)==='查看此入口历史');controls[1].props.onClick();historyButtons[1].props.onClick();assert.deepEqual(selected,[T2]);assert.deepEqual(history,[T2]);assert.equal(tree.filter(node=>node.type==='a')[1].props.href,'https://example.invalid/entry-2');assert.match(text(tree),/实际店铺身份仍待核对/);assert.doesNotMatch(text(tree),/shop_|target_|group_id/);assert.equal(h.requests.length,0);}finally{h.dispose();}
});
