import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import vm from 'node:vm'

import { RadarBackendManager, extractCsrfToken, resolveProjectRoot } from '../src/host/backend-manager.mjs'
import { apply as applyHostPlugin } from '../src/host/index.mjs'
import { createRadarProxyHandler } from '../src/host/proxy.mjs'
import { zhLabel } from '../src/client/api.js'
import { createEtfDailyModal } from '../src/client/components/DailyBriefModals.js'
import { SettingsView } from '../src/client/views/SettingsView.js'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const pluginRoot = path.resolve(__dirname, '..')

test('extractCsrfToken reads radar-token meta tag accurately', () => {
  const html = '<html><head><meta name="radar-token" content="abc123XYZ_token"></head></html>'
  assert.equal(extractCsrfToken(html), 'abc123XYZ_token')
  assert.equal(extractCsrfToken('<html></html>'), null)
})

test('resolveProjectRoot locates parent narrative-radar directory with radar_server.py', () => {
  const root = resolveProjectRoot({}, import.meta.url)
  assert.equal(path.basename(root), 'narrative-radar')
})

test('createRadarProxyHandler enforces loopback, same-origin CSRF, allowlist, and forwards tokens cleanly', async () => {
  let receivedPostHeaders = null
  let receivedPostBody = ''
  const mockBackend = http.createServer((req, res) => {
    if (req.url === '/api/etf/state' && req.method === 'GET') {
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ watchlist: [{ symbol: '159995.SZ', name: '芯片ETF华夏' }] }))
      return
    }
    if (req.url === '/api/headlines/list' && req.method === 'POST') {
      receivedPostHeaders = req.headers
      let buf = ''
      req.setEncoding('utf8')
      req.on('data', (c) => { buf += c })
      req.on('end', () => {
        receivedPostBody = buf
        res.writeHead(200, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify({ items: [{ id: 'n1', title: '测试叙事' }] }))
      })
      return
    }
    res.writeHead(404)
    res.end(JSON.stringify({ error: 'not found' }))
  })
  await new Promise((r) => mockBackend.listen(0, '127.0.0.1', r))
  const backendPort = mockBackend.address().port

  const mockManager = {
    getStatus: () => ({ status: 'ready', port: backendPort, managed: true, ready: true, projectRoot: '/tmp/nr' }),
    getConnection: () => ({ port: backendPort, origin: `http://127.0.0.1:${backendPort}`, csrfToken: 'secret-csrf-token' }),
    ensureReady: async () => ({ port: backendPort, origin: `http://127.0.0.1:${backendPort}`, csrfToken: 'secret-csrf-token' }),
    refreshToken: async () => null,
    restart: async () => ({ port: backendPort }),
  }

  const handler = createRadarProxyHandler(mockManager)
  const proxyServer = http.createServer((req, res) => { void handler(req, res) })
  await new Promise((r) => proxyServer.listen(0, '127.0.0.1', r))
  const proxyPort = proxyServer.address().port
  const base = `http://127.0.0.1:${proxyPort}`

  try {
    // 1. /_host/status never leaks csrfToken
    const statusRes = await fetch(`${base}/api/narrative-radar/_host/status`)
    assert.equal(statusRes.status, 200)
    const statusText = await statusRes.text()
    assert.ok(!statusText.includes('secret-csrf-token'))
    assert.equal(JSON.parse(statusText).host.ready, true)

    // 2. Non-whitelisted path returns 404
    const badPathRes = await fetch(`${base}/api/narrative-radar/radar.html`)
    assert.equal(badPathRes.status, 404)

    // 3. GET /api/etf/state proxies cleanly
    const getRes = await fetch(`${base}/api/narrative-radar/api/etf/state`)
    assert.equal(getRes.status, 200)
    const getData = await getRes.json()
    assert.equal(getData.watchlist[0].symbol, '159995.SZ')

    // 4. POST without X-NR-Plugin header is rejected (403)
    const missingHeaderRes = await fetch(`${base}/api/narrative-radar/api/headlines/list`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })
    assert.equal(missingHeaderRes.status, 403)

    // 5. POST with X-NR-Plugin: 1 and same-origin forwards with backend CSRF token
    const postRes = await fetch(`${base}/api/narrative-radar/api/headlines/list`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-NR-Plugin': '1',
        Origin: base,
      },
      body: '{}',
    })
    assert.equal(postRes.status, 200)
    const postData = await postRes.json()
    assert.equal(postData.items[0].title, '测试叙事')
    assert.equal(receivedPostHeaders['x-narrative-csrf'], 'secret-csrf-token')
    assert.equal(receivedPostHeaders.origin, `http://127.0.0.1:${backendPort}`)
    assert.equal(receivedPostBody, '{}')
  } finally {
    proxyServer.close()
    mockBackend.close()
  }
})

