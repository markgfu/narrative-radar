const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const attention=require('../frontend/attention.js');
const source=name=>fs.readFileSync(path.join(__dirname,'../frontend',name),'utf8');
const plain=value=>JSON.parse(JSON.stringify(value));
function fixture(respond=async()=>({handled:false})){
 const nodes=new Map(),listeners=new Map(),requests=[],recordCommands=[],events=[];let sequence=0;
 const document={activeElement:null,body:{classList:{toggle(){},contains:()=>false}},querySelectorAll:()=>[],addEventListener(type,listener){if(!listeners.has(type))listeners.set(type,[]);listeners.get(type).push(listener)}};
 function node(id){if(!nodes.has(id))nodes.set(id,{id,value:'',dataset:{},checked:false,disabled:false,hidden:false,open:false,innerHTML:'',textContent:'',contains:()=>false,setAttribute(){},querySelectorAll:()=>[],focus(){document.activeElement=this},classList:{toggle(){},contains:()=>false}});return nodes.get(id)}
 const context=vm.createContext({console,Map,Set,JSON,Date,document,$:node,NarrativeAttention:attention,
  esc:value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;'),fmt:String,link:()=>'',
  window:{matchMedia:()=>({matches:false}),dispatchEvent:event=>events.push(event.type)},CustomEvent:class{constructor(type){this.type=type}},
  localStorage:{getItem:()=>null,setItem(){}},location:{hash:'#subscriptions'},page:'subscriptions',
  catalogue:{revision:1,scope:{dataset_id:'fixture'},records:[],candidates:[]},desk:{id:null},selectedRecord:null,
  crypto:{randomUUID:()=>`request-${++sequence}`},guarded:handler=>handler,setTimeout:()=>1,clearTimeout(){},
  api:async(url,args)=>{requests.push({url,args:args===undefined?undefined:plain(args)});return respond(url,args)},
  narrativeRecordDesk:{selected:null,staged:null},recordSources:[],narrativeRecordSources(){return this.recordSources||[]},
  validNarrativeRecordEntry:entry=>!!entry?.valid,
  parseNarrativeRecordCommand:question=>question.startsWith('/record')?{content:question.slice(7).trim()}:null,
  runNarrativeRecordChat:async(command,question)=>{recordCommands.push({command:plain(command),question});context.chatDeskRunning=false},
  knowledgeDesk:{id:null,document:null,readerLoading:false},
 });
 // Avoid `this` assumptions in the script's global invocation.
 context.narrativeRecordSources=()=>context.recordSources;
 vm.runInContext(source('context-chat.js'),context,{filename:'context-chat.js'});
 vm.runInContext(source('agent-actions.js'),context,{filename:'agent-actions.js'});
 const run=code=>vm.runInContext(code,context);
 function input(value){node('context-chat-input').value=value;node('context-chat-input').oninput({target:node('context-chat-input')})}
 function submit(value){if(value!==undefined)input(value);return node('context-chat-form').onsubmit({preventDefault(){}})}
 return {context,node,run,input,submit,requests,recordCommands,events};
}
test('unknown action hands /record back without adding or swallowing its bubble',async()=>{
 const f=fixture();await f.submit('/record 我的线索');
 assert.equal(f.requests.length,1);assert.equal(f.requests[0].url,'/api/agent/act');
 assert.deepEqual(f.recordCommands,[{command:{content:'我的线索'},question:'/record 我的线索'}]);
 assert.equal(f.run('chatDesk.messages.length'),0);assert.equal(f.run('chatDesk.running'),false);
});
test('ordinary handoff submits exactly one existing model request',async()=>{
 const f=fixture(async url=>url==='/api/agent/act'?{handled:false}:{job_id:'job-fixture'});
 await f.submit('请解释这条叙事');
 assert.deepEqual(f.requests.map(r=>r.url),['/api/agent/act','/api/chat/run']);
 assert.equal(f.run('chatDesk.messages.filter(m=>m.role==="user").length'),1);
});
test('an unknown delayed request never hands an old question to a changed context or input',async()=>{
 for(const change of [f=>f.input('后来写的问题'),f=>f.run("chatDesk.draftContext={kind:'narrative',id:'new'}"),f=>f.run("chatDesk.draftAction='papers'"),f=>{f.node('chat-new-topic').onclick();f.input('/record 原来的线索')}]){
  let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));const pending=f.submit('/record 原来的线索');change(f);const retained=f.node('context-chat-input').value;resolve({handled:false});await pending;
  assert.equal(f.requests.length,1);assert.equal(f.recordCommands.length,0);assert.equal(f.node('context-chat-input').value,retained);assert.equal(f.run('chatDesk.running'),false);assert.match(f.run('chatDesk.messages.at(-1).text'),/旧问题尚未发送/);
 }
});
test('in-flight dispatch blocks another Enter and acknowledged save clears unchanged input',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));const pending=f.submit('https://example.test/feed.xml');
 assert.equal(f.run('chatDesk.running'),true);await f.submit();assert.equal(f.requests.length,1);
 resolve({handled:true,status:'completed',action:'source_add',message:'已添加',source:{id:'source-1',name:'样本'}});await pending;
 assert.equal(f.node('context-chat-input').value,'');assert.equal(f.run('chatDesk.running'),false);assert.equal(f.run('chatDesk.messages.length'),2);assert.deepEqual(f.events,['subscription-sources-changed']);
});
test('a saved source refreshes only the local source rail even while RSS checks are paused',async()=>{
 const source={source_id:'new-source',kind:'blog',name:'新增信源',host:'example.test',active:true};
 const f=fixture(async url=>{assert.ok(['/api/agent/act','/api/subscriptions'].includes(url),'no RSS read or model route');return url==='/api/agent/act'?{handled:true,status:'completed',source:{id:source.source_id,name:source.name},message:'已保存'}:{sources:[source]}});
 let focusCount=0;const filter={value:'尚未丢失的筛选词',selectionStart:1,selectionEnd:3,selectionDirection:'forward',focus(){focusCount++},setSelectionRange(start,end,direction){this.selection=[start,end,direction]}};
 const rail={innerHTML:'old rail',scrollTop:73,scrollLeft:2,querySelector:selector=>selector==='#subscription-filter'?filter:null};
 f.context.document.getElementById=id=>id==='subscription-source-rail'?rail:null;f.context.document.activeElement=filter;
 f.context.window.scrollX=0;f.context.window.scrollY=420;const scrolls=[];f.context.window.scrollTo=position=>scrolls.push(position);
 f.run("globalThis.feeds=[];globalThis.sourceDesk={id:'selected-source',reader:{entry:{id:'reader',version_id:'exact-v1'}},value:{items:['unchanged']},query:'',kind:'blog',serial:7,articleSerial:9,folders:new Map()};globalThis.subscriptionSourceRail=()=>JSON.stringify({count:feeds.length,query:sourceDesk.query,selected:sourceDesk.id,kind:sourceDesk.kind});globalThis.subscriptionAutocheck={snapshot:()=>({enabled:false}),wake(){}};globalThis.render=()=>{throw Error('Never rerender')}");
 await f.submit('https://example.test/feed.xml');await Promise.resolve();
 assert.deepEqual(f.requests.map(request=>request.url),['/api/agent/act','/api/subscriptions']);assert.equal(f.requests[1].args,undefined,'subscription projection is a local GET');
 assert.equal(f.run('feeds.length'),1);assert.match(rail.innerHTML,/"count":1/);assert.match(rail.innerHTML,/尚未丢失的筛选词/);assert.equal(f.run('sourceDesk.id'),'selected-source');assert.equal(f.run('sourceDesk.kind'),'blog');assert.equal(f.run('sourceDesk.reader.entry.version_id'),'exact-v1');assert.equal(f.run('sourceDesk.serial'),7);assert.equal(f.run('sourceDesk.articleSerial'),9);assert.deepEqual(plain(f.run('sourceDesk.value.items')),['unchanged']);assert.equal(rail.scrollTop,73);assert.equal(rail.scrollLeft,2);assert.equal(focusCount,1);assert.deepEqual(filter.selection,[1,3,'forward']);assert.equal(scrolls[0].top,420);
});
test('network failure preserves input and retries the exact same id and context',async()=>{
 let count=0;const f=fixture(async()=>{if(++count===1)throw Error('连接中断');return {handled:true,status:'completed',message:'已核对',note:{id:'note-1'}}});
 await f.submit('https://mp.weixin.qq.com/s/test');assert.equal(f.node('context-chat-input').value,'https://mp.weixin.qq.com/s/test');
 f.run("page='knowledge';knowledgeDesk.id='later';knowledgeDesk.document={id:'later'}");await f.submit();
 assert.deepEqual(f.requests[0].args,f.requests[1].args);assert.equal(f.run('workspaceAgentDesk.lastNoteId'),'note-1');assert.equal(f.node('context-chat-input').value,'');
});
test('a late receipt preserves a later draft including identical retyped text',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));const pending=f.submit('收藏这篇');f.input('新的问题');
 resolve({handled:true,status:'completed',message:'已收藏',item:{id:'knowledge-1',title:'第一篇'}});await pending;
 assert.equal(f.node('context-chat-input').value,'新的问题');assert.equal(f.run('workspaceAgentDesk.lastKnowledgeId'),'knowledge-1');
 let secondResolve;const g=fixture(()=>new Promise(done=>{secondResolve=done}));const second=g.submit('同一文字');g.input('');g.input('同一文字');secondResolve({handled:true,status:'needs_input',message:'请选择'});await second;
 assert.equal(g.node('context-chat-input').value,'同一文字');
});
test('new topic prevents old replies from setting context or clearing its draft',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));const pending=f.submit('收藏这篇');f.node('chat-new-topic').onclick();f.input('收藏这篇');
 resolve({handled:true,status:'completed',message:'旧请求已收藏',item:{id:'old'}});await pending;
 assert.equal(f.node('context-chat-input').value,'收藏这篇');assert.equal(f.run('workspaceAgentDesk.lastKnowledgeId'),null);
});
test('context sends exact identifiers only and refuses to guess among multiple readers',()=>{
 const f=fixture();f.context.recordSources=[{valid:true,selection:{kind:'subscription',id:'a',version_id:'v-a'},source:{body:'私有正文'}},{valid:true,selection:{kind:'evidence',id:'b'}}];
 assert.equal(f.run('workspaceAgentContext().reader_selection'),null);
 f.context.narrativeRecordDesk.staged={valid:true,selection:{kind:'tracking',id:'watch-1',scan_id:'scan-1',evidence_id:'evidence-1',body:'不准发送'},source:{body:'不准发送'}};
 assert.deepEqual(plain(f.run('workspaceAgentContext().reader_selection')),{kind:'tracking',id:'watch-1',scan_id:'scan-1',evidence_id:'evidence-1'});
 f.run("chatDesk.focus={kind:'knowledge',id:'hover-only'}");assert.equal(f.run('workspaceAgentContext().knowledge_id'),null);
 f.run("chatDesk.draftContext={kind:'knowledge',id:'explicit'}");assert.equal(f.run('workspaceAgentContext().knowledge_id'),'explicit');
});
test('last note comes from a successful receipt after topic boundary, never a list',()=>{
 const f=fixture();f.run("chatDesk.messages.push({role:'assistant',record:{id:'note-real'}})");assert.equal(f.run('workspaceAgentContext().last_note_id'),'note-real');
 f.run("chatDesk.messages.push({role:'assistant',workspaceAction:{status:'completed',note:{id:'note-later'}}})");assert.equal(f.run('workspaceAgentContext().last_note_id'),'note-later');
 f.node('chat-new-topic').onclick();assert.equal(f.run('workspaceAgentContext().last_note_id'),null);
});
test('a partial composite receipt remembers a note only when its save is explicitly confirmed',()=>{
 const f=fixture();f.run("chatDesk.messages.push({role:'assistant',record:{id:'old-note'}})");assert.equal(f.run('workspaceAgentContext().last_note_id'),'old-note');
 f.run("workspaceAgentRemember({status:'partial',note_saved:true,note:{id:'confirmed-new'}},workspaceAgentContext(),0);chatDesk.messages.push({role:'assistant',workspaceAction:{status:'partial',note_saved:true,note:{id:'confirmed-new'}}})");assert.equal(f.run('workspaceAgentContext().last_note_id'),'confirmed-new');
 f.run("chatDesk.messages.push({role:'assistant',workspaceAction:{status:'partial',note:{id:'uncertain'}}});workspaceAgentRemember({status:'partial',note_saved:'true',note:{id:'also-uncertain'}},workspaceAgentContext(),0)");assert.equal(f.run('workspaceAgentContext().last_note_id'),'confirmed-new');
});
test('the loaded knowledge reader takes priority over an older explicitly staged draft',()=>{
 const f=fixture();f.run("page='knowledge';chatDesk.draftContext={kind:'knowledge',id:'older-draft'};knowledgeDesk.id='current-reader';knowledgeDesk.document={id:'current-reader'}");
 assert.equal(f.run('workspaceAgentContext().knowledge_id'),'current-reader');
 f.run('knowledgeDesk.readerLoading=true');assert.equal(f.run('workspaceAgentContext().knowledge_id'),null);
 f.run("knowledgeDesk.readerLoading=false;page='subscriptions'");assert.equal(f.run('workspaceAgentContext().knowledge_id'),'older-draft');
});
test('switching knowledge readers never falls back to a previous draft while loading or mismatched',()=>{
 const f=fixture();f.run("page='knowledge';chatDesk.draftContext={kind:'knowledge',id:'previous-item'};knowledgeDesk.id='new-item';knowledgeDesk.document={id:'previous-item'};knowledgeDesk.readerLoading=true");assert.equal(f.run('workspaceAgentContext().knowledge_id'),null);
 f.run('knowledgeDesk.readerLoading=false');assert.equal(f.run('workspaceAgentContext().knowledge_id'),null);
 f.run("knowledgeDesk.document={id:'new-item'}");assert.equal(f.run('workspaceAgentContext().knowledge_id'),'new-item');
});
test('successful knowledge state updates only its hint without rerendering or rolling back a newer revision',()=>{
 const f=fixture();f.run("globalThis.hintUpdates=0;globalThis.updateKnowledgeChatHint=()=>hintUpdates++;globalThis.render=()=>{throw Error('Do not rerender')};knowledgeDesk.state={revision:2};knowledgeDesk.document={id:'reader',body:'保留当前阅读'};knowledgeDesk.drafts=new Map([['reader',{tags:'未保存标签'}]])");f.input('未发送的问题');
 f.run("workspaceAgentRemember({status:'completed',state:{revision:3,agent_enabled_count:1}},workspaceAgentContext(),0)");
 assert.equal(f.run('knowledgeDesk.state.revision'),3);assert.equal(f.run('hintUpdates'),1);assert.equal(f.node('context-chat-input').value,'未发送的问题');assert.equal(f.run("knowledgeDesk.drafts.get('reader').tags"),'未保存标签');assert.equal(f.run('knowledgeDesk.document.body'),'保留当前阅读');
 f.run("workspaceAgentRemember({status:'completed',state:{revision:1}},workspaceAgentContext(),0)");assert.equal(f.run('knowledgeDesk.state.revision'),3);assert.equal(f.run('hintUpdates'),1);
 f.run("workspaceAgentRemember({status:'partial',item:{id:'saved'},state:{revision:4}},workspaceAgentContext(),0)");assert.equal(f.run('knowledgeDesk.state.revision'),4);assert.equal(f.run('hintUpdates'),2);
});
function knowledgeSettingView(f,{dirty=false}={}){
 const note={textContent:''},chat={dataset:{knowledgeChat:'current'},disabled:false},archive={dataset:{knowledgeArchive:'current'},textContent:'归档这份资料'},label={textContent:'助手可检索'},tagList={innerHTML:'原标签'},card={dataset:{knowledgeOpen:'current'},querySelector:selector=>selector==='.knowledge-card-label small'?label:tagList},scopeSpans=[{textContent:''},{textContent:''},{textContent:''}],heading={querySelectorAll:()=>[],appendChild(node){note.node=node}},scope={querySelectorAll:()=>scopeSpans};
 const tags=f.node('knowledge-item-tags'),checkbox=f.node('knowledge-item-use-agent');tags.value=dirty?'我的未保存标签':'原标签';checkbox.checked=true;f.node('knowledge-edit-form').dataset.knowledgeId='current';
 f.context.document.getElementById=id=>id==='agent-knowledge-setting-status'?note.node||null:f.node(id);
 f.context.document.createElement=()=>({textContent:'',setAttribute(){}});
 f.context.document.querySelector=selector=>selector==='.knowledge-reading-heading'?heading:selector==='.knowledge-scope'?scope:null;
 f.context.document.querySelectorAll=selector=>({'[data-knowledge-open]':[card],'[data-knowledge-chat]':[chat],'[data-knowledge-archive]':[archive]})[selector]||[];
 f.run("page='knowledge';knowledgeDesk.id='current';knowledgeDesk.document={id:'current',body:'完整原文不替换',tags:['原标签'],active:true,use_agent:true,settings_revision:1};knowledgeDesk.items=[{...knowledgeDesk.document}];knowledgeDesk.state={revision:1};knowledgeDesk.drafts=new Map([['current',{tags:'原标签',use_agent:true}]]);globalThis.render=()=>{throw Error('Do not rerender reader')}");
 return {note,chat,archive,label,tags,checkbox,scopeSpans};
}
test('a knowledge setting update synchronizes a clean visible form, card and controls without touching the reader',()=>{
 const f=fixture(),view=knowledgeSettingView(f);f.input('保留正在写的问题');
 f.run("workspaceAgentRemember({status:'completed',action:'knowledge_update',item:{id:'current',tags:['原标签'],active:true,use_agent:false,settings_revision:2},state:{revision:2,active_count:1,agent_enabled_count:0}},workspaceAgentContext(),0)");
 assert.equal(f.run('knowledgeDesk.document.use_agent'),false);assert.equal(f.run('knowledgeDesk.items[0].use_agent'),false);assert.equal(f.run("knowledgeDesk.drafts.get('current').use_agent"),false);assert.equal(view.checkbox.checked,false);assert.equal(view.chat.disabled,true);assert.equal(view.label.textContent,'仅供我阅读');assert.equal(view.archive.textContent,'归档这份资料');assert.equal(view.scopeSpans[1].textContent,'0 份允许助手检索');assert.match(view.note.node.textContent,/当前仅供你阅读/);assert.equal(f.run('knowledgeDesk.document.body'),'完整原文不替换');assert.equal(f.node('context-chat-input').value,'保留正在写的问题');
});
test('a knowledge update preserves handwritten form drafts and explicitly warns before they could override new settings',()=>{
 const f=fixture(),view=knowledgeSettingView(f,{dirty:true});
 f.run("workspaceAgentRemember({status:'completed',action:'knowledge_update',item:{id:'current',tags:['原标签'],active:false,use_agent:false,settings_revision:2},state:{revision:2,active_count:0,agent_enabled_count:0}},workspaceAgentContext(),0)");
 assert.equal(f.run('knowledgeDesk.document.active'),false);assert.equal(f.run('knowledgeDesk.document.use_agent'),false);assert.equal(view.checkbox.checked,true);assert.equal(view.tags.value,'我的未保存标签');assert.equal(f.run("knowledgeDesk.drafts.get('current').tags"),'我的未保存标签');assert.equal(view.chat.disabled,true);assert.equal(view.archive.textContent,'恢复到知识库');assert.match(view.note.node.textContent,/表单有未保存草稿，保存将应用草稿/);assert.equal(f.run('knowledgeDesk.document.body'),'完整原文不替换');
});
test('saving knowledge refreshes its filtered local list once without replacing the current document or drafts',async()=>{
 let listResolve;const f=fixture(async(url,args)=>{
  if(url==='/api/agent/act')return {handled:true,status:'completed',action:'save_link_to_knowledge',message:'已收藏',item:{id:'new-item'},state:{revision:2,active_count:2,agent_enabled_count:1}};
  assert.equal(url,'/api/knowledge/list','only saved local knowledge is queried');assert.deepEqual(plain(args),{query:'AI',kind:'all',tag:'就业'});return new Promise(done=>{listResolve=done});
 });
 const list={innerHTML:'原列表',scrollTop:65,scrollLeft:1,contains:()=>false};f.context.document.getElementById=id=>id==='knowledge-list'?list:null;
 f.run("page='knowledge';knowledgeDesk.query='AI';knowledgeDesk.kind='all';knowledgeDesk.tag='就业';knowledgeDesk.id='original';knowledgeDesk.document={id:'original',body:'阅读正文不改'};knowledgeDesk.items=[{id:'original'}];knowledgeDesk.drafts=new Map([['original',{tags:'没保存的标签',use_agent:false}]]);globalThis.knowledgeListHtml=()=>JSON.stringify(knowledgeDesk.items.map(item=>item.id));globalThis.render=()=>{throw Error('Never rerender')}");
 await f.submit('把这个链接收藏到知识库');f.input('后来写的问题');
 listResolve({items:[{id:'original'},{id:'new-item'},{id:'new-item'}],tags:['就业'],state:{revision:2,active_count:2,agent_enabled_count:1}});await new Promise(setImmediate);
 assert.deepEqual(f.requests.map(request=>request.url),['/api/agent/act','/api/knowledge/list']);assert.deepEqual(JSON.parse(list.innerHTML),['original','new-item']);assert.equal(list.scrollTop,65);assert.equal(list.scrollLeft,1);assert.equal(f.run('knowledgeDesk.id'),'original');assert.equal(f.run('knowledgeDesk.document.body'),'阅读正文不改');assert.equal(f.run("knowledgeDesk.drafts.get('original').tags"),'没保存的标签');assert.equal(f.node('context-chat-input').value,'后来写的问题');assert.equal(f.run('knowledgeDesk.query'),'AI');assert.equal(f.run('knowledgeDesk.tag'),'就业');
});
test('a knowledge list response cannot replace a newer library revision or a changed filter',async()=>{
 for(const change of ["knowledgeDesk.state={revision:5}","knowledgeDesk.query='新筛选'"]){let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));f.run("page='knowledge';knowledgeDesk.query='AI';knowledgeDesk.items=[{id:'kept'}];knowledgeDesk.state={revision:2}");const pending=f.run('refreshWorkspaceAgentKnowledgeList()');f.run(change);resolve({items:[{id:'stale'}],state:{revision:3}});await pending;assert.equal(f.run('knowledgeDesk.items[0].id'),'kept')}
});
test('receipt cards escape all content and expose preview rather than body',()=>{
 const f=fixture();const result={handled:true,status:'completed',source:{name:'<script>x</script>',url:'<unsafe>'},note:{id:'n"x',text:'<img>'},item:{id:'k"x',title:'<标题>',preview:'<摘要>',body:'BODY-MUST-NOT-RENDER'},choices:[{id:'choice"x',name:'<选择>',description:'<说明>'}],continuation_id:'c"x'};
 f.context.result=result;const html=f.run('workspaceAgentReceiptHtml(result)');assert.ok(html.includes('&lt;script&gt;'));assert.ok(html.includes('&lt;摘要&gt;'));assert.ok(html.includes('data-agent-knowledge-open="k&quot;x"'));assert.ok(!html.includes('<script>'));assert.ok(!html.includes('BODY-MUST-NOT-RENDER'));
});
test('choices execute only the explicitly clicked exact id and block duplicate clicks',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));f.run("workspaceAgentRemember({handled:true,status:'needs_input',continuation_id:'c1',choices:[{id:'a',name:'甲'},{id:'b',name:'乙'}]},workspaceAgentContext(),0)");
 await f.run("chooseWorkspaceAgentAction('c1','not-a-choice')");assert.equal(f.requests.length,0);
 const pending=f.run("chooseWorkspaceAgentAction('c1','b')");await f.run("chooseWorkspaceAgentAction('c1','a')");assert.equal(f.requests.length,1);assert.deepEqual(f.requests[0].args.choice,{continuation_id:'c1',choice_id:'b'});
 resolve({handled:true,status:'completed',message:'已选乙',item:{id:'kb-b'}});await pending;await f.run("chooseWorkspaceAgentAction('c1','b')");assert.equal(f.requests.length,1);assert.equal(f.run('workspaceAgentDesk.lastKnowledgeId'),'kb-b');
});
test('an uncertain choice can only retry the same choice with its original request id',async()=>{
 let count=0;const f=fixture(async()=>{if(++count===1)throw Error('断开');return {handled:true,status:'completed',message:'已核对'}});f.run("workspaceAgentRemember({handled:true,status:'needs_input',continuation_id:'c1',choices:[{id:'a',name:'甲'},{id:'b',name:'乙'}]},workspaceAgentContext(),0)");
 await f.run("chooseWorkspaceAgentAction('c1','b')");await f.run("chooseWorkspaceAgentAction('c1','a')");assert.equal(f.requests.length,1);await f.run("chooseWorkspaceAgentAction('c1','b')");assert.deepEqual(f.requests[0].args,f.requests[1].args);
});
test('search result items do not implicitly select the first knowledge target',async()=>{
 const f=fixture(async()=>({handled:true,status:'completed',message:'找到两份',items:[{id:'first'},{id:'second'}]}));await f.submit('查找AI');assert.equal(f.run('workspaceAgentContext().last_knowledge_id'),null);
});
test('an explicit partial saved item remains the last knowledge target and link-only notes disclose missing body',async()=>{
 const f=fixture(async()=>({handled:true,status:'partial',message:'已保存，索引待同步',item:{id:'saved-exact'}}));await f.submit('收藏原文');assert.equal(f.run('workspaceAgentContext().last_knowledge_id'),'saved-exact');
 assert.match(f.run("workspaceAgentReceiptHtml({handled:true,note:{id:'link-1',body_status:'link_only_not_article_body'}})"),/正文未取得/);
});

