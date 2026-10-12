import test from 'node:test';
import assert from 'node:assert/strict';
import {configureDaemonTimeout} from '../scripts/chrome_daemon_timeout.mjs';
import {Client} from '../runtime/chrome-devtools-mcp/node_modules/chrome-devtools-mcp/build/src/third_party/index.js';
import {compatibleDaemonStarter} from '../scripts/chrome_daemon_start.mjs';
import {EventEmitter} from 'node:events';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
test('first Chrome consent RPC waits as long as outer list_pages request',async()=>{
 class ScopedClient extends Client{}
 configureDaemonTimeout(ScopedClient);
 const client=new ScopedClient({name:'pdd-test',version:'1'}),requests=[];
 client.request=async(request,options)=>{requests.push({request,options});return {content:[]};};
 const signal=new AbortController().signal;
 await client.callTool({name:'list_pages'},{signal,timeout:60000,
  toolDefinition:{name:'list_pages',inputSchema:{type:'object'}}});
 const request=requests.find(r=>r.request.method==='tools/call');
 assert.equal(request.options.timeout,120000);assert.equal(request.options.signal,signal);
 await client.callTool({name:'navigate_page'},{toolDefinition:{name:'navigate_page',inputSchema:{type:'object'}}});
 assert.equal(requests.filter(r=>r.request.method==='tools/call').at(-1).options.timeout,45000);
});
test('official daemon receives project preload and unchanged MCP arguments, hidden and detached',async t=>{
 const project=await fs.mkdtemp(path.join(os.tmpdir(),'pdd-daemon-bootstrap-'));
 t.after(()=>fs.rm(project,{recursive:true,force:true}));
 let spawned,unref=false;
 const utils={isDaemonRunning:()=>false,getPidFilePath:()=>path.join(project,'stale.pid'),DAEMON_SCRIPT_PATH:'PINNED_OFFICIAL_DAEMON.js'};
 const client={sendCommand:async(command,session,timeout)=>{assert.deepEqual(command,{method:'status'});assert.equal(timeout,1000);return {success:true};}};
 const starter=compatibleDaemonStarter(project,client,utils,{spawnImpl:(...args)=>{
  spawned=args;const child=new EventEmitter();child.unref=()=>unref=true;queueMicrotask(()=>child.emit('spawn'));return child;
 }});
 await starter(['--autoConnect','--channel=stable'],'SYNTHETIC_SESSION');
 assert.equal(spawned[0],path.join(project,'runtime/node/bin/node.exe'));
 assert.equal(spawned[1][0],'--import');assert.match(spawned[1][1],/chrome_daemon_preload\.mjs$/);
 assert.deepEqual(spawned[1].slice(2),[utils.DAEMON_SCRIPT_PATH,'--autoConnect','--channel=stable']);
 assert.equal(spawned[2].env.CHROME_DEVTOOLS_MCP_SESSION_ID,'SYNTHETIC_SESSION');
 assert.equal(spawned[2].windowsHide,true);assert.equal(spawned[2].detached,true);assert.equal(unref,true);
});
test('a running official daemon is probed without spawn or PID replacement',async()=>{
 const utils={isDaemonRunning:()=>true,getPidFilePath:()=>assert.fail('must not touch PID')};
 const starter=compatibleDaemonStarter('SYNTHETIC_ROOT',{sendCommand:async()=>({success:true})},utils,{spawnImpl:()=>assert.fail('must reuse')});
 await starter(['--autoConnect'],'SYNTHETIC_SESSION');
});
