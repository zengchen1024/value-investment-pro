"""Fixed-host, read-only adapters; no keys required for EM/CNINFO. Endpoint contracts are provisional."""
import http.client,json,re,time,urllib.request,urllib.parse,urllib.error,html
from datetime import datetime,timezone,timedelta,date
from .store import need,day,numeric,ArchiveIntegrityError
MAPPING_VERSION='eastmoney-map-3'
HOSTS={'www.cninfo.com.cn','static.cninfo.com.cn','datacenter-web.eastmoney.com','push2his.eastmoney.com','web.ifzq.gtimg.cn'}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): raise ValueError('redirect rejected; verify source manually')
def fetch(url,params=None,post=False,limit=50_000_000):
    u=urllib.parse.urlsplit(url);need(u.scheme=='https' and u.netloc in HOSTS,'host not allowed')
    data=urllib.parse.urlencode(params or {}).encode();target=url if post or not data else url+'?'+data.decode()
    referer=('https://www.cninfo.com.cn/' if 'cninfo' in u.netloc else
             'https://gu.qq.com/' if 'gtimg' in u.netloc else 'https://data.eastmoney.com/')
    req=urllib.request.Request(target,data=data if post else None,headers={'User-Agent':'ValueInvestingPro/3.0 research','Referer':referer,'Accept':'application/json,application/pdf,*/*'})
    opener=urllib.request.build_opener(NoRedirect())
    for i in range(2):
        try:
            with opener.open(req,timeout=20) as r: body=r.read(limit+1)
            need(len(body)<=limit,'response too large');return (url+'?'+data.decode() if post and data else target),body
        except (urllib.error.URLError,TimeoutError,OSError,http.client.HTTPException) as e:
            if i:raise
            time.sleep(1)
def symbol_ok(s):
    need(isinstance(s,str) and re.fullmatch(r'(?:6\d{5}\.SH|[03]\d{5}\.SZ)',s),'only SH/SZ A shares supported');return s
