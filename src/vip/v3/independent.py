"""Rebuild annual statements from raw model assumptions using Decimal, not main outputs."""
import math
from decimal import Decimal as D, localcontext
from ..engine import (require, close, PARENT_EXIT_NOTE, OPERATING_EXIT_NOTE,
                     MIN_EBIT_MARGIN, SURVIVAL_MODEL_REQUIRED)

MODEL_FORMULA_VERSION='vip-model-2-p2-1'
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
REQUIRED_INPUT_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex',
                     'interest_rate','minority_profit','minority_dividend','payout',
                     'buyback','debt_change')
RESULT_KEYS={'model_formula_version','status','survival_risk','rows','valuation','terminal_fcff',
             'terminal_reserve_growth','exit_price','exit_valuation','investor_irr','buy_ceiling',
             'return_ceiling','terminal_diagnostics','nwc_policy','cash_policy','buyback_policy',
             'valuation_policy','financing_policy','warnings'}
SURVIVAL_EVENT_KEYS={'trigger','year','message','valuation_withheld','required_model','cash',
                     'required_cash_floor','shortfall','requested_debt_change','allowed_debt_cap',
                     'terminal_nopat','terminal_fcff'}
VALUATION_KEYS={'enterprise_value','explicit_pv','terminal_pv','net_nonoperating','equity_value',
                'per_share','terminal_share_ev','bridge_method','bridge_items','exit_mode',
                'exit_bridge_components'}
NWC_MAPPING_VERSION='nwc-map-1'
CASH_POLICY_VERSION='cash-policy-1'
BUYBACK_POLICY_VERSION='buyback-policy-1'
VALUATION_POLICY_VERSION='valuation-policy-1'
FINANCING_POLICY_VERSION='financing-policy-1'
NWC_CLASSES=('operating','financing','non_operating')




def _verify_policy_disclosures(result,expected_nwc,expected_cash,expected_buyback,expected_valuation,expected_financing):
    def dres(a,b,tol=D('1e-8')):
        if isinstance(b,D):bd=b
        elif type(b) in (int,float) and math.isfinite(b):bd=D(str(b))
        else:return False
        ad=a if isinstance(a,D) else D(str(a))
        return abs(ad-bd)<=tol*max(D(1),abs(ad),abs(bd))
    require(result.get('model_formula_version')==MODEL_FORMULA_VERSION,'independent formula version mismatch')
    if expected_nwc is None:require(result.get('nwc_policy') is None,'independent nwc policy mismatch')
    else:
        got=result.get('nwc_policy')
        require(isinstance(got,dict) and set(got)==set(expected_nwc) and got.get('version')==expected_nwc['version'],'independent nwc policy mismatch')
        require(got.get('classification')==expected_nwc['classification'] and got.get('rationales')==expected_nwc['rationales'],'independent nwc policy classification/rationale mismatch')
        for key in ('operating_total','financing_total','non_operating_total'):require(dres(expected_nwc[key],got.get(key)),'independent nwc policy total mismatch: '+key)
        require(isinstance(got.get('components'),dict) and set(got['components'])==set(expected_nwc['components']),'independent nwc components mismatch')
        for k,v in expected_nwc['components'].items():require(dres(D(str(v)),got['components'][k]),'independent nwc component mismatch: '+k)
    if expected_cash is None:require(result.get('cash_policy') is None,'independent cash policy mismatch')
    else:
        got=result.get('cash_policy')
        require(isinstance(got,dict) and set(got)==set(expected_cash) and got.get('version')==expected_cash['version'],'independent cash policy mismatch')
        for key in ('operating_cash_months','base_operating_cost','base_operating_cash','base_restricted_cash'):require(dres(expected_cash[key],got.get(key)),'independent cash policy mismatch: '+key)
        require(got.get('restricted_cash_mode')==expected_cash['restricted_cash_mode'],'independent cash policy mode mismatch')
        if expected_cash['restricted_cash_months'] is None:require(got.get('restricted_cash_months') is None,'independent cash policy months mismatch')
        else:require(dres(expected_cash['restricted_cash_months'],got.get('restricted_cash_months')),'independent cash policy months mismatch')
    if expected_buyback is None:require(result.get('buyback_policy') is None,'independent buyback policy mismatch')
    else:
        got=result.get('buyback_policy')
        require(isinstance(got,dict) and set(got)==set(expected_buyback) and got.get('version')==expected_buyback['version'],'independent buyback policy mismatch')
        for key in ('max_fraction_of_free_cash','timing_fraction','cancellation_fraction'):
            require(dres(expected_buyback[key],got.get(key)),'independent buyback policy mismatch: '+key)
        require(got.get('dividend_timing')==expected_buyback['dividend_timing'],'independent buyback dividend timing mismatch')
        got_rule=got.get('price_rule',{});exp_rule=expected_buyback['price_rule']
        require(isinstance(got_rule,dict) and set(got_rule)==set(exp_rule) and got_rule.get('method')==exp_rule['method'],'independent buyback rule mismatch')
        for key in ('price','multiple','base_eps'):
            if key in exp_rule:require(dres(exp_rule[key],got_rule.get(key)),'independent buyback rule mismatch: '+key)
    got_vp=result.get('valuation_policy')
    require(isinstance(got_vp,dict) and set(got_vp)==set(expected_valuation) and got_vp.get('version')==expected_valuation['version'] and got_vp.get('mode')==expected_valuation['mode'],'independent valuation policy mismatch')
    require(got_vp.get('rationale')==expected_valuation['rationale'] and type(got_vp.get('legacy_default')) is bool and got_vp.get('legacy_default')==expected_valuation['legacy_default'],'independent valuation policy rationale mismatch')
    if 'exit_ev_fcff' in expected_valuation:require(dres(expected_valuation['exit_ev_fcff'],got_vp.get('exit_ev_fcff')),'independent valuation multiple mismatch')
    if expected_financing is None:require(result.get('financing_policy') is None,'independent financing policy mismatch')
    else:
        got=result.get('financing_policy')
        require(isinstance(got,dict) and set(got)==set(expected_financing) and got.get('version')==expected_financing['version'] and type(got.get('allow_new_debt')) is bool and got.get('allow_new_debt')==expected_financing['allow_new_debt'],'independent financing policy mismatch')
        if expected_financing['max_annual_debt_increase'] is None:require(got.get('max_annual_debt_increase') is None,'independent financing limit mismatch')
        else:require(dres(expected_financing['max_annual_debt_increase'],got.get('max_annual_debt_increase')),'independent financing limit mismatch')


