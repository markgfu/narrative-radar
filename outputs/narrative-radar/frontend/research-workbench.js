'use strict';

function headlineHero(){return typeof renderHeadlineHero==='function'?renderHeadlineHero():'<div class="empty">正在读取头条…</div>'}
function headlineCandidates(){
  const rows=(catalogue?.candidates||[]).filter(c=>c.status==='pending_review');
  return `<section class="headline-feed"><div class="feed-section-heading"><div><div class="eyebrow">NARRATIVE WATCH</div><h2>值得继续核对的解释</h2></div><button class="subtle" data-page="narratives">全部 ${rows.length} 条线索 →</button></div><p class="feed-caption">这些是已采材料中的解释候选，传播与ETF关联仍待核对。</p><div class="headline-cards">${rows.slice(0,3).map((c,i)=>`<article class="headline-card" data-chat-kind="candidate" data-chat-id="${esc(c.candidate_id)}" data-chat-label="${esc(c.edge.cause+' → '+c.edge.effect)}"><div class="headline-card-meta"><span>${esc(candidateSource(c))}</span><span>${c.edge.support_type==='explicit'?'待核解释':'待核关系'}</span></div><h3>${esc(c.title||c.edge.cause)}</h3><p>${esc(c.edge.cause)} → ${esc(c.edge.effect)}</p><div class="headline-card-footer"><span>原文 ${fmt(c.published_at)}</span><button class="subtle" data-candidate="${esc(c.candidate_id)}" aria-label="核对第${i+1}条线索原文">核对原文 ↗</button></div></article>`).join('')||'<div class="empty">当前没有待核候选。</div>'}</div></section>`;
}
function renderResearchWorkbench(){
  const n=state?.inventory;
  return `<div class="home-heading"><div><div class="eyebrow">NARRATIVE RADAR</div><h2>叙事首页</h2></div><span>${catalogue?.records.length??0} 个研究档案 · ${n?.pending_catalogue_candidates??'—'} 条待核线索</span></div>${headlineHero()}${headlineCandidates()}<section class="home-etfs"><div class="feed-section-heading"><div><div class="eyebrow">ETF CONTEXT</div><h2>把解释放回市场背景</h2></div><button class="subtle" data-page="market">完整ETF对照 ↗</button></div><div class="desk-tickers"><div><span>观察对象</span><strong>159995 <small>半导体ETF</small></strong><b>—</b><small>原始收盘 · 待读取</small></div><div><span>宽基对照</span><strong>510300 <small>沪深300ETF</small></strong><b>—</b><small>原始收盘 · 待读取</small></div></div></section>${typeof renderSubscriptionUpdates==='function'?renderSubscriptionUpdates():''}`;
}
