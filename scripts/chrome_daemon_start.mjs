import fs from 'node:fs/promises';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {pathToFileURL} from 'node:url';

// Keep Google's pinned daemon and IPC protocol, with a project-owned preload.
// The official startDaemon drops Node exec arguments when it spawns the daemon.
export function compatibleDaemonStarter(project,client,utils,{spawnImpl=spawn,now=Date.now,sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))}={}){
 return async(args,sessionId)=>{
  if(!utils.isDaemonRunning(sessionId)){
   const pidFile=utils.getPidFilePath(sessionId);
   try{await fs.unlink(pidFile);}catch(error){if(error.code!=='ENOENT')throw error;}
   const child=spawnImpl(path.join(project,'runtime/node/bin/node.exe'),[
    '--import',pathToFileURL(path.join(project,'scripts/chrome_daemon_preload.mjs')).href,
    utils.DAEMON_SCRIPT_PATH,...args
   ],{detached:true,stdio:'ignore',windowsHide:true,cwd:project,
    env:{...process.env,CHROME_DEVTOOLS_MCP_SESSION_ID:sessionId}});
   await new Promise((resolve,reject)=>{child.once('spawn',resolve);child.once('error',reject);});
   child.unref();
  }
  const deadline=now()+10000;
  while(now()<deadline){
   try{const response=await client.sendCommand({method:'status'},sessionId,1000);if(response.success)return;}catch{}
   await sleep(100);
  }
  throw Object.assign(new Error('Chrome daemon startup timed out'),{code:'connection_timeout'});
 };
}
