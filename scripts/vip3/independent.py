"""Rebuild annual statements from raw model assumptions using Decimal, not main outputs."""
from decimal import Decimal as D, localcontext
from engine import require,close

def reconstruct(m,result):
    def d(x):return D(str(x))
    with localcontext() as ctx:
        ctx.prec=40
        p={k:d(v) for k,v in m['base'].items()}; flows=[];divs=[];rows=[]
        for a0 in m['years']:
            a={k:d(v) for k,v in a0.items()}; rev=p['revenue']*(1+a['volume_growth'])*(1+a['price_growth']); ebit=rev*a['ebit_margin']; tax=a['tax_rate']; operating=ebit*(1-tax); wc=rev*a['nwc_ratio']; interest=p['debt']*a['interest_rate']; profit=(ebit+a['investment_income']-interest)*(1-tax); parent=profit-a['minority_profit']; div=max(parent,D(0))*a['payout']; capital=p['shares']-a['buyback']/a['buyback_price']; cash_operating=operating+a['da']-a['capex']+p['nwc']-wc
            assets_pp=p['ppe']+a['capex']-a['da']; liability=p['debt']+a['debt_change']; eq=p['equity']+profit-div-a['buyback']-a['minority_dividend']; cash=eq+liability-assets_pp-wc-p['investments'];minority=p['minority_equity']+a['minority_profit']-a['minority_dividend'];row=dict(year=a['year'],revenue=rev,ebit=ebit,nopat=operating,nwc=wc,fcff=cash_operating,net_income_parent=parent,shares=capital,eps=parent/capital,dividend_per_share=div/capital,cash=cash,debt=liability,ppe=assets_pp,equity=eq,minority_equity=minority,investments=p['investments']);rows.append(row);flows.append(cash_operating);divs.append(div/capital);p=row
        g=d(m['terminal']['growth']);w=d(m['wacc']);terminal=p['nopat']*(1+g)*(1-g/d(m['terminal']['incremental_roic']));ev=terminal/(w-g)
        for f in flows[::-1]:ev=(ev+f)/(1+w)
        b={k:d(v) for k,v in m['bridge'].items()};net=b['cash']+b['investments']-sum(b[k] for k in ('restricted_cash','operating_cash','debt','minority_value','other_claims'));equity=ev+net;value=equity/d(m['base']['shares']);exit_price=p['eps']*d(m['exit_pe']);rr=d(m['required_return']);ceiling=sum(x/(1+rr)**(i+1) for i,x in enumerate(divs))+exit_price/(1+rr)**len(divs)
        expected={'terminal_fcff':terminal,'exit_price':exit_price,'return_ceiling':ceiling,'buy_ceiling':min(ceiling,value*(1-d(m['margin'])))}
        require(len(result['rows'])==len(rows),'independent row count mismatch')
        for a,b0 in zip(rows,result['rows']):
            for k,v in a.items():require(close(float(v),b0[k],1e-8),'independent reconstruction mismatch: '+k)
        for k,v in expected.items():require(close(float(v),result[k],1e-8),'independent model mismatch: '+k)
        for k,v in dict(enterprise_value=ev,net_nonoperating=net,equity_value=equity,per_share=value).items():require(close(float(v),result['valuation'][k],1e-8),'independent valuation mismatch: '+k)
        rate=d(result['investor_irr']);price=d(m['price'])
        if rate>-1:
            value_check=exit_price
            for f in divs[::-1]:value_check=(value_check+f)/(1+rate)
            require(close(float(value_check),float(price),1e-8),'independent IRR mismatch')
        else:require(exit_price==0 and sum(divs)==0,'invalid -100% return')
    return {'status':'PASS','method':'Decimal independent statement reconstruction and backward discounting','economic_assumptions':'NOT_CERTIFIED'}
