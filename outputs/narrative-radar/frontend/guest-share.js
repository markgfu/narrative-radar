/* Shared demo notice only. Authentication and quotas are enforced by the gateway.
 * This file deliberately does not replace fetch, product handlers, or storage. */
(() => {
 'use strict';
 const finiteCount=value=>Number.isSafeInteger(value)&&value>=0?value:null;
 function quotaView(status={}){
  const quota=status.quota&&typeof status.quota==='object'?status.quota:{};
  const session=finiteCount(status.session_remaining??quota.session_remaining);
  const shared=finiteCount(status.global_remaining??quota.global_remaining);
  const requests=finiteCount(status.model_requests_remaining??quota.model_requests_remaining);
  const tools=finiteCount(status.tool_requests_remaining??quota.tool_requests_remaining);
  return {session,shared,requests,tools,expiresAt:typeof status.expires_at==='string'?status.expires_at:null};
 }
 function quotaText(value){
  const parts=[];
  if(value.session!==null)parts.push(`本次访问任务余额 ${value.session} 次`);
  if(value.shared!==null)parts.push(`演示空间任务余额 ${value.shared} 次`);
  if(value.requests!==null)parts.push(`实际模型请求剩余 ${value.requests} 次`);
  if(value.tools!==null)parts.push(`网页工具请求剩余 ${value.tools} 次`);
  if(value.requests===0)parts.push('实际模型总额已用完，不能再调用模型；任务余额不代表仍可调用');
  else if(value.session===0||value.shared===0)parts.push('任务额度已用完，不能再启动模型任务');
  if(value.tools===0)parts.push('网页工具额度已用完，不能再调用网页搜索或读取工具');
  return parts.length?parts.join('；'):'DeepSeek 有额度，提交时由服务核验';
 }
 function expirationText(value){
  const date=Date.parse(value||'');
  return Number.isFinite(date)?new Date(date).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):null;
 }
 const helpers={quotaView,quotaText,expirationText};
 if(typeof module==='object'&&module.exports)module.exports=helpers;
 if(typeof window==='undefined'||typeof document==='undefined'||!window.guestShare)return;
 let host=null,timer=null,pending=false,closed=false;
 function paint(status,error=false){
  if(!host)return;
  const quotas=quotaView(status),summary=host.querySelector('[data-guest-quota]'),details=host.querySelector('[data-guest-detail]');
  const parts=[error?'暂未读出最新额度，提交时仍由服务核验。':quotaText(quotas)+'。'];
  const expiry=expirationText(quotas.expiresAt||window.guestShare.expires_at);
  if(expiry)parts.push(`分享截至 ${expiry}（北京时间）。`);
  parts.push('所有访客共用这一演示副本。一次复杂任务可能使用多次模型请求；额度耗尽后仍可浏览已保存内容。');
  summary.textContent=quotas.requests===0?'DeepSeek · 实际调用总额已用完':quotas.session!==null?`DeepSeek · 任务余额 ${quotas.session} 次 · 实际调用另计`:'DeepSeek 有额度';
  details.textContent=parts.join(' ');
 }
 function plan(){clearTimeout(timer);if(!closed&&!document.hidden)timer=setTimeout(refresh,60000)}
 async function refresh(){
  if(pending||closed||document.hidden)return;
  pending=true;
  try{
   const response=await window.fetch('/guest/status',{method:'GET',credentials:'same-origin',cache:'no-store'});
   if(!response.ok)throw Error('status unavailable');
   const value=await response.json();
   if(!value||typeof value!=='object'||Array.isArray(value))throw Error('invalid status');
   paint(value);
  }catch{paint({},true)}finally{pending=false;plan()}
 }
 function install(){
  const main=document.querySelector('main');if(!main)return;
  host=document.createElement('aside');host.id='guest-share-notice';host.className='guest-share-notice';
  host.setAttribute('aria-label','临时演示空间说明');
  host.innerHTML='<div class="guest-share-label"><span class="guest-share-dot" aria-hidden="true"></span><b>临时演示空间</b><span>操作仅影响演示副本</span></div><details class="guest-share-quotas"><summary data-guest-quota>DeepSeek 有额度</summary><p data-guest-detail></p></details>';
  main.prepend(host);paint(window.guestShare);void refresh();
 }
 document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(!document.hidden)void refresh()});
 window.addEventListener('pagehide',()=>{closed=true;clearTimeout(timer)});
 window.addEventListener('pageshow',()=>{if(closed){closed=false;void refresh()}});
 // A manual opener or gateway may emit this after a model task. Reading status
 // never starts a model request or changes any product action.
 window.addEventListener('guest-quota-changed',()=>void refresh());
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install,{once:true});else install();
})();
