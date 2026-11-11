from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.collection.store import CollectionStore,load_panel,process_identity
from backend.collection.sources import source_summary,text_record,prior_stop,save_stop
from backend.collection.news import read_jsonp,article_url,parse_article,PublicNewsClient
from backend.adapters.x_twscrape_runtime import empty_timeline_payload

ROOT=Path(__file__).resolve().parents[1]
NOW='2026-10-13T20:30:00+08:00'
LATER='2026-10-14T20:30:00+08:00'


def row(body='159995原文',captured='2026-10-13T20:31:00+08:00',published='2026-10-13T14:30:00+08:00'):
    return text_record('x','100',body,captured,published,'https://x.com/example/status/100',body_complete=False,quote_eligible=False)


class CollectionLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=CollectionStore(Path(self.tmp.name)/'ledger.sqlite')
        self.panel=load_panel(ROOT/'config/collection_panel_v01.json')
        self.run,_,_=self.store.claim(self.panel,NOW)

    def tearDown(self):self.tmp.cleanup()

    def test_same_day_terminal_run_reused_no_requests(self):
        self.store.finish(self.run,'completed_with_coverage',NOW)
        r,new,reason=self.store.claim(self.panel,NOW)
        self.assertFalse(new);self.assertEqual(r['run_id'],self.run['run_id']);self.assertEqual(reason,'same_day_reused_no_network')

    def test_actual_live_process_not_restarted_even_on_refresh(self):
        self.assertEqual(process_identity()['state'],'live')
        r,new,reason=self.store.claim(self.panel,NOW,refresh=True)
        self.assertFalse(new);self.assertEqual(reason,'verified_running')

    def test_dead_owner_terminalized_without_silent_restart(self):
        with patch('backend.collection.store.process_identity',return_value={'state':'absent'}):
            r,new,_=self.store.claim(self.panel,NOW)
        self.assertFalse(new);self.assertEqual(r['state'],'interrupted')

    def test_frozen_panel_cannot_silently_change(self):
        p=deepcopy(self.panel);p['x']['queries'][0]='变化的查询'
        with self.assertRaises(ValueError):self.store.claim(p,NOW)

    def test_sector_discovery_panel_is_separate_without_required_ETF_word(self):
        p=load_panel(ROOT/'config/collection_panel_v02.json')
        self.assertNotEqual(p['panel_id'],self.panel['panel_id'])
        self.assertEqual(p['x']['queries'][1],'(半导体 OR 芯片 OR 存储) lang:zh -is:retweet')
        r,new,_=self.store.claim(p,NOW)
        self.assertTrue(new);self.assertEqual(r['panel_id'],p['panel_id'])

    def test_source_slot_cannot_overwrite_prior_body_or_counts(self):
        self.store.record_source(self.run,{'source_id':'a','status':'ok'},[row()])
        with self.assertRaises(ValueError):
            self.store.record_source(self.run,{'source_id':'a','status':'ok'},[row('改写原文')])
        with self.store.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM versions').fetchone()[0],1)
        self.assertEqual(self.store.report(self.run['run_id'])['sources'][0]['new_identities'],1)

    def test_first_seen_preserved_and_reobservation_logged_across_synthetic_days(self):
        self.store.record_source(self.run,{'source_id':'x.query.159995','status':'ok'},[row()])
        self.store.finish(self.run,'completed_with_coverage',NOW)
        newer,_,_=self.store.claim(self.panel,LATER)
        summary=self.store.record_source(newer,{'source_id':'x.query.159995','status':'ok'},[row(captured='2026-10-14T20:31:00+08:00')])
        self.assertEqual(summary['same_body_reobservations'],1)
        with self.store.db() as db:
            saved=json.loads(db.execute('SELECT payload FROM versions').fetchone()[0])
        self.assertEqual(saved['first_seen_at'],'2026-10-13T20:31:00+08:00')

    def test_changed_body_new_version_old_original_untouched(self):
        self.store.record_source(self.run,{'source_id':'a','status':'ok'},[row()])
        summary=self.store.record_source(self.run,{'source_id':'b','status':'ok'},[row('新原文')])
        self.assertEqual(summary['changed_body_versions'],1)
        with self.store.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM versions').fetchone()[0],2)

    def test_query_author_overlap_not_extra_unique_document(self):
        for source in ['query','author']:self.store.record_source(self.run,{'source_id':source,'status':'ok'},[row()])
        r=self.store.report(self.run['run_id']);self.assertEqual(r['source_observation_count'],2);self.assertEqual(r['unique_observed_text_versions'],1)

    def test_same_source_duplicate_rows_not_extra_observations(self):
        s=self.store.record_source(self.run,{'source_id':'a','status':'ok'},[row(),row()])
        self.assertEqual(s['recorded_observations'],1);self.assertEqual(s['same_response_duplicate_records'],1)

    def test_unknown_and_future_dates_quarantined_not_zero_filled(self):
        rows=[row(published=None),row('未来',published='2027-01-01T00:00:00+08:00')]
        s=self.store.record_source(self.run,{'source_id':'a','status':'ok'},rows)
        self.assertEqual(s['unknown_or_invalid_time_observations'],2)
        self.assertEqual(self.store.report(self.run['run_id'])['unique_in_window_captured_text_versions'],0)

    def test_missing_calendar_day_unknown_not_no_discussion(self):
        self.store.finish(self.run,'completed_with_coverage',NOW)
        r,_,_=self.store.claim(self.panel,'2026-10-15T20:30:00+08:00');self.store.finish(r,'completed_with_coverage','2026-10-15T20:31:00+08:00')
        h=self.store.history(self.panel['panel_id']);self.assertEqual(h['missing_calendar_days'],[{'day':'2026-10-14','status':'not_observed_unknown_not_zero'}])

    def test_two_failed_attempt_days_do_not_prove_real_cross_day_data(self):
        self.store.record_source(self.run,{'source_id':'a','status':'access_denied'},[])
        self.store.finish(self.run,'failed',NOW)
        r,_,_=self.store.claim(self.panel,LATER)
        self.store.record_source(r,{'source_id':'a','status':'worker_deadline_exceeded'},[])
        self.store.finish(r,'failed',LATER)
        h=self.store.history(self.panel['panel_id'])
        self.assertEqual(h['actual_distinct_days'],2)
        self.assertFalse(h['real_cross_day_collection_started'])
        self.assertFalse(h['real_cross_day_text_observations_available'])

    def test_actual_in_window_text_on_two_synthetic_days_proves_text_panel_start(self):
        self.store.record_source(self.run,{'source_id':'a','status':'ok'},[row()])
        self.store.finish(self.run,'completed_with_coverage',NOW)
        r,_,_=self.store.claim(self.panel,LATER)
        self.store.record_source(r,{'source_id':'a','status':'ok'},[
            row('第二天新帖',captured='2026-10-14T20:31:00+08:00',published='2026-10-14T14:30:00+08:00')])
        self.store.finish(r,'completed_with_coverage',LATER)
        h=self.store.history(self.panel['panel_id'])
        self.assertTrue(h['real_cross_day_text_observations_available'])
        self.assertEqual(h['days_with_actual_in_window_text'],['2026-10-13','2026-10-14'])

    def test_partial_source_failure_count_unknown_not_verified_empty(self):
        s=source_summary('x','access_denied',[],self.run)
        self.assertIsNone(s['returned_records']);self.assertIsNone(s['in_window_publication_count'])
        self.assertNotEqual(s['window_coverage'],'bounded_query_prefix_not_complete_platform')
        empty=source_summary('x','verified_empty',[],self.run);self.assertEqual(empty['returned_records'],0)

    def test_market_bars_not_counted_as_text_or_sentiment(self):
        r=row();r.update(platform='market',source_identity='159995.SZ:2026-10-13',published_at=None,trade_date='2026-10-13')
        s=self.store.record_source(self.run,{'source_id':'market','status':'ok'},[r]);r=self.store.report(self.run['run_id'])
        self.assertEqual(r['unique_observed_text_versions'],0);self.assertEqual(r['observed_market_bar_versions'],1)
        self.assertEqual(s['unknown_or_invalid_time_observations'],0)

    def test_refusal_persists_and_only_new_local_session_changes_identity(self):
        p=Path(self.tmp.name)/'state.json';save_stop(p,'xueqiu','synthetic-one','access_denied')
        self.assertTrue(prior_stop(p,'xueqiu','synthetic-one'));self.assertFalse(prior_stop(p,'xueqiu','synthetic-two'))

    def test_repair_reuses_old_slots_without_fake_new_observation(self):
        self.store.record_source(self.run,{'source_id':'a','status':'ok'},[row()]);self.store.finish(self.run,'partial_with_failures',NOW)
        repaired,new,_=self.store.claim(self.panel,'2026-10-13T21:00:00+08:00',refresh=True,repair_previous=True)
        self.assertTrue(new);self.assertEqual(repaired['publication_window_end'],self.run['publication_window_end'])
        s=self.store.reuse_source(repaired,self.run['run_id'],'a');self.assertEqual(s['new_network_requests_this_run'],0)
        r=self.store.report(repaired['run_id']);self.assertEqual(r['newly_captured_text_versions_this_attempt'],0)
        self.assertEqual(r['unique_observed_text_versions'],1)

    def test_empty_article_candidate_not_counted_as_full_text(self):
        r=row('');r.update(platform='news',search_excerpt='摘要不能替代正文')
        self.store.record_source(self.run,{'source_id':'news','status':'ok'},[r]);report=self.store.report(self.run['run_id'])
        self.assertEqual(report['unique_observed_text_versions'],0);self.assertEqual(report['article_candidates_without_captured_body'],1)


