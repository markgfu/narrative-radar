"""Import host-recorded visible DOM captures; no network or account secrets."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import uuid

from backend.adapters.xiaohongshu_browser import normalize, metadata_view

ROOT = Path(__file__).resolve().parent


def intake(path, recorded_at=None, output_root=ROOT):
    if path.stat().st_size > 2_000_000:
        raise ValueError('Bounded2MB local capture required')
    raw = path.read_bytes()
    packets = json.loads(raw)
    if not isinstance(packets, list) or not 0 < len(packets) <= 3:
        raise ValueError('One to three observed notes required')
    stamp = recorded_at or datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='microseconds')
    rid = 'xiaohongshu-browser-' + uuid.uuid4().hex[:12]
    records, reports = [], []
    for packet in packets:
        note, comments, report = normalize(packet, stamp)
        records += [note, *comments]
        reports.append(report)
    if len({r['record_id'] for r in records}) != len(records):
        raise ValueError('Duplicate observation identity across batch')
    private = output_root / '.private-social' / rid
    out = output_root / 'data/acquisition' / rid
    private.mkdir(parents=True)
    out.mkdir(parents=True)
    (private / 'normalized_records.jsonl').write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in records), encoding='utf8')
    # Re-serialize observed fields rather than persisting any incidental access tokens.
    (private / 'captured_text.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf8')
    (out / 'records_metadata.jsonl').write_text(''.join(json.dumps(metadata_view(x), ensure_ascii=False) + '\n' for x in records), encoding='utf8')
    manifest = {'run_id': rid, 'capture_recorded_at': stamp, 'input_sha256': sha256(raw).hexdigest(),
                'mode': 'browser_dom_capture_intake_not_authenticated_API_collector',
                'notes': len(packets), 'comment_rows': len(records) - len(packets),
                'time_complete_records': sum(any(r[k] is not None for k in ['published_at', 'edited_at', 'commented_at']) for r in records),
                'day_resolved_records': sum(r['displayed_date'] is not None for r in records),
                'quote_eligible_records': 0, 'coverage': 'bounded_purposive_search_not_fixed_daily_panel',
                'reports': reports, 'corpus_advanced': False, 'model_calls': 0}
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    return manifest


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--capture', type=Path, required=True)
    a = p.parse_args()
    try:
        print(json.dumps(intake(a.capture), ensure_ascii=False, indent=2))
    except (ValueError, TypeError, KeyError, OSError):
        p.exit(1, '浏览器采集字段、原文长度或评论关系未通过校验；未接入原研究库。\n')


if __name__ == '__main__':
    main()
