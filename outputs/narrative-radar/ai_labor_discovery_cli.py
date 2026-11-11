import argparse
import json
from pathlib import Path
from backend.collection.ai_labor_discovery import Discovery,preview,read_saved,summary

def main():
    p=argparse.ArgumentParser(description='固定裁员/失业补证据池；不进入观察分母。')
    p.add_argument('command',choices=['preview','run','report']);p.add_argument('--run-id');p.add_argument('--parent-run-id')
    a=p.parse_args();root=Path(__file__).resolve().parent
    if a.command=='preview':r=preview(root)
    elif a.command=='run':r=summary(Discovery(root).collect(a.run_id,a.parent_run_id))
    else:
        if not a.run_id:p.error('report requires --run-id')
        r=summary(read_saved(root,a.run_id))
    print(json.dumps(r,ensure_ascii=False))

if __name__=='__main__':main()
