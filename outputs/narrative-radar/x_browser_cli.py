"""Bounded local import of X browser observations. No live browser/network execution."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import uuid

from backend.adapters.x_browser import metadata_view, normalize

ROOT = Path(__file__).resolve().parent


def intake(path, recorded_at=None, output_root=ROOT):
    if path.stat().st_size > 2_000_000:
        raise ValueError('Capture must fit in2MB')
    raw = path.read_bytes()
    packets = json.loads(raw)
    if not isinstance(packets, list) or not 0 < len(packets) <= 10:
        raise ValueError('One to ten browser observations required')
    stamp = recorded_at or datetime.now(timezone(timedelta(hours=8))).isoformat()
    records = [normalize(p, stamp) for p in packets]
    if len({r['record_id'] for r in records}) != len(records):
        raise ValueError('Duplicate status observations are versions, not independent posts')
    rid = 'x-browser-' + uuid.uuid4().hex[:12]
    private = output_root / '.private-social' / rid
    out = output_root / 'data/acquisition' / rid
    private.mkdir(parents=True)
    out.mkdir(parents=True)
    (private / 'normalized_records.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records), encoding='utf8')
    (out / 'records_metadata.jsonl').write_text(''.join(json.dumps(metadata_view(r), ensure_ascii=False) + '\n' for r in records), encoding='utf8')
    m = {'run_id': rid, 'recorded_at': stamp, 'mode': 'public_browser_text_intake',
         'posts': len(records), 'reply_context_records': sum(bool(r['thread_context_id']) for r in records),
         'source_timestamp_records': sum(bool(r['published_at']) for r in records),
         'quote_eligible_records': 0, 'sampling': 'host_selected_public_details_not_fixed_daily_panel',
         'all_replies_coverage': 'not_verified',
         'input_sha256': sha256(raw).hexdigest(), 'model_calls': 0, 'corpus_advanced': False,
         'api_calls': 0, 'api_spend': 0, 'analysis_scope': 'visible_text_only'}
    (out / 'manifest.json').write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding='utf8')
    return m


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--capture', type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(intake(args.capture), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
