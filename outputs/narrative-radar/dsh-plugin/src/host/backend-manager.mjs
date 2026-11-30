import { spawn } from 'node:child_process'
import { existsSync, realpathSync } from 'node:fs'
import http from 'node:http'
import net from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const CSRF_META_RE = /<meta\s+name="radar-token"\s+content="([^"]+)"/i

export function extractCsrfToken(html) {
  if (typeof html !== 'string') return null
  const match = CSRF_META_RE.exec(html)
  return match ? match[1] : null
}

export function resolveProjectRoot(config = {}, moduleUrl = import.meta.url) {
  const explicit = config.projectRoot || process.env.NARRATIVE_RADAR_ROOT
  if (explicit && existsSync(path.join(explicit, 'radar_server.py'))) {
    return path.resolve(explicit)
  }
  const here = path.dirname(fileURLToPath(moduleUrl))
  let realHere = here
  try {
    realHere = realpathSync(here)
  } catch {
    realHere = here
  }
  const candidates = [
    path.resolve(realHere, '..', '..'),
    path.resolve(realHere, '..', '..', '..'),
    path.resolve(realHere, '..'),
    path.resolve(here, '..', '..'),
    path.resolve(here, '..', '..', '..'),
    path.resolve(here, '..'),
    process.cwd(),
  ]
  for (const dir of candidates) {
    if (existsSync(path.join(dir, 'radar_server.py'))) {
      return dir
    }
  }
  return path.resolve(explicit || path.resolve(realHere, '..', '..'))
}

export function resolvePythonPath(projectRoot, config = {}) {
  if (config.pythonPath && existsSync(config.pythonPath)) {
    return path.resolve(config.pythonPath)
  }
  const candidates = process.platform === 'win32'
    ? [path.join(projectRoot, '.venv-harness', 'Scripts', 'python.exe'), 'python']
    : [path.join(projectRoot, '.venv-harness', 'bin', 'python'), 'python3', 'python']
  for (const candidate of candidates) {
    if (candidate === 'python' || candidate === 'python3' || existsSync(candidate)) {
      return candidate
    }
  }
  return 'python'
}

function findFreePort(preferredPort = 0) {
  return new Promise((resolve, reject) => {
    const server = net.createServer()
    server.unref()
    server.once('error', () => {
      if (preferredPort) {
        findFreePort(0).then(resolve, reject)
      } else {
        reject(new Error('无法分配本地回环端口'))
      }
    })
    server.listen(preferredPort, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : 0
      server.close(() => resolve(port))
    })
  })
}

