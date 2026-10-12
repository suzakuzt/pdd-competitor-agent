import {userMessage} from './business-presentation.js';
import React,{useEffect,useRef,useState} from 'react';
import {Dialog,Dropdown} from '../../data-app-public.jsx';
import {readIntakeJson} from './shop-intake-model.js';
import {validateManagementDirectory,managementRows,managementCounts,managementShopName,managementAvailability,managementPayload,managementConfirmation,currentManagementConfirmation,managementCompletion,managementStatus,managementCoverage} from './shop-management-model.js';
import {shopCategoryLabels,categoryCreatePayload,categoryCreateCompletion} from './shop-category-model.js';
import './shop-management.css';

export function ShopManagement({open,onClose,directory,onChanged,onRefresh}) {
 const [deleted,setDeleted] = useState(false),[category,setCategory] = useState('all'),[search,setSearch] = useState(''),[confirmation,setConfirmation] = useState(null),[state,setState] = useState({status:'idle',message:''});
 const [creating,setCreating] = useState(false),[draft,setDraft] = useState('');
 const categoryInput = useRef(null);
 const busy = useRef(false),request = useRef(null),alive = useRef(true),sequence = useRef(0);
 useEffect(() => {alive.current = true;return () => {alive.current = false;sequence.current += 1;request.current?.abort();};},[]);
 useEffect(() => {if (!open) {setConfirmation(null);setCreating(false);setDraft('');}},[open]);
 useEffect(() => {if (open && creating) categoryInput.current?.focus();},[open,creating]);
 let validDirectory = null,directoryError = '';
 try {validDirectory = validateManagementDirectory(directory);} catch (error) {directoryError = error.message;}
 const categories = shopCategoryLabels(validDirectory);
 const rows = validDirectory ? managementRows(validDirectory,{deleted,category,search}) : [],counts = validDirectory ? managementCounts(validDirectory) : {active:0,deleted:0},confirmedRow = currentManagementConfirmation(validDirectory,confirmation);
 const run = async (row,operation,selectedCategory) => {
  if (busy.current) return;
  let payload;try {payload = managementPayload(row,operation,selectedCategory,categories);} catch (error) {setState({status:'failed',message:error.message});return;}
  if (operation === 'delete' && !currentManagementConfirmation(validDirectory,confirmation)) {setState({status:'failed',message:'店铺列表已更新，请重新选择要删除的店铺。'});return;}
  busy.current = true;const current = ++sequence.current,controller = new AbortController();request.current = controller;
  const valid = () => alive.current && sequence.current === current;
  const timer = setTimeout(() => controller.abort(),20000);
  setState({status:'running',message:operation === 'category' ? `正在保存“${managementShopName(row)}”的分类…` : operation === 'delete' ? `正在删除“${managementShopName(row)}”…` : `正在恢复“${managementShopName(row)}”…`});
  try {
   const {data} = await readIntakeJson(fetch,'/__pdd_shop_manage',{method:'POST',body:JSON.stringify(payload),signal:controller.signal});
   if (!valid()) return;
   const completed = managementCompletion(data,row,operation,selectedCategory);
   onChanged?.(completed.directory,completed.receipt);setConfirmation(null);
   setState({status:'succeeded',message:operation === 'category' ? `“${managementShopName(row)}”已标注为${categories[selectedCategory]}。` : operation === 'delete' ? `“${managementShopName(row)}”已从采集与分析列表移除，历史保留，可在“已删除”中恢复。` : `“${managementShopName(row)}”已恢复到店铺列表。采集与定时任务不会自动重启，请按需重新设置。`});
  } catch (error) {
   if (valid()) {
    if (error.errorCode === 'revision_conflict') {setConfirmation(null);onRefresh?.();}
    setState({status:'failed',message:error.errorCode === 'revision_conflict' ? '另一处已更新店铺管理信息。正在刷新，请核对最新列表后重新选择；本次没有覆盖。' : error.name === 'AbortError' ? '保存等待超时，结果尚未确认。请刷新核对后再操作。' : error.message || '本次保存未确认，已保留原列表，请刷新核对。'});
   }
  } finally {clearTimeout(timer);if (valid()) {busy.current = false;request.current = null;}}
 };
 const createCategory = async event => {
  event.preventDefault();if (busy.current) return;
  let payload;try {validateManagementDirectory(validDirectory);payload = categoryCreatePayload(validDirectory,draft);} catch (error) {setState({status:'failed',message:error.message});return;}
  busy.current = true;const current = ++sequence.current,controller = new AbortController();request.current = controller;
  const valid = () => alive.current && sequence.current === current,timer = setTimeout(() => controller.abort(),20000);
  setState({status:'running',message:'正在保存分类…'});
  try {
   const {data} = await readIntakeJson(fetch,'/__pdd_shop_manage',{method:'POST',body:JSON.stringify(payload),signal:controller.signal});
   if (!valid()) return;
   const completed = categoryCreateCompletion(data,validDirectory,payload);validateManagementDirectory(completed.directory);
   onChanged?.(completed.directory,completed.receipt);setCreating(false);setDraft('');setConfirmation(null);
   setState({status:'succeeded',message:`已新增“${completed.receipt.category_name}”，可在店铺右侧选择。`});
  } catch (error) {
   if (valid()) {
    if (error.errorCode === 'revision_conflict') {setConfirmation(null);onRefresh?.();}
    setState({status:'failed',message:error.errorCode === 'revision_conflict' ? '分类列表已更新，正在刷新，请核对后重试。' : error.name === 'AbortError' ? '保存等待超时，请刷新确认分类是否已保存。' : error.message || '分类保存未确认，请刷新核对。'});
   }
  } finally {clearTimeout(timer);if (valid()) {busy.current = false;request.current = null;}}
 };
 const isBusy = state.status === 'running';
 const switchDeleted = value => {if (busy.current) return;setDeleted(value);setConfirmation(null);};
 const close = () => {setConfirmation(null);onClose?.();};
 return <Dialog open={open} onClose={close} title="店铺管理" expanded><div className="pdd-shop-management">
  <p className="pdd-shop-management-note">分类由你手动标注。删除后从采集与分析列表移除，历史数据与图片保留，可恢复。恢复不会自动开始采集或重启定时任务。</p>
  <div className="pdd-shop-management-controls">
   <div className="pdd-shop-management-tabs" aria-label="店铺状态"><button type="button" aria-pressed={!deleted} disabled={isBusy} onClick={() => switchDeleted(false)}>采集店铺{validDirectory ? ` · ${counts.active}` : ''}</button><button type="button" aria-pressed={deleted} disabled={isBusy} onClick={() => switchDeleted(true)}>已删除{validDirectory ? ` · ${counts.deleted}` : ''}</button></div>
   <Dropdown label="店铺分类" showLabel value={category} choices={['all',...Object.keys(categories)]} choiceLabels={{all:'全部分类',...categories}} disabled={isBusy} onChange={value => {if (!busy.current) {setCategory(value);setConfirmation(null);}}}/>
   <label className="pdd-shop-management-search"><span>搜索店铺</span><input type="search" value={search} placeholder="店名 / 编号" disabled={isBusy} onChange={event => {setSearch(event.target.value);setConfirmation(null);}}/></label>
   <button type="button" className="pdd-shop-category-add" disabled={isBusy || !validDirectory} aria-expanded={creating} aria-controls="pdd-shop-category-create" onClick={() => {if (!busy.current) {setCreating(true);setConfirmation(null);setState({status:'idle',message:''});}}}>＋ 新增分类</button>
  </div>
  {creating && <form id="pdd-shop-category-create" className="pdd-shop-category-create" onSubmit={createCategory} aria-label="新增分类">
   <label htmlFor="pdd-shop-category-name">分类名称</label><input id="pdd-shop-category-name" ref={categoryInput} type="text" autoComplete="off" maxLength={48} placeholder="如：二次元、宠物" value={draft} disabled={isBusy} onChange={event => {setDraft(event.target.value);setState({status:'idle',message:''});}}/>
   <button type="submit" className="pdd-shop-category-add" disabled={isBusy || !draft.trim()}>{isBusy ? '保存中…' : '保存分类'}</button><button type="button" disabled={isBusy} onClick={() => {setCreating(false);setDraft('');setState({status:'idle',message:''});}}>取消新增</button>
  </form>}
  {directoryError ? <p className="pdd-shop-management-error" role="status">{directoryError}</p> : <div className="pdd-shop-management-list">{rows.map(row => {
   const coverage = managementCoverage(row),availability = managementAvailability(row,deleted ? 'restore' : 'delete'),classification = managementAvailability(row,'category');
   return <article key={row.management_key} className="pdd-shop-management-row" aria-label={row.management_name}>
    <div className="pdd-shop-management-identity"><strong>{row.management_name}</strong><span className="pdd-shop-management-status">{managementStatus(row)}</span><small>{coverage.cards === null ? '商品数量未载入' : `${coverage.cards} 张商品原卡`} · {coverage.runs === null ? '采集轮次未载入' : `${coverage.runs} 轮采集`}</small><details><summary>店铺编号与登记链接</summary><span>{row.shop_id || '店铺身份尚未核实'}</span>{row.aliases.map(alias => <span key={alias.target_id}>{alias.target_id}{alias.source_url && <span className="pdd-shop-management-link">{alias.source_url}</span>}</span>)}</details></div>
    <div className="pdd-shop-management-row-actions">{deleted ? <span>{categories[row.shop_category]}</span> : <Dropdown label={`分类：${row.management_name}`} showLabel value={row.shop_category} choices={Object.keys(categories)} choiceLabels={categories} disabled={isBusy || !classification.allowed} onChange={value => {if (!busy.current && classification.allowed && value !== row.shop_category) run(row,'category',value);}}/>}
     <button type="button" className={deleted ? 'pdd-shop-management-restore' : 'pdd-shop-management-delete'} aria-label={`${deleted ? '恢复' : '删除'}店铺：${row.management_name}`} disabled={isBusy || !availability.allowed} title={availability.reason || undefined} onClick={() => {if (busy.current || !availability.allowed) return;if (deleted) run(row,'restore');else {setConfirmation(managementConfirmation(row));setState({status:'idle',message:''});}}}>{deleted ? '恢复店铺' : '删除店铺'}</button>
     {!availability.allowed && <small className="pdd-shop-management-blocked">{availability.reason}</small>}
    </div>
   </article>;
  })}{rows.length === 0 && <p className="pdd-shop-management-empty">{search.trim() || category !== 'all' ? '没有符合当前筛选的店铺。' : deleted ? '暂无已删除店铺。' : '暂无采集店铺，可从“添加店铺”登记。'}</p>}</div>}
  {confirmation && <section className="pdd-shop-management-confirm" aria-labelledby="pdd-shop-delete-title"><strong id="pdd-shop-delete-title">删除店铺“{confirmation.name}”？</strong><p>从采集与分析列表移除。该店历史商品、图片和预测记录保留，可在“已删除”中恢复。</p><small>目标编号：{confirmation.target_id}</small>{!confirmedRow && <p className="pdd-shop-management-error">店铺列表已更新，请取消后重新选择。</p>}<div><button type="button" disabled={isBusy} onClick={() => setConfirmation(null)}>取消</button><button type="button" className="pdd-shop-management-delete" disabled={isBusy || !confirmedRow} onClick={() => {if (confirmedRow) run(confirmedRow,'delete');}}>确认删除</button></div></section>}
  {state.message && <p className={`pdd-shop-management-message${state.status === 'failed' ? ' pdd-shop-management-error' : ''}`} role="status" aria-live="polite">{userMessage(state.message,'操作结果尚未确认，请刷新核对。')}</p>}
  <div className="pdd-shop-management-footer"><button type="button" disabled={isBusy} onClick={() => {setConfirmation(null);onRefresh?.();}}>刷新店铺列表</button><button type="button" onClick={close}>关闭</button></div>
 </div></Dialog>;
}
