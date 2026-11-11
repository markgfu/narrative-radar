"""Build and query the offline retrieval substrate without model credentials."""
import argparse
import json
from pathlib import Path
from backend.retrieval.store import build_index,RetrievalStore,ETFS
from backend.retrieval.tools import ResearchTools
from backend.text.corpus import load_corpus

ROOT=Path(__file__).resolve().parent
WORKSPACE=ROOT.parents[1]
INDEX=ROOT/'data/retrieval/knowledge.sqlite'


def main():
    p=argparse.ArgumentParser(description='叙事雷达：本地新闻证据/已复核方法检索')
    p.add_argument('--index',type=Path,default=INDEX)
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('build')
    search=sub.add_parser('search');search.add_argument('library',choices=['evidence','methods']);search.add_argument('query')
    search.add_argument('--etf',choices=sorted(ETFS),default='159995.SZ')
    search.add_argument('--as-of',default=None);search.add_argument('--method-as-of',default=None)
    search.add_argument('--platform',default='all');search.add_argument('--source',default=None)
    search.add_argument('--limit',type=int,default=5);search.add_argument('--include-unknown-time',action='store_true')
    args=p.parse_args()
    if args.command=='build':
        result=build_index(ROOT,WORKSPACE,args.index)
    else:
        store=RetrievalStore(args.index)
        scope=json.loads((ROOT/'config/text_scope.json').read_text(encoding='utf-8'))
        scope.update(etf=args.etf,as_of=args.as_of or scope['as_of'],
                     method_as_of=args.method_as_of or store.manifest['built_at'])
        tool=ResearchTools(load_corpus(ROOT/'data/text/documents.jsonl'),scope,'offline-cli',args.index)
        if args.library=='evidence':
            result=tool.search_evidence(args.query,args.platform,args.source,args.limit,args.include_unknown_time)
        else:
            if args.platform!='all' or args.include_unknown_time:
                p.error('方法库使用独立method-as-of，不接受社交平台/未知新闻时间选项')
            result=tool.search_methods(args.query,args.source,args.limit)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
