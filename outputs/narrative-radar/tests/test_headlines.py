import json
from pathlib import Path
import tempfile
import unittest
from hashlib import sha256
from backend.product.headlines import Headlines
from backend.product.view import ProductView
from backend.subscriptions.store import SubscriptionStore
from radar_server import bootstrap
from narrative_cli import load_store

ROOT=Path(__file__).resolve().parents[1]


class HeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p=bootstrap(ROOT);cls.catalogue=load_store(p[0],p[1],p[2]);cls.view=ProductView(ROOT,cls.catalogue)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.stamp='2026-10-14T10:00:00+08:00'
        self.subscriptions=SubscriptionStore(Path(self.tmp.name)/'feeds.sqlite',clock=lambda:self.stamp)
        self.headlines=Headlines(self.view,self.subscriptions)

    def tearDown(self):self.tmp.cleanup()

    def feed(self,body='这是本地测试节目介绍，不是市场事实。'):
        return '<rss><channel><item><guid>episode-1</guid><title>本地测试播客更新</title><link>https://example.org/episode</link><description>'+body+'</description><enclosure url="https://example.org/test.mp3" type="audio/mpeg"/></item></channel></rss>'

    def add_feed(self):
        s=self.subscriptions.add('测试播客','podcast','https://example.org/feed?token=fictional-secret',[])
        self.subscriptions.ingest(s['source_id'],self.feed().encode('utf8'))
        return s

    def test_multiple_headlines_keep_pending_and_personal_pools_distinct(self):
        self.add_feed();listing=self.headlines.listing()
        self.assertGreater(len(listing['items']),1)
        self.assertEqual(listing['counts']['subscription'],0)
        self.assertEqual(listing['model_calls'],0)
        self.assertFalse(listing['personal_items_are_market_denominators'])
        self.assertNotIn('fictional-secret',json.dumps(listing))
        self.assertFalse(any(x['kind']=='subscription' for x in listing['items']))
        archive=self.headlines.personal_items()
        self.assertEqual(len(archive),1)
        self.assertEqual(self.headlines.personal_entry(archive[0])['status'],'subscription_library_not_update')

    def test_real_dossier_detail_has_original_timeline_and_market_background(self):
        r=self.catalogue.summary()['records'][0];revision=self.catalogue.summary()['revision']
        detail=self.headlines.detail('narrative',r['narrative_id'])
        self.assertGreater(len(detail['history']),0);self.assertTrue(detail['market']['points'])
        self.assertFalse(detail['causal_ETF_effect_estimated'])
        for d in detail['sources']:self.assertEqual(sha256(d['body'].encode()).hexdigest(),d['body_hash'])
        self.assertEqual(self.catalogue.summary()['revision'],revision)

    def test_pending_explanation_is_not_given_registered_tracking_history(self):
        c=next(c for c in self.catalogue.summary()['candidates'] if c['status']=='pending_review')
        d=self.headlines.detail('candidate',c['candidate_id'])
        self.assertIsNone(d['bundle']);self.assertEqual(d['history'][0]['kind'],'candidate_observed')
        self.assertFalse(d['lifecycle_estimated'])

    def test_podcast_fixed_version_history_does_not_claim_transcription_or_etf(self):
        self.add_feed();first=self.headlines.personal_entry(self.headlines.personal_items()[0])
        self.stamp='2026-10-14T11:00:00+08:00';sid=self.subscriptions.list()[0]['source_id']
        self.subscriptions.ingest(sid,self.feed('第二版测试节目介绍。').encode('utf8'))
        second=self.headlines.personal_entry(self.headlines.personal_items()[0])
        old=self.headlines.detail('subscription',first['id'],first['version_id'])
        new=self.headlines.detail('subscription',second['id'],second['version_id'])
        self.assertNotEqual(old['sources'][0]['body'],new['sources'][0]['body'])
        self.assertEqual(len(old['history']),1);self.assertEqual(len(new['history']),2)
        self.assertEqual(old['entry']['change_kind'],'newly_observed')
        self.assertEqual(new['entry']['change_kind'],'revised_existing_item')
        self.assertEqual(new['history'][-1]['kind'],'subscription_body_revised')
        self.assertFalse(old['entry']['latest_version_is_revision'])
        self.assertTrue(new['entry']['latest_version_is_revision'])
        self.assertEqual(self.headlines.listing()['counts']['subscription'],0)
        self.assertIsNone(new['market']);self.assertFalse(new['sources'][0]['audio_fetched'])
        self.assertIsNone(new['entry']['published_at'])

    def test_paused_subscription_hidden_from_headlines_but_saved_version_readable(self):
        s=self.add_feed();entry=self.headlines.personal_entry(self.headlines.personal_items()[0])
        self.subscriptions.pause(s['source_id'],True)
        self.assertEqual(self.headlines.listing()['counts']['subscription'],0)
        self.assertTrue(self.headlines.detail('subscription',entry['id'],entry['version_id'])['sources'])

    def test_archive_same_capture_puts_latest_known_publication_first_without_headline_updates(self):
        s=self.subscriptions.add('同次采集排序测试','podcast','https://example.org/chronological',[])
        self.subscriptions.ingest(s['source_id'],b'<rss><channel><item><guid>old</guid><title>Older</title><pubDate>2025-01-01T07:00:00+08:00</pubDate><description>Test</description></item><item><guid>new</guid><title>Newer</title><pubDate>2026-10-14T07:00:00+08:00</pubDate><description>Test</description></item><item><guid>unknown</guid><title>Unknown date</title><description>Test</description></item></channel></rss>')
        items=self.headlines.personal_items()
        self.assertEqual([i['title'] for i in items],['Newer','Older','Unknown date'])
        self.assertEqual(self.headlines.listing()['counts']['subscription'],0)

    def test_missing_raw_or_forged_version_and_paths_fail_closed(self):
        self.add_feed();i=self.headlines.personal_entry(self.headlines.personal_items()[0])
        for kind,identifier,version in [('subscription','../../harness/.env.local',i['version_id']),('subscription',i['id'],'f'*64),('narrative','missing',None)]:
            with self.assertRaises(ValueError):self.headlines.detail(kind,identifier,version)
        raw=next((self.subscriptions.path.parent/'raw').glob('*.xml'));raw.write_bytes(b'changed test capture')
        with self.assertRaises(ValueError):self.headlines.detail('subscription',i['id'],i['version_id'])

    def test_only_post_baseline_publications_enter_headlines_and_revision_never_reorders(self):
        s=self.add_feed();sid=s['source_id']
        def episode(identity,title,publication,body='新节目介绍'):
            return f'<item><guid>{identity}</guid><title>{title}</title><pubDate>{publication}</pubDate><description>{body}</description></item>'
        def ingest(items,stamp):
            self.stamp=stamp
            return self.subscriptions.ingest(sid,('<rss><channel>'+items+'</channel></rss>').encode())
        ingest(episode('one','第一期新发布','2026-10-14T10:30:00+08:00')+
            episode('old','补录旧节目','2026-10-13T07:00:00+08:00')+
            '<item><guid>unknown</guid><title>日期不明</title><description>介绍</description></item>',
            '2026-10-14T11:00:00+08:00')
        listing=self.headlines.listing();updates=[i for i in listing['items'] if i['kind']=='subscription']
        self.assertEqual(listing['counts']['subscription'],1)
        self.assertEqual([i['title'] for i in updates],['第一期新发布'])
        first_stamp=updates[0]['update_observed_at']
        ingest(episode('two','第二期新发布','2026-10-14T11:30:00+08:00'),'2026-10-14T12:00:00+08:00')
        ingest(episode('one','第一期修订','2026-10-14T10:30:00+08:00','新的节目介绍'),
            '2026-10-14T13:00:00+08:00')
        updates=[i for i in self.headlines.listing()['items'] if i['kind']=='subscription']
        self.assertEqual([i['title'] for i in updates],['第二期新发布','第一期修订'])
        self.assertEqual(updates[1]['update_observed_at'],first_stamp)
        self.assertTrue(updates[1]['latest_version_is_revision'])
        self.assertEqual(len(self.headlines.personal_items()),5)
        selected=self.headlines.detail('subscription',updates[1]['id'],updates[1]['version_id'])
        self.assertEqual(selected['sources'][0]['body'],'新的节目介绍')
        self.assertFalse(selected['personal_items_are_market_denominators'])
        self.subscriptions.pause(sid,True)
        self.assertEqual(self.headlines.listing()['counts']['subscription'],0)
        self.assertEqual(len(self.headlines.personal_items()),5)


if __name__=='__main__':unittest.main()
