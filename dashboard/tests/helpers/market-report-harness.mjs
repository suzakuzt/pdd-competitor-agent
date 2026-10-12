import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';

const root=path.resolve(import.meta.dirname,'../../..');
const content=path.join(root,'dashboard/src/content/dashboard');
const {loadPrebuiltCompiler}=await import(pathToFileURL('F:/LinXiaoRun/PDDCompetitorAgent/runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs'));
const compiler=await loadPrebuiltCompiler();
export const reportResponse=data=>({ok:true,status:data.status==='running'?202:200,json:async()=>data});
export const nodeText=node=>typeof node==='string'||typeof node==='number'?String(node):Array.isArray(node)?node.map(nodeText).join(''):nodeText(node?.props?.children||'');
export const settle=async()=>{for(let i=0;i<20;i++)await Promise.resolve();};

// Canonical JSX, isolated React hooks, controlled HTTP/timers. No browser or live POST.
export async function reportHarness({name='AgentMarketReport',queries={},snapshot={},fetchImpl=async()=>reportResponse({status:'empty'}),resolveChildren=true}={}){
 let current=null,timerSequence=0;
 const frames=new Map(),timers=new Map(),pending=[],modules={},compiled=new Map(),requests=[];
 const react={
  useState(initial){const frame=current,index=frame.cursor++;if(!(index in frame.states))frame.states[index]=typeof initial==='function'?initial():initial;return [frame.states[index],value=>frame.states[index]=typeof value==='function'?value(frame.states[index]):value];},
  useRef(initial){const frame=current,index=frame.cursor++;return frame.states[index]??(frame.states[index]={current:initial});},
  useMemo(fn,deps){const frame=current,index=frame.cursor++,old=frame.states[index];if(old&&deps?.length===old.deps?.length&&deps.every((value,i)=>Object.is(value,old.deps[i])))return old.value;const value=fn();frame.states[index]={deps,value};return value;},
  useEffect(fn,deps){const frame=current,index=frame.cursor++,old=frame.effects[index];if(old&&deps?.length===old.deps?.length&&deps.every((value,i)=>Object.is(value,old.deps[i])))return;pending.push(()=>{old?.cleanup?.();frame.effects[index]={deps,cleanup:fn()};});}
 };
 const owned=['AgentMarketReport','AgentSearch','AgentWorkspaceResult','AgentOperationResult','AgentInsightBrief','AgentMarketClassification','AgentMarketGrowth'];
 for(const file of owned){const source=fs.readFileSync(path.join(content,file+'.jsx'),'utf8');for(const match of source.matchAll(/from ['"]\.\/([^'"]+\.js)['"]/gu)){const filename=match[1];if(!modules[filename])modules[filename]=await import(pathToFileURL(path.join(content,filename)));}}
 const jsx=(type,props,key)=>({type,props:props||{},key});
 const shared=new Proxy({useDataApp:()=>({queries,snapshot})},{get:(target,key)=>target[key]??String(key)});
 const load=file=>{
  if(compiled.has(file))return compiled.get(file);
  const exports={};compiled.set(file,exports);
  const context={exports,module:{exports},require:id=>{
   if(id==='react')return {__esModule:true,default:react,...react};
   if(id==='react/jsx-runtime')return {jsx,jsxs:jsx,Fragment:'Fragment'};
   if(id==='../../data-app-public.jsx')return shared;
   const filename=path.basename(id);
   if(modules[filename])return modules[filename];
   if(filename==='AgentInsightBrief.jsx'){const exports=load(filename);return {...exports,AgentInsightBrief:'AgentInsightBrief',AgentShopChoices:'AgentShopChoices',AgentDecisionFacts:'AgentDecisionFacts'};}
   if(owned.includes(path.basename(filename,'.jsx')))return load(filename);
   if(filename.endsWith('.css'))return {};
   return new Proxy({__esModule:true,default:filename},{get:(target,key)=>target[key]??String(key)});
  },fetch:async(url,options)=>{requests.push({url,options});return url==='/__pdd_agent_status'?reportResponse({status:'ready'}):fetchImpl(url,options);},window:{localStorage:{getItem:()=>null,setItem(){}},location:{reload(){}}},Map,Set,Date,JSON,Number,String,Boolean,Object,Array,Intl,URL,TextEncoder,AbortController,
  setTimeout(fn,delay){const id=++timerSequence;timers.set(id,{fn,delay});return id;},clearTimeout:id=>timers.delete(id)};
  vm.runInNewContext(compiler.transform(fs.readFileSync(path.join(content,file),'utf8'),{commonjs:true}),context);
  return exports;
 };
 const exports=load(name+'.jsx');
 const invoke=(fn,props,key,seen)=>{const frame=frames.get(key)||{states:[],effects:[]};frames.set(key,frame);seen.add(key);frame.cursor=0;const previous=current;current=frame;try{return fn(props);}finally{current=previous;}};
 const render=props=>{
  const nodes=[],seen=new Set();
  const collect=(node,nodePath)=>{if(Array.isArray(node)){node.forEach((child,index)=>collect(child,nodePath+'/'+(child?.key??index)));return;}if(node==null||typeof node!=='object')return;nodes.push(node);if(typeof node.type==='function'&&resolveChildren){collect(invoke(node.type,node.props,nodePath+':'+node.type.name,seen),nodePath+'/result');return;}collect(node.props.children,nodePath+'/children');};
  collect(invoke(exports[name],props,'root',seen),'root/result');
  for(const [key,frame] of frames){if(seen.has(key))continue;for(const effect of frame.effects)effect?.cleanup?.();frames.delete(key);}
  while(pending.length)pending.shift()();
  return nodes;
 };
 return {exports,requests,timers,render,
  async fire(delay){const item=[...timers].find(([,value])=>value.delay===delay);if(!item)throw new Error('Missing controlled timer '+delay);timers.delete(item[0]);await item[1].fn();await settle();},
  unmount(){for(const frame of frames.values())for(const effect of frame.effects)effect?.cleanup?.();frames.clear();}
 };
}
