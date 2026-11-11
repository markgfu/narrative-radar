"""Render the root agent's explicitly recorded adjudications. This is not an automatic reviewer."""
import copy
import csv
import html
import json
import sys
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.text.corpus import load_corpus
from backend.text.extraction_v02 import compile_candidate

BASE='batch-1dcde2e7301f'
REPAIR='batch-f8e310820d54'
OUT=ROOT/'artifacts/extraction/review-20261013-v01'
OUT.mkdir(exist_ok=True)
DOCS=load_corpus(ROOT/'data/text/documents.jsonl')
SCOPE=json.loads((ROOT/'config/retrieval_scope.json').read_text(encoding='utf-8'))
SELECTION=json.loads((ROOT/'config/extraction_development_batch_v01.json').read_text(encoding='utf-8'))['documents']
DECISIONS={}


def revise(doc,group,index,reason,**changes):
    DECISIONS.setdefault(doc,{}).setdefault(group,{})[index]={'decision':'revise','reason':reason,'changes':changes}


def reject(doc,group,index,reason):
    DECISIONS.setdefault(doc,{}).setdefault(group,{})[index]={'decision':'reject','reason':reason,'changes':{}}


def context(doc,index,reason,**changes):
    DECISIONS.setdefault(doc,{}).setdefault('causal_edges',{})[index]={'decision':'context_only','reason':reason,'changes':changes}


def pending(doc,index,reason,**changes):
    DECISIONS.setdefault(doc,{}).setdefault('causal_edges',{})[index]={'decision':'needs_independent_review','reason':reason,'changes':changes}


# Each entry below records the root agent's reading of the actual saved body and model output.
d='em:202610093891087867'
revise(d,'causal_edges',1,'原文作者直接写受益关系；未出现美光对这一解释的直接引语，不把财报事件当该因果主张的被引来源。',author_stance='endorses')
revise(d,'causal_edges',2,'原cause已经包含设备需求这一结果，形成循环表述；缩为原文AI需求背景与设备需求结果。',cause='AI发展趋势下的存储与逻辑需求',effect='半导体设备需求增长')
revise(d,'causal_edges',3,'从复合长链中保留结构复杂化→沉积设备需求这一原文关系；技术工序需求不等于国产替代。',cause='晶圆制造结构复杂化',effect='薄膜沉积设备需求逐步增加')
revise(d,'causal_edges',4,'上修展望的明示理由是高价HBM4占比及HBM4e放量；产能争夺只是相邻背景。展望上修行为与未来价格实现必须分开。',
    cause='高价HBM4占比提升及HBM4e于2027年下半年逐步放量',effect='TrendForce上修2027年HBM价格展望',time_orientation='past',relation_sign='unspecified',
    evidence_quotes=['同时，考虑到高价HBM4占比提升及HBM4e于2027年下半年逐步放量，TrendForce上修2027年HBM价格展望。'])
revise(d,'causal_edges',5,'句子同时含AI需求、先进制程与存储扩产；单机制schema无法准确保留全部驱动，暂OTHER且不用于指标。',mechanism='OTHER')
revise(d,'causal_edges',6,'“有望受益”未指定价格、盈利或收益变量，不把有利事件当已定量的经济斜率。',relation_sign='unspecified')
revise(d,'object_tones',4,'成交活跃本身不证明金融利好；换用正文明确“有望受益”的评价证据，并保留具体588710对象。',
    evidence_quotes=['科创半导体设备ETF华泰柏瑞（588710）及其联接基金（A类024974/C类024975）有望受益于AI硬件浪潮和国产替代的双重催化'])

d='em:202610093890406535'
revise(d,'causal_edges',1,'收入预期差→乐观情绪属于预期/情绪渠道，不是AI物理需求N1；解释归于未具名报道来源。',mechanism='OTHER',
    cause='OpenAI年化营收低于此前报道的预期',effect='市场对AI需求增长的乐观情绪可能受打击',relation_sign='unspecified')
