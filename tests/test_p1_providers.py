"""P1-01 provider acceptance tests: price fallback and detailed balance mapping."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT
from vip.v3 import providers
from vip.v3.store import Store, canonical
from test_v3 import C, P, S, pc, raw

TENCENT_BODY = canonical({'code': 0, 'msg': '', 'data': {'sz300750': {'day': [
    ['2026-12-17', '206.00', '206.73', '207.00', '204.00', '1000'],
    ['2026-12-18', '205.00', '205.30', '206.00', '203.00', '1200'],
]}}})


class ProviderFallbackTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.t.name) / 'db.sqlite')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_price_falls_back_to_tencent_with_disclosed_source(self):
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append((url, params))
            if 'push2his' in url:
                raise ValueError('Remote end closed connection without response')
            return url + '?' + providers.urllib.parse.urlencode(params or {}), TENCENT_BODY

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            result = providers.prices(self.db, S, '2026-12-17', '2026-12-18')
        self.assertTrue(result['fallback_used'])
        self.assertEqual(result['sources'], ['tencent'])
        self.assertEqual(result['primary_source'], 'eastmoney')
        self.assertEqual(result['fallback_errors'][0]['eastmoney_error'], 'Remote end closed connection without response')
        self.assertEqual(len(calls), 2)
        facts = self.db.facts(S, C, 'close')
        self.assertEqual(sorted(f['period'] for f in facts), ['2026-12-17', '2026-12-18'])
        self.assertAlmostEqual(next(f['value'] for f in facts if f['period'] == '2026-12-18'), 205.3)
        self.assertEqual({f['provider'] for f in facts}, {'tencent'})

    def test_price_uses_eastmoney_when_available(self):
        def fake_fetch(url, params=None, post=False):
            return url, pc()
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            result = providers.prices(self.db, S, '2026-12-18', '2026-12-18')
        self.assertFalse(result['fallback_used'])
        self.assertEqual(result['sources'], ['eastmoney'])
        self.assertNotIn('fallback_errors', result)
        self.assertEqual({f['provider'] for f in self.db.facts(S, C, 'close')}, {'eastmoney'})

    def test_price_reports_both_failures(self):
        def fake_fetch(url, params=None, post=False):
            if 'push2his' in url:
                raise ValueError('eastmoney down')
            raise ValueError('tencent down')
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            with self.assertRaisesRegex(ValueError, 'eastmoney.*tencent fallback'):
                providers.prices(self.db, S, '2026-12-18', '2026-12-18')

    def test_tencent_parser_rejects_bad_ohlc_and_wrong_symbol(self):
        bad = canonical({'code': 0, 'data': {'sz300750': {'day': [['2026-12-18', '205.00', '300.00', '206.00', '203.00', '1']]}}})
        with self.assertRaisesRegex(ValueError, 'OHLC'):
            providers.ingest(self.db, S, 'price', 'https://web.ifzq.gtimg.cn/x', bad, provider='tencent')
        wrong = canonical({'code': 0, 'data': {'sh600519': {'day': [['2026-12-18', '205.00', '205.30', '206.00', '203.00', '1']]}}})
        with self.assertRaisesRegex(ValueError, 'missing symbol'):
            providers.ingest(self.db, S, 'price', 'https://web.ifzq.gtimg.cn/x', wrong, provider='tencent')

    def test_detailed_balance_maps_shares_and_minority_equity(self):
        row = {'SECUCODE': S, 'REPORT_DATE': P, 'NOTICE_DATE': '2026-03-10',
               'TOTAL_ASSETS': 1000000000000, 'TOTAL_LIABILITIES': 600000000000,
               'TOTAL_EQUITY': 400000000000, 'MONETARYFUNDS': 100000000000,
               'SHARE_CAPITAL': 4627250000, 'MINORITY_EQUITY': 36335776000}
        body = canonical({'result': {'pages': 1, 'data': [row]}})
        providers.ingest(self.db, S, 'balance', 'https://datacenter-web.eastmoney.com/api/data/v1/get', body, 'fixture')
        snap = __import__('vip.v3.data', fromlist=['snapshot']).snapshot(self.db, S, C)
        vals = {f['metric']: f for f in snap['facts']}
        self.assertAlmostEqual(vals['shares']['value'], 4.62725)
        self.assertEqual(vals['shares']['unit'], 'shares_bn')
        self.assertAlmostEqual(vals['minority_equity']['value'], 36.335776)

    def test_eastmoney_http200_parse_failure_falls_back_and_is_not_cached(self):
        calls = []
        good_eastmoney = canonical({'data': {'code': '300750', 'klines': ['2026-12-18,204,205.3,206,203,100,1000']}})

        def fake_fetch(url, params=None, post=False):
            calls.append(url)
            target = url + '?' + providers.urllib.parse.urlencode(params or {})
            if 'push2his' in url:
                return target, b'{"rc":102,"data":null}'  # HTTP-200-shaped error payload
            return target, TENCENT_BODY

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            result = providers.prices(self.db, S, '2026-12-17', '2026-12-18')
        self.assertTrue(result['fallback_used'])
        self.assertEqual(result['sources'], ['tencent'])
        proj = [row for row in self.db.db.execute('SELECT provider FROM raw')]
        self.assertEqual([r['provider'] for r in proj], ['tencent'])  # invalid Eastmoney body not archived
        self.assertEqual({f['provider'] for f in self.db.facts(S, C, 'close')}, {'tencent'})

    def test_invalid_cached_raw_is_ignored_and_refetched(self):
        ep = {'secid': '0.300750', 'fields1': 'f1,f2,f3,f4,f5,f6', 'fields2': 'f51,f52,f53,f54,f55,f56,f57', 'klt': 101, 'fqt': 0, 'beg': '20261218', 'end': '20261218', 'lmt': 200, 'ut': 'fa5fd1943c7b386f172d6893dbfba10b'}
        recorded = 'https://push2his.eastmoney.com/api/qt/stock/kline/get?' + providers.urllib.parse.urlencode(ep)
        bad = b'{"rc":102,"data":null}'
        self.db.save('eastmoney', 'price', S, recorded, bad, 'network')
        good = canonical({'data': {'code': '300750', 'klines': ['2026-12-18,204,205.3,206,203,100,1000']}})

        def fake_fetch(url, params=None, post=False):
            return url + '?' + providers.urllib.parse.urlencode(params or {}), good

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            result = providers.prices(self.db, S, '2026-12-18', '2026-12-18')
        self.assertEqual(result['sources'], ['eastmoney'])
        self.assertAlmostEqual(next(f['value'] for f in self.db.facts(S, C, 'close')), 205.3)

    def test_retry_catches_remote_disconnected(self):
        import http.client
        attempts = []

        class FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b'{"ok":true}'

        class FakeOpener:
            def open(self, req, timeout=20):
                attempts.append(req.full_url)
                if len(attempts) == 1:
                    raise http.client.RemoteDisconnected('Remote end closed connection without response')
                return FakeResp()

        with patch('vip.v3.providers.urllib.request.build_opener', return_value=FakeOpener()), \
             patch('vip.v3.providers.time.sleep', return_value=None):
            url, body = providers.fetch('https://datacenter-web.eastmoney.com/api/data/v1/get', {'a': 1})
        self.assertEqual(len(attempts), 2)
        self.assertEqual(body, b'{"ok":true}')

    def test_legacy_balance_raw_mapping_still_revalidates(self):
        row = {'SECUCODE': S, 'REPORT_DATE': P, 'NOTICE_DATE': '2026-03-10',
               'TOTAL_ASSETS': 1000, 'TOTAL_LIABILITIES': 400, 'TOTAL_EQUITY': 600,
               'SHARE_CAPITAL': 4627250000}
        body = canonical({'result': {'pages': 1, 'data': [row]}})
        legacy_url = 'https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_DMSK_FN_BALANCE&columns=ALL'
        providers.ingest(self.db, S, 'balance', legacy_url, body, 'fixture')
        snap = __import__('vip.v3.data', fromlist=['snapshot']).snapshot(self.db, S, C)
        vals = {f['metric']: f for f in snap['facts']}
        self.assertIn('share_capital_cny', vals)
        self.assertNotIn('shares', vals)
        self.assertAlmostEqual(vals['share_capital_cny']['value'], 4.62725)
        self.assertEqual(vals['share_capital_cny']['unit'], 'CNY_bn')

    def test_tencent_parser_validates_code_window_and_empty_range(self):
        url = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sz300750,day,2026-12-14,2026-12-18,640,bfq'
        err_body = canonical({'code': 1, 'data': {'sz300750': {'day': [['2026-12-18', '205', '205.3', '206', '203', '1']]}}})
        with self.assertRaisesRegex(ValueError, 'tencent response error'):
            providers.ingest(self.db, S, 'price', url, err_body, provider='tencent')
        out_body = canonical({'code': 0, 'data': {'sz300750': {'day': [['2026-12-25', '205', '205.3', '206', '203', '1']]}}})
        with self.assertRaisesRegex(ValueError, 'outside requested range'):
            providers.ingest(self.db, S, 'price', url, out_body, provider='tencent')
        empty_body = canonical({'code': 0, 'data': {'sz300750': {'day': []}}})
        with self.assertRaisesRegex(ValueError, 'no klines'):
            providers.ingest(self.db, S, 'price', url, empty_body, provider='tencent')

    def test_profile_and_universe_reuse_archived_response(self):
        stock_list = canonical({'stockList': [{'code': '300750', 'zwjc': 'synthetic', 'orgId': 'org1'}, {'code': '600519', 'zwjc': 'synthetic2', 'orgId': 'org2'}]})
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(url); return url, stock_list

        from vip.v3.tools import invoke
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            p1 = providers.profile(self.db, S); p2 = providers.profile(self.db, S)
            u1 = invoke(self.db, 'get_market_universe', {}); u2 = invoke(self.db, 'get_market_universe', {})
        self.assertFalse(p1['cached']); self.assertTrue(p2['cached'])
        # The identical stock-list bytes share one canonical CNINFO cache entry across profile/universe.
        self.assertTrue(u1['cached']); self.assertTrue(u2['cached'])
        self.assertEqual(len(calls), 1)

    def test_collect_company_discloses_price_fallback(self):
        from vip.v3.tools import invoke
        with patch('vip.v3.providers.financials', return_value={'snapshots': [], 'complete_pages': True}), \
             patch('vip.v3.providers.prices', return_value={'snapshots': [], 'fallback_used': True, 'primary_source': 'eastmoney',
                                                            'fallback_errors': [{'eastmoney_error': 'remote closed'}], 'sources': ['tencent']}), \
             patch('vip.v3.providers.filings', return_value={'filings': [], 'complete_pages': True}):
            out = invoke(self.db, 'collect_company', {'symbol': S, 'start': '2026-01-01', 'cutoff': C, 'filing_pages': 1})
        self.assertEqual(out['status'], 'PARTIAL')
        self.assertEqual(out['steps']['recent_prices']['status'], 'DEGRADED')
        self.assertEqual(out['network_anomalies'][0]['error'], 'remote closed')

    def test_financials_balance_uses_detailed_report_and_secucode_filter(self):
        seen = {}
        row = {'SECUCODE': S, 'REPORT_DATE': P, 'NOTICE_DATE': '2026-03-10',
               'TOTAL_ASSETS': 1000, 'TOTAL_LIABILITIES': 400, 'TOTAL_EQUITY': 600,
               'SHARE_CAPITAL': 4627250000, 'MINORITY_EQUITY': 100}
        body = canonical({'result': {'pages': 1, 'data': [row]}})

        def fake_fetch(url, params=None, post=False):
            seen.update(params)
            return url + '?' + providers.urllib.parse.urlencode(params or {}), body

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            result = providers.financials(self.db, S, 'balance', C, '2025-01-01')
        self.assertTrue(result['complete_pages'])
        self.assertEqual(seen['reportName'], 'RPT_F10_FINANCE_GBALANCE')
        self.assertIn('SECUCODE="300750.SZ"', seen['filter'])
        self.assertNotIn('SECURITY_CODE=', seen['filter'])


if __name__ == '__main__':
    unittest.main()
