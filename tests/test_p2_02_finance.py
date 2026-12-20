"""P2-02 tests: F-01 non-operating cash realization, F-02 dynamic cash, F-05 NWC mapping."""
import copy
import json
import unittest
from pathlib import Path

from _support import ROOT
from vip.engine import forecast
from vip.v3.independent import reconstruct
from vip.audit import audit_model
from vip.analytics import nwc_sensitivity, nwc_classification_sensitivity
from vip.v3 import pipeline
from test_engine import model


def audited(m):
    r = forecast(m)
    reconstruct(m, r)
    audit_model(m, r)
    return r


def base_nwc_policy(components=None):
    comps = components or {'inventory': 10, 'receivables': 5, 'payables': -15, 'provisions': -8,
                           'deferred_revenue': -2, 'deferred_tax': -2, 'short_term_debt': -10}
    return {'version': 'nwc-map-1',
            'classification': {'inventory': 'operating', 'receivables': 'operating', 'payables': 'operating',
                               'provisions': 'operating', 'deferred_revenue': 'operating',
                               'deferred_tax': 'non_operating', 'short_term_debt': 'financing'},
            'rationales': {k: 'explicit policy rationale' for k in
                           ('inventory', 'receivables', 'payables', 'provisions', 'deferred_revenue',
                            'deferred_tax', 'short_term_debt')},
            'components': dict(comps)}


