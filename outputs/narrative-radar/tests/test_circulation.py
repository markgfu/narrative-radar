import copy
import unittest

from backend.product.circulation import observations
from backend.text.corpus import digest


def document(identity, body, published='2026-10-13T22:00:00+08:00', platform='news', base=None):
    return {'doc_id': identity, 'base_doc_id': base or identity, 'body_hash': digest(body),
            'published_at': published, 'platform': platform}


def dossier(documents, links, version=1):
    return {'record': {'narrative_id': 'narrative-test', 'version': version,
                      'definition': {'title':'test','cause':'cause','effect':'effect','condition':'unspecified','horizon':'unspecified'},
                      'evidence': [{'version': v, 'relation': relation, 'candidate_id': 'c-' + str(index),
                                    'candidate': {'doc_id': key, 'body_hash': documents[key]['body_hash']}}
                                   for index, (key, relation, v) in enumerate(links)]},
            'snapshot_id': 'test-snapshot', 'dataset_id': 'test-corpus',
            'evidence_as_of': '2026-10-14T00:00:00+08:00',
            'catalog_as_of': '2026-10-14T01:00:00+08:00'}


class CirculationTests(unittest.TestCase):
    def test_multiple_explanations_and_versions_are_not_multiple_sources(self):
        docs = {'a': document('a', 'first'),
                'a@version-2': document('a@version-2', 'revision', base='a')}
        result = observations(dossier(docs, [('a', 'same_claim', 1), ('a', 'same_claim', 1),
                                             ('a@version-2', 'same_claim', 1)]), docs)
        self.assertEqual(result['source_documents'], 1)
        self.assertEqual(result['document_versions'], 2)
        self.assertEqual(result['current_explanation_links'], 3)
        self.assertEqual(result['publication_days'], [{'day': '2026-10-13', 'source_documents': 1}])
        self.assertFalse(result['persistence_established'])

    def test_identical_cross_platform_text_is_not_independent_adoption(self):
        docs = {'a': document('a', 'identical'), 'b': document('b', 'identical', platform='x')}
        result = observations(dossier(docs, [('a', 'same_claim', 1), ('b', 'same_claim', 1)]), docs)
        self.assertEqual(result['source_documents'], 2)
        self.assertEqual(result['exact_body_groups'], 1)
        self.assertEqual(result['identical_body_cross_document_groups'], 1)
        self.assertIsNone(result['independent_origin_groups'])
        self.assertIsNone(result['adoption_stance_counts'])
        self.assertIsNone(result['verified_author_accounts'])

    def test_counterargument_counts_as_discussion_but_context_does_not(self):
        docs = {k: document(k, k) for k in ('a', 'b', 'c')}
        links = [('a', 'same_claim', 1), ('b', 'counterargument', 1), ('c', 'related_context', 1)]
        result = observations(dossier(docs, links), docs)
        self.assertEqual(result['source_documents'], 2)
        self.assertEqual(result['current_context_links'], 1)
        self.assertEqual(result['relation_documents'], {'same_claim': 1, 'counterargument': 1})
        self.assertIsNone(result['adoption_stance_counts'])

    def test_old_definition_evidence_not_used_for_new_definition(self):
        docs = {k: document(k, k) for k in ('a', 'b')}
        result = observations(dossier(docs, [('a', 'same_claim', 1), ('b', 'same_claim', 2)], 2), docs)
        self.assertEqual(result['source_documents'], 1)
        self.assertEqual(result['historical_definition_links'], 1)

    def test_missing_or_conflicting_dates_are_not_now_or_two_day_persistence(self):
        docs = {'a': document('a', 'a', None), 'b': document('b', 'b'),
                'b@version-2': document('b@version-2', 'edit', '2026-10-14T00:00:00+08:00', base='b')}
        result = observations(dossier(docs, [(key, 'same_claim', 1) for key in docs]), docs)
        self.assertEqual(result['publication_days'], [])
        self.assertEqual(result['unknown_publication_documents'], 2)
        self.assertEqual(result['conflicting_publication_documents'], 1)

    def test_dates_use_beijing_publication_not_capture_or_registration(self):
        docs = {'a': document('a', 'a', '2026-10-13T23:00:00Z')}
        result = observations(dossier(docs, [('a', 'same_claim', 1)]), docs)
        self.assertEqual(result['publication_days'][0]['day'], '2026-10-14')
        self.assertFalse(result['automatic_promotion_enabled'])
        self.assertIsNone(result['priority_tracking_eligible'])

    def test_same_document_can_hold_both_directions_without_two_authors(self):
        docs = {'a': document('a', 'a')}
        result = observations(dossier(docs, [('a', 'same_claim', 1), ('a', 'counterargument', 1)]), docs)
        self.assertEqual(result['source_documents'], 1)
        self.assertEqual(sum(result['relation_documents'].values()), 2)
        self.assertTrue(result['relation_counts_may_overlap'])

    def test_projection_is_read_only_and_rejects_changed_originals(self):
        docs = {'a': document('a', 'a')}
        original = dossier(docs, [('a', 'same_claim', 1)])
        before = copy.deepcopy(original)
        observations(original, docs)
        self.assertEqual(before, original)
        docs['a']['body_hash'] = digest('changed')
        with self.assertRaises(ValueError): observations(original, docs)

    def test_recovered_accounts_are_not_independent_people_or_adoption(self):
        docs = {'a': document('a', 'a'), 'b': document('b', 'b'), 'c':document('c','c')}
        identities = {k:{'status':'raw_provider_fields_recovered','account_key':'same-platform-account','references':[]}
                      for k in ('a','b')}
        result = observations(dossier(docs,[(k,'same_claim',1) for k in docs]),docs,identities)
        self.assertEqual(result['recovered_provider_accounts'],1)
        self.assertEqual(result['provider_account_documents_recovered'],2)
        self.assertEqual(result['provider_account_documents_unknown'],1)
        self.assertIsNone(result['independent_origin_groups'])
        self.assertIsNone(result['adoption_stance_counts'])

    def test_failed_raw_recovery_is_unknown_and_explained(self):
        docs={'a':document('a','a')}
        result=observations(dossier(docs,[('a','same_claim',1)]),docs,
                            {'a':{'status':'raw_verification_failed','account_key':None,'references':[]}})
        self.assertIsNone(result['recovered_provider_accounts'])
        self.assertEqual(result['raw_verification_failed_documents'],1)
        self.assertTrue(any('失败' in gap for gap in result['gaps']))


if __name__ == '__main__': unittest.main()