def reconstruct(m, result):
    def d(x):
        if isinstance(x,D): return x
        require(type(x) in (int,float) and math.isfinite(x),'finite number required')
        return D(str(x))
    def dclose(a,b,tol=D('1e-6')):
        return abs(a-b)<=tol*max(D(1),abs(a),abs(b))
    def dtight(a,b,tol=D('1e-8')):
        return abs(a-b)<=max(D('1e-6'),tol*max(abs(a),abs(b)))
    def dres(a,b,tol=D('1e-8')):
        if isinstance(b,D): bd=b
        elif type(b) in (int,float) and math.isfinite(b): bd=D(str(b))
        else: return False
        ad=a if isinstance(a,D) else D(str(a))
        return abs(ad-bd)<=tol*max(D(1),abs(ad),abs(bd))
    require(isinstance(m,dict) and isinstance(result,dict),'model and result objects required')
    require(set(result)==RESULT_KEYS,'independent result keys mismatch')
    with localcontext() as ctx:
        ctx.prec = 40
        require(m.get('unit')=='CNY_bn' and m.get('share_unit')=='shares_bn','canonical units required')
        base_year=m.get('base_year');require(type(base_year) is int,'base_year required')
        require(m.get('valuation_date')==f"{base_year}-12-31",'only year-end supported')
        years=m.get('years');require(isinstance(years,list) and len(years)==10,'ten forecast years required')
        require([y.get('year') for y in years]==list(range(base_year+1,base_year+11)),'forecast dates invalid')
        result_rows=result.get('rows');require(isinstance(result_rows,list) and len(result_rows)<=10,'at most ten forecast rows required')
        status=result.get('status');require(status in ('VALUED','SURVIVAL_RISK'),'result status invalid')
        base=m.get('base');bridge_in=m.get('bridge')
        require(isinstance(base,dict),'model.base required');require(isinstance(bridge_in,dict),'model.bridge required')
        require(isinstance(m.get('terminal'),dict),'model.terminal required')
        opening={}
        for key in ('revenue','nwc','cash','debt','shares','ppe','equity','minority_equity','investments'):
            require(key in base,'missing base field: '+key)
            opening[key]=d(base[key])
        require(opening['revenue']>0 and opening['shares']>0
                and min(opening['cash'],opening['debt'],opening['ppe'],opening['minority_equity'],opening['investments'])>=0,
                'invalid base revenue/shares')
        require(dclose(opening['cash']+opening['investments']+opening['ppe']+opening['nwc'],opening['debt']+opening['equity']),'opening balance mismatch')
        bridge={}
        for k in ('cash','restricted_cash','operating_cash','investments','debt','minority_value','other_claims'):
            require(k in bridge_in,'missing bridge field: '+k)
            bridge[k]=d(bridge_in[k])
        require(dclose(bridge['cash'],opening['cash']) and dclose(bridge['debt'],opening['debt']) and dclose(bridge['investments'],opening['investments']),'bridge must match opening balance')
        require(all(bridge[k]>=0 for k in ('cash','restricted_cash','operating_cash','investments','debt','minority_value','other_claims')),'bridge values must be nonnegative')
        require(bridge['minority_value']>=0 and (opening['minority_equity']==0 or bridge['minority_value']>0),'minority claim omitted')
        require(bridge['restricted_cash']+bridge['operating_cash']<=bridge['cash'],'cash overlap or exceeds cash')
        minimum_cash=d(m.get('minimum_cash'));require(minimum_cash>=0,'minimum_cash must be nonnegative')
        input_price=d(m.get('price'));require(input_price>D(0),'invalid investor flows')
        input_hurdle=d(m.get('required_return'));input_margin=d(m.get('margin'))
        require(D(0)<input_hurdle<D(1) and D(0)<=input_margin<D(1),'invalid policy thresholds')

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
        bp=m.get('buyback_policy');expected_buyback=None
        if bp is not None:
            require(isinstance(bp,dict) and bp.get('version')==BUYBACK_POLICY_VERSION,'buyback_policy version mismatch')
            max_frac=d(bp.get('max_fraction_of_free_cash',1.0));timing=d(bp.get('timing_fraction',1.0));cancel=d(bp.get('cancellation_fraction',1.0))
            require(D(0)<=max_frac<=D(1),'buyback max_fraction_of_free_cash out of range')
            require(D(0)<=timing<=D(1),'buyback timing_fraction out of range')
            require(D(0)<=cancel<=D(1),'buyback cancellation_fraction out of range')
            div_timing=bp.get('dividend_timing','year_end');require(div_timing in ('year_end','year_start'),'buyback_policy.dividend_timing must be year_end or year_start')
            rule=bp.get('price_rule');require(isinstance(rule,dict),'buyback_policy.price_rule required')
            bmethod=rule.get('method')
            if bmethod=='fixed':
                bprice=d(rule.get('price'));require(bprice>D(0),'buyback fixed price must be positive')
                rule_out={'method':'fixed','price':float(bprice)};bmultiple=bbase_eps=None
            elif bmethod=='prior_eps_pe':
                bmultiple=d(rule.get('multiple'));bbase_eps=d(rule.get('base_eps'))
                require(bmultiple>D(0),'buyback PE multiple must be positive')
                require(bbase_eps>D(0),'buyback prior_eps_pe requires base_eps')
                rule_out={'method':'prior_eps_pe','multiple':float(bmultiple),'base_eps':float(bbase_eps)};bprice=None
            else:raise ValueError('unsupported buyback price_rule method')
            expected_buyback={'version':BUYBACK_POLICY_VERSION,'max_fraction_of_free_cash':float(max_frac),
                              'timing_fraction':float(timing),'cancellation_fraction':float(cancel),
                              'dividend_timing':div_timing,'price_rule':rule_out}
        else:
            div_timing='year_end'
        vp=m.get('valuation_policy')
        if vp is None:
            exit_mode='parent_eps_pe';exit_ev_multiple=None
            expected_valuation={'version':VALUATION_POLICY_VERSION,'mode':'parent_eps_pe','rationale':'legacy default parent EPS x PE (no bridge add)','legacy_default':True}
        else:
            require(isinstance(vp,dict),'valuation_policy must be an object')
            require(set(vp)<={'version','mode','rationale','exit_ev_fcff'},'valuation_policy unexpected keys')
            require(vp.get('version')==VALUATION_POLICY_VERSION,'valuation_policy version mismatch')
            exit_mode=vp.get('mode');require(exit_mode in ('parent_eps_pe','operating_ev_bridge'),'valuation_policy.mode must be parent_eps_pe or operating_ev_bridge')
            if exit_mode=='parent_eps_pe':
                require('exit_ev_fcff' not in vp,'valuation_policy.exit_ev_fcff is only allowed with operating_ev_bridge')
                require(set(vp)<= {'version','mode','rationale'},'valuation_policy unexpected keys')
            rationale=vp.get('rationale');require(isinstance(rationale,str) and rationale.strip(),'valuation_policy.rationale required')
            expected_valuation={'version':VALUATION_POLICY_VERSION,'mode':exit_mode,'rationale':rationale.strip(),'legacy_default':False}
            exit_ev_multiple=None
            if exit_mode=='operating_ev_bridge':
                exit_ev_multiple=d(vp.get('exit_ev_fcff'));require(exit_ev_multiple>D(0),'valuation_policy.exit_ev_fcff must be positive')
                expected_valuation['exit_ev_fcff']=float(exit_ev_multiple)
        fp=m.get('financing_policy');expected_financing=None
        if fp is not None:
            require(isinstance(fp,dict) and fp.get('version')==FINANCING_POLICY_VERSION,'financing_policy version mismatch')
            allow=fp.get('allow_new_debt');require(type(allow) is bool,'financing_policy.allow_new_debt must be boolean')
            max_inc=fp.get('max_annual_debt_increase')
            if max_inc is not None:
                max_inc=d(max_inc);require(max_inc>=D(0),'max_annual_debt_increase must be nonnegative')
            expected_financing={'version':FINANCING_POLICY_VERSION,'allow_new_debt':allow,
                                'max_annual_debt_increase':None if max_inc is None else float(max_inc)}
        wacc=d(m.get('wacc'));require(D(0)<wacc<D(1),'invalid WACC/g/shares')
        component_method=any('nwc_components' in y for y in years)
        require(not component_method or nwc_policy is not None,'nwc_components requires nwc_policy')
        if nwc_policy is not None and component_method:
            require(all('nwc_components' in y for y in years),'nwc_policy requires consistent component projection across all forecast years')
        _verify_policy_disclosures(result,expected_nwc,expected_cash,expected_buyback,expected_valuation,expected_financing)
        if status=='SURVIVAL_RISK':
            ctx={'opening':opening,'bridge':bridge,'minimum_cash':minimum_cash,'nwp':nwc_policy,
                 'dynamic':dynamic,'months':months if dynamic else None,
                 'res_mode':res_mode if dynamic else None,'res_months':res_months if dynamic else None,
                 'base_op':base_op if dynamic else bridge['operating_cash'],
                 'base_res':base_res if dynamic else bridge['restricted_cash'],
                 'expected_buyback':expected_buyback,'div_timing':div_timing,
                 'exit_mode':exit_mode,'exit_ev_multiple':exit_ev_multiple,
                 'expected_financing':expected_financing,'price':input_price,
                 'hurdle':input_hurdle,'margin':input_margin,'wacc':wacc}
            return _verify_survival_decimal(m,result,ctx)
        require(result.get('survival_risk') is None,'valued result must not carry survival risk')
        require(status=='VALUED' and len(result_rows)==10,'valued result requires ten forecast rows')

        previous=dict(opening)
        previous['operating_cash']=base_op if dynamic else bridge['operating_cash']
        previous['restricted_cash']=base_res if dynamic else bridge['restricted_cash']
        previous['treasury_shares']=D(0)
        previous['cancelled_shares']=D(0)
        flows,dividend_per_share_history,rows,nwc_warnings=[],[],[],[]
        for raw_assumptions in years:
            require(isinstance(raw_assumptions,dict),'year assumption object required')
            for key in REQUIRED_INPUT_KEYS:require(key in raw_assumptions,'missing input: '+key)
            a={k:d(raw_assumptions[k]) for k in REQUIRED_INPUT_KEYS}
            if expected_buyback is None:
                require('buyback_price' in raw_assumptions,'buyback_price required')
                a['buyback_price']=d(raw_assumptions['buyback_price']);require(a['buyback_price']>0,'invalid spending')
            else:
                a['buyback_price']=d(raw_assumptions['buyback_price']) if 'buyback_price' in raw_assumptions else D(0)
                require(a['buyback_price']>=0,'invalid spending')
            require(a['volume_growth']>-1 and a['price_growth']>-1 and D(0)<=a['tax_rate']<=1 and D(0)<=a['payout']<=1 and a['interest_rate']>=0,'invalid growth/tax/payout/rate')
            require(min(a['da'],a['capex'],a['buyback'],a['minority_dividend'])>=0,'invalid spending')
            require(D(str(MIN_EBIT_MARGIN))<=a['ebit_margin']<=D(1),f'ebit_margin must be within [{MIN_EBIT_MARGIN},1]')
            if expected_financing is not None:
                if not expected_financing['allow_new_debt']:
                    require(a['debt_change']<=D('1e-12'),'financing constraint: new debt not allowed in this scenario')
                if expected_financing['max_annual_debt_increase'] is not None:
                    require(a['debt_change']<=D(str(expected_financing['max_annual_debt_increase']))+D('1e-12'),'financing constraint: annual debt increase exceeds policy limit')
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
                nwc_warnings.append(f'negative NWC unwinding causes cash outflow in {raw_assumptions["year"]}: delta_nwc={float(delta_nwc):.6f}')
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
            nonop_pretax=ci+eq+fv+dg;nonop_tax=nonop_pretax*tax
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
            debt=previous['debt']+a['debt_change'];ppe=previous['ppe']+a['capex']-a['da']
            investments=previous['investments']+investments_delta
            require(investments>=D('-1e-9'),'non-operating investment book value cannot be negative')
            if investments<0:investments=D(0)
            after_tax_interest=interest*(1-tax)
            if dynamic:
                prev_total=previous['cash'];prev_op=previous['operating_cash'];prev_res=previous['restricted_cash']
                excess_before=prev_total-prev_op-prev_res+fcff+nonop_cash-after_tax_interest-dividend-a['minority_dividend']+a['debt_change']
                cash_before=excess_before+req_op+req_res
                cash_floor=max(minimum_cash,req_op+req_res)
                if expected_buyback is not None:
                    available=max(D(0),cash_before-cash_floor)
                    actual_buyback=min(a['buyback'],available*max_frac)
                else:actual_buyback=a['buyback']
                cash=cash_before-actual_buyback
                require(cash>=cash_floor-D('1e-9'),'liquidity shortfall; explicitly model financing or distress')
                excess_cash=cash-req_op-req_res
            else:
                cash_before=previous['cash']+fcff-after_tax_interest+nonop_cash-dividend-a['minority_dividend']+a['debt_change']
                cash_floor=max(minimum_cash,req_op+req_res)
                if expected_buyback is not None:
                    available=max(D(0),cash_before-cash_floor)
                    actual_buyback=min(a['buyback'],available*max_frac)
                else:actual_buyback=a['buyback']
                cash=cash_before-actual_buyback
                require(cash>=cash_floor,'liquidity shortfall; explicitly model financing or distress')
                excess_cash=cash-req_op-req_res
            if expected_buyback is not None:
                if bmethod=='fixed':price_used=bprice
                else:
                    prior_eps=bbase_eps if not rows else rows[-1]['eps']
                    if prior_eps>0:price_used=bmultiple*prior_eps
                    elif actual_buyback<=0:price_used=D(0)
                    else:raise ValueError('prior EPS must be positive for prior_eps_pe buyback price')
                require(actual_buyback<=0 or price_used>0,'buyback cannot reduce shares to nonpositive')
                repurchased=actual_buyback/price_used if actual_buyback>0 else D(0)
                cancelled=previous['cancelled_shares']+repurchased*cancel
                treasury_shares=previous['treasury_shares']+repurchased*(1-cancel)
                shares=previous['shares']-repurchased
                weighted_average=previous['shares']-repurchased*(1-timing)
                require(shares>0 and weighted_average>0,'buyback cannot reduce shares to nonpositive')
                dividend_shares=previous['shares'] if div_timing=='year_start' else shares
                require(dividend_shares>0,'invalid forecast balances')
                eps=parent_profit/weighted_average;dividend_per_share=dividend/dividend_shares
            else:
                price_used=a['buyback_price'];repurchased=actual_buyback/price_used
                shares=previous['shares']-repurchased;weighted_average=shares
                cancelled=previous['cancelled_shares']+repurchased;treasury_shares=D(0)
                dividend_shares=shares
                require(shares>0,'invalid forecast balances')
                eps=parent_profit/shares;dividend_per_share=dividend/dividend_shares
            equity=previous['equity']+net_income-dividend-a['minority_dividend']-actual_buyback
            minority_equity=previous['minority_equity']+a['minority_profit']-a['minority_dividend']
            require(shares>0 and weighted_average>0 and dividend_shares>0 and min(debt,ppe,minority_equity,investments)>=D('-1e-9'),'invalid forecast balances')
            require(dclose(cash+investments+ppe+nwc,debt+equity,D('1e-6')),'forecast balance sheet mismatch')
            row=dict(year=raw_assumptions['year'],revenue=revenue,ebit=ebit,nopat=nopat,nwc=nwc,fcff=fcff,
                     net_income=net_income,net_income_parent=parent_profit,shares=shares,weighted_average_shares=weighted_average,
                     dividend_shares=dividend_shares,dividend_timing=div_timing,
                     eps=eps,dividend_per_share=dividend_per_share,cash=cash,operating_cash=req_op,restricted_cash=req_res,
                     excess_cash=excess_cash,debt=debt,ppe=ppe,equity=equity,minority_equity=minority_equity,
                     investments=investments,buyback_actual=actual_buyback,buyback_price_used=price_used,
                     cancelled_shares=cancelled,treasury_shares=treasury_shares,
                     non_operating_income=nonop_pretax,non_operating_tax_paid=nonop_tax,
                     non_operating_cash_flow=nonop_cash,cash_interest_income=ci,dividend_received=div,
                     equity_method_income=eq,fair_value_change=fv,disposal_gain=dg,disposal_proceeds=dp,
                     nwc_method=nwc_method)
            rows.append(row);flows.append(fcff);dividend_per_share_history.append(dividend_per_share);previous=row

        growth=d(m['terminal'].get('growth'));incremental_roic=d(m['terminal'].get('incremental_roic'))
        require(incremental_roic>0 and D(0)<=growth<incremental_roic,'terminal growth requires feasible reinvestment')
        require(D(0)<=growth<wacc<D(1) and opening['shares']>0,'invalid WACC/g/shares')
        explicit_last_growth=rows[-1]['revenue']/rows[-2]['revenue']-1
        if 'convergence_check' in m['terminal']:
            require(type(m['terminal']['convergence_check']) is bool,'terminal.convergence_check must be boolean')
        explicit_last_reinvestment=(rows[-1]['nopat']-rows[-1]['fcff'])/rows[-1]['nopat'] if rows[-1]['nopat'] else None
        terminal_reinvestment=growth/incremental_roic
        if m['terminal'].get('convergence_check') is True:
            require(growth<=explicit_last_growth+D('1e-12'),'terminal growth exceeds explicit-period revenue growth (no unsupported acceleration)')
            prior_reinvest=max(explicit_last_reinvestment or D(0),D(0))
            require(terminal_reinvestment<=D('0.5')+D('1e-12') and terminal_reinvestment<=prior_reinvest+D('0.25')+D('1e-12'),
                    'terminal reinvestment rate is inconsistent with explicit-period convergence')
        terminal_nopat=previous['nopat']*(1+growth)
        terminal_fcff=terminal_nopat*(1-growth/incremental_roic)
        terminal_reserve_growth=D(0)
        if dynamic:
            terminal_reserve_growth=growth*(previous['operating_cash']+previous['restricted_cash'])
            terminal_fcff-=terminal_reserve_growth
        require(terminal_fcff>=D(0),'negative terminal FCFF: use explicit recovery/liquidation model')
        enterprise_value=terminal_fcff/(wacc-growth)
        for flow in reversed(flows):enterprise_value=(enterprise_value+flow)/(1+wacc)
        bridge_components={'cash':bridge['cash'],'restricted_cash':-bridge['restricted_cash'],
                           'operating_cash':-bridge['operating_cash'],'investments':bridge['investments'],
                           'debt':-bridge['debt'],'minority_value':-bridge['minority_value'],
                           'other_claims':-bridge['other_claims']}
        net_nonoperating=sum(bridge_components.values());equity_value=enterprise_value+net_nonoperating
        per_share=equity_value/d(m['base']['shares'])
        pv_explicit=sum(flow/(1+wacc)**i for i,flow in enumerate(flows,1))
        tv_pv=terminal_fcff/(wacc-growth)/(1+wacc)**len(flows)
        terminal_share_ev=tv_pv/(pv_explicit+tv_pv) if pv_explicit+tv_pv>0 else None
        expected_diag={'explicit_last_revenue_growth':explicit_last_growth,'terminal_growth':growth,
                       'converged_with_explicit':growth<=explicit_last_growth+D('1e-12'),
                       'terminal_reinvestment_rate':terminal_reinvestment,
                       'explicit_last_reinvestment_rate':explicit_last_reinvestment,
                       'terminal_share_ev':terminal_share_ev,'terminal_reserve_growth':terminal_reserve_growth}
        warnings=list(nwc_warnings)
        if terminal_share_ev is not None and terminal_share_ev>D('0.6'):
            warnings.append('terminal value exceeds 60% of enterprise value; review assumptions')
        if growth>explicit_last_growth+D('1e-12'):
            warnings.append('terminal growth exceeds explicit-period revenue growth; convergence not demonstrated')
        if exit_mode=='parent_eps_pe':
            exit_pe=d(m.get('exit_pe'));require(exit_pe>0 and previous['eps']>=0,'exit PE inappropriate for loss-making company')
            exit_price=previous['eps']*exit_pe
            expected_exit={'mode':'parent_eps_pe','per_share':exit_price,'enterprise_value':None,'equity_value':None,
                           'bridge_added':False,'bridge_items':{},'note':PARENT_EXIT_NOTE}
        else:
            exit_ev=terminal_fcff*exit_ev_multiple
            terminal_excess=previous['cash']-previous['operating_cash']-previous['restricted_cash']
            exit_items={'excess_cash':terminal_excess,'investments':previous['investments'],
                        'debt':-previous['debt'],'minority_equity':-previous['minority_equity'],
                        'other_claims':-bridge['other_claims']}
            exit_equity=exit_ev+sum(exit_items.values())
            require(previous['shares']>0,'terminal shares must be positive')
            exit_price=exit_equity/previous['shares']
            require(exit_price>=0,'exit value per share cannot be negative')
            expected_exit={'mode':'operating_ev_bridge','per_share':exit_price,'enterprise_value':exit_ev,
                           'equity_value':exit_equity,'bridge_added':True,'bridge_items':exit_items,
                           'exit_ev_fcff':exit_ev_multiple,'terminal_fcff':terminal_fcff,'note':OPERATING_EXIT_NOTE}
        required_return=d(m['required_return']);margin=d(m['margin'])
        require(D(0)<required_return<D(1) and D(0)<=margin<D(1),'invalid policy thresholds')
        return_ceiling=(sum(x/(1+required_return)**(i+1) for i,x in enumerate(dividend_per_share_history))
                        +exit_price/(1+required_return)**len(dividend_per_share_history))
        expected={'terminal_fcff':terminal_fcff,'exit_price':exit_price,'return_ceiling':return_ceiling,
                  'buy_ceiling':min(return_ceiling,per_share*(1-margin))}
        require(dres(terminal_reserve_growth,result.get('terminal_reserve_growth')),'independent terminal reserve growth mismatch')
        require(result.get('model_formula_version')==MODEL_FORMULA_VERSION,'independent formula version mismatch')
        if expected_nwc is None:require(result.get('nwc_policy') is None,'independent nwc policy mismatch')
        else:
            got=result.get('nwc_policy')
            require(isinstance(got,dict) and set(got)==set(expected_nwc) and got.get('version')==expected_nwc['version'],'independent nwc policy mismatch')
            require(got.get('classification')==expected_nwc['classification'] and got.get('rationales')==expected_nwc['rationales'],'independent nwc policy classification/rationale mismatch')
            for key in ('operating_total','financing_total','non_operating_total'):require(dres(expected_nwc[key],got.get(key)),'independent nwc policy total mismatch: '+key)
            require(set(got.get('components',{}))==set(expected_nwc['components']),'independent nwc components mismatch')
            for k,v in expected_nwc['components'].items():require(dres(D(str(v)),got['components'][k]),'independent nwc component mismatch: '+k)
        if expected_cash is None:require(result.get('cash_policy') is None,'independent cash policy mismatch')
        else:
            got=result.get('cash_policy')
            require(isinstance(got,dict) and set(got)==set(expected_cash) and got.get('version')==expected_cash['version'],'independent cash policy mismatch')
            for key in ('operating_cash_months','base_operating_cost','base_operating_cash','base_restricted_cash'):require(dres(expected_cash[key],got.get(key)),'independent cash policy mismatch: '+key)
            require(got.get('restricted_cash_mode')==expected_cash['restricted_cash_mode'],'independent cash policy mode mismatch')
            if expected_cash['restricted_cash_months'] is None:require(got.get('restricted_cash_months') is None,'independent cash policy months mismatch')
            else:require(dres(expected_cash['restricted_cash_months'],got.get('restricted_cash_months')),'independent cash policy months mismatch')
        if expected_buyback is None:require(result.get('buyback_policy') is None,'independent buyback policy mismatch')
        else:
            got=result.get('buyback_policy')
            require(isinstance(got,dict) and set(got)==set(expected_buyback) and got.get('version')==expected_buyback['version'],'independent buyback policy mismatch')
            for key in ('max_fraction_of_free_cash','timing_fraction','cancellation_fraction'):require(dres(expected_buyback[key],got.get(key)),'independent buyback policy mismatch: '+key)
            require(got.get('dividend_timing')==expected_buyback['dividend_timing'],'independent buyback dividend timing mismatch')
            got_rule=got.get('price_rule',{});exp_rule=expected_buyback['price_rule']
            require(isinstance(got_rule,dict) and set(got_rule)==set(exp_rule) and got_rule.get('method')==exp_rule['method'],'independent buyback rule mismatch')
            for key in ('price','multiple','base_eps'):
                if key in exp_rule:require(dres(exp_rule[key],got_rule.get(key)),'independent buyback rule mismatch: '+key)
        got_vp=result.get('valuation_policy')
        require(isinstance(got_vp,dict) and set(got_vp)==set(expected_valuation) and got_vp.get('version')==expected_valuation['version'] and got_vp.get('mode')==expected_valuation['mode'],'independent valuation policy mismatch')
        require(got_vp.get('rationale')==expected_valuation['rationale'] and type(got_vp.get('legacy_default')) is bool and got_vp.get('legacy_default')==expected_valuation['legacy_default'],'independent valuation policy rationale mismatch')
        if 'exit_ev_fcff' in expected_valuation:require(dres(expected_valuation['exit_ev_fcff'],got_vp.get('exit_ev_fcff')),'independent valuation multiple mismatch')
        if expected_financing is None:require(result.get('financing_policy') is None,'independent financing policy mismatch')
        else:
            got=result.get('financing_policy')
            require(isinstance(got,dict) and set(got)==set(expected_financing) and got.get('version')==expected_financing['version'] and type(got.get('allow_new_debt')) is bool and got.get('allow_new_debt')==expected_financing['allow_new_debt'],'independent financing policy mismatch')
            if expected_financing['max_annual_debt_increase'] is None:require(got.get('max_annual_debt_increase') is None,'independent financing limit mismatch')
            else:require(dres(expected_financing['max_annual_debt_increase'],got.get('max_annual_debt_increase')),'independent financing limit mismatch')
        got_diag=result.get('terminal_diagnostics')
        require(isinstance(got_diag,dict),'independent terminal diagnostics missing')
        require(set(got_diag)=={'explicit_last_revenue_growth','terminal_growth','converged_with_explicit','terminal_reinvestment_rate','explicit_last_reinvestment_rate','terminal_share_ev','terminal_reserve_growth'},'independent terminal diagnostics key mismatch')
        for key in ('explicit_last_revenue_growth','terminal_growth','terminal_reinvestment_rate','terminal_share_ev','terminal_reserve_growth'):
            exp=expected_diag[key];got=got_diag.get(key)
            if exp is None:require(got is None,'independent terminal diagnostic mismatch: '+key)
            else:require(got is not None and dres(exp,got),'independent terminal diagnostic mismatch: '+key)
        if expected_diag['explicit_last_reinvestment_rate'] is None:require(got_diag.get('explicit_last_reinvestment_rate') is None,'independent terminal diagnostic mismatch: explicit reinvestment')
        else:require(dres(expected_diag['explicit_last_reinvestment_rate'],got_diag.get('explicit_last_reinvestment_rate')),'independent terminal diagnostic mismatch: explicit reinvestment')
        require(type(got_diag.get('converged_with_explicit')) is bool and got_diag.get('converged_with_explicit')==expected_diag['converged_with_explicit'],'independent terminal convergence mismatch')
        require(list(result.get('warnings',[]))==warnings,'independent warnings mismatch')
        require(len(result['rows'])==len(rows),'independent row count mismatch')
        for rebuilt,actual in zip(rows,result['rows']):
            require(isinstance(actual,dict) and set(actual)==set(rebuilt),'independent row keys mismatch')
            require(actual.get('dividend_timing')==div_timing,'independent dividend timing mismatch')
            for key,value in rebuilt.items():
                if isinstance(value,str):require(value==actual.get(key),'independent reconstruction mismatch: '+key)
                elif key=='year':require(type(actual.get(key)) is int and int(value)==actual[key],'independent reconstruction mismatch: '+key)
                else:require(dres(value,actual.get(key)),'independent reconstruction mismatch: '+key)
        for key,value in expected.items():require(dres(value,result[key]),'independent model mismatch: '+key)
        val_result=result['valuation']
        require(isinstance(val_result,dict) and set(val_result)==VALUATION_KEYS,'independent valuation keys mismatch')
        require(dres(pv_explicit,val_result.get('explicit_pv')),'independent explicit PV mismatch')
        require(dres(tv_pv,val_result.get('terminal_pv')),'independent terminal PV mismatch')
        require(val_result.get('bridge_method')=='operating_ev_bridge','independent bridge method mismatch')
        got_ts=val_result.get('terminal_share_ev')
        if terminal_share_ev is None:require(got_ts is None,'independent terminal share mismatch')
        else:require(got_ts is not None and dres(terminal_share_ev,got_ts),'independent terminal share mismatch')
        valuation={'enterprise_value':enterprise_value,'net_nonoperating':net_nonoperating,
                   'equity_value':equity_value,'per_share':per_share,'bridge_items':bridge_components}
        for key,value in valuation.items():
            if key=='bridge_items':
                for bk,bv in value.items():require(bk in result['valuation'].get('bridge_items',{}) and dres(bv,result['valuation']['bridge_items'][bk]),'independent bridge item mismatch: '+bk)
                require(set(result['valuation']['bridge_items'])==set(value),'independent bridge item set mismatch')
            else:require(dres(value,result['valuation'][key]),'independent valuation mismatch: '+key)
        require(result['valuation'].get('exit_mode')==exit_mode,'independent exit mode mismatch')
        got_exit=result.get('exit_valuation')
        require(isinstance(got_exit,dict) and got_exit.get('mode')==expected_exit['mode'],'independent exit valuation mode mismatch')
        require(type(got_exit.get('bridge_added')) is bool and got_exit.get('bridge_added') is expected_exit['bridge_added'],'independent exit bridge flag mismatch')
        require(dres(expected_exit['per_share'],got_exit.get('per_share')),'independent exit per-share mismatch')
        if exit_mode=='operating_ev_bridge':
            require(set(got_exit)==set(expected_exit),'independent exit valuation keys mismatch')
            require(dres(expected_exit['enterprise_value'],got_exit.get('enterprise_value')),'independent exit EV mismatch')
            require(dres(expected_exit['equity_value'],got_exit.get('equity_value')),'independent exit equity mismatch')
            require(set(got_exit.get('bridge_items',{}))==set(expected_exit['bridge_items']),'independent exit bridge item set mismatch')
            for k,v in expected_exit['bridge_items'].items():require(dres(v,got_exit['bridge_items'][k]),'independent exit bridge mismatch: '+k)
            require(dres(expected_exit['exit_ev_fcff'],got_exit.get('exit_ev_fcff')),'independent exit multiple mismatch')
            require(dres(expected_exit['terminal_fcff'],got_exit.get('terminal_fcff')),'independent exit terminal fcff mismatch')
            require(got_exit.get('note')==expected_exit['note'],'independent exit note mismatch')
        else:
            require(set(got_exit)==set(expected_exit),'independent parent exit valuation keys mismatch')
            require(got_exit.get('enterprise_value') is None and got_exit.get('equity_value') is None and got_exit.get('bridge_items')=={},'independent parent PE must not add bridge')
            require(got_exit.get('note')==expected_exit['note'],'independent exit note mismatch')
        got_components=result['valuation'].get('exit_bridge_components')
        require(isinstance(got_components,dict) and set(got_components)==set(expected_exit['bridge_items']),'independent exit bridge disclosure mismatch')
        for k,v in expected_exit['bridge_items'].items():require(dres(v,got_components[k]),'independent exit bridge disclosure mismatch: '+k)
        rate=d(result['investor_irr']);price=d(m['price'])
        if rate>-1:
            discounted=exit_price
            for dividend in reversed(dividend_per_share_history):discounted=(discounted+dividend)/(1+rate)
            require(dclose(discounted,price,D('1e-8')),'independent IRR mismatch')
        else:require(exit_price==0 and sum(dividend_per_share_history)==0,'invalid -100% return')
    return {'status':'PASS','method':'Decimal independent statement reconstruction and backward discounting',
            'economic_assumptions':'NOT_CERTIFIED'}