test('built lib/index.js and lib/client.js conform to DeepSeek Harness 0.2.x loader contracts', async () => {
  const hostMod = await import(`${pathToFileURL(path.join(pluginRoot, 'lib', 'index.js')).href}?t=${Date.now()}`)
  assert.equal(hostMod.name, 'narrative-radar')
  assert.deepEqual(hostMod.inject, ['webServer'])
  assert.equal(typeof hostMod.apply, 'function')

  const clientCode = readFileSync(path.join(pluginRoot, 'lib', 'client.js'), 'utf8')
  let loadedRegistration = null
  const sandbox = {
    window: {
      __ModuleLoader__: {
        load(reg) {
          loadedRegistration = reg
        },
      },
    },
  }
  vm.runInNewContext(clientCode, sandbox)
  assert.ok(loadedRegistration, 'client.js must call window.__ModuleLoader__.load')
  assert.equal(loadedRegistration.id, 'dsh-narrative-radar')

  const fakeReact = {
    createElement: (type, props, ...children) => ({ type, props, children }),
    useState: (init) => [typeof init === 'function' ? init() : init, () => {}],
    useEffect: () => {},
    useCallback: (fn) => fn,
    useRef: (v) => ({ current: v }),
  }
  const clientExports = loadedRegistration.factory((id) => {
    if (id === 'react') return fakeReact
    throw new Error(`Unexpected external require: ${id}`)
  })
  assert.equal(typeof clientExports.apply, 'function')
  assert.deepEqual(Array.from(clientExports.inject), ['slots', 'locale', 'layout'])

  // Simulate Cordis client ctx activation and verify main + sidebar.panellist registration
  const registeredSlots = []
  const fakeCtx = {
    effect(fn) {
      const res = fn()
      if (res && typeof res[Symbol.iterator] === 'function') {
        for (const _step of res) { /* exhaust generator */ }
      }
    },
    locale: {
      register: () => () => {},
      bind: () => (k) => k === 'panel' ? '叙事雷达' : k,
    },
    slots: {
      inject: (_name, fn) => fn(),
      register: (meta, comp) => {
        registeredSlots.push({ meta, comp })
        return () => {}
      },
    },
  }
  clientExports.apply(fakeCtx)
  const mainSlot = registeredSlots.find((s) => s.meta.name === 'main')
  const sidebarSlot = registeredSlots.find((s) => s.meta.name === 'sidebar.panellist')
  assert.ok(mainSlot, 'must register main panel slot')
  assert.equal(mainSlot.meta.key, 'narrative-radar')
  assert.ok(sidebarSlot, 'must register sidebar.panellist entry')
  assert.equal(sidebarSlot.meta.id, 'narrative-radar')
  assert.equal(sidebarSlot.meta.label(), '叙事雷达')
})

test('zhLabel translates all backend status enums cleanly into Chinese', () => {
  assert.equal(zhLabel('literal_match_pending_review'), '字面命中 · 待复核')
  assert.equal(zhLabel('official_fund_disclosure'), '基金官方定期报告')
  assert.equal(zhLabel('scored'), '历史回放已评分')
  assert.equal(zhLabel('missing_sample'), '缺正文样本')
  assert.equal(zhLabel('insufficient_comparable_sources'), '可比信源覆盖不足（暂不跨平台判分歧）')
})

test('RadarBackendManager timeout does not permanently mark plugin as disposed', async () => {
  const manager = new RadarBackendManager({
    projectRoot: path.resolve(pluginRoot, '..'),
    startupTimeoutMs: 100,
  })
  await assert.rejects(() => manager.ensureReady(), /等待本地叙事雷达后端就绪超时/)
  assert.equal(manager.getStatus().status, 'error')
  await assert.rejects(() => manager.ensureReady(), (err) => {
    assert.ok(!/已卸载/.test(err.message), `second ensureReady must not report disposed: ${err.message}`)
    assert.match(err.message, /等待本地叙事雷达后端就绪超时/)
    return true
  })
  await manager.stop()
  await assert.rejects(() => manager.ensureReady(), /叙事雷达插件已卸载/)
})

