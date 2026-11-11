from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from backend.product.sector_news_collect import SectorNewsCollector
from backend.product.sector_news_online import OnlineSectorSession, publication_options, validate_scope
from backend.product.sector_news_web_import import SectorNewsWebImport, digest, pack
from backend.product.sector_news_brief import SectorNewsBrief
from harness.run_sector_news import run_sector_news
from tests.test_sector_news_collect import Plans
from tests.test_sector_news_web_import import manifest


def scope():
    return {'sector_id': 'semiconductor', 'day': '2026-10-19', 'etf_tickers': ['159995.SZ'],
        'theme_terms': ['半导体', '芯片'], 'carry_forward_run_ids': [], 'query_seeds': [
            {'id': 'query-policy', 'query': '半导体 政策 2026-10-19', 'reason': '产业政策', 'source_kind': 'policy'},
            {'id': 'query-industry', 'query': '半导体 产业链 2026-10-19', 'reason': '产业动态', 'source_kind': 'industry'},
            {'id': 'query-company', 'query': '公司甲 2026-10-19', 'reason': '已披露持仓公司', 'source_kind': 'verified_holding',
                'holding_evidence': {'company_name': '公司甲', 'report_period': '2026-06-30', 'available_at': '2026-09-01', 'source_sha256': 'a' * 64}}]}


class FakeClient:
    def __init__(self):
        self.calls = []
    def search(self, query, count=5):
        self.calls.append(('search', query))
        code = str(len(self.calls))
        raw = json.dumps({'query': query, 'code': code})
        return {'status': 'ok', 'raw_response_text': raw, 'raw_response_sha256': digest(raw), 'results': [
            {'id': 'result-' + code, 'title': '半导体公司设备研发进展', 'url': 'https://source.example/' + code,
                'snippet': '检索摘要不能作为正文', 'provider_date': '2026-10-19', 'site_name': '测试来源'}]}
    def fetch(self, result_id):
        self.calls.append(('fetch', result_id))
        code = result_id.split('-')[-1]
        content = '半导体公司设备研发进展\n发布时间：2026-10-19 10:30\n公司甲提出回购建议，尚需董事会审议，不能视为已经完成回购。\n设备进展仍取决于测试和投产条件。'
        raw = json.dumps({'content': content}, ensure_ascii=False)
        return {'status': 'ok', 'result': {'url': 'https://source.example/' + code, 'title': '半导体公司设备研发进展',
            'content': content, 'content_sha256': digest(content), 'captured_at': '2026-10-19T16:00:00+08:00',
            'raw_response_text': raw, 'raw_response_sha256': digest(raw)}}


def model(session):
    context = session.call('get_sector_scope', {})
    items = []
    for seed in context['scope']['query_seeds']:
        search = session.call('search_sector_web', {'query_id': seed['id']})
        read = session.call('read_sector_page', {'result_id': search['results'][0]['id']})
        quote = session.call('inspect_quote', {'page_id': read['page_id'], 'quote_option_id': read['quote_options'][0]['quote_option_id']})
        pub = next(row for row in read['publication_options'] if row['eligible'])
        items.append({'page_id': read['page_id'], 'summary': '公司提出回购建议，仍需审议，不能理解为已完成回购。',
            'category': 'company', 'event_key': 'proposed-buyback-' + read['page_id'],
            'publication_option_id': pub['option_id'], 'quote_id': quote['quote_id']})
    return {'schema_version': 'sector-online-answer-v1', 'scope_hash': session.scope_hash,
        'headline': '半导体公司动态', 'overview': '本期材料涉及尚待审议的回购提议及研发条件。', 'items': items}


def distinct_review(payload):
    return {'schema_version': 'sector-event-review-v1', 'scope_hash': payload['scope_hash'], 'review_input_hash': payload['review_input_hash'],
        'assignments': [{'page_id': row['page_id'], 'event_key': row['candidate_key'], 'decision': 'distinct_event',
            'reason': '不同主体或不同具体行动，应保持独立。', 'event': {'subject': row['page_id'], 'action': '回购建议', 'period': '2026-10-19', 'stage': 'proposal'}}
            for row in payload['candidates']], 'existing_signatures': []}


