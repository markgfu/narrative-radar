"""Display separately reviewed research cards; retain original model output."""
from hashlib import sha256
import json
from pathlib import Path
import re

from backend.domain.schemas import QuoteSpan, parse_aware
from backend.retrieval.store import canonical


def latest_review(root, catalogue, narrative_id):
    current = catalogue.frozen(narrative_id)
    directory = Path(root)/'.private-social/product-answer-reviews'
    cards = []
    for path in directory.glob('*.json'):
        card = json.loads(path.read_text(encoding='utf8'))
        if card['narrative_id'] != narrative_id: continue
        run_id = card['run_id']
        if not re.fullmatch(r'harness-[a-f0-9]{12}',run_id): raise ValueError('Invalid model run identity')
        run = Path(root)/'.private-social/product-harness'/run_id
        raw = (run/'answer.json').read_bytes()
        if sha256(raw).hexdigest() != card['original_answer_sha256']:
            raise ValueError('Original model answer changed')
        report = json.loads((run/'report.json').read_text(encoding='utf8'))
        snapshot = json.loads((run/'catalog_snapshot.json').read_text(encoding='utf8'))
        if ('error' in report or not report['validation']['exact_quote_checks_passed']
                or not report['validation'].get('market_context_matched')):
            raise ValueError('Reviewed card needs validated originals and market scope')
        if (card['dataset_id'] != current['dataset_id']
                or card['record_hash'] != sha256(canonical(current['record']).encode()).hexdigest()
                or card['record_hash'] != sha256(canonical(snapshot['record']).encode()).hexdigest()):
            continue  # Retain the old card privately; don't present it as current.
        answer = json.loads(raw)
        for citation in answer['evidence_citations']:
            document = catalogue.documents[citation['item_id']]
            if citation['body_hash'] != document['body_hash'] or citation['url'] != document['url']:
                raise ValueError('Card citation original changed')
            QuoteSpan(**{k:citation[k] for k in ('quote','start','end')}).validate_against(document['body'])
        cards.append({**card,'evidence_citations':answer['evidence_citations'],
                      'human_scope':answer['human_scope'],'human_gold':False})
    if not cards: return {'card':None}
    return {'card':max(cards,key=lambda c:parse_aware(c['reviewed_at']))}
