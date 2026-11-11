const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/agent-actions.js'),'utf8');
const id='social-job-0123456789abcdef01234567';
const post='6ac2d946000000001802d7fa';
const job=(extra={})=>({job_id:id,platform:'xiaohongshu',query:'半导体ETF',max_details:3,status:'running',created_at:'2026-10-19T10:00:00Z',updated_at:'2026-10-19T10:00:00Z',record_count:0,candidate_count:0,failure_count:0,result_available:false,failure_codes:[],runtime_process_reaped:false,...extra});
const summary=(extra={})=>({post_id:post,title:'4支半导体ETF',author:'作者',body_hash:'b'.repeat(64),source_url:`https://www.xiaohongshu.com/explore/${post}`,publication_raw:'10-05',edited_raw:null,engagement:{likes:11,bookmarks:12,comments:null,reposts:null},...extra});
const plain=value=>JSON.parse(JSON.stringify(value));
function fixture(respond=async()=>({handled:false})){
 const listeners=new Map(),timers=new Map(),nodes=new Map(),requests=[],cards=[];let timerId=0,requestId=0;
 const document={hidden:false,querySelectorAll:selector=>selector==='[data-agent-social-job]'?cards:[],addEventListener(type,fn){if(!listeners.has(type))listeners.set(type,new Set());listeners.get(type).add(fn)},removeEventListener(type,fn){listeners.get(type)?.delete(fn)}};
 const node=id=>{if(!nodes.has(id))nodes.set(id,{value:'',dataset:{}});return nodes.get(id)};
 const context=vm.createContext({console,Map,Set,JSON,Date,document,$:node,crypto:{randomUUID:()=>`req-${++requestId}`},guarded:fn=>fn,
  chatDesk:{messages:[],draft:'',inputRevision:0,draftAction:'research',draftContext:null,focus:null,running:false},
  esc:value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;'),
  setTimeout(fn,ms){timers.set(++timerId,{fn,ms});return timerId},clearTimeout:id=>timers.delete(id),renderChatMessages(){},renderChatSuggestions(){},
  api:async(url,args)=>{requests.push({url,args:plain(args)});return respond(url,args)},
 });
 vm.runInContext(source,context,{filename:'agent-actions.js'});
 const run=code=>vm.runInContext(code,context);
 const track=value=>{context.result={handled:true,action:'xiaohongshu_collect',status:value.status,job:value};run('workspaceAgentTrackSocialJob(result,workspaceAgentDesk.epoch)');return context.result};
 async function tick(){assert.equal(timers.size,1);const [key,value]=[...timers][0];timers.delete(key);assert.equal(value.ms,5000);value.fn();await new Promise(setImmediate)}
 function visibility(hidden){document.hidden=hidden;for(const fn of [...(listeners.get('visibilitychange')||[])])fn()}
 function card(jobId=id){const value={dataset:{agentSocialJob:jobId},innerHTML:'initial'};cards.push(value);return value}
 return {context,run,track,timers,listeners,requests,tick,visibility,card,node};
}
test('a submitted social action uses its existing dispatch and schedules only a 5-second local read',async()=>{
 const f=fixture(async url=>{assert.equal(url,'/api/agent/act');return {handled:true,action:'xiaohongshu_collect',status:'running',message:'C:/private/session',job:job()}});
 f.node('context-chat-input').value='采集半导体ETF小红书讨论';await f.run("tryWorkspaceAgentAction('采集半导体ETF小红书讨论')");
 assert.equal(f.requests.length,1);assert.equal(f.timers.size,1);assert.equal([...f.timers.values()][0].ms,5000);assert.equal(f.run('chatDesk.running'),false);assert.equal(f.node('context-chat-input').value,'');assert.doesNotMatch(f.run('chatDesk.messages.at(-1).text'),/private/);
});
test('poll completion updates only its receipt, preserves a newer draft and never starts collection again',async()=>{
 const done=job({status:'completed',record_count:1,candidate_count:3,failure_count:2,result_available:true,runtime_process_reaped:true,records:[summary()]});
 const f=fixture(async(url,args)=>{assert.equal(url,'/api/social/collection/job');assert.deepEqual(plain(args),{job_id:id});return {job:done}}),card=f.card(),other=f.card('other');const result=f.track(job());f.node('context-chat-input').value='稍后要问的问题';await f.tick();
 assert.equal(result.job.status,'completed');assert.match(card.innerHTML,/11.*收藏 12/);assert.equal(other.innerHTML,'initial');assert.equal(f.node('context-chat-input').value,'稍后要问的问题');assert.equal(f.timers.size,0);assert.equal(f.listeners.get('visibilitychange').size,0);assert.equal(f.requests.length,1);
});
test('hidden pages pause polling and visibility resumes a read without another start',async()=>{
 const f=fixture(async()=>({job:job()}));f.track(job());f.visibility(true);assert.equal(f.timers.size,0);assert.equal(f.requests.length,0);f.visibility(false);assert.equal(f.timers.size,1);await f.tick();assert.equal(f.requests.length,1);assert.equal(f.requests[0].url,'/api/social/collection/job');assert.equal(f.timers.size,1);
});
test('a hidden in-flight reply schedules no further read until visible',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));f.track(job());const [key,value]=[...f.timers][0];f.timers.delete(key);value.fn();f.visibility(true);resolve({job:job()});await new Promise(setImmediate);assert.equal(f.timers.size,0);f.visibility(false);assert.equal(f.timers.size,1);
});
test('new-topic reset removes timers/listeners and ignores a delayed old response',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done})),card=f.card(),result=f.track(job());const [key,value]=[...f.timers][0];f.timers.delete(key);value.fn();f.run('resetWorkspaceAgentContext()');f.node('context-chat-input').value='新话题';resolve({job:job({status:'completed'})});await new Promise(setImmediate);
 assert.equal(card.innerHTML,'initial');assert.equal(result.job.status,'running');assert.equal(f.timers.size,0);assert.equal(f.listeners.get('visibilitychange').size,0);assert.equal(f.node('context-chat-input').value,'新话题');assert.equal(f.run('workspaceAgentDesk.socialJobs.size'),0);
});
test('read failures remain bounded and never display their private exception or reissue start',async()=>{
 const f=fixture(async()=>{throw Error('C:/private/session/auth_token')});const card=f.card();f.track(job());await f.tick();assert.match(card.innerHTML,/状态读取暂未确认/);assert.doesNotMatch(card.innerHTML,/private|auth_token/);assert.equal(f.timers.size,1);
 for(let i=1;i<120;i++)await f.tick();assert.equal(f.requests.length,120);assert.ok(f.requests.every(value=>value.url==='/api/social/collection/job'));assert.equal(f.timers.size,0);assert.equal(f.listeners.get('visibilitychange').size,0);assert.match(card.innerHTML,/状态读取暂未确认/);
});
test('a never-ending healthy job stops at exactly 120 status reads',async()=>{
 const f=fixture(async()=>({job:job()})),card=f.card();f.track(job());for(let i=0;i<120;i++)await f.tick();assert.equal(f.requests.length,120);assert.equal(f.timers.size,0);assert.match(card.innerHTML,/状态检查上限/);
});
test('one accepted job is subscribed once and stale identity or query cannot replace it',async()=>{
 const f=fixture(async()=>({job:job({query:'偷换关键词'})})),card=f.card();f.track(job());f.track(job());assert.equal(f.timers.size,1);await f.tick();assert.match(card.innerHTML,/半导体ETF/);assert.doesNotMatch(card.innerHTML,/偷换关键词/);assert.match(card.innerHTML,/状态读取暂未确认/);
});
test('malformed accepted jobs never poll and render controlled receipt text',()=>{
 for(const malformed of [job({job_id:'social-job-<img>'}),job({platform:'x'}),job({max_details:4}),job({query:''}),job({status:'shell-command'})]){const f=fixture();f.track(malformed);assert.equal(f.timers.size,0);assert.equal(f.requests.length,0);assert.doesNotMatch(f.run('workspaceAgentReceiptHtml(result)'),/<img>|shell-command/)}
});
test('summary cards preserve raw dates and independent unknown counters while escaping prose',()=>{
 const f=fixture();f.track(job({status:'completed',record_count:1,result_available:true,records:[summary({title:'<script>alert(1)</script>',author:'<img>',publication_raw:'6小时前',edited_raw:'编辑于 10-05',engagement:{likes:0,bookmarks:12,comments:null,reposts:null}})]}));const html=f.run('workspaceAgentReceiptHtml(result)');
 assert.match(html,/6小时前/);assert.match(html,/编辑于 10-05/);assert.match(html,/赞 0 · 收藏 12 · 评论 未知 · 转发 未知/);assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>|<img>|2026-10-05|高热讨论已/);assert.equal(f.requests.length,0);
});
test('non-canonical and mismatching source URLs never become links or document targets',async()=>{
 for(const url of ['javascript:alert(1)','https://www.xiaohongshu.com/explore/'+post+'?xsec_token=SECRET','https://evil.example/explore/'+post,'https://www.xiaohongshu.com/explore/aaaaaaaaaaaaaaaaaaaaaaaa']){
  const f=fixture();f.track(job({status:'completed',result_available:true,records:[summary({source_url:url})]}));const html=f.run('workspaceAgentReceiptHtml(result)');assert.doesNotMatch(html,/href=|data-agent-social-document|SECRET/);await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.equal(f.requests.length,0);
 }
});
test('expanded saved text is read once, escapes content and toggles locally without another platform action',async()=>{
 const record=summary({body:'保留原段落\n<script>引用</script>',date_evidence:[{raw:'6小时前'}],observed_at:'2026-10-19T13:00:00Z'});
 const f=fixture(async(url,args)=>{assert.equal(url,'/api/social/collection/document');assert.deepEqual(plain(args),{job_id:id,post_id:post});return {record}}),card=f.card();f.track(job({status:'completed',result_available:true,records:[summary()]}));
 await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/保留原段落\n&lt;script&gt;/);assert.doesNotMatch(card.innerHTML,/<script>/);assert.match(card.innerHTML,/10-05/);assert.match(card.innerHTML,/不能据此确定精确首发时间/);
 await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.doesNotMatch(card.innerHTML,/保留原段落/);await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/保留原段落/);assert.equal(f.requests.length,1);
});
test('only advertised available documents can be read and duplicate in-flight clicks are ignored',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done}));f.track(job({status:'completed',result_available:false,records:[summary()]}));await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.equal(f.requests.length,0);
 f.run(`workspaceAgentDesk.socialJobs.get('${id}').job.result_available=true`);const pending=f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);await f.run(`workspaceAgentOpenSocialDocument('${id}','aaaaaaaaaaaaaaaaaaaaaaaa')`);assert.equal(f.requests.length,1);resolve({record:summary({body:'文字'})});await pending;
});
test('changed chat epochs cannot receive delayed saved text',async()=>{
 let resolve;const f=fixture(()=>new Promise(done=>{resolve=done})),card=f.card();f.track(job({status:'completed',result_available:true,records:[summary()]}));const pending=f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);const previous=card.innerHTML;f.run('resetWorkspaceAgentContext()');resolve({record:summary({body:'OLD-TEXT'})});await pending;assert.equal(card.innerHTML,previous);assert.doesNotMatch(card.innerHTML,/OLD-TEXT/);
});
test('mismatching document identity is rejected and its exception text never enters the card',async()=>{
 const f=fixture(async()=>({record:summary({post_id:'aaaaaaaaaaaaaaaaaaaaaaaa',body:'WRONG-BODY'})})),card=f.card();f.track(job({status:'completed',result_available:true,records:[summary()]}));await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/文字回执暂未读出/);assert.doesNotMatch(card.innerHTML,/WRONG-BODY|Invalid saved/);
});
test('a failed saved-text read can be collapsed and explicitly reopened without restarting collection',async()=>{
 let reads=0;const f=fixture(async()=>{if(++reads===1)throw Error('C:/private/receipt.json');return {record:summary({body:'本机保存文字'})}}),card=f.card();f.track(job({status:'completed',result_available:true,records:[summary()]}));await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/文字回执暂未读出/);await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.doesNotMatch(card.innerHTML,/文字回执暂未读出/);assert.equal(reads,1);await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/本机保存文字/);assert.equal(reads,2);assert.ok(f.requests.every(value=>value.url==='/api/social/collection/document'));
});
test('an oversized summary is capped at three posts and invalid native counter types remain unknown',()=>{
 const f=fixture();f.track(job({status:'completed',result_available:true,records:[summary(),summary(),summary(),summary({title:'FOURTH-MUST-NOT-RENDER'})],record_count:-1,candidate_count:true,failure_count:'0'}));const html=f.run('workspaceAgentReceiptHtml(result)');assert.equal((html.match(/data-agent-social-document=/g)||[]).length,3);assert.doesNotMatch(html,/FOURTH-MUST-NOT-RENDER/);assert.match(html,/保存 未知 篇 · 候选 未知 条 · 失败 未知 条/);
});
test('all terminal statuses stop status monitoring and never echo private backend paths',()=>{
 for(const status of ['completed','partial','failed','needs_login','blocked','interrupted','needs_configuration']){const f=fixture();f.track(job({status,message:'C:/private/cookie.json'}));assert.equal(f.timers.size,0);assert.doesNotMatch(f.run('workspaceAgentReceiptHtml(result)'),/private|cookie.json/)}
});
test('document click delegation sends only the exact rendered job and post identities',async()=>{
 const f=fixture(async()=>({record:summary({body:'已保存文字'})}));f.track(job({status:'completed',result_available:true,records:[summary()]}));for(const listener of f.listeners.get('click'))await listener({target:{closest:selector=>selector==='[data-agent-social-document]'?{dataset:{agentSocialDocument:id,agentSocialPost:post}}:null}});assert.equal(f.requests.length,1);assert.deepEqual(f.requests[0].args,{job_id:id,post_id:post});
});
test('previous-stop and occupied-profile receipts do not claim a fresh platform refusal',()=>{
 for(const [code,expected]of [['blocked_previous_browser_stop',/此前暂停记录.*未重新搜索/],['profile_in_use',/会话正在占用/]]){const f=fixture(),value=job({status:'blocked',failure_codes:[code]});f.track(value);assert.match(f.run('workspaceAgentReceiptHtml(result)'),expected);assert.match(f.run('workspaceAgentMessage(result)'),expected);assert.doesNotMatch(f.run('workspaceAgentReceiptHtml(result)'),/暂不允许继续访问/)}
});
test('an actually observed search_result detail route stays readable without inventing explore provenance',async()=>{
 const row=summary({source_url:`https://www.xiaohongshu.com/search_result/${post}`});const f=fixture(async()=>({record:{...row,body:'已观察详情路由正文'}})),card=f.card();f.track(job({status:'completed',result_available:true,records:[row]}));assert.match(f.run('workspaceAgentReceiptHtml(result)'),/search_result/);await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/已观察详情路由正文/);
});
test('a changed saved-body hash cannot replace the advertised captured version',async()=>{
 const f=fixture(async()=>({record:summary({body:'WRONG-VERSION',body_hash:'c'.repeat(64)})})),card=f.card();f.track(job({status:'completed',result_available:true,records:[summary()]}));await f.run(`workspaceAgentOpenSocialDocument('${id}','${post}')`);assert.match(card.innerHTML,/文字回执暂未读出/);assert.doesNotMatch(card.innerHTML,/WRONG-VERSION/);
});