test('sector context is limited to the visible discovery choice and never overrides a current ETF on another page',()=>{
 const f=fixture();f.run("globalThis.sectorNewsDesk={opened:true,sectorId:'semiconductor'};page='subscriptions';chatDesk.draftContext=null");assert.equal(f.run('workspaceAgentContext().sector_id'),'semiconductor');
 f.run("sectorNewsDesk.sectorId='low_altitude'");assert.equal(f.run('workspaceAgentContext().sector_id'),'low_altitude');
 f.run("page='etfs';globalThis.selectedWatch=()=>({symbol:'510300.SH'})");const current=plain(f.run('workspaceAgentContext()'));assert.equal(current.sector_id,undefined);assert.equal(current.etf_symbol,'510300.SH');
 f.run("page='knowledge';chatDesk.focus={kind:'etf',id:'159995.SZ'}");assert.equal(f.run('workspaceAgentContext().sector_id'),undefined);assert.equal(f.run('workspaceAgentContext().etf_symbol'),undefined);
 f.run("chatDesk.draftContext={kind:'etf',id:'159995.SZ'}");assert.equal(f.run('workspaceAgentContext().etf_symbol'),'159995.SZ');f.run("chatDesk.draftContext={kind:'etf',id:'invalid private input'}");assert.equal(f.run('workspaceAgentContext().etf_symbol'),undefined);
 f.run("page='collection-list';sectorNewsDesk.opened=false");assert.equal(f.run('workspaceAgentContext().sector_id'),undefined);
});

