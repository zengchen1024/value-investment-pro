"""P2-04 tests: model applicability, falsification contract, review binding and tool audits."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT
from vip.v3 import pipeline, providers
from vip.v3.store import Store, canonical, sha
from vip.v3.tools import invoke
from vip.v3.independent import reconstruct
from vip.audit import audit_model
from test_v3 import C, P, S, case, raw, pc


def complete_case():
    c = case()
    c['company_type'] = 'non_financial_operating'
    c['operating_status'] = 'going_concern'
    c['falsification_conditions'] = ['Revenue growth below 0% for two years', 'Net cash below minimum']
    prov = dict(c.get('baseline_provenance') or {})
    ids = sorted({e for item in prov.values() for e in (item.get('evidence_ids') or [])}) or ['revenue']
    for key in pipeline.required_provenance_keys(c['scenarios']['base'], c['scenarios']):
        prov.setdefault(key, {'kind': 'estimate', 'rationale': 'fixture assumption', 'evidence_ids': ids})
    c['baseline_provenance'] = prov
    return c


def fake_bundle(c, digest='bundle-digest-fixture', missing=None, errors=None, source_ids=None):
    if source_ids is None:
        collected = set()
        for item in (c.get('baseline_provenance') or {}).values():
            collected.update(item.get('evidence_ids') or [])
        for records in (c.get('forecast_provenance') or {}).values():
            for record in records:
                collected.update(record.get('evidence_ids') or [])
        ids = sorted(collected)
    else:
        ids = source_ids
    return {'digest': digest, 'missing': list(missing or []), 'errors': list(errors or []),
            'source_ids': list(ids), 'proofs': {}, 'price': None,
            'snapshot_id': 'snap-fixture', 'snapshot_persisted': False,
            'symbol': c.get('symbol'), 'cutoff': c.get('as_of'),
            'actual_period': c.get('actual_period'), 'actual': {}, 'origins': {}}


def review_for(c, bundle, economic_status='UNKNOWN'):
    return {'case_sha256': sha(canonical(c)), 'bundle_sha256': bundle['digest'],
            'reviewer': 'fixture-reviewer', 'source_findings': 'fixture source',
            'economic_findings': 'fixture economic findings',
            'source_status': 'UNKNOWN', 'economic_status': economic_status,
            'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}


class ApplicabilityTests(unittest.TestCase):
    def test_structured_applicability_matrix(self):
        for decl in ({'company_type': 'non_financial_operating', 'operating_status': 'going_concern'},
                     {'company_type': '非金融经营企业', 'operating_status': '持续经营'},
                     {'company_type': 'non_financial_operating', 'operating_status': 'operating'}):
            self.assertEqual(pipeline.model_applicability(decl)['status'], 'APPLICABLE', decl)
        excluded_types = ('bank', 'commercial_bank', 'insurance', 'securities', 'broker_dealer', 'trust',
                          'asset_management', 'fund', 'fintech', 'financial_services', 'other_financial',
                          'complex_financial', 'restructuring', '银行', '保险', '证券', '信托',
                          '资产管理', '基金', '金融', '重组')
        for company_type in excluded_types:
            r = pipeline.model_applicability({'company_type': company_type, 'operating_status': 'going_concern'})
            self.assertEqual(r['status'], 'NOT_APPLICABLE', company_type)
        distress = ('restructuring', 'bankruptcy', 'bankrupt', 'insolvency', 'liquidation',
                    'reorganization', 'distressed', 'cease_going_concern', 'bankrupt_restructuring',
                    'bankruptcy_restructuring', '破产', '重整', '破产重整', '清算')
        for status in distress:
            r = pipeline.model_applicability({'company_type': 'non_financial_operating', 'operating_status': status})
            self.assertEqual(r['status'], 'NOT_APPLICABLE', status)
        for mixed in ('non_financial_operating_restructuring', 'bankrupt_restructuring',
                      'non_financial_operating_bankrupt', 'bankruptcy_and_restructuring'):
            r = pipeline.model_applicability({'company_type': mixed, 'operating_status': 'going_concern'})
            self.assertEqual(r['status'], 'NOT_APPLICABLE', mixed)
        unknown = (
            {},
            {'industry': '白酒'},
            {'industry': '银行'},
            {'company_type': 'non-financial manufacturing (battery)'},
            {'company_type': '制造业（不涉及金融业务）', 'operating_status': 'going_concern'},
            {'company_type': 'not a bank', 'operating_status': 'going_concern'},
            {'company_type': 'arbitrary description', 'operating_status': 'going_concern'},
            {'company_type': 'unknown', 'operating_status': 'going_concern'},
            {'company_type': 'N/A', 'operating_status': 'going_concern'},
            {'company_type': '其他', 'operating_status': 'going_concern'},
            {'company_type': 'non_financial_operating'},
            {'operating_status': 'going_concern'},
            {'company_type': 'non_financial_operating', 'operating_status': 'unknown'},
            {'company_type': 'unknown', 'operating_status': 'going_concern'},
        )
        for decl in unknown:
            self.assertEqual(pipeline.model_applicability(decl)['status'], 'UNKNOWN', decl)
        with self.assertRaises(ValueError):
            pipeline.model_applicability({'company_type': 123})

    def test_not_applicable_blocks_evaluation_and_unknown_is_explicit(self):
        c = case(); c['company_type'] = '银行'
        undeclared = copy.deepcopy(case())
        for key in ('company_type', 'operating_status', 'industry', 'falsification_conditions'):
            undeclared.pop(key, None)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with self.assertRaisesRegex(ValueError, 'model not applicable'):
                    pipeline.evaluate(db, c)
                out = pipeline.evaluate(db, undeclared)
        self.assertEqual(out['model_applicability']['status'], 'UNKNOWN')
        self.assertEqual(out['gates']['model_applicability']['status'], 'UNKNOWN')
        self.assertTrue(any('Model applicability UNKNOWN' in w for w in out['warnings']))
        self.assertIn('economic_review_contract', out)
        self.assertIn('value_range', out)
        self.assertIn('downside', out)
        self.assertEqual(out['falsification_conditions'], [])
        self.assertTrue(any('Falsification conditions missing' in w for w in out['warnings']))

    def test_falsification_conditions_validation_and_output(self):
        c = complete_case()
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        self.assertEqual(out['falsification_conditions'], c['falsification_conditions'])
        self.assertEqual(out['economic_review_contract']['falsification_conditions'],
                         c['falsification_conditions'])
        self.assertEqual(out['model_applicability']['status'], 'APPLICABLE')
        self.assertEqual(out['gates']['model_applicability']['status'], 'PASS')
        self.assertEqual(out['economic_review_contract']['review_context']['model_formula_version'],
                         out['scenarios']['base']['model_formula_version'])
        self.assertIn('per_share', out['value_range'])
        self.assertIn('stress_diagnostics', out['downside'])
        for name, result in out['scenarios'].items():
            self.assertAlmostEqual(out['value_range']['per_share'][name], result['valuation']['per_share'])
            self.assertAlmostEqual(out['value_range']['exit_value_per_share'][name], result['exit_price'])
        self.assertAlmostEqual(out['downside']['stress_per_share'],
                               out['scenarios']['stress']['valuation']['per_share'])
        self.assertAlmostEqual(out['downside']['stress_loss_vs_price'], out['comparison']['stress_loss'])
        self.assertNotIn('economic_status', out['economic_review_contract'])
        self.assertIn('NOT_CERTIFIED_BY_CODE', out['economic_review_contract']['certification_note'])
        for bad in ('not a list', [''], ['   '], [123], [None]):
            c2 = copy.deepcopy(c); c2['falsification_conditions'] = bad
            with tempfile.TemporaryDirectory() as td:
                with Store(Path(td) / 'db.sqlite') as db:
                    with self.assertRaises(ValueError):
                        pipeline.evaluate(db, c2)

    def test_provenance_contract_covers_discount_terminal_and_exit_assumptions(self):
        c = copy.deepcopy(case())
        for key in ('wacc', 'terminal.growth', 'terminal.incremental_roic', 'exit_pe'):
            c['baseline_provenance'].pop(key, None)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = pipeline.evaluate(db, c)
        for key in ('wacc', 'terminal.growth', 'terminal.incremental_roic', 'exit_pe'):
            self.assertIn(key, out['missing_baseline_provenance'])


class BuildCaseFieldsTests(unittest.TestCase):
    def test_build_case_accepts_and_validates_contract_fields(self):
        from test_build_case import spec as bc_spec, fixture
        from vip.build_case import build
        with tempfile.TemporaryDirectory() as td:
            db = Store(Path(td) / 'db.sqlite'); fixture(db)
            try:
                s = bc_spec()
                s['company_type'] = 'non_financial_operating'
                s['operating_status'] = 'going_concern'
                s['industry'] = 'battery manufacturing'
                s['falsification_conditions'] = ['Gross margin falls below 5%', 'Cash floor breached']
                case_out, info = build(s, db)
                self.assertEqual(case_out['company_type'], 'non_financial_operating')
                self.assertEqual(case_out['operating_status'], 'going_concern')
                self.assertEqual(case_out['industry'], 'battery manufacturing')
                self.assertEqual(case_out['falsification_conditions'], s['falsification_conditions'])
                self.assertEqual(info['model_applicability'], 'APPLICABLE')
                self.assertNotIn('falsification_conditions unresolved', info['warnings'])
                r = pipeline.evaluate(db, case_out)
                self.assertEqual(r['model_applicability']['status'], 'APPLICABLE')
                self.assertEqual(r['falsification_conditions'], s['falsification_conditions'])
                self.assertTrue(all(v['arithmetic'] == 'PASS' for v in r['arithmetic_audit'].values()))
                # Missing declarations remain explicit warnings, never fabricated.
                s2 = bc_spec()
                case2, info2 = build(s2, db)
                self.assertEqual(case2['falsification_conditions'], [])
                self.assertIn('falsification_conditions unresolved', info2['warnings'])
                self.assertIn('structured company_type/operating_status not confirmed: model applicability UNKNOWN', info2['warnings'])
                self.assertNotIn('company_type', case2)
                r2 = pipeline.evaluate(db, case2)
                self.assertEqual(r2['model_applicability']['status'], 'UNKNOWN')
                for bad_field, value in (('company_type', '   '), ('industry', 123)):
                    s3 = bc_spec(); s3[bad_field] = value
                    with self.assertRaises(ValueError):
                        build(s3, None)
                for bad in ('x', [''], [1]):
                    s4 = bc_spec(); s4['falsification_conditions'] = bad
                    with self.assertRaises(ValueError):
                        build(s4, None)
                s5 = bc_spec(); s5['company_type'] = '银行'
                with self.assertRaisesRegex(ValueError, 'model not applicable'):
                    build(s5, db)
            finally:
                db.close()


class ReviewContractTests(unittest.TestCase):
    def test_economic_pass_requires_applicability_falsification_provenance_and_data(self):
        c = complete_case()
        bundle = fake_bundle(c)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    bare = copy.deepcopy(case())
                    for key in ('company_type', 'operating_status', 'industry', 'falsification_conditions'):
                        bare.pop(key, None)
                    with self.assertRaisesRegex(ValueError, 'applicability'):
                        pipeline.register_review(db, bare, review_for(bare, bundle, 'PASS'))
                    no_falsifier = copy.deepcopy(c); no_falsifier['falsification_conditions'] = []
                    with self.assertRaisesRegex(ValueError, 'falsification_conditions'):
                        pipeline.register_review(db, no_falsifier, review_for(no_falsifier, bundle, 'PASS'))
                    no_forecast = copy.deepcopy(c); no_forecast.pop('forecast_provenance')
                    with self.assertRaisesRegex(ValueError, 'forecast assumption provenance'):
                        pipeline.register_review(db, no_forecast, review_for(no_forecast, bundle, 'PASS'))
                    bad_prov = copy.deepcopy(c)
                    bad_prov['baseline_provenance']['wacc'] = {'kind': 'estimate', 'rationale': 'x',
                                                              'evidence_ids': []}
                    with self.assertRaisesRegex(ValueError, 'provenance'):
                        pipeline.register_review(db, bad_prov, review_for(bad_prov, bundle, 'PASS'))
                    missing_data = fake_bundle(c, missing=['shares'])
                    with patch('vip.v3.pipeline.materialize', return_value=missing_data):
                        with self.assertRaisesRegex(ValueError, 'missing actuals'):
                            pipeline.register_review(db, c, review_for(c, missing_data, 'PASS'))
                    out = pipeline.register_review(db, c, review_for(c, bundle, 'PASS'))
                self.assertIn('review_context', out)
                got = pipeline.get_review(db, c, bundle)
                self.assertIsNotNone(got)
                self.assertEqual(got['economic_status'], 'PASS')
                self.assertEqual(got['_review_context']['model_formula_version'],
                                 pipeline.model_engine.MODEL_FORMULA_VERSION)

    def test_review_invalidates_on_case_bundle_or_formula_version_change(self):
        c = complete_case(); bundle = fake_bundle(c)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    pipeline.register_review(db, c, review_for(c, bundle, 'UNKNOWN'))
                self.assertIsNotNone(pipeline.get_review(db, c, bundle))
                c2 = copy.deepcopy(c)
                for scenario_model in c2['scenarios'].values():
                    scenario_model['wacc'] = 0.10
                self.assertIsNone(pipeline.get_review(db, c2, bundle))
                bundle2 = dict(bundle, digest='changed-bundle-digest')
                self.assertIsNone(pipeline.get_review(db, c, bundle2))
                with patch('vip.engine.MODEL_FORMULA_VERSION', 'vip-model-changed'):
                    self.assertIsNone(pipeline.get_review(db, c, bundle))
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    pipeline.register_review(db, c, review_for(c, bundle, 'PASS'))
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    evaluated = pipeline.evaluate(db, c, save=False)
                self.assertEqual(evaluated['economic_status'], 'PASS')
                self.assertEqual(evaluated['gates']['audit']['status'], 'PASS')
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    evaluated2 = pipeline.evaluate(db, c2, save=False)
                self.assertEqual(evaluated2['economic_status'], 'UNKNOWN')

    def test_review_rejects_unexpected_keys_and_malformed_judgments(self):
        c = complete_case(); bundle = fake_bundle(c)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    bad = review_for(c, bundle); bad['unexpected'] = 1
                    with self.assertRaisesRegex(ValueError, 'unexpected review keys'):
                        pipeline.register_review(db, c, bad)
                    bad2 = review_for(c, bundle); bad2['judgments']['model_applicability'] = {'status': 'UNKNOWN'}
                    with self.assertRaisesRegex(ValueError, 'judgments must contain exactly'):
                        pipeline.register_review(db, c, bad2)
                    bad3 = review_for(c, bundle)
                    bad3['judgments']['quality'] = {'status': 'PASS', 'rationale': 123,
                                                     'evidence_ids': ['revenue']}
                    with self.assertRaisesRegex(ValueError, 'rationale must be a string'):
                        pipeline.register_review(db, c, bad3)
                    bad4 = review_for(c, bundle); bad4['risk_policy'] = 'not-an-object'
                    with self.assertRaisesRegex(ValueError, 'risk_policy must be an object'):
                        pipeline.register_review(db, c, bad4)

    def test_review_context_binds_audit_and_data_versions(self):
        c = complete_case(); bundle = fake_bundle(c)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    pipeline.register_review(db, c, review_for(c, bundle, 'UNKNOWN'))
                self.assertIsNotNone(pipeline.get_review(db, c, bundle))
                with patch('vip.audit.FORMULA_VERSION', 'vip-model-changed'):
                    self.assertIsNone(pipeline.get_review(db, c, bundle))
                with patch('vip.v3.independent.MODEL_FORMULA_VERSION', 'vip-model-changed'):
                    self.assertIsNone(pipeline.get_review(db, c, bundle))
                with patch('vip.v3.providers.MAPPING_VERSION', 'mapping-changed'):
                    self.assertIsNone(pipeline.get_review(db, c, bundle))

    def test_legacy_review_is_explicitly_flagged_not_silently_used(self):
        c = complete_case(); bundle = fake_bundle(c)
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                legacy = review_for(c, bundle, 'UNKNOWN')
                body = canonical(legacy)
                pipeline.review_db(db)
                with db.db:
                    db.db.execute('INSERT OR REPLACE INTO reviews VALUES(?,?,?)',
                                  (sha(canonical(c)), body, sha(body)))
                self.assertIsNone(pipeline.get_review(db, c, bundle))
                with patch('vip.v3.pipeline.materialize', return_value=bundle):
                    out = pipeline.evaluate(db, c, save=False)
                self.assertEqual(out['review_state'], 'LEGACY_UNBOUND')
                self.assertTrue(any('Legacy review lacks P2-04' in w for w in out['warnings']))
                self.assertEqual(out['economic_status'], 'UNKNOWN')

    def test_decide_treats_unknown_applicability_gate_as_defer(self):
        from test_engine import decision, decide
        d = decision()
        d['risk_policy'] = {'user_confirmed': True, 'weight': 0.1, 'loss_budget': 0.2,
                            'stress_decline': 0.7, 'proposed_weight': 0.12}
        d['checks']['model_applicability'] = {'status': 'UNKNOWN'}
        out = decide(d)
        self.assertEqual(out['action'], 'DEFER')
        self.assertIn('applicability', out['reason'])

    def test_tool_run_financial_model_includes_both_audits(self):
        from test_engine import model
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                out = invoke(db, 'run_financial_model', {'model': model()})
        self.assertEqual(out['independent_audit']['status'], 'PASS')
        self.assertEqual(out['arithmetic_audit']['arithmetic'], 'PASS')
        self.assertEqual(out['economic_contract']['economic_assumptions'], 'NOT_CERTIFIED')
        self.assertTrue(out['economic_contract']['requires_review'])


if __name__ == '__main__':
    unittest.main()
