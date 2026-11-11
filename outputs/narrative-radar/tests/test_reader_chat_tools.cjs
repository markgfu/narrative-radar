const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function setup(readerEnabled, knowledgeEnabled = false) {
  const plugin = await import(pathToFileURL(path.resolve(__dirname, '../harness/chat-tools.mjs')).href);
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'reader-plugin-'));
  const tools = new Map(); let guard;
  const ctx = { tools: {
    register(value) { tools.set(value.name, value); },
    guard(value) { guard = value; }, schemas() { return [...tools.values()]; },
  } };
  const config = { readerEnabled, knowledgeEnabled, endpoint: 'http://127.0.0.1:48001',
    tracePath: path.join(directory, 'receipt.jsonl'), inventoryPath: path.join(directory, 'inventory.json') };
  return { plugin, directory, tools, ctx, config, getGuard: () => guard,
    cleanup: () => fs.rmSync(directory, { recursive: true, force: true }) };
}

test('reader tool inventory is explicitly boolean and independent of knowledge access', async () => {
  for (const reader of [undefined, false, true]) for (const knowledge of [false, true]) {
    const s = await setup(reader, knowledge);
    try {
      s.plugin.apply(s.ctx, s.config);
      assert.equal(s.tools.has('get_reader_passage'), reader === true);
      assert.equal(s.tools.has('search_knowledge'), knowledge);
      assert.equal(s.getGuard()({ name: 'subscribe' }), 'Only frozen read-only retrieval tools are permitted');
      assert.equal(s.getGuard()({ name: 'get_reader_passage' }), reader === true ? undefined : 'Only frozen read-only retrieval tools are permitted');
    } finally { s.cleanup(); }
  }
  const bad = await setup('true');
  try { assert.throws(() => bad.plugin.apply(bad.ctx, bad.config), /explicit boolean/); }
  finally { bad.cleanup(); }
});

test('reader recovery rejects scope replacements, paths, boolean offsets and missing version', async () => {
  const s = await setup(true);
  try {
    s.plugin.apply(s.ctx, s.config);
    const tool = s.tools.get('get_reader_passage');
    const args = { item_id: 'subscription-item-selected', version_id: 'exact-version', body_hash: 'exact-hash', start: 1, end: 20 };
    assert.equal(tool.parameters.additionalProperties, false);
    for (const bad of [{ ...args, path: '../private' }, { ...args, start: true }, { ...args, quote: '替换原文' }]) {
      await assert.rejects(tool.execute(bad, {}), /Invalid/);
    }
    delete args.version_id;
    await assert.rejects(tool.execute(args, {}), /Invalid/);
  } finally { s.cleanup(); }
});

test('reader recovery sends exact saved identity and records actual tool result without model', async () => {
  const s = await setup(true); const oldFetch = global.fetch;
  try {
    s.plugin.apply(s.ctx, s.config);
    const args = { item_id: 'selected-item', version_id: 'frozen-version', body_hash: 'frozen-hash', start: 1, end: 6 };
    let seen;
    global.fetch = async (url, request) => {
      seen = { path: url.pathname, args: JSON.parse(request.body) };
      return { ok: true, json: async () => ({ library: 'reader', quote: '原文的选段', reader_snapshot_id: 'frozen' }) };
    };
    const result = await s.tools.get('get_reader_passage').execute(args, { signal: new AbortController().signal });
    assert.deepEqual(seen, { path: '/get_reader_passage', args });
    assert.deepEqual(JSON.parse(fs.readFileSync(s.config.tracePath, 'utf8').trim()), { tool: 'get_reader_passage', args, result });
  } finally { global.fetch = oldFetch; s.cleanup(); }
});
