const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/collection-list.js'),'utf8');
const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}};
function catalogue(){return {profiles:[{sector_id:'semiconductor',label:'半导体',profile_version:1,etf_tickers:['159995.SZ']},{sector_id:'low_altitude',label:'低空经济',profile_version:1,etf_tickers:[]}],sources:Array.from({length:117},(_,i)=>({id:'M'+i,source_id:'M'+i,label:'候选来源'+i,state:'candidate',enabled:false,original_sheet:'来源清单',original_row:i+3,route_mapping:i<2?{publisher:'上海证券报',status:'approved'}:null})),imports:[{import_id:'import-1',source_registry_version:'1.11',source_count:117,imported_at:'2026-10-19T10:00:00+08:00',workbook_sha256:'a'.repeat(64),content_sha256:'b'.repeat(64)}],counts:{imported_sources:117,candidate_disabled_sources:117,approved_routes:4},import_available:{available:true},recent_runs:[]}}
function plan(sector='semiconductor',id='plan-one'){return {plan_id:id,hash:'c'.repeat(64),import_id:'import-1',sector_id:sector,profile:{sector_id:sector,label:sector==='semiconductor'?'半导体':'低空经济',profile_version:1},profile_version:1,window:{start:'2026-10-12T10:00:00+08:00',cutoff:'2026-10-19T10:00:00+08:00',timezone:'Asia/Shanghai',lookback_days:7},tasks:['中国证券报','上海证券报','证券时报','证券日报'].map((publisher,i)=>({task_id:'task-'+i,source_id:'route-'+i,publisher,source_label:publisher,query:sector==='semiconductor'?'半导体':'低空经济',adapter:'authority_news',state:'pending'})),limits:{max_tasks:4,max_body_requests:8,max_body_requests_per_task:2,pages_per_query:2,page_size:10}}}
function run(id='run-one',planId='plan-one',status='completed'){return {run_id:id,plan_id:planId,plan_hash:'c'.repeat(64),status,profile:{sector_id:'semiconductor',label:'半导体'},started_at:'2026-10-19T10:01:00+08:00',finished_at:status==='running'?null:'2026-10-19T10:02:00+08:00',model_calls:0,research_denominator_eligible:false}}
function view(id='run-one',planId='plan-one',status='completed'){return {run:run(id,planId,status),tasks:[{task_id:'task-0',source_label:'中国证券报',query:'半导体',status:'partial',candidate_count:2,captured_text_count:1,dated_count:1,in_window_count:1,failure_codes:['body_limit']}],documents:[{document_id:'doc-one',title:'测试标题',url:'https://example.test/news',publisher_reported:'中国证券报',body_hash:'d'.repeat(64),body_char_count:9,body_status:'captured_text_completeness_unverified',body_complete:false,published_at:'2026-10-18T09:00:00+08:00',window_status:'in_window',gaps:[]}],coverage:{task_count:4,completed_task_count:3,candidate_count:2,captured_text_count:1,dated_count:1,in_window_count:1,coverage_complete:false},gaps:[{code:'body_limit',task_id:'task-0'}]}}
function sectorView(sector,id,startedAt='2026-10-19T10:01:00+08:00'){
  const value=view(id,'plan-'+id);Object.assign(value.run,{sector_id:sector,profile:{sector_id:sector,label:sector==='semiconductor'?'半导体':'低空经济'},started_at:startedAt});
  value.documents[0].document_id='doc-'+id;value.documents[0].title=(sector==='semiconductor'?'半导体':'低空经济')+'保存材料';value.documents[0].published_at='2026-10-19T09:00:00+08:00';return value;
}
function publishedView(id='published-semi'){
  const value=sectorView('semiconductor',id),doc=value.documents[0],body='原文标题\n晶圆𠮷工厂已经公布新增产能，但订单仍取决于客户需求。\n末段保留。',quote='晶圆𠮷工厂已经公布新增产能，但订单仍取决于客户需求。',start=Array.from('原文标题\n').length;
  value.run.profile.etf_tickers=['159995.SZ'];Object.assign(doc,{body,body_char_count:Array.from(body).length,page_search_minute_matches:true,search_excerpt:'不应进入已保存简报的检索摘要',resolved_url:'https://example.test/resolved',page_publication_display:'2026-10-19 09:00'});
  value.brief={schema_version:'sector-news-brief-v1',brief_id:'sector-brief-'+'e'.repeat(32),run_id:value.run.run_id,plan_id:value.run.plan_id,plan_hash:value.run.plan_hash,sector_id:'semiconductor',etf_tickers:['159995.SZ'],day:'2026-10-19',timezone:'Asia/Shanghai',status:'ready',generation_mode:'deterministic_verbatim_excerpt',title:'半导体ETF当日资讯',headline:'当天产业新闻标题',overview:'本期收录1篇完成页面日期核对的资讯，以下为原文摘读。',sections:[{id:'industry',title:'行业与产业链',items:[{item_id:'news-01',title:doc.title,source:doc.publisher_reported,source_url:doc.url,published_at:doc.published_at,published_day:'2026-10-19',page_search_minute_matches:true,summary:quote,summary_kind:'verbatim_saved_text_excerpt',quotes:[{run_id:value.run.run_id,document_id:doc.document_id,body_hash:doc.body_hash,start,end:start+Array.from(quote).length,quote}],fact_independently_verified:false,etf_exposure_verified:false,research_denominator_eligible:false,metric_eligible:false}]}],coverage:{included_article_count:1},evidence_hash:'e'.repeat(64),hash:'f'.repeat(64),disclosure:'仅为原文摘读，不代表已独立核实新闻事实。'};
  return value;
}
function reviewedView(id='reviewed-semi'){
  const value=publishedView(id),brief=value.brief,item=brief.sections[0].items[0],quote=item.quotes[0];
  Object.assign(brief,{generation_mode:'reviewed_source_summary',reviewer:'codex_editor',semantic_support_automatically_certified:false,review_reason:'逐篇核对产业相关性与原文条件后编辑综述。',overview:'本期关注产业链产能进展与需求约束。',disclosure:'根据已保存来源整理的简短综述；原文短引可定位，不等同独立核实事实。'});
  Object.assign(item,{summary_kind:'reviewed_source_summary',reviewer:'codex_editor',semantic_support_automatically_certified:false,summary:'工厂披露扩产进展，后续兑现仍取决于客户需求。'});
  quote.quote='晶圆𠮷工厂已经公布新增产能';quote.end=quote.start+Array.from(quote.quote).length;return value;
}
function webReviewedView(id='web-reviewed-semi',precision='day'){
  const value=reviewedView(id),doc=value.documents[0],item=value.brief.sections[0].items[0],display=precision==='day'?'2026年10月19日':'2026年10月19日 09:18';
  const publication={source_kind:'reviewed_web_source_text',publication_contract:'sector-web-publication-review-v1',publication_verification_status:'page_display_parsed_reviewed',published_date:'2026-10-19',published_at:precision==='day'?null:'2026-10-19T09:18:00+08:00',publication_precision:precision,publication_basis:'explicit_source_page_publication_display',page_search_minute_matches:null,source_identity_status:'source_page_reported_identity_not_independently_verified',publication_evidence:{raw_page_sha256:'a'.repeat(64),display,start:8,end:8+Array.from(display).length,kind:'published',timezone:'Asia/Shanghai'}};
  Object.assign(doc,structuredClone(publication),{raw_sha256:'a'.repeat(64),page_publication_display:display});Object.assign(item,structuredClone(publication));
  Object.assign(value.run,{collection_kind:'codex_web_search_reviewed_import',limits:{manual_only:true,program_network_requests:0,max_body_requests:0,max_import_pages:40}});return value;
}
function machineView(id='sector-run-'+'1'.repeat(32)){
  const value=webReviewedView(id),brief=value.brief,item=brief.sections[0].items[0];value.run.collection_kind='deepseek_web_search_machine_import';
  Object.assign(brief,{generation_mode:'machine_source_summary',reviewer:'deepseek_harness',title:'在线生成的新日报',disclosure:'AI基于来源生成综述，语义与事实仍需独立复核。'});Object.assign(item,{summary_kind:'machine_source_summary',reviewer:'deepseek_harness'});
  for(const doc of [value.documents[0],item])Object.assign(doc,{source_kind:'machine_web_source_text',publication_contract:'sector-web-publication-machine-v1',publication_verification_status:'page_display_parsed_machine'});
  return value;
}
function onlineConfiguration(){return {configured:true,missing:[],provider:'deepseek-official-search-fetch',label:'DeepSeek官方搜索与网页读取',model:'deepseek-flash',env_path:'C:/workspace/harness/.env.local',scope:{sector_ids:['semiconductor'],etf_tickers:['159995.SZ']}}}
function onlineJob(status='running',value=machineView()){return {job_id:'sector-online-'+'2'.repeat(32),status,stage:status==='running'?'searching':status,sector_id:'semiconductor',run_id:status==='completed'?value.run.run_id:null,brief_id:status==='completed'?value.brief.brief_id:null,message:status==='completed'?'已保存可核对来源的日报':'正在搜索政策与产业链'}}
const flush=()=>new Promise(setImmediate);
function fixture(handler){
  const listeners=new Map(),calls=[],timers=new Map(),nodes=new Map(),notices=[];let timerId=0,requestSequence=0;
  const host={innerHTML:''},dialog={open:false,close(){this.open=false}};nodes.set('sector-news-panel',host);nodes.set('dialog',dialog);
  class FixedDate extends Date{constructor(...args){super(...(args.length?args:['2026-10-19T04:00:00Z']))}static now(){return Date.parse('2026-10-19T04:00:00Z')}}
  const context=vm.createContext({console,Map,Set,Date:FixedDate,Number,Array,Object,JSON,URL,crypto:{randomUUID:()=>`online-request-${++requestSequence}`},page:'collection-list',location:{hash:'#collection-list'},esc,fmt:value=>value,link:()=>'',notice:message=>notices.push(message),$:(id)=>nodes.get(id)||null,render(){},setTimeout(fn){const id=++timerId;timers.set(id,fn);return id},clearTimeout(id){timers.delete(id)},window:{addEventListener(type,fn){listeners.set('window:'+type,[fn])}},document:{hidden:false,addEventListener(type,fn){if(!listeners.has(type))listeners.set(type,[]);listeners.get(type).push(fn)}},guarded(fn){return async(...args)=>{try{return await fn(...args)}catch(err){notices.push(err.message)}}},modal(title,html){dialog.open=true;for(const key of [...nodes.keys()])if(key.startsWith('sector-news-document-'))nodes.delete(key);const match=html.match(/id="(sector-news-document-\d+)"/);if(match)nodes.set(match[1],{innerHTML:html});context.modalTitle=title},async api(url,args){calls.push({url,args:args===undefined?undefined:JSON.parse(JSON.stringify(args))});if(url==='/api/collection/list')return {snapshot:{revision:3,sources:[]}};if(handler)return handler(url,args);if(url.endsWith('/catalogue'))return catalogue();if(url.endsWith('/online/status'))return onlineConfiguration();if(url.endsWith('/preview'))return {plan:plan(args.sector_id)};if(url.endsWith('/start'))return {run:run('run-one',args.plan_id)};if(url.endsWith('/view'))return view(args.run_id);if(url.endsWith('/import'))return {reused:false};throw Error('Unexpected endpoint '+url)}});
  vm.runInContext(source,context,{filename:'collection-list.js'});for(const fn of listeners.get('DOMContentLoaded')||[])fn();const code=text=>vm.runInContext(text,context);
  return {context,code,calls,host,nodes,dialog,timers,notices,async open(){await this.click('[data-sector-open]')},async click(selector,dataset={}){const target={dataset,closest:q=>q===selector?target:null};for(const fn of listeners.get('click')||[])await fn({target})},emit(type,event){for(const fn of listeners.get(type)||[])fn(event)},async timer(){const item=timers.entries().next().value;if(item){timers.delete(item[0]);await item[1]();await new Promise(setImmediate)}}};
}

