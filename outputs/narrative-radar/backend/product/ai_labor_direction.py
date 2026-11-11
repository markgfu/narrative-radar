"""Append-only, source-bound descriptive stance and conditionality observations.

The original capture and its review are immutable. An explicit exact supplement
can add later available text. Diagnostic observations never become daily points.
"""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from backend.collection import ai_labor_daily as daily
from backend.collection.ai_labor_probe import serialized
from backend.collection.ai_labor_supplement import read_saved as supplement_saved, exact_url
from backend.collection.news_transport_v03 import approved_url, article_code
from backend.product.ai_labor_daily_review import _exclusive_json, _seal, _unseal, _time
from backend.product.metric_evidence import MetricEvidence, LEGACY, MEASUREMENT_VERSION as EVIDENCE_VERSION, ratios as evidence_ratios, validate_snapshot

VERSION='ai-labor-direction-composition-v1'
CONTRACT_HASH='804fa5795f19f1040d631eb93f0a39ff4cc82e1b923e8ee0f3e8f557631b3f81'
STANCES=('support','reject','mixed','reported','unclear')
SUBCLAIMS=('task_substitution','labor_demand_reduction','aggregate_net_job_loss','multiple','unclear')
MEMBERSHIPS=('target_discussion','adjacent_only','NONE','unknown')
RATIO_KEYS=tuple(k+'_share' for k in STANCES)+('conditional_share',)
NAMES={'support_share':'支持表达占比','reject_share':'反驳表达占比','mixed_share':'混合立场占比',
       'reported_share':'纯转述占比','unclear_share':'立场不明确占比','conditional_share':'附条件讨论占比'}


def _hash(value):return sha256(serialized(value)).hexdigest()


