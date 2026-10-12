// Offline DOM fixtures only. No browser, website requests or business writes.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import vm from 'node:vm';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {createRenderedCapture,readRenderedDom} from '../scripts/rendered_capture_driver.mjs';
import {createCapture} from '../scripts/live_capture_driver.mjs';

const SOURCE_URL='https://mobile.yangkeduo.com/mall_page.html?mall_id=900001';
class Node {
 constructor(text='',{className='',top=100,left=0,width=200,height=20,hidden=false,inline=false,attrs={}}={}){
  Object.assign(this,{text,className,top,left,width,height,hidden,inline,attrs,children:[],parentElement:null});
 }
 append(...nodes){for(const node of nodes){node.parentElement=this;this.children.push(node);}return this;}
 get textContent(){return this.text+this.children.map(node=>node.textContent).join('');}
 get innerText(){return this.text+[...this.children].filter(node=>node.checkVisibility()).map(node=>node.innerText).join(this.inline?'':'\n');}
 getBoundingClientRect(){return {top:this.top,bottom:this.top+this.height,left:this.left,width:this.width,height:this.height};}
 getAttribute(key){return this.attrs[key]??null;}
 contains(node){return node===this||this.children.some(child=>child.contains(node));}
 checkVisibility(){for(let node=this;node;node=node.parentElement)if(node.hidden)return false;return true;}
 matches(selector){return selector==='.goodsItem_R1ok0MpS'&&this.className==='goodsItem_R1ok0MpS';}
 descendants(){return this.children.flatMap(node=>[node,...node.descendants()]);}
 querySelector(selector){
  const classes={'.goodsName_dT8mZSNd':'goodsName_dT8mZSNd','.salesTip_qUlLfJr3':'salesTip_qUlLfJr3'};
  if(classes[selector])return this.descendants().find(node=>node.className===classes[selector])??null;
  if(selector==='.goodsImage_fU27dxbk img')return this.descendants().find(node=>node.className==='image')??null;
  return null;
 }
 querySelectorAll(selector){
  if(selector==='*')return this.descendants();
  if(selector==='.goodsItem_R1ok0MpS')return this.descendants().filter(node=>node.matches(selector));
  if(selector.includes('.priceDesc_'))return this.descendants().filter(node=>node.className==='price');
  return [];
 }
 closest(){return null;}
}
function fixture({title='SYNTHETIC PRODUCT',tip='已拼0件',labels=[],outside='本店已有999人想拼'}={}){
 const card=new Node('',{className:'goodsItem_R1ok0MpS',top:100,height:160});
 const titleNode=new Node('',{className:'goodsName_dT8mZSNd'}).append(new Node(title));
 card.append(titleNode,new Node(tip,{className:'salesTip_qUlLfJr3'}),
  new Node('',{className:'image',attrs:{src:'https://example.invalid/original.png'}}),new Node('¥2',{className:'price'}));
 for(const label of labels){
  const spec=typeof label==='string'?{raw:label}:label;
  const node=new Node(spec.split?'':spec.raw,{hidden:spec.hidden,inline:spec.split});
  if(spec.split)node.append(...spec.raw.match(/\d+|[^\d]+/g).map(text=>new Node(text)));
  if(spec.hiddenNumber)for(const child of node.children)if(/^\d+$/.test(child.text))child.hidden=true;
  if(spec.hiddenParent)card.append(new Node('',{hidden:true}).append(node));else card.append(node);
 }
 const column=new Node().append(card),list=new Node('',{top:50,height:500}).append(column);
 const boundary=new Node('本店暂无更多商品',{top:275,height:20});
 const body=new Node('SYNTHETIC SHOP\n'+outside).append(list,boundary);
 const document={scrollingElement:{scrollTop:0,scrollHeight:500},body,
  querySelector:selector=>selector==='.waterfall-list-container_egohG8wQ'?list:null,
  querySelectorAll:selector=>selector==='div,p,span'?body.descendants():[]};
 const context={document,location:{href:SOURCE_URL},innerHeight:300,innerWidth:1000,URL,
  getComputedStyle:node=>({display:node.hidden?'none':'block',visibility:'visible',opacity:'1'})};
 const evaluate=(fn,arg)=>vm.runInNewContext(`(${fn.toString()})(${JSON.stringify(arg)})`,context);
 return {evaluate,card};
}
async function both(spec,check){
 const temp=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-wantpin-synthetic-'));
 try{
  for(const [name,create]of [['rendered',createRenderedCapture],['live',createCapture]]){
   const dom=fixture(spec),tab={id:'SYNTHETIC',playwright:{evaluate:async(fn,arg)=>dom.evaluate(fn,arg)},scroll:async()=>assert.fail('no scrolling requested')};
   const directory=path.join(temp,name),capture=await create(tab,directory,{sourceUrl:SOURCE_URL,shopName:'SYNTHETIC SHOP',checkpointReference:'SYNTHETIC_ONLY'});
   const progress=await capture.capture();assert.equal(progress.stop,null,JSON.stringify(progress));
   assert.equal(progress.seen,1,JSON.stringify(dom.evaluate(readRenderedDom,{shopName:'SYNTHETIC SHOP'})));
   const snapshot=await capture.snapshot();assert.equal(snapshot.status,'complete');assert.equal(snapshot.rows.length,1);
   const batch=JSON.parse(await fs.readFile(path.join(directory,'batch_0001.json'),'utf8'));
   assert.deepEqual(snapshot.rows[0].wantPinRaw,batch.cards[0].wantPinRaw);
   assert.deepEqual(snapshot.rows[0].wantPinSource,batch.cards[0].wantPinSource);
   check(snapshot.rows[0],name,dom);
  }
 }finally{await fs.rm(temp,{recursive:true});}
}

