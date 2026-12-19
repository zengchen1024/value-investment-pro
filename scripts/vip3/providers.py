"""Fixed-host, read-only adapters; no keys required for EM/CNINFO. Endpoint contracts are provisional."""
import json,re,time,urllib.request,urllib.parse,urllib.error,html
from datetime import datetime,timezone,timedelta,date
from .store import need,day,numeric
HOSTS={'www.cninfo.com.cn','static.cninfo.com.cn','datacenter-web.eastmoney.com','push2his.eastmoney.com'}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): raise ValueError('redirect rejected; verify source manually')
def fetch(url,params=None,post=False,limit=50_000_000):
    u=urllib.parse.urlsplit(url);need(u.scheme=='https' and u.netloc in HOSTS,'host not allowed')
    data=urllib.parse.urlencode(params or {}).encode();target=url if post or not data else url+'?'+data.decode()
    req=urllib.request.Request(target,data=data if post else None,headers={'User-Agent':'ValueInvestingPro/3.0 research','Referer':'https://www.cninfo.com.cn/' if 'cninfo' in u.netloc else 'https://data.eastmoney.com/','Accept':'application/json,application/pdf,*/*'})
    opener=urllib.request.build_opener(NoRedirect())
    for i in range(2):
        try:
            with opener.open(req,timeout=20) as r: body=r.read(limit+1)
            need(len(body)<=limit,'response too large');return (url+'?'+data.decode() if post and data else target),body
        except (urllib.error.URLError,TimeoutError) as e:
            if i:raise
            time.sleep(1)
def symbol_ok(s):
    need(isinstance(s,str) and re.fullmatch(r'(?:6\d{5}\.SH|[03]\d{5}\.SZ)',s),'only SH/SZ A shares supported');return s
