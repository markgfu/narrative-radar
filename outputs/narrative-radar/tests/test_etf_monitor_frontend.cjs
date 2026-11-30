const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../frontend/etf-monitor.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

function fixture(handler, { initialize = false, trackingList } = {}) {
  let clock = Date.parse('2026-10-14T10:00:00+08:00'), timerId = 0;
  const timers = new Map(), calls = [], notices = [], events = new Map(), nodes = new Map();
  class ClockDate extends Date { static now() { return clock; } }
  const savedState = () => ({
    watchlist: [{ symbol: '159995.SZ', name: '半导体ETF' }], revision: 1,
    rules: { day_change_pct: 2, minute_change_pct: 0.5, version: 1 },
    quotes: [{ symbol: '159995.SZ', last: 1.01, previous_close: 1, change_pct: 1,
      quote_at: new Date(clock).toISOString(), acquired_at: new Date(clock).toISOString(),
      fresh: true, alert_eligible: true, observation_id: 'actual-saved-fixture' }],
    alerts: [], polling: { status: 'ok' },
  });
  const context = vm.createContext({
    Date: ClockDate, page: 'evidence', catalogue: { records: [] },
    $: id => nodes.get(id) || null,
    document: { hidden: false, addEventListener: (kind, fn) => {
      if (!events.has(kind)) events.set(kind, []); events.get(kind).push(fn);
    }, querySelectorAll: () => [] },
    window: { addEventListener: (kind, fn) => events.set(kind, [fn]) },
    setTimeout: (fn, delay) => { timers.set(++timerId, { fn, due: clock + delay, delay }); return timerId; },
    clearTimeout: id => timers.delete(id),
    guarded: fn => fn, render() {}, notice: (...args) => notices.push(args),
    esc: value => String(value ?? '').replaceAll('"', '&quot;'),
    fmt: value => value || '未知', link: () => '',
    api: (endpoint, args) => {
      calls.push({ endpoint, args });
      // Most cases explicitly control observations; one initialization-race
      // case lets the actual startup continue with a local mocked response.
      if (endpoint === '/api/etf/state' && !initialize) return new Promise(() => {});
      if (endpoint === '/api/tracking/list') return trackingList ? trackingList() : Promise.resolve({ items: [], watchlist: savedState().watchlist });
      return handler ? handler(endpoint, args, savedState) : Promise.resolve(savedState());
    },
  });
  vm.runInContext(source, context, { filename: 'etf-monitor.js' });
  for(const fn of events.get('DOMContentLoaded')||[])fn();
  const run = code => vm.runInContext(code, context);
  context.fixtureState = savedState(); run('etfDesk.state=fixtureState');
  return {
    run, context, calls, timers, notices, nodes, savedState,
    polls: () => calls.filter(c => c.endpoint === '/api/etf/poll'),
    state: () => JSON.parse(run('JSON.stringify(etfDesk.state)')),
    time: value => { clock = Date.parse(value); },
    emit: (kind, event) => { for (const fn of events.get(kind) || []) fn(event); },
    emitAsync: async (kind, event) => { for (const fn of events.get(kind) || []) await fn(event); },
    advance: async ms => {
      clock += ms;
      for (const [id, timer] of [...timers]) if (timer.due <= clock) {
        timers.delete(id); await timer.fn();
      }
    },
  };
}

test('saving collection settings opens the same theme in its prospective experiment', async () => {
  const topics = [{id:'first',title:'原主题'}, {id:'silicon',title:'硅料减产能否支撑价格'}];
  const original = {id:'original',standard_replay:true,topics};
  const config = {sources:['sina'], queries:['硅料 价格','多晶硅 减产'], article_urls:[]};
  const saved = {...original,id:'prospective',detail_only:true,
    topics:topics.map(t=>t.id==='silicon'?{...t,source_config:config}:t)};
  const f = fixture(async (endpoint,args) => {
    if(endpoint.endsWith('/list')) return {snapshots:[original],source_options:[{id:'sina',title:'新浪财经'}]};
    if(endpoint.endsWith('/watches')) return {items:[]};
    assert.equal(endpoint,'/api/etf/forecast-replay/configure-sources');
    assert.deepEqual(JSON.parse(JSON.stringify(args)),{id:'original',topic_id:'silicon',...config});
    return {snapshot:saved};
  });
  f.context.FormData = class {
    getAll(name){return name==='source'?config.sources:[];}
    get(name){return name==='queries'?' 硅料 价格 \r\n\n多晶硅 减产 ':'';}
  };
  const button = {disabled:false};
  f.context.submitEvent = {preventDefault(){},currentTarget:{querySelector:()=>button}};
  f.run("page='forecast'");
  await f.run('loadForecastReplay()');
  f.run("chooseForecastSnapshot('original','silicon')");
  await f.run('saveForecastSources(submitEvent)');
  assert.equal(f.run('forecastDesk.id'),'prospective');
  assert.equal(f.run('forecastDesk.topic'),'silicon');
  const form = f.run('renderForecastSources(forecastSnapshot())');
  assert.match(form,/新浪财经/);
  assert.match(form,/硅料 价格\n多晶硅 减产/);
  assert.equal(button.disabled,false);
  assert.equal(f.run('window.guestShare=true;renderForecastSources(forecastSnapshot())'),'');
});

test('forecast page reads weekend daily articles as context without opening a prediction receipt', async () => {
  const f = fixture((endpoint, args) => {
    assert.equal(endpoint, '/api/etf/forecast-columns/context');
    assert.equal(args.symbol, '159995.SZ');
    assert.equal(args.day, '2026-11-14');
    return Promise.resolve({symbol: args.symbol, day: args.day, context_only: true,
      items: [{title: '半导体产业周报', source_name: '已核来源', published_date: args.day,
        excerpt: '可定位的原文片段', daily_columns: [{id: 'report-1'}]}]});
  });
  f.time('2026-11-14T01:00:00+08:00');
  f.context.modal = (title, html) => {
    assert.equal(title, '栏目日报材料');
    assert.match(html, /value="2026-11-14"/);
    assert.match(html, /用于背景查阅/);
    f.nodes.set('dialog', {open: true});
    f.nodes.set('forecast-column-form', {elements: {day: {value: '2026-11-14'}}});
    f.nodes.set('forecast-column-materials', {innerHTML: ''});
  };
  f.context.sectorColumnReferenceButtons = refs => refs.map(ref => ref.id).join(',');
  f.run("page='forecast'; forecastDesk.items=[{id:'snapshot',asset:'159995.SZ'}]; forecastDesk.id='snapshot'");
  await f.run('openForecastColumnContext()');
  assert.match(f.nodes.get('forecast-column-materials').innerHTML, /半导体产业周报[\s\S]*可定位的原文片段[\s\S]*report-1/);
  assert.equal(f.calls.filter(call => call.endpoint.startsWith('/api/etf/forecast')).length, 1);
});

