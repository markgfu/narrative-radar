'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function fixture(){
 const listeners={},requests=[],opened=[];
 const context=vm.createContext({Date,JSON,Map,Set,Number,String,esc,fmt:value=>value||'未知',page:'overview',state:null,homeFeed:{items:[],counts:{narrative:0,candidate:0,subscription:0}},catalogue:{records:[]},location:{hash:'#overview'},document:{hidden:false,addEventListener(type,fn){(listeners[type]??=[]).push(fn)},getElementById(){return null},querySelector(){return null}},guarded:fn=>fn,render(){},api(url){requests.push(url);return Promise.resolve({items:[],watchlist:[]})},openNarrativeWorkspace(id){opened.push(id)}});
 for(const file of ['headlines.js','workspace-pages.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend',file),'utf8'),context,{filename:file});
 return {context,listeners,requests,opened,run:source=>vm.runInContext(source,context)};
}
const entry=(kind,extra={})=>({kind,id:kind+'-id',version_id:kind==='subscription'?'v1':undefined,title:'AI工作变化',summary:'来源提出的解释。',source_count:2,published_at:'2026-10-15T07:00:00+08:00',...extra});

test('context tools remain available under the original five workspace mapping',()=>{
 const f=fixture();
 for(const [main,tools] of [['subscriptions',['narratives','evidence','collection-list','sources']],['etfs',['market','etf-library','methodology','forecast']],['tracking',['study']]]){
  const html=f.run(`renderWorkspaceContextNav('${main}')`),start=html.indexOf('<details class="workspace-context-tools">'),end=html.indexOf('</details>',start);
  assert.ok(start>0);assert.match(html.slice(0,start),new RegExp(`data-page="${main}"`));
  for(const tool of tools)assert.match(html.slice(start,end),new RegExp(`data-page="${tool}"`));
  assert.doesNotMatch(html,/<details[^>]*\sopen(?:\s|>)/);
 }
 const auxiliary=f.run("renderWorkspaceContextNav('evidence')");
 assert.match(auxiliary,/<summary>相关工具 · 原文检索<\/summary>/);
 assert.match(auxiliary,/data-page="evidence" class="is-current" aria-current="page"/);
 const alias=f.run("renderWorkspaceContextNav('linkage')");
 assert.match(alias,/data-page="etfs" class="is-current" aria-current="page"/);
});

test('discovery mounts the shared ETF brief before its reader and binds only on discovery',()=>{
 const f=fixture();let binds=0,options;
 f.context.sectorNewsPanel=value=>{options=value;return '<section id="sector-news-panel">ETF板块资讯</section>'};
 f.context.renderSubscriptionWorkspace=slot=>'<h1>我的订阅</h1>'+slot+'<section id="subscription-reading">原阅读区</section>';
 f.context.bindSectorNewsBrief=()=>binds++;
 const html=f.run('renderDiscoveryWorkspace()');
 assert.equal(options.discovery,true);assert.match(html,/<h1>叙事发现<\/h1>/);
 assert(html.indexOf('sector-news-panel')<html.indexOf('subscription-reading'));
 assert.equal(f.requests.length,0);
 f.run('bindDiscoveryWorkspace()');assert.equal(binds,0);
 f.run("page='subscriptions';bindDiscoveryWorkspace()");assert.equal(binds,1);
});

test('home leads with narrative content then saved observation and ETF context then RSS',()=>{
 const f=fixture();f.context.homeFeed.items=[entry('candidate')];
 const html=f.run('renderWorkspaceHome()');
 assert.equal((html.match(/<h1>/g)||[]).length,1);assert.match(html,/<h1>叙事动态<\/h1>/);
 const positions=['workspace-home-headline','workspace-tracking-updates','workspace-home-etfs','workspace-home-subscription-updates'].map(value=>html.indexOf(value));
 assert.ok(positions.every((value,i)=>value>=0&&(i===0||value>positions[i-1])));
 assert.equal(f.requests.length,0,'rendering saved projections must not collect or call the model');
});