# Source fields use CNY yuan, disclosed consolidated cumulative report values, never infer from magnitude.
MAP={
'income':('RPT_DMSK_FN_INCOME',{'TOTAL_OPERATE_INCOME':'revenue','OPERATE_COST':'cost','PARENT_NETPROFIT':'net_income_parent','BASIC_EPS':'eps'}),
'balance':('RPT_DMSK_FN_BALANCE',{'TOTAL_ASSETS':'assets','TOTAL_LIABILITIES':'liabilities','TOTAL_EQUITY':'equity','MONETARYFUNDS':'cash','INVENTORY':'inventory','ACCOUNTS_RECE':'receivables','ACCOUNTS_PAYABLE':'payables','SHARE_CAPITAL':'share_capital_cny','MINORITY_EQUITY':'minority_equity'}),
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
        need(r['provider']=='eastmoney','provider mismatch');data=j['result']['data'];need(isinstance(data,list) and data,'empty financial response')
        for i,a in enumerate(data):
            need(a.get('SECUCODE')==s,'financial response symbol mismatch');p=day(a['REPORT_DATE'][:10]);pub=day(a['NOTICE_DATE'][:10]);
            for k,m in MAP[kind][1].items():
                if a.get(k) is None or a[k] in ('','-','--'):continue
                rows.append(fact(s,m,p,pub,a[k],'CNY/share' if m=='eps' else 'CNY',f'/result/data/{i}/{k}', 'consolidated_balance' if kind=='balance' else ('parent_ytd' if m in ('eps','net_income_parent') else 'consolidated_ytd')))
    elif kind=='price':
        need(r['provider']=='eastmoney','provider mismatch');data=j['data'];need(data['code']==s[:6],'price symbol mismatch');
        for i,line in enumerate(data['klines']):
            a=line.split(',');need(len(a)>=5,'bad kline');d=day(a[0]);o,c,h,l=map(numeric,a[1:5]);need(0<l<=min(o,c)<=max(o,c)<=h,'invalid OHLC');rows.append(fact(s,'close',d,d,c,'CNY/share',f'/data/klines/{i}/2','unadjusted_close'))
    else:raise ValueError('unsupported fact parser')
    need(rows,'no mapped facts');return rows

def ingest(store,symbol,kind,url,body,origin='fixture'):
    i=store.save('eastmoney',kind,symbol_ok(symbol),url,body,origin);rows=parse(store.raw(i));store.add(i,rows);return {'raw_id':i,'facts':len(rows),'origin':origin}
def financials(store,symbol,kind,cutoff,start='2010-01-01',max_pages=10):
    symbol_ok(symbol);day(cutoff);day(start);need(kind in MAP and start<=cutoff and 1<=max_pages<=30,'bad financial query');out=[]
    for page in range(1,max_pages+1):
        url,b=fetch('https://datacenter-web.eastmoney.com/api/data/v1/get',{'reportName':MAP[kind][0],'columns':'ALL','filter':f'(SECURITY_CODE="{symbol[:6]}")(REPORT_DATE>=\'{start}\')(REPORT_DATE<=\'{cutoff}\')','pageNumber':page,'pageSize':50,'sortColumns':'REPORT_DATE','sortTypes':'-1','source':'WEB','client':'WEB'})
        out.append(ingest(store,symbol,kind,url,b,'network'));j=json.loads(b);pages=int(j['result']['pages']);need(pages>=page,'bad pagination');
        if page>=pages:return {'snapshots':out,'complete_pages':True,'warning':'Vendor revision history may be incomplete; not point-in-time certified.'}
        time.sleep(.5)
    return {'snapshots':out,'complete_pages':False,'warning':'Page cap reached; do not claim complete history.'}
def prices(store,symbol,start,end):
    symbol_ok(symbol);day(start);day(end);need(start<=end,'invalid range');out=[];a=date.fromisoformat(start);z=date.fromisoformat(end);need((z-a).days<=7305,'range too long')
    while a<=z:
        b=min(z,a+timedelta(days=179));url,raw=fetch('https://push2his.eastmoney.com/api/qt/stock/kline/get',{'secid':('1.' if symbol.endswith('.SH') else '0.')+symbol[:6],'fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56,f57','klt':101,'fqt':0,'beg':a.strftime('%Y%m%d'),'end':b.strftime('%Y%m%d'),'lmt':200,'ut':'fa5fd1943c7b386f172d6893dbfba10b'});out.append(ingest(store,symbol,'price',url,raw,'network'));a=b+timedelta(days=1);time.sleep(.3)
    return {'snapshots':out,'adjustment':'none','warning':'Coverage/suspension gaps require review; not total returns.'}
def filings(store,symbol,start,end,max_pages=5):
    symbol_ok(symbol);day(start);day(end);need(start<=end and 1<=max_pages<=30,'invalid filing query')
    u,b=fetch('https://www.cninfo.com.cn/new/data/szse_stock.json');i=store.save('cninfo','stock_list',symbol,u,b,'network');matches=[x for x in json.loads(b)['stockList'] if str(x['code'])==symbol[:6]];need(len(matches)==1,'ambiguous orgId');org=matches[0]['orgId'];need(re.fullmatch(r'[A-Za-z0-9_-]+',org),'invalid orgId');out=[]
    for page in range(1,max_pages+1):
        url,body=fetch('https://www.cninfo.com.cn/new/hisAnnouncement/query',{'stock':symbol[:6]+','+org,'tabName':'fulltext','pageSize':30,'pageNum':page,'column':'sse' if symbol.endswith('.SH') else 'szse','seDate':start+'~'+end},post=True);rid=store.save('cninfo','filing_index',symbol,url,body,'network');j=json.loads(body)
        for a in j['announcements']:
            need(str(a['secCode'])==symbol[:6],'announcement symbol mismatch');d=datetime.fromtimestamp(int(a['announcementTime'])/1000,timezone(timedelta(hours=8))).date().isoformat();need(start<=d<=end,'announcement outside window');url=urllib.parse.urljoin('https://static.cninfo.com.cn/',a['adjunctUrl']);need(urllib.parse.urlsplit(url).netloc=='static.cninfo.com.cn' and url.startswith('https://'),'unexpected PDF host');row=dict(id=str(a['announcementId']),raw_id=rid,symbol=symbol,published=d,title=html.unescape(re.sub('<[^>]+>','',a['announcementTitle'])),url=url)
            with store.db:store.db.execute('INSERT OR IGNORE INTO filings VALUES(?,?,?,?,?,?)',tuple(row[k] for k in ('id','raw_id','symbol','published','title','url')))
            out.append(row)
        if j.get('hasMore') is False or page>=int(j.get('totalpages') or max_pages+1):return {'filings':out,'complete_pages':True}
        time.sleep(.5)
    return {'filings':out,'complete_pages':False}
def download_filing(store,filing_id):
    r=store.db.execute('SELECT * FROM filings WHERE id=?',(filing_id,)).fetchone();need(r is not None,'unknown filing ID');store.raw(r['raw_id']);u,b=fetch(r['url']);need(b.startswith(b'%PDF-'),'not a PDF');i=store.save('cninfo','pdf',r['symbol'],u,b,'network');return {'raw_id':i,'bytes':len(b),'published':r['published'],'filing_id':filing_id}
def extract_pdf(store,raw_id):
    import io
    from pypdf import PdfReader
    r=store.raw(raw_id);need(r['kind']=='pdf','not a filing PDF');pages=[p.extract_text() or '' for p in PdfReader(io.BytesIO(r['body'])).pages];return {'raw_id':raw_id,'pages':[{'page':i+1,'text':p} for i,p in enumerate(pages)],'warning':'Text extraction only; table alignment and unit interpretation are not certified.'}

def profile(store,symbol):
    symbol_ok(symbol);url,body=fetch('https://www.cninfo.com.cn/new/data/szse_stock.json');rid=store.save('cninfo','stock_list',symbol,url,body,'network');matches=[x for x in json.loads(body)['stockList'] if str(x['code'])==symbol[:6]];need(len(matches)==1,'company not found/ambiguous');return {'symbol':symbol,'profile':matches[0],'raw_id':rid,'warning':'Current profile, not historic universe membership.'}
