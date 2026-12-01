from contextlib import closing
from copy import deepcopy
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.public_discussion import capture, parse, plan, ReadFailure, fetch
from backend.product.public_sources import PublicSources, saved_documents, connect, load
from tests.test_opencli_sources import WX_URL, envelope, markdown_reply
from backend.product.narrative_tracking import NarrativeTracking
from tests.test_narrative_tracking import Product, Monitor, Onboarding, Research

AT = '2026-10-21T12:00:00+00:00'
POST = {'id': 'abc123', 'title': 'AI and jobs', 'selftext': 'AI changes jobs. I am worried.',
        'author': 'example', 'created_utc': 1790000000, 'score': None}


def encoded(value):
    return json.dumps(value).encode()


def reddit_reader(url, deadline):
    if '/posts/' in url:
        return encoded({'data': [POST]})
    return encoded({'data': [{'id': 'def456', 'body': 'AI can create jobs too.', 'author': 'second',
                            'created_utc': 1790000100, 'link_id': 't3_abc123', 'parent_id': 't3_abc123'}]})


class AdapterTests(unittest.TestCase):
    def test_reddit_posts_comments_preserve_unknowns(self):
        r = capture('reddit', reader=reddit_reader)
        self.assertEqual(r['status'], 'completed')
        self.assertEqual(len(r['responses']), 2)
        self.assertEqual(len(r['documents']), 2)
        post, comment = r['documents']
        self.assertEqual(post['body'], POST['selftext'])
        self.assertIsNone(post['engagement']['score'])
        self.assertFalse(post['body_complete'])
        self.assertEqual(comment['parent_id'], 't3_abc123')
        self.assertFalse(post['metric_eligible'])

    def test_deleted_and_title_only_are_not_full_bodies(self):
        records = [{**POST, 'selftext': '[removed]'}, {**POST, 'id': 'aaa111', 'selftext': ''}]
        docs, _, _ = parse('reddit', 'posts', encoded({'data': records}), AT, '')
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]['source_kind'], 'title_only')
        self.assertFalse(docs[0]['body_complete'])

    def test_bad_schema_not_successful_empty(self):
        r = capture('reddit', reader=lambda *a: b'{"message":"denied"}')
        self.assertEqual(r['status'], 'failed')
        self.assertEqual(r['failures'][0]['code'], 'schema_error')
        self.assertEqual(len(r['responses']), 1)

    def test_partial_refusal_preserves_first_page_no_retry(self):
        calls = []
        def reader(url, deadline):
            calls.append(url)
            if len(calls) > 1:
                raise ReadFailure('rate_limited', 429)
            return reddit_reader(url, deadline)
        r = capture('reddit', reader=reader)
        self.assertEqual(r['status'], 'partial')
        self.assertEqual(len(r['documents']), 1)
        self.assertEqual(len(calls), 2)

    def test_permission_denial_distinct_from_platform_denial(self):
        def reader(*args):
            raise PermissionError(10013, 'restricted')
        r = capture('v2ex', reader=reader)
        self.assertEqual(r['failures'][0]['code'], 'network_permission_denied')
        self.assertIsNone(r['responses'][0]['http_status'])

    def test_no_arbitrary_destinations_or_query_injection(self):
        for provider, parameter in [('reddit', 'stocks&limit=1000'), ('rsshub', '../secret'), ('v2ex', 'https://localhost'), ('x', '')]:
            with self.assertRaises(ValueError):
                plan(provider, parameter)
        with self.assertRaises(ReadFailure):
            fetch('https://127.0.0.1/private', 100000000)

    def test_non_public_dns_rejected_before_connection(self):
        with patch('backend.adapters.public_discussion.socket.getaddrinfo', return_value=[(0, 0, 0, '', ('127.0.0.1', 443))]):
            with self.assertRaises(ReadFailure) as e:
                fetch(plan('v2ex')['url'], 100000000)
        self.assertEqual(e.exception.code, 'non_public_address')

    def test_hn_bounded_tree_and_html_text(self):
        urls = []
        def reader(url, deadline):
            urls.append(url)
            if 'newstories' in url:
                return encoded([1, 2, 3, 4])
            pid = int(url.rsplit('/', 1)[-1].split('.')[0])
            return encoded({'id': pid, 'type': 'story' if pid < 4 else 'comment', 'title': 'AI jobs',
                'text': '<p>AI &amp; jobs</p>', 'time': 1790000000, 'by': 'author', 'kids': [pid + 10] if pid < 4 else []})
        r = capture('hackernews', reader=reader)
        self.assertEqual(len(urls), 7)
        self.assertEqual(len(r['documents']), 6)
        self.assertIn('AI & jobs', r['documents'][0]['body'])

    def test_markets_never_become_text_sentiment(self):
        r = capture('polymarket', reader=lambda *a: encoded({'data': [{'id': '1', 'question': 'Will AI change jobs?', 'outcomes': '["Yes","No"]', 'outcomePrices': '["0.6","0.4"]'}]}))
        self.assertEqual(r['status'], 'completed')
        self.assertEqual(r['documents'], [])
        self.assertEqual(len(r['markets']), 1)

    def test_v2ex_publication_missing_is_unknown(self):
        d, _, _ = parse('v2ex', 'listing', encoded([{'id': 10, 'title': 'AI', 'content': 'AI影响就业', 'created': None, 'member': {}}]), AT, '')
        self.assertIsNone(d[0]['published_at'])
        self.assertIsNone(d[0]['verified_provider_identity']['account_key'])

    def test_opencli_parameter_validation(self):
        self.assertEqual(plan('xueqiu_opencli')['parameter'], '')
        self.assertEqual(plan('xueqiu_opencli', '159995.SZ')['parameter'], 'SZ159995')
        self.assertEqual(plan('zsxq_opencli', '123: 芯片')['parameter'], '123:芯片')
        for value in ('', 'x' * 81, '芯片\n', 'https://example.invalid', '--help'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan('weixin_opencli', value)

    def test_rss_summary_keeps_incomplete_status(self):
        raw = b'<rss version="2.0"><channel><item><guid>1</guid><title>AI</title><description>AI and jobs</description></item></channel></rss>'
        d, _, _ = parse('rsshub', 'listing', raw, AT, 'https://rsshub.app/github/issue/DIYgod/RSSHub')
        self.assertEqual(d[0]['source_kind'], 'feed_description_or_summary')
        self.assertFalse(d[0]['body_complete'])


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tracking = NarrativeTracking(self.root, Product([]), Onboarding(), Monitor(), Research())
        self.watch = self.tracking.create(title='AI就业', proposition='AI改变就业', term_groups=[['AI']], cause='AI', effect='就业', symbols=[], reason='集成测试')['watch']
        self.calls = 0
        def collector(provider, parameter):
            self.calls += 1
            return capture(provider, parameter, reader=reddit_reader)
        self.service = PublicSources(self.tracking, collector=collector)

    def tearDown(self):
        self.temp.cleanup()

    def collect(self, request='request-0000000001'):
        return self.service.collect(self.watch['id'], self.watch['revision'], 'reddit', 'stocks', request)

    def test_opencli_bundle_replays_and_keeps_sticky_refusal(self):
        def runner(command, **kwargs):
            if command[2] == 'search':
                return envelope([{'url': WX_URL}, {'url': WX_URL + 'refused'}])
            if WX_URL + 'refused' in command:
                return envelope([{'title': 'Error', 'status': 'failed — verification', 'saved': '-'}])
            return markdown_reply(command)
        service = PublicSources(self.tracking, opencli_runner=runner)
        with patch('backend.adapters.opencli_sources.resolve_opencli_command', return_value=['stub']):
            result = service.collect(self.watch['id'], 1, 'weixin_opencli', '芯片', 'replay-opencli-0001')
        run = result['run']
        self.assertEqual((run['status'], run['document_count'], run['market_count']), ('partial', 1, 0))
        self.assertEqual(run['failures'][0]['code'], 'access_denied')
        with patch.object(service, 'opencli_runner', None):
            self.assertTrue(service.collect(self.watch['id'], 1, 'weixin_opencli', '芯片', 'replay-opencli-0001')['reused'])
            with self.assertRaisesRegex(ValueError, '暂停状态'):
                service.collect(self.watch['id'], 1, 'weixin_opencli', '芯片', 'replay-opencli-0002')
        with closing(connect(service.path)) as db:
            row = db.execute('SELECT * FROM runs WHERE id=?', (run['id'],)).fetchone()
            batch = load(db, row)
            raw = db.execute('SELECT body FROM responses WHERE run_id=?', (run['id'],)).fetchone()[0]
            docs, markets, bundle = parse('weixin_opencli', 'opencli_bundle', raw, batch['finished_at'], None)
        self.assertEqual((docs, markets), (batch['documents'], batch['markets']))
        self.assertEqual((docs[0]['platform'], docs[0]['body']), ('wechat', '芯片行业正文。'))
        self.assertFalse(docs[0]['body_complete'])
        self.assertEqual(len(bundle['originals']), 4)
        self.assertNotIn(str(self.root), str(run))

    def test_actual_scan_document_and_provider_identity(self):
        r = self.collect()['run']
        result = self.tracking.scan(self.watch['id'], self.watch['revision'])
        self.assertEqual(result['evidence_count'], 2)
        view = self.tracking.view(self.watch['id'])
        evidence = view['evidence'][0]
        doc = self.tracking.document(self.watch['id'], evidence['id'])
        self.assertTrue(doc)
        self.assertTrue(evidence['provider_identity']['account_key'].startswith('reddit:'))
        self.assertFalse(evidence['metric_eligible'])
        self.assertGreaterEqual(evidence['available_at'], r['finished_at'])
        self.assertEqual(self.calls, 1)

    def test_request_idempotency_and_scope_binding(self):
        first = self.collect()
        second = self.collect()
        self.assertEqual(first['run']['id'], second['run']['id'])
        self.assertTrue(second['reused'])
        self.assertEqual(self.calls, 1)
        with self.assertRaises(ValueError):
            self.service.collect(self.watch['id'], 1, 'reddit', 'investing', 'request-0000000001')

    def test_history_and_scan_never_trigger_collection(self):
        self.service.history(self.watch['id'])
        self.tracking.scan(self.watch['id'], 1)
        self.assertEqual(self.calls, 0)

    def test_immutable_raw_and_manifest(self):
        self.collect()
        with closing(connect(self.service.path)) as db:
            for sql in ('DELETE FROM runs', 'UPDATE runs SET payload="changed"', 'DELETE FROM responses', 'UPDATE responses SET body=x\'00\''):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)

    def test_replay_fails_if_raw_does_not_match_projection(self):
        self.collect()
        with closing(connect(self.service.path)) as db, db:
            db.execute('DROP TRIGGER responses_no_update')
            db.execute("UPDATE responses SET body=? WHERE ordinal=0", (encoded({'data': []}),))
        rows, scopes, gaps = saved_documents(self.service.path, self.watch['id'])
        self.assertEqual(rows, [])
        self.assertTrue(gaps)

    def test_other_watch_cannot_read(self):
        r = self.collect()['run']
        other = self.tracking.create(title='另一个观察', proposition='AI改变成本', term_groups=[['AI']], cause='AI', effect='成本', symbols=[], reason='隔离')['watch']
        self.assertEqual(self.service.history(other['id'])['runs'], [])
        with self.assertRaises(ValueError):
            self.service.document(other['id'], r['id'], r['documents'][0]['doc_id'])

    def test_disabled_and_stale_definitions_no_network(self):
        self.service.enabled = False
        with self.assertRaises(ValueError):
            self.collect()
        self.service.enabled = True
        with self.assertRaises(ValueError):
            self.service.collect(self.watch['id'], 999, 'reddit', '', 'request-0000000002')
        self.assertEqual(self.calls, 0)

    def test_refusal_is_sticky_and_not_zero_discussion(self):
        def deny(*a):
            raise ReadFailure('access_denied', 403)
        self.service.collector = lambda p, q: capture(p, q, reader=deny)
        self.assertEqual(self.collect()['run']['status'], 'failed')
        with self.assertRaises(ValueError):
            self.collect('request-0000000002')
        rows, scopes, gaps = saved_documents(self.service.path, self.watch['id'])
        self.assertEqual(rows, [])
        self.assertEqual(scopes[0]['status'], 'failed')
        self.assertTrue(gaps)


if __name__ == '__main__':
    unittest.main()
