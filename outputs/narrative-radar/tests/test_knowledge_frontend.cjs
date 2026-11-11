const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/knowledge-library.js'),'utf8');
const chatSource=fs.readFileSync(path.join(__dirname,'../frontend/context-chat.js'),'utf8');
const {AttentionTracker,recommendations,key}=require('../frontend/attention.js');
const {spawnSync}=require('node:child_process');
const clone=v=>JSON.parse(JSON.stringify(v));
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state={revision:3,active_count:1,agent_enabled_count:1};
const item={id:'kb-one',kind:'note',source_kind:'note',body_kind:'user_hearing_paraphrase',quote_kind:'user_hearing_paraphrase',title:'<script>AI与岗位</script>',body:'用户随记：节目认为AI改变任务。',tags:['AI'],active:true,use_agent:true,saved_at:'2026-10-14T20:00:00+08:00',playback_seconds:71,body_hash:'hash',source:{source_name:'测试播客',published_date:'2025-09-25',time_precision:'day',edited_at:'2025-09-26T10:00:00+08:00',url:'https://example.test/episode'}};
function fixture(apiImpl,{chat=false}={}){
 const nodes=new Map(),events=new Map(),calls=[],modals=[],notices=[],timers=[],renderCount=[];
 function node(id){if(!nodes.has(id))nodes.set(id,{dataset:{},value:'',checked:id==='chat-use-knowledge',isConnected:true,disabled:false,textContent:'',innerHTML:'',hidden:false,scrollHeight:0,scrollTop:0,contains:()=>false,setAttribute(){},focus(){},classList:{toggle(){}},close(){},querySelector:()=>({disabled:false,isConnected:true}),querySelectorAll:()=>[]});return nodes.get(id)}
 const context=vm.createContext({console,JSON,Date,Map,Set,page:'knowledge',esc,fmt:String,link:(u,l)=>u?`<a href="${esc(u)}">${esc(l)}</a>`:'',$:node,location:{hash:''},notesPlayback:v=>'01:'+String(v-60).padStart(2,'0'),
  window:{matchMedia:()=>({matches:false})},localStorage:{getItem:()=>null,setItem(){}},
  document:{activeElement:null,body:{classList:{toggle(){},contains:()=>false}},addEventListener(type,fn){if(!events.has(type))events.set(type,[]);events.get(type).push(fn)},querySelectorAll:()=>[]},
  guarded:fn=>fn,notice:(...args)=>notices.push(args),modal:(title,html)=>modals.push({title,html}),render:()=>renderCount.push(1),setTimeout:fn=>timers.push(fn),clearTimeout(){},
  catalogue:{revision:14,scope:{dataset_id:'data-one'},records:[],candidates:[]},desk:{id:null},selectedRecord:null,NarrativeAttention:{AttentionTracker,recommendations,key},
  api:async(url,args)=>{calls.push({url,args:clone(args??{})});if(apiImpl)return apiImpl(url,args);if(url==='/api/knowledge/state')return clone(state);if(url==='/api/knowledge/list')return {items:[clone(item)],state:clone(state),tags:['AI']};if(url==='/api/knowledge/document')return {item:clone(item),state:clone(state)};if(url==='/api/knowledge/save')return {item:clone(item),state:{...state,revision:4},already_saved:false};if(url==='/api/knowledge/update')return {item:clone(item),state:{...state,revision:4}};if(url==='/api/chat/run')return {job_id:'job-one'};if(url==='/api/chat/job')return {status:'completed',answer:{answer_chinese:'带引用回答',citations:[],limitations:[],human_scope:{as_of:'2026-10-14',method_as_of:'2026-10-14'}}};throw Error('Unexpected '+url)}
 });vm.runInContext(source,context,{filename:'knowledge-library.js'});if(chat)vm.runInContext(chatSource,context,{filename:'context-chat.js'});
 return {context,nodes,events,calls,modals,notices,timers,renderCount,node,run:code=>vm.runInContext(code,context),set:(name,value)=>context[name]=value};
}
function clickTarget(selector,dataset={}){return {closest:s=>s===selector?{dataset}:null}}
test('library rendering and reading use saved text without automatically collecting or calling a model',()=>{
 const f=fixture();f.set('testItem',item);f.run('knowledgeDesk.items=[testItem];knowledgeDesk.document=testItem;knowledgeDesk.state={revision:3,agent_enabled_count:1};knowledgeDesk.id=testItem.id');
 const html=f.run('renderKnowledgeLibrary()');assert.match(html,/&lt;script&gt;AI与岗位&lt;\/script&gt;/);assert.doesNotMatch(html,/<script>/);assert.match(html,/播客随记保存的是用户转述/);assert.match(html,/2025-09-25（时分未知）/);assert.match(html,/页面编辑 2025-09-26/);assert.match(html,/随记收听位置 01:11/);assert.match(html,/助手可检索/);assert.equal(f.calls.length,0);
});

