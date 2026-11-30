"""Read-only mixed headlines, with personal sources kept outside market counts."""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
import re
import sqlite3

from backend.market.context import MarketContext,align
from backend.subscriptions.feeds import public_link,aware_date
from backend.subscriptions.research import fingerprint,verify_feed_originals
from backend.subscriptions.updates import SubscriptionUpdates


class Headlines:
    def __init__(self,view,subscriptions):
        self.view=view;self.catalogue=view.catalog;self.subscriptions=subscriptions

    def personal_items(self):
        cutoff=datetime.fromisoformat(self.subscriptions.clock())
        with closing(sqlite3.connect(self.subscriptions.path.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('BEGIN')
            update_state=SubscriptionUpdates(self.subscriptions).snapshot(as_of=cutoff.isoformat(),db=db)
            sources={r['id']:json.loads(r['payload']) for r in db.execute('SELECT * FROM sources')}
            result=[]
            for r in db.execute('SELECT * FROM items'):
                source=sources.get(r['source_id'])
                if not source:continue
                versions=[v for v in db.execute('SELECT rowid,* FROM versions WHERE item_id=? ORDER BY captured_at,rowid',(r['id'],))
                          if datetime.fromisoformat(v['captured_at'])<=cutoff]
                if not versions:continue
                v=versions[-1];payload=json.loads(v['payload'])
                self.verify_version(payload,v['version_id'])
                classification=update_state['items'].get(r['id'],{})
                result.append({**payload,**classification,'item_id':r['id'],'version_id':v['version_id'],'source_id':r['source_id'],
                    'source_name':source['name'],'kind':source['kind'],'active':source['active'],
                    'display_enabled':source.get('use_brief',True) or source.get('use_narrative',True),
                    'captured_at':v['captured_at'],'first_seen':r['first_seen'],
                    'change_kind':'revised_existing_item' if len(versions)>1 else 'newly_observed'})
        return sorted(result,key=lambda x:(datetime.fromisoformat(x['captured_at']),
            datetime.fromisoformat(x['published_at']).timestamp() if x.get('published_at') else float('-inf'),x['item_id']),reverse=True)

    @staticmethod
    def verify_version(payload,version_id):
        if (not isinstance(payload,dict) or not isinstance(payload.get('body'),str)
                or fingerprint(payload)!=version_id
                or sha256(payload['body'].encode('utf8')).hexdigest()!=payload.get('body_hash')):
            raise ValueError('订阅正文或版本已变化')

    @staticmethod
    def personal_entry(item):
        return {'kind':'subscription','id':item['item_id'],'version_id':item['version_id'],
            'title':item['title'],'summary':item['body'][:300],'summary_truncated':len(item['body'])>300,
            'source_name':item['source_name'],'feed_kind':item['kind'],'published_at':item['published_at'],
            'updated_at':item['captured_at'],'first_seen':item['first_seen'],'change_kind':item['change_kind'],
            **{k:item.get(k) for k in ('subscription_state','is_subscription_update','baseline_at',
                'first_observed_at','first_published_at','latest_version_is_revision',
                'classification_reason','update_observed_at')},
            'body_kind':item.get('body_kind'),'podcast_media_present':item.get('podcast_media_present'),
            'source_pool':'personal_subscriptions',
            'status':'subscription_update_not_narrative' if item.get('is_subscription_update') else 'subscription_library_not_update',
            'can_summarize_with_market_chat':False,'etf_exposure_verified':False}

    @staticmethod
    def narrative_entry(r):
        links=[e for e in r['evidence'] if e['version']==r['version'] and e['relation']!='related_context']
        source=links[0]['candidate'] if links else {}
        return {'kind':'narrative','id':r['narrative_id'],'title':r['definition']['title'],
            'summary':r['definition']['cause']+' → '+r['definition']['effect'],'definition':r['definition'],
            'version':r['version'],'source_name':source.get('origin_source') or '已建档解释',
            'published_at':source.get('published_at'),'updated_at':r['updated_at'],
            'source_pool':'market_research','status':'circulation_unverified',
            'source_count':len({e['candidate']['doc_id'] for e in links}),'etf_exposure_verified':False}

    @staticmethod
    def candidate_entry(c):
        return {'kind':'candidate','id':c['candidate_id'],'title':c['title'] or c['edge']['cause'],
            'summary':c['edge']['cause']+' → '+c['edge']['effect'],'definition':c['edge'],
            'source_name':c.get('origin_source') or c['source_id'],'published_at':c['published_at'],
            'updated_at':c['discovered_at'],'source_pool':'market_research',
            'status':'pending_review','source_count':1,'etf_exposure_verified':False}

    def listing(self):
        s=self.catalogue.summary(include_history=False);personal=[i for i in self.personal_items()
            if i['active'] and i['display_enabled'] and i.get('is_subscription_update') is True]
        # A saved revision is still readable, but cannot become a new episode or
        # move an old publication back to the top of the subscription updates.
        personal.sort(key=lambda i:(datetime.fromisoformat(i['update_observed_at']),
            datetime.fromisoformat(i['first_published_at']),i['item_id']),reverse=True)
        records=sorted(s['records'],key=lambda r:r['updated_at'],reverse=True)
        candidates=sorted([c for c in s['candidates'] if c['status']=='pending_review'],key=lambda c:datetime.fromisoformat(c['published_at']).timestamp() if c['published_at'] else float('-inf'),reverse=True)
        entries=([self.narrative_entry(r) for r in records[:8]]+[self.personal_entry(i) for i in personal[:8]]
                 +[self.candidate_entry(c) for c in candidates[:8]])
        return {'items':entries,'counts':{'narrative':len(records),'candidate':len(candidates),'subscription':len(personal)},
            'items_truncated':len(records)>8 or len(candidates)>8 or len(personal)>8,
            'revision':s['revision'],'dataset_id':s['scope']['dataset_id'],'research_as_of':s['scope']['as_of'],
            'personal_as_of':self.subscriptions.clock(),'model_calls':0,'new_collection_requests':0,
            'personal_items_are_market_denominators':False,'ordering':'registered_records_then_personal_updates_then_pending_explanations_not_heat_rank'}

    def detail(self,kind,identifier,version_id=None):
        if kind not in {'narrative','candidate','subscription'} or not isinstance(identifier,str):raise ValueError('未知头条对象')
        if kind!='subscription' and version_id is not None:raise ValueError('订阅版本不能套用到市场档案')
        s=self.catalogue.summary();history=[];bundle=None;market=None;alignment=[]
        if kind=='narrative':
            r=next((r for r in s['records'] if r['narrative_id']==identifier),None)
            if not r:raise ValueError('找不到叙事档案')
            bundle=self.view.narrative_observations(identifier);r=bundle['dossier']['record'];entry=self.narrative_entry(r)
            ids=list(dict.fromkeys(e['candidate']['doc_id'] for e in r['evidence']))
            documents=[self.view.document('corpus:'+doc_id) for doc_id in ids[:5]]
            for document in documents:
                document['definition_links']=[{'version':e['version'],'relation':e['relation']} for e in r['evidence'] if 'corpus:'+e['candidate']['doc_id']==document['document_id']]
            history=[{'kind':e['kind'],'recorded_at':e['recorded_at'],'version':e['version'],
                'definition':e.get('definition'),'reason':(e.get('review') or {}).get('reason')} for e in bundle['dossier']['timeline']]
            market=MarketContext(self.view.root).view(s['scope']['as_of'],bundle['dossier'])
            alignment=market.get('narrative',{}).get('source_times',[]) if market.get('narrative') else []
        elif kind=='candidate':
            c=next((c for c in s['candidates'] if c['candidate_id']==identifier),None)
            if not c or c['status']!='pending_review':raise ValueError('候选状态已变化，请从最新档案查看')
            entry=self.candidate_entry(c);ids=[c['doc_id']];documents=[self.view.document('corpus:'+c['doc_id'])]
            history=[{'kind':'candidate_observed','recorded_at':c['discovered_at'],'version':None,'definition':None,'reason':'解释候选已保存，尚未建档。'}]
            market=MarketContext(self.view.root).view(s['scope']['as_of'])
            alignment=[{'doc_id':c['doc_id'],'published':align(market['points'],c['published_at']),
                        'available':align(market['points'],c['available_at'])}] if market['status']=='ok' else []
        else:
            if not re.fullmatch(r'subscription-item-[a-f0-9]{24}',identifier) or not isinstance(version_id,str) or not re.fullmatch(r'[a-f0-9]{64}',version_id):raise ValueError('需要明确的订阅条目版本')
            cutoff=aware_date(self.subscriptions.clock())
            if not cutoff:raise ValueError('订阅读取截止时间需要明确时区')
            with self.subscriptions.read_db() as db:
                saved_item=db.execute('SELECT * FROM items WHERE id=?',(identifier,)).fetchone()
                if not saved_item:raise ValueError('订阅条目不可用')
                source=self.subscriptions.source(db,saved_item['source_id'])
                if source.get('source_id')!=saved_item['source_id']:raise ValueError('保存的订阅信源身份已变更')
                rows=list(db.execute('SELECT version_id,captured_at,payload FROM versions WHERE item_id=? ORDER BY captured_at,rowid',(identifier,)))
                row=next((r for r in rows if r[0]==version_id),None)
                if (not row or not aware_date(row[1])
                        or datetime.fromisoformat(aware_date(row[1]))>datetime.fromisoformat(cutoff)):
                    raise ValueError('订阅版本不可用')
                payload=json.loads(row[2]);self.verify_version(payload,row[0])
                classification=SubscriptionUpdates(self.subscriptions).snapshot(as_of=cutoff,db=db,item_id=identifier)['items'].get(identifier)
                if classification is None:raise ValueError('订阅条目在当前截止时间不可用')
                selected_index=next(i for i,r in enumerate(rows) if r[0]==version_id)
                item={**payload,**classification,'item_id':identifier,'source_id':saved_item['source_id'],
                    'source_name':source['name'],'kind':source['kind'],'first_seen':saved_item['first_seen'],
                    'version_id':row[0],'captured_at':row[1],
                    'change_kind':'newly_observed' if selected_index==0 else 'revised_existing_item',
                    'latest_version_is_revision':selected_index>0}
                verify_feed_originals(self.subscriptions,{'items':[item]},db=db)
            entry=self.personal_entry(item);ids=[identifier]
            documents=[{'document_id':identifier,'title':item['title'],'body':item['body'],'body_hash':item['body_hash'],
                'url':public_link(item.get('url')),'published_at':item['published_at'],'captured_at':item['captured_at'],
                'available_at':item['captured_at'],'source_name':item['source_name'],'body_complete':False,
                'body_kind':item.get('body_kind'),'scope':'personal_subscriptions','audio_fetched':False}]
            previous=None
            for version,stamp,raw in rows[:selected_index+1]:
                saved=json.loads(raw);self.verify_version(saved,version)
                history.append({'kind':'subscription_observed' if previous is None else 'subscription_body_revised' if saved['body_hash']!=previous else 'subscription_metadata_revised',
                    'recorded_at':stamp,'version':version,'definition':None,'reason':None})
                previous=saved['body_hash']
        if self.catalogue.summary()['revision']!=s['revision']:raise ValueError('目录在读取过程中变化，请刷新')
        return {'entry':entry,'sources':documents,'sources_omitted':max(0,len(ids)-len(documents)),
            'history':history,'bundle':bundle,'market':market,'alignment':alignment,
            'revision':s['revision'],'dataset_id':s['scope']['dataset_id'],'model_calls':0,'read_only':True,
            'has_post_publication_market_observation':any(t['published']['following_observed_close_dates'] for t in alignment),
            'lifecycle_estimated':False,'causal_ETF_effect_estimated':False,'personal_items_are_market_denominators':False}
