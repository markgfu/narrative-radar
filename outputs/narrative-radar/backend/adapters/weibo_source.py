"""Independent Weibo normal-session reader; no guessed publication year or full text."""
from email.utils import parsedate_to_datetime
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from backend.adapters.akshare_source import CN
from backend.adapters.xueqiu_source import XueqiuClient, plain_text, count_or_na, valid_id
from backend.domain.schemas import parse_aware

VERSION='weibo-reader-v0.1'


def settings(path):
    data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    cookie=os.environ.get('WEIBO_COOKIE') or data.get('cookie','')
    if not isinstance(cookie,str) or '\n' in cookie or '\r' in cookie:
        raise ValueError('Cookie must be single-line')
    authors=data.get('author_ids',[])
    keywords=data.get('keywords',['159995','半导体ETF'])
    if not isinstance(authors,list) or len(authors)>5:
        raise ValueError('At most five author ids')
    if not isinstance(keywords,list) or not 1<=len(keywords)<=2 or any(not isinstance(k,str) or not k or len(k)>30 for k in keywords):
        raise ValueError('One or two bounded literal queries')
    return cookie.strip(),[valid_id(x) for x in authors],keywords


def publication(value):
    if not isinstance(value,str):return None,'unknown'
    try:
        if re.search(r'\b\d{4}\b',value) and re.search(r'[+-]\d{4}',value):
            stamp=parsedate_to_datetime(value)
            if stamp.tzinfo:return stamp.astimezone(CN).isoformat(),'provider_rfc2822_seconds'
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)',value):
            return parse_aware(value).astimezone(CN).isoformat(),'provider_iso_seconds'
    except (ValueError,TypeError,OverflowError):pass
    return None,'unknown_missing_full_year_or_timezone'


def flatten_mblogs(data):
    if not isinstance(data,dict) or not isinstance(data.get('data'),dict) or not isinstance(data['data'].get('cards'),list):
        raise ValueError('No verified cards list; failure is not empty coverage')
    found=[]
    def walk(cards):
        for card in cards:
            if not isinstance(card,dict):continue
            if isinstance(card.get('mblog'),dict):found.append(card['mblog'])
            if isinstance(card.get('card_group'),list):walk(card['card_group'])
    walk(data['data']['cards'])
    return found


def normalize_post(post,rec,origin,full_text=None):
    post_id=valid_id(post.get('id') or post.get('idstr'))
    text=full_text if isinstance(full_text,str) else post.get('text')
    text=text if isinstance(text,str) else ''
    body,media=plain_text(text)
    long_flag=post.get('isLongText') if isinstance(post.get('isLongText'),bool) else None
    full=bool(body) and (isinstance(full_text,str) or long_flag is False)
    stamp,precision=publication(post.get('created_at'))
    user=post.get('user') if isinstance(post.get('user'),dict) else {}
    uid=str(user.get('id') or '')
    url='https://m.weibo.cn/detail/'+post_id
    future=bool(stamp and parse_aware(stamp)>parse_aware(rec['captured_at']))
    quoted=post.get('retweeted_status')
    return {'doc_id':'weibo:'+post_id,'post_id':post_id,'platform':'weibo','adapter_version':VERSION,
        'body':body,'body_hash':sha256(body.encode()).hexdigest(),'source_text_html_hash':sha256((text or '').encode()).hexdigest(),
        'body_complete':full,'isLongText':long_flag,'body_scope':'text_field_only_no_images_or_video',
        'body_quality':'long_text_endpoint' if isinstance(full_text,str) else 'provider_short_text' if full else 'truncation_or_flag_unknown',
        'contains_embedded_media':media,'published_at':stamp,'publication_raw':post.get('created_at'),
        'time_precision':precision,'captured_at':rec['captured_at'],'available_at':rec['captured_at'],
        'availability_basis':'first_capture_this_version','url':url,'url_basis':'documented_platform_permalink_from_returned_id',
        'author_hash':sha256(('weibo:'+uid).encode()).hexdigest() if uid else None,
        'author_category':'account_identity_not_independently_verified','request_id':rec['request_id'],'capture_origin':origin,
        'likes':count_or_na(post.get('attitudes_count')),'replies':count_or_na(post.get('comments_count')),
        'reposts':count_or_na(post.get('reposts_count')),'counts_captured_at':rec['captured_at'],
        'parent_post_id':str(quoted.get('id')) if isinstance(quoted,dict) and quoted.get('id') else None,
        'embedded_repost_present':isinstance(quoted,dict), 'quote_eligible':bool(full and stamp and not future),
        'future_publication':future,'explicit_159995_mention':'159995' in body,'metric_eligible':False,
        'relation_status':'candidate_not_accepted','annotation_status':'waiting_review'}


