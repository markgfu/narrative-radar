from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.collection.store import now,parse_aware,CN


def write(path,data):Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')


def source_summary(source_id,status,records,run,requests=None,**extra):
    dates=[parse_aware(r['published_at']) for r in records if r.get('published_at')]
    window=[d for d in dates if parse_aware(run['publication_window_start'])<=d<parse_aware(run['publication_window_end'])]
    verified_read=status in {'ok','verified_empty','partial','empty'}
    return {'source_id':source_id,'status':status,'returned_records':len(records) if records or verified_read else None,'in_window_publication_count':len(window) if records or verified_read else None,
        'earliest_returned_publication':min(dates).isoformat() if dates else None,
        'latest_returned_publication':max(dates).isoformat() if dates else None,
        'window_coverage':'bounded_query_prefix_not_complete_platform' if status in {'ok','verified_empty'} else 'unknown_due_failure_or_partial_read',
        'verified_empty_means':'current_bounded_endpoint_response_only_not_no_platform_discussion',
        'requests':requests or [],'metric_eligible':False,**extra}


def text_record(platform,identity,body,captured,published,url,**extra):
    return {'platform':platform,'source_identity':str(identity),'body':body,'body_hash':sha256(body.encode()).hexdigest(),
        'captured_at':captured,'published_at':published,'url':url,'metric_eligible':False,
        'explicit_159995_mention':bool(re.search(r'(?<!\d)159995(?!\d)',body)),
        'relevance_status':'unreviewed_source_text_not_verified_ETF_exposure',**extra}


def prior_stop(state_path,key,credential_fp):
    state=json.loads(state_path.read_text(encoding='utf8')) if state_path.exists() else {}
    s=state.get(key,{})
    return s.get('fingerprint')==credential_fp and s.get('requires_user_refresh',False)


def save_stop(state_path,key,credential_fp,status):
    if status not in {'auth_required','access_denied','rate_limited','redirect_not_followed'}:return
    state=json.loads(state_path.read_text(encoding='utf8')) if state_path.exists() else {}
    state[key]={'fingerprint':credential_fp,'status':status,'requires_user_refresh':True,'recorded_at':now()}
    state_path.parent.mkdir(parents=True,exist_ok=True);write(state_path,state)


def collect_news(panel,run,private,state_path):
    from backend.collection.news import PublicNewsClient,read_jsonp,source_time,article_url,parse_article,clean_search
    plan=panel['news'];client=PublicNewsClient(private/'responses',2*(plan['pages']+plan['max_article_bodies_per_query']))
    sources=[]
    for keyword in plan['keywords']:
        sid='news.em.'+keyword;records=[];returned=[];rejected=0;before=len(client.requests)
        if prior_stop(state_path,'em_news','anonymous'):
            sources.append({'summary':source_summary(sid,'blocked_previous_refusal',[],run),'records':[]});continue
        if client.stopped:
            sources.append({'summary':source_summary(sid,'skipped_after_same_source_failure',[],run,
                skipped_because=client.stopped),'records':[]});continue
        status='ok';seen=set();ranks=0
        for page in range(1,plan['pages']+1):
            raw,request=client.search(keyword,page,plan['page_size'])
            if raw is None:status=request['status'];break
            try:rows=read_jsonp(raw.decode('utf8'))
            except Exception:status='invalid_search_schema';break
            for item in rows:
                ranks+=1
                code=item.get('code') if isinstance(item,dict) else None
                if not isinstance(code,str) or not re.fullmatch(r'\d{15,24}',code):rejected+=1;continue
                if code in seen:continue
                seen.add(code);returned.append((item,request))
            if not rows:break
        fetched=0
        for item,request in returned:
            published=source_time(item.get('date'));code=item['code'];url=article_url(item.get('url'),code)
            r=text_record('news',code,'',request['captured_at'],published,url,title=clean_search(item.get('title')),
                search_excerpt=clean_search(item.get('content')),origin_source=item.get('mediaName'),
                search_request_sha256=request['response_sha256'],body_complete=False,quote_eligible=False,
                record_kind='article_candidate_without_body',body_fetch_status='not_selected_outside_window_or_budget',
                url_basis='provider_returned_link_HTTPS_scheme_upgrade_not_ID_reconstruction')
            in_window=published and parse_aware(run['publication_window_start'])<=parse_aware(published)<parse_aware(run['publication_window_end'])
            if in_window and url and fetched<plan['max_article_bodies_per_query'] and not client.stopped:
                fetched+=1;body,detail=client.fetch(url,'article_body')
                r['body_fetch_status']=detail['status'];r['captured_at']=detail['captured_at']
                if body is not None:
                    try:r.update(parse_article(body,published),response_sha256=detail['response_sha256'],record_kind='captured_article_text_field')
                    except Exception:r['body_fetch_status']='article_parse_or_time_check_failed';rejected+=1
                else:status='partial_article_failure'
            records.append(r)
        request_rows=client.requests[before:];dates=[r['published_at'] for r in records if r['published_at']]
        ordered=all(parse_aware(dates[i])>=parse_aware(dates[i+1]) for i in range(len(dates)-1)) if dates else None
        if status=='ok' and not returned:status='verified_empty'
        if client.stopped:save_stop(state_path,'em_news','anonymous',client.stopped)
        summary=source_summary(sid,status,records,run,request_rows,search_sort_requested='time',
            returned_page_item_count=ranks,rejected_items=rejected,article_fetches=fetched,
            captured_article_bodies=sum(bool(r['body']) for r in records),returned_date_order_verified=ordered,
            publication_window_query_exhaustive=False,body_fetch_budget=plan['max_article_bodies_per_query'],
            response_row_cap=plan['pages']*plan['page_size'])
        sources.append({'summary':summary,'records':records})
    return sources


