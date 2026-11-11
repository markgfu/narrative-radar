"""Official read route: status is free; probe makes at most one explicitly enabled read."""
import argparse
import json
from pathlib import Path
import uuid

from backend.adapters.x_api import XApiClient, normalize, now, settings
from backend.adapters.x_browser import metadata_view

ROOT = Path(__file__).resolve().parent


def status(path):
    token, paid, profile = settings(path)
    return {'config_path': str(path.resolve()), 'bearer_token_configured': bool(token),
            'allow_paid_reads': paid, 'api_field_profile': profile,
            'status_command_verifies_live_API': False, 'status_command_api_calls': 0,
            'read_route_implemented': True}


def probe(path, kind, value, output_root=ROOT):
    token, paid, profile = settings(path)
    rid = 'x-api-' + uuid.uuid4().hex[:12]
    client = XApiClient(token, paid, profile, output_root / '.private-social' / rid / 'response')
    payload, request = client.lookup(value) if kind == 'lookup' else client.recent(value)
    records, rejected, returned_posts = [], 0, 0
    users = {}
    if payload:
        includes = payload.get('includes')
        includes = includes if isinstance(includes, dict) else {}
        for user in includes.get('users', []):
            if isinstance(user, dict) and isinstance(user.get('id'), str):
                users[user['id']] = user
        rows = payload.get('data')
        rows = rows if isinstance(rows, list) else [rows] if isinstance(rows, dict) else []
        returned_posts = len(rows)
        if len(rows) > 10:
            raise ValueError('Provider response exceeds bounded post batch')
        for row in rows:
            try:
                records.append(normalize(row, users, request['captured_at'], profile))
            except (ValueError, TypeError, KeyError):
                rejected += 1
    if len({r['post_id'] for r in records}) != len(records):
        raise ValueError('Duplicate API status identity in response')
    private = output_root / '.private-social' / rid
    private.mkdir(parents=True, exist_ok=True)
    (private / 'normalized_records.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records), encoding='utf8')
    out = output_root / 'data/acquisition' / rid
    out.mkdir(parents=True)
    (out / 'records_metadata.jsonl').write_text(''.join(json.dumps(metadata_view(r), ensure_ascii=False) + '\n' for r in records), encoding='utf8')
    m = {'run_id': rid, 'recorded_at': now(), 'request': request, 'kind': kind, 'posts': len(records),
         'rejected_records': rejected, 'author_resources_in_response': len(users),
         'post_resources_in_response': returned_posts,
         'quote_eligible_records': 0, 'corpus_advanced': False, 'model_calls': 0,
         'billing_status': 'no_request' if request['api_calls'] == 0 else 'actual_billing_check_Developer_Console',
         'schema_live_validation': 'pending_review' if records else 'not_validated',
         'estimated_read_usd_at_20261013_doc_rates': returned_posts * .005 + len(users) * .01 if payload is not None else 0 if request['api_calls'] == 0 else None,
         'estimated_price_is_not_an_invoice_or_monthly_cap': True,
         'pagination': 'one_response_only_not_complete_panel',
         'next_token_present': bool(payload and isinstance(payload.get('meta'), dict) and payload['meta'].get('next_token'))}
    (out / 'manifest.json').write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding='utf8')
    return m


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--config', type=Path, default=ROOT / 'config/x.local.json')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    q = sub.add_parser('probe')
    q.add_argument('--kind', choices=['lookup', 'recent'], required=True)
    q.add_argument('--value', required=True)
    args = p.parse_args()
    print(json.dumps(status(args.config) if args.command == 'status' else probe(args.config, args.kind, args.value), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
