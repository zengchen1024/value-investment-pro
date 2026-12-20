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
    if result.get('status')!='VALUED' or len(result.get('rows',[]))!=10:return []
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
        if r.get('status')=='SURVIVAL_RISK':
            out.append({'delta_nwc_ratio':delta,'status':'SURVIVAL_RISK','per_share':None,
                        'survival_risk':r.get('survival_risk'),'warnings':r.get('warnings',[]),**applied});continue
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


def combined_stress(model, result, wacc_shocks=(0.01,0.02), exit_multiple_factors=(0.8,0.7)):
    """Operating stress plus WACC increase and exit-multiple contraction, reusing sensitivity()."""
    require(isinstance(model,dict) and isinstance(result,dict),'model and result required')
    shocks=list(wacc_shocks);factors=list(exit_multiple_factors)
    require(bool(shocks) and all(type(s) in (int,float) for s in shocks) and all(number(s,'wacc_shock')>=0 for s in shocks),
            'wacc_shocks must be nonnegative numbers')
    require(bool(factors) and all(type(f) in (int,float) for f in factors) and all(0<number(f,'exit_multiple_factor')<=1 for f in factors),
            'exit_multiple_factors must be numbers in (0,1]')
    if result.get('status')!='VALUED' or len(result.get('rows',[]))!=10:
        return {'status':'SURVIVAL_RISK','operating_stress_status':result.get('status','UNKNOWN'),
                'survival_risk':result.get('survival_risk'),'rows':[],
                'warning':'Combined stress requires a viable ten-year operating stress result; no valuation is fabricated.'}
    wacc0=number(model.get('wacc'),'wacc');growth=number(model['terminal']['growth'],'terminal growth')
    waccs=[wacc0+s for s in shocks]
    require(all(0<w<1 and w>growth for w in waccs),
            'wacc_shocks produce an invalid WACC: each shocked WACC must be > terminal growth and < 1')
    sens_rows=sensitivity(model,result,waccs,[growth])
    margin=number(model.get('margin'),'margin');hurdle=number(model.get('required_return'),'required_return')
    vp=model.get('valuation_policy');mode=vp.get('mode','parent_eps_pe') if isinstance(vp,dict) else 'parent_eps_pe'
    last=result['rows'][-1];tf=result['terminal_fcff'];dividends=[row['dividend_per_share'] for row in result['rows']]
    rows=[]
    for shock,wacc,sens in zip(shocks,waccs,sens_rows):
        if sens.get('status')=='INVALID' or sens.get('per_share') is None:
            for factor in factors:
                rows.append({'wacc_shock':shock,'wacc':wacc,'exit_multiple_factor':factor,
                             'status':'INVALID','reason':sens.get('reason','invalid sensitivity'),
                             'valuation_per_share':None,'exit_value_per_share':None,
                             'buy_ceiling':None,'return_ceiling':None,'terminal_share_ev':None})
            continue
        ps=sens['per_share']
        for factor in factors:
            if mode=='parent_eps_pe':
                exit_pe=number(model.get('exit_pe'),'exit PE')
                exit_price=last['eps']*exit_pe*factor
            else:
                exit_price=(tf*vp['exit_ev_fcff']*factor+sum(result['exit_valuation']['bridge_items'].values()))/last['shares']
            if exit_price<0:
                rows.append({'wacc_shock':shock,'wacc':wacc,'exit_multiple_factor':factor,
                             'status':'INVALID','reason':'negative exit value; survival/distress model required',
                             'valuation_per_share':ps,'exit_value_per_share':None,'buy_ceiling':None,
                             'return_ceiling':None,'terminal_share_ev':sens.get('terminal_share_ev')})
                continue
            rc=sum(x/(1+hurdle)**i for i,x in enumerate(dividends,1))+exit_price/(1+hurdle)**10
            rows.append({'wacc_shock':shock,'wacc':wacc,'exit_multiple_factor':factor,'status':'OK',
                         'valuation_per_share':ps,'exit_value_per_share':exit_price,
                         'return_ceiling':rc,'buy_ceiling':min(ps*(1-margin),rc),
                         'terminal_share_ev':sens.get('terminal_share_ev'),'reason':None})
    return {'status':'OK','operating_stress_status':'VALUED','base_wacc':wacc0,'terminal_growth':growth,
            'wacc_shocks':shocks,'exit_multiple_factors':factors,'rows':rows,
            'warning':'Operating stress combined with higher WACC and a smaller exit multiple; conditional stress, not a maximum possible loss guarantee.'}


stress_sensitivity=combined_stress
