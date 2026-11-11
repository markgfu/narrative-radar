const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../frontend/narrative-notes.js'), 'utf8');
const plain = value => JSON.parse(JSON.stringify(value));

function fixture(apiImpl) {
  const calls = [];
  const nodes = new Map();
  const context = vm.createContext({
    console, JSON, Date, Map, Set, page: 'subscriptions',
    location: {hash: '#subscriptions'}, window: {getSelection: () => null},
    document: {
      addEventListener() {}, querySelector: () => null, querySelectorAll: () => [],
      getSelection: () => null,
    },
    $: id => nodes.get(id) || null,
    guarded: fn => fn,
    api: async (...args) => { calls.push(args); if (apiImpl) return apiImpl(...args); throw Error('Unexpected API call'); },
    testSources: [],
    podcastDesk: {item: null, loading: false}, podcastAudio: {currentTime: 0},
    chatDesk: {running: false, messages: [], draft: '', draftOrigin: 'manual', draftContext: null, draftAction: 'research'},
    renderChatMessages() {}, renderChatSuggestions() {},
  });
  vm.runInContext(source, context, {filename: 'narrative-notes.js'});
  vm.runInContext('globalThis.originalRecordSources = narrativeRecordSources', context);
  vm.runInContext('narrativeRecordSources = () => testSources', context);
  const run = code => vm.runInContext(code, context);
  return {
    context, calls, run, nodes,
    parse(question) { context.testQuestion = question; return plain(run('parseNarrativeRecordCommand(testQuestion)')); },
    build(command) { context.testCommand = command; return plain(run('buildNarrativeRecordPayload(testCommand)')); },
    sources(entries) { context.testSources = entries; },
    selected(entry) { context.testSelected = entry; run('narrativeRecordDesk.selected = testSelected'); },
  };
}

function reading(body = '序😀\nAI会替代部分工作。后续尚待观察。') {
  return {
    node: {isConnected: true, textContent: body, getClientRects: () => [{width: 400, height: 300}]},
    source: {body, title: '已收录测试原文'},
    selection: {kind: 'subscription', id: 'episode-test', version_id: 'version-one'},
    scope: '#subscriptions',
  };
}

test('inactive mounted RSS body is never an implicit ETF record source', () => {
  const f=fixture(),entry=reading();
  f.context.sourceDesk={readerLoading:false,reader:{entry:{id:'episode-test',version_id:'version-one'},sources:[entry.source]}};
  f.context.document.querySelector=selector=>selector==='.subscription-reading-body'?entry.node:null;
  f.context.discoveryActiveMode=()=> 'sources';
  assert.equal(f.run('originalRecordSources().length'),1);
  f.context.discoveryActiveMode=()=> 'etf';
  assert.equal(f.run('originalRecordSources().length'),0);assert.equal(f.calls.length,0);
  f.context.discoveryActiveMode=()=> 'sources';entry.node.getClientRects=()=>[];
  assert.equal(f.run('originalRecordSources().length'),0);
});

function excerpt(entry, text = 'AI会替代部分工作。') {
  const utf16Start = entry.source.body.indexOf(text);
  const start = [...entry.source.body.slice(0, utf16Start)].length;
  return {...entry, text, source_start: start, source_end: start + [...text].length};
}

function assertShape(payload) {
  assert.deepEqual(Object.keys(payload).sort(), [
    'comment', 'kind', 'playback_seconds', 'selection', 'source_end', 'source_start', 'text',
  ]);
}

test('record commands accept direct requests and polite natural-language variants', () => {
  const f = fixture();
  for (const question of [
    '/record', '/record AI会替代任务', '记录线索', '帮我记下这条线索', '把这段保存成线索',
    '帮我记下一个线索：AI会替代任务', '记录一下：AI会替代任务', '能不能帮我记录一下这个观点',
  ]) {
    assert.notEqual(f.parse(question), null, question);
  }
  assert.deepEqual(f.parse('/record AI会替代任务'), {content: 'AI会替代任务', mode: 'auto'});
  assert.deepEqual(f.parse('记录一下：AI会替代任务'), {content: 'AI会替代任务', mode: 'auto'});
  assert.deepEqual(f.parse('帮我记下一个线索：AI会替代任务'), {content: 'AI会替代任务', mode: 'auto'});
  assert.equal(f.calls.length, 0);
});

test('negated requests, usage questions and similar command names never become save commands', () => {
  const f = fixture();
  for (const question of [
    '不要记录', '怎么记录线索', '介绍记录功能', '/recording',
    '记录线索是什么意思', '记录线索后会自动提取吗',
  ]) {
    assert.equal(f.parse(question), null, question);
  }
  assert.equal(f.calls.length, 0);
});

