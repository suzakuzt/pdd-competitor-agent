import test from 'node:test';
import assert from 'node:assert/strict';
import {duplicateModel as model,duplicateNotice,collectNodes,nodesText,newDuplicateResponse} from './shop-duplicate-test-loader.mjs';

const shopId='shop_'+'a'.repeat(24),otherShop='shop_'+'b'.repeat(24);
const targetId='target_'+'1'.repeat(24),otherTarget='target_'+'2'.repeat(24),readyId='onboard_'+'6'.repeat(32);
const observedTarget='observed_shop_'+'3'.repeat(24),jobId='collect_'+'4'.repeat(32);
const sourceUrl='https://mobile.yangkeduo.com/mall_page.html?mall_id=123456';
const row=(patch={})=>({target_id:targetId,shop_id:shopId,shop_name:'SYNTHETIC 核验店',category:'二次元',deleted:false,identity_verified:true,registration_pending:false,latest_complete_at:'2026-10-10T20:00:00+08:00',latest_complete_cards:150,history_count:3,active_job:null,...patch});
const envelope=(patch={})=>({...newDuplicateResponse(),result:'existing',duplicate:true,matches:[row()],match_basis:'typed_identity',...patch});
const match=(patch={})=>model.validateShopDuplicate(envelope({matches:[row(patch)]})).matches[0];
const response=(data,status=200)=>({ok:status>=200&&status<300,status,json:async()=>data});
const acknowledgment=(patch={})=>({job:{id:jobId,shop_id:shopId,kind:'shop',status:'queued',...patch}});
const readyConsent=(patch={})=>({id:readyId,target_id:targetId,shop_id:shopId,status:'queued',stage:'collect_shop',collection_requested_at:'2026-10-11T01:00:00Z',collection_job_id:null,job:null,...patch});
const currentHref=`http://localhost:8878/?pdd_view=settings&pdd_shop=${otherShop}&pdd_target=${otherTarget}&pdd_tool=old&f.run_id=old-run&view=1#catalogue`;
const spy=(data=envelope(),status=200)=>{
 const requests=[];
 return {requests,fetch:async(url,options)=>{requests.push({url,options});assert.ok(['/__pdd_shop_duplicate_check','/__pdd_collection_start','/__pdd_collection_onboard_collect'].includes(url),'only the fixed local routes may be called');return response(data,status);}};
};
const notice=(check,callbacks={})=>collectNodes(duplicateNotice.ShopDuplicateNotice({check,...callbacks}));
const buttons=nodes=>nodes.filter(node=>node.type==='button');

test('validated duplicate information is a read-only projection of the exact response',()=>{
 const input=envelope(),before=JSON.stringify(input),check=model.validateShopDuplicate(input,{shop_id:shopId});
 assert.deepEqual(check,{result:'existing',duplicate:true,matches:[{shopId,targetId,name:'SYNTHETIC 核验店',category:'二次元',deleted:false,verified:true,registrationPending:false,latestAt:'2026-10-10T20:00:00+08:00',cards:150,historyCount:3,readyOnboardingId:null,active:null}],matchBasis:'typed_identity',checkedAt:'2026-10-11T00:00:00Z'});
 assert.equal(JSON.stringify(input),before);
});

test('new and needs-identity results carry no implicit action or duplicate choice',()=>{
 for(const result of ['new','needs_identity']){
  const check=model.validateShopDuplicate({...newDuplicateResponse(),result});
  assert.equal(model.duplicateNeedsChoice(check),false);assert.deepEqual(check.matches,[]);
  assert.equal(duplicateNotice.ShopDuplicateNotice({check,onContinue:()=>assert.fail('render must not start an action')}),null);
 }
 assert.equal(model.duplicateNeedsChoice(null),false);
});

test('named and identity conflicts remain explicit choices and never become same-shop updates',()=>{
 for(const result of ['name_conflict','identity_conflict']){
  const check=model.validateShopDuplicate(envelope({result,duplicate:false,matches:[row(),row({target_id:otherTarget,shop_id:otherShop,shop_name:'SYNTHETIC 同名店'})]}));
  assert.equal(model.duplicateNeedsChoice(check),true);
  let viewed,continued=0;const nodes=notice(check,{onView:(...args)=>viewed=args,onContinue:()=>continued++});
  assert.equal(buttons(nodes).length,2);assert.match(nodesText(nodes),/不代表同一家/);
  assert.equal(continued,0);buttons(nodes)[1].props.onClick();assert.equal(viewed[0].targetId,otherTarget);
  assert.deepEqual({...viewed[1]},{task:false});assert.equal(continued,0);
 }
});

