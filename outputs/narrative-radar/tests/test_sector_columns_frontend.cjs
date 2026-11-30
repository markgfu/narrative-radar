const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = readFileSync(join(__dirname, '..', 'frontend', 'sector-columns.js'), 'utf8');
const scope = {sector_id: 'semiconductor', label: '半导体', etf_tickers: ['159995.SZ']};
const article = {id: 'article-1', title: '材料 <一>', source_name: '产业来源', published_date: '2026-11-13', url: 'https://example.test/story', excerpt: '已保存原文'};
const report = {...scope, id: 'report-1', day: '2026-11-13', generated_at: '2026-11-14T08:30:00+08:00', title: '半导体栏目日报', basis: 'saved_material_extract', items: [article]};
const result = {profiles: [scope], reports: [report], day_default: '2026-11-14'};

function fixture(handler) {
  const listeners = {};
  const calls = [];
  const saved = [];
  const context = vm.createContext({
    document: {addEventListener(type, fn) { listeners[type] = fn; }},
    page: 'subscriptions',
    $: () => null,
    esc: value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
    guarded: fn => fn,
    sectorNewsDay: value => value?.slice(0, 10),
    sectorNewsClock: value => value.slice(0, 16).replace('T', ' '),
    sectorNewsSafeLink: (url, label) => /^https?:/.test(url) ? `<a href="${url}">${label}</a>` : '',
    discoverySetMode: () => {},
    async api(path, args) {
      calls.push({path, args: JSON.parse(JSON.stringify(args))});
      return handler(path, args);
    },
    openKnowledgeSave: (selection, title) => saved.push({selection: JSON.parse(JSON.stringify(selection)), title}),
    report, article, result,
  });
  vm.runInContext(script, context);
  const run = expression => vm.runInContext(expression, context);
  const click = (selector, dataset = {}) => listeners.click({target: {
    closest: value => value === selector || value === '#sector-column-workspace' ? {dataset} : null,
  }});
  return {run, click, calls, saved};
}

test('opening and filtering the column search never generates a report', async () => {
  const f = fixture(() => result);
  await f.click('#sector-column-toggle');
  assert.deepEqual(f.calls, [{path: '/api/sector-news/columns/search', args: {sector_id: '', day: '', query: ''}}]);
  const html = f.run('renderSectorColumnsWorkspace()');
  assert.match(html, /半导体 · 159995\.SZ/);
  assert.match(html, /材料 &lt;一&gt;/);
  assert.match(html, /打开原文/);
  assert.match(html, /收藏整期日报/);
  assert.match(html, /name="day" type="date" value="" max="2026-11-14"/);
  assert.match(html, /生成于 2026-11-14 08:30（北京时间）/);
  await f.click('[data-sector-column-online]');
  assert.equal(f.calls.length, 1);
  assert.match(f.run('renderSectorColumnsWorkspace()'), /hidden inert/);
});

test('generation uses the explicit board and date, and no-match keeps earlier results available', async () => {
  const f = fixture(path => path.endsWith('/build') ? {report: null, coverage: {errors: 0, index_pending: 2, index_omissions: 1}} : {...result, errors: 1, omitted_reports: 2});
  await f.click('#sector-column-toggle');
  assert.match(f.run('renderSectorColumnsWorkspace()'), /1 期日报读取失败 · 还有 2 期/);
  await f.click('[data-sector-column-build]');
  assert.equal(f.calls.length, 1);
  f.run('Object.assign(sectorColumns.draft,{sector_id:"semiconductor",day:"2026-11-13",query:"过滤"})');
  await f.click('[data-sector-column-build]');
  assert.deepEqual(f.calls.at(-1), {path: '/api/sector-news/columns/build', args: {sector_id: 'semiconductor', day: '2026-11-13'}});
  assert.match(f.run('renderSectorColumnsWorkspace()'), /暂无可收录的已存材料/);
  assert.match(f.run('renderSectorColumnsWorkspace()'), /1 条索引记录未读取 · 2 批材料待同步/);
  assert.equal(f.run('sectorColumnReport().id'), 'report-1');
});

test('source body and knowledge save use the saved identifiers', async () => {
  const f = fixture(path => path.endsWith('/document') ? {document: {...article, body: '带 <原文> 的正文'}} : result);
  await f.click('#sector-column-toggle');
  await f.click('[data-sector-column-save-report]');
  await f.click('[data-sector-column-article]', {sectorColumnArticle: article.id});
  assert.match(f.run('renderSectorColumnsWorkspace()'), /带 &lt;原文&gt; 的正文/);
  assert.deepEqual(f.calls.at(-1), {path: '/api/sector-news/columns/document', args: {id: article.id}});
  await f.click('[data-sector-column-save-article]', {sectorColumnSaveArticle: article.id});
  assert.deepEqual(f.saved, [
    {selection: {kind: 'sector_column', id: report.id}, title: report.title},
    {selection: {kind: 'sector_column_article', id: article.id}, title: article.title},
  ]);
});

test('leaving an article while the source loads does not replace the current report', async () => {
  let resolve;
  const pending = new Promise(done => { resolve = done; });
  const f = fixture(path => path.endsWith('/document') ? pending : result);
  await f.click('#sector-column-toggle');
  const reading = f.click('[data-sector-column-article]', {sectorColumnArticle: article.id});
  await f.click('[data-sector-column-back]');
  resolve({document: {...article, body: '已离开的正文'}});
  await reading;
  assert.doesNotMatch(f.run('renderSectorColumnsWorkspace()'), /已离开的正文/);
});

test('consumer links request the exact report version and never open a different edition', async () => {
  const f = fixture(() => result);
  await f.click('[data-sector-column-reference]', {
    sectorColumnReference: 'missing-version', sectorColumnSector: scope.sector_id, sectorColumnDay: report.day,
  });
  assert.deepEqual(f.calls[0], {path: '/api/sector-news/columns/search', args: {id: 'missing-version', sector_id: scope.sector_id, day: report.day, query: ''}});
  assert.match(f.run('renderSectorColumnsWorkspace()'), /该期日报版本暂不可读取/);
  assert.doesNotMatch(f.run('renderSectorColumnsWorkspace()'), /半导体栏目日报/);
});

test('forecast context can open the exact saved article through its containing report', async () => {
  const f = fixture(path => path.endsWith('/document') ? {document: {...article, body: '从预测背景回读的原文'}} : result);
  await f.click('[data-sector-column-reference]', {
    sectorColumnReference: report.id, sectorColumnSector: scope.sector_id, sectorColumnDay: report.day,
    sectorColumnArticleReference: article.id,
  });
  assert.deepEqual(f.calls.map(call => call.path), ['/api/sector-news/columns/search', '/api/sector-news/columns/document']);
  assert.deepEqual(f.calls.at(-1).args, {id: article.id});
  assert.match(f.run('renderSectorColumnsWorkspace()'), /从预测背景回读的原文/);
});
