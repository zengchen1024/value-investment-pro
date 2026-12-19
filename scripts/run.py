"""V3 compatibility CLI. Final production research must use the V3 source-bound pipeline."""
import argparse,json,sys
from pathlib import Path
from vip import default_db
from vip3.store import Store
from vip3.pipeline import evaluate

def main():
    p=argparse.ArgumentParser();p.add_argument('case');p.add_argument('--db',default=default_db());p.add_argument('--alternative-run-id',action='append',default=[]);a=p.parse_args()
    try:
        with Store(a.db) as db:out=evaluate(db,json.loads(Path(a.case).read_text(encoding='utf-8')),a.alternative_run_id)
        print(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False));return 0
    except Exception as e:print(json.dumps({'version':'3.0.0','error':str(e),'decision':{'action':'DEFER','automatic_trade':False}},ensure_ascii=False));return 2
if __name__=='__main__':sys.exit(main())
