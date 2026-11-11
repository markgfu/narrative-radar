const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const base=path.join(__dirname,'..'),value=JSON.parse(fs.readFileSync(path.join(base,'artifacts/product-20261015-v36-metric-evidence/actual_public_evidence.json'),'utf8'));
const c=vm.createContext({Date,JSON,Set,Map,Array,Object,Number,Error});vm.runInContext(fs.readFileSync(path.join(base,'frontend/metric-evidence.js'),'utf8'),c);c.actual=value;
const html=vm.runInContext('metricEvidencePanelHTML(actual)',c);
test('actual pinned public payload has four correctly identified original sources and five admitted two disabled cards',()=>{
  assert.equal(vm.runInContext('metricEvidencePayloadValid(actual,actual.watch_id)',c),true);assert.equal(value.registry_sha256,'fa9ac8373e3a303da6f47a86a951abfceb702d7279356896814ac85ad69c0989');assert.equal(Object.values(value.metrics).filter(metric=>metric.enabled).length,5);assert.deepEqual(Object.entries(value.metrics).filter(([,metric])=>!metric.enabled).map(([id])=>id),['mixed_share','conditional_share']);assert.equal(new Set(Object.values(value.metrics).flatMap(metric=>metric.evidence.map(source=>source.source_id))).size,4);
  assert.match(html,/NBER Working Paper 21633, October 2015/);assert.match(html,/非2016年QJE最终版PDF/);assert.match(html,/非2009年期刊文章/);assert.match(html,/非经济学或金融顶刊/);assert.match(html,/2024 Journal of Finance VOR/);
});
test('actual seven rendered cards expose exact original definitions locations project denominator rules and adaptation limits',()=>{
  assert.equal((html.match(/data-metric-evidence-card=/g)||[]).length,7);assert.equal((html.match(/方法依据已核 · 仍须检查本批数据/g)||[]).length,5);assert.equal((html.match(/暂不新增计算/g)||[]).length,2);assert.equal((html.match(/M3 中文测量 · 未通过/g)||[]).length,7);assert.equal((html.match(/M4 ETF研究 · 未通过/g)||[]).length,7);
  for(const metric of Object.values(value.metrics)){c.metric=metric;const card=vm.runInContext('metricEvidenceCardHTML(metric,metric.metric_id)',c);assert.match(card,/PDF页码/);assert.match(card,/原刊页码/);assert.match(card,/章节／公式位置/);assert.match(card,/原始公式或操作/);assert.match(card,/采样范围/);assert.match(card,/缺失规则/);assert.match(card,/复核者/);assert.match(card,/实际复核时间/);assert.ok(card.includes(metric.formula));for(const source of metric.evidence)assert.ok(card.includes(source.source_pdf_sha256));}
});
test('actual source explanations keep original formulas distinct from project ratios and do not expose local document paths',()=>{
  assert.match(html,/不是作者支持占比/);assert.match(html,/不是EPU指数/);assert.match(html,/不存在已核验的原文二元文档T\/N公式/);assert.match(html,/&lt;mod,pol&gt;/);assert.match(html,/未取得的附录IA.3/);assert.doesNotMatch(html,/C:\\|\.private-social|card_path|api_key|auth_token|<mod,pol>/);
});
test('each actual card renders independently with the same seven-entry validated registry identity',()=>{for(const id of Object.keys(value.metrics)){c.selected=id;const card=vm.runInContext('metricEvidencePanelHTML(actual,selected)',c);assert.equal((card.match(/data-metric-evidence-card=/g)||[]).length,1);assert.ok(card.includes(`data-metric-evidence-card="${id}"`));assert.ok(card.includes(value.registry_version))}});
