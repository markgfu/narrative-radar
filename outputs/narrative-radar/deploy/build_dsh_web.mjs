import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(__dirname, '..')
const pluginRoot = path.join(repoRoot, 'dsh-plugin')
const webOutDir = path.join(__dirname, 'web')

mkdirSync(webOutDir, { recursive: true })

function stripImportsAndExports(source) {
  return source
    .replace(/^import\s+[\s\S]*?\s+from\s+['"]([^'"]+)['"]\s*;?\r?\n?/gm, '')
    .replace(/^export\s+(?=(?:async\s+)?function|class|const|let|var)/gm, '')
    .trim()
}

function replaceOnce(source, target, replacement, label) {
  if (!source.includes(target)) {
    throw new Error(`Expected patch target not found in ${label}: ${target.slice(0, 80)}`)
  }
  return source.replace(target, replacement)
}

const files = [
  path.join(pluginRoot, 'src', 'client', 'api.js'),
  path.join(pluginRoot, 'src', 'client', 'styles.js'),
  path.join(pluginRoot, 'src', 'client', 'components', 'TopBar.js'),
  path.join(pluginRoot, 'src', 'client', 'components', 'CopilotPanel.js'),
  path.join(pluginRoot, 'src', 'client', 'components', 'DailyBriefModals.js'),
  path.join(pluginRoot, 'src', 'client', 'components', 'NarrativeNetworkPanel.js'),
  path.join(pluginRoot, 'src', 'client', 'views', 'HomeView.js'),
  path.join(pluginRoot, 'src', 'client', 'views', 'DiscoveryView.js'),
  path.join(pluginRoot, 'src', 'client', 'views', 'TrackingView.js'),
  path.join(pluginRoot, 'src', 'client', 'views', 'EtfView.js'),
  path.join(pluginRoot, 'src', 'client', 'views', 'KnowledgeView.js'),
  path.join(pluginRoot, 'src', 'client', 'views', 'SettingsView.js'),
  path.join(pluginRoot, 'src', 'client', 'App.js'),
]

