"""Reject unsupported answer citations using the real frozen retrieval snapshot."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from harness.run_qa import validate_answer, load_config, redact
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import load_corpus

ROOT = Path(__file__).resolve().parents[1]


class AnswerChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scope = json.loads((ROOT / 'config/retrieval_scope.json').read_text(encoding='utf-8'))
        tools = ResearchTools(load_corpus(ROOT / 'data/text/documents.jsonl'), scope,
            'citation-validation-test', ROOT / 'data/retrieval/knowledge.sqlite')
        search = tools.search_evidence('AI 需求 设备', limit=3)
        methods = tools.search_methods('因果叙事 关注 分母', limit=2)
        cls.receipts = [{'tool': 'search_evidence', 'result': search}, {'tool': 'search_methods', 'result': methods}]
        cls.answer = {'answer_chinese': '原文转述的解释。[E1] [E2]', 'evidence_citations': [],
            'method_item_ids': [methods['items'][0]['item_id']]}
        for i, item in enumerate(search['items'][:2]):
            c = item['citation']
            passage = tools.get_passage(item['item_id'], item['body_hash'], c['start'], c['end'])
            cls.receipts.append({'tool': 'get_passage', 'result': passage})
            cls.answer['evidence_citations'].append({'label': 'E'+str(i+1), 'item_id': item['item_id'],
                'body_hash': item['body_hash'], 'url': item['url'],
                **{k: passage['citation'][k] for k in ('quote','start','end')}})

    def test_actual_recovered_news_quotes_are_accepted(self):
        self.assertTrue(validate_answer(self.answer, self.receipts)['mechanical_citation_checks_passed'])

    def test_fabricated_quote_version_offset_or_source_is_rejected(self):
        for field, value in [('quote','没有检索到的解释'),('body_hash','0'*64),('start',-1),('url','https://example.com/fake')]:
            with self.subTest(field=field):
                answer = copy.deepcopy(self.answer)
                answer['evidence_citations'][0][field] = value
                with self.assertRaises(ValueError):
                    validate_answer(answer, self.receipts)

    def test_search_snippet_without_passage_recovery_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_answer(self.answer, self.receipts[:2])

    def test_method_note_cannot_masquerade_as_original_news(self):
        answer = copy.deepcopy(self.answer)
        item = self.receipts[1]['result']['items'][0]
        answer['evidence_citations'][0].update(item_id=item['item_id'],body_hash=item['body_hash'])
        with self.assertRaises(ValueError):
            validate_answer(answer, self.receipts)

    def test_unretrieved_method_reference_is_rejected(self):
        answer = copy.deepcopy(self.answer)
        answer['method_item_ids'] = ['invented:paper']
        with self.assertRaises(ValueError):
            validate_answer(answer, self.receipts)

    def test_configuration_quotes_and_secret_redaction(self):
        fake_secret = 'sk-unit-test-only'
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / '.env.local'
            p.write_text('# test\nDEEPSEEK_API_KEY="'+fake_secret+'"\nDEEPSEEK_BASE_URL=https://api.deepseek.com\n',encoding='utf-8-sig')
            self.assertEqual(load_config(p)['DEEPSEEK_API_KEY'], fake_secret)
        self.assertNotIn(fake_secret, redact('failure '+fake_secret, fake_secret))


if __name__ == '__main__':
    unittest.main()
