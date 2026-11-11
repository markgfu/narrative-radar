"""Shared-budget read-only retrieval tools layered onto the existing text service."""
from backend.domain.schemas import parse_aware
from backend.text.tools import TextTools
from backend.retrieval.store import RetrievalStore,canonical
from backend.text.corpus import digest


class ResearchTools(TextTools):
    def __init__(self,documents,scope,session_id,index_path,max_calls=6,catalog_snapshot=None,market_snapshot=None,chat_context=None,knowledge_snapshot=None,reader_snapshot=None):
        parse_aware(scope['method_as_of'])
        super().__init__(documents,scope,session_id,max_calls)
        self.store=RetrievalStore(index_path)
        import json
        self.catalog = json.loads(canonical(catalog_snapshot)) if catalog_snapshot else None
        self.market = json.loads(canonical(market_snapshot)) if market_snapshot else None
        self.chat_context = json.loads(canonical(chat_context)) if chat_context else None
        self.knowledge = json.loads(canonical(knowledge_snapshot)) if knowledge_snapshot else None
        self.reader = None
        if reader_snapshot is not None:
            from backend.product.reader_chat import checked_reader_snapshot
            self.reader = checked_reader_snapshot(reader_snapshot,(self.chat_context or {}).get('reader'))
        elif (self.chat_context or {}).get('reader'):
            raise ValueError('Host-selected reader passage was not supplied to retrieval')
        if self.knowledge:
            cutoff=parse_aware(self.knowledge['as_of'])
            if self.knowledge.get('enabled',True) is not True and self.knowledge.get('items'):
                raise ValueError('Disabled knowledge snapshot must not contain material')
            seen=set()
            for item in self.knowledge['items']:
                if item['id'] in seen or not item.get('active',True) or not item.get('use_agent',True):
                    raise ValueError('Knowledge snapshot includes duplicate or excluded material')
                seen.add(item['id'])
                if not isinstance(item['body'],str) or digest(item['body'])!=item['body_hash']:
                    raise ValueError('Knowledge frozen body hash mismatch')
                for field in ('saved_at','captured_at','available_at','edited_at','published_at'):
                    if item.get(field) is not None and parse_aware(item[field])>cutoff:
                        raise ValueError('Knowledge material is not yet available in its own snapshot')
            manifest=(self.chat_context or {}).get('knowledge')
            enabled=self.knowledge.get('enabled',True) is True
            if not manifest or (enabled and any(manifest.get(k)!=self.knowledge[k]
                    for k in ('snapshot_id','revision','as_of'))):
                raise ValueError('Knowledge snapshot differs from the host-frozen chat context')
            if manifest['item_count']!=len(self.knowledge['items']) or manifest['enabled']!=enabled:
                raise ValueError('Knowledge manifest count or enabled state differs')
            if not enabled and (manifest.get('can_read') or any(manifest.get(k) is not None
                    for k in ('snapshot_id','revision','as_of'))):
                raise ValueError('Disabled knowledge context must not reveal library versions')
        elif (self.chat_context or {}).get('knowledge',{}).get('can_read'):
            raise ValueError('Host-enabled knowledge material was not supplied to retrieval')
        if self.chat_context and (self.chat_context['dataset_id']!=scope['dataset_id'] or self.chat_context['as_of']!=scope['as_of']):
            raise ValueError('Chat context and retrieval scope differ')
        if self.market and (not self.catalog or self.market['catalog_snapshot_id'] != self.catalog['snapshot_id']
                            or self.market['as_of'] != scope['as_of']
                            or self.market['narrative_id'] != scope.get('narrative_id')):
            raise ValueError('Market projection and selected dossier scope differ')
        if self.catalog and (self.catalog['dataset_id'] != scope['dataset_id']
            or self.catalog['etf'] != scope['etf'] or self.catalog['evidence_as_of'] != scope['as_of']
            or self.catalog['narrative_id'] != scope.get('narrative_id')):
            raise ValueError('Catalogue snapshot and server-owned scope differ')
        if self.store.manifest['news_dataset_id']!=self._scope['dataset_id']:
            raise ValueError('Index and server dataset differ')
        indexed={x['item_id']:canonical(x['document']) for x in self.store._items.values() if x['library']=='evidence'}
        if indexed!={k:canonical(d) for k,d in self.documents.items()}:
            raise ValueError('Index and server document/time/provenance versions differ')

    def _finish(self,result,tool):
        if self.calls>=self.max_calls:
            raise ValueError('Session tool-call budget exhausted')
        self.calls+=1
        result.setdefault('index_payload_hash',self.store.manifest['payload_hash'])
        result.setdefault('snapshot_id',digest(canonical({'scope_hash':self.scope_hash,
                         'index_payload_hash':self.store.manifest['payload_hash'],
                         'tool':tool,'result':result})))
        result.update(tool=tool,session_id=self.session_id,request_id=self.session_id+':'+str(self.calls),
                      scope_hash=self.scope_hash,dataset_id=self._scope['dataset_id'],
                      target_etf=self._scope['etf'],
                      research_mode='historical_descriptive_with_explicit_current_method_snapshot',
                      model_calls=0,metric_eligible=False)
        if tool in {'search_knowledge','get_knowledge_passage'}:
            result.update(research_mode='personal_saved_knowledge_with_separate_availability_cutoff',
                knowledge_snapshot_id=self.knowledge['snapshot_id'],knowledge_as_of=self.knowledge['as_of'],
                news_research_as_of=self._scope['as_of'],market_denominator_eligible=False,
                semantic_support_automatically_certified=False)
        if tool=='get_reader_passage':
            result.update(research_mode='explicit_selected_reading_passage_not_market_panel',
                reader_as_of=self.reader['as_of'],news_research_as_of=self._scope['as_of'],
                market_denominator_eligible=False,semantic_support_automatically_certified=False)
        self.audit.append({k:v for k,v in result.items() if k not in {'items','citation'}})
        return result

    def search_evidence(self,query,platform='all',source=None,limit=5,include_unknown_time=False):
        if self.calls>=self.max_calls:
            raise ValueError('Session tool-call budget exhausted')
        return self._finish(self.store.search(query,'evidence',self._scope,platform,source,limit,include_unknown_time),'search_evidence')

    def search_methods(self,query,source=None,limit=5):
        if self.calls>=self.max_calls:
            raise ValueError('Session tool-call budget exhausted')
        return self._finish(self.store.search(query,'methods',self._scope,source=source,limit=limit),'search_methods')

    def get_passage(self,item_id,body_hash,start,end,library='evidence',include_unknown_time=False):
        if self.calls>=self.max_calls:
            raise ValueError('Session tool-call budget exhausted')
        return self._finish(self.store.get_passage(item_id,body_hash,start,end,library,self._scope,include_unknown_time),'get_passage')

    def _knowledge_scope(self):
        if not self.knowledge or self.knowledge.get('enabled',True) is not True or not self.knowledge['items']:
            raise ValueError('No enabled host-frozen knowledge material is available')
        selected=(self.chat_context or {}).get('selection',{})
        if selected.get('kind')=='knowledge':
            return {**self.knowledge,'items':[x for x in self.knowledge['items'] if x['id']==selected['id']]}
        return self.knowledge

    def search_knowledge(self,query,limit=4):
        if self.calls>=self.max_calls:raise ValueError('Session tool-call budget exhausted')
        if not isinstance(query,str) or not 1<=len(query.strip())<=200:
            raise ValueError('Knowledge query must contain 1 to 200 characters')
        if type(limit) is not int or not 1<=limit<=4:raise ValueError('Knowledge result limit must be 1 to 4')
        from backend.product.knowledge_base import search_snapshot
        return self._finish(search_snapshot(self._knowledge_scope(),query,limit),'search_knowledge')

    def get_knowledge_passage(self,item_id,body_hash,start,end):
        if self.calls>=self.max_calls:raise ValueError('Session tool-call budget exhausted')
        from backend.product.knowledge_base import passage_snapshot
        result=passage_snapshot(self._knowledge_scope(),item_id,body_hash,start,end)
        result.update(library='knowledge',citation={'start':result['start'],'end':result['end'],'quote':result['quote']})
        return self._finish(result,'get_knowledge_passage')

    def get_reader_passage(self,item_id,version_id,body_hash,start,end):
        if self.calls>=self.max_calls:raise ValueError('Session tool-call budget exhausted')
        if not self.reader:raise ValueError('No host-selected reader passage is available')
        from backend.product.reader_chat import reader_passage
        return self._finish(reader_passage(self.reader,item_id,version_id,body_hash,start,end),'get_reader_passage')

    def _catalog(self, narrative_id):
        if not self.catalog or narrative_id != self.catalog['narrative_id']:
            raise ValueError('Only the host-selected narrative is accessible')
        return self.catalog

    def get_narrative(self, narrative_id):
        c = self._catalog(narrative_id)
        record = c['record']
        result = {k:v for k,v in record.items() if k not in {'evidence','checks'}}
        if result.get('activity_status') == 'unknown_without_fixed_panel':
            result['activity_status'] = 'unassessed_without_validated_longitudinal_labels'
            result['activity_status_interpretation'] = '尚未依据经核连续观察判定活跃程度；不是说项目没有固定信源手动采集入口。'
        result.update(evidence=record['evidence'][-8:], evidence_count=len(record['evidence']),
            latest_check=record['checks'][-1] if record['checks'] else None,
            catalog_snapshot_id=c['snapshot_id'], catalog_as_of=c['catalog_as_of'],
            evidence_as_of=c['evidence_as_of'], result_limit_applied=len(record['evidence'])>8)
        return self._finish(result,'get_narrative')

    def get_narrative_timeline(self, narrative_id):
        c = self._catalog(narrative_id)
        return self._finish({'narrative_id':narrative_id,'events':c['timeline'][-12:],
            'event_count':len(c['timeline']), 'result_limit_applied':len(c['timeline'])>12,
            'catalog_snapshot_id':c['snapshot_id'],'catalog_as_of':c['catalog_as_of'],
            'evidence_as_of':c['evidence_as_of']},'get_narrative_timeline')

    def get_market_context(self, narrative_id):
        self._catalog(narrative_id)
        if not self.market:
            raise ValueError('No host-frozen market context available')
        import json
        return self._finish(json.loads(canonical(self.market)), 'get_market_context')

    def get_chat_context(self):
        if not self.chat_context:raise ValueError('No host-selected chat context')
        import json
        return self._finish(json.loads(canonical(self.chat_context)), 'get_chat_context')
