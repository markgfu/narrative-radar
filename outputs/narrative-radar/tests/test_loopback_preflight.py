import importlib.util
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from backend.text.corpus import load_corpus
from text_service import create_server
from harness.run_narrative import run

ROOT = Path(__file__).resolve().parents[1]


class HealthTests(unittest.TestCase):
    def setUp(self):
        docs=load_corpus(ROOT/'data/text/documents.jsonl')
        scope=json.loads((ROOT/'config/text_scope.json').read_text(encoding='utf8'))
        self.server=create_server(docs,scope,'preflight-test')
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}/health'

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()

    def test_health_has_owned_identity_without_corpus_or_budget_use(self):
        with urlopen(self.url,timeout=3) as response:value=json.load(response)
        self.assertEqual(value,{'session_id':'preflight-test','read_only':True})
        self.assertEqual(self.server.tool.calls,0)

    def test_foreign_host_cannot_receive_health(self):
        with self.assertRaises(HTTPError):urlopen(Request(self.url,headers={'Host':'example.com'}),timeout=3)


@unittest.skipUnless(importlib.util.find_spec('deepseek_harness') and importlib.util.find_spec('deepseek_harness_runtime'),
                     'Pinned SDK/runtime environment required')
class PreflightGateTests(unittest.TestCase):
    def fake_runtime_case(self, response_kind):
        class FakeHarness:
            def __init__(self, **kwargs):
                self.env=kwargs['env'];self.client=SimpleNamespace(_proc=None)
            def start(self):
                Path(self.env['NARRATIVE_INVENTORY_PATH']).write_text(json.dumps({'registered_tools':[]}),encoding='utf8')
                session=Path(self.env['NARRATIVE_PREFLIGHT_PATH']).parent.name
                value={'ok':response_kind != 'failure','read_only':True,
                       'session_id':session if response_kind != 'wrong_session' else 'other-session'}
                Path(self.env['NARRATIVE_PREFLIGHT_PATH']).write_text(json.dumps(value),encoding='utf8')
            def close(self):self.client._proc=None
        with tempfile.TemporaryDirectory() as folder:
            docs=load_corpus(ROOT/'data/text/documents.jsonl')
            with patch('deepseek_harness.DeepSeekHarness',FakeHarness), \
                 patch('harness.run_narrative.load_config',return_value={'DEEPSEEK_API_KEY':'fixture-key-not-real','DEEPSEEK_BASE_URL':'https://example.com'}), \
                 patch('harness.run_narrative.models_for',return_value=['deepseek-flash']), \
                 patch('harness.run_narrative.output_base',return_value=Path(folder)), \
                 patch('harness.run_narrative.bounded_turn') as model:
                _, report, _=run('discover',Path(folder)/'catalog.sqlite',doc_id=next(iter(docs)),check=response_kind=='success')
                model.assert_not_called()
            self.assertEqual(report['model_turns_completed'],0)
            self.assertTrue(report['local_service_closed']);self.assertTrue(report['runtime_process_reaped'])
            return report

    def test_transport_failure_stops_before_paid_model_turn(self):
        self.assertIn('error',self.fake_runtime_case('failure'))

    def test_response_from_another_session_stops_before_model(self):
        self.assertIn('error',self.fake_runtime_case('wrong_session'))

    def test_check_mode_with_owned_response_never_calls_model(self):
        self.assertNotIn('error',self.fake_runtime_case('success'))


if __name__ == '__main__':unittest.main()
