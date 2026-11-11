const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

// Synthetic integration contracts only. These checks combine the three actual
// frontend modules and neither acquire text/quotes nor invoke a model.
const sources=['etf-alignment.js','narrative-tracking.js','ai-labor-direction.js'].map(name=>({name,text:fs.readFileSync(path.join(__dirname,'../frontend',name),'utf8')}));
const WATCH='topic-1e09ffafc0fe4b71b98fda9b',SYMBOL='159995.SZ';
const clone=value=>JSON.parse(JSON.stringify(value));
const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function directionPoint(day='2026-10-14',overrides={}){
  const next=new Date(Date.parse(day+'T00:00:00Z')+86400000).toISOString().slice(0,10),at=next+'T20:00:00+08:00';
  return {run_id:'synthetic-'+day,eligible_daily_point:true,status:'valid_daily_point',measurement_version:'ai-labor-direction-composition-v1',measurement_contract_sha256:'a'.repeat(64),measurement_definition_sha256:'b'.repeat(64),contract_sha256:'c'.repeat(64),target_date:day,observed_at:day+'T21:01:00+08:00',feature_available_at:at,at:day+'T00:00:00+08:00',T:4,N:8,source_complete:true,stance_complete:true,conditional_complete:true,
    counts:{target_T:4,domain_N:8,stance_counts:{support:1,reject:1,mixed:0,reported:2,unclear:0,unknown:0},conditional_counts:{present:3,absent:1,unknown:0}},
    ratios:{support_share:.25,reject_share:.25,mixed_share:0,reported_share:.5,unclear_share:0,conditional_share:.75},...overrides};
}
function dossier(id=WATCH){return {watch:{id,kind:'topic',title:'AI会替代人类工作',revision:2,symbols:[SYMBOL]},etf_links:[{symbol:SYMBOL}],evidence:[],timeline:{archive_events:[]},association:{reason:'未具备可估计关联的数据'},observational_series:{publication_day_points:[{at:'2026-10-14T23:59:59+08:00',source_documents:99,reviewed_explanation_documents:20}]},etf_alignment:{symbol:SYMBOL,modes:{daily:{points:[{at:'2026-10-14T15:00:00+08:00',value:1.1,benchmark_value:2.1},{at:'2026-10-15T15:00:00+08:00',value:1.2,benchmark_value:2.2}],events:[{id:'publication',kind:'source_publication',at:'2026-10-14T12:00:00+08:00',label:'原文公开'}]},intraday:{points:[{at:'2026-10-15T14:00:00+08:00',value:1},{at:'2026-10-15T14:01:00+08:00',value:1.1}],events:[]}}}}}
function fixture(points=[],{apiImpl}={}){
  const nodes=new Map(),events=new Map(),calls=[];let html='';
  const c=vm.createContext({Date,JSON,Map,Set,Array,Object,Number,Error,page:'overview',location:{hash:'#tracking/'+WATCH},esc:escape,fmt:value=>Number.isFinite(Date.parse(value))?String(value):'未知',link:(url,label)=>`<a href="${escape(url)}">${escape(label)}</a>`,$:id=>nodes.get(id)||null,selectedWatch:()=>({name:'合成半导体ETF'}),document:{addEventListener:(name,fn)=>{if(!events.has(name))events.set(name,[]);events.get(name).push(fn)},querySelectorAll:()=>[]},window:{addEventListener(){}},notice(){},guarded:fn=>fn,
    api:(url,args)=>{calls.push({url,args:clone(args)});if(apiImpl)return apiImpl(url,args);throw Error('Read-only chart must not issue API calls')},render:()=>{html=vm.runInContext('renderAlignedDesk(trackingAlignedResearch(fixtureDossier))',c)}});
  for(const source of sources)vm.runInContext(source.text,c,{filename:source.name});
  c.fixtureDossier=dossier();c.fixtureDirection={watch_id:WATCH,measurement:{version:'ai-labor-direction-composition-v1',definitions:{}},series:{point_count:points.length,points:clone(points),gaps:[]},runs:[],supplements:[]};
  vm.runInContext("page='tracking';trackingDesk.id=fixtureDossier.watch.id;trackingDesk.serial=1;trackingDesk.symbol='159995.SZ';trackingDesk.watchlist=[{symbol:'159995.SZ',name:'合成半导体ETF'}];trackingDesk.view=fixtureDossier;trackingAILabor.view={watch_id:fixtureDossier.watch.id,baseline:{display_percent:45.8,target_discussion_T:11,domain_eligible_N:24},daily:{point_count:0,points:[]}};aiLaborDirectionState.view=fixtureDirection",c);
  const run=code=>vm.runInContext(code,c),draw=()=>{c.render();return html};
  const select=key=>{draw();nodes.set('alignment-metric',{});run('bindAlignedDesk()');nodes.get('alignment-metric').onchange({target:{value:'ai_labor_direction_'+key}});return html};
  const mode=value=>{run(`alignmentDesk.mode='${value}'`);return draw()};
  return {c,run,calls,nodes,draw,select,mode,html:()=>html,data:()=>clone(run('alignedData(trackingAlignedResearch(fixtureDossier))'))};
}
const metricDots=html=>[...html.matchAll(/<circle class="alignment-metric-dot"[^>]*data-aligned-at="([^"]+)"[^>]*cx="([^"]+)"[^>]*cy="([^"]+)"/g)].map(match=>({at:match[1],x:Number(match[2]),y:Number(match[3])}));
const priceDots=html=>[...html.matchAll(/<circle class="alignment-price-dot"[^>]*data-aligned-at="([^"]+)"[^>]*cx="([^"]+)"/g)].map(match=>({at:match[1],x:Number(match[2])}));
const metricPath=html=>html.match(/<path class="alignment-metric-line" d="([^"]*)"/)?.[1]||'';

