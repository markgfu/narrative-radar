"""Append a date-only review of a frozen XHS capture. No network or model calls."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import uuid

from backend.adapters.xiaohongshu_browser import metadata_view
from backend.adapters.xiaohongshu_dates import resolve_display_date
from backend.domain.schemas import parse_aware

ROOT = Path(__file__).resolve().parent


def supplement(base_run, rule_path, *, output_root=ROOT, reviewed_at=None):
    if not re.fullmatch(r'xiaohongshu-browser-[0-9a-f]{12}', base_run):
        raise ValueError('Expected original browser capture run ID')
    source = output_root / '.private-social' / base_run / 'normalized_records.jsonl'
    original = source.read_bytes()
    records = [json.loads(line) for line in original.decode('utf8').splitlines()]
    if not 0 < len(records) <= 100:
        raise ValueError('Bounded local review required')
    raw_rule = rule_path.read_bytes()
    if len(raw_rule) > 128_000:
        raise ValueError('Bounded review rule required')
    rule = json.loads(raw_rule)
    required = {'rule_id', 'status', 'surface', 'reference_year', 'omitted_year_policy', 'record_kinds', 'verified_at'}
    optional = {'reference_timezone_context', 'availability_basis', 'scope', 'unmarked_note_date_policy',
                'editing_policy', 'evidence', 'relative_dates', 'notes'}
    if (not isinstance(rule, dict) or not required.issubset(rule)
            or set(rule) - required - optional or rule['status'] != 'sample_verified'
            or rule['surface'] != 'xiaohongshu_web_detail'
            or rule['omitted_year_policy'] != 'reference_calendar_year'
            or type(rule['reference_year']) is not int
            or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', str(rule['rule_id']))):
        raise ValueError('Expected a dedicated reviewed web date rule, not an account configuration')
    parse_aware(rule['verified_at'])
    stamp = reviewed_at or datetime.now(timezone(timedelta(hours=8))).isoformat()
    rid = 'xiaohongshu-dates-' + uuid.uuid4().hex[:12]
    enriched = []
    for record in records:
        if sha256(record['body'].encode('utf8')).hexdigest() != record['body_hash']:
            raise ValueError('Original body integrity mismatch')
        dates = resolve_display_date(record['publication_raw'], record['capture_recorded_at'],
                                     record['kind'], rule, stamp)
        enriched.append({**record, **dates, 'date_parent_run': base_run,
                         'date_parent_record_id': record['record_id'],
                         'date_review_id': rid, 'analysis_scope': 'visible_text_only',
                         'media_processing_status': 'excluded_by_user_request',
                         'quote_eligible': False, 'metric_eligible': False})
    out = output_root / 'data/acquisition' / rid
    private = output_root / '.private-social' / rid
    out.mkdir(parents=True)
    private.mkdir(parents=True)
    (private / 'normalized_records.jsonl').write_text(
        ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in enriched), encoding='utf8')
    (out / 'records_metadata.jsonl').write_text(
        ''.join(json.dumps(metadata_view(r), ensure_ascii=False) + '\n' for r in enriched), encoding='utf8')
    (out / 'rule.json').write_bytes(raw_rule)
    manifest = {
        'run_id': rid, 'base_run': base_run, 'reviewed_at': stamp,
        'source_snapshot_sha256': sha256(original).hexdigest(),
        'rule_sha256': sha256(raw_rule).hexdigest(), 'rule_id': rule['rule_id'],
        'records': len(enriched), 'day_resolved_records': sum(bool(r['displayed_date']) for r in enriched),
        'inferred_year_records': sum(bool(r['date_rule_id']) for r in enriched),
        'published_date_records': sum(bool(r['published_date']) for r in enriched),
        'edited_date_records': sum(bool(r['edited_date']) for r in enriched),
        'commented_date_records': sum(bool(r['commented_date']) for r in enriched),
        'unmarked_note_date_records': sum(r['date_event_kind'] == 'note_date_unmarked' for r in enriched),
        'exact_timestamp_records': sum(any(r[k] for k in ['published_at', 'edited_at', 'commented_at']) for r in enriched),
        'original_snapshot_unchanged': source.read_bytes() == original,
        'body_versions_unchanged': all(a['body'] == b['body'] and a['body_hash'] == b['body_hash']
                                       for a, b in zip(records, enriched)),
        'analysis_scope': 'visible_text_only', 'corpus_advanced': False,
        'quote_eligible_records': 0, 'model_calls': 0,
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    return manifest


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--base-run', required=True)
    p.add_argument('--rule', type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(supplement(args.base_run, args.rule), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
