const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/ai-labor-direction.js'),'utf8');
const WATCH='topic-1e09ffafc0fe4b71b98fda9b',RUN='ai-labor-diagnostic-test',HASH='b'.repeat(64);
const body='😀作者引述：AI替代任务。AI替代任务。作者未表态。';
const clone=x=>JSON.parse(JSON.stringify(x));
const decode=x=>String(x??'').replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
function point(){return {eligible_daily_point:true,status:'valid_daily_point',N:4,T:2,target_date:'2026-10-15',at:'2026-10-16T10:00:00+08:00',observed_at:'2026-10-15T21:02:00+08:00',feature_available_at:'2026-10-16T10:00:00+08:00',contract_sha256:'a'.repeat(64),measurement_definition_sha256:'c'.repeat(64),measurement_version:'direction-v1',run_id:RUN,source_complete:true,stance_complete:true,conditional_complete:true,counts:{target_T:2,domain_N:4,stance_counts:{support:1,reject:0,mixed:0,reported:1,unclear:0,unknown:0},conditional_counts:{present:2,absent:0,unknown:0}},ratios:{support_share:.5,reject_share:0,mixed_share:0,reported_share:.5,unclear_share:0,conditional_share:1}}}
function view(){return {watch_id:WATCH,measurement:{version:'direction-v1',scope:'fixed-prefix',definitions:{support_share:{name:'支持构成',formula:'S/T',reason:'具体替代命题的作者支持构成'}}},series:{point_count:0,points:[],gaps:['尚无正式日级采集']},runs:[{run_id:RUN,attempt_class:'diagnostic',target_date:'2026-10-15',review_revision:0,source_complete:false,stance_complete:false,conditional_complete:false,can_publish:false,reason:'采集窗口外，不进入曲线',counts:{total:67,domain_N:null,target_T:11,stance_reviewed:1,conditional_reviewed:1,stance_counts:{support:0,reject:0,mixed:0,reported:1,unclear:0,unknown:10},conditional_counts:{present:1,absent:0,unknown:10}},documents:[{id:'one',membership:'target_discussion',title:'合成文章<script>',has_direction_review:false,author_stance:null,conditional:null,missing:[]},{id:'two',membership:'target_discussion',title:'第二篇',has_direction_review:false,author_stance:null,conditional:null,missing:[]}]}],supplements:[]}}
function original(id='one',review=null,revision=0){return {watch_id:WATCH,run_id:RUN,revision,document:{id,title:'合成文章<script>',body_hash:HASH,body,published_at:null,edited_at:null,captured_at:'2026-10-15T13:40:00+08:00',available_at:'2026-10-15T13:40:00+08:00'},existing_review:review,capture_review:{membership:'target_discussion',reason:'引用者表达具体任务替代，非总岗位净减少',quotes:[{text:'AI替代任务。',start:6,end:13,body_hash:HASH}]}}}
function review(){return {body_hash:HASH,author_stance:'reported',conditional:true,condition_text:'在作者明确列出的审批边界内',reason:'仅引述预测，不等于作者认可；条件单独保存。',full_text_read:true,quotes:[{text:'AI替代任务。',start:6,end:13,body_hash:HASH}],speaker:'被引述者，作者未表态',stance_target:{subclaim:'task_substitution',proposition:'在审批范围内将具体任务交给AI'},reviewer_kind:'codex_saved_text_review'}}
function fixture(apiImpl){
  const nodes=new Map(),events=new Map(),calls=[],modals=[];let html='',renderCount=0;
  nodes.set('dialog',{open:false});
  const parseNodes=value=>{
    for(const match of value.matchAll(/<input\b([^>]*\bid="([^"]+)"[^>]*)>/g))nodes.set(match[2],{value:decode(match[1].match(/\bvalue="([^"]*)"/)?.[1]||''),checked:/\bchecked\b/.test(match[1]),disabled:/\bdisabled\b/.test(match[1])});
    for(const match of value.matchAll(/<(textarea|select)\b([^>]*\bid="([^"]+)"[^>]*)>([\s\S]*?)<\/\1>/g)){
      const [,tag,attributes,id,content]=match;let inputValue='';
      if(tag==='textarea')inputValue=decode(content);
      else{const rows=[...content.matchAll(/<option\b([^>]*)>/g)],selected=rows.find(row=>/\bselected\b/.test(row[1]))||rows[0];inputValue=decode(selected?.[1].match(/\bvalue="([^"]*)"/)?.[1]||'')}
      nodes.set(id,{value:inputValue,disabled:/\bdisabled\b/.test(attributes)});
    }
    for(const match of value.matchAll(/<(?:div|form)\b[^>]*\bid="([^"]+)"/g))if(!nodes.has(match[1])){const node={};Object.defineProperty(node,'innerHTML',{set:value=>parseNodes(value),get:()=>''});nodes.set(match[1],node)}
  };
  const c=vm.createContext({Date,JSON,Set,Map,Array,Object,Number,Error,page:'tracking',trackingDesk:{id:WATCH,serial:1},trackingRouteTarget:()=>c.trackingDesk.id,fmt:x=>x,
    $:id=>nodes.get(id)||null,document:{addEventListener:(name,fn)=>{if(!events.has(name))events.set(name,[]);events.get(name).push(fn)}},
    api:async(url,args)=>{calls.push({url,args:clone(args)});if(apiImpl)return apiImpl(url,args);if(url.endsWith('/view'))return view();if(url.endsWith('/document'))return original(args.document_id);if(url.endsWith('/save'))return original(args.document_id,{...clone(args.review),reviewer_kind:'local_user'},args.expected_revision+1);throw Error('unexpected '+url)},
    render:()=>{renderCount++;html=vm.runInContext('renderAILaborDirection()',c)},notice:message=>{c.lastNotice=message},
    modal:(title,value)=>{html=value;modals.push({title,html:value});
      for(const key of [...nodes.keys()])if(key.startsWith('ai-labor-direction-'))nodes.delete(key);
      parseNodes(value);
      nodes.get('dialog').open=true;
    }});
  vm.runInContext(source,c,{filename:'ai-labor-direction.js'});c.sample=view();vm.runInContext('aiLaborDirectionState.view=sample',c);
  const run=code=>vm.runInContext(code,c),input=(key,value)=>{const node=nodes.get('ai-labor-direction-'+key);assert.ok(node,'input exists '+key);if(key==='full-read')node.checked=value;else node.value=value;const form=nodes.get('ai-labor-direction-form');form?.oninput?.({target:{id:'ai-labor-direction-'+key}})};
  const target=(attribute,value,extra={})=>({dataset:{[attribute.replace(/-([a-z])/g,(_,letter)=>letter.toUpperCase())]:value,...extra},closest(selector){return selector==='[data-'+attribute+']'?this:null}});
  return {c,run,nodes,calls,modals,input,html:()=>html,renderCount:()=>renderCount,draw:()=>run('renderAILaborDirection()'),open:async(id='one')=>run(`openAILaborDirectionDocument('${RUN}','${id}')`),click:async(attribute,value='',extra)=>{for(const fn of events.get('click')||[])await fn({target:target(attribute,value,extra)})}};
}