def collect_xueqiu(root,panel,run,private,state_path):
    from backend.adapters.xueqiu_source import load_settings,XueqiuClient,normalize_post
    cookie,_=load_settings(root/'config/social.local.json');fp=sha256(cookie.encode()).hexdigest()
    plan=panel['xueqiu'];sources=[]
    operations=[('xueqiu.symbol.159995',lambda c:c.symbol_page(),'symbol_discussion_page')]+[
        ('xueqiu.author.'+a,lambda c,a=a:c.author_page(a),'author_timeline_page') for a in plan['author_ids']]
    if not cookie or prior_stop(state_path,'xueqiu',fp):
        return [{'summary':source_summary(sid,'missing_login_config' if not cookie else 'blocked_previous_refusal',[],run),'records':[]} for sid,_,_ in operations]
    client=XueqiuClient(cookie,private/'responses',max_requests=plan['max_requests'],interval=.3)
    details=0;stop=False
    for sid,call,origin in operations:
        before=len(client.requests);records=[];bad=0
        if stop:
            sources.append({'summary':source_summary(sid,'skipped_after_same_source_failure',[],run),'records':[]});continue
        payload,request=call(client);status=request['status']
        if payload is not None:
            data=payload.get('data',payload) if isinstance(payload,dict) else {}
            rows=data.get('list' if origin=='symbol_discussion_page' else 'statuses')
            if not isinstance(rows,list):status='invalid_page_schema';stop=True
            else:
                count=plan['symbol_count'] if origin=='symbol_discussion_page' else plan['author_count']
                rows=rows[:count];status='verified_empty' if not rows else 'ok'
                for post in rows:
                    try:
                        r=normalize_post(post,request['captured_at'],request['url'],request['request_id'],origin)
                        in_window=r['published_at'] and parse_aware(run['publication_window_start'])<=parse_aware(r['published_at'])<parse_aware(run['publication_window_end'])
                        if in_window and not r['body_complete'] and details<plan['max_details'] and not stop:
                            details+=1;obj,detail=client.detail(r['post_id'])
                            if obj is not None:
                                obj=obj.get('data',obj)
                                fuller=normalize_post(obj,detail['captured_at'],detail['url'],detail['request_id'],'post_detail',r['post_id'])
                                fuller['prior_list_version_hash']=r['body_hash'];r=fuller
                            else:
                                r['detail_status']=detail['status'];status='partial_detail_failure';stop=True
                                save_stop(state_path,'xueqiu',fp,detail['status'])
                        r.update(source_identity=r['post_id'],record_kind='captured_social_text_field',metric_eligible=False,
                            analysis_scope='text_only',media_processing_status='excluded_by_user_request')
                        records.append(r)
                    except Exception:bad+=1
        else:
            stop=True;save_stop(state_path,'xueqiu',fp,status)
        if bad and status=='ok':status='partial_parse_failure'
        sources.append({'summary':source_summary(sid,status,records,run,client.requests[before:],
            page=1,sort='time' if origin=='symbol_discussion_page' else 'provider_timeline',rejected_items=bad,
            selected_fixed_watchlist=True,account_real_world_identity_verified=False), 'records':records})
    return sources