test('forecast page uses an explicit local replay and clears results when the narrative changes', async () => {
  const snapshot = {id:'frozen',title:'历史快照',asset:'159995.SZ',benchmark:'510300.SH',
    start:'2026-09-14',end:'2026-11-12',timing:'public_history',price_basis:'unadjusted_price',collection:'逐篇复核',
    topics:[{id:'ai',title:'AI 工作替代'},{id:'memory',title:'存储供需'}]};
  const f = fixture((endpoint,args) => {
    if(endpoint.endsWith('/list')) return Promise.resolve({snapshots:[snapshot]});
    if(endpoint.endsWith('/watches')) return Promise.resolve({items:[{id:'topic-local',title:'第三条叙事'}]});
    if(endpoint.endsWith('/run')) return Promise.resolve({
      snapshot,topic_id:args.topic_id,topic_title:'AI 工作替代',scope:args.scope,layout:args.layout,
      offset:args.offset,penalty:args.penalty,rows:[],folds:[],metrics:{zero:null},model_labels:{zero:'零收益'},
      documents:[],search_queries:[],coverage:{}
    });
    throw Error('Unexpected request '+endpoint);
  });
  f.run("page='forecast'");
  await f.run('loadForecastReplay()');
  const start=f.run('renderForecast()');
  assert.match(start,/<a class="forecast-back" href="#etfs">[^\n]*返回我的 ETF/);
  assert.match(start,/<details id="forecast-settings" class="forecast-settings"\s*>[\s\S]*下载候选底稿/);
  assert.equal(f.calls.filter(c=>c.endpoint.endsWith('/run')).length,0);
  await f.run('runForecastReplay()');
  assert.match(f.run('renderForecast()'),/AI 工作替代 · 回放结果/);
  f.nodes.set('forecast-topic',{});
  f.run('bindETFPage()');
  f.nodes.get('forecast-topic').onchange({target:{value:'memory'}});
  assert.doesNotMatch(f.run('renderForecast()'),/AI 工作替代 · 回放结果/);
});

test('date actions are scoped to the open narrative and reveal settlement only when ready', async () => {
  const snapshot = {id:'saved',title:'已复核快照',start:'2026-09-14',end:'2026-11-12',
    topics:[{id:'ai-work',title:'AI 工作替代'},{id:'memory-supply',title:'存储供需',source_config:{sources:['sina']}}]};
  const date='2026-11-12',quote={day:'2026-11-20',symbol:'159995.SZ',field:'close',ready:false};
  const common={day:date,freeze_at:'2026-11-13T21:00:00+08:00',maturity:'2026-11-20T15:00:00+08:00',
    entry:'2026-11-16',exit:'2026-11-20',price_basis:'unadjusted_price',offset:2,can_collect:true,
    sample_counts:{included:2,late:1},prospective_admitted:1,prospective_coverage:true,
    attempts:[],price_attempts:[],snapshot_reasons:[],candidates:[],market_missing:[],outcome_missing:[quote]};
  let row={...common,now:'2026-11-13T20:55:00+08:00'};
  let html='',title='';
  const f=fixture(async(endpoint,args)=>{
    if(endpoint.endsWith('/inspect'))return row;
    if(endpoint.endsWith('/freeze')){
      assert.equal(args.topic_id,'memory-supply');
      assert.equal(args.offset,2);
      assert.equal(args.historical,false);
      row={...row,frozen:{kind:'prospective',at:row.now,training:[],predictions:{zero:0},model_labels:{zero:'零收益'}}};
      return row.frozen;
    }
    if(endpoint.endsWith('/prices')){
      row={...row,outcome_missing:[]};
      return {filled:[quote]};
    }
    if(endpoint.endsWith('/settle')){
      row={...row,settled:{actual:1.5,errors:{zero:{absolute:1.5}}}};
      return row.settled;
    }
    throw Error('Unexpected request '+endpoint);
  });
  const dialog={open:false}, buttons=new Map();
  f.nodes.set('dialog',dialog);
  f.nodes.set('dialog-body',{querySelectorAll(selector){
    if(selector!=='[data-forecast-op]')return [];
    buttons.clear();
    for(const match of html.matchAll(/data-forecast-op="([^"]+)"/g))
      buttons.set(match[1],{dataset:{forecastOp:match[1]}});
    return [...buttons.values()];
  }});
  f.context.modal=(heading,markup)=>{title=heading;html=markup;dialog.open=true};
  f.context.fixtureSnapshot=snapshot;
  f.run("page='forecast';forecastDesk.items=[fixtureSnapshot];chooseForecastSnapshot(fixtureSnapshot.id,'memory-supply')");
  await f.run('openForecastOperations(fixtureSnapshot.end)');
  assert.match(title,/存储供需/);
  assert.match(html,/待冻结/);
  assert.match(html,/未到期/);
  assert.deepEqual([...buttons.keys()],['collect']);
  assert.doesNotMatch(html,/按原文链接历史回补/);
  row={...row,now:'2026-11-13T21:00:00+08:00',can_freeze_prospective:true};
  await f.run('loadForecastOperations(forecastOperationsView.current)');
  assert.match(html,/冻结并保存预测/);
  assert.match(html,/按原文链接历史回补/);
  await buttons.get('freeze').onclick();
  assert.match(html,/前瞻已冻结/);
  assert.match(html,/第五个交易日收盘后，才能核对/);
  assert.doesNotMatch(html,/结算评分/);
  row={...row,now:'2026-11-20T15:00:00+08:00',can_freeze_prospective:false,outcome_missing:[{...quote,ready:true}],
    candidates:[{id:'later',lane:'historical',title:'晚补示例',publisher:'示例来源',published_at:date}]};
  await f.run('loadForecastOperations(forecastOperationsView.current)');
  assert.match(html,/历史回补.*不计入前瞻样本/);
  assert.match(html,/缺行情/);
  assert.doesNotMatch(html,/结算评分/);
  await buttons.get('prices').onclick();
  await buttons.get('settle').onclick();
  assert.match(html,/实际收益差/);
  assert.match(html,/已评分/);
  assert.ok(f.calls.filter(c=>c.endpoint.includes('/forecast-operations/')).every(c=>c.args.day===date&&c.args.id==='saved'));
});

test('configured dates refresh past the freeze deadline and expose only historical backfill when missed', async () => {
  const day='2026-11-20', topic='silicon';
  const item={id:'solar',start:day,end:day,topics:[{id:topic,title:'硅料减产能否支撑价格',source_config:{sources:['sina']}}]};
  let row={day,topic_id:topic,strict_freeze:true,freeze_at:'2026-11-23T21:00:00+08:00',
    prospective_deadline:'2026-11-23T21:01:00+08:00',now:'2026-11-23T20:59:59.900+08:00',
    entry:'2026-11-24',exit:'2026-11-30',maturity:'2026-11-30T15:00:00+08:00',price_basis:'unadjusted_price',
    can_collect:true,can_freeze_prospective:false,freeze_missed:false,prospective_gaps:[],prospective_admitted:4,
    prospective_coverage:true,sample_counts:{},candidates:[],attempts:[],snapshot_reasons:[],price_attempts:[],market_missing:[],outcome_missing:[]};
  const f=fixture(async endpoint=>{assert.ok(endpoint.endsWith('/inspect'));return row});
  const dialog={open:false};
  let html='';
  f.nodes.set('dialog',dialog);
  f.nodes.set('dialog-body',{querySelectorAll:()=>[]});
  f.nodes.set('forecast-op-date',{});
  f.context.modal=(_,markup)=>{html=markup;dialog.open=true};
  f.context.snapshot=item;
  f.run("page='forecast';forecastDesk.items=[snapshot];chooseForecastSnapshot(snapshot.id,'silicon')");
  await f.run('openForecastOperations(snapshot.end)');
  assert.match(html,/待冻结/);
  row={...row,now:'2026-11-23T21:00:00.100+08:00',can_freeze_prospective:true};
  await f.advance(200);
  assert.match(html,/冻结并保存预测/);
  row={...row,now:row.prospective_deadline,can_freeze_prospective:false,freeze_missed:true};
  await f.advance(60000);
  assert.match(html,/已错过前瞻冻结，只能历史回补/);
  assert.match(html,/已有报道/);
  assert.match(html,/按原文链接历史回补/);
  assert.doesNotMatch(html,/待冻结|缺正文或采集记录|data-forecast-op="(?:freeze|settle|prices)"|待评分|未到期/);
  assert.equal(f.timers.size,0);
  row={...row,now:'2026-12-01T11:00:00+08:00'};
  await f.run('loadForecastOperations(forecastOperationsView.current)');
  assert.doesNotMatch(html,/待评分|data-forecast-op="settle"/);
  const frozen={kind:'historical_replay',at:row.now,training:[],predictions:{zero:0},model_labels:{zero:'零收益'}};
  row={...row,freeze_missed:false,frozen};
  await f.run('loadForecastOperations(forecastOperationsView.current)');
  assert.match(html,/历史回放预测/);
  assert.doesNotMatch(html,/待评分|data-forecast-op="settle"/);
  row={...row,strict_freeze:false};
  await f.run('loadForecastOperations(forecastOperationsView.current)');
  assert.match(html,/计算历史回放误差/);
  row={...row,settled:{actual:1,errors:{zero:{absolute:1}}}};
  await f.run('loadForecastOperations(forecastOperationsView.current)');
  assert.match(html,/历史回放已评分/);
  assert.match(html,/历史回放评分/);
  assert.doesNotMatch(html,/评分结果|结算评分/);
});

