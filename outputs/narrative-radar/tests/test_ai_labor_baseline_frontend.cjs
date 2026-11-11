const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/narrative-tracking.js'),'utf8');
const WATCH='topic-1e09ffafc0fe4b71b98fda9b';
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clone=x=>JSON.parse(JSON.stringify(x));
function dossier(id=WATCH){return {watch:{id,title:'AI会替代人类工作（观察假说）',kind:'topic',revision:2,term_groups:[],symbols:[]},evidence:[],spread:{source_documents:33,exact_body_groups:31,publication_days:[]},etf_links:[],gaps:[]}}
function sample(){return {
  watch_id:WATCH,
  baseline:{display_percent:45.8,target_discussion_T:11,domain_eligible_N:24,adjacent_documents:13,domain_out:42,candidate_rows:80,supplier_listing_document_IDs:66,captured_text_documents:66,missing_text:0,reference_queries:['人工智能','就业','招聘','岗位'],original_sample_search_start:'2026-10-15T11:51:30+08:00',repair_completed_at:'2026-10-15T12:36:24+08:00',released_at:'2026-10-15T12:42:45+08:00',feature_available_at:'2026-10-15T12:42:45+08:00',measurement_version:'ai-labor-captured-text-adjudication-v03'},
  coverage:{candidate_rows:80,unique_documents:66,body_captured:66,denominator:24,numerator:11,adjacent:13,domain_out:42,missing_body:0,repair:{targets:10,captured:10,requests:20},search_pages:[{keyword:'招聘',page:1,row_count:10,status:'ok',captured_at:'2026-10-15T11:51:35+08:00'}],query_age_spans:{招聘:{oldest_reported_publication:'2026-10-14T22:52:00+08:00',newest_reported_publication:'2026-10-15T11:50:00+08:00'}},publisher_label_counts:{'来源<script>':3}},
  documents:Array.from({length:66},(_,i)=>({id:'doc-'+i,review_key:'E'+String(i+1).padStart(2,'0'),title:'原文'+i+(i===0?'<script>危险文字</script>':''),membership:i<11?'target_discussion':i<24?'adjacent_only':'NONE',domain_eligible:i<24,published_at:'2026-10-15T09:10:00+08:00',captured_at:'2026-10-15T12:36:23+08:00',available_at:'2026-10-15T12:36:23+08:00',source_name:'保存媒体',url:'https://example.org/'+i,reason:'需要核对引用与说话人',quotes:[{text:'😀原文引句<script>',start:2,end:15}],repaired:i>55})),
  daily:{point_count:0,points:[],draw_continuous_line:false,today:'2026-10-15',window:'21:00–21:30',contract:{panel_id:'daily-v03',keywords:['人工智能','就业','招聘','岗位']},runs:[],history_errors:[],active_job:null}
}}
function fixture(apiImpl){
  const nodes=new Map(),events=new Map(),calls=[],modals=[];
  nodes.set('dialog',{open:false});nodes.set('tracking-ai-labor-date',{value:'2026-10-15'});
  const c=vm.createContext({Date,JSON,Set,Map,setTimeout:fn=>{queueMicrotask(fn);return 1},page:'overview',esc,fmt:x=>x,link:(url,label)=>`<a href="${esc(url)}">${esc(label)}</a>`,location:{hash:'#tracking/'+WATCH},history:{pushState(state,title,hash){c.location.hash=hash}},
    document:{addEventListener:(name,fn)=>{if(!events.has(name))events.set(name,[]);events.get(name).push(fn)},querySelectorAll:()=>[]},$:id=>nodes.get(id)||null,guarded:fn=>fn,notice(){},
    modal:(title,html)=>{nodes.delete('tracking-baseline-reader-wait');if(html.includes('id="tracking-baseline-reader-wait"'))nodes.set('tracking-baseline-reader-wait',{});nodes.get('dialog').open=true;modals.push({title,html})},
    api:async(url,args)=>{calls.push({url,args:clone(args??{})});if(apiImpl)return apiImpl(url,args);if(url==='/api/tracking/ai-labor/view')return sample();if(url==='/api/tracking/list')return {items:[dossier().watch,dossier('other').watch],watchlist:[]};if(url==='/api/tracking/view')return dossier(args.id);if(url==='/api/tracking/ai-labor/document')return {watch_id:WATCH,document:{...sample().documents.find(d=>d.id===args.document_id),body:'全文😀<img onerror="bad()">',body_hash:'a'.repeat(64),review:{membership:'target_discussion',claims:[{subclaim:'task_substitution',expressed_proposition:'将部分工作交给AI',claim_holder:'转述者',author_stance:'quote_only_without_author_stance',conditions:{text:'在企业授权范围内'},horizon:{status:'unspecified',text:null}}]}}};throw Error('Unexpected '+url)},render:()=>{c.html=vm.runInContext('renderNarrativeTracking()',c)}});
  vm.runInContext(source,c);c.value=dossier();c.sample=sample();vm.runInContext("page='tracking';trackingDesk.id=value.watch.id;trackingDesk.items=[value.watch];trackingDesk.view=value;trackingDesk.serial=1;trackingAILabor.view=sample;trackingAILabor.date='2026-10-15'",c);
  const run=code=>vm.runInContext(code,c);
  const target=(attribute,value)=>({dataset:{[attribute.replace(/-([a-z])/g,(_,l)=>l.toUpperCase())]:value},closest(selector){return selector==='[data-'+attribute+']'?this:null}});
  return {c,run,calls,nodes,modals,draw:()=>{c.render();return c.html},click:async(attribute,value='')=>{for(const fn of events.get('click')||[])await fn({target:target(attribute,value)})}};
}