test('multiple unverified registrations stay separate with explicit per-row verification choices',()=>{
 const check=model.validateShopDuplicate(envelope({match_basis:'exact_source',matches:[row({shop_id:null,identity_verified:false,shop_name:'SYNTHETIC 登记一',latest_complete_at:null,latest_complete_cards:null,history_count:0}),row({target_id:otherTarget,shop_id:null,identity_verified:false,shop_name:'SYNTHETIC 登记二',latest_complete_at:null,latest_complete_cards:null,history_count:0})]}));
 let selected,viewed;const nodes=notice(check,{onView:value=>viewed=value,onContinue:value=>selected=value});
 assert.equal(check.matches.length,2);assert.match(nodesText(nodes),/多条登记/);assert.equal(buttons(nodes).length,4);
 assert.equal(selected,undefined);assert.equal(viewed,undefined);
 buttons(nodes).find(node=>nodesText(node)==='继续核验 SYNTHETIC 登记二').props.onClick();assert.equal(selected.targetId,otherTarget);
 assert.equal(selected.verified,false);buttons(nodes)[0].props.onClick();assert.equal(viewed.targetId,targetId);
});

test('existing matches support observed-only targets and bounded independent registrations',()=>{
 assert.equal(model.validateShopDuplicate(envelope({matches:[row({target_id:observedTarget})]}),{target_id:observedTarget}).matches[0].targetId,observedTarget);
 const rows=Array.from({length:20},(_,i)=>row({target_id:'target_'+i.toString(16).padStart(24,'0'),shop_id:null,identity_verified:false}));
 assert.equal(model.validateShopDuplicate(envelope({matches:rows})).matches.length,20);
 assert.throws(()=>model.validateShopDuplicate(envelope({matches:[...rows,row()]})));
});

test('envelope shape, Boolean flags, counts, dates and identity invariants are mandatory',()=>{
 for(const patch of [{status:'failed'},{kind:'collection'},{result:'unknown'},{duplicate:'true'},{matches:{}},{checked_at:null},{checked_at:'not-a-date'},{result:'existing',duplicate:false},{matches:[]},{result:'new',duplicate:false},{result:'needs_identity',duplicate:false},{result:'name_conflict',duplicate:true}]){
  assert.throws(()=>model.validateShopDuplicate(envelope(patch)),JSON.stringify(patch));
 }
 for(const patch of [{target_id:otherShop},{target_id:'target_bad'},{shop_id:'shop_bad'},{identity_verified:'true'},{deleted:0},{history_count:-1},{history_count:1.5},{history_count:Number.MAX_SAFE_INTEGER+1},{latest_complete_cards:-1},{latest_complete_cards:1.2},{latest_complete_at:'not-a-date'},{shop_id:null,identity_verified:true},{registration_pending:'true'},{active_job:{id:'collect_invalid',status:'queued',kind:'shop'}}]){
  assert.throws(()=>model.validateShopDuplicate(envelope({matches:[row(patch)]})),JSON.stringify(patch));
 }
});

test('existing response must belong to the specified shop or include the exact specified target',()=>{
 assert.throws(()=>model.validateShopDuplicate(envelope(),{shop_id:otherShop}),/指定店铺/);
 assert.throws(()=>model.validateShopDuplicate(envelope(),{target_id:otherTarget}),/指定店铺/);
 assert.throws(()=>model.validateShopDuplicate(envelope({matches:[row(),row({target_id:otherTarget,shop_id:otherShop})]}),{shop_id:shopId}),/指定店铺/);
 assert.equal(model.validateShopDuplicate(envelope(),{target_id:targetId}).matches[0].targetId,targetId);
});

