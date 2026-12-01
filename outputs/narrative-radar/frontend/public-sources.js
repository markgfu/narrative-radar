/* Manual source reads only. No network requests on page load or render. */
'use strict';
const publicSourceStates=new Map();
const publicSourceChoices={reddit:['Reddit · Arctic Shift','stocks','子论坛（英文，如 stocks）'],hackernews:['Hacker News','',''],v2ex:['V2EX 中文社区','',''],polymarket:['Polymarket 市场背景','',''],rsshub:['RSSHub · GitHub 讨论','DIYgod/RSSHub','仓库（owner/repo）'],weixin_opencli:['微信公众号（OpenCLI）','','检索词（如：半导体设备）'],weibo_opencli:['微博（OpenCLI）','','检索词（如：半导体设备）'],xiaohongshu_opencli:['小红书（OpenCLI）','','检索词（如：半导体设备）'],xueqiu_opencli:['雪球（OpenCLI）','','证券代码（可留空取热帖，如 159995.SZ）'],twitter_opencli:['X / Twitter（OpenCLI）','','检索词（如：semiconductor equipment）'],zhihu_opencli:['知乎（OpenCLI）','','检索词（如：半导体设备）'],zsxq_opencli:['知识星球（OpenCLI）','','检索词或星球编号:检索词（如：半导体设备）']};
function publicSourceSafeLink(url,label='打开原文 ↗'){
  if(typeof url!=='string'||!url.trim())return '';
  const trimmed=url.trim();
  if(typeof URL==='function'){
    try{const parsed=new URL(trimmed);if(!['https:','http:'].includes(parsed.protocol)||parsed.username||parsed.password)return '';return `<a href="${esc(parsed.href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`}catch{return ''}
  }
  if(!/^https?:\/\/[^\s/@?#]+(?:[:/?#][^\s]*)?$/i.test(trimmed))return '';
  const authority=trimmed.replace(/^https?:\/\//i,'').split(/[/?#]/)[0];
  if(authority.includes('@'))return '';
  return `<a href="${esc(trimmed)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
}
function publicSourceState(id){if(!publicSourceStates.has(id))publicSourceStates.set(id,{provider:'reddit',parameter:'stocks',open:false,busy:false,history:null,error:'',receipt:null,request:null,document:null});return publicSourceStates.get(id);}
function publicSourceCurrent(id){return page==='tracking'&&trackingDesk.id===id;}
function publicSourceResult(run){
  if(!run)return '';
  const status={completed:'本轮读取完成',partial:'部分读取完成',failed:'读取未完成',integrity_error:'原件校验失败'}[run.status]||'待核对';
  return `<article class="insight-evidence"><b>${esc(publicSourceChoices[run.plan?.provider]?.[0]||'公开来源')} · ${status}</b><p class="small muted">${esc(run.finished_at||'时间待核')} · 保存 ${run.document_count===null?'未知':esc(run.document_count)} 份文字 · ${esc(run.market_count??0)} 个市场背景</p>${(run.failures||[]).map(f=>`<p role="status">${esc(f.message)}</p>`).join('')}<details><summary>查看本轮原文</summary>${(run.documents||[]).map((d,i)=>`<p><button type="button" data-public-source-document="${i}" data-public-source-run="${esc(run.id)}">${esc(d.title)}</button><span class="small muted"> ${esc(d.published_at||'发表时间待核')}</span></p>`).join('')}${(run.markets||[]).map(m=>`<p>${esc(m.question)}<br><small>结果 ${esc(typeof m.outcomes==='string'?m.outcomes:JSON.stringify(m.outcomes))} · 价格 ${esc(typeof m.outcomePrices==='string'?m.outcomePrices:JSON.stringify(m.outcomePrices))}（保留来源口径，不解释为作者情绪）</small></p>`).join('')}</details></article>`;
}
function publicSourcesPanel(v){
  if(v?.watch?.kind!=='topic')return '';
  const s=publicSourceState(v.watch.id),choice=publicSourceChoices[s.provider];
  return `<section class="surface insight-dashboard"><details data-public-source-details ${s.open?'open':''}><summary><b>补充叙事资料</b></summary><div class="insight-actions"><button type="button" data-public-source-shared ${s.busy?'disabled':''}>同步已有资料并匹配叙事</button></div>${s.shared?`<p class="small muted">共享资料：${esc(s.shared.material_versions??0)} 个原文版本 · ${esc(s.shared.observations??0)} 条出处记录 · 尚待同步 ${esc(s.shared.remaining_batches??0)} 批${s.shared.errors?.length?` · ${esc(s.shared.errors.length)} 批校验失败`:s.shared.status==='index_unavailable'?' · 共享索引暂不可用':''}。同步只读本地原件，不访问外网。</p>`:''}<p class="small muted">选择来源后手动读取，保存来源与正文，再按当前叙事关键词匹配。无付费接口或模型调用。Polymarket 单独保存为市场背景。</p><div class="insight-filters"><label>来源<select data-public-source-provider ${s.busy?'disabled':''}>${Object.entries(publicSourceChoices).map(([key,value])=>`<option value="${key}" ${s.provider===key?'selected':''}>${esc(value[0])}</option>`).join('')}</select></label>${choice[2]?`<label>${esc(choice[2])}<input data-public-source-parameter maxlength="150" value="${esc(s.parameter)}" ${s.busy?'disabled':''}></label>`:''}</div><div class="insight-actions"><button type="button" data-public-source-collect ${s.busy||s.history?.enabled===false?'disabled':''}>${s.busy?'正在读取…':'采集并匹配本条叙事'}</button><button type="button" data-public-source-history ${s.busy?'disabled':''}>查看已存采集记录</button></div>${s.error?`<p role="alert">${esc(s.error)}</p>`:''}${s.message?`<p role="status">${esc(s.message)}</p>`:''}${s.receipt?publicSourceResult(s.receipt):''}${s.document?`<article class="insight-evidence"><h3>${esc(s.document.title)}</h3><p class="small muted">已保存原文 · ${esc(s.document.source_kind)}${s.document.author?` · ${esc(s.document.author)}`:''}${s.document.published_at||s.document.published_date?` · ${esc(s.document.published_at||s.document.published_date)}`:''} · 未复核立场和情绪 ${publicSourceSafeLink(s.document.url)}</p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(s.document.body)}</pre></article>`:''}${s.history?`<details><summary>最近 ${s.history.runs.length} 次采集</summary>${s.history.runs.map(publicSourceResult).join('')||'<p>尚无本条叙事的采集记录。</p>'}</details>`:''}</details></section>`;
}
document.addEventListener('toggle',e=>{if(e.target.matches?.('[data-public-source-details]')&&trackingDesk.id)publicSourceState(trackingDesk.id).open=e.target.open;},true);
document.addEventListener('change',e=>{if(!trackingDesk.id)return;const s=publicSourceState(trackingDesk.id);if(s.busy)return;if(e.target.matches('[data-public-source-provider]')){if(!Object.hasOwn(publicSourceChoices,e.target.value))return;s.provider=e.target.value;s.parameter=publicSourceChoices[s.provider][1];s.request=null;render();}if(e.target.matches('[data-public-source-parameter]')){s.parameter=e.target.value;s.request=null;}});
document.addEventListener('input',e=>{if(e.target.matches('[data-public-source-parameter]')&&trackingDesk.id){const s=publicSourceState(trackingDesk.id);if(!s.busy){s.parameter=e.target.value;s.request=null;}}});
document.addEventListener('click',async e=>{
  const button=e.target.closest('[data-public-source-collect],[data-public-source-history],[data-public-source-document],[data-public-source-shared]');
  if(!button||!trackingDesk.id)return;
  const w=trackingWatch(),id=w?.id;if(w?.kind!=='topic')return;
  const s=publicSourceState(id);if(s.busy)return;s.busy=true;s.error='';s.message='';s.open=true;render();
  try{
    if(button.hasAttribute('data-public-source-shared')){
      s.shared=await api('/api/news-materials/sync',{});
      const scan=await api('/api/tracking/scan',{id,expected_revision:w.revision});
      s.message=`已复用保存的资料，当前叙事匹配 ${scan.evidence_count} 份材料；立场和情绪仍需按原文复核。`;
      if(publicSourceCurrent(id))await loadNarrativeTracking(id);
    }else if(button.hasAttribute('data-public-source-history')){s.history=await api('/api/tracking/public-sources/history',{id});}
    else if(button.hasAttribute('data-public-source-document')){
      const run=[s.receipt,...(s.history?.runs||[])].find(r=>r?.id===button.dataset.publicSourceRun),doc=run?.documents?.[Number(button.dataset.publicSourceDocument)];
      if(!doc)throw Error('材料列表已变化，请重新查看采集记录。');
      const result=await api('/api/tracking/public-sources/document',{id,run_id:run.id,doc_id:doc.doc_id});s.document=result.document;
    }else{
      const rawParam=String(s.parameter??''),trimmed=rawParam.trim(),isOpencli=s.provider.endsWith('_opencli');
      if(isOpencli){
        const hasControl=/[\u0000-\u001f\u007f]/.test(rawParam);
        const zsxqGroup=s.provider==='zsxq_opencli'?/^(\d+)[:：](.*)$/.exec(trimmed):null;
        const zsxqQuery=zsxqGroup?zsxqGroup[2].trim():trimmed;
        const invalidZsxq=Boolean(zsxqGroup)&&(!zsxqQuery||zsxqQuery.startsWith('-'));
        const invalidParam=hasControl||Array.from(trimmed).length>80||/[a-z][a-z0-9+.-]*:\/\//i.test(trimmed)||trimmed.startsWith('-')||invalidZsxq;
        if((s.provider!=='xueqiu_opencli'&&!trimmed)||invalidParam){
          s.error='请填写 1 至 80 字的检索词（不包含网址、选项前缀或控制字符）。';
          return;
        }
      }
      const paramToSend=isOpencli?trimmed:s.parameter;
      const key=JSON.stringify([id,w.revision,s.provider,paramToSend]);
      if(s.request?.key!==key)s.request={key,id:'ui-'+crypto.randomUUID()};
      const result=await api('/api/tracking/public-sources/collect',{id,expected_revision:w.revision,provider:s.provider,parameter:paramToSend,request_id:s.request.id});
      s.receipt=result.run;s.request=null;
      s.history=await api('/api/tracking/public-sources/history',{id});
      if(result.run.document_count>0){
        try{const scan=await api('/api/tracking/scan',{id,expected_revision:w.revision});s.message=`已保存 ${result.run.document_count} 份文字；当前叙事扫描共匹配 ${scan.evidence_count} 份材料（包含既有材料），可到原文与情绪面板复核。`;if(publicSourceCurrent(id))await loadNarrativeTracking(id);}
        catch(_){s.message='采集原文已保存，但观察定义可能已变化；请核对后手动扫描现有材料。';}
      }else s.message=result.run.market_count?'市场背景已保存，可展开本轮材料查看。':'本轮没有保存可供分析的文字，请查看读取状态。';
    }
  }catch(error){s.error=error.message||'本轮未完成，请查看已存记录后再操作。';}
  finally{s.busy=false;if(publicSourceCurrent(id))render();}
});
