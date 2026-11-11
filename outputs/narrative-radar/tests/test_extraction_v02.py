"""Meaningful integrity/abstention checks for the candidate-only extraction contract."""
import copy
import unittest
from pydantic import ValidationError
from backend.text.extraction_v02 import compile_candidate, locate_quote
from backend.text.corpus import digest


class ExtractionCandidateTests(unittest.TestCase):
    def setUp(self):
        body='券商甲表示：“如果订单下降，利润可能下降。”市场并未出现恐慌。'
        self.doc={'doc_id':'test:one','body':body,'body_hash':digest(body),'url':'https://example.com/test'}
        self.scope={'etf':'159995.SZ','as_of':'2026-10-11T13:40:00+08:00'}
        self.raw={'schema_version':'text-extraction-candidate-v0.2','narrative_status':'has_causal_explanation',
            'causal_edges':[{'cause':'订单下降','effect':'利润下降','mechanism':'OTHER','support_type':'explicit',
                'relation_sign':'positive','mode':'conditional','time_orientation':'future','epistemic_commitment':'possible',
                'condition_text':'如果订单下降','source_chain':['本文作者','券商甲'],'author_stance':'reports',
                'evidence_quotes':['如果订单下降，利润可能下降。'],'attribution_quotes':['券商甲表示：']}],
            'object_tones':[],'affect_status':'references_detected','affect_references':[{
                'experiencer':'原文所称市场','experiencer_scope':'reported_group','expression':'恐慌','label':'panic',
                'reference_status':'negated','perspective':'reported_attributed_affect','source_chain':['本文作者'],
                'evidence_quotes':['市场并未出现恐慌。'],'attribution_quotes':[]}],'abstention_reasons':[]}

    def test_negated_affect_and_conditional_prediction_preserved_without_scores(self):
        compiled=compile_candidate(self.raw,self.doc,self.scope)
        self.assertEqual(compiled['affect_references'][0]['reference_status'],'negated')
        self.assertEqual(compiled['causal_edges'][0]['mode'],'conditional')
        self.assertFalse(compiled['human_gold']);self.assertFalse(compiled['metric_eligible'])
        self.assertFalse(compiled['quantitative_VAD_enabled'])

    def test_unicode_positions_are_resolved_without_model_arithmetic(self):
        body='甲😀乙。订单上涨。'
        span=locate_quote('订单上涨。',body)
        self.assertEqual(span['start'],4)
        self.assertEqual(body[span['start']:span['end']],span['quote'])

    def test_ambiguous_missing_and_normalized_quotes_rejected(self):
        for quote,body in [('上涨','上涨且上涨'),('订单增加','订单下降'),('甲乙','甲 乙')]:
            with self.subTest(quote=quote,body=body),self.assertRaises(ValueError):locate_quote(quote,body)

    def test_changed_body_and_invented_condition_rejected(self):
        doc={**self.doc,'body':self.doc['body']+'新版本'}
        with self.assertRaises(ValueError):compile_candidate(self.raw,doc,self.scope)
        raw=copy.deepcopy(self.raw);raw['causal_edges'][0]['condition_text']='如果政策放松'
        with self.assertRaises(ValueError):compile_candidate(raw,self.doc,self.scope)

    def test_attribution_without_source_span_rejected(self):
        raw=copy.deepcopy(self.raw);raw['causal_edges'][0]['attribution_quotes']=[]
        with self.assertRaises(ValueError):compile_candidate(raw,self.doc,self.scope)

    def test_model_cannot_self_approve_or_supply_vad_number(self):
        for key,value in [('metric_eligible',True),('human_gold',True),('valence',4.5)]:
            raw=copy.deepcopy(self.raw);raw[key]=value
            with self.subTest(key=key),self.assertRaises(ValidationError):compile_candidate(raw,self.doc,self.scope)

    def test_unmentioned_stock_identity_is_rejected(self):
        raw=copy.deepcopy(self.raw)
        raw['object_tones']=[{'target':'某公司600392','tone':'favorable','source_chain':['本文作者'],
            'evidence_quotes':['市场并未出现恐慌。'],'attribution_quotes':[]}]
        with self.assertRaises(ValueError):compile_candidate(raw,self.doc,self.scope)

    def test_failure_cannot_be_replaced_by_none_without_reason(self):
        raw=copy.deepcopy(self.raw);raw.update(narrative_status='undetermined',causal_edges=[],abstention_reasons=[])
        with self.assertRaises(ValueError):compile_candidate(raw,self.doc,self.scope)


if __name__=='__main__':unittest.main()
