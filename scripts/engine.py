"""Value Investing Pro 2.1: deterministic, standard-library financial engine.
All money CNY billion, share counts billion, ratios decimal. Year-end convention.
"""
import json, math, sys
from datetime import date
from pathlib import Path

def require(ok, message):
    if not ok: raise ValueError(message)

def number(x, name):
    require(type(x) in (float,int) and math.isfinite(x), f'{name}: finite number required')
    return x

def close(a,b,tol=1e-6): return abs(a-b)<=tol*max(1,abs(a),abs(b))

def evidence(records, as_of):
    cutoff=date.fromisoformat(as_of); seen=set()
    for r in records:
        require(r['id'] not in seen,'duplicate evidence ID'); seen.add(r['id'])
        require(date.fromisoformat(r['published_at'])<=cutoff,'look-ahead evidence')
        require(date.fromisoformat(r['period_end'])<=cutoff,'future actual period')
        require(r['unit'] in ('CNY_bn','shares_bn','ratio','CNY/share','GWh'),'unsupported unit')
        number(r['value'],r['id']); require(r['source'].startswith('https://') and bool(r['locator']),'missing source/locator')
        require(r['grade'] in ('A','B','C'),'invalid evidence grade')
    return seen

def normalize(value, unit):
    return number(value,'value')*{'CNY':1e-9,'CNY_thousand':1e-6,'CNY_million':.001,'CNY_100m':.1,'CNY_bn':1,'shares':1e-9,'shares_100m':.1,'shares_bn':1,'ratio':1,'percent':.01,'CNY/share':1,'GWh':1}[unit]

def check_actual(a):
    for k in ('revenue','cost','ocf','capex','fcf','assets','liabilities','equity','shares','net_income_parent','eps_basis_shares','eps'):
        number(a[k],k)
    require(a['revenue']>0 and a['shares']>0 and a['eps_basis_shares']>0 and a['capex']>=0,'invalid actuals')
    require(close(a['assets'],a['liabilities']+a['equity'],.0005),'balance sheet does not balance')
    require(close(a['fcf'],a['ocf']-a['capex'],.0005),'FCF mismatch')
    require(close(a['eps'],a['net_income_parent']/a['eps_basis_shares'],.005),'EPS mismatch (weighted average shares)')

def dcf(flows, valuation_year, wacc, g, bridge, shares, terminal_fcff=None):
    require(0<=g<wacc<1 and shares>0,'invalid WACC/g/shares')
    require(len(flows)==10 and [x['year'] for x in flows]==list(range(valuation_year+1,valuation_year+11)),'DCF requires exactly ten future years; exclude base year')
    vals=[number(x['fcff'],'FCFF') for x in flows]
    keys=('cash','restricted_cash','operating_cash','investments','debt','minority_value','other_claims')
    b={k:number(bridge[k],k) for k in keys}; require(all(v>=0 for v in b.values()),'bridge values must be nonnegative')
    require(b['restricted_cash']+b['operating_cash']<=b['cash'],'cash overlap or exceeds cash')
    net=b['cash']-b['restricted_cash']-b['operating_cash']+b['investments']-b['debt']-b['minority_value']-b['other_claims']
    f=number(terminal_fcff,'normalized terminal FCFF'); require(f>=0,'negative terminal FCFF: use explicit recovery/liquidation model')
    pv=sum(v/(1+wacc)**i for i,v in enumerate(vals,1)); tv=f/(wacc-g)/(1+wacc)**10
    return {'enterprise_value':pv+tv,'explicit_pv':pv,'terminal_pv':tv,'net_nonoperating':net,'equity_value':pv+tv+net,'per_share':(pv+tv+net)/shares,'terminal_share_ev':tv/(pv+tv) if pv+tv>0 else None}

