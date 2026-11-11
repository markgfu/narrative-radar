const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function setup(enabled) {
  const plugin = await import(pathToFileURL(path.resolve(__dirname, '../harness/chat-tools.mjs')).href);
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'narrative-kb-plugin-'));
  const tools = new Map(); let guard;
  const ctx = { tools: {
    register(definition) { tools.set(definition.name, definition); },
    guard(value) { guard = value; },
    schemas() { return [...tools.values()]; },
  } };
  const config = { endpoint: 'http://127.0.0.1:48001', knowledgeEnabled: enabled,
    tracePath: path.join(directory, 'receipts.jsonl'), inventoryPath: path.join(directory, 'inventory.json') };
  return { plugin, directory, tools, ctx, config, getGuard: () => guard,
    cleanup: () => fs.rmSync(directory, { recursive: true, force: true }) };
}

test('personal retrieval inventory is exact and enabled only with boolean true', async () => {
  for (const enabled of [false, true, undefined]) {
    const s = await setup(enabled);
    try {
      s.plugin.apply(s.ctx, s.config);
      const expected = ['get_chat_context', 'get_passage', 'search_evidence', 'search_methods'];
      if (enabled === true) expected.push('search_knowledge', 'get_knowledge_passage');
      assert.deepEqual([...s.tools.keys()].sort(), expected.sort());
      assert.deepEqual(JSON.parse(fs.readFileSync(s.config.inventoryPath)).registered_tools, expected.sort());
      assert.equal(s.getGuard()({ name: 'write_knowledge' }), 'Only frozen read-only retrieval tools are permitted');
      assert.equal(s.getGuard()({ name: 'search_knowledge' }), enabled === true ? undefined : 'Only frozen read-only retrieval tools are permitted');
    } finally { s.cleanup(); }
  }
});

test('truthy strings cannot enable knowledge tools', async () => {
  const s = await setup('true');
  try { assert.throws(() => s.plugin.apply(s.ctx, s.config), /explicit boolean/); }
  finally { s.cleanup(); }
});

test('knowledge tool schema cannot accept a replacement scope or file path', async () => {
  const s = await setup(true);
  try {
    s.plugin.apply(s.ctx, s.config);
    const retrieval = s.tools.get('search_knowledge');
    assert.equal(retrieval.parameters.additionalProperties, false);
    await assert.rejects(retrieval.execute({ query: '人工智能', snapshot_id: 'other' }, {}), /Invalid read-only/);
    await assert.rejects(retrieval.execute({ query: '人工智能', limit: true }, {}), /argument type/);
    const passage = s.tools.get('get_knowledge_passage');
    assert.equal(passage.parameters.additionalProperties, false);
    await assert.rejects(passage.execute({ item_id: 'kb-other', body_hash: 'hash', start: true, end: 5 }, {}), /argument type/);
  } finally { s.cleanup(); }
});

test('exact knowledge arguments and real tool return are recorded without a model', async () => {
  const s = await setup(true); const originalFetch = global.fetch;
  try {
    s.plugin.apply(s.ctx, s.config);
    const args = { item_id: 'kb-selected', body_hash: 'frozen-hash', start: 1, end: 5 };
    let called;
    global.fetch = async (url, request) => {
      called = { path: url.pathname, args: JSON.parse(request.body) };
      return { ok: true, json: async () => ({ library: 'knowledge', quote: '人工智能', knowledge_snapshot_id: 'frozen' }) };
    };
    const value = await s.tools.get('get_knowledge_passage').execute(args, { signal: new AbortController().signal });
    assert.deepEqual(called, { path: '/get_knowledge_passage', args });
    const receipt = JSON.parse(fs.readFileSync(s.config.tracePath, 'utf8').trim());
    assert.equal(receipt.tool, 'get_knowledge_passage');
    assert.deepEqual(receipt.args, args); assert.deepEqual(receipt.result, value);
  } finally { global.fetch = originalFetch; s.cleanup(); }
});
