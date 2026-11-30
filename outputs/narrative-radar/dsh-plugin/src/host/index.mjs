import { RadarBackendManager } from './backend-manager.mjs'
import { createRadarProxyHandler } from './proxy.mjs'

export const name = 'narrative-radar'
export const inject = ['webServer']

export function apply(ctx, config = {}) {
  ctx.effect(() => {
    const manager = new RadarBackendManager(config, import.meta.url)
    const handler = createRadarProxyHandler(manager)
    const disposeRoute = ctx.webServer.register({
      kind: 'prefix',
      path: '/api/narrative-radar',
      handler,
    })
    // Warm up the managed local Python workbench in the background without blocking DSH startup.
    void manager.ensureReady().catch(() => {})
    return () => {
      disposeRoute?.()
      void manager.stop()
    }
  }, 'narrative-radar: backend manager + proxy')
}
