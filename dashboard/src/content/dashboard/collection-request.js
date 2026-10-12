import {userMessage} from './business-presentation.js';
// A stalled local HTTP read must not leave a control busy indefinitely. Abort
// the transport and also settle the caller if the transport ignores abort.
export async function readCollectionJson(fetcher,url,options={},timeoutMs=20000){
 const controller=new AbortController(),parent=options.signal,isMutation=options.method==='POST';
 let timer,onAbort;
 const stopped=new Promise((_,reject)=>{
  onAbort=()=>{controller.abort();const error=new Error('采集请求已取消，当前任务状态尚未确认。');error.name='AbortError';reject(error);};
  if(parent?.aborted)onAbort();else parent?.addEventListener('abort',onAbort,{once:true});
  timer=setTimeout(()=>{controller.abort();const error=new Error(isMutation?'请求等待超时，提交结果尚未确认；请刷新进度，不要重复提交。':'读取采集状态超时，当前任务状态尚未确认；请刷新进度，不要重复启动。');error.name='TimeoutError';reject(error);},timeoutMs);
 });
 try{
  return await Promise.race([stopped,(async()=>{
   const response=await fetcher(url,{credentials:'same-origin',cache:'no-store',...options,signal:controller.signal,headers:{Accept:'application/json',...(options.body?{'Content-Type':'application/json'}:{}),...options.headers}});
   let data;try{data=await response.json();}catch{throw new Error('本机采集服务没有返回有效结果，请刷新核对采集状态。');}
   if(!data||typeof data!=='object'||Array.isArray(data))throw new Error('本机采集服务返回格式不完整，请刷新核对采集状态。');
   if(!response.ok)throw new Error(userMessage(data.message,'本机采集服务暂不可用，请刷新核对采集状态。'));
   return {data,httpStatus:response.status};
  })()]);
 }finally{clearTimeout(timer);parent?.removeEventListener('abort',onAbort);}
}
export function validateCollectionStatus(data,shopId){
 const jobs=[...(Array.isArray(data?.jobs)?data.jobs:[]),data?.latest_job,data?.latest_sku_batch_job].filter(Boolean);
 if(!data||!Array.isArray(data.jobs)||data.shop_id&&data.shop_id!==shopId||jobs.some(job=>job.shop_id!==shopId))throw new Error('采集状态与当前店铺不符，请刷新后核对。');
 return data;
}
