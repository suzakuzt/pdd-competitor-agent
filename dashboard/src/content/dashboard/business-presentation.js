// Presentation only: keep original requests, reviewed rows and archive bytes intact.
const PROSE_KEYS=['text','statement','label','description','note','message','reason','basis'];
function stripStructuredBlocks(value){
 let result='',start=0;
 for(let i=0;i<value.length;i++){
  if(!['{','['].includes(value[i]))continue;
  let depth=0,quoted=false,escaped=false,end=i;
  for(;end<value.length;end++){
   const c=value[end];
   if(quoted){if(escaped)escaped=false;else if(c==='\\')escaped=true;else if(c==='"')quoted=false;continue;}
   if(c==='"')quoted=true;
   else if(c==='{'||c==='[')depth++;
   else if(c==='}'||c===']'){depth--;if(depth===0)break;}
  }
  if(depth!==0)continue;
  try{const parsed=JSON.parse(value.slice(i,end+1));if(!parsed||typeof parsed!=='object')continue;}
  catch{continue;}
  result+=value.slice(start,i);start=end+1;i=end;
 }
 return result+value.slice(start);
}
export function readableText(value,fallback='资料待核对'){
 if(Array.isArray(value))return [...new Set(value.map(item=>readableText(item,'')).filter(Boolean))].join('；')||fallback;
 if(value&&typeof value==='object')return PROSE_KEYS.map(key=>readableText(value[key],'')).filter(Boolean).join('；')||fallback;
 if(typeof value!=='string')return fallback;
 const trimmed=value.trim();
 if(/^[\[{]/.test(trimmed))try{return readableText(JSON.parse(trimmed),fallback);}catch{}
 const clean=stripStructuredBlocks(trimmed.replace(/```[\s\S]*?(?:```|$)/g,''))
  .split('\n').filter(line=>!/^\s*[{}\[\],]+\s*$/.test(line)&&!/^\s*"[^"\n]+"\s*:/.test(line)&&!/^\s*(?:Traceback|\w*(?:Error|Exception):|at\s+\w+\s*\()/.test(line))
  .join('\n').trim();
 if(!clean||/^[a-z][a-z\d]*(?:_[a-z\d]+)+$/i.test(clean)||/^(?:SELECT|INSERT|UPDATE|DELETE|import|const|function)\s/im.test(clean))return fallback;
 return clean;
}
export function userMessage(value,fallback='服务暂未返回有效结果，请刷新核对后再操作。'){
 const message=readableText(value,'').replace(/\b[a-z][a-z\d]*(?:_[a-z\d]+)+\b/gi,'相关详情已记录');
 // Runtime paths, HTTP diagnostics and exception-only messages belong in logs.
 return message&&/[\u3400-\u9fff]/.test(message)&&!/(?:[A-Z]:\\|https?:\/\/[^\s]*\/__|\bHTTP\s+\d+|\b(?:TypeError|SyntaxError|Traceback)\b)/.test(message)?message:fallback;
}
export function agentCriteriaSummary(calls){
 if(!Array.isArray(calls))return [];
 return calls.map(call=>{
  const c=call?.criteria||{},parts=[];
  const scope={reference:'参考记录',latest:'最新观察',all:'全部独立观察'}[c.scope];
  if(scope)parts.push(scope);
  if(Array.isArray(c.terms)){const terms=c.terms.filter(term=>typeof term==='string'&&term.trim()).map(term=>readableText(term,''));if(terms.some(Boolean))parts.push(`关键词：${terms.filter(Boolean).join('、')}`);}
  const min=Number.isFinite(c.sales_min)?c.sales_min:null,max=Number.isFinite(c.sales_max)?c.sales_max:null;
  if(min!==null&&max!==null)parts.push(`销量 ${min}–${max} 件`);
  else if(min!==null)parts.push(`销量至少 ${min} 件`);
  else if(max!==null)parts.push(`销量至多 ${max} 件`);
  if(Number.isSafeInteger(c.limit)&&c.limit>0)parts.push(`最多 ${c.limit} 项`);
  if(c.artists_only===true)parts.push('人物相关商品');
  return parts.join(' · ');
 }).filter(Boolean);
}
export function recordSummary(rows,heading='商品记录'){
 return [heading,...rows.map((row,index)=>`${index+1}. ${row.title||row.name||'名称未记录'}${row.sales_raw?` · ${row.sales_raw}`:''}${row.price_raw?` · ${row.price_raw}`:''}${row.detail?` · ${readableText(row.detail,'')}`:''}`)].join('\n');
}
export function downloadRecord(text,filename){
 const url=URL.createObjectURL(new Blob([text],{type:'application/json;charset=utf-8'}));
 const anchor=document.createElement('a');anchor.href=url;anchor.download=filename;anchor.click();
 setTimeout(()=>URL.revokeObjectURL(url),30000);
}
export const SALES_PRECISION_LABELS={exact_display:'精确展示值',exact:'精确展示值',lower_bound:'仅有下限',range:'展示区间',rounded:'约数',unknown:'精度待核对',missing:'未显示',unparsed:'原文待核对'};