test('initial existing list read and rendering never reads sector endpoints or starts collection',async()=>{
  const f=fixture();await new Promise(setImmediate);assert.deepEqual(f.calls.map(c=>c.url),['/api/collection/list']);const html=f.code('renderCollectionList()');assert.match(html,/data-sector-open/);assert.doesNotMatch(html,/data-sector-start/);assert.equal((html.match(/id="sector-news-panel"/g)||[]).length,1);assert.equal(f.calls.length,1);
});
test('explicit opening only reads catalogue; sources are one closed table and never enabled',async()=>{
  const f=fixture();await f.open();assert.deepEqual(f.calls.map(c=>c.url),['/api/collection/list','/api/sector-news/catalogue']);assert.match(f.host.innerHTML,/117<\/b> 停用候选/);assert.match(f.host.innerHTML,/4<\/b> 批准执行路由/);assert.match(f.host.innerHTML,/data-sector-fold="sources"\s*>/);assert.equal((f.host.innerHTML.match(/候选 · 停用/g)||[]).length,117);assert.doesNotMatch(f.host.innerHTML,/data-collection-enable|data-sector-start/);assert.match(f.host.innerHTML,/尚无批准接入路由/);
});
test('source import is explicit, then rereads catalogue without old-list writes or news requests',async()=>{
  const f=fixture();await f.open();await f.click('[data-sector-import]');assert.deepEqual(f.calls.slice(2).map(c=>c.url),['/api/sector-news/import','/api/sector-news/catalogue']);assert.match(f.host.innerHTML,/来源快照已迁入/);assert.match(f.host.innerHTML,/未执行新闻采集/);assert.equal(f.calls.filter(c=>/\/start|\/collection\/(add|update)/.test(c.url)).length,0);
});
test('preview freezes four bounded tasks and clocks but never submits collection',async()=>{
  const f=fixture();await f.open();await f.click('[data-sector-preview]');assert.match(f.host.innerHTML,/本轮任务预览/);assert.match(f.host.innerHTML,/4<\/b> 个实际待执行任务/);assert.match(f.host.innerHTML,/2026-10-12T10:00:00\+08:00/);assert.match(f.host.innerHTML,/Asia\/Shanghai/);assert.match(f.host.innerHTML,/'?c{64}'?/);assert.match(f.host.innerHTML,/每报最多读取 2 篇正文，总计最多 8 次正文读取/);assert.match(f.host.innerHTML,/每个检索最多 2 页，每页 10 条/);assert.doesNotMatch(f.host.innerHTML,/max_body_requests|pages_per_query/);assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,0);
});
test('late old-sector preview cannot replace a newly selected sector and newer plan',async()=>{
  const pending=deferred();const f=fixture((url,args)=>url.endsWith('/catalogue')?catalogue():args?.sector_id==='semiconductor'?pending.promise:{plan:plan('low_altitude','plan-new')});await f.open();const old=f.click('[data-sector-preview]');f.code("sectorNewsSelect('low_altitude')");await f.click('[data-sector-preview]');pending.resolve({plan:plan()});await old;assert.equal(f.code('sectorNewsDesk.plan.plan_id'),'plan-new');assert.equal(f.code('sectorNewsDesk.sectorId'),'low_altitude');assert.match(f.host.innerHTML,/尚未绑定ETF/);assert.doesNotMatch(f.host.innerHTML,/<b>半导体 · 159995.SZ<\/b>/);
});
test('mismatched preview refuses its execute button',async()=>{
  const f=fixture(url=>url.endsWith('/catalogue')?catalogue():{plan:plan('low_altitude')});await f.open();await f.click('[data-sector-preview]');assert.equal(f.code('sectorNewsDesk.plan'),null);assert.match(f.host.innerHTML,/身份与当前板块不一致/);assert.doesNotMatch(f.host.innerHTML,/data-sector-start/);
});
test('explicit start guards duplicate in-flight and completed-plan submissions',async()=>{
  const pending=deferred();const f=fixture((url,args)=>url.endsWith('/catalogue')?catalogue():url.endsWith('/preview')?{plan:plan()}:url.endsWith('/start')?pending.promise:view(args.run_id));await f.open();await f.click('[data-sector-preview]');const first=f.click('[data-sector-start]',{sectorStart:'plan-one'});await f.click('[data-sector-start]',{sectorStart:'plan-one'});assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,1);pending.resolve({run:run()});await first;await f.click('[data-sector-start]',{sectorStart:'plan-one'});assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,1);assert.match(f.host.innerHTML,/本计划已有运行记录/);assert.match(f.host.innerHTML,/已有运行记录<\/span>/);assert.match(f.host.innerHTML,/正文取得不等于整篇完整性已核/);assert.match(f.host.innerHTML,/body_limit/);
});
test('a late started run cannot replace a new selected sector or plan',async()=>{
  const pending=deferred();const f=fixture((url,args)=>url.endsWith('/catalogue')?catalogue():url.endsWith('/preview')?{plan:plan(args.sector_id)}:pending.promise);await f.open();await f.click('[data-sector-preview]');const old=f.click('[data-sector-start]',{sectorStart:'plan-one'});await new Promise(setImmediate);f.code("sectorNewsSelect('low_altitude')");pending.resolve({run:run()});await old;assert.equal(f.code('sectorNewsDesk.run'),null);assert.equal(f.code('sectorNewsDesk.plan'),null);assert.equal(f.code("sectorNewsDesk.startedPlans.get('plan-one')"),'run-one');
});
test('polling is bounded to an already known running id and visibility, never re-starts',async()=>{
  let reads=0;const f=fixture((url,args)=>url.endsWith('/catalogue')?catalogue():(reads++,view(args.run_id,'plan-one',reads===1?'running':'completed')));await f.open();await f.click('[data-sector-run]',{sectorRun:'run-one'});assert.equal(f.timers.size,1);await f.timer();assert.equal(f.timers.size,0);assert.equal(reads,2);assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,0);f.code("sectorNewsDesk.run.status='running';document.hidden=true;sectorNewsSchedulePoll()");assert.equal(f.timers.size,0);f.code("document.hidden=false;sectorNewsSchedulePoll()");assert.equal(f.timers.size,1);f.emit('visibilitychange',(f.context.document.hidden=true,{}));assert.equal(f.timers.size,0);
});
test('failed status read stops polling and retains the last correct view, without retries',async()=>{
  let reads=0;const f=fixture((url,args)=>{if(url.endsWith('/catalogue'))return catalogue();if(++reads===1)return view(args.run_id,'plan-one','running');throw Error('回执暂不可读')});await f.open();await f.click('[data-sector-run]',{sectorRun:'run-one'});await f.timer();assert.equal(f.timers.size,0);assert.equal(f.code('sectorNewsDesk.view.documents.length'),1);assert.match(f.host.innerHTML,/本批不会自动重试采集/);assert.equal(f.calls.filter(c=>c.url.endsWith('/view')).length,2);
});
test('unknown coverage is explicit rather than a successful zero, and rejected views preserve old data',async()=>{
  const f=fixture();await f.open();f.context.savedView=view();f.context.savedView.coverage.dated_count=null;f.code('sectorNewsDesk.run=savedView.run;sectorNewsDesk.view=savedView;sectorNewsPaint()');assert.match(f.host.innerHTML,/未核清<\/b> 日期核对通过/);f.context.mismatch={...view(),run:run('wrong-run')};f.context.api=async()=>f.context.mismatch;await f.click('[data-sector-run]',{sectorRun:'run-one'});assert.equal(f.code('sectorNewsDesk.run.run_id'),'run-one');assert.match(f.host.innerHTML,/身份或结构不一致/);
});
test('late run-view response is discarded after sector switch',async()=>{
  const pending=deferred(),f=fixture(url=>url.endsWith('/catalogue')?catalogue():pending.promise);await f.open();const old=f.click('[data-sector-run]',{sectorRun:'run-one'});await new Promise(setImmediate);f.code("sectorNewsSelect('low_altitude')");pending.resolve(view());await old;assert.equal(f.code('sectorNewsDesk.run'),null);assert.equal(f.code('sectorNewsDesk.view'),null);
});
test('saved reader displays every literal character, hashes and separate clocks without HTML or unsafe URLs',()=>{
  const f=fixture();f.context.doc={...view().documents[0],title:'<img onerror=bad()>',url:'javascript:bad()',original_publisher:null,publisher_reported:'<中国证券报>',publisher_verified:false,publication_precision:'provider_reported_second_unverified',published_at_reported:'2026-10-18T09:00:00+08:00',captured_at:'2026-10-19T10:01:00+08:00',available_at:'2026-10-19T10:01:01+08:00',body:'<script>bad()</script>\n'+('文𠮷'.repeat(1600))+'\n最后一段',body_char_count:3229};const html=f.code('sectorNewsDocumentHTML(doc)');assert.match(html,/&lt;script&gt;bad\(\)&lt;\/script&gt;/);assert.match(html,/最后一段/);assert.doesNotMatch(html,/<img|<script|href="javascript:/);assert.match(html,/编辑日期<\/dt><dd>未取得；不以发布日期代替/);assert.match(html,/本项目可得时间/);assert.match(html,/d{64}/);assert.match(html,/原始发布者<\/dt><dd>未核实/);assert.match(html,/转载来源标签不自动升级为原始发布者/);assert.equal((html.match(/文𠮷/g)||[]).length,1600);
});
test('late source read cannot replace another dialog or a new source modal',async()=>{
  const pending=deferred(),f=fixture(()=>pending.promise);f.code("sectorNewsDesk.opened=true;sectorNewsDesk.run={run_id:'run-one'}");const old=f.code("sectorNewsReadDocument('run-one','doc-one')");assert.equal(f.dialog.open,true);f.nodes.delete('sector-news-document-1');f.nodes.set('another-owned-dialog',{innerHTML:'new content'});pending.resolve({document:{...view().documents[0],body:'旧内容'}});await old;assert.equal(f.nodes.get('another-owned-dialog').innerHTML,'new content');assert.equal(f.dialog.open,true);
});
test('document identity mismatch stays within its owned modal and never presents wrong text',async()=>{
  const f=fixture(()=>({document:{document_id:'different-doc',body:'错误正文'}}));f.code("sectorNewsDesk.run={run_id:'run-one'}");await f.code("sectorNewsReadDocument('run-one','doc-one')");const html=f.nodes.get('sector-news-document-1').innerHTML;assert.match(html,/材料身份不一致/);assert.doesNotMatch(html,/错误正文/);assert.equal(f.dialog.open,true);
});
test('fold state survives updates but sources remain collapsed by default',async()=>{
  const f=fixture();await f.open();f.emit('toggle',{target:{dataset:{sectorFold:'sources'},open:true}});f.code('sectorNewsPaint()');assert.match(f.host.innerHTML,/data-sector-fold="sources" open>/);f.emit('toggle',{target:{dataset:{sectorFold:'sources'},open:false}});f.code('sectorNewsPaint()');assert.match(f.host.innerHTML,/data-sector-fold="sources"\s*>/);await f.click('[data-sector-hide]');assert.match(f.host.innerHTML,/data-sector-open/);assert.equal(f.timers.size,0);
});
test('duplicate import and refresh during an outstanding import cannot race its post-import read',async()=>{
  const pending=deferred(),f=fixture(url=>url.endsWith('/catalogue')?catalogue():pending.promise);await f.open();const importing=f.click('[data-sector-import]');await new Promise(setImmediate);await f.click('[data-sector-import]');await f.click('[data-sector-catalogue]');assert.equal(f.calls.filter(c=>c.url.endsWith('/catalogue')).length,1);assert.equal(f.calls.filter(c=>c.url.endsWith('/import')).length,1);pending.resolve({reused:true});await importing;assert.equal(f.calls.filter(c=>c.url.endsWith('/catalogue')).length,2);assert.match(f.host.innerHTML,/已复用同一来源快照/);
});
test('provider-only publication clocks are visibly unverified and never counted as checked dates',()=>{
  const f=fixture(),v=view();v.documents[0].published_at=null;v.documents[0].published_at_reported='2026-10-18T09:00:37+08:00';v.documents[0].window_status='unknown';v.coverage.dated_count=0;f.context.value=v;const html=f.code('sectorNewsRun(value.run,value)');assert.match(html,/0<\/b> 日期核对通过/);assert.match(html,/2026-10-18T09:00:37\+08:00（接口报时，未核）/);assert.doesNotMatch(html,/2026-10-18T09:00:37\+08:00（日期已核）/);f.context.doc={...v.documents[0],body:'完整保存的文字',publication_precision:'provider_reported_second_unverified'};const reader=f.code('sectorNewsDocumentHTML(doc)');assert.match(reader,/核对通过发布日期<\/dt><dd>未取得/);assert.match(reader,/仅接口报时，未核实发布日期/);
});
test('recovery failure code and request coverage retain their independent meanings',()=>{
  const f=fixture(),v=view();v.run.status='interrupted';v.run.failure_code='interrupted_no_automatic_retry';v.run.manual_review_required=true;Object.assign(v.tasks[0],{request_count:2,provider_rows:20,filtered_publisher_count:17});f.context.value=v;const html=f.code('sectorNewsRun(value.run,value)');assert.match(html,/需人工核对，不自动重试/);assert.match(html,/请求 2 · 接口返回 20 · 来源未命中 17/);assert.match(html,/3 \/ 4<\/b> 任务成功完成/);assert.doesNotMatch(html,/3 \/ 4<\/b> 任务结束/);
});
test('new accepted source labels remain visible beside the immutable old plan and raw publisher attribution',()=>{
  const f=fixture(),old=plan();f.context.planValue=old;const first=f.code('sectorNewsPlan(planValue)');assert.match(first,/旧版仅接受原名：上海证券报/);assert.doesNotMatch(first,/上海证券报·中国证券网/);
  const revised=plan('semiconductor','plan-two');for(const task of revised.tasks)task.accepted_publisher_labels=task.publisher==='上海证券报'?['上海证券报','上海证券报·中国证券网']:[task.publisher];f.context.planValue=revised;const next=f.code('sectorNewsPlan(planValue)');assert.match(next,/接受来源标签：上海证券报 \/ 上海证券报·中国证券网/);assert.doesNotMatch(next,/旧版仅接受原名/);
  const v=view();v.documents[0].publisher_reported='上海证券报·中国证券网';v.tasks[0].failure_codes=['no_selected_publishers_in_bounded_results'];v.gaps=[{code:'verified_empty'},{code:'no_selected_candidates_in_observed_bounded_run'}];f.context.value=v;const receipt=f.code('sectorNewsRun(value.run,value)');assert.match(receipt,/上海证券报·中国证券网/);assert.match(receipt,/未命中冻结计划接受的来源标签/);assert.match(receipt,/不代表这些媒体没有发布相关新闻/);assert.match(receipt,/有界检索返回空列表/);assert.match(receipt,/原始响应仍保留，不代表没有相关新闻/);
  f.context.doc={...v.documents[0],body:'保存文字'};assert.match(f.code('sectorNewsDocumentHTML(doc)'),/接口报告来源<\/dt><dd>上海证券报·中国证券网 · 归属待核/);
});

test('automatic opening restores once while explicit refresh rereads the newest matching batch without collecting or changing a plan',async()=>{
  const older=sectorView('semiconductor','semi-old','2026-10-18T11:00:00+08:00'),newest=sectorView('semiconductor','semi-new','2026-10-19T11:00:00+08:00'),other=sectorView('low_altitude','low-new','2026-10-19T12:00:00+08:00');
  const c=catalogue();c.recent_runs=[older.run,other.run,newest.run];
  const values=new Map([older,newest,other].map(value=>[value.run.run_id,value]));
  const f=fixture((url,args)=>{if(url.endsWith('/catalogue'))return c;if(url.endsWith('/view'))return values.get(args.run_id);throw Error('An automatic read attempted '+url)});
  await f.open();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'semi-new');
  assert.deepEqual(f.calls.filter(c=>c.url.endsWith('/view')).map(c=>c.args),[{run_id:'semi-new'}]);
  assert.match(f.host.innerHTML,/资讯简报/);assert.match(f.host.innerHTML,/半导体保存材料/);assert.doesNotMatch(f.host.innerHTML,/低空经济保存材料/);
  await f.click('[data-sector-hide]');await f.open();await f.click('[data-sector-catalogue]');await flush();
  assert.equal(f.calls.filter(c=>c.url.endsWith('/view')).length,2);assert.equal(f.code('sectorNewsDesk.plan'),null);
  assert.equal(f.calls.filter(c=>/\/(start|preview|import)$/.test(c.url)).length,0);
});

