import unittest
from urllib.error import HTTPError
import tests.test_study_gateway as gateway

@unittest.skipUnless(gateway.SAVED.is_dir(),'Requires saved project corpus')
class ComparisonGatewayTests(unittest.TestCase):
    setUp=gateway.StudyGatewayTests.setUp
    start_server=gateway.StudyGatewayTests.start_server
    stop_server=gateway.StudyGatewayTests.stop_server
    tearDown=gateway.StudyGatewayTests.tearDown
    post=gateway.StudyGatewayTests.post
    get=gateway.StudyGatewayTests.get
    def test_http_roundtrip_review_freeze_history_and_csrf(self):
        watch=self.post('/api/tracking/create',{'title':'工程测试观察','proposition':'AI带来变化','term_groups':[['人工智能','AI']],'cause':'AI','effect':'变化','symbols':[],'reason':'隔离工程测试，不是正式研究标注'})['watch']
        id=watch['id']
        self.post('/api/tracking/scan',{'id':id,'expected_revision':watch['revision']})
        args={'id':id,'scope':{'target':'测试对象','variable':'测试变量','condition':'测试条件','horizon':'测试期限'},'window':None}
        value=self.post('/api/comparison/view',args)
        self.assertTrue(value['evidence'])
        e=value['evidence'][0]
        doc=self.post('/api/tracking/document',{'id':id,'scan_id':value['scan_id'],'evidence_id':e['id']})['document']
        body=doc['body'];quote={'text':body[:40],'start':0,'end':len(body[:40])}
        updated=self.post('/api/comparison/review',{**args,'evidence_id':e['id'],'expected_token':value['token'],'label':'undetermined','perspective':'author','quote':quote,'reason':'仅检验字段和引用传输，不作语义结论'})
        self.assertNotEqual(value['token'],updated['token'])
        frozen=self.post('/api/comparison/freeze',{**args,'expected_token':updated['token']})['snapshot']
        replay=self.post('/api/comparison/snapshot',{'id':id,'snapshot_id':frozen['id']})['snapshot']
        self.assertEqual(frozen,replay)
        recovered=self.post('/api/comparison/document',{'id':id,'snapshot_id':frozen['id'],'evidence_id':e['id']})
        self.assertEqual(recovered['document']['body_hash'],e['body_hash'])
        with self.assertRaises(HTTPError) as error:self.post('/api/comparison/view',args,csrf=False)
        self.assertEqual(error.exception.code,403)
    def test_assets_and_invalid_shapes(self):
        from urllib.request import urlopen
        for path in ('/narrative-comparison.js','/narrative-comparison.css'):
            with urlopen(self.origin+path,timeout=5) as response:self.assertEqual(response.status,200)
        with self.assertRaises(HTTPError):self.post('/api/comparison/view',{'id':'unknown','extra':1})

if __name__=='__main__':unittest.main()
