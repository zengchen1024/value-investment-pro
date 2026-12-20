"""Fixed-host, read-only adapters; no keys required for EM/CNINFO. Endpoint contracts are provisional."""
import http.client,json,re,time,urllib.request,urllib.parse,urllib.error,html
from datetime import datetime,timezone,timedelta,date
from .store import need,day,numeric,ArchiveIntegrityError
MAPPING_VERSION='eastmoney-map-2'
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
'income':('RPT_DMSK_FN_INCOME',{'TOTAL_OPERATE_INCOME':'revenue','OPERATE_COST':'cost','PARENT_NETPROFIT':'net_income_parent','BASIC_EPS':'eps'}),
'balance':('RPT_F10_FINANCE_GBALANCE',{'TOTAL_ASSETS':'assets','TOTAL_LIABILITIES':'liabilities','TOTAL_EQUITY':'equity','MONETARYFUNDS':'cash','INVENTORY':'inventory','ACCOUNTS_RECE':'receivables','ACCOUNTS_PAYABLE':'payables','SHARE_CAPITAL':'shares','MINORITY_EQUITY':'minority_equity'}),
'cashflow':('RPT_DMSK_FN_CASHFLOW',{'NETCASH_OPERATE':'ocf','CONSTRUCT_LONG_ASSET':'capex'})}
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
                    unit='CNY/share' if m=='eps' else ('shares' if m=='shares' else 'CNY')
                rows.append(fact(s,m,p,pub,a[k],unit,f'/result/data/{i}/{k}', 'consolidated_balance' if kind=='balance' else ('parent_ytd' if m in ('eps','net_income_parent') else 'consolidated_ytd')))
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
def _validate_fetched(provider,kind,symbol,url,body):
    if not _parseable(provider,kind):return
    rows=parse({'provider':provider,'kind':kind,'symbol':symbol,'body':body,'url':url,'origin':'network'})
    need(rows,'no mapped facts')
def _fetch_archived(store,provider,kind,symbol,url,params=None,post=False,refresh=False,store_raw=True,validate_symbol=True):
    recorded=_request_recorded_url(url,params,post)
    if not refresh:
        cached=_find_cached_raw(store,provider,kind,symbol,recorded)
        if cached is not None:
            if _parseable(provider,kind):
                try:_validate_fetched(provider,kind,symbol,cached['url'],cached['body'])
                except Exception:cached=None
            if cached is not None:return cached['url'],cached['body'],True,cached['id']
    fetched_url,body=fetch(url,params,post=post)
    _validate_fetched(provider,kind,symbol,fetched_url,body)
    saved_symbol=symbol_ok(symbol) if validate_symbol else symbol
    rid=store.save(provider,kind,saved_symbol,fetched_url,body,'network') if store_raw else None
    return fetched_url,body,False,rid
def fetch_archived(store,provider,kind,symbol,url,params=None,post=False,refresh=False,store_raw=True,validate_symbol=True):
    return _fetch_archived(store,provider,kind,symbol,url,params,post,refresh,store_raw,validate_symbol)
def _ingest_archived(store,provider,kind,symbol,url,body,cached,raw_id):
    rid=raw_id if raw_id is not None else store.save(provider,kind,symbol_ok(symbol),url,body,'network')
    rows=parse(store.raw(rid));store.add(rid,rows)
    return {'raw_id':rid,'facts':len(rows),'origin':'network','provider':provider,'cached':cached}
