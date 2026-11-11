"""Recover saved source versions for a personal clip; URLs never execute."""
from hashlib import sha256


def source_resolver(view, headlines, tracking):
    def resolve(selection):
        if not isinstance(selection, dict):
            raise ValueError('需要明确的已保存来源')
        kind = selection.get('kind')
        if kind == 'subscription' and set(selection) == {'kind', 'id', 'version_id'}:
            detail = headlines.detail(kind, selection['id'], selection['version_id'])
            doc = detail['sources'][0]
            doc = {**doc, 'body_kind': doc.get('body_kind') or 'saved_feed_text',
                   'feed_kind': detail['entry'].get('feed_kind'),
                   'selection': dict(selection)}
        elif kind == 'evidence' and set(selection) == {'kind', 'id'}:
            doc = {**view.document(selection['id']), 'selection': dict(selection)}
        elif kind == 'tracking' and set(selection) == {'kind', 'id', 'evidence_id', 'scan_id'}:
            doc = {**tracking.document(selection['id'], selection['evidence_id'], selection['scan_id'])['document'],
                   'selection': dict(selection)}
        else:
            raise ValueError('来源对象或版本不明确')
        if doc.get('platform') == 'personal_note' or doc.get('source_kind') == 'personal_discovery_seed_not_market_document':
            raise ValueError('个人随记不能再次包装成外部原文')
        body = doc.get('body')
        if not isinstance(body, str) or not body or sha256(body.encode('utf8')).hexdigest() != doc.get('body_hash'):
            raise ValueError('来源文字与版本校验不一致')
        return doc
    return resolve