test('a local request failure immediately invalidates a previously fresh quote until success', async () => {
  let fail = true;
  const f = fixture((endpoint, args, state) => fail ? Promise.reject(new Error('offline')) : Promise.resolve(state()));
  assert.equal(f.run('quoteFresh(etfDesk.state.quotes[0])'), true);
  await f.run('pollETF()');
  const failed = f.state();
  assert.equal(failed.quotes[0].last, 1.01);
  assert.equal(failed.quotes[0].observation_id, 'actual-saved-fixture');
  assert.equal(failed.quotes[0].fresh, false);
  assert.equal(failed.quotes[0].alert_eligible, false);
  assert.equal(failed.polling.status, 'failed');
  assert.equal(f.run('quoteFresh(etfDesk.state.quotes[0])'), false);
  assert.equal(f.run('etfDesk.polling'), false);
  fail = false; await f.run('pollETF()');
  assert.equal(f.run('quoteFresh(etfDesk.state.quotes[0])'), true);
});

test('scheduling waits the complete 60000 ms and replaces rather than multiplies timers', async () => {
  const f = fixture(); f.run('scheduleETF();scheduleETF();scheduleETF()');
  assert.equal(f.timers.size, 1);
  assert.equal([...f.timers.values()][0].delay, 60000);
  await f.advance(59999); assert.equal(f.polls().length, 0);
  await f.advance(1); assert.equal(f.polls().length, 1);
  assert.equal(f.timers.size, 1);
  await f.advance(60000); assert.equal(f.polls().length, 2);
  f.run('etfDesk.enabled=false;scheduleETF()');
  assert.equal(f.timers.size, 0);
});

test('automatic ticks suppress quote requests while hidden, at lunch, after hours and on weekends', async () => {
  for (const [stamp, hidden] of [
    ['2026-10-14T10:00:00+08:00', true],
    ['2026-10-14T12:00:00+08:00', false],
    ['2026-10-14T16:00:00+08:00', false],
    ['2026-10-17T10:00:00+08:00', false],
  ]) {
    const f = fixture(); f.time(stamp); f.context.document.hidden = hidden;
    f.run('scheduleETF()'); await f.advance(60000);
    assert.equal(f.polls().length, 0, stamp + '/hidden=' + hidden);
  }
});

test('visibility resumption performs one quote request and an in-flight request blocks concurrent polls', async () => {
  const pending = deferred(); const f = fixture(() => pending.promise);
  f.context.document.hidden = true; f.emit('visibilitychange');
  assert.equal(f.polls().length, 0);
  f.context.document.hidden = false; f.emit('visibilitychange');
  f.emit('visibilitychange'); await f.run('pollETF()');
  assert.equal(f.polls().length, 1);
  assert.equal(f.run('etfDesk.polling'), true);
  pending.resolve(f.savedState()); await settle();
  assert.equal(f.run('etfDesk.polling'), false);
  assert.equal(f.timers.size, 1);
});

test('quote freshness rejects stale, future, unknown and host-invalidated timestamps', () => {
  const f = fixture();
  for (const [age, expected] of [[-5001, false], [-5000, true], [0, true], [180000, true], [180001, false]]) {
    f.context.probe = { fresh: true, quote_at: new Date(Date.parse('2026-10-14T10:00:00+08:00') - age).toISOString() };
    assert.equal(f.run('quoteFresh(probe)'), expected, 'age=' + age);
  }
  for (const probe of [{ fresh: true, quote_at: null }, { fresh: true, quote_at: 'unknown' },
    { fresh: false, quote_at: '2026-10-14T10:00:00+08:00' }]) {
    f.context.probe = probe; assert.equal(f.run('quoteFresh(probe)'), false);
  }
});

test('freshness and eligibility are separately displayed rather than treating fresh as alert-ready', () => {
  const f = fixture(); f.run('etfDesk.state.quotes[0].alert_eligible=false');
  assert.match(f.run('quotePanel()'), /新鲜报价 · 提醒资格不足/);
  f.run('etfDesk.state.quotes[0].alert_eligible=true');
  assert.match(f.run('quotePanel()'), /新鲜报价 · 可判断规则/);
});

test('raw threshold drafts and per-ETF narrative reasons survive successful and failed monitoring reads', async () => {
  let fail = false;
  const f = fixture((endpoint, args, state) => fail ? Promise.reject(new Error('offline')) : Promise.resolve(state()));
  f.nodes.set('etf-day-threshold', { value: '1.' });
  f.nodes.set('etf-minute-threshold', { value: '0.75' });
  f.emit('input', { target: { id: 'etf-day-threshold' } });
  f.run("etfDesk.research={selected_narrative:{narrative_id:'narrative-test'}}");
  f.emit('input', { target: { id: 'etf-link-reason', value: '我正在手写的研究理由' } });
  await f.run('pollETF()'); fail = true; await f.run('pollETF()');
  assert.equal(f.run('etfDesk.ruleDraft.day_change_pct'), '1.');
  assert.equal(f.run('etfDesk.ruleDraft.minute_change_pct'), '0.75');
  assert.equal(f.run("etfDesk.linkDrafts.get('159995.SZ/narrative-test')"), '我正在手写的研究理由');
  const html = f.run('renderETFRules()');
  assert.match(html, /value="1\."/);
  assert.match(html, /id="etf-day-threshold"[^>]*max="30"/);
  assert.match(html, /id="etf-minute-threshold"[^>]*max="10"/);
});

test('intraday chart places unequal observation gaps using actual supplier timestamps', () => {
  const f = fixture(); f.context.history = { rows: [
    { quote_at: '2026-10-14T10:00:00+08:00', last: 1.0 },
    { quote_at: '2026-10-14T10:01:00+08:00', last: 1.01 },
    { quote_at: '2026-10-14T10:05:00+08:00', last: 1.02 },
  ] };
  const html = f.run('liveChart(history)');
  const positions = [...html.matchAll(/<circle cx="([\d.]+)"/g)].map(m => Number(m[1]));
  assert.deepEqual(positions, [45, 205, 845]);
  assert.match(html, /3个真实报价时点/);
  assert.equal(f.polls().length, 0);
});