test('saved text stays exact and reader settings preserve a dirty draft across projections',()=>{
 const f=fixture();f.set('testItem',{...item,body:'原文😀\n第二段 & <文本>'});
 f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id');
 let html=f.run('knowledgeReaderHtml()');
 assert.match(html,/aria-label="已收藏文字">原文😀\n第二段 &amp; &lt;文本&gt;<\/div>/);
 assert.match(html,/<details class="knowledge-settings"[^>]* >|<details class="knowledge-settings"[^>]*" >/);
 assert.doesNotMatch(html,/<details class="knowledge-settings"[^>]*\bopen/);
 f.run("knowledgeDraft(testItem).tags='未保存主题'");html=f.run('knowledgeReaderHtml()');
 assert.match(html,/<details class="knowledge-settings"[^>]*\bopen/);
 assert.match(html,/有未保存修改/);assert.match(html,/value="未保存主题"/);
 assert.equal(f.calls.length,0);
});

test('explicit settings disclosure choice is retained without changing library permissions',()=>{
 const f=fixture();f.set('testItem',item);f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id');
 for(const fn of f.events.get('toggle')||[])fn({target:{dataset:{knowledgeSettings:item.id},open:true}});
 assert.match(f.run('knowledgeReaderHtml()'),/<details class="knowledge-settings"[^>]*\bopen/);
 for(const fn of f.events.get('toggle')||[])fn({target:{dataset:{knowledgeSettings:item.id},open:false}});
 assert.doesNotMatch(f.run('knowledgeReaderHtml()'),/<details class="knowledge-settings"[^>]*\bopen/);
 assert.equal(f.run('knowledgeDraft(testItem).use_agent'),true);assert.equal(f.calls.length,0);
});

test('saving settings keeps later handwritten edits and blocks duplicate pending submissions',async()=>{
 let resolveUpdate;const pending=new Promise(resolve=>resolveUpdate=resolve);
 const updated={...clone(item),tags:['第一版']};
 const f=fixture(url=>url==='/api/knowledge/update'?pending:url==='/api/knowledge/list'?{items:[updated],tags:[],state:{...state,revision:4}}:url==='/api/knowledge/document'?{item:updated,state:{...state,revision:4}}:null);
 f.set('testItem',clone(item));f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id;knowledgeDesk.state={revision:3};knowledgeDraft(testItem)');
 const form=f.node('knowledge-edit-form');form.dataset.knowledgeId=item.id;
 f.node('knowledge-item-tags').value='第一版';f.node('knowledge-item-use-agent').checked=true;f.run('bindKnowledgeLibrary()');
 const submit=form.onsubmit({preventDefault(){}});await form.onsubmit({preventDefault(){}});
 f.node('knowledge-item-tags').value='发送后继续写的第二版';form.oninput();
 resolveUpdate({item:updated,state:{...state,revision:4}});await submit;
 assert.equal(f.calls.filter(c=>c.url==='/api/knowledge/update').length,1);
 assert.equal(f.run('knowledgeDesk.drafts.get(testItem.id).tags'),'发送后继续写的第二版');
 assert.match(f.notices.at(-1)[0],/未保存草稿/);
 assert.equal(f.run('knowledgeDesk.saving.size'),0);
});

test('a settings receipt does not reopen a reader the user has left',async()=>{
 let finish;const pending=new Promise(resolve=>finish=resolve),f=fixture(()=>pending);
 f.set('testItem',clone(item));f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id;knowledgeDesk.state={revision:3}');
 const form=f.node('knowledge-edit-form');form.dataset.knowledgeId=item.id;f.node('knowledge-item-tags').value='AI';f.node('knowledge-item-use-agent').checked=true;f.run('bindKnowledgeLibrary()');
 const submit=form.onsubmit({preventDefault(){}});
 f.run("knowledgeDesk.id='another-reader';knowledgeDesk.readerSerial++");
 finish({item:clone(item),state:{...state,revision:4}});await submit;
 assert.equal(f.run('knowledgeDesk.id'),'another-reader');
 assert.deepEqual(f.calls.map(c=>c.url),['/api/knowledge/update']);
});

test('a guarded save refresh cannot overtake a subsequent reader change',async()=>{
 let finish;const pending=new Promise(resolve=>finish=resolve),f=fixture(()=>pending);
 f.set('testItem',clone(item));f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id');
 const refresh=f.run('loadKnowledgeLibrary(testItem.id,{id:testItem.id,serial:knowledgeDesk.readerSerial})');
 f.run("knowledgeDesk.id='new-reader';knowledgeDesk.readerSerial++");
 finish({items:[clone(item)],tags:[],state:{...state,revision:4}});await refresh;
 assert.equal(f.run('knowledgeDesk.id'),'new-reader');
 assert.deepEqual(f.calls.map(c=>c.url),['/api/knowledge/list']);
});

test('edits typed after the save receipt but during its list refresh remain mapped',async()=>{
 let finishList,startList;const listPending=new Promise(resolve=>finishList=resolve),listStarted=new Promise(resolve=>startList=resolve),updated={...clone(item),tags:['第一版']};
 const f=fixture(url=>{if(url==='/api/knowledge/list'){startList();return listPending}return url==='/api/knowledge/update'?{item:updated,state:{...state,revision:4}}:url==='/api/knowledge/document'?{item:updated,state:{...state,revision:4}}:null});
 f.set('testItem',clone(item));f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id;knowledgeDesk.state={revision:3}');
 const form=f.node('knowledge-edit-form');form.dataset.knowledgeId=item.id;f.node('knowledge-item-tags').value='第一版';f.node('knowledge-item-use-agent').checked=true;f.run('bindKnowledgeLibrary()');
 const submit=form.onsubmit({preventDefault(){}});await listStarted;
 assert.equal(f.calls.at(-1).url,'/api/knowledge/list');
 f.node('knowledge-item-tags').value='刷新期间的新草稿';form.oninput();
 finishList({items:[updated],tags:[],state:{...state,revision:4}});await submit;
 assert.equal(f.run('knowledgeDesk.drafts.get(testItem.id).tags'),'刷新期间的新草稿');
 assert.match(f.notices.at(-1)[0],/未保存草稿/);
});

test('late list and document settings cannot roll a newer library state backwards',async()=>{
 let finish;let pending=new Promise(resolve=>finish=resolve);const f=fixture(()=>pending);
 f.set('testItem',clone(item));f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id;knowledgeDesk.state={revision:4}');
 const listing=f.run('loadKnowledgeLibrary()');f.run('knowledgeDesk.state={revision:6}');finish({items:[],tags:[],state:{revision:4}});await listing;
 assert.equal(f.run('knowledgeDesk.state.revision'),6);assert.equal(f.run('knowledgeDesk.document.id'),item.id);
 pending=new Promise(resolve=>finish=resolve);const reading=f.run('loadKnowledgeDocument(testItem.id)');finish({item:{...clone(item),use_agent:false},state:{revision:4}});await reading;
 assert.equal(f.run('knowledgeDesk.state.revision'),6);assert.equal(f.run('knowledgeDesk.document.use_agent'),true);
});
test('save is an explicit request with exact known subscription and version identity, tags and agent setting only',async()=>{
 const f=fixture();await f.run("saveKnowledgeSelection({kind:'subscription',id:'ep-one',version_id:'version-one'},'AI，就业',true)");
 assert.deepEqual(f.calls,[{url:'/api/knowledge/save',args:{selection:{kind:'subscription',id:'ep-one',version_id:'version-one'},tags:['AI','就业'],use_agent:true}}]);assert.equal(f.run('knowledgeDesk.state.revision'),4);
});
test('the save dialog retains a separate handwritten tag draft per source and does not save when opened',()=>{
 const f=fixture();f.run("openKnowledgeSave({kind:'subscription',id:'ep-one',version_id:'v1'},'文章甲')");f.node('knowledge-save-tags').value='我的主题';f.node('knowledge-save-agent').checked=false;f.node('knowledge-save-form').oninput();
 f.run("openKnowledgeSave({kind:'subscription',id:'ep-two',version_id:'v2'},'文章乙');openKnowledgeSave({kind:'subscription',id:'ep-one',version_id:'v1'},'文章甲')");assert.match(f.modals.at(-1).html,/value="我的主题"/);assert.doesNotMatch(f.modals.at(-1).html,/type="checkbox" checked/);assert.equal(f.calls.length,0);
});
test('subscription collection uses the currently opened entry rather than an arbitrary article URL',async()=>{
 const f=fixture();f.set('sourceDesk',{reader:{entry:{id:'ep-current',version_id:'version-current'},sources:[{title:'当前文章',url:'https://example.test/article'}]}});await f.events.get('click')[0]({target:clickTarget('[data-knowledge-subscription]')});
 assert.deepEqual(clone(f.run("[...knowledgeDesk.saveDrafts.values()][0].selection")),{kind:'subscription',id:'ep-current',version_id:'version-current'});assert.equal(f.calls.length,0);
});
test('tracking collection retains watch, evidence and immutable scan identities',async()=>{
 const f=fixture();f.context.window.narrativeTrackingReader={title:'追踪正文',selection:{kind:'tracking',id:'watch-one',evidence_id:'evidence-one',scan_id:'scan-one'}};await f.events.get('click')[0]({target:clickTarget('[data-knowledge-tracking]')});
 assert.deepEqual(clone(f.run("[...knowledgeDesk.saveDrafts.values()][0].selection")),{kind:'tracking',id:'watch-one',evidence_id:'evidence-one',scan_id:'scan-one'});assert.equal(f.calls.length,0);
});
test('collection distinguishes RSS program descriptions and personal listening paraphrases',()=>{
 const f=fixture();f.set('testItem',{kind:'podcast_description',source:{feed_kind:'podcast'}});assert.match(f.run('knowledgeSourceNotice(testItem)'),/未取得音频逐字稿/);f.set('testItem',item);assert.match(f.run('knowledgeSourceNotice(testItem)'),/不等于节目原话/);
});
test('querying personal material uses an explicit local search and a global revision snapshot',async()=>{
 const f=fixture();f.run("knowledgeDesk.query='AI任务';knowledgeDesk.kind='note';knowledgeDesk.tag='AI'");await f.run('loadKnowledgeLibrary()');assert.deepEqual(f.calls[0],{url:'/api/knowledge/list',args:{query:'AI任务',kind:'note',tag:'AI'}});assert.equal(f.run('knowledgeDesk.state.revision'),3);assert.equal(f.calls.length,1);
});
test('editing tags and the assistant scope preserves unsaved item-specific changes across rereads',()=>{
 const f=fixture();f.set('testItem',item);f.run("knowledgeDesk.document=testItem;knowledgeDesk.state={revision:3};knowledgeDraft(testItem).tags='手写未保存';knowledgeDraft(testItem).use_agent=false");const html=f.run('knowledgeReaderHtml()');assert.match(html,/value="手写未保存"/);assert.doesNotMatch(html,/id="knowledge-item-use-agent" type="checkbox" checked/);assert.equal(f.calls.length,0);
});
test('archive requests carry optimistic revision, leave original content intact and remove active projection',async()=>{
 const f=fixture();f.set('testItem',item);f.run('knowledgeDesk.document=testItem;knowledgeDesk.id=testItem.id;knowledgeDesk.state={revision:3}');await f.events.get('click')[0]({target:clickTarget('[data-knowledge-archive]',{knowledgeArchive:'kb-one'})});
 assert.deepEqual(f.calls[0],{url:'/api/knowledge/update',args:{id:'kb-one',changes:{active:false},expected_revision:3}});assert.equal(f.calls.some(c=>c.url.includes('delete')),false);assert.match(f.notices.at(-1)[0],/助手不再检索/);
});
test('asking the assistant requires active, enabled material and stages a known personal-library identity',()=>{
 const f=fixture(undefined,{chat:true});f.set('testItem',item);f.run('openKnowledgeChat(testItem)');assert.equal(f.run('chatDesk.draftContext.kind'),'knowledge');assert.equal(f.run('chatDesk.draftContext.id'),'kb-one');assert.equal(f.node('chat-use-knowledge').checked,true);assert.equal(f.calls.length,0);f.run('testItem.active=false');assert.throws(()=>f.run('openKnowledgeChat(testItem)'),/恢复到知识库/);
});
test('chat parent keys distinguish knowledge opt-in and library revisions',()=>{
 const f=fixture(undefined,{chat:true});f.run('knowledgeDesk.state={revision:3}');const v3=f.run("chatThreadKey({kind:'workspace',id:'workspace'},'research')");f.run('knowledgeDesk.state.revision=4');const v4=f.run("chatThreadKey({kind:'workspace',id:'workspace'},'research')");assert.notEqual(v3,v4);f.node('chat-use-knowledge').checked=false;assert.notEqual(v4,f.run("chatThreadKey({kind:'workspace',id:'workspace'},'research')"));
});
test('sending with the library enabled refreshes its revision before the Harness request',async()=>{
 const f=fixture(undefined,{chat:true});f.run("fillChatDraft({kind:'workspace',id:'workspace',label:'研究空间'},'research','请核对AI与就业','manual')");await f.node('context-chat-form').onsubmit({preventDefault(){}});
 assert.equal(f.calls[0].url,'/api/knowledge/state');assert.deepEqual(f.calls[1],{url:'/api/chat/run',args:{selection:{kind:'workspace',id:'workspace'},action:'research',question:'请核对AI与就业',use_knowledge:true,expected_knowledge_revision:3,parent_job_id:null,expected_revision:14,expected_dataset_id:'data-one'}});
});
test('turning off the library neither fetches personal sources nor erases a handwritten question',async()=>{
 const f=fixture(undefined,{chat:true});f.node('chat-use-knowledge').checked=false;f.run("fillChatDraft({kind:'workspace',id:'workspace'},'research','我手写的问题','manual');renderChatSuggestions()");assert.equal(f.node('context-chat-input').value,'我手写的问题');await f.node('context-chat-form').onsubmit({preventDefault(){}});assert.equal(f.calls[0].url,'/api/chat/run');assert.equal(f.calls[0].args.use_knowledge,false);assert.equal(Object.hasOwn(f.calls[0].args,'expected_knowledge_revision'),false);
});
test('a new handwritten question entered while submission is pending is preserved',async()=>{
 let resolve;const waiting=new Promise(r=>resolve=r);const f=fixture((url)=>url==='/api/knowledge/state'?state:url==='/api/chat/run'?waiting:null,{chat:true});f.run("fillChatDraft({kind:'workspace',id:'workspace'},'research','先发送的问题','manual')");const submit=f.node('context-chat-form').onsubmit({preventDefault(){}});await Promise.resolve();await Promise.resolve();f.node('context-chat-input').value='另一条还未发送的问题';f.node('context-chat-input').oninput({target:f.node('context-chat-input')});resolve({job_id:'job-one'});await submit;assert.equal(f.node('context-chat-input').value,'另一条还未发送的问题');assert.equal(f.run('chatDesk.draftOrigin'),'manual');
});
test('chat citations label personal listening notes separately from original publications and methods',()=>{
 const f=fixture(undefined,{chat:true});f.set('testCitation',{library:'knowledge',source_kind:'podcast_note',item_id:'kb-one',version_id:'v-one',time_metadata:{published_date:'2025-09-25',playback_seconds:71}});const html=f.run('chatKnowledgeCitation(testCitation)');assert.match(html,/播客随记 · 用户转述/);assert.match(html,/2025-09-25（时分未知）/);assert.match(html,/保存版本 v-one/);assert.match(html,/01:11/);
});
test('the frontend renders actual KnowledgeBase note and podcast payloads without mistaking an introduction for a transcript',()=>{
 const script=`import json,tempfile\nfrom pathlib import Path\nfrom backend.product.knowledge_base import KnowledgeBase,digest\nclass Notes:\n def get(self,id):\n  return {'note':{'kind':'podcast_note','text':'我记得节目讨论了AI如何改变工作任务。','note_hash':digest('我记得节目讨论了AI如何改变工作任务。'),'quote_kind':'user_hearing_paraphrase','created_at':'2026-10-14T12:00:00+08:00','playback_seconds':71,'comment':'我还需要回听核对','source':{'title':'一期真实保存结构的节目','source_name':'测试播客','feed_kind':'podcast','published_date':'2025-09-25','time_precision':'day'}}}\ndef resolver(selection):\n return {'selection':selection,'title':'节目介绍测试','source_name':'测试播客','feed_kind':'podcast','body':'这只是RSS节目介绍，不是节目逐字稿。','body_hash':digest('这只是RSS节目介绍，不是节目逐字稿。'),'captured_at':'2026-10-14T12:00:00+08:00','available_at':'2026-10-14T12:00:00+08:00','published_date':'2025-09-25','time_precision':'day'}\nwith tempfile.TemporaryDirectory() as directory:\n kb=KnowledgeBase(Path(directory),resolver,Notes(),clock=lambda:'2026-10-14T20:00:00+08:00')\n note=kb.save({'kind':'note','id':'note-test'},['AI'],True)['item']\n podcast=kb.save({'kind':'subscription','id':'ep-test','version_id':'v-test'},[],True)['item']\n print(json.dumps({'note':note,'podcast':podcast,'list':kb.listing(),'state':kb.state()},ensure_ascii=False))`;
 const root=path.join(__dirname,'..'),result=spawnSync(path.join(root,'.venv-harness/Scripts/python.exe'),['-c',script],{cwd:root,encoding:'utf8',env:{...process.env,PYTHONIOENCODING:'utf-8'}});assert.equal(result.status,0,result.stderr);const payload=JSON.parse(result.stdout),f=fixture();f.set('payload',payload);f.run('knowledgeDesk.document=payload.note;knowledgeDesk.items=payload.list.items;knowledgeDesk.state=payload.state');let html=f.run('renderKnowledgeLibrary()');assert.match(html,/播客随记 · 我的转述/);assert.match(html,/不等于节目原话/);assert.match(html,/01:11/);assert.match(html,/我还需要回听核对/);assert.match(html,/随记保存/);assert.doesNotMatch(html,/value="podcast_note"/);f.run('knowledgeDesk.document=payload.podcast');html=f.run('knowledgeReaderHtml()');assert.match(html,/未取得音频逐字稿/);assert.match(html,/2025-09-25（时分未知）/);assert.equal(f.calls.length,0);
});
test('archived view requests a backend archive projection instead of relabeling active material',async()=>{
 const f=fixture();await f.events.get('click')[0]({target:clickTarget('[data-knowledge-status]',{knowledgeStatus:'archived'})});assert.deepEqual(f.calls[0],{url:'/api/knowledge/list',args:{query:'',kind:'archived',tag:null}});assert.equal(f.run('knowledgeDesk.archived'),true);
});
test('knowledge answer scope reports actual retrieval and handles the empty enabled library honestly',()=>{
 const f=fixture(undefined,{chat:true});f.set('answer',{human_scope:{knowledge:{enabled:true,can_read:false,knowledge_searched:false,revision:0,item_count:0}}});assert.match(f.run('chatKnowledgeScope(answer)'),/当前没有可检索资料/);f.run('answer.human_scope.knowledge={enabled:true,can_read:true,knowledge_searched:true,revision:3,item_count:1,as_of:"2026-10-14T20:00:00+08:00"}');assert.match(f.run('chatKnowledgeScope(answer)'),/本次已检索/);assert.match(f.run('chatKnowledgeScope(answer)'),/1 份本次冻结资料/);
});
