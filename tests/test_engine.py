import sys, unittest, copy, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT
from vip.engine import *
from vip.validate import *
from vip.legacy_run import run

BRIDGE=dict(cash=40,restricted_cash=2,operating_cash=8,investments=10,debt=20,minority_value=5,other_claims=0)
def model():
    return dict(unit='CNY_bn',share_unit='shares_bn',base_year=2026,valuation_date='2026-12-31',base=dict(revenue=100,nwc=-10,cash=40,debt=20,shares=2,ppe=40,equity=60,minority_equity=5,investments=10),bridge=dict(BRIDGE),years=[dict(year=y,volume_growth=.05,price_growth=.01,ebit_margin=.15,tax_rate=.2,da=4,capex=5,nwc_ratio=-.1,interest_rate=.03,investment_income=.2,minority_profit=.5,minority_dividend=.2,payout=.4,buyback=.5,buyback_price=30,debt_change=0) for y in range(2027,2037)],terminal=dict(growth=.02,incremental_roic=.15),wacc=.09,exit_pe=12,price=30,required_return=.15,margin=.25,minimum_cash=8)

def decision():
    return dict(held=True,checks={k:dict(status='PASS',basis='synthetic test evidence') for k in ('evidence','audit','quality','fatal_risk_absent','opportunity','return','margin','adversarial_review','positive_action_certification')},risk_policy=dict(weight=.1,loss_budget=.15,stress_decline=.7,user_confirmed=True,proposed_weight=.15))

def ev():return dict(id='1',metric='revenue',scope='consolidated',value=423.7,unit='CNY_bn',published_at='2026-03-10',period_end='2025-12-31',source='https://example.com/report',locator='p. 1',grade='A')
def fact():return dict(evidence_id='1',metric='revenue',scope='consolidated',raw_value=4237,raw_unit='CNY_100m',value=423.7,unit='CNY_bn',period_end='2025-12-31')

class Tests(unittest.TestCase):
    def test_normalize(self):self.assertAlmostEqual(normalize(4237,'CNY_100m'),423.7)
    def test_source_10x(self):
        f=fact();f['value']=4237
        with self.assertRaises(ValueError):reconcile([ev()],[f],'2026-12-18')
    def test_source_unit(self):
        f=fact();f['raw_unit']='CNY_bn'
        with self.assertRaises(ValueError):reconcile([ev()],[f],'2026-12-18')
    def test_source_ok(self):self.assertEqual(reconcile([ev()],[fact()],'2026-12-18'),['1'])
    def test_future_evidence(self):
        with self.assertRaises(ValueError):evidence([ev()],'2026-01-01')
    def test_duplicate(self):
        with self.assertRaises(ValueError):evidence([ev(),ev()],'2026-12-18')
    def test_ttm(self):self.assertAlmostEqual(ttm(722,645.3,490.3),877)
    def test_quarter(self):self.assertAlmostEqual(quarter(616.3,602.2),14.1)
    def test_forecast(self):
        r=forecast(model());self.assertEqual(len(r['rows']),10);self.assertGreater(r['valuation']['per_share'],0)
        for a in r['rows']:self.assertAlmostEqual(a['cash']+a['investments']+a['ppe']+a['nwc'],a['debt']+a['equity'])
    def test_base_year(self):
        m=model();m['years'][0]['year']=2026
        with self.assertRaises(ValueError):forecast(m)
    def test_dates(self):
        m=model();m['valuation_date']='2026-12-18'
        with self.assertRaises(ValueError):forecast(m)
    def test_minority(self):
        m=model();m['bridge']['minority_value']=0
        with self.assertRaises(ValueError):forecast(m)
    def test_cash_overlap(self):
        m=model();m['bridge']['operating_cash']=40
        with self.assertRaises(ValueError):forecast(m)
    def test_bridge_mismatch(self):
        m=model();m['bridge']['cash']=100
        with self.assertRaises(ValueError):forecast(m)
    def test_terminal_reinvestment(self):
        m=model();m['terminal']['incremental_roic']=.01
        with self.assertRaises(ValueError):forecast(m)
    def test_wacc(self):
        m=model();m['wacc']=.01
        with self.assertRaises(ValueError):forecast(m)
    def test_buyback_liquidity(self):
        m=model();m['years'][0]['buyback']=45
        r=forecast(m)
        self.assertEqual(r['status'],'SURVIVAL_RISK')
        self.assertEqual(r['survival_risk']['trigger'],'liquidity_shortfall')
        self.assertIsNone(r['valuation'])
        self.assertEqual(r['rows'][-1]['year'],2027)
    def test_opening_balance(self):
        m=model();m['base']['equity']=100
        with self.assertRaises(ValueError):forecast(m)
    def test_eps_derived(self):
        for r in forecast(model())['rows']:self.assertAlmostEqual(r['eps'],r['net_income_parent']/r['shares'])
    def test_irr(self):self.assertAlmostEqual(irr(100,[0],115),.15)
    def test_zero_cashflows(self):self.assertEqual(irr(100,[0],0),-1)
    def test_unknown_budget(self):
        d=decision();d['risk_policy']['loss_budget']=None;self.assertEqual(decide(d)['action'],'DEFER')
    def test_unconfirmed_budget(self):
        d=decision();d['risk_policy']['user_confirmed']=False;self.assertEqual(decide(d)['action'],'DEFER')
    def test_over_budget(self):
        d=decision();d['risk_policy']['weight']=.5;self.assertEqual(decide(d)['action'],'REDUCE_REVIEW')
    def test_buy(self):self.assertEqual(decide(decision())['action'],'BUY_REVIEW')
    def test_size(self):
        d=decision();d['risk_policy']['proposed_weight']=.9;self.assertEqual(decide(d)['action'],'HOLD')
    def test_unknown_opportunity(self):
        d=decision();d['checks']['opportunity']['status']='UNKNOWN';self.assertEqual(decide(d)['action'],'DEFER')
    def test_audit_gate(self):
        d=decision();d['checks']['audit']['status']='FAIL';self.assertEqual(decide(d)['action'],'DEFER')
    def test_no_basis(self):
        d=decision();d['checks']['quality']['basis']=''
        with self.assertRaises(ValueError):decide(d)
    def test_opportunities(self):self.assertEqual(opportunities({},[])['status'],'UNKNOWN')
    def test_catl_regression(self):
        old=json.loads((Path(__file__).parent/'catl_v2_regression.json').read_text()); expected={'bear':148.65,'base':377.89,'bull':609.69,'stress':97.32}
        for k,x in old.items():
            b=dict(cash=-x['net_claims'],restricted_cash=0,operating_cash=0,investments=0,debt=0,minority_value=0,other_claims=0)
            invalid=[dict(year=2026+i,fcff=f) for i,f in enumerate(x['flows'])]
            with self.assertRaises(ValueError):dcf(invalid,2026,x['discount'],x['terminal_growth'],b,x['shares'],x['flows'][-1]*(1+x['terminal_growth']))
            v=dcf(invalid[1:],2026,x['discount'],x['terminal_growth'],b,x['shares'],x['flows'][-1]*(1+x['terminal_growth']))['per_share']
            self.assertAlmostEqual(v,expected[k],places=2)
if __name__=='__main__':unittest.main()
