"""Explicit development intake, no network calls or automatic corpus replacement."""
import argparse
import json
from pathlib import Path
from backend.text.evidence_intake import build_x_union

ROOT=Path(__file__).resolve().parent


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--destination',type=Path,required=True)
    args=parser.parse_args()
    result=build_x_union(ROOT,args.destination)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