# Source fields use CNY yuan, disclosed consolidated cumulative report values, never infer from magnitude.
MAP={
'income':('RPT_F10_FINANCE_GINCOME',{
    'TOTAL_OPERATE_INCOME':'revenue','OPERATE_INCOME':'operating_revenue','TOTAL_OPERATE_COST':'total_operating_cost',
    'OPERATE_COST':'cost','PARENT_NETPROFIT':'net_income_parent','BASIC_EPS':'eps','DILUTED_EPS':'diluted_eps',
    'DEDUCT_PARENT_NETPROFIT':'deducted_net_income_parent',
    'FE_INTEREST_INCOME':'interest_income','FE_INTEREST_EXPENSE':'interest_expense',
    'INVEST_INCOME':'investment_income','INVEST_JOINT_INCOME':'equity_method_income_disclosed',
    'FAIRVALUE_CHANGE_INCOME':'fair_value_change','ASSET_DISPOSAL_INCOME':'disposal_gain',
    'NONBUSINESS_INCOME':'nonbusiness_income','NONBUSINESS_EXPENSE':'nonbusiness_expense',
    'INCOME_TAX':'income_tax','MINORITY_INTEREST':'minority_profit',
    'OPERATE_PROFIT':'operating_profit','TOTAL_PROFIT':'total_profit',
    'SALE_EXPENSE':'selling_expense','MANAGE_EXPENSE':'admin_expense',
    'RESEARCH_EXPENSE':'research_expense','FINANCE_EXPENSE':'finance_expense',
    'OPERATE_TAX_ADD':'taxes_and_surcharges'}),
'balance':('RPT_F10_FINANCE_GBALANCE',{
    'TOTAL_ASSETS':'assets','TOTAL_LIABILITIES':'liabilities','TOTAL_EQUITY':'equity',
    'TOTAL_CURRENT_ASSETS':'current_assets','TOTAL_CURRENT_LIAB':'current_liabilities',
    'TOTAL_NONCURRENT_ASSETS':'noncurrent_assets','TOTAL_NONCURRENT_LIAB':'noncurrent_liabilities',
    'MONETARYFUNDS':'cash','INVENTORY':'inventory','ACCOUNTS_RECE':'receivables','ACCOUNTS_PAYABLE':'payables',
    'NOTE_RECE':'notes_receivable','NOTE_PAYABLE':'notes_payable',
    'CONTRACT_ASSET':'contract_assets','PREPAYMENT':'prepayments','OTHER_CURRENT_ASSET':'other_current_assets',
    'OTHER_CURRENT_LIAB':'other_current_liabilities','TAX_PAYABLE':'taxes_payable',
    'STAFF_SALARY_PAYABLE':'employee_benefits_payable','OTHER_NONCURRENT_ASSET':'other_noncurrent_assets',
    'OTHER_NONCURRENT_LIAB':'other_noncurrent_liabilities','LONG_PREPAID_EXPENSE':'long_term_prepaid_expenses',
    'DIVIDEND_RECE':'dividends_receivable','FINANCE_RECE':'finance_receivables','LONG_RECE':'long_term_receivables',
    'TOTAL_OTHER_PAYABLE':'other_payables','TOTAL_OTHER_RECE':'other_receivables',
    'SHARE_CAPITAL':'shares','MINORITY_EQUITY':'minority_equity',
    'SHORT_LOAN':'short_term_debt','LONG_LOAN':'long_term_debt','BOND_PAYABLE':'bonds_payable',
    'LEASE_LIAB':'lease_liabilities','NONCURRENT_LIAB_1YEAR':'current_liabilities_due',
    'CONTRACT_LIAB':'contract_liabilities','DEFER_INCOME':'deferred_revenue',
    'DEFER_TAX_ASSET':'deferred_tax_assets','DEFER_TAX_LIAB':'deferred_tax_liabilities',
    'PREDICT_LIAB':'provisions','FIXED_ASSET':'fixed_assets','CIP':'construction_in_progress',
    'INTANGIBLE_ASSET':'intangible_assets','GOODWILL':'goodwill','USERIGHT_ASSET':'right_of_use_assets',
    'LONG_EQUITY_INVEST':'long_term_equity_investments','OTHER_EQUITY_INVEST':'other_equity_investments',
    'TRADE_FINASSET_NOTFVTPL':'trading_financial_assets',
    'OTHER_NONCURRENT_FINASSET':'other_noncurrent_financial_assets',
    'HOLD_MATURITY_INVEST':'held_to_maturity_investments',
    'TOTAL_PARENT_EQUITY':'total_parent_equity','TREASURY_SHARES':'treasury_stock'}),
'cashflow':('RPT_F10_FINANCE_GCASHFLOW',{
    'NETCASH_OPERATE':'ocf','CONSTRUCT_LONG_ASSET':'capex',
    'SALES_SERVICES':'cash_from_sales','RECEIVE_TAX_REFUND':'tax_refunds_received',
    'BUY_SERVICES':'cash_for_services','PAY_STAFF_CASH':'cash_paid_to_employees',
    'RECEIVE_INVEST_INCOME':'investment_income_cash_received','WITHDRAW_INVEST':'investment_recovery_cash',
    'INVEST_PAY_CASH':'investment_purchase_cash','DISPOSAL_LONG_ASSET':'disposal_long_asset_cash',
    'DISPOSAL_SUBSIDIARY_OTHER':'disposal_subsidiary_cash','RECEIVE_OTHER_INVEST':'other_investing_receipts',
    'PAY_OTHER_INVEST':'other_investing_payments','ASSIGN_DIVIDEND_PORFIT':'dividends_and_interest_paid',
    'SUBSIDIARY_PAY_DIVIDEND':'subsidiary_dividends_paid','PAY_DEBT_CASH':'debt_repaid',
    'RECEIVE_LOAN_CASH':'loan_proceeds','ISSUE_BOND':'bond_proceeds','ACCEPT_INVEST_CASH':'absorbing_investment_cash',
    'SUBSIDIARY_ACCEPT_INVEST':'subsidiary_absorbing_investment_cash','RECEIVE_OTHER_FINANCE':'other_financing_receipts',
    'PAY_OTHER_FINANCE':'other_financing_payments','PAY_ALL_TAX':'cash_taxes_paid',
    'NETCASH_INVEST':'investing_cash_flow','NETCASH_FINANCE':'financing_cash_flow',
    'CCE_ADD':'cash_equivalent_increase','BEGIN_CCE':'beginning_cash_equivalents',
    'END_CCE':'ending_cash_equivalents','RATE_CHANGE_EFFECT':'fx_effect_on_cash'})}
