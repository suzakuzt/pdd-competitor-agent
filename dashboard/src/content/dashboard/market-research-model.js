import {userMessage} from './business-presentation.js';
export const MARKET_ENDPOINT='/__pdd_market_research';
export const MARKET_FILTERS={window:'future90',kind:'all',category:'all',ip:'all',verification:'all',search:''};
export const MARKET_WINDOW_LABELS={future90:'未来90天',recent30:'近30天检查线索',all:'全部档案',pending:'待核实'};
export const MARKET_KIND_LABELS={all:'全部类型',activity:'热点活动',collab:'联名活动',birthday:'角色生日'};
export const MARKET_CATEGORY_LABELS={all:'全部IP类别',game:'游戏',anime:'日本动漫',donghua:'国漫',other:'其他'};
export const MARKET_VERIFICATION_LABELS={all:'全部核实状态',verified:'已核实',pending:'待核实',conflicting:'来源冲突'};
export const MARKET_FOLLOWUP_LABELS={watching:'观察中',planning:'准备产品动作',done:'已完成',dismissed:'暂不跟进'};
const DAY=86400000;
const KINDS=new Set(['activity','collab','birthday']);
const CATEGORIES=new Set(['game','anime','donghua','other']);
const FOLLOWUPS=new Set(Object.keys(MARKET_FOLLOWUP_LABELS));

