"""Strict personal synthesis contract and exact host recovery of citations."""
from pathlib import Path
import json
from pydantic import BaseModel,ConfigDict,Field
from .research import fingerprint,passages


class CitationChoice(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    item_id:str
    version_id:str
    span_ids:list[str]=Field(min_length=1,max_length=4)


class Section(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    heading:str=Field(min_length=1,max_length=100)
    summary:str=Field(min_length=1,max_length=600)
    evidence:list[CitationChoice]=Field(min_length=1,max_length=4)


class Question(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    question:str=Field(min_length=1,max_length=250)
    evidence:list[CitationChoice]=Field(min_length=1,max_length=4)


class PersonalBrief(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    snapshot_id:str
    sections:list[Section]=Field(min_length=1,max_length=12)
    next_questions:list[Question]=Field(max_length=6)


def compile_brief(raw,snapshot,receipts):
    answer=PersonalBrief.model_validate(raw).model_dump()
    if answer['snapshot_id']!=snapshot['snapshot_id']:raise ValueError('简报与预览资料不一致')
    if len(receipts)>len(snapshot['items'])+2:raise ValueError('超出个人检索预算')
    if not any(r['tool']=='get_subscription_context' and r['result']['snapshot_id']==snapshot['snapshot_id'] for r in receipts):
        raise ValueError('须读取本次个人资料范围')
    docs={i['item_id']:i for i in snapshot['items']}
    recovered={r['result']['item']['item_id']:r['result'] for r in receipts if r['tool']=='get_subscription_document'}
    if set(recovered)!=set(docs):raise ValueError('须查阅所有已选择的条目，不把未读来源写成已综述')
    for item_id,doc in docs.items():
        r=recovered[item_id]
        if r['snapshot_id']!=snapshot['snapshot_id'] or r['item']['version_id']!=doc['version_id'] or r['item']['body_hash']!=doc['body_hash'] or r['passages']!=passages(doc):
            raise ValueError('检索原文版本不一致')
    covered=set()
    def recover(choice):
        item=docs.get(choice['item_id'])
        if not item or choice['version_id']!=item['version_id']:raise ValueError('引用不在所选正文版本中')
        ids=choice['span_ids']
        if len(set(ids))!=len(ids):raise ValueError('不能重复引用同一片段')
        spans={p['span_id']:p for p in recovered[item['item_id']]['passages']}
        if any(k not in spans for k in ids):raise ValueError('引用片段没有实际查阅')
        refs=[]
        for span_id in ids:
            span=spans[span_id]
            if item['body'][span['start']:span['end']]!=span['quote']:raise ValueError('原文片段校验失败')
            refs.append({**span,'item_id':item['item_id'],'version_id':item['version_id'],'body_hash':item['body_hash'],
                         'title':item['title'],'source_name':item['source_name'],'url':item['url'],
                         'body_kind':item['body_kind'],'published_at':item['published_at'],
                         'captured_at':item['captured_at'],'quote_check_scope':'exact_captured_feed_field_only',
                         'article_completeness_verified':False,'transcript_captured':item['transcript_captured']})
        return refs
    for section in answer['sections']:
        citations=[]
        for choice in section['evidence']:
            citations.extend(recover(choice));covered.add(choice['item_id'])
        section['evidence']=citations
    if covered!=set(docs):raise ValueError('简报主题须覆盖所有选中条目；不宣称覆盖遗漏内容')
    for q in answer['next_questions']:q['evidence']=[c for r in q['evidence'] for c in recover(r)]
    answer.update(cadence=snapshot['cadence'],as_of=snapshot['as_of'],window_start=snapshot['window_start'],
        window_basis=snapshot['window_basis'],source_pool='personal_subscriptions',coverage=snapshot['coverage'],
        selected_items=[{k:i[k] for k in ('item_id','version_id','title','source_name','body_kind','published_at','captured_at','change_kind','publication_window_member','publication_time_known','transcript_captured')} for i in snapshot['items']],
        omitted_item_count=snapshot['omitted_item_count'],quote_checks_passed=True,
        semantic_support_automatically_certified=False,human_gold=False,A_S_G_enabled=False,
        narrative_candidates_created=0,model_calls=1)
    return answer


def personal_brief_text(answer):
    basis=answer.get('window_basis')
    scope=('范围：订阅基线后新发布、在本期首次收录的内容；历史导入、旧文补录、修订与时间待核不自动纳入。'
           if basis=='new_publication_after_first_successful_baseline_observed_in_window' else
           '范围：用户主动选择的已保存资料；包含历史内容，不代表本期订阅更新。'
           if basis=='explicit_saved_library_selection_not_subscription_updates' else
           '范围：本期首次收录或正文版本更新；不是按新闻发布日期筛选。此为已保存的旧口径。')
    lines=[('订阅日报' if answer['cadence']=='daily' else '订阅周报')+'（Harness检索综述）',
           '资料截止：'+answer['as_of'],scope,
           f"已选{len(answer['selected_items'])}条，未选{answer['omitted_item_count']}条；引用校验不等于模型解释正确。",'']
    if answer.get('development_review'):
        lines += ['本次展示Codex开发复核版本；原模型输出另存，非独立金标准。']
        lines += ['复核修改：'+x for x in answer['development_review']['corrections']]+['']
    for s in answer['sections']:
        lines += [s['heading'],s['summary']]
        for c in s['evidence']:lines += [f"来源：{c['source_name']}｜{c['title']}",'已采文字引用：'+c['quote'],
            '内容：'+('RSS摘要' if c['body_kind']=='feed_description_or_summary' else 'RSS文字，全文完整性未核验'),
            '发表：'+(c['published_at'] or '未知'),'采集：'+c['captured_at'],'原文：'+(c['url'] or '公开链接未取得')]
        lines.append('')
    lines += ['继续核验的问题']+[q['question'] for q in answer['next_questions']]
    lines += ['个人订阅不属于市场指标分母；未生成正式叙事、情绪指数、ETF影响或交易结论。']
    return '\n'.join(lines)


def latest_personal_result(store,snapshot_id):
    from .research import PersonalResearch
    snapshot=PersonalResearch(store).read(snapshot_id);answers=[]
    for p in (store.path.parent/'research-runs').glob('personal-*/report.json'):
        report=json.loads(p.read_text(encoding='utf8'))
        if report.get('snapshot_id')!=snapshot_id or 'error' in report or not report.get('quote_checks_passed'):continue
        raw=(p.parent/'answer_input.json').read_bytes()
        if fingerprint(json.loads(raw))!=report['answer_input_hash']:raise ValueError('模型原始结构已变更')
        receipts=[json.loads(line) for line in (p.parent/'tool_receipts.jsonl').read_text(encoding='utf8').splitlines()]
        answer=compile_brief(json.loads(raw),snapshot,receipts)
        review_path=p.parent/'codex_review.json'
        if review_path.exists():
            review=json.loads(review_path.read_text(encoding='utf8'))
            if review['snapshot_id']!=snapshot_id or review['original_answer_input_hash']!=report['answer_input_hash']:
                raise ValueError('开发复核与原始模型范围不一致')
            answer=compile_brief(review['reviewed_input'],snapshot,receipts)
            answer['development_review']={k:review[k] for k in ('reviewer','reviewed_at','corrections')}
            answer['development_review'].update(human_gold=False,original_model_semantics_accepted=False)
        answers.append((p.stat().st_mtime,answer,p.parent.name))
    if not answers:return {'answer':None}
    _,answer,run_id=max(answers,key=lambda x:x[0])
    return {'answer':answer,'run_id':run_id,'download_text':personal_brief_text(answer)}


def latest_saved_brief(store,cadence):
    from .research import PersonalResearch
    if cadence not in {'daily','weekly'}:raise ValueError('请选择日报或周报')
    candidates=[]
    for p in (store.path.parent/'research-runs').glob('personal-*/report.json'):
        report=json.loads(p.read_text(encoding='utf8'))
        if 'error' in report or not report.get('quote_checks_passed'):continue
        s=PersonalResearch(store).read(report['snapshot_id'])
        if s['cadence']==cadence:candidates.append((p.stat().st_mtime,s))
    if not candidates:return {'answer':None,'preview':None}
    _,s=max(candidates,key=lambda x:x[0]);preview=PersonalResearch.view(s)
    preview.update(item_choices=preview['items'],choices_truncated=False,historical_saved_scope=True)
    return {**latest_personal_result(store,s['snapshot_id']),'preview':preview}
