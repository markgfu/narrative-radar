const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Synthetic, already-normalized read-only API contract. No live provider or
// model is contacted by these chart interaction checks.
const alignmentSource = fs.readFileSync(path.join(__dirname, '../frontend/etf-alignment.js'), 'utf8');
const monitorSource = fs.readFileSync(path.join(__dirname, '../frontend/etf-monitor.js'), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const escape = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const format = value => {
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) ? new Date(stamp + 8 * 3600000).toISOString().slice(0, 19).replace('T', ' ') : '未知';
};

function research(symbol = '159995.SZ', narrative = 'narrative-one') {
  const days = ['2026-10-01', '2026-10-02', '2026-10-05', '2026-10-06', '2026-10-09', '2026-10-12', '2026-10-13'];
  const daily = days.map((date, i) => ({ date, at: date + 'T15:00:00+08:00', value: 100 + i * 10, benchmark_value: 50 + i * 10 }));
  const intraday = [
    { at: '2026-10-14T14:08:30+08:00', value: -2.47 },
    { at: '2026-10-14T14:09:30+08:00', value: -2.55 },
    { at: '2026-10-14T14:12:30+08:00', value: -2.68 },
    { at: '2026-10-14T14:15:31+08:00', value: -2.78 },
  ];
  const events = [
    { id: 'original-publication', kind: 'source_publication', at: '2026-10-13T23:58:25+08:00',
      label: '原文发表', detail: '已核来源标题', time_basis: 'source_original_publication',
      quote: 'AI辅助研发不必然带来人员同步增长。', url: 'https://example.org/verified-article' },
    { id: 'project-availability', kind: 'source_availability', at: '2026-10-14T01:28:17+08:00',
      label: '本项目可得', detail: '实际取得这份原文', time_basis: 'project_actual_availability' },
    { id: 'archive-register', kind: 'register', at: '2026-10-14T01:51:00+08:00',
      label: '叙事建档', detail: '建档不等于市场叙事的产生时点。' },
    { id: 'archive-review', kind: 'source_observation_review', at: '2026-10-14T03:12:00+08:00',
      label: '来源观察复核', detail: '片段复核不等于市场叙事改变。' },
  ];
  const metrics = ['A_doc', 'S', 'G_doc'].map((id, i) => ({ id, name: ['叙事关注度 A_doc', '金融语气 S', '因果叙事 G_doc'][i],
    ready: false, value: null, points: [], unit: '按方法定义', reason: '当前没有可靠的连续可比序列。' }));
  metrics.push({ id: 'observed_documents', name: '当前档案关联原文数（日回看）', unit: '篇', ready: true,
    points: [{ at: '2026-10-13T23:59:59+08:00', date: '2026-10-13', value: 1 }],
    reason: '缺失日不补0，未采到不等于没有讨论。', missing_value_policy: 'unknown_not_zero' });
  return { symbol, research_as_of: '2026-10-14T01:28:17+08:00', selected_narrative: { narrative_id: narrative, title: '测试叙事', version: 1 },
    records: [{ narrative_id: narrative, title: '测试叙事' }], source_events: [], narrative_events: [], observation_links: [],
    alignment: { modes: { daily: { points: daily, events }, intraday: { points: intraday, events } }, metrics,
      correlation: { value: null, reason: '没有连续、合格且同频的配对样本。' }, causal_effect: null, forecast_probability: null } };
}