export function validMarketDate(value){
 if(typeof value!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(value))return false;
 const parsed=new Date(`${value}T00:00:00Z`);
 return Number.isFinite(parsed.valueOf())&&parsed.toISOString().slice(0,10)===value;
}
export function validMarketMonth(value){return typeof value==='string'&&/^\d{4}-(0[1-9]|1[0-2])$/.test(value);}
export function validBirthday(value){return typeof value==='string'&&/^\d{2}-\d{2}$/.test(value)&&validMarketDate(`2000-${value}`);}
export function marketDayDifference(date,asOf){return validMarketDate(date)&&validMarketDate(asOf)?Math.round((Date.parse(`${date}T00:00:00Z`)-Date.parse(`${asOf}T00:00:00Z`))/DAY):null;}
export function marketShiftDate(value,days){return validMarketDate(value)?new Date(Date.parse(`${value}T00:00:00Z`)+days*DAY).toISOString().slice(0,10):null;}
export function marketBeijingDay(value){
 if(!value||!Number.isFinite(new Date(value).valueOf()))return null;
 const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date(value));
 const get=type=>parts.find(part=>part.type===type)?.value;
 return `${get('year')}-${get('month')}-${get('day')}`;
}
export function nextBirthday(monthDay,asOf){
 if(!validBirthday(monthDay)||!validMarketDate(asOf))return null;
 const year=Number(asOf.slice(0,4));
 for(let candidateYear=year;candidateYear<=year+8;candidateYear++){
  const date=`${candidateYear}-${monthDay}`;
  if(validMarketDate(date)&&date>=asOf)return date;
 }
 return null;
}
// These dates are planning aids from saved facts; unknown/month precision never
// receives a fabricated day. A 02-29 birthday retains the next real leap day.
export function marketRecordDates(record,asOf){
 const unknown={next_date:null,days_until:null,preparation_date:null,date_status:'unknown'};
 if(!validMarketDate(asOf))return unknown;
 const leadDays=Number.isInteger(Number(record.lead_days))&&Number(record.lead_days)>=0?Number(record.lead_days):21;
 let date,status;
 if(record.kind==='birthday'){
  date=nextBirthday(record.birthday_month_day,asOf);
  if(!date)return unknown;
  status=date===asOf?'today':'upcoming';
 }else{
  if(record.date_precision==='month')return {...unknown,date_status:'month_only'};
  if(record.date_precision!=='day'||!validMarketDate(record.start_date))return unknown;
  const preparationDate=marketShiftDate(record.start_date,-leadDays);
  if(!validMarketDate(record.end_date)&&record.start_date<asOf)return {...unknown,preparation_date:preparationDate,date_status:'end_unknown'};
  const end=validMarketDate(record.end_date)?record.end_date:record.start_date;
  if(end<asOf)return {...unknown,preparation_date:preparationDate,date_status:'past'};
  if(record.start_date<=asOf){date=asOf;status=record.start_date===asOf?'today':'ongoing';}else{date=record.start_date;status='upcoming';}
 }
 return {next_date:date,days_until:marketDayDifference(date,asOf),preparation_date:marketShiftDate(record.kind==='birthday'?date:record.start_date,-leadDays),date_status:status};
}
export function marketViewRows(records,asOf){return records.map(record=>({...record,...marketRecordDates(record,asOf)}));}
export function filterMarketRecords(records,filters=MARKET_FILTERS,asOf){
 const needle=String(filters.search||'').trim().toLocaleLowerCase();
 const rows=marketViewRows(records,asOf);
 return rows.filter(row=>!filters.kind||filters.kind==='all'||row.kind===filters.kind)
  .filter(row=>!filters.category||filters.category==='all'||row.ip_category===filters.category)
  .filter(row=>!filters.ip||filters.ip==='all'||row.ip_name===filters.ip)
  .filter(row=>!filters.verification||filters.verification==='all'||row.verification===filters.verification)
  .filter(row=>!needle||[row.title,row.ip_name,row.character_name,row.brand_name,row.market,row.source_name,row.evidence_summary,row.heat_note,row.product_notes].filter(Boolean).join(' ').toLocaleLowerCase().includes(needle))
  .filter(row=>{
   if(filters.window==='all')return true;
   if(filters.window==='pending')return row.verification!=='verified';
   if(filters.window==='recent30'){
    const checked=marketBeijingDay(row.checked_at),age=marketDayDifference(asOf,checked);
    return age!==null&&age>=0&&age<=30;
   }
   return row.days_until!==null&&row.days_until>=0&&row.days_until<=90;
  }).sort((a,b)=>{
   const aDate=a.next_date,bDate=b.next_date;
   if(Boolean(aDate)!==Boolean(bDate))return aDate?-1:1;
   if(aDate&&aDate!==bDate)return aDate.localeCompare(bDate);
   if(!aDate){const aOriginal=a.start_date||'',bOriginal=b.start_date||'';if(aOriginal!==bOriginal)return bOriginal.localeCompare(aOriginal);}
   return String(a.title||'').localeCompare(String(b.title||''),'zh-CN')||String(a.record_id).localeCompare(String(b.record_id));
  });
}
export function marketSummary(records,asOf){
 const rows=marketViewRows(records,asOf),eligible=row=>row.verification==='verified'&&!['done','dismissed'].includes(row.followup_state);
 return {as_of_date:validMarketDate(asOf)?asOf:null,record_count:rows.length,
  upcoming_birthdays_90:rows.filter(row=>eligible(row)&&row.kind==='birthday'&&row.days_until!==null&&row.days_until>=0&&row.days_until<=90).length,
  recent_activities_30:rows.filter(row=>row.kind!=='birthday'&&(()=>{const age=marketDayDifference(asOf,marketBeijingDay(row.checked_at));return age!==null&&age>=0&&age<=30;})()).length,
  pending:rows.filter(row=>row.verification==='pending').length,conflicting:rows.filter(row=>row.verification==='conflicting').length,
  unknown_dates:rows.filter(row=>row.date_status==='unknown'||row.date_status==='month_only').length};
}
export function marketDateLabel(row){
 if(row.kind==='birthday')return validBirthday(row.birthday_month_day)?`每年 ${row.birthday_month_day}`:'生日日期待核实';
 if(row.date_precision==='month')return row.start_date?`${row.start_date}${row.end_date&&row.end_date!==row.start_date?` 至 ${row.end_date}`:''} · 月份精度`:'活动月份待核实';
 if(!validMarketDate(row.start_date))return '活动日期待核实';
 return `${row.start_date}${validMarketDate(row.end_date)&&row.end_date!==row.start_date?` 至 ${row.end_date}`:''}`;
}
export function marketNextLabel(row){
 if(row.date_status==='past')return '已结束 · 历史记录';
 if(row.date_status==='end_unknown')return '已开始 · 结束日期未知';
 if(row.date_status==='month_only'||row.date_status==='month')return '具体日期待核实';
 if(!row.next_date)return '下一日期待核实';
 return `${row.next_date} · ${row.days_until===0?(row.date_status==='ongoing'?'进行中':'今天'):`${row.days_until}天后`}`;
}
export function marketScopeFilters(filters,asOf){
 return [{field:'scope',label:'市场范围',value:'跨店全局市场研究，不继承店铺或拼多多采集轮次'},
  {field:'as_of_date',label:'日期基准',value:validMarketDate(asOf)?`${asOf}（北京时间）`:'日期基准未载入'},
  {field:'window',label:'时间范围',value:MARKET_WINDOW_LABELS[filters.window]||filters.window},
  {field:'kind',label:'记录类型',value:MARKET_KIND_LABELS[filters.kind]||filters.kind},
  {field:'ip_category',label:'IP类别',value:MARKET_CATEGORY_LABELS[filters.category]||filters.category},
  {field:'ip_name',label:'IP',value:filters.ip==='all'?'全部IP':filters.ip},
  {field:'verification',label:'核实状态',value:MARKET_VERIFICATION_LABELS[filters.verification]||filters.verification},
  ...(filters.search?.trim()?[{field:'search',label:'关键词',value:filters.search.trim()}]:[])];
}
export function reviewedMarketSource(queries,component,queryId=component?.queryId){
 if(!component||!(component.queryIds||[component.queryId]).includes(queryId)||!queries[queryId])return null;
 return {query:queries[queryId],rows:component.sourceRowsByQuery?.[queryId]??(queryId===component.queryId?component.sourceRows:undefined)??[],filters:component.scopeFilters||[]};
}
export function blankMarketRecord(){return {kind:'activity',title:'',ip_name:'',ip_category:'game',character_name:'',brand_name:'',market:'中国大陆',start_date:'',end_date:'',birthday_month_day:'',date_precision:'unknown',source_url:'',source_name:'',source_published_at:null,checked_at:null,evidence_summary:'',heat_note:'',product_notes:'',lead_days:21,followup_state:'watching'};}
export function marketSafeLink(value){try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password?url.href:null;}catch{return null;}}
export function prepareMarketRecord(draft){
 const text=key=>String(draft[key]??'').trim();
 if(!KINDS.has(draft.kind))throw new Error('请选择活动、联名或生日类型。');
 if(!CATEGORIES.has(draft.ip_category))throw new Error('请选择IP类别。');
 if(!text('title')||!text('ip_name'))throw new Error('请填写线索标题和IP名称。');
 for(const [key,limit,label] of [['title',240,'标题'],['ip_name',120,'IP名称'],['character_name',120,'角色名称'],['brand_name',120,'品牌名称'],['market',120,'对应市场'],['source_name',180,'来源名称'],['source_url',2000,'来源链接']])if(text(key).length>limit)throw new Error(`${label}最多${limit}字，请缩短后保存。`);
 if(!text('source_url')||!marketSafeLink(text('source_url')))throw new Error('请填写有效的 http 或 https 原网站链接。');
 if(!text('source_name')||!text('evidence_summary'))throw new Error('请填写来源名称和线索事实摘要。');
 if(text('evidence_summary').length>4000||text('product_notes').length>4000)throw new Error('事实摘要或产品备注最多4000字。');
 if(text('heat_note').length>2000)throw new Error('热度文字依据最多2000字。');
 const leadDays=Number(draft.lead_days);
 if(String(draft.lead_days).trim()===''||!Number.isInteger(leadDays)||leadDays<0||leadDays>365)throw new Error('准备提前天数须为0至365的整数。');
 if(!FOLLOWUPS.has(draft.followup_state))throw new Error('请选择跟进状态。');
 let precision=draft.date_precision,start=null,end=null,birthday=null;
 if(draft.kind==='birthday'){
  birthday=text('birthday_month_day')||null;
  if(birthday&&!validBirthday(birthday))throw new Error('生日请按 MM-DD 填写真实月日，例如 10-08；未知时可留空。');
  precision=birthday?'day':'unknown';
 }else if(precision==='day'||precision==='month'){
  const validator=precision==='day'?validMarketDate:validMarketMonth;
  start=text('start_date')||null;end=text('end_date')||null;
  if(!start||!validator(start)||end&&!validator(end))throw new Error(precision==='day'?'活动日期请填写真实 YYYY-MM-DD，未知时选择日期未确认。':'活动月份请按 YYYY-MM 填写，未知时选择日期未确认。');
  if(end&&end<start)throw new Error('活动结束日期不能早于开始日期。');
 }else if(precision==='unknown'){if(text('start_date')||text('end_date'))throw new Error('日期未确认时请清空开始与结束日期。');}
 else throw new Error('请选择日期精度。');
 return {kind:draft.kind,title:text('title'),ip_name:text('ip_name'),ip_category:draft.ip_category,character_name:text('character_name'),brand_name:text('brand_name'),market:text('market')||'中国大陆',start_date:start,end_date:end,birthday_month_day:birthday,date_precision:precision,
  verification:'pending',source_url:text('source_url'),source_name:text('source_name'),source_published_at:null,checked_at:null,evidence_summary:text('evidence_summary'),heat_note:text('heat_note'),product_notes:text('product_notes'),lead_days:leadDays,followup_state:draft.followup_state};
}
export function prepareMarketFollowup(record,draft,revision){
 const leadDays=Number(draft.lead_days),notes=String(draft.product_notes??'').trim();
 if(!record?.record_id)throw new Error('记录身份未载入，请刷新后保存。');
 if(!Number.isInteger(revision)||revision<0)throw new Error('数据库版本未载入，请刷新后保存。');
 if(String(draft.lead_days).trim()===''||!Number.isInteger(leadDays)||leadDays<0||leadDays>365)throw new Error('准备提前天数须为0至365的整数。');
 if(notes.length>4000)throw new Error('产品备注最多4000字。');
 if(!FOLLOWUPS.has(draft.followup_state))throw new Error('请选择跟进状态。');
 return {action:'followup',record_id:record.record_id,expected_revision:revision,product_notes:notes,lead_days:leadDays,followup_state:draft.followup_state};
}
export function validateMarketEnvelope(data){
 if(!data||data.status!=='ok'||!Array.isArray(data.records)||!validMarketDate(data.as_of_date)||!Number.isInteger(data.revision)||data.revision<0||typeof data.snapshot_sha256!=='string'||!/^[0-9a-f]{64}$/.test(data.snapshot_sha256)||data.records.some(row=>!row||typeof row!=='object'||!row.record_id||!KINDS.has(row.kind)))throw new Error('市场研究服务返回的数据不完整，请重试读取。');
 return data;
}
// One request per invocation. Abort also settles transports that ignore the
// signal; mutation timeouts are uncertain outcomes and must never be retried.
export async function requestMarketJson(fetcher,options={},timeoutMs=20000){
 const controller=new AbortController(),parent=options.signal,isMutation=options.method==='POST';
 let timer,onAbort;
 const stopped=new Promise((_,reject)=>{
  onAbort=()=>{controller.abort();const error=new Error('市场研究请求已取消。');error.name='AbortError';error.uncertain=isMutation;reject(error);};
  if(parent?.aborted)onAbort();else parent?.addEventListener('abort',onAbort,{once:true});
  timer=setTimeout(()=>{controller.abort();const error=new Error(isMutation?'保存等待超时，提交结果尚未确认；请先刷新数据库核对，不要重复保存。':'读取市场研究超时；可手动重试读取。');error.name='TimeoutError';error.uncertain=isMutation;reject(error);},timeoutMs);
 });
 try{return await Promise.race([stopped,(async()=>{
  let response;try{response=await fetcher(MARKET_ENDPOINT,{credentials:'same-origin',cache:'no-store',...options,signal:controller.signal,headers:{Accept:'application/json',...(options.body?{'Content-Type':'application/json'}:{}),...options.headers}});}catch(error){error.uncertain=isMutation;throw error;}
  let data;try{data=await response.json();}catch{const error=new Error(isMutation?'保存响应无法读取，提交结果尚未确认；请先刷新数据库核对。':'市场研究服务没有返回有效结果；可手动重试。');error.uncertain=isMutation;throw error;}
  if(!response.ok||data?.status==='error'){
   const error=new Error(userMessage(data?.message,'本地市场研究服务暂不可用。'));error.code=data?.error;error.httpStatus=response.status;error.revision=data?.revision;error.uncertain=isMutation&&response.status>=500;throw error;
  }
  return data;
 })()]);}finally{clearTimeout(timer);parent?.removeEventListener('abort',onAbort);}
}
export async function readMarketResearch(fetcher,options={},timeoutMs=20000){return validateMarketEnvelope(await requestMarketJson(fetcher,options,timeoutMs));}
export async function saveMarketResearch(fetcher,payload,options={},timeoutMs=20000){
 const result=await requestMarketJson(fetcher,{...options,method:'POST',body:JSON.stringify(payload)},timeoutMs);
 if(!['saved','duplicate'].includes(result?.status)||!Number.isInteger(result.revision)||result.revision<0){const error=new Error('保存响应不完整，提交结果尚未确认；请先刷新数据库核对。');error.uncertain=true;throw error;}
 return result;
}
