"""Manual diagnostic using the same adapters and receipts as the workbench."""
import argparse
import json
from pathlib import Path
from uuid import uuid4
from backend.adapters.public_discussion import PROVIDERS
from backend.product.public_sources import PublicSources

ROOT = Path(__file__).resolve().parent

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('provider', choices=[*PROVIDERS, 'all', 'history'])
    parser.add_argument('--parameter', default='')
    args = parser.parse_args()
    service = PublicSources(path=ROOT / '.private-social/narrative-tracking/public-sources.sqlite')
    if args.provider == 'history':
        result = service.history('__probe__')
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for name in PROVIDERS if args.provider == 'all' else [args.provider]:
            result = service.collect('__probe__', 0, name, args.parameter, 'cli-' + uuid4().hex)
            # Console never includes raw bodies or market descriptions.
            print(json.dumps({k: v for k, v in result['run'].items() if k not in ('documents', 'markets')}, ensure_ascii=False))
