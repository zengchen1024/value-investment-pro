"""P2-01: frozen V2.0/V2.1 regression fixtures and known-defect expectations (F-01..F-08)."""
import copy
import json
import sys
import unittest
from pathlib import Path

from _support import ROOT
from vip.engine import forecast, dcf
from vip.legacy_run import run as legacy_run
from test_engine import model

FIXTURES = ROOT / 'tests' / 'fixtures' / 'v2_regression'


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


class HistoricalRegressionTests(unittest.TestCase):
    def test_v2_0_catl_dcf_fixture_reproduces_old_results(self):
        old = load('catl_v2_0_dcf.json')
        expected = {'bear': 148.65, 'base': 377.89, 'bull': 609.69, 'stress': 97.32}
        for k, x in old.items():
            b = dict(cash=-x['net_claims'], restricted_cash=0, operating_cash=0, investments=0,
                     debt=0, minority_value=0, other_claims=0)
            flows = [dict(year=2026 + i, fcff=f) for i, f in enumerate(x['flows'])]
            with self.assertRaises(ValueError):
                dcf(flows, 2026, x['discount'], x['terminal_growth'], b, x['shares'],
                    x['flows'][-1] * (1 + x['terminal_growth']))
            v = dcf(flows[1:], 2026, x['discount'], x['terminal_growth'], b, x['shares'],
                    x['flows'][-1] * (1 + x['terminal_growth']))['per_share']
            self.assertAlmostEqual(v, expected[k], places=2)

    def test_v2_1_legacy_synthetic_case_baseline_reproduces(self):
        case = load('v2_1_synthetic_case.json')
        expected = load('v2_1_legacy_expected.json')
        out = legacy_run(case)
        self.assertEqual(out['version'], expected['version'])
        self.assertEqual(out['decision']['action'], expected['decision'])
        for name, exp in expected['scenarios'].items():
            got = out['scenarios'][name]
            self.assertAlmostEqual(got['valuation']['per_share'], exp['per_share'], places=8)
            self.assertAlmostEqual(got['valuation']['equity_value'], exp['equity_value'], places=8)
            self.assertAlmostEqual(got['valuation']['enterprise_value'], exp['enterprise_value'], places=8)
            self.assertAlmostEqual(got['investor_irr'], exp['investor_irr'], places=8)
            self.assertAlmostEqual(got['buy_ceiling'], exp['buy_ceiling'], places=8)
            self.assertAlmostEqual(got['exit_price'], exp['exit_price'], places=8)

    def test_v2_1_engine_model_baseline_reproduces(self):
        fixture = load('v2_1_engine_regression.json')
        result = forecast(fixture['model'])
        exp = fixture['expected']
        for key in ('exit_price', 'investor_irr', 'buy_ceiling', 'return_ceiling', 'terminal_fcff'):
            self.assertAlmostEqual(result[key], exp[key], places=8)
        for key in ('enterprise_value', 'equity_value', 'per_share'):
            self.assertAlmostEqual(result['valuation'][key], exp['valuation'][key], places=8)
        for got, want in zip(result['rows'], exp['rows']):
            for key, value in want.items():
                self.assertAlmostEqual(got[key], value, places=8, msg=f'{got["year"]}.{key}')


def with_equity_method():
    m = model()
    m['years'] = [dict(y, tax_rate=0.0, payout=0.0, investment_income=0.0, equity_method_income=100.0,
                       dividend_received=0.0, fair_value_change=0.0, disposal_gain=0.0, disposal_proceeds=0.0)
                  for y in m['years']]
    return m


