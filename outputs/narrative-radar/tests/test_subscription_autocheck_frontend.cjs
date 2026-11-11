'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createSubscriptionAutoChecker,autocheckHtml,sourceStatus,INTERVAL_MS}=require('../frontend/subscription-autocheck.js');
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b});return {promise,resolve,reject}};
const flush=async()=>{for(let i=0;i<40;i++)await Promise.resolve()};
const source=(id='s1',extra={})=>({source_id:id,name:'本地测试RSS',active:true,eligible:true,mode:'remote_https',due:true,inflight:false,blocked:false,...extra});
function fixture({rows=[source()],request,visible=true,enabled=true}={}){
 const calls=[],timers=new Map(),states=[],projections=[];let counter=0;
 const options={visible,enabled,now:()=>Date.parse('2026-10-15T13:00:00Z'),schedule:(fn,ms)=>{const id=++counter;timers.set(id,{fn,ms});return id},cancel:id=>timers.delete(id),onState:value=>states.push(value),onProjection:async value=>projections.push(value),request:async(...args)=>{calls.push(args);if(request)return request(...args);if(args[0].endsWith('auto-status'))return {sources:rows};return {checked:true,status:'checked',report:{update_counts:{new_publication:0}}}}};
 const checker=createSubscriptionAutoChecker(options);return {checker,calls,timers,states,projections,async tick(){const [id,timer]=[...timers][0]||[];assert.ok(timer,'a visible timer is scheduled');timers.delete(id);timer.fn();await flush()}};
}
test('visible page checks once on startup, then schedules five-minute cycles without render hooks',async()=>{
 const f=fixture();f.checker.start();f.checker.start();await flush();assert.deepEqual(f.calls.map(c=>c[0]),['/api/subscriptions/auto-status','/api/subscriptions/auto-check']);assert.equal(f.projections.length,1);assert.equal(f.timers.size,1);assert.equal([...f.timers.values()][0].ms,INTERVAL_MS);assert.equal(f.checker.snapshot().lastSummary.new_publications,0);
 await f.tick();assert.equal(f.calls.length,4);assert.equal(f.timers.size,1);
});
test('only server-due, active, eligible, remote HTTPS sources are checked',async()=>{
 const rows=[source('yes'),source('not-due',{due:false}),source('clock',{due:false,next_check_at:'2000-01-01T00:00Z'}),source('paused',{active:false}),source('unsupported',{eligible:false}),source('xml',{mode:'xml_import_only'}),source('werss',{mode:'werss_service'}),source('blocked',{blocked:true}),source('flight',{inflight:true}),source('alias-flight',{in_flight:true}),source('retry',{requires_manual_retry:true})];
 const f=fixture({rows});f.checker.start();await flush();assert.deepEqual(f.calls.filter(c=>c[0].endsWith('auto-check')).map(c=>c[1].source_id),['yes']);
});
test('one source request at a time, including reentrant explicit wake',async()=>{
 const first=deferred(),f=fixture({rows:[source('a'),source('b')],request:async(path,args)=>path.endsWith('auto-status')?{sources:[source('a'),source('b')]}:args.source_id==='a'?first.promise:{checked:true,status:'checked',report:{update_counts:{new_publication:1}}}});
 f.checker.start();await flush();assert.equal(f.calls.length,2);f.checker.start();assert.equal(f.calls.length,2);first.resolve({checked:true,status:'checked',report:{update_counts:{new_publication:2}}});await flush();assert.deepEqual(f.calls.filter(c=>c[0].endsWith('auto-check')).map(c=>c[1].source_id),['a','b']);assert.equal(f.checker.snapshot().lastSummary.new_publications,3);
});
test('hidden startup has no requests; visibility resumes immediately using fresh server state',async()=>{
 const f=fixture({visible:false});f.checker.start();await flush();assert.equal(f.calls.length,0);assert.equal(f.timers.size,0);f.checker.setVisible(true);await flush();assert.equal(f.calls.length,2);f.checker.setVisible(false);assert.equal(f.timers.size,0);f.checker.setVisible(true);await flush();assert.equal(f.calls.length,4);
});
test('hiding during the state read aborts and late results cannot start a source read',async()=>{
 const late=deferred(),f=fixture({request:()=>late.promise});f.checker.start();await flush();assert.equal(f.calls.length,1);const signal=f.calls[0][2];f.checker.setVisible(false);assert.equal(signal.aborted,true);late.resolve({sources:[source()]});await flush();assert.equal(f.calls.length,1);assert.equal(f.projections.length,0);assert.equal(f.timers.size,0);
});
test('hiding during a source read prevents later source requests and DOM projection',async()=>{
 const late=deferred(),f=fixture({rows:[source('a'),source('b')],request:path=>path.endsWith('auto-status')?Promise.resolve({sources:[source('a'),source('b')]}):late.promise});f.checker.start();await flush();f.checker.setVisible(false);late.resolve({checked:true,status:'checked',report:{update_counts:{new_publication:1}}});await flush();assert.equal(f.calls.length,2);assert.equal(f.projections.length,0);assert.equal(f.checker.snapshot().lastRunAt,null);
});
test('hide then resume before an old source finishes waits for old turn and rechecks due state',async()=>{
 const late=deferred();let reads=0;const f=fixture({request:path=>path.endsWith('auto-status')?Promise.resolve({sources:reads++?[source('s1',{due:false})]:[source()]}):late.promise});f.checker.start();await flush();f.checker.setVisible(false);f.checker.setVisible(true);late.resolve({checked:true,status:'checked'});await flush();assert.equal(f.calls.filter(c=>c[0].endsWith('auto-status')).length,2);assert.equal(f.calls.filter(c=>c[0].endsWith('auto-check')).length,1);assert.equal(f.projections.length,1);
});
test('pause removes timers and resumes on demand; paused preference startup is quiet',async()=>{
 const f=fixture({enabled:false});f.checker.start();await flush();assert.equal(f.calls.length,0);f.checker.setEnabled(true);await flush();assert.equal(f.calls.length,2);f.checker.setEnabled(false);assert.equal(f.timers.size,0);f.checker.setVisible(false);f.checker.setVisible(true);await flush();assert.equal(f.calls.length,2);
});
test('close blocks pending and future lifecycle work',async()=>{
 const late=deferred(),f=fixture({request:()=>late.promise});f.checker.start();f.checker.close();late.resolve({sources:[source()]});await flush();f.checker.start();f.checker.wake();f.checker.setVisible(true);f.checker.setEnabled(true);await flush();assert.equal(f.calls.length,1);assert.equal(f.projections.length,0);assert.equal(f.timers.size,0);
});
test('local API authorization errors stop automatic retries until user restarts',async()=>{
 const f=fixture({request:async()=>{const error=Error('会话失效，请刷新页面');error.status=403;throw error}});f.checker.start();await flush();assert.equal(f.checker.snapshot().halted,true);assert.equal(f.timers.size,0);f.checker.setVisible(false);f.checker.setVisible(true);f.checker.wake();await flush();assert.equal(f.calls.length,1);f.checker.setEnabled(false);f.checker.setEnabled(true);await flush();assert.equal(f.calls.length,2);
});
test('transient API failure preserves unknown counts and schedules one later retry',async()=>{
 const f=fixture({request:async()=>{throw Error('暂时无法连接')}});f.checker.start();await flush();assert.equal(f.checker.snapshot().lastSummary.new_publications,null);assert.equal(f.timers.size,1);assert.match(autocheckHtml(f.checker.snapshot()),/新增与覆盖未知/);assert.doesNotMatch(autocheckHtml(f.checker.snapshot()),/本次新增更新 0 条/);
});
test('a refusal blocks that source while other due sources can finish',async()=>{
 const f=fixture({rows:[source('a'),source('b')],request:async(path,args)=>path.endsWith('auto-status')?{sources:[source('a'),source('b')]}:args.source_id==='a'?{checked:true,status:'blocked',blocked:true,block_reason:'订阅服务拒绝访问',requires_manual_retry:true}:{checked:true,status:'checked',report:{update_counts:{new_publication:0}}}});f.checker.start();await flush();const html=autocheckHtml(f.checker.snapshot());assert.equal(f.calls.length,3);assert.match(html,/手动重试/);assert.match(html,/覆盖未知/);assert.doesNotMatch(html,/本次新增更新 0 条/);
});
test('cooldown or another-tab locks still trigger local projection without reporting zero new publications',async()=>{
 const f=fixture({request:async(path)=>path.endsWith('auto-status')?{sources:[source()]}:{checked:false,status:'cooldown'}});f.checker.start();await flush();assert.equal(f.projections.length,1);assert.match(autocheckHtml(f.checker.snapshot()),/没有到期的信源/);assert.doesNotMatch(autocheckHtml(f.checker.snapshot()),/本次新增更新 0 条/);
});
test('zero newly published items is distinct from historical imported or revised counts',async()=>{
 const f=fixture({request:async path=>path.endsWith('auto-status')?{sources:[source()]}:{checked:true,status:'checked',report:{update_counts:{new_publication:0,baseline_history:1000,historical_backfill:7,revised_existing_item:9}}}});f.checker.start();await flush();const html=autocheckHtml(f.checker.snapshot());assert.match(html,/本次新增更新 0 条/);assert.doesNotMatch(html,/本次新增更新 (1000|7|9) 条/);assert.match(html,/已有更新继续保留/);
});
test('read-only inspect refreshes pause or refusal information without doing a source read',async()=>{
 const f=fixture({enabled:false});await f.checker.inspect();assert.deepEqual(f.calls.map(c=>c[0]),['/api/subscriptions/auto-status']);assert.equal(f.timers.size,0);assert.equal(f.checker.snapshot().lastState.sources.length,1);
});
test('XML and WeRSS explain manual handling; safe UI escapes source names and error text',()=>{
 assert.match(sourceStatus(source('file',{mode:'xml_import_only'})),/导入新RSS文件/);assert.match(sourceStatus(source('local',{mode:'werss_service',skip_reason:'公众号本机服务需手动读取'})),/本机服务需手动读取/);
 const html=autocheckHtml({enabled:true,visible:true,running:false,lastState:{sources:[source('safe',{name:'<img src=x onerror=alert(1)>',blocked:true,block_reason:'<script>oops</script>'})]},error:'<script>bad</script>'});assert.doesNotMatch(html,/<img|<script>/);assert.match(html,/&lt;img/);assert.match(html,/&lt;script/);
});
test('actual browser adapter avoids global refresh and reader replacement',()=>{
 const file=fs.readFileSync(path.join(__dirname,'../frontend/subscription-autocheck.js'),'utf8');assert.doesNotMatch(file,/\brefresh\s*\(/);assert.doesNotMatch(file,/loadSubscriptionSource\s*\(/);assert.doesNotMatch(file,/updateSubscriptionLibrary\s*\(/);assert.doesNotMatch(file,/subscription-reading['"]\)\.innerHTML/);assert.doesNotMatch(file,/\.play\s*\(/);new vm.Script(file);
 const html=fs.readFileSync(path.join(__dirname,'../frontend/radar.html'),'utf8');assert.match(html,/subscription-autocheck\.js/);assert.match(html,/subscription-autocheck\.css/);
});
test('manual retry summary handles shared-lock and paused responses honestly',()=>{
 const context=vm.createContext({document:{addEventListener(){}},guarded:fn=>fn,Map});vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/subscription-library.js'),'utf8'),context);context.receipt={status:'in_flight',checked:false};assert.match(vm.runInContext('subscriptionReadSummary(receipt)',context),/正在检查/);context.receipt={status:'paused',checked:false};assert.match(vm.runInContext('subscriptionReadSummary(receipt)',context),/已暂停/);
});

// Execute the shipped browser adapter against a minimal DOM surface. Requests
// return local fixtures; no browser, source network, DB or audio is touched.
function browserFixture({modal=false,selection='',focused=false,sourceResponse=null}={}){
 const calls=[],docEvents=new Map(),winEvents=new Map(),nodes=new Map(),timers=new Map();let tid=0,selected=selection;
 const element=(name)=>({name,id:name,innerHTML:'',scrollTop:17,dataset:{},value:'',writes:0,isConnected:true,querySelector(selector){if(selector==='.subscription-episodes')return this.episodes||null;return null},querySelectorAll(){return []},matches(){return false},setAttribute(){},contains(){return false},remove(){nodes.delete(this.id)},focus(){},before(node){nodes.set(node.id,node)}});
 for(const id of ['subscription-source-rail','subscription-library','subscription-reading','dialog','context-chat-input','personal-question'])nodes.set(id,element(id));
 const library=nodes.get('subscription-library');library.episodes=element('episodes');library.episodes.scrollTop=44;
 for(const node of nodes.values()){let html='';Object.defineProperty(node,'innerHTML',{get(){return html},set(v){html=v;node.writes++}})}
 nodes.get('subscription-reading').innerHTML='用户正在阅读的旧版本';nodes.get('dialog').open=modal;nodes.get('context-chat-input').value='手写聊天草稿';nodes.get('personal-question').value='手写简报问题';
 const workspace=element('workspace'),ordinary=element('body'),input=element('input');input.matches=s=>s.includes('input');
 const reader={entry:{id:'item-old',version_id:'v-old'}},desk={id:'s1',serial:3,articleSerial:6,loading:false,readerLoading:false,reader,value:{source:{source_id:'s1'},total_items:1,items:[{item_id:'item-old'}]}};
 const document={hidden:false,readyState:'loading',activeElement:focused?input:ordinary,getElementById:id=>nodes.get(id)||null,querySelector:s=>s==='.subscription-workspace'?workspace:null,createElement:()=>element('new'),addEventListener:(name,fn)=>{if(!docEvents.has(name))docEvents.set(name,[]);docEvents.get(name).push(fn)}};
 const window={getSelection:()=>({toString:()=>selected}),addEventListener:(name,fn)=>{if(!winEvents.has(name))winEvents.set(name,[]);winEvents.get(name).push(fn)}};
 const nextSource={source:{source_id:'s1',name:'test'},total_items:2,items:[{item_id:'item-new'},{item_id:'item-old'}]};
 const context=vm.createContext({window,document,AbortController,queueMicrotask,Date,Map,Set,JSON,Number,String,Promise,token:'local-test-token',localStorage:{getItem:()=>null,setItem(){}},page:'subscriptions',sourceDesk:desk,feeds:[],homeFeed:{items:[]},headDesk:{key:null},subscriptionSourceRail:()=>'<p>updated source rail</p>',subscriptionLibraryHtml:()=>'<p>new list with preserved reader selection</p>',setTimeout:(fn,ms)=>{const id=++tid;timers.set(id,{fn,ms});return id},clearTimeout:id=>timers.delete(id),fetch:async(url,options)=>{
  calls.push({url,options});if(url==='/api/subscriptions/source'&&sourceResponse)return {ok:true,status:200,json:()=>sourceResponse.promise};
  const value=url.endsWith('auto-status')?{sources:[source('s1',{due:false})]}:url==='/api/subscriptions'?{sources:[{source_id:'s1',name:'test'}]}:url==='/api/headlines/list'?{items:[{id:'item-new',kind:'subscription',version_id:'v-new'}]}:nextSource;
  return {ok:true,status:200,json:async()=>value};
 }});
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/subscription-autocheck.js'),'utf8'),context);
 return {context,document,window,nodes,calls,desk,reader,library,ordinary,input,nextSource,timers,
  emitDoc(name){for(const fn of docEvents.get(name)||[])fn({target:nodes.get('dialog')})},emitWin(name){for(const fn of winEvents.get(name)||[])fn({})},setSelection(value){selected=value},async start(){this.emitDoc('DOMContentLoaded');await flush()}};
}
test('browser projection updates source and library while retaining reader, drafts, playback and global page',async()=>{
 const f=browserFixture();await f.start();assert.equal(f.desk.value.total_items,2);assert.equal(f.desk.reader,f.reader);assert.equal(f.nodes.get('subscription-reading').innerHTML,'用户正在阅读的旧版本');assert.equal(f.nodes.get('subscription-reading').writes,1);assert.equal(f.nodes.get('context-chat-input').value,'手写聊天草稿');assert.equal(f.nodes.get('personal-question').value,'手写简报问题');assert.equal(f.context.page,'subscriptions');assert.equal(f.library.episodes.scrollTop,44);assert.equal(f.calls.filter(c=>c.url.endsWith('auto-check')).length,0);assert.equal(f.calls.filter(c=>c.url.includes('brief')||c.url.includes('audio')||c.url.includes('knowledge')).length,0);
});
for(const blocker of ['modal','selection','focused'])test('browser defers DOM while '+blocker+' is active, then applies one pending projection',async()=>{
 const f=browserFixture({[blocker]:blocker==='selection'?'正在摘录的文字':true});await f.start();assert.equal(f.desk.value.total_items,1);assert.equal(f.nodes.get('subscription-source-rail').writes,0);assert.equal(f.library.writes,0);
 if(blocker==='modal'){f.nodes.get('dialog').open=false;f.emitDoc('close')}
 if(blocker==='selection'){f.setSelection('');f.emitDoc('selectionchange')}
 if(blocker==='focused'){f.document.activeElement=f.ordinary;f.emitDoc('focusout')}
 await flush();assert.equal(f.desk.value.total_items,2);assert.equal(f.library.writes,1);assert.equal(f.desk.reader,f.reader);f.emitDoc('selectionchange');await flush();assert.equal(f.library.writes,1);
});
test('late source projection cannot overwrite a newly selected source or reading version',async()=>{
 const late=deferred(),f=browserFixture({sourceResponse:late});await f.start();f.desk.id='s2';f.desk.serial++;f.desk.articleSerial++;const second={entry:{id:'second',version_id:'second-v'}};f.desk.reader=second;f.desk.value={source:{source_id:'s2'},total_items:9,items:[]};late.resolve(f.nextSource);await flush();assert.equal(f.desk.id,'s2');assert.equal(f.desk.value.total_items,9);assert.equal(f.desk.reader,second);assert.equal(f.library.writes,0);
});
test('a hidden late local projection cannot update the DOM or issue another request',async()=>{
 const late=deferred(),f=browserFixture({sourceResponse:late});await f.start();f.document.hidden=true;f.emitDoc('visibilitychange');const count=f.calls.length;late.resolve(f.nextSource);await flush();assert.equal(f.desk.value.total_items,1);assert.equal(f.library.writes,0);assert.equal(f.calls.length,count);assert.equal(f.timers.size,0);
});
