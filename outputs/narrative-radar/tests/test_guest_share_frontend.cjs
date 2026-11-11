'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../frontend/guest-share.js'),'utf8');
const {quotaView,quotaText,expirationText}=require('../frontend/guest-share.js');

test('quota counts distinguish launched tasks and actual model requests',()=>{
 const value=quotaView({session_remaining:3,global_remaining:20,model_requests_remaining:12,tool_requests_remaining:60});
 assert.deepEqual(value,{session:3,shared:20,requests:12,tools:60,expiresAt:null});
 assert.match(quotaText(value),/本次访问任务余额 3 次/);
 assert.match(quotaText(value),/实际模型请求剩余 12 次/);
 assert.match(quotaText(value),/网页工具请求剩余 60 次/);
 assert.doesNotMatch(quotaText(value),/20 次完整/);
});
test('unknown quota is never displayed as zero or made-up capacity',()=>{
 const value=quotaView({session_remaining:null,global_remaining:-1,model_requests_remaining:'20'});
 assert.equal(value.session,null);assert.equal(value.shared,null);assert.equal(value.requests,null);
 assert.equal(quotaText(value),'DeepSeek 有额度，提交时由服务核验');
 assert.match(quotaText(quotaView({quota:{session_remaining:0,global_remaining:0}})),/任务额度已用完，不能再启动模型任务/);
 const exhausted=quotaText(quotaView({session_remaining:3,global_remaining:20,model_requests_remaining:0,tool_requests_remaining:0}));
 assert.match(exhausted,/实际模型总额已用完，不能再调用模型；任务余额不代表仍可调用/);
 assert.match(exhausted,/网页工具额度已用完/);
 assert.doesNotMatch(exhausted,/可启动|仍可调用模型/);
});
test('expiry is formatted only from an actual timestamp',()=>{
 assert.equal(expirationText('unknown'),null);
 assert.ok(expirationText('2026-10-20T12:00:00+08:00').includes('12:00:00'));
});
test('guest addition preserves application actions and only reads status',()=>{
 assert.doesNotMatch(source,/window\.fetch\s*=/);
 assert.doesNotMatch(source,/localStorage|sessionStorage|stopImmediatePropagation|preventDefault/);
 assert.doesNotMatch(source,/api\/agent\/act|api\/chat|method:'POST'|\.disabled\s*=|\.inert\s*=/);
 assert.match(source,/window\.fetch\('\/guest\/status'/);
 assert.match(source,/!window\.guestShare\)return/);
});
