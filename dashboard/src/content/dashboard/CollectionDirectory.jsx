import React,{useEffect,useRef,useState} from 'react';
import {readableText,userMessage} from './business-presentation.js';
import {safeIntakeLink} from './shop-intake-model.js';
import {readCollectionJson} from './collection-request.js';
import {validateShopDirectory} from './ShopDirectory.jsx';
import {shopCategoryLabels} from './shop-category-model.js';
import {verificationGroups} from './collection-directory-model.js';

export function CollectionVerificationBadge({entry}){
 const group=entry?.verification;if(!group)return null;
 return <span className="collection-verification-badge">{group.basis==='associated_share_source'?'关联入口 · 待核验':entry.members.length>1?`同店入口 · ${entry.members.length}`:'已核验身份'}</span>;
}

export function CollectionVerificationMembers({entry,onSelectTarget,onOpenHistory}){
 if(!entry||entry.members.length<2)return null;
 const associated=entry.verification?.basis==='associated_share_source';
 return <details className="collection-detail-settings"><summary>{associated?`关联入口 · ${entry.members.length} 个`:`已关联 ${entry.members.length} 个登记入口`}</summary>
  {associated&&<small>共享已核验来源线索，实际店铺身份仍待核对；各入口的历史独立保留。</small>}
  {entry.members.map(row=><div key={row.target_id} className="collection-verification-member"><span>{readableText(row.observed_shop_name||row.display_name,'登记入口')}</span><div className="pdd-intake-actions">
   {onSelectTarget&&<button type="button" onClick={()=>onSelectTarget(row.target_id)}>查看此入口</button>}
   {onOpenHistory&&<button type="button" onClick={()=>onOpenHistory(row.target_id)}>查看此入口历史</button>}
   {safeIntakeLink(row.source_url)&&<a href={safeIntakeLink(row.source_url)} target="_blank" rel="noopener noreferrer">打开原链接 ↗</a>}
  </div></div>)}
 </details>;
}

export function validateShopVerification(data){
 validateShopDirectory(data);const groups=data.shop_verification?.groups;
 if(!Array.isArray(groups)||groups.length>2000)throw new Error('店铺验证结果不完整，已保留当前列表。');
 const members=verificationGroups(data.targets,shopCategoryLabels(data),data.shop_verification);
 if(new Set([...members.values()].map(group=>group.id)).size!==groups.length)throw new Error('店铺关联依据尚未确认，已保留当前列表。');
 return data;
}

// The validation entry is strictly a directory/evidence read. It cannot create
// a probe, collect products, move a category, rewrite an identity, or save state.
export function ShopVerificationControl({onVerified,disabled=false}){
 const [busy,setBusy]=useState(false),[notice,setNotice]=useState(''),[error,setError]=useState('');
 const control=useRef({alive:true,busy:false,controller:null});
 useEffect(()=>{const current=control.current;current.alive=true;return()=>{current.alive=false;current.controller?.abort();};},[]);
 const verify=async()=>{
  const current=control.current;if(!current.alive||current.busy||disabled)return;current.busy=true;current.controller?.abort();current.controller=new AbortController();setBusy(true);setNotice('');setError('');
  try{const data=validateShopVerification((await readCollectionJson(fetch,'/__pdd_shop_verify',{signal:current.controller.signal})).data);if(!current.alive)return;const accepted=await onVerified?.(data);if(!current.alive)return;if(accepted===false)throw new Error('验证结果未同步，当前列表已保留。');const active=data.targets.filter(row=>!row.is_deleted).length,folded=data.shop_verification.groups.filter(group=>group.target_ids.length>1).length;setNotice(`已核对 ${active} 个店铺入口${folded?` · 归并 ${folded} 组`:''}`);}
  catch(error){if(current.alive)setError(error.name==='AbortError'?'验证等待已中断，当前列表已保留。':userMessage(error.message,'店铺验证暂未确认，请稍后再试。'));}
  finally{current.busy=false;if(current.alive)setBusy(false);}
 };
 return <div className="collection-directory-verification"><button type="button" className="pdd-reset" disabled={disabled||busy} onClick={verify}>{busy?'正在验证…':'验证店铺'}</button>{notice&&<small role="status">{notice}</small>}{error&&<small className="pdd-intake-message is-error" role="alert">{error}</small>}</div>;
}