test('sources tab excludes the inactive ETF scope while an explicit ETF draft remains intentional',()=>{
 const f=fixture();f.context.discoveryActiveMode=()=> 'sources';
 f.run("globalThis.sectorNewsDesk={opened:true,sectorId:'etf-510300-sh',catalogue:{profiles:[{sector_id:'etf-510300-sh',etf_tickers:['510300.SH']}]}};page='subscriptions';chatDesk.draftContext=null");
 let current=plain(f.run('workspaceAgentContext()'));assert.equal(current.sector_id,undefined);assert.equal(current.etf_symbol,undefined);
 f.context.discoveryActiveMode=()=> 'etf';current=plain(f.run('workspaceAgentContext()'));assert.equal(current.etf_symbol,'510300.SH');
 f.context.discoveryActiveMode=()=> 'sources';f.run("chatDesk.draftContext={kind:'etf',id:'159995.SZ'}");
 current=plain(f.run('workspaceAgentContext()'));assert.equal(current.etf_symbol,'159995.SZ');assert.equal(current.sector_id,undefined);assert.equal(f.requests.length,0);
});

test('a running daily action subscribes once to its accepted job, updates only its receipt and preserves a later draft',async()=>{
 const job={job_id:'sector-online-one',status:'running',stage:'searching',sector_id:'semiconductor',message:'正在搜索'},result={handled:true,action:'sector_news_generate',status:'running',message:'日报任务已提交',job};
 const f=fixture(async()=>result);let observer,subscriptions=0;const card={dataset:{agentSectorJob:job.job_id},innerHTML:'旧进度'},other={dataset:{agentSectorJob:'different'},innerHTML:'保留其他卡片'};
 f.context.sectorNewsOnlineTrackJob=(value,callback)=>{subscriptions++;assert.equal(value.job_id,job.job_id);observer=callback;return ()=>{}};f.context.sectorNewsOnlineJobContent=entry=>`进度:${(entry.job||entry).status}`;f.context.document.querySelectorAll=()=>[card,other];
 await f.submit('搜索半导体ETF当日资讯并生成日报');assert.equal(subscriptions,1);assert.equal(f.run('chatDesk.running'),false);assert.equal(f.node('context-chat-input').value,'');f.input('下一条尚未发送的问题');
 observer({job:{...job,status:'completed',run_id:'sector-run-one',brief_id:'sector-brief-one'}});assert.equal(card.innerHTML,'进度:completed');assert.equal(other.innerHTML,'保留其他卡片');assert.equal(f.node('context-chat-input').value,'下一条尚未发送的问题');assert.equal(f.run('chatDesk.messages.at(-1).workspaceAction.job.status'),'completed');assert.equal(f.requests.length,1);
});