test('switching sectors restores its own latest saved result and ignores a slower previous response',async()=>{
  const pending=deferred(),semi=sectorView('semiconductor','semi-new'),low=sectorView('low_altitude','low-new'),c=catalogue();c.recent_runs=[semi.run,low.run];
  const f=fixture((url,args)=>{if(url.endsWith('/catalogue'))return c;if(url.endsWith('/view'))return args.run_id==='semi-new'?pending.promise:low;throw Error('Unexpected automatic endpoint '+url)});
  const opening=f.open();await flush();assert.deepEqual(f.calls.filter(c=>c.url.endsWith('/view')).map(c=>c.args.run_id),['semi-new']);
  f.code("sectorNewsSelect('low_altitude')");await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'low-new');assert.match(f.host.innerHTML,/低空经济保存材料/);
  pending.resolve(semi);await opening;await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'low-new');assert.doesNotMatch(f.host.innerHTML,/半导体保存材料/);
  assert.equal(f.calls.filter(c=>/\/(start|preview|import)$/.test(c.url)).length,0);assert.equal(f.timers.size,0);
});

test('an unreadable latest result is not retried automatically, but an explicit read refresh is allowed',async()=>{
  const v=sectorView('semiconductor','semi-new'),c=catalogue();c.recent_runs=[v.run];
  let reads=0;const f=fixture((url)=>{if(url.endsWith('/catalogue'))return c;if(url.endsWith('/view')){reads++;throw Error('已存结果暂不可读')}throw Error('Unexpected endpoint '+url)});
  await f.open();await flush();assert.equal(reads,1);assert.match(f.host.innerHTML,/已存结果暂不可读/);
  await f.click('[data-sector-hide]');await f.open();await flush();assert.equal(reads,1);
  await f.click('[data-sector-catalogue]');await flush();assert.equal(reads,2);
  await f.click('[data-sector-run]',{sectorRun:'semi-new'});assert.equal(reads,3);assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,0);
});

test('candidate-only briefs retain original titles and reported dates without inventing a factual daily',()=>{
  const f=fixture(),v=sectorView('semiconductor','candidate-only');
  Object.assign(v.coverage,{captured_text_count:0,dated_count:0,in_window_count:0});Object.assign(v.documents[0],{title:'某企业将新增岗位',body_hash:null,body_char_count:0,body_status:'missing',published_at:null,published_at_reported:'2026-10-19T09:00:00+08:00',window_status:'unknown',search_excerpt:'接口摘录：未来或增加岗位'});
  f.context.value=v;const html=f.code('sectorNewsBrief(value.run,value,{sector_id:"semiconductor",label:"半导体"})');
  assert.match(html,/当日线索/);assert.match(html,/正文尚未取得，暂不生成事实摘要/);assert.match(html,/某企业将新增岗位/);assert.match(html,/接口报时，未核/);assert.match(html,/检索摘要 · 尚未核对正文/);
  assert.doesNotMatch(html,/（日期已核）|AI总结|已核实事实|事实摘要已生成|本日重大事件|今日重大事件/);
});

test('editorial result text is always escaped and unsafe or credentialed links are not active',()=>{
  const f=fixture(),v=sectorView('semiconductor','<run>');Object.assign(v.run.profile,{label:'<svg onload=bad()>'});
  Object.assign(v.documents[0],{document_id:'" onclick="bad()',title:'<img src=x onerror=bad()>',publisher_reported:'<script>publisher()</script>',published_at:null,published_at_reported:'2026-10-19T09:00:00+08:00',body_status:'missing',body_char_count:0,search_excerpt:'<iframe src=bad()>',url:'javascript:bad()'});
  Object.assign(v.coverage,{captured_text_count:0,dated_count:0});f.context.value=v;
  const html=f.code('sectorNewsBrief(value.run,value,{label:"<em>板块</em>"})');
  assert.match(html,/&lt;img src=x onerror=bad\(\)&gt;/);assert.match(html,/&lt;script&gt;publisher\(\)&lt;\/script&gt;/);assert.ok(html.includes(esc(v.documents[0].search_excerpt)));
  assert.doesNotMatch(html,/<img|<script|<iframe|<svg|href="javascript:|onclick="bad\(\)/);
  assert.equal(f.code('sectorNewsSafeLink("https://user:pass@example.test/path")'),'');
});

test('the result appears before closed process details while manual actions remain reachable',async()=>{
  const value=sectorView('semiconductor','semi-new'),c=catalogue();c.recent_runs=[value.run];
  const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/view')?value:{plan:plan(args.sector_id)});await f.open();await flush();
  const html=f.host.innerHTML;const briefAt=html.indexOf('资讯简报'),settingsAt=html.indexOf('采集设置'),receiptAt=html.indexOf('采集记录与缺口');
  assert.ok(briefAt>=0&&settingsAt>briefAt&&receiptAt>briefAt);
  const details=[...html.matchAll(/<details\b([^>]*)><summary>([^<]*)<\/summary>/g)];
  for(const label of ['采集设置','采集记录与缺口']){const section=details.find(match=>match[2]===label);assert.ok(section,'missing '+label);assert.doesNotMatch(section[1],/\bopen(?:\s|=|$)/)}
  assert.match(html,/data-sector-import/);assert.match(html,/data-sector-preview/);await f.click('[data-sector-preview]');assert.match(f.host.innerHTML,/data-sector-start/);assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,0);
});

test('today uses Shanghai publication day, never collection time or the browser timezone',()=>{
  const f=fixture(),v=sectorView('semiconductor','dated-run');v.run.started_at='2026-10-19T11:00:00+08:00';
  const base=v.documents[0];v.documents=[
    {...base,document_id:'china-today',title:'北京时间今日的资讯',published_at:'2026-10-18T16:30:00Z'},
    {...base,document_id:'old-publication',title:'昨日旧文不充当今日资讯',published_at:'2026-10-18T15:59:00Z',captured_at:'2026-10-19T10:00:00+08:00'},
    {...base,document_id:'tomorrow',title:'次日资讯不提前出现',published_at:'2026-10-19T16:30:00Z'},
    {...base,document_id:'naive-date',title:'无时区日期不猜测为今日',published_at:'2026-10-19T09:00:00'},
    {...base,document_id:'unknown-date',title:'只有今日采集时间的未知日期材料',published_at:null,published_at_reported:null,captured_at:'2026-10-19T10:00:00+08:00'},
    {...base,document_id:'conflicting-date',title:'已核旧日期优先于今日接口报时',published_at:'2026-10-18T12:00:00+08:00',published_at_reported:'2026-10-19T09:00:00+08:00'}
  ];f.context.value=v;const html=f.code('sectorNewsBrief(value.run,value,{label:"半导体"})');
  assert.match(html,/北京时间今日的资讯/);assert.doesNotMatch(html,/昨日旧文不充当今日资讯|次日资讯不提前出现|无时区日期不猜测为今日|只有今日采集时间的未知日期材料|已核旧日期优先于今日接口报时/);assert.match(html,/2026[年\/-]10[月\/-]19|2026-10-19/);
});

