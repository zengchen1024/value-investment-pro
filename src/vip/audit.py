"""Second computational route using explicit statement/valuation reconciliation, not a second agent."""
from .engine import require, close, number

FORMULA_VERSION='vip-model-2-p2'
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
REQUIRED_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex','interest_rate',
               'minority_profit','minority_dividend','payout','buyback','buyback_price','debt_change')

def audit_model(model, result):
    require(result.get('model_formula_version')==FORMULA_VERSION,'model formula version mismatch')
    a=result['valuation']; rows=result['rows']; wacc=number(model['wacc'],'wacc')
    g=number(model['terminal']['growth'],'terminal growth');roic=number(model['terminal']['incremental_roic'],'terminal ROIC')
    require(len(rows)==10,'ten forecast rows required')
    # Policy disclosure checks
    cp=model.get('cash_policy'); dynamic=cp is not None
    if dynamic:
        require((result.get('cash_policy') or {}).get('version')==cp.get('version'),'cash policy disclosure mismatch')
        mode=cp.get('restricted_cash_mode','fixed');months=number(cp['operating_cash_months'],'months')
        base_cost=number(cp['base_operating_cost'],'base cost')
        base_op=base_cost/12*months
        base_res=number(model['bridge']['restricted_cash'],'restricted') if mode=='fixed' else base_cost/12*number(cp['restricted_cash_months'],'restricted months')
        gotc=result.get('cash_policy') or {}
        require(close(gotc.get('operating_cash_months'),months) and close(gotc.get('base_operating_cost'),base_cost),'cash policy input disclosure mismatch')
        require(gotc.get('restricted_cash_mode', 'fixed')==mode,'cash policy mode disclosure mismatch')
        if mode=='fixed':require(gotc.get('restricted_cash_months') is None,'cash policy months disclosure mismatch')
        else:require(close(gotc.get('restricted_cash_months'),number(cp['restricted_cash_months'],'restricted months')),'cash policy months disclosure mismatch')
        require(close(gotc.get('base_operating_cash'),base_op),'cash policy base operating cash disclosure mismatch')
        require(close(gotc.get('base_restricted_cash'),base_res),'cash policy base restricted cash disclosure mismatch')
    else:
        require(result.get('cash_policy') is None,'unexpected cash policy disclosure')
    nwp=model.get('nwc_policy')
    if nwp is not None:
        got=result.get('nwc_policy')
        require(isinstance(got,dict) and got.get('version')==nwp.get('version'),'nwc policy disclosure mismatch')
        require(got.get('classification')==nwp.get('classification') and got.get('rationales')==nwp.get('rationales'),'nwc policy classification/rationale mismatch')
        comps={k:number(v,'component') for k,v in nwp['components'].items()}
        require(set(got.get('components',{}))==set(comps),'nwc components disclosure mismatch')
        for k,v in comps.items():require(close(got['components'][k],v),'nwc component disclosure mismatch: '+k)
        require(close(got.get('operating_total'),sum(comps[k] for k in comps if nwp['classification'][k]=='operating')),'nwc operating total mismatch')
        require(close(got.get('financing_total'),sum(comps[k] for k in comps if nwp['classification'][k]=='financing')),'nwc financing total mismatch')
        require(close(got.get('non_operating_total'),sum(comps[k] for k in comps if nwp['classification'][k]=='non_operating')),'nwc non-operating total mismatch')
    else:
        require(result.get('nwc_policy') is None,'unexpected nwc policy disclosure')

    prev=dict(model['base']);prev_op=result['cash_policy']['base_operating_cash'] if dynamic else float(model['bridge']['operating_cash'])
    prev_res=result['cash_policy']['base_restricted_cash'] if dynamic else float(model['bridge']['restricted_cash'])
    expected_warnings=[];flows=[]
    for row, inp in zip(rows,model['years']):
        v={k:number(inp[k],k) for k in REQUIRED_KEYS}
        if dynamic:
            cost=row['revenue']-row['ebit']
            req_op=cost/12*cp['operating_cash_months']
            req_res=float(model['bridge']['restricted_cash']) if cp.get('restricted_cash_mode','fixed')=='fixed' else cost/12*cp['restricted_cash_months']
            require(close(row['operating_cash'],req_op),'operating cash policy mismatch')
            require(close(row['restricted_cash'],req_res),'restricted cash policy mismatch')
            delta_op=req_op-prev_op;delta_res=req_res-prev_res
        else:
            req_op=float(model['bridge']['operating_cash']);req_res=float(model['bridge']['restricted_cash'])
            require(close(row['operating_cash'],req_op) and close(row['restricted_cash'],req_res),'legacy cash reserve mismatch')
            delta_op=delta_res=0.0
        revenue=prev['revenue']*(1+v['volume_growth'])*(1+v['price_growth']);ebit=revenue*v['ebit_margin'];nopat=ebit*(1-v['tax_rate'])
        require(close(row['revenue'],revenue) and close(row['ebit'],ebit) and close(row['nopat'],nopat),'operating build reconciliation mismatch')
        if nwp is not None and 'nwc_components' in inp:
            cc={k:number(x,'nwc component') for k,x in inp['nwc_components'].items()}
            nwc=sum(cc[k] for k in cc if nwp['classification'][k]=='operating')
        else:
            nwc=revenue*number(inp['nwc_ratio'],'nwc_ratio')
        require(close(row['nwc'],nwc),'NWC reconciliation mismatch')
        delta_nwc=nwc-prev['nwc']
        if prev['nwc']<0 and delta_nwc>0:expected_warnings.append(f'negative NWC unwinding causes cash outflow in {inp["year"]}: delta_nwc={delta_nwc:.6f}')
        def av(k,default=0):return number(inp[k],k) if k in inp else float(default)
        split=any(k in inp for k in SPLIT_NONOP_FIELDS)
        if not split:ci=av('investment_income',0);div=eq=fv=dg=dp=0.0
        else:
            ci=av('cash_interest_income',0);div=av('dividend_received',0);eq=av('equity_method_income',0)
            fv=av('fair_value_change',0);dg=av('disposal_gain',0);dp=av('disposal_proceeds',0)
            if 'cash_interest_income' in inp and 'investment_income' in inp:
                require(close(number(inp['investment_income'],'investment_income'),ci+eq+fv+dg,1e-9),'split non-operating P&L reconciliation mismatch')
            elif 'cash_interest_income' not in inp and 'investment_income' in inp:
                ci=number(inp['investment_income'],'investment_income')-(eq+fv+dg)
        nonop=ci+eq+fv+dg;nonop_tax=nonop*v['tax_rate'];nonop_cash=ci+div+dp-nonop_tax
        require(close(row['non_operating_income'],nonop) and close(row['non_operating_tax_paid'],nonop_tax)
                and close(row['non_operating_cash_flow'],nonop_cash),'non-operating P&L/cash reconciliation mismatch')
        for field,expected in (('cash_interest_income',ci),('dividend_received',div),('equity_method_income',eq),
                               ('fair_value_change',fv),('disposal_gain',dg),('disposal_proceeds',dp)):
            require(close(row[field],expected),'non-operating component reconciliation mismatch: '+field)
        inv_delta=eq+fv-div-(dp-dg)
        fcff=nopat+v['da']-v['capex']-delta_nwc-delta_op-delta_res
        require(close(row['fcff'],fcff),'FCFF reconciliation mismatch')
        interest=prev['debt']*v['interest_rate'];net_income=(ebit-interest+nonop)*(1-v['tax_rate']);parent=net_income-v['minority_profit']
        dividend=max(parent,0)*v['payout'];shares=prev['shares']-v['buyback']/v['buyback_price']
        debt=prev['debt']+v['debt_change'];ppe=prev['ppe']+v['capex']-v['da'];investments=prev['investments']+inv_delta
        require(close(row['net_income'],net_income) and close(row['net_income_parent'],parent),'net income reconciliation mismatch')
        require(close(row['dividend_per_share'],dividend/shares),'dividend per share reconciliation mismatch')
        require(close(row['shares'],shares) and close(row['eps'],parent/shares),'EPS reconciliation mismatch')
        require(close(row['debt'],debt) and close(row['ppe'],ppe) and close(row['investments'],investments),'balance roll reconciliation mismatch')
        after_tax_interest=interest*(1-v['tax_rate'])
        if dynamic:
            excess_cash=prev['cash']-prev_op-prev_res+fcff+nonop_cash-after_tax_interest-dividend-v['minority_dividend']-v['buyback']+v['debt_change']
            cash=excess_cash+req_op+req_res
        else:
            cash=prev['cash']+fcff-after_tax_interest+nonop_cash-dividend-v['minority_dividend']-v['buyback']+v['debt_change']
            excess_cash=cash-req_op-req_res
        require(close(row['cash'],cash) and close(row['excess_cash'],excess_cash),'cash roll reconciliation mismatch')
        equity=prev['equity']+net_income-dividend-v['minority_dividend']-v['buyback']
        minority=prev['minority_equity']+v['minority_profit']-v['minority_dividend']
        require(close(row['equity'],equity) and close(row['minority_equity'],minority),'equity/minority roll reconciliation mismatch')
        require(close(row['cash'],row['excess_cash']+row['operating_cash']+row['restricted_cash']),'cash reserve split mismatch')
        require(close(row['cash']+row['investments']+row['ppe']+row['nwc'],row['debt']+row['equity']),'balance reconciliation mismatch')
        require(close(row['cash'],row['cash']),'cash reconciliation mismatch')
        flows.append(fcff);prev=row;prev_op=req_op;prev_res=req_res

    require(list(result.get('warnings',[]))==expected_warnings,'warning disclosure mismatch')
    tf=rows[-1]['nopat']*(1+g)*(1-g/roic)
    terminal_reserve_growth=g*(rows[-1]['operating_cash']+rows[-1]['restricted_cash']) if dynamic else 0.0
    tf-=terminal_reserve_growth
    require(close(terminal_reserve_growth,result.get('terminal_reserve_growth',0.0)),'terminal reserve growth mismatch')
    require(close(tf,result['terminal_fcff']),'terminal FCFF derivation mismatch')
    ev=tf/(wacc-g)
    for flow in reversed(flows):ev=(ev+flow)/(1+wacc)
    require(close(ev,a['enterprise_value']),'independent DCF arithmetic mismatch')
    expected_bridge={'cash':float(model['bridge']['cash']),'restricted_cash':-float(model['bridge']['restricted_cash']),
                     'operating_cash':-float(model['bridge']['operating_cash']),'investments':float(model['bridge']['investments']),
                     'debt':-float(model['bridge']['debt']),'minority_value':-float(model['bridge']['minority_value']),
                     'other_claims':-float(model['bridge']['other_claims'])}
    require(set(a.get('bridge_items',{}))==set(expected_bridge),'bridge item attribution mismatch')
    for k,v in expected_bridge.items():require(close(a['bridge_items'][k],v),'bridge item mismatch: '+k)
    require(close(a['net_nonoperating'],sum(expected_bridge.values())),'net non-operating bridge mismatch')
    require(close(a['equity_value'],ev+a['net_nonoperating']),'equity bridge mismatch')
    require(close(a['per_share'],a['equity_value']/model['base']['shares']),'per-share mismatch')
    pv=sum(flow/(1+wacc)**i for i,flow in enumerate(flows,1));tv=tf/(wacc-g)/(1+wacc)**10
    tse=tv/(pv+tv) if pv+tv>0 else None
    if tse is None:require(a.get('terminal_share_ev') is None,'terminal share mismatch')
    else:require(a.get('terminal_share_ev') is not None and close(a['terminal_share_ev'],tse),'terminal share mismatch')
    exit_price=rows[-1]['eps']*number(model['exit_pe'],'exit PE')
    require(close(result['exit_price'],exit_price),'exit price mismatch')
    dividends=[r['dividend_per_share'] for r in rows];hurdle=number(model['required_return'],'required_return')
    rc=sum(x/(1+hurdle)**i for i,x in enumerate(dividends,1))+exit_price/(1+hurdle)**10
    require(close(result['return_ceiling'],rc),'return ceiling mismatch')
    require(close(result['buy_ceiling'],min(a['per_share']*(1-number(model['margin'],'margin')),rc)),'buy ceiling mismatch')
    v=exit_price;irr=result['investor_irr']
    if irr>-1:
        for row in reversed(rows):v=(v+row['dividend_per_share'])/(1+irr)
        require(close(v,model['price']),'investor IRR mismatch')
    flags=[]
    if a.get('terminal_share_ev') is not None and a['terminal_share_ev']>.6:flags.append('terminal value exceeds 60% of EV; review assumptions')
    if model['base']['nwc']<0:flags.append('net operating working capital negative; test unwind')
    return {'arithmetic':'PASS','terminal_share_ev':a['terminal_share_ev'],'flags':flags,'economic_assumptions':'NOT_CERTIFIED'}
