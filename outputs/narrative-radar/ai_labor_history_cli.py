"""Manual fixed historical sample; defaults to local plan display with no requests."""
import argparse
import json
from pathlib import Path
from backend.collection.ai_labor_history import collect,load_contract

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser(description='按冻结口径手动补采AI劳动叙事历史样本')
    parser.add_argument('--collect',action='store_true',help='明确执行一次历史补采；同契约已有回执则只读复用')
    parser.add_argument('--run-id',default='ai-labor-history-20261015-01')
    args=parser.parse_args();contract=load_contract(ROOT)
    if not args.collect:
        print(json.dumps({'mode':'preview_no_requests','contract':contract,'network_requests':0},ensure_ascii=False,indent=2));return
    result=collect(ROOT,run_id=args.run_id)
    print(json.dumps({'run_id':result['run_id'],'status':result['status'],'requests':len(result['requests']),
        'sample_documents':len(result['documents']),'complete_query_days':sum(c['complete'] for c in result['cells']),
        'retrospective':True,'eligible_daily_point':False,'model_calls':0},ensure_ascii=False))

if __name__=='__main__':main()
