import React from 'react';
import {taskBrief,TASK_STATES} from './agent-task-model.js';
import './agent-task.css';

export function AgentTaskBrief({value,compact=false}){
 const brief=taskBrief(value);if(!brief)return null;
 const collapsed=compact&&brief.status==='completed',Container=collapsed?'details':'section';
 return <Container className={`agent-task-brief${collapsed?' agent-task-compact':''}`} aria-label="本次任务" data-task-state={brief.status}>
  {collapsed&&<summary>已核对数据 · 查看过程</summary>}
  <div className="agent-task-title"><strong>{brief.goal}</strong><span>{TASK_STATES[brief.status]}</span></div>
  {brief.owner&&<small className="agent-task-owner">{brief.owner}</small>}
  {brief.steps.length>0&&<ol className="agent-task-steps">{brief.steps.map((step,index)=><li key={`${index}:${step.label}`} data-step-state={step.status} aria-current={step.status==='running'?'step':undefined}><i aria-hidden="true"/>{step.label}<span className="agent-visually-hidden">：{TASK_STATES[step.status]}</span></li>)}</ol>}
 </Container>;
}
