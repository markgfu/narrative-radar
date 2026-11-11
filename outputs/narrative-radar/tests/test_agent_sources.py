"""Agent source actions use synthetic temporary stores and mocked reads only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from backend.product.agent_sources import AgentSources
from backend.product.narrative_notes import NarrativeNotes
from backend.subscriptions.store import SubscriptionStore
from backend.subscriptions.updates import SubscriptionUpdates
from backend.subscriptions.wechat_import import WechatImport


RSS = '''<rss version="2.0"><channel><title>合成信源</title>
<item><guid>old</guid><title>合成旧文</title><pubDate>Wed, 14 Oct 2026 10:00:00 +0800</pubDate>
<description>合成文字，仅供离线测试。</description>{enclosure}</item></channel></rss>'''
ARTICLE = 'https://mp.weixin.qq.com/s/test-article?scene=PRIVATE_TRACKING'


class AgentSourcesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = '2026-10-15T12:00:00+08:00'
        self.store = SubscriptionStore(Path(self.tmp.name) / 'subscriptions.sqlite', clock=lambda: self.now)
        self.importer = WechatImport(self.store)
        self.notes = NarrativeNotes(self.tmp.name, Mock(side_effect=AssertionError('no source resolve')),
                                    Mock(), clock=lambda: self.now)
        self.werss = Mock()
        self.werss.state.return_value = {'configured': True, 'enabled': True, 'connected': True, 'wx_authorized': True}
        self.agent = AgentSources(self.store, self.importer, self.werss, self.notes)
        self.fetch = self.enterContext(patch('backend.subscriptions.wechat_import.fetch_feed',
                                            side_effect=AssertionError('unexpected network')))

    def rss(self, enclosure=''):
        return RSS.format(enclosure=enclosure).encode()

    def feed(self, kind='auto', url='https://example.org/feed?token=PRIVATE_FEED_TOKEN', raw=None):
        self.fetch.side_effect = None
        self.fetch.return_value = self.rss() if raw is None else raw
        return self.agent.execute('subscribe_rss', {'url': url, 'kind': kind})

    def assert_safe(self, result):
        value = json.dumps(result, ensure_ascii=False)
        for secret in ('PRIVATE_FEED_TOKEN', 'PRIVATE_TRACKING', 'feed_url', 'xml_base64', 'https://'):
            self.assertNotIn(secret, value)

    def test_single_guarded_read_and_first_import_is_history(self):
        result = self.feed()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['source']['kind'], 'other')
        self.assertEqual(result['update_counts']['baseline_history'], 1)
        self.assertEqual(result['update_counts']['new_publication'], 0)
        self.assertEqual(result['imported_item_count'], 1)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(len(list((Path(self.tmp.name) / 'raw').glob('*.xml'))), 1)
        self.assert_safe(result)

    def test_audio_enclosure_is_podcast_but_image_is_not(self):
        podcast = self.feed(raw=self.rss('<enclosure url="https://example.org/a.mp3" type="audio/mpeg"/>'))
        image = self.feed(url='https://example.org/images', raw=self.rss('<enclosure type="image/jpeg"/>'))
        self.assertEqual(podcast['source']['kind'], 'podcast')
        self.assertEqual(image['source']['kind'], 'other')

    def test_empty_feed_with_itunes_metadata_is_podcast_and_valid_empty_baseline(self):
        raw = b'<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>Empty podcast</title><itunes:author>Fixture</itunes:author></channel></rss>'
        result = self.feed(raw=raw)
        self.assertEqual(result['source']['kind'], 'podcast')
        self.assertEqual(result['imported_item_count'], 0)
        self.assertTrue(self.store.list()[0]['update_baseline']['baseline_established'])

    def test_explicit_source_types_are_preserved(self):
        for kind in ('blog', 'newsletter', 'wechat', 'other', 'podcast'):
            with self.subTest(kind=kind):
                result = self.feed(kind=kind, url='https://example.org/' + kind)
                self.assertEqual(result['source']['kind'], kind)

    def test_exact_existing_feed_reused_without_fetch_or_settings_change(self):
        saved = self.store.add('已有博客', 'blog', 'https://example.org/feed?token=PRIVATE_FEED_TOKEN', ['保留'])
        self.store.pause(saved['source_id'], True)
        result = self.agent.execute('subscribe_rss', {'url': 'https://EXAMPLE.org:443/feed?token=PRIVATE_FEED_TOKEN', 'kind': 'wechat'})
        self.assertTrue(result['reused'])
        self.assertFalse(result['created'])
        self.assertFalse(result['source']['active'])
        self.assertEqual(result['source']['kind'], 'blog')
        self.assertEqual(self.store.list()[0]['tags'], ['保留'])
        self.fetch.assert_not_called()
        self.assert_safe(result)

    def test_html_failed_parse_creates_no_source_or_history(self):
        result = self.feed(raw=b'<html><body>not a feed</body></html>')
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(self.store.list(), [])
        self.assertFalse((Path(self.tmp.name) / 'raw').exists())
        self.assertEqual(self.fetch.call_count, 1)
        self.assert_safe(result)

    def test_fetch_failure_has_no_retry_no_source_and_no_exception_leak(self):
        self.fetch.side_effect = ValueError('PRIVATE_FEED_TOKEN https://secret.invalid/')
        result = self.agent.execute('subscribe_rss', {'url': 'https://example.org/feed'})
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.store.list(), [])
        self.assert_safe(result)

    def test_single_article_and_local_or_credential_url_do_not_fetch(self):
        for url in (ARTICLE, 'http://127.0.0.1:8001/feed/id.rss', 'https://u:p@example.org/feed', 'https://example.org/feed#token'):
            with self.subTest(url=url):
                self.assertEqual(self.agent.execute('subscribe_rss', {'url': url})['status'], 'needs_input')
        self.fetch.assert_not_called()
        self.assertEqual(self.store.list(), [])

    def test_opml_is_not_automatically_expanded_or_registered(self):
        raw = b'<opml version="2.0"><body><outline text="First" type="rss" xmlUrl="https://example.org/child"/></body></opml>'
        result = self.feed(raw=raw)
        self.assertEqual(result['code'], 'single_feed_required')
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.store.list(), [])

    def test_later_publication_keeps_existing_update_semantics(self):
        result = self.feed()
        self.now = '2026-10-16T12:00:00+08:00'
        raw = self.rss().replace(b'<guid>old</guid>', b'<guid>new</guid>').replace(
            b'Wed, 14 Oct 2026 10:00:00 +0800', b'Fri, 16 Oct 2026 10:00:00 +0800')
        report = self.store.refresh(result['source']['source_id'], fetcher=lambda _: raw)
        self.assertEqual(report['update_counts']['new_publication'], 1)
        snapshot = SubscriptionUpdates(self.store).snapshot()
        self.assertEqual(snapshot['counts']['baseline_history'], 1)
        self.assertEqual(snapshot['counts']['new_publication'], 1)

    def test_wechat_link_is_local_unverified_note_and_reuses_after_tracking_cleanup(self):
        first = self.agent.execute('save_link', {'url': ARTICLE, 'wechat': True})
        second = self.agent.execute('save_link', {'url': 'https://mp.weixin.qq.com/s/test-article?scene=2', 'wechat': True})
        self.assertEqual(first['status'], 'completed')
        self.assertTrue(second['reused'])
        self.assertEqual(first['note']['id'], second['note']['id'])
        note = self.notes.get(first['note']['id'])['note']
        self.assertIsNone(note['source'])
        self.assertFalse(note['market_denominator_eligible'])
        self.assertIn('未订阅整个公众号', note['comment'])
        self.assertNotIn('PRIVATE_TRACKING', note['text'])
        self.assertEqual(self.notes.list()['count'], 1)
        self.assertEqual(self.store.list(), [])
        self.fetch.assert_not_called()
        self.assert_safe(first)

    def test_long_wechat_link_keeps_article_identity_only(self):
        url = 'https://mp.weixin.qq.com/s?__biz=MzA0MDAwMDAwMA%3D%3D&mid=123&idx=1&sn=0123456789abcdef0123456789abcdef&key=PRIVATE_TRACKING'
        result = self.agent.execute('save_link', {'url': url, 'wechat': True})
        self.assertEqual(result['status'], 'completed')
        note = self.notes.get(result['note']['id'])['note']
        self.assertIn('__biz=', note['text'])
        self.assertNotIn('PRIVATE_TRACKING', note['text'])
        self.assert_safe(result)

    def test_generic_article_links_are_not_fetched_or_misrepresented_as_fulltext(self):
        result = self.agent.execute('save_link', {'url': 'https://example.org/article', 'wechat': False})
        self.assertEqual(result['note']['body_status'], 'link_only_not_article_body')
        self.assertFalse(result['subscribed_account'])
        self.fetch.assert_not_called()
        for url in ('https://u:p@example.org/article', 'https://example.org/a?token=PRIVATE_FEED_TOKEN'):
            self.assertEqual(self.agent.execute('save_link', {'url': url, 'wechat': False})['status'], 'needs_input')

    def test_link_deduplication_across_instances_is_transactional(self):
        other = AgentSources(self.store, self.importer, self.werss,
                             NarrativeNotes(self.tmp.name, Mock(), Mock(), clock=lambda: self.now))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda agent: agent.execute('save_link', {'url': ARTICLE, 'wechat': True}), [self.agent, other]))
        self.assertEqual(sum(result['created'] for result in results), 1)
        self.assertEqual(self.notes.list()['count'], 1)

    def test_missing_config_does_not_search_or_start_qr(self):
        self.werss.state.return_value = {'configured': False, 'enabled': False}
        result = self.agent.execute('search_wechat', {'query': '合成公众号'})
        self.assertEqual(result['status'], 'needs_config')
        self.assertEqual(result['next_action'], 'configure_werss')
        self.werss.search.assert_not_called()
        self.werss.qr_start.assert_not_called()

    def test_search_returns_choices_without_selecting_first_or_echoing_url(self):
        self.werss.search.return_value = {'search_id': 'opaque-search', 'candidates': [
            {'candidate_id': 'choice-a', 'name': '同名账号A', 'description': '合成简介', 'already_subscribed': False},
            {'candidate_id': 'choice-b', 'name': '同名账号B https://example.org/?token=PRIVATE_FEED_TOKEN', 'description': 'https://example.org/?token=PRIVATE_FEED_TOKEN'}], 'has_more': False}
        result = self.agent.execute('search_wechat', {'query': '合成公众号'})
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(len(result['choices']), 2)
        self.assertEqual(result['search_id'], 'opaque-search')
        self.werss.subscribe.assert_not_called()
        self.assert_safe(result)

    def test_missing_wechat_authorization_has_dialogue_feedback_without_qr(self):
        self.werss.search.side_effect = ValueError('secret upstream error')
        self.werss.state.return_value = {'configured': True, 'enabled': True, 'connected': True, 'wx_authorized': False}
        result = self.agent.execute('search_wechat', {'query': '合成公众号'})
        self.assertEqual(result['code'], 'wechat_authorization_required')
        self.werss.qr_start.assert_not_called()

    def test_wechat_subscription_reports_registration_separate_from_content(self):
        self.werss.subscribe.return_value = {'status': 'registered', 'source': {
            'source_id': 'subscription-fixture', 'kind': 'wechat', 'name': '合成公众号', 'host': 'WeRSS本机服务', 'active': True}}
        result = self.agent.execute('subscribe_wechat', {'search_id': 'opaque-search', 'candidate_id': 'choice-b'})
        self.assertEqual(result['status'], 'completed')
        self.assertFalse(result['contents_imported'])
        self.werss.subscribe.assert_called_once_with('opaque-search', 'choice-b')
        self.werss.read.assert_not_called()
        self.werss.qr_start.assert_not_called()

    def test_uncertain_wechat_action_is_not_retried(self):
        self.werss.subscribe.return_value = {'status': 'uncertain', 'source': None}
        result = self.agent.execute('subscribe_wechat', {'search_id': 'opaque-search', 'candidate_id': 'choice-a'})
        self.assertEqual(result['status'], 'uncertain')
        self.assertEqual(self.werss.subscribe.call_count, 1)

    def test_subscribe_authorization_failure_uses_config_guidance(self):
        self.werss.subscribe.side_effect = ValueError('private upstream error')
        self.werss.state.return_value = {'configured': True, 'enabled': True, 'connected': True, 'wx_authorized': False}
        result = self.agent.execute('subscribe_wechat', {'search_id': 'opaque-search', 'candidate_id': 'choice-a'})
        self.assertEqual(result['status'], 'needs_config')
        self.assertEqual(result['code'], 'wechat_authorization_required')
        self.assertNotIn('private', result['message'])

    def test_unknown_actions_and_extra_args_are_not_executed(self):
        for action, args in [('delete_all', {}), ('subscribe_rss', {'url': 'https://example.org/rss', 'headers': {}}),
                             ('save_link', {'url': ARTICLE, 'wechat': 'yes'})]:
            self.assertEqual(self.agent.execute(action, args)['status'], 'needs_input')
        self.fetch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
