from copy import deepcopy
import unittest
from harness.run_narrative import validate_dossier_answer


class AnswerPresentationTests(unittest.TestCase):
    def setUp(self):
        citation={'item_id':'fixture','body_hash':'fixturehash','start':0,'end':4,'quote':'测试原文','url':'https://example.com/test'}
        self.answer={'catalog_snapshot_id':'snapshot','answer_chinese':'这是来源解释，并未验证基金影响。','evidence_citations':[citation],
            'next_checks':['补充独立资料'],'limitations':['人工构造工程例']}
        self.snapshot={'snapshot_id':'snapshot','record':{'evidence':[{'candidate':{'doc_id':'fixture','body_hash':'fixturehash'}}]}}
        self.receipts=[{'tool':'get_narrative','result':{}},{'tool':'get_narrative_timeline','result':{}},
            {'tool':'get_passage','result':{**citation,'library':'evidence','citation':citation}}]

    def test_natural_chinese_with_recovered_quote_is_accepted(self):
        self.assertTrue(validate_dossier_answer(self.answer,self.receipts,self.snapshot)['exact_quote_checks_passed'])

    def test_internal_enum_does_not_reach_user_prose(self):
        a=deepcopy(self.answer);a['answer_chinese']='作者立场为reports。'
        with self.assertRaises(ValueError):validate_dossier_answer(a,self.receipts,self.snapshot)

    def test_generated_exact_date_cannot_relabel_capture_as_intake(self):
        a=deepcopy(self.answer);a['answer_chinese']='采集日期为2026-10-14。'
        with self.assertRaises(ValueError):validate_dossier_answer(a,self.receipts,self.snapshot)

    def test_missing_metric_denominator_is_not_absence_of_source_program(self):
        for phrase in ['没有固定来源池。','单篇档案未升级为固定采集。']:
            a=deepcopy(self.answer);a['limitations']=[phrase]
            with self.subTest(phrase=phrase),self.assertRaises(ValueError):
                validate_dossier_answer(a,self.receipts,self.snapshot)
