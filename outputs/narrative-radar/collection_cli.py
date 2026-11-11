"""Manual daily collection: fixed configuration, private snapshots, coverage ledger."""
import argparse
import json
from pathlib import Path
import subprocess

from backend.collection.store import CollectionStore,load_panel,now,fingerprint

ROOT=Path(__file__).resolve().parent
BASE=ROOT/'.private-social/daily-collection'
GROUPS=('news','xueqiu','x','market')


def expected_sources(panel,group):
    if group=='news':return ['news.em.'+k for k in panel['news']['keywords']]
    if group=='xueqiu':return ['xueqiu.symbol.159995']+['xueqiu.author.'+a for a in panel['xueqiu']['author_ids']]
    if group=='x':return ['x.query.159995','x.query.sector','x.author.'+panel['x']['author_handles'][0]]
    return ['market.em.'+s for s in panel['market']['symbols']]


def public_report(store,run_id):
    report=store.report(run_id);folder=ROOT/'artifacts/manual-collection'/run_id;folder.mkdir(parents=True,exist_ok=True)
    report.update(manual_only=True,automatic_model_calls=False,continuous_scheduler_started=False,
        source_panel_is_fixed_bounded_sample=True)
    (folder/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    status_labels={'ok':'读取成功（有取数上限）','verified_empty':'本次端点返回空列表','empty':'返回数据为空，交易日覆盖待查',
        'partial':'部分字段未通过','partial_parse_failure':'部分正文解析失败','partial_detail_failure':'部分详情读取失败',
        'partial_article_failure':'部分文章读取失败','worker_deadline_exceeded':'采集整体超时',
        'blocked_previous_refusal':'此前登录/拒绝/限流未解除，本次未请求','missing_login_config':'缺本机登录配置'}
    def count(v):return str(v) if v is not None else '未知'
    lines=['手动采集与覆盖日志','',f'采集日：{report["observation_day"]}（北京时间，实际运行日）',
        f'状态：{report["state"]}',f'固定来源版本：{report["panel_id"]}',
        f'文章/帖子发布时间窗：{report["publication_window_start"]} 至 {report["publication_window_end"]}（左闭右开）',
        '发布时间窗不同于原文首次可得时间。每份原文保留实际采集时间；不回填历史可得性。','',
        f'不同已观察文字版本：{report["unique_observed_text_versions"]}',
        f'窗口内非空文字版本：{report["unique_in_window_captured_text_versions"]}',
        '这些是采集清单数量，不是叙事热度、投资者情绪或完整平台发帖量。','']
    for s in report['sources']:
        lines.extend([s['source_id']+'：'+status_labels.get(s['status'],s['status']),
            '  返回 '+count(s.get('returned_records'))+'；窗口内 '+count(s.get('in_window_publication_count'))+
            '；新身份 '+str(s['new_identities'])+'；新正文版本 '+str(s['changed_body_versions'])+'；旧正文重观察 '+str(s['same_body_reobservations']),
            '  窗口覆盖：'+s.get('window_coverage','unknown')+('（复用原采集快照，本次未请求）' if s.get('reused_from_run') else '')])
    lines.extend(['','再次运行默认复用同一天结果，不额外请求。需要当天重新读取时使用显式刷新入口；登录失效、拒绝或限流不会因刷新而绕过。',
        '原文和原响应只在本机私有目录。固定查询、作者和取数上限的修改需要新的来源版本。',
        '当前无模型调用、无定时服务、无日频叙事/情绪指标、无收益或交易建议。'])
    (folder/'采集与覆盖日志.txt').write_text('\n'.join(lines),encoding='utf8')
    return report


def collect(panel,refresh=False,worker_runner=subprocess.run,repair_groups=None):
    store=CollectionStore(BASE/'ledger.sqlite');run,new,reason=store.claim(panel,now(),refresh or bool(repair_groups),bool(repair_groups))
    if not new:
        report=public_report(store,run['run_id']);report['reuse_reason']=reason
        return report
    folder=BASE/'runs'/run['run_id'];folder.mkdir(parents=True,exist_ok=False)
    spec=folder/'spec.json';spec.write_text(json.dumps({'panel':panel,'run':run},ensure_ascii=False,indent=2),encoding='utf8')
    try:
        for group in GROUPS:
            if repair_groups and group not in repair_groups:
                for sid in expected_sources(panel,group):store.reuse_source(run,run['parent_run'],sid)
                continue
            groupdir=folder/group;groupdir.mkdir();output=groupdir/'result.json'
            interpreter=ROOT/('.venv-x' if group=='x' else '.venv-data')/'Scripts/python.exe'
            status='worker_failed';result=None
            if not interpreter.exists():status='missing_runtime_environment'
            else:
                try:
                    done=worker_runner([str(interpreter),str(ROOT/'collection_worker.py'),'--group',group,'--spec',str(spec),'--output',str(output)],
                        capture_output=True,timeout=panel['worker_deadlines_seconds'][group],cwd=ROOT)
                    if done.returncode==0 and output.exists():
                        result=json.loads(output.read_text(encoding='utf8'));status='worker_failed' if not result.get('worker_completed') else 'worker_completed'
                except subprocess.TimeoutExpired:status='worker_deadline_exceeded'
                except Exception:status='worker_failed_output_withheld'
            received={}
            if result and result.get('worker_completed'):
                for item in result.get('sources',[]):
                    sid=item.get('summary',{}).get('source_id')
                    if sid not in expected_sources(panel,group) or sid in received:
                        raise ValueError('Worker source identity differs from the frozen panel')
                    received[sid]=store.record_source(run,item['summary'],item['records'])
            for sid in expected_sources(panel,group):
                if sid not in received:
                    received[sid]=store.record_source(run,{'source_id':sid,'status':status if status!='worker_completed' else 'missing_expected_source_slot',
                        'returned_records':None,'in_window_publication_count':None,'window_coverage':'unknown_worker_or_source_failure',
                        'error_type':result.get('error_type') if result else None,'requests':[]},[])
            public_report(store,run['run_id'])
            print(json.dumps({'group':group,'source_slots':len(received),'statuses':{sid:s['status'] for sid,s in received.items()}},ensure_ascii=False),flush=True)
        r=store.report(run['run_id']);good=sum(s['status'] in {'ok','verified_empty','empty','partial'} for s in r['sources'])
        state='completed_with_coverage' if good==len(r['sources']) else 'partial_with_failures' if good else 'failed'
        store.finish(run,state,now())
    except BaseException:
        store.finish(run,'interrupted',now());public_report(store,run['run_id']);raise
    report=public_report(store,run['run_id']);report['reuse_reason']=reason
    return report


def main():
    p=argparse.ArgumentParser();p.add_argument('--panel',type=Path,default=ROOT/'config/collection_panel_v01.json')
    sub=p.add_subparsers(dest='command',required=True);sub.add_parser('preview');sub.add_parser('history')
    c=sub.add_parser('collect');c.add_argument('--refresh',action='store_true')
    repair=sub.add_parser('repair');repair.add_argument('--group',choices=GROUPS,action='append',required=True)
    a=p.parse_args();panel=load_panel(a.panel)
    if a.command=='preview':
        value={'panel':panel,'panel_hash':fingerprint(panel),'network_requests':0,'source_slots':{g:expected_sources(panel,g) for g in GROUPS}}
    elif a.command=='history':value=CollectionStore(BASE/'ledger.sqlite').history(panel['panel_id'])
    elif a.command=='repair':value=collect(panel,repair_groups=set(a.group))
    else:value=collect(panel,a.refresh)
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
