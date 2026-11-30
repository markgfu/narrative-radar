const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/narrative-tracking.js'),'utf8');
const WATCH='topic-1e09ffafc0fe4b71b98fda9b',RUN='ai-labor-daily-20261015-test',HASH='a'.repeat(64);
const body='😀作者说：AI替代任务。AI替代任务。';
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const unesc=x=>String(x??'').replace(/&(amp|lt|gt|quot|#39);/g,(_,c)=>({amp:'&',lt:'<',gt:'>',quot:'"','#39':"'"}[c]));
const clone=x=>JSON.parse(JSON.stringify(x));
function dossier(){return {watch:{id:WATCH,title:'AI会替代人类工作',kind:'topic',revision:2,term_groups:[],symbols:['159995.SZ']},evidence:[],spread:{publication_days:[]},etf_links:[],gaps:[],etf_alignment:{symbol:'159995.SZ',modes:{daily:{points:[],events:[]},intraday:{points:[],events:[]}}}}}
function baseline(){return {watch_id:WATCH,baseline:{},coverage:{},documents:[],daily:{today:'2026-10-15',point_count:0,points:[],contract:{},runs:[{run_id:RUN,target_date:'2026-10-15',status:'completed_capture_review_pending',eligible_daily_point:false,counts:{requests:8,all_returned_rows:80,body_captured:2}},{run_id:'window-rejection',status:'timing_not_in_window',daily_slot_reserved:false,counts:{requests:0}}]}}}
function reviewView(){const documents=[{id:'one',document_id:'one',title:'评论<script>😀',source_name:'原媒体标签',source_url:'https://finance.eastmoney.com/a/20261015123.html',published_at:'2026-10-15T20:30:00+08:00',captured_at:'2026-10-15T21:01:00+08:00',available_at:'2026-10-15T21:01:00+08:00',body_status:'captured',body_hash:HASH,membership:'unknown',missing_records:['尚未逐篇复核']},{id:'two',document_id:'two',title:'领域外文章',body_status:'captured',body_hash:HASH,membership:'NONE',missing_records:['尚未逐篇复核']},{id:'missing',document_id:'missing',title:'正文未取得',body_status:'missing',body_hash:null,membership:'unknown',missing_records:['正文缺失']}];return {watch_id:WATCH,run_id:RUN,revision:0,target_date:'2026-10-15',documents,reviews:{},gates:[{key:'body',label:'全部候选正文已保存',passed:false,missing_ids:['missing'],details:'正文缺失，不能只算已取得部分'},{key:'reviews',label:'每篇复核完整',passed:false,missing_ids:['one','two','missing']}],calculation:{N:null,T:null,adjacent:0,domain_out:0,unknown:3,value:null,known_counts:{N:0,T:0}},can_release:false,released:false,point:null,missing_records:[{document_id:'missing',reasons:['正文缺失','尚未复核']}],failures:[{operation:'body',http_status:403,status:'blocked'}],search_pages:[{keyword:'人工智能',page:1,row_count:10,status:'captured',captured_at:'2026-10-15T21:00:01+08:00'}],candidate_rows:[{row_id:'row1',canonical_id:null,keyword:'岗位',page:2,rank_in_page:1,row_status:'missing_id'}]}}
function readyView(){const v=reviewView();v.documents=v.documents.slice(0,1);v.revision=1;v.reviews.one={membership:'target_discussion',author_stance:'reject',full_text_read:true,reason:'作者反对岗位被全部替代，但明确讨论替代命题',quotes:[{text:'AI替代任务。',start:5,end:12,body_hash:HASH}],speaker:'作者',condition:'部分任务',horizon:'未来'};v.documents[0].membership='target_discussion';v.gates=[{key:'all',label:'全部资格检查',passed:true}];v.calculation={N:1,T:1,adjacent:0,domain_out:0,unknown:0,value:1,known_counts:{N:1,T:1}};v.can_release=true;v.missing_records=[];v.failures=[];return v}
function point(){return {run_id:RUN,status:'released_valid',eligible_daily_point:true,measurement_version:'fixed-review-v1',measurement_contract_sha256:'b'.repeat(64),contract_sha256:'c'.repeat(64),T:1,N:1,value:1,target_date:'2026-10-15',observed_at:'2026-10-15T21:02:00+08:00',feature_available_at:'2026-10-15T22:10:00+08:00',at:'2026-10-15T00:00:00+08:00'}}
function fixture({view=reviewView(),apiImpl}={}){
  const nodes=new Map([['dialog',{open:false,close(){this.open=false}}],['tracking-ai-labor-date',{value:'2026-10-15'}]]),events=new Map(),calls=[],modals=[];
  let modalIds=[];
  const c=vm.createContext({Date,JSON,Set,Map,setTimeout:fn=>{queueMicrotask(fn);return 1},page:'overview',esc,fmt:x=>x,link:(url,label)=>`<a href="${esc(url)}">${esc(label)}</a>`,location:{hash:'#tracking/'+WATCH},history:{pushState(state,title,hash){c.location.hash=hash}},document:{addEventListener:(name,fn)=>{if(!events.has(name))events.set(name,[]);events.get(name).push(fn)},querySelectorAll:()=>[]},$:id=>nodes.get(id)||null,guarded:fn=>fn,notice(){},
    modal:(title,html)=>{for(const id of modalIds)nodes.delete(id);modalIds=[];
      for(const m of html.matchAll(/\bid="([^"]+)"/g)){modalIds.push(m[1]);nodes.set(m[1],{id:m[1],value:'',checked:false,innerHTML:''})}
      for(const m of html.matchAll(/<input\b([^>]*\bid="([^"]+)"[^>]*)>/g)){const n=nodes.get(m[2]);n.value=unesc(m[1].match(/\bvalue="([^"]*)"/)?.[1]||'');n.checked=/\bchecked\b/.test(m[1]);n.disabled=/\bdisabled\b/.test(m[1])}
      for(const m of html.matchAll(/<textarea\b[^>]*\bid="([^"]+)"[^>]*>([\s\S]*?)<\/textarea>/g))nodes.get(m[1]).value=unesc(m[2]);
      for(const m of html.matchAll(/<select\b[^>]*\bid="([^"]+)"[^>]*>([\s\S]*?)<\/select>/g)){const selected=[...m[2].matchAll(/<option\b([^>]*)>/g)].find(x=>/\bselected\b/.test(x[1]))?.[1]||m[2].match(/<option\b([^>]*)>/)?.[1]||'';nodes.get(m[1]).value=unesc(selected.match(/value="([^"]*)"/)?.[1]||'')}
      nodes.get('dialog').open=true;modals.push({title,html})},
    api:async(url,args)=>{calls.push({url,args:clone(args??{})});if(apiImpl)return apiImpl(url,args,c);if(url.endsWith('/review/view'))return clone(view);if(url.endsWith('/review/document')){const d=view.documents.find(d=>d.id===args.document_id);return {watch_id:WATCH,run_id:RUN,revision:view.revision,document:{...d,body:d.id==='missing'?'':body},review:view.reviews[d.id]||null}}if(url==='/api/tracking/ai-labor/view')return baseline();throw Error('unexpected '+url)},render:()=>{c.html=vm.runInContext('renderNarrativeTracking()',c)}});
  vm.runInContext(source,c);c.value=dossier();c.sample=baseline();vm.runInContext("page='tracking';trackingDesk.id=value.watch.id;trackingDesk.items=[value.watch];trackingDesk.view=value;trackingDesk.serial=1;trackingDesk.symbol='159995.SZ';trackingDesk.watchlist=[{symbol:'159995.SZ',name:'半导体ETF'}];trackingAILabor.view=sample",c);
  const run=code=>vm.runInContext(code,c),target=(attribute,value)=>({dataset:{[attribute.replace(/-([a-z])/g,(_,l)=>l.toUpperCase())]:value},closest(selector){return selector==='[data-'+attribute+']'?this:null}});
  return {c,run,calls,nodes,modals,view,html:()=>modals.at(-1)?.html||'',draw:()=>{c.render();return c.html},click:async(attribute,value='')=>{for(const fn of events.get('click')||[])await fn({target:target(attribute,value)})},input:(id,value)=>{const node=nodes.get(id);assert.ok(node,'Missing node '+id);if(typeof value==='boolean')node.checked=value;else node.value=value;nodes.get('tracking-daily-review-form')?.oninput?.({target:node})}};
}
async function open(f,id='one'){await f.click('tracking-daily-review',RUN);if(id)await f.click('tracking-daily-document',id)}

test('the review keeps all candidates and publish eligibility while hiding the raw failures',async()=>{
  const f=fixture();const main=f.draw();assert.match(main,/data-tracking-daily-review="ai-labor-daily-20261015-test"/);assert.doesNotMatch(main,/data-tracking-daily-review="window-rejection"/);assert.equal(f.calls.length,0);
  await open(f,null);const html=f.html();assert.match(html,/待复核/);assert.match(html,/全部候选 3 篇/);assert.match(html,/正文缺失/);assert.doesNotMatch(html,/body · 403 · blocked|稳定ID缺失|missing_id|涉及记录/);assert.match(html,/发布有效日级点/);assert.match(html,/data-tracking-daily-release disabled/);assert.match(html,/评论&lt;script&gt;😀/);assert.doesNotMatch(html,/<script>/);assert.deepEqual(f.calls.map(c=>c.url),['/api/tracking/ai-labor/daily/review/view']);
  await assert.rejects(f.run("trackingOpenDailyReview('window-rejection')"),/窗口拒绝不是采集样本/);assert.equal(f.calls.length,1);
});

test('selected original preserves Unicode body, source, separate publication/capture clocks and missing records',async()=>{
  const f=fixture();await open(f);assert.match(f.html(),/😀作者说：AI替代任务。AI替代任务。/);assert.match(f.html(),/2026-10-15T20:30:00\+08:00/);assert.match(f.html(),/2026-10-15T21:01:00\+08:00/);assert.match(f.html(),/编辑 未知/);assert.match(f.html(),/https:\/\/finance.eastmoney.com/);await f.click('tracking-daily-document','missing');assert.match(f.html(),/正文缺失，无法据此判定没有讨论/);assert.equal(f.nodes.get('tracking-daily-full-read').disabled,true);assert.match(f.html(),/缺正文，无法添加原文引用/);assert.equal(f.calls.length,3);
});

test('diagnostic captures remain reviewable with visible class and unchanged ineligibility, evidence and counts',async()=>{
  const view=reviewView();view.timing={attempt_class:'diagnostic',target_date:'2026-10-15'};view.started_at='2026-10-15T13:41:00+08:00';view.completed_at='2026-10-15T13:42:00+08:00';view.gates.unshift({key:'timing',label:'实际为目标日21:00—21:30内启动的日级采集',passed:false,details:'本轮为窗口外诊断采集'});
  const f=fixture({view});f.c.diagnosticTiming=view.timing;f.run('sample.daily.runs[0].timing=diagnosticTiming');
  const main=f.draw();assert.match(main,/诊断采集 · 不进入日级曲线/);assert.match(main,/采集完成 · 正文与标签待复核/);assert.match(main,/data-tracking-daily-review="ai-labor-daily-20261015-test"/);assert.equal(f.calls.length,0);
  await open(f);assert.equal(f.modals.at(-1).title,'诊断采集 · 不进入日级曲线 · 复核与指标计算');assert.match(f.html(),/可查看原文和保存复核/);assert.doesNotMatch(f.html(),/本轮为窗口外诊断采集|2026-10-15T13:41:00\+08:00/);assert.match(f.html(),/全部候选 3 篇/);assert.match(f.html(),/保存这一篇复核/);assert.doesNotMatch(f.html(),/<fieldset disabled>/);assert.match(f.html(),/data-tracking-daily-release disabled/);assert.equal(f.run('trackingDailyCanRelease()'),false);assert.deepEqual(clone(f.run('trackingDailyReview.view.calculation')),view.calculation);
  await f.run('trackingReleaseDailyReview()');assert.equal(f.calls.filter(c=>/\/save|\/release|\/start/.test(c.url)).length,0);assert.equal(f.run('trackingAILaborDailyPoints().length'),0);
  assert.equal(f.run("trackingDailyReviewTitle({timing:{attempt_class:'daily'}})"),'日级采集 · 复核与指标计算');assert.doesNotMatch(f.run("trackingDailyRunHTML({...sample.daily.runs[0],timing:{attempt_class:'daily'}},[])"),/诊断采集 · 不进入日级曲线/);
});

test('quote matching uses Unicode codepoints and duplicate occurrences require an explicit location',async()=>{
  const f=fixture();await open(f);f.input('tracking-daily-quote-text','AI替代任务。');assert.deepEqual(clone(f.run("trackingDailyQuoteMatches(trackingDailyReview.document.body,'AI替代任务。')")),[{start:5,end:12},{start:12,end:19}]);assert.throws(()=>f.run('trackingDailyAddQuote()'),/同句出现多次/);f.c.position='12';f.run("trackingDailyDraft().quoteOccurrence=position");f.run('trackingDailyAddQuote()');const q=clone(f.run('trackingDailyDraft().quotes[0]'));assert.deepEqual(q,{start:12,end:19,text:'AI替代任务。',body_hash:HASH});assert.equal(f.run('trackingDailyDraft().dirty'),true);assert.match(f.html(),/Unicode位置 12—19/);assert.equal(f.calls.length,2);
  f.input('tracking-daily-quote-text','不存在的原句');assert.throws(()=>f.run('trackingDailyAddQuote()'),/不在已保存正文/);assert.equal(f.run('trackingDailyDraft().quotes.length'),1);
});

test('handwritten labels, reason and pending quote drafts survive switching documents and closing/reopening',async()=>{
  const f=fixture();await open(f);f.input('tracking-daily-membership','target_discussion');f.input('tracking-daily-stance','reject');f.input('tracking-daily-reason','讨论替代，但作者持反对立场');f.input('tracking-daily-speaker','受访者');f.input('tracking-daily-quote-text','尚未定位的手写摘录');await f.click('tracking-daily-document','two');await f.click('tracking-daily-document','one');assert.equal(f.nodes.get('tracking-daily-reason').value,'讨论替代，但作者持反对立场');assert.equal(f.nodes.get('tracking-daily-quote-text').value,'尚未定位的手写摘录');f.nodes.get('dialog').close();await open(f);assert.equal(f.nodes.get('tracking-daily-reason').value,'讨论替代，但作者持反对立场');assert.equal(f.nodes.get('tracking-daily-stance').value,'reject');assert.equal(f.nodes.get('tracking-daily-speaker').value,'受访者');assert.equal(f.calls.filter(c=>/\/save|\/release|\/start/.test(c.url)).length,0);
});

test('late review or body reads cannot replace a newer modal or a changed narrative',async()=>{
  let resolve;const f=fixture({apiImpl:()=>new Promise(r=>resolve=r)}),pending=f.run("trackingOpenDailyReview('"+RUN+"')");f.c.modal('未保存的新对话','<input id="handwritten" value="手写草稿">');resolve(reviewView());await pending;assert.equal(f.modals.at(-1).title,'未保存的新对话');
  const f2=fixture();await open(f2,null);let resolveDoc;f2.c.api=async()=>new Promise(r=>resolveDoc=r);const request=f2.run("trackingSelectDailyDocument('one')");f2.run("trackingDesk.id='other';trackingDesk.serial++;location.hash='#tracking/other'");resolveDoc({watch_id:WATCH,run_id:RUN,revision:0,document:{id:'one',body:'过期原文'}});await request;assert.doesNotMatch(f2.html(),/过期原文/);
});

test('mismatched document identity/revision is not displayed and the existing draft remains',async()=>{
  const f=fixture();await open(f);f.input('tracking-daily-reason','不可丢失的理由');f.c.api=async()=>({watch_id:WATCH,run_id:RUN,revision:99,document:{id:'one',body:'错误版本正文'}});await f.run("trackingSelectDailyDocument('one')");assert.match(f.html(),/原文身份或复核版本已改变/);assert.doesNotMatch(f.html(),/错误版本正文/);assert.equal(f.run("trackingDailyReview.drafts.get(trackingDailyDraftKey(trackingDailyReview.runId,'one')).reason"),'不可丢失的理由');
});

test('saving submits exact evidence and revision but never releases or collects; later edits survive the save response',async()=>{
  const view=readyView();let resolveSave;const f=fixture({view,apiImpl:(url,args)=>url.endsWith('/review/view')?clone(view):url.endsWith('/review/document')?{watch_id:WATCH,run_id:RUN,revision:1,document:{...view.documents[0],body},review:view.reviews.one}:url.endsWith('/review/save')?new Promise(r=>resolveSave=r):Promise.reject(Error('unexpected '+url))});
  await open(f);f.input('tracking-daily-reason','先提交的复核理由');const save=f.run('trackingSaveDailyReview()');f.input('tracking-daily-reason','保存进行中继续手写');const answer=readyView();answer.revision=2;resolveSave(answer);await save;const call=f.calls.find(c=>c.url.endsWith('/review/save'));assert.equal(call.args.expected_revision,1);assert.equal(call.args.document_id,'one');assert.equal(call.args.review.reason,'先提交的复核理由');assert.equal(call.args.review.author_stance,'reject');assert.deepEqual(call.args.review.quotes,view.reviews.one.quotes);assert.equal(f.nodes.get('tracking-daily-reason').value,'保存进行中继续手写');assert.match(f.html(),/后续手写修改仍为草稿/);assert.equal(f.run('trackingDailyDraft().dirty'),true);assert.match(f.html(),/data-tracking-daily-release disabled/);assert.equal(f.calls.filter(c=>/\/release|\/start/.test(c.url)).length,0);
});

test('a failed save preserves drafts and does not optimistically increment the version or publish a point',async()=>{
  const f=fixture({view:readyView()});await open(f);f.input('tracking-daily-reason','保留输入');f.c.api=async()=>{throw Error('复核版本已变化，请保留输入')};await f.run('trackingSaveDailyReview()');assert.equal(f.nodes.get('tracking-daily-reason').value,'保留输入');assert.match(f.html(),/复核版本已变化/);assert.equal(f.run('trackingDailyReview.view.revision'),1);assert.equal(f.run('trackingDailyDraft().dirty'),true);
});

test('release requires complete gates, positive N and no unsaved drafts; it is a separate explicit request',async()=>{
  const view=readyView(),released={...readyView(),released:true,can_release:false,point:point()};let releaseCount=0;const f=fixture({view,apiImpl:(url,args)=>url.endsWith('/review/view')?clone(view):url.endsWith('/review/document')?{watch_id:WATCH,run_id:RUN,revision:1,document:{...view.documents[0],body},review:view.reviews.one}:url.endsWith('/review/release')?(releaseCount++,clone(released)):url==='/api/tracking/ai-labor/view'?{...baseline(),daily:{...baseline().daily,points:[point()],point_count:1}}:Promise.reject(Error('unexpected '+url))});
  await open(f);assert.equal(f.run('trackingDailyCanRelease()'),true);f.input('tracking-daily-reason','尚未保存');await f.run('trackingReleaseDailyReview()');assert.equal(releaseCount,0);f.run('trackingDailyDraft().dirty=false;trackingDailyReview.view.calculation.N=0');await f.run('trackingReleaseDailyReview()');assert.equal(releaseCount,0);f.run('trackingDailyReview.view.calculation.N=1;trackingDailyReview.view.gates[0].passed=false');await f.run('trackingReleaseDailyReview()');assert.equal(releaseCount,0);f.run('trackingDailyReview.view.gates[0].passed=true');await f.click('tracking-daily-release');assert.equal(releaseCount,1);assert.deepEqual(f.calls.find(c=>c.url.endsWith('/review/release')).args,{id:WATCH,run_id:RUN,expected_revision:1});assert.match(f.html(),/已发布，复核与采集原件只读/);assert.match(f.html(),/<fieldset disabled>/);assert.doesNotMatch(f.html(),/保存这一篇复核|data-tracking-daily-release/);assert.equal(f.run('trackingAILaborDailyPoints().length'),1);assert.equal(f.calls.filter(c=>/\/start/.test(c.url)).length,0);
});

test('published reviews reopen from immutable server labels rather than unsaved historic drafts',async()=>{
  const f=fixture({view:readyView()});await open(f);f.input('tracking-daily-reason','旧草稿');f.nodes.get('dialog').close();const published=readyView();published.released=true;published.can_release=false;published.point=point();published.reviews.one.reason='实际发布版本';f.c.api=async(url)=>url.endsWith('/review/view')?published:{watch_id:WATCH,run_id:RUN,revision:1,document:{...published.documents[0],body},review:published.reviews.one};await open(f);assert.equal(f.nodes.get('tracking-daily-reason').value,'实际发布版本');assert.equal(f.run('trackingDailyDraft().dirty'),false);assert.match(f.html(),/<fieldset disabled>/);
});

test('the snapshot metric exists before async baseline loading, uses release clocks and rejects invalid points',()=>{
  const f=fixture();f.run('trackingAILabor.view=null');let research=f.run('trackingAlignedResearch(value)');assert.equal(research.alignment.preferred_metric,'ai_labor_snapshot_share');assert.equal(research.alignment.metrics[0].ready,false);assert.equal(research.alignment.metrics[0].points.length,0);f.c.valid=point();f.run('trackingAILabor.view=sample;sample.daily.points=[valid];sample.daily.point_count=1');research=f.run('trackingAlignedResearch(value)');assert.equal(research.alignment.metrics[0].points[0].value,100);assert.equal(research.alignment.metrics[0].points[0].at,point().feature_available_at);assert.equal(research.alignment.metrics[0].points[0].T,1);
  for(const invalid of [{...point(),eligible_daily_point:false},{...point(),status:'pending'},{...point(),N:0},{...point(),value:0.5},{...point(),measurement_contract_sha256:null},{...point(),feature_available_at:'2026-10-15T20:00:00+08:00'}]){f.c.invalid=invalid;f.run('sample.daily.points=[invalid]');assert.equal(f.run('trackingAlignedResearch(value).alignment.metrics[0].points.length'),0)}
  f.run("value.watch.id='other';trackingDesk.id='other';location.hash='#tracking/other'");research=f.run('trackingAlignedResearch(value)');assert.equal(research.alignment.preferred_metric,undefined);assert.equal(research.alignment.metrics.some(m=>m.id==='ai_labor_snapshot_share'),false);
});

test('a clean cached review refreshes from the latest server judgment instead of borrowing its new revision',async()=>{
  const f=fixture({view:readyView()});await open(f);f.nodes.get('dialog').close();const newer=readyView();newer.revision=2;newer.reviews.one.reason='另一标签页的新判断';newer.reviews.one.author_stance='support';f.c.api=async url=>url.endsWith('/review/view')?clone(newer):{watch_id:WATCH,run_id:RUN,revision:2,document:{...newer.documents[0],body},review:newer.reviews.one};await f.run("trackingOpenDailyReview('"+RUN+"')");assert.equal(f.nodes.get('tracking-daily-reason').value,'另一标签页的新判断');assert.equal(f.nodes.get('tracking-daily-stance').value,'support');assert.equal(f.run('trackingDailyDraft().baseRevision'),2);assert.equal(f.run('trackingDailyDraft().dirty'),false);assert.equal(f.run('trackingDailyDraft().conflict'),false);
});

test('a dirty draft detects a changed server judgment, retains both versions and cannot silently save with the latest revision',async()=>{
  const f=fixture({view:readyView()});await open(f);f.input('tracking-daily-reason','我的未保存手写理由');f.nodes.get('dialog').close();const newer=readyView();newer.revision=2;newer.reviews.one.reason='另一标签页已保存的新判断';let mutations=0;f.c.api=async url=>url.endsWith('/review/view')?clone(newer):url.endsWith('/review/document')?{watch_id:WATCH,run_id:RUN,revision:2,document:{...newer.documents[0],body},review:newer.reviews.one}:(mutations++,newer);await f.run("trackingOpenDailyReview('"+RUN+"')");assert.equal(f.nodes.get('tracking-daily-reason').value,'我的未保存手写理由');assert.equal(f.run('trackingDailyDraft().baseRevision'),1);assert.equal(f.run('trackingDailyDraft().conflict'),true);assert.match(f.html(),/另一标签页已保存的新判断/);assert.match(f.html(),/不能直接保存或发布/);await f.run('trackingSaveDailyReview()');await f.run('trackingReleaseDailyReview()');assert.equal(mutations,0);await f.click('tracking-daily-draft-rebase');assert.equal(f.run('trackingDailyDraft().conflict'),false);assert.equal(f.run('trackingDailyDraft().baseRevision'),2);assert.equal(f.nodes.get('tracking-daily-reason').value,'我的未保存手写理由');assert.equal(f.nodes.get('tracking-daily-full-read').checked,false);assert.match(f.html(),/重新阅读/);assert.equal(mutations,0);
});

test('explicitly adopting the latest saved review discards only the selected conflicting local draft',async()=>{
  const f=fixture({view:readyView()});await open(f);f.input('tracking-daily-reason','待放弃草稿');f.nodes.get('dialog').close();const newer=readyView();newer.revision=2;newer.reviews.one.reason='保留的服务器复核';f.c.api=async url=>url.endsWith('/review/view')?clone(newer):{watch_id:WATCH,run_id:RUN,revision:2,document:{...newer.documents[0],body},review:newer.reviews.one};await f.run("trackingOpenDailyReview('"+RUN+"')");await f.click('tracking-daily-draft-server');assert.equal(f.nodes.get('tracking-daily-reason').value,'保留的服务器复核');assert.equal(f.run('trackingDailyDraft().dirty'),false);assert.equal(f.run('trackingDailyDraft().baseRevision'),2);assert.equal(f.run('trackingDailyDraft().conflict'),false);assert.match(f.html(),/由你明确放弃/);
});

test('saving another document may advance the run revision without invalidating this unchanged document draft',async()=>{
  const f=fixture({view:readyView()});await open(f);f.input('tracking-daily-reason','仍然基于同一篇原判断');f.nodes.get('dialog').close();const newer=readyView();newer.revision=2;f.c.api=async url=>url.endsWith('/review/view')?clone(newer):{watch_id:WATCH,run_id:RUN,revision:2,document:{...newer.documents[0],body},review:newer.reviews.one};await f.run("trackingOpenDailyReview('"+RUN+"')");assert.equal(f.nodes.get('tracking-daily-reason').value,'仍然基于同一篇原判断');assert.equal(f.run('trackingDailyDraft().dirty'),true);assert.equal(f.run('trackingDailyDraft().conflict'),false);assert.equal(f.run('trackingDailyDraft().baseRevision'),2);
});

test('a pending body read from a closed workspace cannot enter a reopened same-run same-document workspace',async()=>{
  const f=fixture();await open(f,null);let oldResolve;f.c.api=async()=>new Promise(r=>oldResolve=r);const oldRequest=f.run("trackingSelectDailyDocument('one')");f.nodes.get('dialog').close();let newViewResolve;f.c.api=async url=>url.endsWith('/review/view')?new Promise(r=>newViewResolve=r):{watch_id:WATCH,run_id:RUN,revision:0,document:{...reviewView().documents[0],body:'新打开工作区的已保存正文'},review:null};const reopen=f.run("trackingOpenDailyReview('"+RUN+"')");oldResolve({watch_id:WATCH,run_id:RUN,revision:0,document:{...reviewView().documents[0],body:'过期旧请求正文'},review:null});await oldRequest;assert.doesNotMatch(f.html(),/过期旧请求正文/);assert.equal(f.run('trackingDailyReview.document'),null);assert.equal(f.run('trackingDailyReview.loading'),false);newViewResolve(reviewView());await reopen;assert.match(f.html(),/新打开工作区的已保存正文/);assert.doesNotMatch(f.html(),/过期旧请求正文/);
});

test('body states are readable Chinese without displaying raw codes',()=>{
  const f=fixture();assert.equal(f.run("trackingDailyBodyLabel('captured_text_completeness_unverified')"),'文字已保存，整篇完整性待核');assert.equal(f.run("trackingDailyBodyLabel('future_unmapped_status')"),'文字状态待核');f.c.audit=reviewView();f.c.audit.documents[0].body_status='future_unmapped_status';const html=f.run('trackingDailyReviewHTML(audit)');assert.match(html,/文字状态待核/);assert.doesNotMatch(html,/future_unmapped_status|原始文字状态记录/);
});

test('a retained historical release is not presented as unreviewed when the current observation definition excludes it',()=>{
  const f=fixture();f.c.history={...baseline().daily.runs[0],review:{released:true,reviewed:1,total:1,unknown:0}};const html=f.run('trackingDailyRunHTML(history,[])');assert.match(html,/历史已发布 · 当前观察定义不适用/);assert.match(html,/查看历史复核与原文/);assert.doesNotMatch(html,/正文与标签待复核|未成为有效日级点|>复核与计算</);
});


test('Codex provenance is explicit and never relabels it as independent human verification',()=>{
  const f=fixture();f.c.provenanceView={review_provenance:{reviewer_kind_counts:{codex_saved_text_review:66,local_user:1}}};
  const html=f.run('trackingDailyProvenanceHTML(provenanceView)');assert.match(html,/Codex 已存文字复核 66 篇/);assert.match(html,/用户复核 1 篇/);assert.match(html,/尚非独立人工核验/);
  assert.equal(f.run('trackingDailyProvenanceHTML({})'),'');assert.equal(f.run("trackingDailyBodyLabel('not_attempted_route_unsupported')"),'当前固定清单未支持该正文地址');
});
