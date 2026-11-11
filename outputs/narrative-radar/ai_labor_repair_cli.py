import argparse,json
from pathlib import Path
from backend.collection.ai_labor_repair import collect,preview,read_saved

def main():
    p=argparse.ArgumentParser(description='补采固定观察池10篇缺文，旧批不改。')
    p.add_argument('command',choices=['preview','run','report']);p.add_argument('--run-id')
    a=p.parse_args();root=Path(__file__).resolve().parent
    if a.command=='preview':r=preview(root)
    elif a.command=='run':r=collect(root,run_id=a.run_id)
    else:
        if not a.run_id:p.error('report requires --run-id')
        r=read_saved(root,a.run_id)
    print(json.dumps({k:v for k,v in r.items() if k not in {'documents','requests'}},ensure_ascii=False))

if __name__=='__main__':main()
