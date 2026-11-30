'use strict';

const sectorColumns = {
  open: false, initialized: false, loading: '', error: '', message: '', dayDefault: '',
  draft: {sector_id: '', day: '', query: ''}, profiles: [], reports: [], reportId: '',
  article: null, document: null, articleError: '', articleLoading: false, articleSerial: 0,
};
const sectorColumnAPI = '/api/sector-news/columns/';

function sectorColumnDate(day) {
  return typeof day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : '';
}

function sectorColumnPublication(item) {
  const time = sectorNewsDay(item.published_at) ? sectorNewsClock(item.published_at) : '';
  return time ? `${time}（北京时间）` : sectorColumnDate(item.published_date) || '发布日期待核';
}

function sectorColumnArticleMetadata(item) {
  const publicationBasis = item.publication_basis === 'subscription_reported_timestamp' ? ' · 订阅源标注时间' : '';
  return `${item.source_name || '来源待核'} · ${sectorColumnPublication(item)}${publicationBasis}`;
}

function sectorColumnBasis(report) {
  return report.basis === 'archived_brief' ? '在线日报存档' : '已存材料摘读';
}

function sectorColumnEdition(report) {
  return sectorNewsDay(report.generated_at) ? `生成于 ${sectorNewsClock(report.generated_at)}（北京时间）` : '';
}

function sectorColumnGaps(coverage) {
  return [
    coverage.omitted > 0 ? `${coverage.omitted} 条候选材料未收录` : '',
    coverage.errors > 0 ? `${coverage.errors} 条材料读取失败` : '',
    coverage.index_omissions > 0 ? `${coverage.index_omissions} 条索引记录未读取` : '',
    coverage.index_pending > 0 ? `${coverage.index_pending} 批材料待同步` : '',
  ].filter(Boolean).join(' · ');
}

function sectorColumnProfile(profile) {
  return [profile.label, ...(profile.etf_tickers || [])].filter(Boolean).join(' · ');
}

function sectorColumnReport() {
  return sectorColumns.reports.find(report => report.id === sectorColumns.reportId);
}

function sectorColumnFilters() {
  const {draft, profiles, loading} = sectorColumns;
  return `<form id="sector-column-filters" class="sector-column-filters"><fieldset ${loading ? 'disabled' : ''}>
    <label>ETF板块<select name="sector_id"><option value="">全部板块</option>${profiles.map(profile => `<option value="${esc(profile.sector_id)}" ${draft.sector_id === profile.sector_id ? 'selected' : ''}>${esc(sectorColumnProfile(profile))}</option>`).join('')}</select></label>
    <label>日期<input name="day" type="date" value="${esc(draft.day)}" ${sectorColumns.dayDefault ? `max="${esc(sectorColumns.dayDefault)}"` : ''}></label>
    <label>关键词或ETF代码<input name="query" type="search" maxlength="120" value="${esc(draft.query)}" placeholder="例如：半导体 或 159995"></label>
    <div class="sector-column-filter-actions"><button type="submit" class="primary">检索日报</button><button type="button" data-sector-column-build ${draft.sector_id && draft.day ? '' : 'disabled'}>生成日报</button></div>
  </fieldset></form>`;
}

function sectorColumnList() {
  return `<nav class="sector-column-list" aria-label="栏目日报列表">${sectorColumns.reports.map(report => `
    <button type="button" class="discovery-news-list-item ${sectorColumns.reportId === report.id ? 'is-selected' : ''}" aria-current="${sectorColumns.reportId === report.id}" data-sector-column-report="${esc(report.id)}">
      <strong>${esc(report.title)}</strong><small>${esc(report.day)} · ${esc(sectorColumnBasis(report))} · ${report.items.length} 条材料</small>${sectorColumnEdition(report) ? `<time>${esc(sectorColumnEdition(report))}</time>` : ''}
    </button>`).join('') || '<p class="discovery-news-list-empty">没有符合条件的日报。</p>'}</nav>`;
}