REPORT_ALIASES={
    'income':('RPT_F10_FINANCE_GINCOME','RPT_DMSK_FN_INCOME'),
    'balance':('RPT_F10_FINANCE_GBALANCE','RPT_DMSK_FN_BALANCE'),
    'cashflow':('RPT_F10_FINANCE_GCASHFLOW','RPT_DMSK_FN_CASHFLOW')}
STOCK_LIST_URL='https://www.cninfo.com.cn/new/data/szse_stock.json'
SHARE_METRICS={'shares','eps_basis_shares'}
EPS_METRICS={'eps','diluted_eps'}
def fact(s,metric,period,pub,value,unit,loc,scope='consolidated_ytd'):
    x=numeric(value);factor={'CNY':1e-9,'CNY/share':1,'shares':1e-9}[unit]
    return dict(symbol=s,metric=metric,period=day(period),published=day(pub),scope=scope,unit={'CNY':'CNY_bn','shares':'shares_bn','CNY/share':'CNY/share'}[unit],value=x*factor,raw_value=str(value),raw_unit=unit,locator=loc)
def parse(r):
    if r['provider']=='local_csv':
        from .localfacts import parse as csv_parse
        return csv_parse(r)
    if r['provider']=='tushare':
        from .tushare_adapter import parse as ts_parse
        return ts_parse(r)
    s=symbol_ok(r['symbol']);kind=r['kind'];j=json.loads(r['body']);rows=[]
    if kind in MAP:
        need(r['provider']=='eastmoney','provider mismatch');res=j.get('result') if isinstance(j,dict) else None;data=res.get('data') if isinstance(res,dict) else None;need(isinstance(data,list) and data,'empty financial response')
        # Version-aware balance mapping: archived legacy simplified-report raws (reportName in URL)
        # keep their original SHARE_CAPITAL -> share_capital_cny interpretation so fact IDs revalidate.
        legacy_balance=kind=='balance' and 'RPT_DMSK_FN_BALANCE' in str(r.get('url') or '')
        for i,a in enumerate(data):
            need(a.get('SECUCODE')==s,'financial response symbol mismatch');p=day(a['REPORT_DATE'][:10]);pub=day(a['NOTICE_DATE'][:10])
            for k,m in MAP[kind][1].items():
                if a.get(k) is None or a[k] in ('','-','--'):continue
                if k=='SHARE_CAPITAL' and legacy_balance:
                    m='share_capital_cny';unit='CNY'
                else:
                    unit='CNY/share' if m in EPS_METRICS else ('shares' if m in SHARE_METRICS else 'CNY')
                scope=('consolidated_balance' if kind=='balance'
                       else ('parent_ytd' if m in (*EPS_METRICS,'net_income_parent') else 'consolidated_ytd'))
                rows.append(fact(s,m,p,pub,a[k],unit,f'/result/data/{i}/{k}',scope))
    elif kind=='price' and r['provider']=='eastmoney':
        data=j.get('data') if isinstance(j,dict) else None;need(isinstance(data,dict),'invalid price response');need(str(data.get('code'))==s[:6],'price symbol mismatch');need(isinstance(data.get('klines'),list) and data['klines'],'empty price response')
        for i,line in enumerate(data['klines']):
            a=line.split(',');need(len(a)>=5,'bad kline');d=day(a[0]);o,c,h,l=map(numeric,a[1:5]);need(0<l<=min(o,c)<=max(o,c)<=h,'invalid OHLC');rows.append(fact(s,'close',d,d,c,'CNY/share',f'/data/klines/{i}/2','unadjusted_close'))
    elif kind=='price' and r['provider']=='tencent':
        need(j.get('code')==0,'tencent response error')
        key=('sh' if s.endswith('.SH') else 'sz')+s[:6];data=j.get('data');need(isinstance(data,dict) and key in data,'tencent price data missing symbol');block=data[key];need(isinstance(block,dict),'bad tencent price block');lines=block.get('day');need(isinstance(lines,list),'tencent unadjusted day klines missing')
        if not lines:raise ValueError('tencent returned no klines for requested range')
        window=re.search(r'param=[a-z]{2}\d{6},day,(\d{4}-\d{2}-\d{2}),(\d{4}-\d{2}-\d{2})',urllib.parse.unquote(str(r.get('url') or '')))
        for i,a in enumerate(lines):
            need(isinstance(a,list) and len(a)>=5,'bad tencent kline');d=day(a[0]);o,c,h,l=map(numeric,a[1:5]);need(0<l<=min(o,c)<=max(o,c)<=h,'invalid OHLC')
            if window:need(window.group(1)<=d<=window.group(2),'tencent kline date outside requested range')
            rows.append(fact(s,'close',d,d,c,'CNY/share',f'/data/{key}/day/{i}/2','unadjusted_close'))
    else:raise ValueError('unsupported fact parser')
    need(rows,'no mapped facts');return rows

