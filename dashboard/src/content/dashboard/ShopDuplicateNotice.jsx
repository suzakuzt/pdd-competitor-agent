import React from 'react';
import {dataUpdateTime} from './data-time.js';

export function ShopDuplicateNotice({check,onView,onContinue,onContinueInput,busy=false}){
 if(!check||!['existing','name_conflict','identity_conflict'].includes(check.result))return null;
 const same=check.result==='existing',single=same&&check.matches.length===1,match=single?check.matches[0]:null;
 return <section className="pdd-intake-saved pdd-shop-duplicate" aria-label="已有店铺核对" role="status">
  <strong>{!same?check.result==='name_conflict'?'同名店铺待核对':'店铺身份存在冲突':!single?'这个链接已有多条登记 · 请核对':match.active?'这家店已有任务在处理':match.deleted?'这家店已在历史目录中':match.verified?match.historyCount>0?'这家店已存在':'这家店已有登记 · 尚未采集':'此链接已有登记 · 身份待核验'}</strong>
  {!same&&<p>名字相同不代表同一家店。请核对完整链接和店铺身份后再操作。</p>}
  {check.matches.map(row=><div key={row.targetId}>{same&&<><p>{row.name} · {row.category}</p><p>{row.latestAt?`最近完整采集：${dataUpdateTime(row.latestAt)} · ${row.cards??'待核对'} 件商品`:row.historyCount?'已有历史记录，最近完整数据待核对':'尚无完整采集记录'}</p>{row.deleted&&<small>请在店铺管理中恢复原店铺，无需重新添加。</small>}{!row.verified&&<small>目前只确认链接相同，尚未确认店铺身份。</small>}</>}
   <div className="pdd-intake-actions"><button type="button" disabled={busy} onClick={()=>onView?.(row,{task:Boolean(row.active)})}>{row.active?'查看当前任务':same?row.deleted?'查看已有店铺':row.verified&&row.historyCount>0?'查看已有数据':'查看已有登记':`查看 ${row.name}`}</button>
    {same&&!row.active&&!row.deleted&&onContinue&&<button type="button" disabled={busy} onClick={()=>onContinue(row)}>{busy?'正在处理…':row.verified&&row.historyCount>0?'继续更新这家店':row.readyOnboardingId?'继续首次采集':single?'继续核验此链接':`继续核验 ${row.name}`}</button>}
   </div>
  </div>)}
  {check.result==='name_conflict'&&onContinueInput&&<div className="pdd-intake-actions"><button type="button" disabled={busy} onClick={onContinueInput}>继续核验当前链接</button></div>}
 </section>;
}
