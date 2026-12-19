"""CLI: Python 3.10+. External research DB; no market data fabricated."""
import argparse,json,os,sys
from pathlib import Path
from vip3.store import Store
from vip3.tools import TOOLS,invoke
from vip3.pipeline import register_review
from vip3.providers import ingest

def default_db():return os.environ.get('VIP_DB',str(Path.home()/'.value-investing-pro'/'research.sqlite3'))
def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def main():
    p=argparse.ArgumentParser();p.add_argument('--db',default=default_db());sub=p.add_subparsers(dest='command',required=True);sub.add_parser('tools');q=sub.add_parser('call');q.add_argument('tool',choices=sorted(TOOLS));q.add_argument('args_json',help='JSON argument file');q=sub.add_parser('import-vendor');q.add_argument('symbol');q.add_argument('kind',choices=['income','balance','cashflow','price']);q.add_argument('file');q=sub.add_parser('import-local-facts');q.add_argument('symbol');q.add_argument('file');q=sub.add_parser('register-review');q.add_argument('case');q.add_argument('review');q=sub.add_parser('export-raw');q.add_argument('raw_id');q.add_argument('file');q=sub.add_parser('doctor');q.add_argument('--online',action='store_true');a=p.parse_args()
    try:
        with Store(a.db) as db:
            if a.command=='tools':out=[x[0] for x in TOOLS.values()]
            elif a.command=='call':out=invoke(db,a.tool,read(a.args_json))
            elif a.command=='import-vendor':out=ingest(db,a.symbol,a.kind,'local://'+Path(a.file).name,Path(a.file).read_bytes(),'local')
            elif a.command=='import-local-facts':
                from vip3.providers import symbol_ok,parse
                i=db.save('local_csv','facts',symbol_ok(a.symbol),'local://'+Path(a.file).name,Path(a.file).read_bytes(),'local');rows=parse(db.raw(i));db.add(i,rows);out={'raw_id':i,'facts':len(rows),'origin':'local','warning':'Not independently authenticated'}
            elif a.command=='register-review':out=register_review(db,read(a.case),read(a.review))
            elif a.command=='export-raw':
                r=db.raw(a.raw_id);p=Path(a.file);p.parent.mkdir(parents=True,exist_ok=True);f=p.open('xb');f.write(r['body']);f.close();out={k:v for k,v in r.items() if k!='body'}
            else:
                import importlib.util
                out={'version':'3.0.0','python':sys.version,'database':str(db.path),'pypdf_available':bool(importlib.util.find_spec('pypdf')),'tools':len(TOOLS),'online':'NOT_TESTED'}
                if a.online:
                    from vip3.providers import fetch
                    from datetime import date,timedelta
                    d=date.today()-timedelta(days=14);end=date.today();checks={}
                    for name,fn in [('cninfo',lambda:invoke(db,'get_company_profile',{'symbol':'300750.SZ'})),('eastmoney_price',lambda:invoke(db,'get_stock_price',{'symbol':'300750.SZ','start':str(d),'end':str(end)})),('eastmoney_income',lambda:invoke(db,'get_financial_statements',{'symbol':'300750.SZ','kind':'income','start':str(end.replace(month=1,day=1)-timedelta(days=366)),'cutoff':str(end)}))]:
                        try:r=fn();checks[name]={'status':'PASS','result':r}
                        except Exception as e:checks[name]={'status':'FAIL','error':str(e)}
                    out['online']=checks
            print(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False));return 0
    except Exception as e:print(json.dumps({'status':'ERROR','error':str(e),'decision':{'action':'DEFER','automatic_trade':False}},ensure_ascii=False));return 2
if __name__=='__main__':sys.exit(main())