def ingest(store,symbol,kind,url,body,origin='fixture',provider='eastmoney',cached=False):
    need(provider in ('eastmoney','tencent'),'unsupported provider');i=store.save(provider,kind,symbol_ok(symbol),url,body,origin);rows=parse(store.raw(i));store.add(i,rows);return {'raw_id':i,'facts':len(rows),'origin':origin,'provider':provider,'cached':cached}
def _find_cached_raw(store,provider,kind,symbol,url,origin='network'):
    row=store.db.execute('SELECT id FROM raw WHERE provider=? AND kind=? AND symbol=? AND url=? AND origin=? ORDER BY retrieved DESC, id LIMIT 1',(provider,kind,symbol,url,origin)).fetchone()
    if row is None:return None
    return store.raw(row[0])
def _request_recorded_url(url,params=None,post=False):
    data=urllib.parse.urlencode(params or {}).encode()
    if not data:return url
    return url+'?'+data.decode()
def _parseable(provider,kind):
    return provider in ('eastmoney','tencent') and (kind in MAP or kind=='price')
def _validate_cninfo(kind,body):
    j=json.loads(body);need(isinstance(j,dict),'invalid CNINFO JSON object')
    if kind in ('stock_list','market_universe'):
        need(isinstance(j.get('stockList'),list) and j['stockList'],'invalid CNINFO stock list response')
    elif kind=='filing_index':
        need(isinstance(j.get('announcements'),list),'invalid CNINFO filing index response')
    return j
def _validate_fetched(provider,kind,symbol,url,body):
    if provider=='cninfo':
        if kind in ('stock_list','market_universe','filing_index'):_validate_cninfo(kind,body)
        return
    if not _parseable(provider,kind):return
    rows=parse({'provider':provider,'kind':kind,'symbol':symbol,'body':body,'url':url,'origin':'network'})
    need(rows,'no mapped facts')
def fetch_stock_list(store,refresh=False,offline=False):
    need(not (refresh and offline),'refresh and offline are mutually exclusive')
    if not refresh:
        row=store.db.execute("SELECT id FROM raw WHERE provider='cninfo' AND kind IN ('stock_list','market_universe') AND url=? AND origin='network' ORDER BY retrieved DESC, id LIMIT 1",(STOCK_LIST_URL,)).fetchone()
        if row is not None:
            cached=store.raw(row[0])
            try:_validate_cninfo('stock_list',cached['body'])
            except Exception as exc:
                if offline:raise ValueError(f'offline mode: archived stock list response is invalid: {exc}') from None
                cached=None
            if cached is not None:return cached['url'],cached['body'],True,cached['id']
    if offline:raise ValueError('offline mode: no archived stock list response')
    url,body=fetch(STOCK_LIST_URL)
    _validate_cninfo('stock_list',body)
    rid=store.save('cninfo','stock_list','ALL',url,body,'network')
    return url,body,False,rid
