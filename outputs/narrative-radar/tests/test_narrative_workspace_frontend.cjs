const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const read=name=>fs.readFileSync(path.join(__dirname,'../frontend',name),'utf8');
const clone=x=>JSON.parse(JSON.stringify(x));
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const watchlist=[{symbol:'159995.SZ',name:'半导体ETF'},{symbol:'510300.SH',name:'沪深300ETF'},{symbol:'999999.SH',name:'无关联ETF'}];
function view(id='topic-one'){
  const publication={id:'source-pub',kind:'source_publication',at:'2026-10-13T19:00:00+08:00',label:'来源发表',evidence_id:'e-one'};
  const available={id:'source-avail',kind:'source_availability',at:'2026-10-14T08:00:00+08:00',label:'项目取得',evidence_id:'e-one'};
  const points=[{at:'2026-10-12T15:00:00+08:00',value:100,benchmark_value:100},{at:'2026-10-13T15:00:00+08:00',value:102,benchmark_value:101,provenance:{source:'已存行情提供方',source_as_of:'2026-10-13T18:00:00+08:00',bar_available_at:'2026-10-13T17:00:00+08:00'}}];
  return {watch:{id,title:id==='topic-one'?'第一条解释':'第二条解释',kind:'topic',revision:1,cause:'原因',effect:'结果',symbols:['159995.SZ'],term_groups:[],reason:'用户保存的观察机制'},scan:{id:'scan-one',definition_revision:1,evidence_cutoff:'2026-10-14T10:00:00+08:00'},evidence:[{id:'e-one',title:'可核对原文',url:'https://example.org/saved',published_at:publication.at,available_at:available.at,relation:'same_claim',match_passages:[{quote:'带有条件的解释原句',start:4,end:14}]}],timeline:{publication_events:[publication],availability_events:[available],archive_events:[{id:'saved-definition',kind:'watch_created',at:'2026-10-14T09:00:00+08:00',label:'建立观察'}]},spread:{publication_days:[],platform_documents:{}},graph:{nodes:[],edges:[]},etf_alignment:{symbol:'159995.SZ',modes:{daily:{points,events:[publication,available]},intraday:{points:[],events:[publication,available]}}},etf_links:[{symbol:'159995.SZ',reason:'用户保存的观察机制'}],observational_series:{publication_day_points:[{at:'2026-10-13T23:59:59+08:00',source_documents:2,reviewed_explanation_documents:1}]},association:{correlation:null,causal_effect:null,reason:'连续测量及ETF暴露待核'},gaps:['固定来源分母待补'],personal_seeds:[],model_calls:0};
}
function fixture(apiImpl){
  const events=new Map(),nodes=new Map(),calls=[],historyCalls=[];
  const location={hash:'#overview'};
  const c=vm.createContext({Date,JSON,Set,Map,page:'overview',esc,fmt:x=>Number.isFinite(Date.parse(x))?String(x):'未知',link:(u,l)=>`<a href="${esc(u)}">${esc(l)}</a>`,location,history:{pushState:(state,title,hash)=>{historyCalls.push(hash);location.hash=hash}},document:{addEventListener:(type,fn)=>{if(!events.has(type))events.set(type,[]);events.get(type).push(fn)},querySelectorAll:()=>[]},$:id=>nodes.get(id)||null,guarded:fn=>fn,notice(){},modal(){},narrativeNotesPanel:()=>'<section id="existing-notes-panel">既有随记保存与提取</section>',api:async(url,args)=>{calls.push({url,args:clone(args??{})});if(apiImpl)return apiImpl(url,args);if(url==='/api/tracking/list')return {items:[view().watch,view('topic-two').watch],watchlist};if(url==='/api/tracking/view')return view(args.id)},render:()=>{c.html=vm.runInContext('renderNarrativeTracking()',c)}});
  vm.runInContext("const etfDesk={selected:'510300.SH',state:{watchlist:"+JSON.stringify(watchlist)+"}};function selectedWatch(){return etfDesk.state.watchlist.find(w=>w.symbol===etfDesk.selected)}",c);
  vm.runInContext(read('etf-alignment.js'),c);
  vm.runInContext(read('narrative-tracking.js'),c);
  c.fixtureView=view();
  const run=code=>vm.runInContext(code,c);
  run("page='tracking';trackingDesk.items=[fixtureView.watch];trackingDesk.watchlist="+JSON.stringify(watchlist)+";trackingDesk.id=fixtureView.watch.id;trackingDesk.symbol='159995.SZ';trackingDesk.view=fixtureView");
  const target=(attribute,value)=>({dataset:{[attribute.replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]:value},closest(selector){return selector==='[data-'+attribute+']'?this:null}});
  return {c,run,calls,nodes,historyCalls,draw:()=>{c.render();return c.html},click:async(attribute,value='')=>{for(const fn of events.get('click')||[])await fn({target:target(attribute,value)})},toggle:(identity,open,isConnected=true)=>{for(const fn of events.get('toggle')||[])fn({target:{dataset:{trackingDisclosure:identity},open,isConnected}})}};
}