function fixture({ integrateMonitor = false, value = research() } = {}) {
  const events = new Map(), nodes = new Map(), calls = [];
  let html = '';
  const context = vm.createContext({
    Date, researchFixture: clone(value), page: 'etfs', location: {hash:'#linkage'}, catalogue: { revision: 1, records: [] },
    esc: escape, fmt: format, link: (url, label) => `<a href="${escape(url)}">${escape(label)}</a>`,
    selectedWatch: () => ({ name: '测试半导体ETF' }),
    $: id => nodes.get(id) || null,
    document: { hidden: true, addEventListener: (kind, fn) => {
      if (!events.has(kind)) events.set(kind, []); events.get(kind).push(fn);
    }, querySelectorAll: () => [] },
    window: { addEventListener() {} }, setTimeout() { return 1; }, clearTimeout() {},
    notice() {}, guarded: fn => fn.name === 'initETF' ? () => {} : fn,
    api: (...args) => { calls.push(args); throw new Error('Chart rendering must not request external data.'); },
    render: () => { html = vm.runInContext(integrateMonitor ? 'renderETFResearchFold()' : 'renderAlignedDesk(researchFixture)', context); },
  });
  if (integrateMonitor) {
    vm.runInContext(monitorSource, context, { filename: 'etf-monitor.js' });
    vm.runInContext("etfDesk.state={watchlist:[{symbol:'159995.SZ',name:'测试半导体ETF'},{symbol:'510300.SH',name:'测试宽基'}]};etfDesk.research=researchFixture", context);
  }
  vm.runInContext(alignmentSource, context, { filename: 'etf-alignment.js' });
  const run = code => vm.runInContext(code, context);
  const draw = () => { context.render(); return html; };
  const dispatch = (kind, event) => { for (const fn of events.get(kind) || []) fn(event); };
  const target = (attribute, dataValue) => ({
    dataset: { [attribute.replace(/-([a-z])/g, (_, c) => c.toUpperCase())]: dataValue },
    closest(selector) { return selector === '[data-' + attribute + ']' ? this : null; },
    matches(selector) { return selector === '.alignment-event' && attribute === 'aligned-event'; },
  });
  return { run, context, nodes, calls, draw, html: () => html, dispatch,
    click: (attribute, value) => dispatch('click', { target: target(attribute, value) }),
    key: (id, key) => { let prevented = false; dispatch('keydown', {
      target: target('aligned-event', id), key, preventDefault() { prevented = true; },
    }); return prevented; },
    setResearch: next => { context.researchFixture = clone(next);
      if (integrateMonitor) run('etfDesk.selected=researchFixture.symbol;etfDesk.research=researchFixture'); },
  };
}

function dots(html) {
  return [...html.matchAll(/<circle class="alignment-price-dot"[^>]*data-aligned-at="([^"]+)"[^>]*cx="([^"]+)"[^>]*cy="([^"]+)"[^>]*><title>([^<]+)<\/title>/g)]
    .map(match => ({ at: match[1], x: Number(match[2]), y: Number(match[3]), title: match[4] }));
}
function eventX(html, id) {
  const marker = html.match(new RegExp('<g class="alignment-event [^"]*" data-aligned-event="' + id + '"[^>]*>([\\s\\S]*?)<\\/g>'));
  assert.ok(marker, 'visible event ' + id);
  return Number(marker[1].match(/<circle cx="([^"]+)"/)[1]);
}
const detail = html => html.match(/<div class="alignment-point-detail">([\s\S]*?)<div class="alignment-event-list">/)[1];

test('daily and intraday are separate visible price bases; a mode click requests no data', () => {
  const f = fixture(); const daily = f.draw();
  assert.match(daily, /窗口首个共同收盘为100，不含分红/);
  assert.match(dots(daily)[0].title, /100\.000（窗口首点100）/);
  f.click('aligned-mode', 'intraday'); const intraday = f.html();
  assert.match(intraday, /相对昨收/);
  assert.deepEqual(dots(intraday).map(dot => dot.at), research().alignment.modes.intraday.points.map(point => point.at));
  assert.match(dots(intraday)[0].title, /-2\.470%（相对昨收）/);
  assert.doesNotMatch(intraday, /class="alignment-benchmark"/);
  assert.doesNotMatch(intraday, /id="alignment-metric"|叙事指标|alignment-unavailable|alignment-association/);
  assert.equal(f.calls.length, 0);
});