test('saved baseline is scoped to one narrative and remains distinct from the old 33 and daily series',()=>{
  const f=fixture(),html=f.draw();assert.match(html,/45\.8%/);assert.match(html,/<strong>11 \/ 24<\/strong>/);assert.match(html,/替代叙事讨论占比（供应商记录ID口径）/);assert.match(html,/事后补文修订样本 · 不进入日级曲线/);assert.match(html,/有效日级点 0/);assert.match(html,/2026-10-15T12:42:45\+08:00/);assert.match(html,/不作为每日指数或强化信号/);assert.match(html,/既有档案线索 · 不加入本次基线分母/);assert.doesNotMatch(html,/当前观察标题已修改/);assert.equal(f.calls.length,0);
  f.run("trackingDesk.id='other';trackingDesk.view=value={...value,watch:{...value.watch,id:'other'}};location.hash='#tracking/other'");assert.doesNotMatch(f.draw(),/45\.8%|data-tracking-ai-labor-start|tracking-baseline-evidence/);assert.equal(f.calls.length,0);
});

test('coverage retains scope, time span, all rows and the difference between missing text and completeness',()=>{
  const f=fixture(),html=f.run('trackingAILaborCoverage(sample)');assert.match(html,/<b>80<\/b>/);assert.match(html,/<b>66<\/b>/);assert.match(html,/<b>0<\/b>/);assert.match(html,/2026-10-14T22:52:00\+08:00/);assert.match(html,/不是全天覆盖/);assert.match(html,/E43\/E45、E49\/E51/);assert.match(html,/图片忽略，整篇原文完整性仍未认证/);assert.match(html,/来源&lt;script&gt;/);assert.doesNotMatch(html,/<script>/);assert.equal(f.calls.length,0);
});

test('changed substantive definitions preserve the frozen sample but block daily starts without a request',async()=>{
  const f=fixture();f.run("sample.definition_scope={current_matches:false,note:'条件已改变，保留冻结定义'};sample.daily.collection_blocked_by_definition=true");const html=f.draw();assert.match(html,/45\.8%/);assert.match(html,/条件已改变，保留冻结定义/);assert.match(html,/data-tracking-ai-labor-start disabled/);assert.match(html,/观察定义已改变，先复核/);await assert.rejects(f.run('trackingStartAILabor()'),/当前观察定义已改变/);assert.equal(f.calls.length,0);
});