test('one long-lived detail has four accessible tabs and the actual shared ETF renderer',()=>{
  const f=fixture(),html=f.draw();
  assert.equal((html.match(/role="tab" /g)||[]).length,4);
  assert.match(html,/tracking-panel-overview" role="tabpanel"[^>]*>(?![\s\S]*$a)/);
  for(const tab of ['evidence','spread','notes'])assert.match(html,new RegExp('id="tracking-panel-'+tab+'"[^>]* hidden'));
  assert.equal((html.match(/class="surface aligned-desk"/g)||[]).length,1);
  assert.doesNotMatch(html,/data-study-watch|打开统一详情/);
  assert.match(html,/data-tracking-doc="e-one"/);
  assert.match(html,/id="existing-notes-panel"/);
  assert.match(html,/全部叙事共用/);
  assert.equal(f.calls.length,0);
});

test('personal material without a model candidate displays its own relation and never invents an explanation',()=>{
 const f=fixture();f.c.seed={id:'evidence-personal',note_id:'note-'+'a'.repeat(24),evidence_kind:'personal_material',candidate:null,relationship:'user_annotated_personal_relationship',personal_relationship_tag:'undetermined',personal_relationship_reason:'暂只保存背景，等待更多材料。',quote_kind:'saved_text_exact',origin_definition_revision:2,match_passages:[{quote:'原文片段保持原样'}],source:{title:'保存的来源'},available_at:'2026-10-18T20:00:00+08:00'};
 const html=f.run('trackingPersonalSeed({personal_seed:seed})');
 assert.match(html,/补充的个人材料/);assert.match(html,/关系待定/);assert.match(html,/本次按个人材料加入/);assert.match(html,/原文片段保持原样/);assert.match(html,/data-chat-open-note=/);
 assert.doesNotMatch(html,/谁的解释|AI提取与用户确认保存/);
});

test('reviewed personal evidence separates the relation tag, author stance and original definition version',()=>{
 const f=fixture();f.c.seed={id:'evidence-personal',note_id:'note-'+'a'.repeat(24),candidate:{condition:'扩张情景',horizon:'未来几年',stance:'reported',attribution:'原文中的说话人'},candidate_review:{revision:3,reason:'保留条件和期限'},relationship:'user_annotated_personal_relationship',personal_relationship_tag:'conditional',personal_relationship_reason:'附条件解释',relation:'origin_for_previous_definition',quote_kind:'saved_text_exact',origin_definition_revision:1,match_passages:[],source:{title:'保存来源'}};
 const html=f.run('trackingPersonalSeed({personal_seed:seed})');
 assert.match(html,/附条件讨论/);assert.match(html,/报道 \/ 转述/);assert.match(html,/本机复核 v3/);assert.match(html,/保留原关联版本/);assert.match(html,/未来几年/);
});

test('a default price background is hidden when the narrative has no saved ETF association',()=>{
  const f=fixture();f.run('fixtureView.watch.symbols=[];fixtureView.etf_links=[]');const html=f.draw();
  assert.doesNotMatch(html,/class="surface aligned-desk"|id="tracking-etf"/);
  assert.match(html,/尚未保存ETF观察假说/);assert.match(html,/选择ETF，保存观察假说/);
  f.run("fixtureView.watch.kind='registered'");assert.match(f.draw(),/data-tracking-etf-open/);
  assert.equal(f.calls.length,0);
});

test('the ETF selector admits saved hypotheses only and preserves the independent ETF selection',()=>{
  const f=fixture(),before=f.run('JSON.stringify(fixtureView)'),html=f.draw();
  const selector=html.match(/<select id="tracking-etf">([\s\S]*?)<\/select>/)[1];
  assert.match(selector,/159995.SZ/);assert.doesNotMatch(selector,/510300.SH|999999.SH/);
  assert.match(html,/<span class="legend-price">半导体ETF<\/span>/);
  assert.equal(f.run('etfDesk.selected'),'510300.SH');assert.equal(f.run('JSON.stringify(fixtureView)'),before);
});

test('the adapter retains exact source clocks, archive receipts and observed counts without computing estimates',()=>{
  const f=fixture(),r=clone(f.run('trackingAlignedResearch(fixtureView)'));
  assert.equal(r.alignment.modes.daily.events.find(e=>e.id==='source-pub').at,'2026-10-13T19:00:00+08:00');
  assert.equal(r.alignment.modes.daily.events.find(e=>e.id==='source-avail').time_basis,'project_actual_availability');
  assert.equal(r.alignment.modes.daily.events.find(e=>e.id==='source-pub').quote,'带有条件的解释原句');
  assert.ok(r.alignment.modes.daily.events.some(e=>e.id==='saved-definition'));
  assert.deepEqual(r.alignment.metrics.map(m=>m.points.map(p=>p.value)),[[2],[1]]);
  assert.equal(r.alignment.modes.intraday.points.length,0);
  const html=f.draw();assert.match(html,/已存行情提供方/);assert.match(html,/2026-10-13T17:00:00\+08:00/);assert.match(html,/个人随记不进入来源计数/);assert.match(html,/当前相关系数与滞后相关尚未输出/);
});

test('opening a narrative synchronizes page, history, selected watch and loaded detail',async()=>{
  const f=fixture();f.run("page='etfs'");await f.run("openNarrativeWorkspace('topic-two')");
  assert.equal(f.run('page'),'tracking');assert.equal(f.run('trackingDesk.id'),'topic-two');assert.equal(f.run('trackingDesk.view.watch.id'),'topic-two');
  assert.equal(f.c.location.hash,'#tracking/topic-two');assert.deepEqual(f.historyCalls,['#tracking/topic-two']);
  assert.ok(f.calls.every(c=>c.url.startsWith('/api/tracking/')));
});

test('back and forward hashes suppress the previous right-hand detail and previous errors before loading',()=>{
  const f=fixture();f.run("trackingDesk.error='旧档案读取失败'");f.c.location.hash='#tracking/topic-two';const html=f.draw();
  assert.match(html,/正在读取这条叙事与原文记录/);assert.doesNotMatch(html,/<h2>第一条解释<\/h2>|旧档案读取失败|class="surface aligned-desk"/);
});

test('a late success or failure from an old watch cannot replace the chosen narrative',async()=>{
  let rejectOld;const old=new Promise((resolve,reject)=>{rejectOld=reject});
  const f=fixture(async(url,args)=>url==='/api/tracking/list'?{items:[view().watch,view('topic-two').watch],watchlist}:args.id==='topic-one'?old:view('topic-two'));
  const pending=f.run("openNarrativeWorkspace('topic-one')");await new Promise(resolve=>setImmediate(resolve));await f.run("openNarrativeWorkspace('topic-two')");rejectOld(Error('旧请求失败'));await pending;
  assert.equal(f.run('trackingDesk.view.watch.id'),'topic-two');assert.equal(f.run('trackingDesk.error'),null);assert.doesNotMatch(f.draw(),/旧请求失败/);
});

test('missing watch ids and mismatched response identities never fall back to a different complete dossier',async()=>{
  const missing=fixture();await assert.rejects(missing.run("openNarrativeWorkspace('missing')"),/当前不在本机列表/);assert.equal(missing.run('trackingDesk.id'),'missing');assert.equal(missing.run('trackingDesk.view'),null);
  const mismatch=fixture(async(url,args)=>url==='/api/tracking/list'?{items:[view('topic-two').watch],watchlist}:view('topic-one'));
  await assert.rejects(mismatch.run("openNarrativeWorkspace('topic-two')"),/返回的叙事与当前选择不一致/);assert.equal(mismatch.run('trackingDesk.view'),null);
});

test('an explicit return to the list stays unselected through a refresh',async()=>{
  const f=fixture();await f.click('tracking-list');assert.equal(f.run('trackingDesk.id'),null);assert.equal(f.c.location.hash,'#tracking');await f.run('loadNarrativeTracking()');
  assert.equal(f.run('trackingDesk.id'),null);assert.equal(f.run('trackingDesk.view'),null);assert.equal(f.calls.filter(c=>c.url==='/api/tracking/view').length,0);
});

test('switching panels retains manual observation and review drafts and does not call an API',async()=>{
  const f=fixture();f.run("trackingDesk.draft={title:'手写观察草稿'};trackingDesk.reviewDraft={reason:'手写复核理由'}");await f.click('tracking-tab','notes');
  assert.equal(f.run('trackingDesk.tab'),'notes');assert.equal(f.run('trackingDesk.draft.title'),'手写观察草稿');assert.equal(f.run('trackingDesk.reviewDraft.reason'),'手写复核理由');assert.equal(f.calls.length,0);
});

test('the same alignment adapter accepts an independent ETF workspace without borrowing tracking selection',()=>{
  const f=fixture();f.run("trackingDesk.symbol='510300.SH';trackingDesk.watchlist=[]");
  const adapted=f.run("trackingAlignedResearch(fixtureView,{symbol:'159995.SZ',watchlist:"+JSON.stringify(watchlist)+"})");
  assert.equal(adapted.symbol,'159995.SZ');assert.equal(f.run('trackingDesk.symbol'),'510300.SH');assert.equal(f.run('trackingDesk.watchlist.length'),0);
});

test('the unassociated registered record opens ETF relationship editing without claiming the default price context is linked',async()=>{
  const f=fixture();f.run("fixtureView.watch.kind='registered';fixtureView.watch.symbols=[];fixtureView.etf_links=[];globalThis.openETFWorkspace=async(symbol,id)=>{globalThis.openedETF={symbol,id}};");
  const html=f.draw();assert.doesNotMatch(html,/class="surface aligned-desk"|id="tracking-etf"|用户保存的观察机制/);assert.match(html,/尚未保存ETF观察关系/);
  await f.click('tracking-etf-open');assert.deepEqual(clone(f.run('openedETF')),{symbol:'159995.SZ',id:'topic-one'});assert.equal(f.calls.length,0);
});

test('a saved scan finishing after navigation does not reopen its old narrative',async()=>{
  let finishScan;const pending=new Promise(resolve=>{finishScan=resolve});
  const f=fixture(async(url,args)=>url==='/api/tracking/scan'?pending:url==='/api/tracking/list'?{items:[view().watch,view('topic-two').watch],watchlist}:view(args.id));
  const scan=f.click('tracking-scan');await new Promise(resolve=>setImmediate(resolve));await f.run("openNarrativeWorkspace('topic-two')");finishScan({saved:true});await scan;
  assert.equal(f.run('trackingDesk.id'),'topic-two');assert.equal(f.run('trackingDesk.view.watch.id'),'topic-two');assert.equal(f.c.location.hash,'#tracking/topic-two');
  assert.equal(f.calls.filter(c=>c.url==='/api/tracking/view'&&c.args.id==='topic-one').length,0);
});

test('a late observation save preserves a newer manual draft and does not close its modal or change the chosen narrative',async()=>{
  let finishSave;const pending=new Promise(resolve=>{finishSave=resolve});
  const f=fixture(async(url,args)=>url==='/api/tracking/update'?pending:url==='/api/tracking/list'?{items:[view().watch,view('topic-two').watch],watchlist}:view(args.id));
  const form={};let closes=0;f.nodes.set('tracking-watch-form',form);f.nodes.set('dialog',{close(){closes++}});
  for(const [key,value]of Object.entries({title:'原观察',proposition:'原命题',cause:'原因',effect:'结果',terms:'AI\n工作',reason:'原机制'}))f.nodes.set('tracking-'+key,{value});
  f.run('trackingOpenForm(fixtureView.watch)');const saving=form.onsubmit({preventDefault(){}});await new Promise(resolve=>setImmediate(resolve));
  await f.run("openNarrativeWorkspace('topic-two')");f.nodes.set('tracking-watch-form',{});f.run("trackingDesk.draft={title:'新写到一半的草稿'}");finishSave({watch:{id:'topic-one'}});await saving;
  assert.equal(f.run('trackingDesk.draft.title'),'新写到一半的草稿');assert.equal(closes,0);assert.equal(f.run('trackingDesk.id'),'topic-two');assert.equal(f.c.location.hash,'#tracking/topic-two');
});

test('opening from ETF preserves its saved association and falls back when the requested symbol is unassociated',async()=>{
  const response=(id,symbol)=>{const v=view(id);v.watch.symbols=['159995.SZ','510300.SH'];v.etf_links=[{symbol:'159995.SZ',reason:'已存半导体观察'},{symbol:'510300.SH',reason:'已存宽基观察'}];v.etf_alignment.symbol=symbol||'159995.SZ';return v};
  const f=fixture(async(url,args)=>url==='/api/tracking/list'?{items:[response('topic-one').watch,response('topic-two').watch],watchlist}:response(args.id,args.symbol));
  f.run("page='etfs'");await f.run("openNarrativeWorkspace('topic-two',{tab:'overview',symbol:'510300.SH'})");
  assert.equal(f.run('trackingDesk.symbol'),'510300.SH');assert.equal(f.run('trackingDesk.view.etf_alignment.symbol'),'510300.SH');assert.equal(f.run('trackingDesk.tab'),'overview');assert.equal(f.calls.filter(c=>c.url==='/api/tracking/view').at(-1).args.symbol,'510300.SH');
  await f.run("openNarrativeWorkspace('topic-one',{symbol:'999999.SH'})");
  assert.equal(f.run('trackingDesk.symbol'),'159995.SZ');assert.equal(f.calls.filter(c=>c.url==='/api/tracking/view').at(-1).args.symbol,'159995.SZ');
});

test('linked personal and registered overviews explicitly return to the same selected ETF and registered audit keeps the real id',async()=>{
  const f=fixture();f.run("fixtureView.watch.symbols=['159995.SZ','510300.SH'];fixtureView.etf_links.push({symbol:'510300.SH',reason:'已存宽基观察'});trackingDesk.symbol='510300.SH';fixtureView.etf_alignment.symbol='510300.SH';globalThis.openETFWorkspace=async(symbol,id)=>{globalThis.openedETF={symbol,id}}");
  assert.match(f.draw(),/<button data-tracking-etf-open>在我的ETF查看 →<\/button>/);await f.click('tracking-etf-open');assert.deepEqual(clone(f.run('openedETF')),{symbol:'510300.SH',id:'topic-one'});
  f.run("fixtureView.watch.kind='registered'");const html=f.draw();assert.match(html,/data-record-audit="topic-one"/);assert.doesNotMatch(html,/data-record-audit="\$\{/);assert.match(html,/<button data-tracking-etf-open>在我的ETF查看 →<\/button>/);
  await f.click('tracking-etf-open');assert.deepEqual(clone(f.run('openedETF')),{symbol:'510300.SH',id:'topic-one'});assert.equal(f.calls.length,0);
});

test('overview leads with exact source and clocks while maintenance remains accessible on demand',()=>{
  const f=fixture(),before=f.run('JSON.stringify(fixtureView)'),html=f.draw();
  assert.ok(html.indexOf('tracking-current-state')<html.indexOf('class="surface aligned-desk"'));
  assert.match(html,/data-tracking-disclosure="topic-one\/setup"\s*><summary>观察设定、材料范围与维护/);
  assert.match(html,/data-tracking-edit/);assert.match(html,/data-tracking-scan/);
  const snapshot=f.run('trackingWorkspaceSnapshot(fixtureView)');
  assert.match(snapshot,/带有条件的解释原句/);assert.match(snapshot,/2026-10-13T19:00:00\+08:00/);assert.match(snapshot,/2026-10-14T08:00:00\+08:00/);assert.match(snapshot,/2026-10-14T10:00:00\+08:00/);
  assert.match(snapshot,/连续指标仍需固定采集范围/);assert.equal(f.run('JSON.stringify(fixtureView)'),before);assert.equal(f.calls.length,0);
});

test('explicit disclosure choices persist per narrative through tab refresh and detached toggles are ignored',async()=>{
  const f=fixture();f.toggle('topic-one/methods',true);await f.click('tracking-tab','spread');await f.click('tracking-tab','overview');
  assert.match(f.draw(),/data-tracking-disclosure="topic-one\/methods" open/);
  f.toggle('topic-one/methods',false,false);assert.match(f.draw(),/data-tracking-disclosure="topic-one\/methods" open/);
  f.toggle('topic-one/methods',false);assert.doesNotMatch(f.draw(),/data-tracking-disclosure="topic-one\/methods" open/);
  f.toggle('topic-two/methods',true);assert.doesNotMatch(f.draw(),/data-tracking-disclosure="topic-one\/methods" open/);assert.equal(f.calls.length,0);
});

test('active daily collection and unsaved daily review cannot disappear inside a collapsed workflow',()=>{
  const f=fixture();f.run("fixtureView.watch.id=trackingAILabor.watchId;trackingDesk.id=trackingAILabor.watchId;trackingAILabor.view={watch_id:trackingAILabor.watchId,baseline:{},coverage:{},daily:{points:[],point_count:0,runs:[]}};trackingAILabor.job={status:'running'}");
  let html=f.draw();assert.match(html,/data-tracking-disclosure="[^\"]+\/sample-workflow" open/);
  f.run("trackingAILabor.job=null;trackingDailyReview.runId='unsaved-run';trackingDailyReview.drafts.set(trackingAILabor.watchId+'/unsaved-run/doc',{dirty:true,reason:'保留的判断'})");
  html=f.draw();assert.match(html,/data-tracking-disclosure="[^\"]+\/sample-workflow" open/);assert.equal(f.run("trackingDailyReview.drafts.get(trackingAILabor.watchId+'/unsaved-run/doc').reason"),'保留的判断');
  f.run("trackingDailyReview.runId='another-run'");assert.match(f.draw(),/data-tracking-disclosure="[^\"]+\/sample-workflow" open/);
  assert.equal(f.calls.length,0);
});

test('global notes inbox is folded until requested but an open note or pending extraction remains visible',()=>{
  const f=fixture();assert.doesNotMatch(f.draw(),/data-tracking-disclosure="topic-one\/notes-inbox" open/);
  f.run("globalThis.narrativeNotesDesk={activeDraft:null,details:new Map(),jobs:new Map([['note-one',{job_id:'pending-extraction',done:false,running:false}]])}");
  const html=f.draw();assert.match(html,/data-tracking-disclosure="topic-one\/notes-inbox" open/);assert.match(html,/id="existing-notes-panel"/);assert.equal(f.calls.length,0);
});