test('an old latest batch stays historical and cannot supply a fresh daily headline',()=>{
  const f=fixture(),v=sectorView('semiconductor','old-only','2026-10-18T10:00:00+08:00');v.documents[0].published_at='2026-10-18T09:00:00+08:00';v.documents[0].title='昨天的保存正文';f.context.value=v;
  const html=f.code('sectorNewsBrief(value.run,value,{label:"半导体"})');assert.match(html,/今日暂无已取得正文的资讯/);assert.doesNotMatch(html,/昨天的保存正文/);
  const receipt=f.code('sectorNewsRun(value.run,value)');assert.match(receipt,/昨天的保存正文/);assert.match(receipt,/2026-10-18T09:00:00\+08:00/);
});

test('discovery binding only restores already-saved matching results and repeated binding stays read-only',async()=>{
  const value=sectorView('semiconductor','discovery-saved'),c=catalogue();c.recent_runs=[value.run];
  const f=fixture((url,args)=>{if(url.endsWith('/catalogue'))return c;if(url.endsWith('/view'))return value;throw Error('Discovery attempted mutation '+url)});
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();
  assert.equal(f.code('sectorNewsDesk.run.run_id'),'discovery-saved');assert.match(f.host.innerHTML,/半导体保存材料/);
  await f.code('bindSectorNewsBrief()');await flush();assert.equal(f.calls.filter(c=>c.url.endsWith('/view')).length,1);assert.equal(f.calls.filter(c=>/\/(start|preview|import)$/.test(c.url)).length,0);
});

test('late readonly restoration cannot erase a user-requested task preview',async()=>{
  const pending=deferred(),value=sectorView('semiconductor','saved-slow'),c=catalogue();c.recent_runs=[value.run];
  const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/view')?pending.promise:url.endsWith('/preview')?{plan:plan(args.sector_id,'explicit-plan')}:Promise.reject(Error('Unexpected '+url)));
  const opening=f.open();await flush();await f.click('[data-sector-preview]');assert.equal(f.code('sectorNewsDesk.plan.plan_id'),'explicit-plan');
  pending.resolve(value);await opening;await flush();assert.equal(f.code('sectorNewsDesk.plan.plan_id'),'explicit-plan');assert.equal(f.code('sectorNewsDesk.run'),null);assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,0);
});

test('a refreshed saved catalogue can replace an older result with a genuinely newer matching run',async()=>{
  const older=sectorView('semiconductor','semi-old','2026-10-19T09:00:00+08:00'),newer=sectorView('semiconductor','semi-new','2026-10-19T11:00:00+08:00'),c=catalogue();c.recent_runs=[older.run];
  const f=fixture((url,args)=>url.endsWith('/catalogue')?c:args.run_id==='semi-new'?newer:older);await f.open();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'semi-old');
  c.recent_runs=[newer.run,older.run];await f.click('[data-sector-catalogue]');await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'semi-new');
  assert.deepEqual(f.calls.filter(c=>c.url.endsWith('/view')).map(c=>c.args.run_id),['semi-old','semi-new']);assert.equal(f.calls.filter(c=>/\/(start|preview|import)$/.test(c.url)).length,0);
});

test('switching back after a late saved-result response restores that sector without another automatic request',async()=>{
  const pending=deferred(),semi=sectorView('semiconductor','semi-slow'),low=sectorView('low_altitude','low-ready'),c=catalogue();c.recent_runs=[semi.run,low.run];
  const f=fixture((url,args)=>url.endsWith('/catalogue')?c:args.run_id==='semi-slow'?pending.promise:low);const opening=f.open();await flush();
  f.code("sectorNewsSelect('low_altitude')");await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'low-ready');pending.resolve(semi);await opening;await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'low-ready');
  f.code("sectorNewsSelect('semiconductor')");await flush();assert.equal(f.code('sectorNewsDesk.run?.run_id'),'semi-slow');assert.equal(f.calls.filter(c=>c.url.endsWith('/view')&&c.args.run_id==='semi-slow').length,1);assert.equal(f.calls.filter(c=>c.url.endsWith('/start')).length,0);
});

test('refresh may advance a completed plan result while preserving the plan, but cannot replace an unexecuted preview or active run',async()=>{
  const older=sectorView('semiconductor','semi-completed','2026-10-19T09:00:00+08:00'),newer=sectorView('semiconductor','semi-next','2026-10-19T11:00:00+08:00'),latest=sectorView('semiconductor','semi-latest','2026-10-19T12:00:00+08:00'),c=catalogue();c.recent_runs=[older.run];
  const values=new Map([older,newer,latest].map(value=>[value.run.run_id,value]));const f=fixture((url,args)=>url.endsWith('/catalogue')?c:values.get(args.run_id));
  await f.open();await flush();f.context.heldPlan=plan('semiconductor',older.run.plan_id);f.code('sectorNewsDesk.plan=heldPlan');
  c.recent_runs=[newer.run,older.run];await f.click('[data-sector-catalogue]');await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'semi-next');assert.equal(f.code('sectorNewsDesk.plan===heldPlan'),true);
  assert.deepEqual(f.calls.filter(c=>c.url.endsWith('/view')).map(c=>c.args.run_id),['semi-completed','semi-next']);
  f.context.pendingPlan=plan('semiconductor','not-yet-executed');f.code('sectorNewsDesk.plan=pendingPlan');c.recent_runs=[latest.run,newer.run,older.run];
  await f.click('[data-sector-catalogue]');await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'semi-next');assert.equal(f.code('sectorNewsDesk.plan===pendingPlan'),true);assert.equal(f.calls.filter(c=>c.url.endsWith('/view')).length,2);
  f.code("sectorNewsDesk.plan=heldPlan;sectorNewsDesk.run.status='running'");await f.click('[data-sector-catalogue]');await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),'semi-next');assert.equal(f.code('sectorNewsDesk.run.status'),'running');assert.equal(f.code('sectorNewsDesk.plan===heldPlan'),true);assert.equal(f.calls.filter(c=>c.url.endsWith('/view')).length,2);assert.equal(f.calls.filter(c=>/\/(start|preview|import)$/.test(c.url)).length,0);
});

test('an already saved checked brief supplies the daily body excerpts, not a candidate summary or a fresh build',async()=>{
  const value=publishedView(),c=catalogue();c.recent_runs=[value.run];
  const f=fixture((url)=>url.endsWith('/catalogue')?c:value);await f.open();await flush();
  const html=f.host.innerHTML,brief=html.slice(html.indexOf('sector-brief-published'),html.indexOf('data-sector-fold="settings"'));
  assert.match(brief,/半导体ETF当日资讯/);assert.match(brief,/行业与产业链/);assert.match(brief,/晶圆𠮷工厂已经公布新增产能，但订单仍取决于客户需求。/);assert.match(brief,/原文摘读 · 日期已核/);assert.match(brief,/页面与接口日期核对通过/);assert.match(brief,/data-sector-brief-item="news-01"/);assert.doesNotMatch(brief,/不应进入已保存简报的检索摘要|检索摘要 · 尚未核对正文|已核实事实|AI总结/);
  assert.equal(f.calls.filter(call=>/\/(start|preview|import|publish|build)$/.test(call.url)).length,0);
});

test('saved brief scope, frozen evidence identity, checked day and quote binding must match the selected saved run',()=>{
  const changes=[v=>v.brief.run_id='foreign-run',v=>v.brief.sector_id='low_altitude',v=>v.brief.plan_id='foreign-plan',v=>v.brief.plan_hash='a'.repeat(64),v=>v.brief.hash='invalid',v=>v.brief.evidence_hash='b'.repeat(64),v=>v.brief.etf_tickers=['510300.SH'],v=>v.brief.sections[0].items[0].quotes[0].body_hash='a'.repeat(64),v=>v.brief.sections[0].items[0].quotes[0].quote='搜索摘要',v=>v.brief.sections[0].items[0].quotes[0].end=99999,v=>v.brief.sections[0].items[0].published_at='2026-10-19T10:00:00+08:00',v=>v.documents[0].page_search_minute_matches=false,v=>v.brief.sections[0].items[0].fact_independently_verified=true,v=>v.brief.sections=[null],v=>v.brief.sections[0].items=[null]];
  for(const change of changes){const f=fixture(),value=publishedView();change(value);f.context.value=value;assert.equal(f.code('sectorNewsSavedBrief(value.run,value)'),null);const html=f.code('sectorNewsBrief(value.run,value)');assert.doesNotMatch(html,/sector-brief-published|当天产业新闻标题/);assert.match(html,/已保存简报暂不可读/)}
});

test('saved editorial titles, group labels and original excerpts are escaped without stripping the original quote',()=>{
  const f=fixture(),value=publishedView(),item=value.brief.sections[0].items[0],quote='<script>原文并不是指令𠮷</script>';
  value.brief.title='<img src=x onerror=bad()>';value.brief.overview='<iframe src=bad()>概览';value.brief.sections[0].title='<svg>分类</svg>';Object.assign(item,{summary:quote});Object.assign(item.quotes[0],{quote,start:0,end:Array.from(quote).length});value.documents[0].body_char_count=100;f.context.value=value;
  const html=f.code('sectorNewsBrief(value.run,value)');assert.match(html,/sector-brief-published/);assert.match(html,/&lt;img src=x onerror=bad\(\)&gt;/);assert.ok(html.includes(esc(quote)));assert.doesNotMatch(html,/<img|<script|<iframe|<svg/);
});

test('a prior-day saved brief remains in folded history and never becomes the current daily result',()=>{
  const f=fixture(),value=publishedView('yesterday'),item=value.brief.sections[0].items[0];
  value.run.started_at='2026-10-18T11:00:00+08:00';value.brief.day='2026-10-18';value.brief.headline='仅属于昨天的已保存简报';value.documents[0].published_at='2026-10-18T09:00:00+08:00';item.published_at=value.documents[0].published_at;item.published_day=value.brief.day;
  f.context.value=value;f.context.c=catalogue();f.code('sectorNewsDesk.opened=true;sectorNewsDesk.catalogue=c;sectorNewsDesk.run=value.run;sectorNewsDesk.view=value');
  const today=f.code('sectorNewsBrief(value.run,value)');assert.doesNotMatch(today,/仅属于昨天的已保存简报|sector-brief-published/);assert.match(today,/今日暂无已取得正文的资讯/);
  const contents=f.code('sectorNewsContents()');assert.match(contents,/data-sector-fold="history-brief"\s*>/);assert.match(contents,/历史稿件，未作为今日更新/);assert.match(contents,/仅属于昨天的已保存简报/);assert.equal((contents.match(/id="sector-brief-title"/g)||[]).length,1);assert.equal((contents.match(/id="sector-brief-history-title"/g)||[]).length,1);
});

test('the original reader highlights a Unicode quote without losing a character and exposes original versus resolved links and publication clocks',()=>{
  const f=fixture(),value=publishedView(),doc=value.documents[0],quote=value.brief.sections[0].items[0].quotes[0];f.context.doc=doc;f.context.quote=quote;
  const html=f.code('sectorNewsDocumentHTML(doc,quote)');assert.match(html,/<mark class="sector-news-quote"[^>]*>晶圆𠮷工厂/);assert.match(html,/末段保留。/);assert.match(html,/原文摘读位置/);assert.match(html,/页面显示发布日期<\/dt><dd>2026-10-19 09:00/);assert.match(html,/页面与接口分钟核对<\/dt><dd>核对一致/);assert.match(html,/href="https:\/\/example.test\/news"/);assert.match(html,/href="https:\/\/example.test\/resolved"/);assert.match(html,/编辑日期<\/dt><dd>未取得；不以发布日期代替/);
  const body=html.match(/aria-label="完整保存文字">([\s\S]*?)<\/div>/)[1].replace(/<mark[^>]*>|<\/mark>/g,'');assert.equal(body,esc(doc.body));
});

