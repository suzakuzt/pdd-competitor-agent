// These commands navigate existing local tools; they never start collection or write records.
export const AGENT_MODES={
 warehouse:{name:'选品搭档',hint:'例如：列出二次元店铺，或帮我看看某家店哪些商品比昨天增长快',prompts:['列出店铺和分类','帮我对比昨天的增长','哪些商品值得跟踪']},
 portfolio:{name:'店铺采集',hint:'管理店铺接入、核对身份、查看采集进度，并比较各店已保存的数据',prompts:['打开竞品总览','管理店铺','打开采集控制']},
 products:{name:'商品库',hint:'告诉我选品条件，我来筛选候选、核对原卡，再解释值得关注的原因',prompts:['帮我筛出值得关注的商品','筛选有销量的商品','查看商品参考来源']},
 history:{name:'趋势追踪',hint:'我会核对跨日采集日期、比较增量，再用后续数据验证关注线索',prompts:['今天哪些商品比昨天增长快','帮我对比前天的增长','哪些增长线索值得持续跟踪']},
 profit:{name:'试品测算',hint:'选择候选商品，填写成本与目标，测算试品条件和利润',prompts:['打开试品测算','哪些候选商品值得试品','测算前还缺哪些成本']},
 research:{name:'情报日历',hint:'核对活动、联名与角色生日，结合人物和作品资料安排筹备',prompts:['查看热点日历','查看明星与活动','查看新星观察']},
};

export const WORKSPACE_TOOLS={
 portfolio:[{id:'collection',label:'店铺采集'},{id:'compare',label:'竞品结构'}],
 products:[{id:'filter',label:'商品筛选'},{id:'archive',label:'商品档案'}],
 history:[{id:'tracking',label:'每日追踪与预测'},{id:'changes',label:'新增与历史'}],
 research:[{id:'calendar',label:'活动与生日'},{id:'artists',label:'人物与商品'},{id:'heat',label:'作品观察'}],
};

// Handoffs prepare a message in the one workbench; they never submit a task.
const MODULE_GUIDES={
 portfolio:{
  collection:{input:'选择店铺与时间',output:'商品、主图和采集进度',action:'让 Agent 帮我选店采集',prompt:'采集'},
  compare:{input:'各店已采集记录',output:'店铺规模与商品结构',action:'让 Agent 帮我梳理选品',prompt:'帮我选品'},
 },
 products:{
  filter:{input:'关键词、销量与价格',output:'图片候选清单',action:'让 Agent 帮我筛选',prompt:'热销前5',needsData:true},
  archive:{input:'店铺与商品',output:'原卡图片和采集记录',action:'让 Agent 解读采集结果',prompt:'最新一轮采到了什么',needsData:true},
 },
 history:{
  tracking:{input:'同店每日记录',output:'增长曲线与待验证线索',action:'让 Agent 找增长款',prompt:'哪些商品在增长',needsData:true},
  changes:{input:'同店历史记录',output:'新增记录与变化对比',action:'让 Agent 看新增记录',prompt:'新增记录',needsData:true},
 },
 profit:{'':{input:'候选商品与真实成本',output:'利润测算和试品记录',action:'让 Agent 梳理试品条件',prompt:'测算前还缺哪些成本'}},
 research:{
  calendar:{input:'IP、活动或日期',output:'活动生日与筹备时间',action:'让 Agent 梳理筹备事项',prompt:'做活动选品前需要准备哪些信息'},
  artists:{input:'店铺商品与人物',output:'人物关联及参考来源',action:'让 Agent 找关联商品',prompt:'找销量最高的5个明星商品',needsData:true},
  heat:{input:'已覆盖作品与人物',output:'公开作品观察与来源',action:'让 Agent 梳理研究方向',prompt:'我想做作品相关的选品，先帮我梳理需要哪些信息'},
 },
};

export function workspaceModuleGuide(view,tool=''){
 const page=resolveWorkspaceView(view,tool);
 if(page.view==='warehouse')return null;
 const guide=MODULE_GUIDES[page.view]?.[page.tool];
 if(!guide)return null;
 const name=AGENT_MODES[page.view].name,toolName=WORKSPACE_TOOLS[page.view]?.find(item=>item.id===page.tool)?.label;
 return {...guide,sourceLabel:toolName&&toolName!==name?`${name} · ${toolName}`:name};
}

export function workspaceTaskRequest(view,tool='',canAnalyze=false){
 const guide=workspaceModuleGuide(view,tool);
 return guide?{text:guide.needsData&&!canAnalyze?'帮我选品':guide.prompt,sourceLabel:guide.sourceLabel}:null;
}

// Old shared links keep their original tool, while the main navigation has one entry per responsibility.
export function resolveWorkspaceView(value,tool=''){
 if(value==='pool')return {view:'products',tool:'filter'};
 if(value==='artists')return {view:'research',tool:'artists'};
 if(value==='heat')return {view:'research',tool:'heat'};
 if(value==='portfolio'||value==='products'||value==='history'||value==='research'){
  const tools=WORKSPACE_TOOLS[value];
  return {view:value,tool:tools.some(item=>item.id===tool)?tool:tools[0].id};
 }
 if(value==='warehouse'||value==='profit')return {view:value,tool:''};
 return {view:'warehouse',tool:''};
}

const COMMANDS={
 '添加店铺':{action:'add',label:'连接新店铺'},'添加竞品店铺':{action:'add',label:'连接新店铺'},
 '更新店铺数据':{action:'collection',label:'本店采集控制'},'打开采集控制':{action:'collection',label:'本店采集控制'},
 '打开商品档案':{action:'tools',view:'products',tool:'archive',label:'商品档案'},'打开试品测算':{action:'tools',view:'profit',tool:'',label:'试品测算'},
 '打开竞品总览':{action:'tools',view:'portfolio',tool:'compare',label:'竞品总览'},'打开商品筛选':{action:'tools',view:'products',tool:'filter',label:'商品筛选'},
 '打开变化图表':{action:'tools',view:'history',tool:'changes',label:'变化图表'},'查看明星与活动':{action:'tools',view:'research',tool:'artists',label:'明星与活动'},
 '查看活动与生日':{action:'tools',view:'research',tool:'calendar',label:'活动与生日'},
 '查看新星观察':{action:'tools',view:'research',tool:'heat',label:'新星观察'},'查看热点日历':{action:'tools',view:'research',tool:'calendar',label:'热点日历'},
 '返回工作台':{action:'mode',view:'warehouse',tool:'',label:'Agent 工作台'},
};
export function workspaceCommand(message){
 if(typeof message!=='string')return null;
 const normalized=message.trim().replace(/[。！!？?]+$/u,'').replace(/^(请|帮我)/u,'').trim();
 return Object.prototype.hasOwnProperty.call(COMMANDS,normalized)?{...COMMANDS[normalized]}:null;
}
export function salesDistribution(groups){
 const bands=[{label:'0 件',min:0,max:0},{label:'1–10 件',min:1,max:10},{label:'11–100 件',min:11,max:100},{label:'101–1000 件',min:101,max:1000},{label:'1000+ 件',min:1001,max:Infinity}];
 return {bands:bands.map(band=>({...band,count:groups.filter(group=>Number.isInteger(group.highestSales)&&group.highestSales>=band.min&&group.highestSales<=band.max).length})),unknown:groups.filter(group=>!Number.isInteger(group.highestSales)||group.highestSales<0).length};
}
export function comparisonGroups(groups,ids){
 const allowed=new Set(ids);return groups.filter(group=>allowed.has(group.id)).slice(0,4);
}