test('compact headline retains exact identifiers, original clock and scoped source count',()=>{
 const f=fixture();f.context.homeFeed.items=[entry('candidate',{title:'AI <岗位>',definition:{support_type:'explicit'}})];
 const html=f.run('renderHeadlineHero()');
 assert.match(html,/<h2><a class="hero-title-link" href="#story\/candidate\/candidate-id">AI &lt;岗位&gt;<\/a><\/h2>/);
 assert.match(html,/data-chat-kind="candidate" data-chat-id="candidate-id"/);
 assert.match(html,/原文 2026-10-15T07:00:00\+08:00/);
 assert.match(html,/<details class="hero-proof"><summary>2份关联来源 · 查看范围<\/summary>/);
 assert.match(html,/非市场热度排名/);assert.match(html,/ETF 关联与影响待核/);assert.match(html,/尚未建档/);
 assert.match(html,/<details class="headline-picker">[\s\S]*id="headline-select"/);
 assert.equal(f.requests.length,0);
});

test('missing headline counts and clocks stay unknown rather than a fabricated zero or now',()=>{
 const f=fixture();f.context.homeFeed.items=[entry('candidate',{source_count:undefined,published_at:null})];
 const html=f.run('renderHeadlineHero()');assert.match(html,/来源数待核/);assert.match(html,/原文 未知/);assert.doesNotMatch(html,/0份关联来源/);
});

test('saved observation updates are separate from source publication or market trends',()=>{
 const f=fixture();f.context.rows=[{id:'old',kind:'registered',title:'较早档案',updated_at:'2026-10-12T08:00:00+08:00',revision:1},{id:'new',kind:'personal',title:'个人观察',updated_at:'2026-10-15T08:00:00+08:00',revision:3}];f.run('workspaceHomeDesk.items=rows');
 const html=f.run('workspaceTrackingUpdates()');
 assert.ok(html.indexOf('个人观察')<html.indexOf('较早档案'));
 assert.match(html,/观察设定更新 2026-10-15T08:00/);assert.match(html,/档案更新 2026-10-12T08:00/);
 assert.match(html,/更新时间不代表讨论热度/);
});

test('subscription metadata and podcast description boundaries survive folded provenance',()=>{
 const f=fixture();f.context.homeFeed.items=[entry('subscription',{source_name:'测试播客',feed_kind:'podcast',is_subscription_update:true,update_observed_at:'2026-10-16T08:00:00+08:00',latest_version_is_revision:true})];
 const html=f.run('renderHeadlineHero()');assert.match(html,/#story\/subscription\/subscription-id\/v1/);assert.match(html,/未取得逐字稿/);assert.match(html,/未抓取音频或逐字稿/);assert.match(html,/已有版本修订/);assert.match(html,/修订不另计为新一期/);assert.match(html,/更新收录 2026-10-16T08:00/);
});

test('opening or reading headline provenance never triggers the card navigation listener',()=>{
 const f=fixture();f.context.homeFeed.items=[entry('candidate')];
 const hero={},target={closest(selector){if(selector==='.switchable-hero')return hero;if(selector.includes('details'))return {};return null}};
 for(const listener of f.listeners.click)listener({target});
 assert.equal(f.context.location.hash,'#overview');
});

test('registered home provenance is also excluded from the capture navigation listener',()=>{
 const f=fixture(),callbacks=[];f.context.homeFeed.items=[entry('narrative')];
 const hero={dataset:{},querySelectorAll(){return []}},home={dataset:{},querySelector(){return hero},addEventListener(type,fn){callbacks.push(fn)}};
 f.context.document.getElementById=id=>id==='workspace-home'?home:null;
 f.run('bindWorkspaceHome()');
 const target={closest(selector){if(selector==='[data-workspace-hero-watch]')return hero;if(selector.includes('details'))return {};return null}};
 callbacks[0]({button:0,target,preventDefault(){throw Error('provenance must not be navigation')},stopPropagation(){}});
 assert.deepEqual(f.opened,[]);
});