test('tracking bridge offers six separate direction metrics while retaining the original discussion share',()=>{
  const f=fixture(),research=clone(f.run('trackingAlignedResearch(fixtureDossier)')),metrics=research.alignment.metrics;
  assert.equal(metrics.filter(metric=>metric.id.startsWith('ai_labor_direction_')).length,6);
  assert.equal(metrics.filter(metric=>metric.id==='ai_labor_snapshot_share').length,1);
  assert.equal(research.alignment.preferred_metric,'ai_labor_snapshot_share');
  assert.ok(metrics.filter(metric=>metric.id.startsWith('ai_labor_direction_')).every(metric=>!metric.ready&&metric.points.length===0));
  f.run("fixtureDossier.watch.id='other';trackingDesk.id='other'");
  assert.equal(f.run("trackingAlignedResearch(fixtureDossier).alignment.metrics.some(metric=>metric.id.startsWith('ai_labor_direction_'))"),false);
  assert.equal(f.calls.length,0);
});
test('actual direction availability determines the shared x coordinate rather than target day or supplied stale at',()=>{
  const p=directionPoint(),f=fixture([p]),html=f.select('support_share'),data=f.data(),metrics=metricDots(html),prices=priceDots(html);
  assert.equal(data.metricPoints.length,1);assert.equal(data.metricPoints[0].at,p.feature_available_at);
  assert.equal(data.metricPoints[0].observed_at,p.observed_at);assert.equal(data.metricPoints[0].value,25);
  assert.equal(metrics[0].at,p.feature_available_at);assert.ok(metrics[0].x>prices.at(-1).x);
  const expected=(Date.parse(p.feature_available_at)-Date.parse(prices[0].at))/(Date.parse(prices.at(-1).at)-Date.parse(prices[0].at));
  assert.ok(Math.abs((metrics[0].x-prices[0].x)/(prices.at(-1).x-prices[0].x)-expected)<1e-10);
  assert.match(html,/分母为目标讨论材料 T=4/);assert.match(html,/尚无之后行情/);assert.match(html,/不会回填到此前收盘/);
  assert.equal(f.calls.length,0);
});
test('no released direction points leaves a visible empty lane without borrowing 11/24 or retrospective article counts',()=>{
  const f=fixture();for(const key of ['support_share','reject_share','mixed_share','reported_share','unclear_share','conditional_share']){
    const html=f.select(key);assert.equal(metricDots(html).length,0);assert.equal(metricPath(html),'');assert.doesNotMatch(html,/class="alignment-count"/);assert.match(html,/尚无合格并已释放的日级点 · 留空不代表0/);assert.equal(f.data().metricPoints.length,0);
  }
  assert.equal(f.calls.length,0);
});
test('ratio/count inconsistency, incomplete capture or labels, and unknown tags are rejected before bridging',()=>{
  const p=directionPoint(),invalid=[
    {...p,source_complete:false},{...p,stance_complete:false},{...p,conditional_complete:false},{...p,eligible_daily_point:false},{...p,status:'diagnostic'},
    {...p,ratios:{...p.ratios,support_share:.5,reject_share:0}},
    {...p,counts:{...p.counts,stance_counts:{...p.counts.stance_counts,unknown:1}}},
    {...p,counts:{...p.counts,conditional_counts:{present:2,absent:1,unknown:1}}},
    {...p,feature_available_at:'2026-10-14T20:59:00+08:00'},
  ];
  for(const point of invalid){const f=fixture([point]),html=f.select('support_share');assert.equal(f.data().metricPoints.length,0);assert.equal(metricDots(html).length,0);assert.equal(metricPath(html),'')}
});
test('alignment independently rejects forged value units or mismatched metric identity after the bridge',()=>{
  for(const mutation of [point=>{point.value=.25},point=>{point.value=30},point=>{point.metric_key='reported_share'},point=>{point.counts.stance_counts.support=2}]){
    const f=fixture([directionPoint()]);f.select('support_share');f.c.injected=clone(f.run('trackingAlignedResearch(fixtureDossier)'));mutation(f.c.injected.alignment.metrics.find(metric=>metric.id==='ai_labor_direction_support_share').points[0]);
    const data=clone(f.run('alignedData(injected)'));assert.equal(data.metricPoints.length,0);assert.equal(data.metricRejectedPoints,1);assert.equal(metricDots(f.run('renderAlignedDesk(injected)')).length,0);
  }
});
test('consecutive valid direction days connect and a definition-hash change creates a real SVG break',()=>{
  const first=directionPoint('2026-10-14'),second=directionPoint('2026-10-15'),f=fixture([first,second]);let html=f.select('support_share');
  assert.equal(metricDots(html).length,2);assert.equal((metricPath(html).match(/M/g)||[]).length,1);assert.equal((metricPath(html).match(/L/g)||[]).length,1);
  f.c.fixtureDirection.series.points[1].measurement_definition_sha256='d'.repeat(64);html=f.draw();
  assert.equal(metricDots(html).length,2);assert.equal((metricPath(html).match(/M/g)||[]).length,2);assert.equal((metricPath(html).match(/L/g)||[]).length,0);assert.equal(f.calls.length,0);
});
test('different metric keys, capture contracts or versions never connect even with consecutive target dates',()=>{
  const f=fixture([directionPoint('2026-10-14'),directionPoint('2026-10-15')]);f.select('support_share');const [first,second]=f.data().metricPoints;
  for(const changes of [{metric_key:'reject_share'},{measurement_contract_sha256:'d'.repeat(64)},{contract_sha256:'e'.repeat(64)},{measurement_version:'new-version'},{measurement_definition_sha256:'f'.repeat(64)}]){
    f.c.previous=first;f.c.following={...second,...changes};assert.equal(f.run('alignedMetricConnect(previous,following)'),false);
    const trace=f.run('alignedMetricLine([previous,following],value=>value/1000,value=>value)');assert.equal((trace.match(/M/g)||[]).length,2);assert.equal((trace.match(/L/g)||[]).length,0);
  }
});
test('missing target days and concentrated later review retain dots but break the direction line',()=>{
  const first=directionPoint('2026-10-14'),missingDay=directionPoint('2026-10-16'),f=fixture([first,missingDay]);let html=f.select('support_share');assert.equal((metricPath(html).match(/M/g)||[]).length,2);assert.equal((metricPath(html).match(/L/g)||[]).length,0);
  const g=fixture([first,directionPoint('2026-10-15',{feature_available_at:'2026-10-16T22:00:00+08:00'})]);
  g.c.fixtureDirection.series.points[0].feature_available_at='2026-10-16T20:00:00+08:00';html=g.select('support_share');assert.equal(metricDots(html).length,2);assert.equal((metricPath(html).match(/M/g)||[]).length,2);assert.equal((metricPath(html).match(/L/g)||[]).length,0);
});
test('a genuinely zero stance fraction remains a dot while day-level direction metrics never become minute samples',()=>{
  const f=fixture([directionPoint()]),html=f.select('mixed_share');assert.equal(metricDots(html).length,1);assert.equal(metricDots(html)[0].y,357);assert.match(html,/混合立场占比 · 0\.00%/);
  const intraday=f.mode('intraday');assert.equal(metricDots(intraday).length,0);assert.equal(metricPath(intraday),'');assert.doesNotMatch(intraday,/id="alignment-metric"|叙事指标|alignment-unavailable|alignment-association/);assert.equal(f.calls.length,0);
});
test('a successful daily refresh rereads direction once, clears old-basis plots during loading and retains drafts on read failure',async()=>{
  let rejectDirection;
  const freshBase={watch_id:WATCH,daily:{point_count:0,points:[],today:'2026-10-15',runs:[]}};
  const f=fixture([directionPoint()],{apiImpl:(url,args)=>{
    if(url==='/api/tracking/ai-labor/view')return Promise.resolve(clone(freshBase));
    if(url==='/api/tracking/ai-labor/direction/view')return new Promise((resolve,reject)=>rejectDirection=reject);
    throw Error('Unexpected API route '+url);
  }});
  f.select('support_share');assert.equal(metricDots(f.html()).length,1);f.run("aiLaborDirectionEditor.drafts.set('retained/one',{dirty:true,reason:'保留用户方向草稿'})");
  const pending=f.run('trackingLoadAILabor(trackingDesk.id,trackingDesk.serial)');await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.run('aiLaborDirectionState.loading'),true);assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(metricDots(f.html()).length,0);assert.equal(metricPath(f.html()),'');
  assert.deepEqual(f.calls.map(call=>call.url),['/api/tracking/ai-labor/view','/api/tracking/ai-labor/direction/view']);
  rejectDirection(Error('新basis方向读取失败'));await pending;
  assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(f.run('aiLaborDirectionMetrics()[0].points.length'),0);assert.equal(f.run("aiLaborDirectionEditor.drafts.get('retained/one').reason"),'保留用户方向草稿');
  assert.equal(f.run('trackingAILabor.view.watch_id'),WATCH);assert.equal(f.run('aiLaborDirectionState.error'),'新basis方向读取失败');
});
test('saving legacy membership refreshes direction for the new basis without losing later handwritten modal drafts',async()=>{
  let resolveDirection;
  const runId='synthetic-membership-run',review={membership:'target_discussion',author_stance:'reported',reason:'已保存的原归属',speaker:'引述者',condition:'',horizon:'',full_text_read:true,quotes:[{text:'AI替代任务。',start:0,end:7,body_hash:'d'.repeat(64)}]};
  const reviewView={watch_id:WATCH,run_id:runId,revision:1,released:false,can_release:false,documents:[{id:'one',title:'合成归属材料',body_hash:'d'.repeat(64),body_status:'captured'}],reviews:{one:review},calculation:{N:null,T:null,known_counts:{}},gates:[]};
  const f=fixture([directionPoint()],{apiImpl:(url,args)=>{
    if(url==='/api/tracking/ai-labor/daily/review/save')return Promise.resolve({...clone(reviewView),revision:2,reviews:{one:clone(args.review)}});
    if(url==='/api/tracking/ai-labor/direction/view')return new Promise(resolve=>resolveDirection=resolve);
    throw Error('Unexpected API route '+url);
  }});
  f.select('support_share');f.nodes.set('dialog',{open:true});f.nodes.set('tracking-daily-review',{});f.nodes.set('tracking-daily-review-form',{});
  f.c.modal=(title,html)=>{f.nodes.set('tracking-daily-review',{});f.nodes.get('dialog').open=true;f.c.membershipModal={title,html}};
  f.c.memberView=reviewView;
  f.run("Object.assign(trackingDailyReview,{serial:1,scopeSerial:1,runId:memberView.run_id,selected:'one',view:memberView,document:{id:'one',body:'AI替代任务。',body_hash:'d'.repeat(64)},marker:$('tracking-daily-review'),busy:false,error:null,message:null});trackingDailyGetDraft(trackingDailyReview.document,memberView.reviews.one);trackingDailyDraft().reason='提交时的归属理由';trackingDailyDraft().dirty=true;trackingDailyDraft().version=1;aiLaborDirectionEditor.drafts.set('retained/one',{dirty:true,reason:'方向手写草稿'})");
  const pending=f.run('trackingSaveDailyReview()');await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.run('aiLaborDirectionState.view'),null);assert.equal(metricDots(f.html()).length,0);assert.deepEqual(f.calls.map(call=>call.url),['/api/tracking/ai-labor/daily/review/save','/api/tracking/ai-labor/direction/view']);
  f.run("trackingDailyDraft().reason='保存后继续写的归属草稿';trackingDailyDraft().dirty=true;trackingDailyDraft().version++");
  resolveDirection({watch_id:WATCH,measurement:{version:'new-basis'},series:{point_count:0,points:[],gaps:[]},runs:[],supplements:[]});await pending;
  assert.equal(f.run('trackingDailyReview.view.revision'),2);assert.equal(f.run('trackingDailyDraft().reason'),'保存后继续写的归属草稿');assert.equal(f.run('trackingDailyDraft().dirty'),true);assert.match(f.c.membershipModal.html,/保存后继续写的归属草稿/);assert.equal(f.run("aiLaborDirectionEditor.drafts.get('retained/one').reason"),'方向手写草稿');assert.equal(f.run('aiLaborDirectionState.view.measurement.version'),'new-basis');assert.equal(f.calls.filter(call=>/\/(start|release)$/.test(call.url)).length,0);
});
