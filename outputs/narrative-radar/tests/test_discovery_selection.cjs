const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../frontend/discovery-selection.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value));
function fixture(text='AI可能替代部分任务。'){
 const body='开头😀\n'+text+'\n同一版本的后续上下文。';
 const entry={source:{body,body_hash:'hash-a',title:'合成阅读材料',source_name:'合成信源'},selection:{kind:'subscription',id:'item-a',version_id:'version-a'},scope:'#subscriptions',node:{isConnected:true,textContent:body}};
 const selected={...entry,text,source_start:[...'开头😀\n'].length,source_end:[...'开头😀\n'].length+[...text].length};
 const nodes=new Map(),calls=[],listeners=new Map();
 const input={value:'',focus(){document.activeElement=this}};
 nodes.set('context-chat-input',input);
 const document={activeElement:null,querySelector:()=>null,addEventListener(type,fn){if(!listeners.has(type))listeners.set(type,[]);listeners.get(type).push(fn)}};
 const context=vm.createContext({
  console,Map,Set,JSON,Array,Number,String,document,window:{addEventListener(){},innerWidth:900,innerHeight:720},page:'subscriptions',location:{hash:'#subscriptions'},
  $:id=>nodes.get(id)||null,guarded:fn=>fn,esc:value=>String(value??'').replaceAll('<','&lt;'),
  narrativeRecordDesk:{staged:null},narrativeRecordSources:()=>[entry],
  validNarrativeRecordEntry:row=>row.scope==='#subscriptions'&&row.node===entry.node&&entry.node.isConnected&&row.node.textContent===row.source.body,
  chatDesk:{running:false,draftOrigin:'empty',draftContext:null,draftAction:'research'},
  fillChatDraft(c,a,q,o){context.chatDesk.draftContext=c;context.chatDesk.draftAction=a;context.chatDesk.draftOrigin=o;input.value=q},
  setChatOpen:open=>calls.push({open}),renderChatSuggestions(){},
  openNarrativeNote:note=>calls.push({note:clone(note)}),requestAnimationFrame(){},
 });
 vm.runInContext(source,context,{filename:'discovery-selection.js'});
 context.selected=selected;
 const run=code=>vm.runInContext(code,context);
 run('discoverySelectionDesk.current=selected');
 return {context,entry,selected,input,calls,run,nodes};
}
test('reading selection carries an exact version, hash and Unicode offsets after emoji',()=>{
 const f=fixture();
 const result=clone(f.run('discoveryReadingSelection(selected)'));
 assert.deepEqual(result,{kind:'subscription',id:'item-a',version_id:'version-a',body_hash:'hash-a',start:4,end:15});
 assert.equal([...f.entry.source.body].slice(result.start,result.end).join(''),f.selected.text);
 assert.equal(f.calls.length,0);
});
test('record opens the existing exact-excerpt editor without saving, extracting or adding to knowledge',()=>{
 const f=fixture();f.run('recordDiscoveryExcerpt()');
 assert.equal(f.calls.length,1);const note=f.calls[0].note;
 assert.equal(note.kind,'saved_excerpt');assert.equal(note.text,f.selected.text);
 assert.equal(note.source_start,f.selected.source_start);assert.equal(note.source_end,f.selected.source_end);
 assert.equal(note.selection.version_id,'version-a');assert.equal(note.save_knowledge,undefined);
});
test('record rejects a changed body instead of using a similarly worded excerpt',()=>{
 const f=fixture();f.entry.node.textContent='替换后的正文';
 assert.throws(()=>f.run('recordDiscoveryExcerpt()'),/重新选择/);assert.equal(f.calls.length,0);
});
test('ask only attaches exact source and stages a draft without sending',()=>{
 const f=fixture();f.run('stageDiscoveryReadingChat()');
 assert.deepEqual(f.calls,[{open:true}]);assert.match(f.input.value,/原文引用/);
 assert.equal(f.run('chatDesk.draftOrigin'),'manual');
 assert.deepEqual(clone(f.run('chatDesk.draftContext.reading_selection')),clone(f.run('discoveryReadingSelection(selected)')));
 assert.equal(f.run('narrativeRecordDesk.staged.excerpt.text'),f.selected.text);
});
test('attaching a passage preserves the entire handwritten question',()=>{
 const f=fixture();f.input.value='我的问题\n请保留这一行';f.context.chatDesk.draftOrigin='manual';
 f.run('stageDiscoveryReadingChat()');assert.equal(f.input.value,'我的问题\n请保留这一行');
});
test('an outstanding model request blocks a new attachment and preserves its original draft',()=>{
 const f=fixture();f.context.chatDesk.running=true;f.input.value='正在使用的原问题';
 assert.throws(()=>f.run('stageDiscoveryReadingChat()'),/当前回答完成/);assert.equal(f.input.value,'正在使用的原问题');assert.equal(f.calls.length,0);
});
test('ask has an independent 1200-character bound while a longer excerpt can still be recorded',()=>{
 const f=fixture('文'.repeat(1201));
 assert.throws(()=>f.run('stageDiscoveryReadingChat()'),/1200/);assert.equal(f.calls.length,0);
 f.run('recordDiscoveryExcerpt()');assert.equal(f.calls[0].note.text.length,1201);
});
test('the question boundary is Unicode characters rather than UTF-16 units',()=>{
 const f=fixture('😀'.repeat(1200));f.run('stageDiscoveryReadingChat()');
 assert.equal(f.run('chatDesk.draftContext.reading_selection.end-chatDesk.draftContext.reading_selection.start'),1200);
});
test('changing the source node invalidates an attached passage before submit',()=>{
 const f=fixture();f.run('stageDiscoveryReadingChat()');assert.equal(f.run('discoveryReadingContextValid(chatDesk.draftContext)'),true);
 f.entry.node.isConnected=false;assert.equal(f.run('discoveryReadingContextValid(chatDesk.draftContext)'),false);
 assert.match(f.run('discoveryReadingContextHtml(chatDesk.draftContext)'),/问题草稿已保留/);
});

