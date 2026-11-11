const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
function setup(){
  const handlers={},calls=[];
  const context={document:{addEventListener:(name,fn)=>handlers[name]=fn},Map,JSON,crypto:{randomUUID:()=> 'uuid-000000000001'},
    page:'tracking',trackingDesk:{id:'topic-one'},trackingWatch:()=>({id:'topic-one',kind:'topic',revision:1}),
    render:()=>{},loadNarrativeTracking:async()=>{},esc:x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
    api:async(path,args)=>{calls.push([path,args]);return path.endsWith('/history')?{runs:[],enabled:true}:path.endsWith('/scan')?{evidence_count:2}:{run:{id:'public-one',plan:{provider:'reddit'},documents:[],markets:[],failures:[],document_count:2,market_count:0,status:'completed'}};}};
  vm.createContext(context);vm.runInContext(fs.readFileSync('frontend/public-sources.js','utf8'),context);
  return {context,handlers,calls};
}
test('render does not collect; only personal topics have controls',()=>{
  const {context,calls}=setup();
  assert.equal(context.publicSourcesPanel({watch:{id:'registered',kind:'registered'}}),'');
  assert.match(context.publicSourcesPanel({watch:{id:'topic-one',kind:'topic'}}),/采集并匹配/);
  assert.equal(calls.length,0);
});
test('untrusted source titles, bodies and failures are escaped',()=>{
  const {context}=setup(),s=context.publicSourceState('topic-one');s.document={title:'<img>',body:'<script>alert(1)</script>'};s.error='<bad>';
  const html=context.publicSourcesPanel({watch:{id:'topic-one',kind:'topic'}});
  assert.ok(!html.includes('<script>'));assert.ok(!html.includes('<img>'));assert.match(html,/&lt;script>/);
});
test('click creates bounded request then saves a matching scan',async()=>{
  const {handlers,calls,context}=setup();
  const button={hasAttribute:x=>x==='data-public-source-collect'};
  await handlers.click({target:{closest:()=>button}});
  assert.deepEqual(calls.map(c=>c[0]),['/api/tracking/public-sources/collect','/api/tracking/public-sources/history','/api/tracking/scan']);
  assert.equal(calls[0][1].id,'topic-one');assert.equal(calls[0][1].provider,'reddit');
  assert.equal(context.publicSourceState('topic-one').busy,false);
});
test('uncertain network outcome keeps idempotency key for manual retry',async()=>{
  const {handlers,context}=setup();context.api=async()=>{throw Error('断开')};
  const button={hasAttribute:x=>x==='data-public-source-collect'};
  await handlers.click({target:{closest:()=>button}});const first=context.publicSourceState('topic-one').request.id;
  await handlers.click({target:{closest:()=>button}});assert.equal(context.publicSourceState('topic-one').request.id,first);
});
test('market-only receipt never initiates a text scan',async()=>{
  const {handlers,context,calls}=setup();
  context.api=async path=>{calls.push(path);return path.endsWith('/history')?{runs:[]}:{run:{document_count:0,market_count:2,failures:[]}}};
  await handlers.click({target:{closest:()=>({hasAttribute:x=>x==='data-public-source-collect'})}});
  assert.ok(!calls.includes('/api/tracking/scan'));
});
test('reuse button only syncs saved material and scans; never collects',async()=>{
  const {handlers,context,calls}=setup();
  context.api=async path=>{calls.push(path);return path.endsWith('/sync')?{material_versions:4,observations:6,remaining_batches:0,errors:[]}:{evidence_count:2};};
  await handlers.click({target:{closest:()=>({hasAttribute:x=>x==='data-public-source-shared'})}});
  assert.deepEqual(calls,['/api/news-materials/sync','/api/tracking/scan']);
  assert.match(context.publicSourcesPanel({watch:{id:'topic-one',kind:'topic'}}),/4 个原文版本/);
});
