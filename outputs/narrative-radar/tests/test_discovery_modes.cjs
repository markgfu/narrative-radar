'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../frontend/workspace-pages.js'),'utf8');
function fixture(saved){
 const nodes=new Map(),store=new Map(saved?[['narrative-radar.discovery.mode',saved]]:[]),events=[],listeners=new Map(),requests=[];
 const classes=()=>({values:new Set(),toggle(key,on){on?this.values.add(key):this.values.delete(key)}});
 function node(id){return {id,dataset:{},scrollTop:0,scrollLeft:0,classList:classes(),attrs:{},style:{setProperty(k,v){this[k]=v}},setAttribute(k,v){this.attrs[k]=v},getAttribute(k){return this.attrs[k]},focus(){this.focused=true}}}
 const rss=node('subscription-reading');rss.dataset.readerKey='a/v1';rss.scrollTop=342;
 const list=node('episodes');list.scrollTop=115;
 const news=node('news-reading');news.dataset.positionKey='159995/edition-a/story-one';news.scrollTop=51;
 const panes={etf:node('discovery-mode-etf'),sources:node('discovery-mode-sources')};
 for(const [mode,panel] of Object.entries(panes)){
  const children=mode==='sources'?[rss,list]:[news];panel.querySelectorAll=()=>children;panel.contains=n=>children.includes(n)||n===rangeNode;
  panel.querySelector=()=>({getBoundingClientRect:()=>({top:310})});nodes.set(panel.id,panel);
  const tab=node('discovery-tab-'+mode);nodes.set(tab.id,tab);
 }
 const sourceOnly=node('source-only');sourceOnly.dataset.discoveryOnly='sources';
 const root=node('workspace-discovery');root.querySelectorAll=()=>[sourceOnly];root.querySelector=()=>null;nodes.set(root.id,root);
 const rangeNode={},range={collapsed:false,commonAncestorContainer:rangeNode,cloneRange(){return this}};
 const selection={rangeCount:1,text:'原文选段',getRangeAt:()=>range,toString(){return this.text},removeAllRanges(){this.text='';this.removed=(this.removed||0)+1},addRange(value){this.added=value;this.text='原文选段'}};
 const document={activeElement:{matches:()=>false},getElementById:id=>nodes.get(id)||null,querySelector:()=>null,dispatchEvent:e=>events.push(e),addEventListener(type,fn){const rows=listeners.get(type)||[];rows.push(fn);listeners.set(type,rows)}};
 const context=vm.createContext({document,window:{innerHeight:900,getSelection:()=>selection,addEventListener(){}},localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v)},CustomEvent:class{constructor(type,args){this.type=type;this.detail=args.detail}},Map,Set,JSON,Date,Number,String,esc:v=>String(v??''),guarded:f=>f,page:'subscriptions',sourceDesk:{id:'source-a'},api:async(...args)=>requests.push(args),render(){throw Error('mode changes must not rerender the application')}});
 vm.runInContext(script,context,{filename:'workspace-pages.js'});
 return {context,run:s=>vm.runInContext(s,context),nodes,panes,root,rss,list,news,selection,range,store,events,requests,listeners};
}
test('new discovery defaults to ETF, remembers a valid prior mode and rejects corrupt storage',()=>{
 assert.equal(fixture().run('discoveryActiveMode()'),'etf');assert.equal(fixture('sources').run('discoveryActiveMode()'),'sources');assert.equal(fixture('other').run('discoveryActiveMode()'),'etf');
 const f=fixture();f.context.localStorage.getItem=()=>{throw Error('blocked')};f.context.localStorage.setItem=()=>{throw Error('blocked')};assert.equal(f.run('discoveryActiveMode()'),'etf');assert.equal(f.run("discoverySetMode('sources')"),true);
});
test('tabs reveal mounted panes without replacing readers, fetching content or invoking a model',()=>{
 const f=fixture(),before=f.rss;Object.defineProperty(f.rss,'innerHTML',{set(){throw Error('reader was replaced')}});
 f.run("discoverySetMode('sources')");assert.equal(f.panes.sources.hidden,false);assert.equal(f.panes.etf.hidden,true);assert.equal(f.panes.etf.inert,true);assert.equal(f.nodes.get('discovery-tab-sources').attrs['aria-selected'],'true');
 f.run("discoverySetMode('etf');discoverySetMode('sources')");assert.equal(f.rss,before);assert.equal(f.rss.scrollTop,342);assert.equal(f.list.scrollTop,115);assert.equal(f.store.get('narrative-radar.discovery.mode'),'sources');assert.equal(f.requests.length,0);assert.equal(f.events.length,3);
 assert.equal(f.root.style['--discovery-available-height'],'566px');
});
test('mobile reading is independent in each mode and opening another article never restores stale scroll',()=>{
 const f=fixture();f.run("discoverySetMode('sources');discoveryOpenReading('sources');discoverySetMode('etf');discoveryOpenReading('etf');discoverySetMode('sources')");
 assert.equal(f.panes.sources.classList.values.has('is-mobile-reading'),true);assert.equal(f.panes.etf.classList.values.has('is-mobile-reading'),true);
 f.rss.dataset.readerKey='b/v2';f.rss.scrollTop=0;f.run("discoveryOpenReading('sources');discoverySetMode('sources')");assert.equal(f.rss.scrollTop,0,'same-mode reveal does not reset article B to A position');
 f.run("discoveryShowList('sources');discoverySetMode('etf')");assert.equal(f.panes.sources.classList.values.has('is-mobile-reading'),false);assert.equal(f.panes.etf.classList.values.has('is-mobile-reading'),true);
});
test('late hidden reader or source identity changes cannot inherit the previous reader position',()=>{
 const f=fixture();f.run("discoverySetMode('sources');discoverySetMode('etf')");f.rss.dataset.readerKey='b/v2';f.rss.scrollTop=0;f.run("discoverySetMode('sources')");assert.equal(f.rss.scrollTop,0);
 f.run("discoverySetMode('etf')");f.context.sourceDesk.id='source-b';f.rss.scrollTop=27;f.run("discoverySetMode('sources')");assert.equal(f.rss.scrollTop,27);
 f.run("discoverySetMode('etf');discoverySetMode('sources')");f.news.dataset.positionKey='510300/edition-b/story-two';f.news.scrollTop=0;f.run("discoverySetMode('etf')");assert.equal(f.news.scrollTop,0);
});
test('RSS selection can return across tabs but never replaces a manual Agent input selection',()=>{
 const f=fixture();f.run("discoverySetMode('sources');discoverySetMode('etf')");f.selection.text='';f.run("discoverySetMode('sources')");assert.equal(f.selection.added,f.range);
 f.run("discoverySetMode('etf')");f.selection.text='';f.selection.added=null;f.context.document.activeElement={matches:()=>true};f.run("discoverySetMode('sources')");assert.equal(f.selection.added,null);
});
test('two-mode markup mounts both scopes, folds tools, and removes the long knowledge callout',()=>{
 const f=fixture();f.context.sectorNewsPanel=()=>'<section id="discovery-sector-news">ETF内容</section>';f.context.renderSubscriptionWorkspace=(before,options)=>{assert.equal(before,'');assert.equal(options.embedded,true);return '<section id="subscription-reading">阅读内容</section>'};
 const html=f.run('renderDiscoveryWorkspace()');assert.equal((html.match(/<h1>/g)||[]).length,1);assert.match(html,/id="discovery-mode-etf"[^>]*role="tabpanel"/);assert.match(html,/id="discovery-mode-sources"[^>]*hidden inert/);assert.match(html,/id="discovery-tab-etf"[^>]*aria-selected="true"/);assert.match(html,/<details class="discovery-more">/);assert.doesNotMatch(html,/workspace-knowledge-link|workspace-context-nav/);assert.equal(f.requests.length,0);
});