def normalize_comment(comment,parent,rec):
    cid=valid_id(comment.get('id') or comment.get('idstr'))
    raw_text=comment.get('text')
    body,media=plain_text(raw_text if isinstance(raw_text,str) else '')
    stamp,precision=publication(comment.get('created_at'))
    user=comment.get('user') if isinstance(comment.get('user'),dict) else {}
    uid=str(user.get('id') or '')
    unknown_truncation=comment.get('isLongText') is not False or any(x in body[-20:] for x in ('全文','展开'))
    return {'doc_id':'weibo-comment:'+cid,'platform':'weibo','record_kind':'comment','comment_id':cid,
        'parent_post_id':valid_id(parent),'parent_comment_id':str(comment.get('reply_id')) if comment.get('reply_id') else None,
        'body':body,'body_hash':sha256(body.encode()).hexdigest(),'body_complete':bool(body) and not unknown_truncation,
        'body_scope':'comment_text_field_only_unverified_subcomments','contains_embedded_media':media,
        'body_quality':'explicit_short_text_flag' if not unknown_truncation else 'unknown_comment_truncation',
        'published_at':stamp,'publication_raw':comment.get('created_at'),'time_precision':precision,
        'captured_at':rec['captured_at'],'available_at':rec['captured_at'],'availability_basis':'first_capture_this_version',
        'url':'https://m.weibo.cn/detail/'+valid_id(parent),'url_basis':'parent_post_comment_id_located_in_response',
        'author_hash':sha256(('weibo:'+uid).encode()).hexdigest() if uid else None,
        'likes':count_or_na(comment.get('like_count')),'request_id':rec['request_id'],
        'quote_eligible':bool(body and not unknown_truncation and stamp and parse_aware(stamp)<=parse_aware(rec['captured_at'])),
        'metric_eligible':False,'annotation_status':'waiting_review'}


class WeiboClient(XueqiuClient):
    def __init__(self,cookie,private_dir):
        super().__init__(cookie,private_dir,max_requests=18,timeout=10,interval=1,
            allowed_hosts=('m.weibo.cn','weibo.com','s.weibo.com'),referer='https://m.weibo.cn/')

    def fetch(self,*args,**kwargs):
        data,rec=super().fetch(*args,**kwargs)
        if rec.get('redirect_target_host')=='passport.weibo.com':
            rec['status']='auth_refresh_required'
            self.denied_hosts.add('m.weibo.cn')
            return None,rec
        if isinstance(data,dict) and data.get('ok') in (0,False):
            message=str(data.get('msg') or data.get('message') or '')
            rec['status']='auth_required' if any(x in message.lower() for x in ('登录','登陆','token','授权')) else 'provider_error_or_no_results_unverified'
            if rec['status']=='auth_required':self.denied_hosts.add('m.weibo.cn')
            return None,rec
        return data,rec

    def search(self,keyword):
        return self.fetch('https://m.weibo.cn/api/container/getIndex',
            {'containerid':'100103type=1&q='+keyword,'page_type':'searchall','page':1})

    def author(self,uid):
        return self.fetch('https://m.weibo.cn/api/container/getIndex',{'containerid':'107603'+valid_id(uid),'page':1})

    def extend(self,pid):
        return self.fetch('https://m.weibo.cn/statuses/extend',{'id':valid_id(pid)})

    def detail(self,pid):
        return self.fetch('https://m.weibo.cn/statuses/show',{'id':valid_id(pid)})

    def comments(self,pid):
        return self.fetch('https://m.weibo.cn/comments/hotflow',{'id':valid_id(pid),'mid':valid_id(pid),'max_id_type':0})