def _fetch_archived(store,provider,kind,symbol,url,params=None,post=False,refresh=False,store_raw=True,validate_symbol=True,offline=False):
    need(not (refresh and offline),'refresh and offline are mutually exclusive')
    recorded=_request_recorded_url(url,params,post)
    cached=None
    if not refresh:
        cached=_find_cached_raw(store,provider,kind,symbol,recorded)
        if cached is not None:
            if _parseable(provider,kind) or (provider=='cninfo' and kind in ('stock_list','market_universe','filing_index')):
                try:_validate_fetched(provider,kind,symbol,cached['url'],cached['body'])
                except Exception as exc:
                    if offline:raise ValueError(f'offline mode: archived {kind} response is invalid: {exc}') from None
                    cached=None
            if cached is not None:return cached['url'],cached['body'],True,cached['id']
    if offline:
        raise ValueError(f'offline mode: no archived {kind} response for {symbol}')
    fetched_url,body=fetch(url,params,post=post)
    _validate_fetched(provider,kind,symbol,fetched_url,body)
    saved_symbol=symbol_ok(symbol) if validate_symbol else symbol
    rid=store.save(provider,kind,saved_symbol,fetched_url,body,'network') if store_raw else None
    return fetched_url,body,False,rid
def fetch_archived(store,provider,kind,symbol,url,params=None,post=False,refresh=False,store_raw=True,validate_symbol=True,offline=False):
    return _fetch_archived(store,provider,kind,symbol,url,params,post,refresh,store_raw,validate_symbol,offline)
def _ingest_archived(store,provider,kind,symbol,url,body,cached,raw_id):
    rid=raw_id if raw_id is not None else store.save(provider,kind,symbol_ok(symbol),url,body,'network')
    rows=parse(store.raw(rid));store.add(rid,rows)
    return {'raw_id':rid,'facts':len(rows),'origin':'network','provider':provider,'cached':cached}
def financials(store,symbol,kind,cutoff,start='2010-01-01',max_pages=10,refresh=False,offline=False):
    symbol_ok(symbol);day(cutoff);day(start);need(kind in MAP and start<=cutoff and 1<=max_pages<=30,'bad financial query');need(not (refresh and offline),'refresh and offline are mutually exclusive');out=[]
    url='https://datacenter-web.eastmoney.com/api/data/v1/get'
    filter_field='SECUCODE' if kind=='balance' else 'SECURITY_CODE';filter_value=symbol if kind=='balance' else symbol[:6]
    primary_report=MAP[kind][0];reports=REPORT_ALIASES[kind];legacy_reused=False;report_names=[]
    for page in range(1,max_pages+1):
        common={'columns':'ALL','filter':f'({filter_field}="{filter_value}")(REPORT_DATE>=\'{start}\')(REPORT_DATE<=\'{cutoff}\')',
                'pageNumber':page,'pageSize':50,'sortColumns':'REPORT_DATE','sortTypes':'-1','source':'WEB','client':'WEB'}
        chosen=None
        if not refresh:
            for rep in reports:
                params={'reportName':rep,**common}
                recorded=_request_recorded_url(url,params,post=False)
                cached=_find_cached_raw(store,'eastmoney',kind,symbol,recorded)
                if cached is None:continue
                try:_validate_fetched('eastmoney',kind,symbol,cached['url'],cached['body'])
                except Exception as exc:
                    if offline:raise ValueError(f'offline mode: archived {kind} response is invalid: {exc}') from None
                    continue
                chosen=(cached['url'],cached['body'],True,cached['id'],rep);break
        if offline and chosen is None:
            raise ValueError(f'offline mode: no archived {kind} response for {symbol}')
        if chosen is None:
            params={'reportName':primary_report,**common}
            fetched_url,body=fetch(url,params)
            _validate_fetched('eastmoney',kind,symbol,fetched_url,body)
            rid=store.save('eastmoney',kind,symbol,fetched_url,body,'network')
            chosen=(fetched_url,body,False,rid,primary_report)
        req_url,b,cached,rid,rep=chosen
        if rep!=primary_report:legacy_reused=True
        report_names.append(rep)
        out.append(_ingest_archived(store,'eastmoney',kind,symbol,req_url,b,cached,rid));j=json.loads(b);pages=int(j['result']['pages']);need(pages>=page,'bad pagination')
        if page>=pages:
            return {'snapshots':out,'complete_pages':True,'mapping_version':MAPPING_VERSION,
                    'served_from_archive':all(x['cached'] for x in out),'legacy_archive_reused':legacy_reused,
                    'report_names':sorted(set(report_names)),
                    'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),
                    'warning':'Vendor revision history may be incomplete; not point-in-time certified.'+((' Legacy simplified archive reused; newer P2 fields may remain UNKNOWN.' if legacy_reused else ''))}
        if not cached:time.sleep(.5)
    return {'snapshots':out,'complete_pages':False,'mapping_version':MAPPING_VERSION,
            'served_from_archive':all(x['cached'] for x in out),'legacy_archive_reused':legacy_reused,
            'report_names':sorted(set(report_names)),
            'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),
            'warning':'Page cap reached; do not claim complete history.'}
