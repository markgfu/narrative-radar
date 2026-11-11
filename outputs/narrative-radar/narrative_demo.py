"""Record explicit Codex adjudications for two actual saved news examples.

This is an engineering demo builder, not a generic semantic reviewer. Raw model
outputs remain intact; these review decisions are separate and not human gold.
"""
import argparse
import copy
import html
import json
from pathlib import Path
import uuid

from narrative_cli import ROOT,load_store
from backend.text.extraction_v02 import locate_quote

CONFIRM=['source_quote','causal_relation','scope_and_conditions','not_verified_ETF_effect']


def build(discovery_path):
    out=ROOT/'artifacts/narrative-lifecycle'/('demo-'+uuid.uuid4().hex[:12]);out.mkdir(parents=True)
    store=load_store(out/'catalog.sqlite')
    reviewed=json.loads((ROOT/'artifacts/extraction/review-20261013-v01/reviewed_candidates.json').read_text(encoding='utf8'))
    first=copy.deepcopy(next(x for x in reviewed if x['doc_id']=='em:202610093891087867'))
    first['causal_edges']=[first['causal_edges'][1]]
    first['causal_edges'][0]['relation_kind']='causal_explanation'
    cid=store.discover(first,'prior-actual-Harness-output-with-recorded-Codex-review')[0]
    definition={'title':'AI相关需求带动半导体设备需求','cause':'AI相关存储、逻辑与基建需求',
        'effect':'半导体设备需求增长','condition':'unspecified','horizon':'unspecified'}
    p=store.preview('register',cid,definition=definition,reason='方正证券引述明确存储、逻辑需求带动设备需求；只建行业解释档案，期限未指定。',
        reviewer='Codex 本轮演示复核',reviewer_kind='codex_demo_review')
    registration=store.confirm(p['plan_id'],CONFIRM);nid=registration['narrative_id']
    baseline=store.check(nid)
    raw=json.loads(discovery_path.read_text(encoding='utf8'))
    followup=copy.deepcopy(raw)
    edge=copy.deepcopy(raw['causal_edges'][1])
    edge.update(cause='AI基建',effect='半导体设备需求',source_chain=['本文作者','银河证券机械团队'],
        mode='affirmed',time_orientation='present',epistemic_commitment='asserted',
        relation_sign='unspecified',mechanism='N1',condition_text=None)
    body=store.documents[raw['doc_id']]['body']
    edge['evidence']=[locate_quote('AI基建持续拉动半导体设备需求',body)]
    edge['attribution_evidence']=[locate_quote('银河证券机械团队强调，AI基建持续拉动半导体设备需求',body)]
    followup.update(causal_edges=[edge],review_status='Codex_demo_review_provisional_not_human_gold')
    ledger={'source_model_candidate':str(discovery_path),'reviewer_kind':'codex_demo_review',
        'reason':'原模型把AI需求解释与SEMI销售额预测合成一条边。限定为AI基建→设备需求，归于银河证券机械团队；SEMI数据另作待核验预测，不挂到该解释来源链。',
        'original_preserved':True,'human_gold':False,'semantic_accuracy_estimated':False,
        'excluded_edge_reason':'存储供需与价格是另一目标，留在原模型候选文件，不并入设备需求主张。'}
    (out/'review_ledger.json').write_text(json.dumps(ledger,ensure_ascii=False,indent=2),encoding='utf8')
    (out/'reviewed_followup.json').write_text(json.dumps(followup,ensure_ascii=False,indent=2),encoding='utf8')
    next_id=store.discover(followup,str(out/'review_ledger.json'))[0]
    change_check=store.check(nid)
    plan=store.preview('attach',next_id,nid,relation='same_claim',
        reason='两份原文均解释AI相关需求→半导体设备需求；保留不同机构归属。都没有明示该关系期限，不把2026年销售额预测并入主张。',
        reviewer='Codex 本轮演示复核',reviewer_kind='codex_demo_review')
    attachment=store.confirm(plan['plan_id'],CONFIRM)
    plan=store.preview('revise',narrative_id=nid,definition={**definition,'title':'AI相关存储、逻辑与基建需求带动设备需求'},
        reason='名称细化到两份原文已经支持的需求范围；保留未指定条件与期限，旧版本仍可回放。',
        reviewer='Codex 本轮演示复核',reviewer_kind='codex_demo_review')
    revision=store.confirm(plan['plan_id'],CONFIRM)
    final_check=store.check(nid);repeat=store.check(nid);snapshot=store.frozen(nid)
    report={'narrative_id':nid,'database':str(out/'catalog.sqlite'),'registration':registration,
        'baseline':baseline,'new_evidence_check':change_check,'attachment':attachment,'revision':revision,
        'final_check':final_check,'unchanged_recheck':repeat,'snapshot_id':snapshot['snapshot_id'],
        'real_news_documents':2,'human_gold':False,'longitudinal_daily_collection':False,
        'demonstration':'sequential-host-discovery-and-review-of-existing-frozen-news-not-live-day-by-day-monitoring'}
    (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    (out/'dossier.json').write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf8')
    r=snapshot['record']
    body_html='<h1>'+html.escape(r['definition']['title'])+'</h1><p>已完成发现、审核建档、新证据检查、关联、版本修订与无变化复查。</p>'
    body_html+='<p>真实历史正文的工程演示；审核者为 Codex，尚非独立人工金标准。资料截止 '+html.escape(snapshot['evidence_as_of'])+'，目录建档 '+html.escape(r['first_registered_at'])+'。</p>'
    for e in r['evidence']:
        c=e['candidate'];body_html+='<h2>'+html.escape(c['title'])+'</h2><p>'+html.escape(' → '.join(c['edge']['source_chain']))+'</p>'
        body_html+=''.join('<blockquote>'+html.escape(q['quote'])+'</blockquote>' for q in c['edge']['evidence'])
        body_html+='<p><a href="'+html.escape(c['url'],quote=True)+'">原文</a> · '+html.escape(e['review']['reason'])+'</p>'
    body_html+='<h2>研究时间线</h2><ol>'
    for e in snapshot['timeline']:
        body_html+='<li>'+html.escape(e['recorded_at']+' · '+e['kind']+' · v'+str(e['version']))+'</li>'
    body_html+='</ol><p>资料覆盖不完整，活动状态保留未知；没有计算ETF收益贡献、日频叙事指标或真实因果。</p>'
    (out/'单条叙事流程预览.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{max-width:920px;margin:40px auto;padding:0 24px;font:17px/1.8 system-ui;color:#203d38;background:#f8faf5}h1{font-size:28px}h2{font-size:20px}blockquote{border-left:4px solid #96b278;padding:10px 20px;background:#edf3e7}a{color:#235e4c}</style>'+body_html+'</html>',encoding='utf8')
    return out,report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('candidate',type=Path);a=p.parse_args()
    out,report=build(a.candidate)
    print(json.dumps({'output':str(out),'narrative_id':report['narrative_id'],'database':report['database']},ensure_ascii=False))
