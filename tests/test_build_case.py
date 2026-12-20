import unittest, tempfile, sys, copy, json, subprocess, hashlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT, subprocess_env
from vip.v3.store import Store
from vip.v3 import providers, pipeline
from vip.build_case import build, DRIVERS

S = '300750.SZ'; P = '2025-12-31'; C = '2026-12-18'


def fixture(store):
    fields = {
        'income': dict(TOTAL_OPERATE_INCOME=423700000000, OPERATE_COST=300000000000, PARENT_NETPROFIT=72200000000, BASIC_EPS=16.14),
        'balance': dict(TOTAL_ASSETS=1000000000000, TOTAL_LIABILITIES=600000000000, TOTAL_EQUITY=400000000000),
        'cashflow': dict(NETCASH_OPERATE=133220000000, CONSTRUCT_LONG_ASSET=42340000000),
    }
    from vip.v3.store import canonical
    for kind, f in fields.items():
        body = canonical({'result': {'data': [dict(SECUCODE=S, REPORT_DATE=P, NOTICE_DATE='2026-03-10', **f)], 'pages': 1}})
        providers.ingest(store, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', body, 'fixture')
    price = canonical({'data': {'code': S[:6], 'klines': [f'{C},30,30,31,29,100,1000']}})
    providers.ingest(store, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', price, 'fixture')


def driver(over=None):
    d = dict(volume_growth=.05, price_growth=.01, ebit_margin=.15, tax_rate=.2, da=4, capex=5, nwc_ratio=-.1,
             interest_rate=.03, investment_income=.2, minority_profit=.5, minority_dividend=.2, payout=.4,
             buyback=.5, buyback_price=30, debt_change=0)
    d.update(over or {}); return d


def spec():
    prov = {k: {'kind': 'estimate', 'rationale': 'synthetic test assumption', 'metrics': ['revenue']}
            for k in ('revenue', 'nwc', 'cash', 'debt', 'shares', 'ppe', 'equity', 'minority_equity', 'investments',
                      'bridge.cash', 'bridge.restricted_cash', 'bridge.operating_cash', 'bridge.investments',
                      'bridge.debt', 'bridge.minority_value', 'bridge.other_claims',
                      'wacc', 'terminal.growth', 'terminal.incremental_roic', 'exit_pe')}
    prov['price'] = {'kind': 'actual', 'rationale': 'archived close', 'use_price': True}
    return {
        'symbol': S, 'as_of': C, 'actual_period': P, 'held': True, 'valuation_date_basis': 'year_end_approximation',
        'model': {
            'base_year': 2026, 'valuation_date': '2026-12-31', 'wacc': .09, 'exit_pe': 12, 'required_return': .15,
            'margin': .25, 'minimum_cash': 8, 'terminal': {'growth': .02, 'incremental_roic': .15},
            'base': dict(revenue=100, nwc=-10, cash=40, debt=20, shares=2, ppe=40, equity=60, minority_equity=5, investments=10),
            'bridge': dict(restricted_cash=2, operating_cash=8, minority_value=5, other_claims=0),
            'provenance': prov,
        },
        'scenario_rationales': {k: f'synthetic {k} rationale' for k in ('bear', 'base', 'bull', 'stress')},
        'scenarios': {
            'bear': {'flat': driver(dict(volume_growth=.01, ebit_margin=.12))},
            'base': {'flat': driver()},
            'bull': {'start': driver(), 'end': driver(dict(volume_growth=.08, ebit_margin=.18))},
            'stress': {'start': driver(dict(volume_growth=-.05, ebit_margin=.08)), 'end': driver(dict(volume_growth=-.10, ebit_margin=.05))},
        },
    }


class BuildCaseTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.db = Store(Path(self.t.name) / 'db.sqlite'); fixture(self.db)
    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_build_and_evaluate(self):
        case, info = build(spec(), self.db)
        self.assertEqual(info['forecast_check'], {k: 'PASS' for k in ('bear', 'base', 'bull', 'stress')})
        self.assertEqual(case['scenarios']['base']['price'], 30)
        self.assertEqual(len(case['scenarios']['base']['years']), 10)
        self.assertEqual([y['year'] for y in case['scenarios']['base']['years']], list(range(2027, 2037)))
        r = pipeline.evaluate(self.db, case)
        self.assertEqual(r['missing_baseline_provenance'], [])
        self.assertEqual(r['decision']['action'], 'DEFER')
        self.assertTrue(all(v['status'] == 'PASS' for v in r['independent_audit'].values()))

    def test_interpolation_and_flat(self):
        case, _ = build(spec(), self.db)
        bear = case['scenarios']['bear']['years']
        self.assertEqual(bear[0]['volume_growth'], .01); self.assertEqual(bear[-1]['volume_growth'], .01)
        bull = case['scenarios']['bull']['years']
        self.assertAlmostEqual(bull[0]['volume_growth'], .05); self.assertAlmostEqual(bull[-1]['volume_growth'], .08)
        self.assertAlmostEqual(bull[1]['volume_growth'], .05 + (.08 - .05) / 9)
        self.assertEqual(set(bull[0]), {'year', *DRIVERS})

    def test_unresolved_provenance_stays_blocked(self):
        s = spec(); del s['model']['provenance']['revenue']
        case, info = build(s, self.db)
        self.assertEqual(case['baseline_provenance']['revenue']['evidence_ids'], [])
        self.assertIn('provenance unresolved: revenue', info['warnings'])
        r = pipeline.evaluate(self.db, case)
        self.assertIn('revenue', r['missing_baseline_provenance'])

    def test_price_mismatch_and_validation_errors(self):
        s = spec(); s['model']['price'] = 99
        with self.assertRaisesRegex(ValueError, 'does not match archived price'): build(s, self.db)
        s = spec(); s['scenarios']['base']['flat']['volume_growths'] = .1
        with self.assertRaisesRegex(ValueError, 'missing=.*unexpected='): build(s, self.db)
        s = spec(); s['scenarios']['base']['flat']['volume_growth'] = 'fast'
        with self.assertRaisesRegex(ValueError, 'number required'): build(s, self.db)
        s = spec(); s['scenario_rationales']['bear'] = '   '
        with self.assertRaisesRegex(ValueError, 'non-empty string'): build(s, self.db)

    def _spec_with_price(self):
        s = spec(); s['model']['price'] = 30; return s

    def _cli(self, args, env=None):
        return subprocess.run([sys.executable, '-m', 'vip', *args], cwd=str(ROOT), text=True,
                              capture_output=True, env=env or subprocess_env())

    def test_build_case_cli_uses_resolved_config_database(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d); sp = t / 'spec.json'; out = t / 'case.json'
            sp.write_text(json.dumps(self._spec_with_price()), encoding='utf-8')
            cfg = t / 'config.json'; cfg.write_text(json.dumps({'db_path': str(self.db.path)}), encoding='utf-8')
            env = subprocess_env(); env.pop('VIP_DB', None); env.pop('VIP_CONFIG', None)

            r = self._cli(['build-case', str(sp), '--out', str(out), '--config', str(cfg)], env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            summary = json.loads(r.stdout)
            self.assertIsNotNone(summary['bundle'])
            self.assertEqual(summary['bundle']['price'], 30)
            case = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(case['scenarios']['base']['price'], 30)
            self.assertTrue(case['baseline_provenance']['revenue']['evidence_ids'])

            out2 = t / 'case2.json'
            r = self._cli(['build-case', str(sp), '--out', str(out2)], env | {'VIP_CONFIG': str(cfg)})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIsNotNone(json.loads(r.stdout)['bundle'])

    def test_build_case_cli_config_precedence(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d); sp = t / 'spec.json'; sp.write_text(json.dumps(self._spec_with_price()), encoding='utf-8')
            empty_other = t / 'other.sqlite'
            cfg = t / 'config.json'; cfg.write_text(json.dumps({'db_path': str(empty_other)}), encoding='utf-8')
            env = subprocess_env(VIP_CONFIG=str(cfg), VIP_DB=str(self.db.path))
            out = t / 'case.json'
            r = self._cli(['build-case', str(sp), '--out', str(out)], env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(json.loads(r.stdout)['bundle']['price'], 30)  # env VIP_DB overrides config file
            self.assertFalse(empty_other.exists())

            out2 = t / 'case2.json'
            r = self._cli(['build-case', str(sp), '--out', str(out2), '--db', str(empty_other)], env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            summary = json.loads(r.stdout)
            self.assertIsNotNone(summary['bundle'])
            self.assertIsNone(summary['bundle']['price'])  # explicit --db overrides env/config
            self.assertTrue(empty_other.exists())

    def test_build_case_cli_offline_ignores_database_config(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d); sp = t / 'spec.json'; sp.write_text(json.dumps(self._spec_with_price()), encoding='utf-8')
            cfg = t / 'config.json'; cfg.write_text(json.dumps({'db_path': str(self.db.path)}), encoding='utf-8')
            missing = t / 'must-not-exist.sqlite'
            before = hashlib.sha256(self.db.path.read_bytes()).hexdigest()
            out = t / 'case.json'
            env = subprocess_env(VIP_DB=str(missing))
            r = self._cli(['build-case', str(sp), '--out', str(out), '--offline', '--config', str(cfg)], env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            summary = json.loads(r.stdout)
            self.assertIsNone(summary['bundle'])
            self.assertTrue(out.is_file())
            self.assertEqual(hashlib.sha256(self.db.path.read_bytes()).hexdigest(), before)
            self.assertFalse(missing.exists())

            out2 = t / 'case2.json'
            r = self._cli(['--db', str(self.db.path), 'build-case', str(sp), '--out', str(out2), '--offline'], env)
            self.assertEqual(r.returncode, 2)
            self.assertIn('--offline cannot be combined with --db', r.stdout)
            self.assertFalse(out2.exists())

    def test_legacy_wrapper_build_case_preserves_offline_default(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d); sp = t / 'spec.json'; sp.write_text(json.dumps(self._spec_with_price()), encoding='utf-8')
            cfg = t / 'config.json'; cfg.write_text(json.dumps({'db_path': str(self.db.path)}), encoding='utf-8')
            env = subprocess_env(VIP_CONFIG=str(cfg), VIP_DB=str(self.db.path))
            out = t / 'legacy.json'
            r = subprocess.run([sys.executable, str(ROOT / 'scripts/build_case.py'), str(sp), '--out', str(out)], text=True, capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIsNone(json.loads(r.stdout)['bundle'])  # old no --db behavior stays offline

            out2 = t / 'legacy-db.json'
            r = subprocess.run([sys.executable, str(ROOT / 'scripts/build_case.py'), str(sp), '--out', str(out2), '--db', str(self.db.path)], text=True, capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(json.loads(r.stdout)['bundle']['price'], 30)

    def test_cli_roundtrip(self):
        sp = Path(self.t.name) / 'spec.json'; out = Path(self.t.name) / 'case.json'
        sp.write_text(json.dumps(spec()), encoding='utf-8')
        p = subprocess.run([sys.executable, str(ROOT / 'scripts/build_case.py'), str(sp), '--out', str(out), '--db', str(self.db.path)], text=True, capture_output=True, env=subprocess_env())
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)['status'], 'WRITTEN')
        self.assertTrue(json.loads(out.read_text(encoding='utf-8'))['scenarios']['base']['years'])
    def test_new_cli_build_case_matches_legacy_wrapper(self):
        sp = Path(self.t.name) / 'spec2.json'; out_new = Path(self.t.name) / 'new.json'; out_old = Path(self.t.name) / 'old.json'
        sp.write_text(json.dumps(spec()), encoding='utf-8')
        env = subprocess_env()
        new = subprocess.run([sys.executable, '-m', 'vip', 'build-case', str(sp), '--out', str(out_new), '--db', str(self.db.path)], text=True, capture_output=True, env=env)
        old = subprocess.run([sys.executable, str(ROOT / 'scripts/build_case.py'), str(sp), '--out', str(out_old), '--db', str(self.db.path)], text=True, capture_output=True, env=env)
        self.assertEqual(new.returncode, 0, new.stdout + new.stderr)
        self.assertEqual(old.returncode, 0, old.stdout + old.stderr)
        self.assertEqual(json.loads(out_new.read_text(encoding='utf-8')), json.loads(out_old.read_text(encoding='utf-8')))
        new_summary = {k: v for k, v in json.loads(new.stdout).items() if k != 'out'}
        old_summary = {k: v for k, v in json.loads(old.stdout).items() if k != 'out'}
        self.assertEqual(new_summary, old_summary)


if __name__ == '__main__':
    unittest.main()
