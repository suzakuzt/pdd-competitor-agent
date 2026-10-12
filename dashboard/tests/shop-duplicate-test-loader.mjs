import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';
import * as duplicateModel from '../src/content/dashboard/shop-duplicate-model.js';
import {dataUpdateTime} from '../src/content/dashboard/data-time.js';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const jsx=(type,props,key)=>({type,props,key});
const context={exports:{},module:{exports:{}},require:id=>{
 if(id==='react')return {__esModule:true,default:{}};
 if(id==='react/jsx-runtime')return {jsx,jsxs:jsx};
 if(id.endsWith('data-time.js'))return {dataUpdateTime};
 throw new Error(`Unexpected duplicate notice import: ${id}`);
}};
context.module.exports=context.exports;
vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/ShopDuplicateNotice.jsx'),'utf8'),{commonjs:true}),context,{filename:'ShopDuplicateNotice.jsx'});

export {duplicateModel};
export const duplicateNotice=context.exports;
export const newDuplicateResponse=()=>({status:'ok',kind:'shop_duplicate',result:'new',duplicate:false,matches:[],match_basis:'none',checked_at:'2026-10-11T00:00:00Z'});
export const nodesText=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(nodesText).join(''):nodesText(node?.props?.children??'');
export function collectNodes(node,nodes=[]){
 if(Array.isArray(node)){for(const item of node)collectNodes(item,nodes);return nodes;}
 if(!node||typeof node!=='object')return nodes;
 if(typeof node.type==='function')return collectNodes(node.type(node.props),nodes);
 nodes.push(node);collectNodes(node.props?.children,nodes);return nodes;
}