test('ready onboarding identity is an optional bounded ID reserved for a verified empty-history inactive shop',()=>{
 const ready=match({history_count:0,ready_onboarding_id:readyId,latest_complete_at:null,latest_complete_cards:null});
 assert.equal(ready.readyOnboardingId,readyId);assert.equal(ready.historyCount,0);assert.equal(ready.verified,true);assert.equal(ready.active,null);
 for(const patch of [{ready_onboarding_id:'onboard_bad'},{ready_onboarding_id:jobId},{ready_onboarding_id:42},{identity_verified:false},{deleted:true},{history_count:1},{active_job:{id:jobId,status:'queued',kind:'shop'}}]){
  assert.throws(()=>model.validateShopDuplicate(envelope({matches:[row({history_count:0,ready_onboarding_id:readyId,...patch})]})));
 }
});

test('unsafe display text is replaced and raw HTML remains plain text in the notice',()=>{
 const check=model.validateShopDuplicate(envelope({matches:[row({shop_name:'unsafe\nname',category:'unsafe\u0000category'})]}));
 assert.equal(check.matches[0].name,'店铺名称待核对');assert.equal(check.matches[0].category,'未分类');
 const literal='<script>SYNTHETIC</script>',nodes=notice(model.validateShopDuplicate(envelope({matches:[row({shop_name:literal})]})));
 assert.ok(nodesText(nodes).includes(literal));assert.equal(nodes.some(node=>node.props?.dangerouslySetInnerHTML),false);
});

test('check POST uses only the duplicate endpoint, preserves explicit scope and never creates a task',async()=>{
 for(const scope of [{shop_id:shopId},{target_id:targetId},{target_id:observedTarget},{name:'SYNTHETIC 店铺',url:sourceUrl},{name:null,url:sourceUrl},{name:'SYNTHETIC 店铺'},{url:sourceUrl}]){
  const h=spy(newDuplicateResponse());await model.readShopDuplicate(h.fetch,scope);
  assert.equal(h.requests.length,1);assert.equal(h.requests[0].url,'/__pdd_shop_duplicate_check');
  assert.equal(h.requests[0].options.method,'POST');assert.deepEqual(JSON.parse(h.requests[0].options.body),scope);
  assert.equal(h.requests[0].options.credentials,'same-origin');assert.equal(h.requests[0].options.cache,'no-store');
  assert.equal(h.requests[0].options.headers['Content-Type'],'application/json');
 }
});

test('empty, mixed, foreign and malformed scopes are rejected before any request',async()=>{
 for(const scope of [null,undefined,[],{},'shop',42,{shop_id:'shop-a'},{target_id:'target-a'},{shop_id:shopId,target_id:targetId},{shop_id:shopId,name:'SYNTHETIC'},{name:'SYNTHETIC',shop:'other'},{url:sourceUrl,kind:'shop'},{name:' '},{url:' '},{name:42},{url:{}},{name:'x'.repeat(201)},{url:'x'.repeat(4097)}]){
  const h=spy();await assert.rejects(model.readShopDuplicate(h.fetch,scope));assert.equal(h.requests.length,0,JSON.stringify(scope));
 }
});

test('object-coerced typed IDs are rejected before the duplicate-check transport',async()=>{
 for(const scope of [{shop_id:{toString:()=>shopId}},{target_id:{toString:()=>targetId}},{shop_id:new String(shopId)},{target_id:new String(observedTarget)}]){
  const h=spy();await assert.rejects(model.readShopDuplicate(h.fetch,scope));assert.equal(h.requests.length,0);
 }
});

test('check errors and foreign responses do not retry or start registration or collection',async()=>{
 for(const [data,status] of [[{message:'SYNTHETIC 不可用'},503],[envelope({matches:[row({shop_id:otherShop})]}),200],[{status:'ok',kind:'other'},200],[[],200]]){
  const h=spy(data,status);await assert.rejects(model.readShopDuplicate(h.fetch,{shop_id:shopId}));
  assert.equal(h.requests.length,1);assert.equal(h.requests[0].url,'/__pdd_shop_duplicate_check');
 }
 let calls=0;await assert.rejects(model.readShopDuplicate(async()=>{calls++;throw new Error('SYNTHETIC transport');},{shop_id:shopId}),/SYNTHETIC/);assert.equal(calls,1);
 await assert.rejects(model.readShopDuplicate(async()=>({ok:true,status:200,json:async()=>{throw new Error('bad JSON');}}),{shop_id:shopId}),/有效结果/);
});

