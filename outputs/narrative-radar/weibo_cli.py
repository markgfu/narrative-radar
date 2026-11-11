"""Manual first-page Weibo search, one author and one comment page; no background jobs."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from backend.adapters.akshare_source import now
from backend.adapters.weibo_source import settings,WeiboClient,flatten_mblogs,normalize_post,normalize_comment
from backend.adapters.weibo_desktop import parse_search_cards

ROOT=Path(__file__).resolve().parent


def desktop_probe(cookie,keywords):
    sid='weibo-desktop-'+now()[:10].replace('-','')+'-'+uuid4().hex[:10]
    folder=ROOT/'data/acquisition'/sid;folder.mkdir(parents=True)
    client=WeiboClient(cookie,ROOT/'.private-social'/sid)
    records={};coverage=[];versions=[]
    for keyword in keywords:
        text,rec=client.fetch('https://s.weibo.com/weibo',{'q':keyword,'page':1},kind='page')
        entry={'keyword':keyword,'page':1,'sort':'default_rank','request_id':rec['request_id'],'status':rec['status'],'returned_cards':None}
        if text is not None:
            rows=parse_search_cards(text,rec)[:20]
            entry.update(status='parsed_cards' if rows else 'no_verified_cards_unknown_coverage',returned_cards=len(rows))
            for row in rows:
                row['query']=keyword
                versions.append(dict(row))
                records[row['post_id']]=row
        coverage.append(entry)
    report={'snapshot_id':sid,'route':'desktop_search_only','login_configured':bool(cookie),'requests':client.requests,
        'coverage':coverage,'unique_posts':len(records),'complete_text_posts':sum(x['body_complete'] for x in records.values()),
        'full_year_times':sum(x['published_at'] is not None for x in records.values()),
        'quote_eligible_posts':sum(x['quote_eligible'] for x in records.values()),
        'author_and_comment_API':'not_attempted_after_known_desktop_API403; requires_separate_allowed_endpoint_validation',
        'A_S_G_enabled':False,'frozen_corpus_modified':False}
    (folder/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'posts.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in records.values()),encoding='utf-8')
    (folder/'post_versions.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in versions),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('snapshot_id','route','unique_posts','complete_text_posts','full_year_times','quote_eligible_posts')},ensure_ascii=False))
    print(str(folder))


def probe(cookie,authors,keywords):
    sid='weibo-'+now()[:10].replace('-','')+'-'+uuid4().hex[:10]
    folder=ROOT/'data/acquisition'/sid;folder.mkdir(parents=True)
    client=WeiboClient(cookie,ROOT/'.private-social'/sid)
    docs,comments,versions={},[],[]
    report={'snapshot_id':sid,'started_at':now(),'login_configured':bool(cookie),'requests':client.requests,
      'coverage':[],'rejected':[],'sampling':'first_page_default_rank_two_queries_one_author_one_comment_page_not_daily_panel',
      'A_S_G_enabled':False,'frozen_corpus_modified':False,'author_selection':'configured_first_or_first_search_author',
      'comments_sort':'provider_hotflow_not_chronological_or_complete'}
    found_authors=list(authors)

    def save():
        report.update(unique_posts=len(docs),comment_records=len(comments),
           complete_text_posts=sum(d['body_complete'] for d in docs.values()),
           dated_posts=sum(d['published_at'] is not None for d in docs.values()),
           quote_eligible_posts=sum(d['quote_eligible'] for d in docs.values()),
           quote_eligible_comments=sum(d['quote_eligible'] for d in comments))
        (folder/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        for name,rows in (('posts',docs.values()),('comments',comments),('post_versions',versions)):
            (folder/(name+'.jsonl')).write_text(''.join(json.dumps(d,ensure_ascii=False)+'\n' for d in rows),encoding='utf-8')

    def capture(post,rec,origin):
        try:
            doc=normalize_post(post,rec,origin);versions.append(dict(doc))
            if not doc['body_complete']:
                data,more=client.extend(doc['post_id'])
                body=data.get('data',{}).get('longTextContent') if isinstance(data,dict) and isinstance(data.get('data'),dict) else None
                if isinstance(body,str) and body:
                    expanded=normalize_post(post,more,'long_text_detail',body)
                    expanded['list_version_request_id']=doc['request_id'];versions.append(dict(expanded));doc=expanded
                else:doc['full_text_attempt_status']=more['status']
            if doc['published_at'] is None:
                data,more=client.detail(doc['post_id'])
                more_post=data.get('data') if isinstance(data,dict) else None
                if isinstance(more_post,dict) and str(more_post.get('id'))==doc['post_id']:
                    fresh=normalize_post(more_post,more,'post_detail');versions.append(dict(fresh))
                    if fresh['published_at'] and fresh['body_complete']:doc=fresh
            doc['retrieval_associations']=[origin]
            old=docs.get(doc['post_id'])
            if old:doc['retrieval_associations']=list(dict.fromkeys(old['retrieval_associations']+doc['retrieval_associations']))
            docs[doc['post_id']]=doc
            user=post.get('user') or {}
            if not authors and isinstance(user,dict) and user.get('id') and not found_authors:found_authors.append(str(user['id']))
        except (ValueError,TypeError) as exc:
            report['rejected'].append({'request_id':rec['request_id'],'reason':str(exc)})
        save()

    for keyword in keywords:
        data,rec=client.search(keyword)
        coverage={'kind':'keyword_search','keyword':keyword,'page':1,'sort':'default_rank','status':rec['status'],'request_id':rec['request_id'],'returned_posts':None}
        if data is not None:
            try:
                rows=flatten_mblogs(data)[:8]
                coverage.update(status='ok' if rows else 'verified_empty_cards',returned_posts=len(rows))
                for post in rows:capture(post,rec,'search:'+keyword)
            except ValueError:coverage['status']='invalid_cards_schema'
        report['coverage'].append(coverage);save()
    if found_authors:
        data,rec=client.author(found_authors[0])
        coverage={'kind':'author_timeline','page':1,'status':rec['status'],'request_id':rec['request_id'],'returned_posts':None}
        if data is not None:
            try:
                rows=flatten_mblogs(data)[:5];coverage.update(returned_posts=len(rows),status='ok' if rows else 'verified_empty_cards')
                for post in rows:capture(post,rec,'author_exploratory')
            except ValueError:coverage['status']='invalid_cards_schema'
        report['coverage'].append(coverage);save()
    comment_target=next((d for d in docs.values() if d['replies'] is not None and d['replies']>0),None)
    if comment_target:
        data,rec=client.comments(comment_target['post_id'])
        coverage={'kind':'comments','parent_post_id':comment_target['post_id'],'status':rec['status'],'request_id':rec['request_id'],'returned_comments':None}
        wrapper=data.get('data') if isinstance(data,dict) else None
        if isinstance(wrapper,dict) and isinstance(wrapper.get('data'),list):
            rows=wrapper['data'][:10];coverage.update(status='ok' if rows else 'verified_empty',returned_comments=len(rows),next_cursor=wrapper.get('max_id'))
            for comment in rows:
                try:comments.append(normalize_comment(comment,comment_target['post_id'],rec))
                except (ValueError,TypeError) as exc:report['rejected'].append({'request_id':rec['request_id'],'reason':str(exc)})
        elif data is not None:coverage['status']='invalid_comment_schema'
        report['coverage'].append(coverage);save()
    report.update(finished_at=now(),request_status_counts=dict(Counter(x['status'] for x in client.requests)),
                  missing_config=['weibo.cookie_or_WEIBO_COOKIE'] if not cookie else [])
    save()
    print(json.dumps({k:report[k] for k in ('snapshot_id','login_configured','unique_posts','complete_text_posts','dated_posts','comment_records','quote_eligible_posts','quote_eligible_comments','request_status_counts','missing_config')},ensure_ascii=False))
    print(str(folder))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=('status','probe'))
    parser.add_argument('--route',choices=('desktop','mobile'),default='desktop')
    args=parser.parse_args()
    try:cookie,authors,keywords=settings(ROOT/'config/weibo.local.json')
    except (ValueError,TypeError):raise SystemExit('Invalid local config; contents withheld')
    if args.command=='status':print(json.dumps({'cookie_configured':bool(cookie),'author_count':len(authors),'network_checked':False}))
    elif args.route=='desktop':desktop_probe(cookie,keywords)
    else:probe(cookie,authors,keywords)