test('the five-observation visible daily window rebases both ETF and benchmark to the same first close', () => {
  const f = fixture(); const html = f.draw(), priceDots = dots(html);
  assert.equal(priceDots.length, 5);
  assert.equal(priceDots[0].at, '2026-10-05T15:00:00+08:00');
  assert.match(priceDots[0].title, /100\.000（窗口首点100）/);
  assert.match(priceDots.at(-1).title, /133\.333（窗口首点100）/);
  const benchmark = html.match(/<path class="alignment-benchmark" d="M([\d.]+),([\d.]+)/);
  assert.ok(benchmark); assert.equal(Number(benchmark[1]), Number(priceDots[0].x.toFixed(2)));
  assert.equal(Number(benchmark[2]), Number(priceDots[0].y.toFixed(2)));
  const benchmarkTrace = html.match(/<path class="alignment-benchmark" d="([^"]+)"/)[1];
  const benchmarkDots = [...benchmarkTrace.matchAll(/[ML]([\d.]+),([\d.]+)/g)].map(match => ({ x: Number(match[1]), y: Number(match[2]) }));
  assert.equal(benchmarkDots.length, priceDots.length);
  assert.equal(benchmarkDots.at(-1).x, Number(priceDots.at(-1).x.toFixed(2)));
  // Visible curves imply ETF 160/120 and benchmark 110/70, each starting
  // at 100; compare the vertical increments on their common linear axis.
  const displayedRatio = (benchmarkDots[0].y - benchmarkDots.at(-1).y) / (priceDots[0].y - priceDots.at(-1).y);
  assert.ok(Math.abs(displayedRatio - ((110 / 70 - 1) / (160 / 120 - 1))) < 0.002);
  assert.doesNotMatch(html, /data-aligned-at="2026-10-01T15:00:00\+08:00"/);
  f.nodes.set('alignment-window', {}); f.run('bindAlignedDesk()');
  f.nodes.get('alignment-window').onchange({ target: { value: '20' } });
  assert.equal(dots(f.html()).length, 7);
  assert.match(dots(f.html())[0].title, /100\.000（窗口首点100）/);
  assert.equal(f.calls.length, 0);
});

test('uncomputed A_doc, financial tone and causal shares remain visibly empty rather than zero', () => {
  const f = fixture(); f.nodes.set('alignment-metric', {}); f.run('bindAlignedDesk()');
  for (const id of ['A_doc', 'S', 'G_doc']) {
    f.nodes.get('alignment-metric').onchange({ target: { value: id } });
    assert.match(f.html(), /暂无可比序列 · 留空不代表0/);
    assert.doesNotMatch(f.html(), /class="alignment-count"/);
    assert.match(f.html(), /暂无可展示的叙事指标数据/);
  }
  assert.equal(f.calls.length, 0);
});

test('known count bins are plotted once and unknown or uncovered days do not become zero bars', () => {
  const value = research(); value.alignment.metrics.at(-1).points.push(
    { at: null, date: null, value: 4 }, { at: 'unknown', value: 0 },
    { at: '2026-10-12T23:59:59+08:00', date: '2026-10-12', value: null });
  const f = fixture({ value }), html = f.draw();
  assert.equal((html.match(/class="alignment-count"/g) || []).length, 1);
  assert.match(html, /2026-10-13 · 1 篇/);
  assert.doesNotMatch(html, /未覆盖日期留空，不是热度或当时可得的关注度/);
  assert.doesNotMatch(html, /缺失日不补0/);
  assert.doesNotMatch(html, /NaN|Infinity/);
});

test('source publication and project availability retain their own seconds after the last daily close', () => {
  const f = fixture(), html = f.draw(), priceDots = dots(html);
  const publication = eventX(html, 'original-publication'), availability = eventX(html, 'project-availability');
  assert.ok(publication > priceDots.at(-1).x);
  assert.ok(availability > publication);
  assert.match(html, /2026-10-13 23:58:25/);
  assert.match(html, /2026-10-14 01:28:17/);
  assert.equal(priceDots.at(-1).at, '2026-10-13T15:00:00+08:00');
  assert.equal(f.calls.length, 0);
});

test('intraday source events retain their actual earlier times instead of being snapped to a quote', () => {
  const f = fixture(); f.draw(); f.click('aligned-mode', 'intraday');
  const html = f.html(), priceDots = dots(html);
  const publication = eventX(html, 'original-publication'), availability = eventX(html, 'project-availability');
  assert.ok(publication < availability);
  assert.ok(availability < priceDots[0].x);
  const actualRatio = (Date.parse('2026-10-14T01:28:17+08:00') - Date.parse('2026-10-13T23:58:25+08:00')) /
    (Date.parse(priceDots[0].at) - Date.parse('2026-10-13T23:58:25+08:00'));
  assert.ok(Math.abs((availability - publication) / (priceDots[0].x - publication) - actualRatio) < 1e-8);
  assert.match(html, /2026-10-13 23:58:25/);
  assert.match(html, /2026-10-14 01:28:17/);
  assert.equal(f.calls.length, 0);
});

