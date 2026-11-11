'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/radar.js'),'utf8');
const start=source.indexOf("$('dialog-close').onclick");
const end=source.indexOf("window.addEventListener('hashchange'",start);
assert.ok(start>0&&end>start);
test('initial data loading waits for deferred page modules even with immediate local APIs',async()=>{
 const events=[],nodes={'dialog-close':{},reload:{},dialog:{close(){}}};let loads=0,moduleReady=false;
 const context=vm.createContext({$:id=>nodes[id],page:null,marketRecord:null,storySelection:null,
  routeFromHash:()=>({page:'subscriptions',record:null,story:null}),
  guarded:fn=>(...args)=>fn(...args),
  refresh:async()=>{assert.equal(moduleReady,true);loads++},
  document:{addEventListener:(name,fn,options)=>events.push({name,fn,options})}});
 vm.runInContext(source.slice(start,end),context);
 assert.equal(loads,0);assert.equal(context.page,'subscriptions');
 const ready=events.find(x=>x.name==='DOMContentLoaded');assert.ok(ready);assert.equal(ready.options.once,true);
 moduleReady=true;await ready.fn();assert.equal(loads,1);
});

for(const [file,marker,call,expected] of [
 ['etf-monitor.js','// Initial reads can render the shared workspace;','initETF','etf'],
 ['etf-library.js',"document.addEventListener('DOMContentLoaded',guarded(async()=>{try{await loadSeedList();",'loadSeedList','seed'],
 ['collection-list.js',"document.addEventListener('DOMContentLoaded',guarded(()=>loadCollectionList()),{once:true});",'loadCollectionList','collection'],
])test(`${file} does not start a render-capable read until every deferred module has loaded`,async()=>{
 const text=fs.readFileSync(path.join(__dirname,'../frontend',file),'utf8');
 const begin=text.indexOf(marker);assert(begin>=0);
 const line=text.slice(begin).split('\n').filter(value=>value.includes("document.addEventListener('DOMContentLoaded'"))[0];
 const events=[],calls=[];let moduleReady=false;
 const context=vm.createContext({page:'overview',guarded:fn=>fn,
  document:{addEventListener:(name,fn,options)=>events.push({name,fn,options})},
  initETF:async()=>{assert.equal(moduleReady,true);calls.push('etf')},
  loadSeedList:async()=>{assert.equal(moduleReady,true);calls.push('seed')},
  loadSeedLibrary:async()=>{throw Error('not selected')},scheduleSeedStatus(){},render(){},
  loadCollectionList:async()=>{assert.equal(moduleReady,true);calls.push('collection')},
 });
 vm.runInContext(line,context);assert.deepEqual(calls,[]);
 const ready=events.find(value=>value.name==='DOMContentLoaded');assert(ready);assert.equal(ready.options.once,true);
 moduleReady=true;await ready.fn();assert.deepEqual(calls,[expected]);
});
