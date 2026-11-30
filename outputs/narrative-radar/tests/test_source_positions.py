import copy
import json
from pathlib import Path
import tempfile
import unittest

from backend.narratives.store import NarrativeStore
from backend.product.circulation import observations
from backend.retrieval.store import canonical
from backend.text.corpus import digest


class SourcePositionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = '2020-01-02T00:00:00+08:00'
        body = '😀测试资料。公司称，需求增加使订单增长。'
        self.doc = {'doc_id':'fixture:1','body':body,'body_hash':digest(body),'dedup_hash':digest(body),
                    'title':'人工构造','platform':'news','url':'https://example.com/test','source_id':'fixture',
                    'origin_source':'fixture','published_at':'2020-01-01T00:00:00+08:00',
                    'available_at':'2020-01-01T00:00:00+08:00','ingested_at':'2020-01-01T00:00:00+08:00'}
        self.scope = {'dataset_id':'fixture','as_of':'2020-01-01T12:00:00+08:00',
                      'etf':'159995.SZ','benchmark':'510300.SH'}
        self.store = NarrativeStore(Path(self.tmp.name)/'catalog.sqlite', {'fixture:1':self.doc},self.scope,lambda:self.now)
        quote = '公司称，需求增加使订单增长。'
        self.span = {'quote':quote,'start':body.index(quote),'end':len(body)}
        edge = {'cause':'需求增加','effect':'订单增长','mode':'affirmed','support_type':'explicit',
                'decision':'candidate','relation_kind':'causal_explanation','source_chain':['作者'],
                'evidence':[self.span],'attribution_evidence':[]}
        self.cid = self.store.discover({'doc_id':'fixture:1','body_hash':self.doc['body_hash'],
                                       'url':self.doc['url'],'target_etf':'159995.SZ','causal_edges':[edge]},'synthetic fixture')[0]
        self.definition = {'title':'测试主张','cause':'需求增加','effect':'订单增长',
                           'condition':'unspecified','horizon':'unspecified'}
        plan = self.store.preview('register',candidate_id=self.cid,definition=self.definition,
                                  reason='人工测试，不是市场事实',reviewer='fixture')
        self.nid = self.store.confirm(plan['plan_id'],plan['confirmations'])['narrative_id']

    def tearDown(self): self.tmp.cleanup()

    def arguments(self, **changes):
        args = {'narrative_id':self.nid,'candidate_id':self.cid,'definition_version':1,
                'target_hash':digest(canonical(self.definition)),'expected_revision':self.store.summary()['revision'],
                'position':'no_expressed_position','evidence':[self.span],'reason':'所审句只是报道公司解释，未见作者表态',
                'reviewer':'fixture','reviewer_kind':'codex_demo_review'}
        return {**args,**changes}

    def test_append_review_is_separate_from_original_link_and_gold(self):
        before = self.store.summary()['candidates']
        self.store.annotate_source(**self.arguments())
        d = self.store.frozen(self.nid)
        review = d['record']['source_observations'][0]
        self.assertEqual(self.store.summary()['candidates'],before)
        self.assertFalse(review['human_gold']); self.assertFalse(review['latent_belief_inferred'])
        self.assertEqual(review['subject_role'],'document_author')
        o = observations(d,self.store.documents)
        self.assertEqual(o['author_position_documents'],{'no_expressed_position':1})
        self.assertIsNone(o['adoption_stance_counts'])

    def test_historical_replay_does_not_see_future_review(self):
        self.now = '2020-01-02T01:00:00+08:00'
        self.store.annotate_source(**self.arguments())
        old = self.store.frozen(self.nid,'2020-01-02T00:30:00+08:00')
        self.assertNotIn('source_observations',old['record'])

    def test_retry_is_idempotent_even_with_old_expected_revision(self):
        args = self.arguments(); first = self.store.annotate_source(**args)
        revision = self.store.summary()['revision']; again = self.store.annotate_source(**args)
        self.assertTrue(again['reused']); self.assertEqual(first['annotation_id'],again['annotation_id'])
        self.assertEqual(self.store.summary()['revision'],revision)

    def test_new_review_keeps_old_review_and_latest_position_only(self):
        self.store.annotate_source(**self.arguments())
        self.now = '2020-01-02T01:00:00+08:00'
        self.store.annotate_source(**self.arguments(position='undetermined',reason='保留歧义'))
        d = self.store.frozen(self.nid)
        self.assertEqual(len(d['record']['source_observations']),2)
        self.assertEqual(observations(d,self.store.documents)['author_position_documents'],{'undetermined':1})

    def test_stale_revision_and_forged_target_do_not_write(self):
        before = self.store.summary()['revision']
        for changes in [{'expected_revision':999}, {'target_hash':'wrong'}, {'position':'bullish'}]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.store.annotate_source(**self.arguments(**changes))
        self.assertEqual(self.store.summary()['revision'],before)

    def test_fabricated_quote_rejected_before_event(self):
        bad = copy.deepcopy(self.span); bad['quote'] = '编造表态'
        # Browser UTF-16 offsets differ from Python code-point offsets after emoji.
        wrong_utf16 = {**self.span,'start':self.span['start']+1,'end':self.span['end']+1}
        boolean_offset = {'quote':'😀','start':False,'end':1}
        for span in (bad, wrong_utf16, boolean_offset):
            with self.subTest(span=span),self.assertRaises(ValueError):
                self.store.annotate_source(**self.arguments(evidence=[span]))
        self.assertNotIn('source_observations',self.store.frozen(self.nid)['record'])

    def test_changed_definition_does_not_inherit_old_position(self):
        self.store.annotate_source(**self.arguments())
        changed = {**self.definition,'condition':'仅在测试条件下'}
        plan = self.store.preview('revise',narrative_id=self.nid,definition=changed,reason='人工修订条件',reviewer='fixture')
        self.store.confirm(plan['plan_id'],plan['confirmations'])
        with self.assertRaises(ValueError):self.store.annotate_source(**self.arguments())
        self.assertIsNone(observations(self.store.frozen(self.nid),self.store.documents)['author_position_documents'])

    def test_replay_validates_saved_quote_against_original(self):
        self.store.annotate_source(**self.arguments())
        with self.store.db() as db:
            seq, raw = db.execute('SELECT seq,payload FROM events ORDER BY seq DESC LIMIT 1').fetchone()
            value = json.loads(raw);value['record']['source_observations'][0]['evidence'][0]['quote'] = '篡改引用'
            db.execute('UPDATE events SET payload=? WHERE seq=?',(canonical(value),seq))
        with self.assertRaises(ValueError):self.store.frozen(self.nid)

    def test_tracking_projection_uses_current_evidence_and_only_archive_markers(self):
        self.store.annotate_source(**self.arguments())
        plan = self.store.preview('revise', narrative_id=self.nid,
                                  definition={**self.definition,'condition':'在测试条件下'},
                                  reason='修订测试条件', reviewer='fixture')
        self.store.confirm(plan['plan_id'],plan['confirmations'])
        history = self.store.frozen(self.nid)
        summary = self.store.summary(include_history=False)
        for record in (summary['records'][0], self.store.tracking_record(self.nid, summary['revision'])['record']):
            self.assertNotIn('source_observations',record)
            self.assertNotIn('checks',record)
            self.assertEqual(record['evidence'],history['record']['evidence'])
        current = self.store.tracking_record(self.nid, summary['revision'])
        self.assertEqual(current['timeline'], [{key: event[key] for key in ('seq','recorded_at','kind','version')}
                                              for event in history['timeline']])
        with self.assertRaises(ValueError):self.store.tracking_record(self.nid, summary['revision']-1)

        with self.store.db() as db:
            seq, raw = db.execute("SELECT seq,payload FROM events WHERE kind='source_observation_review'").fetchone()
            event = json.loads(raw)
            event['review']['evidence'][0]['quote'] = '仅篡改历史事件中的引文'
            db.execute('UPDATE events SET payload=? WHERE seq=?',(canonical(event),seq))
        self.assertEqual(self.store.tracking_record(self.nid, summary['revision']),current)
        with self.assertRaisesRegex(ValueError,'Archive review differs'):self.store.frozen(self.nid)


if __name__ == '__main__':unittest.main()
