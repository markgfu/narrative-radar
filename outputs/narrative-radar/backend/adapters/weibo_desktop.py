"""Read captured desktop search cards; missing years remain unknown. Data environment only."""
from datetime import datetime
from hashlib import sha256
import re
from urllib.parse import urlsplit,urlunsplit

from backend.adapters.akshare_source import CN
from backend.domain.schemas import parse_aware


def full_year_time(raw):
    match=re.fullmatch(r'(\d{4})年(\d{1,2})月(\d{1,2})日\s+(\d{2}):(\d{2})',raw)
    if not match:return None
    try:return datetime(*map(int,match.groups()),tzinfo=CN).isoformat()
    except ValueError:return None


def observed_permalink(href):
    if not isinstance(href,str):return None
    if href.startswith('//'):href='https:'+href
    u=urlsplit(href)
    if u.hostname!='weibo.com' or u.scheme!='https' or not re.fullmatch(r'/\d+/[A-Za-z0-9]+',u.path):return None
    return urlunsplit((u.scheme,u.netloc,u.path,'',''))


def parse_search_cards(html,rec):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    results=[]
    for card in soup.select('div.card-wrap[mid]'):
        pid=card.get('mid')
        if not re.fullmatch(r'\d+',pid or ''):continue
        nodes=[n for n in card.select('p.txt') if n.find_parent(class_='card-comment') is None]
        full=next((n for n in nodes if n.get('node-type')=='feed_list_content_full'),None)
        selected=full or next(iter(nodes),None)
        if selected is None:continue
        for ui in selected.select('[action-type="fl_fold"], [action-type="fl_unfold"], script, style'):ui.decompose()
        body=selected.get_text('',strip=False).strip()
        from_node=card.find(class_='from')
        links=from_node.find_all('a') if from_node else []
        date_node=next((a for a in links if observed_permalink(a.get('href'))),None)
        raw=date_node.get_text(strip=True) if date_node else None
        published=full_year_time(raw) if raw else None
        url=observed_permalink(date_node.get('href')) if date_node else None
        future=bool(published and parse_aware(published)>parse_aware(rec['captured_at']))
        author=card.select_one('a.name')
        uid_match=re.search(r'weibo\.com/(\d+)',author.get('href','')) if author else None
        quoted=card.find(class_='card-comment')
        quoted_node=quoted.select_one('p.txt[node-type="feed_list_content_full"]') if quoted else None
        results.append({'doc_id':'weibo:'+pid,'post_id':pid,'platform':'weibo','record_kind':'desktop_search_card',
            'source_id':'weibo_authenticated_desktop_search','body':body,'body_hash':sha256(body.encode()).hexdigest(),
            'body_complete':bool(full is not None and body),'body_scope':'expanded_search_text_field_no_images_or_video',
            'body_quality':'observed_full_content_node' if full is not None else 'search_excerpt_only',
            'published_at':published,'publication_raw':raw,
            'time_precision':'page_full_year_minute' if published else 'year_or_full_timestamp_unknown',
            'timezone_basis':'Asia_Shanghai_project_assumption_for_Chinese_page_not_API_offset',
            'captured_at':rec['captured_at'],'available_at':rec['captured_at'],'availability_basis':'first_capture_this_version',
            'url':url,'url_basis':'observed_search_card_permalink','request_id':rec['request_id'],
            'author_hash':sha256(('weibo:'+uid_match.group(1)).encode()).hexdigest() if uid_match else None,
            'author_category':'account_identity_not_independently_verified','explicit_159995_mention':'159995' in body,
            'embedded_repost_present':quoted is not None,
            'quoted_text_candidate':quoted_node.get_text(strip=True) if quoted_node else None,
            'quoted_text_time_and_source_verified':False,
            'quote_eligible':bool(full is not None and body and url and published and not future),
            'metric_eligible':False,'annotation_status':'waiting_time_and_content_review'})
    return results