test('pre-aborted duplicate check and update perform zero fetch calls',async()=>{
 const controller=new AbortController();controller.abort();
 const h=spy();await assert.rejects(model.readShopDuplicate(h.fetch,{shop_id:shopId},{signal:controller.signal}),error=>error.name==='AbortError');
 assert.equal(h.requests.length,0);
 await assert.rejects(model.startDuplicateUpdate(h.fetch,match(),{signal:controller.signal}),error=>error.name==='AbortError');assert.equal(h.requests.length,0);
});

test('abort settles a pending check even when mocked transport ignores it, with no follow-up request',async()=>{
 const controller=new AbortController(),requests=[];
 const pending=model.readShopDuplicate((url,options)=>{requests.push({url,options});return new Promise(()=>{});},{shop_id:shopId},{signal:controller.signal});
 const rejected=assert.rejects(pending,error=>error.name==='AbortError');controller.abort();await rejected;
 assert.equal(requests.length,1);assert.equal(requests[0].options.signal.aborted,true);
 assert.equal(requests[0].url,'/__pdd_shop_duplicate_check');
});

test('verified data navigation removes stale shop, target, run and tool scope but preserves other page state',()=>{
 const href=model.duplicateShopHref(match(),currentHref),url=new URL(href,currentHref);
 assert.equal(url.origin,'http://localhost:8878');assert.equal(url.searchParams.get('pdd_shop'),shopId);assert.equal(url.searchParams.get('pdd_view'),'warehouse');
 for(const key of ['pdd_target','f.run_id','pdd_tool'])assert.equal(url.searchParams.has(key),false);
 assert.equal(url.searchParams.get('view'),'1');assert.equal(url.hash,'#catalogue');assert.doesNotMatch(href,/old-run|settings|old/);
});

test('unverified, deleted, no-history and explicit task navigation remain pinned to the original target',()=>{
 for(const [value,options] of [[match({shop_id:null,identity_verified:false}),{}],[match({deleted:true}),{}],[match({history_count:0}),{}],[match(),{task:true}],[match({target_id:observedTarget}),{task:true}]]){
  const url=new URL(model.duplicateShopHref(value,currentHref,options),currentHref);
  assert.equal(url.searchParams.get('pdd_target'),value.targetId);assert.equal(url.searchParams.get('pdd_view'),'portfolio');assert.equal(url.searchParams.get('pdd_tool'),'collection');
  assert.equal(url.searchParams.has('pdd_shop'),false);assert.equal(url.searchParams.has('f.run_id'),false);assert.equal(url.hash,'#catalogue');
 }
 assert.equal(model.duplicateShopHref(null,currentHref),null);assert.equal(model.duplicateShopHref({targetId:'bad'},currentHref),null);
});

test('a verified existing notice only invokes update after the explicit continue button is clicked',()=>{
 const check=model.validateShopDuplicate(envelope());let viewed,continued;
 const nodes=notice(check,{onView:value=>viewed=value,onContinue:value=>continued=value});
 assert.equal(continued,undefined);assert.equal(viewed,undefined);assert.match(nodesText(nodes),/150 件商品/);
 buttons(nodes).find(node=>nodesText(node)==='查看已有数据').props.onClick();assert.equal(viewed.shopId,shopId);assert.equal(continued,undefined);
 buttons(nodes).find(node=>nodesText(node)==='继续更新这家店').props.onClick();assert.equal(continued.shopId,shopId);assert.equal(continued.targetId,targetId);
});

test('all three active job families show the existing task and omit the update action',()=>{
 for(const prefix of ['collect','onboard','intake']){
  const check=model.validateShopDuplicate(envelope({matches:[row({active_job:{id:prefix+'_'+'5'.repeat(32),status:'queued',kind:prefix==='collect'?'shop':prefix==='onboard'?'onboarding':'registration'},registration_pending:prefix==='intake'})]}));
  let viewed,continued=0;const nodes=notice(check,{onView:(...args)=>viewed=args,onContinue:()=>continued++});
  assert.equal(check.matches[0].active.id,prefix+'_'+'5'.repeat(32));assert.equal(check.matches[0].registrationPending,prefix==='intake');
  assert.equal(buttons(nodes).length,1);assert.equal(nodesText(buttons(nodes)[0]),'查看当前任务');
  buttons(nodes)[0].props.onClick();assert.deepEqual({...viewed[1]},{task:true});assert.equal(continued,0);
 }
});

