"""Explicit, durable online-news requests, independent of Codex and schedulers."""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json,os,re,sqlite3,threading
from pathlib import Path
from uuid import uuid4
from backend.collection.store import process_identity

CN=timezone(timedelta(hours=8))
TERMINAL={'completed','failed','needs_configuration','interrupted'}
STAGES={'queued','collecting','starting','searching','reading','summarizing','publishing','completed','failed','needs_configuration','interrupted'}
_ACTIVE=set();_GUARD=threading.RLock()
def pack(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(value):return sha256(value.encode('utf8')).hexdigest()
def now():return datetime.now(CN).isoformat()
def valid_sector(value):
    if not isinstance(value,str)or not(value=='semiconductor'or re.fullmatch(r'etf-\d{6}-(?:sz|sh)',value)):
        raise ValueError('请指定已加入自选的ETF资讯范围')
    return value

def online_configuration(root):
    """Local presence check only; never sends an API request or exposes a key."""
    path=Path(root)/'harness/.env.local';missing=[];values={}
    if path.is_file():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip()or line.lstrip().startswith('#')or '='not in line:continue
            key,value=line.split('=',1);values[key.strip()]=value.strip().strip('\"\'')
    if not values.get('DEEPSEEK_API_KEY'):missing.append('DEEPSEEK_API_KEY')
    if values.get('DEEPSEEK_BASE_URL')!='https://api.deepseek.com':missing.append('DEEPSEEK_BASE_URL=https://api.deepseek.com')
    if values.get('DEEPSEEK_WEB_ENABLED','true').lower()not in {'true','1','yes'}:missing.append('DEEPSEEK_WEB_ENABLED=true')
    return {'configured':not missing,'missing':missing,'provider':'deepseek-official-search-fetch',
      'label':'DeepSeek官方搜索与网页读取','model':values.get('DEEPSEEK_MODEL')if values.get('DEEPSEEK_MODEL')in {'deepseek-flash','deepseek-v4-pro'}else 'deepseek-flash',
      'env_path':str(path.resolve()),'scope':{'sector_ids':['semiconductor'],'etf_tickers':['159995.SZ']}}

def build_sector_scope(root,sector_id,analytics,collector,briefs,clock=None,profiles=None):
    valid_sector(sector_id);at=(clock or now)();today=datetime.fromisoformat(at).astimezone(CN).date()
    before=(today+timedelta(days=1)).isoformat();after=(today-timedelta(days=1)).isoformat()
    tail=f' after:{after} before:{before} lang:zh'
    if profiles is not None:
        from backend.product.etf_news_profiles import frozen_news_profile
        profile=profiles.get(sector_id)
        if profile.get('status')not in {'ready','partial','needs_confirmation'}:
            raise ValueError('这只ETF的基础资料正在准备或尚未取得，请先完成资料识别后生成日报。')
        frozen=frozen_news_profile(profile);seeds=[]
        for index,seed in enumerate(profile.get('query_seeds',[])[:30]):
            if not isinstance(seed,dict)or not isinstance(seed.get('query'),str)or not seed['query'].strip():continue
            identifier=seed.get('id')or f'query-profile-{index:02d}'
            if not re.fullmatch(r'query-[a-zA-Z0-9_-]{1,40}',identifier):raise ValueError('ETF采集查询身份不合法')
            seeds.append({**seed,'id':identifier,'query':seed['query'].strip()[:128-len(tail)]+tail})
        if not seeds:raise ValueError('这只ETF尚未形成可用的检索范围')
        existing=briefs.latest(sector_id,today.isoformat())
        return {'sector_id':sector_id,'day':today.isoformat(),'etf_tickers':frozen['etf_tickers'],
          'theme_terms':frozen['theme_terms'],'news_profile':frozen,'query_seeds':seeds,
          'carry_forward_run_ids':[existing['run_id']]if existing else [],
          'existing_brief':{'brief_id':existing['brief_id'],'hash':existing['hash']}if existing else None,
          'holdings_basis':profile.get('holdings_basis',{}),'scope_as_of':at,'research_denominator_eligible':False}
    if sector_id!='semiconductor':raise ValueError('这只ETF尚未完成采集范围识别')
    seeds=[]
    for key,query,kind,reason in [
      ('sector','半导体 芯片','sector','板块当日资讯'),
      ('policy-domestic','半导体 政策 site:gov.cn','policy','国内官方政策及应用需求'),
      ('policy-trade','芯片 出口管制 site:mofcom.gov.cn','policy','贸易与出口政策原文'),
      ('equipment','半导体设备 订单 产能','industry','设备与供给变化'),
      ('packaging','先进封装 半导体材料','industry','材料与封装产业链'),
      ('manufacturing','晶圆制造 存储芯片','industry','晶圆制造与存储产业动态')]:
        seeds.append({'id':'query-'+key,'query':query+tail,'reason':reason,'source_kind':kind})
    holdings=analytics.view('159995.SZ').get('holdings',{})
    basis={key:holdings.get(key)for key in ['status','report_period_end','published_at','available_at','source_url','source_sha256']}
    basis['current_daily_portfolio']=False
    if holdings.get('status')=='official_disclosure'and re.fullmatch(r'[a-f0-9]{64}',holdings.get('source_sha256')or ''):
        for row in holdings.get('rows',[])[:10]:
            name=row.get('name');code=row.get('code')
            if not isinstance(name,str)or not name.strip()or not isinstance(code,str)or not re.fullmatch(r'\d{6}',code):continue
            seeds.append({'id':'query-holding-'+code,'query':name+tail,'source_kind':'verified_holding',
              'reason':'已披露中报持仓公司资讯，不代表当前实时持仓',
              'holding_evidence':{'company_name':name,'report_period':holdings['report_period_end'],
                'available_at':holdings['available_at'],'source_sha256':holdings['source_sha256']}})
    existing=briefs.latest(sector_id,today.isoformat());carry=[];prior=None
    if existing:
        carry=[existing['run_id']];prior={'brief_id':existing['brief_id'],'hash':existing['hash'],'run_id':existing['run_id']}
    return {'sector_id':sector_id,'day':today.isoformat(),'etf_tickers':['159995.SZ'],
      'theme_terms':['半导体','芯片','集成电路'],'query_seeds':seeds,'carry_forward_run_ids':carry,
      'holdings_basis':basis,'existing_brief':({'brief_id':prior['brief_id'],'hash':prior['hash']}if prior else None),
      'scope_as_of':at,'research_denominator_eligible':False}

class SectorNewsOnlineJobs:
    def __init__(self,root,collector,briefs,scope_factory,*,path=None,runner=None,configuration=None,checker=None,profiles=None,settings=None,channels=None):
        self.root=Path(root).resolve();self.collector=collector;self.briefs=briefs;self.scope_factory=scope_factory
        self.path=Path(path)if path else self.root/'.private-social/sector-news/online-jobs.sqlite'
        self.private=self.path.parent/'online-jobs';self.path.parent.mkdir(parents=True,exist_ok=True)
        self.runner=runner;self.configuration=configuration or(lambda:online_configuration(self.root));self.checker=checker or process_identity
        self.profiles=profiles;self.settings=settings;self.channels=channels
        self.owner='news-owner-'+uuid4().hex;self.identity=self.checker(os.getpid())
        with self.db()as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS online_jobs(job_id TEXT PRIMARY KEY,sector_id TEXT NOT NULL,scope_json TEXT NOT NULL,scope_hash TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS online_requests(request_id TEXT PRIMARY KEY,sector_id TEXT NOT NULL,job_id TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS online_events(id INTEGER PRIMARY KEY,job_id TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL);''')
            for table in ['online_jobs','online_requests','online_events']:
                for operation in ['UPDATE','DELETE']:
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable online news receipt'); END")
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=15);db.row_factory=sqlite3.Row
        try:db.execute('BEGIN IMMEDIATE');yield db;db.commit()
        except Exception:db.rollback();raise
        finally:db.close()
    def key(self,job_id):return(str(self.path.resolve()),job_id)
    def _read(self,db,job_id):
        row=db.execute('SELECT * FROM online_jobs WHERE job_id=?',(job_id,)).fetchone()
        if not row or digest(row['scope_json'])!=row['scope_hash']:raise ValueError('日报任务或冻结板块范围不可核对')
        previous=None;value=None
        for event in db.execute('SELECT * FROM online_events WHERE job_id=? ORDER BY id',(job_id,)):
            if digest(event['payload'])!=event['payload_hash']:raise ValueError('日报任务回执校验失败')
            value=json.loads(event['payload'])
            if value.get('previous_hash')!=previous or value.get('job_id')!=job_id or value.get('scope_hash')!=row['scope_hash']:raise ValueError('日报任务历史或范围不一致')
            previous=event['payload_hash']
        if value is None:raise ValueError('日报任务状态缺失')
        return value
    def _append(self,db,value):
        prior=db.execute('SELECT payload_hash FROM online_events WHERE job_id=? ORDER BY id DESC LIMIT 1',(value['job_id'],)).fetchone()
        value={**value,'previous_hash':prior[0]if prior else None,'updated_at':now()};raw=pack(value)
        db.execute('INSERT INTO online_events(job_id,payload,payload_hash)VALUES(?,?,?)',(value['job_id'],raw,digest(raw)))
        return value
    @staticmethod
    def public(value):
        return {k:value.get(k)for k in ['job_id','sector_id','etf_symbol','profile_label','status','stage','message','created_at','updated_at','run_id','brief_id','missing','error_code','coverage','no_new_material','collection_run_id','channel_collection']if k in value}
    def _dead(self,recorded):
        if not isinstance(recorded,dict)or type(recorded.get('pid'))is not int:return False
        current=self.checker(recorded['pid'])
        return current.get('state')in {'absent','terminal'}or(current.get('state')=='live'and recorded.get('born')is not None and current.get('born')is not None and current['born']!=recorded['born'])
    @staticmethod
    def _source_idle(value):
        # Old completed receipts predate this separate field. Their True flag
        # was the runner's combined child-reaped AND source-idle proof. A
        # False/unknown old flag must never be upgraded by child death alone.
        if value.get('channel_runtime_reaped') is False:return False
        return value.get('source_tools_idle')is True or('source_tools_idle'not in value and value.get('runtime_process_reaped')is True)
    def _recover(self,db,value):
        if self.key(value['job_id'])in _ACTIVE:return value
        owner_dead=self._dead(value.get('owner_identity'))
        channel_idle=value.get('channel_runtime_reaped',True)is True or self._dead(value.get('channel_runtime_identity'))
        if channel_idle and value.get('channel_runtime_reaped')is False:
            value={**value,'channel_runtime_reaped':True}
        channels_only_finished=(value.get('model_runner_started')is False and bool(value.get('channel_runtime_identity'))
            and not value.get('runtime_identity') and value['status']in TERMINAL)
        source_idle=(self._source_idle(value)or owner_dead or channels_only_finished)and channel_idle
        model_not_started=value.get('model_runner_started')is False and not value.get('runtime_identity')
        child_dead=value.get('runtime_process_reaped')is True or self._dead(value.get('runtime_identity')) or(model_not_started and channel_idle)
        if value['status']in TERMINAL:
            if child_dead and source_idle and(value.get('runtime_process_reaped')is not True or not self._source_idle(value)):
                return self._append(db,{**value,'runtime_process_reaped':True,'source_tools_idle':True})
            return value
        if not owner_dead:return value
        return self._append(db,{**value,'status':'interrupted','stage':'interrupted','runtime_process_reaped':child_dead and source_idle,
          'source_tools_idle':source_idle,'error_code':'coordinator_interrupted',
          'message':'上次日报任务已中断，已保存已有材料；未自动再次搜索或调用模型。'if child_dead and source_idle else '上次日报任务状态待核对，尚不能确认模型进程或来源请求已结束；未重复执行。'})
    def get(self,job_id):
        if not isinstance(job_id,str)or not re.fullmatch(r'news-job-[a-f0-9]{32}',job_id):raise ValueError('日报任务身份不合法')
        with _GUARD,self.db()as db:return self.public(self._recover(db,self._read(db,job_id)))
    def channel_materials(self,job_id):
        job=self.get(job_id)
        receipt=job.get('channel_collection') or {}
        if receipt.get('available') is not True or not re.fullmatch(r'[a-f0-9]{64}',receipt.get('sha256') or ''):
            raise ValueError('本次尚无可读取的多路采集记录')
        path=self.private/job_id/'channel-collection.json'
        raw=path.read_text(encoding='utf8')
        if len(raw.encode('utf8'))>4_000_000 or digest(raw)!=receipt['sha256']:
            raise ValueError('多路采集记录校验失败，未展示材料')
        value=json.loads(raw)
        with self.db()as db:
            saved=db.execute('SELECT scope_json,scope_hash FROM online_jobs WHERE job_id=?',(job_id,)).fetchone()
        if not saved or digest(saved['scope_json'])!=saved['scope_hash']:raise ValueError('补充材料冻结范围不可核对')
        scope=json.loads(saved['scope_json'])
        expected=(scope.get('collection_settings')or{}).get('channels')or{}
        if (value.get('sector_id')!=job['sector_id'] or value.get('day')!=scope.get('day')
            or value.get('day')!=receipt.get('day') or value.get('etf_tickers')!=scope.get('etf_tickers')
            or value.get('configuration_hash')!=expected.get('sha256') or not isinstance(value.get('materials'),list)):
            raise ValueError('多路材料与本次ETF不一致')
        for row in value['materials']:
            if not isinstance(row.get('body'),str) or digest(row['body'])!=row.get('body_hash'):
                raise ValueError('补充材料正文校验失败')
        return value
    def status(self,sector_id='semiconductor'):
        valid_sector(sector_id);config=self.configuration()
        if self.profiles is not None:
            try:
                profile=self.profiles.get(sector_id)
                config={**config,'scope':{'sector_ids':[sector_id],'etf_tickers':profile['etf_tickers']},
                  'profile_status':profile['status'],'profile_label':profile['label'],'etf_symbol':profile['etf_tickers'][0],
                  'missing_basis':profile.get('gaps',[])}
            except (ValueError,KeyError):
                config={**config,'scope':{'sector_ids':[sector_id],'etf_tickers':[]},'profile_status':'unavailable',
                  'missing_basis':['该ETF不在当前自选列表中或其基础资料尚不可读']}
        with _GUARD,self.db()as db:
            row=db.execute('SELECT job_id FROM online_jobs WHERE sector_id=? ORDER BY rowid DESC LIMIT 1',(sector_id,)).fetchone()
            latest=self.public(self._recover(db,self._read(db,row[0])))if row else None
        if self.settings is not None:
            setup=self.settings.view(sector_id)
            summary={k:setup[k]for k in ('configured','needs_confirmation','revision','settings_hash','source_list_id','source_list_revision','preview','gaps')}
            config={**config,'news_setup':summary}
        return {**config,'latest_job':latest}
    def start(self,sector_id,request_id,settings_hash=None):
        valid_sector(sector_id)
        if not isinstance(request_id,str)or not re.fullmatch(r'[A-Za-z0-9_-]{12,96}',request_id):raise ValueError('日报请求身份不合法')
        with _GUARD,self.db()as db:
            prior=db.execute('SELECT * FROM online_requests WHERE request_id=?',(request_id,)).fetchone()
            if prior:
                if prior['sector_id']!=sector_id:raise ValueError('同一请求不能更换板块')
                return self.public(self._recover(db,self._read(db,prior['job_id'])))
            for row in db.execute('SELECT job_id FROM online_jobs ORDER BY rowid DESC'):
                value=self._recover(db,self._read(db,row[0]))
                if value['status']not in TERMINAL or value.get('runtime_process_reaped')is not True or not self._source_idle(value):
                    if value['sector_id']!=sector_id:
                        raise ValueError('另一只ETF的资讯任务尚未结束，请完成后再生成这只ETF的日报。')
                    db.execute('INSERT INTO online_requests VALUES(?,?,?)',(request_id,sector_id,value['job_id']))
                    return self.public(value)
            config=self.configuration();scope=self.scope_factory(sector_id)
            if self.settings is not None:scope=self.settings.apply(scope,expected_hash=settings_hash)
            raw=pack(scope)
            if scope.get('sector_id')!=sector_id:raise ValueError('冻结日报范围与板块不一致')
            job_id='news-job-'+uuid4().hex;at=now();configured=config.get('configured')is True
            value={'job_id':job_id,'sector_id':sector_id,'scope_hash':digest(raw),'status':'queued'if configured else 'needs_configuration',
              'stage':'queued'if configured else 'needs_configuration','message':'已提交日报任务，正在准备搜索范围。'if configured else '请先补齐DeepSeek搜索配置。',
              'missing':config.get('missing',[]),'created_at':at,'owner':self.owner,'owner_identity':self.identity,
              'runtime_identity':None,'runtime_process_reaped':True,'source_tools_idle':True,'model_runner_started':False,'run_id':None,'brief_id':None}
            if scope.get('etf_tickers'):
                value.update(etf_symbol=scope['etf_tickers'][0],profile_label=(scope.get('news_profile')or{}).get('label')or scope['etf_tickers'][0])
            db.execute('INSERT INTO online_jobs VALUES(?,?,?,?)',(job_id,sector_id,raw,digest(raw)))
            db.execute('INSERT INTO online_requests VALUES(?,?,?)',(request_id,sector_id,job_id));value=self._append(db,value)
            if configured:_ACTIVE.add(self.key(job_id))
        if configured:
            try:threading.Thread(target=self._work,args=(job_id,scope),daemon=True,name='online-news-'+job_id[-8:]).start()
            except Exception:
                with _GUARD,self.db()as db:
                    value=self._append(db,{**value,'status':'failed','stage':'failed','error_code':'dispatch_failed','message':'日报任务未启动，请保留已有资讯后再试。'})
                _ACTIVE.discard(self.key(job_id))
        return self.public(value)
    def _progress(self,job_id,event):
        if not isinstance(event,dict):raise ValueError('日报进度需要明确回执')
        stage=event.get('stage','starting')
        if stage not in STAGES:stage='starting'
        labels={'starting':'正在启动DeepSeek日报助手。','searching':'正在搜索政策、产业链及持仓公司资讯。','reading':'正在读取网页原文并核对日期。','summarizing':'正在归并重复事件并整理日报。','publishing':'正在保存可追溯的日报。'}
        with _GUARD,self.db()as db:
            value=self._read(db,job_id)
            if value['status']in TERMINAL:return
            value.update(status='running',stage=stage,message=labels.get(stage,'日报任务进行中。'))
            runtime=event.get('runtime_identity')or event.get('process_identity')
            if type(event.get('runtime_pid'))is int:
                runtime=runtime if isinstance(runtime,dict)else self.checker(event['runtime_pid'])
                if runtime.get('pid')!=event['runtime_pid']:raise ValueError('日报模型进程身份不一致')
                value.update(runtime_identity=runtime,runtime_process_reaped=False)
            self._append(db,value)
    def _channel_progress(self,job_id,event):
        if not isinstance(event,dict)or event.get('type')!='channel_runtime':raise ValueError('补充采集进程回执缺失')
        identity=event.get('identity')
        if not isinstance(identity,dict)or type(identity.get('pid'))is not int or type(event.get('reaped'))is not bool:
            raise ValueError('补充采集进程身份不合法')
        with _GUARD,self.db()as db:
            value=self._read(db,job_id)
            prior=value.get('channel_runtime_identity')or{}
            if not event['reaped'] and prior and value.get('channel_runtime_reaped')is False:
                raise ValueError('上一补充采集进程尚未确认结束，不启动后续采集')
            if event['reaped'] and (prior.get('pid')!=identity['pid']or prior.get('born')!=identity.get('born')):
                raise ValueError('补充采集进程结束回执身份不一致')
            self._append(db,{**value,'channel_runtime_identity':identity,'channel_runtime_reaped':event['reaped'],
                'source_tools_idle':False})
    def _work(self,job_id,scope):
        from backend.product.news_materials import sync_saved
        runner_started=False;result=None
        try:
            directory=self.private/job_id;directory.mkdir(parents=True,exist_ok=True)
            (directory/'scope.json').write_text(pack(scope),encoding='utf8')
            with _GUARD,self.db()as db:
                value=self._read(db,job_id);self._append(db,{**value,'status':'running','stage':'starting','runtime_process_reaped':False,'source_tools_idle':False,'message':'正在启动DeepSeek日报助手。'})
            frozen_channels=(scope.get('collection_settings') or {}).get('channels')
            if self.channels is not None and frozen_channels is not None:
                with _GUARD,self.db()as db:
                    value=self._read(db,job_id);self._append(db,{**value,'stage':'collecting','message':'正在按确认的清单读取证券资料、社交讨论与订阅材料。'})
                collection=self.channels.collect(scope,frozen_channels,directory/'channels',callbacks=lambda event:self._channel_progress(job_id,event))
                if collection.get('source_tools_idle')is not True:
                    raise ValueError('补充采集尚未确认全部结束')
                with _GUARD,self.db()as db:
                    if self._read(db,job_id).get('channel_runtime_reaped')is False:
                        raise ValueError('补充采集子进程尚未确认结束')
                raw_collection=pack(collection)
                if len(raw_collection.encode('utf8'))>4_000_000:raise ValueError('补充采集记录过大')
                path=directory/'channel-collection.json'
                with path.open('x',encoding='utf8') as handle:handle.write(raw_collection)
                summary={'available':True,'sha256':digest(raw_collection),'day':collection['day'],
                    'etf_tickers':collection.get('etf_tickers'), 'configuration_hash':collection.get('configuration_hash'),
                    'methods':collection.get('methods',[]),'counts':collection.get('counts',{}),
                    'research_denominator_eligible':False,'model_calls':0}
                with _GUARD,self.db()as db:
                    value=self._read(db,job_id);self._append(db,{**value,'channel_collection':summary,'stage':'starting',
                        'message':'补充采集记录已保存，正在生成已核资讯日报。'})
                sync_saved(self.collector)
            runner=self.runner
            if runner is None:
                from harness.run_sector_news import run_sector_news
                runner=run_sector_news
            runner_started=True
            with _GUARD,self.db()as db:
                value=self._read(db,job_id);self._append(db,{**value,'model_runner_started':True})
            result=runner(self.root,scope,output_dir=directory,collector=self.collector,callbacks=lambda event:self._progress(job_id,event))
            if not isinstance(result,dict):raise ValueError('日报执行结果缺失')
            state=result.get('status');no_new=state in {'no_new_material','no_new_eligible_material'}
            ok=bool(state=='completed'and result.get('run_id')and result.get('brief_id'))
            result_run=result.get('run_id')
            if no_new and result.get('brief_id'):
                retained=self.briefs.get(result['brief_id']);result_run=retained['run_id']
                if retained['sector_id']!=scope['sector_id']or retained['day']!=scope['day']:raise ValueError('保留日报与本次日期或板块不一致')
                if 'etf_tickers'in retained and retained['etf_tickers']!=scope['etf_tickers']:raise ValueError('保留日报ETF与本次自选范围不一致')
            if ok:
                brief=self.briefs.get(result['brief_id'])
                if brief['run_id']!=result['run_id']or brief['sector_id']!=scope['sector_id']or brief['day']!=scope['day']:raise ValueError('日报结果与本次范围不一致')
                if 'etf_tickers'in brief and brief['etf_tickers']!=scope['etf_tickers']:raise ValueError('日报ETF与本次自选范围不一致')
            with _GUARD,self.db()as db:
                value=self._read(db,job_id);self._append(db,{**value,'status':'completed'if ok or no_new else 'needs_configuration'if state=='needs_configuration'else 'failed',
                  'stage':'completed'if ok or no_new else 'failed','runtime_process_reaped':result.get('runtime_process_reaped')is True and result.get('source_tools_idle')is True,
                  'source_tools_idle':result.get('source_tools_idle')is True,
                  'run_id':result_run,'brief_id':result.get('brief_id')if ok or no_new else None,'collection_run_id':result.get('run_id'),
                  'coverage':result.get('coverage',{}),'no_new_material':no_new,
                  'message':('本次未发现新增可用材料，原日报已保留。'if result.get('brief_id')else '本次没有可发布的当日材料，尚未生成日报；候选与缺失记录已保存。')if no_new else '日报已生成，原文与发布时间可在资讯中查看。'if ok else '本次未生成可发布日报，已有资讯保留。请查看缺失或失败说明。',
                  'error_code':None if ok or no_new else (result.get('error_code')or 'online_news_not_ready')})
        except Exception:
            with _GUARD,self.db()as db:
                recorded=self._read(db,job_id)
            channel_idle=recorded.get('channel_runtime_reaped',True)is True
            source_idle=channel_idle and (not runner_started or isinstance(result,dict)and result.get('source_tools_idle')is True)
            runtime_closed=not runner_started or isinstance(result,dict)and result.get('runtime_process_reaped')is True and source_idle
            with _GUARD,self.db()as db:
                value=self._read(db,job_id);self._append(db,{**value,'status':'failed','stage':'failed','error_code':'online_news_failed',
                  'runtime_process_reaped':runtime_closed,'source_tools_idle':source_idle,
                  'message':'日报任务未完成，已有资讯保留；本次没有自动重发搜索或模型请求。'})
        finally:
            with _GUARD:_ACTIVE.discard(self.key(job_id))
            sync_saved(self.collector)
