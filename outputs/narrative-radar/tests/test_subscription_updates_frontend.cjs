'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const read=name=>fs.readFileSync(path.join(__dirname,'../frontend',name),'utf8');
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const counts={baseline_history:0,new_publication:0,historical_backfill:0,publication_time_unknown:0,publication_time_future:0,unclassified_legacy:0,revised_existing_item:0};
function fixture(){
 const context=vm.createContext({Date,JSON,Map,Set,Number,String,esc,fmt:x=>x||'未知',link:(u,l)=>`<a href="${esc(u)}">${esc(l)}</a>`,state:null,page:'subscriptions',feeds:[],brief:null,homeFeed:{items:[],counts:{narrative:0,candidate:0,subscription:0}},guarded:fn=>fn,document:{addEventListener(){}},window:{matchMedia:()=>({matches:false})}});
 for(const name of ['subscription-library.js','headlines.js','subscription-research.js'])vm.runInContext(read(name),context,{filename:name});
 return {context,run:code=>vm.runInContext(code,context),set:(key,value)=>context[key]=value};
}
test('first import feedback distinguishes the history archive from new publications',()=>{
 const f=fixture();f.set('receipt',{status:'ok',baseline_created:true,new_items:1000,new_versions:1000,update_counts:{...counts,baseline_history:1000}});
 const text=f.run('subscriptionReadSummary(receipt)');assert.match(text,/已建立订阅基线/);assert.match(text,/历史内容 1000 条/);assert.match(text,/新增更新 0 条/);assert.doesNotMatch(text,/新增更新 1000/);
 f.set('receipt',{status:'ok',new_items:5,new_versions:6,update_counts:{...counts,new_publication:1,historical_backfill:2,publication_time_unknown:2,revised_existing_item:1}});
 const later=f.run('subscriptionReadSummary(receipt)');for(const text of ['新增更新 1 条','补录旧内容 2 条','发表时间待核 2 条','已有内容修订 1 条'])assert.ok(later.includes(text));
});
test('unsuccessful or legacy receipts never fabricate zero updates or a successful new episode',()=>{
 const f=fixture();f.set('receipt',{status:'failed',update_counts:{...counts}});const failed=f.run('subscriptionReadSummary(receipt)');assert.match(failed,/读取未完成/);assert.match(failed,/未知/);assert.doesNotMatch(failed,/新增更新 0/);
 f.set('receipt',{new_items:1000,new_versions:1000});const legacy=f.run('subscriptionReadSummary(receipt)');assert.match(legacy,/分别记录/);assert.doesNotMatch(legacy,/新增更新 1000|新增更新 0/);
});
test('archive cards retain historical and uncertain items with reading and podcast playback controls',()=>{
 const f=fixture(),states=['baseline_history','new_publication','historical_backfill','publication_time_unknown','publication_time_future','unclassified_legacy'];
 f.set('library',{source:{source_id:'subscription-fixture',name:'本地测试播客',kind:'podcast',active:true,host:'example.org',update_baseline:{baseline_at:'2026-10-14T10:00:00+08:00',baseline_membership_verified:true}},total_items:6,items:states.map((subscription_state,i)=>({item_id:'item-'+i,version_id:'version-'+i,title:'节目 '+i,published_at:i===3?null:'2026-10-15T07:00:00+08:00',body_characters:20,excerpt:'已存节目介绍',can_play:true,subscription_state,latest_version_is_revision:i===1}))});
 f.run('sourceDesk.value=library');const html=f.run('subscriptionLibraryHtml()');assert.match(html,/已收录 6 条/);for(const text of ['首次导入 · 历史内容','订阅后新发布 · 已有内容修订','补录旧内容','发表时间待核','未来发表时间待核','历史分类待核'])assert.ok(html.includes(text));assert.equal((html.match(/data-podcast-play=/g)||[]).length,6);assert.equal((html.match(/data-subscription-article=/g)||[]).length,12);assert.match(html,/基线后新发布的内容才进入首页/);assert.match(html,/首次内容基线 2026-10-14/);
});
test('library classification labels and reasons do not inject markup',()=>{
 const f=fixture();f.set('item',{subscription_state:'<script>alert(1)</script>',latest_version_is_revision:true});const label=f.run('subscriptionItemStatus(item)');assert.equal(label,'更新分类待核 · 已有内容修订');
});
test('headlines explain the historical baseline and only new publications are named updates',()=>{
 const f=fixture();f.set('item',{kind:'subscription',feed_kind:'podcast',is_subscription_update:false});assert.equal(f.run('headKind(item)'),'播客内容');f.run('item.is_subscription_update=true');assert.equal(f.run('headKind(item)'),'播客更新');
 const empty=f.run('renderSubscriptionUpdates()');assert.match(empty,/还没有订阅后的新发布/);assert.match(empty,/历史内容仍可在信源中阅读/);
 f.set('homeFeed',{items:[{kind:'subscription',id:'item-new',version_id:'v2',title:'今天新一期',summary:'节目介绍',source_name:'本地测试播客',feed_kind:'podcast',is_subscription_update:true,published_at:'2026-10-15T07:00:00+08:00',updated_at:'2026-10-16T12:00:00+08:00',update_observed_at:'2026-10-15T10:00:00+08:00',latest_version_is_revision:true}],counts:{subscription:1,narrative:0,candidate:0}});
 const html=f.run('renderSubscriptionUpdates()');assert.match(html,/更新收录 2026-10-15T10:00/);assert.doesNotMatch(html,/2026-10-16T12:00/);const hero=f.run('renderHeadlineHero()');assert.match(hero,/已有版本修订/);assert.match(hero,/修订不另计为新一期/);
});
test('new, explicit library and previously saved brief windows remain distinct',()=>{
 const f=fixture();f.set('current',{window_basis:'new_publication_after_first_successful_baseline_observed_in_window'});assert.equal(f.run('personalWindowLabel(current)'),'订阅后新发布');assert.match(f.run('personalWindowNote(current)'),/历史导入.*不自动纳入/);
 f.set('current',{window_basis:'explicit_saved_library_selection_not_subscription_updates'});assert.match(f.run('personalWindowNote(current)'),/主动选择.*不计为本期订阅更新/);
 f.set('current',{window_basis:'first_observed_or_revised_in_personal_pool_not_publication_date',historical_saved_scope:true});assert.match(f.run('personalWindowLabel(current)'),/旧口径/);assert.match(f.run('personalWindowNote(current)'),/保留原范围/);
 const preview={cadence:'daily',window_basis:'new_publication_after_first_successful_baseline_observed_in_window',window_item_count:0,items:[],item_choices:[],selected_body_characters:0,omitted_item_count:0,coverage:[],can_generate:false};f.set('preview',preview);f.run('personalDesk.preview=preview');const html=f.run('personalResearchPanel()');assert.match(html,/本日订阅后新发布 0 条/);assert.match(html,/首次历史内容.*不会自动算作新增更新/);assert.match(html,/尚未调用模型/);
});
test('the independent subscription reader uses the same receipt categories',()=>{
 const html=read('subscriptions.html'),scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];assert.equal(scripts.length,1);new vm.Script(scripts[0][1]);const match=scripts[0][1].match(/function readSummary\(r\)\{[\s\S]*?\}\s+async function api/);assert.ok(match);const c=vm.createContext({Number});vm.runInContext(match[0].replace(/\s+async function api$/,''),c);c.receipt={status:'ok',baseline_created:true,update_counts:{...counts,baseline_history:20}};assert.match(vm.runInContext('readSummary(receipt)',c),/历史内容 20 条，新增更新 0 条/);assert.doesNotMatch(scripts[0][1],/r\.new_items/);
});