test('crossing into the 11:30 lunch break recomputes the ETF detail badge without a quote request', async () => {
  const f = fixture(), panels = [];
  f.time('2026-10-14T11:29:50+08:00');
  f.context.fixtureState = f.savedState(); f.run("etfDesk.state=fixtureState;page='etfs'");
  f.context.render = () => panels.push(f.run('quotePanel()'));
  assert.match(f.run('quotePanel()'), /新鲜报价 · 可判断规则/);
  f.run('scheduleETF()'); await f.advance(10000);
  // Timestamp age is still fresh; the current session has nevertheless ended.
  assert.equal(f.run('quoteFresh(etfDesk.state.quotes[0])'), true);
  assert.doesNotMatch(f.run('quotePanel()'), /可判断规则/);
  await f.advance(50000);
  assert.equal(f.polls().length, 0);
  assert.equal(panels.length, 1);
  assert.match(panels[0], /新鲜报价 · 提醒资格不足/);
  assert.doesNotMatch(panels[0], /可判断规则/);
});

test('a nontrading 16:00 tick renders the retained stale quote as ineligible without networking', async () => {
  const f = fixture(), panels = [];
  f.time('2026-10-14T14:59:50+08:00');
  f.context.fixtureState = f.savedState(); f.run("etfDesk.state=fixtureState;page='etfs'");
  f.context.render = () => panels.push(f.run('quotePanel()'));
  f.time('2026-10-14T15:59:00+08:00'); f.run('scheduleETF()');
  await f.advance(60000);
  assert.equal(f.polls().length, 0);
  assert.equal(panels.length, 1);
  assert.match(panels[0], /当前不具备提醒条件/);
  assert.doesNotMatch(panels[0], /可判断规则|新鲜报价/);
  assert.equal(f.state().quotes[0].last, 1.01);
  assert.equal(f.timers.size, 1);
});

test('offhours startup selects the first narrative from local research records without a quote poll, while an explicit clear stays cleared', async () => {
  const records = [{ narrative_id: 'first-saved-narrative', title: '首篇已建档叙事' }];
  const f = fixture((endpoint, args, state) => {
    if (endpoint === '/api/etf/research') return Promise.resolve({
      symbol: args.symbol, records,
      selected_narrative: args.narrative_id ? { narrative_id: args.narrative_id, title: records[0].title } : null,
    });
    return Promise.resolve(state());
  }, { initialize: true });
  // Initialization is awaiting its mocked state response. Catalogue has not
  // arrived yet, as can happen when the browser opens directly on My ETFs
  // after the trading session. Monitoring remains enabled, so it must be
  // the session clock, rather than a disabled toggle, that prevents polling.
  f.time('2026-10-14T16:00:00+08:00');
  f.run("page='etfs';catalogue=null");
  await settle();
  const requests = () => f.calls.filter(call => call.endpoint === '/api/etf/research');
  assert.equal(requests().length, 2);
  assert.equal(requests()[0].args.narrative_id, undefined);
  assert.equal(requests()[1].args.narrative_id, 'first-saved-narrative');
  assert.equal(f.polls().length, 0);
  assert.equal(f.run('etfDesk.enabled'), true);
  assert.match(f.run('etfNarrativeSelector()'), /首篇已建档叙事/);
  assert.match(f.run('etfNarrativeSelector()'), /value="first-saved-narrative" selected/);
  assert.deepEqual(f.calls.map(call => call.endpoint), ['/api/etf/state', '/api/etf/research', '/api/tracking/list', '/api/etf/research', '/api/tracking/list']);

  f.nodes.set('etf-narrative-select', {}); f.run('bindETFPage()');
  await f.nodes.get('etf-narrative-select').onchange({ target: { value: '' } });
  await f.run('pollETF()'); await f.run('loadETFResearch()');
  assert.equal(requests().length, 5);
  assert.equal(f.polls().length, 1); // Explicit manual mocked refresh only.
  assert.ok(requests().slice(2).every(call => !Object.hasOwn(call.args, 'narrative_id')));
  assert.doesNotMatch(f.run('etfNarrativeSelector()'), /value="first-saved-narrative" selected/);
  assert.equal(f.run('etfDesk.narrativeChoice'), null);
  assert.equal(f.context.catalogue, null);
  assert.ok(f.calls.every(call => ['/api/etf/state', '/api/etf/poll', '/api/etf/research', '/api/tracking/list'].includes(call.endpoint)));
});

const workspaceResearch = (symbol = '159995.SZ', narrative = 'narrative-one', revision = 7) => ({
  symbol, catalogue_revision: revision, as_of: '2026-10-15T10:00:00+08:00', research_as_of: '2026-10-14T21:00:00+08:00',
  selected_narrative: narrative ? { narrative_id: narrative, title: '已保存的解释', version: 2 } : null,
  records: [{ narrative_id: 'narrative-one', title: '已保存的解释' }],
  source_events: [], narrative_events: [], observation_links: [],
});
function setupWorkspace(f, value = workspaceResearch()) {
  f.context.workspaceValue = value;
  f.run("page='etfs';etfDesk.research=workspaceValue;etfDesk.narrativeChoice=workspaceValue.selected_narrative?.narrative_id||null");
  f.nodes.set('etf-link-reason', { value: '我想验证业务联系', dataset: { etfLinkKey: value.symbol + '/' + value.selected_narrative?.narrative_id } });
  f.nodes.set('etf-link-form', {});
  f.nodes.set('etf-selected', {});
  f.run('bindETFPage()');
}

test('my ETFs embeds saved narrative hypotheses, shared observation and versioned reasoning without a linkage navigation step', () => {
  const f = fixture(), r = workspaceResearch();
  r.observation_links = [{ narrative_id: 'narrative-one', title: '我关注的解释', reason: '待验证的业务联系', recorded_at: r.as_of, status: 'hypothesis_pending_exposure_review' }];
  setupWorkspace(f, r); f.context.renderAlignedDesk = () => '<section>复用同轴观察</section>';
  const html = f.run('renderETFMonitor()');
  assert.match(html, /<h1>我的ETF<\/h1>/);
  assert.match(html, /相关叙事/); assert.match(html, /我关注的解释/); assert.match(html, /复用同轴观察/);
  assert.match(html, /保存关联理由/); assert.match(html, /目录 v7/);
  assert.match(html, /data-etf-narrative-open="narrative-one"/);
  assert.doesNotMatch(html, /data-page="linkage"/);
  assert.doesNotMatch(html, /etf-rules-form|etf-monitor-enable|data-etf-manage/); assert.doesNotMatch(html, /data-etf-fold="setup"|提醒口径|研究方法与实验/);
  assert.equal(f.calls.filter(c => c.endpoint !== '/api/etf/state').length, 0);
});

test('ETF source history uses the shared archive entry and keeps source times and chart events', () => {
  const f = fixture(), research = workspaceResearch();
  research.source_events = [{title:'已存新闻', published_at:'2026-10-13T23:58:25+08:00', available_at:'2026-10-14T01:28:17+08:00'}];
  research.narrative_events = [{kind:'register', recorded_at:'2026-10-14T03:00:00+08:00', version:2}];
  setupWorkspace(f, research);
  f.context.renderAlignedDesk = value => {
    assert.equal(value.narrative_events.length, 1);
    return '<div>图表的档案事件</div>';
  };
  const html = f.run('renderETFResearchWorkspace()');
  assert.match(html, /data-record-history="narrative-one">档案版本与历史记录/);
  assert.match(html, /已存新闻[\s\S]*2026-10-13T23:58:25[\s\S]*2026-10-14T01:28:17/);
  assert.match(html, /图表的档案事件/);
  assert.doesNotMatch(html, /2026-10-14T03:00:00|class="timeline"/);
  setupWorkspace(f, workspaceResearch('159995.SZ', null));
  assert.doesNotMatch(f.run('renderETFSourceHistory(workspaceValue)'), /data-record-history/);
});

