'use strict';

const aiLaborPoolPeriods = [['day', '日 K'], ['week', '周 K'], ['month', '月 K']];

function aiLaborPoolPercent(value) {
  return value == null ? '—' : (value * 100).toFixed(1) + '%';
}

function aiLaborPoolRatio(counts) {
  return counts.N ? counts.T + '/' + counts.N + ' · ' + aiLaborPoolPercent(counts.share) : '—';
}

function aiLaborPoolDifference(value) {
  if (value == null) return '—';
  const rounded = Number(value.toFixed(1));
  return (rounded > 0 ? '+' : '') + rounded.toFixed(1);
}

function aiLaborPoolLabel(row, period) {
  if (period === 'month') return row.start.slice(0, 7);
  return row.start === row.end ? row.start.slice(5) : row.start.slice(5) + '–' + row.end.slice(5);
}

function aiLaborPoolChart(rows, period) {
  const width = Math.max(540, rows.length * 68 + 50);
  const left = 12, right = width - 46, top = 12, bottom = 180;
  const x = index => left + (index + .5) * (right - left) / rows.length;
  const y = value => bottom - value * (bottom - top);
  const grid = [0, .25, .5, .75, 1].map(value =>
    `<line class="pool-grid" x1="${left}" x2="${right}" y1="${y(value)}" y2="${y(value)}"/><text x="${right + 6}" y="${y(value) + 4}">${value * 100}%</text>`).join('');
  const candles = rows.map((row, index) => {
    const cx = x(index), label = esc(aiLaborPoolLabel(row, period)), k = row.reference_ohlc;
    const date = `<text x="${cx}" y="204" text-anchor="middle">${label}</text>`;
    if (!k) return date;
    const direction = k.close > k.open ? 'up' : k.close < k.open ? 'down' : 'flat';
    const title = `开 ${aiLaborPoolPercent(k.open)} 高 ${aiLaborPoolPercent(k.high)} 低 ${aiLaborPoolPercent(k.low)} 收 ${aiLaborPoolPercent(k.close)}`;
    return date + `<g class="pool-candle ${direction}"><title>${title}</title><line x1="${cx}" x2="${cx}" y1="${y(k.high)}" y2="${y(k.low)}"/><rect x="${cx - 11}" y="${y(Math.max(k.open, k.close))}" width="22" height="${Math.max(1, Math.abs(y(k.open) - y(k.close)))}"/></g>`;
  }).join('');
  function line(key, style) {
    const segments = [[]], markers = [];
    rows.forEach((row, index) => {
      const counts = row[key];
      if (counts.share == null) {
        segments.push([]);
        return;
      }
      const cx = x(index), cy = y(counts.share);
      segments.at(-1).push(cx + ',' + cy);
      markers.push(`<circle class="pool-${style}-point" cx="${cx}" cy="${cy}" r="${style === 'base' ? 4 : 2.7}"><title>${esc(aiLaborPoolLabel(row, period))} · ${aiLaborPoolRatio(counts)}</title></circle>`);
    });
    return segments.filter(points => points.length > 1).map(points =>
      `<polyline class="pool-${style}-line" points="${points.join(' ')}"/>`).join('') + markers.join('');
  }
  return `<div class="ai-labor-pool-plot" tabindex="0" role="region" aria-label="原池和扩源试算图">
    <svg role="img" aria-label="原池 K 线与扩源收值线" viewBox="0 0 ${width} 216">${grid}${candles}
    ${line('reference_close', 'base')}${line('expanded_close', 'trial')}</svg></div>`;
}

function aiLaborPoolPeriodHTML(rows, period) {
  const label = period === 'day' ? '当日' : '末日';
  return aiLaborPoolChart(rows, period) + `<div class="ai-labor-history-table" role="region" aria-label="扩源对照数值" tabindex="0"><table>
    <thead><tr><th scope="col">区间</th><th scope="col">原池${label} T/N</th><th scope="col">扩源${label} T/N</th><th scope="col">差值（百分点）</th><th scope="col">区间新增 T</th><th scope="col">区间新增 N（原 → 扩）</th></tr></thead>
    <tbody>${rows.map(row => `<tr><th scope="row">${esc(aiLaborPoolLabel(row, period))}</th>
      <td>${aiLaborPoolRatio(row.reference_close)}</td><td>${aiLaborPoolRatio(row.expanded_close)}</td>
      <td>${aiLaborPoolDifference(row.delta_pp)}</td><td>${row.expanded_total.T - row.reference_total.T}</td>
      <td>${row.expanded_total.N - row.reference_total.N}（${row.reference_total.N} → ${row.expanded_total.N}）</td></tr>`).join('')}</tbody></table></div>`;
}