class F01NonOperatingTests(unittest.TestCase):
    def test_equity_method_income_100_is_non_cash_and_rolls_investment_asset(self):
        m = model()
        m['years'] = [dict(y, tax_rate=0.0, payout=0.0, investment_income=100.0,
                           equity_method_income=100.0, fair_value_change=0.0, disposal_gain=0.0,
                           disposal_proceeds=0.0, dividend_received=0.0) for y in m['years']]
        base = copy.deepcopy(m)
        base['years'] = [dict(y, investment_income=0.0, equity_method_income=0.0) for y in base['years']]
        rb = audited(base); r = audited(m)
        self.assertAlmostEqual(r['rows'][0]['cash'], rb['rows'][0]['cash'])
        self.assertAlmostEqual(r['rows'][0]['investments'], m['base']['investments'] + 100.0)
        self.assertAlmostEqual(r['rows'][0]['equity'], rb['rows'][0]['equity'] + 100.0)
        self.assertAlmostEqual(r['rows'][0]['net_income_parent'], rb['rows'][0]['net_income_parent'] + 100.0)
        self.assertAlmostEqual(r['rows'][-1]['investments'], m['base']['investments'] + 1000.0)

    def test_dividend_received_reduces_investment_book_without_profit_double_count(self):
        m = model()
        m['base']['investments'] = 100.0; m['base']['equity'] = 150.0; m['bridge']['investments'] = 100.0
        m['years'] = [dict(y, tax_rate=0.2, investment_income=0.0,
                           dividend_received=(30.0 if i == 0 else 0.0)) for i, y in enumerate(m['years'])]
        base = copy.deepcopy(m)
        base['years'] = [dict(y, dividend_received=0.0) for y in base['years']]
        rb = audited(base); r = audited(m)
        self.assertAlmostEqual(r['rows'][0]['investments'], 70.0)
        self.assertAlmostEqual(r['rows'][0]['cash'], rb['rows'][0]['cash'] + 30.0)
        self.assertAlmostEqual(r['rows'][0]['net_income_parent'], rb['rows'][0]['net_income_parent'])
        self.assertAlmostEqual(r['rows'][0]['equity'], rb['rows'][0]['equity'])
        self.assertAlmostEqual(r['rows'][1]['investments'], 70.0)

    def test_equity_method_book_gross_tax_explicit_and_dividend_distribution(self):
        m = model()
        m['base']['investments'] = 10.0; m['base']['equity'] = 60.0; m['bridge']['investments'] = 10.0
        m['years'] = [dict(y, tax_rate=0.2, payout=0.0, investment_income=100.0,
                           equity_method_income=100.0, dividend_received=100.0) for y in m['years'][:1]] + \
                     [dict(y, tax_rate=0.2, payout=0.0, investment_income=0.0,
                           equity_method_income=0.0, dividend_received=0.0) for y in m['years'][1:]]
        r = audited(m); row = r['rows'][0]
        self.assertAlmostEqual(row['investments'], 10.0)  # +100 gross accrual -100 dividend
        self.assertAlmostEqual(row['non_operating_tax_paid'], 20.0)
        self.assertAlmostEqual(row['non_operating_cash_flow'], 80.0)
        self.assertAlmostEqual(row['net_income_parent'], (row['ebit'] - 20 * 0.03 + 100.0) * 0.8 - 0.5)
        # Showing the gross asset roll with explicit tax allows the distribution case at nonzero tax.
        self.assertAlmostEqual(row['cash'] + row['investments'] + row['ppe'] + row['nwc'],
                               row['debt'] + row['equity'])
        m2 = copy.deepcopy(m)
        m2['years'] = [dict(y, tax_rate=0.2, payout=0.0, investment_income=100.0,
                            equity_method_income=100.0, dividend_received=0.0) for y in m2['years'][:1]] + \
                      [dict(y, tax_rate=0.2, payout=0.0, investment_income=0.0,
                            equity_method_income=0.0, dividend_received=0.0) for y in m2['years'][1:]]
        r2 = audited(m2)
        self.assertAlmostEqual(r2['rows'][0]['investments'], 110.0)
        self.assertAlmostEqual(r2['rows'][0]['non_operating_cash_flow'], -20.0)

    def test_disposal_gain_and_cash_proceeds_remove_book_value_and_pay_tax(self):
        m = model()
        m['base']['investments'] = 100.0; m['base']['equity'] = 150.0; m['bridge']['investments'] = 100.0
        first = dict(tax_rate=0.2, payout=0.0, investment_income=20.0,
                     disposal_gain=20.0, disposal_proceeds=50.0)
        rest = dict(tax_rate=0.2, payout=0.0, investment_income=0.0,
                    disposal_gain=0.0, disposal_proceeds=0.0)
        m['years'] = [dict(y, **(first if i == 0 else rest)) for i, y in enumerate(m['years'])]
        base = copy.deepcopy(m)
        base['years'] = [dict(y, tax_rate=0.2, payout=0.0, investment_income=0.0,
                              disposal_gain=0.0, disposal_proceeds=0.0) for y in base['years']]
        rb = audited(base); r = audited(m)
        self.assertAlmostEqual(r['rows'][0]['investments'], 70.0)
        self.assertAlmostEqual(r['rows'][0]['cash'], rb['rows'][0]['cash'] + 46.0)
        self.assertAlmostEqual(r['rows'][0]['equity'], rb['rows'][0]['equity'] + 16.0)
        self.assertAlmostEqual(r['rows'][0]['non_operating_income'], 20.0)

    def test_fair_value_change_is_non_cash_and_negative_change_reduces_asset(self):
        m = model()
        m['years'] = [dict(y, tax_rate=0.2, payout=0.0, investment_income=30.0, fair_value_change=30.0,
                           equity_method_income=0.0, disposal_gain=0.0, disposal_proceeds=0.0) for y in m['years'][:1]] + \
                     [dict(y, tax_rate=0.2, payout=0.0, investment_income=-10.0, fair_value_change=-10.0,
                           equity_method_income=0.0, disposal_gain=0.0, disposal_proceeds=0.0) for y in m['years'][1:2]] + \
                     [dict(y, tax_rate=0.2, payout=0.0, investment_income=0.0, fair_value_change=0.0,
                           equity_method_income=0.0, disposal_gain=0.0, disposal_proceeds=0.0) for y in m['years'][2:]]
        base = copy.deepcopy(m)
        base['years'] = [dict(y, investment_income=0.0, fair_value_change=0.0) for y in base['years']]
        rb = audited(base); r = audited(m)
        self.assertAlmostEqual(r['rows'][0]['cash'], rb['rows'][0]['cash'] - 30.0 * 0.2)
        self.assertAlmostEqual(r['rows'][0]['investments'], m['base']['investments'] + 30.0)
        self.assertAlmostEqual(r['rows'][1]['investments'], r['rows'][0]['investments'] - 10.0)
        self.assertAlmostEqual(r['rows'][1]['cash'] - rb['rows'][1]['cash'], (-30.0 + 10.0) * 0.2)
        self.assertAlmostEqual(r['rows'][0]['non_operating_tax_paid'], 6.0)

    def test_split_consistency_optional_fields_and_negative_values(self):
        m = model()
        m['years'] = [dict(y, cash_interest_income=10.0, equity_method_income=5.0, investment_income=99.0)
                      for y in m['years']]
        with self.assertRaisesRegex(ValueError, 'investment_income must equal split'):
            forecast(m)
        # Split-only rows are accepted without the legacy aggregate or nwc_ratio keys.
        split_only = model()
        for y in split_only['years']:
            y.pop('investment_income'); y.pop('nwc_ratio')
        split_only['years'] = [dict(y, nwc_ratio=y_base['nwc_ratio'],
                                    cash_interest_income=10.0, equity_method_income=5.0)
                               for y, y_base in zip(split_only['years'], model()['years'])]
        r = audited(split_only)
        self.assertAlmostEqual(r['rows'][0]['cash_interest_income'], 10.0)
        # Negative legacy aggregate and explicit negative cash-interest inputs behave consistently.
        neg_legacy = model(); neg_legacy['years'] = [dict(y, investment_income=-5.0) for y in neg_legacy['years']]
        r_legacy = forecast(neg_legacy)
        self.assertAlmostEqual(r_legacy['rows'][0]['cash_interest_income'], -5.0)
        neg_split = model(); neg_split['years'] = [dict(y, investment_income=-5.0, cash_interest_income=-5.0,
                                                        dividend_received=0.0) for y in neg_split['years']]
        r_split = forecast(neg_split)
        self.assertAlmostEqual(r_split['rows'][0]['cash_interest_income'], -5.0)
        self.assertAlmostEqual(r_split['rows'][0]['non_operating_income'], -5.0)
        legacy = audited(model())
        self.assertAlmostEqual(legacy['rows'][0]['cash_interest_income'], 0.2)
        self.assertEqual(legacy['rows'][0]['dividend_received'], 0.0)