test('switching tabs hides current RSS selection but retains an explicitly attached exact passage',()=>{
 const f=fixture();f.context.discoveryActiveMode=()=> 'sources';f.run('stageDiscoveryReadingChat()');
 const draft=f.input.value;
 f.context.discoveryActiveMode=()=> 'etf';
 f.context.validNarrativeRecordEntry=(row,allowStaged)=>!!allowStaged&&row.scope==='#subscriptions'&&row.node===f.entry.node&&row.node.isConnected&&row.node.textContent===row.source.body;
 assert.equal(f.run('discoveryReaderEntry()'),null);assert.equal(f.run('discoveryReadingContextValid(chatDesk.draftContext)'),true);assert.equal(f.input.value,draft);
 f.entry.node.textContent='changed body';assert.equal(f.run('discoveryReadingContextValid(chatDesk.draftContext)'),false);
});
test('a different passage identity cannot borrow the prior valid attachment',()=>{
 const f=fixture();f.run('stageDiscoveryReadingChat();chatDesk.draftContext.reading_selection={...chatDesk.draftContext.reading_selection,version_id:"another-version"}');
 assert.equal(f.run('discoveryReadingContextValid(chatDesk.draftContext)'),false);
});
test('removing reading context preserves question text and clears the linked record snapshot',()=>{
 const f=fixture();f.run('stageDiscoveryReadingChat()');const q=f.input.value;
 f.run('clearDiscoveryReadingContext()');assert.equal(f.input.value,q);
 assert.equal(f.run('chatDesk.draftContext.reading_selection'),undefined);assert.equal(f.run('narrativeRecordDesk.staged'),null);
 assert.equal(f.run('discoveryReadingContextValid(chatDesk.draftContext)'),true);
});
test('ordinary unbound conversations do not require a reading context',()=>{
 const f=fixture();assert.equal(f.run('discoveryReadingContextValid({kind:"workspace",id:"workspace"})'),true);
 assert.equal(f.run('discoveryReadingContextHtml({kind:"workspace"})'),'');
});
test('the selected-quote card labels podcast descriptions without claiming a transcript',()=>{
 const f=fixture();f.entry.source.body_kind='description_not_transcript';f.run('stageDiscoveryReadingChat()');
 const html=f.run('discoveryReadingContextHtml(chatDesk.draftContext)');assert.match(html,/RSS节目介绍/);assert.match(html,/不会自动记录或收藏/);
});