test('an intraday interval of 180 seconds remains connected and a longer observation gap breaks the path', () => {
  const f = fixture(); f.draw(); f.click('aligned-mode', 'intraday');
  const html = f.html(), trace = html.match(/<path class="alignment-price" d="([^"]+)"/)[1];
  assert.equal(dots(html).length, 4);
  assert.deepEqual(trace.match(/[ML]/g), ['M', 'L', 'L', 'M']);
  assert.doesNotMatch(html, /超过180秒的观测缺口断线/);
  assert.equal(f.calls.length, 0);
});

test('clicking an original event synchronizes the detail citation, original clock and neighboring saved price', () => {
  const f = fixture(); f.draw(); f.click('aligned-event', 'archive-review');
  assert.match(detail(f.html()), /片段复核不等于市场叙事改变/);
  assert.doesNotMatch(detail(f.html()), /<blockquote>/);
  f.click('aligned-event', 'original-publication');
  assert.match(detail(f.html()), /原文发表 · 2026-10-13 23:58:25/);
  assert.match(detail(f.html()), /<blockquote>AI辅助研发不必然带来人员同步增长。<\/blockquote>/);
  assert.match(detail(f.html()), /href="https:\/\/example.org\/verified-article">核对原文/);
  assert.match(detail(f.html()), /前一\/当时：2026-10-13 15:00:00/);
  assert.match(detail(f.html()), /后一：暂无已保存行情/);
  assert.equal(f.calls.length, 0);
});

test('an event can show the preceding saved close outside a short chart window', () => {
  const value=research(),daily=value.alignment.modes.daily;
  daily.points=Array.from({length:6},(_,i)=>({at:`2026-10-${10+i}T15:00:00+08:00`,value:100+i}));
  daily.events=[{id:'early-event',kind:'source_publication',at:'2026-10-11T10:00:00+08:00',label:'早间发表'}];
  const f=fixture({value}),html=f.draw();
  assert.equal(dots(html).length,5);
  assert.match(detail(html),/前一\/当时：2026-10-10 15:00:00 · 99\.010（窗口首点100） · 图示范围外/);
  assert.match(detail(html),/后一：2026-10-11 15:00:00 · 100\.000/);
  assert.equal(f.calls.length,0);
});

test('keyboard activation and a price-point click update the shared detail without inventing source citations', () => {
  const f = fixture(); f.draw();
  assert.equal(f.key('project-availability', 'Enter'), true);
  assert.match(detail(f.html()), /本项目可得 · 2026-10-14 01:28:17/);
  f.click('aligned-mode', 'intraday'); f.click('aligned-at', '2026-10-14T14:09:30+08:00');
  assert.match(detail(f.html()), /行情观测时点 · 2026-10-14 14:09:30/);
  assert.match(detail(f.html()), /-2\.550%（相对昨收）/);
  assert.doesNotMatch(detail(f.html()), /<blockquote>|核对原文/);
  assert.equal(f.calls.length, 0);
});

test('switching ETF or narrative resets the shared cursor while retained same-context data preserves it', () => {
  const f = fixture(); f.draw(); f.click('aligned-mode', 'intraday');
  f.click('aligned-at', '2026-10-14T14:09:30+08:00');
  f.setResearch(research()); f.draw();
  assert.match(detail(f.html()), /行情观测时点 · 2026-10-14 14:09:30/);
  for (const next of [research('510300.SH'), research('510300.SH', 'narrative-two')]) {
    next.alignment.modes.intraday.events[0].at = '2026-10-14T13:30:00+08:00';
    f.setResearch(next); f.draw();
    assert.match(detail(f.html()), /原文发表 · 2026-10-14 13:30:00/);
    assert.doesNotMatch(detail(f.html()), /行情\/指标观测时点/);
    f.click('aligned-event', 'archive-review');
  }
  assert.equal(f.calls.length, 0);
});

