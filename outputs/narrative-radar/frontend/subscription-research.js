'use strict';
const personalDesk={preview:null,result:null,running:false,question:'',serial:0};
const feedKind=k=>k==='feed_description_or_summary'?'RSS摘要':'RSS文字 · 完整性未核验';
function personalWindowLabel(value){return value?.window_basis==='new_publication_after_first_successful_baseline_observed_in_window'?'订阅后新发布':value?.window_basis==='explicit_saved_library_selection_not_subscription_updates'?'主动选择的已存材料':'首次收录或正文修订（已存旧口径）'}
function personalWindowNote(value){return value?.window_basis==='new_publication_after_first_successful_baseline_observed_in_window'?'按订阅基线后新发布内容的首次收录时间筛选。历史导入、旧文补录、已有内容修订和时间待核不自动纳入。':value?.window_basis==='explicit_saved_library_selection_not_subscription_updates'?'这是主动选择的已存材料，可包含历史内容；不计为本期订阅更新。':'按首次收录或正文版本更新选择的已存旧口径；保留原范围，不改成新发布记录。'}
function personalResearchPanel(){
  const p=personalDesk.preview,result=personalDesk.result,a=result?.answer;
  return `<section class="surface personal-research"><div class="section-title"><div><div class="eyebrow">MY SOURCES / HARNESS</div><h2>我的信源研究简报</h2></div><span class="chip">个人资料池</span></div><p class="small muted">先预览订阅后新发布的资料，再由研究助手综述。首次导入的历史内容仍可在信源中阅读、摘录和收藏。选中条目的已采文字会发往你的DeepSeek官方接口；不会自动读取外链、图片或音频。</p><div class="actions"><button data-personal-preview="daily">预览日报资料</button><button data-personal-preview="weekly">预览周报资料</button><button class="subtle" data-personal-restore="daily">打开上次日报</button><button class="subtle" data-personal-restore="weekly">打开上次周报</button></div>${p?`<div class="scope-note"><p>${p.historical_saved_scope?'已保存的固定范围 · ':''}${p.cadence==='daily'?'本日':'最近七个自然日'}${personalWindowLabel(p)} ${p.window_item_count} 条，选中 ${p.items.length} 条 / ${p.selected_body_characters.toLocaleString()} 个文字字符；未选 ${p.omitted_item_count} 条。</p><p class="small muted">${personalWindowNote(p)}</p><p class="small muted">收录窗口 ${fmt(p.window_start)} — ${fmt(p.as_of)}。其中 ${p.items.filter(i=>i.publication_time_known&&!i.publication_window_member).length} 条原文发表于窗口之外，${p.items.filter(i=>!i.publication_time_known).length} 条发表时间未知。旧文新收录不等于今日新发生。</p>${p.item_choices?.length?`<div class="personal-items">${p.item_choices.map(i=>`<div class="personal-choice"><label><input type="checkbox" data-personal-select="${esc(i.item_id)}" ${p.items.some(x=>x.item_id===i.item_id)?'checked':''}><span><b>${esc(i.title)}</b><small>${esc(i.source_name)} · ${feedKind(i.body_kind)}${i.podcast_media_present?' · 播客介绍，未取得逐字稿':''}</small><small>发表 ${fmt(i.published_at)} · 文字采集 ${fmt(i.captured_at)}${i.change_kind==='revised_existing_item'?' · 已有条目新版本':''}</small></span></label>${p.items.some(x=>x.item_id===i.item_id)?`<button class="subtle" data-personal-document="${esc(i.item_id)}" data-version="${esc(i.version_id)}">核对已采文字</button>`:''}</div>`).join('')}</div>`:'<div class="empty">本期没有符合当前范围的资料。首次历史内容、旧文补录、已有内容修订和时间待核不会自动算作新增更新。</div>'}${p.choices_truncated?'<p class="small muted">选项仅展示最新100条；可分次缩小来源或资料范围。本期全部条目并未被自动综述。</p>':''}<details><summary>信源检查与覆盖</summary>${p.coverage.length?p.coverage.map(s=>`<p class="small">${esc(s.name)} · ${esc(statusText(s.status))} · ${s.checked_in_window?'本期已检查':'本期尚未检查'} · ${s.active?'启用':'暂停'}<br><span class="muted">上次检查 ${fmt(s.last_checked_at)}；读取成功不代表完整历史，失败也不代表没有讨论。</span></p>`).join(''):'<p class="small muted">尚无个人订阅信源。</p>'}</details><form id="personal-generate-form"><label for="personal-question">这次特别关切的问题（可留空）</label><input id="personal-question" maxlength="1000" value="${esc(personalDesk.question)}" placeholder="例如：这些资料提出了哪些尚待验证的判断？"><div class="actions"><button class="primary" ${p.can_generate&&!personalDesk.running?'':'disabled'}>${personalDesk.running?'Harness正在综述…':'用Harness生成所选资料综述'}</button></div></form><p class="small muted">每轮最多12条、10万字符；较多资料可明确分次选择。${p.can_generate?'':'当前资料为空或超过本轮文字上限，尚未调用模型。'}</p></div>`:'<p class="muted">预览只读取本机资料，不调用模型。</p>'}<div id="personal-answer">${personalDesk.running?'<p role="status" class="notice">实际Harness任务正在查阅选中的订阅文字，完成后展示引用。</p>':''}${a?personalAnswerHtml(a):''}</div>${a?'<div class="actions"><button id="download-personal-brief">下载本次研究简报</button></div>':''}</section>`;
}
function personalAnswerHtml(a){const review=a.development_review;return `${review?`<div class="scope-note"><span class="chip warm">Codex开发复核 · 非独立金标准</span><p class="small">本次展示单独复核后的综述，原模型结果保留。</p><details><summary>查看本次修改理由</summary><ul>${review.corrections.map(c=>`<li>${esc(c)}</li>`).join('')}</ul><p class="small muted">${esc(review.reviewer)} · ${fmt(review.reviewed_at)}</p></details></div>`:''}<div class="notice">本次为模型检索综述。引用已按所选RSS文字核对，语义与事实仍需复核。</div><p class="small muted">${personalWindowNote(a)}</p><p class="small muted">固定资料截止 ${fmt(a.as_of)} · ${a.selected_items.length} 条 · 未选 ${a.omitted_item_count} 条；个人资料不属于市场指标分母。</p>${a.sections.map(s=>`<article class="brief-item"><h3>${esc(s.heading)}</h3><p>${esc(s.summary)}</p><details><summary>核对原文与内容类型</summary>${s.evidence.map(c=>`<p><b>${esc(c.source_name)} · ${esc(c.title)}</b><br><span class="small muted">${feedKind(c.body_kind)} · 发表 ${fmt(c.published_at)} · 采集 ${fmt(c.captured_at)}</span></p><blockquote>${esc(c.quote)}</blockquote>${link(c.url)}`).join('')}</details></article>`).join('')}${a.next_questions.length?`<h3 style="margin-top:22px">继续核验的问题</h3>${a.next_questions.map(q=>`<details><summary>${esc(q.question)}</summary>${q.evidence.map(c=>`<blockquote>${esc(c.quote)}</blockquote><span class="small muted">${esc(c.source_name)} · ${feedKind(c.body_kind)}</span>`).join('')}</details>`).join('')}`:''}`}
async function previewPersonal(cadence,itemIds){
  const serial=++personalDesk.serial;personalDesk.result=null;
  const p=await api('/api/subscriptions/brief-preview',{cadence,...(itemIds===undefined?{}:{item_ids:itemIds})});
  if(serial!==personalDesk.serial)return;personalDesk.preview=p;
  const saved=await api('/api/subscriptions/brief-result',{snapshot_id:p.snapshot_id});
  if(serial!==personalDesk.serial)return;if(saved.answer)personalDesk.result=saved;
  if(page==='subscriptions')render();
}
function bindPersonalResearch(){
  if(page!=='subscriptions')return;
  if($('personal-question'))$('personal-question').oninput=e=>{personalDesk.question=e.target.value};
  document.querySelectorAll('[data-personal-select]').forEach(c=>c.onchange=guarded(async()=>{
    const ids=[...document.querySelectorAll('[data-personal-select]:checked')].map(x=>x.dataset.personalSelect);
    if(ids.length>12){c.checked=false;throw Error('一轮最多选择12条，请明确分次综述。')}
    await previewPersonal(personalDesk.preview.cadence,ids);
  }));
  if($('personal-generate-form'))$('personal-generate-form').onsubmit=guarded(async e=>{
    e.preventDefault();if(personalDesk.running)throw Error('当前任务尚未完成。');
    const p=personalDesk.preview;if(!p?.can_generate)throw Error('请先选择可生成的资料范围。');
    personalDesk.running=true;personalDesk.result=null;render();let job;
    try{job=await api('/api/subscriptions/brief-run',{snapshot_id:p.snapshot_id,question:personalDesk.question||null})}
    catch(e){personalDesk.running=false;render();throw e}
    const poll=async()=>{try{
      const r=await api('/api/subscriptions/brief-job',{job_id:job.job_id});
      if(r.status==='running'){setTimeout(poll,1500);return}
      personalDesk.running=false;
      if(r.snapshot_id!==personalDesk.preview?.snapshot_id){notice('本次结果保留在原资料范围，当前预览已变化。');if(page==='subscriptions')render();return}
      if(r.status!=='completed'){if(page==='subscriptions')render();notice('本次综述未通过生成或引用检查，原记录已保留，可核对后手动重试。',true);return}
      personalDesk.result=r;if(page==='subscriptions')render();
    }catch(e){personalDesk.running=false;if(page==='subscriptions')render();notice('任务状态暂未读取，未自动重新调用模型。',true)}};
    setTimeout(poll,1500);
  });
  if($('download-personal-brief'))$('download-personal-brief').onclick=()=>{const u=URL.createObjectURL(new Blob([personalDesk.result.download_text],{type:'text/plain;charset=utf-8'})),a=document.createElement('a');a.href=u;a.download='个人订阅研究简报.txt';a.click();URL.revokeObjectURL(u)};
}
document.addEventListener('click',guarded(async e=>{
  const restore=e.target.closest('[data-personal-restore]');if(restore){const saved=await api('/api/subscriptions/brief-latest',{cadence:restore.dataset.personalRestore});if(!saved.answer){notice('尚无已保存的这类研究简报。');return}personalDesk.serial++;personalDesk.preview=saved.preview;personalDesk.result=saved;if(page==='subscriptions')render();return}
  const preview=e.target.closest('[data-personal-preview]');if(preview){await previewPersonal(preview.dataset.personalPreview);return}
  const d=e.target.closest('[data-personal-document]');if(d){const doc=await api('/api/subscriptions/brief-document',{snapshot_id:personalDesk.preview.snapshot_id,item_id:d.dataset.personalDocument,version_id:d.dataset.version});modal(doc.title,`<p class="small muted">${esc(doc.source_name)} · ${feedKind(doc.body_kind)}<br>发表 ${fmt(doc.published_at)} · 文字采集 ${fmt(doc.captured_at)}</p><p class="notice">仅核对保存的RSS文字；文章全文、音频与编辑历史未认证。</p><div class="original">${esc(doc.body)}</div>${link(doc.url)}`)}
}));
