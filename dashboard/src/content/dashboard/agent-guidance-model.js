export const ATTENTION_KEY='pdd-agent-attention-v1';
export const ATTENTION_OPTIONS=[{id:'growth',label:'增长变化',query:'哪些款有趋势'},{id:'sales',label:'累计销量',query:'热销前5'},{id:'new',label:'首次发现',query:'新增记录'}];
export function readAttention(storage){
 try{const value=JSON.parse(storage?.getItem(ATTENTION_KEY)||'null');return value?.version===1&&ATTENTION_OPTIONS.some(option=>option.id===value.focus)?value.focus:'';}catch{return '';}
}
export function rememberAttention(storage,focus){
 if(!ATTENTION_OPTIONS.some(option=>option.id===focus))return false;
 try{storage?.setItem(ATTENTION_KEY,JSON.stringify({version:1,focus}));return Boolean(storage);}catch{return false;}
}
const day=value=>{try{return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(value));}catch{return '';}};
export function welcomeAdvice({shopId='',shopName='',selectedTarget,queries={},focus='',now=Date.now()}={}){
 const preferred=ATTENTION_OPTIONS.find(option=>option.id===focus);
 const runs=(queries.runs?.rows||[]).filter(run=>run.shop_id===shopId&&run.status==='complete'&&run.end_boundary_observed===true&&Number.isFinite(Date.parse(run.observed_to))).sort((a,b)=>Date.parse(b.observed_to)-Date.parse(a.observed_to));
 const latest=runs[0],stale=latest&&day(latest.observed_to)!==day(now);
 const pending=selectedTarget?.onboarding?.can_collect===true&&!selectedTarget?.run_count;
 const unverified=selectedTarget&&!selectedTarget.run_count&&selectedTarget.verification_status!=='verified'&&!selectedTarget.onboarding?.identified_at;
 const name=shopName||selectedTarget?.observed_shop_name||selectedTarget?.display_name||'';
 const message=pending?`${name}已识别，还缺采集记录。我可以先帮你准备采集，再看哪些商品值得关注。`:unverified?'这家店还需要核验身份。也可以先告诉我另一家店，我来整理近况。':stale?`${name||'本店'}最近完整记录是 ${day(latest.observed_to)}。我可以先整理核心变化，并告诉你哪些日期还缺数据。`:preferred?`我记得你优先关注${preferred.label}。说一家店，我会先整理近况和关注商品，再和你确认下一步。`:'想了解哪家店？我会先整理核心情况、增长较快的商品，再帮你缩小关注范围。';
 const brief=shopId&&name?`查看「${name}」最近的数据情况`:'帮我看看店铺最近的数据情况';
 const actions=unverified?[{label:'核验店铺',query:'添加竞品店铺'},{label:'看其他店近况',query:'帮我看看店铺最近的数据情况'}]:[{label:'整理店铺近况',query:brief},{label:'对比昨天增长',query:'帮我对比昨天的增长'},{label:'挑值得关注的款',query:'哪些商品值得跟踪'}];
 return {message,actions,focusLabel:preferred?.label||'',hasQueryShop:Boolean(shopId)};
}
export const guidanceIntent=message=>/^(?:你好|你好啊|早上好|开始|选品|帮我选品|我想选品|选商品|有什么建议|你建议我先做什么)[。！!？?]*$/u.test(message.trim());
export function nextQuestions(turn){
 if(turn?.status!=='completed')return [];
 const tool=turn.tool_calls?.[0]?.tool;
 if(!(turn.observation_ids||[]).length)return [{label:'更新店铺数据',query:'采集'},{label:'看累计销量',query:'热销前5'}];
 if(tool==='trends')return [{label:'核对热销商品',query:'热销前5'},{label:'查看第一项详情',query:'第1个商品的参考来源'},{label:'进入试品测算',query:'打开试品测算'}];
 return [{label:'核对增长变化',query:'哪些款有趋势'},{label:'查看第一项详情',query:'第1个商品的参考来源'},{label:'进入试品测算',query:'打开试品测算'}];
}
