import json
from datetime import datetime
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from backend.domain.schemas import parse_aware
from backend.product.circulation import observations
from backend.product.provenance import recover
from backend.market.context import MarketContext


def safe_url(value):
    if not isinstance(value,str):return None
    try:
        u=urlsplit(value)
        return value if u.scheme in {'http','https'} and u.hostname and not u.username and not u.password else None
    except ValueError:return None


class ProductView:
    """Project only explicit fields. No account databases, configs or request headers."""
    def __init__(self,root,catalog):
        self.root=Path(root);self.catalog=catalog
        self.ledger=self.root/'.private-social/daily-collection/ledger.sqlite'

    def collection(self):
        if not self.ledger.exists():return [],[],[]
        db=sqlite3.connect(self.ledger.as_uri()+'?mode=ro',uri=True)
        try:
            runs=[json.loads(r[0]) for r in db.execute('SELECT payload FROM runs WHERE panel_id=? ORDER BY rowid',('semiconductor-159995-manual-v2',))]
            terminal=[r for r in runs if r['state']!='running']
            if not terminal:return runs,[],[]
            last=terminal[-1]['run_id']
            sources=[json.loads(r[0]) for r in db.execute('SELECT payload FROM sources WHERE run_id=? ORDER BY source_id',(last,))]
            observations=[json.loads(r[0]) for r in db.execute('SELECT payload FROM observations WHERE run_id=?',(last,))]
            return runs,sources,observations
        finally:db.close()

    def narrative_observations(self, narrative_id, catalog_as_of=None):
        dossier = self.catalog.frozen(narrative_id, catalog_as_of)
        identities = {}
        for e in dossier['record']['evidence']:
            key = e['candidate']['doc_id']
            if key not in identities:
                try:
                    identities[key] = recover(self.root, self.catalog.documents[key])
                except (ValueError, KeyError, OSError, StopIteration, TypeError):
                    identities[key] = {'status': 'raw_verification_failed', 'account_key': None, 'references': []}
        return {'dossier': dossier, 'observations': observations(dossier, self.catalog.documents, identities)}

    def provenance(self, document_id):
        d = self.document(document_id)
        if d['scope'] != 'review_corpus':
            raise ValueError('Reviewed corpus original required')
        original = self.catalog.documents[d['document_id'][7:]]
        return recover(self.root, original)

    def market(self, narrative_id=None):
        dossier = self.catalog.frozen(narrative_id) if narrative_id else None
        return MarketContext(self.root).view(self.catalog.scope['as_of'], dossier)

    @staticmethod
    def observed_metadata(r):
        return {'document_id':'observed:'+r['version_id'],'title':r.get('title') or r['body'][:65],
            'platform':r['platform'],'source_name':r.get('origin_source') or {'x':'X','xueqiu':'雪球','news':'财经新闻'}.get(r['platform'],r['platform']),
            'url':safe_url(r.get('url')),'published_at':r.get('published_at'),'captured_at':r['captured_at'],
            'body_hash':r['body_hash'],'body_complete':r.get('body_complete',False),
            'scope':'recent_collection_unreviewed','publication_window_member':r['publication_window_member']}

    def documents(self):
        docs={};indexed=set()
        for d in self.catalog.documents.values():
            indexed.add((d.get('base_doc_id',d['doc_id']).split('@version-')[0],d['body_hash']))
            docs['corpus:'+d['doc_id']]={'document_id':'corpus:'+d['doc_id'],'title':d['title'] or
                ({'x':'X','xueqiu':'雪球','weibo':'微博'}.get(d['platform'],'原文')+'讨论 · '+d['body'][:45]),
                'platform':d['platform'],'source_name':d['origin_source'] or d['source_id'],
                'url':safe_url(d.get('url')),'published_at':d['published_at'],
                'captured_at':d.get('captured_at') or d['ingested_at'],'available_at':d['available_at'],
                'body_hash':d['body_hash'],'body_complete':d.get('body_complete',False),
                'scope':'review_corpus','body':d['body']}
        for r in self.collection()[2]:
            if r['platform']=='market' or not r['body']:continue
            base=('em:' if r['platform']=='news' else r['platform']+':')+r['source_identity']
            if (base,r['body_hash']) in indexed:continue
            ref=self.observed_metadata(r)
            prior=docs.get(ref['document_id'])
            if not prior or parse_aware(r['captured_at'])>parse_aware(prior['captured_at']):
                docs[ref['document_id']]={**ref,'body':r['body']}
        return docs

    def search(self,query,platform='all'):
        if not isinstance(query,str) or not 1<=len(query.strip())<=200 or platform not in {'all','news','xueqiu','x','weibo'}:
            raise ValueError('Invalid evidence search')
        q=query.strip().casefold();matches=[]
        for d in self.documents().values():
            if platform!='all' and d['platform']!=platform:continue
            hay=(d['title']+'\n'+d['body']).casefold()
            if q not in hay:continue
            start=d['body'].casefold().find(q);start=max(0,start-60)
            matches.append({**{k:v for k,v in d.items() if k!='body'},'excerpt':d['body'][start:start+240]})
        matches.sort(key=lambda d:parse_aware(d['captured_at']),reverse=True)
        return {'items':matches[:20],'matched_versions':len(matches),'mode':'literal_text_search_not_narrative_prevalence'}

    def document(self,document_id):
        if not isinstance(document_id,str) or len(document_id)>500:raise ValueError('Invalid document identity')
        d=self.documents().get(document_id)
        if d is None and document_id.startswith('observed:'):
            for r in self.collection()[2]:
                if r['platform']!='market' and r['body'] and 'observed:'+r['version_id']==document_id:
                    base=('em:' if r['platform']=='news' else r['platform']+':')+r['source_identity']
                    d=next((v for v in self.documents().values() if v['scope']=='review_corpus' and
                        v['document_id'].split('@version-')[0]=='corpus:'+base and v['body_hash']==r['body_hash']),None)
                    break
        if d is None:raise ValueError('Unknown document')
        return d

    def snapshot(self):
        runs,sources,observations=self.collection();terminal=[r for r in runs if r['state']!='running']
        latest=terminal[-1] if terminal else None
        text={r['version_id']:r for r in observations if r['platform']!='market' and r['body']}
        bars=[{'symbol':r['market_fields']['symbol'],'trade_date':r['trade_date'],'close':r['market_fields']['close'],
            'captured_at':r['captured_at']} for r in observations if r['platform']=='market']
        by_day={}
        for r in terminal:by_day[r['observation_day']]=r
        history=[{k:r.get(k) for k in ['run_id','observation_day','state','started_at','publication_window_start','publication_window_end']} for r in by_day.values()]
        overlap=None;interval=None
        if len(history)>=2:
            earlier,later=history[-2:]
            interval=(parse_aware(later['started_at'])-parse_aware(earlier['started_at'])).total_seconds()/3600
            overlap=max(0,(min(parse_aware(earlier['publication_window_end']),parse_aware(later['publication_window_end']))-
                max(parse_aware(earlier['publication_window_start']),parse_aware(later['publication_window_start']))).total_seconds()/3600)
        catalog=self.catalog.summary(include_history=False)
        return {'etf':{'symbol':'159995.SZ','name':'华夏国证半导体芯片ETF','benchmark':'510300.SH'},
            'latest_run':None if not latest else {k:latest.get(k) for k in ['run_id','state','started_at','finished_at','observation_day','publication_window_start','publication_window_end']},
            'inventory':{'captured_text_versions':len(text),'in_window_text_versions':sum(r['publication_window_member'] and r['usable_captured_text'] for r in text.values()),
                'pending_catalogue_candidates':sum(c['status']=='pending_review' for c in catalog['candidates']),
                'registered_narratives':len(catalog['records']),'collection_attempt_days':len(history)},
            'sources':[{k:s.get(k) for k in ['source_id','status','returned_records','in_window_publication_count','window_coverage','reused_from_run']} for s in sources],
            'collection_history':history,'interval_hours':interval,'window_overlap_hours':overlap,
            'market_bars':bars,'metric_series_enabled':False,'returns_ready':False,
            'catalogue_scope':catalog['scope'],'collection_is_not_narrative_heat':True}
