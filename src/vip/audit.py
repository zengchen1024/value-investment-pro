"""Second computational route using explicit statement/valuation reconciliation, not a second agent."""
from .engine import (require, close, number, tight, PARENT_EXIT_NOTE, OPERATING_EXIT_NOTE,
                     MIN_EBIT_MARGIN, SURVIVAL_MODEL_REQUIRED)

FORMULA_VERSION='vip-model-2-p2-1'
NWC_MAPPING_VERSION='nwc-map-1'
CASH_POLICY_VERSION='cash-policy-1'
BUYBACK_POLICY_VERSION='buyback-policy-1'
VALUATION_POLICY_VERSION='valuation-policy-1'
FINANCING_POLICY_VERSION='financing-policy-1'
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
REQUIRED_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex','interest_rate',
               'minority_profit','minority_dividend','payout','buyback','debt_change')
NWC_CLASSES=('operating','financing','non_operating')
BASE_KEYS=('revenue','nwc','cash','debt','shares','ppe','equity','minority_equity','investments')
BRIDGE_KEYS=('cash','restricted_cash','operating_cash','investments','debt','minority_value','other_claims')
ROW_NUMERIC=('revenue','ebit','nopat','nwc','fcff','net_income','net_income_parent','shares',
             'weighted_average_shares','dividend_shares','eps','dividend_per_share','cash','operating_cash',
             'restricted_cash','excess_cash','debt','ppe','equity','minority_equity','investments',
             'buyback_actual','buyback_price_used','cancelled_shares','treasury_shares',
             'non_operating_income','non_operating_tax_paid','non_operating_cash_flow',
             'cash_interest_income','dividend_received','equity_method_income','fair_value_change',
             'disposal_gain','disposal_proceeds')
ROW_KEYS=set(ROW_NUMERIC)|{'year','nwc_method','dividend_timing'}
SURVIVAL_EVENT_KEYS={'trigger','year','message','valuation_withheld','required_model','cash',
                     'required_cash_floor','shortfall','requested_debt_change','allowed_debt_cap',
                     'terminal_nopat','terminal_fcff'}
RESULT_KEYS={'model_formula_version','status','survival_risk','rows','valuation','terminal_fcff',
             'terminal_reserve_growth','exit_price','exit_valuation','investor_irr','buy_ceiling',
             'return_ceiling','terminal_diagnostics','nwc_policy','cash_policy','buyback_policy',
             'valuation_policy','financing_policy','warnings'}
VALUATION_KEYS={'enterprise_value','explicit_pv','terminal_pv','net_nonoperating','equity_value',
                'per_share','terminal_share_ev','bridge_method','bridge_items','exit_mode',
                'exit_bridge_components'}


def strict_close(a,b):
    """Same tolerance as independent.dres: abs<=1e-8*max(1,|a|,|b|)."""
    return type(a) in (int,float) and abs(a-b)<=1e-8*max(1.0,abs(a),abs(b))


def _same_policy_value(actual, expected, label):
    if expected is None:
        require(actual is None, label+' disclosure mismatch')
    elif isinstance(expected, bool):
        require(type(actual) is bool and actual == expected, label+' disclosure mismatch')
    elif isinstance(expected, str):
        require(actual == expected, label+' disclosure mismatch')
    elif isinstance(expected, dict):
        require(isinstance(actual, dict) and set(actual) == set(expected), label+' disclosure keys mismatch')
        for k, v in expected.items():
            _same_policy_value(actual[k], v, label+'.'+str(k))
    else:
        require(strict_close(actual, expected), label+' disclosure mismatch')