function aiLaborPoolLink(value, label) {
  let url;
  try { url = new URL(value); } catch { return esc(label); }
  if (url.protocol !== 'https:' || url.username || url.password) return esc(label);
  return `<a href="${esc(url.href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
}

function aiLaborPoolHTML(data) {
  const original = data.reference, candidate = data.candidate, totals = data.whole_window;
  const fixed = new Set(original.sources.map(source => source.name));
  const added = candidate.sources.filter(source => !fixed.has(source.name));
  const sources = rows => rows.map(source => aiLaborPoolLink(source.entry, source.name)).join('、');
  return `<div class="ai-labor-pool-panel">
    <p class="small muted">${esc(data.topic)} · ${esc(data.range.start)} 至 ${esc(data.range.end)} · 历史试算</p>
    ${data.definition_scope.current_matches ? '' : '<p class="small notice warm">观察命题已修改，本对照对应原有冻结命题。</p>'}
    <p class="ai-labor-pool-totals">全窗口 N <strong>${totals.reference_total.N} → ${totals.expanded_total.N}</strong>
      · T <strong>${totals.reference_total.T} → ${totals.expanded_total.T}</strong>
      · T/N <strong>${aiLaborPoolPercent(totals.reference_total.share)} → ${aiLaborPoolPercent(totals.expanded_total.share)}</strong></p>
    <div class="ai-labor-history-mode" role="group" aria-label="K 线周期">${aiLaborPoolPeriods.map(([key, name]) =>
      `<button type="button" data-ai-labor-pool-period="${key}" aria-pressed="${key === 'day'}" class="${key === 'day' ? 'active' : ''}">${name}</button>`).join('')}</div>
    <p class="small ai-labor-pool-legend"><span>原池收值</span><span>扩源试算收值</span>蜡烛为原池 K 线</p>
    <div data-ai-labor-pool-values>${aiLaborPoolPeriodHTML(data.periods.day, 'day')}</div>
    <p class="small muted">T 为讨论 AI 接手任务、岗位减少或缩减招聘的篇数（含反驳），N 为实质讨论 AI 与工作的篇数。扩源按原站显示日期计算收值。周、月收值取区间末日，篇数为覆盖区间合计。</p>
    <details class="ai-labor-pool-sources"><summary>信源版本与复核记录</summary>
      <p class="small"><b>原池 ${esc(original.version)}</b> · ${sources(original.sources)}<br>${esc(original.sampling)}</p>
      <p class="small"><b>扩源试算 ${esc(candidate.version)}</b> · 在原池基础上新增 ${sources(added)}<br>${esc(candidate.sampling)}</p>
      <p class="small muted">开放搜收登记候选。连续复采后，将信源、窗口、检索词和去重规则一起冻结为新版本，同窗对照后记录正式入池日期。</p>
      <ul>${candidate.articles.map(row => `<li>${esc(row.published_on)} · ${aiLaborPoolLink(row.url, row.source + ' · ' + row.evidence_topic)} · ${row.membership === 'target' ? '计入 T 和 N' : '计入 N'}<br>${esc(row.review_reason)}</li>`).join('')}</ul>
    </details>
  </div>`;
}

async function openAILaborSourcePools() {
  const watchId = trackingDesk.view?.watch?.id;
  if (page !== 'tracking' || watchId !== aiLaborHistoryState.watchId) return;
  modal('信源池对照', '<div id="ai-labor-pool-content" role="status">正在读取信源版本和已复核样本…</div>');
  const mount = $('ai-labor-pool-content');
  const current = () => page === 'tracking' && trackingDesk.view?.watch?.id === watchId &&
    $('dialog').open && $('ai-labor-pool-content') === mount;
  try {
    const data = await api('/api/tracking/ai-labor/history/source-pools', {id:watchId});
    if (!current()) return;
    if (data.watch_id !== watchId || data.candidate.status !== 'trial') throw Error('信源对照版本与当前观察不符。');
    mount.removeAttribute('role');
    mount.innerHTML = aiLaborPoolHTML(data);
    mount.addEventListener('click', event => {
      const button = event.target.closest('[data-ai-labor-pool-period]');
      if (!button) return;
      const period = button.dataset.aiLaborPoolPeriod;
      if (!aiLaborPoolPeriods.some(([key]) => key === period)) return;
      for (const choice of mount.querySelectorAll('[data-ai-labor-pool-period]')) {
        const selected = choice === button;
        choice.setAttribute('aria-pressed', String(selected));
        choice.classList.toggle('active', selected);
      }
      mount.querySelector('[data-ai-labor-pool-values]').innerHTML = aiLaborPoolPeriodHTML(data.periods[period], period);
    });
  } catch (error) {
    if (current()) mount.textContent = error?.message || '信源池对照暂不可读。';
  }
}

if (typeof document !== 'undefined') document.addEventListener('click', event => {
  if (event.target.closest?.('[data-ai-labor-source-pools]')) void openAILaborSourcePools();
});
