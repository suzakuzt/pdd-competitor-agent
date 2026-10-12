import test from 'node:test';
import assert from 'node:assert/strict';
import {diagnosticLocation,sanitizeStallNetworkRequests,collectStallDiagnostics} from '../scripts/collection_stall_diagnostics.mjs';

test('diagnostic URLs omit query, fragment, credentials and foreign paths',()=>{
 assert.deepEqual(diagnosticLocation('http://127.0.0.1:54345/js/vue.global.prod.js?token=secret#private'),{origin:'http://127.0.0.1:54345',pathname:'/js/vue.global.prod.js'});
 assert.deepEqual(diagnosticLocation('https://mobile.yangkeduo.com/proxy/api/list?mall_id=123&access_token=secret'),{origin:'https://mobile.yangkeduo.com',pathname:'/proxy/api/list'});
 assert.deepEqual(diagnosticLocation('https://external.invalid/private-secret?cookie=secret'),{origin:'https://external.invalid'});
 assert.equal(diagnosticLocation('https://user:password@mobile.yangkeduo.com/list'),null);
 assert.equal(diagnosticLocation('data:text/javascript,secret'),null);
});

test('network projection retains only bounded status and sanitized path',()=>{
 const raw={url:'https://mobile.yangkeduo.com/api/list?access_token=secret',method:'POST',status:200,requestHeaders:{Cookie:'secret'},requestBody:'secret',responseBody:'secret'};
 const value=sanitizeStallNetworkRequests([raw,{url:'http://localhost:54345/js/vue.global.prod.js',method:'GET',status:'net::ERR_CONNECTION_REFUSED'}]);
 assert.deepEqual(value,[{origin:'https://mobile.yangkeduo.com',pathname:'/api/list',method:'POST',status:200,pending:false,failed:false},{origin:'http://localhost:54345',pathname:'/js/vue.global.prod.js',method:'GET',status:null,pending:false,failed:true}]);
 assert(!JSON.stringify(value).includes('secret'));
 assert.equal(sanitizeStallNetworkRequests(Array(120).fill(raw)).length,100);
});

test('diagnostic errors are observations and do not attempt retry, requests or scrolling',async()=>{
 let calls=0;
 const value=await collectStallDiagnostics({evaluate:async()=>{calls++;throw Error('cookie secret');},stallNetworkDiagnostics:async()=>{calls++;throw Error('secret');}});
 assert.equal(calls,2);assert.equal(value.dom_unavailable,true);assert.equal(value.network_unavailable,true);
 assert(!JSON.stringify(value).includes('secret'));
});

test('DOM diagnosis records geometry and safe scripts without body text',async()=>{
 const value=await collectStallDiagnostics({evaluate:async(fn,arg,options)=>{
  assert.equal(options.timeoutMs,3000);
  return {viewport:{height:600,width:1200},scroll:{top:2000},lists:[{cards:2000}],loading:[{inViewport:true}],text:'private',scripts:['http://127.0.0.1:54345/js/vue.global.prod.js?secret=private'],resources:[{url:'https://mobile.yangkeduo.com/api/list?secret=private',initiatorType:'fetch',duration:123,responseStatus:500}]};
 }});
 assert.equal(value.dom.lists[0].cards,2000);assert.equal(value.dom.resources[0].responseStatus,500);
 assert(!JSON.stringify(value).includes('private'));
});
