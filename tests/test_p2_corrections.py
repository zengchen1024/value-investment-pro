"""P2 corrections: structured applicability, survival risk, combined stress, dividend shares, evidence binding."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from _support import ROOT
from vip.engine import forecast, decide
from vip.v3.independent import reconstruct
from vip.audit import audit_model
from vip.analytics import combined_stress, sensitivity
from vip.v3 import pipeline
from vip.v3.store import Store, canonical, sha
from test_engine import model


def audited(m):
    r = forecast(m)
    reconstruct(m, r)
    audit_model(m, r)
    return r


def dynamic_model():
    from test_p2_03_review import dynamic_model as dm
    return dm()


class StructuredApplicabilityCorrectionTests(unittest.TestCase):
    def test_structured_arbitrary_negation_and_mixed_distress(self):
        ok = {'company_type': 'non_financial_operating', 'operating_status': 'going_concern'}
        self.assertEqual(pipeline.model_applicability(ok)['status'], 'APPLICABLE')
        for arbitrary in ('non-financial manufacturing', '制造业（不涉及金融业务）', 'not a bank',
                          'arbitrary text', 'unknown', 'N/A', '其他', '', None):
            r = pipeline.model_applicability({'company_type': arbitrary, 'operating_status': 'going_concern'})
            self.assertEqual(r['status'], 'UNKNOWN', arbitrary)
        for mixed in (
            {'company_type': 'non_financial_operating', 'operating_status': 'restructuring'},
            {'company_type': 'non_financial_operating', 'operating_status': 'bankrupt_restructuring'},
            {'company_type': 'non_financial_operating_bankrupt', 'operating_status': 'going_concern'},
            {'company_type': 'bank', 'operating_status': 'bankruptcy'},
            {'company_type': 'non_financial_operating', 'operating_status': '破产重整'},
            {'company_type': 'non_financial_operating', 'operating_status': 'distressed'},
        ):
            self.assertEqual(pipeline.model_applicability(mixed)['status'], 'NOT_APPLICABLE', mixed)
        self.assertEqual(pipeline.model_applicability({'industry': '银行'})['status'], 'UNKNOWN')
        self.assertEqual(pipeline.model_applicability({'company_type': 'non_financial_operating'})['status'], 'UNKNOWN')
        # Recognized financial and distress descriptions remain excluded even when embedded in free text.
        for financial in ('bank_holding', 'insurance_company', 'securities_firm', 'financial_company',
                          'investment_bank', '金融控股', '商业银行'):
            r = pipeline.model_applicability({'company_type': financial, 'operating_status': 'going_concern'})
            self.assertEqual(r['status'], 'NOT_APPLICABLE', financial)
        for distress in ('重大资产重组', '公司重组', 'financially_distressed_company', 'cease_going_concern_company'):
            r = pipeline.model_applicability({'company_type': 'non_financial_operating', 'operating_status': distress})
            self.assertEqual(r['status'], 'NOT_APPLICABLE', distress)
        # Negated distress is not evidence of going-concern applicability.
        for negated in ('not restructuring', 'non-restructuring', 'not bankrupt', '非破产',
                        'going_concern_and_not_restructuring'):
            r = pipeline.model_applicability({'company_type': 'non_financial_operating', 'operating_status': negated})
            self.assertEqual(r['status'], 'UNKNOWN', negated)
        # Industry contradiction cannot be promoted to APPLICABLE by a structured declaration.
        for industry in ('银行', 'restructuring'):
            r = pipeline.model_applicability({'company_type': 'non_financial_operating',
                                              'operating_status': 'going_concern', 'industry': industry})
            self.assertEqual(r['status'], 'NOT_APPLICABLE', industry)
        self.assertEqual(pipeline.model_applicability({'company_type': 'non_financial_operating',
                                                       'operating_status': 'going_concern',
                                                       'industry': '非银行软件'})['status'], 'APPLICABLE')


class NegativeMarginAndSurvivalTests(unittest.TestCase):
    def test_reasonable_negative_margin_with_recovery_is_valued(self):
        m = model(); m['years'][0] = dict(m['years'][0], ebit_margin=-0.1)
        r = audited(m)
        self.assertEqual(r['status'], 'VALUED')
        self.assertLess(r['rows'][0]['ebit'], 0)
        self.assertLess(r['rows'][0]['nopat'], 0)
        self.assertIsNone(r['survival_risk'])
        self.assertIsNotNone(r['valuation']['per_share'])

    def test_excessive_negative_margin_rejected_as_input(self):
        m = model(); m['years'][0] = dict(m['years'][0], ebit_margin=-2.5)
        with self.assertRaisesRegex(ValueError, 'ebit_margin must be within'):
            forecast(m)

    def test_liquidity_and_financing_failures_are_structured_without_valuation(self):
        m = model(); m['minimum_cash'] = 100
        r = audited(m)
        self.assertEqual(r['status'], 'SURVIVAL_RISK')
        self.assertIsNone(r['valuation'])
        for key in ('exit_price', 'exit_valuation', 'investor_irr', 'buy_ceiling', 'return_ceiling', 'terminal_diagnostics'):
            self.assertIsNone(r[key])
        risk = r['survival_risk']
        self.assertEqual(risk['trigger'], 'liquidity_shortfall')
        self.assertEqual(risk['year'], 2027)
        self.assertTrue(risk['valuation_withheld'])
        self.assertIn('explicit financing, restructuring or liquidation/distress model', risk['required_model'])
        self.assertAlmostEqual(risk['shortfall'], risk['required_cash_floor'] - risk['cash'])
        self.assertLess(risk['cash'], risk['required_cash_floor'])
        self.assertTrue(any('survival risk' in w for w in r['warnings']))

        m2 = model(); m2['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False}
        m2['years'][0] = dict(m2['years'][0], debt_change=0.5)
        r2 = audited(m2)
        self.assertEqual(r2['status'], 'SURVIVAL_RISK')
        self.assertEqual(r2['survival_risk']['trigger'], 'financing_constraint')
        self.assertEqual(r2['survival_risk']['year'], 2027)
        self.assertEqual(r2['rows'], [])
        self.assertIsNone(r2['valuation'])

    def test_negative_terminal_fcff_survival_has_no_fake_valuation(self):
        m = model()
        m['years'] = [dict(y, ebit_margin=0.02, tax_rate=0.2, payout=0.0) for y in m['years']]
        # Keep cash above the floor so terminal viability, not liquidity, is the trigger.
        m['minimum_cash'] = 0.0
        m['bridge']['operating_cash'] = 0.0; m['bridge']['restricted_cash'] = 0.0
        m['years'] = [dict(y, ebit_margin=-0.02, tax_rate=0.2, payout=0.0, capex=0.1, da=0.1, nwc_ratio=0.0, buyback=0.0,
                           minority_profit=0.0, minority_dividend=0.0) for y in m['years']]
        r = audited(m)
        self.assertEqual(r['status'], 'SURVIVAL_RISK')
        self.assertEqual(r['survival_risk']['trigger'], 'negative_terminal_fcff')
        self.assertLess(r['survival_risk']['terminal_fcff'], 0)
        self.assertIsNone(r['valuation'])

    def test_survival_result_tampering_is_caught_by_both_audits(self):
        m = model(); m['minimum_cash'] = 100
        r = forecast(m)
        t = copy.deepcopy(r); t['valuation'] = {'per_share': 50.0}
        for path, label in (
            (lambda x: x.__setitem__('valuation', {'per_share': 50.0}), 'fake valuation'),
            (lambda x: x['survival_risk'].__setitem__('trigger', 'negative_terminal_fcff'), 'trigger'),
            (lambda x: x['survival_risk'].__setitem__('cash', 999.0), 'cash'),
            (lambda x: x['survival_risk'].__setitem__('shortfall', 1.0), 'shortfall'),
            (lambda x: x.__setitem__('warnings', []), 'warning removal'),
            (lambda x: x['survival_risk'].__setitem__('message', 'forged survival message'), 'message'),
            (lambda x: x['rows'][0].__setitem__('cash', x['rows'][0]['cash'] + 1.0), 'row tamper'),
        ):
            t = copy.deepcopy(r); path(t)
            with self.assertRaises(ValueError, msg='reconstruct '+label):
                reconstruct(m, t)
            with self.assertRaises(ValueError, msg='audit '+label):
                audit_model(m, t)
        # Survival branches must also validate formula version and policy disclosures in both audits.
        m2 = model(); m2['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False}
        m2['years'][0] = dict(m2['years'][0], debt_change=0.5)
        r2 = forecast(m2)
        self.assertEqual(r2['status'], 'SURVIVAL_RISK')
        for mutate, label in (
            (lambda x: x.__setitem__('model_formula_version', 'forged-version'), 'formula version'),
            (lambda x: x['financing_policy'].__setitem__('allow_new_debt', True), 'financing policy'),
        ):
            t2 = copy.deepcopy(r2); mutate(t2)
            with self.assertRaises(ValueError, msg='reconstruct survival '+label):
                reconstruct(m2, t2)
            with self.assertRaises(ValueError, msg='audit survival '+label):
                audit_model(m2, t2)

    def test_valued_warning_order_matches_both_audits(self):
        m = model()
        m['wacc'] = 0.05
        m['terminal'] = dict(m['terminal'], growth=0.04)
        for y in m['years']:
            y.update(volume_growth=0.0, price_growth=0.0)
        r = audited(m)
        self.assertEqual(r['status'], 'VALUED')
        share_i = next(i for i, w in enumerate(r['warnings']) if 'terminal value exceeds 60%' in w)
        growth_i = next(i for i, w in enumerate(r['warnings']) if 'terminal growth exceeds' in w)
        self.assertLess(share_i, growth_i)

    def test_pipeline_returns_solvency_failure_and_defers_when_base_survival(self):
        c = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                 valuation_date_basis='year_end_approximation')
        for name in ('base', 'stress'):
            c['scenarios'][name]['years'] = [dict(y, ebit_margin=-0.5) for y in c['scenarios'][name]['years']]
        c['scenarios']['stress']['years'] = [dict(y, ebit_margin=-0.6) for y in c['scenarios']['stress']['years']]
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        self.assertIn('base', out['survival_scenarios'])
        self.assertIn('stress', out['survival_scenarios'])
        self.assertEqual(out['gates']['solvency']['status'], 'FAIL')
        self.assertEqual(out['decision']['action'], 'DEFER')
        self.assertIsNone(out['scenarios']['base']['valuation'])
        self.assertIsNone(out['value_range']['per_share']['base'])
        self.assertIsNone(out['downside']['stress_per_share'])
        self.assertEqual(out['sensitivity'], [])
        self.assertEqual(out['combined_stress']['status'], 'SURVIVAL_RISK')
        self.assertTrue(any('survival risk' in w for w in out['warnings']))


class CombinedStressTests(unittest.TestCase):
    def test_combined_stress_reuses_sensitivity_and_shrinks_value(self):
        m = model(); r = forecast(m)
        out = combined_stress(m, r)
        self.assertEqual(out['status'], 'OK')
        self.assertEqual(len(out['rows']), 4)
        for row in out['rows']:
            self.assertEqual(row['status'], 'OK')
            self.assertIsNotNone(row['valuation_per_share'])
            self.assertIsNotNone(row['exit_value_per_share'])
        wacc_effect = out['rows'][0]['valuation_per_share'] > out['rows'][2]['valuation_per_share']
        exit_effect = out['rows'][0]['exit_value_per_share'] > out['rows'][1]['exit_value_per_share']
        self.assertTrue(wacc_effect); self.assertTrue(exit_effect)
        # Zero shocks/unit factor reproduce base sensitivity and exit valuation.
        base = combined_stress(m, r, wacc_shocks=(0.0,), exit_multiple_factors=(1.0,))['rows'][0]
        self.assertAlmostEqual(base['valuation_per_share'], r['valuation']['per_share'])
        self.assertAlmostEqual(base['exit_value_per_share'], r['exit_price'])
        with self.assertRaises(ValueError):
            combined_stress(m, r, wacc_shocks=(-0.1,))
        with self.assertRaises(ValueError):
            combined_stress(m, r, exit_multiple_factors=(0,))
        with self.assertRaisesRegex(ValueError, 'invalid WACC'):
            combined_stress(m, r, wacc_shocks=(0.95,))
        with self.assertRaisesRegex(ValueError, 'invalid WACC'):
            combined_stress(dict(m, wacc=m['terminal']['growth']), r, wacc_shocks=(0.0,), exit_multiple_factors=(1.0,))

    def test_combined_stress_on_survival_is_structured_and_pipeline_exposes_both(self):
        m = model(); m['minimum_cash'] = 100; r = forecast(m)
        out = combined_stress(m, r)
        self.assertEqual(out['status'], 'SURVIVAL_RISK')
        self.assertEqual(out['rows'], [])
        self.assertIsNone(out.get('operating_stress_per_share'))
        c = json.loads((ROOT / 'examples' / 'synthetic_case.json').read_text(encoding='utf-8'))
        c.update(symbol='300750.SZ', as_of='2026-12-18', actual_period='2025-12-31',
                 valuation_date_basis='year_end_approximation')
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                ev = pipeline.evaluate(db, c)
        self.assertIn('stress_diagnostics', ev)
        self.assertIn('stress', ev['scenarios'])
        ce = ev['combined_stress']
        self.assertEqual(ce['status'], 'OK')
        self.assertEqual(ce['operating_stress_status'], 'VALUED')
        stress_ps = ev['scenarios']['stress']['valuation']['per_share']
        self.assertGreater(stress_ps, ce['rows'][-1]['valuation_per_share'])
        self.assertGreater(ev['scenarios']['stress']['exit_price'], ce['rows'][-1]['exit_value_per_share'])
        self.assertIn('downside_vs_base', ce['rows'][0])
        self.assertIn('not a maximum possible loss guarantee', ce['warning'])


class DividendShareTests(unittest.TestCase):
    def _policy_model(self, timing):
        m = model()
        m['buyback_policy'] = {'version': 'buyback-policy-1', 'max_fraction_of_free_cash': 0.5,
                               'timing_fraction': 0.5, 'cancellation_fraction': 0.5,
                               'dividend_timing': timing,
                               'price_rule': {'method': 'fixed', 'price': 20.0}}
        return m

    def test_eps_weighted_shares_differ_from_dividend_end_shares(self):
        m = self._policy_model('year_end'); r = audited(m); row = r['rows'][0]
        self.assertAlmostEqual(row['weighted_average_shares'], m['base']['shares'] - (row['buyback_actual']/20)*(1-0.5))
        self.assertAlmostEqual(row['dividend_shares'], row['shares'])
        self.assertNotAlmostEqual(row['dividend_shares'], row['weighted_average_shares'])
        self.assertEqual(row['dividend_timing'], 'year_end')
        self.assertAlmostEqual(row['eps'], row['net_income_parent']/row['weighted_average_shares'])
        self.assertAlmostEqual(row['dividend_per_share'], max(row['net_income_parent'], 0)*m['years'][0]['payout']/row['dividend_shares'])
        self.assertNotAlmostEqual(row['dividend_per_share'],
                                  max(row['net_income_parent'], 0)*m['years'][0]['payout']/row['weighted_average_shares'])
        self.assertEqual(r['buyback_policy']['dividend_timing'], 'year_end')

    def test_year_start_dividend_timing_uses_prior_shares(self):
        m = self._policy_model('year_start'); r = audited(m)
        self.assertEqual(r['rows'][0]['dividend_shares'], m['base']['shares'])
        self.assertAlmostEqual(r['rows'][1]['dividend_shares'], r['rows'][0]['shares'])
        self.assertAlmostEqual(r['rows'][0]['dividend_per_share'],
                               max(r['rows'][0]['net_income_parent'], 0)*m['years'][0]['payout']/m['base']['shares'])
        self.assertLess(r['rows'][0]['dividend_per_share'],
                        audited(self._policy_model('year_end'))['rows'][0]['dividend_per_share'])
        self.assertEqual(r['rows'][0]['dividend_timing'], 'year_start')

    def test_legacy_no_policy_keeps_end_shares_and_default_timing(self):
        m = model(); r = audited(m); row = r['rows'][0]
        self.assertEqual(row['dividend_timing'], 'year_end')
        self.assertAlmostEqual(row['dividend_shares'], row['shares'])
        self.assertAlmostEqual(row['dividend_shares'], row['weighted_average_shares'])
        self.assertAlmostEqual(row['dividend_per_share'], row['net_income_parent']*m['years'][0]['payout']/row['shares'])

    def test_survival_and_valued_independent_policy_tamper_rejected(self):
        good = self._policy_model('year_start'); r = forecast(good)
        t = copy.deepcopy(r); t['buyback_policy']['dividend_timing'] = 'year_end'
        with self.assertRaisesRegex(ValueError, 'independent buyback'):
            reconstruct(good, t)
        t2 = copy.deepcopy(r); t2['model_formula_version'] = 'forged'
        with self.assertRaisesRegex(ValueError, 'formula version'):
            reconstruct(good, t2)

    def test_invalid_dividend_timing_and_row_tamper_rejected(self):
        m = self._policy_model('mid_year')
        with self.assertRaisesRegex(ValueError, 'dividend_timing'):
            forecast(m)
        good = self._policy_model('year_end'); r = forecast(good)
        bad_model = copy.deepcopy(good); bad_model['buyback_policy']['dividend_timing'] = 'mid_year'
        with self.assertRaisesRegex(ValueError, 'dividend_timing'):
            reconstruct(bad_model, r)
        with self.assertRaisesRegex(ValueError, 'dividend_timing'):
            audit_model(bad_model, r)
        for field, value in (('dividend_shares', r['rows'][0]['dividend_shares'] + 0.01),
                             ('dividend_timing', 'year_start'),
                             ('dividend_per_share', r['rows'][0]['dividend_per_share'] + 0.01)):
            t = copy.deepcopy(r); t['rows'][0][field] = value
            with self.assertRaises(ValueError):
                reconstruct(good, t)
            with self.assertRaises(ValueError):
                audit_model(good, t)


class EvidenceBindingCorrectionTests(unittest.TestCase):
    def _base_case_and_bundle(self):
        from test_p2_04 import complete_case, fake_bundle
        c = complete_case()
        b = fake_bundle(c)
        b['fact_index'] = {'revenue': {'id': 'revenue', 'value': c['scenarios']['base']['base']['revenue'],
                                       'unit': 'CNY_bn', 'scope': 'consolidated', 'raw_id': 'raw_rev'}}
        return c, b

    def test_actual_derived_and_forecast_provenance_binding(self):
        c, b = self._base_case_and_bundle()
        self.assertEqual(pipeline.validate_forecast_provenance(c, b), [])
        self.assertEqual(pipeline.missing_provenance_keys(c, b), [])
        c['baseline_provenance']['revenue'] = {'kind': 'actual', 'rationale': 'archived actual',
                                               'evidence_ids': ['revenue']}
        self.assertNotIn('revenue', pipeline.missing_provenance_keys(c, b))
        b_bad = copy.deepcopy(b); b_bad['fact_index']['revenue']['value'] = 999.0
        issues = pipeline._provenance_issues(c, b_bad)[1]
        self.assertIn('revenue', issues)
        c_bad = copy.deepcopy(c); c_bad['baseline_provenance']['revenue']['evidence_ids'] = ['other']
        self.assertIn('revenue', pipeline._provenance_issues(c_bad, b)[1])
        c_actual_derived = copy.deepcopy(c)
        c_actual_derived['baseline_provenance']['nwc'] = {'kind': 'actual', 'rationale': 'x',
                                                          'evidence_ids': ['revenue']}
        self.assertIn('nwc', pipeline.missing_provenance_keys(c_actual_derived, b))
        c_derived = copy.deepcopy(c)
        c_derived['baseline_provenance']['nwc'] = {'kind': 'derived', 'rationale': 'residual mapping',
                                                   'evidence_ids': ['revenue']}
        self.assertIn('nwc', pipeline.missing_provenance_keys(c_derived, b))
        c_derived['baseline_provenance']['nwc'].update({'derivation': 'debt+equity-cash-ppe-investments',
                                                        'inputs': ['revenue']})
        self.assertNotIn('nwc', pipeline.missing_provenance_keys(c_derived, b))

    def test_price_value_mismatch_and_derived_inputs_subset_enforced(self):
        c, b = self._base_case_and_bundle()
        b['price'] = {'id': 'price_fact', 'value': c['scenarios']['base']['price']}
        b['source_ids'] = sorted(set(b['source_ids']) | {'price_fact'})
        c['baseline_provenance']['price'] = {'kind': 'actual', 'rationale': 'archived close',
                                             'evidence_ids': ['price_fact']}
        self.assertNotIn('price', pipeline.missing_provenance_keys(c, b))
        b_bad = copy.deepcopy(b); b_bad['price']['value'] = b_bad['price']['value'] + 1.0
        self.assertIn('price', pipeline._provenance_issues(c, b_bad)[1])
        c['baseline_provenance']['nwc'] = {'kind': 'derived', 'rationale': 'residual',
                                           'evidence_ids': ['revenue'], 'derivation': 'residual',
                                           'inputs': ['other']}
        b_bad2 = copy.deepcopy(b); b_bad2['source_ids'] = ['revenue', 'other']
        self.assertIn('nwc', pipeline._provenance_issues(c, b_bad2)[1])

    def test_forecast_provenance_aliases_split_variables_and_nested_types(self):
        c, b = self._base_case_and_bundle()
        # Split drivers are distinct assumptions; covering one does not cover the other.
        split = copy.deepcopy(c)
        split['forecast_provenance']['base'] = [r for r in split['forecast_provenance']['base']
                                                if r.get('variable') != 'minority_dividend']
        missing = pipeline.validate_forecast_provenance(split, b)
        self.assertIn('forecast_provenance.base.minority_dividend', missing)
        self.assertNotIn('forecast_provenance.base.minority_profit', missing)
        alias = copy.deepcopy(c)
        recs = alias['forecast_provenance']['base']
        recs[:] = [r for r in recs if r.get('variable') not in ('non_operating_income', 'buyback_price')]
        recs.append({'variable': 'investment_income', 'path': 'zero', 'evidence_ids': ['revenue'],
                     'rationale': 'x', 'counterarguments': ['y'], 'falsification_conditions': ['z']})
        recs.append({'variables': ['disposal_gain', 'equity_method_income', 'buyback_price'],
                     'path': 'zero', 'evidence_ids': ['revenue'], 'rationale': 'x',
                     'counterarguments': ['y'], 'falsification_conditions': ['z']})
        self.assertEqual(pipeline.validate_forecast_provenance(alias, b), [])
        nested = copy.deepcopy(c)
        nested['forecast_provenance']['base'][0]['variables'] = [['volume_growth']]
        self.assertIn('forecast_provenance.base', pipeline.validate_forecast_provenance(nested, b))
        self.assertIn('forecast_provenance.base', pipeline.validate_forecast_provenance(
            {**copy.deepcopy(c), 'forecast_provenance': {**c['forecast_provenance'],
             'base': [{'variable': ['volume_growth'], 'path': 'x', 'evidence_ids': ['revenue'],
                       'rationale': 'x', 'counterarguments': ['y'], 'falsification_conditions': ['z']}]}}, b))

    def test_build_case_survival_and_strict_forecast_provenance(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['company_type'] = 'non_financial_operating'
                s['operating_status'] = 'going_concern'
                s['model']['financing_policy'] = {'version': 'financing-policy-1', 'allow_new_debt': False}
                for sc in s['scenarios'].values():
                    if 'flat' in sc:
                        sc['flat']['debt_change'] = 1.0
                    else:
                        sc['start']['debt_change'] = 1.0; sc['end']['debt_change'] = 1.0
                case_surv, info_surv = build(s, db)
                self.assertEqual(info_surv['forecast_check']['base'], 'SURVIVAL_RISK')
                self.assertTrue(any('survival risk' in w for w in info_surv['warnings']))
                self.assertEqual(case_surv['operating_status'], 'going_concern')

                def fp(metric='revenue'):
                    return {name: [{'variable': var, 'path': 'x', 'metrics': [metric],
                                    'rationale': 'x', 'counterarguments': ['y'],
                                    'falsification_conditions': ['z']}
                                   for var in pipeline.FORECAST_VARIABLES]
                            for name in ('bear', 'base', 'bull', 'stress')}

                s2 = bc_spec(); s2['company_type'] = 'non_financial_operating'
                s2['operating_status'] = 'going_concern'; s2['forecast_provenance'] = fp()
                case2, info2 = build(s2, db)
                self.assertEqual(info2['forecast_check'], {k: 'PASS' for k in ('bear', 'base', 'bull', 'stress')})
                self.assertEqual(pipeline.validate_forecast_provenance(case2, pipeline.materialize(db, case2)), [])
                s3 = bc_spec(); s3['forecast_provenance'] = fp(); s3['company_type'] = 'non_financial_operating'
                s3['operating_status'] = 'going_concern'
                s3['forecast_provenance']['base'][0]['variable'] = 'not_a_variable'
                with self.assertRaisesRegex(ValueError, 'unknown forecast variable'):
                    build(s3, db)
                s4 = bc_spec(); s4['forecast_provenance'] = fp(); s4['company_type'] = 'non_financial_operating'
                s4['operating_status'] = 'going_concern'
                s4['forecast_provenance']['base'][0]['evidence_ids'] = 'revenue'
                with self.assertRaisesRegex(ValueError, 'list of strings'):
                    build(s4, db)
                s5 = bc_spec(); s5['company_type'] = 'non_financial_operating'
                s5['operating_status'] = 'going_concern'; s5['forecast_provenance'] = fp()
                s5['forecast_provenance']['base'] = s5['forecast_provenance']['base'][:-1]
                case5, info5 = build(s5, db)
                self.assertTrue(any('missing variables' in w for w in info5['warnings']))
                self.assertIn('forecast_provenance.base.debt_change',
                              pipeline.validate_forecast_provenance(case5, pipeline.materialize(db, case5)))
                s6 = bc_spec(); s6['company_type'] = 'non_financial_operating'
                s6['operating_status'] = 'going_concern'; s6['forecast_provenance'] = fp()
                s6['forecast_provenance']['base'][0]['evidence_ids'] = ['not-in-source']
                with self.assertRaisesRegex(ValueError, 'not in source snapshot'):
                    build(s6, db)
                # Derived inputs must be a subset of evidence_ids (not merely a warning).
                s7 = bc_spec(); s7['company_type'] = 'non_financial_operating'
                s7['operating_status'] = 'going_concern'; s7['forecast_provenance'] = fp()
                s7['model']['provenance']['nwc'] = {'kind': 'derived', 'rationale': 'x',
                    'derivation': 'residual', 'metrics': ['revenue'], 'inputs': ['not-an-evidence-id']}
                with self.assertRaisesRegex(ValueError, 'inputs must be included in evidence_ids'):
                    build(s7, db)
                # Actual base metric must match archived value and bind the archived fact ID.
                s8 = bc_spec(); s8['company_type'] = 'non_financial_operating'
                s8['operating_status'] = 'going_concern'; s8['forecast_provenance'] = fp()
                s8['model']['provenance']['revenue'] = {'kind': 'actual', 'rationale': 'archived',
                                                        'metrics': ['revenue']}
                with self.assertRaisesRegex(ValueError, 'actual value does not match archived fact'):
                    build(s8, db)
            finally:
                db.close()

    def test_forecast_provenance_missing_or_malformed_is_reported(self):
        from test_p2_04 import complete_case, fake_bundle
        c = complete_case(); b = fake_bundle(c)
        self.assertEqual(pipeline.validate_forecast_provenance(c, b), [])
        missing = copy.deepcopy(c); missing.pop('forecast_provenance')
        self.assertEqual(pipeline.validate_forecast_provenance(missing, b), ['forecast_provenance'])
        partial = copy.deepcopy(c)
        partial['forecast_provenance']['base'] = [r for r in partial['forecast_provenance']['base']
                                                  if r['variable'] != 'tax_rate']
        self.assertIn('forecast_provenance.base.tax_rate', pipeline.validate_forecast_provenance(partial, b))
        malformed = copy.deepcopy(c)
        malformed['forecast_provenance']['base'][0]['counterarguments'] = []
        self.assertIn('forecast_provenance.base', pipeline.validate_forecast_provenance(malformed, b))
        bad_evidence = copy.deepcopy(c)
        bad_evidence['forecast_provenance']['base'][0]['evidence_ids'] = ['not-in-snapshot']
        self.assertIn('forecast_provenance.base', pipeline.validate_forecast_provenance(bad_evidence, b))

    def test_build_case_supports_derived_and_forecast_provenance(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        def forecast_prov(metric='revenue'):
            variables = pipeline.FORECAST_VARIABLES
            return {name: [{'variable': var, 'path': 'synthetic flat path', 'metrics': [metric],
                            'rationale': 'synthetic assumption', 'counterarguments': ['synthetic counter'],
                            'falsification_conditions': ['synthetic falsifier']}
                           for var in variables]
                    for name in ('bear', 'base', 'bull', 'stress')}
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['company_type'] = 'non_financial_operating'
                s['operating_status'] = 'going_concern'
                s['forecast_provenance'] = forecast_prov()
                s['model']['provenance']['nwc'] = {
                    'kind': 'derived', 'rationale': 'residual mapping', 'metrics': ['revenue'],
                    'derivation': 'assets - liabilities - non-operating fields',
                    'inputs': ['revenue']}
                case_out, info = build(s, db)
                self.assertEqual(case_out['operating_status'], 'going_concern')
                self.assertEqual(info['model_applicability'], 'APPLICABLE')
                self.assertEqual(len(case_out['forecast_provenance']['base']), len(pipeline.FORECAST_VARIABLES))
                self.assertTrue(case_out['forecast_provenance']['base'][0]['evidence_ids'])
                self.assertEqual(case_out['baseline_provenance']['nwc']['kind'], 'derived')
                self.assertTrue(case_out['baseline_provenance']['nwc']['inputs'])
                self.assertNotIn('forecast_provenance unresolved', ' '.join(info['warnings']))
                r = pipeline.evaluate(db, case_out)
                self.assertEqual(r['missing_baseline_provenance'], [])
                self.assertEqual(r['missing_forecast_provenance'], [])
                self.assertEqual(r['decision']['action'], 'DEFER')
                s2 = bc_spec()
                case2, info2 = build(s2, db)
                self.assertEqual(case2['forecast_provenance'], {})
                self.assertIn('forecast_provenance unresolved', info2['warnings'])
                r2 = pipeline.evaluate(db, case2)
                self.assertEqual(r2['missing_forecast_provenance'], ['forecast_provenance'])
                bad = bc_spec(); bad['forecast_provenance'] = {'base': [{'variable': 'volume_growth'}]}
                with self.assertRaises(ValueError):
                    build(bad, db)
            finally:
                db.close()

    def test_formula_version_synchronized_across_engine_and_both_audits(self):
        from vip import engine, audit, v3
        self.assertEqual(engine.MODEL_FORMULA_VERSION, 'vip-model-2-p2-1')
        self.assertEqual(audit.FORMULA_VERSION, engine.MODEL_FORMULA_VERSION)
        self.assertEqual(v3.independent.MODEL_FORMULA_VERSION, engine.MODEL_FORMULA_VERSION)
        m = model(); r = forecast(m)
        self.assertEqual(r['model_formula_version'], engine.MODEL_FORMULA_VERSION)
        reconstruct(m, r); audit_model(m, r)


if __name__ == '__main__':
    unittest.main()
