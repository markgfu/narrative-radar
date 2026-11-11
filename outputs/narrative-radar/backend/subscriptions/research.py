"""Immutable personal-feed research snapshots; never a market metric corpus."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

from .store import BJC, pack
from .feeds import aware_date,parse_feed
from .updates import SubscriptionUpdates

MAX_ITEMS = 12
MAX_MODEL_CHARACTERS = 100_000


def fingerprint(value):
    return sha256(pack(value).encode('utf8')).hexdigest()


def snapshot_items(store, cadence='daily', as_of=None, include_library=False):
    if cadence not in {'daily', 'weekly'}:
        raise ValueError('请选择日报或周报')
    stamp = aware_date(as_of or store.clock())
    if not stamp:
        raise ValueError('截止时间须有明确时区')
    end = datetime.fromisoformat(stamp).astimezone(BJC)
    start = end.replace(hour=0, minute=0, second=0, microsecond=0)
    if cadence == 'weekly': start -= timedelta(days=6)
    entries, coverage = [], []
    with store.read_db() as db:
        update_view = SubscriptionUpdates(store).snapshot(end.isoformat(), db=db)
        sources = {}
        for row in db.execute('SELECT source_id,recorded_at,payload FROM source_events ORDER BY seq'):
            if datetime.fromisoformat(row[1]) <= end: sources[row[0]] = json.loads(row[2])
        sources = {k:v for k,v in sources.items() if v['use_brief']}
        for sid,s in sources.items():
            reads = [r for r in db.execute('SELECT captured_at,payload FROM reads WHERE source_id=? ORDER BY seq', (sid,))
                     if datetime.fromisoformat(r[0]) <= end]
            last = reads[-1] if reads else None
            coverage.append({'source_id':sid,'name':s['name'],'active':s['active'],
                'status':json.loads(last[1])['status'] if last else 'not_checked',
                'last_checked_at':last[0] if last else None,
                'checked_in_window':bool(last and datetime.fromisoformat(last[0]) >= start),
                'update_baseline':update_view['sources'].get(sid),
                'full_history_verified':False})
        for item in db.execute('SELECT * FROM items ORDER BY first_seen,id'):
            if item['source_id'] not in sources: continue
            seen = datetime.fromisoformat(item['first_seen'])
            if seen > end: continue
            versions = [r for r in db.execute('SELECT captured_at,payload,version_id FROM versions WHERE item_id=? ORDER BY captured_at,rowid', (item['id'],))
                        if datetime.fromisoformat(r[0]) <= end]
            if not versions: continue
            v = versions[-1]
            classification = update_view['items'].get(item['id'], {})
            # Default daily/weekly briefs use genuine post-baseline updates.
            # Explicit IDs can still request saved historical reading material.
            if not include_library and (not classification.get('is_subscription_update') or seen < start):
                continue
            payload = json.loads(v[1]); source = sources[item['source_id']]
            if sha256(payload['body'].encode('utf8')).hexdigest() != payload['body_hash']:
                raise ValueError('订阅正文校验失败')
            if fingerprint(payload) != v[2]: raise ValueError('订阅版本校验失败')
            published = aware_date(payload['published_at'])
            entries.append({**payload,'item_id':item['id'],'version_id':v[2],
                'source_id':item['source_id'],'source_name':source['name'],'kind':source['kind'],
                'tags':source['tags'],'first_seen':item['first_seen'],'captured_at':v[0],
                'change_kind':'newly_observed' if seen >= start else
                              'revised_existing_item' if classification.get('latest_version_is_revision') and datetime.fromisoformat(v[0]) >= start else
                              'saved_historical_item',
                'publication_window_member':bool(published and start <= datetime.fromisoformat(published) <= end),
                'publication_time_known':bool(published), **classification})
    entries.sort(key=lambda i:(datetime.fromisoformat(i['captured_at']),i['item_id']),reverse=True)
    return {'cadence':cadence,'as_of':end.isoformat(),'window_start':start.isoformat(),
        'window_basis':'explicit_saved_library_selection_not_subscription_updates' if include_library else
                       'new_publication_after_first_successful_baseline_observed_in_window',
        'update_policy_version':update_view['update_policy_version'],
        'source_pool':'personal_subscriptions','items':entries,'coverage':coverage,
        'A_S_G_enabled':False,'narrative_candidates_created':0,'audio_fetched':False}


def item_view(item):
    return {k:v for k,v in item.items() if k != 'body'} | {'body_characters':len(item['body'])}


def verify_feed_originals(store,snapshot,*,db=None):
    """Recover the exact version from its capture XML; never fetch a new feed."""
    if db is None:
        with store.read_db() as connection:
            return verify_feed_originals(store,snapshot,db=connection)
    checks=[];cache={}
    for item in snapshot['items']:
        sid=item['source_id'];source=store.source(db,sid);matched=None
        if source.get('source_id')!=sid:raise ValueError('保存的订阅信源身份已变更')
        recorded_row=db.execute('SELECT v.payload,v.captured_at,i.source_id FROM versions v '
                                'JOIN items i ON i.id=v.item_id WHERE v.item_id=? AND v.version_id=?',
                                (item['item_id'],item['version_id'])).fetchone()
        if not recorded_row:raise ValueError('选中正文版本记录缺失')
        if recorded_row[1]!=item['captured_at'] or recorded_row[2]!=sid:
            raise ValueError('选中正文版本的信源或采集时间不一致')
        recorded=json.loads(recorded_row[0])
        if fingerprint(recorded)!=item['version_id']:raise ValueError('保存的正文版本记录已变更')
        for row in db.execute('SELECT captured_at,payload FROM reads WHERE source_id=? ORDER BY seq',(sid,)):
            if row[0]!=item['captured_at']:continue
            read=json.loads(row[1]);capture=read.get('capture_id','')
            if read.get('status')!='ok' or not re.fullmatch(r'[a-f0-9]{32}',capture):continue
            key=(sid,capture)
            if key not in cache:
                try:raw=(store.path.parent/'raw'/(capture+'.xml')).read_bytes()
                except OSError:continue
                if sha256(raw).hexdigest()!=read['feed_sha256']:raise ValueError('保存的RSS原始文件已变更')
                rows,_=parse_feed(raw,source['feed_url'] or '')
                cache[key]=rows
            for original in cache[key]:
                identity='subscription-item-'+sha256((sid+'\0'+original['provider_id']).encode()).hexdigest()[:24]
                # Verify EVERY field stored by that capture's schema. Later
                # parser fields absent in a legacy version stay unrecorded;
                # do not rewrite its hash or fill the missing media flags.
                if any(k not in original for k in recorded):continue
                payload={k:original[k] for k in recorded}
                if identity==item['item_id'] and fingerprint(payload)==item['version_id']:
                    if any(item[k]!=v for k,v in payload.items()):raise ValueError('RSS原始字段与快照不一致')
                    matched={'item_id':item['item_id'],'version_id':item['version_id'],
                        'feed_sha256':read['feed_sha256'],'capture_id':capture,'captured_at':row[0],
                        'raw_feed_fields_recovered':True,'recorded_fields_verified':sorted(recorded),
                        'unrecorded_current_parser_fields':sorted(set(original)-set(recorded)-{'provider_id'})}
                    break
            if matched:break
        if not matched:raise ValueError('选中版本缺少可回读的原始RSS，请保留原文件或缩小资料范围')
        checks.append(matched)
    return checks


class PersonalResearch:
    def __init__(self, store):
        self.store = store
        self.directory = store.path.parent/'research-snapshots'

    def preview(self, cadence='daily', item_ids=None, as_of=None, include_library=False):
        if type(include_library) is not bool:
            raise ValueError('历史阅读范围必须明确指定')
        # Choosing checkboxes in the current brief never expands its source
        # scope. Historical material requires a separate explicit reading mode.
        draft = snapshot_items(self.store,cadence,as_of,include_library=include_library)
        eligible = {i['item_id']:i for i in draft['items'] if i['body'].strip()}
        if item_ids is None:
            ids = list(eligible)[:MAX_ITEMS]
        elif not isinstance(item_ids,list) or len(item_ids)>MAX_ITEMS or len(set(item_ids))!=len(item_ids) or any(i not in eligible for i in item_ids):
            raise ValueError('请选择至多12个本期有文字的不同条目')
        else: ids = item_ids
        selected = [eligible[i] for i in ids]
        snapshot = {**draft,'items':selected,'eligible_item_count':len(eligible),
            'window_item_count':len(draft['items']), 'omitted_item_count':len(draft['items'])-len(selected),
            'selection_order':ids,'max_items':MAX_ITEMS,'max_model_characters':MAX_MODEL_CHARACTERS,
            'selected_body_characters':sum(len(i['body']) for i in selected)}
        snapshot['snapshot_id']='personal-snapshot-'+fingerprint(snapshot)[:24]
        self.directory.mkdir(parents=True,exist_ok=True)
        target=self.directory/(snapshot['snapshot_id']+'.json')
        if not target.exists():
            with target.open('x',encoding='utf8') as f: f.write(pack(snapshot)+'\n')
        return {**self.view(self.read(snapshot['snapshot_id'])),
                'item_choices':[item_view(i) for i in list(eligible.values())[:100]],
                'choices_truncated':len(eligible)>100}

    def read(self, snapshot_id):
        if not isinstance(snapshot_id,str) or not re.fullmatch(r'personal-snapshot-[a-f0-9]{24}',snapshot_id):
            raise ValueError('请使用本机预览生成的资料快照')
        try: value=json.loads((self.directory/(snapshot_id+'.json')).read_text(encoding='utf8'))
        except (OSError,json.JSONDecodeError): raise ValueError('资料快照未找到或损坏') from None
        expected='personal-snapshot-'+fingerprint({k:v for k,v in value.items() if k!='snapshot_id'})[:24]
        if expected!=snapshot_id or value['snapshot_id']!=snapshot_id: raise ValueError('资料快照校验失败')
        return value

    @staticmethod
    def view(snapshot):
        return {**snapshot,'items':[item_view(i) for i in snapshot['items']],
                'can_generate':bool(snapshot['items']) and snapshot['selected_body_characters']<=MAX_MODEL_CHARACTERS,
                'model_calls':0}

    def document(self,snapshot_id,item_id,version_id):
        s=self.read(snapshot_id)
        item=next((i for i in s['items'] if i['item_id']==item_id and i['version_id']==version_id),None)
        if not item: raise ValueError('条目不属于所选资料版本')
        return item


def passages(item):
    # Cover the complete captured text, with no trimming/normalization.
    text=item['body'];result=[];start=0
    while start<len(text):
        end=min(start+1200,len(text))
        if end<len(text):
            boundary=text.rfind('\n',start+600,end)
            if boundary>=0:end=boundary+1
        result.append({'span_id':f'P{len(result)+1}','start':start,'end':end,'quote':text[start:end]})
        start=end
    return result


class PersonalTools:
    def __init__(self,snapshot,session_id):
        self.snapshot=json.loads(pack(snapshot));self.session_id=session_id
        self.calls=0;self.max_calls=len(snapshot['items'])+2;self.audit=[]

    def finish(self,tool,result):
        if self.calls>=self.max_calls: raise ValueError('本次只读工具预算已用完')
        self.calls+=1
        result.update(snapshot_id=self.snapshot['snapshot_id'],source_pool='personal_subscriptions',
                      session_id=self.session_id,tool=tool,request_id=f'{self.session_id}:{self.calls}',
                      metric_eligible=False,read_only=True)
        self.audit.append({'tool':tool,'request_id':result['request_id']})
        return result

    def get_subscription_context(self):
        s=self.snapshot
        return self.finish('get_subscription_context',{k:v for k,v in PersonalResearch.view(s).items() if k!='model_calls'})

    def get_subscription_document(self,item_id,version_id):
        item=next((i for i in self.snapshot['items'] if i['item_id']==item_id and i['version_id']==version_id),None)
        if not item: raise ValueError('只能读取所选资料版本')
        return self.finish('get_subscription_document',{'item':item_view(item),'passages':passages(item),
            'text_scope':'complete_captured_feed_field_not_verified_article_or_audio_transcript'})

    def search_subscriptions(self,query,limit=3):
        if not isinstance(query,str) or not 1<=len(query.strip())<=200 or type(limit) is not int or not 1<=limit<=5:
            raise ValueError('检索词或数量无效')
        q=query.casefold().strip();hits=[]
        for item in self.snapshot['items']:
            for span in passages(item):
                if q in span['quote'].casefold() or q in item['title'].casefold():
                    hits.append({'item':item_view(item),'passage':span})
        return self.finish('search_subscriptions',{'items':hits[:limit],'matched_passages':len(hits),
            'mode':'literal_retrieval_not_prevalence_or_semantic_score'})