test('host apply() creates a fresh manager per ctx.effect activation so re-activation is not disposed', async () => {
  let effectFn = null
  const handlers = []
  const fakeCtx = {
    webServer: {
      register(entry) {
        handlers.push(entry.handler)
        return () => {}
      },
    },
    effect(fn) {
      effectFn = fn
    },
  }
  applyHostPlugin(fakeCtx, { projectRoot: path.resolve(pluginRoot, '..'), attachPort: 1 })
  assert.equal(typeof effectFn, 'function')

  // First activation & teardown (simulating Cordis effect reload)
  const cleanup1 = effectFn()
  cleanup1()

  // Second activation must get a fresh non-disposed manager
  const cleanup2 = effectFn()
  const activeHandler = handlers[1]
  assert.equal(typeof activeHandler, 'function')

  const resObj = {
    statusCode: 0,
    headers: {},
    body: '',
    writeHead(code, headers) { this.statusCode = code; this.headers = headers },
    end(chunk) { this.body += String(chunk || '') },
  }
  await activeHandler({ method: 'GET', url: '/api/narrative-radar/_host/status', headers: { host: '127.0.0.1:8787' } }, resObj)
  assert.equal(resObj.statusCode, 200)
  const payload = JSON.parse(resObj.body)
  assert.notEqual(payload.host.status, 'stopped', 're-activated effect must not inherit stopped/disposed manager')
  cleanup2()
})

function flattenVNodeText(node, out = []) {
  if (node === null || node === undefined || typeof node === 'boolean') return out
  if (typeof node === 'string' || typeof node === 'number') {
    out.push(String(node))
    return out
  }
  if (Array.isArray(node)) {
    for (const child of node) flattenVNodeText(child, out)
    return out
  }
  if (typeof node === 'object') {
    if (Array.isArray(node.children)) flattenVNodeText(node.children, out)
    else if (node.props?.children) flattenVNodeText(node.props.children, out)
  }
  return out
}

function findVNodes(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out
  if (Array.isArray(node)) {
    for (const child of node) findVNodes(child, pred, out)
    return out
  }
  if (pred(node)) out.push(node)
  if (Array.isArray(node.children)) findVNodes(node.children, pred, out)
  return out
}

test('zhLabel translates all 7 OpenCLI platforms and 12+ OpenCLI status/error codes cleanly', () => {
  const platforms = [
    ['weixin_opencli', '微信公众号（OpenCLI）'],
    ['weibo_opencli', '微博（OpenCLI）'],
    ['xiaohongshu_opencli', '小红书（OpenCLI）'],
    ['xueqiu_opencli', '雪球（OpenCLI）'],
    ['twitter_opencli', 'X / Twitter（OpenCLI）'],
    ['zhihu_opencli', '知乎（OpenCLI）'],
    ['zsxq_opencli', '知识星球（OpenCLI）'],
  ]
  for (const [key, expected] of platforms) {
    assert.equal(zhLabel(key), expected)
  }
  const codes = [
    ['ok', '本次读取成功'],
    ['verified_empty', '本次检索返回空结果'],
    ['opencli_unavailable', '本机未检测到 OpenCLI'],
    ['opencli_browser_unavailable', 'OpenCLI 守护进程或浏览器扩展未连接'],
    ['auth_required', '来源要求登录，本轮已停止'],
    ['access_denied', '来源拒绝访问或要求验证，本轮已停止'],
    ['rate_limited', '来源限流，本轮已停止'],
    ['timeout', 'OpenCLI 调用超时'],
    ['response_too_large', '响应超过 2MB 上限'],
    ['schema_error', 'OpenCLI 响应结构与预期不符'],
    ['opencli_error', 'OpenCLI 读取失败'],
    ['skipped_after_previous_refusal', '同轮前序请求已停止，本项跳过'],
    ['available_not_tested', '已有方式，本轮尚未核验'],
  ]
  for (const [code, expected] of codes) {
    assert.equal(zhLabel(code), expected)
  }
})

