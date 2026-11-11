"""Recover public account/reference fields from already captured private entities.

No network, URL inference, real-person verification or belief inference. The
frozen corpus remains unchanged. Provider references do not imply endorsement.
"""
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.domain.schemas import parse_aware


def read_entity(path, expected_hash):
    if not re.fullmatch(r'[a-f0-9]{64}', expected_hash or ''):
        raise ValueError('Response hash required')
    raw = Path(path).read_bytes()
    if len(raw) > 10 * 1024 * 1024 or sha256(raw).hexdigest() != expected_hash:
        raise ValueError('Original response changed or oversized')
    return json.loads(raw)


def pointer(entity, value):
    if not isinstance(value, str) or not value.startswith('/') or len(value) > 3000:
        raise ValueError('Provider JSON pointer required')
    for key in value.split('/')[1:]:
        key = key.replace('~1', '/').replace('~0', '~')
        entity = entity[int(key)] if isinstance(entity, list) else entity[key]
    return entity


def identity(value):
    value = str(value) if value is not None else ''
    return value if re.fullmatch(r'[1-9]\d{0,19}', value) else None


def account(platform, raw_id):
    return sha256((platform + ':' + raw_id).encode()).hexdigest() if raw_id else None


def check_original(doc, normalized):
    if (doc['body_hash'] != normalized['body_hash'] or doc['body'] != normalized['body']
            or doc['url'] != normalized['url']
            or parse_aware(doc['published_at']) != parse_aware(normalized['published_at'])):
        raise ValueError('Provider text/version/date/source differs')


def x_entity(doc, obj, captured_at, proof):
    from backend.adapters.x_twscrape import normalize
    normalized = normalize(obj, captured_at, proof['json_pointer'])
    check_original(doc, normalized)
    user = ((obj.get('core') or {}).get('user_results') or {}).get('result') or (obj.get('author_results') or {}).get('result') or {}
    ids = {v for v in (identity((obj.get('legacy') or {}).get('user_id_str')), identity(user.get('rest_id'))) if v}
    if len(ids) > 1:
        raise ValueError('Provider author identities conflict')
    if doc.get('author_id') and doc['author_id'] != normalized['author_id']:
        raise ValueError('Stored author differs from response')
    refs = []
    for kind, key, legacy_key in [('quoted_post', 'quoted_status_result', 'quoted_status_id_str'),
                                  ('reposted_post', 'retweeted_status_result', 'retweeted_status_id_str')]:
        embedded = ((obj.get('legacy') or {}).get(key) or obj.get(key) or {}).get('result') or {}
        if embedded.get('__typename') == 'TweetWithVisibilityResults':
            embedded = embedded.get('tweet') or {}
        post_ids = {v for v in (identity(embedded.get('rest_id') or (embedded.get('legacy') or {}).get('id_str')),
                               identity((obj.get('legacy') or {}).get(legacy_key))) if v}
        if len(post_ids) > 1:
            raise ValueError('Referenced post identities conflict')
        post_id = next(iter(post_ids)) if post_ids else None
        if post_id:
            refs.append({'kind': kind, 'platform': 'x', 'post_id': post_id})
    if normalized['in_reply_to_status_id']:
        refs.append({'kind': 'reply_to', 'platform': 'x', 'post_id': normalized['in_reply_to_status_id']})
    return {'status': 'raw_provider_fields_recovered', 'account_key': account('x', normalized['author_id']),
            'identity_scope': 'platform_account_not_real_person_or_independent_origin',
            'references': refs, 'references_are_endorsement': False, 'proof': proof}


