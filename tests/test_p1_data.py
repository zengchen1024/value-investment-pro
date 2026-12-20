"""P1-02 tests: archived bytes, idempotent ingest, incremental reuse, revisions and injection checks."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT
from vip.v3 import data, localfacts, providers
from vip.v3.store import Store, canonical, sha
from test_v3 import C, P, S, pc, raw


def income_body(revenue, notice_date='2026-03-10', period=P):
    return canonical({'result': {'pages': 1, 'data': [dict(
        SECUCODE=S, REPORT_DATE=period, NOTICE_DATE=notice_date,
        TOTAL_OPERATE_INCOME=revenue, OPERATE_COST=300000000000,
        PARENT_NETPROFIT=72200000000, BASIC_EPS=16.14)]}})


class RawArchiveAndETLTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.t.name) / 'db.sqlite')

    def tearDown(self):
        self.db.close(); self.t.cleanup()

    def test_duplicate_ingest_is_idempotent_and_raw_bytes_reverify(self):
        rid1 = providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                                income_body(423700000000), 'fixture')['raw_id']
        rid2 = providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                                income_body(423700000000), 'fixture')['raw_id']
        self.assertEqual(rid1, rid2)
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM raw').fetchone()[0], 1)
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM facts').fetchone()[0], 4)
        raw_row = self.db.raw(rid1)
        self.assertEqual(sha(raw_row['body']), raw_row['digest'])
        snap = data.snapshot(self.db, S, C)
        self.assertEqual(snap['provenance'], 'BYTE_REPARSED')
        self.assertEqual(snap['selection_policy_version'], data.SELECTION_POLICY_VERSION)
        self.assertEqual(len(snap['snapshot_id']), 64)

    def test_incremental_reuses_archive_and_refresh_records_revision_without_polluting_old_snapshot(self):
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(url)
            body = income_body(423700000000) if len(calls) == 1 else income_body(432700000000, notice_date='2026-06-01')
            return url + '?' + providers.urllib.parse.urlencode(params or {}), body

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            first = providers.financials(self.db, S, 'income', C, '2025-01-01')
            second = providers.financials(self.db, S, 'income', C, '2025-01-01')
            refreshed = providers.financials(self.db, S, 'income', C, '2025-01-01', refresh=True)
        self.assertEqual(len(calls), 2)  # 1 first fetch + 1 forced refresh
        self.assertFalse(first['served_from_archive'])
        self.assertTrue(second['served_from_archive'])
        self.assertTrue(second['snapshots'][0]['cached'])
        self.assertEqual(first['snapshots'][0]['raw_id'], second['snapshots'][0]['raw_id'])
        self.assertEqual(refreshed['snapshots'][0]['raw_id'] != first['snapshots'][0]['raw_id'], True)
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM raw').fetchone()[0], 2)

        old = data.snapshot(self.db, S, '2026-03-10')
        old_again = data.snapshot(self.db, S, '2026-03-10')
        self.assertEqual(old['snapshot_id'], old_again['snapshot_id'])
        old_rev = next(f for f in old['facts'] if f['metric'] == 'revenue')
        self.assertAlmostEqual(old_rev['value'], 423.7)
        new = data.snapshot(self.db, S, C)
        new_rev = next(f for f in new['facts'] if f['metric'] == 'revenue')
        self.assertAlmostEqual(new_rev['value'], 432.7)
        self.assertNotEqual(old['snapshot_id'], new['snapshot_id'])
        rev_hist = next(r for r in new['revisions'] if r['metric'] == 'revenue')
        self.assertEqual(len(rev_hist['versions']), 2)
        self.assertEqual([v['selected'] for v in rev_hist['versions']], [False, True])
        self.assertAlmostEqual(old_rev['value'], 423.7)  # old cutoff still yields old revision

    def test_price_archive_reuse_avoids_refetch_when_fallback_cached(self):
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(url)
            if 'push2his' in url:
                raise ValueError('remote closed')
            body = canonical({'code': 0, 'data': {'sz300750': {'day': [['2026-12-18', '205', '205.3', '206', '203', '100']]}}})
            return url + '?' + providers.urllib.parse.urlencode(params or {}), body

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            first = providers.prices(self.db, S, '2026-12-18', '2026-12-18')
            second = providers.prices(self.db, S, '2026-12-18', '2026-12-18')
        self.assertEqual(len(calls), 3)  # eastmoney fail + tencent fetch; second only eastmoney retry, tencent cached
        self.assertFalse(first['served_from_archive'])
        self.assertTrue(second['served_from_archive'])
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM raw').fetchone()[0], 1)

    def test_snapshot_prefers_eastmoney_primary_over_previous_tencent_fallback(self):
        east_body = canonical({'data': {'code': '300750', 'klines': ['2026-12-18,204,205.3,206,203,100,1000']}})

        def fake_fetch(url, params=None, post=False):
            target = url + '?' + providers.urllib.parse.urlencode(params or {})
            if 'push2his' in url:
                if fake_fetch.fail_east:
                    raise ValueError('remote closed')
                return target, east_body
            return target, canonical({'code': 0, 'data': {'sz300750': {'day': [['2026-12-18', '204', '205.3', '206', '203', '100']]}}})

        fake_fetch.fail_east = True
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            first = providers.prices(self.db, S, '2026-12-18', '2026-12-18')
            fake_fetch.fail_east = False
            second = providers.prices(self.db, S, '2026-12-18', '2026-12-18', refresh=True)
        self.assertTrue(first['fallback_used']); self.assertFalse(second['fallback_used'])
        snap = data.snapshot(self.db, S, C)
        close = next(f for f in snap['facts'] if f['metric'] == 'close')
        self.assertEqual(close['provider'], 'eastmoney')  # primary supersedes fallback
        self.assertEqual(snap['conflicts'], [])
        rev = next(r for r in snap['revisions'] if r['metric'] == 'close')
        self.assertEqual({v['provider']: v['selected'] for v in rev['versions']}, {'tencent': False, 'eastmoney': True})

    def test_future_disclosure_and_period_rules(self):
        # Publication before period is rejected at ingestion (raw may be archived, no facts added).
        with self.assertRaisesRegex(ValueError, 'publication precedes period'):
            providers.ingest(
                self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                canonical({'result': {'pages': 1, 'data': [dict(SECUCODE=S, REPORT_DATE='2026-12-31', NOTICE_DATE='2026-01-01', TOTAL_OPERATE_INCOME=1)]}}),
                'fixture')
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM facts').fetchone()[0], 0)
        # Future publication is archived but filtered from earlier cutoff snapshots.
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get',
                         income_body(500000000000, notice_date='2026-12-19'), 'fixture')
        snap_before = data.snapshot(self.db, S, C)
        self.assertNotIn('revenue', [f['metric'] for f in snap_before['facts']])
        snap_after = data.snapshot(self.db, S, '2026-12-19')
        self.assertAlmostEqual(next(f['value'] for f in snap_after['facts'] if f['metric'] == 'revenue'), 500.0)

    def test_unit_error_injection_is_rejected(self):
        header = 'symbol,metric,period,published,scope,raw_value,raw_unit,normalized_value,unit,source_url,locator\n'
        bad = (header + f'{S},revenue,{P},2026-03-10,consolidated_ytd,4237,CNY_100m,4237,CNY_bn,https://example.com/report,p11\n').encode()
        rid = self.db.save('local_csv', 'facts', S, 'local://bad.csv', bad, 'local')
        with self.assertRaisesRegex(ValueError, 'conversion mismatch'):
            localfacts.parse(self.db.raw(rid))
        bad_unit = (header + f'{S},revenue,{P},2026-03-10,consolidated_ytd,4237,shares_100m,423.7,CNY_bn,https://example.com/report,p11\n').encode()
        rid2 = self.db.save('local_csv', 'facts', S, 'local://bad2.csv', bad_unit, 'local')
        with self.assertRaisesRegex(ValueError, 'unit dimension mismatch'):
            localfacts.parse(self.db.raw(rid2))

    def test_tampered_raw_bytes_are_detected_on_snapshot_and_cache_reuse(self):
        body = income_body(423700000000)
        def fake_fetch(url, params=None, post=False):
            return url + '?' + providers.urllib.parse.urlencode(params or {}), body
        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            rid = providers.financials(self.db, S, 'income', C, '2025-01-01')['snapshots'][0]['raw_id']
        self.db.db.execute('UPDATE raw SET body=? WHERE id=?', (body + b' ', rid)); self.db.db.commit()
        with self.assertRaisesRegex(ValueError, 'raw hash mismatch'):
            data.snapshot(self.db, S, C)
        with patch('vip.v3.providers.fetch', side_effect=AssertionError('cache lookup must fail before fetch')):
            with self.assertRaisesRegex(ValueError, 'raw hash mismatch'):
                providers.financials(self.db, S, 'income', C, '2025-01-01')

    def test_changed_cutoff_dedupes_identical_observations_and_preserves_old_snapshot(self):
        def fake_fetch(url, params=None, post=False):
            return url + '?' + providers.urllib.parse.urlencode(params or {}), income_body(423700000000)

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            providers.financials(self.db, S, 'income', '2026-03-10', '2025-01-01')
            before = data.snapshot(self.db, S, '2026-03-10')
            providers.financials(self.db, S, 'income', C, '2025-01-01')
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM raw').fetchone()[0], 2)
        after = data.snapshot(self.db, S, '2026-03-10')
        self.assertEqual(before['snapshot_id'], after['snapshot_id'])
        self.assertEqual({f['id'] for f in before['facts']}, {f['id'] for f in after['facts']})
        self.assertEqual(after['revisions'], [])
        new = data.snapshot(self.db, S, C)
        self.assertEqual({f['id'] for f in before['facts']}, {f['id'] for f in new['facts']})
        self.assertEqual(new['revisions'], [])

    def test_refresh_changed_body_dedupes_unchanged_fields_and_identical_refresh_is_idempotent(self):
        bodies = [income_body(423700000000), income_body(423700000000),
                  income_body(432700000000, notice_date='2026-06-01')]
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(url)
            return url + '?' + providers.urllib.parse.urlencode(params or {}), bodies[len(calls) - 1]

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            first = providers.financials(self.db, S, 'income', C, '2025-01-01')
            same = providers.financials(self.db, S, 'income', C, '2025-01-01', refresh=True)
            changed = providers.financials(self.db, S, 'income', C, '2025-01-01', refresh=True)
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM raw').fetchone()[0], 2)
        self.assertEqual(first['snapshots'][0]['raw_id'], same['snapshots'][0]['raw_id'])
        self.assertNotEqual(first['snapshots'][0]['raw_id'], changed['snapshots'][0]['raw_id'])
        snap = data.snapshot(self.db, S, C)
        facts = {f['metric']: f for f in snap['facts']}
        # Revenue revision is selected; unchanged-value rows disclosed on a new date remain same-valued versions.
        self.assertEqual(len([r for r in snap['revisions'] if r['metric'] == 'revenue']), 1)
        rev_hist = next(r for r in snap['revisions'] if r['metric'] == 'revenue')
        self.assertEqual(len(rev_hist['versions']), 2)
        self.assertEqual([v['superseded'] for v in rev_hist['versions']], [True, False])
        cost_hist = next(r for r in snap['revisions'] if r['metric'] == 'cost')
        self.assertEqual([v['value'] for v in cost_hist['versions']], [300.0, 300.0])
        self.assertAlmostEqual(facts['revenue']['value'], 432.7)

    def test_rollback_refresh_a_b_a_cache_serves_latest_observed_a(self):
        import time
        bodies = [income_body(423700000000), income_body(432700000000, notice_date='2026-06-01'), income_body(423700000000)]
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(url); time.sleep(0.002)
            return url + '?' + providers.urllib.parse.urlencode(params or {}), bodies[len(calls) - 1]

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            a1 = providers.financials(self.db, S, 'income', C, '2025-01-01')
            providers.financials(self.db, S, 'income', C, '2025-01-01', refresh=True)
            providers.financials(self.db, S, 'income', C, '2025-01-01', refresh=True)
            cached = providers.financials(self.db, S, 'income', C, '2025-01-01')
        self.assertEqual(len(calls), 3)
        self.assertTrue(cached['served_from_archive'])
        self.assertEqual(cached['snapshots'][0]['raw_id'], a1['snapshots'][0]['raw_id'])
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM raw').fetchone()[0], 2)

    def test_filings_post_cache_reuse_refresh_and_recorded_url(self):
        import time as _time
        from datetime import datetime, timezone, timedelta
        from vip.v3.tools import invoke
        t = int(datetime(2026, 3, 10, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
        stock = canonical({'stockList': [{'code': '300750', 'orgId': 'org1'}]})
        idx = canonical({'announcements': [{'secCode': '300750', 'announcementId': 'a1', 'announcementTitle': '2025年年度报告',
                                            'announcementTime': t, 'adjunctUrl': 'finalpage/2026-03-10/a1.PDF'}], 'hasMore': False, 'totalpages': 1})
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append((url, post, params))
            body = stock if 'szse_stock' in url else idx
            target = url + ('?' + providers.urllib.parse.urlencode(params) if params else '')
            return target, body

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            first = providers.filings(self.db, S, '2026-01-01', C)
            second = invoke(self.db, 'get_announcements', {'symbol': S, 'start': '2026-01-01', 'end': C, 'max_pages': 1})
            refreshed = providers.filings(self.db, S, '2026-01-01', C, refresh=True)
        self.assertEqual(len(calls), 4)  # first 2 + refresh 2; second served from archive
        self.assertFalse(first['served_from_archive']); self.assertFalse(first['stock_list_cached']); self.assertEqual(first['filing_index_cached'], [False])
        self.assertTrue(second['served_from_archive']); self.assertTrue(second['stock_list_cached']); self.assertEqual(second['filing_index_cached'], [True])
        self.assertFalse(refreshed['served_from_archive'])
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM filings').fetchone()[0], 1)
        self.assertEqual(calls[1][1], True)  # POST indexing request
        self.assertEqual(providers._request_recorded_url(calls[1][0], calls[1][2], post=True),
                         calls[1][0] + '?' + providers.urllib.parse.urlencode(calls[1][2]))
        # Real fetch() returns the same recorded URL shape for POST requests.
        class FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b'{}'
        class FakeOpener:
            def open(self, req, timeout=20): return FakeResp()
        with patch('vip.v3.providers.urllib.request.build_opener', return_value=FakeOpener()):
            recorded, _ = providers.fetch(calls[1][0], calls[1][2], post=True)
        self.assertEqual(recorded, providers._request_recorded_url(calls[1][0], calls[1][2], post=True))

    def test_download_filing_cache_refresh_and_pdf_magic(self):
        from datetime import datetime, timezone, timedelta
        t = int(datetime(2026, 3, 10, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
        stock = canonical({'stockList': [{'code': '300750', 'orgId': 'org1'}]})
        idx = canonical({'announcements': [{'secCode': '300750', 'announcementId': 'a1', 'announcementTitle': '2025年年度报告',
                                            'announcementTime': t, 'adjunctUrl': 'finalpage/2026-03-10/a1.PDF'}], 'hasMore': False, 'totalpages': 1})
        pdf_calls = []

        def fake_fetch(url, params=None, post=False):
            target = url + ('?' + providers.urllib.parse.urlencode(params) if params else '')
            if 'szse_stock' in url: return target, stock
            if 'hisAnnouncement' in url: return target, idx
            pdf_calls.append(url)
            return target, (b'%PDF-first' if len(pdf_calls) == 1 else b'%PDF-second')

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            providers.filings(self.db, S, '2026-01-01', C)
            d1 = providers.download_filing(self.db, 'a1')
            d2 = providers.download_filing(self.db, 'a1')
            d3 = providers.download_filing(self.db, 'a1', refresh=True)
            d4 = providers.download_filing(self.db, 'a1')
        self.assertFalse(d1['cached']); self.assertTrue(d2['cached']); self.assertEqual(d1['raw_id'], d2['raw_id'])
        self.assertFalse(d3['cached']); self.assertNotEqual(d3['raw_id'], d1['raw_id'])
        self.assertTrue(d4['cached']); self.assertEqual(d4['raw_id'], d3['raw_id'])
        self.assertEqual(len(pdf_calls), 2)
        # A cached PDF with invalid magic bytes is not served; it is refetched and validated.
        bad_url = 'https://static.cninfo.com.cn/finalpage/2026-03-10/bad.PDF'
        self.db.db.execute('INSERT INTO filings VALUES(?,?,?,?,?,?)', ('a2', self.db.db.execute('SELECT raw_id FROM filings WHERE id=?', ('a1',)).fetchone()[0], S, '2026-03-10', 'bad', bad_url))
        self.db.save('cninfo', 'pdf', S, bad_url, b'not-a-pdf', 'network')
        with patch('vip.v3.providers.fetch', return_value=(bad_url, b'%PDF-recovered')):
            d5 = providers.download_filing(self.db, 'a2')
        self.assertFalse(d5['cached']); self.assertGreater(d5['bytes'], 4)

    def test_snapshot_conflict_is_deterministic_and_marks_conflict_versions(self):
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get', income_body(423700000000), 'fixture')
        ts_body = canonical({'code': 0, 'data': {'fields': ['ts_code', 'ann_date', 'f_ann_date', 'end_date', 'report_type', 'comp_type', 'total_revenue'],
                                                 'items': [[S, '20260311', '20260311', '20251231', '1', '1', 432700000000]]}})
        rid = self.db.save('tushare', 'income', S, 'https://api.tushare.pro/test', ts_body, 'fixture')
        self.db.add(rid, providers.parse(self.db.raw(rid)))
        s1 = data.snapshot(self.db, S, C); s2 = data.snapshot(self.db, S, C)
        self.assertEqual(s1['snapshot_id'], s2['snapshot_id'])
        self.assertEqual(len(s1['conflicts']), 1)
        self.assertEqual(s1['conflicts'][0]['ids'], sorted(s1['conflicts'][0]['ids']))
        rev = next(r for r in s1['revisions'] if r['metric'] == 'revenue' and r['conflict'])
        self.assertTrue(all(not v['selected'] and not v['superseded'] for v in rev['versions']))
        self.assertNotIn('revenue', [f['metric'] for f in s1['facts']])

    def test_same_publication_backdated_revision_surfaces_conflict_at_old_cutoff(self):
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get', income_body(423700000000), 'fixture')
        old_before = data.snapshot(self.db, S, '2026-03-10')
        self.assertAlmostEqual(next(f['value'] for f in old_before['facts'] if f['metric'] == 'revenue'), 423.7)
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get?x=2',
                         income_body(432700000000, notice_date='2026-03-10'), 'fixture')
        old_after = data.snapshot(self.db, S, '2026-03-10')
        self.assertEqual(old_after['conflicts'][0]['reason'], 'same-publication conflicting values')
        self.assertNotIn('revenue', [f['metric'] for f in old_after['facts']])
        # Later cutoff keeps both versions in history and refuses to select a conflicting value.
        self.assertTrue(any(r['conflict'] for r in old_after['revisions'] if r['metric'] == 'revenue'))

    def test_tampered_cached_price_raw_is_not_hidden_by_fallback(self):
        good = canonical({'data': {'code': '300750', 'klines': ['2026-12-18,204,205.3,206,203,100,1000']}})
        calls = []

        def fake_fetch(url, params=None, post=False):
            calls.append(url)
            if 'push2his' in url:
                return url + '?' + providers.urllib.parse.urlencode(params or {}), good
            raise ValueError('tencent should not be called')

        with patch('vip.v3.providers.fetch', side_effect=fake_fetch):
            providers.prices(self.db, S, '2026-12-18', '2026-12-18')
            rid = self.db.db.execute('SELECT id FROM raw').fetchone()[0]
            self.db.db.execute('UPDATE raw SET body=? WHERE id=?', (good + b' ', rid)); self.db.db.commit()
            with self.assertRaisesRegex(ValueError, 'raw hash mismatch'):
                providers.prices(self.db, S, '2026-12-18', '2026-12-18')
        self.assertEqual(len(calls), 1)  # tamper surfaced; no Tencent fallback attempted


if __name__ == '__main__':
    unittest.main()