test('the ETF page puts market and analysis before optional research without removing the original workflow', () => {
  const f=fixture();setupWorkspace(f);f.context.renderETFAnalytics=()=>'<section id="analysis-order">分析主区</section>';f.context.renderSeedHint=()=>'<section id="materials-order">材料操作</section>';
  const html=f.run('renderETFMonitor()');
  assert.ok(html.indexOf('etf-quote-detail')<html.indexOf('analysis-order'));
  assert.ok(html.indexOf('analysis-order')<html.indexOf('id="etf-alert-history"'));
  assert.ok(html.indexOf('id="etf-alert-history"')<html.indexOf('data-etf-fold="materials:159995.SZ"'));
  assert.match(html,/data-etf-fold="research:159995.SZ"\s*>/);
  assert.match(html,/id="etf-link-form"/);assert.match(html,/id="etf-narrative-select"/);assert.match(html,/材料操作/);
  f.emit('toggle',{target:{dataset:{etfFold:'research:159995.SZ'},open:true}});
  assert.match(f.run('renderETFResearchFold()'),/data-etf-fold="research:159995.SZ" open>/);
  assert.equal(f.calls.filter(call=>call.endpoint!=='/api/etf/state').length,0);
});

test('research disclosure brings unsaved reasons, pending saves and incomplete reads back into view', () => {
  const f=fixture();setupWorkspace(f);const folded=/data-etf-fold="research:159995.SZ" open>/;
  f.run("etfDesk.linkDrafts.set('159995.SZ/narrative-one','新的手写理由')");assert.match(f.run('renderETFResearchFold()'),folded);assert.match(f.run('renderETFResearchFold()'),/有未保存的关联理由/);
  f.run("etfDesk.linkDrafts.clear();etfDesk.savingLinks.add('159995.SZ/narrative-one')");assert.match(f.run('renderETFResearchFold()'),folded);assert.match(f.run('renderETFResearchFold()'),/正在保存关联理由/);
  f.run("etfDesk.savingLinks.clear();etfDesk.trackingListError='个人观察未读出'");assert.match(f.run('renderETFResearchFold()'),folded);assert.match(f.run('renderETFResearchFold()'),/部分资料暂不可用/);
  f.run("etfDesk.trackingListError=null;etfDesk.ruleDraft={day_change_pct:'2.0',minute_change_pct:'0.5'}");assert.match(f.run('renderETFRules()'),/id="etf-rules-status" >有未保存的修改/);
});

test('collection disclosure keeps in-progress jobs and errors visible while resting batches stay collapsed', () => {
  const f=fixture();f.context.renderSeedHint=()=>'<section>原有采集按钮与进度</section>';f.context.seedJob=()=>({symbol:'159995.SZ',state:'completed'});f.context.seedBusy=()=>false;f.context.seedStates={completed:'本批读取结束'};f.context.seedDesk={listLoaded:true,startErrors:new Map(),listError:null};
  assert.match(f.run('renderETFMaterialsFold()'),/data-etf-fold="materials:159995.SZ"\s*>/);
  assert.match(f.run('renderETFMaterialsFold()'),/本批读取结束/);
  f.context.seedBusy=()=>true;assert.match(f.run('renderETFMaterialsFold()'),/data-etf-fold="materials:159995.SZ" open>/);assert.match(f.run('renderETFMaterialsFold()'),/正在收集/);
  f.context.seedBusy=()=>false;f.context.seedDesk.listError='读取未完成';assert.match(f.run('renderETFMaterialsFold()'),/data-etf-fold="materials:159995.SZ" open>/);assert.match(f.run('renderETFMaterialsFold()'),/原有采集按钮与进度/);
});

test('unread alerts remain visible beyond thirty acknowledged rows and history choices survive rerenders', () => {
  const f=fixture();f.context.historyRows=Array.from({length:35},(_,i)=>({id:'read-'+i,symbol:'159995.SZ',status:'acknowledged',rule_type:'day_change_pct',value_pct:2,threshold_pct:2}));
  f.run("etfDesk.state.alerts=historyRows.concat([{id:'unread-after-history',name:'不应遗漏',symbol:'159995.SZ',status:'new',value_pct:-3,threshold_pct:2}])");
  let html=f.run('renderAlerts()');assert.match(html,/1 条未读/);assert.match(html,/data-etf-ack="unread-after-history"/);assert.ok(html.indexOf('unread-after-history')<html.indexOf('data-etf-fold="alert-history"'));
  assert.match(html,/已读记录 · 35 条（展示最近30条）/);assert.doesNotMatch(html,/data-etf-ack="read-30"/);
  assert.match(html,/data-etf-fold="alert-history"\s*>/);f.emit('toggle',{target:{dataset:{etfFold:'alert-history'},open:true}});assert.match(f.run('renderAlerts()'),/data-etf-fold="alert-history" open>/);
  f.run('etfDesk.state.alerts=[]');html=f.run('renderAlerts()');assert.match(html,/当前没有未读提醒/);assert.doesNotMatch(html,/条未读/);
});
test('association reasoning starts collapsed and keeps the reader-chosen fold state separately for each ETF and narrative', () => {
  const f = fixture(); setupWorkspace(f);
  let html=f.run('renderETFLinkForm(workspaceValue)');
  assert.match(html,/data-etf-fold="link:159995.SZ\/narrative-one"\s*>/);
  assert.match(html,/记录你为什么关注这个叙事与这只ETF的联系，便于以后核对。/);
  assert.match(html,/已保存的解释/);assert.match(html,/半导体ETF · 159995.SZ/);
  f.emit('toggle',{target:{dataset:{etfFold:'link:159995.SZ/narrative-one'},open:true}});
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/data-etf-fold="link:159995.SZ\/narrative-one" open>/);
  f.emit('toggle',{target:{dataset:{etfFold:'link:159995.SZ/narrative-one'},open:false}});
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/data-etf-fold="link:159995.SZ\/narrative-one"\s*>/);
  f.context.otherValue=workspaceResearch('510300.SH','narrative-two');
  assert.match(f.run('renderETFLinkForm(otherValue)'),/data-etf-fold="link:510300.SH\/narrative-two"\s*>/);
  assert.equal(f.calls.filter(call=>call.endpoint!=='/api/etf/state').length,0);
});
test('saved reasoning is editable without auto-expansion while actual drafts and pending saves remain accessible', () => {
  const f=fixture(),value=workspaceResearch();value.observation_links=[{narrative_id:'narrative-one',reason:'原有的关联理由'}];setupWorkspace(f,value);
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/data-etf-fold="link:159995.SZ\/narrative-one"\s*>/);
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/>原有的关联理由<\/textarea>/);
  f.run("etfDesk.linkDrafts.set('159995.SZ/narrative-one','尚未保存的新理由')");
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/data-etf-fold="link:159995.SZ\/narrative-one" open>/);
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/尚未保存的新理由<\/textarea>/);
  f.emit('toggle',{target:{dataset:{etfFold:'link:159995.SZ/narrative-one'},open:false}});
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/data-etf-fold="link:159995.SZ\/narrative-one"\s*>/);
  f.run("etfDesk.savingLinks.add('159995.SZ/narrative-one')");
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/data-etf-fold="link:159995.SZ\/narrative-one" open>/);
  assert.match(f.run('renderETFLinkForm(workspaceValue)'),/button disabled>正在保存/);
});