def financials(store,symbol,kind,cutoff,start='2010-01-01',max_pages=10,refresh=False):
    symbol_ok(symbol);day(cutoff);day(start);need(kind in MAP and start<=cutoff and 1<=max_pages<=30,'bad financial query');out=[]
    filter_field='SECUCODE' if kind=='balance' else 'SECURITY_CODE';filter_value=symbol if kind=='balance' else symbol[:6]
    for page in range(1,max_pages+1):
        params={'reportName':MAP[kind][0],'columns':'ALL','filter':f'({filter_field}="{filter_value}")(REPORT_DATE>=\'{start}\')(REPORT_DATE<=\'{cutoff}\')','pageNumber':page,'pageSize':50,'sortColumns':'REPORT_DATE','sortTypes':'-1','source':'WEB','client':'WEB'}
        url,b,cached,rid=_fetch_archived(store,'eastmoney',kind,symbol,'https://datacenter-web.eastmoney.com/api/data/v1/get',params,refresh=refresh)
        out.append(_ingest_archived(store,'eastmoney',kind,symbol,url,b,cached,rid));j=json.loads(b);pages=int(j['result']['pages']);need(pages>=page,'bad pagination')
        if page>=pages:return {'snapshots':out,'complete_pages':True,'mapping_version':MAPPING_VERSION,'served_from_archive':all(x['cached'] for x in out),'warning':'Vendor revision history may be incomplete; not point-in-time certified.'}
        time.sleep(.5)
    return {'snapshots':out,'complete_pages':False,'mapping_version':MAPPING_VERSION,'served_from_archive':all(x['cached'] for x in out),'warning':'Page cap reached; do not claim complete history.'}
def prices(store,symbol,start,end,refresh=False):
    symbol_ok(symbol);day(start);day(end);need(start<=end,'invalid range');out=[];a=date.fromisoformat(start);z=date.fromisoformat(end);need((z-a).days<=7305,'range too long')
    sources=set();fallback_errors=[];code=('sh' if symbol.endswith('.SH') else 'sz')+symbol[:6]
    while a<=z:
        b=min(z,a+timedelta(days=179));provider=None;url=None;raw=None;cached=False;rid=None;r=None
        try:
            ep={'secid':('1.' if symbol.endswith('.SH') else '0.')+symbol[:6],'fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56,f57','klt':101,'fqt':0,'beg':a.strftime('%Y%m%d'),'end':b.strftime('%Y%m%d'),'lmt':200,'ut':'fa5fd1943c7b386f172d6893dbfba10b'}
            url,raw,cached,rid=_fetch_archived(store,'eastmoney','price',symbol,'https://push2his.eastmoney.com/api/qt/stock/kline/get',ep,refresh=refresh)
            r=_ingest_archived(store,'eastmoney','price',symbol,url,raw,cached,rid);provider='eastmoney'
        except ArchiveIntegrityError:
            raise
        except Exception as exc:
            fallback_errors.append({'start':a.isoformat(),'end':b.isoformat(),'eastmoney_error':str(exc)})
            try:
                tp={'param':f'{code},day,{a.isoformat()},{b.isoformat()},640,bfq'}
                url,raw,cached,rid=_fetch_archived(store,'tencent','price',symbol,'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',tp,refresh=refresh)
                r=_ingest_archived(store,'tencent','price',symbol,url,raw,cached,rid);provider='tencent'
            except ArchiveIntegrityError:
                raise
            except Exception as exc2:
                raise ValueError(f'price fetch failed for {symbol} {a.isoformat()}..{b.isoformat()}: eastmoney: {exc}; tencent fallback: {exc2}') from None
        out.append(r);sources.add(provider);a=b+timedelta(days=1);time.sleep(.3)
    result={'snapshots':out,'adjustment':'none','warning':'Coverage/suspension gaps require review; not total returns.','sources':sorted(sources),'primary_source':'eastmoney','fallback_used':'tencent' in sources,'served_from_archive':all(x['cached'] for x in out)}
    if fallback_errors:result['fallback_errors']=fallback_errors
    return result
