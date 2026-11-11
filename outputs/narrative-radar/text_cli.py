"""Offline prototype commands; no model credentials required."""
import argparse
import json
from pathlib import Path
from backend.text.corpus import load_corpus
from backend.text.contracts import validate_extraction
from backend.text.tools import TextTools

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description='叙事雷达文字模块：本地检索/原文校验')
    parser.add_argument('--scope', type=Path, default=ROOT/'config/text_scope.json')
    parser.add_argument('--corpus', type=Path, default=ROOT/'data/text/documents.jsonl')
    commands = parser.add_subparsers(dest='command', required=True)
    search = commands.add_parser('search')
    search.add_argument('query'); search.add_argument('--platform', default='all')
    search.add_argument('--limit', type=int, default=5)
    search.add_argument('--include-unknown-time', action='store_true')
    search.add_argument('--session', default='local-demo')
    validate = commands.add_parser('validate')
    validate.add_argument('candidate', type=Path)
    args = parser.parse_args()
    scope = json.loads(args.scope.read_text(encoding='utf-8'))
    documents = load_corpus(args.corpus)
    if args.command == 'search':
        result = TextTools(documents, scope, args.session).search_documents(args.query, args.platform, args.limit, args.include_unknown_time)
    else:
        proposed = json.loads(args.candidate.read_text(encoding='utf-8'))
        result = validate_extraction(proposed, documents[proposed['doc_id']], scope)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
