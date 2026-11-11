from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from backend.product.sector_news_brief import SectorNewsBrief
from backend.product.sector_news_collect import SectorNewsCollector
from backend.product.sector_news_online import OnlineSectorSession, validate_scope
from backend.product.sector_news_web_import import (SectorNewsWebImport, GENERIC_MACHINE_VERSION,
    validate_news_profile, profile_binding, digest, pack)
from harness.run_sector_news import run_sector_news
from tests.test_sector_news_collect import Plans
from tests.test_sector_news_online import FakeClient, model, distinct_review, reviewed, scope
from tests.test_sector_news_web_import import manifest


def profile(ticker='510300.SH', label='沪深300ETF华泰柏瑞'):
    value = {'schema_version': 'etf-news-profile-v1',
        'sector_id': 'semiconductor' if ticker == '159995.SZ' else 'etf-' + ticker.lower().replace('.', '-'),
        'label': label, 'etf_tickers': [ticker], 'theme_terms': ['沪深300', '宏观经济'],
        'basis': {'classification': 'broad_market', 'holdings_basis': {'report_period': '2026-06-30', 'current_holdings': False}}}
    value['profile_hash'] = digest(pack(value))
    return value


def generic_scope(frozen=None):
    value = scope(); value['news_profile'] = frozen or profile()
    for key in ('sector_id', 'etf_tickers', 'theme_terms'):
        value[key] = deepcopy(value['news_profile'][key])
    value['query_seeds'][-1]['source_kind'] = 'reported_holding'
    value['query_seeds'][-1]['holding_evidence'].update(non_official=True, source_url='https://fund.example/holding')
    return value


def generic_manifest(frozen=None):
    value = manifest(); value.update(schema_version=GENERIC_MACHINE_VERSION, profile=frozen or profile())
    value['sector_id'] = value['profile']['sector_id']
    return value


class SectorNewsProfilePipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.collector = SectorNewsCollector(self.root, Plans(), executor=lambda *_: self.fail('No old source execution'))
        self.importer = SectorNewsWebImport(self.root, self.collector)
        self.briefs = SectorNewsBrief(self.root, self.collector); self.client = FakeClient()

    def tearDown(self):
        self.temp.cleanup()

    def test_profile_hash_single_ticker_market_and_scope_are_strict(self):
        self.assertEqual(validate_news_profile(profile()), profile())
        self.assertEqual(profile_binding(profile()), ('etf-510300-sh', ['510300.SH']))
        self.assertEqual(validate_scope(generic_scope())['news_profile'], profile())
        for change in (lambda p: p.update(profile_hash='0' * 64), lambda p: p.update(etf_tickers=['159995.SZ']),
                lambda p: p.update(sector_id='semiconductor'), lambda p: p.update(status='enabled'),
                lambda p: p.update(etf_tickers=['510300.SH', '159995.SZ'])):
            value = profile(); change(value)
            with self.assertRaises(ValueError): validate_news_profile(value)
        value = generic_scope(); value['etf_tickers'] = ['159995.SZ']
        with self.assertRaises(ValueError): validate_scope(value)
        value = generic_scope(); value['theme_terms'] = ['未被冻结的新主题']
        with self.assertRaises(ValueError): validate_scope(value)
        value = generic_scope(); value.pop('news_profile')
        with self.assertRaises(ValueError): validate_scope(value)

    def test_reported_holding_requires_nonofficial_proof_url_and_available_period(self):
        for change in (lambda e: e.pop('non_official'), lambda e: e.update(non_official=False),
                lambda e: e.update(source_url='http://127.0.0.1/private'), lambda e: e.update(report_period='当期'),
                lambda e: e.update(available_at='2026-10-20'), lambda e: e.update(source_sha256='guessed')):
            value = generic_scope(); change(value['query_seeds'][-1]['holding_evidence'])
            with self.assertRaises(ValueError): validate_scope(value)
        self.assertEqual(validate_scope(scope()), scope())

    def test_generic_online_chain_uses_frozen_profile_title_sector_and_storage(self):
        report = run_sector_news(self.root, generic_scope(), self.root / '.private-social/online/generic',
            client=self.client, model_runner=model, event_reviewer=distinct_review, collector=self.collector)
        self.assertEqual(report['status'], 'completed')
        run = self.collector.view(report['run_id'])['run']; brief = self.briefs.get(report['brief_id'])
        self.assertEqual(run['profile'], profile())
        self.assertEqual(brief['schema_version'], 'sector-news-brief-v2')
        self.assertEqual(brief['news_profile'], profile())
        self.assertEqual(brief['etf_tickers'], ['510300.SH'])
        self.assertEqual(brief['sector_id'], 'etf-510300-sh')
        self.assertEqual(brief['title'], '沪深300ETF华泰柏瑞当日资讯')
        self.assertEqual(brief['generation_mode'], 'machine_source_summary')
        self.assertEqual(brief['model_turns_completed'], 2)
        self.assertEqual(report['coverage']['successful_queries_by_kind']['verified_holding'], 0)
        self.assertEqual(report['coverage']['successful_queries_by_kind']['reported_holding'], 1)
        self.assertTrue(report['coverage']['all_three_research_kinds_searched'])
        self.assertEqual(self.briefs.latest('etf-510300-sh', '2026-10-19'), brief)
        reference = self.briefs.latest_reference('etf-510300-sh', '2026-10-19')
        self.assertEqual(reference['brief_id'], brief['brief_id'])
        self.assertEqual(reference['profile_hash'], profile()['profile_hash'])
        self.assertFalse(reference['source_evidence_revalidated'])
        self.assertNotIn('sections', reference)
        self.assertIsNone(self.briefs.latest('semiconductor', '2026-10-19'))
        with closing(sqlite3.connect(self.briefs.path)) as db:
            self.assertEqual(db.execute('SELECT sector_id FROM sector_news_briefs WHERE brief_id=?', (brief['brief_id'],)).fetchone()[0], 'etf-510300-sh')
        raw = json.loads((self.collector.private / report['run_id'] / 'web-import/manifest.json').read_text(encoding='utf8'))
        self.assertEqual(raw['schema_version'], GENERIC_MACHINE_VERSION)
        self.assertEqual(raw['profile'], profile())
        self.assertFalse(brief['semantic_support_automatically_certified'])

    def test_new_import_version_is_explicit_and_legacy_fingerprint_stays_unchanged(self):
        legacy = self.importer.import_manifest(manifest())
        legacy_before = deepcopy(legacy)
        generic = self.importer.import_manifest(generic_manifest())
        self.assertNotEqual(generic['run']['run_id'], legacy['run']['run_id'])
        self.assertEqual(generic['run']['profile'], profile())
        self.assertEqual(self.importer.import_manifest(manifest()), legacy_before)
        for value in (dict(manifest(), sector_id='etf-510300-sh'),
                dict(manifest(), profile=profile()), dict(generic_manifest(), sector_id='semiconductor')):
            with self.assertRaises(ValueError): self.importer.import_manifest(value)
        missing = generic_manifest(); missing.pop('profile')
        with self.assertRaises(ValueError): self.importer.import_manifest(missing)
        self.assertEqual(self.importer.import_manifest(generic_manifest()), generic)

    def test_cross_etf_carry_and_prior_are_rejected_before_source_calls_or_import(self):
        semi = self.importer.import_manifest(manifest())
        other = self.importer.import_manifest(generic_manifest(profile('510500.SH', '中证500ETF')))
        for old in (semi, other):
            value = generic_manifest(); value['carry_forward_run_ids'] = [old['run']['run_id']]
            with self.assertRaises(ValueError): self.importer.import_manifest(value)
            frozen = generic_scope(); frozen['carry_forward_run_ids'] = [old['run']['run_id']]
            with self.assertRaises(ValueError):
                OnlineSectorSession(self.root, frozen, self.root / '.private-social/cross', self.client, collector=self.collector)
        doc = semi['documents'][0]
        prior = self.briefs.publish_reviewed(semi['run']['run_id'], '2026-10-19', [{
            'document_id': doc['document_id'], 'summary': '半导体原有摘要。', 'short_quote': {'start': 0, 'end': 10}}],
            '半导体旧标题', '半导体旧概览。', '旧来源复核。')
        current = self.importer.import_manifest(generic_manifest())
        frozen = generic_scope(); frozen['carry_forward_run_ids'] = [current['run']['run_id']]
        frozen['prior_brief'] = {'brief_id': prior['brief_id'], 'hash': prior['hash']}
        with self.assertRaises(ValueError):
            OnlineSectorSession(self.root, frozen, self.root / '.private-social/cross-prior', self.client, collector=self.collector)
        self.assertEqual(self.client.calls, [])

    def test_same_etf_updated_profile_can_inherit_without_rewriting_old_frozen_basis(self):
        first = OnlineSectorSession(self.root, generic_scope(), self.root / '.private-social/first', self.client, collector=self.collector)
        report = first.publish(reviewed(first, model(first)))
        old = self.briefs.get(report['brief_id'])
        updated_profile = profile(); updated_profile['theme_terms'].append('经济增长')
        updated_profile['profile_hash'] = digest(pack({key: val for key, val in updated_profile.items() if key != 'profile_hash'}))
        frozen = generic_scope(updated_profile); frozen['carry_forward_run_ids'] = [old['run_id']]
        frozen['prior_brief'] = {'brief_id': old['brief_id'], 'hash': old['hash']}
        second = OnlineSectorSession(self.root, frozen, self.root / '.private-social/second', self.client, collector=self.collector)
        new_report = second.publish(reviewed(second, model(second)))
        current = self.briefs.get(new_report['brief_id'])
        self.assertEqual(current['news_profile'], updated_profile)
        self.assertEqual(current['coverage']['included_article_count'], 6)
        self.assertEqual(new_report['coverage']['inherited_story_count'], 3)
        self.assertEqual(self.briefs.get(old['brief_id']), old)
        self.assertNotEqual(old['news_profile']['profile_hash'], current['news_profile']['profile_hash'])


if __name__ == '__main__':
    unittest.main()
