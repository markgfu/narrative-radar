"""Use only the isolated .venv-x interpreter; secrets never appear in output."""
import argparse
import asyncio
import json
from pathlib import Path
from backend.adapters.x_twscrape_runtime import probe, status

ROOT = Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--config',type=Path,default=ROOT/'config/x.session.local.json')
    p.add_argument('command',choices=['status','probe'])
    a = p.parse_args()
    try:
        r = status(a.config) if a.command == 'status' else asyncio.run(probe(a.config,ROOT))
    except Exception as e:
        r = {'status':'local_configuration_or_runtime_error','error_type':type(e).__name__,'values_withheld':True}
    print(json.dumps(r,ensure_ascii=False,indent=2))


if __name__ == '__main__': main()
