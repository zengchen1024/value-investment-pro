"""Reparse archived bytes, detect conflicting revisions and compute dated diagnostics."""
from collections import defaultdict
from .store import need,sha,canonical,day,numeric
from .providers import parse,symbol_ok,MAPPING_VERSION
from ..engine import close

SELECTION_POLICY_VERSION='published_date_latest_v1'
FALLBACK_PROVIDERS=frozenset({'tencent'})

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

def _spread_exceeds(values,tol):
    if len(values)<2:return False
    scale=max(1.0,*[abs(v) for v in values])
    return (max(values)-min(values))>tol*scale

def snapshot(store,symbol,cutoff):
    symbol_ok(symbol);rows=store.facts(symbol,cutoff);revalidate(store,rows);groups=defaultdict(list)
    for r in rows:groups[(r['metric'],r['period'],r['scope'],r['unit'])].append(r)
    chosen=[];conflicts=[];revisions=[]
    for key in sorted(groups):
        raw_rs=groups[key]
        # Collapse logically identical observations across repeated/refreshed raw snapshots.
        # Keep a stable canonical fact (earliest archived observation) so unchanged data does
        # not create duplicate facts, revisions, or a different old snapshot_id when a later
        # request re-downloads the same historical report.
        observations={}
        for r in raw_rs:
            obs=(r['provider'],r['published'],r['value'])
            rank=(r.get('retrieved') or '',r.get('origin')!='network',r['raw_id'],r['id'])
            if obs not in observations or rank<observations[obs][0]:observations[obs]=(rank,r)
        rs=[x[1] for x in observations.values()]
        # Fallback providers (e.g. Tencent price) are superseded whenever a primary source exists.
        primary=[r for r in rs if r['provider'] not in FALLBACK_PROVIDERS]
        active=primary if primary else rs
        newest=max(r['published'] for r in active);latest=sorted([r for r in active if r['published']==newest],key=lambda r:(r['provider'],r['id']))
        provider_latest=[]
        for provider in sorted({r['provider'] for r in active}):
            prs=[r for r in active if r['provider']==provider];pd=max(r['published'] for r in prs)
            provider_latest.extend(sorted([r for r in prs if r['published']==pd],key=lambda r:(r['provider'],r['id'])))
        provider_latest.sort(key=lambda r:(r['provider'],r['id']))
        selected=None;conflict=False
        if len({r['provider'] for r in provider_latest})>1 and _spread_exceeds([r['value'] for r in provider_latest],.0005):
            conflicts.append({'key':key,'ids':sorted(r['id'] for r in provider_latest),'reason':'cross-provider mismatch; may be revision or scope difference'});conflict=True
        elif _spread_exceeds([r['value'] for r in latest],1e-9):
            conflicts.append({'key':key,'ids':sorted(r['id'] for r in latest),'reason':'same-publication conflicting values'});conflict=True
        else:
            # Network observations preferred, but never interpreted as primary authentication.
            selected=sorted(latest,key=lambda r:(r['origin']!='network',r['id']))[0];chosen.append(selected)
        if len(rs)>1 or conflict:
            versions=sorted(rs,key=lambda r:(r['published'],r['provider'],r['id']))
            revisions.append({'metric':key[0],'period':key[1],'scope':key[2],'unit':key[3],
                              'versions':[{'id':r['id'],'published':r['published'],'provider':r['provider'],'origin':r['origin'],
                                           'value':r['value'],'selected':selected is not None and r['id']==selected['id'],
                                           'superseded':selected is not None and r['id']!=selected['id']} for r in versions],
                              'conflict':conflict})
    chosen_sorted=sorted(chosen,key=lambda f:(f['metric'],f['period'],f['scope'],f['unit'],f['id']))
    payload={'symbol':symbol,'cutoff':cutoff,'selection_policy_version':SELECTION_POLICY_VERSION,
             'facts':[{'id':f['id'],'value':f['value']} for f in chosen_sorted],
             'conflicts':conflicts,'revisions':revisions}
    snapshot_id=sha(canonical(payload))
    return {'symbol':symbol,'cutoff':cutoff,'snapshot_id':snapshot_id,'selection_policy_version':SELECTION_POLICY_VERSION,
            'facts':chosen,'conflicts':conflicts,'revisions':revisions,'provenance':'BYTE_REPARSED','source_authenticity':'NOT_CERTIFIED',
            'point_in_time':'Publication-date filtered; later-published revisions stay isolated, while same-publication/backdated corrections surface as conflicts; vendor vintage not certified.'}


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
