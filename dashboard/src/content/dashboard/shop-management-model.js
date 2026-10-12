import {SHOP_CATEGORIES,shopCategoryLabels} from './shop-category-model.js';
export {SHOP_CATEGORIES} from './shop-category-model.js';
const targetIdValid = value => /^(?:target|observed_shop)_[0-9a-f]{24}$/.test(value || '');
const shopIdValid = value => value == null || /^shop_[0-9a-f]{24}$/.test(value);
const keyValid = value => /^(?:shop|target|observed_shop)_[0-9a-f]{24}$/.test(value || '');
const revisionValid = value => Number.isSafeInteger(value) && value >= 0;

export function validateManagementDirectory(data) {
 if (data?.status !== 'ok' || !Array.isArray(data.targets) || !Array.isArray(data.onboardings) || !revisionValid(data.management_revision)) throw new Error('店铺管理信息尚未载入，请刷新店铺列表。');
 const categories = shopCategoryLabels(data);
 const seen = new Set(), groups = new Map();
 for (const row of data.targets) {
  if (!targetIdValid(row?.target_id) || seen.has(row.target_id) || !shopIdValid(row.shop_id) || !keyValid(row.management_key) || row.management_revision !== data.management_revision || !Object.hasOwn(categories,row.shop_category) || typeof row.is_deleted !== 'boolean' || typeof row.can_manage !== 'boolean' || typeof row.can_delete !== 'boolean') throw new Error('店铺管理信息不完整，已保留原列表，请刷新核对。');
  seen.add(row.target_id);
  const previous = groups.get(row.management_key);
  if (previous && (previous.shop_id !== row.shop_id || previous.shop_category !== row.shop_category || previous.is_deleted !== row.is_deleted)) throw new Error('同一店铺的管理状态不一致，请刷新核对。');
  if (row.latest_collection && row.latest_collection.shop_id !== row.shop_id) throw new Error('采集记录与店铺身份不一致，请刷新核对。');
  groups.set(row.management_key,row);
 }
 return data;
}

export function managementShopName(row) {
 return String(row?.observed_shop_name || row?.shop_name || row?.display_name || row?.name || row?.target_id || '店名待核验');
}

export function managementRows(directory,{deleted=false,category='all',search=''}={}) {
 if (!directory) return [];
 validateManagementDirectory(directory);
 const categories = shopCategoryLabels(directory);
 const groups = new Map();
 for (const row of directory.targets) {
  const group = groups.get(row.management_key) || [];
  group.push(row); groups.set(row.management_key,group);
 }
 const needle = String(search || '').trim().toLocaleLowerCase();
 return [...groups.values()].map(aliases => {
  const ranked = aliases.slice().sort((a,b) => Number(Boolean(b.can_manage))-Number(Boolean(a.can_manage)) || Number(Boolean(b.observed_shop_name || b.shop_name))-Number(Boolean(a.observed_shop_name || a.shop_name)) || a.target_id.localeCompare(b.target_id));
  return {...ranked[0],aliases,management_name:managementShopName(ranked[0]),management_categories:categories};
 }).filter(row => row.is_deleted === Boolean(deleted) && (category === 'all' || row.shop_category === category) && (!needle || row.aliases.some(alias => [managementShopName(alias),alias.target_id,alias.shop_id].some(value => String(value || '').toLocaleLowerCase().includes(needle)))))
 .sort((a,b) => a.management_name.localeCompare(b.management_name,'zh-CN') || a.target_id.localeCompare(b.target_id));
}

export function managementCounts(directory) {
 const active = managementRows(directory),deleted = managementRows(directory,{deleted:true});
 return {active:active.length,deleted:deleted.length};
}

