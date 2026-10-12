import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as intakeModel from '../src/content/dashboard/shop-intake-model.js';
import * as progressModel from '../src/content/dashboard/collection-progress.js';
import {beijing} from '../src/content/dashboard/pdd-model.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const compiled=compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopIntake.jsx'),'utf8'),{commonjs:true});
const text=n=>typeof n==='string'||typeof n==='number'?String(n):Array.isArray(n)?n.map(text).join(''):text(n?.props?.children??'');

test('the actual stale-snapshot target view keeps the newest failed capture and the older verified saved-data entry separate',()=>{
 const shopId='shop_'+'1'.repeat(24),old={id:'collect_'+'2'.repeat(32),kind:'shop',shop_id:shopId,status:'manual_review',ended_at:'2026-10-08T11:33:16Z',partial_publication:{shop_id:shopId,run_id:'run_'+'3'.repeat(24),status:'partial',cards:2000,image_saved:1886,image_missing:114,dashboard_built:true,verified:true}},latest={id:'collect_'+'4'.repeat(32),kind:'shop',shop_id:shopId,status:'manual_review',reason:'storefront_load_timeout',capture_lock_released:true,session:{status:'partial'},progress:{cards:2000,terminal:true,capture_complete:false,accepted_into_history:false}};
 const target={target_id:'target_'+'5'.repeat(24),shop_id:shopId,display_name:'合成店',directory_live:true,latest_collection:latest,onboarding:{job:old}};
 const react={useState:initial=>[initial,()=>{}]},jsx=(type,props,key)=>({type,props,key}),requests=[];
 const context={exports:{},module:{exports:{}},require:id=>id==='react'?{__esModule:true,default:react,...react}:id==='react/jsx-runtime'?{jsx,jsxs:jsx}:id.endsWith('shop-intake-model.js')?intakeModel:id.endsWith('collection-progress.js')?progressModel:id.endsWith('pdd-model.js')?{beijing}:id==='../../data-app-public.jsx'?{useDataApp:()=>({queries:{}})}:{},window:{location:{href:'http://localhost:8878/?pdd_target=old&f.run_id=stale'}},fetch:(...args)=>{requests.push(args);throw new Error('Rendering must not collect or publish');}};
 context.module.exports=context.exports;vm.runInNewContext(compiled,context);
 const root=context.exports.ShopTargetEmpty({selection:{state:'awaiting_snapshot',target,label:'已有数据 · 待载入'},onAdd:()=>{},onChange:()=>{}}),nodes=[];
 function collect(node){if(Array.isArray(node))return node.forEach(collect);if(!node||typeof node!=='object')return;nodes.push(node);collect(node.props?.children);}collect(root);
 assert.match(text(root),/本次采集：店铺底部加载超时/);assert.match(text(root),/已读取 2000 张商品.*本轮尚未保存/);assert.match(text(root),/本轮占用已释放/);assert.match(text(root),/最近已保存：2000 张商品（部分采集）/);assert.ok(text(root).includes(beijing(old.ended_at)));assert.ok(text(root).includes('主图 1886 / 2000 · 待补 114'));assert.doesNotMatch(text(root),/采集已完成|本店采集完成/);
 const link=nodes.find(n=>n.type==='a'&&text(n)==='查看本店数据');assert.ok(link);const href=new URL(link.props.href,context.window.location.href);assert.equal(href.searchParams.get('pdd_shop'),shopId);assert.equal(href.searchParams.has('pdd_target'),false);assert.equal(href.searchParams.has('f.run_id'),false);assert.equal(requests.length,0);assert.equal(latest.status,'manual_review');
});
