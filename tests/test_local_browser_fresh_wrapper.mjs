import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
const encode=code=>'data:text/javascript,'+encodeURIComponent(code);
const transport=encode("export class ChromeMcpError extends Error{};export async function startChromeMcp(project){const f=globalThis.__freshOwnedWrapperFixture;f.connections.push(project);return f.client;}");
const normal=encode("export async function ensureNormalChrome(project,url){globalThis.__freshOwnedWrapperFixture.normal.push({project,url});}");
const browserSource=new URL('../scripts/local_browser.mjs',import.meta.url);
const source=(await fs.readFile(browserSource,'utf8')).replace(/from '(\.\/[^']+)'/g,(match,relative)=>"from '"+(relative==='./chrome_mcp_client.mjs'?transport:relative==='./normal_chrome.mjs'?normal:new URL(relative,browserSource).href)+"'");
const {openBrowser}=await import(encode(source));
const url='https://mobile.yangkeduo.com/mall_page.html?mall_id=123';
test('actual openBrowser forwards strict fresh ownership without changing ordinary Chrome entry or starting extra connections',async()=>{
 const temporary=await fs.mkdtemp(path.join(os.tmpdir(),'pdd_fresh_wrapper_'));
 try{
  for(const fresh of [true,false]){
   const fixture={connections:[],normal:[],calls:[],closed:0};fixture.client={persistent:true,close:async()=>{fixture.closed++;},callTool:async(name,args)=>{fixture.calls.push({name,args});return {structuredContent:{pages:[{id:1,url,selected:true}]}};}};
   globalThis.__freshOwnedWrapperFixture=fixture;
   const browser=await openBrowser(temporary,{entryUrl:url,verifiedStorefrontUrl:url,freshOwnedPage:fresh});
   assert.equal(browser.executionEvidence.pageSelection.freshOwnedPageRequested,fresh);assert.equal(browser.tab.id,fresh?null:1);
   assert.deepEqual(fixture.normal,[{project:temporary,url}]);assert.deepEqual(fixture.connections,[temporary]);
   assert.equal(fixture.calls.filter(c=>c.name==='select_page').length,fresh?0:1);await browser.close(false);assert.equal(fixture.closed,1);
  }
  const untouched={connections:[],normal:[],client:null};globalThis.__freshOwnedWrapperFixture=untouched;
  for(const options of [{freshOwnedPage:'true',verifiedStorefrontUrl:url},{freshOwnedPage:true},{freshOwnedPage:true,verifiedStorefrontUrl:url.replace('123','456')}])await assert.rejects(openBrowser(temporary,{entryUrl:url,...options}),error=>error.reason==='browser_operation_failed');
  assert.deepEqual(untouched.connections,[]);assert.deepEqual(untouched.normal,[]);
 }finally{
  delete globalThis.__freshOwnedWrapperFixture;
  assert.equal(path.dirname(path.resolve(temporary)),path.resolve(os.tmpdir()));assert(path.basename(temporary).startsWith('pdd_fresh_wrapper_'));await fs.rm(temporary,{recursive:true,force:true});
 }
});