test('card-level exact labels remain original raw in both driver snapshots and batches',async()=>{
 for(const raw of ['123人想拼','想拼123人','已有123人想拼','  已有 123 人 想拼  ','0人想拼','1,234人想拼']){
  await both({tip:raw},row=>{
   assert.equal(row.wantPinRaw,raw.trim());assert.equal(row.wantPinSource,'rendered_dom_card');
   assert.equal(row.salesRaw,null);assert.equal(row.displayTipRaw,raw.trim());
   assert.equal(Object.hasOwn(row,'wantPinValue'),false);assert.equal(row.title,'SYNTHETIC PRODUCT');
   assert.equal(row.imageUrl,'https://example.invalid/original.png');
  });
 }
});
test('separate and nested rendered labels are read without replacing sold count',async()=>{
 for(const labels of [['456人想拼'],[{raw:'已有 456 人想拼',split:true}]]){
  await both({tip:'已抢11件',labels},row=>{
   assert.equal(row.wantPinRaw,typeof labels[0]==='string'?labels[0]:labels[0].raw);
   assert.equal(row.salesRaw,'已抢11件');assert.equal(row.displayTipRaw,'已抢11件');
   assert.ok(row.rawText.includes('想拼'));assert.equal(row.wantPinSource,'rendered_dom_card');
  });
 }
});
test('fuzzy labels are preserved raw with no fabricated numeric value',async()=>{
 for(const raw of ['1万+人想拼','已有10+人想拼','想拼1.2万人','１２３人想拼','2千以上人想拼']){
  await both({labels:[raw]},row=>{assert.equal(row.wantPinRaw,raw);assert.equal(Object.hasOwn(row,'wantPinValue'),false);});
 }
});
test('title, storefront totals, sold counts and unrelated numeric labels never become want-pin',async()=>{
 for(const spec of [
  {title:'123人想拼',tip:'已拼123件'},
  {tip:'已抢123件',outside:'已有123人想拼'},
  {tip:'收藏123人',labels:['评价123条','已售123件','商品123人想拼系列','想拼','人想拼']},
 ])await both(spec,row=>{assert.equal(row.wantPinRaw,null);assert.equal(row.wantPinSource,null);});
});
test('hidden labels and conflicting card labels remain unknown rather than zero',async()=>{
 for(const labels of [[{raw:'123人想拼',hidden:true}],[{raw:'123人想拼',hiddenParent:true}],['123人想拼','456人想拼']]){
  await both({labels},row=>{assert.equal(row.wantPinRaw,null);assert.equal(row.wantPinSource,null);});
 }
});
test('hidden numeric descendants cannot fabricate a visible want-pin count',async()=>{
 await both({labels:[{raw:'123人想拼',split:true,hiddenNumber:true}]},row=>{
  assert.equal(row.wantPinRaw,null);assert.equal(row.wantPinSource,null);
  assert.ok(row.rawText.includes('人想拼'));assert.equal(row.rawText.includes('123'),false);
 });
});
test('rendered offviewport cards preserve visible label text without requiring screen visibility',()=>{
 const dom=fixture({labels:['321人想拼']});
 dom.card.top=700;for(const node of dom.card.descendants())node.top=700;
 // Keep the fixture end marker after the card, as in a loaded long list.
 const body=dom.card.parentElement.parentElement.parentElement;body.children.at(-1).top=975;
 const result=dom.evaluate(readRenderedDom,{shopName:'SYNTHETIC SHOP'});
 assert.equal(result.cards[0].inViewport,false);assert.equal(result.cards[0].wantPinRaw,'321人想拼');
 assert.equal(result.cards[0].wantPinSource,'rendered_dom_card');
});
test('duplicate nested copies of one label do not create an ambiguity or shared object references',async()=>{
 await both({tip:'123人想拼',labels:[{raw:'123人想拼',split:true}]},row=>assert.equal(row.wantPinRaw,'123人想拼'));
 const dom=fixture({tip:'123人想拼'}),result=dom.evaluate(readRenderedDom,{shopName:'SYNTHETIC SHOP'});
 const seen=new WeakSet();assert.doesNotThrow(()=>JSON.stringify(result,(_key,value)=>{
  if(value&&typeof value==='object'){assert.equal(seen.has(value),false);seen.add(value);}return value;
 }));
});
