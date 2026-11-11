"""History UI reads are explicit, protected and isolated from capture/release."""
import unittest
from unittest.mock import Mock,patch
from tests import test_werss_gateway as fixtures

PREFIX='/api/tracking/ai-labor/history/'

class HistoryGatewayTests(unittest.TestCase):
    def setUp(self):
        self.service=Mock();self.service.view.return_value={'series_mode':'retrospective'};self.service.document.return_value={'body':'保存原文'}
        self.fixture=fixtures.WeRSSGatewayTests()
        with patch('radar_server.AILaborHistory',return_value=self.service):self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown);self.request=self.fixture.request

    def test_read_view_and_original_document_only(self):
        cases=[('view',{'id':'topic-test','symbol':'159995.SZ'}),('document',{'id':'topic-test','run_id':'saved-run','document_id':'em:123'}),
               ('view',{'id':'topic-test','symbol':'510300.SH','group':'history-3'}),
               ('document',{'id':'topic-test','run_id':'saved-run','document_id':'em:123','group':'history-3'})]
        for operation,fields in cases:
            with self.subTest(operation=operation):
                self.service.reset_mock();self.assertEqual(self.request(PREFIX+operation,fields)[0],200)
                getattr(self.service,operation).assert_called_once_with(**fields);self.assertEqual(len(self.service.mock_calls),1)

    def test_get_unknown_fields_and_foreign_origins_cannot_dispatch(self):
        for operation in ('view','document'):
            self.assertEqual(self.request(PREFIX+operation)[0],404)
            self.assertEqual(self.request(PREFIX+operation,{'force':True})[0],400)
            self.assertEqual(self.request(PREFIX+operation,{},csrf=False)[0],403)
            self.assertEqual(self.request(PREFIX+operation,{},origin='https://other.example')[0],403)
        self.assertEqual(self.service.mock_calls,[])

    def test_no_capture_label_or_release_routes_are_exposed(self):
        for operation in ('start','collect','save','release'):
            self.assertEqual(self.request(PREFIX+operation,{})[0],400)
        self.assertEqual(self.service.mock_calls,[])

    def test_errors_are_local_guidance_or_sanitized_and_assets_are_allowlisted(self):
        self.service.view.side_effect=ValueError('历史测量口径发生变化')
        status,raw,_=self.request(PREFIX+'view',{'id':'x','symbol':'159995.SZ'})
        self.assertEqual(status,400);self.assertIn('历史测量口径',raw.decode())
        self.service.view.side_effect=RuntimeError('PRIVATE_INTERNAL_TEST')
        status,raw,_=self.request(PREFIX+'view',{'id':'x','symbol':'159995.SZ'})
        self.assertEqual(status,400);self.assertNotIn(b'PRIVATE_INTERNAL_TEST',raw)
        for resource in ('/ai-labor-history.js','/ai-labor-history.css'):self.assertEqual(self.request(resource)[0],200)
        self.assertEqual(self.request('/backend/product/ai_labor_history.py')[0],404)

if __name__=='__main__':unittest.main()
