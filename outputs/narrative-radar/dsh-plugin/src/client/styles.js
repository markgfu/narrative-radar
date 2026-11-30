const STYLE_ID = 'dsh-narrative-radar-styles'

export const WORKBENCH_CSS = `
.nr-shell {
  --nr-bg: var(--dsw-alias-bg-base, #f6f8f6);
  --nr-surface: var(--dsw-alias-card-fill, #ffffff);
  --nr-surface-2: var(--dsw-alias-bg-layer-1, #f0f4f1);
  --nr-surface-3: var(--dsw-alias-bg-layer-2, #e7eee9);
  --nr-border: var(--dsw-alias-border-l1, rgba(16, 42, 28, 0.12));
  --nr-border-strong: var(--dsw-alias-border-l2, rgba(16, 42, 28, 0.2));
  --nr-text: var(--dsw-alias-label-primary, #14221a);
  --nr-text-2: var(--dsw-alias-label-secondary, #475b50);
  --nr-text-3: var(--dsw-alias-label-tertiary, #6b7d72);
  --nr-accent: #18794e;
  --nr-accent-soft: rgba(24, 121, 78, 0.11);
  --nr-accent-border: rgba(24, 121, 78, 0.34);
  --nr-blue: #3b82f6;
  --nr-blue-soft: rgba(59, 130, 246, 0.12);
  --nr-up: #d9463e;
  --nr-up-soft: rgba(217, 70, 62, 0.12);
  --nr-down: #1f9d63;
  --nr-down-soft: rgba(31, 157, 99, 0.12);
  --nr-amber: #c27803;
  --nr-amber-soft: rgba(245, 158, 11, 0.14);
  --nr-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;

  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
  min-width: 0;
  background: var(--nr-bg);
  color: var(--nr-text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 13px;
  line-height: 1.5;
  overflow: hidden;
}

body[data-ds-dark-theme] .nr-shell {
  --nr-bg: var(--dsw-alias-bg-base, #131517);
  --nr-surface: var(--dsw-alias-card-fill, #1b1d20);
  --nr-surface-2: var(--dsw-alias-bg-layer-1, #222529);
  --nr-surface-3: var(--dsw-alias-bg-layer-2, #2a2e34);
  --nr-border: var(--dsw-alias-border-l1, rgba(255, 255, 255, 0.09));
  --nr-border-strong: var(--dsw-alias-border-l2, rgba(255, 255, 255, 0.16));
  --nr-text: var(--dsw-alias-label-primary, #eef1f4);
  --nr-text-2: var(--dsw-alias-label-secondary, #a8b0bc);
  --nr-text-3: var(--dsw-alias-label-tertiary, #77808d);
  --nr-accent: #38c172;
  --nr-accent-soft: rgba(56, 193, 114, 0.14);
  --nr-accent-border: rgba(56, 193, 114, 0.36);
  --nr-blue: #60a5fa;
  --nr-blue-soft: rgba(96, 165, 250, 0.16);
  --nr-up: #f0655b;
  --nr-up-soft: rgba(240, 101, 91, 0.14);
  --nr-down: #34d399;
  --nr-down-soft: rgba(52, 211, 153, 0.14);
  --nr-amber: #fbbf24;
  --nr-amber-soft: rgba(251, 191, 36, 0.15);
}

.nr-shell *, .nr-shell *::before, .nr-shell *::after {
  box-sizing: border-box;
}

/* Top bar */
.nr-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  height: 46px;
  padding: 0 14px;
  background: var(--nr-surface);
  border-bottom: 1px solid var(--nr-border);
  flex-shrink: 0;
  position: relative;
  z-index: 20;
}

.nr-topbar-left {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.nr-topbar-left::-webkit-scrollbar { display: none; }

.nr-brand {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-weight: 650;
  font-size: 14px;
  color: var(--nr-text);
  padding-right: 10px;
  margin-right: 4px;
  border-right: 1px solid var(--nr-border);
  white-space: nowrap;
}

.nr-brand-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--nr-accent);
  box-shadow: 0 0 0 3px var(--nr-accent-soft);
}

.nr-nav-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--nr-text-2);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.nr-nav-btn:hover { background: var(--nr-surface-2); color: var(--nr-text); }
.nr-nav-btn.is-active {
  background: var(--nr-accent-soft);
  color: var(--nr-accent);
  border-color: var(--nr-accent-border);
  font-weight: 600;
}

.nr-topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

/* Global command search box + dropdown */
.nr-search-wrap {
  position: relative;
}

.nr-search-box {
  width: 195px;
  height: 29px;
  padding: 0 10px;
  border-radius: 7px;
  border: 1px solid var(--nr-border);
  background: var(--nr-surface-2);
  color: var(--nr-text);
  font-size: 12px;
  outline: none;
}

.nr-search-box:focus { border-color: var(--nr-accent); width: 240px; }

.nr-search-dropdown {
  position: absolute;
  top: 34px;
  right: 0;
  width: 340px;
  max-height: 380px;
  overflow-y: auto;
  background: var(--nr-surface);
  border: 1px solid var(--nr-border-strong);
  border-radius: 10px;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  z-index: 100;
}

.nr-search-group-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--nr-text-3);
  padding: 2px 6px;
}

.nr-search-hit {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 6px 8px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--nr-text);
  font-size: 12px;
  cursor: pointer;
  text-align: left;
}

.nr-search-hit:hover { background: var(--nr-surface-2); }

.nr-ticker-strip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0 8px;
  height: 29px;
  border-radius: 7px;
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.nr-ticker-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  color: var(--nr-text-2);
  background: none;
  border: none;
  padding: 0;
  font: inherit;
}

.nr-ticker-item:hover { color: var(--nr-text); }

.nr-copilot-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 29px;
  padding: 0 11px;
  border-radius: 7px;
  border: 1px solid var(--nr-border-strong);
  background: var(--nr-surface-2);
  color: var(--nr-text);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.nr-copilot-toggle.is-open {
  background: var(--nr-blue-soft);
  border-color: var(--nr-blue);
  color: var(--nr-blue);
}

/* Main workspace body + right DeepSeek Copilot dock */
.nr-body {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}

.nr-main {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 16px 18px;
  container-type: inline-size;
}

.nr-copilot {
  width: 320px;
  max-width: 320px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  background: var(--nr-surface);
  border-left: 1px solid var(--nr-border);
}

/* Common cards, badges, tables, split layouts */
.nr-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 13px;
  border-radius: 10px;
  background: var(--nr-surface);
  border: 1px solid var(--nr-border);
  margin-bottom: 10px;
}

.nr-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.nr-home-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-items: stretch;
}

.nr-home-card {
  height: 318px;
  overflow: hidden;
}

.nr-home-card-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-right: 2px;
}

@container (max-width: 640px) {
  .nr-grid-2, .nr-home-grid { grid-template-columns: 1fr; }
  .nr-home-card { height: auto; max-height: 360px; }
}

@media (max-width: 1020px) {
  .nr-ticker-strip { display: none; }
}

.nr-card {
  background: var(--nr-surface);
  border: 1px solid var(--nr-border);
  border-radius: 10px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
}

.nr-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-shrink: 0;
}

.nr-card-title {
  font-size: 13.5px;
  font-weight: 650;
  color: var(--nr-text);
  margin: 0;
}

.nr-muted { color: var(--nr-text-2); }
.nr-quiet { color: var(--nr-text-3); font-size: 11.5px; }
.nr-num { font-variant-numeric: tabular-nums; font-family: var(--nr-mono); }
.nr-up { color: var(--nr-up); }
.nr-down { color: var(--nr-down); }

.nr-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 550;
  border: 1px solid var(--nr-border);
  background: var(--nr-surface-2);
  color: var(--nr-text-2);
  white-space: nowrap;
}

.nr-badge.is-green { background: var(--nr-accent-soft); border-color: var(--nr-accent-border); color: var(--nr-accent); }
.nr-badge.is-blue { background: var(--nr-blue-soft); border-color: rgba(96, 165, 250, 0.35); color: var(--nr-blue); }
.nr-badge.is-amber { background: var(--nr-amber-soft); border-color: rgba(245, 158, 11, 0.35); color: var(--nr-amber); }
.nr-badge.is-red { background: var(--nr-up-soft); border-color: rgba(240, 101, 91, 0.35); color: var(--nr-up); }

.nr-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 27px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--nr-border-strong);
  background: var(--nr-surface-2);
  color: var(--nr-text);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}

.nr-btn:hover:not(:disabled) { background: var(--nr-surface-3); }
.nr-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.nr-btn.is-primary {
  background: var(--nr-accent);
  border-color: var(--nr-accent);
  color: #ffffff;
}
.nr-btn.is-primary:hover:not(:disabled) { filter: brightness(1.06); }

.nr-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  align-items: center;
}

.nr-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 25px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--nr-border);
  background: var(--nr-surface-2);
  color: var(--nr-text-2);
  font-size: 12px;
  cursor: pointer;
}

.nr-pill.is-active {
  background: var(--nr-accent-soft);
  border-color: var(--nr-accent-border);
  color: var(--nr-accent);
  font-weight: 600;
}

.nr-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.nr-row {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--nr-border);
  background: var(--nr-surface-2);
  cursor: pointer;
  text-align: left;
  color: inherit;
  transition: border-color 0.15s, background 0.15s;
}

.nr-row:hover { border-color: var(--nr-border-strong); }
.nr-row.is-selected {
  border-color: var(--nr-accent);
  background: var(--nr-accent-soft);
}

.nr-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.nr-row-title {
  font-weight: 600;
  color: var(--nr-text);
  font-size: 12.5px;
}

/* Split panes */
.nr-split {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 12px;
  min-height: calc(100% - 8px);
}

.nr-split-narrow {
  display: grid;
  grid-template-columns: 205px minmax(0, 1fr);
  gap: 12px;
  min-height: calc(100% - 8px);
}

@media (max-width: 920px) {
  .nr-split, .nr-split-narrow { grid-template-columns: 1fr; }
}

.nr-reader-body {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13.5px;
  line-height: 1.72;
  color: var(--nr-text);
  padding: 13px;
  border-radius: 9px;
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
  user-select: text;
}

.nr-highlight-quote {
  background: var(--nr-amber-soft);
  border-bottom: 2px solid var(--nr-amber);
  padding: 1px 2px;
  border-radius: 3px;
}

/* Compact inline ETF metrics bar (matches Screenshot 2 header density) */
.nr-etf-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--nr-border);
}

.nr-etf-inline-metrics {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12px;
}

.nr-inline-stat {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
}

.nr-inline-stat small {
  font-size: 10.5px;
  color: var(--nr-text-3);
}

.nr-inline-stat strong {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  font-family: var(--nr-mono);
}

.nr-table-wrap {
  width: 100%;
  overflow-x: auto;
}

.nr-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.nr-table th, .nr-table td {
  padding: 6px 8px;
  text-align: left;
  border-bottom: 1px solid var(--nr-border);
  vertical-align: top;
}

.nr-table th {
  color: var(--nr-text-3);
  font-weight: 550;
  white-space: nowrap;
}

.nr-table tr:hover td { background: var(--nr-surface-2); }

.nr-kpi-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 8px;
}

.nr-kpi {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
}

.nr-kpi-label { font-size: 11px; color: var(--nr-text-3); }
.nr-kpi-val { font-size: 16px; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }

/* Copilot right panel */
.nr-copilot-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--nr-border);
}

.nr-copilot-ctx {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  padding: 8px 11px;
  border-bottom: 1px solid var(--nr-border);
  background: var(--nr-surface-2);
}

.nr-ctx-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11px;
  background: var(--nr-surface);
  border: 1px solid var(--nr-border-strong);
  color: var(--nr-text-2);
  max-width: 100%;
}

.nr-ctx-pill button {
  background: none;
  border: none;
  color: var(--nr-text-3);
  cursor: pointer;
  padding: 0 1px;
  font-size: 12px;
  line-height: 1;
}

.nr-copilot-messages {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.nr-msg {
  padding: 9px 11px;
  border-radius: 9px;
  font-size: 12.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.nr-msg.is-assistant {
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
  color: var(--nr-text);
}

.nr-msg.is-user {
  background: var(--nr-accent-soft);
  border: 1px solid var(--nr-accent-border);
  color: var(--nr-text);
  align-self: flex-end;
  max-width: 92%;
}

.nr-preview-card {
  margin-top: 8px;
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid var(--nr-accent-border);
  background: var(--nr-surface);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.nr-copilot-foot {
  padding: 9px 11px;
  border-top: 1px solid var(--nr-border);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.nr-prompt-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.nr-chip {
  padding: 4px 8px;
  border-radius: 6px;
  border: 1px solid var(--nr-border);
  background: var(--nr-surface-2);
  color: var(--nr-text-2);
  font-size: 11.5px;
  cursor: pointer;
  text-align: left;
}

.nr-chip:hover { border-color: var(--nr-accent); color: var(--nr-text); }

.nr-composer {
  display: flex;
  gap: 6px;
  align-items: flex-end;
}

.nr-composer textarea {
  flex: 1 1 auto;
  min-height: 50px;
  max-height: 110px;
  padding: 7px 9px;
  border-radius: 8px;
  border: 1px solid var(--nr-border-strong);
  background: var(--nr-surface-2);
  color: var(--nr-text);
  font: inherit;
  font-size: 12.5px;
  resize: vertical;
  outline: none;
}

.nr-composer textarea:focus { border-color: var(--nr-accent); }

.nr-empty {
  padding: 18px;
  text-align: center;
  color: var(--nr-text-3);
  border: 1px dashed var(--nr-border-strong);
  border-radius: 9px;
  font-size: 12.5px;
}

.nr-select, .nr-input {
  height: 28px;
  padding: 0 8px;
  border-radius: 6px;
  border: 1px solid var(--nr-border-strong);
  background: var(--nr-surface-2);
  color: var(--nr-text);
  font-size: 12px;
}

.nr-textarea {
  width: 100%;
  min-height: 60px;
  padding: 8px;
  border-radius: 7px;
  border: 1px solid var(--nr-border-strong);
  background: var(--nr-surface-2);
  color: var(--nr-text);
  font: inherit;
  font-size: 12.5px;
}

.nr-modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.58);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 9999;
  padding: 18px;
}

.nr-modal {
  width: min(760px, 100%);
  max-height: 86vh;
  overflow-y: auto;
  background: var(--nr-surface);
  border: 1px solid var(--nr-border-strong);
  border-radius: 12px;
  padding: 15px 18px;
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.nr-kv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 8px;
}

.nr-kv {
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
}

.nr-kv small { display: block; font-size: 11px; color: var(--nr-text-3); }
.nr-kv strong { font-size: 12.5px; color: var(--nr-text); }

/* Cross-narrative interactive relationship graph */
.nr-tracking-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.nr-tracking-split {
  min-height: 440px;
}

.nr-net-section {
  flex-shrink: 0;
}

.nr-net-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.nr-net-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.nr-net-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(260px, 1fr);
  gap: 10px;
  align-items: start;
}

@media (max-width: 1080px) {
  .nr-net-layout { grid-template-columns: 1fr; }
}

.nr-net-stage {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
  border-radius: 10px;
  padding: 10px;
}

.nr-net-canvas {
  width: 100%;
  overflow: hidden;
  border-radius: 8px;
  background: var(--nr-bg);
  border: 1px solid var(--nr-border);
}

.nr-net-svg {
  display: block;
  width: 100%;
  height: auto;
  min-height: 360px;
  max-height: 500px;
  user-select: none;
}

.nr-net-edge { cursor: pointer; outline: none; }
.nr-net-hit { fill: none; stroke: transparent; stroke-width: 18; }
.nr-net-line { fill: none; stroke-width: 2; transition: stroke-width 0.15s ease, opacity 0.15s ease; }
.nr-net-edge.is-documented .nr-net-line { stroke: var(--nr-accent); }
.nr-net-edge.is-association .nr-net-line { stroke: var(--nr-blue); stroke-dasharray: 2 5; stroke-linecap: round; stroke-width: 2.3; }
.nr-net-edge.is-pending .nr-net-line { stroke: var(--nr-amber); stroke-dasharray: 6 5; }
.nr-net-arrow.is-documented path { fill: var(--nr-accent); }
.nr-net-arrow.is-pending path { fill: var(--nr-amber); }

.nr-net-edge:hover .nr-net-line,
.nr-net-edge.is-selected .nr-net-line { stroke-width: 3.4; }
.nr-net-caption {
  font-size: 11px;
  fill: var(--nr-text-2);
  text-anchor: middle;
  paint-order: stroke;
  stroke: var(--nr-bg);
  stroke-width: 4px;
  stroke-linejoin: round;
}
.nr-net-edge.is-selected .nr-net-caption { fill: var(--nr-text); font-weight: 650; }

.nr-net-node { cursor: pointer; outline: none; }
.nr-net-halo { fill: transparent; stroke: transparent; stroke-width: 2.2; transition: stroke 0.15s ease; }
.nr-net-node:hover .nr-net-halo,
.nr-net-node.is-selected .nr-net-halo { stroke: var(--nr-accent); fill: var(--nr-accent-soft); }
.nr-net-dot { stroke-width: 2; }
.nr-net-node.is-infrastructure .nr-net-dot { fill: var(--nr-surface-2); stroke: var(--nr-accent); }
.nr-net-node.is-public .nr-net-dot { fill: var(--nr-surface-2); stroke: var(--nr-blue); }
.nr-net-node.is-market .nr-net-dot { fill: var(--nr-surface-2); stroke: var(--nr-amber); }
.nr-net-node.is-labor .nr-net-dot { fill: var(--nr-surface-2); stroke: var(--nr-up); }

.nr-net-symbol { fill: none; stroke: var(--nr-text); stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
.nr-net-label {
  font-size: 12px;
  font-weight: 550;
  fill: var(--nr-text);
  text-anchor: middle;
  paint-order: stroke;
  stroke: var(--nr-bg);
  stroke-width: 4px;
  stroke-linejoin: round;
}
.nr-net-badge circle { fill: var(--nr-accent); stroke: var(--nr-bg); stroke-width: 2; }
.nr-net-badge text { fill: #ffffff; font-size: 10.5px; font-weight: 700; text-anchor: middle; }

.nr-net-legend {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--nr-text-2);
}

.nr-net-legend-group { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.nr-net-key, .nr-net-status-key { display: inline-flex; align-items: center; gap: 5px; }
.nr-net-key i { width: 9px; height: 9px; border-radius: 50%; border: 2px solid currentColor; display: inline-block; }
.nr-net-key.is-infrastructure i { color: var(--nr-accent); }
.nr-net-key.is-public i { color: var(--nr-blue); }
.nr-net-key.is-market i { color: var(--nr-amber); }
.nr-net-key.is-labor i { color: var(--nr-up); }

.nr-net-status-key i { width: 16px; height: 0; display: inline-block; border-top: 2px solid currentColor; }
.nr-net-status-key.is-documented i { color: var(--nr-accent); }
.nr-net-status-key.is-association i { color: var(--nr-blue); border-top-style: dotted; }
.nr-net-status-key.is-pending i { color: var(--nr-amber); border-top-style: dashed; }

.nr-net-detail {
  background: var(--nr-surface-2);
  border: 1px solid var(--nr-border);
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 550px;
  overflow-y: auto;
}

.nr-net-section-title {
  font-size: 11.5px;
  font-weight: 650;
  color: var(--nr-text-2);
  margin-bottom: 6px;
}

.nr-net-links { display: flex; flex-direction: column; gap: 5px; }
.nr-net-link-btn {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 6px 8px;
  border-radius: 7px;
  border: 1px solid var(--nr-border);
  background: var(--nr-surface);
  color: var(--nr-text);
  font-size: 12px;
  cursor: pointer;
}
.nr-net-link-btn:hover { border-color: var(--nr-accent-border); background: var(--nr-surface-3); }

.nr-net-dot-mini { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.nr-net-dot-mini.is-documented { background: var(--nr-accent); }
.nr-net-dot-mini.is-association { background: var(--nr-blue); }
.nr-net-dot-mini.is-pending { background: var(--nr-amber); }

.nr-net-sources { display: flex; flex-direction: column; gap: 7px; }
.nr-net-source-card {
  padding: 8px 9px;
  border-radius: 7px;
  background: var(--nr-surface);
  border: 1px solid var(--nr-border);
}

.nr-net-quote {
  margin: 5px 0 0;
  padding: 5px 8px;
  border-left: 2px solid var(--nr-accent);
  background: var(--nr-surface-2);
  font-size: 11.5px;
  color: var(--nr-text-2);
}

.nr-net-ext-link {
  display: inline-block;
  margin-top: 5px;
  font-size: 11.5px;
  color: var(--nr-accent);
  text-decoration: none;
}
.nr-net-ext-link:hover { text-decoration: underline; }
`

export function ensureStylesInjected() {
  if (typeof document === 'undefined') return
  const existing = document.getElementById(STYLE_ID)
  if (existing) {
    if (existing.textContent !== WORKBENCH_CSS) existing.textContent = WORKBENCH_CSS
    return
  }
  const style = document.createElement('style')
  style.id = STYLE_ID
  style.textContent = WORKBENCH_CSS
  document.head.appendChild(style)
}
