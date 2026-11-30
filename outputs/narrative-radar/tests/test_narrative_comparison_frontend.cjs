const fs=require('node:fs'),vm=require('node:vm'),test=require('node:test'),assert=require('node:assert/strict');
const source=fs.readFileSync(require('node:path').join(__dirname,'../frontend/narrative-comparison.js'),'utf8');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function data(){return {watch_id:'one',watch_title:'测试',definition_revision:1,scope:null,window:null,token:'token',platforms:[{platform:'news',label:'新闻',saved_records:1,window_records:1,unique_bodies:1,reviewed_bodies:0,pending_bodies:1,known_authors:0,author_identity_missing_records:1,incomplete_bodies:1,counts:{support:0,oppose:0,report:0,mixed:0,undetermined:0},support_share:null,directional_denominator:0,share_blockers:['正文待核'],unknown_time_records:1,outside_window_records:0,not_available_in_window:0,last_saved_at:null,units:[{title:'<img onerror=alert(1)>',label:null,evidence_ids:['e1'],source_records:1,reviews:[]}]}],divergence:null,evidence:[{id:'e1',body_hash:'hash'}],history:[]};}
function fixture(api=async()=>data()){
  const events={},nodes=new Map(),context=vm.createContext({console,Date,JSON,Set,Map,Array,page:'tracking',trackingDesk:{id:'one',serial:1,tab:'overview'},esc,api,$:id=>nodes.get(id),render(){},notice(){},modal(){},guarded:fn=>fn,document:{addEventListener:(name,fn)=>{(events[name]??=[]).push(fn)}}});
  vm.runInContext(source,context);context.value=data();vm.runInContext("comparisonDesk.id='one';comparisonDesk.view=value",context);
  return {context,nodes,events,run:code=>vm.runInContext(code,context)};
}
test('source counts pending labels and scope limits stay visible',()=>{
  const f=fixture(),html=f.run("comparisonRender({watch:{id:'one'}})");
  assert.match(html,/当前已存样本/);assert.match(html,/待复核 1/);assert.match(html,/方向明确文本支持份额：<strong>—/);assert.match(html,/渠道实时状态未检测/);assert.match(html,/&lt;img onerror=alert\(1\)&gt;/);assert.doesNotMatch(html,/<img onerror/);assert.match(html,/核对主张立场/);
});
test('historical snapshot is read only and retains timestamp',()=>{
  const f=fixture();f.run("comparisonDesk.historical={...value,id:'snap',recorded_at:'2026-10-21T12:00:00+08:00'}");
  const html=f.run("comparisonRender({watch:{id:'one'}})");assert.match(html,/历史冻结快照/);assert.match(html,/data-comparison-save disabled/);assert.doesNotMatch(html,/data-comparison-review=/);assert.match(html,/data-comparison-read=/);assert.match(html,/返回当前样本/);
});
test('partial scope and unpaired dates are rejected before requests',()=>{
  const f=fixture();f.run("comparisonProfile('one').target='行业'");assert.throws(()=>f.run("comparisonArgs('one')"),/完整填写/);f.run("Object.assign(comparisonProfile('one'),{target:'行业',variable:'盈利',condition:'无附加条件',horizon:'未来一年',start:'2026-10-01'})");assert.throws(()=>f.run("comparisonArgs('one')"),/同时填写/);f.run("comparisonProfile('one').end='2026-10-22'");const args=f.run("comparisonArgs('one')");assert.equal(args.window.end,'2026-10-22T00:00:00+08:00');
});
test('late result cannot replace a different selected narrative',async()=>{
  let release;const f=fixture(()=>new Promise(r=>release=r));const pending=f.run("loadNarrativeComparison('one',1)");f.run("trackingDesk.id='two';trackingDesk.serial=2;comparisonDesk.id='two';comparisonDesk.serial++");release(data());await pending;assert.equal(f.run('comparisonDesk.id'),'two');assert.equal(f.run('comparisonDesk.view'),null);
});
test('older same narrative request cannot replace newer result',async()=>{
  const releases=[];const f=fixture(()=>new Promise(r=>releases.push(r)));const first=f.run("loadNarrativeComparison('one',1)"),second=f.run("loadNarrativeComparison('one',1)");releases[1]({...data(),token:'new'});await second;releases[0]({...data(),token:'old'});await first;assert.equal(f.run('comparisonDesk.view.token'),'new');
});
test('wrong identity and network errors are displayed without zero filling',async()=>{
  const f=fixture(async()=>({...data(),watch_id:'wrong'}));await f.run("loadNarrativeComparison('one',1)");assert.match(f.run('comparisonDesk.error'),/不匹配/);assert.equal(f.run('comparisonDesk.view'),null);assert.match(f.run("comparisonRender({watch:{id:'one'}})"),/不匹配/);
});