test('opening a published excerpt reads its exact saved document and refuses a mismatched body anchor inside the owned modal',async()=>{
  const value=publishedView(),c=catalogue();c.recent_runs=[value.run];let mismatch=false;
  const f=fixture((url)=>url.endsWith('/catalogue')?c:url.endsWith('/view')?value:{document:{...value.documents[0],body:mismatch?'换成另一段正文':value.documents[0].body}});await f.open();await flush();
  await f.click('[data-sector-document]',{sectorDocumentRun:value.run.run_id,sectorDocument:value.documents[0].document_id,sectorBriefItem:'news-01'});assert.match(f.nodes.get('sector-news-document-1').innerHTML,/class="sector-news-quote"/);
  mismatch=true;await f.click('[data-sector-document]',{sectorDocumentRun:value.run.run_id,sectorDocument:value.documents[0].document_id,sectorBriefItem:'news-01'});const rejected=f.nodes.get('sector-news-document-2').innerHTML;assert.match(rejected,/原文摘读定位与保存正文不一致/);assert.doesNotMatch(rejected,/换成另一段正文/);assert.equal(f.calls.filter(call=>call.url.endsWith('/document')).length,2);assert.equal(f.calls.filter(call=>/\/(start|publish|build)$/.test(call.url)).length,0);
});

test('explicit refresh reads a newly published brief on the same finished run without repeating collection or altering reader state',async()=>{
  const value=publishedView(),c=catalogue();c.recent_runs=[value.run];let published=false,reads=0;const pending=deferred();
  const f=fixture((url)=>{if(url.endsWith('/catalogue'))return c;if(url.endsWith('/view')){reads++;if(reads>1)return pending.promise;const old=structuredClone(value);delete old.brief;return old}throw Error('Unexpected '+url)});await f.open();await flush();assert.doesNotMatch(f.host.innerHTML,/sector-brief-published/);
  f.nodes.set('preserved-reader',{innerHTML:'正文和选区未重绘'});const refreshing=f.click('[data-sector-catalogue]');await flush();await f.click('[data-sector-catalogue]');assert.equal(reads,2);pending.resolve(value);await refreshing;await flush();assert.match(f.host.innerHTML,/sector-brief-published/);assert.equal(f.nodes.get('preserved-reader').innerHTML,'正文和选区未重绘');assert.equal(f.calls.filter(call=>/\/(start|preview|publish|build)$/.test(call.url)).length,0);assert.equal(f.timers.size,0);
});

test('new frozen article and request budgets distinguish articles from redirect-inclusive page requests, retaining old plan wording',()=>{
  const f=fixture(),value=plan();Object.assign(value.limits,{max_article_candidates_per_task:2,max_body_requests_per_task:4,max_body_requests:16});f.context.value=value;
  const html=f.code('sectorNewsPlan(value)');assert.match(html,/每报最多尝试 2 篇正文，最多 4 次正文页面请求（含跳转）；总计最多 16 次正文页面请求/);assert.doesNotMatch(html,/每报最多读取 4 篇正文/);assert.match(f.code('sectorNewsErrorText("article_candidate_budget_exhausted")'),/达到本轮文章数量上限/);
  delete value.limits.max_article_candidates_per_task;value.limits.max_body_requests_per_task=2;value.limits.max_body_requests=8;assert.match(f.code('sectorNewsPlan(value)'),/每报最多读取 2 篇正文，总计最多 8 次正文读取/);
});

test('reviewed summaries have their own label and source action without being presented as verbatim excerpts',()=>{
  const f=fixture(),value=reviewedView();f.context.value=value;const html=f.code('sectorNewsBrief(value.run,value)');
  assert.match(html,/sector-brief-published/);assert.match(html,/data-sector-summary-kind="reviewed_source_summary"/);assert.match(html,/来源综述 · 日期已核/);assert.match(html,/工厂披露扩产进展，后续兑现仍取决于客户需求。/);assert.match(html,/查看引文与来源/);assert.doesNotMatch(html,/原文摘读 · 日期已核|晶圆𠮷工厂已经公布新增产能|不应进入已保存简报的检索摘要/);
  assert.equal(f.code('sectorNewsSavedBrief(value.run,value)?.generation_mode'),'reviewed_source_summary');
});

test('reviewed summaries require explicit editor boundaries and bounded rewritten text and source quote at both levels',()=>{
  const changes=[v=>delete v.brief.reviewer,v=>v.brief.reviewer='model',v=>v.brief.semantic_support_automatically_certified=true,v=>delete v.brief.review_reason,v=>v.brief.overview='综'.repeat(501),v=>delete v.brief.sections[0].items[0].reviewer,v=>v.brief.sections[0].items[0].semantic_support_automatically_certified=true,v=>v.brief.sections[0].items[0].summary_kind='verbatim_saved_text_excerpt',v=>v.brief.sections[0].items[0].summary='述'.repeat(401),v=>{const q=v.brief.sections[0].items[0].quotes[0];q.quote='长'.repeat(26);q.end=q.start+26;v.documents[0].body_char_count=100}];
  for(const change of changes){const f=fixture(),value=reviewedView();change(value);f.context.value=value;assert.equal(f.code('sectorNewsSavedBrief(value.run,value)'),null)}
});

test('reviewed source reader renders only a checked short quote and provenance, with no full body or generated summary treated as source',()=>{
  const f=fixture(),value=reviewedView(),doc=value.documents[0],quote=value.brief.sections[0].items[0].quotes[0];f.context.doc=doc;f.context.quote=quote;
  const html=f.code('sectorNewsDocumentHTML(doc,quote,{excerptOnly:true})');assert.match(html,/data-sector-source-kind="reviewed_summary_source"/);assert.match(html,/原文短引/);assert.match(html,/晶圆𠮷工厂已经公布新增产能/);assert.match(html,/资讯卡片为编辑综述/);assert.match(html,/请打开来源页面阅读全文/);assert.match(html,/href="https:\/\/example.test\/news"/);assert.match(html,/d{64}/);
  assert.doesNotMatch(html,/末段保留。|但订单仍取决于客户需求|工厂披露扩产进展|不应进入已保存简报的检索摘要|aria-label="完整保存文字"|class="sector-news-original"|data-note-|data-record-chat|evidence-reading-body|tracking-reading-body/);
  quote.quote='长'.repeat(26);quote.start=0;quote.end=26;doc.body=quote.quote;assert.throws(()=>f.code('sectorNewsDocumentHTML(doc,quote,{excerptOnly:true})'),/来源短引超过展示上限/);
});

test('reviewed-summary source action uses its quote-only reader and remains read-only',async()=>{
  const value=reviewedView(),c=catalogue();c.recent_runs=[value.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/view')?value:{document:value.documents[0]});await f.open();await flush();
  await f.click('[data-sector-document]',{sectorDocumentRun:value.run.run_id,sectorDocument:value.documents[0].document_id,sectorBriefItem:'news-01'});const html=f.nodes.get('sector-news-document-1').innerHTML;assert.match(html,/sector-news-source-quote/);assert.doesNotMatch(html,/末段保留。|工厂披露扩产进展|完整保存文字/);assert.equal(f.calls.filter(call=>call.url.endsWith('/document')).length,1);assert.equal(f.calls.filter(call=>/\/(start|publish|build|create)$/.test(call.url)).length,0);
});

test('reviewed summary HTML and short quote are escaped independently without altering the Unicode anchor',()=>{
  const f=fixture(),value=reviewedView(),doc=value.documents[0],item=value.brief.sections[0].items[0],quote=item.quotes[0];item.summary='<img onerror=bad()>编辑综述';doc.body='前文\n<script>原文𠮷</script>\n完整后文';doc.body_char_count=Array.from(doc.body).length;Object.assign(quote,{start:3,end:3+Array.from('<script>原文𠮷</script>').length,quote:'<script>原文𠮷</script>'});f.context.value=value;f.context.doc=doc;f.context.quote=quote;
  const brief=f.code('sectorNewsBrief(value.run,value)'),reader=f.code('sectorNewsDocumentHTML(doc,quote,{excerptOnly:true})');assert.match(brief,/&lt;img onerror=bad\(\)&gt;编辑综述/);assert.doesNotMatch(brief,/<img/);assert.ok(reader.includes(esc(quote.quote)));assert.doesNotMatch(reader,/<script|完整后文|编辑综述<\/mark>/);
});

test('web page publication dates support honest day precision without fabricated midnight or provider comparison',()=>{
  const f=fixture(),value=webReviewedView();f.context.value=value;f.context.doc=value.documents[0];
  assert.equal(f.code('sectorNewsSavedBrief(value.run,value)?.generation_mode'),'reviewed_source_summary');
  const html=f.code('sectorNewsBrief(value.run,value)');assert.match(html,/sector-brief-published/);assert.match(html,/2026-10-19（北京时间 · 页面日期已核，具体时分未取得）/);assert.doesNotMatch(html,/00:00|页面与接口日期核对通过|日期未核/);
  const reader=f.code('sectorNewsDocumentHTML(doc,value.brief.sections[0].items[0].quotes[0],{excerptOnly:true})');assert.match(reader,/页面原始日期/);assert.match(reader,/2026年10月19日/);assert.match(reader,/日期文字位置/);assert.match(reader,/原页面文字 SHA-256/);assert.match(reader,/a{64}/);assert.match(reader,/data-sector-fold="reader-metadata"\s*>/);assert.doesNotMatch(reader,/接口报告来源|接口原始日期|页面与接口分钟核对|00:00/);
});

test('web date contract rejects missing evidence, altered source hashes, a fabricated day clock and stale publication day',()=>{
  const changes=[v=>delete v.documents[0].publication_contract,v=>delete v.brief.sections[0].items[0].source_kind,v=>v.documents[0].publication_verification_status='search_snippet_only',v=>v.documents[0].raw_sha256='b'.repeat(64),v=>delete v.documents[0].raw_sha256,v=>v.documents[0].publication_evidence.end++,v=>v.documents[0].publication_evidence.kind='edited',v=>v.documents[0].publication_evidence.raw_page_sha256='invalid',v=>v.documents[0].publication_evidence.timezone='UTC',v=>v.documents[0].source_identity_status='original_verified',v=>v.brief.sections[0].items[0].publication_evidence.display='2026年10月18日',v=>v.documents[0].published_at='2026-10-19T00:00:00+08:00',v=>v.documents[0].published_date='2026-10-18',v=>v.brief.sections[0].items[0].published_date='2026-10-18',v=>v.documents[0].page_search_minute_matches=true];
  for(const change of changes){const f=fixture(),value=webReviewedView();change(value);f.context.value=value;assert.equal(f.code('sectorNewsSavedBrief(value.run,value)'),null)}
  const f=fixture(),legacy=reviewedView();legacy.documents[0].page_search_minute_matches=null;f.context.legacy=legacy;assert.equal(f.code('sectorNewsSavedBrief(legacy.run,legacy)'),null,'New web contract must not relax the old provider-minute gate');
});

test('web minute precision keeps its source time and a prior-day date-only page remains historical',()=>{
  const f=fixture(),minute=webReviewedView('web-minute','minute');f.context.value=minute;assert.match(f.code('sectorNewsBrief(value.run,value)'),/2026-10-19 09:18（北京时间 · 来源页面日期已核）/);
  const old=webReviewedView('web-yesterday');old.brief.day='2026-10-18';old.documents[0].published_date='2026-10-18';old.documents[0].publication_evidence.display='2026年10月18日';old.brief.sections[0].items[0].publication_evidence.display='2026年10月18日';old.brief.sections[0].items[0].published_date='2026-10-18';old.brief.sections[0].items[0].published_day='2026-10-18';f.context.old=old;
  assert.doesNotMatch(f.code('sectorNewsBrief(old.run,old)'),/sector-brief-published/);assert.equal(f.code('sectorNewsSavedBrief(old.run,old,{},"2026-10-18")?.day'),'2026-10-18');
});

test('mixed web evidence and carried prior documents preserve their separate publication contracts in a new run',()=>{
  const f=fixture(),value=webReviewedView(),legacy=reviewedView('prior-source'),old=legacy.documents[0],item=legacy.brief.sections[0].items[0];
  old.document_id='inherited-doc';old.inherited_from={run_id:legacy.run.run_id,document_id:'prior-doc',body_hash:old.body_hash};item.item_id='news-02';Object.assign(item.quotes[0],{run_id:value.run.run_id,document_id:old.document_id});value.documents.push(old);value.brief.sections[0].items.push(item);value.brief.coverage.included_article_count=2;f.context.value=value;f.context.doc=old;
  assert.equal(f.code('sectorNewsSavedBrief(value.run,value)?.coverage.included_article_count'),2);const html=f.code('sectorNewsBrief(value.run,value)');assert.match(html,/来源页面日期已核|页面日期已核/);assert.match(html,/页面与接口日期核对通过/);assert.match(f.code('sectorNewsDocumentHTML(doc)'),/沿用已保存原文及其原日期口径/);
  old.page_search_minute_matches=null;assert.equal(f.code('sectorNewsSavedBrief(value.run,value)'),null);
});

test('opening web reviewed source quotes stays read-only and uses exact Unicode source anchors',async()=>{
  const value=webReviewedView(),c=catalogue();c.recent_runs=[value.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/view')?value:{document:value.documents[0]});await f.open();await flush();await f.click('[data-sector-document]',{sectorDocumentRun:value.run.run_id,sectorDocument:value.documents[0].document_id,sectorBriefItem:'news-01'});
  const html=f.nodes.get('sector-news-document-1').innerHTML;assert.match(html,/晶圆𠮷工厂已经公布新增产能/);assert.match(html,/sector-news-source-quote/);assert.match(html,/具体时分未取得/);assert.doesNotMatch(html,/末段保留。|完整保存文字/);assert.equal(f.calls.filter(call=>/\/(start|publish|publish-reviewed|build|create|import)$/.test(call.url)).length,0);
});

test('discovery checks online configuration without a paid start and preserves its existing saved daily result',async()=>{
  const old=webReviewedView(),c=catalogue();c.recent_runs=[old.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():old);
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();assert.match(f.host.innerHTML,/搜索并生成日报/);assert.doesNotMatch(f.host.innerHTML,/data-sector-discovery-more|检查配置|迁入本机来源清单/);assert.match(f.code('sectorNewsOnlinePanel(sectorNewsProfile(),{settings:true})'),/在线搜索已就绪.*DeepSeek官方搜索与网页读取/);assert.doesNotMatch(f.host.innerHTML,/迁入本机来源清单|采集记录与缺口/);assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,0);
  await f.code('bindSectorNewsBrief()');assert.equal(f.calls.filter(c=>c.url.endsWith('/online/status')).length,1);
});

test('missing configuration and unsupported sector never submit a model task or erase saved articles',async()=>{
  const config={...onlineConfiguration(),configured:false,missing:['DEEPSEEK_API_KEY'],env_path:'C:/路径/<env>.local'},old=webReviewedView(),c=catalogue();c.recent_runs=[old.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?config:old);await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');assert.match(f.host.innerHTML,/DEEPSEEK_API_KEY/);assert.match(f.host.innerHTML,/&lt;env&gt;\.local/);assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,0);
  config.configured=true;config.missing=[];await f.click('[data-sector-online-config]');f.code("sectorNewsSelect('low_altitude')");await flush();await f.click('[data-sector-online-start]');assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,0);assert.match(f.host.innerHTML,/其他板块尚未接通/);
});

