from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, date
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import uuid

from backend.domain.schemas import parse_aware

CN=timezone(timedelta(hours=8))


def now():return datetime.now(CN).isoformat()
def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def fingerprint(x):return sha256(canonical(x).encode()).hexdigest()


def process_identity(pid=None):
    """Check the actual process and its birth, rather than trusting a running row/PID alone."""
    pid=pid or os.getpid()
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:
            return {'pid':pid,'state':'absent' if ctypes.get_last_error()==87 else 'unknown'}
        try:
            times=[wintypes.FILETIME() for _ in range(4)];code=wintypes.DWORD()
            if not kernel.GetProcessTimes(handle,*[ctypes.byref(t) for t in times]) or not kernel.GetExitCodeProcess(handle,ctypes.byref(code)):
                return {'pid':pid,'state':'unknown'}
            born=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
            return {'pid':pid,'state':'live' if code.value==259 else 'terminal','born':born}
        finally:kernel.CloseHandle(handle)
    try:
        fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        return {'pid':pid,'state':'terminal' if fields[0]=='Z' else 'live','born':fields[19]}
    except FileNotFoundError:return {'pid':pid,'state':'absent'}
    except OSError:return {'pid':pid,'state':'unknown'}


def load_panel(path):
    p=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if p.get('execution')!='manual' or p.get('publication_window')!='rolling_24_hours_ending_at_run_start' or p.get('timezone')!='Asia/Shanghai':
        raise ValueError('This collector supports the frozen manual Beijing24h policy only')
    if p.get('target_etf')!='159995.SZ' or p.get('benchmark')!='510300.SH' or p.get('automatic_model_calls') is not False or p.get('metrics_enabled') is not False:
        raise ValueError('ETF scope and data-only boundary required')
    n=p['news'];s=p['xueqiu'];x=p['x'];m=p['market']
    if n['keywords']!=['半导体','159995'] or n['sort']!='time' or n['pages']!=2 or n['page_size']!=10 or not 1<=n['max_article_bodies_per_query']<=12:
        raise ValueError('Explicit bounded news contract required')
    if s['symbol']!='SZ159995' or len(s['author_ids'])!=2 or s['symbol_count']!=20 or s['author_count']!=5 or not 0<=s['max_details']<=10 or s['max_requests']>13:
        raise ValueError('Fixed bounded Xueqiu contract required')
    import re
    if not all(re.fullmatch(r'[1-9]\d{0,19}',a) for a in s['author_ids']):raise ValueError('Invalid frozen author IDs')
    if len(x['queries'])!=2 or len(x['author_handles'])!=1 or x['max_records_per_operation']!=10 or x['max_data_requests']!=6:
        raise ValueError('Fixed bounded X query/author contract required')
    if not all(isinstance(q,str) and 1<=len(q)<=180 and '\n' not in q and '\r' not in q for q in x['queries']) or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',x['author_handles'][0]):
        raise ValueError('Invalid frozen X queries')
    if m['provider']!='em' or m['symbols']!=['159995.SZ','510300.SH'] or not 5<=m['whole_call_timeout_seconds']<=30:
        raise ValueError('Fixed one-provider market policy required')
    if not p.get('panel_id') or p['version'] not in {1,2} or any(type(v) is not int or not 30<=v<=180 for v in p['worker_deadlines_seconds'].values()):
        raise ValueError('Invalid panel identity/deadlines')
    if p['version']==2 and (p.get('panel_id')!='semiconductor-159995-manual-v2' or
        x['queries']!=['159995 lang:zh -is:retweet','(半导体 OR 芯片 OR 存储) lang:zh -is:retweet'] or
        p.get('discovery_contract')!='sector_explanations_first_ETF_mapping_separate_unreviewed'):
        raise ValueError('Explicit sector-discovery v2 contract required')
    return p


