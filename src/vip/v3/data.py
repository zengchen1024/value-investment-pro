"""Reparse archived bytes, detect conflicting revisions and compute dated diagnostics."""
from collections import defaultdict
from .store import need,sha,canonical,day,numeric
from .providers import parse,symbol_ok
from ..engine import close

def revalidate(store,rows):
    parsed={}
    for f in rows:
        rid=f['raw_id']
        if rid not in parsed:
            raw=store.raw(rid);parsed[rid]={sha(canonical([rid,x])):x for x in parse(raw)}
        x=parsed[rid].get(f['id']);need(x is not None,'fact not derived from raw bytes')
        for k in ('symbol','metric','period','published','scope','unit','raw_unit','locator','raw_value'):
            need(str(x[k])==str(f[k]),'fact metadata mismatch: '+k)
        need(close(x['value'],f['value'],1e-10),'fact numeric mismatch')
    return len(rows)

def snapshot(store,symbol,cutoff):
    symbol_ok(symbol);rows=store.facts(symbol,cutoff);revalidate(store,rows);groups=defaultdict(list)
    for r in rows:groups[(r['metric'],r['period'],r['scope'],r['unit'])].append(r)
    chosen=[];conflicts=[]
    for key,rs in groups.items():
        # Retain all revisions, use most recent disclosed date, refuse same-date conflicts.
        newest=max(r['published'] for r in rs);latest=[r for r in rs if r['published']==newest]
        provider_latest=[]
        for provider in {r['provider'] for r in rs}:
            prs=[r for r in rs if r['provider']==provider];pd=max(r['published'] for r in prs);provider_latest.extend(r for r in prs if r['published']==pd)
        if len({r['provider'] for r in provider_latest})>1 and any(not close(r['value'],provider_latest[0]['value'],.0005) for r in provider_latest):
            conflicts.append({'key':key,'ids':[r['id'] for r in provider_latest],'reason':'cross-provider mismatch; may be revision or scope difference'});continue
        if any(not close(x['value'],latest[0]['value'],1e-9) for x in latest):conflicts.append({'key':key,'ids':[r['id'] for r in latest]});continue
        # Network observations preferred, but never interpreted as primary authentication.
        chosen.append(sorted(latest,key=lambda r:(r['origin']!='network',r['id']))[0])
    return {'symbol':symbol,'cutoff':cutoff,'facts':chosen,'conflicts':conflicts,'provenance':'BYTE_REPARSED','source_authenticity':'NOT_CERTIFIED','point_in_time':'Publication-date filtered; vendor revisions may be retrospective.'}

def metrics(snap):
    from ..validate import ttm
    fs=snap['facts']; ix={}
    for r in fs:
        key=(r['metric'],r['period'])
        need(key not in ix,'ambiguous metric scope: '+str(key));ix[key]=r
    periods=sorted({r['period'] for r in fs if r['metric']=='revenue'});out=[]
    for p in periods:
        def get(m,d=p):return ix.get((m,d),{}).get('value')
        def ids(*keys):return [ix[k]['id'] for k in keys if k in ix]
        r={'period':p,'checks':{},'values':{},'evidence_ids':{}}
        for m in ('revenue','cost','net_income_parent','ocf','capex','assets','liabilities','equity','eps'):
            if get(m) is not None:r['values'][m]=get(m);r['evidence_ids'][m]=ids((m,p))
        a,l,e=get('assets'),get('liabilities'),get('equity');r['checks']['balance']='UNKNOWN' if None in (a,l,e) else ('PASS' if close(a,l+e,.0005) else 'FAIL')
        ocf,capex=get('ocf'),get('capex');
        if None not in (ocf,capex):r['values']['fcf']=ocf-capex;r['evidence_ids']['fcf']=ids(('ocf',p),('capex',p))
        rev,cost,profit=get('revenue'),get('cost'),get('net_income_parent')
        if rev and rev>0:
            if cost is not None:r['values']['gross_margin']=(rev-cost)/rev;r['evidence_ids']['gross_margin']=ids(('revenue',p),('cost',p))
            if profit is not None:r['values']['net_margin']=profit/rev;r['evidence_ids']['net_margin']=ids(('revenue',p),('net_income_parent',p))
        year=int(p[:4]);prior=f'{year-1}{p[4:]}';annual=f'{year-1}-12-31'
        for m in ('revenue','net_income_parent','ocf','capex'):
            x,y,z=get(m,annual),get(m),get(m,prior)
            if p.endswith('12-31') and y is not None:r['values']['ttm_'+m]=y;r['evidence_ids']['ttm_'+m]=ids((m,p))
            elif None not in (x,y,z):r['values']['ttm_'+m]=ttm(x,y,z);r['evidence_ids']['ttm_'+m]=ids((m,annual),(m,p),(m,prior))
            prev={'06-30':'03-31','09-30':'06-30','12-31':'09-30'}.get(p[5:]);q=get(m,f'{year}-{prev}') if prev else 0
            if y is not None and q is not None:r['values']['quarter_'+m]=y-q;r['evidence_ids']['quarter_'+m]=ids((m,p),*((m,f'{year}-{prev}'),) if prev else ())
        out.append(r)
    return {'symbol':snap['symbol'],'periods':out,'conflicts':snap['conflicts'],'warnings':['All ratios use mapped vendor fields. No ROIC inferred from incomplete capital bridge.']}

def screen(store,symbols,cutoff,min_margin=.08,min_fcf=0):
    out=[];need(len(symbols)<=5000,'universe too large')
    for s in sorted(set(symbols)):
        try:
            snap=snapshot(store,s,cutoff);m=metrics(snap);annual=[r for r in m['periods'] if r['period'].endswith('12-31')];r=annual[-1] if annual else {};v=r.get('values',{});required=('net_margin','fcf','revenue','net_income_parent');
            if snap['conflicts'] or r.get('checks',{}).get('balance')!='PASS' or any(k not in v for k in required) or ( __import__('datetime').date.fromisoformat(cutoff)-__import__('datetime').date.fromisoformat(r['period'])).days>550:status='UNKNOWN'
            else:status='PASS' if v['net_margin']>=min_margin and v['fcf']>=min_fcf and v['net_income_parent']>0 else 'FAIL'
            out.append({'symbol':s,'status':status,'period':r.get('period'),'values':v,'evidence_ids':r.get('evidence_ids',{})})
        except (ValueError,KeyError,TypeError) as e:out.append({'symbol':s,'status':'UNKNOWN','reason':str(e)})
    return {'rows':out,'scope':'Supplied universe only; accounting pre-screen, not a recommendation.'}
