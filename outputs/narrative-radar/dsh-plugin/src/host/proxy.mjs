import http from 'node:http'

const PREFIX = '/api/narrative-radar'
const MAX_BODY_BYTES = 2 * 1024 * 1024
const LOOPBACK_HOST_RE = /^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/i

function sendJson(res, statusCode, payload) {
  const body = JSON.stringify(payload)
  res.writeHead(statusCode, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  })
  res.end(body)
}

function isSameOriginPost(req) {
  const host = String(req.headers.host || '')
  if (!LOOPBACK_HOST_RE.test(host)) return false
  if (req.headers['x-nr-plugin'] !== '1') return false
  const origin = req.headers.origin
  if (origin !== undefined) {
    if (origin !== `http://${host}` && origin !== `https://${host}`) {
      return false
    }
  }
  return true
}

function readBoundedBody(req, maxBytes = MAX_BODY_BYTES) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let total = 0
    req.on('data', (chunk) => {
      total += chunk.length
      if (total > maxBytes) {
        reject(Object.assign(new Error('请求体超过上限'), { statusCode: 413 }))
        req.destroy()
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(chunks)))
    req.on('error', reject)
  })
}

function forwardToBackend(conn, method, targetPath, bodyBuffer, timeoutMs = 60000) {
  return new Promise((resolve, reject) => {
    const headers = {
      Host: `127.0.0.1:${conn.port}`,
      Accept: 'application/json, image/png, */*',
    }
    if (method === 'POST') {
      headers.Origin = conn.origin
      headers['X-Narrative-CSRF'] = conn.csrfToken
      headers['Content-Type'] = 'application/json'
      headers['Content-Length'] = String(bodyBuffer.length)
    }
    const upstream = http.request(
      {
        hostname: '127.0.0.1',
        port: conn.port,
        path: targetPath,
        method,
        headers,
        timeout: timeoutMs,
      },
      (upRes) => {
        const chunks = []
        upRes.on('data', (chunk) => chunks.push(chunk))
        upRes.on('end', () => {
          resolve({
            statusCode: upRes.statusCode || 502,
            contentType: upRes.headers['content-type'] || 'application/json; charset=utf-8',
            body: Buffer.concat(chunks),
          })
        })
      },
    )
    upstream.on('timeout', () => {
      upstream.destroy(Object.assign(new Error('本地叙事雷达响应超时'), { statusCode: 504 }))
    })
    upstream.on('error', reject)
    if (method === 'POST' && bodyBuffer.length > 0) {
      upstream.write(bodyBuffer)
    }
    upstream.end()
  })
}

export function createRadarProxyHandler(manager) {
  return async function handleNarrativeRadarRequest(req, res) {
    const host = String(req.headers.host || '')
    if (!LOOPBACK_HOST_RE.test(host)) {
      sendJson(res, 403, { error: '仅允许本机回环访问叙事雷达代理' })
      return
    }

    const rawUrl = String(req.url || '')
    const subUrl = rawUrl.startsWith(PREFIX) ? rawUrl.slice(PREFIX.length) : ''
    const qIdx = subUrl.indexOf('?')
    const pathname = qIdx >= 0 ? subUrl.slice(0, qIdx) : subUrl
    const method = String(req.method || 'GET').toUpperCase()

    if (method !== 'GET' && method !== 'POST') {
      sendJson(res, 405, { error: '不支持的请求方法' })
      return
    }
    if (method === 'POST' && !isSameOriginPost(req)) {
      sendJson(res, 403, { error: '需要同源插件请求头校验' })
      return
    }

    if (method === 'GET' && pathname === '/_host/status') {
      sendJson(res, 200, { host: manager.getStatus() })
      return
    }

    if (method === 'POST' && pathname === '/_host/restart') {
      try {
        await manager.restart()
        sendJson(res, 200, { ok: true, host: manager.getStatus() })
      } catch (err) {
        sendJson(res, 503, { ok: false, error: err?.message || '重启本地后端失败', host: manager.getStatus() })
      }
      return
    }

    if (!pathname.startsWith('/api/')) {
      sendJson(res, 404, { error: '未开放的代理路径' })
      return
    }

    let bodyBuffer = Buffer.alloc(0)
    if (method === 'POST') {
      try {
        bodyBuffer = await readBoundedBody(req)
      } catch (err) {
        sendJson(res, err?.statusCode || 400, { error: err?.message || '请求体读取失败' })
        return
      }
    }

    let conn
    try {
      conn = await manager.ensureReady()
    } catch (err) {
      sendJson(res, 503, { error: err?.message || '本地叙事雷达后端未就绪', host: manager.getStatus() })
      return
    }

    try {
      let result = await forwardToBackend(conn, method, subUrl, bodyBuffer)
      if (result.statusCode === 403 && method === 'POST') {
        const refreshed = await manager.refreshToken()
        if (refreshed) {
          conn = manager.getConnection()
          if (conn) {
            result = await forwardToBackend(conn, method, subUrl, bodyBuffer)
          }
        }
      }
      res.writeHead(result.statusCode, {
        'Content-Type': result.contentType,
        'Content-Length': result.body.length,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      })
      res.end(result.body)
    } catch (err) {
      sendJson(res, err?.statusCode || 502, {
        error: err?.message || '转发到本地叙事雷达后端失败',
        host: manager.getStatus(),
      })
    }
  }
}