const sections = files.map((file) => {
  let code = stripImportsAndExports(readFileSync(file, 'utf8'))
  const rel = path.relative(repoRoot, file).replace(/\\/g, '/')

  if (rel.endsWith('src/client/api.js')) {
    code = replaceOnce(
      code,
      `'X-NR-Plugin': '1',`,
      `'X-NR-Plugin': '1',\n        'X-Narrative-CSRF': getPublicCsrfToken(),`,
      rel,
    )
    code = replaceOnce(
      code,
      `async function apiPost(`,
      `function getPublicCsrfToken() {
  const el = typeof document !== 'undefined' ? document.querySelector('meta[name="radar-token"]') : null
  return el ? (el.getAttribute('content') || '') : ''
}

let _cachedCatalogMeta = null
async function ensureCatalogMeta() {
  if (_cachedCatalogMeta && Date.now() - _cachedCatalogMeta.ts < 60000) return _cachedCatalogMeta
  const summary = await apiGet('/api/catalog/summary', { timeoutMs: 12000 })
  _cachedCatalogMeta = {
    revision: summary?.revision,
    dataset_id: summary?.scope?.dataset_id,
    ts: Date.now(),
  }
  return _cachedCatalogMeta
}

async function normalizeChatPayload(path, body) {
  if (path !== '/api/chat/run' || !body || typeof body !== 'object') return body
  const next = { ...body }
  if (!next.selection || typeof next.selection !== 'object' || !next.selection.kind || !next.selection.id) {
    next.selection = { kind: 'workspace', id: 'workspace' }
  }
  if (!next.action || next.action === 'ask') {
    next.action = 'research'
  }
  if (next.expected_revision === undefined || next.expected_dataset_id === undefined) {
    const meta = await ensureCatalogMeta()
    if (meta.revision !== undefined) next.expected_revision = meta.revision
    if (meta.dataset_id !== undefined) next.expected_dataset_id = meta.dataset_id
  }
  if (next.use_knowledge === true && !Number.isInteger(next.expected_knowledge_revision)) {
    try {
      const kb = await apiGet('/api/knowledge/state', { timeoutMs: 12000 })
      if (Number.isInteger(kb?.revision)) next.expected_knowledge_revision = kb.revision
      else next.use_knowledge = false
    } catch {
      next.use_knowledge = false
    }
  }
  return next
}

function normalizeChatResponse(path, data) {
  if (path === '/api/chat/run' && typeof window !== 'undefined') {
    window.dispatchEvent(new Event('nr-quota-refresh'))
  }
  if (path === '/api/chat/job' && data && typeof data === 'object') {
    const ans = data.answer || data.result?.answer
    if (ans && typeof ans === 'object' && typeof ans.answer_chinese === 'string' && !ans.text) {
      ans.text = ans.answer_chinese
    }
  }
  return data
}

async function apiPost(`,
      rel,
    )
    code = replaceOnce(
      code,
      `body: JSON.stringify(body),`,
      `body: JSON.stringify(await normalizeChatPayload(path, body)),`,
      rel,
    )
    code = replaceOnce(
      code,
      `return data\n  } finally {\n    clearTimeout(timer)\n    if (signal) signal.removeEventListener('abort', onAbort)\n  }\n}\n\nfunction safeJsonParse`,
      `return normalizeChatResponse(path, data)\n  } finally {\n    clearTimeout(timer)\n    if (signal) signal.removeEventListener('abort', onAbort)\n  }\n}\n\nfunction safeJsonParse`,
      rel,
    )
  }

  if (rel.endsWith('src/client/components/TopBar.js')) {
    code = replaceOnce(
      code,
      `const { useState } = React`,
      `const { useState, useEffect } = React
  const [themeMode, setThemeMode] = useState(() => (typeof window !== 'undefined' && window.__NR_THEME__ ? window.__NR_THEME__.getMode() : 'auto'))
  useEffect(() => {
    const onTheme = (e) => { if (e?.detail?.mode) setThemeMode(e.detail.mode) }
    window.addEventListener('nr-theme-changed', onTheme)
    return () => window.removeEventListener('nr-theme-changed', onTheme)
  }, [])
  const themeLabel = themeMode === 'auto' ? '◐ 跟随系统' : themeMode === 'dark' ? '☾ 深色' : '☀ 浅色'`,
      rel,
    )
    code = replaceOnce(
      code,
      `h('div', { className: 'nr-brand', title: hostReady ? '本地叙事雷达后端已连接' : '正在连接本地后端' },
        h('span', { className: 'nr-brand-dot', style: hostReady ? undefined : { background: '#f59e0b' } }),
        h('span', null, '叙事雷达'),
      ),`,
      `h('div', { className: 'nr-brand', title: hostReady ? '公开在线研究服务已连接' : '正在连接研究服务' },
        h('span', { className: 'nr-brand-dot', style: hostReady ? undefined : { background: '#f59e0b' } }),
        h('span', null, '叙事雷达'),
        h('span', { className: 'nr-web-brand-tag' }, '研究站'),
      ),`,
      rel,
    )
    code = replaceOnce(
      code,
      `      h('button', {\n        type: 'button',\n        className: \`nr-copilot-toggle\${copilotOpen ? ' is-open' : ''}\`,\n        'aria-pressed': copilotOpen,\n        onClick: onToggleCopilot,\n      }, '✦ DeepSeek'),`,
      `      h('button', {\n        type: 'button',\n        className: 'nr-theme-btn',\n        title: '切换浅色/深色主题（默认跟随本机系统设置）',\n        onClick: () => { if (window.__NR_THEME__) setThemeMode(window.__NR_THEME__.cycle()) },\n      }, themeLabel),\n      h('button', {\n        type: 'button',\n        className: \`nr-copilot-toggle\${copilotOpen ? ' is-open' : ''}\`,\n        'aria-pressed': copilotOpen,\n        onClick: onToggleCopilot,\n      }, copilotOpen ? '收起助手' : '✦ 研究助手'),`,
      rel,
    )
  }

  if (rel.endsWith('src/client/components/CopilotPanel.js')) {
    code = replaceOnce(
      code,
      `text: '我能看到你当前的页面、原文选段、叙事档案和 ETF 观察。回答严格基于本机已保存资料与知识库授权范围；凡是写入线索、收藏知识库或修改权限的操作，都会先给出预览卡片，等你确认后才执行。',`,
      `text: '我能看到你当前浏览的页面、原文选段、叙事档案与 ETF 观察。回答严格基于公开研究库与已保存原文出处；凡涉及记录线索或收藏操作，都会先给出预览卡片，等你确认后执行。',`,
      rel,
    )
    code = replaceOnce(
      code,
      `text: \`未能完成本次协同回答：\${err?.message || '未知错误'}。\\n提示：你也可以点击右上角「转主会话」，直接用 DeepSeek Harness 客户端当前模型继续分析。\`,`,
      `text: \`未能完成本次研究回答：\${err?.message || '未知错误'}。请稍后再试或查看今日 AI 额度。\`,`,
      rel,
    )
    code = replaceOnce(
      code,
      `h('strong', { style: { fontSize: '13px' } }, '✦ DeepSeek 协同'),`,
      `h('strong', { style: { fontSize: '13px' } }, '✦ AI 研究助手'),`,
      rel,
    )
  }

  if (rel.endsWith('src/client/views/HomeView.js')) {
    code = replaceOnce(
      code,
      `return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
    // Compact single-row digest banner matching Screenshot 1`,
      `return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
    // Website editorial intro strip (distinct from embedded IDE plugin pane)
    h('section', { className: 'nr-web-hero', 'aria-label': '站点概览' },
      h('div', { className: 'nr-web-hero-title' },
        h('h1', null, '叙事雷达 · ETF 叙事与实证研究台'),
        h('span', { className: 'nr-web-hero-sub' }, '原文可回溯 · 时间轴分离 · 跨平台主张与 ETF 对照'),
      ),
      h('div', { className: 'nr-web-hero-actions' },
        h('button', { type: 'button', className: 'nr-btn is-primary', onClick: () => props.onOpenNetwork?.() }, '跨叙事关系图谱 →'),
        h('button', { type: 'button', className: 'nr-btn', onClick: () => onOpenForecast?.() }, '五日预测实验 →'),
      ),
    ),
    // Compact single-row digest banner`,
      rel,
    )
  }

  if (rel.endsWith('src/client/views/TrackingView.js')) {
    code = replaceOnce(
      code,
      `const [subTab, setSubTab] = useState('overview')`,
      `const [subTab, setSubTab] = useState('overview')
  useEffect(() => {
    if (props.initialSubTab === 'network') {
      setNetworkCollapsed(false)
      setTimeout(() => {
        document.getElementById('nr-tracking-network-section')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }, 40)
    }
  }, [props.initialSubTab])`,
      rel,
    )
  }

  if (rel.endsWith('src/client/views/SettingsView.js')) {
    code = replaceOnce(
      code,
      `h('h2', { className: 'nr-card-title' }, 'DeepSeek Harness 插件托管后端'),`,
      `h('h2', { className: 'nr-card-title' }, '公开在线研究服务状态'),`,
      rel,
    )
  }

  if (rel.endsWith('src/client/App.js')) {
    code = replaceOnce(
      code,
      `const [activeWatchId, setActiveWatchId] = useState('')`,
      `const [activeWatchId, setActiveWatchId] = useState('')
    const [activeTrackingSubTab, setActiveTrackingSubTab] = useState('')`,
      rel,
    )
    code = replaceOnce(
      code,
      `function handleOpenTracking(watchId) {`,
      `function handleOpenNetwork() {
      setActiveTrackingSubTab('network')
      setActiveTab('tracking')
    }

    function handleOpenTracking(watchId) {
      setActiveTrackingSubTab('overview')`,
      rel,
    )
    code = replaceOnce(
      code,
      `onOpenTracking: handleOpenTracking,`,
      `onOpenTracking: handleOpenTracking,
                  onOpenNetwork: handleOpenNetwork,`,
      rel,
    )
    code = replaceOnce(
      code,
      `initialWatchId: activeWatchId,`,
      `initialWatchId: activeWatchId,
                      initialSubTab: activeTrackingSubTab,`,
      rel,
    )
    code = replaceOnce(
      code,
      `setLoadError(err?.message || '无法连接叙事雷达本地插件代理')`,
      `setLoadError(err?.message || '暂时无法连接在线研究服务')`,
      rel,
    )
    code = replaceOnce(
      code,
      `'正在启动并连接本地叙事雷达后端（首次启动约需 1–3 秒）…'`,
      `'正在加载公开研究工作台数据…'`,
      rel,
    )
    code = replaceOnce(
      code,
      `                          onRefreshAll: () => void loadAll(),\n                        }),\n        ),`,
      `                          onRefreshAll: () => void loadAll(),\n                        }),\n          h('footer', { className: 'nr-web-footer' },\n            h('span', null, '叙事雷达 Narrative Radar · 公开在线研究工作台 · 原文可回溯，观察有边界'),\n            h('span', null, '已隔离作者私有笔记与本地凭据 · AI 对话额度每日北京时间 00:00 重置'),\n          ),\n        ),`,
      rel,
    )
  }

  return `// --- ${rel} ---\n${code}`
})

