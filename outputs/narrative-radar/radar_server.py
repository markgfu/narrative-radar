"""Unified single-user Chinese application, reusing the proven catalogue gateway."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import secrets
import sqlite3
import uuid
import threading
import os
from urllib.parse import urlsplit,parse_qs

from narrative_server import create_workbench
from backend.product.view import ProductView
from backend.subscriptions.store import SubscriptionStore,brief_text
from backend.product.bindings import read_binding
from backend.product.results import latest_review
from backend.subscriptions.research import PersonalResearch
from backend.subscriptions.briefs import latest_personal_result,personal_brief_text,latest_saved_brief
from backend.product.chat import freeze_chat_context
from backend.product.reader_chat import freeze_reader_selection
from backend.product.reader_associations import reader_associations
from backend.product.headlines import Headlines
from backend.subscriptions.browse import SubscriptionBrowser
from backend.adapters.etf_live import ETFLive
from backend.product.etf_monitor import ETFMonitor
from backend.product.etf_research import ETFResearch
from backend.product.forecast_replay import ForecastReplay, MAX_BYTES as FORECAST_REPLAY_BYTES
from backend.product.forecast_operations import ForecastCollection, ForecastOperations, ForecastPriceSource
from backend.adapters.forecast_news import FORECAST_SOURCE_LABELS
from backend.product.etf_analytics_service import ETFAnalyticsService
from backend.product.etf_company_mentions import ETFCompanyMentions
from backend.product.collection_registry import CollectionRegistry
from backend.product.etf_onboarding import ETFOnboarding
from backend.product.narrative_tracking import NarrativeTracking
from backend.product.narrative_comparison import NarrativeComparison
from backend.product.public_sources import PublicSources
from backend.adapters.opencli_sources import opencli_doctor, opencli_local_status
from backend.product.news_materials import NewsMaterials
from backend.product.narrative_notes import NarrativeNotes
from backend.product.note_jobs import NoteJobs
from backend.product.note_sources import source_resolver
from backend.product.knowledge_base import KnowledgeBase
from backend.product.narrative_study import NarrativeStudy
from backend.product.ai_labor_baseline import AILaborBaseline, AILaborRuntimeError
from backend.subscriptions.wechat_import import WechatImport
from backend.subscriptions.werss import WeRSS
from backend.subscriptions.autocheck import SubscriptionAutoCheck
from backend.product.ai_labor_direction import AILaborDirection
from backend.product.ai_labor_history import AILaborHistory
from backend.product.ai_labor_source_pools import source_pool_view
from backend.product.metric_evidence import MetricEvidence
from backend.product.agent_actions import AgentActions
from backend.product.agent_sources import AgentSources
from backend.product.agent_knowledge import AgentKnowledge
from backend.product.sector_news_plan import SectorNewsPlan
from backend.product.sector_news_collect import SectorNewsCollector
from backend.product.sector_news_brief import SectorNewsBrief
from backend.product.sector_news_columns import SectorNewsColumns
from backend.product.sector_news_jobs import SectorNewsOnlineJobs,build_sector_scope,online_configuration
from backend.product.etf_news_profiles import ETFNewsProfiles
from backend.product.sector_news_settings import SectorNewsSettings
from backend.product.sector_news_channels import SectorNewsChannels
from backend.product.social_collection_jobs import SocialCollectionJobs

ROOT=Path(__file__).resolve().parent
CATALOG_ACTIONS={'state','preview','confirm','check','dossier','harness','job','import-discovery','annotate-source'}


def bootstrap(root):
    root=Path(root);private=root/'.private-social/product-v1';private.mkdir(parents=True,exist_ok=True)
    db=private/'catalog.sqlite';source=root/'.private-social/x-review-20261013-v01/candidate_queue.sqlite'
    corpus=root/'.private-social/unified-development-20261013-v01'
    for p in [source,corpus/'documents.jsonl',corpus/'scope.json',corpus/'knowledge.sqlite']:
        if not p.is_file():raise ValueError('Product source snapshot is unavailable')
    if not db.exists():
        temporary=private/('bootstrap-'+uuid.uuid4().hex+'.sqlite')
        try:
            with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as old,closing(sqlite3.connect(temporary)) as new:
                old.backup(new)
            temporary.replace(db)
        finally:
            if temporary.exists():temporary.unlink()
    return read_binding(root,db,(db,corpus/'documents.jsonl',corpus/'scope.json',corpus/'knowledge.sqlite'))


def create_radar(root=ROOT,port=0,paths=None,subscription_path=None,etf_provider=None,etf_root=None,seed_executor=None,seed_enabled=None,sector_source_workbook=None,sector_news_executor=None,sector_online_runner=None,sector_online_configuration=None,etf_news_profile=None,social_executor=None,social_enabled=None,startup_jobs=True):
    root=Path(root).resolve();db,corpus,scope,index=paths or bootstrap(root)
    server=create_workbench(db,port,corpus,scope,index)
    # Only media gains HTTPS access. Scripts/API connections remain local;
    # the player receives an exact saved, validated enclosure after a click.
    server.media_sources="'self' https:"
    view=ProductView(root,server.store)
    subscriptions=SubscriptionStore(subscription_path or root/'.private-subscriptions/subscriptions.sqlite')
    wechat_import=WechatImport(subscriptions)
    werss=WeRSS(root,subscriptions)
    def manual_subscription_read(source_id):
        saved_source=next((s for s in subscriptions.list() if s['source_id']==source_id),None)
        return werss.read(source_id) if saved_source and saved_source.get('acquisition_mode')=='werss_service' else subscriptions.refresh(source_id)
    subscription_autocheck=SubscriptionAutoCheck(subscriptions,manual_reader=manual_subscription_read)
    personal=PersonalResearch(subscriptions);personal_jobs={};personal_job_lock=threading.Lock()
    headlines=Headlines(view,subscriptions)
    subscription_browser=SubscriptionBrowser(subscriptions)
    etf_data=etf_provider or ETFLive(root)
    monitor=ETFMonitor(etf_root or (Path(db).parent/'etf-test-runtime' if paths else root),etf_data)
    etf_research=ETFResearch(root,server.store,monitor,path=monitor.path.parent/'research.sqlite')
    forecast_replay=ForecastReplay(root,monitor.path.parent/'forecast-replay.sqlite',built_in=paths is None)
    etf_analytics=ETFAnalyticsService(root,etf_research.require_symbol)
    seed_private=None if paths is None else monitor.path.parent/'seed-test'
    registry=CollectionRegistry(root,path=None if seed_private is None else seed_private/'collection-list.sqlite',
        subscription_validator=lambda source_id:any(s['source_id']==source_id for s in subscriptions.list()))
    onboarding=ETFOnboarding(root,monitor,path=None if seed_private is None else seed_private/'onboarding.sqlite',
        executor=seed_executor,enabled=(paths is None if seed_enabled is None else seed_enabled),registry=registry)
    tracking=NarrativeTracking(root,view,onboarding,monitor,etf_research,registry=registry,
        path=None if seed_private is None else seed_private/'tracking.sqlite')
    comparison=NarrativeComparison(tracking)
    public_sources=PublicSources(tracking,enabled=paths is None)
    etf_analytics.mentions=ETFCompanyMentions(root,view,tracking)
    notes=NarrativeNotes(root,source_resolver(view,headlines,tracking),tracking,
        path=None if seed_private is None else seed_private/'notes.sqlite')
    knowledge=KnowledgeBase(root,source_resolver(view,headlines,tracking),notes,
        path=None if seed_private is None else seed_private/'knowledge/library.sqlite')
    agent_actions=AgentActions(root/'.private-social/agent-actions/actions.sqlite' if seed_private is None else seed_private/'agent-actions.sqlite',
        AgentSources(subscriptions,wechat_import,werss,notes),AgentKnowledge(knowledge,notes),
        opencli_enabled=(paths is None if social_enabled is None else bool(social_enabled)))
    social_jobs=SocialCollectionJobs(root,path=None if seed_private is None else seed_private/'social-collection/jobs.sqlite',
        executor=social_executor,enabled=(paths is None if social_enabled is None else social_enabled))
    agent_actions.social=social_jobs
    studies=NarrativeStudy(root,source_resolver(view,headlines,tracking),notes,tracking,knowledge,
        path=None if seed_private is None else seed_private/'narrative-studies.sqlite')
    ai_labor_baseline=AILaborBaseline(root,tracking)
    ai_labor_direction=AILaborDirection(root,ai_labor_baseline)
    ai_labor_history=AILaborHistory(root,ai_labor_baseline)
    metric_evidence=MetricEvidence(root)
    note_jobs=NoteJobs(root,notes,path=None if seed_private is None else seed_private/'note-jobs.sqlite')
    note_jobs.reconcile_all()
    sector_plan=SectorNewsPlan(root,path=None if seed_private is None else seed_private/'sector-news-plan.sqlite',source_workbook=sector_source_workbook)
    sector_news=SectorNewsCollector(root,sector_plan,path=None if seed_private is None else seed_private/'sector-news-runs.sqlite',executor=sector_news_executor)
    sector_brief=SectorNewsBrief(root,sector_news,path=None if seed_private is None else seed_private/'sector-news-briefs.sqlite')
    profile_adapter=etf_news_profile
    if profile_adapter is None and paths is not None:
        from backend.adapters.etf_profile import ETFProfile
        def no_profile_network(*args):raise ValueError('隔离验收禁止外部资料请求')
        profile_adapter=ETFProfile(seed_private,provider=etf_data,transport=no_profile_network)
    news_analytics=etf_analytics
    if paths is not None:
        from backend.product.etf_analytics import ETFAnalytics
        news_analytics=ETFAnalytics(seed_private,profile=profile_adapter)
    news_profiles=ETFNewsProfiles(root,monitor,news_analytics,onboarding,
        path=None if seed_private is None else seed_private/'etf-news-profiles.sqlite',profile=profile_adapter)
    news_channels=SectorNewsChannels(root,registry=registry,subscriptions=subscriptions,enabled=paths is None)
    news_settings=SectorNewsSettings(root,news_profiles,sector_plan,channels=news_channels,
        path=None if seed_private is None else seed_private/'sector-news-settings.sqlite')
    news_materials=NewsMaterials(root/'.private-social/news-materials/materials.sqlite' if seed_private is None else seed_private/'news-materials.sqlite',
        daily=sector_news,public=public_sources,subscriptions=subscriptions,registry=registry,settings=news_settings)
    agent_actions.materials=news_materials
    news_materials.agent=agent_actions
    columns=SectorNewsColumns(sector_brief.path.with_name('columns.sqlite'),news_materials,news_profiles,sector_brief,
        settings=news_settings)
    original_knowledge_resolver=knowledge.resolver
    def resolve_knowledge_source(selection):
        if isinstance(selection,dict) and selection.get('kind') in ('sector_column','sector_column_article'):
            return columns.resolve(selection)
        return original_knowledge_resolver(selection)
    knowledge.resolver=resolve_knowledge_source
    news_materials.columns=columns
    tracking.materials=news_materials
    forecast_private=monitor.path.parent/'forecast-operations'
    forecast_operations=ForecastOperations(forecast_replay,forecast_private/'receipts.sqlite',
        ForecastCollection(root,forecast_private,news_materials,online=paths is None),
        ForecastPriceSource(root,forecast_private,online=paths is None,etfs=etf_data))
    forecast_fields={'id','topic_id','day'}
    forecast_actions={
        'inspect':(forecast_operations.inspect,set(),{'scope'}),
        'collect':(forecast_operations.collect,{'request_id'},{'article_urls'}),
        'document':(forecast_operations.document,{'candidate'},set()),
        'review':(forecast_operations.review,{'candidate','decision','reason'},{'complete','tags'}),
        'coverage':(forecast_operations.coverage,{'receipt'},set()),
        'prices':(forecast_operations.prices,set(),set()),
        'price-entry':(forecast_operations.price_entry,{'price_day','symbol','field','value','companion','url'},set()),
        'freeze':(forecast_operations.freeze,set(),{'historical','scope','layout','offset','penalty'}),
        'settle':(forecast_operations.settle,set(),set()),
    }
    public_sources.materials=news_materials
    subscriptions.materials=news_materials
    sector_news.materials=news_materials
    online_config=sector_online_configuration
    if paths is not None and online_config is None and sector_online_runner is None:
        online_config=lambda:{**online_configuration(root),'configured':False,'missing':['isolated_test_mode']}
    sector_online=SectorNewsOnlineJobs(root,sector_news,sector_brief,
        lambda sector_id:build_sector_scope(root,sector_id,etf_analytics,sector_news,sector_brief,profiles=news_profiles),
        path=None if seed_private is None else seed_private/'sector-news-online-jobs.sqlite',
        runner=sector_online_runner,configuration=online_config,profiles=news_profiles,settings=news_settings,channels=news_channels)
    agent_actions.news=sector_online
    news_materials.jobs=sector_online
    agent_actions.news_profiles=news_profiles
    chat_jobs={};chat_job_lock=threading.Lock()
    base=server.RequestHandlerClass

    def sector_catalogue():
        result={**sector_plan.catalogue(),'recent_runs':sector_news.recent(),'latest_published_runs':{}}
        dynamic=news_profiles.listing()['items'];by_id={p['sector_id']:p for p in result['profiles']}
        by_id.update({p['sector_id']:p for p in dynamic});result['profiles']=list(by_id.values())
        result['watch_profiles']=dynamic
        for sector_id in by_id:
            if sector_id=='low_altitude':continue
            try:
                brief=sector_brief.latest_reference(sector_id)
                if brief and brief.get('status')=='ready':
                    saved=sector_news.run_reference(brief['run_id']);profile=saved.get('profile') or {}
                    if (profile.get('sector_id')!=sector_id or profile.get('etf_tickers')!=brief.get('etf_tickers')
                            or brief.get('profile_hash') and brief['profile_hash']!=profile.get('profile_hash')):
                        raise ValueError('已保存日报与采集记录的ETF身份不一致')
                    result['latest_published_runs'][sector_id]=saved
            except (OSError,ValueError,KeyError):
                result.setdefault('published_lookup_errors',{})[sector_id]='已保存日报暂未通过读取核验，未用未发布批次替代。'
        return result

    def freeze_knowledge(args,selection):
        enabled=args.get('use_knowledge',True)
        if type(enabled) is not bool:raise ValueError('知识库开关需要明确选择')
        selected_id=selection.get('id') if isinstance(selection,dict) and selection.get('kind')=='knowledge' else None
        snapshot=knowledge.snapshot(enabled=enabled,selected_id=selected_id)
        if enabled and ('use_knowledge' in args or 'expected_knowledge_revision' in args):
            revision=args.get('expected_knowledge_revision')
            if type(revision) is not int or revision!=snapshot['revision']:
                raise ValueError('知识库已变化，请刷新资料后重新发送')
        return snapshot

    def freeze_reading(args):
        if args.get('reading_selection') is None:return None
        if args.get('selection')!={'kind':'workspace','id':'workspace'} or args.get('study_id') is not None:
            raise ValueError('阅读选段问答需要使用当前阅读对象，请开启新话题')
        return freeze_reader_selection(source_resolver(view,headlines,tracking),args['reading_selection'])

    def freeze_study(args,selection):
        if args.get('study_id') is None:return None
        current=studies.recover_dead_job(args['study_id'])['study']
        if any(job and job.get('error_type')=='RestartInterrupted' for job in current['jobs'].values()):
            raise ValueError('上次研究服务已退出；请先核对遗留模型进程，再继续这一研究记录')
        frozen=studies.chat_context(args['study_id'])
        if args.get('use_knowledge') is not True or selection!={'kind':'knowledge','id':frozen['knowledge_item_id']}:
            raise ValueError('请使用本研究流程已保存并启用的资料提问')
        current=studies.view(args['study_id'])
        watch=current['tracking']['watch']
        candidate=(current.get('extraction') or {}).get('candidates',[])[current['confirmation']['candidate_index']]
        frozen['definition']={key:watch.get(key) for key in ('title','proposition','cause','effect','revision')}
        frozen['associated_symbols']=list(watch['symbols'])
        frozen['symbol_roles']={symbol:('宽基对照' if symbol=='510300.SH' else '行业观察') for symbol in watch['symbols']}
        frozen['definition']['condition']=candidate.get('condition')
        frozen['definition']['horizon']=candidate.get('horizon')
        source=current['source']
        frozen['source_identity']={
            'original_title':source['title'], 'source_name':source.get('source_name'),
            'url':source['url'], 'body_hash':source['body_hash'],
            'excerpt_hash':source['excerpt_hash'],
            'source_start':source['source_start'], 'source_end':source['source_end'],
            'material_kind':'saved_article_excerpt',
            'original_article_completeness':'not_verified',
        }
        return frozen

    class Handler(base):
        def do_GET(self):
            if self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}':
                self.send({'error':'Loopback Host required'},403);return
            if self.path=='/api/catalog/state':self.path='/api/state';return super().do_GET()
            try:
                if self.path=='/':
                    page=(root/'frontend/radar.html').read_text(encoding='utf8').replace('__CSRF__',server.review_token)
                    self.send(page,content_type='text/html; charset=utf-8')
                elif self.path in {'/sector-columns.js','/workspace-settings.js','/workspace-system.css','/workspace-home.css','/etf-analytics.js','/etf-analytics.css','/discovery-reader.css','/discovery-news.css','/sector-news-setup.js','/sector-news-setup.css','/discovery-selection.js','/discovery-selection.css','/agent-actions.js','/subscription-autocheck.js','/subscription-autocheck.css','/metric-evidence.js','/metric-evidence.css','/ai-labor-history.js','/ai-labor-history.css','/ai-labor-source-pools.js','/ai-labor-direction.js','/ai-labor-direction.css','/wechat-import.js','/wechat-import.css','/radar.css','/radar.js','/research-workbench.js','/subscription-research.js','/context-chat.js','/attention.js','/headlines.js','/subscription-library.js','/podcast-player.js','/etf-monitor.js','/etf-alignment.js','/etf-library.js','/collection-list.js','/narrative-comparison.js','/narrative-insights.js','/public-sources.js','/narrative-comparison.css','/narrative-tracking.js','/narrative-network.js','/motion-14.11.1.js','/reader-associations.js','/narrative-tracking.css','/narrative-notes.js','/narrative-notes.css','/knowledge-library.js','/knowledge-library.css','/narrative-study.js','/narrative-study.css','/workspace-pages.js','/workspace-pages.css','/etf-workspace.css'}:
                    name=self.path[1:];value=(root/'frontend'/name).read_text(encoding='utf8')
                    self.send(value,content_type='text/css; charset=utf-8' if name.endswith('.css') else 'text/javascript; charset=utf-8')
                elif self.path=='/api/product/state':self.send(view.snapshot())
                elif self.path=='/api/catalog/summary':self.send(server.store.summary(include_history=False))
                elif self.path=='/api/subscriptions':self.send({'sources':subscriptions.list()})
                elif self.path=='/api/subscriptions/werss/qr/image':
                    image=werss.qr_image()
                    self.send_response(200)
                    self.send_header('Content-Type','image/png')
                    self.send_header('Content-Length',str(len(image)))
                    self.send_header('Cache-Control','no-store')
                    self.send_header('X-Content-Type-Options','nosniff')
                    self.send_header('Cross-Origin-Resource-Policy','same-origin')
                    self.send_header('Referrer-Policy','no-referrer')
                    self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'")
                    self.end_headers();self.wfile.write(image)
                elif self.path=='/api/etf/state':self.send(monitor.state())
                elif self.path=='/api/etf/seed/list':self.send(onboarding.listing())
                elif self.path=='/api/collection/list':self.send({'snapshot':registry.snapshot(),'taxonomy':registry.taxonomy()})
                elif self.path=='/api/collection/history':self.send({'items':registry.history()})
                elif self.path=='/api/etf/news-profiles':self.send(news_profiles.listing())
                elif urlsplit(self.path).path=='/api/sector-news/settings':
                    query=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
                    if query and(set(query)!={'sector_id'}or len(query['sector_id'])!=1):raise ValueError('日报设置范围参数不合法')
                    self.send({'settings':news_settings.view(query.get('sector_id',['semiconductor'])[0])})
                elif urlsplit(self.path).path=='/api/sector-news/online/status':
                    query=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
                    if query and(set(query)!={'sector_id'}or len(query['sector_id'])!=1):raise ValueError('在线资讯范围参数不合法')
                    self.send(sector_online.status(query.get('sector_id',['semiconductor'])[0]))
                elif urlsplit(self.path).path=='/api/sector-news/channel-materials':
                    query=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
                    if set(query)!={'job_id'} or len(query['job_id'])!=1:raise ValueError('补充材料参数不合法')
                    self.send({'collection':sector_online.channel_materials(query['job_id'][0])})
                elif self.path=='/api/sector-news/catalogue':self.send(sector_catalogue())
                elif self.path=='/api/tracking/list':self.send(tracking.listing())
                elif self.path=='/api/notes/list':
                    listing=notes.list();receipts=note_jobs.latest_many([item['id'] for item in listing['items']])
                    self.send({**listing,'items':[{**item,'latest_job':receipts[item['id']]} for item in listing['items']]})
                elif self.path=='/api/knowledge/state':self.send(knowledge.state())
                elif self.path=='/api/opencli/status':self.send(opencli_local_status())
                elif self.path=='/api/agent/capabilities':self.send(agent_actions.capabilities())
                elif self.path=='/api/knowledge/list':self.send(knowledge.listing())
                elif self.path=='/api/study/list':self.send(studies.listing())
                elif self.path=='/api/collection/gaps':
                    audit=json.loads((root/'artifacts/product-20261014-v15/未纳入采集清单的信源对照.json').read_text(encoding='utf8'))
                    current=registry.snapshot();selected={s.get('settings',{}).get('media_name') for s in current['sources'] if s['adapter']=='authority_news' and s['enabled']}
                    audit['current_collection_revision']=current['revision']
                    for row in audit['existing_material_sources']:
                        row.pop('evidence',None);row['currently_selected_exact_label']=row['name'] in selected
                    for row in audit['personal_sources']:
                        names={s['source_id'] for s in subscriptions.list() if s['name']==row['name']}
                        row['currently_selected']=any(s['adapter']=='subscription_rss' and s['enabled'] and s['settings']['source_id'] in names for s in current['sources'])
                    self.send(audit)
                else:self.send({'error':'Not found'},404)
            except Exception:self.send({'error':'无法读取此页资料，请保留当前操作并重试。'},400)

        def do_POST(self):
            prefix='/api/catalog/'
            if self.path.startswith(prefix) and self.path[len(prefix):] in CATALOG_ACTIONS-{'state'}:
                self.path='/api/'+self.path[len(prefix):];return super().do_POST()
            expected=f'http://127.0.0.1:{self.server.server_port}'
            if (self.headers.get('Host')!=expected.removeprefix('http://') or self.headers.get('Origin')!=expected
                    or not secrets.compare_digest(self.headers.get('X-Narrative-CSRF',''),server.review_token)):
                self.send({'error':'Same-origin review token required'},403);return
            try:
                size=int(self.headers.get('Content-Length','0'))
                limit=180000 if self.path in {'/api/sector-news/settings/save','/api/sector-news/source-list/save'} else 1500000 if self.path in {'/api/subscriptions/import','/api/subscriptions/wechat/preview'} else 800000 if self.path in {'/api/tracking/ai-labor/daily/review/save','/api/tracking/ai-labor/direction/save'} else 200000 if self.path=='/api/sector-news/brief/publish-reviewed' else 40000 if self.path in {'/api/notes/create','/api/notes/review','/api/subscriptions/wechat/confirm'} else 12000
                if self.path=='/api/etf/forecast-replay/import':limit=FORECAST_REPLAY_BYTES
                if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type')!='application/json' or not 0<size<=limit:
                    raise ValueError('Bounded JSON body required')
                self.connection.settimeout(10);a=json.loads(self.rfile.read(size))
                if not isinstance(a,dict):raise ValueError('Object required')
                if self.path=='/api/study/create' and set(a)<= {'case_id','restart_of','watch_id'}:
                    if 'watch_id' in a and set(a)=={'watch_id'}:result=studies.open_watch(a['watch_id'])
                    elif 'watch_id' not in a:result=studies.create(**a)
                    else:raise ValueError('请选择新案例或已有叙事')
                elif self.path=='/api/study/open-watch' and set(a)=={'watch_id'}:result=studies.open_watch(a['watch_id'])
                elif self.path=='/api/study/view' and set(a)<= {'id','symbol'} and 'id' in a:
                    studies.recover_dead_job(a['id'])
                    result=studies.view(**a)
                elif self.path=='/api/study/save' and set(a)<= {'id','collect_knowledge','use_agent','tags'} and 'id' in a:result=studies.save(**a)
                elif self.path=='/api/study/confirm' and set(a)=={'id','extraction_id','candidate_index','symbols','reason','checks'}:result=studies.confirm(**a)
                elif self.path=='/api/study/scan' and set(a)=={'id'}:result=studies.scan(**a)
                elif self.path=='/api/study/observe' and set(a)<= {'id','symbol','expected_revision','reason','peek'} and {'id','symbol','expected_revision'}<=set(a):result=studies.observe(**a)
                elif self.path=='/api/study/job' and set(a)=={'id','kind'}:
                    if a['kind'] not in {'extract','ask'}:raise ValueError('研究任务类型不支持')
                    result=studies.recover_dead_job(a['id'])['study']['jobs'][a['kind']] or {'status':'not_started','job_id':None}
                elif self.path=='/api/study/extract' and set(a)=={'id'}:
                    current=studies.recover_dead_job(a['id'])['study'];selected=current['note']
                    if selected is None:raise ValueError('请先保存这一段原文')
                    prior=current['jobs']['extract']
                    if prior and prior.get('error_type')=='RestartInterrupted':
                        raise ValueError('上次研究服务已退出；请先核对遗留模型进程，系统不会自动重发提取')
                    if prior and prior['status']=='running':result=prior
                    else:
                        if current['review']:raise ValueError('该候选已核对，请在新练习中重新提取')
                        if len(notes.get(selected['id'])['extractions'])>=10:raise ValueError('此原文已达到提取次数上限')
                        if not server.research_lock.acquire(blocking=False):raise ValueError('另一个Harness任务尚未结束')
                        jid='study-note-'+uuid.uuid4().hex[:16]
                        try:studies.bind_job(a['id'],'extract',jid,runtime_pid=os.getpid())
                        except Exception:server.research_lock.release();raise
                        study_id=a['id'];selected_note=dict(selected)
                        def work_study_note():
                            run_id=None
                            try:
                                from harness.run_note import run
                                out,report,answer=run(selected_note);run_id=out.name
                                if 'error' in report or answer is None:raise ValueError('研究原文提取未完成')
                                notes.add_extraction(selected_note['id'],answer,run_id)
                                studies.finish_job(study_id,'extract',jid,run_id,'succeeded')
                            except Exception as exc:
                                studies.finish_job(study_id,'extract',jid,run_id,'failed',type(exc).__name__)
                            finally:server.research_lock.release()
                        threading.Thread(target=work_study_note,daemon=True).start()
                        result={'job_id':jid,'status':'running'}
                elif self.path=='/api/opencli/doctor' and not a:result=opencli_doctor()
                elif self.path=='/api/agent/act' and set(a) in ({'request_id','message','context'},{'request_id','message','context','choice'}):result=agent_actions.act(**a)
                elif self.path=='/api/agent/news-preflight' and set(a) in ({'request_id','message','context'},{'request_id','message','context','choice'}):result=agent_actions.news_preflight(**a)
                elif self.path=='/api/social/collection/job' and set(a)=={'job_id'}:result={'job':social_jobs.get(a['job_id'])}
                elif self.path=='/api/social/collection/document' and set(a)=={'job_id','post_id'}:result=social_jobs.document(a['job_id'],a['post_id'])
                elif self.path=='/api/knowledge/save' and set(a)=={'selection','tags','use_agent'}:result=knowledge.save(**a)
                elif self.path=='/api/knowledge/list' and set(a)<={'query','kind','tag'}:result=knowledge.listing(**a)
                elif self.path=='/api/knowledge/document' and set(a)=={'id'}:result=knowledge.document(a['id'])
                elif self.path=='/api/knowledge/update' and set(a)=={'id','changes','expected_revision'}:result=knowledge.update(a['id'],a['changes'],a['expected_revision'])
                elif self.path=='/api/notes/create' and set(a)=={'kind','text','comment','selection','source_start','source_end','playback_seconds'}:result=notes.create(**a)
                elif self.path=='/api/notes/get' and set(a)=={'id'}:
                    result=notes.get(a['id']);receipt=note_jobs.get(note_id=a['id'])
                    result['latest_job']=None if receipt['status']=='not_started' else receipt
                elif self.path=='/api/notes/review' and set(a)=={'note_id','extraction_id','candidate_index','candidate','status','reason','expected_revision'}:result=notes.review(**a)
                elif self.path=='/api/notes/attach-material' and {'note_id','watch_id','expected_revision','relationship_tag','relationship_reason'}<=set(a)<={'note_id','watch_id','expected_revision','relationship_tag','relationship_reason','expected_definition_hash'}:result=notes.attach_material(**a)
                elif self.path=='/api/notes/confirm' and {'note_id','extraction_id','candidate_index','symbols','reason'}<=set(a)<={'note_id','extraction_id','candidate_index','symbols','reason','watch_id','expected_revision','review_id','relationship_tag','relationship_reason','expected_definition_hash'}:result=notes.confirm(**a)
                elif self.path=='/api/notes/job' and set(a) in ({'job_id'},{'note_id'},{'note_id','request_id'}):
                    if 'request_id' in a and a['request_id'] is None:raise ValueError('请求身份不能为空')
                    result=note_jobs.get(**a)
                elif self.path=='/api/notes/extract' and set(a) in ({'note_id'},{'note_id','request_id'}):
                    if 'request_id' in a and a['request_id'] is None:raise ValueError('请求身份不能为空')
                    selected=notes.get(a['note_id']);note=selected['note']
                    prior=note_jobs.get(note_id=a['note_id'],request_id=a.get('request_id'))
                    if prior['status']!='not_started':result=prior
                    else:
                        if not server.research_lock.acquire(blocking=False):raise ValueError('另一个Harness任务尚未结束')
                        try:reserved=note_jobs.start(note['id'],a.get('request_id'))
                        except Exception:server.research_lock.release();raise
                        if not reserved['launch']:
                            server.research_lock.release();result=reserved['job']
                        else:
                            jid=reserved['job']['job_id']
                            def work_note():
                                reaped=None
                                try:
                                    from harness.run_note import run
                                    out,report,answer=run(note)
                                    reaped=report.get('runtime_process_reaped')
                                    note_jobs.bind_run(jid,out.name,reaped)
                                    if 'error' in report or answer is None:raise ValueError('Harness note extraction failed')
                                    saved=notes.add_extraction(note['id'],answer,out.name)
                                    note_jobs.finish(jid,extraction_id=saved['extraction']['id'],runtime_process_reaped=reaped)
                                except Exception as exc:
                                    note_jobs.finish(jid,error_type=type(exc).__name__,runtime_process_reaped=reaped)
                                finally:server.research_lock.release()
                            try:threading.Thread(target=work_note,daemon=True).start()
                            except Exception:
                                try:note_jobs.finish(jid,error_type='WorkerDispatchFailed',runtime_process_reaped=True)
                                finally:server.research_lock.release()
                                raise
                            result=reserved['job']
                elif self.path=='/api/evidence/search' and set(a)<= {'query','platform'}:
                    result=view.search(a.get('query'),a.get('platform','all'))
                elif self.path=='/api/etf/poll' and not a:result=monitor.poll()
                elif self.path=='/api/etf/search' and set(a)=={'query'}:result=etf_data.search(a['query'])
                elif self.path=='/api/etf/watchlist' and set(a)=={'symbols','expected_revision'}:
                    previous={w['symbol'] for w in monitor.state()['watchlist']}
                    result=monitor.set_watchlist(a['symbols'],a['expected_revision'])
                    result['onboarding_jobs']=[]
                    result['news_profile_preparations']=[]
                    for w in result['watchlist']:
                        if w['symbol'] in previous:continue
                        try:result['onboarding_jobs'].append(onboarding.start(w['symbol']))
                        except Exception:result['onboarding_jobs'].append({'symbol':w['symbol'],'state':'initialization_unavailable','error':'ETF已加入；资料初始化未启动，请核对采集清单。'})
                        try:result['news_profile_preparations'].append(news_profiles.start(w['symbol'],refresh=True))
                        except Exception:result['news_profile_preparations'].append({'symbol':w['symbol'],'state':'failed','message':'ETF已加入；资讯范围资料尚未准备完成。'})
                elif self.path=='/api/etf/news-profile/prepare' and set(a)=={'symbol'}:result=news_profiles.start(a['symbol'],refresh=True)
                elif self.path=='/api/etf/seed/start' and set(a)=={'symbol','refresh'}:result=onboarding.start(**a)
                elif self.path=='/api/etf/seed/view' and set(a)<={'symbol','filter','query'} and 'symbol' in a:result=onboarding.view(**a)
                elif self.path=='/api/etf/seed/document' and set(a)=={'symbol','doc_id'}:result=onboarding.document(**a)
                elif self.path=='/api/collection/list' and set(a)=={'revision'}:result={'snapshot':registry.snapshot(a['revision']),'taxonomy':registry.taxonomy()}
                elif self.path=='/api/sector-news/import' and not a:result=sector_plan.import_sources()
                elif self.path=='/api/sector-news/preview' and set(a)=={'sector_id'}:result={'plan':sector_plan.preview(a['sector_id'])}
                elif self.path=='/api/sector-news/start' and set(a)=={'plan_id'}:result={'run':sector_news.start(a['plan_id'])}
                elif self.path=='/api/sector-news/view' and set(a)=={'run_id'}:
                    result=sector_news.view(a['run_id'])
                    try:result['brief']=sector_brief.for_run(a['run_id'])
                    except ValueError:result.update(brief=None,brief_error='已存简报的原文或日期核验未通过，请查看采集记录。')
                elif self.path=='/api/sector-news/document' and set(a)=={'run_id','document_id'}:result={'document':sector_news.document(a['run_id'],a['document_id'])}
                elif self.path=='/api/sector-news/brief/build' and {'run_id','day','document_ids'}<=set(a)<={'run_id','day','document_ids','selection_reason','excerpt_spans'}:result={'brief':sector_brief.build(**a)}
                elif self.path=='/api/sector-news/brief/publish-reviewed' and set(a)=={'run_id','day','items','headline','overview','review_reason'}:result={'brief':sector_brief.publish_reviewed(**a)}
                elif self.path=='/api/sector-news/columns/search' and set(a)<={'sector_id','day','query','id'}:result=columns.search(**a)
                elif self.path=='/api/sector-news/columns/build' and set(a)=={'sector_id','day'}:result=columns.build(**a)
                elif self.path=='/api/sector-news/columns/document' and set(a)=={'id'}:result={'document':columns.document(**a)}
                elif self.path=='/api/etf/forecast-columns/context' and {'symbol','day'}<=set(a)<={'symbol','day','report_id'}:
                    result=forecast_operations.collector.column_context(**a)
                elif self.path=='/api/sector-news/settings/save' and {'sector_id','expected_revision','source_list_id','source_list_revision','profile_hash','queries'}<=set(a)<={'sector_id','expected_revision','source_list_id','source_list_revision','profile_hash','queries','method_ids'}:result={'settings':news_settings.save(a)}
                elif self.path=='/api/sector-news/source-list/save' and set(a)=={'id','name','sources','expected_revision'}:result={'source_list':news_settings.save_source_list(a)}
                elif self.path=='/api/sector-news/online/start' and {'sector_id','request_id'}<=set(a)<={'sector_id','request_id','settings_hash'}:result={'job':sector_online.start(**a)}
                elif self.path=='/api/sector-news/online/job' and set(a)=={'job_id'}:result={'job':sector_online.get(a['job_id'])}
                elif self.path=='/api/collection/add' and set(a)=={'source','expected_revision'}:result=registry.add(**a)
                elif self.path=='/api/collection/update' and set(a)=={'id','changes','expected_revision'}:result=registry.update(a['id'],a['changes'],a['expected_revision'])
                elif self.path=='/api/collection/remove' and set(a)=={'id','expected_revision'}:result=registry.remove(a['id'],a['expected_revision'])
                elif self.path=='/api/tracking/public-sources/history' and set(a)=={'id'}:result=public_sources.history(**a)
                elif self.path=='/api/news-materials/sync' and not a:result=news_materials.sync()
                elif self.path=='/api/news-materials/catalog' and set(a)<= {'sector_id'}:result=news_materials.catalog(**a)
                elif self.path=='/api/news-materials/status' and not a:result=news_materials.status()
                elif self.path=='/api/tracking/public-sources/document' and set(a)=={'id','run_id','doc_id'}:result=public_sources.document(**a)
                elif self.path=='/api/tracking/public-sources/collect' and set(a)=={'id','expected_revision','provider','parameter','request_id'}:result=public_sources.collect(**a)
                elif self.path=='/api/tracking/create' and set(a)=={'title','proposition','term_groups','cause','effect','symbols','reason'}:result=tracking.create(**a)
                elif self.path=='/api/tracking/update' and set(a)=={'id','changes','expected_revision'}:result=tracking.update(**a)
                elif self.path=='/api/tracking/scan' and set(a)=={'id','expected_revision'}:result=tracking.scan(**a)
                elif self.path=='/api/tracking/view' and set(a)<={'id','symbol'} and 'id' in a:result=tracking.view(**a)
                elif self.path=='/api/tracking/ai-labor/view' and set(a)=={'id'}:result=ai_labor_baseline.view(**a)
                elif self.path=='/api/tracking/ai-labor/metric-evidence/view' and set(a)=={'id'}:
                    ai_labor_baseline._watch(a['id'])
                    result={'watch_id':a['id'],**metric_evidence.public_view()}
                elif self.path=='/api/tracking/ai-labor/direction/view' and set(a)=={'id'}:result=ai_labor_direction.view(**a)
                elif self.path=='/api/tracking/ai-labor/direction/document' and set(a)=={'id','run_id','document_id'}:result=ai_labor_direction.document(**a)
                elif self.path=='/api/tracking/ai-labor/history/view' and set(a) in ({'id','symbol'},{'id','symbol','group'}):result=ai_labor_history.view(**a)
                elif self.path=='/api/tracking/ai-labor/history/document' and set(a) in ({'id','run_id','document_id'},{'id','run_id','document_id','group'}):result=ai_labor_history.document(**a)
                elif self.path=='/api/tracking/ai-labor/history/source-pools' and set(a)=={'id'}:result=source_pool_view(ai_labor_baseline,**a)
                elif self.path=='/api/tracking/ai-labor/direction/save' and set(a)=={'id','run_id','document_id','expected_revision','review'}:result=ai_labor_direction.save(**a)
                elif self.path=='/api/tracking/ai-labor/direction/release' and set(a)=={'id','run_id','expected_revision'}:result=ai_labor_direction.release(**a)
                elif self.path=='/api/tracking/ai-labor/document' and set(a)=={'id','document_id'}:result=ai_labor_baseline.document(**a)
                elif self.path=='/api/tracking/ai-labor/daily/start' and set(a)=={'id','target_date'}:result=ai_labor_baseline.start(**a)
                elif self.path=='/api/tracking/ai-labor/daily/job' and set(a)=={'id','job_id'}:result=ai_labor_baseline.job(**a)
                elif self.path=='/api/tracking/ai-labor/daily/review/view' and set(a)=={'id','run_id'}:result=ai_labor_baseline.daily_review.view(**a)
                elif self.path=='/api/tracking/ai-labor/daily/review/document' and set(a)=={'id','run_id','document_id'}:result=ai_labor_baseline.daily_review.document(**a)
                elif self.path=='/api/tracking/ai-labor/daily/review/save' and set(a)=={'id','run_id','document_id','review','expected_revision'}:result=ai_labor_baseline.daily_review.save(**a)
                elif self.path=='/api/tracking/ai-labor/daily/review/release' and set(a)=={'id','run_id','expected_revision'}:result=ai_labor_baseline.daily_review.release(**a)
                elif self.path=='/api/comparison/view' and 'id' in a and set(a)<={'id','scope','window'}:result=comparison.view(**a)
                elif self.path=='/api/comparison/review' and set(a)=={'id','evidence_id','expected_token','scope','window','label','perspective','quote','reason'}:result=comparison.review(**a)
                elif self.path=='/api/comparison/affect' and set(a)=={'id','evidence_id','expected_token','scope','window','status','references','reason'}:result=comparison.review_affect(**a)
                elif self.path=='/api/comparison/freeze' and {'id','expected_token'}<=set(a)<={'id','expected_token','scope','window'}:result=comparison.freeze(**a)
                elif self.path=='/api/comparison/snapshot' and set(a)=={'id','snapshot_id'}:result=comparison.snapshot(**a)
                elif self.path=='/api/comparison/document' and set(a)=={'id','snapshot_id','evidence_id'}:result=comparison.document(**a)
                elif self.path=='/api/comparison/compare' and set(a)=={'id','left_id','right_id'}:result=comparison.compare(**a)
                elif self.path=='/api/tracking/document' and set(a)<={'id','evidence_id','scan_id'} and {'id','evidence_id'}<=set(a):result=tracking.document(**a)
                elif self.path=='/api/tracking/review' and set(a)=={'id','scan_id','evidence_id','relation','reason'}:result=tracking.review(**a)
                elif self.path=='/api/etf/rules' and set(a)=={'rules','expected_revision'}:
                    result=monitor.set_rules(a['rules'],a['expected_revision'])
                elif self.path=='/api/etf/acknowledge' and set(a)=={'alert_id'}:result=monitor.acknowledge(a['alert_id'])
                elif self.path=='/api/etf/research' and set(a)<= {'symbol','narrative_id'} and 'symbol' in a:
                    result=etf_research.view(a['symbol'],a.get('narrative_id'))
                elif self.path=='/api/etf/forecast-replay/list' and not a:
                    result=forecast_operations.listing()
                    if result['snapshots']:
                        result['source_options']=[{'id':key,'title':title} for key,title in FORECAST_SOURCE_LABELS.items()]
                elif self.path=='/api/etf/forecast-replay/latest' and not a:
                    result=forecast_operations.latest()
                elif self.path=='/api/etf/forecast-replay/watches' and not a:
                    result={'items':[{k:w[k] for k in ('id','title')} for w in tracking.listing()['items'] if w['kind']=='topic']}
                elif self.path=='/api/etf/forecast-replay/import':
                    result={'snapshot':forecast_replay.import_snapshot(a)}
                elif self.path=='/api/etf/forecast-replay/export' and set(a)=={'id'}:
                    result=forecast_operations.export(**a)
                elif self.path=='/api/etf/forecast-replay/benchmark-template' and set(a)=={'id','asset','topic_id'}:
                    result=forecast_replay.benchmark_template(**a)
                elif self.path=='/api/etf/forecast-replay/prepare' and set(a)=={'id','asset','topic_id'}:
                    if not isinstance(a['asset'],str) or not re.fullmatch(r'\d{6}(?:\.(?:SH|SZ))?',a['asset']):
                        raise ValueError('请填写沪深 ETF 的六位代码')
                    candidates=etf_data.search(a['asset'])
                    if not candidates['count'] and paths is None:
                        etf_data.refresh_universe()
                        candidates=etf_data.search(a['asset'])
                    match=next((r for r in candidates['rows'] if a['asset'] in (r['code'],r['symbol'])),None)
                    if match is None:
                        raise ValueError('目录里没有这只沪深 ETF，请核对代码')
                    result=forecast_operations.prepare(a['id'],match['symbol'],a['topic_id'],match['name'])
                elif self.path=='/api/etf/forecast-replay/refresh-prices' and set(a)=={'id','topic_id'}:
                    result=forecast_operations.refresh_prices(**a)
                elif self.path=='/api/etf/forecast-replay/draft' and set(a)=={'id','watch_id'}:
                    result=forecast_replay.draft(a['id'],*tracking.forecast_candidates(a['watch_id']))
                elif (self.path=='/api/etf/forecast-replay/configure-sources' and
                      {'id','topic_id','sources','queries'}<=set(a)<={'id','topic_id','sources','queries','article_urls'}):
                    result=forecast_operations.configure_sources(**a)
                elif self.path=='/api/etf/forecast-replay/start-topic' and set(a)=={'id','watch_id'}:
                    watch=tracking.get_watch(a['watch_id'])
                    if watch.get('kind')!='topic':
                        raise ValueError('请选择在叙事跟踪中建立的主题')
                    result={'snapshot':forecast_operations.start_topic(a['id'],watch)}
                elif self.path=='/api/etf/forecast-replay/run' and {'id','topic_id'}<=set(a)<={'id','topic_id','scope','layout','offset','penalty','saved_prices'}:
                    use_saved=a.pop('saved_prices',False)
                    if type(use_saved) is not bool:
                        raise ValueError('请指定是否使用已保存的行情')
                    result=(forecast_operations if use_saved else forecast_replay).run(**a)
                elif self.path.startswith('/api/etf/forecast-operations/'):
                    action=self.path.rsplit('/',1)[1]
                    if action not in forecast_actions:
                        raise ValueError('未知的日期操作')
                    function,required,optional=forecast_actions[action]
                    if not (forecast_fields|required) <= set(a) <= (forecast_fields|required|optional):
                        raise ValueError('日期操作参数不完整')
                    result=function(**a)
                elif self.path=='/api/etf/analytics' and set(a)=={'symbol'}:result=etf_analytics.view(a['symbol'])
                elif self.path=='/api/etf/analytics/refresh' and set(a)=={'symbol'}:result=etf_analytics.refresh(a['symbol'])
                elif self.path=='/api/etf/literature' and not a:result=etf_research.literature()
                elif self.path=='/api/etf/link' and set(a)=={'symbol','narrative_id','reason','expected_catalogue_revision'}:
                    result=etf_research.add_link(**a)
                elif self.path=='/api/headlines/list' and not a:result=headlines.listing()
                elif self.path=='/api/headlines/detail' and set(a)<= {'kind','id','version_id'} and {'kind','id'}<=set(a):
                    result=headlines.detail(a['kind'],a['id'],a.get('version_id'))
                elif self.path=='/api/evidence/document' and set(a)=={'document_id'}:result=view.document(a['document_id'])
                elif self.path=='/api/evidence/provenance' and set(a)=={'document_id'}:result=view.provenance(a['document_id'])
                elif self.path=='/api/narrative/observations' and set(a)<= {'narrative_id','catalog_as_of'} and 'narrative_id' in a:
                    result=view.narrative_observations(a['narrative_id'],a.get('catalog_as_of'))
                elif self.path=='/api/market/context' and set(a)<= {'narrative_id'}:
                    result=view.market(a.get('narrative_id'))
                elif self.path=='/api/research/card' and set(a)=={'narrative_id'}:
                    result=latest_review(root,server.store,a['narrative_id'])
                elif self.path=='/api/subscriptions/wechat/preview' and ((set(a)=={'mode','url'} and a.get('mode')=='url') or (set(a)=={'mode','xml_base64'} and a.get('mode')=='file')):
                    result=wechat_import.preview(**a)
                elif self.path=='/api/subscriptions/wechat/confirm' and set(a)=={'preview_id','selections','tags','use_brief','use_narrative'}:
                    result=wechat_import.confirm(**a)
                elif self.path=='/api/subscriptions/werss/state' and not a:result=werss.state()
                elif self.path=='/api/subscriptions/werss/check' and not a:result=werss.check()
                elif self.path=='/api/subscriptions/werss/qr/start' and not a:result=werss.qr_start()
                elif self.path=='/api/subscriptions/werss/qr/status' and not a:result=werss.qr_status()
                elif self.path=='/api/subscriptions/werss/search' and set(a)=={'query','offset'}:
                    result=werss.search(**a)
                elif self.path=='/api/subscriptions/werss/subscribe' and set(a)=={'search_id','candidate_id','tags','use_brief','use_narrative'}:
                    result=werss.subscribe(**a)
                elif self.path=='/api/subscriptions/werss/read' and set(a)=={'source_id'}:
                    result=werss.read(**a)
                elif self.path=='/api/subscriptions/add' and set(a)=={'name','kind','url','tags'}:
                    result=subscriptions.add(a['name'],a['kind'],a['url'] or None,a['tags'])
                elif self.path=='/api/subscriptions/source' and set(a)=={'source_id'}:
                    result=subscription_browser.source(a['source_id'])
                elif self.path=='/api/subscriptions/playback' and set(a)=={'item_id','version_id'}:
                    result=subscription_browser.playback(a['item_id'],a['version_id'])
                elif self.path=='/api/subscriptions/pause' and set(a)=={'source_id','paused'}:
                    result=subscriptions.pause(a['source_id'],a['paused'])
                elif self.path=='/api/subscriptions/auto-status' and not a:
                    result=subscription_autocheck.state()
                elif self.path=='/api/subscriptions/auto-check' and set(a)=={'source_id'}:
                    result=subscription_autocheck.check(a['source_id'])
                elif self.path=='/api/subscriptions/refresh' and set(a)=={'source_id'}:
                    result=subscription_autocheck.manual(a['source_id'])
                elif self.path=='/api/subscriptions/import' and set(a)=={'source_id','xml'}:
                    if not isinstance(a['xml'],str):raise ValueError('XML text required')
                    result=subscriptions.ingest(a['source_id'],a['xml'].encode('utf8'))
                elif self.path=='/api/brief' and set(a)=={'cadence'}:
                    d=subscriptions.digest(a['cadence']);result={**d,'download_text':brief_text(d)}
                elif self.path=='/api/chat/associations' and set(a)=={'selection','use_knowledge'}:
                    result=reader_associations(a['selection'],a['use_knowledge'],source_resolver(view,headlines,tracking),knowledge,sector_news)
                elif self.path=='/api/chat/context' and set(a)<= {'selection','action','use_knowledge','expected_knowledge_revision','study_id','reading_selection'} and 'selection' in a:
                    kb_snapshot=freeze_knowledge(a,a['selection'])
                    result=freeze_chat_context(root,server.store,a['selection'],a.get('action','research'),knowledge_snapshot=kb_snapshot,study_snapshot=freeze_study(a,a['selection']),reader_snapshot=freeze_reading(a))
                elif self.path=='/api/chat/job' and set(a)=={'job_id'}:
                    with chat_job_lock:
                        job=chat_jobs[a['job_id']]
                        result={k:v for k,v in job.items() if k not in {'history','question'}}
                        result['scope_changed_since_request']=(server.store.summary()['revision']!=job['revision'] or server.store.scope['dataset_id']!=job['dataset_id'])
                        result['knowledge_changed_since_request']=bool(job.get('knowledge_enabled') and knowledge.state()['revision']!=job.get('knowledge_revision'))
                elif self.path=='/api/chat/run' and set(a)<= {'selection','action','question','parent_job_id','expected_revision','expected_dataset_id','use_knowledge','expected_knowledge_revision','study_id','reading_selection'}:
                    current=server.store.summary()
                    if a.get('expected_revision')!=current['revision'] or a.get('expected_dataset_id')!=current['scope']['dataset_id']:
                        raise ValueError('资料范围变化，请刷新后重新发送')
                    question=a.get('question')
                    if not isinstance(question,str) or not 1<=len(question.strip())<=1000:raise ValueError('请输入不超过1000字的问题')
                    kb_snapshot=freeze_knowledge(a,a.get('selection'))
                    reader_snapshot=freeze_reading(a)
                    context=freeze_chat_context(root,server.store,a.get('selection'),a.get('action','research'),knowledge_snapshot=kb_snapshot,study_snapshot=freeze_study(a,a.get('selection')),reader_snapshot=reader_snapshot)
                    history=[]
                    if a.get('parent_job_id'):
                        with chat_job_lock:parent=chat_jobs[a['parent_job_id']]
                        if parent['status']!='completed' or parent['context_key']!=context['context_key']:
                            raise ValueError('上轮对话对象或版本不同，请开启新话题')
                        history=(parent['history']+[{'question':parent['question'],'answer':parent['answer']['answer_chinese']}])[-3:]
                    if not server.research_lock.acquire(blocking=False):raise ValueError('另一个Harness任务尚未结束')
                    jid='chat-job-'+uuid.uuid4().hex[:16]
                    study_id=a.get('study_id')
                    if study_id:
                        try:studies.bind_job(study_id,'ask',jid,runtime_pid=os.getpid())
                        except Exception:server.research_lock.release();raise
                    common={'context_key':context['context_key'],'revision':current['revision'],'dataset_id':current['scope']['dataset_id'],'question':question,'history':history,
                        'knowledge_enabled':kb_snapshot['enabled'],'knowledge_revision':kb_snapshot['revision'] if kb_snapshot['enabled'] else None,
                        'knowledge_snapshot_id':kb_snapshot['snapshot_id'] if kb_snapshot['enabled'] else None}
                    with chat_job_lock:chat_jobs[jid]={'status':'running',**common}
                    def work_chat():
                        try:
                            from harness.run_chat import run
                            out,report,answer=run(context,corpus,scope,index,question,history,knowledge_snapshot=kb_snapshot,
                                **({'reader_snapshot':reader_snapshot} if reader_snapshot is not None else {}))
                            if study_id:
                                if 'error' in report or answer is None:studies.finish_job(study_id,'ask',jid,out.name,'failed',report.get('error',{}).get('type') or 'ValueError')
                                else:
                                    receipts=[json.loads(line) for line in (out/'tool_receipts.jsonl').read_text(encoding='utf8').splitlines()]
                                    studies.record_answer(study_id,jid,answer,receipts,context,question)
                                    studies.finish_job(study_id,'ask',jid,out.name,'succeeded')
                            with chat_job_lock:chat_jobs[jid]={'status':'failed' if 'error' in report else 'completed',
                                **common,'answer':answer,'run_id':out.name,'error_type':report.get('error',{}).get('type'),
                                'error':report.get('error',{}).get('message') if 'error' in report else None}
                        except Exception as e:
                            if study_id:
                                previous=studies.view(study_id)['jobs']['ask']
                                if previous and previous['job_id']==jid and previous['status']=='running':
                                    studies.finish_job(study_id,'ask',jid,None,'failed',type(e).__name__)
                            with chat_job_lock:chat_jobs[jid]={'status':'failed',**common,'error_type':type(e).__name__}
                        finally:server.research_lock.release()
                    threading.Thread(target=work_chat,daemon=True).start()
                    result={'status':'running','job_id':jid,'chat_context_id':context['chat_context_id']}
                elif self.path=='/api/subscriptions/brief-preview' and set(a)<= {'cadence','item_ids'}:
                    result=personal.preview(a.get('cadence','daily'),a.get('item_ids'))
                elif self.path=='/api/subscriptions/brief-document' and set(a)=={'snapshot_id','item_id','version_id'}:
                    result=personal.document(a['snapshot_id'],a['item_id'],a['version_id'])
                elif self.path=='/api/subscriptions/brief-result' and set(a)=={'snapshot_id'}:
                    result=latest_personal_result(subscriptions,a['snapshot_id'])
                elif self.path=='/api/subscriptions/brief-latest' and set(a)=={'cadence'}:
                    result=latest_saved_brief(subscriptions,a['cadence'])
                elif self.path=='/api/subscriptions/brief-job' and set(a)=={'job_id'}:
                    with personal_job_lock:result=dict(personal_jobs[a['job_id']])
                elif self.path=='/api/subscriptions/brief-run' and set(a)<= {'snapshot_id','question'} and 'snapshot_id' in a:
                    snapshot=personal.read(a['snapshot_id']);preview=personal.view(snapshot)
                    if not preview['can_generate']:raise ValueError('请先选中本期有文字、且不超过10万字符的资料')
                    question=a.get('question')
                    if question is not None and (not isinstance(question,str) or len(question)>1000):raise ValueError('研究关切过长')
                    if not server.research_lock.acquire(blocking=False):raise ValueError('另一个Harness任务尚未完成')
                    jid='personal-job-'+uuid.uuid4().hex[:16]
                    with personal_job_lock:personal_jobs[jid]={'status':'running','snapshot_id':snapshot['snapshot_id']}
                    def work_personal():
                        try:
                            from harness.run_subscription import run
                            out,report,answer=run(subscriptions,snapshot['snapshot_id'],question=question)
                            with personal_job_lock:
                                personal_jobs[jid]={'status':'failed' if 'error' in report else 'completed',
                                    'snapshot_id':snapshot['snapshot_id'],'run_id':out.name,'answer':answer,
                                    'download_text':personal_brief_text(answer) if answer else None,
                                    'error_type':report.get('error',{}).get('type')}
                        except Exception as exc:
                            with personal_job_lock:personal_jobs[jid]={'status':'failed','snapshot_id':snapshot['snapshot_id'],'error_type':type(exc).__name__}
                        finally:server.research_lock.release()
                    threading.Thread(target=work_personal,daemon=True).start()
                    result={'job_id':jid,'status':'running','snapshot_id':snapshot['snapshot_id']}
                else:raise ValueError('Unknown operation or fields')
                self.send(result)
            except AILaborRuntimeError as exc:
                self.send({'error':str(exc),'error_type':'CollectionRuntimeUnavailable','network_requests':0,'daily_slot_reserved':False},400)
            except ValueError as exc:
                if self.path.startswith(('/api/etf/forecast-replay/','/api/etf/forecast-operations/','/api/etf/forecast-columns/','/api/sector-news/columns/')):
                    self.send({'error':str(exc)[:500]},400);return
                if self.path=='/api/sector-news/online/start' and getattr(exc,'code',None) in {'news_setup_required','news_setup_changed'}:
                    self.send({'error':str(exc)[:500],'code':exc.code,'task_started':False},409);return
                if self.path in {'/api/subscriptions/wechat/preview','/api/subscriptions/wechat/confirm','/api/sector-news/settings/save','/api/sector-news/source-list/save','/api/sector-news/online/start'} or self.path.startswith('/api/subscriptions/werss/') or self.path.startswith('/api/tracking/ai-labor/direction/') or self.path.startswith('/api/tracking/ai-labor/history/') or self.path.startswith('/api/comparison/'):
                    # Importer messages are locally authored; remote read/parse
                    # exceptions are sanitized inside the importer.
                    self.send({'error':str(exc)[:500]},400)
                else:self.send({'error':'此操作未完成，请检查输入或来源读取状态。'},400)
            except Exception:self.send({'error':'此操作未完成，请检查输入或来源读取状态。'},400)

    server.RequestHandlerClass=Handler;server.product_view=view;server.subscriptions=subscriptions;server.subscription_autocheck=subscription_autocheck;server.subscription_browser=subscription_browser;server.etf_monitor=monitor;server.etf_data=etf_data;server.etf_research=etf_research;server.etf_analytics=etf_analytics;server.collection_registry=registry;server.etf_onboarding=onboarding;server.narrative_tracking=tracking;server.narrative_notes=notes;server.note_jobs=note_jobs;server.knowledge_base=knowledge;server.narrative_studies=studies;server.ai_labor_baseline=ai_labor_baseline;server.agent_actions=agent_actions
    server.sector_news_plan=sector_plan;server.sector_news=sector_news;server.sector_news_brief=sector_brief;server.sector_news_online=sector_online
    server.narrative_comparison=comparison
    server.public_sources=public_sources
    server.etf_news_profiles=news_profiles
    server.sector_news_settings=news_settings
    server.news_materials=news_materials
    server.sector_news_columns=columns
    server.forecast_replay=forecast_replay
    server.forecast_operations=forecast_operations
    server.social_collection_jobs=social_jobs
    if paths is None and startup_jobs:
        for watched in monitor.state()['watchlist']:
            try:news_profiles.start(watched['symbol'])
            except (OSError,ValueError,KeyError):pass
    return server


def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8773);p.add_argument('--no-startup-jobs',action='store_true');a=p.parse_args()
    server=create_radar(port=a.port,startup_jobs=not a.no_startup_jobs)
    print(json.dumps({'url':f'http://127.0.0.1:{server.server_port}','mode':'local_user_research_workbench'},ensure_ascii=False),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=='__main__':main()
