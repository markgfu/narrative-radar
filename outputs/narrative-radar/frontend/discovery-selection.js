'use strict';
// Explicit reading actions only. Selection, hovering and layout changes never save or call a model.
const discoverySelectionDesk={current:null,staged:null,signature:null,pending:false,observer:null};
function discoveryReaderEntry(){
 if(typeof page==='undefined'||page!=='subscriptions'||typeof discoveryActiveMode==='function'&&discoveryActiveMode()!=='sources'||document.querySelector('dialog[open]'))return null;
 return typeof narrativeRecordSources==='function'?narrativeRecordSources().find(entry=>entry.selection?.kind==='subscription')||null:null;
}
function discoveryExcerptValid(entry,allowStaged=false){
 return !!entry&&typeof validNarrativeRecordEntry==='function'&&validNarrativeRecordEntry(entry,allowStaged)&&entry.source?.body_hash&&Number.isInteger(entry.source_start)&&Number.isInteger(entry.source_end)&&[...entry.source.body].slice(entry.source_start,entry.source_end).join('')===entry.text;
}
function discoveryReadingSelection(entry){
 if(!discoveryExcerptValid(entry))throw Error('原文或阅读对象已经改变，请重新选择片段。');
 return {...entry.selection,body_hash:entry.source.body_hash,start:entry.source_start,end:entry.source_end};
}
function hideDiscoverySelection(clear=true){const tools=$('discovery-selection-tools');if(tools)tools.hidden=true;if(clear){discoverySelectionDesk.current=null;discoverySelectionDesk.signature=null}}
function placeDiscoverySelection(range){
 const tools=$('discovery-selection-tools');if(!tools||tools.hidden||!range)return;
 const rects=Array.from(range.getClientRects()),rect=rects.at(-1)||range.getBoundingClientRect();
 if(!rect||rect.bottom<0||rect.top>window.innerHeight){tools.hidden=true;return}
 const bounds=tools.getBoundingClientRect(),width=window.innerWidth,height=window.innerHeight;
 const left=Math.max(10,Math.min(rect.left,width-bounds.width-10));
 const below=rect.bottom+10,top=below+bounds.height<=height-10?below:Math.max(10,rect.top-bounds.height-10);
 tools.style.left=left+'px';tools.style.top=top+'px';
}
function updateDiscoverySelection(){
 const tools=$('discovery-selection-tools'),entry=discoveryReaderEntry();
 if(!tools||!entry){hideDiscoverySelection();return}
 const selected=window.getSelection?.(),chosen=narrativeSelectedExcerpt(entry.node,selected,entry.source.body);
 if(!chosen){
  if(tools.contains(document.activeElement)&&discoveryExcerptValid(discoverySelectionDesk.current))return;
  hideDiscoverySelection();return;
 }
 const current={...entry,...chosen};if(!discoveryExcerptValid(current)){hideDiscoverySelection();return}
 discoverySelectionDesk.current=current;
 const signature=JSON.stringify(discoveryReadingSelection(current)),count=[...chosen.text].length;
 if(signature!==discoverySelectionDesk.signature){
  tools.innerHTML=`<span class="discovery-selection-count">已选 ${count} 字</span><button type="button" data-reader-selection="record">记录线索</button><button type="button" data-reader-selection="ask" ${count>1200?'disabled title="请将提问片段缩短到1200字以内"':''}>问 Agent</button><button type="button" class="discovery-selection-dismiss" data-reader-selection="dismiss" aria-label="收起选段工具">×</button>${count>1200?'<small>提问限1200字；仍可记录当前片段。</small>':''}`;
  discoverySelectionDesk.signature=signature;
 }
 tools.hidden=false;placeDiscoverySelection(selected.getRangeAt(0));
}
function queueDiscoverySelection(){if(discoverySelectionDesk.pending)return;discoverySelectionDesk.pending=true;requestAnimationFrame(()=>{discoverySelectionDesk.pending=false;updateDiscoverySelection();renderDiscoveryReadingContext()})}
function recordDiscoveryExcerpt(){
 const entry=discoverySelectionDesk.current;discoveryReadingSelection(entry);
 hideDiscoverySelection(false);
 openNarrativeNote({kind:'saved_excerpt',text:entry.text,source_start:entry.source_start,source_end:entry.source_end,selection:{...entry.selection},title:entry.source.title});
}
function stageDiscoveryReadingChat(){
 if(chatDesk.running)throw Error('请等当前回答完成，再附上新的原文片段。');
 const entry=discoverySelectionDesk.current,reading=discoveryReadingSelection(entry);
 if([...entry.text].length>1200)throw Error('问 Agent 一次最多附上1200个字符，请缩短所选原文。');
 discoverySelectionDesk.staged={...entry,reading_selection:reading};
 // Keep the exact selected source available to /record and owner actions as well.
 narrativeRecordDesk.staged={...entry,excerpt:{text:entry.text,source_start:entry.source_start,source_end:entry.source_end}};
 const input=$('context-chat-input'),manual=chatDesk.draftOrigin==='manual'&&!!input.value.trim();
 const question=manual?input.value:'请解释这段原文表达的观点，区分说话人、原因、结果和条件，并保留原文引用。';
 const context={kind:'workspace',id:'workspace',label:'所选原文 · '+(entry.source.title||'阅读材料'),reading_selection:reading};
 chatDesk.focus={...context};fillChatDraft(context,'research',question,'manual');
 hideDiscoverySelection(false);setChatOpen(true);renderChatSuggestions();renderDiscoveryReadingContext();input.focus();
}
function discoveryReadingContextValid(context){
 const reading=context?.reading_selection,staged=discoverySelectionDesk.staged;
 return !reading||!!staged&&discoveryExcerptValid(staged,true)&&JSON.stringify(reading)===JSON.stringify(staged.reading_selection);
}
function discoveryReadingContextHtml(context){
 if(!context?.reading_selection)return '';
 const staged=discoverySelectionDesk.staged,valid=discoveryReadingContextValid(context);
 if(!valid)return '<div class="discovery-chat-excerpt is-stale" role="status"><b>原文阅读对象已改变</b><p>问题草稿已保留，请重新选择片段，或移除附带原文后提问。</p><button type="button" data-reader-context-remove>移除附带原文</button></div>';
 const source=staged.source,podcast=source.feed_kind==='podcast'||source.body_kind==='description_not_transcript'||typeof sourceDesk!=='undefined'&&sourceDesk.reader?.entry.feed_kind==='podcast';
 return `<div class="discovery-chat-excerpt"><div><b>已附所选原文</b><button type="button" data-reader-context-remove aria-label="移除附带原文">移除</button></div><span>${esc(source.title||'当前阅读材料')}</span><blockquote>${esc(staged.text)}</blockquote><small>${esc(source.source_name||'已保存信源')} · ${[...staged.text].length}字${podcast?' · RSS节目介绍':''}<br>发送后查证；不会自动记录或收藏。</small></div>`;
}
function renderDiscoveryReadingContext(){
 const compose=$('context-chat-form');if(!compose)return;
 let node=$('discovery-chat-context');const context=chatDesk.draftContext;
 if(!context?.reading_selection){if(node)node.remove();return}
 if(!node){node=document.createElement('div');node.id='discovery-chat-context';compose.insertBefore(node,$('context-chat-input'))}
 const markup=discoveryReadingContextHtml(context);if(node.innerHTML!==markup)node.innerHTML=markup;
}
function clearDiscoveryReadingContext(){
 const staged=discoverySelectionDesk.staged;
 if(typeof narrativeRecordDesk!=='undefined'&&narrativeRecordDesk.staged?.node===staged?.node)narrativeRecordDesk.staged=null;
 discoverySelectionDesk.staged=null;
 if(chatDesk.focus?.reading_selection)chatDesk.focus={kind:'workspace',id:'workspace',label:'研究空间'};
 if(chatDesk.draftContext?.reading_selection){const {reading_selection,...rest}=chatDesk.draftContext;chatDesk.draftContext={...rest,label:'研究空间'};chatDesk.inputRevision=(chatDesk.inputRevision||0)+1}
 renderDiscoveryReadingContext();
}
document.addEventListener('selectionchange',queueDiscoverySelection);
document.addEventListener('pointerdown',event=>{if(event.target.closest('[data-reader-selection]'))event.preventDefault()});
document.addEventListener('click',guarded(async event=>{
 const action=event.target.closest('[data-reader-selection]');
 if(action){if(action.dataset.readerSelection==='record')recordDiscoveryExcerpt();else if(action.dataset.readerSelection==='ask')stageDiscoveryReadingChat();else hideDiscoverySelection();return}
 if(event.target.closest('[data-reader-context-remove]')){clearDiscoveryReadingContext();renderChatSuggestions()}
}));
document.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&!event.isComposing&&$('discovery-selection-tools')&&!$('discovery-selection-tools').hidden){hideDiscoverySelection();event.preventDefault();event.stopPropagation()}
},true);
document.addEventListener('scroll',queueDiscoverySelection,true);
window.addEventListener('resize',queueDiscoverySelection);
window.addEventListener('hashchange',queueDiscoverySelection);
if(typeof MutationObserver==='function'){
 discoverySelectionDesk.observer=new MutationObserver(records=>{if(records.some(record=>record.target?.closest?.('#subscription-reading')||Array.from(record.addedNodes).some(node=>node.nodeType===1&&(node.id==='subscription-reading'||node.querySelector?.('#subscription-reading')))))queueDiscoverySelection()});
 if($('app'))discoverySelectionDesk.observer.observe($('app'),{childList:true,subtree:true,characterData:true});
}
