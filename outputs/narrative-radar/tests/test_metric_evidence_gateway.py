"""Literature cards are protected local reads with no source/model/mutation routes."""
import unittest
from unittest.mock import Mock,patch
from tests import test_werss_gateway as fixtures

PREFIX='/api/tracking/ai-labor/metric-evidence/'

class MetricEvidenceGatewayTests(unittest.TestCase):
    def setUp(self):
        self.service=Mock();self.service.public_view.return_value={'status':'ready','metrics':{}}
        self.baseline=Mock();self.fixture=fixtures.WeRSSGatewayTests()
        with patch('radar_server.MetricEvidence',return_value=self.service),patch('radar_server.AILaborBaseline',return_value=self.baseline):self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown);self.request=self.fixture.request

    def test_exact_read_checks_watch_identity_first(self):
        status,raw,_=self.request(PREFIX+'view',{'id':'topic-test'})
        self.assertEqual(status,200);self.assertIn(b'topic-test',raw)
        self.baseline._watch.assert_called_once_with('topic-test');self.service.public_view.assert_called_once_with()
        self.assertEqual(len(self.service.mock_calls),1)

    def test_unknown_watch_fails_before_registry_read_and_safe_errors(self):
        self.baseline._watch.side_effect=ValueError('PRIVATE_PATH_TEST')
        status,raw,_=self.request(PREFIX+'view',{'id':'other'})
        self.assertEqual(status,400);self.assertNotIn(b'PRIVATE_PATH_TEST',raw);self.service.public_view.assert_not_called()

    def test_get_extra_fields_foreign_origin_and_csrf_cannot_dispatch(self):
        self.assertEqual(self.request(PREFIX+'view')[0],404)
        for args in ({},{'id':'test','force':True},{'id':'test','url':'https://example.com'}):self.assertEqual(self.request(PREFIX+'view',args)[0],400)
        for kwargs in ({'csrf':False},{'origin':'https://other.example'}):self.assertEqual(self.request(PREFIX+'view',{'id':'test'},**kwargs)[0],403)
        self.assertEqual(self.service.mock_calls,[]);self.assertEqual(self.baseline.mock_calls,[])

    def test_no_mutation_fetch_or_model_route_and_only_safe_assets(self):
        for operation in ('fetch','save','release','collect','model','download'):
            self.assertEqual(self.request(PREFIX+operation,{'id':'test'})[0],400)
        for asset in ('/metric-evidence.js','/metric-evidence.css'):self.assertEqual(self.request(asset)[0],200)
        for asset in ('/config/metric_evidence_v1.json','/backend/product/metric_evidence.py'):self.assertEqual(self.request(asset)[0],404)
        self.assertEqual(self.service.mock_calls,[])

if __name__=='__main__':unittest.main()
