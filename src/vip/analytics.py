"""Auxiliary diagnostics. These are scenario calculations, not forecasts."""
import copy
from .engine import require, number, dcf, irr, forecast

def reverse_dcf(price, shares, net_nonoperating, normalized_fcff, wacc, g, years=10):
    require(price>0 and shares>0 and normalized_fcff>0 and 0<=g<wacc<1 and years==10,'invalid reverse DCF inputs')
    ev=price*shares-net_nonoperating
    require(ev>0,'non-operating assets cover price; growth inversion not meaningful')
    def value(growth):
        flows=[normalized_fcff*(1+growth)**i for i in range(1,years+1)]
        return sum(f/(1+wacc)**i for i,f in enumerate(flows,1))+flows[-1]*(1+g)/(wacc-g)/(1+wacc)**years
    lo,hi=-.999999,1.
    while value(hi)<ev: hi=hi*2+1;require(hi<100,'implied growth exceeds bound')
    for _ in range(100):
        mid=(lo+hi)/2
        if value(mid)<ev:lo=mid
        else:hi=mid
    return {'implied_fcff_growth':(lo+hi)/2,'implied_enterprise_value':ev,'warning':'Constant-growth diagnostic; terminal cash flow extrapolated, not an independently feasible operating plan.'}

def multibagger(price, shares, multiple, exit_pe, net_margin, industry_revenue, years=10):
    require(min(price,shares,multiple,exit_pe,net_margin,industry_revenue,years)>0 and net_margin<=1,'invalid multiple assumptions')
    profit=price*shares*multiple/exit_pe; rev=profit/net_margin
    return {'required_parent_profit':profit,'required_revenue':rev,'required_industry_share':rev/industry_revenue,'price_cagr':multiple**(1/years)-1,'warning':'Price multiple only; unchanged share count, excludes dividends, TAM and revenue scopes must match.'}

def wealth(initial, years, annual_return, contribution=0):
    require(initial>=0 and years>=1 and type(years) is int and annual_return>-1 and contribution>=0,'invalid wealth assumptions')
    v=initial; rows=[]
    for y in range(1,years+1):v=v*(1+annual_return)+contribution;rows.append({'year':y,'value':v})
    return {'ending_wealth':v,'path':rows,'warning':'Constant hypothetical returns; end-year contributions; excludes taxes and fees.'}

def portfolio_stress(weight, declines):
    require(0<=weight<=1 and all(0<=d<=1 for d in declines),'invalid stress')
    return [{'decline':d,'direct_portfolio_loss':weight*d} for d in declines]

def sensitivity(model, result, waccs, growths):
    """WACC x terminal-growth table. Dynamic cash reserves reduce terminal FCFF consistently."""
    rows=[]
    for w in waccs:
        for g in growths:
            if not 0<=g<min(w,model['terminal']['incremental_roic']):continue
            last=result['rows'][-1]
            tf=last['nopat']*(1+g)*(1-g/model['terminal']['incremental_roic'])
            if model.get('cash_policy') is not None:
                tf-=g*(last['operating_cash']+last['restricted_cash'])
            if tf<0:
                rows.append({'wacc':w,'growth':g,'per_share':None,'status':'INVALID',
                             'reason':'negative terminal FCFF'})
                continue
            d=dcf(result['rows'],model['base_year'],w,g,model['bridge'],model['base']['shares'],tf)
            rows.append({'wacc':w,'growth':g,'per_share':d['per_share'],'terminal_share_ev':d['terminal_share_ev']})
    return rows

def nwc_sensitivity(model,result,deltas=(-0.02,0.02)):
    """NWC-ratio sensitivity; perturbs operating components when component projection is used."""
    out=[]
    component_years=any('nwc_components' in y for y in model['years'])
    for delta in deltas:
        require(type(delta) in (int,float),'delta must be numeric')
        m=copy.deepcopy(model)
        if component_years:
            policy=m.get('nwc_policy')
            if policy is None:
                out.append({'delta_nwc_ratio':delta,'status':'INVALID','reason':'component projection requires nwc_policy'});continue
            base_ratio=model['base']['nwc']/model['base']['revenue']
            if abs(base_ratio)<1e-12:
                out.append({'delta_nwc_ratio':delta,'status':'INVALID','reason':'cannot scale zero base NWC ratio'});continue
            factor=(base_ratio+delta)/base_ratio
            if factor<0:
                out.append({'delta_nwc_ratio':delta,'status':'INVALID','reason':'negative component scaling factor'});continue
            classes=policy['classification']
            for row in m['years']:
                comps=row['nwc_components']
                row['nwc_components']={k:(v*factor if classes[k]=='operating' else v) for k,v in comps.items()}
            applied={'method':'operating_component_scale','factor':factor,'base_ratio':base_ratio}
        else:
            for row in m['years']:
                row['nwc_ratio']=number(row['nwc_ratio'],'nwc_ratio')+delta
            applied={'method':'nwc_ratio_shift'}
        try:
            r=forecast(m)
        except ValueError as exc:
            out.append({'delta_nwc_ratio':delta,'status':'INVALID','reason':str(exc),**applied});continue
        out.append({'delta_nwc_ratio':delta,'status':'OK','per_share':r['valuation']['per_share'],
                    'fcff_year1':r['rows'][0]['fcff'],'min_excess_cash':min(x['excess_cash'] for x in r['rows']),
                    'warnings':r.get('warnings',[]),**applied})
    return out


def nwc_classification_sensitivity(model,result):
    """One-account-at-a-time classification sensitivity for explicit component projections.

    Holds all non-NWC cash flows constant and reports the resulting NWC and FCFF delta;
    it is a deterministic disclosure diagnostic, not a full revaluation with a new
    balance-sheet reclassification.
    """
    policy=model.get('nwc_policy')
    if not policy or not all('nwc_components' in y for y in model['years']):return []
    classes=policy['classification'];years=model['years']
    def series(cls):
        prev=model['base']['nwc'];deltas=[];nwcs=[]
        for y in years:
            comps=y['nwc_components'];op=sum(comps[k] for k in comps if cls[k]=='operating')
            deltas.append(op-prev);nwcs.append(op);prev=op
        return nwcs,deltas
    base_nwc,base_delta=series(classes)
    out=[]
    for acct in sorted(classes):
        for alt in ('operating','financing','non_operating'):
            if alt==classes[acct]:continue
            variant=dict(classes);variant[acct]=alt
            alt_nwc,alt_delta=series(variant)
            fcff_delta=[-(a-b) for a,b in zip(alt_delta,base_delta)]
            out.append({'account':acct,'from_class':classes[acct],'to_class':alt,
                        'nwc_year1_delta':alt_nwc[0]-base_nwc[0],
                        'nwc_last_delta':alt_nwc[-1]-base_nwc[-1],
                        'fcff_year1_delta':fcff_delta[0],
                        'cumulative_fcff_delta':sum(fcff_delta),
                        'warning':'FCFF delta holds other cash flows constant; balance-sheet reclassification is not rerun.'})
    return out
