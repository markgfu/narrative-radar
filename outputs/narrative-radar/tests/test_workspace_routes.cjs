const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

// Execute the actual navigation functions without the application bootstrap,
// browser listeners or data clients. No copied implementation is substituted.
const source=fs.readFileSync(path.join(__dirname,'../frontend/radar.js'),'utf8');
const start=source.indexOf('function routeFromHash(){');
const end=source.indexOf("$('dialog-close').onclick",start);
assert.ok(start>=0&&end>start,'actual navigation function block must be present');
const navigationSource=source.slice(start,end);
const clone=value=>JSON.parse(JSON.stringify(value));
const narrative='narrative-0123456789abcdef';
const topic='topic-'+ 'a'.repeat(24);
const study='study-'+ 'b'.repeat(24);
const candidate='candidate-'+ 'c'.repeat(24);
const item='subscription-item-'+ 'd'.repeat(24);
const version='e'.repeat(64);
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}};
const loaderNames=['loadMarket','loadWorkspaceHome','loadStory','loadSubscriptionSource','loadETFResearch','loadPapers','loadSeedLibrary','loadCollectionList','loadNarrativeTracking','loadKnowledgeLibrary','loadNarrativeStudy','loadForecastReplay'];

function fixture({hash='#overview',page='overview',handlers={}}={}){
 const calls=[],events=[],pushes=[];
 const context=vm.createContext({page,selectedRecord:'old-record',marketRecord:'old-market',marketData:{old:true},storySelection:null,sourceDesk:{id:null},location:{hash},
  render(){events.push(['render',context.page])},
  rememberStudyDraft(){events.push(['rememberStudyDraft',context.page])},
  history:{pushState(_state,_title,next){pushes.push(next);context.location.hash=next;events.push(['pushState',next])}}
 });
 for(const name of loaderNames)context[name]=(...args)=>{calls.push({name,args});events.push([name,...args]);return handlers[name]?.(...args)};
 vm.runInContext(navigationSource,context,{filename:'radar.js:navigation'});
 const run=code=>vm.runInContext(code,context);
 return {context,run,calls,events,pushes,
  parse(nextHash){context.location.hash=nextHash;return clone(run('routeFromHash()'))},
  async load(route){context.testRoute=route;return run('loadWorkspaceRoute(testRoute)')},
  async navigate(target){context.testTarget=target;return run('navigateWorkspacePage(testTarget)')}
 };
}

test('legacy registered story links open the unified tracking record without a story reader',async()=>{
 const f=fixture(),route=f.parse('#story/narrative/'+narrative);
 assert.equal(route.page,'tracking');assert.equal(route.tracking,narrative);assert.equal(route.story,null);
 f.context.page=route.page;await f.load(route);
 assert.deepEqual(f.calls,[{name:'loadNarrativeTracking',args:[narrative]}]);
});

test('tracking deep links retain personal topic identity and safely handle encoded or malformed IDs',async()=>{
 const f=fixture(),route=f.parse('#tracking/'+topic);
 assert.equal(route.page,'tracking');assert.equal(route.tracking,topic);
 f.context.page=route.page;await f.load(route);
 assert.deepEqual(f.calls,[{name:'loadNarrativeTracking',args:[topic]}]);
 assert.equal(f.parse('#tracking/'+encodeURIComponent('topic-中文')).tracking,'topic-中文');
 assert.equal(f.parse('#tracking/%E0%A4%A').tracking,null);
 assert.equal(f.parse('#tracking').tracking,null);
});

test('saved study sessions and old watch study paths retain their complete loader argument',async()=>{
 for(const [hash,selected] of [['#study/'+study,study],['#study/watch/'+narrative,'watch/'+narrative],['#study',null]]){
  const f=fixture(),route=f.parse(hash);assert.equal(route.page,'study');assert.equal(route.study,selected);
  f.context.page=route.page;await f.load(route);
  assert.deepEqual(f.calls,[{name:'loadNarrativeStudy',args:[selected]}]);
 }
});

test('home forecast links load the exact saved experiment, narrative and date',async()=>{
 const f=fixture(),date='2026-11-12';
 const route=f.parse('#forecast/'+version+'/'+topic+'/'+date);
 assert.equal(route.page,'forecast');
 f.context.page=route.page;await f.load(route);
 assert.deepEqual(f.calls,[{name:'loadForecastReplay',args:[{id:version,topic,day:date}]}]);
 assert.equal(f.parse('#forecast/'+version+'/bad!/'+date).forecast,undefined);
});