test('original reader carries the exact current evidence instead of previous context',async()=>{
  const f=fixture(async()=>({watch_id:'one',document:{id:'e1',body_hash:'hash',platform:'news',body:'正文'}}));
  f.nodes.set('dialog',{open:true});f.nodes.set('comparison-reader-loading',{});
  f.context.presentNarrativeTrackingDocument=doc=>{f.context.presented=doc};
  f.run("comparisonDesk.view.scan_id='scan-exact';globalThis.narrativeTrackingReader={id:'old'}");
  await f.run("comparisonRead('e1')");
  assert.equal(f.run('narrativeTrackingReader.id'),'e1');
  assert.equal(f.run('narrativeTrackingReader.selection.scan_id'),'scan-exact');
});

test('scope comparison ignores JSON key order and review starts undetermined',async()=>{
  const f=fixture(async()=>({watch_id:'one',document:{id:'e1',body_hash:'hash',platform:'news',body:'正文'}}));
  f.nodes.set('dialog',{open:true});f.nodes.set('comparison-reader-loading',{});
  f.nodes.set('comparison-review-form',{querySelector:()=>({disabled:false}),querySelectorAll:()=>[]});
  f.context.modal=(title,html)=>{f.context.modalHTML=html};
  f.run("Object.assign(comparisonProfile('one'),{target:'对象',variable:'变量',condition:'条件',horizon:'期限'});comparisonDesk.view.scope={horizon:'期限',condition:'条件',variable:'变量',target:'对象'}");
  await f.run("comparisonRead('e1',true)");
  assert.match(f.context.modalHTML,/<option value="undetermined" selected>/);
  assert.equal(typeof f.nodes.get('comparison-review-form').onsubmit,'function');
});

test('review modes only reuse an original with the same watch, scan, evidence and body version',async()=>{
  let reads=0;
  const f=fixture(async(url,args)=>{
    reads++;
    return {watch_id:args.id,scan_id:args.scan_id,document:{id:args.evidence_id,body_hash:'body-hash',body:'😀可定位原文'}};
  });
  f.context.originalSource={watchId:'one',scanId:'scan-one',evidenceId:'e1',bodyHash:'body-hash'};
  const first=await f.run('readStanceOriginal(originalSource)');
  f.context.original=first;
  assert.equal(await f.run('readStanceOriginal({...originalSource},original)'),first);
  assert.equal(reads,1);
  const next=await f.run("readStanceOriginal({...originalSource,scanId:'scan-two'},original)");
  assert.notEqual(next,first);
  assert.equal(reads,2);
  await assert.rejects(f.run("readStanceOriginal({...originalSource,bodyHash:'changed'},original)"),/原文身份或版本/);
  assert.equal(f.run("stanceQuoteSpan(original.doc.body,'可定位原文').start"),1);
  assert.throws(()=>f.run("stanceQuoteSpan('甲甲甲','甲甲')"),/唯一出现/);
});

test('a changed date window must be applied before switching into comparison stance review',()=>{
  const f=fixture();
  f.run("Object.assign(comparisonProfile('one'),{target:'对象',variable:'变量',condition:'条件',horizon:'期限',start:'2026-10-01',end:'2026-10-02'});comparisonDesk.view.scope={target:'对象',variable:'变量',condition:'条件',horizon:'期限'}");
  assert.throws(()=>f.run("comparisonStanceScope('one',comparisonDesk.view)"),/比较设定已编辑/);
  f.run("comparisonDesk.view.window={start:'2026-09-30T16:00:00+00:00',end:'2026-10-01T16:00:00+00:00'}");
  assert.equal(f.run("comparisonStanceScope('one',comparisonDesk.view).window.end"),'2026-10-02T00:00:00+08:00');
});
