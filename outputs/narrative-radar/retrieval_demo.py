"""Export a reproducible real-document recovery demo and separate free keyword examples."""
from datetime import datetime,timezone,timedelta
import hashlib
import html
import json
from pathlib import Path
from backend.retrieval.store import RetrievalStore
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import load_corpus,eligible_at

ROOT=Path(__file__).resolve().parent
INDEX=ROOT/'data/retrieval/knowledge.sqlite'


def main():
    store=RetrievalStore(INDEX);docs=load_corpus(ROOT/'data/text/documents.jsonl')
    scope=json.loads((ROOT/'config/text_scope.json').read_text(encoding='utf-8'))
    scope['method_as_of']=store.manifest['built_at']
    pool=sorted((d for d in docs.values() if d['platform']=='news' and len(d['body'])>=200 and eligible_at(d,scope['as_of'])[0]),key=lambda d:hashlib.sha256(d['doc_id'].encode()).hexdigest())
    selected=[];seen=set()
    for d in pool:
        if d['dedup_hash'] not in seen:selected.append(d);seen.add(d['dedup_hash'])
        if len(selected)==20:break
    assert len(selected)==20
    cases=[]
    for n,d in enumerate(selected,1):
        tool=ResearchTools(docs,scope,'document-demo-'+str(n),INDEX)
        search=tool.search_evidence(d['title'],platform='news',limit=10)
        hitids=[x['item_id'] for x in search['items']]
        recovery=tool.get_passage(d['doc_id'],d['body_hash'],0,min(320,len(d['body'])))
        q=recovery['citation'];assert q['quote']==d['body'][q['start']:q['end']]
        cases.append({'case_id':n,'selection':'20 unique known documents,body>=200;sorted by SHA256 docid;not outcome/relevance-selected',
                      'query':d['title'],'query_is':'known title lookup,not independent semantic relevance gold',
                      'known_document_rank_in_top10':hitids.index(d['doc_id'])+1 if d['doc_id'] in hitids else None,
                      'selected_doc_id':d['doc_id'],'search_result':search,'recovered_passage':recovery,
                      'quote_matches_original_body':True})
    examples=[]
    for n,(q,mq) in enumerate([('AI 需求','因果叙事 来源 立场'),('库存 产能','经济方向 驱动分解'),('国产 替代','ETF关联 披露时点'),('半导体 订单','叙事关注 分母'),('中芯国际 设备','历史相似 因果边频率')],1):
        tool=ResearchTools(docs,scope,'keyword-demo-'+str(n),INDEX)
        examples.append({'evidence_query':q,'method_query':mq,'evidence':tool.search_evidence(q,platform='news',limit=3),'methods':tool.search_methods(mq,limit=3),
                         'model_answer':None,'semantic_relevance_labels':None})
    old=ResearchTools(docs,{**scope,'as_of':'2026-10-09T21:00:00+08:00'},'historical-demo',INDEX).search_evidence('半导体',include_unknown_time=True)
    unknown=ResearchTools(docs,scope,'quarantine-demo',INDEX).search_evidence('半导体',platform='weibo',include_unknown_time=True)
    out={'created_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),'scope':scope,'index_manifest':store.manifest,
         'selected_real_news_documents':20,'known_document_quotes_verified':sum(x['quote_matches_original_body'] for x in cases),
         'known_title_lookup_coverage_top10':sum(x['known_document_rank_in_top10'] is not None for x in cases),
         'title_lookup_not_semantic_accuracy':True,'cases':cases,'free_keyword_examples':examples,
         'historical_cutoff_example':old,'unknown_time_example':unknown,
         'accepted_chinese_gold':0,'model_calls':0,'harness_end_to_end_verified':False,'A_S_G_enabled':False}
    artifact=ROOT/'artifacts/retrieval';artifact.mkdir(parents=True,exist_ok=True)
    (artifact/'20篇真实新闻检索演示.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    esc=html.escape
    cards=[]
    for case in cases:
        r=case['recovered_passage'];q=r['citation'];url=r['url']
        cards.append('<article><h3>'+str(case['case_id'])+'. '+esc(r['title'])+'</h3><p>'+esc(r['origin_source'])+' · 发布时间 '+esc(r['published_at'])+'<br>保存/可得时间 '+esc(r['available_at'])+'</p><blockquote>'+esc(q['quote'])+'</blockquote><p><a href="'+esc(url,quote=True)+'" target="_blank" rel="noopener noreferrer">查看原始来源</a> · 标题检索位置 '+str(case['known_document_rank_in_top10'])+'</p><details><summary>原文版本与引用位置</summary><pre>'+esc(json.dumps({'id':r['item_id'],'hash':r['body_hash'],'start':q['start'],'end':q['end'],'basis':r['etf_link_basis']},ensure_ascii=False,indent=2))+'</pre></details></article>')
    free=[]
    for ex in examples:
        free.append('<article><h3>关键词：'+esc(ex['evidence_query'])+'</h3><p>新闻匹配数 '+str(ex['evidence']['matched_unique_items'])+'</p>'+''.join('<p>'+esc(x['title'])+'</p><blockquote>'+esc(x['citation']['quote'])+'</blockquote>' for x in ex['evidence']['items'])+'<h4>方法检索：'+esc(ex['method_query'])+'</h4>'+''.join('<p>'+esc(x['title'])+'<br>'+esc(x['kind'])+' · '+esc(str(x['provenance'].get('pdf_pages','项目规则')))+'</p>' for x in ex['methods']['items'])+'</article>')
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>叙事雷达：本地证据检索演示</title><style>body{max-width:1000px;margin:auto;padding:30px;font:17px/1.7 system-ui;background:#f5f6fa;color:#17233b}article{background:white;border:1px solid #dce2ec;border-radius:12px;padding:20px;margin:22px 0}blockquote{margin:10px 0;padding:14px;border-left:4px solid #527bd7;background:#f3f6fc;white-space:pre-wrap}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}small{color:#53627b}a{color:#245fa9}</style><h1>叙事雷达：本地证据检索演示</h1><p>ETF：159995.SZ；对照510300.SH。新闻库105份保存正文，方法库175项用途审阅卡＋19个项目规则章节。</p><p>新闻截止：'''+esc(scope['as_of'])+'<br>方法快照截止：'+esc(scope['method_as_of'])+'''</p><p>此页显示实际离线检索和引用定位，没有生成模型答案。候选ETF关联、事实真伪和中文语义仍待验证。方法卡引用为审阅摘要，论文原文另按页锚查看。</p><h2>五组关键词检索示例</h2>'''+''.join(free)+'''<h2>20篇真实新闻的版本与原文定位</h2><p>按文档ID哈希排序选择长度≥200字的20个不同正文，标题用于已知文档定位，不是独立语义检索准确率评价。</p>'''+''.join(cards)+'''<h2>时间与覆盖</h2><p>早于首次采集的历史截止检索返回'''+str(old['returned'])+'项；排除'+str(old['excluded'])+'。微博两条缺精确发布时间，只在隔离选项下显示。当前平台实际为新闻100、雪球3、微博2，X和小红书未有正文。</p></html>'
    (artifact/'检索演示.html').write_text(page,encoding='utf-8')
    print(json.dumps({'real_news_cases':20,'quotes_verified':out['known_document_quotes_verified'],'known_title_lookup_top10':out['known_title_lookup_coverage_top10'],'historical_returned':old['returned'],'model_calls':0,'report':str(artifact/'检索演示.html')},ensure_ascii=False))


if __name__=='__main__':main()
