from pathlib import Path
import tempfile,unittest
from unittest.mock import Mock
from radar_server import bootstrap
from narrative_cli import load_store
from backend.product.etf_research import ETFResearch

ROOT=Path(__file__).resolve().parents[1]
class FakeMonitor:
    def state(self):return {'watchlist':[{'symbol':'159995.SZ'},{'symbol':'510300.SH'}],'quotes':[]}
    def history(self,symbol):return {'symbol':symbol,'rows':[],'as_of':'2026-10-14T14:00:00+08:00'}

class ETFResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p=bootstrap(ROOT);cls.catalogue=load_store(p[0],p[1],p[2]);cls.record=cls.catalogue.summary()['records'][0]
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.research=ETFResearch(ROOT,self.catalogue,FakeMonitor(),path=Path(self.tmp.name)/'research.sqlite')
    def tearDown(self):self.tmp.cleanup()
    def test_current_evidence_cannot_manufacture_narrative_correlation_or_probability(self):
        before=self.catalogue.summary()['revision'];v=self.research.view('159995.SZ',self.record['narrative_id'])
        self.assertIsNone(v['correlation']);self.assertIsNone(v['causal_effect']);self.assertIsNone(v['predictive_protocol']['probability'])
        self.assertTrue(v['source_events']);expected=self.catalogue.frozen(self.record['narrative_id'])['timeline']
        self.assertEqual([(e['kind'],e['recorded_at'],e['version']) for e in v['narrative_events']],[(e['kind'],e['recorded_at'],e['version']) for e in expected])
        shared=v['alignment'];self.assertEqual(shared['selected_symbol'],'159995.SZ')
        self.assertEqual(len(shared['modes']['daily']['points']),30)
        self.assertEqual(shared['modes']['daily']['points'][0]['value'],100)
        self.assertIsNone(shared['correlation']['value'])
        source_events=[e for e in shared['modes']['daily']['events'] if e['kind']=='source_publication']
        self.assertEqual(source_events[0]['at'],v['source_events'][0]['published_at'])
        self.assertTrue(source_events[0]['quote'])
        counts=next(m for m in shared['metrics'] if m['id']=='observed_documents')
        self.assertEqual(counts['points'][0]['value'],1)
        self.assertTrue(counts['points'][0]['at'].endswith('T23:59:59+08:00'))
        self.assertEqual(self.catalogue.summary()['revision'],before);self.assertEqual(v['model_calls'],0)
    def test_user_link_is_version_bound_hypothesis_not_exposure_or_feature(self):
        row=self.research.add_link('159995.SZ',self.record['narrative_id'],'检验有限行业关系',self.catalogue.summary()['revision'])
        self.assertFalse(row['exposure_verified']);self.assertFalse(row['eligible_for_forecast']);self.assertFalse(row['causal_effect_estimated'])
        summary=self.catalogue.summary();summary['records'][0]['version']+=1
        self.assertEqual(self.research.links('159995.SZ',summary)[0]['status'],'definition_changed_requires_review')
    def test_unknown_symbol_stale_revision_and_unknown_narrative_fail(self):
        for symbol,narrative,revision in [('600000.SH',self.record['narrative_id'],13),('159995.SZ','missing',13),('159995.SZ',self.record['narrative_id'],12)]:
            with self.assertRaises(ValueError):self.research.add_link(symbol,narrative,'观察关系待核',revision)
    def test_paper_pages_preserve_source_vs_project_formula_and_unready_metrics(self):
        audit=self.research.literature();self.assertEqual(len(audit['cards']),14)
        self.assertFalse(audit['prediction_gate']['enabled']);self.assertIsNone(audit['metric_readiness']['forecast_probability']['value'])
        self.assertTrue(all(c['locator']['pdf_pages'] for c in audit['cards']))
    def test_catalogue_change_during_read_rejects_mixed_revision_view(self):
        initial=self.catalogue.summary();changed={**initial,'revision':initial['revision']+1}
        wrapped=Mock(wraps=self.catalogue);wrapped.summary.side_effect=[initial,changed]
        self.research.catalogue=wrapped
        with self.assertRaises(ValueError):self.research.view('159995.SZ',self.record['narrative_id'])

if __name__=='__main__':unittest.main()