test('the shared chart integrates with the existing per-context handwritten observation reasons without rewriting them', () => {
  const f = fixture({ integrateMonitor: true }); f.draw();
  assert.match(f.html(), /etf-research-disclosure"[^>]+ open>/);
  f.dispatch('input', { target: { id: 'etf-link-reason', value: '我手写的半导体观察理由，尚未确认。' } });
  f.click('aligned-event', 'archive-review');
  assert.match(f.html(), /我手写的半导体观察理由，尚未确认。/);
  f.setResearch(research('510300.SH', 'narrative-two')); f.draw();
  assert.doesNotMatch(f.html(), /我手写的半导体观察理由/);
  f.dispatch('input', { target: { id: 'etf-link-reason', value: '我手写的宽基观察理由。' } });
  f.click('aligned-mode', 'intraday');
  assert.match(f.html(), /我手写的宽基观察理由。/);
  f.setResearch(research()); f.draw();
  assert.match(f.html(), /我手写的半导体观察理由，尚未确认。/);
  assert.doesNotMatch(f.html(), /我手写的宽基观察理由。/);
  assert.equal(f.calls.length, 0);
});

test('unknown event, price and metric dates never produce a NaN SVG or a fabricated observation', () => {
  const value = research();
  for (const mode of Object.values(value.alignment.modes)) {
    mode.points = [{ at: null, value: 0 }, { at: 'bad-date', value: 1 }];
    mode.events = [{ id: 'unknown-source', kind: 'source_publication', at: null, label: '日期未知' }];
  }
  value.alignment.metrics.at(-1).points = [{ at: null, value: 2 }, { at: 'unavailable', value: 0 }];
  const f = fixture({ value }); const html = f.draw();
  assert.match(html, /当前没有可对齐的时点/);
  assert.doesNotMatch(html, /<svg|NaN|Infinity|alignment-price-dot|alignment-count"/);
  assert.equal(f.calls.length, 0);
});

function dailyPoint(date, extra = {}) {
  const point = { target_date: date, at: date + 'T22:00:00+08:00',
    observed_at: date + 'T21:01:00+08:00', feature_available_at: date + 'T22:00:00+08:00',
    eligible_daily_point: true, status: 'released_valid', T: 2, N: 5, value: 40,
    measurement_version: 'measurement-test-v1', contract_sha256: 'capture-test-contract',
    measurement_contract_sha256: 'measurement-test-contract', run_id: 'fixture-' + date,
    coverage: { candidate_rows: 80, supplier_listing_document_IDs: 70, captured_text_documents: 70, missing_text: 0 },
    ...extra };
  return point;
}
function withDailyPoints(points) {
  const value = research();
  value.alignment.preferred_metric = 'ai_labor_snapshot_share';
  value.alignment.metrics.push({ id: 'ai_labor_snapshot_share', name: '替代叙事讨论占比（日级样本）',
    unit: '%', chart_type: 'line', domain: [0, 100], ready: points.length > 0,
    points, reason: '只有已复核并释放的固定样本点进入曲线，缺失不补0。' });
  return value;
}
function metricDots(html) {
  return [...html.matchAll(/<circle class="alignment-metric-dot"[^>]*data-aligned-at="([^"]+)"[^>]*cx="([^"]+)"[^>]*cy="([^"]+)"/g)]
    .map(match => ({ at: match[1], x: Number(match[2]), y: Number(match[3]) }));
}
const metricPath = html => html.match(/<path class="alignment-metric-line" d="([^"]+)"/)[1];

test('unreleased daily sample has an explicit empty lane and never inherits the repaired 11/24 baseline', () => {
  const value = withDailyPoints([]); value.repaired_baseline = { T: 11, N: 24, value: 11 / 24 };
  const f = fixture({ value }), html = f.draw();
  assert.match(html, /value="ai_labor_snapshot_share" selected/);
  assert.match(html, /尚无合格并已释放的日级点 · 留空不代表0/);
  assert.doesNotMatch(html, /class="alignment-metric-dot"|class="alignment-metric-line"|class="alignment-count"/);
  assert.equal(f.calls.length, 0);
});

test('a single released zero-share point remains a genuine 0% dot on an independent 0–100% axis', () => {
  const f = fixture({ value: withDailyPoints([dailyPoint('2026-10-13', { T: 0, N: 24, value: 0 })]) });
  const html = f.draw(), points = metricDots(html);
  assert.equal(points.length, 1); assert.equal(points[0].y, 357);
  assert.deepEqual(metricPath(html).match(/[ML]/g), ['M']);
  assert.match(html, /100%<\/text>/); assert.match(html, /50%<\/text>/); assert.match(html, /0%<\/text>/);
  assert.match(detail(html), /相关讨论 0 \/ 24 篇/);
  assert.doesNotMatch(detail(html), /采集覆盖：/);
  assert.doesNotMatch(html, /NaN|Infinity/); assert.equal(f.calls.length, 0);
});

test('released consecutive daily observations connect without changing ETF normalization', () => {
  const f = fixture({ value: withDailyPoints([dailyPoint('2026-10-12'), dailyPoint('2026-10-13', { T: 3, value: 60 })]) });
  const html = f.draw();
  assert.deepEqual(metricPath(html).match(/[ML]/g), ['M', 'L']);
  assert.equal(metricDots(html).length, 2); assert.equal(dots(html).length, 5);
  assert.match(dots(html)[0].title, /100\.000（窗口首点100）/);
  assert.doesNotMatch(html, /class="alignment-count"/);
});

test('missing target days, either measurement version, capture contracts and explicit breaks remain visible gaps', () => {
  for (const extra of [
    { target_date: '2026-10-14', at: '2026-10-14T22:00:00+08:00', observed_at: '2026-10-14T21:00:00+08:00', feature_available_at: '2026-10-14T22:00:00+08:00' },
    { measurement_version: 'measurement-test-v2' }, { measurement_contract_sha256: 'other-measurement-contract' },
    { contract_sha256: 'other-capture-contract' }, { measurement_contract_sha256: null },
    { break_before: true }, { gap_before: true },
  ]) {
    const f = fixture({ value: withDailyPoints([dailyPoint('2026-10-12'), dailyPoint('2026-10-13', extra)]) });
    assert.deepEqual(metricPath(f.draw()).match(/[ML]/g), ['M', 'M']);
    assert.equal(metricDots(f.html()).length, 2);
  }
});

test('three released points preserve a missing-day gap and reconnect only the later consecutive pair', () => {
  const f = fixture({ value: withDailyPoints([
    dailyPoint('2026-10-10', { T: 0, value: 0 }), dailyPoint('2026-10-12'), dailyPoint('2026-10-13'),
  ]) });
  const html = f.draw();
  assert.equal(metricDots(html).length, 3);
  assert.deepEqual(metricPath(html).match(/[ML]/g), ['M', 'M', 'L']);
  assert.doesNotMatch(metricPath(html), /[CQST]/);
  assert.equal(f.calls.length, 0);
});

test('same-day delayed batch releases retain both valid dots but do not imply a continuous contemporaneous series', () => {
  const f = fixture({ value: withDailyPoints([
    dailyPoint('2026-10-12', { feature_available_at: '2026-10-14T12:00:00+08:00' }),
    dailyPoint('2026-10-13', { feature_available_at: '2026-10-14T13:00:00+08:00' }),
  ]) });
  const html = f.draw();
  assert.equal(metricDots(html).length, 2);
  assert.deepEqual(metricPath(html).match(/[ML]/g), ['M', 'M']);
  assert.doesNotMatch(html, /集中补审留断点/);
});

test('daily plotting fails closed on unreleased states, unknown denominators, fraction/percent errors and impossible clocks', () => {
  const invalid = [
    { eligible_daily_point: false }, { status: 'review_pending' }, { N: 0, T: 0, value: 0 },
    { T: 6, N: 5, value: 120 }, { value: .4 }, { T: null },
    { feature_available_at: '2026-10-13T20:00:00+08:00' },
    { feature_available_at: null }, { observed_at: null }, { target_date: '2026-02-30' },
  ].map(extra => dailyPoint('2026-10-13', extra));
  const f = fixture({ value: withDailyPoints(invalid) }); const html = f.draw();
  assert.equal(metricDots(html).length, 0); assert.equal(f.run('alignedData(researchFixture).metricRejectedPoints'),10);
  assert.match(html, /暂无可展示的叙事指标数据/);
  assert.doesNotMatch(html, /NaN|Infinity/);
});

test('a late release extends the shared axis after the last ETF quote instead of backfilling the target day', () => {
  const released = '2026-10-14T23:10:12+08:00';
  const value = withDailyPoints([dailyPoint('2026-10-13', { at: '2026-10-13T15:00:00+08:00', feature_available_at: released })]);
  const f = fixture({ value }), html = f.draw(), points = metricDots(html);
  assert.equal(points.length, 1); assert.equal(points[0].at, released);
  assert.ok(points[0].x > dots(html).at(-1).x);
  assert.match(detail(html), /发布 2026-10-14 23:10:12/);
  assert.match(detail(html), /采集日期 2026-10-13/);
  assert.match(detail(html), /指标在最新已保存ETF行情之后释放，尚无之后行情/);
  assert.match(detail(html), /后一：暂无已保存行情/);
});

test('a metric dot supports click and keyboard cursor detail without inventing original text citations', () => {
  const point = dailyPoint('2026-10-13');
  const f = fixture({ value: withDailyPoints([dailyPoint('2026-10-12'), point]) }); f.draw();
  f.click('aligned-event', 'original-publication');
  f.click('aligned-at', point.feature_available_at);
  assert.match(detail(f.html()), /相关讨论 2 \/ 5 篇/);
  assert.doesNotMatch(detail(f.html()), /<blockquote>|核对原文/);
  f.click('aligned-event', 'original-publication'); let prevented = false;
  f.dispatch('keydown', { key: 'Enter', target: { dataset: { alignedAt: point.feature_available_at },
    closest: selector => selector === '[data-aligned-at]' ? { dataset: { alignedAt: point.feature_available_at } } : null },
    preventDefault() { prevented = true; } });
  assert.equal(prevented, true); assert.match(detail(f.html()), /相关讨论 2 \/ 5 篇/);
  assert.equal(f.calls.length, 0);
});

test('a tracking metric point exposes its exact run audit with original texts and backend coverage field names', () => {
  const point = dailyPoint('2026-10-13', { coverage: { candidate_rows: 80, unique_documents: 66,
    body_captured: 66, missing_body: 0, unknown_membership: 0, prefix_search_complete: true } });
  const f = fixture({ value: withDailyPoints([point]) });
  f.run("page='tracking'"); const html = f.draw();
  assert.match(detail(html), /data-tracking-daily-review="fixture-2026-10-13">查看本日原文/);
  assert.doesNotMatch(detail(html), /固定检索页完整/);
  assert.equal(f.calls.length, 0);
});

test('daily ratio is not replicated in intraday mode and its preferred choice does not leak into another narrative', () => {
  const f = fixture({ value: withDailyPoints([dailyPoint('2026-10-13')]) }); f.draw();
  f.click('aligned-mode', 'intraday');
  assert.equal(metricDots(f.html()).length, 0); assert.doesNotMatch(f.html(), /class="alignment-metric-line"/);
  assert.doesNotMatch(f.html(), /id="alignment-metric"|叙事指标|alignment-unavailable|alignment-association/);
  f.click('aligned-mode', 'daily');
  f.setResearch(research('159995.SZ', 'another-narrative'));
  assert.match(f.draw(), /value="observed_documents" selected/);
  assert.equal(f.calls.length, 0);
});

test('an asynchronously arriving preferred metric applies once within the same narrative context', () => {
  const f = fixture();
  assert.match(f.draw(), /value="observed_documents" selected/);
  f.setResearch(withDailyPoints([dailyPoint('2026-10-13')]));
  assert.match(f.draw(), /value="ai_labor_snapshot_share" selected/);
  assert.equal(metricDots(f.html()).length, 1);
  f.nodes.set('alignment-metric', {}); f.run('bindAlignedDesk()');
  f.nodes.get('alignment-metric').onchange({ target: { value: 'observed_documents' } });
  f.setResearch(withDailyPoints([dailyPoint('2026-10-12'), dailyPoint('2026-10-13')]));
  assert.match(f.draw(), /value="observed_documents" selected/);
  assert.equal(metricDots(f.html()).length, 0);
  assert.equal(f.calls.length, 0);
});

test('intraday has no metric tools or archive lane, keeps exact source clocks, and restores the daily selection', () => {
  const f = fixture({ value: withDailyPoints([dailyPoint('2026-10-13')]) });
  let toolCalls = 0;
  f.context.renderMetricEvidenceTools = () => { toolCalls++; return '<button>文献依据验证标记</button>'; };
  f.draw(); f.run('alignmentDesk.window=20;alignmentDesk.manualMetric=true');
  const before = toolCalls;
  f.click('aligned-mode', 'intraday');
  const html = f.html(), data = f.run('alignedData(researchFixture)');
  assert.equal(data.metric, null); assert.equal(data.metricPoints.length, 0); assert.equal(data.metricRejectedPoints, 0);
  assert.equal(toolCalls, before);
  assert.match(html, /viewBox="0 0 960 370"/);
  assert.match(html, /ETF盘中行情与原文事件/);
  assert.doesNotMatch(html, /id="alignment-metric"|id="alignment-window"|文献依据验证标记|叙事指标|alignment-metric-note|alignment-unavailable|alignment-association|档案操作|archive-register|archive-review/);
  assert.match(html, /data-aligned-event="original-publication"/);
  assert.match(html, /data-aligned-event="project-availability"/);
  assert.match(html, /2026-10-13 23:58:25/);
  f.click('aligned-mode', 'daily');
  assert.match(f.html(), /value="ai_labor_snapshot_share" selected/);
  assert.match(f.html(), /value="20" selected/);
  assert.match(f.html(), /档案操作/);
  assert.equal(f.calls.length, 0);
});

test('intraday distinguishes missing prices, missing source events and a fully empty view without daily metric leakage', () => {
  for (const state of ['events_only', 'prices_only', 'empty']) {
    const value = withDailyPoints([dailyPoint('2026-10-13')]);
    if (state !== 'prices_only') value.alignment.modes.intraday.points = [];
    if (state !== 'events_only') value.alignment.modes.intraday.events = value.alignment.modes.intraday.events.filter(e => e.kind === 'register');
    const f = fixture({ value }); f.draw(); f.click('aligned-mode', 'intraday'); const html = f.html();
    assert.doesNotMatch(html, /NaN|Infinity|id="alignment-metric"|alignment-unavailable|alignment-metric-dot|alignment-count"/);
    if (state === 'events_only') {
      assert.match(html, /这个范围尚无所选ETF的已保存行情/);
      assert.match(html, /data-aligned-event="original-publication"/);
    } else if (state === 'prices_only') {
      assert.equal(dots(html).length, 4);
      assert.match(html, /尚无可定位的原文事件/);
    } else {
      assert.match(html, /当前没有已保存的盘中行情或可定位的原文事件/);
      assert.doesNotMatch(html, /<svg/);
    }
    assert.equal(f.calls.length, 0);
  }
});

test('a user choice before preferred metric arrival survives the async update and only a new context resets it', () => {
  const f = fixture(); f.draw();
  f.nodes.set('alignment-metric', {}); f.run('bindAlignedDesk()');
  f.nodes.get('alignment-metric').onchange({ target: { value: 'A_doc' } });
  f.setResearch(withDailyPoints([dailyPoint('2026-10-13')]));
  assert.match(f.draw(), /value="A_doc" selected/);
  assert.equal(metricDots(f.html()).length, 0);
  const next = withDailyPoints([dailyPoint('2026-10-13')]); next.symbol = '510300.SH';
  f.setResearch(next);
  assert.match(f.draw(), /value="ai_labor_snapshot_share" selected/);
  assert.equal(metricDots(f.html()).length, 1);
  assert.equal(f.calls.length, 0);
});
