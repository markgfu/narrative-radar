// Local, read-only acceptance against the actual released v1 payloads.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const artifact=path.join(__dirname,'../artifacts/research-20261015-ai-work-retrospective-v01');
const groups=['all','history-1','history-2','history-3','history-4'];
const expected=[0,1,3,6,0];
const available=groups.every(group=>fs.existsSync(path.join(artifact,'live_history_'+group+'.json')));
const localTest=(name,fn)=>test(name,{skip:!available},fn);
const read=name=>JSON.parse(fs.readFileSync(path.join(artifact,name),'utf8').replace(/^\uFEFF/,''));
const clone=value=>JSON.parse(JSON.stringify(value));
// Reuse the frozen browser fixture without running its synthetic test cases.
const fixtureSource=fs.readFileSync(path.join(__dirname,'test_ai_labor_history_frontend.cjs'),'utf8');
const fixtureEnd=fixtureSource.indexOf("\ntest('formal tracking remains");
assert.ok(fixtureEnd>0,'frozen browser fixture entry point exists');
const {fixture,dots,metricPath}=new Function('require','__dirname',fixtureSource.slice(0,fixtureEnd)+'\nreturn {fixture,dots,metricPath};')(require,__dirname);
async function actual(group='all',{mutate,documentPayload}={}){
  const view=read('live_history_'+group+'.json');if(mutate)mutate(view);
  const f=fixture({apiImpl:(url,args)=>{if(url.endsWith('/history/view'))return clone(view);if(url.endsWith('/history/document')&&documentPayload)return clone(documentPayload);throw Error('Unexpected local read '+url)}});
  f.c.actualGroup=group;f.run('aiLaborHistoryState.view=null;aiLaborHistoryState.group=actualGroup');
  await f.run("setAILaborHistoryMode('retrospective')");return f;
}

for(const [index,group] of groups.entries())localTest('released '+group+' passes actual dataset/point guards with '+expected[index]+' historical points and four saved ETF closes',async()=>{
  const f=await actual(group),data=f.data(),source=read('live_history_'+group+'.json');
  assert.equal(f.run('aiLaborHistoryState.error'),null);assert.equal(f.run('aiLaborHistoryDatasetValid(aiLaborHistoryReady())'),true);
  assert.equal(source.series.point_count,expected[index]);assert.equal(data.metricPoints.length,expected[index]);assert.equal(dots(f.draw()).length,expected[index]);assert.equal(data.points.length,4);assert.equal(data.metricRejectedPoints,0);
  assert.equal(data.a.dataset_id,source.dataset.id);assert.equal(data.a.history_view.dataset.sampling_group_id,group);assert.ok(data.a.metrics.every(metric=>metric.id.startsWith('ai_labor_history_')));
  assert.equal(data.start,Date.parse('2026-10-08T00:00:00+08:00'));assert.equal(data.end,Date.parse('2026-10-14T23:59:59.999+08:00'));
  assert.ok(data.metricPoints.every(point=>point.at===point.chart_at&&point.at!==point.feature_available_at));assert.ok(data.events.every(event=>event.kind==='source_publication'&&source.documents.some(document=>document.id===event.evidence_id)));
  assert.equal(f.calls.length,1);assert.equal(f.calls[0].url,'/api/tracking/ai-labor/history/view');assert.equal(f.calls[0].args.group,group);
  if(!expected[index])assert.equal(metricPath(f.html()),'');
});

localTest('six actual recruitment dates form two three-point segments around the missing October 11 day',async()=>{
  const f=await actual('history-3'),data=f.data(),curve=metricPath(f.draw());
  assert.deepEqual(data.metricPoints.map(point=>point.period_date),['2026-10-08','2026-10-09','2026-10-10','2026-10-12','2026-10-13','2026-10-14']);
  assert.equal((curve.match(/M/g)||[]).length,2);assert.equal((curve.match(/L/g)||[]).length,4);assert.equal(new Set(dots(f.html()).map(point=>point.x)).size,6);
  assert.match(f.run('renderAILaborHistory()'),/2026-10-11/);assert.match(f.run('renderAILaborHistory()'),/暂无日级观察/);
  const jobs=await actual('history-2');assert.equal((metricPath(jobs.draw()).match(/M/g)||[]).length,2);assert.equal((metricPath(jobs.html()).match(/L/g)||[]).length,1);
});

