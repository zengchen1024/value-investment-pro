"""P2-03 review-hardening tests: F-03/F-04/F-06/F-07/F-08 audits, policies, stress, build_case."""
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
from vip.analytics import sensitivity
from test_engine import model


def dynamic_model():
    from test_p2_02_finance import F02DynamicCashTests
    m = F02DynamicCashTests().dynamic_model()
    m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                           'timing_fraction': 0.5, 'cancellation_fraction': 0.25,
                           'price_rule': {'method': 'fixed', 'price': 20}}
    m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'operating_ev_bridge',
                             'rationale': 'operating exit with explicit terminal bridge', 'exit_ev_fcff': 12}
    m['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                             'max_annual_debt_increase': 0.5}
    m['terminal']['convergence_check'] = True
    return m


class P2_03TamperTests(unittest.TestCase):
    def assertBothCatch(self, m, r, label):
        with self.assertRaises(ValueError, msg='independent audit missed '+label):
            reconstruct(m, r)
        with self.assertRaises(ValueError, msg='arithmetic audit missed '+label):
            audit_model(m, r)

    def test_combined_policies_balanced_and_audited(self):
        m = dynamic_model(); r = forecast(m)
        self.assertEqual(reconstruct(m, r)['status'], 'PASS')
        self.assertEqual(audit_model(m, r)['arithmetic'], 'PASS')
        for row in r['rows']:
            self.assertAlmostEqual(row['cash']+row['investments']+row['ppe']+row['nwc'],
                                   row['debt']+row['equity'])
            self.assertAlmostEqual(row['cash'], row['excess_cash']+row['operating_cash']+row['restricted_cash'])
            # Cumulative cancelled and treasury shares explain the entire share count reduction.
            self.assertAlmostEqual(m['base']['shares']-row['shares'], row['cancelled_shares']+row['treasury_shares'])
            self.assertAlmostEqual(row['eps'], row['net_income_parent']/row['weighted_average_shares'])
            self.assertAlmostEqual(row['dividend_per_share'], row['net_income_parent']*m['years'][0]['payout']/row['dividend_shares'])
            self.assertEqual(row['dividend_timing'], 'year_end')
            self.assertAlmostEqual(row['dividend_shares'], row['shares'])
        last = r['rows'][-1]
        self.assertAlmostEqual(r['exit_valuation']['bridge_items']['excess_cash'],
                               last['cash']-last['operating_cash']-last['restricted_cash'])

    def test_exit_valuation_and_bridge_coherent_tampering_is_caught(self):
        m = model(); m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'operating_ev_bridge',
                                              'rationale': 'operating exit', 'exit_ev_fcff': 12}
        r = forecast(m)
        t = copy.deepcopy(r)
        t['exit_valuation']['per_share'] *= 1.1; t['exit_price'] = t['exit_valuation']['per_share']
        self.assertBothCatch(m, t, 'exit per-share and exit_price together')
        t = copy.deepcopy(r)
        t['exit_valuation']['bridge_items']['investments'] += 5.0
        t['valuation']['exit_bridge_components']['investments'] += 5.0
        self.assertBothCatch(m, t, 'exit bridge disclosed in both places')
        t = copy.deepcopy(r)
        t['exit_valuation']['enterprise_value'] += 5.0
        t['exit_valuation']['equity_value'] += 5.0
        self.assertBothCatch(m, t, 'exit EV/equity jointly')
        t = copy.deepcopy(r)
        t['valuation']['exit_mode'] = 'parent_eps_pe'
        self.assertBothCatch(m, t, 'exit mode disclosure')
        t = copy.deepcopy(r)
        t['valuation_policy']['mode'] = 'parent_eps_pe'
        self.assertBothCatch(m, t, 'valuation policy mode disclosure')
        t = copy.deepcopy(r)
        t['valuation_policy']['exit_ev_fcff'] = 15.0
        self.assertBothCatch(m, t, 'valuation policy multiple disclosure')

    def test_parent_eps_exit_rejects_bridge_injection(self):
        m = model(); m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'parent_eps_pe',
                                              'rationale': 'full parent earnings multiple'}
        r = forecast(m)
        for mutate, label in (
            (lambda t: t['exit_valuation'].update(bridge_added=True), 'bridge flag'),
            (lambda t: t['exit_valuation'].update(bridge_items={'cash': 1.0}), 'bridge items'),
            (lambda t: t['exit_valuation'].update(enterprise_value=10.0), 'EV injection'),
            (lambda t: t['exit_valuation'].update(equity_value=10.0), 'equity injection'),
            (lambda t: t['valuation'].update(exit_bridge_components={'cash': 1.0}), 'valuation exit bridge'),
        ):
            t = copy.deepcopy(r); mutate(t); self.assertBothCatch(m, t, label)

    def test_buyback_rows_and_policy_tampering_is_caught(self):
        m = model(); m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                                            'timing_fraction': 0.5, 'cancellation_fraction': 0.25,
                                            'price_rule': {'method': 'fixed', 'price': 20}}
        r = forecast(m)
        for field, delta in (('buyback_actual', 0.01), ('buyback_price_used', 1.0), ('shares', 0.01),
                             ('weighted_average_shares', 0.01), ('eps', 0.1), ('dividend_per_share', 0.1),
                             ('cancelled_shares', 0.01), ('treasury_shares', 0.01)):
            t = copy.deepcopy(r); t['rows'][0][field] += delta
            self.assertBothCatch(m, t, 'buyback row '+field)
        t = copy.deepcopy(r); t['buyback_policy']['timing_fraction'] = 0.25
        self.assertBothCatch(m, t, 'buyback timing policy')
        t = copy.deepcopy(r); t['buyback_policy']['cancellation_fraction'] = 0.5
        self.assertBothCatch(m, t, 'buyback cancellation policy')
        t = copy.deepcopy(r); t['buyback_policy'] = None
        self.assertBothCatch(m, t, 'buyback policy removal')

    def test_terminal_financing_and_warning_tampering_is_caught(self):
        m = model(); m['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                              'max_annual_debt_increase': 0.1}
        r = forecast(m)
        for key, value in (('terminal_share_ev', 0.1), ('converged_with_explicit', False),
                           ('terminal_reinvestment_rate', 0.5), ('explicit_last_revenue_growth', 0.5)):
            t = copy.deepcopy(r); t['terminal_diagnostics'][key] = value
            self.assertBothCatch(m, t, 'terminal diagnostic '+key)
        t = copy.deepcopy(r); t['terminal_diagnostics']['unexpected'] = 1
        self.assertBothCatch(m, t, 'terminal diagnostic extra key')
        t = copy.deepcopy(r); t['financing_policy']['allow_new_debt'] = False
        self.assertBothCatch(m, t, 'financing allow policy')
        t = copy.deepcopy(r); t['financing_policy']['max_annual_debt_increase'] = 0.5
        self.assertBothCatch(m, t, 'financing limit policy')
        t = copy.deepcopy(r); t['financing_policy'] = None
        self.assertBothCatch(m, t, 'financing policy removal')

    def test_sensitivity_dynamic_cash_matches_base_and_discloses_terminal_share(self):
        from test_p2_02_finance import F02DynamicCashTests
        m = dynamic_model(); r = forecast(m)
        sens = sensitivity(m, r, [m['wacc']], [m['terminal']['growth']])
        self.assertEqual(len(sens), 1)
        self.assertAlmostEqual(sens[0]['per_share'], r['valuation']['per_share'], places=9)
        self.assertAlmostEqual(sens[0]['terminal_share_ev'], r['valuation']['terminal_share_ev'])
        m2 = F02DynamicCashTests().dynamic_model(); r2 = forecast(m2)
        sens2 = sensitivity(m2, r2, [m2['wacc']], [m2['terminal']['growth']])
        self.assertAlmostEqual(sens2[0]['per_share'], r2['valuation']['per_share'], places=9)


class P2_03ValidationTests(unittest.TestCase):
    def test_policy_validation_edges(self):
        m = model(); m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'parent_eps_pe',
                                              'rationale': 'parent mode', 'exit_ev_fcff': 12}
        with self.assertRaisesRegex(ValueError, 'only allowed with operating_ev_bridge'):
            forecast(m)
        m = model(); m['terminal']['convergence_check'] = 'yes'
        with self.assertRaisesRegex(ValueError, 'convergence_check must be boolean'):
            forecast(m)
        m = model(); m['buyback_policy'] = {'version': 'buyback-policy-1', 'timing_fraction': 1.5,
                                            'price_rule': {'method': 'fixed', 'price': 20}}
        with self.assertRaisesRegex(ValueError, 'timing_fraction out of range'):
            forecast(m)
        m = model(); m['buyback_policy'] = {'version': 'buyback-policy-1', 'cancellation_fraction': -0.1,
                                            'price_rule': {'method': 'fixed', 'price': 20}}
        with self.assertRaisesRegex(ValueError, 'cancellation_fraction out of range'):
            forecast(m)
        m = model(); m['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': 1}
        with self.assertRaisesRegex(ValueError, 'allow_new_debt must be boolean'):
            forecast(m)
        m = model(); m['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                              'max_annual_debt_increase': -0.1}
        with self.assertRaisesRegex(ValueError, 'max_annual_debt_increase must be nonnegative'):
            forecast(m)


class P2_03PipelineTests(unittest.TestCase):
    def _case(self):
        c = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                 valuation_date_basis='year_end_approximation')
        return c

    def _eval(self, c):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                return pipeline.evaluate(db, c)

    def _policy(self, name):
        if name == 'valuation_policy':
            return {'version': 'valuation-policy-1', 'mode': 'parent_eps_pe',
                    'rationale': 'explicit scenario policy'}
        if name == 'buyback_policy':
            return {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                    'timing_fraction': 0.5, 'cancellation_fraction': 0.5,
                    'price_rule': {'method': 'fixed', 'price': 20}}
        return {'version': 'financing-policy-1', 'allow_new_debt': False}

    def test_outputs_include_arithmetic_audit_stress_diagnostics_and_warning(self):
        c = self._case(); out = self._eval(c)
        self.assertTrue(all(v['arithmetic'] == 'PASS' for v in out['arithmetic_audit'].values()))
        self.assertTrue(all(v['status'] == 'PASS' for v in out['independent_audit'].values()))
        sd = out['stress_diagnostics']
        for key in ('min_revenue_growth', 'min_ebit_margin', 'financing_policy', 'minimum_cash',
                    'min_cash', 'min_excess_cash', 'liquidity_ok', 'stress_per_share', 'downside_vs_base'):
            self.assertIn(key, sd)
        self.assertTrue(sd['liquidity_ok'])
        self.assertTrue(any('not a maximum possible loss guarantee' in w for w in out['warnings']))
        self.assertTrue(all('terminal_share_ev' in x for x in out['sensitivity']))
        base = c['scenarios']['base']
        cell = next(x for x in out['sensitivity'] if x['wacc'] == base['wacc'] and x['growth'] == base['terminal']['growth'])
        self.assertAlmostEqual(cell['per_share'], out['scenarios']['base']['valuation']['per_share'], places=9)

    def test_scenario_policy_starting_point_consistency(self):
        for key in ('valuation_policy', 'buyback_policy'):
            c = self._case()
            c['scenarios']['base'][key] = self._policy(key)
            c['scenarios']['bear'][key] = self._policy(key)
            c['scenarios']['bull'][key] = self._policy(key)
            c['scenarios']['stress'][key] = self._policy(key)
            c['scenarios']['bear'][key] = dict(c['scenarios']['bear'][key], rationale='different') if key == 'valuation_policy' else \
                dict(c['scenarios']['bear'][key], max_fraction_of_free_cash=0.25)
            with self.assertRaisesRegex(ValueError, 'scenario starting point differs: '+key):
                self._eval(c)

    def test_financing_policy_scenario_restrictiveness_and_provenance(self):
        c = self._case()
        for name, sc in c['scenarios'].items():
            sc['financing_policy'] = self._policy('financing_policy')
        out = self._eval(c)
        self.assertIn('financing_policy', out['missing_baseline_provenance'])
        self.assertFalse(out['stress_diagnostics']['financing_policy']['allow_new_debt'])
        # Base restricts new debt: longer scenarios must include at least as strict a policy.
        c = self._case(); base_fp = {'version': 'financing-policy-1', 'allow_new_debt': False,
                                     'max_annual_debt_increase': 0.1}
        for name in c['scenarios']:
            c['scenarios'][name]['financing_policy'] = dict(base_fp)
        c['scenarios']['stress']['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                                        'max_annual_debt_increase': 0.1}
        with self.assertRaisesRegex(ValueError, 'at least as restrictive as base'):
            self._eval(c)
        c = self._case(); base_fp = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                     'max_annual_debt_increase': 0.1}
        for name in c['scenarios']:
            c['scenarios'][name]['financing_policy'] = dict(base_fp)
        c['scenarios']['stress']['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                                        'max_annual_debt_increase': 0.2}
        with self.assertRaisesRegex(ValueError, 'at least as restrictive as base'):
            self._eval(c)
        c = self._case(); base_fp = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                     'max_annual_debt_increase': 0.1}
        for name in c['scenarios']:
            c['scenarios'][name]['financing_policy'] = dict(base_fp)
        c['scenarios']['stress']['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False,
                                                        'max_annual_debt_increase': 0.1}
        out = self._eval(c)
        self.assertFalse(out['stress_diagnostics']['financing_policy']['allow_new_debt'])
        # Base has a policy; omitting it in a scenario is more permissive and rejected.
        c = self._case(); c['scenarios']['base']['financing_policy'] = dict(base_fp)
        for name in ('bear', 'bull', 'stress'):
            c['scenarios'][name]['financing_policy'] = dict(base_fp)
        c['scenarios']['bear'].pop('financing_policy')
        with self.assertRaisesRegex(ValueError, 'at least as restrictive as base'):
            self._eval(c)

    def test_stress_optimistic_drivers_and_nwc_rejected(self):
        c = self._case(); b = c['scenarios']['base']['years'][0]; s = c['scenarios']['stress']['years'][0]
        s['nwc_ratio'] = b['nwc_ratio'] - 0.05
        with self.assertRaisesRegex(ValueError, 'stress scenario working capital'):
            self._eval(c)
        c = self._case(); b = c['scenarios']['base']['years'][0]; s = c['scenarios']['stress']['years'][0]
        s['price_growth'] = b['price_growth'] + 0.01
        with self.assertRaisesRegex(ValueError, 'stress scenario must not be more optimistic'):
            self._eval(c)
        c = self._case(); b = c['scenarios']['base']['years'][0]; s = c['scenarios']['stress']['years'][0]
        s['volume_growth'] = b['volume_growth'] + 0.01
        with self.assertRaisesRegex(ValueError, 'stress scenario must not be more optimistic'):
            self._eval(c)


