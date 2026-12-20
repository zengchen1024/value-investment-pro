"""Optional authenticated HTTPS Tushare provider. Token is read from environment only."""
import json,urllib.request,urllib.error
from datetime import date,timedelta
from .store import need,day,canonical,numeric
from ..config import resolve_tushare_token
from .providers import NoRedirect,symbol_ok,_find_cached_raw
MAP={
'income':('income',{'total_revenue':('revenue','CNY'),'oper_cost':('cost','CNY'),'n_income_attr_p':('net_income_parent','CNY'),'basic_eps':('eps','CNY/share')}),
'balance':('balancesheet',{'total_assets':('assets','CNY'),'total_liab':('liabilities','CNY'),'total_hldr_eqy_inc_min_int':('equity','CNY'),'total_share':('shares','shares'),'money_cap':('cash','CNY'),'minority_int':('minority_equity','CNY'),'inventories':('inventory','CNY'),'accounts_receiv':('receivables','CNY')}),
'cashflow':('cashflow',{'n_cashflow_act':('ocf','CNY'),'c_pay_acq_const_fiolta':('capex','CNY')}),
'daily_basic':('daily_basic',{'close':('close','CNY/share'),'pe_ttm':('pe_ttm','ratio'),'pb':('pb','ratio'),'total_share':('daily_total_shares','shares_10000'),'total_mv':('market_cap','CNY_10000')})}
def iso(s):need(isinstance(s,str) and len(s)==8 and s.isdigit(),'invalid Tushare date');return day(s[:4]+'-'+s[4:6]+'-'+s[6:])
def parse(r):
    s=symbol_ok(r['symbol']);kind=r['kind'];need(kind in MAP,'unsupported Tushare kind');j=json.loads(r['body']);need(j['code']==0,'Tushare returned error');fields=j['data']['fields'];items=j['data']['items'];need(len(fields)==len(set(fields)) and isinstance(items,list) and items,'empty/invalid Tushare response');out=[]
    factors={'CNY':(1e-9,'CNY_bn'),'shares':(1e-9,'shares_bn'),'CNY/share':(1,'CNY/share'),'ratio':(1,'ratio'),'shares_10000':(1e-5,'shares_bn'),'CNY_10000':(1e-5,'CNY_bn')}
    for i,item in enumerate(items):
        need(len(item)==len(fields),'Tushare row length mismatch');x=dict(zip(fields,item));need(x['ts_code']==s,'Tushare symbol mismatch')
        if kind=='daily_basic':p=pub=iso(x['trade_date'])
        else:
            # Use only consolidated, cumulative actual statements; never treat quarterly-only/parent data as consolidated.
            need(str(x['report_type'])=='1','non-consolidated/adjusted statement type');need(str(x['comp_type'])=='1','financial company unsupported');p=iso(x['end_date']);pub=iso(x['f_ann_date'] or x['ann_date']);
        for k,(m,u) in MAP[kind][1].items():
            if x.get(k) is None or x[k]=='':continue
            n,unit=factors[u];v=numeric(x[k])*n;scope=('unadjusted_close' if m=='close' else 'vendor_daily_valuation') if kind=='daily_basic' else ('consolidated_balance' if kind=='balance' else ('parent_ytd' if m in ('net_income_parent','eps') else 'consolidated_ytd'))
            out.append(dict(symbol=s,metric=m,period=p,published=pub,scope=scope,unit=unit,value=v,raw_value=str(x[k]),raw_unit=u,locator=f'/data/items/{i}/{fields.index(k)}'))
    need(out,'no mapped Tushare facts');return out

def _recorded_url(api,symbol,start,end):
    return 'https://api.tushare.pro/'+api+'?symbol='+symbol+'&start='+start+'&end='+end

def request(kind,symbol,start,end):
    token=resolve_tushare_token();need(token,'TUSHARE_TOKEN not set; optional service unavailable');need(kind in MAP,'invalid Tushare endpoint');api,m=MAP[kind];params={'ts_code':symbol,'start_date':start.replace('-',''),'end_date':end.replace('-','')};keys=['ts_code','trade_date'] if kind=='daily_basic' else ['ts_code','ann_date','f_ann_date','end_date','report_type','comp_type'];
    if kind!='daily_basic':params.update(report_type='1',comp_type='1')
    fields=','.join(keys+list(m));url='https://api.tushare.pro';req=urllib.request.Request(url,data=canonical({'api_name':api,'token':token,'params':params,'fields':fields}),headers={'Content-Type':'application/json','User-Agent':'ValueInvestingPro/3.0'},method='POST')
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=30) as r:body=r.read(50_000_001)
    except (urllib.error.URLError,TimeoutError):raise ValueError('Tushare transport failed (token not logged)') from None
    need(len(body)<=50_000_000,'Tushare response too large');j=json.loads(body);need(j.get('code')==0,'Tushare permission/API error; consult provider locally');need(token.encode() not in body,'response contains credential; refused archive');return _recorded_url(api,symbol,start,end),body

def collect(store,symbol,kind,start,end,refresh=False,offline=False):
    symbol_ok(symbol);day(start);day(end);need(kind in MAP and start<=end,'invalid optional provider query');need(not (refresh and offline),'refresh and offline are mutually exclusive')
    a=date.fromisoformat(start);z=date.fromisoformat(end);need((z-a).days<=7305,'range too long');out=[];api=MAP[kind][0]
    while a<=z:
        b=min(z,a+timedelta(days=365));chunk_url=_recorded_url(api,symbol,str(a),str(b));cached=None;rows=None
        if not refresh:
            cached=_find_cached_raw(store,'tushare',kind,symbol,chunk_url)
            if cached is not None:
                try:rows=parse(cached)
                except Exception as exc:
                    if offline:raise ValueError(f'offline mode: archived tushare response is invalid: {exc}') from None
                    cached=None;rows=None
                if cached is not None:
                    i=cached['id'];store.add(i,rows);out.append({'raw_id':i,'facts':len(rows),'cached':True});a=b+timedelta(days=1);continue
        if offline:raise ValueError('offline mode: no archived tushare response for '+symbol+' '+start+'..'+end)
        url,body=request(kind,symbol,str(a),str(b))
        probe={'provider':'tushare','kind':kind,'symbol':symbol,'url':url,'body':body,'origin':'network'}
        rows=parse(probe)  # validate before archiving
        i=store.save('tushare',kind,symbol,url,body,'network');store.add(i,rows);out.append({'raw_id':i,'facts':len(rows),'cached':False});a=b+timedelta(days=1)
    return {'snapshots':out,'served_from_archive':all(x['cached'] for x in out),
            'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),
            'warning':'Optional token/permissions required; no point-in-time vintage certification.'}
