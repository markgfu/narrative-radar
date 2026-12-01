'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createHash, webcrypto } = require('node:crypto');

const readFrontend = (name) => fs.readFileSync(path.join(__dirname, '../frontend', name), 'utf8');
const clone = (v) => JSON.parse(JSON.stringify(v));
const esc = (v) => String(v ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
const sha256 = (text) => createHash('sha256').update(text).digest('hex');

const ALL_OPENCLI_IDS = [
  'weixin_opencli',
  'weibo_opencli',
  'xiaohongshu_opencli',
  'xueqiu_opencli',
  'twitter_opencli',
  'zhihu_opencli',
  'zsxq_opencli',
];

const OPENCLI_ERROR_CODES = [
  'verified_empty',
  'opencli_unavailable',
  'opencli_browser_unavailable',
  'auth_required',
  'access_denied',
  'rate_limited',
  'timeout',
  'response_too_large',
  'schema_error',
  'opencli_error',
  'skipped_after_previous_refusal',
];

function heatPolicy() {
  return {
    schema_version: 'daily-social-heat-v1',
    rule: 'any_native_count_at_least',
    platforms: {
      xueqiu: { comments: 10, likes: 20, reposts: 10 },
      x: { comments: 10, likes: 100, reposts: 20 },
    },
    basis: 'user_confirmed_product_candidate_filter',
    cross_platform_combined: false,
    research_indicator: false,
    platform_hot_list: false,
  };
}

function setupSettingsWithOpencli() {
  return {
    sector_id: 'semiconductor',
    profile_hash: 'a'.repeat(64),
    settings_hash: null,
    revision: 0,
    configured: false,
    needs_confirmation: true,
    source_list_id: 'shared',
    source_lists: [
      {
        id: 'shared',
        revision: 1,
        name: '网页新闻',
        sources: [{ id: 'media', domain: 'news.example.com', label: '证券报', kind: 'media', language: 'mixed', enabled: true }],
      },
    ],
    queries: [
      { id: 'zh', text: '半导体', language: 'zh', category: 'sector', origin: 'generated', enabled: true },
      { id: 'en', text: 'semiconductor', language: 'en', category: 'sector', origin: 'generated', enabled: true },
    ],
    preview: { search_budget: 12 },
    collection_channels: {
      schema_version: 'sector-news-channels-v1',
      social_heat_policy: heatPolicy(),
      methods: [
        { id: 'authority', label: '证券报、公告与研报目录', status: 'ready', automatic: true, default_selected: true },
        { id: 'xueqiu', label: '雪球', status: 'configured', automatic: true, default_selected: true },
        { id: 'x', label: 'X', status: 'configured', automatic: true, default_selected: true },
        { id: 'weibo', label: '微博', status: 'browser_required', automatic: false, default_selected: false },
        { id: 'xiaohongshu', label: '小红书', status: 'browser_required', automatic: false, default_selected: false },
        { id: 'subscriptions', label: '公众号、播客、博客、Newsletter', status: 'saved_only', automatic: true, default_selected: true },
        { id: 'weixin_opencli', label: '微信公众号（OpenCLI）', status: 'available_not_tested', automatic: true, default_selected: true, description: '有界只读搜索与正文下载' },
        { id: 'weibo_opencli', label: '微博（OpenCLI）', status: 'available_not_tested', automatic: true, default_selected: false },
        { id: 'xiaohongshu_opencli', label: '小红书（OpenCLI）', status: 'available_not_tested', automatic: true, default_selected: false },
        { id: 'xueqiu_opencli', label: '雪球（OpenCLI）', status: 'available_not_tested', automatic: true, default_selected: false },
        { id: 'twitter_opencli', label: 'X / Twitter（OpenCLI）', status: 'opencli_browser_unavailable', automatic: true, default_selected: false },
        { id: 'zhihu_opencli', label: '知乎（OpenCLI）', status: 'opencli_unavailable', automatic: true, default_selected: false },
        { id: 'zsxq_opencli', label: '知识星球（OpenCLI）', status: 'available_not_tested', automatic: true, default_selected: false },
      ],
    },
    gaps: [],
  };
}

function createSetupFixture(handler) {
  const calls = [];
  const dialog = { open: false, close() { this.open = false; } };
  let html = '';
  const host = {};
  Object.defineProperties(host, {
    outerHTML: { get: () => html, set: (v) => { html = v; } },
    innerHTML: { get: () => html, set: (v) => { html = v; } },
  });
  const context = vm.createContext({
    console, Map, Set, Object, Number, JSON, Array, crypto: webcrypto, esc,
    sectorNewsDesk: { sectorId: 'semiconductor' },
    sectorNewsOnlineDesk: { attempts: new Map() },
    guarded: (fn) => fn,
    $: (id) => (id === 'dialog' ? dialog : id === 'sector-news-setup' && html.includes('id="sector-news-setup"') ? host : null),
    modal(_title, value) { html = value; dialog.open = true; },
    document: { addEventListener() {} },
    api: async (url, args) => {
      calls.push({ url, args: args && clone(args) });
      if (handler) return handler(url, args);
      if (url.includes('?')) return { settings: setupSettingsWithOpencli() };
      if (url.endsWith('/settings/save')) {
        const saved = setupSettingsWithOpencli();
        Object.assign(saved, { configured: true, needs_confirmation: false, revision: 1, settings_hash: 'b'.repeat(64), queries: clone(args.queries), method_ids: clone(args.method_ids) });
        return { settings: saved };
      }
      throw Error(url);
    },
  });
  vm.runInContext(readFrontend('sector-news-setup.js'), context);
  return {
    context,
    calls,
    get html() { return html; },
    code: (expr) => vm.runInContext(expr, context),
    method(id, checked) {
      context._id = id;
      context._checked = checked;
      vm.runInContext('sectorNewsSetupMutate({target:{dataset:{newsMethodId:_id},checked:_checked,closest:s=>s==="#sector-news-setup",matches:s=>s==="[data-news-method-id]"}})', context);
    },
  };
}

test('Group A: sector-news-setup groups all 7 OpenCLI channels, maps heat thresholds without fabricating weixin thresholds, and escapes XSS', async () => {
  const f = createSetupFixture();
  await f.code('sectorNewsSetupOpen("semiconductor")');

  assert.equal((f.html.match(/data-news-method-id=/g) || []).length, 13);
  assert.match(f.html, /OpenCLI 公众号与社交检索/);
  assert.match(f.html, /Chrome 扩展在线/);
  assert.match(f.html, /遇登录、验证码或限流立即停止本轮且不自动重试/);
  assert.match(f.html, /OpenCLI 守护进程或浏览器扩展未连接/);
  assert.match(f.html, /本机未检测到 OpenCLI/);

  // Only weixin_opencli is default_selected among OpenCLI methods
  for (const id of ALL_OPENCLI_IDS) {
    const inputTag = f.html.match(new RegExp(`<input[^>]*data-news-method-id="${id}"[^>]*>`))?.[0] || '';
    assert.ok(inputTag, `missing checkbox for ${id}`);
    if (id === 'weixin_opencli') assert.match(inputTag, /checked/);
    else assert.doesNotMatch(inputTag, /checked/);
  }

  // Uncheck legacy xueqiu & x, check xueqiu_opencli & twitter_opencli -> frozen heat thresholds must still show once per platform
  f.method('xueqiu', false);
  f.method('x', false);
  f.method('xueqiu_opencli', true);
  f.method('twitter_opencli', true);
  f.method('zhihu_opencli', true);
  f.method('zsxq_opencli', true);

  await f.code('sectorNewsSetupNext()');
  await f.code('sectorNewsSetupNext()');

  assert.match(f.html, /所选补充采集方式 · 7 项/);
  assert.match(f.html, /雪球<\/strong>：评论／回复 ≥ 10，或点赞 ≥ 20，或转发 ≥ 10/);
  assert.match(f.html, /X<\/strong>：评论／回复 ≥ 10，或点赞 ≥ 100，或转发 ≥ 20/);
  assert.equal((f.html.match(/<strong>雪球<\/strong>/g) || []).length, 1);
  assert.equal((f.html.match(/<strong>X<\/strong>/g) || []).length, 1);
  assert.match(f.html, /微信公众号（OpenCLI）最多选用2条检索词，最多读取3篇正文/);
  assert.match(f.html, /雪球（OpenCLI）按标的或热帖读取，最多15条/);
  assert.match(f.html, /知乎（OpenCLI）最多选用2条检索词，最多读取3篇详情/);
  assert.match(f.html, /知识星球（OpenCLI）最多选用2条检索词，最多读取3篇详情/);
  assert.equal(f.calls.filter((c) => /\/start/.test(c.url)).length, 0);

  // XSS check
  const xssSettings = setupSettingsWithOpencli();
  xssSettings.collection_channels.methods[6].label = '<script>alert(1)</script>';
  xssSettings.collection_channels.methods[6].description = '<img src=x onerror=bad()>';
  const xss = createSetupFixture(() => ({ settings: xssSettings }));
  await xss.code('sectorNewsSetupOpen("semiconductor")');
  assert.doesNotMatch(xss.html, /<script>|<img /);
  assert.match(xss.html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
});

test('Group B: collection-list renders 7 OpenCLI tabs, excludes weixin_opencli from heat, validates SHA-256 & heat_policy, and translates all 12 error codes', async () => {
  const jobId = 'sector-online-' + '1'.repeat(32);
  const runId = 'sector-run-' + '2'.repeat(32);
  const briefId = 'sector-brief-' + '3'.repeat(32);

  function opencliMaterial(id, methodId, extra = {}) {
    const body = `正文 ${id} <img src=x onerror=bad()> 内容`;
    return {
      id,
      method_id: methodId,
      title: `标题 ${id} <script>x</script>`,
      body,
      body_hash: sha256(body),
      raw_sha256: 'e'.repeat(64),
      url: `https://example.test/${id}`,
      source_name: '作者甲',
      published_at: '2026-10-19T09:20:00+08:00',
      edited_at: null,
      captured_at: '2026-10-19T10:00:00+08:00',
      available_at: '2026-10-19T10:01:00+08:00',
      publication_status: 'published_in_day',
      body_complete: false,
      ...extra,
    };
  }

  const collection = {
    day: '2026-10-19',
    sector_id: 'semiconductor',
    heat_policy: heatPolicy(),
    methods: ALL_OPENCLI_IDS.map((id, idx) => ({
      id,
      label: id,
      status: idx === 0 ? 'captured_bounded_supplement' : OPENCLI_ERROR_CODES[idx % OPENCLI_ERROR_CODES.length],
      source_receipts: [
        { source_id: `${id}.test`, status: OPENCLI_ERROR_CODES[idx % OPENCLI_ERROR_CODES.length], returned: 0, attempted: 1 },
      ],
    })),
    materials: [
      opencliMaterial('wx-1', 'weixin_opencli', { published_at: null, published_at_reported: '2小时前', publication_status: 'publication_pending', body: '', body_hash: sha256(''), search_excerpt: '检索摘要内容 <b>safe</b>' }),
      opencliMaterial('xq-1', 'xueqiu_opencli', {
        engagement: { comments: null, likes: 20, reposts: 0, views: 999 },
        heat_status: 'passed',
        heat_thresholds: heatPolicy().platforms.xueqiu,
        heat_captured_at: '2026-10-19T10:00:00+08:00',
      }),
      opencliMaterial('zh-1', 'zhihu_opencli', {
        url: 'javascript:alert(1)',
        engagement: { comments: 0, likes: null, reposts: null },
      }),
    ],
  };

  let html = '';
  const dialog = { open: false, close() { this.open = false; } };
  const host = {};
  Object.defineProperties(host, {
    outerHTML: { get: () => html, set: (v) => { html = v; } },
    innerHTML: { get: () => html, set: (v) => { html = v; } },
  });
  const context = vm.createContext({
    console, Map, Set, Date, Number, Object, JSON, Array, URL, TextEncoder, Uint8Array, crypto: webcrypto, esc,
    fmt: (v) => v, link: () => '', page: 'subscriptions', setTimeout, clearTimeout,
    $: (id) => (id === 'dialog' ? dialog : id === 'sector-news-channel-library' && html.includes('id="sector-news-channel-library"') ? host : null),
    modal(_t, v) { html = v; dialog.open = true; },
    document: { hidden: false, addEventListener() {} },
    guarded: (fn) => fn,
    api: async () => ({ collection }),
  });
  vm.runInContext(readFrontend('collection-list.js'), context);
  context.savedJob = { job_id: jobId, sector_id: 'semiconductor', status: 'completed', run_id: runId, brief_id: briefId, channel_collection: { available: true } };
  vm.runInContext('sectorNewsOnlineDesk.jobs.set(savedJob.job_id,{job:savedJob});sectorNewsOnlineDesk.activeBySector.set(savedJob.sector_id,savedJob.job_id);sectorNewsDesk.run={run_id:savedJob.run_id};', context);

  await vm.runInContext('sectorNewsChannelOpen(savedJob.job_id)', context);

  for (const id of ALL_OPENCLI_IDS) {
    assert.match(html, new RegExp(`data-sector-channel-filter="${id}"`), `missing filter tab for ${id}`);
  }
  assert.match(html, /微信公众号（OpenCLI）/);
  assert.match(html, /知识星球（OpenCLI）/);
  // weixin_opencli gets no heat badge; xueqiu_opencli & zhihu_opencli get heat panels (2 total)
  assert.equal((html.match(/class="news-channel-heat"/g) || []).length, 2);
  assert.match(html, /达到本轮互动门槛/);
  assert.match(html, /点赞 20 ≥ 20/);
  assert.match(html, /<dt>评论／回复<\/dt><dd>未取得<\/dd>/);
  assert.match(html, /<dt>转发<\/dt><dd>0<\/dd>/);
  // search_excerpt & published_at_reported rendered when body/published_at missing
  assert.match(html, /检索摘要（未取得正文）：检索摘要内容 &lt;b&gt;safe&lt;\/b&gt;/);
  assert.match(html, /<dt>接口原始报时<\/dt><dd>2小时前（精度或时区待核）<\/dd>/);
  // javascript: URL stripped & XSS escaped
  assert.doesNotMatch(html, /href="javascript:|<script>|<img /);

  // Check all 12 OpenCLI error/status codes translate to Chinese
  for (const code of ['ok', ...OPENCLI_ERROR_CODES, 'no_daily_discussion_passed_heat_and_date']) {
    const translated = context.sectorNewsChannelMethodStatus({ status: code });
    assert.ok(translated && translated !== code, `code ${code} must translate into Chinese, got ${translated}`);
  }

  // Tampered body must be refused
  const tampered = clone(collection);
  tampered.materials[1].body += '篡改';
  await assert.rejects(
    () => context.sectorNewsChannelValidate(tampered, context.savedJob),
    /哈希不一致/,
  );
});

test('Group C: public-sources registers 7 OpenCLI providers, keeps xueqiu_opencli input visible, validates non-xueqiu empty params, and guards missing URL global', async () => {
  const handlers = {};
  const calls = [];
  const context = vm.createContext({
    document: { addEventListener: (name, fn) => { handlers[name] = fn; } },
    Map, JSON, Array, Object,
    crypto: { randomUUID: () => 'uuid-opencli-1' },
    page: 'tracking',
    trackingDesk: { id: 'topic-1' },
    trackingWatch: () => ({ id: 'topic-1', kind: 'topic', revision: 3 }),
    render: () => {},
    loadNarrativeTracking: async () => {},
    esc,
    api: async (url, args) => {
      calls.push([url, args]);
      if (url.endsWith('/history')) return { runs: [], enabled: true };
      if (url.endsWith('/scan')) return { evidence_count: 1 };
      return { run: { id: 'run-opencli-1', plan: { provider: args.provider }, documents: [], markets: [], failures: [], document_count: 1, market_count: 0, status: 'completed' } };
    },
  });
  vm.runInContext(readFrontend('public-sources.js'), context);

  const choices = vm.runInContext('publicSourceChoices', context);
  for (const id of ALL_OPENCLI_IDS) {
    assert.ok(Object.hasOwn(choices, id), `missing choice ${id}`);
    assert.ok(choices[id][2], `choice[2] param prompt must be non-empty for ${id}`);
  }
  assert.equal(context.publicSourceState('topic-1').provider, 'reddit');

  // Switch to xueqiu_opencli -> input remains visible even with empty default parameter
  handlers.change({ target: { matches: (s) => s === '[data-public-source-provider]', value: 'xueqiu_opencli' } });
  let html = context.publicSourcesPanel({ watch: { id: 'topic-1', kind: 'topic' } });
  assert.match(html, /data-public-source-parameter/);
  assert.match(html, /证券代码（可留空取热帖/);

  // xueqiu_opencli allows empty param to collect hot posts
  await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
  assert.equal(calls[0][0], '/api/tracking/public-sources/collect');
  assert.equal(calls[0][1].provider, 'xueqiu_opencli');
  assert.equal(calls[0][1].parameter, '');
  assert.equal(calls[2][0], '/api/tracking/scan');

  // xueqiu_opencli with whitespace-only param ("   ") trims to "" in payload
  calls.length = 0;
  handlers.input({ target: { matches: (s) => s === '[data-public-source-parameter]', value: '   ' } });
  await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
  assert.equal(calls[0][0], '/api/tracking/public-sources/collect');
  assert.equal(calls[0][1].provider, 'xueqiu_opencli');
  assert.equal(calls[0][1].parameter, '');

  // Switch to weixin_opencli with empty parameter -> blocks client-side without calling API
  calls.length = 0;
  handlers.change({ target: { matches: (s) => s === '[data-public-source-provider]', value: 'weixin_opencli' } });
  await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
  assert.equal(calls.length, 0);
  html = context.publicSourcesPanel({ watch: { id: 'topic-1', kind: 'topic' } });
  assert.match(html, /请填写 1 至 80 字的检索词/);

  // Raw control characters ("\n半导体") must be blocked client-side before trimming
  calls.length = 0;
  handlers.input({ target: { matches: (s) => s === '[data-public-source-parameter]', value: '\n半导体' } });
  await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
  assert.equal(calls.length, 0);
  html = context.publicSourcesPanel({ watch: { id: 'topic-1', kind: 'topic' } });
  assert.match(html, /请填写 1 至 80 字的检索词/);

  // Non-HTTP URL scheme & leading '-' flag must be blocked client-side
  for (const badVal of ['ftp://example.com/a', '-limit']) {
    calls.length = 0;
    handlers.input({ target: { matches: (s) => s === '[data-public-source-parameter]', value: badVal } });
    await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
    assert.equal(calls.length, 0, `expected ${badVal} to be blocked client-side`);
  }

  // zsxq_opencli empty query after group_id: ("12345:") must be blocked client-side
  calls.length = 0;
  handlers.change({ target: { matches: (s) => s === '[data-public-source-provider]', value: 'zsxq_opencli' } });
  handlers.input({ target: { matches: (s) => s === '[data-public-source-parameter]', value: '12345:' } });
  await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
  assert.equal(calls.length, 0);
  html = context.publicSourcesPanel({ watch: { id: 'topic-1', kind: 'topic' } });
  assert.match(html, /请填写 1 至 80 字的检索词/);

  // Valid zsxq_opencli parameter with surrounding spaces sends trimmed value
  calls.length = 0;
  handlers.input({ target: { matches: (s) => s === '[data-public-source-parameter]', value: '  12345:半导体  ' } });
  await handlers.click({ target: { closest: () => ({ hasAttribute: (a) => a === 'data-public-source-collect' }) } });
  assert.equal(calls[0][1].parameter, '12345:半导体');

  // Document rendering with XSS & unsafe URL without global URL object
  const s = context.publicSourceState('topic-1');
  s.document = { title: '<script>bad</script>', source_kind: 'opencli', author: '作者', published_at: '2026-11-30T10:00:00+08:00', url: 'javascript:alert(1)', body: '正文' };
  const docHtml = context.publicSourcesPanel({ watch: { id: 'topic-1', kind: 'topic' } });
  assert.doesNotMatch(docHtml, /<script>|href="javascript:/);
  assert.match(docHtml, /&lt;script&gt;bad&lt;\/script&gt;/);
});

test('Group D: workspace-settings #settings/news loads GET /api/opencli/status only, runs POST /api/opencli/doctor only on click, and drops stale responses', async () => {
  const calls = [];
  const listeners = {};
  const opencliSection = { innerHTML: '' };
  const newsSection = { innerHTML: '' };
  let deferredDoctor;

  const statusPayload = {
    available: true,
    command_mode: 'node_entry',
    browser_checked: false,
    external_requests: 0,
    platforms: ALL_OPENCLI_IDS.map((id) => ({ id, label: id, platform: id.replace('_opencli', ''), note: '只读', available: true })),
  };
  const doctorPayload = {
    status: 'ok',
    cli_version: '2.0.3',
    daemon_running: true,
    extension_connected: true,
    connectivity_ok: true,
    checked_at: '2026-11-30T14:40:00+08:00',
    error_code: null,
    message: 'OpenCLI 守护进程与 Chrome 扩展均已连接。',
  };

  const context = vm.createContext({
    console, Map, Set, Array, Object, JSON, Number, String, Promise,
    location: { hash: '#settings/news' },
    page: 'settings',
    esc,
    $: (id) => (id === 'settings-opencli-section' ? opencliSection : id === 'settings-news-options' ? newsSection : null),
    document: { addEventListener: (t, fn) => { listeners[t] = fn; } },
    guarded: (fn) => fn,
    render: () => {},
    feeds: [],
    etfDesk: { state: null, enabled: false },
    sectorNewsDesk: { sectorId: 'semiconductor', catalogue: { profiles: [] }, catalogueLoading: false, catalogueNeedsRefresh: false },
    sectorNewsAvailableProfiles: () => [],
    sectorNewsCatalogue: async () => {},
    sectorNewsOnlineReadConfiguration: async () => {},
    api: async (url, args) => {
      calls.push({ url, args });
      if (url === '/api/opencli/status') return statusPayload;
      if (url === '/api/opencli/doctor') {
        if (deferredDoctor) return deferredDoctor;
        return doctorPayload;
      }
      throw Error(url);
    },
  });
  vm.runInContext(readFrontend('workspace-settings.js'), context);

  await context.loadWorkspaceSettings();
  assert.deepEqual(calls.map((c) => c.url), ['/api/opencli/status']);
  assert.equal(calls[0].args, undefined);

  const initialHtml = context.renderWorkspaceSettings();
  assert.match(initialHtml, /OpenCLI 本机浏览器检索/);
  assert.match(initialHtml, /本机可用/);
  assert.match(initialHtml, /外部请求数/);
  assert.match(initialHtml, /未启动浏览器/);
  assert.match(initialHtml, /检查 OpenCLI 浏览器连接/);
  for (const id of ALL_OPENCLI_IDS) {
    assert.match(initialHtml, new RegExp(id));
  }

  // Click doctor button -> POST /api/opencli/doctor with {}
  await listeners.click({ target: { closest: (sel) => (sel === '[data-settings-opencli-doctor]' ? {} : null) } });
  assert.equal(calls.length, 2);
  assert.equal(calls[1].url, '/api/opencli/doctor');
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1].args)), {});
  assert.match(opencliSection.innerHTML, /2\.0\.3/);
  assert.match(opencliSection.innerHTML, /OpenCLI 守护进程与 Chrome 扩展均已连接/);

  // Stale guard & loading flag release: navigate away to #overview before late doctor response resolves, then return to #settings/news
  let resolveLate;
  deferredDoctor = new Promise((r) => { resolveLate = r; });
  const pendingDoctor = listeners.click({ target: { closest: (sel) => (sel === '[data-settings-opencli-doctor]' ? {} : null) } });
  assert.equal(vm.runInContext('workspaceSettings.opencliDoctorLoading', context), true);
  opencliSection.innerHTML = 'preserved';
  context.page = 'overview';
  context.location.hash = '#overview';
  resolveLate({ ...doctorPayload, cli_version: 'STALE-VERSION' });
  await pendingDoctor;
  assert.equal(opencliSection.innerHTML, 'preserved');
  assert.equal(vm.runInContext('workspaceSettings.opencliDoctorLoading', context), false);
  assert.equal(vm.runInContext('workspaceSettings.opencliDoctor.cli_version', context), '2.0.3');

  // Return to #settings/news -> button is enabled/clickable again and new doctor click succeeds
  context.page = 'settings';
  context.location.hash = '#settings/news';
  const returnedHtml = context.renderWorkspaceSettings();
  const doctorBtnMatch = returnedHtml.match(/<button[^>]*data-settings-opencli-doctor[^>]*>.*?<\/button>/);
  assert.ok(doctorBtnMatch, 'doctor button must render on return to #settings/news');
  assert.doesNotMatch(doctorBtnMatch[0], /\bdisabled\b/);
  assert.match(doctorBtnMatch[0], /检查 OpenCLI 浏览器连接/);

  deferredDoctor = null;
  const callsBeforeReclick = calls.length;
  await listeners.click({ target: { closest: (sel) => (sel === '[data-settings-opencli-doctor]' ? {} : null) } });
  assert.equal(calls.length, callsBeforeReclick + 1);
  assert.equal(calls[calls.length - 1].url, '/api/opencli/doctor');
});