test('diagnostic counts are visible separately and never become time-series values',()=>{
  const f=fixture(),html=f.draw();assert.match(html,/有效方向日级点 0/);assert.match(html,/T=11/);assert.match(html,/诊断采集 · 不进入日级曲线/);assert.match(html,/附条件讨论（可与任一立场重叠）/);assert.match(html,/任务替代、岗位缩减和总就业变化需分别解释/);assert.match(html,/作者标签待定 10/);assert.match(html,/条件标注待定 10/);assert.match(html,/合成文章&lt;script&gt;/);assert.doesNotMatch(html,/<script>|发布本轮方向指标/);const metrics=clone(f.run('aiLaborDirectionMetrics()'));assert.equal(metrics.length,6);assert.ok(metrics.every(metric=>!metric.ready&&metric.points.length===0));assert.equal(f.calls.length,0);
});
test('the six percentage metrics use actual direction-release clocks and preserve point provenance',()=>{
  const f=fixture();f.c.p=point();f.run('sample.series.points=[p];sample.series.point_count=1');const metrics=clone(f.run('aiLaborDirectionMetrics()'));assert.equal(metrics[0].id,'ai_labor_direction_support_share');assert.equal(metrics[0].points[0].value,50);assert.equal(metrics[1].points[0].value,0);assert.equal(metrics[5].points[0].value,100);assert.equal(metrics[0].points[0].at,point().feature_available_at);assert.equal(metrics[0].points[0].observed_at,point().observed_at);assert.equal(metrics[0].points[0].measurement_contract_sha256,point().measurement_definition_sha256);assert.equal(metrics[0].points[0].ratios.conditional_share,1);assert.match(f.draw(),/有效方向日级点 1/);assert.equal(f.calls.length,0);
});
test('unreleased, malformed, incomplete or temporally invalid direction points remain empty',()=>{
  const invalid=[{...point(),eligible_daily_point:false},{...point(),status:'diagnostic'},{...point(),T:0},{...point(),N:0},{...point(),measurement_version:''},{...point(),contract_sha256:'bad'},{...point(),measurement_definition_sha256:null},{...point(),feature_available_at:'2026-10-15T10:00:00+08:00'},{...point(),target_date:'2026-02-30'},{...point(),ratios:{...point().ratios,support_share:null}},{...point(),ratios:{...point().ratios,reported_share:.3}},{...point(),ratios:{...point().ratios,conditional_share:1.01}},{...point(),source_complete:false},{...point(),stance_complete:false},{...point(),conditional_complete:false},{...point(),counts:{...point().counts,stance_counts:{...point().counts.stance_counts,unknown:1}}},{...point(),counts:{...point().counts,conditional_counts:{...point().counts.conditional_counts,unknown:1}}},{...point(),ratios:{...point().ratios,support_share:0,reported_share:1}},{...point(),counts:{...point().counts,domain_N:3}}];
  const f=fixture();for(const value of invalid){f.c.p=value;f.run('sample.series.points=[p];sample.series.point_count=1');assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),0);assert.match(f.draw(),/有效方向日级点 0/)}
});
test('read-only loading rejects stale narrative and superseded responses without new collection or model work',async()=>{
  let firstResolve;const f=fixture(()=>new Promise(resolve=>firstResolve=resolve));f.run('aiLaborDirectionState.view=null');const pending=f.run('loadAILaborDirection(trackingDesk.id,trackingDesk.serial)');f.run("trackingDesk.id='other';trackingDesk.serial++");firstResolve(view());await pending;assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(f.draw(),'');assert.deepEqual(f.calls.map(call=>call.url),['/api/tracking/ai-labor/direction/view']);
  let resolveOld;const g=fixture((url,args)=>g.calls.length===1?new Promise(resolve=>resolveOld=resolve):Promise.resolve({...view(),measurement:{version:'latest'}}));const old=g.run('loadAILaborDirection(trackingDesk.id,1)');await g.run('loadAILaborDirection(trackingDesk.id,1)');resolveOld(view());await old;assert.equal(g.run('aiLaborDirectionState.view.measurement.version'),'latest');
});
test('identity mismatch is explicit and the previous capture-basis view is invalidated',async()=>{
  const f=fixture(()=>({...view(),watch_id:'other'}));await f.run('loadAILaborDirection(trackingDesk.id,1)');assert.match(f.draw(),/身份不匹配/);assert.doesNotMatch(f.draw(),/下面保留上次成功读取的记录/);assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),0);
});
test('direction editor starts with explicit unknown condition and does not copy old membership stance or quotes',async()=>{
  const f=fixture();await f.open();assert.match(f.html(),/来源发表 未知 · 编辑 未知/);assert.match(f.html(),/2026-10-15T13:40:00\+08:00/);assert.match(f.html(),/尚无方向引用/);assert.match(f.html(),/不会自动当作本次方向判断/);assert.equal(f.run('aiLaborDirectionDraft().author_stance'),'');assert.equal(f.run('aiLaborDirectionDraft().conditional'),'unknown');assert.equal(f.run('aiLaborDirectionDraft().quotes.length'),0);assert.equal(f.run('aiLaborDirectionDraft().full_text_read'),false);assert.equal(f.calls.length,1);assert.equal(f.calls[0].url,'/api/tracking/ai-labor/direction/document');assert.doesNotMatch(f.html(),/<script>/);
});
test('existing Codex and user provenance stay distinct without independent-human claims',async()=>{
  const f=fixture((url,args)=>original(args.document_id,review(),1));await f.open();assert.match(f.html(),/Codex 已存文字复核，尚非独立人工核验/);assert.equal(f.run('aiLaborDirectionDraft().conditional'),'true');assert.equal(f.run('aiLaborDirectionDraft().subclaim'),'task_substitution');
  const g=fixture((url,args)=>original(args.document_id,{...review(),reviewer_kind:'local_user'},1));await g.open();assert.match(g.html(),/用户保存的方向复核/);assert.doesNotMatch(g.html(),/Codex 已存文字复核/);
});
test('quote matching uses Unicode positions and a repeated sentence requires deliberate occurrence selection',async()=>{
  const f=fixture();await f.open();f.input('quoteText','AI替代任务。');const matches=clone(f.run('aiLaborDirectionQuoteMatches(aiLaborDirectionEditor.value.document.body,aiLaborDirectionDraft().quoteText)'));assert.deepEqual(matches,[{start:6,end:13},{start:13,end:20}]);assert.throws(()=>f.run('aiLaborDirectionAddQuote()'),/多次/);f.input('quoteOccurrence','13');f.run('aiLaborDirectionAddQuote()');assert.deepEqual(clone(f.run('aiLaborDirectionDraft().quotes[0]')),{start:13,end:20,text:'AI替代任务。',body_hash:HASH});assert.match(f.html(),/Unicode位置 13—20/);f.input('quoteText','没有出现的句子');assert.throws(()=>f.run('aiLaborDirectionAddQuote()'),/不在已保存正文/);assert.equal(f.calls.length,1);
});
test('late or mismatched document reads cannot overwrite another modal or a changed narrative',async()=>{
  let resolve;const f=fixture(()=>new Promise(done=>resolve=done));const pending=f.open();f.c.modal('手写对话','<input id="manual" value="保留">');resolve(original());await pending;assert.equal(f.modals.at(-1).title,'手写对话');assert.doesNotMatch(f.html(),/😀作者引述/);
  const g=fixture(()=>original('wrong'));await g.open();assert.match(g.html(),/原文身份或方向复核版本不匹配/);assert.doesNotMatch(g.html(),/😀作者引述/);
});
test('unknown condition is saved as null, with exact quotes and separate subclaim target; save never publishes',async()=>{
  const f=fixture((url,args)=>url.endsWith('/document')?original(args.document_id,{...review(),conditional:null,condition_text:null},1):url.endsWith('/save')?original(args.document_id,{...args.review,reviewer_kind:'local_user'},2):view());await f.open();f.input('reason','用户核对引句与说话人后的判断');await f.run('saveAILaborDirectionDocument()');const save=f.calls.find(call=>call.url.endsWith('/save'));assert.ok(save);assert.equal(save.args.expected_revision,1);assert.equal(save.args.review.conditional,null);assert.equal(save.args.review.condition_text,null);assert.equal(save.args.review.author_stance,'reported');assert.deepEqual(save.args.review.stance_target,review().stance_target);assert.deepEqual(save.args.review.quotes,review().quotes);assert.equal(f.run('aiLaborDirectionDraft().dirty'),false);assert.match(f.html(),/尚未发布为曲线点/);assert.equal(f.calls.filter(call=>/\/(start|release)$/.test(call.url)).length,0);
});
test('saving requires full-text acknowledgment, specific target, exact evidence and explicit condition explanation',async()=>{
  const f=fixture((url,args)=>original(args.document_id,review(),1));await f.open();f.input('full-read',false);await assert.rejects(f.run('saveAILaborDirectionDocument()'),/读完/);f.input('full-read',true);f.input('subclaim','');await assert.rejects(f.run('saveAILaborDirectionDocument()'),/替代层次/);f.input('subclaim','task_substitution');f.input('condition_text','');await assert.rejects(f.run('saveAILaborDirectionDocument()'),/条件原意/);assert.equal(f.calls.length,1);
});
test('failed saves preserve hand edits, original labels and optimistic revision',async()=>{
  const f=fixture((url,args)=>url.endsWith('/document')?original(args.document_id,review(),1):Promise.reject(Error('复核版本已改变')));await f.open();f.input('reason','不可丢失的用户文字');await f.run('saveAILaborDirectionDocument()');assert.equal(f.run('aiLaborDirectionDraft().reason'),'不可丢失的用户文字');assert.equal(f.run('aiLaborDirectionDraft().dirty'),true);assert.equal(f.run('aiLaborDirectionEditor.value.revision'),1);assert.match(f.html(),/复核版本已改变/);
});
test('dirty drafts survive switching/reopening and conflict with changed saved judgments until explicit resolution',async()=>{
  let current=review(),revision=1;const f=fixture((url,args)=>original(args.document_id,current,revision));await f.open();f.input('reason','我的手写方向判断');await f.open('two');await f.open('one');assert.equal(f.run('aiLaborDirectionDraft().reason'),'我的手写方向判断');assert.equal(f.run('aiLaborDirectionDraft().conflict'),false);current={...review(),reason:'另一处的新判断'};revision=2;await f.open('one');assert.equal(f.run('aiLaborDirectionDraft().conflict'),true);assert.match(f.html(),/另一处的新判断/);await assert.rejects(f.run('saveAILaborDirectionDocument()'),/处理草稿冲突/);f.run('aiLaborDirectionResolveConflict(true)');assert.equal(f.run('aiLaborDirectionDraft().reason'),'我的手写方向判断');assert.equal(f.run('aiLaborDirectionDraft().full_text_read'),false);assert.equal(f.run('aiLaborDirectionDraft().quotes.length'),0);assert.equal(f.run('aiLaborDirectionDraft().baseRevision'),2);
});
test('a clean cached draft adopts current labels while a dirty unchanged judgment can adopt a newer run revision',async()=>{
  let current=review(),revision=1;const f=fixture((url,args)=>original(args.document_id,current,revision));await f.open();f.nodes.get('dialog').open=false;current={...review(),reason:'新的已保存判断'};revision=2;await f.open();assert.equal(f.run('aiLaborDirectionDraft().reason'),'新的已保存判断');f.input('reason','未保存但依据未变');revision=3;await f.open();assert.equal(f.run('aiLaborDirectionDraft().conflict'),false);assert.equal(f.run('aiLaborDirectionDraft().baseRevision'),3);assert.equal(f.run('aiLaborDirectionDraft().reason'),'未保存但依据未变');
});
test('release is a separate explicit daily-only action blocked by diagnostics and unsaved drafts',async()=>{
  const f=fixture((url,args)=>({...view(),series:{point_count:1,points:[point()],gaps:[]}}));await f.run(`releaseAILaborDirection('${RUN}')`);assert.equal(f.calls.length,0);f.run("sample.runs[0].attempt_class='daily';sample.runs[0].can_publish=true;sample.runs[0].source_complete=true;sample.runs[0].stance_complete=true;sample.runs[0].conditional_complete=true");f.run(`aiLaborDirectionEditor.drafts.set('${RUN}/one',{dirty:true})`);await assert.rejects(f.run(`releaseAILaborDirection('${RUN}')`),/未保存方向草稿/);assert.equal(f.calls.length,0);f.run('aiLaborDirectionEditor.drafts.clear()');await f.run(`releaseAILaborDirection('${RUN}')`);assert.equal(f.calls.length,1);assert.equal(f.calls[0].url,'/api/tracking/ai-labor/direction/release');assert.equal(f.calls[0].args.expected_revision,0);assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),1);
});
test('a released document remains read-only and cannot be saved again through the editor',async()=>{
  const f=fixture((url,args)=>original(args.document_id,review(),1));f.run('sample.runs[0].released=true');await f.open();assert.match(f.html(),/<fieldset disabled/);assert.doesNotMatch(f.html(),/>保存这篇方向复核</);await f.run('saveAILaborDirectionDocument()');assert.equal(f.calls.length,1);
});
test('missing classification keeps known counts partial and only target discussions receive editing buttons',()=>{
  const f=fixture();f.run("sample.runs[0].counts.target_T=null;sample.runs[0].counts.known_target_T=11;sample.runs[0].documents.push({id:'outside',title:'领域外材料',membership:'NONE'})");const html=f.draw();assert.match(html,/T=待核/);assert.match(html,/已知部分目标讨论 11 篇/);assert.match(html,/构成不是全池比例/);assert.doesNotMatch(html,/data-ai-labor-direction-document="outside"/);assert.match(html,/具体替代命题的方向标注 · 2 篇/);
});
test('supplemented outside-domain material is readable with distinct clocks and cannot edit direction labels',async()=>{
  const outside={...original(),document:{...original().document,membership:'NONE',published_at:'2026-10-15T13:10:00+08:00',captured_at:'2026-10-15T18:00:00+08:00',available_at:'2026-10-15T18:00:00+08:00'},existing_review:{...review(),author_stance:'none',reason:'文章谈电池项目，没有AI替代劳动命题。'}};
  const f=fixture(()=>outside);f.c.supplement={run_id:'supplement-one',source_run_id:RUN,status:'completed',started_at:'2026-10-15T18:00:00+08:00',completed_at:'2026-10-15T18:01:00+08:00',documents:[{id:'one',title:'补齐正文',body_chars:123,published_at:outside.document.published_at,available_at:outside.document.available_at,membership:'NONE'}]};f.run('sample.supplements=[supplement];sample.runs[0].documents[0].membership="NONE"');const html=f.draw();assert.match(html,/查看补文原文/);assert.match(html,/已保存文字 123 字/);assert.match(html,/领域外，保留原文但不加入分母/);assert.match(html,/2026-10-15T18:00:00\+08:00/);await f.open();assert.match(f.html(),/领域外材料：保留全文和核验记录/);assert.match(f.html(),/没有AI替代劳动命题/);assert.match(f.html(),/2026-10-15T13:10:00\+08:00/);assert.doesNotMatch(f.html(),/ai-labor-direction-form|保存这篇方向复核|data-ai-labor-direction-quote-remove/);await f.run('saveAILaborDirectionDocument()');assert.equal(f.calls.length,1);
});
test('supplement status reflects saved classification without rewriting the original receipt code',()=>{
  const f=fixture();f.c.supplement={run_id:'saved-supplement',source_run_id:RUN,status:'completed_supplement_review_pending',documents:[{id:'one',title:'补齐正文',body_chars:123,membership:'NONE'}]};f.run('sample.supplements=[supplement]');let html=f.draw();assert.match(html,/补文已保存 · 归属已复核/);assert.doesNotMatch(html,/completed_supplement_review_pending/);assert.equal(f.c.supplement.status,'completed_supplement_review_pending');f.c.supplement.documents[0].membership='unknown';html=f.draw();assert.match(html,/补文已保存 · 归属待核/);assert.equal(f.c.supplement.status,'completed_supplement_review_pending');
});
test('run restrictions, complete denominator and minute-only publication precision are explicit',async()=>{
  const minute={...original(),document:{...original().document,published_at:'2026-10-15T13:10:00+08:00',publication_precision:'minute'}};
  const f=fixture(()=>minute);f.run("sample.runs[0].counts.domain_N=21;sample.runs[0].reason='实际为目标日21:00—21:30内启动的日级采集；诊断采集不能发布' ");let html=f.draw();assert.match(html,/AI—劳动相关 N=21 · 目标讨论 T=11/);assert.match(html,/尚未满足：<\/b>实际为目标日21:00—21:30/);assert.match(html,/原日级回执保留补文前的缺失/);assert.match(html,/本面板是后来取得文字后的复核层/);assert.doesNotMatch(html,/52\.4%/);await f.open();assert.match(f.html(),/来源发表 2026-10-15T13:10\+08:00（分钟精度，秒未知） · 编辑 未知/);assert.doesNotMatch(f.html(),/来源发表 2026-10-15T13:10:00/);assert.equal(f.c.sample.runs[0].reason,'实际为目标日21:00—21:30内启动的日级采集；诊断采集不能发布');
});
test('refresh invalidates old direction points immediately and a failed read cannot restore the old basis',async()=>{
  let reject;const f=fixture(()=>new Promise((resolve,fail)=>reject=fail));f.c.p=point();f.run('sample.series.points=[p];sample.series.point_count=1');assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),1);
  const pending=f.run('loadAILaborDirection(trackingDesk.id,1)');assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(f.run('aiLaborDirectionState.loading'),true);assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),0);assert.match(f.html(),/正在读取已保存的方向复核/);
  reject(Error('本轮依据已改变，读取失败'));await pending;assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(f.run('aiLaborDirectionState.loading'),false);assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),0);assert.match(f.draw(),/本轮依据已改变，读取失败/);
});
test('direction reader links only exact approved news origins with explicit user activation and safe new-tab attributes',async()=>{
  for(const host of ['finance','stock','auto'])for(const protocol of ['http','https']){
    const url=protocol+'://'+host+'.eastmoney.com/a/202610153896747553.html',f=fixture((route,args)=>({...original(args.document_id),document:{...original(args.document_id).document,source_url:url}}));
    await f.open();assert.match(f.html(),new RegExp('href="'+url.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'" target="_blank" rel="noopener noreferrer">查看来源原页 ↗</a>'));assert.equal(f.calls.length,1);assert.equal(f.calls[0].url,'/api/tracking/ai-labor/direction/document');
  }
});
test('direction reader never creates links for scripts, foreign origins, credentials, ports, queries, fragments or whitespace',async()=>{
  const invalid=['javascript:alert(1)','data:text/html,<script>bad()</script>','https://finance.eastmoney.com.evil.example/a/123.html','https://finance.eastmoney.com@evil.example/a/123.html','https://user@finance.eastmoney.com/a/123.html','https://finance.eastmoney.com:443/a/123.html','https://finance.eastmoney.com/a/123.html?x=1','https://finance.eastmoney.com/a/123.html#fragment','https://finance.eastmoney.com/a/non-digits.html','https://finance.eastmoney.com/a/123.html\n',null];
  for(const source_url of invalid){const f=fixture((route,args)=>({...original(args.document_id),document:{...original(args.document_id).document,source_url}}));await f.open();assert.match(f.html(),/来源链接待核/);assert.doesNotMatch(f.html(),/href=|查看来源原页/);assert.equal(f.calls.length,1)}
});