function sectorColumnArticleActions(item) {
  return `<div class="discovery-news-reader-actions">${sectorNewsSafeLink(item.url, '打开原文 ↗')}
    <button type="button" data-sector-column-save-article="${esc(item.id)}">收藏文章</button></div>`;
}

function sectorColumnItem(item) {
  const hasSummary = item.summary && !['verbatim_saved_text_excerpt', undefined].includes(item.summary_kind);
  return `<article class="sector-column-item"><h4><button type="button" data-sector-column-article="${esc(item.id)}">${esc(item.title)}</button></h4>
    <p class="small muted">${esc(sectorColumnArticleMetadata(item))}</p>
    ${hasSummary ? `<p class="sector-column-text"><span class="small muted">${item.summary_kind === 'machine_source_summary' ? 'AI综述' : '来源综述'}</span><br>${esc(item.summary)}</p>` : ''}
    ${item.excerpt ? `<blockquote class="sector-column-excerpt" aria-label="原文摘读">${esc(item.excerpt)}</blockquote>` : ''}
    ${sectorColumnArticleActions(item)}</article>`;
}

function sectorColumnArticle() {
  const {article, document, articleLoading, articleError} = sectorColumns;
  const item = document || article;
  return `<article><button type="button" class="sector-column-back" data-sector-column-back>‹ 返回本期日报</button>
    <h2 tabindex="-1" id="sector-column-reading-title">${esc(item.title)}</h2>
    <p class="small muted">${esc(sectorColumnArticleMetadata(item))}</p>
    ${sectorColumnArticleActions(item)}
    ${articleLoading ? '<p role="status">正在读取已存原文…</p>' : ''}
    ${articleError ? `<p class="sector-news-error" role="alert">${esc(articleError)}</p><button type="button" data-sector-column-article="${esc(item.id)}">重试读取原文</button>` : ''}
    ${document ? `<p class="small muted">${document.body_complete === true ? '已保存正文' : '已保存文字 · 完整性待核'}${sectorNewsDay(document.available_at) ? ' · 可得时间 '+esc(sectorNewsClock(document.available_at))+'（北京时间）' : ''}</p><div class="sector-column-text">${esc(document.body)}</div>` : ''}</article>`;
}

function sectorColumnReportReader(report) {
  const coverage = report.coverage || {};
  const gaps = sectorColumnGaps(coverage);
  const sections = Array.isArray(report.sections) && report.sections.some(section => section.items?.length) ? report.sections : [{title: '本期材料', items: report.items}];
  return `<article><h2 tabindex="-1" id="sector-column-reading-title">${esc(report.title)}</h2>
    <p class="small muted">${esc(report.day)} · ${esc(sectorColumnProfile(report))} · ${esc(sectorColumnBasis(report))}${sectorColumnEdition(report) ? `<br>${esc(sectorColumnEdition(report))}` : ''}</p>
    ${report.headline && report.headline !== report.title ? `<p class="discovery-news-reader-headline">${esc(report.headline)}</p>` : ''}
    ${report.overview ? `<p class="sector-column-text">${esc(report.overview)}</p>` : ''}
    ${report.basis === 'saved_material_extract' ? `<p class="small muted">按板块主题词和 ETF 代码匹配已存文字，优先收录标题命中的材料，并保留命中段落的原文摘读。${report.confirmed_source_scope ? '本期采用已确认的信源范围和检索词。' : ''}</p>` : ''}
    <div class="discovery-news-reader-actions"><button type="button" data-sector-column-save-report>收藏整期日报</button></div>
    ${coverage.source_run_status === 'partial' ? '<p class="small muted">本期部分来源采集未完成。</p>' : ''}
    ${gaps ? `<p class="small muted">${esc(gaps)}</p>` : ''}
    ${sections.filter(section => section.items?.length).map(section => `<section class="sector-column-section"><h3>${esc(section.title || '本期材料')}</h3>${section.items.map(sectorColumnItem).join('')}</section>`).join('')}</article>`;
}

