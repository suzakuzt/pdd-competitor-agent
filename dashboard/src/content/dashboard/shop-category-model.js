export const SHOP_CATEGORIES = Object.freeze({unclassified:'未分类',old:'老店',new:'新店'});
const customId = value => typeof value === 'string' && /^category_[0-9a-f]{24}$/.test(value);

export function normalizeCategoryName(value) {
 if (typeof value !== 'string' || /\p{C}/u.test(value)) throw new Error('分类名称不能含控制字符。');
 const name = value.normalize('NFKC').trim().replace(/\s+/gu,' ');
 if ([...name].length < 1 || [...name].length > 24) throw new Error('请输入 1–24 个字的分类名称。');
 if (name === '全部分类') throw new Error('请换一个分类名称。');
 return name;
}

export function shopCategoryLabels(directory) {
 const rows = directory?.shop_categories;
 if (rows === undefined) return SHOP_CATEGORIES;
 if (!Array.isArray(rows) || rows.length < 3 || rows.length > 103) throw new Error('分类列表不完整，请刷新核对。');
 const labels = {},names = new Set();
 for (const row of rows) {
  if (!row || typeof row.id !== 'string' || (!Object.hasOwn(SHOP_CATEGORIES,row.id) && !customId(row.id)) || Object.hasOwn(labels,row.id) || normalizeCategoryName(row.label) !== row.label || names.has(row.label.toLowerCase()) || Object.hasOwn(SHOP_CATEGORIES,row.id) && row.label !== SHOP_CATEGORIES[row.id]) throw new Error('分类信息无效，请刷新核对。');
  labels[row.id] = row.label;names.add(row.label.toLowerCase());
 }
 if (Object.keys(SHOP_CATEGORIES).some(id => labels[id] !== SHOP_CATEGORIES[id])) throw new Error('分类列表不完整，请刷新核对。');
 return labels;
}

export function categoryCreatePayload(directory,value) {
 const labels = shopCategoryLabels(directory),name = normalizeCategoryName(value);
 if (!Number.isSafeInteger(directory?.management_revision) || directory.management_revision < 0) throw new Error('分类信息尚未载入，请刷新列表。');
 if (Object.values(labels).some(label => label.toLowerCase() === name.toLowerCase())) throw new Error(`“${name}”分类已存在，可直接选择。`);
 if (Object.keys(labels).length >= 103) throw new Error('最多可保存 100 个自定义分类。');
 return {operation:'category_create',category_name:name,expected_revision:directory.management_revision};
}

export function categoryCreateCompletion(data,before,payload) {
 const receipt = data?.receipt,labels = shopCategoryLabels(data?.directory),oldLabels = shopCategoryLabels(before);
 if (data?.status !== 'ok' || !receipt || receipt.operation !== 'category_create' || !['saved','unchanged'].includes(receipt.status) || !customId(receipt.category_id) || receipt.category_name !== payload.category_name || labels[receipt.category_id] !== payload.category_name || receipt.history_deleted !== false || receipt.website_collection_performed !== false || receipt.baseline_changed !== false || receipt.prediction_ledger_changed !== false || !Number.isSafeInteger(receipt.management_revision) || receipt.management_revision <= payload.expected_revision || data.directory?.management_revision !== receipt.management_revision || Object.entries(oldLabels).some(([id,label]) => labels[id] !== label)) throw new Error('新增分类结果尚未确认，请刷新分类列表。');
 // Creating a category has no selected shop and must not relabel/remove any row.
 const next = data.directory.targets;
 if (!Array.isArray(next) || next.length !== before.targets.length || before.targets.some(row => !next.some(saved => saved.target_id === row.target_id && saved.shop_id === row.shop_id && saved.management_key === row.management_key && saved.shop_category === row.shop_category && saved.is_deleted === row.is_deleted))) throw new Error('店铺状态与新增分类结果不一致，请刷新核对。');
 return {directory:data.directory,receipt};
}
