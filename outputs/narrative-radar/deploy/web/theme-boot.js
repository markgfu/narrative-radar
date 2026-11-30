/* Pre-paint theme bootstrap: follows OS prefers-color-scheme by default (zero flash). */
(() => {
  'use strict';
  const KEY = 'narrative_radar_theme_mode';
  const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function readMode() {
    try {
      const saved = localStorage.getItem(KEY);
      if (saved === 'light' || saved === 'dark' || saved === 'auto') return saved;
    } catch { /* ignore */ }
    return 'auto';
  }

  function applyTheme(mode) {
    const isDark = mode === 'dark' || (mode === 'auto' && Boolean(mq && mq.matches));
    const root = document.documentElement;
    root.dataset.themeMode = mode;
    root.dataset.resolvedTheme = isDark ? 'dark' : 'light';
    if (document.body) {
      if (isDark) document.body.setAttribute('data-ds-dark-theme', '1');
      else document.body.removeAttribute('data-ds-dark-theme');
    }
    window.dispatchEvent(new CustomEvent('nr-theme-changed', { detail: { mode, isDark } }));
  }

  function setMode(mode) {
    const valid = mode === 'light' || mode === 'dark' ? mode : 'auto';
    try { localStorage.setItem(KEY, valid); } catch { /* ignore */ }
    applyTheme(valid);
  }

  window.__NR_THEME__ = {
    getMode: readMode,
    setMode,
    cycle() {
      const order = ['auto', 'light', 'dark'];
      const next = order[(order.indexOf(readMode()) + 1) % order.length];
      setMode(next);
      return next;
    },
    isDark() {
      return document.documentElement.dataset.resolvedTheme === 'dark';
    },
  };

  applyTheme(readMode());
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => applyTheme(readMode()), { once: true });
  }
  if (mq) {
    const onChange = () => { if (readMode() === 'auto') applyTheme('auto'); };
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onChange);
    else if (typeof mq.addListener === 'function') mq.addListener(onChange);
  }
})();
