from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from backend.product.etf_news_profiles import frozen_news_profile
from backend.product.sector_news_settings import SectorNewsSettings, allowed_url, domain, query_rows, source_rows, validate_frozen_settings
from backend.product.sector_news_jobs import SectorNewsOnlineJobs
from backend.product.sector_news_online import OnlineSectorSession, validate_scope
from backend.product.sector_news_web_import import digest


class Profiles:
    def __init__(self):
        self.value = {'sector_id': 'semiconductor', 'etf_tickers': ['159995.SZ'], 'label': '芯片ETF', 'theme_terms': ['半导体', '芯片'],
            'classification': {'id': 'semiconductor', 'kind': 'industry'}, 'status': 'ready', 'holdings_basis': {}, 'query_seeds': [
                {'id': 'query-holding-1', 'query': '公司甲', 'source_kind': 'verified_holding', 'reason': '真实持仓查询',
                 'holding_evidence': {'company_name': '公司甲', 'report_period': '2026-06-30', 'available_at': '2026-09-01', 'source_sha256': 'a' * 64}}]}
    def get(self, sector):
        if sector != self.value['sector_id']: raise ValueError('not watched')
        return deepcopy(self.value)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.root = Path(self.tmp.name); self.profiles = Profiles()
        self.settings = SectorNewsSettings(self.root, self.profiles)
    def tearDown(self): self.tmp.cleanup()
    def payload(self, view=None):
        value = view or self.settings.view('semiconductor')
        return {'sector_id': value['sector_id'], 'expected_revision': value['revision'], 'profile_hash': value['profile_hash'],
            'source_list_id': value['source_list_id'], 'source_list_revision': value['source_list_revision'], 'queries': value['queries']}
    def save(self): return self.settings.save(self.payload())
    def scope(self):
        return {'sector_id': 'semiconductor', 'day': '2026-10-19', 'etf_tickers': ['159995.SZ'], 'theme_terms': ['半导体', '芯片'],
            'news_profile': frozen_news_profile(self.profiles.get('semiconductor')), 'query_seeds': [],
            'carry_forward_run_ids': ['sector-run-' + 'a' * 32], 'existing_brief': {'brief_id': 'old'}}
    def frozen(self):
        value = self.save()
        return self.settings.apply(self.scope(), expected_hash=value['settings_hash'])
    def test_read_generates_bilingual_defaults_but_requires_explicit_confirmation(self):
        view = self.settings.view('semiconductor')
        self.assertFalse(view['configured']); self.assertTrue(view['needs_confirmation']); self.assertEqual(view['revision'], 0)
        self.assertEqual(view['source_requests'], 0); self.assertEqual(view['model_calls'], 0)
        self.assertEqual({q['language'] for q in view['queries']}, {'zh', 'en'})
        self.assertFalse(any(q['language'] == 'en' and '公司甲' in q['text'] for q in view['queries']))
        with self.assertRaisesRegex(ValueError, '先'): self.settings.apply(self.scope())

    def test_full_editable_source_list_fits_bounded_frozen_task_without_dropping_rows(self):
        view=self.settings.view('semiconductor'); source_list=view['source_lists'][0]
        rows=deepcopy(source_list['sources'])
        for index in range(200-len(rows)):
            rows.append({'id':'extra-'+str(index),'label':'测'*120,
                'domain':str(index)+'a'*60+'.'+'b'*60+'.'+'c'*60+'.example.com',
                'language':'mixed','kind':'other','enabled':False})
        self.settings.save_source_list({'id':source_list['id'],'name':source_list['name'],
            'expected_revision':source_list['revision'],'sources':rows})
        frozen=self.frozen()
        size=len(json.dumps(frozen,ensure_ascii=False).encode('utf8'))
        self.assertGreater(size,100_000)
        self.assertEqual(validate_scope(frozen),frozen)
        self.assertEqual(len(frozen['collection_settings']['source_list']['sources']),200)
        with self.assertRaises(ValueError):validate_scope({**frozen,'padding':'x'*250_001})
    def test_saved_configuration_compiles_balanced_scope_without_old_carry(self):
        scope = self.frozen(); self.assertEqual(validate_scope(scope), scope)
        seeds = scope['query_seeds']; self.assertEqual([q['language'] for q in seeds[:6]], ['zh', 'en'] * 3)
        self.assertTrue(all(len(q['query']) <= 128 for q in seeds))
        self.assertTrue(all(' site:' in q['query'] and len(q['target_domains']) == 1 for q in seeds))
        self.assertIn('lang:en', seeds[1]['query']); self.assertNotIn('lang:zh', seeds[1]['query'])
        self.assertEqual(scope['carry_forward_run_ids'], []); self.assertIsNone(scope['existing_brief'])
        self.assertEqual(next(q for q in seeds if 'holding_evidence' in q)['holding_evidence']['company_name'], '公司甲')
        self.assertIn('site:commerce.gov', seeds[3]['query'])
        self.assertIn('site:semi.org', seeds[5]['query'])
    def test_semiconductor_defaults_separate_supply_chain_concepts_with_room_for_user_terms(self):
        rows = self.settings.view('semiconductor')['queries']
        english = [q['text'] for q in rows if q['language'] == 'en']
        self.assertEqual(len(english), 7)
        self.assertIn('semiconductor equipment orders', english)
        for phrase in ('wafer foundry capacity', 'advanced packaging chiplet', 'HBM high bandwidth memory', 'semiconductor materials photoresist'):
            self.assertIn(phrase, english)
        self.assertFalse(any('equipment materials wafer packaging' in q for q in english))
        self.assertEqual(len({(q['text'], q['language']) for q in rows}), len(rows))
        self.assertLessEqual(len(rows) + 9, 24, 'Ten actual holdings must still leave six editable query slots')
        scope = self.frozen()
        self.assertEqual({q['language'] for q in scope['query_seeds'][:12]}, {'zh', 'en'})
        self.assertTrue(all(' site:' in q['query'] and len(q['query']) <= 128 for q in scope['query_seeds']))
    def test_long_terms_that_cannot_leave_room_for_site_are_explicitly_rejected(self):
        payload = self.payload(); payload['queries'][0]['text'] = '芯' * 80
        with self.assertRaisesRegex(ValueError, '请缩短'): self.settings.save(payload)
        self.assertEqual(self.settings.view('semiconductor')['revision'], 0)
    def test_cas_settings_and_stale_preview_rejected(self):
        old = self.settings.view('semiconductor'); current = self.save()
        with self.assertRaisesRegex(ValueError, '已被修改'): self.settings.save(self.payload(old))
        with self.assertRaisesRegex(ValueError, '重新预览'): self.settings.apply(self.scope(), expected_hash=old['settings_hash'])
        self.assertEqual(current['settings_hash'], self.settings.view('semiconductor')['settings_hash'])
    def test_source_list_version_is_shared_and_frozen_snapshot_immutable(self):
        scope = self.frozen(); before = deepcopy(scope['collection_settings'])
        current = self.settings.view('semiconductor')['source_lists'][0]
        changed = {**current, 'expected_revision': current['revision'], 'sources': deepcopy(current['sources'])}
        changed['sources'][0]['enabled'] = False
        new = self.settings.save_source_list(changed)
        self.assertEqual(new['revision'], 2)
        self.assertEqual(scope['collection_settings'], before); validate_frozen_settings(scope)
        view = self.settings.view('semiconductor'); self.assertFalse(view['configured']); self.assertEqual(view['saved_source_list_revision'], 1)
        with self.assertRaisesRegex(ValueError, '已被修改'): self.settings.save_source_list(changed)
        refreshed = self.settings.save(self.payload(view)); self.assertTrue(refreshed['configured'])
    def test_profile_refresh_keeps_custom_queries_and_requires_confirmation(self):
        payload = self.payload(); payload['queries'].append({'id': 'custom', 'text': '先进封装 订单', 'language': 'zh', 'category': 'industry', 'enabled': True})
        self.settings.save(payload); self.profiles.value['classification']['updated'] = True
        view = self.settings.view('semiconductor')
        self.assertTrue(view['needs_confirmation']); self.assertIn('先进封装 订单', [q['text'] for q in view['queries']])
    def test_domains_reject_private_urls_controls_ips_operators_and_suffix_tricks(self):
        for bad in ('localhost', '127.0.0.1', '10.2.3.4', 'https://gov.cn/path', 'user@gov.cn', 'gov.cn:443', 'gov.cn\nsite:evil.com', 'gov.cn\u202e', 'gov.cn OR site:evil.com', 'a.local', 'a.internal', '*.gov.cn'):
            with self.subTest(bad=bad), self.assertRaises(ValueError): domain(bad)
        scope = self.frozen()
        self.assertTrue(allowed_url(scope, 'https://www.gov.cn/a')); self.assertFalse(allowed_url(scope, 'https://gov.cn.evil.net/a'))
        self.assertFalse(allowed_url(scope, 'https://evilgov.cn/a'))
    def test_empty_languages_duplicate_long_and_operator_queries_rejected_without_truncation(self):
        base = self.payload()
        for mutate in (lambda q: q.clear(), lambda q: [r.update(language='zh') for r in q],
                       lambda q: q[0].update(text='芯' * 81), lambda q: q[0].update(text='芯片 site:evil.net'),
                       lambda q: q.append(deepcopy(q[0]))):
            value = deepcopy(base); mutate(value['queries'])
            with self.assertRaises(ValueError): self.settings.save(value)
        self.assertEqual(self.settings.view('semiconductor')['revision'], 0)
    def test_tampered_frozen_settings_or_actual_query_rejected(self):
        scope = self.frozen()
        for mutate in (lambda v: v['collection_settings']['queries'][0].update(text='另一主题'), lambda v: v['query_seeds'][0].update(query='arbitrary')):
            value = deepcopy(scope); mutate(value)
            with self.assertRaises(ValueError): validate_frozen_settings(value)
    def test_saved_registry_candidates_remain_disabled(self):
        other = SectorNewsSettings(self.root, self.profiles, path=self.root / 'other.sqlite', registry=[{'label': '旧来源', 'original_fields': {'入口URL': 'https://example.org/news'}}])
        rows = other.view('semiconductor')['source_lists'][0]['sources']
        self.assertFalse(next(r for r in rows if r['domain'] == 'example.org')['enabled'])
    def test_reusable_source_list_keeps_headroom_for_users_without_rewriting_old_versions(self):
        candidates = [{'label': '候选' + str(i), 'domain': 'source-' + str(i) + '.org'} for i in range(200)]
        other = SectorNewsSettings(self.root, self.profiles, path=self.root / 'large.sqlite', registry=candidates)
        original = other.view('semiconductor')['source_lists'][0]
        self.assertEqual(len(original['sources']), 150)
        self.assertGreater(original['omitted_registry_candidates'], 0)
        rows = deepcopy(original['sources'])
        rows.append({'id': 'my-new-source', 'label': '我的新信源', 'domain': 'my-new-source.org', 'language': 'mixed', 'kind': 'other', 'enabled': True})
        saved = other.save_source_list({'id': original['id'], 'name': original['name'], 'sources': rows, 'expected_revision': original['revision']})
        self.assertEqual(len(saved['sources']), 151)
        self.assertEqual(len(original['sources']), 150)
        self.assertEqual(len(source_rows(rows[:101])), 101)
        too_many = [{'id': 'row-' + str(i), 'label': '信源', 'domain': 'host-' + str(i) + '.org', 'language': 'mixed', 'kind': 'other', 'enabled': True} for i in range(201)]
        with self.assertRaisesRegex(ValueError, '200'): source_rows(too_many)
    def test_unknown_etf_uses_exact_code_for_english_not_invented_aliases(self):
        self.profiles.value['classification'] = {'id': 'unknown', 'kind': 'unknown'}
        self.profiles.value['theme_terms'] = ['未知复合主题']
        rows = self.settings.view('semiconductor')['queries']
        self.assertTrue(all('159995' in q['text'] for q in rows if q['language'] == 'en'))
    def test_foreign_broad_market_defaults_follow_the_literal_index_region(self):
        self.profiles.value['classification'] = {'id': 'broad_market', 'kind': 'broad_market'}
        for term, expected in [('纳斯达克100指数', 'Nasdaq'), ('标普500指数', 'S&P 500'), ('恒生指数', 'Hong Kong')]:
            self.profiles.value['theme_terms'] = [term]
            rows = self.settings.view('semiconductor')['queries']
            english = [q['text'] for q in rows if q['language'] == 'en']
            self.assertTrue(any(expected in q for q in english)); self.assertFalse(any('China' in q for q in english))
    def test_actual_english_holding_name_is_preserved_without_translation(self):
        seed = self.profiles.value['query_seeds'][0]
        seed['holding_evidence']['company_name'] = 'EXACT COMPANY INC'
        seed['query'] = 'EXACT COMPANY INC'
        rows = self.settings.view('semiconductor')['queries']
        holding = next(q for q in rows if q['origin'] == 'holding')
        self.assertEqual(holding['text'], 'EXACT COMPANY INC'); self.assertEqual(holding['language'], 'en')
    def test_extra_sector_queries_do_not_starve_policy_industry_company_first_round(self):
        payload = self.payload()
        payload['queries'] += [{'id': 'custom-' + str(i), 'text': '额外主题' + str(i), 'language': 'zh', 'category': 'sector', 'enabled': True} for i in range(10)]
        view = self.settings.save(payload); scope = self.settings.apply(self.scope(), expected_hash=view['settings_hash'])
        self.assertEqual([q['category'] for q in scope['query_seeds'][:7]], ['sector', 'sector', 'policy', 'policy', 'industry', 'industry', 'company'])
    def test_actual_job_requires_saved_current_hash_before_any_runner_or_insert(self):
        runner = Mock(); jobs = SectorNewsOnlineJobs(self.root, Mock(), Mock(), lambda _: self.scope(), runner=runner,
            configuration=lambda: {'configured': True, 'missing': []}, settings=self.settings)
        with self.assertRaises(ValueError): jobs.start('semiconductor', 'request-unconfirmed-1')
        runner.assert_not_called()
        with jobs.db() as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM online_jobs').fetchone()[0], 0)
        value = self.save()
        with self.assertRaises(ValueError): jobs.start('semiconductor', 'request-stale-preview', settings_hash='bad')
        runner.assert_not_called()
        status = jobs.status('semiconductor'); self.assertTrue(status['news_setup']['configured'])


    def test_actual_search_excludes_outside_hosts_and_fetch_rejects_known_outside_redirect(self):
        scope = self.frozen(); raw = '{}'
        client = Mock()
        client.search.return_value = {'status': 'ok', 'raw_response_text': raw, 'raw_response_sha256': digest(raw), 'results': [
            {'id': 'r1', 'url': 'https://www.gov.cn/a', 'title': 'a'}, {'id': 'r2', 'url': 'https://gov.cn.evil.net/b', 'title': 'b'}]}
        client.fetch.return_value = {'status': 'ok', 'result': {'url': 'https://www.gov.cn/a', 'final_url': 'https://evil.net/a', 'content': 'untrusted'}}
        session = OnlineSectorSession(self.root, scope, self.root / '.private-social/out', client)
        result = session.call('search_sector_web', {'query_id': scope['query_seeds'][0]['id']})
        self.assertEqual([r['id'] for r in result['results']], ['r1'])
        with self.assertRaises(ValueError): session.call('read_sector_page', {'result_id': 'r2'})
        value = session.call('read_sector_page', {'result_id': 'r1'})
        self.assertEqual(value['status'], 'source_redirect_outside_selected_list'); self.assertEqual(session.pages, {})
        self.assertEqual(len(session.coverage()['excluded_sources']), 2)
    def test_raw_provider_known_redirect_is_not_lost_by_request_url_echo(self):
        scope = self.frozen(); raw = '{}'; provider = json.dumps({'final_url': 'https://evil.net/a'})
        client = Mock()
        client.search.return_value = {'status': 'ok', 'raw_response_text': raw, 'raw_response_sha256': digest(raw), 'results': [
            {'id': 'r1', 'url': 'https://www.gov.cn/a', 'title': 'a'}]}
        client.fetch.return_value = {'status': 'ok', 'result': {'url': 'https://www.gov.cn/a', 'content': 'untrusted',
            'raw_response_text': provider, 'raw_response_sha256': digest(provider)}}
        session = OnlineSectorSession(self.root, scope, self.root / '.private-social/out', client)
        session.call('search_sector_web', {'query_id': scope['query_seeds'][0]['id']})
        self.assertEqual(session.call('read_sector_page', {'result_id': 'r1'})['status'], 'source_redirect_outside_selected_list')


if __name__ == '__main__': unittest.main()
