import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.subscriptions.store import SubscriptionStore,pack
from backend.subscriptions.research import PersonalResearch,PersonalTools,passages,fingerprint,verify_feed_originals
from backend.subscriptions.briefs import compile_brief,latest_personal_result,latest_saved_brief

XML='''<rss version="2.0"><channel><item><guid>a</guid><title>测试研究</title>
<pubDate>Mon, 12 Oct 2026 08:00:00 +0800</pubDate><link>https://example.com/post</link>
<description>😀作者预计需求可能增长，但尚未提供实际数据。</description></item></channel></rss>'''.encode()


class PersonalResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.now='2026-10-11T10:00:00+08:00'
        self.store=SubscriptionStore(Path(self.temp.name)/'feeds.sqlite',lambda:self.now)
        self.source=self.store.add('用户信源','newsletter','https://example.com/feed?token=PRIVATE_TEST_TOKEN')
        self.sid=self.source['source_id']
        # Establish an earlier empty baseline so the dated Oct12 article is a
        # genuine later release; quotation/budget tests retain their old scope.
        self.store.ingest(self.sid,b'<rss><channel/></rss>')
        self.now='2026-10-13T10:00:00+08:00';self.store.ingest(self.sid,XML)
        self.research=PersonalResearch(self.store)
    def tearDown(self):self.temp.cleanup()
    def snapshot(self):return self.research.read(self.research.preview('weekly')['snapshot_id'])
    def tools_and_answer(self,snapshot):
        tool=PersonalTools(snapshot,'session');receipts=[{'tool':'get_subscription_context','result':tool.get_subscription_context()}]
        sections=[]
        for i in snapshot['items']:
            r=tool.get_subscription_document(i['item_id'],i['version_id']);receipts.append({'tool':'get_subscription_document','result':r})
            sections.append({'heading':'作者预测','summary':'作者提出未来需求预测，实际数据尚待核验。',
                'evidence':[{'item_id':i['item_id'],'version_id':i['version_id'],'span_ids':['P1']}]})
        return receipts,{'snapshot_id':snapshot['snapshot_id'],'sections':sections,'next_questions':[]}
    def test_preview_has_no_feed_secret_no_body_no_metric_and_old_publication_flag(self):
        v=self.research.preview('daily')
        self.assertNotIn('PRIVATE_TEST_TOKEN',str(v));self.assertNotIn('feed_url',str(v))
        self.assertNotIn('body',v['items'][0]);self.assertFalse(v['items'][0]['publication_window_member'])
        self.assertFalse(v['A_S_G_enabled']);self.assertEqual(v['model_calls'],0)
    def test_new_revision_of_old_item_stays_readable_without_becoming_today_update(self):
        self.now='2026-10-14T10:00:00+08:00';self.store.ingest(self.sid,XML.replace('需求可能增长'.encode(),'需求尚不明确'.encode()))
        self.assertEqual(self.research.preview('daily')['items'],[])
        v=self.research.preview('daily',include_library=True);self.assertEqual(len(v['items']),1)
        self.assertEqual(v['items'][0]['change_kind'],'revised_existing_item')
        self.assertEqual(v['items'][0]['first_seen'],'2026-10-13T10:00:00+08:00')
        old=self.research.preview('daily',as_of='2026-10-13T11:00:00+08:00')
        self.assertNotEqual(old['items'][0]['body_hash'],v['items'][0]['body_hash'])
    def test_repeated_unchanged_read_is_not_today_new_content(self):
        self.now='2026-10-14T10:00:00+08:00';self.store.ingest(self.sid,XML)
        self.assertEqual(self.research.preview('daily')['items'],[])
    def test_frozen_snapshot_survives_new_versions(self):
        s=self.snapshot();before=s['items'][0]['body']
        self.now='2026-10-13T12:00:00+08:00';self.store.ingest(self.sid,XML.replace('实际数据'.encode(),'业务数据'.encode()))
        self.assertEqual(self.research.read(s['snapshot_id'])['items'][0]['body'],before)
    def test_cannot_select_outside_item_duplicate_or_arbitrary_path(self):
        i=self.snapshot()['items'][0]['item_id']
        for ids in [['outside'],[i,i]]:
            with self.assertRaises(ValueError):self.research.preview(item_ids=ids)
        for path in ['../../harness/.env.local','personal-snapshot-bad']:
            with self.assertRaises(ValueError):self.research.read(path)
    def test_tampered_snapshot_rejected(self):
        s=self.snapshot();p=self.research.directory/(s['snapshot_id']+'.json')
        p.write_text(p.read_text(encoding='utf8').replace('用户信源','不同来源'),encoding='utf8')
        with self.assertRaises(ValueError):self.research.read(s['snapshot_id'])
    def test_future_or_missing_publication_does_not_override_capture_window(self):
        self.store.ingest(self.sid,XML.replace(b'<guid>a</guid>',b'<guid>b</guid>').replace(b'Mon, 12 Oct 2026 08:00:00 +0800',b'next week'))
        v=self.research.preview();self.assertEqual(len(v['items']),1)
        historical=self.research.preview(include_library=True)
        self.assertEqual(len(historical['items']),2)
        self.assertEqual(sum(i['publication_time_known'] for i in historical['items']),1)
    def test_source_failed_read_is_not_zero_or_removal(self):
        self.store.failure(self.sid,'network_failed');s=self.snapshot()
        self.assertEqual(s['coverage'][0]['status'],'failed');self.assertEqual(len(s['items']),1)
        self.assertFalse(s['coverage'][0]['full_history_verified'])
    def test_empty_run_stops_before_provider_endpoint(self):
        p=self.research.preview(item_ids=[])
        from harness.run_subscription import run
        with patch('harness.run_subscription.models_for') as models:
            with self.assertRaises(ValueError):run(self.store,p['snapshot_id'])
            models.assert_not_called()
    def test_full_text_passages_preserve_unicode_and_newlines(self):
        d={'body':('😀第一行\n第二行\n'*300)}
        spans=passages(d);self.assertEqual(''.join(s['quote'] for s in spans),d['body'])
        self.assertTrue(all(d['body'][s['start']:s['end']]==s['quote'] for s in spans))
    def test_tool_scope_is_detached_and_cross_version_read_blocked(self):
        s=self.snapshot();t=PersonalTools(s,'session');s['items'][0]['body']='changed'
        doc=t.snapshot['items'][0];r=t.get_subscription_document(doc['item_id'],doc['version_id'])
        self.assertNotEqual(r['passages'][0]['quote'],'changed')
        with self.assertRaises(ValueError):t.get_subscription_document(doc['item_id'],'newversion')

    def test_raw_xml_recovers_all_original_fields(self):
        s=self.snapshot();checks=verify_feed_originals(self.store,s)
        self.assertEqual(len(checks),1);self.assertTrue(checks[0]['raw_feed_fields_recovered'])
        changed=copy.deepcopy(s);changed['items'][0]['published_at']='2020-01-01T00:00:00+08:00'
        with self.assertRaises(ValueError):verify_feed_originals(self.store,changed)

    def test_missing_or_tampered_xml_blocks_before_model(self):
        s=self.snapshot();raw=next(p for p in (self.store.path.parent/'raw').glob('*.xml') if b'<item>' in p.read_bytes());old=raw.read_bytes();raw.write_bytes(b'<rss/>')
        with self.assertRaises(ValueError):verify_feed_originals(self.store,s)
        raw.write_bytes(old);raw.rename(raw.with_suffix('.saved'))
        from harness.run_subscription import run
        with patch('harness.run_subscription.models_for') as models:
            with self.assertRaises(ValueError):run(self.store,s['snapshot_id'])
            models.assert_not_called()

    def test_legacy_schema_verifies_recorded_fields_without_inventing_new_media_flags(self):
        s=self.snapshot();item=s['items'][0]
        with self.store.db() as db:
            payload=json.loads(db.execute('SELECT payload FROM versions WHERE item_id=?',(item['item_id'],)).fetchone()[0])
            for k in ('enclosure_types','image_enclosure_present','media_reference_present'):payload.pop(k)
            db.execute('INSERT INTO versions VALUES (?,?,?,?)',(item['item_id'],fingerprint(payload),item['captured_at'],pack(payload)))
        legacy=self.snapshot();checks=verify_feed_originals(self.store,legacy)
        self.assertEqual(checks[0]['unrecorded_current_parser_fields'],['enclosure_types','image_enclosure_present','media_reference_present'])
        self.assertNotIn('image_enclosure_present',legacy['items'][0])
    def test_invalid_search_does_not_use_budget_valid_calls_are_bounded(self):
        t=PersonalTools(self.snapshot(),'session')
        with self.assertRaises(ValueError):t.search_subscriptions('x',True)
        self.assertEqual(t.calls,0)
        for _ in range(t.max_calls):t.search_subscriptions('作者')
        with self.assertRaises(ValueError):t.get_subscription_context()
    def test_compiled_quote_is_captured_summary_not_article_or_gold(self):
        s=self.snapshot();r,a=self.tools_and_answer(s);v=compile_brief(a,s,r)
        c=v['sections'][0]['evidence'][0]
        self.assertEqual(c['quote'],s['items'][0]['body']);self.assertEqual(c['body_kind'],'feed_description_or_summary')
        self.assertFalse(c['article_completeness_verified']);self.assertFalse(v['human_gold']);self.assertFalse(v['semantic_support_automatically_certified'])
    def test_unread_or_uncited_item_and_forged_span_rejected(self):
        s=self.snapshot();r,a=self.tools_and_answer(s)
        with self.assertRaises(ValueError):compile_brief(a,s,r[:1])
        a['sections'][0]['evidence'][0]['span_ids']=['P100']
        with self.assertRaises(ValueError):compile_brief(a,s,r)
    def test_mismatched_retrieved_body_or_snapshot_and_self_approval_rejected(self):
        s=self.snapshot();r,a=self.tools_and_answer(s);bad=copy.deepcopy(r);bad[-1]['result']['passages'][0]['quote']='not original'
        with self.assertRaises(ValueError):compile_brief(a,s,bad)
        a['human_gold']=True
        with self.assertRaises(ValueError):compile_brief(a,s,r)

    def write_saved_result(self):
        s=self.snapshot();receipts,answer=self.tools_and_answer(s)
        directory=self.store.path.parent/'research-runs'/'personal-test';directory.mkdir(parents=True)
        (directory/'report.json').write_text(json.dumps({'snapshot_id':s['snapshot_id'],'quote_checks_passed':True,'answer_input_hash':fingerprint(answer)}),encoding='utf8')
        (directory/'answer_input.json').write_text(json.dumps(answer),encoding='utf8')
        (directory/'tool_receipts.jsonl').write_text('\n'.join(json.dumps(r) for r in receipts),encoding='utf8')
        return s,directory

    def test_saved_brief_restores_exact_historical_scope_after_current_source_changes(self):
        s,directory=self.write_saved_result();self.now='2026-10-14T12:00:00+08:00'
        self.store.ingest(self.sid,XML.replace('需求可能增长'.encode(),'需求走向不明'.encode()))
        saved=latest_saved_brief(self.store,'weekly')
        self.assertEqual(saved['answer']['snapshot_id'],s['snapshot_id']);self.assertTrue(saved['preview']['historical_saved_scope'])
        self.assertIn('需求可能增长',saved['answer']['sections'][0]['evidence'][0]['quote'])
        self.assertIn('Harness检索综述',saved['download_text'])

    def test_saved_brief_tampered_model_input_is_rejected(self):
        s,d=self.write_saved_result();(d/'answer_input.json').write_text('{}')
        with self.assertRaises(ValueError):latest_personal_result(self.store,s['snapshot_id'])

    def test_separate_review_keeps_original_and_is_not_gold(self):
        s,d=self.write_saved_result();original=(d/'answer_input.json').read_bytes();raw=json.loads(original)
        edited=copy.deepcopy(raw);edited['sections'][0]['summary']='作者的预测仍待数据核验。'
        review={'snapshot_id':s['snapshot_id'],'original_answer_input_hash':fingerprint(raw),
            'reviewed_input':edited,'reviewer':'开发复核','reviewed_at':self.now,'corrections':['修正归属']}
        (d/'codex_review.json').write_text(json.dumps(review),encoding='utf8')
        saved=latest_personal_result(self.store,s['snapshot_id'])
        self.assertEqual(saved['answer']['sections'][0]['summary'],edited['sections'][0]['summary'])
        self.assertFalse(saved['answer']['development_review']['human_gold'])
        self.assertEqual((d/'answer_input.json').read_bytes(),original)
        self.assertIn('原模型输出另存',saved['download_text'])

    def test_review_cannot_be_attached_to_another_snapshot(self):
        s,d=self.write_saved_result();raw=json.loads((d/'answer_input.json').read_bytes())
        (d/'codex_review.json').write_text(json.dumps({'snapshot_id':'other','original_answer_input_hash':fingerprint(raw),'reviewed_input':raw}),encoding='utf8')
        with self.assertRaises(ValueError):latest_personal_result(self.store,s['snapshot_id'])

    def test_complete_text_character_cap_disables_generation_without_truncating(self):
        # Intake permits one 100k-character item; two long items exceed this model run's explicit budget.
        for identity in ['long1','long2']:
            raw=XML.replace(b'<guid>a</guid>',('<guid>'+identity+'</guid>').encode()).replace('😀作者预计需求可能增长，但尚未提供实际数据。'.encode(),('文'*60_000).encode())
            self.store.ingest(self.sid,raw)
        v=self.research.preview();self.assertFalse(v['can_generate']);self.assertGreater(v['selected_body_characters'],100_000)
        long_item=next(i for i in v['items'] if i['body_characters']==60_000)
        self.assertEqual(len(self.research.document(v['snapshot_id'],long_item['item_id'],long_item['version_id'])['body']),60_000)


if __name__=='__main__':unittest.main()
