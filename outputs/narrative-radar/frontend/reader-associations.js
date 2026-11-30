'use strict';

const readerAssociations = {
  key:null, preferred:null, frame:null, timer:null, serial:0, summary:'',
  seen:new Set(),
};

function currentReaderAssociation() {
  const source = typeof narrativeRecordSources === 'function'
    ? narrativeRecordSources().find(entry => !entry.node.closest('details:not([open])')) : null;
  if (source) return {selection:source.selection, title:source.source.title};
  if (page === 'knowledge' && chatKnowledgeEnabled() && typeof knowledgeDesk !== 'undefined') {
    const item = knowledgeDesk.document;
    if (item?.id === knowledgeDesk.id && item.active && item.use_agent && !knowledgeDesk.readerLoading) {
      return {selection:{kind:'knowledge', id:item.id}, title:item.title};
    }
  }
  if (page === 'subscriptions' && typeof sectorNewsDiscoveryModel === 'function') {
    const reader = document.querySelector('#discovery-news-reading [data-sector-news-reading-item]');
    if (reader?.getClientRects().length) {
      const {entry} = sectorNewsDiscoveryModel();
      const run = sectorNewsDesk.run?.run_id, id = entry?.document?.document_id;
      const doc = sectorNewsReading.documents.get(run+':'+id);
      if (entry?.key === reader.dataset.sectorNewsReadingItem && doc?.body) {
        return {selection:{kind:'sector_news', run_id:run, document_id:id}, title:doc.title};
      }
    }
  }
  return null;
}

function readerAssociationContext() {
  const article = currentReaderAssociation();
  const item = typeof podcastDesk !== 'undefined' ? podcastDesk.item : null;
  const podcast = item?.item_id && item.version_id
    ? {selection:{kind:'subscription', id:item.item_id, version_id:item.version_id}, title:item.title} : null;
  const articleKey = JSON.stringify(article?.selection);
  const podcastKey = JSON.stringify(podcast?.selection);
  const preferred = readerAssociations.preferred;
  const anchor = article && preferred === articleKey ? article
    : podcast && (preferred === podcastKey || (!podcastAudio.paused && !podcastAudio.ended)) ? podcast
    : article || podcast;
  if (!anchor) return null;
  const useKnowledge = chatKnowledgeEnabled();
  const revision = useKnowledge ? chatKnowledgeRevision() : null;
  return {anchor, article, podcast, articleKey, podcastKey, useKnowledge, anchorKey:JSON.stringify(anchor.selection),
    key:JSON.stringify([anchor.selection, articleKey, podcastKey, useKnowledge, revision])};
}

function readerAssociationHeading(context) {
  const {anchor, article, podcast, articleKey, podcastKey} = context;
  const selector = article && podcast && articleKey !== podcastKey
    ? '<div class="reader-association-tabs" aria-label="联想对象">'+
      '<button type="button" data-reader-assoc-source="article" aria-pressed="'+(anchor===article)+'">当前阅读</button>'+
      '<button type="button" data-reader-assoc-source="podcast" aria-pressed="'+(anchor===podcast)+'">当前播客</button></div>'
    : '';
  return selector+'<p class="reader-association-title">'+esc(anchor.title||'当前材料')+'</p>';
}

function readerAssociationList(cards, visible) {
  const first = '<ul>'+cards.slice(0,visible).join('')+'</ul>';
  const more = cards.slice(visible);
  return first+(more.length?'<details class="reader-association-more"><summary>更多 '+more.length+' 条</summary><ul>'+more.join('')+'</ul></details>':'');
}