function probeRoot(port, timeoutMs = 2000) {
  return new Promise((resolve) => {
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port,
        path: '/',
        method: 'GET',
        headers: { Host: `127.0.0.1:${port}` },
        timeout: timeoutMs,
      },
      (res) => {
        let body = ''
        res.setEncoding('utf8')
        res.on('data', (chunk) => {
          if (body.length < 32768) body += chunk
        })
        res.on('end', () => {
          if (res.statusCode === 200) {
            const token = extractCsrfToken(body)
            resolve(token ? { ok: true, token } : { ok: false, error: '未找到工作台 CSRF 令牌' })
          } else {
            resolve({ ok: false, error: `HTTP ${res.statusCode}` })
          }
        })
      },
    )
    req.on('timeout', () => {
      req.destroy()
      resolve({ ok: false, error: '连接超时' })
    })
    req.on('error', (err) => {
      resolve({ ok: false, error: err.message })
    })
    req.end()
  })
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export class RadarBackendManager {
  #config
  #projectRoot
  #pythonPath
  #child = null
  #port = null
  #csrfToken = null
  #status = 'idle'
  #lastError = null
  #startedAt = null
  #managed = false
  #startPromise = null
  #disposed = false
  #recentStderr = []

  constructor(config = {}, moduleUrl = import.meta.url) {
    this.#config = { ...config }
    this.#projectRoot = resolveProjectRoot(config, moduleUrl)
    this.#pythonPath = resolvePythonPath(this.#projectRoot, config)
  }

  getStatus() {
    return {
      status: this.#status,
      port: this.#port,
      managed: this.#managed,
      projectRoot: this.#projectRoot,
      startedAt: this.#startedAt,
      lastError: this.#lastError,
      ready: this.#status === 'ready' && Boolean(this.#port && this.#csrfToken),
    }
  }

  getConnection() {
    if (this.#status !== 'ready' || !this.#port || !this.#csrfToken) {
      return null
    }
    return {
      port: this.#port,
      origin: `http://127.0.0.1:${this.#port}`,
      csrfToken: this.#csrfToken,
    }
  }

  async ensureReady() {
    if (this.#disposed) {
      throw new Error('叙事雷达插件已卸载')
    }
    if (this.#status === 'ready' && this.#port && this.#csrfToken) {
      return this.getConnection()
    }
    if (!this.#startPromise) {
      this.#startPromise = this.#startInternal().finally(() => {
        this.#startPromise = null
      })
    }
    return this.#startPromise
  }

  async refreshToken() {
    if (!this.#port) return null
    const probe = await probeRoot(this.#port, 3000)
    if (probe.ok) {
      this.#csrfToken = probe.token
      return probe.token
    }
    return null
  }

  async restart() {
    await this.stop()
    if (this.#startPromise) {
      await this.#startPromise.catch(() => {})
    }
    this.#disposed = false
    return this.ensureReady()
  }

  async #startInternal() {
    this.#status = 'starting'
    this.#lastError = null
    this.#recentStderr = []

    // Mode 1: explicit attach to an already-running local radar_server.py
    if (Number.isInteger(this.#config.attachPort) && this.#config.attachPort > 0) {
      const port = this.#config.attachPort
      const probe = await probeRoot(port, 3000)
      if (!probe.ok) {
        this.#status = 'error'
        this.#lastError = `无法连接指定本地工作台 127.0.0.1:${port}：${probe.error}`
        throw new Error(this.#lastError)
      }
      this.#managed = false
      this.#port = port
      this.#csrfToken = probe.token
      this.#startedAt = new Date().toISOString()
      this.#status = 'ready'
      return this.getConnection()
    }

    // Mode 2: spawn managed radar_server.py --no-startup-jobs on a dedicated loopback port
    const serverScript = path.join(this.#projectRoot, 'radar_server.py')
    if (!existsSync(serverScript)) {
      this.#status = 'error'
      this.#lastError = `未找到 radar_server.py（目录：${this.#projectRoot}）`
      throw new Error(this.#lastError)
    }

    const preferredPort = Number.isInteger(this.#config.port) && this.#config.port > 0 ? this.#config.port : 8793
    const port = await findFreePort(preferredPort)
    const args = ['-X', 'utf8', 'radar_server.py', '--port', String(port), '--no-startup-jobs']
    const child = spawn(this.#pythonPath, args, {
      cwd: this.#projectRoot,
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
    })
    this.#child = child
    this.#managed = true
    this.#port = port

    let spawnError = null
    child.once('error', (err) => {
      spawnError = err
      if (this.#child === child) {
        this.#child = null
        this.#csrfToken = null
        if (!this.#disposed) {
          this.#status = 'error'
          this.#lastError = `无法拉起本地 Python 后端（${this.#pythonPath}）：${err?.message || '未知错误'}`
        }
      }
    })
    // Always drain stdout so the OS pipe buffer can never stall radar_server.py.
    child.stdout?.resume()
    child.stderr?.setEncoding('utf8')
    child.stderr?.on('data', (chunk) => {
      const line = String(chunk).trim()
      if (line) {
        this.#recentStderr.push(line)
        if (this.#recentStderr.length > 10) this.#recentStderr.shift()
      }
    })
    child.once('exit', (code, signal) => {
      if (this.#child === child) {
        this.#child = null
        this.#csrfToken = null
        if (!this.#disposed && this.#status === 'ready') {
          this.#status = 'error'
          this.#lastError = `本地后端已退出（code=${code ?? 'null'}, signal=${signal ?? 'null'}）`
        }
      }
    })

    const timeoutMs = Number(this.#config.startupTimeoutMs) || 30000
    const deadline = Date.now() + timeoutMs
    let lastProbeError = ''
    while (Date.now() < deadline) {
      if (this.#disposed) {
        await this.#killChild()
        throw new Error('叙事雷达插件启动前已关闭')
      }
      if (spawnError) {
        this.#status = 'error'
        this.#lastError = `无法拉起本地 Python 后端（${this.#pythonPath}）：${spawnError.message || '未知错误'}`
        throw new Error(this.#lastError)
      }
      if (!this.#child || this.#child.exitCode !== null) {
        this.#status = 'error'
        const tail = this.#recentStderr.slice(-2).join(' | ')
        this.#lastError = `本地后端启动失败（退出码 ${child.exitCode}）${tail ? `：${tail}` : ''}`
        throw new Error(this.#lastError)
      }
      const probe = await probeRoot(port, 1500)
      if (probe.ok) {
        this.#csrfToken = probe.token
        this.#startedAt = new Date().toISOString()
        this.#status = 'ready'
        return this.getConnection()
      }
      if (probe.error) lastProbeError = probe.error
      await sleep(250)
    }

    // Timeout cleans up the stalled child WITHOUT marking the plugin as disposed,
    // so subsequent retries / requests can still recover cleanly.
    await this.#killChild()
    this.#status = 'error'
    const tail = this.#recentStderr.slice(-2).join(' | ')
    const detail = tail || lastProbeError
    this.#lastError = `等待本地叙事雷达后端就绪超时（${Math.max(1, Math.round(timeoutMs / 1000))} 秒）${detail ? `：${detail}` : ''}`
    throw new Error(this.#lastError)
  }

  async #killChild() {
    const child = this.#child
    this.#child = null
    this.#csrfToken = null
    if (child && child.exitCode === null) {
      await new Promise((resolve) => {
        const timer = setTimeout(() => {
          try { child.kill('SIGKILL') } catch {}
          resolve()
        }, 3000)
        child.once('exit', () => {
          clearTimeout(timer)
          resolve()
        })
        try {
          child.kill()
        } catch {
          clearTimeout(timer)
          resolve()
        }
      })
    }
  }

  async stop() {
    this.#disposed = true
    await this.#killChild()
    this.#status = 'stopped'
  }
}