class CollectionParsingTests(unittest.TestCase):
    def test_known_empty_schema_distinct_from_HTTP200_shell(self):
        self.assertEqual(read_jsonp('narrativeCallback({"result":{"cmsArticleWebOld":[]}});'),[])
        for text in ('{}','<html>login</html>','{"error":"denied","result":{"cmsArticleWebOld":[]}}'):
            with self.assertRaises(ValueError):read_jsonp(text)

    def test_URL_must_be_returned_and_identity_match_no_reconstruction(self):
        code='202610133891000001'
        self.assertEqual(article_url('http://finance.eastmoney.com/a/'+code+'.html',code),'https://finance.eastmoney.com/a/'+code+'.html')
        for u in (None,'https://example.com/a/'+code+'.html','https://finance.eastmoney.com/a/other.html','https://user:secret@finance.eastmoney.com/a/'+code+'.html'):
            self.assertIsNone(article_url(u,code))

    @unittest.skipUnless(__import__('importlib').util.find_spec('bs4'),'Article HTML checks run in data environment')
    def test_body_not_search_excerpt_and_time_conflict_unknown(self):
        raw='<div class="time">2026年10月13日 14:30</div><div id="ContentBody"><p>实际原文</p><script>不执行</script></div>'.encode()
        r=parse_article(raw,'2026-10-13T14:30:15+08:00');self.assertEqual(r['body'],'实际原文');self.assertFalse(r['quote_eligible'])
        bad=parse_article(raw,'2026-10-13T15:30:15+08:00');self.assertIsNone(bad['published_at'])

    def test_empty_X_timeline_requires_structural_provider_payload(self):
        self.assertTrue(empty_timeline_payload({'data':{'timeline':{'instructions':[{'entries':[]}]}}}))
        self.assertFalse(empty_timeline_payload({'data':{}}));self.assertFalse(empty_timeline_payload({'error':'login'}))


if __name__=='__main__':unittest.main()
