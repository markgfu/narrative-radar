const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Only mocked local API responses are used. These checks exercise asynchronous
// context changes, user drafts and frozen collection-list edit versions.
const librarySource = fs.readFileSync(path.join(__dirname, '../frontend/etf-library.js'), 'utf8');
const collectionSource = fs.readFileSync(path.join(__dirname, '../frontend/collection-list.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const escape = value => String(value ?? '').replace(/[&<>"']/g, char =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
const unescape = value => value.replace(/&quot;/g, '"').replace(/&#39;/g, "'")
  .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
const clone = value => JSON.parse(JSON.stringify(value));
const data = (symbol = '159995.SZ', extra = {}) => ({
  symbol, job: null, profile: null, sources: [], documents: [], fragments: [],
  coverage: {}, gaps: [], ...extra,
});
const snapshot = (revision = 2, label = '证券时报') => ({ revision, sources: [{
  id: 'media-stcn', label, adapter: 'authority_news', enabled: true,
  settings: { media_name: '证券时报' },
  tags: { type: 'authority_media', content: 'news', topics: ['半导体'], verification: 'provider_label_only' },
}] });
function target(attribute, value) {
  const property = attribute.replace(/-([a-z])/g, (_, char) => char.toUpperCase());
  return {
    dataset: { [property]: value }, checked: true, disabled: false,
    closest(selector) { return selector === '[data-' + attribute + ']' ? this : null; },
  };
}

function fixture(handler, { collection = false } = {}) {
  const calls = [], events = new Map(), timers = new Map(), nodes = new Map(), notices = [], modals = [];
  let now = 0, timerId = 0, symbol = '159995.SZ', html = '';
  const initialRequests = new Set(['/api/etf/seed/list', ...(collection ? ['/api/collection/list'] : [])]);
  const addEvent = (kind, fn) => {
    if (!events.has(kind)) events.set(kind, []); events.get(kind).push(fn);
  };
  nodes.set('dialog', { close() { this.closed = true; } });
  const context = vm.createContext({
    page: 'etf-library', location: { hash: '' }, etfDesk: { selected: symbol },
    selectedWatch: () => ({ symbol, name: '测试ETF' }),
    esc: escape, fmt: value => value || '未知', link: (url, label) => `<a href="${escape(url)}">${escape(label)}</a>`,
    monitorHeading: (title, subtitle) => `<h1>${escape(title)}</h1><p>${escape(subtitle)}</p>`,
    etfSelection: () => '<select id="etf-select"></select>', $: id => nodes.get(id) || null,
    document: { hidden: false, addEventListener: addEvent }, window: { addEventListener: addEvent },
    setTimeout: (fn, delay) => { timers.set(++timerId, { fn, due: now + delay, delay }); return timerId; },
    clearTimeout: id => timers.delete(id), guarded: fn => fn,
    notice: (...args) => notices.push(args),
    api: (endpoint, args) => {
      // Keep automatic boot reads pending, so each test controls subsequent
      // reads. No startup collection or real network can occur in this VM.
      if (initialRequests.delete(endpoint)) return new Promise(() => {});
      calls.push({ endpoint, args: args === undefined ? undefined : clone(args) });
      if (handler) return handler(endpoint, args);
      if (endpoint === '/api/etf/seed/list') return Promise.resolve({ items: [] });
      if (endpoint === '/api/etf/seed/view') return Promise.resolve(data(args.symbol));
      if (endpoint === '/api/collection/list') return Promise.resolve({ snapshot: snapshot(), taxonomy: {} });
      if (endpoint === '/api/subscriptions') return Promise.resolve({ sources: [] });
      return Promise.resolve({});
    },
    render: () => {
      html = vm.runInContext(context.page === 'collection-list' ? 'renderCollectionList()' : 'renderETFLibrary()', context);
      if (context.page === 'etf-library') {
        const input = html.match(/id="seed-search-query"[^>]*value="([^"]*)"/);
        if (input) {
          nodes.set('seed-search-query', { id: 'seed-search-query', value: unescape(input[1]) });
          nodes.set('seed-search-form', {});
          vm.runInContext('bindSeedLibrary()', context);
        }
      }
    },
    modal: (title, body) => {
      modals.push({ title, body });
      if (body.includes('id="collection-source-form"')) {
        nodes.set('collection-source-form', {});
        for (const id of ['collection-label', 'collection-topics', 'collection-location']) {
          const match = body.match(new RegExp('id="' + id + '"[^>]*value="([^"]*)"'));
          nodes.set(id, { value: unescape(match?.[1] || '') });
        }
        nodes.set('collection-note', { value: unescape(body.match(/id="collection-note"[^>]*>([\s\S]*?)<\/textarea>/)?.[1] || '') });
        for (const id of ['collection-type', 'collection-content']) {
          const options = body.match(new RegExp('id="' + id + '">([\\s\\S]*?)<\\/select>'))?.[1] || '';
          const selected = options.match(/<option value="([^"]+)" selected>/) || options.match(/<option value="([^"]+)"/);
          nodes.set(id, { value: selected?.[1] || '' });
        }
        nodes.set('collection-source-enabled', {
          checked: /id="collection-source-enabled"[^>]*checked/.test(body),
        });
      }
    },
  });
  vm.runInContext(librarySource, context, { filename: 'etf-library.js' });
  if (collection) vm.runInContext(collectionSource, context, { filename: 'collection-list.js' });
  for(const fn of events.get('DOMContentLoaded')||[])fn();
  const run = code => vm.runInContext(code, context);
  const emit = async (kind, event) => {
    for (const fn of events.get(kind) || []) await fn(event);
  };
  return {
    run, context, calls, timers, nodes, notices, modals, html: () => html,
    draw: () => { context.render(); return html; }, emit,
    setSymbol: value => { symbol = value; context.etfDesk.selected = value; },
    setData: value => { context.fixtureData = clone(value); run('seedDesk.data=fixtureData;seedDesk.context=fixtureData.symbol'); },
    setSnapshot: (value, revision = null) => {
      context.fixtureSnapshot = clone(value); context.fixtureRevision = revision;
      run('collectionDesk.snapshot=fixtureSnapshot;collectionDesk.viewRevision=fixtureRevision');
    },
    typeSearch: async value => {
      const node = nodes.get('seed-search-query'); node.value = value;
      if (node.oninput) await node.oninput({ target: node });
      await emit('input', { target: node });
    },
    advance: async elapsed => {
      now += elapsed;
      for (const [id, timer] of [...timers]) if (timer.due <= now) {
        timers.delete(id); await timer.fn();
      }
    },
  };
}

test('a late response for the previous ETF cannot replace the newly selected ETF library', async () => {
  const requests = [];
  const f = fixture((endpoint, args) => {
    const pending = deferred(); requests.push({ args: clone(args), pending }); return pending.promise;
  });
  const first = f.run('loadSeedLibrary()');
  f.setSymbol('510300.SH'); const second = f.run('loadSeedLibrary()');
  requests[1].pending.resolve(data('510300.SH', { documents: [{ title: '宽基新数据' }] })); await second;
  requests[0].pending.resolve(data('159995.SZ', { documents: [{ title: '半导体旧数据' }] })); await first;
  assert.equal(f.run('seedDesk.context'), '510300.SH');
  assert.equal(f.run('seedDesk.data.symbol'), '510300.SH');
  assert.equal(f.run('seedDesk.data.documents[0].title'), '宽基新数据');
  assert.equal(f.run('seedDesk.loading'), false);
});

test('monitor hints never use a cached job that belongs to another ETF', () => {
  const f = fixture(); f.setData(data('159995.SZ', { job: { symbol: '159995.SZ', state: 'running', phase: '半导体采集中' } }));
  f.setSymbol('510300.SH');
  assert.equal(f.run('seedJob()'), null);
  assert.doesNotMatch(f.run('renderSeedHint()'), /半导体采集中|正在采集/);
});

test('out-of-order filter reads for one ETF retain the most recent query result', async () => {
  const requests = [];
  const f = fixture((endpoint, args) => {
    const pending = deferred(); requests.push({ args: clone(args), pending }); return pending.promise;
  });
  f.setData(data());
  f.run("seedDesk.query='旧查询'"); const old = f.run('loadSeedLibrary()');
  f.run("seedDesk.query='新查询'"); const fresh = f.run('loadSeedLibrary()');
  requests[1].pending.resolve(data('159995.SZ', { documents: [{ title: '新查询结果' }] })); await fresh;
  requests[0].pending.resolve(data('159995.SZ', { documents: [{ title: '旧查询结果' }] })); await old;
  assert.equal(f.run('seedDesk.data.documents[0].title'), '新查询结果');
  assert.deepEqual(requests.map(r => r.args.query), ['旧查询', '新查询']);
});

test('unsubmitted search text survives status redraws and failed reads without becoming an API query', async () => {
  let fail = false;
  const f = fixture((endpoint, args) => {
    if (endpoint === '/api/etf/seed/view') return fail ? Promise.reject(new Error('local read unavailable')) : Promise.resolve(data(args.symbol));
    return Promise.resolve({ items: [] });
  });
  f.setData(data()); f.draw(); await f.typeSearch('我正在手写的未提交检索，含"引号"');
  await f.run('loadSeedLibrary()');
  assert.equal(f.nodes.get('seed-search-query').value, '我正在手写的未提交检索，含"引号"');
  fail = true; await assert.rejects(f.run('loadSeedLibrary()'), /local read unavailable/);
  assert.equal(f.nodes.get('seed-search-query').value, '我正在手写的未提交检索，含"引号"');
  assert.ok(f.calls.filter(c => c.endpoint === '/api/etf/seed/view').every(c => c.args.query === ''));
});

test('submitting a search commits the query once instead of starting a collection', async () => {
  const f = fixture(); f.setData(data()); f.draw(); await f.typeSearch('  半导体 政策  ');
  let prevented = false;
  await f.nodes.get('seed-search-form').onsubmit({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  const reads = f.calls.filter(c => c.endpoint === '/api/etf/seed/view');
  assert.equal(reads.length, 1); assert.equal(reads[0].args.query, '半导体 政策');
  assert.ok(f.calls.every(c => c.endpoint !== '/api/etf/seed/start'));
});

test('repeated status scheduling has one timer and contacts only local read APIs', async () => {
  const f = fixture((endpoint, args) => endpoint === '/api/etf/seed/list'
    ? Promise.resolve({ items: [{ symbol: '159995.SZ', state: 'running' }] })
    : Promise.resolve(data(args.symbol, { job: { symbol: args.symbol, state: 'running' } })));
  f.run("seedDesk.list=[{symbol:'159995.SZ',state:'running'}];scheduleSeedStatus();scheduleSeedStatus();scheduleSeedStatus()");
  assert.equal(f.timers.size, 1); assert.equal([...f.timers.values()][0].delay, 2500);
  await f.advance(2499); assert.equal(f.calls.length, 0);
  await f.advance(1);
  assert.deepEqual(f.calls.map(c => c.endpoint), ['/api/etf/seed/list', '/api/etf/seed/view']);
  assert.equal(f.timers.size, 1);
  f.context.document.hidden = true; await f.emit('visibilitychange');
  assert.equal(f.timers.size, 0); await f.advance(10000); assert.equal(f.calls.length, 2);
  f.context.document.hidden = false; await f.emit('visibilitychange'); await settle();
  assert.equal(f.timers.size, 1);
  assert.ok(f.calls.every(c => ['/api/etf/seed/list', '/api/etf/seed/view'].includes(c.endpoint)));
  await f.emit('beforeunload'); assert.equal(f.timers.size, 0);
});

test('a finished list stops status polling without attempting a new collection', async () => {
  const f = fixture((endpoint, args) => endpoint === '/api/etf/seed/list'
    ? Promise.resolve({ items: [{ symbol: '159995.SZ', state: 'completed_with_gaps' }] })
    : Promise.resolve(data(args.symbol, { job: { symbol: args.symbol, state: 'completed_with_gaps' } })));
  f.run("seedDesk.list=[{symbol:'159995.SZ',state:'running'}];scheduleSeedStatus()");
  await f.advance(2500); assert.equal(f.timers.size, 0);
  assert.ok(f.calls.every(c => ['/api/etf/seed/list', '/api/etf/seed/view'].includes(c.endpoint)));
});

test('the document reader unwraps the API document object and escapes the captured body', async () => {
  const f = fixture(() => Promise.resolve({
    symbol: '159995.SZ', job_id: 'seed-reader-fixture', title: '不应显示的wrapper标题', body: '不应显示的wrapper正文',
    document: { doc_id: 'document-one', title: '材料原标题', source_name: '证券时报', source_kind: 'news_reprint',
      published_at: '2026-10-13T08:30:00+08:00', captured_at: '2026-10-14T11:00:00+08:00',
      body_complete: true, body: '因为需求增加，<script>不可执行</script>产能扩张。',
      url: 'https://example.org/original' },
  }));
  f.setData(data('159995.SZ', { job: { id: 'seed-reader-fixture', symbol: '159995.SZ', state: 'completed' } }));
  await f.run("seedDocument('document-one')");
  assert.equal(f.modals[0].title, '材料原标题');
  assert.match(f.modals[0].body, /因为需求增加，&lt;script&gt;不可执行&lt;\/script&gt;产能扩张。/);
  assert.match(f.modals[0].body, /https:\/\/example.org\/original/);
  assert.doesNotMatch(f.modals[0].body, /wrapper正文|<script>/);
  assert.deepEqual(f.calls[0], { endpoint: '/api/etf/seed/document', args: { symbol: '159995.SZ', doc_id: 'document-one' } });
});

test('historical collection versions disable all edit controls and reject edit or toggle events', async () => {
  const f = fixture(null, { collection: true }); f.context.page = 'collection-list'; f.setSnapshot(snapshot(), 2);
  const html = f.draw();
  for (const attribute of ['data-collection-add', 'data-collection-edit="media-stcn"', 'data-collection-remove="media-stcn"', 'data-collection-enable="media-stcn"']) {
    assert.match(html, new RegExp(attribute + '[^>]*disabled'));
  }
  await f.emit('click', { target: target('collection-remove', 'media-stcn') });
  await f.emit('click', { target: target('collection-edit', 'media-stcn') });
  await f.emit('change', { target: target('collection-enable', 'media-stcn') });
  assert.equal(f.calls.length, 0); assert.equal(f.modals.length, 0);
});

test('a late historical read cannot replace a newer current collection-list request', async () => {
  const requests = [];
  const f = fixture((endpoint, args) => {
    const pending = deferred(); requests.push({ args: args ? clone(args) : undefined, pending }); return pending.promise;
  }, { collection: true });
  f.context.page = 'collection-list';
  const old = f.run('loadCollectionList(1)'); const current = f.run('loadCollectionList()');
  requests[1].pending.resolve({ snapshot: snapshot(3, '当前清单名称'), taxonomy: {} }); await current;
  requests[0].pending.resolve({ snapshot: snapshot(1, '历史名称'), taxonomy: {} }); await old;
  assert.equal(f.run('collectionDesk.snapshot.revision'), 3);
  assert.equal(f.run('collectionDesk.viewRevision'), null);
  assert.match(f.draw(), /当前清单名称/); assert.doesNotMatch(f.draw(), /历史名称/);
});

test('a current edit submits its captured revision and preserves handwritten labels', async () => {
  const f = fixture(null, { collection: true }); f.context.page = 'collection-list'; f.setSnapshot(snapshot(2));
  await f.run('editCollectionSource(collectionDesk.snapshot.sources[0])');
  f.nodes.get('collection-label').value = '打开旧表单后手写的名称';
  f.nodes.get('collection-location').value = 'https://example.org/半导体';
  f.nodes.get('collection-note').value = '保留正文和时间\n需要本机登录';
  await f.nodes.get('collection-source-form').onsubmit({ preventDefault() {} });
  const mutation = f.calls.find(c => c.endpoint === '/api/collection/update');
  assert.ok(mutation); assert.equal(mutation.args.expected_revision, 2);
  assert.equal(mutation.args.changes.label, '打开旧表单后手写的名称');
  assert.equal(mutation.args.changes.source_location, 'https://example.org/半导体');
  assert.equal(mutation.args.changes.collection_note, '保留正文和时间\n需要本机登录');
});

test('acquisition text is escaped and actual route remains visible next to custom instructions', () => {
  const f = fixture(null, { collection: true }); f.context.page = 'collection-list';
  const s = snapshot(2); s.sources[0].source_location = '<img src=x onerror=alert(1)>';
  s.sources[0].collection_note = '<script>fetch("https://evil.example")</script>';
  f.setSnapshot(s); const html = f.draw();
  assert.match(html, /&lt;img/); assert.match(html, /&lt;script/);
  assert.doesNotMatch(html, /<img src=x|<script>fetch/);
  assert.match(html, /search-api-web.eastmoney.com/);
  assert.match(html, /当前实际采集方式/);
  assert.equal(f.calls.length, 0);
});

test('a refreshed collection version cannot authorize submission of a stale edit form', async () => {
  const f = fixture(null, { collection: true }); f.context.page = 'collection-list'; f.setSnapshot(snapshot(2));
  await f.run('editCollectionSource(collectionDesk.snapshot.sources[0])');
  f.nodes.get('collection-label').value = '打开旧表单后手写的名称';
  f.setSnapshot(snapshot(3, '另一处已更新名称'));
  await assert.rejects(f.nodes.get('collection-source-form').onsubmit({ preventDefault() {} }), /清单已改变/);
  assert.equal(f.calls.length, 0);
  assert.equal(f.nodes.get('collection-label').value, '打开旧表单后手写的名称');
});

test('an open current edit form cannot mutate after the user switches to a historical version', async () => {
  const f = fixture(null, { collection: true }); f.context.page = 'collection-list'; f.setSnapshot(snapshot(2));
  await f.run('editCollectionSource(collectionDesk.snapshot.sources[0])');
  f.setSnapshot(snapshot(1), 1);
  await assert.rejects(f.nodes.get('collection-source-form').onsubmit({ preventDefault() {} }), /清单已改变/);
  assert.ok(f.calls.every(c => !['/api/collection/add', '/api/collection/update', '/api/collection/remove'].includes(c.endpoint)));
});

const seedTask = (symbol = '159995.SZ', state = 'completed', id = 'seed-saved-one') => ({
  id, symbol, state, phase: state === 'completed' ? 'finished' : 'profile', collection_revision: 3,
  created_at: '2026-10-15T10:00:00+08:00', coverage: { documents: 5, text_documents: 3, unique_texts: 2 },
});
const setTasks = (f, items, loaded = true) => {
  f.context.testSeedTasks = clone(items); f.context.testSeedListLoaded = loaded;
  f.run('seedDesk.list=testSeedTasks;seedDesk.listLoaded=testSeedListLoaded');
};

test('one-click collection derives refresh from this ETF task list even without loaded material data', async () => {
  for (const caseValue of [
    { tasks: [], cached: null, refresh: false },
    { tasks: [seedTask()], cached: null, refresh: true },
    { tasks: [], cached: data('510300.SH', { job: seedTask('510300.SH') }), refresh: false },
  ]) {
    const queued = seedTask('159995.SZ', 'queued', 'seed-new');
    const f = fixture((endpoint, args) => endpoint === '/api/etf/seed/start'
      ? Promise.resolve({ job: queued, reused: false })
      : endpoint === '/api/etf/seed/list' ? Promise.resolve({ items: [queued] })
      : Promise.resolve(data(args.symbol, { job: queued })));
    f.context.page = 'etfs'; setTasks(f, caseValue.tasks);
    if (caseValue.cached) f.setData(caseValue.cached);
    await f.run("startSeedCollection('159995.SZ')");
    const starts = f.calls.filter(call => call.endpoint === '/api/etf/seed/start');
    assert.equal(starts.length, 1);
    assert.deepEqual(starts[0].args, { symbol: '159995.SZ', refresh: caseValue.refresh });
    assert.equal(f.run('seedJob().id'), 'seed-new');
    assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/view').length, 0);
  }
});

test('same-ETF concurrent starts and already-running tasks never send a duplicate collection request', async () => {
  const pending = deferred(), queued = seedTask('159995.SZ', 'queued', 'seed-new');
  const f = fixture(endpoint => endpoint === '/api/etf/seed/start' ? pending.promise : Promise.resolve({ items: [queued] }));
  f.context.page = 'etfs'; setTasks(f, []);
  const first = f.run("startSeedCollection('159995.SZ')");
  assert.equal(f.run("seedBusy('159995.SZ')"), true);
  assert.match(f.run('renderSeedHint()'), /正在安排采集/);
  await f.run("startSeedCollection('159995.SZ')");
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/start').length, 1);
  pending.resolve({ job: queued }); await first;
  assert.equal(f.run('seedDesk.starting.size'), 0);
  assert.equal(f.run("seedBusy('159995.SZ')"), true);
  assert.equal(f.run('seedStartLabel(seedJob())'), '本批正在收集…');
  await f.run("startSeedCollection('159995.SZ')");
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/start').length, 1);
  setTasks(f, [seedTask('159995.SZ', 'running', 'seed-running')]);
  await f.run("startSeedCollection('159995.SZ')");
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/start').length, 1);
});

test('a late collection start records its own task without navigating or replacing another ETF material view', async () => {
  const pending = deferred(), first = seedTask('159995.SZ', 'queued', 'seed-first'), second = seedTask('510300.SH', 'completed', 'seed-second');
  const f = fixture(endpoint => endpoint === '/api/etf/seed/start' ? pending.promise : Promise.resolve({ items: [first, second] }));
  setTasks(f, []); const starting = f.run("startSeedCollection('159995.SZ')");
  f.setSymbol('510300.SH'); f.setData(data('510300.SH', { job: second, documents: [{ title: '宽基当前资料' }] }));
  setTasks(f, [second]); // A real material-view read also publishes its batch into the task list.
  f.context.location.hash = '#etf-library'; pending.resolve({ job: first }); await starting;
  assert.equal(f.context.page, 'etf-library'); assert.equal(f.context.location.hash, '#etf-library');
  assert.equal(f.run('seedDesk.data.symbol'), '510300.SH');
  assert.equal(f.run('seedDesk.data.documents[0].title'), '宽基当前资料');
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/view').length, 0);
  assert.equal(f.run("seedDesk.list.find(j=>j.symbol==='159995.SZ').id"), 'seed-first');
});

test('a collection start completing after leaving the ETF workspace cannot navigate back or request a material view', async () => {
  const pending = deferred(), job = seedTask('159995.SZ', 'queued', 'seed-new');
  const f = fixture(endpoint => endpoint === '/api/etf/seed/start' ? pending.promise : Promise.resolve({ items: [job] }));
  setTasks(f, []); const starting = f.run("startSeedCollection('159995.SZ')");
  f.context.page = 'knowledge'; f.context.location.hash = '#knowledge'; pending.resolve({ job }); await starting;
  assert.equal(f.context.page, 'knowledge'); assert.equal(f.context.location.hash, '#knowledge');
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/view').length, 0);
  assert.equal(f.run('seedDesk.list[0].id'), 'seed-new');
});

test('a failed progress read keeps the acknowledged new task and retries only local status reads', async () => {
  const job = seedTask('159995.SZ', 'queued', 'seed-new'); let reads = 0;
  const f = fixture(endpoint => endpoint === '/api/etf/seed/start' ? Promise.resolve({ job })
    : ++reads === 1 ? Promise.reject(new Error('本机进度暂不可读')) : Promise.resolve({ items: [{ ...job, state: 'running' }] }));
  f.context.page = 'etfs'; setTasks(f, []); await f.run("startSeedCollection('159995.SZ')");
  assert.equal(f.run('seedJob().id'), 'seed-new');
  assert.match(f.run('seedDesk.listError'), /进度暂不可读/);
  assert.equal(f.run('seedDesk.startErrors.size'), 0);
  assert.equal(f.timers.size, 1);
  await f.run("startSeedCollection('159995.SZ')"); await f.advance(2500);
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/start').length, 1);
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/list').length, 2);
  assert.equal(f.run('seedJob().state'), 'running'); assert.equal(f.run('seedDesk.listError'), null);
});

test('an older in-flight task listing cannot replace a newly acknowledged collection job', async () => {
  const previousRead = deferred(), previous = seedTask(), current = seedTask('159995.SZ', 'queued', 'seed-new'); let reads = 0;
  const f = fixture(endpoint => endpoint === '/api/etf/seed/start' ? Promise.resolve({ job: current })
    : ++reads === 1 ? previousRead.promise : Promise.resolve({ items: [current] }));
  f.context.page = 'etfs'; setTasks(f, [previous]); const old = f.run('loadSeedList()');
  await f.run("startSeedCollection('159995.SZ')");
  previousRead.resolve({ items: [previous] }); await old;
  assert.equal(f.run('seedJob().id'), 'seed-new'); assert.equal(f.run('seedJob().state'), 'queued');
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/start').length, 1);
});

test('a document response from an older material batch cannot replace the current batch reader', async () => {
  const pending = deferred(), f = fixture(() => pending.promise);
  const oldJob = seedTask('159995.SZ', 'completed', 'seed-old'), newJob = seedTask('159995.SZ', 'completed', 'seed-new');
  f.setData(data('159995.SZ', { job: oldJob })); setTasks(f, [oldJob]);
  const reading = f.run("seedDocument('document-old')");
  f.setData(data('159995.SZ', { job: newJob })); setTasks(f, [newJob]);
  pending.resolve({ symbol: '159995.SZ', job_id: 'seed-old', document: { doc_id: 'document-old', title: '旧批次迟到原文', body: '旧内容' } });
  await reading;
  assert.equal(f.modals.length, 0);
  assert.equal(f.run('seedDesk.data.job.id'), 'seed-new');
});

test('the visible collection card uses only this ETF task and keeps unknown coverage unknown', () => {
  const f = fixture(); f.context.page = 'etfs'; setTasks(f, []);
  f.setData(data('510300.SH', { job: seedTask('510300.SH'), coverage: { documents: 12345 } }));
  let html = f.run('renderSeedHint()');
  assert.match(html, /一键收集相关材料/); assert.doesNotMatch(html, /12345|清单 v3/);
  setTasks(f, [{ ...seedTask('159995.SZ', 'running'), coverage: { documents: null, text_documents: null, unique_texts: null } }]);
  html = f.run('renderSeedHint()');
  assert.match(html, /本批正在收集/); assert.match(html, /清单 v3/);
  assert.match(html, /资料 — 条/); assert.match(html, /data-seed-start[^>]*disabled/);
});

test('a material view requested before a new collection cannot restore the previous batch while status is pending', async () => {
  const oldView = deferred(), status = deferred(), oldJob = seedTask(), newJob = seedTask('159995.SZ', 'queued', 'seed-new');
  const f = fixture(endpoint => endpoint === '/api/etf/seed/view' ? oldView.promise
    : endpoint === '/api/etf/seed/start' ? Promise.resolve({ job: newJob }) : status.promise);
  f.setData(data('159995.SZ', { job: oldJob })); setTasks(f, [oldJob]);
  const viewing = f.run('loadSeedLibrary()');
  f.context.page = 'etfs'; const starting = f.run("startSeedCollection('159995.SZ')"); await settle();
  assert.equal(f.run('seedJob().id'), 'seed-new');
  oldView.resolve(data('159995.SZ', { job: oldJob, documents: [{ title: '旧批次迟到列表' }] })); await viewing;
  assert.equal(f.run('seedJob().id'), 'seed-new'); assert.equal(f.run('seedDesk.data'), null);
  status.resolve({ items: [newJob] }); await starting;
  assert.equal(f.calls.filter(call => call.endpoint === '/api/etf/seed/start').length, 1);
});