class CollectionStore:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS panels(id TEXT PRIMARY KEY,hash TEXT NOT NULL,payload TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,panel_id TEXT NOT NULL,observation_day TEXT NOT NULL,state TEXT NOT NULL,payload TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS sources(run_id TEXT NOT NULL,source_id TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(run_id,source_id));
              CREATE TABLE IF NOT EXISTS versions(version_id TEXT PRIMARY KEY,identity TEXT NOT NULL,body_hash TEXT NOT NULL,payload TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS observations(run_id TEXT NOT NULL,source_id TEXT NOT NULL,version_id TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(run_id,source_id,version_id));''')

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=15)
        try:
            db.execute('BEGIN IMMEDIATE');yield db;db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()

    def claim(self,panel,started_at,refresh=False,repair_previous=False):
        end=parse_aware(started_at);day=end.astimezone(CN).date().isoformat();h=fingerprint(panel)
        with self.db() as db:
            old=db.execute('SELECT hash FROM panels WHERE id=?',(panel['panel_id'],)).fetchone()
            if old and old[0]!=h:raise ValueError('Frozen panel changed; create an explicit new panel/version identity')
            db.execute('INSERT OR IGNORE INTO panels VALUES(?,?,?)',(panel['panel_id'],h,canonical(panel)))
            prior=db.execute('SELECT payload FROM runs WHERE panel_id=? AND observation_day=? ORDER BY rowid DESC LIMIT 1',(panel['panel_id'],day)).fetchone()
            if prior:
                row=json.loads(prior[0])
                if row['state']=='running':
                    actual=process_identity(row['owner']['pid'])
                    if actual['state']=='live' and actual.get('born')==row['owner'].get('born'):
                        return row,False,'verified_running'
                    if actual['state']=='unknown':return row,False,'process_state_unknown_do_not_restart'
                    row.update(state='interrupted',finished_at=started_at,interruption_basis='owner_process_verified_absent_terminal_or_different_birth')
                    db.execute('UPDATE runs SET state=?,payload=? WHERE id=?',('interrupted',canonical(row),row['run_id']))
                if not refresh:return row,False,'same_day_reused_no_network'
            run={'run_id':'collection-'+uuid.uuid4().hex[:12],'panel_id':panel['panel_id'],'panel_hash':h,
                 'observation_day':day,'state':'running','started_at':started_at,'owner':process_identity(),
                 'publication_window_start':(end-timedelta(hours=24)).isoformat(),
                 'publication_window_end':end.isoformat(),'window_end_policy':'run_start_not_historical_asof',
                 'model_calls':0,'metrics_enabled':False,'full_daily_platform_panel':False}
            if repair_previous:
                if not prior or row['state']=='running':raise ValueError('Repair needs a terminal same-day prior attempt')
                run.update(parent_run=row['run_id'],publication_window_start=row['publication_window_start'],
                    publication_window_end=row['publication_window_end'],window_end_policy='same_publication_window_as_prior_attempt_actual_capture_times_preserved')
            db.execute('INSERT INTO runs VALUES(?,?,?,?,?)',(run['run_id'],run['panel_id'],day,'running',canonical(run)))
            return run,True,'new_manual_run'

    def record_source(self,run,source,records):
        added=changed=reobserved=outside=unknown=duplicates=0;seen=set()
        with self.db() as db:
            if db.execute('SELECT 1 FROM sources WHERE run_id=? AND source_id=?',(run['run_id'],source['source_id'])).fetchone():
                raise ValueError('Source slot is immutable; use an explicit new attempt')
            for r in records:
                body=r.get('body')
                if not isinstance(body,str) or sha256(body.encode()).hexdigest()!=r['body_hash']:
                    raise ValueError('Observed text/body hash mismatch')
                capture=parse_aware(r['captured_at'])
                published=r.get('published_at')
                usable=bool(body) and published is not None
                in_window=False;time_status='unknown_publication'
                if r['platform']=='market':
                    time_status='market_day_bar_not_a_publication_timestamp'
                elif published:
                    pub=parse_aware(published)
                    if pub>capture:
                        usable=False;time_status='future_source_time_quarantined';unknown+=1
                    else:
                        in_window=parse_aware(run['publication_window_start'])<=pub<parse_aware(run['publication_window_end'])
                        time_status='in_publication_window' if in_window else 'outside_publication_window'
                        if not in_window:outside+=1
                else:unknown+=1
                identity=r['platform']+':'+r['source_identity']
                vid=identity+'@'+r['body_hash']
                if vid in seen:duplicates+=1;continue
                seen.add(vid)
                existing=db.execute('SELECT 1 FROM versions WHERE version_id=?',(vid,)).fetchone()
                if not existing:
                    prior=db.execute('SELECT 1 FROM versions WHERE identity=?',(identity,)).fetchone()
                    payload={**r,'version_id':vid,'base_identity':identity,'first_seen_at':r['captured_at'],
                        'available_at':r['captured_at'],'first_observation_run':run['run_id'],'metric_eligible':False}
                    db.execute('INSERT INTO versions VALUES(?,?,?,?)',(vid,identity,r['body_hash'],canonical(payload)))
                    if prior:changed+=1
                    else:added+=1
                else:reobserved+=1
                observation={**r,'version_id':vid,'publication_window_member':in_window,'publication_time_status':time_status,
                    'usable_captured_text':usable,'formal_metric_eligible':False,'snapshot_available_at':r['captured_at']}
                db.execute('INSERT OR IGNORE INTO observations VALUES(?,?,?,?)',(run['run_id'],source['source_id'],vid,canonical(observation)))
            source={**source,'new_identities':added,'changed_body_versions':changed,'same_body_reobservations':reobserved,
                    'outside_window_observations':outside,'unknown_or_invalid_time_observations':unknown,
                    'recorded_observations':len(seen),'same_response_duplicate_records':duplicates,'metric_eligible':False}
            db.execute('INSERT INTO sources VALUES(?,?,?)',(run['run_id'],source['source_id'],canonical(source)))
        return source

    def finish(self,run,state,finished_at):
        if state not in {'completed_with_coverage','partial_with_failures','failed','interrupted'}:raise ValueError('Invalid terminal state')
        r={**run,'state':state,'finished_at':finished_at}
        with self.db() as db:db.execute('UPDATE runs SET state=?,payload=? WHERE id=?',(state,canonical(r),r['run_id']))
        return r

    def reuse_source(self,run,previous_run,source_id):
        """Reuse a frozen successful slot, without pretending to have read it again."""
        with self.db() as db:
            old=db.execute('SELECT payload FROM sources WHERE run_id=? AND source_id=?',(previous_run,source_id)).fetchone()
            if not old:raise ValueError('Missing previous source slot')
            s=json.loads(old[0]);s.update(reused_from_run=previous_run,new_network_requests_this_run=0,
                new_identities=0,changed_body_versions=0,same_body_reobservations=0)
            observations=[json.loads(r[0]) for r in db.execute('SELECT payload FROM observations WHERE run_id=? AND source_id=?',(previous_run,source_id))]
            for o in observations:
                o['reused_from_run']=previous_run
                db.execute('INSERT INTO observations VALUES(?,?,?,?)',(run['run_id'],source_id,o['version_id'],canonical(o)))
            db.execute('INSERT INTO sources VALUES(?,?,?)',(run['run_id'],source_id,canonical(s)))
        return s

    def report(self,run_id):
        with self.db() as db:
            row=db.execute('SELECT payload FROM runs WHERE id=?',(run_id,)).fetchone()
            if not row:raise ValueError('Unknown collection run')
            run=json.loads(row[0]);sources=[json.loads(x[0]) for x in db.execute('SELECT payload FROM sources WHERE run_id=? ORDER BY source_id',(run_id,))]
            observations=[json.loads(x[0]) for x in db.execute('SELECT payload FROM observations WHERE run_id=?',(run_id,))]
        # Same identity captured through query and author paths is counted only once per run.
        text=[x for x in observations if x['platform']!='market' and x['body']]
        window={x['version_id'] for x in text if x['publication_window_member'] and x['usable_captured_text']}
        return {**{k:v for k,v in run.items() if k!='owner'},'sources':sources,
            'unique_observed_text_versions':len({x['version_id'] for x in text}),
            'observed_market_bar_versions':len({x['version_id'] for x in observations if x['platform']=='market'}),
            'article_candidates_without_captured_body':len({x['version_id'] for x in observations if x['platform']=='news' and not x['body']}),
            'unique_in_window_captured_text_versions':len(window),'source_observation_count':len(observations),
            'newly_captured_text_versions_this_attempt':len({x['version_id'] for x in text if not x.get('reused_from_run')}),
            'counts_are_collection_inventory_not_sentiment_or_narrative_metrics':True}

    def history(self,panel_id):
        with self.db() as db:
            rows=[json.loads(x[0]) for x in db.execute('SELECT payload FROM runs WHERE panel_id=? ORDER BY rowid',(panel_id,))]
            text_days=set()
            for run_id,day,payload in db.execute('''SELECT o.run_id,r.observation_day,o.payload FROM observations o
                    JOIN runs r ON r.id=o.run_id WHERE r.panel_id=?''',(panel_id,)):
                o=json.loads(payload)
                if (o['platform']!='market' and o['body'] and o['publication_window_member']
                        and o['usable_captured_text'] and not o.get('reused_from_run')
                        and parse_aware(o['captured_at']).astimezone(CN).date().isoformat()==day):
                    text_days.add(day)
            read_days=set()
            for day,payload in db.execute('''SELECT r.observation_day,s.payload FROM sources s
                    JOIN runs r ON r.id=s.run_id WHERE r.panel_id=?''',(panel_id,)):
                s=json.loads(payload)
                if not s.get('reused_from_run') and s.get('status') in {'ok','verified_empty','empty','partial'}:
                    read_days.add(day)
        days=sorted({r['observation_day'] for r in rows});missing=[]
        if days:
            d=date.fromisoformat(days[0]);last=date.fromisoformat(days[-1])
            while d<=last:
                if d.isoformat() not in days:missing.append({'day':d.isoformat(),'status':'not_observed_unknown_not_zero'})
                d+=timedelta(days=1)
        return {'panel_id':panel_id,'observation_days':days,'actual_distinct_days':len(days),
            'verified_source_read_days':sorted(read_days),'days_with_actual_in_window_text':sorted(text_days),
            'real_cross_day_collection_started':len(read_days)>=2,
            'real_cross_day_text_observations_available':len(text_days)>=2,
            'attempt_days_are_not_successful_data_days':True,'runs':[self.report(r['run_id']) for r in rows],
            'missing_calendar_days':missing,'manual_only':True,'metrics_enabled':False}