def filings(store,symbol,start,end,max_pages=5,refresh=False):
    symbol_ok(symbol);day(start);day(end);need(start<=end and 1<=max_pages<=30,'invalid filing query')
    cached_flags=[]
    u,b,cached,_=_fetch_archived(store,'cninfo','stock_list',symbol,'https://www.cninfo.com.cn/new/data/szse_stock.json',refresh=refresh);cached_flags.append(cached);matches=[x for x in json.loads(b)['stockList'] if str(x['code'])==symbol[:6]];need(len(matches)==1,'ambiguous orgId');org=matches[0]['orgId'];need(re.fullmatch(r'[A-Za-z0-9_-]+',org),'invalid orgId');out=[]
    for page in range(1,max_pages+1):
        params={'stock':symbol[:6]+','+org,'tabName':'fulltext','pageSize':30,'pageNum':page,'column':'sse' if symbol.endswith('.SH') else 'szse','seDate':start+'~'+end}
        url,body,cached,rid=_fetch_archived(store,'cninfo','filing_index',symbol,'https://www.cninfo.com.cn/new/hisAnnouncement/query',params,post=True,refresh=refresh);cached_flags.append(cached);j=json.loads(body)
        for a in j['announcements']:
            need(str(a['secCode'])==symbol[:6],'announcement symbol mismatch');d=datetime.fromtimestamp(int(a['announcementTime'])/1000,timezone(timedelta(hours=8))).date().isoformat();need(start<=d<=end,'announcement outside window');url=urllib.parse.urljoin('https://static.cninfo.com.cn/',a['adjunctUrl']);need(urllib.parse.urlsplit(url).netloc=='static.cninfo.com.cn' and url.startswith('https://'),'unexpected PDF host');row=dict(id=str(a['announcementId']),raw_id=rid,symbol=symbol,published=d,title=html.unescape(re.sub('<[^>]+>','',a['announcementTitle'])),url=url)
            with store.db:store.db.execute('INSERT OR IGNORE INTO filings VALUES(?,?,?,?,?,?)',tuple(row[k] for k in ('id','raw_id','symbol','published','title','url')))
            out.append(row)
        if j.get('hasMore') is False or page>=int(j.get('totalpages') or max_pages+1):return {'filings':out,'complete_pages':True,'served_from_archive':all(cached_flags),'stock_list_cached':cached_flags[0],'filing_index_cached':cached_flags[1:]}
        time.sleep(.5)
    return {'filings':out,'complete_pages':False,'served_from_archive':all(cached_flags),'stock_list_cached':cached_flags[0],'filing_index_cached':cached_flags[1:]}
def download_filing(store,filing_id,refresh=False):
    r=store.db.execute('SELECT * FROM filings WHERE id=?',(filing_id,)).fetchone();need(r is not None,'unknown filing ID');store.raw(r['raw_id'])
    if not refresh:
        cached=_find_cached_raw(store,'cninfo','pdf',r['symbol'],r['url'])
        if cached is not None and cached['body'].startswith(b'%PDF-'):
            return {'raw_id':cached['id'],'bytes':len(cached['body']),'published':r['published'],'filing_id':filing_id,'cached':True}
    u,b=fetch(r['url']);need(b.startswith(b'%PDF-'),'not a PDF');i=store.save('cninfo','pdf',r['symbol'],u,b,'network');return {'raw_id':i,'bytes':len(b),'published':r['published'],'filing_id':filing_id,'cached':False}
def extract_pdf(store,raw_id):
    import io
    from pypdf import PdfReader
    r=store.raw(raw_id);need(r['kind']=='pdf','not a filing PDF');pages=[p.extract_text() or '' for p in PdfReader(io.BytesIO(r['body'])).pages];return {'raw_id':raw_id,'pages':[{'page':i+1,'text':p} for i,p in enumerate(pages)],'warning':'Text extraction only; table alignment and unit interpretation are not certified.'}

def profile(store,symbol,refresh=False):
    symbol_ok(symbol);url,body,cached,rid=_fetch_archived(store,'cninfo','stock_list',symbol,'https://www.cninfo.com.cn/new/data/szse_stock.json',refresh=refresh);matches=[x for x in json.loads(body)['stockList'] if str(x['code'])==symbol[:6]];need(len(matches)==1,'company not found/ambiguous');return {'symbol':symbol,'profile':matches[0],'raw_id':rid,'cached':cached,'warning':'Current profile, not historic universe membership.'}