test('changing the chat topic unsubscribes its daily receipt without clearing a new draft or issuing another generation request',async()=>{
 const job={job_id:'sector-online-one',status:'running',sector_id:'semiconductor'},f=fixture(async()=>({handled:true,action:'sector_news_generate',status:'running',message:'已开始',job}));let observer,unsubscribed=0;
 f.context.sectorNewsOnlineTrackJob=(value,callback)=>{observer=callback;return ()=>{unsubscribed++}};f.context.sectorNewsOnlineJobContent=entry=>(entry.job||entry).status;await f.submit('生成半导体日报');f.node('chat-new-topic').onclick();f.input('新的问题');observer({job:{...job,status:'completed'}});
 assert.equal(unsubscribed,1);assert.equal(f.node('context-chat-input').value,'新的问题');assert.equal(f.requests.length,1);assert.equal(f.run('workspaceAgentDesk.lastNoteId'),null);
});

test('daily action completion and missing-configuration cards escape content without rendering secret or source bodies',()=>{
 const f=fixture();f.context.result={handled:true,action:'sector_news_generate',status:'completed',message:'完成',job:{job_id:'job-"unsafe',status:'completed',message:'<script>progress</script>',body:'DO-NOT-RENDER',private_config:'DO-NOT-RENDER'}};const html=f.run('workspaceAgentReceiptHtml(result)');assert.match(html,/data-sector-online-open="job-&quot;unsafe"/);assert.match(html,/&lt;script&gt;progress&lt;\/script&gt;/);assert.doesNotMatch(html,/<script>|DO-NOT-RENDER/);
 f.context.result={handled:true,action:'sector_news_generate',status:'needs_configuration',message:'需要在线搜索配置',env_path:'C:/<private>/.env.local',key:'SECRET-MUST-NOT-RENDER'};const missing=f.run('workspaceAgentReceiptHtml(result)');assert.match(missing,/C:\/\&lt;private&gt;\/\.env\.local/);assert.doesNotMatch(missing,/SECRET-MUST-NOT-RENDER|data-sector-online-open/);
});

