"""Regression tests for independent P1-corrections review findings."""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT, subprocess_env
from vip import database
from vip.v3 import data, pipeline, providers, tushare_adapter
from vip.v3.store import ArchiveIntegrityError, Store, canonical, sha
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


def populate_store(db):
    for kind in providers.MAP:
        providers.ingest(db, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', raw(kind), 'fixture')
    providers.ingest(db, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', pc(), 'fixture')


def drop_v2_tables(path, version):
    conn = sqlite3.connect(path)
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        for table in ('workflow_stages', 'workflows', 'artifacts', 'run_snapshots', 'snapshot_facts', 'snapshots', 'raw_observations'):
            conn.execute(f'DROP TABLE IF EXISTS {table}')
        conn.execute(f'PRAGMA user_version = {version}')
        conn.commit()
    finally:
        conn.close()


class PinnedSnapshotReviewTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.db = Store(Path(self.t.name) / 'db.sqlite')
        populate_store(self.db)

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_pinned_snapshot_preserves_bundle_digest_and_review_binding(self):
        c = case(); result = pipeline.evaluate(self.db, c); sid = result['data']['snapshot_id']
        live = result['data']
        pinned = pipeline.materialize(self.db, c, snapshot_id=sid)
        self.assertEqual(pinned['digest'], live['digest'])
        self.assertEqual(pinned['snapshot_id'], sid)
        fresh = data.snapshot(self.db, S, C); loaded = data.snapshot(self.db, S, C, snapshot_id=sid)
        self.assertEqual(fresh['facts'], loaded['facts'])
        self.assertNotIn('retrieved', fresh['facts'][0])
        review = {
            'case_sha256': sha(canonical(c)), 'bundle_sha256': live['digest'],
            'reviewer': 'test-reviewer', 'source_findings': 'fixture source', 'economic_findings': 'fixture economic',
            'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
            'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')},
        }
        pipeline.register_review(self.db, c, review)
        pinned_compute = pipeline.compute(self.db, c, snapshot_id=sid)
        self.assertTrue(pinned_compute['review_present'])
        self.assertEqual(pinned_compute['bundle']['digest'], live['digest'])
        self.assertEqual(self.db.run_snapshot(result['run_id']), sid)

    def test_evaluate_pins_alternative_runs_after_same_publication_revision(self):
        s2 = '600519.SH'; code = s2[:6]
        rows = {
            'income': dict(SECUCODE=s2, REPORT_DATE=P, NOTICE_DATE='2026-03-10', TOTAL_OPERATE_INCOME=423700000000,
                           OPERATE_COST=300000000000, PARENT_NETPROFIT=72200000000, BASIC_EPS=16.14),
            'balance': dict(SECUCODE=s2, REPORT_DATE=P, NOTICE_DATE='2026-03-10', TOTAL_ASSETS=1000000000000,
                            TOTAL_LIABILITIES=600000000000, TOTAL_EQUITY=400000000000),
            'cashflow': dict(SECUCODE=s2, REPORT_DATE=P, NOTICE_DATE='2026-03-10', NETCASH_OPERATE=133220000000,
                             CONSTRUCT_LONG_ASSET=42340000000),
        }
        for kind, row in rows.items():
            providers.ingest(self.db, s2, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                             canonical({'result': {'pages': 1, 'data': [row]}}), 'fixture')
        providers.ingest(self.db, s2, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get',
                         canonical({'data': {'code': code, 'klines': [f'{C},30,30,31,29,100,1000']}}), 'fixture')
        alt_case = case(); alt_case['symbol'] = s2
        alt = pipeline.evaluate(self.db, alt_case)
        alt_sid = alt['data']['snapshot_id']; alt_id = alt['run_id']
        self.assertEqual(pipeline.run_snapshot(self.db, alt_id)[1], alt_sid)
        # A later same-publication revision conflicts in live data.
        providers.ingest(self.db, s2, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get?revision=2',
                         canonical({'result': {'pages': 1, 'data': [dict(rows['income'], TOTAL_OPERATE_INCOME=432700000000)]}}), 'fixture')
        self.assertTrue(data.snapshot(self.db, s2, C)['conflicts'])
        pinned = pipeline.compute(self.db, alt_case, snapshot_id=alt_sid)
        self.assertNotIn('unresolved database conflicts', ' '.join(pinned['bundle']['errors']))
        calls = []
        real_compute = pipeline.compute
        def spy(store, c, snapshot_id=None):
            calls.append(snapshot_id); return real_compute(store, c, snapshot_id=snapshot_id)
        with patch('vip.v3.pipeline.compute', side_effect=spy):
            out = pipeline.evaluate(self.db, case(), alternative_run_ids=[alt_id])
        self.assertIn(alt_sid, calls)
        self.assertEqual(out['alternatives'][0]['basis']['snapshot_id'], alt_sid)

    def test_legacy_v0_and_v1_research_work_without_auto_migration(self):
        src = self.db.path
        for version, expected_state in ((0, 'legacy_v0'), (1, 'legacy_v1')):
            p = Path(self.t.name) / f'legacy{version}.sqlite'; shutil.copyfile(src, p)
            drop_v2_tables(p, version)
            with Store(p) as db:
                bundle = pipeline.materialize(db, case())
                self.assertFalse(bundle['snapshot_persisted'])
                result = pipeline.evaluate(db, case())
                self.assertEqual(result['decision']['action'], 'DEFER')
                review = {
                    'case_sha256': sha(canonical(case())), 'bundle_sha256': bundle['digest'],
                    'reviewer': 'legacy-reviewer', 'source_findings': 'fixture', 'economic_findings': 'fixture',
                    'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
                    'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')},
                }
                pipeline.register_review(db, case(), review)
            self.assertEqual(database.status(p)['state'], expected_state)
            self.assertEqual(database.check(p)['status'], 'PASS')


class CacheAndProviderReviewTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.db = Store(Path(self.t.name) / 'db.sqlite')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_legacy_report_name_archive_is_reused_offline(self):
        common = {'columns': 'ALL', 'filter': f'(SECURITY_CODE="300750")(REPORT_DATE>=\'2025-01-01\')(REPORT_DATE<=\'{C}\')',
                  'pageNumber': 1, 'pageSize': 50, 'sortColumns': 'REPORT_DATE', 'sortTypes': '-1',
                  'source': 'WEB', 'client': 'WEB'}
        params = {'reportName': 'RPT_DMSK_FN_INCOME', **common}
        recorded = 'https://datacenter-web.eastmoney.com/api/data/v1/get?' + providers.urllib.parse.urlencode(params)
        self.db.save('eastmoney', 'income', S, recorded, income_body(), 'network')
        with patch('vip.v3.providers.fetch', side_effect=AssertionError('offline must not fetch')):
            r = providers.financials(self.db, S, 'income', C, '2025-01-01', offline=True)
        self.assertTrue(r['legacy_archive_reused'])
        self.assertEqual(r['report_names'], ['RPT_DMSK_FN_INCOME'])
        self.assertTrue(r['served_from_archive'])
        facts = data.snapshot(self.db, S, C)['facts']
        self.assertAlmostEqual(next(x['value'] for x in facts if x['metric'] == 'revenue'), 423.7)
        self.assertTrue(any('Legacy simplified archive' in r['warning'] for _ in [0]))

    def test_stock_list_cache_is_shared_and_invalid_json_is_rejected(self):
        stock = canonical({'stockList': [{'code': '300750', 'zwjc': 'synthetic', 'orgId': 'org1'}]})
        calls = []
        def fake_fetch(url, params=None, post=False):
            calls.append(url); return url, stock
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            p = providers.profile(self.db, S)
        self.assertFalse(p['cached']); self.assertEqual(len(calls), 1)
        with patch('vip.v3.providers.fetch', side_effect=AssertionError('offline must not fetch')):
            u = invoke(self.db, 'get_market_universe', {'offline': True})
        self.assertTrue(u['cached']); self.assertEqual(u['symbols'][0]['symbol'], S)
        self.assertEqual(len(calls), 1)

        bad_db = Store(Path(self.t.name) / 'bad.sqlite')
        try:
            bad_db.save('cninfo', 'stock_list', 'ALL', providers.STOCK_LIST_URL, b'{bad', 'network')
            with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
                refreshed = providers.fetch_stock_list(bad_db)
            self.assertFalse(refreshed[2]); self.assertEqual(len(calls), 2)
            with patch('vip.v3.providers.fetch', side_effect=AssertionError('must not fetch')):
                after = providers.fetch_stock_list(bad_db, offline=True)
            self.assertTrue(after[2])
        finally:
            bad_db.close()
        bad_only = Store(Path(self.t.name) / 'bad_only.sqlite')
        try:
            bad_only.save('cninfo', 'stock_list', 'ALL', providers.STOCK_LIST_URL, b'{bad', 'network')
            with patch('vip.v3.providers.fetch', side_effect=AssertionError('must not fetch')):
                with self.assertRaisesRegex(ValueError, 'offline mode: archived stock list response is invalid'):
                    providers.fetch_stock_list(bad_only, offline=True)
        finally:
            bad_only.close()

    def test_tushare_cache_offline_refresh_modes(self):
        body = canonical({'code': 0, 'data': {
            'fields': ['ts_code', 'ann_date', 'f_ann_date', 'end_date', 'report_type', 'comp_type',
                       'total_revenue', 'oper_cost', 'n_income_attr_p', 'basic_eps'],
            'items': [[S, '20260310', '20260310', '20251231', '1', '1',
                       423700000000, 300000000000, 72200000000, 16.14]]}})
        calls = []
        def fake_request(kind, symbol, start, end):
            calls.append((kind, start, end))
            api = tushare_adapter.MAP[kind][0]
            return tushare_adapter._recorded_url(api, symbol, start, end), body
        schema = TOOLS['collect_optional_tushare'][0]['inputSchema']['properties']
        self.assertIn('refresh', schema); self.assertIn('offline', schema)
        with patch('vip.v3.tushare_adapter.request', side_effect=fake_request):
            first = tushare_adapter.collect(self.db, S, 'income', C, C)
            self.assertFalse(first['served_from_archive']); self.assertEqual(len(calls), 1)
            with patch('vip.v3.tushare_adapter.request', side_effect=AssertionError('offline must not fetch')):
                offline = tushare_adapter.collect(self.db, S, 'income', C, C, offline=True)
            self.assertTrue(offline['served_from_archive']); self.assertEqual(offline['data_mode'], 'offline')
            refreshed = tushare_adapter.collect(self.db, S, 'income', C, C, refresh=True)
            self.assertEqual(len(calls), 2); self.assertFalse(refreshed['served_from_archive'])
        with patch('vip.v3.tushare_adapter.request', side_effect=AssertionError('must not fetch')):
            with self.assertRaisesRegex(ValueError, 'offline mode: no archived tushare response'):
                tushare_adapter.collect(self.db, S, 'daily_basic', C, C, offline=True)


    def test_malformed_cached_cninfo_filing_index_is_refetched_or_rejected(self):
        stock = canonical({'stockList': [{'code': '300750', 'zwjc': 'synthetic', 'orgId': 'org1'}]})
        self.db.save('cninfo', 'stock_list', 'ALL', providers.STOCK_LIST_URL, stock, 'network')
        params = {'stock': '300750,org1', 'tabName': 'fulltext', 'pageSize': 30, 'pageNum': 1,
                  'column': 'szse', 'seDate': '2026-01-01~' + C}
        recorded = providers._request_recorded_url('https://www.cninfo.com.cn/new/hisAnnouncement/query', params, post=True)
        raw_id = self.db.save('cninfo', 'filing_index', S, recorded, b'{bad', 'network')
        with patch('vip.v3.providers.fetch', side_effect=AssertionError('offline must not fetch')):
            with self.assertRaisesRegex(ValueError, 'offline mode: archived filing_index response is invalid'):
                providers.filings(self.db, S, '2026-01-01', C, offline=True)
        idx = canonical({'announcements': [], 'hasMore': False, 'totalpages': 1})
        with patch('vip.v3.providers.fetch', return_value=('https://www.cninfo.com.cn/new/hisAnnouncement/query?' + providers.urllib.parse.urlencode(params), idx)):
            result = providers.filings(self.db, S, '2026-01-01', C)
        self.assertTrue(result['complete_pages']); self.assertEqual(result['filings'], [])
        self.assertTrue(result['stock_list_cached']); self.assertFalse(result['filing_index_cached'][0])

    def test_cli_call_explicit_refresh_offline_flags(self):
        stock = canonical({'stockList': [{'code': '300750', 'zwjc': 'synthetic', 'orgId': 'org1'}]})
        self.db.save('cninfo', 'stock_list', 'ALL', providers.STOCK_LIST_URL, stock, 'network')
        args = Path(self.t.name) / 'args.json'; args.write_text(json.dumps({'symbol': S}), encoding='utf-8')
        env = subprocess_env()
        r = subprocess.run([sys.executable, '-m', 'vip', '--db', str(self.db.path), 'call',
                            'get_company_profile', str(args), '--offline'], cwd=str(ROOT), text=True,
                           capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)['data_mode'], 'offline')
        r2 = subprocess.run([sys.executable, '-m', 'vip', '--db', str(self.db.path), 'call',
                             'get_company_profile', str(args), '--refresh', '--offline'], cwd=str(ROOT), text=True,
                            capture_output=True, env=env)
        self.assertEqual(r2.returncode, 2)
        self.assertIn('mutually exclusive', r2.stdout)


class DatabaseAndScopeReviewTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.root = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def test_malformed_snapshot_body_check_fails_cleanly(self):
        path = self.root / 'db.sqlite'
        with Store(path) as db:
            populate_store(db)
            snap_obj = data.snapshot(db, S, C, persist=True)
        malformed = self.root / 'malformed.sqlite'; shutil.copyfile(path, malformed)
        conn = sqlite3.connect(malformed)
        try:
            conn.execute('UPDATE snapshots SET body=?, digest=?', (b'[]', sha(b'[]')))
            conn.commit()
        finally:
            conn.close()
        result = database.check(malformed)
        self.assertEqual(result['status'], 'FAIL')
        self.assertGreater(result['hashes']['mismatch_count'], 0)
        with Store(malformed) as db:
            with self.assertRaises(ArchiveIntegrityError):
                db.load_snapshot(snap_obj['snapshot_id'])

    def test_snapshot_content_id_and_missing_observation_are_detected(self):
        path = self.root / 'db.sqlite'
        with Store(path) as db:
            populate_store(db)
            snap_obj = data.snapshot(db, S, C, persist=True)
        sid = snap_obj['snapshot_id']
        content_bad = self.root / 'content_bad.sqlite'; shutil.copyfile(path, content_bad)
        conn = sqlite3.connect(content_bad)
        try:
            body = json.loads(conn.execute('SELECT body FROM snapshots WHERE snapshot_id=?', (sid,)).fetchone()[0])
            body['revisions'] = list(body.get('revisions', [])) + [{'bogus': True}]
            new_body = canonical(body)
            conn.execute('UPDATE snapshots SET body=?, digest=? WHERE snapshot_id=?', (new_body, sha(new_body), sid))
            conn.commit()
        finally:
            conn.close()
        result = database.check(content_bad)
        self.assertEqual(result['status'], 'FAIL')
        self.assertTrue(any('snapshot content ID mismatch' in m['reason'] or m['reason'] == 'snapshot content ID mismatch'
                            for m in result['hashes']['mismatches']))
        with Store(content_bad) as db:
            with self.assertRaisesRegex(ValueError, 'content ID mismatch'):
                db.load_snapshot(sid)

        obs_bad = self.root / 'obs_bad.sqlite'; shutil.copyfile(path, obs_bad)
        conn = sqlite3.connect(obs_bad)
        try:
            conn.execute('DELETE FROM raw_observations WHERE rowid = (SELECT MIN(rowid) FROM raw_observations)')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(database.check(obs_bad)['status'], 'FAIL')
        with Store(obs_bad) as db:
            with self.assertRaisesRegex(ArchiveIntegrityError, 'raw observation timestamps missing'):
                db.facts(S, C)

    def test_mixed_flow_basis_and_chinese_scope_labels(self):
        mixed = [f('r', 'revenue', P, 100.0, scope='consolidated_ytd'),
                 f('c', 'cost', P, 70.0, scope='consolidated_annual')]
        errors = data.base_accounting_scope_errors(mixed)
        self.assertTrue(any('inconsistent flow basis' in e for e in errors))
        chinese = [f('r', 'revenue', P, 100.0, scope='合并利润表'),
                   f('c', 'cost', P, 70.0, scope='合并利润表'),
                   f('ni', 'net_income_parent', P, 10.0, scope='母公司报表'),
                   f('a', 'assets', P, 100.0, scope='合并资产负债表'),
                   f('l', 'liabilities', P, 40.0, scope='合并资产负债表'),
                   f('e', 'equity', P, 60.0, scope='合并资产负债表')]
        self.assertEqual(data.base_accounting_scope_errors(chinese), [])
        p = data.metrics(snap(chinese))['periods'][0]
        self.assertAlmostEqual(p['values']['gross_margin'], .3)
        self.assertAlmostEqual(p['values']['net_margin'], .1)
        self.assertEqual(p['checks']['balance'], 'PASS')
        self.assertNotIn('gross_margin_scope_incompatible', [a['code'] for a in p['anomalies']])


if __name__ == '__main__':
    unittest.main()