def _verify_survival(model,result,opening,bridge,minimum_cash,nwp,dynamic,months,mode,res_months,
                     base_op,base_res,expected_bp,div_timing,exit_mode,exit_ev_multiple,expected_fp,
                     price,hurdle,margin):
    years=model['years'];result_rows=result.get('rows')
    require(isinstance(result_rows,list) and len(result_rows)<=10,'survival result rows invalid')
    prev=dict(opening)
    prev_op=base_op if dynamic else bridge['operating_cash']
    prev_res=base_res if dynamic else bridge['restricted_cash']
    prev['operating_cash']=prev_op;prev['restricted_cash']=prev_res
    prev['treasury_shares']=0.0;prev['cancelled_shares']=0.0
    nwc_warnings=[];expected_rows=[];survival=None;terminal_warnings=[]
    if expected_bp is not None:
        max_frac=expected_bp['max_fraction_of_free_cash'];timing=expected_bp['timing_fraction']
        cancel=expected_bp['cancellation_fraction'];rule=expected_bp['price_rule']
        bmethod=rule['method'];bprice=rule.get('price');bmultiple=rule.get('multiple');bbase_eps=rule.get('base_eps')

    def event(trigger,year,message,**kw):
        return {'trigger':trigger,'year':year,'message':message,'valuation_withheld':True,
                'required_model':SURVIVAL_MODEL_REQUIRED,'cash':kw.get('cash'),
                'required_cash_floor':kw.get('required_cash_floor'),'shortfall':kw.get('shortfall'),
                'requested_debt_change':kw.get('requested_debt_change'),
                'allowed_debt_cap':kw.get('allowed_debt_cap'),
                'terminal_nopat':kw.get('terminal_nopat'),'terminal_fcff':kw.get('terminal_fcff')}

    for idx,inp in enumerate(years):
        require(isinstance(inp,dict),'year assumption object required')
        v={k:number(inp.get(k),k) for k in REQUIRED_KEYS}
        if expected_bp is None:
            require('buyback_price' in inp,'buyback_price required')
            v['buyback_price']=number(inp.get('buyback_price'),'buyback_price');require(v['buyback_price']>0,'invalid spending')
        else:
            v['buyback_price']=number(inp.get('buyback_price'),'buyback_price') if 'buyback_price' in inp else 0.0
            require(v['buyback_price']>=0,'invalid spending')
        require(v['volume_growth']>-1 and v['price_growth']>-1 and 0<=v['tax_rate']<=1 and 0<=v['payout']<=1 and v['interest_rate']>=0,'invalid growth/tax/payout/rate')
        require(min(v['da'],v['capex'],v['buyback'],v['minority_dividend'])>=0,'invalid spending')
        require(MIN_EBIT_MARGIN<=v['ebit_margin']<=1,f'ebit_margin must be within [{MIN_EBIT_MARGIN},1]')
        if expected_fp is not None:
            allowed_cap=0.0 if expected_fp['allow_new_debt'] is False else expected_fp['max_annual_debt_increase']
            limit_ok=(v['debt_change']<=1e-12) if expected_fp['allow_new_debt'] is False else True
            if expected_fp['max_annual_debt_increase'] is not None:
                limit_ok=limit_ok and v['debt_change']<=expected_fp['max_annual_debt_increase']+1e-12
            if not limit_ok:
                cap=allowed_cap if allowed_cap is not None else float('inf')
                survival=event('financing_constraint',inp['year'],
                    f'financing constraint: requested debt_change={v["debt_change"]:.6f} exceeds allowed cap {cap}',
                    requested_debt_change=v['debt_change'],allowed_debt_cap=cap)
                break
        require(idx<len(result_rows),'missing result row along survival path')
        revenue=prev['revenue']*(1+v['volume_growth'])*(1+v['price_growth'])
        ebit=revenue*v['ebit_margin'];nopat=ebit*(1-v['tax_rate'])
        if nwp is not None and 'nwc_components' in inp:
            cc_in=inp['nwc_components'];classes=nwp['classification']
            require(isinstance(cc_in,dict) and set(cc_in)==set(classes),'nwc_components must cover classified accounts')
            cc={k:number(cc_in[k],'nwc_components.'+str(k)) for k in cc_in}
            nwc=sum(cc[k] for k in cc if classes[k]=='operating');nwc_method='components'
        else:
            require('nwc_ratio' in inp,'nwc_ratio required when nwc_components are not used')
            nwc=revenue*number(inp['nwc_ratio'],'nwc_ratio');nwc_method='ratio'
        delta_nwc=nwc-prev['nwc']
        if prev['nwc']<0 and delta_nwc>0:
            nwc_warnings.append(f'negative NWC unwinding causes cash outflow in {inp["year"]}: delta_nwc={delta_nwc:.6f}')
        def av(k,default=0):return number(inp[k],k) if k in inp else float(default)
        split=any(k in inp for k in SPLIT_NONOP_FIELDS)
        if not split:
            ci=av('investment_income',0);div=eq=fv=dg=dp=0.0
        else:
            ci=av('cash_interest_income',0);div=av('dividend_received',0);eq=av('equity_method_income',0)
            fv=av('fair_value_change',0);dg=av('disposal_gain',0);dp=av('disposal_proceeds',0)
            if 'cash_interest_income' in inp:
                if 'investment_income' in inp:
                    require(close(number(inp['investment_income'],'investment_income'),ci+eq+fv+dg,1e-9),
                            'investment_income must equal split non-operating P&L components')
            elif 'investment_income' in inp:
                ci=number(inp['investment_income'],'investment_income')-(eq+fv+dg)
            require(div>=0 and dp>=0,'invalid dividend/disposal assumptions')
            require(dp-dg>=-1e-9,'disposal book value must be nonnegative (proceeds - gain)')
        nonop=ci+eq+fv+dg;nonop_tax=nonop*v['tax_rate'];nonop_cash=ci+div+dp-nonop_tax
        investments_delta=eq+fv-div-(dp-dg)
        operating_cost=revenue-ebit
        if dynamic:
            req_op=operating_cost/12*months
            req_res=bridge['restricted_cash'] if mode=='fixed' else operating_cost/12*res_months
            delta_op=req_op-prev_op;delta_res=req_res-prev_res
        else:
            req_op=prev_op;req_res=prev_res;delta_op=delta_res=0.0
        fcff=nopat+v['da']-v['capex']-delta_nwc-delta_op-delta_res
        interest=prev['debt']*v['interest_rate']
        net_income=(ebit-interest+nonop)*(1-v['tax_rate']);parent=net_income-v['minority_profit']
        dividend=max(parent,0)*v['payout']
        investments=prev['investments']+investments_delta
        require(investments>=-1e-9,'non-operating investment book value cannot be negative')
        if investments<0:investments=0.0
        after_tax_interest=interest*(1-v['tax_rate'])
        if dynamic:
            excess_before=(prev['cash']-prev_op-prev_res+fcff+nonop_cash-after_tax_interest
                           -dividend-v['minority_dividend']+v['debt_change'])
            cash_before=excess_before+req_op+req_res
        else:
            cash_before=(prev['cash']+fcff-after_tax_interest+nonop_cash-dividend-v['minority_dividend']+v['debt_change'])
        cash_floor=max(minimum_cash,req_op+req_res)
        if expected_bp is not None:
            available=max(0.0,cash_before-cash_floor)
            actual_buyback=min(v['buyback'],available*max_frac)
        else:
            actual_buyback=v['buyback']
        cash=cash_before-actual_buyback
        liquidity_ok=(cash>=cash_floor-1e-9) if dynamic else (cash>=cash_floor)
        excess_cash=cash-req_op-req_res
        if expected_bp is not None:
            if bmethod=='fixed':price_used=bprice
            else:
                prior_eps=bbase_eps if not expected_rows else prev['eps']
                if prior_eps>0:price_used=bmultiple*prior_eps
                elif actual_buyback<=0:price_used=0.0
                else:raise ValueError('prior EPS must be positive for prior_eps_pe buyback price')
            require(actual_buyback<=0 or price_used>0,'buyback cannot reduce shares to nonpositive')
            repurchased=actual_buyback/price_used if actual_buyback>0 else 0.0
            cancelled=prev['cancelled_shares']+repurchased*cancel
            treasury=prev['treasury_shares']+repurchased*(1-cancel)
            shares=prev['shares']-repurchased
            weighted=prev['shares']-repurchased*(1-timing)
            require(shares>0 and weighted>0,'buyback cannot reduce shares to nonpositive')
            dividend_shares=prev['shares'] if div_timing=='year_start' else shares
            require(dividend_shares>0,'invalid forecast balances')
            eps=parent/weighted;dps=dividend/dividend_shares
        else:
            price_used=v['buyback_price'];repurchased=actual_buyback/price_used
            shares=prev['shares']-repurchased;weighted=shares
            cancelled=prev['cancelled_shares']+repurchased;treasury=0.0
            dividend_shares=shares;require(shares>0,'invalid forecast balances')
            eps=parent/shares;dps=dividend/dividend_shares
        debt=prev['debt']+v['debt_change'];ppe=prev['ppe']+v['capex']-v['da']
        equity=prev['equity']+net_income-dividend-v['minority_dividend']-actual_buyback
        minority=prev['minority_equity']+v['minority_profit']-v['minority_dividend']
        require(shares>0 and weighted>0 and dividend_shares>0 and min(debt,ppe,minority,investments)>=-1e-9,'invalid forecast balances')
        require(close(cash+investments+ppe+nwc,debt+equity),'forecast balance sheet mismatch')
        calc=dict(year=inp['year'],revenue=revenue,ebit=ebit,nopat=nopat,nwc=nwc,fcff=fcff,
                  net_income=net_income,net_income_parent=parent,shares=shares,
                  weighted_average_shares=weighted,dividend_shares=dividend_shares,dividend_timing=div_timing,
                  eps=eps,dividend_per_share=dps,cash=cash,operating_cash=req_op,restricted_cash=req_res,
                  excess_cash=excess_cash,debt=debt,ppe=ppe,equity=equity,minority_equity=minority,
                  investments=investments,buyback_actual=actual_buyback,buyback_price_used=price_used,
                  cancelled_shares=cancelled,treasury_shares=treasury,non_operating_income=nonop,
                  non_operating_tax_paid=nonop_tax,non_operating_cash_flow=nonop_cash,
                  cash_interest_income=ci,dividend_received=div,equity_method_income=eq,
                  fair_value_change=fv,disposal_gain=dg,disposal_proceeds=dp,nwc_method=nwc_method)
        row=result_rows[idx]
        require(isinstance(row,dict) and set(row)==ROW_KEYS,'result row disclosure keys mismatch')
        for field in ROW_NUMERIC:
            require(strict_close(row.get(field),calc[field]),'reconciliation mismatch: '+field)
        require(row.get('year')==inp['year'],'row year mismatch')
        require(row.get('nwc_method')==nwc_method,'nwc method mismatch')
        require(row.get('dividend_timing')==div_timing,'dividend timing mismatch')
        require(close(cash,excess_cash+req_op+req_res),'cash reserve split mismatch')
        expected_rows.append(calc);prev=calc;prev_op=req_op;prev_res=req_res
        if not liquidity_ok:
            survival=event('liquidity_shortfall',inp['year'],
                f'liquidity shortfall: projected cash {cash:.6f} below required floor {cash_floor:.6f}',
                cash=cash,required_cash_floor=cash_floor,shortfall=cash_floor-cash)
            break
    require(len(result_rows)==len(expected_rows),'result row count mismatch along survival path')
    if survival is None:
        require(len(expected_rows)==10,'survival result requires ten rows or a trigger')
        terminal=model['terminal'];g=number(terminal.get('growth'),'terminal growth')
        roic=number(terminal.get('incremental_roic'),'terminal ROIC')
        explicit_last_growth=expected_rows[-1]['revenue']/expected_rows[-2]['revenue']-1
        last=prev;last_nopat=last['nopat']
        explicit_last_reinvestment=(last_nopat-last['fcff'])/last_nopat if last_nopat else None
        terminal_reinvestment=g/roic
        if 'convergence_check' in terminal:
            require(type(terminal['convergence_check']) is bool,'terminal.convergence_check must be boolean')
        if terminal.get('convergence_check') is True:
            require(g<=explicit_last_growth+1e-12,'terminal growth exceeds explicit-period revenue growth (no unsupported acceleration)')
            prior_reinvest=max(explicit_last_reinvestment or 0.0,0.0)
            require(terminal_reinvestment<=0.5+1e-12 and terminal_reinvestment<=prior_reinvest+0.25+1e-12,
                    'terminal reinvestment rate is inconsistent with explicit-period convergence')
        terminal_nopat=last['nopat']*(1+g)
        tf=terminal_nopat*(1-g/roic)
        if dynamic:
            tf-=g*(last['operating_cash']+last['restricted_cash'])
        if g>explicit_last_growth+1e-12:
            terminal_warnings.append('terminal growth exceeds explicit-period revenue growth; convergence not demonstrated')
        if tf<0:
            survival=event('negative_terminal_fcff',expected_rows[-1]['year'],
                f'negative normalized terminal FCFF ({tf:.6f}); going-concern valuation withheld',
                terminal_nopat=terminal_nopat,terminal_fcff=tf)
        elif exit_mode=='parent_eps_pe':
            exit_pe=number(model.get('exit_pe'),'exit PE');require(exit_pe>0,'exit PE must be positive')
            if last['eps']<0:
                survival=event('loss_making_exit',expected_rows[-1]['year'],
                    f'negative terminal parent EPS ({last["eps"]:.6f}); parent EPS x PE exit not applicable',
                    terminal_nopat=terminal_nopat,terminal_fcff=tf)
        else:
            exit_ev=tf*exit_ev_multiple
            terminal_excess=last['cash']-last['operating_cash']-last['restricted_cash']
            items={'excess_cash':terminal_excess,'investments':last['investments'],'debt':-last['debt'],
                   'minority_equity':-last['minority_equity'],'other_claims':-bridge['other_claims']}
            exit_price=(exit_ev+sum(items.values()))/last['shares']
            if exit_price<0:
                survival=event('negative_exit_value',expected_rows[-1]['year'],
                    f'negative operating exit value per share ({exit_price:.6f}); valuation withheld',
                    terminal_nopat=terminal_nopat,terminal_fcff=tf)
    require(survival is not None,'survival result has no independently reconstructed trigger')
    require(result.get('status')=='SURVIVAL_RISK','result status should be SURVIVAL_RISK')
    for key in ('valuation','terminal_reserve_growth','exit_price','exit_valuation','investor_irr','buy_ceiling','return_ceiling','terminal_diagnostics'):
        require(result.get(key) is None,'survival result must withhold '+key)
    if survival['terminal_fcff'] is None:
        require(result.get('terminal_fcff') is None,'survival terminal FCFF mismatch')
    else:
        require(strict_close(result.get('terminal_fcff'),survival['terminal_fcff']),'survival terminal FCFF mismatch')
    got=result.get('survival_risk')
    require(isinstance(got,dict) and set(got)==SURVIVAL_EVENT_KEYS,'survival risk disclosure keys mismatch')
    for key in ('trigger','year','message','valuation_withheld','required_model'):
        require(got.get(key)==survival[key],'survival risk mismatch: '+key)
    require(isinstance(got.get('message'),str) and bool(got['message'].strip()),'survival risk message required')
    for key in ('cash','required_cash_floor','shortfall','requested_debt_change','allowed_debt_cap','terminal_nopat','terminal_fcff'):
        exp=survival[key];act=got.get(key)
        if exp is None:require(act is None,'survival risk mismatch: '+key)
        else:require(strict_close(act,exp),'survival risk mismatch: '+key)
    expected_warnings=nwc_warnings+terminal_warnings+[f"survival risk ({survival['trigger']}) in {survival['year']}: going-concern valuation withheld"]
    require(list(result.get('warnings',[]))==expected_warnings,'warning disclosure mismatch')
    return {'arithmetic':'PASS','status':'SURVIVAL_RISK','terminal_share_ev':None,'flags':list(expected_warnings),
            'economic_assumptions':'NOT_CERTIFIED'}