const bundle = `// Auto-generated by deploy/build_dsh_web.mjs — Standalone Public Web Edition of Narrative Radar.
(() => {
  'use strict';
  const React = window.React;
  const ReactDOM = window.ReactDOM;
  if (!React || !ReactDOM) {
    const root = document.getElementById('root');
    if (root) root.textContent = '界面运行时加载失败，请刷新页面重试。';
    return;
  }

${sections.join('\n\n')}

  function installQuotaIndicator() {
    let timer = null;
    async function refreshQuota() {
      if (document.hidden) return;
      try {
        const res = await fetch('/public/status', { method: 'GET', credentials: 'same-origin', cache: 'no-store' });
        if (!res.ok) return;
        const status = await res.json();
        const badge = document.querySelector('.nr-copilot-head .nr-badge');
        if (badge && Number.isSafeInteger(status.session_remaining)) {
          if (status.session_remaining >= 10000) {
            badge.textContent = 'AI 在线';
            badge.title = 'AI 研究助手已连接（当前未设问答次数限制）';
          } else {
            badge.textContent = status.session_remaining > 0
              ? '今日余 ' + status.session_remaining + ' 次'
              : '今日额度已用完';
            badge.title = '个人今日 AI 余额 ' + status.session_remaining + ' 次；全站今日任务余额 ' + (status.global_remaining ?? '-') + ' 次（北京时间次日 00:00 重置）';
          }
        }
      } catch { /* ignore */ }
      clearTimeout(timer);
      timer = setTimeout(refreshQuota, 45000);
    }
    setTimeout(refreshQuota, 1200);
    window.addEventListener('nr-quota-refresh', () => setTimeout(refreshQuota, 600));
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) void refreshQuota();
    });
  }

  function mountApp() {
    const rootEl = document.getElementById('root');
    if (!rootEl) return;
    const Workbench = createWorkbenchComponent(React);
    if (typeof ReactDOM.createRoot === 'function') {
      ReactDOM.createRoot(rootEl).render(React.createElement(Workbench, {}));
    } else {
      ReactDOM.render(React.createElement(Workbench, {}), rootEl);
    }
    installQuotaIndicator();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountApp, { once: true });
  } else {
    mountApp();
  }
})();
`

writeFileSync(path.join(webOutDir, 'dsh-web-bundle.js'), bundle, 'utf8')
console.log(`Built deploy/web/dsh-web-bundle.js (${Buffer.byteLength(bundle)} bytes)`)