test('DailyBriefModals groups OpenCLI channels separately with Chrome extension and stop-on-refusal notice', () => {
  const settings = {
    revision: 1,
    source_lists: [{ id: 's1', name: '默认信源', sources: [{ id: 'a', enabled: true }] }],
    queries: [{ query: '半导体', language: 'zh', enabled: true }],
    method_ids: ['authority', 'weixin_opencli'],
    collection_channels: {
      methods: [
        { id: 'authority', label: '证券报、公告与研报目录', status: 'ready' },
        { id: 'weixin_opencli', label: '微信公众号（OpenCLI）', status: 'available_not_tested', description: '只读检索与正文下载' },
        { id: 'twitter_opencli', label: 'X / Twitter（OpenCLI）', status: 'opencli_browser_unavailable', description: '只读检索' },
        { id: 'weibo_opencli', label: '微博（OpenCLI）', status: 'auth_required', description: '只读检索' },
        { id: 'zhihu_opencli', label: '知乎（OpenCLI）', status: 'opencli_unavailable', description: '只读检索与回答详情' },
      ],
    },
  }
  let stateIdx = 0
  const stateValues = ['settings', 'semiconductor', { configured: true }, settings, false, '', false, false, null, '', null, false, settings.queries, '', 'zh', ['authority', 'weixin_opencli'], false, '']
  const fakeReact = {
    createElement: (type, props, ...children) => ({ type, props, children }),
    useState: (init) => [stateValues[stateIdx++] ?? (typeof init === 'function' ? init() : init), () => {}],
    useEffect: () => {},
  }
  const Modal = createEtfDailyModal(fakeReact)
  const tree = Modal({ profiles: [{ sector_id: 'semiconductor', symbol: '159995.SZ', label: '芯片ETF' }], initialTab: 'settings', onClose: () => {} })
  const text = flattenVNodeText(tree).join(' ')
  assert.match(text, /补充采集渠道（按标的勾选，保存后生效）/)
  assert.match(text, /OpenCLI 公众号与社交检索/)
  assert.match(text, /Chrome 扩展在线/)
  assert.match(text, /遇登录、验证码或限流立即停止/)
  assert.match(text, /微信公众号（OpenCLI）/)
  assert.match(text, /已有方式，本轮尚未核验/)
  assert.match(text, /OpenCLI 守护进程或浏览器扩展未连接/)
  assert.match(text, /本机未检测到 OpenCLI/)

  const badges = findVNodes(tree, (n) => n.type === 'span' && String(n.props?.className || '').includes('nr-badge'))
  const badgeByText = (pattern) => badges.find((b) => pattern.test(flattenVNodeText(b).join('')))
  assert.match(badgeByText(/已有方式，本轮尚未核验/).props.className, /\bis-green\b/)
  assert.match(badgeByText(/OpenCLI 守护进程或浏览器扩展未连接/).props.className, /\bis-amber\b/)
  assert.match(badgeByText(/来源要求登录，本轮已停止/).props.className, /\bis-amber\b/)
  assert.match(badgeByText(/本机未检测到 OpenCLI/).props.className, /\bis-amber\b/)
})

test('SettingsView renders OpenCLI local status and explicitly triggers POST /api/opencli/doctor only on button click', async () => {
  const fetchCalls = []
  const origFetch = globalThis.fetch
  globalThis.fetch = async (url, opts) => {
    fetchCalls.push({ url, method: opts?.method || 'GET', body: opts?.body || null, headers: opts?.headers || {} })
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify({
        status: 'ok',
        cli_version: '2.0.3',
        daemon_running: true,
        extension_connected: true,
        connectivity_ok: true,
        checked_at: '2026-11-30T14:40:00+08:00',
        error_code: null,
        message: 'OpenCLI 守护进程与 Chrome 扩展均已连接。',
      }),
    }
  }
  try {
    let doctorResState = null
    const fakeReact = {
      createElement: (type, props, ...children) => ({ type, props, children }),
      useState: (init) => [typeof init === 'function' ? init() : init, (val) => {
        if (val && typeof val === 'object' && 'cli_version' in val) doctorResState = val
      }],
      useEffect: () => {},
    }
    const opencliStatus = {
      available: true,
      command_mode: 'node_entry',
      browser_checked: false,
      external_requests: 0,
      platforms: [
        { id: 'weixin_opencli', label: '微信公众号（OpenCLI）', available: true },
        { id: 'weibo_opencli', label: '微博（OpenCLI）', available: true },
        { id: 'xiaohongshu_opencli', label: '小红书（OpenCLI）', available: true },
        { id: 'xueqiu_opencli', label: '雪球（OpenCLI）', available: true },
        { id: 'twitter_opencli', label: 'X / Twitter（OpenCLI）', available: true },
        { id: 'zhihu_opencli', label: '知乎（OpenCLI）', available: true },
        { id: 'zsxq_opencli', label: '知识星球（OpenCLI）', available: true },
      ],
    }
    const tree = SettingsView(fakeReact, {
      hostStatus: { ready: true, port: 8792 },
      subscriptions: { sources: [] },
      etfState: { watchlist: [], rules: {} },
      sectorSettings: { settings: {} },
      trackingList: { items: [] },
      knowledgeState: { revision: 1, count: 0, agent_enabled_count: 0 },
      opencliStatus,
      onRefreshAll: () => {},
    })
    assert.equal(fetchCalls.length, 0, 'rendering SettingsView must not auto-call /api/opencli/doctor')
    const text = flattenVNodeText(tree).join(' ')
    assert.match(text, /OpenCLI 本机浏览器检索/)
    assert.match(text, /本机可用/)
    assert.match(text, /本地 Node 入口/)
    assert.match(text, /外部请求 0 次/)
    assert.doesNotMatch(text, /node_entry|external_requests/)
    assert.match(text, /微信公众号（OpenCLI）/)
    assert.match(text, /知识星球（OpenCLI）/)

    const doctorButtons = findVNodes(tree, (n) => n.type === 'button' && flattenVNodeText(n).join('') === '检查 OpenCLI 浏览器连接')
    assert.equal(doctorButtons.length, 1)
    doctorButtons[0].props.onClick()
    await new Promise((r) => setTimeout(r, 20))
    assert.equal(fetchCalls.length, 1)
    assert.equal(fetchCalls[0].url, '/api/narrative-radar/api/opencli/doctor')
    assert.equal(fetchCalls[0].method, 'POST')
    assert.equal(fetchCalls[0].body, '{}')
    assert.equal(fetchCalls[0].headers['X-NR-Plugin'], '1')
    assert.equal(doctorResState?.cli_version, '2.0.3')
  } finally {
    globalThis.fetch = origFetch
  }
})