def same_event_review(payload):
    value = distinct_review(payload)
    if not value['assignments']:
        return value
    signature = {'subject': '公司甲', 'action': '回购提议', 'period': '2026-10-19', 'stage': 'proposal'}
    prior = payload['existing_events']
    if prior:
        target = prior[0]['event_key']
        value['existing_signatures'] = [{'event_key': target, 'event': signature}]
        for row in value['assignments']:
            row.update(event_key=target, decision='same_event_as_existing', event=deepcopy(signature))
    else:
        target = value['assignments'][0]['event_key']
        for index, row in enumerate(value['assignments']):
            row.update(event_key=target, decision='distinct_event' if index == 0 else 'same_event_as_candidate', event=deepcopy(signature))
    return value


def reviewed(session, answer, reviewer=distinct_review):
    return session.apply_event_review(answer, reviewer(session.prepare_event_review(answer)))


class SectorOnlineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.collector = SectorNewsCollector(self.root, Plans(), executor=lambda *_: self.fail('No old adapter execution'))
        self.client = FakeClient(); self.events = []
        self.out = self.root / '.private-social/online/test'
    def tearDown(self):
        self.temp.cleanup()
    def session(self, value=None, bounds=None):
        return OnlineSectorSession(self.root, value or scope(), self.out, self.client, task_limits=bounds,
            callbacks=self.events.append, collector=self.collector)

    def test_injected_model_client_runs_full_machine_chain_without_codex_or_network(self):
        report = run_sector_news(self.root, scope(), self.out, client=self.client, model_runner=model,
            collector=self.collector, callbacks=self.events.append, event_reviewer=distinct_review)
        self.assertEqual(report['status'], 'completed')
        self.assertTrue(report['runtime_process_reaped'])
        self.assertTrue(report['local_service_closed'])
        self.assertTrue(report['coverage']['all_three_research_kinds_searched'])
        brief = SectorNewsBrief(self.root, self.collector).get(report['brief_id'])
        self.assertEqual(brief['generation_mode'], 'machine_source_summary')
        self.assertEqual(brief['reviewer'], 'deepseek_harness')
        self.assertFalse(brief['semantic_support_automatically_certified'])
        for section in brief['sections']:
            for item in section['items']:
                self.assertEqual(item['source_kind'], 'machine_web_source_text')
                self.assertEqual(item['publication_contract'], 'sector-web-publication-machine-v1')
                self.assertIsNone(item['page_search_minute_matches'])
                self.assertLessEqual(len(item['quotes'][0]['quote']), 25)
        count = len(self.client.calls)
        self.assertEqual(run_sector_news(self.root, scope(), self.out, client=self.client, model_runner=model, collector=self.collector, event_reviewer=distinct_review), report)
        self.assertEqual(len(self.client.calls), count)

    def test_check_mode_does_not_search_call_model_import_or_publish(self):
        report = run_sector_news(self.root, scope(), self.out, check=True, client=self.client,
            model_runner=lambda *_: self.fail('No model turn'), collector=self.collector)
        self.assertEqual(report['status'], 'checked')
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.collector.recent(), [])

    def test_publication_edited_event_unknown_and_conflict_are_not_today_release(self):
        for content in ('编辑日期：2026-10-19 10:30\n事件', '计划活动时间：2026-10-19 10:30\n事件',
                '正文中提及2026-10-19市场变化。', '发布时间：2026-10-19 10:30\n发布时间：2026-10-19 11:30',
                '发布日期：2026-10-01\n施行日期：2026-10-19\n政策正文。',
                '发布时间：2026-10-18\n公司称将于2026-10-19启动回购。',
                '网站导航\n2026-10-19\n发布日期：2026-10-01\n正文'):
            self.assertFalse(any(row['eligible'] for row in publication_options(content, '2026-10-19')))
        options = publication_options('公告日期：2026-10-19\n公告正文', '2026-10-19')
        self.assertTrue(options[0]['eligible']); self.assertIsNone(options[0]['published_at'])

    def test_scope_missing_future_holding_evidence_and_query_escape_rejected(self):
        frozen = scope(); frozen['query_seeds'][-1]['holding_evidence']['available_at'] = '2026-10-20'
        with self.assertRaises(ValueError): validate_scope(frozen)
        session = self.session()
        with self.assertRaises(ValueError): session.call('search_sector_web', {'query_id': 'query-secret'})
        with self.assertRaises(ValueError): session.call('read_sector_page', {'result_id': 'https://evil.example'})
        with self.assertRaises(ValueError): session.call('shell', {'command': 'echo hi'})
        self.assertEqual(self.client.calls, [])

    def test_answer_must_bind_read_date_and_inspected_exact_quote(self):
        session = self.session(); answer = model(session)
        for change in (lambda a: a['items'][0].update(quote_id='invented'),
                lambda a: a['items'][0].update(publication_option_id='invented'),
                lambda a: a.update(scope_hash='wrong')):
            value = deepcopy(answer); change(value)
            with self.assertRaises(ValueError): session.prepare_event_review(value)
        self.assertEqual(self.collector.recent(), [])

    def test_search_budget_reports_unqueried_seeds_and_does_not_call_provider(self):
        session = self.session(bounds={'max_searches': 1})
        session.call('get_sector_scope', {})
        session.call('search_sector_web', {'query_id': 'query-policy'})
        refused = session.call('search_sector_web', {'query_id': 'query-industry'})
        self.assertIn('budget', refused['status'])
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(session.coverage()['unqueried_query_ids'], ['query-industry', 'query-company'])
        self.assertFalse(session.coverage()['all_three_research_kinds_searched'])

    def test_old_codex_web_story_and_receipt_are_preserved_in_machine_augmentation(self):
        prior_view = SectorNewsWebImport(self.root, self.collector).import_manifest(manifest())
        service = SectorNewsBrief(self.root, self.collector)
        doc = prior_view['documents'][0]
        prior = service.publish_reviewed(prior_view['run']['run_id'], '2026-10-19', [{
            'document_id': doc['document_id'], 'summary': '设备研发仍需完成测试，不等于量产。', 'short_quote': {'start': 0, 'end': 10}}],
            '此前设备进展', '此前已发布的设备进展。', '此前Codex逐篇复核。')
        frozen = scope(); frozen['carry_forward_run_ids'] = [prior['run_id']]
        frozen['existing_brief'] = {'brief_id': prior['brief_id'], 'hash': prior['hash']}
        session = self.session(frozen); report = session.publish(reviewed(session, model(session)))
        updated = service.get(report['brief_id'])
        self.assertEqual(updated['coverage']['included_article_count'], 4)
        self.assertEqual(report['coverage']['inherited_story_count'], 1)
        inherited = [item for section in updated['sections'] for item in section['items'] if item.get('inherited_summary_from')]
        self.assertEqual(inherited[0]['summary'], '设备研发仍需完成测试，不等于量产。')
        self.assertEqual(inherited[0]['inherited_summary_from']['original_reviewer'], 'codex_editor')
        self.assertEqual(service.get(prior['brief_id']), prior)

    def test_duplicate_machine_event_keys_keep_one_and_preserve_other_candidates(self):
        session = self.session(); answer = model(session)
        for item in answer['items']: item['event_key'] = 'same-event'
        report = session.publish(reviewed(session, answer, same_event_review))
        self.assertEqual(report['coverage']['published_story_count'], 1)
        self.assertEqual(len(report['omissions']), 2)
        self.assertEqual(self.collector.view(report['run_id'])['coverage']['candidate_count'], 3)

    def test_no_new_or_all_duplicate_content_does_not_replace_prior_headline_or_brief(self):
        prior_view = SectorNewsWebImport(self.root, self.collector).import_manifest(manifest())
        service = SectorNewsBrief(self.root, self.collector)
        doc = prior_view['documents'][0]
        prior = service.publish_reviewed(prior_view['run']['run_id'], '2026-10-19', [{
            'document_id': doc['document_id'], 'summary': '此前有效摘要。', 'short_quote': {'start': 0, 'end': 10}}],
            '此前有效标题', '此前有效概览。', '旧稿已经逐篇阅读。')
        frozen = scope(); frozen['carry_forward_run_ids'] = [prior['run_id']]
        frozen['prior_brief'] = {'brief_id': prior['brief_id'], 'hash': prior['hash']}
        session = self.session(frozen); answer = model(session)
        for item in answer['items']: item['event_key'] = 'prior-' + doc['document_id']
        report = session.publish(reviewed(session, answer, same_event_review))
        self.assertEqual(report['status'], 'no_new_material')
        self.assertEqual(report['brief_id'], prior['brief_id'])
        self.assertEqual(report['run_id'], prior['run_id'])
        self.assertEqual(len(self.collector.recent()), 1)
        self.assertEqual(service.latest(day='2026-10-19'), prior)
        answer['items'] = []; answer['headline'] = '无来源新标题不许替换'
        repeated = session.publish(reviewed(session, answer))
        self.assertEqual(repeated['status'], 'no_new_material')
        self.assertEqual(service.get(prior['brief_id'])['headline'], '此前有效标题')

    def test_obvious_proposal_to_completed_upgrade_is_refused_before_import(self):
        session = self.session(); answer = model(session)
        answer['items'][0]['summary'] = '公司已完成股份回购。'
        with self.assertRaisesRegex(ValueError, '回购提议'):
            session.prepare_event_review(answer)
        self.assertEqual(self.collector.recent(), [])

    def test_failed_or_tampered_runner_receipt_cannot_trigger_a_paid_replay(self):
        report = run_sector_news(self.root, scope(), self.out, client=self.client, model_runner=model, collector=self.collector, event_reviewer=distinct_review)
        before = len(self.client.calls)
        (self.out / 'report.json').write_text('{}', encoding='utf8')
        with self.assertRaises(ValueError):
            run_sector_news(self.root, scope(), self.out, client=self.client, model_runner=model, collector=self.collector)
        self.assertEqual(len(self.client.calls), before)

    def test_event_review_locks_all_source_tools_and_cannot_change_draft(self):
        session = self.session(); answer = model(session)
        with self.assertRaisesRegex(ValueError, '语义复核'):
            session.publish(answer)
        payload = session.prepare_event_review(answer); before = list(self.client.calls)
        for name, args in [('get_sector_scope', {}), ('search_sector_web', {'query_id': 'query-policy'}),
                ('read_sector_page', {'result_id': next(iter(session.results))}),
                ('inspect_quote', {'page_id': answer['items'][0]['page_id'], 'quote_option_id': 'anything'})]:
            with self.assertRaisesRegex(ValueError, '锁定'):
                session.call(name, args)
        changed = deepcopy(answer); changed['overview'] = '二次复核不能修改初稿内容。'
        with self.assertRaises(ValueError): session.apply_event_review(changed, distinct_review(payload))
        self.assertEqual(self.client.calls, before)
        self.assertEqual(self.collector.recent(), [])

    def test_event_review_rejects_unknown_missing_duplicate_and_foreign_event_mapping(self):
        session = self.session(); answer = model(session)
        payload = session.prepare_event_review(answer); original = distinct_review(payload)
        variants = []
        value = deepcopy(original); value['assignments'].pop(); variants.append(value)
        value = deepcopy(original); value['assignments'].append(value['assignments'][0]); variants.append(value)
        value = deepcopy(original); value['assignments'][0]['page_id'] = 'foreign-page'; variants.append(value)
        value = deepcopy(original); value['assignments'][0]['event_key'] = 'foreign-event'; variants.append(value)
        value = deepcopy(original); value['review_input_hash'] = '0' * 64; variants.append(value)
        for value in variants:
            with self.subTest(value=value):
                with self.assertRaises(ValueError): session.apply_event_review(answer, value)
        self.assertIsNone(session.reviewed_answer_hash)
        self.assertEqual(self.collector.recent(), [])

    def test_peer_event_cycles_chains_and_different_four_factors_are_rejected(self):
        session = self.session(); answer = model(session)
        payload = session.prepare_event_review(answer); original = same_event_review(payload)
        variants = []
        for factor, value in [('subject', '公司乙'), ('action', '另一公告'), ('period', '2027年'), ('stage', 'completed')]:
            review = deepcopy(original); review['assignments'][1]['event'][factor] = value; variants.append(review)
        review = deepcopy(original)
        review['assignments'][0].update(decision='same_event_as_candidate', event_key=payload['candidates'][1]['candidate_key'])
        variants.append(review)
        review = deepcopy(original)
        review['assignments'][2]['event_key'] = payload['candidates'][1]['candidate_key']; variants.append(review)
        for value in variants:
            with self.subTest(value=value):
                with self.assertRaises(ValueError): session.apply_event_review(answer, value)
        result = session.publish(session.apply_event_review(answer, original))
        brief = SectorNewsBrief(self.root, self.collector).get(result['brief_id'])
        self.assertEqual(brief['model_turns_completed'], 2)
        self.assertEqual(brief['semantic_event_review']['status'], 'completed')
        self.assertEqual(brief['semantic_event_review']['result_sha256'], digest(json.dumps(original, ensure_ascii=False, sort_keys=True, separators=(',', ':'))))
        self.assertEqual(brief['overview'], answer['overview'])

    def test_prior_machine_event_keys_are_stable_across_context_review_and_inheritance(self):
        first = self.session(); published = first.publish(reviewed(first, model(first)))
        service = SectorNewsBrief(self.root, self.collector); prior = service.get(published['brief_id'])
        frozen = scope(); frozen['carry_forward_run_ids'] = [prior['run_id']]
        frozen['prior_brief'] = {'brief_id': prior['brief_id'], 'hash': prior['hash']}
        second = OnlineSectorSession(self.root, frozen, self.root / '.private-social/online/second', self.client, collector=self.collector)
        context = second.call('get_sector_scope', {})
        expected = {item['event_key'] for section in prior['sections'] for item in section['items']}
        self.assertEqual({item['event_key'] for item in context['existing_stories']}, expected)
        answer = model(second); payload = second.prepare_event_review(answer)
        self.assertEqual({item['event_key'] for item in payload['existing_events']}, expected)
        report = second.publish(second.apply_event_review(answer, distinct_review(payload)))
        updated = service.get(report['brief_id'])
        inherited = {item['event_key'] for section in updated['sections'] for item in section['items'] if item.get('inherited_summary_from')}
        self.assertEqual(inherited, expected)
        self.assertEqual(service.get(prior['brief_id']), prior)

    def test_cached_search_uses_original_receipt_clock_and_no_new_http_claim(self):
        search = self.client.search
        def cached(query, count=5):
            result = search(query, count)
            result.update(cache_reused=True, receipt={'requested_at': '2026-10-19T08:12:03+08:00', 'network_requested': True})
            return result
        self.client.search = cached
        session = self.session(); session.call('get_sector_scope', {})
        result = session.call('search_sector_web', {'query_id': 'query-policy'})
        self.assertTrue(result['cache_reused'])
        self.assertEqual(session.searches['query-policy']['searched_at'], '2026-10-19T08:12:03+08:00')
        self.assertEqual(session.coverage()['search_cache_reused'], 1)
        self.assertEqual(session.coverage()['search_http_this_task'], 0)

    def test_runner_without_valid_independent_review_never_imports_or_publishes(self):
        for index, reviewer in enumerate((None, lambda payload: {'schema_version': 'invalid'})):
            report = run_sector_news(self.root, scope(), self.root / ('.private-social/online/refused-' + str(index)),
                client=self.client, model_runner=model, collector=self.collector, event_reviewer=reviewer)
            self.assertEqual(report['status'], 'failed')
            self.assertIsNone(report['brief_id'])
            self.assertEqual(self.collector.recent(), [])

    def test_review_narrow_format_normalization_preserves_raw_and_exact_semantic_factors(self):
        prior_view = SectorNewsWebImport(self.root, self.collector).import_manifest(manifest())
        service = SectorNewsBrief(self.root, self.collector); doc = prior_view['documents'][0]
        prior = service.publish_reviewed(prior_view['run']['run_id'], '2026-10-19', [{
            'document_id': doc['document_id'], 'summary': '此前有效摘要。', 'short_quote': {'start': 0, 'end': 10}}],
            '此前有效标题', '此前有效概览。', '旧稿已经逐篇阅读。')
        frozen = scope(); frozen['carry_forward_run_ids'] = [prior['run_id']]
        frozen['prior_brief'] = {'brief_id': prior['brief_id'], 'hash': prior['hash']}
        session = self.session(frozen); answer = model(session); payload = session.prepare_event_review(answer)
        review = distinct_review(payload); old = same_event_review(payload)
        review['assignments'][0] = old['assignments'][0]
        signature = old['existing_signatures'][0]
        review['existing_signatures'] = [{'event_key': signature['event_key'], **signature['event']}]
        for index in (1, 2):
            review['assignments'][index]['event_key'] = payload['candidates'][index]['proposed_event_key']
        original = deepcopy(review); raw_response = '```json\n' + pack(review) + '\n```'
        (session.out / 'event_review_raw.txt').write_text(raw_response, encoding='utf8')
        revised = session.apply_event_review(answer, review)
        self.assertEqual(review, original)
        expected_keys = {payload['existing_events'][0]['event_key'], *[row['candidate_key'] for row in payload['candidates'][1:]]}
        self.assertEqual({item['event_key'] for item in revised['items']}, expected_keys)
        self.assertEqual({key: session.event_review['assignments'][0][key] for key in ('decision', 'reason', 'event')},
            {key: original['assignments'][0][key] for key in ('decision', 'reason', 'event')})
        self.assertEqual(session.event_review['existing_signatures'], [signature])
        saved = json.loads((session.out / 'event_review_model_output.json').read_text(encoding='utf8'))
        receipt = json.loads((session.out / 'event_review_normalization.json').read_text(encoding='utf8'))
        self.assertEqual(saved, original)
        self.assertEqual(receipt['parsed_model_output_sha256'], digest(pack(original)))
        self.assertEqual(receipt['raw_model_response_sha256'], digest((session.out / 'event_review_raw.txt').read_bytes()))
        self.assertEqual(receipt['canonical_result_sha256'], digest(pack(session.event_review)))
        self.assertEqual(len(receipt['conversions']), 3)
        self.assertFalse(receipt['semantic_changes_performed'])
        report = session.publish(revised)
        self.assertEqual(report['coverage']['new_story_count'], 2)
        self.assertEqual(report['coverage']['inherited_story_count'], 1)
        # An initial alias colliding with a real old event cannot be converted
        # into a distinct new event, even when unique among proposed aliases.
        answer['items'][0]['event_key'] = payload['existing_events'][0]['event_key']
        payload = session.prepare_event_review(answer); review = distinct_review(payload)
        review['assignments'][0]['event_key'] = answer['items'][0]['event_key']
        with self.assertRaises(ValueError): session.apply_event_review(answer, review)

    def test_review_aliases_only_allow_own_unique_nonconflicting_initial_key(self):
        session = self.session(); answer = model(session); payload = session.prepare_event_review(answer)
        for alias in ('arbitrary-new-key', payload['candidates'][1]['proposed_event_key'], payload['candidates'][1]['candidate_key']):
            review = distinct_review(payload); review['assignments'][0]['event_key'] = alias
            with self.subTest(alias=alias):
                with self.assertRaises(ValueError): session.apply_event_review(answer, review)
        # A shared proposed alias has no unique candidate identity and must not
        # be guessed into two different roots.
        answer['items'][0]['event_key'] = answer['items'][1]['event_key'] = 'ambiguous-shared-proposed-key'
        payload = session.prepare_event_review(answer); review = distinct_review(payload)
        review['assignments'][0]['event_key'] = 'ambiguous-shared-proposed-key'
        with self.assertRaises(ValueError): session.apply_event_review(answer, review)
        # Peer references never gain the proposed-key compatibility branch.
        review = same_event_review(payload)
        review['assignments'][1]['event_key'] = payload['candidates'][0]['proposed_event_key']
        with self.assertRaises(ValueError): session.apply_event_review(answer, review)
        self.assertEqual(self.collector.recent(), [])

    def test_flat_signature_normalization_does_not_allow_mixed_or_extra_fields(self):
        session = self.session(); answer = model(session); payload = session.prepare_event_review(answer)
        for extra in ({'reason': 'extra'}, {'event': {'subject': '不能与平铺混用'}}):
            review = distinct_review(payload)
            review['existing_signatures'] = [{'event_key': 'foreign-event', 'subject': '公司甲', 'action': '回购',
                'period': '2026-10-19', 'stage': 'proposal', **extra}]
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError): session.apply_event_review(answer, review)
        self.assertIsNone(session.reviewed_answer_hash)


if __name__ == '__main__': unittest.main()
