"""Rebuild annual statements from raw model assumptions using Decimal, not main outputs."""
from decimal import Decimal as D, localcontext
from ..engine import require, close

MODEL_FORMULA_VERSION='vip-model-2-p2'
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
REQUIRED_INPUT_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex',
                     'interest_rate','minority_profit','minority_dividend','payout',
                     'buyback','buyback_price','debt_change')
NWC_MAPPING_VERSION='nwc-map-1'
CASH_POLICY_VERSION='cash-policy-1'
NWC_CLASSES=('operating','financing','non_operating')


def reconstruct(m, result):
    def d(x): return D(str(x))
    def dclose(a,b,tol=D('1e-6')):
        return abs(a-b)<=tol*max(D(1),abs(a),abs(b))
    def dtight(a,b,tol=D('1e-8')):
        return abs(a-b)<=max(D('1e-6'),tol*max(abs(a),abs(b)))
    def dres(a,b,tol=D('1e-8')):
        ad=a if isinstance(a,D) else D(str(a));bd=D(str(b))
        return abs(ad-bd)<=tol*max(D(1),abs(ad),abs(bd))
    with localcontext() as ctx:
        ctx.prec = 40
        require(m['unit']=='CNY_bn' and m['share_unit']=='shares_bn','canonical units required')
        require(m['valuation_date']==f"{m['base_year']}-12-31",'only year-end supported')
        opening={k:d(v) for k,v in m['base'].items()}
        for key in ('revenue','nwc','cash','debt','shares','ppe','equity','minority_equity','investments'):
            require(key in opening,'missing base field: '+key)
        require(opening['revenue']>0 and opening['shares']>0,'invalid base revenue/shares')
        require(dclose(opening['cash']+opening['investments']+opening['ppe']+opening['nwc'],opening['debt']+opening['equity']),'opening balance mismatch')
        bridge={k:d(v) for k,v in m['bridge'].items()}
        for k in ('cash','restricted_cash','operating_cash','investments','debt','minority_value','other_claims'):
            require(k in bridge,'missing bridge field: '+k)
        require(dclose(bridge['cash'],opening['cash']) and dclose(bridge['debt'],opening['debt']) and dclose(bridge['investments'],opening['investments']),'bridge must match opening balance')
        require(bridge['restricted_cash']+bridge['operating_cash']<=bridge['cash'],'cash overlap or exceeds cash')

        nwc_policy=m.get('nwc_policy');expected_nwc=None
        if nwc_policy is not None:
            require(isinstance(nwc_policy,dict) and nwc_policy.get('version')==NWC_MAPPING_VERSION,'nwc_policy version mismatch')
            classes=nwc_policy.get('classification');rationales=nwc_policy.get('rationales');raw_comps=nwc_policy.get('components')
            require(isinstance(classes,dict) and classes,'nwc_policy.classification required')
            require(isinstance(rationales,dict) and set(rationales)==set(classes),'nwc_policy.rationales must cover classified accounts')
            require(isinstance(raw_comps,dict) and set(raw_comps)==set(classes),'nwc_policy.components must cover classified accounts')
            for k,cls in classes.items():
                require(cls in NWC_CLASSES,'invalid nwc class: '+str(k))
                require(isinstance(rationales[k],str) and rationales[k].strip(),'nwc_policy rationale required: '+str(k))
            comps={k:d(v) for k,v in raw_comps.items()}
            op_base=sum(comps[k] for k in classes if classes[k]=='operating')
            fin_base=sum(comps[k] for k in classes if classes[k]=='financing')
            nonop_base=sum(comps[k] for k in classes if classes[k]=='non_operating')
            require(dtight(op_base,opening['nwc']),'base nwc must equal classified operating components')
            expected_nwc={'version':NWC_MAPPING_VERSION,'classification':dict(classes),'rationales':dict(rationales),
                          'operating_total':op_base,'financing_total':fin_base,'non_operating_total':nonop_base,
                          'components':{k:float(v) for k,v in comps.items()}}
        cash_policy=m.get('cash_policy');dynamic=cash_policy is not None;expected_cash=None
        if dynamic:
            require(isinstance(cash_policy,dict) and cash_policy.get('version')==CASH_POLICY_VERSION,'cash_policy version mismatch')
            months=d(cash_policy.get('operating_cash_months'));base_cost=d(cash_policy.get('base_operating_cost'))
            require(D(0)<=months<=D(24),'operating_cash_months out of range')
            require(base_cost>=0,'base_operating_cost must be nonnegative')
            res_mode=cash_policy.get('restricted_cash_mode','fixed')
            require(res_mode in ('fixed','operating_cost_months'),'invalid restricted_cash_mode')
            base_op=base_cost/D(12)*months
            require(dclose(base_op,bridge['operating_cash']),'cash_policy base operating cash must match bridge.operating_cash')
            if res_mode=='fixed':
                res_months=None;base_res=bridge['restricted_cash']
            else:
                res_months=d(cash_policy.get('restricted_cash_months'));require(res_months>=0,'restricted_cash_months must be nonnegative')
                base_res=base_cost/D(12)*res_months
                require(dclose(base_res,bridge['restricted_cash']),'cash_policy base restricted cash must match bridge.restricted_cash')
            expected_cash={'version':CASH_POLICY_VERSION,'operating_cash_months':float(months),
                           'base_operating_cost':float(base_cost),'restricted_cash_mode':res_mode,
                           'restricted_cash_months':None if res_months is None else float(res_months),
                           'base_operating_cash':float(base_op),'base_restricted_cash':float(base_res)}
        minimum_cash=d(m['minimum_cash']);wacc=d(m['wacc'])
        years=m['years'];component_method=any('nwc_components' in y for y in years)
        require(not component_method or nwc_policy is not None,'nwc_components requires nwc_policy')
        if nwc_policy is not None and component_method:
            require(all('nwc_components' in y for y in years),'nwc_policy requires consistent component projection across all forecast years')

        previous=dict(opening)
        previous['operating_cash']=base_op if dynamic else bridge['operating_cash']
        previous['restricted_cash']=base_res if dynamic else bridge['restricted_cash']
        flows,dividend_per_share_history,rows,expected_warnings=[],[],[],[]
        for raw_assumptions in years:
            a={k:d(raw_assumptions[k]) for k in REQUIRED_INPUT_KEYS}
            require(a['volume_growth']>-1 and a['price_growth']>-1 and D(0)<=a['tax_rate']<=1 and D(0)<=a['payout']<=1 and a['interest_rate']>=0,'invalid growth/tax/payout/rate')
            require(min(a['da'],a['capex'],a['buyback'],a['minority_dividend'])>=0 and a['buyback_price']>0,'invalid spending')
            require(D(0)<=a['ebit_margin']<=D(1),'ebit_margin out of range')
            revenue=previous['revenue']*(1+a['volume_growth'])*(1+a['price_growth'])
            ebit=revenue*a['ebit_margin'];tax=a['tax_rate'];nopat=ebit*(1-tax)
            if nwc_policy is not None and 'nwc_components' in raw_assumptions:
                cc={k:d(v) for k,v in raw_assumptions['nwc_components'].items()}
                require(set(cc)==set(nwc_policy['classification']),'nwc_components must cover classified accounts')
                nwc=sum(cc[k] for k in cc if nwc_policy['classification'][k]=='operating');nwc_method='components'
            else:
                require('nwc_ratio' in raw_assumptions,'nwc_ratio required when nwc_components are not used')
                nwc=revenue*d(raw_assumptions['nwc_ratio']);nwc_method='ratio'
            delta_nwc=nwc-previous['nwc']
            if previous['nwc']<0 and delta_nwc>0:
                expected_warnings.append(f'negative NWC unwinding causes cash outflow in {raw_assumptions["year"]}: delta_nwc={float(delta_nwc):.6f}')
            split=any(k in raw_assumptions for k in SPLIT_NONOP_FIELDS)
            def av(k,default=0): return d(raw_assumptions[k]) if k in raw_assumptions else d(default)
            if not split:
                ci=av('investment_income',0);div=eq=fv=dg=dp=D(0)
            else:
                ci=av('cash_interest_income',0);div=av('dividend_received',0);eq=av('equity_method_income',0)
                fv=av('fair_value_change',0);dg=av('disposal_gain',0);dp=av('disposal_proceeds',0)
                if 'cash_interest_income' in raw_assumptions:
                    if 'investment_income' in raw_assumptions:
                        require(dclose(av('investment_income'),ci+eq+fv+dg,D('1e-9')),'investment_income must equal split non-operating P&L components')
                elif 'investment_income' in raw_assumptions:
                    ci=av('investment_income')-(eq+fv+dg)
                require(div>=0 and dp>=0,'invalid dividend/disposal assumptions')
                require(dp-dg>=D('-1e-9'),'disposal book value must be nonnegative (proceeds - gain)')
            nonop_pretax=ci+eq+fv+dg
            nonop_tax=nonop_pretax*tax
            nonop_cash=ci+div+dp-nonop_tax
            investments_delta=eq+fv-div-(dp-dg)
            operating_cost=revenue-ebit
            if dynamic:
                req_op=operating_cost/D(12)*months
                req_res=bridge['restricted_cash'] if res_mode=='fixed' else operating_cost/D(12)*res_months
                delta_op_req=req_op-previous['operating_cash'];delta_res_req=req_res-previous['restricted_cash']
            else:
                req_op=previous['operating_cash'];req_res=previous['restricted_cash'];delta_op_req=delta_res_req=D(0)
            fcff=nopat+a['da']-a['capex']-delta_nwc-delta_op_req-delta_res_req
            interest=previous['debt']*a['interest_rate']
            net_income=(ebit-interest+nonop_pretax)*(1-tax)
            parent_profit=net_income-a['minority_profit']
            dividend=max(parent_profit,D(0))*a['payout']
            shares=previous['shares']-a['buyback']/a['buyback_price']
            debt=previous['debt']+a['debt_change'];ppe=previous['ppe']+a['capex']-a['da']
            investments=previous['investments']+investments_delta
            require(investments>=D('-1e-9'),'non-operating investment book value cannot be negative')
            if investments<0:investments=D(0)
            after_tax_interest=interest*(1-tax)
            if dynamic:
                prev_total=previous['cash'];prev_op=previous['operating_cash'];prev_res=previous['restricted_cash']
                excess_cash=prev_total-prev_op-prev_res+fcff+nonop_cash-after_tax_interest-dividend-a['minority_dividend']-a['buyback']+a['debt_change']
                cash=excess_cash+req_op+req_res
                require(cash>=minimum_cash-D('1e-9'),'liquidity shortfall; explicitly model financing or distress')
            else:
                cash=previous['cash']+fcff-after_tax_interest+nonop_cash-dividend-a['minority_dividend']-a['buyback']+a['debt_change']
                require(cash>=minimum_cash,'liquidity shortfall; explicitly model financing or distress')
                excess_cash=cash-req_op-req_res
            equity=previous['equity']+net_income-dividend-a['minority_dividend']-a['buyback']
            minority_equity=previous['minority_equity']+a['minority_profit']-a['minority_dividend']
            require(shares>0 and min(debt,ppe,minority_equity,investments)>=D('-1e-9'),'invalid forecast balances')
            require(dclose(cash+investments+ppe+nwc,debt+equity,D('1e-6')),'forecast balance sheet mismatch')
            row=dict(year=raw_assumptions['year'],revenue=revenue,ebit=ebit,nopat=nopat,nwc=nwc,fcff=fcff,
                     net_income=net_income,net_income_parent=parent_profit,shares=shares,eps=parent_profit/shares,
                     dividend_per_share=dividend/shares,cash=cash,operating_cash=req_op,restricted_cash=req_res,
                     excess_cash=excess_cash,debt=debt,ppe=ppe,equity=equity,minority_equity=minority_equity,
                     investments=investments,non_operating_income=nonop_pretax,non_operating_tax_paid=nonop_tax,
                     non_operating_cash_flow=nonop_cash,cash_interest_income=ci,dividend_received=div,
                     equity_method_income=eq,fair_value_change=fv,disposal_gain=dg,disposal_proceeds=dp,
                     nwc_method=nwc_method)
            rows.append(row);flows.append(fcff);dividend_per_share_history.append(dividend/shares);previous=row

        growth=d(m['terminal']['growth']);incremental_roic=d(m['terminal']['incremental_roic'])
        require(incremental_roic>0 and D(0)<=growth<incremental_roic,'terminal growth requires feasible reinvestment')
        terminal_nopat=previous['nopat']*(1+growth)
        terminal_fcff=terminal_nopat*(1-growth/incremental_roic)
        terminal_reserve_growth=D(0)
        if dynamic:
            terminal_reserve_growth=growth*(previous['operating_cash']+previous['restricted_cash'])
            terminal_fcff-=terminal_reserve_growth
        enterprise_value=terminal_fcff/(wacc-growth)
        for flow in reversed(flows):enterprise_value=(enterprise_value+flow)/(1+wacc)
        bridge_components={'cash':bridge['cash'],'restricted_cash':-bridge['restricted_cash'],
                           'operating_cash':-bridge['operating_cash'],'investments':bridge['investments'],
                           'debt':-bridge['debt'],'minority_value':-bridge['minority_value'],
                           'other_claims':-bridge['other_claims']}
        net_nonoperating=sum(bridge_components.values());equity_value=enterprise_value+net_nonoperating
        per_share=equity_value/d(m['base']['shares'])
        exit_price=previous['eps']*d(m['exit_pe'])
        required_return=d(m['required_return'])
        return_ceiling=(sum(x/(1+required_return)**(i+1) for i,x in enumerate(dividend_per_share_history))
                        +exit_price/(1+required_return)**len(dividend_per_share_history))
        pv_explicit=sum(flow/(1+wacc)**i for i,flow in enumerate(flows,1))
        tv_pv=terminal_fcff/(wacc-growth)/(1+wacc)**len(flows)
        terminal_share_ev=tv_pv/(pv_explicit+tv_pv) if pv_explicit+tv_pv>0 else None
        expected={'terminal_fcff':terminal_fcff,'exit_price':exit_price,'return_ceiling':return_ceiling,
                  'buy_ceiling':min(return_ceiling,per_share*(1-d(m['margin'])))}
        require(dres(terminal_reserve_growth,result.get('terminal_reserve_growth')),'independent terminal reserve growth mismatch')
        require(result.get('model_formula_version')==MODEL_FORMULA_VERSION,'independent formula version mismatch')
        if expected_nwc is None:
            require(result.get('nwc_policy') is None,'independent nwc policy mismatch')
        else:
            got=result.get('nwc_policy')
            require(isinstance(got,dict) and got.get('version')==expected_nwc['version'],'independent nwc policy mismatch')
            require(got.get('classification')==expected_nwc['classification'] and got.get('rationales')==expected_nwc['rationales'],
                    'independent nwc policy classification/rationale mismatch')
            for key in ('operating_total','financing_total','non_operating_total'):
                require(dres(expected_nwc[key],got.get(key)),'independent nwc policy total mismatch: '+key)
            require(set(got.get('components',{}))==set(expected_nwc['components']),'independent nwc components mismatch')
            for k,v in expected_nwc['components'].items():
                require(dres(D(str(v)),got['components'][k]),'independent nwc component mismatch: '+k)
        if expected_cash is None:
            require(result.get('cash_policy') is None,'independent cash policy mismatch')
        else:
            got=result.get('cash_policy')
            require(isinstance(got,dict) and got.get('version')==expected_cash['version'],'independent cash policy mismatch')
            for key in ('operating_cash_months','base_operating_cost','base_operating_cash','base_restricted_cash'):
                require(dres(expected_cash[key],got.get(key)),'independent cash policy mismatch: '+key)
            require(got.get('restricted_cash_mode')==expected_cash['restricted_cash_mode'],'independent cash policy mode mismatch')
            if expected_cash['restricted_cash_months'] is None:require(got.get('restricted_cash_months') is None,'independent cash policy months mismatch')
            else:require(dres(expected_cash['restricted_cash_months'],got.get('restricted_cash_months')),'independent cash policy months mismatch')
        require(list(result.get('warnings',[]))==expected_warnings,'independent warnings mismatch')
        require(len(result['rows'])==len(rows),'independent row count mismatch')
        for rebuilt,actual in zip(rows,result['rows']):
            for key,value in rebuilt.items():
                if isinstance(value,str):
                    require(value==actual.get(key),'independent reconstruction mismatch: '+key)
                elif key=='year':
                    require(int(value)==actual[key],'independent reconstruction mismatch: '+key)
                else:
                    require(dres(value,actual[key]),'independent reconstruction mismatch: '+key)
        for key,value in expected.items():
            require(dres(value,result[key]),'independent model mismatch: '+key)
        got_ts=result['valuation'].get('terminal_share_ev')
        if terminal_share_ev is None:
            require(got_ts is None,'independent terminal share mismatch')
        else:
            require(got_ts is not None and dres(terminal_share_ev,got_ts),'independent terminal share mismatch')
        valuation={'enterprise_value':enterprise_value,'net_nonoperating':net_nonoperating,
                   'equity_value':equity_value,'per_share':per_share,'bridge_items':bridge_components}
        for key,value in valuation.items():
            if key=='bridge_items':
                for bk,bv in value.items():
                    require(bk in result['valuation'].get('bridge_items',{}) and dres(bv,result['valuation']['bridge_items'][bk]),'independent bridge item mismatch: '+bk)
                require(set(result['valuation']['bridge_items'])==set(value),'independent bridge item set mismatch')
            else:
                require(dres(value,result['valuation'][key]),'independent valuation mismatch: '+key)
        rate=d(result['investor_irr']);price=d(m['price'])
        if rate>-1:
            discounted=exit_price
            for dividend in reversed(dividend_per_share_history):discounted=(discounted+dividend)/(1+rate)
            require(dclose(discounted,price,D('1e-8')),'independent IRR mismatch')
        else:
            require(exit_price==0 and sum(dividend_per_share_history)==0,'invalid -100% return')
    return {'status':'PASS','method':'Decimal independent statement reconstruction and backward discounting',
            'economic_assumptions':'NOT_CERTIFIED'}