function renderReaderAssociations(context, result) {
  const references = [];
  if (typeof narrativeNetworkReferences === 'function') {
    references.push(...narrativeNetworkReferences(result.title,result.text));
    for (const note of result.matches.filter(item => item.basis === '同一期播客随记')) {
      for (const ref of narrativeNetworkReferences('',note.excerpt)) {
        if (!references.some(item => item.type === ref.type && item.id === ref.id)) {
          references.push({...ref,basis:ref.basis+' · 收听随记'});
        }
      }
    }
  }
  const firstNode = references.find(ref => ref.type === 'node');
  const graph = references[0]?.type === 'edge' && firstNode
    ? [references[0], firstNode, ...references.slice(1).filter(ref => ref !== firstNode)] : references;
  const graphLinks = graph.map(ref =>
    '<li><button type="button" data-reader-assoc-graph="'+esc(ref.id)+'" data-reference-type="'+ref.type+'">'+
    '<b>'+esc(ref.label)+'</b><small>'+esc(ref.basis)+'</small></button></li>'
  );
  const knowledgeLinks = result.matches.map(match => {
    const note = match.body_kind === 'user_hearing_paraphrase';
    const time = note && Number.isFinite(match.playback_seconds) && typeof podcastTime === 'function'
      ? ' · '+podcastTime(match.playback_seconds) : '';
    const kind = note && match.basis !== '同一期播客随记' ? ' · 收听转述'
      : match.body_kind === 'description_not_transcript' ? ' · 节目介绍' : '';
    return '<li><button type="button" data-reader-assoc-knowledge="'+esc(match.id)+'">'+
      '<b>'+esc(match.title)+'</b><small>'+esc(match.basis+kind+time)+'</small>'+
      '<span>'+esc(match.excerpt)+'</span></button></li>';
  });
  const basis = result.body_kind === 'description_not_transcript' ? '依据已保存的 RSS 节目介绍'
    : result.body_kind === 'user_hearing_paraphrase' ? '依据已保存的收听随记' : '';
  const counts = [];
  if (graphLinks.length) counts.push(graphLinks.length+' 条图谱线索');
  if (knowledgeLinks.length) counts.push(knowledgeLinks.length+' 份知识库资料');
  const html = readerAssociationHeading(context)+(basis?'<small>'+basis+'</small>':'')+
    '<h4>知识图谱</h4>'+(graphLinks.length?readerAssociationList(graphLinks,2):'<p>在现有图谱中未匹配到主题。</p>')+
    (context.useKnowledge?'<h4>知识库</h4>'+
      (knowledgeLinks.length?readerAssociationList(knowledgeLinks,1):'<p>在允许助手检索的收藏中暂无匹配。</p>'):'');
  return {html,summary:counts.join(' · ')};
}

function positionReaderAssociationReminder() {
  const reminder = $('reader-association-reminder');
  const launcher = $('context-chat-launch');
  if (reminder.hidden || chatDesk.open) return;
  const button = launcher.getBoundingClientRect(), card = reminder.getBoundingClientRect();
  const viewport = window.visualViewport;
  const left = viewport?.offsetLeft || 0, top = viewport?.offsetTop || 0;
  const right = left+(viewport?.width || document.documentElement.clientWidth);
  const bottom = top+(viewport?.height || window.innerHeight);
  const gap = 8;
  const x = launcher.dataset.edge === 'left' ? button.left : button.right-card.width;
  const above = button.top-card.height-gap;
  const y = above >= top+gap ? above : button.bottom+gap;
  reminder.style.left = Math.max(left+gap, Math.min(x,right-card.width-gap))+'px';
  reminder.style.top = Math.max(top+gap, Math.min(y,bottom-card.height-gap))+'px';
}

function syncReaderAssociationReminder(context) {
  const summary = readerAssociations.summary;
  const reminder = $('reader-association-reminder');
  const inline = $('reader-association-summary');
  if (inline.textContent !== summary) inline.textContent = summary;
  if (context && summary && chatDesk.open) readerAssociations.seen.add(context.anchorKey);
  reminder.hidden = !context || !summary || chatDesk.open ||
    readerAssociations.seen.has(context.anchorKey) || !!document.querySelector('dialog[open]');
  if (reminder.hidden) return;
  const title = $('reader-association-reminder-title');
  const count = $('reader-association-reminder-count');
  if (title.textContent !== context.anchor.title) title.textContent = context.anchor.title || '当前材料';
  if (count.textContent !== summary) count.textContent = summary;
  positionReaderAssociationReminder();
}