def irr(price, dividends, exit_price):
    require(price>0 and exit_price>=0 and dividends and all(x>=0 for x in dividends),'invalid investor flows')
    flows=list(dividends); flows[-1]+=exit_price
    if sum(flows)==0: return -1.0
    lo,hi=-.999999,1.
    def npv(r): return sum(x/(1+r)**i for i,x in enumerate(flows,1))-price
    while npv(hi)>0: hi=hi*2+1; require(hi<1e8,'IRR out of range')
    for _ in range(120):
        mid=(lo+hi)/2
        if npv(mid)>0: lo=mid
        else: hi=mid
    return (lo+hi)/2

def forecast(m):
    require(m['unit']=='CNY_bn' and m['share_unit']=='shares_bn','canonical units required')
    require(m['valuation_date']==f"{m['base_year']}-12-31",'only year-end supported; document approximation separately')
    y=m['base_year']; b=m['base']; rows=m['years']
    require([r['year'] for r in rows]==list(range(y+1,y+11)),'forecast dates invalid')
    for k in ('revenue','nwc','cash','debt','shares','ppe','equity','minority_equity','investments'): number(b[k],k)
    require(b['revenue']>0 and b['shares']>0 and min(b['cash'],b['debt'],b['ppe'],b['minority_equity'],b['investments'])>=0,'bad opening balances')
    # Simplified consolidated balance sheet: cash + investments + PPE + net operating WC = debt + total equity.
    require(close(b['cash']+b['investments']+b['ppe']+b['nwc'],b['debt']+b['equity']),'opening balance mismatch')
    bridge=m['bridge']; require(close(bridge['cash'],b['cash']) and close(bridge['debt'],b['debt']) and close(bridge['investments'],b['investments']),'bridge must match opening balance')
    require(bridge['minority_value']>=0 and (b['minority_equity']==0 or bridge['minority_value']>0),'minority claim omitted')
    prev=dict(b); out=[]
    for a in rows:
        keys=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex','nwc_ratio','interest_rate','investment_income','minority_profit','minority_dividend','payout','buyback','buyback_price','debt_change')
        v={k:number(a[k],k) for k in keys}
        require(v['volume_growth']>-1 and v['price_growth']>-1 and 0<=v['tax_rate']<=1 and 0<=v['payout']<=1 and v['interest_rate']>=0,'invalid growth/tax/payout/rate')
        require(min(v['da'],v['capex'],v['buyback'],v['minority_dividend'])>=0 and v['buyback_price']>0,'invalid spending')
        rev=prev['revenue']*(1+v['volume_growth'])*(1+v['price_growth']); ebit=rev*v['ebit_margin']; nopat=ebit*(1-v['tax_rate'])
        nwc=rev*v['nwc_ratio']; dnwc=nwc-prev['nwc']; fcff=nopat+v['da']-v['capex']-dnwc
        interest=prev['debt']*v['interest_rate']; net=(ebit-interest+v['investment_income'])*(1-v['tax_rate']); parent=net-v['minority_profit']
        dividend=max(parent,0)*v['payout']; shares=prev['shares']-v['buyback']/v['buyback_price']; debt=prev['debt']+v['debt_change']; ppe=prev['ppe']+v['capex']-v['da']
        cash=prev['cash']+fcff-interest*(1-v['tax_rate'])+v['investment_income']*(1-v['tax_rate'])-dividend-v['minority_dividend']-v['buyback']+v['debt_change']
        equity=prev['equity']+net-dividend-v['minority_dividend']-v['buyback']; minority=prev['minority_equity']+v['minority_profit']-v['minority_dividend']
        require(shares>0 and min(debt,ppe,minority)>=0,'invalid forecast balances')
        require(cash>=m['minimum_cash'],'liquidity shortfall; explicitly model financing or distress')
        require(close(cash+prev['investments']+ppe+nwc,debt+equity),'forecast balance sheet mismatch')
        row=dict(year=a['year'],revenue=rev,ebit=ebit,nopat=nopat,nwc=nwc,fcff=fcff,net_income_parent=parent,shares=shares,eps=parent/shares,dividend_per_share=dividend/shares,cash=cash,debt=debt,ppe=ppe,equity=equity,minority_equity=minority,investments=prev['investments']); out.append(row); prev=row
    t=m['terminal']; g=number(t['growth'],'terminal growth'); roic=number(t['incremental_roic'],'terminal ROIC'); require(roic>0 and 0<=g<roic,'terminal growth requires feasible reinvestment')
    terminal_nopat=out[-1]['nopat']*(1+g); terminal_fcff=terminal_nopat*(1-g/roic)
    result=dcf(out,y,m['wacc'],g,bridge,b['shares'],terminal_fcff)
    pe=number(m['exit_pe'],'exit PE'); price=number(m['price'],'price'); require(pe>0 and out[-1]['eps']>=0,'exit PE inappropriate for loss-making company')
    divs=[r['dividend_per_share'] for r in out]; exit_price=out[-1]['eps']*pe
    hurdle=number(m['required_return'],'required return'); margin=number(m['margin'],'margin'); require(0<hurdle<1 and 0<=margin<1,'invalid policy thresholds')
    ceiling=sum(x/(1+hurdle)**i for i,x in enumerate(divs,1))+exit_price/(1+hurdle)**10
    return {'rows':out,'valuation':result,'terminal_fcff':terminal_fcff,'exit_price':exit_price,'investor_irr':irr(price,divs,exit_price),'buy_ceiling':min(result['per_share']*(1-margin),ceiling),'return_ceiling':ceiling}

