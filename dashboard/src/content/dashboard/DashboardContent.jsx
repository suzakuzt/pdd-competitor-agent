import React,{useState} from 'react';
import {TabPanel,SegmentedControl,useDataApp} from '../../data-app-public.jsx';
import {StudioNavigation,StudioPageHeading} from './StudioNavigation.jsx';
import {AgentSearch} from './AgentSearch.jsx';
import {AgentDailyBrief} from './AgentDailyBrief.jsx';
import {WorkspaceModuleGuide} from './WorkspaceModuleGuide.jsx';
import {resolveWorkspaceView,workspaceModuleGuide,WORKSPACE_TOOLS} from './agent-workspace-model.js';
import {ProductPool} from './ProductPool.jsx';
import {HistoryContent} from './HistoryContent.jsx';
import {NewArrivalsContent} from './NewArrivalsContent.jsx';
import {PortfolioContent} from './PortfolioContent.jsx';
import {ArtistResearchContent} from './ArtistResearchContent.jsx';
import {HeatWatchContent} from './HeatWatchContent.jsx';
import {MarketResearchContent} from './MarketResearchContent.jsx';
import {ProfitWorkbench} from './ProfitWorkbench.jsx';
import {ProductTables} from './ProductTables.jsx';
import {availableShops} from './portfolio-model.js';
import {ShopTargetList,ShopTargetEmpty} from './ShopIntake.jsx';
import {ShopLinkIntake as ShopIntake,ShopOnboardingControl} from './ShopOnboarding.jsx';
import {resolveIntakeSelection,mergeShopDirectory,selectionHref,readyShopTarget} from './shop-intake-model.js';
import {useShopDirectory} from './ShopDirectory.jsx';
import {CollectionControl} from './CollectionControls.jsx';
import {BatchCollectionControl} from './BatchCollectionControl.jsx';
import {WarehouseContent} from './WarehouseContent.jsx';
import './history-dashboard.css';
import './new-arrivals.css';
import './portfolio.css';
import './studio.css';
import './agent-workspace.css';
import './collection-workspace.css';
export function DashboardContent(){
 const {queries}=useDataApp(),directory=useShopDirectory(),selectionQueries=mergeShopDirectory(queries,directory.directory),shops=availableShops(selectionQueries);
 const [page,setPage]=useState(()=>{const params=new URLSearchParams(typeof window!=='undefined'?window.location.search:'');if(typeof window!=='undefined'&&/^#collection-control-shop_[0-9a-f]{24}$/.test(window.location.hash||''))return resolveWorkspaceView('portfolio','collection');return resolveWorkspaceView(params.get('pdd_view'),params.get('pdd_tool'));});
 const {view,tool}=page;
 const [requested,setRequested]=useState(()=>{const params=new URLSearchParams(typeof window!=='undefined'?window.location.search:'');return {shopId:params.get('pdd_shop')||'',targetId:params.get('pdd_target')||''};});
 const [drilldown,setDrilldown]=useState(null),[intakeOpen,setIntakeOpen]=useState(false),[historyExpanded,setHistoryExpanded]=useState(false);
 const [promptRequest,setPromptRequest]=useState(null),[insightsOpen,setInsightsOpen]=useState(false);
 const [collectionOpen,setCollectionOpen]=useState(()=>typeof window!=='undefined'&&/^#collection-control-shop_[0-9a-f]{24}$/.test(window.location.hash||'')),[collectionFocus,setCollectionFocus]=useState(false);
 const selection=resolveIntakeSelection(selectionQueries,requested,shops),{shopId,shop}=selection;
 const changeView=(value,nextTool='')=>{const nextPage=resolveWorkspaceView(value,nextTool);setPage(nextPage);if(typeof window!=='undefined'&&window.history?.replaceState){const next=new URL(window.location.href);next.searchParams.set('pdd_view',nextPage.view);if(nextPage.tool)next.searchParams.set('pdd_tool',nextPage.tool);else next.searchParams.delete('pdd_tool');if(nextPage.view!=='portfolio'||nextPage.tool!=='collection')next.hash='';window.history.replaceState(null,'',next.pathname+next.search+next.hash);}};
 const readyTarget=selection.canAnalyze?readyShopTarget(selectionQueries,shopId):null;
 const rememberSelection=value=>{setRequested(value);if(typeof window!=='undefined'&&window.history?.replaceState){const next=new URL(selectionHref(window.location.href,value),window.location.href);next.searchParams.set('pdd_view',view);if(tool)next.searchParams.set('pdd_tool',tool);else next.searchParams.delete('pdd_tool');if(/^#collection-control-shop_[0-9a-f]{24}$/.test(next.hash))next.hash='';window.history.replaceState(null,'',next.pathname+next.search+next.hash);}};
 const selectShop=value=>{rememberSelection({shopId:value,targetId:''});setDrilldown(null);setHistoryExpanded(false);setPromptRequest(null);};
 const selectTarget=targetId=>{rememberSelection({shopId:'',targetId});setDrilldown(null);setHistoryExpanded(false);setPromptRequest(null);};
 const openCollection=()=>{setCollectionOpen(true);setCollectionFocus(true);};
 const inspectTarget=targetId=>{selectTarget(targetId);changeView('portfolio','collection');openCollection();};
 const openHistory=targetId=>{rememberSelection({shopId:'',targetId});setDrilldown(null);changeView('history','changes');setHistoryExpanded(true);};
 const openCards=request=>{if(!shops.some(row=>row.shop_id===request.shop_id))return;rememberSelection({shopId:request.shop_id,targetId:''});setDrilldown({...request});changeView('products','filter');};
 const agentAction=command=>{
  if(command.shopId){
   if(!shops.some(row=>row.shop_id===command.shopId))return {message:'这家店铺目前无法打开，请让 Agent 重新核对店铺。'};
   selectShop(command.shopId);
  }
  if(command.action==='manage'){manageWithAgent();return {message:'已交给 Agent 整理店铺与分类。'};}
  else if(command.action==='add')setIntakeOpen(true);
  else if(command.action==='collection'){
   if(!selection.canAnalyze)return {message:'先选择一个已核实店铺，再打开该店采集控制。'};
   changeView('portfolio','collection');openCollection();return {message:`已打开 ${shop?.shop_name||shopId} 的采集控制，可查看状态并按目标执行。`};
  }else if(command.view){changeView(command.view,command.tool);}
  return {message:`已打开${command.label}。`};
 };
 const askAgent=(text,observationId,sourceLabel='',submit=false,targetShopId=shopId,trialRef)=>{changeView('warehouse');setPromptRequest({id:Date.now(),text,observationId,shopId:targetShopId,sourceLabel,submit,...(trialRef?{trialRef}:{})});if(typeof document!=='undefined')document.getElementById('pdd-agent-message')?.scrollIntoView({behavior:'smooth',block:'center'});};
 const manageWithAgent=()=>askAgent('列出所有店铺及分类，先让我选择要查看或管理哪家店铺，不要采集。',undefined,'店铺与分类',true);
 const publicMode=view==='research'&&tool!=='artists';
 const needsShop=!publicMode&&view!=='warehouse'&&!(view==='portfolio'&&tool==='collection');
 const targetState=selection.state==='deleted'?<div className="pdd-intake-empty" role="status"><h2>{selection.target?.display_name||'此店铺'} · 已删除</h2><p>历史数据保留，恢复后可继续查看与采集。</p><button type="button" onClick={()=>askAgent(`列出已删除店铺，我想恢复「${selection.target?.display_name||'此店铺'}」，先让我核对。`,undefined,'店铺恢复',true)}>让 Agent 帮我恢复</button></div>:<ShopTargetEmpty key={selection.targetId||requested.shopId||'empty'} selection={selection} onAdd={()=>setIntakeOpen(true)} onChange={directory.refresh}/>;
 return <div className="pdd-workspace portfolio-workspace pdd-studio pdd-agent-studio" data-agent-view={view}>
  <StudioNavigation id="pdd-workspace-views" view={view} onChange={changeView} onManage={manageWithAgent} onAdd={()=>setIntakeOpen(true)}/>
  <div className="studio-content" id="studio-page-content" tabIndex={-1}>
  <StudioPageHeading view={view}/>
  {directory.error&&<div className="pdd-directory-notice" role="status">{directory.error}<button type="button" onClick={directory.refresh}>刷新店铺列表</button></div>}
  {(view==='warehouse'||view==='portfolio')&&(directory.directory?.onboardings||[]).filter(job=>['queued','running'].includes(job.status)).map(job=><div key={job.id} className="pdd-directory-notice" role="status"><span>{job.shop_name||'新店铺'} · {job.collection_job_id?'采集中':'识别中'}</span><button type="button" onClick={()=>inspectTarget(job.target_id)}>查看进度</button></div>)}
  {/* Keep the single conversation mounted so navigation retains its receipts. Only the workbench displays it. */}
  <div className="agent-workbench-chat" hidden={view!=='warehouse'}>
   <AgentSearch mode="workspace" view="warehouse" active={view==='warehouse'} shopId={selection.canAnalyze?shopId:''} shopName={selection.canAnalyze?shop?.shop_name||shopId:''} selectedTarget={selection.target} onDrilldown={openCards} onAction={agentAction} promptRequest={promptRequest} captureNotice={readyTarget?'采集进度与异常处理在店铺采集。':''}/>
   <details className="agent-workbench-insights" open={insightsOpen} onToggle={event=>setInsightsOpen(event.currentTarget.open)}>
    <summary>查看今日观察简报</summary>
    {insightsOpen&&<AgentDailyBrief active={view==='warehouse'&&insightsOpen} onAsk={(message,observationId,targetShopId,trialRef)=>{if(targetShopId)selectShop(targetShopId);askAgent(message,observationId,'每日跟品',true,targetShopId||shopId,trialRef);}}/>}
   </details>
  </div>
  <TabPanel tabsId="pdd-workspace-views" tabId={view} active>
   {WORKSPACE_TOOLS[view]&&<div className="agent-role-tools"><SegmentedControl label="本模块工具" value={tool} options={WORKSPACE_TOOLS[view].map(item=>({value:item.id,label:item.label}))} onChange={value=>changeView(view,value)}/></div>}
   {view!=='warehouse'&&<WorkspaceModuleGuide view={view} tool={tool} canAnalyze={selection.canAnalyze} onAsk={request=>askAgent(selection.canAnalyze&&workspaceModuleGuide(view,tool)?.needsData?`查看「${shop?.shop_name||shopId}」：${request.text}`:request.text,undefined,request.sourceLabel)}/>}
   {view==='portfolio'&&tool==='collection'&&<div className="collection-workspace">
    <details className="collection-workspace-panel collection-workspace-batch">
     <summary><strong>批量采集与每日计划</strong><span>选择多家店铺 · 设置自动采集</span></summary>
     <div className="collection-workspace-panel-body"><BatchCollectionControl publishedRuns={queries.runs?.rows||[]}/></div>
    </details>
    <ShopTargetList managementTargets={selectionQueries.competitor_targets?.rows} categoryLabels={selectionQueries.shopCategories} shopVerification={directory.directory?.shop_verification} onVerified={directory.accept} selectedTargetId={selection.targetId} onSelectTarget={inspectTarget} onOpenHistory={openHistory} onManage={manageWithAgent}/>
    <details className="collection-workspace-panel collection-workspace-current" open={collectionOpen} onToggle={event=>setCollectionOpen(event.currentTarget.open)} ref={node=>{if(node&&collectionFocus){node.scrollIntoView({behavior:'smooth',block:'start'});node.querySelector('summary')?.focus({preventScroll:true});setCollectionFocus(false);}}}>
     <summary><strong>当前店铺 · {selection.target?.display_name||shop?.shop_name||'请选择店铺'}</strong><span>采集与进度</span></summary>
     <div className="collection-workspace-panel-body">{selection.canAnalyze?(readyTarget?<ShopOnboardingControl key={`ready:${readyTarget.onboarding.id}`} target={readyTarget} onChange={directory.refresh}/>:<CollectionControl key={`collection:${shopId}`} shopId={shopId} shopName={shop?.shop_name||shopId}/>):targetState}</div>
    </details>
   </div>}
   {view==='research'&&tool==='calendar'&&<MarketResearchContent onBack={()=>changeView('warehouse')}/>}
   {view==='research'&&tool==='heat'&&<HeatWatchContent/>}
   {needsShop&&!selection.canAnalyze&&targetState}
   {selection.canAnalyze&&<>
   {view==='products'&&tool==='archive'&&<ProductTables managementTargets={selectionQueries.competitor_targets?.rows} key={`products:${shopId}`} shopId={shopId} onSelectShop={selectShop} onDrilldown={openCards} onOpenHistory={()=>{changeView('history','changes');setHistoryExpanded(true);}}/>}
   {view==='products'&&tool==='filter'&&<ProductPool key={shopId} shopId={shopId} drilldown={drilldown}/>}
   {view==='profit'&&<ProfitWorkbench key={`profit:${shopId}`} shopId={shopId} onDrilldown={openCards}/>}
   {view==='portfolio'&&tool==='compare'&&<PortfolioContent managementTargets={selectionQueries.competitor_targets?.rows} shopId={shopId} onSelectShop={selectShop} onDrilldown={openCards} onAddShop={()=>setIntakeOpen(true)} onSelectTarget={inspectTarget}/>}
   {view==='history'&&tool==='tracking'&&<WarehouseContent key={`tracking:${shopId}`} shopId={shopId}/>}
   {view==='history'&&tool==='changes'&&<><NewArrivalsContent key={`arrivals:${shopId}`} shopId={shopId}/><details className="pdd-arrivals-legacy" open={historyExpanded} onToggle={event=>setHistoryExpanded(event.currentTarget.open)}><summary><strong>{shop?.shop_name||'当前店铺'} · 完整历史比较</strong></summary><HistoryContent key={`history:${shopId}`} shopId={shopId}/></details></>}
   {view==='research'&&tool==='artists'&&<ArtistResearchContent key={`artists:${shopId}`} shopId={shopId} onDrilldown={openCards}/>}
   </>}
  </TabPanel>
  </div>
  <ShopIntake open={intakeOpen} onClose={()=>setIntakeOpen(false)} onChange={directory.refresh} onSelectTarget={targetId=>{inspectTarget(targetId);setIntakeOpen(false);}}/>
 </div>;
}
