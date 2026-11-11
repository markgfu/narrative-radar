"""Read immutable text versions, without crawling or inferring missing dates."""
import hashlib
import json
import re
from pathlib import Path
from backend.domain.schemas import parse_aware


def digest(body):
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def load_corpus(path):
    documents = {}
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        if row['doc_id'] in documents:
            raise ValueError('Duplicate document id')
        if digest(row['body']) != row['body_hash']:
            raise ValueError('Body hash mismatch: ' + row['doc_id'])
        if digest(re.sub(r'\s+', '', row['body'])) != row['dedup_hash']:
            raise ValueError('Dedup hash mismatch')
        for key in ('published_at', 'available_at', 'ingested_at'):
            if row[key] is not None:
                parse_aware(row[key])
        if parse_aware(row['available_at']) != parse_aware(row['ingested_at']):
            raise ValueError('Prototype uses conservative first-capture availability')
        documents[row['doc_id']] = row
    return documents


def eligible_at(document, as_of, include_unknown_time=False):
    cutoff = parse_aware(as_of)
    if parse_aware(document['available_at']) > cutoff:
        return False, 'not_yet_captured'
    if document['published_at'] is None:
        return (True, 'unknown_time_quarantine') if include_unknown_time else (False, 'unknown_publication_time')
    if parse_aware(document['published_at']) > cutoff:
        return False, 'published_after_cutoff'
    return True, 'observed_by_cutoff'