class KnownDefectExpectations(unittest.TestCase):
    @unittest.expectedFailure
    def test_f01_non_cash_equity_method_income_does_not_increase_cash(self):
        m = with_equity_method()
        base = copy.deepcopy(m)
        base['years'] = [dict(y, equity_method_income=0.0) for y in base['years']]
        rb = forecast(base); r = forecast(m)
        self.assertAlmostEqual(r['rows'][0]['cash'], rb['rows'][0]['cash'])
        self.assertAlmostEqual(r['rows'][0]['investments'], m['base']['investments'] + 100.0)
        self.assertAlmostEqual(r['rows'][0]['equity'], rb['rows'][0]['equity'] + 100.0)

    @unittest.expectedFailure
    def test_f01_dividend_received_reduces_investment_book_and_balances(self):
        m = model()
        m['base']['investments'] = 100.0; m['base']['equity'] = 150.0
        m['bridge']['investments'] = 100.0
        m['years'] = [dict(y, tax_rate=0.2, investment_income=0.0,
                           dividend_received=(30.0 if i == 0 else 0.0)) for i, y in enumerate(m['years'])]
        r = forecast(m)
        self.assertAlmostEqual(r['rows'][0]['investments'], 70.0)
        self.assertAlmostEqual(r['rows'][0]['net_income_parent'],
                               (r['rows'][0]['ebit'] - m['base']['debt'] * m['years'][0]['interest_rate']) * 0.8 - 0.5)
        self.assertAlmostEqual(r['rows'][0]['cash'] + r['rows'][0]['investments'] + r['rows'][0]['ppe'] + r['rows'][0]['nwc'],
                               r['rows'][0]['debt'] + r['rows'][0]['equity'])

    @unittest.expectedFailure
    def test_f02_dynamic_operating_cash_scales_with_cost_and_feeds_fcff(self):
        m = model(); base_cost = 100 * 0.85
        m['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 1.2,
                            'base_operating_cost': base_cost, 'restricted_cash_mode': 'fixed'}
        m['bridge']['operating_cash'] = base_cost / 12 * 1.2
        doubled = copy.deepcopy(m)
        doubled['base']['revenue'] = 200.0; doubled['base']['nwc'] = -20.0
        doubled['base']['cash'] = 80.0; doubled['base']['ppe'] = 80.0
        doubled['base']['debt'] = 40.0; doubled['base']['equity'] = 120.0; doubled['base']['investments'] = 20.0
        doubled['bridge'].update(cash=80.0, investments=20.0, debt=40.0)
        doubled['cash_policy'] = dict(m['cash_policy'], base_operating_cost=base_cost * 2)
        doubled['bridge']['operating_cash'] = base_cost * 2 / 12 * 1.2
        r1 = forecast(m); r2 = forecast(doubled)
        self.assertAlmostEqual(r2['rows'][0]['operating_cash'], r1['rows'][0]['operating_cash'] * 2)
        self.assertAlmostEqual(r2['rows'][0]['cash'] + r2['rows'][0]['investments'] + r2['rows'][0]['ppe'] + r2['rows'][0]['nwc'],
                               r2['rows'][0]['debt'] + r2['rows'][0]['equity'])
        self.assertGreater(r1['cash_policy']['base_operating_cash'], 0)

    @unittest.expectedFailure
    def test_f03_exit_valuation_modes_are_explicit_and_do_not_double_count_bridge(self):
        p = model(); p['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'parent_eps_pe',
                                              'rationale': 'full parent earnings multiple'}
        rp = forecast(p)
        self.assertFalse(rp['exit_valuation']['bridge_added'])
        self.assertEqual(rp['exit_valuation']['bridge_items'], {})
        self.assertAlmostEqual(rp['exit_price'], rp['rows'][-1]['eps'] * p['exit_pe'])
        b = model(); b['valuation_policy'] = {'version': 'valuation-policy-1', 'mode': 'operating_ev_bridge',
                                              'rationale': 'operating EV multiple plus non-operating bridge',
                                              'exit_ev_fcff': 12}
        rb = forecast(b)
        self.assertTrue(rb['exit_valuation']['bridge_added'])
        self.assertAlmostEqual(rb['exit_valuation']['enterprise_value'], rb['terminal_fcff'] * 12)
        self.assertAlmostEqual(rb['exit_valuation']['equity_value'],
                               rb['exit_valuation']['enterprise_value'] + sum(rb['exit_valuation']['bridge_items'].values()))
        self.assertAlmostEqual(rb['exit_valuation']['per_share'],
                               rb['exit_valuation']['equity_value'] / rb['rows'][-1]['shares'])

    @unittest.expectedFailure
    def test_f04_buyback_policy_higher_price_buys_fewer_shares_and_respects_cash_policy(self):
        def run_with_price(price):
            m = model()
            m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                                   'timing_fraction': 0.5, 'cancellation_fraction': 0.5,
                                   'price_rule': {'method': 'fixed', 'price': price}}
            return forecast(m)['rows'][0]
        low = run_with_price(20); high = run_with_price(40)
        self.assertGreater(low['cancelled_shares'], high['cancelled_shares'])
        self.assertGreater(low['treasury_shares'], 0)
        self.assertAlmostEqual(low['cancelled_shares'] + low['treasury_shares'], low['buyback_actual'] / 20)
        self.assertLess(low['weighted_average_shares'], low['shares'])
        self.assertLessEqual(low['buyback_actual'], model()['years'][0]['buyback'])
        self.assertGreater(low['treasury_shares'], low['cancelled_shares'])

    @unittest.expectedFailure
    def test_f05_nwc_classification_rejects_inconsistent_base_and_lists_accounts(self):
        m = model()
        m['nwc_policy'] = {'version': 'nwc-map-1',
                           'classification': {'inventory': 'operating', 'receivables': 'operating',
                                              'payables': 'operating', 'provisions': 'operating',
                                              'deferred_revenue': 'operating', 'deferred_tax': 'non_operating',
                                              'short_term_debt': 'financing'},
                           'rationales': {k: 'explicit policy rationale' for k in
                                          ('inventory', 'receivables', 'payables', 'provisions', 'deferred_revenue',
                                           'deferred_tax', 'short_term_debt')},
                           'components': {'inventory': 10, 'receivables': 5, 'payables': -15, 'provisions': -8,
                                          'deferred_revenue': -2, 'deferred_tax': -2, 'short_term_debt': -10}}
        with self.assertRaisesRegex(ValueError, 'base nwc must equal classified operating components'):
            forecast(m)
        r = forecast(m)
        self.assertEqual(r['nwc_policy']['version'], 'nwc-map-1')
        self.assertEqual(r['nwc_policy']['operating_total'], -10)
        self.assertEqual(r['nwc_policy']['financing_total'], -10)
        self.assertEqual(r['nwc_policy']['non_operating_total'], -2)

    @unittest.expectedFailure
    def test_f06_terminal_convergence_diagnostics_and_warning(self):
        m = model(); m['years'][-1] = dict(m['years'][-1], volume_growth=0.0, price_growth=0.0)
        m['terminal'] = {'growth': 0.02, 'incremental_roic': 0.15, 'convergence_check': True}
        with self.assertRaisesRegex(ValueError, 'terminal growth exceeds explicit-period'):
            forecast(m)
        m2 = model(); r = forecast(m2)
        self.assertIn('terminal_diagnostics', r)
        self.assertTrue(r['terminal_diagnostics']['converged_with_explicit'])
        self.assertIn('terminal_share_ev', r['terminal_diagnostics'])

    @unittest.expectedFailure
    def test_f07_financing_constraint_and_stress_diagnostics(self):
        m = model(); m['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False}
        m['years'][0] = dict(m['years'][0], debt_change=0.5)
        with self.assertRaisesRegex(ValueError, 'financing constraint'):
            forecast(m)
        m2 = model(); m2['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': True,
                                                'max_annual_debt_increase': 0.1}
        self.assertAlmostEqual(forecast(m2)['rows'][0]['debt'], m2['base']['debt'])

    @unittest.expectedFailure
    def test_f08_bridge_items_attributed_once_and_base_year_flows_excluded(self):
        m = model(); r = forecast(m)
        self.assertEqual(set(r['valuation']['bridge_items']),
                         {'cash', 'restricted_cash', 'operating_cash', 'investments', 'debt', 'minority_value', 'other_claims'})
        self.assertAlmostEqual(sum(r['valuation']['bridge_items'].values()), r['valuation']['net_nonoperating'])
        self.assertEqual([x['year'] for x in r['rows']], list(range(2027, 2037)))
        self.assertNotEqual(r['exit_valuation']['mode'], None)


if __name__ == '__main__':
    unittest.main()