class P2_03BuildCaseTests(unittest.TestCase):
    def test_build_case_supports_p2_03_policies_and_convergence_flag(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['model']['terminal']['convergence_check'] = False
                s['model']['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'parent_eps_pe',
                                                  'rationale': 'parent EPS exit policy'}
                s['model']['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                                                'timing_fraction': 0.5, 'cancellation_fraction': 0.5,
                                                'price_rule': {'method': 'fixed', 'price': 20}}
                s['model']['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                                  'max_annual_debt_increase': 0.0}
                for key in ('valuation_policy', 'buyback_policy', 'financing_policy'):
                    s['model']['provenance'][key] = {'kind': 'judgment', 'rationale': 'test policy provenance',
                                                     'metrics': ['revenue']}
                s['model']['provenance']['terminal.convergence_check'] = {
                    'kind': 'judgment', 'rationale': 'explicit convergence policy', 'metrics': ['revenue']}
                case, info = build(s, db)
                for model_obj in case['scenarios'].values():
                    self.assertFalse(model_obj['terminal']['convergence_check'])
                    self.assertEqual(model_obj['valuation_policy']['mode'], 'parent_eps_pe')
                    self.assertEqual(model_obj['buyback_policy']['version'], 'buyback-policy-1')
                    self.assertEqual(model_obj['financing_policy']['version'], 'financing-policy-1')
                for key in ('valuation_policy', 'buyback_policy', 'financing_policy'):
                    self.assertIn(key, case['baseline_provenance'])
                r = pipeline.evaluate(db, case)
                self.assertEqual(r['missing_baseline_provenance'], [])
                self.assertTrue(all(v['arithmetic'] == 'PASS' for v in r['arithmetic_audit'].values()))
                self.assertEqual(r['decision']['action'], 'DEFER')
            finally:
                db.close()

    def test_build_case_convergence_check_validation(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec(); s['model']['terminal']['convergence_check'] = 'yes'
                with self.assertRaisesRegex(ValueError, 'convergence_check must be boolean'):
                    build(s, db)
                # Stress scenario explicit growth is negative; a 2% terminal growth fails convergence check.
                s = bc_spec(); s['model']['terminal']['convergence_check'] = True
                with self.assertRaisesRegex(ValueError, 'terminal growth exceeds explicit-period'):
                    build(s, db)
            finally:
                db.close()


class P2_03ReviewFixTests(unittest.TestCase):
    def test_valuation_policy_version_required_and_operating_exit_without_exit_pe_in_builder(self):
        m = model(); m['valuation_policy'] = {'mode': 'parent_eps_pe', 'rationale': 'no version'}
        with self.assertRaisesRegex(ValueError, 'valuation_policy version'):
            forecast(m)
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec(); del s['model']['exit_pe']
                s['model']['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'operating_ev_bridge',
                                                  'rationale': 'operating EV bridge', 'exit_ev_fcff': 12.0}
                s['model']['provenance']['valuation_policy'] = {'kind': 'judgment',
                                                               'rationale': 'operating exit policy',
                                                               'metrics': ['revenue']}
                case_out, info = build(s, db)
                for model_obj in case_out['scenarios'].values():
                    self.assertNotIn('exit_pe', model_obj)
                    self.assertEqual(model_obj['valuation_policy']['mode'], 'operating_ev_bridge')
                r = pipeline.evaluate(db, case_out)
                self.assertEqual(r['missing_baseline_provenance'], [])
                self.assertTrue(all(v['arithmetic'] == 'PASS' for v in r['arithmetic_audit'].values()))
            finally:
                db.close()

    def test_build_case_fixed_buyback_allows_zero_legacy_price_and_convergence_true(self):
        from test_build_case import spec as bc_spec, fixture, driver
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec(); s['model']['terminal']['convergence_check'] = True
                s['model']['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                                                'timing_fraction': 0.5, 'cancellation_fraction': 0.5,
                                                'price_rule': {'method': 'fixed', 'price': 20.0}}
                s['model']['provenance']['buyback_policy'] = {'kind': 'judgment', 'rationale': 'buyback policy',
                                                              'metrics': ['revenue']}
                s['model']['provenance']['terminal.convergence_check'] = {
                    'kind': 'judgment', 'rationale': 'explicit convergence gate', 'metrics': ['revenue']}
                for name in ('bear', 'base', 'bull', 'stress'):
                    d = driver({'volume_growth': 0.03, 'price_growth': 0.01, 'buyback_price': 0.0})
                    s['scenarios'][name] = {'flat': d}
                case_out, info = build(s, db)
                for model_obj in case_out['scenarios'].values():
                    self.assertIs(model_obj['terminal']['convergence_check'], True)
                    self.assertEqual(model_obj['years'][0]['buyback_price'], 0.0)
                r = pipeline.evaluate(db, case_out)
                self.assertEqual(r['missing_baseline_provenance'], [])
            finally:
                db.close()

    def test_build_case_scenario_financing_policy_and_provenance(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['scenarios']['stress']['financing_policy'] = {
                    'version': 'financing-policy-1', 'allow_new_debt': False}
                case_out, info = build(s, db)
                self.assertEqual(case_out['scenarios']['stress']['financing_policy']['allow_new_debt'], False)
                self.assertEqual(case_out['baseline_provenance']['financing_policy.stress']['evidence_ids'], [])
                self.assertIn('provenance unresolved: financing_policy.stress', info['warnings'])
                s['model']['provenance']['financing_policy.stress'] = {
                    'kind': 'judgment', 'rationale': 'stress financing constraint', 'metrics': ['revenue']}
                case_out, info = build(s, db)
                self.assertTrue(case_out['baseline_provenance']['financing_policy.stress']['evidence_ids'])
                r = pipeline.evaluate(db, case_out)
                self.assertEqual(r['missing_baseline_provenance'], [])
                self.assertFalse(r['stress_diagnostics']['financing_policy']['allow_new_debt'])
            finally:
                db.close()

    def test_pipeline_stress_valuation_and_other_optimistic_drivers_rejected(self):
        base_case = lambda: json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        def case():
            c = base_case(); c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                                      valuation_date_basis='year_end_approximation'); return c
        def evaluate(c):
            with tempfile.TemporaryDirectory() as td:
                with Store(Path(td) / 'db.sqlite') as db:
                    return pipeline.evaluate(db, c)
        for mutate, label in (
            (lambda c: c['scenarios']['stress'].update(wacc=0.05), 'wacc'),
            (lambda c: c['scenarios']['stress'].update(terminal={'growth': 0.05, 'incremental_roic': 0.2}), 'terminal'),
            (lambda c: c['scenarios']['stress'].update(exit_pe=20.0), 'exit_pe'),
        ):
            c = case(); mutate(c)
            with self.assertRaisesRegex(ValueError, 'scenario starting point differs: '+label):
                evaluate(c)
        for mutate, label in (
            (lambda c: c['scenarios']['stress']['years'][0].update(tax_rate=0.0), 'tax rate'),
            (lambda c: c['scenarios']['stress']['years'][0].update(interest_rate=0.0), 'interest rate'),
            (lambda c: c['scenarios']['stress']['years'][0].update(capex=0.1), 'capex'),
            (lambda c: c['scenarios']['stress']['years'][0].update(da=10.0), 'da'),
            (lambda c: c['scenarios']['stress']['years'][0].update(investment_income=50.0), 'investment income'),
            (lambda c: c['scenarios']['stress']['years'][0].update(payout=0.9), 'payout'),
            (lambda c: c['scenarios']['stress']['years'][0].update(buyback=5.0), 'buyback'),
            (lambda c: c['scenarios']['stress']['years'][0].update(debt_change=2.0), 'debt_change'),
        ):
            c = case(); mutate(c)
            with self.assertRaisesRegex(ValueError, 'stress scenario must not be more optimistic', msg=label):
                evaluate(c)
        c = case(); c['scenarios']['stress']['years'][0]['capex'] = c['scenarios']['base']['years'][0]['capex'] + 1.0
        c['scenarios']['stress']['years'][0]['tax_rate'] = c['scenarios']['base']['years'][0]['tax_rate'] + 0.02
        out = evaluate(c)
        for key in ('min_tax_rate', 'max_interest_rate', 'min_capex', 'max_da', 'min_payout',
                    'max_buyback', 'max_debt_change', 'wacc', 'terminal_growth', 'exit_pe'):
            self.assertIn(key, out['stress_diagnostics'])

    def test_build_case_stress_optimism_is_rejected(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['scenarios']['stress']['start']['tax_rate'] = 0.0
                s['scenarios']['stress']['end']['tax_rate'] = 0.0
                with self.assertRaisesRegex(ValueError, 'stress scenario must not be more optimistic'):
                    build(s, db)
            finally:
                db.close()

    def test_financing_allow_false_with_larger_numeric_limit_is_allowed_as_stricter(self):
        c = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                 valuation_date_basis='year_end_approximation')
        base_fp = {'version': 'financing-policy-1', 'allow_new_debt': True, 'max_annual_debt_increase': 0.1}
        for name in c['scenarios']:
            c['scenarios'][name]['financing_policy'] = dict(base_fp)
        c['scenarios']['stress']['financing_policy'] = {'version': 'financing-policy-1',
                                                        'allow_new_debt': False, 'max_annual_debt_increase': 0.2}
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        self.assertFalse(out['stress_diagnostics']['financing_policy']['allow_new_debt'])
        self.assertIn('financing_policy.stress', out['missing_baseline_provenance'])


class P2_03CashFloorAndBuybackFixTests(unittest.TestCase):
    def test_buyback_capped_by_cash_above_reserves_and_minimum_cash_floor(self):
        m = dynamic_model(); m['minimum_cash'] = 0.0
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 1.0,
                               'timing_fraction': 1.0, 'cancellation_fraction': 1.0,
                               'price_rule': {'method': 'fixed', 'price': 100.0}}
        m['years'][0] = dict(m['years'][0], buyback=40.0)
        r = forecast(m); reconstruct(m, r); audit_model(m, r)
        row = r['rows'][0]
        floor = max(m['minimum_cash'], row['operating_cash'] + row['restricted_cash'])
        self.assertAlmostEqual(row['cash'], floor)
        self.assertAlmostEqual(row['excess_cash'], 0.0)
        self.assertLess(row['buyback_actual'], 40.0)
        self.assertAlmostEqual(row['buyback_actual'], row['buyback_price_used'] *
                               (m['base']['shares'] - row['shares']))

    def test_buyback_fraction_cap_is_exact(self):
        def run_with(frac):
            m = dynamic_model(); m['minimum_cash'] = 0.0
            m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': frac,
                                   'timing_fraction': 1.0, 'cancellation_fraction': 1.0,
                                   'price_rule': {'method': 'fixed', 'price': 100.0}}
            m['years'][0] = dict(m['years'][0], buyback=1000.0)
            r = forecast(m); reconstruct(m, r); audit_model(m, r)
            return r
        r10, r25 = run_with(0.10), run_with(0.25)
        a10, a25 = r10['rows'][0]['buyback_actual'], r25['rows'][0]['buyback_actual']
        self.assertGreater(a10, 0); self.assertAlmostEqual(a25 / a10, 2.5)

    def test_negative_minimum_cash_rejected_everywhere(self):
        m = model(); m['minimum_cash'] = -100.0
        with self.assertRaisesRegex(ValueError, 'minimum_cash must be nonnegative'):
            forecast(m)
        good = forecast(model()); bad = model(); bad['minimum_cash'] = -100.0
        with self.assertRaisesRegex(ValueError, 'minimum_cash'):
            reconstruct(bad, good)
        with self.assertRaisesRegex(ValueError, 'minimum_cash'):
            audit_model(bad, good)

    def test_prior_eps_path_with_zero_buyback_does_not_require_positive_prior_eps(self):
        m = model(); m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'operating_ev_bridge',
                                              'rationale': 'operating exit', 'exit_ev_fcff': 12.0}
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 1.0,
                               'timing_fraction': 1.0, 'cancellation_fraction': 1.0,
                               'price_rule': {'method': 'prior_eps_pe', 'multiple': 10.0, 'base_eps': 5.0}}
        m['years'][1] = dict(m['years'][1], minority_profit=15.0, buyback=0.0)
        m['years'][2] = dict(m['years'][2], buyback=0.0)
        r = forecast(m); reconstruct(m, r); audit_model(m, r)
        self.assertLess(r['rows'][1]['eps'], 0)
        self.assertEqual(r['rows'][2]['buyback_actual'], 0.0)
        self.assertEqual(r['rows'][2]['buyback_price_used'], 0.0)
        bad = copy.deepcopy(m); bad['years'][2] = dict(bad['years'][2], buyback=0.5)
        with self.assertRaisesRegex(ValueError, 'prior EPS must be positive'):
            forecast(bad)

    def test_timing_fraction_endpoints_and_operating_exit_cash_interest(self):
        def run_timing(t):
            m = model()
            m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 1.0,
                                   'timing_fraction': t, 'cancellation_fraction': 0.5,
                                   'price_rule': {'method': 'fixed', 'price': 20.0}}
            r = forecast(m); reconstruct(m, r); audit_model(m, r)
            return r
        r0, r1 = run_timing(0.0), run_timing(1.0)
        self.assertAlmostEqual(r0['rows'][0]['weighted_average_shares'], r0['rows'][0]['shares'])
        self.assertAlmostEqual(r1['rows'][0]['weighted_average_shares'], model()['base']['shares'])
        m = model(); m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'operating_ev_bridge',
                                              'rationale': 'operating exit', 'exit_ev_fcff': 12.0}
        m['years'] = [dict(y, cash_interest_income=10.0, investment_income=10.0) for y in m['years']]
        r = forecast(m); reconstruct(m, r); audit_model(m, r)
        last = r['rows'][-1]; ev = r['exit_valuation']
        self.assertAlmostEqual(ev['bridge_items']['excess_cash'],
                               last['cash'] - last['operating_cash'] - last['restricted_cash'])
        self.assertAlmostEqual(ev['equity_value'], ev['enterprise_value'] + sum(ev['bridge_items'].values()))
        self.assertAlmostEqual(r['rows'][0]['cash_interest_income'], 10.0)

    def test_terminal_convergence_reinvestment_rate_and_tamper_tolerance(self):
        m = model(); m['terminal'] = {'growth': 0.02, 'incremental_roic': 0.025, 'convergence_check': True}
        with self.assertRaisesRegex(ValueError, 'terminal reinvestment rate is inconsistent'):
            forecast(m)
        good_m = model(); good_r = forecast(good_m)
        for path, label in (
            (lambda t: t['valuation'].__setitem__('explicit_pv', t['valuation']['explicit_pv'] + 1.0), 'explicit_pv'),
            (lambda t: t['valuation'].__setitem__('terminal_pv', t['valuation']['terminal_pv'] + 1.0), 'terminal_pv'),
            (lambda t: t['valuation'].__setitem__('bridge_method', 'NOK'), 'bridge_method'),
            (lambda t: t['valuation_policy'].__setitem__('exit_ev_fcff', 12.0), 'parent extra multiple'),
            (lambda t: t['valuation_policy'].__setitem__('legacy_default', 1), 'legacy_default int'),
            (lambda t: t['exit_valuation'].__setitem__('note', 'misleading note'), 'exit note'),
            (lambda t: t['rows'][0].__setitem__('revenue', t['rows'][0]['revenue'] + 5e-5), 'row tolerance'),
            (lambda t: t.__setitem__('extra_key', 1), 'result extra key'),
        ):
            t = copy.deepcopy(good_r); path(t)
            with self.assertRaises(ValueError, msg='reconstruct '+label):
                reconstruct(good_m, t)
            with self.assertRaises(ValueError, msg='audit '+label):
                audit_model(good_m, t)

    def test_legacy_entry_rejects_p2_03_policies(self):
        import sys
        sys.path.insert(0, str(ROOT)) if False else None
        text = (ROOT / 'tests' / 'fixtures' / 'v2_regression' / 'v2_1_synthetic_case.json').read_text(encoding='utf-8')
        fixture = json.loads(text)
        fixture['scenarios']['base']['buyback_policy'] = {'version': 'buyback-policy-1',
                                                          'price_rule': {'method': 'fixed', 'price': 20}}
        from vip.legacy_run import run as legacy_run
        with self.assertRaisesRegex(ValueError, 'legacy V2.1 entry does not support P2-03 policy'):
            legacy_run(fixture)


if __name__ == '__main__':
    unittest.main()
