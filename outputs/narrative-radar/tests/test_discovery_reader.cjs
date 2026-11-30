'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const script=fs.readFileSync(path.join(__dirname,'../frontend/subscription-library.js'),'utf8');
const css=fs.readFileSync(path.join(__dirname,'../frontend/discovery-reader.css'),'utf8');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const unesc=v=>v.replace(/&#39;|&quot;|&gt;|&lt;|&amp;/g,c=>({'&#39;':"'",'&quot;':'"','&gt;':'>','&lt;':'<','&amp;':'&'}[c]));
function article(id='a',version='v1',body='标题外的正文😀\n第二段，<script>不能执行</script>。'){
 return {entry:{id,version_id:version,feed_kind:'blog',subscription_state:'baseline_history'},sources:[{title:'文章 <一>',source_name:'测试来源',author:'作者甲',url:'https://example.org/article',body,body_kind:'feed_description_or_summary',published_at:'2026-10-15T08:00:00+08:00',captured_at:'2026-10-16T09:00:00+08:00',available_at:'2026-10-16T09:01:00+08:00',edited_at:'2026-10-15T12:00:00+08:00'}]};
}
function fixture(){
 const nodes=new Map(),events=new Map(),stored=new Map(),calls=[];
 const document={addEventListener(name,fn,capture){const rows=events.get(name)||[];rows.push({fn,capture});events.set(name,rows)},getElementById:id=>nodes.get(id)||null,querySelector:selector=>selector==='.discovery-reader-workspace'?nodes.get('workspace'):selector==='[data-discovery-focus]'?nodes.get('focus'):null};
 const window={addEventListener(){},matchMedia:()=>({matches:false}),sessionStorage:{getItem:key=>stored.get(key)||null,setItem:(key,value)=>stored.set(key,value)}};
 const context=vm.createContext({document,window,Date,JSON,Map,Set,Number,String,console,esc,fmt:v=>v||'未知',link:(u,label)=>u?`<a href="${esc(u)}">${esc(label)}</a>`:'无原文链接',headRoute:e=>'#story/'+e.id,feedKind:k=>k==='feed_description_or_summary'?'RSS摘要':'RSS文字 · 完整性未核验',guarded:fn=>fn,$:id=>nodes.get(id)||null,page:'subscriptions',feeds:[],brief:null,personalResearchPanel:()=>'<section id="personal-research">已保留简报</section>',briefHtml:()=>'<p>已存简报</p>',api:async(url,args)=>{calls.push({url,args});return {}}});
 vm.runInContext(script,context,{filename:'subscription-library.js'});
 return {context,nodes,events,stored,calls,run:code=>vm.runInContext(code,context),put:(name,v)=>context[name]=v};
}
function readerNode(detail,top=0){
 const body={textContent:detail.sources[0].body},node={id:'subscription-reading',dataset:{readerKey:JSON.stringify([detail.entry.id,detail.entry.version_id])},scrollTop:top,writes:0,querySelector:selector=>selector==='.subscription-reading-body'?body:null};
 Object.defineProperty(node,'innerHTML',{get(){return this.html||''},set(value){this.html=value;this.writes++;const match=value.match(/<div class="original subscription-reading-body"[^>]*>([\s\S]*?)<\/div>/);body.textContent=match?unesc(match[1]):''}});
 return node;
}
function deferred(){let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}}
test('reader shell keeps a stable two-column surface and uses a closed, reading-only source picker',()=>{
 const f=fixture(),html=f.run('renderSubscriptionWorkspace()');
 assert.match(html,/discovery-reader-toolbar/);assert.match(html,/discovery-reader-workspace/);assert.match(html,/id="subscription-library"/);assert.match(html,/id="subscription-reading"/);
 const dialog=html.match(/<dialog id="subscription-manager"[\s\S]*?<\/dialog>/)[0];assert.match(dialog,/id="subscription-source-rail"/);assert.doesNotMatch(dialog,/id="feed-form"/);assert.match(dialog,/href="#settings\/subscriptions"/);assert.doesNotMatch(dialog,/<dialog[^>]*\sopen[\s>]/);
 assert.ok(html.indexOf('id="subscription-source-rail"')>html.indexOf('<dialog id="subscription-manager"'));
 assert.match(html,/<details class="discovery-brief-tools" >/);assert.match(html,/id="personal-research"/);assert.equal(f.calls.length,0);
 assert.match(css,/grid-template-columns:minmax\(220px,1fr\) minmax\(0,2fr\)/);assert.match(css,/\.discovery-reader-workspace\.is-reading-focused>\.subscription-library\{display:none\}/);
});

