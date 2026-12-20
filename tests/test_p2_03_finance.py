"""P2-03 tests: F-03 exit valuation modes, F-04 buybacks, F-06 terminal, F-07 stress, F-08 bridge."""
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


def audited(m):
    r = forecast(m)
    reconstruct(m, r)
    audit_model(m, r)
    return r


def policy(mode, **extra):
    p = {'version': 'valuation-policy-1', 'mode': mode, 'rationale': 'explicit policy choice'}
    p.update(extra); return p


class F03ExitValuationTests(unittest.TestCase):
    def test_parent_eps_pe_has_no_bridge_add_and_capitalizes_cash_interest_once(self):
        m = model()
        m['years'] = [dict(y, cash_interest_income=10.0, investment_income=10.0, equity_method_income=0.0,
                           fair_value_change=0.0, disposal_gain=0.0, disposal_proceeds=0.0) for y in m['years']]
        m['valuation_policy'] = policy('parent_eps_pe')
        r = audited(m)
        ev = r['exit_valuation']
        self.assertEqual(ev['mode'], 'parent_eps_pe')
        self.assertFalse(ev['bridge_added']); self.assertEqual(ev['bridge_items'], {})
        self.assertAlmostEqual(ev['per_share'], r['rows'][-1]['eps'] * m['exit_pe'])
        self.assertAlmostEqual(r['exit_price'], ev['per_share'])
        # Changing bridge composition without changing operations must not alter parent-EPS exit value.
        m2 = copy.deepcopy(m)
        m2['base']['cash'] -= 10.0; m2['base']['investments'] += 10.0
        m2['bridge']['cash'] -= 10.0; m2['bridge']['investments'] += 10.0
        r2 = audited(m2)
        self.assertAlmostEqual(r2['exit_valuation']['per_share'], ev['per_share'])

    def test_operating_ev_bridge_adds_terminal_bridge_once(self):
        m = model(); m['valuation_policy'] = policy('operating_ev_bridge', exit_ev_fcff=12)
        r = audited(m); ev = r['exit_valuation']; last = r['rows'][-1]
        self.assertEqual(ev['mode'], 'operating_ev_bridge')
        self.assertTrue(ev['bridge_added'])
        self.assertAlmostEqual(ev['enterprise_value'], r['terminal_fcff'] * 12)
        expected = {
            'excess_cash': last['cash'] - last['operating_cash'] - last['restricted_cash'],
            'investments': last['investments'],
            'debt': -last['debt'],
            'minority_equity': -last['minority_equity'],
            'other_claims': -m['bridge']['other_claims'],
        }
        self.assertEqual(set(ev['bridge_items']), set(expected))
        for k, v in expected.items():
            self.assertAlmostEqual(ev['bridge_items'][k], v)
        self.assertAlmostEqual(ev['equity_value'], ev['enterprise_value'] + sum(expected.values()))
        self.assertAlmostEqual(ev['per_share'], ev['equity_value'] / last['shares'])
        self.assertAlmostEqual(r['exit_price'], ev['per_share'])

    def test_valuation_policy_validation(self):
        m = model(); m['valuation_policy'] = policy('operating_ev_bridge')
        with self.assertRaisesRegex(ValueError, 'exit_ev_fcff'):
            forecast(m)
        m['valuation_policy'] = policy('unknown')
        with self.assertRaisesRegex(ValueError, 'valuation_policy.mode'):
            forecast(m)
        m['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'parent_eps_pe'}
        with self.assertRaisesRegex(ValueError, 'rationale'):
            forecast(m)


class F04BuybackTests(unittest.TestCase):
    def run_price(self, price, **overrides):
        m = model()
        rule = {'method': 'fixed', 'price': price}
        bp = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
              'timing_fraction': 0.5, 'cancellation_fraction': 0.5, 'price_rule': rule}
        bp.update(overrides)
        m['buyback_policy'] = bp
        return audited(m), m

    def test_higher_price_cancels_fewer_shares_and_distinguishes_treasury_weighted_average(self):
        low, m = self.run_price(20); high, _ = self.run_price(40)
        rl, rh = low['rows'][0], high['rows'][0]
        self.assertGreater(rl['cancelled_shares'], rh['cancelled_shares'])
        self.assertGreater(rl['treasury_shares'], 0)
        self.assertAlmostEqual(rl['cancelled_shares'] + rl['treasury_shares'], rl['buyback_actual'] / 20)
        self.assertAlmostEqual(rl['shares'], m['base']['shares'] - rl['buyback_actual'] / 20)
        self.assertAlmostEqual(rl['weighted_average_shares'],
                               m['base']['shares'] - (rl['buyback_actual'] / 20) * (1 - 0.5))
        self.assertGreater(rl['weighted_average_shares'], rl['shares'])
        self.assertAlmostEqual(rl['eps'], rl['net_income_parent'] / rl['weighted_average_shares'])
        self.assertAlmostEqual(rh['eps'], rh['net_income_parent'] / rh['weighted_average_shares'])
        self.assertGreater(rl['eps'], rh['eps'])

    def test_buyback_amount_is_capped_by_available_free_cash_policy(self):
        m = model(); m['years'][0] = dict(m['years'][0], buyback=1000.0)
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.25,
                               'timing_fraction': 1.0, 'cancellation_fraction': 1.0,
                               'price_rule': {'method': 'fixed', 'price': 20}}
        r = audited(m); row = r['rows'][0]
        self.assertLess(row['buyback_actual'], 1000.0)
        floor = max(m['minimum_cash'], row['operating_cash'] + row['restricted_cash'])
        self.assertGreaterEqual(row['cash'], floor - 1e-9)
        self.assertGreaterEqual(row['excess_cash'], -1e-9)
        # The buyback is exactly min(desired, free cash above the combined floor x policy fraction).
        cash_before = row['cash'] + row['buyback_actual']
        self.assertAlmostEqual(row['buyback_actual'], min(1000.0, max(0.0, cash_before - floor) * 0.25))

    def test_prior_eps_pe_price_path_uses_prior_period_eps_without_circularity(self):
        m = model()
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 1.0,
                               'timing_fraction': 1.0, 'cancellation_fraction': 1.0,
                               'price_rule': {'method': 'prior_eps_pe', 'multiple': 10, 'base_eps': 5.0}}
        r = audited(m)
        self.assertAlmostEqual(r['rows'][0]['buyback_price_used'], 50.0)
        self.assertAlmostEqual(r['rows'][1]['buyback_price_used'], 10 * r['rows'][0]['eps'])
        self.assertAlmostEqual(r['rows'][2]['buyback_price_used'], 10 * r['rows'][1]['eps'])
        self.assertAlmostEqual(r['rows'][0]['buyback_actual'], 0.5)

    def test_buyback_policy_validation(self):
        m = model(); m['buyback_policy'] = {'version': 'bad', 'price_rule': {'method': 'fixed', 'price': 20}}
        with self.assertRaisesRegex(ValueError, 'buyback_policy version'):
            forecast(m)
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 2,
                               'price_rule': {'method': 'fixed', 'price': 20}}
        with self.assertRaisesRegex(ValueError, 'max_fraction_of_free_cash'):
            forecast(m)
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                               'price_rule': {'method': 'prior_eps_pe', 'multiple': 10}}
        with self.assertRaisesRegex(ValueError, 'base_eps'):
            forecast(m)


