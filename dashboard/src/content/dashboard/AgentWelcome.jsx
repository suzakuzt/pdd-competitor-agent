import React from 'react';
import {ATTENTION_OPTIONS} from './agent-guidance-model.js';

export function AgentWelcome({advice,onSend,onRemember,busy=false,focus='',choosing=false}){
 return <div className="agent-welcome" aria-label="Agent 主动建议">
  <p>{choosing?'选品时，你更想先看哪个方向？选一次，我会记住你的关注。':advice.message}</p>
  {!choosing&&<div className="pdd-agent-suggestions agent-welcome-goals">{advice.actions.map(action=><button type="button" key={action.query} disabled={busy} onClick={()=>onSend(action.query)}>{action.label}</button>)}</div>}
  {(choosing||!focus)&&<details className="agent-attention" open={choosing||undefined}><summary>选品时，你更关注什么？</summary><div className="pdd-agent-suggestions">{ATTENTION_OPTIONS.map(option=><button type="button" key={option.id} disabled={busy} aria-pressed={focus===option.id} onClick={()=>onRemember(option.id)}>{option.label}</button>)}</div></details>}
  {focus&&!choosing&&<details className="agent-attention"><summary>我的关注：{advice.focusLabel}</summary><div className="pdd-agent-suggestions">{ATTENTION_OPTIONS.map(option=><button type="button" key={option.id} disabled={busy} aria-pressed={focus===option.id} onClick={()=>onRemember(option.id)}>{option.label}</button>)}</div><small>偏好保存在此浏览器，可随时更改。</small></details>}
 </div>;
}