test('online generation starts once on explicit click, blocks concurrent starts and leaves prior content until completion',async()=>{
  const pending=deferred(),old=webReviewedView(),c=catalogue();c.recent_runs=[old.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?pending.promise:old);await f.open();await f.click('[data-sector-online-config]');const starting=f.click('[data-sector-online-start]');await f.click('[data-sector-online-start]');assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,1);assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);assert.match(f.host.innerHTML,/正在搜索并生成…/);
  pending.resolve({job:onlineJob()});await starting;await f.click('[data-sector-online-start]');assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,1);assert.equal(f.timers.size,1);
});

test('uncertain online start keeps its request identity for explicit reconciliation without automatic retry',async()=>{
  let starts=0;const f=fixture(url=>url.endsWith('/catalogue')?catalogue():url.endsWith('/online/status')?onlineConfiguration():(++starts===1?Promise.reject(Error('连接中断')):{job:onlineJob()}));await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');assert.equal(f.timers.size,0);assert.match(f.host.innerHTML,/核对上次生成请求/);assert.equal(starts,1);await f.click('[data-sector-online-start]');const requests=f.calls.filter(c=>c.url.endsWith('/online/start'));assert.equal(requests.length,2);assert.deepEqual(requests[0].args,requests[1].args);assert.equal(f.timers.size,1);
});

test('online progress reads stop after a transport failure and manual reconciliation never restarts generation',async()=>{
  let reads=0;const f=fixture(url=>url.endsWith('/catalogue')?catalogue():url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?{job:onlineJob()}:(++reads===1?Promise.reject(Error('暂不可读')):{job:onlineJob('failed')}));await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');await f.timer();await flush();assert.equal(f.timers.size,0);assert.match(f.host.innerHTML,/已停止自动核对/);await f.timer();assert.equal(reads,1);await f.click('[data-sector-online-check]',{sectorOnlineCheck:onlineJob().job_id});assert.equal(reads,2);assert.match(f.host.innerHTML,/本次未完成/);assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,1);
});

test('a completed online task refreshes exactly its valid machine brief while preserving the RSS reader and draft',async()=>{
  const old=webReviewedView(),next=machineView(),c=catalogue();c.recent_runs=[old.run];const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?{job:onlineJob()}:url.endsWith('/online/job')?{job:onlineJob('completed',next)}:args.run_id===next.run.run_id?next:old);await f.open();await f.click('[data-sector-online-config]');f.nodes.set('subscription-reading-body',{innerHTML:'原阅读正文及选区'});f.nodes.set('context-chat-input',{value:'未发送草稿'});
  await f.click('[data-sector-online-start]');await f.timer();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),next.run.run_id);assert.match(f.host.innerHTML,/在线生成的新日报/);assert.match(f.host.innerHTML,/AI综述 · 页面日期已核/);assert.match(f.host.innerHTML,/页面日期已核/);assert.match(f.host.innerHTML,/查看已生成日报/);assert.equal(f.nodes.get('subscription-reading-body').innerHTML,'原阅读正文及选区');assert.equal(f.nodes.get('context-chat-input').value,'未发送草稿');assert.equal(f.timers.size,0);assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,1);
});

test('a completed task with mismatched saved result never replaces the prior daily brief',async()=>{
  const old=webReviewedView(),wrong=machineView();wrong.brief.sections[0].items[0].reviewer='codex_editor';const c=catalogue();c.recent_runs=[old.run];const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?{job:onlineJob()}:url.endsWith('/online/job')?{job:onlineJob('completed')}:args.run_id===wrong.run.run_id?wrong:old);await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');await f.timer();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);assert.match(f.host.innerHTML,/原有日报保留/);assert.doesNotMatch(f.host.innerHTML,/在线生成的新日报/);assert.equal(f.timers.size,0);
});

test('late completion is cached without replacing a different selected sector or a new explicit preview',async()=>{
  const pending=deferred(),old=webReviewedView(),next=machineView(),c=catalogue();c.recent_runs=[old.run];const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?{job:onlineJob()}:url.endsWith('/online/job')?{job:onlineJob('completed',next)}:args.run_id===next.run.run_id?pending.promise:old);await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');await f.timer();f.code("sectorNewsSelect('low_altitude')");pending.resolve(next);await flush();await flush();assert.equal(f.code('sectorNewsDesk.sectorId'),'low_altitude');assert.equal(f.code('sectorNewsDesk.run'),null);assert.equal(f.code('sectorNewsOnlineDesk.jobs.get("'+onlineJob().job_id+'").view.run.run_id'),next.run.run_id);assert.doesNotMatch(f.host.innerHTML,/在线生成的新日报/);
});

test('known online tasks pause their read-only polling while hidden and resume without submitting start',async()=>{
  const f=fixture(()=>({job:onlineJob()}));f.context.job=onlineJob();f.code('sectorNewsOnlineTrackJob(job)');assert.equal(f.timers.size,1);f.context.document.hidden=true;f.emit('visibilitychange',{});assert.equal(f.timers.size,0);f.context.document.hidden=false;f.emit('visibilitychange',{});assert.equal(f.timers.size,1);await f.timer();assert.equal(f.calls.filter(c=>c.url.endsWith('/online/job')).length,1);assert.equal(f.calls.filter(c=>c.url.endsWith('/online/start')).length,0);
});

test('machine briefs require the machine run, reviewer and date contracts and never claim a Codex editorial review',()=>{
  const f=fixture(),value=machineView();f.context.value=value;assert.equal(f.code('sectorNewsSavedBrief(value.run,value)?.generation_mode'),'machine_source_summary');const html=f.code('sectorNewsBrief(value.run,value)');assert.match(html,/AI综述 · 页面日期已核/);assert.doesNotMatch(html,/来源综述 · 日期已核|codex_editor/);
  for(const mutate of [v=>v.run.collection_kind='codex_web_search_reviewed_import',v=>v.brief.reviewer='codex_editor',v=>v.brief.sections[0].items[0].reviewer='codex_editor',v=>v.documents[0].publication_contract='sector-web-publication-review-v1',v=>v.brief.sections[0].items[0].semantic_support_automatically_certified=true]){const broken=machineView();mutate(broken);f.context.broken=broken;assert.equal(f.code('sectorNewsSavedBrief(broken.run,broken)'),null)}
  f.context.doc=value.documents[0];f.context.quote=value.brief.sections[0].items[0].quotes[0];const reader=f.code('sectorNewsDocumentHTML(doc,quote,{excerptOnly:true,machineSummary:true})');assert.match(reader,/AI综述，仍需语义复核/);assert.doesNotMatch(reader,/资讯卡片为编辑综述|完整保存文字|网页原文复核归档/);
});

test('discovery caches a completed known job and asks the reader to open it without replacing the active edition',async()=>{
  const pending=deferred(),old=webReviewedView(),next=machineView(),c=catalogue();c.recent_runs=[old.run];const config={...onlineConfiguration(),latest_job:onlineJob()};
  const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?config:url.endsWith('/online/job')?{job:onlineJob('completed',next)}:args.run_id===next.run.run_id?next:pending.promise);f.code("page='subscriptions';sectorNewsPanel({discovery:true})");const opening=f.code('bindSectorNewsBrief()');await flush();pending.resolve(old);await opening;assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);await f.timer();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);assert.match(f.host.innerHTML,/查看新日报/);await f.click('[data-sector-online-open]',{sectorOnlineOpen:onlineJob().job_id});assert.equal(f.code('sectorNewsDesk.run.run_id'),next.run.run_id);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);
});

test('a user-selected pending preview blocks online auto-projection until the user explicitly opens the completed result',async()=>{
  const old=webReviewedView(),next=machineView(),c=catalogue();c.recent_runs=[old.run];const f=fixture((url,args)=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?{job:onlineJob()}:url.endsWith('/online/job')?{job:onlineJob('completed',next)}:url.endsWith('/preview')?{plan:plan('semiconductor','user-preview')}:args.run_id===next.run.run_id?next:old);await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');await f.click('[data-sector-preview]');await f.timer();await flush();assert.equal(f.code('sectorNewsDesk.plan.plan_id'),'user-preview');assert.equal(f.code('sectorNewsDesk.run'),null);
  await f.click('[data-sector-online-open]',{sectorOnlineOpen:onlineJob().job_id});assert.equal(f.code('sectorNewsDesk.run.run_id'),next.run.run_id);assert.equal(f.code('sectorNewsDesk.plan'),null);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,1);
});