class AILaborDirection:
    def __init__(self,root,baseline,*,clock=None):
        self.root=Path(root);self.baseline=baseline;self.clock=clock or baseline.clock
        self.path=self.root/'.private-social/ai-labor-direction/v1'
        self.lock=threading.RLock()

    def _contract(self):
        contract=json.loads((self.root/'config/ai_labor_direction_v01.json').read_text(encoding='utf8'))
        core=dict(contract)
        if core.pop('contract_sha256_excluding_this_field',None)!=CONTRACT_HASH or _hash(core)!=CONTRACT_HASH:
            raise ValueError('立场指标测量契约已变化，请保留原版本。')
        return contract

    def _capture(self,id,run_id):
        contract=self._contract();scope=self.baseline._definition_scope(self.baseline._watch(id))
        result=daily.read_saved(self.root,run_id)
        old=self.baseline.daily_review.view(id,run_id)
        original_hash=sha256((Path(result['private_run_dir'])/'result.json').read_bytes()).hexdigest()
        docs=deepcopy(result['documents']);by_id={d['id']:d for d in docs};supplies=[]
        for path in sorted((self.root/'.private-social/ai-labor-supplement/runs').glob('*/result.json')):
            summary=json.loads(path.read_text(encoding='utf8'))
            if summary.get('source_run_id')!=run_id:continue
            supplement=supplement_saved(self.root,summary['run_id'])
            if supplement['source_result_sha256']!=original_hash:raise ValueError('补文与原采集指纹不符。')
            fingerprint=sha256(path.read_bytes()).hexdigest()
            supplies.append({'run_id':supplement['run_id'],'result_sha256':fingerprint,'status':supplement['status'],
                             'started_at':supplement['started_at'],'completed_at':supplement['completed_at']})
            for replacement in supplement['documents']:
                source=by_id.get(replacement['id'])
                if source is None or source.get('_supplement') or source.get('body_text'):
                    raise ValueError('补文目标重复、已存在正文或不在原观察池。')
                if replacement.get('body_text'):
                    source.update(deepcopy(replacement));source['_supplement']=deepcopy(supplies[-1])
        definition={'measurement_contract_sha256':CONTRACT_HASH,'capture_definition':self.baseline.daily_review._definition(scope)}
        basis={'result_sha256':original_hash,'capture_review_revision':old['revision'],
               'capture_reviews_sha256':_hash(old['reviews']),'supplements':supplies,'definition':definition}
        return {'contract':contract,'scope':scope,'result':result,'old':old,'documents':docs,'supplements':supplies,
                'basis':basis,'basis_sha256':_hash(basis),'definition_sha256':_hash(definition)}

    def _directory(self,capture):
        return self.path/capture['result']['run_id']/capture['basis_sha256']

    @contextmanager
    def _mutation(self,capture):
        with self.lock:
            directory=self._directory(capture);directory.mkdir(parents=True,exist_ok=True)
            path=directory/'mutation.lock'
            try:descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL)
            except FileExistsError:raise ValueError('另一份立场复核正在保存，请保留草稿并稍后核对。') from None
            try:
                os.write(descriptor,serialized({'pid':os.getpid(),'at':self.clock()}));os.close(descriptor)
                yield
            finally:path.unlink(missing_ok=True)

    @staticmethod
    def _validate(doc,review,*,stored=False):
        if not isinstance(review,dict):raise ValueError('立场复核需要明确字段。')
        fields={'body_hash','author_stance','conditional','condition_text','reason','full_text_read','quotes','speaker','stance_target'}
        if stored:fields|={'membership','reviewed_at','reviewer_kind','review_basis_sha256'}
        if set(review)-fields:raise ValueError('立场复核包含未允许的字段。')
        if review.get('body_hash')!=doc['body_hash'] or not doc.get('body_text'):
            raise ValueError('已存正文缺失或版本变化，请重新打开。')
        if review.get('author_stance') not in (*STANCES,'none'):raise ValueError('请选择作者立场。')
        if review.get('conditional') is not None and type(review['conditional']) is not bool:
            raise ValueError('附条件状态只能为是、否或待定。')
        if type(review.get('full_text_read')) is not bool:raise ValueError('请明确已读完保存文字。')
        for key,maximum in [('reason',4000),('condition_text',2000),('speaker',2000)]:
            value=review.get(key)
            if key=='reason' and (not isinstance(value,str) or not value.strip()):raise ValueError('请填写判断理由。')
            if value is not None and (not isinstance(value,str) or len(value)>maximum):raise ValueError('判断文字为空或过长。')
        if review.get('conditional') is True and not (review.get('condition_text') or '').strip():
            raise ValueError('附条件讨论需要记录限制所针对的命题。')
        target=review.get('stance_target')
        if (not isinstance(target,dict) or set(target)!={'subclaim','proposition'} or target['subclaim'] not in SUBCLAIMS or
                not isinstance(target['proposition'],str) or not 1<=len(target['proposition'].strip())<=2000):
            raise ValueError('请说明立场针对的子叙事和具体替代命题。')
        quotes=review.get('quotes');body=doc['body_text']
        if not isinstance(quotes,list) or len(quotes)>20:raise ValueError('每篇最多20段引用。')
        for quote in quotes:
            if not isinstance(quote,dict) or set(quote)!={'text','start','end','body_hash'}:raise ValueError('引用字段不完整。')
            s,e=quote['start'],quote['end']
            if (type(s) is not int or type(e) is not int or not isinstance(quote['text'],str) or
                    not 0<=s<e<=len(body) or body[s:e]!=quote['text'] or not quote['text'].strip() or
                    e-s>8000 or quote['body_hash']!=doc['body_hash']):raise ValueError('引用与保存正文的Unicode位置不一致。')
        if stored:
            if review.get('membership') not in MEMBERSHIPS or review.get('reviewer_kind') not in {'local_user','codex_saved_text_review'}:
                raise ValueError('复核来源或归属无效。')
            if review['reviewer_kind']=='codex_saved_text_review' and not re.fullmatch('[a-f0-9]{64}',review.get('review_basis_sha256','')):
                raise ValueError('Codex复核依据指纹缺失。')
            if review['reviewer_kind']=='local_user' and review.get('review_basis_sha256') is not None:
                raise ValueError('用户复核不能冒用Codex依据。')

    def _layer(self,capture):
        labels={};revision=0;previous=None;last=None;directory=self._directory(capture)
        docs={d['id']:d for d in capture['documents']}
        for path in sorted(directory.glob('[0-9]*.json')):
            record=_unseal(json.loads(path.read_text(encoding='utf8')));revision+=1
            if (path.name!=f'{revision:06d}.json' or record.get('revision')!=revision or record.get('previous_record_sha256')!=previous or
                    record.get('basis')!=capture['basis'] or record.get('basis_sha256')!=capture['basis_sha256'] or
                    record.get('run_id')!=capture['result']['run_id'] or record.get('measurement_version')!=VERSION):
                raise ValueError('立场复核版本链或原文依据发生变化。')
            doc=docs.get(record.get('document_id'))
            if doc is None:raise ValueError('立场复核包含池外材料。')
            label=record['review'];self._validate(doc,label,stored=True)
            if (label.get('reviewed_at')!=record.get('created_at') or _time(label['reviewed_at'])>_time(self.clock()) or
                    _time(label['reviewed_at'])<_time(doc['available_at']) or
                    last is not None and _time(label['reviewed_at'])<last):raise ValueError('立场复核时间无效。')
            labels[doc['id']]=deepcopy(label);previous=record['record_sha256'];last=_time(label['reviewed_at'])
        release=None
        if (directory/'release.json').exists():
            release=_unseal(json.loads((directory/'release.json').read_text(encoding='utf8')))
            if (release.get('basis_sha256')!=capture['basis_sha256'] or release.get('review_revision')!=revision or
                    release.get('review_chain_sha256')!=previous):raise ValueError('立场指标发布记录与复核不符。')
        return labels,revision,previous,release

    def _compose(self,capture,labels,*,legacy=False):
        classifications={};targets=[];incomplete=[];source_missing=[];metadata=[]
        old=capture['old']['reviews'];result=capture['result']
        for doc in capture['documents']:
            label=labels.get(doc['id']);prior=old.get(doc['id'])
            classification=label if doc.get('_supplement') else prior
            if classification and classification.get('body_hash')!=doc['body_hash']:classification=None
            valid=bool(classification and classification['membership']!='unknown' and classification.get('full_text_read') and classification.get('quotes'))
            if not valid:incomplete.append(doc['id'])
            classifications[doc['id']]=classification['membership'] if valid else 'unknown'
            if valid and classification['membership']=='target_discussion':targets.append(doc)
            source_ok=False
            try:
                source=doc.get('final_url') or doc.get('url');expected=doc['id'].removeprefix('em:')
                route=exact_url(source) if doc.get('_supplement') else approved_url(source)
                start=doc['_supplement']['started_at'] if doc.get('_supplement') else result['started_at']
                end=doc['_supplement']['completed_at'] if doc.get('_supplement') else result['completed_at']
                source_ok=bool(route and article_code(route)==expected and doc.get('identity_status')=='stable_supplier_listing_id' and
                    not doc.get('redirected_article_code_changed') and doc.get('body_text') and
                    doc.get('publication_precision')=='minute' and not doc.get('publication_time_conflict') and
                    not doc.get('provider_publication_time_conflict') and
                    doc.get('source_listing_minute_independently_verified',doc.get('search_page_minute_matches')) and
                    doc.get('page_publication_chronology',{}).get('future_minute_conflict') is False and
                    _time(start)<=_time(doc['captured_at'])<=_time(doc['available_at'])<=_time(end)<=_time(self.clock()) and
                    _time(doc['published_at']).replace(second=0,microsecond=0)<=_time(doc['available_at']).replace(second=0,microsecond=0))
            except (ValueError,TypeError,KeyError):source_ok=False
            if not source_ok:source_missing.append(doc['id'])
            metadata.append({'id':doc['id'],'title':doc['title'],'membership':classifications[doc['id']],
                'has_direction_review':bool(label),'author_stance':label.get('author_stance') if label else None,
                'conditional':label.get('conditional') if label else None,'stance_target':label.get('stance_target') if label else None,
                'missing':(['正文、时间或身份待核'] if not source_ok else [])+(['材料归属待核'] if not valid else [])})
        categories=Counter(classifications.values());T=len(targets);N=T+categories['adjacent_only']
        stance=Counter();conditional=Counter();subclaims=Counter();reviewed=condition_reviewed=0
        for doc in targets:
            label=labels.get(doc['id'])
            if label and label.get('full_text_read') and label.get('quotes') and label['author_stance'] in STANCES:
                stance[label['author_stance']]+=1;reviewed+=1;subclaims[label['stance_target']['subclaim']]+=1
                if type(label.get('conditional')) is bool:
                    conditional['present' if label['conditional'] else 'absent']+=1;condition_reviewed+=1
                else:conditional['unknown']+=1
            else:stance['unknown']+=1;conditional['unknown']+=1
        known=not incomplete
        stance_complete=known and reviewed==T
        conditional_complete=stance_complete and condition_reviewed==T
        counts={'total':len(capture['documents']),'domain_N':N if known else None,'target_T':T if known else None,
                'known_domain_N':N,'known_target_T':T,'unknown_membership':len(incomplete),
                'stance_reviewed':reviewed,'conditional_reviewed':condition_reviewed,
                'stance_counts':{k:stance[k] for k in (*STANCES,'unknown')},
                'conditional_counts':{k:conditional[k] for k in ('present','absent','unknown')},
                'subclaim_counts':dict(subclaims),'net_balance_all':None,'net_balance_clear':None}
        for key in RATIO_KEYS:
            numerator=conditional['present'] if key=='conditional_share' else stance[key.removesuffix('_share')]
            complete=conditional_complete if key=='conditional_share' else stance_complete
            counts[key]=numerator/T if legacy and complete and T else None
        return counts,metadata,not source_missing,stance_complete,conditional_complete,source_missing,incomplete

    def _run(self,id,run_id,capture=None):
        capture=capture or self._capture(id,run_id);labels,revision,chain,release=self._layer(capture)
        counts,docs,source_complete,stance_complete,conditional_complete,source_missing,incomplete=self._compose(capture,labels,legacy=bool(release and 'metric_evidence' not in release['point']))
        # Preserve the old fixed-source/row/timing gates. Only independently
        # verified supplement text and new review may resolve missing materials.
        retained={g['key']:g for g in capture['old']['gates'] if g['key'] not in {'identity','body','publication_time','reviews','positive_denominator','literature_M1'}}
        reasons=[g['label'] for g in retained.values() if not g['passed']]
        result=capture['result']
        if result['timing'].get('attempt_class')!='daily' or result['timing'].get('daily_timing_eligible') is not True:
            reasons.append('诊断采集不能发布为有效日级点')
        rows=result['search_rows'];assigned=[r for d in capture['documents'] for r in d.get('row_ids',[])];by_id={d['id']:d for d in capture['documents']}
        rows_ok=(Counter(assigned)==Counter(r['row_id'] for r in rows) and len({r['row_id'] for r in rows})==len(rows) and
                 all(r.get('canonical_id') in by_id and r['row_id'] in by_id[r['canonical_id']]['row_ids'] and
                     r.get('row_status')=='retained' and r.get('listing_url_code_conflict') is False and
                     r.get('raw_row_sha256')==_hash(r.get('raw_row')) for r in rows))
        if not rows_ok:reasons.append('返回候选与供应商ID对应未齐')
        if not source_complete:reasons.append('正文、身份或发表时间未齐')
        if incomplete:reasons.append('原文归属复核未齐')
        if not stance_complete:reasons.append('目标材料作者立场复核未齐')
        if not conditional_complete:reasons.append('目标材料附条件复核未齐')
        if not counts['domain_N']:reasons.append('领域分母N尚未明确大于零')
        clocks_ok=all(_time(x)<=_time(self.clock()) for x in [capture['contract']['frozen_at'],result['completed_at']])
        if not clocks_ok:reasons.append('测量版本或采集时钟尚未发生')
        M2_pass=not reasons
        evidence=MetricEvidence(self.root,clock=self.clock);method=evidence.assessment()
        if release and release['point'].get('metric_evidence'):
            snapshot=validate_snapshot(release['point']['metric_evidence'])
            audited=evidence_ratios(counts['domain_N'],counts['target_T'],counts['stance_counts'],counts['conditional_counts']['present'],snapshot=snapshot) if M2_pass else {}
            counts.update({k:audited.get(k) for k in RATIO_KEYS})
        elif not release and M2_pass and method['status']=='ready':
            snapshot=evidence.snapshot()
            calculated=evidence_ratios(counts['domain_N'],counts['target_T'],counts['stance_counts'],counts['conditional_counts']['present'],snapshot=snapshot)
            counts.update({k:calculated[k] for k in RATIO_KEYS})
        if not release and (method['status']!='ready' or not any(method['metrics'][k]['M1_pass'] for k in RATIO_KEYS)):
            reasons.append('逐项文献依据和项目映射尚未通过')
        view={'run_id':run_id,'attempt_class':result['timing']['attempt_class'],'target_date':result['timing']['target_date'],
              'review_revision':revision,'source_complete':source_complete,'stance_complete':stance_complete,
              'conditional_complete':conditional_complete,'can_publish':not reasons,'reason':'；'.join(reasons) or '复核已齐，等待明确发布',
              'counts':counts,'documents':docs,'missing':source_missing+incomplete,'released':bool(release),
              'supplements':deepcopy(capture['supplements']),'basis_sha256':capture['basis_sha256'],
              'metric_evidence':method,'literature_gate':method,
              'legacy_release':deepcopy(LEGACY) if release and 'metric_evidence' not in release['point'] else None}
        if release:
            point=self._point(capture,view,labels,revision,release['released_at'],
                evidence_snapshot=release['point'].get('metric_evidence'),legacy='metric_evidence' not in release['point'])
            if reasons or _hash(point)!=_hash(release.get('point')):raise ValueError('已发布立场指标不再匹配冻结来源与完整计算。')
            view['point']=point;view['can_publish']=False;view['reason']='已发布，保留原文和版本。'
        return view,capture,labels,revision,chain

    def _point(self,capture,view,labels,revision,released_at,*,evidence_snapshot=None,legacy=False):
        times=[capture['contract']['frozen_at'],capture['result']['completed_at']]
        times += [d['available_at'] for d in capture['documents']]
        times += [r['reviewed_at'] for r in capture['old']['reviews'].values()]
        times += [r['reviewed_at'] for r in labels.values()]
        release=_time(released_at)
        if release<max(_time(x) for x in times) or release>_time(self.clock()):raise ValueError('实际释放时间无效，不能回填。')
        counts=view['counts']
        if not legacy:
            evidence_snapshot=evidence_snapshot or MetricEvidence(self.root,clock=self.clock).snapshot()
            validate_snapshot(evidence_snapshot)
            if release < _time(evidence_snapshot['frozen_at']):raise ValueError('立场指标不能早于文献依据冻结时间发布。')
            calculated=evidence_ratios(counts['domain_N'],counts['target_T'],counts['stance_counts'],counts['conditional_counts']['present'],snapshot=evidence_snapshot)
            if any(counts[k]!=calculated[k] for k in RATIO_KEYS):raise ValueError('立场指标与当前文献允许范围不符。')
        point={'point_id':'ai-labor-direction-'+view['run_id'],'run_id':view['run_id'],'target_date':view['target_date'],
                'eligible_daily_point':True,'status':'valid_daily_point','measurement_version':VERSION,
                'measurement_contract_sha256':CONTRACT_HASH,'measurement_definition_sha256':capture['definition_sha256'],
                'contract_sha256':daily.CONTRACT_SHA256,'basis_sha256':capture['basis_sha256'],
                'review_revision':revision,'at':released_at,'feature_available_at':released_at,'observed_at':capture['result']['completed_at'],
                'T':counts['target_T'],'N':counts['domain_N'],'ratios':{k:counts[k] for k in RATIO_KEYS},
                'counts':deepcopy(counts),'source_complete':view['source_complete'],'stance_complete':view['stance_complete'],
                'conditional_complete':view['conditional_complete'],'supplements':deepcopy(capture['supplements'])}
        if not legacy:point.update(measurement_version=VERSION+':'+EVIDENCE_VERSION,
            measurement_definition_sha256=_hash([capture['definition_sha256'],evidence_snapshot]),metric_evidence=deepcopy(evidence_snapshot))
        return point

    def view(self,id):
        base=self.baseline.view(id);runs=[];errors=[];points=[];supplies=[]
        for summary in base['daily']['runs']:
            if summary.get('status')=='timing_not_in_window':continue
            try:
                value,capture,*_=self._run(id,summary['run_id']);runs.append(value)
                for supplement in value['supplements']:
                    entries=[]
                    for doc in capture['documents']:
                        if doc.get('_supplement',{}).get('run_id')!=supplement['run_id']:continue
                        membership=next(d['membership'] for d in value['documents'] if d['id']==doc['id'])
                        entries.append({'id':doc['id'],'title':doc['title'],'body_chars':len(doc['body_text']),
                            'published_at':doc.get('published_at'),'publication_precision':doc.get('publication_precision'),
                            'edited_at':None,'available_at':doc.get('available_at'),
                            'source_url':exact_url(doc.get('final_url')),'membership':membership})
                    supplies.append({**supplement,'source_run_id':summary['run_id'],'documents':entries})
                if value.get('point'):points.append(value['point'])
            except Exception:
                errors.append({'run_id':summary['run_id'],'reason':'原文、补文或立场版本未通过核验，保留记录，不生成曲线。'})
        points.sort(key=lambda p:(_time(p['at']),p['run_id']));previous=None
        for point in points:
            contiguous=bool(previous and datetime.fromisoformat(point['target_date']).date()-datetime.fromisoformat(previous['target_date']).date()==timedelta(days=1) and
                            previous['measurement_definition_sha256']==point['measurement_definition_sha256'] and _time(previous['at'])<_time(point['at']))
            point['break_before']=not contiguous;previous=point
        method=MetricEvidence(self.root,clock=self.clock).assessment()
        return {'watch_id':id,'metric_evidence':method,'literature_gate':method,
                'legacy_release':deepcopy(LEGACY) if any(r.get('legacy_release') for r in runs) else None,
                'measurement':{'version':VERSION,'scope':self._contract()['scope'],
                'definitions':{k:{'name':NAMES[k],'formula':self._contract()['ratios'][k],
                    'reason':'目标材料中的作者立场构成；附条件为独立标签，不是同一总就业命题的投票。'} for k in RATIO_KEYS}},
                'series':{'points':points,'point_count':len(points),'gaps':errors},'runs':runs,'supplements':supplies,
                'daily_capture':{'window':base['daily']['window'],'today':base['daily']['today'],'manual_only':True},
                'no_forecast':True,'independent_human_gold':False}

    def document(self,id,run_id,document_id):
        view,capture,labels,revision,_=self._run(id,run_id)
        doc=next((d for d in capture['documents'] if d['id']==document_id),None)
        if doc is None:raise ValueError('材料不在该次固定观察池。')
        old=capture['old']['reviews'].get(document_id)
        return {'watch_id':id,'run_id':run_id,'revision':revision,'released':view['released'],
                'document':{'id':doc['id'],'title':doc['title'],'body_hash':doc['body_hash'],'body':doc['body_text'],
                    'membership':next(d['membership'] for d in view['documents'] if d['id']==document_id),
                    'published_at':doc.get('published_at'),'publication_precision':doc.get('publication_precision'),
                    'edited_at':None,'captured_at':doc.get('captured_at'),'available_at':doc.get('available_at'),
                    'source_url':exact_url(doc.get('final_url')) if doc.get('_supplement') else approved_url(doc.get('final_url') or doc.get('url')),
                    'source_name':' / '.join(doc.get('publisher_labels_reported',[])),'body_complete':False},
                'existing_review':deepcopy(labels.get(document_id)),'capture_review':deepcopy(old)}

    def _save(self,id,run_id,document_id,expected_revision,review,kind,basis_hash=None,membership=None):
        capture=self._capture(id,run_id)
        with self._mutation(capture):
            view,capture,labels,revision,chain=self._run(id,run_id,capture)
            if view['released']:raise ValueError('已发布记录只读，请保留原件。')
            if type(expected_revision) is not int or expected_revision!=revision:raise ValueError('复核版本已变化，请保留草稿并刷新。')
            doc=next((d for d in capture['documents'] if d['id']==document_id),None)
            if doc is None:raise ValueError('材料不在该观察池。')
            self._validate(doc,review)
            prior=capture['old']['reviews'].get(document_id)
            category=membership if membership is not None else (prior or {}).get('membership','unknown')
            if category not in MEMBERSHIPS:raise ValueError('原文归属无效。')
            if kind=='local_user' and (category!='target_discussion' or doc.get('_supplement')):
                raise ValueError('请先在原文归属流程核对该材料；当前只复核已确认的目标讨论。')
            if category=='target_discussion' and review['author_stance']=='none':raise ValueError('目标讨论需选择立场，不使用无关标签。')
            stamp=self.clock()
            if _time(stamp)<_time(doc['available_at']):raise ValueError('复核不能早于正文取得。')
            label={**deepcopy(review),'membership':category,'reviewed_at':stamp,'reviewer_kind':kind}
            if kind=='codex_saved_text_review':
                if not isinstance(basis_hash,str) or not re.fullmatch('[a-f0-9]{64}',basis_hash):raise ValueError('Codex复核依据缺失。')
                label['review_basis_sha256']=basis_hash
            record=_seal({'schema_version':'ai-labor-direction-review-v1','measurement_version':VERSION,'run_id':run_id,
                'document_id':document_id,'basis':capture['basis'],'basis_sha256':capture['basis_sha256'],
                'revision':revision+1,'previous_record_sha256':chain,'created_at':stamp,'review':label})
            _exclusive_json(self._directory(capture)/f'{revision+1:06d}.json',record)
        return self.document(id,run_id,document_id)

    def save(self,id,run_id,document_id,expected_revision,review):
        return self._save(id,run_id,document_id,expected_revision,review,'local_user')

    def save_codex_review(self,id,run_id,document_id,expected_revision,review,review_basis_sha256,*,membership=None):
        return self._save(id,run_id,document_id,expected_revision,review,'codex_saved_text_review',review_basis_sha256,membership)

    def release(self,id,run_id,expected_revision):
        capture=self._capture(id,run_id)
        with self._mutation(capture):
            view,capture,labels,revision,chain=self._run(id,run_id,capture)
            if type(expected_revision) is not int or expected_revision!=revision:raise ValueError('复核版本已变化，请刷新后发布。')
            if not view['released']:
                if not view['can_publish']:raise ValueError('尚未满足有效日级点条件：'+view['reason'])
                stamp=self.clock();point=self._point(capture,view,labels,revision,stamp)
                record=_seal({'schema_version':'ai-labor-direction-publication-v1','basis_sha256':capture['basis_sha256'],
                    'review_revision':revision,'review_chain_sha256':chain,'released_at':stamp,'point':point})
                if MetricEvidence(self.root,clock=self.clock).snapshot()!=point['metric_evidence']:raise ValueError('立场指标计算期间文献依据发生变化。')
                _exclusive_json(self._directory(capture)/'release.json',record)
        return self.view(id)