function renderSectorColumnsWorkspace() {
  const {open, loading, error, message, initialized} = sectorColumns;
  const report = sectorColumnReport();
  return `<section id="sector-column-workspace" aria-label="ETF栏目日报" ${open ? '' : 'hidden inert'}>${open ? `
    ${sectorColumnFilters()}<div class="sector-column-help"><p class="small muted sector-column-hint">日期留空可检索历史。选定板块和日期后，可从工作台已存材料生成日报。</p><button type="button" data-sector-column-online>去ETF资讯使用在线检索</button></div>
    ${loading || message ? `<p class="small muted sector-column-status" role="status">${esc(loading || message)}</p>` : ''}
    ${error ? `<p class="sector-news-error" role="alert">${esc(error)}</p>` : ''}
    ${initialized ? `<div class="sector-column-reader-grid">${sectorColumnList()}<section class="discovery-news-reading sector-column-reading" aria-label="栏目日报阅读">${sectorColumns.article ? sectorColumnArticle() : report ? sectorColumnReportReader(report) : '<p class="small muted">可按板块、日期或关键词查找日报。</p>'}</section></div>` : ''}` : ''}</section>`;
}

function sectorColumnPaint(focus) {
  const host = $('sector-column-workspace');
  if (!host) return;
  const list = host.querySelector('.sector-column-list');
  const scroll = list?.scrollTop || 0;
  host.outerHTML = renderSectorColumnsWorkspace();
  const replacement = $('sector-column-workspace');
  const replacementList = replacement.querySelector('.sector-column-list');
  if (replacementList) replacementList.scrollTop = scroll;
  const existing = $('sector-column-existing-news');
  if (existing) existing.hidden = existing.inert = sectorColumns.open;
  const toggle = $('sector-column-toggle');
  if (toggle) {
    toggle.setAttribute('aria-expanded', String(sectorColumns.open));
    toggle.textContent = sectorColumns.open ? '返回ETF资讯' : '栏目日报';
  }
  if (focus && sectorColumns.open && !$('dialog')?.open && (typeof discoveryActiveMode !== 'function' || discoveryActiveMode() === 'etf')) replacement.querySelector(focus)?.focus();
  if (typeof discoverySizeWorkspace === 'function') discoverySizeWorkspace();
}

function sectorColumnClearArticle() {
  Object.assign(sectorColumns, {article: null, document: null, articleError: '', articleLoading: false});
  sectorColumns.articleSerial++;
}

function sectorColumnApplyResults(result, preferredId) {
  if (!Array.isArray(result.profiles) || !Array.isArray(result.reports) || result.reports.some(report => !report.id || !Array.isArray(report.items))) {
    throw Error('日报列表返回格式不完整，请重新检索。');
  }
  sectorColumns.profiles = result.profiles;
  sectorColumns.reports = result.reports;
  sectorColumns.dayDefault = sectorColumnDate(result.day_default);
  sectorColumns.reportId = result.reports.find(report => report.id === preferredId)?.id || result.reports[0]?.id || '';
  sectorColumns.initialized = true;
  sectorColumnClearArticle();
}

