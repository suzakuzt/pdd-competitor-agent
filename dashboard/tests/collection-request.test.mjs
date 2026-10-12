import test from 'node:test';
import assert from 'node:assert/strict';
import {readCollectionJson,validateCollectionStatus} from '../src/content/dashboard/collection-request.js';

test('a hung GET settles even when the transport ignores abort',async()=>{
 let signal;await assert.rejects(readCollectionJson(async(_,options)=>{signal=options.signal;return new Promise(()=>{});},'/status',{},10),error=>error.name==='TimeoutError'&&/状态尚未确认/.test(error.message));
 assert.equal(signal.aborted,true);
});
test('a hung POST states uncertainty and never retries the mutation',async()=>{
 let calls=0;await assert.rejects(readCollectionJson(async()=>{calls++;return new Promise(()=>{});},'/start',{method:'POST',body:'{}'},10),error=>error.name==='TimeoutError'&&/提交结果尚未确认.*不要重复提交/.test(error.message));assert.equal(calls,1);
});
test('caller cancellation settles promptly and a subsequent read has its own fresh transport',async()=>{
 const controller=new AbortController(),waiting=readCollectionJson(async()=>new Promise(()=>{}),'/status',{signal:controller.signal});controller.abort();await assert.rejects(waiting,error=>error.name==='AbortError');
 const result=await readCollectionJson(async(_,options)=>{assert.equal(options.signal.aborted,false);return {ok:true,status:200,json:async()=>({jobs:[]})};},'/status');assert.deepEqual(result.data,{jobs:[]});
});
test('exact shop status includes historical and latest jobs and rejects foreign scope',()=>{
 assert.deepEqual(validateCollectionStatus({jobs:[],shop_id:'shop-a'},'shop-a'),{jobs:[],shop_id:'shop-a'});
 for(const value of [{jobs:[],shop_id:'shop-b'},{jobs:[{shop_id:'shop-b'}]},{jobs:[],latest_job:{shop_id:'shop-b'}},{jobs:[],latest_sku_batch_job:{shop_id:'shop-b'}},{latest_job:{shop_id:'shop-a'}}])assert.throws(()=>validateCollectionStatus(value,'shop-a'));
});
