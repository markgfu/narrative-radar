const test=require('node:test');const assert=require('node:assert/strict');
const {AttentionTracker,recommendations}=require('../frontend/attention.js');
const a={kind:'narrative',id:'a',label:'叙事A'},b={kind:'etf',id:'159995.SZ',label:'ETF'};
test('browser timers are invoked without an illegal tracker receiver',()=>{
 let callback,cancelled=false;
 const tracker=new AttentionTracker(()=>{}, {schedule:function(fn){'use strict';assert.equal(this,undefined);callback=fn;return 1},cancel:function(){'use strict';assert.equal(this,undefined);cancelled=true}});
 tracker.enter(a);tracker.leave(a);assert.equal(cancelled,true);tracker.enter(b);callback();assert.equal(tracker.last.id,b.id);
});
function fixture(){let time=0,id=0;const timers=new Map(),events=[];
 const tracker=new AttentionTracker(c=>events.push(c),{schedule:(fn,delay)=>{timers.set(++id,{fn,at:time+delay});return id},cancel:i=>timers.delete(i)});
 const tick=ms=>{time+=ms;for(const [i,t] of [...timers])if(t.at<=time){timers.delete(i);t.fn()}};
 return {tracker,timers,events,tick};}
test('commit only after the full 1000ms dwell',()=>{const f=fixture();f.tracker.enter(a);f.tick(999);assert.equal(f.events.length,0);f.tick(1);assert.equal(f.events[0].id,'a')});
test('moving between child elements does not restart a same-object timer',()=>{const f=fixture();f.tracker.enter(a);f.tick(700);f.tracker.enter({...a});f.tick(300);assert.equal(f.events.length,1)});
test('brief fly-by cannot replace the last qualified object',()=>{const f=fixture();f.tracker.enter(a);f.tick(1000);f.tracker.enter(b);f.tick(999);f.tracker.leave(b);f.tick(1);assert.equal(f.tracker.last.id,'a');assert.equal(f.events.length,1)});
test('switching targets cancels an old callback even if it was queued',()=>{const f=fixture();f.tracker.enter(a);const stale=[...f.timers.values()][0].fn;f.tracker.enter(b);stale();assert.equal(f.events.length,0);f.tick(1000);assert.equal(f.events[0].id,b.id)});
test('leaving blank space retains last committed context',()=>{const f=fixture();f.tracker.enter(a);f.tick(1000);f.tracker.leave(a);f.tick(5000);assert.equal(f.tracker.last.id,'a');assert.equal(f.events.length,1)});
test('locking suppresses recommendation changes and unlock restores latest dwell',()=>{const f=fixture();f.tracker.enter(a);f.tick(1000);f.tracker.setLocked(true);f.tracker.enter(b);f.tick(1000);assert.equal(f.events.length,1);f.tracker.setLocked(false);assert.equal(f.events.at(-1).id,b.id)});
test('ETF recommends technical data, narrative recommends papers/summary/update',()=>{assert.deepEqual(recommendations(a).map(r=>r.action),['papers','narrative_summary','narrative_update']);assert.match(recommendations(b)[0].label,/K线/);assert.match(recommendations(b)[1].question,/缺失数据/)});
test('a pending candidate stays a candidate with the same narrative-related suggestions',()=>{assert.equal(recommendations({kind:'candidate'})[1].action,'narrative_summary');assert.equal(recommendations({kind:'workspace'})[0].action,'papers')});
