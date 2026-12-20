"""P1 corrections: refresh/offline modes, observation times, persisted snapshots, scope checks and P2 fields."""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT, subprocess_env
from vip import database
from vip.database import DatabaseLifecycleError, Migration
from vip.schema import CURRENT_SCHEMA_VERSION
from vip.v3 import data, pipeline, providers
from vip.v3.store import Store, canonical, sha
from vip.v3.tools import TOOLS, invoke
from test_v3 import C, P, S, case, pc, raw


def income_body(revenue=423700000000, notice='2026-03-10', period=P):
    return canonical({'result': {'pages': 1, 'data': [dict(
        SECUCODE=S, REPORT_DATE=period, NOTICE_DATE=notice,
        TOTAL_OPERATE_INCOME=revenue, OPERATE_COST=300000000000,
        PARENT_NETPROFIT=72200000000, BASIC_EPS=16.14)]}})


def f(fid, metric, period, value, unit='CNY_bn', scope='consolidated_ytd'):
    return {'id': fid, 'metric': metric, 'period': period, 'scope': scope, 'unit': unit,
            'value': value, 'published': '2026-03-10', 'provider': 'eastmoney', 'origin': 'network'}


def snap(facts):
    return {'symbol': S, 'cutoff': C, 'facts': facts, 'conflicts': []}


class DataModeTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.db = Store(Path(self.t.name) / 'db.sqlite')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_tool_schemas_expose_refresh_offline_with_backward_compatible_defaults(self):
        provider_tools = ('get_company_profile', 'get_financial_statements', 'get_stock_price',
                          'get_announcements', 'download_filing', 'collect_company', 'download_recent_reports',
                          'get_market_universe')
        for name in provider_tools:
            schema = TOOLS[name][0]['inputSchema']
            props = schema['properties']
            self.assertIn('refresh', props, name); self.assertIn('offline', props, name)
            self.assertEqual(props['refresh']['default'], False); self.assertEqual(props['offline']['default'], False)
            self.assertNotIn('refresh', schema.get('required', [])); self.assertNotIn('offline', schema.get('required', []))
        snap_schema = TOOLS['get_snapshot'][0]['inputSchema']['properties']
        self.assertIn('persist', snap_schema); self.assertIn('snapshot_id', snap_schema)

    def test_financials_cache_offline_refresh_modes(self):
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(params or {})
            return url + '?' + providers.urllib.parse.urlencode(params or {}), income_body()

        base = {'symbol': S, 'kind': 'income', 'cutoff': C, 'start': '2025-01-01'}
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            first = invoke(self.db, 'get_financial_statements', base)
            self.assertEqual(len(calls), 1); self.assertFalse(first['served_from_archive'])
            self.assertEqual(first['data_mode'], 'cache_or_network')
            with patch('vip.v3.providers.fetch', side_effect=AssertionError('offline must not fetch')):
                offline = invoke(self.db, 'get_financial_statements', dict(base, offline=True))
            self.assertEqual(len(calls), 1); self.assertTrue(offline['served_from_archive'])
            self.assertEqual(offline['data_mode'], 'offline')
            refreshed = invoke(self.db, 'get_financial_statements', dict(base, refresh=True))
            self.assertEqual(len(calls), 2); self.assertFalse(refreshed['served_from_archive'])
            self.assertEqual(refreshed['data_mode'], 'refresh')
        with patch('vip.v3.providers.fetch', side_effect=AssertionError('conflict must fail before fetch')):
            with self.assertRaisesRegex(ValueError, 'mutually exclusive'):
                invoke(self.db, 'get_financial_statements', dict(base, refresh=True, offline=True))

    def test_offline_without_archive_fails_closed_without_network(self):
        with patch('vip.v3.providers.fetch', side_effect=AssertionError('must not fetch')):
            with self.assertRaisesRegex(ValueError, 'offline mode'):
                invoke(self.db, 'get_financial_statements', {'symbol': S, 'kind': 'income', 'cutoff': C,
                                                             'start': '2025-01-01', 'offline': True})

    def test_cli_and_mcp_offline_mode_share_archived_result(self):
        stock = canonical({'stockList': [{'code': '300750', 'zwjc': 'synthetic', 'orgId': 'org1'}]})
        url = 'https://www.cninfo.com.cn/new/data/szse_stock.json'
        self.db.save('cninfo', 'stock_list', S, url, stock, 'network')
        self.db.save('cninfo', 'market_universe', 'ALL', url, stock, 'network')
        args = Path(self.t.name) / 'args.json'
        args.write_text(json.dumps({'symbol': S, 'offline': True}), encoding='utf-8')
        env = subprocess_env()
        r = subprocess.run([sys.executable, '-m', 'vip', '--db', str(self.db.path), 'call',
                            'get_company_profile', str(args)], cwd=str(ROOT), text=True, capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertTrue(out['cached']); self.assertEqual(out['data_mode'], 'offline')
        req = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
             'params': {'name': 'get_market_universe', 'arguments': {'offline': True}}},
        ]
        p = subprocess.run([sys.executable, 'scripts/mcp_server.py'], cwd=str(ROOT), text=True,
                           capture_output=True, env=subprocess_env(VIP_DB=str(self.db.path)),
                           input='\n'.join(json.dumps(x) for x in req) + '\n', timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
        result = json.loads(lines[1]['result']['content'][0]['text'])
        self.assertTrue(result['cached']); self.assertEqual(result['data_mode'], 'offline')
        self.assertEqual(result['symbols'][0]['symbol'], S)


class SchemaV2AndTimeTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.root = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def _populate(self, path):
        with Store(path) as db:
            providers.ingest(db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                             income_body(), 'fixture')
            providers.ingest(db, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', pc(), 'fixture')

    def test_first_and_last_observation_times_are_distinct_and_verified(self):
        path = self.root / 'times.sqlite'
        with Store(path) as db:
            rid = db.save('fixture', 'income', S, 'https://example.com/x', income_body(), 'fixture')
            first = db.raw(rid)
            time.sleep(0.003)
            rid2 = db.save('fixture', 'income', S, 'https://example.com/x', income_body(), 'fixture')
            last = db.raw(rid2)
        self.assertEqual(rid, rid2)
        self.assertEqual(first['first_retrieved'], first['last_retrieved'])
        self.assertEqual(last['first_retrieved'], first['first_retrieved'])
        self.assertGreater(last['last_retrieved'], first['last_retrieved'])
        self.assertEqual(last['retrieved'], last['last_retrieved'])
        self.assertEqual(last['first_retrieved_quality'], 'exact')
        self.assertEqual(database.check(path)['status'], 'PASS')

    def test_v1_to_v2_migration_drill_on_test_database_rolls_back_on_failure(self):
        current = self.root / 'current.sqlite'; self._populate(current)
        v1 = self.root / 'v1.sqlite'; shutil.copyfile(current, v1)
        conn = sqlite3.connect(v1)
        try:
            conn.execute('PRAGMA foreign_keys=OFF')
            for table in ('workflow_stages', 'workflows', 'artifacts', 'run_snapshots', 'snapshot_facts', 'snapshots', 'raw_observations'):
                conn.execute(f'DROP TABLE IF EXISTS {table}')
            conn.execute('PRAGMA user_version = 1'); conn.commit()
            old_raw = conn.execute('SELECT id, retrieved FROM raw ORDER BY id').fetchall()
            old_facts = conn.execute('SELECT id, value FROM facts ORDER BY id').fetchall()
        finally:
            conn.close()
        st = database.status(v1)
        self.assertEqual((st['state'], st['user_version'], st['supported'], st['migration_required']),
                         ('legacy_v1', 1, True, True))
        chk = database.check(v1)
        self.assertEqual(chk['status'], 'PASS')
        self.assertTrue(any('schema v1 requires explicit migration' in w for w in chk['warnings']))
        dry = database.migrate(v1, dry_run=True)
        self.assertEqual([(m['from_version'], m['to_version']) for m in dry['migrations']], [(1, 2), (2, 3)])
        before_hash = database.file_sha256(v1)
        backup = self.root / 'pre-v2.sqlite'
        result = database.migrate(v1, backup_out=str(backup))
        self.assertEqual((result['status'], result['schema_version']), ('OK', CURRENT_SCHEMA_VERSION))
        self.assertEqual(result['backup']['manifest']['schema_state'], 'legacy_v1')
        self.assertEqual(database.status(v1)['state'], 'current_v3')
        self.assertEqual(database.check(v1)['status'], 'PASS')
        conn = sqlite3.connect(v1)
        try:
            obs = conn.execute('SELECT raw_id, first_retrieved, last_retrieved, first_retrieved_quality FROM raw_observations ORDER BY raw_id').fetchall()
            self.assertEqual([(r[0], r[1], r[2], r[3]) for r in obs],
                             [(r[0], r[1], r[1], 'inferred_from_last_retrieved') for r in old_raw])
            self.assertEqual(conn.execute('SELECT id, value FROM facts ORDER BY id').fetchall(), old_facts)
        finally:
            conn.close()
        migrated_hash = database.file_sha256(v1)
        with Store(v1) as db:
            self.assertEqual(db.schema_state, 'current_v3')
            self.assertGreater(len(db.facts(S, C)), 0)
        self.assertFalse(database.migrate(v1)['changed'])
        self.assertEqual(database.file_sha256(v1), migrated_hash)

        # Failure injection during 1->2 must roll back to intact legacy_v1 and preserve the backup.
        v1_fail = self.root / 'v1-fail.sqlite'; self._populate(v1_fail)
        conn = sqlite3.connect(v1_fail)
        try:
            conn.execute('PRAGMA foreign_keys=OFF')
            for table in ('workflow_stages', 'workflows', 'artifacts', 'run_snapshots', 'snapshot_facts', 'snapshots', 'raw_observations'):
                conn.execute(f'DROP TABLE IF EXISTS {table}')
            conn.execute('PRAGMA user_version = 1'); conn.commit()
        finally:
            conn.close()
        before_fail_hash = database.file_sha256(v1_fail)
        def failing(conn):
            conn.execute('CREATE TABLE partial_v2(x INTEGER)')
            raise RuntimeError('injected v2 migration failure')
        bad = Migration(1, 2, 'failing_v2', failing)
        with self.assertRaises(DatabaseLifecycleError):
            database.migrate(v1_fail, backup_out=str(self.root / 'pre-fail.sqlite'), migrations=(bad, database.MIGRATIONS[2]))
        self.assertEqual(database.file_sha256(v1_fail), before_fail_hash)
        st = database.status(v1_fail)
        self.assertEqual((st['state'], st['user_version']), ('legacy_v1', 1))
        self.assertNotIn('partial_v2', st['tables'])
        self.assertEqual(database.check(v1_fail)['status'], 'PASS')
        self.assertTrue((self.root / 'pre-fail.sqlite').is_file())

    def test_check_detects_snapshot_and_observation_tampering(self):
        path = self.root / 'snap.sqlite'; self._populate(path)
        with Store(path) as db:
            snap_obj = data.snapshot(db, S, C, persist=True)
            self.assertTrue(snap_obj['persisted'])
        self.assertEqual(database.check(path)['status'], 'PASS')
        manipulations = {
            'snapshot_body': "UPDATE snapshots SET body = CAST(body AS BLOB) || X'20'",
            'snapshot_fact': "UPDATE snapshot_facts SET value = value + 1 WHERE rowid = 1",
            'observation': "UPDATE raw_observations SET last_retrieved = '1999-01-01T00:00:00+00:00' WHERE rowid = 1",
        }
        for name, sql in manipulations.items():
            p = self.root / ('tampered_' + name + '.sqlite'); shutil.copyfile(path, p)
            conn = sqlite3.connect(p)
            try:
                conn.execute(sql); conn.commit()
            finally:
                conn.close()
            self.assertEqual(database.check(p)['status'], 'FAIL', name)


class PersistedSnapshotResearchTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.db = Store(Path(self.t.name) / 'db.sqlite')
        for kind in providers.MAP:
            providers.ingest(self.db, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', raw(kind), 'fixture')
        providers.ingest(self.db, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', pc(), 'fixture')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_formal_research_persists_snapshot_and_old_run_survives_same_publication_revision(self):
        c = case()
        result = pipeline.evaluate(self.db, c)
        sid = result['data']['snapshot_id']
        run_id = result['run_id']
        self.assertTrue(result['data']['snapshot_persisted'])
        self.assertEqual(self.db.run_snapshot(run_id), sid)
        row = self.db.db.execute('SELECT snapshot_id, symbol, cutoff, digest FROM snapshots WHERE snapshot_id=?', (sid,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['digest'], sha(bytes(self.db.db.execute('SELECT body FROM snapshots WHERE snapshot_id=?', (sid,)).fetchone()[0])))
        persisted_ids = {r[0] for r in self.db.db.execute('SELECT fact_id FROM snapshot_facts WHERE snapshot_id=?', (sid,))}
        self.assertTrue(persisted_ids)
        self.assertTrue(persisted_ids <= set(result['data']['source_ids']))
        loaded = data.snapshot(self.db, S, C, snapshot_id=sid)
        self.assertTrue(loaded['persisted']); self.assertEqual(loaded['snapshot_id'], sid)
        with self.assertRaisesRegex(ValueError, 'symbol/cutoff mismatch'):
            data.snapshot(self.db, S, '2026-12-17', snapshot_id=sid)

        # Append a same-publication conflicting revision after the run was archived.
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get?revision=2',
                         raw('income', TOTAL_OPERATE_INCOME=432700000000), 'fixture')
        fresh = data.snapshot(self.db, S, C)
        self.assertTrue(fresh['conflicts'])
        self.assertNotIn('revenue', [f['metric'] for f in fresh['facts']])
        # Old run result remains unchanged; pinned materialization/recompute uses persisted facts.
        self.assertEqual(self.db.load_run(run_id)['result'], {k: v for k, v in result.items() if k != 'run_id'})
        pinned = pipeline.materialize(self.db, c, snapshot_id=sid)
        self.assertAlmostEqual(pinned['actual']['revenue'], 423.7)
        self.assertEqual(pinned['snapshot_id'], sid)
        self.assertEqual(data.snapshot(self.db, S, C, snapshot_id=sid)['facts'], loaded['facts'])
        recomputed = pipeline.compute(self.db, c, snapshot_id=sid)
        self.assertEqual(recomputed['comparison'], result['comparison'])

    def test_snapshot_persistence_is_idempotent_and_tool_loads_by_id(self):
        first = invoke(self.db, 'get_snapshot', {'symbol': S, 'cutoff': C, 'persist': True})
        second = invoke(self.db, 'get_snapshot', {'symbol': S, 'cutoff': C, 'persist': True})
        self.assertEqual(first['snapshot_id'], second['snapshot_id'])
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM snapshots').fetchone()[0], 1)
        loaded = invoke(self.db, 'get_snapshot', {'symbol': S, 'cutoff': C, 'snapshot_id': first['snapshot_id']})
        self.assertTrue(loaded['persisted']); self.assertEqual(loaded['snapshot_id'], first['snapshot_id'])
        self.assertEqual({f['id'] for f in loaded['facts']}, {f['id'] for f in first['facts']})
        self.assertEqual(database.check(self.db.path)['status'], 'PASS')


class AccountingScopeCompatibilityTests(unittest.TestCase):
    def test_gross_and_net_margin_use_semantic_scope_rules(self):
        rev = f('rev', 'revenue', P, 100.0, scope='consolidated_ytd')
        cost_ok = f('cost', 'cost', P, 70.0, scope='consolidated_ytd')
        p = data.metrics(snap([rev, cost_ok]))['periods'][0]
        self.assertAlmostEqual(p['values']['gross_margin'], .3)
        cost_bad = f('cost', 'cost', P, 70.0, scope='parent_ytd')
        p2 = data.metrics(snap([rev, cost_bad]))['periods'][0]
        self.assertNotIn('gross_margin', p2['values'])
        self.assertIn('gross_margin_scope_incompatible', [a['code'] for a in p2['anomalies']])
        # Strings differ ('consolidated_ytd' vs 'parent_ytd') but parent profit over consolidated revenue is compatible.
        profit_parent = f('ni', 'net_income_parent', P, 10.0, scope='parent_ytd')
        p3 = data.metrics(snap([rev, profit_parent]))['periods'][0]
        self.assertAlmostEqual(p3['values']['net_margin'], .1)
        self.assertNotIn('net_margin_scope_incompatible', [a['code'] for a in p3['anomalies']])
        profit_bad = f('ni', 'net_income_parent', P, 10.0, scope='parent_balance')
        p4 = data.metrics(snap([rev, profit_bad]))['periods'][0]
        self.assertNotIn('net_margin', p4['values'])
        self.assertIn('net_margin_scope_incompatible', [a['code'] for a in p4['anomalies']])

    def test_base_accounting_scope_validation_and_materialize_errors(self):
        good = [f('a', 'assets', P, 100.0, scope='consolidated_balance'),
                f('r', 'revenue', P, 100.0, scope='consolidated_ytd'),
                f('n', 'net_income_parent', P, 10.0, scope='parent_ytd')]
        self.assertEqual(data.base_accounting_scope_errors(good), [])
        bad = [f('a', 'assets', P, 100.0, scope='consolidated_ytd'),
               f('r', 'revenue', P, 100.0, scope='parent_ytd')]
        errors = data.base_accounting_scope_errors(bad)
        self.assertEqual(len(errors), 2)
        self.assertTrue(any('assets' in e for e in errors)); self.assertTrue(any('revenue' in e for e in errors))
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                header = 'symbol,metric,period,published,scope,raw_value,raw_unit,normalized_value,unit,source_url,locator\n'
                body = (header + f'{S},revenue,{P},2026-03-10,parent_ytd,100,CNY_bn,100,CNY_bn,https://example.com/report,p1\n').encode()
                rid = db.save('local_csv', 'facts', S, 'local://scope.csv', body, 'local')
                db.add(rid, providers.parse(db.raw(rid)))
                bundle = pipeline.materialize(db, case())
                self.assertTrue(any('incompatible accounting scope for revenue' in e for e in bundle['errors']))


class P2FieldCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.db = Store(Path(self.t.name) / 'db.sqlite')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_detailed_reports_map_p2_fields_and_missing_stays_unknown(self):
        income_row = dict(SECUCODE=S, REPORT_DATE=P, NOTICE_DATE='2026-03-10',
                          TOTAL_OPERATE_INCOME=100000000000, OPERATE_COST=70000000000,
                          PARENT_NETPROFIT=10000000000, BASIC_EPS=5.0,
                          FE_INTEREST_INCOME=200000000, FE_INTEREST_EXPENSE=100000000,
                          INVEST_INCOME=600000000, INVEST_JOINT_INCOME=400000000,
                          FAIRVALUE_CHANGE_INCOME=50000000, ASSET_DISPOSAL_INCOME=25000000,
                          INCOME_TAX=2500000000, MINORITY_INTEREST=500000000)
        bal_row = dict(SECUCODE=S, REPORT_DATE=P, NOTICE_DATE='2026-03-10',
                       TOTAL_ASSETS=100000000000, TOTAL_LIABILITIES=40000000000, TOTAL_EQUITY=60000000000,
                       MONETARYFUNDS=20000000000, INVENTORY=15000000000, ACCOUNTS_RECE=10000000000,
                       ACCOUNTS_PAYABLE=8000000000, SHARE_CAPITAL=2000000000, MINORITY_EQUITY=500000000,
                       SHORT_LOAN=3000000000, LONG_LOAN=4000000000, BOND_PAYABLE=1000000000,
                       LEASE_LIAB=500000000, NONCURRENT_LIAB_1YEAR=200000000, CONTRACT_LIAB=600000000,
                       DEFER_INCOME=100000000, DEFER_TAX_ASSET=300000000, DEFER_TAX_LIAB=200000000,
                       PREDICT_LIAB=400000000, FIXED_ASSET=30000000000, CIP=5000000000,
                       LONG_EQUITY_INVEST=6000000000, TOTAL_PARENT_EQUITY=55000000000)
        cf_row = dict(SECUCODE=S, REPORT_DATE=P, NOTICE_DATE='2026-03-10',
                      NETCASH_OPERATE=15000000000, CONSTRUCT_LONG_ASSET=5000000000,
                      RECEIVE_INVEST_INCOME=300000000, WITHDRAW_INVEST=1000000000,
                      INVEST_PAY_CASH=2000000000, ASSIGN_DIVIDEND_PORFIT=1000000000,
                      PAY_DEBT_CASH=1500000000, RECEIVE_LOAN_CASH=1200000000, ISSUE_BOND=0,
                      PAY_ALL_TAX=3000000000, NETCASH_INVEST=-4000000000, NETCASH_FINANCE=1000000000,
                      CCE_ADD=12000000000, BEGIN_CCE=20000000000, END_CCE=32000000000,
                      END_CCE_BALANCE=1000)
        for kind, row in (('income', income_row), ('balance', bal_row), ('cashflow', cf_row)):
            body = canonical({'result': {'pages': 1, 'data': [row]}})
            providers.ingest(self.db, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', body, 'fixture')
        metrics = data.metrics(data.snapshot(self.db, S, C))
        p = next(x for x in metrics['periods'] if x['period'] == P)
        self.assertAlmostEqual(p['values']['interest_income'], 0.2)
        self.assertAlmostEqual(p['values']['investment_income'], 0.6)
        self.assertAlmostEqual(p['values']['equity_method_income_disclosed'], 0.4)
        self.assertAlmostEqual(p['values']['fair_value_change'], 0.05)
        self.assertAlmostEqual(p['values']['short_term_debt'], 3.0)
        self.assertAlmostEqual(p['values']['fixed_assets'], 30.0)
        self.assertAlmostEqual(p['values']['investment_income_cash_received'], 0.3)
        self.assertAlmostEqual(p['values']['dividends_and_interest_paid'], 1.0)
        self.assertAlmostEqual(p['values']['beginning_cash_equivalents'], 20.0)
        self.assertAlmostEqual(p['values']['ending_cash_equivalents'], 32.0)
        self.assertAlmostEqual(p['values']['beginning_cash_equivalents'] + p['values']['cash_equivalent_increase'], 32.0)
        self.assertEqual(metrics['formula_version'], 'vip-metrics-2')
        self.assertEqual(metrics['mapping_version'], 'eastmoney-map-3')
        self.assertEqual(metrics['p2_fields_version'], 'vip-p2-fields-1')
        self.assertNotIn('selling_expense', p['values'])
        self.assertIn('selling_expense', p['missing_p2'])
        self.assertIn('restricted_cash', p['missing_p2'])
        self.assertIn('depreciation_amortization', p['missing_p2'])
        self.assertIn('cash', p['values'])
        self.assertNotIn('cash', p['missing_p2'])

        # A minimal archive without P2 fields leaves them UNKNOWN (never zero).
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'min.sqlite') as db:
                providers.ingest(db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                                 income_body(), 'fixture')
                p2 = data.metrics(data.snapshot(db, S, C))['periods'][0]
                for field in ('cash', 'interest_income', 'short_term_debt', 'investment_income_cash_received'):
                    self.assertNotIn(field, p2['values'])
                    self.assertIn(field, p2['missing_p2'])


if __name__ == '__main__':
    unittest.main()
