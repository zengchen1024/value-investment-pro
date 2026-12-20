"""P1-03 tests: historical metrics, TTM/quarter evidence, missing values and anomalies."""
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

from _support import ROOT
from vip.v3 import data, primary, providers
from vip.v3.store import Store, canonical
from vip.v3.tools import invoke

S = '300750.SZ'; P = '2025-12-31'; C = '2026-12-18'


def f(fid, metric, period, value, unit='CNY_bn', published='2026-03-10', scope='consolidated_ytd'):
    return {'id': fid, 'metric': metric, 'period': period, 'scope': scope,
            'unit': unit, 'value': value, 'published': published, 'provider': 'eastmoney', 'origin': 'network'}


def snap(facts):
    return {'symbol': S, 'cutoff': C, 'facts': facts, 'conflicts': []}


class MetricsAnomalyTests(unittest.TestCase):
    def test_missing_values_stay_missing_and_repeatable(self):
        s = snap([f('r', 'revenue', P, 100.0), f('c', 'cost', P, 70.0),
                  f('o', 'ocf', P, 15.0), f('x', 'capex', P, 5.0)])
        m1 = data.metrics(s); m2 = data.metrics(s)
        self.assertEqual(json.dumps(m1, sort_keys=True), json.dumps(m2, sort_keys=True))
        p = m1['periods'][0]
        self.assertEqual(p['values']['fcf'], 10.0)
        for key in ('assets', 'liabilities', 'equity', 'shares', 'minority_equity', 'eps', 'eps_basis_shares'):
            self.assertNotIn(key, p['values'])
        self.assertEqual(p['checks']['balance'], 'UNKNOWN')
        self.assertEqual(p['checks']['eps_consistency'], 'UNKNOWN')
        for key in ('assets', 'liabilities', 'equity', 'shares', 'minority_equity', 'eps', 'eps_basis_shares'):
            self.assertIn(key, p['missing'])
        self.assertEqual(p['anomalies'], [])
        self.assertEqual(m1['formula_version'], data.METRICS_VERSION)
        self.assertEqual(m1['semantic_review'], 'NOT_CERTIFIED (numeric checks only)')

    def test_balance_eps_and_negative_equity_anomalies_record_evidence(self):
        facts = [
            f('rev', 'revenue', P, 100.0), f('cost', 'cost', P, 70.0),
            f('ni', 'net_income_parent', P, 10.0), f('eps', 'eps', P, 9.0, 'CNY/share'),
            f('wsh', 'eps_basis_shares', P, 2.0, 'shares_bn'),
            f('ast', 'assets', P, 100.0), f('lia', 'liabilities', P, 40.0),
            f('eq', 'equity', P, 50.0),
            f('rev2', 'revenue', '2024-12-31', 50.0), f('ast2', 'assets', '2024-12-31', 10.0),
            f('lia2', 'liabilities', '2024-12-31', 15.0), f('eq2', 'equity', '2024-12-31', -5.0),
        ]
        m = data.metrics(snap(facts))
        p = next(x for x in m['periods'] if x['period'] == P)
        self.assertEqual(p['checks']['balance'], 'FAIL')
        self.assertEqual(p['checks']['eps_consistency'], 'FAIL')
        codes = {a['code']: a for a in p['anomalies']}
        self.assertIn('balance_sheet_mismatch', codes); self.assertIn('eps_income_inconsistent', codes)
        self.assertEqual(set(codes['balance_sheet_mismatch']['evidence_ids']), {'ast', 'lia', 'eq'})
        self.assertEqual(set(codes['eps_income_inconsistent']['evidence_ids']), {'eps', 'ni', 'wsh'})
        p2 = next(x for x in m['periods'] if x['period'] == '2024-12-31')
        self.assertEqual(p2['checks']['balance'], 'PASS')
        self.assertEqual([a['code'] for a in p2['anomalies']], ['negative_equity'])
        self.assertEqual(m['anomaly_count'], 3)
        self.assertEqual(p['semantic_review'], 'UNKNOWN')

    def test_eps_consistency_passes_when_consistent(self):
        facts = [f('ni', 'net_income_parent', P, 10.0), f('eps', 'eps', P, 5.0, 'CNY/share'),
                 f('wsh', 'eps_basis_shares', P, 2.0, 'shares_bn'), f('rev', 'revenue', P, 100.0)]
        p = data.metrics(snap(facts))['periods'][0]
        self.assertEqual(p['checks']['eps_consistency'], 'PASS')
        self.assertNotIn('eps_income_inconsistent', [a['code'] for a in p['anomalies']])
        # Reported EPS 0.33 versus computed 0.330003 is within relative rounding tolerance.
        rounded = [f('ni', 'net_income_parent', P, 10.0), f('eps', 'eps', P, 0.33, 'CNY/share'),
                   f('wsh', 'eps_basis_shares', P, 30.303, 'shares_bn')]
        self.assertEqual(data.metrics(snap(rounded))['periods'][0]['checks']['eps_consistency'], 'PASS')

    def test_ttm_and_quarter_formula_evidence_ids(self):
        facts = [
            f('a25', 'revenue', '2025-12-31', 100.0), f('p3', 'revenue', '2025-09-30', 60.0),
            f('p1', 'revenue', '2025-03-31', 20.0),
            f('q1', 'revenue', '2026-03-31', 30.0), f('q3', 'revenue', '2026-09-30', 80.0),
        ]
        m = data.metrics(snap(facts))
        q3 = next(x for x in m['periods'] if x['period'] == '2026-09-30')
        self.assertAlmostEqual(q3['values']['ttm_revenue'], 120.0)
        self.assertEqual(set(q3['evidence_ids']['ttm_revenue']), {'a25', 'q3', 'p3'})
        self.assertEqual({e['scope'] for e in q3['evidence_meta']['ttm_revenue']}, {'consolidated_ytd'})
        self.assertEqual({e['unit'] for e in q3['evidence_meta']['ttm_revenue']}, {'CNY_bn'})
        self.assertNotIn('quarter_revenue', q3['values'])  # Q2 missing -> do not invent
        q1 = next(x for x in m['periods'] if x['period'] == '2026-03-31')
        self.assertAlmostEqual(q1['values']['quarter_revenue'], 30.0)
        self.assertEqual(q1['evidence_ids']['quarter_revenue'], ['q1'])
        self.assertAlmostEqual(q1['values']['ttm_revenue'], 110.0)
        self.assertEqual(set(q1['evidence_ids']['ttm_revenue']), {'a25', 'q1', 'p1'})

    def test_balance_only_period_is_included_with_missing_revenue(self):
        s = snap([f('ast', 'assets', P, 100.0), f('lia', 'liabilities', P, 40.0), f('eq', 'equity', P, 60.0)])
        m = data.metrics(s)
        self.assertEqual(len(m['periods']), 1)
        p = m['periods'][0]
        self.assertEqual(p['checks']['balance'], 'PASS')
        self.assertIn('revenue', p['missing'])
        self.assertIn('assets', p['values'])
        self.assertEqual(p['anomalies'], [])
        neg = snap([f('ast', 'assets', P, 100.0), f('lia', 'liabilities', P, 120.0), f('eq', 'equity', P, -20.0)])
        p2 = data.metrics(neg)['periods'][0]
        self.assertIn('negative_equity', [a['code'] for a in p2['anomalies']])

    def test_mixed_unit_and_scope_rejected_for_arithmetic(self):
        mixed_unit = [
            f('a25', 'revenue', '2025-12-31', 100.0), f('p3', 'revenue', '2025-09-30', 60.0),
            f('q3', 'revenue', '2026-09-30', 80.0, 'ratio'),
        ]
        p = next(x for x in data.metrics(snap(mixed_unit))['periods'] if x['period'] == '2026-09-30')
        self.assertNotIn('revenue', p['values']); self.assertIn('revenue', p['missing'])
        self.assertNotIn('ttm_revenue', p['values'])
        self.assertIn('metric_unit_mismatch', [a['code'] for a in p['anomalies']])
        self.assertEqual({e['scope'] for e in p['evidence_meta'].get('ttm_revenue', [])}, set())
        mixed_scope = [
            f('a25', 'revenue', '2025-12-31', 100.0, scope='consolidated_ytd'),
            f('p3', 'revenue', '2025-09-30', 60.0, scope='consolidated_ytd'),
            f('q2', 'revenue', '2026-06-30', 70.0, scope='consolidated_ytd'),
            f('q3', 'revenue', '2026-09-30', 80.0, scope='parent_ytd'),
        ]
        p2 = next(x for x in data.metrics(snap(mixed_scope))['periods'] if x['period'] == '2026-09-30')
        self.assertNotIn('ttm_revenue', p2['values']); self.assertNotIn('quarter_revenue', p2['values'])
        codes = {a['code'] for a in p2['anomalies']}
        self.assertIn('ttm_scope_or_unit_mismatch', codes)
        self.assertIn('quarter_scope_or_unit_mismatch', codes)
        self.assertTrue(p2['values']['revenue'] == 80.0)
        for code in ('ttm_scope_or_unit_mismatch', 'quarter_scope_or_unit_mismatch'):
            anomaly = next(a for a in p2['anomalies'] if a['code'] == code)
            self.assertTrue(anomaly['evidence_ids'])

    def test_eps_scope_mismatch_keeps_check_unknown(self):
        facts = [
            f('ni', 'net_income_parent', P, 10.0, scope='parent_ytd'),
            f('eps', 'eps', P, 5.0, 'CNY/share', scope='consolidated_ytd'),
            f('wsh', 'eps_basis_shares', P, 2.0, 'shares_bn'),
        ]
        p = data.metrics(snap(facts))['periods'][0]
        self.assertEqual(p['checks']['eps_consistency'], 'UNKNOWN')
        self.assertIn('eps_scope_mismatch', [a['code'] for a in p['anomalies']])
        self.assertNotIn('eps_income_inconsistent', [a['code'] for a in p['anomalies']])

    def test_balance_tolerance_rejects_material_mismatch(self):
        bad = snap([f('ast', 'assets', P, 1000.0), f('lia', 'liabilities', P, 600.0), f('eq', 'equity', P, 399.6)])
        p = data.metrics(bad)['periods'][0]
        self.assertEqual(p['checks']['balance'], 'FAIL')
        self.assertIn('balance_sheet_mismatch', [a['code'] for a in p['anomalies']])
        small_bad = snap([f('ast', 'assets', P, 0.1), f('lia', 'liabilities', P, 0.05), f('eq', 'equity', P, 0.0499)])
        self.assertEqual(data.metrics(small_bad)['periods'][0]['checks']['balance'], 'FAIL')
        good = snap([f('ast', 'assets', P, 1000.0), f('lia', 'liabilities', P, 600.0), f('eq', 'equity', P, 400.0000001)])
        self.assertEqual(data.metrics(good)['periods'][0]['checks']['balance'], 'PASS')

    def test_eps_tolerance_rejects_small_eps_mismatch(self):
        bad = snap([f('ni', 'net_income_parent', P, 50.0), f('eps', 'eps', P, 0.01, 'CNY/share'),
                    f('wsh', 'eps_basis_shares', P, 10000.0, 'shares_bn')])
        p = data.metrics(bad)['periods'][0]
        self.assertEqual(p['checks']['eps_consistency'], 'FAIL')
        self.assertIn('eps_income_inconsistent', [a['code'] for a in p['anomalies']])
        zero_bad = snap([f('ni', 'net_income_parent', P, 0.04), f('eps', 'eps', P, 0.0, 'CNY/share'),
                         f('wsh', 'eps_basis_shares', P, 10.0, 'shares_bn')])
        self.assertEqual(data.metrics(zero_bad)['periods'][0]['checks']['eps_consistency'], 'FAIL')

    def test_revenue_nonpositive_anomaly_zero_and_negative(self):
        for value, fid in ((0.0, 'rz'), (-5.0, 'rn')):
            facts = [f(fid, 'revenue', P, value), f('cost', 'cost', P, 10.0),
                     f('ni', 'net_income_parent', P, 1.0)]
            m = data.metrics(snap(facts))
            p = next(x for x in m['periods'] if x['period'] == P)
            anomaly = next(a for a in p['anomalies'] if a['code'] == 'revenue_nonpositive')
            self.assertEqual(anomaly['severity'], 'medium')
            self.assertEqual(anomaly['evidence_ids'], [fid])
            self.assertNotIn('gross_margin', p['values']); self.assertNotIn('net_margin', p['values'])
            self.assertEqual(m['anomaly_count'], 1)


class PrimaryClaimProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.t.name) / 'db.sqlite')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def _income(self):
        row = {'SECUCODE': S, 'REPORT_DATE': P, 'NOTICE_DATE': '2026-03-10',
               'TOTAL_OPERATE_INCOME': 100000000000, 'PARENT_NETPROFIT': 10000000000, 'BASIC_EPS': 5.0}
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                         canonical({'result': {'pages': 1, 'data': [row]}}), 'fixture')
        bal = {'SECUCODE': S, 'REPORT_DATE': P, 'NOTICE_DATE': '2026-03-10',
               'TOTAL_ASSETS': 100000000000, 'TOTAL_LIABILITIES': 40000000000, 'TOTAL_EQUITY': 60000000000,
               'SHARE_CAPITAL': 2000000000, 'MINORITY_EQUITY': 10000000000}
        providers.ingest(self.db, S, 'balance', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                         canonical({'result': {'pages': 1, 'data': [bal]}}), 'fixture')

    def test_suggestions_require_vendor_fact_and_handle_eps_and_minority(self):
        self._income()
        pdf_rid = self.db.save('cninfo', 'pdf', S, 'https://static.cninfo.com.cn/a.PDF', b'%PDF-mock', 'network')
        pages = [{'page': 1, 'text': '单位：人民币千元\n营业收入 100,000,000 90,000,000\n基本每股收益 5.00 4.00\n少数股东权益 10,000,000'}]
        with patch('vip.v3.providers.extract_pdf', return_value={'pages': pages}):
            sug = invoke(self.db, 'suggest_primary_claims', {'symbol': S, 'cutoff': C, 'period': P,
                                                             'filing_id': 'a1', 'raw_id': pdf_rid})
        self.assertIn('revenue', sug['suggestions'])
        c = sug['suggestions']['revenue']['candidates'][0]
        self.assertEqual(c['numeric_index'], 0)
        self.assertEqual(c['expected_value'], 100.0)
        self.assertTrue(c['vendor_fact_id'])
        self.assertEqual(c['expected_value_source']['kind'], 'archived_snapshot_fact')
        self.assertEqual(c['expected_value_source']['fact_id'], c['vendor_fact_id'])
        self.assertIn('minority_equity', sug['suggestions'])
        self.assertTrue(sug['suggestions']['minority_equity']['candidates'][0]['vendor_fact_id'])
        self.assertNotIn('eps', sug['suggestions'])
        self.assertIn('eps', sug['manual_review'])
        self.assertIn('eps', sug['missing'])
        for group in sug['suggestions'].values():
            for cand in group['candidates']:
                self.assertIsNotNone(cand['vendor_fact_id'])
                self.assertEqual(cand['expected_value_source']['kind'], 'archived_snapshot_fact')

    def test_verify_claim_binds_expected_value_to_vendor_fact(self):
        self._income()
        fact = next(x for x in self.db.facts(S, C) if x['metric'] == 'revenue')
        t = int(datetime(2026, 3, 10, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
        pdf_url = 'https://static.cninfo.com.cn/finalpage/2026-03-10/a1.PDF'
        idx_body = canonical({'announcements': [{'secCode': S[:6], 'announcementId': 'a1', 'announcementTitle': '2025年年度报告',
                                                 'announcementTime': t, 'adjunctUrl': 'finalpage/2026-03-10/a1.PDF'}]})
        idx_rid = self.db.save('cninfo', 'filing_index', S, 'https://www.cninfo.com.cn/new/hisAnnouncement/query', idx_body, 'network')
        pdf_rid = self.db.save('cninfo', 'pdf', S, pdf_url, b'%PDF-mock', 'network')
        with self.db.db:
            self.db.db.execute('INSERT INTO filings VALUES(?,?,?,?,?,?)',
                               ('a1', idx_rid, S, '2026-03-10', '2025年年度报告', pdf_url))
        claim = {'raw_id': pdf_rid, 'filing_id': 'a1', 'symbol': S, 'period': P, 'metric': 'revenue',
                 'scope': 'consolidated_ytd', 'page': 1, 'line': 2, 'raw_unit': 'CNY_thousand',
                 'numeric_index': 0, 'expected_value': 100.0, 'vendor_fact_id': fact['id']}
        pages = [{'page': 1, 'text': '单位：人民币千元\n营业收入 100,000,000 90,000,000'}]
        with patch('vip.v3.primary.extract_pdf', return_value={'pages': pages}):
            out = primary.verify_claim(self.db, claim, C)
            self.assertEqual(out['status'], 'NUMERIC_MATCH')
            self.assertEqual(out['semantic_status'], 'UNKNOWN')
            self.assertEqual(out['expected_value_source'], 'archived_fact')
            self.assertEqual(out['vendor_fact_id'], fact['id'])
            self.assertEqual(out['vendor_fact']['value'], 100.0)
            with self.assertRaisesRegex(ValueError, 'not bound to vendor fact'):
                primary.verify_claim(self.db, dict(claim, expected_value=101.0), C)
            with self.assertRaisesRegex(ValueError, 'period mismatch'):
                primary.verify_claim(self.db, dict(claim, period='2026-03-31'), C)


if __name__ == '__main__':
    unittest.main()