def risk(policy):
    if any(policy.get(k) is None for k in ('weight','loss_budget','stress_decline')) or policy.get('user_confirmed') is not True: return {'status':'UNKNOWN','max_weight':None}
    w,b,d=[number(policy[k],k) for k in ('weight','loss_budget','stress_decline')]; require(0<=w<=1 and 0<=b<=1 and 0<d<=1,'bad risk inputs')
    limit=min(1,b/d); return {'status':'FAIL' if w>limit+1e-12 else 'PASS','max_weight':limit,'direct_loss':w*d,'room':w<limit-1e-12}

def decide(m):
    states=('PASS','FAIL','UNKNOWN'); checks=m['checks']; required=('evidence','audit','quality','fatal_risk_absent','opportunity','return','margin')
    for k in required:
        c=checks[k]; require(c['status'] in states,'invalid three-state status')
        if c['status']!='UNKNOWN': require(bool(c.get('basis')),'non-unknown gate requires basis')
    s={k:checks[k]['status'] for k in required}; held=m['held']; require(type(held) is bool,'held must be boolean'); r=risk(m['risk_policy'])
    if s['fatal_risk_absent']=='FAIL' and s['evidence']=='PASS' and held: action,reason='SELL_REVIEW','verified fatal risk; human review'
    elif r['status']=='FAIL' and held: action,reason='REDUCE_REVIEW','confirmed risk budget exceeded'
    elif s['evidence']!='PASS' or s['audit']!='PASS': action,reason='DEFER','data or audit gate not passed'
    elif s['fatal_risk_absent']!='PASS' or r['status']=='UNKNOWN': action,reason='DEFER','critical risk unknown'
    elif held and s['quality']=='FAIL': action,reason='SELL_REVIEW','investment thesis failed; human review'
    elif all(v=='PASS' for v in s.values()) and r['status']=='PASS' and r.get('room') and m['risk_policy'].get('proposed_weight') is not None and m['risk_policy']['weight']<m['risk_policy']['proposed_weight']<=r['max_weight']: action,reason='BUY_REVIEW','all gates passed; proposed size within budget'
    elif 'UNKNOWN' in s.values(): action,reason='DEFER','unverified decision gate'
    else: action,reason=('HOLD' if held else 'WATCH'),'buy conditions not met'
    return {'action':action,'reason':reason,'risk':r,'automatic_trade':False}

def main():
    cmd,path=sys.argv[1:]; data=json.loads(Path(path).read_text(encoding='utf-8'))
    fn={'forecast':forecast,'decide':decide,'actual':check_actual,'evidence':lambda x:sorted(evidence(x['records'],x['as_of']))}[cmd]
    print(json.dumps(fn(data),ensure_ascii=False,indent=2,allow_nan=False))
if __name__=='__main__': main()