class F02DynamicCashTests(unittest.TestCase):
    def dynamic_model(self, scale=1.0):
        m = model()
        for k in ('revenue', 'nwc', 'cash', 'debt', 'ppe', 'equity', 'minority_equity', 'investments'):
            m['base'][k] *= scale
        # Keep share count unchanged to isolate revenue/cost scaling economics.
        m['bridge'].update(cash=m['base']['cash'], debt=m['base']['debt'],
                           investments=m['base']['investments'], minority_value=m['base']['minority_equity'])
        base_cost = 85.0 * scale
        m['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 1.2,
                            'base_operating_cost': base_cost, 'restricted_cash_mode': 'operating_cost_months',
                            'restricted_cash_months': 0.5}
        m['bridge']['operating_cash'] = base_cost / 12 * 1.2
        m['bridge']['restricted_cash'] = base_cost / 12 * 0.5
        if scale != 1.0:
            m['years'] = [dict(y, da=y['da'] * scale, capex=y['capex'] * scale) for y in m['years']]
        return m

    def test_dynamic_reserves_scale_with_cost_and_fcff_balance_and_bridge(self):
        r1 = audited(self.dynamic_model(1.0)); r2 = audited(self.dynamic_model(2.0))
        self.assertAlmostEqual(r2['rows'][0]['operating_cash'], r1['rows'][0]['operating_cash'] * 2)
        self.assertAlmostEqual(r2['rows'][0]['restricted_cash'], r1['rows'][0]['restricted_cash'] * 2)
        self.assertAlmostEqual(r2['rows'][0]['nwc'], r1['rows'][0]['nwc'] * 2)
        self.assertAlmostEqual(r2['rows'][0]['fcff'], r1['rows'][0]['fcff'] * 2)
        self.assertGreater(r1['cash_policy']['base_operating_cash'], 0)
        for r in (r1, r2):
            for row in r['rows']:
                self.assertAlmostEqual(row['cash'] + row['investments'] + row['ppe'] + row['nwc'],
                                       row['debt'] + row['equity'])
                self.assertGreaterEqual(row['cash'], 8 - 1e-9)
                self.assertAlmostEqual(row['cash'], row['excess_cash'] + row['operating_cash'] + row['restricted_cash'])
            bridge = r['valuation']['bridge_items']
            self.assertAlmostEqual(sum(bridge.values()), r['valuation']['net_nonoperating'])
            self.assertAlmostEqual(bridge['operating_cash'], -r['cash_policy']['base_operating_cash'])
            self.assertAlmostEqual(bridge['restricted_cash'], -r['cash_policy']['base_restricted_cash'])
        # Operating cash change is deducted from FCFF; cash roll remains articulated.
        row = r1['rows'][0]; prev_op = r1['cash_policy']['base_operating_cash']; prev_res = r1['cash_policy']['base_restricted_cash']
        expected_fcff = row['nopat'] + 4 - 5 - (row['nwc'] - (-10)) - (row['operating_cash'] - prev_op) - (row['restricted_cash'] - prev_res)
        self.assertAlmostEqual(row['fcff'], expected_fcff)

    def test_dynamic_policy_validation_liquidity_and_fixed_restricted_mode(self):
        m = self.dynamic_model()
        bad = copy.deepcopy(m); bad['bridge']['operating_cash'] += 1
        with self.assertRaisesRegex(ValueError, 'base operating cash must match'):
            forecast(bad)
        bad2 = copy.deepcopy(m); bad2['cash_policy']['restricted_cash_months'] = 9
        with self.assertRaisesRegex(ValueError, 'base restricted cash must match'):
            forecast(bad2)
        tight = copy.deepcopy(m); tight['minimum_cash'] = 100
        rt = forecast(tight)
        self.assertEqual(rt['status'], 'SURVIVAL_RISK')
        self.assertEqual(rt['survival_risk']['trigger'], 'liquidity_shortfall')
        self.assertIsNone(rt['valuation'])
        self.assertIn('liquidity shortfall', rt['survival_risk']['message'])
        reconstruct(tight, rt); audit_model(tight, rt)
        fixed = copy.deepcopy(m)
        fixed['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 1.2,
                                'base_operating_cost': 85.0, 'restricted_cash_mode': 'fixed'}
        fixed['bridge']['restricted_cash'] = 1.0
        r = audited(fixed)
        self.assertTrue(all(abs(x['restricted_cash'] - 1.0) < 1e-12 for x in r['rows']))


    def test_scaled_restricted_cash_affects_fcff_and_valuation_vs_fixed(self):
        m = self.dynamic_model()
        rolling = audited(m)
        fixed = copy.deepcopy(m)
        fixed['cash_policy'] = {'version': 'cash-policy-1', 'operating_cash_months': 1.2,
                                'base_operating_cost': 85.0, 'restricted_cash_mode': 'fixed'}
        fixed_r = audited(fixed)
        # Same base restricted reserve, but rolling mode locks more cash as cost grows.
        self.assertGreater(rolling['rows'][0]['restricted_cash'], fixed_r['rows'][0]['restricted_cash'])
        self.assertLess(rolling['rows'][0]['fcff'], fixed_r['rows'][0]['fcff'])
        self.assertNotAlmostEqual(rolling['valuation']['per_share'], fixed_r['valuation']['per_share'])
        self.assertLess(rolling['valuation']['per_share'], fixed_r['valuation']['per_share'])

