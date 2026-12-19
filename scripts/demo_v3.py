"""Offline synthetic end-to-end example. Never uses a real research DB."""
import json,tempfile
from pathlib import Path
from vip3.store import Store,canonical
from vip3.providers import ingest
from vip3.data import snapshot,metrics
from vip3.pipeline import evaluate

def main():
    case=json.loads((Path(__file__).resolve().parents[1]/'examples/v3_case.json').read_text(encoding='utf-8'));symbol=case['symbol'];period=case['actual_period'];cutoff=case['as_of'];pub='2026-03-10'
    with tempfile.TemporaryDirectory(prefix='vip3-synthetic-') as tmp:
        with Store(Path(tmp)/'demo.sqlite') as db:
            fields={'income':dict(TOTAL_OPERATE_INCOME=100000000000,OPERATE_COST=70000000000,PARENT_NETPROFIT=10000000000,BASIC_EPS=5),'balance':dict(TOTAL_ASSETS=100000000000,TOTAL_LIABILITIES=40000000000,TOTAL_EQUITY=60000000000),'cashflow':dict(NETCASH_OPERATE=15000000000,CONSTRUCT_LONG_ASSET=5000000000)}
            for kind,f in fields.items():ingest(db,symbol,kind,'https://example.com/synthetic-not-real',canonical({'result':{'pages':1,'data':[dict(SECUCODE=symbol,REPORT_DATE=period,NOTICE_DATE=pub,**f)]}}),'fixture')
            ingest(db,symbol,'price','https://example.com/synthetic-not-real',canonical({'data':{'code':symbol[:6],'klines':[cutoff+',30,30,31,29,100,1000']}}),'fixture')
            s=snapshot(db,symbol,cutoff);ids=[x['id'] for x in s['facts']]
            for v in case['baseline_provenance'].values():v['evidence_ids']=ids;v['rationale']='Synthetic illustration only; no real-company evidence.'
            m=metrics(s);r=evaluate(db,case);assert r['decision']['action']=='DEFER';assert all(x['status']=='PASS' for x in r['independent_audit'].values());print(json.dumps({'dataset':'SYNTHETIC ONLY','archived_facts':len(s['facts']),'metrics':m['periods'][0]['values'],'four_scenario_arithmetic':{k:v['status'] for k,v in r['independent_audit'].items()},'missing_actuals':r['data']['missing'],'decision':r['decision'],'run_id':r['run_id'],'note':'Temporary demo DB deleted automatically; no live data or investment result.'},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
