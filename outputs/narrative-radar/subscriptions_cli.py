"""Manual, local source management and excerpt briefs; no scheduler/model calls."""
import argparse
import json
from pathlib import Path

from backend.subscriptions.store import SubscriptionStore, brief_text

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / '.private-subscriptions/subscriptions.sqlite'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--db', type=Path, default=DEFAULT_DB)
    commands = p.add_subparsers(dest='command', required=True)
    add = commands.add_parser('add')
    add.add_argument('--name', required=True)
    add.add_argument('--kind', choices=['blog', 'podcast', 'newsletter', 'wechat', 'other'], required=True)
    input_mode = add.add_mutually_exclusive_group(required=True)
    input_mode.add_argument('--url')
    input_mode.add_argument('--import-only', action='store_true')
    add.add_argument('--tags', nargs='*', default=[])
    add.add_argument('--brief-only', action='store_true')
    commands.add_parser('list')
    for operation in ['refresh', 'import', 'pause', 'resume']:
        op = commands.add_parser(operation)
        op.add_argument('--source-id', required=True)
        if operation == 'import':
            op.add_argument('--file', type=Path, required=True)
    digest = commands.add_parser('digest')
    digest.add_argument('--cadence', choices=['daily', 'weekly'], default='daily')
    digest.add_argument('--as-of')
    digest.add_argument('--output', type=Path)
    a = p.parse_args()
    store = SubscriptionStore(a.db)
    try:
        if a.command == 'add':
            result = store.add(a.name, a.kind, a.url, a.tags, use_narrative=not a.brief_only)
        elif a.command == 'list':
            result = store.list()
        elif a.command == 'refresh':
            result = store.refresh(a.source_id)
        elif a.command == 'import':
            if a.file.stat().st_size > 2_000_000:
                raise ValueError('订阅文件超过2MB上限')
            result = store.ingest(a.source_id, a.file.read_bytes())
        elif a.command in {'pause', 'resume'}:
            result = store.pause(a.source_id, a.command == 'pause')
        else:
            result = store.digest(a.cadence, a.as_of)
            if a.output:
                a.output.parent.mkdir(parents=True, exist_ok=True)
                with a.output.open('x', encoding='utf8') as f:
                    f.write(brief_text(result))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except ValueError as e:
        p.exit(1, str(e) + '\n')
    except OSError:
        p.exit(1, '本地文件操作失败，请检查文件路径或写入权限。\n')


if __name__ == '__main__':
    main()
