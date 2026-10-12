import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';

const project=path.resolve(import.meta.dirname,'../..');
const {loadPrebuiltCompiler}=await import(pathToFileURL(path.join(project,'runtime/data-analytics/1.0.11/scripts/data-app-runtime.mjs')));
const compiler=await loadPrebuiltCompiler();
const source=fs.readFileSync(path.join(project,'dashboard/src/content/dashboard/StudioNavigation.jsx'),'utf8');
const jsx=(type,props)=>({type,props});
const exports={};
vm.runInNewContext(compiler.transform(source,{commonjs:true}),{exports,module:{exports},require:id=>id==='react/jsx-runtime'?{jsx,jsxs:jsx,Fragment:'fragment'}:{__esModule:true,default:{Fragment:'fragment'}}});
const {StudioNavigation,StudioPageHeading}=exports;
function nodes(tree){if(!tree||typeof tree!=='object')return [];if(Array.isArray(tree))return tree.flatMap(nodes);return [tree,...nodes(tree.props?.children)];}
function rendered(view='warehouse'){
 const changes=[],actions=[];
 const tree=StudioNavigation({view,onChange:id=>changes.push(id),onManage:()=>actions.push('manage'),onAdd:()=>actions.push('add')});
 const all=nodes(tree),tabs=all.filter(node=>node.props?.role==='tab');
 return {changes,actions,all,tabs,nav:all.find(node=>node.props?.role==='tablist')};
}

test('sidebar exposes six distinct responsibilities with active state and existing panel associations',()=>{
 const screen=rendered('history');
 assert.equal(screen.tabs.length,6);
 assert.deepEqual(screen.tabs.map(tab=>tab.props['data-agent-mode']),['warehouse','portfolio','products','history','profit','research']);
 assert.deepEqual(screen.tabs.map(tab=>tab.props['aria-label']),['Agent 工作台','店铺采集','商品库','趋势追踪','试品测算','情报日历']);
 assert.equal(screen.tabs.filter(tab=>tab.props['aria-selected']).length,1);
 const active=screen.tabs.find(tab=>tab.props['aria-selected']);
 assert.equal(active.props['aria-label'],'趋势追踪');
 assert.equal(active.props.tabIndex,0);
 assert.equal(active.props['aria-controls'],'pdd-workspace-views-panel-history');
 for(const tab of screen.tabs){assert.ok(tab.props['aria-label']);assert.equal(tab.props.id.replace('-tab-','-panel-'),tab.props['aria-controls']);}
 screen.tabs.find(tab=>tab.props['aria-label']==='情报日历').props.onClick();
 assert.deepEqual(screen.changes,['research']);
});

test('vertical keyboard navigation wraps, focuses its destination, and supports Home and End',()=>{
 const screen=rendered(),focus=[];
 const buttons=screen.tabs.map((tab,index)=>({focus:()=>focus.push(index)}));
 let prevented=0;
 const press=(key,index)=>screen.nav.props.onKeyDown({key,target:buttons[index],currentTarget:{querySelectorAll:()=>buttons},preventDefault:()=>prevented++});
 press('ArrowUp',0);press('ArrowDown',5);press('End',0);press('Home',5);
 assert.deepEqual(screen.changes,['research','warehouse','research','warehouse']);
 assert.deepEqual(focus,[5,0,5,0]);assert.equal(prevented,4);
 press('Tab',0);assert.equal(prevented,4);
});

test('adding and managing a shop invoke only their explicit user actions',()=>{
 const screen=rendered();
 screen.all.find(node=>node.props?.['aria-label']==='添加竞品店铺').props.onClick();
 screen.all.find(node=>node.props?.['aria-label']==='店铺与分类').props.onClick();
 assert.deepEqual(screen.actions,['add','manage']);
 assert.deepEqual(screen.changes,[]);
});

test('view headings keep existing controls as children and identify research correctly',()=>{
 const control={type:'button',props:{children:'当前分析店铺'}};
 const heading=StudioPageHeading({view:'research',children:control});
 const all=nodes(heading);
 assert.equal(all.find(node=>node.type==='h1').props.children,'情报日历');
 assert.match(all.find(node=>node.type==='p').props.children,/活动与生日.*人物.*作品/);
 assert.ok(all.includes(control));
});

test('group labels follow responsibility boundaries instead of a fixed item index',()=>{
 const all=rendered().all;
 const labels=all.filter(node=>node.props?.className==='studio-nav-label');
 assert.deepEqual(labels.map(node=>node.props.children),['和 Agent 协作','数据与采集','判断与筹备']);
 for(const [label,firstView] of [['和 Agent 协作','warehouse'],['数据与采集','portfolio'],['判断与筹备','profit']]){
  const index=all.indexOf(labels.find(node=>node.props.children===label));
  const nextTab=all.slice(index+1).find(node=>node.props?.role==='tab');
  assert.equal(nextTab.props['data-agent-mode'],firstView);
 }
});

test('horizontal arrows traverse the six-item keyboard sequence',()=>{
 const screen=rendered(),focus=[];
 const buttons=screen.tabs.map((tab,index)=>({focus:()=>focus.push(index)}));
 const press=(key,index)=>screen.nav.props.onKeyDown({key,target:buttons[index],currentTarget:{querySelectorAll:()=>buttons},preventDefault:()=>{}});
 press('ArrowRight',0);press('ArrowRight',2);press('ArrowLeft',0);
 assert.deepEqual(screen.changes,['portfolio','history','research']);
 assert.deepEqual(focus,[1,3,5]);
});