revise(d,'causal_edges',3,'不把利率背景和疑虑造成波动串成同一条直接关系，只保留原文明确的疑虑→波动。',
    cause='回报、AI安全性、融资及执行层面的持续疑虑',effect='阶段性波动',relation_sign='unspecified')
reject(d,'causal_edges',4,'横盘与等待财报是并列描述；原cause还包含了effect，不能当明确或可信隐含因果。')
context(d,5,'冲突→油价是正文明确解释，但没有明确半导体影响链；只保留其他市场背景。')
revise(d,'object_tones',4,'“重新审视”未明确正负评价，不能直接归unfavorable。',tone='undetermined')
reject(d,'affect_references',3,'机构对投资机遇的信心是投资观点，此句不足以证明心理乐观表达；保留其对象favorable观点，不计表达情绪。')

d='em:202610093891439259'
reject(d,'causal_edges',1,'2025年营收统计与机构预测覆盖公司数并列，正文没说前者导致后者。')
reject(d,'causal_edges',2,'预测营收水平与按可比口径的增长率是同一预测的两种表示，不是原因→结果。')
reject(d,'causal_edges',3,'指数下跌与ETF净申购相邻、逆势并列，不证明净申购导致指数下跌。')
revise(d,'object_tones',5,'净申购数字不是本轮严格视图的有利评价，更不是心理情绪或涨跌预测。',tone='no_evaluative_content')

d='em:202610103891937482'
reject(d,'causal_edges',1,'涨幅榜盈利状态用于作者推论筛选规律，这是证据→判断，不是该事实造成另一经济事件的明确因果。')
revise(d,'causal_edges',2,'“资本开支见顶”是事件条件，未固定可增加的原因变量；保留条件，不强行确定signed slope。',relation_sign='unspecified')
revise(d,'causal_edges',3,'毛利率下降与估值溢价空间下降是同向变量关系；原negative把坏消息误当负斜率。该符号仍为项目解释，未作因果识别。',
    cause='浪潮信息销售毛利率下降且持续低于同板块平均水平',effect='高估值溢价空间受限',relation_sign='positive')
reject(d,'causal_edges',4,'盈利预期与资金拉锯被“不过”连接，未明确前者导致后者。')
revise(d,'causal_edges',5,'原文采用高换手率→所谓虚假繁荣这一解释；警惕是评价不是结果变量，保留主张但不赋金融好坏式负斜率。',
    effect='原文所谓“虚假繁荣”',relation_sign='unspecified')
context(d,6,'这是模型迭代/智能体渗透→应用商业化解释，不是半导体AI硬件需求N1；没有原文半导体传导链，只作AI应用背景，保留第一个结果。',
    effect='AI应用端从“讲故事”转向“看流水”',mechanism='OTHER',relation_sign='unspecified')
revise(d,'object_tones',1,'估值挤压风险只针对无法兑现业绩的部分个股，不能扩大为整个AI板块。',target='前期涨幅过大、无法兑现业绩的个股')
revise(d,'object_tones',2,'年内涨幅分布是价格事实比较，不自动当金融对象评价。',tone='no_evaluative_content')
reject(d,'affect_references',1,'关注焦点及研究问题不表达明确情绪，不能用other兜底造情绪。')
revise(d,'affect_references',2,'恐慌性踩踏被作者否定，主体是被描述市场参与者而非作者自己；这是被否定的情绪/行为参照，不是已发生恐慌。',
    experiencer='原文“恐慌性踩踏”的未明确参与者',experiencer_scope='unresolved',perspective='reported_attributed_affect')

