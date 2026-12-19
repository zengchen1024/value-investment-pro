import unittest,tempfile,sys,json,copy,os,subprocess
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT, subprocess_env
from vip.v3.store import Store,canonical,sha
from vip.v3 import providers,data,pipeline,backtest,primary
from vip.v3.independent import reconstruct
from vip.v3.tools import invoke,TOOLS
from vip.engine import forecast
from test_engine import model
S='300750.SZ'; P='2025-12-31'; C='2026-12-18'
def raw(kind,rows=None,pub='2026-03-10',period=P,**kwargs):
    if rows is None:
        fields={'income':dict(TOTAL_OPERATE_INCOME=423700000000,OPERATE_COST=300000000000,PARENT_NETPROFIT=72200000000,BASIC_EPS=16.14),'balance':dict(TOTAL_ASSETS=1000000000000,TOTAL_LIABILITIES=600000000000,TOTAL_EQUITY=400000000000),'cashflow':dict(NETCASH_OPERATE=133220000000,CONSTRUCT_LONG_ASSET=42340000000)}[kind];fields.update(kwargs);rows=[dict(SECUCODE=S,REPORT_DATE=period,NOTICE_DATE=pub,**fields)]
    return canonical({'result':{'data':rows,'pages':1}})
def pc(date=C,price=30):return canonical({'data':{'code':S[:6],'klines':[f'{date},{price},{price},{price+1},{price-1},100,1000']}})
def case():
    c=json.loads((ROOT/'examples/synthetic_case.json').read_text());c['symbol']=S;c['as_of']=C;c['actual_period']=P;c['valuation_date_basis']='year_end_approximation';c['primary_claims']=[];return c