test('Group E: agent-actions renders opencli_collect card safely (with & without URL global), blocks knowledge card fallback, and radar.html hints /wx & /opencli', async () => {
  for (const withUrl of [true, false]) {
    const context = vm.createContext({
      console, Map, Set, JSON, Date, Array, Object,
      ...(withUrl ? { URL } : {}),
      esc,
      chatDesk: { messages: [], running: false, draftContext: null, draftAction: 'research' },
      document: { addEventListener() {}, querySelectorAll: () => [] },
      guarded: (fn) => fn,
      crypto: { randomUUID: () => 'req-1' },
      api: async () => ({ handled: false }),
    });
    vm.runInContext(readFrontend('agent-actions.js'), context);
    context._result = {
      handled: true,
      action: 'opencli_collect',
      status: 'partial',
      platform: 'weixin_opencli',
      platform_label: '微信公众号（OpenCLI）',
      query: '半导体设备',
      items: [
        {
          title: '文章标题 <script>bad()</script>',
          author: '行业观察 <img src=x>',
          url: 'https://mp.weixin.qq.com/s/valid-article',
          published_at: '2026-11-30T10:15:00+08:00',
          published_date: '2026-11-30',
          excerpt: '前 240 字摘录 <b>safe</b>',
          body: 'FULL-BODY-MUST-NOT-RENDER',
          body_hash: 'f'.repeat(64),
        },
        {
          title: '恶意链接条目',
          url: 'javascript:alert(1)',
          published_date: '2026-11-30',
          excerpt: '摘录',
        },
        {
          title: '凭据链接条目',
          url: 'https://user:secret@example.com/path',
          published_date: '2026-11-30',
          excerpt: '摘录',
        },
      ],
      gaps: [{ code: 'shared_index_pending', message: '原件已保存，共享资料索引仍待核对。' }],
      message: '已通过 OpenCLI 保存1篇微信公众号（OpenCLI）文字材料。',
    };
    const html = vm.runInContext('workspaceAgentReceiptHtml(_result)', context);
    assert.match(html, /微信公众号（OpenCLI）/);
    assert.match(html, /半导体设备/);
    assert.match(html, /href="https:\/\/mp\.weixin\.qq\.com\/s\/valid-article"/);
    assert.match(html, /2026-11-30T10:15:00\+08:00/);
    assert.match(html, /已核对并保存原文哈希/);
    assert.match(html, /原件已保存，共享资料索引仍待核对/);
    assert.doesNotMatch(html, /data-agent-knowledge-open/);
    assert.doesNotMatch(html, /<script>|<img |href="javascript:|user:secret@|FULL-BODY-MUST-NOT-RENDER/);
    assert.doesNotMatch(html, new RegExp('f'.repeat(64)));
  }

  const radarHtml = readFrontend('radar.html');
  assert.match(radarHtml, /\/wx/);
  assert.match(radarHtml, /\/opencli/);
  assert.match(radarHtml, /\/record/);

  // Submit /wx and bare mp.weixin.qq.com link through context-chat + agent-actions
  const attention = require('../frontend/attention.js');
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, { id, value: '', dataset: {}, checked: false, disabled: false, hidden: false, open: false, innerHTML: '', textContent: '', contains: () => false, setAttribute() {}, querySelectorAll: () => [], focus() {}, classList: { toggle() {}, contains: () => false } });
    return nodes.get(id);
  };
  const actCalls = [];
  const chatCtx = vm.createContext({
    console, Map, Set, JSON, Date, Array, Object, URL, esc, fmt: String, link: () => '',
    NarrativeAttention: attention,
    document: { activeElement: null, body: { classList: { toggle() {}, contains: () => false } }, querySelectorAll: () => [], addEventListener() {} },
    $: node,
    window: { matchMedia: () => ({ matches: false }), dispatchEvent() {} },
    CustomEvent: class { constructor(t) { this.type = t; } },
    localStorage: { getItem: () => null, setItem() {} },
    location: { hash: '#subscriptions' },
    page: 'subscriptions',
    catalogue: { revision: 1, scope: { dataset_id: 'f' }, records: [], candidates: [] },
    desk: { id: null },
    selectedRecord: null,
    crypto: { randomUUID: () => `req-${actCalls.length + 1}` },
    guarded: (fn) => fn,
    setTimeout: () => 1,
    clearTimeout() {},
    narrativeRecordDesk: { selected: null, staged: null },
    narrativeRecordSources: () => [],
    validNarrativeRecordEntry: () => false,
    parseNarrativeRecordCommand: () => null,
    knowledgeDesk: { id: null, document: null, readerLoading: false },
    api: async (url, args) => {
      actCalls.push({ url, args: clone(args) });
      if (args.message.startsWith('/wx ')) {
        return {
          handled: true,
          action: 'opencli_collect',
          status: 'completed',
          platform: 'weixin_opencli',
          platform_label: '微信公众号（OpenCLI）',
          query: '半导体设备',
          items: [{ title: '公众号测试文章', author: '半导体研究', url: 'https://mp.weixin.qq.com/s/test1', published_at: '2026-11-30T09:00:00+08:00', excerpt: '摘录', body_hash: 'a'.repeat(64) }],
          gaps: [],
          message: '已保存1篇',
        };
      }
      return { handled: true, action: 'save_link', status: 'completed', message: '已记录链接', note: { id: 'note-wx', title: '链接线索', body_status: 'link_only_not_article_body' } };
    },
  });
  vm.runInContext(readFrontend('context-chat.js'), chatCtx);
  vm.runInContext(readFrontend('agent-actions.js'), chatCtx);

  node('context-chat-input').value = '/wx 半导体设备';
  await node('context-chat-form').onsubmit({ preventDefault() {} });
  assert.equal(actCalls.length, 1);
  assert.equal(actCalls[0].args.message, '/wx 半导体设备');
  assert.match(node('chat-messages').innerHTML, /微信公众号（OpenCLI）/);
  assert.match(node('chat-messages').innerHTML, /公众号测试文章/);

  node('context-chat-input').value = 'https://mp.weixin.qq.com/s/bare-link';
  await node('context-chat-form').onsubmit({ preventDefault() {} });
  assert.equal(actCalls.length, 2);
  assert.match(node('chat-messages').innerHTML, /正文未取得；保留的是链接和你的说明/);
});

test('Group F: CSS preserves light+green palette & 390px safety, and rebuilt dsh-plugin/lib/client.js contains OpenCLI updates', () => {
  const setupCss = readFrontend('sector-news-setup.css');
  const sysCss = readFrontend('workspace-system.css');
  const radarCss = readFrontend('radar.css');
  for (const css of [setupCss, sysCss, radarCss]) {
    assert.doesNotMatch(css, /width:\s*\d{3,}vw/);
  }
  assert.match(setupCss, /overflow-wrap:anywhere/);
  assert.match(sysCss, /--bg:#f6f7f4/);
  assert.match(radarCss, /\.chat-agent-opencli/);

  const clientBundle = fs.readFileSync(path.join(__dirname, '../dsh-plugin/lib/client.js'), 'utf8');
  assert.match(clientBundle, /weixin_opencli/);
  assert.match(clientBundle, /zsxq_opencli/);
  assert.match(clientBundle, /OpenCLI 公众号与社交检索/);
  assert.match(clientBundle, /检查 OpenCLI 浏览器连接/);
});
