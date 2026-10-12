import React from 'react';

export const STUDIO_VIEWS = [
 {id:'warehouse',label:'Agent 工作台',title:'说出目标，一起处理',description:'告诉我目标，我会拆成具体任务并跟进',icon:'spark',group:'dispatch'},
 {id:'portfolio',label:'店铺采集',title:'更新店铺数据',description:'采集商品和主图，管理每日计划与执行进度',icon:'layers',group:'catalog'},
 {id:'products',label:'商品库',title:'找到值得关注的商品',description:'图片选款、条件筛选与原卡档案',icon:'archive',group:'catalog'},
 {id:'history',label:'趋势追踪',title:'看清商品怎样变化',description:'每日变化、增长依据与预测验证',icon:'history',group:'catalog'},
 {id:'profit',label:'试品测算',title:'算清成本再试品',description:'候选商品、成本利润与试品记录',icon:'spark',group:'planning'},
 {id:'research',label:'情报日历',title:'提前准备选品方向',description:'活动与生日、人物关联与公开作品观察',icon:'calendar',group:'planning'},
];

const GROUP_LABELS={dispatch:'和 Agent 协作',catalog:'数据与采集',planning:'判断与筹备'};

const paths={
 dashboard:<><rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/></>,
 archive:<path d="M4 7h16v13H4zM3 3h18v4H3zM9 11h6"/>,
 spark:<path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z"/>,
 layers:<path d="m12 3 10 5-10 5L2 8l10-5ZM2 12l10 5 10-5M2 16l10 5 10-5"/>,
 grid:<><rect x="3" y="3" width="18" height="18" rx="3"/><path d="M3 9h18M9 9v12"/></>,
 history:<path d="M3 11a9 9 0 1 1 2 7M3 4v7h7M12 7v5l3 2"/>,
 star:<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z"/>,
 trend:<path d="m3 17 6-6 4 4 8-10M15 5h6v6"/>,
 calendar:<><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4M17 3v4M3 11h18M8 15h2M14 15h2"/></>,
 settings:<><path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/></>,
};

function StudioIcon({name}){return <svg className="studio-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]||paths.grid}</svg>;}

export function StudioPageHeading({view,children}){
 const page=STUDIO_VIEWS.find(item=>item.id===view)||STUDIO_VIEWS[0];
 return <div className="portfolio-page-heading studio-page-heading"><div className="studio-heading-copy"><h1>{page.label}</h1><p>{page.description}</p></div>{children}</div>;
}

export function StudioNavigation({id='pdd-workspace-views',view,onChange,onManage,onAdd}){
 const navigate=event=>{
  const keys=['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End'];
  if(!keys.includes(event.key))return;
  event.preventDefault();
  const buttons=Array.from(event.currentTarget.querySelectorAll('[role="tab"]'));
  const current=Math.max(0,buttons.indexOf(event.target));
  const next=event.key==='Home'?0:event.key==='End'?buttons.length-1:(current+(['ArrowUp','ArrowLeft'].includes(event.key)?-1:1)+buttons.length)%buttons.length;
  onChange(STUDIO_VIEWS[next].id);buttons[next]?.focus();
 };
 return <aside className="studio-sidebar" aria-label="竞品工作台">
  <a className="studio-skip" href="#studio-page-content">跳到页面内容</a>
  <div className="studio-brand"><span className="studio-brand-mark" aria-hidden="true"><StudioIcon name="spark"/></span><span><strong>Agent Studio</strong><small>你的选品搭档</small></span></div>
  <button type="button" className="studio-create" aria-label="添加竞品店铺" onClick={onAdd}><span aria-hidden="true">＋</span> 连接竞品店铺</button>
  <nav id={id} className="studio-navigation" role="tablist" aria-label="竞品记录视图" aria-orientation="vertical" onKeyDown={navigate}>
   {STUDIO_VIEWS.map((item,index)=><React.Fragment key={item.id}>
    {(index===0||STUDIO_VIEWS[index-1].group!==item.group)&&<span className="studio-nav-label" aria-hidden="true">{GROUP_LABELS[item.group]}</span>}
    <button type="button" role="tab" data-agent-mode={item.id} id={`pdd-workspace-views-tab-${item.id}`} aria-label={item.label} title={`${item.label} · ${item.description}`} aria-controls={`pdd-workspace-views-panel-${item.id}`} aria-selected={view===item.id} tabIndex={view===item.id?0:-1} onClick={()=>onChange(item.id)}><StudioIcon name={item.icon}/><span>{item.label}</span>{item.id==='warehouse'&&<small>主页</small>}</button>
   </React.Fragment>)}
  </nav>
  <div className="studio-sidebar-footer"><button type="button" aria-label="店铺与分类" title="交给 Agent 整理店铺与分类" onClick={onManage}><StudioIcon name="settings"/><span>店铺与分类</span><span aria-hidden="true">↗</span></button><div className="studio-local-badge"><i aria-hidden="true"/><span>本地工作台</span><small>PDD</small></div></div>
 </aside>;
}