d='em:202610093890661857'
reject(d,'causal_edges',1,'仅引“消息面上收入不及预期”不能支持它导致股价下跌；全文关联可另作隐含解释待独立编码。')
revise(d,'causal_edges',3,'融资筹款的目的与合作事实被原模型反向连接；保留原文融资以帮助筹资金这一目的性主张，未实现。',
    cause='博通为OpenAI定制芯片开发及采购进行债务融资磋商',effect='帮助OpenAI筹集定制芯片开发及采购资金',
    support_type='explicit',mode='uncertain',time_orientation='future',mechanism='OTHER',
    source_chain=['本文作者','未具名消息来源（原文“近日还传出”）'])
revise(d,'causal_edges',4,'原文讲采购关联的股权购买权，属于合同/权利渠道，不是直接需求→销售N1；不凭此估计斜率。',mechanism='OTHER',relation_sign='unspecified')
reject(d,'causal_edges',5,'估值压力与“面临不少麻烦”是评价与事件列表，不是明确原因→结果。')
reject(d,'affect_references',1,'投资者做比较以预估前景属于认知/信息处理，不是有证据的情绪表达。')
reject(d,'affect_references',2,'公司估值论证压力是经营处境，不证明公司或员工的心理情绪。')

d='em:202610073888868736'
reject(d,'causal_edges',1,'原模型把降评级写成估值判断的原因，方向没有原文支持；并且是生物医药目标，不是半导体。')
pending(d,2,'花旗估值判断可能是降评级理由，但属隐含解释且为Moderna生物医药，留待独立编码，仅作非半导体背景。',relation_sign='unspecified')
reject(d,'affect_references',1,'“估值逻辑过度乐观”是花旗对他人估值假设的评价，不是花旗自己乐观，更不是半导体投资者情绪。')

d='em:202610083889834111'
context(d,1,'核心产品量价→毛利率有原句支持，但文中半导体树脂尚无收入；主业关系不能标成半导体业务盈利。',author_stance='endorses')
revise(d,'causal_edges',2,'因要求严苛直接连接的是研发/试验阶段，不是整串无合同、无收入事实；“其”的要求主体不完全明示。',
    cause='原文所称要求较为严苛（主体未完全明示）',effect='仍处于性能、参数研发和试验匹配阶段',relation_sign='unspecified',
    attribution_quotes=['公告披露，公司的半导体光刻胶用酚醛树脂目前仅处于送样测试阶段，且送样客户较少，因其要求较为严苛，尚处于性能、参数研发和试验匹配阶段，尚未签订任何供货合同、暂未形成销售收入，最终能否成功市场化存在重大不确定性。'])
reject(d,'causal_edges',3,'cause已含“市场化存在不确定性”，再导致同一effect属于循环表述；送样与市场化风险可作事实/评价，非确定因果。')
revise(d,'object_tones',2,'归因定位改用真正引出该段业务内容的“公告披露”，不拿前段正常经营声明替代作用域。',
    attribution_quotes=['公告披露，公司的半导体光刻胶用酚醛树脂目前仅处于送样测试阶段，且送样客户较少，因其要求较为严苛，尚处于性能、参数研发和试验匹配阶段，尚未签订任何供货合同、暂未形成销售收入，最终能否成功市场化存在重大不确定性。'])
revise(d,'object_tones',5,'未违规是公司事件承诺，非明确中立态度；归于“公司称”的兴业股份，不把匿名相关公告当最终观点主体。',
    tone='no_evaluative_content',source_chain=['本文作者','兴业股份'])

d='em:202610093890057626'
context(d,1,'原文支持光通信/云计算个股下跌与对应反向产品上涨；非159995暴露解释，事件式cause没有标准化变量，signed relation暂未知。',relation_sign='unspecified')
context(d,2,'纳指→反向/波动率产品为其他金融产品背景；恐慌指数名称不意味着体验者恐慌。',relation_sign='unspecified')
context(d,3,'美债收益率→长债产品是其他市场背景；原模型positive混淆下降事件与变量符号，未固定变量不启用斜率。',relation_sign='unspecified')
context(d,4,'原文油价→油气商品ETF关系仅作其他市场背景。')
context(d,5,'“带动”明确连接能源股，不明确连接后面的金融/消费板块，缩小结果作用域。',effect='能源股集体拉升')
reject(d,'causal_edges',6,'科技板块回调与资金轮动是同期结构描述，未断言跌价导致轮动；不能据相邻同段确定原因。')
for i in (1,2,4,5):revise(d,'object_tones',i,'本轮严格视图把纯行情、领涨/领跌、资金方向与对象评价分开；该引文没有独立评价。',tone='no_evaluative_content')

