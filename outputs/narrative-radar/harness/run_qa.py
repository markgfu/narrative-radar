"""One isolated, bounded real Harness session over the existing read-only index."""
import argparse
import hashlib
import html
import importlib.metadata
import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.text.corpus import load_corpus
from text_service import create_server


def load_config(path):
    values = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if '=' not in line:
            raise ValueError('Invalid local configuration line')
        key, value = line.split('=', 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    if not values.get('DEEPSEEK_API_KEY'):
        raise ValueError('Fill DEEPSEEK_API_KEY in harness/.env.local')
    if values.get('DEEPSEEK_BASE_URL') != 'https://api.deepseek.com':
        raise ValueError('This runner is configured for the official DeepSeek endpoint')
    return values


def redact(message, secret):
    return re.sub(r'\bsk-[A-Za-z0-9_-]+', '[REDACTED]', str(message).replace(secret, '[REDACTED]'))


def models_for(config):
    req = urllib.request.Request(config['DEEPSEEK_BASE_URL'] + '/models',
        headers={'Authorization': 'Bearer ' + config['DEEPSEEK_API_KEY']})
    with urllib.request.urlopen(req, timeout=25) as response:
        return [item['id'] for item in json.load(response)['data']]


def parse_answer(text):
    value = text.strip()
    if value.startswith('```'):
        value = re.sub(r'^```(?:json)?\s*', '', value)
        value = re.sub(r'\s*```$', '', value)
    return json.loads(value)


def validate_answer(answer, receipts):
    """Check retrieved citations mechanically; semantic claim support remains reviewed separately."""
    if not isinstance(answer.get('answer_chinese'), str) or not re.search('[\u4e00-\u9fff]', answer['answer_chinese']):
        raise ValueError('A Chinese answer is required')
    citations = answer.get('evidence_citations', [])
    if len(citations) < 2:
        raise ValueError('At least two evidence citations are required')
    if len({c.get('item_id') for c in citations}) != len(citations):
        raise ValueError('Evidence citations must refer to distinct items')
    returned = []
    for receipt in receipts:
        result = receipt['result']
        if receipt['tool'] == 'get_passage':
            returned.append(result)
        else:
            returned.extend(result.get('items', []))
    checks = []
    for citation in citations:
        matches = [item for item in returned if item.get('item_id') == citation.get('item_id')
            and item.get('body_hash') == citation.get('body_hash') and item.get('library') == 'evidence']
        match = next((item for item in matches if all(
            citation.get(k) == item['citation'].get(k) for k in ('quote', 'start', 'end'))
            and citation.get('url') == item.get('url')), None)
        if match is None:
            raise ValueError('An answer citation does not match an actual retrieved passage')
        # Require a get_passage recovery, not only a search snippet.
        if not any(r['tool'] == 'get_passage' and r['result'].get('item_id') == citation['item_id']
            and r['result'].get('body_hash') == citation['body_hash']
            and all(r['result']['citation'].get(k) == citation.get(k) for k in ('quote','start','end'))
            for r in receipts):
            raise ValueError('Cited evidence must be recovered with get_passage')
        checks.append({'item_id': citation['item_id'], 'exact_retrieved_quote': True,
            'body_hash': citation['body_hash'], 'start': citation['start'], 'end': citation['end']})
    if not any(r['tool'] == 'search_methods' for r in receipts):
        raise ValueError('The methods tool was not actually called')
    method_items = {item['item_id']: item for r in receipts if r['tool'] == 'search_methods'
        for item in r['result'].get('items',[])}
    method_ids = answer.get('method_item_ids', [])
    if not method_ids or not all(item_id in method_items for item_id in method_ids):
        raise ValueError('Method references must identify actually retrieved method items')
    if len(receipts) > 6:
        raise ValueError('Tool budget exceeded')
    return {'citation_checks': checks, 'tool_calls': len(receipts),
        'method_references': [method_items[item_id] for item_id in dict.fromkeys(method_ids)],
        'mechanical_citation_checks_passed': True, 'semantic_support_automatically_certified': False}


DEFAULT_QUESTION = ('请研究159995半导体ETF候选新闻中的“AI需求带动半导体设备需求”解释。'
    '找出两条有原文依据的相关解释，保留谁提出、预测或条件性表述，说明事实、情绪与因果叙事的区别。'
    '这些材料能否证明ETF将上涨，或计算叙事关注占比？请用中文回答并给出可定位原文引用。')
OUTPUT_RULES = '''
本轮必须先调用search_evidence（limit=3），再调用search_methods（limit=2），
对两条拟引用新闻分别调用get_passage，合计最多6次，不要重复检索无关主题。
每条引用原样恢复搜索结果的片段：直接使用其start/end/body_hash，避免自行计算偏移。
只返回JSON对象，不加代码围栏：
{"answer_chinese":"不超过500字的中文回答，新闻主张以[E1]、[E2]标注；披露两个截止时点，说明转述和限制。",
"evidence_citations":[{"label":"E1","item_id":"...","body_hash":"...","start":0,"end":1,"quote":"...","url":"..."}],
"method_basis":"说明实际检索到的方法卡或项目规则的作用、item_id/claim_id及版本页锚（若有）；不是论文逐字原文。",
"method_item_ids":["实际检索到的item_id"],
"limitations":["..."]}
原文、hash、URL和偏移必须来自实际工具结果。不得根据背景知识补充新闻因果链。
book_start/book_end是手册字符偏移，绝不是页码；body quote.start/end是正文字符偏移。
方法依据只用item_id引用，版本和位置由程序附上，不要自行写文件路径或把偏移称作页码。
“AI需求→设备需求”与“海外AI股票表现→国内市场回调”是不同因果解释，不是同一叙事的正负立场。
若仅找到一条直接相关解释，明确一条直接、另一条间接/不同机制；不能凑成两条直接证据。
没有明确“若/如果”等原文条件时，不强行称为条件句。预测和已实现的报道分别保留。
涨跌、成交、资金流入数据是报道的行情/资金事实候选，不等于投资者情绪；“重挫”等措辞最多反映文本语气。
两条新闻提及其他ETF时，明确不能直接推断159995，不跨文本拼因果链。
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true', help='Boot and discover tools, without a model turn')
    parser.add_argument('--question', default=DEFAULT_QUESTION)
    parser.add_argument('--deadline', type=int, default=180)
    args = parser.parse_args()
    if not 30 <= args.deadline <= 240:
        raise ValueError('Deadline must be 30 to 240 seconds')
    config = load_config(ROOT / 'harness/.env.local')
    secret = config['DEEPSEEK_API_KEY']
    out = ROOT / 'artifacts/harness' / ('run-' + uuid.uuid4().hex[:12])
    out.mkdir(parents=True)
    harness = server = None
    thread = None
    report = {'stage': 'real_harness_readonly_retrieval', 'model_turn_requested': not args.check,
        'model_turn_completed': False, 'A_S_G_enabled': False, 'live_trading_enabled': False}
    started = time.monotonic()
    try:
        from deepseek_harness import DeepSeekHarness
        from deepseek_harness_runtime import bundled_runtime_path
        versions = {n: importlib.metadata.version(n) for n in
            ('deepseek-harness-sdk', 'deepseek-harness-runtime-bin')}
        if set(versions.values()) != {'0.1.5rc1'}:
            raise ValueError('This integration is pinned to SDK/runtime 0.1.5rc1')
        available = models_for(config)
        model = config.get('DEEPSEEK_MODEL') or ('deepseek-flash' if 'deepseek-flash' in available else available[0])
        if model not in available:
            raise ValueError('Configured model was not returned by the account model endpoint')
        scope = json.loads((ROOT / 'config/retrieval_scope.json').read_text(encoding='utf-8'))
        session_id = out.name
        server = create_server(load_corpus(ROOT / 'data/text/documents.jsonl'), scope, session_id,
            index_path=ROOT / 'data/retrieval/knowledge.sqlite')
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        home = ROOT / '.harness-home'
        if not (home / 'profiles/narrative-radar/package.json').exists():
            import os
            child_env = dict(os.environ, DSH_HOME=str(home))
            subprocess.run([str(bundled_runtime_path()), '--profile', 'narrative-radar',
                '--from-default-profile', 'sdk-minimal', '--dump-default-config'], env=child_env,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30, check=True)
        trace_path = out / 'tool_receipts.jsonl'
        inventory_path = out / 'tool_inventory.json'
        patch = out / 'finance.resolved.patch.yml'
        patch.write_text((ROOT / 'harness/finance.patch.yml').read_text(encoding='utf-8').replace(
            '__PLUGIN_PATH__', json.dumps((ROOT / 'harness/retrieval-tools.mjs').as_posix(), ensure_ascii=False)), encoding='utf-8')
        instructions = (ROOT / 'prompts/retrieval_answering.txt').read_text(encoding='utf-8')
        (out / 'system_prompt.txt').write_text(instructions, encoding='utf-8')
        report['system_prompt_sha256'] = hashlib.sha256(instructions.encode('utf-8')).hexdigest()
        report['integration_file_hashes'] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (ROOT / 'harness/run_qa.py', ROOT / 'harness/retrieval-tools.mjs', ROOT / 'harness/finance.patch.yml')}
        harness = DeepSeekHarness(dsh_home=str(home), profile='narrative-radar', cwd=str(ROOT),
            model=model, provider='deepseek-official', api_key=secret, base_url=config['DEEPSEEK_BASE_URL'],
            max_tokens=6000, reasoning_effort='low', patches=(str(patch),),
            initialize_timeout_seconds=30, request_timeout_seconds=30, shutdown_timeout_seconds=3,
            env={'NARRATIVE_PLUGIN_PATH': str(ROOT / 'harness/retrieval-tools.mjs'),
                'NARRATIVE_TOOL_ENDPOINT': f'http://127.0.0.1:{server.server_port}',
                'NARRATIVE_TRACE_PATH': str(trace_path), 'NARRATIVE_INVENTORY_PATH': str(inventory_path),
                'DSH_SYSTEM_PROMPT': instructions, 'DSH_TELEMETRY_MODE': 'DISABLED'})
        harness.start()
        inventory = json.loads(inventory_path.read_text(encoding='utf-8'))
        report.update(versions=versions, model=model, available_models=available,
            reasoning_effort='low', per_request_max_tokens=6000,
            runtime_sha256=hashlib.sha256(bundled_runtime_path().read_bytes()).hexdigest(),
            tool_inventory=inventory, initialize_passed=True, scope=scope)
        print(json.dumps({'harness_started': True, 'model': model, **inventory}, ensure_ascii=False), flush=True)
        if not args.check:
            prompt = args.question + '\n研究范围：' + json.dumps(scope, ensure_ascii=False) + OUTPUT_RULES
            (out / 'question.txt').write_text(prompt, encoding='utf-8')
            box = {}
            done = threading.Event()
            def turn():
                try:
                    box['result'] = harness.run(prompt, session_id=session_id)
                except Exception as exc:
                    box['error'] = exc
                finally:
                    done.set()
            worker = threading.Thread(target=turn, daemon=True)
            worker.start()
            if not done.wait(args.deadline):
                harness.close()
                worker.join(5)
                raise TimeoutError('Whole-session deadline exceeded; runtime closed')
            if 'error' in box:
                raise box['error']
            result = box['result']
            (out / 'answer_raw.txt').write_text(redact(result.final_response, secret), encoding='utf-8')
            report['finish_reason'] = result.finish_reason
            # Export event identity, tool activity and usage, without internal reasoning streams.
            export_events = [dict(e, data={k:v for k,v in e.get('data',{}).items() if k not in ('message','stream')})
                if e.get('type') in ('assistant/message','assistant/attempt','tool/result') else e for e in result.events]
            (out / 'events.json').write_text(redact(json.dumps(export_events, ensure_ascii=False, indent=2), secret), encoding='utf-8')
            report['model_usage_per_completed_message'] = [e['data'].get('usage') for e in result.events if e.get('type') == 'assistant/message']
            if result.finish_reason != 'completed':
                raise ValueError('Harness did not complete the model turn')
            receipts = [json.loads(line) for line in trace_path.read_text(encoding='utf-8').splitlines()]
            answer = parse_answer(result.final_response)
            validation = validate_answer(answer, receipts)
            (out / 'answer.json').write_text(redact(json.dumps(answer, ensure_ascii=False, indent=2), secret), encoding='utf-8')
            report.update(model_turn_completed=True, validation=validation,
                completed_assistant_messages=sum(e.get('type') == 'assistant/message' for e in result.events),
                tool_audit=server.tool.audit)
            body = '<h1>叙事雷达：真实 Harness 中文问答</h1><p>' + html.escape(answer['answer_chinese']).replace('\n','<br>') + '</p>'
            for c in answer['evidence_citations']:
                body += '<h2>' + html.escape(c['label']) + '</h2><blockquote>' + html.escape(c['quote']) + '</blockquote>'
                body += '<p><a href="' + html.escape(c['url'], quote=True) + '">来源原文</a></p><pre>' + html.escape(json.dumps(c,ensure_ascii=False,indent=2)) + '</pre>'
            body += '<h2>方法依据</h2><p>' + html.escape(answer['method_basis']) + '</p><h2>限制</h2><p>' + html.escape('\n'.join(answer['limitations'])).replace('\n','<br>') + '</p>'
            body += '<h2>程序附上的方法出处</h2><pre>' + html.escape(json.dumps(validation['method_references'],ensure_ascii=False,indent=2)) + '</pre>'
            (out / '问答预览.html').write_text('<!doctype html><html lang="zh"><meta charset="utf-8"><style>body{max-width:900px;margin:40px auto;font:18px/1.8 sans-serif;padding:0 20px}pre{white-space:pre-wrap;font-size:12px}blockquote{border-left:4px solid #597;padding-left:20px}</style>' + body + '</html>',encoding='utf-8')
    except Exception as exc:
        report['error'] = {'type': type(exc).__name__, 'message': redact(exc, secret)}
    finally:
        if harness is not None:
            harness.close()
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(3)
        report['elapsed_seconds'] = round(time.monotonic() - started, 2)
        report['local_service_closed'] = server is None or (server.fileno() == -1 and not thread.is_alive())
        report['runtime_process_reaped'] = harness is None or harness.client._proc is None
        (out / 'report.json').write_text(redact(json.dumps(report, ensure_ascii=False, indent=2), secret), encoding='utf-8')
    print(json.dumps({'output': str(out), 'ok': 'error' not in report,
        'model_turn_completed': report['model_turn_completed'],
        'error_type': report.get('error',{}).get('type')}, ensure_ascii=False))
    return 0 if 'error' not in report else 1


if __name__ == '__main__':
    sys.exit(main())