test('SettingsView falls back to GET /api/opencli/status when opencliStatus is null/undefined, and skips fetch when provided', async () => {
  const fetchCalls = []
  const origFetch = globalThis.fetch
  const fallbackPayload = {
    available: true,
    command_mode: 'binary',
    browser_checked: false,
    external_requests: 0,
    platforms: [{ id: 'weixin_opencli', label: '微信公众号（OpenCLI）', available: true }],
  }
  globalThis.fetch = async (url, opts) => {
    fetchCalls.push({ url, method: opts?.method || 'GET' })
    return {
      ok: true,
      status: 200,
      text: async () => JSON.stringify(fallbackPayload),
    }
  }
  try {
    const states = []
    let cursor = 0
    const effects = []
    const fakeReact = {
      createElement: (type, props, ...children) => ({ type, props, children }),
      useState: (init) => {
        const idx = cursor++
        if (!(idx in states)) states[idx] = typeof init === 'function' ? init() : init
        return [states[idx], (val) => { states[idx] = val }]
      },
      useEffect: (fn) => { effects.push(fn) },
    }
    const baseProps = {
      hostStatus: { ready: true, port: 8792 },
      subscriptions: { sources: [] },
      etfState: { watchlist: [], rules: {} },
      sectorSettings: { settings: {} },
      trackingList: { items: [] },
      knowledgeState: { revision: 1, count: 0, agent_enabled_count: 0 },
      onRefreshAll: () => {},
    }

    // 1. opencliStatus: null triggers fallback GET /api/opencli/status
    SettingsView(fakeReact, { ...baseProps, opencliStatus: null })
    assert.equal(effects.length, 1)
    effects[0]()
    await new Promise((r) => setTimeout(r, 20))
    assert.equal(fetchCalls.length, 1)
    assert.equal(fetchCalls[0].url, '/api/narrative-radar/api/opencli/status')
    assert.equal(fetchCalls[0].method, 'GET')

    // Re-render with updated state (still opencliStatus: null prop) -> shows fetched localOpencliStatus
    cursor = 0
    effects.length = 0
    const rerendered = SettingsView(fakeReact, { ...baseProps, opencliStatus: null })
    const rerenderedText = flattenVNodeText(rerendered).join(' ')
    assert.match(rerenderedText, /本机可用/)
    assert.match(rerenderedText, /本地可执行文件/)
    assert.match(rerenderedText, /外部请求 0 次/)

    // 2. Valid opencliStatus object triggers 0 extra fetches even when useEffect runs
    fetchCalls.length = 0
    cursor = 0
    effects.length = 0
    SettingsView(fakeReact, { ...baseProps, opencliStatus: fallbackPayload })
    effects[0]()
    await new Promise((r) => setTimeout(r, 20))
    assert.equal(fetchCalls.length, 0)
  } finally {
    globalThis.fetch = origFetch
  }
})

test('built lib/client.js contains OpenCLI labels and doctor button text', () => {
  const clientCode = readFileSync(path.join(pluginRoot, 'lib', 'client.js'), 'utf8')
  assert.match(clientCode, /weixin_opencli/)
  assert.match(clientCode, /opencli_browser_unavailable/)
  assert.match(clientCode, /OpenCLI 公众号与社交检索/)
  assert.match(clientCode, /检查 OpenCLI 浏览器连接/)
})