def _verify_survival_decimal(m,result,ctx):
    require(isinstance(m,dict) and isinstance(result,dict),'model and result objects required')
    with localcontext() as dec_ctx:
        dec_ctx.prec=40
        def d(x):
            if isinstance(x,D):return x
            require(type(x) in (int,float) and math.isfinite(x),'finite number required')
            return D(str(x))
        def dres(a,b,tol=D('1e-8')):
            if isinstance(b,D):bd=b
            elif type(b) in (int,float) and math.isfinite(b):bd=D(str(b))
            else:return False
            ad=a if isinstance(a,D) else D(str(a))
            return abs(ad-bd)<=tol*max(D(1),abs(ad),abs(bd))
        years=m['years'];result_rows=result.get('rows')
        require(isinstance(result_rows,list) and len(result_rows)<=10,'survival result rows invalid')
        require([y.get('year') for y in years]==list(range(m['base_year']+1,m['base_year']+11)),'forecast dates invalid')
        opening=ctx['opening'];bridge=ctx['bridge'];minimum_cash=ctx['minimum_cash']
        dynamic=ctx['dynamic'];months=ctx['months'];res_mode=ctx['res_mode'];res_months=ctx['res_months']
        base_op=ctx['base_op'];base_res=ctx['base_res'];expected_bp=ctx['expected_buyback']
        div_timing=ctx['div_timing'];exit_mode=ctx['exit_mode'];exit_ev_multiple=ctx['exit_ev_multiple']
        expected_financing=ctx['expected_financing'];price=ctx['price'];wacc=ctx['wacc']
        terminal=m['terminal'];growth=d(terminal.get('growth'));incremental_roic=d(terminal.get('incremental_roic'))
        require(incremental_roic>D(0) and D(0)<=growth<incremental_roic,'terminal growth requires feasible reinvestment')
        require(D(0)<=growth<wacc<D(1) and opening['shares']>D(0),'invalid WACC/g/shares')
        if 'convergence_check' in terminal:
            require(type(terminal['convergence_check']) is bool,'terminal.convergence_check must be boolean')
        prev=dict(opening)
        prev['operating_cash']=base_op;prev['restricted_cash']=base_res
        prev['treasury_shares']=D(0);prev['cancelled_shares']=D(0)
        nwc_warnings=[];expected_rows=[];survival=None;terminal_warnings=[]
        if expected_bp is not None:
            max_frac=D(str(expected_bp['max_fraction_of_free_cash']))
            timing=D(str(expected_bp['timing_fraction']));cancel=D(str(expected_bp['cancellation_fraction']))
            rule=expected_bp['price_rule'];bmethod=rule['method']
            bprice=D(str(rule['price'])) if 'price' in rule else None
            bmultiple=D(str(rule['multiple'])) if 'multiple' in rule else None
            bbase_eps=D(str(rule['base_eps'])) if 'base_eps' in rule else None
        nwp=ctx.get('nwp')

        def event(trigger,year,message,**kw):
            return {'trigger':trigger,'year':year,'message':message,'valuation_withheld':True,
                    'required_model':SURVIVAL_MODEL_REQUIRED,'cash':kw.get('cash'),
                    'required_cash_floor':kw.get('required_cash_floor'),'shortfall':kw.get('shortfall'),
                    'requested_debt_change':kw.get('requested_debt_change'),
                    'allowed_debt_cap':kw.get('allowed_debt_cap'),
                    'terminal_nopat':kw.get('terminal_nopat'),'terminal_fcff':kw.get('terminal_fcff')}

        for idx,inp in enumerate(years):
            require(isinstance(inp,dict),'year assumption object required')
            for key in REQUIRED_INPUT_KEYS:require(key in inp,'missing input: '+key)
            a={k:d(inp[k]) for k in REQUIRED_INPUT_KEYS}
            if expected_bp is None:
                require('buyback_price' in inp,'buyback_price required')
                a['buyback_price']=d(inp['buyback_price']);require(a['buyback_price']>D(0),'invalid spending')
            else:
                a['buyback_price']=d(inp['buyback_price']) if 'buyback_price' in inp else D(0)
                require(a['buyback_price']>=D(0),'invalid spending')
            require(a['volume_growth']>-1 and a['price_growth']>-1 and D(0)<=a['tax_rate']<=1 and D(0)<=a['payout']<=1 and a['interest_rate']>=0,'invalid growth/tax/payout/rate')
            require(min(a['da'],a['capex'],a['buyback'],a['minority_dividend'])>=0,'invalid spending')
            require(D(str(MIN_EBIT_MARGIN))<=a['ebit_margin']<=D(1),f'ebit_margin must be within [{MIN_EBIT_MARGIN},1]')
            if expected_financing is not None:
                allowed_cap=0.0 if expected_financing['allow_new_debt'] is False else expected_financing['max_annual_debt_increase']
                limit_ok=(a['debt_change']<=D('1e-12')) if expected_financing['allow_new_debt'] is False else True
                if expected_financing['max_annual_debt_increase'] is not None:
                    limit_ok=limit_ok and a['debt_change']<=D(str(expected_financing['max_annual_debt_increase']))+D('1e-12')
                if not limit_ok:
                    cap=allowed_cap if allowed_cap is not None else float('inf')
                    survival=event('financing_constraint',inp['year'],
                        f'financing constraint: requested debt_change={float(a["debt_change"]):.6f} exceeds allowed cap {cap}',
                        requested_debt_change=a['debt_change'],allowed_debt_cap=cap)
                    break
            require(idx<len(result_rows),'missing result row along survival path')
            revenue=prev['revenue']*(1+a['volume_growth'])*(1+a['price_growth'])
            ebit=revenue*a['ebit_margin'];nopat=ebit*(1-a['tax_rate'])
            if nwp is not None and 'nwc_components' in inp:
                cc_in=inp['nwc_components'];classes=nwp['classification']
                require(isinstance(cc_in,dict) and set(cc_in)==set(classes),'nwc_components must cover classified accounts')
                cc={k:d(cc_in[k]) for k in cc_in}
                nwc=sum(cc[k] for k in cc if classes[k]=='operating');nwc_method='components'
            else:
                require('nwc_ratio' in inp,'nwc_ratio required when nwc_components are not used')
                nwc=revenue*d(inp['nwc_ratio']);nwc_method='ratio'
            delta_nwc=nwc-prev['nwc']
            if prev['nwc']<D(0) and delta_nwc>D(0):
                nwc_warnings.append(f'negative NWC unwinding causes cash outflow in {inp["year"]}: delta_nwc={float(delta_nwc):.6f}')
            def av(k,default=0):return d(inp[k]) if k in inp else d(default)
            split=any(k in inp for k in SPLIT_NONOP_FIELDS)
            if not split:
                ci=av('investment_income',0);div=eq=fv=dg=dp=D(0)
            else:
                ci=av('cash_interest_income',0);div=av('dividend_received',0);eq=av('equity_method_income',0)
                fv=av('fair_value_change',0);dg=av('disposal_gain',0);dp=av('disposal_proceeds',0)
                if 'cash_interest_income' in inp:
                    if 'investment_income' in inp:
                        require(abs(av('investment_income')-(ci+eq+fv+dg))<=D('1e-9')*max(D(1),abs(av('investment_income'))),
                                'investment_income must equal split non-operating P&L components')
                elif 'investment_income' in inp:
                    ci=av('investment_income')-(eq+fv+dg)
                require(div>=0 and dp>=0,'invalid dividend/disposal assumptions')
                require(dp-dg>=D('-1e-9'),'disposal book value must be nonnegative (proceeds - gain)')
            nonop_pretax=ci+eq+fv+dg;nonop_tax=nonop_pretax*a['tax_rate']
            nonop_cash=ci+div+dp-nonop_tax
            investments_delta=eq+fv-div-(dp-dg)
            operating_cost=revenue-ebit
            if dynamic:
                req_op=operating_cost/D(12)*months
                req_res=bridge['restricted_cash'] if res_mode=='fixed' else operating_cost/D(12)*res_months
                delta_op_req=req_op-prev['operating_cash'];delta_res_req=req_res-prev['restricted_cash']
            else:
                req_op=prev['operating_cash'];req_res=prev['restricted_cash'];delta_op_req=delta_res_req=D(0)
            fcff=nopat+a['da']-a['capex']-delta_nwc-delta_op_req-delta_res_req
            interest=prev['debt']*a['interest_rate']
            net_income=(ebit-interest+nonop_pretax)*(1-a['tax_rate'])
            parent_profit=net_income-a['minority_profit']
            dividend=max(parent_profit,D(0))*a['payout']
            debt=prev['debt']+a['debt_change'];ppe=prev['ppe']+a['capex']-a['da']
            investments=prev['investments']+investments_delta
            require(investments>=D('-1e-9'),'non-operating investment book value cannot be negative')
            if investments<D(0):investments=D(0)
            after_tax_interest=interest*(1-a['tax_rate'])
            if dynamic:
                excess_before=(prev['cash']-prev['operating_cash']-prev['restricted_cash']+fcff+nonop_cash
                               -after_tax_interest-dividend-a['minority_dividend']+a['debt_change'])
                cash_before=excess_before+req_op+req_res
            else:
                cash_before=prev['cash']+fcff-after_tax_interest+nonop_cash-dividend-a['minority_dividend']+a['debt_change']
            cash_floor=max(minimum_cash,req_op+req_res)
            if expected_bp is not None:
                available=max(D(0),cash_before-cash_floor)
                actual_buyback=min(a['buyback'],available*max_frac)
            else:
                actual_buyback=a['buyback']
            cash=cash_before-actual_buyback
            liquidity_ok=(cash>=cash_floor-D('1e-9')) if dynamic else (cash>=cash_floor)
            excess_cash=cash-req_op-req_res
            if expected_bp is not None:
                if bmethod=='fixed':price_used=bprice
                else:
                    prior_eps=bbase_eps if not expected_rows else prev['eps']
                    if prior_eps>D(0):price_used=bmultiple*prior_eps
                    elif actual_buyback<=D(0):price_used=D(0)
                    else:raise ValueError('prior EPS must be positive for prior_eps_pe buyback price')
                require(actual_buyback<=D(0) or price_used>D(0),'buyback cannot reduce shares to nonpositive')
                repurchased=actual_buyback/price_used if actual_buyback>D(0) else D(0)
                cancelled=prev['cancelled_shares']+repurchased*cancel
                treasury_shares=prev['treasury_shares']+repurchased*(1-cancel)
                shares=prev['shares']-repurchased
                weighted_average=prev['shares']-repurchased*(1-timing)
                require(shares>D(0) and weighted_average>D(0),'buyback cannot reduce shares to nonpositive')
                dividend_shares=prev['shares'] if div_timing=='year_start' else shares
                require(dividend_shares>D(0),'invalid forecast balances')
                eps=parent_profit/weighted_average;dividend_per_share=dividend/dividend_shares
            else:
                price_used=a['buyback_price'];repurchased=actual_buyback/price_used
                shares=prev['shares']-repurchased;weighted_average=shares
                cancelled=prev['cancelled_shares']+repurchased;treasury_shares=D(0)
                dividend_shares=shares;require(shares>D(0),'invalid forecast balances')
                eps=parent_profit/shares;dividend_per_share=dividend/dividend_shares
            equity=prev['equity']+net_income-dividend-a['minority_dividend']-actual_buyback
            minority_equity=prev['minority_equity']+a['minority_profit']-a['minority_dividend']
            require(shares>D(0) and weighted_average>D(0) and dividend_shares>D(0)
                    and min(debt,ppe,minority_equity,investments)>=D('-1e-9'),'invalid forecast balances')
            require(abs((cash+investments+ppe+nwc)-(debt+equity))<=D('1e-6')*max(D(1),abs(cash+investments+ppe+nwc),abs(debt+equity)),
                    'forecast balance sheet mismatch')
            calc=dict(year=inp['year'],revenue=revenue,ebit=ebit,nopat=nopat,nwc=nwc,fcff=fcff,
                      net_income=net_income,net_income_parent=parent_profit,shares=shares,
                      weighted_average_shares=weighted_average,dividend_shares=dividend_shares,
                      dividend_timing=div_timing,eps=eps,dividend_per_share=dividend_per_share,cash=cash,
                      operating_cash=req_op,restricted_cash=req_res,excess_cash=excess_cash,debt=debt,
                      ppe=ppe,equity=equity,minority_equity=minority_equity,investments=investments,
                      buyback_actual=actual_buyback,buyback_price_used=price_used,
                      cancelled_shares=cancelled,treasury_shares=treasury_shares,
                      non_operating_income=nonop_pretax,non_operating_tax_paid=nonop_tax,
                      non_operating_cash_flow=nonop_cash,cash_interest_income=ci,dividend_received=div,
                      equity_method_income=eq,fair_value_change=fv,disposal_gain=dg,disposal_proceeds=dp,
                      nwc_method=nwc_method)
            actual=result_rows[idx]
            require(isinstance(actual,dict) and set(actual)==set(calc),'independent row keys mismatch')
            for key,value in calc.items():
                if isinstance(value,str):require(value==actual.get(key),'independent reconstruction mismatch: '+key)
                elif key=='year':require(type(actual.get(key)) is int and int(value)==actual[key],'independent reconstruction mismatch: '+key)
                else:require(dres(value,actual.get(key)),'independent reconstruction mismatch: '+key)
            expected_rows.append(calc);prev=calc
            if not liquidity_ok:
                survival=event('liquidity_shortfall',inp['year'],
                    f'liquidity shortfall: projected cash {float(cash):.6f} below required floor {float(cash_floor):.6f}',
                    cash=cash,required_cash_floor=cash_floor,shortfall=cash_floor-cash)
                break
        require(len(result_rows)==len(expected_rows),'result row count mismatch along survival path')
        if survival is None:
            require(len(expected_rows)==10,'survival result requires ten rows or a trigger')
            explicit_last_growth=expected_rows[-1]['revenue']/expected_rows[-2]['revenue']-1
            last=prev;last_nopat=last['nopat']
            explicit_last_reinvestment=(last_nopat-last['fcff'])/last_nopat if last_nopat else None
            terminal_reinvestment=growth/incremental_roic
            if terminal.get('convergence_check') is True:
                require(growth<=explicit_last_growth+D('1e-12'),'terminal growth exceeds explicit-period revenue growth (no unsupported acceleration)')
                prior_reinvest=max(explicit_last_reinvestment or D(0),D(0))
                require(terminal_reinvestment<=D('0.5')+D('1e-12') and terminal_reinvestment<=prior_reinvest+D('0.25')+D('1e-12'),
                        'terminal reinvestment rate is inconsistent with explicit-period convergence')
            terminal_nopat=last['nopat']*(1+growth)
            tf=terminal_nopat*(1-growth/incremental_roic)
            if dynamic:tf-=growth*(last['operating_cash']+last['restricted_cash'])
            if growth>explicit_last_growth+D('1e-12'):
                terminal_warnings.append('terminal growth exceeds explicit-period revenue growth; convergence not demonstrated')
            if tf<D(0):
                survival=event('negative_terminal_fcff',expected_rows[-1]['year'],
                    f'negative normalized terminal FCFF ({float(tf):.6f}); going-concern valuation withheld',
                    terminal_nopat=terminal_nopat,terminal_fcff=tf)
            elif exit_mode=='parent_eps_pe':
                exit_pe=d(m.get('exit_pe'));require(exit_pe>D(0),'exit PE must be positive')
                if last['eps']<D(0):
                    survival=event('loss_making_exit',expected_rows[-1]['year'],
                        f'negative terminal parent EPS ({float(last["eps"]):.6f}); parent EPS x PE exit not applicable',
                        terminal_nopat=terminal_nopat,terminal_fcff=tf)
            else:
                exit_ev=tf*exit_ev_multiple
                terminal_excess=last['cash']-last['operating_cash']-last['restricted_cash']
                items={'excess_cash':terminal_excess,'investments':last['investments'],'debt':-last['debt'],
                       'minority_equity':-last['minority_equity'],'other_claims':-bridge['other_claims']}
                exit_price=(exit_ev+sum(items.values()))/last['shares']
                if exit_price<D(0):
                    survival=event('negative_exit_value',expected_rows[-1]['year'],
                        f'negative operating exit value per share ({float(exit_price):.6f}); valuation withheld',
                        terminal_nopat=terminal_nopat,terminal_fcff=tf)
        require(survival is not None,'survival result has no independently reconstructed trigger')
        require(result.get('status')=='SURVIVAL_RISK','result status should be SURVIVAL_RISK')
        for key in ('valuation','terminal_reserve_growth','exit_price','exit_valuation','investor_irr','buy_ceiling','return_ceiling','terminal_diagnostics'):
            require(result.get(key) is None,'survival result must withhold '+key)
        if survival['terminal_fcff'] is None:
            require(result.get('terminal_fcff') is None,'survival terminal FCFF mismatch')
        else:
            require(dres(survival['terminal_fcff'],result.get('terminal_fcff')),'survival terminal FCFF mismatch')
        got=result.get('survival_risk')
        require(isinstance(got,dict) and set(got)==SURVIVAL_EVENT_KEYS,'survival risk disclosure keys mismatch')
        for key in ('trigger','year','message','valuation_withheld','required_model'):
            require(got.get(key)==survival[key],'survival risk mismatch: '+key)
        require(isinstance(got.get('message'),str) and bool(got['message'].strip()),'survival risk message required')
        for key in ('cash','required_cash_floor','shortfall','requested_debt_change','allowed_debt_cap','terminal_nopat','terminal_fcff'):
            exp=survival[key];act=got.get(key)
            if exp is None:require(act is None,'survival risk mismatch: '+key)
            else:require(dres(exp if isinstance(exp,D) else D(str(exp)),act),'survival risk mismatch: '+key)
        expected_warnings=nwc_warnings+terminal_warnings+[f"survival risk ({survival['trigger']}) in {survival['year']}: going-concern valuation withheld"]
        require(list(result.get('warnings',[]))==expected_warnings,'independent warnings mismatch')
        return {'status':'PASS','status_result':'SURVIVAL_RISK','method':'Decimal independent survival-path reconstruction',
                'economic_assumptions':'NOT_CERTIFIED'}
