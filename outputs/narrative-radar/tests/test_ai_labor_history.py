"""Offline retrospective rank/boundary/raw integrity tests; never live network."""
from copy import deepcopy
from datetime import date,timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.collection import ai_labor_history as mod
from backend.collection.ai_labor_probe import digest,serialized

ROOT=Path(__file__).resolve().parents[1]
NOW='2026-10-16T12:00:00+08:00'


class Fixture:
    def __init__(self,*,drift=False,bad_time=False,bad_ID=False,body_fail=False,changed_code=False,refusal=None):
        self.calls=[];self.drift=drift;self.bad_time=bad_time;self.bad_ID=bad_ID
        self.body_fail=body_fail;self.changed_code=changed_code;self.refusal=refusal;self.rows={}
        self.pages={}
        for p in range(1,9):
            day=(date(2026,10,15)-timedelta(days=p-1)).isoformat();rows=[]
            for i in range(10):
                code=day.replace('-','')+str(i+1).zfill(10)
                row={'date':day+f' 23:{59-i:02d}:00','code':code,'title':'离线历史文字'+code,
                     'mediaName':'合成媒体','url':f'http://auto.eastmoney.com/a/{code}.html','content':'搜索摘要非正文'}
                rows.append(row);self.rows[code]=row
            self.pages[p]=rows

    def __call__(self,url,operation):
        self.calls.append((url,operation))
        if self.refusal is not None:return self.refusal,b'denied',{}
        if operation.startswith('search:'):
            _,qid,p,phase=operation.split(':');p=int(p);rows=deepcopy(self.pages.get(p,[]))
            if self.bad_time and qid=='history-1' and p==2:rows[0]['date']='unknown'
            if self.bad_ID and qid=='history-1' and p==2:rows[0]['code']='unknown'
            if self.drift and qid=='history-1' and p==2 and phase=='boundary_recheck':rows[0]['code']='202610140000009999'
            return ('narrativeCallback('+json.dumps({'code':0,'hitsTotal':10000,'msg':'OK','searchId':qid+':'+str(p),
                    'result':{'cmsArticleWebOld':rows}},ensure_ascii=False)+');').encode()
        code=url.rsplit('/',1)[1].removesuffix('.html')
        if self.body_fail:return 500,b'missing',{}
        if self.changed_code:return 302,b'ordinary redirect',{'Location':url.replace(code,'202610140000009998')}
        row=self.rows[code];page_date=row['date'][:16]
        return ('<html><head><title>'+row['title']+'</title></head><body><h1>'+row['title']+'</h1>'
                '<div class="time">'+page_date+'</div><div class="item">来源：合成媒体</div>'
                '<div id="ContentBody"><p>离线合成：AI替代部分资料整理任务。😀条件是结构化工作。</p></div></body></html>').encode()


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        p=self.root/mod.CONTRACT;p.parent.mkdir(parents=True);p.write_bytes((ROOT/mod.CONTRACT).read_bytes())

    def collect(self,fixture=None):
        return mod.collect(self.root,run_id='offline-history',transport=fixture or Fixture(),clock=lambda:NOW)

    def test_full_rank_sample_dedup_all_rows_and_actual_clocks(self):
        fixture=Fixture();r=self.collect(fixture)
        self.assertEqual(len(r['cells']),28)
        self.assertTrue(all(c['complete'] for c in r['cells']))
        self.assertEqual(len(r['documents']),35) # Four query memberships, one supplier ID.
        self.assertEqual(sum(len(c['selected_ids']) for c in r['cells']),140)
        self.assertTrue(any(x['sample_role']=='not_selected_by_predeclared_rank_rule' for x in r['search_rows']))
        self.assertTrue(all(d['available_at']==NOW and d['edited_at'] is None for d in r['documents']))
        self.assertTrue(all(len(d['cohort_memberships'])==4 for d in r['documents']))
        self.assertFalse(r['eligible_daily_point']);self.assertTrue(r['retrospective'])
        self.assertEqual(mod.read_saved(self.root,r['run_id']),r)
        before=len(fixture.calls)
        reuse=mod.collect(self.root,run_id='other-run-must-not-retry',transport=fixture,clock=lambda:NOW)
        self.assertEqual(len(fixture.calls),before);self.assertTrue(reuse['same_contract_receipt_reused'])
        self.assertEqual(reuse['new_network_requests'],0)

    def test_final_ID_drift_cell_gap_no_relocation_or_replacement(self):
        fixture=Fixture(drift=True);r=self.collect(fixture)
        cell=next(c for c in r['cells'] if c['query_id']=='history-1' and c['target_date']=='2026-10-14')
        self.assertFalse(cell['complete']);self.assertEqual(cell['selected_ids'],[])
        self.assertTrue(cell['discovery']['selected_ids'])
        self.assertEqual(sum(op=='search:history-1:2:boundary_recheck' for _,op in fixture.calls),1)
        self.assertFalse(any(d['id']=='em:202610140000009999' for d in r['documents']))

    def test_unknown_time_and_bad_selected_ID_never_skip_to_fill_quota(self):
        for flag in ['bad_time','bad_ID']:
            with self.subTest(flag=flag):
                root=self.root/flag;p=root/mod.CONTRACT;p.parent.mkdir(parents=True);p.write_bytes((ROOT/mod.CONTRACT).read_bytes())
                r=mod.collect(root,run_id='offline',transport=Fixture(**{flag:True}),clock=lambda:NOW)
                cell=next(c for c in r['cells'] if c['query_id']=='history-1' and c['target_date']=='2026-10-14')
                self.assertFalse(cell['complete']);self.assertFalse(cell['selected_ids'])
                self.assertTrue(r['search_rows'])

    def test_empty_far_page_cannot_prove_old_day_zero_or_shortage(self):
        fixture=Fixture();fixture.pages={k:v for k,v in fixture.pages.items() if k<=3}
        r=self.collect(fixture)
        older=[c for c in r['cells'] if c['target_date']<'2026-10-13']
        self.assertTrue(all(not c['complete'] and not c['selected_ids'] for c in older))
        self.assertTrue(any(p['page']==512 and not p['rows'] for p in r['search_pages']))

    def test_same_code_auto_route_but_changed_code_redirect_stops(self):
        fixture=Fixture(changed_code=True);r=self.collect(fixture)
        self.assertEqual(len([op for _,op in fixture.calls if op.startswith('body:')]),35)
        self.assertTrue(all(not d['body_text'] and d['body_fetch_status']=='redirect_outside_frozen_same_code_route' for d in r['documents']))

    def test_shared_refusal_no_new_query_or_body_requests(self):
        fixture=Fixture(refusal=403);r=self.collect(fixture)
        self.assertEqual(len(fixture.calls),1)
        self.assertEqual(r['status'],'blocked_persistent_refusal_hold')
        self.assertFalse(r['documents'])
        self.assertTrue((self.root/'.private-social/ai-labor-probe/refusal_hold.json').exists())

    def test_missing_body_retained_not_retry_or_success_only_drop(self):
        fixture=Fixture(body_fail=True);r=self.collect(fixture)
        self.assertEqual(len(r['documents']),35)
        self.assertTrue(all(not d['body_text'] and d['body_fetch_status']=='http_error_no_retry' for d in r['documents']))
        self.assertEqual(len([op for _,op in fixture.calls if op.startswith('body:')]),35)

    def test_raw_source_and_resealed_selected_mapping_tamper_fail(self):
        r=self.collect();directory=Path(r['private_run_dir']);raw=directory/r['requests'][0]['private_response_file']
        before=raw.read_bytes();raw.write_bytes(b'tampered')
        with self.assertRaises(ValueError):mod.read_saved(self.root,r['run_id'])
        raw.write_bytes(before)
        r['cells'][0]['selected_ids']=['em:202610140000009999']
        (directory/'result.json').write_bytes(serialized(r));receipt=json.loads((directory/'receipt.json').read_text())
        receipt['result_sha256']=digest(serialized(r));(directory/'receipt.json').write_bytes(serialized(receipt))
        with self.assertRaises(ValueError):mod.read_saved(self.root,r['run_id'])

    def test_guarded_routes_and_fixed_contract_before_request(self):
        for bad in ['https://evil.test/a/202610140000000001.html',
                    'https://auto.eastmoney.com.evil.test/a/202610140000000001.html',
                    'https://u:p@auto.eastmoney.com/a/202610140000000001.html',
                    'https://auto.eastmoney.com/a/202610140000000001.html?q=1']:
            self.assertIsNone(mod.article_url(bad))
        p=self.root/mod.CONTRACT;v=json.loads(p.read_text());v['max_page']=999;p.write_text(json.dumps(v))
        fixture=Fixture()
        with self.assertRaises(ValueError):self.collect(fixture)
        self.assertFalse(fixture.calls)

    def test_true_zero_and_shortage_require_nonempty_crossing(self):
        fixture=Fixture();q={'query_id':'history-1','keyword':'人工智能'}
        def page(number,rows):
            raw=('narrativeCallback('+json.dumps({'code':0,'result':{'cmsArticleWebOld':rows}},ensure_ascii=False)+');').encode()
            rec={'sequence':number,'captured_at':NOW,'status':'ok','response_sha256':digest(raw)}
            return mod._page(raw,rec,q,number,'discovery')
        previous=page(1,fixture.pages[1]);older=page(2,fixture.pages[3])
        zero=mod._choose('2026-10-14',{1:previous,2:older},2)
        self.assertTrue(zero['verified_search_sample']);self.assertEqual(zero['selected_ids'],[])
        shortrows=fixture.pages[2][:2]+fixture.pages[3][:8]
        short=mod._choose('2026-10-14',{1:previous,2:page(2,shortrows)},2)
        self.assertTrue(short['verified_search_sample']);self.assertEqual(len(short['selected_ids']),2)
        unproven=mod._choose('2026-10-14',{1:previous,2:page(2,fixture.pages[2][:2]),3:page(3,[])},2)
        self.assertFalse(unproven['verified_search_sample']);self.assertEqual(unproven['selected_ids'],[])


if __name__=='__main__':unittest.main()
