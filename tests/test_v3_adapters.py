import unittest,tempfile,json,sys,os,io,copy
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _support import ROOT
from vip.v3.store import Store,canonical
from vip.v3 import providers,data,tushare_adapter,primary
from vip.v3.tools import invoke
from test_v3 import raw,S,P,C,pc
class AdapterTests(unittest.TestCase):
    def setUp(self):self.t=tempfile.TemporaryDirectory();self.db=Store(Path(self.t.name)/'db.sqlite')
    def tearDown(self):self.db.close();self.t.cleanup()
    def ts(self,kind,items,fields):
        b=canonical({'code':0,'data':{'fields':fields,'items':items}});rid=self.db.save('tushare',kind,S,'https://api.tushare.pro/test',b,'fixture');self.db.add(rid,providers.parse(self.db.raw(rid)));return rid
    def test_ts_income_and_units(self):
        self.ts('income',[[S,'20260310','20260310','20251231','1','1',423700000000,300000000000,72200000000,16.14]],['ts_code','ann_date','f_ann_date','end_date','report_type','comp_type','total_revenue','oper_cost','n_income_attr_p','basic_eps']);r=data.snapshot(self.db,S,C)['facts'];self.assertAlmostEqual(next(x['value'] for x in r if x['metric']=='revenue'),423.7)
    def test_ts_share_units_and_percentile(self):
        self.ts('daily_basic',[[S,'20261217',205.3,12,2.4,462725,95000000],[S,'20261218',205.3,10,2.3,462725,95000000]],['ts_code','trade_date','close','pe_ttm','pb','total_share','total_mv']);r=data.snapshot(self.db,S,C)['facts'];self.assertAlmostEqual(next(x['value'] for x in r if x['metric']=='daily_total_shares'),4.62725);h=invoke(self.db,'get_valuation_history',{'symbol':S,'cutoff':C,'metric':'pe_ttm','start':'2026-01-01'});self.assertEqual(h['percentile'],.5)
    def test_ts_parent_statement_rejected(self):
        with self.assertRaises(ValueError):self.ts('income',[[S,'20260310','20260310','20251231','6','1',423700000000]],['ts_code','ann_date','f_ann_date','end_date','report_type','comp_type','total_revenue'])
    def test_ts_secret_missing(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(ValueError,'TUSHARE_TOKEN'):tushare_adapter.request('income',S,'2026-01-01',C)
    def test_cross_provider_conflict(self):
        providers.ingest(self.db,S,'income','https://datacenter-web.eastmoney.com',raw('income'));self.ts('income',[[S,'20260311','20260311','20251231','1','1',432700000000]],['ts_code','ann_date','f_ann_date','end_date','report_type','comp_type','total_revenue']);self.assertEqual(len(data.snapshot(self.db,S,C)['conflicts']),1)
    def test_local_csv(self):
        def make(v):return ('symbol,metric,period,published,scope,raw_value,raw_unit,normalized_value,unit,source_url,locator\n'+f'{S},revenue,{P},2026-03-10,consolidated_ytd,4237,CNY_100m,{v},CNY_bn,https://example.com/report,p11\n').encode()
        rid=self.db.save('local_csv','facts',S,'local://fixture.csv',make('423.7'),'local');self.db.add(rid,providers.parse(self.db.raw(rid)));self.assertAlmostEqual(data.snapshot(self.db,S,C)['facts'][0]['value'],423.7)
        rid=self.db.save('local_csv','facts',S,'local://wrong.csv',make('4237'),'local');
        with self.assertRaisesRegex(ValueError,'conversion mismatch'):providers.parse(self.db.raw(rid))
    def test_universe_mock(self):
        b=canonical({'stockList':[{'code':'300750','zwjc':'synthetic','orgId':'org1'},{'code':'600519','zwjc':'synthetic2','orgId':'org2'},{'code':'00700','zwjc':'excluded'}]})
        with patch('vip.v3.providers.fetch',return_value=('https://www.cninfo.com.cn/new/data/szse_stock.json',b)):
            r=invoke(self.db,'get_market_universe',{});self.assertEqual({x['symbol'] for x in r['symbols']},{S,'600519.SH'})
    def test_cninfo_index_and_pdf_mock(self):
        from datetime import datetime,timezone,timedelta
        t=int(datetime(2026,3,10,tzinfo=timezone(timedelta(hours=8))).timestamp()*1000);j={'announcements':[{'secCode':S[:6],'announcementId':'a1','announcementTitle':'2025\u5e74\u5e74\u5ea6\u62a5\u544a','announcementTime':t,'adjunctUrl':'finalpage/2026-03-10/a1.PDF'}],'hasMore':False,'totalpages':1};u='https://www.cninfo.com.cn/new/data/szse_stock.json';v='https://www.cninfo.com.cn/new/hisAnnouncement/query';w='https://static.cninfo.com.cn/finalpage/2026-03-10/a1.PDF';
        with patch('vip.v3.providers.fetch',side_effect=[(u,canonical({'stockList':[{'code':S[:6],'orgId':'org1'}]})),(v,canonical(j)),(w,b'%PDF-mocked')]):
            f=providers.filings(self.db,S,'2026-01-01',C);self.assertTrue(f['complete_pages']);r=invoke(self.db,'download_recent_reports',{'symbol':S,'cutoff':C,'max_count':1});self.assertEqual(r['reports'][0]['status'],'FETCHED');rid=r['reports'][0]['raw_id']
        # mocked PDF text verifies source-index bindings and page/token extraction; NOT live proof.
        text='\u5355\u4f4d\uff1a\u4eba\u6c11\u5e01\u5343\u5143\n\u8425\u4e1a\u6536\u5165 423,701,834 362,013,123';claim={'raw_id':rid,'filing_id':'a1','symbol':S,'page':1,'metric':'revenue','raw_unit':'CNY_thousand','numeric_index':0,'expected_value':423.701834}
        with patch('vip.v3.primary.extract_pdf',return_value={'pages':[{'page':1,'text':text}]}):
            p=primary.verify_claim(self.db,claim,C);self.assertEqual(p['status'],'NUMERIC_MATCH');self.assertEqual(p['semantic_status'],'UNKNOWN')
            claim['expected_value']*=10
            with self.assertRaisesRegex(ValueError,'numeric mismatch'):primary.verify_claim(self.db,claim,C)
    def test_pdf_parser_real_blank(self):
        try:from pypdf import PdfWriter
        except ImportError:self.skipTest('optional pypdf not installed')
        w=PdfWriter();w.add_blank_page(100,100);b=io.BytesIO();w.write(b);rid=self.db.save('cninfo','pdf',S,'https://static.cninfo.com.cn/synthetic.pdf',b.getvalue(),'fixture');self.assertEqual(providers.extract_pdf(self.db,rid)['pages'][0]['text'],'')
    def test_unit_context_continuation_pages(self):
        t1='单位：人民币千元\n项目 期末余额\n资产总计 1,000'
        t2='负债合计 400\n单位：股\n总股本 5'
        self.assertEqual(primary.row_candidates(t2,'liabilities','CNY_thousand'),[])
        self.assertEqual(primary.page_contexts([{'page':1,'text':t1},{'page':2,'text':t2}]),[None,'CNY_thousand'])
        r1=primary.row_candidates(t2,'liabilities','CNY_thousand',prior_unit='CNY_thousand');self.assertEqual(len(r1),1);self.assertEqual(r1[0]['raw_numbers'],['400'])
        r2=primary.row_candidates(t2,'shares','shares',prior_unit='CNY_thousand');self.assertEqual(len(r2),1);self.assertEqual(r2[0]['line'],3)
        self.assertEqual(primary.row_candidates(t2,'shares','CNY_thousand',prior_unit='CNY_thousand'),[])
    def test_primary_claim_line_and_continuation_unit(self):
        from datetime import datetime,timezone,timedelta
        from vip.v3.store import canonical
        t=int(datetime(2026,3,10,tzinfo=timezone(timedelta(hours=8))).timestamp()*1000)
        j={'announcements':[{'secCode':S[:6],'announcementId':'a1','announcementTitle':'2025年年度报告','announcementTime':t,'adjunctUrl':'finalpage/2026-03-10/a1.PDF'}],'hasMore':False,'totalpages':1}
        u='https://www.cninfo.com.cn/new/data/szse_stock.json';v='https://www.cninfo.com.cn/new/hisAnnouncement/query';w='https://static.cninfo.com.cn/finalpage/2026-03-10/a1.PDF'
        with patch('vip.v3.providers.fetch',side_effect=[(u,canonical({'stockList':[{'code':S[:6],'orgId':'org1'}]})),(v,canonical(j)),(w,b'%PDF-mocked')]):
            providers.filings(self.db,S,'2026-01-01',C);r=invoke(self.db,'download_recent_reports',{'symbol':S,'cutoff':C,'max_count':1});rid=r['reports'][0]['raw_id']
        pages=[{'page':1,'text':'单位：人民币千元\n合并资产负债表\n二、营业总收入 100,000 90,000\n三、营业总收入 200,000 180,000'},{'page':2,'text':'负债合计 400,000,000 380,000,000'}]
        base={'raw_id':rid,'filing_id':'a1','symbol':S}
        with patch('vip.v3.primary.extract_pdf',return_value={'pages':pages}):
            with self.assertRaisesRegex(ValueError,'set line'):primary.verify_claim(self.db,dict(base,page=1,metric='revenue',raw_unit='CNY_thousand',numeric_index=0,expected_value=.2),C)
            p=primary.verify_claim(self.db,dict(base,page=1,line=4,metric='revenue',raw_unit='CNY_thousand',numeric_index=0,expected_value=.2),C)
            self.assertEqual(p['line'],4)
            p2=primary.verify_claim(self.db,dict(base,page=2,metric='liabilities',raw_unit='CNY_thousand',numeric_index=0,expected_value=400.0),C)
            self.assertEqual(p2['value'],400.0)
    def test_roic_small_denominator(self):self.assertEqual(invoke(self.db,'calculate_roic',dict(core_ebit=10,tax_rate=.15,opening_invested_capital=-1,closing_invested_capital=0,revenue=100))['status'],'UNKNOWN')
    def test_collect_partial(self):
        with patch('vip.v3.providers.financials',side_effect=ValueError('mock error')),patch('vip.v3.providers.prices',return_value={'snapshots':[]}),patch('vip.v3.providers.filings',return_value={'complete_pages':False}):
            r=invoke(self.db,'collect_company',{'symbol':S,'start':'2026-01-01','cutoff':C,'filing_pages':1});self.assertEqual(r['status'],'PARTIAL');self.assertEqual(r['steps']['income']['status'],'ERROR')
if __name__=='__main__':unittest.main()