class F06TerminalTests(unittest.TestCase):
    def test_terminal_convergence_and_diagnostics_warning(self):
        m = model(); m['years'][-1] = dict(m['years'][-1], volume_growth=0.0, price_growth=0.0)
        m['terminal'] = {'growth': 0.02, 'incremental_roic': 0.15, 'convergence_check': True}
        with self.assertRaisesRegex(ValueError, 'terminal growth exceeds explicit-period'):
            forecast(m)
        m2 = model(); r = audited(m2)
        self.assertIn('terminal_diagnostics', r)
        self.assertTrue(r['terminal_diagnostics']['converged_with_explicit'])
        self.assertGreater(r['terminal_diagnostics']['terminal_reinvestment_rate'], 0)
        self.assertIn('terminal_share_ev', r['terminal_diagnostics'])
        # High terminal share emits a warning through the model result.
        m3 = model(); m3['wacc'] = 0.07; m3['terminal']['growth'] = 0.03
        r3 = forecast(m3)
        self.assertGreater(r3['terminal_diagnostics']['terminal_share_ev'], 0.6)
        self.assertTrue(any('terminal value exceeds 60%' in w for w in r3['warnings']))
        # Non-converged legacy model warns without breaking old inputs.
        m4 = model(); m4['years'][-1] = dict(m4['years'][-1], volume_growth=0.0, price_growth=0.0)
        r4 = forecast(m4)
        self.assertFalse(r4['terminal_diagnostics']['converged_with_explicit'])
        self.assertTrue(any('convergence not demonstrated' in w for w in r4['warnings']))

    def test_terminal_growth_and_reinvestment_constraints_preserved(self):
        m = model(); m['terminal']['growth'] = 0.15
        with self.assertRaisesRegex(ValueError, 'feasible reinvestment'):
            forecast(m)
        m = model(); m['wacc'] = 0.01
        with self.assertRaises(ValueError):
            forecast(m)