async function sectorColumnSearch(id) {
  if (sectorColumns.loading) return;
  if (id) {
    Object.assign(sectorColumns, {reports: [], reportId: '', initialized: false});
    sectorColumnClearArticle();
  }
  Object.assign(sectorColumns, {loading: '正在检索已存日报…', error: '', message: ''});
  sectorColumnPaint();
  try {
    const filter = {...sectorColumns.draft};
    if (id) filter.id = id;
    const result = await api(sectorColumnAPI+'search', filter);
    if (id && Array.isArray(result.reports) && !result.reports.some(report => report.id === id)) {
      sectorColumnApplyResults({...result, reports: []});
      sectorColumns.error = '该期日报版本暂不可读取。';
      return;
    }
    sectorColumnApplyResults(result, id || sectorColumns.reportId);
    sectorColumns.message = [
      result.errors > 0 ? `${result.errors} 期日报读取失败` : '',
      result.omitted_reports > 0 ? `还有 ${result.omitted_reports} 期，请缩小检索范围` : '',
    ].filter(Boolean).join(' · ');
  } catch (error) {
    sectorColumns.error = error.message || '日报检索暂未完成。';
  } finally {
    sectorColumns.loading = '';
    sectorColumnPaint(id ? '#sector-column-reading-title' : '[type="submit"]');
  }
}

async function sectorColumnBuild() {
  const {sector_id, day} = sectorColumns.draft;
  if (sectorColumns.loading || !sector_id || !day) return;
  Object.assign(sectorColumns, {loading: '正在从已存材料生成日报…', error: '', message: ''});
  sectorColumnPaint();
  try {
    const result = await api(sectorColumnAPI+'build', {sector_id, day});
    const report = result.report;
    if (report?.id && report.sector_id === sector_id && report.day === day && Array.isArray(report.items)) {
      sectorColumns.draft.query = '';
      const matchingReports = sectorColumns.reports.filter(row => row.sector_id === sector_id && row.day === day && row.id !== report.id);
      sectorColumnApplyResults({profiles: sectorColumns.profiles, reports: [report, ...matchingReports], day_default: sectorColumns.dayDefault}, report.id);
      sectorColumns.message = '已打开本期日报。';
    } else if (report === null) {
      sectorColumns.message = ['这一天暂无可收录的已存材料。', sectorColumnGaps(result.coverage || {})].filter(Boolean).join(' ');
    } else {
      throw Error('日报范围与请求不一致，请重新检索。');
    }
  } catch (error) {
    sectorColumns.error = error.message || '生成日报暂未完成。';
  } finally {
    sectorColumns.loading = '';
    sectorColumnPaint(sectorColumnReport() ? '#sector-column-reading-title' : '[data-sector-column-build]');
  }
}

async function sectorColumnRead(item) {
  const serial = ++sectorColumns.articleSerial;
  Object.assign(sectorColumns, {article: item, document: null, articleLoading: true, articleError: ''});
  sectorColumnPaint('#sector-column-reading-title');
  try {
    const {document} = await api(sectorColumnAPI+'document', {id: item.id});
    if (serial !== sectorColumns.articleSerial) return;
    if (document?.id !== item.id || typeof document.body !== 'string') throw Error('原文版本与栏目材料不一致。');
    sectorColumns.document = document;
  } catch (error) {
    if (serial === sectorColumns.articleSerial) sectorColumns.articleError = error.message || '已存原文暂不可读取。';
  } finally {
    if (serial === sectorColumns.articleSerial) {
      sectorColumns.articleLoading = false;
      sectorColumnPaint('#sector-column-reading-title');
    }
  }
}

function sectorColumnReferenceButtons(references, articleId = '') {
  if (!Array.isArray(references)) return '';
  const seen = new Set();
  const rows = references.filter(ref => {
    if (!ref?.id || !ref?.sector_id || !sectorColumnDate(ref.day) || seen.has(ref.id)) return false;
    seen.add(ref.id);
    return true;
  });
  if (!rows.length) return '';
  return `<div class="sector-column-references actions">${rows.map((ref, index) => {
    const attrs = `data-sector-column-reference="${esc(ref.id)}" data-sector-column-sector="${esc(ref.sector_id)}" data-sector-column-day="${esc(ref.day)}"`;
    const article = index === 0 && articleId ? `<button type="button" ${attrs} data-sector-column-article-reference="${esc(articleId)}">查看已存原文</button>` : '';
    return `${article}<button type="button" ${attrs}>查看栏目日报 · ${esc(ref.title || ref.day)}</button>`;
  }).join('')}</div>`;
}

