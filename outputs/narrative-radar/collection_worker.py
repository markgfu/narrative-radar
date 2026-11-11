"""One isolated source group, no models, no cross-provider fallback."""
import argparse
import asyncio
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def main():
    p=argparse.ArgumentParser();p.add_argument('--group',choices=['news','xueqiu','x','market'],required=True)
    p.add_argument('--spec',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();spec=json.loads(a.spec.read_text(encoding='utf8'))
    if not a.output.resolve().is_relative_to((ROOT/'.private-social/daily-collection').resolve()):raise ValueError('Private collection output required')
    private=a.output.parent;private.mkdir(parents=True,exist_ok=True)
    from backend.collection.sources import collect_news,collect_xueqiu,collect_x,collect_market
    state=ROOT/'.private-social/daily-collection/source-stops.json'
    try:
        if a.group=='news':sources=collect_news(spec['panel'],spec['run'],private,state)
        elif a.group=='xueqiu':sources=collect_xueqiu(ROOT,spec['panel'],spec['run'],private,state)
        elif a.group=='x':sources=asyncio.run(collect_x(ROOT,spec['panel'],spec['run'],private))
        else:sources=collect_market(ROOT,spec['panel'],spec['run'],private)
        result={'group':a.group,'sources':sources,'worker_completed':True,'model_calls':0}
    except BaseException as e:
        result={'group':a.group,'sources':[],'worker_completed':False,'error_type':type(e).__name__,'model_calls':0}
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'group':a.group,'worker_completed':result['worker_completed'],'source_slots':len(result['sources'])},ensure_ascii=False))


if __name__=='__main__':main()