class F07StressAndFinancingTests(unittest.TestCase):
    def test_financing_constraint_enforced(self):
        m = model(); m['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False}
        m['years'][0] = dict(m['years'][0], debt_change=0.5)
        r = forecast(m); reconstruct(m, r); audit_model(m, r)
        self.assertEqual(r['status'], 'SURVIVAL_RISK')
        self.assertEqual(r['survival_risk']['trigger'], 'financing_constraint')
        self.assertIsNone(r['valuation'])
        self.assertEqual(r['rows'], [])
        m2 = model(); m2['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                                'max_annual_debt_increase': 0.1}
        m2['years'][0] = dict(m2['years'][0], debt_change=0.2)
        r2 = forecast(m2); reconstruct(m2, r2); audit_model(m2, r2)
        self.assertEqual(r2['status'], 'SURVIVAL_RISK')
        self.assertEqual(r2['survival_risk']['trigger'], 'financing_constraint')
        m3 = model(); m3['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                                'max_annual_debt_increase': 0.1}
        r = audited(m3)
        self.assertAlmostEqual(r['rows'][0]['debt'], m3['base']['debt'])
        with self.assertRaisesRegex(ValueError, 'allow_new_debt'):
            forecast(model() | {'financing_policy': {'version': 'financing-policy-1', 'allow_new_debt': 'no'}})

    def case(self):
        c = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                 valuation_date_basis='year_end_approximation')
        return c

    def test_stress_scenario_must_be_explicitly_worse_or_equal_and_reports_diagnostics(self):
        c = self.case(); c['scenarios']['stress']['years'][0]['ebit_margin'] = 0.30
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with self.assertRaisesRegex(ValueError, 'stress scenario'):
                    pipeline.evaluate(db, c)
        c = self.case()
        c['scenarios']['stress']['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False}
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        self.assertIn('stress_diagnostics', out)
        sd = out['stress_diagnostics']
        self.assertIn('min_revenue_growth', sd); self.assertIn('min_ebit_margin', sd)
        self.assertIn('financing_policy', sd); self.assertEqual(sd['financing_policy']['allow_new_debt'], False)
        self.assertTrue(sd['liquidity_ok'])
        self.assertTrue(any('not a maximum possible loss guarantee' in w for w in out['warnings']))
        self.assertEqual(out['decision']['action'], 'DEFER')

    def test_stress_financing_violation_is_blocked(self):
        c = self.case()
        policy = {'version': 'financing-policy-1', 'allow_new_debt': False}
        for name in c['scenarios']:
            c['scenarios'][name]['financing_policy'] = dict(policy)
            c['scenarios'][name]['years'][0]['debt_change'] = 0.5 if name in ('base', 'stress') else 0.0
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        self.assertIn('base', out['survival_scenarios'])
        self.assertIn('stress', out['survival_scenarios'])
        self.assertEqual(out['gates']['solvency']['status'], 'FAIL')
        self.assertEqual(out['decision']['action'], 'DEFER')
        self.assertIsNone(out['value_range']['per_share']['base'])
        self.assertEqual(out['combined_stress']['status'], 'SURVIVAL_RISK')


class F08TimingAndBridgeTests(unittest.TestCase):
    def test_bridge_attribution_sum_and_no_parent_pe_double_count(self):
        m = model(); r = audited(m)
        self.assertEqual(set(r['valuation']['bridge_items']),
                         {'cash', 'restricted_cash', 'operating_cash', 'investments', 'debt', 'minority_value', 'other_claims'})
        self.assertAlmostEqual(sum(r['valuation']['bridge_items'].values()), r['valuation']['net_nonoperating'])
        m_p = model(); m_p['valuation_policy'] = policy('parent_eps_pe'); rp = audited(m_p)
        self.assertFalse(rp['exit_valuation']['bridge_added'])
        self.assertAlmostEqual(rp['exit_valuation']['per_share'], rp['rows'][-1]['eps'] * m_p['exit_pe'])
        m_o = model(); m_o['valuation_policy'] = policy('operating_ev_bridge', exit_ev_fcff=10)
        ro = audited(m_o)
        last = ro['rows'][-1]
        self.assertAlmostEqual(ro['exit_valuation']['bridge_items']['excess_cash'],
                               last['cash'] - last['operating_cash'] - last['restricted_cash'])

    def test_base_year_is_excluded_from_projection(self):
        m = model(); m['years'][0]['year'] = 2026
        with self.assertRaisesRegex(ValueError, 'forecast dates invalid'):
            forecast(m)
        r = forecast(model())
        self.assertEqual([x['year'] for x in r['rows']], list(range(2027, 2037)))


if __name__ == '__main__':
    unittest.main()
