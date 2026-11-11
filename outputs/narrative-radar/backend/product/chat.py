"""Server-owned attention targets; hovering never performs research or writes."""
from hashlib import sha256
from decimal import Decimal
import json
from backend.market.context import MarketContext,validate_bar,canonical,SYMBOLS
from backend.domain.schemas import parse_aware

ACTIONS={'research','papers','narrative_summary','narrative_update','etf_technical','etf_compare','data_gaps'}


def validate_selection(catalogue,selection,knowledge_snapshot=None):
    if not isinstance(selection,dict) or set(selection)!={'kind','id'}:raise ValueError('请选择明确的研究对象')
    kind=selection['kind'];identifier=selection['id']
    if kind=='workspace' and identifier=='workspace':return
    if kind=='etf' and identifier in SYMBOLS:return
    if kind=='narrative' and any(r['narrative_id']==identifier for r in catalogue.summary()['records']):return
    if kind=='candidate' and any(c['candidate_id']==identifier for c in catalogue.summary()['candidates']):return
    if kind=='knowledge' and knowledge_snapshot and knowledge_snapshot.get('enabled',True):
        if any(x.get('id')==identifier and x.get('active',True) and x.get('use_agent',True)
               for x in knowledge_snapshot.get('items',[])):return
    raise ValueError('研究对象不在当前工作台')


