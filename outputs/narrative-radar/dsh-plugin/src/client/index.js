import { createWorkbenchComponent } from './App.js'

export const PANEL_ID = 'narrative-radar'
export const LOCALE_NS = 'narrativeRadar'

export const inject = ['slots', 'locale', 'layout']

const LOCALES = {
  zh: { panel: '叙事雷达' },
  en: { panel: 'Narrative Radar' },
}

export function createRadarIconComponent(React) {
  const h = React.createElement
  return function NarrativeRadarIcon({ size = 18 }) {
    return h('svg', {
      width: size,
      height: size,
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      strokeWidth: 1.8,
      strokeLinecap: 'round',
      strokeLinejoin: 'round',
      'aria-hidden': 'true',
    },
      h('circle', { cx: 12, cy: 12, r: 9, opacity: 0.9 }),
      h('circle', { cx: 12, cy: 12, r: 5, opacity: 0.55 }),
      h('circle', { cx: 12, cy: 12, r: 1.6, fill: 'currentColor', stroke: 'none' }),
      h('path', { d: 'M12 12 L18.2 5.8' }),
    )
  }
}

export function createClientPlugin(React) {
  const NarrativeRadarWorkbench = createWorkbenchComponent(React)
  const NarrativeRadarIcon = createRadarIconComponent(React)

  function apply(ctx) {
    ctx.effect(() => ctx.locale.register(LOCALE_NS, LOCALES), 'narrative-radar: locales')
    const t = ctx.locale.bind(LOCALE_NS)

    ctx.effect(function* () {
      yield ctx.slots.inject('main', () =>
        ctx.slots.register({
          name: 'main',
          key: PANEL_ID,
          locale: LOCALE_NS,
          inject: () => ({
            openMainSession: (prompt) => {
              const ws = ctx.get ? ctx.get('uiWorkspace') : ctx.uiWorkspace
              if (ws && typeof ws.startSession === 'function') {
                ws.startSession(undefined, { prompt, whenDraftExists: 'append' })
              }
            },
          }),
        }, NarrativeRadarWorkbench),
      )

      yield ctx.slots.inject('sidebar.panellist', () =>
        ctx.slots.register({
          name: 'sidebar.panellist',
          id: PANEL_ID,
          order: 30,
          locale: LOCALE_NS,
          label: () => t('panel'),
        }, NarrativeRadarIcon),
      )
    }, 'narrative-radar: workbench panel')
  }

  return { name: PANEL_ID, inject, apply }
}
