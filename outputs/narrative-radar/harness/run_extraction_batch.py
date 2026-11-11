"""Small frozen news development batch through the actual pinned Harness SDK."""
import argparse
import hashlib
import importlib.metadata
import json
import sys
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from harness.run_qa import load_config, models_for, parse_answer, redact
from backend.text.corpus import load_corpus, eligible_at
from backend.text.extraction_v02 import Extraction, GatedExtraction, compile_candidate
from backend.narratives.discovery import RelationGate, validate_gate, compile_discovery
from text_service import create_server


def bounded_turn(harness,prompt,session_id,deadline=120):
    box={};done=threading.Event()
    def invoke():
        try:box['result']=harness.run(prompt,session_id=session_id)
        except Exception as exc:box['error']=exc
        finally:done.set()
    thread=threading.Thread(target=invoke,daemon=True);thread.start()
    if not done.wait(deadline):
        harness.close();thread.join(5)
        raise TimeoutError('Whole extraction turn deadline; runtime closed')
    if 'error' in box:raise box['error']
    return box['result']


def validate_inputs(selection,entries,documents,scope,output_root):
    needs_private=selection.get('private_outputs_required',False) or any(
        documents[e['doc_id']].get('extraction_scope')=='captured_provider_text_development' for e in entries)
    if needs_private and (output_root is None or not Path(output_root).resolve().is_relative_to((ROOT/'.private-social').resolve())):
        raise ValueError('Social provider-field development inputs/outputs must remain private')
    for e in entries:
        d=documents[e['doc_id']]
        if d['platform'] not in selection.get('allowed_platforms',['news']) or not eligible_at(d,scope['as_of'],False)[0]:
            raise ValueError('Item outside the selected dated text scope')
        if d['body_hash']!=e['body_hash']:
            raise ValueError('Preregistered body version differs')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--ids',nargs='*',default=None)
    parser.add_argument('--limit',type=int,default=10)
    parser.add_argument('--selection',type=Path,default=ROOT/'config/extraction_development_batch_v01.json')
    parser.add_argument('--corpus',type=Path,default=ROOT/'data/text/documents.jsonl')
    parser.add_argument('--scope',type=Path,default=ROOT/'config/retrieval_scope.json')
    parser.add_argument('--index',type=Path,default=ROOT/'data/retrieval/knowledge.sqlite')
    parser.add_argument('--relation-gate',action='store_true')
    parser.add_argument('--output-root',type=Path,default=None)
    parser.add_argument('--reuse-gates',type=Path,default=None,help='Explicitly reuse saved validated first-step outputs for structural repairs')
    args=parser.parse_args()
    if not 1<=args.limit<=10:raise ValueError('Small development batches contain 1 to 10 documents')
    from deepseek_harness import DeepSeekHarness
    versions={n:importlib.metadata.version(n) for n in ['deepseek-harness-sdk','deepseek-harness-runtime-bin']}
    if set(versions.values())!={'0.1.5rc1'}:raise ValueError('Pinned Harness distributions required')
    selection=json.loads(args.selection.read_text(encoding='utf-8'))
    entries=selection['documents']
    if args.ids:
        ids=set(args.ids)
        if not ids<={d['doc_id'] for d in entries}:raise ValueError('Only preregistered development items allowed')
        entries=[d for d in entries if d['doc_id'] in ids]
    entries=entries[:args.limit]
    documents=load_corpus(args.corpus)
    scope=json.loads(args.scope.read_text(encoding='utf-8'))
    if args.reuse_gates and not args.relation_gate:
        raise ValueError('Saved gate reuse requires the two-step contract')
    validate_inputs(selection,entries,documents,scope,args.output_root)
    config=load_config(ROOT/'harness/.env.local');secret=config['DEEPSEEK_API_KEY']
    models=models_for(config);model=config.get('DEEPSEEK_MODEL') or 'deepseek-flash'
    if model not in models:raise ValueError('Model not available in this account')
    system=(ROOT/'prompts/extraction_candidate_v02.txt').read_text(encoding='utf-8')
    if args.relation_gate:
        system += '\n本会话使用两步门控契约：第二步causal_edges只能0–2条，support_type只能explicit；隐含/无明确解释则空列表并说明。所有字段严格按本轮schema，禁止新增字段。不把已经筛选出的并列/目的/证据论证改成因果。保留条件和预测期限，不用背景常识补原因。\n'
    methods=json.loads((ROOT/'research/extraction_method_basis_v01.json').read_text(encoding='utf-8'))
    method_prompt=[{k:n[k] for k in ('claim_id','citekey','source_version_id','pdf_pages','section','SOURCE CLAIM','OUR INFERENCE')}
        for n in methods['scoped_notes']]
    out=(args.output_root or ROOT/'artifacts/extraction')/('batch-'+uuid.uuid4().hex[:12]);out.mkdir(parents=True)
    (out/'system_prompt.txt').write_text(system,encoding='utf-8')
    manifest={'stage':'real_Harness_small_text_extraction_development_only','relation_gate_enabled':args.relation_gate,
        'gated_output_contract':'gated-explicit-at-most-two-v0.1' if args.relation_gate else None,
        'reuse_gate_directory':str(args.reuse_gates) if args.reuse_gates else None,
        'recorded_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),'versions':versions,
        'model':model,'reasoning_effort':'off','per_request_max_tokens':6000,'selection':entries,
        'selection_hash':hashlib.sha256(json.dumps(selection,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
        'system_prompt_sha256':hashlib.sha256(system.encode()).hexdigest(),
        'method_basis_hash':hashlib.sha256((ROOT/'research/extraction_method_basis_v01.json').read_bytes()).hexdigest(),
        'component_hashes':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in
            (ROOT/'backend/text/extraction_v02.py',ROOT/'harness/run_extraction_batch.py',ROOT/'harness/retrieval-tools.mjs')},
        'scope':scope,'human_gold':False,'A_S_G_enabled':False,'results':[]}
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    for entry in entries:
        doc=documents[entry['doc_id']]
        if doc['platform'] not in selection.get('allowed_platforms',['news']) or not eligible_at(doc,scope['as_of'],False)[0]:
            raise ValueError('Item outside the selected dated text scope')
        if doc['body_hash'] != entry['body_hash']:
            raise ValueError('Preregistered body version differs')
        dest=out/doc['doc_id'].replace(':','-');dest.mkdir()
        session_id=out.name+'-'+dest.name
        server=create_server(documents,scope,session_id,index_path=args.index)
        serving=threading.Thread(target=server.serve_forever,daemon=True);serving.start()
        patch=dest/'finance.resolved.patch.yml'
        patch.write_text((ROOT/'harness/finance.patch.yml').read_text(encoding='utf-8').replace(
            '__PLUGIN_PATH__',json.dumps((ROOT/'harness/retrieval-tools.mjs').as_posix(),ensure_ascii=False)),encoding='utf-8')
        payload={'task':'Extract only the provided captured text field, respecting its completeness metadata. This is a development example, not a held-out evaluation.',
            'document':doc,'scope':scope,'schema':(GatedExtraction if args.relation_gate else Extraction).model_json_schema(),
            'method_cards_not_verbatim_paper_quotes':method_prompt,
            'instruction':'所采文字字段已提供，直接抽取，不需要检索工具；不得引入别篇、图片、外链或编辑前内容。正文完整性未知时仅就已采文字提出候选，不认证全文完整。不要返回输入元数据或schema描述。'}
        prompt=json.dumps(payload,ensure_ascii=False)
        (dest/'input.json').write_text(prompt,encoding='utf-8')
        harness=DeepSeekHarness(dsh_home=str(ROOT/'.harness-home'),profile='narrative-radar',cwd=str(ROOT),
            model=model,provider='deepseek-official',api_key=secret,base_url=config['DEEPSEEK_BASE_URL'],
            reasoning_effort='off',max_tokens=6000,patches=(str(patch),),initialize_timeout_seconds=30,
            request_timeout_seconds=30,shutdown_timeout_seconds=3,
            env={'NARRATIVE_TOOL_ENDPOINT':f'http://127.0.0.1:{server.server_port}',
                'NARRATIVE_TRACE_PATH':str(dest/'tool_receipts.jsonl'),
                'NARRATIVE_INVENTORY_PATH':str(dest/'tool_inventory.json'),
                'DSH_SYSTEM_PROMPT':system,'DSH_TELEMETRY_MODE':'DISABLED'})
        report={'doc_id':doc['doc_id'],'body_hash':doc['body_hash'],'url':doc['url'],
            'input_sha256':hashlib.sha256(prompt.encode()).hexdigest(),'model_turn_completed':False,
            'structural_quote_checks_passed':False,'semantic_status':'not_reviewed','model_usage':[]}
        started=time.monotonic()
        try:
            harness.start()
            if args.relation_gate:
                gate_prompt=json.dumps({'task':'先区分因果解释、并列、目的、定义、证据论证、合同触发和不确定关系。只筛与半导体/AI相关的至多4片段，隐含关系不自动算显式因果。“即便/虽然...仍/依旧”是让步，不把让步条件猜成行为原因。quote必须从body逐字复制唯一连续片段，保留原文换行（JSON中写\\n）、标点和第一人称，不改写“自己本身”为“自身”、不把相邻段落粘成一句。仅所采文字字段已提供，不检索，不补图片/外链/历史编辑内容，不认证全文完整。',
                    'document':doc,'schema':RelationGate.model_json_schema()},ensure_ascii=False)
                (dest/'gate_input.json').write_text(gate_prompt,encoding='utf-8')
                if args.reuse_gates:
                    prior=args.reuse_gates/dest.name
                    prior_input=json.loads((prior/'gate_input.json').read_text(encoding='utf8'))
                    if prior_input['document']!=doc:
                        raise ValueError('Reused gate belongs to a different document/availability version')
                    gate_text=(prior/'gate_raw.txt').read_text(encoding='utf8')
                    gate=validate_gate(parse_answer(gate_text),doc)
                    (dest/'gate_raw.txt').write_text(gate_text,encoding='utf8')
                    report.update(gate_usage=[],gate_model_turn_this_batch=False,
                        reused_gate_source=str(prior),reused_gate_raw_sha256=hashlib.sha256(gate_text.encode()).hexdigest(),
                        reused_gate_input_sha256=hashlib.sha256((prior/'gate_input.json').read_bytes()).hexdigest())
                else:
                    gate_result=bounded_turn(harness,gate_prompt,session_id+'-gate')
                    (dest/'gate_raw.txt').write_text(redact(gate_result.final_response,secret),encoding='utf-8')
                    report['gate_usage']=[e['data'].get('usage') for e in gate_result.events if e.get('type')=='assistant/message']
                    report['gate_model_turn_this_batch']=True
                    if gate_result.finish_reason!='completed':raise ValueError('Relation gate incomplete')
                    gate=validate_gate(parse_answer(gate_result.final_response),doc)
                (dest/'gate.json').write_text(json.dumps(gate,ensure_ascii=False,indent=2),encoding='utf-8')
                payload.update(relation_gate=gate,instruction='只从第一步causal_explanation片段提取显式因果，最多2条；隐含保留弃权。情绪/对象语气另在所采文字寻找，不能受有无因果限制。转帖中的原作者与回复者分别归属，不把口号、谨慎劝告、价格方向和亏损自动当情绪；不推测账号身份。仅所采文字字段已提供，不检索，不补图片/外链/历史编辑内容，不认证全文完整。')
                prompt=json.dumps(payload,ensure_ascii=False)
                (dest/'input.json').write_text(prompt,encoding='utf-8')
                report['input_sha256']=hashlib.sha256(prompt.encode()).hexdigest()
            result=bounded_turn(harness,prompt,session_id)
            (dest/'model_raw.txt').write_text(redact(result.final_response,secret),encoding='utf-8')
            report['finish_reason']=result.finish_reason
            report['model_usage']=[e['data'].get('usage') for e in result.events if e.get('type')=='assistant/message']
            if result.finish_reason!='completed':raise ValueError('Model turn incomplete')
            report['model_turn_completed']=True
            raw=parse_answer(result.final_response)
            (dest/'model_raw.json').write_text(json.dumps(raw,ensure_ascii=False,indent=2),encoding='utf-8')
            if args.relation_gate:
                GatedExtraction.model_validate(raw)
            compiled=compile_candidate(raw,doc,scope)
            if doc.get('extraction_scope')=='captured_provider_text_development':
                compiled.update(extraction_scope=doc['extraction_scope'],body_complete=False,
                    formal_quote_eligible=False,quote_check_scope='exact_substrings_of_captured_provider_field_only')
            if args.relation_gate:
                compile_discovery({'schema_version':'narrative-discovery-v0.1','causal_edges':raw['causal_edges'],
                                   'abstention_reasons':raw['abstention_reasons']},gate,doc,scope)
                compiled.update(discovery_schema='narrative-discovery-v0.1',gate_schema='narrative-relation-gate-v0.1',
                                semantic_gate_automatically_certified=False)
            (dest/'candidate.json').write_text(json.dumps(compiled,ensure_ascii=False,indent=2),encoding='utf-8')
            report.update(structural_quote_checks_passed=True,quote_checks=compiled['quote_checks_passed'],
                causal_edges=len(compiled['causal_edges']),object_tones=len(compiled['object_tones']),
                affect_references=len(compiled['affect_references']),narrative_status=compiled['narrative_status'],
                affect_status=compiled['affect_status'])
        except Exception as exc:
            report['error']={'type':type(exc).__name__,'message':redact(exc,secret)}
        finally:
            harness.close();server.shutdown();server.server_close();serving.join(3)
            report.update(elapsed_seconds=round(time.monotonic()-started,2),
                runtime_reaped=harness.client._proc is None,service_closed=server.fileno()==-1 and not serving.is_alive(),
                actual_tool_calls=len(server.tool.audit))
            (dest/'report.json').write_text(redact(json.dumps(report,ensure_ascii=False,indent=2),secret),encoding='utf-8')
        manifest['results'].append(report)
        (out/'manifest.json').write_text(redact(json.dumps(manifest,ensure_ascii=False,indent=2),secret),encoding='utf-8')
        print(json.dumps({'doc_id':doc['doc_id'],'valid':report['structural_quote_checks_passed'],
            'edges':report.get('causal_edges'),'affect':report.get('affect_references'),
            'error':report.get('error')},ensure_ascii=False),flush=True)
    print(json.dumps({'output':str(out),'processed':len(entries),'valid':sum(r['structural_quote_checks_passed'] for r in manifest['results'])},ensure_ascii=False))


if __name__=='__main__':main()
