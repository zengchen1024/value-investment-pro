"""Auxiliary diagnostics. These are scenario calculations, not forecasts."""
from .engine import require, number, dcf, irr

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
    rows=[]
    for w in waccs:
        for g in growths:
            if not 0<=g<min(w,model['terminal']['incremental_roic']):continue
            tf=result['rows'][-1]['nopat']*(1+g)*(1-g/model['terminal']['incremental_roic'])
            v=dcf(result['rows'],model['base_year'],w,g,model['bridge'],model['base']['shares'],tf)['per_share']
            rows.append({'wacc':w,'growth':g,'per_share':v})
    return rows