test('deleted notice preserves the old target and offers viewing rather than re-adding or updating',()=>{
 const check=model.validateShopDuplicate(envelope({matches:[row({deleted:true})]}));let continued=0;
 const nodes=notice(check,{onContinue:()=>continued++});assert.match(nodesText(nodes),/恢复原店铺/);assert.equal(buttons(nodes).length,1);
 assert.equal(nodesText(buttons(nodes)[0]),'查看已有店铺');assert.equal(continued,0);
});

test('unverified notice offers only explicit continuation and never claims confirmed same-shop identity',()=>{
 const check=model.validateShopDuplicate(envelope({matches:[row({shop_id:null,identity_verified:false,registration_pending:true,latest_complete_at:null,latest_complete_cards:null,history_count:0})]}));
 let selected;const nodes=notice(check,{onContinue:value=>selected=value});assert.match(nodesText(nodes),/身份待核验/);assert.match(nodesText(nodes),/尚未确认店铺身份/);
 assert.equal(selected,undefined);assert.equal(buttons(nodes).some(node=>nodesText(node)==='继续更新这家店'),false);
 buttons(nodes).find(node=>nodesText(node)==='继续核验此链接').props.onClick();assert.equal(selected.targetId,targetId);assert.equal(selected.registrationPending,true);
});

test('busy duplicate notice disables every action without invoking callbacks at render time',()=>{
 let called=0;const nodes=notice(model.validateShopDuplicate(envelope()),{busy:true,onView:()=>called++,onContinue:()=>called++});
 assert.equal(called,0);assert.equal(buttons(nodes).length,2);assert.equal(buttons(nodes).every(node=>node.props.disabled===true),true);
 assert.match(nodesText(nodes),/正在处理/);
});

test('update is exactly one explicit fixed-route POST and accepts only its own live collection receipt',async()=>{
 for(const status of ['queued','waiting_maintenance','running','awaiting_host','validating']){
  const h=spy(acknowledgment({status}),202);assert.equal(h.requests.length,0);
  const result=await model.startDuplicateUpdate(h.fetch,match());assert.equal(result.job.status,status);assert.equal(h.requests.length,1);
  assert.equal(h.requests[0].url,'/__pdd_collection_start');assert.equal(h.requests[0].options.method,'POST');assert.deepEqual(JSON.parse(h.requests[0].options.body),{shop_id:shopId,kind:'shop'});
 }
});

test('unverified, deleted, active or malformed selections cannot send an update request',async()=>{
 for(const value of [null,{},match({identity_verified:false}),match({deleted:true}),match({active_job:{id:jobId,status:'running',kind:'shop'}}),{...match(),shopId:otherTarget}]){
  const h=spy(acknowledgment(),202);await assert.rejects(model.startDuplicateUpdate(h.fetch,value));assert.equal(h.requests.length,0);
 }
});

test('update requires literal verified and deleted flags plus a typed original target',async()=>{
 const own=match();
 for(const patch of [{verified:'true'},{verified:1},{verified:undefined},{deleted:undefined},{deleted:null},{deleted:0},{deleted:'false'},{targetId:undefined},{targetId:otherShop},{targetId:{toString:()=>targetId}},{shopId:{toString:()=>shopId}}]){
  const h=spy(acknowledgment(),202);await assert.rejects(model.startDuplicateUpdate(h.fetch,{...own,...patch}));assert.equal(h.requests.length,0);
 }
});

test('zero history without an authoritative ready onboarding ID never falls back to ordinary collection',async()=>{
 const own=match({history_count:0,latest_complete_at:null,latest_complete_cards:null});
 for(const readyOnboardingId of [null,undefined,'','onboard_bad',jobId,{toString:()=>readyId}]){
  const h=spy(acknowledgment(),202);await assert.rejects(model.startDuplicateUpdate(h.fetch,{...own,readyOnboardingId}));assert.equal(h.requests.length,0);
 }
});