test('switching ETFs rejects late previous success and failure while preserving the previous reason under its own context', async () => {
  for (const oldFails of [false, true]) {
    const first = deferred(), second = deferred(); let reads = 0;
    const f = fixture(endpoint => endpoint === '/api/etf/research' ? (++reads === 1 ? first.promise : second.promise) : null);
    setupWorkspace(f); f.run("etfDesk.state.watchlist.push({symbol:'510300.SH',name:'宽基ETF'})");
    const oldRead = f.run('loadETFResearch()');
    const newRead = f.nodes.get('etf-selected').onchange({ target: { value: '510300.SH' } });
    assert.equal(f.run('etfDesk.research'), null);
    second.resolve(workspaceResearch('510300.SH')); await newRead;
    if (oldFails) first.reject(new Error('旧ETF读取失败')); else first.resolve(workspaceResearch());
    await oldRead;
    assert.equal(f.run('etfDesk.research.symbol'), '510300.SH');
    assert.equal(f.run('etfDesk.researchError'), null);
    assert.equal(f.run("etfDesk.linkDrafts.get('159995.SZ/narrative-one')"), '我想验证业务联系');
  }
});

test('a mismatched research response cannot display the wrong ETF or narrative and cannot authorize saving', async () => {
  for (const mismatch of [workspaceResearch('510300.SH'), workspaceResearch('159995.SZ', 'narrative-other')]) {
    const f = fixture(endpoint => endpoint === '/api/etf/research' ? Promise.resolve(mismatch) : null);
    f.run("page='etfs';etfDesk.narrativeChoice='narrative-one'"); await f.run('loadETFResearch()');
    assert.equal(f.run('etfDesk.research'), null);
    assert.match(f.run('etfDesk.researchError'), /不一致/);
    assert.doesNotMatch(f.run('renderETFMonitor()'), /id="etf-link-form"/);
  }
});

test('a same-context failed refresh retains its dated snapshot and blocks saving until the current version is reloaded', async () => {
  const f = fixture(endpoint => endpoint === '/api/etf/research' ? Promise.reject(new Error('离线')) : null);
  setupWorkspace(f); await f.run('loadETFResearch()');
  assert.equal(f.run('etfDesk.research.catalogue_revision'), 7);
  assert.equal(f.run('etfDesk.researchStale'), true);
  assert.match(f.run('renderETFMonitor()'), /上次快照，暂不能保存关联/);
  await assert.rejects(f.nodes.get('etf-link-form').onsubmit({ preventDefault() {} }), /版本已变化/);
  assert.equal(f.calls.filter(c => c.endpoint === '/api/etf/link').length, 0);
});

test('saving uses the displayed catalogue revision and keeps a reason edited while that save is pending', async () => {
  const pending = deferred();
  const f = fixture((endpoint, args) => endpoint === '/api/etf/link' ? pending.promise : Promise.resolve(workspaceResearch(args.symbol, args.narrative_id)));
  setupWorkspace(f); f.run('catalogue.revision=20');
  const saving = f.nodes.get('etf-link-form').onsubmit({ preventDefault() {} });
  const link = f.calls.find(c => c.endpoint === '/api/etf/link');
  assert.equal(link.args.expected_catalogue_revision, 7);
  assert.equal(link.args.reason, '我想验证业务联系');
  f.nodes.get('etf-link-reason').value = '继续补充的新理由';
  f.emit('input', { target: { id: 'etf-link-reason', value: '继续补充的新理由', dataset: { etfLinkKey: '159995.SZ/narrative-one' } } });
  pending.resolve({ id: 'saved-one' }); await saving;
  assert.equal(f.run("etfDesk.linkDrafts.get('159995.SZ/narrative-one')"), '继续补充的新理由');
  assert.equal(f.run('etfDesk.savingLinks.size'), 0);
});

test('a completed save for a previous ETF does not refresh or clear the newly selected ETF draft', async () => {
  const pending = deferred();
  const f = fixture(endpoint => endpoint === '/api/etf/link' ? pending.promise : null);
  setupWorkspace(f); const saving = f.nodes.get('etf-link-form').onsubmit({ preventDefault() {} });
  f.run("etfDesk.state.watchlist.push({symbol:'510300.SH',name:'宽基ETF'});etfDesk.selected='510300.SH'");
  f.context.workspaceValue = workspaceResearch('510300.SH', 'narrative-two');
  f.run("etfDesk.research=workspaceValue;etfDesk.narrativeChoice='narrative-two';etfDesk.linkDrafts.set('510300.SH/narrative-two','宽基的新草稿')");
  f.nodes.set('etf-link-reason', { value: '宽基的新草稿', dataset: { etfLinkKey: '510300.SH/narrative-two' } });
  pending.resolve({ id: 'saved-old-context' }); await saving;
  assert.equal(f.calls.filter(c => c.endpoint === '/api/etf/research').length, 0);
  assert.equal(f.run("etfDesk.linkDrafts.get('510300.SH/narrative-two')"), '宽基的新草稿');
  assert.equal(f.nodes.get('etf-link-reason').value, '宽基的新草稿');
});

test('ETF workspace navigation selects an existing watch and narrative through local research reads only', async () => {
  const f = fixture((endpoint, args) => Promise.resolve(workspaceResearch(args.symbol, args.narrative_id)));
  f.context.location = { hash: '#tracking/topic-one' };
  const paths = []; f.context.history = { pushState(_state, _title, hash) { paths.push(hash); f.context.location.hash = hash; } };
  f.run("etfDesk.state.watchlist.push({symbol:'510300.SH',name:'宽基ETF'})");
  assert.equal(await f.run("openETFWorkspace('510300.SH','narrative-two')"), true);
  assert.deepEqual(paths, ['#etfs']); assert.equal(f.run('page'), 'etfs');
  assert.equal(f.run('etfDesk.research.symbol'), '510300.SH');
  assert.equal(f.run('etfDesk.research.selected_narrative.narrative_id'), 'narrative-two');
  assert.equal(await f.run("openETFWorkspace('159995.SZ','narrative-one')"), true);
  assert.deepEqual(paths, ['#etfs']); // Selecting another ETF on this page does not add the same history entry.
  assert.equal(f.run('etfDesk.research.symbol'), '159995.SZ');
  assert.equal(await f.run("openETFWorkspace('512480.SH')"), false);
  assert.deepEqual(f.calls.filter(c => c.endpoint !== '/api/etf/state').map(c => c.endpoint), ['/api/etf/research', '/api/tracking/list', '/api/etf/research', '/api/tracking/list']);
});

test('related narrative actions use the unified detail opener and retain an explicit ID in the fallback route', async () => {
  const f = fixture(), opened = []; f.context.openNarrativeWorkspace = async (id, options) => opened.push({ id, options });
  f.context.location = { hash: '' };
  f.run("etfDesk.state.watchlist.push({symbol:'510300.SH',name:'宽基ETF'});etfDesk.selected='510300.SH'");
  const target = { dataset: { etfNarrativeOpen: 'narrative-one' }, closest(selector) { return selector === '[data-etf-narrative-open]' ? this : null; } };
  f.emit('click', { target }); await settle(); assert.deepEqual(JSON.parse(JSON.stringify(opened)), [{ id: 'narrative-one', options: { symbol: '510300.SH', tab: 'overview' } }]);
  delete f.context.openNarrativeWorkspace;
  f.emit('click', { target }); await settle(); assert.equal(f.context.location.hash, 'tracking/narrative-one');
  assert.equal(f.calls.filter(c => c.endpoint !== '/api/etf/state').length, 0);
});

