import unittest, json, copy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT
from vip.legacy_run import run
from vip.audit import audit_model
from vip.engine import forecast, decide
from vip.analytics import reverse_dcf, multibagger, wealth, portfolio_stress
from vip.validate import opportunities, reconcile
from test_engine import model, decision, ev, fact

def case():return json.loads((Path(__file__).resolve().parents[1]/'examples/synthetic_case.json').read_text())
class PipelineTests(unittest.TestCase):
    def test_complete(self):
        r=run(case());self.assertEqual(r['decision']['action'],'DEFER');self.assertTrue(all(v['arithmetic']=='PASS' for v in r['arithmetic_audit'].values()));self.assertEqual(len(r['sensitivity']),20)
    def test_missing_fact(self):
        c=case();c['facts'].pop()
        with self.assertRaises(ValueError):run(c)
    def test_mislabeled_units(self):
        f=fact();f['raw_unit']='shares_100m'
        with self.assertRaises(ValueError):reconcile([ev()],[f],'2026-12-18')
    def test_missing_baseline_basis(self):
        c=case();c['baseline_provenance']['cash']['evidence_ids']=[]
        with self.assertRaises(ValueError):run(c)
    def test_base_mismatch(self):
        c=case();c['scenarios']['base']['base']['revenue']=200
        with self.assertRaises(ValueError):run(c)
    def test_scenario_mismatch(self):
        c=case();c['scenarios']['bear']['price']=45
        with self.assertRaises(ValueError):run(c)
    def test_tampered_audit(self):
        m=model();r=forecast(m);r['valuation']['per_share']*=2
        with self.assertRaises(ValueError):audit_model(m,r)
    def test_tampered_eps(self):
        m=model();r=forecast(m);r['rows'][0]['eps']*=2
        with self.assertRaises(ValueError):audit_model(m,r)
    def test_fatal_unknown_evidence(self):
        d=decision();d['checks']['fatal_risk_absent']['status']='FAIL';d['checks']['evidence']['status']='UNKNOWN';self.assertEqual(decide(d)['action'],'DEFER')
    def test_alternatives(self):
        t=dict(currency='CNY',as_of='2026-12-31',horizon=10,base_irr=.1,stress_loss=.5,verified=True,basis='synthetic')
        a=dict(t,base_irr=.12,stress_loss=.4);b=dict(t,base_irr=.08)
        self.assertEqual(opportunities(t,[a,b])['status'],'FAIL');b['horizon']=5;self.assertEqual(opportunities(t,[a,b])['status'],'UNKNOWN')
    def test_wealth(self):self.assertAlmostEqual(wealth(100,10,.1)['ending_wealth'],100*1.1**10)
    def test_multibagger(self):self.assertAlmostEqual(multibagger(20,2,5,10,.1,100)['required_industry_share'],2)
    def test_stress(self):self.assertAlmostEqual(portfolio_stress(.4,[.7])[0]['direct_portfolio_loss'],.28)
    def test_reverse_dcf(self):self.assertAlmostEqual(reverse_dcf(100,1,0,10,.1,0)['implied_fcff_growth'],0,places=7)
if __name__=='__main__':unittest.main()