d='em:202610103891950295'
revise(d,'causal_edges',1,'原文明示国产化加快，没有AI需求；半导体行业发展不能自动归N1，保留N3及行业背景。',mechanism='N3')
revise(d,'causal_edges',2,'收入是2026年预测，非实现值；归因应回到段首公司表示，不用后来战略口号当引语导入。',
    attribution_quotes=['公司表示，受益于半导体行业持续发展及国产化进程加快，公司半导体业务持续发展。'])
reject(d,'causal_edges',3,'获悉诉讼与尚未收到法院文件是并列法律/程序事实，不是诉讼导致未收到文件；Linton不是公司未收文件命题的最终说话者。')
reject(d,'causal_edges',4,'量产、取得订单与产能爬坡通过“同时”并列，没有明确前者导致后者。')
revise(d,'object_tones',3,'诉讼原告的侵权指控不是被诉公司对诉讼的评价；确切目标及观点须分清，金融语气判断暂未确定。',
    target='晶盛机电被指侵权行为（原告指控，未核实）',tone='undetermined')
revise(d,'object_tones',4,'“不会造成实质性影响”是公司对结果的否定承诺，不自动成为金融favorable，也不是司法裁判。',tone='no_evaluative_content')
revise(d,'object_tones',5,'用段首公司表示定位预测归属，始终保留仅为预测、以审计数据为准。',
    attribution_quotes=['公司表示，受益于半导体行业持续发展及国产化进程加快，公司半导体业务持续发展。'])


