import test from 'node:test';
import assert from 'node:assert/strict';
import {SHOP_CATEGORIES,normalizeCategoryName,shopCategoryLabels,categoryCreatePayload,categoryCreateCompletion} from '../src/content/dashboard/shop-category-model.js';
import {validateManagementDirectory,managementRows,managementPayload} from '../src/content/dashboard/shop-management-model.js';
import {mergeShopDirectory,shopSelectionOptions} from '../src/content/dashboard/shop-intake-model.js';

const custom='category_'+'a'.repeat(24),shop='shop_'+'b'.repeat(24),target='target_'+'c'.repeat(24);
const builtins=Object.entries(SHOP_CATEGORIES).map(([id,label])=>({id,label}));
const before=()=>({status:'ok',management_revision:2,shop_categories:builtins,targets:[{target_id:target,shop_id:shop,management_key:shop,management_revision:2,shop_category:'old',is_deleted:false,can_manage:true,can_delete:true,status:'observed',run_count:1}],onboardings:[]});
const result=()=>({status:'ok',receipt:{status:'saved',operation:'category_create',category_id:custom,category_name:'二次元',management_revision:3,history_deleted:false,website_collection_performed:false,baseline_changed:false,prediction_ledger_changed:false},directory:{...before(),management_revision:3,targets:before().targets.map(row=>({...row,management_revision:3})),shop_categories:[...builtins,{id:custom,label:'二次元'}]}});

test('category names preserve Chinese and normalize spaces/fullwidth with bounded length',()=>{
 assert.equal(normalizeCategoryName('  二次元  '),'二次元');
 assert.equal(normalizeCategoryName('ＡＣＧ   玩具'),'ACG 玩具');
 for(const name of ['', '   ', '宠'.repeat(25), '全部分类', '\n宠物', '\u200b宠物', null, [], true])assert.throws(()=>normalizeCategoryName(name));
 assert.equal([...normalizeCategoryName('😀'.repeat(24))].length,24);
});

test('legacy registry stays compatible; custom identities and duplicate labels fail closed',()=>{
 assert.equal(shopCategoryLabels(),SHOP_CATEGORIES);
 assert.equal(shopCategoryLabels(result().directory)[custom],'二次元');
 for(const rows of [[],builtins.slice(1),[...builtins,{id:custom,label:'老店'}],[...builtins,{id:custom,label:' 二次元'}],[...builtins,{id:custom,label:'二次元'},{id:custom,label:'宠物'}],[...builtins,{id:'guessed',label:'宠物'}]])assert.throws(()=>shopCategoryLabels({shop_categories:rows}));
 assert.throws(()=>shopCategoryLabels({shop_categories:[...builtins,{id:custom,label:'ACG'},{id:'category_'+'d'.repeat(24),label:'acg'}]}));
});

test('creation payload has no shop scope and rejects duplicates and missing revision',()=>{
 assert.deepEqual(categoryCreatePayload(before(),'  二次元  '),{operation:'category_create',category_name:'二次元',expected_revision:2});
 assert.throws(()=>categoryCreatePayload(before(),'老店'),/已存在/);
 assert.throws(()=>categoryCreatePayload(result().directory,'二次元'),/已存在/);
 assert.throws(()=>categoryCreatePayload({...before(),management_revision:undefined},'宠物'));
});

test('creation completion requires exact saved registry, receipt and unchanged shop assignments',()=>{
 const payload=categoryCreatePayload(before(),'二次元'),completed=result();
 assert.equal(categoryCreateCompletion(completed,before(),payload).directory,completed.directory);
 for(const patch of [{operation:'category'},{status:'queued'},{category_name:'宠物'},{category_id:'category_'+'f'.repeat(24)},{management_revision:2},{history_deleted:true},{website_collection_performed:true},{baseline_changed:true},{prediction_ledger_changed:true}])assert.throws(()=>categoryCreateCompletion({...result(),receipt:{...result().receipt,...patch}},before(),payload));
 for(const patch of [{shop_category:custom},{is_deleted:true},{shop_id:'shop_'+'d'.repeat(24)},{target_id:'target_'+'e'.repeat(24)}]) {
  const data=result();data.directory.targets[0]={...data.directory.targets[0],...patch};
  assert.throws(()=>categoryCreateCompletion(data,before(),payload));
 }
 const altered=result();altered.directory.shop_categories[1]={id:'old',label:'猜测老店'};
 assert.throws(()=>categoryCreateCompletion(altered,before(),payload));
});

test('custom assignment is permitted only with live registered choices and remains filterable',()=>{
 const data=result().directory;data.targets[0].shop_category=custom;
 assert.equal(validateManagementDirectory(data),data);
 const rows=managementRows(data,{category:custom});assert.equal(rows.length,1);
 assert.equal(managementPayload(rows[0],'category',custom).shop_category,custom);
 assert.equal(managementPayload(rows[0],'delete').target_id,target);
 assert.throws(()=>managementPayload(rows[0],'category','category_'+'e'.repeat(24)));
 assert.throws(()=>validateManagementDirectory({...data,shop_categories:undefined}));
 assert.equal(managementRows(data,{category:'old'}).length,0);
});

test('live custom labels reach the main shop selector without mutating reviewed rows',()=>{
 const data=result().directory;data.targets[0].shop_category=custom;
 const queries={competitor_targets:{rows:before().targets},runs:{rows:[{shop_id:shop,run_id:'synthetic',status:'complete',end_boundary_observed:true}]}},original=JSON.stringify(queries);
 const merged=mergeShopDirectory(queries,data),options=shopSelectionOptions(merged,[{shop_id:shop,shop_name:'合成分类店'}]);
 assert.equal(options.choiceLabels[shop],'合成分类店 · 二次元');
 assert.equal(JSON.stringify(queries),original);assert.equal(merged.runs,queries.runs);
 const pending=mergeShopDirectory({...queries,runs:{rows:[]}},data);
 assert.match(shopSelectionOptions(pending,[]).choiceLabels[`target:${target}`],/二次元/);
});
