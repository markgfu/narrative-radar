from copy import deepcopy
import json
from pathlib import Path
import unittest

from backend.collection.sources import text_record
from backend.collection.store import CollectionStore
from backend.text.daily_intake import prepare,recover
from harness.run_narrative import output_base,method_cards

ROOT=Path(__file__).resolve().parents[1]
NOW='2026-10-14T01:30:00+08:00'


def row(body='半导体供给变化可能影响定价'):
    r=text_record('x','123',body,'2026-10-14T00:20:00+08:00','2026-10-13T23:50:00+08:00','https://x.com/example/status/123')
    r['source_proof']={'source_snapshot':'fixture','response_sha256':'a'*64}
    return r


def review(r,decision='industry_background'):
    return {'platform':r['platform'],'source_identity':r['source_identity'],'body_hash':r['body_hash'],
        'decision':decision,'reason':'原文行业背景；不确认ETF暴露或真实性。'}


class DailyIntakeTests(unittest.TestCase):
    def test_industry_background_does_not_become_verified_ETF_exposure(self):
        r=row();docs,_=prepare({},[r],[review(r)],NOW,'new')
        d=docs['x:123'];self.assertFalse(d['metric_eligible']);self.assertFalse(d['quote_eligible'])
        self.assertFalse(d['body_complete']);self.assertFalse(d['human_gold'])
        self.assertEqual(d['captured_at'],r['captured_at']);self.assertEqual(d['available_at'],NOW)
        self.assertIn('not_validated_ETF',d['etf_link_basis'])

    def test_same_body_keeps_every_old_availability_and_review_field(self):
        r=row();parent,_=prepare({},[r],[review(r)],NOW,'old');before=deepcopy(parent)
        union,audit=prepare(parent,[r],[review(r)],'2026-10-14T02:00:00+08:00','new')
        self.assertEqual(union,before);self.assertEqual(audit['reobservations'],['x:123'])

    def test_changed_body_requires_separate_version_with_old_original_retained(self):
        r=row();parent,_=prepare({},[r],[review(r)],NOW,'old');changed=row('半导体供给变化，原文条件有所调整')
        merged,audit=prepare(parent,[changed],[review(changed)],NOW,'new')
        self.assertEqual(len(merged),2);self.assertEqual(merged['x:123'],parent['x:123'])
        self.assertIn('@version-',audit['admitted'][0])

    def test_bodyless_future_or_modified_field_cannot_enter(self):
        original=row()
        for r in [row(''),{**original,'body':'伪造正文'},{**original,'published_at':'2027-01-01T00:00:00+08:00'}]:
            with self.subTest(body=r['body']),self.assertRaises(ValueError):prepare({},[r],[review(r)],NOW,'new')

    def test_URL_only_code_is_not_explicit_ETF_text(self):
        r=row('半导体观察 https://example.com/159995')
        with self.assertRaises(ValueError):prepare({},[r],[review(r,'explicit_ETF_text')],NOW,'new')

    def test_private_corpus_harness_output_cannot_use_public_artifacts(self):
        self.assertTrue(output_base(ROOT/'.private-social/fixture/documents.jsonl').is_relative_to(ROOT/'.private-social'))
        self.assertEqual(len(method_cards()),9)

    @unittest.skipUnless((ROOT/'.private-social/daily-collection/ledger.sqlite').is_file(),'Optional private source integration fixture')
    def test_real_source_recovery_rejects_same_body_with_wrong_link(self):
        s=CollectionStore(ROOT/'.private-social/daily-collection/ledger.sqlite')
        with s.db() as db:
            sid,p=db.execute('SELECT source_id,payload FROM observations WHERE run_id=? AND source_id=? LIMIT 1',
                ('collection-328a09b593c8','x.query.sector')).fetchone()
        r=json.loads(p);self.assertTrue(recover(ROOT,'collection-328a09b593c8',sid,r)['response_sha256'])
        r['url']='https://x.com/wrong/status/123'
        with self.assertRaises(ValueError):recover(ROOT,'collection-328a09b593c8',sid,r)
