"""Versioned personal observation links and paper-grounded readiness views."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from backend.market.context import MarketContext,SYMBOLS,align
from backend.product.etf_alignment import build_alignment

BJC=timezone(timedelta(hours=8))
def pack(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def now_iso():return datetime.now(BJC).isoformat()
def definition_hash(r):return sha256(pack(r['definition']).encode('utf8')).hexdigest()


class ETFResearch:
    def __init__(self,root,catalogue,monitor,clock=now_iso,path=None):
        self.root=Path(root);self.catalogue=catalogue;self.monitor=monitor;self.clock=clock
        self.path=Path(path or self.root/'.private-social/etf-monitor/research.sqlite');self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS links(id TEXT PRIMARY KEY,symbol TEXT,narrative_id TEXT,recorded_at TEXT,payload TEXT)');db.commit()

    def require_symbol(self,symbol):
        if symbol not in {r['symbol'] for r in self.monitor.state()['watchlist']}:raise ValueError('请先将这只ETF加入自选')

    def add_link(self,symbol,narrative_id,reason,expected_catalogue_revision):
        self.require_symbol(symbol);summary=self.catalogue.summary()
        if expected_catalogue_revision!=summary['revision']:raise ValueError('叙事目录已变化，请刷新')
        r=next((r for r in summary['records'] if r['narrative_id']==narrative_id),None)
        if not r or not isinstance(reason,str) or not 3<=len(reason.strip())<=500:raise ValueError('请选择已建档叙事，并写下有限观察理由')
        stamp=self.clock();payload={'symbol':symbol,'narrative_id':narrative_id,'definition_version':r['version'],
            'definition_hash':definition_hash(r),'catalogue_revision':summary['revision'],'title':r['definition']['title'],
            'reason':reason.strip(),'recorded_at':stamp,'relationship':'user_observation_hypothesis',
            'exposure_verified':False,'causal_effect_estimated':False,'eligible_for_forecast':False}
        key=sha256(pack(payload).encode()).hexdigest()[:24]
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('INSERT INTO links VALUES(?,?,?,?,?)',(key,symbol,narrative_id,stamp,pack(payload)));db.commit()
        return {'id':key,**payload}

    def links(self,symbol,summary):
        current={r['narrative_id']:r for r in summary['records']};result=[]
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True)) as db:
            for row in db.execute('SELECT id,payload FROM links WHERE symbol=? ORDER BY recorded_at DESC',(symbol,)):
                item=json.loads(row[1]);r=current.get(item['narrative_id']);same=bool(r and r['version']==item['definition_version'] and definition_hash(r)==item['definition_hash'])
                result.append({'id':row[0],**item,'status':'hypothesis_pending_exposure_review' if same else 'definition_changed_requires_review'})
        return result

    def literature(self):
        path=self.root/'research/etf_literature_audit_20261014_v12.json'
        if not path.is_file():return {'status':'audit_pending','cards':[]}
        value=json.loads(path.read_text(encoding='utf8'))
        return value

    def view(self,symbol,narrative_id=None):
        self.require_symbol(symbol);summary=self.catalogue.summary(include_history=False);records=summary['records']
        if narrative_id is not None and narrative_id not in {r['narrative_id'] for r in records}:raise ValueError('请选择已建档叙事')
        dossier=self.catalogue.frozen(narrative_id) if narrative_id else None
        market=MarketContext(self.root).view(summary['scope']['as_of'],dossier) if symbol in SYMBOLS else None
        events=[];sources=[]
        if dossier:
            for e in dossier['timeline']:
                events.append({'kind':e['kind'],'recorded_at':e['recorded_at'],'version':e['version'],'definition':e.get('definition')})
            seen=set()
            for e in dossier['record']['evidence']:
                if e['version']!=dossier['record']['version'] or e['relation']=='related_context' or e['candidate']['doc_id'] in seen:continue
                c=e['candidate'];seen.add(c['doc_id']);sources.append({'doc_id':c['doc_id'],'title':c['title'],'url':c.get('url'),
                    'published_at':c['published_at'],'available_at':c['available_at'],'relation':e['relation'],
                    'publication_alignment':align(market['points'],c['published_at']) if market else None,
                    'availability_alignment':align(market['points'],c['available_at']) if market else None})
        live=self.monitor.state();quote=next((q for q in live['quotes'] if q['symbol']==symbol),None)
        history=self.monitor.history(symbol)
        checks=[{'name':'固定且完整的日频信源面板','ready':False,'detail':'现有新闻/社交样本被选择过，两次日窗重叠；尚无合格日频分母。'},
            {'name':'可靠的中文叙事、语气与因果编码','ready':False,'detail':'已有引用与开发复核；尚无独立标注集和跨样本误差评估。'},
            {'name':'按当时可得时间形成连续特征','ready':False,'detail':'发布时间与本项目取得时间已区分；当前没有冻结的连续叙事特征序列。'},
            {'name':'ETF暴露与总回报标签','ready':False,'detail':'用户观察关系不等于已核ETF业务/持仓暴露；分红、完整日历与总回报仍缺。'},
            {'name':'样本外预测、价格基准与成本检验','ready':False,'detail':'尚无合格的叙事增量样本外成绩，不能发布上涨概率或交易信号。'}]
        result={'symbol':symbol,'as_of':self.clock(),'research_as_of':summary['scope']['as_of'],'catalogue_revision':summary['revision'],
            'records':[{'narrative_id':r['narrative_id'],'title':r['definition']['title'],'version':r['version']} for r in records],
            'selected_narrative':None if not dossier else {'narrative_id':narrative_id,'title':dossier['record']['definition']['title'],'version':dossier['record']['version'],'definition':dossier['record']['definition']},
            'observation_links':self.links(symbol,summary),'narrative_events':events,'source_events':sources,'live_quote':quote,
            'intraday':history,'market_context':market,'narrative_series':None,'correlation':None,'causal_effect':None,
            'predictive_protocol':{'status':'requirements_not_met','checks':checks,'probability':None,'forecast':None,
                'target_candidate':'保留既有候选：21:00日截止，下一合格开盘进入、5交易日持有。日历与完整收益未就绪时不偷换标签；分钟监测不是分钟预测。',
                'evaluation':'先冻结目标与特征；按时间滚动训练、验证、测试；剔除跨分割重叠标签；与仅价格/市场基准比较；报告误差、校准和交易成本。',
                'causal_distinction':'先后与相关不等于因果；双向反馈和共同冲击需要另外识别。'},
            'data_pool':'market_research_excludes_personal_RSS','model_calls':0,'catalogue_mutated':False}
        result['alignment']=build_alignment(symbol,market,history,sources,events,dossier)
        if self.catalogue.summary(include_history=False)['revision']!=summary['revision']:raise ValueError('叙事目录在读取中变化，请刷新后重开')
        return result