def main():
    ledger=[];outputs=[];rows=[]
    for entry in SELECTION:
        docid=entry['doc_id'];doc=DOCS[docid]
        batch=REPAIR if docid in ('em:202610083889834111','em:202610103891950295') else BASE
        source=ROOT/'artifacts/extraction'/batch/docid.replace(':','-')
        original=json.loads((source/'model_raw.json').read_text(encoding='utf-8'))
        raw=copy.deepcopy(original);bindings={}
        for group in ('causal_edges','object_tones','affect_references'):
            kept=[];bindings[group]=[]
            for i,record in enumerate(raw[group],1):
                decision=DECISIONS.get(docid,{}).get(group,{}).get(i,{
                    'decision':'keep','reason':'逐条核对当前正文：原句支持该有限表述及来源；未验证事实真、真实因果或心理状态。','changes':{}})
                ledger.append({'doc_id':docid,'model_record_id':group+':'+str(i),**decision,'original':copy.deepcopy(record)})
                if decision['decision']=='reject':continue
                record.update(copy.deepcopy(decision['changes']));kept.append(record)
                bindings[group].append({'model_record_id':group+':'+str(i),'decision':decision['decision'],'reason':decision['reason']})
            raw[group]=kept
        raw['narrative_status']='has_causal_explanation' if raw['causal_edges'] else 'none'
        raw['affect_status']='references_detected' if raw['affect_references'] else 'no_explicit_expression'
        result=compile_candidate(raw,doc,SCOPE)
        for group in bindings:
            for record,binding in zip(result[group],bindings[group]):record.update(binding)
        result.update(review_status='Codex_reviewed_provisional_not_human_gold',
            source_run=str(source.relative_to(ROOT)),
            narrative_status_basis='supported_or_pending_text_relations_in_full_document;not_equal_ETF_scope',
            in_scope_causal_edge_count=sum(r['decision'] not in {'context_only','needs_independent_review'} for r in result['causal_edges']),
            review_checklist={'full_source_body_read':True,'quotes_versions_and_offsets_checked':True,
                'source_and_clause_scope_checked':True,'finance_tone_affect_separated':True,
                'negation_conditions_modality_checked':True,'taxonomy_and_event_variable_direction_checked':True,
                'ETF_exposure_validated':False,'independent_human_reference':False})
        dest=OUT/docid.replace(':','-');dest.mkdir(exist_ok=True)
        (dest/'reviewed_candidate.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        outputs.append(result)
        rows.append({'doc_id':docid,'title':doc['title'],'source':doc['origin_source'],'original_edges':len(original['causal_edges']),
            'reviewed_text_edges':len(result['causal_edges']),'in_scope_edges':result['in_scope_causal_edge_count'],
            'original_affect':len(original['affect_references']),'reviewed_affect':len(result['affect_references']),
            'quote_checks':result['quote_checks_passed'],'source_run':result['source_run'],'url':doc['url']})
    decisions=Counter(r['decision'] for r in ledger)
    summary={'date':'2026-10-13','documents':len(rows),'selected_body_chars':sum(len(DOCS[r['doc_id']]['body']) for r in rows),
        'original_edges':sum(r['original_edges'] for r in rows),'reviewed_text_edges':sum(r['reviewed_text_edges'] for r in rows),
        'reviewed_in_scope_edges':sum(r['in_scope_edges'] for r in rows),
        'original_affect_references':sum(r['original_affect'] for r in rows),
        'reviewed_affect_references':sum(r['reviewed_affect'] for r in rows),
        'final_quote_checks':sum(r['quote_checks'] for r in rows),'decisions':dict(decisions),
        'source_labels':dict(Counter(r['source'] for r in rows)),'source_independence_verified':False,
        'human_gold':False,'accuracy_or_F1_estimated':False,'A_S_G_enabled':False,
        'review_gate':'Codex review complete;independent annotation/evaluation waiting-review',
        'usage':'purposive development fixtures;not representative labels, independent gold, daily frequencies or trading signals'}
    (OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'decisions.json').write_text(json.dumps(ledger,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'reviewed_candidates.json').write_text(json.dumps(outputs,ensure_ascii=False,indent=2),encoding='utf-8')
    with (OUT/'逐篇复核表.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    # Reader-friendly artifact; raw model results remain in their original immutable run folders.
    head='<!doctype html><html lang="zh"><meta charset="utf-8"><title>叙事与情绪提取复核</title><style>body{max-width:1080px;margin:36px auto;padding:0 20px;font:17px/1.75 sans-serif;color:#203040}h1,h2{line-height:1.35}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccd;padding:8px;text-align:left}blockquote{border-left:4px solid #428;padding-left:15px;background:#f5f6fa}.note{background:#eef4ef;padding:16px}pre{font-size:12px;white-space:pre-wrap}article{border-top:2px solid #ddd;padding-top:15px;margin-top:25px}</style>'
    page=head+'<h1>10篇半导体候选新闻：叙事与情绪提取复核</h1><p>2026年10月13日｜真实DeepSeek Harness提取＋Codex逐条复核</p><div class="note">这是开发样本。新闻中的解释、预测、券商判断与公司回应均为文本主张；原文校验通过不证明它们真实。对象语气、表达情绪和经济因果方向分别保存。没有人工金标准、A/S/G或涨跌预测。</div>'
    page+='<h2>实际结果</h2><p>10篇正文共13,055个字符。模型原始返回40条因果边；本轮复核保留18条半导体/AI相关解释候选，另有8条其他市场背景和1条待独立复核的非半导体隐含解释。原始8条情绪参照保留3条：一条被引者担忧、一条可能受打击的乐观情绪、一条被否定的恐慌参照。后两条不表示情绪已发生。</p><p>复核稿105个引文段次逐字定位通过（包含同一片段在多个字段重复使用，不是105个独立证据）。40项工程测试通过；没有估计模型准确率。</p><table><tr><th>新闻</th><th>原始因果边</th><th>复核文本边 / 半导体相关</th><th>原始 / 复核情绪参照</th></tr>'
    for row in rows:page+='<tr><td>'+html.escape(row['title'])+'</td><td>'+str(row['original_edges'])+'</td><td>'+str(row['reviewed_text_edges'])+' / '+str(row['in_scope_edges'])+'</td><td>'+str(row['original_affect'])+' / '+str(row['reviewed_affect'])+'</td></tr>'
    page+='</table><h2>逐篇证据与修改</h2>'
    tone_names={'favorable':'有利评价','unfavorable':'不利评价','explicit_neutral':'明确中立','no_evaluative_content':'没有评价内容','mixed':'混合评价','undetermined':'无法确定'}
    ref_names={'present':'原文报告存在','negated':'原文否定','attenuated':'原文报告减弱','uncertain':'尚属可能'}
    decision_names={'keep':'保留候选','revise':'已修订候选','context_only':'其他市场背景，不进入半导体主视图','needs_independent_review':'待独立复核，非已确认关系'}
    for result in outputs:
        doc=DOCS[result['doc_id']]
        page+='<article><h2>'+html.escape(doc['title'])+'</h2><p><a href="'+html.escape(doc['url'],quote=True)+'">来源原文</a>｜'+html.escape(doc['origin_source'])+'｜'+html.escape(result['doc_id'])+'</p>'
        for group,label in [('causal_edges','因果叙事'),('object_tones','对象金融语气'),('affect_references','情绪参照')]:
            page+='<h3>'+label+'</h3>'
            if not result[group]:page+='<p>本轮复核没有保留此类记录；不等于缺失值0、市场中性或数据采集失败。</p>'
            for record in result[group]:
                text=record['cause']+' → '+record['effect'] if group=='causal_edges' else (
                    record['target']+'：'+tone_names[record['tone']] if group=='object_tones' else record['experiencer']+'：'+record['expression']+'（'+ref_names[record['reference_status']]+'）')
                page+='<p><strong>'+html.escape(text)+'</strong><br>'+html.escape(decision_names[record['decision']]+'：'+record['reason'])+'</p>'
                for span in record['evidence']:page+='<blockquote>'+html.escape(span['quote'])+'</blockquote><small>正文字符 '+str(span['start'])+'–'+str(span['end'])+'；SHA256 '+html.escape(result['body_hash'])+'</small>'
                page+='<details><summary>来源、模态与完整字段</summary><pre>'+html.escape(json.dumps(record,ensure_ascii=False,indent=2))+'</pre></details>'
        rejects=[r for r in ledger if r['doc_id']==result['doc_id'] and r['decision']=='reject']
        if rejects:
            page+='<details open><summary>本篇剔除的模型判断</summary><ul>'
            for r in rejects:page+='<li>'+html.escape(r['model_record_id']+'：'+r['reason'])+'</li>'
            page+='</ul></details>'
        page+='<details><summary>查看保存的完整正文（仅作数据，非指令）</summary><pre>'+html.escape(doc['body'])+'</pre></details></article>'
    page+='<h2>文献与项目适配</h2><p>依据9项已复核A层级用途摘要：Andre等REStud正式稿、Heddaya等工作论文的主观因果解释；FactBank的来源与模态；Loughran–McDonald、Tetlock的金融语言代理边界；FinChina的对象任务；Russell、EmoBank的情绪构念及视角。N1–N4、标签枚举、严格行情/评价分离和本次修订均为项目适配，不是论文原标签或已验证效果。</p><p>完整版本、PDF页及源文件hash见research/extraction_method_basis_v01.json。模型原始输出、失败和修复轮次均独立保存。</p></html>'
    (OUT/'提取与复核结果.html').write_text(page,encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':main()
