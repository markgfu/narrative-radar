"""Source-bound, retrospective publication-day sample; never a daily tracking point."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import date,datetime,timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import threading

from backend.collection.ai_labor_probe import now,serialized
from backend.product.ai_labor_baseline import WATCH_ID,FROZEN_DEFINITION,DEFINITION_FIELDS
from backend.product.ai_labor_direction import AILaborDirection,STANCES,RATIO_KEYS
from backend.product.ai_labor_daily_review import _exclusive_json,_seal,_unseal,_time
from backend.product.metric_evidence import MetricEvidence, LEGACY, MEASUREMENT_VERSION as EVIDENCE_VERSION, ratios as evidence_ratios, validate_snapshot

VERSION='ai-labor-history-composition-v1'
MEASUREMENT_HASH='473db8e31b9fbd3e699dcf4c99fc11b91f73321bda8910ffc120e7fb3227b49c'
SUBPANEL_HASH='be45ef00d57d0fd34eab6c9f7288ed8935b5031ee057ca27a9df927741f6ba51'
BASE='.private-social/ai-labor-history'
HOSTS=('finance','stock','biz','hk','bank','insurance','auto')
KEYWORDS=('人工智能','就业','招聘','岗位')

def _hash(value):return sha256(serialized(value)).hexdigest()

def _source(value):
    return value if isinstance(value,str) and re.fullmatch(r'https://(?:'+ '|'.join(HOSTS)+r')\.eastmoney\.com/a/\d{15,24}\.html',value) else None

def _run_id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}',value):raise ValueError('历史批次标识无效。')
    return value

class AILaborHistory:
    def __init__(self,root,baseline,*,clock=None,reader=None):
        self.root=Path(root);self.baseline=baseline;self.clock=clock or now;self.reader=reader;self.lock=threading.RLock();self._verified_sources={}

    def _contract(self):
        c=json.loads((self.root/'config/ai_labor_history_measurement_v01.json').read_text(encoding='utf8'));core=dict(c)
        if core.pop('contract_sha256_excluding_this_field',None)!=MEASUREMENT_HASH or _hash(core)!=MEASUREMENT_HASH:raise ValueError('历史测量口径发生变化，保留旧版而不拼接。')
        if _time(c['frozen_at'])>_time(self.clock()):raise ValueError('历史测量版本的冻结时钟尚未发生。')
        a=json.loads((self.root/'config/ai_labor_history_subpanels_v01.json').read_text(encoding='utf8'));core=dict(a)
        if core.pop('contract_sha256_excluding_this_field',None)!=SUBPANEL_HASH or _hash(core)!=SUBPANEL_HASH or _time(a['frozen_at'])>_time(self.clock()):raise ValueError('探索性历史子面板契约不符。')
        return {**c,'analysis':a}

    def _group(self,contract,group):
        found=next((g for g in contract['analysis']['groups'] if g['id']==group),None)
        if found is None:raise ValueError('请选择已冻结的历史采样组。')
        return found

    def _checked_source(self,run_id):
        if self.reader:return self.reader(self.root,run_id)
        directory=self.root/BASE/'runs'/run_id
        # Cache expensive HTML reconstruction only while every saved source
        # byte remains identical. Stat/mtime equality alone is insufficient.
        fingerprint=lambda:_hash([(p.relative_to(directory).as_posix(),sha256(p.read_bytes()).hexdigest()) for p in sorted(directory.rglob('*')) if p.is_file()])
        before=fingerprint();cached=self._verified_sources.get(run_id)
        if cached and cached[0]==before:
            result=deepcopy(cached[1])
            if before!=fingerprint():raise ValueError('历史来源校验期间发生变化，请保留原始记录。')
            return result
        from backend.collection.ai_labor_history import read_saved
        result=read_saved(self.root,run_id)
        if before!=fingerprint():raise ValueError('历史来源校验期间发生变化，请保留原始记录。')
        self._verified_sources={run_id:(before,deepcopy(result))}
        return result

    def _capture(self,id,run_id):
        watch=self.baseline._watch(id);contract=self._contract();_run_id(run_id)
        result=self._checked_source(run_id)
        path=self.root/BASE/'runs'/run_id/'result.json'
        source_hash=sha256(path.read_bytes()).hexdigest()
        definition={k:watch.get(k) for k in DEFINITION_FIELDS}
        basis={'result_sha256':source_hash,'panel_sha256':result['contract_sha256'],'measurement_contract_sha256':MEASUREMENT_HASH,
               'analysis_contract_sha256':SUBPANEL_HASH,'frozen_definition':contract['claim_definition']}
        if definition!=contract['claim_definition']:raise ValueError('观察命题已改变，历史样本保留但不按新命题重算。')
        if result.get('eligible_daily_point') is not False or not result.get('retrospective'):raise ValueError('该批次不是独立历史样本。')
        if result.get('run_id')!=run_id or _time(result['completed_at'])>_time(self.clock()):raise ValueError('历史来源批次身份或取得时钟无效。')
        if (result.get('publication_start'),result.get('publication_end'))!=(contract['range']['start'],contract['range']['end']):raise ValueError('历史采样日期与测量口径不符。')
        if result['contract_sha256']!=contract['analysis']['sampling_contract_sha256']:raise ValueError('子面板分析与原采样契约不符。')
        return {'result':result,'contract':contract,'basis':basis,'basis_sha256':_hash(basis),
                'definition_sha256':_hash({'contract':MEASUREMENT_HASH,'analysis':SUBPANEL_HASH,'claim_definition':contract['claim_definition']})}

    def _directory(self,capture):return self.root/BASE/'reviews'/capture['result']['run_id']/capture['basis_sha256']

    @contextmanager
    def _mutation(self,capture):
        with self.lock:
            directory=self._directory(capture);directory.mkdir(parents=True,exist_ok=True);path=directory/'mutation.lock'
            try:fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL)
            except FileExistsError:raise ValueError('另一份历史复核正在保存，请稍后核对。') from None
            try:os.write(fd,serialized({'pid':os.getpid(),'at':self.clock()}));os.close(fd);yield
            finally:path.unlink(missing_ok=True)

    def _layer(self,capture):
        directory=self._directory(capture);labels={};revision=0;chain=None;last=None;docs={d['id']:d for d in capture['result']['documents']}
        for path in sorted(directory.glob('[0-9]*.json')):
            record=_unseal(json.loads(path.read_text(encoding='utf8')));revision+=1
            if (path.name!=f'{revision:06d}.json' or record.get('revision')!=revision or record.get('previous_record_sha256')!=chain or
                record.get('basis')!=capture['basis'] or record.get('basis_sha256')!=capture['basis_sha256'] or record.get('run_id')!=capture['result']['run_id']):raise ValueError('历史复核来源或版本链不符。')
            doc=docs.get(record.get('document_id'));label=record.get('review')
            if doc is None:raise ValueError('历史复核包含样本外文章。')
            AILaborDirection._validate(doc,label,stored=True)
            if (label.get('full_text_read') is not True or not label.get('quotes') or label['reviewer_kind']!='codex_saved_text_review' or
                label.get('membership')=='unknown' or label.get('reviewed_at')!=record.get('created_at') or
                _time(label['reviewed_at'])<max(_time(doc['available_at']),_time(capture['contract']['frozen_at']),_time(capture['contract']['analysis']['frozen_at'])) or _time(label['reviewed_at'])>_time(self.clock()) or
                last is not None and _time(label['reviewed_at'])<last):raise ValueError('历史复核时间、归属或原文未齐。')
            if label['membership']=='target_discussion' and label['author_stance'] not in STANCES:raise ValueError('目标材料立场未齐。')
            labels[doc['id']]=deepcopy(label);chain=record['record_sha256'];last=_time(label['reviewed_at'])
        return labels,revision,chain

    def save_codex_review(self,id,run_id,document_id,expected_revision,review,membership,review_basis_sha256):
        capture=self._capture(id,run_id)
        with self._mutation(capture):
            labels,revision,chain=self._layer(capture)
            if type(expected_revision) is not int or revision!=expected_revision:raise ValueError('历史复核版本已改变。')
            doc=next((d for d in capture['result']['documents'] if d['id']==document_id),None)
            if doc is None:raise ValueError('文章不在预先选定的历史样本。')
            AILaborDirection._validate(doc,review)
            if membership not in {'target_discussion','adjacent_only','NONE'} or not review.get('full_text_read') or not review.get('quotes'):raise ValueError('需要完整已存文字复核、明确归属和原句。')
            if membership=='target_discussion' and review['author_stance'] not in STANCES:raise ValueError('目标材料需明确作者立场。')
            if membership!='target_discussion' and review['author_stance']!='none':raise ValueError('非目标材料不进入方向构成。')
            if not re.fullmatch('[a-f0-9]{64}',review_basis_sha256 or ''):raise ValueError('复核依据指纹缺失。')
            stamp=self.clock()
            if _time(stamp)<_time(doc['available_at']):raise ValueError('复核不能早于正文取得。')
            label={**deepcopy(review),'membership':membership,'reviewed_at':stamp,'reviewer_kind':'codex_saved_text_review','review_basis_sha256':review_basis_sha256}
            record=_seal({'schema_version':'ai-labor-history-review-v1','run_id':run_id,'basis':capture['basis'],'basis_sha256':capture['basis_sha256'],
                          'revision':revision+1,'previous_record_sha256':chain,'document_id':document_id,'created_at':stamp,'review':label})
            _exclusive_json(self._directory(capture)/f'{revision+1:06d}.json',record)
        return {'run_id':run_id,'revision':revision+1,'document_id':document_id}

    def _source_ok(self,doc,day,result):
        try:
            code=doc['id'].removeprefix('em:');url=_source(doc.get('final_url'))
            times=doc.get('provider_publication_times',[])
            return bool(url and url.rsplit('/',1)[-1]==code+'.html' and doc.get('identity_status')=='stable_supplier_listing_id' and
                not doc.get('redirected_article_code_changed') and doc.get('body_text') and sha256(doc['body_text'].encode()).hexdigest()==doc.get('body_hash') and
                doc.get('publication_precision') in {'minute','day'} and not doc.get('publication_time_conflict') and
                not doc.get('provider_publication_time_conflict') and doc.get('search_page_minute_matches') is True and
                bool(times) and doc['published_at'][:10]==day and all(_time(t).replace(second=0,microsecond=0)==_time(doc['published_at']).replace(second=0,microsecond=0) for t in times) and
                _time(result['started_at'])<=_time(doc['captured_at'])<=_time(doc['available_at'])<=_time(result['completed_at'])<=_time(self.clock()) and
                _time(doc['published_at']).replace(second=0,microsecond=0)<=_time(doc['available_at']).replace(second=0,microsecond=0))
        except (KeyError,TypeError,ValueError):return False

    def _days(self,capture,labels,revision,reconstructed_at,group='all',*,evidence_snapshot=None,legacy=False):
        result=capture['result'];start=date.fromisoformat(capture['contract']['range']['start']);end=date.fromisoformat(capture['contract']['range']['end']);points=[];gaps=[];summaries=[]
        selected_group=self._group(capture['contract'],group);keywords=selected_group['keywords'];dataset_id='history-'+capture['basis_sha256'][:24]+'-'+group
        definition_sha=_hash([capture['definition_sha256'],selected_group])
        method=None
        if not legacy:
            if evidence_snapshot is not None:validate_snapshot(evidence_snapshot)
            else:
                evidence=MetricEvidence(self.root,clock=self.clock);method=evidence.assessment()
                if method['status']=='ready':evidence_snapshot=evidence.snapshot()
            if evidence_snapshot is not None:definition_sha=_hash([definition_sha,evidence_snapshot])
        for offset in range((end-start).days+1):
            day=(start+timedelta(days=offset)).isoformat();cells=[c for c in result['cells'] if c['target_date']==day and c['keyword'] in keywords]
            ids=sorted({i for c in cells for i in c.get('selected_ids',[])})
            all_docs={d['id']:d for d in result['documents']};docs=[all_docs[i] for i in ids if i in all_docs]
            reasons=[]
            cell_ok=(len(cells)==len(keywords) and Counter(c['keyword'] for c in cells)==Counter(keywords) and
                all(c.get('complete') is True and c.get('query_id')=='history-'+str(KEYWORDS.index(c['keyword'])+1) and
                    isinstance(c.get('selected_ids'),list) and len(c['selected_ids'])<=5 and len(set(c['selected_ids']))==len(c['selected_ids']) for c in cells))
            if not cell_ok:reasons.append(('四个中性词' if group=='all' else selected_group['name'])+'的日期边界或固定前5条前缀未齐')
            if len(docs)!=len(ids):reasons.append('预选文章正文记录未齐')
            missing_source=[d['id'] for d in docs if not self._source_ok(d,day,result)]
            if missing_source:reasons.append('正文、身份或发表日未核齐：'+','.join(missing_source))
            missing_labels=[d['id'] for d in docs if d['id'] not in labels]
            if missing_labels:reasons.append('已存文字归属复核未齐：'+','.join(missing_labels))
            known=[labels[d['id']] for d in docs if d['id'] in labels]
            N=sum(l['membership'] in {'target_discussion','adjacent_only'} for l in known);targets=[l for l in known if l['membership']=='target_discussion'];T=len(targets)
            stances=Counter(l['author_stance'] for l in targets);conditions=Counter('present' if l.get('conditional') is True else 'absent' if l.get('conditional') is False else 'unknown' for l in targets)
            stance_ok=all(l['author_stance'] in STANCES for l in targets) and not missing_labels
            cond_ok=stance_ok and not conditions['unknown']
            if not stance_ok:reasons.append('目标材料作者立场未齐')
            if not cond_ok:reasons.append('目标材料附条件判断未齐')
            if N==0:reasons.append('样本领域分母N尚未明确大于零')
            if not legacy and evidence_snapshot is None:reasons.append('逐项文献依据、原文与项目映射尚未通过')
            counts={'sample_documents':len(ids),'domain_N':N if not missing_labels else None,'target_T':T if not missing_labels else None,
                    'stance_counts':{k:stances[k] for k in (*STANCES,'unknown')},'conditional_counts':{k:conditions[k] for k in ('present','absent','unknown')}}
            coverage={'cells_complete':cell_ok,'source_complete':not missing_source and len(docs)==len(ids),'membership_complete':not missing_labels,
                      'stance_complete':stance_ok,'conditional_complete':cond_ok,'historical_population_complete':False,'text_version_as_of_publication_verified':False}
            summaries.append({'period_date':day,'counts':counts,'coverage':coverage,'reasons':reasons,'evidence_ids':ids})
            if reasons:gaps.append({'period_date':day,'reasons':reasons});continue
            ratios=({'discussion_share':T/N,**{k:(conditions['present'] if k=='conditional_share' else stances[k.removesuffix('_share')])/T if T else None for k in RATIO_KEYS}}
                if legacy else evidence_ratios(N,T,{k:stances[k] for k in STANCES},conditions['present'],snapshot=evidence_snapshot))
            point={'dataset_id':dataset_id,'sampling_group_id':group,'panel_sha256':result['contract_sha256'],'measurement_version':VERSION if legacy else VERSION+':'+EVIDENCE_VERSION,'measurement_definition_sha256':definition_sha,
                'period_date':day,'chart_at':day+'T23:59:59+08:00','chart_time_basis':'publication_day_retrospective','feature_available_at':reconstructed_at,
                'status':'reviewed_retrospective','eligible_retrospective_point':True,'eligible_daily_point':False,'counts':counts,'ratios':ratios,'coverage':coverage,'evidence_ids':ids,
                'break_before':not points or (date.fromisoformat(day)-date.fromisoformat(points[-1]['period_date'])).days!=1}
            if not legacy:point['metric_evidence']=deepcopy(evidence_snapshot)
            points.append(point)
        return points,gaps,summaries

    def _groups(self,capture,labels,revision,stamp,*,evidence_snapshot=None,legacy=False):
        return {g['id']:dict(zip(('points','gaps','days'),self._days(capture,labels,revision,stamp,g['id'],evidence_snapshot=evidence_snapshot,legacy=legacy))) for g in capture['contract']['analysis']['groups']}

    def release(self,id,run_id,expected_revision):
        capture=self._capture(id,run_id)
        with self._mutation(capture):
            labels,revision,chain=self._layer(capture)
            if type(expected_revision) is not int or revision!=expected_revision:raise ValueError('历史复核版本已改变。')
            evidence=MetricEvidence(self.root,clock=self.clock);snapshot=evidence.snapshot()
            stamp=self.clock()
            if _time(stamp)<max([_time(capture['contract']['frozen_at']),_time(capture['contract']['analysis']['frozen_at']),_time(capture['result']['completed_at'])]+[_time(l['reviewed_at']) for l in labels.values()]):raise ValueError('历史重建发布时间不能回填。')
            groups=self._groups(capture,labels,revision,stamp,evidence_snapshot=snapshot);points,gaps,summaries=(groups['all'][k] for k in ('points','gaps','days'))
            if not any(g['points'] for g in groups.values()):raise ValueError('没有满足完整采样、正文、时间与复核条件的回顾日。')
            directory=self._directory(capture)/'releases';version=len(list(directory.glob('[0-9]*.json')))+1
            if evidence.snapshot()!=snapshot:raise ValueError('历史指标计算期间文献依据发生变化。')
            record=_seal({'schema_version':'ai-labor-history-release-v2','version':version,'run_id':run_id,'basis_sha256':capture['basis_sha256'],
                'metric_evidence':snapshot,'review_revision':revision,'review_chain_sha256':chain,'reconstructed_at':stamp,'points':points,'gaps':gaps,'days':summaries,'group_series':groups})
            _exclusive_json(directory/f'{version:06d}.json',record)
        return {'run_id':run_id,'released_version':version,'valid_retrospective_points':len(points),'group_points':{k:len(v['points']) for k,v in groups.items()},'gaps':len(gaps),'eligible_daily_point':False}

    def _release(self,capture,labels,revision,chain):
        paths=sorted((self._directory(capture)/'releases').glob('[0-9]*.json'))
        if not paths:return None
        r=_unseal(json.loads(paths[-1].read_text(encoding='utf8')))
        if (paths[-1].name!=f"{r.get('version',0):06d}.json" or r.get('schema_version') not in {'ai-labor-history-release-v1','ai-labor-history-release-v2'} or
            r.get('run_id')!=capture['result']['run_id']):raise ValueError('历史发布版本身份不符。')
        if r['basis_sha256']!=capture['basis_sha256'] or r['review_revision']!=revision or r['review_chain_sha256']!=chain:return None
        floor=max([_time(capture['contract']['frozen_at']),_time(capture['contract']['analysis']['frozen_at']),_time(capture['result']['completed_at'])]+[_time(l['reviewed_at']) for l in labels.values()])
        if not floor<=_time(r['reconstructed_at'])<=_time(self.clock()):raise ValueError('历史重建发布时间不能回填或发生在未来。')
        legacy=r['schema_version']=='ai-labor-history-release-v1'
        snapshot=None if legacy else validate_snapshot(r.get('metric_evidence'))
        if snapshot and _time(r['reconstructed_at'])<_time(snapshot['frozen_at']):raise ValueError('历史指标发布不能早于文献依据冻结时间。')
        points,gaps,days=self._days(capture,labels,revision,r['reconstructed_at'],evidence_snapshot=snapshot,legacy=legacy)
        if (r['points'],r['gaps'],r['days'])!=(points,gaps,days):raise ValueError('历史曲线已与来源及复核脱离，保留原记录。')
        if r.get('group_series')!=self._groups(capture,labels,revision,r['reconstructed_at'],evidence_snapshot=snapshot,legacy=legacy):raise ValueError('历史子面板已与来源及复核脱离。')
        return r

    def _latest(self):
        paths=sorted((self.root/BASE/'runs').glob('*/result.json'))
        return paths[-1].parent.name if paths else None

    def document(self,id,run_id,document_id,group='all'):
        capture=self._capture(id,run_id);selected_group=self._group(capture['contract'],group);labels,revision,_=self._layer(capture)
        group_ids={i for c in capture['result']['cells'] if c['keyword'] in selected_group['keywords'] for i in c.get('selected_ids',[])}
        if document_id not in group_ids:raise ValueError('材料不在本历史采样组的预选正文中。')
        doc=next((d for d in capture['result']['documents'] if d['id']==document_id),None)
        if doc is None:raise ValueError('材料不在预先选定的历史正文样本。')
        label=labels.get(document_id)
        return {'watch_id':id,'run_id':run_id,'dataset_id':'history-'+capture['basis_sha256'][:24]+'-'+group,'revision':revision,'review':deepcopy(label),
            'document':{'id':doc['id'],'title':doc['title'],'body':doc.get('body_text',''),'body_hash':doc.get('body_hash'),
                'published_at':doc.get('published_at'),'publication_precision':doc.get('publication_precision'),'edited_at':None,
                'captured_at':doc.get('captured_at'),'available_at':doc.get('available_at'),'source_url':_source(doc.get('final_url')),
                'membership':label.get('membership') if label else 'unknown','body_complete':False,'text_version_as_of_publication_verified':False}}

    def view(self,id,symbol='159995.SZ',group='all'):
        watch=self.baseline._watch(id);contract=self._contract();selected_group=self._group(contract,group);run_id=self._latest()
        if symbol not in watch.get('symbols',[]):raise ValueError('请选择本观察已保存关联的ETF。')
        empty={'watch_id':id,'run_id':run_id,'series_mode':'retrospective','sampling_group_id':group,'dataset':None,'range':contract['range'],'series':{'points':[],'gaps':[]},'documents':[],'cells':[],'publication_events':[],
            'etf_alignment':{'symbol':symbol,'modes':{'daily':{'points':[],'events':[],'unknown_events':[]}}},'eligible_daily_point':False}
        if run_id is None:return {**empty,'status':'no_history_dataset','sampling_groups':contract['analysis']['groups']}
        capture=self._capture(id,run_id);labels,revision,chain=self._layer(capture);release=self._release(capture,labels,revision,chain)
        result=capture['result'];dataset_id='history-'+capture['basis_sha256'][:24]+'-'+group
        if release:points,gaps,days=(deepcopy(release['group_series'][group][key]) for key in ('points','gaps','days'))
        else:
            points,gaps,days=self._days(capture,labels,revision,None,group);points=[]
        group_ids={i for c in result['cells'] if c['keyword'] in selected_group['keywords'] for i in c.get('selected_ids',[])}
        docs=[{'id':d['id'],'title':d['title'],'published_at':d.get('published_at'),'publication_precision':d.get('publication_precision'),
            'captured_at':d.get('captured_at'),'available_at':d.get('available_at'),'membership':labels.get(d['id'],{}).get('membership','unknown'),
            'body_chars':len(d.get('body_text','')),'source_url':_source(d.get('final_url')),'has_review':d['id'] in labels} for d in result['documents'] if d['id'] in group_ids]
        events=[{'id':'history-publication-'+d['id'],'kind':'source_publication','at':d['published_at'],'evidence_id':d['id'],'label':d['title'],'detail':d['title'],'url':d['source_url'],'time_basis':'retrospective_current_text_publication'} for d in docs if d.get('published_at')]
        alignment=self.baseline.tracking._alignment(symbol,[],{'publication_events':[],'availability_events':[],'unknown_dates':[]})
        alignment=deepcopy(alignment);alignment['modes']={'daily':alignment['modes']['daily']}
        lo,hi=contract['range']['start'],contract['range']['end']
        alignment['modes']['daily']['points']=[p for p in alignment['modes']['daily']['points'] if lo<=p['date']<=hi]
        alignment['modes']['daily']['events']=events;alignment['modes']['daily']['unknown_events']=[]
        method=MetricEvidence(self.root,clock=self.clock).assessment()
        legacy=bool(release and release['schema_version']=='ai-labor-history-release-v1')
        definition_sha=_hash([capture['definition_sha256'],selected_group])
        if release and not legacy:definition_sha=_hash([definition_sha,release['metric_evidence']])
        return {**empty,'metric_evidence':method,'literature_gate':method,'legacy_release':deepcopy(LEGACY) if legacy else None,
            'status':'reviewed_retrospective' if release else 'awaiting_review_or_release','dataset':{'id':dataset_id,'run_id':run_id,'panel_sha256':result['contract_sha256'],
            'measurement_version':VERSION if legacy or not release else VERSION+':'+EVIDENCE_VERSION,'measurement_definition_sha256':definition_sha,'reconstructed_at':release['reconstructed_at'] if release else None,
            'sampling_group_id':group,'sampling_group_name':selected_group['name'],'keywords':selected_group['keywords'],'analysis_contract_sha256':SUBPANEL_HASH,'analysis_exploratory':True,
            'scope_note':'各中性词每个发表日最新5条、供应商ID去重的有界样本；单查询子面板为采后覆盖诊断后、文本标注前冻结的探索性分析，不能替代四词合并。'},
            'sampling_groups':[{**g,'valid_points':len(release['group_series'][g['id']]['points']) if release else 0,'gaps':len(release['group_series'][g['id']]['gaps']) if release else 7} for g in contract['analysis']['groups']],
            'series':{'points':points,'gaps':gaps,'point_count':len(points)},'days':days,'documents':docs,'cells':[deepcopy(c) for c in result['cells'] if c['keyword'] in selected_group['keywords']],
            'publication_events':events,'etf_alignment':alignment,'review_revision':revision,'released_version':release['version'] if release else None,
            'coverage':{'candidate_rows':len(result['search_rows']),'sample_documents':len(docs),'search_requests':sum(r.get('operation','').startswith('search') for r in result['requests']),
                        'request_count':len(result['requests']),'reviewed_documents':sum(d['id'] in labels for d in docs),'reviewed_documents_all_groups':len(labels)},
            'no_forecast':True,'independent_human_gold':False,'text_version_as_of_publication_verified':False}
