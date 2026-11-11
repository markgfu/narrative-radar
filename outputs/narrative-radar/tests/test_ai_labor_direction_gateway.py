"""Direction APIs stay explicit, protected and bounded; no source/model calls."""
import json
import unittest
from http.client import HTTPConnection
from unittest.mock import Mock,patch
from tests import test_werss_gateway as fixtures

PREFIX='/api/tracking/ai-labor/direction/'


class DirectionGatewayTests(unittest.TestCase):
    def setUp(self):
        self.service=Mock()
        for name in ('view','document','save','release'):getattr(self.service,name).return_value={'kind':name}
        self.fixture=fixtures.WeRSSGatewayTests()
        with patch('radar_server.AILaborDirection',return_value=self.service):self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.request=self.fixture.request

    def test_exact_read_save_release_are_distinct(self):
        cases=[('view',{'id':'topic-test'}),('document',{'id':'topic-test','run_id':'run-test','document_id':'doc-test'}),
               ('save',{'id':'topic-test','run_id':'run-test','document_id':'doc-test','expected_revision':0,'review':{}}),
               ('release',{'id':'topic-test','run_id':'run-test','expected_revision':0})]
        for route,fields in cases:
            with self.subTest(route=route):
                self.service.reset_mock();self.assertEqual(self.request(PREFIX+route,fields)[0],200)
                getattr(self.service,route).assert_called_once_with(**fields)
                self.assertEqual(len(self.service.mock_calls),1)

    def test_no_implicit_get_unknown_fields_or_foreign_origin(self):
        for route in ('view','document','save','release'):
            self.assertEqual(self.request(PREFIX+route)[0],404)
            self.assertEqual(self.request(PREFIX+route,{'force':True})[0],400)
            self.assertEqual(self.request(PREFIX+route,{},csrf=False)[0],403)
            self.assertEqual(self.request(PREFIX+route,{},origin='https://foreign.example')[0],403)
        self.assertEqual(self.service.mock_calls,[])

    def test_private_coding_provenance_cannot_be_set_as_outer_field(self):
        fields={'id':'topic-test','run_id':'run-test','document_id':'doc-test','expected_revision':0,'review':{},
                'reviewer_kind':'codex_saved_text_review','review_basis_sha256':'a'*64}
        self.assertEqual(self.request(PREFIX+'save',fields)[0],400)
        self.assertEqual(self.service.mock_calls,[])

    def test_unicode_quote_upload_bound_is_scoped_to_review_save(self):
        fields={'id':'topic-test','run_id':'run-test','document_id':'doc-test','expected_revision':0,
                'review':{'reason':'原文引用'*10000}}
        self.assertEqual(self.request(PREFIX+'save',fields)[0],200)
        self.service.save.assert_called_once_with(**fields)
        # Check the declared-size bound before a body is sent. Closing an
        # unread oversize upload can reset a Windows client connection.
        connection=HTTPConnection('127.0.0.1',self.fixture.server.server_port,timeout=8)
        try:
            connection.putrequest('POST',PREFIX+'document')
            connection.putheader('Origin',self.fixture.base)
            connection.putheader('X-Narrative-CSRF',self.fixture.server.review_token)
            connection.putheader('Content-Type','application/json')
            connection.putheader('Content-Length','12001')
            connection.endheaders()
            response=connection.getresponse()
            self.assertEqual(response.status,400);response.read()
        finally:connection.close()
        self.service.document.assert_not_called()

    def test_local_error_guidance_and_only_allowlisted_assets(self):
        self.service.release.side_effect=ValueError('诊断采集不能发布为有效日级点')
        status,raw,_=self.request(PREFIX+'release',{'id':'x','run_id':'y','expected_revision':0})
        self.assertEqual(status,400);self.assertIn('诊断采集',raw.decode())
        self.service.view.side_effect=RuntimeError('FICTIONAL_PRIVATE_DATA')
        status,raw,_=self.request(PREFIX+'view',{'id':'x'})
        self.assertEqual(status,400);self.assertNotIn(b'FICTIONAL_PRIVATE_DATA',raw)
        for route in ('/ai-labor-direction.js','/ai-labor-direction.css'):
            self.assertEqual(self.request(route)[0],200)
        self.assertEqual(self.request('/backend/product/ai_labor_direction.py')[0],404)


if __name__=='__main__':unittest.main()