def freeze_chat_context(root,catalogue,selection,action='research',knowledge_snapshot=None,study_snapshot=None,reader_snapshot=None):
    validate_selection(catalogue,selection,knowledge_snapshot)
    if action not in ACTIONS:raise ValueError('未知研究功能')
    if action in {'narrative_summary','narrative_update'} and selection['kind'] not in {'narrative','candidate'}:raise ValueError('请选择叙事或待核解释')
    if action in {'etf_technical','etf_compare'} and selection['kind']!='etf':raise ValueError('请选择ETF')
    summary=catalogue.summary();scope=summary['scope'];kind=selection['kind']
    context={'selection':dict(selection),'action':action,'dataset_id':scope['dataset_id'],'as_of':scope['as_of'],
        'method_as_of':scope['method_as_of'],'catalogue_revision':summary['revision'],'read_only':True,
        'narrative':None,'etf':None,'method_scope':'reviewed_source_note_cards_not_verbatim_papers',
        'capabilities':{'can_update_catalogue':False,'can_collect_sources':False,'can_place_orders':False}}
    context['workspace']={'captured_research_documents':len(catalogue.documents),'registered_records':len(summary['records']),
        'pending_candidates':sum(c['status']=='pending_review' for c in summary['candidates']),
        'available_functions':['原文检索','候选审核和档案版本','已采ETF价格背景','个人RSS手动读取和综述','固定来源手动采集'],
        'metrics_validated':False,'lifecycle_validated':False,'forecast_or_causal_effect_validated':False}
    if reader_snapshot is not None:
        if kind != 'workspace' or study_snapshot is not None:
            raise ValueError('阅读选段问答不能套用另一个研究对象')
        from backend.product.reader_chat import reader_manifest, checked_reader_snapshot
        manifest=reader_manifest(reader_snapshot)
        checked_reader_snapshot(reader_snapshot,manifest)
        context['reader']=manifest
    if knowledge_snapshot is not None:
        parse_aware(knowledge_snapshot['as_of'])
        enabled=knowledge_snapshot.get('enabled',True) is True
        items=knowledge_snapshot.get('items',[]) if enabled else []
        context['knowledge']={'enabled':enabled,'revision':knowledge_snapshot['revision'] if enabled else None,
            'snapshot_id':knowledge_snapshot['snapshot_id'] if enabled else None,
            'as_of':knowledge_snapshot['as_of'] if enabled else None,
            'item_count':len(items),'scope':'personal_selected_saved_materials_not_market_measurement_panel',
            'personal_selection_bias':True,'can_read':enabled and bool(items),
            'retrieval_method':knowledge_snapshot.get('retrieval_method') if enabled else None,
            'market_denominator_eligible':False,'transcripts_created':False}
        if kind=='knowledge':
            item=next(x for x in items if x['id']==selection['id'])
            context['knowledge_item']={k:item.get(k) for k in ('id','version_id','title','body_hash','source_kind',
                'body_kind','quote_kind','source_name','url','published_at','published_date','time_precision',
                'edited_at','captured_at','available_at','saved_at')}
            context['knowledge_item']['body_characters']=len(item['body'])
    market=MarketContext(root);payload=market.read()
    if kind=='narrative':
        dossier=catalogue.frozen(selection['id']);r=dossier['record']
        current=[e for e in r['evidence'] if e['version']==r['version'] and e['relation']!='related_context']
        context['narrative']={'title':r['definition']['title'],'definition':r['definition'],'version':r['version'],
            'record_hash':sha256(canonical(r).encode()).hexdigest(),'catalog_snapshot_id':dossier['snapshot_id'],
            'registered_at':r['first_registered_at'],'evidence_as_of':dossier['evidence_as_of'],
            'sources':[{'doc_id':e['candidate']['doc_id'],'body_hash':e['candidate']['body_hash'],
                        'published_at':e['candidate']['published_at'],'available_at':e['candidate']['available_at'],
                        'evidence':e['candidate']['edge']['evidence']} for e in current[:2]],
            'linked_evidence_count':len(current),'selected_source_limit_applied':len(current)>2,
            'status':'circulation_unverified','latest_check':r['checks'][-1] if r['checks'] else None}
    if kind=='candidate':
        c=next(c for c in summary['candidates'] if c['candidate_id']==selection['id'])
        context['narrative']={'title':c['edge']['cause']+' → '+c['edge']['effect'],'definition':c['edge'],
            'version':None,'registered_at':None,'status':'pending_semantic_review_not_registered_narrative',
            'sources':[{'doc_id':c['doc_id'],'body_hash':c['body_hash'],'published_at':c['published_at'],
                        'available_at':c['available_at'],'evidence':c['edge']['evidence']}],
            'linked_evidence_count':1,'selected_source_limit_applied':False,'latest_check':None}
    if kind=='etf':
        if payload:market.view(scope['as_of'])  # Reuse conflicting-version/calendar/price validation.
        symbol=selection['id'];selected={}
        if payload:
            for bar in sorted(payload['bars'],key=lambda b:parse_aware(b['available_at'])):
                if bar['symbol']==symbol and parse_aware(bar['available_at'])<=parse_aware(scope['as_of']):
                    checked=validate_bar(bar);selected[checked['date']]=checked
        rows=[selected[d] for d in sorted(selected)][-30:]
        keys=('date','open','high','low','close','source_id','source_sha256','available_at','captured_at','capture_layer')
        context['etf']={'symbol':symbol,'name':'半导体ETF' if symbol=='159995.SZ' else '沪深300ETF',
            'market_snapshot_id':payload['snapshot_id'] if payload else None,
            'raw_daily_ohlc':[{k:b[k] for k in keys} for b in rows],
            'observed_dates':len(rows),'latest_date':rows[-1]['date'] if rows else None,
            'volume_available':False,'volume_note':'当前已核行情快照未保留同口径成交量，不能进行量价确认。',
            'price_kind':'raw_exchange_ohlc_not_NAV_not_total_return',
            'total_return_ready':False,'calendar_complete':False,
            'known_actions':[a for a in (payload['actions'] if payload else []) if a['symbol']==symbol and parse_aware(a['captured_at'])<=parse_aware(scope['as_of']) and parse_aware(a['available_at'])<=parse_aware(scope['as_of'])],
            'benchmark_closes':market.view(scope['as_of'])['points'][-30:] if payload and action=='etf_compare' else [],
            'note':'仅描述已采日K的开高低收；未验证买卖信号、胜率、收益贡献或未来走势。'}
        if rows:
            latest=rows[-1];span=Decimal(latest['high'])-Decimal(latest['low'])
            context['etf']['descriptive_facts']={
                'scope':'observed_bars_only_not_verified_contiguous_trading_calendar',
                'latest_candle_direction':'up' if Decimal(latest['close'])>Decimal(latest['open']) else 'down' if Decimal(latest['close'])<Decimal(latest['open']) else 'flat',
                'latest_close_fraction_above_low':str((Decimal(latest['close'])-Decimal(latest['low']))/span) if span else None,
                'latest_close_vs_previous_observed_close':'down' if len(rows)>1 and Decimal(latest['close'])<Decimal(rows[-2]['close']) else 'up' if len(rows)>1 and Decimal(latest['close'])>Decimal(rows[-2]['close']) else 'flat_or_no_previous',
                'latest_range_vs_previous_observed_range':'wider' if len(rows)>1 and span>Decimal(rows[-2]['high'])-Decimal(rows[-2]['low']) else 'not_wider_or_no_previous',
                'close_vs_first_observed_close':'down' if Decimal(latest['close'])<Decimal(rows[0]['close']) else 'up' if Decimal(latest['close'])>Decimal(rows[0]['close']) else 'flat',
                'highest_high_observed_bar_number':max(range(len(rows)),key=lambda i:Decimal(rows[i]['high']))+1,
                'latest_is_lowest_close':Decimal(latest['close'])==min(Decimal(b['close']) for b in rows),
                'latest_is_lowest_low':Decimal(latest['low'])==min(Decimal(b['low']) for b in rows),
                'calendar_note':'尚未用完整交易日历核验。日期间隔不能据此认定为漏采，也不能称为连续交易日。'}
    if study_snapshot is not None:
        if not isinstance(study_snapshot,dict) or kind!='knowledge' or study_snapshot.get('knowledge_item_id')!=selection['id']:
            raise ValueError('研究流程与本次问答资料不一致')
        selected=next((x for x in (knowledge_snapshot or {}).get('items',[]) if x.get('id')==selection['id']),None)
        if not selected or selected.get('source_selection')!={'kind':'note','id':study_snapshot.get('note_id')} or selected.get('body_hash')!=study_snapshot.get('note_hash'):
            raise ValueError('请使用当前研究流程保存并启用的原文')
        symbol=study_snapshot.get('symbol')
        if symbol not in SYMBOLS:raise ValueError('当前研究案例的ETF背景尚未接通')
        context['study']=dict(study_snapshot)
        context['etf']=freeze_chat_context(root,catalogue,{'kind':'etf','id':symbol},'etf_technical')['etf']
        comparison_symbols=study_snapshot.get('associated_symbols',[])
        if any(s not in SYMBOLS for s in comparison_symbols):raise ValueError('当前研究案例的ETF对照背景尚未接通')
        context['etf_comparison']={s:freeze_chat_context(root,catalogue,{'kind':'etf','id':s},'etf_technical')['etf'] for s in comparison_symbols}
        context['workspace']['available_functions'].append('同一叙事的保存、提取、核对、跟踪、ETF观察与问答')
    key={'selection':selection,'action':action,'dataset':scope['dataset_id'],
        'revision':summary['revision'],'market':payload['snapshot_id'] if payload else None}
    if 'knowledge' in context:
        key['knowledge']=({k:context['knowledge'][k] for k in ('enabled','revision','snapshot_id')}
            if context['knowledge']['enabled'] else {'enabled':False})
    if 'study' in context:key['study']=context['study']
    if 'reader' in context:
        key['reader']={k:context['reader'][k] for k in ('source_selection','version_id','body_hash','start','end','snapshot_id')}
    context['context_key']=sha256(canonical(key).encode()).hexdigest()
    context['chat_context_id']=sha256(canonical(context).encode()).hexdigest()
    return context


