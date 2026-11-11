"""Offline route, refusal, receipt, identity and frozen repair-plan boundaries.

Every response is fixture bytes. No accounts, live network, databases or models.
These tests do not validate semantic coding or article completeness.
"""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_repair as repair
from backend.collection.news_transport_v03 import ARTICLE_HOSTS, NewsClientV03, approved_url
from tests.test_ai_labor_probe import NOW, article_bytes

ROOT=Path(__file__).resolve().parents[1]
CODE='202610153896649449'
OTHER='202610153896649450'
TIMES=['2026-10-15T14:30:15+08:00']


def url(host='finance.eastmoney.com',code=CODE):
    return f'https://{host}/a/{code}.html'


class Fixture:
    def __init__(self,responses=None):
        self.responses=responses or {};self.calls=[]

    def __call__(self,value,operation):
        self.calls.append((value,operation))
        response=self.responses.get(value,article_bytes())
        if isinstance(response,BaseException):raise response
        return response


class NewsTransportV03Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.serial=0

    def tearDown(self):self.temp.cleanup()

    def client(self,fixture,limit=30):
        self.serial+=1
        return NewsClientV03(self.root,self.root/f'run-{self.serial}',max_requests=limit,transport=fixture,clock=lambda:NOW)

    def test_six_exact_hosts_and_http_normalization(self):
        self.assertEqual(len(ARTICLE_HOSTS),6)
        fixture=Fixture();client=self.client(fixture)
        for host in ARTICLE_HOSTS:
            observed=f'http://{host}/a/{CODE}.html'
            self.assertEqual(approved_url(observed),url(host))
            result=client.fetch_article(observed,TIMES)
            self.assertEqual(result['body_fetch_status'],'captured_text_completeness_unverified')
            self.assertFalse(result['body_complete'])
            self.assertEqual(result['published_at'],'2026-10-15T14:30:00+08:00')
        self.assertEqual([entry[0] for entry in fixture.calls],[url(h) for h in ARTICLE_HOSTS])

    def test_observed_cross_host_same_code_redirect_keeps_raw_location_and_dates(self):
        source,target=url('stock.eastmoney.com'),url('finance.eastmoney.com')
        first_raw=b'<html>ordinary redirect</html>'
        fixture=Fixture({source:(302,first_raw,{'Location':target,'Content-Type':'text/html','Last-Modified':'Thu, 15 Oct 2026 01:02:03 GMT'}),target:article_bytes()})
        client=self.client(fixture);result=client.fetch_article(source,TIMES)
        self.assertEqual(len(fixture.calls),2)
        self.assertEqual(result['final_url'],target)
        self.assertEqual(result['source_listing_times'],TIMES)
        self.assertFalse(result['redirected_article_code_changed'])
        self.assertTrue(result['search_page_minute_matches'])
        self.assertTrue(result['source_listing_minute_independently_verified'])
        self.assertEqual(result['redirect_chain'][0]['location_observed'],target)
        saved=json.loads((client.directory/'requests.json').read_text(encoding='utf8'))
        self.assertEqual(saved[0]['location_observed'],target)
        self.assertEqual(saved[0]['last_modified_reported'],'Thu, 15 Oct 2026 01:02:03 GMT')
        self.assertEqual((client.directory/saved[0]['private_response_file']).read_bytes(),first_raw)
        self.assertEqual(saved[0]['response_sha256'],sha256(first_raw).hexdigest())
        self.assertIsNone(result['edited_at'])

    def test_observed_changed_code_preserves_listing_and_target_publication_separately(self):
        source=url('stock.eastmoney.com');target=url('finance.eastmoney.com',OTHER)
        fixture=Fixture({source:(302,b'redirect',{'Location':target}),target:article_bytes(page_time='2026年10月14日 10:01')})
        client=self.client(fixture);result=client.fetch_article(source,TIMES)
        self.assertTrue(result['redirected_article_code_changed'])
        self.assertEqual((result['source_article_code'],result['destination_article_code']),(CODE,OTHER))
        self.assertEqual(result['source_listing_times'],TIMES)
        self.assertEqual(result['published_at'],'2026-10-14T10:01:00+08:00')
        self.assertEqual(result['publication_scope'],'destination_page_publication')
        self.assertFalse(result['source_listing_minute_independently_verified'])
        self.assertIsNone(result['search_page_minute_matches'])
        self.assertIsNone(result['edited_at'])

    def test_external_pseudo_credentials_query_fragment_and_bad_paths_never_followed(self):
        unsafe=[
            'https://example.com/a/'+CODE+'.html',
            'https://finance.eastmoney.com.evil.test/a/'+CODE+'.html',
            'https://evilfinance.eastmoney.com/a/'+CODE+'.html',
            'https://user:password@finance.eastmoney.com/a/'+CODE+'.html',
            'https://@finance.eastmoney.com/a/'+CODE+'.html',
            url()+'?tracking=1',url()+'#fragment',
            'https://finance.eastmoney.com:8080/a/'+CODE+'.html',
            'https://finance.eastmoney.com/not-article/'+CODE+'.html',
            'https://finance.eastmoney.com/a/123.html',
            'https://finance.eastmoney.com/a/'+CODE+'.html\n',
        ]
        for target in unsafe:
            with self.subTest(target=target):
                self.assertIsNone(approved_url(target))
                source=url('stock.eastmoney.com')
                fixture=Fixture({source:(302,b'redirect',{'Location':target})})
                client=self.client(fixture);result=client.fetch_article(source,TIMES)
                self.assertEqual(len(fixture.calls),1)
                self.assertEqual(result['body_fetch_status'],'redirect_target_outside_fixed_routes_or_missing')
                self.assertEqual(result['body_chars'],0)
                self.assertIsNone(result['redirect_chain'][0]['approved_target'])

    def test_relative_location_allowed_and_loop_hop_bound_stops(self):
        source=url('stock.eastmoney.com');other=url('stock.eastmoney.com',OTHER)
        fixture=Fixture({source:(302,b'a',{'Location':'/a/'+OTHER+'.html'}),other:article_bytes()})
        result=self.client(fixture).fetch_article(source,TIMES)
        self.assertEqual(result['final_url'],other);self.assertEqual(len(fixture.calls),2)
        loop=Fixture({source:(302,b'a',{'Location':other}),other:(302,b'b',{'Location':source})})
        result=self.client(loop).fetch_article(source,TIMES)
        self.assertEqual(result['body_fetch_status'],'redirect_loop_preserved');self.assertEqual(len(loop.calls),2)
        a,b,c,d=[url('finance.eastmoney.com',str(int(CODE)+i)) for i in range(4)]
        chain=Fixture({a:(302,b'a',{'Location':b}),b:(302,b'b',{'Location':c}),c:(302,b'c',{'Location':d}),d:article_bytes()})
        result=self.client(chain).fetch_article(a,TIMES,max_hops=2)
        self.assertEqual(result['body_fetch_status'],'redirect_hop_budget_exhausted')
        self.assertEqual(len(chain.calls),3)
        self.assertEqual(result['redirect_chain'][-1]['approved_target'],d)

    def test_refusal_stops_every_host_and_search_across_new_client(self):
        for status in [401,403,429]:
            with self.subTest(status=status):
                root=self.root/str(status);fixture=Fixture({url():(status,b'denied',{'Location':url('biz.eastmoney.com')})})
                client=NewsClientV03(root,root/'first',max_requests=30,transport=fixture,clock=lambda:NOW)
                first=client.fetch_article(url(),TIMES)
                self.assertEqual(first['body_chars'],0)
                denied=client.fetch_article(url('bank.eastmoney.com'),TIMES)
                self.assertEqual(denied['body_fetch_status'],'not_attempted_shared_refusal_hold')
                second=NewsClientV03(root,root/'second',max_requests=30,transport=fixture,clock=lambda:NOW)
                self.assertEqual(second.fetch_article(url('hk.eastmoney.com'),TIMES)['body_fetch_status'],'not_attempted_shared_refusal_hold')
                _,receipt=second.get('https://search-api-web.eastmoney.com/search/jsonp?cb=x','search:test',allow_search=True)
                self.assertEqual(receipt['status'],'not_attempted_shared_refusal_hold')
                self.assertEqual(len(fixture.calls),1)
                hold=json.loads(client.hold.read_text(encoding='utf8'))
                self.assertEqual(hold['http_status'],status)

    def test_request_budget_includes_redirects_and_no_extra_attempt(self):
        source=url('stock.eastmoney.com');target=url()
        fixture=Fixture({source:(302,b'redirect',{'Location':target}),target:article_bytes()})
        client=self.client(fixture,limit=1);result=client.fetch_article(source,TIMES)
        self.assertEqual(result['body_fetch_status'],'not_attempted_budget_exhausted')
        self.assertEqual(len(fixture.calls),1);self.assertEqual(len(client.requests),1)
        self.assertEqual(result['request_sequences'],[1])
        self.assertEqual(client.fetch_article(url('biz.eastmoney.com'),TIMES)['body_fetch_status'],'not_attempted_budget_exhausted')
        self.assertEqual(len(fixture.calls),1)

    def test_transport_error_interruption_and_oversize_all_leave_raw_receipts(self):
        for exception in [TimeoutError('fixture only'),KeyboardInterrupt()]:
            fixture=Fixture({url():exception});client=self.client(fixture)
            if isinstance(exception,KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):client.fetch_article(url(),TIMES)
            else:
                self.assertEqual(client.fetch_article(url(),TIMES)['body_fetch_status'],'transport_error_no_retry')
            self.assertEqual(len(fixture.calls),1)
            saved=json.loads((client.directory/'requests.json').read_text(encoding='utf8'))
            self.assertEqual(saved[0]['bytes'],0)
            self.assertEqual((client.directory/saved[0]['private_response_file']).read_bytes(),b'')
        fixture=Fixture({url():b'x'*101});client=self.client(fixture)
        with patch('backend.collection.news_transport_v03.MAX_BYTES',100):
            result=client.fetch_article(url(),TIMES)
        self.assertEqual(result['body_fetch_status'],'response_size_exceeded')
        self.assertTrue(client.requests[0]['response_may_be_truncated'])
        self.assertEqual((client.directory/client.requests[0]['private_response_file']).read_bytes(),b'x'*101)

    def test_fixed_repair_plan_integrity_parent_hash_and_old_raw_immutable(self):
        config=self.root/'config/ai_labor_repair_v03.json';config.parent.mkdir(parents=True)
        config.write_bytes((ROOT/'config/ai_labor_repair_v03.json').read_bytes())
        contract_bytes=config.read_bytes();plan=repair.preview(self.root)
        self.assertEqual((plan['target_count'],plan['request_bounds']['total'],plan['network_requests']),(10,30,0))
        original=ROOT/'.private-social/ai-labor-expanded/runs/ai-labor-expanded-20261015-01/result.json'
        parent=self.root/'old';parent.mkdir();(parent/'result.json').write_bytes(original.read_bytes())
        (parent/'old302.raw').write_bytes(b'immutable original 302')
        before={path.name:sha256(path.read_bytes()).hexdigest() for path in parent.iterdir()}
        fixture=Fixture()
        with patch.object(repair,'parent_saved',return_value={'private_run_dir':str(parent)}):
            result=repair.collect(self.root,run_id='repair-fixture-01',transport=fixture,clock=lambda:NOW)
        self.assertEqual(result['status'],'completed_repair_review_pending')
        self.assertEqual(len(result['documents']),10);self.assertEqual(len(fixture.calls),10)
        self.assertEqual(config.read_bytes(),contract_bytes)
        self.assertEqual(before,{path.name:sha256(path.read_bytes()).hexdigest() for path in parent.iterdir()})
        self.assertEqual(repair.read_saved(self.root,'repair-fixture-01')['run_id'],'repair-fixture-01')
        with patch.object(repair,'parent_saved',return_value={'private_run_dir':str(parent)}):
            with self.assertRaises(FileExistsError):repair.collect(self.root,run_id='repair-fixture-01',transport=fixture,clock=lambda:NOW)
        old_count=len(fixture.calls);(parent/'result.json').write_bytes(b'changed')
        with patch.object(repair,'parent_saved',return_value={'private_run_dir':str(parent)}):
            with self.assertRaisesRegex(ValueError,'Parent result changed'):
                repair.collect(self.root,run_id='repair-fixture-02',transport=fixture,clock=lambda:NOW)
        self.assertEqual(len(fixture.calls),old_count)
        self.assertFalse((self.root/'.private-social/ai-labor-repair/runs/repair-fixture-02').exists())

    def test_contract_tamper_rejected_before_parent_or_transport(self):
        config=self.root/'config/ai_labor_repair_v03.json';config.parent.mkdir(parents=True)
        value=json.loads((ROOT/'config/ai_labor_repair_v03.json').read_text(encoding='utf8'))
        value['targets'][0]['observed_url']='https://example.com/a/'+CODE+'.html'
        config.write_text(json.dumps(value,ensure_ascii=False),encoding='utf8')
        fixture=Fixture()
        with patch.object(repair,'parent_saved') as parent:
            with self.assertRaisesRegex(ValueError,'Repair contract mismatch'):
                repair.collect(self.root,run_id='repair-tamper-01',transport=fixture,clock=lambda:NOW)
            parent.assert_not_called()
        self.assertEqual(fixture.calls,[])


if __name__=='__main__':unittest.main()