def prices(store,symbol,start,end,refresh=False,offline=False):
    symbol_ok(symbol);day(start);day(end);need(start<=end,'invalid range');need(not (refresh and offline),'refresh and offline are mutually exclusive');out=[];a=date.fromisoformat(start);z=date.fromisoformat(end);need((z-a).days<=7305,'range too long')
    sources=set();fallback_errors=[];code=('sh' if symbol.endswith('.SH') else 'sz')+symbol[:6]
    while a<=z:
        b=min(z,a+timedelta(days=179));provider=None;url=None;raw=None;cached=False;rid=None;r=None
        try:
            ep={'secid':('1.' if symbol.endswith('.SH') else '0.')+symbol[:6],'fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56,f57','klt':101,'fqt':0,'beg':a.strftime('%Y%m%d'),'end':b.strftime('%Y%m%d'),'lmt':200,'ut':'fa5fd1943c7b386f172d6893dbfba10b'}
            url,raw,cached,rid=_fetch_archived(store,'eastmoney','price',symbol,'https://push2his.eastmoney.com/api/qt/stock/kline/get',ep,refresh=refresh,offline=offline)
            r=_ingest_archived(store,'eastmoney','price',symbol,url,raw,cached,rid);provider='eastmoney'
        except ArchiveIntegrityError:
            raise
        except Exception as exc:
            fallback_errors.append({'start':a.isoformat(),'end':b.isoformat(),'eastmoney_error':str(exc)})
            try:
                tp={'param':f'{code},day,{a.isoformat()},{b.isoformat()},640,bfq'}
                url,raw,cached,rid=_fetch_archived(store,'tencent','price',symbol,'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',tp,refresh=refresh,offline=offline)
                r=_ingest_archived(store,'tencent','price',symbol,url,raw,cached,rid);provider='tencent'
            except ArchiveIntegrityError:
                raise
            except Exception as exc2:
                raise ValueError(f'price fetch failed for {symbol} {a.isoformat()}..{b.isoformat()}: eastmoney: {exc}; tencent fallback: {exc2}') from None
        out.append(r);sources.add(provider);a=b+timedelta(days=1);
        if not cached:time.sleep(.3)
    result={'snapshots':out,'adjustment':'none','warning':'Coverage/suspension gaps require review; not total returns.','sources':sorted(sources),'primary_source':'eastmoney','fallback_used':'tencent' in sources,'served_from_archive':all(x['cached'] for x in out),'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network')}
    if fallback_errors:result['fallback_errors']=fallback_errors
    return result
