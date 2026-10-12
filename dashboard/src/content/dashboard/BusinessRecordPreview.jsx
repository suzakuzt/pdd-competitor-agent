import React from 'react';
import {readableText} from './business-presentation.js';
import './business-record-preview.css';

export function BusinessRecordPreview({rows=[],limit=8}){
 return <div className="business-record-preview" data-reviewed-rows="true">
  {rows.length?<><table><thead><tr><th scope="col">名称</th><th scope="col">记录摘要</th></tr></thead><tbody>{rows.slice(0,limit).map((row,index)=><tr key={index}><th scope="row">{row.title||row.name||'名称未记录'}</th><td>{[row.sales_raw,row.price_raw,readableText(row.detail,'')].filter(Boolean).join(' · ')||'暂无补充信息'}</td></tr>)}</tbody></table>{rows.length>limit&&<small>展示前 {limit} 项，下载保留全部记录。</small>}</>:<p>当前范围暂无记录。</p>}
 </div>;
}