test('foreign or malformed ready onboarding receipts do not retry or fall back to a shop start',async()=>{
 const own=match({history_count:0,ready_onboarding_id:readyId,latest_complete_at:null,latest_complete_cards:null});
 for(const data of [{id:'onboard_'+'7'.repeat(32),shop_id:shopId,job:acknowledgment().job},{id:readyId,shop_id:otherShop,job:acknowledgment().job},{id:readyId,shop_id:shopId,job:acknowledgment({shop_id:otherShop}).job},{id:readyId,shop_id:shopId,job:acknowledgment({kind:'sku'}).job}]){
  const h=spy(data,202);await assert.rejects(model.startDuplicateUpdate(h.fetch,own));assert.equal(h.requests.length,1);assert.equal(h.requests[0].url,'/__pdd_collection_onboard_collect');assert.deepEqual(JSON.parse(h.requests[0].options.body),{id:readyId});
 }
});

test('explicit first collection accepts exact queued consent while retaining a null or old probe child',async()=>{
 const own=match({history_count:0,ready_onboarding_id:readyId,latest_complete_at:null,latest_complete_cards:null});
 for(const patch of [{},{stage:'waiting_maintenance',status:'waiting_maintenance'},{status:'running'},{job:{kind:'probe',id:'probe_synthetic',shop_id:shopId,status:'complete'}}]){
  const data=readyConsent(patch),h=spy(data,202),result=await model.startDuplicateUpdate(h.fetch,own);
  assert.equal(result,data);assert.equal(h.requests.length,1);assert.equal(h.requests[0].url,'/__pdd_collection_onboard_collect');assert.deepEqual(JSON.parse(h.requests[0].options.body),{id:readyId});
  assert.notEqual(result.status,'complete');assert.equal(result.collection_job_id,null);
 }
});

test('first collection validates the exact created shop child and its collection-job binding',async()=>{
 const own=match({history_count:0,ready_onboarding_id:readyId,latest_complete_at:null,latest_complete_cards:null});
 const data=readyConsent({collection_job_id:jobId,job:acknowledgment().job}),success=spy(data,202);
 assert.equal(await model.startDuplicateUpdate(success.fetch,own),data);assert.equal(success.requests.length,1);
 for(const patch of [{shop_id:otherShop},{id:'onboard_'+'7'.repeat(32)},{id:'collect_bad'},{status:'complete'}]){
  const h=spy(readyConsent({collection_job_id:jobId,job:acknowledgment(patch).job}),202);await assert.rejects(model.startDuplicateUpdate(h.fetch,own));assert.equal(h.requests.length,1);
 }
 for(const patch of [{collection_job_id:'collect_'+'7'.repeat(32),job:acknowledgment().job},{collection_job_id:jobId,job:null},{status:'ready'},{stage:'verify_storefront'},{collection_requested_at:null},{collection_requested_at:'invalid-date'},{collection_requested_at:undefined}]){
  const h=spy(readyConsent(patch),202);await assert.rejects(model.startDuplicateUpdate(h.fetch,own));assert.equal(h.requests.length,1);assert.equal(h.requests[0].url,'/__pdd_collection_onboard_collect');
 }
});

test('foreign, wrong-kind, invalid-ID, final or unknown update receipts stop without automatic retry',async()=>{
 for(const patch of [{shop_id:otherShop},{kind:'sku'},{id:'onboard_'+'4'.repeat(32)},{id:'collect_invalid'},{status:'complete'},{status:'failed'},{status:'unknown'}]){
  const h=spy(acknowledgment(patch),202);await assert.rejects(model.startDuplicateUpdate(h.fetch,match()),/尚未确认/);assert.equal(h.requests.length,1);
 }
 for(const [data,status] of [[{},202],[{message:'SYNTHETIC 原任务需处理'},409],[[],200]]){
  const h=spy(data,status);await assert.rejects(model.startDuplicateUpdate(h.fetch,match()));assert.equal(h.requests.length,1);
 }
});

test('aborting an explicit update retains uncertainty and never repeats the POST',async()=>{
 const controller=new AbortController(),requests=[];
 const pending=model.startDuplicateUpdate((url,options)=>{requests.push({url,options});return new Promise(()=>{});},match(),{signal:controller.signal});
 const rejected=assert.rejects(pending,error=>error.name==='AbortError');controller.abort();await rejected;
 assert.equal(requests.length,1);assert.equal(requests[0].url,'/__pdd_collection_start');assert.equal(requests[0].options.signal.aborted,true);
});