def filings(store,symbol,start,end,max_pages=5,refresh=False,offline=False):
    symbol_ok(symbol);day(start);day(end);need(start<=end and 1<=max_pages<=30,'invalid filing query');need(not (refresh and offline),'refresh and offline are mutually exclusive')
    cached_flags=[]
    u,b,cached,_=fetch_stock_list(store,refresh=refresh,offline=offline);cached_flags.append(cached);matches=[x for x in json.loads(b)['stockList'] if str(x['code'])==symbol[:6]];need(len(matches)==1,'ambiguous orgId');org=matches[0]['orgId'];need(re.fullmatch(r'[A-Za-z0-9_-]+',org),'invalid orgId');out=[]
    for page in range(1,max_pages+1):
        params={'stock':symbol[:6]+','+org,'tabName':'fulltext','pageSize':30,'pageNum':page,'column':'sse' if symbol.endswith('.SH') else 'szse','seDate':start+'~'+end}
        url,body,cached,rid=_fetch_archived(store,'cninfo','filing_index',symbol,'https://www.cninfo.com.cn/new/hisAnnouncement/query',params,post=True,refresh=refresh,offline=offline);cached_flags.append(cached);j=json.loads(body)
        for a in j['announcements']:
            need(str(a['secCode'])==symbol[:6],'announcement symbol mismatch');d=datetime.fromtimestamp(int(a['announcementTime'])/1000,timezone(timedelta(hours=8))).date().isoformat();need(start<=d<=end,'announcement outside window');url=urllib.parse.urljoin('https://static.cninfo.com.cn/',a['adjunctUrl']);need(urllib.parse.urlsplit(url).netloc=='static.cninfo.com.cn' and url.startswith('https://'),'unexpected PDF host');row=dict(id=str(a['announcementId']),raw_id=rid,symbol=symbol,published=d,title=html.unescape(re.sub('<[^>]+>','',a['announcementTitle'])),url=url)
            with store.db:store.db.execute('INSERT OR IGNORE INTO filings VALUES(?,?,?,?,?,?)',tuple(row[k] for k in ('id','raw_id','symbol','published','title','url')))
            out.append(row)
        if j.get('hasMore') is False or page>=int(j.get('totalpages') or max_pages+1):return {'filings':out,'complete_pages':True,'served_from_archive':all(cached_flags),'stock_list_cached':cached_flags[0],'filing_index_cached':cached_flags[1:],'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network')}
        if not cached:time.sleep(.5)
    return {'filings':out,'complete_pages':False,'served_from_archive':all(cached_flags),'stock_list_cached':cached_flags[0],'filing_index_cached':cached_flags[1:],'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network')}
def download_filing(store,filing_id,refresh=False,offline=False):
    need(not (refresh and offline),'refresh and offline are mutually exclusive')
    r=store.db.execute('SELECT * FROM filings WHERE id=?',(filing_id,)).fetchone();need(r is not None,'unknown filing ID');store.raw(r['raw_id'])
    if not refresh:
        cached=_find_cached_raw(store,'cninfo','pdf',r['symbol'],r['url'])
        if cached is not None:
            if cached['body'].startswith(b'%PDF-'):
                return {'raw_id':cached['id'],'bytes':len(cached['body']),'published':r['published'],'filing_id':filing_id,'cached':True,'data_mode':'offline' if offline else 'cache_or_network'}
            if offline:raise ValueError('offline mode: archived PDF has invalid magic bytes')
    if offline:raise ValueError('offline mode: no archived PDF for filing ' + str(filing_id))
    u,b=fetch(r['url']);need(b.startswith(b'%PDF-'),'not a PDF');i=store.save('cninfo','pdf',r['symbol'],u,b,'network');return {'raw_id':i,'bytes':len(b),'published':r['published'],'filing_id':filing_id,'cached':False,'data_mode':'refresh' if refresh else 'cache_or_network'}
def extract_pdf(store,raw_id):
    import io
    from pypdf import PdfReader
    r=store.raw(raw_id);need(r['kind']=='pdf','not a filing PDF');pages=[p.extract_text() or '' for p in PdfReader(io.BytesIO(r['body'])).pages];return {'raw_id':raw_id,'pages':[{'page':i+1,'text':p} for i,p in enumerate(pages)],'warning':'Text extraction only; table alignment and unit interpretation are not certified.'}

def profile(store,symbol,refresh=False,offline=False):
    symbol_ok(symbol);url,body,cached,rid=fetch_stock_list(store,refresh=refresh,offline=offline);matches=[x for x in json.loads(body)['stockList'] if str(x['code'])==symbol[:6]];need(len(matches)==1,'company not found/ambiguous');return {'symbol':symbol,'profile':matches[0],'raw_id':rid,'cached':cached,'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),'warning':'Current profile, not historic universe membership.'}
