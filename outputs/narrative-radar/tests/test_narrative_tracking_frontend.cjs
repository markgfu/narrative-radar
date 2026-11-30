const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const alignment=fs.readFileSync(path.join(__dirname,'../frontend/etf-alignment.js'),'utf8');
const studySource=fs.readFileSync(path.join(__dirname,'../frontend/narrative-study.js'),'utf8');
const source=fs.readFileSync(path.join(__dirname,'../frontend/narrative-tracking.js'),'utf8');
const clone=x=>JSON.parse(JSON.stringify(x));
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function view(id='topic-one',symbol='159995.SZ'){
  const pub={id:'pub-1',kind:'source_publication',at:'2026-10-13T23:58:25+08:00',evidence_id:'e1',label:'测试发表',quote:'AI替代工作只是待验证的主张。'};
  const avail={id:'avail-1',kind:'source_availability',at:'2026-10-14T01:28:17+08:00',evidence_id:'e1',label:'项目取得'};
  return {watch:{id,kind:'topic',title:'AI会替代人类工作',proposition:'AI的采用是否替代工作，条件待核。',term_groups:[['AI','人工智能'],['就业','岗位']],cause:'采用AI',effect:'部分工作被替代',revision:1,symbols:[symbol],reason:'待验证的业务机制'},scan:{id:'scan-one',watch_revision:1,created_at:'2026-10-14T16:00:00+08:00'},
    evidence:[{id:'e1',title:'<script>原文题目</script>',body_hash:'a'.repeat(64),platform:'x',source_name:'X',published_at:pub.at,available_at:avail.at,captured_at:avail.at,relation:'literal_match_pending_review',body_complete:false,url:'https://example.org/source',match_passages:[{group:0,term:'AI',quote:'AI替代工作只是待验证的主张。',start:1,end:19}]}],
    earliest_observed:{publication:{at:pub.at,evidence_id:'e1'},availability:{at:avail.at,evidence_id:'e1'}},historical_origin:null,lifecycle:{born_at:null,status:'watching_unverified'},
    timeline:{publication_events:[pub],availability_events:[avail],archive_events:[{id:'scan-op',at:'2026-10-14T16:00:00+08:00',kind:'scan',label:'材料扫描'}],unknown_dates:[]},
    spread:{publication_days:[{day:'2026-10-13',source_documents:1,exact_body_groups:1,platforms:{x:1}}],platform_documents:{x:1},exact_body_groups:1,recovered_accounts:null,reference_edges:[]},
    graph:{nodes:[{id:'topic',kind:'topic',label:'AI会替代工作'},{id:'doc',kind:'document',label:'已采原文',evidence_id:'e1'},{id:'provider',kind:'source',label:'X'},{id:'cause',kind:'cause',label:'原文原因'},{id:'effect',kind:'effect',label:'原文结果'},{id:'etf',kind:'etf',label:'半导体ETF'}],edges:[{id:'match',source:'topic',target:'doc',kind:'literal_match',label:'关键词待核匹配',hypothesis:true,evidence_ids:['e1']},{id:'source',source:'doc',target:'provider',kind:'observed_source',label:'来源字段',evidence_ids:['e1']},{id:'claim',source:'cause',target:'effect',kind:'attributed_explanation',label:'原文解释',quote:'原文所述原因导致结果。',evidence_ids:['e1']},{id:'watch',source:'topic',target:'etf',kind:'user_etf_hypothesis',label:'用户观察假说',hypothesis:true,evidence_ids:[]}]},
    etf_alignment:{symbol,benchmark_symbol:'510300.SH',modes:{daily:{points:[{at:'2026-10-12T15:00:00+08:00',value:100,benchmark_value:100},{at:'2026-10-13T15:00:00+08:00',value:102,benchmark_value:101}],events:[pub,avail]},intraday:{points:[{at:'2026-10-14T14:08:30+08:00',value:-2.47},{at:'2026-10-14T14:09:30+08:00',value:-2.55},{at:'2026-10-14T14:12:31+08:00',value:-2.6}],events:[pub,avail]}}},
    association:{correlation:null,lag:null,causal_effect:null,reason:'缺少连续可比测量与冻结来源覆盖。'},formal_metrics:{A:null,S:null,G:null},etf_links:[{symbol,name:'半导体ETF',reason:'用户假说'}],gaps:['尚缺真正历史起源和连续来源面板。'],model_calls:0};
}
function fixture({value=view(),apiImpl}={}){
  const events=new Map(),nodes=new Map(),calls=[];let html='',modalHtml='';
  const context=vm.createContext({Date,JSON,Set,Map,page:'overview',esc,fmt:x=>Number.isFinite(Date.parse(x))?String(x):'未知',link:(u,l)=>`<a href="${esc(u)}">${esc(l)}</a>`,
    $:id=>nodes.get(id)||null,document:{addEventListener:(name,fn)=>{if(!events.has(name))events.set(name,[]);events.get(name).push(fn)},querySelectorAll:()=>[]},
    guarded:fn=>fn,notice(){},modal:(title,text)=>{modalHtml=text},api:async(url,args)=>{calls.push({url,args:clone(args??{})});if(apiImpl)return apiImpl(url,args);if(url==='/api/tracking/list')return {items:[value.watch],watchlist:[{symbol:'159995.SZ',name:'半导体ETF'},{symbol:'510300.SH',name:'宽基ETF'}]};if(url==='/api/tracking/view')return clone(value);if(url==='/api/tracking/document')return {document:{...clone(value.evidence[0]),body:'AI替代工作只是待验证的主张。<img onerror="bad()">'}};return {watch:value.watch}},
    render:()=>{html=vm.runInContext('renderNarrativeTracking()',context)}});
  vm.runInContext(alignment,context,{filename:'etf-alignment.js'});
  vm.runInContext(source,context,{filename:'narrative-tracking.js'});
  const run=code=>vm.runInContext(code,context);
  context.testView=clone(value);run("page='tracking';trackingDesk.items=[testView.watch];trackingDesk.watchlist=[{symbol:'159995.SZ',name:'半导体ETF'},{symbol:'510300.SH',name:'宽基ETF'}];trackingDesk.id=testView.watch.id;trackingDesk.symbol='159995.SZ';trackingDesk.view=testView");
  const target=(attribute,value)=>({dataset:{[attribute.replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]:value},closest(selector){return selector==='[data-'+attribute+']'?this:null},isConnected:true});
  return {context,run,nodes,calls,draw:()=>{context.render();return html},html:()=>html,modal:()=>modalHtml,
    click:async(attribute,value='')=>{for(const fn of events.get('click')||[])await fn({target:target(attribute,value)})},
    key:(attribute,value,key='Enter')=>{let prevented=false;for(const fn of events.get('keydown')||[])fn({target:target(attribute,value),key,preventDefault(){prevented=true}});return prevented}};
}
test('rendering preserves unknown origin, lifecycle and association without acquiring sources',()=>{
  const f=fixture(),html=f.draw();assert.match(html,/历史起源未认证/);assert.match(html,/首条命中不能证明世界上最早提出/);assert.match(html,/已复核主张 · 样本内首次/);assert.match(html,/尚无可定位的已复核关联/);assert.doesNotMatch(html,/指标依据与数据条件|叙事讨论份额 A|<b>不可估计<\/b>/);assert.doesNotMatch(html,/相关系数[\s\S]{0,30}0\.\d/);assert.equal(f.calls.length,0);assert.match(html,/&lt;script&gt;原文题目&lt;\/script&gt;/);
});
test('the origin panel groups clocks by source while keeping a different reviewed source separate',()=>{
  const value=view();
  value.evidence.push({...clone(value.evidence[0]),id:'reviewed',title:'已复核解释',published_at:'2026-10-14T08:00:00+08:00',relation:'same_claim'});
  const f=fixture({value}),html=f.run('trackingOrigin(testView)');
  assert.match(html,/本范围最早候选命中[\s\S]*2026-10-13T23:58:25\+08:00[\s\S]*本范围最早项目可得[\s\S]*2026-10-14T01:28:17\+08:00/);
  assert.equal((html.match(/data-tracking-doc="e1"/g)||[]).length,1);
  assert.match(html,/已复核主张 · 样本内首次[\s\S]*2026-10-14T08:00:00\+08:00<\/p><button[^>]*data-tracking-doc="reviewed"/);
  assert.match(html,/历史起源未认证/);
});
test('recent scan operations appear with their material changes while other archive events remain',()=>{
  const value=view(),at='2026-10-14T16:00:00+08:00';
  value.followups={items:[{scan_id:'recent-scan',recorded_at:at,source_documents:1,input_documents:5}]};
  value.timeline.archive_events=[
    {id:'recent-scan',kind:'saved_text_scan',at,label:'本轮扫描占位'},
    {id:'older-scan',kind:'saved_text_scan',at,label:'仅有档案记录的扫描'},
    {id:'definition-event',kind:'watch_created',at,label:'观察设定记录'}
  ];
  const f=fixture({value}),html=f.draw();
  assert.doesNotMatch(html,/本轮扫描占位/);
  assert.match(html,/仅有档案记录的扫描/);
  assert.match(html,/观察设定记录/);
  assert.match(html,/1份匹配材料/);
  assert.equal(f.run('testView.timeline.archive_events.length'),3);
});
test('only known publication bins are plotted; unknown and uncovered dates do not become zero',()=>{
  const value=view();value.spread.publication_days.push({day:'2026-10-12',source_documents:null},{day:'unknown',source_documents:3});const f=fixture({value});const html=f.run('trackingSpreadChart(testView)');assert.equal((html.match(/class="tracking-count-bar"/g)||[]).length,1);assert.match(html,/2026-10-13 · 1 份/);assert.doesNotMatch(html,/NaN|Infinity|2026-10-12/);assert.match(f.draw(),/未覆盖日期留空/);assert.equal(f.calls.length,0);
});
test('relationship graph expands one hop and shows the selected edge evidence',async()=>{
  const f=fixture();
  const canvas=()=>f.draw().split('data-tracking-graph-canvas>')[1].split('</svg>')[0];
  assert.match(canvas(),/tracking-relationship-edge hypothesis[^>]*data-tracking-edge="match"/);
  assert.match(canvas(),/is-root[^>]*transform="translate\(0 0\)"[^>]*data-tracking-node="topic"/);
  assert.match(canvas(),/data-tracking-node="doc"/);
  assert.doesNotMatch(canvas(),/data-tracking-node="provider"/);
  await f.click('tracking-node','doc');
  assert.match(canvas(),/data-tracking-node="provider"/);
  assert.match(canvas(),/tracking-relationship-edge "[^>]*data-tracking-edge="source"/);
  assert.ok(f.key('tracking-edge','source',' '));
  assert.match(f.html(),/data-tracking-graph-detail[\s\S]*来源字段[\s\S]*data-tracking-doc="e1"/);
  await f.click('tracking-graph-reset');
  assert.doesNotMatch(canvas(),/data-tracking-node="provider"/);
  await f.click('tracking-graph-layer','mechanisms');
  assert.match(canvas(),/data-tracking-edge="claim"/);
  await f.click('tracking-edge','claim');
  assert.match(f.html(),/原文所述原因导致结果/);
  assert.match(f.html(),/核对这条边的原文/);
  assert.equal(f.calls.length,0);
});
test('the study guide uses the same graph controls with its own view and expansion state',async()=>{
  const f=fixture();
  f.run("page='study'; globalThis.narrativeStudyDesk={view:{tracking:JSON.parse(JSON.stringify(testView))},graphLayer:'sources'}");
  const renderStudyGraph=()=>f.run("renderNarrativeTrackingSections(narrativeStudyDesk.view.tracking,{graphLayer:narrativeStudyDesk.graphLayer},['graph'])");
  const canvas=()=>renderStudyGraph().split('data-tracking-graph-canvas>')[1].split('</svg>')[0];
  assert.doesNotMatch(canvas(),/data-tracking-node="provider"/);
  await f.click('tracking-node','doc');
  assert.match(canvas(),/data-tracking-node="provider"/);
  assert.ok(f.key('tracking-edge','source','Enter'));
  assert.match(renderStudyGraph(),/data-tracking-graph-detail[\s\S]*来源字段[\s\S]*data-tracking-doc="e1"/);
  assert.doesNotMatch(f.draw().split('data-tracking-graph-canvas>')[1].split('</svg>')[0],/data-tracking-node="provider"/);
  assert.equal(f.calls.length,0);
});
test('the study timeline keeps both history ranges, selected-document counts and saved source access',async()=>{
  const value=view();
  const old={id:'old-pub',kind:'source_publication',at:'2025-03-28T10:00:00+08:00',label:'较早来源',evidence_id:'e1'};
  value.timeline.publication_events.unshift(old);
  value.etf_alignment.modes.daily.events.unshift(old);
  value.observational_series={publication_day_points:[{at:'2025-03-28T23:59:59+08:00',source_documents:3,reviewed_explanation_documents:1},
    {at:'2026-10-13T23:59:59+08:00',source_documents:2,reviewed_explanation_documents:1}]};
  const f=fixture({value});
  vm.runInContext(studySource,f.context);
  f.run("page='study';narrativeStudyDesk.symbol='159995.SZ';narrativeStudyDesk.view={tracking:testView,watchlist:trackingDesk.watchlist}");
  assert.match(f.run('studyTracking(narrativeStudyDesk.view)'),/本次读取可得截止/);
  const draw=()=>f.run('studyETFTimeline(narrativeStudyDesk.view)');
  const before=f.run('JSON.stringify(testView)');
  let html=draw();
  assert.match(html,/<option value="-1" selected>行情窗口（全部已存收盘）/);
  assert.match(html,/全部来源历史/);
  assert.doesNotMatch(html,/data-aligned-event="old-pub"/);
  assert.match(html,/已存外部材料数（日回看）|已复核解释数（日回看）/);

  await f.click('tracking-event','old-pub');
  html=draw();
  assert.match(html,/<option value="0" selected>全部来源历史/);
  assert.match(html,/data-aligned-event="old-pub"/);
  assert.match(html,/前一\/当时：暂无已保存行情/);
  assert.match(html,/后一：2026-10-12T15:00:00/);
  await f.click('aligned-event','pub-1');
  html=draw();
  assert.match(html,/前一\/当时：2026-10-13T15:00:00\+08:00 · 102\.000/);
  assert.match(html,/后一：暂无已保存行情/);
  assert.match(html,/data-tracking-doc="e1">查看原文与日期依据/);
  assert.equal(f.run('JSON.stringify(testView)'),before);

  await f.click('aligned-mode','intraday');
  html=draw();
  assert.doesNotMatch(html,/alignment-window|叙事指标/);
  assert.match(html,/data-aligned-event="pub-1"/);
  f.run("page='etfs'");
  assert.equal(f.run('currentAlignmentDesk().window'),5);
  assert.equal(f.run('currentAlignmentDesk().mode'),'daily');
  assert.equal(f.calls.length,0);
});

test('a study with no saved ETF association can review prices and originals without offering to save an observation',()=>{
  const value=view();
  value.watch.symbols=[];
  value.etf_links=[];
  const f=fixture({value});
  vm.runInContext(studySource,f.context);
  f.run("page='study';narrativeStudyDesk.symbol='159995.SZ';narrativeStudyDesk.view={tracking:testView,watchlist:trackingDesk.watchlist,steps:[{key:'observe',status:'available'}]}");
  let html=f.run('studyObserve(narrativeStudyDesk.view)');
  assert.match(html,/class="alignment-price"/);
  assert.doesNotMatch(html,/id="study-observe-form"/);
  f.run('testView.etf_alignment=null;narrativeStudyDesk.symbol=null');
  html=f.run('studyETFTimeline(narrativeStudyDesk.view)');
  assert.match(html,/这个范围尚无所选ETF的已保存行情/);
  assert.match(html,/data-aligned-event="pub-1"/);
  assert.match(html,/data-tracking-doc="e1"/);
  assert.equal(f.calls.length,0);
});
test('source modal escapes body and preserves exact source dates and passage locations',async()=>{
  const f=fixture();await f.click('tracking-doc','e1');assert.equal(f.calls.length,1);assert.equal(f.calls[0].url,'/api/tracking/document');assert.equal(f.calls[0].args.scan_id,'scan-one');assert.match(f.modal(),/&lt;img onerror=&quot;bad\(\)&quot;&gt;/);assert.match(f.modal(),/原文位置 1—19/);assert.match(f.modal(),/发表 2026-10-13T23:58:25/);assert.match(f.modal(),/关键词命中、引用和归档关系仍需分别判断/);
});
test('keyword form parsing preserves AND groups and AI example only supplies an unsaved draft',()=>{
  const f=fixture();const groups=clone(f.run("trackingTermGroups('AI，人工智能，AI\\n就业,jobs')"));assert.deepEqual(groups,[['AI','人工智能'],['就业','jobs']]);assert.throws(()=>f.run("trackingTermGroups('，\\n')"),/至少填写/);const draft=clone(f.run('trackingAIDraft()'));assert.equal(draft.id,null);assert.deepEqual(draft.symbols,[]);assert.ok(clone(f.run('trackingTermGroups(trackingAIDraft().terms)')).every(g=>g.length<=12));assert.doesNotMatch(draft.terms,/芯片/);assert.equal(clone(f.run('trackingTermGroups(trackingAIDraft().terms)'))[1].includes('工作'),false);assert.equal(f.calls.length,0);
});
test('manual observation draft survives main-page renders and reopening without a save',()=>{
  const f=fixture();for(const id of ['tracking-watch-form','tracking-title','tracking-proposition','tracking-cause','tracking-effect','tracking-terms','tracking-reason'])f.nodes.set(id,{value:''});f.run('trackingOpenForm(null,true)');f.nodes.get('tracking-title').value='我的手写观察';f.nodes.get('tracking-proposition').value='不能改掉的手写条件';f.nodes.get('tracking-cause').value='原因';f.nodes.get('tracking-effect').value='结果';f.nodes.get('tracking-terms').value='AI\n就业';f.nodes.get('tracking-reason').value='手写ETF机制';f.nodes.get('tracking-watch-form').oninput();f.draw();f.run('trackingOpenForm()');assert.match(f.modal(),/我的手写观察/);assert.match(f.modal(),/不能改掉的手写条件/);assert.match(f.modal(),/手写ETF机制/);assert.equal(f.calls.length,0);
});
test('changing observation while an old local view loads never displays the stale response',async()=>{
  let resolveOne;const pending=new Promise(resolve=>{resolveOne=resolve});const f=fixture({apiImpl:async(url,args)=>{if(url==='/api/tracking/list')return {items:[view('topic-one').watch,view('topic-two').watch],watchlist:[{symbol:'159995.SZ',name:'ETF'}]};if(url==='/api/tracking/view')return args.id==='topic-one'?pending:view('topic-two');}});
  const first=f.run("loadNarrativeTracking('topic-one')");await new Promise(resolve=>setImmediate(resolve));const second=f.run("loadNarrativeTracking('topic-two')");await second;resolveOne(view('topic-one'));await first;assert.equal(f.run('trackingDesk.id'),'topic-two');assert.equal(f.run('trackingDesk.view.watch.id'),'topic-two');assert.match(f.html(),/观察假说/);
});
test('scan requests use the current frozen observation revision and no other page handles tracking actions',async()=>{
  const f=fixture();f.run("page='overview'");await f.click('tracking-scan');assert.equal(f.calls.length,0);f.run("page='tracking'");await f.click('tracking-scan');assert.equal(f.calls[0].url,'/api/tracking/scan');assert.equal(f.calls[0].args.id,'topic-one');assert.equal(f.calls[0].args.expected_revision,1);assert.ok(f.calls.every(c=>c.url.startsWith('/api/tracking/')));
});
test('old frozen scans show their actual definition revision and never certify the changed proposition',()=>{
  const value=view();value.evidence[0].relation='same_claim';value.scan={...value.scan,definition_revision:1};value.evidence_watch=clone(value.watch);value.evidence_watch.title='原先的岗位替代观察';value.watch.revision=2;value.watch.proposition='新改成收入影响';value.definition_stale=true;value.current_definition_earliest_reviewed=null;
  const f=fixture({value}),html=f.draw();assert.match(html,/以下材料对应上一版观察/);assert.equal(f.run('trackingScopeCurrent(testView)'),false);assert.match(html,/尚无可定位的已复核关联/);assert.doesNotMatch(html,/data-tracking-review="e1"/);
});
test('backend rejected publication dates cannot be reintroduced as first reviewed appearance',()=>{
  const value=view();value.evidence[0].relation='same_claim';value.current_definition_earliest_reviewed={publication:null,availability:null};value.timeline.publication_events=[];value.earliest_candidate={publication:null};value.earliest_observed={publication:null};const f=fixture({value});assert.match(f.run('trackingOrigin(testView)'),/尚无可定位的已复核关联/);
});
test('actual provider graph aliases remain visible and personal mechanism nodes are styled as hypotheses',async()=>{
  const value=view();value.graph.nodes.push({id:'same',kind:'identical_body_group',label:'同文'},{id:'account',kind:'platform_account',label:'平台账号'},{id:'ref',kind:'referenced_post',label:'引用目标'},{id:'ETF',kind:'ETF',label:'自选ETF'});value.explanation_graph={nodes:[{id:'hyp-cause',kind:'cause',status:'user_defined_hypothesis',label:'用户填写的原因'},{id:'hyp-effect',kind:'effect',status:'user_defined_hypothesis',label:'用户填写的结果'}],edges:[{id:'hyp',source:'hyp-cause',target:'hyp-effect',hypothesis:true,label:'用户假说',evidence_ids:[]}]};const f=fixture({value});let html=f.run('renderTrackingRelationshipGraph(testView)');for(const id of ['same','account','ref','ETF'])assert.match(html,new RegExp('data-tracking-node="'+id+'"'));await f.click('tracking-graph-layer','mechanisms');html=f.html();assert.match(html,/tracking-relationship-node labor\s+user-hypothesis/);assert.match(html,/用户定义假说/);assert.match(html,/data-tracking-node="ETF"/);assert.match(html,/用户填写的原因/);assert.doesNotMatch(html,/data-tracking-edge="claim"/);
});
test('a obsolete view failure cannot surface an error after a different observation has loaded',async()=>{
  let rejectOne;const pending=new Promise((resolve,reject)=>{rejectOne=reject});const f=fixture({apiImpl:async(url,args)=>{if(url==='/api/tracking/list')return {items:[view('topic-one').watch,view('topic-two').watch],watchlist:[{symbol:'159995.SZ',name:'ETF'}]};if(url==='/api/tracking/view')return args.id==='topic-one'?pending:view('topic-two');}});const first=f.run("loadNarrativeTracking('topic-one')");await new Promise(resolve=>setImmediate(resolve));await f.run("loadNarrativeTracking('topic-two')");rejectOne(Error('旧请求失败'));await first;assert.equal(f.run('trackingDesk.view.watch.id'),'topic-two');assert.equal(f.run('trackingDesk.error'),null);assert.doesNotMatch(f.html(),/旧请求失败/);
});
test('registered dossier reads are not described as a persistent scan and duplicate proposition is shown once',()=>{
  const value=view();value.watch.kind='registered';value.watch.proposition=value.watch.cause+' → '+value.watch.effect;value.watch.symbols=[];value.etf_links=[];const f=fixture({value}),html=f.draw();assert.match(html,/已建档解释/);assert.doesNotMatch(html,/最近本机材料扫描/);assert.equal((html.match(/采用AI/g)||[]).length,1);assert.match(html,/到我的ETF保存观察关系/);assert.match(html,/data-tracking-etf-open/);assert.doesNotMatch(html,/可以编辑这条观察/);
});
test('topic observation reason uses the same 500-character bound as the server',()=>{
  const value=view();value.etf_links=[];const f=fixture({value}),html=f.run('trackingFormHTML(trackingAIDraft())');assert.match(html,/id="tracking-reason" maxlength="500"/);assert.match(f.draw(),/data-tracking-edit/);
});

test('followup records distinguish saved-input changes from lifecycle and changed definitions',()=>{
  const value=view();value.followups={items:[{recorded_at:'2026-10-14T17:00:00+08:00',definition_revision:1,source_documents:2,input_documents:100,changes:{new_observed_documents:1,changed_saved_text_documents:0,absent_from_current_input:0,scope_unchanged:false,coverage_complete:false}},{recorded_at:'2026-10-14T18:00:00+08:00',definition_revision:2,source_documents:1,input_documents:100,changes:null,comparison_status:'definition_changed'}]};
  const f=fixture({value}),html=f.run('trackingFollowups(testView)');
  assert.match(html,/新增匹配材料 1/);assert.match(html,/输入范围已改变/);assert.match(html,/观察定义已改变/);assert.match(html,/不直接判定叙事升温/);assert.equal(f.calls.length,0);
});

test('topic review counts use reviewed topic records and day-only dates never become midnight',()=>{
 const value=view();value.evidence=[{document_ref:'topic:x:1',relation:'same_claim',review:{reason:'原文条件预测'}},{document_ref:'topic:x:2',relation:'undetermined',review:null},{document_ref:'corpus:x:3',relation:'same_claim',review:{}}];
 const f=fixture({value}),html=f.run('trackingTopicReview(testView)');
 assert.match(html,/本轮专题 2 份/);assert.match(html,/1份尚未保存/);assert.match(html,/开发分类/);
 assert.equal(f.run("trackingPublished({published_at:null,published_date:'2026-09-22'})"),'2026-09-22（时分未知）');
 assert.equal(f.calls.length,0);
});
test('the formal overview omits the diagnostic source ledger',()=>{
 const value=view();value.scan.input_scope=[{kind:'saved_topic_collection',batch_id:'example',collection_list:{revision:3},documents:26,source_statuses:[{source_group:'x',status:'ok',returned:20},{source_group:'xueqiu',status:'blocked_previous_refusal',returned:null}]}];
 const f=fixture({value}),html=f.draw();assert.doesNotMatch(html,/本轮返回记录 20|旧登录拒绝|专题采集与来源覆盖|blocked_previous_refusal/);assert.equal(f.run('testView.scan.input_scope[0].source_statuses[1].returned'),null);
});

test('podcast personal seed is explicitly a user paraphrase with saved position and escaped citation',()=>{
 const value=view();value.personal_seed={id:'note-evidence',quote_kind:'user_hearing_paraphrase',title:'节目',available_at:'2026-10-14T12:00:00+08:00',confirmed_at:'2026-10-14T12:02:00+08:00',playback_seconds:125.5,source_published_at:'2026-10-01T10:00:00+08:00',source:{title:'我的播客'},candidate:{condition:'<script>范围</script>',horizon:'未来',attribution:'用户听后转述',stance:'条件预测'},match_passages:[{quote:'<img src=x>AI影响工作'}]};
 const f=fixture({value}),html=f.run('trackingPersonalSeed(testView)');assert.match(html,/用户收听转述 · 不是播客原话/);assert.match(html,/收听位置 2:05/);assert.match(html,/&lt;img src=x&gt;AI影响工作/);assert.match(html,/&lt;script&gt;范围&lt;\/script&gt;/);assert.match(html,/不加入市场关注度分母/);assert.match(html,/不替代叙事在历史上的起源/);assert.equal(f.calls.length,0);
});
test('paper indicator cards distinguish source claims, project adaptation and unmet conditions',()=>{
 const value=view();value.metric_readiness={cards:[{id:'attention-document-share',label:'A_doc',paper:'Bybee等，JoF2024',project_adaptation:'表达叙事文档 / 固定面板文档',requirements:'个人摘录没有市场分母',source_claim:'原研究主题混合，IA.3尚缺',ready:false,value:null},{id:'structure-distance',label:'结构变化',paper:'2025作者稿，非最终附录',project_adaptation:'候选集合距离',requirements:'独立边标签',source_claim:'2025作者稿Jaccard',ready:false,value:null}]};
 const f=fixture({value}),html=f.run('trackingMetricCards(testView)');assert.match(html,/待数据/);assert.match(html,/核对论文原意/);assert.match(html,/IA.3尚缺/);assert.match(html,/2025作者稿，非最终附录/);assert.match(html,/个人摘录没有市场分母/);assert.doesNotMatch(html,/可计算|100%|0\.\d/);assert.equal(f.calls.length,0);
});
test('personal seed evidence cannot offer independent semantic-review action',()=>{
 const value=view();value.evidence[0].source_kind='personal_discovery_seed_not_market_document';value.evidence[0].relation='user_confirmed_candidate';value.evidence[0].quote_kind='user_idea';const f=fixture({value}),html=f.run('trackingEvidence(testView)');assert.match(html,/随记提取 · 用户确认候选/);assert.doesNotMatch(html,/data-tracking-review/);assert.match(f.run('trackingPublicationBasis(testView.evidence[0])'),/用户提出的想法/);assert.equal(f.calls.length,0);
});
test('all linked personal notes show their original association versions without rewriting the hypothesis',()=>{
 const value=view();const base={id:'one',quote_kind:'user_idea',source:{title:'第一条想法'},candidate:{condition:'待核'},match_passages:[{quote:'AI可能改变工作'}],origin_definition_revision:1,relationship:'user_confirmed_model_candidate'};value.personal_seeds=[base,{...base,id:'two',source:{title:'后续材料'},origin_definition_revision:2,relationship:'user_suggested_related_candidate',relation:'origin_for_previous_definition'}];value.personal_seed=base;
 const f=fixture({value}),html=f.run('trackingPersonalSeed(testView)');assert.equal((html.match(/class="surface tracking-personal-seed"/g)||[]).length,2);assert.match(html,/关联定义v1/);assert.match(html,/关联定义v2/);assert.match(html,/原有叙事定义保持原版本/);assert.match(html,/不重新解释为当前命题的证据/);assert.equal(f.calls.length,0);
});
test('source reader exposes verified scope for note capture but never recaptures a personal note as article',async()=>{
 const f=fixture();await f.click('tracking-doc','e1');assert.match(f.modal(),/id="tracking-reading-body"/);assert.match(f.modal(),/data-tracking-note/);assert.equal(f.run('narrativeTrackingReader.selection.kind'),'tracking');assert.equal(f.run('narrativeTrackingReader.selection.evidence_id'),'e1');
 const value=view();value.evidence[0].platform='personal_note';value.evidence[0].quote_kind='user_idea';value.evidence[0].source_kind='personal_discovery_seed_not_market_document';const personal=fixture({value});await personal.click('tracking-doc','e1');assert.doesNotMatch(personal.modal(),/data-tracking-note/);assert.equal(personal.run('narrativeTrackingReader'),null);
});


test('followups distinguish external matches from personal notes and never relabel combined legacy counts',()=>{
 const f=fixture();assert.match(f.run('trackingFollowupCount({external_source_documents:1,personal_note_documents:1,source_documents:2,input_documents:179})'),/1份外部材料 \+ 1份个人随记 \/ 179份输入材料（全部已存范围）/);assert.match(f.run('trackingFollowupCount({source_documents:2,input_documents:179})'),/2份匹配材料（可能含个人随记）/);assert.doesNotMatch(f.run('trackingFollowupCount({source_documents:2,input_documents:179})'),/2份召回来源/);assert.match(f.run('trackingFollowupCount({external_source_documents:0,personal_note_documents:1,source_documents:1,input_documents:10})'),/0份外部材料 \+ 1份个人随记/);assert.equal(f.calls.length,0);
});
test('scan metadata remains available without inserting its internal coverage into the page',()=>{
 const value=view();value.scan={...value.scan,evidence_cutoff:'2026-10-14T18:00:00+08:00',input_documents:179,current_collection_list:{revision:3},input_scope:[{kind:'saved_product_text',documents:178,catalogue_scope:{as_of:'2026-10-14T01:28:17+08:00'},current_list_membership:'legacy'},{kind:'watch_owned_personal_seed',documents:1}],source_gaps:[{reason:'未取得正文'}],future_availability_excluded:2};const f=fixture({value}),html=f.draw();assert.equal(f.run('testView.scan.evidence_cutoff'),'2026-10-14T18:00:00+08:00');assert.equal(f.run('testView.scan.input_scope[0].catalogue_scope.as_of'),'2026-10-14T01:28:17+08:00');assert.equal(f.run('testView.scan.future_availability_excluded'),2);assert.doesNotMatch(html,/来源覆盖缺口|晚于本次截止，未纳入|已存文本快照截止/);assert.equal(f.calls.length,0);
});


test('legacy persisted study answer renders through the actual chat formatter without borrowing current scope',()=>{
 const f=fixture();vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/narrative-study.js'),'utf8'),f.context);const chatSource=fs.readFileSync(path.join(__dirname,'../frontend/context-chat.js'),'utf8');for(const name of ['chatKnowledgeCitation','chatKnowledgeScope','chatReaderCitation','chatAnswerHtml']){const match=chatSource.match(new RegExp('function '+name+'\\([^\\n]+'));assert.ok(match);vm.runInContext(match[0],f.context)}
 f.context.legacy={study:{mode:'case'},steps:[{key:'ask',status:'complete'}],knowledge:{active:true,use_agent:true},jobs:{ask:{status:'succeeded'}},answer:{job_id:'old-completed-job',context:{as_of:'2026-10-14T01:28:17+08:00',knowledge:{enabled:true,can_read:true,revision:6}},answer:{answer_chinese:'这是一份附条件的预计。',citations:[{library:'knowledge',title:'保存原句',quote:'员工不会同步翻倍。',source_kind:'note',provenance:{note_kind:'saved_excerpt'}}],limitations:['不能说明已经裁员。']}}};const before=JSON.stringify(f.context.legacy);const html=f.run('studyQuestion(legacy)');assert.match(html,/这是一份附条件的预计/);assert.match(html,/员工不会同步翻倍/);assert.match(html,/研究库截止 2026-10-14T01:28:17/);assert.match(html,/方法资料截止 未知/);assert.match(html,/原文摘录/);assert.equal(f.run('studySavedAnswer(legacy).etf'),null);assert.equal(JSON.stringify(f.context.legacy),before);assert.equal(f.calls.length,0);
});