test('readonly opening and refresh prefer the validated published run over a newer imported run without a published brief',async()=>{
  const published=webReviewedView('sector-run-'+'3'.repeat(32)),unpublished=sectorView('semiconductor','sector-run-'+'4'.repeat(32),'2026-10-19T11:10:00+08:00'),c=catalogue();c.recent_runs=[unpublished.run,published.run];c.latest_published_runs={semiconductor:published.run};
  const handler=(url,args)=>url.endsWith('/catalogue')?c:args.run_id===published.run.run_id?published:unpublished;
  const f=fixture(handler);await f.open();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),published.run.run_id);assert.deepEqual(f.calls.filter(call=>call.url.endsWith('/view')).map(call=>call.args.run_id),[published.run.run_id]);assert.match(f.host.innerHTML,new RegExp('data-sector-run="'+unpublished.run.run_id+'"'));
  await f.click('[data-sector-run]',{sectorRun:unpublished.run.run_id});assert.equal(f.code('sectorNewsDesk.run.run_id'),unpublished.run.run_id,'explicit batch browsing is allowed');await f.click('[data-sector-catalogue]');assert.equal(f.code('sectorNewsDesk.run.run_id'),published.run.run_id);
  const reopened=fixture(handler);await reopened.open();await flush();assert.equal(reopened.code('sectorNewsDesk.run.run_id'),published.run.run_id);assert.equal(reopened.calls.some(call=>call.url.endsWith('/view')&&call.args.run_id===unpublished.run.run_id),false);
});

test('a no-new-material completion reads back the retained valid brief and never labels it a newly generated daily',async()=>{
  const old=webReviewedView('sector-run-'+'3'.repeat(32)),completed={...onlineJob('completed',old),no_new_material:true,message:'本次未发现新增可用材料，原日报已保留'},c=catalogue();c.recent_runs=[old.run];c.latest_published_runs={semiconductor:old.run};
  const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/online/start')?{job:onlineJob()}:url.endsWith('/online/job')?{job:completed}:old);await f.open();await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');await f.timer();await flush();assert.equal(f.code('sectorNewsDesk.run.run_id'),old.run.run_id);f.context.job=completed;const card=f.code('sectorNewsOnlineJobContent(job)');assert.match(card,/检查完成，原日报已保留/);assert.match(card,/查看保留的日报/);assert.doesNotMatch(card,/日报已生成|查看已生成日报/);assert.equal(f.code('sectorNewsDesk.catalogue.latest_published_runs.semiconductor.run_id'),old.run.run_id);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,1);
});

function dynamicNewsProfile(status='ready'){return {schema_version:'etf-news-profile-v1',sector_id:'etf-510300-sh',symbol:'510300.SH',label:'沪深300ETF',etf_tickers:['510300.SH'],theme_terms:['沪深300','宽基'],classification:{kind:'broad_market',label:'宽基'},status,profile_hash:'9'.repeat(64),holdings_basis:{status:'available',report_period_end:'2026-06-30',published_at:'2026-08-31',available_at:'2026-09-01',current_daily_portfolio:false},gaps:[]}}
function dynamicConfiguration(profile=dynamicNewsProfile()){return {...onlineConfiguration(),etf_symbol:profile.symbol,profile_label:profile.label,profile_status:profile.status,scope:{sector_ids:[profile.sector_id],etf_tickers:profile.etf_tickers}}}
function dynamicMachineView(){const value=machineView('sector-run-'+'7'.repeat(32)),profile=dynamicNewsProfile();value.run.profile=structuredClone(profile);value.run.sector_id=profile.sector_id;value.documents[0].title='宽基持仓公司报道';value.brief.sections[0].items[0].title=value.documents[0].title;Object.assign(value.brief,{schema_version:'sector-news-brief-v2',news_profile:structuredClone(profile),sector_id:profile.sector_id,etf_tickers:profile.etf_tickers,title:'沪深300ETF当日资讯'});return value}