function evidenceRegions(html){const marker=html.indexOf('<div class="tracking-baseline-excluded">'),main=html.indexOf('aria-label="叙事相关材料"');return {main:html.slice(main,marker<0?undefined:marker),excluded:marker<0?'':html.slice(marker)}}
test('related evidence filters exclude NONE while every excluded source remains in a closed audit',async()=>{
  const f=fixture(),before=JSON.stringify(f.c.sample);let html=f.run('trackingAILaborEvidence(value)'),parts=evidenceRegions(html);
  assert.equal((parts.main.match(/<article>/g)||[]).length,24);assert.equal((parts.excluded.match(/<article>/g)||[]).length,42);
  assert.doesNotMatch(html,/data-tracking-baseline-filter="(?:NONE|all)"/);
  assert.match(parts.excluded,/排除记录 · 42篇/);assert.doesNotMatch(parts.excluded,/<details[^>]*\bopen\b/);
  assert.equal((html.match(/data-tracking-baseline-doc="doc-/g)||[]).length,132);
  for(const [filter,n] of [['target_discussion',11],['denominator',24],['adjacent_only',13],['related',24],['NONE',24],['all',24]]){
    await f.click('tracking-baseline-filter',filter);html=f.run('trackingAILaborEvidence(value)');parts=evidenceRegions(html);
    assert.match(html,new RegExp('当前显示'+n+'/24篇相关材料 · 已采66篇'));
    assert.equal((parts.main.match(/<article>/g)||[]).length,n);assert.equal((parts.excluded.match(/<article>/g)||[]).length,42);
  }
  assert.match(html,/原文0&lt;script&gt;危险文字&lt;\/script&gt;/);assert.equal(JSON.stringify(f.c.sample),before);assert.equal(f.calls.length,0);
});

test('unknown candidates stay in the main queue and audit expansion survives view projections',()=>{
  const f=fixture();f.run("sample.documents.push({...sample.documents[0],id:'pending-one',membership:null,domain_eligible:null})");
  let parts=evidenceRegions(f.run('trackingAILaborEvidence(value)'));assert.match(parts.main,/data-tracking-baseline-doc="pending-one"/);assert.match(parts.main,/归属待核/);
  assert.equal((parts.main.match(/<article>/g)||[]).length,25);assert.equal((parts.excluded.match(/<article>/g)||[]).length,42);
  f.run("trackingDisclosures.set(trackingDesk.id+'/baseline-excluded',true)");parts=evidenceRegions(f.run('trackingAILaborEvidence(value)'));assert.match(parts.excluded,/<details[^>]*\bopen\b/);assert.equal(f.calls.length,0);
});

test('an excluded source still opens the same versioned original reader',async()=>{
  const f=fixture();await f.click('tracking-baseline-doc','doc-24');assert.equal(f.calls[0].args.document_id,'doc-24');assert.match(f.modals.at(-1).html,/全文😀/);assert.match(f.modals.at(-1).html,/原文位置 2—15/);
});

test('reading a baseline document preserves exact text offsets, original clocks and structured author conditions',async()=>{
  const f=fixture();await f.click('tracking-baseline-doc','doc-0');const html=f.modals.at(-1).html;assert.match(html,/全文😀&lt;img onerror=&quot;bad\(\)&quot;&gt;/);assert.match(html,/😀原文引句&lt;script&gt;/);assert.match(html,/原文位置 2—15/);assert.match(html,/编辑 未知，不能用采集时间代替/);assert.match(html,/在企业授权范围内/);assert.match(html,/仅转述，作者立场未明/);assert.match(html,/原文未明确/);assert.doesNotMatch(html,/<img|<script|<pre/);assert.deepEqual(f.calls.map(x=>x.url),['/api/tracking/ai-labor/document']);assert.equal(f.calls[0].args.document_id,'doc-0');
});

test('heterogeneous saved claims retain author conditions and horizons without dumping nested machine fields',()=>{
  const f=fixture();f.c.review={claims:[],subclaims:[{claim_id:'E60-C01',subclaim:'unspecified_job_substitution',expressed_proposition:'重复性岗位正在被替代',claim_holder:'评论作者',author_stance:'support',conditions:{status:'none_explicit',text:null},horizon:{status:'explicit',text:'今天/正在'},quotes:[{text:'重复性岗位正在被替代',body_hash:'internal-body-hash'}]}],author_stance_parent:'mixed'};const html=f.run('trackingAILaborReviewHTML(review)');assert.match(html,/岗位替代，具体机制未明/);assert.match(html,/原文表达的命题/);assert.match(html,/评论作者/);assert.match(html,/今天\/正在/);assert.doesNotMatch(html,/internal-body-hash|claim_id|expressed_proposition|unspecified_job_substitution/);
});

test('a late reader response cannot overwrite a newer dialog or a changed narrative',async()=>{
  let resolve;const pending=new Promise(r=>{resolve=r});const f=fixture(()=>pending),open=f.run("trackingOpenAILaborDocument('doc-0')");f.c.modal('尚未保存的编辑','<input value="手写内容">');resolve({watch_id:WATCH,document:{...sample().documents[0],body:'过期正文'}});await open;assert.equal(f.modals.at(-1).title,'尚未保存的编辑');
  let resolve2;const f2=fixture(()=>new Promise(r=>{resolve2=r})),open2=f2.run("trackingOpenAILaborDocument('doc-0')");f2.run("trackingDesk.id='other';trackingDesk.serial++;location.hash='#tracking/other'");resolve2({watch_id:WATCH,document:{...sample().documents[0],body:'过期正文'}});await open2;assert.equal(f2.modals.length,1);
});

test('reader identity mismatch and closed loading dialog never reveal the wrong body',async()=>{
  const mismatch=fixture(async()=>({watch_id:WATCH,document:{id:'wrong',body:'错误原文'}}));await mismatch.run("trackingOpenAILaborDocument('doc-0')");assert.match(mismatch.modals.at(-1).html,/返回的原文身份不匹配/);assert.doesNotMatch(mismatch.modals.at(-1).html,/错误原文/);
  let resolve;const f=fixture(()=>new Promise(r=>{resolve=r})),open=f.run("trackingOpenAILaborDocument('doc-0')");f.nodes.get('dialog').open=false;resolve({watch_id:WATCH,document:{...sample().documents[0],body:'后到正文'}});await open;assert.equal(f.modals.length,1);assert.equal(f.nodes.get('dialog').open,false);
});

test('loading and refresh read local state only; a stale baseline load cannot replace another narrative',async()=>{
  const f=fixture();await f.run('trackingLoadAILabor(trackingDesk.id,trackingDesk.serial)');assert.deepEqual(f.calls.map(x=>x.url),['/api/tracking/ai-labor/view']);
  let resolve;const f2=fixture(()=>new Promise(r=>{resolve=r}));f2.run('trackingAILabor.view=null');const request=f2.run('trackingLoadAILabor(trackingDesk.id,trackingDesk.serial)');f2.run("trackingDesk.id='other';trackingDesk.serial++;location.hash='#tracking/other'");resolve(sample());await request;assert.equal(f2.run('trackingAILabor.view'),null);
});

test('the sole explicit start submits a date, shows a zero-request rejection, and never starts again from render',async()=>{
  const job={id:'job-a',watch_id:WATCH,target_date:'2026-10-15',status:'completed',result:{status:'timing_not_in_window',counts:{requests:0},new_network_requests:0}};
  const f=fixture(async(url)=>url==='/api/tracking/ai-labor/daily/start'?{job}:url==='/api/tracking/ai-labor/view'?sample():Promise.reject(Error('unexpected')));
  f.draw();assert.equal(f.calls.length,0);await f.click('tracking-ai-labor-start');assert.equal(f.calls.filter(x=>x.url.endsWith('/daily/start')).length,1);assert.deepEqual(f.calls[0].args,{id:WATCH,target_date:'2026-10-15'});const html=f.draw();assert.match(html,/不在采集窗口 · 0次外部请求/);assert.match(html,/本次外部请求 0/);assert.match(html,/不占当天采集名额/);assert.match(html,/未开始外部采集/);f.draw();assert.equal(f.calls.filter(x=>x.url.endsWith('/daily/start')).length,1);
});

test('duplicate starts are guarded while a deliberate start is still pending',async()=>{
  let resolve;const f=fixture(async(url)=>url.endsWith('/start')?new Promise(r=>{resolve=r}):sample());const first=f.run('trackingStartAILabor()');await f.run('trackingStartAILabor()');assert.equal(f.calls.length,1);resolve({job:{id:'j',watch_id:WATCH,target_date:'2026-10-15',status:'completed',result:{status:'timing_not_in_window',new_network_requests:0}}});await first;assert.equal(f.calls.filter(x=>x.url.endsWith('/start')).length,1);
});

test('job polling reads the current local task through completion and refreshes saved state without collection',async()=>{
  const terminal={id:'j',watch_id:WATCH,target_date:'2026-10-15',status:'completed',result:{status:'completed_capture_review_pending',new_network_requests:80}};
  const f=fixture(async(url)=>url.endsWith('/daily/job')?{job:terminal}:sample());f.c.job={...terminal,status:'running',result:null};f.run('trackingAILabor.job=job');await f.run('trackingPollAILabor(job,trackingDesk.id,trackingDesk.serial)');assert.deepEqual(f.calls.map(x=>x.url),['/api/tracking/ai-labor/daily/job','/api/tracking/ai-labor/view']);assert.match(f.draw(),/采集完成 · 正文与标签待复核/);assert.match(f.draw(),/有效日级点 0/);
});

test('a preserved running receipt from an exited coordinator stops polling and asks for local review without changing the receipt',async()=>{
  const preserved={id:'j',watch_id:WATCH,target_date:'2026-10-15',status:'running',result:null,recovery_state:'coordinator_not_in_current_process_check_preserved_run_before_retry'},before=clone(preserved);
  const f=fixture(async()=>({job:preserved}));f.c.job={...preserved,recovery_state:null};f.run('trackingAILabor.job=job');await f.run('trackingPollAILabor(job,trackingDesk.id,trackingDesk.serial)');
  assert.deepEqual(f.calls.map(x=>x.url),['/api/tracking/ai-labor/daily/job']);assert.deepEqual(preserved,before);assert.equal(f.run('trackingAILabor.job.status'),'needs_review');assert.equal(f.run('trackingAILabor.job.original_status'),'running');assert.equal(f.run('trackingAILabor.job.recovery_state'),preserved.recovery_state);const html=f.draw();assert.match(html,/上次采集服务已退出 · 状态需核对/);assert.match(html,/已保留原件，未自动重采/);assert.match(html,/刷新本机回执/);assert.doesNotMatch(html,/data-tracking-ai-labor-start disabled|任务已结束|采集完成 · 正文与标签待复核/);assert.equal(f.calls.length,1);
});

test('late start completion preserves a new page, and invalid job identity is never polled',async()=>{
  let resolve;const f=fixture(()=>new Promise(r=>{resolve=r})),pending=f.run('trackingStartAILabor()');f.run("page='knowledge';trackingDesk.serial++");resolve({job:{id:'j',watch_id:WATCH,target_date:'2026-10-15',status:'running'}});await pending;assert.equal(f.run('trackingAILabor.job'),null);assert.equal(f.run('page'),'knowledge');assert.equal(f.calls.length,1);
  const bad=fixture(async()=>({job:{id:'wrong',watch_id:'other',target_date:'2026-10-15',status:'running'}}));await bad.run('trackingStartAILabor()');assert.match(bad.run('trackingAILabor.error'),/身份不匹配/);assert.equal(bad.run('trackingAILabor.job'),null);assert.equal(bad.calls.length,1);
});