function topicView(id = 'topic-one', symbol = '159995.SZ') {
  return {
    watch: { id, kind: 'topic', title: 'AI会替代人类工作', revision: 2, symbols: [symbol, '510300.SH'], reason: '我保存的岗位变化观察理由', updated_at: '2026-10-14T16:00:00+08:00' },
    evidence_watch: { revision: 2 }, definition_stale: false,
    scan: { id: 'scan-one', definition_revision: 2, evidence_cutoff: '2026-10-14T15:59:00+08:00', created_at: '2026-10-14T16:00:00+08:00' },
    etf_links: [{ symbol, reason: '我保存的岗位变化观察理由' }],
    etf_alignment: { symbol, modes: { daily: { points: [{ at: '2026-10-13T15:00:00+08:00', value: 100 }], events: [] }, intraday: { points: [], events: [] } } },
    evidence: [], timeline: { archive_events: [], unknown_dates: [] },
    association: { correlation: null, reason: '尚无连续可比指标' },
  };
}
function installTrackingAdapter(f) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../frontend/narrative-tracking.js'), 'utf8'), f.context, { filename: 'narrative-tracking.js' });
}

test('my ETFs merges a saved personal topic and uses its actual shared-axis adapter without catalogue link submission', async () => {
  const v = topicView();
  const f = fixture((endpoint, args) => Promise.resolve(endpoint === '/api/tracking/view' ? v : workspaceResearch(args.symbol, args.narrative_id || null)), {
    trackingList: () => Promise.resolve({ items: [v.watch], watchlist: [] }),
  });
  f.run("page='etfs';etfDesk.narrativeChoice='topic-one'"); installTrackingAdapter(f);
  await f.run('loadETFResearch()');
  assert.equal(f.run('etfDesk.research.selected_narrative.kind'), 'topic');
  assert.equal(f.run('etfDesk.research.alignment.modes.daily.points[0].at'), '2026-10-13T15:00:00+08:00');
  assert.equal(f.run('etfDesk.research.research_as_of'), v.scan.evidence_cutoff);
  const html = f.run('renderETFMonitor()');
  assert.match(html, /AI会替代人类工作/); assert.match(html, /个人观察假说/);
  assert.match(html, /data-etf-topic-edit="topic-one"/); assert.doesNotMatch(html, /id="etf-link-form"/);
  assert.match(f.run('etfNarrativeSelector()'), /个人观察 · AI会替代人类工作/);
  await assert.rejects(f.run('saveETFObservation({preventDefault(){}},etfDesk.research)'), /版本已变化/);
  assert.equal(f.calls.filter(c => c.endpoint === '/api/etf/link').length, 0);
  const researchCall = f.calls.find(c => c.endpoint === '/api/etf/research');
  assert.equal(researchCall.args.narrative_id, undefined);
  assert.deepEqual(JSON.parse(JSON.stringify(f.calls.find(c => c.endpoint === '/api/tracking/view').args)), { id: 'topic-one', symbol: '159995.SZ' });
  assert.equal(f.run('trackingDesk.symbol'), null); // The adapter did not select anything in the narrative workspace.
});

test('a failed personal-topic listing reports incomplete coverage while registered research and versioned saving stay available', async () => {
  const f = fixture((endpoint, args) => Promise.resolve(workspaceResearch(args.symbol, args.narrative_id)), {
    trackingList: () => Promise.reject(new Error('观察清单离线')),
  });
  f.run("page='etfs';etfDesk.narrativeChoice='narrative-one'"); await f.run('loadETFResearch()');
  assert.equal(f.run('etfDesk.research.selected_narrative.narrative_id'), 'narrative-one');
  assert.equal(f.run('etfDesk.researchError'), null);
  const html = f.run('renderETFMonitor()');
  assert.match(html, /当前列表可能不完整/); assert.match(html, /观察清单离线/); assert.match(html, /id="etf-link-form"/);
});

test('late topic view success or failure and its old listing cannot replace a subsequently selected registered narrative', async () => {
  for (const oldFails of [false, true]) {
    const oldView = deferred(), oldList = deferred(), v = topicView(); let lists = 0;
    const f = fixture((endpoint, args) => endpoint === '/api/tracking/view' ? oldView.promise : Promise.resolve(workspaceResearch(args.symbol, args.narrative_id || null)), {
      trackingList: () => ++lists === 1 ? oldList.promise : Promise.resolve({ items: [topicView('topic-new').watch], watchlist: [] }),
    });
    f.run("page='etfs';etfDesk.narrativeChoice='topic-one'"); installTrackingAdapter(f);
    const previous = f.run('loadETFResearch()');
    await f.run("chooseETFNarrative('narrative-one')");
    oldList.resolve({ items: [v.watch], watchlist: [] });
    if (oldFails) oldView.reject(new Error('旧观察失败')); else oldView.resolve(v);
    await previous;
    assert.equal(f.run('etfDesk.research.selected_narrative.narrative_id'), 'narrative-one');
    assert.equal(f.run('etfDesk.researchError'), null);
    assert.equal(f.run('etfDesk.trackingItems[0].id'), 'topic-new');
  }
});

test('topic results with a mismatched ID, mismatched ETF or removed current association cannot enter the ETF workspace', async () => {
  const cases = [topicView('topic-other'), topicView('topic-one', '510300.SH'), { ...topicView(), watch: { ...topicView().watch, symbols: [] } }];
  for (const value of cases) {
    const f = fixture((endpoint, args) => Promise.resolve(endpoint === '/api/tracking/view' ? value : workspaceResearch(args.symbol, null)));
    f.run("page='etfs';etfDesk.narrativeChoice='topic-one'"); installTrackingAdapter(f); await f.run('loadETFResearch()');
    assert.equal(f.run('etfDesk.research'), null); assert.match(f.run('etfDesk.researchError'), /不一致|未关联/);
    assert.doesNotMatch(f.run('renderETFMonitor()'), /id="etf-link-form"/);
  }
});

test('editing a topic relationship opens its unified overview with the exact topic ID', async () => {
  const f = fixture(), opened = []; f.context.openNarrativeWorkspace = async (id, options) => opened.push({ id, options });
  f.run("etfDesk.state.watchlist.push({symbol:'510300.SH',name:'宽基ETF'});etfDesk.selected='510300.SH'");
  const target = { dataset: { etfTopicEdit: 'topic-one' }, closest(selector) { return selector === '[data-etf-topic-edit]' ? this : null; } };
  f.emit('click', { target }); await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(opened)), [{ id: 'topic-one', options: { symbol: '510300.SH', tab: 'overview' } }]);
  assert.equal(f.calls.filter(c => c.endpoint !== '/api/etf/state').length, 0);
});

test('a topic list and view that disagree on the saved observation revision cannot become one displayed snapshot', async () => {
  const v = topicView();
  const f = fixture((endpoint, args) => Promise.resolve(endpoint === '/api/tracking/view' ? v : workspaceResearch(args.symbol, null)), {
    trackingList: () => Promise.resolve({ items: [{ ...v.watch, revision: 3 }], watchlist: [] }),
  });
  f.run("page='etfs';etfDesk.narrativeChoice='topic-one'"); installTrackingAdapter(f); await f.run('loadETFResearch()');
  assert.equal(f.run('etfDesk.research'), null);
  assert.match(f.run('etfDesk.researchError'), /设定在读取中变化/);
  assert.doesNotMatch(f.run('renderETFMonitor()'), /个人观察中的ETF关联/);
});