def validate_chat_answer(answer,receipts,context):
    if set(answer)!={'chat_context_id','answer_chinese','citations','limitations'}:raise ValueError('聊天输出字段不匹配')
    if answer['chat_context_id']!=context['chat_context_id'] or not any(r['tool']=='get_chat_context' and r['result'].get('chat_context_id')==context['chat_context_id'] for r in receipts):
        raise ValueError('必须读取并引用当前研究对象')
    if not isinstance(answer['answer_chinese'],str) or not 1<=len(answer['answer_chinese'])<=1600:raise ValueError('回答过长或缺失')
    if not isinstance(answer['limitations'],list) or any(not isinstance(x,str) for x in answer['limitations']):raise ValueError('限制说明格式错误')
    cites=answer['citations']
    if not isinstance(cites,list) or len(cites)>6 or len(receipts)>6:raise ValueError('引用或工具预算超限')
    enriched=[]
    for c in cites:
        if set(c)!={'library','item_id','body_hash','start','end','quote','url'}:raise ValueError('引用字段错误')
        if type(c['start']) is not int or type(c['end']) is not int or not 0<=c['start']<c['end'] or not isinstance(c['quote'],str) or not c['quote']:
            raise ValueError('引用位置或文字无效')
        if c['library'] not in {'evidence','methods','knowledge','reader'}:raise ValueError('未知引用资料库')
        recovery={'knowledge':'get_knowledge_passage','reader':'get_reader_passage'}.get(c['library'],'get_passage')
        result=next((r['result'] for r in receipts if r['tool']==recovery and all(r['result'].get(k)==c[k] for k in ('library','item_id','body_hash'))
            and all(r['result']['citation'].get(k)==c[k] for k in ('start','end','quote'))),None)
        if not result:raise ValueError('引用未从真实工具恢复')
        if c['url'] is not None and c['url']!=result.get('url'):raise ValueError('引用链接与实际原文不一致')
        if c['library']=='knowledge':
            knowledge=context.get('knowledge') or {}
            if not knowledge.get('can_read') or result.get('knowledge_snapshot_id')!=knowledge['snapshot_id']:
                raise ValueError('知识库引用不属于本次冻结范围')
            if context['selection']['kind']=='knowledge' and c['item_id']!=context['selection']['id']:
                raise ValueError('请引用当前选中的知识库材料')
        if c['library']=='reader':
            reader=context.get('reader') or {}
            if (result.get('reader_snapshot_id')!=reader.get('snapshot_id') or not reader
                    or any(c.get(k)!=reader.get(k) for k in ('item_id','body_hash','start','end'))
                    or any(result.get(k)!=reader.get(k) for k in ('item_id','version_id','body_hash','start','end','source_selection','time_metadata','passage_hash'))
                    or result.get('url')!=reader.get('url')
                    or sha256(c['quote'].encode('utf8')).hexdigest()!=reader.get('passage_hash')):
                raise ValueError('阅读引用不属于本次选定原文或版本')
        enriched.append({**c,'url':result.get('url'),'source_url_attached_by_host':c['url'] is None and result.get('url') is not None,
            'title':result.get('title'),'provenance':result.get('provenance'),
            'quote_scope':('selected_reading_passage_not_full_article_or_audio_transcript' if c['library']=='reader' else
                'personal_saved_material_not_fact_certification' if c['library']=='knowledge' else
                'method_note_not_verbatim_paper' if c['library']=='methods' else 'captured_text_field_not_fact_certification'),
            **({**{k:result.get(k) for k in ('source_kind','body_kind','quote_kind','source_name','source_selection',
                'version_id','time_metadata','knowledge_snapshot_id')},'source_type':result.get('source_kind')}
                if c['library']=='knowledge' else {}),
            **({**{k:result.get(k) for k in ('source_kind','body_kind','quote_kind','source_name','source_selection',
                'version_id','time_metadata','reader_snapshot_id','body_complete','audio_fetched','knowledge_saved',
                'feed_kind','published_at','captured_at','available_at')},'source_type':result.get('source_kind')}
                if c['library']=='reader' else {})})
    knowledge=context.get('knowledge') or {}
    if knowledge.get('can_read') and not any(r['tool']=='search_knowledge' and
            r['result'].get('knowledge_snapshot_id')==knowledge['snapshot_id'] for r in receipts):
        raise ValueError('启用知识库时必须实际检索本次冻结材料')
    if context['selection']['kind']=='knowledge' and not any(c['library']=='knowledge' and
            c['item_id']==context['selection']['id'] for c in cites):
        raise ValueError('回答需要核对当前知识库材料的原文')
    if context.get('reader') and not any(c['library']=='reader' for c in cites):
        raise ValueError('阅读选段问答必须实际恢复并引用本次选定原文')
    if context['action']=='papers' and (not any(r['tool']=='search_methods' for r in receipts) or not any(c['library']=='methods' for c in cites)):
        raise ValueError('论文介绍必须实际检索方法资料并恢复引用')
    if context['selection']['kind'] in {'narrative','candidate'} and context['action']!='papers':
        required={s['doc_id'] for s in context['narrative']['sources']}
        if not required<={c['item_id'] for c in cites if c['library']=='evidence'}:raise ValueError('需核对当前叙事的原文依据')
    return {'context_matched':True,'exact_quote_checks_passed':True,'semantic_support_automatically_certified':False,
        'knowledge_searched':knowledge.get('can_read',False),
        'knowledge_citations':sum(c['library']=='knowledge' for c in cites),
        'reader_citations':sum(c['library']=='reader' for c in cites),'tool_calls':len(receipts)},enriched
