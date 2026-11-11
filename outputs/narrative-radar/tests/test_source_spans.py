from copy import deepcopy
import unittest

from backend.text.corpus import digest
from backend.narratives.source_spans import source_spans,recover_gate,recover_edges
from backend.narratives.discovery import compile_discovery


class SourceSpanTests(unittest.TestCase):
    def setUp(self):
        body='由于需求增加，\n订单增长。另一个段落只是列举价格。'
        self.doc={'doc_id':'fixture','body':body,'body_hash':digest(body),'url':'https://example.com/article'}
        self.spans=source_spans(self.doc);self.scope={'etf':'159995.SZ','as_of':'2026-10-14T02:00:00+08:00'}
        first=next(s for s in self.spans if s['quote']=='由于需求增加，\n订单增长。')
        self.identifier=first['span_id']
        self.gate=recover_gate({'schema_version':'narrative-source-span-gate-v0.1','items':[
            {'relation_kind':'causal_explanation','span_id':self.identifier,'rationale':'明确原因与结果。'}]},self.doc,self.spans)
        self.edge={'cause':'需求增加','effect':'订单增长','mechanism':'OTHER','support_type':'explicit','relation_sign':'positive',
            'mode':'affirmed','time_orientation':'unspecified','epistemic_commitment':'asserted','condition_text':None,
            'source_chain':['本文作者'],'author_stance':'endorses','evidence_span_ids':[self.identifier],'attribution_span_ids':[]}

    def test_host_recovers_original_newlines_without_model_retyping(self):
        raw={'schema_version':'narrative-source-span-discovery-v0.1','causal_edges':[self.edge],'abstention_reasons':[]}
        result=compile_discovery(recover_edges(raw,self.doc,self.spans,self.gate),self.gate,self.doc,self.scope)
        quote=result['causal_edges'][0]['evidence'][0]
        self.assertEqual(quote['quote'],'由于需求增加，\n订单增长。')
        self.assertEqual(self.doc['body'][quote['start']:quote['end']],quote['quote'])

    def test_unknown_or_overlapping_nonselected_id_is_not_silently_repaired(self):
        for identifier in ['source-99999',next(s['span_id'] for s in self.spans if s['span_id']!=self.identifier)]:
            e=deepcopy(self.edge);e['evidence_span_ids']=[identifier]
            with self.assertRaises(ValueError):recover_edges({'schema_version':'narrative-source-span-discovery-v0.1','causal_edges':[e],'abstention_reasons':[]},self.doc,self.spans,self.gate)

    def test_frozen_span_text_cannot_be_changed(self):
        spans=deepcopy(self.spans);spans[0]['quote']='改写后的句子'
        with self.assertRaises(ValueError):recover_gate({'schema_version':'narrative-source-span-gate-v0.1','items':[]},self.doc,spans)

    def test_causal_only_does_not_claim_emotion_absence(self):
        result=compile_discovery({'schema_version':'narrative-discovery-v0.1','causal_edges':[],'abstention_reasons':[]},
            {'schema_version':'narrative-relation-gate-v0.1','items':[]},self.doc,self.scope)
        self.assertEqual(result['affect_status'],'undetermined')
        self.assertEqual(result['affect_assessment'],'not_performed_in_causal_only_workflow')