def audit_model(model, result):
    require(isinstance(model, dict) and isinstance(result, dict), 'model and result objects required')
    require(set(result) == RESULT_KEYS, 'result disclosure keys mismatch')
    require(result.get('model_formula_version') == FORMULA_VERSION, 'model formula version mismatch')
    base_year = model.get('base_year')
    require(type(base_year) is int, 'base_year required')
    require(model.get('valuation_date') == f'{base_year}-12-31', 'only year-end supported')
    years = model.get('years')
    require(isinstance(years, list) and len(years) == 10, 'ten forecast years required')
    require([y.get('year') for y in years] == list(range(base_year+1, base_year+11)), 'forecast dates invalid')
    rows = result.get('rows')
    require(isinstance(rows, list) and len(rows) <= 10, 'at most ten forecast rows required')
    status=result.get('status')
    require(status in ('VALUED','SURVIVAL_RISK'), 'result status invalid')
    wacc = number(model.get('wacc'), 'wacc')
    terminal = model.get('terminal')
    require(isinstance(terminal, dict), 'model.terminal required')
    g = number(terminal.get('growth'), 'terminal growth')
    roic = number(terminal.get('incremental_roic'), 'terminal ROIC')
    require(roic > 0 and 0 <= g < roic, 'terminal growth requires feasible reinvestment')
    require(0 <= g < wacc < 1, 'invalid WACC/g')

    base = model.get('base')
    require(isinstance(base, dict), 'model.base required')
    opening = {k: number(base.get(k), k) for k in BASE_KEYS}
    require(opening['revenue'] > 0 and opening['shares'] > 0
            and min(opening['cash'], opening['debt'], opening['ppe'], opening['minority_equity'], opening['investments']) >= 0,
            'bad opening balances')
    require(close(opening['cash']+opening['investments']+opening['ppe']+opening['nwc'],
                  opening['debt']+opening['equity']), 'opening balance mismatch')
    bridge_in = model.get('bridge')
    require(isinstance(bridge_in, dict), 'model.bridge required')
    bridge = {k: number(bridge_in.get(k), k) for k in BRIDGE_KEYS}
    require(all(v >= 0 for v in bridge.values()), 'bridge values must be nonnegative')
    require(close(bridge['cash'], opening['cash']) and close(bridge['debt'], opening['debt'])
            and close(bridge['investments'], opening['investments']), 'bridge must match opening balance')
    require(opening['minority_equity'] == 0 or bridge['minority_value'] > 0, 'minority claim omitted')
    require(bridge['restricted_cash']+bridge['operating_cash'] <= bridge['cash'], 'cash overlap or exceeds cash')
    minimum_cash = number(model.get('minimum_cash'), 'minimum_cash')
    require(minimum_cash >= 0, 'minimum_cash must be nonnegative')
    input_price=number(model.get('price'),'price');require(input_price>0,'invalid investor flows')
    input_hurdle=number(model.get('required_return'),'required_return');input_margin=number(model.get('margin'),'margin')
    require(0<input_hurdle<1 and 0<=input_margin<1,'invalid policy thresholds')

    # --- Policy input validation and expected normalized disclosure ---
    nwp = model.get('nwc_policy')
    if nwp is not None:
        require(isinstance(nwp, dict) and nwp.get('version') == NWC_MAPPING_VERSION, 'nwc_policy version mismatch')
        classes = nwp.get('classification'); rationales = nwp.get('rationales'); comps_in = nwp.get('components')
        require(isinstance(classes, dict) and classes, 'nwc_policy.classification required')
        require(isinstance(rationales, dict) and set(rationales) == set(classes), 'nwc_policy.rationales must cover classified accounts')
        require(isinstance(comps_in, dict) and set(comps_in) == set(classes), 'nwc_policy.components must cover classified accounts')
        for account, cls in classes.items():
            require(cls in NWC_CLASSES, 'nwc_policy invalid class: '+str(account))
            require(isinstance(rationales[account], str) and rationales[account].strip(), 'nwc_policy rationale required: '+str(account))
        comps = {k: number(comps_in[k], 'nwc component') for k in classes}
        op = sum(comps[k] for k in classes if classes[k] == 'operating')
        fin = sum(comps[k] for k in classes if classes[k] == 'financing')
        nonop = sum(comps[k] for k in classes if classes[k] == 'non_operating')
        require(tight(op, opening['nwc']), 'base nwc must equal classified operating components')
        expected_nwc = {'version': NWC_MAPPING_VERSION, 'classification': dict(classes),
                        'rationales': dict(rationales), 'operating_total': op, 'financing_total': fin,
                        'non_operating_total': nonop, 'components': {k: float(v) for k, v in comps.items()}}
        got = result.get('nwc_policy')
        require(isinstance(got, dict) and set(got) == set(expected_nwc), 'nwc policy disclosure mismatch')
        require(got.get('version') == NWC_MAPPING_VERSION and got.get('classification') == classes
                and got.get('rationales') == rationales, 'nwc policy classification/rationale mismatch')
        for k in ('operating_total', 'financing_total', 'non_operating_total'):
            require(strict_close(got.get(k), expected_nwc[k]), 'nwc policy total mismatch: '+k)
        require(isinstance(got.get('components'), dict) and set(got['components']) == set(comps), 'nwc components disclosure mismatch')
        for k, v in comps.items():
            require(strict_close(got['components'].get(k), float(v)), 'nwc component disclosure mismatch: '+k)
    else:
        require(result.get('nwc_policy') is None, 'unexpected nwc policy disclosure')

    cp = model.get('cash_policy')
    dynamic = cp is not None
    if dynamic:
        require(isinstance(cp, dict) and cp.get('version') == CASH_POLICY_VERSION, 'cash_policy version mismatch')
        months = number(cp.get('operating_cash_months'), 'cash_policy.operating_cash_months')
        require(0 <= months <= 24, 'operating_cash_months out of range')
        base_cost = number(cp.get('base_operating_cost'), 'cash_policy.base_operating_cost')
        require(base_cost >= 0, 'base_operating_cost must be nonnegative')
        mode = cp.get('restricted_cash_mode', 'fixed')
        require(mode in ('fixed', 'operating_cost_months'), 'invalid restricted_cash_mode')
        base_op = base_cost/12*months
        require(close(base_op, bridge['operating_cash']), 'cash_policy base operating cash must match bridge.operating_cash')
        if mode == 'fixed':
            res_months = None; base_res = bridge['restricted_cash']
        else:
            res_months = number(cp.get('restricted_cash_months'), 'cash_policy.restricted_cash_months')
            require(res_months >= 0, 'restricted_cash_months must be nonnegative')
            base_res = base_cost/12*res_months
            require(close(base_res, bridge['restricted_cash']), 'cash_policy base restricted cash must match bridge.restricted_cash')
        expected_cash = {'version': CASH_POLICY_VERSION, 'operating_cash_months': months,
                         'base_operating_cost': base_cost, 'restricted_cash_mode': mode,
                         'restricted_cash_months': res_months, 'base_operating_cash': base_op,
                         'base_restricted_cash': base_res}
        got = result.get('cash_policy')
        require(isinstance(got, dict) and set(got) == set(expected_cash), 'cash policy disclosure mismatch')
        require(got.get('version') == CASH_POLICY_VERSION and got.get('restricted_cash_mode') == mode, 'cash policy mode disclosure mismatch')
        for k in ('operating_cash_months', 'base_operating_cost', 'base_operating_cash', 'base_restricted_cash'):
            require(strict_close(got.get(k), expected_cash[k]), 'cash policy input disclosure mismatch: '+k)
        if res_months is None:
            require(got.get('restricted_cash_months') is None, 'cash policy months disclosure mismatch')
        else:
            require(strict_close(got.get('restricted_cash_months'), res_months), 'cash policy months disclosure mismatch')
    else:
        require(result.get('cash_policy') is None, 'unexpected cash policy disclosure')
        months = mode = res_months = None; base_op = bridge['operating_cash']; base_res = bridge['restricted_cash']

    bp_in = model.get('buyback_policy')
    expected_bp = None
    if bp_in is not None:
        require(isinstance(bp_in, dict) and bp_in.get('version') == BUYBACK_POLICY_VERSION, 'buyback_policy version mismatch')
        max_frac = number(bp_in.get('max_fraction_of_free_cash', 1.0), 'buyback_policy.max_fraction_of_free_cash')
        require(0 <= max_frac <= 1, 'buyback max_fraction_of_free_cash out of range')
        timing = number(bp_in.get('timing_fraction', 1.0), 'buyback_policy.timing_fraction')
        require(0 <= timing <= 1, 'buyback timing_fraction out of range')
        cancel = number(bp_in.get('cancellation_fraction', 1.0), 'buyback_policy.cancellation_fraction')
        require(0 <= cancel <= 1, 'buyback cancellation_fraction out of range')
        div_timing = bp_in.get('dividend_timing', 'year_end')
        require(div_timing in ('year_end', 'year_start'), 'buyback_policy.dividend_timing must be year_end or year_start')
        rule_in = bp_in.get('price_rule')
        require(isinstance(rule_in, dict), 'buyback_policy.price_rule required')
        bmethod = rule_in.get('method')
        if bmethod == 'fixed':
            bprice = number(rule_in.get('price'), 'buyback_policy.price_rule.price')
            require(bprice > 0, 'buyback fixed price must be positive')
            rule_out = {'method': 'fixed', 'price': bprice}; bmultiple = bbase_eps = None
        elif bmethod == 'prior_eps_pe':
            bmultiple = number(rule_in.get('multiple'), 'buyback_policy.price_rule.multiple')
            require(bmultiple > 0, 'buyback PE multiple must be positive')
            bbase_eps = number(rule_in.get('base_eps'), 'buyback_policy.price_rule.base_eps')
            require(bbase_eps > 0, 'buyback prior_eps_pe requires base_eps')
            rule_out = {'method': 'prior_eps_pe', 'multiple': bmultiple, 'base_eps': bbase_eps}; bprice = None
        else:
            raise ValueError('unsupported buyback price_rule method')
        expected_bp = {'version': BUYBACK_POLICY_VERSION, 'max_fraction_of_free_cash': max_frac,
                       'timing_fraction': timing, 'cancellation_fraction': cancel,
                       'dividend_timing': div_timing, 'price_rule': rule_out}
        got = result.get('buyback_policy')
        require(isinstance(got, dict) and set(got) == set(expected_bp), 'buyback policy disclosure mismatch')
        require(got.get('version') == BUYBACK_POLICY_VERSION, 'buyback policy version disclosure mismatch')
        for k in ('max_fraction_of_free_cash', 'timing_fraction', 'cancellation_fraction'):
            require(strict_close(got.get(k), expected_bp[k]), 'buyback policy disclosure mismatch: '+k)
        require(got.get('dividend_timing') == expected_bp['dividend_timing'], 'buyback policy dividend_timing mismatch')
        got_rule = got.get('price_rule')
        require(isinstance(got_rule, dict) and set(got_rule) == set(rule_out) and got_rule.get('method') == bmethod, 'buyback price rule disclosure mismatch')
        for k in rule_out:
            if k != 'method':
                require(strict_close(got_rule.get(k), rule_out[k]), 'buyback price rule mismatch: '+k)
    else:
        require(result.get('buyback_policy') is None, 'unexpected buyback policy disclosure')
        div_timing = 'year_end'

    vp_in = model.get('valuation_policy')
    if vp_in is None:
        exit_mode = 'parent_eps_pe'; exit_ev_multiple = None
        expected_vp = {'version': VALUATION_POLICY_VERSION, 'mode': 'parent_eps_pe',
                       'rationale': 'legacy default parent EPS x PE (no bridge add)', 'legacy_default': True}
    else:
        require(isinstance(vp_in, dict), 'valuation_policy must be an object')
        require(set(vp_in) <= {'version', 'mode', 'rationale', 'exit_ev_fcff'}, 'valuation_policy unexpected keys')
        require(vp_in.get('version') == VALUATION_POLICY_VERSION, 'valuation_policy version mismatch')
        exit_mode = vp_in.get('mode')
        require(exit_mode in ('parent_eps_pe', 'operating_ev_bridge'), 'valuation_policy.mode must be parent_eps_pe or operating_ev_bridge')
        rationale = vp_in.get('rationale')
        require(isinstance(rationale, str) and rationale.strip(), 'valuation_policy.rationale required')
        if exit_mode == 'parent_eps_pe':
            require('exit_ev_fcff' not in vp_in, 'valuation_policy.exit_ev_fcff is only allowed with operating_ev_bridge')
        expected_vp = {'version': VALUATION_POLICY_VERSION, 'mode': exit_mode,
                       'rationale': rationale.strip(), 'legacy_default': False}
        exit_ev_multiple = None
        if exit_mode == 'operating_ev_bridge':
            exit_ev_multiple = number(vp_in.get('exit_ev_fcff'), 'valuation_policy.exit_ev_fcff')
            require(exit_ev_multiple > 0, 'valuation_policy.exit_ev_fcff must be positive')
            expected_vp['exit_ev_fcff'] = exit_ev_multiple
    _same_policy_value(result.get('valuation_policy'), expected_vp, 'valuation policy')

    fp_in = model.get('financing_policy')
    expected_fp = None
    if fp_in is not None:
        require(isinstance(fp_in, dict) and fp_in.get('version') == FINANCING_POLICY_VERSION, 'financing_policy version mismatch')
        allow_new_debt = fp_in.get('allow_new_debt')
        require(type(allow_new_debt) is bool, 'financing_policy.allow_new_debt must be boolean')
        max_inc = fp_in.get('max_annual_debt_increase')
        if max_inc is not None:
            max_inc = number(max_inc, 'financing_policy.max_annual_debt_increase')
            require(max_inc >= 0, 'max_annual_debt_increase must be nonnegative')
        expected_fp = {'version': FINANCING_POLICY_VERSION, 'allow_new_debt': allow_new_debt,
                       'max_annual_debt_increase': max_inc}
        _same_policy_value(result.get('financing_policy'), expected_fp, 'financing policy')
    else:
        require(result.get('financing_policy') is None, 'unexpected financing policy disclosure')

    # --- Survival-risk branch: independently rebuild rows until the trigger; never accept fabricated valuation ---
    if status=='SURVIVAL_RISK':
        return _verify_survival(model,result,opening,bridge,minimum_cash,nwp,dynamic,months,mode,
                                res_months,base_op,base_res,expected_bp,div_timing,exit_mode,
                                exit_ev_multiple,expected_fp,input_price,input_hurdle,input_margin)
    require(result.get('survival_risk') is None,'valued result must not carry survival risk')
    require(status=='VALUED' and len(rows)==10,'valued result requires ten forecast rows')

    # --- Independent row rebuild from frozen inputs ---
    prev = dict(opening)
    prev_op = base_op if dynamic else bridge['operating_cash']
    prev_res = base_res if dynamic else bridge['restricted_cash']
    prev['operating_cash'] = prev_op
    prev['restricted_cash'] = prev_res
    prev['treasury_shares'] = 0.0
    prev['cancelled_shares'] = 0.0
    expected_warnings = []
    flows = []
    dividends_calc = []
    revenues = []
    for row, inp in zip(rows, years):
        require(isinstance(inp, dict), 'year assumption object required')
        require(isinstance(row, dict) and set(row) == ROW_KEYS, 'result row disclosure keys mismatch')
        v = {k: number(inp.get(k), k) for k in REQUIRED_KEYS}
        if expected_bp is None:
            require('buyback_price' in inp, 'buyback_price required')
            v['buyback_price'] = number(inp.get('buyback_price'), 'buyback_price')
            require(v['buyback_price'] > 0, 'invalid spending')
        else:
            v['buyback_price'] = number(inp.get('buyback_price'), 'buyback_price') if 'buyback_price' in inp else 0.0
            require(v['buyback_price'] >= 0, 'invalid spending')
        require(v['volume_growth'] > -1 and v['price_growth'] > -1 and 0 <= v['tax_rate'] <= 1
                and 0 <= v['payout'] <= 1 and v['interest_rate'] >= 0, 'invalid growth/tax/payout/rate')
        require(min(v['da'], v['capex'], v['buyback'], v['minority_dividend']) >= 0,
                'invalid spending')
        require(MIN_EBIT_MARGIN <= v['ebit_margin'] <= 1, f'ebit_margin must be within [{MIN_EBIT_MARGIN},1]')
        if expected_fp is not None:
            if not expected_fp['allow_new_debt']:
                require(v['debt_change'] <= 1e-12, 'financing constraint: new debt not allowed in this scenario')
            if expected_fp['max_annual_debt_increase'] is not None:
                require(v['debt_change'] <= expected_fp['max_annual_debt_increase'] + 1e-12,
                        'financing constraint: annual debt increase exceeds policy limit')
        require(row.get('year') == inp['year'], 'row year mismatch')
        revenue = prev['revenue']*(1+v['volume_growth'])*(1+v['price_growth']); revenues.append(revenue)
        ebit = revenue*v['ebit_margin']; nopat = ebit*(1-v['tax_rate'])
        if nwp is not None and 'nwc_components' in inp:
            cc_in = inp['nwc_components']
            require(isinstance(cc_in, dict) and set(cc_in) == set(classes), 'nwc_components must cover classified accounts')
            cc = {k: number(cc_in[k], 'nwc_components.'+str(k)) for k in cc_in}
            nwc = sum(cc[k] for k in cc if classes[k] == 'operating'); nwc_method = 'components'
        else:
            require('nwc_ratio' in inp, 'nwc_ratio required when nwc_components are not used')
            nwc = revenue*number(inp['nwc_ratio'], 'nwc_ratio'); nwc_method = 'ratio'
        delta_nwc = nwc - prev['nwc']
        if prev['nwc'] < 0 and delta_nwc > 0:
            expected_warnings.append(f'negative NWC unwinding causes cash outflow in {inp["year"]}: delta_nwc={delta_nwc:.6f}')
        def av(k, default=0):
            return number(inp[k], k) if k in inp else float(default)
        split = any(k in inp for k in SPLIT_NONOP_FIELDS)
        if not split:
            ci = av('investment_income', 0); div = eq = fv = dg = dp = 0.0
        else:
            ci = av('cash_interest_income', 0); div = av('dividend_received', 0); eq = av('equity_method_income', 0)
            fv = av('fair_value_change', 0); dg = av('disposal_gain', 0); dp = av('disposal_proceeds', 0)
            if 'cash_interest_income' in inp:
                if 'investment_income' in inp:
                    require(close(number(inp['investment_income'], 'investment_income'), ci+eq+fv+dg, 1e-9),
                            'investment_income must equal split non-operating P&L components')
            elif 'investment_income' in inp:
                ci = number(inp['investment_income'], 'investment_income')-(eq+fv+dg)
            require(div >= 0 and dp >= 0, 'invalid dividend/disposal assumptions')
            require(dp-dg >= -1e-9, 'disposal book value must be nonnegative (proceeds - gain)')
        nonop = ci+eq+fv+dg; nonop_tax = nonop*v['tax_rate']; nonop_cash = ci+div+dp-nonop_tax
        investments_delta = eq+fv-div-(dp-dg)
        operating_cost = revenue-ebit
        if dynamic:
            req_op = operating_cost/12*months
            req_res = bridge['restricted_cash'] if mode == 'fixed' else operating_cost/12*res_months
            delta_op = req_op-prev_op; delta_res = req_res-prev_res
        else:
            req_op = prev_op; req_res = prev_res; delta_op = delta_res = 0.0
        fcff = nopat+v['da']-v['capex']-delta_nwc-delta_op-delta_res
        interest = prev['debt']*v['interest_rate']
        net_income = (ebit-interest+nonop)*(1-v['tax_rate']); parent = net_income-v['minority_profit']
        dividend = max(parent, 0)*v['payout']
        investments = prev['investments']+investments_delta
        require(investments >= -1e-9, 'non-operating investment book value cannot be negative')
        if investments < 0: investments = 0.0
        after_tax_interest = interest*(1-v['tax_rate'])
        if dynamic:
            excess_before = (prev['cash']-prev_op-prev_res+fcff+nonop_cash-after_tax_interest
                             -dividend-v['minority_dividend']+v['debt_change'])
            cash_before = excess_before+req_op+req_res
        else:
            cash_before = (prev['cash']+fcff-after_tax_interest+nonop_cash-dividend
                           -v['minority_dividend']+v['debt_change'])
        cash_floor = max(minimum_cash, req_op+req_res)
        if expected_bp is not None:
            available = max(0.0, cash_before-cash_floor)
            actual_buyback = min(v['buyback'], available*max_frac)
        else:
            actual_buyback = v['buyback']
        cash = cash_before-actual_buyback
        if dynamic:
            require(cash >= cash_floor-1e-9, 'liquidity shortfall; explicitly model financing or distress')
        else:
            require(cash >= cash_floor, 'liquidity shortfall; explicitly model financing or distress')
        excess_cash = cash-req_op-req_res
        if expected_bp is not None:
            if bmethod == 'fixed':
                price_used = bprice
            else:
                prior_eps = bbase_eps if not flows else prev['eps']
                if prior_eps > 0:
                    price_used = bmultiple*prior_eps
                elif actual_buyback <= 0:
                    price_used = 0.0
                else:
                    raise ValueError('prior EPS must be positive for prior_eps_pe buyback price')
            require(actual_buyback <= 0 or price_used > 0, 'buyback cannot reduce shares to nonpositive')
            repurchased = actual_buyback/price_used if actual_buyback > 0 else 0.0
            cancelled = prev['cancelled_shares']+repurchased*cancel
            treasury = prev['treasury_shares']+repurchased*(1-cancel)
            shares = prev['shares']-repurchased
            weighted = prev['shares']-repurchased*(1-timing)
            require(shares > 0 and weighted > 0, 'buyback cannot reduce shares to nonpositive')
            dividend_shares = prev['shares'] if div_timing=='year_start' else shares
            require(dividend_shares > 0, 'invalid forecast balances')
            eps = parent/weighted; dps = dividend/dividend_shares
        else:
            price_used = v['buyback_price']
            repurchased = actual_buyback/price_used
            shares = prev['shares']-repurchased
            weighted = shares
            cancelled = prev['cancelled_shares']+repurchased; treasury = 0.0
            dividend_shares = shares
            require(shares > 0, 'invalid forecast balances')
            eps = parent/shares; dps = dividend/dividend_shares
        debt = prev['debt']+v['debt_change']; ppe = prev['ppe']+v['capex']-v['da']
        equity = prev['equity']+net_income-dividend-v['minority_dividend']-actual_buyback
        minority = prev['minority_equity']+v['minority_profit']-v['minority_dividend']
        require(shares > 0 and weighted > 0 and min(debt, ppe, minority, investments) >= -1e-9, 'invalid forecast balances')
        require(close(cash+investments+ppe+nwc, debt+equity), 'forecast balance sheet mismatch')
        calc = dict(year=inp['year'], revenue=revenue, ebit=ebit, nopat=nopat, nwc=nwc, fcff=fcff,
                    net_income=net_income, net_income_parent=parent, shares=shares,
                    weighted_average_shares=weighted, dividend_shares=dividend_shares,
                    dividend_timing=div_timing, eps=eps, dividend_per_share=dps, cash=cash,
                    operating_cash=req_op, restricted_cash=req_res, excess_cash=excess_cash, debt=debt,
                    ppe=ppe, equity=equity, minority_equity=minority, investments=investments,
                    buyback_actual=actual_buyback, buyback_price_used=price_used,
                    cancelled_shares=cancelled, treasury_shares=treasury,
                    non_operating_income=nonop, non_operating_tax_paid=nonop_tax,
                    non_operating_cash_flow=nonop_cash, cash_interest_income=ci,
                    dividend_received=div, equity_method_income=eq, fair_value_change=fv,
                    disposal_gain=dg, disposal_proceeds=dp, nwc_method=nwc_method)
        for field in ROW_NUMERIC:
            require(strict_close(row.get(field), calc[field]), 'reconciliation mismatch: '+field)
        require(row.get('nwc_method') == nwc_method, 'nwc method mismatch')
        require(row.get('dividend_timing') == div_timing, 'dividend timing mismatch')
        require(close(cash, excess_cash+req_op+req_res), 'cash reserve split mismatch')
        flows.append(fcff); dividends_calc.append(dps); prev = calc; prev_op = req_op; prev_res = req_res

    # --- Terminal value, diagnostics, warnings ---
    if 'convergence_check' in terminal:
        require(type(terminal['convergence_check']) is bool, 'terminal.convergence_check must be boolean')
    explicit_last_growth = revenues[-1]/revenues[-2]-1
    last = prev
    last_nopat = last['nopat']
    explicit_last_reinvestment = (last_nopat-last['fcff'])/last_nopat if last_nopat else None
    terminal_reinvestment = g/roic
    if terminal.get('convergence_check') is True:
        require(g <= explicit_last_growth+1e-12, 'terminal growth exceeds explicit-period revenue growth (no unsupported acceleration)')
        prior_reinvest = max(explicit_last_reinvestment or 0.0, 0.0)
        require(terminal_reinvestment <= 0.5+1e-12 and terminal_reinvestment <= prior_reinvest+0.25+1e-12,
                'terminal reinvestment rate is inconsistent with explicit-period convergence')
    tf = last_nopat*(1+g)*(1-g/roic)
    terminal_reserve_growth = g*(last['operating_cash']+last['restricted_cash']) if dynamic else 0.0
    tf -= terminal_reserve_growth
    require(tf >= 0, 'negative terminal FCFF: use explicit recovery/liquidation model')
    require(strict_close(result.get('terminal_reserve_growth', 0.0), terminal_reserve_growth), 'terminal reserve growth mismatch')
    require(strict_close(result.get('terminal_fcff'), tf), 'terminal FCFF derivation mismatch')
    ev = tf/(wacc-g)
    for flow in reversed(flows): ev = (ev+flow)/(1+wacc)
    pv_explicit = sum(flow/(1+wacc)**i for i, flow in enumerate(flows, 1))
    tv = tf/(wacc-g)/(1+wacc)**10
    require(strict_close(pv_explicit+tv, ev), 'independent DCF arithmetic mismatch')
    tse = tv/(pv_explicit+tv) if pv_explicit+tv > 0 else None
    expected_diag = {'explicit_last_revenue_growth': explicit_last_growth, 'terminal_growth': g,
                     'converged_with_explicit': g <= explicit_last_growth+1e-12,
                     'terminal_reinvestment_rate': terminal_reinvestment,
                     'explicit_last_reinvestment_rate': explicit_last_reinvestment,
                     'terminal_share_ev': tse, 'terminal_reserve_growth': terminal_reserve_growth}
    got_diag = result.get('terminal_diagnostics')
    require(isinstance(got_diag, dict) and set(got_diag) == set(expected_diag), 'terminal diagnostics disclosure mismatch')
    for k, expected in expected_diag.items():
        actual = got_diag.get(k)
        if expected is None:
            require(actual is None, 'terminal diagnostic mismatch: '+k)
        elif isinstance(expected, bool):
            require(type(actual) is bool and actual == expected, 'terminal diagnostic mismatch: '+k)
        else:
            require(strict_close(actual, expected), 'terminal diagnostic mismatch: '+k)
    if tse is not None and tse > 0.6:
        expected_warnings.append('terminal value exceeds 60% of enterprise value; review assumptions')
    if g > explicit_last_growth+1e-12:
        expected_warnings.append('terminal growth exceeds explicit-period revenue growth; convergence not demonstrated')
    require(list(result.get('warnings', [])) == expected_warnings, 'warning disclosure mismatch')

    # --- Valuation bridge (PV-based intrinsic value) ---
    a = result.get('valuation')
    require(isinstance(a, dict) and set(a) == VALUATION_KEYS, 'valuation disclosure keys mismatch')
    expected_bridge = {'cash': bridge['cash'], 'restricted_cash': -bridge['restricted_cash'],
                       'operating_cash': -bridge['operating_cash'], 'investments': bridge['investments'],
                       'debt': -bridge['debt'], 'minority_value': -bridge['minority_value'],
                       'other_claims': -bridge['other_claims']}
    require(strict_close(a.get('enterprise_value'), ev), 'independent DCF arithmetic mismatch')
    require(strict_close(a.get('explicit_pv'), pv_explicit) and strict_close(a.get('terminal_pv'), tv), 'DCF component mismatch')
    require(a.get('bridge_method') == 'operating_ev_bridge', 'bridge method disclosure mismatch')
    got_bridge = a.get('bridge_items')
    require(isinstance(got_bridge, dict) and set(got_bridge) == set(expected_bridge), 'bridge item attribution mismatch')
    for k, expected in expected_bridge.items():
        require(strict_close(got_bridge.get(k), expected), 'bridge item mismatch: '+k)
    net_nonop = sum(expected_bridge.values())
    require(strict_close(a.get('net_nonoperating'), net_nonop), 'net non-operating bridge mismatch')
    equity_value = ev+net_nonop
    require(strict_close(a.get('equity_value'), equity_value), 'equity bridge mismatch')
    per_share = equity_value/opening['shares']
    require(strict_close(a.get('per_share'), per_share), 'per-share mismatch')
    if tse is None:
        require(a.get('terminal_share_ev') is None, 'terminal share mismatch')
    else:
        require(strict_close(a.get('terminal_share_ev'), tse), 'terminal share mismatch')

    # --- Exit valuation: mutually exclusive modes, bridge added once ---
    last_eps = last['eps']; last_shares = last['shares']
    if exit_mode == 'parent_eps_pe':
        exit_pe = number(model.get('exit_pe'), 'exit PE')
        require(exit_pe > 0 and last_eps >= 0, 'exit PE inappropriate for loss-making company')
        exit_price = last_eps*exit_pe
        expected_exit = {'mode': 'parent_eps_pe', 'per_share': exit_price, 'enterprise_value': None,
                         'equity_value': None, 'bridge_added': False, 'bridge_items': {}}
        require(strict_close(result.get('exit_price'), exit_price), 'exit price mismatch')
    else:
        exit_ev = tf*exit_ev_multiple
        terminal_excess = last['cash']-last['operating_cash']-last['restricted_cash']
        expected_items = {'excess_cash': terminal_excess, 'investments': last['investments'],
                          'debt': -last['debt'], 'minority_equity': -last['minority_equity'],
                          'other_claims': -bridge['other_claims']}
        exit_equity = exit_ev+sum(expected_items.values())
        require(last_shares > 0, 'terminal shares must be positive')
        exit_price = exit_equity/last_shares
        require(exit_price >= 0, 'exit value per share cannot be negative')
        expected_exit = {'mode': 'operating_ev_bridge', 'per_share': exit_price, 'enterprise_value': exit_ev,
                         'equity_value': exit_equity, 'bridge_added': True, 'bridge_items': expected_items,
                         'exit_ev_fcff': exit_ev_multiple, 'terminal_fcff': tf}
        require(strict_close(result.get('exit_price'), exit_price), 'exit price mismatch')
    got_exit = result.get('exit_valuation')
    require(isinstance(got_exit, dict), 'exit valuation disclosure missing')
    require(got_exit.get('mode') == expected_exit['mode'] and got_exit.get('bridge_added') is expected_exit['bridge_added'],
            'exit valuation mode/bridge disclosure mismatch')
    require(strict_close(got_exit.get('per_share'), expected_exit['per_share']), 'exit valuation per-share mismatch')
    if exit_mode == 'parent_eps_pe':
        require(set(got_exit) == {'mode', 'per_share', 'enterprise_value', 'equity_value', 'bridge_added', 'bridge_items', 'note'},
                'parent-EPS exit valuation disclosure keys mismatch')
        require(got_exit.get('enterprise_value') is None and got_exit.get('equity_value') is None
                and got_exit.get('bridge_items') == {} and got_exit.get('note') == PARENT_EXIT_NOTE,
                'parent-EPS exit valuation must not add bridge values')
        require(a.get('exit_bridge_components') == {}, 'parent-EPS exit bridge disclosure must be empty')
    else:
        require(set(got_exit) == {'mode', 'per_share', 'enterprise_value', 'equity_value', 'bridge_added',
                                  'bridge_items', 'exit_ev_fcff', 'terminal_fcff', 'note'},
                'operating EV exit valuation disclosure keys mismatch')
        require(strict_close(got_exit.get('enterprise_value'), expected_exit['enterprise_value']), 'exit EV mismatch')
        require(strict_close(got_exit.get('equity_value'), expected_exit['equity_value']), 'exit equity value mismatch')
        require(strict_close(got_exit.get('exit_ev_fcff'), exit_ev_multiple), 'exit EV multiple mismatch')
        require(strict_close(got_exit.get('terminal_fcff'), tf), 'exit terminal FCFF mismatch')
        require(got_exit.get('note') == OPERATING_EXIT_NOTE, 'exit valuation note mismatch')
        got_items = got_exit.get('bridge_items')
        require(isinstance(got_items, dict) and set(got_items) == set(expected_items), 'exit bridge item attribution mismatch')
        for k, expected in expected_items.items():
            require(strict_close(got_items.get(k), expected), 'exit bridge item mismatch: '+k)
        got_components = a.get('exit_bridge_components')
        require(isinstance(got_components, dict) and set(got_components) == set(expected_items), 'exit bridge disclosure mismatch')
        for k, expected in expected_items.items():
            require(strict_close(got_components.get(k), expected), 'exit bridge disclosure mismatch: '+k)
    require(a.get('exit_mode') == exit_mode, 'exit mode disclosure mismatch')

    hurdle = number(model.get('required_return'), 'required_return')
    margin = number(model.get('margin'), 'margin')
    require(0 < hurdle < 1 and 0 <= margin < 1, 'invalid policy thresholds')
    rc = sum(x/(1+hurdle)**i for i, x in enumerate(dividends_calc, 1))+exit_price/(1+hurdle)**10
    require(strict_close(result.get('return_ceiling'), rc), 'return ceiling mismatch')
    require(strict_close(result.get('buy_ceiling'), min(per_share*(1-margin), rc)), 'buy ceiling mismatch')
    price = number(model.get('price'), 'price'); require(price > 0, 'invalid investor flows')
    irr = result.get('investor_irr')
    require(type(irr) in (int, float) and irr >= -1, 'investor IRR missing')
    if irr > -1:
        v = exit_price
        for d in reversed(dividends_calc): v = (v+d)/(1+irr)
        require(strict_close(v, price), 'investor IRR mismatch')
    else:
        require(exit_price == 0 and all(x == 0 for x in dividends_calc), 'invalid -100% return')
    return {'arithmetic': 'PASS', 'terminal_share_ev': tse, 'flags': list(expected_warnings),
            'economic_assumptions': 'NOT_CERTIFIED'}