class F05NwcTests(unittest.TestCase):
    def test_nwc_policy_validation_rationale_and_base_mismatch(self):
        m = model(); m['nwc_policy'] = base_nwc_policy()
        r = audited(m)
        self.assertEqual(r['nwc_policy']['version'], 'nwc-map-1')
        self.assertEqual(r['nwc_policy']['operating_total'], -10)
        self.assertEqual(r['nwc_policy']['financing_total'], -10)
        self.assertEqual(r['nwc_policy']['non_operating_total'], -2)
        bad = copy.deepcopy(m); bad['nwc_policy']['version'] = 'unknown'
        with self.assertRaisesRegex(ValueError, 'nwc_policy version'):
            forecast(bad)
        bad = copy.deepcopy(m); del bad['nwc_policy']['rationales']['provisions']
        with self.assertRaisesRegex(ValueError, 'rationales must cover'):
            forecast(bad)
        bad = copy.deepcopy(m); bad['nwc_policy']['classification']['inventory'] = 'other'
        with self.assertRaisesRegex(ValueError, 'invalid class'):
            forecast(bad)
        bad = copy.deepcopy(m); bad['nwc_policy']['components']['inventory'] = 20
        with self.assertRaisesRegex(ValueError, 'base nwc must equal classified operating components'):
            forecast(bad)

    def test_year_components_exclude_financing_non_operating_and_flag_unwind_outflow(self):
        m = model(); m['nwc_policy'] = base_nwc_policy()
        m['years'] = [dict(y, nwc_components=dict(m['nwc_policy']['components'])) for y in m['years']]
        # Year 0 keeps base operating NWC (-10). Year 1 worsens to -15 (cash inflow).
        # Year 2 unwinds to -5 (delta +10 -> cash outflow warning). Financing/non-operating
        # accounts are perturbed without affecting NWC or FCFF.
        m['years'][1] = dict(m['years'][1], nwc_components=dict(m['nwc_policy']['components'], inventory=5))
        m['years'][2] = dict(m['years'][2], nwc_components=dict(m['nwc_policy']['components'], inventory=15,
                                                               deferred_tax=-50, short_term_debt=-90))
        r = audited(m)
        self.assertAlmostEqual(r['rows'][1]['nwc'], -15.0)
        self.assertAlmostEqual(r['rows'][2]['nwc'], -5.0)
        self.assertEqual(r['rows'][1]['nwc_method'], 'components')
        self.assertTrue(any('negative NWC unwinding' in w and '2029' in w for w in r['warnings']))
        # Changing only financing/non-operating components does not change row economics.
        m2 = copy.deepcopy(m)
        m2['years'][1]['nwc_components'] = dict(m2['years'][1]['nwc_components'], deferred_tax=-40,
                                                short_term_debt=-70)
        r2 = audited(m2)
        self.assertEqual(r2['rows'][1]['nwc'], r['rows'][1]['nwc'])
        self.assertAlmostEqual(r2['rows'][1]['fcff'], r['rows'][1]['fcff'])
        self.assertAlmostEqual(r2['rows'][1]['net_income_parent'], r['rows'][1]['net_income_parent'])

    def test_component_nwc_sensitivity_and_classification_sensitivity(self):
        m = model(); m['nwc_policy'] = base_nwc_policy()
        m['years'] = [dict(y, nwc_components=dict(m['nwc_policy']['components'])) for y in m['years']]
        base = audited(m)
        sens = nwc_sensitivity(m, base)
        self.assertEqual({x['status'] for x in sens}, {'OK'})
        self.assertEqual({x['method'] for x in sens}, {'operating_component_scale'})
        self.assertNotAlmostEqual(sens[0]['per_share'], sens[1]['per_share'])
        self.assertNotAlmostEqual(sens[0]['per_share'], base['valuation']['per_share'])
        cls_sens = nwc_classification_sensitivity(m, base)
        self.assertTrue(cls_sens)
        provision = next(x for x in cls_sens if x['account'] == 'provisions' and x['to_class'] == 'non_operating')
        self.assertNotEqual(provision['nwc_year1_delta'], 0)
        self.assertNotEqual(provision['fcff_year1_delta'], 0)
        self.assertEqual(provision['warning'], 'FCFF delta holds other cash flows constant; balance-sheet reclassification is not rerun.')

    def test_nwc_component_projection_requires_policy_and_single_method(self):
        m = model(); m['years'][0] = dict(m['years'][0], nwc_components={'inventory': 1})
        with self.assertRaisesRegex(ValueError, 'nwc_components requires nwc_policy'):
            forecast(m)
        m2 = model(); m2['nwc_policy'] = base_nwc_policy()
        m2['years'] = [dict(y, nwc_components=dict(m2['nwc_policy']['components'])) if i < 5 else dict(y)
                       for i, y in enumerate(m2['years'])]
        with self.assertRaisesRegex(ValueError, 'consistent component projection'):
            forecast(m2)


    def test_nwc_unwind_warning_reaches_pipeline_and_sensitivity_runs(self):
        case = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        case.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                    valuation_date_basis='year_end_approximation')
        # Use one consistent scenario across bear/base/bull/stress to satisfy ordering while
        # exercising a negative-NWC unwind in the final explicit year.
        base = copy.deepcopy(case['scenarios']['base'])
        for row in base['years']:
            row['nwc_ratio'] = -0.1
        base['years'][-1]['nwc_ratio'] = -0.05
        for name in ('bear', 'base', 'bull', 'stress'):
            case['scenarios'][name] = copy.deepcopy(base)
        # nwc_sensitivity uses model/result directly; pipeline output wires warning + sensitivity.
        sens = nwc_sensitivity(base, forecast(base))
        self.assertTrue(all(x['status'] == 'OK' for x in sens))
        self.assertNotAlmostEqual(sens[0]['per_share'], sens[1]['per_share'])
        import tempfile
        from vip.v3.store import Store
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, case)
        self.assertIn('nwc_sensitivity', out)
        self.assertIn('nwc_classification_sensitivity', out)
        self.assertEqual(len(out['nwc_sensitivity']), 2)
        self.assertTrue(any('negative NWC unwinding' in w for w in out['warnings']))


if __name__ == '__main__':
    unittest.main()