async function sectorColumnOpenReference(button) {
  if (sectorColumns.loading) return;
  const {sectorColumnReference, sectorColumnSector, sectorColumnDay, sectorColumnArticleReference} = button.dataset;
  if ($('dialog')?.open) $('dialog').close();
  if (page !== 'subscriptions') await navigateWorkspacePage('subscriptions');
  if (page !== 'subscriptions') return;
  discoverySetMode('etf');
  Object.assign(sectorColumns, {open: true, draft: {sector_id: sectorColumnSector, day: sectorColumnDay, query: ''}});
  await sectorColumnSearch(sectorColumnReference);
  const report = sectorColumnReport();
  const article = report?.id === sectorColumnReference && report.items.find(item => item.id === sectorColumnArticleReference);
  if (article && page === 'subscriptions' && sectorColumns.open) await sectorColumnRead(article);
}

function sectorColumnUpdateDraft(event) {
  const field = event.target;
  const form = field.closest?.('#sector-column-filters');
  if (!form || !Object.hasOwn(sectorColumns.draft, field.name)) return;
  sectorColumns.draft[field.name] = field.value;
  form.querySelector('[data-sector-column-build]').disabled = !(sectorColumns.draft.sector_id && sectorColumns.draft.day);
}

document.addEventListener('input', sectorColumnUpdateDraft);
document.addEventListener('change', sectorColumnUpdateDraft);
document.addEventListener('submit', guarded(async event => {
  if (event.target.id !== 'sector-column-filters') return;
  event.preventDefault();
  sectorColumns.draft.query = sectorColumns.draft.query.trim();
  await sectorColumnSearch();
}));
document.addEventListener('click', guarded(async event => {
  const target = event.target;
  const reference = target.closest?.('[data-sector-column-reference]');
  if (reference) return sectorColumnOpenReference(reference);
  const online = target.closest?.('[data-sector-column-online]');
  if (target.closest?.('#sector-column-toggle') || online) {
    sectorColumns.open = !online && !sectorColumns.open;
    sectorColumnPaint();
    if (sectorColumns.open && !sectorColumns.initialized) await sectorColumnSearch();
    if (online) {
      const toolbar = $('discovery-news-toolbar');
      const select = toolbar?.querySelector('[data-sector-select]');
      const sector = sectorColumns.draft.sector_id;
      if (select && select.value !== sector && Array.from(select.options).some(option => option.value === sector)) sectorNewsSelect(sector);
      ($('discovery-news-toolbar')?.querySelector('[data-sector-online-start]:enabled') || $('sector-column-toggle'))?.focus();
    }
    return;
  }
  if (!target.closest?.('#sector-column-workspace') || sectorColumns.loading) return;
  if (target.closest('[data-sector-column-build]')) return sectorColumnBuild();
  const selected = target.closest('[data-sector-column-report]');
  if (selected) {
    sectorColumns.reportId = selected.dataset.sectorColumnReport;
    sectorColumnClearArticle();
    sectorColumnPaint('#sector-column-reading-title');
    return;
  }
  if (target.closest('[data-sector-column-back]')) {
    sectorColumnClearArticle();
    sectorColumnPaint('#sector-column-reading-title');
    return;
  }
  const report = sectorColumnReport();
  if (!report) return;
  if (target.closest('[data-sector-column-save-report]')) return openKnowledgeSave({kind: 'sector_column', id: report.id}, report.title);
  const article = target.closest('[data-sector-column-article]');
  const save = target.closest('[data-sector-column-save-article]');
  const id = article?.dataset.sectorColumnArticle || save?.dataset.sectorColumnSaveArticle;
  const item = report.items.find(item => item.id === id);
  if (!item) return;
  if (save) return openKnowledgeSave({kind: 'sector_column_article', id}, item.title);
  return sectorColumnRead(item);
}));