test('a watched broad-market ETF gets its own configuration, explicit generation and frozen job label',async()=>{
 const profile=dynamicNewsProfile(),c=catalogue();c.profiles.push(profile);const job={...onlineJob(),sector_id:profile.sector_id,etf_symbol:profile.symbol,profile_label:profile.label};
 const f=fixture(url=>url.endsWith('/catalogue')?c:url.includes('/online/status?')?dynamicConfiguration():url.endsWith('/online/status')?onlineConfiguration():{job});await f.open();await f.click('[data-sector-online-config]');f.code("sectorNewsSelect('etf-510300-sh')");await flush();assert.equal(f.code('sectorNewsOnlineScopeSupported()'),true);assert.match(f.host.innerHTML,/沪深300ETF · 510300.SH/);assert.match(f.host.innerHTML,/宽基/);assert.match(f.host.innerHTML,/2026-06-30/);assert.doesNotMatch(f.host.innerHTML,/<b>半导体ETF 159995/);
 await f.click('[data-sector-online-start]');const requests=f.calls.filter(call=>call.url.endsWith('/online/start'));assert.equal(requests.length,1);assert.equal(requests[0].args.sector_id,profile.sector_id);assert.equal(f.code('sectorNewsOnlineDesk.jobs.size'),1);assert.match(f.host.innerHTML,/正在生成 · 沪深300ETF · 510300.SH/);
});
test('late configuration for a previous ETF is cached without changing the selected ETF configuration',async()=>{
 const profile=dynamicNewsProfile(),c=catalogue(),pending=deferred();c.profiles.push(profile);const f=fixture(url=>url.endsWith('/catalogue')?c:url.includes('/online/status?')?dynamicConfiguration():pending.promise);await f.open();const first=f.click('[data-sector-online-config]');f.code("sectorNewsSelect('etf-510300-sh')");await flush();assert.equal(f.code('sectorNewsOnlineDesk.configuration.etf_symbol'),'510300.SH');pending.resolve({...onlineConfiguration(),configured:false});await first;assert.equal(f.code('sectorNewsOnlineDesk.configuration.etf_symbol'),'510300.SH');assert.equal(f.code('sectorNewsOnlineScopeSupported()'),true);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);
});
test('a same-sector job carrying another ETF symbol is rejected before polling or replacing a daily report',async()=>{
 const profile=dynamicNewsProfile(),c=catalogue();c.profiles.push(profile);const f=fixture(url=>url.endsWith('/catalogue')?c:url.includes('/online/status')?dynamicConfiguration():{job:{...onlineJob(),sector_id:profile.sector_id,etf_symbol:'159995.SZ',profile_label:'不匹配ETF'}});await f.open();f.code("sectorNewsSelect('etf-510300-sh')");await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');assert.equal(f.code('sectorNewsOnlineDesk.jobs.size'),0);assert.equal(f.timers.size,0);assert.match(f.host.innerHTML,/上次生成请求尚未确认/);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,1);
});
test('a profile without holdings preparation can only explicitly prepare, then uses bounded local reads without generating',async()=>{
 const profile=dynamicNewsProfile('needs_preparation'),c=catalogue(),pending=deferred();c.profiles.push(profile);const f=fixture(url=>url.endsWith('/catalogue')?c:url.includes('/online/status')?dynamicConfiguration(profile):url.endsWith('/news-profile/prepare')?pending.promise:Promise.reject(Error('Unexpected paid route')));await f.open();f.code("sectorNewsSelect('etf-510300-sh')");await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);f.nodes.set('context-chat-input',{value:'保留手写草稿'});const preparing=f.click('[data-sector-profile-prepare]',{sectorProfilePrepare:'510300.SH'});await f.click('[data-sector-profile-prepare]',{sectorProfilePrepare:'510300.SH'});assert.equal(f.calls.filter(call=>call.url.endsWith('/news-profile/prepare')).length,1);profile.status='preparing';pending.resolve({status:'preparing'});await preparing;assert.equal(f.timers.size,1);profile.status='partial';await f.timer();await flush();assert.equal(f.code('sectorNewsOnlineScopeSupported()'),true);assert.equal(f.timers.size,0);assert.equal(f.nodes.get('context-chat-input').value,'保留手写草稿');assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);
});
test('waiting for profile preparation stops after thirty local reads and never retries preparation or paid generation',async()=>{
 const profile=dynamicNewsProfile('preparing'),c=catalogue();c.profiles.push(profile);const f=fixture(url=>url.endsWith('/catalogue')?c:dynamicConfiguration(profile));await f.open();f.code("sectorNewsSelect('etf-510300-sh')");for(let i=0;i<35;i++)await f.timer();assert.equal(f.calls.filter(call=>call.url.includes('/online/status')).length,30);assert.equal(f.timers.size,0);assert.equal(f.calls.filter(call=>/\/online\/start|\/news-profile\/prepare/.test(call.url)).length,0);
});
test('generic v2 reports bind to the frozen ETF profile while allowing a newer registry snapshot for the same ETF',()=>{
 const value=dynamicMachineView(),profile=dynamicNewsProfile(),f=fixture();f.context.value=value;f.context.profile={...profile,profile_hash:'8'.repeat(64)};assert.equal(f.code('sectorNewsSavedBrief(value.run,value,profile)?.brief_id'),value.brief.brief_id);assert.match(f.code('sectorNewsSavedBriefHTML(value.brief)'),/沪深300ETF · 510300.SH/);assert.doesNotMatch(f.code('sectorNewsSavedBriefHTML(value.brief)'),/半导体/);
 for(const alter of [v=>v.brief.news_profile.profile_hash='1'.repeat(64),v=>v.brief.news_profile.etf_tickers=['159995.SZ'],v=>v.brief.news_profile.label='另一只ETF',v=>v.brief.news_profile.theme_terms=['芯片'],v=>v.brief.reviewer='codex_editor']){const changed=structuredClone(value);alter(changed);f.context.value=changed;assert.equal(f.code('sectorNewsSavedBrief(value.run,value,profile)'),null)}f.context.value=value;f.context.profile={...profile,etf_tickers:['159995.SZ']};assert.equal(f.code('sectorNewsSavedBrief(value.run,value,profile)'),null);
});
test('discovery lists watched ETF names and tickers while excluding unbound templates and unwatched ETF profiles',async()=>{
 const c=catalogue();c.profiles.push(dynamicNewsProfile());const f=fixture(url=>url.endsWith('/catalogue')?c:dynamicConfiguration());f.code("globalThis.etfDesk={state:{watchlist:[{symbol:'510300.SH'}]}};page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');assert.equal(f.code('sectorNewsDesk.sectorId'),'etf-510300-sh');assert.match(f.host.innerHTML,/沪深300ETF · 510300.SH/);assert.doesNotMatch(f.host.innerHTML,/<option[^>]*>低空经济|<option[^>]*>半导体/);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);
});
test('a watchlist event refreshes only local catalogue data and keeps source reader and chat draft untouched',async()=>{
 const c=catalogue(),f=fixture(url=>url.endsWith('/catalogue')?c:onlineConfiguration());f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');f.nodes.set('subscription-reading-body',{innerHTML:'原正文与选区'});f.nodes.set('context-chat-input',{value:'下一条问题'});c.profiles.push(dynamicNewsProfile());f.emit('window:etf-news-profiles-changed',{});await flush();assert.match(f.host.innerHTML,/510300.SH/);assert.equal(f.nodes.get('subscription-reading-body').innerHTML,'原正文与选区');assert.equal(f.nodes.get('context-chat-input').value,'下一条问题');assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);
});
test('third-party reported holdings keep their non-official label, unknown publication date and record count visible in the basis fold',async()=>{
 const profile=dynamicNewsProfile(),c=catalogue();Object.assign(profile.holdings_basis,{label:'第三方转述持仓（公告时间未知，非实时）',non_official:true,published_at:null,rows_count:100});c.profiles.push(profile);const f=fixture(url=>url.endsWith('/catalogue')?c:dynamicConfiguration(profile));await f.open();f.code("sectorNewsSelect('etf-510300-sh')");await f.click('[data-sector-online-config]');assert.match(f.host.innerHTML,/搜索政策、产业链与第三方转述持仓公司/);assert.match(f.host.innerHTML,/第三方转述持仓（公告时间未知，非实时）/);assert.match(f.host.innerHTML,/100 家公司/);assert.match(f.host.innerHTML,/持仓披露日<\/dt><dd>未取得/);assert.equal(f.calls.filter(call=>call.url.endsWith('/online/start')).length,0);
});
test('a new ETF with no publishable material has no retained-report claim, completion link or invalid result read',async()=>{
 const profile=dynamicNewsProfile(),c=catalogue();c.profiles.push(profile);const job={...onlineJob('completed'),sector_id:profile.sector_id,etf_symbol:profile.symbol,profile_label:profile.label,no_new_material:true,run_id:null,brief_id:null,message:'本次没有可发布的当日材料，尚未生成日报；候选与缺失记录已保存。'},f=fixture(url=>url.endsWith('/catalogue')?c:url.includes('/online/status')?dynamicConfiguration():{job});await f.open();f.code("sectorNewsSelect('etf-510300-sh')");await f.click('[data-sector-online-config]');await f.click('[data-sector-online-start]');await flush();assert.match(f.host.innerHTML,/检查完成，暂无可发布资讯/);assert.match(f.host.innerHTML,/候选与缺失记录已保存/);assert.doesNotMatch(f.host.innerHTML,/原日报已保留|查看保留的日报|data-sector-online-open|结果尚未通过展示核对/);assert.equal(f.calls.filter(call=>call.url.endsWith('/view')).length,0);assert.equal(f.code('sectorNewsDesk.view'),null);assert.equal(f.timers.size,0);
});

test('discovery renders a compact classified list and one selected article instead of every summary and management section',async()=>{
  const value=reviewedView(),c=catalogue();c.recent_runs=[value.run];const f=fixture((url)=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/document')?{document:value.documents[0]}:value);
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();
  assert.match(f.host.innerHTML,/discovery-news-list|discovery-news-reading/);assert.match(f.host.innerHTML,/行业与产业链/);assert.match(f.host.innerHTML,/data-sector-edition/);assert.doesNotMatch(f.host.innerHTML,/工厂披露扩产进展，后续兑现仍取决于客户需求。|sector-news-table-scroll|采集记录与缺口/);
  await f.click('[data-sector-news-item]',{sectorNewsItem:'news-01'});assert.match(f.host.innerHTML,/工厂披露扩产进展，后续兑现仍取决于客户需求。/);assert.match(f.host.innerHTML,/晶圆𠮷工厂已经公布新增产能/);assert.doesNotMatch(f.host.innerHTML,/末段保留。|完整保存文字/);assert.equal(f.dialog.open,false);assert.equal(f.calls.filter(call=>call.url.endsWith('/document')).length,1);assert.equal(f.calls.filter(call=>/\/(start|import|preview|build)$/.test(call.url)).length,0);
  await f.click('[data-sector-news-item]',{sectorNewsItem:'overview'});await f.click('[data-sector-news-item]',{sectorNewsItem:'news-01'});assert.equal(f.calls.filter(call=>call.url.endsWith('/document')).length,1);
});

test('inline discovery source rejects changed body anchor, publication evidence and source identity without displaying wrong text',async()=>{
  for(const change of [doc=>doc.body='伪造正文',doc=>doc.published_at='2026-10-18T09:00:00+08:00',doc=>doc.url='https://wrong.example/source']){
    const value=reviewedView(),c=catalogue();c.recent_runs=[value.run];const bad=structuredClone(value.documents[0]);change(bad);const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/document')?{document:bad}:value);
    f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();await f.click('[data-sector-news-item]',{sectorNewsItem:'news-01'});assert.match(f.host.innerHTML,/未通过身份或引用核对/);assert.doesNotMatch(f.host.innerHTML,/伪造正文|sector-news-source-quote/);assert.equal(f.dialog.open,false);
  }
});

test('a source finishing after selection changes is cached without reopening its article',async()=>{
  const pending=deferred(),value=reviewedView(),c=catalogue();c.recent_runs=[value.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/document')?pending.promise:value);
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();const reading=f.click('[data-sector-news-item]',{sectorNewsItem:'news-01'});await flush();await f.click('[data-sector-news-item]',{sectorNewsItem:'overview'});pending.resolve({document:value.documents[0]});await reading;
  assert.equal(f.code('sectorNewsDiscoveryModel().selected'),'overview');assert.doesNotMatch(f.host.innerHTML,/sector-news-source-quote/);await f.click('[data-sector-news-item]',{sectorNewsItem:'news-01'});assert.match(f.host.innerHTML,/sector-news-source-quote/);assert.equal(f.calls.filter(call=>call.url.endsWith('/document')).length,1);
});

test('ETF discovery context follows the selected article and cannot masquerade as a record source or a hidden personal reader',async()=>{
  const value=reviewedView(),c=catalogue();c.recent_runs=[value.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():url.endsWith('/document')?{document:value.documents[0]}:value);
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();await f.click('[data-sector-news-item]',{sectorNewsItem:'news-01'});const context=f.code('sectorNewsDiscoveryContext()');assert.equal(context.etf_symbol,'159995.SZ');assert.equal(context.item_id,'news-01');assert.equal(context.record_source_supported,false);assert.equal(context.title,value.documents[0].title);f.code("globalThis.discoveryActiveMode=()=> 'sources'");assert.equal(f.code('sectorNewsDiscoveryContext()'),null);
});

test('hidden ETF status updates cannot replace remembered reader scroll with hidden-layout zero',()=>{
  const f=fixture(),reader={dataset:{positionKey:'edition:news-01:reader'},scrollTop:415},list={dataset:{positionKey:'edition:list'},scrollTop:130};f.host.querySelector=selector=>selector==='.discovery-news-reading'?reader:selector==='.discovery-news-list'?list:null;
  f.code("globalThis.discoveryActiveMode=()=> 'etf';sectorNewsDiscoveryCapture()");assert.equal(f.code("sectorNewsReading.positions.get('edition:news-01:reader')"),415);
  reader.scrollTop=0;list.scrollTop=0;f.code("globalThis.discoveryActiveMode=()=> 'sources';sectorNewsDiscoveryCapture()");f.emit('scroll',{target:reader});assert.equal(f.code("sectorNewsReading.positions.get('edition:news-01:reader')"),415);assert.equal(f.code("sectorNewsReading.positions.get('edition:list')"),130);
  f.code("globalThis.discoveryActiveMode=()=> 'etf'");reader.getClientRects=()=>[];list.getClientRects=()=>[{}];list.scrollTop=155;f.code('sectorNewsDiscoveryCapture()');f.emit('scroll',{target:reader});assert.equal(f.code("sectorNewsReading.positions.get('edition:news-01:reader')"),415);assert.equal(f.code("sectorNewsReading.positions.get('edition:list')"),155);
});

test('polling changes its progress message while retaining the existing reader DOM and scroll',async()=>{
  const value=reviewedView(),c=catalogue();c.recent_runs=[value.run];const f=fixture(url=>url.endsWith('/catalogue')?c:url.endsWith('/online/status')?onlineConfiguration():value);f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();
  const split=html=>({
    'discovery-news-toolbar':html.match(/id="discovery-news-toolbar"[^>]*>([\s\S]*?)<\/div><div id="discovery-news-messages"/)[1],
    'discovery-news-messages':html.match(/id="discovery-news-messages"[^>]*>([\s\S]*?)<\/div><div class="discovery-news-workspace"/)[1],
    'discovery-news-list':html.match(/id="discovery-news-list"[^>]*>([\s\S]*?)<\/nav><section id="discovery-news-reading"/)[1],
    'discovery-news-reading':html.match(/id="discovery-news-reading"[^>]*>([\s\S]*)<\/section><\/div>$/)[1]
  });
  const parts=new Map(Object.entries(split(f.host.innerHTML)).map(([id,html])=>{let content=html;const node={dataset:{},scrollTop:id.endsWith('reading')?224:55,writes:0};Object.defineProperty(node,'innerHTML',{get:()=>content,set:v=>{content=v;node.writes++}});return [id,node]}));const workspace={dataset:{}};
  f.host.querySelector=selector=>selector==='.discovery-news-workspace'?workspace:selector==='.discovery-news-list'?parts.get('discovery-news-list'):selector==='.discovery-news-reading'?parts.get('discovery-news-reading'):parts.get(selector.slice(1))||null;
  f.context.document.createElement=()=>{let html;return {set innerHTML(v){html=v},querySelector(selector){if(selector==='.discovery-news-workspace')return workspace;const content=split(html)[selector.slice(1)];return content===undefined?null:{innerHTML:content}}}};
  f.code('sectorNewsPaint()');const reader=parts.get('discovery-news-reading');reader.scrollTop=224;const old=reader.innerHTML;f.context.job=onlineJob();f.code('sectorNewsOnlineTrackJob(job)');assert.equal(reader.writes,0);assert.equal(reader.innerHTML,old);assert.equal(reader.scrollTop,224);assert.ok(parts.get('discovery-news-messages').writes>0);
});

test('first open waits for a completed jobs existing saved-result read and then switches from personal sources once',async()=>{
  const pending=deferred(),value=machineView(),f=fixture((url)=>url.endsWith('/view')?pending.promise:catalogue());let mode='sources',switches=0;
  f.context.discoveryActiveMode=()=>mode;f.context.discoverySetMode=next=>{mode=next;switches++};f.context.discoveryShowList=()=>{};
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");f.context.completed=onlineJob('completed',value);f.code('sectorNewsOnlineTrackJob(completed)');assert.equal(f.calls.filter(call=>call.url.endsWith('/view')).length,1);assert.equal(mode,'sources');
  let opened=false;const opening=f.code('sectorNewsOnlineOpenResult(completed.job_id)').then(()=>{opened=true});await flush();assert.equal(opened,false);assert.equal(mode,'sources');assert.equal(f.calls.filter(call=>call.url.endsWith('/view')).length,1);
  pending.resolve(value);await opening;assert.equal(opened,true);assert.equal(mode,'etf');assert.equal(switches,1);assert.equal(f.code('sectorNewsDesk.run.run_id'),value.run.run_id);assert.equal(f.calls.filter(call=>call.url.endsWith('/view')).length,1);assert.equal(f.calls.filter(call=>/\/(start|build|import)$/.test(call.url)).length,0);assert.equal(f.code('sectorNewsOnlineDesk.jobs.get(completed.job_id).resultPromise'),null);
});

test('opening another ETFs completed daily projects and reads only that ETFs local configuration so its generation button is ready',async()=>{
  const value=dynamicMachineView(),profile=dynamicNewsProfile(),c=catalogue();c.profiles.push(profile);const f=fixture(url=>url.endsWith('/catalogue')?c:url.includes('/online/status?')?dynamicConfiguration():url.endsWith('/online/status')?onlineConfiguration():value);
  f.code("page='subscriptions';sectorNewsPanel({discovery:true})");await f.code('bindSectorNewsBrief()');await flush();assert.equal(f.code('sectorNewsDesk.sectorId'),'semiconductor');assert.equal(f.calls.filter(call=>call.url.includes('/online/status?')).length,0);
  const job={...onlineJob('completed',value),sector_id:profile.sector_id,etf_symbol:profile.symbol,profile_label:profile.label};f.context.job=job;f.code('sectorNewsOnlineTrackJob(job)');await f.code('sectorNewsOnlineOpenResult(job.job_id)');assert.equal(f.code('sectorNewsDesk.sectorId'),profile.sector_id);assert.equal(f.code('sectorNewsOnlineDesk.configuration.etf_symbol'),profile.symbol);assert.equal(f.code('sectorNewsOnlineScopeSupported()'),true);assert.match(f.host.innerHTML,/<button class="primary" data-sector-online-start >搜索并生成日报<\/button>/);const status=f.calls.filter(call=>call.url.includes('/online/status?'));assert.equal(status.length,1);assert.equal(status[0].url,'/api/sector-news/online/status?sector_id=etf-510300-sh');assert.equal(status[0].args,undefined);assert.equal(f.calls.filter(call=>/\/(start|prepare|import|preview|build)$/.test(call.url)).length,0);
});
