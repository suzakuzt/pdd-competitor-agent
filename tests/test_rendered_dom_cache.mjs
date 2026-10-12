// Isolated public-DOM calculation tests; no browser, source batch or DB writes.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readRenderedDom} from '../scripts/rendered_capture_driver.mjs';
const SHOP='SYNTHETIC DOM CACHE SHOP';
class Element{
 constructor({text='',top=0,height=20,width=200,hidden=false,attrs={},card=false}={}){this.textContent=text;this.innerText=text;this.box={top,bottom:top+height,left:0,right:width,width,height};this.hidden=hidden;this.attrs=attrs;this.children=[];this.parentElement=null;this.selectors={};this.card=card;this.style={display:'block',visibility:'visible',opacity:'1'};this.rectReads=0;this.styleReads=0;this.visibilityReads=0;}
 append(...children){for(const child of children){this.children.push(child);child.parentElement=this;}return this;}
 getBoundingClientRect(){this.rectReads++;return {...this.box};}
 getAttribute(key){return this.attrs[key]??null;}
 checkVisibility(){this.visibilityReads++;return true;}
 contains(other){return other===this||this.children.some(e=>e.contains(other));}
 matches(selector){return selector==='.goodsItem_R1ok0MpS'&&this.card;}
 querySelector(selector){return this.selectors[selector]??null;}
 querySelectorAll(selector){if(selector==='*')return this.children.flatMap(e=>[e,...e.querySelectorAll('*')]);if(selector==='.goodsItem_R1ok0MpS')return this.children.flatMap(e=>e.card?[e]:e.querySelectorAll(selector));return [];}
 closest(){return null;}
}
function fixture(count=2000){
 const body=new Element({text:SHOP}),list=new Element({height:400000,width:1000}),column=new Element({height:400000,width:1000}),cards=Array.from({length:count},(_,i)=>{
  const card=new Element({text:`SYNTHETIC ${i}`,top:100+i*160,height:150,card:true}),title=new Element({text:`SYNTHETIC ${i}`}),image=new Element({attrs:{src:`https://example.invalid/${i}.png`}}),want=new Element({text:'已有12人想拼'});
  card.selectors={'.goodsName_dT8mZSNd':title,'.goodsImage_fU27dxbk img':image,'.salesTip_qUlLfJr3':want};card.append(title,image,want);return card;
 });
 body.append(list);list.append(column);column.append(...cards);return {body,list,column,cards,markers:[]};
}
function read(f,{serialized=false,horizontal=false}={}){
 const before={document:globalThis.document,location:globalThis.location,innerWidth:globalThis.innerWidth,innerHeight:globalThis.innerHeight,getComputedStyle:globalThis.getComputedStyle};
 try{
  globalThis.document={body:f.body,scrollingElement:{scrollTop:0,scrollHeight:400000},querySelector:()=>f.list,querySelectorAll:()=>f.markers};
  globalThis.location={href:'https://mobile.yangkeduo.com/mall_page.html?mall_id=123'};globalThis.innerWidth=1000;globalThis.innerHeight=600;
  globalThis.getComputedStyle=e=>{e.styleReads++;return e.style;};
  const callback=serialized?new Function(`return (${readRenderedDom.toString()});`)():readRenderedDom;
  return callback({shopName:SHOP,...(horizontal?{horizontalLayoutPolicy:'column_relative_horizontal_v1'}:{})});
 }finally{for(const [key,value]of Object.entries(before))if(value===undefined)delete globalThis[key];else globalThis[key]=value;}
}
test('2000 formal cards reuse shared ancestor styles and repeated label geometry exactly once per synchronous read',()=>{
 const f=fixture(),end=new Element({text:'本店暂无更多商品',top:350000});f.body.append(end);f.markers=[end];
 const result=read(f,{serialized:true,horizontal:true});assert.equal(result.cards.length,2000);assert.equal(result.slotManifest.length,2000);assert.equal(result.columnLayoutVerified,true);assert.equal(result.endBoundaryObserved,false);
 for(const e of [f.body,f.list,f.column])assert.equal(e.styleReads,1);assert.equal(f.list.rectReads,1);assert.equal(f.column.rectReads,1);assert.equal(end.rectReads,1);assert.equal(end.visibilityReads,1);
 for(const card of f.cards){assert.equal(card.rectReads,1);assert.equal(card.styleReads,1);assert.equal(card.visibilityReads,1);assert.equal(card.selectors['.salesTip_qUlLfJr3'].rectReads,1);assert.equal(result.cards[f.cards.indexOf(card)].wantPinRaw,'已有12人想拼');}
 assert.equal(result.cards[1999].position.top,100+1999*160);assert.equal(result.cards[1999].horizontalGeometry.width,200);assert.equal(result.cards[1999].inViewport,false);
});
test('the next formal read takes fresh style, geometry, labels and public end evidence from the same DOM nodes',()=>{
 const f=fixture(2),end=new Element({text:'本店暂无更多商品',top:1000});f.body.append(end);f.markers=[end];const first=read(f);assert.equal(first.cards.length,2);assert.equal(first.endBoundaryObserved,false);
 f.cards[0].style.display='none';f.cards[1].box.top=300;f.cards[1].box.bottom=450;end.box.top=500;end.box.bottom=520;
 const next=read(f);assert.equal(next.cards.length,1);assert.equal(next.slotManifest[0].state,'excluded_hidden');assert.equal(next.cards[0].position.top,300);assert.equal(next.endBoundaryObserved,true);assert.equal(next.cards[0].wantPinRaw,'已有12人想拼');
 for(const e of [f.body,f.list,f.column])assert.equal(e.styleReads,2);assert.equal(f.cards[0].rectReads,2);assert.equal(f.cards[0].styleReads,2);assert.equal(end.rectReads,2);
});
test('shared hidden ancestry excludes 2000 actual slots and public markers without creating cards or end evidence',()=>{
 const f=fixture(),end=new Element({text:'本店暂无更多商品',top:500});f.list.append(end);f.markers=[end];f.list.style.opacity='0';
 const result=read(f);assert.equal(result.loadedCardCount,2000);assert.equal(result.cards.length,0);assert.equal(result.endBoundaryObserved,false);assert.equal(result.readCoverageBottom,null);assert(result.slotManifest.every(slot=>slot.state==='excluded_hidden'));
 assert.equal(f.list.styleReads,1);assert.equal(f.column.styleReads,1);assert(f.cards.every(card=>card.styleReads===1&&card.rectReads===1));assert.equal(f.body.styleReads,0);
});
