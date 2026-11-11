'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/wechat-import.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value));
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const decode=value=>String(value).replace(/&(?:amp|lt|gt|quot|#39);/g,c=>({'&amp;':'&','&lt;':'<','&gt;':'>','&quot;':'"','&#39;':"'"}[c]));
const preview={preview_id:'preview-one',format:'rss2',candidates:[{id:'a',name:'测试公众号',host:'feeds.example.test',enabled:true,item_count:2}],warnings:[],scope:'本次文字范围待核。'};
const result={registered_count:1,reused_count:0,contents_imported:true,imported_item_count:2,new_version_count:2,warnings:[],scope:'本次订阅文字。'};
function deferred(){let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject}}
function fixture({apiImpl,refreshImpl}={}){
 const nodes=new Map(),events=new Map(),calls=[],modals=[];let refreshed=0,closed=0;
 function matches(node,selector){if(selector.startsWith('#'))return node.id===selector.slice(1);if(selector.startsWith('.'))return node.classes.has(selector.slice(1));const rule=selector.match(/^(\w+)?(?:\[([^=\]]+)(?:=["']?([^\]"']+)["']?)?\])?$/);return Boolean(rule&&(!rule[1]||node.tag===rule[1])&&(!rule[2]||(Object.hasOwn(node.attrs,rule[2])&&(rule[3]===undefined||node.attrs[rule[2]]===rule[3]))))}
 class Element{
  constructor(tag,attrs={},parent=null){this.tag=tag;this.attrs=attrs;this.id=attrs.id||'';this.parent=parent;this.children=[];this.dataset={};for(const [key,value] of Object.entries(attrs))if(key.startsWith('data-'))this.dataset[key.slice(5).replace(/-([a-z])/g,(_,letter)=>letter.toUpperCase())]=value;this.value=attrs.value||'';this.checked=Object.hasOwn(attrs,'checked');this.disabled=Object.hasOwn(attrs,'disabled');this.hidden=Object.hasOwn(attrs,'hidden');this.open=true;this.files=[];this.classes=new Set((attrs.class||'').split(/\s+/));this.classList={toggle:(name,enabled)=>enabled?this.classes.add(name):this.classes.delete(name)};this.listeners=new Map();if(this.id)nodes.set(this.id,this)}
  set innerHTML(value){for(const child of this.children)child.remove();this.children=[];this.html=String(value);const stack=[this];for(const token of this.html.matchAll(/<\/?([a-z][a-z0-9-]*)([^>]*?)>/gi)){const full=token[0],tag=token[1].toLowerCase();if(full.startsWith('</')){if(stack.at(-1).tag===tag)stack.pop();continue}const attrs={};for(const part of token[2].matchAll(/([\w-]+)(?:="([^"]*)"|='([^']*)'|=([^\s>]+))?/g))attrs[part[1]]=decode(part[2]??part[3]??part[4]??'');const parent=stack.at(-1),node=new Element(tag,attrs,parent);parent.children.push(node);if(!['input','br','hr','meta','link','img'].includes(tag))stack.push(node)}}
  get innerHTML(){return this.html||''}
  remove(){for(const child of this.children)child.remove();if(this.id&&nodes.get(this.id)===this)nodes.delete(this.id)}
  querySelectorAll(selector){return this.children.flatMap(child=>[...(matches(child,selector)?[child]:[]),...child.querySelectorAll(selector)])}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null}
  closest(selector){return matches(this,selector)?this:this.parent?.closest(selector)||null}
  setAttribute(key,value){this.attrs[key]=String(value)}
  addEventListener(type,fn){if(!this.listeners.has(type))this.listeners.set(type,[]);this.listeners.get(type).push(fn)}
  close(){this.open=false;closed++;for(const fn of this.listeners.get('close')||[])fn({target:this})}
 }
 const dialog=new Element('dialog',{id:'dialog'}),body=new Element('div',{id:'dialog-body'},dialog),close=new Element('button',{id:'dialog-close'},dialog);dialog.children.push(body,close);
 const document={getElementById:id=>nodes.get(id)||null,addEventListener:(type,fn)=>{if(!events.has(type))events.set(type,[]);events.get(type).push(fn)}};
 const context=vm.createContext({document,console,Map,Set,JSON,URL,Uint8Array,Number,String,esc,btoa:value=>Buffer.from(value,'binary').toString('base64'),modal:(title,html)=>{modals.push({title,html});body.innerHTML=html;dialog.open=true},refresh:async()=>{refreshed++;if(refreshImpl)await refreshImpl()},api:async(url,args)=>{calls.push({url,args:clone(args)});if(apiImpl)return apiImpl(url,args);return clone(url.endsWith('/preview')?preview:result)}});
 vm.runInContext(source,context,{filename:'wechat-import.js'});
 const run=code=>vm.runInContext(code,context),node=id=>nodes.get(id);
 async function dispatch(type,target){const event={target,preventDefault(){this.prevented=true}};for(const fn of events.get(type)||[])await fn(event);return event}
 function open(){run("openWechatImport('url')")}
 function url(value='https://feeds.example.test/rss?token=private'){node('wechat-import-url').value=value;return dispatch('input',node('wechat-import-url'))}
 const submit=()=>dispatch('submit',node('wechat-import-preview-form'));
 return {run,node,context,calls,modals,events,dispatch,open,url,submit,refreshes:()=>refreshed,closed:()=>closed,Element};
}
test('opening the dedicated entry defaults to search, bounded setup help and config-only request without implicit import',async()=>{
 const f=fixture(),button=new f.Element('button',{'data-wechat-import':''});await f.dispatch('click',button);
 assert.equal(f.modals[0].title,'导入公众号');assert.match(f.modals[0].html,/RSS链接/);assert.match(f.modals[0].html,/导出文件/);assert.match(f.modals[0].html,/https:\/\/github.com\/rachelos\/we-mp-rss/);assert.match(f.modals[0].html,/先清空文章搜索/);assert.match(f.modals[0].html,/rss_feed\.opml/);assert.match(f.modals[0].html,/搜索公众号/);assert.match(f.modals[0].html,/config\/werss\.local\.json/);assert.deepEqual(f.calls,[{url:'/api/subscriptions/werss/state',args:{}}]);assert.doesNotMatch(f.node('werss-import-panel').innerHTML,/<img/);assert.equal(f.node('wechat-import-confirm-form'),undefined);
});
test('URL preview posts only the explicit input and does not confirm or refresh',async()=>{
 const f=fixture();f.open();await f.url();await f.submit();assert.deepEqual(f.calls,[{url:'/api/subscriptions/wechat/preview',args:{mode:'url',url:'https://feeds.example.test/rss?token=private'}}]);assert.equal(f.refreshes(),0);assert.match(f.node('wechat-import-status').textContent,/点击“导入所选公众号”/);assert.equal(f.node('wechat-import-confirm-submit').disabled,false);
});
test('candidate names, host, warnings, reasons and scope are escaped, and private feed fields never render',async()=>{
 const data={...preview,candidates:[{id:'a" onmouseover="bad',name:'<img src=x onerror=bad>',host:'host<img>',enabled:true,feed_url:'https://private.test/feed?token=secret',item_count:1},{id:'blocked',name:'不可用',host:'unknown',enabled:false,reason:'<script>bad</script>'}],warnings:['<img src=x> 请核对 https://hidden.test/?token=never'],scope:'<b>范围</b>'};
 const f=fixture({apiImpl:()=>data});f.open();await f.url();await f.submit();const html=f.node('wechat-import-preview').innerHTML;assert.match(html,/&lt;img src=x onerror=bad&gt;/);assert.match(html,/host&lt;img&gt;/);assert.match(html,/&lt;script&gt;bad&lt;\/script&gt;/);assert.match(html,/&lt;b&gt;范围&lt;\/b&gt;/);assert.match(html,/&lt;img src=x&gt;/);assert.doesNotMatch(html,/<script|<img|onmouseover="bad|private\.test|hidden\.test|token=secret|token=never/);assert.equal(f.node('wechat-import-name-1').disabled,true);
});
test('only checked enabled candidates are confirmed with edited names and exact purpose fields',async()=>{
 const data={...preview,format:'opml',candidates:[{id:'a',name:'第一个',host:'a.test',enabled:true},{id:'b',name:'第二个',host:'b.test',enabled:true},{id:'c',name:'被拒绝',host:'c.test',enabled:false}]};
 const f=fixture({apiImpl:url=>url.endsWith('/preview')?data:{...result,contents_imported:false}});f.open();await f.url();await f.submit();const rows=f.node('wechat-import').querySelectorAll('[data-wechat-candidate]');rows[0].querySelector('input[type="checkbox"]').checked=false;rows[0].querySelector('.wechat-import-name').value='';assert.equal(Object.hasOwn(rows[0].querySelector('.wechat-import-name').attrs,'required'),false);rows[1].querySelector('.wechat-import-name').value=' 我关心的公众号 ';rows[2].querySelector('input[type="checkbox"]').checked=true;f.node('wechat-import-tags').value='宏观，产业,宏观';f.node('wechat-import-brief').checked=false;await f.dispatch('click',f.node('wechat-import-confirm-submit'));
 assert.deepEqual(f.calls[1],{url:'/api/subscriptions/wechat/confirm',args:{preview_id:'preview-one',selections:[{id:'b',name:'我关心的公众号'}],tags:['宏观','产业'],use_brief:false,use_narrative:true}});assert.equal(f.refreshes(),1);assert.match(f.node('wechat-import-preview').innerHTML,/只登记订阅，没有读取文章/);assert.match(f.node('wechat-import-preview').innerHTML,/复用 0 个已有信源/);assert.equal(f.node('wechat-import-confirm-form'),undefined);
});
test('no selection or blank selected name never submits and retains the editable draft',async()=>{
 const f=fixture();f.open();await f.url();await f.submit();const row=f.node('wechat-import').querySelector('[data-wechat-candidate]'),check=row.querySelector('input[type="checkbox"]');check.checked=false;await f.dispatch('click',f.node('wechat-import-confirm-submit'));assert.match(f.node('wechat-import-status').textContent,/至少选择/);check.checked=true;row.querySelector('.wechat-import-name').value=' ';await f.dispatch('click',f.node('wechat-import-confirm-submit'));assert.match(f.node('wechat-import-status').textContent,/填写1至120字/);assert.equal(f.calls.length,1);assert.equal(row.querySelector('.wechat-import-name').value,' ');
});
test('Enter-style implicit confirmation form submission never imports; confirmation requires its button',async()=>{
 const f=fixture();f.open();await f.url();await f.submit();const event=await f.dispatch('submit',f.node('wechat-import-confirm-form'));assert.equal(event.prevented,true);assert.equal(f.calls.length,1);assert.equal(f.node('wechat-import-confirm-submit').attrs.type,'button');await f.dispatch('click',f.node('wechat-import-confirm-submit'));assert.equal(f.calls.length,2);assert.equal(f.refreshes(),1);
});
test('article links, HTTP links and embedded passwords are refused before a request',async()=>{
 const f=fixture();f.open();for(const value of ['https://mp.weixin.qq.com/s/article','http://127.0.0.1:8001/rss','https://name:pass@feeds.test/rss']){await f.url(value);await f.submit();assert.equal(f.node('wechat-import-url').value,value);assert.equal(f.node('wechat-import-status').classes.has('error'),true)}assert.equal(f.calls.length,0);
});
test('wrong, empty and oversized files never read bytes or call the API',async()=>{
 const f=fixture();f.open();f.run("wechatImportSetMode('file')");let reads=0;for(const file of [{name:'feed.html',size:20},{name:'feed.xml',size:0},{name:'feed.opml',size:1_000_001}]){file.arrayBuffer=async()=>{reads++;return new ArrayBuffer(2)};f.node('wechat-import-file').files=[file];await f.dispatch('change',f.node('wechat-import-file'));await f.submit()}assert.equal(reads,0);assert.equal(f.calls.length,0);assert.match(f.node('wechat-import-status').textContent,/1MB/);
});
test('Unicode file bytes are base64 encoded safely at the 1MB boundary with an exact file payload',async()=>{
 const f=fixture(),bytes=Buffer.alloc(1_000_000,0xe7);Buffer.from('<rss>公众号</rss>').copy(bytes);f.open();f.run("wechatImportSetMode('file')");f.node('wechat-import-file').files=[{name:'公众号.RSS',size:bytes.length,arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)}];await f.dispatch('change',f.node('wechat-import-file'));await f.submit();assert.equal(f.calls.length,1);assert.deepEqual(Object.keys(f.calls[0].args),['mode','xml_base64']);assert.equal(f.calls[0].args.mode,'file');assert.deepEqual(Buffer.from(f.calls[0].args.xml_base64,'base64'),bytes);assert.equal(f.calls.some(c=>c.url.endsWith('/confirm')),false);
});
test('a changed file invalidates an old asynchronous read before it can request a preview',async()=>{
 const pending=deferred(),f=fixture();f.open();f.run("wechatImportSetMode('file')");const first={name:'old.xml',size:4,arrayBuffer:()=>pending.promise};f.node('wechat-import-file').files=[first];await f.dispatch('change',f.node('wechat-import-file'));const reading=f.submit();f.node('wechat-import-file').files=[{name:'new.xml',size:4,arrayBuffer:async()=>new ArrayBuffer(4)}];await f.dispatch('change',f.node('wechat-import-file'));pending.resolve(new ArrayBuffer(4));await reading;assert.equal(f.calls.length,0);assert.equal(f.run('wechatImportDesk.file.name'),'new.xml');assert.equal(f.run('wechatImportDesk.previewBusy'),false);
});
test('closing and reopening ignores the prior preview response and clears its URL and file draft',async()=>{
 const pending=deferred(),f=fixture({apiImpl:()=>pending.promise});f.open();await f.url();const waiting=f.submit();f.node('dialog').close();f.open();await f.url('https://another.test/rss');pending.resolve(preview);await waiting;assert.equal(f.node('wechat-import-preview').innerHTML,'');assert.equal(f.node('wechat-import-url').value,'https://another.test/rss');assert.equal(f.run('wechatImportDesk.preview'),null);assert.equal(f.refreshes(),0);
});
test('editing the link during preview ignores late data and leaves the newer draft intact',async()=>{
 const pending=deferred(),f=fixture({apiImpl:()=>pending.promise});f.open();await f.url();const waiting=f.submit();await f.url('https://new.test/rss');pending.resolve(preview);await waiting;assert.equal(f.node('wechat-import-preview').innerHTML,'');assert.equal(f.node('wechat-import-url').value,'https://new.test/rss');assert.equal(f.run('wechatImportDesk.previewBusy'),false);
});
test('preview and confirmation failures retain input, choices, names and settings without URL leakage',async()=>{
 let failPreview=true;const f=fixture({apiImpl:url=>{if(url.endsWith('/preview')){if(failPreview)throw Error('暂不可读 https://feeds.test/rss?token=secret');return preview}throw Error('确认暂未完成')}});f.open();await f.url();await f.submit();assert.equal(f.node('wechat-import-url').value,'https://feeds.example.test/rss?token=private');assert.doesNotMatch(f.node('wechat-import-status').textContent,/secret|feeds\.test/);failPreview=false;await f.submit();f.node('wechat-import-name-0').value='保留我的名称';f.node('wechat-import-tags').value='我的主题';f.node('wechat-import-narrative').checked=false;await f.dispatch('click',f.node('wechat-import-confirm-submit'));assert.equal(f.node('wechat-import-name-0').value,'保留我的名称');assert.equal(f.node('wechat-import-tags').value,'我的主题');assert.equal(f.node('wechat-import-narrative').checked,false);assert.equal(f.node('wechat-import-confirm-submit').disabled,false);assert.equal(f.refreshes(),0);
});
test('a rejected file preview preserves the chosen file for an explicit retry',async()=>{
 let failures=1;const f=fixture({apiImpl:()=>{if(failures-->0)throw Error('文件暂未完成解析');return preview}}),bytes=Buffer.from('<rss/>'),file={name:'自己的导出.xml',size:bytes.length,arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)};f.open();f.run("wechatImportSetMode('file')");f.node('wechat-import-file').files=[file];await f.dispatch('change',f.node('wechat-import-file'));const fileInput=f.node('wechat-import-file');await f.submit();assert.equal(f.node('wechat-import-file'),fileInput);assert.equal(f.run('wechatImportDesk.file'),file);assert.match(f.node('wechat-import-status').textContent,/文件暂未完成解析/);await f.submit();assert.equal(f.calls.length,2);assert.equal(f.calls[1].args.xml_base64,bytes.toString('base64'));assert.equal(f.calls.some(c=>c.url.endsWith('/confirm')),false);
});
test('double preview and double confirmation submit each start only one request',async()=>{
 const first=deferred(),second=deferred(),f=fixture({apiImpl:url=>url.endsWith('/preview')?first.promise:second.promise});f.open();await f.url();const loading=f.submit();await f.submit();assert.equal(f.calls.length,1);first.resolve(preview);await loading;const button=f.node('wechat-import-confirm-submit'),saving=f.dispatch('click',button);await f.dispatch('click',button);assert.equal(f.calls.length,2);second.resolve(result);await saving;assert.equal(f.refreshes(),1);assert.match(f.node('wechat-import-preview').innerHTML,/新增 1 个公众号/);
});
test('a late confirmation cannot overwrite a newly opened import dialog',async()=>{
 const pending=deferred(),f=fixture({apiImpl:url=>url.endsWith('/preview')?preview:pending.promise});f.open();await f.url();await f.submit();const saving=f.dispatch('click',f.node('wechat-import-confirm-submit'));f.node('dialog').close();f.open();await f.url('https://new.test/rss');pending.resolve(result);await saving;assert.equal(f.node('wechat-import-url').value,'https://new.test/rss');assert.equal(f.node('wechat-import-preview').innerHTML,'');assert.equal(f.refreshes(),0);
});
test('successful confirmation refreshes the existing reader; refresh failure offers refresh without a second import',async()=>{
 let fails=true;const f=fixture({refreshImpl:async()=>{if(fails)throw Error('列表暂不可读')}});f.open();await f.url();await f.submit();await f.dispatch('click',f.node('wechat-import-confirm-submit'));assert.equal(f.refreshes(),1);assert.equal(f.node('wechat-import-entry').hidden,true);assert.match(f.node('wechat-import-status').textContent,/导入已完成，但信源列表暂未刷新/);const retry=f.node('wechat-import').querySelector('[data-wechat-refresh]');assert.equal(retry.hidden,false);fails=false;await f.dispatch('click',retry);assert.equal(f.refreshes(),2);assert.equal(retry.hidden,true);assert.equal(f.calls.filter(c=>c.url.endsWith('/confirm')).length,1);
});
test('all disabled candidates cannot be imported and changing the input invalidates an earlier preview',async()=>{
 const f=fixture({apiImpl:()=>({...preview,candidates:[{id:'denied',name:'不可导入',host:'localhost',enabled:false,reason:'本地服务请导出文件。'}]})});f.open();await f.url();await f.submit();assert.equal(f.node('wechat-import-confirm-submit').disabled,true);await f.dispatch('click',f.node('wechat-import-confirm-submit'));assert.equal(f.calls.length,1);await f.url('https://changed.test/rss');assert.equal(f.node('wechat-import-preview').innerHTML,'');assert.equal(f.run('wechatImportDesk.preview'),null);
});