async def collect_x(root,panel,run,private):
    from backend.adapters.x_twscrape_runtime import probe
    x=panel['x'];start=parse_aware(run['publication_window_start']).astimezone(timezone.utc).date()
    end=parse_aware(run['publication_window_end']).astimezone(timezone.utc).date()
    from datetime import timedelta
    queries=[q+' since:'+start.isoformat()+' until:'+(end+timedelta(days=1)).isoformat() for q in x['queries']]
    result=await probe(root/'config/x.session.local.json',root,{'queries':queries,'authors':x['author_handles']})
    rows=[json.loads(s) for s in (root/'.private-social'/result['run_id']/'normalized_records.jsonl').read_text(encoding='utf8').splitlines()]
    sources=[];operation_status={s.get('operation'):s.get('status') for s in result['operations']}
    for op,sid in [('search_0','x.query.159995'),('search_1','x.query.sector'),('author_timeline','x.author.'+x['author_handles'][0])]:
        records=[]
        for row in rows:
            observations=[o for o in row['observations'] if o['acquisition_operation']==op and o['primary_operation_sample']]
            if not observations:continue
            o=observations[0];r=dict(row)
            r.update(source_identity=r['post_id'],captured_at=o['captured_at'],source_snapshot=result['run_id'],metric_eligible=False,
                crypto_marketing_flag=bool(re.search(r'0x[a-fA-F0-9]{40}',r['body']) and re.search('代币|邀请码|fomo',r['body'],re.I)),
                relevance_status='requires_relevance_review_not_automatic_ETF_link')
            records.append(r)
        raw_status=operation_status.get(op)
        status='verified_empty' if raw_status=='verified_empty_timeline' else 'ok' if raw_status=='response_returned' else result['status'] if raw_status is None else raw_status
        reqs=[r for r in result['requests'] if r['operation']==op]
        sources.append({'summary':source_summary(sid,status,records,run,reqs,source_snapshot=result['run_id'],
            page_policy='one_response_max10_primary_records',query_window_policy='UTC_day_envelope_plus_exact_local24h_filter',
            publication_window_query_exhaustive=False), 'records':records})
    return sources


def collect_market(root,panel,run,private):
    import subprocess
    from backend.adapters.akshare_source import acquire
    sources=[];plan=panel['market']
    for symbol in plan['symbols']:
        sid='market.em.'+symbol;output=private/(symbol[:6]+'.json')
        start=parse_aware(run['publication_window_start']).astimezone(CN).date().isoformat();end=parse_aware(run['publication_window_end']).astimezone(CN).date().isoformat()
        command=[str(root/'.venv-data/Scripts/python.exe'),str(root/'data_cli.py'),'_worker','--kind','market','--provider','em','--symbol',symbol,'--start',start,'--end',end,'--output',str(output)]
        started=now();status='worker_failed';records=[];error_type=None
        try:
            done=subprocess.run(command,capture_output=True,timeout=plan['whole_call_timeout_seconds'],cwd=root)
            if done.returncode==0 and output.exists():
                data=json.loads(output.read_text(encoding='utf8'));status=data['status']
                for item in data.get('normalized',[]):
                    numbers={k:item[k] for k in ('symbol','date','open','close','high','low','volume_provider_raw','amount_cny')}
                    body=json.dumps(numbers,ensure_ascii=False,sort_keys=True)
                    r=text_record('market',symbol+':'+item['date'],body,item['retrieved_at'],None,None,
                        record_kind='market_daily_bar',trade_date=item['date'],body_complete=False,quote_eligible=False,
                        market_fields=numbers,returns_ready=False,corporate_actions_applied=False,
                        volume_unit='provider_raw_unverified',capture_layer='AKShare_dataframe_not_HTTP_wire')
                    records.append(r)
        except subprocess.TimeoutExpired:status='whole_provider_call_timeout';error_type='TimeoutExpired'
        except Exception as e:error_type=type(e).__name__
        sources.append({'summary':source_summary(sid,status,records,run,provider_calls=1,
            attempted_at=started,finished_at=now(),error_type=error_type,provider='akshare_em',
            trade_dates=[r['trade_date'] for r in records],observation_for_requested_day_known=any(r['trade_date']==end for r in records),
            date_absence_meaning='possible_nontrading_day_or_provider_delay_not_zero_return',returns_ready=False,
            window_coverage='requested_calendar_day_bars_not_verified_exchange_trading_calendar'), 'records':records})
    return sources