test('RSS detail links keep their item version while pending candidates keep their own reader',async()=>{
 const f=fixture(),route=f.parse('#story/subscription/'+item+'/'+version);
 assert.equal(route.page,'story');assert.deepEqual(route.story,{kind:'subscription',id:item,version_id:version});
 f.context.page=route.page;f.context.storySelection=route.story;await f.load(route);
 assert.deepEqual(f.calls,[{name:'loadStory',args:[]}]);
 assert.equal(f.run("workspacePrimaryPage('story')"),'subscriptions');
 assert.deepEqual(f.parse('#story/candidate/'+candidate).story,{kind:'candidate',id:candidate});
 for(const hash of ['#story/subscription/'+item,'#story/subscription/'+item+'/invalid','#story/narrative/invalid','#unknown'])assert.equal(f.parse(hash).page,'overview');
});

test('established routes and settings belong to the six primary workspaces',()=>{
 const f=fixture();
 const groups={overview:['overview'],subscriptions:['subscriptions','narratives','evidence','sources'],tracking:['tracking','study'],etfs:['etfs','market','methodology','forecast','etf-library'],knowledge:['knowledge'],settings:['settings','collection-list']};
 assert.equal(f.parse('#settings/knowledge/kb-one').page,'settings');
 for(const [primary,routes] of Object.entries(groups))for(const route of routes){
  assert.equal(f.parse('#'+route).page,route,route+' remains routable');
  f.context.testPage=route;assert.equal(f.run('workspacePrimaryPage(testPage)'),primary,route+' primary workspace');
 }
});

test('old linkage bookmarks and ETF comparison links open the same workspace',async()=>{
 for(const hash of ['#linkage','#etfs/research']){
  const f=fixture(),route=f.parse(hash);
  assert.equal(route.page,'etfs');
  f.context.page=route.page;await f.load(route);
  assert.deepEqual(f.calls,[{name:'loadETFResearch',args:[]}]);
 }
});

test('legacy narrative market context retains its selected record',async()=>{
 const f=fixture(),route=f.parse('#market/'+narrative);assert.equal(route.page,'market');assert.equal(route.record,narrative);
 f.context.page=route.page;f.context.marketRecord=route.record;await f.load(route);
 assert.deepEqual(f.calls,[{name:'loadMarket',args:[]}]);assert.equal(f.context.marketRecord,narrative);
});

test('entering the ETF workspace calls only its read loader',async()=>{
 const f=fixture({hash:'#overview'});await f.navigate('etfs');
 assert.equal(f.context.page,'etfs');assert.equal(f.context.selectedRecord,null);
 assert.deepEqual(f.pushes,['#etfs']);assert.deepEqual(f.calls,[{name:'loadETFResearch',args:[]}]);
 assert.deepEqual(f.events,[['pushState','#etfs'],['render','etfs'],['loadETFResearch']]);
});

test('a late successful or failed loader cannot start another page loader after navigation',async()=>{
 for(const fails of [false,true]){
  const pending=deferred();const f=fixture({handlers:{loadWorkspaceHome:()=>pending.promise}});
  const oldNavigation=f.navigate('overview');
  const oldOutcome=oldNavigation.then(()=>null,error=>error);
  await f.navigate('tracking');
  assert.equal(f.context.page,'tracking');assert.deepEqual(f.calls.map(call=>call.name),['loadWorkspaceHome','loadNarrativeTracking']);
  const before=f.events.map(entry=>entry.slice());
  if(fails)pending.reject(new Error('late old-page failure'));else pending.resolve();
  const error=await oldOutcome;assert.equal(Boolean(error),fails);
  assert.equal(f.context.page,'tracking');assert.deepEqual(f.events,before);
  assert.deepEqual(f.calls.map(call=>call.name),['loadWorkspaceHome','loadNarrativeTracking']);
 }
});

test('same-hash navigation does not add history entries and repeated navigation stays stable',async()=>{
 const f=fixture({hash:'#etfs',page:'etfs'});await f.navigate('etfs');await f.navigate('etfs');
 assert.deepEqual(f.pushes,[]);assert.equal(f.context.location.hash,'#etfs');assert.equal(f.context.page,'etfs');
 await f.navigate('knowledge');await f.navigate('knowledge');assert.deepEqual(f.pushes,['#knowledge']);
});

test('leaving a study saves its draft before replacing the page and rendering',async()=>{
 const f=fixture({hash:'#study/'+study,page:'study'});await f.navigate('subscriptions');
 assert.deepEqual(f.events,[['rememberStudyDraft','study'],['pushState','#subscriptions'],['render','subscriptions']]);
 assert.equal(f.context.selectedRecord,null);assert.deepEqual(f.calls,[]);
});

test('subscription navigation reloads only an already selected local source',async()=>{
 const f=fixture({page:'subscriptions'});await f.load({page:'subscriptions'});assert.deepEqual(f.calls,[]);
 f.context.sourceDesk.id='saved-source';await f.load({page:'subscriptions'});
 assert.deepEqual(JSON.parse(JSON.stringify(f.calls)),[{name:'loadSubscriptionSource',args:['saved-source',{keepReader:true}]}]);
});
