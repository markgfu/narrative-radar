const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../frontend/radar.js'),'utf8');
const helpers=source.slice(source.indexOf('const workspaceLoad='),source.indexOf('function candidateList('));
const refresh=source.slice(source.indexOf('async function refresh(){'),source.indexOf('function bindForms(){'));
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const product={sources:[],inventory:{captured_text_versions:7}};
const catalogue={scope:{dataset_id:'scope-one'},candidates:[],records:[],revision:1};
function fixture(handlers={}){
 const calls=[],renders=[],routes=[],errors=[],events=[],timers=new Map(),nodes=new Map();let timerId=0;
 const node=id=>{if(!nodes.has(id))nodes.set(id,{innerHTML:'',hidden:true});return nodes.get(id)};
 const defaults={'/api/product/state':product,'/api/catalog/summary':catalogue,'/api/subscriptions':{sources:[]},'/api/headlines/list':{items:[]}};
 const context=vm.createContext({page:'etfs',state:null,catalogue:null,feeds:[],homeFeed:null,AbortController,Event,
  $:node,esc:s=>String(s??'').replace(/[<>&"]/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;'}[c])),
  document:{addEventListener(){}},window:{dispatchEvent:e=>events.push(e.type)},
  setTimeout(fn,ms){const id=++timerId;timers.set(id,{fn,ms});return id},clearTimeout:id=>timers.delete(id),
  guarded:fn=>async(...args)=>{try{return await fn(...args)}catch(e){errors.push(e.message)}},
  api(url,args,request){calls.push({url,args,signal:request?.signal});return handlers[url]?handlers[url](args,request):Promise.resolve(defaults[url])},
  render(){renders.push({page:context.page,state:context.state,catalogue:context.catalogue})},
  routeFromHash:()=>({page:context.page}),loadWorkspaceRoute:async route=>routes.push(route),loadNotes:async()=>events.push('notes'),
  renderHeadlineHero:()=>'<b>loaded headline</b>',renderSubscriptionUpdates:()=>'<b>loaded updates</b>',updateSubscriptionLibrary:()=>events.push('sources-projected')
 });
 vm.runInContext(helpers+'\n'+refresh,context);
 const run=s=>vm.runInContext(s,context);
 return {context,run,node,calls,renders,routes,events,errors,timers};
}
test('failed subscriptions and a pending headline do not block initial ETF render or route',async()=>{
 const head=deferred();const f=fixture({'/api/subscriptions':()=>Promise.reject(Error('unavailable')),'/api/headlines/list':()=>head.promise});
 const pending=f.run('refresh()');await flush();
 assert.ok(f.renders.length>0);assert.equal(f.routes.length,1);assert.equal(f.routes[0].page,'etfs');assert.ok(f.context.state);
 assert.match(f.node('workspace-load-status').innerHTML,/订阅信源暂未读出/);
 assert.equal(f.run('workspaceLoad.headlines.loading'),true);
 head.resolve({items:[]});await pending;
});
test('missing product and catalogue still allow an independent knowledge workspace',async()=>{
 const f=fixture({'/api/product/state':()=>Promise.reject(Error('bad product')),'/api/catalog/summary':()=>Promise.reject(Error('bad catalogue'))});
 f.context.page='knowledge';await f.run('refresh()');
 assert.equal(f.routes[0].page,'knowledge');assert.ok(f.renders.length);assert.equal(f.context.state,null);assert.equal(f.context.catalogue,null);
 assert.equal(f.run('workspaceBootstrapDependency()'),null);
 f.context.page='sources';assert.equal(f.run('workspaceBootstrapDependency()'),'product');
 assert.match(f.run('workspaceLoadPlaceholder("product")'),/重试读取/);
});
test('a catalogue-dependent route loads when its own data arrives without waiting for headlines',async()=>{
 const cat=deferred(),head=deferred(),f=fixture({'/api/catalog/summary':()=>cat.promise,'/api/headlines/list':()=>head.promise});
 f.context.page='story';const pending=f.run('refresh()');await flush();assert.equal(f.routes.length,0);
 cat.resolve(catalogue);await flush();assert.equal(f.routes.length,1);assert.equal(f.routes[0].page,'story');
 head.resolve({items:[]});await pending;
});
test('a late personal read only projects its region without rerendering another workspace',async()=>{
 const head=deferred(),f=fixture({'/api/headlines/list':()=>head.promise});
 const pending=f.run('refresh()');await flush();f.context.page='knowledge';const renders=f.renders.length;
 head.resolve({items:[{id:'new-head'}]});await pending;assert.equal(f.renders.length,renders);assert.equal(f.context.page,'knowledge');
});
test('local retry reads one part and retains previously loaded data after failure',async()=>{
 let fail=false;const f=fixture({'/api/subscriptions':()=>fail?Promise.reject(Error('failed')):Promise.resolve({sources:[{source_id:'saved-source'}]})});
 await f.run('refresh()');const oldCalls=f.calls.length;fail=true;await f.run('loadWorkspacePart("feeds")');
 assert.equal(f.calls.length,oldCalls+1);assert.equal(f.calls.at(-1).url,'/api/subscriptions');
 assert.equal(f.context.feeds[0].source_id,'saved-source');assert.match(f.node('workspace-load-status').innerHTML,/保留上次读取结果/);
});
test('read timeout aborts the actual request and becomes retryable without any model retry',async()=>{
 const f=fixture({'/api/subscriptions':(_args,request)=>new Promise((_resolve,reject)=>request.signal.addEventListener('abort',()=>{const e=Error('aborted');e.name='AbortError';reject(e)}))});
 const pending=f.run('loadWorkspacePart("feeds")');const timer=[...f.timers.values()][0];assert.equal(timer.ms,15000);timer.fn();await pending;
 assert.equal(f.calls[0].signal.aborted,true);assert.equal(f.run('workspaceLoad.feeds.loading'),false);assert.equal(f.run('workspaceLoad.feeds.error'),'读取超时');
 assert.equal(f.calls.length,1);assert.equal(f.timers.size,0);
});
test('duplicate refresh joins the existing reads rather than issuing concurrent same-part reads',async()=>{
 const head=deferred(),f=fixture({'/api/headlines/list':()=>head.promise});
 const a=f.run('loadWorkspacePart("headlines")'),b=f.run('loadWorkspacePart("headlines")');await b;
 assert.equal(f.calls.length,1);head.resolve({items:[]});await a;
});
test('invalid data is a visible partial failure instead of a successful empty projection',async()=>{
 const f=fixture({'/api/subscriptions':()=>Promise.resolve({items:[]})});await f.run('refresh()');
 assert.equal(f.run('workspaceLoad.feeds.loaded'),undefined);assert.match(f.run('workspaceLoad.feeds.error'),/格式异常/);assert.equal(f.context.feeds.length,0);
});
test('unloaded headlines do not announce a successful zero-update count',()=>{
 const code=fs.readFileSync(path.join(__dirname,'../frontend/headlines.js'),'utf8');
 const begin=code.indexOf('function renderHeadlineHero(){'),end=code.indexOf('async function loadStory(');
 const f=fixture();vm.runInContext(code.slice(0,begin),f.context);
 const hero=code.slice(begin,code.indexOf('function renderSubscriptionUpdates()',begin));
 const update=code.slice(code.indexOf('function renderSubscriptionUpdates()',begin),code.indexOf('async function loadStory(',begin));
 vm.runInContext(hero+'\n'+update,f.context);f.run('workspaceLoad.headlines.loading=true');
 const html=f.run('renderHeadlineHero()');assert.match(html,/正在读取叙事头条/);assert.doesNotMatch(html,/全部.*0/);assert.equal(f.run('renderSubscriptionUpdates()'),'');
});