class V3(unittest.TestCase):
    def setUp(self):self.t=tempfile.TemporaryDirectory();self.db=Store(Path(self.t.name)/'db.sqlite')
    def tearDown(self):self.db.close();self.t.cleanup()
    def add(self,k,**a):return providers.ingest(self.db,S,k,'https://datacenter-web.eastmoney.com/api/data/v1/get',raw(k,**a),'fixture')
    def fixture(self):
        for k in providers.MAP:self.add(k)
    def test_raw_unit(self):
        self.add('income');x=data.snapshot(self.db,S,C)['facts'];self.assertAlmostEqual(next(a['value'] for a in x if a['metric']=='revenue'),423.7)
    def test_idempotent(self):
        a=self.add('income');b=self.add('income');self.assertEqual(a,b);self.assertEqual(len(self.db.facts(S,C)),4)
    def test_future_publication_excluded(self):
        self.add('income',pub='2026-12-19');self.assertEqual(data.snapshot(self.db,S,C)['facts'],[])
    def test_future_period_excluded(self):
        with self.assertRaises(ValueError):self.add('income',pub='2026-01-01',period='2026-12-31')
    def test_wrong_symbol(self):
        with self.assertRaises(ValueError):providers.ingest(self.db,'600519.SH','income','https://datacenter-web.eastmoney.com',raw('income'))
    def test_raw_tamper(self):
        a=self.add('income');self.db.db.execute('UPDATE raw SET body=? WHERE id=?',(b'{}',a['raw_id']));self.db.db.commit()
        with self.assertRaises(ValueError):data.snapshot(self.db,S,C)
    def test_fact_tamper(self):
        self.add('income');self.db.db.execute('UPDATE facts SET value=value*10 WHERE metric="revenue"');self.db.db.commit()
        with self.assertRaises(ValueError):data.snapshot(self.db,S,C)
    def test_locator_tamper(self):
        self.add('income');self.db.db.execute('UPDATE facts SET locator="wrong"');self.db.db.commit()
        with self.assertRaises(ValueError):data.snapshot(self.db,S,C)
    def test_conflict(self):
        self.add('income');self.add('income',TOTAL_OPERATE_INCOME=432700000000);x=data.snapshot(self.db,S,C);self.assertEqual(len(x['conflicts']),1);self.assertNotIn('revenue',[f['metric'] for f in x['facts']])
    def test_revision_cutoff(self):
        self.add('income');self.add('income',pub='2026-11-01',TOTAL_OPERATE_INCOME=432700000000);self.assertAlmostEqual(next(x['value'] for x in data.snapshot(self.db,S,'2026-10-01')['facts'] if x['metric']=='revenue'),423.7);self.assertAlmostEqual(next(x['value'] for x in data.snapshot(self.db,S,C)['facts'] if x['metric']=='revenue'),432.7)
    def test_missing_null_not_zero(self):
        self.add('income',OPERATE_COST=None);self.assertNotIn('cost',[r['metric'] for r in data.snapshot(self.db,S,C)['facts']])
    def test_price_parser(self):
        providers.ingest(self.db,S,'price','https://push2his.eastmoney.com',pc());self.assertEqual(data.snapshot(self.db,S,C)['facts'][0]['value'],30)
    def test_bad_price(self):
        with self.assertRaises(ValueError):providers.ingest(self.db,S,'price','https://push2his.eastmoney.com',canonical({'data':{'code':S[:6],'klines':[C+',30,50,31,29']}}))
    def test_metrics(self):
        self.fixture();r=data.metrics(data.snapshot(self.db,S,C))['periods'][0];self.assertAlmostEqual(r['values']['fcf'],90.88);self.assertEqual(r['checks']['balance'],'PASS');self.assertAlmostEqual(r['values']['ttm_revenue'],423.7)
    def test_ttm_quarter(self):
        self.add('income');self.add('income',period='2025-09-30',pub='2025-10-20',TOTAL_OPERATE_INCOME=283070000000);self.add('income',period='2026-09-30',pub='2026-10-20',TOTAL_OPERATE_INCOME=442140000000);r=data.metrics(data.snapshot(self.db,S,C))['periods'][-1];self.assertAlmostEqual(r['values']['ttm_revenue'],582.77);self.assertNotIn('quarter_revenue',r['values'])
    def test_balance_fail(self):
        self.add('income');self.add('balance',TOTAL_EQUITY=40000000000);r=data.metrics(data.snapshot(self.db,S,C))['periods'][0];self.assertEqual(r['checks']['balance'],'FAIL')
    def test_screen(self):
        self.fixture();r=data.screen(self.db,[S,'600519.SH'],C);self.assertEqual({x['symbol']:x['status'] for x in r['rows']},{S:'PASS','600519.SH':'UNKNOWN'})
    def test_provider_http_mock(self):
        with patch('vip.v3.providers.fetch',return_value=('https://datacenter-web.eastmoney.com/api/data/v1/get',raw('income'))) as f:
            r=providers.financials(self.db,S,'income',C);self.assertTrue(r['complete_pages']);self.assertEqual(f.call_count,1);self.assertIn('SECURITY_CODE',f.call_args.args[1]['filter'])
    def test_no_arbitrary_host(self):
        with self.assertRaises(ValueError):providers.fetch('https://example.com/')
    def test_primary_row(self):
        r=primary.row_candidates('单位：人民币千元\n营业收入 423,701,834 362,013,123','revenue','CNY_thousand');self.assertEqual(r[0]['raw_numbers'][0],'423,701,834')
    def test_primary_requires_unit(self):self.assertEqual(primary.row_candidates('营业收入 423,701,834','revenue','CNY_thousand'),[])
    def test_primary_false_label(self):self.assertEqual(primary.row_candidates('单位：元\n营业总成本 1234','cost','CNY'),[])
    def test_primary_local_not_verified(self):
        rid=self.db.save('cninfo','pdf',S,'https://static.cninfo.com.cn/a.PDF',b'%PDF-fake','local')
        with self.assertRaises(ValueError):primary.verify_claim(self.db,{'raw_id':rid},C)
    def test_independent(self):
        m=model();r=forecast(m);self.assertEqual(reconstruct(m,r)['status'],'PASS')
    def test_independent_correlated_tamper(self):
        m=model();r=forecast(m);r['rows'][0]['nopat']*=2;r['rows'][0]['fcff']+=r['rows'][0]['nopat']/2
        with self.assertRaises(ValueError):reconstruct(m,r)
    def test_independent_bridge_tamper(self):
        m=model();r=forecast(m);r['valuation']['net_nonoperating']+=10;r['valuation']['equity_value']+=10;r['valuation']['per_share']+=5
        with self.assertRaises(ValueError):reconstruct(m,r)
    def test_case_no_data(self):
        c=case();r=pipeline.evaluate(self.db,c);self.assertEqual(r['decision']['action'],'DEFER');self.assertEqual(r['gates']['evidence']['status'],'UNKNOWN');self.assertEqual(self.db.load_run(r['run_id'])['case'],c)
    def test_ai_flags_ignored(self):
        c=case();c['primary_sources_reviewed']=True;c['audit']={'reviewed':True};c['risk_policy']={'user_confirmed':True,'weight':.9,'stress_decline':.7,'loss_budget':.1};r=pipeline.evaluate(self.db,c);self.assertEqual(r['decision']['action'],'DEFER');self.assertEqual(r['decision']['risk']['status'],'UNKNOWN')
    def test_fake_opportunity_ignored(self):
        c=case();c['alternatives']=[{'verified':True,'base_irr':.4}]*2;r=pipeline.evaluate(self.db,c);self.assertEqual(r['gates']['opportunity']['status'],'UNKNOWN')
    def test_primary_review_reject_missing(self):
        c=case();b=pipeline.materialize(self.db,c);rv={'case_sha256':sha(canonical(c)),'bundle_sha256':b['digest'],'reviewer':'test','source_findings':'test','economic_findings':'test','source_status':'PASS','economic_status':'PASS'}
        with self.assertRaises(ValueError):pipeline.register_review(self.db,c,rv)
    def test_review_hash(self):
        c=case();rv={'case_sha256':'invalid','bundle_sha256':'invalid','reviewer':'test'}
        with self.assertRaises(ValueError):pipeline.register_review(self.db,c,rv)
    def test_review_stale(self):
        c=case();b=pipeline.materialize(self.db,c);rv={'case_sha256':sha(canonical(c)),'bundle_sha256':b['digest'],'reviewer':'test','source_findings':'fixture','economic_findings':'fixture','source_status':'UNKNOWN','economic_status':'UNKNOWN','judgments':{k:{'status':'UNKNOWN'} for k in ('quality','fatal_risk_absent')}};pipeline.register_review(self.db,c,rv);self.assertIsNotNone(pipeline.get_review(self.db,c,b));self.add('income');self.assertIsNone(pipeline.get_review(self.db,c,pipeline.materialize(self.db,c)))
    def test_price_binding(self):
        providers.ingest(self.db,S,'price','https://push2his.eastmoney.com',pc(price=99));
        with self.assertRaises(ValueError):pipeline.evaluate(self.db,case())
    def test_run_hash(self):
        r=pipeline.evaluate(self.db,case());self.db.db.execute('UPDATE runs SET body=? WHERE id=?',(b'{}',r['run_id']));self.db.db.commit()
        with self.assertRaises(ValueError):self.db.load_run(r['run_id'])
    def test_mcp_bad_args(self):
        with self.assertRaises(ValueError):invoke(self.db,'run_portfolio_stress',{'weight':True,'declines':[.5]})
    def test_tool_arg_defaults_and_errors(self):
        with self.assertRaisesRegex(ValueError, r"missing=\['declines'\]"):invoke(self.db,'run_portfolio_stress',{'weight':.4})
        with self.assertRaisesRegex(ValueError, r"unexpected=\['extra'\]"):invoke(self.db,'run_portfolio_stress',{'weight':.4,'declines':[.5],'extra':1})
        with self.assertRaisesRegex(ValueError,'arguments.weight: expected number'):invoke(self.db,'run_portfolio_stress',{'weight':'0.4','declines':[.5]})
        r=invoke(self.db,'run_wealth_scenario',{'initial':100,'years':2,'annual_return':.1});self.assertAlmostEqual(r['ending_wealth'],121)
        r=invoke(self.db,'run_research',{'case':case()});self.assertEqual(r['decision']['action'],'DEFER');self.assertIn('run_id',r)
    def test_package_imports(self):
        p=subprocess.run([sys.executable,'-c','import vip.v3.pipeline, vip.v3.tools, vip.legacy_run'],cwd=str(ROOT),text=True,capture_output=True,env=subprocess_env())
        self.assertEqual(p.returncode,0,p.stderr)
    def test_mcp_malformed_params(self):
        req=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':'oops'},{'jsonrpc':'2.0','id':2,'method':'initialize','params':{'protocolVersion':'2025-11-25'}},{'jsonrpc':'2.0','method':'notifications/initialized'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'run_portfolio_stress','arguments':[1,2]}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'run_portfolio_stress','arguments':{'weight':.4,'declines':[.7]}}}]
        p=subprocess.run([sys.executable,str(ROOT/'scripts/mcp_server.py')],input='\n'.join(json.dumps(x) for x in req)+'\n',text=True,capture_output=True,env=subprocess_env(VIP_DB=str(Path(self.t.name)/'mcp-bad.sqlite')),timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        r=[json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual(len(r),4)
        self.assertEqual(r[0]['error']['code'],-32602)
        self.assertEqual(r[1]['result']['protocolVersion'],'2025-11-25')
        self.assertEqual(r[2]['error']['code'],-32602)
        self.assertAlmostEqual(json.loads(r[3]['result']['content'][0]['text'])[0]['direct_portfolio_loss'],.28)
    def test_mcp_stdio(self):
        req=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'test','version':'1'}}},{'jsonrpc':'2.0','method':'notifications/initialized'},{'jsonrpc':'2.0','id':2,'method':'tools/list'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'run_portfolio_stress','arguments':{'weight':.4,'declines':[.7]}}},{'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'run_portfolio_stress','arguments':{'weight':True,'declines':[.7]}}}];p=subprocess.run([sys.executable,str(ROOT/'scripts/mcp_server.py')],input='\n'.join(json.dumps(x) for x in req)+'\n',text=True,capture_output=True,env=subprocess_env(VIP_DB=str(Path(self.t.name)/'mcp.sqlite')),timeout=10,check=True);r=[json.loads(l) for l in p.stdout.splitlines()];self.assertEqual(len(r[1]['result']['tools']),len(TOOLS));self.assertAlmostEqual(json.loads(r[2]['result']['content'][0]['text'])[0]['direct_portfolio_loss'],.28);self.assertTrue(r[3]['result']['isError'])

def bt():
    return dict(fee_bps=10,top_n=1,return_basis='total_return',dataset_kind='synthetic',periods=[dict(signal_date=f'{y}-01-01',trade_date=f'{y}-01-02',end_date=f'{y}-12-31',universe=['A','B'],scores={'A':{'available_at':f'{y-1}-12-31','score':2,'source_id':'synthetic-a'},'B':{'available_at':f'{y-1}-12-31','score':1,'source_id':'synthetic-b'}},returns={'A':.1,'B':.2},benchmark_return=.05) for y in (2024,2025)])
class Backtest(unittest.TestCase):
    def test_sim(self):self.assertAlmostEqual(backtest.simulate(bt())['ending_wealth'],.999*1.1**2)
    def test_lookahead(self):
        x=bt();x['periods'][0]['scores']['A']['available_at']='2024-01-03'
        with self.assertRaises(ValueError):backtest.simulate(x)
    def test_missing_return(self):
        x=bt();del x['periods'][0]['returns']['A']
        with self.assertRaises(ValueError):backtest.simulate(x)
    def test_delist_loss(self):
        x=bt();x['periods'][0]['returns']['A']=-1;self.assertEqual(backtest.simulate(x)['ending_wealth'],0)
    def test_raw_prices_not_total_return(self):
        x=bt();x['return_basis']='unadjusted'
        with self.assertRaises(ValueError):backtest.simulate(x)
    def test_missing_universe_score(self):
        x=bt();del x['periods'][0]['scores']['B']
        with self.assertRaises(ValueError):backtest.simulate(x)
if __name__=='__main__':unittest.main()
