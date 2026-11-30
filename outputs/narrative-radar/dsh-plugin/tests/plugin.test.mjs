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
