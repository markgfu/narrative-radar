const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const all=fs.readFileSync(path.join(__dirname,'../frontend/collection-list.js'),'utf8');
const source=all.slice(all.indexOf('function sectorNewsPublicationInstant('),all.indexOf('function sectorNewsHasWebPublication('));
const context=vm.createContext({Date,Number,Array,Object,RegExp,sectorNewsDay(value){const date=new Date(value);return Number.isFinite(date.getTime())?new Date(date.getTime()+8*3600000).toISOString().slice(0,10):''}});vm.runInContext(source,context);
const copy=value=>JSON.parse(JSON.stringify(value));
function parse(display){context.display=display;return vm.runInContext('sectorNewsEnglishPublication(display)',context)}
function valid(doc){context.doc=doc;return vm.runInContext('sectorNewsWebPublication(doc)',context)}
function doc(display='October 18, 2026 8:20 PM -0400',published_at='2026-10-19T08:20:00+08:00',timezone='UTC-04:00'){
  return {document_id:'english-source',source_kind:'machine_web_source_text',publication_contract:'sector-web-publication-machine-v1',publication_verification_status:'page_display_parsed_machine',page_search_minute_matches:null,published_date:'2026-10-19',published_at,publication_precision:'minute',source_identity_status:'source_page_reported_identity_not_independently_verified',raw_sha256:'a'.repeat(64),publication_evidence:{kind:'published',display,start:12,end:12+Array.from(display).length,timezone,raw_page_sha256:'a'.repeat(64)}};
}
test('explicit English publication offsets convert to Beijing day while keeping original source date',()=>{
  const original=doc();assert.equal(valid(original),true);assert.equal(original.publication_evidence.display,'October 18, 2026 8:20 PM -0400');assert.equal(original.published_date,'2026-10-19');
  for(const [display,stamp,precision,timezone] of [
    ['2026-10-18T18:30:14-04:00','2026-10-19T06:30:14+08:00','second','UTC-04:00'],
    ['October 19, 2026 10:20 UTC','2026-10-19T18:20:00+08:00','minute','UTC+00:00'],
    ['19 October 2026 at 2:15 PM GMT+08:00','2026-10-19T14:15:00+08:00','minute','UTC+08:00'],
    ['Oct. 19th, 2026 12:15 AM +0800','2026-10-19T00:15:00+08:00','minute','UTC+08:00'],
    ['2026-10-19T01:02Z','2026-10-19T09:02:00+08:00','minute','UTC+00:00'],
  ]){const parsed=parse(display);assert.equal(parsed.published_at,stamp,display);assert.equal(parsed.published_date,'2026-10-19',display);assert.equal(parsed.precision,precision,display);assert.equal(parsed.timezone,timezone,display);const checked=doc(display,stamp,timezone);checked.publication_precision=precision;assert.equal(valid(checked),true,display)}
});
test('English unknown timezone, calendar-only, edited and event dates cannot become publication points',()=>{
  for(const display of ['October 19, 2026','2026-10-19','October 19, 2026 10:20','2026-10-19T10:20:30','October 19, 2026 10:20 CST','Updated: October 19, 2026 10:20 UTC','Event date: 2026-10-19T10:20Z']){assert.equal(parse(display),null,display);assert.equal(valid(doc(display)),false,display)}
  const edited=doc();edited.publication_evidence.kind='edited';assert.equal(valid(edited),false);
});
test('forged offsets, metadata days, timestamps, precision, hashes and Unicode spans fail independently',()=>{
  for(const mutation of [
    value=>value.publication_evidence.timezone='UTC+00:00',
    value=>value.publication_evidence.timezone='Asia/Shanghai',
    value=>value.published_date='2026-10-18',
    value=>value.published_at='2026-10-19T08:21:00+08:00',
    value=>value.published_at='2026-10-19T00:20:00Z',
    value=>value.publication_precision='second',
    value=>value.publication_precision='day',
    value=>value.raw_sha256='b'.repeat(64),
    value=>value.publication_evidence.start++,
    value=>value.publication_evidence.end++,
  ]){const value=copy(doc());mutation(value);assert.equal(valid(value),false,mutation.toString())}
});
test('invalid calendars, leap days, twelve-hour clocks and unsupported offsets remain invalid',()=>{
  for(const display of ['2026-10-19T10:20-00:00','2026-10-19T10:20+14:30','2026-10-19T10:20+15:00','2026-10-19T25:20Z','October 19, 2026 13:20 PM UTC','2026-02-30T10:20Z','2026-02-29T10:20Z','2026-10-19T10:60Z','2026-10-19T10:20:60Z'])assert.equal(parse(display),null,display);
  assert.equal(parse('2024-02-29T10:20Z').published_at,'2024-02-29T18:20:00+08:00');
});
test('Chinese publication formats retain real date precision with no fabricated midnight',()=>{
  const current=doc('2026年10月19日',null,'Asia/Shanghai');current.publication_precision='day';assert.equal(valid(current),true);const fake=copy(current);fake.published_at='2026-10-19T00:00:00+08:00';assert.equal(valid(fake),false);const timed=doc('2026年10月19日 09:18','2026-10-19T09:18:00+08:00','Asia/Shanghai');assert.equal(valid(timed),true);timed.published_at='2026-10-19T09:19:00+08:00';assert.equal(valid(timed),false);
});
test('Markdown date punctuation unescapes only for Chinese date parsing and preserves raw display plus Unicode offsets',()=>{
  for(const [display,published_at,precision] of [['2026\\-10\\-19',null,'day'],['2026\\/10\\/19 10\\:20','2026-10-19T10:20:00+08:00','minute'],['2026\\-10\\-19 10\\:20\\:30','2026-10-19T10:20:30+08:00','second']]){const current=doc(display,published_at,'Asia/Shanghai');current.publication_precision=precision;const before=JSON.stringify(current);assert.equal(valid(current),true,display);assert.equal(JSON.stringify(current),before);const short=copy(current);short.publication_evidence.end=short.publication_evidence.start+Array.from(display.replaceAll('\\','')).length;assert.equal(valid(short),false,'offsets must count original backslashes');}
  for(const display of ['2026\\年10月19日','2026-10-19\\ 10:20','2026\\-02\\-30','更新于2026\\-10\\-19','活动日期2026\\-10\\-19']){context.display=display;assert.equal(vm.runInContext('sectorNewsChinesePublication(display)',context),null,display)}
});
