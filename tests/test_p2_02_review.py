"""P2-02 review-hardening regressions: coherent tamper, metadata/warnings, tolerance, policies, build_case."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from _support import ROOT
from vip.engine import forecast
from vip.v3.independent import reconstruct
from vip.audit import audit_model
from vip.v3 import pipeline
from vip.v3.store import Store
from test_engine import model
from test_p2_02_finance import base_nwc_policy, audited
from test_p2_02_finance import F02DynamicCashTests


def dynamic_model():
    return F02DynamicCashTests().dynamic_model()


def unwind_model():
    m = model(); m['nwc_policy'] = base_nwc_policy()
    m['years'] = [dict(y, nwc_components=dict(m['nwc_policy']['components'])) for y in m['years']]
    m['years'][1] = dict(m['years'][1], nwc_components=dict(m['nwc_policy']['components'], inventory=5))
    m['years'][2] = dict(m['years'][2], nwc_components=dict(m['nwc_policy']['components'], inventory=15))
    return m


class CoherentTamperTests(unittest.TestCase):
    def assertBothCatch(self, m, r, label):
        with self.assertRaises(ValueError, msg='independent audit missed '+label):
            reconstruct(m, r)
        with self.assertRaises(ValueError, msg='arithmetic audit missed '+label):
            audit_model(m, r)

    def test_reserve_bridge_and_terminal_share_tampering_is_caught(self):
        m = dynamic_model(); r = forecast(m)
        t = copy.deepcopy(r)
        for row in t['rows']:
            row['operating_cash'] += 1.0; row['excess_cash'] -= 1.0
        self.assertBothCatch(m, t, 'operating cash reserve shift')
        t = copy.deepcopy(r)
        for row in t['rows']:
            row['excess_cash'] -= 5.0; row['restricted_cash'] += 5.0
        self.assertBothCatch(m, t, 'restricted cash shift')
        t = copy.deepcopy(r)
        t['valuation']['bridge_items']['debt'] -= 10.0
        t['valuation']['bridge_items']['other_claims'] += 10.0
        self.assertBothCatch(m, t, 'bridge item swap')
        t = copy.deepcopy(r)
        t['valuation']['terminal_share_ev'] = 0.1
        self.assertBothCatch(m, t, 'terminal share tamper')

    def test_policy_warning_and_formula_metadata_tampering_is_caught(self):
        m = unwind_model(); r = forecast(m); self.assertTrue(r['warnings'])
        self.assertBothCatch(m, copy.deepcopy(r) | {'warnings': []}, 'warning removal')
        self.assertBothCatch(m, copy.deepcopy(r) | {'model_formula_version': 'tampered'}, 'formula version')
        m2 = dynamic_model(); r2 = forecast(m2)
        t2 = copy.deepcopy(r2); t2['cash_policy']['operating_cash_months'] = 9.0
        self.assertBothCatch(m2, t2, 'cash policy months')
        t3 = copy.deepcopy(r2); t3['cash_policy'] = None
        self.assertBothCatch(m2, t3, 'cash policy removal')

    def test_negative_ev_terminal_share_none_is_handled(self):
        m = model()
        m['base']['cash'] = 100.0; m['base']['equity'] = 120.0; m['bridge']['cash'] = 100.0
        m['years'] = [dict(y, ebit_margin=0.001, tax_rate=0.2, da=4.0, capex=10.0,
                           investment_income=0.0, minority_profit=0.0, minority_dividend=0.0,
                           interest_rate=0.0, payout=0.0, buyback=0.0) for y in m['years']]
        r = forecast(m)
        self.assertIsNone(r['valuation']['terminal_share_ev'])
        self.assertLess(r['valuation']['enterprise_value'], 0)
        self.assertEqual(reconstruct(m, r)['status'], 'PASS')
        self.assertEqual(audit_model(m, r)['arithmetic'], 'PASS')


class ToleranceAndPolicyTests(unittest.TestCase):
    def test_engine_independent_tolerance_boundaries_align(self):
        m = model(); m['base']['nwc'] = -10.0 + 5e-5  # within engine close tolerance 1e-6*max(1, ...)
        r = forecast(m); self.assertEqual(reconstruct(m, r)['status'], 'PASS')
        m2 = dynamic_model(); m2['bridge']['operating_cash'] += 5e-6
        # Engine accepts the tiny bridge/policy delta; independent uses matching tolerance.
        # Adjust base policy to the slightly changed bridge? base op still 8.5 vs bridge 8.500005
        # forecast close accepts; independent must also accept.
        r2 = forecast(m2); self.assertEqual(reconstruct(m2, r2)['status'], 'PASS')
        bad = model()
        bad['years'] = [dict(y, investment_income=100.0, equity_method_income=100.0,
                             cash_interest_income=5e-6) for y in bad['years']]
        with self.assertRaisesRegex(ValueError, 'investment_income must equal split'):
            forecast(bad)
        with self.assertRaisesRegex(ValueError, 'investment_income must equal split'):
            reconstruct(bad, forecast(model()))

    def test_audit_rejects_tampered_new_statement_fields(self):
        m = model(); r = forecast(m)
        for field, delta in (('non_operating_tax_paid', 1.0), ('cash_interest_income', 1.0),
                             ('nwc', 1.0), ('investments', 1.0)):
            t = copy.deepcopy(r); t['rows'][0][field] += delta
            with self.assertRaises(ValueError, msg=field):
                audit_model(m, t)
            with self.assertRaises(ValueError, msg='independent '+field):
                reconstruct(m, t)


class ScenarioPolicyAndBuildCaseTests(unittest.TestCase):
    def _case(self):
        c = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                 valuation_date_basis='year_end_approximation')
        return c

    def test_scenario_cash_policy_must_match_base_and_policy_provenance_required(self):
        c = self._case()
        c['scenarios']['base']['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 1.0,
                                                 'base_operating_cost': 85.0, 'restricted_cash_mode': 'fixed'}
        c['scenarios']['bull']['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 2.0,
                                                 'base_operating_cost': 85.0, 'restricted_cash_mode': 'fixed'}
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with self.assertRaisesRegex(ValueError, 'scenario starting point differs: cash_policy'):
                    pipeline.evaluate(db, c)
        c = self._case()
        for name in c['scenarios']:
            c['scenarios'][name]['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 1.0,
                                                   'base_operating_cost': 85.0, 'restricted_cash_mode': 'fixed'}
            c['scenarios'][name]['bridge']['operating_cash'] = 85.0 / 12
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        self.assertIn('cash_policy', out['missing_baseline_provenance'])

    def test_build_case_supports_nwc_components_and_policy_provenance(self):
        from test_build_case import spec as bc_spec, fixture
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['model']['nwc_policy'] = base_nwc_policy()
                flat = s['scenarios']['base']['flat']
                comps = dict(base_nwc_policy()['components'])
                s['scenarios']['base'] = {'flat': dict(flat, nwc_components=comps)}
                s['scenarios']['bear'] = {'flat': dict(flat, volume_growth=.01, ebit_margin=.12, nwc_components=comps)}
                s['scenarios']['bull'] = {'flat': dict(flat, volume_growth=.08, ebit_margin=.18, nwc_components=comps)}
                s['scenarios']['stress'] = {'flat': dict(flat, volume_growth=-.05, ebit_margin=.08, nwc_components=comps)}
                s['model']['provenance']['nwc_policy'] = {'kind': 'estimate', 'rationale': 'test policy provenance',
                                                          'metrics': ['revenue']}
                case, info = __import__('vip.build_case', fromlist=['build']).build(s, db)
                self.assertEqual(case['scenarios']['base']['years'][0]['nwc_components']['inventory'], 10)
                self.assertIn('nwc_policy', case['baseline_provenance'])
                r = pipeline.evaluate(db, case)
                self.assertEqual(r['missing_baseline_provenance'], [])
                self.assertEqual(r['decision']['action'], 'DEFER')
                self.assertTrue(all(v['status'] == 'PASS' for v in r['independent_audit'].values()))
            finally:
                db.close()


if __name__ == '__main__':
    unittest.main()
