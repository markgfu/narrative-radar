"""Offline atomic product scope upgrades, retaining the previous editable catalogue."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import uuid

from backend.narratives.store import NarrativeStore,VERSION
from backend.text.corpus import load_corpus
from backend.retrieval.store import RetrievalStore


def read_binding(root,db,fallback):
    root=Path(root).resolve();db=Path(db).resolve()
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'").fetchone():return fallback
        row=connection.execute("SELECT payload FROM metadata WHERE key='product_binding'").fetchone()
        if not row:return fallback
        binding=json.loads(row[0]);scope_row=connection.execute("SELECT payload FROM metadata WHERE key='scope'").fetchone()
    paths=[]
    for key in ('corpus','scope','index'):
        path=(root/binding[key]).resolve()
        if not path.is_relative_to(root/'.private-social') or not path.is_file():raise ValueError('Product binding leaves managed private storage')
        if sha256(path.read_bytes()).hexdigest()!=binding['hashes'][key]:raise ValueError('Bound product snapshot changed')
        paths.append(path)
    scope=json.loads(paths[1].read_text(encoding='utf8'));metadata=json.loads(scope_row[0])
    if metadata!={'dataset_id':scope['dataset_id'],'etf':scope['etf'],'evidence_as_of':scope['as_of'],'schema_version':VERSION}:
        raise ValueError('Catalogue and product binding disagree')
    if RetrievalStore(paths[2]).manifest['payload_hash']!=scope['index_payload_hash']:raise ValueError('Product index and scope disagree')
    return db,*paths


def activate(root,snapshot):
    root=Path(root).resolve();snapshot=Path(snapshot).resolve();private=root/'.private-social/product-v1'
    if not snapshot.is_relative_to(root/'.private-social'):raise ValueError('Private source snapshot required')
    db=private/'catalog.sqlite'
    if not db.is_file():raise ValueError('Initialize the product catalogue first')
    legacy=root/'.private-social/unified-development-20261013-v01'
    previous=read_binding(root,db,(db,legacy/'documents.jsonl',legacy/'scope.json',legacy/'knowledge.sqlite'))
    scope=json.loads((snapshot/'scope.json').read_text(encoding='utf8'));docs=load_corpus(snapshot/'documents.jsonl')
    if RetrievalStore(snapshot/'knowledge.sqlite').manifest['payload_hash']!=scope['index_payload_hash']:raise ValueError('New index/scope mismatch')
    identifier=uuid.uuid4().hex[:12];history=private/'history';history.mkdir(exist_ok=True)
    backup=history/('before-intake-'+identifier+'.sqlite');working=private/('upgrade-'+identifier+'.sqlite')
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as old:
        for path in [backup,working]:
            with closing(sqlite3.connect(path)) as target:old.backup(target)
    store=NarrativeStore(working,load_corpus(previous[1]),json.loads(previous[2].read_text(encoding='utf8')))
    receipt=store.advance(docs,scope)
    binding={k:str((snapshot/name).relative_to(root)) for k,name in [('corpus','documents.jsonl'),('scope','scope.json'),('index','knowledge.sqlite')]}
    binding['hashes']={k:sha256((root/v).read_bytes()).hexdigest() for k,v in list(binding.items())}
    binding['dataset_id']=scope['dataset_id']
    with closing(sqlite3.connect(working)) as connection:
        connection.execute("INSERT OR REPLACE INTO metadata VALUES ('product_binding',?)",(json.dumps(binding,ensure_ascii=False),));connection.commit()
    read_binding(root,working,previous)
    # All SQLite connections are closed before Windows replaces the single entrypoint.
    working.replace(db)
    return {**receipt,'previous_catalogue_backup':str(backup),'binding':binding}