test('sector briefing slot sits between the page title and reader without replacing saved reading content',()=>{
 const f=fixture();f.put('briefing','<section id="sector-news-panel">ETF板块资讯</section>');
 const html=f.run('renderSubscriptionWorkspace(briefing)');
 assert(html.indexOf('<h1>我的订阅</h1>')<html.indexOf('id="sector-news-panel"'));
 assert(html.indexOf('id="sector-news-panel"')<html.indexOf('discovery-reader-toolbar'));
 assert.equal((html.match(/id="subscription-reading"/g)||[]).length,1);
 assert.equal(f.calls.length,0);
});
test('saved source body is escaped once and otherwise exact including Unicode, newlines and markup-like text',()=>{
 const f=fixture(),detail=article();f.put('detail',detail);f.run('sourceDesk.reader=detail');const html=f.run('subscriptionReaderHtml()');
 const body=html.match(/<div class="original subscription-reading-body"([^>]*)>([\s\S]*?)<\/div>/);
 assert.ok(body);assert.equal(unesc(body[2]),detail.sources[0].body);assert.match(body[1],/tabindex="0"/);assert.match(body[1],/aria-label="已保存原文，可选中文字记录线索或提问"/);assert.doesNotMatch(body[2],/<script>|<p>|<span>/);
 assert.match(html,/当前为RSS提供的摘要/);assert.doesNotMatch(html,/已经取得网页全文|完整已采文字/);assert.match(html,/作者甲/);
});
test('publication, editing, capture and availability clocks stay separate in folded provenance',()=>{
 const f=fixture();f.put('detail',article());f.run('sourceDesk.reader=detail');const html=f.run('subscriptionReaderHtml()');
 assert.match(html,/discovery-publication-time">发表 2026-10-15T08:00/);assert.match(html,/<details class="discovery-source-details">/);assert.match(html,/<dt>编辑<\/dt><dd>2026-10-15T12:00/);assert.match(html,/<dt>本机收录<\/dt><dd>2026-10-16T09:00/);assert.match(html,/<dt>项目可得<\/dt><dd>2026-10-16T09:01/);
 assert.match(html,/首次导入 · 历史内容/);assert.match(html,/查看原文/);assert.match(html,/data-knowledge-subscription/);
});
test('podcast reader retains the existing version-bound player control and does not claim a transcript',()=>{
 const f=fixture(),detail=article();detail.entry.feed_kind='podcast';f.put('detail',detail);f.run("sourceDesk.reader=detail;sourceDesk.value={items:[{item_id:'a',version_id:'v1',can_play:true}]}");const html=f.run('subscriptionReaderHtml()');
 assert.match(html,/data-podcast-play="a" data-version="v1"/);assert.doesNotMatch(html,/data-podcast-play="a" data-version="v1" disabled/);assert.match(html,/未取得音频逐字稿/);
});
test('list and filter projections leave the same exact reader DOM, selection and scroll untouched',()=>{
 const f=fixture(),detail=article(),reader=readerNode(detail,382);f.nodes.set('subscription-reading',reader);f.put('detail',detail);f.run('sourceDesk.reader=detail');
 const body=reader.querySelector('.subscription-reading-body');f.run('updateSubscriptionLibrary()');assert.equal(reader.writes,0);assert.equal(reader.scrollTop,382);assert.equal(reader.querySelector('.subscription-reading-body'),body);
 f.run("sourceDesk.kind='podcast';updateSubscriptionLibrary()");assert.equal(reader.writes,0);assert.equal(reader.scrollTop,382);
});
test('switching versions saves the prior position and restores only the exact target version',()=>{
 const f=fixture(),a=article(),b=article('b','v2','乙文章正文'),reader=readerNode(a,314);f.nodes.set('subscription-reading',reader);f.put('detail',b);f.run('sourceDesk.reader=detail');
 f.run('updateSubscriptionLibrary()');assert.equal(reader.scrollTop,0);assert.equal(reader.querySelector('.subscription-reading-body').textContent,b.sources[0].body);assert.equal(f.run('sourceDesk.readerPositions.get(JSON.stringify(["a","v1"]))'),314);
 reader.scrollTop=207;f.run('rememberDiscoveryReadingPosition()');f.put('detail',a);f.run('sourceDesk.reader=detail;updateSubscriptionLibrary()');assert.equal(reader.scrollTop,314);
 f.put('detail',article('a','v2','修订版'));f.run('sourceDesk.reader=detail;updateSubscriptionLibrary()');assert.equal(reader.scrollTop,0);assert.notEqual(reader.dataset.readerKey,JSON.stringify(['a','v1']));
});
test('stored reading positions are bounded, contain no article text and tolerate blocked storage',()=>{
 const f=fixture(),reader=readerNode(article(),25);f.nodes.set('subscription-reading',reader);
 for(let i=0;i<105;i++){reader.dataset.readerKey=JSON.stringify(['i'+i,'v1']);reader.scrollTop=i;f.run('rememberDiscoveryReadingPosition()')}
 assert.equal(f.run('sourceDesk.readerPositions.size'),100);const saved=f.stored.get('narrative-radar.discovery.positions');assert.equal(JSON.parse(saved).length,100);assert.doesNotMatch(saved,/标题外的正文|example\.org|测试来源/);
 f.context.window.sessionStorage.setItem=()=>{throw Error('blocked')};assert.doesNotThrow(()=>f.run('rememberDiscoveryReadingPosition()'));
});
test('malformed session position data cannot set negative or non-finite scroll values',()=>{
 const f=fixture();f.stored.set('narrative-radar.discovery.positions',JSON.stringify([['bad',-9],['string','4'],['ok',26],['x'.repeat(801),1]]));f.run('discoveryLoadPositions()');assert.equal(f.run('sourceDesk.readerPositions.size'),1);assert.equal(f.run('sourceDesk.readerPositions.get("ok")'),26);
});
test('focus reading changes layout only without rerendering body, saving a note or calling a model',async()=>{
 const f=fixture(),reader=readerNode(article(),77),classes=new Set();f.nodes.set('subscription-reading',reader);f.nodes.set('workspace',{classList:{toggle:(key,value)=>value?classes.add(key):classes.delete(key)}});const attrs={};f.nodes.set('focus',{textContent:'',setAttribute:(k,v)=>attrs[k]=v});
 const click=f.events.get('click').find(e=>!e.capture).fn,target={closest:s=>s==='[data-discovery-focus]'?{}:null};await click({target});
 assert.ok(classes.has('is-reading-focused'));assert.equal(attrs['aria-pressed'],'true');assert.equal(f.nodes.get('focus').textContent,'显示内容列表');assert.equal(reader.writes,0);assert.equal(reader.scrollTop,77);assert.equal(f.calls.length,0);
});
test('late article results cannot overwrite a newer selection or a changed source',async()=>{
 const f=fixture(),pending=[deferred(),deferred()];let index=0;f.context.api=()=>pending[index++].promise;f.run("sourceDesk.id='source-one'");
 const first=f.run("openSubscriptionArticle('a','v1')"),second=f.run("openSubscriptionArticle('b','v2')");pending[1].resolve(article('b','v2'));await second;pending[0].resolve(article('a','v1'));await first;assert.equal(f.run('sourceDesk.reader.entry.id'),'b');
 const next=deferred();f.context.api=()=>next.promise;const third=f.run("openSubscriptionArticle('c','v3')");f.run("sourceDesk.id='source-two'");next.resolve(article('c','v3'));await third;assert.equal(f.run('sourceDesk.reader'),null);
});
test('article identity or body mismatches fail closed rather than attaching another saved source',async()=>{
 const f=fixture();f.run("sourceDesk.id='source-one'");f.context.api=async()=>article('wrong','v1');await f.run("openSubscriptionArticle('a','v1')");assert.equal(f.run('sourceDesk.reader'),null);assert.match(f.run('sourceDesk.readerError'),/版本.*不一致/);
 const d=article();d.sources[0].body=null;f.context.api=async()=>d;await f.run("openSubscriptionArticle('a','v1')");assert.equal(f.run('sourceDesk.reader'),null);assert.match(f.run('sourceDesk.readerError'),/版本.*不一致/);
});
test('late source responses and mismatched source identity do not replace the current list',async()=>{
 const f=fixture(),one=deferred(),two=deferred();let index=0;f.context.api=()=>[one,two][index++].promise;
 const first=f.run("loadSubscriptionSource('s1')"),second=f.run("loadSubscriptionSource('s2')");two.resolve({source:{source_id:'s2'},items:[]});await second;one.resolve({source:{source_id:'s1'},items:[]});await first;assert.equal(f.run('sourceDesk.value.source.source_id'),'s2');
 f.context.api=async()=>({source:{source_id:'wrong'},items:[]});await f.run("loadSubscriptionSource('s3')");assert.equal(f.run('sourceDesk.value'),null);assert.match(f.run('sourceDesk.error'),/信源.*不一致/);
});
test('management opens only on a user action and closes before handing off to import dialogs',async()=>{
 const f=fixture(),manager={open:false,shows:0,closes:0,showModal(){this.open=true;this.shows++},close(){this.open=false;this.closes++}};f.nodes.set('subscription-manager',manager);
 const click=f.events.get('click').find(e=>!e.capture).fn;await click({target:{closest:s=>s==='[data-manage-sources]'?{}:null}});assert.equal(manager.shows,1);assert.equal(f.calls.length,0);
 const handoff=f.events.get('click').find(e=>e.capture).fn;handoff({target:{closest:s=>s==='[data-wechat-import],[data-import]'?{}:null}});assert.equal(manager.open,false);assert.equal(manager.closes,1);
});

test('hidden RSS refresh and pagehide cannot overwrite its saved position with browser zero scroll',()=>{
 const f=fixture(),detail=article(),reader=readerNode(detail,409);f.nodes.set('subscription-reading',reader);f.put('detail',detail);f.run('sourceDesk.reader=detail');
 let mode='sources',hidden=false;f.context.discoveryActiveMode=()=>mode;reader.closest=()=>hidden?{}:null;
 f.run('rememberDiscoveryReadingPosition()');assert.equal(f.run('sourceDesk.readerPositions.get(discoveryReaderKey())'),409);
 mode='etf';hidden=true;reader.scrollTop=0;f.run('rememberDiscoveryReadingPosition();renderSubscriptionWorkspace("",{embedded:true});restoreDiscoveryReadingPosition()');
 assert.equal(f.run('sourceDesk.readerPositions.get(discoveryReaderKey())'),409);assert.equal(JSON.parse(f.stored.get('narrative-radar.discovery.positions'))[0][1],409);assert.equal(reader.scrollTop,0);
 mode='sources';hidden=false;f.run('restoreDiscoveryReadingPosition()');assert.equal(reader.scrollTop,409);
});

test('mobile CSS-hidden reading panes never overwrite scroll when returning to the list',()=>{
 const f=fixture(),detail=article(),reader=readerNode(detail,287);f.nodes.set('subscription-reading',reader);f.put('detail',detail);f.run('sourceDesk.reader=detail');let visible=true;reader.getClientRects=()=>visible?[{}]:[];
 f.run('rememberDiscoveryReadingPosition()');visible=false;reader.scrollTop=0;f.run('rememberDiscoveryReadingPosition();renderSubscriptionWorkspace("",{embedded:true})');assert.equal(f.run('sourceDesk.readerPositions.get(discoveryReaderKey())'),287);
 visible=true;f.run('restoreDiscoveryReadingPosition()');assert.equal(reader.scrollTop,287);
});