function syncReaderAssociations() {
  const panel = $('reader-associations'), content = $('reader-association-content');
  const context = readerAssociationContext();
  const key = context?.key || null;
  if (key === readerAssociations.key) {
    syncReaderAssociationReminder(context);
    return;
  }
  readerAssociations.key = key;
  readerAssociations.summary = '';
  syncReaderAssociationReminder(context);
  const serial = ++readerAssociations.serial;
  clearTimeout(readerAssociations.timer);
  panel.hidden = !context;
  if (!context) {
    content.replaceChildren();
    return;
  }
  const heading = readerAssociationHeading(context);
  content.innerHTML = heading+'<p role="status">正在找相关节点和收藏…</p>';
  readerAssociations.timer = setTimeout(async () => {
    if (readerAssociationContext()?.key !== key) return;
    try {
      const result = await api('/api/chat/associations', {
        selection:context.anchor.selection, use_knowledge:context.useKnowledge,
      });
      if (serial === readerAssociations.serial && readerAssociationContext()?.key === key) {
        const {html,summary} = renderReaderAssociations(context,result);
        content.innerHTML = html;
        readerAssociations.summary = summary;
        syncReaderAssociationReminder(context);
      }
    } catch {
      if (serial === readerAssociations.serial && readerAssociationContext()?.key === key) {
        content.innerHTML = heading+'<p role="status">当前版本的关联资料暂时无法读取。</p>';
      }
    }
  }, 320);
}

function queueReaderAssociations() {
  if (readerAssociations.frame !== null) return;
  readerAssociations.frame = requestAnimationFrame(() => {
    readerAssociations.frame = null;
    syncReaderAssociations();
  });
}

const readerAssociationObserver = new MutationObserver(queueReaderAssociations);
for (const id of ['app','dialog','workspace-welcome','podcast-player']) {
  readerAssociationObserver.observe($(id), {
    childList:id!=='podcast-player', subtree:id!=='podcast-player',
    attributes:true, attributeFilter:['hidden','open','class'],
  });
}
new MutationObserver(positionReaderAssociationReminder).observe($('context-chat-launch'), {
  attributes:true, attributeFilter:['style','class','data-edge'],
});
for (const event of ['play','pause','ended','emptied']) $('podcast-audio').addEventListener(event,queueReaderAssociations);
$('chat-use-knowledge').addEventListener('change',queueReaderAssociations);
window.addEventListener('hashchange',queueReaderAssociations);
window.addEventListener('resize',queueReaderAssociations);
$('reader-association-show').addEventListener('click', () => {
  const context = readerAssociationContext();
  if (!context || context.key !== readerAssociations.key) return;
  readerAssociations.seen.add(context.anchorKey);
  setChatOpen(true);
  const panel = $('reader-associations');
  panel.open = true;
  syncReaderAssociationReminder(context);
  panel.querySelector('summary').focus();
});
$('reader-association-dismiss').addEventListener('click', () => {
  const context = readerAssociationContext();
  if (!context || context.key !== readerAssociations.key) return;
  readerAssociations.seen.add(context.anchorKey);
  syncReaderAssociationReminder(context);
  $('context-chat-launch').focus();
});
$('reader-associations').addEventListener('click',guarded(async event => {
  const button = event.target.closest('button');
  if (!button) return;
  const context = readerAssociationContext();
  if (!context || context.key !== readerAssociations.key) return;
  if (button.dataset.readerAssocSource) {
    readerAssociations.preferred = context[button.dataset.readerAssocSource+'Key'];
    queueReaderAssociations();
  } else if (button.dataset.readerAssocGraph) {
    if (window.innerWidth < 1100) setChatOpen(false);
    await openNarrativeNetworkReference(button.dataset.referenceType,button.dataset.readerAssocGraph);
  } else if (button.dataset.readerAssocKnowledge && context.useKnowledge) {
    if (window.innerWidth < 1100) setChatOpen(false);
    await navigateWorkspacePage('knowledge');
    if (page === 'knowledge') await loadKnowledgeDocument(button.dataset.readerAssocKnowledge);
  }
}));
queueReaderAssociations();