test('refreshing the same frozen topic preserves a selected time but a different scan resets that stale cursor', async () => {
  let v = topicView();
  const f = fixture((endpoint, args) => Promise.resolve(endpoint === '/api/tracking/view' ? v : workspaceResearch(args.symbol, null)), {
    trackingList: () => Promise.resolve({ items: [v.watch], watchlist: [] }),
  });
  f.run("page='etfs';etfDesk.narrativeChoice='topic-one'"); installTrackingAdapter(f); await f.run('loadETFResearch()');
  f.context.alignmentDesk = { mode: 'daily', selectedTime: '2026-10-13T15:00:00+08:00', selectedEvent: 'old-event' };
  await f.run('loadETFResearch()');
  assert.equal(f.context.alignmentDesk.selectedTime, '2026-10-13T15:00:00+08:00');
  v = { ...v, scan: { ...v.scan, id: 'scan-two' } }; await f.run('loadETFResearch()');
  assert.equal(f.context.alignmentDesk.selectedTime, null); assert.equal(f.context.alignmentDesk.selectedEvent, null);
  assert.equal(f.context.alignmentDesk.mode, 'daily');
});

function prepareWatchlistChange(f, onboardEntries = []) {
  const form = {}, dialog = { closed: false, close() { this.closed = true; } };
  f.nodes.set('etf-search-form', form); f.nodes.set('dialog', dialog);
  f.context.location = { hash: '#etfs' }; f.context.history = { pushState(_state, _title, hash) { f.context.location.hash = hash; } };
  f.context.seedDesk = { list: [], listSerial: 0, startErrors: new Map() };
  f.run("page='etfs';etfDesk.enabled=false;etfDesk.narrativeChoice='narrative-one'");
  const next = f.savedState();
  next.watchlist.push({ symbol: '510300.SH', name: '宽基ETF' }, { symbol: '512480.SH', name: '新增ETF' });
  next.revision = 2; next.onboarding_jobs = onboardEntries;
  const origin = { page: 'etfs', hash: '#etfs', symbol: '159995.SZ', form };
  f.context.nextWatchState = next; f.context.watchChangeOrigin = origin;
  return { form, dialog, next, origin };
}

test('adding an ETF focuses its already-queued first batch without requesting a second source collection', async () => {
  let next;
  const f = fixture((endpoint, args) => Promise.resolve(endpoint === '/api/etf/watchlist' ? next : workspaceResearch(args.symbol, args.narrative_id || null)));
  setupWorkspace(f);
  const job = { id: 'seed-added', symbol: '512480.SH', state: 'queued', phase: 'queued', collection_revision: 3 };
  const state = prepareWatchlistChange(f, [{ job, reused: false }]); next = state.next;
  f.context.loadSeedList = async () => ({ items: [job] }); f.context.scheduleSeedStatus = () => {};
  const target = { dataset: { etfAdd: '512480.SH' }, disabled: false, isConnected: false,
    closest(selector) { return selector === '[data-etf-add]' ? this : null; } };
  await f.emitAsync('click', { target });
  assert.equal(f.run('etfDesk.selected'), '512480.SH'); assert.equal(f.run('etfDesk.narrativeChoice'), null);
  assert.equal(f.run('page'), 'etfs'); assert.equal(f.context.location.hash, '#etfs'); assert.equal(state.dialog.closed, true);
  assert.equal(f.context.seedDesk.list[0].id, 'seed-added');
  assert.equal(f.run("etfDesk.linkDrafts.get('159995.SZ/narrative-one')"), '我想验证业务联系');
  assert.deepEqual(f.calls.filter(call => call.endpoint !== '/api/etf/state').map(call => call.endpoint), ['/api/etf/watchlist', '/api/etf/research', '/api/tracking/list']);
  assert.equal(f.run('etfDesk.watchlistUpdating'), false);
});

test('a late ETF addition updates the saved watchlist but cannot steal a changed page, selection or management form', () => {
  for (const changed of ['page', 'selection', 'form']) {
    const f = fixture(); const state = prepareWatchlistChange(f);
    if (changed === 'page') { f.run("page='knowledge'"); f.context.location.hash = '#knowledge'; }
    if (changed === 'selection') f.run("etfDesk.state.watchlist.push({symbol:'510300.SH',name:'宽基ETF'});etfDesk.selected='510300.SH'");
    if (changed === 'form') f.nodes.set('etf-search-form', { newForm: true });
    const pageBefore = f.run('page'), hashBefore = f.context.location.hash, symbolBefore = f.run('etfDesk.selected');
    assert.equal(f.run("afterETFWatchlistChange('512480.SH',nextWatchState,watchChangeOrigin)"), false);
    assert.equal(f.run('page'), pageBefore); assert.equal(f.context.location.hash, hashBefore);
    assert.equal(f.run('etfDesk.selected'), symbolBefore); assert.equal(f.run('etfDesk.narrativeChoice'), 'narrative-one');
    assert.equal(state.dialog.closed, false);
    assert.ok(f.state().watchlist.some(w => w.symbol === '512480.SH'));
    assert.equal(f.calls.filter(call => call.endpoint !== '/api/etf/state').length, 0);
  }
});
test('a successful watchlist update announces a local news-profile refresh without starting news generation',()=>{
 const f=fixture(),announced=[];f.context.window.dispatchEvent=event=>announced.push(event.type);f.context.CustomEvent=class{constructor(type){this.type=type}};
 const next={watchlist:[{symbol:'159995.SZ',name:'半导体ETF'},{symbol:'510300.SH',name:'沪深300ETF'}],revision:2};f.context.nextWatchState=next;f.run("etfDesk.state={watchlist:[{symbol:'159995.SZ',name:'半导体ETF'}]};etfDesk.selected='159995.SZ';page='knowledge';globalThis.watchOrigin={page:'etfs',hash:'#etfs',symbol:'159995.SZ'};afterETFWatchlistChange('510300.SH',nextWatchState,watchOrigin)");assert.deepEqual(announced,['etf-news-profiles-changed']);assert.equal(f.calls.filter(call=>/sector-news|news-profile/.test(call.endpoint)).length,0);assert.equal(f.run('page'),'knowledge');
});

test('an ETF added without a started initialization keeps the watch and exposes a symbol-specific retry explanation', () => {
  const f = fixture(); prepareWatchlistChange(f, [{ symbol: '512480.SH', state: 'initialization_unavailable' }]);
  assert.equal(f.run("afterETFWatchlistChange('512480.SH',nextWatchState,watchChangeOrigin)"), true);
  assert.equal(f.run('etfDesk.selected'), '512480.SH');
  assert.match(f.context.seedDesk.startErrors.get('512480.SH'), /首批材料尚未启动/);
  assert.equal(f.context.seedDesk.list.length, 0);
  assert.ok(f.state().watchlist.some(w => w.symbol === '512480.SH'));
  assert.equal(f.calls.filter(call => call.endpoint !== '/api/etf/state').length, 0);
});

test('the ETF management search explicitly labels the combined add-and-collect action without starting it', async () => {
  const f = fixture(endpoint => Promise.resolve(endpoint === '/api/etf/search' ? { rows: [{ symbol: '512480.SH', name: '新增ETF' }] } : null));
  const savedModals = []; f.context.modal = (title, body) => savedModals.push({ title, body });
  f.nodes.set('etf-search-form', {}); f.nodes.set('etf-search-query', { value: '512480' }); f.nodes.set('etf-search-results', { innerHTML: '' });
  await f.run('manageETFs()'); await f.nodes.get('etf-search-form').onsubmit({ preventDefault() {} });
  assert.match(savedModals[0].body, /首次加入会按当前采集清单收集相关材料/);
  assert.match(f.nodes.get('etf-search-results').innerHTML, /data-etf-add="512480.SH"[^>]*>加入并收集资料/);
  assert.deepEqual(f.calls.filter(call => call.endpoint !== '/api/etf/state').map(call => call.endpoint), ['/api/etf/search']);
});