localTest('actual T=0 days have a measured zero discussion share and no fabricated six-direction values or connecting paths',async()=>{
  const f=await actual('history-3'),data=f.data();assert.equal(data.metricPoints.filter(point=>point.counts.target_T===0).length,3);
  for(const key of ['support_share','reject_share','mixed_share','reported_share','unclear_share','conditional_share']){
    f.select(key);const points=f.data().metricPoints;assert.equal(points.length,3);assert.ok(points.every(point=>point.counts.target_T>0));assert.equal((metricPath(f.html()).match(/L/g)||[]).length,0);
  }
  const ai=await actual('history-1');assert.equal(ai.data().metricPoints[0].value,0);for(const key of ['support_share','reject_share','mixed_share','reported_share','unclear_share','conditional_share'])assert.equal(dots(ai.select(key)).length,0);
});

localTest('actual released samples reject tampered group, document, ratio and coverage identities',async()=>{
  for(const mutate of [view=>{view.series.points[0].sampling_group_id='history-2'},view=>{view.series.points[0].evidence_ids[0]='old-baseline'},view=>{view.series.points[0].ratios.discussion_share=.99},view=>{view.series.points[0].coverage.membership_complete=false}]){
    const f=await actual('history-3',{mutate});assert.equal(f.data().metricPoints.length,5);assert.equal(dots(f.draw()).length,5);
  }
  const mismatch=await actual('history-3',{mutate:view=>{view.dataset.sampling_group_id='history-2'}});assert.equal(mismatch.run('aiLaborHistoryState.view'),null);assert.equal(dots(mismatch.draw()).length,0);assert.match(mismatch.run('aiLaborHistoryState.error'),/采样组/);
});

localTest('actual history remains excluded from prospective validators and the formal workspace retains zero released daily points',async()=>{
  const f=await actual('history-3');for(const point of f.data().metricPoints){f.c.actualPoint=point;assert.equal(f.run('aiLaborDirectionPointValid(actualPoint)'),false);assert.equal(f.run('alignedValidDailyPoint(actualPoint)'),false)}
  await f.run("setAILaborHistoryMode('prospective')");assert.equal(f.data().a.series_mode,'prospective');assert.equal(f.data().metricPoints.length,0);assert.equal(f.data().a.metrics.some(metric=>metric.id.startsWith('ai_labor_history_')),false);assert.equal(dots(f.draw()).length,0);
});

localTest('actual complete and missing-body originals retain dataset identity, exact citation checks and unknown edit times',async()=>{
  for(const id of ['202610143895764556','202610113892099847']){
    const payload=read('live_history_document_'+id+'.json'),f=await actual('all',{documentPayload:payload});f.c.actualDocumentId=payload.document.id;await f.run('openAILaborHistoryDocument(actualDocumentId)');
    const html=f.modals.at(-1).html;assert.match(html,/事后重建/);assert.match(html,/编辑 未知/);assert.match(html,/全部已保存正文/);assert.doesNotMatch(html,/数据集或正文版本不匹配|引用与已保存正文位置/);
    if(payload.document.body)assert.match(html,/Unicode位置/);else assert.match(html,/正文缺失，保留缺口/);
    assert.equal(f.calls.at(-1).url,'/api/tracking/ai-labor/history/document');assert.equal(f.calls.at(-1).args.group,'all');
  }
});

localTest('actual N=1–5 and T=0–3 remain in the recruitment curve data',async()=>{
  const f=await actual('history-3'),html=f.draw();const samples=f.data().metricPoints.map(point=>point.counts);assert.deepEqual([Math.min(...samples.map(p=>p.domain_N)),Math.max(...samples.map(p=>p.domain_N))],[1,5]);assert.deepEqual([Math.min(...samples.map(p=>p.target_T)),Math.max(...samples.map(p=>p.target_T))],[0,3]);assert.doesNotMatch(html,/领域分母 N=|目标讨论 T=|固定配额的小样本/);
  assert.match(f.run('renderAILaborHistory()'),/每日样本/);
});
