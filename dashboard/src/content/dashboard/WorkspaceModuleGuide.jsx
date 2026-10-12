import React from 'react';
import {workspaceModuleGuide,workspaceTaskRequest} from './agent-workspace-model.js';
import './workspace-module-guide.css';

export function WorkspaceModuleGuide({view,tool,canAnalyze=false,onAsk}){
 const guide=workspaceModuleGuide(view,tool);
 if(!guide)return null;
 return <div className="workspace-module-guide" aria-label={`${guide.sourceLabel}分工`}>
  <p><span>{guide.input}</span><span aria-hidden="true">→</span><strong>{guide.output}</strong></p>
  <button className="pdd-reset" type="button" onClick={()=>{const request=workspaceTaskRequest(view,tool,canAnalyze);if(request)onAsk(request);}}>{guide.action}</button>
 </div>;
}