export function managementAvailability(row,operation='category',categories=row?.management_categories || SHOP_CATEGORIES) {
 const loaded = targetIdValid(row?.target_id) && shopIdValid(row?.shop_id) && keyValid(row?.management_key) && revisionValid(row?.management_revision) && Object.hasOwn(categories,row?.shop_category) && typeof row?.is_deleted === 'boolean';
 if (!loaded) return {allowed:false,reason:'管理信息尚未载入，请刷新列表。'};
 if (row.can_manage !== true) return {allowed:false,reason:row.management_block_reason || row.manage_reason || '本店当前有任务处理中或管理状态未就绪，请稍后刷新。'};
 if (operation === 'delete' && row.can_delete !== true) return {allowed:false,reason:row.management_block_reason || row.manage_reason || '本店正在采集或删除权限尚未载入，请刷新核对后再删除。'};
 if (operation === 'delete' && row.is_deleted || operation === 'restore' && !row.is_deleted || operation === 'category' && row.is_deleted) return {allowed:false,reason:'店铺状态已经改变，请刷新后重新选择。'};
 return {allowed:true,reason:''};
}

export function managementPayload(row,operation,category,categories=row?.management_categories || SHOP_CATEGORIES) {
 if (!['category','delete','restore'].includes(operation)) throw new Error('未知的店铺管理操作。');
 const availability = managementAvailability(row,operation,categories);
 if (!availability.allowed) throw new Error(availability.reason);
 if (operation === 'category' && !Object.hasOwn(categories,category)) throw new Error('请选择已保存的分类。');
 return {operation,target_id:row.target_id,management_key:row.management_key,expected_revision:row.management_revision,...(operation === 'category' ? {shop_category:category} : {})};
}

export function managementConfirmation(row) {
 managementPayload(row,'delete');
 return {target_id:row.target_id,management_key:row.management_key,shop_id:row.shop_id,management_revision:row.management_revision,name:managementShopName(row)};
}

export function currentManagementConfirmation(directory,confirmation) {
 if (!directory || !confirmation) return null;
 const row = directory.targets.find(value => value.target_id === confirmation.target_id);
 if (!row || row.management_key !== confirmation.management_key || row.shop_id !== confirmation.shop_id || row.management_revision !== confirmation.management_revision || !managementAvailability(row,'delete',shopCategoryLabels(directory)).allowed) return null;
 return row;
}

export function managementCompletion(data,row,operation,category) {
 const receipt = data?.receipt;
 if (data?.status !== 'ok' || !receipt || receipt.operation !== operation || receipt.target_id !== row.target_id || receipt.management_key !== row.management_key || receipt.shop_id !== row.shop_id || !revisionValid(receipt.management_revision) || receipt.management_revision < row.management_revision || receipt.history_deleted !== false || receipt.website_collection_performed !== false) throw new Error('保存结果与所选店铺不一致，尚未确认成功，请刷新核对。');
 const directory = validateManagementDirectory(data.directory),saved = directory.targets.find(value => value.target_id === row.target_id),expectedDeleted = operation === 'delete' ? true : operation === 'restore' ? false : row.is_deleted,expectedCategory = operation === 'category' ? category : row.shop_category;
 if (!saved || directory.management_revision !== receipt.management_revision || saved.management_key !== row.management_key || saved.shop_id !== row.shop_id || saved.is_deleted !== expectedDeleted || saved.shop_category !== expectedCategory || receipt.is_deleted !== expectedDeleted || receipt.shop_category !== expectedCategory) throw new Error('店铺列表与保存结果不一致，尚未确认成功，请刷新核对。');
 return {directory,receipt};
}

export function managementStatus(row) {
 if (row.is_deleted) return '已删除 · 历史保留';
 if (row.identity_conflict) return '身份待核实';
 if (['queued','running'].includes(row.onboarding?.status)) return row.onboarding.collection_job_id ? '采集中' : '店铺识别中';
 if (row.status === 'needs_identity' || !row.shop_id) return '身份待核实';
 if (Number.isSafeInteger(row.run_count)) return row.run_count > 0 ? '已采集' : '待采集';
 return row.status === 'observed' ? '已有数据' : row.status === 'partial' ? '部分数据' : row.status === 'pending_capture' ? '待采集' : '采集状态待载入';
}

export function managementCoverage(row) {
 const cardCount = [row.latest_card_count,row.current_card_count,row.latest_run?.card_count,row.latest_collection?.receipt?.new_run?.cards].find(value => Number.isSafeInteger(value) && value >= 0);
 return {cards:cardCount ?? null,runs:Number.isSafeInteger(row.run_count) && row.run_count >= 0 ? row.run_count : null};
}