test('a malformed accepted daily job never falls back to another paid model request',async()=>{
 const f=fixture(async()=>({handled:true,action:'sector_news_generate',status:'running',message:'请求已收到',job:{job_id:'bad'}}));f.context.sectorNewsOnlineTrackJob=()=>{throw Error('invalid')};await f.submit('生成日报');assert.equal(f.requests.length,1);assert.equal(f.requests[0].url,'/api/agent/act');assert.match(f.run('workspaceAgentReceiptHtml(chatDesk.messages.at(-1).workspaceAction)'),/没有自动重发生成请求/);assert.equal(f.run('chatDesk.running'),false);
});

test('a retained daily receipt says no new material rather than claiming a newly generated report',()=>{
 const f=fixture();f.context.result={handled:true,action:'sector_news_generate',status:'completed',job:{job_id:'kept-job',status:'completed',run_id:'sector-run-one',brief_id:'sector-brief-one',no_new_material:true,message:'本次未发现新增可用材料，原日报已保留'}};const html=f.run('workspaceAgentReceiptHtml(result)');assert.match(html,/检查完成，原日报已保留/);assert.match(html,/查看保留的日报/);assert.doesNotMatch(html,/日报已生成|查看已生成日报/);
 f.context.result.job.run_id=null;f.context.result.job.brief_id=null;f.context.result.job.message='本次没有可发布的当日材料，尚未生成日报；候选与缺失记录已保存。';const empty=f.run('workspaceAgentReceiptHtml(result)');assert.match(empty,/检查完成，暂无可发布资讯/);assert.doesNotMatch(empty,/原日报已保留|data-sector-online-open/);
});
test('Agent daily context sends the exact selected ETF identity without inheriting a semiconductor default',()=>{
 const f=fixture();f.run("globalThis.sectorNewsDesk={opened:true,sectorId:'etf-510300-sh',catalogue:{profiles:[{sector_id:'semiconductor',etf_tickers:['159995.SZ']},{sector_id:'etf-510300-sh',symbol:'510300.SH',etf_tickers:['510300.SH']}]}};page='subscriptions';chatDesk.draftContext=null");let context=plain(f.run('workspaceAgentContext()'));assert.equal(context.sector_id,'etf-510300-sh');assert.equal(context.etf_symbol,'510300.SH');
 f.run("chatDesk.draftContext={kind:'etf',id:'159995.SZ'}");context=plain(f.run('workspaceAgentContext()'));assert.equal(context.etf_symbol,'159995.SZ');assert.equal(context.sector_id,undefined,'do not pass contradictory selected-sector identity');
 f.run("page='knowledge';chatDesk.draftContext=null");context=plain(f.run('workspaceAgentContext()'));assert.equal(context.etf_symbol,undefined);assert.equal(context.sector_id,undefined);
});
