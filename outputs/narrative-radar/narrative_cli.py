"""Host-controlled discovery import, review previews and repeatable tracking."""
import argparse
import json
from pathlib import Path
from backend.text.corpus import load_corpus
from backend.narratives.store import NarrativeStore

ROOT = Path(__file__).resolve().parent


def load_store(path, corpus=None, scope=None):
    return NarrativeStore(path,load_corpus(corpus or ROOT/'data/text/documents.jsonl'),
        json.loads(Path(scope or ROOT/'config/retrieval_scope.json').read_text(encoding='utf8')))


def main():
    p = argparse.ArgumentParser(description='叙事发现、审核建档与跟踪')
    p.add_argument('--db',type=Path,default=ROOT/'data/narratives/catalog.sqlite')
    p.add_argument('--corpus',type=Path); p.add_argument('--scope',type=Path)
    sub = p.add_subparsers(dest='command',required=True)
    sub.add_parser('status')
    advance=sub.add_parser('advance-corpus')
    advance.add_argument('--new-corpus',type=Path,required=True)
    advance.add_argument('--new-scope',type=Path,required=True)
    imp = sub.add_parser('import-candidates'); imp.add_argument('file',type=Path)
    prev = sub.add_parser('preview')
    prev.add_argument('operation',choices=['register','attach','revise','branch','reject'])
    prev.add_argument('--candidate-id'); prev.add_argument('--narrative-id')
    prev.add_argument('--definition',type=Path)
    prev.add_argument('--relation',default='same_claim',choices=['same_claim','counterargument','related_context'])
    prev.add_argument('--reason',required=True); prev.add_argument('--reviewer',required=True)
    conf = sub.add_parser('confirm'); conf.add_argument('plan_id'); conf.add_argument('--confirm',action='store_true',required=True)
    for command in ['check','dossier']:
        s = sub.add_parser(command); s.add_argument('narrative_id')
    a = p.parse_args(); store = load_store(a.db,a.corpus,a.scope)
    if a.command=='status':
        result = store.summary()
    elif a.command=='advance-corpus':
        result = store.advance(load_corpus(a.new_corpus),json.loads(a.new_scope.read_text(encoding='utf8')))
    elif a.command=='import-candidates':
        raw = json.loads(a.file.read_text(encoding='utf8'))
        rows = raw if isinstance(raw,list) else [raw]
        result = {'imported':[cid for row in rows for cid in store.discover(row,str(a.file))]}
    elif a.command=='preview':
        definition = json.loads(a.definition.read_text(encoding='utf8')) if a.definition else None
        result = store.preview(a.operation,a.candidate_id,a.narrative_id,definition,a.relation,a.reason,a.reviewer)
    elif a.command=='confirm':
        result = store.confirm(a.plan_id,['source_quote','causal_relation','scope_and_conditions','not_verified_ETF_effect'])
    elif a.command=='check':
        result = store.check(a.narrative_id)
    else:
        result = store.frozen(a.narrative_id)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