test('the explicit podcast prefix selects listening-note mode while retaining the user wording', () => {
  const f = fixture();
  assert.deepEqual(f.parse('/record 播客：节目认为AI会改变任务分工'), {
    content: '节目认为AI会改变任务分工', mode: 'podcast',
  });
});

test('an explicit thought without a reader is personal text and cannot invent a source', () => {
  const f = fixture();
  const payload = f.build({content: 'AI可能改变岗位结构，需要持续观察。', mode: 'auto'});
  assertShape(payload);
  assert.deepEqual(payload, {
    kind: 'idea', text: 'AI可能改变岗位结构，需要持续观察。', comment: '',
    selection: null, source_start: null, source_end: null, playback_seconds: null,
  });
  assert.equal(f.calls.length, 0);
});

test('a bare command with no selected text refuses to guess a whole article or manufacture a note', () => {
  const f = fixture();
  assert.throws(() => f.build({content: '', mode: 'auto'}));
  f.sources([reading()]);
  assert.throws(() => f.build({content: '', mode: 'auto'}));
  assert.equal(f.calls.length, 0);
});

test('a captured selection keeps the exact source version and Unicode positions after focusing chat', () => {
  const f = fixture(), entry = reading(), chosen = excerpt(entry);
  f.sources([entry]); f.selected(chosen);
  const payload = f.build({content: '', mode: 'auto'});
  assertShape(payload);
  assert.deepEqual(payload, {
    kind: 'saved_excerpt', text: 'AI会替代部分工作。', comment: '',
    selection: entry.selection, source_start: 3, source_end: 13, playback_seconds: null,
  });
  assert.equal(f.calls.length, 0);
});

test('additional user wording accompanies the selected quote as a comment rather than replacing it', () => {
  const f = fixture(), entry = reading();
  f.sources([entry]); f.selected(excerpt(entry));
  const payload = f.build({content: '留意这里谈的是部分工作，而非全部岗位。', mode: 'auto'});
  assert.equal(payload.kind, 'saved_excerpt');
  assert.equal(payload.text, 'AI会替代部分工作。');
  assert.equal(payload.comment, '留意这里谈的是部分工作，而非全部岗位。');
  assert.deepEqual(payload.selection, entry.selection);
});

test('a stale selection is unusable after route changes, reader removal, body mutation or source replacement', () => {
  for (const fault of ['route', 'disconnected', 'body', 'source', 'version']) {
    const f = fixture(), entry = reading();
    f.sources([entry]); f.selected(excerpt(entry));
    if (fault === 'route') f.context.location.hash = '#tracking/topic-new';
    if (fault === 'disconnected') entry.node.isConnected = false;
    if (fault === 'body') entry.node.textContent = '页面已改为另一份文字';
    if (fault === 'source') f.sources([]);
    if (fault === 'version') f.sources([{...entry, selection: {...entry.selection, version_id: 'version-replaced'}}]);
    assert.throws(() => f.build({content: '', mode: 'auto'}), undefined, fault);
    assert.equal(f.calls.length, 0, fault);
  }
});

test('typing a unique exact quote binds the saved version with codepoint offsets', () => {
  const f = fixture(), entry = reading(); f.sources([entry]);
  const payload = f.build({content: 'AI会替代部分工作。', mode: 'auto'});
  assert.equal(payload.kind, 'saved_excerpt');
  assert.equal(payload.text, 'AI会替代部分工作。');
  assert.equal(payload.source_start, 3);
  assert.equal(payload.source_end, 13);
  assert.deepEqual(payload.selection, entry.selection);
});

test('a user paraphrase of a visible article remains a personal idea, not an exact source quote', () => {
  const f = fixture(); f.sources([reading()]);
  const payload = f.build({content: '我猜AI会让招聘需求下降，但原文没有这么说。', mode: 'auto'});
  assert.equal(payload.kind, 'idea');
  assert.equal(payload.selection, null);
  assert.equal(payload.source_start, null);
  assert.equal(payload.source_end, null);
});

test('a repeated phrase cannot acquire an arbitrary source position', () => {
  const f = fixture(); f.sources([reading('AI会替代部分工作。甲；AI会替代部分工作。乙')]);
  let payload;
  try { payload = f.build({content: 'AI会替代部分工作。', mode: 'auto'}); } catch { return; }
  assert.notEqual(payload.kind, 'saved_excerpt');
  assert.equal(payload.selection, null);
});

