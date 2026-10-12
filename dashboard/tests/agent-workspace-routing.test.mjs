import test from 'node:test';
import assert from 'node:assert/strict';
import {AGENT_MODES,WORKSPACE_TOOLS,resolveWorkspaceView,workspaceCommand} from '../src/content/dashboard/agent-workspace-model.js';

test('legacy view links open the corresponding canonical tool',()=>{
 assert.deepEqual(resolveWorkspaceView('pool'),{view:'products',tool:'filter'});
 assert.deepEqual(resolveWorkspaceView('artists'),{view:'research',tool:'artists'});
 assert.deepEqual(resolveWorkspaceView('heat'),{view:'research',tool:'heat'});
 // A mismatching tool parameter cannot change the destination of a legacy link.
 assert.deepEqual(resolveWorkspaceView('pool','archive'),{view:'products',tool:'filter'});
 assert.deepEqual(resolveWorkspaceView('artists','calendar'),{view:'research',tool:'artists'});
});

test('canonical routes validate each tool within its responsibility',()=>{
 for(const [view,tools] of Object.entries(WORKSPACE_TOOLS)){
  assert.deepEqual(resolveWorkspaceView(view),{view,tool:tools[0].id});
  for(const tool of tools)assert.deepEqual(resolveWorkspaceView(view,tool.id),{view,tool:tool.id});
  for(const value of ['unknown','__proto__','../../state',null,{},3])assert.deepEqual(resolveWorkspaceView(view,value),{view,tool:tools[0].id});
 }
 assert.deepEqual(resolveWorkspaceView('products','artists'),{view:'products',tool:'filter'});
 assert.deepEqual(resolveWorkspaceView('research','archive'),{view:'research',tool:'calendar'});
 assert.deepEqual(resolveWorkspaceView('history','compare'),{view:'history',tool:'tracking'});
 assert.deepEqual(resolveWorkspaceView('portfolio','tracking'),{view:'portfolio',tool:'collection'});
});

test('unknown views fall back to the central workspace and cannot carry a tool',()=>{
 for(const value of ['',null,undefined,'constructor','__proto__','other',{},3]){
  assert.deepEqual(resolveWorkspaceView(value,'calendar'),{view:'warehouse',tool:''});
 }
 for(const view of ['warehouse','profit'])assert.deepEqual(resolveWorkspaceView(view,'archive'),{view,tool:''});
});

test('old shortcut text is retained while directing users to the consolidated tools',()=>{
 const expected=[
  ['打开商品档案','products','archive'],['打开商品筛选','products','filter'],
  ['查看新星观察','research','heat'],['查看明星与活动','research','artists'],['查看热点日历','research','calendar'],
  ['打开变化图表','history','changes'],['打开竞品总览','portfolio','compare'],['打开试品测算','profit',''],
 ];
 for(const [text,view,tool] of expected){
  const command=workspaceCommand(`帮我${text}！`);
  assert.equal(command.action,'tools');
  assert.equal(command.view,view);assert.equal(command.tool,tool);
  assert.deepEqual(resolveWorkspaceView(command.view,command.tool),{view,tool});
 }
 assert.deepEqual(workspaceCommand('返回工作台'),{action:'mode',view:'warehouse',tool:'',label:'Agent 工作台'});
});

test('navigation and explicit control-opening commands do not turn arbitrary text into a collection request',()=>{
 assert.equal(workspaceCommand('更新店铺数据').action,'collection');
 assert.equal(workspaceCommand('打开采集控制').action,'collection');
 assert.equal(workspaceCommand('管理店铺'),null);
 assert.equal(workspaceCommand('打开店铺管理'),null);
 assert.equal(workspaceCommand('添加店铺').action,'add');
 for(const text of ['采集当前店铺','采集另一家店','采集二次元店铺','删除全部店铺','热销前5','constructor','__proto__']){
  assert.equal(workspaceCommand(text),null);
 }
 assert.equal(workspaceCommand(null),null);
});

test('responsibility prompts have no repeated generic ranking shortcuts',()=>{
 assert.deepEqual(Object.keys(AGENT_MODES).sort(),['warehouse','portfolio','products','history','profit','research'].sort());
 const prompts=Object.values(AGENT_MODES).flatMap(mode=>mode.prompts);
 assert.equal(new Set(prompts).size,prompts.length);
 assert.equal(prompts.includes('热销前5'),false);
 assert.match(AGENT_MODES.portfolio.hint,/身份.*进度/);
 assert.match(AGENT_MODES.products.hint,/筛选.*原卡/);
 assert.match(AGENT_MODES.history.hint,/跨日.*验证/);
 assert.match(AGENT_MODES.profit.hint,/成本.*利润/);
 assert.match(AGENT_MODES.research.hint,/生日.*筹备/);
});

test('a caller cannot mutate subsequent shortcut destinations',()=>{
 const command=workspaceCommand('打开商品档案');command.view='warehouse';command.tool='';
 assert.deepEqual(workspaceCommand('打开商品档案'),{action:'tools',view:'products',tool:'archive',label:'商品档案'});
});