def recover(root, doc):
    root = Path(root).resolve()
    platform = doc['platform']
    result = {'doc_id': doc['doc_id'], 'body_hash': doc['body_hash'], 'platform': platform,
              'status': 'unresolved', 'account_key': None, 'references': [],
              'references_are_endorsement': False, 'independent_origin_verified': False,
              'reference_fields_scope': 'recognized_current_entity_fields_not_complete_history',
              'target_body_verified': False}
    if platform == 'x':
        snapshot = doc.get('source_snapshot', '')
        if not re.fullmatch(r'x-twscrape-[a-f0-9]{12}', snapshot):
            return result
        manifest = json.loads((root/'data/acquisition'/snapshot/'manifest.json').read_text(encoding='utf8'))
        proof = doc.get('source_proof')
        if proof:
            if proof.get('source_snapshot') != snapshot:
                raise ValueError('Proof snapshot differs')
            candidates = [proof]
        else:
            candidates = [{'response_sha256': o['response_sha256'], 'json_pointer': o['raw_json_pointer'],
                           'source_snapshot': snapshot} for o in doc.get('observations', [])]
        recovered = []
        for proof in candidates:
            request = next(r for r in manifest['requests'] if r['kind'] == 'data' and r['response_sha256'] == proof['response_sha256'])
            name = request['private_response_file']
            if not re.fullmatch(r'[A-Za-z0-9_-]+\.raw', name):
                raise ValueError('Invalid response leaf')
            entity = read_entity(root/'.private-social'/snapshot/'responses'/name, proof['response_sha256'])
            recovered.append(x_entity(doc, pointer(entity, proof['json_pointer']), request['captured_at'], proof))
        if not recovered:
            return result
        if len({r['account_key'] for r in recovered}) > 1:
            raise ValueError('Captured account observations conflict')
        return {**result, **recovered[0]}
    if platform == 'xueqiu':
        source = doc.get('source_snapshot', '')
        match = re.fullmatch(r'data/acquisition/(xueqiu-\d{8}-[a-f0-9]{10})/posts\.jsonl', source)
        if not match:
            return result
        snapshot = match[1]
        request_id = doc.get('request_id', '')
        if not re.fullmatch(r'request-\d{3}', request_id):
            raise ValueError('Invalid request identity')
        manifest = json.loads((root/'data/acquisition'/snapshot/'manifest.json').read_text(encoding='utf8'))
        request = next(r for r in manifest['requests'] if r['request_id'] == request_id)
        if request['private_snapshot'] != request_id + '.raw':
            raise ValueError('Request leaf differs')
        entity = read_entity(root/'.private-social'/snapshot/request['private_snapshot'], request['sha256'])
        from backend.adapters.xueqiu_source import normalize_post
        found = []
        def walk(obj, depth=0):
            if depth > 60:
                raise ValueError('Provider nesting too deep')
            if isinstance(obj, dict):
                if str(obj.get('id')) == doc.get('post_id', doc['doc_id'].split(':', 1)[1]):
                    normalized = normalize_post(obj, request['captured_at'], doc['fetched_from'], request_id, doc['capture_origin'])
                    if normalized['body_hash'] == doc['body_hash']:
                        check_original(doc, normalized)
                        user = obj.get('user') or {}
                        ids = {v for v in (identity(obj.get('user_id')), identity(user.get('id'))) if v}
                        if len(ids) > 1:
                            raise ValueError('Provider author identities conflict')
                        if normalized['author_hash'] != doc.get('author_hash'):
                            raise ValueError('Author hash differs')
                        ref = identity(obj.get('retweet_status_id'))
                        found.append({'status': 'raw_provider_fields_recovered', 'account_key': normalized['author_hash'],
                                      'identity_scope': 'platform_account_not_real_person_or_independent_origin',
                                      'references': [{'kind': 'provider_repost_reference', 'platform': 'xueqiu', 'post_id': ref}] if ref else [],
                                      'proof': {'source_snapshot': snapshot, 'response_sha256': request['sha256'], 'request_id': request_id}})
                for child in obj.values(): walk(child, depth + 1)
            elif isinstance(obj, list):
                for child in obj: walk(child, depth + 1)
        walk(entity)
        if not found:
            raise ValueError('Original post version not found')
        if len({r['account_key'] for r in found}) > 1:
            raise ValueError('Post account observations conflict')
        return {**result, **found[0]}
    # A publisher label or quoted company is not a recovered author account.
    return {**result, 'status': 'publisher_or_unsupported_source_not_author_account'}