test('explicit listening notes use the actual selected episode and playback clock, with no claimed transcript offsets', () => {
  const f = fixture();
  f.context.podcastDesk.item = {item_id: 'podcast-item', version_id: 'podcast-version', title: '测试节目'};
  f.context.podcastAudio.currentTime = 67.25;
  const payload = f.build({content: '节目提出AI改变分工，这是我的转述。', mode: 'podcast'});
  assertShape(payload);
  assert.deepEqual(payload, {
    kind: 'podcast_note', text: '节目提出AI改变分工，这是我的转述。', comment: '',
    selection: {kind: 'subscription', id: 'podcast-item', version_id: 'podcast-version'},
    source_start: null, source_end: null, playback_seconds: 67.25,
  });
  assert.equal(f.calls.length, 0);
});

test('listening-note commands refuse missing content, absent or loading episodes and invalid clocks', () => {
  const f = fixture(), command = {content: '我听到的观点。', mode: 'podcast'};
  assert.throws(() => f.build(command));
  f.context.podcastDesk.item = {item_id: 'podcast-item', version_id: 'podcast-version'};
  assert.throws(() => f.build({content: '', mode: 'podcast'}));
  f.context.podcastDesk.loading = true;
  assert.throws(() => f.build(command));
  f.context.podcastDesk.loading = false;
  for (const clock of [NaN, Infinity, -1, 604801]) {
    f.context.podcastAudio.currentTime = clock;
    assert.throws(() => f.build(command), undefined, String(clock));
  }
  assert.equal(f.calls.length, 0);
});

test('two saved sources containing the same quote require a specific selection', () => {
  const f = fixture(), first = reading(), second = reading();
  second.selection = {...second.selection, id: 'another-episode'};
  f.sources([first, second]);
  assert.throws(() => f.build({content: 'AI会替代部分工作。', mode: 'auto'}));
  assert.equal(f.calls.length, 0);
});

test('saving through chat creates one personal note, returns its receipt and never extracts or confirms a narrative', async () => {
  const f = fixture(async (url, payload) => ({note: {
    id: 'note-command-saved', ...payload, created_at: '2026-10-15T22:50:00+08:00', source: null,
  }}));
  f.context.testCommand = {content: 'AI会替代部分任务，岗位变化另行观察。', mode: 'auto'};
  const question = '/record AI会替代部分任务，岗位变化另行观察。';
  f.context.testQuestion = question;
  f.nodes.set('context-chat-input', {value: question});
  await f.run('runNarrativeRecordChat(testCommand, testQuestion)');
  assert.equal(f.calls.length, 1);
  assert.equal(f.calls[0][0], '/api/notes/create');
  assertShape(f.calls[0][1]);
  assert.equal(f.context.chatDesk.messages.at(-1).record.id, 'note-command-saved');
  assert.equal(f.run('narrativeNotesDesk.items[0].id'), 'note-command-saved');
  assert.equal(f.nodes.get('context-chat-input').value, '');
  assert.equal(f.context.chatDesk.running, false);
});

test('a failed recording preserves the command and selected original and does not retry', async () => {
  const f = fixture(async () => {throw Error('保存暂不可用');}), entry = reading();
  f.sources([entry]); f.selected(excerpt(entry));
  f.context.testCommand = {content: '', mode: 'auto'};
  f.nodes.set('context-chat-input', {value: '/record'});
  await f.run("runNarrativeRecordChat(testCommand, '/record')");
  assert.equal(f.calls.length, 1);
  assert.equal(f.nodes.get('context-chat-input').value, '/record');
  assert.equal(f.run('narrativeRecordDesk.selected.text'), 'AI会替代部分工作。');
  assert.equal(f.run('narrativeNotesDesk.items.length'), 0);
  assert.match(f.context.chatDesk.messages.at(-1).text, /保存暂不可用/);
  assert.equal(f.context.chatDesk.running, false);
});

test('a late successful save retains newly typed chat text and the original saved payload', async () => {
  let resolve;
  const pending = new Promise(r => {resolve = r;});
  const f = fixture(() => pending);
  f.context.testCommand = {content: '先记录的内容', mode: 'auto'};
  f.nodes.set('context-chat-input', {value: '/record 先记录的内容'});
  const result = f.run("runNarrativeRecordChat(testCommand, '/record 先记录的内容')");
  f.nodes.get('context-chat-input').value = '另一条仍在编辑的问题';
  f.context.chatDesk.draft = '另一条仍在编辑的问题';
  resolve({note: {id: 'note-late-success', ...plain(f.calls[0][1]), source: null}});
  await result;
  assert.equal(f.calls.length, 1);
  assert.equal(f.calls[0][1].text, '先记录的内容');
  assert.equal(f.nodes.get('context-chat-input').value, '另一条仍在编辑的问题');
  assert.equal(f.context.chatDesk.draft, '另一条仍在编辑的问题');
  assert.equal(f.context.chatDesk.running, false);
});
